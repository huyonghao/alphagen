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
import uuid
import hmac
import subprocess
import threading
import traceback
import signal
from pathlib import Path
from datetime import datetime
from typing import Any, Dict, List

from fastapi import FastAPI, UploadFile, File, HTTPException, Body, Request, Query
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator

# 让后端能 import alphagen 包
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from web.api.catalog import CATALOG  # noqa: E402
from web.api import config_store  # noqa: E402
from web.api import fuyao as fuyao_client  # noqa: E402
from web.api.runlog import StageTracer, make_trace  # noqa: E402
from web.api.task_queue import PersistentTaskQueue, QueueFullError  # noqa: E402
from alphagen.utils.mining_log import parse_log_line  # noqa: E402

# 启动时把已保存的全局配置注入环境变量，使主进程内 import 的 alphagen.config 也读到最新值
config_store.apply_to_env()

app = FastAPI(title="AlphaGen Studio API", version="1.0.0")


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

DATA_DIR = REPO_ROOT / "data_uploads"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 单文件上传上限 50MB，防 OOM
DATA_DIR.mkdir(exist_ok=True)
OUT_DIR = REPO_ROOT / "out"
DEMO_DIR = Path(__file__).resolve().parent / "demo"
DEMO_DIR.mkdir(exist_ok=True)
TASKS_DIR = DEMO_DIR / "tasks"
TASKS_DIR.mkdir(exist_ok=True)
KNOWLEDGE_PATH = OUT_DIR / "knowledge_base.json"
QUEUE_DIR = OUT_DIR / "queue"
MARKET_RULES_PATH = OUT_DIR / "market_rules.json"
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


def _persist_market_rules() -> None:
    from single_asset.markets import dump_market_overrides
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = MARKET_RULES_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(dump_market_overrides(), ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(MARKET_RULES_PATH)


# ===========================================================================
# 请求体模型
# ===========================================================================
class ParseRequest(BaseModel):
    expression: str


class EvaluateRequest(BaseModel):
    expression: str
    data: str = ""            # 数据文件名(相对 DATA_DIR)或绝对路径；空则用示例数据
    target_horizon: int = Field(default=5, ge=1, le=60)
    train_end: str = ""       # 评价截止日；留空=用数据全区间
    ic_period: int = Field(default=20, ge=1, le=120)       # 滚动 IC / ICIR 周期
    max_backtrack_days: int = Field(default=60, ge=20, le=120)


class GenerateDataRequest(BaseModel):
    filename: str = "demo_ohlcv.csv"
    n_days: int = Field(default=1200, ge=30, le=100000)
    fmt: str = "csv"          # csv / parquet

    @field_validator("filename")
    @classmethod
    def _safe_filename(cls, v: str) -> str:
        # 拒绝路径遍历：只保留纯文件名，防止写到 DATA_DIR 之外
        name = Path(v or "").name
        if not name or name in (".", ".."):
            return "generated.csv"
        return name

    seed: int = 42
    start: str = "2018-01-01"
    drift: float = 0.0003     # GBM 日漂移
    volatility: float = 0.015  # GBM 日波动
    start_price: float = 10.0
    open_noise: float = 0.004
    hl_noise: float = 0.006
    volume_mu: float = 14.0
    volume_sigma: float = 0.5


class FuyaoSearchRequest(BaseModel):
    """同花顺 fuyao 标的检索请求。q 与 api_key 均由前端本次传入，key 不进 URL。"""
    q: str = Field(default="", min_length=0)
    limit: int = Field(default=10, ge=1, le=50)
    api_key: str = Field(..., min_length=1)  # 敏感：前端必传


class FuyaoFetchRequest(BaseModel):
    """同花顺 fuyao 历史 K 线拉取请求。所有参数由前端传入，api_key 必填且仅本次使用。"""
    thscode: str = Field(default="600519.SH", min_length=1)
    start: str = Field(default="2018-01-01", min_length=1)
    end: str = ""
    adjust: str = "forward"   # none / forward / backward
    interval: str = "1d"      # 1d / 1w / 1mo
    filename: str = "fuyao_data.csv"
    fmt: str = "csv"          # csv / parquet
    api_key: str = Field(..., min_length=1)  # 敏感：前端必传，绝不读环境变量/落盘/回显

    @field_validator("filename")
    @classmethod
    def _safe_filename(cls, v: str) -> str:
        name = Path(v or "").name
        if not name or name in (".", ".."):
            return "fuyao_data.csv"
        return name

    @field_validator("end")
    @classmethod
    def _default_end(cls, v: str) -> str:
        return (v or "").strip() or datetime.now().strftime("%Y-%m-%d")


class TrainRequest(BaseModel):
    method: str
    params: Dict[str, Any]
    dry_run: bool = False     # True 只返回命令，不真正执行


class BacktestRequest(BaseModel):
    params: Dict[str, Any]
    expression: str = ""
    data: str = ""


class RobustnessRequest(BaseModel):
    returns: Any = Field(..., description="一维收益序列或二维 [T, N] 策略收益矩阵")
    n_trials: int | None = Field(default=None, ge=1, le=100000)
    n_splits: int = Field(default=8, ge=4, le=16)
    annualization: int = Field(default=252, ge=52, le=365)
    max_combinations: int = Field(default=2000, ge=1, le=100000)


class MarketValidateRequest(BaseModel):
    market: str = "CN"
    data: str = ""


class MarketUpdateRequest(BaseModel):
    code: str
    changes: Dict[str, Any] = Field(default_factory=dict)


class MarketResetRequest(BaseModel):
    code: str = ""


class ExecutionSimulateRequest(BaseModel):
    orders: List[Dict[str, Any]] = Field(default_factory=list)
    bars: List[Dict[str, Any]] = Field(default_factory=list)
    data: str = ""
    config: Dict[str, Any] = Field(default_factory=dict)
    impact_params: Dict[str, Any] = Field(default_factory=dict)


class ImpactCalibrateRequest(BaseModel):
    trades: List[Dict[str, Any]]
    participation_col: str = "participation"
    slippage_col: str = "slippage_bps"


class CorporateActionApplyRequest(BaseModel):
    filename: str
    actions: List[Dict[str, Any]] = Field(default_factory=list)
    method: str = "forward"
    output: str = ""

    @field_validator("output")
    @classmethod
    def _safe_output(cls, v: str) -> str:
        name = Path(str(v or "").strip()).name
        return "" if not name or name in (".", "..") else name


class UniverseApplyRequest(BaseModel):
    filename: str
    universe: List[Dict[str, Any]] = Field(default_factory=list)
    actions: List[Dict[str, Any]] = Field(default_factory=list)
    adjustment: str = "forward"
    output: str = ""

    @field_validator("output")
    @classmethod
    def _safe_output(cls, v: str) -> str:
        name = Path(str(v or "").strip()).name
        return "" if not name or name in (".", "..") else name


class KnowledgeAddRequest(BaseModel):
    name: str
    expression: str
    category: str = "other"
    tags: Any = None
    description: str = ""
    source: str = "manual"
    metrics: Dict[str, Any] = Field(default_factory=dict)


class KnowledgeSearchRequest(BaseModel):
    query: str = ""
    limit: int = Field(default=50, ge=1, le=500)
    category: str | None = None
    tag: str | None = None


class KnowledgeImportPoolRequest(BaseModel):
    pool: Dict[str, Any] = Field(default_factory=dict)
    path: str = ""


class QueueSubmitRequest(BaseModel):
    job_type: str
    payload: Dict[str, Any] = Field(default_factory=dict)
    priority: int = Field(default=0, ge=-100, le=100)


# ===========================================================================
# 工具函数
# ===========================================================================
def _resolve_data_path(name: str) -> Path:
    if not name:
        # 优先示例数据
        demo = DEMO_DIR / "demo_ohlcv.csv"
        if demo.exists():
            return demo
        demo = _ensure_demo_data()
        return demo
    requested = Path(name).expanduser()
    roots = (DATA_DIR.resolve(), DEMO_DIR.resolve())

    # 兼容绝对路径，但只允许读取 data_uploads / demo 目录内的文件。
    candidates = [requested] if requested.is_absolute() else [
        DATA_DIR / requested,
        DEMO_DIR / requested,
    ]
    for candidate in candidates:
        try:
            resolved = candidate.resolve(strict=True)
        except (FileNotFoundError, OSError):
            continue
        if not resolved.is_file():
            continue
        if any(resolved == base or base in resolved.parents for base in roots):
            return resolved

    raise HTTPException(403 if requested.is_absolute() else 404,
                        "数据文件不存在或路径不在允许的数据目录内")


def _ensure_demo_data() -> Path:
    """生成一份确定性的示例 OHLCV 数据（几何布朗运动 + 成交量为示例数据）。"""
    import numpy as np
    import pandas as pd
    target = DEMO_DIR / "demo_ohlcv.csv"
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
        return round(float(x), nd)
    except Exception:
        return None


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
        "repo_root": str(REPO_ROOT),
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
    try:
        parser = _make_parser()
        e = parser.parse(expr)
        return {"ok": True, "expression": str(e), "error": None}
    except Exception as ex:
        return {"ok": False, "expression": expr, "error": f"{type(ex).__name__}: {ex}"}


@app.post("/api/expression/evaluate")
def evaluate_expression(req: EvaluateRequest):
    """解析表达式 → 计算时序 IC / RankIC / ICIR / IC 序列。"""
    try:
        import torch
        from single_asset.data import load_data
        from single_asset.calculator import TimeSeriesAlphaCalculator
        from alphagen.data.expression import Feature, Ref
        from alphagen.data.feature_type import FeatureType

        path = _resolve_data_path(req.data)
        data_all = load_data(str(path), max_backtrack_days=req.max_backtrack_days,
                             max_future_days=max(30, req.target_horizon + 5),
                             device=torch.device("cpu"))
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
        ic = calc.calc_single_IC_ret(e)
        ric = calc.calc_single_rIC_ret(e)
        icir = calc.calc_icir(e, period=req.ic_period)
        ic_series = calc.calc_ic_series(e, period=req.ic_period)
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
            "ic_series": [_fmt_num(float(x), 5) for x in s],
            "factor_min": _fmt_num(float(vals.min()), 5),
            "factor_max": _fmt_num(float(vals.max()), 5),
            "factor_mean": _fmt_num(float(vals.mean()), 5),
        }
    except Exception as ex:
        return {"ok": False, "error": f"{type(ex).__name__}: {ex}", "trace": traceback.format_exc()[-800:]}


