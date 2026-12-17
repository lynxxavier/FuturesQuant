"""Futures matching, Agent, and archive tests."""

import asyncio
import importlib.util
import json
import subprocess
import sys
import time
from dataclasses import replace
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from quantaalpha.futures.agent import read_factor_library
from quantaalpha.futures.factors import build_factors
from quantaalpha.futures.prepare import _publish_manifest, prepare_futures_run
from quantaalpha.futures.results import artifact_path, read_manifest, run_preview
from quantaalpha.futures.settlement import Fill, FuturesBook, Mark, decimal, fee_for_lots, trade_price
from quantaalpha.futures.simulation import simulate_futures
from test_futures_preparation import CONTRACTS, DAYS, NEXT, OLD, ROOT, snapshot
from test_futures_research import _inputs, research_snapshot


def test_manifest_publish_retries_windows_sharing_error(tmp_path, monkeypatch):
    _publish_manifest(tmp_path, {"status": "running"})
    replace = Path.replace
    attempts = []

    def replace_after_reader_closes(source, target):
        attempts.append(target)
        if len(attempts) == 1:
            error = PermissionError("Simulated Windows sharing violation")
            error.winerror = 5
            raise error
        return replace(source, target)

    monkeypatch.setattr(Path, "replace", replace_after_reader_closes)

    _publish_manifest(tmp_path, {"status": "completed"})

    assert len(attempts) == 2
    assert json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))["status"] == "completed"
    assert {path.name for path in tmp_path.iterdir()} == {"manifest.json"}


def _checked_account(book, expected):
    liquidation, _ = book.settle()
    assert liquidation["net_pnl"] == decimal(expected)
    assert liquidation["net_pnl"] == liquidation["gross_pnl"] - liquidation["fees"] - liquidation["slippage"]
    assert liquidation["net_pnl"] == liquidation["long_net_pnl"] + liquidation["short_net_pnl"]
    assert liquidation["equity"] == liquidation["prior_equity"] + liquidation["net_pnl"]


def test_module7_settlement_long_short_and_today_previous_fees():
    for side, expected in ((1, "30"), (-1, "-30")):
        book = FuturesBook(100000)
        book.begin_day()
        book.update_mark("A", Mark(decimal(100), decimal(10), decimal(".1")))
        book.add_fill(Fill("A", side, "open", decimal(100), decimal(100), decimal(10), decimal(0)))
        book.update_mark("A", Mark(decimal(103), decimal(10), decimal(".1")))
        _checked_account(book, expected)
    book = FuturesBook(100000)
    unit = decimal(10)
    price = decimal(100)
    book.begin_day()
    book.update_mark("A", Mark(price, unit, decimal(".1")))
    book.add_fill(Fill("A", 1, "open", price, price, unit, decimal(2)))
    _checked_account(book, "-2")
    book.begin_day()
    book.add_fill(Fill("A", 1, "open", price, price, unit, decimal(2)))
    parts = book.positions["A"].closing_parts(2, today_first=True)
    assert parts == [("close_today", -1), ("close_yesterday", -1)]
    for offset, delta in parts:
        fee = 5 if offset == "close_today" else 3
        book.add_fill(Fill("A", delta, offset, price, price, unit, decimal(fee)))
    _checked_account(book, "-10")
    assert book.margin == 0 and book.available == book.equity == decimal(99988)
    assert fee_for_lots("0.0001", "notional_rate", price, unit, 2) == decimal(".20")
    assert trade_price(decimal("100.2"), decimal(1), 1, 2) == decimal(103)
    assert trade_price(decimal("100.2"), decimal(1), -1, 2) == decimal(98)


def _scenario(research_snapshot, equity=100000, signals=(0, 3)):
    path, _ = research_snapshot
    config, data, universe, panel, openings = _inputs(path)
    final = date.fromisoformat(DAYS[5])
    settings = replace(
        config, validation_end=final, max_gross_leverage=.6, max_margin_fraction=.5,
        portfolio=replace(config.portfolio, strategy="time_series", initial_equity=equity,
                          max_group_fraction=1, max_product_fraction=1),
    )
    prices = {f"{exchange}.{contract}": price for exchange, _, contract, _, price in CONTRACTS}
    openings["open_price"] = openings["contract_id"].map(prices).astype(float)
    targets = panel.samples
    target_days = [date.fromisoformat(DAYS[index]) for index in signals]
    targets = targets.loc[targets["product_id"].eq("SHFE.RB") & targets["trade_date"].isin(target_days)].copy()
    targets["score"] = 1.0
    targets["phase"] = "validation"
    return settings, data, universe, targets, openings


