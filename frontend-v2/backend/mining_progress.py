"""Live progress aggregation for futures mining and research tasks."""

from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _finite(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return round(float(value), 6)
    return None


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.astimezone()
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _pending_inbox_request(project_root: Path, run_id: str) -> dict[str, Any] | None:
    inbox = Path(os.environ.get("FQ_AGENT_INBOX") or project_root / "data" / "agent_inbox")
    if not inbox.is_dir():
        return None
    for path in sorted(inbox.glob("*.request.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        data = _read_json(path)
        if not data or data.get("run_id") != run_id:
            continue
        rid = data.get("id") or path.name.removesuffix(".request.json")
        if (inbox / f"{rid}.response.json").is_file():
            continue
        err_path = inbox / f"{rid}.error.txt"
        error = err_path.read_text(encoding="utf-8").strip() if err_path.is_file() else None
        return {
            "id": rid,
            "step": data.get("step") or "审查",
            "created_at": data.get("created_at"),
            "error": error or None,
        }
    return None


def _trial_entry(raw: dict[str, Any], shortlist_by_id: dict[str, dict[str, Any]]) -> dict[str, Any]:
    cid = str(raw.get("candidate") or "")
    pred = ((raw.get("preview") or {}).get("predictive")) or {}
    rev = raw.get("review") or shortlist_by_id.get(cid) or {}
    exprs = raw.get("expressions")
    expr_list = list(exprs.values()) if isinstance(exprs, dict) else (list(exprs) if isinstance(exprs, list) else [])
    cache = raw.get("cache") or {}
    return {
        "candidate": cid,
        "round": int(raw.get("round") or 0),
        "branch": int(raw.get("branch") or 0),
        "phase": raw.get("phase") or "",
        "name": str(raw.get("name") or cid),
        "status": raw.get("status") or "unknown",
        "reason": raw.get("reason"),
        "expressions": expr_list,
        "quality": _finite(raw.get("quality")),
        "rank_ic_days": pred.get("rank_ic_days") or rev.get("days"),
        "daily_rank_icir": _finite(pred.get("daily_rank_icir")),
        "first_half_ic": _finite(rev.get("first_half_ic")),
        "second_half_ic": _finite(rev.get("second_half_ic")),
        "paired_ic_delta": _finite(rev.get("paired_ic_delta")),
        "baseline_score_corr": _finite(rev.get("baseline_score_corr")),
        "incremental_ic": _finite(rev.get("incremental_ic")),
        "t_stat": _finite(rev.get("t_stat")),
        "mt_adjusted_t_stat": _finite(rev.get("mt_adjusted_t_stat")),
        "daily_turnover": _finite(rev.get("daily_turnover")),
        "cost_adj_sharpe": _finite(rev.get("cost_adj_sharpe")),
        "roll_day_return_share": _finite(rev.get("roll_day_return_share")),
        "max_library_corr": _finite(rev.get("max_library_corr")),
        "ic_decay": rev.get("ic_decay") if isinstance(rev.get("ic_decay"), dict) else None,
        "hard_gates": rev.get("hard_gates") if isinstance(rev.get("hard_gates"), dict) else None,
        "eligible": rev.get("eligible"),
        "cache_hit": bool(cache.get("evaluation_hit")),
    }


def _agent_steps(
    rounds: int,
    review_after: int,
    expected_per_round: int,
    supervised: bool,
    status: str,
    phase: str,
    message: str,
    manifest: dict[str, Any],
    supervision: dict[str, Any],
    trials: list[dict[str, Any]],
    has_reference: bool,
    pending_inbox: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], int, int]:
    """Compute ordered mining pipeline steps, current round and granular percent (0-100)."""
    requests = supervision.get("requests") or []
    decisions = supervision.get("decisions") or []
    decision_steps = {d.get("step") for d in decisions}
    req_by_step = {r.get("step"): r for r in requests if r.get("role") == "supervisor"}

    completed_round = int(supervision.get("round") or 0)
    trials_by_round: dict[int, int] = {}
    for t in trials:
        r = t["round"]
        if r > 0:
            trials_by_round[r] = trials_by_round.get(r, 0) + 1
    max_trial_round = max(trials_by_round.keys(), default=0)

    has_plan = "立项" in decision_steps
    has_mid = "中期审查" in decision_steps
    has_final = "最终审查" in decision_steps
    has_prepared = bool(manifest.get("summary", {}).get("decision_days")) or has_plan or bool(trials)

    if status == "completed":
        current_round = rounds
    else:
        current_round = max(completed_round, max_trial_round)
        if has_plan and current_round == 0 and (has_reference or any(r.get("role") == "worker" for r in requests)):
            current_round = 1
        elif completed_round > 0 and completed_round < rounds:
            if completed_round != review_after or has_mid:
                if any(r.get("role") == "worker" and r.get("status") == "pending" for r in requests):
                    current_round = max(current_round, completed_round + 1)

    steps: list[dict[str, Any]] = []

    def add(key: str, label: str, st: str, detail: str = "") -> None:
        steps.append({"key": key, "label": label, "status": st, "detail": detail})

    # 1. Data preparation
    add("prepare", "数据与合约准备", "done" if has_prepared else ("active" if status == "running" else "pending"),
        f"{manifest.get('summary', {}).get('selected_products', '')} 品种" if manifest.get("summary", {}).get("selected_products") else "")

    if supervised:
        # 2. Planning
        if has_plan:
            add("plan", "强模型立项", "done")
        elif pending_inbox and pending_inbox.get("step") == "立项":
            add("plan", "强模型立项", "waiting", "等待回复")
        elif req_by_step.get("立项", {}).get("status") == "pending" or ("立项" in message and status == "running"):
            add("plan", "强模型立项", "active")
        else:
            add("plan", "强模型立项", "pending")

        # 3. Baseline reference
        if status == "completed" or has_reference or trials or any(r.get("role") == "worker" for r in requests):
            add("baseline", "开发集基准", "done")
        elif has_plan and status == "running":
            add("baseline", "开发集基准", "active", "计算配置基准")
        else:
            add("baseline", "开发集基准", "pending")

    # 4. Mining rounds (+ mid-review checkpoint)
    for r in range(1, rounds + 1):
        count = trials_by_round.get(r, 0)
        detail = f"{count}/{expected_per_round} 候选" if expected_per_round else (f"{count} 候选" if count else "")
        if status == "completed" or completed_round >= r or (not supervised and max_trial_round > r):
            r_state = "done"
        elif current_round == r and status == "running" and not (pending_inbox and pending_inbox.get("step") in ("中期审查", "最终审查")):
            r_state = "active"
        elif count > 0 and status in ("paused", "stopped", "failed", "cancelled"):
            r_state = status if completed_round < r else "done"
        else:
            r_state = "pending"
        add(f"round_{r}", f"第 {r} 轮挖掘", r_state, detail)

        if supervised and r == review_after and review_after < rounds:
            if has_mid:
                mid_action = next((d.get("action") for d in decisions if d.get("step") == "中期审查"), "")
                add("mid_review", "中期审查", "done", mid_action or "")
            elif pending_inbox and pending_inbox.get("step") == "中期审查":
                add("mid_review", "中期审查", "waiting", "等待回复")
            elif req_by_step.get("中期审查", {}).get("status") == "pending" or ("中期审查" in message and status == "running"):
                add("mid_review", "中期审查", "active")
            elif completed_round >= review_after and status == "running":
                add("mid_review", "中期审查", "active")
            else:
                add("mid_review", "中期审查", "pending")

    if supervised:
        # 5. Final review
        if has_final:
            final_action = next((d.get("action") for d in decisions if d.get("step") == "最终审查"), "")
            add("final_review", "最终审查", "done", final_action or "")
        elif pending_inbox and pending_inbox.get("step") == "最终审查":
            add("final_review", "最终审查", "waiting", "等待回复")
        elif req_by_step.get("最终审查", {}).get("status") == "pending" or ("终审" in message or "增量检验" in message) and status == "running":
            add("final_review", "最终审查", "active", "计算板块与增量" if "增量" in message else "")
        elif completed_round >= rounds and status == "running":
            add("final_review", "最终审查", "active")
        else:
            add("final_review", "最终审查", "pending")

    # 6. Finish
    if status == "completed":
        add("finish", "归档入库", "done")
    elif status in ("paused", "stopped", "failed", "cancelled"):
        add("finish", "归档入库", status)
    elif has_final and status == "running":
        add("finish", "归档入库", "active")
    else:
        add("finish", "归档入库", "pending")

    # Granular percentage estimate (0..100)
    if status == "completed":
        pct = 100
    else:
        expected_total = max(1, rounds * max(1, expected_per_round))
        pct = 5
        if has_prepared:
            pct = 10
        if supervised:
            if has_plan:
                pct = 16
            if has_reference or any(r.get("role") == "worker" for r in requests):
                pct = 22
        trial_span = 62 if supervised else 80
        pct = max(pct, int(22 + trial_span * min(len(trials), expected_total) / expected_total))
        if supervised and has_mid:
            pct = max(pct, 66)
        if supervised and (pending_inbox and pending_inbox.get("step") == "最终审查"):
            pct = max(pct, 90)
        if supervised and has_final:
            pct = max(pct, 95)
        pct = min(98, pct)

    return steps, current_round, pct


def _generic_steps(stage: str, status: str, progress_pct: int) -> list[dict[str, Any]]:
    templates = {
        "futures_research": [("prepare", "数据准备"), ("factors", "因子与标签"), ("train", "滚动训练与预测"), ("finish", "归档结果")],
        "futures_gm": [("prepare", "冻结验证"), ("predict", "封存期预测"), ("gm", "掘金撮合回测"), ("audit", "成交核价")],
        "futures_sync": [("sync", "下载掘金合约与日线"), ("write", "生成快照与配置")],
        "futures_fundamentals": [("gm", "连接掘金终端"), ("fetch", "拉取仓单与会员持仓"), ("write", "写入 fundamentals.parquet")],
        "futures_preparation": [("prepare", "校验快照与合约映射")],
    }
    rows = templates.get(stage, [("run", "执行任务")])
    if status == "completed":
        return [{"key": k, "label": l, "status": "done", "detail": ""} for k, l in rows]
    step_size = 100 / max(1, len(rows))
    out = []
    for idx, (k, l) in enumerate(rows):
        if progress_pct >= (idx + 1) * step_size:
            st = "done"
        elif progress_pct >= idx * step_size:
            st = "active" if status == "running" else status
        else:
            st = "pending"
        out.append({"key": k, "label": l, "status": st, "detail": ""})
    return out


def build_live_progress(
    output_dir: Path | None,
    task: dict[str, Any],
    *,
    project_root: Path,
    agent_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble live step pipeline, trial list, call timeline and pending inbox status."""
    run_id = task["taskId"]
    stage = task.get("stage") or ""
    status = task.get("status") or "running"
    progress = task.get("progress") or {}
    phase = progress.get("phase") or ""
    message = progress.get("message") or ""

    run_dir = (output_dir / run_id) if output_dir else None
    manifest = _read_json(run_dir / "manifest.json") if run_dir else None
    manifest = manifest or {}
    agent_prog = _read_json(run_dir / "agent_progress.json") if run_dir else None
    has_reference = bool(run_dir and (run_dir / "reference" / "predictions.parquet").is_file())

    supervision = manifest.get("supervision") or task.get("supervision") or {}
    shortlist = supervision.get("shortlist") or []
    shortlist_by_id = {str(item.get("candidate") or ""): item for item in shortlist}

    raw_trials = (agent_prog or {}).get("trials") or []
    trials = [_trial_entry(t, shortlist_by_id) for t in raw_trials]
    evaluated_trials = [t for t in trials if t["status"] == "evaluated" and t["quality"] is not None]
    best_trial = max(evaluated_trials, key=lambda t: t["quality"]) if evaluated_trials else None

    started_dt = _parse_iso(manifest.get("started_at") or task.get("createdAt"))
    ended_dt = _parse_iso(manifest.get("finished_at")) if status != "running" else None
    now_dt = datetime.now(timezone.utc)
    elapsed_seconds = max(0, int(((ended_dt or now_dt) - started_dt).total_seconds())) if started_dt else 0

    pending_inbox = _pending_inbox_request(project_root, run_id) if status == "running" and stage == "futures_agent" else None

    rounds = int((agent_config or {}).get("rounds") or 3)
    directions = int((agent_config or {}).get("directions") or 1)
    cpr = int((agent_config or {}).get("candidates_per_round") or 3)
    review_after = int((agent_config or {}).get("review_after_round") or 2)
    expected_per_round = max(1, directions * cpr)
    supervised = bool(supervision) or (task.get("config") or {}).get("agentMode") == "semi_auto"

    if stage == "futures_agent":
        steps, current_round, percent = _agent_steps(
            rounds, review_after, expected_per_round, supervised, status, phase, message,
            manifest, supervision, trials, has_reference, pending_inbox,
        )
    else:
        percent = int(progress.get("progress") or (100 if status == "completed" else 15))
        steps = _generic_steps(stage, status, percent)
        current_round = 0

    return {
        "percent": percent,
        "elapsed_seconds": elapsed_seconds,
        "current_round": current_round,
        "total_rounds": rounds if stage == "futures_agent" else 0,
        "expected_trials": rounds * expected_per_round if stage == "futures_agent" else 0,
        "attempted_trials": len(trials),
        "evaluated_trials": len(evaluated_trials),
        "rejected_trials": sum(1 for t in trials if t["status"] in ("rejected", "duplicate")),
        "best_trial": best_trial,
        "steps": steps,
        "trials": trials,
        "requests": supervision.get("requests") or [],
        "pending_inbox": pending_inbox,
    }
