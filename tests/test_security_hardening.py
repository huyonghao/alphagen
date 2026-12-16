"""安全加固与可靠性回归：路径白名单、密钥脱敏、配置原子写、计算闸门与面板截断。

守护本轮审查发现并修复的边界：
  1) /api/pool/detail 不得读取允许目录外的任意 JSON；
  2) 对外列表/状态接口不泄漏服务器绝对路径；
  3) LLM API Key 不进入命令预览、任务 JSON 与任务查询响应；
  4) 训练 data / save_dir 只允许受控目录；
  5) 运行时配置部分更新不清空其他已保存项，且原子写入；
  6) 重计算接口在并发饱和时快速返回 429；
  7) 回测信号标准化因果、支持滞后，且输出 NW t 统计量；
  8) 队列有终态保留上限且稳健性支持协作取消。
"""
from __future__ import annotations

import json
import threading

import numpy as np
import pytest
from fastapi.testclient import TestClient

from web.api import config_store
from web.api import main as M
from web.api.main import app

client = TestClient(app)


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    out = tmp_path / "out"
    demo = tmp_path / "demo"
    data = tmp_path / "data"
    for d in (out, demo, data):
        d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(M, "OUT_DIR", out)
    monkeypatch.setattr(M, "DEMO_DIR", demo)
    monkeypatch.setattr(M, "DATA_DIR", data)
    return out, demo, data


def test_pool_detail_rejects_paths_outside_allowed_roots(tmp_path, dirs):
    out, demo, _ = dirs
    secret = tmp_path / "secret.json"
    secret.write_text(json.dumps({"exprs": ["secret-expr"]}), encoding="utf-8")
    r = client.get("/api/pool/detail", params={"path": str(secret)})
    assert r.status_code == 404
    assert "secret-expr" not in r.text
    # 允许目录内文件仍可访问（绝对路径与相对标识均可）
    pool = out / "sub" / "rl_pool.json"
    pool.parent.mkdir()
    pool.write_text(json.dumps({"exprs": ["Ref($close,1)"], "weights": [1.0], "ics_ret": [0.1]}), encoding="utf-8")
    for p in (str(pool), "sub/rl_pool.json"):
        d = client.get("/api/pool/detail", params={"path": p})
        assert d.status_code == 200
        assert d.json()["rows"][0]["expr"] == "Ref($close,1)"


def test_pool_list_and_data_list_do_not_leak_absolute_paths(dirs):
    out, _, data = dirs
    (out / "rl_pool.json").write_text(json.dumps({"exprs": ["Mean($close,5)"], "best_ic_ret": 0.1}), encoding="utf-8")
    (data / "upload.csv").write_text("date,open,high,low,close,volume\n", encoding="utf-8")
    items = client.get("/api/pool/list").json()["items"]
    pool_item = next(i for i in items if i["name"] == "rl_pool.json")
    assert pool_item["path"] == "rl_pool.json"
    assert "$close" in client.get("/api/pool/detail", params={"path": pool_item["path"]}).text
    data_items = client.get("/api/data/list").json()["items"]
    assert data_items and data_items[0]["path"] == data_items[0]["name"]
    assert not str(data_items[0]["path"]).startswith("/")


def test_train_dry_run_masks_llm_api_key_and_rejects_unsafe_save_dir(dirs):
    params = {
        "data": "", "mode": "single", "llm_api_key": "sk-very-secret-xyz",
        "llm_model": "gpt", "n_updates": 1, "n_replace": 1, "save_dir": "./out/single_asset",
    }
    d = client.post("/api/train/start", json={"method": "llm_only", "params": params, "dry_run": True}).json()
    assert d["env"]["AG_LLM_API_KEY"] == "***"
    assert "sk-very-secret-xyz" not in json.dumps(d, ensure_ascii=False)

    bad = dict(params, save_dir="/tmp/outside-out")
    r = client.post("/api/train/start", json={"method": "llm_only", "params": bad, "dry_run": True})
    assert r.status_code == 400
    outside_data = dict(params, data="/etc/passwd")
    r = client.post("/api/train/start", json={"method": "llm_only", "params": outside_data, "dry_run": True})
    assert r.status_code in (400, 403, 404)


def test_task_persistence_and_status_redact_sensitive_params(tmp_path, monkeypatch):
    from web.api import training
    monkeypatch.setattr(M, "TASKS_DIR", tmp_path)
    monkeypatch.setattr(M, "TASKS", {})
    task = {"id": "20260101_000000_abcdef", "method": "llm_only", "status": "done",
            "params": {"llm_api_key": "sk-leak", "nested": {"api_token": "tok", "ok": 1}}}
    M.TASKS[task["id"]] = task
    training._persist_task(task)
    raw = (tmp_path / f"{task['id']}.json").read_text(encoding="utf-8")
    assert "sk-leak" not in raw and "tok" not in raw and '"ok": 1' in raw
    d = client.get(f"/api/train/status/{task['id']}").json()
    assert "llm_api_key" not in json.dumps(d, ensure_ascii=False)
    assert "sk-leak" not in json.dumps(d, ensure_ascii=False)


