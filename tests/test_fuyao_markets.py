"""fuyao 多资产行情能力测试：股票/指数/场内基金/期货/期权 × 历史/快照/分时/批量面板。

守护点：
  1) 按 asset_type + mode 路由到 fuyao 上游对应端点，参数与文档契约一致；
  2) 字段映射到平台标准 OHLCV（含 open_interest/拆表 instrument）；
  3) 不支持组合（LOF 历史、指数周线、期货批量、非当前交易日分时）明确报错；
  4) 端点落盘、配额/路径安全、响应字段完整且前端 catalog 全覆盖（契约测试另测）。
"""
from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from web.api import fuyao as F
from web.api import main as M
from web.api.main import app

client = TestClient(app)


def env(data):
    return {"code": 0, "message": "success", "request_id": "r", "data": data}


def spy(payload, calls):
    def fake(url, headers, timeout):
        calls.append({"url": url, "headers": headers, "timeout": timeout})
        return payload
    return fake


def qs(url):
    return parse_qs(urlparse(url).query)


def bars():
    return [
        {"date_ms": F.date_to_ms("2020-01-02"), "open_price": 10.0, "high_price": 11.0,
         "low_price": 9.5, "close_price": 10.5, "volume": 1000.0, "turnover": 10500.0},
        {"date_ms": F.date_to_ms("2020-01-03"), "open_price": 10.5, "high_price": 12.0,
         "low_price": 10.0, "close_price": 11.5, "volume": 2000.0, "turnover": 23000.0},
    ]


# ---------------------------------------------------------------------------
# 检索过滤
# ---------------------------------------------------------------------------
def test_search_passes_exchange_and_asset_type_filters():
    calls = []
    F.search_tickers("510300", "k", http_get=spy(env({"item": []}), calls),
                     exchange="sh", asset_type="fund-etf, fund-lof")
    q = qs(calls[0]["url"])
    assert q["exchange"] == ["SH"]
    assert q["asset_type"] == ["fund-etf,fund-lof"]


def test_search_rejects_invalid_filters():
    with pytest.raises(F.FuyaoError):
        F.search_tickers("x", "k", http_get=spy(env({}), []), exchange="NOPE")
    with pytest.raises(F.FuyaoError):
        F.search_tickers("x", "k", http_get=spy(env({}), []), asset_type="crypto")


def test_search_maps_contract_fields():
    payload = env({"item": [{
        "thscode": "CU2601.SHF", "ticker": "CU2601", "name": "沪铜2601",
        "exchange": "SHFE", "asset_type": "futures", "currency": "CNY",
        "list_date": "2026-01-01", "end_date": "2026-12-15",
        "last_trade_date": "2026-12-15", "last_delivery_date": "2026-12-22",
    }]})
    items = F.search_tickers("沪铜", "k", http_get=spy(payload, []))
    assert items[0]["asset_type"] == "futures"
    assert items[0]["end_date"] == "2026-12-15"
    assert items[0]["last_delivery_date"] == "2026-12-22"


# ---------------------------------------------------------------------------
# 历史 K 线：指数 / ETF / 期货 / 期权 / 批量
# ---------------------------------------------------------------------------
def test_index_historical_routes_without_adjust():
    calls = []
    rows = F.fetch_ohlcv("000001.SH", "2022-01-01", "2023-01-01", "k",
                         asset_type="a-share-index", http_get=spy(env({"item": bars()}), calls))
    assert "/api/a-share-index/prices/historical" in calls[0]["url"]
    q = qs(calls[0]["url"])
    assert q["thscode"] == ["000001.SH"] and q["interval"] == ["1d"]
    assert "adjust" not in q
    assert rows[0]["close"] == 10.5
    assert set(rows[0]) == {"date", "open", "high", "low", "close", "volume"}


def test_index_weekly_rejected():
    with pytest.raises(F.FuyaoError, match="仅支持 1d"):
        F.fetch_ohlcv("000001.SH", "2022-01-01", "2023-01-01", "k",
                      asset_type="a-share-index", interval="1w", http_get=spy(env({}), []))


def test_fund_etf_historical_routes():
    calls = []
    rows = F.fetch_ohlcv("510300.SH", "2022-01-01", "2023-01-01", "k",
                         asset_type="fund-etf", http_get=spy(env({"item": bars()}), calls))
    assert "/api/fund/market/historical" in calls[0]["url"]
    q = qs(calls[0]["url"])
    assert q["interval"] == ["1d"] and "adjust" not in q
    assert len(rows) == 2


def test_fund_lof_historical_rejected():
    with pytest.raises(F.FuyaoError, match="不支持历史 K 线"):
        F.fetch_ohlcv("161725.SZ", "2022-01-01", "2023-01-01", "k",
                      asset_type="fund-lof", http_get=spy(env({}), []))


