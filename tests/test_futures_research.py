"""Acceptance of point-in-time factors, research splits and futures order planning."""

import asyncio
import importlib.util
import json
import subprocess
import sys
import time
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from quantaalpha.futures.config import load_futures_config
from quantaalpha.futures.factors import build_factors
from quantaalpha.futures.labels import build_labels
from quantaalpha.futures.market_data import load_fundamentals, load_market_data, load_opening_prices
from quantaalpha.futures.portfolio import AccountSnapshot, plan_portfolios
from quantaalpha.futures.prepare import prepare_futures_run
from quantaalpha.futures.training import train_futures_panel
from quantaalpha.futures.universe import build_universe
from test_futures_preparation import CONTRACTS, DAYS, NEXT, OLD, ROOT, snapshot


@pytest.fixture
def research_snapshot(snapshot):
    path, yaml_config, frames = snapshot
    opens = []
    for exchange, _, contract, _, starting_price in CONTRACTS:
        step = {OLD: 10, NEXT: 4, "RB2501": 2, "IF2406": -7}[contract]
        for session in frames["sessions"].query("exchange == @exchange").itertuples(index=False):
            if exchange == "CFFEX" and session.trade_date == DAYS[0]:
                continue
            opens.append({
                "exchange": exchange, "contract_code": contract, "trade_date": session.trade_date,
                "session": session.session, "quote_at": session.start_at, "available_at": session.start_at,
                "open_price": starting_price + step * DAYS.index(session.trade_date),
                "can_buy": True, "can_sell": True, "source": "synthetic_opening",
            })
    frame = pd.DataFrame(opens)
    frame.to_parquet(path.parent / "openings.parquet", index=False)
    yaml_config["data"]["openings"] = "openings.parquet"
    yaml_config["research"] = {"train_end": DAYS[1], "validation_end": DAYS[3], "test_end": DAYS[5]}
    yaml_config["training"] = {"model": "ridge", "validation_block_days": 1, "min_train_samples": 2}
    yaml_config["factors"] = {"expressions": {
        "interest": "$open_interest",
        "trend": "$return",
        "peer_rank": "RANK($open_interest)",
        "slope": "$term_structure",
    }}
    yaml_config["portfolio"] = {
        "initial_equity": 2000000, "max_product_fraction": 0.5, "max_group_fraction": 1,
        "product_groups": {"SHFE.RB": "test", "CFFEX.IF": "test"},
    }
    path.write_text(yaml.safe_dump(yaml_config), encoding="utf-8")
    return path, frame


def _inputs(path):
    config = load_futures_config(path)
    markets = load_market_data(config)
    universe = build_universe(markets, config)
    panel = build_factors(universe, config)
    openings, _ = load_opening_prices(config, markets)
    return config, markets, universe, panel, openings


def test_factor_fields_and_point_in_time_ranking(research_snapshot):
    path, _ = research_snapshot
    config, markets, universe, panel, _ = _inputs(path)
    friday, monday, tuesday, wednesday = map(date.fromisoformat, DAYS[:4])
    assert np.isnan(panel.values.loc[(friday, "SHFE.RB"), "peer_rank"])
    assert panel.values.loc[(monday, "SHFE.RB"), "interest"] == 210
    assert panel.values.loc[(monday, "SHFE.RB"), "peer_rank"] == 1
    assert panel.values.loc[(monday, "CFFEX.IF"), "peer_rank"] == 0.5
    assert panel.values.loc[(wednesday, "SHFE.RB"), "slope"] < 0
    for expression, message in [
        ("DELAY($return, -1)", "integer window"),
        ("$warrant_inventory", "unavailable futures field"),
        ("LEAD($return, 1)", "unsupported factor"),
    ]:
        with pytest.raises(ValueError, match=message):
            build_factors(universe, replace(config, factors=replace(config.factors, expressions={"invalid": expression})))

    cutoff = pd.Timestamp(f"{DAYS[2]}T19:00:00+08:00")
    visible = replace(markets, **{
        name: getattr(markets, name).loc[getattr(markets, name)["available_at"].le(cutoff)]
        for name in ("bars", "contracts", "rules", "sessions")
    })
    truncated = build_factors(build_universe(visible, replace(config, end_date=tuesday)), config)
    pd.testing.assert_frame_equal(panel.values.loc[:tuesday], truncated.values)


