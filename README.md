<p align="center">
  <img src="docs/futuresquant-icon.png" alt="FuturesQuant" width="96" height="96" />
</p>

<h1 align="center">FuturesQuant</h1>

<p align="center">
  <strong>面向中国期货市场的分层双模型 Alpha 因子演化、确定性多重检验与实盘合约回测系统</strong><br/>
  <em>Hierarchical Supervisor–Worker LLM Factor Discovery · Point-in-Time Commodity Microstructure · Fail-Closed Statistical Referee &amp; GoldMiner (GM3) Execution</em>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="MIT License" />
  <img src="https://img.shields.io/badge/Python-3.12+-3776AB.svg" alt="Python 3.12+" />
  <img src="https://img.shields.io/badge/Tests-126%20Passed-10b981.svg" alt="126 Tests Passing" />
  <img src="https://img.shields.io/badge/Universe-6%20Exchanges%20%C2%B7%2090%20Products-f59e0b.svg" alt="China Futures" />
  <img src="https://img.shields.io/badge/PIT%20Features-41%20Fields-0ea5e9.svg" alt="41 PIT Fields" />
  <a href="README_EN.md"><img src="https://img.shields.io/badge/Docs-English-6366f1.svg" alt="English Documentation" /></a>
</p>

---

## 1. 系统定位与研究背景