# ===========================================================================
# 3. 数据管理
# ===========================================================================
@app.get("/api/data/list")
def data_list():
    items = []
    for d, label in [(DATA_DIR, "uploaded"), (DEMO_DIR, "demo")]:
        for p in sorted(d.glob("*")):
            if p.suffix.lower() in {".csv", ".parquet", ".pq", ".feather", ".ft", ".gz", ".txt"}:
                items.append({
                    "name": p.name,
                    "source": label,
                    "size_kb": round(p.stat().st_size / 1024, 1),
                    "path": str(p),
                    "modified": datetime.fromtimestamp(p.stat().st_mtime).isoformat(),
                })
    return {"items": items}


def _validate_uploaded(df) -> Dict[str, Any]:
    """对上传数据做导入校验，返回结构化报告（两种口径双评）。"""
    from single_asset.validate import validate_frame
    return validate_frame(df)


@app.post("/api/data/upload")
async def data_upload(file: UploadFile = File(...)):
    safe = Path(file.filename or "upload.csv").name
    dest = DATA_DIR / safe
    # 流式分块读取并限制总大小，防止恶意大文件一次性读入内存导致 OOM
    tmp = DATA_DIR / ("__uploading__" + safe)
    total = 0
    try:
        with open(tmp, "wb") as f:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    f.close()
                    tmp.unlink(missing_ok=True)
                    raise HTTPException(
                        413,
                        f"文件超过 {MAX_UPLOAD_BYTES // (1024 * 1024)}MB 上限，已拒绝",
                    )
                f.write(chunk)
    except HTTPException:
        raise

    try:
        from single_asset.data import read_frame
        df = read_frame(tmp)
    except Exception as ex:
        tmp.unlink(missing_ok=True)
        raise HTTPException(400, f"文件无法解析为数据表: {ex}")

    report = _validate_uploaded(df)
    if not report.get("ok"):
        # 两种口径都不可用：拒绝导入，附诊断报告
        tmp.unlink(missing_ok=True)
        raise HTTPException(
            400,
            {
                "detail": "数据校验未通过，已拒绝导入（该数据在挖掘时必然失败）",
                "report": report,
            },
        )
    # 校验通过：落盘并返回报告（含警告）
    tmp.replace(dest)
    return {
        "ok": True,
        "name": safe,
        "rows": len(df),
        "columns": [str(c) for c in df.columns],
        "report": report,
    }


@app.get("/api/data/validate")
def data_validate(name: str = "", mode: str = "auto"):
    """对已上传 / 示例数据做导入校验。

    mode=auto(默认) 双口径评估；mode=single|cross 只返回指定口径的诊断。
    """
    path = _resolve_data_path(name)
    try:
        from single_asset.data import read_frame
        from single_asset.validate import (
            validate_frame, validate_single, validate_cross,
        )
        df = read_frame(path)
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
def data_generate(req: GenerateDataRequest):
    import numpy as np
    import pandas as pd
    np.random.seed(req.seed)
    n = req.n_days
    dates = pd.bdate_range(req.start, periods=n)
    ret = np.random.normal(req.drift, req.volatility, n)
    close = req.start_price * np.exp(np.cumsum(ret))
    open_ = close * (1 + np.random.normal(0, req.open_noise, n))
    high = np.maximum(open_, close) * (1 + np.abs(np.random.normal(0, req.hl_noise, n)))
    low = np.minimum(open_, close) * (1 - np.abs(np.random.normal(0, req.hl_noise, n)))
    volume = np.random.lognormal(req.volume_mu, req.volume_sigma, n)
    df = pd.DataFrame({
        "date": dates.strftime("%Y-%m-%d"),
        "open": open_, "high": high, "low": low,
        "close": close, "volume": volume, "vwap": (high + low + close) / 3,
    })
    name = Path(req.filename).name  # 纵深防御：即使 validator 被绕过也只取纯文件名
    if req.fmt == "parquet":
        if not name.endswith(".parquet"):
            name = name.rsplit(".", 1)[0] + ".parquet"
        dest = DATA_DIR / name
        df.to_parquet(dest, index=False)
    else:
        if not name.endswith(".csv"):
            name = name.rsplit(".", 1)[0] + ".csv"
        dest = DATA_DIR / name
        df.to_csv(dest, index=False)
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
        items = fuyao_client.search_tickers(req.q, key, limit=req.limit)
        return {"ok": True, "items": items}
    except fuyao_client.FuyaoError as ex:
        raise HTTPException(400, str(ex))
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(400, f"标的检索失败: {type(ex).__name__}: {ex}")


