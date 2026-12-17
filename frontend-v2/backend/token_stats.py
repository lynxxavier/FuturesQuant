"""Aggregate Main Agent (supervisor) and Worker token usage across futures runs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _run_token_row(run_id: str, manifest: dict[str, Any], superseded: bool) -> dict[str, Any]:
    sup = manifest.get("supervision") or {}
    usage = sup.get("usage") or {}
    sup_u = usage.get("supervisor") or {}
    wrk_u = usage.get("worker") or {}
    requests = sup.get("requests") or []
    sup_steps = [
        {
            "step": str(r.get("step") or ""),
            "tokens": int(r.get("tokens") or 0),
            "estimated": bool(r.get("estimated")),
            "status": str(r.get("status") or ""),
        }
        for r in requests
        if r.get("role") == "supervisor"
    ]
    step_map: dict[str, int] = {}
    for item in sup_steps:
        step_map[item["step"]] = step_map.get(item["step"], 0) + item["tokens"]

    return {
        "run_id": run_id,
        "status": manifest.get("status") or "unknown",
        "model": str(sup.get("model") or "unknown"),
        "worker": str(sup.get("worker") or ""),
        "direction": str(sup.get("direction") or ""),
        "started_at": manifest.get("started_at"),
        "finished_at": manifest.get("finished_at"),
        "resume_from": manifest.get("resume_from"),
        "superseded": superseded,
        "reused": int(sup.get("reused") or 0),
        "supervisor_calls": int(sup_u.get("calls") or len(sup_steps)),
        "supervisor_tokens": int(sup_u.get("tokens") or sum(s["tokens"] for s in sup_steps)),
        "supervisor_estimated": int(sup_u.get("estimated") or sum(1 for s in sup_steps if s["estimated"])),
        "supervisor_max_calls": int(sup_u.get("max_calls") or 3),
        "supervisor_max_tokens": int(sup_u.get("max_tokens") or 30000),
        "worker_calls": int(wrk_u.get("calls") or 0),
        "worker_tokens": int(wrk_u.get("tokens") or 0),
        "worker_max_tokens": int(wrk_u.get("max_tokens") or 200000),
        "steps": sup_steps,
        "step_tokens": step_map,
    }


def collect_token_stats(output_dir: Path, active_tasks: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Collect deduplicated Main Agent token metrics across archived and live runs."""
    manifests: dict[str, dict[str, Any]] = {}
    if output_dir.is_dir():
        for mpath in output_dir.glob("*/manifest.json"):
            m = _read_json(mpath)
            if not m or not m.get("supervision"):
                continue
            rid = str(m.get("run_id") or mpath.parent.name)
            manifests[rid] = m

    # Merge any live running in-memory tasks that may have fresher supervision stats.
    live_running_tokens = 0
    for tid, task in (active_tasks or {}).items():
        if task.get("status") != "running" or not task.get("supervision"):
            continue
        sup = task["supervision"]
        live_running_tokens += int(((sup.get("usage") or {}).get("supervisor") or {}).get("tokens") or 0)
        if tid not in manifests:
            manifests[tid] = {
                "run_id": tid,
                "status": task.get("status"),
                "started_at": task.get("createdAt"),
                "resume_from": (task.get("config") or {}).get("resumeFrom"),
                "supervision": sup,
            }
        else:
            manifests[tid] = {**manifests[tid], "status": task.get("status"), "supervision": sup}

    # Runs referenced as `resume_from` by a later run have their records copied forward.
    superseded_ids = {str(m.get("resume_from")) for m in manifests.values() if m.get("resume_from")}

    rows = [
        _run_token_row(rid, m, rid in superseded_ids)
        for rid, m in manifests.items()
    ]
    rows.sort(key=lambda r: r.get("started_at") or "", reverse=True)

    # Deduplicated rows (exclude paused ancestors whose calls are already carried in resumed children).
    net_rows = [r for r in rows if not r["superseded"]]
    completed_net = [r for r in net_rows if r["status"] == "completed"]

    sup_tokens = sum(r["supervisor_tokens"] for r in net_rows)
    sup_calls = sum(r["supervisor_calls"] for r in net_rows)
    sup_est = sum(r["supervisor_estimated"] for r in net_rows)
    wrk_tokens = sum(r["worker_tokens"] for r in net_rows)
    wrk_calls = sum(r["worker_calls"] for r in net_rows)
    reused_calls = sum(r["reused"] for r in net_rows)

    avg_per_completed = (
        round(sum(r["supervisor_tokens"] for r in completed_net) / len(completed_net))
        if completed_net else (round(sup_tokens / len(net_rows)) if net_rows else 0)
    )
    avg_per_call = round(sup_tokens / sup_calls) if sup_calls else 0

    step_order = ("立项", "中期审查", "最终审查")
    step_buckets: dict[str, list[int]] = {s: [] for s in step_order}
    for r in net_rows:
        for item in r["steps"]:
            if item["status"] in ("ok", "pending") and item["tokens"] > 0:
                step_buckets.setdefault(item["step"], []).append(item["tokens"])

    by_step = []
    for step_name, vals in step_buckets.items():
        if not vals and step_name not in step_order:
            continue
        by_step.append({
            "step": step_name,
            "calls": len(vals),
            "total_tokens": sum(vals),
            "avg_tokens": round(sum(vals) / len(vals)) if vals else 0,
            "max_tokens": max(vals) if vals else 0,
            "min_tokens": min(vals) if vals else 0,
        })

    model_buckets: dict[str, dict[str, Any]] = {}
    for r in net_rows:
        m = model_buckets.setdefault(r["model"], {"model": r["model"], "runs": 0, "calls": 0, "total_tokens": 0})
        m["runs"] += 1
        m["calls"] += r["supervisor_calls"]
        m["total_tokens"] += r["supervisor_tokens"]
    by_model = sorted(model_buckets.values(), key=lambda x: x["total_tokens"], reverse=True)

    return {
        "summary": {
            "total_runs": len(net_rows),
            "completed_runs": len(completed_net),
            "raw_runs": len(rows),
            "superseded_runs": len(rows) - len(net_rows),
            "supervisor_total_tokens": sup_tokens,
            "supervisor_total_calls": sup_calls,
            "supervisor_estimated_calls": sup_est,
            "supervisor_avg_tokens_per_run": avg_per_completed,
            "supervisor_avg_tokens_per_call": avg_per_call,
            "worker_total_tokens": wrk_tokens,
            "worker_total_calls": wrk_calls,
            "reused_calls": reused_calls,
            "live_running_tokens": live_running_tokens,
        },
        "by_step": by_step,
        "by_model": by_model,
        "runs": rows,
    }
