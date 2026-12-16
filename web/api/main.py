"""
AlphaGen Studio — FastAPI 后端
把后端所有能力暴露为 REST API，供前后端分离的前端看板调用。

启动:
    cd /workspace/alphagen
    uvicorn web.api.main:app --host 0.0.0.0 --port 8000
"""
import os
import sys
import json
import math
import uuid
import hmac
import time
import functools
import subprocess
import threading
import traceback
import signal
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, UploadFile, File, HTTPException, Body, Request, Query
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
# 路径、请求模型与训练任务运行时统一由独立模块维护；main 只保留路由与服务编排。
from web.api.paths import (
    DATA_DIR, DEMO_DIR, MAX_UPLOAD_BYTES, OUT_DIR, TASKS_DIR,
    KNOWLEDGE_PATH, QUEUE_DIR, MARKET_RULES_PATH, FRONTEND_DIST, GUIDE_PATH,
    REPO_ROOT, is_valid_data_filename, resolve_data_path, save_frame, write_dataset,
)
from web.api.catalog import CATALOG
from web.api import config_store
from web.api import fuyao as fuyao_client
from web.api.runlog import StageTracer, make_trace
from web.api.task_queue import PersistentTaskQueue, QueueFullError, scrub_error_text
from web.api.schemas import (
    ParseRequest, EvaluateRequest, GenerateDataRequest, FuyaoSearchRequest,
    FuyaoFetchRequest, TrainRequest, BacktestRequest, RobustnessRequest,
    MarketValidateRequest, MarketUpdateRequest, MarketResetRequest,
    ExecutionSimulateRequest, ImpactCalibrateRequest,
    CorporateActionApplyRequest, UniverseApplyRequest, KnowledgeAddRequest,
    KnowledgeSearchRequest, KnowledgeImportPoolRequest, QueueSubmitRequest,
)
from web.api.training import (
    TASKS, TASKS_LOCK, _active_task_count, _build_command, _param_env,
    _parse_result_json_line, _persist_task, _policy_args, _ppo_args,
    _prune_task_history, _resolve_single_data, _resolve_split,
    _restore_tasks, _run_task, _single_asset_args, _start_task_thread,
    _task_limits, _task_log_limit_bytes, _task_retention_limits,
    _terminate_process_tree, redact_env, redact_sensitive,
    _display_command, scrub_command_text,
)

# 启动时把已保存的全局配置注入环境变量，使主进程内 import 的 alphagen.config 也读到最新值
config_store.apply_to_env()

def _json_safe(value: Any) -> Any:
    """递归把非有限浮点（NaN/±Inf）与 numpy 标量转成 JSON 合规值。

    starlette 的 JSONResponse 用 json.dumps(allow_nan=False)，遇到 NaN/Inf 会抛
    ValueError 导致整个请求 500。计算型端点（回测/稳健性/撮合）在极端数据下可能
    产生非有限值，统一在这里净化为 None（前端按「—」展示），既保证响应可用，
    也符合「不编造数值」的数据真实性铁律。
    """
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    # numpy 数值标量（np.float64 等）经 .item() 归一为 Python 类型后再净化
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        try:
            return _json_safe(value.item())
        except (ValueError, TypeError):
            return None
    return value


class SafeJSONResponse(JSONResponse):
    """全局默认响应类：序列化前净化非有限浮点，杜绝计算端点偶发 500。"""

    def render(self, content: Any) -> bytes:
        return super().render(_json_safe(content))


app = FastAPI(title="AlphaGen Studio API", version="1.0.0", default_response_class=SafeJSONResponse)


@app.middleware("http")
async def require_api_key(request: Request, call_next):
    """当配置 ALPHAGEN_API_KEY 时保护 API；未配置时保留本机开发模式。"""
    expected = os.getenv("ALPHAGEN_API_KEY", "").strip()
    path = request.url.path
    if expected and path.startswith("/api/") and path != "/api/health" and request.method != "OPTIONS":
        supplied = request.headers.get("X-API-Key", "").strip()
        if not supplied:
            authorization = request.headers.get("Authorization", "")
            scheme, _, credential = authorization.partition(" ")
            if scheme.lower() == "bearer":
                supplied = credential.strip()
        if not supplied or not hmac.compare_digest(supplied, expected):
            return JSONResponse(
                status_code=401,
                content={"detail": "缺少或无效的 API Key"},
                headers={"WWW-Authenticate": "Bearer"},
            )
    return await call_next(request)


@app.middleware("http")
async def rate_limit_writes(request: Request, call_next):
    """写操作按来源限流（默认关闭，设置 ALPHAGEN_RATE_LIMIT_PER_MIN 后生效）。"""
    limit = _rate_limit_per_min()
    if (limit > 0 and request.method in ("POST", "PUT", "DELETE", "PATCH")
            and request.url.path.startswith("/api/")
            and request.url.path != "/api/health"):
        host = request.client.host if request.client else "unknown"
        if not _check_rate_limit(host, limit):
            return JSONResponse(
                status_code=429,
                content={"detail": f"请求过于频繁，每分钟最多 {limit} 次写操作，请稍后重试"},
                headers={"Retry-After": "60"},
            )
    return await call_next(request)


# 生产环境通过 ALPHAGEN_CORS_ORIGINS 显式配置前端来源，逗号分隔。
# 默认仅允许本机开发地址，避免将带凭据的 API 暴露给任意网站。
_CORS_ORIGINS = [
    item.strip()
    for item in os.getenv(
        "ALPHAGEN_CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    if item.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key"],
)


# ---- 请求体大小上限（JSON 接口）----
# 浏览器 fetch 发送 JSON 会带 Content-Length，但攻击者可改用 chunked；
# 这里按实际读取字节累计计数（上限内缓冲后重放），超限立即返回 413。
def _guard_setting(env_name: str, cfg_key: str, fallback: int, minimum: int) -> int:
    """资源/安全边界：部署级 ALPHAGEN_* 环境变量优先，否则读前端运行时配置；非法值安全回退。

    与 training._task_setting 同构。部署级 env 与 config 内部的 AG_* 注入名刻意不同，
    避免 apply_to_env() 用前端值覆盖容器注入的部署级配置。
    """
    raw = os.getenv(env_name)
    if raw is None or str(raw).strip() == "":
        try:
            raw = config_store.load_config().get(cfg_key, fallback)
        except Exception:  # noqa: BLE001
            raw = fallback
    try:
        return max(minimum, int(raw))
    except (TypeError, ValueError):
        return fallback


def _max_body_bytes() -> int:
    return _guard_setting("ALPHAGEN_MAX_BODY_BYTES", "GUARD_BODY_MAX_BYTES",
                          16 * 1024 * 1024, 1024)


class _BodySizeLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if not path.startswith("/api/") or path == "/api/data/upload":
            return await self.app(scope, receive, send)
        limit = _max_body_bytes()
        chunks: List[bytes] = []
        total = 0
        while True:
            message = await receive()
            if message.get("type") != "http.request":
                # 客户端提前断开：交给下游按原逻辑处理
                break
            body = message.get("body") or b""
            total += len(body)
            if total > limit:
                from starlette.responses import JSONResponse
                response = JSONResponse(
                    status_code=413,
                    content={"detail": f"请求体超过上限（{limit // 1024}KB），已拒绝"},
                    headers={"Connection": "close"},
                )
                await response(scope, receive, send)
                return
            chunks.append(body)
            if not message.get("more_body"):
                break
        full_body = b"".join(chunks)
        replayed = False

        async def replay_receive():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": full_body, "more_body": False}
            return await receive()

        await self.app(scope, replay_receive, send)


app.add_middleware(_BodySizeLimitMiddleware)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """统一安全响应头与静态资源缓存策略（index.html 不缓存，hash 资源长缓存）。"""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    path = request.url.path
    if path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    elif path.startswith("/assets/"):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        response.headers.setdefault("Cache-Control", "no-cache")
    return response

_QUEUE: PersistentTaskQueue | None = None
_QUEUE_LOCK = threading.Lock()


def _load_persisted_market_rules() -> None:
    """启动时恢复前端维护过的市场规则；损坏文件不阻塞启动。"""
    if not MARKET_RULES_PATH.exists():
        return
    try:
        from single_asset.markets import load_market_overrides
        data = json.loads(MARKET_RULES_PATH.read_text(encoding="utf-8"))
        load_market_overrides(data)
    except Exception as ex:  # noqa: BLE001
        print(f"[warn] 读取 {MARKET_RULES_PATH.name} 失败，使用默认市场规则: {ex}")


_load_persisted_market_rules()


_MARKET_RULES_LOCK = threading.RLock()


