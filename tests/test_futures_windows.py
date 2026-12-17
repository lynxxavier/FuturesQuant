"""End-to-end research date controls against isolated local snapshots."""

import asyncio
from dataclasses import replace
from datetime import date
import json
from pathlib import Path
import runpy

import httpx
import pandas as pd
import pytest
import yaml

from quantaalpha.futures.config import load_futures_config
from quantaalpha.futures.windows import apply_window, trading_days, window_dates
from test_futures_preparation import DAYS, ROOT, snapshot
from test_futures_research import research_snapshot


def interval(start=0, train=1, validation=4, test=5):
    return dict(start_date=DAYS[start], train_end=DAYS[train], validation_end=DAYS[validation], test_end=DAYS[test])


def test_available_days_and_independent_config(research_snapshot):
    path, _ = research_snapshot
    original = path.read_bytes()
    cfg = load_futures_config(path)
    assert trading_days(replace(cfg, end_date=None)) == list(DAYS[:6])
    assert trading_days(replace(cfg, exchanges=("CFFEX",))) == list(DAYS[1:6])
    adjusted = apply_window(cfg, interval(1, 2, 3, 4))
    assert adjusted.end_date == adjusted.test_end == date.fromisoformat(DAYS[4])
    assert window_dates(adjusted) == interval(1, 2, 3, 4)
    assert adjusted.digest() != cfg.digest()
    assert window_dates(cfg) == interval(validation=3)
    assert path.read_bytes() == original
    bars = cfg.tables["bars"]
    table = pd.read_csv(bars)
    table.loc[table.trade_date.ne(DAYS[2])].to_csv(bars, index=False)
    assert DAYS[2] not in trading_days(cfg)


def test_api_rejects_invalid_ranges_before_dispatch(research_snapshot):
    path, _ = research_snapshot
    backend = runpy.run_path(str(ROOT / "frontend-v2/backend/app.py"))

    async def verify():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=backend["app"]), base_url="http://test") as client:
            body = {"configPath": str(path), "mode": "agent", "researchWindow": interval()}
            for invalid in (
                {"researchWindow": {**interval(), "train_end": "2024-01-06"}},
                {"researchWindow": interval(0, 3, 3, 5)},
                {"researchWindow": interval(0, 1, 2, 5)},
                {"researchWindow": interval(0, 1, 4, 7)},
                {"researchWindow": interval(1, 1, 4, 5)},
                {"researchWindow": {"start_date": DAYS[0]}},
                {"mode": "sync", "start": DAYS[0], "end": DAYS[5]},
                {"mode": "gm"},
                {"mode": "agent", "agentMode": "semi_auto"},
            ):
                response = await client.post("/api/v1/futures/start", json={**body, **invalid})
                assert response.status_code == 422, response.text
            stale = await client.post("/api/v1/futures/start", json={**body, "profileSha256": "stale"})
            assert stale.status_code == 409
            assert not backend["tasks"]

    asyncio.run(verify())


def test_web_dates_reach_offline_mining_and_holdout(research_snapshot):
    path, _ = research_snapshot
    raw = yaml.safe_load(path.read_text(encoding="utf8"))
    # Extend the six-session fixture to the end of its eight-session calendar.
    # This leaves an evaluable validation cross-section after the entry/exit lag.
    bars_path = path.parent / raw["data"]["bars"]
    bars = pd.read_csv(bars_path)
    final = bars.loc[bars.trade_date.eq(DAYS[5])]
    extra = [final.assign(trade_date=day, available_at=day + "T17:30:00+08:00") for day in DAYS[6:]]
    pd.concat([bars, *extra]).to_csv(bars_path, index=False)
    raw["market"]["end_date"] = DAYS[-1]
    raw["data"]["version"] = "gm-daily-offline-test"
    raw["agent"] = {"mode": "single", "provider": "fixed"}
    path.write_text(yaml.safe_dump(raw), encoding="utf8")
    original = path.read_bytes()
    cfg = load_futures_config(path)
    app = runpy.run_path(str(ROOT / "frontend-v2/backend/app.py"))["app"]

    async def run(client, mode, window):
        response = await client.post("/api/v1/futures/start", json={
            "configPath": str(path), "mode": mode, "profileSha256": cfg.digest(), "researchWindow": window,
        })
        assert response.status_code == 200, response.text
        job = response.json()["data"]["task"]
        assert job["config"]["researchWindow"] == window
        task_url = "/api/v1/futures/tasks/" + job["taskId"]
        for _ in range(600):
            task = (await client.get(task_url)).json()["data"]["task"]
            if task["status"] != "running":
                break
            await asyncio.sleep(.1)
        assert task["status"] == "completed", task["progress"]
        manifest = task["result"]
        directory = Path(manifest["run_dir"])
        expected = apply_window(cfg, window)
        assert job["config"]["configSha256"] == expected.digest() == manifest["config_sha256"]
        assert manifest["research_window"] == window
        assert json.loads((directory / "config.json").read_text(encoding="utf8")) == expected.resolved()
        return directory, manifest

    async def verify():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            params = {"configPath": str(path)}
            profile = (await client.get("/api/v1/futures/profile", params=params)).json()["data"]
            assert profile["tradingDays"] == list(DAYS)
            selected = interval(0, 2, 5, 7)
            folder, job = await run(client, "agent", selected)
            assert "test_report" not in job["files"]
            assert job["summary"]["model_calls"] == 0
            predictions = pd.read_parquet(folder / "predictions.parquet")
            assert set(predictions.phase) == {"validation"}
            assert str(predictions.trade_date.min()) == DAYS[3]
            assert str(predictions.trade_date.max()) == DAYS[5]
            for window, allowed in [(selected, True), (interval(validation=3), False)]:
                query = dict(params, window=",".join(window.values()))
                runs = (await client.get("/api/v1/futures/runs", params=query)).json()["data"]["runs"]
                assert runs[0]["can_replay"] is allowed
            mismatch = await client.post("/api/v1/futures/start", json={
                **params, "mode": "gm", "winnerRun": job["run_id"], "researchWindow": interval(validation=3),
            })
            assert mismatch.status_code == 422
            assert "不匹配" in mismatch.json()["detail"]
            folder, _ = await run(client, "research", interval(1, 2, 4, 6))
            predictions = pd.read_parquet(folder / "predictions.parquet")
            assert set(predictions.query("phase == 'test'").trade_date.astype(str)) == {DAYS[5], DAYS[6]}
            labels = pd.read_parquet(folder / "labels.parquet")
            assert "outside_test_window" in set(labels.label_status)
            assert all(str(d) <= DAYS[6] for d in labels.scheduled_exit_trade_date.dropna())

    asyncio.run(verify())
    assert path.read_bytes() == original
