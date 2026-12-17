"""Daily opening-price simulation and exchange-session settlement."""

from collections import defaultdict
from dataclasses import dataclass
from math import gcd

import pandas as pd

from quantaalpha.futures.market_data import SHANGHAI
from quantaalpha.futures.portfolio import AccountSnapshot, plan_portfolios
from quantaalpha.futures.settlement import CENT, ZERO, Fill, FuturesBook, Mark, decimal, fee_for_lots, trade_price
from quantaalpha.futures.universe import HistoricalRules, trading_calendars


ORDER_FIELDS = (
    "phase", "order_id", "trade_date", "session", "decision_at", "planned_at", "contract_id", "product_id",
    "instrument", "action", "side", "requested_lots", "filled_lots", "status", "reason", "resolved_at",
)
FILL_FIELDS = (
    "phase", "order_id", "trade_date", "filled_at", "contract_id", "product_id", "offset", "side",
    "lots", "delta_lots", "price", "reference_price", "multiplier", "fee", "slippage",
)
POSITION_FIELDS = ("phase", "trade_date", "contract_id", "product_id", "lots", "settlement_price", "margin", "notional")
RISK_FIELDS = ("phase", "trade_date", "contract_id", "event", "detail")
PNL_FIELDS = (
    "phase", "trade_date", "contract_id", "market_pnl", "gross_pnl", "fees", "slippage", "net_pnl",
    "long_net_pnl", "short_net_pnl",
)


@dataclass
class SimulationResult:
    orders: pd.DataFrame
    fills: pd.DataFrame
    positions: pd.DataFrame
    equity: pd.DataFrame
    contract_pnl: pd.DataFrame
    risk_events: pd.DataFrame
    reports: dict


class _Tape:
    def __init__(self, data, openings, cash_settlements):
        self.calendars = trading_calendars(data)
        self.rules = HistoricalRules(data.rules)
        self.specs = defaultdict(list)
        for row in data.contracts.sort_values("available_at").itertuples(index=False):
            self.specs[row.contract_id].append(row)
        self.opens = self._by_session(openings)
        self.cash = self._by_day(cash_settlements, "settlement_price")
        self.settlements = self._by_day(data.bars, "settlement")
        self.days = sorted(data.sessions["trade_date"].unique())

    @staticmethod
    def _by_session(frame):
        if frame is None:
            return {}
        rows = frame.sort_values("available_at").drop_duplicates(["contract_id", "trade_date", "session"])
        return {(row.contract_id, row.trade_date, row.session): row for row in rows.itertuples(index=False)}

    @staticmethod
    def _by_day(frame, price_column):
        if frame is None:
            return {}
        rows = frame.loc[frame[price_column].notna()].sort_values("available_at").drop_duplicates(["contract_id", "trade_date"])
        return {(row.contract_id, row.trade_date): row for row in rows.itertuples(index=False)}

    def contract(self, name, at):
        return next((row for row in reversed(self.specs[name]) if row.available_at <= at), None)

    def schedule(self, name):
        spec = self.specs[name][0]
        return self.calendars[spec.exchange, spec.product]

    def next_session(self, name, day, cutoff, kind):
        return self.schedule(name).next_open(day, cutoff, kind) if name in self.specs else None

    def on(self, name, day, cutoff):
        return self.schedule(name).on(day, cutoff)


@dataclass
class _Order:
    id: int
    contract: str
    product: str
    instrument: str | None
    action: str
    delta: int
    day: object
    session: str | None
    opened_at: object
    signal_at: object
    reason: str = ""


@dataclass
class _Opening:
    at: pd.Timestamp
    price: object
    reference: object
    size: int
    spec: object
    rule: object


