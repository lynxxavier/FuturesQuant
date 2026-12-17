"""Tests for the enriched futures factor library backend & API."""
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

import pandas as pd
import pytest
from httpx import ASGITransport, AsyncClient

BACKEND_DIR = Path(__file__).resolve().parents[1] / "frontend-v2" / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import factor_library as fl  # noqa: E402
from quantaalpha.futures.config import load_futures_config  # noqa: E402


def _load_app():
    spec = importlib.util.spec_from_file_location("futures_backend_app", BACKEND_DIR / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.app


def test_ast_normalization_and_roll_risk_audit():
    # Equivalent formatting collapses to the exact same canonical id.
    a = fl.analyze_expression("RANK( ($close - $settlement) / $settlement )")
    b = fl.analyze_expression("RANK(($close-$settlement)/$settlement)")
    assert a["canonical_id"] == b["canonical_id"]
    assert a["roll_risk"]["level"] == "low"
    assert "尾盘与日内结构" in a["categories"]

    # Raw price or OI inside cross-day rolling triggers high roll risk.
    raw_close = fl.analyze_expression("TS_MEAN($close, 20)")
    assert raw_close["roll_risk"]["level"] == "high"
    assert "TS_MEAN($close)" in raw_close["roll_risk"]["reason"]

    raw_oi = fl.analyze_expression("DELTA($open_interest, 5)")
    assert raw_oi["roll_risk"]["level"] == "high"

    # Intraday volume/OI ratio inside TS_MEAN is medium risk (not high).
    turn = fl.analyze_expression("RANK(TS_MEAN($volume / $open_interest, 5))")
    assert turn["roll_risk"]["level"] == "medium"

    # Continuous return and term_structure are low roll risk.
    clean = fl.analyze_expression("TS_CORR($return, $oi_change, 20) + TS_ZSCORE($term_structure, 20)")
    assert clean["roll_risk"]["level"] == "low"
    assert "期限结构" in clean["categories"] and "持仓与资金流" in clean["categories"]


def _seed_library(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root / "factor_library.sqlite3")
    with db:
        db.execute("""CREATE TABLE futures_factors (
            factor_id TEXT PRIMARY KEY, asset_class TEXT NOT NULL,
            name TEXT NOT NULL, expression TEXT NOT NULL, context_json TEXT NOT NULL)""")
        db.execute("""CREATE TABLE development_evaluations (
            factor_id TEXT NOT NULL, run_id TEXT NOT NULL, evaluation_json TEXT NOT NULL,
            PRIMARY KEY (factor_id, run_id))""")
        # Same expression saved twice under two profiles -> must merge!
        ctx1 = json.dumps({"data_version": "gm-daily-pilot", "train_end": "2026-02-26", "validation_end": "2026-03-13"})
        ctx2 = json.dumps({"data_version": "gm-daily-formal-201701-202611", "train_end": "2022-12-31", "validation_end": "2026-04-30"})
        ev1 = json.dumps({"preview": {"predictive": {"mean_daily_rank_ic": 0.04, "daily_rank_icir": 0.3, "rank_ic_days": 9}}})
        ev2 = json.dumps({
            "preview": {"predictive": {"mean_daily_rank_ic": 0.015, "daily_rank_icir": 0.45, "rank_ic_days": 300}},
            "diagnostics": {"supervision": {"accepted": "00001", "shortlist": [
                {"candidate": "00001", "first_half_ic": 0.012, "second_half_ic": 0.018, "paired_ic_delta": 0.008, "short_sample": False}
            ]}},
        })
        db.execute("INSERT INTO futures_factors VALUES ('f1','futures','curve','$term_structure',?)", (ctx1,))
        db.execute("INSERT INTO futures_factors VALUES ('f2','futures','curve_formal','($term_structure)',?)", (ctx2,))
        db.execute("INSERT INTO futures_factors VALUES ('f3','futures','curve_clone','2 * $term_structure',?)", (ctx2,))
        db.execute("INSERT INTO development_evaluations VALUES ('f1','run_pilot',?)", (ev1,))
        db.execute("INSERT INTO development_evaluations VALUES ('f2','run_formal',?)", (ev2,))
        db.execute("INSERT INTO development_evaluations VALUES ('f3','run_formal',?)", (ev2,))
    db.close()

    # Manifests + linked GM backtest + features.parquet for correlation test
    (root / "run_formal").mkdir()
    (root / "run_formal" / "manifest.json").write_text(json.dumps({
        "run_id": "run_formal", "stage": "futures_agent", "status": "completed",
        "formal_approval": {"batch": "b1"}, "formal_review": {"status": "approved"},
        "research_window": {"start_date": "2018-01-01", "train_end": "2022-12-31", "validation_end": "2026-04-30", "test_end": "2027-04-30", "horizon": 1},
        "finished_at": "2026-12-16T08:00:00+00:00",
    }), encoding="utf-8")
    df = pd.DataFrame({
        "trade_date": ["2025-01-02"] * 25,
        "instrument": [f"SHFE.P{i}" for i in range(25)],
        "factor_curve_formal": [float(i) for i in range(25)],
        "factor_curve_clone": [float(i) * 2.0 for i in range(25)],
    })
    df.to_parquet(root / "run_formal" / "features.parquet", index=False)

    (root / "run_gm").mkdir()
    (root / "run_gm" / "gm_request.json").write_text(json.dumps({"winner_run": "run_formal"}), encoding="utf-8")
    (root / "run_gm" / "manifest.json").write_text(json.dumps({
        "run_id": "run_gm", "stage": "futures_gm", "status": "completed",
        "files": {"gm_request": "gm_request.json"},
        "summary": {"gm_net_return": 0.0625, "execution_verified": True, "gm_orders": 10, "gm_fills": 10, "gm_rejections": 0},
        "finished_at": "2026-12-16T09:00:00+00:00",
    }), encoding="utf-8")


def test_list_dedup_correlation_lifecycle_and_combo(tmp_path):
    root = tmp_path / "results"
    _seed_library(root)

    res = fl.list_factors(root)
    assert res["summary"]["raw_rows"] == 3
    assert res["summary"]["total"] == 2
    assert res["summary"]["merged_duplicates"] == 1
    assert res["summary"]["redundant"] == 2

    curve = next(f for f in res["factors"] if f["name"] == "curve")
    assert curve["duplicate_count"] == 1
    assert curve["evaluations"] == 2
    assert curve["is_formal"] and curve["formal_approved"]
    assert curve["stage"] == "gm_verified"
    assert curve["gm_runs"][0]["net_return"] == 0.0625
    assert curve["best"]["paired_ic_delta"] == 0.008
    assert curve["redundant"] is True and curve["max_corr"] == 1.0

    # Archive & restore lifecycle
    fl.set_factor_status(root, curve["canonical_id"], "archived", note="duplicate test")
    hidden = fl.list_factors(root, include_archived=False)
    assert all(f["canonical_id"] != curve["canonical_id"] for f in hidden["factors"])
    fl.set_factor_status(root, curve["canonical_id"], "active")

    # Combo config creation & validation via load_futures_config
    base_cfg = Path(__file__).resolve().parents[1] / "configs" / "futures.yaml"
    combo = fl.create_combo_config(base_cfg, root, [curve["canonical_id"]], label="diag")
    assert combo["factorCount"] == 1
    assert "$term_structure" in combo["yamlSnippet"]
    loaded = load_futures_config(combo["configPath"])
    assert loaded.factors.expressions == {"curve": "$term_structure"}

    # Delete removes all raw duplicate rows
    deleted = fl.delete_factor(root, curve["canonical_id"])
    assert deleted["deleted_rows"] == 2
    after = fl.list_factors(root)
    assert after["summary"]["total"] == 1


@pytest.mark.anyio
async def test_factor_library_api_endpoints(tmp_path):
    root = tmp_path / "results"
    _seed_library(root)
    base_cfg = Path(__file__).resolve().parents[1] / "configs" / "futures.yaml"
    cfg_copy = tmp_path / "futures.yaml"
    cfg_copy.write_text(
        base_cfg.read_text(encoding="utf-8").replace("output_dir: ../data/results/futures", f"output_dir: {root.as_posix()}"),
        encoding="utf-8",
    )
    app = _load_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as client:
        r = await client.get("/api/v1/futures/factors", params={"configPath": str(cfg_copy)})
        assert r.status_code == 200
        payload = r.json()["data"]
        assert payload["summary"]["total"] == 2
        cid = payload["factors"][0]["canonical_id"]

        p = await client.patch(f"/api/v1/futures/factors/{cid}", json={"configPath": str(cfg_copy), "status": "archived"})
        assert p.status_code == 200 and p.json()["data"]["status"] == "archived"

        c = await client.post("/api/v1/futures/factors/combo", json={"configPath": str(cfg_copy), "canonicalIds": [cid]})
        assert c.status_code == 200 and c.json()["data"]["factorCount"] == 1

        d = await client.delete(f"/api/v1/futures/factors/{cid}", params={"configPath": str(cfg_copy)})
        assert d.status_code == 200 and d.json()["data"]["deleted_rows"] >= 1
