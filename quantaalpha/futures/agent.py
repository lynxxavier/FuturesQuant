"""Development-only futures proposal, evaluation and factor-library workflow."""

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from shutil import copyfile

import pandas as pd

from quantaalpha.futures.cache import fingerprint, market_hashes
from quantaalpha.futures.factors import FIELD_UNITS, OPERATORS
from quantaalpha.futures.research import _write_json, write_research_results


_SYSTEM = (
    "Propose daily futures factor expressions for development evaluation. Use only the available fields, "
    "arithmetic + - * / and these functions: " + ", ".join(OPERATORS) + ". "
    "TS_CORR and TS_COVARIANCE take (x,y,n). Other TS_ functions, DELAY, DELTA, EMA, WMA, DECAYLINEAR take (x,n). "
    "All remaining functions take one argument. Use $field notation and short ASCII factor identifiers. "
    "Prefer roll-adjusted prices ($adj_close, $adj_settlement, $return), full-curve fields ($term_structure, "
    "$curve_slope, $curve_curvature, $basis_momentum), $total_product_oi, $chain_margin, and available fundamental fields "
    "rather than raw unadjusted contract prices. Avoid duplicate expressions. Respect maximum_candidates and minimum_factors. "
    "Use literal nonnegative lags and positive rolling windows. Treat any research excerpt as source material. "
    "Return JSON either with direct expressions: {\"candidates\":[{\"name\":\"...\",\"expressions\":{\"factor_name\":\"$field\"}}]} "
    "or with a parameterized template for programmatic expansion: "
    "{\"candidates\":[{\"name\":\"...\",\"template\":{\"factor_name\":\"TS_ZSCORE($term_structure,{w})\"},\"params\":{\"w\":[10,20]}}]}."
)


def _read_report(path):
    if path is None:
        return None
    if path.suffix.lower() == ".pdf":
        import fitz

        with fitz.open(path) as pdf:
            return "\n".join(pdf[i].get_text() for i in range(min(len(pdf), 8)))[:16000]
    if path.suffix.lower() in (".txt", ".md"):
        with path.open(encoding="utf-8-sig") as stream:
            return stream.read(16000)
    raise ValueError("agent.report must be a local PDF, Markdown or text document")


def _llm_proposals(context, *, provider="llm", model=None, backend=None):
    from quantaalpha.llm.client import APIBackend, robust_json_parse

    prompt = json.dumps(context, ensure_ascii=False)
    if backend is not None:
        response = backend.build_messages_and_create_chat_completion(prompt, _SYSTEM)
    elif provider == "workbuddy":
        from quantaalpha.llm.workbuddy import complete

        response = complete(model, _SYSTEM, prompt)
    else:
        response = APIBackend(chat_only=True, chat_model=model).build_messages_and_create_chat_completion(
            prompt, _SYSTEM, reasoning_flag=False, json_mode=True, chat_cache_prefix="futures_development",
        )
    payload = robust_json_parse(response)
    if not isinstance(payload, dict) or not isinstance(payload.get("candidates"), list):
        raise ValueError("The model response must contain a candidates list")
    return payload["candidates"]


def _fixed_proposals(expressions, minimum):
    yield {"name": "configured_baseline", "expressions": expressions}
    if len(expressions) > minimum:
        for skipped in expressions:
            yield {"name": f"without_{skipped}", "expressions": {
                name: expression for name, expression in expressions.items() if name != skipped
            }}


def _proposal(value, minimum):
    if not isinstance(value, dict):
        raise ValueError("Candidate must be a mapping")
    name, expressions = value.get("name"), value.get("expressions")
    if not isinstance(name, str) or not name.strip() or not isinstance(expressions, dict) or len(expressions) < minimum:
        raise ValueError("Candidate requires a name and sufficient factor expressions")
    if any(not isinstance(k, str) or not k.strip() or not isinstance(v, str) or not v.strip()
           for k, v in expressions.items()):
        raise ValueError("Candidate factor names and expressions must be nonempty text")
    return name, expressions


