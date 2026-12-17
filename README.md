# FuturesQuant

面向中国全市场商品与金融期货的 **LLM 驱动多因子挖掘、严谨统计验证与掘金真实合约回测系统**。基于 [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha)（MIT License）针对期货市场特性深度改造。

## 核心特性

- **期货专用数据与无未来函数底座**
  - 支持上期所（SHFE）、上期能源（INE）、大商所（DCE）、郑商所（CZCE）、广期所（GFEX）、中金所（CFFEX）全市场日线合约与 Point-in-Time 规则映射。
  - 内置 **26 个期货核心字段**：换月复权连续价（`$adj_open/high/low/close/settlement`）、全合约总持仓/成交量（`$total_product_oi`、`$dominant_oi_share`）、期限结构全曲线（`$term_structure`、`$curve_slope`、`$curve_curvature`、`$basis_momentum`、`$days_to_expiry`）、4 条产业链换月复权利润（`$chain_margin`），并支持同步交易所全历史**仓单基本面**（按 `available_at <= decision_at` 严格向后对齐，自动过滤低覆盖度稀疏字段）。
- **强弱双模型协同研究闭环**
  - **强模型（研究主管）**：基于期货经济学经典因子族提出多方向假设，结合分年/分板块稳定性、1/5/10/20 日开盘到开盘 IC 衰减、交错持有期换手与扣费夏普、换月日归因、基准与风格正交增量 IC 进行中期纠偏与终审。
  - **执行模型 + 程序参数展开**：输出因子公式模板与参数范围，由程序做 AST 语法预检与定量展开，支持「广而浅」多方向并行探索（默认 4 方向 × 2 轮 × 每轮 6 候选）。
- **严格统计硬门槛与防泄漏机制**
  - **三段式隔离**（训练 / 21 日扩展窗口验证 / 封存测试集 + SQLite 审计锁），测试期在到期并独立审批前绝不解封。
  - **程序硬门槛**：Newey-West 自相关修正 t 值、全局历史累计试验次数的多重检验折扣 $\sqrt{2\ln N}$、基准/动量/展期/历史因子库正交增量 IC、最高相关性上限（$\le 0.80$）、换月日收益占比检查与板块广度要求；正式模式下缺失关键诊断默认 fail-closed。
- **按持有期对齐的掘金真实合约回测**
  - 掘金回测自动按因子预测周期 `label_horizon_days`（1 / 5 / 10 / 20 日）定期再平衡，非调仓日保持持仓并在主力换月或临近交割时自动移仓。
  - 通过硬门槛 / 终审入选的因子自动同步**验证期完整回测**至掘金客户端指定策略下（不触碰封存测试集），并可在研究台因子库一键补同步。
- **可视化研究台**
  - React + Vite + FastAPI 构建，包含数据配置与内容巡检、时间滑块划分、挖掘进程与 Token 监控、AST 去重因子库（换月风险/相关性审计/一键同步掘金）及回测报告。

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

复制 `.env.example` 为 `.env` 并填写配置，或在 Windows 凭据管理器中创建 `FuturesQuant/GM`（用户名填 `GM_STRATEGY_ID`，密码填 `GM_TOKEN`）。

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

# 同步全历史交易所仓单基本面
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <你的快照futures.yaml> --gm-fundamentals

# 将已挖掘候选同步验证期完整回测至掘金量化
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <你的快照futures.yaml> --gm-val-sync --winner-run <运行ID>
```

## 默认正式研究时间划分

| 阶段 | 默认日历区间 | 说明 |
|---|---|---|
| 预热期 | `2017-01-01` 起 | 仅用于滚动指标预热，不计入训练样本 |
| 训练集 | `2018-01-01 ~ 2022-12-31` | 全市场统一时间边界，支持 5 日波动率标准化标签 |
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
