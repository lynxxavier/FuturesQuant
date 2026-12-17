"""Acceptance cases for futures configuration, market data and contract selection."""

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
import yaml

from quantaalpha.futures.config import EXCHANGES, load_futures_config
from quantaalpha.futures.market_data import load_market_data
from quantaalpha.futures.prepare import prepare_futures_run
from quantaalpha.futures.universe import build_universe


ROOT = Path(__file__).resolve().parents[1]
DAYS = ("2024-01-05", "2024-01-08", "2024-01-09", "2024-01-10", "2024-01-11",
        "2024-01-12", "2024-01-15", "2024-01-16")
OLD, NEXT, FAR = "RB2405", "RB2409", "RB2501"
CONTRACTS = (
    ("SHFE", "RB", OLD, "2024-05", 3500),
    ("SHFE", "RB", NEXT, "2024-09", 3600),
    ("SHFE", "RB", FAR, "2025-01", 3750),
    ("CFFEX", "IF", "IF2406", "2024-06", 4100),
)


def _day(day, clock):
    return f"{day}T{clock}:00+08:00"


@pytest.fixture
def snapshot(tmp_path):
    published = _day("2023-12-01", "17:00")
    quotes = {OLD: (210, 210, 100, 100, 90, 90), NEXT: (100, 120, 250, 260, 300, 305),
              FAR: (30, 35, 40, 45, 50, 55), "IF2406": (70, 80, 90, 100, 110, 120)}
    contracts, bars, sessions, rules = [], [], [], []
    for exchange, product, contract, expiry, price in CONTRACTS:
        contracts.append({
            "exchange": exchange, "product": product, "contract_code": contract, "delivery_month": expiry,
            "listed_on": DAYS[1] if exchange == "CFFEX" else "2024-01-01", "last_trade_date": f"{expiry}-15",
            "delivery_type": "cash" if exchange == "CFFEX" else "physical",
            "multiplier": 300 if exchange == "CFFEX" else 10, "tick_size": 1, "quote_unit": "CNY per unit",
            "available_at": published, "source": "fixture",
        })
        for i, day in enumerate(DAYS[:6]):
            if exchange == "CFFEX" and i == 0:
                continue
            bars.append({
                "exchange": exchange, "contract_code": contract, "trade_date": day, "open": price, "high": price,
                "low": price, "close": price, "settlement": price, "prev_settlement": price, "volume": 100,
                "open_interest": quotes[contract][i], "turnover": 100 * price, "upper_limit": price + 50,
                "lower_limit": price - 50, "status": "trading", "available_at": _day(day, "17:30"), "source": "fixture",
            })
    for exchange, product in (("SHFE", "RB"), ("CFFEX", "*")):
        for i, day in enumerate(DAYS):
            sessions.append({
                "exchange": exchange, "product": product, "trade_date": day, "session": "day", "session_type": "day",
                "start_at": _day(day, "09:00"), "end_at": _day(day, "15:00"),
                "available_at": published, "source": "calendar",
            })
            if exchange == "SHFE" and i > 0:
                sessions.append({
                    "exchange": exchange, "product": product, "trade_date": day, "session": "night", "session_type": "night",
                    "start_at": _day(DAYS[i - 1], "21:00"), "end_at": _day(DAYS[i - 1], "23:00"),
                    "available_at": published, "source": "calendar",
                })
        rules.append({
            "exchange": exchange, "product": product, "contract_code": "*",
            "valid_from": "2024-01-01", "valid_until": "", "margin_rate": 0.12,
            "open_fee": 2, "close_fee": 3, "close_today_fee": 5, "open_fee_basis": "per_lot",
            "close_fee_basis": "per_lot", "close_today_fee_basis": "per_lot",
            "available_at": published, "source": "initial_rule",
        })

    rules.append({**rules[0], "contract_code": OLD, "last_position_date": DAYS[5]})
    rules.append({
        **rules[0], "valid_from": DAYS[3], "margin_rate": 0.14,
        "available_at": _day(DAYS[2], "20:00"), "source": "updated_rule",
    })
    late_revision = next(bar for bar in bars if bar["contract_code"] == NEXT and bar["trade_date"] == DAYS[1])
    bars.append({**late_revision, "open_interest": 900, "available_at": _day(DAYS[1], "20:30"), "source": "late_revision"})
    frames = {name: pd.DataFrame(rows) for name, rows in (
        ("contracts", contracts), ("bars", bars), ("sessions", sessions), ("rules", rules),
    )}
    for name, frame in frames.items():
        frame.to_csv(tmp_path / f"{name}.csv", index=False)

    cfg = {
        "asset_class": "futures",
        "data": {
            "version": "fixture-v1", "rules_version": "rules-v1",
            **{name: f"{name}.csv" for name in frames},
        },
        "market": {
            "exchanges": ["SHFE", "CFFEX", "DCE"], "decision_time": "19:00",
            "start_date": DAYS[0], "end_date": DAYS[5],
        },
        "universe": {"roll_before_days": 1},
        "output_dir": "runs",
    }
    path = tmp_path / "futures.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return path, cfg, frames


