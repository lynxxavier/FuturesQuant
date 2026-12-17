<p align="center">
  <img src="docs/futuresquant-icon.png" alt="FuturesQuant" width="96" height="96" />
</p>

<h1 align="center">FuturesQuant</h1>

<p align="center">
  <strong>面向中国期货市场的双模型协同 AI 多因子挖掘、硬门槛体检与掘金实盘回测研究台</strong><br/>
  <em>把 Tokens 花在刀刃上：强模型定方向与终审 · 快模型翻译模板 · 本地程序 0-Token 严格把关</em>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="MIT License" />
  <img src="https://img.shields.io/badge/Python-3.12+-3776AB.svg" alt="Python 3.12+" />
  <img src="https://img.shields.io/badge/Tests-117%20Passed-10b981.svg" alt="Tests Passing" />
  <img src="https://img.shields.io/badge/Market-China%20Futures%20(6%20Exchanges)-f59e0b.svg" alt="China Futures" />
  <a href="README_EN.md"><img src="https://img.shields.io/badge/Docs-English-6366f1.svg" alt="English Docs" /></a>
</p>

---

**FuturesQuant** 是一个专门面向**中国期货市场**的 AI 自动挖因子与回测系统（基于开源项目 [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha) 针对期货特点深度改造）。

简单来说，它帮你把量化研究员日常最耗时的流程自动化：
**提思路 → 写公式 → 算表现 → 避坑体检 → 掘金实盘口径回测**，并且通过**「双模型协同」把每一分 Token 都花在刀刃上**。

---

## 核心理念：双模型协同，把 Tokens 花在刀刃上

用大模型挖因子，最常见有两种走不通的做法：
- **全程用最贵的强模型**：从头到尾写公式、改参数、看日志，一轮下来 Token 烧得飞快，大部分钱其实花在了机械试错上；
- **全程用便宜的快模型**：便宜是便宜，但容易反复写些“均线金叉、短期动量”的同质公式，还喜欢对着碰巧高分的噪声瞎编理由。

FuturesQuant 模仿真实投研团队的「**研究总监 + 初级研究员 + 量化程序**」分工，把钱和算力精准切开：

<p align="center">
  <img src="docs/dual_model_architecture.svg" alt="FuturesQuant 双模型协同架构图" width="100%" />
</p>

### 一张表看懂三方怎么配合

| 角色 | 干什么（把钱花在哪） | 坚决不干什么 | 成本占比 |
|---|---|---|---|
| **强模型（研究总监）**<br/>兼容 GPT / Claude / Gemini 等任意强模型 API 或本地 Agent | **只负责动脑和把关**：定互补的研究方向、看完整体检报告做纠偏、终审挑逻辑扎实且不重复的因子 | 不写大量试错公式；**不能绕过程序硬门槛**；全程看不到封存测试集 | **极低**：默认一整轮挖掘固定只调 **3 次**（立项 + 中期 + 终审） |
| **执行模型（快模型）**<br/>兼容 DeepSeek / Qwen / WorkBuddy 或任意低价 OpenAI 兼容接口 | **只负责干执行活**：把强模型的想法写成「公式模板 + 参数范围」，做候选变异与结果整理 | 不拍板大方向；不自己把参数无限铺开刷分 | **很低**：单价便宜，按预算上限运行 |
| **本地程序（0 Token）**<br/>Python + Qlib/LightGBM + 掘金 SDK | **干所有可程序化的事**：展开参数、语法与防未来函数校验、训练预测、算完整体检报告、卡统计硬门槛、自动同步掘金回测、断点续跑 | — | **0 Token** |

> **一句话总结**：让贵的模型只做最值钱的“想清楚 + 纠偏 + 终审”，让便宜的模型做“翻译和微调”，让零成本的程序做“批量展开 + 客观打分 + 硬门槛过滤”。两者配有独立的 Token 预算表和**防篡改断点续跑**功能，中途断网或超额也不浪费已经花过的 Token。

---

## 基于 QuantaAlpha 做了哪些深度改造？

