# FuturesQuant

A **dual-model LLM factor mining, rigorous statistical validation, and real-contract backtesting system** built specifically for Chinese commodity and financial futures. Derived from [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha) (MIT License) with deep futures-specific engineering.

## Dual-Model Collaboration Architecture

Using a single LLM end-to-end for futures factor mining creates an awkward trade-off:
- **Frontier model everywhere**: expensive and slow across candidate generation, mutation, crossover, and feedback loops.
- **Fast/cheap model everywhere**: converges on redundant momentum/moving-average tweaks and rationalizes noisy single-split ICs.

FuturesQuant separates research into three clear layers — **Strong Model (Research Supervisor) + Fast Worker Model (Template Translator) + Deterministic Engine (Statistical Gatekeeper)**:

```mermaid
flowchart TD
    S["Strong Model · Research Supervisor (Plan)<br/>Proposes 4 complementary hypotheses from available futures fields & classic families"] --> W1["Fast Worker Model (Round 1 Generation)<br/>Translates hypotheses into formula templates + parameter grids"]
    W1 --> P1["Deterministic Engine (Expand / Train / Diagnose / Hard Gates)<br/>AST checks · Qlib rolling validation · Rich diagnostics · Incremental IC · MT haircut"]
    P1 --> M["Strong Model · Research Supervisor (Mid-Run Review)<br/>Reads yearly/sector/roll/turnover/incremental diagnostics -> CONTINUE / REDIRECT / STOP"]
    M -->|CONTINUE / REDIRECT| W2["Fast Worker Model (Round 2 Mutation & Crossover)<br/>Refines promising directions under supervisor constraints"]
    W2 --> P2["Deterministic Engine (Hard Gates + GM Validation Sync)<br/>Auto-syncs gate-passing candidates to GM3 validation backtest"]
    P2 --> F["Strong Model · Research Supervisor (Final Review)<br/>Selects ACCEPT / REJECT strictly among hard-gate-eligible candidates"]
    F -->|ACCEPT & Freeze| G["Sealed Test-Period GM Backtest (--gm-backtest after test_end)"]
```

### Role Separation

| Role | Integration | Owns | Explicitly Does NOT Own |
|---|---|---|---|
| **Strong Model (Supervisor)** | OpenAI Chat Completions / Responses API / Local Agent Inbox | ① **Planning**: designs complementary futures hypotheses grounded in actually available fields & classic factor families, with falsifiers and controls<br/>② **Mid-Run Review**: inspects multi-dimensional validation diagnostics (by-year/by-sector IC, 1/5/10/20d open-to-open decay, cost-adjusted Sharpe, roll-day share, orthogonal incremental IC) and redirects exploration<br/>③ **Final Review**: approves or rejects strictly from hard-gate-eligible candidates based on economic logic & library diversity | Does not brute-force expressions; **cannot bypass deterministic statistical gates**; never sees sealed test data |
| **Fast Worker Model** | WorkBuddy or any cost-effective OpenAI-compatible model (e.g. DeepSeek Flash) | Translates research plans into **`template + params`** specs and runs evolutionary mutation, crossover, and validation evidence summaries | Does not set macro direction, approve winners, or expand unbounded parameter grids |
| **Deterministic Engine** | Python + Qlib / LightGBM + GM SDK | Capped template expansion, AST & anti-lookahead validation, 21-day expanding-window training, full diagnostics, **hard statistical gates** (including global multiple-testing penalty $\sqrt{2\ln N}$ and correlation cap $\le 0.80$), automatic GM validation backtest sync, tamper-checked resume, and token budgeting | — |

### Budgets, Checkpoints & Resume
- **Minimal strong-model footprint**: Under the default broad-and-shallow formal config (`directions: 4`, `rounds: 2`, `review_after_round: 1`, `candidates_per_round: 6`), the strong model runs **at most 3 calls** (plan + mid-run review + final review), while high-volume candidate generation stays on the fast worker.
- **Separate token ledgers & live UI**: Independent call/token limits for supervisor vs worker, live mining progress tracker, and a dedicated supervisor token monitor panel.
- **Tamper-verified resume**: Paused runs resume via `--resume-from <run_id>` with checkpoint hash verification, reusing completed LLM calls without double-spending.

---

## Key Capabilities

- **Point-in-Time Futures Data & 26 Built-In Fields**: Covers all 6 Chinese futures exchanges (SHFE, INE, DCE, CZCE, GFEX, CFFEX) with roll-adjusted continuous OHLC (`$adj_*`), total product OI/volume (`$total_product_oi`, `$dominant_oi_share`), full term-structure curve (`$term_structure`, `$curve_slope`, `$curve_curvature`, `$basis_momentum`, `$days_to_expiry`), roll-adjusted 4-chain processing margins (`$chain_margin`), and full-history exchange warehouse receipts aligned via `available_at <= decision_at`.
- **Anti-Leakage & Hard Statistical Gates**: 3-way split (train / expanding validation / sealed test with SQLite audit lock), Newey-West adjusted t-stats, global multiple-testing haircut $\sqrt{2\ln N}$, orthogonalized incremental IC vs baseline + classic styles + prior library, roll-day attribution, and fail-closed formal enforcement.
- **Horizon-Aligned GM Real-Contract Backtesting**: Automatically rebalances every `label_horizon_days` (1 / 5 / 10 / 20 trading days) while rolling switching/expiring contracts on non-rebalance days; auto-syncs gate-passing and approved candidates' validation-period backtests into GoldMiner (GM3) without touching the sealed test set.
- **Web Research Workbench**: React + Vite + FastAPI dashboard with data inventory & table preview, interactive split slider, live progress & token panels, AST-deduplicated factor library with one-click GM validation sync.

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

Copy `.env.example` to `.env` (or store `FuturesQuant/GM` in Windows Credential Manager). No market data, credentials, or factor databases are bundled in this repository.

```powershell
# Run full test suite
.\.venv\Scripts\python.exe -m pytest tests/ -q

# Validation-only research diagnostics (no LLM calls)
.\.venv\Scripts\python.exe -m quantaalpha.futures -c configs/futures.formal.yaml --research --horizon 5

# Dual-model collaborative mining
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <your_snapshot/futures.yaml> --agent
```

## Documentation

- [Market data and contract selection](docs/futures_data_preparation.md)
- [Factors, labels, and sizing](docs/futures_research.md)
- [Execution, Agent, and Web dashboard](docs/futures_execution.md)
- [中文说明](README.md)

## License & Disclaimer

Licensed under the [MIT License](LICENSE). Derived from [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha) (MIT License, [arXiv:2602.07085](https://arxiv.org/abs/2602.07085)). Optional local model gateway UI is compatible with [WorkBuddy Manager](https://github.com/ithtelab/workbuddy-manager) (MIT License, installed separately).

This project is for quantitative research and educational purposes only and does **not** constitute investment advice.