def test_config_validation_and_resolution(snapshot):
    path, cfg, _ = snapshot
    settings = load_futures_config(path)
    assert settings.tables["contracts"] == path.parent / "contracts.csv"
    assert settings.output_dir == path.parent / "runs"
    assert load_futures_config(path, cfg).digest() == settings.digest()
    with pytest.raises(ValueError, match="unknown fields.*unknown"):
        load_futures_config(path, {**cfg, "unknown": True})
    with pytest.raises(ValueError, match="unique exchanges"):
        load_futures_config(path, {**cfg, "market": {"exchanges": ["SHFE", "SHFE"]}})
    with pytest.raises(ValueError, match="increasing order"):
        load_futures_config(path, {**cfg, "research": {"train_end": "2024-05-01"}})


def test_data_loading_csv_and_parquet(snapshot):
    path, cfg, frames = snapshot
    settings = load_futures_config(path)
    csv = load_market_data(settings)
    for name, frame in frames.items():
        frame.to_parquet(path.parent / f"{name}.parquet", index=False)
    parquet_settings = replace(settings, tables={name: p.with_suffix(".parquet") for name, p in settings.tables.items()})
    parquet = load_market_data(parquet_settings)
    pd.testing.assert_frame_equal(csv.bars, parquet.bars)
    pd.testing.assert_frame_equal(csv.rules, parquet.rules)
    pd.testing.assert_frame_equal(csv.sessions, parquet.sessions)
    pd.testing.assert_frame_equal(csv.contracts, parquet.contracts)
    assert csv.inputs["bars"]["sha256"] == load_market_data(settings).inputs["bars"]["sha256"]
    assert csv.inputs["bars"]["sha256"] != parquet.inputs["bars"]["sha256"]


def test_data_duplicate_and_conflict(snapshot):
    path, _, frames = snapshot
    bars = frames["bars"]
    duplicated = pd.concat([bars, bars.iloc[[0]]], ignore_index=True)
    duplicated.to_csv(path.parent / "bars.csv", index=False)
    settings = load_futures_config(path)
    data = load_market_data(settings)
    assert data.inputs["bars"]["input_rows"] == len(bars) + 1
    assert len(data.bars) == len(bars)
    duplicated.loc[len(bars), "volume"] += 1
    duplicated.to_csv(path.parent / "bars.csv", index=False)
    with pytest.raises(ValueError, match="conflicting revisions"):
        load_market_data(settings)


