"""Comprehensive tests for P0-P3 FuturesQuant research upgrades.

Covers:
  - P0: Roll-adjusted continuous OHLC, full curve/product totals, industrial chain
        margins, and GM warehouse receipt + member ranking fundamental ingestion.
  - P1: Rich diagnostics (yearly/sector IC, 1/5/10/20d decay, turnover & net Sharpe,
        roll-day attribution, orthogonalized incremental IC, multiple-testing haircut)
        and deterministic hard statistical gates.
  - P2: Programmatic template + parameter grid expansion with cap and syntax validation.
  - P3: Volatility-standardized labels and widened 12-direction broad-and-shallow config.
"""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from quantaalpha.futures.config import AgentSettings, load_futures_config, validate_mining_mode
from quantaalpha.futures.factors import FIELD_UNITS, _enrich_chain_margins, build_factors
from quantaalpha.futures.gm_fundamentals import (
    fetch_member_rankings,
    fetch_warehouse_receipts,
    sync_snapshot_fundamentals,
)
from quantaalpha.futures.labels import build_labels
from quantaalpha.futures.market_data import load_market_data, load_opening_prices
from quantaalpha.futures.quant_diagnostics import compute_rich_diagnostics, evaluate_hard_gates
from quantaalpha.futures.templates import CLASSIC_FACTOR_FAMILIES, expand_proposals, filter_classic_families
from quantaalpha.futures.universe import build_universe
from test_futures_preparation import snapshot  # noqa: F401
from test_futures_research import research_snapshot  # noqa: F401


def test_p0_roll_adjusted_curve_and_chain_fields(research_snapshot):
    cfg_path, _ = research_snapshot
    config = load_futures_config(cfg_path)
    data = load_market_data(config)
    universe = build_universe(data, config)

    exprs = {
        "adj_mom": "TS_PCTCHANGE($adj_close, 2)",
        "curve": "$curve_slope",
        "oi_share": "$dominant_oi_share",
        "tot_oi": "$total_product_oi",
        "dte": "$days_to_expiry",
    }
    cfg = replace(config, factors=replace(config.factors, expressions=exprs, min_valid_factors=1))
    panel = build_factors(universe, cfg)

    for col in (
        "adj_open", "adj_high", "adj_low", "adj_close", "adj_settlement",
        "is_roll_day", "total_product_oi", "total_product_volume",
        "dominant_oi_share", "curve_slope", "curve_curvature",
        "days_to_expiry", "basis_momentum", "chain_margin",
    ):
        assert col in FIELD_UNITS
        assert col in panel.fields.columns

    # Verify OHLC geometry is preserved on roll-adjusted prices
    valid = panel.fields[["close", "open", "adj_close", "adj_open"]].dropna()
    assert len(valid) > 0
    np.testing.assert_allclose(
        (valid["adj_open"] / valid["adj_close"]).to_numpy(),
        (valid["open"] / valid["close"]).to_numpy(),
        rtol=1e-6,
    )
    assert panel.fields["dominant_oi_share"].dropna().between(0.0, 1.0).all()
    assert panel.fields["days_to_expiry"].dropna().gt(0).all()


