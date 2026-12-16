"""训练任务运行时：命令构建、任务持久化、子进程执行与日志采集。

main.py 只负责路由；任务状态、并发/超时策略、日志裁剪与 [RESULT_JSON]
解析统一收敛在本模块，便于测试与复用。
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from fastapi import HTTPException

from alphagen.utils.mining_log import parse_log_line
from web.api import config_store
from web.api.catalog import CATALOG
from web.api.paths import OUT_DIR, REPO_ROOT, TASKS_DIR, ensure_safe_task_id, resolve_data_path
from web.api.task_queue import scrub_error_text
from single_asset.experiment_registry import _redact as redact_sensitive

TASKS: Dict[str, Dict[str, Any]] = {}
TASKS_LOCK = threading.RLock()


def _state() -> tuple[Dict[str, Dict[str, Any]], "Path"]:
    """读取当前任务注册表与任务目录。

    优先取 web.api.main 上的同名全局，兼容测试/部署对这些全局的运行时替换。
    """
    main = sys.modules.get("web.api.main")
    tasks = getattr(main, "TASKS", TASKS) if main is not None else TASKS
    tasks_dir = getattr(main, "TASKS_DIR", TASKS_DIR) if main is not None else TASKS_DIR
    return tasks, tasks_dir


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


def redact_env(env: Dict[str, str]) -> Dict[str, str]:
    """对外展示的环境变量（dry_run 预览等）隐藏敏感值。"""
    out: Dict[str, str] = {}
    tokens = ("api_key", "apikey", "secret", "password", "token")
    for k, v in env.items():
        if any(tok in str(k).lower() for tok in tokens) and str(v):
            out[str(k)] = "***"
        else:
            out[str(k)] = str(v)
    return out


def _effective_out_roots() -> list:
    """允许写入的输出根目录：paths.OUT_DIR 与运行时可能被替换的 main.OUT_DIR。"""
    roots = [OUT_DIR.resolve()]
    main = sys.modules.get("web.api.main")
    if main is not None:
        runtime_out = getattr(main, "OUT_DIR", None)
        if runtime_out is not None:
            try:
                roots.append(Path(runtime_out).resolve())
            except OSError:
                pass
    return roots


def _resolve_save_dir(raw: Any) -> str:
    """把训练输出目录限制在 out/ 之内，防止写入仓库外任意路径。"""
    text = str(raw or "./out/single_asset").strip() or "./out/single_asset"
    candidate = Path(text)
    if not candidate.is_absolute():
        candidate = REPO_ROOT / candidate
    try:
        resolved = candidate.resolve()
    except OSError as ex:
        raise HTTPException(400, f"非法输出目录: {ex}")
    roots = _effective_out_roots()
    if not any(resolved == root or root in resolved.parents for root in roots):
        raise HTTPException(400, "输出目录 save_dir 必须位于 out 目录内")
    return text


def _display_command(cmd: List[str]) -> str:
    """生成对外展示的命令字符串：仓库内绝对路径收敛为相对路径，避免泄漏目录结构。"""
    repo = str(REPO_ROOT.resolve())
    parts: List[str] = []
    for item in cmd:
        text = str(item)
        if os.path.isabs(text):
            try:
                resolved = str(Path(text).resolve())
            except OSError:
                resolved = text
            if resolved == repo or resolved.startswith(repo + os.sep):
                try:
                    text = Path(resolved).relative_to(repo).as_posix()
                except ValueError:
                    pass
            else:
                text = Path(resolved).name
        parts.append(text)
    return " ".join(parts)


def scrub_command_text(command: Any) -> Any:
    """清理历史任务/响应里命令字符串中的仓库绝对路径前缀。"""
    if not isinstance(command, str) or not command:
        return command
    repo = str(REPO_ROOT.resolve())
    text = command.replace(repo + os.sep, "").replace(repo + "/", "")
    return text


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
    tasks, tasks_dir = _state()
    retention_days, max_history = _task_retention_limits()
    terminal = {"done", "failed", "stopped", "timeout", "interrupted"}
    candidates: Dict[str, Dict[str, Any]] = {}

    # 以磁盘快照为准，兼容重启后尚未被 API 访问的历史任务。
    for path in tasks_dir.glob("*.json"):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
            task_id = str(item.get("id") or path.stem)
            item["id"] = task_id
            if item.get("status") in terminal:
                candidates[task_id] = item
        except (OSError, ValueError, TypeError):
            continue

    for task_id, item in tasks.items():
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
        try:
            ensure_safe_task_id(task_id)
        except ValueError:
            continue
        for suffix in (".json", ".log"):
            target = tasks_dir / f"{task_id}{suffix}"
            try:
                target.unlink(missing_ok=True)
                removed_files += 1
            except OSError:
                pass
        tasks.pop(task_id, None)

    return {"removed_tasks": len(remove_ids), "removed_files": removed_files,
            "remaining_history": len(candidates) - len(remove_ids)}


def _persist_task(task: Dict[str, Any]) -> None:
    """原子写入任务快照，避免服务重启时读到半截 JSON。"""
    task_id = str(task.get("id", ""))
    ensure_safe_task_id(task_id)
    _, tasks_dir = _state()
    target = tasks_dir / f"{task_id}.json"
    temporary = tasks_dir / f".{task_id}.{uuid.uuid4().hex}.tmp"
    # 落盘前统一脱敏：敏感参数（如 API Key）绝不进入任务 JSON / 日志元数据
    safe_task = dict(task)
    if "params" in safe_task:
        safe_task["params"] = redact_sensitive(safe_task.get("params") or {})
    # 错误摘要来自子进程 stderr，可能夹带服务器绝对路径；落盘前统一清洗
    if isinstance(safe_task.get("error"), str):
        safe_task["error"] = scrub_error_text(safe_task["error"])
    try:
        temporary.write_text(json.dumps(safe_task, ensure_ascii=False, indent=2), encoding="utf-8")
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
    tasks, _ = _state()
    return sum(1 for task in tasks.values() if task.get("status") in ("queued", "running"))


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
    tasks, tasks_dir = _state()
    for p in tasks_dir.glob("*.json"):
        try:
            d = json.loads(p.read_text())
            if isinstance(d.get("params"), dict):
                d["params"] = redact_sensitive(d["params"])
            # 服务重启后，上次仍在 running/queued 的任务其子进程已随旧进程消亡。
            # 若不处理会变成"僵尸任务"：前端永远轮询 running，且 pid 已失效无法 stop。
            if d.get("status") in ("running", "queued"):
                d["status"] = "interrupted"
                d["error"] = "服务重启导致任务中断，请重新发起训练"
                d["finished_at"] = d.get("finished_at") or datetime.now().isoformat()
                _persist_task(d)
            tasks[d["id"]] = d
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
    """把策略网络(换脑子)+因子池相关参数转成命令行参数，供 RL 方法共用。"""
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
    """把前端传入的数据名解析成磁盘路径；空则用示例数据。

    只允许 data_uploads / demo 目录内的文件，任意外部路径一律拒绝（403/404）。
    """
    data = str(params.get("data") or "").strip()
    return str(resolve_data_path(data))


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
        "--save_dir", _resolve_save_dir(params.get("save_dir", "./out/single_asset")),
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
               "--save_dir", _resolve_save_dir(params.get("save_dir", "./out/single_asset"))]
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
                "--save_dir", _resolve_save_dir(params.get("save_dir", "./out/single_asset"))]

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
    tasks, tasks_dir = _state()
    log_path = tasks_dir / f"{task_id}.log"
    proc = None
    try:
        with TASKS_LOCK:
            task = tasks.get(task_id)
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
            task = tasks[task_id]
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
                # 子进程以 [RESULT_JSON] 打印的最终结果（因子池/IC/交易指标）落回任务输出
                parsed_result = _parse_result_json_line(line)
                entry = parse_log_line(line)
                entries.append(entry)
                if len(entries) > 500:
                    entries = entries[-500:]
                progress_update = None
                for token in line.replace("=", " ").split():
                    if "/" in token:
                        a, b = token.split("/", 1)
                        if a.isdigit() and b.isdigit() and int(b) > 0:
                            progress_update = min(100, round(int(a) / int(b) * 100, 1))
                # 所有任务字段更新都在锁内完成，避免 /api/train/status 并发序列化读到半更新字典
                with TASKS_LOCK:
                    task["log"] = lines[-80:]
                    if parsed_result is not None:
                        task["result"] = parsed_result
                        task.pop("result_parse_error", None)
                    elif "[RESULT_JSON]" in line:
                        task["result_parse_error"] = line.strip()[:300]
                    task["log_entries"] = entries[-80:]
                    if progress_update is not None:
                        task["progress"] = progress_update
                    if line_count % 25 == 0:
                        task["log_truncated"] = log_truncated
                        task["log_bytes"] = log_bytes
                        _persist_task(task)
        rc = proc.wait()
        watchdog_done.set()
        watchdog.join(timeout=0.2)
        # 竞态防护：train_stop 可能已把状态置为 stopped 并设 stop_requested。
        # 子进程收到 SIGTERM 后 wait() 返回，此处不得再用 rc 覆盖 stopped。
        with TASKS_LOCK:
            task["returncode"] = rc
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
            task = tasks.get(task_id, {"id": task_id})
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
            task = tasks.get(task_id)
            if task is not None:
                if task.get("stop_requested") or task.get("cancel_requested"):
                    task["status"] = "stopped"
                task["progress"] = 100 if task.get("status") == "done" else task.get("progress", 0)
                task["finished_at"] = task.get("finished_at") or datetime.now().isoformat()
                _persist_task(task)