def _persist_market_rules() -> None:
    """原子落盘市场规则：唯一临时文件 + 全局锁，写失败清理临时文件。"""
    from single_asset.markets import dump_market_overrides
    with _MARKET_RULES_LOCK:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        tmp = MARKET_RULES_PATH.with_name(f".{MARKET_RULES_PATH.name}.{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_text(json.dumps(dump_market_overrides(), ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, MARKET_RULES_PATH)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def _scrub_local_path(value: Any) -> Any:
    """把服务器本地绝对路径收敛为逻辑标识，避免在接口响应中泄漏目录结构。"""
    if not isinstance(value, str) or not value or not os.path.isabs(value):
        return value
    try:
        resolved = Path(value).resolve()
    except OSError:
        return Path(value).name
    roots = [
        (Path(DATA_DIR).resolve(), "data_uploads"),
        (Path(DEMO_DIR).resolve(), "demo"),
        (Path(OUT_DIR).resolve(), "out"),
        (REPO_ROOT.resolve(), ""),
    ]
    for root, prefix in roots:
        try:
            rel = resolved.relative_to(root).as_posix()
        except ValueError:
            continue
        return f"{prefix}/{rel}" if prefix else rel
    return resolved.name


def _scrub_paths_in_result(value: Any) -> Any:
    """递归清洗结果对象中带 path 字段的绝对路径（任务结果/实验清单展示用）。"""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if isinstance(item, str) and "path" in str(key).lower() and os.path.isabs(item):
                out[key] = _scrub_local_path(item)
            else:
                out[key] = _scrub_paths_in_result(item)
        return out
    if isinstance(value, list):
        return [_scrub_paths_in_result(item) for item in value]
    return value


def _sanitize_manifest(manifest: Dict[str, Any]) -> Dict[str, Any]:
    """实验清单对外展示前清洗绝对路径（兼容历史清单里已写入的绝对路径）。"""
    if not isinstance(manifest, dict):
        return manifest
    out = dict(manifest)
    dataset = out.get("dataset")
    if isinstance(dataset, dict) and dataset.get("path"):
        dataset = dict(dataset)
        dataset["path"] = _scrub_local_path(dataset["path"])
        out["dataset"] = dataset
    result = out.get("result")
    if isinstance(result, dict):
        out["result"] = _scrub_paths_in_result(result)
    return out


# ===========================================================================
# 工具函数
# ===========================================================================
def _resolve_data_path(name: str) -> Path:
    """用当前模块的 DATA_DIR / DEMO_DIR 解析数据路径（支持测试替换目录）。"""
    return resolve_data_path(name, data_dir=DATA_DIR, demo_dir=DEMO_DIR)


def _get_features():
    from alphagen.data.feature_type import FeatureType
    return FeatureType


def _make_parser():
    from alphagen.data.parser import ExpressionParser
    from alphagen.data.expression import Greater, Less, Sub
    return ExpressionParser(
        _all_operators(),
        ignore_case=True,
        # 用户提交的因子表达式禁止 Ref(x, -h) 等前视引用；
        # 训练目标的未来收益由内部代码直接构造，不经过此用户解析器。
        non_positive_time_deltas_allowed=False,
        additional_operator_mapping={"Max": [Greater], "Min": [Less], "Delta": [Sub]},
    )


def _all_operators():
    from alphagen.data import expression as E
    return E.Operators


def _fmt_num(x, nd=4):
    try:
        if x is None:
            return None
        value = float(x)
        # 非有限值（NaN/±Inf）不可 JSON 序列化，且不代表真实指标，统一返回 None（前端显示「—」）
        if not math.isfinite(value):
            return None
        return round(value, nd)
    except (TypeError, ValueError, OverflowError):
        return None


class _ParamValidationError(ValueError):
    """catalog 参数校验失败。作为 ValueError 子类，沿用各接口既有的错误处理路径。"""


def _coerce_params_against_catalog(
    values: Any, defs: List[Dict[str, Any]], *, label: str = "参数"
) -> Dict[str, Any]:
    """按 catalog 参数声明（单一事实源）在服务端强制转换并校验边界。

    前端滑块/下拉约束可被直接 API 调用绕过，这里用同一份 defs 做 type/min/max/options
    校验：未知键忽略（向后兼容），已知键非法一律 400。返回仅含合法已知键的规整字典。
    """
    import math
    raw: Dict[str, Any] = values if isinstance(values, dict) else {}
    out: Dict[str, Any] = {}
    by_key = {d.get("key"): d for d in defs if isinstance(d, dict) and d.get("key")}
    for key, value in raw.items():
        d = by_key.get(key)
        if d is None:
            continue  # 未知键忽略，不因前后端版本差异误伤
        ptype = str(d.get("type", ""))
        if ptype in ("int", "float"):
            if isinstance(value, bool):
                raise _ParamValidationError(f"{label} {key} 需为数字")
            try:
                num = float(value)
            except (TypeError, ValueError):
                raise _ParamValidationError(f"{label} {key} 需为数字")
            if not math.isfinite(num):
                raise _ParamValidationError(f"{label} {key} 需为有限数值")
            if ptype == "int":
                if not num.is_integer():
                    raise _ParamValidationError(f"{label} {key} 需为整数")
                num = int(num)
            if d.get("min") is not None and num < d["min"]:
                raise _ParamValidationError(f"{label} {key} 不能小于 {d['min']}")
            if d.get("max") is not None and num > d["max"]:
                raise _ParamValidationError(f"{label} {key} 不能大于 {d['max']}")
            out[key] = num
        elif ptype == "bool":
            if isinstance(value, str):
                low = value.strip().lower()
                if low in ("true", "1", "yes", "on"):
                    out[key] = True
                elif low in ("false", "0", "no", "off"):
                    out[key] = False
                else:
                    raise _ParamValidationError(f"{label} {key} 需为布尔值")
            else:
                out[key] = bool(value)
        elif ptype == "select":
            options = d.get("options") or []
            if options and value not in options:
                raise _ParamValidationError(f"{label} {key} 只能是: {', '.join(map(str, options))}")
            out[key] = value
        else:
            out[key] = value
    return out


def _causal_signal_position(sig, *, z_mode: str = "expanding", z_window: int = 60,
                            z_clip: float = 3.0, signal_lag: int = 1):
    """把原始因子信号转成因果、可滞后的仓位序列。

    - 标准化只用截至当日的统计量（expanding 或 rolling 窗口），绝不使用未来样本；
    - 可选 signal_lag 把仓位后移 N 个交易日，避免用当日收盘信号同日成交；
    - 输出范围 [-1, 1]，前 min_periods 个样本 / 非法值为 0 仓位。
    """
    import numpy as np

    if z_mode not in ("expanding", "rolling"):
        raise ValueError(f"未知 z_mode: {z_mode}（可选 expanding / rolling）")
    if z_window < 5:
        raise ValueError("z_window 至少为 5")
    if signal_lag < 0 or signal_lag > 20:
        raise ValueError("signal_lag 必须在 0~20 之间")
    arr = np.asarray(sig, dtype=float).reshape(-1)
    n = arr.size
    if n == 0:
        return arr.copy()
    min_periods = min(20, max(2, n))
    finite = np.isfinite(arr)
    vals = np.where(finite, arr, 0.0)
    if z_mode == "rolling":
        import pandas as _pd
        series = _pd.Series(np.where(finite, arr, np.nan))
        mean = series.rolling(z_window, min_periods=min_periods).mean().to_numpy()
        std = series.rolling(z_window, min_periods=min_periods).std(ddof=0).to_numpy()
        cnt = series.rolling(z_window, min_periods=1).count().to_numpy()
    else:
        cnt = np.cumsum(finite.astype(float))
        safe_cnt = np.maximum(cnt, 1.0)
        mean = np.cumsum(vals) / safe_cnt
        var = np.cumsum(vals * vals) / safe_cnt - mean * mean
        std = np.sqrt(np.maximum(var, 0.0))
    z = np.zeros_like(arr, dtype=float)
    ready = finite & (cnt >= min_periods) & (std > 1e-12)
    z[ready] = (arr[ready] - mean[ready]) / (std[ready] + 1e-12)
    pos_raw = np.nan_to_num(np.tanh(np.clip(z, -z_clip, z_clip)))
    if signal_lag > 0:
        return np.concatenate([np.zeros(min(signal_lag, n)), pos_raw[:max(0, n - signal_lag)]])
    return pos_raw


def _debug_errors() -> bool:
    return str(os.getenv("ALPHAGEN_DEBUG", "")).strip().lower() in ("1", "true", "yes", "on")


# ---- 重计算并发闸门：防止公网并发压垮 CPU/内存 ----
_COMPUTE_COND = threading.Condition()
_COMPUTE_ACTIVE = 0
# 队列后台任务通过线程局部变量声明"可等待名额秒数"；HTTP 请求默认 0（快速失败 429）
_COMPUTE_WAIT = threading.local()


def _compute_limit() -> int:
    raw = os.getenv("ALPHAGEN_MAX_COMPUTE_CONCURRENCY")
    if raw is None or str(raw).strip() == "":
        try:
            raw = config_store.load_config().get("COMPUTE_MAX_CONCURRENT", 2)
        except Exception:  # noqa: BLE001
            raw = 2
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return 2


@contextmanager
def _compute_slot():
    """占用一个重计算名额；HTTP 请求超过上限快速返回 429，队列任务可短暂等待。"""
    global _COMPUTE_ACTIVE
    wait_seconds = float(getattr(_COMPUTE_WAIT, "seconds", 0.0) or 0.0)
    deadline = time.monotonic() + wait_seconds
    limit = _compute_limit()
    with _COMPUTE_COND:
        while _COMPUTE_ACTIVE >= limit:
            remaining = deadline - time.monotonic()
            if wait_seconds <= 0 or remaining <= 0:
                raise HTTPException(429, {
                    "detail": "计算资源繁忙，请稍后重试",
                    "active": _COMPUTE_ACTIVE,
                    "max_concurrent": limit,
                })
            _COMPUTE_COND.wait(min(remaining, 0.5))
            limit = _compute_limit()
        _COMPUTE_ACTIVE += 1
    try:
        yield
    finally:
        with _COMPUTE_COND:
            _COMPUTE_ACTIVE = max(0, _COMPUTE_ACTIVE - 1)
            _COMPUTE_COND.notify()


_COMPUTE_ACTIVE  # noqa: B018 - 暴露给测试/诊断


def _compute_active_count() -> int:
    with _COMPUTE_COND:
        return _COMPUTE_ACTIVE


def _gated(func):
    """给同步路由加计算闸门装饰器（保留 FastAPI 可识别的签名）。"""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        with _compute_slot():
            return func(*args, **kwargs)
    return wrapper


def _expression_max_chars() -> int:
    return _guard_setting("ALPHAGEN_MAX_EXPRESSION_CHARS", "GUARD_EXPR_MAX_CHARS", 2000, 64)


def _allowed_operator_names():
    """运行时配置里启用的算子集合；配置缺失/损坏时返回 None（不限制）。"""
    from alphagen.data import expression as E
    try:
        names = config_store.load_config().get("OPERATORS")
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(names, list) or not names:
        return None
    known = {op.__name__ for op in E.Operators}
    allowed = {str(name) for name in names if str(name) in known}
    return allowed or None


def _check_expression_safety(expr_text: str, parsed: Any = None) -> None:
    """校验表达式长度上限与运行时算子白名单（设置页「默认算子集合」对 Web 同样生效）。"""
    from alphagen.data import expression as E

    text = str(expr_text or "").strip()
    if not text:
        return
    limit = _expression_max_chars()
    if len(text) > limit:
        raise HTTPException(400, f"表达式过长（最多 {limit} 字符）")
    allowed = _allowed_operator_names()
    if allowed is None:
        return
    try:
        tree = parsed if parsed is not None else _make_parser().parse(text)
    except Exception:  # noqa: BLE001 - 解析错误由调用方按原有口径处理
        return
    used = set()
    stack = [tree]
    while stack:
        node = stack.pop()
        if isinstance(node, E.Operator):
            used.add(type(node).__name__)
            stack.extend(getattr(node, "operands", ()) or ())
    blocked = sorted(used - allowed)
    if blocked:
        raise HTTPException(
            400,
            f"表达式使用了未启用的算子: {', '.join(blocked)}（可在设置页调整「默认算子集合」）",
        )


# ---- 只读 DataFrame 缓存：避免校验/预览/模拟反复全量解析同一文件 ----
_FRAME_CACHE: "OrderedDict[tuple, Any]" = OrderedDict()
_FRAME_CACHE_LOCK = threading.Lock()
_FRAME_CACHE_MAX = 4


def _read_frame_cached(path: Path):
    from single_asset.data import read_frame

    try:
        stat = path.stat()
        fingerprint = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return read_frame(path)
    with _FRAME_CACHE_LOCK:
        if fingerprint in _FRAME_CACHE:
            _FRAME_CACHE.move_to_end(fingerprint)
            return _FRAME_CACHE[fingerprint].copy()
    df = read_frame(path)
    with _FRAME_CACHE_LOCK:
        _FRAME_CACHE[fingerprint] = df
        _FRAME_CACHE.move_to_end(fingerprint)
        while len(_FRAME_CACHE) > _FRAME_CACHE_MAX:
            _FRAME_CACHE.popitem(last=False)
    return df.copy()


# ---- 上传/生成数据的总存储配额与写操作限流 ----
def _upload_storage_limit_bytes() -> int:
    mb = _guard_setting("ALPHAGEN_MAX_UPLOAD_STORAGE_MB", "GUARD_UPLOAD_MAX_MB", 1024, 1)
    return mb * 1024 * 1024


def _data_dir_usage_bytes(data_dir: Path | None = None) -> int:
    root = Path(data_dir) if data_dir is not None else Path(DATA_DIR)
    total = 0
    try:
        for item in root.iterdir():
            if item.is_file():
                try:
                    total += item.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def _ensure_storage_quota(additional_bytes: int = 0) -> None:
    """数据目录写入前检查总配额，超限抛 413。"""
    quota = _upload_storage_limit_bytes()
    if _data_dir_usage_bytes() + max(0, int(additional_bytes)) > quota:
        raise HTTPException(
            413,
            f"数据目录存储配额不足（上限 {quota // (1024 * 1024)}MB），请先清理旧文件",
        )


def _rate_limit_per_min() -> int:
    return _guard_setting("ALPHAGEN_RATE_LIMIT_PER_MIN", "GUARD_RATE_LIMIT_PER_MIN", 0, 0)


_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: Dict[str, List[float]] = {}


def _check_rate_limit(client_key: str, limit: int) -> bool:
    """按来源做固定 60 秒窗口限流（仅写操作）；返回 False 表示超限。"""
    now = time.monotonic()
    cutoff = now - 60.0
    with _RATE_LOCK:
        bucket = _RATE_BUCKETS.setdefault(client_key, [])
        bucket[:] = [ts for ts in bucket if ts > cutoff]
        if len(bucket) >= limit:
            return False
        bucket.append(now)
        # 轻量清理：桶数量过大时移除已过期键
        if len(_RATE_BUCKETS) > 2048:
            for key in [k for k, v in _RATE_BUCKETS.items() if not v or v[-1] <= cutoff]:
                _RATE_BUCKETS.pop(key, None)
        return True


# ---- 只读数据缓存：按文件 mtime/size 缓存解析后的张量，避免重复解析 ----
_DATA_CACHE: "OrderedDict[tuple, Any]" = OrderedDict()
_DATA_CACHE_LOCK = threading.Lock()
_DATA_CACHE_MAX = 4


def _load_single_data_cached(path: Path, max_backtrack_days: int, max_future_days: int):
    from single_asset.data import load_data

    try:
        stat = path.stat()
        fingerprint = (str(path), stat.st_mtime_ns, stat.st_size,
                       int(max_backtrack_days), int(max_future_days))
    except OSError:
        return load_data(str(path), max_backtrack_days=max_backtrack_days,
                         max_future_days=max_future_days, device="cpu")
    with _DATA_CACHE_LOCK:
        if fingerprint in _DATA_CACHE:
            _DATA_CACHE.move_to_end(fingerprint)
            return _DATA_CACHE[fingerprint]
    import torch
    data = load_data(str(path), max_backtrack_days=max_backtrack_days,
                     max_future_days=max_future_days, device=torch.device("cpu"))
    with _DATA_CACHE_LOCK:
        _DATA_CACHE[fingerprint] = data
        _DATA_CACHE.move_to_end(fingerprint)
        while len(_DATA_CACHE) > _DATA_CACHE_MAX:
            _DATA_CACHE.popitem(last=False)
    return data


def _task_snapshot(task: Dict[str, Any]) -> Dict[str, Any]:
    """在锁内生成任务的脱敏深拷贝，避免并发序列化读到半更新字典。"""
    import copy
    snap = copy.deepcopy(task)
    if isinstance(snap.get("params"), dict):
        snap["params"] = redact_sensitive(snap["params"])
    if "command" in snap:
        snap["command"] = scrub_command_text(snap["command"])
    if isinstance(snap.get("result"), dict):
        snap["result"] = _scrub_paths_in_result(snap["result"])
    if isinstance(snap.get("error"), str):
        snap["error"] = scrub_error_text(snap["error"])
    return snap


def _pool_roots() -> List[Path]:
    return [Path(OUT_DIR).resolve(), Path(DEMO_DIR).resolve()]


def _resolve_pool_file(raw: str) -> Path:
    """把前端传入的因子池标识解析为磁盘路径，只允许 OUT_DIR / DEMO_DIR 内的文件。"""
    if not raw or not str(raw).strip():
        raise HTTPException(400, "缺少因子池路径")
    text = str(raw).strip()
    if text.startswith("demo/"):
        roots = [Path(DEMO_DIR).resolve(), Path(OUT_DIR).resolve()]
        text = text[len("demo/"):]
        candidates = [roots[0] / text, roots[1] / text]
    else:
        roots = _pool_roots()
        req = Path(text)
        candidates = [req] if req.is_absolute() else [r / req for r in roots]
    for candidate in candidates:
        try:
            resolved = candidate.resolve(strict=True)
        except (FileNotFoundError, OSError):
            continue
        if not resolved.is_file():
            continue
        if any(resolved == root or root in resolved.parents for root in roots):
            return resolved
    raise HTTPException(404, "因子池文件不存在或在允许目录之外")


def _pool_logical_id(path: Path) -> str:
    """对外只暴露相对标识，不泄漏服务器绝对路径。"""
    resolved = path.resolve()
    out_root = Path(OUT_DIR).resolve()
    demo_root = Path(DEMO_DIR).resolve()
    if resolved == out_root or out_root in resolved.parents:
        return resolved.relative_to(out_root).as_posix()
    if resolved == demo_root or demo_root in resolved.parents:
        return "demo/" + resolved.relative_to(demo_root).as_posix()
    return path.name


# ===========================================================================
# 1. 元数据 / 系统
# ===========================================================================
@app.get("/api/health")
def health():
    return {"ok": True, "time": datetime.now().isoformat()}


@app.get("/api/catalog")
def get_catalog():
    # 全局配置可能被前端在运行时修改，动态刷新以免返回模块加载时的旧快照
    catalog = dict(CATALOG)
    catalog["global_config"] = config_store.schema_for_catalog()
    from single_asset.markets import list_markets
    catalog["markets"] = list_markets()
    return catalog


@app.get("/api/system/status")
def system_status():
    import importlib
    mods = ["fastapi", "torch", "numpy", "pandas", "pyarrow", "gymnasium",
            "stable_baselines3", "sb3_contrib", "qlib", "gplearn"]
    deps = {}
    for m in mods:
        try:
            mod = importlib.import_module(m)
            deps[m] = {"installed": True, "version": getattr(mod, "__version__", "?")}
        except Exception:
            deps[m] = {"installed": False, "version": None}
    try:
        import torch
        gpu = torch.cuda.is_available()
        device = torch.cuda.get_device_name(0) if gpu else "CPU"
    except Exception:
        gpu, device = False, "unknown"
    # 统计结果产物
    n_pools = len(list(OUT_DIR.rglob("*_pool.json"))) if OUT_DIR.exists() else 0
    n_tasks = len(list(TASKS_DIR.glob("*.json"))) if TASKS_DIR.exists() else 0
    return {
        "deps": deps,
        "gpu_available": gpu,
        "device": device,
        "python": sys.version.split()[0],
        "repo_root": REPO_ROOT.name,
        "stats": {"saved_pools": n_pools, "tasks": n_tasks},
    }


# ===========================================================================
# 1b. 运行时全局配置（前端 Settings 可编辑并真实生效）
# ===========================================================================
@app.get("/api/config")
def config_get():
    return {"ok": True, "config": config_store.load_config(), "schema": config_store.SCHEMA}


@app.post("/api/config")
def config_set(payload: Dict[str, Any] = Body(...)):
    try:
        cfg = config_store.save_config(payload)
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    config_store.apply_to_env()  # 立即对主进程后续 import 生效
    return {"ok": True, "config": cfg, "env": config_store.config_to_env(cfg)}


@app.post("/api/config/reset")
def config_reset():
    cfg = config_store.reset_config()
    config_store.apply_to_env()
    return {"ok": True, "config": cfg, "env": config_store.config_to_env(cfg)}


# ===========================================================================
# 2. 表达式：解析 / 求值
# ===========================================================================
@app.post("/api/expression/parse")
def parse_expression(req: ParseRequest):
    expr = req.expression.strip()
    if not expr:
        raise HTTPException(400, "表达式为空")
    _check_expression_safety(expr)
    try:
        parser = _make_parser()
        e = parser.parse(expr)
        return {"ok": True, "expression": str(e), "error": None}
    except Exception as ex:
        return {"ok": False, "expression": expr, "error": f"{type(ex).__name__}: {ex}"}


@app.post("/api/expression/evaluate")
def evaluate_expression(req: EvaluateRequest):
    """解析表达式 → 计算时序 IC / RankIC / ICIR / IC 序列。"""
    with _compute_slot():
        return _evaluate_expression_impl(req)


def _evaluate_expression_impl(req: EvaluateRequest):
    _check_expression_safety(req.expression)
    try:
        from single_asset.calculator import TimeSeriesAlphaCalculator
        from alphagen.data.expression import Feature, Ref
        from alphagen.data.feature_type import FeatureType

        path = _resolve_data_path(req.data)
        data_all = _load_single_data_cached(path, req.max_backtrack_days,
                                            max(30, req.target_horizon + 5))
        dates = data_all.dates
        end_idx = int(dates.searchsorted(req.train_end, side="right")) if req.train_end else data_all.n_days
        # 目标是未来 target_horizon 日收益；purge 训练尾部，防止标签跨过 train_end。
        end_idx = max(end_idx, 60)
        end_idx = max(0, end_idx - req.target_horizon)
        data = data_all[:end_idx]
        if data.n_days < 30:
            raise ValueError(f"训练区间数据过短({data.n_days}天)，请把训练截止日调后")

        close = Feature(FeatureType.CLOSE)
        target = Ref(close, -req.target_horizon) / close - 1.0
        calc = TimeSeriesAlphaCalculator(data, target=target)

        parser = _make_parser()
        e = parser.parse(req.expression.strip())
        _check_expression_safety(req.expression, parsed=e)
        ic = calc.calc_single_IC_ret(e)
        ric = calc.calc_single_rIC_ret(e)
        icir = calc.calc_icir(e, period=req.ic_period)
        ic_series = calc.calc_ic_series(e, period=req.ic_period)
        ic_tstat = calc.calc_newey_west_tstat(e, period=req.ic_period)
        vals = calc.evaluate_alpha(e)

        #  downsamples IC 序列用于前端画图
        s = ic_series.detach().cpu().numpy()
        step = max(1, len(s) // 120)
        s = s[::step]
        return {
            "ok": True,
            "expression": str(e),
            "n_days": data.n_days,
            "ic": _fmt_num(ic),
            "rank_ic": _fmt_num(ric),
            "icir": _fmt_num(icir),
            "ic_tstat": _fmt_num(ic_tstat),
            "ic_periods": int(len(ic_series)),
            "ic_series": [_fmt_num(float(x), 5) for x in s],
            "factor_min": _fmt_num(float(vals.min()), 5),
            "factor_max": _fmt_num(float(vals.max()), 5),
            "factor_mean": _fmt_num(float(vals.mean()), 5),
        }
    except HTTPException:
        raise
    except Exception as ex:
        detail = traceback.format_exc()
        print(f"[evaluate] {detail}")
        payload = {"ok": False, "error": f"{type(ex).__name__}: {ex}"}
        if _debug_errors():
            payload["trace"] = detail[-800:]
        return payload


# ===========================================================================
# 3. 数据管理
# ===========================================================================
@app.get("/api/data/list")
def data_list():
    items = []
    for d, label in [(DATA_DIR, "uploaded"), (DEMO_DIR, "demo")]:
        for p in sorted(d.glob("*")):
            # 跳过隐藏文件与上传中的临时文件（__uploading__*），避免列表出现半成品或 stat 竞态失败
            if not is_valid_data_filename(p.name):
                continue
            if p.suffix.lower() in {".csv", ".parquet", ".pq", ".feather", ".ft", ".gz", ".txt"}:
                try:
                    st = p.stat()
                except OSError:
                    continue
                if not p.is_file():
                    continue
                items.append({
                    "name": p.name,
                    "source": label,
                    "size_kb": round(st.st_size / 1024, 1),
                    "path": p.name,
                    "modified": datetime.fromtimestamp(st.st_mtime).isoformat(),
                })
    return {"items": items}


def _validate_uploaded(df) -> Dict[str, Any]:
    """对上传数据做导入校验，返回结构化报告（两种口径双评）。"""
    from single_asset.validate import validate_frame
    return validate_frame(df)


@app.post("/api/data/upload")
async def data_upload(file: UploadFile = File(...)):
    from starlette.concurrency import run_in_threadpool

    safe = Path(file.filename or "upload.csv").name
    if not is_valid_data_filename(safe):
        raise HTTPException(400, f"非法文件名: {safe or '(空)'}")
    dest = DATA_DIR / safe
    # 唯一临时名：并发上传同名文件不会共用同一个临时文件互相截断
    tmp = DATA_DIR / f"__uploading__{uuid.uuid4().hex}__{safe}"
    total = 0
    quota = _upload_storage_limit_bytes()
    existing_usage = _data_dir_usage_bytes()
    try:
        # 流式分块读取并限制单文件大小与目录总配额，防止恶意大文件导致 OOM/磁盘写满
        with open(tmp, "wb") as f:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        413,
                        f"文件超过 {MAX_UPLOAD_BYTES // (1024 * 1024)}MB 上限，已拒绝",
                    )
                if existing_usage + total > quota:
                    raise HTTPException(
                        413,
                        f"数据目录存储配额不足（上限 {quota // (1024 * 1024)}MB），请先清理旧文件",
                    )
                f.write(chunk)

        try:
            from single_asset.data import read_frame
            # 解析与校验是同步 CPU/IO 工作，放线程池执行避免阻塞事件循环
            df = await run_in_threadpool(read_frame, tmp)
        except HTTPException:
            raise
        except Exception as ex:
            raise HTTPException(400, f"文件无法解析为数据表: {ex}")

        report = await run_in_threadpool(_validate_uploaded, df)
        if not report.get("ok"):
            # 两种口径都不可用：拒绝导入，附诊断报告
            raise HTTPException(
                400,
                {
                    "detail": "数据校验未通过，已拒绝导入（该数据在挖掘时必然失败）",
                    "report": report,
                },
            )
        # 校验通过：原子替换落盘并返回报告（含警告）
        overwritten = dest.exists()
        os.replace(tmp, dest)
        return {
            "ok": True,
            "name": safe,
            "rows": len(df),
            "columns": [str(c) for c in df.columns],
            "report": report,
            "overwritten": overwritten,
        }
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


@app.get("/api/data/validate")
@_gated
def data_validate(name: str = "", mode: str = "auto"):
    """对已上传 / 示例数据做导入校验。

    mode=auto(默认) 双口径评估；mode=single|cross 只返回指定口径的诊断。
    """
    path = _resolve_data_path(name)
    try:
        from single_asset.validate import (
            validate_frame, validate_single, validate_cross,
        )
        df = _read_frame_cached(path)
        if mode == "single":
            return {"ok": True, "name": path.name, "mode": "single",
                    "result": validate_single(df)}
        if mode == "cross":
            return {"ok": True, "name": path.name, "mode": "cross",
                    "result": validate_cross(df)}
        return {"ok": True, "name": path.name, "mode": "auto",
                "report": validate_frame(df)}
    except HTTPException:
        raise
    except Exception as ex:
        raise HTTPException(400, f"校验失败: {ex}")


@app.post("/api/data/generate")
@_gated
def data_generate(req: GenerateDataRequest):
    import numpy as np
    import pandas as pd
    # 独立 RNG，避免污染同进程其他计算的全局随机状态
    rng = np.random.default_rng(req.seed)
    n = req.n_days
    _ensure_storage_quota(max(1, n) * 160)
    try:
        dates = pd.bdate_range(req.start, periods=n)
    except Exception as ex:
        raise HTTPException(400, f"起始日期无效（{req.start}）: {ex}")
    ret = rng.normal(req.drift, req.volatility, n)
    close = req.start_price * np.exp(np.cumsum(ret))
    open_ = close * (1 + rng.normal(0, req.open_noise, n))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, req.hl_noise, n)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, req.hl_noise, n)))
    volume = rng.lognormal(req.volume_mu, req.volume_sigma, n)
    df = pd.DataFrame({
        "date": dates.strftime("%Y-%m-%d"),
        "open": open_, "high": high, "low": low,
        "close": close, "volume": volume, "vwap": (high + low + close) / 3,
    })
    name = write_dataset(df, Path(req.filename).name, req.fmt, data_dir=DATA_DIR)
    report = _validate_uploaded(df)
    return {"ok": True, "name": name, "rows": n,
            "columns": list(df.columns), "report": report}


