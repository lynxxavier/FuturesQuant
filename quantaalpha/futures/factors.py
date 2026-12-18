"""Point-in-time fields and expression evaluation for futures research."""

import ast
import math
import operator
import re
from dataclasses import dataclass

import numpy as np
import pandas as pd

from quantaalpha.factors.panel_ops import cross_section_demean, cross_section_rank, cross_section_zscore, instrument_lag
from quantaalpha.futures.config import FuturesConfig
from quantaalpha.futures.sectors import FINANCIAL_SECTORS, PRODUCT_TO_SECTOR
from quantaalpha.futures.universe import UniverseResult


FIELD_UNITS = {
    "return": "return fraction",
    "settlement": "quoted price",
    "open": "quoted price", "high": "quoted price", "low": "quoted price",
    "close": "quoted price",
    "adj_close": "roll-adjusted continuous index",
    "adj_open": "roll-adjusted continuous index",
    "adj_high": "roll-adjusted continuous index",
    "adj_low": "roll-adjusted continuous index",
    "adj_settlement": "roll-adjusted continuous index",
    "is_roll_day": "roll-day indicator (0 or 1)",
    "open_interest": "lots",
    "oi_change": "change fraction",
    "volume": "lots",
    "turnover": "CNY",
    "total_product_oi": "total product open interest across all contracts (lots)",
    "total_product_volume": "total product volume across all contracts (lots)",
    "dominant_oi_share": "dominant contract share of total product OI",
    "near_settlement": "quoted price",
    "far_settlement": "quoted price",
    "term_structure": "annualized near-versus-far fraction",
    "curve_slope": "annualized full-curve log slope",
    "curve_curvature": "term-structure butterfly curvature",
    "days_to_expiry": "calendar days until target contract last trade date",
    "basis_momentum": "20-day change in annualized term structure",
    "chain_margin": "industrial chain virtual margin ratio",
    "is_ferrous": "sector indicator: 1 for ferrous metals (黑色系), else 0",
    "is_energy_chem": "sector indicator: 1 for energy & chemicals (能源化工), else 0",
    "is_agri": "sector indicator: 1 for agriculture (农产品), else 0",
    "is_nonferrous": "sector indicator: 1 for nonferrous metals (有色金属), else 0",
    "is_precious": "sector indicator: 1 for precious metals (贵金属), else 0",
    "is_financial": "sector indicator: 1 for financial futures (股指/国债), else 0",
}

_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_ROLLING = (
    "TS_SUM", "TS_MEAN", "TS_STD", "TS_MAX", "TS_MIN", "TS_MEDIAN", "TS_VAR", "TS_MAD", "TS_RANK",
    "TS_SKEW", "TS_KURT", "TS_ZSCORE", "TS_ARGMAX", "TS_ARGMIN", "TS_PCTCHANGE", "EMA", "WMA", "DECAYLINEAR",
)
_UNARY = ("ABS", "SIGN", "SQRT", "EXP", "FLOOR")
OPERATORS = (
    *_ROLLING, *_UNARY, "DELAY", "DELTA", "RANK", "GROUP_RANK", "GROUP_ZSCORE", "GROUP_DEMEAN",
    "LOG", "TS_CORR", "TS_COVARIANCE",
)


@dataclass
class FactorPanel:
    samples: pd.DataFrame
    fields: pd.DataFrame
    values: pd.DataFrame
    coverage: pd.DataFrame
    field_units: dict[str, str]

    def between(self, first, last):
        dates = self.samples["trade_date"]
        keep = dates.le(last) if last is not None else dates.notna()
        if first is not None:
            keep &= dates.ge(first)
        samples, fields, values = self.samples.loc[keep], self.fields.loc[keep], self.values.loc[keep]
        return FactorPanel(samples, fields, values, _coverage(samples, values), self.field_units)


def _quotes(book, rows, column):
    index = pd.MultiIndex.from_arrays([rows["trade_date"], rows[column]], names=book.index.names)
    return book.reindex(index).reset_index(drop=True)