def test_configured_market_coverage_sessions_and_roll(snapshot):
    path, _, _ = snapshot
    settings = load_futures_config(path)
    data = load_market_data(settings)
    result = build_universe(data, settings)
    rb = result.universe.query("product_id == 'SHFE.RB'").set_index("trade_date")
    friday, monday, tuesday, wednesday, thursday = map(date.fromisoformat, DAYS[:5])
    assert rb.loc[friday, "target_contract"] == "SHFE.RB2405"
    assert rb.loc[friday, "target_trade_date"] == monday
    assert rb.loc[friday, "effective_at"].tz_convert("Asia/Shanghai").isoformat() == _day(DAYS[0], "21:00")
    assert rb.loc[tuesday, "decision_reason"] == "awaiting_confirmation"
    assert rb.loc[tuesday, "liquidity_leader"] == "SHFE.RB2409"
    assert rb.loc[tuesday, "target_contract"] == "SHFE.RB2405"
    assert rb.loc[wednesday, "decision_reason"] == "liquidity_roll"
    assert rb.loc[wednesday, "previous_target"] == "SHFE.RB2405"
    assert rb.loc[wednesday, "target_contract"] == "SHFE.RB2409"
    assert rb.loc[wednesday, "near_contract"] == "SHFE.RB2405"
    assert rb.loc[wednesday, "far_contract"] == "SHFE.RB2409"
    assert rb.loc[thursday, "signal_contract"] == "SHFE.RB2409"
    assert rb.loc[thursday, "continuous_return"] == 0
    assert not result.universe.duplicated(["trade_date", "product_id"]).any()

    candidate = result.candidates.query("contract_id == 'SHFE.RB2409'").set_index("trade_date")
    assert candidate.loc[monday, "open_interest"] == 120
    assert candidate.loc[tuesday, "rule_source"] == "initial_rule"
    assert candidate.loc[wednesday, "rule_source"] == "updated_rule"
    assert result.coverage.query("exchange == 'DCE'")["input_contracts"].eq(0).all()
    assert result.coverage.query("exchange == 'CFFEX'")["eligible_products"].sum() == 5

    daytime = build_universe(data, replace(settings, execution_session="day_open")).universe
    daytime_friday = daytime.query("product_id == 'SHFE.RB'").iloc[0]
    assert daytime_friday["target_trade_date"] == monday
    assert daytime_friday["effective_at"].tz_convert("Asia/Shanghai").isoformat() == _day(DAYS[1], "09:00")


def test_universe_covers_all_configured_exchanges(snapshot):
    path, cfg, frames = snapshot
    for name, frame in frames.items():
        source = frame.loc[frame["exchange"].eq("CFFEX")]
        added = [source.assign(exchange=exchange) for exchange in ("CZCE", "DCE", "GFEX", "INE")]
        pd.concat([frame, *added], ignore_index=True).to_csv(path.parent / f"{name}.csv", index=False)
    settings = load_futures_config(path, {**cfg, "market": {**cfg["market"], "exchanges": list(EXCHANGES)}})
    result = build_universe(load_market_data(settings), settings)
    selections = result.universe.dropna(subset=["target_contract"])
    assert set(selections["exchange"]) == set(EXCHANGES)
    assert set(selections["target_contract"].str.split(".").str[0]) == set(EXCHANGES)
    assert selections.groupby("trade_date")["exchange"].nunique().max() == len(EXCHANGES)


def test_preclose_quote_and_missing_rules_are_excluded(snapshot):
    path, _, frames = snapshot
    bars = frames["bars"]
    premature = bars["contract_code"].eq(NEXT) & bars["trade_date"].eq(DAYS[2])
    bars.loc[premature, "available_at"] = _day(DAYS[2], "14:00")
    bars.to_csv(path.parent / "bars.csv", index=False)
    frames["rules"].query("exchange == 'CFFEX'").to_csv(path.parent / "rules.csv", index=False)
    settings = load_futures_config(path)
    data = load_market_data(settings)
    result = build_universe(data, settings)
    rows = result.candidates.set_index(["trade_date", "contract_id"])
    assert rows.loc[(date.fromisoformat(DAYS[2]), "SHFE.RB2409"), "reason"] == "missing_bar"
    assert rows.loc[(date.fromisoformat(DAYS[3]), "SHFE.RB2409"), "reason"] == "missing_historical_rule"
    assert result.universe.query("product_id == 'SHFE.RB'")["target_contract"].isna().all()


