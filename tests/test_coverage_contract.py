"""
前后端全覆盖契约测试（第二铁律的自动化守护）。

把原先的人工审计固化为可执行断言，确保：
  1. 后端每个 API 端点都在前端 api.ts 有封装（输入输出全覆盖）；
  2. 后端 catalog 的每个顶层字段都在前端 Catalog 类型中声明（数据契约全覆盖）；
  3. catalog 每个方法参数的 type 都能被前端 ParamControl 渲染（控件全覆盖）；
  4. catalog 每个方法参数都被 _build_command 真实消费（参数不悬空）；
  5. 每个方法双口径元数据一致（single/cross 全覆盖）。

任何后端新增能力而未同步前端 → 本测试失败，提交前即被发现。
"""
from __future__ import annotations

import re
from pathlib import Path

from web.api.main import app
from web.api.catalog import CATALOG

REPO_ROOT = Path(__file__).resolve().parents[1]
API_TS = REPO_ROOT / "web" / "frontend" / "src" / "lib" / "api.ts"
MINING_TSX = REPO_ROOT / "web" / "frontend" / "src" / "pages" / "Mining.tsx"
RESEARCH_TSX = REPO_ROOT / "web" / "frontend" / "src" / "pages" / "Research.tsx"
RESEARCH_DIR = REPO_ROOT / "web" / "frontend" / "src" / "pages" / "research"
PARAMS_TSX = REPO_ROOT / "web" / "frontend" / "src" / "components" / "ParamControls.tsx"


def _research_source() -> str:
    """研究页已按标签页拆分：合并壳文件与 research/*.tsx 子组件的源码做契约检查。"""
    parts = [RESEARCH_TSX.read_text(encoding="utf-8")]
    parts.extend(p.read_text(encoding="utf-8") for p in sorted(RESEARCH_DIR.glob("*.tsx")))
    return "\n".join(parts)


def _api_paths() -> list[str]:
    return [
        r.path for r in app.routes
        if getattr(r, "path", "").startswith("/api/")
    ]


def test_all_api_endpoints_wrapped_in_frontend():
    """后端每个 /api 端点都必须在 api.ts 中被封装调用。"""
    api_ts = API_TS.read_text(encoding="utf-8")
    wrapped = set(re.findall(r"/api/[a-zA-Z0-9_/-]+", api_ts))
    missing = []
    for path in _api_paths():
        # 带路径参数：/api/train/status/{task_id} → 前端写 /api/train/status/${id}
        prefix = path.split("{")[0].rstrip("/")
        if prefix and not any(w.startswith(prefix) for w in wrapped):
            missing.append(path)
    assert missing == [], f"后端端点前端未封装: {missing}"


def test_no_orphan_frontend_api_calls():
    """前端 api.ts 调用的每个 /api 路径都必须是后端真实存在的端点（无死链）。"""
    api_ts = API_TS.read_text(encoding="utf-8")
    calls = set(re.findall(r"/api/[a-zA-Z0-9_/-]+", api_ts))
    backend = _api_paths()
    # 前端模板路径 /api/train/status/ 对应后端 /api/train/status/{task_id}
    def matches(call: str) -> bool:
        for bp in backend:
            bprefix = bp.split("{")[0].rstrip("/")
            if call.rstrip("/") == bprefix or call.rstrip("/") == bp:
                return True
        return False

    orphan = [c for c in calls if not matches(c)]
    assert orphan == [], f"前端调用了不存在的后端端点: {orphan}"


def test_catalog_top_level_keys_declared_in_frontend_type():
    """后端 catalog 每个顶层字段都必须在前端 Catalog 类型中声明。"""
    api_ts = API_TS.read_text(encoding="utf-8")
    m = re.search(r"export type Catalog = \{(.*?)\n\}", api_ts, re.S)
    assert m, "未找到 export type Catalog 定义"
    block = m.group(1)
    declared = set(re.findall(r"^\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*[?:]", block, re.M))
    missing = sorted(set(CATALOG.keys()) - declared)
    assert missing == [], f"catalog 字段前端类型未声明: {missing}"


