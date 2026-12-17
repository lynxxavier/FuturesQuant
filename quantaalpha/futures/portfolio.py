"""Convert futures scores into risk-constrained contract targets and order intents."""

import math
from collections import defaultdict
from dataclasses import dataclass, field

import pandas as pd

from quantaalpha.futures.config import FuturesConfig


@dataclass(frozen=True)
class AccountSnapshot:
    equity: float
    available_cash: float
    positions: dict[str, int] = field(default_factory=dict)


@dataclass
class PortfolioResult:
    targets: pd.DataFrame
    orders: pd.DataFrame
    budgets: pd.DataFrame


@dataclass
class _Bundle:
    score: object
    legs: list
    gross_per_unit: float
    net_per_unit: float
    margin_per_unit: float
    requested_notional: float
    units: int
    reasons: list[str]


TARGET_COLUMNS = (
    "trade_date", "instrument", "product_id", "group", "score", "contract_id", "target_lots",
    "prior_lots", "reference_price", "requested_notional", "target_notional", "estimated_margin",
    "target_units", "reason", "execute_at",
)
ORDER_COLUMNS = (
    "trade_date", "decision_at", "execution_trade_date", "execution_session", "execute_at",
    "instrument", "product_id", "contract_id", "sequence", "action", "side", "lots", "delta_lots",
    "prior_lots", "target_lots", "reference_price", "estimated_notional",
)


