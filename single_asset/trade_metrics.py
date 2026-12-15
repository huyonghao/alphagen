"""
统一的「信号 → 仓位 → 净值 → 风险收益指标」纯函数。

为什么需要它
------------
此前只有回测接口 (/api/backtest/run) 内联算过 total_return / max_drawdown，
各方法训练产物（RL/GP/LLM pool.json、LGBM 结果）落盘的只有 IC 系列，
唯独 Naive 基线有完整收益/回撤。结果就是方法对比时「只有 IC 可比」。

本模块把回测页那套口径抽成无副作用纯函数，供：
  1. 各方法训练结束时，用样本外组合信号真实计算并落盘收益/回撤；
  2. 回测接口复用，保证「落盘指标」与「回测页指标」口径完全一致。

口径（与回测页严格一致）
------------------------
signal → 因果 expanding z-score（单标的）/ 当日横截面 z-score（多标的）
       → 截断 [-z_clip,z_clip] → tanh 映射为仓位；
ret 为样本外逐日收益（target = close[t+h]/close[t]-1）；
strat_ret = pos*ret - turnover*(open_cost+close_cost)；
equity = cumprod(1+strat_ret)；指标由 equity/strat_ret 导出。

横截面口径下（挖掘池组合信号、LGBM 横截面 pred/y）signal/ret 为 [T,N]，
逐日构造 dollar-neutral 组合，保留时间维；不会将股票维拍平成时间维。
"""
from __future__ import annotations

from typing import Dict, Sequence

import numpy as np


DEFAULT_TRADING_PARAMS = {
    "z_clip": 3.0,
    "open_cost": 0.0015,
    "close_cost": 0.0015,
    "ann": 252,
    "slippage": 0.0,
    "half_spread": 0.0,
    "impact_coefficient": 0.0,
    "borrow_cost": 0.0,
}


def _execution_cost(previous: np.ndarray, current: np.ndarray, *,
                    open_cost: float, close_cost: float, slippage: float,
                    half_spread: float, impact_coefficient: float,
                    borrow_cost: float) -> float:
    """Linear + quadratic execution costs on signed portfolio weights.

    Opening and closing turnover are separated; a sign flip closes the old side
    and opens the new side. Spread/slippage apply to traded notional, impact is
    quadratic in traded notional, and borrow is charged on short exposure.
    Rates are fractions of portfolio NAV per unit gross exposure.
    """
    previous = np.asarray(previous, dtype=float)
    current = np.asarray(current, dtype=float)
    traded = np.abs(current - previous)
    flip = previous * current < 0
    opening = np.maximum(np.abs(current) - np.abs(previous), 0.0) + np.where(flip, np.abs(current), 0.0)
    closing = np.maximum(np.abs(previous) - np.abs(current), 0.0) + np.where(flip, np.abs(previous), 0.0)
    gross_traded = float(traded.sum())
    return float(
        (opening.sum() * open_cost) + (closing.sum() * close_cost)
        + gross_traded * (slippage + half_spread)
        + impact_coefficient * float(np.square(traded).sum())
        + np.maximum(-current, 0.0).sum() * borrow_cost
    )


