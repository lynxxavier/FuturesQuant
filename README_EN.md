<p align="center">
  <img src="docs/futuresquant-icon.png" alt="FuturesQuant" width="96" height="96" />
</p>

<h1 align="center">FuturesQuant</h1>

<p align="center">
  <strong>Dual-Model LLM Multi-Factor Mining, Rigorous Validation &amp; Real-Contract Backtesting Workbench for Chinese Futures</strong><br/>
  <em>Spend Tokens Where They Count: Strong Model Directs &amp; Approves · Fast Model Translates Templates · Local Engine Enforces Hard Gates at Zero Tokens</em>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="MIT License" />
  <img src="https://img.shields.io/badge/Python-3.12+-3776AB.svg" alt="Python 3.12+" />
  <img src="https://img.shields.io/badge/Tests-117%20Passed-10b981.svg" alt="Tests Passing" />
  <img src="https://img.shields.io/badge/Market-China%20Futures%20(6%20Exchanges)-f59e0b.svg" alt="China Futures" />
  <a href="README.md"><img src="https://img.shields.io/badge/文档-中文-6366f1.svg" alt="中文文档" /></a>
</p>

---

An AI-powered **multi-factor mining, validation, and real-contract backtesting workbench** built specifically for Chinese commodity and financial futures (derived from [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha), MIT License).

In plain terms, it automates the full research loop — **brainstorming hypotheses → writing factor formulas → stress-testing → syncing real-contract backtests to GoldMiner (GM3)** — while using **Dual-Model Collaboration so every token is spent where it actually matters**.

---

## Core Idea: Dual-Model Collaboration (Spend Tokens Where They Count)

Using a single LLM for everything in quant factor mining usually fails in one of two ways:
- **Frontier model for everything**: burns tokens and time on repetitive formula drafting, parameter tweaks, and routine logs.
- **Cheap fast model for everything**: gets stuck generating look-alike moving-average/momentum tweaks and makes up stories for lucky in-sample noise.

FuturesQuant mirrors a real quant desk (**Research Director + Junior Analyst + Deterministic Code**) so expensive reasoning is used sparingly and mechanical work costs zero tokens:

<p align="center">
  <img src="docs/dual_model_architecture.svg" alt="FuturesQuant Dual-Model Architecture" width="100%" />
</p>

### Who Does What

| Role | What It Does | What It Never Does | Token Cost |
|---|---|---|---|
| **Strong Model (Research Director)**<br/>Compatible with GPT / Claude / Gemini APIs or Local Agent | **Thinking & oversight**: proposes complementary futures hypotheses, reads full diagnostics to redirect exploration, and makes the final economic/diversity call | Does not brute-force formulas; **cannot override statistical hard gates**; never sees sealed test data | **Minimal**: defaults to **3 calls total** per run (plan + mid-review + final) |
| **Fast Worker Model**<br/>Compatible with DeepSeek / Qwen / WorkBuddy or any low-cost OpenAI-compatible API | **Translation & iteration**: turns plans into `template + params` specs, handles mutation/crossover and validation summaries | Does not set macro direction, approve winners, or run unbounded grid searches | **Low**: cheap per-token execution with strict call/token caps |
| **Local Engine (Zero Tokens)**<br/>Python + Qlib/LightGBM + GM SDK | **Everything deterministic**: capped grid expansion, AST & anti-lookahead checks, rolling training, full diagnostics, hard statistical gates, automatic GM3 validation sync, tamper-checked resume | — | **0 tokens** |

---

## Built on QuantaAlpha: What We Kept vs. What We Rebuilt