def test_pair_windows_include_trading_day_gaps(research_snapshot):
    path, _ = research_snapshot
    config, _, universe, _, _ = _inputs(path)
    config = replace(
        config, portfolio=replace(config.portfolio, strategy="calendar_spread"),
        factors=replace(config.factors, expressions={"lag_oi": "DELAY($open_interest, 1)"}),
    )
    base = build_factors(universe, config)
    assert not base.samples.empty
    monday, tuesday = map(date.fromisoformat, DAYS[1:3])
    with_gap = universe.universe.copy()
    with_gap.loc[with_gap["trade_date"].eq(monday), ["near_contract", "far_contract"]] = None
    result = build_factors(replace(universe, universe=with_gap), config)
    current = result.values.xs(tuesday, level="datetime")["lag_oi"]
    assert len(current) == 1 and current.isna().all()


def test_contract_grain_and_publication_time_of_fundamentals(research_snapshot):
    path, _ = research_snapshot
    config, _, universe, _, _ = _inputs(path)
    monday = date.fromisoformat(DAYS[1])
    spot = {
        "exchange": "SHFE", "product": "RB", "trade_date": DAYS[1], "field": "spot_price",
        "value": 3570, "unit": "CNY per unit", "available_at": f"{DAYS[1]}T17:00:00+08:00", "source": "spot",
    }
    pd.DataFrame([
        spot,
        {**spot, "value": 4000, "available_at": f"{DAYS[1]}T20:00:00+08:00", "source": "late_revision"},
        {**spot, "field": "warehouse_stock", "value": 12, "unit": "ton", "available_at": f"{DAYS[1]}T20:30:00+08:00"},
    ]).to_csv(path.parent / "fundamentals.csv", index=False)
    config = replace(
        config, fundamentals=path.parent / "fundamentals.csv",
        factors=replace(config.factors, expressions={"basis": "$spot_basis", "stock": "$warehouse_stock"}),
    )
    published, _ = load_fundamentals(config)
    frame = build_factors(universe, config, grain="contract", fundamentals=published)
    assert frame.samples["instrument"].nunique() == 4
    assert frame.values.loc[(monday, "SHFE.RB2405"), "basis"] == pytest.approx(70 / 3500)
    assert frame.values.loc[(monday, "SHFE.RB2409"), "basis"] == pytest.approx(-30 / 3600)
    assert pd.isna(frame.values.loc[(monday, "SHFE.RB2405"), "stock"])
    assert frame.field_units["warehouse_stock"] == "ton"


def test_open_to_open_label_and_roll_remove_contract_gap(research_snapshot):
    path, _ = research_snapshot
    config, markets, universe, panel, openings = _inputs(path)
    labels = build_labels(panel, markets, universe, openings, config)
    row = labels.loc[(date.fromisoformat(DAYS[2]), "SHFE.RB")]
    assert row["label"] == pytest.approx(10 / 3530)
    assert row["entry_at"].tz_convert("Asia/Shanghai").strftime("%Y-%m-%d %H:%M") == "2024-01-09 21:00"
    assert row["label_gross_pnl"] == 100

    multi_day = build_labels(panel, markets, universe, openings, replace(config, label_horizon_days=2))
    rolled = multi_day.loc[(date.fromisoformat(DAYS[2]), "SHFE.RB")]
    assert rolled["label"] == pytest.approx((100 + 40) / 35300)
    assert rolled["roll_count"] == 1
    assert rolled["contract_path"] == f"SHFE.{OLD} > SHFE.{NEXT}"


def test_opening_quality_and_earliest_publication(research_snapshot):
    path, _ = research_snapshot
    config, markets, universe, panel, openings = _inputs(path)
    row_id = (date.fromisoformat(DAYS[2]), "SHFE.RB")
    affected = openings["contract_id"].eq(f"SHFE.{OLD}") & openings["trade_date"].eq(date.fromisoformat(DAYS[3])) \
        & openings["session"].eq("night")
    later = openings.loc[affected].copy()
    later["available_at"] += pd.Timedelta(days=10)
    later["open_price"] *= 9
    output = build_labels(panel, markets, universe, pd.concat([openings, later], ignore_index=True), config)
    assert output.loc[row_id, "label"] == pytest.approx(10 / 3530)
    blocked = openings.copy()
    blocked.loc[affected, "can_buy"] = False
    output = build_labels(panel, markets, universe, blocked, config)
    assert output.loc[row_id, "label_status"] == "entry_opening_untradable"
    assert pd.isna(output.loc[row_id, "label"])


def test_spread_labels_use_two_contract_legs(research_snapshot):
    path, _ = research_snapshot
    config, markets, universe, _, openings = _inputs(path)
    config = replace(config, portfolio=replace(config.portfolio, strategy="calendar_spread", near_lots=2, far_lots=1))
    panel = build_factors(universe, config)
    output = build_labels(panel, markets, universe, openings, config)
    opened = output.xs(date.fromisoformat(DAYS[2]), level="datetime").iloc[0]
    assert opened["label_gross_pnl"] == 2 * 10 * 10 - 4 * 10
    assert opened["label"] == pytest.approx(160 / (2 * 3530 * 10 + 3612 * 10))


