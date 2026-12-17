"""Select futures research instruments using historical information available at decision time."""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime
import math

import pandas as pd

from quantaalpha.futures.config import FuturesConfig, UniversePolicy
from quantaalpha.futures.market_data import SHANGHAI, MarketData


CANDIDATE_COLUMNS = (
    "trade_date", "decision_at", "exchange", "product_id", "contract_id", "delivery_month",
    "open_interest", "volume", "history_days", "bar_available_at", "settlement",
    "open", "high", "low", "close", "turnover", "oi_change", "contract_return", "prior_close",
    "multiplier", "quote_unit", "last_trade_date", "last_position_date", "margin_rate", "position_limit",
    "execution_at", "execution_trade_date", "execution_session",
    "rule_valid_from", "rule_available_at", "rule_source", "eligible", "reason",
)
UNIVERSE_COLUMNS = (
    "trade_date", "decision_at", "exchange", "product_id",
    "previous_target", "target_contract", "target_trade_date", "target_session", "effective_at",
    "decision_reason", "liquidity_leader", "liquidity_second",
    "near_contract", "far_contract", "signal_contract", "continuous_return",
)


@dataclass
class UniverseResult:
    candidates: pd.DataFrame
    universe: pd.DataFrame
    coverage: pd.DataFrame


class TradingCalendar:
    def __init__(self, sessions: pd.DataFrame):
        self._sessions = defaultdict(dict)
        for row in sessions.itertuples(index=False):
            revisions = self._sessions[row.trade_date].setdefault(row.session, [])
            revisions.append(row)
        self.dates = sorted(self._sessions)

    def on(self, day: date, cutoff: pd.Timestamp) -> list:
        result = []
        for revisions in self._sessions.get(day, {}).values():
            visible = next((row for row in reversed(revisions) if row.available_at <= cutoff), None)
            if visible and visible.is_open:
                result.append(visible)
        return sorted(result, key=lambda row: (row.start_at, row.session))

    def next_open(self, day: date, cutoff: pd.Timestamp, session_type: str):
        for index in range(bisect_right(self.dates, day), len(self.dates)):
            next_day = self.dates[index]
            for session in self.on(next_day, cutoff):
                if session.start_at > cutoff and (session_type == "next_open" or session.session_type == "day"):
                    return session
        return None

    def first_known_open(self, day: date, seal: pd.Timestamp, session_type: str):
        starts = {
            row.start_at for revisions in self._sessions.get(day, {}).values() for row in revisions
            if row.is_open and row.available_at <= row.start_at < seal
        }
        for start in sorted(starts):
            for row in self.on(day, start):
                if row.start_at == start and (session_type == "next_open" or row.session_type == "day"):
                    return row
        return None

    def previous_day(self, day: date, cutoff: pd.Timestamp) -> date | None:
        for index in range(bisect_left(self.dates, day) - 1, -1, -1):
            previous = self.dates[index]
            if self.on(previous, cutoff):
                return previous
        return None

    def has_roll_buffer(self, order_day: date, last_day: date, cutoff: pd.Timestamp, days: int) -> bool:
        if order_day > last_day:
            return False
        remaining = days
        for index in range(bisect_right(self.dates, order_day), bisect_right(self.dates, last_day)):
            if remaining <= 0:
                break
            remaining -= bool(self.on(self.dates[index], cutoff))
        return remaining <= 0


class HistoricalRules:
    def __init__(self, rules: pd.DataFrame):
        self._scopes = defaultdict(list)
        ordered = rules.sort_values(["valid_from", "available_at"], ascending=False)
        for rule in ordered.itertuples(index=False):
            self._scopes[rule.exchange, rule.product, rule.contract_code].append(rule)

    def at(self, contract, trade_date: date, cutoff: pd.Timestamp):
        for scope in (
            (contract.exchange, contract.product, contract.contract_code),
            (contract.exchange, contract.product, "*"),
            (contract.exchange, "*", "*"),
        ):
            revised = set()
            for row in self._scopes.get(scope, ()):
                if row.available_at > cutoff or row.valid_from > trade_date or row.valid_from in revised:
                    continue
                revised.add(row.valid_from)
                if pd.isna(row.valid_until) or row.valid_until >= trade_date:
                    return row
        return None