def test_config_partial_update_preserves_other_keys_and_is_atomic(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "STORE_PATH", tmp_path / "runtime_config.json")
    r1 = client.post("/api/config", json={"MAX_EXPR_LENGTH": 21})
    assert r1.status_code == 200
    r2 = client.post("/api/config", json={"TASK_MAX_CONCURRENT": 3})
    assert r2.status_code == 200
    cfg = client.get("/api/config").json()["config"]
    assert cfg["MAX_EXPR_LENGTH"] == 21 and cfg["TASK_MAX_CONCURRENT"] == 3
    # 不存在残留临时文件
    assert not list(tmp_path.glob("*.tmp"))
    # 未知算子应被拒绝且不破坏已有配置
    bad = client.post("/api/config", json={"OPERATORS": ["NotARealOp"]})
    assert bad.status_code == 400
    assert config_store.load_config()["MAX_EXPR_LENGTH"] == 21
    # 计算并发与队列保留配置项已进入 schema 供前端维护
    assert "COMPUTE_MAX_CONCURRENT" in config_store.SCHEMA
    assert "QUEUE_MAX_HISTORY" in config_store.SCHEMA


def test_compute_gate_returns_429_when_saturated(monkeypatch):
    monkeypatch.setenv("ALPHAGEN_MAX_COMPUTE_CONCURRENCY", "1")
    with M._compute_slot():
        r = client.post("/api/backtest/run", json={"expression": "", "data": "", "params": {}})
        assert r.status_code == 429
        r2 = client.post("/api/expression/evaluate", json={"expression": "Ref($close,1)"})
        assert r2.status_code == 429
    # 释放后恢复可用
    r3 = client.post("/api/backtest/run", json={"expression": "", "data": "", "params": {}})
    assert r3.status_code == 200 and r3.json()["ok"] is True


def test_backtest_signal_is_causal_and_lagged():
    rng = np.random.default_rng(7)
    base = rng.normal(size=200)
    p1 = M._causal_signal_position(base, z_mode="expanding", z_clip=3.0, signal_lag=1)
    # 改动未来 50 个点的值，前 150 个仓位必须完全不变
    altered = base.copy()
    altered[150:] = rng.normal(size=50) * 50
    p2 = M._causal_signal_position(altered, z_mode="expanding", z_clip=3.0, signal_lag=1)
    assert np.allclose(p1[:150], p2[:150])
    # 滞后 1 日：pos[t] = pos_raw[t-1]，首日为 0 仓位
    p0 = M._causal_signal_position(base, z_mode="expanding", z_clip=3.0, signal_lag=0)
    assert p1[0] == 0.0
    assert np.allclose(p1[1:], p0[:-1])
    # rolling 模式同样因果
    r1 = M._causal_signal_position(base, z_mode="rolling", z_window=30, signal_lag=0)
    r2 = M._causal_signal_position(altered, z_mode="rolling", z_window=30, signal_lag=0)
    assert np.allclose(r1[:150], r2[:150])


def test_backtest_response_exposes_signal_meta_and_accepts_new_params():
    d = client.post("/api/backtest/run", json={
        "expression": "", "data": "",
        "params": {"z_mode": "rolling", "z_window": 30, "signal_lag": 2},
    }).json()
    assert d["ok"] is True
    assert d["signal_meta"] == {
        "z_mode": "rolling", "z_window": 30, "z_clip": 3.0,
        "signal_lag": 2, "causal": True,
    }


def test_expression_evaluate_returns_newey_west_tstat():
    d = client.post("/api/expression/evaluate", json={
        "expression": "Sub(Div(Ref($close,20),$close),1)",
    }).json()
    assert d["ok"] is True
    assert "ic_tstat" in d and isinstance(d["ic_periods"], int) and d["ic_periods"] >= 1


def test_queue_prunes_terminal_history(tmp_path):
    from web.api.task_queue import PersistentTaskQueue
    q = PersistentTaskQueue(tmp_path, max_workers=1, max_size=10, max_history=2,
                            handlers={"noop": lambda payload: payload})
    ids = []
    for i in range(4):
        job = q.submit("noop", {"i": i})
        ids.append(job["id"])
        assert q.wait(job["id"], timeout=3)["status"] == "succeeded"
    q.shutdown()
    saved = sorted(p.stem for p in tmp_path.glob("*.json"))
    assert len(saved) <= 2
    assert len(q.list_jobs()) <= 2


def test_robustness_supports_cooperative_cancel():
    from single_asset.robustness import analyze_strategy_returns
    matrix = np.random.default_rng(0).normal(size=(120, 5))
    with pytest.raises(RuntimeError):
        analyze_strategy_returns(matrix, cancel_check=lambda: True)
