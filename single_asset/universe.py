"""真实历史股票池（point-in-time universe）与幸存者偏差校正。

为什么需要它
------------
用"今天还活着"的股票列表回测历史，会系统性剔除退市/ST/被并购的标的——
这就是幸存者偏差（survivorship bias）。本模块支持：

- ``load_universe``：读取含上市日/退市日的历史股票池 CSV/Parquet；
- ``apply_point_in_time_universe``：按日过滤面板，只保留当日真实在市标的，
  同时把退市标的的历史区间保留下来；
- ``survivorship_bias_report``：评估数据中是否只包含存活标的、覆盖退市标的比例；
- ``build_point_in_time_panel``：股票池过滤 + 公司行为复权的一站式入口。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd


class UniverseError(ValueError):
    """股票池或数据格式非法。"""


_UNIVERSE_ALIASES = {
    "symbol": ("symbol", "instrument", "ticker", "code", "标的", "代码"),
    "list_date": ("list_date", "start_date", "ipo_date", "上市日", "起始日"),
    "delist_date": ("delist_date", "end_date", "退市日", "终止日", "结束日"),
    "market": ("market", "exchange", "市场", "交易所"),
    "name": ("name", "security_name", "名称", "证券简称"),
}


def _normalize_universe_columns(df: pd.DataFrame) -> pd.DataFrame:
    lower = {str(c).strip().lower(): c for c in df.columns}
    rename = {}
    for canonical, aliases in _UNIVERSE_ALIASES.items():
        for alias in aliases:
            if alias.lower() in lower:
                rename[lower[alias.lower()]] = canonical
                break
    out = df.rename(columns=rename).copy()
    if "symbol" not in out.columns:
        raise UniverseError("股票池缺少标的列（symbol / instrument / code）")
    return out


def validate_universe(universe: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(universe, pd.DataFrame) or universe.empty:
        raise UniverseError("股票池为空")
    df = _normalize_universe_columns(universe)
    df["symbol"] = df["symbol"].astype(str).str.strip()
    if (df["symbol"] == "").any():
        raise UniverseError("股票池包含空标的代码")
    for col in ("list_date", "delist_date"):
        if col not in df.columns:
            df[col] = pd.NaT
        df[col] = pd.to_datetime(df[col], errors="coerce")
    if df["list_date"].notna().all() and df["delist_date"].notna().any():
        bad = df[df["delist_date"].notna() & (df["delist_date"] < df["list_date"])]
        if len(bad):
            raise UniverseError(f"股票池存在退市日早于上市日的记录: {bad['symbol'].head(3).tolist()}")
    if df.duplicated(subset=["symbol"]).any():
        raise UniverseError("股票池存在重复标的")
    if "market" not in df.columns:
        df["market"] = "CN"
    if "name" not in df.columns:
        df["name"] = df["symbol"]
    return df.reset_index(drop=True)


def load_universe(path: str | Path) -> pd.DataFrame:
    p = Path(path)
    if not p.exists():
        raise UniverseError(f"股票池文件不存在: {p}")
    try:
        raw = pd.read_parquet(p) if p.suffix.lower() in (".parquet", ".pq") else pd.read_csv(p)
    except Exception as ex:
        raise UniverseError(f"读取股票池文件失败: {ex}") from ex
    return validate_universe(raw)


def apply_point_in_time_universe(
    panel: pd.DataFrame,
    universe: pd.DataFrame,
    *,
    date_col: Optional[str] = None,
    symbol_col: Optional[str] = None,
) -> tuple[pd.DataFrame, Dict[str, Any]]:
    """按 point-in-time 股票池过滤 long 面板。

    仅保留 (symbol 在股票池中) 且 (list_date <= date <= delist_date) 的记录；
    退市标的退市前的历史数据会被保留，不做"当前成分股"前视过滤。
    """
    if panel is None or len(panel) == 0:
        raise UniverseError("面板数据为空")
    df = panel.copy()
    dcol = date_col or next((c for c in ("date",) if c in df.columns), None)
    scol = symbol_col or next((c for c in ("instrument", "symbol", "ticker", "code") if c in df.columns), None)
    if dcol is None or scol is None:
        raise UniverseError("面板需要 date 与 instrument/symbol 列")
    df[dcol] = pd.to_datetime(df[dcol], errors="coerce")
    if df[dcol].isna().any():
        raise UniverseError("面板 date 列包含无法解析的日期")
    uni = validate_universe(universe)
    lookup = uni.set_index("symbol")[["list_date", "delist_date"]]
    mapped = df[scol].astype(str).map(lookup["list_date"])
    delist = df[scol].astype(str).map(lookup["delist_date"])
    before_listing = mapped.notna() & (df[dcol] < mapped)
    after_delist = delist.notna() & (df[dcol] > delist)
    in_universe = df[scol].astype(str).isin(set(uni["symbol"]))
    keep = in_universe & ~before_listing & ~after_delist
    filtered = df.loc[keep].copy()
    stats = {
        "rows_before": int(len(df)),
        "rows_after": int(len(filtered)),
        "rows_dropped_not_in_universe": int((~in_universe).sum()),
        "rows_dropped_before_listing": int((in_universe & before_listing).sum()),
        "rows_dropped_after_delist": int((in_universe & after_delist).sum()),
        "symbols_before": int(df[scol].astype(str).nunique()),
        "symbols_after": int(filtered[scol].astype(str).nunique()) if len(filtered) else 0,
    }
    return filtered, stats


def survivorship_bias_report(panel: pd.DataFrame, universe: pd.DataFrame) -> Dict[str, Any]:
    """评估面板数据相对真实历史股票池的幸存者偏差暴露。"""
    if panel is None or len(panel) == 0:
        raise UniverseError("面板数据为空")
    scol = next((c for c in ("instrument", "symbol", "ticker", "code") if c in panel.columns), None)
    if scol is None:
        raise UniverseError("面板需要 instrument/symbol 列")
    uni = validate_universe(universe)
    data_symbols = set(panel[scol].astype(str))
    universe_symbols = set(uni["symbol"])
    delisted = set(uni.loc[uni["delist_date"].notna(), "symbol"])
    delisted_in_data = sorted(data_symbols & delisted)
    active_in_universe = universe_symbols - delisted
    return {
        "data_symbols": int(len(data_symbols)),
        "universe_symbols": int(len(universe_symbols)),
        "delisted_symbols_in_universe": int(len(delisted)),
        "delisted_symbols_in_data": int(len(delisted_in_data)),
        "survivorship_bias_exposed": bool(len(delisted) > 0 and len(delisted_in_data) == 0),
        "coverage_ratio": round(
            len(data_symbols & universe_symbols) / max(len(universe_symbols), 1), 6
        ),
        "missing_from_data": sorted(universe_symbols - data_symbols)[:50],
        "active_universe_count": int(len(active_in_universe)),
    }


def build_point_in_time_panel(
    panel: pd.DataFrame,
    universe: Optional[pd.DataFrame] = None,
    actions: Optional[pd.DataFrame] = None,
    *,
    adjustment: str = "forward",
) -> tuple[pd.DataFrame, Dict[str, Any]]:
    """股票池过滤 + 公司行为复权的一站式入口（真实历史数据治理流水线）。"""
    report: Dict[str, Any] = {}
    df = panel
    if universe is not None:
        df, universe_stats = apply_point_in_time_universe(df, universe)
        report["universe"] = universe_stats
        report["survivorship"] = survivorship_bias_report(panel, universe)
    if actions is not None and not actions.empty:
        from single_asset.corporate_actions import apply_corporate_actions, corporate_action_summary

        before = corporate_action_summary(df, actions)
        df = apply_corporate_actions(df, actions, method=adjustment)
        report["corporate_actions"] = {**before, "adjustment": adjustment}
    report["rows_final"] = int(len(df))
    return df, report
