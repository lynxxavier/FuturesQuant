"""Tests for sector-aware futures factor mining:
- Real industry sector default grouping (instead of exchange fallback)
- GROUP_ZSCORE and GROUP_DEMEAN operators
- Sector indicator fields ($is_ferrous, $is_energy_chem, $is_agri, etc.)
- Sector universe filtering ('commodity' excluding CFFEX, single sector '黑色系')
- Backward-compatible config digest when sectors is empty
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date

import numpy as np
import pandas as pd
import pytest

from quantaalpha.factors.panel_ops import cross_section_demean, cross_section_zscore
from quantaalpha.futures.config import load_futures_config
from quantaalpha.futures.factors import OPERATORS, build_factors
from quantaalpha.futures.formal import (
    COMMODITY_SECTORS,
    PRODUCT_TO_SECTOR,
    resolve_sector_selection,
    sector_product_set,
)
from quantaalpha.futures.market_data import load_market_data
from quantaalpha.futures.quant_diagnostics import evaluate_hard_gates
from quantaalpha.futures.universe import build_universe


def test_resolve_sector_selection_and_product_set():
    assert resolve_sector_selection(None) == ()
    assert resolve_sector_selection("all") == ()
    assert resolve_sector_selection("全市场") == ()
    assert resolve_sector_selection("commodity") == COMMODITY_SECTORS
    assert resolve_sector_selection(["黑色系", "能源化工"]) == ("黑色系", "能源化工")

    prods = sector_product_set("commodity")
    assert prods is not None
    assert "RB" in prods and "TA" in prods and "M" in prods and "LI" in prods and "SO" in prods
    assert "IF" not in prods and "T" not in prods

    with pytest.raises(ValueError, match="未知行业板块"):
        resolve_sector_selection("不存在的板块")


def test_product_to_sector_covers_new_listings():
    assert PRODUCT_TO_SECTOR["LI"] == "有色金属"
    assert PRODUCT_TO_SECTOR["SO"] == "农产品"
    assert PRODUCT_TO_SECTOR["RB"] == "黑色系"
    assert PRODUCT_TO_SECTOR["IF"] == "股指期货"
    assert PRODUCT_TO_SECTOR["T"] == "国债期货"


def test_cross_section_demean_and_zscore():
    idx = pd.MultiIndex.from_tuples(
        [
            ("2025-01-02", "SHFE.RB"),
            ("2025-01-02", "DCE.I"),
            ("2025-01-02", "DCE.J"),
            ("2025-01-02", "SHFE.AU"),
        ],
        names=["datetime", "instrument"],
    )
    s = pd.Series([10.0, 20.0, 30.0, 100.0], index=idx)
    groups = np.array(["黑色系", "黑色系", "黑色系", "贵金属"])

    dm = cross_section_demean(s, ["datetime", groups], min_count=2)
    assert np.isclose(dm.loc[("2025-01-02", "SHFE.RB")], -10.0)
    assert np.isclose(dm.loc[("2025-01-02", "DCE.I")], 0.0)
    assert np.isclose(dm.loc[("2025-01-02", "DCE.J")], 10.0)
    # Single-member group (< min_count=2) yields NaN
    assert pd.isna(dm.loc[("2025-01-02", "SHFE.AU")])

    zs = cross_section_zscore(s, ["datetime", groups], min_count=2)
    assert np.isclose(zs.loc[("2025-01-02", "SHFE.RB")], -1.0)
    assert np.isclose(zs.loc[("2025-01-02", "DCE.I")], 0.0)
    assert np.isclose(zs.loc[("2025-01-02", "DCE.J")], 1.0)
    assert pd.isna(zs.loc[("2025-01-02", "SHFE.AU")])


def test_operators_registered():
    assert "GROUP_ZSCORE" in OPERATORS
    assert "GROUP_DEMEAN" in OPERATORS
    assert "GROUP_RANK" in OPERATORS


def test_single_sector_hard_gate_does_not_fail_sector_breadth():
    evidence = {
        "days": 150,
        "mean_rank_ic": 0.015,
        "t_stat": 2.4,
        "total_trials": 5,
        "mt_adjusted_t_stat": 0.6,
        "second_half_ic": 0.012,
        "incremental_ic": 0.008,
        "baseline_score_corr": 0.3,
        "roll_day_return_share": 0.15,
        "active_sector_count": 1,
        "positive_sector_ratio": 1.0,
    }
    res = evaluate_hard_gates(evidence, min_validation_days=60, formal=True)
    assert res["passed"] is True
    assert all(c["name"] != "sector_breadth" for c in res["checks"])


def test_real_snapshot_sector_filtering_and_operators():
    from pathlib import Path

    snap_cfg = Path(__file__).resolve().parents[1] / "data/gm/formal-c4568839f2eb4f6fbf656799dfb958eb/futures.yaml"
    if not snap_cfg.is_file():
        pytest.skip("Local formal GM snapshot not present")

    base_cfg = load_futures_config(snap_cfg)
    # Default config without sectors omits 'sectors' from resolved() for digest backward compatibility
    assert "sectors" not in base_cfg.resolved()

    # Commodity-only pool excludes CFFEX financial futures
    comm_cfg = replace(
        base_cfg,
        sectors=resolve_sector_selection("commodity"),
        start_date=date(2025, 1, 2),
        end_date=date(2025, 3, 31),
    )
    assert "sectors" in comm_cfg.resolved()
    data_comm = load_market_data(comm_cfg)
    assert "CFFEX" not in set(data_comm.contracts["exchange"].unique())
    assert "IF" not in set(data_comm.contracts["product"].unique())
    assert "RB" in set(data_comm.contracts["product"].unique())
    from quantaalpha.futures.market_data import load_fundamentals, load_opening_prices
    openings_comm, _ = load_opening_prices(comm_cfg, data_comm)
    assert not openings_comm.empty and "CFFEX" not in set(openings_comm["exchange"].unique())
    fund_comm, _ = load_fundamentals(comm_cfg)
    assert fund_comm is not None and not fund_comm.empty

    # Ferrous-only pool + GROUP_ZSCORE + GROUP_DEMEAN + $is_ferrous indicator
    ferrous_cfg = replace(
        base_cfg,
        sectors=resolve_sector_selection("黑色系"),
        start_date=date(2025, 1, 2),
        end_date=date(2025, 3, 31),
        factors=replace(
            base_cfg.factors,
            expressions={
                "gz": "GROUP_ZSCORE($term_structure)",
                "gd": "GROUP_DEMEAN($return)",
                "cond": "$return * $is_ferrous",
            },
            min_valid_factors=1,
        ),
    )
    data_f = load_market_data(ferrous_cfg)
    prods_f = set(data_f.contracts["product"].str.upper().unique())
    assert prods_f <= set(sector_product_set("黑色系"))
    assert "RB" in prods_f and "I" in prods_f and "AU" not in prods_f

    uni = build_universe(data_f, ferrous_cfg)
    panel = build_factors(uni, ferrous_cfg)
    # Real industry grouping: all rows in ferrous_cfg map to '黑色系', NOT 'SHFE'/'DCE'/'CZCE'
    assert set(panel.samples["group"].unique()) == {"黑色系"}
    assert (panel.fields["is_ferrous"] == 1.0).all()
    assert (panel.fields["is_agri"] == 0.0).all()
    assert panel.values["gz"].notna().sum() > 100
    assert panel.values["gd"].notna().sum() > 100
    assert panel.values["cond"].notna().sum() > 100
