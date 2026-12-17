"""Formal calendar, three-way splits, validation-only approval and independent replay. Offline only."""
import json
from dataclasses import replace
from datetime import date, timedelta

import pandas as pd
import pytest

from quantaalpha.futures.config import FormalPlan
from quantaalpha.futures.formal import begin_access, guard, coverage
from quantaalpha.futures.gm_backtest import freeze_winner
from quantaalpha.futures.prepare import prepare_futures_run
from quantaalpha.futures.windows import window_dates, apply_window
from test_futures_preparation import snapshot, DAYS
from test_futures_research import research_snapshot
from test_futures_supervision import dual, mine


@pytest.fixture
def formal(dual):
    cfg, decisions, lead, worker = dual
    dates = pd.bdate_range(DAYS[0], periods=46).date
    for name in ["bars", "sessions", "openings"]:
        path = cfg.openings if name == "openings" else cfg.tables[name]
        f = pd.read_parquet(path) if name == "openings" else pd.read_csv(path)
        parts = [f.loc[f.trade_date <= DAYS[5]]]
        for i in range(6, len(dates)):
            piece = f.loc[f.trade_date == DAYS[5]].copy()
            for k in ("trade_date", "quote_at", "start_at", "end_at", "available_at"):
                if k in piece:
                    piece[k] = (piece[k].str.replace(DAYS[5], str(dates[i]), regex=False)
                                .str.replace(DAYS[4], str(dates[i-1]), regex=False))
            if name == "openings":
                piece["open_price"] += piece.exchange.map({"SHFE": 4, "CFFEX": -7}) * (i - 5)
            if name == "bars":
                piece["open_interest"] += i
            parts.append(piece)
        frame = pd.concat(parts, ignore_index=True)
        if name == "openings":
            frame.to_parquet(path, index=False)
        else:
            frame.to_csv(path, index=False)
    config = replace(cfg, start_date=dates[1], train_end=dates[10], validation_end=dates[32],
                     test_end=dates[42], end_date=dates[42], formal=FormalPlan(dates[0]),
                     exchanges=("SHFE", "CFFEX"), training=replace(cfg.training, validation_block_days=4))
    return config, decisions, lead, worker


def test_calendar_and_access(formal):
    cfg = formal[0]
    assert coverage(cfg)["counts"] == [10, 22, 10]
    assert coverage(cfg)["warmup_days"] == 1
    assert set(window_dates(cfg)) == {"start_date", "train_end", "validation_end", "test_end", "horizon"}
    for mode, kwargs in (("gm", {}), ("agent", {"agent_mode": "single"}), ("simulation", {})):
        with pytest.raises(ValueError):
            guard(cfg, mode, **kwargs)
    values = dict(window_dates(cfg), horizon=5, test_end="2099-04-30")
    moved = apply_window(cfg, values)
    assert moved.label_horizon_days == 5 and moved.test_end == date(2099, 4, 30)
    assert not coverage(moved)["development"]
    with pytest.raises(ValueError, match="封存"):
        guard(moved, "gm", winner="something")
    with pytest.raises(ValueError):
        apply_window(cfg, dict(values, review_end=values["validation_end"]))
    with pytest.raises(ValueError):
        apply_window(cfg, dict(values, horizon=2))


def test_diagnostic_uses_whole_validation_and_no_test(formal):
    cfg = formal[0]
    manifest = prepare_futures_run(cfg, task_kind="backtest", research=True)
    assert manifest["task_kind"] == "mining" and "test_report" not in manifest["files"]
    directory = cfg.output_dir / manifest["run_id"]
    labels = pd.read_parquet(directory / "labels.parquet")
    assert labels.scheduled_exit_trade_date.dropna().max() <= cfg.validation_end
    assert pd.read_parquet(directory / "features.parquet").trade_date.min() == cfg.start_date
    pred = pd.read_parquet(directory / "predictions.parquet")
    assert pred.trade_date.max() == cfg.validation_end
    assert pred.fold.nunique() == 6 and set(pred.phase) == {"validation"}
    folds = json.loads((directory / "folds.json").read_text(encoding="utf8"))
    for fold in folds:
        cutoff = pd.Timestamp(fold["fit_as_of"]).tz_convert("Asia/Shanghai")
        assert cutoff.date() <= date.fromisoformat(fold["score_start"])
        assert pd.Timestamp(fold["last_train_label_available_at"]) < cutoff
    assert pd.Timestamp(folds[0]["fit_as_of"]).date() == cfg.train_end + timedelta(days=1)
    assert pd.read_parquet(directory / "universe.parquet").trade_date.max() == cfg.validation_end


