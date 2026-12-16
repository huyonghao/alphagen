"""API 请求体模型（Pydantic）。

统一放在此模块，main.py 只保留路由与服务编排；字段约束即前端 catalog 的校验边界。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from pydantic import BaseModel, Field, field_validator


def _clean_filename(value: str, fallback: str) -> str:
    """只保留纯文件名，拒绝路径遍历。"""
    name = Path(value or "").name
    if not name or name in (".", ".."):
        return fallback
    return name


def _clean_output_name(value: str) -> str:
    """输出文件名同样只允许纯文件名；空值表示使用默认命名。"""
    name = Path(str(value or "").strip()).name
    return "" if not name or name in (".", "..") else name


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
    seed: int = 42
    start: str = "2018-01-01"
    drift: float = 0.0003     # GBM 日漂移
    volatility: float = 0.015  # GBM 日波动
    start_price: float = 10.0
    open_noise: float = 0.004
    hl_noise: float = 0.006
    volume_mu: float = 14.0
    volume_sigma: float = 0.5

    @field_validator("filename")
    @classmethod
    def _safe_filename(cls, v: str) -> str:
        return _clean_filename(v, "generated.csv")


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
        return _clean_filename(v, "fuyao_data.csv")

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
        return _clean_output_name(v)


class UniverseApplyRequest(BaseModel):
    filename: str
    universe: List[Dict[str, Any]] = Field(default_factory=list)
    actions: List[Dict[str, Any]] = Field(default_factory=list)
    adjustment: str = "forward"
    output: str = ""

    @field_validator("output")
    @classmethod
    def _safe_output(cls, v: str) -> str:
        return _clean_output_name(v)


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
