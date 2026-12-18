"""Programmatic factor-template expansion and classic commodity futures factor family seeds.

Lets the fast worker model output concise ``template + params`` specs while Python
deterministically expands parameter combinations (with a strict cap to avoid
multiple-testing explosion) and pre-validates expression syntax before training.
"""
from __future__ import annotations

import ast
import itertools
import re
from typing import Any


CLASSIC_FACTOR_FAMILIES: list[dict[str, Any]] = [
    {
        "family": "carry_and_curve",
        "title": "期限结构与展期收益 (Carry & Curve)",
        "fields": ["$term_structure", "$curve_slope", "$curve_curvature", "$basis_momentum"],
        "idea": "贴水（正展期）做多、升水做空；可结合低波动条件、展期动量或曲线曲率过滤。",
    },
    {
        "family": "warehouse_receipt",
        "title": "库存与仓单压力 (Warehouse Receipt)",
        "fields": ["$receipt", "$receipt_change", "$receipt_chg_pct"],
        "idea": "低仓单或持续去库叠加近月贴水往往引发逼仓与正向展期溢价（需已同步掘金仓单）。",
    },
    {
        "family": "spot_basis_and_inventory",
        "title": "现货基差与去季节库存周期 (Spot Basis & Inventory)",
        "fields": ["$spot_basis_rate", "$near_basis_rate", "$spot_basis_chg20", "$inventory_rank_3y", "$inventory_yoy", "$inventory_chg_pct"],
        "idea": "高现货升水（正基差率）叠加 3 年低库存分位或库存同比去化，是商品期货最稳健的基本面多头共振结构（来自 AkShare 或外部导入）。",
    },
    {
        "family": "member_positioning_and_oi",
        "title": "持仓结构与套保压力 (OI & Member Positioning)",
        "fields": ["$total_product_oi", "$dominant_oi_share", "$oi_change", "$top20_net_oi", "$top20_oi_conc"],
        "idea": "全合约增仓配合趋势延续或套保净空头极端化；优先使用 total_product_oi 避免换月失真。",
    },
    {
        "family": "roll_adjusted_momentum_skew",
        "title": "复权趋势、波动率与偏度 (Adj Momentum & Skew)",
        "fields": ["$adj_close", "$adj_settlement", "$return", "$days_to_expiry"],
        "idea": "使用换月复权价 $adj_close 构造中短期动量、波动率调节动量或负偏度风险溢价，杜绝换月跳空。",
    },
    {
        "family": "industrial_chain_margin",
        "title": "跨品种产业链利润 (Chain Margin)",
        "fields": ["$chain_margin"],
        "idea": "钢厂利润（RB-I-J）、豆类压榨（M+Y-B）、PTA/PX、MTO 利润极端偏离后的均值回归与传导。",
    },
    {
        "family": "conditional_and_sector",
        "title": "行业中性化与分板块条件交互 (Sector Neutral & Conditioning)",
        "fields": [
            "GROUP_ZSCORE", "GROUP_DEMEAN", "GROUP_RANK", "RANK",
            "$spot_basis_rate", "$inventory_rank_3y", "$term_structure", "$chain_margin", "$oi_change",
            "$is_ferrous", "$is_energy_chem", "$is_agri", "$is_nonferrous",
        ],
        "idea": "优先使用行业内标准化 GROUP_ZSCORE / GROUP_DEMEAN / GROUP_RANK（按真实行业板块分组）去除板块间量纲与 Beta 污染；或用行业哑变量（如 $is_ferrous / $is_agri）做分行业条件化交互。",
    },
]

_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z][A-Za-z0-9_]*)\}")
_FIELD_RE = re.compile(r"\$([A-Za-z][A-Za-z0-9_]*)")