@app.post("/api/data/fuyao/search")
def data_fuyao_search(req: FuyaoSearchRequest):
    """标的检索：按名称 / 代码解析 thscode，供前端下拉选择。

    q 与 API Key 均由前端本次 POST 传入，key 不进 URL；后端不读任何环境变量。
    """
    if not req.q or not req.q.strip():
        return {"ok": True, "items": []}
    key = fuyao_client.normalize_api_key(req.api_key)
    if key is None:
        raise HTTPException(400, "未配置 API Key：请在页面填入后重试（本次使用，不会保存）")
    try:
        items = fuyao_client.search_tickers(
            req.q, key, limit=req.limit,
            exchange=req.exchange, asset_type=req.asset_type,
        )
        return {"ok": True, "items": items}
    except fuyao_client.FuyaoError as ex:
        raise HTTPException(400, str(ex))
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(400, f"标的检索失败: {type(ex).__name__}: {ex}")


@app.post("/api/data/fuyao/fetch")
def data_fuyao_fetch(req: FuyaoFetchRequest):
    """拉取同花顺 fuyao 行情（股票/指数/ETF/期货/期权 × 历史/快照/分时）→ OHLCV → 校验落盘。"""
    import pandas as pd
    key = fuyao_client.normalize_api_key(req.api_key)
    if key is None:
        raise HTTPException(400, "未配置 API Key：请在页面填入后重试（本次使用，不会保存）")
    codes = fuyao_client._code_list(req.thscode)
    if not codes:
        raise HTTPException(400, "thscode 不能为空")
    try:
        if req.mode == "history":
            if req.batch:
                rows = fuyao_client.fetch_ohlcv_batch(
                    req.asset_type, codes, req.start, req.end, key,
                    adjust=req.adjust, interval=req.interval,
                )
            else:
                if len(codes) != 1:
                    raise fuyao_client.FuyaoError("单标的拉取 thscode 不能包含逗号；多标的请开启批量模式（batch）")
                rows = fuyao_client.fetch_ohlcv(
                    codes[0], req.start, req.end, key,
                    adjust=req.adjust, interval=req.interval,
                    asset_type=req.asset_type,
                )
        elif req.mode == "snapshot":
            rows = fuyao_client.fetch_snapshot(req.asset_type, codes, key)
        else:  # intraday
            if len(codes) != 1:
                raise fuyao_client.FuyaoError("分时行情仅支持单个 thscode")
            rows = fuyao_client.fetch_intraday(
                req.asset_type, codes[0], key,
                session=req.session, trade_date=req.trade_date,
            )
    except fuyao_client.FuyaoError as ex:
        raise HTTPException(400, str(ex))
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(400, f"行情拉取失败: {type(ex).__name__}: {ex}")

    df = pd.DataFrame(rows)
    # 日期列统一字符串，避免 parquet 读取后类型漂移
    df["date"] = df["date"].astype(str)
    _ensure_storage_quota(len(df) * max(1, len(df.columns)) * 16)
    report = _validate_uploaded(df)
    try:
        name = write_dataset(df, req.filename, req.fmt, data_dir=DATA_DIR)
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    return {
        "ok": True, "name": name,
        "asset_type": req.asset_type, "mode": req.mode, "batch": bool(req.batch),
        "thscode": req.thscode, "thscodes": codes,
        "adjust": req.adjust if (req.mode == "history" and req.asset_type == "a-share") else None,
        "interval": req.interval,
        "start": req.start, "end": req.end,
        "session": req.session if req.mode == "intraday" else None,
        "trade_date": req.trade_date if req.mode == "intraday" else None,
        "rows": len(df), "columns": list(df.columns), "report": report,
    }