def test_p0_gm_fundamentals_warehouse_receipts_and_rankings():
    class FakeGM:
        def fut_get_warehouse_receipt(self, product_code, start_date="", end_date=""):
            if product_code != "RB":
                return pd.DataFrame()
            return pd.DataFrame([
                {"pub_date": "2024-01-02", "on_warrant": 10000, "warrant_diff": 0, "unit": "ton"},
                {"pub_date": "2024-01-03", "on_warrant": 9500, "warrant_diff": -500, "unit": "ton"},
            ])

        def fut_get_transaction_rankings(self, symbols, trade_date="", indicators="volume,long,short"):
            return pd.DataFrame([
                {"symbol": "SHFE.rb2405", "indicator": "long", "indicator_number": 60000},
                {"symbol": "SHFE.rb2405", "indicator": "short", "indicator_number": 40000},
                {"symbol": "SHFE.rb2405", "indicator": "volume", "indicator_number": 120000},
            ])

    api = FakeGM()
    products = pd.DataFrame([
        {"exchange": "SHFE", "product": "RB"},
        {"exchange": "CFFEX", "product": "IF"},
    ])
    receipts = fetch_warehouse_receipts(api, products, "2024-01-01", "2024-01-10")
    assert set(receipts["field"]) == {"receipt", "receipt_change", "receipt_chg_pct"}
    assert (receipts["exchange"] == "SHFE").all()
    assert (receipts["available_at"] == receipts["trade_date"] + "T18:00:00+08:00").all()
    pct_row = receipts.loc[receipts["field"] == "receipt_chg_pct"].iloc[0]
    assert pct_row["value"] == pytest.approx(-0.05)

    dom = pd.DataFrame([
        {"trade_date": "2024-01-03", "exchange": "SHFE", "product": "RB", "vendor_symbol": "SHFE.rb2405", "total_oi": 100000.0},
    ])
    rankings = fetch_member_rankings(api, dom)
    by_field = rankings.set_index("field")["value"].to_dict()
    assert by_field["top20_net_oi"] == pytest.approx(0.2)
    assert by_field["top20_oi_conc"] == pytest.approx(0.5)
    assert by_field["top20_volume"] == pytest.approx(120000.0)


def test_p1_rich_diagnostics_and_hard_gates():
    rng = np.random.default_rng(7)
    dates = pd.bdate_range("2023-01-03", periods=150).date
    instruments = [
        "SHFE.RB", "SHFE.HC", "DCE.I", "SHFE.CU", "SHFE.AL", "SHFE.AU",
        "INE.SC", "DCE.PP", "CZCE.TA", "DCE.M", "DCE.Y", "CZCE.SR",
    ]
    idx = pd.MultiIndex.from_product([dates, instruments], names=["datetime", "instrument"])
    n = len(idx)

    # True signal + baseline + noisy returns
    base_sig = rng.normal(size=n)
    alpha_sig = rng.normal(size=n)
    ret = 0.008 * base_sig + 0.015 * alpha_sig + rng.normal(scale=0.02, size=n)

    scores = pd.DataFrame({"score": alpha_sig, "label": ret}, index=idx)
    reference = pd.DataFrame({"score": base_sig}, index=idx)
    panel_fields = pd.DataFrame({
        "return": ret,
        "term_structure": rng.normal(size=n),
        "is_roll_day": np.where(rng.random(n) < 0.05, 1.0, 0.0),
    }, index=idx)

    diag_1 = compute_rich_diagnostics(
        scores, reference=reference, panel_fields=panel_fields, total_trials=1,
    )
    diag_50 = compute_rich_diagnostics(
        scores, reference=reference, panel_fields=panel_fields, total_trials=50,
    )
    assert diag_1["days"] == 150
    assert diag_1["mean_rank_ic"] is not None and diag_1["mean_rank_ic"] > 0.2
    assert diag_1["incremental_ic"] is not None and diag_1["incremental_ic"] > 0.1
    assert diag_1["t_stat"] is not None and diag_1["t_stat"] > 5.0
    # Multiple testing discount must strictly reduce adjusted t-stat as trials increase
    assert diag_50["mt_adjusted_t_stat"] < diag_1["mt_adjusted_t_stat"]
    assert diag_1["daily_turnover"] is not None and diag_1["daily_turnover"] > 0
    assert diag_1["net_sharpe"] is not None and diag_1["net_sharpe"] > 0
    assert diag_1["roll_day_return_share"] is not None and diag_1["roll_day_return_share"] < 0.3
    assert set(diag_1["ic_decay"]) == {"1d", "5d", "10d", "20d"}
    assert diag_1["active_sector_count"] >= 4

    good_gate = evaluate_hard_gates(
        {**diag_1, "second_half_ic": 0.25, "paired_ic_delta": 0.05, "baseline_score_corr": 0.05},
        min_validation_days=60, formal=True,
    )
    assert good_gate["passed"] is True

    # Clone / roll-artifact candidate must be rejected by hard gates
    bad_gate = evaluate_hard_gates(
        {
            **diag_1,
            "second_half_ic": -0.01,
            "baseline_score_corr": 0.92,
            "roll_day_return_share": 0.75,
        },
        min_validation_days=60, formal=True,
    )
    assert bad_gate["passed"] is False
    failed_names = {c["name"] for c in bad_gate["checks"] if not c["passed"]}
    assert {"confirm_half_positive", "max_correlation", "roll_day_concentration"}.issubset(failed_names)


