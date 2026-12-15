"""回归测试：训练标签 purge 与交易日历完整性。"""
import numpy as np
import pandas as pd

from single_asset.data import SingleAssetData, purge_target_horizon


def _ohlcv(n=140):
    close = np.linspace(10.0, 20.0, n)
    return pd.DataFrame({
        "open": close, "high": close + 1, "low": close - 1,
        "close": close, "volume": np.ones(n),
    }, index=pd.bdate_range("2020-01-01", periods=n))


def test_purge_target_horizon_reduces_only_valid_training_dates():
    data = SingleAssetData(_ohlcv(), max_backtrack_days=5, max_future_days=10)
    original_tensor_len = data.data.shape[0]
    original_days = data.n_days
    returned = purge_target_horizon(data, 5)
    assert returned is data
    assert data.n_days == original_days - 5
    assert data.data.shape[0] == original_tensor_len
    assert len(data.dates) == original_days - 5


def test_single_asset_loader_preserves_missing_trading_date():
    frame = _ohlcv()
    frame.iloc[20, frame.columns.get_loc("close")] = np.nan
    data = SingleAssetData(frame, max_backtrack_days=5, max_future_days=10)
    assert data.data.shape[0] == len(frame)
    assert len(data.dates) == len(frame) - 15
    assert np.isnan(data.data[20, 1, 0].item())


def test_future_values_do_not_change_earlier_expanding_signal_statistics():
    values = np.array([1.0, 2.0, 4.0, 8.0, 16.0])
    changed = values.copy()
    changed[3:] = [800.0, -900.0]

    def expanding_zscore(x):
        count = np.arange(1, len(x) + 1, dtype=float)
        mean = np.cumsum(x) / count
        mean_sq = np.cumsum(x * x) / count
        std = np.sqrt(np.maximum(mean_sq - mean * mean, 0.0))
        return np.divide(x - mean, std, out=np.zeros_like(x), where=std > 1e-12)

    a, b = expanding_zscore(values), expanding_zscore(changed)
    np.testing.assert_allclose(a[:3], b[:3])