def test_module7_realized_and_held_pnl_attributed_during_reversal():
    book = FuturesBook(100000)
    unit, start, now = decimal(10), decimal(100), decimal(103)
    book.begin_day()
    book.update_mark("A", Mark(start, unit, decimal(".1")))
    book.add_fill(Fill("A", 1, "open", start, start, unit, decimal(0)))
    book.settle()
    book.begin_day()
    book.add_fill(Fill("A", -1, "close_yesterday", now, now, unit, decimal(3)))
    book.add_fill(Fill("A", -1, "open", now, now, unit, decimal(2)))
    book.update_mark("A", Mark(decimal(102), unit, decimal(".1")))
    roll, pnl = book.settle()
    assert pnl["A"]["long_net_pnl"] == roll["long_net_pnl"] == 27
    assert pnl["A"]["short_net_pnl"] == roll["short_net_pnl"] == 8
    assert pnl["A"]["net_pnl"] == roll["net_pnl"] == 35
    assert roll["equity"] == book.available + book.margin == 100035


def test_module7_spread_opens_only_synchronized_integer_pairs(research_snapshot):
    config, data, universe, _, openings = _scenario(research_snapshot, equity=800000)
    entry, opening_day = map(date.fromisoformat, DAYS[2:4])
    config = replace(config, validation_end=opening_day,
                     portfolio=replace(config.portfolio, strategy="calendar_spread", near_lots=2, far_lots=1))
    samples = build_factors(universe, config).samples
    scores = samples.loc[samples["trade_date"].eq(entry)].assign(phase="validation", score=1.0)
    near = openings["contract_id"].eq(f"SHFE.{OLD}") & openings["trade_date"].eq(opening_day) & openings["session"].eq("night")
    openings.loc[near, "available_buy_lots"] = 3
    result = simulate_futures(scores, universe, data, openings, None, config)
    assert result.orders["status"].tolist() == ["partially_filled", "partially_filled"]
    assert result.fills.set_index("contract_id")["delta_lots"].to_dict() == {f"SHFE.{OLD}": 2, f"SHFE.{NEXT}": -1}
    openings.loc[near, "available_at"] += pd.Timedelta(seconds=1)
    asynchronous = simulate_futures(scores, universe, data, openings, None, config)
    assert asynchronous.fills.empty
    assert set(asynchronous.orders["reason"]) == {"pair_opening_not_synchronous"}


def test_module7_roll_reconciles_gross_zero_and_costs(research_snapshot):
    config, data, universe, targets, openings = _scenario(research_snapshot)
    result = simulate_futures(targets, universe, data, openings, None, config)
    after = result.equity.set_index("trade_date").loc[date.fromisoformat(DAYS[4])]
    roll = result.fills.loc[result.fills["trade_date"].eq(date.fromisoformat(DAYS[4]))]
    assert roll[["contract_id", "offset", "lots", "price"]].values.tolist() == [
        [f"SHFE.{OLD}", "close_yesterday", 1, 3500.0], [f"SHFE.{NEXT}", "open", 1, 3600.0],
    ]
    assert after["gross_pnl"] == 0
    assert after["net_pnl"] == -5 and after["fees"] == 5
    assert after["equity"] == 99993
    assert after["available_cash"] == after["equity"] - after["margin"]
    assert result.fills.iloc[0]["filled_at"].tz_convert("Asia/Shanghai").day == 5
    assert result.fills.iloc[0]["trade_date"] == date.fromisoformat(DAYS[1])