@dataclass
class ContractChoice:
    target: str | None = None
    confirming: str | None = None
    confirmations: int = 0

    def choose(self, ranked: list, policy: UniversePolicy) -> tuple[str | None, str]:
        previous = self.target
        current = next((row for row in ranked if row["contract_id"] == previous), None)

        if not ranked:
            self.target = None
            self.confirming = None
            self.confirmations = 0
            return None, "no_eligible_contract"

        leader = ranked[0]
        if current is None or leader["contract_id"] == previous:
            self.target = leader["contract_id"]
            self.confirming = None
            self.confirmations = 0
            if previous is None:
                return self.target, "initial_selection"
            return self.target, "keep_target" if current else "previous_ineligible"

        # Confirm a move to a later delivery month using consecutive observations.
        if (leader["delivery_month"] > current["delivery_month"]
                and leader["open_interest"] >= current["open_interest"] * policy.roll_open_interest_ratio):
            self.confirmations = self.confirmations + 1 if self.confirming == leader["contract_id"] else 1
            self.confirming = leader["contract_id"]
            if self.confirmations >= policy.roll_confirmation_days:
                self.target = self.confirming
                self.confirming = None
                self.confirmations = 0
                return self.target, "liquidity_roll"
            return self.target, "awaiting_confirmation"

        self.confirming = None
        self.confirmations = 0
        return self.target, "keep_target"


def _valid_close(bar, contract) -> bool:
    return (
        bar is not None and contract is not None
        and contract.listed_on <= bar.trade_date <= contract.last_trade_date
        and bar.status == "trading" and math.isfinite(bar.close)
    )


def _return_for_day(quotes, contract, day, calendar, cutoff):
    if contract is None:
        return None
    previous_day = calendar.previous_day(day, cutoff)
    series = quotes[contract.contract_id]
    current, previous = series.get(day), series.get(previous_day)
    if _valid_close(current, contract) and _valid_close(previous, contract) and previous.close != 0:
        return (current.close - previous.close) / abs(previous.close)
    return None


def _eligibility(contract, bar, history_days, execution, calendar, cutoff, policy, rule):
    if bar is None:
        return "missing_bar"
    if bar.status != "trading":
        return bar.status
    if not all(math.isfinite(value) for value in (bar.open, bar.high, bar.low, bar.close, bar.settlement)):
        return "missing_prices_or_settlement"
    if not math.isfinite(bar.volume) or not math.isfinite(bar.open_interest):
        return "missing_liquidity"
    if bar.volume < policy.min_volume or bar.open_interest < policy.min_open_interest:
        return "below_liquidity_threshold"
    if history_days < policy.min_history_days:
        return "insufficient_history"
    if execution is None:
        return "execution_calendar_unavailable"
    if rule is None:
        return "missing_historical_rule"
    if rule.position_limit == 0:
        return "no_open_positions_allowed"
    last_day = contract.last_trade_date
    if pd.notna(rule.last_position_date):
        last_day = min(last_day, rule.last_position_date)
    if not calendar.has_roll_buffer(execution.trade_date, last_day, cutoff, policy.roll_before_days):
        return "expiry_or_calendar_buffer"
    return "eligible"