@app.get("/api/data/preview")
@_gated
def data_preview(name: str = "", rows: int = Query(default=30, ge=1, le=500)):
    path = _resolve_data_path(name)
    try:
        df = _read_frame_cached(path)
        head = df.head(rows).copy()
        # 日期列转字符串
        for c in head.columns:
            if "date" in str(c).lower():
                head[c] = head[c].astype(str)
        return {
            "ok": True,
            "name": path.name,
            "total_rows": len(df),
            "columns": [str(c) for c in df.columns],
            "rows": json.loads(head.to_json(orient="records", date_format="iso")),
        }
    except Exception as ex:
        raise HTTPException(400, f"预览失败: {ex}")


# ===========================================================================
# 4. 训练任务路由（执行与持久化逻辑见 web/api/training.py）
# ===========================================================================
@app.post("/api/train/start")
def train_start(req: TrainRequest):
    cmd = _build_command(req.method, req.params)
    env_overrides = _param_env(req.method, req.params)
    if req.dry_run:
        return {"ok": True, "dry_run": True, "command": _display_command(cmd),
                "env": redact_env(env_overrides)}
    task_id = datetime.now().strftime("%Y%m%d%H%M%S") + "_" + uuid.uuid4().hex[:6]
    task = {
        "id": task_id,
        "method": req.method,
        "method_name": next((m["name"] for m in CATALOG["methods"] if m["key"] == req.method), req.method),
        # 内存与接口中同样不保留明文密钥；真实密钥只进入子进程环境变量
        "params": redact_sensitive(req.params),
        "command": _display_command(cmd),
        "status": "queued",
        "progress": 0.0,
        "log": [],
        "created_at": datetime.now().isoformat(),
    }
    max_concurrent, timeout_seconds = _task_limits()
    task["resource_limits"] = {"max_concurrent_tasks": max_concurrent, "timeout_seconds": timeout_seconds}
    with TASKS_LOCK:
        active = _active_task_count()
        if active >= max_concurrent:
            raise HTTPException(429, {
                "detail": "训练任务数量已达到并发上限",
                "active_tasks": active,
                "max_concurrent_tasks": max_concurrent,
            })
        TASKS[task_id] = task
        _persist_task(task)
        _start_task_thread(task_id, cmd, env_overrides)
    return {"ok": True, "task_id": task_id, "command": task["command"],
            "resource_limits": {"max_concurrent_tasks": max_concurrent,
                                "timeout_seconds": timeout_seconds}}


