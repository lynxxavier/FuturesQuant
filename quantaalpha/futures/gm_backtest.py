"""Run only the frozen test predictions through a separate GM backtest process."""
from datetime import datetime, timezone
import json
import math
from collections import Counter
import os
import re
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pandas as pd

from .cache import fingerprint, market_hashes
from .gm_data import credentials
from .research import _write_json
from .results import artifact_path, read_manifest


def selection_profile(config):
    profile = config.resolved()
    # A free-text direction override has no effect on replay of frozen expressions.
    profile.pop("agent")
    if config.formal:
        # Historical contents are pinned separately so the snapshot may grow.
        for key in ("tables", "openings", "fundamentals", "data_version", "cash_settlements"):
            profile.pop(key)
    return fingerprint(profile)


def freeze_winner(config, run_id):
    source = read_manifest(config.output_dir, run_id)
    if source.get("status") != "completed" or source.get("task_kind") != "mining":
        raise ValueError("Choose a completed development run")
    cfg_file = config.output_dir / run_id / "config.json"
    if not config.sectors and cfg_file.is_file():
        try:
            saved_sectors = json.loads(cfg_file.read_text(encoding="utf-8")).get("sectors")
            if saved_sectors:
                from .formal import resolve_sector_selection
                config = replace(config, sectors=resolve_sector_selection(saved_sectors))
        except (OSError, ValueError):
            pass
    path = artifact_path(config.output_dir, run_id, source, "agent_report")
    report = json.loads(path.read_text(encoding="utf-8"))
    if not report.get("development_only") or source.get("selection_profile") != selection_profile(config):
        raise ValueError("The development profile does not match this GM replay")
    supervision = source.get("supervision")
    if supervision and (supervision.get("accepted") != report["selection"]
                        or supervision["decisions"][-1].get("action") != "ACCEPT"
                        or supervision["decisions"][-1].get("candidate") != report["selection"]):
        raise ValueError("主 Agent 未批准该候选")
    winner = next((t for t in report["trials"] if t["candidate"] == report["selection"]), None)
    if not winner or winner["status"] != "evaluated" or fingerprint(winner["expressions"]) != source.get("winner_sha256"):
        raise ValueError("The selected expressions have changed or are not evaluable")
    if config.formal:
        from .formal import approved, fixed_settings
        ticket = approved(config, source)
        if (ticket["profile"] != selection_profile(config) or ticket["candidate"] != winner["candidate"]
                or ticket["expressions"] != fingerprint(winner["expressions"])):
            raise ValueError("候选或正式研究参数已被修改")
        config = replace(config, training=fixed_settings(config.training, ticket["parameters"]))
    return replace(config, factors=replace(config.factors, expressions=winner["expressions"])), source


def audit_fills(fills, bars, dates, slippage):
    """Compare GM's stamped price against the following trade date, independently of its event clock."""
    next_date = dict(zip(dates, dates[1:]))
    price = bars.drop_duplicates(["contract_id", "trade_date"], keep="first").set_index(["contract_id", "trade_date"]).open
    matched = missing = 0
    for fill in fills:
        signal = pd.Timestamp(fill["created_at"]).date()
        opening = price.get((fill["symbol"].upper(), next_date.get(signal)))
        if opening is None or pd.isna(opening):
            missing += 1
            continue
        expected = opening * (1 + slippage if fill["side"] == 1 else 1 - slippage)
        matched += int(math.isclose(fill["price"], expected, rel_tol=1e-6, abs_tol=1e-5))
    return {"matched": matched, "missing": missing, "different": len(fills) - matched - missing}


def reconcile_orders(orders, fills):
    """Compare requested and executed lots by signal date, contract, side and position effect."""
    requested, executed = Counter(), Counter()
    for order in orders:
        requested[order["day"], order["symbol"], order["side"], order["action"]] += order["lots"]
    for fill in fills:
        day = str(pd.Timestamp(fill["created_at"]).date())
        side = {1: "buy", 2: "sell"}.get(fill["side"], "unknown")
        action = "open" if fill["position_effect"] == 1 else "close"
        executed[day, fill["symbol"], side, action] += int(fill["volume"])
    return dict(requested_lots=sum(requested.values()), filled_lots=sum(executed.values()),
                unmatched_groups=sum(requested[k] != executed[k] for k in requested.keys() | executed.keys()))


