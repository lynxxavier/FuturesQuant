# FuturesQuant

面向中国全市场商品与金融期货的 **双模型协同 LLM 多因子挖掘、严谨统计验证与掘金真实合约回测系统**。基于 [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha)（MIT License）针对期货市场特性深度改造。

## 为什么采用「双模型协同」？

全流程只用一个大模型做期货因子挖掘通常有两个痛点：
- **全程用强模型**：每轮生成、变异、交叉、整理反馈全靠旗舰模型，Token 成本高、耗时长；
- **全程用快/便宜模型**：容易在简单动量与均线变体里打转，缺少经济学主线，也容易对着单次高 IC 强行编造理由。

FuturesQuant 将投研拆成 **「强模型（研究主管） + 执行模型（公式翻译器） + 确定性程序（统计裁判）」** 三层协同架构，把大模型最擅长的推理、翻译与程序最擅长的严谨统计彻底分工：

```mermaid
flowchart TD
    S["强模型 · 研究主管（立项）<br/>基于可用期货字段与经典因子族规划 4 条互补方向"] --> W1["执行模型 · 快模型（第 1 轮生成）<br/>将假设翻译为公式模板 + 参数网格"]
    W1 --> P1["确定性程序（展开 / 训练 / 诊断 / 硬门槛）<br/>AST 校验 · Qlib 滚动验证 · 多维诊断 · 正交增量 · 多重检验折扣"]
    P1 --> M["强模型 · 研究主管（中期审查）<br/>读分年/分板块/换月/换手/增量诊断，下达 CONTINUE / REDIRECT / STOP"]
    M -->|CONTINUE / REDIRECT| W2["执行模型 · 快模型（第 2 轮变异与交叉）<br/>按纠偏指令深化有苗头方向"]
    W2 --> P2["确定性程序（硬门槛筛选 + 掘金验证期同步）<br/>达标候选自动同步至掘金指定策略（验证期）"]
    P2 --> F["强模型 · 研究主管（终审）<br/>仅可从通过硬门槛的候选中 ACCEPT / REJECT"]
    F -->|ACCEPT 冻结| G["独立封存测试回测（到期后手动发起 --gm-backtest）"]
```

### 三方职责边界

| 角色 | 接入方式 | 负责什么 | 明确不负责 |
|---|---|---|---|
| **强模型（研究主管）** | OpenAI 兼容 / Responses API / 本地 Agent 协作 | ① **立项**：结合当前快照实际可用字段过滤后的经典期货因子族，提出多条机制互补假设与证伪条件<br/>② **中期审查**：阅读完整开发集诊断（分年/分板块稳定性、1/5/10/20 日开盘到开盘 IC 衰减、扣费夏普、换月日占比、正交增量 IC）并纠偏方向<br/>③ **终审**：仅从通过硬门槛的候选中评估经济逻辑与库内多样性并拍板 | 不手写大量试错表达式；**不能绕过统计硬门槛**；全程隔离封存测试集 |
| **执行模型（快模型）** | WorkBuddy 或任意高性价比 OpenAI 兼容模型（如 DeepSeek Flash） | 按研究计划与中期纠偏约束，将思路翻译为**「公式模板 + 参数范围」**，并承担演化中的变异、交叉与开发集证据整理 | 不决定研究大方向与终审入库；不无限制自由刷参数 |
| **确定性程序** | Python + Qlib / LightGBM + 掘金 SDK | 模板定量展开（单模板上限防多重检验爆炸）、AST 语法与防未来函数校验、21 日扩展窗口训练、全维诊断、**硬统计门槛**、达标因子验证期自动同步掘金回测、断点续跑与 Token 预算控制 | — |

### 双模型预算、审计与断点续跑
- **极低的强模型调用开销**：默认广而浅配置（`directions: 4`、`rounds: 2`、`review_after_round: 1`、`candidates_per_round: 6`）下，强模型固定仅需 **3 次调用**（立项 + 中期审查 + 终审），大量候选生成与变异交由高性价比执行模型完成（默认上限 36 次）。
- **独立配额与实时监控**：强模型与执行模型各自独立设置 Token / 调用预算，研究台提供 **强模型 Token 统计面板** 与 **实时挖掘进程追踪**。
- **防篡改断点续跑**：任意轮次因网络或配额暂停后，可通过 `--resume-from <运行ID>` 或界面一键续跑，校验历史摘要无篡改后自动复用已完成调用与结果，不重复计费。

---

## 核心特性

- **期货专用数据与无未来函数底座**
  - 支持上期所（SHFE）、上期能源（INE）、大商所（DCE）、郑商所（CZCE）、广期所（GFEX）、中金所（CFFEX）全市场日线合约与 Point-in-Time 规则映射。
  - 内置 **26 个期货核心字段**：换月复权连续价（`$adj_open/high/low/close/settlement`）、全合约总持仓/成交量（`$total_product_oi`、`$dominant_oi_share`）、期限结构全曲线（`$term_structure`、`$curve_slope`、`$curve_curvature`、`$basis_momentum`、`$days_to_expiry`）、4 条产业链换月复权利润（`$chain_margin`），并支持同步交易所全历史**仓单基本面**（按 `available_at <= decision_at` 严格向后对齐，自动过滤覆盖率低于 30% 的稀疏字段）。
