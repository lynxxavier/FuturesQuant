"""Enriched futures factor library: AST dedup, metrics, roll-risk audit, correlation & combo export."""

from __future__ import annotations

import ast
import hashlib
import json
import math
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np
import pandas as pd
import yaml

_TS_OPS = frozenset({
    "TS_SUM", "TS_MEAN", "TS_STD", "TS_MAX", "TS_MIN", "TS_MEDIAN", "TS_VAR", "TS_MAD",
    "TS_RANK", "TS_SKEW", "TS_KURT", "TS_ZSCORE", "TS_ARGMAX", "TS_ARGMIN", "TS_PCTCHANGE",
    "EMA", "WMA", "DECAYLINEAR", "DELAY", "DELTA", "TS_CORR", "TS_COVARIANCE",
})
_RAW_PRICE_FIELDS = frozenset({"open", "high", "low", "close", "settlement", "near_settlement", "far_settlement"})
_RAW_LEVEL_FIELDS = _RAW_PRICE_FIELDS | frozenset({"open_interest", "volume", "turnover"})
_RATIO_SAFE_PAIRS = (
    (_RAW_PRICE_FIELDS, _RAW_PRICE_FIELDS),
    (frozenset({"volume", "turnover"}), frozenset({"open_interest", "volume", "turnover"})),
)
_FIELD_RE = re.compile(r"\$([A-Za-z][A-Za-z0-9_]*)")
_META_FILE = "factor_library_meta.json"
_COMBO_DIR = ".combo_configs"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _finite(val: Any) -> float | None:
    if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
        return round(float(val), 6)
    return None


def _parse_expr(expression: str) -> ast.AST | None:
    try:
        transformed = _FIELD_RE.sub(r"__field_\1", expression.strip())
        return ast.parse(transformed, mode="eval").body
    except SyntaxError:
        return None


def canonical_expression(expression: str) -> str:
    """Normalize whitespace and redundant parentheses via AST round-trip."""
    node = _parse_expr(expression)
    if node is None:
        return re.sub(r"\s+", " ", expression.strip())
    rendered = ast.unparse(node)
    return re.sub(r"__field_([A-Za-z][A-Za-z0-9_]*)", r"$\1", rendered)


def canonical_id(expression: str) -> str:
    return hashlib.sha256(canonical_expression(expression).encode("utf-8")).hexdigest()[:24]


def _fields_in(node: ast.AST) -> set[str]:
    found: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name) and child.id.startswith("__field_"):
            found.add(child.id[len("__field_"):])
    return found


def _is_same_day_ratio(node: ast.AST) -> bool:
    """Check if node is a scale-free ratio of same-contract same-day fields (e.g. ($close-$settlement)/$settlement)."""
    if not isinstance(node, ast.BinOp) or not isinstance(node.op, ast.Div):
        return False
    # Neither side may contain cross-day time-series operators.
    for side in (node.left, node.right):
        for child in ast.walk(side):
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Name) and child.func.id in _TS_OPS:
                return False
    left_f, right_f = _fields_in(node.left), _fields_in(node.right)
    if not left_f or not right_f:
        return False
    for num_set, den_set in _RATIO_SAFE_PAIRS:
        if left_f <= num_set and right_f <= den_set:
            return True
    return False


