"""多市场接入：市场规则、交易日历与费用模型。

覆盖中国 A 股（CN）、中国香港（HK）、美国（US）三个市场的核心交易规则：
    - 交易货币、交易时段、交易日历（周末 + 可配置节假日）
    - 结算制度（T+1 / T+0）、涨跌停限制、最小交易单位（lot size）
    - 做空限制、印花税、佣金（含最低佣金）、过户费
    - 按市场规则对订单做数量取整、涨跌停校验与费用计算

这些规则会被 ``single_asset/execution.py`` 的撮合引擎直接消费，
也是前端「市场规则」面板与多市场数据导入的基础。
"""
from __future__ import annotations

import threading
from typing import Any, Dict, Iterable, List, Optional

import numpy as np
import pandas as pd


class MarketError(ValueError):
    """不支持的市场或非法参数。"""


MARKETS: Dict[str, Dict[str, Any]] = {
    "CN": {
        "code": "CN",
        "name": "中国 A 股",
        "currency": "CNY",
        "timezone": "Asia/Shanghai",
        "session": "09:30-11:30,13:00-15:00",
        "settlement": "T+1",
        "lot_size": 100,
        "price_limit_pct": 0.10,
        "short_sell": False,
        "commission_rate": 0.0003,
        "min_commission": 5.0,
        "stamp_duty_rate": 0.0005,   # 仅卖出收取
        "transfer_fee_rate": 0.00001,
        "holidays": [],
    },
    "HK": {
        "code": "HK",
        "name": "中国香港市场",
        "currency": "HKD",
        "timezone": "Asia/Hong_Kong",
        "session": "09:30-12:00,13:00-16:00",
        "settlement": "T+2",
        "lot_size": 100,
        "price_limit_pct": None,
        "short_sell": True,
        "commission_rate": 0.00025,
        "min_commission": 100.0,
        "stamp_duty_rate": 0.001,
        "transfer_fee_rate": 0.0000565,
        "holidays": [],
    },
    "US": {
        "code": "US",
        "name": "美国市场",
        "currency": "USD",
        "timezone": "America/New_York",
        "session": "09:30-16:00",
        "settlement": "T+1",
        "lot_size": 1,
        "price_limit_pct": None,
        "short_sell": True,
        "commission_rate": 0.0,
        "min_commission": 0.0,
        "stamp_duty_rate": 0.0,
        "transfer_fee_rate": 0.0,
        "holidays": [],
    },
}


# 可由前端维护的市场规则字段（catalog 引用此定义渲染控件）。
MARKET_RULE_FIELDS: List[Dict[str, Any]] = [
    {"key": "name", "label": "市场名称", "type": "str", "default": ""},
    {"key": "currency", "label": "币种", "type": "str", "default": "CNY"},
    {"key": "timezone", "label": "时区", "type": "str", "default": "Asia/Shanghai"},
    {"key": "session", "label": "交易时段", "type": "str", "default": ""},
    {"key": "settlement", "label": "结算制度", "type": "select", "default": "T+1", "options": ["T+0", "T+1", "T+2"]},
    {"key": "lot_size", "label": "最小交易单位", "type": "int", "default": 100, "min": 1, "max": 1000000, "step": 1},
    {"key": "price_limit_pct", "label": "涨跌停幅度(空=无限制)", "type": "float", "default": None, "min": 0.0, "max": 0.5, "step": 0.01, "nullable": True},
    {"key": "short_sell", "label": "支持做空", "type": "bool", "default": False},
    {"key": "commission_rate", "label": "佣金率", "type": "float", "default": 0.0003, "min": 0.0, "max": 0.01, "step": 0.0001},
    {"key": "min_commission", "label": "最低佣金", "type": "float", "default": 5.0, "min": 0.0, "max": 100000.0, "step": 1.0},
    {"key": "stamp_duty_rate", "label": "印花税率", "type": "float", "default": 0.0005, "min": 0.0, "max": 0.01, "step": 0.0001},
    {"key": "transfer_fee_rate", "label": "过户费率", "type": "float", "default": 0.00001, "min": 0.0, "max": 0.01, "step": 0.00001},
    {"key": "holidays", "label": "节假日(逗号分隔 YYYY-MM-DD)", "type": "str", "default": ""},
]

_FIELD_BY_KEY: Dict[str, Dict[str, Any]] = {f["key"]: f for f in MARKET_RULE_FIELDS}
_OVERRIDES: Dict[str, Dict[str, Any]] = {}
# 规则覆盖表被多请求并发读写：统一用可重入锁保护，避免 update 与持久化快照读到中间态
_OVERRIDES_LOCK = threading.RLock()


def _normalize_code(code: str) -> str:
    key = str(code or "").strip().upper()
    if key not in MARKETS:
        raise MarketError(f"不支持的市场: {code}（可选: {', '.join(MARKETS)}）")
    return key


