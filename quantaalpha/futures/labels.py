"""Build opening-to-opening futures targets from dated, real-contract price observations."""

import math
from collections import defaultdict
from dataclasses import dataclass

import pandas as pd

from quantaalpha.futures.config import FuturesConfig
from quantaalpha.futures.factors import FactorPanel
from quantaalpha.futures.market_data import MarketData
from quantaalpha.futures.universe import HistoricalRules, UniverseResult, trading_calendars


@dataclass(frozen=True)
class _Leg:
    contract_id: str
    lots: int
    multiplier: float


class _UnavailableOpening(ValueError):
    pass


class _LabelBook:
    def __init__(self, data: MarketData, result: UniverseResult, openings: pd.DataFrame):
        self.calendars = trading_calendars(data)
        self.rules = HistoricalRules(data.rules)
        self.specs = defaultdict(list)
        for row in data.contracts.sort_values("available_at").itertuples(index=False):
            self.specs[row.contract_id].append(row)
        self.candidates = {
            (row.trade_date, row.contract_id): row for row in result.candidates.itertuples(index=False)
        }
        self.plans = {}
        for row in result.universe.sort_values("decision_at").itertuples(index=False):
            if row.target_contract is not None and pd.notna(row.target_contract):
                self.plans[row.product_id, row.target_trade_date, row.target_session] = row
        self.quotes = {}
        for row in openings.sort_values("available_at").itertuples(index=False):
            # A later correction must not change previously published labels in earlier folds.
            self.quotes.setdefault((row.contract_id, row.trade_date, row.session), row)

    def make_leg(self, day, contract_id, lots):
        candidate = self.candidates.get((day, contract_id))
        if candidate is None or not math.isfinite(candidate.multiplier) or candidate.multiplier <= 0:
            raise _UnavailableOpening("missing_contract_specification")
        return _Leg(contract_id, lots, candidate.multiplier)

    def prices(self, legs, session, phase, entering=False):
        observations = []
        for leg in legs:
            spec = next(
                (row for row in reversed(self.specs[leg.contract_id]) if row.available_at <= session.start_at),
                None,
            )
            rule = self.rules.at(spec, session.trade_date, session.start_at) if spec is not None else None
            if spec is None or rule is None:
                raise _UnavailableOpening(f"{phase}_specification_or_rule_missing")
            last_day = spec.last_trade_date
            if pd.notna(rule.last_position_date):
                last_day = min(last_day, rule.last_position_date)
            if not spec.listed_on <= session.trade_date <= last_day:
                raise _UnavailableOpening(f"{phase}_outside_contract_lifetime")
            if entering and rule.position_limit == 0:
                raise _UnavailableOpening(f"{phase}_opening_restricted")

            row = self.quotes.get((leg.contract_id, session.trade_date, session.session))
            if row is None:
                raise _UnavailableOpening(f"{phase}_opening_missing")
            if not session.start_at <= row.quote_at < session.end_at:
                raise _UnavailableOpening(f"{phase}_opening_outside_session")
            if not row.can_buy or not row.can_sell:
                raise _UnavailableOpening(f"{phase}_opening_untradable")
            observations.append(row)
        return observations


def _pnl(legs, entry_prices, exit_prices):
    return sum(
        leg.lots * leg.multiplier * (end.open_price - start.open_price)
        for leg, start, end in zip(legs, entry_prices, exit_prices)
    )