def _audit_roll_risk(node: ast.AST | None, fields: set[str]) -> dict[str, Any]:
    if node is None:
        return {"level": "medium", "reason": "表达式未能静态解析，无法确认换月风险"}

    high_hits: list[str] = []
    medium_hits: list[str] = []

    def walk(cur: ast.AST, in_ts: str | None) -> None:
        if isinstance(cur, ast.Call) and isinstance(cur.func, ast.Name):
            fn = cur.func.id
            next_ts = fn if fn in _TS_OPS else in_ts
            for arg in cur.args:
                walk(arg, next_ts)
            return
        if in_ts is not None and _is_same_day_ratio(cur):
            ratio_fields = _fields_in(cur)
            if ratio_fields & {"volume", "open_interest", "turnover"}:
                medium_hits.append(f"{in_ts}(量仓比)")
            return
        if in_ts is not None and isinstance(cur, ast.Name) and cur.id.startswith("__field_"):
            fname = cur.id[len("__field_"):]
            if fname in _RAW_LEVEL_FIELDS:
                high_hits.append(f"{in_ts}(${fname})")
                return
        for child in ast.iter_child_nodes(cur):
            walk(child, in_ts)

    walk(node, None)
    if high_hits:
        unique = list(dict.fromkeys(high_hits))[:3]
        return {
            "level": "high",
            "reason": f"对原始合约水平字段做跨日运算（{', '.join(unique)}），换月日可能产生跳变伪信号",
        }
    if medium_hits:
        unique = list(dict.fromkeys(medium_hits))[:3]
        return {
            "level": "medium",
            "reason": f"含跨日量仓/成交比滚动（{', '.join(unique)}），换月过渡期流动性切换可能带来轻微扰动",
        }
    return {"level": "low", "reason": "仅使用连续收益率、持仓变化率、期限结构或日内无量纲比值，换月干扰低"}


def _classify_categories(fields: set[str], ops: set[str]) -> list[str]:
    cats: list[str] = []
    if fields & {"term_structure", "near_settlement", "far_settlement"}:
        cats.append("期限结构")
    if fields & {"oi_change", "open_interest"}:
        cats.append("持仓与资金流")
    if ("return" in fields and (ops & {"TS_SUM", "TS_MEAN", "EMA", "WMA", "DECAYLINEAR", "DELAY", "DELTA"} or not ops)):
        cats.append("趋势与动量")
    if ops & {"TS_STD", "TS_VAR", "TS_MAD", "TS_SKEW", "TS_KURT"} or ({"high", "low"} <= fields):
        cats.append("波动与风险")
    if ({"close", "settlement"} <= fields) or ({"close", "open"} <= fields):
        cats.append("尾盘与日内结构")
    if fields & {"turnover", "volume"}:
        cats.append("流动性与换手")
    if not cats:
        cats.append("复合量价")
    return cats


def analyze_expression(expression: str) -> dict[str, Any]:
    node = _parse_expr(expression)
    fields = sorted(_fields_in(node)) if node is not None else sorted(set(_FIELD_RE.findall(expression)))
    ops: set[str] = set()
    if node is not None:
        for child in ast.walk(node):
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Name):
                ops.add(child.func.id)
    return {
        "canonical_expression": canonical_expression(expression),
        "canonical_id": canonical_id(expression),
        "fields": fields,
        "operators": sorted(ops),
        "categories": _classify_categories(set(fields), ops),
        "roll_risk": _audit_roll_risk(node, set(fields)),
    }


def _meta_path(output_dir: Path) -> Path:
    return output_dir / _META_FILE


