"""并发正确性、路径收敛、资源边界与限流回归。

覆盖本轮源码审查后补齐的边界：
  1) 知识库单例 + 唯一临时文件，并发写入不丢条目、不报临时文件冲突；
  2) 市场规则并发更新持久化后 JSON 完整，写盘失败回滚内存；
  3) 同名文件并发上传共用唯一临时名，不产生半成品/残留；
  4) 训练命令/实验清单/任务响应不泄漏服务器绝对路径；
  5) 表达式长度上限与运行时算子白名单真实生效；
  6) 重计算闸门覆盖执行模拟/数据预览等接口，队列任务可等待名额；
  7) 队列大结果落盘摘要化、列表接口 limit 上限与精简字段；
  8) 上传存储配额、写操作限流与 data_generate 独立随机数。
"""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from fastapi.testclient import TestClient

from conftest import csv_bytes, make_ohlcv
from web.api import config_store
from web.api import main as M
from web.api.task_queue import PersistentTaskQueue

client = TestClient(M.app)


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
    monkeypatch.setattr(M, "KNOWLEDGE_PATH", out / "knowledge_base.json")
    monkeypatch.setattr(M, "MARKET_RULES_PATH", out / "market_rules.json")
    return out, demo, data


def test_knowledge_base_singleton_supports_concurrent_writes(dirs):
    from single_asset.knowledge_base import FactorKnowledgeBase

    out, _, _ = dirs
    M._KNOWLEDGE_CACHE.clear()
    kb = M._knowledge_base()
    assert M._knowledge_base() is kb  # 同一路径复用同一实例（共享 RLock）

    def add_one(i: int):
        return kb.add(name=f"因子{i}", expression=f"Ref($close,{i + 1})")

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(add_one, range(16)))

    stored = json.loads((out / "knowledge_base.json").read_text(encoding="utf-8"))
    assert len(stored["entries"]) == 16
    assert not list(out.glob("*.tmp"))


def test_market_rules_concurrent_updates_keep_valid_json(dirs, monkeypatch):
    from single_asset.markets import dump_market_overrides, load_market_overrides, reset_market_rules

    out, _, _ = dirs
    before = dump_market_overrides()
    reset_market_rules()
    try:
        def update(i: int):
            c = TestClient(M.app)
            r = c.post("/api/markets/update", json={"code": "CN", "changes": {"lot_size": 100 + i}})
            assert r.status_code == 200, r.text
            return r.json()

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(update, range(8)))
        saved = json.loads((out / "market_rules.json").read_text(encoding="utf-8"))
        assert saved["CN"]["lot_size"] in [100 + i for i in range(8)]
        assert not list(out.glob("*.tmp"))
    finally:
        load_market_overrides(before)


def test_market_rules_persist_failure_rolls_back_memory(dirs, monkeypatch):
    from single_asset.markets import dump_market_overrides, load_market_overrides, reset_market_rules

    before = dump_market_overrides()
    reset_market_rules()
    try:
        original = M._persist_market_rules

        def boom():
            raise OSError("disk full")

        monkeypatch.setattr(M, "_persist_market_rules", boom)
        r = client.post("/api/markets/update", json={"code": "CN", "changes": {"lot_size": 777}})
        assert r.status_code == 500
        assert "回滚" in r.json()["detail"]
        current = dump_market_overrides().get("CN")
        assert not current or current.get("lot_size") != 777
        monkeypatch.setattr(M, "_persist_market_rules", original)
    finally:
        load_market_overrides(before)


