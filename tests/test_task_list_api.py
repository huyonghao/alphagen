"""第七版：训练任务列表分页与按需执行历史清理。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from web.api import main as main_mod


def test_train_list_paginates_and_omits_large_log_fields(tmp_path, monkeypatch):
    monkeypatch.delenv("ALPHAGEN_API_KEY", raising=False)
    monkeypatch.setattr(main_mod, "TASKS_DIR", tmp_path)
    monkeypatch.setattr(main_mod, "TASKS", {})
    monkeypatch.setenv("ALPHAGEN_TASK_RETENTION_DAYS", "0")
    monkeypatch.setenv("ALPHAGEN_TASK_MAX_HISTORY", "500")
    for index in range(5):
        task_id = f"task_{index}"
        main_mod.TASKS[task_id] = {
            "id": task_id,
            "status": "done",
            "created_at": (datetime.now() - timedelta(minutes=index)).isoformat(),
            "log": ["large log"],
            "log_entries": [{"msg": "large structured log"}],
        }
    client = TestClient(main_mod.app)
    response = client.get("/api/train/list?limit=2&offset=1")
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 5
    assert data["limit"] == 2
    assert data["offset"] == 1
    assert data["has_more"] is True
    assert len(data["items"]) == 2
    assert "log" not in data["items"][0]
    assert "log_entries" not in data["items"][0]


def test_train_list_rejects_invalid_pagination(monkeypatch):
    monkeypatch.delenv("ALPHAGEN_API_KEY", raising=False)
    client = TestClient(main_mod.app)
    assert client.get("/api/train/list?limit=0").status_code == 422
    assert client.get("/api/train/list?limit=501").status_code == 422
    assert client.get("/api/train/list?offset=-1").status_code == 422


def test_train_list_prunes_expired_terminal_history(tmp_path, monkeypatch):
    monkeypatch.delenv("ALPHAGEN_API_KEY", raising=False)
    monkeypatch.setattr(main_mod, "TASKS_DIR", tmp_path)
    monkeypatch.setattr(main_mod, "TASKS", {})
    monkeypatch.setenv("ALPHAGEN_TASK_RETENTION_DAYS", "1")
    monkeypatch.setenv("ALPHAGEN_TASK_MAX_HISTORY", "500")
    old = (datetime.now() - timedelta(days=10)).isoformat()
    snapshot = {"id": "expired_task", "status": "done", "created_at": old}
    (tmp_path / "expired_task.json").write_text(json.dumps(snapshot), encoding="utf-8")
    (tmp_path / "expired_task.log").write_text("old log", encoding="utf-8")

    response = TestClient(main_mod.app).get("/api/train/list")
    assert response.status_code == 200
    assert response.json()["total"] == 0
    assert not (tmp_path / "expired_task.json").exists()
    assert not (tmp_path / "expired_task.log").exists()
