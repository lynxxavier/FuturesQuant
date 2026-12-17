"""Unified point-in-time fundamental store, data cleaning pipeline, and external data connector.

Supports merging heterogeneous commodity futures fundamental sources into one snapshot-level
``fundamentals.parquet`` without overwriting existing sources:
  - GoldMiner (GM3) exchange warehouse receipts & member rankings
  - AkShare commodity spot prices, basis rates, and 99qh multi-year weekly inventory
  - User-supplied external files (CSV / Parquet / Excel in long or wide format) from Wind,
    Mysteel (钢联), Choice, SCI99 (卓创), or proprietary research tables
  - Programmatic provider plugins registered via ``register_fundamental_provider(name, fn)``

All records are strictly normalized, outlier-guarded, deduplicated, coverage-checked, and
stamped with Asia/Shanghai ``available_at`` timestamps to prevent any lookahead bias.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd
import yaml

from .config import read_config
from .factors import FIELD_UNITS

STANDARD_COLUMNS = [
    "trade_date",
    "exchange",
    "product",
    "field",
    "value",
    "unit",
    "available_at",
    "source",
]

# Fields that represent strictly positive levels (glitch & non-positive guard applies)
_POSITIVE_LEVEL_FIELDS = {"spot_price", "receipt", "inventory", "social_inventory", "port_inventory"}
_VALID_FIELD_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")

_PROVIDERS: dict[str, dict[str, Any]] = {}


def register_fundamental_provider(
    name: str,
    handler: Callable[..., dict[str, Any]],
    *,
    label: str = "",
    description: str = "",
) -> None:
    """Register a custom fundamental data provider (e.g. Wind, Mysteel, Choice, Tushare)."""
    key = str(name).strip().lower()
    if not key or not callable(handler):
        raise ValueError("Provider name must be nonempty and handler must be callable")
    _PROVIDERS[key] = {
        "name": key,
        "label": label or key,
        "description": description or "",
        "handler": handler,
    }


def list_fundamental_providers() -> list[dict[str, str]]:
    """List all built-in and user-registered fundamental data providers."""
    _ensure_builtin_providers()
    return [
        {"name": p["name"], "label": p["label"], "description": p["description"]}
        for p in _PROVIDERS.values()
    ]


def sync_fundamental_provider(snapshot_dir: str | Path, provider_name: str, **kwargs: Any) -> dict[str, Any]:
    """Invoke a registered fundamental provider by name and merge into ``snapshot_dir``."""
    _ensure_builtin_providers()
    key = str(provider_name).strip().lower()
    if key not in _PROVIDERS:
        raise ValueError(f"未注册的基本面数据源: {provider_name}（可用: {', '.join(sorted(_PROVIDERS))}）")
    return _PROVIDERS[key]["handler"](Path(snapshot_dir).resolve(), **kwargs)


def _snapshot_catalog(snapshot_dir: Path) -> tuple[pd.DataFrame, list[str]]:
    """Read (exchange, product) catalog and sorted trading dates from snapshot parquet tables."""
    contracts_path = snapshot_dir / "contracts.parquet"
    bars_path = snapshot_dir / "bars.parquet"
    if not contracts_path.is_file() or not bars_path.is_file():
        raise FileNotFoundError(f"快照目录缺少 contracts.parquet 或 bars.parquet: {snapshot_dir}")
    contracts = pd.read_parquet(contracts_path, columns=["exchange", "product"])
    contracts["exchange"] = contracts["exchange"].astype(str).str.strip().str.upper()
    contracts["product"] = contracts["product"].astype(str).str.strip().str.upper()
    catalog = contracts.drop_duplicates(["exchange", "product"]).reset_index(drop=True)

    bars_dates = pd.read_parquet(bars_path, columns=["trade_date"])["trade_date"]
    days = sorted({str(d)[:10] for d in bars_dates.dropna().unique()})
    return catalog, days


def _sanitize_numeric(series: pd.Series) -> pd.Series:
    if pd.api.types.is_numeric_dtype(series):
        out = pd.to_numeric(series, errors="coerce")
    else:
        cleaned = (
            series.astype(str)
            .str.replace(",", "", regex=False)
            .str.replace("%", "", regex=False)
            .str.strip()
            .replace({"": np.nan, "nan": np.nan, "None": np.nan, "-": np.nan, "--": np.nan, "null": np.nan})
        )
        out = pd.to_numeric(cleaned, errors="coerce")
    return out.replace([np.inf, -np.inf], np.nan)


def _remove_level_outliers(frame: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Remove impossible single-point vendor decimal glitches (>8x or <1/8x rolling median)."""
    if frame.empty:
        return frame, 0
    keep = np.ones(len(frame), dtype=bool)
    removed = 0
    for (ex, prod, fld), idx in frame.groupby(["exchange", "product", "field"], sort=False).groups.items():
        if fld not in _POSITIVE_LEVEL_FIELDS and not fld.endswith("_price") and not fld.endswith("_inventory"):
            continue
        sub = frame.loc[idx].sort_values("trade_date")
        vals = sub["value"].to_numpy(dtype=float)
        # Drop non-positive level values
        bad = ~np.isfinite(vals) | (vals <= 0.0)
        if len(vals) >= 7:
            s = pd.Series(np.where(bad, np.nan, vals))
            med = s.rolling(15, min_periods=5, center=False).median().shift(1)
            # Only flag extreme order-of-magnitude typos relative to prior rolling median
            ratio = s / med.where(med.gt(0))
            glitch = ratio.gt(8.0) | ratio.lt(0.125)
            bad = bad | glitch.fillna(False).to_numpy()
        if bad.any():
            bad_indices = sub.index[bad]
            pos = frame.index.get_indexer(bad_indices)
            keep[pos] = False
            removed += int(bad.sum())
    return frame.loc[keep].copy(), removed