def test_futures_daily_blank_window_uses_last_100_and_maps_oi():
    calls = []
    payload = env({"item": [{
        "timestamp": F.date_to_ms("2020-01-02"), "open_price": 78000, "high_price": 78400,
        "low_price": 77800, "close_price": 78200, "volume": 120000,
        "turnover": 46920000000, "open_interest": 150000,
    }]})
    rows = F.fetch_ohlcv("CU2601.SHF", "", "", "k", asset_type="futures",
                         http_get=spy(payload, calls))
    assert "/api/futures/prices/daily" in calls[0]["url"]
    q = qs(calls[0]["url"])
    assert q["time_period"] == ["day_1"]
    assert "start" not in q and "end" not in q
    assert rows[0]["date"] == "2020-01-02"
    assert rows[0]["close"] == 78200 and rows[0]["open_interest"] == 150000


def test_futures_daily_requires_paired_window():
    with pytest.raises(F.FuyaoError, match="同时提供或同时留空"):
        F.fetch_ohlcv("CU2601.SHF", "", "2020-02-01", "k", asset_type="futures",
                      http_get=spy(env({}), []))


def test_options_daily_routes_and_maps():
    calls = []
    payload = env({"item": [{
        "timestamp": F.date_to_ms("2026-09-10"), "open_price": 35.0, "high_price": 36.0,
        "low_price": 34.0, "close_price": 35.2, "volume": 12.0, "turnover": 42240.0,
        "open_interest": 800,
    }]})
    rows = F.fetch_ohlcv("IO2601-C-4000.CFE", "", "", "k", asset_type="options",
                         http_get=spy(payload, calls))
    assert "/api/options/prices/daily" in calls[0]["url"]
    assert rows[0]["date"] == "2026-09-10" and rows[0]["open_interest"] == 800


def test_a_share_weekly_routes_to_batch_endpoint():
    calls = []
    payload = env({"item": [{"thscode": "600519.SH", "item": bars()}]})
    rows = F.fetch_ohlcv("600519.SH", "2020-01-01", "2020-02-01", "k",
                         interval="1w", http_get=spy(payload, calls))
    assert "/api/a-share/prices/historical-batch" in calls[0]["url"]
    q = qs(calls[0]["url"])
    assert q["interval"] == ["1w"] and q["thscodes"] == ["600519.SH"]
    assert "instrument" not in rows[0]


def test_batch_history_maps_instrument_and_supports_all_eod_types():
    payload = env({"item": [
        {"thscode": "600519.SH", "item": bars()},
        {"thscode": "000001.SZ", "item": []},
    ]})
    calls = []
    rows = F.fetch_ohlcv_batch("a-share", "600519.SH,000001.SZ", "2020-01-01", "2020-02-01",
                               "k", interval="1w", http_get=spy(payload, calls))
    assert "/api/a-share/prices/historical-batch" in calls[0]["url"]
    q = qs(calls[0]["url"])
    assert q["thscodes"] == ["600519.SH,000001.SZ"] and q["interval"] == ["1w"]
    assert {r["instrument"] for r in rows} == {"600519.SH"}

    calls = []
    F.fetch_ohlcv_batch("a-share-index", "000001.SH,399001.SZ", "2022-01-01", "2023-01-01",
                        "k", http_get=spy(env({"item": [{"thscode": "000001.SH", "item": bars()}]}), calls))
    assert "/api/a-share-index/prices/historical-batch" in calls[0]["url"]

    calls = []
    F.fetch_ohlcv_batch("fund-etf", "510300.SH,159915.SZ", "2022-01-01", "2023-01-01",
                        "k", http_get=spy(env({"item": [{"thscode": "510300.SH", "item": bars()}]}), calls))
    assert "/api/fund/market/historical-batch" in calls[0]["url"]


def test_batch_limits_and_unsupported_types():
    with pytest.raises(F.FuyaoError, match="最多 10 个"):
        F.fetch_ohlcv_batch("a-share", ",".join(f"60000{i}.SH" for i in range(11)),
                            "2020-01-01", "2020-02-01", "k", http_get=spy(env({}), []))
    with pytest.raises(F.FuyaoError, match="不支持批量"):
        F.fetch_ohlcv_batch("futures", "CU2601.SHF", "2020-01-01", "2020-02-01", "k",
                            http_get=spy(env({}), []))


# ---------------------------------------------------------------------------
# 快照
# ---------------------------------------------------------------------------
SNAP_ITEM = {
    "thscode": "600519.SH", "ticker": "600519", "last_price": 1277.8, "open_price": 1252.08,
    "high_price": 1282, "low_price": 1250.21, "prev_price": 1256, "price_change": 21.8,
    "price_change_ratio_pct": 1.735, "volume": 3098875, "turnover": 3937375200,
}


