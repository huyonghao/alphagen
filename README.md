# AlphaGen Studio

<p align="center"><img src="images/logo.jpg" width=240 /></p>

面向单标的与横截面的公式化因子挖掘平台：3 种挖掘方法（RL / GP / LLM）+ 2 种基线（Alpha158+LightGBM / Naive），统一 `--mode single|cross` 双口径，配套 FastAPI + React 可视化看板，覆盖「数据 → 配置 → 挖掘 → 评估 → 回测」全流程。

代码源自 [Generating Synergistic Formulaic Alpha Collections via RL](https://dl.acm.org/doi/10.1145/3580305.3599831)（KDD 2023）与 [HARLA](https://doi.org/10.1007/S11704-025-41061-5)。
上游：<https://github.com/ICT-FinD-Lab/alphagen> · 本 fork：<https://github.com/huyonghao/alphagen>

> **新手说明书：[AlphaGen 新手完全指南](docs/AlphaGen新手完全指南.html)** —— 覆盖全部 9 个页面的每个控件「显示什么、怎么用、什么原理」；看板右上角 **?** 帮助弹窗底部可直接打开。
>
> 详细改造记录、性能实测与完整 API/参数说明见 [ARCHIVE.md](ARCHIVE.md)。

## 快速开始

环境：**Python 3.11+**、**Node.js 20+**（仅看板需要）。Python 3.12+ 会用最新版 numpy 2.5.x / scipy 1.18.x；Python 3.11 自动回退到镜像可用的 numpy 2.4.6 / scipy 1.17.1。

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

前端交互：`⌘K / Ctrl+K` 命令面板可搜索页面/算子/字段/示例并直接带入表达式页；右上角铃铛查看训练任务动态；表单草稿（挖掘参数、表达式、回测配置、知识库标签页）自动保存；危险操作二次确认，操作结果以 Toast 反馈；`⌘/Ctrl+Enter` 快速运行评估与回测、`⌘/Ctrl+S` 保存全局配置；JSON 输出支持一键复制；页面级错误边界与加载/重试状态避免白屏；研究页按标签懒加载；API 请求统一 30 秒超时（重计算 60 秒、上传 120 秒）并对非 JSON 响应给出可读错误。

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
| 实验追踪 | `single_asset/experiment_registry.py` | 各方法产出 `experiment.json`；参数/数据指纹；密钥字段脱敏、路径只记录逻辑名 |
| 回测成本模型 | `web/api/main.py` | `flat` 固定费率 / `market` 按市场规则逐日计费，返回 `cost_detail`；信号因果标准化 + 可配置滞后 |

## Web API 摘要

- 目录/状态：`GET /api/catalog`、`/api/health`、`/api/system/status`、`/api/config`
- 数据：`POST /api/data/upload|validate|generate`、`/api/data/fuyao/search|fetch`、`/api/data/corporate_actions/apply`、`/api/data/universe/apply`；`GET /api/data/list|preview`
- 表达式/训练：`POST /api/expression/parse|evaluate`、`/api/train/start|stop/{id}`；`GET /api/train/list|status/{id}|log/{id}`
- 因子池/回测/对比：`GET /api/pool/list|detail`、`/api/methods/compare`；`POST /api/backtest/run`
- 研究扩展：`POST /api/robustness/analyze`；`GET /api/markets`；`POST /api/markets/validate|update|reset`；`POST /api/execution/simulate|calibrate`
- 知识库/队列/实验：`/api/knowledge/*`；`/api/queue/status|submit|job/{id}|cancel/{id}`；`GET /api/experiments`、`/api/experiments/detail`

同花顺 fuyao API Key 仅由前端随请求头/请求体传入，不进入 URL、日志、磁盘或回显。

fuyao 行情覆盖（`/api/data/fuyao/fetch`，参数全部由 catalog 驱动前端展示）：资产类型支持 A 股 `a-share`、A 股/同花顺指数 `a-share-index`、场内 ETF `fund-etf`、场内 LOF `fund-lof`（快照）、期货 `futures` / 商品指数 `futures-commodity-index`、期权 `options`；模式支持历史 K 线 `history`（A 股 1d/1w/1mo，指数/ETF 1d 最长 5 年，期货/期权日线可留空日期取最近 100 根）、批量面板 `batch`（最多 10 个代码，输出 `instrument` 列）、行情快照 `snapshot`（A 股/指数/ETF/LOF）、分时 `intraday`（期货/期权当日分时，`session` 可选盘前/盘中/盘后）。标的检索支持 `exchange` 与 `asset_type` 过滤；返回统一映射为平台 OHLCV（含 `amount/vwap`，期货/期权含 `open_interest`，分时单点 OHLC）。

## 公网部署

1. **必须注入访问密钥**：设置 `ALPHAGEN_API_KEY` 后所有 `/api/*`（除 `/api/health`）要求 `X-API-Key` 或 Bearer；用户在设置页填写同一密钥（仅存 `sessionStorage`）。未设置时 API 无鉴权，仅适合本机开发。
2. **反向代理与 CORS**：`ALPHAGEN_CORS_ORIGINS` 显式列出前端来源（逗号分隔，默认仅本机 5173）。
3. **限流与配额**：请求体上限、表达式上限、存储配额与写操作限流均已在设置页「资源与安全边界」分组中可视化维护（真相源为 `out/runtime_config.json`）；需要容器级强制时可用 `ALPHAGEN_MAX_BODY_BYTES`（默认 16MB，超限 413）、`ALPHAGEN_MAX_EXPRESSION_CHARS`、`ALPHAGEN_MAX_UPLOAD_STORAGE_MB` 与 `ALPHAGEN_RATE_LIMIT_PER_MIN` 显式覆盖前端值。静态响应统一带 `nosniff/DENY/no-referrer` 安全头，`index.html` 不缓存、`/assets` 哈希资源长缓存。
4. **计算与调试**：`ALPHAGEN_MAX_COMPUTE_CONCURRENCY` 覆盖运行时配置的重计算并发；错误 traceback 默认只写服务端日志，设置 `ALPHAGEN_DEBUG=1` 才随响应返回。
5. **持久化目录**：运行时配置、市场规则、知识库、队列与任务产物均位于 `out/` 或受控数据目录，备份该目录即可保留状态。

## 配置与设计约定

- **参数唯一真相源**：`web/api/catalog.py` 描述全部参数、算子、特征与预设，前端据此动态渲染表单（`components/ParamControls.tsx`），页面不硬编码默认值。
- **全量暴露（最高优先级）**：后端所有参数、变量与输出都必须在前端可展示、可调、可维护；关键结果附完整 JSON 兜底。由 `tests/test_coverage_contract.py` 守护。
- **数据真实性（最高优先级）**：所有展示给用户的数据必须为真实计算或真实落盘产物，禁止示意、合成、示例或虚构值。IC / RankIC / 收益 / 回撤 / 净值曲线一律来自真实产物，无产物时显示「—」或空状态；方法对比由真实实验清单聚合；稳健性检验与异步队列只接受用户粘贴的真实收益序列，不再提供示例收益自动填充或内置 demo 池（合成输入用的 `__demo` OHLCV 数据文件是用户主动选择的真实生成文件，仅作功能输入，不是性能结论）。由 `tests/test_pool_baseline_visibility.py` 与前端 Compare/Overview/Research 测试守护。
- **运行时配置**：`web/api/config_store.py` 统一维护表达式常量、重计算并发、训练任务资源策略（重计算并发、队列保留、训练并发/超时/日志上限/任务保留）与资源/安全边界（请求体/表达式/存储/限流），保存到 `out/runtime_config.json`（原子写、部分更新与既有值合并），`/api/config` 保存前做类型/范围/算子名单校验；部署级 `ALPHAGEN_*` 环境变量可显式覆盖，且因内部注入名统一为 `AG_*` 而不会反向覆盖容器配置。
- **错误呈现与表单校验**：`api.ts` 统一解析 FastAPI 错误体（字符串 detail、校验报告对象、422 字段校验数组），错误信息可读且校验报告结构化透传；设置页保存前校验数字非空/有限值/整数/范围与列表数字格式，阻止 NaN/空值提交。
- **密钥与访问控制**：用户参数与密钥由前端随请求传入，后端不读环境变量取用户参数；实验清单、任务持久化与任务查询统一脱敏 `api_key/secret/password/token` 字段。设置 `ALPHAGEN_API_KEY` 环境变量后所有 `/api/*`（除 `/api/health`）要求 `X-API-Key` 或 Bearer；Settings 页可填写当前会话密钥（仅存 `sessionStorage`）。
- **路径与并发安全**：数据、因子池、实验记录、训练输出目录均做目录白名单校验；接口、任务命令与实验清单均把服务器绝对路径收敛为逻辑/相对路径。表达式评价、回测、稳健性、撮合模拟、数据校验/预览/治理/生成等重计算接口统一受 `COMPUTE_MAX_CONCURRENT`（默认 2）闸门保护，HTTP 请求饱和时返回 429，队列任务可等待最多 30 秒名额；只读数据按 mtime 做 LRU 缓存。
- **输入与资源边界**：fuyao 上游响应分块读取并限制 16MB 上限（`fuyao.MAX_RESPONSE_BYTES`，防超大响应 OOM）；Web 表达式默认 2000 字符安全上限（`ALPHAGEN_MAX_EXPRESSION_CHARS`），`OPERATORS` 配置同时作为 Web 表达式解析/评价的算子白名单；上传单文件 50MB 且与生成/治理/fuyao 下载共享目录总配额 `ALPHAGEN_MAX_UPLOAD_STORAGE_MB`（默认 1024MB）限制，所有数据落盘统一唯一临时名 + 原子替换；数据列表与路径解析过滤隐藏文件及 `__uploading__*` 临时文件；JSON 请求体上限 `ALPHAGEN_MAX_BODY_BYTES`（默认 16MB）；预览 `rows` 与队列 `limit` 有界；写操作可按来源限流（`ALPHAGEN_RATE_LIMIT_PER_MIN`，默认关闭）。
- **参数服务端校验**：回测 `params` 与撮合 `config` 在服务端用 catalog 声明（单一事实源）做 type/min/max/枚举校验与强转，防止绕过前端滑块直接调 API 注入极值；未知键向后兼容忽略。算子白名单/表达式长度仍按既有 400 口径返回。
- **错误与任务健壮性**：训练任务失败摘要在对外快照与落盘 JSON 中统一脱敏（子进程 stderr 的绝对路径不进入接口/磁盘）；撮合冲击标定对畸形输入统一返回 400 而非 500；前端轮询（任务/详情列表）在页面隐藏时暂停、重新可见时补刷，减少公网多标签空跑请求。
- **并发存储**：知识库使用进程内单例 + 唯一临时文件原子写；市场规则覆盖表加锁并在写盘失败时回滚内存；队列大结果落盘只保留摘要（内存保留完整值），任务错误默认脱敏（无堆栈/绝对路径，`ALPHAGEN_DEBUG=1` 才附带堆栈），队列稳健性任务复用 HTTP 请求模型校验；实验清单按文件指纹缓存扫描结果；列表接口均有 limit 上限且训练任务摘要不含 `result`。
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
  src/pages/         9 个页面（Research.tsx 壳 + pages/research/ 6 个标签子组件）
  src/lib/api.ts     统一 API 客户端（会话级 API Key、超时与错误解析）
tests/               后端 pytest（含前后端覆盖契约测试）
.github/workflows/   CI（后端 pytest + 前端 vitest/typecheck/build）
```

## 依赖

Python 3.11+ 与可作最新版官方库：`torch 2.15`、`stable_baselines3/sb3-contrib 2.9`、`gymnasium 1.4`、`gplearn 0.4.3`、`openai 3.69`、`lightgbm 4.7`、`pandera 0.36`、`pandas 3.1`、`fastapi 0.168`、`uvicorn 0.57`、`pydantic 2.14` 精确锁定；`numpy`/`scipy` 用下限约束（`>=2.4.6` / `>=1.17.1`），pip 按 Python 版本选可装的最新版（3.12+ 得 2.5.x/1.18.x，3.11 得 2.4.6/1.17.1），避免钉死最新版导致低版本 Python 干净环境重装失败。完整清单见 `requirements.txt`。

## 测试

```bash
PYTHONPATH=. python -m pytest tests/ -q      # 后端 462 项
cd web/frontend && pnpm test                 # 前端 104 项（vitest，19 个测试文件）
cd web/frontend && pnpm run typecheck        # 仅类型检查（tsc -b）
cd web/frontend && pnpm run build            # 类型检查 + 生产构建
```

覆盖数据校验边界、四算法官方库链路、IC/ICIR、性能等价性、日志、fuyao 多资产行情（股票/指数/ETF/期货/期权 × 历史/快照/分时/批量）、稳健性、数据治理、市场与撮合、知识库、异步队列、实验注册表、并发存储与限流/配额边界、路径与密钥脱敏、表达式白名单及前后端覆盖契约；`pytest.ini` 已隔离环境中损坏的第三方插件。

## 维护约定

1. 调整即同步：文件、签名、参数、API、依赖或目录变化时，同次提交更新 README（重大变更归档 ARCHIVE.md）。
2. 增项即登记 / 删项即清理：方法、算子、页面、参数、产物同步更新。
3. 后端所有参数/变量/输出必须在前端展示与维护，由契约测试守护。
4. 非法数据、错误参数、链路断裂必须有自动化测试。

以上约定固化于 [AGENTS.md](AGENTS.md)。第三方库均按其官方许可证使用。