def test_history_counts_only_bars_within_listing(snapshot):
    path, _, frames = snapshot
    bars = frames["bars"]
    monday = bars.loc[bars["contract_code"].eq("IF2406") & bars["trade_date"].eq(DAYS[1])].iloc[0].to_dict()
    before_listing = {**monday, "trade_date": DAYS[0], "available_at": _day(DAYS[0], "17:30")}
    pd.concat([bars, pd.DataFrame([before_listing])], ignore_index=True).to_csv(path.parent / "bars.csv", index=False)
    settings = load_futures_config(path)
    settings = replace(settings, universe=replace(settings.universe, min_history_days=2))
    result = build_universe(load_market_data(settings), settings)
    candidate = result.candidates.query("contract_id == 'CFFEX.IF2406'").iloc[0]
    assert candidate["trade_date"] == date.fromisoformat(DAYS[1])
    assert candidate["history_days"] == 1
    assert candidate["reason"] == "insufficient_history"


def test_universe_is_stable_as_of_cutoff_and_reporting_window(snapshot):
    path, _, _ = snapshot
    settings = load_futures_config(path)
    data = load_market_data(settings)
    full = build_universe(data, settings).universe
    day = date.fromisoformat(DAYS[3])
    cutoff = pd.Timestamp(_day(DAYS[3], "19:00"))
    as_of = replace(data, **{
        name: frame.loc[frame["available_at"].le(cutoff)]
        for name, frame in vars(data).items() if name != "inputs"
    })
    truncated = build_universe(as_of, replace(settings, start_date=day, end_date=day)).universe
    pd.testing.assert_frame_equal(
        full.loc[full["trade_date"].eq(day)].reset_index(drop=True), truncated, check_dtype=False,
    )


def test_expiry_buffer_and_missing_settlement(snapshot):
    path, _, frames = snapshot
    bars = frames["bars"]
    bars.loc[(bars["contract_code"].eq(NEXT)) & bars["trade_date"].eq(DAYS[2]), "settlement"] = None
    bars.to_csv(path.parent / "bars.csv", index=False)
    settings = load_futures_config(path)
    policy = replace(settings.universe, roll_open_interest_ratio=10)
    result = build_universe(load_market_data(settings), replace(settings, universe=policy))
    rows = result.candidates.set_index(["trade_date", "contract_id"])
    assert rows.loc[(date.fromisoformat(DAYS[2]), "SHFE.RB2409"), "reason"] == "missing_prices_or_settlement"
    assert rows.loc[(date.fromisoformat(DAYS[4]), "SHFE.RB2405"), "reason"] == "expiry_or_calendar_buffer"
    rb = result.universe.query("product_id == 'SHFE.RB'").set_index("trade_date")
    assert rb.loc[date.fromisoformat(DAYS[4]), "decision_reason"] == "previous_ineligible"
    assert rb.loc[date.fromisoformat(DAYS[4]), "target_contract"] == "SHFE.RB2409"


def test_daily_returns_group_by_contract(snapshot):
    from quantaalpha.futures.factors import build_factors

    path, _, frames = snapshot
    bars = frames["bars"]
    for contract, price in [(OLD, 3535), (NEXT, 3564)]:
        match = bars["contract_code"].eq(contract) & bars["trade_date"].eq(DAYS[1])
        bars.loc[match, ["open", "high", "low", "close", "settlement"]] = price
    bars.to_csv(path.parent / "bars.csv", index=False)
    config = load_futures_config(path)
    config = replace(config, factors=replace(config.factors, expressions={"ret": "$return"}))
    universe = build_universe(load_market_data(config), config)
    panel = build_factors(universe, config, grain="contract")
    friday, monday = map(date.fromisoformat, DAYS[:2])
    for contract, expected in [("SHFE.RB2405", 0.01), ("SHFE.RB2409", -0.01)]:
        assert pd.isna(panel.fields.loc[(friday, contract), "return"])
        assert panel.fields.loc[(monday, contract), "return"] == pytest.approx(expected)
        assert panel.values.loc[(monday, contract), "ret"] == pytest.approx(expected)
    assert pd.isna(panel.fields.loc[(monday, "CFFEX.IF2406"), "return"])


