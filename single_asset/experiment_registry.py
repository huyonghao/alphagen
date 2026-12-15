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
            },
            "dataset": {
                "path": str(data.resolve()) if data else None,
                "sha256": _file_sha256(data) if data else None,
                "date_start": data_dates[0] if data_dates else None,
                "date_end": data_dates[1] if data_dates else None,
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
            "result": _json_safe(result or {}),
            "error": None,
        })
        self._write(manifest)

    def fail(self, error: BaseException) -> None:
        manifest = self._read()
        manifest.update({
            "status": "failed",
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "error": f"{type(error).__name__}: {error}",
        })
        self._write(manifest)
