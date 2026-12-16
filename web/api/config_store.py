"""
运行时全局配置持久化层。

前端 Settings 页保存的全局配置写入 runtime_config.json，随后：
  1) 主进程启动时 apply_to_env() 把配置注入 os.environ；
  2) 训练子进程启动时 _param_env() 再次注入（保证子进程拿到最新值）；
  3) alphagen/config.py 从这些环境变量读取常量，从而"前端设置真正生效"。

这样原来写死在 config.py 的 MAX_EXPR_LENGTH / DELTA_TIMES / CONSTANTS /
REWARD_PER_STEP / OPERATORS 等变量就都可以在前端设置。
"""
import json
import os
import threading
import uuid
from pathlib import Path
from typing import Any, Dict

from web.api.paths import OUT_DIR

# 运行时配置属于数据而非源码：放在 out/ 下（已被 .gitignore 忽略），不污染工作区
STORE_PATH = OUT_DIR / "runtime_config.json"
_STORE_LOCK = threading.RLock()

# 每个全局配置项：type / 默认值 / 环境变量名 / 前端展示元信息
SCHEMA: Dict[str, Dict[str, Any]] = {
    "MAX_EXPR_LENGTH": {
        "type": "int", "default": 15, "min": 5, "max": 40, "step": 1,
        "env": "AG_MAX_EXPR_LENGTH", "desc": "表达式最大长度（RL 动作序列上限）。修改后重启训练生效；Web 表达式另有 2000 字符安全上限。",
    },
    "MAX_EPISODE_LENGTH": {
        "type": "int", "default": 256, "min": 64, "max": 512, "step": 32,
        "env": "AG_MAX_EPISODE_LENGTH", "desc": "单局最大动作数。重启训练生效。",
    },
    "DELTA_TIMES": {
        "type": "int_list", "default": [1, 5, 10, 20, 40],
        "env": "AG_DELTA_TIMES", "desc": "可选时间窗集合（直接影响动作空间维度，重启训练生效）。",
    },
    "CONSTANTS": {
        "type": "float_list", "default": [-30.0, -10.0, -5.0, -2.0, -1.0, -0.5, 0.0, 1e-12, 0.01, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0],
        "env": "AG_CONSTANTS", "desc": "表达式可选常数集合（逗号分隔，重启训练生效）。",
    },
    "REWARD_PER_STEP": {
        "type": "float", "default": 0.0, "min": -1.0, "max": 1.0, "step": 0.01,
        "env": "AG_REWARD_PER_STEP", "desc": "每步基础奖励（Guass 误差之外的固定奖励）。",
    },
    "OPERATORS": {
        "type": "str_list",
        # 全集 44 个算子全部默认启用：原 36 个
        # + Alpha158 缺口 8 个(Slope/Rsquare/Resi/Quantile20/Quantile80/TSRank/IdxMax/IdxMin)。
        # 顺序与 config._DEFAULT_OPERATORS / expression.Operators 一致。
        "default": ["Abs", "Sign", "Log", "Sqrt", "Inverse", "Sin", "Cos", "CSRank",
                    "Add", "Sub", "Mul", "Div", "Pow", "Mod", "Greater", "Less",
                    "Ref", "Mean", "Sum", "Std", "Var", "Skew", "Kurt", "Max", "Min",
                    "Med", "Mad", "Rank", "ArgMax", "ArgMin", "Delta", "WMA", "EMA",
                    "Cov", "Corr", "Beta",
                    "Slope", "Rsquare", "Resi", "Quantile20", "Quantile80",
                    "TSRank", "IdxMax", "IdxMin"],
        "env": "AG_OPERATORS", "desc": "启用算子集合：既是 Web 表达式解析/评价的算子白名单，也影响训练动作空间（训练重启生效）。全集44个默认全开。",
    },
    # ---- 重计算接口并发闸门（表达式评价 / 回测）----
    "COMPUTE_MAX_CONCURRENT": {
        "type": "int", "default": 2, "min": 1, "max": 16, "step": 1,
        "env": "ALPHAGEN_MAX_COMPUTE_CONCURRENCY",
        "desc": "表达式评价与回测接口的最大并发数，超出返回 429；部署级环境变量 ALPHAGEN_MAX_COMPUTE_CONCURRENCY 可覆盖。",
    },
    "QUEUE_MAX_HISTORY": {
        "type": "int", "default": 200, "min": 1, "max": 100000, "step": 10,
        "env": "ALPHAGEN_QUEUE_MAX_HISTORY",
        "desc": "异步队列终态任务最多保留条数（超出清理最旧的 JSON）；重启服务后对新队列生效，部署级环境变量 ALPHAGEN_QUEUE_MAX_HISTORY 可覆盖。",
    },
    # ---- 训练任务资源与历史保留策略（原从环境变量读取，现统一由前端维护）----
    "TASK_MAX_CONCURRENT": {
        "type": "int", "default": 1, "min": 1, "max": 16, "step": 1,
        "env": "AG_TASK_MAX_CONCURRENT",
        "desc": "最多同时运行的训练任务数（queued/running 都占名额）；部署级环境变量 ALPHAGEN_MAX_CONCURRENT_TASKS 可覆盖。",
    },
    "TASK_TIMEOUT_SECONDS": {
        "type": "int", "default": 21600, "min": 0, "max": 604800, "step": 60,
        "env": "AG_TASK_TIMEOUT_SECONDS",
        "desc": "单任务运行时限（秒），超时终止；0 表示禁用时限。部署级环境变量 ALPHAGEN_TASK_TIMEOUT_SECONDS 可覆盖。",
    },
    "TASK_LOG_MAX_BYTES": {
        "type": "int", "default": 10485760, "min": 1024, "max": 1073741824, "step": 1048576,
        "env": "AG_TASK_LOG_MAX_BYTES",
        "desc": "单个训练任务日志磁盘上限（字节，默认 10MiB，最小 1KiB）；部署级环境变量 ALPHAGEN_TASK_LOG_MAX_BYTES 可覆盖。",
    },
    "TASK_RETENTION_DAYS": {
        "type": "int", "default": 30, "min": 0, "max": 3650, "step": 1,
        "env": "AG_TASK_RETENTION_DAYS",
        "desc": "终态任务保留天数（0=不按时间清理）；部署级环境变量 ALPHAGEN_TASK_RETENTION_DAYS 可覆盖。",
    },
    "TASK_MAX_HISTORY": {
        "type": "int", "default": 500, "min": 1, "max": 100000, "step": 50,
        "env": "AG_TASK_MAX_HISTORY",
        "desc": "终态任务最多保留条数；部署级环境变量 ALPHAGEN_TASK_MAX_HISTORY 可覆盖。",
    },
    # ---- 资源与安全边界（原为纯部署级环境变量，现统一由前端维护）----
    # 注意：这里 env 一律用 AG_* 内部名，读取侧优先读部署级 ALPHAGEN_*，
    # 避免 apply_to_env() 把前端值写进部署级变量而覆盖容器环境配置。
    "GUARD_BODY_MAX_BYTES": {
        "type": "int", "default": 16777216, "min": 1024, "max": 268435456, "step": 1048576,
        "env": "AG_BODY_MAX_BYTES",
        "desc": "JSON 请求体上限（字节，默认 16MB，超限 413）；部署级环境变量 ALPHAGEN_MAX_BODY_BYTES 可覆盖。",
    },
    "GUARD_EXPR_MAX_CHARS": {
        "type": "int", "default": 2000, "min": 64, "max": 100000, "step": 100,
        "env": "AG_EXPR_MAX_CHARS",
        "desc": "Web 表达式字符安全上限；部署级环境变量 ALPHAGEN_MAX_EXPRESSION_CHARS 可覆盖。",
    },
    "GUARD_UPLOAD_MAX_MB": {
        "type": "int", "default": 1024, "min": 1, "max": 1048576, "step": 1,
        "env": "AG_UPLOAD_MAX_MB",
        "desc": "数据目录存储总配额（MB，上传/生成/治理共享）；部署级环境变量 ALPHAGEN_MAX_UPLOAD_STORAGE_MB 可覆盖。",
    },
    "GUARD_RATE_LIMIT_PER_MIN": {
        "type": "int", "default": 0, "min": 0, "max": 100000, "step": 10,
        "env": "AG_RATE_LIMIT_PER_MIN",
        "desc": "每来源每分钟写操作上限（0=不限流，默认关闭）；部署级环境变量 ALPHAGEN_RATE_LIMIT_PER_MIN 可覆盖。",
    },
}


