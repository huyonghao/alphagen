# AlphaGen Studio

<p align="center"><img src="images/logo.jpg" width=240 /></p>

面向单标的与横截面的公式化因子挖掘平台：3 种挖掘方法（RL / GP / LLM）+ 2 种基线（Alpha158+LightGBM / Naive），统一 `--mode single|cross` 双口径，配套 FastAPI + React 可视化看板，覆盖「数据 → 配置 → 挖掘 → 评估 → 回测」全流程。

代码源自 [Generating Synergistic Formulaic Alpha Collections via RL](https://dl.acm.org/doi/10.1145/3580305.3599831)（KDD 2023）与 [HARLA](https://doi.org/10.1007/S11704-025-41061-5)。
上游：<https://github.com/ICT-FinD-Lab/alphagen> · 本 fork：<https://github.com/huyonghao/alphagen>

> 详细改造记录、性能实测与完整 API/参数说明见 [ARCHIVE.md](ARCHIVE.md)。

## 快速开始

环境：**Python 3.15+**、**Node.js 20+**（仅看板需要）。

```bash
python -m pip install -r requirements.txt
cd web/frontend && pnpm install && cd ../..

PYTHONPATH=. python -m single_asset.smoke_test     # 最小自检
```

命令行入口（参数见各入口 `--help`）：

```bash
python -m single_asset.train --data <数据.csv> --target_horizon 5          # RL（MaskablePPO）
python -m single_asset.all_methods --method gp  --data <数据.csv>          # GP（gplearn）
python -m single_asset.all_methods --method llm --data <数据.csv>          # LLM（无 key 用启发式）
python -m single_asset.alpha158_lgbm --mode single --data <数据.csv>       # 强监督基线
python -m single_asset.naive_baseline --mode single --data <数据.csv>      # 买入持有基线
python -m single_asset.train --mode cross --data <面板.csv>                # 横截面口径
```

Web 看板：

```bash
bash web/start.sh          # Linux/macOS；前端 http://localhost:5173，后端 http://localhost:8000
web\start.bat              # Windows
```

产物默认写入 `./out/single_asset/`。看板共 9 页：总览、数据、表达式实验室、因子挖掘、因子池、回测、方法对比、设置、研究与稳健性（`/research`）。

前端交互：`⌘K / Ctrl+K` 命令面板可搜索页面/算子/字段/示例并直接带入表达式页；右上角铃铛查看训练任务动态；表单草稿（挖掘参数、表达式、回测配置、知识库标签页）自动保存；危险操作二次确认，操作结果以 Toast 反馈；`⌘/Ctrl+Enter` 快速运行评估与回测、`⌘/Ctrl+S` 保存全局配置；JSON 输出支持一键复制；页面级错误边界与加载/重试状态避免白屏。

## 数据格式

| 口径 | 格式 | 必需列 |
|---|---|---|
| single | 单标的 CSV / Parquet，日期为 index | `open/high/low/close/volume` |
| cross | long 面板 CSV / Parquet | 上述 5 列 + `date` + `instrument` |

可选 `amount / turnover_rate / adj_close / vwap`（有真实值优先，否则由 OHLCV 派生）。导入时自动校验缺列、非数值、inf/NaN、负价格、行数/标的数并给出口径推荐；脏数据在入口被拒绝。

## 方法、特征与算子

| 类别 | 方法 | key | 入口 |
|---|---|---|---|
| 挖掘 | RL（推荐） | `single_asset_rl` | `single_asset.train` |
| 挖掘 | GP | `gp` | `all_methods --method gp` |
| 挖掘 | 纯 LLM | `llm_only` | `all_methods --method llm` |
| 基线 | Alpha158 + LightGBM | `alpha158_lgbm` | `single_asset.alpha158_lgbm` |
| 基线 | Naive 买入持有 | `naive` | `single_asset.naive_baseline` |

五种方法共享同一套评价、入池与 IC 函数；挖掘方法产出新表达式与因子池，基线提供对照基准。

- **11 个特征**（`FeatureType` 为唯一真相源）：`OPEN/CLOSE/HIGH/LOW/VOLUME/VWAP` + 派生 `AMOUNT/RETURN/TURNOVER_RATE/ADJ_CLOSE/TR`。
- **44 个算子**：一元 8、二元 8、滚动 28（含 pair rolling），`expression.Operators` / `config` / `catalog` 三处一致；Alpha158 全量因子以表达式预设入库。

## 研究与稳健性

扩展能力均在后端有纯函数模块与 API，并在「研究与稳健性」页提供前端入口：

| 能力 | 模块 | 要点 |
|---|---|---|
| PBO / DSR | `single_asset/robustness.py` | CSCV 过拟合概率 + Deflated Sharpe（偏度/峰度修正） |
| 历史股票池 | `single_asset/universe.py` | point-in-time 过滤，保留退市前区间，输出偏差报告 |
| 公司行为 | `single_asset/corporate_actions.py` | 拆股/送转/分红/配股，前后复权，支持面板分组 |
| 撮合与冲击 | `single_asset/execution.py` | 平方根冲击标定（含 R²）；限价/市价、部分成交、涨跌停、整手、费用 |
| 多市场规则 | `single_asset/markets.py` | CN/HK/US 费率、时段、结算、涨跌停、节假日；前端可编辑并落盘 |
| 因子知识库 | `single_asset/knowledge_base.py` | JSON 落盘；检索/去重/更新/删除/池导入/Markdown 导出 |
| 异步队列 | `web/api/task_queue.py` | 优先级 + 有界 worker + 取消 + 持久化 + 重启中断标记 |
| 实验追踪 | `single_asset/experiment_registry.py` | 各方法产出 `experiment.json`；参数/数据指纹；密钥字段自动脱敏 |
| 回测成本模型 | `web/api/main.py` | `flat` 固定费率 / `market` 按市场规则逐日计费，返回 `cost_detail`；信号因果标准化 + 可配置滞后 |

## Web API 摘要

- 目录/状态：`GET /api/catalog`、`/api/health`、`/api/system/status`、`/api/config`
- 数据：`POST /api/data/upload|validate|generate`、`/api/data/fuyao/search|fetch`、`/api/data/corporate_actions/apply`、`/api/data/universe/apply`；`GET /api/data/list|preview`
- 表达式/训练：`POST /api/expression/parse|evaluate`、`/api/train/start|stop/{id}`；`GET /api/train/list|status/{id}|log/{id}`
- 因子池/回测/对比：`GET /api/pool/list|detail`、`/api/methods/compare`；`POST /api/backtest/run`
- 研究扩展：`POST /api/robustness/analyze`；`GET /api/markets`；`POST /api/markets/validate|update|reset`；`POST /api/execution/simulate|calibrate`
- 知识库/队列/实验：`/api/knowledge/*`；`/api/queue/status|submit|job/{id}|cancel/{id}`；`GET /api/experiments`、`/api/experiments/detail`

同花顺 fuyao API Key 仅由前端随请求头/请求体传入，不进入 URL、日志、磁盘或回显。

## 配置与设计约定

- **参数唯一真相源**：`web/api/catalog.py` 描述全部参数、算子、特征与预设，前端据此动态渲染表单（`components/ParamControls.tsx`），页面不硬编码默认值。
- **全量暴露（最高优先级）**：后端所有参数、变量与输出都必须在前端可展示、可调、可维护；关键结果附完整 JSON 兜底。由 `tests/test_coverage_contract.py` 守护。
- **运行时配置**：`web/api/config_store.py` 统一维护表达式常量、重计算并发与训练任务资源策略（重计算并发、队列保留、训练并发/超时/日志上限/任务保留），保存到 `out/runtime_config.json`（原子写、部分更新与既有值合并），`/api/config` 保存前做类型/范围/算子名单校验；部署级 `ALPHAGEN_*` 环境变量可显式覆盖。
- **密钥与访问控制**：用户参数与密钥由前端随请求传入，后端不读环境变量取用户参数；实验清单、任务持久化与任务查询统一脱敏 `api_key/secret/password/token` 字段。设置 `ALPHAGEN_API_KEY` 环境变量后所有 `/api/*`（除 `/api/health`）要求 `X-API-Key` 或 Bearer；Settings 页可填写当前会话密钥（仅存 `sessionStorage`）。
- **路径与并发安全**：数据、因子池、实验记录、训练输出目录均做目录白名单校验，接口不返回服务器绝对路径；表达式评价与回测受 `COMPUTE_MAX_CONCURRENT`（默认 2）闸门保护，饱和时返回 429。
- **回测口径**：单标的为信号 → **因果**标准化（expanding/rolling 仅用历史统计量）→ 可选信号滞后（默认 1 日）→ tanh 仓位 → 双边成本 → 净值的简化回测；`signal_meta` 随响应返回口径声明；横截面为等权组合。`trade_metrics` 由 `single_asset/trade_metrics.py` 统一计算，无真实值时显示「—」不编造。

## 目录结构

```
alphagen/            原始 RL 引擎（表达式、因子池、RL 环境与策略）
single_asset/        单标的/横截面数据、评价、训练入口、基线与研究扩展模块
web/api/             FastAPI 后端
  main.py            路由与服务编排
  schemas.py         请求体模型与字段约束
  paths.py           路径常量、数据路径白名单与写盘工具
  training.py        训练命令构建、任务状态/日志/超时/持久化
  catalog.py         前端渲染用能力目录（唯一真相源）
  config_store.py    运行时配置 schema 与校验
  task_queue.py      持久化异步任务队列
  fuyao.py / runlog.py
web/frontend/        React + Vite + TS + Tailwind 看板
  src/components/ParamControls.tsx   catalog 驱动的参数控件与 JSON 输出组件
  src/pages/         9 个页面
tests/               后端 pytest（含前后端覆盖契约测试）
```

## 依赖

Python 3.15+ 与最新版官方库：`torch 2.15`、`stable_baselines3/sb3-contrib 2.9`、`gymnasium 1.4`、`gplearn 0.4.3`、`openai 3.69`、`lightgbm 4.7`、`pandera 0.36`、`scipy 1.18`、`numpy 2.5`、`pandas 3.1`、`fastapi 0.168`、`uvicorn 0.57`、`pydantic 2.14`。完整锁定见 `requirements.txt`。

## 测试

```bash
PYTHONPATH=. python -m pytest tests/ -q      # 后端 411 项
cd web/frontend && pnpm test                 # 前端 93 项（vitest）
cd web/frontend && pnpm run build            # 类型检查 + 构建
```

覆盖数据校验边界、四算法官方库链路、IC/ICIR、性能等价性、日志、fuyao、稳健性、数据治理、市场与撮合、知识库、异步队列、实验注册表及前后端覆盖契约；`pytest.ini` 已隔离环境中损坏的第三方插件。

## 维护约定

1. 调整即同步：文件、签名、参数、API、依赖或目录变化时，同次提交更新 README（重大变更归档 ARCHIVE.md）。
2. 增项即登记 / 删项即清理：方法、算子、页面、参数、产物同步更新。
3. 后端所有参数/变量/输出必须在前端展示与维护，由契约测试守护。
4. 非法数据、错误参数、链路断裂必须有自动化测试。

以上约定固化于 [AGENTS.md](AGENTS.md)。第三方库均按其官方许可证使用。