def _base_panel(result, config, grain):
    spread = grain == "contract_pair"
    if grain == "contract":
        rows = result.candidates.rename(columns={
            "execution_at": "effective_at", "execution_trade_date": "target_trade_date",
            "execution_session": "target_session", "contract_return": "continuous_return",
        }).merge(
            result.universe[["trade_date", "product_id", "near_contract", "far_contract"]],
            on=["trade_date", "product_id"], how="left", validate="many_to_one",
        )
        rows["target_contract"] = rows["contract_id"]
    else:
        rows = result.universe.copy()
    if spread:
        rows = rows.dropna(subset=["near_contract", "far_contract"]).reset_index(drop=True)
    rows["leg_a"] = rows["near_contract" if spread else "target_contract"]
    rows["leg_b"] = rows["far_contract"] if spread else None
    rows["eligible"] = rows["eligible"] if grain == "contract" else rows["leg_a"].notna()
    product_code = rows["product_id"].str.split(".").str[-1].str.upper()
    default_sector = product_code.map(PRODUCT_TO_SECTOR).fillna(rows["exchange"])
    rows["group"] = rows["product_id"].map(config.portfolio.product_groups).fillna(default_sector)
    rows["sector"] = product_code.map(PRODUCT_TO_SECTOR).fillna("其他")
    rows["instrument"] = rows["contract_id"] if grain == "contract" else rows["product_id"]
    if spread:
        rows["instrument"] += "|" + rows["leg_a"] + "|" + rows["leg_b"]

    book = result.candidates.set_index(["trade_date", "contract_id"])
    near, far = _quotes(book, rows, "near_contract"), _quotes(book, rows, "far_contract")
    leg = near if spread else _quotes(book, rows, "leg_a")
    fields = leg[["settlement", "open", "high", "low", "close", "open_interest", "oi_change", "volume", "turnover"]].copy()
    fields["return"] = rows["continuous_return"]
    fields["is_ferrous"] = (rows["sector"] == "黑色系").astype(float)
    fields["is_energy_chem"] = (rows["sector"] == "能源化工").astype(float)
    fields["is_agri"] = (rows["sector"] == "农产品").astype(float)
    fields["is_nonferrous"] = (rows["sector"] == "有色金属").astype(float)
    fields["is_precious"] = (rows["sector"] == "贵金属").astype(float)
    fields["is_financial"] = rows["sector"].isin(FINANCIAL_SECTORS).astype(float)
    if spread:
        opts = config.portfolio
        a, b = leg["multiplier"] * opts.near_lots, far["multiplier"] * opts.far_lots
        starting_value = a * leg["prior_close"].abs() + b * far["prior_close"].abs()
        fields["return"] = (
            a * (leg["close"] - leg["prior_close"]) - b * (far["close"] - far["prior_close"])
        ) / starting_value.where(starting_value.gt(0))
        fields["volume"] = pd.concat([leg["volume"], far["volume"]], axis=1).min(axis=1, skipna=False)
        fields["open_interest"] = pd.concat([leg["open_interest"], far["open_interest"]], axis=1).min(axis=1, skipna=False)
        fields["oi_change"] = (leg["oi_change"] + far["oi_change"]) / 2
        fields["turnover"] = leg["turnover"] + far["turnover"]

    days_between = (pd.to_datetime(far["last_trade_date"]) - pd.to_datetime(near["last_trade_date"])).dt.days
    fields["near_settlement"] = near["settlement"]
    fields["far_settlement"] = far["settlement"]
    fields["term_structure"] = (
        (near["settlement"] - far["settlement"]) * 365
        / near["settlement"].abs().where(near["settlement"].ne(0))
        / days_between.where(days_between.gt(0))
    )
    fields["days_to_expiry"] = (
        pd.to_datetime(leg["last_trade_date"]) - pd.to_datetime(rows["trade_date"])
    ).dt.days.astype(float)

    if "previous_target" in rows.columns and "target_contract" in rows.columns:
        is_roll = (
            rows["previous_target"].notna()
            & rows["target_contract"].notna()
            & rows["previous_target"].ne(rows["target_contract"])
        )
        fields["is_roll_day"] = is_roll.astype(float).to_numpy()
    else:
        fields["is_roll_day"] = 0.0

    # Cross-contract product aggregates & full term-structure curve (strictly same-day PIT)
    _enrich_curve_and_product_totals(result.candidates, rows, fields)

    rows["quote_unit"] = leg["quote_unit"].to_numpy()
    index = pd.MultiIndex.from_arrays([rows["trade_date"], rows["instrument"]], names=["datetime", "instrument"])
    rows.index = fields.index = index
    rows = rows.sort_index()
    fields = fields.sort_index().astype(float).replace([np.inf, -np.inf], np.nan)

    # Strictly causal roll-adjusted continuous price index (100 at first valid bar per instrument)
    _enrich_roll_adjusted_prices(fields)
    # 20-day basis momentum (Boons & Prado style)
    fields["basis_momentum"] = fields["term_structure"] - instrument_lag(fields["term_structure"], 20)
    # Cross-commodity industrial chain virtual margins (same-day settlement ratios)
    _enrich_chain_margins(rows, fields)
    return rows, fields.astype(float).replace([np.inf, -np.inf], np.nan)