def test_all_param_types_renderable_by_frontend():
    """catalog 中用到的每种参数 type，前端 ParamControl 都必须有渲染分支。"""
    tsx = PARAMS_TSX.read_text(encoding="utf-8")
    used_types = {p["type"] for m in CATALOG["methods"] for p in m["params"]}
    for group in (
        "backtest_params", "data_gen_params", "evaluate_params", "execution_params",
        "order_params", "calibration_params", "robustness_params", "governance_params",
        "knowledge_params", "queue_params", "market_validate_params",
        "fuyao_fetch_params", "fuyao_search_params",
    ):
        used_types |= {p["type"] for p in CATALOG[group]}
    # ParamControl：bool/select/datafile/int/float 显式分支，其余走 else(str)
    explicit = {"bool", "select", "datafile", "int", "float"}
    assert all(f'type === "{t}"' in tsx or t in {"str"} for t in used_types), (
        f"存在前端无法渲染的参数类型: {used_types - explicit - {'str'}}"
    )
    # 兜底 else 分支确实存在（str/sensitive 走这里）
    assert "param.sensitive" in tsx, "缺少 str/sensitive 参数的兜底渲染分支"
    assert "@/components/ParamControls" in MINING_TSX.read_text(encoding="utf-8"), "Mining.tsx 未复用共享参数控件"
    assert "@/components/ParamControls" in _research_source(), "研究页子组件未复用共享参数控件"


def test_every_method_param_consumed_by_command():
    """每个方法参数的 key 必须被命令构建读取（防止前端旋钮后端不读）。"""
    import inspect
    from web.api import main as M

    src = inspect.getsource(M._build_command)
    for fn in ("_single_asset_args", "_policy_args", "_ppo_args", "_param_env",
               "_resolve_single_data", "_resolve_split"):
        src += inspect.getsource(getattr(M, fn))
    for method in CATALOG["methods"]:
        for p in method["params"]:
            key = p["key"]
            if key == "llm_api_key":  # 走环境变量注入，合法例外
                continue
            assert f'"{key}"' in src or f"'{key}'" in src, (
                f"{method['key']}.{key} 未被命令构建消费"
            )


def test_method_set_is_three_mining_plus_two_baselines():
    """守护平台范围：3 种挖掘方法 + 2 种基线方法，且分类标注正确。

    挖掘(R L / GP / LLM)产出新表达式；基线(Alpha158+LGBM / Naive 买入持有)只做对照。
    DSO、HARLA、独立 Alpha158 基线已按需求移除，不得复活。
    """
    methods = {m["key"]: m for m in CATALOG["methods"]}
    assert set(methods) == {
        "single_asset_rl", "gp", "llm_only", "alpha158_lgbm", "naive"
    }, set(methods)
    mining = {k for k, m in methods.items() if m.get("category") == "mining"}
    baseline = {k for k, m in methods.items() if m.get("category") == "baseline"}
    assert mining == {"single_asset_rl", "gp", "llm_only"}, mining
    assert baseline == {"alpha158_lgbm", "naive"}, baseline
    for removed in ("dso", "rl_harla", "alpha158", "harla"):
        assert removed not in methods, f"已移除的方法 {removed} 复活了"


def test_compare_items_cover_both_categories_with_naive_baseline():
    """方法对比页必须同时展示两类方法，且 Naive 明确标为基线、IC 恒为 0。"""
    from web.api.main import methods_compare

    items = methods_compare()["items"]
    cats = {i.get("category") for i in items}
    assert cats == {"mining", "baseline"}, cats
    naive = next((i for i in items if i["tag"] == "naive"), None)
    assert naive is not None, "方法对比页缺少 Naive 买入持有基线"
    assert naive["is_baseline"] is True
    assert naive["ic"] == 0.0 and naive["rank_ic"] == 0.0


def test_all_methods_declare_dual_mode():
    """全部方法都必须声明 single/cross 双口径参数，且后端命令支持切换。"""
    for method in CATALOG["methods"]:
        keys = {p["key"] for p in method["params"]}
        assert keys == keys | {"mode"}, f"{method['key']} 缺少 mode 参数"
        mode_param = next(p for p in method["params"] if p["key"] == "mode")
        assert set(mode_param["options"]) == {"single", "cross"}, (
            f"{method['key']} 未同时支持 single/cross"
        )


def test_research_page_renders_all_backend_param_groups():
    """研究页必须由 catalog 动态渲染扩展能力的全部参数组，不得遗漏参数表面板。"""
    tsx = _research_source()
    for group in (
        "execution_params", "order_params", "calibration_params", "robustness_params",
        "governance_params", "knowledge_params", "queue_params", "market_validate_params",
    ):
        assert f"catalog?.{group}" in tsx or f"c.{group}" in tsx, (
            f"研究页未消费 catalog.{group}，后端参数未在前端展示"
        )


