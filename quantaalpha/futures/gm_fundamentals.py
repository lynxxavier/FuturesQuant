"""Point-in-time GM fundamental sync: warehouse receipts & member position rankings.

Produces standard FuturesQuant ``fundamentals.parquet`` tables with schema:
    exchange, product, trade_date, field, value, unit, available_at, source

Every observation is stamped with post-close publication time
``{trade_date}T18:00:00+08:00`` so point-in-time ``merge_asof(..., direction='backward')``
in ``factors.py`` strictly prevents any lookahead leakage.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


FUNDAMENTAL_COLUMNS = (
    "exchange", "product", "trade_date", "field", "value", "unit", "available_at", "source",
)

FUNDAMENTAL_FIELD_UNITS = {
    "receipt": "registered warehouse receipt volume",
    "receipt_change": "daily change in warehouse receipt",
    "receipt_chg_pct": "daily percentage change in warehouse receipt",
    "top20_long_oi": "top-20 member long open interest (lots)",
    "top20_short_oi": "top-20 member short open interest (lots)",
    "top20_net_oi": "normalized top-20 member net positioning [-1, 1]",
    "top20_oi_conc": "top-20 member OI concentration ratio",
    "top20_volume": "top-20 member trading volume (lots)",
}


def _to_frame(raw: Any) -> pd.DataFrame:
    if raw is None:
        return pd.DataFrame()
    if isinstance(raw, pd.DataFrame):
        return raw.copy()
    if isinstance(raw, list):
        return pd.DataFrame(raw) if raw else pd.DataFrame()
    return pd.DataFrame()


def _pick_col(frame: pd.DataFrame, candidates: tuple[str, ...]) -> str | None:
    lower_map = {str(c).lower(): c for c in frame.columns}
    for cand in candidates:
        if cand in frame.columns:
            return cand
        if cand.lower() in lower_map:
            return lower_map[cand.lower()]
    return None


def _date_str(series: pd.Series) -> pd.Series:
    return pd.to_datetime(series, errors="coerce").dt.strftime("%Y-%m-%d")


def fetch_warehouse_receipts(
    api: Any,
    products: pd.DataFrame,
    start_date: str,
    end_date: str,
) -> pd.DataFrame:
    """Pull daily exchange warehouse receipts via ``gm.api.fut_get_warehouse_receipt``.

    ``products`` must contain columns ``exchange`` and ``product``.
    """
    fn = getattr(api, "fut_get_warehouse_receipt", None)
    if fn is None or products.empty:
        return pd.DataFrame(columns=FUNDAMENTAL_COLUMNS)

    rows: list[dict[str, Any]] = []
    seen_pairs = products[["exchange", "product"]].drop_duplicates().sort_values(["exchange", "product"])
    for exchange, product in seen_pairs.itertuples(index=False):
        if exchange == "CFFEX":
            continue  # Financial futures have no physical warehouse receipts
        try:
            raw = fn(product_code=str(product), start_date=str(start_date), end_date=str(end_date))
        except Exception:  # noqa: BLE001
            continue
        df = _to_frame(raw)
        if df.empty:
            continue

        date_col = _pick_col(df, ("pub_date", "trade_date", "date", "eob"))
        val_col = _pick_col(df, ("on_warrant", "warehouse_receipt", "receipt", "warrant", "num", "quantity"))
        chg_col = _pick_col(df, ("warrant_diff", "receipt_change", "change", "diff"))
        unit_col = _pick_col(df, ("unit",))
        if not date_col or not val_col:
            continue

        df["_day"] = _date_str(df[date_col])
        df["_val"] = pd.to_numeric(df[val_col], errors="coerce")
        df = df.loc[df["_day"].notna() & df["_val"].notna()].copy()
        if df.empty:
            continue
        # Aggregate across warehouses/brands to product-day totals
        agg: dict[str, str] = {"_val": "sum"}
        if chg_col:
            df["_chg"] = pd.to_numeric(df[chg_col], errors="coerce").fillna(0.0)
            agg["_chg"] = "sum"
        grouped = df.groupby("_day", sort=True).agg(agg).reset_index()
        grouped = grouped.loc[grouped["_day"].between(str(start_date), str(end_date))]
        if grouped.empty:
            continue

        unit_label = "lots"
        if unit_col and df[unit_col].notna().any():
            u = str(df[unit_col].dropna().iloc[0]).strip()
            if u:
                unit_label = u

        prev_val = grouped["_val"].shift(1)
        chg_series = grouped["_chg"] if "_chg" in grouped.columns else (grouped["_val"] - prev_val)
        pct_series = chg_series / prev_val.where(prev_val.gt(0))

        for day, val, chg, pct in zip(grouped["_day"], grouped["_val"], chg_series, pct_series):
            avail = f"{day}T18:00:00+08:00"
            rows.append({
                "exchange": exchange, "product": product, "trade_date": day,
                "field": "receipt", "value": float(val), "unit": unit_label,
                "available_at": avail, "source": "gm.fut_get_warehouse_receipt",
            })
            if pd.notna(chg) and np.isfinite(chg):
                rows.append({
                    "exchange": exchange, "product": product, "trade_date": day,
                    "field": "receipt_change", "value": float(chg), "unit": unit_label,
                    "available_at": avail, "source": "gm.fut_get_warehouse_receipt",
                })
            if pd.notna(pct) and np.isfinite(pct):
                rows.append({
                    "exchange": exchange, "product": product, "trade_date": day,
                    "field": "receipt_chg_pct", "value": float(pct), "unit": "fraction",
                    "available_at": avail, "source": "gm.fut_get_warehouse_receipt",
                })

    if not rows:
        return pd.DataFrame(columns=FUNDAMENTAL_COLUMNS)
    out = pd.DataFrame(rows, columns=FUNDAMENTAL_COLUMNS)
    return out.drop_duplicates(subset=["exchange", "product", "trade_date", "field", "available_at"])


def fetch_member_rankings(
    api: Any,
    dominant_contracts: pd.DataFrame,
    *,
    batch_size: int = 32,
) -> pd.DataFrame:
    """Pull daily top-20 member rankings via ``gm.api.fut_get_transaction_rankings``.

    ``dominant_contracts`` expects columns:
        ``trade_date``, ``exchange``, ``product``, ``vendor_symbol``, and optional ``total_oi``.
    """
    fn = getattr(api, "fut_get_transaction_rankings", None)
    if fn is None or dominant_contracts.empty:
        return pd.DataFrame(columns=FUNDAMENTAL_COLUMNS)

    rows: list[dict[str, Any]] = []
    for day, day_grp in dominant_contracts.groupby("trade_date", sort=True):
        sym_meta = {
            str(r.vendor_symbol).upper(): (str(r.exchange), str(r.product), float(getattr(r, "total_oi", np.nan)))
            for r in day_grp.itertuples(index=False)
            if getattr(r, "vendor_symbol", "")
        }
        symbols = sorted(sym_meta)
        if not symbols:
            continue

        day_frames: list[pd.DataFrame] = []
        for i in range(0, len(symbols), batch_size):
            chunk = symbols[i:i + batch_size]
            try:
                raw = fn(symbols=",".join(chunk), trade_date=str(day), indicators="volume,long,short")
            except Exception:  # noqa: BLE001
                continue
            df = _to_frame(raw)
            if not df.empty:
                day_frames.append(df)

        if not day_frames:
            continue
        merged = pd.concat(day_frames, ignore_index=True)
        sym_col = _pick_col(merged, ("symbol", "sec_id", "contract"))
        ind_col = _pick_col(merged, ("indicator", "indicator_type", "type"))
        val_col = _pick_col(merged, ("indicator_number", "number", "volume", "holding", "value"))
        if not sym_col or not val_col:
            continue

        merged["_sym"] = merged[sym_col].astype(str).str.upper()
        merged["_num"] = pd.to_numeric(merged[val_col], errors="coerce")
        merged = merged.loc[merged["_num"].notna() & merged["_sym"].isin(sym_meta)].copy()
        if merged.empty:
            continue

        for sym, sgrp in merged.groupby("_sym", sort=False):
            exchange, product, total_oi = sym_meta[sym]
            long_sum = short_sum = vol_sum = np.nan
            if ind_col:
                ind_norm = sgrp[ind_col].astype(str).str.lower()
                l_vals = sgrp.loc[ind_norm.str.contains("long|buy|持买"), "_num"]
                s_vals = sgrp.loc[ind_norm.str.contains("short|sell|持卖"), "_num"]
                v_vals = sgrp.loc[ind_norm.str.contains("vol|成交"), "_num"]
                if len(l_vals):
                    long_sum = float(l_vals.sum())
                if len(s_vals):
                    short_sum = float(s_vals.sum())
                if len(v_vals):
                    vol_sum = float(v_vals.sum())
            else:
                long_sum = float(sgrp["_num"].sum())

            avail = f"{day}T18:00:00+08:00"
            src = "gm.fut_get_transaction_rankings"
            if np.isfinite(long_sum):
                rows.append({
                    "exchange": exchange, "product": product, "trade_date": str(day),
                    "field": "top20_long_oi", "value": long_sum, "unit": "lots",
                    "available_at": avail, "source": src,
                })
            if np.isfinite(short_sum):
                rows.append({
                    "exchange": exchange, "product": product, "trade_date": str(day),
                    "field": "top20_short_oi", "value": short_sum, "unit": "lots",
                    "available_at": avail, "source": src,
                })
            if np.isfinite(long_sum) and np.isfinite(short_sum) and (long_sum + short_sum) > 0:
                net_ratio = (long_sum - short_sum) / (long_sum + short_sum)
                rows.append({
                    "exchange": exchange, "product": product, "trade_date": str(day),
                    "field": "top20_net_oi", "value": float(net_ratio), "unit": "fraction",
                    "available_at": avail, "source": src,
                })
                if np.isfinite(total_oi) and total_oi > 0:
                    conc = min(1.0, (long_sum + short_sum) / (2.0 * total_oi))
                    rows.append({
                        "exchange": exchange, "product": product, "trade_date": str(day),
                        "field": "top20_oi_conc", "value": float(conc), "unit": "fraction",
                        "available_at": avail, "source": src,
                    })
            if np.isfinite(vol_sum):
                rows.append({
                    "exchange": exchange, "product": product, "trade_date": str(day),
                    "field": "top20_volume", "value": vol_sum, "unit": "lots",
                    "available_at": avail, "source": src,
                })

    if not rows:
        return pd.DataFrame(columns=FUNDAMENTAL_COLUMNS)
    out = pd.DataFrame(rows, columns=FUNDAMENTAL_COLUMNS)
    return out.drop_duplicates(subset=["exchange", "product", "trade_date", "field", "available_at"])


def sync_snapshot_fundamentals(
    snapshot_dir: str | Path,
    *,
    api: Any = None,
    include_rankings: bool = False,
    ranking_recent_days: int = 0,
    min_date_coverage: float = 0.30,
) -> dict[str, Any]:
    """Backfill or refresh ``fundamentals.parquet`` inside an existing GM snapshot directory.

    Warehouse receipts are fetched across the full snapshot span (fast: one call per product).
    Member rankings are opt-in and default to full snapshot history (``ranking_recent_days=0``)
    so training periods are never silently left empty. Fields covering fewer than
    ``min_date_coverage`` of snapshot trading days are dropped to prevent sparse NaN traps.
    """
    root = Path(snapshot_dir).resolve()
    contracts_path = root / "contracts.parquet"
    bars_path = root / "bars.parquet"
    if not contracts_path.is_file() or not bars_path.is_file():
        raise FileNotFoundError(f"Snapshot missing contracts.parquet or bars.parquet: {root}")

    if api is None:
        from gm import api as gm_api
        from .gm_data import credentials
        gm_api.set_token(credentials()[0])
        api = gm_api

    contracts = pd.read_parquet(contracts_path, columns=["exchange", "product", "contract_code", "vendor_code"])
    bars = pd.read_parquet(bars_path, columns=["exchange", "contract_code", "trade_date", "open_interest"])
    total_days = max(1, int(bars["trade_date"].nunique()))
    start_date = str(bars["trade_date"].min())
    end_date = str(bars["trade_date"].max())

    frames: list[pd.DataFrame] = []
    receipts = fetch_warehouse_receipts(api, contracts, start_date, end_date)
    if not receipts.empty:
        frames.append(receipts)

    if include_rankings:
        merged = bars.merge(
            contracts.drop_duplicates(["exchange", "contract_code"]),
            on=["exchange", "contract_code"], how="left",
        )
        merged["oi"] = pd.to_numeric(merged["open_interest"], errors="coerce").fillna(0.0)
        days = sorted(merged["trade_date"].astype(str).unique())
        if ranking_recent_days > 0 and len(days) > ranking_recent_days:
            keep_days = set(days[-ranking_recent_days:])
            merged = merged.loc[merged["trade_date"].astype(str).isin(keep_days)]
        totals = merged.groupby(["trade_date", "exchange", "product"], sort=False)["oi"].sum().rename("total_oi")
        idx = merged.groupby(["trade_date", "exchange", "product"], sort=False)["oi"].idxmax()
        dom = merged.loc[idx, ["trade_date", "exchange", "product", "vendor_code", "contract_code"]].copy()
        dom["vendor_symbol"] = dom["vendor_code"].where(
            dom["vendor_code"].astype(str).str.len().gt(0),
            dom["exchange"].astype(str) + "." + dom["contract_code"].astype(str),
        )
        dom = dom.merge(totals.reset_index(), on=["trade_date", "exchange", "product"], how="left")
        rankings = fetch_member_rankings(api, dom)
        if not rankings.empty:
            frames.append(rankings)

    if not frames:
        return {"rows": 0, "fields": [], "dropped_sparse_fields": [], "products": 0, "path": None}

    combined = pd.concat(frames, ignore_index=True)
    combined = combined.drop_duplicates(
        subset=["exchange", "product", "trade_date", "field", "available_at"]
    )

    dropped_sparse: list[str] = []
    if min_date_coverage > 0:
        keep_fields = []
        for field_name, grp in combined.groupby("field", sort=True):
            cov = grp["trade_date"].nunique() / total_days
            if cov >= min_date_coverage:
                keep_fields.append(field_name)
            else:
                dropped_sparse.append(f"{field_name}({cov:.1%})")
        combined = combined.loc[combined["field"].isin(keep_fields)]

    if combined.empty:
        return {"rows": 0, "fields": [], "dropped_sparse_fields": dropped_sparse, "products": 0, "path": None}

    combined = combined.sort_values(["trade_date", "exchange", "product", "field"]).reset_index(drop=True)
    from .external_fundamentals import merge_into_snapshot_fundamentals

    merged = merge_into_snapshot_fundamentals(
        root,
        combined,
        replace_source_prefix="gm.",
        stats={"dropped_sparse_fields": dropped_sparse},
    )
    return {
        "rows": int(len(combined)),
        "total_rows": merged["rows"],
        "fields": sorted(combined["field"].unique().tolist()),
        "all_fields": merged["fields"],
        "dropped_sparse_fields": dropped_sparse,
        "products": int(combined.groupby(["exchange", "product"]).ngroups),
        "path": merged["path"],
    }