def run_gm_backtest(run_dir, config, data, manifest, source):
    credentials(backtest=True)
    if source and manifest["provenance"] != source["provenance"]:
        raise ValueError("The research code or dependencies changed after development. Re-run development first.")
    if config.formal and (not source or manifest.get("test_approval") != source["formal_approval"]["batch"]):
        raise ValueError("缺少正式测试授权")
    if source and not config.formal and market_hashes(manifest["inputs"]) != market_hashes(source["inputs"]):
        raise ValueError("GM input files have changed since mining. Create a new development run.")
    scores = pd.read_parquet(run_dir / manifest["files"]["predictions"])
    scores = scores.loc[scores.phase.eq("test")].copy()
    if scores.empty or scores.trade_date.nunique() < 2:
        raise ValueError("Need two or more test trading dates for next-bar GM execution")
    symbols = data.contracts.drop_duplicates("contract_id").set_index("contract_id").vendor_code.to_dict()
    universe = set(scores.leg_a.dropna()) | set(scores.leg_b.dropna())
    if not universe or any(not re.fullmatch(r"(SHFE|DCE|CZCE|INE|GFEX|CFFEX)\.[a-zA-Z]+\d{3,4}", symbols.get(k, ""))
                           or symbols[k].upper() != k.split("-")[0] for k in universe):
        raise ValueError("GM requires original vendor_code for every dated contract")
    if len({symbols[k] for k in universe}) != len(universe):
        raise ValueError("测试期内掘金合约代码重复，不能唯一映射")
    dates = sorted(set(scores.trade_date))
    _write_json(run_dir / "gm_request.json", {
        "start": str(dates[0]), "end": str(dates[-1]), "decision_time": config.decision_time.isoformat(),
        "symbols": {k: symbols[k] for k in sorted(universe)}, "match_mode": 0, "adjust": "none",
        "initial_cash": config.portfolio.initial_equity, "commission_ratio": config.gm.commission_ratio,
        "slippage_ratio": config.gm.slippage_ratio, "winner_run": source["run_id"] if source else None,
        "rebalance_every": max(1, int(config.label_horizon_days)),
    })
    manifest["files"]["gm_request"] = "gm_request.json"
    try:
        result = subprocess.run([sys.executable, "-B", "-m", "quantaalpha.futures.gm_strategy"],
                                env={**os.environ, "FQ_GM_RUN": str(run_dir)}, capture_output=True,
                                timeout=1800, cwd=Path(__file__).resolve().parents[2], check=False)
    except subprocess.TimeoutExpired as err:
        raise ValueError("GM backtest timed out without verified settlement") from err
    report_path = run_dir / "gm_report.json"
    if result.returncode or not report_path.is_file():
        # Never record the raw SDK log. It may include account information.
        error = run_dir / "gm_error.json"
        detail = json.loads(error.read_text(encoding="utf-8"))["error"] if error.is_file() else "no completion callback"
        raise ValueError(f"GM backtest failed ({result.returncode}): {detail}")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if report["decision_dates"] != [str(d) for d in dates[:-1]]:
        raise ValueError("GM missed test decision dates. No final performance was accepted.")
    if not report["order_count"]:
        raise ValueError("GM produced no orders. Check eligible contracts, signal coverage and lot sizes.")
    if not report["fill_count"]:
        raise ValueError("No GM executions received. Inspect GM order rejections.")
    fills = json.loads((run_dir / "gm_fills.json").read_text(encoding="utf-8"))
    orders = json.loads((run_dir / "gm_orders.json").read_text(encoding="utf-8"))
    equity = json.loads((run_dir / "gm_equity.json").read_text(encoding="utf-8"))
    if [row["trade_date"] for row in equity] != [str(d) for d in dates]:
        raise ValueError("Incomplete daily GM account snapshots")
    report["equity_return"] = equity[-1]["equity"] / config.portfolio.initial_equity - 1
    report["equity_verified"] = math.isclose(report["indicator"]["pnl_ratio"], report["equity_return"], abs_tol=1e-7)
    report["order_audit"] = reconcile_orders(orders, fills)
    aliases = {symbols[k].upper(): k for k in universe}
    dated_fills = [dict(f, symbol=aliases.get(f["symbol"].upper(), f["symbol"])) for f in fills]
    report["next_open_audit"] = audit_fills(dated_fills, data.bars, dates, config.gm.slippage_ratio)
    _write_json(report_path, report)
    manifest["files"].update(gm_report="gm_report.json", gm_orders="gm_orders.json",
                             gm_fills="gm_fills.json", gm_equity="gm_equity.json")
    manifest["summary"].update(return_source="gm.MODE_BACKTEST", gm_net_return=report["indicator"]["pnl_ratio"],
                               gm_orders=report["order_count"], gm_fills=report["fill_count"],
                               gm_rejections=report["rejections"], account_mode="gm_backtest",
                               next_open_audit=report["next_open_audit"],
                               execution_verified=bool(fills) and report["next_open_audit"]["matched"] == len(fills)
                               and not report["rejections"] and report["equity_verified"]
                               and not report["order_audit"]["unmatched_groups"])