def test_p2_template_expansion_and_classic_families():
    assert len(CLASSIC_FACTOR_FAMILIES) >= 5
    raw = [
        {
            "name": "carry_z",
            "template": {"carry_z": "RANK(TS_ZSCORE($term_structure, {w})) * SIGN(TS_MEAN($oi_change, {k}))"},
            "params": {"w": [10, 20, 40], "k": [5, 10]},
        },
        {
            "name": "direct_one",
            "expressions": {"mom": "TS_SUM($return, 10)"},
        },
    ]
    expanded = expand_proposals(raw, max_total=10, max_per_template=3)
    # 3 capped from template + 1 direct = 4
    assert len(expanded) == 4
    assert expanded[0]["name"] == "carry_z_w10_k5"
    assert expanded[0]["expressions"]["carry_z"] == "RANK(TS_ZSCORE($term_structure, 10)) * SIGN(TS_MEAN($oi_change, 5))"
    assert expanded[-1]["name"] == "direct_one"


def test_p3_vol_standardized_labels_and_broad_directions(research_snapshot):
    cfg_path, _ = research_snapshot
    config = load_futures_config(cfg_path)
    data = load_market_data(config)
    universe = build_universe(data, config)
    openings, _ = load_opening_prices(config, data)
    panel = build_factors(universe, config)

    raw_labels = build_labels(panel, data, universe, openings, config)
    vol_cfg = replace(config, label_vol_standardized=True)
    vol_labels = build_labels(panel, data, universe, openings, vol_cfg)
    assert "raw_label" in vol_labels.columns
    np.testing.assert_allclose(
        vol_labels["raw_label"].dropna().to_numpy(),
        raw_labels["label"].dropna().to_numpy(),
    )

    # Broad-and-shallow mode allows up to 12 directions
    broad_agent = AgentSettings(mode="semi_auto", provider="workbuddy", model="fast", rounds=2, review_after_round=1, directions=10)
    validate_mining_mode(broad_agent)
    with pytest.raises(ValueError):
        validate_mining_mode(replace(broad_agent, directions=13))


def test_audit_fix_chain_margin_ignores_raw_settlement_roll_jump():
    dates = pd.bdate_range("2024-01-02", periods=30).date
    rows = []
    for i, dt in enumerate(dates):
        # Introduce a huge artificial 50% roll jump in raw settlement for RB on day 15, while continuous return stays 0
        rb_settle = 3500.0 if i < 15 else 5250.0
        for inst, prod, settle, ret in (
            ("SHFE.RB", "RB", rb_settle, 0.002),
            ("DCE.I", "I", 800.0, 0.001),
            ("DCE.J", "J", 2200.0, 0.001),
        ):
            rows.append({
                "datetime": dt, "instrument": inst, "trade_date": dt, "product_id": inst,
                "settlement": settle, "close": settle, "return": ret,
            })
    df = pd.DataFrame(rows).set_index(["datetime", "instrument"])
    samples = df[["trade_date", "product_id"]].copy()
    fields = df[["settlement", "close", "return"]].copy()
    _enrich_chain_margins(samples, fields)
    rb_margin = fields.xs("SHFE.RB", level="instrument")["chain_margin"].dropna()
    assert len(rb_margin) > 5
    # With constant daily returns (RB=+0.2%, I=+0.1%, J=+0.1%), 20d roll-adjusted margin has zero roll jump
    assert np.allclose(rb_margin.iloc[-5:].to_numpy(), 20.0 * (0.002 - 0.65 * 0.001 - 0.35 * 0.001), atol=1e-9)


