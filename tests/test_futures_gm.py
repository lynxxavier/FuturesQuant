"""Offline regression tests. No accounts, orders or credits needed."""
import json
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from quantaalpha.futures.config import load_futures_config, TrainingSettings
from quantaalpha.futures.gm_backtest import audit_fills, freeze_winner
from quantaalpha.futures.gm_data import sync_gm
from quantaalpha.futures.market_data import load_market_data, load_opening_prices
from quantaalpha.futures.prepare import prepare_futures_run
from quantaalpha.futures.training import _fit
from test_futures_preparation import DAYS, ROOT, snapshot
from test_futures_research import research_snapshot


class FakeMarket:
    ADJUST_NONE = 0

    def get_trading_dates_by_year(self, exchange, start_year, end_year):
        return pd.DataFrame({"trade_date": list(DAYS)})

    def get_symbols(self, *, trade_date, **kwargs):
        assert kwargs["sec_type1"] == 1040 and not kwargs["skip_suspended"]
        rows = []
        for symbol in ("SHFE.rb2405", "SHFE.RB", "SHFE.RB00", "CZCE.MA405", "CZCE.MA409", "CFFEX.IF2406"):
            exchange, code = symbol.split(".")
            rows.append(dict(symbol=symbol, exchange=exchange, sec_id=code, trade_date=pd.Timestamp(trade_date),
                             listed_date=pd.Timestamp("2023-09-01"), delisted_date=pd.Timestamp("2024-05-15"),
                             price_tick=1, multiplier=10, margin_ratio=.08 if trade_date < DAYS[3] else .12,
                             upper_limit=150, lower_limit=50, position=700, settle_price=104, pre_settle=102,
                             is_suspended=False))
        return pd.DataFrame(rows)

    def history(self, *, symbol, frequency, adjust, **kwargs):
        assert adjust == self.ADJUST_NONE and frequency == "1d"
        assert set(symbol.split(",")) == {"SHFE.rb2405", "CZCE.MA405", "CZCE.MA409", "CFFEX.IF2406"}
        return pd.DataFrame([
            dict(symbol=sym, eob=pd.Timestamp(day), open=100, close=105, high=106, low=98, volume=500, amount=10000)
            for day in DAYS for sym in symbol.split(",") if not (day == DAYS[1] and sym == "CZCE.MA405")
        ])


def test_gm_day_snapshot_keeps_real_contracts_and_margin_revisions(tmp_path):
    target = tmp_path / "snapshot"
    summary = sync_gm(ROOT / "configs/futures.yaml", DAYS[0], DAYS[-1], api=FakeMarket(), destination=target)
    assert summary["missing_daily_bars"] == 1 and summary["products"] == 3 and summary["contracts"] == 4
    cfg = load_futures_config(summary["config"])
    data = load_market_data(cfg)
    contracts = data.contracts.set_index("contract_id")
    assert contracts.loc["SHFE.RB2405", "vendor_code"] == "SHFE.rb2405"
    assert contracts.loc["CZCE.MA405", "delivery_month"] == "2024-05"
    assert contracts.loc["CFFEX.IF2406", "delivery_type"] == "cash"
    assert set(data.rules.margin_rate) == {.08, .12} and len(data.rules) == 8
    assert (data.bars.status == "no_trade").sum() == 1
    quotes, _ = load_opening_prices(cfg, data)
    assert (quotes.available_at > quotes.quote_at).all()
    assert not quotes.loc[quotes.open_price.isna(), "can_buy"].any()
    with pytest.raises(FileExistsError):
        sync_gm(ROOT / "configs/futures.yaml", DAYS[0], DAYS[-1], api=FakeMarket(), destination=target)


def test_gm_fill_audit_does_not_fill_missing_bars():
    dates = [date.fromisoformat(d) for d in DAYS[:3]]
    fills = [dict(created_at=d, symbol="SHFE.rb2405", side=1, price=100.01) for d in DAYS[:2]]
    bars = pd.DataFrame([dict(trade_date=dates[1], contract_id="SHFE.RB2405", open=100)])
    assert audit_fills(fills, bars, dates, .0001) == dict(matched=1, missing=1, different=0)
    fills[0]["price"] = 500
    assert audit_fills(fills, bars, dates, .0001)["different"] == 1


def test_qlib_fold_uses_training_only_and_predicts_in_input_order():
    index = pd.MultiIndex.from_product([pd.date_range("2023-01-01", periods=35), ["A", "B"]],
                                       names=["datetime", "instrument"])
    x = pd.DataFrame({"x": np.arange(70, dtype=float)}, index=index)
    x.iloc[0] = np.nan
    state, predict = _fit(x, x.x.fillna(0) / 100, TrainingSettings(model="qlib", min_leaf_samples=2,
                                                                 boosting_rounds=4), 42)
    assert state["adapter"] == "DatasetH/LGBModel" and state["medians"]["x"] == 35
    y = predict(x)
    assert np.isfinite(y).all() and y[-1] > y[1]
    assert np.allclose(y[::-1], predict(x.iloc[::-1]))