def _label(row, book: _LabelBook, config: FuturesConfig) -> dict:
    outcome = {
        "label": None, "label_status": "no_eligible_contract", "label_gross_pnl": None,
        "entry_notional": None, "scheduled_entry_at": row.effective_at, "scheduled_exit_at": None,
        "scheduled_exit_trade_date": None,
        "entry_at": None, "exit_at": None, "label_available_at": None, "roll_count": 0, "contract_path": None,
    }
    if not row.eligible:
        return outcome
    scope = (row.exchange, row.product_id.split(".", 1)[1])
    calendar = book.calendars[scope]
    entry = next(
        (session for session in calendar.on(row.target_trade_date, row.decision_at)
         if session.session == row.target_session and session.start_at == row.effective_at),
        None,
    )
    if entry is None:
        outcome["label_status"] = "entry_calendar_unavailable"
        return outcome

    sessions = []
    day = entry.trade_date
    for _ in range(config.label_horizon_days):
        session = calendar.next_open(day, row.decision_at, config.execution_session)
        if session is None:
            outcome["label_status"] = "exit_calendar_unavailable"
            return outcome
        sessions.append(session)
        day = session.trade_date
    outcome["scheduled_exit_at"] = sessions[-1].start_at
    outcome["scheduled_exit_trade_date"] = sessions[-1].trade_date

    try:
        spread = row.leg_b is not None and pd.notna(row.leg_b)
        if spread:
            legs = [
                book.make_leg(row.trade_date, row.leg_a, config.portfolio.near_lots),
                book.make_leg(row.trade_date, row.leg_b, -config.portfolio.far_lots),
            ]
        else:
            legs = [book.make_leg(row.trade_date, row.leg_a, 1)]
        prices = book.prices(legs, entry, "entry", entering=True)
        notional = sum(abs(price.open_price * leg.lots * leg.multiplier) for leg, price in zip(legs, prices))
        if notional <= 0:
            raise _UnavailableOpening("zero_entry_notional")
        outcome["entry_at"] = max(price.quote_at for price in prices)
        outcome["entry_notional"] = notional
        readiness = max(price.available_at for price in prices)
        pnl = 0.0
        path = ["+".join(leg.contract_id for leg in legs)]

        if not spread:
            for session in sessions[:-1]:
                plan = book.plans.get((row.product_id, session.trade_date, session.session))
                if (plan is None or plan.effective_at != session.start_at
                        or plan.decision_at >= session.start_at or plan.target_contract == legs[0].contract_id):
                    continue
                old_prices = book.prices(legs, session, "roll_close")
                pnl += _pnl(legs, prices, old_prices)
                legs = [book.make_leg(plan.trade_date, plan.target_contract, 1)]
                prices = book.prices(legs, session, "roll_open", entering=True)
                readiness = max(readiness, *(quote.available_at for quote in old_prices + prices))
                outcome["roll_count"] += 1
                path.append(legs[0].contract_id)

        exit_prices = book.prices(legs, sessions[-1], "exit")
        pnl += _pnl(legs, prices, exit_prices)
        exit_at = max(price.quote_at for price in exit_prices)
        outcome.update(
            label=pnl / notional, label_status="valid", label_gross_pnl=pnl, exit_at=exit_at,
            label_available_at=max(readiness, exit_at, *(price.available_at for price in exit_prices)),
            contract_path=" > ".join(path),
        )
    except _UnavailableOpening as err:
        outcome["label_status"] = str(err)
    return outcome


def build_labels(
    panel: FactorPanel, data: MarketData, result: UniverseResult,
    openings: pd.DataFrame, config: FuturesConfig, *, outcome_end=None,
) -> pd.DataFrame:
    if panel.samples.empty:
        raise ValueError("No futures samples in the selected market and strategy")
    if outcome_end is not None:
        seal = pd.Timestamp(outcome_end, tz="Asia/Shanghai") + pd.Timedelta(days=1)
        openings = openings.loc[openings.trade_date.le(outcome_end) & openings.available_at.lt(seal)]
    book = _LabelBook(data, result, openings)
    labels = pd.DataFrame(
        [_label(row, book, config) for row in panel.samples.itertuples(index=False)],
        index=panel.samples.index,
    )
    for column in ("scheduled_entry_at", "scheduled_exit_at", "entry_at", "exit_at", "label_available_at"):
        labels[column] = pd.to_datetime(labels[column], utc=True)
    for column in ("label", "entry_notional", "label_gross_pnl"):
        labels[column] = labels[column].astype(float)
    if getattr(config, "label_vol_standardized", False) and "return" in panel.fields.columns:
        # Strictly causal trailing 20-day realized volatility scaling to prevent high-vol products dominating training
        ret_s = panel.fields["return"].reindex(labels.index)
        vol20 = ret_s.groupby(level="instrument").transform(lambda s: s.rolling(20, min_periods=10).std())
        scale = (vol20 * (float(config.label_horizon_days) ** 0.5)).clip(lower=0.005)
        labels["raw_label"] = labels["label"]
        labels["label"] = (labels["label"] / scale).where(scale.notna(), labels["label"])
    return labels