def test_audit_fix_sparse_fundamental_fields_dropped(tmp_path):
    # 20 trading dates in bars, but receipt only covers 2 dates (10% < 30%) -> must be dropped
    dates = [str(d.date()) for d in pd.bdate_range("2024-01-02", periods=20)]
    bars = pd.DataFrame([{"trade_date": d, "exchange": "SHFE", "product": "RB", "contract_code": "RB2405", "open_interest": 1000.0} for d in dates])
    contracts = pd.DataFrame([{"exchange": "SHFE", "product": "RB", "contract_code": "RB2405", "vendor_code": "SHFE.rb2405"}])
    bars.to_parquet(tmp_path / "bars.parquet", index=False)
    contracts.to_parquet(tmp_path / "contracts.parquet", index=False)

    class SparseGM:
        def fut_get_warehouse_receipt(self, product_code, start_date="", end_date=""):
            return pd.DataFrame([
                {"pub_date": dates[-2], "on_warrant": 10000, "warrant_diff": 0, "unit": "ton"},
                {"pub_date": dates[-1], "on_warrant": 9500, "warrant_diff": -500, "unit": "ton"},
            ])

    info = sync_snapshot_fundamentals(tmp_path, api=SparseGM(), include_rankings=False, min_date_coverage=0.30)
    assert info["rows"] == 0
    assert any(item.startswith("receipt(") for item in info["dropped_sparse_fields"])


def test_audit_fix_open_to_open_decay_and_non_overlapping_horizon_cost():
    rng = np.random.default_rng(123)
    dates = pd.bdate_range("2023-01-03", periods=140).date
    instruments = [
        "SHFE.RB", "SHFE.HC", "DCE.I", "SHFE.CU", "SHFE.AL", "SHFE.AU",
        "INE.SC", "DCE.PP", "CZCE.TA", "DCE.M", "DCE.Y", "CZCE.SR",
    ]
    n_d, n_i = len(dates), len(instruments)

    # Construct adj_open random walk with daily ~1% moves; signal predicts open[t+2]/open[t+1]-1
    daily_oo = rng.normal(0.0, 0.01, size=(n_d, n_i))
    adj_open = 100.0 * np.exp(np.cumsum(daily_oo, axis=0))
    # True 5-day tradable open-to-open return: adj_open[t+6]/adj_open[t+1] - 1
    fwd5 = np.full((n_d, n_i), np.nan)
    fwd5[:-6] = adj_open[6:] / adj_open[1:-5] - 1.0
    # Score moderately predicts 5-day tradable return
    score_mat = np.where(np.isfinite(fwd5), fwd5 * 40.0 + rng.normal(0.0, 1.0, size=(n_d, n_i)), 0.0)
    # Deliberately inject huge untradable overnight gap noise into close-to-close `return`
    fake_close_ret = rng.normal(0.0, 0.05, size=(n_d, n_i))

    idx = pd.MultiIndex.from_product([dates, instruments], names=["datetime", "instrument"])
    # Standardized label is 50x larger in numeric magnitude than raw_label (~1.0 vs ~0.02)
    raw_lbl = fwd5.ravel()
    std_lbl = raw_lbl / 0.02
    scores = pd.DataFrame({"score": score_mat.ravel(), "label": std_lbl, "raw_label": raw_lbl}, index=idx).dropna()
    panel_fields = pd.DataFrame({
        "adj_open": adj_open.ravel(),
        "return": fake_close_ret.ravel(),
        "term_structure": rng.normal(size=n_d * n_i),
        "is_roll_day": np.zeros(n_d * n_i),
    }, index=idx)

    diag = compute_rich_diagnostics(
        scores, panel_fields=panel_fields, horizon=5, total_trials=1, one_way_cost_bps=2.0,
    )
    # 5d open-to-open decay must detect the true tradable open-to-open predictability
    assert diag["ic_decay"]["5d"] is not None and diag["ic_decay"]["5d"] > 0.15
    # Non-overlapping 5-tranche cost-adjusted annualized return uses raw_label (~0.02 scale), NOT std_lbl (~1.0 scale)
    assert diag["net_ann_return"] is not None and abs(diag["net_ann_return"]) < 3.0
    assert diag["net_sharpe"] is not None and diag["net_sharpe"] > 0


