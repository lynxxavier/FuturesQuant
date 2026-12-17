"""Write the futures research artifacts for one isolated run."""

import json

import pandas as pd

from quantaalpha.futures.cache import cache_evaluation, factor_panel_cache, fingerprint, market_hashes, restore_evaluation
from quantaalpha.futures.factors import build_factors
from quantaalpha.futures.labels import build_labels
from quantaalpha.futures.market_data import load_cash_settlements, load_fundamentals, load_opening_prices
from quantaalpha.futures.portfolio import plan_portfolios
from quantaalpha.futures.training import train_futures_panel


def _write_json(path, contents):
    path.write_text(
        json.dumps(contents, default=str, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8",
    )


def seal_labels(labels, report_end, include_test):
    # The input snapshot may extend beyond the selected end. A next-open label
    # that matures later must not leak into metrics or archived outcomes.
    seal = pd.Timestamp(report_end, tz="Asia/Shanghai") + pd.Timedelta(days=1)
    restricted = (labels["label_available_at"].ge(seal) | labels["scheduled_exit_at"].ge(seal)
                  | labels["scheduled_exit_trade_date"].gt(report_end))
    labels.loc[restricted, :] = None
    labels.loc[restricted, "label_status"] = ("outside_test_window" if include_test else "outside_development_window")


def write_research_results(run_dir, data, universe, config, manifest, *, simulate=False, panel=None, prepared=None):
    include_test = manifest["task_kind"] != "mining"
    if config.formal and include_test and (manifest.get("stage") != "futures_gm" or not manifest.get("test_approval")):
        raise ValueError("正式测试只能通过独立掘金回测执行")
    fundamentals, fundamental_info = prepared[0] if prepared else load_fundamentals(config)
    if fundamental_info is not None:
        manifest["inputs"]["fundamentals"] = fundamental_info
    report_end = config.test_end if include_test else config.validation_end
    openings, info = prepared[1] if prepared else load_opening_prices(config, data)
    manifest["inputs"]["openings"] = info
    cash_settlements = None
    if simulate:
        cash_settlements, cash_info = load_cash_settlements(config, data)
        if cash_info is not None:
            manifest["inputs"]["cash_settlements"] = cash_info

    root = config.output_dir / ".cache"
    key = fingerprint({
        "source": manifest["provenance"], "formal": config.formal,
        "data": market_hashes(manifest["inputs"], {"contracts", "bars", "sessions", "rules", "fundamentals"}),
        "data_version": config.data_version, "rules_version": config.rules_version, "universe": config.universe,
        "exchanges": config.exchanges, "frequency": config.frequency, "decision_time": config.decision_time,
        "execution_session": config.execution_session, "range": [config.start_date, config.end_date, report_end],
        "portfolio": {
            "strategy": config.portfolio.strategy, "groups": config.portfolio.product_groups,
            "near_lots": config.portfolio.near_lots, "far_lots": config.portfolio.far_lots,
        },
        "factors": config.resolved()["factors"],
    })
    panel, factor_hit = factor_panel_cache(
        root, key, lambda: panel if panel is not None else build_factors(
            universe, config, fundamentals=fundamentals).between(config.start_date, report_end),
    )
    evaluation_key = fingerprint({
        "factor_key": key, "inputs": market_hashes(manifest["inputs"]), "config": config.resolved(),
        "development_only": not include_test, "simulation": simulate,
    })
    restored = restore_evaluation(root, run_dir, evaluation_key)
    manifest["cache"] = {"factor_key": key, "factor_hit": factor_hit,
                         "evaluation_key": evaluation_key, "evaluation_hit": restored is not None}
    if restored is not None:
        manifest["files"].update(restored["files"])
        manifest["summary"].update(restored["summary"])
        return
    frozen = bool(config.formal and include_test)
    cutoff = config.validation_end if frozen else report_end
    labels = build_labels(panel, data, universe, openings, config, outcome_end=cutoff if config.formal else None)
    seal_labels(labels, cutoff, include_test and not frozen)
    model = train_futures_panel(panel, labels, config, include_test=include_test, test_only=frozen)
    portfolios = plan_portfolios(model.predictions, universe.candidates, config)

    features = panel.samples.join(panel.values.add_prefix("factor_"))
    feature_files = {
        "features": ("features.parquet", features.reset_index(drop=True)),
        "labels": ("labels.parquet", labels.reset_index()),
        "predictions": ("predictions.parquet", model.predictions.reset_index(drop=True)),
        "targets": ("targets.parquet", portfolios.targets),
        "orders": ("order_intents.parquet", portfolios.orders),
        "budgets": ("portfolio_budgets.parquet", portfolios.budgets),
    }
    json_files = {
        "factor_fields": ("factor_fields.json", {
            "frequency": config.frequency,
            "instrument_grain": "contract_pair" if config.portfolio.strategy == "calendar_spread" else "product",
            "availability": "point_in_time_at_decision",
            "units": panel.field_units,
            "expressions": config.factors.expressions,
            "coverage": panel.coverage.to_dict(orient="records"),
            "grouping": {"default": "exchange", "overrides": config.portfolio.product_groups},
        }),
        "folds": ("folds.json", model.folds),
        "models": ("models.json", model.models),
        "validation_report": ("validation_report.json", model.validation_metrics),
        "development_selection": ("development_selection.json", model.selection),
    }
    if model.test_metrics is not None:
        json_files["test_report"] = ("test_report.json", model.test_metrics)

    if simulate:
        from quantaalpha.futures.simulation import simulate_futures

        ledger = simulate_futures(model.predictions, universe, data, openings, cash_settlements, config)
        for name in ("orders", "fills", "positions", "equity", "contract_pnl", "risk_events"):
            feature_files[f"simulation_{name}"] = (f"simulation_{name}.parquet", getattr(ledger, name))
        feature_files["settlement"] = ("settlement.parquet", ledger.equity[[
            "phase", "trade_date", "released_at", "prior_equity", "gross_pnl", "slippage", "fees",
            "net_pnl", "long_net_pnl", "short_net_pnl", "equity", "margin", "frozen_cash", "available_cash",
        ]])
        json_files["simulation_report"] = ("simulation_report.json", ledger.reports)

    published = {}
    for key, (name, frame) in feature_files.items():
        frame.to_parquet(run_dir / name, index=False, engine="pyarrow")
        published[key] = name
    for key, (name, contents) in json_files.items():
        _write_json(run_dir / name, contents)
        published[key] = name

    summary = {
        "valid_factor_rows": int(panel.samples["factor_valid"].sum()),
        "valid_label_rows": int(labels["label"].notna().sum()),
        "fitted_models": len(model.models),
        "development_predictions": model.validation_metrics["scored_samples"],
        "order_intents": len(portfolios.orders),
        "account_mode": "independent_fixed_equity",
    }
    if simulate:
        summary["simulation_account_mode"] = "daily_settled_equity"
        summary["fills"] = len(ledger.fills)
        summary["risk_events"] = len(ledger.risk_events)
    manifest["files"].update(published)
    manifest["summary"].update(summary)
    cache_evaluation(root, run_dir, evaluation_key, published, summary)