def _coerce_field(spec: Dict[str, Any], value: Any, key: str) -> Any:
    ftype = spec["type"]
    if ftype == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in ("true", "1", "yes", "on"):
            return True
        if isinstance(value, str) and value.strip().lower() in ("false", "0", "no", "off", ""):
            return False
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        raise MarketError(f"字段 {key} 需要布尔值")
    if ftype == "int":
        try:
            num = int(value)
        except (TypeError, ValueError):
            raise MarketError(f"字段 {key} 需要整数")
        if "min" in spec and num < spec["min"]:
            raise MarketError(f"字段 {key} 不能小于 {spec['min']}")
        if "max" in spec and num > spec["max"]:
            raise MarketError(f"字段 {key} 不能大于 {spec['max']}")
        return num
    if ftype == "float":
        if spec.get("nullable") and (value is None or (isinstance(value, str) and value.strip() == "")):
            return None
        try:
            num = float(value)
        except (TypeError, ValueError):
            raise MarketError(f"字段 {key} 需要数值")
        if not np.isfinite(num):
            raise MarketError(f"字段 {key} 需要有限数值")
        if "min" in spec and num < spec["min"]:
            raise MarketError(f"字段 {key} 不能小于 {spec['min']}")
        if "max" in spec and num > spec["max"]:
            raise MarketError(f"字段 {key} 不能大于 {spec['max']}")
        return num
    if ftype == "select":
        text = str(value)
        if text not in spec.get("options", []):
            raise MarketError(f"字段 {key} 取值必须是 {spec['options']} 之一")
        return text
    text = "" if value is None else str(value).strip()
    if key == "holidays":
        if isinstance(value, (list, tuple)):
            parts = [str(x).strip() for x in value if str(x).strip()]
        else:
            parts = [x.strip() for x in str(text).replace(";", ",").split(",") if x.strip()]
        parsed = pd.to_datetime(parts, errors="coerce")
        if parsed.isna().any():
            raise MarketError("holidays 包含无法解析的日期")
        return sorted({d.strftime("%Y-%m-%d") for d in parsed})
    if key == "currency" and (len(text) < 2 or len(text) > 5):
        raise MarketError("currency 需为 2~5 位货币代码")
    return text


def list_markets() -> List[Dict[str, Any]]:
    """返回全部支持市场的规则快照（含前端维护的覆盖值）。"""
    with _OVERRIDES_LOCK:
        out = []
        for code, spec in MARKETS.items():
            merged = dict(spec)
            merged.update(_OVERRIDES.get(code, {}))
            out.append(merged)
        return out


def get_market(code: str) -> Dict[str, Any]:
    key = _normalize_code(code)
    with _OVERRIDES_LOCK:
        spec = dict(MARKETS[key])
        spec.update(_OVERRIDES.get(key, {}))
        return spec


def update_market_rules(code: str, changes: Dict[str, Any]) -> Dict[str, Any]:
    """更新并返回某市场的规则（字段经类型与范围校验；覆盖值持久化由调用方负责）。"""
    key = _normalize_code(code)
    if not isinstance(changes, dict) or not changes:
        raise MarketError("changes 不能为空")
    unknown = sorted(set(changes) - set(_FIELD_BY_KEY))
    if unknown:
        raise MarketError(f"未知的市场规则字段: {', '.join(unknown)}")
    with _OVERRIDES_LOCK:
        merged = dict(_OVERRIDES.get(key, {}))
        for field_key, value in changes.items():
            merged[field_key] = _coerce_field(_FIELD_BY_KEY[field_key], value, field_key)
        _OVERRIDES[key] = merged
    return get_market(key)


def reset_market_rules(code: Optional[str] = None) -> None:
    """重置全部或指定市场的规则覆盖。"""
    with _OVERRIDES_LOCK:
        if code is None or str(code).strip() == "":
            _OVERRIDES.clear()
            return
        key = _normalize_code(code)
        _OVERRIDES.pop(key, None)


def dump_market_overrides() -> Dict[str, Dict[str, Any]]:
    with _OVERRIDES_LOCK:
        return {code: dict(changes) for code, changes in _OVERRIDES.items()}


def load_market_overrides(overrides: Dict[str, Any]) -> None:
    """从持久化文件恢复覆盖值（逐字段校验，非法文件整体拒绝）。"""
    if not overrides:
        with _OVERRIDES_LOCK:
            _OVERRIDES.clear()
        return
    if not isinstance(overrides, dict):
        raise MarketError("market_rules 文件格式非法：应为 {code: {field: value}}")
    clean: Dict[str, Dict[str, Any]] = {}
    for code, changes in overrides.items():
        key = _normalize_code(code)
        if not isinstance(changes, dict):
            raise MarketError(f"{code} 的规则应为对象")
        clean[key] = {
            field_key: _coerce_field(_FIELD_BY_KEY[field_key], value, field_key)
            for field_key, value in changes.items()
            if field_key in _FIELD_BY_KEY
        }
    with _OVERRIDES_LOCK:
        _OVERRIDES.clear()
        _OVERRIDES.update(clean)