def _product_rows(contracts, bars, calendar, rules, config, first, last):
    specs = iter(contracts.sort_values("available_at").itertuples(index=False))
    bar_events = iter(bars.sort_values("available_at").itertuples(index=False))
    next_spec = next(specs, None)
    next_bar = next(bar_events, None)
    known_contracts = {}
    quotes = defaultdict(dict)
    history_count = Counter()
    choice = ContractChoice()
    pending_signal_day = None
    pending_signal = None
    active_signal = None
    product = contracts.iloc[0]

    # Iterate earlier dates too so the roll state is independent of the reporting window.
    for day in calendar.dates[:bisect_right(calendar.dates, last)]:
        cutoff = pd.Timestamp(datetime.combine(day, config.decision_time), tz=SHANGHAI)
        while next_spec is not None and next_spec.available_at <= cutoff:
            contract_id = next_spec.contract_id
            history_count[contract_id] = sum(_valid_close(bar, next_spec) for bar in quotes[contract_id].values())
            known_contracts[contract_id] = next_spec
            next_spec = next(specs, None)
        while next_bar is not None and next_bar.available_at <= cutoff:
            series = quotes[next_bar.contract_id]
            prior = series.get(next_bar.trade_date)
            sessions = calendar.on(next_bar.trade_date, next_bar.available_at)
            known_close = sessions and next_bar.available_at >= max(row.end_at for row in sessions)
            bar = next_bar if known_close else None
            series[next_bar.trade_date] = bar
            spec = known_contracts.get(next_bar.contract_id)
            history_count[next_bar.contract_id] += int(_valid_close(bar, spec)) - int(_valid_close(prior, spec))
            next_bar = next(bar_events, None)

        if not calendar.on(day, cutoff):
            continue
        if pending_signal_day is not None and pending_signal_day <= day:
            active_signal = pending_signal
            pending_signal_day = None

        # Price data may be visible ahead of a vendor's contract-master publication.
        active = {
            contract_id: spec for contract_id, spec in known_contracts.items()
            if spec.listed_on <= day <= spec.last_trade_date
        }
        if not active and choice.target is None:
            continue

        execution = calendar.next_open(day, cutoff, config.execution_session)
        previous_day = calendar.previous_day(day, cutoff)
        candidates = []
        for contract_id, spec in active.items():
            bar = quotes[contract_id].get(day)
            prior = quotes[contract_id].get(previous_day)
            prior = prior if _valid_close(prior, spec) else None
            rule = rules.at(spec, execution.trade_date, cutoff) if execution is not None else None
            count = history_count[contract_id]
            reason = _eligibility(spec, bar, count, execution, calendar, cutoff, config.universe, rule)
            has_oi_history = (
                bar is not None and prior is not None
                and math.isfinite(bar.open_interest) and math.isfinite(prior.open_interest) and prior.open_interest > 0
            )
            candidates.append({
                "trade_date": day, "decision_at": cutoff, "exchange": spec.exchange, "product_id": spec.product_id,
                "contract_id": contract_id, "delivery_month": spec.delivery_month,
                "open_interest": bar.open_interest if bar else None, "volume": bar.volume if bar else None,
                "history_days": count, "bar_available_at": bar.available_at if bar else None,
                "settlement": bar.settlement if bar else None,
                "open": bar.open if bar else None, "high": bar.high if bar else None, "low": bar.low if bar else None,
                "close": bar.close if bar else None, "turnover": bar.turnover if bar else None,
                "oi_change": bar.open_interest / prior.open_interest - 1 if has_oi_history else None,
                "contract_return": (bar.close - prior.close) / abs(prior.close)
                if prior and prior.close != 0 and _valid_close(bar, spec) else None,
                "prior_close": prior.close if prior else None, "multiplier": spec.multiplier, "quote_unit": spec.quote_unit,
                "last_trade_date": spec.last_trade_date, "last_position_date": rule.last_position_date if rule else None,
                "margin_rate": rule.margin_rate if rule else None, "position_limit": rule.position_limit if rule else None,
                "execution_at": execution.start_at if execution else None,
                "execution_trade_date": execution.trade_date if execution else None,
                "execution_session": execution.session if execution else None,
                "rule_valid_from": rule.valid_from if rule else None,
                "rule_available_at": rule.available_at if rule else None,
                "rule_source": rule.source if rule else None,
                "eligible": reason == "eligible", "reason": reason,
            })
        ranked = sorted(
            (row for row in candidates if row["eligible"]),
            key=lambda row: (-row["open_interest"], -row["volume"], row["delivery_month"], row["contract_id"]),
        )
        previous_target = choice.target
        target, decision_reason = choice.choose(ranked, config.universe)
        if execution is not None:
            pending_signal_day = execution.trade_date
            pending_signal = target
        if day < first:
            continue

        maturities = {}
        for row in ranked:
            maturities.setdefault(row["delivery_month"], row["contract_id"])
        maturity_order = sorted(maturities)
        near_far = [maturities[month] for month in maturity_order[:2]]
        yield candidates, {
            "trade_date": day, "decision_at": cutoff, "exchange": product.exchange, "product_id": product.product_id,
            "previous_target": previous_target, "target_contract": target,
            "target_trade_date": execution.trade_date if target else None,
            "target_session": execution.session if target else None,
            "effective_at": execution.start_at if target else None, "decision_reason": decision_reason,
            "liquidity_leader": ranked[0]["contract_id"] if ranked else None,
            "liquidity_second": ranked[1]["contract_id"] if len(ranked) > 1 else None,
            "near_contract": near_far[0] if near_far else None, "far_contract": near_far[1] if len(near_far) > 1 else None,
            "signal_contract": active_signal,
            "continuous_return": _return_for_day(quotes, known_contracts.get(active_signal), day, calendar, cutoff),
        }