@app.get("/api/train/list")
def train_list(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    """分页返回任务摘要，并在读取列表时执行一次历史清理。"""
    with TASKS_LOCK:
        _prune_task_history()
        items = sorted(
            TASKS.values(),
            key=lambda x: x.get("created_at", ""),
            reverse=True,
        )
        total = len(items)
        page = items[offset:offset + limit]
        summaries = [
            {k: v for k, v in _task_snapshot(task).items()
             if k not in {"log", "log_entries", "result"}}
            for task in page
        ]
    return {
        "items": summaries,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(summaries) < total,
    }


@app.get("/api/train/status/{task_id}")
def train_status(task_id: str):
    with TASKS_LOCK:
        task = TASKS.get(task_id)
        if not task:
            raise HTTPException(404, "任务不存在")
        return _task_snapshot(task)


@app.get("/api/train/log/{task_id}")
def train_log_download(task_id: str):
    """下载完整任务日志（前端"一键下载 .log"用）。

    task_id 由服务端生成（日期+hex），仍做纯文件名校验防路径遍历；
    优先读内存中的 TASKS，否则从 TASKS_DIR 恢复的历史任务 JSON 兜底。
    """
    if not task_id or task_id in (".", "..") or "/" in task_id or "\\" in task_id:
        raise HTTPException(400, "非法任务 ID")
    log_path = TASKS_DIR / f"{task_id}.log"
    if not log_path.exists() or log_path.parent.resolve() != TASKS_DIR.resolve():
        raise HTTPException(404, "日志不存在")
    from fastapi.responses import PlainTextResponse
    content = log_path.read_text(encoding="utf-8", errors="replace")
    return PlainTextResponse(
        content,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{task_id}.log"'},
    )


@app.post("/api/train/stop/{task_id}")
def train_stop(task_id: str):
    proc_pid = None
    with TASKS_LOCK:
        task = TASKS.get(task_id)
        if not task:
            raise HTTPException(404, "任务不存在")
        status = task.get("status")
        if status == "queued":
            # 排队任务尚未启动：先置取消标志，worker 即使已被调度也不得创建子进程。
            task["cancel_requested"] = True
            task["stop_requested"] = True
            task["status"] = "stopped"
            task["finished_at"] = datetime.now().isoformat()
            _persist_task(task)
        elif status == "running":
            task["stop_requested"] = True
            task["status"] = "stopped"
            task["finished_at"] = datetime.now().isoformat()
            proc_pid = task.get("pid")
            _persist_task(task)
        return_status = task.get("status")

    if proc_pid:
        # worker 负责持有 Popen 对象并在退出时兜底；此处按进程组终止，覆盖其后代。
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc_pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               check=False, timeout=10)
            else:
                os.killpg(proc_pid, signal.SIGTERM)
                def _escalate_if_still_alive():
                    import time
                    time.sleep(5)
                    try:
                        os.killpg(proc_pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    except OSError:
                        pass
                threading.Thread(target=_escalate_if_still_alive, daemon=True).start()
        except ProcessLookupError:
            pass
        except subprocess.TimeoutExpired:
            pass
        except OSError as ex:
            raise HTTPException(400, f"停止失败: {ex}")
    return {"ok": True, "status": return_status}


# ===========================================================================
# 5. 因子池结果
# ===========================================================================
@app.get("/api/pool/list")
def pool_list():
    items = []
    if OUT_DIR.exists():
        # 三类产物：挖掘因子池 *_pool.json + 强基线 alpha158_lgbm_*.json + Naive naive_*.json
        # 两类基线都是"要超越/要跑赢的目标"，必须与因子池一同展示。
        seen: set[str] = set()
        candidates = (list(OUT_DIR.rglob("*_pool.json"))
                      + list(OUT_DIR.rglob("alpha158_lgbm_*.json"))
                      + list(OUT_DIR.rglob("naive_*.json")))
        for p in sorted(candidates):
            if str(p) in seen:
                continue
            seen.add(str(p))
            try:
                d = json.loads(p.read_text())
                is_baseline = (p.name.startswith("alpha158_lgbm_") or p.name.startswith("naive_")
                               or ("top_features" in d and "exprs" not in d))
                metric_label = "IC"
                # 真实收益/回撤：挖掘池与 LGBM 新产物落盘在 trade_metrics；
                # Naive 落在顶层；旧产物无该字段时为 None，前端显示「—」而非编造。
                tm = d.get("trade_metrics") or {}
                is_naive = d.get("method") == "naive"
                total_return = d.get("total_return", tm.get("total_return"))
                max_drawdown = d.get("max_drawdown", tm.get("max_drawdown"))
                if is_baseline:
                    if is_naive:
                        # Naive 恒定信号 IC=0，用年化收益作为展示指标，避免误读成 IC
                        size = int(d.get("n_points", 0))
                        best_ic = d.get("annual_return")
                        metric_label = "年化收益"
                    else:
                        size = len(d.get("top_features", []))
                        best_ic = d.get("oos_ic")
                    kind = "baseline"
                else:
                    exprs = d.get("exprs", [])
                    size = len(exprs)
                    best_ic = d.get("best_ic_ret")
                    kind = "pool"
                items.append({
                    "path": _pool_logical_id(p),
                    "name": p.name,
                    "size": size,
                    "best_ic": _fmt_num(best_ic),
                    "total_return": _fmt_num(total_return),
                    "max_drawdown": _fmt_num(max_drawdown),
                    "modified": datetime.fromtimestamp(p.stat().st_mtime).isoformat(),
                    "kind": kind,
                    "method": d.get("method"),
                    "metric_label": metric_label,
                })
            except Exception:
                pass
    # 无真实产物时返回空列表，由前端展示「去挖掘」空状态；绝不生成示例池或编造指标。
    return {"items": sorted(items, key=lambda x: x["modified"], reverse=True)}


@app.get("/api/pool/detail")
def pool_detail(path: str):
    p = _resolve_pool_file(path)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception as ex:
        raise HTTPException(400, f"读取失败: {ex}")
    exprs = d.get("exprs", [])
    weights = d.get("weights", [])
    ics = d.get("ics_ret", [])
    rows = []
    if exprs:
        for i, e in enumerate(exprs):
            rows.append({
                "index": i,
                "expr": str(e),
                "weight": _fmt_num(weights[i], 5) if i < len(weights) else None,
                "ic": _fmt_num(ics[i], 4) if i < len(ics) else None,
            })
        kind = "pool"
        best_ic = d.get("best_ic_ret")
        eval_cnt = d.get("eval_cnt")
    elif "top_features" in d:
        # Alpha158+LGBM 基线：无表达式池，用特征重要性作为明细展示
        kind = "baseline"
        best_ic = d.get("oos_ic")
        eval_cnt = d.get("n_oos")
        for i, item in enumerate(d.get("top_features", [])):
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                fname, imp = item[0], item[1]
            elif isinstance(item, dict):
                fname = item.get("feature") or item.get("name")
                imp = item.get("importance") or item.get("weight")
            else:
                continue
            rows.append({"index": i, "expr": str(fname), "weight": _fmt_num(imp, 5), "ic": None})
    elif d.get("method") == "naive":
        # Naive 买入持有基线：无表达式、无特征重要性，恒定信号 IC=0。
        # 用收益/风险指标作为明细行展示，避免点进去一片空白或误标成 IC。
        kind = "baseline"
        best_ic = None  # 恒定信号无 IC 可比，不填充 best_ic 以免被当成 IC
        eval_cnt = d.get("n_oos") or d.get("n_oos_days")
        metric_rows = [
            ("累计收益 total_return", d.get("total_return")),
            ("年化收益 annual_return", d.get("annual_return")),
            ("年化波动 annual_vol", d.get("annual_vol")),
            ("夏普比率 sharpe", d.get("sharpe")),
            ("最大回撤 max_drawdown", d.get("max_drawdown")),
        ]
        for i, (label, val) in enumerate(metric_rows):
            rows.append({"index": i, "expr": label, "weight": _fmt_num(val, 5), "ic": None})
    else:
        kind = "unknown"
        best_ic = d.get("best_ic_ret")
        eval_cnt = d.get("eval_cnt")
    tm = d.get("trade_metrics") or {}
    # Naive 收益/回撤在顶层，其它方法在 trade_metrics；统一取出供前端展示。
    detail_total = d.get("total_return", tm.get("total_return"))
    detail_mdd = d.get("max_drawdown", tm.get("max_drawdown"))
    detail_sharpe = d.get("sharpe", tm.get("sharpe"))
    detail_annual = d.get("annual_return", tm.get("annual_return"))
    return {
        "name": p.name,
        "kind": kind,
        "method": d.get("method"),
        "best_ic": _fmt_num(best_ic),
        "metric_label": "年化收益" if d.get("method") == "naive" else "IC",
        "note": d.get("compare_note"),
        "eval_cnt": eval_cnt,
        "trade_metrics": {
            "total_return": _fmt_num(detail_total),
            "max_drawdown": _fmt_num(detail_mdd),
            "sharpe": _fmt_num(detail_sharpe),
            "annual_return": _fmt_num(detail_annual),
        },
        "rows": rows,
    }


# ===========================================================================
# 6. 回测
# ===========================================================================
@app.post("/api/backtest/run")
def backtest_run(req: BacktestRequest):
    """
    单标的简化回测（择时）：信号 = 表达式值 → 因果标准化 → 持仓权重。
    返回净值曲线与风险指标。
    """
    with _compute_slot():
        return _run_backtest_impl(req)


def _run_backtest_impl(req: BacktestRequest):
    tracer = StageTracer()
    try:
        # 服务端按 catalog 声明校验回测参数，防止绕过前端滑块注入极端值
        params = _coerce_params_against_catalog(req.params, CATALOG["backtest_params"], label="回测参数")
        import numpy as np
        from single_asset.calculator import TimeSeriesAlphaCalculator
        from alphagen.data.expression import Feature, Ref
        from alphagen.data.feature_type import FeatureType

        path = _resolve_data_path(req.data)
        tracer.mark("resolve_data", f"data={req.data or 'demo'}")
        data = _load_single_data_cached(path, 60, 30)
        tracer.mark("load_data", f"n_days={data.n_days} n_stocks={data.n_stocks}")
        close_f = Feature(FeatureType.CLOSE)
        target = Ref(close_f, -1) / close_f - 1.0
        calc = TimeSeriesAlphaCalculator(data, target=target)

        expr_used = req.expression.strip()
        if expr_used:
            e = _make_parser().parse(expr_used)
            _check_expression_safety(expr_used, parsed=e)
        else:
            e = Ref(close_f, 20) / close_f - 1.0
            expr_used = str(e)
        tracer.mark("parse_expression", expr_used[:120])
        sig = calc.evaluate_alpha(e).detach().cpu().numpy().reshape(-1)
        tracer.mark("evaluate_signal", f"signal_len={len(sig)}")

        ret = target.evaluate(data).detach().cpu().numpy().reshape(-1)
        n = min(len(sig), len(ret))
        sig, ret = sig[:n], ret[:n]
        # 信号→仓位：只用截至当日的统计量做因果标准化（避免全样本均值/方差引入前视），
        # 再截断到 [-z_clip,z_clip] 并 tanh 映射为 [-1,1]；可配置信号滞后防止同日执行偏差。
        z_clip = float(params.get("z_clip", 3.0))
        z_mode = str(params.get("z_mode", "expanding") or "expanding").lower()
        z_window = int(params.get("z_window", 60) or 60)
        signal_lag = max(0, int(params.get("signal_lag", 1) or 0))
        pos = _causal_signal_position(sig, z_mode=z_mode, z_window=z_window,
                                      z_clip=z_clip, signal_lag=signal_lag)
        ret = np.nan_to_num(ret)
        tracer.mark("signal_to_position",
                    f"z_clip={z_clip} z_mode={z_mode} z_window={z_window} lag={signal_lag} n={n}")

        open_cost = float(params.get("open_cost", 0.0015))
        close_cost = float(params.get("close_cost", 0.0015))
        cost_model = str(params.get("cost_model", "flat") or "flat")
        market = str(params.get("market", "CN") or "CN")
        slippage_bps = float(params.get("slippage_bps", 0.0) or 0.0)
        capital = float(params.get("capital", 1000000.0) or 1000000.0)
        if capital <= 0:
            raise ValueError("capital 必须为正数")
        turnover = np.abs(np.diff(np.concatenate([[0], pos])))
        delta_pos = np.diff(np.concatenate([[0.0], pos]))
        if cost_model == "market":
            from single_asset.markets import market_fees
            cost = np.zeros_like(turnover, dtype=float)
            fee_totals = {"commission": 0.0, "stamp_duty": 0.0, "transfer_fee": 0.0, "total_fee": 0.0}
            for t in range(len(delta_pos)):
                d = float(delta_pos[t])
                if abs(d) <= 1e-12:
                    continue
                notional = abs(d) * capital
                side = "buy" if d > 0 else "sell"
                fees = market_fees(side, notional, market)
                for k in fee_totals:
                    fee_totals[k] += fees[k]
                cost[t] = fees["total_fee"] / capital + abs(d) * slippage_bps / 1e4
            cost_detail = {
                "cost_model": "market",
                "market": market,
                "capital": capital,
                "slippage_bps": slippage_bps,
                "fees": {k: round(v, 4) for k, v in fee_totals.items()},
                "total_cost": round(float(cost.sum()), 6),
                "effective_cost_rate": round(float(cost.sum() / max(turnover.sum(), 1e-9)), 6),
                "turnover": round(float(turnover.sum()), 4),
            }
        elif cost_model == "flat":
            cost = turnover * (open_cost + close_cost)
            cost_detail = {
                "cost_model": "flat",
                "open_cost": open_cost,
                "close_cost": close_cost,
                "total_cost": round(float(cost.sum()), 6),
                "turnover": round(float(turnover.sum()), 4),
            }
        else:
            raise ValueError(f"未知 cost_model: {cost_model}（可选 flat / market）")
        strat_ret = pos * ret - cost
        tracer.mark("apply_cost", json.dumps(cost_detail, ensure_ascii=False))

        equity = np.cumprod(1 + strat_ret)
        bench = np.cumprod(1 + ret)
        # 指标
        ann = int(params.get("ann", 252))
        sharpe = float(np.mean(strat_ret) / (np.std(strat_ret) + 1e-9) * ann ** 0.5)
        total_return = float(equity[-1] - 1)
        # 负数的小数幂会产生复数（如 -0.05 ** 0.21），float() 抛 TypeError。
        # 极端亏损/脏数据下 equity 可能 <= 0，钳到 0 表示"本金亏光"，年化 -100%。
        final_equity = max(float(equity[-1]), 0.0)
        annual_return = float(final_equity ** (ann / max(n, 1)) - 1)
        drawdown = equity / np.maximum.accumulate(equity) - 1
        max_dd = float(drawdown.min())
        metrics = {
            "sharpe": _fmt_num(sharpe, 3),
            "annual_return": _fmt_num(annual_return, 4),
            "total_return": _fmt_num(total_return, 4),
            "max_drawdown": _fmt_num(max_dd, 4),
            "win_rate": _fmt_num(float((strat_ret > 0).mean()), 4),
        }
        from single_asset.robustness import deflated_sharpe_ratio
        import numpy as _np
        _sr, _skew, _kurt = 0.0, 0.0, 3.0
        _m, _s = float(_np.mean(strat_ret)), float(_np.std(strat_ret, ddof=1)) if len(strat_ret) > 1 else 0.0
        _sr = _m / _s if _s > 1e-12 else 0.0
        _c = strat_ret - _np.mean(strat_ret)
        _m2 = float(_np.mean(_c ** 2))
        if _m2 > 1e-24:
            _skew = float(_np.mean(_c ** 3) / (_m2 ** 1.5))
            _kurt = float(_np.mean(_c ** 4) / (_m2 ** 2))
        try:
            robustness = deflated_sharpe_ratio(
                _sr * ann ** 0.5, max(len(strat_ret), 2),
                int(params.get("n_trials", 1)), _skew, _kurt, ann,
            )
        except Exception:
            robustness = None
        tracer.mark("compute_metrics", str(metrics))
        trace = make_trace(
            expression=expr_used, n_days=n, signal=sig, pos=pos,
            turnover=turnover, cost=cost, strat_ret=strat_ret, metrics=metrics,
            z_clip=z_clip, open_cost=open_cost, close_cost=close_cost, ann=ann,
            events=tracer.dump(),
        )
        logs = [f"[{e['stage']}] +{e['step_ms']}ms  {e['detail']}" for e in tracer.dump()]
        step = max(1, n // 160)
        return {
            "ok": True,
            "n_days": n,
            "metrics": metrics,
            "equity": [_fmt_num(float(x), 4) for x in equity[::step]],
            "benchmark": [_fmt_num(float(x), 4) for x in bench[::step]],
            "logs": logs,
            "trace": trace,
            "robustness": robustness,
            "cost_detail": cost_detail,
            "signal_meta": {
                "z_mode": z_mode, "z_window": z_window, "z_clip": z_clip,
                "signal_lag": signal_lag, "causal": True,
            },
        }
    except HTTPException:
        raise
    except Exception as ex:
        detail = traceback.format_exc()
        print(f"[backtest] {detail}")
        payload = {"ok": False, "error": f"{type(ex).__name__}: {ex}",
                   "logs": [f"[ERROR] {ex}"]}
        if _debug_errors():
            payload["trace"] = detail[-800:]
        return payload


# ===========================================================================
# 7. 方法对比（仅方法特性 + 真实落盘产物指标，无任何示意值）
# ===========================================================================
# 方法的定性事实（类别/速度/口径依赖），不含任何编造的性能数值。
_METHOD_SPECS = [
    {"method": "RL (PPO) 强化学习", "tag": "single_asset", "category": "mining",
     "speed": "中", "needs_qlib": False, "single_asset": True, "cross_section": True,
     "is_baseline": False, "color": "#2563eb"},
    {"method": "GP 遗传规划 (官方 gplearn)", "tag": "gp", "category": "mining",
     "speed": "快", "needs_qlib": False, "single_asset": True, "cross_section": True,
     "is_baseline": False, "color": "#ea580c"},
    {"method": "纯 LLM 迭代", "tag": "llm", "category": "mining",
     "speed": "慢", "needs_qlib": False, "single_asset": True, "cross_section": True,
     "is_baseline": False, "color": "#0891b2"},
    {"method": "Alpha158 + LightGBM ★基线", "tag": "alpha158_lgbm", "category": "baseline",
     "speed": "快", "needs_qlib": False, "single_asset": True, "cross_section": True,
     "is_baseline": True, "color": "#c2410c"},
    {"method": "Naive 买入持有 ★基线", "tag": "naive", "category": "baseline",
     "speed": "快", "needs_qlib": False, "single_asset": True, "cross_section": True,
     "is_baseline": True, "color": "#64748b"},
]

# 实验清单方法标识 → 对比页 tag 的映射。各 CLI 落盘口径不同：RL 写 parameters.algorithm，
# GP/LLM 写 parameters.method，Alpha158+LGBM/Naive 仅体现在实验目录名（无 method 参数）。
_METHOD_TAG_ALIASES = {
    "single_asset_rl": "single_asset", "rl": "single_asset", "single_asset": "single_asset",
    "gp": "gp", "llm": "llm",
    "alpha158_lgbm": "alpha158_lgbm", "lgbm": "alpha158_lgbm", "alpha158": "alpha158_lgbm",
    "naive": "naive",
}


def _experiment_method_tag(exp: Dict[str, Any]) -> Optional[str]:
    """从一条真实实验清单解析所属方法 tag；字段缺失返回 None（绝不猜测）。"""
    params = exp.get("parameters") or {}
    # 优先级：显式 method > algorithm > 实验目录名中的方法前缀
    for key in ("method", "algorithm"):
        val = str(params.get(key) or "").strip().lower()
        if val in _METHOD_TAG_ALIASES:
            return _METHOD_TAG_ALIASES[val]
    run_dir = str(exp.get("run_dir") or exp.get("path") or "").lower()
    for prefix, tag in (("alpha158_lgbm", "alpha158_lgbm"), ("naive", "naive"),
                        ("single_asset_rl", "single_asset")):
        if prefix in run_dir:
            return tag
    return None


def _real_metrics_by_method() -> Dict[str, Dict[str, Any]]:
    """从真实落盘的实验清单与因子池产物聚合各方法的最新指标；无产物则为空。

    Naive 恒定信号 IC 恒为 0（这是其定义，不是示意值）；其余方法的 IC/收益/回撤
    一律取实验清单 result 或产物 trade_metrics 的真实落盘值，缺失即为 None。
    """
    latest: Dict[str, Dict[str, Any]] = {}
    try:
        experiments = _experiment_items(limit=500)["items"]
    except Exception:  # noqa: BLE001
        experiments = []
    for exp in experiments:
        tag = _experiment_method_tag(exp)
        if not tag:
            continue
        result = exp.get("result") or {}
        tm = result.get("trade_metrics") or {}
        finished = str(exp.get("finished_at") or exp.get("started_at") or "")
        prev = latest.get(tag)
        if prev and prev.get("_finished", "") > finished:
            continue
        latest[tag] = {
            "_finished": finished,
            "ic": _first_number(result.get("oos_ic"), result.get("best_ic_ret"),
                                result.get("ic"), result.get("rank_ic")),
            "rank_ic": _first_number(result.get("oos_rank_ic"), result.get("rank_ic")),
            "total_return": _first_number(tm.get("total_return"), result.get("total_return")),
            "max_drawdown": _first_number(tm.get("max_drawdown"), result.get("max_drawdown")),
        }
    return latest


def _first_number(*values: Any) -> Optional[float]:
    """取第一个有限数值；全缺失返回 None（前端显示「—」，绝不编造）。"""
    for v in values:
        if isinstance(v, bool) or v is None:
            continue
        try:
            num = float(v)
        except (TypeError, ValueError):
            continue
        if num == num and abs(num) != float("inf"):
            return num
    return None


@app.get("/api/methods/compare")
def methods_compare():
    real = _real_metrics_by_method()
    items: List[Dict[str, Any]] = []
    for spec in _METHOD_SPECS:
        item = dict(spec)
        metrics = real.get(item["tag"], {})
        # Naive 恒定信号：IC 与 RankIC 按定义为 0（真实性质，非示意）；收益/回撤仍需真实产物。
        if item["tag"] == "naive":
            ic, rank_ic = 0.0, 0.0
        else:
            ic = metrics.get("ic")
            rank_ic = metrics.get("rank_ic")
        item.update({
            "ic": _fmt_num(ic) if ic is not None else None,
            "rank_ic": _fmt_num(rank_ic) if rank_ic is not None else None,
            "total_return": _fmt_num(metrics.get("total_return")) if metrics.get("total_return") is not None else None,
            "max_drawdown": _fmt_num(metrics.get("max_drawdown")) if metrics.get("max_drawdown") is not None else None,
            "has_real_data": item["tag"] == "naive" or item["tag"] in real,
        })
        items.append(item)
    any_real = any(i["has_real_data"] for i in items)
    note = ("★ 方法分两类：挖掘方法（RL / GP / LLM，自动产出新因子表达式）与基线方法"
            "（Alpha158+LightGBM / Naive 买入持有，用于对照，不挖新因子）。"
            "全部方法支持单标的与横截面双口径。下方指标取自真实训练产物，"
            "未运行过的方法显示「—」；请先到「因子挖掘」运行任务生成真实数据。"
            if any_real else
            "★ 尚无真实训练产物。指标来自实际运行结果，当前均为「—」；"
            "请先在「因子挖掘」页运行任务，产物落盘后此处自动显示各方法的真实样本外指标。")
    return {"note": note, "items": items}


# ===========================================================================
# 7.5 扩展研究能力：稳健性检验 / 多市场 / 撮合 / 公司行为 / 知识库 / 队列
# ===========================================================================
_KNOWLEDGE_LOCK = threading.Lock()
_KNOWLEDGE_CACHE: Dict[str, Any] = {}


def _knowledge_base():
    """返回按路径缓存的单例；共享实例才能让内部 RLock 跨请求生效。"""
    from single_asset.knowledge_base import FactorKnowledgeBase
    key = str(KNOWLEDGE_PATH)
    with _KNOWLEDGE_LOCK:
        kb = _KNOWLEDGE_CACHE.get(key)
        if kb is None:
            kb = FactorKnowledgeBase(KNOWLEDGE_PATH)
            _KNOWLEDGE_CACHE[key] = kb
        return kb


def _save_governed_frame(df, output: str, default_stem: str) -> str:
    return save_frame(df, output, default_stem, data_dir=DATA_DIR)


@app.post("/api/robustness/analyze")
@_gated
def robustness_analyze(req: RobustnessRequest):
    """PBO + Deflated Sharpe Ratio 稳健性检验。"""
    try:
        from single_asset.robustness import analyze_strategy_returns
        result = analyze_strategy_returns(
            req.returns,
            n_trials=req.n_trials,
            annualization=req.annualization,
            n_splits=req.n_splits,
            max_combinations=req.max_combinations,
        )
        return {"ok": True, "result": result}
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    except Exception as ex:
        raise HTTPException(400, f"{type(ex).__name__}: {ex}")


@app.get("/api/markets")
def markets_list():
    from single_asset.markets import list_markets, dump_market_overrides
    return {"items": list_markets(), "overrides": dump_market_overrides()}


@app.post("/api/markets/update")
def markets_update(req: MarketUpdateRequest):
    """维护市场规则（费率/交易单位/涨跌停/节假日等），落盘持久化。"""
    from single_asset.markets import (
        MarketError, dump_market_overrides, list_markets,
        load_market_overrides, update_market_rules,
    )
    try:
        with _MARKET_RULES_LOCK:
            before = dump_market_overrides()
            item = update_market_rules(req.code, req.changes)
            try:
                _persist_market_rules()
            except OSError as ex:
                load_market_overrides(before)
                raise HTTPException(500, f"市场规则持久化失败，已回滚内存修改: {ex}")
            return {"ok": True, "item": item, "items": list_markets()}
    except MarketError as ex:
        raise HTTPException(400, str(ex))


@app.post("/api/markets/reset")
def markets_reset(req: MarketResetRequest):
    """重置市场规则覆盖（code 为空则重置全部）。"""
    from single_asset.markets import (
        MarketError, dump_market_overrides, list_markets,
        load_market_overrides, reset_market_rules,
    )
    try:
        with _MARKET_RULES_LOCK:
            before = dump_market_overrides()
            reset_market_rules(req.code or None)
            try:
                _persist_market_rules()
            except OSError as ex:
                load_market_overrides(before)
                raise HTTPException(500, f"市场规则持久化失败，已回滚内存修改: {ex}")
            return {"ok": True, "items": list_markets()}
    except MarketError as ex:
        raise HTTPException(400, str(ex))


@app.post("/api/markets/validate")
@_gated
def markets_validate(req: MarketValidateRequest):
    from single_asset.markets import MarketError, validate_market_frame
    try:
        path = _resolve_data_path(req.data)
        df = _read_frame_cached(path)
        return {"ok": True, "report": validate_market_frame(df, req.market)}
    except MarketError as ex:
        raise HTTPException(400, str(ex))
    except HTTPException:
        raise
    except Exception as ex:
        raise HTTPException(400, f"{type(ex).__name__}: {ex}")


@app.post("/api/execution/calibrate")
@_gated
def execution_calibrate(req: ImpactCalibrateRequest):
    import pandas as pd
    from single_asset.execution import calibrate_market_impact
    try:
        result = calibrate_market_impact(
            pd.DataFrame(req.trades),
            participation_col=req.participation_col,
            slippage_col=req.slippage_col,
        )
        return {"ok": True, "result": result}
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    except HTTPException:
        raise
    except Exception as ex:  # noqa: BLE001 - 畸形成交明细不应回到 500
        raise HTTPException(400, f"标定失败: {type(ex).__name__}: {ex}")


@app.post("/api/execution/simulate")
@_gated
def execution_simulate(req: ExecutionSimulateRequest):
    import pandas as pd
    from single_asset.execution import simulate_execution
    # 服务端按 catalog 声明校验撮合配置，防止绕过前端注入非法参与率/冲击系数
    try:
        config = _coerce_params_against_catalog(req.config, CATALOG["execution_params"], label="撮合参数")
    except _ParamValidationError as ex:
        raise HTTPException(400, str(ex))
    try:
        if req.bars:
            bars = pd.DataFrame(req.bars)
        else:
            path = _resolve_data_path(req.data)
            bars = _read_frame_cached(path)
            if "instrument" in bars.columns and "symbol" not in bars.columns:
                bars = bars.rename(columns={"instrument": "symbol"})
            if "symbol" not in bars.columns:
                bars["symbol"] = "ASSET"
        bars["date"] = pd.to_datetime(bars["date"], errors="coerce").dt.strftime("%Y-%m-%d")
        orders = list(req.orders)
        if not orders:
            first = bars.iloc[0]
            orders = [{
                "date": str(first["date"])[:10],
                "symbol": str(first.get("symbol", "ASSET")),
                "side": "buy",
                "quantity": 100,
            }]
        result = simulate_execution(orders, bars, config=config, impact_params=req.impact_params)
        return {"ok": True, "result": result}
    except HTTPException:
        raise
    except Exception as ex:
        raise HTTPException(400, f"{type(ex).__name__}: {ex}")


@app.post("/api/data/corporate_actions/apply")
@_gated
def data_corporate_actions_apply(req: CorporateActionApplyRequest):
    """将公司行为事件（拆股/分红/配股）复权应用到已上传数据并另存。"""
    import pandas as pd
    from single_asset.corporate_actions import (
        CorporateActionError, apply_corporate_actions, corporate_action_summary,
    )
    if not req.actions:
        raise HTTPException(400, "actions 不能为空")
    try:
        path = _resolve_data_path(req.filename)
        df = _read_frame_cached(path)
        events = pd.DataFrame(req.actions)
        summary = corporate_action_summary(df, events)
        adjusted = apply_corporate_actions(df, events, method=req.method)
        _ensure_storage_quota(len(adjusted) * max(1, len(adjusted.columns)) * 16)
        out_name = _save_governed_frame(adjusted, req.output, f"{path.stem}_{req.method}")
        return {"ok": True, "name": out_name, "rows": int(len(adjusted)),
                "columns": list(adjusted.columns), "summary": summary}
    except CorporateActionError as ex:
        raise HTTPException(400, str(ex))
    except HTTPException:
        raise
    except Exception as ex:
        raise HTTPException(400, f"{type(ex).__name__}: {ex}")


@app.post("/api/data/universe/apply")
@_gated
def data_universe_apply(req: UniverseApplyRequest):
    """按历史 point-in-time 股票池过滤面板，并可选应用公司行为复权。"""
    import pandas as pd
    from single_asset.universe import UniverseError, build_point_in_time_panel
    if not req.universe:
        raise HTTPException(400, "universe 不能为空")
    try:
        path = _resolve_data_path(req.filename)
        df = _read_frame_cached(path)
        universe = pd.DataFrame(req.universe)
        actions = pd.DataFrame(req.actions) if req.actions else None
        governed, report = build_point_in_time_panel(
            df, universe, actions, adjustment=req.adjustment
        )
        _ensure_storage_quota(len(governed) * max(1, len(governed.columns)) * 16)
        out_name = _save_governed_frame(governed, req.output, f"{path.stem}_pit")
        return {"ok": True, "name": out_name, "rows": int(len(governed)),
                "columns": list(governed.columns), "report": report}
    except (UniverseError, ValueError) as ex:
        raise HTTPException(400, str(ex))
    except HTTPException:
        raise
    except Exception as ex:
        raise HTTPException(400, f"{type(ex).__name__}: {ex}")


# ---- 实验注册表（只读：浏览训练产出的 experiment.json）----
def _experiment_root() -> Path:
    return OUT_DIR.resolve()


_EXPERIMENT_CACHE_LOCK = threading.Lock()
_EXPERIMENT_CACHE: Dict[str, Any] = {"stamp": None, "root": None, "items": []}


def _scan_experiment_manifests(root: Path) -> List[Dict[str, Any]]:
    """扫描 out/ 下实验清单；按 (文件集合, mtime, size) 指纹做进程内缓存。"""
    if not root.exists():
        return []
    paths = list(root.rglob("experiment.json"))
    stamp_parts = []
    for path in paths:
        try:
            st = path.stat()
            stamp_parts.append((str(path), st.st_mtime_ns, st.st_size))
        except OSError:
            continue
    stamp = tuple(sorted(stamp_parts))
    with _EXPERIMENT_CACHE_LOCK:
        if _EXPERIMENT_CACHE["root"] == str(root) and _EXPERIMENT_CACHE["stamp"] == stamp:
            return _EXPERIMENT_CACHE["items"]
    items: List[Dict[str, Any]] = []
    for path in paths:
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(manifest, dict):
            continue
        rel = path.relative_to(root).as_posix()
        run_dir = path.parent.relative_to(root).as_posix()
        item = {
            "path": rel,
            "run_dir": run_dir,
            "schema_version": manifest.get("schema_version"),
            "status": manifest.get("status"),
            "started_at": manifest.get("started_at"),
            "finished_at": manifest.get("finished_at"),
            "parameters": manifest.get("parameters") or {},
            "environment": manifest.get("environment") or {},
            "dataset": manifest.get("dataset") or {},
            "fingerprints": manifest.get("fingerprints") or {},
            "result": manifest.get("result"),
            "error": manifest.get("error"),
        }
        items.append(_sanitize_manifest(item))
    with _EXPERIMENT_CACHE_LOCK:
        _EXPERIMENT_CACHE["root"] = str(root)
        _EXPERIMENT_CACHE["stamp"] = stamp
        _EXPERIMENT_CACHE["items"] = items
    return items


def _experiment_items(limit: int = 50, status: str = "", query: str = "") -> Dict[str, Any]:
    root = _experiment_root()
    items = _scan_experiment_manifests(root)
    if status or query:
        filtered: List[Dict[str, Any]] = []
        for item in items:
            if status and item.get("status") != status:
                continue
            if query:
                haystack = " ".join([
                    str(item.get("path") or ""),
                    json.dumps(item.get("parameters") or {}, ensure_ascii=False),
                    str(item.get("status") or ""),
                ]).lower()
                if query.lower() not in haystack:
                    continue
            filtered.append(item)
        items = filtered
    counts: Dict[str, int] = {}
    for it in items:
        key = str(it.get("status"))
        counts[key] = counts.get(key, 0) + 1
    ordered = sorted(items, key=lambda x: str(x.get("started_at") or ""), reverse=True)
    return {
        "ok": True,
        "total": len(ordered),
        "counts": counts,
        "items": ordered[: max(1, int(limit))],
    }


@app.get("/api/experiments")
def experiments_list(
    limit: int = Query(default=50, ge=1, le=500),
    status: str = "",
    query: str = "",
):
    try:
        return _experiment_items(limit=limit, status=status, query=query)
    except Exception as ex:
        raise HTTPException(400, f"{type(ex).__name__}: {ex}")


@app.get("/api/experiments/detail")
def experiment_detail(path: str):
    root = _experiment_root()
    target = (root / Path(path).name if "/" not in path and "\\" not in path else (root / path)).resolve()
    if target.is_dir():
        target = target / "experiment.json"
    try:
        target.relative_to(root)
    except ValueError:
        raise HTTPException(400, "实验路径必须位于 out 目录内")
    if not target.is_file():
        raise HTTPException(404, f"实验记录不存在: {path}")
    try:
        manifest = json.loads(target.read_text(encoding="utf-8"))
    except Exception as ex:
        raise HTTPException(400, f"实验记录解析失败: {ex}")
    return {"ok": True, "path": target.relative_to(root).as_posix(),
            "manifest": _sanitize_manifest(manifest)}


@app.get("/api/knowledge/list")
def knowledge_list(
    category: str = "", tag: str = "", query: str = "",
    limit: int = Query(default=200, ge=1, le=1000),
):
    try:
        kb = _knowledge_base()
        items = kb.search(query, limit=limit) if query else kb.list(
            category=category or None, tag=tag or None, limit=limit
        )
        return {"ok": True, "items": items, "stats": kb.stats()}
    except Exception as ex:
        raise HTTPException(400, str(ex))


@app.post("/api/knowledge/search")
def knowledge_search(req: KnowledgeSearchRequest):
    try:
        kb = _knowledge_base()
        items = kb.search(req.query, limit=req.limit)
        if req.category:
            items = [i for i in items if i.get("category") == req.category]
        if req.tag:
            items = [i for i in items if req.tag in (i.get("tags") or [])]
        return {"ok": True, "items": items}
    except Exception as ex:
        raise HTTPException(400, str(ex))


@app.post("/api/knowledge/add")
def knowledge_add(req: KnowledgeAddRequest):
    from single_asset.knowledge_base import KnowledgeBaseError
    try:
        kb = _knowledge_base()
        item = kb.add(
            name=req.name, expression=req.expression, category=req.category,
            tags=req.tags, description=req.description, source=req.source,
            metrics=req.metrics,
        )
        return {"ok": True, "item": item, "stats": kb.stats()}
    except KnowledgeBaseError as ex:
        raise HTTPException(400, str(ex))


@app.post("/api/knowledge/update/{entry_id}")
def knowledge_update(entry_id: str, payload: Dict[str, Any] = Body(...)):
    from single_asset.knowledge_base import KnowledgeBaseError
    try:
        item = _knowledge_base().update(entry_id, **payload)
        return {"ok": True, "item": item}
    except KnowledgeBaseError as ex:
        raise HTTPException(404, str(ex))
    except (TypeError, ValueError) as ex:
        raise HTTPException(400, f"更新参数无效: {ex}")


@app.delete("/api/knowledge/{entry_id}")
def knowledge_delete(entry_id: str):
    if not _knowledge_base().delete(entry_id):
        raise HTTPException(404, f"未找到条目: {entry_id}")
    return {"ok": True}


@app.post("/api/knowledge/import_pool")
def knowledge_import_pool(req: KnowledgeImportPoolRequest):
    from single_asset.knowledge_base import KnowledgeBaseError
    pool = dict(req.pool or {})
    if not pool and req.path:
        try:
            candidate = _resolve_pool_file(req.path)
        except HTTPException:
            raise HTTPException(404, "因子池文件不存在")
        try:
            pool = json.loads(candidate.read_text(encoding="utf-8"))
        except Exception as ex:
            raise HTTPException(400, f"读取因子池失败: {ex}")
    if not pool:
        raise HTTPException(400, "需要提供 pool 或 path")
    try:
        kb = _knowledge_base()
        added = kb.import_pool(pool, source="pool")
        return {"ok": True, "added": added, "count": len(added), "stats": kb.stats()}
    except KnowledgeBaseError as ex:
        raise HTTPException(400, str(ex))


@app.get("/api/knowledge/stats")
def knowledge_stats():
    kb = _knowledge_base()
    return {"ok": True, "stats": kb.stats()}


@app.get("/api/knowledge/export")
def knowledge_export():
    kb = _knowledge_base()
    return {"ok": True, "markdown": kb.export_markdown()}


# ---- 异步任务队列 ----
# 队列任务在计算繁忙时最多等待 30s 再失败，避免与在线请求争抢时瞬间失败
_QUEUE_COMPUTE_WAIT_SECONDS = 30.0


def _queue_backtest_handler(payload: Dict[str, Any], cancel_event):
    if cancel_event.is_set():
        return {"cancelled": True}
    _COMPUTE_WAIT.seconds = _QUEUE_COMPUTE_WAIT_SECONDS
    try:
        result = backtest_run(BacktestRequest(**payload))
    finally:
        _COMPUTE_WAIT.seconds = 0.0
    if isinstance(result, dict) and result.get("ok") is False:
        raise RuntimeError(result.get("error") or "回测任务失败")
    return result


def _queue_robustness_handler(payload: Dict[str, Any], cancel_event=None):
    from pydantic import ValidationError
    from single_asset.robustness import analyze_strategy_returns
    try:
        req = RobustnessRequest(**payload)
    except ValidationError as ex:
        first = ex.errors()[0] if ex.errors() else {}
        loc = ".".join(str(x) for x in first.get("loc") or ())
        raise ValueError(f"参数校验失败({loc or 'payload'}): {first.get('msg', 'invalid')}")
    cancel_check = cancel_event.is_set if cancel_event is not None else None
    _COMPUTE_WAIT.seconds = _QUEUE_COMPUTE_WAIT_SECONDS
    try:
        with _compute_slot():
            return {"ok": True, "result": analyze_strategy_returns(
                req.returns,
                n_trials=req.n_trials,
                annualization=req.annualization,
                n_splits=req.n_splits,
                max_combinations=req.max_combinations,
                cancel_check=cancel_check,
            )}
    finally:
        _COMPUTE_WAIT.seconds = 0.0


def _queue_export_handler(payload: Dict[str, Any]):
    return {"ok": True, "markdown": _knowledge_base().export_markdown()}


def _queue_max_history() -> int:
    raw = os.getenv("ALPHAGEN_QUEUE_MAX_HISTORY")
    if raw is None or str(raw).strip() == "":
        try:
            raw = config_store.load_config().get("QUEUE_MAX_HISTORY", 200)
        except Exception:  # noqa: BLE001
            raw = 200
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return 200


def _get_queue() -> PersistentTaskQueue:
    global _QUEUE
    with _QUEUE_LOCK:
        if _QUEUE is None:
            _QUEUE = PersistentTaskQueue(
                QUEUE_DIR, max_workers=2, max_size=100,
                max_history=_queue_max_history(),
                handlers={
                    "backtest": _queue_backtest_handler,
                    "robustness": _queue_robustness_handler,
                    "knowledge_export": _queue_export_handler,
                },
            )
        return _QUEUE


@app.get("/api/queue/status")
def queue_status(limit: int = Query(default=50, ge=1, le=500)):
    q = _get_queue()
    return {"ok": True, "stats": q.stats(), "jobs": q.list_jobs(limit=limit)}


@app.post("/api/queue/submit")
def queue_submit(req: QueueSubmitRequest):
    q = _get_queue()
    try:
        job = q.submit(req.job_type, req.payload, priority=req.priority)
        return {"ok": True, "job": job}
    except (ValueError, QueueFullError) as ex:
        raise HTTPException(400, str(ex))


@app.get("/api/queue/job/{job_id}")
def queue_job(job_id: str):
    job = _get_queue().get(job_id)
    if not job:
        raise HTTPException(404, f"任务不存在: {job_id}")
    return {"ok": True, "job": job}


@app.post("/api/queue/cancel/{job_id}")
def queue_cancel(job_id: str):
    job = _get_queue().cancel(job_id)
    if not job:
        raise HTTPException(404, f"任务不存在: {job_id}")
    return {"ok": True, "job": job}


# ===========================================================================
# 8. 静态托管前端（构建后）
# ===========================================================================
@app.get("/guide", include_in_schema=False)
def serve_guide():
    """新手完全指南（说明书）——自包含单文件 HTML，帮助弹窗链接指向此处。"""
    from fastapi.responses import HTMLResponse
    if not GUIDE_PATH.exists():
        raise HTTPException(404, "说明书文件不存在，请检查 docs/AlphaGen新手完全指南.html")
    return HTMLResponse(GUIDE_PATH.read_text(encoding="utf-8"))


if FRONTEND_DIST.exists():
    from fastapi.staticfiles import StaticFiles
    from fastapi.responses import FileResponse

    # 静态资源（JS/CSS/图片）走 /assets 挂载
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")

    # SPA fallback：所有非 /api 路径都返回 index.html，前端路由自行处理，
    # 这样 /mining、/settings 等子路由可直接访问或刷新而不 404。
    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(404, "Not Found")
        index = FRONTEND_DIST / "index.html"
        if index.exists():
            return FileResponse(str(index))
        raise HTTPException(404, "前端未构建，请先执行 pnpm run build")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