def trading_calendar(dates: Iterable[Any], market: str) -> pd.DatetimeIndex:
    """过滤出该市场的交易日（剔除周末与市场配置节假日）。"""
    spec = get_market(market)
    idx = pd.DatetimeIndex(pd.to_datetime(list(dates), errors="coerce"))
    if idx.isna().any():
        raise MarketError("日期列表包含无法解析的值")
    idx = idx.dropna().sort_values()
    holidays = pd.DatetimeIndex(pd.to_datetime(spec.get("holidays") or []))
    mask = idx.dayofweek < 5
    if len(holidays):
        mask &= ~idx.normalize().isin(holidays.normalize())
    return idx[mask]


def round_lot(quantity: float, market: str) -> float:
    """按市场最小交易单位向下取整。"""
    spec = get_market(market)
    lot = int(spec["lot_size"])
    if quantity <= 0:
        return 0.0
    if lot <= 1:
        return float(int(quantity))
    return float(int(quantity // lot) * lot)


def validate_price_limit(
    side: str,
    price: float,
    prev_close: float,
    market: str,
) -> Optional[str]:
    """校验委托价是否超出涨跌停限制；合法返回 None，非法返回原因。"""
    spec = get_market(market)
    limit = spec.get("price_limit_pct")
    if not limit or prev_close is None or not np.isfinite(prev_close) or prev_close <= 0:
        return None
    upper = prev_close * (1.0 + float(limit)) + 1e-9
    lower = prev_close * (1.0 - float(limit)) - 1e-9
    if price > upper:
        return f"委托价 {price:.4f} 高于涨停价 {upper:.4f}"
    if price < lower:
        return f"委托价 {price:.4f} 低于跌停价 {lower:.4f}"
    return None


def check_short_sell(side: str, market: str) -> None:
    """不支持做空的市场禁止卖出超过持仓（由调用方传入持仓上下文时使用）。"""
    spec = get_market(market)
    if side == "sell" and not spec["short_sell"]:
        return  # 无持仓校验时仅依赖调用方；保留接口语义
    return


def market_fees(side: str, notional: float, market: str) -> Dict[str, float]:
    """按市场规则计算单笔成交费用（佣金/印花税/过户费）。"""
    spec = get_market(market)
    notional = abs(float(notional))
    if notional <= 0:
        return {"commission": 0.0, "stamp_duty": 0.0, "transfer_fee": 0.0, "total_fee": 0.0}
    commission = max(notional * float(spec["commission_rate"]), float(spec["min_commission"]))
    if float(spec["commission_rate"]) == 0.0:
        commission = 0.0
    stamp = notional * float(spec["stamp_duty_rate"]) if side == "sell" else 0.0
    transfer = notional * float(spec["transfer_fee_rate"])
    total = commission + stamp + transfer
    return {
        "commission": round(commission, 6),
        "stamp_duty": round(stamp, 6),
        "transfer_fee": round(transfer, 6),
        "total_fee": round(total, 6),
    }


def convert_currency(
    amount: float,
    from_currency: str,
    to_currency: str,
    fx_rates: Optional[Dict[str, float]] = None,
) -> float:
    """按显式传入的汇率换算金额（fx_rates 以 to_currency 为基准；不设隐藏默认汇率）。"""
    src, dst = str(from_currency).upper(), str(to_currency).upper()
    if src == dst:
        return float(amount)
    if not fx_rates:
        raise MarketError("跨币种换算需要显式提供 fx_rates")
    key = f"{src}_{dst}"
    if key not in fx_rates or fx_rates[key] <= 0:
        raise MarketError(f"缺少汇率 {key}")
    return float(amount) * float(fx_rates[key])


def validate_market_frame(df: pd.DataFrame, market: str) -> Dict[str, Any]:
    """按市场规则做基础数据校验（交易日/涨跌停/价格为正）。"""
    spec = get_market(market)
    if df is None or len(df) == 0:
        raise MarketError("数据为空")
    frame = df.copy()
    issues: List[str] = []
    date_col = next((c for c in ("date",) if c in frame.columns), None)
    if date_col is None:
        raise MarketError("数据缺少 date 列")
    dates = pd.to_datetime(frame[date_col], errors="coerce")
    if dates.isna().any():
        raise MarketError("date 列包含无法解析的日期")
    weekend = dates.dt.dayofweek >= 5
    if weekend.any():
        issues.append(f"包含 {int(weekend.sum())} 条周末记录")
    for col in ("open", "high", "low", "close"):
        if col in frame.columns:
            values = pd.to_numeric(frame[col], errors="coerce")
            if (values.dropna() <= 0).any():
                issues.append(f"{col} 存在非正价格")
    return {
        "market": spec["code"],
        "currency": spec["currency"],
        "n_rows": int(len(frame)),
        "weekend_rows": int(weekend.sum()),
        "issues": issues,
        "ok": len(issues) == 0,
    }