def test_audit_fix_multiple_testing_gate_and_fail_closed_formal():
    base_diag = {
        "days": 180,
        "mean_rank_ic": 0.012,
        "t_stat": 2.2,
        "total_trials": 50,  # sqrt(2 * ln(50)) ~= 2.797 -> mt_adjusted_t_stat ~= -0.597 < 0
        "mt_adjusted_t_stat": 2.2 - float(np.sqrt(2.0 * np.log(50.0))),
        "second_half_ic": 0.010,
        "paired_ic_delta": 0.005,
        "incremental_ic": 0.006,
        "baseline_score_corr": 0.25,
        "max_library_corr": 0.20,
        "roll_day_return_share": 0.08,
        "active_sector_count": 5,
        "positive_sector_count": 4,
    }
    mt_gate = evaluate_hard_gates(base_diag, min_validation_days=60, formal=True)
    assert mt_gate["passed"] is False
    failed = {c["name"] for c in mt_gate["checks"] if not c["passed"]}
    assert "multiple_testing_t_stat" in failed

    # Missing incremental_ic + paired_ic_delta / roll_day_return_share must FAIL CLOSED in formal mode
    missing_diag = {
        **base_diag,
        "t_stat": 4.5,
        "mt_adjusted_t_stat": 4.5 - float(np.sqrt(2.0 * np.log(50.0))),
        "incremental_ic": None,
        "paired_ic_delta": None,
        "roll_day_return_share": None,
    }
    closed_gate = evaluate_hard_gates(missing_diag, min_validation_days=60, formal=True)
    assert closed_gate["passed"] is False
    closed_failed = {c["name"] for c in closed_gate["checks"] if not c["passed"]}
    assert {"incremental_alpha", "roll_day_concentration"}.issubset(closed_failed)


def test_audit_fix_filter_classic_families_by_available_fields():
    base_fields = ["$adj_close", "$return", "$term_structure", "$curve_slope", "$basis_momentum", "$oi_change", "$total_product_oi", "$chain_margin"]
    filtered_no_fund = filter_classic_families(base_fields)
    names_no_fund = {f["family"] for f in filtered_no_fund}
    assert "warehouse_receipt" not in names_no_fund
    assert {"carry_and_curve", "industrial_chain_margin", "roll_adjusted_momentum_skew", "member_positioning_and_oi"}.issubset(names_no_fund)
    # Ensure no unavailable field ($receipt, $top20_net_oi, $top20_oi_conc) leaks into any family's fields list
    avail_set = set(base_fields) | {"GROUP_RANK", "GROUP_ZSCORE", "GROUP_DEMEAN", "RANK"}
    for fam in filtered_no_fund:
        assert set(fam["fields"]).issubset(avail_set)
        assert "$top20_net_oi" not in fam["fields"]
        assert "$receipt" not in fam["fields"]

    with_fund = filter_classic_families([*base_fields, "$receipt", "$receipt_chg_pct", "$top20_net_oi", "$top20_oi_conc"])
    by_name = {f["family"]: f for f in with_fund}
    assert "warehouse_receipt" in by_name
    assert "$receipt" in by_name["warehouse_receipt"]["fields"]
    assert "$top20_net_oi" in by_name["member_positioning_and_oi"]["fields"]


