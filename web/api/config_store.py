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
from pathlib import Path
from typing import Any, Dict

STORE_PATH = Path(__file__).resolve().parent / "runtime_config.json"

# 每个全局配置项：type / 默认值 / 环境变量名 / 前端展示元信息
SCHEMA: Dict[str, Dict[str, Any]] = {
    "MAX_EXPR_LENGTH": {
        "type": "int", "default": 15, "min": 5, "max": 40, "step": 1,
        "env": "AG_MAX_EXPR_LENGTH", "desc": "表达式最大长度（动作序列上限）。重启训练生效。",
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
        "env": "AG_OPERATORS", "desc": "启用算子集合（影响动作空间，重启训练生效）。全集44个默认全开（含 Alpha158 缺口算子）。",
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
}


def load_config() -> Dict[str, Any]:
    data = {k: v["default"] for k, v in SCHEMA.items()}
    if STORE_PATH.exists():
        try:
            user = json.loads(STORE_PATH.read_text(encoding="utf-8"))
            for k, v in user.items():
                if k in data:
                    data[k] = v
        except Exception:
            pass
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
                if key == "OPERATORS" and not items:
                    raise ValueError("OPERATORS 至少保留一个算子")
                clean[key] = items
            else:
                items = []
                for v in value:
                    if isinstance(v, bool):
                        raise ValueError(f"{key} 列表元素需要数值")
                    try:
                        items.append(int(v) if ftype == "int_list" else float(v))
                    except (TypeError, ValueError):
                        raise ValueError(f"{key} 列表元素需要数值")
                clean[key] = items
        else:
            clean[key] = value
    return clean


def save_config(data: Dict[str, Any]) -> Dict[str, Any]:
    clean = validate_config(data)
    STORE_PATH.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    return load_config()


def reset_config() -> Dict[str, Any]:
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