def _signals(scores, settings):
    ordered = sorted(
        (row for row in scores if row.eligible and pd.notna(row.score) and math.isfinite(row.score)),
        key=lambda row: (-row.score, row.instrument),
    )
    if not ordered:
        return {}, "no_scores"
    if len({row.product_id for row in ordered}) != len(ordered):
        raise ValueError("Each product must have at most one score per portfolio decision")
    if settings.strategy == "cross_sectional":
        if settings.tail_fraction == 0 or len(ordered) < 2 or ordered[0].score == ordered[-1].score:
            return {}, "indistinguishable_cross_section"
        count = min(len(ordered) // 2, math.ceil(len(ordered) * settings.tail_fraction))
        picks = [(row, 1) for row in ordered[:count]] + [(row, -1) for row in ordered[-count:]]
    else:
        picks = [(row, 1 if row.score > 0 else -1) for row in ordered if abs(row.score) > settings.min_score]
    return {row.instrument: sign for row, sign in picks}, "selected" if picks else "below_signal_threshold"


def _reference_notional(quote):
    if quote is None or not all(math.isfinite(value) for value in (quote.settlement, quote.multiplier)):
        return None
    if quote.settlement == 0 or quote.multiplier <= 0:
        return None
    return abs(quote.settlement) * quote.multiplier


def _bundle(row, sign, contracts, budget, equity, config):
    opts = config.portfolio
    specifications = [(row.leg_a, sign)]
    if opts.strategy == "calendar_spread":
        specifications = [(row.leg_a, sign * opts.near_lots), (row.leg_b, -sign * opts.far_lots)]
    legs = []
    for contract_id, quantity in specifications:
        quote = contracts.get(contract_id)
        value = _reference_notional(quote)
        if (value is None or not quote.eligible or quote.product_id != row.product_id
                or not math.isfinite(quote.margin_rate) or quote.margin_rate <= 0):
            return _Bundle(row, [], 0, 0, 0, budget, 0, ["missing_eligible_reference"])
        legs.append((quote, quantity, value))
    if len({leg.contract_id for leg, _, _ in legs}) != len(legs):
        raise ValueError("A spread must use distinct futures contracts")
    gross = sum(abs(quantity) * value for _, quantity, value in legs)
    net = sum(quantity * value for _, quantity, value in legs)
    margin = sum(abs(quantity) * value * quote.margin_rate for quote, quantity, value in legs)
    product_budget = equity * opts.max_product_fraction
    reasons = ["product_limit"] if budget > product_budget else []
    units = math.floor(min(product_budget, budget) / gross)
    for quote, quantity, _ in legs:
        if pd.notna(quote.position_limit):
            cap = math.floor(quote.position_limit / abs(quantity))
            if cap < units:
                units = cap
                reasons.append("contract_position_limit")
    if units == 0 and not reasons:
        reasons.append("below_one_unit")
    return _Bundle(row, legs, gross, net, margin, budget, units, reasons)


def _scale(bundles, ratio, reason):
    if ratio >= 1:
        return
    for bundle in bundles:
        reduced = math.floor(bundle.units * ratio)
        if reduced < bundle.units:
            bundle.units = reduced
            bundle.reasons.append(reason)


def _opens(position, target):
    if target == 0:
        return 0
    if position * target > 0:
        return max(abs(target) - abs(position), 0)
    return abs(target)


def _opening_margin(bundles, positions):
    return sum(
        _opens(positions.get(quote.contract_id, 0), bundle.units * quantity) * value * quote.margin_rate
        for bundle in bundles for quote, quantity, value in bundle.legs
    )


def _apply_budget(bundles, account, config):
    groups = defaultdict(list)
    for bundle in bundles:
        groups[bundle.score.group].append(bundle)
    for group in groups.values():
        gross = sum(bundle.units * bundle.gross_per_unit for bundle in group)
        if gross:
            _scale(group, account.equity * config.portfolio.max_group_fraction / gross, "group_limit")
    margin = sum(bundle.units * bundle.margin_per_unit for bundle in bundles)
    if margin:
        _scale(bundles, account.equity * config.max_margin_fraction / margin, "margin_limit")
    opening_margin = _opening_margin(bundles, account.positions)
    if opening_margin:
        _scale(bundles, account.available_cash / opening_margin, "available_cash_limit")

    net_limit = account.equity * config.portfolio.max_net_fraction
    weakest_first = sorted(bundles, key=lambda bundle: (abs(bundle.score.score), bundle.score.instrument))
    net = sum(bundle.units * bundle.net_per_unit for bundle in bundles)
    while abs(net) > net_limit + 1e-9:
        candidate = next(
            (bundle for bundle in weakest_first if bundle.units and bundle.net_per_unit * net > 0), None
        )
        if candidate is None:
            break
        reduction = min(candidate.units, math.ceil((abs(net) - net_limit) / abs(candidate.net_per_unit)))
        candidate.units -= reduction
        candidate.reasons.append("net_exposure_limit")
        net -= reduction * candidate.net_per_unit


def _order_deltas(position, target):
    if position and position * target <= 0:
        yield "close", -position
        position = 0
    remaining = target - position
    if remaining:
        yield ("close" if abs(target) < abs(position) else "open"), remaining


def _validate_account(account):
    if not math.isfinite(account.equity) or account.equity <= 0:
        raise ValueError("Account equity must be positive and finite")
    if not math.isfinite(account.available_cash) or account.available_cash < 0:
        raise ValueError("Available cash must be nonnegative and finite")
    if any(type(value) is not int for value in account.positions.values()):
        raise ValueError("Positions must be signed integer lots")


def _day_plan(rows, contracts, config, account):
    _validate_account(account)
    signals, selection = _signals(rows, config.portfolio)
    gross_budget = account.equity * config.max_gross_leverage
    per_signal = gross_budget / len(signals) if signals else 0
    bundles = [
        _bundle(row, signals[row.instrument], contracts, per_signal, account.equity, config)
        for row in rows if row.instrument in signals
    ]
    _apply_budget(bundles, account, config)
    decision = rows[0]
    targets, desired, owners = [], {}, {}
    for bundle in bundles:
        if not bundle.legs:
            targets.append({
                "trade_date": decision.trade_date, "instrument": bundle.score.instrument,
                "product_id": bundle.score.product_id, "group": bundle.score.group, "score": bundle.score.score,
                "contract_id": bundle.score.leg_a, "target_lots": 0, "requested_notional": bundle.requested_notional,
                "prior_lots": account.positions.get(bundle.score.leg_a, 0),
                "target_notional": 0, "estimated_margin": 0, "target_units": 0, "reason": bundle.reasons[0],
                "execute_at": bundle.score.effective_at,
            })
        for quote, quantity, value in bundle.legs:
            lots = bundle.units * quantity
            desired[quote.contract_id] = lots
            owners[quote.contract_id] = bundle.score.instrument
            targets.append({
                "trade_date": decision.trade_date, "instrument": bundle.score.instrument,
                "product_id": bundle.score.product_id, "group": bundle.score.group, "score": bundle.score.score,
                "contract_id": quote.contract_id, "target_lots": lots, "reference_price": quote.settlement,
                "prior_lots": account.positions.get(quote.contract_id, 0),
                "requested_notional": bundle.requested_notional * abs(quantity) * value / bundle.gross_per_unit,
                "target_notional": lots * value, "estimated_margin": abs(lots) * value * quote.margin_rate,
                "target_units": bundle.units, "reason": "|".join(dict.fromkeys(bundle.reasons)) or "sized",
                "execute_at": quote.execution_at,
            })

    orders = []
    # A missing model score pauses rebalancing the supplied account snapshot.
    if selection != "no_scores":
        for contract_id in sorted(desired.keys() | account.positions.keys()):
            previous, target = account.positions.get(contract_id, 0), desired.get(contract_id, 0)
            quote = contracts.get(contract_id)
            reference = _reference_notional(quote)
            for action, delta in _order_deltas(previous, target):
                orders.append({
                    "trade_date": decision.trade_date, "decision_at": decision.decision_at, "contract_id": contract_id,
                    "execute_at": quote.execution_at if quote else None,
                    "execution_trade_date": quote.execution_trade_date if quote else None,
                    "execution_session": quote.execution_session if quote else None,
                    "instrument": owners.get(contract_id),
                    "product_id": quote.product_id if quote else None,
                    "sequence": 0 if action == "close" else 1,
                    "action": action, "side": "buy" if delta > 0 else "sell", "lots": abs(delta),
                    "delta_lots": delta, "prior_lots": previous, "target_lots": target,
                    "reference_price": quote.settlement if quote else None,
                    "estimated_notional": abs(delta) * reference if reference is not None else None,
                })

    turnover = sum(order["estimated_notional"] for order in orders) if all(
        order["estimated_notional"] is not None for order in orders
    ) else None
    budget = {
        "trade_date": decision.trade_date, "decision_at": decision.decision_at, "selection": selection,
        "equity": account.equity, "available_cash": account.available_cash,
        "gross_limit": gross_budget, "net_limit": account.equity * config.portfolio.max_net_fraction,
        "margin_limit": account.equity * config.max_margin_fraction,
        "target_gross": sum(bundle.units * bundle.gross_per_unit for bundle in bundles) if selection != "no_scores" else None,
        "target_net": sum(bundle.units * bundle.net_per_unit for bundle in bundles) if selection != "no_scores" else None,
        "target_margin": sum(bundle.units * bundle.margin_per_unit for bundle in bundles) if selection != "no_scores" else None,
        "estimated_opening_margin": _opening_margin(bundles, account.positions),
        "planned_turnover": turnover / account.equity if turnover is not None else None,
        "selected_instruments": len(signals),
    }
    return targets, sorted(orders, key=lambda row: (row["sequence"], row["contract_id"])), budget


def plan_portfolios(
    predictions: pd.DataFrame, candidates: pd.DataFrame, config: FuturesConfig,
    accounts: dict | None = None,
) -> PortfolioResult:
    """Size each decision from a supplied account snapshot or a standalone fixed-capital budget."""
    targets, orders, budgets = [], [], []
    quotes = candidates.groupby("trade_date")
    default_account = AccountSnapshot(config.portfolio.initial_equity, config.portfolio.initial_equity)
    for day, scores in predictions.groupby("trade_date", sort=True):
        if accounts is not None and day not in accounts:
            raise ValueError(f"Account snapshot missing for {day}")
        account = default_account if accounts is None else accounts[day]
        rows = list(scores.itertuples(index=False))
        contracts = {
            row.contract_id: row for row in quotes.get_group(day).itertuples(index=False)
        } if day in quotes.groups else {}
        target, order, budget = _day_plan(rows, contracts, config, account)
        targets.extend(target)
        orders.extend(order)
        budgets.append(budget)
    return PortfolioResult(pd.DataFrame(targets, columns=TARGET_COLUMNS),
                           pd.DataFrame(orders, columns=ORDER_COLUMNS), pd.DataFrame(budgets))