def test_module7_partial_roll_limits_new_leg_and_rejects_limit_price(research_snapshot):
    config, data, universe, targets, openings = _scenario(research_snapshot, equity=160000)
    date_ = date.fromisoformat(DAYS[4])
    mask = openings["contract_id"].eq(f"SHFE.{OLD}") & openings["trade_date"].eq(date_) & openings["session"].eq("night")
    openings.loc[mask, "available_sell_lots"] = 1
    result = simulate_futures(targets, universe, data, openings, None, config)
    roll = result.orders.loc[result.orders["trade_date"].eq(date_)]
    assert roll["status"].to_list() == ["partially_filled", "partially_filled"]
    assert roll["filled_lots"].to_list() == [1, 1]
    positions = result.positions.loc[result.positions["trade_date"].eq(date_)].set_index("contract_id")
    assert positions.loc[f"SHFE.{OLD}", "lots"] == positions.loc[f"SHFE.{NEXT}", "lots"] == 1
    openings.loc[mask, "lower_limit"] = 3501
    blocked = simulate_futures(targets, universe, data, openings, None, config)
    rolls = blocked.orders.loc[blocked.orders["trade_date"].eq(date_)]
    assert rolls["reason"].to_list() == ["price_limit", "unfilled_roll_close"]
    assert not blocked.fills["trade_date"].eq(date_).any()


def test_module7_margin_recheck_and_cash_delivery(research_snapshot):
    config, data, universe, targets, openings = _scenario(research_snapshot, signals=(0,))
    expiry = date.fromisoformat(DAYS[4])
    contracts = data.contracts.copy()
    legacy = contracts["contract_id"].eq(f"SHFE.{OLD}")
    contracts.loc[legacy, "last_trade_date"] = expiry
    contracts.loc[legacy, "delivery_type"] = "cash"
    cash = pd.DataFrame([{
        "contract_id": f"SHFE.{OLD}", "trade_date": expiry, "settlement_price": 3510.0,
        "available_at": pd.Timestamp(f"{DAYS[4]}T17:40:00+08:00"),
    }])
    delivery_config = replace(config, validation_end=expiry, execution=replace(config.execution, allow_cash_delivery=True))
    result = simulate_futures(targets, universe, replace(data, contracts=contracts), openings, cash, delivery_config)
    assert result.orders.iloc[-1]["action"] == "cash_delivery"
    assert result.equity.iloc[-1]["equity"] == 100098
    assert result.equity.iloc[-1]["open_contracts"] == 0
    unresolved = simulate_futures(targets, universe, replace(data, contracts=contracts), openings, None, delivery_config)
    assert "unresolved_delivery_position" in set(unresolved.risk_events["event"])

    rules = data.rules.copy()
    bump = rules.loc[rules["contract_code"].eq(OLD)].iloc[0].to_dict()
    bump.update(margin_rate=2.0, valid_from=date.fromisoformat(DAYS[2]),
                available_at=pd.Timestamp(f"{DAYS[1]}T18:00:00+08:00"))
    raised = simulate_futures(targets, universe, replace(data, rules=pd.concat([rules, pd.DataFrame([bump])], ignore_index=True)),
                             openings, None, config)
    assert "margin_call" in set(raised.risk_events["event"])
    assert raised.orders.iloc[-1]["reason"] == "margin_call"
    assert raised.equity.iloc[-1]["open_contracts"] == 0


def test_module7_missing_settlement_is_a_run_error(research_snapshot):
    config, data, universe, targets, openings = _scenario(research_snapshot, signals=(0,))
    removed = data.bars["contract_id"].eq(f"SHFE.{OLD}") & data.bars["trade_date"].eq(date.fromisoformat(DAYS[1]))
    with pytest.raises(ValueError, match="Official settlement unavailable"):
        simulate_futures(targets, universe, replace(data, bars=data.bars.loc[~removed]), openings, None, config)


