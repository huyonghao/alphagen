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
    frame.loc[0, "date"] = "not-a-date"
    with pytest.raises(ValueError, match="无法解析"):
        PanelData(frame, max_backtrack_days=1, max_future_days=1)
