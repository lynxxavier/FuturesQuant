"""Command line entry point for the futures research workflow."""

import argparse
import json
import sys
from contextlib import redirect_stdout

from quantaalpha.futures.prepare import prepare_futures_run


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run futures data preparation, research, matching or Agent evaluation")
    parser.add_argument("-c", "--config", required=True, help="Futures YAML config")
    parser.add_argument("--task-kind", choices=("prepare", "mining", "backtest"))
    parser.add_argument("--run-id", help="Unique output directory name")
    parser.add_argument("--expected-config-sha256", help="Reject a profile changed after dispatch")
    parser.add_argument("--research", action="store_true", help="Build factors, labels, predictions and order intents")
    parser.add_argument("--simulate", action="store_true", help="Simulate fills and daily settlement")
    parser.add_argument("--agent", action="store_true", help="Evaluate Agent candidates on the development window")
    parser.add_argument("--agent-budget", help="Per-run JSON overrides for the two model budgets")
    parser.add_argument("--agent-mode", choices=("single", "semi_auto"), help="Override research roles")
    parser.add_argument("--resume-from", help="Resume a paused semi-automatic run in a fresh directory")
    parser.add_argument("--direction", help="Research question for the QuantaAlpha loop")
    parser.add_argument("--sectors", help="Optional comma-separated sector filter (e.g. commodity, 黑色系, 能源化工)")
    parser.add_argument("--gm-sync", action="store_true", help="Download dated GM contracts and create a profile")
    parser.add_argument("--gm-fundamentals", action="store_true", help="Backfill GM warehouse receipts and member rankings into snapshot")
    parser.add_argument("--akshare-fundamentals", action="store_true", help="Sync AkShare 99qh full-history inventory and 100ppi spot/basis into snapshot")
    parser.add_argument("--import-fundamentals", help="Import external CSV/Parquet/Excel fundamental file or directory into snapshot")
    parser.add_argument("--start", help="First GM snapshot date (YYYY-MM-DD)")
    parser.add_argument("--end", help="Last GM snapshot date (YYYY-MM-DD)")
    parser.add_argument("--products", help="Optional comma-separated product filter, e.g. SHFE.RB,DCE.I")
    parser.add_argument("--snapshot-dir", help="New output folder for --gm-sync")
    parser.add_argument("--horizon", type=int, choices=(1, 5, 10, 20))
    parser.add_argument("--research-window", "--formal-window", nargs=4, metavar=("START", "TRAIN_END", "VALIDATION_END", "TEST_END"),
                        help="Use a task-specific trading window from the loaded snapshot")
    parser.add_argument("--splits", nargs=2, metavar=("TRAIN_END", "VALIDATION_END"))
    parser.add_argument("--gm-backtest", action="store_true", help="Run sealed predictions through GM MODE_BACKTEST")
    parser.add_argument("--gm-val-sync", action="store_true", help="Sync validation-period factor backtest into GM3 under GM_STRATEGY_ID")
    parser.add_argument("--candidate", help="Candidate ID (e.g. 00008) for --gm-val-sync")
    parser.add_argument("--factor-name", help="Individual factor name for --gm-val-sync")
    parser.add_argument("--factor-expression", help="Individual factor expression for --gm-val-sync")
    parser.add_argument("--winner-run", help="Completed development run whose factors should be frozen")
    parser.add_argument("--pipeline", action="store_true", help="Run Agent mining and GM backtest in sequence")
    args = parser.parse_args(argv)
    if args.gm_sync and (args.research_window or args.horizon):
        parser.error("Date overrides apply after sync")
    if args.gm_sync and (not args.start or not args.end):
        parser.error("--gm-sync requires --start and --end")
    if not args.gm_sync and any((args.start, args.end, args.products, args.snapshot_dir, args.splits)):
        parser.error("Snapshot arguments require --gm-sync")
    if sum(map(bool, (args.gm_sync, args.gm_fundamentals, args.akshare_fundamentals, args.import_fundamentals, args.gm_val_sync, args.pipeline, args.agent, args.gm_backtest, args.simulate))) > 1:
        parser.error("Choose a single operation. Use --pipeline for mining followed by GM.")
    if (args.agent_mode or args.resume_from or args.agent_budget) and not (args.agent or args.pipeline):
        parser.error("Agent options require --agent or --pipeline")
    if args.winner_run and not (args.gm_backtest or args.gm_val_sync):
        parser.error("--winner-run requires --gm-backtest or --gm-val-sync")
    try:
        if args.agent or args.pipeline:
            from pathlib import Path

            from dotenv import load_dotenv

            load_dotenv(Path(__file__).resolve().parents[2] / ".env")
        from quantaalpha.futures.config import load_futures_config

        config = load_futures_config(args.config)
        if args.pipeline and config.formal:
            parser.error("正式测试必须在终审通过后独立启动 --gm-backtest")
        if args.horizon and not config.formal:
            parser.error("Use a formal profile for --horizon")
        if args.research_window or args.horizon:
            from .windows import BOUNDARIES, apply_window, window_dates
            if not config.formal and not (args.research or args.simulate or args.agent or args.gm_backtest or args.pipeline):
                parser.error("--research-window requires a research, mining or backtest operation")
            values = window_dates(config)
            if args.research_window:
                values.update(zip(BOUNDARIES, args.research_window))
            if args.horizon:
                values["horizon"] = args.horizon
            supervised = (args.agent or args.pipeline) and (args.agent_mode or config.agent.mode) == "semi_auto"
            config = apply_window(config, values, mining=args.agent or args.pipeline, supervised=supervised,
                                  gm=args.gm_backtest or args.pipeline)
        if args.expected_config_sha256 and config.digest() != args.expected_config_sha256:
            raise ValueError("The futures configuration changed after dispatch")
        if args.sectors:
            from dataclasses import replace
            from .formal import resolve_sector_selection
            config = replace(config, sectors=resolve_sector_selection(args.sectors))
        if args.agent_mode:
            from dataclasses import replace
            config = replace(config, agent=replace(config.agent, mode=args.agent_mode))
        if args.agent_budget:
            from dataclasses import replace
            limits = json.loads(args.agent_budget)
            keys = {"max_calls", "worker_max_tokens", "supervisor_max_calls", "supervisor_max_tokens"}
            if (config.agent.mode != "semi_auto" or not isinstance(limits, dict) or limits.keys() - keys
                    or not all(type(value) is int and value > 0 for value in limits.values())):
                raise ValueError("Invalid semi-automatic model budget")
            config = replace(config, agent=replace(config.agent, **limits))
        with redirect_stdout(sys.stderr):
            if args.gm_sync:
                from .gm_data import sync_gm
                result = sync_gm(args.config, args.start, args.end, destination=args.snapshot_dir, splits=args.splits,
                                 products=args.products.split(",") if args.products else ())
            elif args.gm_fundamentals:
                from pathlib import Path
                import yaml
                from .config import read_config
                from .gm_fundamentals import sync_snapshot_fundamentals

                snap_dir = config.tables["bars"].parent
                # Pull full-history warehouse receipts by default so training & validation share uniform coverage.
                fund_res = sync_snapshot_fundamentals(snap_dir, include_rankings=False)
                if fund_res.get("rows", 0) > 0 and fund_res.get("path"):
                    cfg_path = Path(args.config).expanduser().resolve()
                    raw = read_config(cfg_path)
                    dest = Path(fund_res["path"]).resolve()
                    try:
                        rel = dest.relative_to(cfg_path.parent)
                        raw.setdefault("data", {})["fundamentals"] = rel.as_posix()
                    except ValueError:
                        raw.setdefault("data", {})["fundamentals"] = str(dest)
                    cfg_path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf8")
                result = {"run_id": args.run_id, "stage": "futures_fundamentals", "config": str(args.config), **fund_res}
            elif args.akshare_fundamentals:
                from pathlib import Path
                import yaml
                from .config import read_config
                from .akshare_fundamentals import sync_snapshot_akshare_fundamentals

                snap_dir = config.tables["bars"].parent
                ak_res = sync_snapshot_akshare_fundamentals(
                    snap_dir,
                    include_inventory=True,
                    include_spot_basis=True,
                    progress_cb=lambda m: print(m, file=sys.stderr, flush=True),
                )
                if ak_res.get("rows", 0) > 0 and ak_res.get("path"):
                    cfg_path = Path(args.config).expanduser().resolve()
                    raw = read_config(cfg_path)
                    dest = Path(ak_res["path"]).resolve()
                    try:
                        rel = dest.relative_to(cfg_path.parent)
                        raw.setdefault("data", {})["fundamentals"] = rel.as_posix()
                    except ValueError:
                        raw.setdefault("data", {})["fundamentals"] = str(dest)
                    cfg_path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf8")
                result = {"run_id": args.run_id, "stage": "futures_akshare_fundamentals", "config": str(args.config), **ak_res}
            elif args.import_fundamentals:
                from pathlib import Path
                import yaml
                from .config import read_config
                from .external_fundamentals import import_external_fundamentals

                snap_dir = config.tables["bars"].parent
                ext_res = import_external_fundamentals(snap_dir, args.import_fundamentals)
                if ext_res.get("rows", 0) > 0 and ext_res.get("path"):
                    cfg_path = Path(args.config).expanduser().resolve()
                    raw = read_config(cfg_path)
                    dest = Path(ext_res["path"]).resolve()
                    try:
                        rel = dest.relative_to(cfg_path.parent)
                        raw.setdefault("data", {})["fundamentals"] = rel.as_posix()
                    except ValueError:
                        raw.setdefault("data", {})["fundamentals"] = str(dest)
                    cfg_path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf8")
                result = {"run_id": args.run_id, "stage": "futures_external_fundamentals", "config": str(args.config), **ext_res}
            elif args.gm_val_sync:
                from .gm_backtest import sync_run_validation_to_gm
                target_run = args.winner_run or args.run_id
                if not target_run:
                    raise ValueError("--gm-val-sync 需要通过 --winner-run 指定挖掘运行 ID")
                result = sync_run_validation_to_gm(
                    config,
                    target_run,
                    candidate=args.candidate,
                    factor_name=args.factor_name,
                    expression=args.factor_expression,
                )
            elif args.pipeline:
                mining = prepare_futures_run(config, task_kind="mining", agent=True,
                                             direction=args.direction, run_id=args.run_id, resume_from=args.resume_from)
                result = mining
                if mining["status"] == "completed":
                    result = prepare_futures_run(config, task_kind="backtest", gm_backtest=True, winner_run=mining["run_id"])
                    result["mining_run_id"] = mining["run_id"]
            else:
                task_kind = args.task_kind or ("mining" if args.agent else "backtest"
                                               if args.simulate or args.gm_backtest else "prepare")
                result = prepare_futures_run(
                    config, task_kind=task_kind, run_id=args.run_id, direction=args.direction,
                    research=args.research, simulate=args.simulate, agent=args.agent,
                    gm_backtest=args.gm_backtest, winner_run=args.winner_run, resume_from=args.resume_from,
                )
    except (ValueError, OSError, ImportError) as err:
        print(f"Futures run failed: {err}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=True), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
