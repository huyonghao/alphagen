import numpy as np

from alphagen.models.linear_alpha_pool import MseAlphaPool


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