@app.post("/api/data/fuyao/fetch")
def data_fuyao_fetch(req: FuyaoFetchRequest):
    """拉取同花顺 fuyao 历史 K 线 -> 标准 OHLCV -> 校验 -> 落 DATA_DIR。"""
    import pandas as pd
    key = fuyao_client.normalize_api_key(req.api_key)
    if key is None:
        raise HTTPException(400, "未配置 API Key：请在页面填入后重试（本次使用，不会保存）")
    try:
        rows = fuyao_client.fetch_ohlcv(
            req.thscode, req.start, req.end, key,
            adjust=req.adjust, interval=req.interval,
        )
    except fuyao_client.FuyaoError as ex:
        raise HTTPException(400, str(ex))
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(400, f"K 线拉取失败: {type(ex).__name__}: {ex}")

    df = pd.DataFrame(rows)
    # 日期列统一字符串，避免 parquet 读取后类型漂移
    df["date"] = df["date"].astype(str)
    report = _validate_uploaded(df)
    name = req.filename
    if req.fmt == "parquet":
        if not name.endswith(".parquet"):
            name = name.rsplit(".", 1)[0] + ".parquet"
        dest = DATA_DIR / name
        df.to_parquet(dest, index=False)
    else:
        if not name.endswith(".csv"):
            name = name.rsplit(".", 1)[0] + ".csv"
        dest = DATA_DIR / name
        df.to_csv(dest, index=False)
    return {
        "ok": True, "name": name,
        "thscode": req.thscode, "adjust": req.adjust, "interval": req.interval,
        "start": req.start, "end": req.end,
        "rows": len(df), "columns": list(df.columns), "report": report,
    }


@app.get("/api/data/preview")
def data_preview(name: str = "", rows: int = 30):
    path = _resolve_data_path(name)
    try:
        from single_asset.data import read_frame
        df = read_frame(path)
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
# 4. 训练任务（异步子进程 + 进度日志）
# ===========================================================================
TASKS: Dict[str, Dict[str, Any]] = {}
TASKS_LOCK = threading.RLock()


def _task_setting(env_name: str, cfg_key: str, fallback: int) -> int:
    """任务资源配置：前端运行时配置为真相源，部署级环境变量可覆盖。

    环境变量显式设置时优先（便于容器部署），否则读取前端保存的 runtime_config.json；
    非法值回退到 fallback，保证不会因配置损坏让服务不可用。
    """
    raw = os.getenv(env_name)
    if raw is None or str(raw).strip() == "":
        try:
            raw = config_store.load_config().get(cfg_key, fallback)
        except Exception:  # noqa: BLE001
            raw = fallback
    try:
        return int(raw)
    except (TypeError, ValueError):
        return fallback


def _task_log_limit_bytes() -> int:
    """单个训练日志的最大磁盘占用；默认 10 MiB，最小允许 1 KiB。"""
    return max(1024, _task_setting("ALPHAGEN_TASK_LOG_MAX_BYTES", "TASK_LOG_MAX_BYTES", 10 * 1024 * 1024))


def _task_retention_limits() -> tuple[int, int]:
    """历史任务保留策略：默认保留最近 30 天且最多 500 条终态任务。"""
    days = max(0, _task_setting("ALPHAGEN_TASK_RETENTION_DAYS", "TASK_RETENTION_DAYS", 30))
    maximum = max(1, _task_setting("ALPHAGEN_TASK_MAX_HISTORY", "TASK_MAX_HISTORY", 500))
    return days, maximum


def _task_timestamp(task: Dict[str, Any]) -> datetime:
    """解析任务时间；异常或缺失时回退到当前时间，避免误删未知记录。"""
    raw = task.get("finished_at") or task.get("created_at")
    if not raw:
        return datetime.now()
    try:
        value = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if value.tzinfo is not None:
            value = value.astimezone().replace(tzinfo=None)
        return value
    except (TypeError, ValueError):
        return datetime.now()


def _prune_task_history() -> Dict[str, int]:
    """清理过期/超量的终态任务；queued/running 任务永不参与清理。"""
    retention_days, max_history = _task_retention_limits()
    terminal = {"done", "failed", "stopped", "timeout", "interrupted"}
    candidates: Dict[str, Dict[str, Any]] = {}

    # 以磁盘快照为准，兼容重启后尚未被 API 访问的历史任务。
    for path in TASKS_DIR.glob("*.json"):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
            task_id = str(item.get("id") or path.stem)
            item["id"] = task_id
            if item.get("status") in terminal:
                candidates[task_id] = item
        except (OSError, ValueError, TypeError):
            continue

    for task_id, item in TASKS.items():
        if item.get("status") in terminal:
            candidates[task_id] = item

    now = datetime.now()
    expired = set()
    if retention_days > 0:
        cutoff = now.timestamp() - retention_days * 86400
        for task_id, item in candidates.items():
            if _task_timestamp(item).timestamp() < cutoff:
                expired.add(task_id)

    remaining = [
        (task_id, item) for task_id, item in candidates.items()
        if task_id not in expired
    ]
    remaining.sort(key=lambda pair: _task_timestamp(pair[1]), reverse=True)
    excess = {task_id for task_id, _ in remaining[max_history:]}
    remove_ids = expired | excess

    removed_files = 0
    for task_id in remove_ids:
        # Task IDs originate from server-generated IDs; still constrain deletion to flat names.
        if not task_id or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for ch in task_id):
            continue
        for suffix in (".json", ".log"):
            target = TASKS_DIR / f"{task_id}{suffix}"
            try:
                target.unlink(missing_ok=True)
                removed_files += 1
            except OSError:
                pass
        TASKS.pop(task_id, None)

    return {"removed_tasks": len(remove_ids), "removed_files": removed_files,
            "remaining_history": len(candidates) - len(remove_ids)}