def test_concurrent_same_name_upload_uses_unique_temp_files(dirs):
    _, _, data = dirs

    def upload(extra: int):
        c = TestClient(M.app)
        payload = csv_bytes(make_ohlcv(n=120 + extra))
        return c.post("/api/data/upload", files={"file": ("same.csv", payload, "text/csv")})

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(upload, [1, 2, 3]))
    assert all(r.status_code == 200 for r in results), [r.text for r in results]
    assert all(r.json()["name"] == "same.csv" for r in results)
    # 最终文件必须是可解析的完整 CSV，且无上传临时文件残留
    assert (data / "same.csv").exists()
    assert not list(data.glob("__uploading__*"))
    prev = client.get("/api/data/preview", params={"name": "same.csv", "rows": 5})
    assert prev.status_code == 200 and prev.json()["total_rows"] in (121, 122, 123)


def test_train_command_and_task_snapshot_scrub_absolute_paths(dirs):
    d = client.post("/api/train/start", json={
        "method": "naive", "params": {"data": "", "save_dir": "./out/single_asset"}, "dry_run": True,
    }).json()
    assert str(M.REPO_ROOT) not in d["command"]
    assert "web/api/demo/demo_ohlcv.csv" in d["command"]

    task = {
        "id": "t_scrub",
        "command": f"python -m single_asset.train --data {M.REPO_ROOT}/data_uploads/x.csv",
        "params": {"llm_api_key": "sk-secret", "ok": 1},
        "result": {"experiment_path": f"{M.REPO_ROOT}/out/runs/a/experiment.json"},
    }
    snap = M._task_snapshot(task)
    text = json.dumps(snap, ensure_ascii=False)
    assert str(M.REPO_ROOT) not in text
    assert snap["result"]["experiment_path"] == "out/runs/a/experiment.json"


def test_experiment_detail_sanitizes_absolute_dataset_path(dirs):
    out, _, data = dirs
    run_dir = out / "exp_runs" / "run_a"
    run_dir.mkdir(parents=True)
    manifest = {
        "schema_version": 1, "status": "completed",
        "dataset": {"path": str((data / "raw.csv").resolve()), "sha256": "x"},
        "parameters": {"mode": "single"},
        "result": {"experiment_path": str((run_dir / "experiment.json").resolve())},
    }
    (run_dir / "experiment.json").write_text(json.dumps(manifest), encoding="utf-8")
    detail = client.get("/api/experiments/detail", params={"path": "exp_runs/run_a"}).json()
    blob = json.dumps(detail, ensure_ascii=False)
    assert str(data) not in blob
    assert detail["manifest"]["dataset"]["path"] == "data_uploads/raw.csv"
    listed = client.get("/api/experiments").json()
    assert str(data) not in json.dumps(listed, ensure_ascii=False)
    assert client.get("/api/experiments", params={"limit": 501}).status_code == 422


def test_expression_length_and_operator_whitelist(monkeypatch):
    long_expr = "Ref($close,1)" + "+0" * 1200
    r = client.post("/api/expression/parse", json={"expression": long_expr})
    assert r.status_code == 400 and "过长" in r.json()["detail"]
    r2 = client.post("/api/expression/evaluate", json={"expression": long_expr})
    assert r2.status_code == 400

    base = config_store.load_config()
    restricted = dict(base, OPERATORS=["Ref"])
    monkeypatch.setattr(config_store, "load_config", lambda: restricted)
    ok = client.post("/api/expression/parse", json={"expression": "Ref($close,1)"})
    assert ok.status_code == 200 and ok.json()["ok"] is True
    blocked = client.post("/api/expression/parse", json={"expression": "Mean($close,5)"})
    assert blocked.status_code == 400 and "未启用" in blocked.json()["detail"]
    blocked_bt = client.post("/api/backtest/run", json={"expression": "Mean($close,5)", "params": {}})
    assert blocked_bt.status_code == 400 and "未启用" in blocked_bt.json()["detail"]


def test_compute_gate_covers_execution_and_preview(monkeypatch):
    monkeypatch.setenv("ALPHAGEN_MAX_COMPUTE_CONCURRENCY", "1")
    with M._compute_slot():
        assert client.post("/api/execution/simulate", json={"config": {"market": "CN"}}).status_code == 429
        assert client.get("/api/data/preview", params={"name": ""}).status_code == 429
        assert client.get("/api/data/list").status_code == 200  # 轻量只读接口不受影响
    assert client.get("/api/data/preview", params={"name": ""}).status_code == 200


