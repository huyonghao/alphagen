"""API 层共享的路径常量与数据文件解析。

集中管理仓库根目录、上传/产物目录与受控的数据路径解析，
避免各路由模块重复拼接路径或绕过目录白名单。
"""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

from fastapi import HTTPException

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

DATA_DIR = REPO_ROOT / "data_uploads"
OUT_DIR = REPO_ROOT / "out"
DEMO_DIR = Path(__file__).resolve().parent / "demo"
TASKS_DIR = DEMO_DIR / "tasks"
KNOWLEDGE_PATH = OUT_DIR / "knowledge_base.json"
QUEUE_DIR = OUT_DIR / "queue"
MARKET_RULES_PATH = OUT_DIR / "market_rules.json"
FRONTEND_DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"
GUIDE_PATH = REPO_ROOT / "docs" / "AlphaGen新手完全指南.html"  # 说明书（帮助弹窗链接指向）

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 单文件上传上限 50MB，防 OOM

_RESERVED_PREFIXES = ("__uploading__", ".")


def is_valid_data_filename(name: str) -> bool:
    """合法数据文件名：纯文件名，且不是隐藏文件 / 上传临时文件。"""
    if not name or name in (".", ".."):
        return False
    if "/" in name or "\\" in name:
        return False
    return not name.startswith(_RESERVED_PREFIXES)

for _directory in (DATA_DIR, OUT_DIR, DEMO_DIR, TASKS_DIR):
    _directory.mkdir(parents=True, exist_ok=True)


def ensure_demo_data(demo_dir: Path | None = None) -> Path:
    """生成一份确定性的示例 OHLCV 数据（几何布朗运动 + 成交量为示例数据）。"""
    import numpy as np
    import pandas as pd

    target = (demo_dir or DEMO_DIR) / "demo_ohlcv.csv"
    if target.exists():
        return target
    np.random.seed(42)
    n = 1200
    dates = pd.bdate_range("2018-01-01", periods=n)
    ret = np.random.normal(0.0003, 0.015, n)
    close = 10.0 * np.exp(np.cumsum(ret))
    open_ = close * (1 + np.random.normal(0, 0.004, n))
    high = np.maximum(open_, close) * (1 + np.abs(np.random.normal(0, 0.006, n)))
    low = np.minimum(open_, close) * (1 - np.abs(np.random.normal(0, 0.006, n)))
    volume = np.random.lognormal(14, 0.5, n)
    vwap = (high + low + close) / 3
    df = pd.DataFrame({
        "date": dates.strftime("%Y-%m-%d"),
        "open": open_, "high": high, "low": low,
        "close": close, "volume": volume, "vwap": vwap,
    })
    df.to_csv(target, index=False)
    return target


def resolve_data_path(name: str, data_dir: Path | None = None, demo_dir: Path | None = None) -> Path:
    """把前端传入的数据名解析为磁盘路径，只允许 data_uploads / demo 目录内的文件。"""
    data_root = Path(data_dir) if data_dir is not None else DATA_DIR
    demo_root = Path(demo_dir) if demo_dir is not None else DEMO_DIR
    if not name:
        demo = demo_root / "demo_ohlcv.csv"
        return demo if demo.exists() else ensure_demo_data(demo_root)

    requested = Path(name).expanduser()
    roots = (data_root.resolve(), demo_root.resolve())
    candidates = [requested] if requested.is_absolute() else [
        data_root / requested,
        demo_root / requested,
    ]
    for candidate in candidates:
        try:
            resolved = candidate.resolve(strict=True)
        except (FileNotFoundError, OSError):
            continue
        if not resolved.is_file():
            continue
        # 拒绝隐藏文件与上传中的临时文件（__uploading__*），避免读到半成品或暴露内部状态
        if not is_valid_data_filename(resolved.name):
            continue
        if any(resolved == base or base in resolved.parents for base in roots):
            return resolved

    raise HTTPException(403 if requested.is_absolute() else 404,
                        "数据文件不存在或路径不在允许的数据目录内")


def _atomic_write_frame(df, dest: Path, fmt: str) -> None:
    """唯一临时名写盘后原子替换，避免并发读取到半成品文件。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.stem}.{uuid.uuid4().hex}.tmp{dest.suffix}")
    try:
        if fmt == "parquet":
            df.to_parquet(tmp, index=False)
        else:
            df.to_csv(tmp, index=False)
        os.replace(tmp, dest)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def save_frame(df, output: str, default_stem: str, data_dir: Path | None = None) -> str:
    """把治理后的数据帧原子写入数据目录，返回最终文件名。"""
    target_dir = Path(data_dir) if data_dir is not None else DATA_DIR
    name = Path(output).name if output else f"{default_stem}.csv"
    if not is_valid_data_filename(name):
        raise ValueError(f"非法输出文件名: {output!r}")
    fmt = "csv"
    if name.lower().endswith(".parquet"):
        fmt = "parquet"
    elif not name.lower().endswith(".csv"):
        name += ".csv"
    _atomic_write_frame(df, target_dir / name, fmt)
    return name


def ensure_safe_task_id(task_id: str) -> None:
    """任务 ID 仅允许服务端生成的日期+hex 形式，防止路径遍历。"""
    allowed = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
    if not task_id or any(ch not in allowed for ch in task_id):
        raise ValueError("非法任务 ID")


def write_dataset(df, name: str, fmt: str = "csv", data_dir: Path | None = None) -> str:
    """按格式把数据集原子写入数据目录，自动补齐扩展名并返回最终文件名。"""
    target_dir = Path(data_dir) if data_dir is not None else DATA_DIR
    clean = Path(str(name or "")).name
    if not is_valid_data_filename(clean):
        raise ValueError(f"非法输出文件名: {name!r}")
    if fmt == "parquet":
        stem = clean.rsplit(".", 1)[0] if "." in clean else clean
        clean = stem + ".parquet"
        final_fmt = "parquet"
    else:
        stem = clean.rsplit(".", 1)[0] if "." in clean else clean
        clean = stem + ".csv"
        final_fmt = "csv"
    _atomic_write_frame(df, target_dir / clean, final_fmt)
    return clean