def _persist_task(task: Dict[str, Any]) -> None:
    """原子写入任务快照，避免服务重启时读到半截 JSON。"""
    task_id = str(task.get("id", ""))
    if not task_id or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for ch in task_id):
        raise ValueError("非法任务 ID")
    target = TASKS_DIR / f"{task_id}.json"
    temporary = TASKS_DIR / f".{task_id}.{uuid.uuid4().hex}.tmp"
    try:
        temporary.write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(target)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _task_limits() -> tuple[int, int]:
    """读取任务资源上限；默认最多 1 个训练任务，单任务最长 6 小时。

    timeout=0 表示禁用运行时限（仅建议本地调试使用）。
    """
    max_concurrent = max(1, _task_setting("ALPHAGEN_MAX_CONCURRENT_TASKS", "TASK_MAX_CONCURRENT", 1))
    timeout_seconds = max(0, _task_setting("ALPHAGEN_TASK_TIMEOUT_SECONDS", "TASK_TIMEOUT_SECONDS", 21600))
    return max_concurrent, timeout_seconds


def _active_task_count() -> int:
    """queued 与 running 都占用并发名额，避免排队线程无限增长。"""
    return sum(1 for task in TASKS.values() if task.get("status") in ("queued", "running"))


def _terminate_process_tree(proc: subprocess.Popen, force: bool = False) -> None:
    """终止训练进程及其子进程；POSIX 使用独立进程组，Windows 使用 taskkill /T。"""
    if os.name == "nt":
        if proc.poll() is not None:
            return
        command = ["taskkill", "/PID", str(proc.pid), "/T"]
        if force:
            command.append("/F")
        try:
            subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           check=False, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill() if force else proc.terminate()
            except OSError:
                pass
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL if force else signal.SIGTERM)
    except ProcessLookupError:
        pass
    except OSError:
        try:
            proc.kill() if force else proc.terminate()
        except OSError:
            pass


def _start_task_thread(task_id: str, cmd: List[str], env_overrides: Dict[str, str]):
    thread = threading.Thread(
        target=_run_task, args=(task_id, cmd, env_overrides), daemon=True,
    )
    thread.start()
    return thread


def _restore_tasks():
    for p in TASKS_DIR.glob("*.json"):
        try:
            d = json.loads(p.read_text())
            # 服务重启后，上次仍在 running/queued 的任务其子进程已随旧进程消亡。
            # 若不处理会变成"僵尸任务"：前端永远轮询 running，且 pid 已失效无法 stop。
            if d.get("status") in ("running", "queued"):
                d["status"] = "interrupted"
                d["error"] = "服务重启导致任务中断，请重新发起训练"
                d["finished_at"] = d.get("finished_at") or datetime.now().isoformat()
                _persist_task(d)
            TASKS[d["id"]] = d
        except Exception:
            pass
    _prune_task_history()


_restore_tasks()


def _auto_split_dates(data_path: str) -> tuple:
    """按数据实际日期做 80/20 时间切分，返回 (train_end, oos_start)。"""
    import pandas as pd
    from single_asset.data import read_frame
    df = read_frame(data_path)
    if "date" in df.columns:
        dates = pd.to_datetime(df["date"]).sort_values()
    else:
        dates = pd.to_datetime(df.index).sort_values()
    n = len(dates)
    split = max(60, int(n * 0.8))
    train_end = dates.iloc[split - 1].strftime("%Y-%m-%d")
    oos_start = dates.iloc[split].strftime("%Y-%m-%d") if split < n else train_end
    return train_end, oos_start


def _resolve_split(data_path: str, train_end: str, oos_start: str) -> tuple:
    """若用户指定的切分日期超出数据范围，自动改用数据内 80/20 切分。"""
    try:
        import pandas as pd
        from single_asset.data import read_frame
        df = read_frame(data_path)
        if "date" in df.columns:
            dates = pd.to_datetime(df["date"])
        else:
            dates = pd.to_datetime(df.index)
        max_date = dates.max()
        oos_dt = pd.to_datetime(oos_start)
        train_dt = pd.to_datetime(train_end)
        # oos 起点必须早于数据末尾，且 train 终点不能晚于 oos 起点
        if oos_dt >= max_date or train_dt >= oos_dt:
            return _auto_split_dates(data_path)
    except Exception:
        pass
    return train_end, oos_start


def _param_env(method_key: str, params: Dict[str, Any]) -> Dict[str, str]:
    """为训练子进程注入环境变量。

    所有方法统一注入全局配置（config.py 读取），保证前端 Settings 的设置真实生效。
    所有方法统一走命令行传参，不再需要各方法专用环境变量。
    LLM 方法的 API key 改为环境变量注入，避免明文出现在命令行。
    """
    env: Dict[str, str] = config_store.config_to_env()
    if method_key == "llm_only":
        if params.get("llm_api_key"):
            env["AG_LLM_API_KEY"] = str(params["llm_api_key"])
        if params.get("llm_api_base"):
            env["AG_LLM_API_BASE"] = str(params["llm_api_base"])
    return env


def _policy_args(params: Dict[str, Any]) -> List[str]:
    """把策略网络(换脑子)+因子池相关参数转成命令行参数，供 RL 方法（单一方法、多种换脑子网络）共用。"""
    return [
        "--policy", str(params.get("policy", "lstm")),
        "--n_layers", str(params.get("n_layers", 2)),
        "--d_model", str(params.get("d_model", 128)),
        "--n_head", str(params.get("n_head", 4)),
        "--d_ffn", str(params.get("d_ffn", 256)),
        "--dropout", str(params.get("dropout", 0.1)),
        "--pool_mode", str(params.get("pool_mode", "masked")),
        "--pool_type", str(params.get("pool_type", "mse")),
        "--l1_alpha", str(params.get("l1_alpha", 0.005)),
    ]


def _ppo_args(params: Dict[str, Any]) -> List[str]:
    """PPO 优化器超参 + RL 性能开关（原来写死在脚本里）。"""
    return [
        "--gamma", str(params.get("gamma", 1.0)),
        "--ent_coef", str(params.get("ent_coef", 0.01)),
        "--batch_size", str(int(params.get("batch_size", 128))),
        # RL 性能：intra-op 线程上限（4 是实测拐点）+ 完整模型保存频率
        "--torch_threads", str(int(params.get("torch_threads", 4))),
        "--save_freq", str(int(params.get("save_freq", 1))),
    ]


def _resolve_single_data(params: Dict[str, Any]) -> str:
    """把前端传入的数据名解析成磁盘路径；空则用示例数据。复用统一解析器，兼容 demo/上传目录。"""
    data = str(params.get("data") or "").strip()
    try:
        return str(_resolve_data_path(data))
    except HTTPException:
        # 允许前端直接填一个尚未落盘的路径（让子进程自己报错）
        return data