def test_gm_only_backtest_and_no_command_line_override(tmp_path, monkeypatch):
    from gm import api
    from quantaalpha.futures import gm_strategy

    monkeypatch.setenv("FQ_GM_RUN", str(tmp_path))
    with pytest.raises(RuntimeError, match="MODE_BACKTEST"):
        gm_strategy.init(SimpleNamespace(mode=api.MODE_LIVE))
    monkeypatch.setattr("sys.argv", ["worker", "--mode", "1"])
    with pytest.raises(ValueError, match="overrides"):
        gm_strategy.main()
    (tmp_path / "gm_request.json").write_text(json.dumps(dict(
        start="2024-01-08", end="2024-01-12", initial_cash=1_000_000, commission_ratio=.0001, slippage_ratio=.0001)))
    monkeypatch.setattr("sys.argv", ["worker"])
    monkeypatch.setattr(gm_strategy, "credentials", lambda **kw: ("dummy", "demo"))
    monkeypatch.setattr(api, "set_token", lambda value: None)
    calls = []
    monkeypatch.setattr(api, "run", lambda **kw: calls.append(kw))
    gm_strategy.main()
    assert calls[0]["mode"] == api.MODE_BACKTEST and calls[0]["backtest_match_mode"] == 0
    assert calls[0]["backtest_adjust"] == api.ADJUST_NONE and calls[0]["strategy_id"] == "demo"


def test_native_evolution_freezes_winner_and_never_calls_local_simulation(research_snapshot, monkeypatch):
    cfg = load_futures_config(research_snapshot[0])
    library = cfg.output_dir.parent / "seeds.json"
    library.write_text(json.dumps({"factors": {
        "a": {"factor_name": "seed", "factor_expression": "$open_interest", "factor_implementation_code": "invalid"},
        "b": {"factor_name": "bad", "factor_expression": "DELAY($high, -1)"}}}))
    cfg = replace(cfg, validation_end=date.fromisoformat(DAYS[5]), test_end=date.fromisoformat(DAYS[7]),
                  agent=replace(cfg.agent, provider="workbuddy", model="offline", rounds=3, seed_library=library))
    calls = []

    def reply(model, system, prompt):
        assert model == "offline" and "test_report" not in prompt and "net_return" not in prompt
        calls.append(system)
        if system.startswith("Propose a testable"):
            return '{"hypothesis":"trend","reason":"delayed response"}'
        if system.startswith("Propose daily"):
            offset = len(calls)
            return json.dumps({"candidates": [
                {"name": "test", "expressions": {"flow": f"$open_interest + {offset}", "rank": "TS_MAX($close, 2)"}},
                {"name": "bad", "expressions": {"leak": "DELAY($return, -1)"}}]})
        if system.startswith("Review validation"):
            return '{"observations":"weak","decision":false}'
        if system.startswith("Mutate"):
            return '{"new_hypothesis":"reversal","exploration_direction":"change"}'
        if system.startswith("Combine"):
            return '{"hybrid_hypothesis":"mix","fusion_logic":"combine"}'
        raise AssertionError(system)

    monkeypatch.setattr("quantaalpha.llm.workbuddy.complete", reply)
    result = prepare_futures_run(cfg, task_kind="mining", run_id="native", agent=True, direction="volume")
    root = Path(result["run_dir"])
    assert len(calls) == result["summary"]["model_calls"] == 11
    assert "test_report" not in result["files"] and "simulation_report" not in result["files"]
    assert set(pd.read_parquet(root / "predictions.parquet").phase) == {"validation"}
    trajectories = json.loads((root / "trajectory_pool.json").read_text())["trajectories"]
    assert [row["phase"] for row in trajectories.values()] == ["original", "mutation", "crossover"]
    entries = json.loads((root / "all_factors_library.json").read_text(encoding="utf-8"))["factors"]
    assert entries and all(v["metadata"]["trajectory_id"] in trajectories for v in entries.values())
    report = json.loads((root / "agent_report.json").read_text(encoding="utf-8"))
    assert report["diagnostics"]["seed_factors"] == 1 and "b" in report["diagnostics"]["seed_rejections"]
    selected = next(t for t in report["trials"] if t["candidate"] == report["selection"])
    assert freeze_winner(cfg, "native")[0].factors.expressions == selected["expressions"]
    with pytest.raises(ValueError, match="profile"):
        freeze_winner(replace(cfg, seed=99), "native")
    selected["expressions"]["tamper"] = "$open"
    (root / "agent_report.json").write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="changed"):
        freeze_winner(cfg, "native")


def test_chat_cap_stops_before_sending_extra_requests(monkeypatch):
    from quantaalpha.futures.native import ResearchChat
    cfg = load_futures_config(ROOT / "configs/futures.yaml")
    chat = ResearchChat(replace(cfg.agent, max_calls=1), None)
    sent = []
    monkeypatch.setattr("quantaalpha.llm.workbuddy.complete", lambda *args: sent.append(args) or "{}")
    chat.ask("hypothesis", {})
    with pytest.raises(ValueError, match="max_calls"):
        chat.ask("follow-up", {})
    assert len(sent) == 1


def test_reconciliation_detects_unfilled_and_offset_mismatch():
    from quantaalpha.futures.gm_backtest import reconcile_orders
    orders = [dict(day=DAYS[0], symbol="DCE.i2405", side="sell", action="open", lots=3)]
    fills = [dict(created_at=DAYS[0], symbol="DCE.i2405", side=2, position_effect=1, volume=2)]
    assert reconcile_orders(orders, fills)["unmatched_groups"] == 1
    fills.append({**fills[0], "volume": 1})
    assert reconcile_orders(orders, fills)["unmatched_groups"] == 0
    fills[1]["position_effect"] = 2
    assert reconcile_orders(orders, fills)["unmatched_groups"] == 2