def _enrich_curve_and_product_totals(candidates: pd.DataFrame, rows: pd.DataFrame, fields: pd.DataFrame) -> None:
    """Compute product-level total OI/volume, dominant OI share, curve slope and butterfly curvature."""
    if candidates.empty or rows.empty:
        for col in ("total_product_oi", "total_product_volume", "dominant_oi_share", "curve_slope", "curve_curvature"):
            fields[col] = np.nan
        return

    active = candidates[["trade_date", "product_id", "last_trade_date", "settlement", "open_interest", "volume"]].copy()
    active["oi_clean"] = active["open_interest"].fillna(0.0).clip(lower=0.0)
    active["vol_clean"] = active["volume"].fillna(0.0).clip(lower=0.0)
    totals = active.groupby(["trade_date", "product_id"], sort=False)[["oi_clean", "vol_clean"]].sum()
    key = pd.MultiIndex.from_arrays([rows["trade_date"], rows["product_id"]])
    total_oi = totals["oi_clean"].reindex(key).to_numpy(dtype=float)
    total_vol = totals["vol_clean"].reindex(key).to_numpy(dtype=float)
    fields["total_product_oi"] = np.where(total_oi > 0, total_oi, np.nan)
    fields["total_product_volume"] = np.where(total_vol > 0, total_vol, np.nan)
    dom_oi = fields["open_interest"].to_numpy(dtype=float)
    fields["dominant_oi_share"] = np.where(total_oi > 0, np.clip(dom_oi / total_oi, 0.0, 1.0), np.nan)

    # Full-curve log slope & butterfly curvature across valid contracts per (trade_date, product_id)
    valid = active.loc[active["settlement"].gt(0) & active["last_trade_date"].notna()].copy()
    if valid.empty:
        fields["curve_slope"] = fields["term_structure"]
        fields["curve_curvature"] = np.nan
        return

    valid["dte"] = (pd.to_datetime(valid["last_trade_date"]) - pd.to_datetime(valid["trade_date"])).dt.days
    valid = valid.loc[valid["dte"].gt(0)].sort_values(["trade_date", "product_id", "dte"])
    valid["log_p"] = np.log(valid["settlement"].to_numpy(dtype=float))

    slope_map: dict[tuple, float] = {}
    curv_map: dict[tuple, float] = {}
    for (td, pid), grp in valid.groupby(["trade_date", "product_id"], sort=False):
        n = len(grp)
        if n < 2:
            continue
        dtes = grp["dte"].to_numpy(dtype=float)
        logp = grp["log_p"].to_numpy(dtype=float)
        dt_span = (dtes[-1] - dtes[0]) / 365.0
        if dt_span > 0:
            # Positive slope = backwardation (near > far), aligned with term_structure sign
            slope_map[(td, pid)] = float((logp[0] - logp[-1]) / dt_span)
        if n >= 3:
            mid_idx = n // 2
            curv_map[(td, pid)] = float(2.0 * logp[mid_idx] - logp[0] - logp[-1])

    slope_series = pd.Series(slope_map, dtype=float)
    curv_series = pd.Series(curv_map, dtype=float)
    slope_vals = slope_series.reindex(key).to_numpy(dtype=float) if len(slope_series) else np.full(len(rows), np.nan)
    curv_vals = curv_series.reindex(key).to_numpy(dtype=float) if len(curv_series) else np.full(len(rows), np.nan)
    ts_fallback = fields["term_structure"].to_numpy(dtype=float)
    fields["curve_slope"] = np.where(np.isfinite(slope_vals), slope_vals, ts_fallback)
    fields["curve_curvature"] = curv_vals