def test_validated_candidate_frozen_before_separate_test(formal, monkeypatch):
    cfg, _, lead, worker = formal
    m = mine(cfg)
    assert m["status"] == "completed", m["progress"]
    assert m["formal_review"]["status"] == "approved"
    assert len(lead) == 3 and len(worker) == 8
    assert "incremental" in lead[-1] and all("incremental" not in p for p in lead[:-1])
    assert "黑色系" in lead[-1]["incremental"]["sectors"]
    assert "frozen_plan" in m["files"]
    assert not any("test_report" in prompt for prompt in worker)
    assert "test_report" not in m["files"]
    run = m["run_id"]
    overlap = replace(cfg, validation_end=cfg.validation_end + timedelta(days=1))
    with pytest.raises(ValueError, match="冻结方案"):
        begin_access(overlap, "forbidden-development", development=True)
    selected, _ = freeze_winner(cfg, run)
    assert not selected.training.ridge_alpha_grid
    with pytest.raises(ValueError):
        freeze_winner(replace(cfg, label_horizon_days=5), run)
    from quantaalpha.futures import gm_backtest, gm_data
    monkeypatch.setattr(gm_data, "credentials", lambda **kw: None)
    monkeypatch.setattr(gm_backtest, "run_gm_backtest", lambda *args: None)
    original = cfg.openings.read_bytes()
    changed = pd.read_parquet(cfg.openings)
    changed.loc[0, "open_price"] += 1
    changed.to_parquet(cfg.openings, index=False)
    with pytest.raises(ValueError, match="禁止解封"):
        prepare_futures_run(cfg, task_kind="backtest", gm_backtest=True, winner_run=run)
    cfg.openings.write_bytes(original)
    result = prepare_futures_run(cfg, task_kind="backtest", gm_backtest=True, winner_run=run)
    root = cfg.output_dir / result["run_id"]
    signals = pd.read_parquet(root / "predictions.parquet")
    assert signals.trade_date.min() > cfg.validation_end
    assert set(signals.fold) == {"test_frozen"}
    assert "test_report" not in result["files"]
    with pytest.raises(ValueError, match="封存测试"):
        prepare_futures_run(cfg, task_kind="backtest", gm_backtest=True, winner_run=run)
    path = cfg.output_dir / run / "manifest.json"
    m["formal_approval"]["parameters"]["ridge_alpha"] = 33
    path.write_text(json.dumps(m), encoding="utf8")
    with pytest.raises(ValueError, match="审批"):
        freeze_winner(cfg, run)


def test_validation_can_repeat_but_cannot_become_test(formal):
    cfg, decisions, lead, _ = formal
    expanded = replace(cfg, validation_end=cfg.validation_end + timedelta(days=2))
    begin_access(expanded, "earlier-study", development=True)
    decisions[-1] = dict(action="REJECT", reason="证据不足")
    m = mine(cfg)
    assert m["status"] == "stopped" and "formal_approval" not in m
    begin_access(cfg, "repeat", development=True)
    with pytest.raises(ValueError, match="已被用于开发"):
        begin_access(cfg, "forbidden", test_ticket="test1")


def test_resume_reuses_validation_evidence_and_worker_calls(formal, monkeypatch):
    cfg, _, lead, worker = formal
    paused = mine(replace(cfg, agent=replace(cfg.agent, supervisor_max_calls=2)))
    assert paused["status"] == "paused" and paused["formal_review"]["status"] == "pending"
    from quantaalpha.futures import formal as gate
    monkeypatch.setattr(gate, "validation_evidence", lambda *a: pytest.fail("already evaluated"))
    resumed = mine(cfg, resume_from=paused["run_id"])
    assert resumed["status"] == "completed" and resumed["formal_review"]["status"] == "approved"
    assert len(lead) == 3 and len(worker) == 8 and resumed["supervision"]["reused"] == 10
    assert freeze_winner(cfg, resumed["run_id"])[1]["formal_approval"]["run"] == resumed["run_id"]


def test_formal_api_rejects_obsolete_splits_and_unapproved_backtests(formal, monkeypatch):
    import asyncio
    import runpy
    import httpx
    from test_futures_preparation import ROOT
    cfg = formal[0]
    backend = runpy.run_path(str(ROOT / "frontend-v2/backend/app.py"))
    monkeypatch.setitem(backend["_dispatch"].__globals__, "_futures_profile", lambda _: cfg)
    dates = window_dates(cfg)
    obsolete = dict(dates, review_end=dates["validation_end"])

    async def check():
        transport = httpx.ASGITransport(app=backend["app"])
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            for body in (dict(mode="gm"), dict(mode="simulation"), dict(mode="agent", agentMode="single"),
                         dict(mode="research", researchWindow=obsolete), dict(mode="research", researchWindow=dict(dates, horizon=3))):
                response = await client.post("/api/v1/futures/start", json=body)
                assert response.status_code == 422, response.text
            assert not backend["tasks"]

    asyncio.run(check())


def test_three_period_defaults_and_legacy_config_migration():
    from quantaalpha.futures.config import load_futures_config, read_config
    from test_futures_preparation import ROOT

    path = ROOT / "configs/futures.formal.yaml"
    current = load_futures_config(path)
    assert window_dates(current) == {
        "start_date": "2018-01-01", "train_end": "2022-12-31",
        "validation_end": "2026-04-30", "test_end": "2027-04-30", "horizon": 5,
    }
    assert current.label_vol_standardized is True
    assert current.agent.directions == 4 and current.agent.rounds == 2 and current.agent.candidates_per_round == 6
    assert current.gm.commission_ratio == 0.0002 and current.gm.slippage_ratio == 0.0002
    assert current.formal.warmup_start == date(2017, 1, 1)
    raw = read_config(path)
    assert "review_end" not in raw["formal"]
    raw["formal"]["review_end"] = "2026-04-30"
    raw["research"]["validation_end"] = "2024-12-31"
    old = load_futures_config(path, document=raw)
    assert old.resolved() == current.resolved()


def test_previous_review_data_cannot_be_reclassified_as_test(formal):
    from contextlib import closing
    from quantaalpha.futures.formal import audit_db

    cfg = formal[0]
    with closing(audit_db(cfg)) as db, db:
        db.execute("INSERT INTO audit(ts,event,run,first,last,horizon) VALUES(?,?,?,?,?,?)",
                   ("archive", "v2", "old-review", str(cfg.validation_end + timedelta(days=1)),
                    str(cfg.test_end), 1))
    with pytest.raises(ValueError, match="已被用于开发或复核"):
        begin_access(cfg, "must-not-open", test_ticket="ticket")