def filter_classic_families(available_fields: dict[str, Any] | set[str] | list[str]) -> list[dict[str, Any]]:
    """Filter classic futures factor families to ONLY fields actually present in ``available_fields``.

    Prevents the strong model or worker from proposing unavailable fields (e.g. ``$receipt`` or
    ``$top20_net_oi`` before fundamentals have been synced) and wasting round capacity.
    """
    avail = {str(k).lstrip("$") for k in available_fields}
    filtered: list[dict[str, Any]] = []
    for fam in CLASSIC_FACTOR_FAMILIES:
        kept_fields: list[str] = []
        has_data_field = False
        for token in fam["fields"]:
            if token.startswith("$"):
                if token[1:] in avail:
                    kept_fields.append(token)
                    has_data_field = True
            else:
                kept_fields.append(token)
        if has_data_field:
            filtered.append({**fam, "fields": kept_fields})
    return filtered


def is_valid_expression_syntax(expression: str) -> bool:
    """Fast AST syntax pre-check before sending a candidate to factor computation."""
    if not isinstance(expression, str) or not 0 < len(expression.strip()) <= 1024:
        return False
    if "{" in expression or "}" in expression:
        return False
    try:
        ast.parse(_FIELD_RE.sub(r"field__\1", expression), mode="eval")
        return True
    except SyntaxError:
        return False


def expand_template_candidate(
    candidate: dict[str, Any],
    *,
    max_expansions: int = 4,
) -> list[dict[str, Any]]:
    """Expand a ``template + params`` candidate into up to ``max_expansions`` concrete proposals.

    Direct ``{"name": ..., "expressions": {...}}`` candidates are returned untouched (as a 1-element list).
    """
    if not isinstance(candidate, dict):
        return [candidate]

    template = candidate.get("template")
    params = candidate.get("params")
    if template is None:
        return [candidate]

    base_name = str(candidate.get("name") or "template_candidate").strip() or "template_candidate"

    # Accept either a single expression string or a mapping of {factor_name: template_expr}
    if isinstance(template, str):
        template_map = {base_name: template}
    elif isinstance(template, dict) and template:
        template_map = {str(k).strip(): str(v).strip() for k, v in template.items() if str(k).strip() and str(v).strip()}
    else:
        return []

    if not isinstance(params, dict) or not params:
        # No grid parameters — treat as single concrete candidate
        return [{"name": base_name, "expressions": template_map}]

    # Normalize param value lists (cap each axis to keep combinations tight)
    keys: list[str] = []
    value_lists: list[list[Any]] = []
    for k, v in params.items():
        if isinstance(v, (list, tuple)) and v:
            keys.append(str(k))
            value_lists.append(list(v)[:4])
        elif isinstance(v, (int, float, str)):
            keys.append(str(k))
            value_lists.append([v])

    if not keys:
        return [{"name": base_name, "expressions": template_map}]

    expanded: list[dict[str, Any]] = []
    cap = max(1, int(max_expansions))
    for combo in itertools.product(*value_lists):
        if len(expanded) >= cap:
            break
        binding = dict(zip(keys, combo))
        suffix = "_".join(f"{k}{binding[k]}" for k in keys)
        expressions: dict[str, str] = {}
        ok = True
        for fname, tmpl in template_map.items():
            try:
                filled = _PLACEHOLDER_RE.sub(lambda m: str(binding[m.group(1)]), tmpl)
            except KeyError:
                ok = False
                break
            if not is_valid_expression_syntax(filled):
                ok = False
                break
            expressions[fname] = filled
        if ok and expressions:
            expanded.append({
                "name": f"{base_name}_{suffix}",
                "expressions": expressions,
            })
    return expanded


def expand_proposals(
    raw_proposals: list[dict[str, Any]],
    *,
    max_total: int,
    max_per_template: int = 4,
) -> list[dict[str, Any]]:
    """Expand mixed direct and template proposals while enforcing a hard total cap."""
    out: list[dict[str, Any]] = []
    for item in raw_proposals:
        if len(out) >= max_total:
            break
        remaining = max_total - len(out)
        for concrete in expand_template_candidate(item, max_expansions=min(max_per_template, remaining)):
            out.append(concrete)
            if len(out) >= max_total:
                break
    return out