def test_module7_day_rule_is_not_used_at_an_earlier_night_open(research_snapshot):
    config, data, universe, _, openings = _scenario(research_snapshot, equity=8000000)
    signal_day, rule_day = map(date.fromisoformat, (DAYS[1], DAYS[3]))
    config = replace(config, validation_end=rule_day)
    panel = build_factors(universe, config).samples
    scores = panel.loc[panel["trade_date"].eq(signal_day)].assign(phase="validation", score=1.0)
    bump = data.rules.loc[data.rules["exchange"].eq("CFFEX")].iloc[0].to_dict()
    bump.update(valid_from=rule_day, margin_rate=8.0, available_at=pd.Timestamp(f"{DAYS[3]}T08:00:00+08:00"))
    history = replace(data, rules=pd.concat([data.rules, pd.DataFrame([bump])], ignore_index=True))

    result = simulate_futures(scores, universe, history, openings, None, config)
    assert set(result.fills["contract_id"]) == {f"SHFE.{OLD}", "CFFEX.IF2406"}
    assert not result.orders["trade_date"].eq(rule_day).any()
    assert set(result.risk_events["event"]) == {"margin_shortfall", "position_at_phase_end"}


def test_module8_cache_invalidation_and_agent_archive(research_snapshot):
    path, _ = research_snapshot
    config, *_ = _inputs(path)
    config = replace(config, agent=replace(config.agent, rounds=2, candidates_per_round=1))
    initial = prepare_futures_run(config, task_kind="backtest", run_id="initial", simulate=True)
    repeated = prepare_futures_run(config, task_kind="backtest", run_id="repeated", simulate=True)
    assert not initial["cache"]["evaluation_hit"] and repeated["cache"]["evaluation_hit"]
    assert repeated["cache"]["factor_hit"]
    costly = replace(config, execution=replace(config.execution, fee_multiplier=2))
    changed = prepare_futures_run(costly, task_kind="backtest", run_id="costly", simulate=True)
    assert changed["cache"]["factor_hit"] and not changed["cache"]["evaluation_hit"]
    different_release = prepare_futures_run(
        replace(config, rules_version="different-version"), task_kind="backtest", run_id="different", simulate=True,
    )
    assert not different_release["cache"]["factor_hit"]
    agent_config = replace(config, validation_end=date.fromisoformat(DAYS[4]))
    first = prepare_futures_run(agent_config, task_kind="mining", run_id="agent-a", agent=True)
    second = prepare_futures_run(agent_config, task_kind="mining", run_id="agent-b", agent=True)
    report = json.loads((Path(second["run_dir"]) / second["files"]["agent_report"]).read_text(encoding="utf-8"))
    assert first["summary"]["agent_winner"] == second["summary"]["agent_winner"]
    assert report["development_only"] and "test_report" not in second["files"]
    assert [trial["status"] for trial in report["trials"]] == ["evaluated", "duplicate"]
    assert report["trials"][0]["cache"]["evaluation_hit"]
    portfolio = report["trials"][0]["preview"]["portfolio"]
    assert portfolio["fills"] and portfolio["fees"] > 0
    assert report["diagnostics"]["net_equity_with_double_fees_at_fixed_fills"] == pytest.approx(
        portfolio["equity_end"] - portfolio["fees"], abs=.01,
    )
    library = read_factor_library(config.output_dir / "factor_library.sqlite3")
    assert len(library) == len(config.factors.expressions)
    assert {row["evaluations"] for row in library} == {2}
    assert all(row["context"]["asset_class"] == "futures" for row in library)

    changed_openings = pd.read_parquet(agent_config.openings)
    sealed_night = changed_openings["trade_date"].eq(DAYS[5]) & changed_openings["session"].eq("night")
    assert sealed_night.any()
    changed_openings.loc[sealed_night, "open_price"] += 500
    changed_openings.to_parquet(agent_config.openings, index=False)
    changed_test = prepare_futures_run(agent_config, task_kind="mining", run_id="changed-test", agent=True)
    after = json.loads((Path(changed_test["run_dir"]) / "agent_report.json").read_text(encoding="utf-8"))
    assert not after["trials"][0]["cache"]["evaluation_hit"]
    assert after["trials"][0]["preview"] == report["trials"][0]["preview"]
    assert after["diagnostics"] == report["diagnostics"]