class _Simulation:
    def __init__(self, tape, universe, config, predictions, phase):
        self.tape, self.config, self.phase = tape, config, phase
        self.settings = config.execution
        self.book = FuturesBook(config.portfolio.initial_equity)
        self.initial = self.book.equity
        self.orders, self.fills, self.positions, self.equity, self.contract_pnl, self.risk = [], [], [], [], [], []
        self.queue = defaultdict(list)
        self.candidates = universe.candidates.groupby("trade_date")
        self.predictions = dict(tuple(predictions.groupby("trade_date")))
        self.next_id = 1
        self.released_at = None
        self.gross_total = ZERO

    def _risk(self, day, name, event, detail=""):
        self.risk.append(dict(phase=self.phase, trade_date=day, contract_id=name, event=event, detail=detail))

    def _add(self, **kwargs):
        order = _Order(id=self.next_id, **kwargs)
        self.next_id += 1
        return order

    def _result(self, order, filled=0, reason="", at=None, expired=False):
        size = abs(order.delta)
        status = "filled" if filled == size else "partially_filled" if filled else "expired" if expired else "rejected"
        self.orders.append(dict(
            phase=self.phase, order_id=order.id, trade_date=order.day, session=order.session, decision_at=order.signal_at,
            planned_at=order.opened_at, contract_id=order.contract, product_id=order.product, instrument=order.instrument,
            action=order.action, side="buy" if order.delta > 0 else "sell", requested_lots=size,
            filled_lots=filled, status=status, reason=reason or order.reason, resolved_at=at,
        ))

    def _opening(self, order):
        quote = self.tape.opens.get((order.contract, order.day, order.session))
        if quote is None:
            return None, "opening_quote_missing"
        seen = max(quote.quote_at, quote.available_at)
        if (quote.quote_at < order.opened_at
                or seen > order.opened_at + pd.Timedelta(seconds=self.settings.quote_timeout_seconds)):
            return None, "opening_quote_late"
        session = next(
            (row for row in self.tape.on(order.contract, order.day, seen)
             if row.session == order.session and row.start_at == order.opened_at and seen < row.end_at), None
        )
        if session is None:
            return None, "session_unavailable"
        if self.released_at is not None and seen < self.released_at:
            return None, "prior_settlement_pending"
        spec = self.tape.contract(order.contract, seen)
        rule = self.tape.rules.at(spec, order.day, seen) if spec else None
        if spec is None or rule is None:
            return None, "effective_rule_missing"
        if not spec.listed_on <= order.day <= spec.last_trade_date:
            return None, "outside_contract_lifetime"
        if order.action == "open" and pd.notna(rule.last_position_date) and order.day >= rule.last_position_date:
            return None, "position_deadline"
        allowed = quote.can_buy if order.delta > 0 else quote.can_sell
        if not allowed or pd.isna(quote.open_price):
            return None, "opening_side_unavailable"
        reference = decimal(quote.open_price)
        price = trade_price(reference, decimal(spec.tick_size), order.delta, self.settings.slippage_ticks)
        if (pd.notna(quote.upper_limit) and price > decimal(quote.upper_limit)) or (
                pd.notna(quote.lower_limit) and price < decimal(quote.lower_limit)):
            return None, "price_limit"
        feed_cap = quote.available_buy_lots if order.delta > 0 else quote.available_sell_lots
        size = self.settings.opening_lot_limit if pd.isna(feed_cap) else min(int(feed_cap), self.settings.opening_lot_limit)
        return _Opening(seen, price, reference, size, spec, rule), ""

    def _record_fill(self, order, fill, at):
        self.book.add_fill(fill)
        self.fills.append(dict(
            phase=self.phase, order_id=order.id, trade_date=order.day, filled_at=at,
            contract_id=order.contract, product_id=order.product, offset=fill.offset,
            side="buy" if fill.delta > 0 else "sell", lots=abs(fill.delta), delta_lots=fill.delta,
            price=float(fill.price), reference_price=float(fill.reference), multiplier=float(fill.multiplier),
            fee=float(fill.fee), slippage=float(fill.slippage),
        ))

    def _mark(self, order, quote):
        self.book.update_mark(order.contract, Mark(quote.reference, decimal(quote.spec.multiplier), decimal(quote.rule.margin_rate)))

    def _fee(self, quote, offset, n):
        names = {"open": "open_fee", "close_today": "close_today_fee", "close_yesterday": "close_fee"}
        name = names[offset]
        return fee_for_lots(getattr(quote.rule, name), getattr(quote.rule, name + "_basis"), quote.price,
                            decimal(quote.spec.multiplier), n, self.settings.fee_multiplier)

    def _fill(self, order, quote, size):
        position = self.book.positions.get(order.contract)
        direction = 1 if order.delta > 0 else -1
        if order.action == "close":
            parts = position.closing_parts(size, self.settings.close_priority == "today_first") if (
                position and position.lots * direction < 0
            ) else ()
        else:
            parts = [("open", direction * size)] if size else []
        used = 0
        for offset, delta in parts:
            fill = Fill(order.contract, delta, offset, quote.price, quote.reference,
                        decimal(quote.spec.multiplier), self._fee(quote, offset, abs(delta)))
            self._record_fill(order, fill, quote.at)
            used += abs(delta)
        return used

    def _open_capacity(self, order, quote, closes, liquidity):
        position = self.book.lots(order.contract)
        if position * order.delta < 0:
            return 0, "opposing_position_unclosed"
        size = min(abs(order.delta), liquidity)
        if pd.notna(quote.rule.position_limit):
            size = min(size, max(int(quote.rule.position_limit) - abs(position), 0))
        asked, done = closes
        if asked and done < asked:
            size = min(size, abs(order.delta) * done // asked)
        return size, "unfilled_roll_close" if asked > done else "opening_capacity"

    def _capital_units(self, legs, units):
        if not units:
            return 0
        capacity, unit_gross = ZERO, ZERO
        for order, quote, size in legs:
            mark = self.book.marks[order.contract]
            delta = abs(quote.price - quote.reference) * mark.multiplier
            unrounded_fee = self._fee(quote, "open", 1) + CENT
            capacity += decimal(size) * (mark.margin_per_lot + delta + unrounded_fee)
            unit_gross += decimal(size) * abs(quote.price) * mark.multiplier
        equity = self.book.intraday_equity
        free = equity * decimal(self.config.max_margin_fraction) - self.book.margin
        free = min(free, self.book.available)
        gross = sum((abs(pos.lots) * abs(self.book.marks[name].price) * self.book.marks[name].multiplier
                     for name, pos in self.book.positions.items()), ZERO)
        if capacity:
            units = min(units, int(max(free, ZERO) // capacity))
        if unit_gross:
            units = min(units, int(max(equity * decimal(self.config.max_gross_leverage) - gross, ZERO) // unit_gross))
        return units

    def _execute(self, day, orders):
        market_events = defaultdict(list)
        closing = defaultdict(lambda: [0, 0])
        for order in orders:
            if order.action == "close":
                closing[order.product][0] += abs(order.delta)
            quote, reason = self._opening(order)
            if quote is None:
                self._result(order, reason=reason, expired=reason in (
                    "opening_quote_missing", "opening_quote_late", "session_unavailable", "prior_settlement_pending",
                ))
            else:
                market_events[quote.at].append((order, quote))
        # An opening quote supplies liquidity once per side and contract.
        consumed = defaultdict(int)
        for at, event in sorted(market_events.items()):
            openings = defaultdict(list)
            for order, quote in event:
                self._mark(order, quote)
            for order, quote in event:
                side = 1 if order.delta > 0 else -1
                key = (order.contract, order.session, side)
                if order.action == "open":
                    openings[order.instrument or order.contract].append((order, quote, key))
                    continue
                filled = self._fill(order, quote, min(abs(order.delta), max(quote.size - consumed[key], 0)))
                closing[order.product][1] += filled
                consumed[key] += filled
                self._result(order, filled, "close_capacity" if filled < abs(order.delta) else "", at)
            self._execute_opens(openings, closing, consumed, at)
        for product, (requested, filled) in closing.items():
            if filled < requested:
                self._risk(day, None, "incomplete_close", f"{product}: {filled}/{requested}")

    def _execute_opens(self, openings, closing, consumed, at):
        for instrument, orders in sorted(openings.items()):
            pair = "|" in instrument
            if pair and len(orders) != 2:
                for order, _, _ in orders:
                    self._result(order, reason="pair_opening_not_synchronous", at=at)
                continue

            proposals, max_units, reasons = [], [], []
            divisor = 0
            for order, _, _ in orders:
                # For a complete two-leg entry, preserve the integer ratio after partial fills.
                divisor = gcd(divisor, abs(order.delta))
            for order, quote, key in orders:
                per_unit = abs(order.delta) // divisor
                cap, reason = self._open_capacity(order, quote, closing[order.product], max(quote.size - consumed[key], 0))
                proposals.append((order, quote, per_unit))
                reasons.append(reason)
                max_units.append(cap // per_unit)
            known_capacity = min(max_units)
            units = self._capital_units(proposals, known_capacity)
            for (order, quote, per_unit), (_, _, key), reason in zip(proposals, orders, reasons):
                filled = self._fill(order, quote, units * per_unit)
                consumed[key] += filled
                if filled == abs(order.delta):
                    reason = ""
                elif units < known_capacity:
                    reason = "opening_margin_or_gross_limit"
                self._result(order, filled, reason, at)

    def _forced(self, day, seal):
        sessions = {
            contract: self.tape.schedule(contract).first_known_open(day, seal, self.config.execution_session)
            for contract in self.book.positions
        }
        risk_at = min((session.start_at for session in sessions.values() if session), default=None)
        projected_margin = ZERO
        for contract in self.book.positions:
            spec = self.tape.contract(contract, risk_at) if risk_at is not None else None
            rule = self.tape.rules.at(spec, day, risk_at) if spec else None
            mark = self.book.marks[contract]
            rate = decimal(rule.margin_rate) if rule else mark.margin_rate
            projected_margin += abs(self.book.lots(contract)) * Mark(mark.price, mark.multiplier, rate).margin_per_lot
        margin_call = projected_margin > self.book.equity * decimal(self.config.max_margin_fraction)
        if margin_call:
            self._risk(day, None, "margin_call", f"{projected_margin:.2f}")
        blocked = set()
        result = []
        for contract, session in sessions.items():
            spec = self.tape.contract(contract, session.start_at) if session else None
            if spec is None:
                continue
            rule = self.tape.rules.at(spec, day, session.start_at)
            deadline = min(spec.last_trade_date, rule.last_position_date) if rule and pd.notna(rule.last_position_date) else spec.last_trade_date
            cash_delivery = self.settings.allow_cash_delivery and spec.delivery_type == "cash" and deadline == spec.last_trade_date
            if not margin_call and (day < deadline or (cash_delivery and day == deadline)):
                continue
            blocked.add(contract)
            result.append(self._add(
                contract=contract, product=spec.product_id, instrument=None, action="close", delta=-self.book.lots(contract),
                day=day, session=session.session, opened_at=session.start_at, signal_at=risk_at if margin_call else session.start_at,
                reason="margin_call" if margin_call else "delivery_deadline",
            ))
        return result, self.queue.pop(day, []), blocked, margin_call

    def _delivery(self, name, day, seal):
        row = self.tape.cash.get((name, day))
        if not self.settings.allow_cash_delivery or row is None or row.available_at >= seal:
            return None
        spec = self.tape.contract(name, row.available_at)
        if spec is None or spec.delivery_type != "cash" or day != spec.last_trade_date:
            return None
        rule = self.tape.rules.at(spec, day, row.available_at)
        sessions = self.tape.on(name, day, row.available_at)
        ends = max((session.end_at for session in sessions), default=None)
        if rule is None or ends is None or row.available_at < ends:
            return None
        if pd.notna(rule.last_position_date) and rule.last_position_date < day:
            return None
        price, mult = decimal(row.settlement_price), decimal(spec.multiplier)
        action = self._add(
            contract=name, product=spec.product_id, instrument=None, action="cash_delivery", delta=-self.book.lots(name),
            day=day, session=None, opened_at=row.available_at, signal_at=None, reason="official_cash_settlement",
        )
        self.book.update_mark(name, Mark(price, mult, decimal(rule.margin_rate)))
        for offset, delta in self.book.positions[name].closing_parts(abs(action.delta), False):
            fee = fee_for_lots(rule.delivery_fee, rule.delivery_fee_basis, price, mult, abs(delta), self.settings.fee_multiplier)
            self._record_fill(action, Fill(name, delta, offset, price, price, mult, fee), row.available_at)
        self._result(action, abs(action.delta), at=row.available_at)
        return row.available_at

    def _settle_day(self, day, seal):
        releases = []
        for name in list(self.book.positions):
            delivered = self._delivery(name, day, seal)
            if delivered is not None:
                releases.append(delivered)
                continue
            if not self.tape.on(name, day, seal):
                continue
            row = self.tape.settlements.get((name, day))
            sessions = self.tape.on(name, day, row.available_at) if row is not None and row.available_at < seal else []
            if not sessions or row.available_at < max(session.end_at for session in sessions):
                raise ValueError(f"Official settlement unavailable for open position {name} on {day} ({self.phase})")
            spec = self.tape.contract(name, row.available_at)
            rule = self.tape.rules.at(spec, day, row.available_at) if spec else None
            if rule is None:
                raise ValueError(f"Settlement rule unavailable for {name} on {day}")
            mark = Mark(decimal(row.settlement), decimal(spec.multiplier), decimal(rule.margin_rate))
            self.book.update_mark(name, mark)
            releases.append(row.available_at)
            deadline = min(spec.last_trade_date, rule.last_position_date) if pd.notna(rule.last_position_date) else spec.last_trade_date
            if day >= deadline:
                self._risk(day, name, "unresolved_delivery_position", str(self.book.lots(name)))

        values, pnl = self.book.settle()
        self.gross_total += values["gross_pnl"]
        if releases:
            self.released_at = max(releases + ([self.released_at] if self.released_at is not None else []))
        self.equity.append({
            "phase": self.phase, "trade_date": day, "released_at": self.released_at,
            **{k: float(v) for k, v in values.items()},
            "net_nav": float(values["equity"] / self.initial),
            "gross_nav": float(1 + self.gross_total / self.initial),
            "benchmark_nav": 1.0, "open_contracts": len(self.book.positions),
        })
        if values["available_cash"] < 0:
            self._risk(day, None, "margin_shortfall", str(values["available_cash"]))
        for name, detail in pnl.items():
            self.contract_pnl.append({
                "phase": self.phase, "trade_date": day, "contract_id": name,
                **{key: float(value) for key, value in detail.items()},
            })
        for name, position in self.book.positions.items():
            mark = self.book.marks[name]
            spec = self.tape.contract(name, seal)
            self.positions.append(dict(
                phase=self.phase, trade_date=day, contract_id=name, product_id=spec.product_id,
                lots=position.lots, settlement_price=float(mark.price),
                margin=float(abs(position.lots) * mark.margin_per_lot),
                notional=float(position.lots * mark.price.copy_abs() * mark.multiplier),
            ))

    def _plan(self, day, last):
        scores = self.predictions.get(day)
        if scores is None:
            return
        cutoff = scores["decision_at"].min()
        if self.released_at is not None and self.released_at > cutoff:
            self._risk(day, None, "settlement_published_after_signal", str(self.released_at))
            return
        if self.book.equity <= 0:
            self._risk(day, None, "account_equity_exhausted")
            return
        day_candidates = self.candidates.get_group(day) if day in self.candidates.groups else pd.DataFrame(
            {"trade_date": pd.Series(dtype=object)}
        )
        account = AccountSnapshot(
            float(self.book.equity), float(max(self.book.equity - self.book.margin, ZERO)),
            {name: position.lots for name, position in self.book.positions.items()},
        )
        orders = plan_portfolios(scores, day_candidates, self.config, accounts={day: account}).orders
        for row in orders.itertuples(index=False):
            session = self.tape.next_session(row.contract_id, day, cutoff, self.config.execution_session)
            spec = self.tape.contract(row.contract_id, cutoff)
            order = self._add(
                contract=row.contract_id, product=spec.product_id if spec else row.product_id, instrument=row.instrument,
                action=row.action, delta=row.delta_lots, day=session.trade_date if session else day,
                session=session.session if session else None, opened_at=session.start_at if session else None,
                signal_at=cutoff,
            )
            if session is None or session.trade_date > last:
                self._result(order, reason="outside_phase_or_no_session", expired=True)
            else:
                self.queue[order.day].append(order)

    def run(self, first, last):
        seal = pd.Timestamp(last, tz=SHANGHAI) + pd.Timedelta(days=1)
        for day in self.tape.days:
            if not first <= day <= last:
                continue
            self.book.begin_day()
            forced, queued, blocked, margin_call = self._forced(day, seal)
            actionable = []
            for order in queued:
                if margin_call or order.contract in blocked:
                    self._result(order, reason="risk_reduction_priority", expired=True)
                else:
                    actionable.append(order)
            self._execute(day, forced + actionable)
            self._settle_day(day, seal)
            self._plan(day, last)

        for contract in self.book.positions:
            self._risk(last, contract, "position_at_phase_end", str(self.book.lots(contract)))
        return self


def simulate_futures(predictions, universe, data, openings, cash_settlements, config):
    tape = _Tape(data, openings, cash_settlements)
    phases = []
    reports = {}
    for phase, rows in predictions.groupby("phase"):
        upper = config.validation_end if phase == "validation" else config.test_end
        # Cover the configured accounting interval even if the signal panel ends early.
        last = min(upper, config.end_date or upper)
        engine = _Simulation(tape, universe, config, rows, phase).run(rows["trade_date"].min(), last)
        phases.append(engine)
        equity = pd.DataFrame(engine.equity)
        net = equity["net_nav"]
        high = net.cummax().clip(lower=1)
        reports[phase] = {
            "equity_start": float(engine.initial), "equity_end": float(engine.book.equity),
            "net_return": float(net.iloc[-1] - 1), "gross_return": float(equity["gross_nav"].iloc[-1] - 1),
            "max_drawdown": float((net / high - 1).min()), "fees": float(equity["fees"].sum()),
            "long_net_pnl": round(float(equity["long_net_pnl"].sum()), 2),
            "short_net_pnl": round(float(equity["short_net_pnl"].sum()), 2),
            "slippage": float(equity["slippage"].sum()), "orders": len(engine.orders), "fills": len(engine.fills),
            "open_contracts": len(engine.book.positions), "risk_events": len(engine.risk),
            "unresolved_delivery_positions": sum(event["event"] == "unresolved_delivery_position" for event in engine.risk),
            "benchmark": "cash_zero",
        }

    def collect(attribute, fields=None):
        return pd.DataFrame([row for phase in phases for row in getattr(phase, attribute)], columns=fields)

    return SimulationResult(collect("orders", ORDER_FIELDS), collect("fills", FILL_FIELDS),
                            collect("positions", POSITION_FIELDS), collect("equity"), collect("contract_pnl", PNL_FIELDS),
                            collect("risk", RISK_FIELDS), reports)