def test_gm_validation_backtest_sync_and_anti_leakage(tmp_path, monkeypatch):
    import json
    from datetime import date
    from types import SimpleNamespace
    import subprocess
    from quantaalpha.futures import gm_backtest

    # Construct minimal GM-eligible config + data
    cfg = SimpleNamespace(
        data_version="gm-daily-formal-test",
        execution_session="next_open",
        validation_end=date(2024, 1, 5),
        decision_time=SimpleNamespace(isoformat=lambda: "19:00:00"),
        portfolio=SimpleNamespace(initial_equity=10_000_000.0),
        gm=SimpleNamespace(commission_ratio=0.0002, slippage_ratio=0.0002),
        resolved=lambda: {
            "portfolio": {"initial_equity": 10_000_000.0, "strategy": "cross_sectional"},
            "max_gross_leverage": 1.0,
            "max_margin_fraction": 0.5,
        },
    )
    contracts = pd.DataFrame([
        {"contract_id": "SHFE.RB2405", "vendor_code": "SHFE.rb2405"},
    ])
    bars = pd.DataFrame([
        {"contract_id": "SHFE.RB2405", "trade_date": date(2024, 1, 3), "open": 3800.0},
        {"contract_id": "SHFE.RB2405", "trade_date": date(2024, 1, 4), "open": 3850.0},
    ])
    data = SimpleNamespace(contracts=contracts, bars=bars)
    assert gm_backtest.is_gm_backtest_eligible(cfg, data) is True
    assert gm_backtest.is_gm_backtest_eligible(SimpleNamespace(data_version="local-demo", execution_session="next_open"), data) is False

    monkeypatch.setattr(gm_backtest, "credentials", lambda backtest=False: ("tok", "00000000-0000-0000-0000-000000000000"))

    # Anti-leakage guard: validation prediction past validation_end must be rejected
    bad_dir = tmp_path / "bad_trial"
    bad_dir.mkdir()
    pd.DataFrame([
        {"trade_date": date(2024, 1, 3), "phase": "validation", "leg_a": "SHFE.RB2405", "leg_b": None, "score": 0.5},
        {"trade_date": date(2024, 1, 10), "phase": "validation", "leg_a": "SHFE.RB2405", "leg_b": None, "score": 0.6},
    ]).to_parquet(bad_dir / "predictions.parquet", index=False)
    with pytest.raises(ValueError, match="越界"):
        gm_backtest.run_gm_validation_backtest(bad_dir, cfg, data)

    # Valid validation-only sync mocks GM subprocess and checks isolated gm_validation_* outputs
    ok_dir = tmp_path / "ok_trial"
    ok_dir.mkdir()
    pd.DataFrame([
        {"trade_date": date(2024, 1, 3), "phase": "validation", "leg_a": "SHFE.RB2405", "leg_b": None, "score": 0.5},
        {"trade_date": date(2024, 1, 4), "phase": "validation", "leg_a": "SHFE.RB2405", "leg_b": None, "score": 0.6},
    ]).to_parquet(ok_dir / "predictions.parquet", index=False)
    pd.DataFrame([{"trade_date": date(2024, 1, 3), "contract_id": "SHFE.RB2405"}]).to_parquet(
        ok_dir / "contract_candidates.parquet", index=False
    )

    def fake_run(cmd, env=None, capture_output=True, timeout=None, cwd=None, check=False):
        assert env["FQ_GM_REQUEST"] == "gm_validation_request.json"
        req = json.loads((ok_dir / "gm_validation_request.json").read_text(encoding="utf-8"))
        assert req["phase"] == "validation" and req["artifact_prefix"] == "gm_validation_"
        (ok_dir / "gm_validation_orders.json").write_text(json.dumps([
            {"day": "2024-01-03", "symbol": "SHFE.rb2405", "side": "buy", "action": "open", "lots": 2}
        ]), encoding="utf-8")
        (ok_dir / "gm_validation_fills.json").write_text(json.dumps([
            {"symbol": "SHFE.rb2405", "created_at": "2024-01-03 19:00:00", "price": 3850.0 * 1.0002, "volume": 2, "side": 1, "position_effect": 1, "commission": 10.0}
        ]), encoding="utf-8")
        (ok_dir / "gm_validation_equity.json").write_text(json.dumps([
            {"trade_date": "2024-01-03", "phase": "validation", "equity": 10_000_000.0},
            {"trade_date": "2024-01-04", "phase": "validation", "equity": 10_120_000.0},
        ]), encoding="utf-8")
        (ok_dir / "gm_validation_report.json").write_text(json.dumps({
            "indicator": {"pnl_ratio": 0.012, "pnl_ratio_annual": 0.15, "sharpe_ratio": 1.4, "max_drawdown": 0.03},
            "decision_dates": ["2024-01-03"],
            "order_count": 1, "fill_count": 1, "rejections": 0,
            "engine": "gm.MODE_BACKTEST", "phase": "validation",
        }), encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    res = gm_backtest.run_gm_validation_backtest(
        ok_dir, cfg, data, candidate="00008", factor_name="carry_flow", expressions={"carry_flow": "$term_structure"},
    )
    assert res["status"] == "synced"
    assert res["strategy_id"] == "00000000-0000-0000-0000-000000000000"
    assert res["strategy_name"] == "因子挖掘回测"
    assert res["pnl_ratio"] == pytest.approx(0.012)
    assert res["execution_verified"] is True
    assert not (ok_dir / "gm_report.json").exists()
    assert (ok_dir / "gm_validation_report.json").is_file()


def test_gm_strategy_periodic_rebalance_and_non_rebalance_roll():
    from quantaalpha.futures.gm_strategy import _build_roll_only_orders

    # Positions: long 3 lots RB2405 (rolling to RB2410), short 2 lots CU2405 (unchanged & eligible), long 1 lot AU2404 (expiring, no replacement)
    positions = {"SHFE.RB2405": 3, "SHFE.CU2405": -2, "SHFE.AU2404": 1}
    day_candidates = pd.DataFrame([
        {"contract_id": "SHFE.RB2405", "product_id": "SHFE.RB", "eligible": True},
        {"contract_id": "SHFE.RB2410", "product_id": "SHFE.RB", "eligible": True},
        {"contract_id": "SHFE.CU2405", "product_id": "SHFE.CU", "eligible": True},
        {"contract_id": "SHFE.AU2404", "product_id": "SHFE.AU", "eligible": False},
    ])
    day_scores = pd.DataFrame([
        {"product_id": "SHFE.RB", "leg_a": "SHFE.RB2410", "eligible": True},
        {"product_id": "SHFE.CU", "leg_a": "SHFE.CU2405", "eligible": True},
        {"product_id": "SHFE.AU", "leg_a": None, "eligible": False},
    ])
    symbols = {
        "SHFE.RB2405": "SHFE.rb2405",
        "SHFE.RB2410": "SHFE.rb2410",
        "SHFE.CU2405": "SHFE.cu2405",
        "SHFE.AU2404": "SHFE.au2404",
    }
    orders = _build_roll_only_orders(positions, day_scores, day_candidates, symbols)
    tuples = [(o.contract_id, o.side, o.action, o.lots) for o in orders]
    # CU2405 must stay untouched (no orders); RB2405 rolls to RB2410 (close 3, open 3); AU2404 closes 1
    assert ("SHFE.RB2405", "sell", "close", 3) in tuples
    assert ("SHFE.RB2410", "buy", "open", 3) in tuples
    assert ("SHFE.AU2404", "sell", "close", 1) in tuples
    assert all(o[0] != "SHFE.CU2405" for o in tuples)
