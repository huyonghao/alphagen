"""回测过拟合与多重检验校正指标（纯函数）。

实现两项业界常用的稳健性检验：

1. PBO（Probability of Backtest Overfitting，Bailey et al. 2014）
   组合对称交叉验证（CSCV）：把 T 期收益矩阵按时间切成 S 个连续块，
   枚举/抽样 S/2 块作为训练集、其余作为测试集；每次在训练集挑最优策略，
   看它在测试集上的相对排名。若测试集排名落在后半（logit <= 0）的比例
   过高，说明"训练集选出来的最优"只是过拟合噪音。

2. Deflated Sharpe Ratio（DSR，Bailey & López de Prado 2014）
   对多重检验（尝试了 N 个策略/参数）下的 Sharpe 做收缩：先计算 N 次独立
   试验下"最大 Sharpe"的期望，再对观测 Sharpe 做偏度/峰度修正的正态检验。

本模块不依赖 torch，只用 numpy/scipy，可被测试与 API 独立调用。
"""
from __future__ import annotations

from itertools import combinations
from math import e, log, sqrt
from typing import Any, Dict, Optional

import numpy as np
from scipy.stats import norm

EULER_MASCHERONI = 0.5772156649015329


def _sharpe_columns(returns: np.ndarray) -> np.ndarray:
    mean = np.mean(returns, axis=0)
    std = np.std(returns, axis=0, ddof=1)
    out = np.divide(mean, std, out=np.zeros_like(mean, dtype=float), where=std > 1e-12)
    return out


def probability_of_backtest_overfitting(
    returns: np.ndarray,
    n_splits: int = 8,
    max_combinations: int = 2000,
    cancel_check=None,
) -> Dict[str, Any]:
    """计算 CSCV PBO。

    Parameters
    ----------
    returns : array_like, shape (T, N)
        T 为时间长度，N 为候选策略/参数组数量。
    n_splits : int
        偶数时间分块数（默认 8）。
    max_combinations : int
        组合数上限；超过时按等间隔确定性抽样，保证可复现。
    """
    matrix = np.asarray(returns, dtype=float)
    if matrix.ndim == 1:
        matrix = matrix.reshape(-1, 1)
    if matrix.ndim != 2:
        raise ValueError("returns 必须是二维矩阵 [T, N]")
    if matrix.shape[1] < 2:
        raise ValueError("PBO 至少需要 2 个候选策略")
    if n_splits < 2 or n_splits % 2 != 0:
        raise ValueError("n_splits 必须为不小于 2 的偶数")
    if matrix.shape[0] < n_splits * 2:
        raise ValueError(f"样本长度 {matrix.shape[0]} 不足以切成 {n_splits} 个非空块")

    matrix = np.nan_to_num(matrix, nan=0.0, posinf=0.0, neginf=0.0)
    n_days, n_trials = matrix.shape
    blocks = np.array_split(matrix, n_splits, axis=0)
    half = n_splits // 2
    all_combos = list(combinations(range(n_splits), half))
    if len(all_combos) > max_combinations:
        idx = np.linspace(0, len(all_combos) - 1, max_combinations).round().astype(int)
        all_combos = [all_combos[i] for i in sorted(set(idx))]

    logits = []
    oos_best = []
    is_best = []
    for idx, combo in enumerate(all_combos):
        if cancel_check is not None and idx % 16 == 0 and cancel_check():
            raise RuntimeError("任务已取消")
        test_ids = set(combo)
        train_ids = [i for i in range(n_splits) if i not in test_ids]
        train = np.vstack([blocks[i] for i in train_ids])
        test = np.vstack([blocks[i] for i in combo])
        train_sr = _sharpe_columns(train)
        test_sr = _sharpe_columns(test)
        best = int(np.argmax(train_sr))
        # 相对排名：1 最差 .. N 最好
        rank = int(np.sum(test_sr <= test_sr[best]))
        rank = min(max(rank, 1), n_trials - 1) if n_trials > 1 else 1
        omega = log(rank / (n_trials + 1 - rank))
        logits.append(omega)
        is_best.append(float(train_sr[best]))
        oos_best.append(float(test_sr[best]))

    logits_arr = np.asarray(logits, dtype=float)
    pbo = float(np.mean(logits_arr <= 0.0))
    # 过拟合斜率：样本外最优绩效 ~ 样本内最优绩效，负斜率意味着样本内越优样本外越差
    if len(is_best) >= 2 and np.std(is_best) > 1e-12:
        slope = float(np.polyfit(is_best, oos_best, 1)[0])
    else:
        slope = 0.0
    return {
        "pbo": round(pbo, 6),
        "n_splits": int(n_splits),
        "n_trials": int(n_trials),
        "n_combinations": len(all_combos),
        "median_logit": round(float(np.median(logits_arr)), 6),
        "degradation_slope": round(slope, 6),
        "mean_is_sharpe": round(float(np.mean(is_best)), 6),
        "mean_oos_sharpe": round(float(np.mean(oos_best)), 6),
    }


def _moment_stats(series: np.ndarray) -> tuple[float, float, float, float]:
    x = np.asarray(series, dtype=float).reshape(-1)
    x = x[np.isfinite(x)]
    if x.size < 2:
        return 0.0, 0.0, 0.0, 3.0
    mean = float(np.mean(x))
    std = float(np.std(x, ddof=1))
    sr = mean / std if std > 1e-12 else 0.0
    centered = x - mean
    m2 = float(np.mean(centered ** 2))
    if m2 <= 1e-24:
        skew, kurt = 0.0, 3.0
    else:
        skew = float(np.mean(centered ** 3) / (m2 ** 1.5))
        kurt = float(np.mean(centered ** 4) / (m2 ** 2))
    return sr, skew, kurt, std


