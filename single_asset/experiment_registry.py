"""Lightweight, reproducible experiment manifests for AlphaGen runs.

The registry is intentionally filesystem-based: it adds no service dependency and
keeps each run self-describing inside its existing output directory.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


def _git_revision(cwd: Path) -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=str(cwd),
            stderr=subprocess.DEVNULL, text=True, timeout=2,
        ).strip() or None
    except Exception:
        return None


def _file_sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _stable_hash(value: Any) -> str:
    """Stable SHA256 for JSON-compatible experiment metadata."""
    payload = json.dumps(_json_safe(value), sort_keys=True, ensure_ascii=False,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _display_path(path: Path | None) -> str | None:
    """清单里只记录可追溯的逻辑/相对路径，不写服务器绝对路径。"""
    if path is None:
        return None
    try:
        resolved = path.expanduser().resolve()
    except OSError:
        return path.name
    try:
        return resolved.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return resolved.name


def _dependency_lock_hash(cwd: Path) -> str | None:
    for name in ("uv.lock", "poetry.lock", "pnpm-lock.yaml", "requirements.txt"):
        digest = _file_sha256(cwd / name)
        if digest:
            return digest
    return None


_SENSITIVE_KEY_TOKENS = ("api_key", "apikey", "secret", "password", "token")


def _redact(value: Any) -> Any:
    """移除参数中的敏感字段（如 LLM API Key），保证密钥不落盘。"""
    if isinstance(value, Mapping):
        out = {}
        for k, v in value.items():
            if any(tok in str(k).lower() for tok in _SENSITIVE_KEY_TOKENS):
                continue
            out[str(k)] = _redact(v)
        return out
    if isinstance(value, (list, tuple)):
        return [_redact(item) for item in value]
    return value


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, Mapping):
        return {str(k): _json_safe(v) for k, v in value.items()
                if isinstance(v, (str, int, float, bool, type(None), list, tuple, dict))}
    return str(value)


class ExperimentRegistry:
    """Persist a run manifest and its terminal status in ``experiment.json``."""

    def __init__(self, run_dir: str | os.PathLike[str]):
        self.run_dir = Path(run_dir)
        self.path = self.run_dir / "experiment.json"
        self.run_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def start(
        cls,
        run_dir: str | os.PathLike[str],
        *,
        parameters: Mapping[str, Any],
        data_path: str | os.PathLike[str] | None = None,
        data_dates: tuple[str | None, str | None] | None = None,
    ) -> "ExperimentRegistry":
        registry = cls(run_dir)
        parameters = _redact(dict(parameters))
        data = Path(data_path).expanduser() if data_path else None
        manifest = {
            "schema_version": 1,
            "status": "running",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "finished_at": None,
            "parameters": _json_safe(parameters),
            "environment": {
                "python": sys.version.split()[0],
                "platform": platform.platform(),
                "git_revision": _git_revision(Path.cwd()),
                "dependency_lock_sha256": _dependency_lock_hash(Path.cwd()),
            },
            "dataset": {
                "path": _display_path(data) if data else None,
                "sha256": _file_sha256(data) if data else None,
                "date_start": data_dates[0] if data_dates else None,
                "date_end": data_dates[1] if data_dates else None,
            },
            "fingerprints": {
                "parameters_sha256": _stable_hash(parameters),
                "split_sha256": _stable_hash({
                    "date_start": data_dates[0] if data_dates else None,
                    "date_end": data_dates[1] if data_dates else None,
                    "split_parameters": {
                        k: _json_safe(v) for k, v in parameters.items()
                        if any(token in str(k).lower() for token in
                               ("train", "valid", "test", "oos", "horizon", "purge", "embargo"))
                    },
                }),
                "feature_schema_sha256": _stable_hash({
                    k: _json_safe(v) for k, v in parameters.items()
                    if any(token in str(k).lower() for token in
                           ("feature", "operator", "window", "field", "adjustment", "universe"))
                }),
            },
            "result": None,
            "error": None,
        }
        registry._write(manifest)
        return registry

    def _read(self) -> dict[str, Any]:
        if self.path.exists():
            with self.path.open("r", encoding="utf-8") as stream:
                return json.load(stream)
        return {"schema_version": 1}

    def _write(self, manifest: Mapping[str, Any]) -> None:
        temporary = self.path.with_suffix(".json.tmp")
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(manifest, stream, ensure_ascii=False, indent=2, default=str)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, self.path)

    def finish(self, result: Mapping[str, Any] | None = None) -> None:
        manifest = self._read()
        manifest.update({
            "status": "completed",
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "result": _json_safe(_redact(result or {})),
            "error": None,
        })
        self._write(manifest)

    @classmethod
    def record(
        cls,
        base_dir: str | os.PathLike[str],
        name: str,
        *,
        parameters: Mapping[str, Any],
        result: Mapping[str, Any] | None = None,
        data_path: str | os.PathLike[str] | None = None,
        data_dates: tuple[str | None, str | None] | None = None,
    ) -> str:
        """在 base_dir/experiments/<name>_<timestamp>/ 写入一次完整实验清单，返回路径。"""
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
        run_dir = Path(base_dir) / "experiments" / f"{name}_{stamp}"
        registry = cls.start(
            run_dir, parameters=parameters, data_path=data_path, data_dates=data_dates
        )
        registry.finish(result=result)
        return str(registry.path)

    @classmethod
    def finalize(
        cls,
        result: dict[str, Any],
        base_dir: str | os.PathLike[str],
        name: str,
        *,
        parameters: Mapping[str, Any],
        data_path: str | os.PathLike[str] | None = None,
        data_dates: tuple[str | None, str | None] | None = None,
    ) -> dict[str, Any]:
        """写入实验清单并打印统一 [RESULT_JSON] 结果行（各 CLI 入口共用）。"""
        result["experiment_path"] = cls.record(
            base_dir, name, parameters=parameters, result=result,
            data_path=data_path, data_dates=data_dates,
        )
        print("[RESULT_JSON] " + json.dumps(result, ensure_ascii=False, default=str))
        return result

    def fail(self, error: BaseException) -> None:
        manifest = self._read()
        manifest.update({
            "status": "failed",
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "error": f"{type(error).__name__}: {error}",
        })
        self._write(manifest)