def _read_meta(output_dir: Path) -> dict[str, dict[str, Any]]:
    path = _meta_path(output_dir)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_meta(output_dir: Path, meta: dict[str, dict[str, Any]]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = _meta_path(output_dir)
    tmp = path.with_name(f".{_META_FILE}.{uuid4().hex}.tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def _scan_runs(output_dir: Path) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Index run manifests and map mining run_id -> linked GM backtest runs."""
    manifests: dict[str, dict[str, Any]] = {}
    gm_by_winner: dict[str, list[dict[str, Any]]] = {}
    if not output_dir.is_dir():
        return manifests, gm_by_winner
    for mpath in output_dir.glob("*/manifest.json"):
        try:
            m = json.loads(mpath.read_text(encoding="utf-8"))
            rid = m.get("run_id") or mpath.parent.name
            manifests[rid] = m
            if m.get("stage") == "futures_gm" and m.get("status") == "completed":
                req_path = mpath.parent / (m.get("files", {}).get("gm_request") or "gm_request.json")
                winner = None
                if req_path.is_file():
                    winner = json.loads(req_path.read_text(encoding="utf-8")).get("winner_run")
                if winner:
                    summary = m.get("summary") or {}
                    gm_by_winner.setdefault(winner, []).append({
                        "run_id": rid,
                        "net_return": _finite(summary.get("gm_net_return")),
                        "execution_verified": bool(summary.get("execution_verified")),
                        "orders": summary.get("gm_orders"),
                        "fills": summary.get("gm_fills"),
                        "rejections": summary.get("gm_rejections"),
                        "finished_at": m.get("finished_at"),
                        "research_window": m.get("research_window"),
                    })
        except (OSError, ValueError):
            continue
    for rows in gm_by_winner.values():
        rows.sort(key=lambda r: r.get("finished_at") or "", reverse=True)
    return manifests, gm_by_winner


def _extract_supervision_metrics(eval_obj: dict[str, Any], manifest: dict[str, Any], expression: str) -> dict[str, Any]:
    sup = ((eval_obj.get("diagnostics") or {}).get("supervision")) or manifest.get("supervision") or {}
    shortlist = sup.get("shortlist") or []
    accepted = sup.get("accepted") or (manifest.get("formal_approval") or {}).get("candidate")
    canon = canonical_expression(expression)
    match = None
    for item in shortlist:
        if accepted and item.get("candidate") == accepted:
            match = item
            break
    if match is None:
        for item in shortlist:
            exprs = item.get("expressions") or []
            if any(canonical_expression(e) == canon for e in exprs):
                match = item
                break
    if not match:
        return {}
    return {
        "first_half_ic": _finite(match.get("first_half_ic")),
        "second_half_ic": _finite(match.get("second_half_ic")),
        "paired_ic_delta": _finite(match.get("paired_ic_delta")),
        "baseline_score_corr": _finite(match.get("baseline_score_corr")),
        "short_sample": bool(match.get("short_sample")),
        "candidate": match.get("candidate"),
    }


def _load_factor_series(output_dir: Path, run_id: str, factor_names: list[str], validation_end: str | None) -> pd.Series | None:
    """Load saved development-period factor values from features.parquet for correlation checks."""
    feat_path = output_dir / run_id / "features.parquet"
    if not feat_path.is_file():
        return None
    try:
        candidates = []
        for n in factor_names:
            candidates.append(f"factor_{n}")
            candidates.append(n)
        df = pd.read_parquet(feat_path)
        col = next((c for c in candidates if c in df.columns), None)
        if col is None:
            return None
        if "trade_date" in df.columns and "instrument" in df.columns:
            sub = df[["trade_date", "instrument", col]].dropna(subset=[col])
            if validation_end:
                sub = sub.loc[sub["trade_date"].astype(str) <= validation_end]
            if len(sub) < 20:
                return None
            return sub.set_index(["trade_date", "instrument"])[col].astype(float)
        s = df[col].dropna()
        if isinstance(s.index, pd.MultiIndex) and validation_end:
            dt = s.index.get_level_values(0).astype(str)
            s = s.loc[dt <= validation_end]
        return s.astype(float) if len(s) >= 20 else None
    except Exception:
        return None


def _compute_correlations(output_dir: Path, items: list[dict[str, Any]]) -> None:
    series_map: dict[str, pd.Series] = {}
    name_map: dict[str, str] = {}
    for item in items:
        cid = item["canonical_id"]
        name_map[cid] = item["name"]
        best = item.get("best") or {}
        rid = best.get("run_id")
        if not rid:
            continue
        val_end = (best.get("research_window") or {}).get("validation_end") or best.get("validation_end")
        s = _load_factor_series(output_dir, rid, item.get("aliases") or [item["name"]], val_end)
        if s is not None:
            series_map[cid] = s

    cids = list(series_map.keys())
    pair_cache: dict[str, list[dict[str, Any]]] = {cid: [] for cid in cids}
    for i, a in enumerate(cids):
        sa = series_map[a]
        for b in cids[i + 1:]:
            sb = series_map[b]
            common = sa.index.intersection(sb.index)
            if len(common) < 20:
                continue
            va, vb = sa.loc[common], sb.loc[common]
            if va.nunique() < 2 or vb.nunique() < 2:
                continue
            # Use Spearman (rank) correlation to match cross-sectional RankIC ranking behavior.
            corr = _finite(va.rank().corr(vb.rank()))
            if corr is None:
                continue
            pair_cache[a].append({"canonical_id": b, "name": name_map[b], "corr": corr, "abs_corr": abs(corr), "samples": int(len(common))})
            pair_cache[b].append({"canonical_id": a, "name": name_map[a], "corr": corr, "abs_corr": abs(corr), "samples": int(len(common))})

    for item in items:
        cid = item["canonical_id"]
        neighbors = sorted(pair_cache.get(cid, []), key=lambda x: x["abs_corr"], reverse=True)
        top = neighbors[0] if neighbors else None
        item["max_corr"] = top["corr"] if top else None
        item["max_abs_corr"] = top["abs_corr"] if top else None
        item["most_correlated_with"] = top["name"] if top else None
        item["most_correlated_id"] = top["canonical_id"] if top else None
        item["redundant"] = bool(top and top["abs_corr"] >= 0.7)
        item["correlations"] = neighbors[:5]


def _stage_of(item: dict[str, Any]) -> str:
    if item["status"] == "archived":
        return "archived"
    if any(g.get("execution_verified") for g in item["gm_runs"]):
        return "gm_verified"
    if item["gm_runs"]:
        return "gm_tested"
    if item["formal_approved"]:
        return "formal_frozen"
    if item["is_formal"]:
        return "formal_candidate"
    return "pilot"


def _record_sort_key(rec: dict[str, Any]) -> tuple:
    ic = rec.get("mean_daily_rank_ic")
    return (
        bool(rec.get("formal_approved")),
        bool(rec.get("is_formal")),
        rec.get("rank_ic_days") or 0,
        ic if ic is not None else -999.0,
        rec.get("finished_at") or "",
    )


def list_factors(output_dir: Path, *, include_archived: bool = True) -> dict[str, Any]:
    """Read, AST-deduplicate, enrich and audit all factors in factor_library.sqlite3."""
    db_path = output_dir / "factor_library.sqlite3"
    if not db_path.is_file():
        return {"factors": [], "summary": {"total": 0, "raw_rows": 0, "merged_duplicates": 0, "formal": 0, "pilot": 0, "archived": 0, "high_roll_risk": 0, "redundant": 0}}

    manifests, gm_by_winner = _scan_runs(output_dir)
    meta = _read_meta(output_dir)

    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)) as conn:
        raw_factors = conn.execute(
            "SELECT factor_id, name, expression, context_json FROM futures_factors ORDER BY name, factor_id"
        ).fetchall()
        raw_evals = conn.execute(
            "SELECT factor_id, run_id, evaluation_json FROM development_evaluations"
        ).fetchall()

    evals_by_fid: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for fid, rid, ev_json in raw_evals:
        try:
            evals_by_fid.setdefault(fid, []).append((rid, json.loads(ev_json)))
        except ValueError:
            continue

    grouped: dict[str, dict[str, Any]] = {}
    for fid, name, expr, ctx_json in raw_factors:
        try:
            ctx = json.loads(ctx_json)
        except ValueError:
            ctx = {}
        analysis = analyze_expression(expr)
        cid = analysis["canonical_id"]
        entry = grouped.get(cid)
        if entry is None:
            entry = {
                "factor_id": fid,
                "canonical_id": cid,
                "name": name,
                "aliases": [name],
                "expression": analysis["canonical_expression"],
                "raw_expressions": [expr],
                "raw_factor_ids": [fid],
                "context": ctx,
                "categories": analysis["categories"],
                "fields": analysis["fields"],
                "operators": analysis["operators"],
                "roll_risk": analysis["roll_risk"],
                "records": [],
                "gm_runs": [],
                "gm_validation_runs": [],
            }
            grouped[cid] = entry
        else:
            if name not in entry["aliases"]:
                entry["aliases"].append(name)
            if expr not in entry["raw_expressions"]:
                entry["raw_expressions"].append(expr)
            if fid not in entry["raw_factor_ids"]:
                entry["raw_factor_ids"].append(fid)

        for rid, ev in evals_by_fid.get(fid, []):
            manifest = manifests.get(rid) or {}
            pred = ((ev.get("preview") or {}).get("predictive")) or {}
            sup = _extract_supervision_metrics(ev, manifest, expr)
            formal_approval = manifest.get("formal_approval")
            formal_review = manifest.get("formal_review") or {}
            rw = manifest.get("research_window") or {}
            is_formal = bool(formal_approval or formal_review or rw.get("horizon") or (ctx.get("data_version") or "").startswith("gm-daily-formal"))
            formal_approved = bool(formal_approval and formal_review.get("status") == "approved")
            rec = {
                "run_id": rid,
                "factor_id": fid,
                "factor_name": name,
                "data_version": ctx.get("data_version") or manifest.get("data_version"),
                "rules_version": ctx.get("rules_version") or manifest.get("rules_version"),
                "train_end": rw.get("train_end") or ctx.get("train_end"),
                "validation_end": rw.get("validation_end") or ctx.get("validation_end"),
                "research_window": rw or None,
                "horizon": rw.get("horizon") or ctx.get("label_horizon_days"),
                "is_formal": is_formal,
                "formal_approved": formal_approved,
                "finished_at": manifest.get("finished_at"),
                "mean_daily_rank_ic": _finite(pred.get("mean_daily_rank_ic")),
                "daily_rank_icir": _finite(pred.get("daily_rank_icir")),
                "mean_daily_ic": _finite(pred.get("mean_daily_ic")),
                "mean_instrument_ic": _finite(pred.get("mean_instrument_ic")),
                "rank_ic_days": pred.get("rank_ic_days"),
                "evaluated_samples": pred.get("evaluated_samples"),
                **sup,
            }
            entry["records"].append(rec)
            for gm in gm_by_winner.get(rid, []):
                if all(existing["run_id"] != gm["run_id"] for existing in entry["gm_runs"]):
                    entry["gm_runs"].append({**gm, "winner_run": rid})
            m_sum = manifest.get("summary") or {}
            per_factor_sync = (m_sum.get("gm_validation_factors") or {}).get(name)
            run_val_sync = m_sum.get("gm_validation_sync")
            for scope_kind, sync_obj in (("single_factor", per_factor_sync), ("candidate", run_val_sync)):
                if isinstance(sync_obj, dict) and sync_obj.get("status") == "synced":
                    sync_key = (rid, scope_kind, sync_obj.get("candidate"), sync_obj.get("factor_name"))
                    if all(
                        (e.get("run_id"), e.get("scope"), e.get("candidate"), e.get("factor_name")) != sync_key
                        for e in entry["gm_validation_runs"]
                    ):
                        entry["gm_validation_runs"].append({
                            "run_id": rid,
                            "scope": scope_kind,
                            "candidate": sync_obj.get("candidate"),
                            "factor_name": sync_obj.get("factor_name") or name,
                            "strategy_id": sync_obj.get("strategy_id"),
                            "strategy_name": sync_obj.get("strategy_name") or "因子挖掘回测",
                            "start": sync_obj.get("start"),
                            "end": sync_obj.get("end"),
                            "pnl_ratio": _finite(sync_obj.get("pnl_ratio")),
                            "pnl_ratio_annual": _finite(sync_obj.get("pnl_ratio_annual")),
                            "sharpe_ratio": _finite(sync_obj.get("sharpe_ratio")),
                            "max_drawdown": _finite(sync_obj.get("max_drawdown")),
                            "order_count": sync_obj.get("order_count"),
                            "fill_count": sync_obj.get("fill_count"),
                            "rebalance_every": sync_obj.get("rebalance_every"),
                            "rebalance_days": sync_obj.get("rebalance_days"),
                            "roll_events": sync_obj.get("roll_events"),
                            "execution_verified": bool(sync_obj.get("execution_verified")),
                            "synced_at": sync_obj.get("synced_at"),
                        })

    items: list[dict[str, Any]] = []
    for cid, entry in grouped.items():
        # Deduplicate records by run_id while keeping the richest entry.
        by_run: dict[str, dict[str, Any]] = {}
        for rec in entry["records"]:
            prev = by_run.get(rec["run_id"])
            if prev is None or _record_sort_key(rec) > _record_sort_key(prev):
                by_run[rec["run_id"]] = rec
        records = sorted(by_run.values(), key=_record_sort_key, reverse=True)
        entry["records"] = records
        entry["evaluations"] = len(records)
        entry["duplicate_count"] = max(0, len(entry["raw_factor_ids"]) - 1)
        entry["best"] = records[0] if records else None
        entry["is_formal"] = any(r["is_formal"] for r in records)
        entry["formal_approved"] = any(r["formal_approved"] for r in records)
        entry["gm_runs"].sort(key=lambda g: (bool(g.get("execution_verified")), g.get("finished_at") or ""), reverse=True)
        entry["gm_validation_runs"].sort(
            key=lambda g: (g.get("scope") == "single_factor", bool(g.get("execution_verified")), g.get("synced_at") or ""),
            reverse=True,
        )
        m = meta.get(cid) or {}
        entry["status"] = m.get("status", "active")
        entry["note"] = m.get("note", "")
        entry["stage"] = _stage_of(entry)
        items.append(entry)

    _compute_correlations(output_dir, items)
    items.sort(key=lambda x: (
        x["status"] == "archived",
        not x["is_formal"],
        -((x.get("best") or {}).get("mean_daily_rank_ic") if (x.get("best") or {}).get("mean_daily_rank_ic") is not None else -999.0),
        x["name"],
    ))

    summary = {
        "total": len(items),
        "raw_rows": len(raw_factors),
        "merged_duplicates": max(0, len(raw_factors) - len(items)),
        "formal": sum(1 for x in items if x["is_formal"] and x["status"] != "archived"),
        "pilot": sum(1 for x in items if not x["is_formal"] and x["status"] != "archived"),
        "gm_tested": sum(1 for x in items if x["gm_runs"] and x["status"] != "archived"),
        "gm_val_synced": sum(1 for x in items if x.get("gm_validation_runs") and x["status"] != "archived"),
        "archived": sum(1 for x in items if x["status"] == "archived"),
        "high_roll_risk": sum(1 for x in items if x["roll_risk"]["level"] == "high" and x["status"] != "archived"),
        "redundant": sum(1 for x in items if x.get("redundant") and x["status"] != "archived"),
    }
    visible = items if include_archived else [x for x in items if x["status"] != "archived"]
    return {"factors": visible, "summary": summary}


