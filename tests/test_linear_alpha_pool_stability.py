import math

import numpy as np
import torch

from alphagen.models.linear_alpha_pool import MseAlphaPool, MeanStdAlphaPool


def test_coordinate_descent_repairs_non_finite_correlation_inputs():
    matrix = np.array([[1.0, np.nan], [np.nan, 1.0]])
    target = np.array([0.2, np.inf])
    weights = MseAlphaPool._coordinate_descent(matrix, target, alpha=0.01)
    assert weights.shape == (2,)
    assert np.isfinite(weights).all()


def test_coordinate_descent_rejects_bad_matrix_shape():
    try:
        MseAlphaPool._coordinate_descent(np.eye(3), np.ones(2), alpha=0.1)
    except ValueError:
        return
    raise AssertionError("matrix shape mismatch must raise ValueError")


def _minimal_pool():
    """绕过 data/calculator 依赖，构造仅含 best_obj/best_ic_ret 的最小池实例。

    用具体子类 MseAlphaPool（基类 LinearAlphaPool 是抽象类不可实例化），
    _maybe_update_best 定义在基类，行为对所有子类一致。
    """
    pool = MseAlphaPool.__new__(MseAlphaPool)
    pool.best_obj = -1.0
    pool.best_ic_ret = 0.0
    return pool


def test_maybe_update_best_rejects_inf_and_nan_objective():
    """非有限 objective 不得污染 best_obj：inf 会永久毒化最优选择，nan 会令比较恒 False。"""
    pool = _minimal_pool()
    # inf 曾导致 best_obj=inf，之后所有正常因子都 <= inf 而无法再更新
    assert pool._maybe_update_best(0.2, float("inf")) is False
    assert pool.best_obj == -1.0
    # 正常因子仍应能更新，证明 best_obj 未被毒化
    assert pool._maybe_update_best(0.15, 0.5) is True
    assert pool.best_obj == 0.5
    # nan / -inf 同样拒绝
    pool2 = _minimal_pool()
    assert pool2._maybe_update_best(0.2, float("nan")) is False
    assert pool2._maybe_update_best(0.2, float("-inf")) is False
    assert pool2.best_obj == -1.0
    # 非有限 ic 也不接受，避免展示非真实值
    assert pool2._maybe_update_best(float("nan"), 0.7) is False
    assert pool2.best_ic_ret == 0.0


def test_mean_std_obj_impl_zero_variance_is_finite():
    """逐日 IC 恒定时 ICIR 的分母是浮点噪声，必须 clamp 到有限值而非千万级虚假值。"""
    class _Calc:
        target = torch.zeros(20, 1)

    pool = MeanStdAlphaPool.__new__(MeanStdAlphaPool)
    pool.calculator = _Calc()
    pool._lcb_beta = None
    pool.device = torch.device("cpu")
    # 令 batch_pearsonr 返回一个恒定的 IC 序列（std≈0）
    import alphagen.models.linear_alpha_pool as mod
    orig = mod.batch_pearsonr

    def _constant_ic(a, b):
        return torch.full((20,), 0.1)

    mod.batch_pearsonr = _constant_ic
    try:
        alpha_values = torch.randn(2, 20, 1)
        weights = torch.ones(2)
        obj = pool._calc_obj_impl(alpha_values, weights).item()
    finally:
        mod.batch_pearsonr = orig
    assert math.isfinite(obj), f"零方差 ICIR 必须有限，实际={obj}"
    assert abs(obj) < 1e11, f"不应产生千万级虚假 ICIR，实际={obj}"


def test_mean_std_obj_impl_all_nan_ic_is_zero():
    """全部 IC 非有限时 objective 应回退为 0，而非 nan。"""
    class _Calc:
        target = torch.zeros(20, 1)

    pool = MeanStdAlphaPool.__new__(MeanStdAlphaPool)
    pool.calculator = _Calc()
    pool._lcb_beta = None
    pool.device = torch.device("cpu")
    import alphagen.models.linear_alpha_pool as mod
    orig = mod.batch_pearsonr

    def _nan_ic(a, b):
        return torch.full((20,), float("nan"))

    mod.batch_pearsonr = _nan_ic
    try:
        obj = pool._calc_obj_impl(torch.randn(2, 20, 1), torch.ones(2)).item()
    finally:
        mod.batch_pearsonr = orig
    assert obj == 0.0


def test_safe_icir_handles_zero_variance_and_nan():
    """_safe_icir 对零方差/全 NaN 返回有限值，不产生千万级虚假 ICIR。"""
    from alphagen.data.calculator import TensorAlphaCalculator

    # 恒定序列：std 是浮点噪声，必须判 0 而非常规相除
    mean, icir = TensorAlphaCalculator._safe_icir(torch.full((20,), 0.1))
    assert math.isfinite(icir) and icir == 0.0
    assert abs(mean - 0.1) < 1e-5

    # 全 NaN：回退 0
    mean, icir = TensorAlphaCalculator._safe_icir(torch.full((20,), float("nan")))
    assert mean == 0.0 and icir == 0.0

    # 正常序列：ICIR 应合理
    seq = torch.tensor([0.1, 0.2, 0.15, 0.3, -0.05, 0.25])
    mean, icir = TensorAlphaCalculator._safe_icir(seq)
    assert math.isfinite(icir) and abs(icir) < 100
