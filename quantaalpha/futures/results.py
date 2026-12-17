"""Read only the artifacts explicitly named in a futures run's manifest."""

import json
import re
from pathlib import Path


_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_ALLOWED_FILES = {".parquet", ".csv", ".json"}


def run_directory(root: Path, run_id: str) -> Path:
    if not _RUN_ID.fullmatch(run_id):
        raise FileNotFoundError("Unknown futures run")
    root = root.resolve()
    directory = (root / run_id).resolve()
    if directory.parent != root:
        raise FileNotFoundError("Unknown futures run")
    return directory


def read_manifest(root, run_id):
    directory = run_directory(root, run_id)
    source = directory / "manifest.json"
    if source.resolve().parent != directory:
        raise FileNotFoundError("Unknown futures run")
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        raise ValueError("The futures run manifest cannot be read") from err
    if not isinstance(data, dict) or data.get("run_id") != run_id or data.get("asset_class") != "futures":
        raise FileNotFoundError("Unknown futures run")
    return data


def artifact_path(root, run_id, manifest, kind):
    directory = run_directory(root, run_id)
    name = manifest.get("files", {}).get(kind)
    if not isinstance(name, str) or Path(name).name != name or Path(name).suffix not in _ALLOWED_FILES:
        raise FileNotFoundError("Unknown futures artifact")
    path = (directory / name).resolve()
    if path.parent != directory or not path.is_file():
        raise FileNotFoundError("Unknown futures artifact")
    return path


def list_runs(root, *, config=None):
    if not root.is_dir():
        return []
    runs = []
    if config:
        from .cache import provenance
        from .gm_backtest import selection_profile
        from .windows import window_dates
        current, profile = provenance(config.seed), selection_profile(config)
    for source in root.iterdir():
        if source.is_dir():
            try:
                manifest = read_manifest(root, source.name)
            except (FileNotFoundError, ValueError):
                continue
            entry = {key: manifest.get(key) for key in (
                "run_id", "task_kind", "stage", "status", "started_at", "finished_at",
                "data_version", "rules_version", "summary", "research_window",
            )}
            if config:
                entry["can_resume"] = (entry["stage"] == "futures_agent" and entry["status"] == "paused"
                                       and (not entry["research_window"] or entry["research_window"] == window_dates(config))
                                       and bool(manifest.get("supervision")) and manifest.get("provenance") == current)
                entry["can_replay"] = (entry["stage"] == "futures_agent" and entry["status"] == "completed"
                                       and (not config.formal or bool(manifest.get("formal_approval")))
                                       and manifest.get("selection_profile") == profile
                                       and manifest.get("provenance") == current)
            runs.append(entry)
    return sorted(runs, key=lambda item: item["started_at"] or "", reverse=True)[:100]


def run_preview(root, run_id):
    import pandas as pd
    import pyarrow.dataset as dataset
    import pyarrow.parquet as parquet

    manifest = read_manifest(root, run_id)
    files = manifest.get("files", {})
    result = {"manifest": manifest, "equity": [], "tables": {}, "reports": {}}
    for kind in ("config", "gm_report", "gm_validation_report", "simulation_report", "validation_report", "test_report", "agent_report"):
        if kind in files:
            result["reports"][kind] = json.loads(artifact_path(root, run_id, manifest, kind).read_text(encoding="utf-8"))
    if "gm_equity" in files:
        initial = result["reports"]["config"]["portfolio"]["initial_equity"]
        equity = json.loads(artifact_path(root, run_id, manifest, "gm_equity").read_text(encoding="utf-8"))
        result["equity"] = [{**row, "net_nav": row["equity"] / initial} for row in equity]
        for kind in ("gm_fills", "gm_orders"):
            rows = json.loads(artifact_path(root, run_id, manifest, kind).read_text(encoding="utf-8"))
            if kind == "gm_fills":
                rows = [{**row, "side": "buy" if row["side"] == 1 else "sell",
                         "position_effect": "open" if row["position_effect"] == 1 else "close"} for row in rows]
            result["tables"][kind] = {"total": len(rows), "rows": rows[:60]}
    elif "gm_validation_equity" in files:
        initial = result["reports"]["config"]["portfolio"]["initial_equity"]
        equity = json.loads(artifact_path(root, run_id, manifest, "gm_validation_equity").read_text(encoding="utf-8"))
        result["equity"] = [{**row, "net_nav": row["equity"] / initial} for row in equity]
    if "simulation_equity" in files:
        equity = pd.read_parquet(artifact_path(root, run_id, manifest, "simulation_equity"))
        limited = []
        for _, phase in equity.groupby("phase", sort=False):
            stride = max((len(phase) + 598) // 599, 1)
            limited.append(phase.iloc[sorted(set(range(0, len(phase), stride)) | {len(phase) - 1})])
        if limited:
            result["equity"] = json.loads(pd.concat(limited).to_json(orient="records", date_format="iso"))
    phase_tables = ("simulation_orders", "simulation_fills", "simulation_positions", "simulation_contract_pnl", "simulation_risk_events")
    for kind in (*phase_tables, "universe", "coverage"):
        if kind not in files:
            continue
        source = artifact_path(root, run_id, manifest, kind)
        if source.suffix == ".csv":
            preview = pd.read_csv(source, nrows=60)
            rows = None
        else:
            columnar = parquet.ParquetFile(source)
            rows = columnar.metadata.num_rows
            if rows and kind in phase_tables:
                scan = dataset.dataset(source, format="parquet")
                preview = pd.concat([scan.head(60, filter=dataset.field("phase") == phase).to_pandas()
                                     for phase in ("validation", "test")])
            else:
                page = next(columnar.iter_batches(batch_size=60), None)
                preview = page.to_pandas() if page is not None else pd.DataFrame()
        result["tables"][kind] = {"total": rows, "rows": json.loads(preview.to_json(orient="records", date_format="iso"))}
    return result