def test_backend_engine_variables_are_exposed_in_catalog():
    """后端执行/稳健性引擎内部的参数变量都必须在 catalog 中暴露，禁止隐藏默认值。"""
    from single_asset.execution import DEFAULT_EXECUTION_CONFIG
    from single_asset.robustness import analyze_strategy_returns
    import inspect

    exec_keys = {p["key"] for p in CATALOG["execution_params"]}
    hidden = sorted(set(DEFAULT_EXECUTION_CONFIG) - exec_keys)
    assert hidden == [], f"撮合引擎参数未在 catalog 暴露: {hidden}"

    order_keys = {p["key"] for p in CATALOG["order_params"]}
    assert {"date", "symbol", "side", "order_type", "quantity", "limit_price", "prev_close"} <= order_keys

    robust_keys = {p["key"] for p in CATALOG["robustness_params"]}
    sig = inspect.signature(analyze_strategy_returns)
    # cancel_check 是内部取消钩子（队列基础设施），不是面向用户的算法参数
    missing_robust = sorted(set(sig.parameters) - {"returns", "cancel_check"} - robust_keys)
    assert missing_robust == [], f"稳健性入口参数未在 catalog 暴露: {missing_robust}"

    calib_keys = {p["key"] for p in CATALOG["calibration_params"]}
    assert {"participation_col", "slippage_col"} <= calib_keys


def test_backtest_params_consumed_by_backend():
    """catalog.backtest_params 的每个参数都必须被回测接口真实读取，禁止悬空旋钮。"""
    import inspect
    from web.api import main as M

    src = inspect.getsource(M.backtest_run)
    impl = getattr(M, "_run_backtest_impl", None)
    if impl is not None:
        src += inspect.getsource(impl)
    for p in CATALOG["backtest_params"]:
        key = p["key"]
        assert f'"{key}"' in src or f"'{key}'" in src, f"backtest_params.{key} 未被 backtest_run 消费"


def test_market_rule_fields_cover_market_spec_and_are_rendered():
    """市场规则的每个字段都必须登记到 catalog.market_rule_fields 并由前端渲染/维护。"""
    from web.api.catalog import CATALOG

    spec_keys = set(CATALOG["markets"][0]) - {"code"}
    field_keys = {f["key"] for f in CATALOG["market_rule_fields"]}
    assert spec_keys == field_keys, f"市场规则字段未完整暴露: {spec_keys ^ field_keys}"
    tsx = _research_source()
    assert "market_rule_fields" in tsx, "研究页未由 catalog.market_rule_fields 动态渲染市场规则"
    assert "marketsUpdate" in tsx and "marketsReset" in tsx, "研究页缺少市场规则维护接口调用"
    assert "catalog?.experiment_params" in tsx, "研究页未消费 catalog.experiment_params"


def test_mining_task_output_renders_result():
    tsx = (REPO_ROOT / "web" / "frontend" / "src" / "pages" / "Mining.tsx").read_text(encoding="utf-8")
    assert "TaskOutput" in tsx, "挖掘页未展示任务全量输出（含 [RESULT_JSON] 结果）"
    assert "detail.result" in tsx, "挖掘页未读取后端任务 result 字段"


def test_evaluate_params_cover_request_fields_and_are_rendered():
    """EvaluateRequest 的每个字段都必须由 catalog.evaluate_params 暴露，并由表达式页消费。"""
    from web.api.main import EvaluateRequest
    from web.api.catalog import CATALOG

    keys = {p["key"] for p in CATALOG["evaluate_params"]}
    missing = set(EvaluateRequest.model_fields) - {"expression", "data"} - keys
    assert missing == set(), f"EvaluateRequest 字段未在 catalog 暴露: {sorted(missing)}"
    tsx = (REPO_ROOT / "web" / "frontend" / "src" / "pages" / "Expression.tsx").read_text(encoding="utf-8")
    assert "catalog?.evaluate_params" in tsx, "表达式页未由 catalog 动态渲染评价参数"
    assert "评估完整输出" in tsx, "表达式页未展示评估完整输出 JSON"


def test_remaining_pages_show_full_outputs():
    pool = (REPO_ROOT / "web" / "frontend" / "src" / "pages" / "Pool.tsx").read_text(encoding="utf-8")
    assert "sharpe" in pool and "annual_return" in pool and "trade_metrics" in pool
    assert "因子池完整输出" in pool
    data = (REPO_ROOT / "web" / "frontend" / "src" / "pages" / "Data.tsx").read_text(encoding="utf-8")
    assert "校验报告完整输出 JSON" in data
    # 不允许再对 stats 做截断展示
    assert ".slice(0, 8)" not in data
    settings = (REPO_ROOT / "web" / "frontend" / "src" / "pages" / "Settings.tsx").read_text(encoding="utf-8")
    assert "系统状态完整输出 JSON" in settings


