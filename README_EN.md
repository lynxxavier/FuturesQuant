<p align="center">
  <img src="docs/futuresquant-icon.png" alt="FuturesQuant" width="96" height="96" />
</p>

<h1 align="center">FuturesQuant</h1>

<p align="center">
  <strong>Hierarchical Dual-Model Alpha Evolution, Deterministic Multiple-Testing Referee &amp; Real-Contract Backtesting System for Chinese Futures</strong><br/>
  <em>Supervisor–Worker LLM Orchestration · Point-in-Time Commodity Microstructure · 9-Gate Fail-Closed Validation &amp; GoldMiner (GM3) Execution</em>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="MIT License" />
  <img src="https://img.shields.io/badge/Python-3.12+-3776AB.svg" alt="Python 3.12+" />
  <img src="https://img.shields.io/badge/Tests-126%20Passed-10b981.svg" alt="126 Tests Passing" />
  <img src="https://img.shields.io/badge/Universe-6%20Exchanges%20%C2%B7%2090%20Products-f59e0b.svg" alt="China Futures" />
  <img src="https://img.shields.io/badge/PIT%20Features-41%20Fields-0ea5e9.svg" alt="41 PIT Fields" />
  <a href="README.md"><img src="https://img.shields.io/badge/%E6%96%87%E6%A1%A3-%E4%B8%AD%E6%96%87-6366f1.svg" alt="中文文档" /></a>
</p>

---

## 1. Overview & Motivation