def test_module8_llm_agent_uses_only_the_configured_chat_model(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    backend = pytest.importorskip("quantaalpha.llm.client")
    from quantaalpha.futures.agent import _llm_proposals

    settings = {
        "chat_openai_api_key": "test-chat-key", "chat_model": "test-chat-model", "reasoning_model": "",
        "openai_base_url": "http://127.0.0.1:9000/v1", "chat_stream": False, "max_retry": 1,
        "use_azure": False, "use_llama2": False, "use_gcr_endpoint": False, "log_llm_chat_content": False,
        "dump_chat_cache": False, "use_chat_cache": False, "dump_embedding_cache": False, "use_embedding_cache": False,
    }
    for name, value in settings.items():
        monkeypatch.setattr(backend.LLM_SETTINGS, name, value)

    candidate = {"name": "test_factor", "expressions": {"momentum": "TS_SUM($return, 5)"}}
    message = SimpleNamespace(content=json.dumps({"candidates": [candidate]}))
    create = Mock(return_value=SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")]))
    client = Mock(return_value=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    monkeypatch.setattr(backend.openai, "OpenAI", client)

    assert _llm_proposals({"market": ["SHFE"]}) == [candidate]
    client.assert_called_once_with(api_key="test-chat-key", base_url="http://127.0.0.1:9000/v1")
    assert create.call_args.kwargs["model"] == "test-chat-model"
    assert create.call_args.kwargs["response_format"] == {"type": "json_object"}


def test_module9_web_and_cli_read_independent_ledgers(research_snapshot):
    pytest.importorskip("fastapi")
    httpx = pytest.importorskip("httpx")
    path, _ = research_snapshot
    config, *_ = _inputs(path)
    command = subprocess.run(
        [sys.executable, "-B", "-m", "quantaalpha.futures", "-c", str(path), "--simulate", "--run-id", "cli-sim"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert command.returncode == 0, command.stderr
    cli = json.loads(command.stdout)
    spec = importlib.util.spec_from_file_location("futures_final_test_api", ROOT / "frontend-v2/backend/app.py")
    backend = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backend)

    async def verify():
        query = {"configPath": str(path)}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=backend.app), base_url="http://test") as client:
            tasks = {}
            for mode in ("simulation", "prepare"):
                response = await client.post("/api/v1/futures/start", json={**query, "mode": mode})
                assert response.status_code == 200, response.text
                tasks[mode] = response.json()["data"]["taskId"]
            for mode, task_id in tasks.items():
                deadline = time.monotonic() + 25
                while True:
                    result = await client.get(f"/api/v1/futures/tasks/{task_id}")
                    task = result.json()["data"]["task"]
                    if task["status"] != "running" or time.monotonic() >= deadline:
                        break
                    await asyncio.sleep(.05)
                assert task["status"] == "completed", task
            archived = await client.get("/api/v1/futures/runs", params=query)
            assert len(archived.json()["data"]["runs"]) == 3
            web = (await client.get(f"/api/v1/futures/runs/{tasks['simulation']}", params=query)).json()["data"]
            assert web["manifest"]["run_id"] == tasks["simulation"] and web["equity"]
            assert web["manifest"]["cache"]["evaluation_hit"]
            assert {point["phase"] for point in web["equity"]} == {"validation", "test"}
            for kind in ("simulation_orders", "simulation_fills", "simulation_equity", "settlement", "simulation_contract_pnl"):
                download = await client.get(f"/api/v1/futures/runs/{tasks['simulation']}/files/{kind}", params=query)
                assert download.content == (Path(cli["run_dir"]) / cli["files"][kind]).read_bytes()
            assert (await client.get(f"/api/v1/futures/runs/{tasks['prepare']}/files/simulation_fills", params=query)).status_code == 404

            future = (await client.post("/api/v1/futures/start", json={**query, "mode": "agent"})).json()
            task_id = future["data"]["taskId"]
            cancel = await client.delete(f"/api/v1/futures/tasks/{task_id}")
            assert cancel.status_code == 200, cancel.text
            assert read_manifest(config.output_dir, task_id)["status"] == "cancelled"

    asyncio.run(verify())
    assert run_preview(config.output_dir, "cli-sim")["reports"]["simulation_report"]["test"]
    with pytest.raises(FileNotFoundError):
        artifact_path(config.output_dir, "cli-sim", {"files": {"secret": "../secret.json"}}, "secret")