def set_factor_status(output_dir: Path, cid: str, status: str, note: str | None = None) -> dict[str, Any]:
    if status not in ("active", "archived"):
        raise ValueError("因子状态仅支持 active 或 archived")
    data = list_factors(output_dir, include_archived=True)
    target = next((f for f in data["factors"] if f["canonical_id"] == cid), None)
    if target is None:
        raise FileNotFoundError("未找到对应的期货因子")
    meta = _read_meta(output_dir)
    entry = dict(meta.get(cid) or {})
    entry["status"] = status
    if note is not None:
        entry["note"] = note.strip()[:500]
    entry["updated_at"] = _now()
    meta[cid] = entry
    _write_meta(output_dir, meta)
    return {"canonical_id": cid, "status": status, "note": entry.get("note", "")}


def delete_factor(output_dir: Path, cid: str) -> dict[str, Any]:
    db_path = output_dir / "factor_library.sqlite3"
    if not db_path.is_file():
        raise FileNotFoundError("因子库尚不存在")
    data = list_factors(output_dir, include_archived=True)
    target = next((f for f in data["factors"] if f["canonical_id"] == cid), None)
    if target is None:
        raise FileNotFoundError("未找到对应的期货因子")
    raw_ids = target["raw_factor_ids"]
    with closing(sqlite3.connect(db_path, timeout=30)) as conn, conn:
        placeholders = ",".join("?" for _ in raw_ids)
        conn.execute(f"DELETE FROM development_evaluations WHERE factor_id IN ({placeholders})", raw_ids)
        conn.execute(f"DELETE FROM futures_factors WHERE factor_id IN ({placeholders})", raw_ids)
    meta = _read_meta(output_dir)
    if cid in meta:
        meta.pop(cid, None)
        _write_meta(output_dir, meta)
    return {"canonical_id": cid, "deleted_rows": len(raw_ids)}