def test_snapshot_a_share_single_and_multi():
    calls = []
    payload = env({"timestamp": F.date_to_ms("2026-12-16"), "item": [SNAP_ITEM]})
    rows = F.fetch_snapshot("a-share", "600519.SH", "k", http_get=spy(payload, calls))
    assert "/api/a-share/prices/snapshot" in calls[0]["url"]
    assert qs(calls[0]["url"])["thscodes"] == ["600519.SH"]
    row = rows[0]
    assert row["date"] == "2026-12-16"
    assert row["close"] == 1277.8 and row["open"] == 1252.08
    assert row["prev_close"] == 1256 and row["close"] == 1277.8
    assert "instrument" not in row

    calls = []
    payload = env({"timestamp": F.date_to_ms("2026-12-16"), "item": [
        SNAP_ITEM, {**SNAP_ITEM, "thscode": "000001.SZ"},
    ]})
    rows = F.fetch_snapshot("a-share", "600519.SH,000001.SZ", "k", http_get=spy(payload, calls))
    assert {r["instrument"] for r in rows} == {"600519.SH", "000001.SZ"}


def test_snapshot_index_and_fund_routes():
    calls = []
    F.fetch_snapshot("a-share-index", "000001.SH", "k",
                     http_get=spy(env({"timestamp": 1, "item": [{**SNAP_ITEM, "thscode": "000001.SH"}]}), calls))
    assert "/api/a-share-index/prices/snapshot" in calls[0]["url"]

    calls = []
    F.fetch_snapshot("fund-etf", "510300.SH,161725.SZ", "k",
                     http_get=spy(env({"timestamp": 1, "item": [
                         {**SNAP_ITEM, "thscode": "510300.SH"}, {**SNAP_ITEM, "thscode": "161725.SZ"},
                     ]}), calls))
    assert "/api/fund/market/snapshot" in calls[0]["url"]
    assert qs(calls[0]["url"])["thscode"] == ["510300.SH,161725.SZ"]
    with pytest.raises(F.FuyaoError, match="不支持快照"):
        F.fetch_snapshot("futures", "CU2601.SHF", "k", http_get=spy(env({}), []))


def test_snapshot_empty_and_type_mismatch():
    with pytest.raises(F.FuyaoError, match="无有效报价"):
        F.fetch_snapshot("fund-etf", "600519.SH", "k", http_get=spy(env({"timestamp": 1, "item": []}), []))
    with pytest.raises(F.FuyaoError, match="不支持快照"):
        F.fetch_snapshot("options", "x", "k", http_get=spy(env({}), []))


# ---------------------------------------------------------------------------
# 分时
# ---------------------------------------------------------------------------
def test_futures_intraday_maps_points_and_params():
    calls = []
    ts = F.date_to_ms("2026-01-09") + (9 * 3600 + 30 * 60) * 1000
    payload = env({"item": [
        {"timestamp": ts, "price": 78200, "volume": 12, "turnover": 4692000},
        {"timestamp": ts + 60000, "price": None, "volume": 0, "turnover": 0},
    ]})
    rows = F.fetch_intraday("futures", "CU2601.SHF", "k", session="post_market",
                            http_get=spy(payload, calls))
    assert "/api/futures/prices/intraday" in calls[0]["url"]
    q = qs(calls[0]["url"])
    assert q["session"] == ["post_market"] and q["trade_date"] == ["0"]
    assert len(rows) == 1
    assert rows[0]["date"] == "2026-01-09 09:30:00"
    assert rows[0]["open"] == rows[0]["high"] == rows[0]["low"] == rows[0]["close"] == 78200
    assert set(rows[0]) == {"date", "open", "high", "low", "close", "volume"}


def test_options_intraday_route_and_validation():
    ts = F.date_to_ms("2026-09-10")
    calls = []
    rows = F.fetch_intraday("options", "IO2601-C-4000.CFE", "k",
                            http_get=spy(env({"item": [{"timestamp": ts, "price": 35.2,
                                                        "volume": 12, "turnover": 42240}]}), calls))
    assert "/api/options/prices/intraday" in calls[0]["url"]
    assert rows[0]["date"].startswith("2026-09-10")
    with pytest.raises(F.FuyaoError, match="仅支持当前交易日"):
        F.fetch_intraday("futures", "CU2601.SHF", "k", trade_date="20260109",
                         http_get=spy(env({}), []))
    with pytest.raises(F.FuyaoError, match="不支持分时"):
        F.fetch_intraday("a-share", "600519.SH", "k", http_get=spy(env({}), []))
    with pytest.raises(F.FuyaoError, match="单个"):
        F.fetch_intraday("futures", "CU2601.SHF,AL2601.SHF", "k", http_get=spy(env({}), []))