# 单标的公共参数 -> 命令行 flag（single_asset.train 与 all_methods 共用同一套命名）
def _single_asset_args(params: Dict[str, Any], resolve_split: bool = True) -> List[str]:
    data = _resolve_single_data(params)
    if resolve_split:
        train_end, oos_start = _resolve_split(
            data,
            str(params.get("train_end", "") or ""),
            str(params.get("oos_start", "") or ""),
        )
    else:
        train_end = str(params.get("train_end", "") or "")
        oos_start = str(params.get("oos_start", "") or "")
    args = [
        "--data", data,
        "--mode", str(params.get("mode", "single") or "single"),
        "--min_stocks", str(params.get("min_stocks", 5)),
        "--target_horizon", str(params.get("target_horizon", 5)),
        "--pool_capacity", str(params.get("pool_capacity", 10)),
        "--steps", str(params.get("steps", 2000)),
        "--device", str(params.get("device", "cpu")),
        "--train_end", train_end,
        "--oos_start", oos_start,
        "--seed", str(params.get("seed", 0)),
        "--pool_type", str(params.get("pool_type", "mse")),
        "--l1_alpha", str(params.get("l1_alpha", 0.005)),
        "--ic_lower_bound", str(params.get("ic_lower_bound", 0.0)),
        "--max_backtrack_days", str(int(params.get("max_backtrack_days", 60))),
        "--save_dir", str(params.get("save_dir", "./out/single_asset")),
    ]
    if params.get("rank_ic"):
        args.append("--rank_ic")
    return args


def _build_command(method_key: str, params: Dict[str, Any]) -> List[str]:
    m = next((x for x in CATALOG["methods"] if x["key"] == method_key), None)
    if not m:
        raise HTTPException(400, f"未知方法: {method_key}")
    py = sys.executable

    if method_key == "single_asset_rl":
        return [py, "-m", "single_asset.train"] + _single_asset_args(params) \
            + _policy_args(params) + _ppo_args(params)

    # Alpha158 + LightGBM 强监督学习基线：手工因子+GBDT，与挖掘方法比样本外 IC
    if method_key == "alpha158_lgbm":
        mode = str(params.get("mode", "single") or "single")
        data = _resolve_single_data(params)
        cmd = [py, "-m", "single_asset.alpha158_lgbm", "--mode", mode,
               "--data", data,
               "--target_horizon", str(params.get("target_horizon", 5)),
               "--train_end", str(params.get("train_end", "") or ""),
               "--oos_start", str(params.get("oos_start", "") or ""),
               "--num_leaves", str(params.get("num_leaves", 31)),
               "--learning_rate", str(params.get("learning_rate", 0.05)),
               "--n_estimators", str(params.get("n_estimators", 200)),
               "--max_depth", str(int(params.get("max_depth", -1))),
               "--min_child_samples", str(params.get("min_child_samples", 20)),
               "--subsample", str(params.get("subsample", 1.0)),
               "--colsample_bytree", str(params.get("colsample_bytree", 1.0)),
               "--reg_lambda", str(params.get("reg_lambda", 0.0)),
               "--reg_alpha", str(params.get("reg_alpha", 0.0)),
               "--random_state", str(params.get("random_state", 0)),
               "--save_dir", str(params.get("save_dir", "./out/single_asset"))]
        if params.get("rank_ic"):
            cmd.append("--rank_ic")
        if mode == "single":
            cmd += [
                "--max_backtrack_days", str(int(params.get("max_backtrack_days", 60))),
                "--ic_period", str(params.get("ic_period", 20)),
            ]
        else:  # cross
            cmd += ["--min_stocks", str(params.get("min_stocks", 5))]
        return cmd

    # Naive 买入持有基线：OOS 起点买入后不动，用收益/夏普/回撤作为"不折腾"下限
    if method_key == "naive":
        return [py, "-m", "single_asset.naive_baseline",
                "--mode", str(params.get("mode", "single") or "single"),
                "--data", _resolve_single_data(params),
                "--target_horizon", str(int(params.get("target_horizon", 5))),
                "--train_end", str(params.get("train_end", "") or ""),
                "--oos_start", str(params.get("oos_start", "") or ""),
                "--save_dir", str(params.get("save_dir", "./out/single_asset"))]

    # GP / LLM 走 single_asset.all_methods（官方 gplearn 的 GP + LLM 迭代），
    # 共享单标的/横截面 IC/因子池。RL 与 Alpha158+LGBM 各有独立入口。
    if method_key in ("gp", "llm_only"):
        method_flag = {"gp": "gp", "llm_only": "llm"}[method_key]
        cmd = [py, "-m", "single_asset.all_methods", "--method", method_flag] \
            + _single_asset_args(params, resolve_split=False)
        if method_key == "gp":
            cmd += [
                "--population_size", str(params.get("population_size", 100)),
                "--tournament_size", str(params.get("tournament_size", 20)),
                "--init_depth_min", str(params.get("init_depth_min", 1)),
                "--init_depth_max", str(params.get("init_depth_max", 3)),
                "--p_crossover", str(params.get("p_crossover", 0.7)),
                "--p_subtree_mutation", str(params.get("p_subtree_mutation", 0.1)),
                "--p_hoist_mutation", str(params.get("p_hoist_mutation", 0.1)),
                "--p_point_mutation", str(params.get("p_point_mutation", 0.1)),
                "--p_point_replace", str(params.get("p_point_replace", 0.05)),
                "--parsimony_coefficient", str(params.get("parsimony_coefficient", 0.001)),
                "--feature_windows", str(params.get("feature_windows", "5,10,20,30,60")),
            ]
        elif method_key == "llm_only":
            cmd += [
                "--n_updates", str(params.get("n_updates", 20)),
                "--n_replace", str(params.get("n_replace", 3)),
                "--llm_api_base", str(params.get("llm_api_base", "")),
                "--llm_model", str(params.get("llm_model", "gpt-3.5-turbo")),
            ]
            # API key 只走环境变量注入，不进命令行（避免明文）；引擎从 AG_LLM_API_KEY 读取
        return cmd
    raise HTTPException(400, f"未实现命令构建: {method_key}")



def _parse_result_json_line(line: str):
    """从子进程 stdout 行中提取 [RESULT_JSON] 载荷；非结果行返回 None。"""
    marker = "[RESULT_JSON]"
    if marker not in line:
        return None
    payload = line.split(marker, 1)[1].strip()
    if not payload:
        return None
    try:
        parsed = json.loads(payload)
    except Exception:
        return None
    return parsed if isinstance(parsed, dict) else None


