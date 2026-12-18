"""Industry sector taxonomy, universe filtering helpers, and domain profiles for China futures."""
from __future__ import annotations

from typing import Iterable


SECTORS: dict[str, str] = {
    "黑色系": "RB HC SS WR I J JM SF SM ZC FG SA",
    "有色金属": "CU AL ZN PB NI SN BC AO AD SI LC LI PS",
    "贵金属": "AU AG PT PD",
    "能源化工": "SC FU BU RU NR LU SP BR EC L V PP EB EG PG BZ FB BB TA MA PF PX SH PR UR PL OP",
    "农产品": "A B C CS M Y P JD LH RR LG CF SR OI RM RS AP CJ PK WH PM RI JR LR CY RO ER WS WT SO",
    "股指期货": "IF IH IC IM",
    "国债期货": "T TF TS TL",
}

COMMODITY_SECTORS: tuple[str, ...] = ("黑色系", "有色金属", "贵金属", "能源化工", "农产品")
FINANCIAL_SECTORS: tuple[str, ...] = ("股指期货", "国债期货")

PRODUCT_TO_SECTOR: dict[str, str] = {
    product: sector
    for sector, symbols in SECTORS.items()
    for product in symbols.split()
}

SECTOR_ALIAS_GROUPS: dict[str, tuple[str, ...]] = {
    "all": (),
    "全市场": (),
    "commodity": COMMODITY_SECTORS,
    "commodities": COMMODITY_SECTORS,
    "全商品": COMMODITY_SECTORS,
    "商品全市场": COMMODITY_SECTORS,
    "financial": FINANCIAL_SECTORS,
    "金融期货": FINANCIAL_SECTORS,
}

SECTOR_PROFILES: dict[str, dict[str, object]] = {
    "黑色系": {
        "key": "ferrous",
        "indicator": "$is_ferrous",
        "mode": "sector_neutral_or_chain",
        "drivers": "地产基建预期、高炉钢厂盘面利润（RB-I-J）、炉料与成材库存传导及现货深贴水修复",
        "recommended_fields": ["$chain_margin", "$spot_basis_rate", "$inventory_rank_3y", "$inventory_chg_pct", "$term_structure", "$total_product_oi"],
    },
    "能源化工": {
        "key": "energy_chem",
        "indicator": "$is_energy_chem",
        "mode": "cross_sectional",
        "drivers": "上游原油/煤炭成本传导、化工加工费（PTA/PX/MTO）、装置开工检修与库存周期",
        "recommended_fields": ["$spot_basis_rate", "$inventory_rank_3y", "$curve_slope", "$chain_margin", "$basis_momentum", "$total_product_oi"],
    },
    "农产品": {
        "key": "agri",
        "indicator": "$is_agri",
        "mode": "cross_sectional",
        "drivers": "强季节性供需与天气周期、大豆压榨利润（M+Y-B）、3年库存分位与期现基差收敛",
        "recommended_fields": ["$spot_basis_rate", "$inventory_yoy", "$inventory_rank_3y", "$chain_margin", "$term_structure", "$adj_close"],
    },
    "有色金属": {
        "key": "nonferrous",
        "indicator": "$is_nonferrous",
        "mode": "sector_neutral_or_macro",
        "drivers": "全球制造业周期与美元流动性、海内外显性库存紧缺度与期限结构贴水溢价",
        "recommended_fields": ["$inventory_rank_3y", "$inventory_chg_pct", "$spot_basis_rate", "$curve_slope", "$adj_close", "$total_product_oi"],
    },
    "贵金属": {
        "key": "precious",
        "indicator": "$is_precious",
        "mode": "time_series_only",
        "drivers": "实际利率、美元信用与避险周期；活跃品种仅 2~4 个，不宜单独做组内横截面，建议并入全商品池或走时序信号",
        "recommended_fields": ["$adj_close", "$return", "$total_product_oi", "$dominant_oi_share"],
    },
    "股指期货": {
        "key": "equity_index",
        "indicator": "$is_financial",
        "mode": "financial_isolated",
        "drivers": "A股权益风格轮动与基差贴水，建议与商品池隔离单独研究",
        "recommended_fields": ["$term_structure", "$adj_close", "$return", "$total_product_oi"],
    },
    "国债期货": {
        "key": "treasury",
        "indicator": "$is_financial",
        "mode": "financial_isolated",
        "drivers": "无风险利率期限结构与宏观流动性，建议与商品池隔离单独研究",
        "recommended_fields": ["$curve_slope", "$adj_close", "$return", "$total_product_oi"],
    },
}


def resolve_sector_selection(sectors: str | Iterable[str] | None) -> tuple[str, ...]:
    """Resolve sector names or aliases ('commodity', 'financial', 'all') to canonical sector names.

    Returns an empty tuple when representing the unrestricted full market.
    """
    if not sectors:
        return ()
    if isinstance(sectors, str):
        items = [part.strip() for part in sectors.split(",") if part.strip()]
    else:
        items = [str(part).strip() for part in sectors if str(part).strip()]
    resolved: list[str] = []
    for item in items:
        low = item.lower()
        if low in ("all", "全市场"):
            return ()
        if low in SECTOR_ALIAS_GROUPS:
            for sec in SECTOR_ALIAS_GROUPS[low]:
                if sec not in resolved:
                    resolved.append(sec)
        elif item in SECTORS:
            if item not in resolved:
                resolved.append(item)
        else:
            valid = ", ".join([*SECTORS.keys(), "commodity", "financial", "all"])
            raise ValueError(f"未知行业板块: {item}（可选：{valid}）")
    return tuple(resolved)


def sector_product_set(sectors: str | Iterable[str] | None) -> set[str] | None:
    """Return uppercase product codes allowed by ``sectors``, or None for full market."""
    canonical = resolve_sector_selection(sectors)
    if not canonical:
        return None
    return {p for sec in canonical for p in SECTORS[sec].split()}