def _enrich_roll_adjusted_prices(fields: pd.DataFrame) -> None:
    """Build strictly causal roll-adjusted continuous OHLC+settlement series per instrument."""
    ret = fields["return"].clip(lower=-0.95).fillna(0.0)
    # Compound factor starting at 100.0 per instrument (uses only returns up to t)
    growth = (1.0 + ret).groupby(level="instrument").cumprod()
    has_close = fields["close"].gt(0)
    adj_close = (100.0 * growth).where(has_close)
    raw_close = fields["close"].where(has_close)
    fields["adj_close"] = adj_close
    for raw_col, adj_col in (
        ("open", "adj_open"),
        ("high", "adj_high"),
        ("low", "adj_low"),
        ("settlement", "adj_settlement"),
    ):
        ratio = fields[raw_col] / raw_close
        fields[adj_col] = (adj_close * ratio).where(fields[raw_col].gt(0) & has_close)


def _enrich_chain_margins(rows: pd.DataFrame, fields: pd.DataFrame) -> None:
    """Compute strictly roll-adjusted 20-day virtual processing margin momentum across chains.

    Uses each leg's roll-adjusted ``return`` (continuous_return) rather than raw dominant
    settlement prices, completely eliminating roll-day jumps when upstream/downstream legs
    roll on different dates.
    """
    if rows.empty:
        fields["chain_margin"] = np.nan
        return
    prod_code = rows["product_id"].astype(str).str.split(".").str[-1].str.upper()
    ret_df = pd.DataFrame(
        {"trade_date": rows["trade_date"].to_numpy(), "code": prod_code.to_numpy(), "r": fields["return"].to_numpy()}
    )
    pivot = ret_df.pivot_table(index="trade_date", columns="code", values="r", aggfunc="first").sort_index()
    dates = rows["trade_date"].to_numpy()
    codes = prod_code.to_numpy()
    out = np.full(len(rows), np.nan, dtype=float)

    def _assign_spread(spread_ret: pd.Series, long_codes: tuple[str, ...], short_codes: tuple[str, ...]) -> None:
        # 20-day cumulative roll-adjusted spread return (requires at least 10 valid days)
        cum20 = spread_ret.rolling(20, min_periods=10).sum()
        aligned = cum20.reindex(dates).to_numpy(dtype=float)
        for c in long_codes:
            mask = (codes == c) & np.isfinite(aligned)
            out[mask] = aligned[mask]
        for c in short_codes:
            mask = (codes == c) & np.isfinite(aligned)
            out[mask] = -aligned[mask]

    # 1. Steel mill virtual margin change (notional-weighted continuous spread return)
    if {"RB", "I", "J"}.issubset(pivot.columns):
        steel_r = pivot["RB"] - 0.65 * pivot["I"] - 0.35 * pivot["J"]
        _assign_spread(steel_r, ("RB", "HC"), ("I", "J", "JM"))

    # 2. Soybean crush margin change
    bean_col = "B" if "B" in pivot.columns else ("A" if "A" in pivot.columns else None)
    if bean_col and {"M", "Y"}.issubset(pivot.columns):
        crush_r = 0.60 * pivot["M"] + 0.40 * pivot["Y"] - pivot[bean_col]
        _assign_spread(crush_r, ("M", "Y"), ("A", "B"))

    # 3. PTA / PX polyester chain margin change
    if {"TA", "PX"}.issubset(pivot.columns):
        pta_r = pivot["TA"] - 0.655 * pivot["PX"]
        _assign_spread(pta_r, ("TA", "PF"), ("PX",))

    # 4. Methanol-to-olefins (MTO) margin change
    if {"PP", "MA"}.issubset(pivot.columns):
        mto_r = pivot["PP"] - pivot["MA"]
        _assign_spread(mto_r, ("PP", "L"), ("MA",))

    fields["chain_margin"] = out


