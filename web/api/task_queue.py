"""持久化异步任务队列（优先级 + 有界并发 + 取消 + 状态查询）。

与现有「训练任务直接起线程/子进程」互补：本模块提供通用的后台任务队列，
用于把回测、稳健性分析、知识库导出等耗时操作异步化，避免阻塞 HTTP 请求。

特性：
- 优先级队列（priority 越大越先执行，同优先级 FIFO）；
- 固定 worker 线程池（默认 2），队列容量上限，防止无限堆积；
- 任务状态机 queued → running → succeeded / failed / cancelled；
- 每个任务落盘 JSON（``<store_dir>/<job_id>.json``），重启可恢复历史记录，
  未完成任务在重启后标记为 interrupted（与既有训练任务恢复逻辑一致）；
- 取消：queued 直接 canceled；running 设置 cancel_requested，由 handler 轮询
  协作式退出（handler 可接收 cancel_event）。
"""
from __future__ import annotations

import json
import os
import queue
import re
import sys
import threading
import time
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional


class QueueFullError(RuntimeError):
    """队列达到容量上限。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


_ABS_PATH_RE = re.compile(r"(?<![\w:])/(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+")


def scrub_error_text(text: str) -> str:
    """去掉错误文本里的服务器绝对路径，只保留末级文件名。"""
    return _ABS_PATH_RE.sub(lambda m: m.group(0).rsplit("/", 1)[-1], str(text))


# 兼容既有内部调用与测试引用
_scrub_error_text = scrub_error_text


class PersistentTaskQueue:
    """优先级持久化任务队列。"""

    def __init__(
        self,
        store_dir: str | os.PathLike[str],
        *,
        max_workers: int = 2,
        max_size: int = 100,
        max_history: int = 200,
        handlers: Optional[Dict[str, Callable[..., Any]]] = None,
    ):
        self.store_dir = Path(store_dir)
        self.store_dir.mkdir(parents=True, exist_ok=True)
        self.max_size = max(1, int(max_size))
        self.max_history = max(1, int(max_history))
        self._handlers: Dict[str, Callable[..., Any]] = dict(handlers or {})
        self._lock = threading.RLock()
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._queue: "queue.PriorityQueue[tuple]" = queue.PriorityQueue()
        self._seq = 0
        self._stop = threading.Event()
        self._cancel_events: Dict[str, threading.Event] = {}
        self._workers: List[threading.Thread] = []
        self._restore()
        for i in range(max(1, int(max_workers))):
            t = threading.Thread(target=self._worker_loop, name=f"alphagen-queue-{i}", daemon=True)
            t.start()
            self._workers.append(t)

    # ---------------------------------------------------------------- storage
    def _job_path(self, job_id: str) -> Path:
        return self.store_dir / f"{job_id}.json"

    MAX_PERSISTED_RESULT_BYTES = 256 * 1024

    def _persist(self, job: Dict[str, Any]) -> None:
        path = self._job_path(job["id"])
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        payload = job
        result = job.get("result")
        if result is not None:
            try:
                size = len(json.dumps(result, ensure_ascii=False, default=str).encode("utf-8"))
            except (TypeError, ValueError):
                size = 0
            if size > self.MAX_PERSISTED_RESULT_BYTES:
                # 大结果（权益曲线/trace 等）只在内存保留完整值，落盘只存摘要控制体积
                payload = dict(job)
                payload["result"] = {
                    "_truncated": True,
                    "content_bytes": size,
                    "note": "结果体积超过持久化上限，仅内存中保留完整结果",
                }
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            os.replace(tmp, path)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def _restore(self) -> None:
        for path in sorted(self.store_dir.glob("*.json")):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(job, dict) or "id" not in job:
                continue
            if job.get("status") in ("queued", "running"):
                job["status"] = "interrupted"
                job["error"] = "服务重启，任务已中断"
                job["finished_at"] = _now()
                self._persist(job)
            self._jobs[job["id"]] = job
        self._prune_history()

    def _prune_history(self) -> None:
        """只保留最近 max_history 条终态任务，清理对应 JSON，避免内存/磁盘无限增长。"""
        terminal = {"succeeded", "failed", "cancelled", "interrupted"}
        with self._lock:
            finished = [
                j for j in self._jobs.values() if j.get("status") in terminal
            ]
            if len(finished) <= self.max_history:
                return
            finished.sort(key=lambda j: j.get("finished_at") or j.get("created_at") or "")
            for job in finished[: len(finished) - self.max_history]:
                job_id = job.get("id")
                self._jobs.pop(job_id, None)
                try:
                    self._job_path(str(job_id)).unlink(missing_ok=True)
                except OSError:
                    pass

    # -------------------------------------------------------------- handlers
    def register(self, job_type: str, handler: Callable[..., Any]) -> None:
        self._handlers[job_type] = handler

    # --------------------------------------------------------------- submit
    def submit(self, job_type: str, payload: Optional[Dict[str, Any]] = None, *, priority: int = 0) -> Dict[str, Any]:
        if job_type not in self._handlers:
            raise ValueError(f"未注册的任务类型: {job_type}")
        with self._lock:
            active = sum(1 for j in self._jobs.values() if j.get("status") in ("queued", "running"))
            if active >= self.max_size:
                raise QueueFullError(f"队列已满（上限 {self.max_size}）")
            self._seq += 1
            job_id = uuid.uuid4().hex[:12]
            job = {
                "id": job_id,
                "type": job_type,
                "payload": payload or {},
                "priority": int(priority),
                "status": "queued",
                "progress": 0.0,
                "result": None,
                "error": None,
                "cancel_requested": False,
                "created_at": _now(),
                "started_at": None,
                "finished_at": None,
            }
            self._jobs[job_id] = job
            self._persist(job)
            self._queue.put((-int(priority), self._seq, job_id))
            return dict(job)

    # ---------------------------------------------------------------- worker
    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                _, _, job_id = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            with self._lock:
                job = self._jobs.get(job_id)
                if not job or job.get("status") != "queued":
                    self._queue.task_done()
                    continue
                if job.get("cancel_requested"):
                    job["status"] = "cancelled"
                    job["finished_at"] = _now()
                    self._persist(job)
                    self._queue.task_done()
                    continue
                job["status"] = "running"
                job["started_at"] = _now()
                self._persist(job)
                cancel_event = threading.Event()
                self._cancel_events[job_id] = cancel_event
                handler = self._handlers.get(job["type"])
                payload = dict(job.get("payload") or {})
            result: Any = None
            error: Optional[str] = None
            try:
                if handler is None:
                    raise ValueError(f"未注册的任务类型: {job['type']}")
                # handler 既可接受 (payload, cancel_event) 也可只接受 payload
                import inspect
                params = list(inspect.signature(handler).parameters.values())
                positional = [
                    p for p in params
                    if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
                ]
                if len(positional) >= 2:
                    result = handler(payload, cancel_event)
                else:
                    result = handler(payload)
            except Exception as ex:
                tb = traceback.format_exc()
                # 完整堆栈只写服务端日志；响应默认只返回脱敏后的错误摘要，防泄漏服务器路径
                print(f"[queue] job {job_id} failed:\n{tb}", file=sys.stderr)
                error = _scrub_error_text(f"{type(ex).__name__}: {ex}")
                if os.getenv("ALPHAGEN_DEBUG", "").strip().lower() in ("1", "true", "yes", "on"):
                    error = f"{error}\n{_scrub_error_text(tb[-600:])}"
            with self._lock:
                job = self._jobs.get(job_id)
                if job is not None:
                    if cancel_event.is_set():
                        job["status"] = "cancelled"
                    elif error is not None:
                        job["status"] = "failed"
                        job["error"] = error
                    else:
                        job["status"] = "succeeded"
                        job["result"] = result
                        job["progress"] = 1.0
                    job["finished_at"] = _now()
                    self._persist(job)
                self._cancel_events.pop(job_id, None)
            self._queue.task_done()
            self._prune_history()

    # ---------------------------------------------------------------- queries
    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None

    def list_jobs(self, *, status: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            jobs = [dict(j) for j in self._jobs.values()]
        if status:
            jobs = [j for j in jobs if j.get("status") == status]
        jobs.sort(key=lambda j: j.get("created_at") or "", reverse=True)
        return jobs[: max(1, int(limit))]

    def cancel(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            if job["status"] == "queued":
                job["status"] = "cancelled"
                job["finished_at"] = _now()
                self._persist(job)
            elif job["status"] == "running":
                job["cancel_requested"] = True
                event = self._cancel_events.get(job_id)
                if event is not None:
                    event.set()
                self._persist(job)
            return dict(job)

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            jobs = list(self._jobs.values())
        counts: Dict[str, int] = {}
        for job in jobs:
            status = str(job.get("status"))
            counts[status] = counts.get(status, 0) + 1
        return {
            "total": len(jobs),
            "counts": counts,
            "queued": counts.get("queued", 0),
            "running": counts.get("running", 0),
            "max_size": self.max_size,
            "workers": len(self._workers),
            "types": sorted(self._handlers.keys()),
        }

    def wait(self, job_id: str, timeout: float = 5.0) -> Optional[Dict[str, Any]]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            job = self.get(job_id)
            if job and job.get("status") in ("succeeded", "failed", "cancelled", "interrupted"):
                return job
            time.sleep(0.02)
        return self.get(job_id)

    def shutdown(self, wait: bool = False) -> None:
        self._stop.set()
        if wait:
            for t in self._workers:
                t.join(timeout=2.0)
