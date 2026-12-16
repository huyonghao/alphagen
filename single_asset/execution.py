"""完整撮合与市场冲击模型标定。

包含三部分：

1. **冲击模型标定** ``calibrate_market_impact``
   给定成交明细（参与率 participation = 委托量/市场成交量，实现滑点 bps），
   用最小二乘拟合平方根冲击模型：
       impact_bps = eta * sqrt(participation) + gamma * participation + alpha
   返回标定参数、拟合优度 R² 与样本数。

2. **撮合引擎** ``simulate_execution``
   逐笔处理委托，支持：
   - 市价单 / 限价单（按 bar 的 open/high/low 判断是否可成交及成交价）
   - 按市场成交量 × 最大参与率部分成交（未成交部分保留为 unfilled）
   - 最小交易单位取整、涨跌停校验、不支持做空市场拦截
   - 佣金/最低佣金/印花税/过户费（复用 ``single_asset/markets.py``）
   - 滑点、半价差、平方根冲击（复用标定参数）

3. **执行成本摘要**：汇总成交笔数、成交量、成交额、费用、冲击与滑点成本。
"""
from __future__ import annotations

from math import sqrt
from typing import Any, Dict, Iterable, List, Optional

import numpy as np
import pandas as pd

from single_asset.markets import (
    MarketError,
    get_market,
    market_fees,
    round_lot,
    validate_price_limit,
)


DEFAULT_EXECUTION_CONFIG: Dict[str, Any] = {
    "market": "CN",
    "participation_rate": 0.10,   # 单日最多吃掉市场成交量的 10%
    "slippage_bps": 2.0,
    "half_spread_bps": 1.0,
    "impact_eta": 0.0,            # 标定得到的 sqrt 冲击系数（bps / sqrt(participation)）
    "impact_gamma": 0.0,          # 线性冲击系数（bps / participation）
    "impact_alpha": 0.0,          # 冲击常数项
    "allow_partial": True,
    "enforce_price_limit": True,
    "enforce_lot_size": True,
}