def _run_task(task_id: str, cmd: List[str], env_overrides: Dict[str, str] = None):
    """在线程中启动子进程，实时读日志，更新任务状态。"""
    log_path = TASKS_DIR / f"{task_id}.log"
    proc = None
    try:
        with TASKS_LOCK:
            task = TASKS.get(task_id)
            if task is None:
                return
            if task.get("cancel_requested") or task.get("status") != "queued":
                task["status"] = "stopped"
                task["finished_at"] = task.get("finished_at") or datetime.now().isoformat()
                _persist_task(task)
                return
            task["status"] = "running"
            task["started_at"] = datetime.now().isoformat()
            _persist_task(task)
        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        # 方法专用敏感配置（如 LLM API key）通过环境变量注入子进程
        for k, v in (env_overrides or {}).items():
            env[k] = str(v)
        env["PYTHONUNBUFFERED"] = "1"
        popen_options = {}
        if os.name == "nt":
            popen_options["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            popen_options["start_new_session"] = True
        proc = subprocess.Popen(
            cmd, cwd=str(REPO_ROOT), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
            **popen_options,
        )
        with TASKS_LOCK:
            task = TASKS[task_id]
            task["pid"] = proc.pid
            should_stop = bool(task.get("stop_requested") or task.get("cancel_requested"))
            _persist_task(task)
        if should_stop:
            _terminate_process_tree(proc)
        _, timeout_seconds = _task_limits()
        watchdog_done = threading.Event()
        timeout_state = {"expired": False}

        def _watchdog():
            if timeout_seconds <= 0 or watchdog_done.wait(timeout_seconds):
                return
            timeout_state["expired"] = True
            with TASKS_LOCK:
                task["timed_out"] = True
                task["timeout_seconds"] = timeout_seconds
                _persist_task(task)
            _terminate_process_tree(proc)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                _terminate_process_tree(proc, force=True)

        watchdog = threading.Thread(target=_watchdog, daemon=True)
        watchdog.start()
        lines = []
        entries = []  # 结构化日志条目（级别/时间戳/阶段/耗时），供前端着色
        log_limit = _task_log_limit_bytes()
        log_bytes = 0
        log_truncated = False
        line_count = 0
        with open(log_path, "w", encoding="utf-8", errors="replace") as lf:
            for line in proc.stdout:
                encoded = line.encode("utf-8", errors="replace")
                if log_bytes + len(encoded) <= log_limit:
                    lf.write(line)
                    log_bytes += len(encoded)
                elif not log_truncated:
                    marker = "\n[AlphaGen] 日志达到大小上限，后续内容不再写入磁盘。\n"
                    marker_bytes = len(marker.encode("utf-8"))
                    if log_bytes + marker_bytes <= log_limit:
                        lf.write(marker)
                        log_bytes += marker_bytes
                    log_truncated = True
                lf.flush()
                line_count += 1
                lines.append(line.rstrip())
                if len(lines) > 500:
                    lines = lines[-500:]
                task["log"] = lines[-80:]
                # 子进程以 [RESULT_JSON] 打印的最终结果（因子池/IC/交易指标）落回任务输出
                parsed_result = _parse_result_json_line(line)
                if parsed_result is not None:
                    task["result"] = parsed_result
                    task.pop("result_parse_error", None)
                elif "[RESULT_JSON]" in line:
                    task["result_parse_error"] = line.strip()[:300]
                # ★ 结构化解析：每行日志解析为 {level, stage, msg, ts, elapsed_ms}
                entry = parse_log_line(line)
                entries.append(entry)
                if len(entries) > 500:
                    entries = entries[-500:]
                task["log_entries"] = entries[-80:]
                # 解析进度: 形如 "2000/100000" 或 "num_timesteps=xxxx"
                for token in line.replace("=", " ").split():
                    if "/" in token:
                        a, b = token.split("/", 1)
                        if a.isdigit() and b.isdigit() and int(b) > 0:
                            task["progress"] = min(100, round(int(a) / int(b) * 100, 1))
                if line_count % 25 == 0:
                    task["log_truncated"] = log_truncated
                    task["log_bytes"] = log_bytes
                    _persist_task(task)
        rc = proc.wait()
        watchdog_done.set()
        watchdog.join(timeout=0.2)
        task["returncode"] = rc
        # 竞态防护：train_stop 可能已把状态置为 stopped 并设 stop_requested。
        # 子进程收到 SIGTERM 后 wait() 返回，此处不得再用 rc 覆盖 stopped。
        with TASKS_LOCK:
            if task.get("stop_requested") or task.get("cancel_requested"):
                task["status"] = "stopped"
            elif timeout_state["expired"]:
                task["status"] = "timeout"
                task["error"] = f"训练任务超过 {timeout_seconds} 秒运行时限，已终止"
            else:
                task["status"] = "done" if rc == 0 else "failed"
        if rc != 0 and not task.get("stop_requested") and not timeout_state["expired"]:
            # 从尾部往前找真正的异常行（Traceback 最后一行通常是 "SomeError: message"），
            # 避免只拿到 "exit code 1" 这类无诊断价值的信息
            err_line = f"exit code {rc}"
            for line in reversed(lines):
                stripped = line.strip()
                if stripped and not stripped.startswith(("Traceback", "  File ", "During handling")):
                    err_line = stripped[:300]
                    break
            task["error"] = err_line
        task["finished_at"] = datetime.now().isoformat()
        task["log_truncated"] = log_truncated
        task["log_bytes"] = log_bytes
    except Exception as ex:
        with TASKS_LOCK:
            task = TASKS.get(task_id, {"id": task_id})
            if task.get("status") not in ("stopped", "timeout"):
                task["status"] = "failed"
                task["error"] = f"{type(ex).__name__}: {ex}"
            task["log"] = [traceback.format_exc()[-500:]]
    finally:
        if proc is not None and proc.poll() is None:
            _terminate_process_tree(proc)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                _terminate_process_tree(proc, force=True)
        with TASKS_LOCK:
            task = TASKS.get(task_id)
            if task is not None:
                if task.get("stop_requested") or task.get("cancel_requested"):
                    task["status"] = "stopped"
                task["progress"] = 100 if task.get("status") == "done" else task.get("progress", 0)
                task["finished_at"] = task.get("finished_at") or datetime.now().isoformat()
                _persist_task(task)


@app.post("/api/train/start")
def train_start(req: TrainRequest):
    cmd = _build_command(req.method, req.params)
    if req.dry_run:
        env_overrides = _param_env(req.method, req.params)
        return {"ok": True, "dry_run": True, "command": " ".join(cmd),
                "env": env_overrides}
    task_id = datetime.now().strftime("%Y%m%d%H%M%S") + "_" + uuid.uuid4().hex[:6]
    task = {
        "id": task_id,
        "method": req.method,
        "method_name": next((m["name"] for m in CATALOG["methods"] if m["key"] == req.method), req.method),
        "params": req.params,
        "command": " ".join(cmd),
        "status": "queued",
        "progress": 0.0,
        "log": [],
        "created_at": datetime.now().isoformat(),
    }
    env_overrides = _param_env(req.method, req.params)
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
        summaries = [{k: v for k, v in task.items() if k not in {"log", "log_entries"}}
                     for task in page]
    return {
        "items": summaries,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(summaries) < total,
    }


@app.get("/api/train/status/{task_id}")
def train_status(task_id: str):
    task = TASKS.get(task_id)
    if not task:
        raise HTTPException(404, "任务不存在")
    return task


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
                    "path": str(p),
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
    # 若无真实产物，提供一个内置示例池，保证前端有内容展示
    if not items:
        demo = _ensure_demo_pool()
        items.append({
            "path": str(demo), "name": demo.name, "size": 5,
            "best_ic": 0.1432, "modified": datetime.now().isoformat(), "demo": True,
            "kind": "pool", "method": "demo", "metric_label": "IC",
            "total_return": 0.1842, "max_drawdown": -0.0831,  # 示例值，随 demo 池配套
        })
    return {"items": sorted(items, key=lambda x: x["modified"], reverse=True)}


@app.get("/api/pool/detail")
def pool_detail(path: str):
    p = Path(path)
    if not p.exists():
        raise HTTPException(404, "因子池文件不存在")
    try:
        d = json.loads(p.read_text())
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


def _ensure_demo_pool() -> Path:
    path = DEMO_DIR / "demo_pool.json"
    if path.exists():
        return path
    demo = {
        "exprs": [
            "Ref($close,20) / $close - 1",
            "Div($volume, Mean($volume,20))",
            "Std($close,20)",
            "Corr($close,$volume,20)",
            "Div($close, Mean($close,10)) - 1",
        ],
        "weights": [0.6123, -0.2841, 0.1934, 0.1477, -0.0821],
        "ics_ret": [0.1421, 0.0987, 0.0765, 0.0654, 0.0512],
        "best_ic_ret": 0.1432,
        "eval_cnt": 84213,
        "trade_metrics": {"total_return": 0.1842, "max_drawdown": -0.0831,
                          "annual_return": 0.1842, "sharpe": 1.12, "win_rate": 0.53},
        "method": "demo",
    }
    path.write_text(json.dumps(demo, ensure_ascii=False, indent=2))
    return path


# ===========================================================================
# 6. 回测
# ===========================================================================
@app.post("/api/backtest/run")
def backtest_run(req: BacktestRequest):
    """
    单标的简化回测（择时）：信号 = 表达式值 → 标准化 → 持仓权重。
    返回净值曲线与风险指标。
    """
    tracer = StageTracer()
    try:
        import numpy as np
        import torch
        from single_asset.data import load_data
        from single_asset.calculator import TimeSeriesAlphaCalculator
        from alphagen.data.expression import Feature, Ref
        from alphagen.data.feature_type import FeatureType

        path = _resolve_data_path(req.data)
        tracer.mark("resolve_data", f"data={req.data or 'demo'}")
        data = load_data(str(path), max_backtrack_days=60, max_future_days=30, device=torch.device("cpu"))
        tracer.mark("load_data", f"n_days={data.n_days} n_stocks={data.n_stocks}")
        close_f = Feature(FeatureType.CLOSE)
        target = Ref(close_f, -1) / close_f - 1.0
        calc = TimeSeriesAlphaCalculator(data, target=target)

        expr_used = req.expression.strip()
        if expr_used:
            e = _make_parser().parse(expr_used)
        else:
            e = Ref(close_f, 20) / close_f - 1.0
            expr_used = str(e)
        tracer.mark("parse_expression", expr_used[:120])
        sig = calc.evaluate_alpha(e).detach().cpu().numpy().reshape(-1)
        tracer.mark("evaluate_signal", f"signal_len={len(sig)}")

        ret = target.evaluate(data).detach().cpu().numpy().reshape(-1)
        n = min(len(sig), len(ret))
        sig, ret = sig[:n], ret[:n]
        # 信号→仓位：z-score 截断到 [-z_clip,z_clip]，tanh 映射为 [-1,1]
        z_clip = float(req.params.get("z_clip", 3.0))
        s = (sig - np.nanmean(sig)) / (np.nanstd(sig) + 1e-9)
        pos = np.tanh(np.clip(s, -z_clip, z_clip))
        pos = np.nan_to_num(pos)
        ret = np.nan_to_num(ret)
        tracer.mark("signal_to_position", f"z_clip={z_clip} n={n}")

        open_cost = float(req.params.get("open_cost", 0.0015))
        close_cost = float(req.params.get("close_cost", 0.0015))
        cost_model = str(req.params.get("cost_model", "flat") or "flat")
        market = str(req.params.get("market", "CN") or "CN")
        slippage_bps = float(req.params.get("slippage_bps", 0.0) or 0.0)
        capital = float(req.params.get("capital", 1000000.0) or 1000000.0)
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
        ann = int(req.params.get("ann", 252))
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
                int(req.params.get("n_trials", 1)), _skew, _kurt, ann,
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
        }
    except Exception as ex:
        return {"ok": False, "error": f"{type(ex).__name__}: {ex}",
                "trace": traceback.format_exc()[-800:], "logs": [f"[ERROR] {ex}"]}