def signal_to_metrics(
    signal: Sequence[float],
    ret: Sequence[float],
    z_clip: float = 3.0,
    open_cost: float = 0.0015,
    close_cost: float = 0.0015,
    ann: int = 252,
    holding_period: int = 1,
    slippage: float = 0.0,
    half_spread: float = 0.0,
    impact_coefficient: float = 0.0,
    borrow_cost: float = 0.0,
) -> Dict[str, float]:
    """由信号与未来收益计算净值指标。

    输入可以是单标的 [T]，也可以是横截面 [T, N]。横截面按日构造
    dollar-neutral 多空组合（当日有效股票内标准化信号，gross exposure=1），
    再计算组合日收益；绝不把股票维展平成时间维。

    target 是未来 holding_period 日收益时，按 holding_period 抽样形成不重叠
    持有区间，避免把重叠的 h 日标签当成每日收益连续复利。
    """
    if holding_period < 1:
        raise ValueError("holding_period 必须 >= 1")
    if ann < 1:
        raise ValueError("ann 必须 >= 1")
    if z_clip <= 0 or min(open_cost, close_cost, slippage, half_spread, impact_coefficient, borrow_cost) < 0:
        raise ValueError("z_clip 必须为正，交易成本不能为负")

    sig = np.asarray(signal, dtype=float)
    r = np.asarray(ret, dtype=float)
    if sig.ndim not in (1, 2) or r.ndim != sig.ndim:
        raise ValueError("signal 和 ret 形状必须同为 [T] 或 [T,N]")
    if sig.shape != r.shape:
        raise ValueError(f"signal 与 ret 形状必须一致，收到 {sig.shape} 和 {r.shape}")
    # 只取不重叠持有期的起点。对二维数据按日期抽样，股票维保持不变。
    sig, r = sig[::holding_period], r[::holding_period]
    zero = {k: 0.0 for k in ("sharpe", "annual_return", "total_return", "max_drawdown", "win_rate")}
    if sig.shape[0] == 0:
        return zero

    if sig.ndim == 1:
        valid = np.isfinite(sig) & np.isfinite(r)
        if not valid.any():
            return zero
        # 保留原始时间轴，不压缩缺失日期；仓位标准化采用 expanding
        # 统计量，避免用完整 OOS 区间的未来信号分布决定早期仓位。
        s = sig.copy()
        rr = r.copy()
        finite_s = np.isfinite(s)
        x = np.where(finite_s, s, 0.0)
        count = np.cumsum(finite_s.astype(float))
        total = np.cumsum(x)
        total_sq = np.cumsum(x * x)
        safe_count = np.maximum(count, 1.0)
        mean = total / safe_count
        std = np.sqrt(np.maximum(total_sq / safe_count - mean * mean, 0.0))
        z = np.divide(s - mean, std, out=np.zeros_like(s), where=finite_s & (std > 1e-12))
        pos = np.tanh(np.clip(z, -z_clip, z_clip))
        # 无效信号日维持上一日仓位；无效收益日不计收益，但不压缩日期轴。
        pos[~finite_s] = np.nan
        last = 0.0
        effective_pos = np.empty_like(pos)
        for i, value in enumerate(pos):
            if np.isfinite(value):
                last = float(value)
            effective_pos[i] = last
        valid_ret = np.isfinite(rr)
        previous_pos = np.r_[0.0, effective_pos[:-1]]
        safe_ret = np.where(valid_ret, rr, 0.0)
        costs = np.asarray([
            _execution_cost(np.asarray([previous_pos[i]]), np.asarray([effective_pos[i]]),
                            open_cost=open_cost, close_cost=close_cost, slippage=slippage,
                            half_spread=half_spread, impact_coefficient=impact_coefficient,
                            borrow_cost=borrow_cost)
            for i in range(effective_pos.size)
        ])
        strat_ret = effective_pos * safe_ret - costs
    else:
        # 每日横截面构造组合；只用当日同时有信号和收益的标的。
        daily_returns = []
        prev_weights = None
        for day_sig, day_ret in zip(sig, r):
            valid = np.isfinite(day_sig) & np.isfinite(day_ret)
            if valid.sum() < 2:
                # Preserve the date axis. With insufficient cross-section we cannot
                # form a new portfolio; carry prior weights and record zero marked
                # return rather than compressing time and understating elapsed time.
                daily_returns.append(0.0)
                continue
            x = day_sig[valid]
            scale = x.std()
            z = (x - x.mean()) / (scale + 1e-9)
            raw = np.tanh(np.clip(z, -z_clip, z_clip))
            raw = raw - raw.mean()  # 精确去除净敞口，避免非对称分布残留方向性
            gross = np.abs(raw).sum()
            if gross <= 1e-12:
                weights = np.zeros_like(raw)
            else:
                weights = raw / gross
            # weights 对应当日 valid 子集；缺失股票视为权重归零。
            ids = np.flatnonzero(valid)
            full_weights = np.zeros(sig.shape[1], dtype=float)
            full_weights[ids] = weights
            prev = np.zeros_like(full_weights) if prev_weights is None else prev_weights
            cost = _execution_cost(
                prev, full_weights, open_cost=open_cost, close_cost=close_cost,
                slippage=slippage, half_spread=half_spread,
                impact_coefficient=impact_coefficient, borrow_cost=borrow_cost,
            )
            portfolio_ret = float(np.dot(weights, day_ret[valid]))
            daily_returns.append(portfolio_ret - cost)
            prev_weights = full_weights
        if not daily_returns:
            return zero
        strat_ret = np.asarray(daily_returns, dtype=float)

    if strat_ret.size == 0:
        return zero
    equity = np.cumprod(1.0 + strat_ret)
    sharpe = float(
        np.mean(strat_ret) / (np.std(strat_ret) + 1e-9)
        * (ann / holding_period) ** 0.5
    )
    total_return = float(equity[-1] - 1.0)
    annual_return = float(max(equity[-1], 0.0) ** (ann / max(strat_ret.size * holding_period, 1)) - 1.0)
    drawdown = equity / np.maximum.accumulate(equity) - 1.0
    return {
        "sharpe": round(sharpe, 4),
        "annual_return": round(annual_return, 6),
        "total_return": round(total_return, 6),
        "max_drawdown": round(float(drawdown.min()), 6),
        "win_rate": round(float((strat_ret > 0).mean()), 6),
    }


def pool_backtest_metrics(pool, calc_test, trading_params: dict | None = None) -> Dict[str, float]:
    """用因子池在样本外计算器上的组合信号与目标收益算真实净值指标。

    pool 需提供 .exprs / .size / .weights；calc_test 需提供
    .make_ensemble_alpha(exprs, weights) 与 .target（均为 Tensor）。
    size==0 或任意异常都返回全 0，绝不因落盘指标失败而中断训练。
    """
    p = {**DEFAULT_TRADING_PARAMS, **(trading_params or {})}
    try:
        if pool.size == 0:
            return {k: 0.0 for k in ("sharpe", "annual_return", "total_return", "max_drawdown", "win_rate")}
        import torch

        with torch.no_grad():
            signal = calc_test.make_ensemble_alpha(pool.exprs[:pool.size], pool.weights)
            ret = calc_test.target
        return signal_to_metrics(
            signal.detach().cpu().numpy(),
            ret.detach().cpu().numpy(),
            z_clip=float(p["z_clip"]),
            open_cost=float(p["open_cost"]),
            close_cost=float(p["close_cost"]),
            ann=int(p["ann"]),
            holding_period=int(getattr(calc_test, "target_horizon", 1)),
            slippage=float(p.get("slippage", 0.0)),
            half_spread=float(p.get("half_spread", 0.0)),
            impact_coefficient=float(p.get("impact_coefficient", 0.0)),
            borrow_cost=float(p.get("borrow_cost", 0.0)),
        )
    except Exception:
        return {k: 0.0 for k in ("sharpe", "annual_return", "total_return", "max_drawdown", "win_rate")}