def _coverage(data: MarketData, config: FuturesConfig, days, candidates, universe):
    scope = ["trade_date", "exchange"]
    index = pd.MultiIndex.from_product((days, config.exchanges), names=scope)
    result = pd.DataFrame(index=index)
    live_quotes = data.bars.groupby(scope)["contract_id"].nunique()
    result["input_contracts"] = live_quotes.reindex(index, fill_value=0)
    if not candidates.empty:
        groups = candidates.groupby(scope)
        result["active_contracts"] = groups.size()
        result["known_bars"] = groups["bar_available_at"].count()
        result["eligible_contracts"] = groups["eligible"].sum()
        result["missing_rules"] = candidates["reason"].eq("missing_historical_rule").groupby(
            [candidates["trade_date"], candidates["exchange"]]
        ).sum()
    if not universe.empty:
        result["eligible_products"] = universe.groupby(scope)["target_contract"].count()
    for column in ("active_contracts", "known_bars", "eligible_contracts", "missing_rules", "eligible_products"):
        result[column] = result.get(column, pd.Series(0, index=index)).fillna(0).astype(int)
    return result.reset_index()


def _result_frame(rows, columns):
    frame = pd.DataFrame(rows, columns=columns)
    for column in ("decision_at", "bar_available_at", "rule_available_at", "effective_at", "execution_at"):
        if column in frame:
            frame[column] = pd.to_datetime(frame[column], utc=True)
    for column in (
        "open_interest", "volume", "settlement", "continuous_return", "open", "high", "low", "close", "turnover",
        "oi_change", "contract_return", "prior_close", "multiplier", "margin_rate", "position_limit",
    ):
        if column in frame:
            frame[column] = frame[column].astype(float)
    return frame


def trading_calendars(data: MarketData) -> dict:
    scopes = ["exchange", "product"]
    calendars = {key: TradingCalendar(group) for key, group in data.sessions.groupby(scopes, sort=False)}
    return {
        scope: calendars[scope] if scope in calendars else calendars[scope[0], "*"]
        for scope in data.contracts.groupby(scopes).groups
    }


def build_universe(data: MarketData, config: FuturesConfig) -> UniverseResult:
    if config.formal:
        keep = data.bars.trade_date.between(config.formal.warmup_start, config.end_date)
        data = replace(data, bars=data.bars.loc[keep])
    first = config.start_date or min(data.bars["trade_date"])
    last = config.end_date or max(data.bars["trade_date"])
    days = sorted({day for day in data.sessions["trade_date"] if first <= day <= last})
    if not days:
        raise ValueError("market: the configured date range has no trading calendar rows")

    scopes = ["exchange", "product"]
    calendars = trading_calendars(data)
    bars_by_product = data.bars.groupby(scopes, sort=False)
    rules = HistoricalRules(data.rules)
    candidate_frames = []
    decision_frames = []
    for key, contracts in data.contracts.groupby(scopes, sort=True):
        calendar = calendars[key]
        bars = bars_by_product.get_group(key) if key in bars_by_product.indices else data.bars.iloc[:0]
        rows = []
        decisions = []
        for candidates, target in _product_rows(contracts, bars, calendar, rules, config, first, last):
            rows.extend(candidates)
            decisions.append(target)
        if rows:
            candidate_frames.append(_result_frame(rows, CANDIDATE_COLUMNS))
        if decisions:
            decision_frames.append(_result_frame(decisions, UNIVERSE_COLUMNS))
    candidates = pd.concat(candidate_frames, ignore_index=True) if candidate_frames else _result_frame([], CANDIDATE_COLUMNS)
    universe = pd.concat(decision_frames, ignore_index=True) if decision_frames else _result_frame([], UNIVERSE_COLUMNS)
    candidates = candidates.sort_values(["trade_date", "contract_id"]).reset_index(drop=True)
    universe = universe.sort_values(["trade_date", "product_id"]).reset_index(drop=True)
    return UniverseResult(candidates, universe, _coverage(data, config, days, candidates, universe))