**FuturesQuant** is an institutional-grade multi-factor discovery, statistical validation, and real-contract backtesting platform tailored for **Chinese commodity and financial futures**. Built upon the evolutionary DAG kernel of [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha) ([arXiv:2602.07085](https://arxiv.org/abs/2602.07085)), FuturesQuant re-architects the entire surrounding stack to address the domain-specific failure modes of futures markets.

Naively porting equity daily OHLCV alpha-mining pipelines to commodity futures breaks down along four structural axes:

1. **Contract Roll Discontinuities & Missing Physical Fundamentals**: Unadjusted dominant-contract switches inject artificial price jumps that masquerade as momentum or mean-reversion signals, while pure OHLCV features omit the primary drivers of commodity returns — **spot-futures basis, physical inventory cycles, exchange warehouse receipts, and cross-commodity processing margins**.
2. **Narrow Cross-Sections & Asset-Class Contamination**: Liquid Chinese commodities span roughly 70 products. Mixing CFFEX equity-index/treasury futures into commodity cross-sections — or grouping by exchange rather than economic sector — turns cross-sectional rankings into persistent **sector beta bets**.
3. **Monolithic Single-LLM Compute Misallocation & Selection Bias**: Running a frontier reasoning model across every formula draft and mutation burns tokens on mechanical syntax iteration, whereas running a lightweight model end-to-end collapses into repetitive moving-average variants and post-hoc rationalization of in-sample noise.
4. **Execution & Horizon Mismatch**: Close-to-close labels include untradable overnight gaps, and daily full-portfolio turnover destroys net alpha under realistic futures commission, slippage, contract multipliers, margin constraints, and off-cycle contract rolls.

FuturesQuant resolves these bottlenecks through a decoupled three-tier architecture: **Strategic Research Supervisor (Strong Model) × High-Throughput Execution Worker (Fast Model) × 0-Token Deterministic Statistical Referee & GoldMiner (GM3) Real-Contract Engine**.

---

## 2. Architectural Evolution: Upstream QuantaAlpha vs. FuturesQuant

<p align="center">
  <img src="docs/architecture_comparison.svg" alt="Upstream QuantaAlpha vs. FuturesQuant Architectural Comparison" width="100%" />
</p>

### 2.1 Inherited Kernel vs. Re-Architected Subsystems

- **Inherited from Upstream QuantaAlpha**: the `AlphaAgentLoop` multi-round evolutionary trajectory scheduler (hypothesis → factor construction → mutation & crossover DAG), expression AST canonicalization concepts, and the Qlib / LightGBM panel modeling interface.
- **Re-Architected in FuturesQuant**: hierarchical dual-model supervision ledger, point-in-time (PIT) futures microstructure & multi-source fundamentals stack, commodity/financial universe isolation with true industry-neutral operators, deterministic `Template + Parameter Grid` expander, 9-gate fail-closed statistical referee, horizon-aligned GoldMiner (GM3) real-contract execution sync, and a full React + FastAPI research workbench.

| Architectural Dimension | Upstream QuantaAlpha (Equity Monolithic Loop) | FuturesQuant (Hierarchical Commodity Futures System) |
|---|---|---|
| **Agent Topology & Token Split** | Single monolithic LLM handles hypothesis, coding, summarization, and mutation | **3-Tier Decoupled Hierarchy**: Strong Supervisor intervenes at **3 fixed checkpoints** (**~8% tokens** empirically); Fast Worker translates parametric templates (**~92% tokens**); Local Referee runs at **0 tokens** |
| **Candidate Representation** | Free-form individual formula strings with high syntax error & redundancy rates | **Parametric Templates (`Template + Parameter Grid`)**: Worker emits operator skeletons + bounded parameter grids; Python pre-validates AST syntax and caps expansion to control trial inflation |
| **Universe & Neutralization** | Broad homogeneous equity universe (300–5,000 stocks) | **Physical Sector Pool Isolation** (`commodity` pool excludes CFFEX equity/bond futures by default; single-sector pools supported) + true industry operators **`GROUP_ZSCORE` / `GROUP_DEMEAN` / `GROUP_RANK`** & 6 sector dummy fields **`$is_*`** |
| **Point-in-Time Feature Stack** | Equity daily OHLCV fields | **6 Exchanges · 90 Products · 41 PIT Fields**: contract-consistent roll-adjusted indices `$adj_*`, total product OI `$total_product_oi`, full curve slope & butterfly curvature, 4 roll-adjusted industrial chain margins, **AkShare 99qh inventory + 100ppi spot basis**, **GM3 warehouse receipts**, and **external data plugins** |
| **Labeling & Rolling Learner** | Standard daily return targets | **Tradable Open-to-Open Volatility-Standardized $h$-Day Labels** ($h \in \{1, 5, 10, 20\}$, excluding untradable close-to-next-open gaps) + **21-trading-day expanding Qlib LightGBM** folds |
| **Statistical Referee & Governance** | Ranked primarily by predictive IC / ICIR with LLM-assisted review | **9-Gate Fail-Closed Referee + SQLite Sealed-Test Lock**: Newey-West $t$-stat, global multiple-testing haircut $\sqrt{2\ln N}$, cross-sectional orthogonalization vs. baseline/styles/library, $\|\rho\| \le 0.80$, second-half $\text{IC} > 0$, roll-day share $\le 60\%$, sector breadth $\ge 50\%$ |
| **Execution & Rebalancing** | Idealized local daily portfolio simulation | **GoldMiner (GM3) Real-Contract Backtesting**: rebalancing cadence locked to prediction horizon $h$ + off-cycle dominant contract rolling; passing factors auto-sync validation backtests to GM3 |
| **Gateway Sync & Fault Tolerance** | Static CLI configuration | **Live Reverse-Proxy Model Catalog & API-Key Whitelist Sync** from the mining console + response-level SHA-256 ledger checkpointing (`--resume-from`) |

---

## 3. Hierarchical Dual-Model Orchestration & Token Economics

<p align="center">
  <img src="docs/dual_model_architecture.svg" alt="FuturesQuant Hierarchical Dual-Model Pipeline" width="100%" />
</p>

| Tier | Compatible Backends | Core Responsibilities | Institutional Guardrails | Empirical Cost Share |
|---|---|---|---|---|
| **L1 · Research Supervisor**<br/>*(Strong Model)* | OpenAI / Responses API (GPT, Claude, Gemini) or Local Agent Inbox | **1. Project Initiation**: decomposes $D$ orthogonal commodity hypotheses grounded in sector drivers & available PIT fields;<br/>**2. Mid-Run Attribution**: audits full diagnostics and issues `CONTINUE / REDIRECT / STOP` to prune failed mechanisms;<br/>**3. Constrained Final Freeze**: reviews paired incremental RankIC among hard-gate survivors (`ACCEPT / REJECT`) | **Cannot override deterministic statistical gates**; physically isolated from sealed test data; never drafts bulk trial formulas | Fixed **3 calls / run**<br/>*(13,086 tokens / **8.0%** in a 48-candidate formal run)* |
| **L2 · Execution Worker**<br/>*(Fast Model)* | DeepSeek / Qwen / WorkBuddy Reverse Proxy or any low-cost OpenAI-compatible API | Translates branch plans into `template + params` specs; executes directed mutation, linear signal synthesis, and evidence formatting under `REDIRECT` constraints | Does not set macro direction or adjudicate statistical significance; bounded by strict call & token budgets | High-throughput execution<br/>*(20 calls / 150,823 tokens / **92.0%**)* |
| **L3 · Deterministic Referee**<br/>*(0-Token Local Engine)* | Python · AST · Qlib LightGBM · SQLite Audit · GM3 SDK | Capped grid expansion, AST anti-lookahead whitelist & canonical deduplication, 21-day expanding Qlib training, full diagnostics, 9 fail-closed gates, GM3 real-contract sync & sealed-test lock | Automatically fails closed in formal mode if any diagnostic component is missing | **0 Tokens** |

> **Empirical Benchmark (48-Candidate Full-Commodity Formal Run)**: After Round 1 (24 candidates), the Supervisor consumed ~8k tokens to diagnose that `$chain_margin × OI` variants failed across sectors while industry-neutral spot-basis + low-inventory signals succeeded, issuing a targeted `REDIRECT` toward 5-day basis smoothing to reduce turnover. Round 2 immediately lifted 798-day validation 5-day $\text{RankIC}$ from `0.0149` ($t=2.47$) to **`0.0215` ($t=3.44$, global multiple-testing adjusted $t_{\text{adj}}=+0.73$, 4/4 positive years, 4/5 positive commodity sectors, max library correlation `0.066`)**.

---

## 4. Futures Microstructure Data Stack & 9-Gate Fail-Closed Validation

### 4.1 41 Point-in-Time (PIT) Futures & Fundamental Fields

Every observation is gated by publication timestamp `available_at <= decision_cutoff` (default `19:00` CST decision, `next_open` execution):

- **Roll-Adjusted Continuous Series (7 fields)**: `$adj_open`, `$adj_high`, `$adj_low`, `$adj_close`, `$adj_settlement`, `$return` (same-contract compounded return free of roll gaps), `$is_roll_day`.
- **Full Term-Structure Curve & Aggregate Product Positioning (10 fields)**: `$term_structure`, full-curve log slope `$curve_slope`, butterfly curvature `$curve_curvature`, 20-day `$basis_momentum`, aggregate product open interest & volume `$total_product_oi` / `$total_product_volume`, `$dominant_oi_share`, `$days_to_expiry`, `$near_settlement`, `$far_settlement`.
- **Roll-Adjusted Cross-Product Industrial Chain Margins (1 field · 4 chains)**: `$chain_margin` covering blast-furnace steel margin (`RB - I - J`), soybean crush (`M + Y - B`), polyester (`TA - PX`), and MTO (`PP - MA`) computed on roll-adjusted settlement indices.
- **Multi-Source PIT Fundamentals (13+ fields)**:
  - **AkShare Full-History Sync**: 99qh weekly physical inventory (`$inventory`, `$inventory_chg_pct`, 52-week deseasonalized `$inventory_yoy`, 3-year causal percentile `$inventory_rank_3y`) + 100ppi daily spot price & basis (`$spot_price`, `$spot_basis_rate`, `$near_basis_rate`, `$spot_basis_chg20` with inverted-quote auto-correction and 8× glitch filtering).
  - **GoldMiner (GM3) Exchange Data**: daily registered warehouse receipts (`$receipt`, `$receipt_change`, `$receipt_chg_pct`) and top-20 member positioning.
  - **Extensible External Connector**: import Wind / Mysteel / Choice CSV, Parquet, or Excel tables (wide or long format) via Web UI or CLI with causal forward-filling, coverage thresholds, and a Python `register_fundamental_provider` plugin API.
- **Industry Neutralization & Sector Dummy Fields (6 fields)**: `$is_ferrous`, `$is_energy_chem`, `$is_agri`, `$is_nonferrous`, `$is_precious`, `$is_financial`, with `GROUP_ZSCORE`, `GROUP_DEMEAN`, and `GROUP_RANK` defaulting to canonical commodity sectors rather than exchanges.

### 4.2 9-Gate Fail-Closed Statistical Referee

A candidate enters the final supervisor shortlist (`eligible = True`) if and only if all deterministic gates pass simultaneously:

1. **Minimum Validation Coverage**: valid cross-sectional days $T \ge T_{\min}$ (default `60` in formal mode; ~798 days full validation).
2. **Minimum Tradable RankIC**: mean daily Spearman $\overline{\text{RankIC}} \ge 0.005$ on tradable open-to-open forward returns $R_{i,t}^{(h)} = O_{i,t+1+h}^{\text{adj}} / O_{i,t+1}^{\text{adj}} - 1$.
3. **Newey-West Autocorrelation-Robust Significance**: $t_{\text{NW}} \ge 1.96$ ($T \ge 120$).
4. **Global Multiple-Testing Haircut**: $t_{\text{adj}} = t_{\text{NW}} - \sqrt{2 \ln N_{\text{global}}} \ge 0$ across all cumulative trials $N_{\text{global}}$ evaluated on the active snapshot.
5. **Chronological Confirmation Half**: second-half validation $\overline{\text{RankIC}}_{\text{second\_half}} > 0$.
6. **Cross-Sectional Orthogonal Incremental Alpha**: residual $\overline{\text{RankIC}}(\varepsilon) > 0.001$ after per-date rank regression against baseline predictions, 20d momentum, 20d volatility, carry, and the nearest library factor (or positive paired retraining delta $\Delta\text{RankIC} > 0$).
7. **Library Correlation Ceiling**: $\max |\rho| \le 0.80$ against baseline and all prior library factors.
8. **Roll-Day Attribution Cap**: roll-day return contribution share $\le 60\%$.
9. **Cross-Sector Breadth**: positive RankIC across $\ge 50\%$ of active sectors when $\ge 4$ sectors are present (automatically adapted for single-sector targeted runs).

---

## 5. Interactive Research Workbench

### 5.1 Command Overview & System Telemetry
![Workbench Overview](docs/screenshots/overview.png)

### 5.2 Factor Mining Cockpit (Split Slider, Sector Pool Isolation & Reverse-Proxy Sync)
![Factor Mining Cockpit](docs/screenshots/mining_cockpit.png)

### 5.3 Supervisor Token Telemetry & Cost Planner
![Supervisor Token Monitor](docs/screenshots/token_monitor.png)

### 5.4 Point-in-Time Market & Fundamental Data Inventory
![Data Inventory](docs/screenshots/data_inventory.png)

### 5.5 AST-Canonicalized Factor Library & Horizon-Aligned GM3 Backtests
![Factor Library](docs/screenshots/factor_library.png)

---

## 6. Quick Start & CLI Reference (Windows / Python 3.12+)

```powershell
uv venv --python 3.12 .venv
$py = '.\.venv\Scripts\python.exe'
uv pip install --python $py -r requirements/futures.txt
uv pip install --python $py pytest httpx -r frontend-v2/backend/requirements.txt

cd frontend-v2
npm install
```

Copy `.env.example` to `.env` (or store credentials in Windows Credential Manager under `FuturesQuant/Supervisor`, `FuturesQuant/WorkBuddy/127.0.0.1:7864`, and `FuturesQuant/GM`). No proprietary market data, credentials, or factor databases are bundled in this repository.

```powershell
# Start FastAPI backend (127.0.0.1:8000) & Vite workbench (127.0.0.1:3000)
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe frontend-v2/backend/app.py
# In a second terminal:
cd frontend-v2; npm run dev
```

```powershell
# Sync AkShare 99qh full-history inventory + 100ppi daily spot/basis
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <snapshot/futures.yaml> --akshare-fundamentals

# Launch commodity-only (excluding CFFEX financials) dual-model mining (5-day horizon)
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <snapshot/futures.yaml> --agent --sectors commodity --horizon 5

# Launch single-sector targeted mining (e.g., Ferrous metals chain)
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <snapshot/futures.yaml> --agent --sectors 黑色系

# Sync validation-period horizon-aligned backtest to GoldMiner (GM3)
.\.venv\Scripts\python.exe -m quantaalpha.futures -c <snapshot/futures.yaml> --gm-val-sync --winner-run <run_id>

# Run all 126 automated unit & anti-leakage regression tests
.\.venv\Scripts\python.exe -m pytest tests/ -q
```

## 7. Documentation

- [Market Data Schema, Calendars & Dominant Contract Roll Policy](docs/futures_data_preparation.md)
- [Factor Operators, Volatility-Standardized Labels & Risk Sizing](docs/futures_research.md)
- [Execution Matching, Dual-Model Supervision Ledger & Web API](docs/futures_execution.md)
- [中文文档](README.md)

## 8. License, Acknowledgements & Disclaimer

Licensed under the [MIT License](LICENSE). Derived from [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha) (MIT License, [arXiv:2602.07085](https://arxiv.org/abs/2602.07085)). Optional local model gateway workflow is compatible with [WorkBuddy Manager](https://github.com/ithtelab/workbuddy-manager) (MIT License, deployed separately). Market data sync and real-contract backtesting integrate with the GoldMiner (GM3) Python SDK.

For quantitative finance research and engineering education only — **not investment advice**.