def test_walk_forward_boundary_and_frozen_predictions(research_snapshot):
    path, _ = research_snapshot
    config, markets, universe, panel, openings = _inputs(path)
    labels = build_labels(panel, markets, universe, openings, config)
    result = train_futures_panel(panel, labels, config, include_test=True)
    fitted = [fold for fold in result.folds if fold["status"] == "fitted"]
    assert {fold["phase"] for fold in fitted} == {"validation", "test"}
    assert all(f["last_train_label_available_at"] < f["fit_as_of"] for f in fitted)
    assert any(f["purged_unavailable_labels"] for f in result.folds)
    assert result.predictions.query("phase == 'test'")["fold"].unique().tolist() == ["test_frozen"]
    changed = labels.copy()
    changed.loc[panel.samples["trade_date"].gt(config.validation_end), "label"] += 100
    repeated = train_futures_panel(panel, changed, config, include_test=True)
    pd.testing.assert_series_equal(result.predictions["score"], repeated.predictions["score"])
    assert result.models == repeated.models
    assert result.validation_metrics == repeated.validation_metrics
    assert result.test_metrics != repeated.test_metrics


def test_parameter_grid_selects_using_development_only(research_snapshot):
    path, _ = research_snapshot
    config, markets, universe, panel, openings = _inputs(path)
    config = replace(config, training=replace(config.training, ridge_alpha_grid=(0, 25)))
    labels = build_labels(panel, markets, universe, openings, config)
    result = train_futures_panel(panel, labels, config, include_test=True)
    chosen = result.selection["selected_candidate"]
    assert len(result.selection["candidates"]) == 3
    assert result.models["test_frozen"]["alpha"] == result.selection["candidates"][chosen]["parameters"]["ridge_alpha"]
    assert {x["factor"] for x in result.selection["factor_validation"]} == set(panel.values)
    labels.loc[panel.samples["trade_date"].gt(config.validation_end), "label"] *= -10
    repeated = train_futures_panel(panel, labels, config, include_test=True)
    assert repeated.selection == result.selection
    assert repeated.models["test_frozen"] == result.models["test_frozen"]


def test_lightgbm_candidate_can_fit_a_fold(research_snapshot):
    pytest.importorskip("lightgbm")
    path, _ = research_snapshot
    config, markets, universe, panel, openings = _inputs(path)
    config = replace(config, training=replace(config.training, model="lightgbm", min_leaf_samples=1, boosting_rounds=3))
    labels = build_labels(panel, markets, universe, openings, config)
    result = train_futures_panel(panel, labels, config, include_test=True)
    assert result.test_metrics["scored_samples"] > 0
    assert result.models["test_frozen"]["kind"] == "lightgbm"
    assert "num_iterations" in result.models["test_frozen"]["model"]


def test_portfolio_caps_integer_lots_and_reversal(research_snapshot):
    path, _ = research_snapshot
    config, _, universe, panel, _ = _inputs(path)
    day = date.fromisoformat(DAYS[2])
    scores = panel.samples.loc[panel.samples["trade_date"].eq(day)].copy()
    scores["score"] = scores["product_id"].map({"SHFE.RB": 0.8, "CFFEX.IF": -0.5})
    prior = AccountSnapshot(6000000, 400000, {"CFFEX.IF2406": 1, f"SHFE.{NEXT}": 1})
    selected = plan_portfolios(scores, universe.candidates, config, {day: prior})
    budget = selected.budgets.iloc[0]
    assert budget["estimated_opening_margin"] <= prior.available_cash
    assert budget["target_margin"] <= budget["margin_limit"]
    assert budget["target_gross"] <= budget["gross_limit"]
    assert selected.targets["target_lots"].map(lambda lots: float(lots).is_integer()).all()
    switched = selected.orders.loc[selected.orders["contract_id"].eq("CFFEX.IF2406")]
    assert switched["action"].to_list() == ["close", "open"]
    assert switched["side"].to_list() == ["sell", "sell"]
    old_contract_close = selected.orders.loc[selected.orders["contract_id"].eq(f"SHFE.{NEXT}")]
    assert old_contract_close["action"].to_list() == ["close"]

    tight = replace(config, portfolio=replace(config.portfolio, max_net_fraction=0.02, max_group_fraction=0.3))
    selected = plan_portfolios(scores, universe.candidates, tight, {day: prior})
    budget = selected.budgets.iloc[0]
    assert abs(budget["target_net"]) <= budget["net_limit"]
    assert budget["target_gross"] <= prior.equity * 0.3
    no_cash = plan_portfolios(scores, universe.candidates, config, {day: AccountSnapshot(prior.equity, 0)})
    assert no_cash.orders.empty
    scores["score"] = 0.1
    tied = plan_portfolios(scores, universe.candidates, config)
    assert tied.orders.empty and tied.budgets.iloc[0]["selection"] == "indistinguishable_cross_section"