本项目立足于开源量化智能体框架 [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha)（MIT License，[论文 arXiv:2602.07085](https://arxiv.org/abs/2602.07085)）。原版 QuantaAlpha 非常优秀，但原本面向的是**股票日频量价**研究；直接搬到国内商品/金融期货上，会遇到换月跳空、品种横截面窄、日频高换手被手续费吃光、单模型烧 Token 等水土不服的问题。

因此，FuturesQuant **保留了 QuantaAlpha 最核心的进化引擎，并围绕期货实盘投研重构了整套外围系统**：

- **保留自 QuantaAlpha 的核心底座**：多轮假设-代码-反馈演化循环（`AlphaAgentLoop` 变异与交叉调度）、表达式 AST 解析与去重思想、以及 Qlib / LightGBM 因子训练接口。
- **FuturesQuant 针对期货新增与重构的部分**：

| 维度 | 原版 QuantaAlpha（股票导向） | FuturesQuant（国内期货深度改造） |
|---|---|---|
| **行情与特征** | 股票日频量价（OHLCV） | 覆盖国内 **6 大期货交易所**；新增**换月复权连续价**、**全合约总持仓**、**期限结构全曲线**、**4 条产业链复权利润**与**全历史仓单基本面**（按公布时间严格向后对齐） |
| **大模型协作** | 单模型全程生成与演化，Token 成本高 | **双模型协同**：强模型仅在立项/中期/终审介入（默认 3 次），快模型输出「模板+参数范围」，程序定量展开，把 Tokens 花在刀刃上 |
| **防过拟合体检** | 侧重单次预测 IC 筛选 | **三段式封存审计锁 + 程序硬门槛**：Newey-West t 值、全局多重检验折扣、基准/风格/库内正交增量 IC、相关性上限 ≤ 0.80、换月日归因、分年/分板块稳定性 |
| **回测与调仓** | 本地模拟评估为主 | 对接**掘金量化（GM3）真实合约回测**，**调仓周期与预测周期自动对齐**（1/5/10/20 日再平衡 + 非调仓日主力换月），达标因子自动同步验证期完整回测至掘金策略 |
| **交互体验** | 以命令行脚本与配置为主 | 配套 **React + FastAPI 可视化研究台**：时间滑块切分、全市场数据巡检、实时挖掘进程、强模型 Token 监控、AST 去重因子库与一键补同步 |

---

## 研究台操作界面预览

### 1. 因子挖掘操作台（交互式时间切分 + 双模型协同启动）
直观划分 **预热期（不可选防泄漏）/ 训练集 / 验证集 / 封存测试集**，一键选择预测跨度（1/5/10/20 日）与双模型研究方向：

![因子挖掘操作台](docs/screenshots/mining_cockpit.png)

### 2. 强模型 Token 计算与成本监控面板
实时统计强模型累计消耗、立项 / 中期 / 终审三阶段单次均耗与预计费用，把每一分 Token 花销明明白白摆在台面上：

![强模型 Token 监控面板](docs/screenshots/token_monitor.png)

### 3. 全市场数据巡检与 26+ 期货专用字段清单
覆盖国内 6 大期货交易所（90 品种 · 7,678 合约），直观展示换月复权连续价、期限结构全曲线、全合约总持仓、产业链盘面利润与仓单基本面覆盖状态：

![数据配置与字段清单](docs/screenshots/data_inventory.png)

### 4. AST 去重期货因子库 & 掘金验证回测自动同步
自动合并等价公式、检测换月跳变风险与库内相关性，并直接展示同步到掘金客户端的 **按持有期调仓（如每 5 日调仓）真实回测净收益、年化、回撤与成交笔数**：

![期货因子库与掘金回测同步](docs/screenshots/factor_library.png)

---

## 这套系统还帮你解决了哪些期货实盘痛点？

很多直接把股票挖因子框架搬到期货上的工具，一跑就会掉坑里（比如主力换月跳空、天天换仓被手续费吃光、拿历史数据反复试错导致样本外失效）。FuturesQuant 把这些坑都提前填好了：

- **专门针对期货的数据底座（26 个内置字段 + AkShare 现货/基差/库存 + 掘金仓单 + 外部数据接入）**
  - 覆盖国内全部 6 家期货交易所（SHFE、INE、DCE、CZCE、GFEX、CFFEX）。
  - 自动处理**主力换月复权价**（消除换月跳空污染），内置**全合约总持仓**、**近远月展期与期限结构曲线**、**钢厂/豆粕压榨/PTA/MTO 四条产业链复权利润**。
  - **多源基本面统一清洗与合并**：支持一键同步 **AkShare（99期货全历史库存 + 生意社 2017–今日每日现货与期现基差，自动去异常值、修正基差方向、生成去季节同比与 3 年库存分位）**、**掘金全历史注册仓单**，并预留 **外部基本面接入层**（支持研究台或命令行直接导入 Wind / 钢联 / Choice / 自建 CSV、Parquet、Excel 长表或宽表，以及 Python Provider 插件注册），全部严格按 `available_at` 无前视对齐、自动过滤低覆盖度稀疏字段。
- **不靠大模型“拍脑袋”选因子，体检达标才准上桌**
  - **三段式数据隔离**：训练集 / 验证集 / 封存测试集严格分开，封存测试集带数据库锁，到期前谁也碰不到。
  - **客观硬门槛**：不仅看平均相关性（RankIC），还强制检查**有没有在已有因子基础上带来新东西（正交增量）**、**和库里旧因子像不像（相关性上限 ≤ 0.80）**、**试了这么多公式是不是碰巧撞大运（全局多重检验折扣）**、**收益是不是只在换月日蹭出来的**、**是不是在多数年份和板块都稳健**。
- **训练周期和掘金回测调仓周期严格对齐**
  - 自动按因子的预测跨度（1 / 5 / 10 / 20 个交易日）定期调仓，非调仓日拿住不动，仅在主力合约换月或临近交割时自动移仓，彻底避免日频高频倒手把毛收益全交手续费。
  - 挖掘中**达标 / 入选的因子**会自动把验证期完整回测同步到掘金量化客户端指定策略下，研究台因子库也能随时一键补同步。

---

## 快速上手（Windows / Python 3.12）

### 1. 安装环境

```powershell
uv venv --python 3.12 .venv
$py = '.\.venv\Scripts\python.exe'
uv pip install --python $py -r requirements/futures.txt
uv pip install --python $py pytest httpx -r frontend-v2/backend/requirements.txt

cd frontend-v2
npm install
```

### 2. 填好你自己的本地配置

复制 `.env.example` 为 `.env` 并填写强模型、执行模型和掘金配置；掘金凭据也可以直接存在 Windows 凭据管理器 `FuturesQuant/GM`（用户名填策略 ID，密码填 Token）。

> 本仓库**不含任何行情、仓单、个人密钥或因子库文件**。使用前需在本机登录掘金量化终端（GM3），再在网页「数据配置」里同步行情与仓单。

### 3. 启动网页研究台

```powershell
# 终端 1：启动后端（127.0.0.1:8000）
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe frontend-v2/backend/app.py

# 终端 2：启动前端（127.0.0.1:3000）
cd frontend-v2
npm run dev
```

打开浏览器访问 `http://127.0.0.1:3000/` 即可使用。也支持直接用命令行运行：

```powershell
# 跑一次本地验证集诊断（不花任何模型 Token）
.\.venv\Scripts\python.exe -m quantaalpha.futures -c configs/futures.formal.yaml --research --horizon 5

# 启动双模型协同挖掘
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <你的快照futures.yaml> --agent

# 补全全历史交易所仓单数据（掘金）
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <你的快照futures.yaml> --gm-fundamentals

# 一键同步 AkShare 99期货全历史库存 + 生意社现货与基差（免费，自带本地缓存）
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <你的快照futures.yaml> --akshare-fundamentals

# 导入外部基本面文件或目录（支持 CSV / Parquet / Excel，兼容长表与宽表）
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <你的快照futures.yaml> --import-fundamentals <文件或目录路径>

# 把已有挖掘结果补同步到掘金验证期回测
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <你的快照futures.yaml> --gm-val-sync --winner-run <运行ID>
```

## 默认时间切分

| 阶段 | 默认区间 | 用来干什么 |
|---|---|---|
| 预热期 | `2017-01-01` 起 | 给均线、波动率等指标预热，不算训练样本 |
| 训练集 | `2018-01-01 ~ 2022-12-31` | 让模型学习因子规律（默认 5 日波动率标准化收益目标） |
| 验证集 | `2023-01-01 ~ 2026-04-30` | 滚动检验、硬门槛体检、强模型纠偏，以及同步掘金验证回测 |
| 封存测试集 | `2026-05-01 ~ 2027-04-30` | 严格锁死，等时间真正走完并补齐行情后再做一次最终实考 |

## 运行测试

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -q
```

## 更多文档

- [数据格式与合约选择](docs/futures_data_preparation.md)
- [因子、标签与组合](docs/futures_research.md)
- [撮合、Agent、Web 与归档](docs/futures_execution.md)
- [English README](README_EN.md)

## 开源协议与致谢

- 本项目基于 [MIT License](LICENSE) 开源。
- 核心演化框架衍生自 [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha)（MIT License，[论文 arXiv:2602.07085](https://arxiv.org/abs/2602.07085)）。
- 可选本地模型管理页面兼容 [WorkBuddy Manager](https://github.com/ithtelab/workbuddy-manager)（MIT License，需独立安装，本仓库不打包）。
- 行情同步与真实合约回测依赖掘金量化 Python SDK（`gm`），请自行遵守其平台条款。

## 免责声明

本项目仅供量化研究与学习交流，**不构成任何投资建议**。历史回测表现不代表未来实盘收益，期货自带杠杆，交易请谨慎。
