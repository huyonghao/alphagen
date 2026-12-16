"""公司行为（拆股 / 送转 / 现金分红 / 配股）接入与复权处理。

真实历史面板数据必须考虑公司行为，否则价格在除权日会出现虚假跳空，
直接破坏收益率标签、因子 IC 与回测净值。本模块提供：

- ``load_corporate_actions``：从 CSV / Parquet 读取公司行为事件并做字段归一化/校验；
- ``apply_corporate_actions``：对单标的或 long 面板按事件日期做前复权 / 后复权，
  同时按比例调整成交量，保持量价关系一致；
- ``CorporateActionError``：数据结构/参数非法时抛出。

事件表字段（大小写与常见别名自动归一化）：
    date / ex_date       除权除息日
    symbol / instrument  标的代码（单标的文件可省略，默认应用于全部行）
    action_type          事件类型：split（拆股/送转）、dividend（现金分红）、rights（配股）
    ratio                拆股比例（1 拆 N 填 N，如 10 送 10 填 2.0）；配股为配股比例
    cash                 每股现金分红（元）；配股为配股价（可选）
    price                除权日前收盘价（可选；缺省时从行情数据对应日期前一行取值）
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, Optional

import numpy as np
import pandas as pd

_ALIASES = {
    "date": ("date", "ex_date", "exdate", "除权日", "日期"),
    "symbol": ("symbol", "instrument", "ticker", "code", "标的", "代码"),
    "action_type": ("action_type", "type", "event", "类型", "事件"),
    "ratio": ("ratio", "split_ratio", "比例"),
    "cash": ("cash", "dividend", "cash_dividend", "分红", "每股分红", "配股价"),
    "price": ("price", "close", "prev_close", "参考价"),
}

_TYPE_ALIASES = {
    "split": "split", "stock_split": "split", "拆股": "split", "送转": "split",
    "dividend": "dividend", "cash_dividend": "dividend", "分红": "dividend", "现金分红": "dividend",
    "rights": "rights", "rights_issue": "rights", "配股": "rights",
}


class CorporateActionError(ValueError):
    """公司行为数据格式或参数非法。"""


def _canonical_columns(df: pd.DataFrame) -> pd.DataFrame:
    lower = {str(c).strip().lower(): c for c in df.columns}
    rename = {}
    for canonical, aliases in _ALIASES.items():
        for alias in aliases:
            key = alias.lower()
            if key in lower:
                rename[lower[key]] = canonical
                break
    out = df.rename(columns=rename).copy()
    if "date" not in out.columns:
        raise CorporateActionError("公司行为数据缺少日期列（date / ex_date）")
    if "action_type" not in out.columns:
        raise CorporateActionError("公司行为数据缺少事件类型列（action_type）")
    return out


def validate_corporate_actions(actions: pd.DataFrame) -> pd.DataFrame:
    """校验并规范化公司行为事件表。"""
    if not isinstance(actions, pd.DataFrame) or actions.empty:
        raise CorporateActionError("公司行为事件表为空")
    df = _canonical_columns(actions)
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    if df["date"].isna().any():
        raise CorporateActionError("公司行为日期列包含无法解析的值")
    df["action_type"] = (
        df["action_type"].astype(str).str.strip().str.lower().map(lambda x: _TYPE_ALIASES.get(x, x))
    )
    unknown = sorted(set(df["action_type"]) - {"split", "dividend", "rights"})
    if unknown:
        raise CorporateActionError(f"不支持的公司行为事件类型: {unknown}")
    for col in ("ratio", "cash", "price"):
        if col not in df.columns:
            df[col] = np.nan
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["ratio"] = df["ratio"].fillna(1.0)
    if (df["ratio"] <= 0).any():
        raise CorporateActionError("拆股/配股比例必须为正数")
    if "symbol" in df.columns:
        # 保留缺失值为 NaN（单标的文件可能整列为空），非空值去空白转字符串
        df["symbol"] = df["symbol"].where(
            df["symbol"].isna(),
            df["symbol"].astype(str).str.strip(),
        )
    df = df.sort_values("date").reset_index(drop=True)
    keys = [c for c in ("date", "symbol", "action_type") if c in df.columns]
    if df.duplicated(subset=keys).any():
        # 同一标的同日同类事件合并：比例累乘、现金累加
        agg = {c: "first" for c in df.columns if c not in keys}
        agg["ratio"] = "prod"
        if "cash" in df.columns:
            agg["cash"] = "sum"
        df = df.groupby(keys, as_index=False, sort=True, dropna=False).agg(agg)
    return df


def load_corporate_actions(path: str | Path) -> pd.DataFrame:
    """从 CSV / Parquet 读取并校验公司行为事件表。"""
    p = Path(path)
    if not p.exists():
        raise CorporateActionError(f"公司行为文件不存在: {p}")
    try:
        if p.suffix.lower() in (".parquet", ".pq"):
            raw = pd.read_parquet(p)
        else:
            raw = pd.read_csv(p)
    except Exception as ex:
        raise CorporateActionError(f"读取公司行为文件失败: {ex}") from ex
    return validate_corporate_actions(raw)


def _event_price_factor(row: pd.Series, prev_close: Optional[float]) -> float:
    """单事件对除权日前价格的乘数（<1 表示价格向下调整）。"""
    kind = row["action_type"]
    if kind == "split":
        return 1.0 / float(row["ratio"])
    if kind == "dividend":
        ref = float(row["price"]) if np.isfinite(row.get("price", np.nan)) else prev_close
        cash = float(row["cash"]) if np.isfinite(row.get("cash", np.nan)) else 0.0
        if ref is None or not np.isfinite(ref) or ref <= 0:
            # 无法获得参考价时按每股分红/1 元保守近似无影响
            return 1.0
        factor = max(1.0 - cash / ref, 0.0)
        return factor if factor > 0 else 0.0
    if kind == "rights":
        ratio = float(row["ratio"])
        issue_price = float(row["cash"]) if np.isfinite(row.get("cash", np.nan)) else 0.0
        ref = float(row["price"]) if np.isfinite(row.get("price", np.nan)) else prev_close
        if ref is None or not np.isfinite(ref) or ref <= 0:
            return 1.0
        theoretical = (ref + ratio * issue_price) / (1.0 + ratio)
        return max(theoretical / ref, 0.0)
    return 1.0


def _adjust_single(
    frame: pd.DataFrame,
    actions: pd.DataFrame,
    method: str,
) -> pd.DataFrame:
    df = frame.copy()
    if "date" not in df.columns:
        raise CorporateActionError("行情数据缺少 date 列，无法应用公司行为")
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    if df["date"].isna().any():
        raise CorporateActionError("行情数据 date 列包含无法解析的值")
    df = df.sort_values("date").reset_index(drop=True)
    price_cols = [c for c in ("open", "high", "low", "close", "vwap", "adj_close") if c in df.columns]
    if not price_cols:
        raise CorporateActionError("行情数据缺少价格列")

    price_mult = np.ones(len(df), dtype=float)
    volume_mult = np.ones(len(df), dtype=float)
    dates = df["date"].to_numpy(dtype="datetime64[ns]")
    for _, event in actions.iterrows():
        ex_date = np.datetime64(event["date"].to_pydatetime(), "ns")
        before = dates < ex_date
        if not before.any():
            continue
        prev_close = None
        close_col = "close" if "close" in df.columns else price_cols[0]
        prev_idx = np.flatnonzero(dates < ex_date)
        if prev_idx.size:
            prev_close = float(pd.to_numeric(df[close_col].iloc[prev_idx[-1]], errors="coerce"))
        factor = _event_price_factor(event, prev_close)
        price_mult[before] *= factor
        if event["action_type"] == "split":
            volume_mult[before] *= float(event["ratio"])

    # 复权锚点：
    #   前复权 forward  —— 最新价保持原始值，历史价格乘以累计因子；
    #   后复权 backward —— 最早价保持原始值，后续价格除以最早累计因子（等价于整体缩放）。
    base = float(price_mult[0]) if price_mult.size else 1.0
    if method == "forward":
        price_anchor = np.ones(len(df), dtype=float)
        volume_anchor = np.ones(len(df), dtype=float)
    elif method == "backward":
        # 后复权：把前复权结果整体缩放，使最早一根 K 线保持原始价格
        price_anchor = np.ones(len(df), dtype=float) / max(base, 1e-12)
        volume_anchor = np.full(len(df), max(base, 1e-12), dtype=float)
    else:
        raise CorporateActionError("method 只能是 forward 或 backward")

    for col in price_cols:
        df[col] = pd.to_numeric(df[col], errors="coerce") * price_mult * price_anchor
    if "volume" in df.columns:
        df["volume"] = pd.to_numeric(df["volume"], errors="coerce") * volume_mult * volume_anchor
    return df


def apply_corporate_actions(
    data: pd.DataFrame,
    actions: pd.DataFrame,
    method: str = "forward",
) -> pd.DataFrame:
    """对行情数据应用公司行为复权。

    支持单标的面板（无 symbol 列或事件表无 symbol 列）与 long 面板
    （含 date + instrument/symbol 列，按标的分组匹配事件）。
    返回新的 DataFrame，不修改原输入。
    """
    if method not in ("forward", "backward"):
        raise CorporateActionError("method 只能是 forward 或 backward")
    if data is None or len(data) == 0:
        raise CorporateActionError("行情数据为空")
    events = validate_corporate_actions(actions)
    df = data.copy()
    symbol_col = next((c for c in ("instrument", "symbol", "ticker", "code") if c in df.columns), None)
    # 事件表有 symbol 列但整列为空时，按单标的/全部标的处理
    event_symbol_col = (
        "symbol" if "symbol" in events.columns and events["symbol"].notna().any() else None
    )

    if symbol_col is None:
        # 单标的：事件表若带 symbol 仅取第一个标的或忽略
        return _adjust_single(df, events, method)

    frames = []
    for symbol, group in df.groupby(symbol_col, sort=False):
        sub_events = events
        if event_symbol_col:
            sub_events = events[events[event_symbol_col].astype(str) == str(symbol)]
        if sub_events.empty:
            frames.append(group.copy())
        else:
            frames.append(_adjust_single(group, sub_events, method))
    out = pd.concat(frames, ignore_index=False)
    return out.sort_index()


def corporate_action_summary(
    data: pd.DataFrame,
    actions: pd.DataFrame,
) -> Dict[str, Any]:
    """返回事件覆盖报告，便于导入前端展示。"""
    events = validate_corporate_actions(actions)
    df = data.copy()
    date_col = next((c for c in ("date",) if c in df.columns), None)
    if date_col:
        df[date_col] = pd.to_datetime(df[date_col], errors="coerce")
    symbol_col = next((c for c in ("instrument", "symbol", "ticker", "code") if c in df.columns), None)
    symbols_in_data = set(df[symbol_col].astype(str)) if symbol_col else {"__single__"}
    event_symbols = (
        set(events["symbol"].astype(str))
        if "symbol" in events.columns and events["symbol"].notna().any()
        else symbols_in_data
    )
    return {
        "n_events": int(len(events)),
        "types": {str(k): int(v) for k, v in events["action_type"].value_counts().items()},
        "date_start": events["date"].min().strftime("%Y-%m-%d"),
        "date_end": events["date"].max().strftime("%Y-%m-%d"),
        "unmatched_symbols": sorted(event_symbols - symbols_in_data),
        "symbols_covered": sorted(event_symbols & symbols_in_data),
    }