def _read_saved() -> Dict[str, Any]:
    """读取磁盘上的已保存配置（只含合法键与合法值，坏数据逐项忽略）。"""
    if not STORE_PATH.exists():
        return {}
    try:
        user = json.loads(STORE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(user, dict):
        return {}
    saved: Dict[str, Any] = {}
    for key in SCHEMA:
        if key not in user:
            continue
        try:
            saved.update(validate_config({key: user[key]}))
        except ValueError:
            continue
    return saved


def load_config() -> Dict[str, Any]:
    data = {k: v["default"] for k, v in SCHEMA.items()}
    data.update(_read_saved())
    return data


def validate_config(data: Dict[str, Any]) -> Dict[str, Any]:
    """按 SCHEMA 校验并规范化配置值；未知键忽略，非法值抛出 ValueError。"""
    if not isinstance(data, dict):
        raise ValueError("配置必须是键值对象")
    clean: Dict[str, Any] = {}
    for key, spec in SCHEMA.items():
        if key not in data:
            continue
        value = data[key]
        ftype = spec["type"]
        if ftype in ("int", "float"):
            if isinstance(value, bool):
                raise ValueError(f"{key} 需要数值，收到布尔值")
            try:
                num = int(value) if ftype == "int" else float(value)
            except (TypeError, ValueError):
                raise ValueError(f"{key} 需要{'整数' if ftype == 'int' else '数值'}")
            if ftype == "float" and not (num == num and abs(num) != float("inf")):
                raise ValueError(f"{key} 需要有限数值")
            if "min" in spec and num < spec["min"]:
                raise ValueError(f"{key} 不能小于 {spec['min']}")
            if "max" in spec and num > spec["max"]:
                raise ValueError(f"{key} 不能大于 {spec['max']}")
            clean[key] = num
        elif ftype in ("int_list", "float_list", "str_list"):
            if not isinstance(value, (list, tuple)):
                raise ValueError(f"{key} 需要列表")
            if ftype == "str_list":
                items = [str(v) for v in value if str(v) != ""]
                if key == "OPERATORS":
                    if not items:
                        raise ValueError("OPERATORS 至少保留一个算子")
                    unknown = sorted(set(items) - set(spec["default"]))
                    if unknown:
                        raise ValueError(f"OPERATORS 含未知算子: {', '.join(unknown[:5])}")
                    items = list(dict.fromkeys(items))
                clean[key] = items
            else:
                items = []
                for v in value:
                    if isinstance(v, bool):
                        raise ValueError(f"{key} 列表元素需要数值")
                    try:
                        num = int(v) if ftype == "int_list" else float(v)
                    except (TypeError, ValueError):
                        raise ValueError(f"{key} 列表元素需要数值")
                    if ftype == "float_list" and not (num == num and abs(num) != float("inf")):
                        raise ValueError(f"{key} 列表元素需要有限数值")
                    items.append(num)
                if not items:
                    raise ValueError(f"{key} 列表不能为空")
                if key == "DELTA_TIMES" and any(n <= 0 for n in items):
                    raise ValueError("DELTA_TIMES 元素必须为正整数")
                clean[key] = items
        else:
            clean[key] = value
    return clean


def save_config(data: Dict[str, Any]) -> Dict[str, Any]:
    """校验后与已保存配置合并，并原子写盘（部分提交不会清空其他已保存项）。"""
    clean = validate_config(data)
    with _STORE_LOCK:
        merged = _read_saved()
        merged.update(clean)
        STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = STORE_PATH.with_name(f".{STORE_PATH.name}.{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, STORE_PATH)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
    return load_config()


def reset_config() -> Dict[str, Any]:
    with _STORE_LOCK:
        if STORE_PATH.exists():
            STORE_PATH.unlink()
    return load_config()


def config_to_env(cfg: Dict[str, Any] | None = None) -> Dict[str, str]:
    cfg = cfg or load_config()
    env: Dict[str, str] = {}
    for k, spec in SCHEMA.items():
        v = cfg.get(k, spec["default"])
        t = spec["type"]
        if t in ("int_list", "float_list", "str_list"):
            env[spec["env"]] = ",".join(str(x) for x in v)
        else:
            env[spec["env"]] = str(v)
    return env


def apply_to_env() -> None:
    for k, v in config_to_env().items():
        os.environ[k] = v


def schema_for_catalog() -> Dict[str, Any]:
    cfg = load_config()
    out: Dict[str, Any] = {}
    for k, spec in SCHEMA.items():
        item = {kk: vv for kk, vv in spec.items() if kk != "env"}
        item["value"] = cfg.get(k, spec["default"])
        item["editable"] = True
        out[k] = item
    return out