def calibrate_market_impact(
    trades: pd.DataFrame,
    *,
    participation_col: str = "participation",
    slippage_col: str = "slippage_bps",
) -> Dict[str, Any]:
    """用真实成交样本标定平方根市场冲击模型。

    Parameters
    ----------
    trades : DataFrame
        至少包含 participation（参与率，0~1）与 slippage_bps（实现滑点，
        正数表示不利滑点，单位 bps）。
    """
    if trades is None or len(trades) < 3:
        raise ValueError("标定至少需要 3 条成交样本")
    df = trades.copy()
    p_col = participation_col if participation_col in df.columns else next(
        (c for c in ("participation", "participation_rate", "volume_pct") if c in df.columns), None
    )
    s_col = slippage_col if slippage_col in df.columns else next(
        (c for c in ("slippage_bps", "slippage", "impact_bps") if c in df.columns), None
    )
    if p_col is None or s_col is None:
        raise ValueError("成交明细需要 participation 与 slippage_bps 列")
    p = pd.to_numeric(df[p_col], errors="coerce").to_numpy(dtype=float)
    s = pd.to_numeric(df[s_col], errors="coerce").to_numpy(dtype=float)
    mask = np.isfinite(p) & np.isfinite(s)
    p, s = p[mask], s[mask]
    if p.size < 3:
        raise ValueError("有效成交样本不足 3 条")
    if (p < 0).any():
        raise ValueError("参与率不能为负")
    # 设计矩阵：[sqrt(p), p, 1]
    X = np.column_stack([np.sqrt(np.maximum(p, 0.0)), p, np.ones_like(p)])
    coef, *_ = np.linalg.lstsq(X, s, rcond=None)
    pred = X @ coef
    ss_res = float(np.sum((s - pred) ** 2))
    ss_tot = float(np.sum((s - np.mean(s)) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 1e-12 else 1.0
    return {
        "eta": round(float(coef[0]), 6),
        "gamma": round(float(coef[1]), 6),
        "alpha": round(float(coef[2]), 6),
        "r2": round(float(r2), 6),
        "n_obs": int(p.size),
        "participation_range": [round(float(p.min()), 6), round(float(p.max()), 6)],
        "mean_slippage_bps": round(float(np.mean(s)), 6),
    }


def predict_impact_bps(
    participation: float,
    *,
    eta: float = 0.0,
    gamma: float = 0.0,
    alpha: float = 0.0,
) -> float:
    participation = max(float(participation), 0.0)
    return float(alpha + eta * sqrt(participation) + gamma * participation)


def _normalize_orders(orders: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for i, order in enumerate(orders):
        side = str(order.get("side", "")).lower()
        if side not in ("buy", "sell"):
            raise ValueError(f"第 {i} 笔订单 side 必须为 buy/sell")
        qty = float(order.get("quantity", 0))
        if qty <= 0:
            raise ValueError(f"第 {i} 笔订单数量必须为正")
        order_type = str(order.get("order_type", "market")).lower()
        if order_type not in ("market", "limit"):
            raise ValueError(f"第 {i} 笔订单类型非法: {order_type}（可选 market / limit）")
        if order_type == "limit" and order.get("limit_price") in (None, ""):
            raise ValueError(f"第 {i} 笔订单为限价单但缺少 limit_price")
        out.append({
            "date": str(order.get("date", ""))[:10],
            "symbol": str(order.get("symbol", "")),
            "side": side,
            "quantity": qty,
            "limit_price": order.get("limit_price"),
            "order_type": order_type,
            "prev_close": order.get("prev_close"),
        })
    return out


def simulate_execution(
    orders: Iterable[Dict[str, Any]],
    bars: pd.DataFrame,
    config: Optional[Dict[str, Any]] = None,
    impact_params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """撮合引擎主入口。

    orders: 委托列表，每条含 date/symbol/side/quantity，可选 limit_price/order_type/prev_close。
    bars: 行情 DataFrame，至少含 date/symbol/open/high/low/close/volume。
    config: 覆盖 DEFAULT_EXECUTION_CONFIG 的参数。
    impact_params: calibrate_market_impact 的返回值（或含 eta/gamma/alpha 的字典）。
    """
    cfg = {**DEFAULT_EXECUTION_CONFIG, **(config or {})}
    if impact_params:
        cfg.update({
            "impact_eta": float(impact_params.get("eta", cfg["impact_eta"])),
            "impact_gamma": float(impact_params.get("gamma", cfg["impact_gamma"])),
            "impact_alpha": float(impact_params.get("alpha", cfg["impact_alpha"])),
        })
    market = str(cfg.get("market", "CN")).upper()
    spec = get_market(market)
    if cfg["participation_rate"] <= 0:
        raise ValueError("participation_rate 必须为正")

    if bars is None or len(bars) == 0:
        raise ValueError("行情数据为空")
    frame = bars.copy()
    for col in ("date", "symbol", "open", "high", "low", "close", "volume"):
        if col not in frame.columns:
            raise ValueError(f"行情缺少列: {col}")
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    frame["symbol"] = frame["symbol"].astype(str)
    index = frame.set_index(["date", "symbol"])

    order_list = _normalize_orders(orders)
    fills: List[Dict[str, Any]] = []
    unfilled: List[Dict[str, Any]] = []
    total_fee = total_impact = total_slippage = 0.0
    total_notional = total_filled_qty = 0.0

    for order in order_list:
        key = (order["date"], order["symbol"])
        if key not in index.index:
            unfilled.append({**order, "unfilled_quantity": order["quantity"], "reason": "无行情"})
            continue
        bar = index.loc[key]
        if isinstance(bar, pd.DataFrame):
            bar = bar.iloc[0]
        open_px, high_px, low_px = float(bar["open"]), float(bar["high"]), float(bar["low"])
        volume = max(float(bar["volume"]), 0.0)

        # 限价单判定
        order_type = order["order_type"]
        limit = order["limit_price"]
        if limit is not None:
            limit = float(limit)
        exec_price = open_px
        if order_type == "limit" and limit is not None:
            if order["side"] == "buy":
                if low_px > limit:
                    unfilled.append({**order, "unfilled_quantity": order["quantity"], "reason": "限价未触达"})
                    continue
                exec_price = min(open_px, limit)
            else:
                if high_px < limit:
                    unfilled.append({**order, "unfilled_quantity": order["quantity"], "reason": "限价未触达"})
                    continue
                exec_price = max(open_px, limit)

        # 涨跌停校验（以昨收为基准）
        if cfg["enforce_price_limit"]:
            prev_close = order.get("prev_close")
            if prev_close is None:
                prev_close = float(bar.get("prev_close")) if "prev_close" in bar.index else None
            if prev_close is not None and np.isfinite(float(prev_close)):
                problem = validate_price_limit(order["side"], exec_price, float(prev_close), market)
                if problem:
                    unfilled.append({**order, "unfilled_quantity": order["quantity"], "reason": problem})
                    continue

        # 可成交数量：按市场成交量 × 参与率限制
        capacity = volume * float(cfg["participation_rate"])
        order_qty = order["quantity"]
        quantity = order_qty
        if cfg["enforce_lot_size"]:
            quantity = round_lot(quantity, market)
            if quantity <= 0:
                unfilled.append({**order, "unfilled_quantity": order_qty, "reason": "不足最小交易单位"})
                continue
        fill_qty = min(quantity, capacity)
        if cfg["enforce_lot_size"]:
            fill_qty = round_lot(fill_qty, market)
        if fill_qty <= 0:
            unfilled.append({**order, "unfilled_quantity": order["quantity"], "reason": "流动性不足"})
            continue
        if fill_qty < quantity and not cfg["allow_partial"]:
            unfilled.append({**order, "unfilled_quantity": order["quantity"], "reason": "部分成交被禁止"})
            continue
        remaining = order_qty - fill_qty

        participation = fill_qty / volume if volume > 0 else 0.0
        impact_bps = predict_impact_bps(
            participation,
            eta=float(cfg["impact_eta"]),
            gamma=float(cfg["impact_gamma"]),
            alpha=float(cfg["impact_alpha"]),
        )
        slip_bps = float(cfg["slippage_bps"]) + float(cfg["half_spread_bps"]) + impact_bps
        direction = 1.0 if order["side"] == "buy" else -1.0
        fill_price = exec_price * (1.0 + direction * slip_bps / 10000.0)
        notional = fill_qty * fill_price
        fees = market_fees(order["side"], notional, market)
        impact_cost = notional * max(impact_bps, 0.0) / 10000.0
        slippage_cost = notional * (float(cfg["slippage_bps"]) + float(cfg["half_spread_bps"])) / 10000.0

        fills.append({
            "date": order["date"],
            "symbol": order["symbol"],
            "side": order["side"],
            "quantity": fill_qty,
            "price": round(fill_price, 6),
            "reference_price": round(exec_price, 6),
            "participation": round(participation, 6),
            "impact_bps": round(impact_bps, 6),
            "notional": round(notional, 6),
            "fees": fees,
            "impact_cost": round(impact_cost, 6),
            "slippage_cost": round(slippage_cost, 6),
        })
        if remaining > 1e-9:
            if quantity < order_qty and fill_qty >= quantity:
                reason = "不足最小交易单位（零股未成交）"
            else:
                reason = "流动性部分成交" if cfg["allow_partial"] else "未全部成交"
            unfilled.append({
                **order,
                "unfilled_quantity": round(remaining, 6),
                "reason": reason,
            })
        total_fee += fees["total_fee"]
        total_impact += impact_cost
        total_slippage += slippage_cost
        total_notional += notional
        total_filled_qty += fill_qty

    return {
        "market": market,
        "currency": spec["currency"],
        "settlement": spec["settlement"],
        "fills": fills,
        "unfilled": unfilled,
        "summary": {
            "n_orders": len(order_list),
            "n_fills": len(fills),
            "n_unfilled": len(unfilled),
            "filled_quantity": round(total_filled_qty, 6),
            "notional": round(total_notional, 6),
            "total_fees": round(total_fee, 6),
            "impact_cost": round(total_impact, 6),
            "slippage_cost": round(total_slippage, 6),
            "total_cost": round(total_fee + total_impact + total_slippage, 6),
            "fill_ratio": round(
                total_filled_qty / sum(o["quantity"] for o in order_list), 6
            ) if order_list else 0.0,
        },
    }