- **严格统计硬门槛与防泄漏机制**
  - **三段式隔离**（训练 / 21 日扩展窗口验证 / 封存测试集 + SQLite 审计锁），测试期在到期并独立审批前绝不解封。
  - **程序硬门槛**：Newey-West 自相关修正 t 值、全局历史累计试验次数的多重检验折扣 $\sqrt{2\ln N}$、基准/动量/展期/历史因子库正交增量 IC、最高相关性上限（$\le 0.80$）、换月日收益占比检查与板块广度要求；正式模式下缺失关键诊断默认 fail-closed。
- **按持有期对齐的掘金真实合约回测**
  - 掘金回测自动按因子预测周期 `label_horizon_days`（1 / 5 / 10 / 20 日）定期再平衡，非调仓日保持持仓并在主力换月或临近交割时自动移仓。
  - 通过硬门槛 / 终审入选的因子自动同步**验证期完整回测**至掘金客户端指定策略下（不触碰封存测试集），并可在研究台因子库一键补同步。
- **可视化研究台**
  - React + Vite + FastAPI 构建，包含数据配置与内容巡检、时间滑块划分、挖掘进程与 Token 监控、AST 去重因子库（换月风险/相关性审计/一键同步掘金）及回测报告。

---

## 快速开始（Windows / Python 3.12）

1. **安装依赖**

```powershell
uv venv --python 3.12 .venv
$py = '.\.venv\Scripts\python.exe'
uv pip install --python $py -r requirements/futures.txt
uv pip install --python $py pytest httpx -r frontend-v2/backend/requirements.txt

cd frontend-v2
npm install
```

2. **配置本地凭据**

复制 `.env.example` 为 `.env` 并填写强模型、执行模型与掘金配置，或在 Windows 凭据管理器中创建 `FuturesQuant/GM`（用户名填 `GM_STRATEGY_ID`，密码填 `GM_TOKEN`）。

> 本仓库**不包含任何行情、仓单、因子库或密钥文件**。运行前需登录本机掘金量化终端（GM3），通过研究台「数据配置」同步全市场日线快照与基本面数据。

3. **启动研究台或命令行**

```powershell
# 启动后端（127.0.0.1:8000）
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe frontend-v2/backend/app.py

# 另开终端启动前端（127.0.0.1:3000）
cd frontend-v2
npm run dev
```

命令行示例：

```powershell
# 仅运行开发/验证集诊断（不调用大模型）
.\.venv\Scripts\python.exe -m quantaalpha.futures -c configs/futures.formal.yaml --research --horizon 5

# 启动双模型协同挖掘
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <你的快照futures.yaml> --agent

# 同步全历史交易所仓单基本面
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <你的快照futures.yaml> --gm-fundamentals

# 将已挖掘候选同步验证期完整回测至掘金量化
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <你的快照futures.yaml> --gm-val-sync --winner-run <运行ID>
```

## 默认正式研究时间划分

| 阶段 | 默认日历区间 | 说明 |
|---|---|---|
| 预热期 | `2017-01-01` 起 | 仅用于滚动指标预热，不计入训练样本 |
| 训练集 | `2018-01-01 ~ 2022-12-31` | 全市场统一时间边界，默认 5 日波动率标准化标签 |
| 验证集 | `2023-01-01 ~ 2026-04-30` | 21 日扩展窗口滚动验证、硬门槛筛选、强模型审查与验证期掘金同步 |
| 封存测试集 | `2026-05-01 ~ 2027-04-30` | 严格封存，到期并补齐行情后独立发起 `--gm-backtest` |

## 测试

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -q
```

## 文档

- [数据格式与合约选择](docs/futures_data_preparation.md)
- [因子、标签与组合](docs/futures_research.md)
- [撮合、Agent、Web 与归档](docs/futures_execution.md)
- [English README](README_EN.md)

## 开源协议与致谢

- 本项目基于 [MIT License](LICENSE) 开源。
- 核心演化与因子工程框架衍生自 [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha)（MIT License，[论文 arXiv:2602.07085](https://arxiv.org/abs/2602.07085)）。
- 可选本地模型管理页面兼容 [WorkBuddy Manager](https://github.com/ithtelab/workbuddy-manager)（MIT License，独立安装，未打包在本仓库中）。
- 行情同步与真实合约回测依赖掘金量化 Python SDK（`gm`），用户需自行遵守对应数据与平台服务条款。

## 免责声明

本项目仅用于量化研究、工程实践与学术交流，**不构成任何投资建议或交易邀约**。历史回测与验证期表现不代表未来实盘收益，期货交易存在高杠杆风险，请谨慎决策。
