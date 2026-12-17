"""Tests for AkShare fundamental ingestion, data cleaning pipeline, and external connector."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from quantaalpha.futures.akshare_fundamentals import (
    fetch_akshare_inventory_99,
    fetch_akshare_spot_basis,
    sync_snapshot_akshare_fundamentals,
)
from quantaalpha.futures.external_fundamentals import (
    clean_and_normalize_fundamentals,
    generate_external_template_csv,
    import_external_fundamentals,
    list_fundamental_providers,
    merge_into_snapshot_fundamentals,
    register_fundamental_provider,
    sync_fundamental_provider,
)


def _make_snapshot(tmp_path, n_days: int = 80):
    dates = [str(d.date()) for d in pd.bdate_range("2024-01-02", periods=n_days)]
    contracts = pd.DataFrame([
        {"exchange": "SHFE", "product": "RB", "contract_code": "RB2405", "vendor_code": "SHFE.rb2405"},
        {"exchange": "DCE", "product": "I", "contract_code": "I2405", "vendor_code": "DCE.i2405"},
        {"exchange": "CFFEX", "product": "IF", "contract_code": "IF2406", "vendor_code": "CFFEX.IF2406"},
    ])
    bars = pd.DataFrame([
        {"trade_date": d, "exchange": "SHFE", "product": "RB", "contract_code": "RB2405", "open_interest": 10000.0}
        for d in dates
    ])
    contracts.to_parquet(tmp_path / "contracts.parquet", index=False)
    bars.to_parquet(tmp_path / "bars.parquet", index=False)
    return dates, contracts[["exchange", "product"]].drop_duplicates().reset_index(drop=True)


def test_clean_pipeline_outliers_lookahead_dedup_and_coverage(tmp_path):
    dates, catalog = _make_snapshot(tmp_path, n_days=40)
    rows = []
    for i, d in enumerate(dates):
        val = 3800.0 + i * 2.0
        if i == 20:
            val = 380000.0  # 100x decimal glitch -> must be dropped
        rows.append({
            "trade_date": d,
            "product": "rb",  # lowercase, exchange omitted -> auto-mapped to SHFE
            "field": "spot_price",
            "value": val,
            "available_at": "2020-01-01T00:00:00+08:00" if i == 5 else "",  # early timestamp -> clamped
        })
    # Duplicate row & sparse field & built-in conflict field
    rows.append({"trade_date": dates[0], "product": "RB", "field": "spot_price", "value": 3801.0})
    rows.append({"trade_date": dates[0], "product": "RB", "field": "rare_metric", "value": 1.0})
    rows.append({"trade_date": dates[0], "product": "RB", "field": "close", "value": 999.0})  # built-in conflict

    clean, stats = clean_and_normalize_fundamentals(
        pd.DataFrame(rows), catalog, dates, default_source="test", min_date_coverage=0.30,
    )
    assert stats["outliers_removed"] == 1
    assert stats["duplicates_removed"] == 1
    assert "close" in stats["conflicting_builtin_fields"]
    assert any(s.startswith("rare_metric(") for s in stats["dropped_sparse_fields"])
    assert set(clean["field"]) == {"spot_price"}
    assert (clean["exchange"] == "SHFE").all()
    # Anti-lookahead: every available_at date must be >= trade_date
    assert (clean["available_at"].str.slice(0, 10) >= clean["trade_date"]).all()
    assert clean["value"].max() < 5000.0


def test_akshare_inventory_and_spot_basis_processing(tmp_path):
    dates, catalog = _make_snapshot(tmp_path, n_days=60)
    weekly_dates = pd.date_range("2021-01-01", "2024-06-01", freq="W-FRI")

    class FakeAk:
        def futures_inventory_99(self, symbol=""):
            assert symbol == "rb"
            vals = 10000.0 + np.sin(np.arange(len(weekly_dates)) / 8.0) * 2000.0
            vals[-5] = 999999.0  # Glitch spike -> filtered out
            return pd.DataFrame({"日期": weekly_dates.strftime("%Y-%m-%d"), "收盘价": 3800.0, "库存": vals})

        def futures_spot_price(self, ymd):
            # 100ppi convention: dom_basis_rate = (dom_fut - spot) / spot < 0 when spot > fut (backwardation)
            return pd.DataFrame([
                {
                    "date": ymd, "symbol": "RB", "spot_price": 4000.0,
                    "near_contract_price": 3920.0, "dominant_contract_price": 3800.0,
                    "near_basis_rate": -0.02, "dom_basis_rate": -0.05,
                },
                {
                    "date": ymd, "symbol": "I", "spot_price": 900.0,
                    "near_contract_price": 910.0, "dominant_contract_price": 945.0,
                    "near_basis_rate": 0.0111, "dom_basis_rate": 0.05,
                },
            ])

    inv_raw = fetch_akshare_inventory_99(
        catalog, dates[0], dates[-1], ak_mod=FakeAk(), symbol_map={"RB": ("rb", "吨")},
    )
    assert {"inventory", "inventory_chg_pct", "inventory_yoy", "inventory_rank_3y"} == set(inv_raw["field"])
    assert inv_raw.loc[inv_raw["field"] == "inventory_rank_3y", "value"].between(0.0, 1.0).all()

    spot_raw = fetch_akshare_spot_basis(catalog, dates[:25], ak_mod=FakeAk(), max_workers=1)
    rb_basis = spot_raw.loc[(spot_raw["product"] == "RB") & (spot_raw["field"] == "spot_basis_rate"), "value"]
    i_basis = spot_raw.loc[(spot_raw["product"] == "I") & (spot_raw["field"] == "spot_basis_rate"), "value"]
    # Backwardation (spot 4000 > fut 3800) must be POSITIVE (+0.05); contango (spot 900 < fut 945) must be NEGATIVE (-0.05)
    assert rb_basis.iloc[0] == pytest.approx(0.05)
    assert i_basis.iloc[0] == pytest.approx(-0.05)

    # Full snapshot sync merges cleanly & creates fundamentals.parquet
    res = sync_snapshot_akshare_fundamentals(
        tmp_path, include_inventory=False, include_spot_basis=True, ak_mod=FakeAk(), max_workers=1,
    )
    assert res["rows"] > 0
    assert {"spot_price", "spot_basis_rate", "near_basis_rate", "spot_basis_chg20"}.issubset(set(res["fields"]))


def test_external_wide_import_merges_without_overwriting_existing_sources(tmp_path):
    dates, _ = _make_snapshot(tmp_path, n_days=30)
    # Seed existing GM warehouse receipt
    gm_seed = pd.DataFrame([
        {
            "trade_date": d, "exchange": "SHFE", "product": "RB",
            "field": "receipt", "value": 50000.0, "unit": "ton",
            "available_at": f"{d}T18:00:00+08:00", "source": "gm.warehouse_receipt",
        }
        for d in dates
    ])
    merge_into_snapshot_fundamentals(tmp_path, gm_seed)

    # Import a WIDE-format external CSV (e.g. Mysteel weekly social inventory & operating rate)
    wide_csv = tmp_path / "mysteel_weekly.csv"
    weekly = dates[::5]
    pd.DataFrame([
        {"date": d, "symbol": "RB", "social_inventory": 400.0 + i * 5.0, "operating_rate": 0.78}
        for i, d in enumerate(weekly)
    ]).to_csv(wide_csv, index=False)

    res = import_external_fundamentals(tmp_path, wide_csv, source_name="external:mysteel", min_date_coverage=0.20, ffill_max_days=10)
    assert {"receipt", "social_inventory", "operating_rate"} == set(res["fields"])
    assert "gm.warehouse_receipt" in res["sources"]
    assert "external:mysteel" in res["sources"]

    # Check template CSV and custom provider registry
    tpl = generate_external_template_csv()
    assert "social_inventory" in tpl and "spot_price" in tpl

    called = {}

    def _custom_wind(snap, **kw):
        called["snap"] = str(snap)
        return {"rows": 1}

    register_fundamental_provider("custom_wind", _custom_wind, label="Wind")
    assert any(p["name"] == "custom_wind" for p in list_fundamental_providers())
    out = sync_fundamental_provider(tmp_path, "custom_wind")
    assert out["rows"] == 1 and called["snap"] == str(tmp_path.resolve())
