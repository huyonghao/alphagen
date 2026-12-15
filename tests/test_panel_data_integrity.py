from __future__ import annotations

import pandas as pd
import pytest

from single_asset.panel_data import PanelData


def _panel():
    dates = pd.date_range("2020-01-01", periods=100, freq="B")
    rows = []
    for symbol, base in (("A", 10.0), ("B", 100.0)):
        for i, date in enumerate(dates):
            close = base + i
            rows.append({
                "date": date, "instrument": symbol,
                "open": close, "high": close + 1,
                "low": close - 1, "close": close, "volume": 1000 + i,
            })
    return pd.DataFrame(rows)


def test_panel_data_rejects_duplicate_date_instrument():
    frame = _panel()
    frame = pd.concat([frame, frame.iloc[[0]]], ignore_index=True)
    with pytest.raises(ValueError, match=r"重复的 \(date, instrument\)"):
        PanelData(frame, max_backtrack_days=1, max_future_days=1)


def test_panel_data_rejects_unparseable_date():
    frame = _panel()
    # 模拟原始 CSV 读入的字符串日期列（pandas 3 的 datetime 列不允许写入非法字符串）
    frame["date"] = frame["date"].astype(object)
    frame.loc[0, "date"] = "not-a-date"
    with pytest.raises(ValueError, match="无法解析"):
        PanelData(frame, max_backtrack_days=1, max_future_days=1)


def test_panel_preserves_rows_with_missing_ohlcv():
    import numpy as np
    import pandas as pd
    from single_asset.panel_data import PanelData

    dates = pd.date_range("2020-01-01", periods=100, freq="B")
    rows = []
    for symbol in ("A", "B"):
        for i, date in enumerate(dates):
            close = 10.0 + i
            if symbol == "A" and i == 20:
                close = np.nan
            rows.append({"date": date, "instrument": symbol, "open": close,
                         "high": close + 1, "low": close - 1, "close": close,
                         "volume": 1000.0})
    data = PanelData(pd.DataFrame(rows), max_backtrack_days=5, max_future_days=10)
    assert data.data.shape[0] == len(dates)
    assert np.isnan(data.data[20, 1, 0].item())
    assert data.n_days == len(dates) - 15
