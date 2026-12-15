"""第八版：任务取消竞态与训练进程树生命周期。"""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from web.api import main as main_mod


@pytest.fixture
def isolated_tasks(tmp_path, monkeypatch):
    monkeypatch.setattr(main_mod, "TASKS_DIR", tmp_path)
    monkeypatch.setattr(main_mod, "TASKS", {})
    return tmp_path


def test_queued_task_can_be_cancelled_without_starting_process(isolated_tasks, monkeypatch):
    task_id = "queued_cancel"
    task = {"id": task_id, "status": "queued", "progress": 0.0}
    main_mod.TASKS[task_id] = task
    main_mod._persist_task(task)

    response = main_mod.train_stop(task_id)
    assert response == {"ok": True, "status": "stopped"}
    assert task["cancel_requested"] is True

    def unexpected_popen(*args, **kwargs):
        raise AssertionError("cancelled queued task must not spawn a process")

    monkeypatch.setattr(main_mod.subprocess, "Popen", unexpected_popen)
    main_mod._run_task(task_id, [sys.executable, "-c", "pass"], {})
    assert task["status"] == "stopped"
    assert task["finished_at"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX process-group behavior")
def test_running_task_stop_marks_state_and_terminates_process_group(isolated_tasks, monkeypatch):
    task_id = "running_stop"
    task = {"id": task_id, "status": "running", "pid": 4242}
    main_mod.TASKS[task_id] = task
    main_mod._persist_task(task)
    killed = []
    monkeypatch.setattr(main_mod.os, "killpg", lambda pid, sig: killed.append((pid, sig)))

    response = main_mod.train_stop(task_id)
    assert response["status"] == "stopped"
    assert task["stop_requested"] is True
    assert killed == [(4242, main_mod.signal.SIGTERM)]


@pytest.mark.skipif(os.name == "nt", reason="POSIX process-group behavior")
def test_terminate_process_tree_kills_child_processes():
    code = (
        "import subprocess,sys,time; "
        "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
        "print(child.pid, flush=True); time.sleep(60)"
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", code], stdout=subprocess.PIPE, text=True,
        start_new_session=True,
    )
    child_pid = int(parent.stdout.readline().strip())
    main_mod._terminate_process_tree(parent)
    try:
        parent.wait(timeout=5)
    except subprocess.TimeoutExpired:
        main_mod._terminate_process_tree(parent, force=True)
        parent.wait(timeout=5)
    assert parent.poll() is not None
    # 子进程可能成为 zombie；确认它已不再处于可运行状态。
    import time
    deadline = time.time() + 5
    while time.time() < deadline:
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            break
        stat_path = f"/proc/{child_pid}/stat"
        try:
            state = open(stat_path, encoding="utf-8").read().split()[2]
        except (OSError, IndexError):
            break
        if state == "Z":
            break
        time.sleep(0.05)
    else:
        pytest.fail("child process is still running")


def test_stop_during_process_creation_is_not_lost(isolated_tasks, monkeypatch):
    import threading

    task_id = "spawn_race"
    task = {"id": task_id, "status": "queued", "progress": 0.0, "log": []}
    main_mod.TASKS[task_id] = task
    main_mod._persist_task(task)
    spawned = threading.Event()
    allow_return = threading.Event()
    original_popen = subprocess.Popen

    def delayed_popen(*args, **kwargs):
        proc = original_popen(*args, **kwargs)
        spawned.set()
        assert allow_return.wait(timeout=5)
        return proc

    monkeypatch.setattr(main_mod.subprocess, "Popen", delayed_popen)
    monkeypatch.setenv("ALPHAGEN_TASK_TIMEOUT_SECONDS", "30")
    worker = threading.Thread(
        target=main_mod._run_task,
        args=(task_id, [sys.executable, "-c", "import time; time.sleep(60)"], {}),
        daemon=True,
    )
    worker.start()
    assert spawned.wait(timeout=5)
    # Popen 已创建子进程但尚未把 pid 写回任务；停止请求必须被 worker 捕获。
    response = main_mod.train_stop(task_id)
    assert response["status"] == "stopped"
    allow_return.set()
    worker.join(timeout=10)
    assert not worker.is_alive()
    assert task["status"] == "stopped"
