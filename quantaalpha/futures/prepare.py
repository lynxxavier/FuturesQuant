"""Build and publish one isolated futures data-preparation run."""

import json
import re
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from time import sleep
from uuid import uuid4

from quantaalpha.futures.config import FuturesConfig, load_futures_config


def _publish_manifest(run_dir: Path, manifest: dict) -> None:
    temporary = run_dir / f".manifest-{uuid4().hex}.tmp"
    try:
        temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for attempt in range(5):
            try:
                temporary.replace(run_dir / "manifest.json")
                return
            except PermissionError as err:
                # On Windows, a concurrent status read can briefly block replacement.
                if attempt == 4 or getattr(err, "winerror", None) not in (5, 32, 33):
                    raise
                sleep(0.02 * (attempt + 1))
    finally:
        temporary.unlink(missing_ok=True)


def prepare_futures_run(
    config: str | Path | FuturesConfig, *, task_kind: str = "prepare", run_id: str | None = None,
    research: bool = False, simulate: bool = False, agent: bool = False,
    gm_backtest: bool = False, winner_run: str | None = None, stop_event=None, direction=None,
    resume_from: str | None = None,
) -> dict:
    # Keep config validation and CLI discovery usable before importing the dataframe stack.
    from quantaalpha.futures.market_data import load_market_data
    from quantaalpha.futures.universe import build_universe
    from quantaalpha.futures.cache import provenance
    from quantaalpha.futures.windows import window_dates

    if not isinstance(config, FuturesConfig):
        config = load_futures_config(config)
    if task_kind not in ("prepare", "mining", "backtest"):
        raise ValueError("task_kind must be prepare, mining or backtest")
    if config.formal:
        from .formal import guard, snapshot_check, begin_access, history_digest
        mode = "gm" if gm_backtest else "simulation" if simulate else "agent" if agent else "research" if research else "prepare"
        guard(config, mode, winner=winner_run)
        if not gm_backtest:
            task_kind = "mining"
    if agent and task_kind != "mining":
        raise ValueError("The futures Agent runs only in the development mining workflow")
    if agent:
        from .config import validate_mining_mode
        validate_mining_mode(config.agent)
    if resume_from:
        from .results import read_manifest
        if not agent or config.agent.mode != "semi_auto":
            raise ValueError("续跑仅支持半自动研究")
        prior = read_manifest(config.output_dir, resume_from)
        if prior.get("status") != "paused" or not prior.get("supervision"):
            raise ValueError("请选择已暂停的半自动任务")
        direction = direction or prior["supervision"]["direction"]
    if direction:
        if not agent:
            raise ValueError("A research direction is only valid with --agent")
        config = replace(config, agent=replace(config.agent, direction=direction))
    source = None
    if winner_run and not gm_backtest:
        raise ValueError("--winner-run requires --gm-backtest")
    if gm_backtest:
        if task_kind != "backtest" or simulate or agent:
            raise ValueError("GM backtest runs separately from mining and local simulation")
        if winner_run:
            from .gm_backtest import freeze_winner
            config, source = freeze_winner(config, winner_run)
    if gm_backtest and config.execution_session != "next_open":
        raise ValueError("GM daily execution requires next_open")
    if simulate and config.data_version.startswith("gm-daily-"):
        raise ValueError("GM daily snapshots use --gm-backtest for performance, and --research for signal diagnostics")
    research = research or simulate or agent or gm_backtest
    if research and (config.train_end is None or config.validation_end is None or config.test_end is None):
        raise ValueError("Set research.train_end, validation_end and test_end before running futures research")
    run_id = uuid4().hex if run_id is None else run_id
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", run_id):
        raise ValueError("run_id must be 1 to 64 ASCII letters, digits, underscores or hyphens")

    run_dir = config.output_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    manifest = {
        "run_id": run_id,
        "run_dir": str(run_dir),
        "task_kind": task_kind,
        "stage": "futures_gm" if gm_backtest else "futures_agent" if agent else "futures_simulation" if simulate else "futures_research" if research else "futures_preparation",
        "asset_class": "futures",
        "config_sha256": config.digest(),
        "research_window": window_dates(config) if research or config.formal else None,
        "data_version": config.data_version,
        "rules_version": config.rules_version,
        "provenance": provenance(config.seed),
        "started_at": datetime.now(timezone.utc).isoformat(),
        "status": "running",
        "progress": {"phase": "data", "progress": 10, "message": "正在校验合约行情与历史规则"},
    }
    if resume_from:
        manifest["resume_from"] = resume_from
    _publish_manifest(run_dir, manifest)
    try:
        (run_dir / "config.json").write_text(
            json.dumps(config.resolved(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        data = load_market_data(config)
        manifest["inputs"] = data.inputs
        universe_config = config
        if config.formal:
            end = config.test_end if gm_backtest else config.validation_end
            snapshot_check(config, data, end)
            if gm_backtest:
                from .market_data import load_fundamentals, load_opening_prices
                from .cache import fingerprint
                from .gm_data import credentials
                ticket = source["formal_approval"]
                if (ticket["provenance"] != fingerprint(manifest["provenance"]) or
                        ticket["history"] != history_digest(config, data, (load_fundamentals(config), load_opening_prices(config, data)))):
                    raise ValueError("冻结前行情、规则、源码或依赖已变化，禁止解封")
                credentials(backtest=True)
                begin_access(config, run_id, test_ticket=ticket["batch"])
                manifest["test_approval"] = ticket["batch"]
            else:
                manifest["reused_reviews"] = begin_access(config, run_id, development=True)
            universe_config = replace(config, start_date=config.formal.warmup_start,
                                      end_date=config.test_end if gm_backtest else config.validation_end)
        elif research and task_kind == "mining":
            until = min(config.end_date or config.validation_end, config.validation_end)
            universe_config = replace(config, end_date=until)
        if research and not config.formal and config.start_date is not None:
            first_input = min(data.bars["trade_date"])
            universe_config = replace(universe_config, start_date=min(first_input, config.start_date))
        results = build_universe(data, universe_config)
        candidates, universe, coverage = results.candidates, results.universe, results.coverage
        if config.start_date is not None:
            candidates = candidates.loc[candidates["trade_date"].ge(config.start_date)]
            universe = universe.loc[universe["trade_date"].ge(config.start_date)]
            coverage = coverage.loc[coverage["trade_date"].ge(config.start_date)]
        candidates.to_parquet(run_dir / "contract_candidates.parquet", index=False, engine="pyarrow")
        universe.to_parquet(run_dir / "universe.parquet", index=False, engine="pyarrow")
        coverage.to_csv(run_dir / "coverage.csv", index=False, encoding="utf-8-sig")

        observed_exchanges = set(coverage.loc[coverage["input_contracts"].gt(0), "exchange"])
        selected = universe.loc[universe["target_contract"].notna()]
        manifest["summary"] = {
            "decision_days": int(coverage["trade_date"].nunique()),
            "candidate_rows": len(candidates),
            "selected_product_days": len(selected),
            "selected_products": int(selected["product_id"].nunique()),
            "exchanges_without_bars": sorted(set(config.exchanges) - observed_exchanges),
        }
        manifest["files"] = {
            "config": "config.json",
            "contract_candidates": "contract_candidates.parquet",
            "universe": "universe.parquet",
            "coverage": "coverage.csv",
        }
        manifest["progress"] = {
            "phase": "agent" if agent else "simulation" if simulate else "research" if research else "publishing",
            "progress": 45 if research else 90,
            "message": "正在验证 Agent 候选" if agent else "正在进行撮合与结算" if simulate
            else "正在计算因子和训练模型" if research else "正在归档合约映射",
        }
        _publish_manifest(run_dir, manifest)
        if agent:
            from quantaalpha.futures.agent import run_futures_agent

            from .gm_backtest import selection_profile
            from .cache import fingerprint
            run_futures_agent(run_dir, data, results, config, manifest, stop_event=stop_event)
            report = json.loads((run_dir / "agent_report.json").read_text(encoding="utf-8"))
            winner = next(t for t in report["trials"] if t["candidate"] == report["selection"])
            manifest.update(selection_profile=selection_profile(config), winner_sha256=fingerprint(winner["expressions"]))
        elif research:
            from quantaalpha.futures.research import write_research_results

            write_research_results(run_dir, data, results, config, manifest, simulate=simulate)
            if gm_backtest:
                from .gm_backtest import run_gm_backtest
                manifest["progress"] = {"phase": "gm", "progress": 80, "message": "掘金正在回测封存测试区间"}
                _publish_manifest(run_dir, manifest)
                run_gm_backtest(run_dir, config, data, manifest, source)
    except Exception as err:
        if agent and config.agent.mode == "semi_auto":
            from .ledger import ResearchPaused, ResearchStopped
            if isinstance(err, (ResearchPaused, ResearchStopped)):
                status = "paused" if isinstance(err, ResearchPaused) else "stopped"
                manifest.update(status=status, finished_at=datetime.now(timezone.utc).isoformat())
                manifest["progress"].update(phase=status, message=str(err))
                _publish_manifest(run_dir, manifest)
                return manifest
        _publish_manifest(run_dir, {**manifest, "status": "failed", "error": str(err),
                                    "finished_at": datetime.now(timezone.utc).isoformat()})
        raise

    manifest["status"] = "completed"
    manifest["progress"] = {"phase": "completed", "progress": 100, "message": "期货任务完成"}
    manifest["finished_at"] = datetime.now(timezone.utc).isoformat()
    _publish_manifest(run_dir, manifest)
    return manifest