def test_settings_renders_all_runtime_config_keys():
    from web.api import config_store
    from web.api.catalog import CATALOG

    keys = set(config_store.SCHEMA)
    assert {"TASK_MAX_CONCURRENT", "TASK_TIMEOUT_SECONDS", "TASK_LOG_MAX_BYTES",
            "TASK_RETENTION_DAYS", "TASK_MAX_HISTORY"} <= keys
    assert "global_config" in CATALOG
    tsx = (REPO_ROOT / "web" / "frontend" / "src" / "pages" / "Settings.tsx").read_text(encoding="utf-8")
    assert "Object.entries(schema)" in tsx, "设置页未由后端 config schema 动态渲染"
    assert 'startsWith("TASK_")' in tsx, "设置页未分组展示任务资源配置"


def test_fuyao_search_params_cover_request_and_are_rendered():
    from web.api.main import FuyaoSearchRequest
    from web.api.catalog import CATALOG

    keys = {p["key"] for p in CATALOG["fuyao_search_params"]}
    missing = set(FuyaoSearchRequest.model_fields) - {"q", "api_key"} - keys
    assert missing == set(), f"FuyaoSearchRequest 字段未在 catalog 暴露: {sorted(missing)}"
    tsx = (REPO_ROOT / "web" / "frontend" / "src" / "pages" / "Data.tsx").read_text(encoding="utf-8")
    # 检索参数由 catalog 动态渲染（limit/exchange/asset_type 全部可见可调）
    assert "fuyao_search_params" in tsx
    assert "initParams(searchParams)" in tsx and "searchParams.map" in tsx


def test_fuyao_fetch_params_cover_request_and_are_rendered():
    """fuyao 行情拉取的全部请求字段（资产类型/模式/批量/分时等）必须由 catalog 暴露并由前端消费。"""
    from web.api.main import FuyaoFetchRequest
    from web.api.catalog import CATALOG

    keys = {p["key"] for p in CATALOG["fuyao_fetch_params"]}
    missing = set(FuyaoFetchRequest.model_fields) - keys
    assert missing == set(), f"FuyaoFetchRequest 字段未在 catalog 暴露: {sorted(missing)}"
    by_key = {p["key"]: p for p in CATALOG["fuyao_fetch_params"]}
    # 资产类型/模式枚举与上游能力对齐
    assert set(by_key["asset_type"]["options"]) == {
        "a-share", "a-share-index", "fund-etf", "fund-lof",
        "futures", "futures-commodity-index", "options",
    }
    assert set(by_key["mode"]["options"]) == {"history", "snapshot", "intraday"}
    tsx = (REPO_ROOT / "web" / "frontend" / "src" / "pages" / "Data.tsx").read_text(encoding="utf-8")
    assert "showWhen" in tsx and "p.type === \"bool\"" in tsx, "前端未支持 showWhen 条件显示与布尔参数"
    assert "fuyao 行情完整输出 JSON" in tsx, "前端未展示 fuyao 行情输出完整 JSON"


def test_guard_boundaries_are_config_driven_and_frontend_maintained():
    """资源/安全边界参数（请求体/表达式/存储/限流）必须在前端可维护，且部署级 env 不被覆盖。"""
    from web.api import config_store
    from web.api import main as M

    guards = {
        "GUARD_BODY_MAX_BYTES": "ALPHAGEN_MAX_BODY_BYTES",
        "GUARD_EXPR_MAX_CHARS": "ALPHAGEN_MAX_EXPRESSION_CHARS",
        "GUARD_UPLOAD_MAX_MB": "ALPHAGEN_MAX_UPLOAD_STORAGE_MB",
        "GUARD_RATE_LIMIT_PER_MIN": "ALPHAGEN_RATE_LIMIT_PER_MIN",
    }
    for key, deploy_env in guards.items():
        assert key in config_store.SCHEMA, f"边界参数未进入前端配置: {key}"
        spec = config_store.SCHEMA[key]
        # 注入名必须是 AG_* 内部名，不能与部署级 ALPHAGEN_* 同名，
        # 否则 apply_to_env() 会用前端值覆盖容器部署级配置。
        assert spec["env"].startswith("AG_") and spec["env"] != deploy_env
        assert "min" in spec and "max" in spec, f"边界参数缺少范围约束: {key}"

    # 读取函数确实消费前端配置键（部署级 env 未设置时）
    main_src = (REPO_ROOT / "web" / "api" / "main.py").read_text(encoding="utf-8")
    for key in guards:
        assert f'"{key}"' in main_src, f"读取函数未消费前端配置键: {key}"

    # 前端设置页由 schema 动态渲染并有 GUARD_ 分组卡片
    tsx = (REPO_ROOT / "web" / "frontend" / "src" / "pages" / "Settings.tsx").read_text(encoding="utf-8")
    assert 'startsWith("GUARD_")' in tsx, "设置页未分组展示资源与安全边界配置"