def test_queue_compute_slot_can_wait_for_capacity(monkeypatch):
    monkeypatch.setenv("ALPHAGEN_MAX_COMPUTE_CONCURRENCY", "1")
    result: dict = {}
    started = threading.Event()

    def worker():
        M._COMPUTE_WAIT.seconds = 2.0
        started.set()
        try:
            with M._compute_slot():
                result["ok"] = True
        except Exception as ex:  # noqa: BLE001
            result["error"] = ex
        finally:
            M._COMPUTE_WAIT.seconds = 0.0

    with M._compute_slot():
        t = threading.Thread(target=worker)
        t.start()
        assert started.wait(1)
        time.sleep(0.15)
        assert "ok" not in result  # 名额被占用时等待而非立刻失败
    t.join(2)
    assert result.get("ok") is True


def test_queue_persists_large_result_summary(tmp_path):
    def handler(payload):
        return {"blob": "x" * 300_000}

    q = PersistentTaskQueue(tmp_path, max_workers=1, max_size=10, handlers={"big": handler})
    try:
        job = q.submit("big", {})
        done = q.wait(job["id"], timeout=5)
        assert done["status"] == "succeeded"
        assert len(done["result"]["blob"]) == 300_000  # 内存保留完整结果
        saved = json.loads((tmp_path / f"{job['id']}.json").read_text(encoding="utf-8"))
        assert saved["result"]["_truncated"] is True
        assert saved["result"]["content_bytes"] > 256 * 1024
    finally:
        q.shutdown()


def test_train_list_summary_excludes_result_and_knowledge_limit_bounded(dirs, monkeypatch):
    from datetime import datetime
    monkeypatch.setattr(M, "TASKS", {
        "t1": {"id": "t1", "status": "done", "created_at": datetime.now().isoformat(),
               "log": ["a"], "log_entries": [], "result": {"big": "x"}},
    })
    monkeypatch.setattr(M, "TASKS_DIR", dirs[0])
    items = client.get("/api/train/list").json()["items"]
    assert items and "result" not in items[0] and "log" not in items[0]
    assert client.get("/api/knowledge/list", params={"limit": 2000}).status_code == 422


def test_upload_storage_quota_rejects_and_cleans_temp(dirs, monkeypatch):
    _, _, data = dirs
    monkeypatch.setattr(M, "_upload_storage_limit_bytes", lambda: 16)
    r = client.post("/api/data/upload", files={"file": ("q.csv", csv_bytes(make_ohlcv(n=60)), "text/csv")})
    assert r.status_code == 413 and "配额" in r.json()["detail"]
    assert not (data / "q.csv").exists()
    assert not list(data.glob("__uploading__*"))


def test_write_rate_limit_middleware(dirs, monkeypatch):
    monkeypatch.setenv("ALPHAGEN_RATE_LIMIT_PER_MIN", "2")
    with M._RATE_LOCK:
        M._RATE_BUCKETS.clear()
    try:
        codes = [client.post("/api/expression/parse", json={"expression": "$close"}).status_code for _ in range(3)]
        assert codes[:2] == [200, 200]
        assert codes[2] == 429
        assert client.get("/api/health").status_code == 200
    finally:
        with M._RATE_LOCK:
            M._RATE_BUCKETS.clear()


def test_data_generate_uses_independent_rng(dirs):
    np.random.seed(12345)
    expected_next = np.random.random()
    np.random.seed(12345)
    r = client.post("/api/data/generate", json={"filename": "rng_check", "n_days": 60, "seed": 9})
    assert r.status_code == 200
    assert np.random.random() == expected_next
    (dirs[2] / "rng_check.csv").unlink(missing_ok=True)
