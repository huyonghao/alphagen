"""扩展能力回归测试：PBO/DSR、公司行为、股票池、市场规则、撮合标定、
因子知识库、异步任务队列及对应 API。"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from single_asset.robustness import (
    analyze_strategy_returns,
    deflated_sharpe_ratio,
    probability_of_backtest_overfitting,
)
from single_asset.corporate_actions import (
    CorporateActionError,
    apply_corporate_actions,
    corporate_action_summary,
    validate_corporate_actions,
)
from single_asset.universe import (
    UniverseError,
    apply_point_in_time_universe,
    build_point_in_time_panel,
    survivorship_bias_report,
    validate_universe,
)
from single_asset.markets import (
    MarketError,
    get_market,
    list_markets,
    market_fees,
    round_lot,
    validate_market_frame,
    validate_price_limit,
)
from single_asset.execution import (
    calibrate_market_impact,
    predict_impact_bps,
    simulate_execution,
)
from single_asset.knowledge_base import FactorKnowledgeBase, KnowledgeBaseError
from web.api.task_queue import PersistentTaskQueue, QueueFullError
from web.api import main as main_mod
from web.api.main import app

client = TestClient(app)


# ---------------------------------------------------------------------------
# 1. PBO / Deflated Sharpe
# ---------------------------------------------------------------------------
def test_pbo_identifies_noise_matrix():
    rng = np.random.default_rng(7)
    noise = rng.normal(0.0, 0.01, size=(240, 8))
    report = probability_of_backtest_overfitting(noise, n_splits=8)
    assert 0.0 <= report["pbo"] <= 1.0
    assert report["n_combinations"] == 70
    assert report["n_trials"] == 8
    # 纯噪音下样本内最优在样本外应显著退化
    assert report["pbo"] >= 0.2


def test_pbo_requires_matrix_and_validation():
    with pytest.raises(ValueError):
        probability_of_backtest_overfitting(np.zeros((100, 1)))
    with pytest.raises(ValueError):
        probability_of_backtest_overfitting(np.zeros((100, 4)), n_splits=3)
    with pytest.raises(ValueError):
        probability_of_backtest_overfitting(np.zeros((4, 4)), n_splits=8)


def test_deflated_sharpe_penalizes_multiple_testing():
    single = deflated_sharpe_ratio(1.5, 500, n_trials=1, skew=-0.2, kurtosis=4.0)
    many = deflated_sharpe_ratio(1.5, 500, n_trials=200, skew=-0.2, kurtosis=4.0)
    assert single["deflated_sharpe"] >= many["deflated_sharpe"]
    assert many["expected_max_sharpe"] > single["expected_max_sharpe"] == 0.0
    assert 0.0 <= many["deflated_sharpe"] <= 1.0
    with pytest.raises(ValueError):
        deflated_sharpe_ratio(1.0, 1, 1)
    with pytest.raises(ValueError):
        deflated_sharpe_ratio(1.0, 10, 0)


def test_analyze_returns_1d_and_2d():
    rng = np.random.default_rng(3)
    series = rng.normal(0.001, 0.01, 300)
    one = analyze_strategy_returns(series, n_trials=3)
    assert one["pbo"] is None
    assert one["n_series"] == 1
    assert 0.0 <= one["dsr"]["deflated_sharpe"] <= 1.0

    matrix = rng.normal(0.0005, 0.01, size=(200, 5))
    matrix[:, 0] += 0.002  # 一个持续占优的策略
    two = analyze_strategy_returns(matrix, n_trials=5)
    assert 0.0 <= two["pbo"]["pbo"] <= 1.0
    assert two["best_series_index"] == 0
    assert two["n_obs"] == 200


def test_robustness_api():
    rng = np.random.default_rng(5)
    mat = rng.normal(0, 0.01, size=(120, 4)).tolist()
    r = client.post("/api/robustness/analyze", json={"returns": mat, "n_trials": 4})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "pbo" in body["result"] and body["result"]["pbo"]["n_splits"] == 8
    bad = client.post("/api/robustness/analyze", json={"returns": "not-a-series"})
    assert bad.status_code == 400


# ---------------------------------------------------------------------------
# 2. 公司行为与复权
# ---------------------------------------------------------------------------
def _price_frame():
    return pd.DataFrame({
        "date": pd.date_range("2020-01-01", periods=5, freq="B"),
        "open": [10.0, 10.0, 10.0, 10.0, 10.0],
        "high": [10.0] * 5, "low": [10.0] * 5,
        "close": [10.0, 10.0, 10.0, 10.0, 10.0],
        "volume": [100.0] * 5,
    })


def test_split_forward_and_backward_adjustment():
    df = _price_frame()
    actions = pd.DataFrame([{"date": "2020-01-03", "action_type": "split", "ratio": 2.0}])
    forward = apply_corporate_actions(df, actions, method="forward")
    # 除权日前价格减半，除权日及之后保持
    assert forward.loc[0, "close"] == pytest.approx(5.0)
    assert forward.loc[2, "close"] == pytest.approx(10.0)
    assert forward.loc[0, "volume"] == pytest.approx(200.0)
    backward = apply_corporate_actions(df, actions, method="backward")
    # 后复权保持最早价格，后续价格翻倍
    assert backward.loc[0, "close"] == pytest.approx(10.0)
    assert backward.loc[2, "close"] == pytest.approx(20.0)


def test_dividend_adjustment_uses_prev_close():
    df = _price_frame()
    actions = pd.DataFrame([{"date": "2020-01-03", "action_type": "dividend", "cash": 1.0}])
    out = apply_corporate_actions(df, actions, method="forward")
    # 每股分红 1 元 / 前收 10 元 -> 除权日前价格 * 0.9
    assert out.loc[0, "close"] == pytest.approx(9.0)
    assert out.loc[3, "close"] == pytest.approx(10.0)


def test_panel_corporate_actions_symbol_scoped():
    frame = pd.DataFrame({
        "date": list(pd.date_range("2020-01-01", periods=3, freq="B")) * 2,
        "instrument": ["A"] * 3 + ["B"] * 3,
        "open": [10.0] * 6, "high": [10.0] * 6, "low": [10.0] * 6,
        "close": [10.0] * 6, "volume": [100.0] * 6,
    })
    actions = pd.DataFrame([
        {"date": "2020-01-02", "symbol": "A", "action_type": "split", "ratio": 2.0},
        {"date": "2020-01-02", "symbol": "B", "action_type": "dividend", "cash": 1.0},
    ])
    out = apply_corporate_actions(frame, actions, method="forward")
    a = out[out["instrument"] == "A"].reset_index(drop=True)
    b = out[out["instrument"] == "B"].reset_index(drop=True)
    assert a.loc[0, "close"] == pytest.approx(5.0)
    assert b.loc[0, "close"] == pytest.approx(9.0)
    summary = corporate_action_summary(frame, actions)
    assert summary["n_events"] == 2
    assert summary["types"]["split"] == 1


def test_corporate_action_validation_errors():
    with pytest.raises(CorporateActionError):
        validate_corporate_actions(pd.DataFrame())
    with pytest.raises(CorporateActionError):
        validate_corporate_actions(pd.DataFrame([{"date": "bad", "action_type": "split"}]))
    with pytest.raises(CorporateActionError):
        validate_corporate_actions(pd.DataFrame([{"date": "2020-01-01", "action_type": "unknown"}]))
    with pytest.raises(CorporateActionError):
        validate_corporate_actions(pd.DataFrame([{"date": "2020-01-01", "action_type": "split", "ratio": -1}]))
    with pytest.raises(CorporateActionError):
        apply_corporate_actions(_price_frame(), pd.DataFrame([{"date": "2020-01-02", "action_type": "split", "ratio": 2}]), method="none")


# ---------------------------------------------------------------------------
# 3. 历史股票池与幸存者偏差
# ---------------------------------------------------------------------------
def _panel():
    dates = pd.bdate_range("2020-01-01", periods=10)
    rows = []
    for sym in ("A", "B"):
        for d in dates:
            rows.append({"date": d, "instrument": sym, "close": 10.0, "open": 10.0,
                         "high": 10.0, "low": 10.0, "volume": 100.0})
    return pd.DataFrame(rows)


def test_universe_filter_keeps_delisted_history():
    panel = _panel()
    universe = pd.DataFrame([
        {"symbol": "A", "list_date": "2020-01-01", "delist_date": None},
        {"symbol": "B", "list_date": "2020-01-01", "delist_date": "2020-01-03"},
    ])
    filtered, stats = apply_point_in_time_universe(panel, universe)
    b_dates = filtered[filtered["instrument"] == "B"]["date"]
    assert len(b_dates) == 3
    assert stats["rows_dropped_after_delist"] > 0
    assert stats["symbols_after"] == 2
    report = survivorship_bias_report(panel, universe)
    assert report["delisted_symbols_in_universe"] == 1
    assert report["delisted_symbols_in_data"] == 1
    assert report["survivorship_bias_exposed"] is False


def test_survivorship_bias_detected_when_delisted_missing():
    panel = _panel()
    panel = panel[panel["instrument"] == "A"]
    universe = pd.DataFrame([
        {"symbol": "A", "list_date": "2020-01-01", "delist_date": None},
        {"symbol": "B", "list_date": "2020-01-01", "delist_date": "2020-01-05"},
    ])
    report = survivorship_bias_report(panel, universe)
    assert report["survivorship_bias_exposed"] is True
    assert report["delisted_symbols_in_data"] == 0


def test_universe_validation_and_build_pipeline():
    with pytest.raises(UniverseError):
        validate_universe(pd.DataFrame())
    with pytest.raises(UniverseError):
        validate_universe(pd.DataFrame([{"symbol": "A", "list_date": "2020-02-01", "delist_date": "2020-01-01"}]))
    with pytest.raises(UniverseError):
        validate_universe(pd.DataFrame([{"symbol": "A"}, {"symbol": "A"}]))
    panel = _panel()
    universe = pd.DataFrame([{"symbol": "A", "list_date": "2020-01-01", "delist_date": None}])
    actions = pd.DataFrame([{"date": "2020-01-06", "symbol": "A", "action_type": "split", "ratio": 2.0}])
    governed, report = build_point_in_time_panel(panel, universe, actions, adjustment="forward")
    assert report["corporate_actions"]["n_events"] == 1
    assert report["rows_final"] == len(governed)
    assert set(governed["instrument"]) == {"A"}


# ---------------------------------------------------------------------------
# 4. 多市场规则
# ---------------------------------------------------------------------------
def test_markets_catalog_and_rules():
    codes = {m["code"] for m in list_markets()}
    assert {"CN", "HK", "US"} <= codes
    with pytest.raises(MarketError):
        get_market("XX")
    assert round_lot(250, "CN") == 200
    assert round_lot(250, "US") == 250
    assert validate_price_limit("buy", 11.5, 10.0, "CN") is not None
    assert validate_price_limit("buy", 10.5, 10.0, "CN") is None
    assert validate_price_limit("buy", 50.0, 10.0, "US") is None
    buy_fee = market_fees("buy", 10000, "CN")
    sell_fee = market_fees("sell", 10000, "CN")
    assert buy_fee["stamp_duty"] == 0.0
    assert sell_fee["stamp_duty"] == pytest.approx(5.0)
    assert buy_fee["commission"] == pytest.approx(5.0)
    report = validate_market_frame(_panel().iloc[:, 1:] if False else _panel(), "CN")
    assert report["ok"] is True
    weekend = pd.DataFrame([{"date": "2020-01-04", "open": 1, "high": 1, "low": 1, "close": 1}])
    assert validate_market_frame(weekend, "CN")["ok"] is False


# ---------------------------------------------------------------------------
# 5. 撮合与冲击模型
# ---------------------------------------------------------------------------
def test_impact_calibration_recovers_parameters():
    p = np.linspace(0.01, 0.3, 20)
    s = 2.0 + 3.0 * np.sqrt(p) + 0.5 * p
    trades = pd.DataFrame({"participation": p, "slippage_bps": s})
    calib = calibrate_market_impact(trades)
    assert calib["eta"] == pytest.approx(3.0, abs=1e-4)
    assert calib["gamma"] == pytest.approx(0.5, abs=1e-4)
    assert calib["alpha"] == pytest.approx(2.0, abs=1e-4)
    assert calib["r2"] == pytest.approx(1.0, abs=1e-6)
    assert predict_impact_bps(0.04, eta=3.0) == pytest.approx(0.6)
    with pytest.raises(ValueError):
        calibrate_market_impact(pd.DataFrame({"participation": [0.1], "slippage_bps": [1.0]}))


def _bars():
    return pd.DataFrame([
        {"date": "2020-01-02", "symbol": "A", "open": 10.0, "high": 10.5, "low": 9.8, "close": 10.2, "volume": 1000, "prev_close": 10.0},
        {"date": "2020-01-03", "symbol": "A", "open": 10.2, "high": 10.3, "low": 9.0, "close": 9.5, "volume": 500, "prev_close": 10.2},
    ])


def test_execution_partial_fill_lot_and_costs():
    res = simulate_execution(
        [{"date": "2020-01-02", "symbol": "A", "side": "buy", "quantity": 250}],
        _bars(), config={"market": "CN", "participation_rate": 0.1, "slippage_bps": 0.0, "half_spread_bps": 0.0},
    )
    assert res["summary"]["n_fills"] == 1
    fill = res["fills"][0]
    # 最小交易单位 100 股取整 -> 可成交上限 min(200, 100) = 100 股；剩余 150 未成交
    assert fill["quantity"] == 100
    assert res["summary"]["n_unfilled"] == 1
    assert res["unfilled"][0]["unfilled_quantity"] == pytest.approx(150)
    assert res["summary"]["total_fees"] > 0
    assert res["market"] == "CN" and res["currency"] == "CNY"


def test_execution_limit_order_and_price_limit():
    res = simulate_execution(
        [{"date": "2020-01-02", "symbol": "A", "side": "buy", "quantity": 100,
          "order_type": "limit", "limit_price": 9.9}],
        _bars(), config={"market": "CN"},
    )
    # 最低价 9.8 <= 9.9，可成交；成交价 = min(open 10.0, limit 9.9) = 9.9
    assert res["summary"]["n_fills"] == 1
    assert res["fills"][0]["reference_price"] == pytest.approx(9.9)

    no_fill = simulate_execution(
        [{"date": "2020-01-02", "symbol": "A", "side": "buy", "quantity": 100,
          "order_type": "limit", "limit_price": 9.0}],
        _bars(), config={"market": "CN"},
    )
    assert no_fill["summary"]["n_fills"] == 0
    assert "限价未触达" in no_fill["unfilled"][0]["reason"]

    rejected = simulate_execution(
        [{"date": "2020-01-03", "symbol": "A", "side": "buy", "quantity": 100,
          "prev_close": 10.0}],
        _bars(), config={"market": "CN", "enforce_price_limit": True},
    )
    # open 10.2 相对 prev_close 10.0 接近涨停 11.0，不触发；使用 1 月 3 日 prev_close=10.2 时 open 10.2 合法
    assert rejected["summary"]["n_orders"] == 1

    assert simulate_execution(
        [{"date": "2020-01-02", "symbol": "A", "side": "buy", "quantity": 100}],
        _bars(), config={"market": "US", "enforce_lot_size": False},
    )["currency"] == "USD"


# ---------------------------------------------------------------------------
# 6. 因子知识库
# ---------------------------------------------------------------------------
def test_knowledge_base_crud_search_import(tmp_path):
    kb = FactorKnowledgeBase(tmp_path / "kb.json")
    item = kb.add(name="20日动量", expression="Sub(Div(Ref($close,20),$close),1)",
                  category="momentum", tags="price,momentum", description="经典动量", metrics={"ic": 0.03})
    assert item["id"]
    assert kb.stats()["total"] == 1
    with pytest.raises(KnowledgeBaseError):
        kb.add(name="重复", expression="Sub(Div(Ref($close,20),$close),1)")
    with pytest.raises(KnowledgeBaseError):
        kb.add(name="空表达式", expression="  ")
    found = kb.search("动量")
    assert len(found) == 1
    assert kb.search("momentum")[0]["id"] == item["id"]
    updated = kb.update(item["id"], category="reversal", tags=["x"])
    assert updated["category"] == "reversal" and updated["tags"] == ["x"]
    assert kb.touch(item["id"])["usage_count"] == 1
    pool = {"exprs": ["$close", "Sub(Div(Ref($close,20),$close),1)"], "weights": [1.0, 0.5], "ics_ret": [0.01, 0.02]}
    added = kb.import_pool(pool)
    assert len(added) == 1  # 重复表达式自动跳过
    md = kb.export_markdown()
    assert "因子知识库导出" in md and "$close" in md
    assert kb.delete(item["id"]) is True
    assert kb.delete("missing") is False


# ---------------------------------------------------------------------------
# 7. 异步任务队列
# ---------------------------------------------------------------------------
def test_queue_priority_success_failure_and_cancel(tmp_path):
    import threading

    order = []
    gate = threading.Event()
    started = threading.Event()

    def handler(payload):
        if payload.get("name") == "block":
            started.set()
            gate.wait(timeout=2)
            return {"blocked": True}
        if payload.get("fail"):
            raise RuntimeError("boom")
        order.append(payload["name"])
        return {"echo": payload["name"]}

    q = PersistentTaskQueue(tmp_path / "q", max_workers=1, max_size=5, handlers={"test": handler})
    jb = q.submit("test", {"name": "block"})
    assert started.wait(timeout=2)
    j1 = q.submit("test", {"name": "low"}, priority=0)
    j2 = q.submit("test", {"name": "high"}, priority=5)
    j3 = q.submit("test", {"name": "cancel"})
    cancelled = q.cancel(j3["id"])
    assert cancelled["status"] == "cancelled"
    gate.set()
    assert q.wait(jb["id"], timeout=3)["status"] == "succeeded"
    done2 = q.wait(j2["id"], timeout=3)
    done1 = q.wait(j1["id"], timeout=3)
    assert done2["status"] == "succeeded" and done2["result"]["echo"] == "high"
    assert done1["status"] == "succeeded"
    assert order == ["high", "low"]  # 高优先级先执行
    jfail = q.submit("test", {"name": "f", "fail": True})
    failed = q.wait(jfail["id"], timeout=3)
    assert failed["status"] == "failed" and "boom" in failed["error"]
    assert q.stats()["counts"].get("succeeded") == 3
    q.shutdown(wait=True)


def test_queue_capacity_limit(tmp_path):
    import threading
    gate = threading.Event()

    def handler(payload):
        gate.wait(timeout=2)
        return payload

    q = PersistentTaskQueue(tmp_path / "qfull", max_workers=1, max_size=2, handlers={"test": handler})
    q.submit("test", {})
    q.submit("test", {})
    with pytest.raises(QueueFullError):
        q.submit("test", {})
    gate.set()
    q.shutdown(wait=True)


def test_queue_restore_marks_unfinished_interrupted(tmp_path):
    store = tmp_path / "q2"
    store.mkdir()
    (store / "old.json").write_text(json.dumps({"id": "old", "status": "running", "type": "x"}))
    (store / "done.json").write_text(json.dumps({"id": "done", "status": "succeeded", "type": "x"}))
    q = PersistentTaskQueue(store, max_workers=1, handlers={})
    assert q.get("old")["status"] == "interrupted"
    assert q.get("done")["status"] == "succeeded"
    q.shutdown()


# ---------------------------------------------------------------------------
# 8. API 端点
# ---------------------------------------------------------------------------
def test_api_markets_execution_knowledge_and_queue(tmp_path, monkeypatch):
    r = client.get("/api/markets")
    assert r.status_code == 200 and len(r.json()["items"]) >= 3
    calib = client.post("/api/execution/calibrate", json={"trades": [
        {"participation": 0.02, "slippage_bps": 2.5},
        {"participation": 0.05, "slippage_bps": 4.0},
        {"participation": 0.10, "slippage_bps": 6.0},
    ]})
    assert calib.status_code == 200 and calib.json()["result"]["n_obs"] == 3
    sim = client.post("/api/execution/simulate", json={"config": {"market": "CN"}})
    assert sim.status_code == 200 and sim.json()["result"]["summary"]["n_orders"] == 1

    monkeypatch.setattr(main_mod, "KNOWLEDGE_PATH", tmp_path / "kb_api.json")
    add = client.post("/api/knowledge/add", json={
        "name": "测试因子", "expression": "$close", "category": "other", "tags": "test"
    })
    assert add.status_code == 200
    eid = add.json()["item"]["id"]
    assert client.get("/api/knowledge/list").json()["stats"]["total"] == 1
    assert client.post("/api/knowledge/search", json={"query": "测试"}).json()["items"]
    assert client.post("/api/knowledge/update/%s" % eid, json={"name": "改名"}).status_code == 200
    assert client.get("/api/knowledge/stats").json()["stats"]["total"] == 1
    assert "因子知识库导出" in client.get("/api/knowledge/export").json()["markdown"]
    assert client.delete(f"/api/knowledge/{eid}").status_code == 200
    assert client.delete(f"/api/knowledge/{eid}").status_code == 404
    imp = client.post("/api/knowledge/import_pool", json={"pool": {"exprs": ["$volume"], "weights": [1.0]}})
    assert imp.status_code == 200 and imp.json()["count"] == 1

    monkeypatch.setattr(main_mod, "QUEUE_DIR", tmp_path / "q_api")
    monkeypatch.setattr(main_mod, "_QUEUE", None)
    st = client.get("/api/queue/status")
    assert st.status_code == 200 and st.json()["stats"]["workers"] == 2
    sub = client.post("/api/queue/submit", json={
        "job_type": "robustness", "payload": {"returns": list(np.random.default_rng(0).normal(0, 0.01, 120))}
    })
    assert sub.status_code == 200
    jid = sub.json()["job"]["id"]
    assert client.get(f"/api/queue/job/{jid}").status_code == 200
    if main_mod._QUEUE is not None:
        main_mod._QUEUE.shutdown(wait=True)
    monkeypatch.setattr(main_mod, "_QUEUE", None)


def test_api_corporate_actions_and_universe_apply(tmp_path, monkeypatch):
    monkeypatch.setattr(main_mod, "DATA_DIR", tmp_path)
    panel = pd.DataFrame({
        "date": list(pd.bdate_range("2020-01-01", periods=5)) * 2,
        "instrument": ["A"] * 5 + ["B"] * 5,
        "open": [10.0] * 10, "high": [10.0] * 10, "low": [10.0] * 10,
        "close": [10.0] * 10, "volume": [100.0] * 10,
    })
    panel.to_csv(tmp_path / "panel.csv", index=False)
    r = client.post("/api/data/corporate_actions/apply", json={
        "filename": "panel.csv",
        "actions": [{"date": "2020-01-03", "symbol": "A", "action_type": "split", "ratio": 2.0}],
        "method": "forward", "output": "panel_adj.csv",
    })
    assert r.status_code == 200, r.text
    assert r.json()["summary"]["n_events"] == 1
    assert (tmp_path / "panel_adj.csv").exists()

    pit = client.post("/api/data/universe/apply", json={
        "filename": "panel.csv",
        "universe": [
            {"symbol": "A", "list_date": "2020-01-01", "delist_date": None},
            {"symbol": "B", "list_date": "2020-01-01", "delist_date": "2020-01-03"},
        ],
        "output": "panel_pit.csv",
    })
    assert pit.status_code == 200, pit.text
    assert pit.json()["report"]["universe"]["symbols_after"] == 2
    assert (tmp_path / "panel_pit.csv").exists()
    bad = client.post("/api/data/universe/apply", json={"filename": "panel.csv", "universe": []})
    assert bad.status_code == 400
    bad2 = client.post("/api/data/corporate_actions/apply", json={"filename": "panel.csv", "actions": []})
    assert bad2.status_code == 400


def test_robustness_forwards_max_combinations():
    import numpy as np

    rng = np.random.default_rng(7)
    mat = rng.normal(0.0004, 0.01, (96, 4))
    resp = client.post("/api/robustness/analyze", json={
        "returns": mat.tolist(), "n_trials": 4, "n_splits": 4, "max_combinations": 3,
    })
    assert resp.status_code == 200
    pbo = resp.json()["result"]["pbo"]
    assert pbo["n_combinations"] <= 3


def test_calibration_forwards_custom_column_names():
    trades = [
        {"p": 0.01, "s": 2.0},
        {"p": 0.04, "s": 3.5},
        {"p": 0.09, "s": 5.0},
        {"p": 0.16, "s": 6.8},
    ]
    resp = client.post("/api/execution/calibrate", json={
        "trades": trades, "participation_col": "p", "slippage_col": "s",
    })
    assert resp.status_code == 200
    result = resp.json()["result"]
    assert result["n_obs"] == 4
    assert result["r2"] > 0.9


def test_market_rules_update_validate_and_reset():
    from fastapi.testclient import TestClient
    from web.api.main import app
    from single_asset.markets import reset_market_rules, market_fees

    client = TestClient(app)
    try:
        # 更新 CN 佣金率并校验费用随规则变化
        base_fee = market_fees("buy", 10000, "CN")["commission"]
        resp = client.post("/api/markets/update", json={"code": "CN", "changes": {"commission_rate": 0.001}})
        assert resp.status_code == 200
        item = resp.json()["item"]
        assert item["commission_rate"] == 0.001
        assert market_fees("buy", 10000, "CN")["commission"] == 10.0 and base_fee != 10.0
        # catalog 动态反映覆盖值
        cat = client.get("/api/catalog").json()
        cn = next(m for m in cat["markets"] if m["code"] == "CN")
        assert cn["commission_rate"] == 0.001
        # 节假日字符串解析为列表
        resp = client.post("/api/markets/update", json={
            "code": "CN", "changes": {"holidays": "2020-01-01, 2020-01-02"},
        })
        assert resp.json()["item"]["holidays"] == ["2020-01-01", "2020-01-02"]
        # 非法字段与越界值被拒绝
        assert client.post("/api/markets/update", json={"code": "CN", "changes": {"bogus": 1}}).status_code == 400
        assert client.post("/api/markets/update", json={"code": "CN", "changes": {"lot_size": 0}}).status_code == 400
        assert client.post("/api/markets/update", json={"code": "XX", "changes": {"lot_size": 10}}).status_code == 400
        # 重置
        assert client.post("/api/markets/reset", json={"code": "CN"}).status_code == 200
        assert market_fees("buy", 10000, "CN")["commission"] == base_fee
    finally:
        reset_market_rules()
        from web.api import main as M
        if M.MARKET_RULES_PATH.exists():
            M.MARKET_RULES_PATH.unlink()


def test_backtest_market_cost_model_reflects_market_rules():
    from fastapi.testclient import TestClient
    from web.api.main import app

    client = TestClient(app)
    base = {"open_cost": 0.0015, "close_cost": 0.0015, "z_clip": 3.0, "ann": 252, "n_trials": 1}
    r_flat = client.post("/api/backtest/run", json={
        "params": {**base, "cost_model": "flat"}, "data": "",
    }).json()
    assert r_flat["ok"] and r_flat["cost_detail"]["cost_model"] == "flat"
    r_mkt = client.post("/api/backtest/run", json={
        "params": {**base, "cost_model": "market", "market": "CN", "slippage_bps": 2.0, "capital": 1000000},
        "data": "",
    }).json()
    assert r_mkt["ok"]
    detail = r_mkt["cost_detail"]
    assert detail["cost_model"] == "market" and detail["market"] == "CN"
    assert detail["fees"]["total_fee"] > 0
    assert detail["total_cost"] > 0
    # 未知成本模型给出明确错误
    bad = client.post("/api/backtest/run", json={
        "params": {**base, "cost_model": "nope"}, "data": "",
    }).json()
    assert bad["ok"] is False and "cost_model" in bad["error"]


def test_experiments_list_detail_and_path_guard(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from web.api import main as M

    client = TestClient(M.app)
    root = tmp_path / "out_exp"
    run = root / "20260101" / "run_a"
    run.mkdir(parents=True)
    (run / "experiment.json").write_text(
        '{"schema_version": 1, "status": "completed", "started_at": "2026-01-01T00:00:00Z",'
        ' "finished_at": "2026-01-01T01:00:00Z", "parameters": {"algorithm": "single_asset_rl", "mode": "single"},'
        ' "environment": {"python": "3.15.2"}, "dataset": {"path": "d.csv"},'
        ' "fingerprints": {"parameters_sha256": "abcdef1234567890"}, "result": {"ic": 0.05}, "error": null}',
        encoding="utf-8",
    )
    monkeypatch.setattr(M, "OUT_DIR", root)
    listed = client.get("/api/experiments").json()
    assert listed["total"] == 1
    item = listed["items"][0]
    assert item["run_dir"] == "20260101/run_a"
    assert item["status"] == "completed" and item["parameters"]["algorithm"] == "single_asset_rl"
    # 筛选
    assert client.get("/api/experiments?status=failed").json()["total"] == 0
    assert client.get("/api/experiments?query=run_a").json()["total"] == 1
    # 详情
    detail = client.get("/api/experiments/detail", params={"path": item["path"]})
    assert detail.status_code == 200 and detail.json()["manifest"]["result"]["ic"] == 0.05
    # 越界路径拒绝
    assert client.get("/api/experiments/detail", params={"path": "../../etc/passwd"}).status_code == 400
    assert client.get("/api/experiments/detail", params={"path": "missing.json"}).status_code == 404


def test_train_result_json_line_is_captured():
    from web.api.main import _parse_result_json_line
    from web.api import main as M

    line = "[RESULT_JSON] {\"best_ic\": 0.123, \"pool\": [\"Close\"]}\n"
    parsed = _parse_result_json_line(line)
    assert parsed == {"best_ic": 0.123, "pool": ["Close"]}
    assert _parse_result_json_line("普通日志行") is None
    assert _parse_result_json_line("[RESULT_JSON] not-json") is None
    # 训练任务循环必须把解析结果写回 task["result"]
    import inspect
    src = inspect.getsource(M._run_task)
    assert "_parse_result_json_line" in src
    # train/status 原样返回任务全量字段（含 result）
    task = {"id": "t_fake", "status": "done", "result": {"best_ic": 0.1}, "log": []}
    M.TASKS["t_fake"] = task
    try:
        assert M.train_status("t_fake")["result"] == {"best_ic": 0.1}
    finally:
        M.TASKS.pop("t_fake", None)


def test_task_resource_limits_configurable_from_frontend(tmp_path, monkeypatch):
    from web.api import config_store
    from web.api import main as M

    monkeypatch.setattr(config_store, "STORE_PATH", tmp_path / "runtime_config.json")
    for env in ("ALPHAGEN_MAX_CONCURRENT_TASKS", "ALPHAGEN_TASK_TIMEOUT_SECONDS",
                "ALPHAGEN_TASK_LOG_MAX_BYTES", "ALPHAGEN_TASK_RETENTION_DAYS",
                "ALPHAGEN_TASK_MAX_HISTORY"):
        monkeypatch.delenv(env, raising=False)
    assert M._task_limits() == (1, 21600)
    config_store.save_config({
        "TASK_MAX_CONCURRENT": 3,
        "TASK_TIMEOUT_SECONDS": 120,
        "TASK_LOG_MAX_BYTES": 4096,
        "TASK_RETENTION_DAYS": 7,
        "TASK_MAX_HISTORY": 20,
    })
    assert M._task_limits() == (3, 120)
    assert M._task_log_limit_bytes() == 4096
    assert M._task_retention_limits() == (7, 20)
    # 部署级环境变量仍可覆盖前端配置
    monkeypatch.setenv("ALPHAGEN_MAX_CONCURRENT_TASKS", "2")
    assert M._task_limits()[0] == 2
    # catalog.global_config 暴露全部任务配置键供前端渲染
    from web.api.catalog import CATALOG
    keys = set(config_store.schema_for_catalog())
    assert {"TASK_MAX_CONCURRENT", "TASK_TIMEOUT_SECONDS", "TASK_LOG_MAX_BYTES",
            "TASK_RETENTION_DAYS", "TASK_MAX_HISTORY"} <= keys


def test_queue_backtest_handler_fails_on_engine_error():
    from web.api.main import _queue_backtest_handler
    import threading
    import pytest

    with pytest.raises(RuntimeError):
        _queue_backtest_handler(
            {"params": {"cost_model": "bad"}, "expression": "", "data": ""},
            threading.Event(),
        )


def test_runtime_config_rejects_invalid_values_without_corrupting_store(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from web.api import config_store
    from web.api import main as M

    monkeypatch.setattr(config_store, "STORE_PATH", tmp_path / "runtime_config.json")
    client = TestClient(M.app)
    ok = client.post("/api/config", json={"MAX_EXPR_LENGTH": 18, "TASK_MAX_CONCURRENT": 2})
    assert ok.status_code == 200
    for bad in (
        {"MAX_EXPR_LENGTH": 9999},
        {"MAX_EXPR_LENGTH": "not-a-number"},
        {"MAX_EXPR_LENGTH": True},
        {"TASK_MAX_CONCURRENT": 0},
        {"OPERATORS": []},
        {"DELTA_TIMES": "1,5"},
        {"DELTA_TIMES": ["x"]},
    ):
        resp = client.post("/api/config", json=bad)
        assert resp.status_code == 400, bad
    # 失败的保存不得污染已保存配置
    cfg = config_store.load_config()
    assert cfg["MAX_EXPR_LENGTH"] == 18 and cfg["TASK_MAX_CONCURRENT"] == 2


def test_universe_rejects_inverted_dates_even_with_partial_list_dates():
    import pandas as pd
    from single_asset.universe import UniverseError, validate_universe

    bad = pd.DataFrame({
        "symbol": ["A", "B"],
        "list_date": [pd.Timestamp("2020-01-01"), None],
        "delist_date": [pd.Timestamp("2019-01-01"), pd.Timestamp("2021-01-01")],
    })
    try:
        validate_universe(bad)
    except UniverseError as ex:
        assert "退市日早于上市日" in str(ex)
    else:
        raise AssertionError("部分 list_date 缺失时仍应校验已有上市/退市日组合")


def test_corporate_actions_blank_symbol_column_falls_back_to_all_symbols():
    import pandas as pd
    from single_asset.corporate_actions import apply_corporate_actions

    data = pd.DataFrame({
        "date": pd.bdate_range("2020-01-01", periods=4),
        "symbol": ["A"] * 4,
        "close": [10.0, 10.0, 5.0, 5.0],
    })
    actions = pd.DataFrame({
        "date": ["2020-01-03"],
        "symbol": [None],
        "action_type": ["split"],
        "ratio": [2.0],
    })
    out = apply_corporate_actions(data, actions, method="forward")
    # 前复权：除权日之前的收盘价按 1/2 调整
    assert list(out["close"].round(4)) == [5.0, 5.0, 5.0, 5.0]


def test_experiment_registry_redacts_secrets_and_methods_write_manifests(tmp_path):
    import json
    import numpy as np
    import pandas as pd
    from single_asset.experiment_registry import ExperimentRegistry
    from single_asset import naive_baseline

    reg = ExperimentRegistry.start(tmp_path / "r1", parameters={
        "llm_api_key": "sk-secret", "model": "gpt", "nested": {"api_token": "x", "ok": 1},
    })
    reg.finish(result={"ok": True})
    manifest = json.loads((tmp_path / "r1" / "experiment.json").read_text(encoding="utf-8"))
    assert "llm_api_key" not in manifest["parameters"]
    assert "api_token" not in manifest["parameters"]["nested"]
    assert manifest["parameters"]["model"] == "gpt"

    # Naive CLI 入口应写入 experiments/<name>_<ts>/experiment.json
    n = 120
    close = np.linspace(10, 15, n)
    dates = pd.date_range("2020-01-01", periods=n)
    csv = tmp_path / "single.csv"
    pd.DataFrame({
        "date": dates, "open": close, "high": close * 1.01, "low": close * 0.99,
        "close": close, "volume": 1000.0,
    }).to_csv(csv, index=False)
    out_dir = tmp_path / "out"
    result = naive_baseline.main([
        "--mode", "single", "--data", str(csv), "--save_dir", str(out_dir),
    ])
    exp_path = result["experiment_path"]
    assert exp_path.endswith("experiment.json")
    manifest = json.loads(Path(exp_path).read_text(encoding="utf-8"))
    assert manifest["status"] == "completed"
    assert manifest["parameters"]["mode"] == "single"
    assert manifest["result"]["method"] == "naive"
    # 能被后端实验列表接口扫描（save_dir 在 out 目录下）
    from fastapi.testclient import TestClient
    from web.api import main as M
    monkeypatch_root = tmp_path / "out"
    original = M.OUT_DIR
    M.OUT_DIR = monkeypatch_root
    try:
        listed = TestClient(M.app).get("/api/experiments").json()
        assert listed["total"] == 1
        assert "naive_single" in listed["items"][0]["run_dir"]
    finally:
        M.OUT_DIR = original


def test_robustness_handles_nan_and_single_column_matrix():
    import numpy as np
    from single_asset.robustness import analyze_strategy_returns

    rng = np.random.default_rng(3)
    mat = rng.normal(0.0005, 0.01, (120, 1))
    res = analyze_strategy_returns(mat)
    assert res["pbo"] is None and res["n_series"] == 1
    assert 0.0 <= res["dsr"]["deflated_sharpe"] <= 1.0

    dirty = rng.normal(0.0005, 0.01, (120, 3))
    dirty[5, 1] = np.nan
    dirty[10, 2] = np.inf
    res2 = analyze_strategy_returns(dirty, n_splits=4)
    assert res2["pbo"]["pbo"] >= 0.0
    assert np.isfinite(res2["dsr"]["deflated_sharpe"])
    assert np.isfinite(res2["dsr_best"]["sharpe"])


def test_evaluate_request_rejects_out_of_range_params():
    from fastapi.testclient import TestClient
    from web.api.main import app

    client = TestClient(app)
    base = {"expression": "Close", "data": ""}
    assert client.post("/api/expression/evaluate", json={**base, "target_horizon": 0}).status_code == 422
    assert client.post("/api/expression/evaluate", json={**base, "ic_period": 999}).status_code == 422
    assert client.post("/api/expression/evaluate", json={**base, "max_backtrack_days": 1}).status_code == 422


def test_execution_validates_order_type_and_reports_lot_remainder():
    import pandas as pd
    from single_asset.execution import simulate_execution

    bars = pd.DataFrame({
        "date": ["2020-01-02"], "symbol": ["A"], "open": [10.0], "high": [10.5],
        "low": [9.5], "close": [10.0], "volume": [100000.0],
    })
    try:
        simulate_execution([{"date": "2020-01-02", "symbol": "A", "side": "buy", "quantity": 100, "order_type": "stop"}], bars)
    except ValueError as ex:
        assert "订单类型非法" in str(ex)
    else:
        raise AssertionError("非法订单类型应被拒绝")
    try:
        simulate_execution([{"date": "2020-01-02", "symbol": "A", "side": "buy", "quantity": 100, "order_type": "limit"}], bars)
    except ValueError as ex:
        assert "limit_price" in str(ex)
    else:
        raise AssertionError("限价单缺少限价应被拒绝")

    res = simulate_execution(
        [{"date": "2020-01-02", "symbol": "A", "side": "buy", "quantity": 150, "order_type": "market"}],
        bars, config={"market": "CN", "enforce_lot_size": True},
    )
    assert res["summary"]["filled_quantity"] == 100
    assert res["unfilled"][0]["reason"] == "不足最小交易单位（零股未成交）"