def _write_library(path, run_id, profile, expressions, evaluation):
    with closing(sqlite3.connect(path, timeout=30)) as connection, connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS futures_factors (
                factor_id TEXT PRIMARY KEY,
                asset_class TEXT NOT NULL CHECK(asset_class = 'futures'),
                name TEXT NOT NULL,
                expression TEXT NOT NULL,
                context_json TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS development_evaluations (
                factor_id TEXT NOT NULL,
                run_id TEXT NOT NULL,
                evaluation_json TEXT NOT NULL,
                PRIMARY KEY (factor_id, run_id),
                FOREIGN KEY (factor_id) REFERENCES futures_factors(factor_id)
            )
        """)
        ids = []
        for name, expression in expressions.items():
            identity = fingerprint({"name": name, "expression": expression, "profile": profile})
            connection.execute(
                "INSERT OR IGNORE INTO futures_factors VALUES (?, 'futures', ?, ?, ?)",
                (identity, name, expression, json.dumps(profile, ensure_ascii=False, sort_keys=True)),
            )
            connection.execute(
                "INSERT OR REPLACE INTO development_evaluations VALUES (?, ?, ?)",
                (identity, run_id, json.dumps(evaluation, ensure_ascii=False, sort_keys=True)),
            )
            ids.append(identity)
        return ids


def read_factor_library(path):
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)) as connection:
        rows = connection.execute("""
            SELECT f.factor_id, f.name, f.expression, f.context_json, count(e.run_id)
            FROM futures_factors f LEFT JOIN development_evaluations e ON f.factor_id = e.factor_id
            GROUP BY f.factor_id ORDER BY f.name, f.factor_id
        """)
        return [
            {"factor_id": identity, "name": name, "expression": expression,
             "context": json.loads(context), "evaluations": count}
            for identity, name, expression, context, count in rows
        ]


def _diagnostics(run_dir, files, products, groups):
    equity = pd.read_parquet(run_dir / files["simulation_equity"])
    equity["month"] = pd.to_datetime(equity["trade_date"]).dt.to_period("M").astype(str)
    by_month = [
        {"month": month, "net_return": float(rows["equity"].iloc[-1] / rows["prior_equity"].iloc[0] - 1)}
        for month, rows in equity.groupby("month", sort=True) if rows["prior_equity"].iloc[0] > 0
    ]
    pnl = pd.read_parquet(run_dir / files["simulation_contract_pnl"])
    pnl["product_id"] = pnl["contract_id"].map(products)
    pnl["group"] = pnl["product_id"].map(groups).fillna(pnl["contract_id"].str.split(".").str[0])
    by_group = pnl.groupby("group")["net_pnl"].sum().to_dict() if len(pnl) else {}
    return {
        "monthly": by_month, "group_net_pnl": by_group,
        "net_equity_with_double_fees_at_fixed_fills": round(float(equity["equity"].iloc[-1] - equity["fees"].sum()), 2),
    }


def run_futures_agent(run_dir, data, universe, config, manifest, *, stop_event=None):
    if manifest["task_kind"] != "mining":
        raise ValueError("The futures Agent uses the development mining entry")
    settings = config.agent
    context = {
        "market": list(config.exchanges), "frequency": config.frequency, "decision_time": str(config.decision_time),
        "execution_session": config.execution_session, "strategy": config.portfolio.strategy,
        "fields": FIELD_UNITS, "fundamentals": "Configured point-in-time fields only" if config.fundamentals else None,
        "label_horizon_days": config.label_horizon_days, "maximum_candidates": settings.candidates_per_round,
        "minimum_factors": config.factors.min_valid_factors,
        "training_start": str(config.start_date), "train_end": str(config.train_end),
        "development_end": str(config.validation_end), "configured_expressions": config.factors.expressions,
        "research_excerpt": _read_report(settings.report),
        "selection_scope": "development validation",
    }
    if settings.provider != "fixed" or config.data_version.startswith("gm-daily-"):
        from .native import run_native_agent
        return run_native_agent(run_dir, data, universe, config, manifest, context, stop_event)
    trials = []
    winners = []
    seen = {}
    criterion = "mean_daily_rank_ic" if config.portfolio.strategy == "cross_sectional" else "mean_instrument_ic"
    for round_no in range(1, settings.rounds + 1):
        context["development_feedback"] = [
            {k: row[k] for k in ("candidate", "status", "quality", "net_return") if k in row}
            for row in trials
        ]
        proposals = _fixed_proposals(
            winners[-1]["expressions"] if winners else config.factors.expressions, config.factors.min_valid_factors,
        )
        if proposals is None or isinstance(proposals, (dict, str, bytes)):
            raise ValueError("Agent provider must return a list of candidates")
        for position, proposed in enumerate(proposals, start=1):
            if position > settings.candidates_per_round:
                break
            trial = {"round": round_no, "candidate": f"{round_no:03d}-{position:03d}"}
            trials.append(trial)
            try:
                trial["name"], expressions = _proposal(proposed, config.factors.min_valid_factors)
                key = fingerprint(expressions)
                if key in seen:
                    trial.update(status="duplicate", same_as=seen[key])
                    continue
                seen[key] = trial["candidate"]
                trial_dir = run_dir / "trials" / trial["candidate"]
                trial_dir.mkdir(parents=True, exist_ok=False)
                candidate_cfg = replace(config, factors=replace(config.factors, expressions=expressions))
                record = {
                    "task_kind": "mining", "inputs": dict(manifest["inputs"]),
                    "provenance": manifest["provenance"], "files": {}, "summary": {},
                }
                write_research_results(trial_dir, data, universe, candidate_cfg, record, simulate=True)
                with (trial_dir / "validation_report.json").open(encoding="utf-8") as stream:
                    predictive = json.load(stream)
                with (trial_dir / "simulation_report.json").open(encoding="utf-8") as stream:
                    portfolio = json.load(stream)["validation"]
                trial.update(
                    status="evaluated", expressions=expressions, quality=predictive[criterion],
                    net_return=portfolio["net_return"], valid_factor_rows=record["summary"]["valid_factor_rows"],
                    preview={"predictive": predictive, "portfolio": portfolio},
                    cache=record["cache"], files=record["files"], summary=record["summary"], inputs=record["inputs"],
                )
                winners.append(trial)
            except ValueError as err:
                trial.update(status="rejected", reason=str(err))
        _write_json(run_dir / "agent_progress.json", {"provider": settings.provider, "trials": trials})
        manifest["files"]["agent_progress"] = "agent_progress.json"

    if not winners:
        raise ValueError("Futures Agent produced no evaluable development candidate")
    winner = max(winners, key=lambda row: (
        row["preview"]["portfolio"]["unresolved_delivery_positions"] == 0,
        row["quality"] is not None, row["quality"] if row["quality"] is not None else 0,
        row["net_return"], row["valid_factor_rows"],
    ))
    _publish_winner(run_dir, data, config, manifest, winner, trials, criterion)


def _publish_winner(run_dir, data, config, manifest, winner, trials, criterion, *, diagnostics=None):
    settings = config.agent
    winner_dir = run_dir / "trials" / winner["candidate"]
    for key, name in winner["files"].items():
        copyfile(winner_dir / name, run_dir / name)
        manifest["files"][key] = name
    manifest["inputs"] = winner["inputs"]
    manifest["summary"].update(winner["summary"])
    if diagnostics is None:
        products = data.contracts.drop_duplicates("contract_id").set_index("contract_id")["product_id"]
        diagnostics = _diagnostics(run_dir, manifest["files"], products, config.portfolio.product_groups)
    profile = {
        "asset_class": "futures", "exchanges": list(config.exchanges), "frequency": config.frequency,
        "data_version": config.data_version, "rules_version": config.rules_version, "data": market_hashes(winner["inputs"]),
        "config_sha256": config.digest(), "feature_key": winner["cache"]["factor_key"],
        "evaluation_key": winner["cache"]["evaluation_key"],
        "instrument_grain": "contract_pair" if config.portfolio.strategy == "calendar_spread" else "product",
        "label_horizon_days": config.label_horizon_days, "train_end": str(config.train_end),
        "validation_end": str(config.validation_end),
    }
    ids = _write_library(config.output_dir / "factor_library.sqlite3", manifest["run_id"], profile,
                         winner["expressions"], {"preview": winner["preview"], "diagnostics": (
                             {"evaluation": "validation only"} if config.formal else diagnostics)})
    report = {
        "provider": settings.provider, "model": settings.model,
        "selection": winner["candidate"], "selection_metric": criterion,
        "development_only": True, "trials": trials, "diagnostics": diagnostics, "factor_ids": ids,
    }
    _write_json(run_dir / "agent_report.json", report)
    manifest["files"]["agent_report"] = "agent_report.json"
    manifest["summary"].update({"agent_candidates": len(trials), "agent_winner": winner["candidate"], "library_factors": len(ids)})