_GM_SYMBOL_RE = re.compile(r"(SHFE|DCE|CZCE|INE|GFEX|CFFEX)\.[a-zA-Z]+\d{3,4}")


def is_gm_backtest_eligible(config, data) -> bool:
    """Return True when the snapshot is a real GM daily snapshot eligible for GM MODE_BACKTEST sync."""
    if not str(getattr(config, "data_version", "") or "").startswith("gm-daily-"):
        return False
    if getattr(config, "execution_session", None) != "next_open":
        return False
    if data is None or getattr(data, "contracts", None) is None or data.contracts.empty:
        return False
    sample_codes = data.contracts["vendor_code"].dropna().astype(str).head(20)
    return bool(len(sample_codes) and sample_codes.map(lambda s: bool(_GM_SYMBOL_RE.fullmatch(s))).any())


def run_gm_validation_backtest(
    target_dir: str | Path,
    config,
    data,
    *,
    candidates_path: str | Path | None = None,
    config_path: str | Path | None = None,
    candidate: str | None = None,
    factor_name: str | None = None,
    expressions: dict[str, str] | None = None,
    strategy_name: str = "因子挖掘回测",
    rebalance_every: int | None = None,
    timeout: int = 1200,
) -> dict:
    """Sync a factor's full validation-period backtest into GM3 under GM_STRATEGY_ID (zero test leakage).

    Strictly filters predictions to ``phase == 'validation'`` and enforces ``max(trade_date) <= validation_end``.
    Writes ``gm_validation_*`` artifacts inside ``target_dir`` without touching sealed test-set artifacts.
    """
    target_dir = Path(target_dir).resolve()
    _, strategy_id = credentials(backtest=True)
    pred_path = target_dir / "predictions.parquet"
    if not pred_path.is_file():
        raise ValueError(f"缺少验证期预测文件: {pred_path}")
    scores = pd.read_parquet(pred_path)
    scores = scores.loc[scores.phase.eq("validation")].copy()
    if scores.empty or scores.trade_date.nunique() < 2:
        raise ValueError("验证期交易日不足 2 天，无法同步掘金回测")
    dates = sorted(set(scores.trade_date))
    if config.validation_end is not None and max(dates) > config.validation_end:
        raise ValueError("检测到验证期预测越界至封存测试集，拒绝执行掘金验证同步")

    if candidates_path is None:
        for cand_try in (target_dir / "contract_candidates.parquet", target_dir.parent.parent / "contract_candidates.parquet"):
            if cand_try.is_file():
                candidates_path = cand_try
                break
    if candidates_path is None or not Path(candidates_path).is_file():
        raise ValueError("缺少 contract_candidates.parquet，无法构造掘金合约映射")

    symbols = data.contracts.drop_duplicates("contract_id").set_index("contract_id").vendor_code.to_dict()
    universe = set(scores.leg_a.dropna()) | set(scores.leg_b.dropna())
    if not universe or any(
        not _GM_SYMBOL_RE.fullmatch(str(symbols.get(k, "")))
        or str(symbols[k]).upper() != str(k).split("-")[0]
        for k in universe
    ):
        raise ValueError("验证期存在非掘金标准合约代码，无法同步掘金回测")
    if len({symbols[k] for k in universe}) != len(universe):
        raise ValueError("验证期内掘金合约代码重复，不能唯一映射")

    if config_path is None:
        cfg_out = target_dir / "gm_validation_config.json"
        _write_json(cfg_out, config.resolved())
        config_path = cfg_out

    rebal_period = max(1, int(rebalance_every if rebalance_every is not None else getattr(config, "label_horizon_days", 1)))
    req_file = target_dir / "gm_validation_request.json"
    _write_json(req_file, {
        "phase": "validation",
        "artifact_prefix": "gm_validation_",
        "config_path": str(Path(config_path).resolve()),
        "predictions_path": str(pred_path.resolve()),
        "candidates_path": str(Path(candidates_path).resolve()),
        "start": str(dates[0]),
        "end": str(dates[-1]),
        "decision_time": config.decision_time.isoformat(),
        "symbols": {k: symbols[k] for k in sorted(universe)},
        "match_mode": 0,
        "adjust": "none",
        "initial_cash": config.portfolio.initial_equity,
        "commission_ratio": config.gm.commission_ratio,
        "slippage_ratio": config.gm.slippage_ratio,
        "rebalance_every": rebal_period,
        "candidate": candidate,
        "factor_name": factor_name,
        "strategy_name": strategy_name,
        "expressions": expressions or {},
    })

    report_path = target_dir / "gm_validation_report.json"
    err_path = target_dir / "gm_validation_error.json"
    report_path.unlink(missing_ok=True)
    err_path.unlink(missing_ok=True)

    try:
        result = subprocess.run(
            [sys.executable, "-B", "-m", "quantaalpha.futures.gm_strategy"],
            env={**os.environ, "FQ_GM_RUN": str(target_dir), "FQ_GM_REQUEST": req_file.name},
            capture_output=True,
            timeout=timeout,
            cwd=Path(__file__).resolve().parents[2],
            check=False,
        )
    except subprocess.TimeoutExpired as err:
        raise ValueError("掘金验证期回测同步超时") from err

    if result.returncode or not report_path.is_file():
        detail = json.loads(err_path.read_text(encoding="utf-8")).get("error") if err_path.is_file() else "no completion callback"
        raise ValueError(f"掘金验证期回测失败 ({result.returncode}): {detail}")

    report = json.loads(report_path.read_text(encoding="utf-8"))
    fills = json.loads((target_dir / "gm_validation_fills.json").read_text(encoding="utf-8"))
    orders = json.loads((target_dir / "gm_validation_orders.json").read_text(encoding="utf-8"))
    equity = json.loads((target_dir / "gm_validation_equity.json").read_text(encoding="utf-8"))

    eq_ret = (equity[-1]["equity"] / config.portfolio.initial_equity - 1.0) if equity else None
    ind = report.get("indicator") or {}
    eq_verified = bool(
        eq_ret is not None and "pnl_ratio" in ind
        and math.isclose(float(ind["pnl_ratio"]), float(eq_ret), abs_tol=1e-6)
    )
    order_audit = reconcile_orders(orders, fills)
    aliases = {symbols[k].upper(): k for k in universe}
    dated_fills = [dict(f, symbol=aliases.get(str(f["symbol"]).upper(), f["symbol"])) for f in fills]
    next_open_audit = audit_fills(dated_fills, data.bars, dates, config.gm.slippage_ratio)
    exec_verified = bool(
        fills and next_open_audit["matched"] == len(fills)
        and not report.get("rejections") and eq_verified
        and not order_audit["unmatched_groups"]
    )

    report.update({
        "phase": "validation",
        "strategy_id": strategy_id,
        "strategy_name": strategy_name,
        "synced_to_gm": True,
        "synced_at": datetime.now(timezone.utc).isoformat(),
        "start": str(dates[0]),
        "end": str(dates[-1]),
        "equity_return": eq_ret,
        "equity_verified": eq_verified,
        "order_audit": order_audit,
        "next_open_audit": next_open_audit,
        "execution_verified": exec_verified,
    })
    _write_json(report_path, report)
    return {
        "status": "synced",
        "phase": "validation",
        "strategy_id": strategy_id,
        "strategy_name": strategy_name,
        "candidate": candidate,
        "factor_name": factor_name,
        "start": str(dates[0]),
        "end": str(dates[-1]),
        "pnl_ratio": ind.get("pnl_ratio"),
        "pnl_ratio_annual": ind.get("pnl_ratio_annual"),
        "sharpe_ratio": ind.get("sharpe_ratio"),
        "max_drawdown": ind.get("max_drawdown"),
        "win_ratio": ind.get("win_ratio"),
        "order_count": report.get("order_count"),
        "fill_count": report.get("fill_count"),
        "rejections": report.get("rejections"),
        "rebalance_every": report.get("rebalance_every", rebal_period),
        "rebalance_days": report.get("rebalance_days"),
        "roll_events": report.get("roll_events"),
        "execution_verified": exec_verified,
        "synced_at": report["synced_at"],
        "report_path": str(report_path),
    }


