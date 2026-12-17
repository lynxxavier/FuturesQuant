# FuturesQuant

An AI-powered **multi-factor mining, validation, and real-contract backtesting workbench** built specifically for Chinese commodity and financial futures (derived from [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha), MIT License).

In plain terms, it automates the full research loop — **brainstorming hypotheses → writing factor formulas → stress-testing → syncing real-contract backtests to GoldMiner (GM3)** — while using **Dual-Model Collaboration so every token is spent where it actually matters**.

---

## Core Idea: Dual-Model Collaboration (Spend Tokens Where They Count)

Using a single LLM for everything in quant factor mining usually fails in one of two ways:
- **Frontier model for everything**: burns tokens and time on repetitive formula drafting, parameter tweaks, and routine logs.
- **Cheap fast model for everything**: gets stuck generating look-alike moving-average/momentum tweaks and makes up stories for lucky in-sample noise.

FuturesQuant mirrors a real quant desk (**Research Director + Junior Analyst + Deterministic Code**) so expensive reasoning is used sparingly and mechanical work costs zero tokens:

```mermaid
flowchart TD
    S["1. Strong Model as Research Director (Low-Volume, High-Value Tokens)<br/>Reviews available futures data and plans 4 distinct economic hypotheses"] --> W1["2. Fast Worker Model as Executor (Cheap Tokens)<br/>Turns each hypothesis into formula templates + parameter ranges"]
    W1 --> P1["3. Local Python Engine (Zero Tokens)<br/>Expands grids · Checks syntax & lookahead · Runs rolling validation · Enforces hard gates"]
    P1 --> M["4. Strong Model Mid-Run Review (Call #2)<br/>Reads yearly/sector/roll/turnover/incremental report -> CONTINUE, REDIRECT, or STOP"]
    M -->|CONTINUE / REDIRECT| W2["5. Fast Worker Refines & Combines Promising Candidates (Round 2)"]
    W2 --> P2["6. Local Engine Re-Checks Gates + Auto-Syncs Passing Factors to GM3"]
    P2 --> F["7. Strong Model Final Approval (Call #3)<br/>Picks the most logical, non-redundant winner strictly among gate-passing candidates"]
    F -->|Approved & Frozen| G["8. Sealed Test-Period GM Backtest (Run Separately After Test Period Ends)"]
```

### Who Does What

| Role | What It Does | What It Never Does | Token Cost |
|---|---|---|---|
| **Strong Model (Research Director)**<br/>OpenAI / Responses / Local Agent | **Thinking & oversight**: proposes complementary futures hypotheses, reads full diagnostics to redirect exploration, and makes the final economic/diversity call | Does not brute-force formulas; **cannot override statistical hard gates**; never sees sealed test data | **Minimal**: defaults to **3 calls total** per run (plan + mid-review + final) |
| **Fast Worker Model**<br/>WorkBuddy or any low-cost OpenAI-compatible model | **Translation & iteration**: turns plans into `template + params` specs, handles mutation/crossover and validation summaries | Does not set macro direction, approve winners, or run unbounded grid searches | **Low**: cheap per-token execution with strict call/token caps |
| **Local Engine (Zero Tokens)**<br/>Python + Qlib/LightGBM + GM SDK | **Everything deterministic**: capped grid expansion, AST & anti-lookahead checks, rolling training, full diagnostics, hard statistical gates, automatic GM3 validation sync, tamper-checked resume | — | **0 tokens** |

> **In short**: use expensive intelligence only for **direction, course-correction, and final review**, cheap speed for **formula translation**, and zero-token code for **expansion, scoring, and hard statistical filtering**. Separate token budgets and **checkpoint resume** (`--resume-from`) ensure interruptions never waste prior spend.

---

## Built for Real Futures Trading (Not Copy-Pasted Stock Logic)

- **Futures-Native Data (26 Built-In Fields + Warehouse Receipts)**: All 6 Chinese futures exchanges (SHFE, INE, DCE, CZCE, GFEX, CFFEX) with roll-adjusted continuous prices (`$adj_*`), total product open interest, full term-structure curve (`$term_structure`, `$curve_slope`, `$curve_curvature`, `$basis_momentum`), roll-adjusted 4-chain processing margins (`$chain_margin`), and point-in-time exchange warehouse receipts (auto-dropping sparse fields).
- **Strict Anti-Leakage & Hard Statistical Gates**: 3-way split (train / 21-day expanding validation / sealed test with SQLite audit lock), Newey-West adjusted t-stats, global multiple-testing haircut $\sqrt{2\ln N}$, orthogonal incremental IC vs baseline/classic styles/library, correlation cap ($\le 0.80$), roll-day attribution, and fail-closed formal mode.
- **Horizon-Aligned Real-Contract GM3 Backtests**: Rebalances on the exact `label_horizon_days` cadence (1 / 5 / 10 / 20 days) while rolling switching/expiring contracts on off-days. Passing and approved factors auto-sync their full validation-period backtests into your GoldMiner strategy, with one-click manual sync from the Factor Library UI.
- **Local Web Workbench**: React + Vite + FastAPI dashboard with data explorer, interactive split slider, live mining & supervisor token monitor, AST-deduplicated factor library, and backtest reports.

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
