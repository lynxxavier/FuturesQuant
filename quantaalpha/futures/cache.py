"""Content-addressed research artifacts shared by independent futures runs."""

import hashlib
import io
import json
import re
import shutil
import zipfile
from importlib import metadata
from pathlib import Path
from uuid import uuid4

import pandas as pd

from quantaalpha.futures.factors import FactorPanel


def fingerprint(payload):
    data = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str, allow_nan=False).encode()
    return hashlib.sha256(data).hexdigest()


def provenance(seed):
    pkg = Path(__file__).resolve().parent
    sources = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in pkg.glob("*.py")}
    panel_ops = pkg.parent / "factors" / "panel_ops.py"
    sources["panel_ops.py"] = hashlib.sha256(panel_ops.read_bytes()).hexdigest()
    sources["function_lib.py"] = hashlib.sha256((panel_ops.parent / "coder" / "function_lib.py").read_bytes()).hexdigest()
    for name in ("llm/workbuddy.py", "llm/supervisor.py", "pipeline/loop.py", "pipeline/factor_mining.py", "pipeline/planning.py",
                 "pipeline/evolution/controller.py", "pipeline/evolution/mutation.py",
                 "pipeline/evolution/crossover.py", "pipeline/prompts/futures_planning.yaml"):
        sources[name] = hashlib.sha256((pkg.parent / name).read_bytes()).hexdigest()
    versions = {}
    for name in ("numpy", "pandas", "pyarrow", "lightgbm", "PyYAML", "pyqlib", "gm"):
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            continue
    return {"source_sha256": fingerprint(sources), "dependencies": versions, "seed": seed}


def _write(path, method):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.stem}-{uuid4().hex}.tmp")
    try:
        with zipfile.ZipFile(temporary, "x", compression=zipfile.ZIP_STORED) as archive:
            method(archive)
        temporary.replace(path)
    except PermissionError:
        # A concurrent reader may be holding a Windows handle to the existing valid archive.
        if not path.is_file():
            raise
    finally:
        temporary.unlink(missing_ok=True)


def market_hashes(inputs, keys=None):
    return {key: entry["sha256"] for key, entry in inputs.items() if keys is None or key in keys}


def _metadata(archive):
    return json.loads(archive.read("metadata.json"))


def _parquet_bytes(frame):
    result = io.BytesIO()
    frame.to_parquet(result, index=False, engine="pyarrow")
    return result.getvalue()


def factor_panel_cache(root, key, calculate):
    path = root / "factors" / f"{key}.zip"
    try:
        with zipfile.ZipFile(path) as archive:
            info = _metadata(archive)
            if info["key"] == key:
                samples, fields, values = [
                    pd.read_parquet(io.BytesIO(archive.read(f"{name}.parquet")))
                    for name in ("samples", "fields", "values")
                ]
                index = pd.MultiIndex.from_arrays(
                    [samples["trade_date"], samples["instrument"]], names=["datetime", "instrument"],
                )
                if len(samples) == len(fields) == len(values) and index.is_unique:
                    samples.index = fields.index = values.index = index
                    return FactorPanel(samples, fields, values, pd.DataFrame(info["coverage"]), info["units"]), True
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile):
        pass

    panel = calculate()

    def write(archive):
        archive.writestr("metadata.json", json.dumps({
            "key": key, "coverage": panel.coverage.to_dict(orient="records"), "units": panel.field_units,
        }))
        for name in ("samples", "fields", "values"):
            archive.writestr(f"{name}.parquet", _parquet_bytes(getattr(panel, name)))

    _write(path, write)
    return panel, False


def restore_evaluation(root, run_dir, key):
    path = root / "evaluations" / f"{key}.zip"
    try:
        with zipfile.ZipFile(path) as archive:
            info = _metadata(archive)
            files = info["files"]
            if info["key"] != key or not files or not all(
                re.fullmatch(r"[A-Za-z0-9_-]+\.(?:json|parquet)", name) for name in files.values()
            ):
                return None
            if not set(files.values()).issubset(archive.namelist()) or "summary" not in info:
                return None
            for name in files.values():
                with archive.open(name) as source, (run_dir / name).open("wb") as target:
                    shutil.copyfileobj(source, target)
            return info
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile):
        return None


def cache_evaluation(root, run_dir, key, files, summary):
    def write(archive):
        archive.writestr("metadata.json", json.dumps({"key": key, "files": files, "summary": summary}))
        for name in files.values():
            archive.write(run_dir / name, name)

    _write(root / "evaluations" / f"{key}.zip", write)