# ===========================================================================
# 7. 方法对比（内置参考指标 + 本地结果合并）
# ===========================================================================
@app.get("/api/methods/compare")
def methods_compare():
    # 所有方法现均支持单标的（共享同一套数据/时序IC/因子池），无需 Qlib。
    # 参考 IC 区间仅用于方法特性对比（示意），实际结果以后端训练产物为准。
    return {
        "note": "★ 方法分两类：挖掘方法（RL / GP / LLM，自动产出新因子表达式）与基线方法（Alpha158+LightGBM / Naive 买入持有，用于对照，不挖新因子）。基线不是代码意义上的基类，而是实验里的 benchmark：Alpha158+LGBM 是需超越的强基线，Naive 是『买入后一直不动』的收益下限。全部方法支持单标的与横截面 long 面板双口径，挖掘方法与 Alpha158+LGBM 共用同一目标(close[t+h]/close[t]-1)与同一 IC 函数，样本外 IC 可直接横向比较；Naive 恒定信号 IC 恒为 0，仅用收益/夏普/回撤对照。GP 用官方 gplearn。用 --mode single|cross 切换口径。IC/RankIC/总收益率/最大回撤均为内置示意值，仅用于特性对比；各方法训练产物（pool.json / alpha158_lgbm_*.json / naive_*.json）已落盘样本外真实收益/回撤，可在「因子池」页查看真实值。",
        "items": [
            {"method": "RL (PPO) 强化学习", "tag": "single_asset", "category": "mining", "ic": 0.1345, "rank_ic": 0.1644, "total_return": 0.2310, "max_drawdown": -0.0921, "speed": "中", "needs_qlib": False, "single_asset": True, "cross_section": True, "is_baseline": False, "color": "#2563eb"},
            {"method": "GP 遗传规划 (官方 gplearn)", "tag": "gp", "category": "mining", "ic": 0.0312, "rank_ic": 0.0388, "total_return": 0.0876, "max_drawdown": -0.1340, "speed": "快", "needs_qlib": False, "single_asset": True, "cross_section": True, "is_baseline": False, "color": "#ea580c"},
            {"method": "纯 LLM 迭代", "tag": "llm", "category": "mining", "ic": 0.0612, "rank_ic": 0.0703, "total_return": 0.1425, "max_drawdown": -0.1180, "speed": "慢", "needs_qlib": False, "single_asset": True, "cross_section": True, "is_baseline": False, "color": "#0891b2"},
            {"method": "Alpha158 + LightGBM ★基线", "tag": "alpha158_lgbm", "category": "baseline", "ic": 0.1200, "rank_ic": 0.0922, "total_return": 0.1842, "max_drawdown": -0.0831, "speed": "快", "needs_qlib": False, "single_asset": True, "cross_section": True, "is_baseline": True, "color": "#c2410c"},
            {"method": "Naive 买入持有 ★基线", "tag": "naive", "category": "baseline", "ic": 0.0, "rank_ic": 0.0, "total_return": 0.1150, "max_drawdown": -0.1600, "speed": "快", "needs_qlib": False, "single_asset": True, "cross_section": True, "is_baseline": True, "color": "#64748b"},
        ],
    }