def _forward_fill_sparse_dates(
    frame: pd.DataFrame,
    trading_days: list[str],
    *,
    max_staleness_days: int = 15,
) -> pd.DataFrame:
    """Strictly causal forward-fill of weekly/low-frequency observations onto snapshot trading days.

    Never fills before the first observation date and caps staleness at ``max_staleness_days``
    trading days so delisted or discontinued series do not carry stale values indefinitely.
    """
    if frame.empty or not trading_days:
        return frame
    day_index = pd.Index(trading_days, name="trade_date")
    parts: list[pd.DataFrame] = []
    for (ex, prod, fld), grp in frame.groupby(["exchange", "product", "field"], sort=False):
        g = grp.sort_values(["trade_date", "available_at"]).drop_duplicates("trade_date", keep="last")
        # Map each observation's trade_date to the first trading day >= trade_date (never backward!)
        obs_dates = g["trade_date"].to_numpy()
        pos = np.searchsorted(trading_days, obs_dates, side="left")
        valid_mask = pos < len(trading_days)
        if not valid_mask.any():
            continue
        g = g.iloc[valid_mask].copy()
        g["aligned_date"] = [trading_days[i] for i in pos[valid_mask]]
        g = g.drop_duplicates("aligned_date", keep="last").set_index("aligned_date")

        re = g[["value", "unit", "available_at", "source"]].reindex(day_index)
        # Forward-fill strictly within max_staleness_days
        re["value"] = re["value"].ffill(limit=max_staleness_days)
        re["unit"] = re["unit"].ffill(limit=max_staleness_days)
        re["available_at"] = re["available_at"].ffill(limit=max_staleness_days)
        re["source"] = re["source"].ffill(limit=max_staleness_days)
        re = re.dropna(subset=["value"]).reset_index()
        if re.empty:
            continue
        re["exchange"] = ex
        re["product"] = prod
        re["field"] = fld
        parts.append(re[STANDARD_COLUMNS])
    if not parts:
        return pd.DataFrame(columns=STANDARD_COLUMNS)
    return pd.concat(parts, ignore_index=True)


