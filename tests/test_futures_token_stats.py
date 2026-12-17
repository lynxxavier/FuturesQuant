"""Tests for Main Agent (supervisor) token telemetry and resume deduplication."""
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1] / "frontend-v2" / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import token_stats  # noqa: E402


def test_collect_token_stats_deduplicates_resumed_chains(tmp_path):
    root = tmp_path / "results"
    (root / "run_p1").mkdir(parents=True)
    (root / "run_p2").mkdir(parents=True)

    # Paused parent run: 1 supervisor call (立项 = 1000 tokens)
    (root / "run_p1" / "manifest.json").write_text(json.dumps({
        "run_id": "run_p1", "status": "paused", "started_at": "2026-12-16T07:00:00+00:00",
        "supervision": {
            "model": "antigravity", "worker": "deepseek", "reused": 0,
            "usage": {"supervisor": {"calls": 1, "tokens": 1000, "estimated": 0, "max_calls": 3, "max_tokens": 30000},
                      "worker": {"calls": 1, "tokens": 5000, "estimated": 1, "max_calls": 12, "max_tokens": 200000}},
            "requests": [{"role": "supervisor", "step": "立项", "tokens": 1000, "estimated": False, "status": "ok"}],
        },
    }), encoding="utf-8")

    # Resumed child run carrying forward parent's record + adding 中期审查 & 最终审查
    (root / "run_p2" / "manifest.json").write_text(json.dumps({
        "run_id": "run_p2", "status": "completed", "resume_from": "run_p1", "started_at": "2026-12-16T08:00:00+00:00",
        "supervision": {
            "model": "antigravity", "worker": "deepseek", "reused": 1,
            "usage": {"supervisor": {"calls": 3, "tokens": 4200, "estimated": 0, "max_calls": 3, "max_tokens": 30000},
                      "worker": {"calls": 8, "tokens": 48000, "estimated": 0, "max_calls": 12, "max_tokens": 200000}},
            "requests": [
                {"role": "supervisor", "step": "立项", "tokens": 1000, "estimated": False, "status": "ok"},
                {"role": "supervisor", "step": "中期审查", "tokens": 1700, "estimated": False, "status": "ok"},
                {"role": "supervisor", "step": "最终审查", "tokens": 1500, "estimated": False, "status": "ok"},
            ],
        },
    }), encoding="utf-8")

    res = token_stats.collect_token_stats(root)
    s = res["summary"]
    assert s["raw_runs"] == 2
    assert s["total_runs"] == 1
    assert s["superseded_runs"] == 1
    # Must NOT double-count run_p1's 1000 tokens!
    assert s["supervisor_total_tokens"] == 4200
    assert s["supervisor_total_calls"] == 3
    assert s["supervisor_avg_tokens_per_run"] == 4200
    assert s["supervisor_avg_tokens_per_call"] == 1400
    assert s["reused_calls"] == 1

    steps = {item["step"]: item for item in res["by_step"]}
    assert steps["立项"]["avg_tokens"] == 1000
    assert steps["中期审查"]["avg_tokens"] == 1700
    assert steps["最终审查"]["avg_tokens"] == 1500
    assert any(r["run_id"] == "run_p1" and r["superseded"] for r in res["runs"])
