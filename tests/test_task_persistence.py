"""第六版：任务快照原子持久化与训练日志磁盘上限。"""
from __future__ import annotations

import json
import sys
import threading

import pytest

from web.api import main as main_mod


@pytest.fixture
def isolated_tasks(tmp_path, monkeypatch):
    monkeypatch.setattr(main_mod, "TASKS_DIR", tmp_path)
    monkeypatch.setattr(main_mod, "TASKS", {})
    return tmp_path


def test_persist_task_writes_valid_json_atomically(isolated_tasks):
    task = {"id": "task_123", "status": "running", "progress": 12.5}
    main_mod._persist_task(task)
    saved = json.loads((isolated_tasks / "task_123.json").read_text(encoding="utf-8"))
    assert saved == task
    assert not list(isolated_tasks.glob("*.tmp"))


def test_persist_task_rejects_unsafe_id(isolated_tasks):
    with pytest.raises(ValueError):
        main_mod._persist_task({"id": "../escape", "status": "running"})
    assert not (isolated_tasks.parent / "escape.json").exists()


def test_task_log_limit_has_safe_default_and_minimum(monkeypatch):
    monkeypatch.delenv("ALPHAGEN_TASK_LOG_MAX_BYTES", raising=False)
    assert main_mod._task_log_limit_bytes() == 10 * 1024 * 1024
    monkeypatch.setenv("ALPHAGEN_TASK_LOG_MAX_BYTES", "1")
    assert main_mod._task_log_limit_bytes() == 1024
    monkeypatch.setenv("ALPHAGEN_TASK_LOG_MAX_BYTES", "invalid")
    assert main_mod._task_log_limit_bytes() == 10 * 1024 * 1024


def test_run_task_caps_log_file_and_persists_final_state(isolated_tasks, monkeypatch):
    monkeypatch.setenv("ALPHAGEN_TASK_LOG_MAX_BYTES", "1024")
    monkeypatch.setenv("ALPHAGEN_TASK_TIMEOUT_SECONDS", "30")
    task_id = "log_cap_test"
    task = {"id": task_id, "status": "queued", "progress": 0.0, "log": []}
    main_mod.TASKS[task_id] = task
    cmd = [sys.executable, "-c", "print('x' * 3000); print('finished')"]
    worker = threading.Thread(target=main_mod._run_task, args=(task_id, cmd, {}), daemon=True)
    worker.start()
    worker.join(timeout=10)
    assert not worker.is_alive()
    log_path = isolated_tasks / f"{task_id}.log"
    assert log_path.stat().st_size <= 1024
    assert task["status"] == "done"
    saved = json.loads((isolated_tasks / f"{task_id}.json").read_text(encoding="utf-8"))
    assert saved["status"] == "done"
    assert saved["log_truncated"] is True
    assert saved["log_bytes"] <= 1024


def test_restore_persists_interrupted_state(isolated_tasks):
    path = isolated_tasks / "restart.json"
    path.write_text(json.dumps({"id": "restart", "status": "running", "pid": 123}), encoding="utf-8")
    main_mod._restore_tasks()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["status"] == "interrupted"
    assert "重启" in saved["error"]
