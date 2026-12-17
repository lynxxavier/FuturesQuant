# FuturesQuant

A futures-only factor mining system. All profiles require `asset_class: futures`. Runs remain readable across code changes. Repeat the development run when provenance no longer matches before resuming or replaying a winner.

GM supplies historical contract snapshots and daily futures bars and performs the final backtest. The QuantaAlpha loop develops factors with Qlib and LightGBM on the training and validation windows.

Use Python 3.12 and a logged-in GM terminal. Set GM_TOKEN and GM_STRATEGY_ID locally or use Windows Credential Manager. The dashboard defaults to `configs/futures.formal.yaml`. Use `--research` for diagnostics through the end of validation. The example below uses a separate short pilot. Data is machine-local. Generate a fresh snapshot in a new folder as needed.

~~~powershell
python -m pip install -r requirements/futures.txt
$s = python -m quantaalpha.futures -c configs/futures.yaml --gm-sync --start 2026-01-05 --end 2026-03-31 | ConvertFrom-Json
python -m quantaalpha.futures -c $s.config --gm-backtest
~~~

On Windows, keep the configured `workbuddy-manager` installation next to `FuturesQuant`. Enable `WB_FUTURESQUANT_EMBED=1` in the manager's `.env` and restart the manager if it is running. Run `.\start-web.ps1` from the FuturesQuant root to start or reuse the local services. Open [WorkBuddy in FuturesQuant](http://127.0.0.1:3000/#workbuddy) and sign in through WorkBuddy.

The default profile uses `agent.mode: semi_auto`. Configure the supervisor in the local futures mining page using a Chat Completions or Responses endpoint. Both services may charge for requests. The supervisor plans the experiment, reviews the second round and accepts or rejects the top eligible candidate based on rolling validation, sector stability and incremental evidence. WorkBuddy handles the execution steps. Use `--agent --resume-from RUN_ID` for paused runs and `--gm-backtest --winner-run RUN_ID` separately once the reserved test period has ended and its snapshot is complete. Single-model and automatic pipeline modes are limited to pilots. The GM runner only permits MODE_BACKTEST. Check the next-open audit alongside the GM results.

- [Market data and contract selection](docs/futures_data_preparation.md)
- [Factors, labels, and sizing](docs/futures_research.md)
- [Execution, Agent, and Web dashboard](docs/futures_execution.md)

FuturesQuant is based on [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha). [Upstream paper](https://arxiv.org/abs/2602.07085) · [中文](README.md)