def _add_fundamentals(samples, fields, inputs):
    units = {}
    left = samples[["trade_date", "product_id", "decision_at"]].reset_index(drop=True)
    left["product_id"] = left["product_id"].astype(object)
    left["row"] = left.index
    left = left.sort_values("decision_at")
    for name, observations in inputs.groupby("field", sort=True):
        if name in FIELD_UNITS or name == "spot_basis":
            raise ValueError(f"Fundamentals field conflicts with a built-in field: {name}")
        right = observations[["trade_date", "product_id", "available_at", "value", "unit"]].sort_values("available_at")
        right["product_id"] = right["product_id"].astype(object)
        matches = pd.merge_asof(
            left, right,
            left_on="decision_at", right_on="available_at", by=["trade_date", "product_id"], direction="backward",
        ).sort_values("row")
        fields[name] = matches["value"].to_numpy()
        observed_units = sorted(observations["unit"].unique())
        units[name] = observed_units[0] if len(observed_units) == 1 else "product-specific units"
        if name == "spot_price":
            same_units = matches["unit"].fillna("").to_numpy() == samples["quote_unit"].fillna("").to_numpy()
            price = fields["settlement"].where(fields["settlement"].ne(0))
            fields["spot_basis"] = ((fields["spot_price"] - price) / price.abs()).where(same_units)
            units["spot_basis"] = "spot-versus-futures fraction"
    return units


def _complete_pair_days(samples, fields, universe):
    """Count each market trading day in a pair's rolling window, including unavailable days."""
    if fields.empty:
        return fields
    dates_by_product = universe.groupby("product_id")["trade_date"].agg(list)
    present = samples.groupby(level="instrument")[["trade_date", "product_id"]]
    index = []
    for instrument, rows in present:
        first, last = rows["trade_date"].min(), rows["trade_date"].max()
        dates = dates_by_product[rows["product_id"].iloc[0]]
        index.extend((day, instrument) for day in dates if first <= day <= last)
    full_index = pd.MultiIndex.from_tuples(index, names=fields.index.names).sort_values()
    return fields.reindex(full_index)