def sync_run_validation_to_gm(
    config,
    run_id: str,
    *,
    candidate: str | None = None,
    factor_name: str | None = None,
    expression: str | None = None,
    strategy_name: str = "因子挖掘回测",
    rebalance_every: int | None = None,
    preloaded_data=None,
) -> dict:
    """On-demand sync of a historical mining run's approved factor (or single factor expression) into GM3."""
    from .factors import build_factors
    from .market_data import load_fundamentals, load_market_data, load_opening_prices
    from .research import write_research_results
    from .results import read_manifest, run_directory
    from .universe import build_universe

    run_dir = run_directory(config.output_dir, run_id)
    manifest = read_manifest(config.output_dir, run_id)
    cfg_file = run_dir / "config.json"
    if not config.sectors and cfg_file.is_file():
        try:
            saved_sectors = json.loads(cfg_file.read_text(encoding="utf-8")).get("sectors")
            if saved_sectors:
                from .formal import resolve_sector_selection
                config = replace(config, sectors=resolve_sector_selection(saved_sectors))
        except (OSError, ValueError):
            pass
    data = preloaded_data if preloaded_data is not None else load_market_data(config)
    if not is_gm_backtest_eligible(config, data):
        raise ValueError("当前快照不是掘金日线快照，无法同步到掘金量化")

    cand_file = run_dir / "contract_candidates.parquet"
    rw = manifest.get("research_window") or {}
    if rw.get("validation_end"):
        from datetime import date as _date
        config = replace(
            config,
            start_date=_date.fromisoformat(rw["start_date"]) if rw.get("start_date") else config.start_date,
            train_end=_date.fromisoformat(rw["train_end"]) if rw.get("train_end") else config.train_end,
            validation_end=_date.fromisoformat(rw["validation_end"]),
            label_horizon_days=int(rw.get("horizon") or config.label_horizon_days),
        )

    # Mode 1: Single factor expression from library -> compute isolated validation predictions & sync
    if expression and factor_name:
        slug = re.sub(r"[^A-Za-z0-9_-]+", "_", factor_name).strip("_")[:48] or "factor"
        target_dir = run_dir / "gm_val_factors" / slug
        target_dir.mkdir(parents=True, exist_ok=True)
        single_cfg = replace(config, factors=replace(config.factors, expressions={factor_name: expression}, min_valid_factors=1))
        u_start = (
            single_cfg.formal.warmup_start
            if single_cfg.formal
            else (min(min(data.bars["trade_date"]), single_cfg.start_date) if single_cfg.start_date else None)
        )
        universe = build_universe(data, replace(single_cfg, start_date=u_start, end_date=single_cfg.validation_end))
        if not cand_file.is_file():
            universe.candidates.to_parquet(target_dir / "contract_candidates.parquet", index=False)
            cand_use = target_dir / "contract_candidates.parquet"
        else:
            cand_use = cand_file
        openings_pair = load_opening_prices(single_cfg, data)
        fundamentals_pair = load_fundamentals(single_cfg)
        panel = build_factors(universe, single_cfg, fundamentals=fundamentals_pair[0]).between(single_cfg.start_date, single_cfg.validation_end)
        valid_inputs = {
            k: v for k, v in (manifest.get("inputs") or {}).items()
            if isinstance(v, dict) and "sha256" in v
        }
        rec = dict(task_kind="mining", inputs=valid_inputs, files={}, summary={},
                   provenance=manifest.get("provenance"))
        write_research_results(
            target_dir, data, universe, single_cfg, rec,
            panel=panel, prepared=(fundamentals_pair, openings_pair),
        )
        summary = run_gm_validation_backtest(
            target_dir, single_cfg, data,
            candidates_path=cand_use,
            candidate=candidate or slug,
            factor_name=factor_name,
            expressions={factor_name: expression},
            strategy_name=strategy_name,
            rebalance_every=rebalance_every,
        )
        val_sync = dict((manifest.get("summary") or {}).get("gm_validation_factors") or {})
        val_sync[factor_name] = summary
        manifest.setdefault("summary", {})["gm_validation_factors"] = val_sync
        _write_json(run_dir / "manifest.json", manifest)
        return summary

    # Mode 2: Existing run winner or specific candidate folder
    approval = manifest.get("formal_approval") or {}
    sup = manifest.get("supervision") or {}
    chosen = candidate or approval.get("candidate") or sup.get("accepted")
    target_dir = (run_dir / "trials" / chosen) if (chosen and (run_dir / "trials" / chosen / "predictions.parquet").is_file()) else run_dir
    if not (target_dir / "predictions.parquet").is_file():
        raise ValueError(f"运行 {run_id} 缺少验证期预测文件，无法同步掘金回测")

    exprs = None
    name_out = factor_name or chosen or run_id
    agent_rep = run_dir / "agent_report.json"
    if agent_rep.is_file():
        rep = json.loads(agent_rep.read_text(encoding="utf-8"))
        trial_match = next((t for t in rep.get("trials") or [] if t.get("candidate") == (chosen or rep.get("selection"))), None)
        if trial_match:
            exprs = trial_match.get("expressions")
            name_out = factor_name or trial_match.get("name") or name_out

    summary = run_gm_validation_backtest(
        target_dir, config, data,
        candidates_path=cand_file if cand_file.is_file() else None,
        config_path=cfg_file if cfg_file.is_file() else None,
        candidate=chosen,
        factor_name=name_out,
        expressions=exprs,
        strategy_name=strategy_name,
        rebalance_every=rebalance_every,
    )
    if target_dir != run_dir:
        for suffix in ("report.json", "equity.json", "orders.json", "fills.json"):
            src = target_dir / f"gm_validation_{suffix}"
            if src.is_file():
                shutil.copy2(src, run_dir / f"gm_validation_{suffix}")
    manifest.setdefault("files", {}).update(
        gm_validation_report="gm_validation_report.json",
        gm_validation_equity="gm_validation_equity.json",
        gm_validation_orders="gm_validation_orders.json",
        gm_validation_fills="gm_validation_fills.json",
    )
    manifest.setdefault("summary", {})["gm_validation_sync"] = summary
    _write_json(run_dir / "manifest.json", manifest)
    return summary