FuturesQuant is built on top of the open-source evolutionary alpha-mining framework [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha) (MIT License, [arXiv:2602.07085](https://arxiv.org/abs/2602.07085)). While QuantaAlpha provides a strong evolutionary loop for stock OHLCV research, porting stock workflows straight to Chinese futures runs into roll-day price jumps, narrow cross-sections, excessive daily turnover costs, and high single-model token spend.

- **Kept from QuantaAlpha**: the multi-round evolutionary loop (`AlphaAgentLoop` with mutation & crossover scheduling), expression AST parsing/deduplication ideas, and Qlib/LightGBM modeling glue.
- **Rebuilt & Added in FuturesQuant**:

| Area | Upstream QuantaAlpha (Equities) | FuturesQuant (Chinese Futures) |
|---|---|---|
| **Data & Features** | Equity daily OHLCV | All **6 Chinese futures exchanges**; roll-adjusted continuous OHLC, total product OI, full term-structure curve, 4 roll-adjusted industrial chain margins, and point-in-time exchange warehouse receipts |
| **LLM Orchestration** | Single model across the full loop | **Dual-model collaboration**: strong model runs only 3 strategic checkpoints (plan / mid-review / final), fast model outputs `template + params`, local code expands grids — spending tokens where they matter |
| **Validation & Gates** | Standard predictive IC checks | **3-way split + SQLite sealed-test lock + hard statistical gates**: Newey-West t-stat, global multiple-testing haircut, orthogonal incremental IC vs baseline/styles/library, correlation cap ≤ 0.80, roll-day attribution, yearly/sector stability |
| **Backtesting** | Local simulation | **GoldMiner (GM3) real-contract backtesting** with **horizon-aligned periodic rebalancing** (1/5/10/20d + off-day dominant contract rolls) and automatic validation-period sync for passing factors |
| **Workbench UI** | CLI-focused workflow | Full **React + FastAPI research workbench**: 4-segment split slider, data inventory explorer, live mining & supervisor token monitor, AST-deduplicated factor library with one-click GM sync |

---

## Workbench Screenshots

### 1. Factor Mining Cockpit (Interactive Split Slider & Dual-Model Controls)
![Factor Mining Cockpit](docs/screenshots/mining_cockpit.png)

### 2. Strong-Model Token & Cost Monitor
![Supervisor Token Monitor](docs/screenshots/token_monitor.png)

### 3. Market Data Inventory & 26+ Futures-Native Fields
![Data Inventory](docs/screenshots/data_inventory.png)

### 4. AST-Deduplicated Factor Library & Horizon-Aligned GM3 Backtests
![Factor Library](docs/screenshots/factor_library.png)

---

## Built for Real Futures Trading (Not Copy-Pasted Stock Logic)

- **Futures-Native Data (26 Built-In Fields + AkShare Spot/Basis/Inventory + GM Receipts + External Connector)**: All 6 Chinese futures exchanges (SHFE, INE, DCE, CZCE, GFEX, CFFEX) with roll-adjusted continuous prices (`$adj_*`), total product open interest, full term-structure curve (`$term_structure`, `$curve_slope`, `$curve_curvature`, `$basis_momentum`), roll-adjusted 4-chain processing margins (`$chain_margin`), one-click **AkShare** full-history 99qh inventory (with YoY & 3-year causal rank) + 100ppi daily spot/basis, **GM3** exchange warehouse receipts, and an **External Fundamentals Connector** (CSV / Parquet / Excel wide & long tables + pluggable Python provider registry) — all point-in-time aligned with outlier & coverage guards.
- **Strict Anti-Leakage & Hard Statistical Gates**: 3-way split (train / 21-day expanding validation / sealed test with SQLite audit lock), Newey-West adjusted t-stats, global multiple-testing haircut $\sqrt{2\ln N}$, orthogonal incremental IC vs baseline/classic styles/library, correlation cap ($\le 0.80$), roll-day attribution, and fail-closed formal mode.
- **Horizon-Aligned Real-Contract GM3 Backtests**: Rebalances on the exact `label_horizon_days` cadence (1 / 5 / 10 / 20 days) while rolling switching/expiring contracts on off-days. Passing and approved factors auto-sync their full validation-period backtests into your GoldMiner strategy, with one-click manual sync from the Factor Library UI.

---

## Quick Start (Windows / Python 3.12)

```powershell
uv venv --python 3.12 .venv
$py = '.\.venv\Scripts\python.exe'
uv pip install --python $py -r requirements/futures.txt
uv pip install --python $py pytest httpx -r frontend-v2/backend/requirements.txt

cd frontend-v2
npm install
```

Copy `.env.example` to `.env` (or save `FuturesQuant/GM` in Windows Credential Manager). No market data, credentials, or factor databases are bundled.

```powershell
# Run full test suite
.\.venv\Scripts\python.exe -m pytest tests/ -q

# Validation-only diagnostics (0 LLM tokens)
.\.venv\Scripts\python.exe -m quantaalpha.futures -c configs/futures.formal.yaml --research --horizon 5

# Dual-model collaborative factor mining
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <your_snapshot/futures.yaml> --agent
```

## Documentation

- [Market data and contract selection](docs/futures_data_preparation.md)
- [Factors, labels, and sizing](docs/futures_research.md)
- [Execution, Agent, and Web dashboard](docs/futures_execution.md)
- [中文说明](README.md)

## License & Disclaimer

Licensed under the [MIT License](LICENSE). Derived from [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha) (MIT License, [arXiv:2602.07085](https://arxiv.org/abs/2602.07085)). Optional local model gateway UI is compatible with [WorkBuddy Manager](https://github.com/ithtelab/workbuddy-manager) (MIT License, installed separately).

For quantitative research and educational use only — **not investment advice**.