class _Evaluator:
    def __init__(self, fields, samples, min_cross_section):
        self.fields = fields
        self.eligible = samples["eligible"].reindex(fields.index, fill_value=False)
        self.groups = samples["group"].reindex(fields.index).to_numpy()
        self.min_cross_section = min_cross_section

    def _series(self, value):
        return value if isinstance(value, pd.Series) else pd.Series(value, index=self.fields.index, dtype=float)

    def evaluate(self, expression):
        if len(expression) > 1024:
            raise ValueError("Factor expression too long")
        try:
            node = ast.parse(re.sub(r"\$([A-Za-z][A-Za-z0-9_]*)", r"field__\1", expression), mode="eval").body
        except SyntaxError as err:
            raise ValueError(f"invalid expression syntax: {expression}") from err
        return self._series(self._eval(node)).replace([np.inf, -np.inf], np.nan)

    def _eval(self, node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float) and math.isfinite(node.value):
            return float(node.value)
        if isinstance(node, ast.Name):
            name = node.id.removeprefix("field__")
            if not node.id.startswith("field__") or name not in self.fields:
                raise ValueError(f"unavailable futures field: ${name}")
            return self.fields[name]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return self._eval(node.operand) if isinstance(node.op, ast.UAdd) else -self._eval(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            left, right = self._eval(node.left), self._eval(node.right)
            if isinstance(node.op, ast.Div):
                right = self._series(right)
                right = right.where(right.ne(0))
            return _BINARY[type(node.op)](left, right)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            return self._call(node.func.id, node.args)
        raise ValueError("unsupported factor expression; use registered fields, arithmetic and factor functions")

    def _call(self, name, args):
        from quantaalpha.factors.coder import function_lib

        if name in ("TS_CORR", "TS_COVARIANCE") and len(args) == 3:
            if not isinstance(args[2], ast.Constant) or type(args[2].value) is not int or not 2 <= args[2].value <= 4096:
                raise ValueError("Correlation/covariance requires an integer window between 2 and 4096")
            left, right = [self._series(self._eval(arg)) for arg in args[:2]]
            method = "corr" if name == "TS_CORR" else "cov"
            return left.groupby("instrument").transform(
                lambda x: getattr(x.rolling(args[2].value), method)(right.reindex(x.index))
            )
        if name in (*_ROLLING, "DELAY", "DELTA"):
            lower = 0 if name in ("DELAY", "DELTA") else 1
            if (len(args) != 2 or not isinstance(args[1], ast.Constant)
                    or type(args[1].value) is not int or not lower <= args[1].value <= 4096):
                raise ValueError(f"{name} requires a value and a literal integer window >= {lower}")
            series, n = self._series(self._eval(args[0])).replace([np.inf, -np.inf], np.nan), args[1].value
            if name in ("DELAY", "DELTA"):
                lag = instrument_lag(series, n)
                return lag if name == "DELAY" else series - lag
            # Original QuantaAlpha operators allow short windows. Require complete futures histories.
            valid = series.groupby("instrument").transform(lambda x: x.rolling(n).count()).eq(n)
            if name == "TS_PCTCHANGE":
                valid &= instrument_lag(series, n).notna()
            return getattr(function_lib, name)(series, n).where(valid)
        if name in ("RANK", "GROUP_RANK", "GROUP_ZSCORE", "GROUP_DEMEAN", *_UNARY, "LOG") and len(args) == 1:
            series = self._series(self._eval(args[0])).replace([np.inf, -np.inf], np.nan)
            if name in _UNARY:
                return getattr(function_lib, name)(series)
            if name == "LOG":
                return np.log(series.where(series.gt(0)))
            if name == "GROUP_ZSCORE":
                return cross_section_zscore(series.where(self.eligible), ["datetime", self.groups], max(2, self.min_cross_section))
            if name == "GROUP_DEMEAN":
                return cross_section_demean(series.where(self.eligible), ["datetime", self.groups], max(2, self.min_cross_section))
            by = ["datetime", self.groups] if name == "GROUP_RANK" else "datetime"
            return cross_section_rank(series.where(self.eligible), by, self.min_cross_section)
        raise ValueError(f"unsupported factor function or argument count: {name}")


def _coverage(samples, scores):
    return pd.DataFrame({
        "factor": scores.columns,
        "eligible_rows": int(samples["eligible"].sum()),
        "valid_rows": scores.notna().sum().to_numpy(),
    })


def build_factors(
    result: UniverseResult, config: FuturesConfig, *, grain: str | None = None, fundamentals: pd.DataFrame | None = None,
) -> FactorPanel:
    grain = grain or ("contract_pair" if config.portfolio.strategy == "calendar_spread" else "product")
    if grain not in ("product", "contract", "contract_pair"):
        raise ValueError("Factor grain must be product, contract or contract_pair")
    samples, fields = _base_panel(result, config, grain)
    units = dict(FIELD_UNITS)
    if fundamentals is not None:
        units.update(_add_fundamentals(samples, fields, fundamentals))
    window_fields = fields
    if grain == "contract_pair":
        window_fields = _complete_pair_days(samples, fields, result.universe)
    evaluator = _Evaluator(window_fields, samples, config.factors.min_cross_section)
    values = {}
    for name, expression in config.factors.expressions.items():
        try:
            values[name] = evaluator.evaluate(expression).reindex(samples.index).where(samples["eligible"])
        except ValueError as err:
            raise ValueError(f"factor {name}: {err}") from err
    scores = pd.DataFrame(values, index=samples.index, dtype=float)
    samples["factor_count"] = scores.notna().sum(axis=1)
    samples["factor_valid"] = samples["eligible"] & samples["factor_count"].ge(config.factors.min_valid_factors)
    return FactorPanel(samples, fields, scores, _coverage(samples, scores), units)