def _safe_factor_key(name: str, used: set[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9_]+", "_", name.strip()).strip("_") or "factor"
    if not base[0].isalpha():
        base = "f_" + base
    candidate = base[:48]
    idx = 2
    while candidate in used:
        candidate = f"{base[:42]}_{idx}"
        idx += 1
    used.add(candidate)
    return candidate


def create_combo_config(base_config_path: Path, output_dir: Path, canonical_ids: list[str], *, label: str = "") -> dict[str, Any]:
    """Build a derived YAML profile using selected library factors as factors.expressions."""
    if not canonical_ids:
        raise ValueError("请至少选择一个因子")
    data = list_factors(output_dir, include_archived=True)
    by_id = {f["canonical_id"]: f for f in data["factors"]}
    selected = []
    for cid in dict.fromkeys(canonical_ids):
        if cid not in by_id:
            raise ValueError(f"因子 {cid} 不存在于当前因子库中")
        selected.append(by_id[cid])

    raw = yaml.safe_load(base_config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("基础配置文件格式无效")
    base_dir = base_config_path.resolve().parent

    # Pin data and output paths as absolute so the derived config works from .combo_configs/.
    data_cfg = dict(raw.get("data") or {})
    for key in ("contracts", "bars", "sessions", "rules", "openings", "fundamentals", "cash_settlements"):
        val = data_cfg.get(key)
        if isinstance(val, str) and val.strip():
            data_cfg[key] = str((base_dir / Path(val).expanduser()).resolve())
    raw["data"] = data_cfg
    raw["output_dir"] = str(output_dir.resolve())

    used: set[str] = set()
    expressions = {_safe_factor_key(item["name"], used): item["expression"] for item in selected}
    factors_cfg = dict(raw.get("factors") or {})
    factors_cfg["expressions"] = expressions
    raw["factors"] = factors_cfg

    combo_dir = output_dir / _COMBO_DIR
    combo_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(json.dumps([base_config_path.name, expressions], sort_keys=True).encode()).hexdigest()[:12]
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", label.strip()).strip("-")[:24]
    filename = f"combo-{slug + '-' if slug else ''}{digest}.yaml"
    dest = combo_dir / filename
    dest.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")

    snippet = yaml.safe_dump({"factors": {"expressions": expressions}}, allow_unicode=True, sort_keys=False)
    return {
        "configPath": str(dest.resolve()),
        "expressions": expressions,
        "factorCount": len(expressions),
        "yamlSnippet": snippet,
    }