# ===========================================================================
# 7.5 扩展研究能力：稳健性检验 / 多市场 / 撮合 / 公司行为 / 知识库 / 队列
# ===========================================================================
def _knowledge_base():
    from single_asset.knowledge_base import FactorKnowledgeBase
    return FactorKnowledgeBase(KNOWLEDGE_PATH)


def _save_governed_frame(df, output: str, default_stem: str):
    name = Path(output).name if output else f"{default_stem}.csv"
    if name.lower().endswith(".parquet"):
        dest = DATA_DIR / name
        df.to_parquet(dest, index=False)
    else:
        if not name.lower().endswith(".csv"):
            name += ".csv"
        dest = DATA_DIR / name
        df.to_csv(dest, index=False)
    return name


@app.post("/api/robustness/analyze")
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
    from single_asset.markets import MarketError, update_market_rules, list_markets
    try:
        item = update_market_rules(req.code, req.changes)
        _persist_market_rules()
        return {"ok": True, "item": item, "items": list_markets()}
    except MarketError as ex:
        raise HTTPException(400, str(ex))


@app.post("/api/markets/reset")
def markets_reset(req: MarketResetRequest):
    """重置市场规则覆盖（code 为空则重置全部）。"""
    from single_asset.markets import MarketError, reset_market_rules, list_markets
    try:
        reset_market_rules(req.code or None)
        _persist_market_rules()
        return {"ok": True, "items": list_markets()}
    except MarketError as ex:
        raise HTTPException(400, str(ex))


@app.post("/api/markets/validate")
def markets_validate(req: MarketValidateRequest):
    from single_asset.markets import MarketError, validate_market_frame
    from single_asset.data import read_frame
    try:
        path = _resolve_data_path(req.data)
        df = read_frame(path)
        return {"ok": True, "report": validate_market_frame(df, req.market)}
    except MarketError as ex:
        raise HTTPException(400, str(ex))
    except HTTPException:
        raise
    except Exception as ex:
        raise HTTPException(400, f"{type(ex).__name__}: {ex}")


@app.post("/api/execution/calibrate")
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


@app.post("/api/execution/simulate")
def execution_simulate(req: ExecutionSimulateRequest):
    import pandas as pd
    from single_asset.execution import simulate_execution
    from single_asset.data import read_frame
    try:
        if req.bars:
            bars = pd.DataFrame(req.bars)
        else:
            path = _resolve_data_path(req.data)
            bars = read_frame(path)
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
        result = simulate_execution(orders, bars, config=req.config, impact_params=req.impact_params)
        return {"ok": True, "result": result}
    except HTTPException:
        raise
    except Exception as ex:
        raise HTTPException(400, f"{type(ex).__name__}: {ex}")


@app.post("/api/data/corporate_actions/apply")
def data_corporate_actions_apply(req: CorporateActionApplyRequest):
    """将公司行为事件（拆股/分红/配股）复权应用到已上传数据并另存。"""
    import pandas as pd
    from single_asset.corporate_actions import (
        CorporateActionError, apply_corporate_actions, corporate_action_summary,
    )
    from single_asset.data import read_frame
    if not req.actions:
        raise HTTPException(400, "actions 不能为空")
    try:
        path = _resolve_data_path(req.filename)
        df = read_frame(path)
        events = pd.DataFrame(req.actions)
        summary = corporate_action_summary(df, events)
        adjusted = apply_corporate_actions(df, events, method=req.method)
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
def data_universe_apply(req: UniverseApplyRequest):
    """按历史 point-in-time 股票池过滤面板，并可选应用公司行为复权。"""
    import pandas as pd
    from single_asset.universe import UniverseError, build_point_in_time_panel
    from single_asset.data import read_frame
    if not req.universe:
        raise HTTPException(400, "universe 不能为空")
    try:
        path = _resolve_data_path(req.filename)
        df = read_frame(path)
        universe = pd.DataFrame(req.universe)
        actions = pd.DataFrame(req.actions) if req.actions else None
        governed, report = build_point_in_time_panel(
            df, universe, actions, adjustment=req.adjustment
        )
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


def _experiment_items(limit: int = 50, status: str = "", query: str = "") -> Dict[str, Any]:
    root = _experiment_root()
    items: List[Dict[str, Any]] = []
    if root.exists():
        for path in root.rglob("experiment.json"):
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
            if status and item["status"] != status:
                continue
            if query:
                haystack = " ".join([
                    rel,
                    json.dumps(item["parameters"], ensure_ascii=False),
                    str(item["status"] or ""),
                ]).lower()
                if query.lower() not in haystack:
                    continue
            items.append(item)
    counts: Dict[str, int] = {}
    for it in items:
        key = str(it.get("status"))
        counts[key] = counts.get(key, 0) + 1
    items.sort(key=lambda x: str(x.get("started_at") or ""), reverse=True)
    return {
        "ok": True,
        "total": len(items),
        "counts": counts,
        "items": items[: max(1, int(limit))],
    }


@app.get("/api/experiments")
def experiments_list(limit: int = 50, status: str = "", query: str = ""):
    try:
        return _experiment_items(limit=limit, status=status, query=query)
    except Exception as ex:
        raise HTTPException(400, f"{type(ex).__name__}: {ex}")


@app.get("/api/experiments/detail")
def experiment_detail(path: str):
    from single_asset.experiment_registry import ExperimentRegistry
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
    return {"ok": True, "path": target.relative_to(root).as_posix(), "manifest": manifest}


@app.get("/api/knowledge/list")
def knowledge_list(category: str = "", tag: str = "", query: str = "", limit: int = 200):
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
        candidate = (OUT_DIR / Path(req.path).name).resolve()
        if not str(candidate).startswith(str(OUT_DIR.resolve())) or not candidate.exists():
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
def _queue_backtest_handler(payload: Dict[str, Any], cancel_event):
    if cancel_event.is_set():
        return {"cancelled": True}
    result = backtest_run(BacktestRequest(**payload))
    if isinstance(result, dict) and result.get("ok") is False:
        raise RuntimeError(result.get("error") or "回测任务失败")
    return result


def _queue_robustness_handler(payload: Dict[str, Any]):
    from single_asset.robustness import analyze_strategy_returns
    return {"ok": True, "result": analyze_strategy_returns(
        payload.get("returns", []),
        n_trials=payload.get("n_trials"),
        annualization=int(payload.get("annualization", 252)),
        n_splits=int(payload.get("n_splits", 8)),
        max_combinations=int(payload.get("max_combinations", 2000)),
    )}


def _queue_export_handler(payload: Dict[str, Any]):
    return {"ok": True, "markdown": _knowledge_base().export_markdown()}


def _get_queue() -> PersistentTaskQueue:
    global _QUEUE
    with _QUEUE_LOCK:
        if _QUEUE is None:
            _QUEUE = PersistentTaskQueue(
                QUEUE_DIR, max_workers=2, max_size=100,
                handlers={
                    "backtest": _queue_backtest_handler,
                    "robustness": _queue_robustness_handler,
                    "knowledge_export": _queue_export_handler,
                },
            )
        return _QUEUE


@app.get("/api/queue/status")
def queue_status(limit: int = 50):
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
FRONTEND_DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"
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
