"""Tests for live mining progress aggregation and run preview integration."""
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1] / "frontend-v2" / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import mining_progress as mp  # noqa: E402


def test_live_progress_waiting_for_inbox_and_trials(tmp_path, monkeypatch):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    monkeypatch.setenv("FQ_AGENT_INBOX", str(inbox))

    root = tmp_path / "results"
    run_id = "run_live_1"
    run_dir = root / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "reference").mkdir()
    (run_dir / "reference" / "predictions.parquet").write_bytes(b"stub")

    (run_dir / "manifest.json").write_text(json.dumps({
        "run_id": run_id, "stage": "futures_agent", "status": "running",
        "started_at": "2026-12-16T08:00:00+00:00",
        "summary": {"decision_days": 800, "selected_products": 82},
        "supervision": {
            "round": 2,
            "decisions": [{"step": "立项", "hypothesis": "h"}],
            "requests": [
                {"role": "supervisor", "step": "立项", "tokens": 900, "estimated": False, "status": "ok"},
                {"role": "worker", "step": "生成表达式", "tokens": 3000, "estimated": False, "status": "ok"},
                {"role": "supervisor", "step": "中期审查", "tokens": 1200, "estimated": True, "status": "pending"},
            ],
            "shortlist": [],
        },
    }), encoding="utf-8")

    (run_dir / "agent_progress.json").write_text(json.dumps({
        "trials": [
            {
                "round": 1, "candidate": "00001", "branch": 0, "phase": "original",
                "name": "ctrl_a", "status": "evaluated", "quality": 0.012,
                "expressions": {"f1": "RANK($return)"},
                "preview": {"predictive": {"rank_ic_days": 802, "daily_rank_icir": 0.15}},
                "review": {"first_half_ic": 0.01, "second_half_ic": 0.014, "paired_ic_delta": 0.008},
                "cache": {"evaluation_hit": True},
            },
            {
                "round": 2, "candidate": "00002", "branch": 0, "phase": "mutate",
                "name": "bad_expr", "status": "rejected", "reason": "invalid syntax",
                "expressions": {"f2": "BAD()"},
            },
        ]
    }), encoding="utf-8")

    (inbox / "req123.request.json").write_text(json.dumps({
        "id": "req123", "step": "中期审查", "run_id": run_id, "created_at": "2026-12-16T08:05:00+00:00",
    }), encoding="utf-8")

    task = {
        "taskId": run_id, "status": "running", "stage": "futures_agent",
        "progress": {"phase": "supervision", "message": "等待主 Agent（Antigravity）回复 · 中期审查"},
        "config": {"agentMode": "semi_auto"},
    }
    live = mp.build_live_progress(
        root, task, project_root=tmp_path,
        agent_config={"rounds": 3, "directions": 1, "candidates_per_round": 3, "review_after_round": 2},
    )
    assert live["pending_inbox"]["id"] == "req123"
    assert live["pending_inbox"]["step"] == "中期审查"
    assert live["attempted_trials"] == 2
    assert live["evaluated_trials"] == 1
    assert live["rejected_trials"] == 1
    assert live["best_trial"]["candidate"] == "00001"
    assert live["trials"][0]["cache_hit"] is True
    assert 20 < live["percent"] < 95
    mid_step = next(s for s in live["steps"] if s["key"] == "mid_review")
    assert mid_step["status"] == "waiting"


def test_live_progress_completed_run(tmp_path):
    root = tmp_path / "results"
    run_id = "done_1"
    (root / run_id).mkdir(parents=True)
    (root / run_id / "manifest.json").write_text(json.dumps({
        "run_id": run_id, "stage": "futures_agent", "status": "completed",
        "started_at": "2026-12-16T08:00:00+00:00",
        "finished_at": "2026-12-16T08:03:20+00:00",
        "supervision": {
            "round": 3, "accepted": "00001",
            "decisions": [{"step": "立项"}, {"step": "中期审查", "action": "CONTINUE"}, {"step": "最终审查", "action": "ACCEPT"}],
            "requests": [],
        },
    }), encoding="utf-8")

    task = {"taskId": run_id, "status": "completed", "stage": "futures_agent", "progress": {"message": "完成"}, "config": {"agentMode": "semi_auto"}}
    live = mp.build_live_progress(root, task, project_root=tmp_path, agent_config={"rounds": 3, "directions": 1, "candidates_per_round": 3, "review_after_round": 2})
    assert live["percent"] == 100
    assert live["elapsed_seconds"] == 200
    assert all(s["status"] == "done" for s in live["steps"])