def deflated_sharpe_ratio(
    sharpe: float,
    n_obs: int,
    n_trials: int = 1,
    skew: float = 0.0,
    kurtosis: float = 3.0,
    annualization: int = 252,
) -> Dict[str, Any]:
    """计算 Deflated Sharpe Ratio。

    输入 `sharpe` 为年化 Sharpe；`n_obs` 为期数（如日收益条数）；
    `n_trials` 为有效独立试验次数（默认 1，即未做多重检验校正）。
    返回年化口径的期望最大 Sharpe、DSR（0~1 概率）与是否显著（>0.95）。
    """
    if n_obs < 2:
        raise ValueError("n_obs 至少为 2")
    if n_trials < 1:
        raise ValueError("n_trials 至少为 1")
    if annualization < 1:
        raise ValueError("annualization 至少为 1")
    sharpe_per = float(sharpe) / sqrt(annualization)
    sr_var = (1.0 - skew * sharpe_per + (kurtosis - 1.0) / 4.0 * sharpe_per ** 2) / max(n_obs - 1, 1)
    sr_var = max(sr_var, 1e-12)
    sr_std = sqrt(sr_var)

    if n_trials == 1:
        expected_max_sr = 0.0
    else:
        z1 = norm.ppf(1.0 - 1.0 / n_trials)
        z2 = norm.ppf(1.0 - 1.0 / (n_trials * e))
        expected_max_sr = sr_std * ((1.0 - EULER_MASCHERONI) * z1 + EULER_MASCHERONI * z2)

    denominator = sqrt(max(1.0 - skew * sharpe_per + (kurtosis - 1.0) / 4.0 * sharpe_per ** 2, 1e-12))
    z_stat = (sharpe_per - expected_max_sr) * sqrt(max(n_obs - 1, 1)) / denominator
    dsr = float(norm.cdf(z_stat))
    expected_annual = expected_max_sr * sqrt(annualization)
    return {
        "sharpe": round(float(sharpe), 6),
        "expected_max_sharpe": round(float(expected_annual), 6),
        "deflated_sharpe": round(dsr, 6),
        "significant": bool(dsr > 0.95),
        "n_obs": int(n_obs),
        "n_trials": int(n_trials),
        "skew": round(float(skew), 6),
        "kurtosis": round(float(kurtosis), 6),
        "haircut": round(float(sharpe) - float(expected_annual), 6),
    }


def analyze_strategy_returns(
    returns: Any,
    *,
    n_trials: Optional[int] = None,
    annualization: int = 252,
    n_splits: int = 8,
    max_combinations: int = 2000,
    cancel_check=None,
) -> Dict[str, Any]:
    """统一入口：对单条或矩阵策略收益同时产出 PBO 与 DSR。

    - 一维数组：单策略，只计算 DSR（PBO 为 None）；
    - 二维数组 [T, N]：横截面多个候选策略，计算 PBO，并对样本外平均组合/最优策略计算 DSR。
    """
    arr = np.asarray(returns, dtype=float)
    if arr.ndim == 2 and arr.shape[1] == 1:
        # [T, 1] 视作单策略，避免 PBO 无意义报错
        arr = arr[:, 0]
    if arr.ndim == 1:
        if cancel_check is not None and cancel_check():
            raise RuntimeError("任务已取消")
        clean = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
        sr, skew, kurt, _ = _moment_stats(clean)
        annual_sr = sr * sqrt(annualization)
        dsr = deflated_sharpe_ratio(
            annual_sr, clean.size, n_trials or 1, skew, kurt, annualization
        )
        return {"pbo": None, "dsr": dsr, "n_series": 1}
    if arr.ndim != 2:
        raise ValueError("returns 必须是一维或二维数组")
    if arr.shape[0] < 2 or arr.shape[1] < 1:
        raise ValueError("returns 至少需要 2 行且 1 列")
    n_obs, n_series = arr.shape
    arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
    pbo = probability_of_backtest_overfitting(
        arr, n_splits=n_splits, max_combinations=max_combinations,
        cancel_check=cancel_check,
    )
    # 用等权组合收益代表整体，同时给出逐个策略的 DSR 最大值作为多重检验版本
    equal_weight = np.mean(arr, axis=1)
    sr, skew, kurt, _ = _moment_stats(equal_weight)
    trials = n_trials or n_series
    dsr_equal = deflated_sharpe_ratio(
        sr * sqrt(annualization), equal_weight.size, trials, skew, kurt, annualization
    )
    best_idx = int(np.argmax(_sharpe_columns(arr)))
    best_series = arr[:, best_idx]
    sr_b, skew_b, kurt_b, _ = _moment_stats(best_series)
    dsr_best = deflated_sharpe_ratio(
        sr_b * sqrt(annualization), best_series.size, trials, skew_b, kurt_b, annualization
    )
    return {
        "pbo": pbo,
        "dsr": dsr_equal,
        "best_series_index": best_idx,
        "dsr_best": dsr_best,
        "n_series": int(n_series),
        "n_obs": int(n_obs),
    }
