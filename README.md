# AlphaGen Studio（中文版）

<p align="center"><img src="images/logo.jpg" width=275 /></p>

> 用强化学习自动生成数学公式选股因子（公式化 Alpha）。本项目在原版之上改造成**面向单标的 / 横截面的因子挖掘平台**：3 种挖掘方法（RL / GP / LLM）+ 2 种基线（Alpha158+LightGBM / Naive），统一支持 `--mode single|cross` 双口径，并配套前后端分离的可视化看板，零基础也能走完「准备数据 → 配置参数 → 挖掘 → 评估 → 回测」闭环。

代码源自论文 [Generating Synergistic Formulaic Alpha Collections via RL](https://dl.acm.org/doi/10.1145/3580305.3599831)（KDD 2023 ADS）及扩展工作 [HARLA](https://doi.org/10.1007/S11704-025-41061-5)。

- 原版：<https://github.com/ICT-FinD-Lab/alphagen>
- 本 fork（持续改造）：<https://github.com/huyonghao/alphagen>

> **文档分工**：本 README 聚焦上手与常用入口；历次改造决策、性能实测、完整测试清单与逐条 API/参数说明见 [ARCHIVE.md](ARCHIVE.md)。

## 目录

1. [亮点](#1-亮点)
2. [快速开始](#2-快速开始)
3. [数据格式](#3-数据格式)
4. [五种方法](#4-五种方法)
5. [特征与算子](#5-特征与算子)
6. [Web 看板与 API](#6-web-看板与-api)
7. [研究与稳健性](#7-研究与稳健性)
8. [回测、配置与真相源](#8-回测配置与真相源)
9. [依赖](#9-依赖)
10. [测试](#10-测试)
11. [维护约定](#11-维护约定)

## 1. 亮点

| 维度 | 说明 |
|---|---|
| 数据 | CSV / Parquet；单标的时序 + 横截面 long 面板双口径；导入即校验（pandera），脏数据在入口被拦截 |
| 方法 | 3 挖掘（RL / GP / LLM）+ 2 基线（Alpha158+LGBM / Naive），共用评价、目标与 IC 函数 |
| 看板 | React + FastAPI 九页面，由 catalog 动态渲染，参数零硬编码 |
| 性能 | 坐标下降权重求解、纯 torch 秩次、求值缓存、滚动向量化等（实测见 ARCHIVE 第 17 章） |
| 依赖 | Python 3.15 + 最新版官方库（gplearn / openai / sb3-contrib / lightgbm / pandera / scipy），已移除冒牌 qlib |
| 测试 | 后端 400 项 pytest + 前端 67 项 vitest，前后端全覆盖契约守护 |

## 2. 快速开始

### 安装

```bash
cd alphagen
python -m pip install -r requirements.txt
cd web/frontend && pnpm install          # 仅看板 / 前端测试需要
```

环境要求：**Python 3.15+**（依赖均为最新版）、**Node.js 20+**。最小自检：

```bash
PYTHONPATH=. python -m single_asset.smoke_test
```

### 命令行挖掘（任选其一）

```bash
# ① 强化学习（MaskablePPO，推荐）
python -m single_asset.train --data <数据.csv> --target_horizon 5

# ② GP（官方 gplearn） / ③ LLM（无 key 时用内置启发式提案器）
python -m single_asset.all_methods --method gp  --data <数据.csv>
python -m single_asset.all_methods --method llm --data <数据.csv>

# ④ Alpha158 + LightGBM 基线 / ⑤ Naive 买入持有基线
python -m single_asset.alpha158_lgbm --mode single --data <数据.csv>
python -m single_asset.naive_baseline --mode single --data <数据.csv>

# 任一方法切横截面：long 面板 CSV + --mode cross
python -m single_asset.train --mode cross --data <面板.csv>
```

全部参数见 `python -m single_asset.<入口> --help`。

### Web 看板（推荐新人）

```bash
bash web/start.sh            # Linux / macOS；前端 5173，后端 8000，API 文档 /docs
web\start.bat                # Windows 双击即可
```

- 后端地址 <http://localhost:8000>，前端地址 <http://localhost:5173>。
- Windows 脚本自动安装缺失依赖、自动清理 8000 / 5173 端口、缺 Python 时给出提示并停留。若窗口一闪而过，请在 cmd 中执行 `web\start.bat` 查看报错。
- 停止服务：`pkill -f 'uvicorn web.api.main' ; pkill -f 'vite'`。

产物（`*_pool.json`、`alpha158_lgbm_*.json`、`naive_*.json`）默认输出到 `./out/single_asset/`。

## 3. 数据格式

| 口径 | 格式 | 必需列 |
|---|---|---|
| single | 单标的时序 CSV / Parquet，index 为日期 | `open/high/low/close/volume` |
| cross | long 面板 CSV / Parquet，每行一个 `(date, instrument)` | 上述 5 列 + `date` + `instrument` |

可选列：`amount / turnover_rate / adj_close / vwap`（有真实值优先，否则由 OHLCV 派生）。导入时自动校验缺列、非数值、inf/NaN、负价格、行数不足、面板标的不足等，并给出口径推荐（详见 ARCHIVE 第 5 章）。

**真实历史数据治理**（研究与稳健性页 / API）：
- **公司行为复权**：导入拆股、送转、现金分红、配股事件（CSV/JSON 事件表），支持前复权与后复权，按标的分组调整价格与成交量。
- **历史股票池（point-in-time）**：导入含上市日、退市日的历史成分股列表，按日过滤面板并保留退市标的历史区间，避免使用「当前存活标的」造成的幸存者偏差；附带偏差暴露报告。

## 4. 五种方法

| 类别 | 方法 | key | 入口 | 产出 |
|---|---|---|---|---|
| 挖掘 | RL（推荐） | `single_asset_rl` | `single_asset.train` | 新表达式 + 因子池 |
| 挖掘 | GP（官方 gplearn） | `gp` | `all_methods --method gp` | 新表达式 + 因子池 |
| 挖掘 | 纯 LLM 迭代 | `llm_only` | `all_methods --method llm` | 新表达式 + 因子池 |
| 基线 | Alpha158 + LightGBM | `alpha158_lgbm` | `single_asset.alpha158_lgbm` | 预测值、oos_ic、特征重要性（不挖新表达式） |
| 基线 | Naive 买入持有 | `naive` | `single_asset.naive_baseline` | 收益/夏普/回撤（恒定信号，IC=0） |

- **挖掘方法**回答「能否自动找到比手工因子更强的表达式」；**基线**回答「经典手工因子 + 强模型 / 不折腾能做到多好」，是需要超越的 benchmark。
- 五种方法共享同一套评价、入池与 IC 计算，差异仅在候选表达式生成方式；均支持双口径。
- 公平性与移除 DSO / HARLA / 独立 Alpha158 的理由见 ARCHIVE 第 6 章。

## 5. 特征与算子

- **11 个特征**（`FeatureType` 为唯一真相源）：基础 6 个 `OPEN/CLOSE/HIGH/LOW/VOLUME/VWAP`，派生 5 个 `AMOUNT/RETURN/TURNOVER_RATE/ADJ_CLOSE/TR`。派生字段可由 OHLCV 自动补齐，缺列回退；`TR` 无窗口，ATR 由 `Mean/Ema($tr, N)` 组合。
- **44 个算子**（`expression.Operators` = `config` = `catalog` 三处一致）：

| 类别 | 数量 | 成员 |
|---|---|---|
| 一元 | 8 | Abs, Sign, Log, Sqrt, Inverse, Sin, Cos, CSRank |
| 二元 | 8 | Add, Sub, Mul, Div, Pow, Mod, Greater, Less |
| 滚动（含 pair rolling） | 28 | Ref, Mean, Sum, Std, Var, Skew, Kurt, Max, Min, Med, Mad, Rank, ArgMax, ArgMin, Delta, WMA, EMA, Cov, Corr, Beta, Slope, Rsquare, Resi, Quantile20, Quantile80, TSRank, IdxMax, IdxMin |

数值安全（近零置 0、isfinite 掩码、EPS）、向量化与求值缓存等细节见 ARCHIVE 第 10.1、17 章。Alpha158 全 158 因子以表达式预设入库（共 169 条预设），基线仍走 pandas 快内核。

## 6. Web 看板与 API

前端：React + Vite + TypeScript + Tailwind + Recharts；后端：FastAPI + uvicorn。九个页面：总览 `/`、数据 `/data`、表达式实验室 `/expression`、因子挖掘 `/mining`、因子池 `/pool`、回测 `/backtest`、方法对比 `/compare`、设置 `/settings`、研究与稳健性 `/research`。

| 组 | 端点 |
|---|---|
| 目录/状态 | `GET /api/catalog`、`/api/health`、`/api/system/status`、`/api/config` |
| 数据 | `POST /api/data/upload`、`/api/data/validate`、`/api/data/generate`、`/api/data/fuyao/search`、`/api/data/fuyao/fetch`；`GET /api/data/list`、`/api/data/preview` |
| 表达式 | `POST /api/expression/parse`、`/api/expression/evaluate` |
| 训练 | `POST /api/train/start`；`GET /api/train/list`、`/api/train/status/{id}`、`/api/train/log/{id}`；`POST /api/train/stop/{id}` |
| 因子池/回测/对比 | `GET /api/pool/list`、`/api/pool/detail`、`/api/methods/compare`；`POST /api/backtest/run` |
| 稳健性 | `POST /api/robustness/analyze`（PBO + Deflated Sharpe） |
| 市场与撮合 | `GET /api/markets`；`POST /api/markets/validate`、`/api/markets/update`、`/api/markets/reset`、`/api/execution/simulate`、`/api/execution/calibrate` |
| 实验注册表 | `GET /api/experiments`、`/api/experiments/detail`（只读浏览训练产出的 experiment.json） |
| 数据治理 | `POST /api/data/corporate_actions/apply`、`/api/data/universe/apply` |
| 知识库 | `GET /api/knowledge/list`、`/api/knowledge/stats`、`/api/knowledge/export`；`POST /api/knowledge/search`、`/api/knowledge/add`、`/api/knowledge/update/{id}`、`/api/knowledge/import_pool`；`DELETE /api/knowledge/{id}` |
| 异步队列 | `GET /api/queue/status`、`/api/queue/job/{id}`；`POST /api/queue/submit`、`/api/queue/cancel/{id}` |

同花顺 fuyao 行情接入：API Key 仅由前端通过 header / body 传入，不进入 URL、日志、磁盘或回显（详见 ARCHIVE 第 10.2 章）。

## 7. 研究与稳健性

> 覆盖此前补丁未纳入的扩展工作，均在后端提供纯函数模块与 API，并在前端「研究与稳健性」页有真实入口。

| 能力 | 实现 | 说明 |
|---|---|---|
| **回测成本模型** | `web/api/main.py` `backtest_run` | `cost_model=flat` 固定费率（原行为），`cost_model=market` 按所选市场规则逐日计费（佣金/最低佣金/印花税/过户费+滑点），返回 `cost_detail` 明细并在回测页展示 |
| **PBO / DSR** | `single_asset/robustness.py` | 组合对称交叉验证估计回测过拟合概率（PBO）；Deflated Sharpe Ratio 对多重检验做 Sharpe 收缩，支持偏度/峰度修正；回测接口同步返回单策略 DSR |
| **幸存者偏差校正** | `single_asset/universe.py` | point-in-time 历史股票池过滤（保留退市前历史、剔除上市前/退市后记录）；输出覆盖率与偏差暴露报告 |
| **公司行为接入** | `single_asset/corporate_actions.py` | 拆股/送转/现金分红/配股事件表校验与前后复权，支持单标的与 long 面板按标的分组 |
| **撮合与冲击标定** | `single_asset/execution.py` | 平方根冲击模型 `eta*sqrt(p)+gamma*p+alpha` 最小二乘标定（含 R²）；撮合引擎支持限价/市价、参与率部分成交、涨跌停、最小交易单位、费用与冲击成本 |
| **多市场接入** | `single_asset/markets.py` | 中国 A 股（CN）/ 中国香港（HK）/ 美国（US）规则：币种、交易时段、结算制度、涨跌停、交易单位、佣金/最低佣金/印花税/过户费、交易日历；全部字段可由前端修改并经校验后原子落盘（`out/market_rules.json`），撮合与回测市场成本模型实时生效 |
| **因子知识库** | `single_asset/knowledge_base.py` | JSON 原子落盘；分类/标签/来源/指标；全文检索、去重、更新、删除、从因子池批量导入、Markdown 导出 |
| **异步任务队列** | `web/api/task_queue.py` | 优先级队列 + 有界 worker 池 + 容量上限 + 取消；任务持久化，重启时未完成任务标记 interrupted；内置 backtest / robustness / knowledge_export 处理器 |
| **实验追踪** | `GET /api/experiments`、`/api/experiments/detail` | 扫描 out 目录下各方法（RL/GP/LLM/Alpha158+LGBM/Naive）产出的 `experiment.json`，展示状态、参数/数据集/切分指纹、结果与错误；参数中的密钥/令牌字段自动脱敏不落盘；前端「实验追踪」标签页支持状态筛选、关键字与详细 JSON 查看 |
| **前端产品功能** | `web/frontend/src/pages/Research.tsx` | 六标签页：稳健性检验、市场与撮合（含冲击标定）、因子知识库、数据治理（公司行为/股票池）、异步队列、实验追踪；十个参数组（execution/order/calibration/robustness/governance/knowledge/queue/market_validate/experiment/market_rule_fields）全部由 catalog 动态渲染，输出摘要 + 完整 JSON 双展示，标定结果可回填撮合配置；侧边栏「研究与稳健性」入口 |

## 8. 回测、配置与真相源

- **回测**：单标的为「信号 → z-score → tanh 仓位 → 扣双边成本 → 净值」的择时简化回测；横截面为等权组合。指标包含 `total_return/annual_return/max_drawdown/sharpe/win_rate`。各方法在样本外信号上落盘真实 `trade_metrics`（统一纯函数 `single_asset/trade_metrics.py`）；方法对比页的 IC/收益/回撤为示意值，真实值见因子池页。
- **基准**：`POST /api/backtest/run` 返回净值曲线、`logs` 与 `trace`；回测页「基准净值」即 Naive 基线。历史产物缺少 `trade_metrics` 时显示「—」，不做编造。
- **参数真相源**：`web/api/catalog.py` 是参数、算子、特征与预设的结构化真相源，前端据此动态渲染表单；用户参数、密钥与常量由前端维护并随请求传入，后端不通过环境变量读取用户参数、不留隐藏默认值。
- **运行时配置（Settings 可编辑）**：`web/api/config_store.py` 的 `SCHEMA` 统一维护表达式/算子常量与训练任务资源策略（`TASK_MAX_CONCURRENT` 并发上限、`TASK_TIMEOUT_SECONDS` 运行时限、`TASK_LOG_MAX_BYTES` 日志上限、`TASK_RETENTION_DAYS` / `TASK_MAX_HISTORY` 历史保留），保存到 `runtime_config.json` 后即时生效，保存前按 schema 做类型与范围校验（非法配置 400 且不污染已存配置）；部署级 `ALPHAGEN_*` 环境变量仅作显式覆盖。
- **设计总纲（最高优先级）**：后端**所有参数、变量与输出**必须在前端展示与维护——请求字段、算法开关、默认值、枚举、引擎内部配置、响应每个字段都要有可见、可调、可消费的前端入口；关键结果附完整 JSON 视图兜底，前端可回填/编辑/取消/刷新形成闭环。守护测试见 `tests/test_coverage_contract.py`。
- **各页面输出与参数覆盖**：挖掘页捕获并展示子进程 `[RESULT_JSON]` 完整结果与任务全量字段；表达式实验室的评价参数（预测周期/IC 周期/回看天数/评价截止日）由 `catalog.evaluate_params` 动态渲染并附完整输出 JSON；因子池页展示 `trade_metrics` 全部指标；数据页完整展示校验报告全部统计项；设置页展示系统状态全量字段。
- **全局配置**：`GET/POST /api/config`、`POST /api/config/reset`。

## 9. 依赖

| 用途 | 库 |
|---|---|
| RL / 动作掩码 | `sb3_contrib.MaskablePPO` + `gymnasium` |
| 策略网络 | PyTorch `nn.LSTM` / `nn.TransformerEncoder` + SB3 `BaseFeaturesExtractor` |
| 因子池求解 | 坐标下降（凸目标）+ `np.linalg.lstsq`；ICIR 用 `torch.optim.Adam` |
| GP | `gplearn==0.4.3` |
| LLM | `openai==3.69.1`（任意 OpenAI-compatible 端点） |
| 基线 | `lightgbm==4.7.0` |
| 统计基准 | `scipy==1.18.1`（主链路已向量化，scipy 仅用于单测交叉验证） |
| 数据校验 | `pandera==0.36.0` |

完整版本锁定见 `requirements.txt`；依赖演进与替换清单见 ARCHIVE 第 12 章。

## 10. 测试

```bash
python -m pytest tests/ -q                 # 后端 400 项
cd web/frontend && pnpm test               # 前端 67 项（vitest）
cd web/frontend && pnpm run build          # 前端构建
```

覆盖：数据校验边界、四算法官方库链路、IC/ICIR、性能优化数值等价、算子/特征扩展、日志、fuyao、方法分类、Naive/收益回撤落盘、稳健性检验、公司行为/股票池、市场与撮合、知识库、异步队列、实验注册表、前后端全覆盖契约。逐条清单与守护点见 ARCHIVE 第 16 章；`pytest.ini` 已隔离环境中损坏的第三方插件。

## 11. 维护约定

1. **调整即同步**：新增 / 删除文件、修改签名、增减参数、变更 API / 依赖 / 目录时，必须在同一次提交中同步更新 README（重大变更同时归档到 ARCHIVE.md）。
2. **增项即登记 / 删项即清理**：新增或删除方法、算子、页面、参数、产物时同步更新对应章节，不留死链。
3. **后端所有参数/变量/输出前端展示与维护**：这是最高优先级设计要求；后端请求字段、算法开关、常量、引擎内部配置、响应每个字段必须有前端控件或展示入口并可真实消费，由 `test_coverage_contract.py` 守护。
4. **前后端必须有单测**：非法数据、错误参数、链路断裂须在入口被自动化测试发现。
5. **参数与常量唯一真相源在前端**：密钥只进请求头 / 请求体，后端不读环境变量取用户参数、不留隐藏默认值。

以上约定固化于 [AGENTS.md](AGENTS.md)。

---

## 引用与致谢

原始论文与 HARLA 见文首链接。第三方库均按其官方许可证使用；源码精简过程与排查报告见 [ARCHIVE.md](ARCHIVE.md) 及 `docs/` 目录。
