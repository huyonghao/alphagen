"""
白金迭代第 7 轮：Web API 输入安全加固。

守护三个真实缺口：
  1) data_generate 路径遍历（filename=../../evil → 不得写到 DATA_DIR 之外）
  2) n_days 无上限（10**9 → 不得 OOM，应由 pydantic 422 拒绝）
  3) 上传无大小限制（分块读取超 50MB → 413 拒绝且不落盘）
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from web.api import main as main_mod
from web.api.main import app

client = TestClient(app)


def test_generate_filename_path_traversal_sanitized(tmp_path, monkeypatch):
    """filename 含 ../ 时只取纯文件名，产物必须落在 DATA_DIR 内。"""
    monkeypatch.setattr(main_mod, "DATA_DIR", tmp_path)
    payload = {
        "filename": "../../../tmp/evil_generated.csv",
        "n_days": 200, "fmt": "csv",
    }
    r = client.post("/api/data/generate", json=payload)
    assert r.status_code == 200
    d = r.json()
    # 文件名被净化为纯名字，不含路径分隔符
    assert "/" not in d["name"] and ".." not in d["name"]
    assert d["name"] == "evil_generated.csv"
    # 产物确实在隔离目录内；仓库外无残留
    assert (tmp_path / "evil_generated.csv").exists()


def test_generate_absolute_path_sanitized(tmp_path, monkeypatch):
    monkeypatch.setattr(main_mod, "DATA_DIR", tmp_path)
    r = client.post("/api/data/generate", json={
        "filename": "/etc/cron.d/pwned.csv", "n_days": 200,
    })
    assert r.status_code == 200
    assert r.json()["name"] == "pwned.csv"
    assert (tmp_path / "pwned.csv").exists()


def test_generate_rejects_huge_n_days():
    """n_days 超限应被 pydantic 422 拒绝，避免分配超大数组 OOM。"""
    r = client.post("/api/data/generate", json={
        "filename": "huge.csv", "n_days": 10 ** 9,
    })
    assert r.status_code == 422


def test_generate_rejects_too_few_days():
    r = client.post("/api/data/generate", json={
        "filename": "tiny.csv", "n_days": 5,
    })
    assert r.status_code == 422


def test_upload_oversized_rejected(tmp_path, monkeypatch):
    """超过上限上传应 413 拒绝，且不残留临时文件。"""
    monkeypatch.setattr(main_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(main_mod, "MAX_UPLOAD_BYTES", 1024)  # 临时降到 1KB 便于测试
    big = b"x" * 2048
    r = client.post(
        "/api/data/upload",
        files={"file": ("big.csv", big, "text/csv")},
    )
    assert r.status_code == 413
    assert "上限" in r.json()["detail"]
    # 无残留临时文件
    assert not list(tmp_path.glob("__uploading__*"))


def test_resolve_data_path_rejects_arbitrary_absolute_path(tmp_path, monkeypatch):
    monkeypatch.setattr(main_mod, "DATA_DIR", tmp_path / "uploads")
    monkeypatch.setattr(main_mod, "DEMO_DIR", tmp_path / "demo")
    outside = tmp_path / "secret.csv"
    outside.write_text("secret", encoding="utf-8")
    try:
        main_mod._resolve_data_path(str(outside))
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 403
    else:
        raise AssertionError("arbitrary absolute paths must be rejected")


def test_resolve_data_path_accepts_file_inside_data_dir(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    demo = tmp_path / "demo"
    uploads.mkdir()
    demo.mkdir()
    monkeypatch.setattr(main_mod, "DATA_DIR", uploads)
    monkeypatch.setattr(main_mod, "DEMO_DIR", demo)
    data_file = uploads / "ok.csv"
    data_file.write_text("date,open", encoding="utf-8")
    assert main_mod._resolve_data_path(str(data_file)) == data_file.resolve()


def test_api_key_middleware_requires_key_when_configured(monkeypatch):
    monkeypatch.setenv("ALPHAGEN_API_KEY", "test-secret-key-which-is-not-a-real-secret")
    assert client.get("/api/catalog").status_code == 401
    assert client.get("/api/catalog", headers={"X-API-Key": "wrong"}).status_code == 401
    r = client.get("/api/catalog", headers={"X-API-Key": "test-secret-key-which-is-not-a-real-secret"})
    assert r.status_code == 200


def test_api_key_middleware_accepts_bearer_and_keeps_health_public(monkeypatch):
    monkeypatch.setenv("ALPHAGEN_API_KEY", "test-secret-key-which-is-not-a-real-secret")
    assert client.get("/api/health").status_code == 200
    r = client.get(
        "/api/catalog",
        headers={"Authorization": "Bearer test-secret-key-which-is-not-a-real-secret"},
    )
    assert r.status_code == 200


def test_api_key_middleware_is_optional_for_local_development(monkeypatch):
    monkeypatch.delenv("ALPHAGEN_API_KEY", raising=False)
    assert client.get("/api/catalog").status_code == 200


def test_task_limits_have_safe_defaults(monkeypatch):
    monkeypatch.delenv("ALPHAGEN_MAX_CONCURRENT_TASKS", raising=False)
    monkeypatch.delenv("ALPHAGEN_TASK_TIMEOUT_SECONDS", raising=False)
    assert main_mod._task_limits() == (1, 21600)


def test_task_limits_reject_invalid_values_and_clamp(monkeypatch):
    monkeypatch.setenv("ALPHAGEN_MAX_CONCURRENT_TASKS", "not-a-number")
    monkeypatch.setenv("ALPHAGEN_TASK_TIMEOUT_SECONDS", "-10")
    assert main_mod._task_limits() == (1, 0)


def test_train_start_rejects_when_concurrency_limit_reached(monkeypatch):
    """queued 任务也计入配额，避免快速重复点击无限创建线程。"""
    original_tasks = main_mod.TASKS.copy()
    main_mod.TASKS.clear()
    monkeypatch.setenv("ALPHAGEN_MAX_CONCURRENT_TASKS", "1")
    monkeypatch.setattr(main_mod, "_build_command", lambda *_: ["python", "-c", "pass"])
    monkeypatch.setattr(main_mod, "_param_env", lambda *_: {})

    monkeypatch.setattr(main_mod, "_start_task_thread", lambda *_: None)
    try:
        first = client.post("/api/train/start", json={"method": "gp", "params": {}})
        assert first.status_code == 200
        second = client.post("/api/train/start", json={"method": "gp", "params": {}})
        assert second.status_code == 429
        assert second.json()["detail"]["max_concurrent_tasks"] == 1
    finally:
        main_mod.TASKS.clear()
        main_mod.TASKS.update(original_tasks)


def test_training_task_timeout_terminates_child_process(tmp_path, monkeypatch):
    import sys

    monkeypatch.setenv("ALPHAGEN_TASK_TIMEOUT_SECONDS", "1")
    monkeypatch.setattr(main_mod, "TASKS_DIR", tmp_path)
    task_id = "timeout-test"
    main_mod.TASKS[task_id] = {"id": task_id, "status": "queued", "progress": 0}
    try:
        main_mod._run_task(
            task_id,
            [sys.executable, "-c", "import time; print('started', flush=True); time.sleep(10)"],
            {},
        )
        task = main_mod.TASKS[task_id]
        assert task["status"] == "timeout"
        assert task["timed_out"] is True
        assert task["timeout_seconds"] == 1
    finally:
        main_mod.TASKS.pop(task_id, None)