**FuturesQuant** 是一套专为**中国期货市场（商品期货与金融期货）**设计的智能多因子挖掘、统计防伪与真实合约回测系统。系统在开源演化智能体框架 [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha)（[arXiv:2602.07085](https://arxiv.org/abs/2602.07085)）的演化有向图内核之上，针对商品期货的期限微观结构、跨产业链异质性与窄截面过拟合风险进行了全栈重构。

将面向股票日频量价的单模型因子挖掘框架直接迁移至国内期货市场，通常会遭遇四类结构性失灵：

1. **合约不连续与基本面维度缺失**：主力合约换月跳空会伪造虚假的趋势或反转信号；仅依赖 OHLCV 量价特征无法刻画驱动商品定价的**期现基差、显性库存周期、注册仓单与产业链加工利润**。
2. **窄横截面与资产异质性干扰**：国内活跃商品期货仅约 70 个品种；若将股指/国债金融期货与大宗商品混排，或按交易所代替真实行业分组，横截面排序极易退化为隐性的**板块 Beta 敞口**。
3. **单一 LLM 架构的算力错配与统计幻觉**：全程使用旗舰推理模型在海量表达式试错上造成严重 Token 冗余；全程使用轻量模型则易陷入均线/动量同质化变体，且大模型普遍倾向于为样本内随机噪声事后编造经济学解释。
4. **评估目标与期货实盘执行脱节**：收盘至收盘收益率包含不可交易的隔夜跳空；日频预测配全量换仓在双边手续费与滑点下净值迅速衰减，脱离真实合约乘数、保证金约束与非调仓日主力移仓逻辑。

FuturesQuant 通过 **「强模型研究主管（Supervisor）× 快模型执行层（Worker）× 0-Token 确定性统计裁判与掘金实盘引擎」** 的三层解耦架构系统性解决上述问题。

---

## 2. 架构演进：原版 QuantaAlpha vs. FuturesQuant

<p align="center">
  <img src="docs/architecture_comparison.svg" alt="原版 QuantaAlpha 与 FuturesQuant 挖掘架构对比" width="100%" />
</p>

### 2.1 核心继承与全栈重构边界

- **继承自上游 QuantaAlpha 的演化内核**：保留 `AlphaAgentLoop` 多轮轨迹调度（假设生成 → 算子构建 → 变异与交叉演化 DAG）、表达式抽象语法树（AST）规范化思想，以及 Qlib / LightGBM 滚动面板建模接口。
- **FuturesQuant 原生重构的子系统**：重构分层双模型监督账本、期货点时（Point-in-Time, PIT）数据与多源基本面引擎、商品/金融品种池隔离与真实行业中性化算子、参数化模板定量展开器、9 项 Fail-Closed 统计硬门槛、持有期对齐掘金（GM3）真实合约回测器，以及 React + FastAPI 可视化投研工作台。

| 架构维度 | 原版 QuantaAlpha（股票单模型闭环） | FuturesQuant（期货分层双模型架构） |
|---|---|---|
| **智能体拓扑与算力分配** | 单一 LLM 贯穿假设、编码、总结与变异全流程 | **三层异构解耦**：强模型仅介入 **3 个战略节点**（实测仅占 **~8% Tokens**）；快模型承担高频模板转译（**~92% Tokens**）；本地引擎 **0-Token** 执行评测与裁判 |
| **公式生成表征** | 自由文本逐条手写完整表达式，语法错误与重复率高 | **参数化公式模板（`Template + Parameter Grid`）**：快模型输出算子骨架与受控参数域，Python 预校验 AST 语法并定量展开，严格约束多重检验膨胀 |
| **标的池与横截面中性化** | 股票同质宽截面（300~5,000 股） | **行业品种池物理隔离**（默认 `commodity` 全商品池自动剔除中金所股指/国债，亦支持单板块定向池）+ 真实行业分组算子 **`GROUP_ZSCORE` / `GROUP_DEMEAN` / `GROUP_RANK`** 与 6 类行业条件哑变量 **`$is_*`** |
| **点时（PIT）特征栈** | 股票日频 OHLCV 量价字段 | **6 大交易所 · 90 品种 · 41 个 PIT 注册字段**：同合约收益累乘复权指数 `$adj_*`、全合约总持仓 `$total_product_oi`、期限全曲线斜率与蝶式曲率、4 条复权产业链利润、**AkShare 99期货库存/生意社现货基差**、**掘金注册仓单**及**外部数据插件层** |
| **标签构造与滚动训练** | 常规截面收益率预测 | **$h$ 日波动率标准化次日开盘可交易标签**（$h \in \{1, 5, 10, 20\}$，严格剔除当日收盘至次日开盘不可交易跳空）+ **21 交易日扩展窗口 Qlib LightGBM** 滚动训练 |
| **统计裁判与防泄漏机制** | 以验证集预测 IC / ICIR 排序为主，LLM 参与结果评判 | **9 项 Fail-Closed 确定性硬门槛 + SQLite 封存测试锁**：Newey-West $t$ 统计量、全局多重检验惩罚 $\sqrt{2\ln N}$、对基准/经典风格/已有因子库的截面正交增量 IC、相关性上限 $\|\rho\| \le 0.80$、后半段确认 $\text{IC} > 0$、换月日归因占比 $\le 60\%$、板块广度 $\ge 50\%$ |
| **实盘回测与调仓机制** | 本地理想化日频换仓模拟 | **掘金量化（GM3）真实合约回测同步**：调仓周期严格对齐预测跨度 $h$（交错/定期再平衡 + 非调仓日主力移仓换月），硬门槛通过因子自动同步验证期完整回测 |
| **网关治理与容错续跑** | 静态配置文件与命令行脚本 | **反代网关实时联动 & 防篡改账本**：控制台直连本地模型网关拉取实时目录并一键同步 API 密钥模型白名单；全响应 SHA-256 落盘，支持 `--resume-from` 无损断点续跑 |

---

## 3. 分层双模型协同机制与算力经济学

<p align="center">
  <img src="docs/dual_model_architecture.svg" alt="FuturesQuant 双模型协同执行时序图" width="100%" />
</p>

### 3.1 权责隔离矩阵

| 层级 | 兼容实现 | 核心职责 | 制度性权限边界 | 实测成本结构 |
|---|---|---|---|---|
| **L1 · 强模型研究主管**<br/>*(Research Supervisor)* | OpenAI / Responses API（GPT、Claude、Gemini 等）或本地 Agent 文件交接 | **1. 立项**：基于当前快照可用字段与行业驱动拆解 $D$ 条正交经济学分支，定义机制、对照基线与证伪条件；<br/>**2. 中期审查**：审阅全维诊断归因，下达 `CONTINUE / REDIRECT / STOP` 淘汰失效方向、指导降换手平滑；<br/>**3. 终审冻结**：在硬门槛幸存池内复核配对增量与经济合理性，签发 `ACCEPT / REJECT` | **无权绕过或豁免任何程序统计硬门槛**；全程物理隔离封存测试集；不参与海量表达式编写 | 固定 **3 次调用 / 轮**<br/>（48 候选正式运行实测仅 **13,086 Tokens，占 8.0%**） |
| **L2 · 快模型执行层**<br/>*(Execution Worker)* | DeepSeek / Qwen / WorkBuddy 反代网关或任意高性价比 OpenAI 兼容模型 | 将主管立项任务转译为 `template + params` 参数化模板；在中期 `REDIRECT` 约束下执行受控算子变异、互补信号线性合成与候选摘要 | 不主导宏观研究方向；不承担最终统计显著性裁决；受独立调用次数与 Token 预算上限约束 | 高性价比批量执行<br/>（48 候选实测 **20 次调用 / 150,823 Tokens，占 92.0%**） |
| **L3 · 确定性统计裁判**<br/>*(0-Token Local Engine)* | Python · AST · Qlib LightGBM · SQLite Audit · GM3 SDK | 模板定量展开、AST 防前视白名单与等价去重、PIT 特征对齐、21 日扩展窗口训练、全维诊断计算、9 项硬门槛一票否决、GM3 真实合约回测同步与封存期审计加锁 | 正式研究模式下任一关键诊断缺失即触发 **Fail-Closed** 自动拦截 | **0 Token** |

> **实证算力效率（4 方向 × 2 轮 × 6 候选 = 48 候选全商品池正式运行基准）**：第 1 轮评估 24 个候选后，强模型仅消耗约 8k Tokens 即依据分板块与衰减诊断果断裁撤全面失效的 `$chain_margin × 持仓` 分支，发出「5 日基差平滑降噪 + 行业中性低库存共振」的 `REDIRECT` 指令，驱动第 2 轮候选将 798 个验证日上的 5 日 $\text{RankIC}$ 从 `0.0149`（$t=2.47$）显著拉升至 **`0.0215`（$t=3.44$，全局多重检验折扣后 $t_{\text{adj}}=+0.73$，连续 4 年 100% 正 IC，4/5 商品板块为正，与因子库最高相关仅 `0.066`）**。

---

## 4. 期货微观结构数据栈与 9 项确定性硬门槛

### 4.1 41 个点时（Point-in-Time）期货与基本面字段

所有字段严格按公布时间戳 `available_at <= decision_cutoff`（默认交易日 `19:00` 决策、次一交易时段开盘 `next_open` 成交）对齐，杜绝跨期信息泄漏：

- **无跳空换月复权连续序列（7 项）**：`$adj_open`、`$adj_high`、`$adj_low`、`$adj_close`、`$adj_settlement`、`$return`（同合约真实连续收益，剔除主力切换价差）、`$is_roll_day`。
- **期限结构全曲线与全品种持仓（10 项）**：近远月年化展期率 `$term_structure`、全曲线对数斜率 `$curve_slope`、近-中-远蝶式曲率 `$curve_curvature`、20 日展期动量 `$basis_momentum`、品种全合约总持仓/总成交 `$total_product_oi` / `$total_product_volume`（消除单合约换月持仓骤降）、主力持仓集中度 `$dominant_oi_share`、距到期天数 `$days_to_expiry` 等。
- **跨品种复权产业链利润（1 项 · 4 条核心产业链）**：`$chain_margin`（覆盖高炉钢厂利润 `RB - I - J`、大豆压榨利润 `M + Y - B`、聚酯加工利润 `TA - PX`、甲醇制烯烃利润 `PP - MA`，统一采用换月复权结算指数消除跨月合约跳变）。
- **多源基本面因子库（13+ 项 · 自动去极值与稀疏过滤）**：
  - **AkShare 免费全历史同步**：99期货网大宗商品周度库存及衍生指标（`$inventory`、环比 `$inventory_chg_pct`、52 周去季节同比 `$inventory_yoy`、3 年滚动因果分位 `$inventory_rank_3y`）；生意社（100ppi）2017–至今每日现货价与期现基差（`$spot_price`、主力基差率 `$spot_basis_rate`、近月基差率 `$near_basis_rate`、20 日基差动量 `$spot_basis_chg20`，内置反向报价符号自动校准与 8 倍毛刺剔除）。
  - **掘金（GM3）交易所基本面**：每日注册仓单量及变化率（`$receipt`、`$receipt_change`、`$receipt_chg_pct`）与前 20 会员持仓结构。
  - **外部基本面标准化接入层**：支持通过 Web 研究台或 CLI 导入 Wind / Mysteel / Choice 等外部 CSV、Parquet、Excel（自动识别长表与宽表，执行因果前向填充、品种代码映射、覆盖率下限过滤与多源 Upsert 合并），并提供 Python `register_fundamental_provider` 插件注册接口。
- **真实行业分组算子与板块条件哑变量（6 项）**：内置黑色系 `$is_ferrous`、能源化工 `$is_energy_chem`、农产品 `$is_agri`、有色金属 `$is_nonferrous`、贵金属 `$is_precious`、金融期货 `$is_financial`；未显式覆写分组时，`GROUP_ZSCORE`、`GROUP_DEMEAN`、`GROUP_RANK` 默认严格按真实行业板块执行截面标准化。

### 4.2 9 项 Fail-Closed 统计硬门槛与交易对齐度量

候选因子必须同时通过以下确定性检验方可进入强模型终审候选池（`eligible = True`）：

1. **有效样本覆盖门槛**：验证集有效横截面天数 $T \ge T_{\min}$（正式配置默认 $T_{\min} = 60$，全窗口约 798 日）。
2. **预测秩相关下限**：可交易次日开盘至 $t+1+h$ 开盘收益 $R_{i,t}^{(h)} = \frac{O_{i,t+1+h}^{\text{adj}}}{O_{i,t+1}^{\text{adj}}} - 1$（按 20 日实现波动率标准化）的日均横截面 Spearman $\overline{\text{RankIC}} \ge 0.005$（正式模式）。
3. **Newey-West 自相关稳健显著性**：针对重叠预测期自相关修正后的 $t_{\text{NW}} \ge 1.96$（$T \ge 120$）。
4. **全局多重检验折扣（Multiple-Testing Haircut）**：累计统计同一快照跨历史运行的总评估试验数 $N_{\text{global}}$，要求扣除极值惩罚后的 $t_{\text{adj}} = t_{\text{NW}} - \sqrt{2 \ln N_{\text{global}}} \ge 0$。
5. **时间序列外推确认**：验证集后半段（Confirmation Half）独立均值 $\overline{\text{RankIC}}_{\text{second\_half}} > 0$。
6. **多维截面正交增量（Orthogonal Incremental Alpha）**：逐日对配置基准预测分、20 日动量、20 日波动率、展期收益及库内最近邻因子做截面秩回归取残差 $\varepsilon_{i,t}$，要求正交残差 $\overline{\text{RankIC}}(\varepsilon) > 0.001$ 或联合重训配对增量 $\Delta \text{RankIC} > 0$。
7. **因子库去冗余上限**：与基准模型及历史因子库任意活跃因子的最高绝对秩相关 $\max |\rho| \le 0.80$。
8. **换月日收益归因上限**：换月日样本贡献的收益占比 $\le 60\%$，防止因子寄生于合约切换噪声。
9. **跨板块稳健广度**：当目标品种池涵盖 $\ge 4$ 个行业板块时，要求正 RankIC 板块占比 $\ge 50\%$（单板块定向挖掘时自动适配豁免广度项）。

---

## 5. 可视化投研工作台预览

前端采用 **Celestial Quantitative Atelier（星穹量化工作台）** 设计语言（支持亮色 / 暗色双主题），集成从数据治理、双模型网关调度、实时演化追踪到因子库掘金回测核价的全链路闭环：

### 5.1 研究总览与系统状态中枢
集中监控全市场交易日历快照、AST 去重因子库结构、历史运行账本与当前生效的强模型实例：

![研究总览](docs/screenshots/overview.png)

### 5.2 因子挖掘操作台（防泄漏时间滑块 + 行业品种池 + 强弱模型反代实时同步）
直观锁定 **预热期（不可选防泄漏）/ 训练集 / 验证集 / 封存测试集**，支持一键切换 **全商品池（剔除金融期货）或单行业定向池**，并在控制台内直接拉取本地反代网关实时模型目录、**左键选模型 / 右键金辉高亮收藏**、一键同步反代 API 密钥白名单：

![因子挖掘操作台](docs/screenshots/mining_cockpit.png)

### 5.3 强模型 Token 审计与成本预算面板
按立项、中期审查、最终审查三阶段拆解历史实测单次 Token 均耗，实时核算预算占用率与边际成本：

![强模型 Token 监控面板](docs/screenshots/token_monitor.png)

### 5.4 全市场 PIT 数据资产清单与明细巡检
展示 6 大交易所 90 品种的合约主表、161 万行原始/过滤日线、开盘价表及 88.9 万行多源基本面明细，透明呈现 41 个注册因子字段的实时就绪状态：

![全市场数据清单](docs/screenshots/data_inventory.png)

### 5.5 AST 规范化因子库与持有期对齐掘金回测
自动合并代数等价表达式，标记换月跳变风险与库内最大相关性，并直接呈现同步至掘金客户端（`因子挖掘回测` 策略）按预测持有期调仓的净收益、年化、夏普、最大回撤与成交笔数：

![期货因子库](docs/screenshots/factor_library.png)

---

## 6. 快速部署与命令行参考（Windows / Python 3.12+）

### 6.1 环境安装

```powershell
uv venv --python 3.12 .venv
$py = '.\.venv\Scripts\python.exe'
uv pip install --python $py -r requirements/futures.txt
uv pip install --python $py pytest httpx -r frontend-v2/backend/requirements.txt

cd frontend-v2
npm install
```

### 6.2 凭据与本地环境隔离

复制 `.env.example` 为 `.env` 配置强模型协议（支持标准 HTTPS OpenAI/Responses 接口或 `FQ_SUPERVISOR_PROTOCOL=agent` 本地 Agent 文件交接模式）、WorkBuddy 网关密钥及掘金策略 ID；生产凭据亦支持存储于 Windows 凭据管理器（`FuturesQuant/Supervisor`、`FuturesQuant/WorkBuddy/127.0.0.1:7864`、`FuturesQuant/GM`），全程不写入研究配置文件或运行日志。

> **数据合规说明**：本仓库不包含任何商业行情、基本面快照、API 密钥或私有因子库文件。首次运行需在本机启动并登录掘金量化终端（GM3），通过工作台「数据配置」或 CLI 构建本地点时快照。

### 6.3 启动可视化研究台

```powershell
# 终端 1：启动 FastAPI 后端服务（127.0.0.1:8000）
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe frontend-v2/backend/app.py

# 终端 2：启动 Vite 前端工作台（127.0.0.1:3000）
cd frontend-v2
npm run dev
```

浏览器访问 `http://127.0.0.1:3000/` 即可进入工作台。

### 6.4 核心 CLI 工作流

```powershell
# 1. 一键同步 AkShare 99期货全历史库存 + 生意社每日现货基差（带本地按年增量缓存与异常清洗）
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <快照/futures.yaml> --akshare-fundamentals

# 2. 回填掘金交易所全历史注册仓单数据
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <快照/futures.yaml> --gm-fundamentals

# 3. 导入外部基本面数据（支持 CSV / Parquet / Excel 宽表与长表，自动 PIT 对齐）
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <快照/futures.yaml> --import-fundamentals <文件或目录>

# 4. 启动全商品池（剔除股指/国债）双模型协同挖掘（5 日预测跨度）
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <快照/futures.yaml> --agent --sectors commodity --horizon 5

# 5. 启动单板块（如黑色系）定向产业链因子挖掘
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <快照/futures.yaml> --agent --sectors 黑色系 --direction "钢厂盘面利润与去库基差修复"

# 6. 从暂停或中断的双模型账本无损断点续跑
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <快照/futures.yaml> --agent --resume-from <运行ID>

# 7. 将获批运行或单因子验证期完整回测同步至掘金量化终端
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <快照/futures.yaml> --gm-val-sync --winner-run <运行ID>

# 8. 运行全量 126 项自动化单元测试与防泄漏回归套件
.\.venv\Scripts\python.exe -m pytest tests/ -q
```

---

## 7. 时间区间划分与样本外封存治理

| 区间阶段 | 默认正式配置边界 | 制度性用途与隔离约束 |
|---|---|---|
| **指标预热期 (Warmup)** | `2017-01-01 ~ 2017-12-31` | 仅供长窗口滚动算子与库存分位预热，严禁进入模型训练样本 |
| **初始训练集 (Train)** | `2018-01-01 ~ 2022-12-31` | 基础滚动窗口拟合区间（默认优化 5 日波动率标准化次日开盘收益） |
| **滚动验证集 (Validation)** | `2023-01-01 ~ 2026-04-30` | 每 21 个交易日扩展重训一次；用于 9 项统计硬门槛筛选、强模型中期纠偏与掘金验证回测同步 |
| **独立封存测试集 (Sealed Holdout)** | `2026-05-01 ~ 2027-04-30` | 由 `.formal-audit.sqlite3` 事务锁严格封存；任何开发期挖掘均在 `validation_end` 硬截断，仅在到期且持有终审冻结票据（`frozen_plan.json`）后方可独立解封执行 `--gm-backtest` |

---

## 8. 深入技术文档

- [期货点时数据格式、交易日历与主力换月规范](docs/futures_data_preparation.md)
- [因子算子库、波动率标准化标签与组合风险预算](docs/futures_research.md)
- [撮合结算、双模型监督协议、Web API 与防篡改归档](docs/futures_execution.md)
- [English Documentation](README_EN.md)

## 9. 开源协议、致谢与免责声明

- **开源协议**：本项目基于 [MIT License](LICENSE) 开源。
- **学术与开源致谢**：演化调度核心衍生自 [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha)（MIT License，[arXiv:2602.07085](https://arxiv.org/abs/2602.07085)）。本地模型网关工作流兼容 [WorkBuddy Manager](https://github.com/ithtelab/workbuddy-manager)（MIT License，独立部署，本仓库不打包其源码或二进制）。行情同步与实盘合约回测对接掘金量化（GoldMiner GM3）Python SDK。
- **风险与免责声明**：本软件及文档仅供量化金融学术研究与系统工程交流，**不构成任何投资、交易或资产配置建议**。期货及衍生品交易具有高杠杆风险，历史回测或验证集统计表现不代表未来实盘收益。