def clean_and_normalize_fundamentals(
    raw: pd.DataFrame,
    catalog: pd.DataFrame,
    trading_days: list[str],
    *,
    default_source: str = "external",
    min_date_coverage: float = 0.25,
    ffill_max_days: int = 0,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Validate, map, clean, deduplicate, and coverage-filter a fundamental long-table DataFrame."""
    stats: dict[str, Any] = {
        "rows_in": int(len(raw)),
        "rows_out": 0,
        "unmapped_products": [],
        "outliers_removed": 0,
        "duplicates_removed": 0,
        "dropped_sparse_fields": [],
        "conflicting_builtin_fields": [],
        "fields": [],
    }
    if raw is None or raw.empty:
        return pd.DataFrame(columns=STANDARD_COLUMNS), stats

    df = raw.copy()
    required = {"trade_date", "product", "field", "value"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"基本面数据缺少必需列: {', '.join(sorted(missing))}")

    # Normalize dates strictly to YYYY-MM-DD
    parsed_dt = pd.to_datetime(df["trade_date"], errors="coerce")
    df = df.loc[parsed_dt.notna()].copy()
    df["trade_date"] = parsed_dt.loc[parsed_dt.notna()].dt.strftime("%Y-%m-%d")

    df["product"] = df["product"].astype(str).str.strip().str.upper()
    # Allow "SHFE.RB" notation in product column
    split_ex = df["product"].str.contains(r"\.", regex=True)
    if "exchange" not in df.columns:
        df["exchange"] = ""
    df["exchange"] = df["exchange"].fillna("").astype(str).str.strip().str.upper()
    if split_ex.any():
        parts = df.loc[split_ex, "product"].str.split(".", n=1, expand=True)
        empty_ex = df.loc[split_ex, "exchange"].eq("")
        df.loc[split_ex & empty_ex, "exchange"] = parts.loc[empty_ex, 0]
        df.loc[split_ex, "product"] = parts[1]

    # Map product -> exchange via snapshot catalog when exchange is omitted
    prod_to_ex = catalog.drop_duplicates("product", keep="first").set_index("product")["exchange"].to_dict()
    valid_pairs = set(zip(catalog["exchange"], catalog["product"]))
    need_ex = df["exchange"].eq("")
    df.loc[need_ex, "exchange"] = df.loc[need_ex, "product"].map(prod_to_ex).fillna("")

    pair_ok = [((e, p) in valid_pairs) for e, p in zip(df["exchange"], df["product"])]
    unmapped = sorted(set(df.loc[~pd.Series(pair_ok, index=df.index), "product"].tolist()))
    stats["unmapped_products"] = unmapped[:30]
    df = df.loc[pair_ok].copy()
    if df.empty:
        return pd.DataFrame(columns=STANDARD_COLUMNS), stats

    # Normalize field names & prevent conflict with built-in OHLC/curve fields
    df["field"] = df["field"].astype(str).str.strip().str.lower().str.replace(r"[^a-z0-9_]+", "_", regex=True).str.strip("_")
    valid_name = df["field"].map(lambda s: bool(_VALID_FIELD_RE.fullmatch(s)))
    df = df.loc[valid_name].copy()
    conflicts = sorted(set(df["field"]).intersection(set(FIELD_UNITS) | {"spot_basis"}))
    if conflicts:
        stats["conflicting_builtin_fields"] = conflicts
        df = df.loc[~df["field"].isin(conflicts)].copy()
    if df.empty:
        return pd.DataFrame(columns=STANDARD_COLUMNS), stats

    df["value"] = _sanitize_numeric(df["value"])
    df = df.dropna(subset=["value"]).copy()
    if df.empty:
        return pd.DataFrame(columns=STANDARD_COLUMNS), stats

    if "unit" not in df.columns:
        df["unit"] = ""
    df["unit"] = df["unit"].fillna("").astype(str).str.strip()
    if "source" not in df.columns:
        df["source"] = default_source
    df["source"] = df["source"].fillna(default_source).astype(str).str.strip().replace("", default_source)

    # Strict point-in-time available_at: default to 18:00+08:00 on trade_date, reject lookahead timestamps
    if "available_at" not in df.columns:
        df["available_at"] = df["trade_date"] + "T18:00:00+08:00"
    else:
        avail = df["available_at"].fillna("").astype(str).str.strip()
        empty_av = avail.eq("")
        avail.loc[empty_av] = df.loc[empty_av, "trade_date"] + "T18:00:00+08:00"
        # Normalize bare YYYY-MM-DD available_at
        bare_date = avail.str.fullmatch(r"\d{4}-\d{2}-\d{2}")
        avail.loc[bare_date] = avail.loc[bare_date] + "T18:00:00+08:00"
        df["available_at"] = avail
    # Enforce available_at calendar date >= trade_date (never stamp before observation date!)
    av_date = df["available_at"].str.slice(0, 10)
    early_mask = av_date.lt(df["trade_date"])
    if early_mask.any():
        df.loc[early_mask, "available_at"] = df.loc[early_mask, "trade_date"] + "T18:00:00+08:00"

    # Clamp to snapshot date window
    if trading_days:
        first_day, last_day = trading_days[0], trading_days[-1]
        df = df.loc[df["trade_date"].between(first_day, last_day)].copy()
    if df.empty:
        return pd.DataFrame(columns=STANDARD_COLUMNS), stats

    # Remove extreme level typos/glitches
    df, outliers = _remove_level_outliers(df)
    stats["outliers_removed"] = outliers

    # Deduplicate (trade_date, exchange, product, field) keeping latest available_at
    before_dedup = len(df)
    df = (
        df.sort_values(["trade_date", "exchange", "product", "field", "available_at"])
        .drop_duplicates(["trade_date", "exchange", "product", "field"], keep="last")
        .reset_index(drop=True)
    )
    stats["duplicates_removed"] = before_dedup - len(df)

    # Optional strictly causal forward-fill for weekly/low-frequency series
    if ffill_max_days > 0 and trading_days:
        df = _forward_fill_sparse_dates(df, trading_days, max_staleness_days=ffill_max_days)

    # Coverage filter across snapshot trading days
    total_days = max(1, len(trading_days))
    if min_date_coverage > 0 and not df.empty:
        kept_fields: list[str] = []
        for fld, grp in df.groupby("field", sort=True):
            cov = grp["trade_date"].nunique() / total_days
            if cov >= min_date_coverage:
                kept_fields.append(fld)
            else:
                stats["dropped_sparse_fields"].append(f"{fld}({cov * 100:.1f}%)")
        df = df.loc[df["field"].isin(kept_fields)].copy()

    df = df[STANDARD_COLUMNS].sort_values(["trade_date", "exchange", "product", "field"]).reset_index(drop=True)
    stats["rows_out"] = int(len(df))
    stats["fields"] = sorted(df["field"].unique().tolist()) if not df.empty else []
    stats["products"] = int(df.groupby(["exchange", "product"]).ngroups) if not df.empty else 0
    stats["first_date"] = str(df["trade_date"].min()) if not df.empty else None
    stats["last_date"] = str(df["trade_date"].max()) if not df.empty else None
    return df, stats


def _wire_snapshot_config_fundamentals(snapshot_dir: Path, parquet_path: Path) -> None:
    """Point snapshot's futures.yaml to ``fundamentals.parquet`` if present."""
    cfg_path = snapshot_dir / "futures.yaml"
    if not cfg_path.is_file():
        return
    try:
        raw = read_config(cfg_path)
    except Exception:
        return
    try:
        rel = parquet_path.resolve().relative_to(cfg_path.parent.resolve()).as_posix()
    except ValueError:
        rel = str(parquet_path.resolve())
    if (raw.get("data") or {}).get("fundamentals") != rel:
        raw.setdefault("data", {})["fundamentals"] = rel
        cfg_path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")


def merge_into_snapshot_fundamentals(
    snapshot_dir: str | Path,
    new_frame: pd.DataFrame,
    *,
    replace_fields: set[str] | None = None,
    replace_source_prefix: str | None = None,
    stats: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Upsert cleaned fundamental rows into ``<snapshot_dir>/fundamentals.parquet`` preserving other sources."""
    snapshot_dir = Path(snapshot_dir).resolve()
    out_path = snapshot_dir / "fundamentals.parquet"

    frames: list[pd.DataFrame] = []
    if out_path.is_file():
        existing = pd.read_parquet(out_path)
        for col in STANDARD_COLUMNS:
            if col not in existing.columns:
                existing[col] = ""
        existing = existing[STANDARD_COLUMNS].copy()
        if replace_fields:
            existing = existing.loc[~existing["field"].isin(replace_fields)].copy()
        if replace_source_prefix:
            existing = existing.loc[~existing["source"].astype(str).str.startswith(replace_source_prefix)].copy()
        if not existing.empty:
            frames.append(existing)

    if new_frame is not None and not new_frame.empty:
        frames.append(new_frame[STANDARD_COLUMNS].copy())

    if not frames:
        return {
            "path": str(out_path) if out_path.is_file() else None,
            "rows": 0,
            "added_rows": 0,
            "fields": [],
            "sources": [],
            **(stats or {}),
        }

    merged = pd.concat(frames, ignore_index=True)
    merged = (
        merged.sort_values(["trade_date", "exchange", "product", "field", "available_at"])
        .drop_duplicates(["trade_date", "exchange", "product", "field"], keep="last")
        .reset_index(drop=True)
    )
    tmp = out_path.with_suffix(".tmp.parquet")
    merged.to_parquet(tmp, index=False)
    tmp.replace(out_path)
    _wire_snapshot_config_fundamentals(snapshot_dir, out_path)

    field_summary = {}
    for fld, grp in merged.groupby("field", sort=True):
        field_summary[fld] = {
            "rows": int(len(grp)),
            "products": int(grp.groupby(["exchange", "product"]).ngroups),
            "dates": int(grp["trade_date"].nunique()),
            "first": str(grp["trade_date"].min()),
            "last": str(grp["trade_date"].max()),
            "sources": sorted(grp["source"].dropna().astype(str).unique().tolist()),
        }

    meta_out = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "path": str(out_path),
        "rows": int(len(merged)),
        "added_rows": int(len(new_frame)) if new_frame is not None else 0,
        "fields": sorted(merged["field"].unique().tolist()),
        "sources": sorted(merged["source"].dropna().astype(str).unique().tolist()),
        "products": int(merged.groupby(["exchange", "product"]).ngroups),
        "first_date": str(merged["trade_date"].min()),
        "last_date": str(merged["trade_date"].max()),
        "field_summary": field_summary,
    }
    if stats:
        meta_out["last_ingest_stats"] = stats
    (snapshot_dir / "fundamentals_summary.json").write_text(
        json.dumps(meta_out, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return meta_out


def _read_external_file(path: Path) -> pd.DataFrame:
    suf = path.suffix.lower()
    if suf == ".csv":
        return pd.read_csv(path, encoding="utf-8-sig")
    if suf == ".parquet":
        return pd.read_parquet(path)
    if suf in (".xlsx", ".xls"):
        return pd.read_excel(path)
    raise ValueError(f"不支持的外部基本面文件格式: {suf}（支持 .csv / .parquet / .xlsx）")


def _wide_to_long_if_needed(df: pd.DataFrame, default_source: str) -> pd.DataFrame:
    """Support BOTH standard long tables (field+value) AND wide tables (one column per custom field)."""
    cols = {c.strip(): c for c in df.columns}
    df = df.rename(columns={v: k for k, v in cols.items()})
    # Accept common alias column names (date -> trade_date, symbol/variety -> product)
    aliases = {"date": "trade_date", "datetime": "trade_date", "symbol": "product", "variety": "product", "code": "product"}
    for alias, canon in aliases.items():
        if alias in df.columns and canon not in df.columns:
            df = df.rename(columns={alias: canon})

    if {"field", "value"}.issubset(df.columns):
        return df

    meta_cols = [c for c in ("trade_date", "exchange", "product", "unit", "available_at", "source") if c in df.columns]
    value_cols = [c for c in df.columns if c not in meta_cols]
    if not {"trade_date", "product"}.issubset(meta_cols) or not value_cols:
        raise ValueError(
            "外部基本面表必须包含 trade_date、product，以及 (field, value) 两列或至少一个自定义指标列"
        )
    melted = df.melt(id_vars=meta_cols, value_vars=value_cols, var_name="field", value_name="value")
    if "source" not in melted.columns:
        melted["source"] = default_source
    return melted


def import_external_fundamentals(
    snapshot_dir: str | Path,
    source_path: str | Path,
    *,
    source_name: str | None = None,
    min_date_coverage: float = 0.20,
    ffill_max_days: int = 10,
) -> dict[str, Any]:
    """Import external CSV/Parquet/Excel fundamental file (or directory) into ``snapshot_dir``.

    Handles wide or long tables, auto-maps products to exchanges, guards outliers, applies
    strictly causal forward-fill (up to ``ffill_max_days`` trading days for weekly series),
    and merges into ``fundamentals.parquet`` without overwriting GM or AkShare fields.
    """
    snapshot_dir = Path(snapshot_dir).resolve()
    source_path = Path(source_path).expanduser().resolve()
    if not source_path.exists():
        raise FileNotFoundError(f"找不到外部基本面文件或目录: {source_path}")

    files = (
        sorted(p for p in source_path.iterdir() if p.is_file() and p.suffix.lower() in (".csv", ".parquet", ".xlsx", ".xls"))
        if source_path.is_dir()
        else [source_path]
    )
    if not files:
        raise ValueError(f"目录下未找到 .csv / .parquet / .xlsx 基本面文件: {source_path}")

    catalog, trading_days = _snapshot_catalog(snapshot_dir)
    raw_frames: list[pd.DataFrame] = []
    for f in files:
        tag = source_name or f"external:{f.stem}"
        raw_frames.append(_wide_to_long_if_needed(_read_external_file(f), default_source=tag))
    combined = pd.concat(raw_frames, ignore_index=True)

    tag_default = source_name or f"external:{source_path.stem}"
    cleaned, stats = clean_and_normalize_fundamentals(
        combined,
        catalog,
        trading_days,
        default_source=tag_default,
        min_date_coverage=min_date_coverage,
        ffill_max_days=ffill_max_days,
    )
    if cleaned.empty:
        return {
            "path": str(snapshot_dir / "fundamentals.parquet") if (snapshot_dir / "fundamentals.parquet").is_file() else None,
            "rows": 0,
            "added_rows": 0,
            "imported_files": [f.name for f in files],
            **stats,
        }

    merged = merge_into_snapshot_fundamentals(
        snapshot_dir,
        cleaned,
        replace_fields=set(cleaned["field"].unique()),
        stats=stats,
    )
    merged["imported_files"] = [f.name for f in files]
    return merged


def generate_external_template_csv() -> str:
    """Return a ready-to-fill CSV template showing the standard external fundamentals format."""
    lines = [
        "trade_date,exchange,product,field,value,unit,available_at,source",
        "2024-01-05,SHFE,RB,social_inventory,412.5,10k_ton,2024-01-05T18:00:00+08:00,external:mysteel",
        "2024-01-05,SHFE,RB,operating_rate,0.785,ratio,2024-01-05T18:00:00+08:00,external:mysteel",
        "2024-01-05,DCE,I,port_inventory,12245.0,10k_ton,2024-01-05T18:00:00+08:00,external:mysteel",
        "2024-01-05,SHFE,CU,spot_price,68950.0,CNY/ton,2024-01-05T18:00:00+08:00,external:smm",
    ]
    return "\n".join(lines) + "\n"


def _ensure_builtin_providers() -> None:
    if "external_dir" in _PROVIDERS:
        return

    def _run_gm(snap_dir: Path, **kw: Any) -> dict[str, Any]:
        from .gm_fundamentals import sync_snapshot_fundamentals
        return sync_snapshot_fundamentals(snap_dir, **kw)

    def _run_akshare(snap_dir: Path, **kw: Any) -> dict[str, Any]:
        from .akshare_fundamentals import sync_snapshot_akshare_fundamentals
        return sync_snapshot_akshare_fundamentals(snap_dir, **kw)

    def _run_external_dir(snap_dir: Path, **kw: Any) -> dict[str, Any]:
        ext_dir = Path(kw.pop("source_path", snap_dir / "external_fundamentals"))
        return import_external_fundamentals(snap_dir, ext_dir, **kw)

    register_fundamental_provider(
        "gm",
        _run_gm,
        label="掘金量化（交易所仓单 / 席位）",
        description="从本机掘金终端拉取全历史注册仓单与可选会员持仓排名",
    )
    register_fundamental_provider(
        "akshare",
        _run_akshare,
        label="AkShare（99期货全历史库存 + 生意社现货与基差）",
        description="免费同步大宗商品多年周度库存（含去季节同比与3年分位）与每日现货基差率",
    )
    register_fundamental_provider(
        "external_dir",
        _run_external_dir,
        label="外部自定义目录（Wind / 钢联 / Choice / CSV / Parquet）",
        description="自动扫描并清洗导入快照下 external_fundamentals/ 目录或指定外部文件",
    )
