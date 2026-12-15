"""第六版：训练任务历史保留策略，防止任务元数据和日志无限增长。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from web.api import main as main_mod


@pytest.fixture
def isolated_tasks(tmp_path, monkeypatch):
    monkeypatch.setattr(main_mod, "TASKS_DIR", tmp_path)
    monkeypatch.setattr(main_mod, "TASKS", {})
    monkeypatch.setenv("ALPHAGEN_TASK_RETENTION_DAYS", "30")
    monkeypatch.setenv("ALPHAGEN_TASK_MAX_HISTORY", "500")
    return tmp_path


def _write_task(root, task_id, status, created_at):
    task = {"id": task_id, "status": status, "created_at": created_at}
    (root / f"{task_id}.json").write_text(json.dumps(task), encoding="utf-8")
    (root / f"{task_id}.log").write_text("log", encoding="utf-8")
    return task


def test_prune_removes_expired_terminal_task_and_log(isolated_tasks):
    old = (datetime.now() - timedelta(days=45)).isoformat()
    _write_task(isolated_tasks, "old_done", "done", old)
    result = main_mod._prune_task_history()
    assert result["removed_tasks"] == 1
    assert not (isolated_tasks / "old_done.json").exists()
    assert not (isolated_tasks / "old_done.log").exists()


def test_prune_keeps_active_tasks_even_if_old(isolated_tasks):
    old = (datetime.now() - timedelta(days=90)).isoformat()
    active = _write_task(isolated_tasks, "active", "running", old)
    main_mod.TASKS["active"] = active
    main_mod._prune_task_history()
    assert (isolated_tasks / "active.json").exists()
    assert (isolated_tasks / "active.log").exists()


def test_prune_enforces_max_history(isolated_tasks, monkeypatch):
    monkeypatch.setenv("ALPHAGEN_TASK_RETENTION_DAYS", "0")  # 仅按数量限制
    monkeypatch.setenv("ALPHAGEN_TASK_MAX_HISTORY", "2")
    now = datetime.now()
    for index in range(4):
        stamp = (now - timedelta(minutes=4-index)).isoformat()
        _write_task(isolated_tasks, f"task{index}", "done", stamp)
    result = main_mod._prune_task_history()
    assert result["removed_tasks"] == 2
    assert (isolated_tasks / "task2.json").exists()
    assert (isolated_tasks / "task3.json").exists()
    assert not (isolated_tasks / "task0.json").exists()
    assert not (isolated_tasks / "task1.log").exists()


def test_prune_never_deletes_queued_or_running(isolated_tasks, monkeypatch):
    monkeypatch.setenv("ALPHAGEN_TASK_RETENTION_DAYS", "1")
    old = (datetime.now() - timedelta(days=100)).isoformat()
    for status in ("queued", "running"):
        _write_task(isolated_tasks, status, status, old)
    result = main_mod._prune_task_history()
    assert result["removed_tasks"] == 0
    assert (isolated_tasks / "queued.json").exists()
    assert (isolated_tasks / "running.json").exists()


def test_retention_configuration_falls_back_on_invalid_values(monkeypatch):
    monkeypatch.setenv("ALPHAGEN_TASK_RETENTION_DAYS", "bad")
    monkeypatch.setenv("ALPHAGEN_TASK_MAX_HISTORY", "bad")
    assert main_mod._task_retention_limits() == (30, 500)