# ---------------------------------------------------------------------------
# 端点集成：所有模式落盘 + 响应字段
# ---------------------------------------------------------------------------
@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "DATA_DIR", tmp_path)
    return tmp_path


def test_endpoint_futures_history_and_intraday(data_dir, monkeypatch):
    daily = env({"item": [{
        "timestamp": F.date_to_ms("2020-01-02"), "open_price": 78000, "high_price": 78400,
        "low_price": 77800, "close_price": 78200, "volume": 120000,
        "turnover": 46920000000, "open_interest": 150000,
    }]})
    monkeypatch.setattr(F, "_http_get", spy(daily, []))
    r = client.post("/api/data/fuyao/fetch", json={
        "thscode": "CU2601.SHF", "asset_type": "futures", "mode": "history",
        "start": "", "end": "", "filename": "cu.csv", "api_key": "k",
    })
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["ok"] and d["asset_type"] == "futures" and d["mode"] == "history"
    assert d["rows"] == 1 and "open_interest" in d["columns"]
    assert d["session"] is None and d["batch"] is False
    assert (data_dir / "cu.csv").exists()
    assert "report" in d

    ts = F.date_to_ms("2026-01-09") + 3600000
    monkeypatch.setattr(F, "_http_get", spy(env({"item": [
        {"timestamp": ts, "price": 78200, "volume": 12, "turnover": 4692000},
    ]}), []))
    r = client.post("/api/data/fuyao/fetch", json={
        "thscode": "CU2601.SHF", "asset_type": "futures", "mode": "intraday",
        "session": "intraday", "filename": "cu_intraday.csv", "api_key": "k",
    })
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["mode"] == "intraday" and d["session"] == "intraday" and d["trade_date"] == "0"
    assert d["rows"] == 1 and (data_dir / "cu_intraday.csv").exists()


def test_endpoint_snapshot_and_batch(data_dir, monkeypatch):
    monkeypatch.setattr(F, "_http_get", spy(env({
        "timestamp": F.date_to_ms("2026-12-16"),
        "item": [SNAP_ITEM, {**SNAP_ITEM, "thscode": "000001.SZ"}],
    }), []))
    r = client.post("/api/data/fuyao/fetch", json={
        "thscode": "600519.SH,000001.SZ", "asset_type": "a-share", "mode": "snapshot",
        "filename": "snap.csv", "api_key": "k",
    })
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["mode"] == "snapshot" and d["rows"] == 2 and "instrument" in d["columns"]
    assert (data_dir / "snap.csv").exists()

    monkeypatch.setattr(F, "_http_get", spy(env({"item": [
        {"thscode": "600519.SH", "item": bars()},
        {"thscode": "000001.SZ", "item": bars()},
    ]}), []))
    r = client.post("/api/data/fuyao/fetch", json={
        "thscode": "600519.SH,000001.SZ", "asset_type": "a-share", "mode": "history",
        "batch": True, "start": "2020-01-01", "end": "2020-02-01",
        "filename": "panel.csv", "api_key": "k",
    })
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["batch"] is True and d["rows"] == 4 and "instrument" in d["columns"]
    assert (data_dir / "panel.csv").exists()


def test_endpoint_rejects_bad_combinations(data_dir, monkeypatch):
    # 资产类型 / 模式非法 → 422
    assert client.post("/api/data/fuyao/fetch", json={
        "thscode": "x", "asset_type": "crypto", "api_key": "k",
    }).status_code == 422
    assert client.post("/api/data/fuyao/fetch", json={
        "thscode": "x", "mode": "tick", "api_key": "k",
    }).status_code == 422
    # 单标的模式传多个代码 → 400
    r = client.post("/api/data/fuyao/fetch", json={
        "thscode": "600519.SH,000001.SZ", "asset_type": "a-share", "mode": "history",
        "start": "2020-01-01", "end": "2020-02-01", "api_key": "k",
    })
    assert r.status_code == 400 and "批量模式" in r.json()["detail"]
    # 分时多代码 → 400
    r = client.post("/api/data/fuyao/fetch", json={
        "thscode": "CU2601.SHF,AL2601.SHF", "asset_type": "futures", "mode": "intraday",
        "api_key": "k",
    })
    assert r.status_code == 400 and "单个" in r.json()["detail"]
    # search 过滤器非法 → 422
    r = client.post("/api/data/fuyao/search", json={
        "q": "茅台", "api_key": "k", "exchange": "INVALID",
    })
    assert r.status_code == 422
