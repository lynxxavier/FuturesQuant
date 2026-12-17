"""AkShare commodity futures fundamental ingestion with rigorous data cleaning.

Pulls two complementary, multi-year, zero-cost commodity fundamental datasets and aligns
them strictly point-in-time into the snapshot's unified ``fundamentals.parquet``:

1. **99qh Full-History Commodity Inventory** (``ak.futures_inventory_99``):
   - Covers ~80 Chinese commodity futures back to 2009–2017 in ~15 seconds.
   - Data processing removes non-positive/glitch rows and derives strictly causal,
     seasonality-adjusted & cross-sectionally comparable features:
       * ``inventory``         — cleaned stock level
       * ``inventory_chg_pct`` — period-over-period change rate (clipped [-0.8, 2.0])
       * ``inventory_yoy``     — 52-week year-over-year change (strips seasonality)
       * ``inventory_rank_3y`` — 156-week causal rolling percentile rank in [0, 1]
   - Strictly forward-filled onto snapshot trading days (``trade_date >= pub_date``,
     max staleness 15 trading days, ``available_at = pub_date + T18:00:00+08:00``).

2. **100ppi (生意社) Daily Spot Price & Basis Rates** (``ak.futures_spot_price``):
   - Covers 36–55 major Chinese commodities back to 2017.
   - Uses a persistent local per-year cache (``<gm_root>/.akshare_cache/spot_daily/``)
     and bounded concurrency so repeat / incremental syncs finish in seconds.
   - Normalizes 100ppi's inverted basis sign so **positive = spot premium / backwardation**
     (100% consistent with ``$term_structure`` and ``$spot_basis``):
       * ``spot_price``        — cleaned daily spot price
       * ``spot_basis_rate``   — ``(spot - dominant_futures) / spot`` (clipped [-0.5, 0.5])
       * ``near_basis_rate``   — ``(spot - near_futures) / spot`` (clipped [-0.5, 0.5])
       * ``spot_basis_chg20``  — 20-trading-day change in ``spot_basis_rate``
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import time
from typing import Any, Callable

import numpy as np
import pandas as pd

from .external_fundamentals import (
    STANDARD_COLUMNS,
    _snapshot_catalog,
    clean_and_normalize_fundamentals,
    merge_into_snapshot_fundamentals,
)

# Common AkShare / 99qh / 100ppi symbol aliases -> standard exchange product codes
_SYMBOL_ALIASES: dict[str, str] = {
    "RO": "OI",
    "WS": "WH",
    "WT": "WH",
    "ER": "RI",
    "ME": "MA",
    "TC": "ZC",
}


def _normalize_code(code: Any) -> str:
    raw = str(code or "").strip().upper()
    return _SYMBOL_ALIASES.get(raw, raw)


def _load_99_catalog(ak_mod: Any) -> dict[str, tuple[str, str]]:
    """Return mapping of UPPER_CODE -> (raw_code_for_api, stock_unit) from 99qh catalog."""
    try:
        import akshare.futures.futures_inventory_99 as inv99

        df = getattr(inv99, "__get_99_symbol_map")()
    except Exception:
        return {}
    mapping: dict[str, tuple[str, str]] = {}
    for row in df.itertuples(index=False):
        raw_code = str(getattr(row, "code", "") or "").strip()
        if not raw_code or "-" in raw_code:
            continue
        norm = _normalize_code(raw_code)
        unit = str(getattr(row, "stockUnit", "") or "").strip()
        mapping.setdefault(norm, (raw_code, unit))
    return mapping


def fetch_akshare_inventory_99(
    catalog: pd.DataFrame,
    start_date: str,
    end_date: str,
    *,
    ak_mod: Any = None,
    symbol_map: dict[str, tuple[str, str]] | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> pd.DataFrame:
    """Pull full-history weekly commodity inventory from 99qh and compute seasonality-free features."""
    if ak_mod is None:
        import akshare as ak_mod

    cat_map = symbol_map if symbol_map is not None else _load_99_catalog(ak_mod)
    if not cat_map:
        return pd.DataFrame(columns=STANDARD_COLUMNS)

    # Match snapshot commodity products (skip CFFEX financial futures)
    commodity_rows = catalog.loc[catalog["exchange"] != "CFFEX"].drop_duplicates(["exchange", "product"])
    targets: list[tuple[str, str, str, str]] = []
    for row in commodity_rows.itertuples(index=False):
        norm = _normalize_code(row.product)
        if norm in cat_map:
            raw_code, unit = cat_map[norm]
            targets.append((row.exchange, row.product, raw_code, unit))

    records: list[dict[str, Any]] = []
    for idx, (ex, prod, raw_code, unit) in enumerate(targets, 1):
        if progress_cb and (idx == 1 or idx % 10 == 0 or idx == len(targets)):
            progress_cb(f"正在拉取 AkShare 99期货全历史库存 ({idx}/{len(targets)}: {ex}.{prod})")
        try:
            df = ak_mod.futures_inventory_99(symbol=raw_code)
        except Exception:
            continue
        if df is None or df.empty:
            continue
        date_col = "日期" if "日期" in df.columns else df.columns[0]
        inv_col = "库存" if "库存" in df.columns else df.columns[-1]
        sub = pd.DataFrame({
            "trade_date": pd.to_datetime(df[date_col], errors="coerce"),
            "inv": pd.to_numeric(df[inv_col], errors="coerce"),
        }).dropna()
        sub = sub.loc[sub["inv"] > 0].sort_values("trade_date").drop_duplicates("trade_date", keep="last").reset_index(drop=True)
        if len(sub) < 10:
            continue

        # Glitch filter before computing changes/ranks: remove impossible >8x single-week spikes
        s = sub["inv"].astype(float)
        med = s.rolling(15, min_periods=5).median().shift(1)
        ratio = s / med.where(med.gt(0))
        glitch = ratio.gt(8.0) | ratio.lt(0.125)
        sub = sub.loc[~glitch.fillna(False)].reset_index(drop=True)
        if len(sub) < 10:
            continue

        # Strictly causal derived features (no lookahead!)
        inv = sub["inv"].astype(float)
        chg_pct = inv.pct_change().clip(-0.80, 2.0)
        # ~1 year ago (52 weekly observations) for YoY de-seasonalized inventory growth
        yoy = (inv / inv.shift(52).where(inv.shift(52).gt(0)) - 1.0).clip(-0.90, 3.0)
        # Strictly causal 3-year (~156 weeks) rolling percentile rank in [0, 1]
        rank_3y = inv.rolling(156, min_periods=26).apply(
            lambda arr: float(np.mean(arr <= arr[-1])),
            raw=True,
        )

        sub["date_str"] = sub["trade_date"].dt.strftime("%Y-%m-%d")
        in_range = (sub["date_str"] >= start_date) & (sub["date_str"] <= end_date)
        for i in sub.index[in_range]:
            dt_s = sub.at[i, "date_str"]
            avail = f"{dt_s}T18:00:00+08:00"
            records.append({
                "trade_date": dt_s, "exchange": ex, "product": prod,
                "field": "inventory", "value": float(inv.iat[i]),
                "unit": unit or "lots_or_tons", "available_at": avail, "source": "akshare.inventory_99",
            })
            if pd.notna(chg_pct.iat[i]) and np.isfinite(chg_pct.iat[i]):
                records.append({
                    "trade_date": dt_s, "exchange": ex, "product": prod,
                    "field": "inventory_chg_pct", "value": float(chg_pct.iat[i]),
                    "unit": "fraction", "available_at": avail, "source": "akshare.inventory_99",
                })
            if pd.notna(yoy.iat[i]) and np.isfinite(yoy.iat[i]):
                records.append({
                    "trade_date": dt_s, "exchange": ex, "product": prod,
                    "field": "inventory_yoy", "value": float(yoy.iat[i]),
                    "unit": "fraction", "available_at": avail, "source": "akshare.inventory_99",
                })
            if pd.notna(rank_3y.iat[i]) and np.isfinite(rank_3y.iat[i]):
                records.append({
                    "trade_date": dt_s, "exchange": ex, "product": prod,
                    "field": "inventory_rank_3y", "value": float(rank_3y.iat[i]),
                    "unit": "percentile_0_1", "available_at": avail, "source": "akshare.inventory_99",
                })

    if not records:
        return pd.DataFrame(columns=STANDARD_COLUMNS)
    return pd.DataFrame(records, columns=STANDARD_COLUMNS)


def _fetch_one_spot_day(ak_mod: Any, day_str: str) -> pd.DataFrame | None:
    ymd = day_str.replace("-", "")
    for attempt in range(3):
        try:
            df = ak_mod.futures_spot_price(ymd)
            if df is None or df.empty:
                return None
            keep_cols = [c for c in ("date", "symbol", "spot_price", "near_contract_price", "dominant_contract_price", "near_basis_rate", "dom_basis_rate") if c in df.columns]
            out = df[keep_cols].copy()
            out["trade_date"] = day_str
            return out
        except Exception:
            if attempt < 2:
                time.sleep(0.3 * (attempt + 1))
    return None


def fetch_akshare_spot_basis(
    catalog: pd.DataFrame,
    trading_days: list[str],
    *,
    cache_dir: Path | None = None,
    ak_mod: Any = None,
    max_workers: int = 4,
    progress_cb: Callable[[str], None] | None = None,
) -> pd.DataFrame:
    """Pull daily commodity spot prices & basis rates from 100ppi (生意社) with local per-year caching."""
    if ak_mod is None:
        import akshare as ak_mod
    if not trading_days:
        return pd.DataFrame(columns=STANDARD_COLUMNS)

    prod_to_ex = (
        catalog.loc[catalog["exchange"] != "CFFEX"]
        .drop_duplicates("product", keep="first")
        .set_index("product")["exchange"]
        .to_dict()
    )

    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)

    # Group trading days by year so each completed year is cached as one compact parquet file
    by_year: dict[str, list[str]] = {}
    for d in trading_days:
        by_year.setdefault(d[:4], []).append(d)

    raw_parts: list[pd.DataFrame] = []
    years = sorted(by_year)
    total_missing_days = 0
    for yr in years:
        yr_days = by_year[yr]
        cache_file = (cache_dir / f"spot_100ppi_{yr}.parquet") if cache_dir is not None else None
        cached_df = pd.read_parquet(cache_file) if (cache_file is not None and cache_file.is_file()) else pd.DataFrame()
        have_days = set(cached_df["trade_date"].astype(str).unique()) if not cached_df.empty and "trade_date" in cached_df.columns else set()
        missing_days = [d for d in yr_days if d not in have_days]
        total_missing_days += len(missing_days)

        new_days_frames: list[pd.DataFrame] = []
        if missing_days:
            if progress_cb:
                progress_cb(f"正在拉取 AkShare 生意社现货与基差 {yr} 年（待补 {len(missing_days)} 个交易日）")
            if max_workers <= 1 or len(missing_days) <= 2:
                for d in missing_days:
                    res = _fetch_one_spot_day(ak_mod, d)
                    if res is not None:
                        new_days_frames.append(res)
            else:
                with ThreadPoolExecutor(max_workers=max_workers) as pool:
                    futs = {pool.submit(_fetch_one_spot_day, ak_mod, d): d for d in missing_days}
                    done_cnt = 0
                    for fut in as_completed(futs):
                        done_cnt += 1
                        res = fut.result()
                        if res is not None:
                            new_days_frames.append(res)
                        if progress_cb and done_cnt % 60 == 0:
                            progress_cb(f"生意社现货基差 {yr} 年进度: {done_cnt}/{len(missing_days)}")

        if new_days_frames:
            yr_df = pd.concat([cached_df, *new_days_frames] if not cached_df.empty else new_days_frames, ignore_index=True)
            yr_df = yr_df.drop_duplicates(["trade_date", "symbol"], keep="last").sort_values(["trade_date", "symbol"]).reset_index(drop=True)
            if cache_file is not None:
                tmp = cache_file.with_suffix(".tmp.parquet")
                yr_df.to_parquet(tmp, index=False)
                tmp.replace(cache_file)
        else:
            yr_df = cached_df

        if not yr_df.empty:
            raw_parts.append(yr_df.loc[yr_df["trade_date"].isin(yr_days)])

    if not raw_parts:
        return pd.DataFrame(columns=STANDARD_COLUMNS)

    raw = pd.concat(raw_parts, ignore_index=True)
    raw["product"] = raw["symbol"].map(_normalize_code)
    raw["exchange"] = raw["product"].map(prod_to_ex)
    raw = raw.dropna(subset=["exchange"]).copy()
    if raw.empty:
        return pd.DataFrame(columns=STANDARD_COLUMNS)

    for col in ("spot_price", "near_contract_price", "dominant_contract_price", "near_basis_rate", "dom_basis_rate"):
        if col in raw.columns:
            raw[col] = pd.to_numeric(raw[col], errors="coerce")

    raw = raw.loc[raw["spot_price"].gt(0)].sort_values(["exchange", "product", "trade_date"]).reset_index(drop=True)

    # Normalize basis sign so POSITIVE = spot premium / futures backwardation (matches $term_structure!)
    # 100ppi computes dom_basis_rate = (dom_fut - spot) / spot, so we compute (spot - dom_fut) / spot explicitly.
    if "dominant_contract_price" in raw.columns:
        dom_p = raw["dominant_contract_price"].where(raw["dominant_contract_price"].gt(0))
        raw["clean_dom_basis_rate"] = ((raw["spot_price"] - dom_p) / raw["spot_price"]).clip(-0.50, 0.50)
    elif "dom_basis_rate" in raw.columns:
        raw["clean_dom_basis_rate"] = (-raw["dom_basis_rate"]).clip(-0.50, 0.50)
    else:
        raw["clean_dom_basis_rate"] = np.nan

    if "near_contract_price" in raw.columns:
        near_p = raw["near_contract_price"].where(raw["near_contract_price"].gt(0))
        raw["clean_near_basis_rate"] = ((raw["spot_price"] - near_p) / raw["spot_price"]).clip(-0.50, 0.50)
    elif "near_basis_rate" in raw.columns:
        raw["clean_near_basis_rate"] = (-raw["near_basis_rate"]).clip(-0.50, 0.50)
    else:
        raw["clean_near_basis_rate"] = np.nan

    # 20-day causal basis rate change (captures spot-driven basis strengthening)
    raw["clean_basis_chg20"] = (
        raw.groupby(["exchange", "product"], sort=False)["clean_dom_basis_rate"]
        .transform(lambda s: s.diff(20))
        .clip(-0.50, 0.50)
    )

    records: list[dict[str, Any]] = []
    for row in raw.itertuples(index=False):
        dt_s = str(row.trade_date)[:10]
        avail = f"{dt_s}T18:00:00+08:00"
        ex, prod = row.exchange, row.product
        records.append({
            "trade_date": dt_s, "exchange": ex, "product": prod,
            "field": "spot_price", "value": float(row.spot_price),
            "unit": "CNY", "available_at": avail, "source": "akshare.100ppi",
        })
        if pd.notna(row.clean_dom_basis_rate) and np.isfinite(row.clean_dom_basis_rate):
            records.append({
                "trade_date": dt_s, "exchange": ex, "product": prod,
                "field": "spot_basis_rate", "value": float(row.clean_dom_basis_rate),
                "unit": "fraction", "available_at": avail, "source": "akshare.100ppi",
            })
        if pd.notna(row.clean_near_basis_rate) and np.isfinite(row.clean_near_basis_rate):
            records.append({
                "trade_date": dt_s, "exchange": ex, "product": prod,
                "field": "near_basis_rate", "value": float(row.clean_near_basis_rate),
                "unit": "fraction", "available_at": avail, "source": "akshare.100ppi",
            })
        if pd.notna(row.clean_basis_chg20) and np.isfinite(row.clean_basis_chg20):
            records.append({
                "trade_date": dt_s, "exchange": ex, "product": prod,
                "field": "spot_basis_chg20", "value": float(row.clean_basis_chg20),
                "unit": "fraction", "available_at": avail, "source": "akshare.100ppi",
            })

    if not records:
        return pd.DataFrame(columns=STANDARD_COLUMNS)
    return pd.DataFrame(records, columns=STANDARD_COLUMNS)


def sync_snapshot_akshare_fundamentals(
    snapshot_dir: str | Path,
    *,
    include_inventory: bool = True,
    include_spot_basis: bool = True,
    min_date_coverage: float = 0.25,
    max_workers: int = 4,
    ak_mod: Any = None,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Pull, clean, align, and merge AkShare inventory + spot/basis data into ``snapshot_dir``."""
    snapshot_dir = Path(snapshot_dir).resolve()
    catalog, trading_days = _snapshot_catalog(snapshot_dir)
    if not trading_days:
        raise ValueError("快照中未找到有效交易日")
    first_day, last_day = trading_days[0], trading_days[-1]
    cache_dir = snapshot_dir.parent / ".akshare_cache" / "spot_daily"

    cleaned_parts: list[pd.DataFrame] = []
    combined_stats: dict[str, Any] = {"sub_sources": {}}

    if include_inventory:
        inv_raw = fetch_akshare_inventory_99(
            catalog, first_day, last_day, ak_mod=ak_mod, progress_cb=progress_cb,
        )
        inv_clean, inv_stats = clean_and_normalize_fundamentals(
            inv_raw,
            catalog,
            trading_days,
            default_source="akshare.inventory_99",
            min_date_coverage=min_date_coverage,
            ffill_max_days=15,  # Strictly causal weekly -> daily alignment (max 15 trading days)
        )
        combined_stats["sub_sources"]["akshare_inventory_99"] = inv_stats
        if not inv_clean.empty:
            cleaned_parts.append(inv_clean)

    if include_spot_basis:
        spot_raw = fetch_akshare_spot_basis(
            catalog, trading_days, cache_dir=cache_dir, ak_mod=ak_mod,
            max_workers=max_workers, progress_cb=progress_cb,
        )
        spot_clean, spot_stats = clean_and_normalize_fundamentals(
            spot_raw,
            catalog,
            trading_days,
            default_source="akshare.100ppi",
            min_date_coverage=min_date_coverage,
            ffill_max_days=3,  # Bridge occasional 1-2 day vendor quote gaps only
        )
        combined_stats["sub_sources"]["akshare_100ppi_spot_basis"] = spot_stats
        if not spot_clean.empty:
            cleaned_parts.append(spot_clean)

    if not cleaned_parts:
        return {
            "path": str(snapshot_dir / "fundamentals.parquet") if (snapshot_dir / "fundamentals.parquet").is_file() else None,
            "rows": 0,
            "added_rows": 0,
            "fields": [],
            **combined_stats,
        }

    all_clean = pd.concat(cleaned_parts, ignore_index=True)
    result = merge_into_snapshot_fundamentals(
        snapshot_dir,
        all_clean,
        replace_source_prefix="akshare.",
        stats=combined_stats,
    )
    return result
