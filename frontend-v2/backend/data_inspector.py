"""Fast Parquet metadata inventory and paginated row preview for the Data Config page."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow.parquet as pq

from quantaalpha.futures.config import FuturesConfig
from quantaalpha.futures.factors import FIELD_UNITS
from quantaalpha.futures.formal import SECTORS
from quantaalpha.futures.gm_fundamentals import FUNDAMENTAL_FIELD_UNITS


TABLE_LABELS = {
    "bars": "日线行情 (bars)",
    "contracts": "合约主表 (contracts)",
    "sessions": "交易日历 (sessions)",
    "rules": "保证金与手续费规则 (rules)",
    "openings": "时段开盘价 (openings)",
    "fundamentals": "基本面 / 仓单与席位 (fundamentals)",
    "cash_settlements": "现金交割结算价 (cash_settlements)",
    "excluded_ohlc": "异常 OHLC 剔除记录 (excluded_ohlc)",
}

FIELD_CATEGORIES = [
    ("roll_adjusted", "换月复权连续价（消除跳空）", (
        "adj_close", "adj_open", "adj_high", "adj_low", "adj_settlement", "return", "is_roll_day",
    )),
    ("curve_and_oi", "期限结构曲线与全合约持仓", (
        "term_structure", "curve_slope", "curve_curvature", "basis_momentum",
        "total_product_oi", "total_product_volume", "dominant_oi_share", "days_to_expiry",
        "near_settlement", "far_settlement",
    )),
    ("chain_margin", "跨品种产业链盘面利润", (
        "chain_margin",
    )),
    ("sector_indicators", "行业板块哑变量（分行业条件化交互）", (
        "is_ferrous", "is_energy_chem", "is_agri", "is_nonferrous", "is_precious", "is_financial",
    )),
    ("price_volume", "主力原始量价", (
        "open", "high", "low", "close", "settlement", "volume", "open_interest", "oi_change", "turnover",
    )),
]

FIELD_DESC_ZH = {
    "adj_close": "换月复权收盘指数（基于连续收益累乘，无跳空）",
    "adj_open": "换月复权开盘指数",
    "adj_high": "换月复权最高指数",
    "adj_low": "换月复权最低指数",
    "adj_settlement": "换月复权结算指数",
    "return": "主力连续日收益率（已剔除换月跳空）",
    "is_roll_day": "换月日标记（1=换月日，0=非换月日）",
    "term_structure": "近远月年化展期收益（正=贴水）",
    "curve_slope": "全期限结构对数年化斜率",
    "curve_curvature": "期限结构蝶式曲率（近-中-远）",
    "basis_momentum": "20 日展期动量变化",
    "total_product_oi": "品种全合约总持仓（消除换月持仓骤降）",
    "total_product_volume": "品种全合约总成交量",
    "dominant_oi_share": "主力合约持仓占全品种比例",
    "days_to_expiry": "主力合约距最后交易日剩余天数",
    "near_settlement": "近月合约结算价",
    "far_settlement": "远月合约结算价",
    "chain_margin": "产业链盘面利润（钢厂/压榨/PTA/MTO）",
    "is_ferrous": "行业哑变量：黑色系=1，其余=0（用于分行业条件化）",
    "is_energy_chem": "行业哑变量：能源化工=1，其余=0",
    "is_agri": "行业哑变量：农产品=1，其余=0",
    "is_nonferrous": "行业哑变量：有色金属=1，其余=0",
    "is_precious": "行业哑变量：贵金属=1，其余=0",
    "is_financial": "行业哑变量：股指/国债金融期货=1，其余=0",
    "open": "主力原始开盘价",
    "high": "主力原始最高价",
    "low": "主力原始最低价",
    "close": "主力原始收盘价",
    "settlement": "主力原始结算价",
    "volume": "主力合约成交量",
    "open_interest": "主力合约持仓量",
    "oi_change": "主力持仓日变化率",
    "turnover": "主力合约成交额",
    "receipt": "交易所每日注册仓单量",
    "receipt_change": "仓单日增减量",
    "receipt_chg_pct": "仓单日变化率",
    "top20_long_oi": "前 20 会员持买单总量",
    "top20_short_oi": "前 20 会员持卖单总量",
    "top20_net_oi": "前 20 会员净多空比 [-1, 1]",
    "top20_oi_conc": "前 20 会员持仓集中度",
    "top20_volume": "前 20 会员成交总量",
    "spot_price": "现货市场报价（AkShare 生意社 100ppi）",
    "spot_basis_rate": "主力期现基差率 (现货-主力)/现货（正=现货升水/贴水溢价）",
    "near_basis_rate": "近月期现基差率 (现货-近月)/现货",
    "spot_basis_chg20": "20 日现货基差率变化（基差走强动量）",
    "inventory": "99期货网大宗商品全历史周度库存（严格前向对齐）",
    "inventory_chg_pct": "库存环比变化率（去库为负、累库为正）",
    "inventory_yoy": "库存 52 周同比变化率（剔除季节性）",
    "inventory_rank_3y": "库存近 3 年滚动历史分位 [0, 1]（0=极度紧缺）",
}

AKSHARE_FIELD_UNITS = {
    "spot_price": "CNY",
    "spot_basis_rate": "fraction",
    "near_basis_rate": "fraction",
    "spot_basis_chg20": "fraction",
    "inventory": "lots_or_tons",
    "inventory_chg_pct": "fraction",
    "inventory_yoy": "fraction",
    "inventory_rank_3y": "percentile_0_1",
}


def _table_paths(config: FuturesConfig) -> dict[str, Path | None]:
    bars_dir = config.tables["bars"].parent if "bars" in config.tables else None
    excluded = (bars_dir / "excluded_ohlc.parquet") if bars_dir and (bars_dir / "excluded_ohlc.parquet").is_file() else None
    # Also detect fundamentals.parquet in the same snapshot directory even if config didn't point to it yet
    fund_path = config.fundamentals
    if fund_path is None and bars_dir and (bars_dir / "fundamentals.parquet").is_file():
        fund_path = bars_dir / "fundamentals.parquet"
    return {
        "bars": config.tables.get("bars"),
        "contracts": config.tables.get("contracts"),
        "sessions": config.tables.get("sessions"),
        "rules": config.tables.get("rules"),
        "openings": config.openings,
        "fundamentals": fund_path,
        "cash_settlements": config.cash_settlements,
        "excluded_ohlc": excluded,
    }


def _inspect_file(key: str, path: Path | None) -> dict[str, Any]:
    info: dict[str, Any] = {
        "key": key,
        "label": TABLE_LABELS.get(key, key),
        "exists": False,
        "path": str(path) if path else None,
        "size_bytes": 0,
        "rows": 0,
        "columns": [],
    }
    if path is None or not path.is_file():
        return info

    info["exists"] = True
    try:
        info["size_bytes"] = int(path.stat().st_size)
    except OSError:
        info["size_bytes"] = 0

    if path.suffix.lower() == ".parquet":
        try:
            pf = pq.ParquetFile(path)
            info["rows"] = int(pf.metadata.num_rows)
            schema = pf.schema_arrow
            info["columns"] = [{"name": field.name, "type": str(field.type)} for field in schema]
        except Exception:  # noqa: BLE001
            pass
    elif path.suffix.lower() == ".csv":
        try:
            head = pd.read_csv(path, nrows=5)
            info["columns"] = [{"name": str(c), "type": str(head[c].dtype)} for c in head.columns]
            with path.open("rb") as fh:
                info["rows"] = max(0, sum(1 for _ in fh) - 1)
        except Exception:  # noqa: BLE001
            pass
    return info


def build_data_inventory(config: FuturesConfig) -> dict[str, Any]:
    """Return full metadata inventory of tables, exchanges, sectors, fields, and config."""
    paths = _table_paths(config)
    tables = [_inspect_file(k, p) for k, p in paths.items()]
    total_size = sum(t["size_bytes"] for t in tables if t["exists"])

    bars_dir = config.tables["bars"].parent if "bars" in config.tables else None
    snapshot_meta: dict[str, Any] = {}
    if bars_dir and (bars_dir / "snapshot.json").is_file():
        try:
            snapshot_meta = json.loads((bars_dir / "snapshot.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            snapshot_meta = {}

    # Exchange & sector breakdown from contracts.parquet (fast: small table)
    exchanges_summary: list[dict[str, Any]] = []
    sectors_summary: list[dict[str, Any]] = []
    contracts_path = paths.get("contracts")
    if contracts_path and contracts_path.is_file():
        try:
            if contracts_path.suffix.lower() == ".parquet":
                cdf = pd.read_parquet(contracts_path, columns=["exchange", "product", "contract_code", "listed_on", "last_trade_date"])
            else:
                cdf = pd.read_csv(contracts_path, usecols=["exchange", "product", "contract_code", "listed_on", "last_trade_date"])
            cdf["exchange"] = cdf["exchange"].astype(str).str.upper()
            cdf["product"] = cdf["product"].astype(str).str.upper()

            for ex, grp in cdf.groupby("exchange", sort=True):
                exchanges_summary.append({
                    "exchange": ex,
                    "products": int(grp["product"].nunique()),
                    "contracts": int(grp["contract_code"].nunique()),
                    "product_list": sorted(grp["product"].unique().tolist()),
                })

            prod_to_sector = {p: sec for sec, syms in SECTORS.items() for p in syms.split()}
            cdf["sector"] = cdf["product"].map(lambda p: prod_to_sector.get(p, "其他"))
            for sec in [*SECTORS.keys(), "其他"]:
                grp = cdf.loc[cdf["sector"] == sec]
                if grp.empty:
                    continue
                sectors_summary.append({
                    "sector": sec,
                    "products": int(grp["product"].nunique()),
                    "contracts": int(grp["contract_code"].nunique()),
                    "product_list": sorted(grp["product"].unique().tolist()),
                })

            if not snapshot_meta.get("products"):
                snapshot_meta["products"] = int(cdf.groupby(["exchange", "product"]).ngroups)
            if not snapshot_meta.get("contracts"):
                snapshot_meta["contracts"] = int(cdf.groupby(["exchange", "contract_code"]).ngroups)
        except Exception:  # noqa: BLE001
            pass

    # Detect synced fundamental fields (if fundamentals.parquet exists)
    synced_fund_fields: set[str] = set()
    fund_field_counts: dict[str, int] = {}
    fund_path = paths.get("fundamentals")
    if fund_path and fund_path.is_file():
        try:
            fdf = (
                pd.read_parquet(fund_path, columns=["field"])
                if fund_path.suffix.lower() == ".parquet"
                else pd.read_csv(fund_path, usecols=["field"])
            )
            vc = fdf["field"].astype(str).value_counts()
            synced_fund_fields = set(vc.index.tolist())
            fund_field_counts = {str(k): int(v) for k, v in vc.items()}
        except Exception:  # noqa: BLE001
            pass

    field_groups: list[dict[str, Any]] = []
    for cat_key, cat_label, names in FIELD_CATEGORIES:
        field_groups.append({
            "key": cat_key,
            "label": cat_label,
            "items": [
                {
                    "name": f"${n}",
                    "unit": FIELD_UNITS.get(n, ""),
                    "description": FIELD_DESC_ZH.get(n, ""),
                    "available": True,
                }
                for n in names if n in FIELD_UNITS
            ],
        })

    # Fundamentals groups: split cleanly into AkShare, GM, and user External custom fields
    ak_names = list(AKSHARE_FIELD_UNITS.keys())
    gm_names = list(FUNDAMENTAL_FIELD_UNITS.keys())
    known_fund = set(ak_names) | set(gm_names)
    ext_names = sorted(synced_fund_fields - known_fund)

    field_groups.append({
        "key": "akshare_fundamentals",
        "label": "AkShare 基本面（99期货全历史库存 + 生意社现货与基差）",
        "items": [
            {
                "name": f"${n}",
                "unit": AKSHARE_FIELD_UNITS.get(n, ""),
                "description": FIELD_DESC_ZH.get(n, ""),
                "available": n in synced_fund_fields,
                "rows": fund_field_counts.get(n, 0),
            }
            for n in ak_names
        ],
    })
    field_groups.append({
        "key": "gm_fundamentals",
        "label": "掘金基本面（交易所注册仓单 / 会员持仓）",
        "items": [
            {
                "name": f"${n}",
                "unit": FUNDAMENTAL_FIELD_UNITS.get(n, ""),
                "description": FIELD_DESC_ZH.get(n, ""),
                "available": n in synced_fund_fields,
                "rows": fund_field_counts.get(n, 0),
            }
            for n in gm_names
        ],
    })
    if ext_names:
        field_groups.append({
            "key": "external_fundamentals",
            "label": "外部导入自定义基本面（Wind / 钢联 / CSV / Parquet）",
            "items": [
                {
                    "name": f"${n}",
                    "unit": "external",
                    "description": FIELD_DESC_ZH.get(n, "外部导入点时基本面字段"),
                    "available": True,
                    "rows": fund_field_counts.get(n, 0),
                }
                for n in ext_names
            ],
        })

    fund_summary_meta: dict[str, Any] = {}
    if bars_dir and (bars_dir / "fundamentals_summary.json").is_file():
        try:
            fund_summary_meta = json.loads((bars_dir / "fundamentals_summary.json").read_text(encoding="utf-8"))
        except Exception:
            fund_summary_meta = {}

    return {
        "snapshot_dir": str(bars_dir) if bars_dir else "",
        "total_size_bytes": total_size,
        "snapshot": snapshot_meta,
        "tables": tables,
        "exchanges": exchanges_summary,
        "sectors": sectors_summary,
        "field_groups": field_groups,
        "fundamentals_ready": bool(synced_fund_fields),
        "fundamentals_sources": fund_summary_meta.get("sources") or [],
        "fundamentals_updated_at": fund_summary_meta.get("updated_at"),
        "config_details": {
            "formal": bool(config.formal),
            "warmup_start": str(config.formal.warmup_start) if config.formal else None,
            "start_date": str(config.start_date) if config.start_date else None,
            "train_end": str(config.train_end) if config.train_end else None,
            "validation_end": str(config.validation_end) if config.validation_end else None,
            "test_end": str(config.test_end) if config.test_end else None,
            "decision_time": str(config.decision_time),
            "execution_session": config.execution_session,
            "label_horizon_days": config.label_horizon_days,
            "label_vol_standardized": bool(getattr(config, "label_vol_standardized", False)),
            "max_gross_leverage": config.max_gross_leverage,
            "max_margin_fraction": config.max_margin_fraction,
            "commission_ratio": config.gm.commission_ratio,
            "slippage_ratio": config.gm.slippage_ratio,
            "training_model": config.training.model,
            "validation_block_days": config.training.validation_block_days,
            "min_history_days": config.universe.min_history_days,
            "roll_before_days": config.universe.roll_before_days,
            "roll_oi_ratio": config.universe.roll_open_interest_ratio,
            "baseline_expressions": dict(config.factors.expressions),
        },
    }


def preview_table_rows(
    config: FuturesConfig,
    table_key: str,
    *,
    limit: int = 30,
    offset: int = 0,
    search: str = "",
) -> dict[str, Any]:
    """Return paginated, optionally filtered sample rows from one snapshot data table."""
    paths = _table_paths(config)
    if table_key not in paths:
        raise ValueError(f"未知的数据表：{table_key}")
    path = paths[table_key]
    if path is None or not path.is_file():
        raise FileNotFoundError(f"数据表不存在：{table_key}")

    limit = max(1, min(100, int(limit)))
    offset = max(0, int(offset))
    q = (search or "").strip().lower()

    if path.suffix.lower() == ".parquet":
        pf = pq.ParquetFile(path)
        total_rows = int(pf.metadata.num_rows)
        if not q:
            # Fast path: only read the row groups needed for [offset, offset + limit)
            collected: list[pd.DataFrame] = []
            seen = 0
            need_end = offset + limit
            for rg in range(pf.num_row_groups):
                rg_rows = int(pf.metadata.row_group(rg).num_rows)
                if seen + rg_rows <= offset:
                    seen += rg_rows
                    continue
                tbl = pf.read_row_group(rg).to_pandas()
                start_in_rg = max(0, offset - seen)
                end_in_rg = min(rg_rows, need_end - seen)
                collected.append(tbl.iloc[start_in_rg:end_in_rg])
                seen += rg_rows
                if seen >= need_end:
                    break
            df_slice = pd.concat(collected, ignore_index=True) if collected else pd.DataFrame(columns=pf.schema_arrow.names)
            filtered_rows = total_rows
        else:
            # Search across key text columns first to stay fast on large tables
            df_all = pd.read_parquet(path)
            text_cols = [c for c in ("exchange", "product", "contract_code", "field", "trade_date", "status", "source") if c in df_all.columns]
            if not text_cols:
                text_cols = list(df_all.columns[:6])
            mask = pd.Series(False, index=df_all.index)
            for col in text_cols:
                mask |= df_all[col].astype(str).str.lower().str.contains(q, regex=False, na=False)
            matched = df_all.loc[mask]
            filtered_rows = int(len(matched))
            df_slice = matched.iloc[offset:offset + limit]
    else:
        df_all = pd.read_csv(path)
        total_rows = int(len(df_all))
        if q:
            mask = pd.Series(False, index=df_all.index)
            for col in df_all.columns[:8]:
                mask |= df_all[col].astype(str).str.lower().str.contains(q, regex=False, na=False)
            matched = df_all.loc[mask]
            filtered_rows = int(len(matched))
            df_slice = matched.iloc[offset:offset + limit]
        else:
            filtered_rows = total_rows
            df_slice = df_all.iloc[offset:offset + limit]

    # Convert values to JSON-safe primitives
    records: list[dict[str, Any]] = []
    for row in df_slice.to_dict(orient="records"):
        clean: dict[str, Any] = {}
        for k, v in row.items():
            if pd.isna(v):
                clean[k] = None
            elif hasattr(v, "isoformat"):
                clean[k] = v.isoformat()
            elif isinstance(v, (int, float, bool, str)):
                clean[k] = v
            else:
                clean[k] = str(v)
        records.append(clean)

    return {
        "table": table_key,
        "label": TABLE_LABELS.get(table_key, table_key),
        "total_rows": total_rows,
        "filtered_rows": filtered_rows,
        "offset": offset,
        "limit": limit,
        "columns": list(df_slice.columns),
        "rows": records,
    }