def test_spread_lot_ratio_and_single_eligible_ts(research_snapshot):
    path, _ = research_snapshot
    config, _, universe, _, _ = _inputs(path)
    day = date.fromisoformat(DAYS[2])
    spread = replace(config, portfolio=replace(config.portfolio, strategy="calendar_spread", near_lots=2, far_lots=1))
    panel = build_factors(universe, spread)
    scores = panel.samples.loc[panel.samples["trade_date"].eq(day)].assign(score=1.0)
    selected = plan_portfolios(scores, universe.candidates, spread)
    assert len(selected.orders) == 2
    lots = selected.targets.set_index("contract_id")["target_lots"]
    assert lots[f"SHFE.{OLD}"] == -2 * lots[f"SHFE.{NEXT}"] > 0

    ts = replace(config, portfolio=replace(config.portfolio, strategy="time_series"))
    panel = build_factors(universe, ts)
    scores = panel.samples.loc[(panel.samples["trade_date"].eq(day)) & panel.samples["product_id"].eq("SHFE.RB")].assign(score=-1)
    selected = plan_portfolios(scores, universe.candidates, ts)
    assert selected.orders["side"].to_list() == ["sell"]


def test_research_artifacts_and_separated_mining_and_test(research_snapshot):
    path, _ = research_snapshot
    mining = prepare_futures_run(path, task_kind="mining", run_id="mining", research=True)
    backtest = prepare_futures_run(path, task_kind="backtest", run_id="test", research=True)
    assert mining["stage"] == backtest["stage"] == "futures_research"
    assert mining["config_sha256"] == backtest["config_sha256"]
    assert "test_report" not in mining["files"] and "test_report" in backtest["files"]
    mining_dir, test_dir = Path(mining["run_dir"]), Path(backtest["run_dir"])
    mined = pd.read_parquet(mining_dir / "predictions.parquet")
    tested = pd.read_parquet(test_dir / "predictions.parquet")
    assert mined["phase"].unique().tolist() == ["validation"]
    pd.testing.assert_frame_equal(mined, tested.query("phase == 'validation'").reset_index(drop=True))
    assert pd.read_parquet(mining_dir / "features.parquet")["trade_date"].max() == date.fromisoformat(DAYS[3])
    for filename in ("labels.parquet", "order_intents.parquet", "targets.parquet", "models.json", "validation_report.json"):
        assert (test_dir / filename).is_file()
    result = subprocess.run(
        [sys.executable, "-B", "-m", "quantaalpha.backtest.run_backtest", "-c", str(path), "--research"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr


def test_factor_warmup_does_not_expand_training_window(research_snapshot):
    path, _ = research_snapshot
    config = load_futures_config(path)
    start = date.fromisoformat(DAYS[1])
    config = replace(
        config, start_date=start,
        factors=replace(config.factors, expressions={"interest": "$open_interest", "lag_interest": "DELAY($open_interest, 1)"}),
    )
    manifest = prepare_futures_run(config, task_kind="mining", run_id="warmup", research=True)
    directory = Path(manifest["run_dir"])
    features = pd.read_parquet(directory / "features.parquet")
    assert features["trade_date"].min() == start
    initial = features.loc[features["trade_date"].eq(start) & features["product_id"].eq("SHFE.RB")].iloc[0]
    assert initial["factor_lag_interest"] == 210


def test_research_web_job_uses_research_stage(research_snapshot):
    pytest.importorskip("fastapi")
    httpx = pytest.importorskip("httpx")
    path, _ = research_snapshot
    spec = importlib.util.spec_from_file_location("futures_research_test_api", ROOT / "frontend-v2/backend/app.py")
    backend = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backend)

    async def verify():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=backend.app), base_url="http://test") as client:
            response = await client.post("/api/v1/mining/start", json={"futuresConfigPath": str(path), "futuresResearch": True})
            assert response.status_code == 200, response.text
            job = response.json()["data"]["taskId"]
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                status = (await client.get(f"/api/v1/mining/{job}")).json()["data"]["task"]
                if status["status"] != "running":
                    break
                await asyncio.sleep(0.05)
            assert status["status"] == "completed", status
            assert status["result"]["stage"] == "futures_research"
            assert "test_report" not in status["result"]["files"]

    asyncio.run(verify())