def test_run_isolation_and_failed_manifest(snapshot):
    path, _, _ = snapshot
    manifest = prepare_futures_run(path, run_id="qa-a")
    repeated = prepare_futures_run(path, run_id="qa-b")
    assert manifest["stage"] == "futures_preparation"
    assert manifest["config_sha256"] == repeated["config_sha256"]
    assert manifest["run_dir"] != repeated["run_dir"]
    assert manifest["summary"]["exchanges_without_bars"] == ["DCE"]
    assert manifest["summary"]["selected_products"] == 2
    assert (Path(manifest["run_dir"]) / manifest["files"]["coverage"]).is_file()
    with pytest.raises(FileExistsError):
        prepare_futures_run(path, run_id="qa-a")
    (path.parent / "rules.csv").unlink()
    with pytest.raises(ValueError, match="data.rules: file not found"):
        prepare_futures_run(path, run_id="qa-c")
    failed = json.loads((path.parent / "runs" / "qa-c" / "manifest.json").read_text(encoding="utf-8"))
    assert failed["status"] == "failed" and "files" not in failed


def test_cli_entries_and_web_share_futures_profile(snapshot):
    path, _, _ = snapshot
    pattern = path.parent / "runs"
    for args in (
        ["quantaalpha.cli", "mine", "--config-path", str(path)],
        ["quantaalpha.cli", "backtest", "--futures-config", str(path)],
        ["quantaalpha.backtest.run_backtest", "-c", str(path)],
    ):
        proc = subprocess.run([sys.executable, "-B", "-m", *args], cwd=ROOT, capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
    launcher = subprocess.run(
        [sys.executable, "-B", "launcher.py", "mine", "--config-path", str(path)], cwd=ROOT,
        capture_output=True, text=True,
    )
    assert launcher.returncode == 0, launcher.stderr
    cli_manifests = [json.loads(p.read_text(encoding="utf-8")) for p in pattern.glob("*/manifest.json")]
    assert sorted(m["task_kind"] for m in cli_manifests) == ["backtest", "backtest", "mining", "mining"]
    assert {m["config_sha256"] for m in cli_manifests} == {load_futures_config(path).digest()}

    pytest.importorskip("fastapi")
    httpx = pytest.importorskip("httpx")

    backend_path = ROOT / "frontend-v2" / "backend" / "app.py"
    spec = importlib.util.spec_from_file_location("quantaalpha_test_api", backend_path)
    backend = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backend)
    async def check_api():
        transport = httpx.ASGITransport(app=backend.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            started = {}
            for kind, field in (("mining", "futuresConfigPath"), ("backtest", "configPath")):
                response = await client.post(f"/api/v1/{kind}/start", json={field: str(path)})
                assert response.status_code == 200, response.text
                started[kind] = response.json()["data"]["taskId"]
            for kind, task_id in started.items():
                deadline = time.monotonic() + 20
                while True:
                    response = await client.get(f"/api/v1/{kind}/{task_id}")
                    result = response.json()["data"]["task"]
                    if result["status"] != "running" or time.monotonic() >= deadline:
                        break
                    await asyncio.sleep(0.05)
                assert result["status"] == "completed", result
                assert result["result"]["run_id"] == task_id
                assert result["result"]["task_kind"] == kind
                assert result["result"]["config_sha256"] == cli_manifests[0]["config_sha256"]
                assert result["metrics"] == {}
                expected = Path(cli_manifests[0]["run_dir"]) / "universe.parquet"
                actual = Path(result["result"]["run_dir"]) / "universe.parquet"
                pd.testing.assert_frame_equal(pd.read_parquet(expected), pd.read_parquet(actual))

    asyncio.run(check_api())
