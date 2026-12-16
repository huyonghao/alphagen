"""
白金迭代第 2 轮：让强基线（Alpha158+LGBM）的训练结果出现在结果列表中。

此前 pool_list 只 glob *_pool.json，而基线产物命名 alpha158_lgbm_*.json 且无 exprs，
导致"要超越的目标"在前端完全不可见。本测试守护两类产物的识别与正确映射。
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from web.api import main as main_mod
from web.api.main import app

client = TestClient(app)


@pytest.fixture
def out_dir(tmp_path, monkeypatch):
    """把 OUT_DIR 重定向到临时目录，构造两类真实产物。"""
    monkeypatch.setattr(main_mod, "OUT_DIR", tmp_path)
    # 因子池产物
    (tmp_path / "rl_pool.json").write_text(json.dumps({
        "exprs": ["Ref($close, 20)", "Mean($close, 10)"],
        "weights": [0.6, 0.4], "ics_ret": [0.12, 0.09],
        "best_ic_ret": 0.1345, "eval_cnt": 120, "method": "single_asset_rl",
        "trade_metrics": {"total_return": 0.31, "max_drawdown": -0.12,
                          "annual_return": 0.29, "sharpe": 1.4, "win_rate": 0.55},
    }))
    # 强基线产物（含 top_features，无 exprs）
    (tmp_path / "alpha158_lgbm_single.json").write_text(json.dumps({
        "oos_ic": 0.1200, "oos_rank_ic": 0.0922, "n_oos": 800,
        "top_features": [["RSQR5", 0.31], ["IMXD20", 0.22], ["CORR10", 0.15]],
    }))
    # Naive 基线产物（无 exprs、无 top_features，恒定信号 IC=0）
    (tmp_path / "naive_single.json").write_text(json.dumps({
        "method": "naive", "model": "buy-and-hold", "mode": "single",
        "oos_ic": 0.0, "oos_rank_ic": 0.0, "n_oos": 500,
        "total_return": 0.25, "annual_return": 0.12, "annual_vol": 0.18,
        "sharpe": 0.67, "max_drawdown": -0.15,
        "compare_note": "Naive 为恒定信号（IC 恒为 0），请用收益/回撤对比。",
    }))
    return tmp_path


def test_pool_list_includes_baseline(out_dir):
    items = client.get("/api/pool/list").json()["items"]
    by_name = {i["name"]: i for i in items}
    assert "rl_pool.json" in by_name
    assert "alpha158_lgbm_single.json" in by_name
    base = by_name["alpha158_lgbm_single.json"]
    assert base["kind"] == "baseline"
    assert base["best_ic"] == pytest.approx(0.12)
    assert base["size"] == 3  # 3 个 top_features
    pool = by_name["rl_pool.json"]
    assert pool["kind"] == "pool"
    assert pool["size"] == 2


def test_pool_detail_baseline_maps_features(out_dir):
    d = client.get("/api/pool/detail", params={"path": str(out_dir / "alpha158_lgbm_single.json")}).json()
    assert d["kind"] == "baseline"
    assert d["best_ic"] == pytest.approx(0.12)
    assert d["eval_cnt"] == 800
    assert len(d["rows"]) == 3
    assert d["rows"][0]["expr"] == "RSQR5"
    assert d["rows"][0]["weight"] == pytest.approx(0.31)


def test_pool_detail_pool_unchanged(out_dir):
    d = client.get("/api/pool/detail", params={"path": str(out_dir / "rl_pool.json")}).json()
    assert d["kind"] == "pool"
    assert d["best_ic"] == pytest.approx(0.1345)
    assert len(d["rows"]) == 2
    assert d["rows"][0]["expr"] == "Ref($close, 20)"


def test_pool_list_naive_metric_label_not_ic(out_dir):
    """Naive 的年化收益不得被标注成 IC，避免 KPI 混口径误读。"""
    items = client.get("/api/pool/list").json()["items"]
    by_name = {i["name"]: i for i in items}
    naive = by_name["naive_single.json"]
    assert naive["kind"] == "baseline"
    assert naive["metric_label"] == "年化收益"
    assert naive["best_ic"] == pytest.approx(0.12)  # annual_return, not IC
    # 真正的挖掘池与 LGBM 仍标注 IC
    assert by_name["rl_pool.json"]["metric_label"] == "IC"
    assert by_name["alpha158_lgbm_single.json"]["metric_label"] == "IC"


def test_pool_list_exposes_real_trade_metrics(out_dir):
    """真实落盘的收益/回撤必须在列表可见；无字段的旧产物应为 None 而非编造。"""
    items = client.get("/api/pool/list").json()["items"]
    by_name = {i["name"]: i for i in items}
    pool = by_name["rl_pool.json"]
    assert pool["total_return"] == pytest.approx(0.31)
    assert pool["max_drawdown"] == pytest.approx(-0.12)
    naive = by_name["naive_single.json"]
    assert naive["total_return"] == pytest.approx(0.25)
    assert naive["max_drawdown"] == pytest.approx(-0.15)
    # LGBM 旧产物无 trade_metrics → None，前端显示「—」
    lgbm = by_name["alpha158_lgbm_single.json"]
    assert lgbm["total_return"] is None


def test_pool_detail_exposes_trade_metrics(out_dir):
    blocks = client.get("/api/pool/detail", params={"path": str(out_dir / "rl_pool.json")}).json()
    tm = blocks["trade_metrics"]
    assert tm["total_return"] == pytest.approx(0.31)
    assert tm["max_drawdown"] == pytest.approx(-0.12)
    # Naive 顶层收益也应映射到同一字段，前端无需区分来源
    nb = client.get("/api/pool/detail", params={"path": str(out_dir / "naive_single.json")}).json()
    assert nb["trade_metrics"]["total_return"] == pytest.approx(0.25)
    assert nb["trade_metrics"]["max_drawdown"] == pytest.approx(-0.15)


def test_compare_items_use_real_metrics_only():
    """方法对比只用真实产物指标：无产物为 None，Naive 的 IC 按定义为 0，绝不出现示意值。"""
    items = client.get("/api/methods/compare").json()["items"]
    assert len(items) == 5
    tags = {it["tag"] for it in items}
    assert tags == {"single_asset", "gp", "llm", "alpha158_lgbm", "naive"}
    for it in items:
        assert isinstance(it.get("has_real_data"), bool)
        if it.get("ic") is not None:
            assert isinstance(it["ic"], (int, float))
        if it.get("total_return") is not None:
            assert isinstance(it["total_return"], (int, float))
        if it.get("max_drawdown") is not None:
            assert isinstance(it["max_drawdown"], (int, float))
            assert it["max_drawdown"] <= 0
    # Naive 恒定信号：IC/RankIC 按定义为 0（真实性质，不是示意值）
    naive = next(it for it in items if it["tag"] == "naive")
    assert naive["ic"] == 0.0 and naive["rank_ic"] == 0.0


def test_pool_detail_naive_not_empty(out_dir):
    """Naive 产物点开不得空白/归为 unknown，应以收益风险指标作明细，且不伪装成 IC。"""
    d = client.get("/api/pool/detail", params={"path": str(out_dir / "naive_single.json")}).json()
    assert d["kind"] == "baseline"
    assert d["method"] == "naive"
    assert d["metric_label"] == "年化收益"
    assert d["best_ic"] is None  # 恒定信号无 IC，不填以免被当 IC
    assert d["eval_cnt"] == 500
    assert "恒定信号" in d["note"]
    assert len(d["rows"]) == 5
    assert d["rows"][0]["expr"].startswith("累计收益")
    assert d["rows"][0]["weight"] == pytest.approx(0.25)
    assert all(r["ic"] is None for r in d["rows"])


def test_pool_list_dedup(out_dir):
    """两处 glob 命中同一文件时不应重复（此处文件只匹配一次，守护去重逻辑）。"""
    items = client.get("/api/pool/list").json()["items"]
    paths = [i["path"] for i in items]
    assert len(paths) == len(set(paths))


def test_compare_aggregates_real_experiment_results(tmp_path, monkeypatch):
    """有真实实验清单时，方法对比从 result 聚合真实指标，而非任何示意值。"""
    monkeypatch.setattr(main_mod, "OUT_DIR", tmp_path)
    exp_dir = tmp_path / "experiments" / "gp_run1"
    exp_dir.mkdir(parents=True)
    (exp_dir / "experiment.json").write_text(json.dumps({
        "schema_version": 1, "status": "finished",
        "started_at": "2026-01-01T00:00:00+00:00", "finished_at": "2026-01-01T00:10:00+00:00",
        "parameters": {"method": "gp", "mode": "single"},
        "result": {
            "best_ic_ret": 0.0777, "rank_ic": 0.0666,
            "trade_metrics": {"total_return": 0.1234, "max_drawdown": -0.0456},
        },
    }))
    items = {it["tag"]: it for it in client.get("/api/methods/compare").json()["items"]}
    gp = items["gp"]
    assert gp["has_real_data"] is True
    assert gp["ic"] == pytest.approx(0.0777)
    assert gp["rank_ic"] == pytest.approx(0.0666)
    assert gp["total_return"] == pytest.approx(0.1234)
    assert gp["max_drawdown"] == pytest.approx(-0.0456)
    # 未运行的方法保持 None，不编造
    assert items["llm"]["has_real_data"] is False
    assert items["llm"]["ic"] is None
    assert items["llm"]["total_return"] is None


def test_compare_resolves_rl_algorithm_key_and_naive_run_dir(tmp_path, monkeypatch):
    """真实落盘口径：RL 用 parameters.algorithm，Naive 无 method 参数只有目录名。"""
    monkeypatch.setattr(main_mod, "OUT_DIR", tmp_path)
    # RL：train.py 落盘 parameters.algorithm = single_asset_rl
    rl_dir = tmp_path / "experiments" / "single_asset_rl_run1"
    rl_dir.mkdir(parents=True)
    (rl_dir / "experiment.json").write_text(json.dumps({
        "schema_version": 1, "status": "finished",
        "started_at": "2026-01-02T00:00:00+00:00", "finished_at": "2026-01-02T00:10:00+00:00",
        "parameters": {"algorithm": "single_asset_rl", "mode": "single"},
        "result": {"oos_ic": 0.0911, "trade_metrics": {"total_return": 0.2222, "max_drawdown": -0.0333}},
    }))
    # Naive：naive_baseline.py 的 params 无 method 键，方法体现在实验目录名
    naive_dir = tmp_path / "experiments" / "naive_single_run1"
    naive_dir.mkdir(parents=True)
    (naive_dir / "experiment.json").write_text(json.dumps({
        "schema_version": 1, "status": "finished",
        "started_at": "2026-01-03T00:00:00+00:00", "finished_at": "2026-01-03T00:10:00+00:00",
        "parameters": {"mode": "single", "holding_period": 5},
        "result": {"annual_return": 0.0888, "trade_metrics": {"total_return": 0.1999, "max_drawdown": -0.0777}},
    }))
    items = {it["tag"]: it for it in client.get("/api/methods/compare").json()["items"]}
    # RL 通过 algorithm 键命中，且 oos_ic / trade_metrics 真实值被聚合
    assert items["single_asset"]["has_real_data"] is True
    assert items["single_asset"]["ic"] == pytest.approx(0.0911)
    assert items["single_asset"]["total_return"] == pytest.approx(0.2222)
    assert items["single_asset"]["max_drawdown"] == pytest.approx(-0.0333)
    # Naive 通过目录名命中；IC 按定义为 0，收益/回撤取真实产物
    assert items["naive"]["has_real_data"] is True
    assert items["naive"]["ic"] == 0.0
    assert items["naive"]["total_return"] == pytest.approx(0.1999)
    assert items["naive"]["max_drawdown"] == pytest.approx(-0.0777)
