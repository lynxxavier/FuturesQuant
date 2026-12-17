"""Cash-margin futures accounting with separate prior-day and same-day lots."""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP


ZERO = Decimal("0")
CENT = Decimal("0.01")


def decimal(value):
    return Decimal(str(value))


def money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def trade_price(reference, tick, delta, slippage_ticks):
    """Align the simulated trade price to a supported tick in the order direction."""
    direction = 1 if delta > 0 else -1
    rounding = ROUND_CEILING if direction > 0 else ROUND_FLOOR
    return ((reference / tick).to_integral_value(rounding=rounding) + direction * slippage_ticks) * tick


@dataclass
class Position:
    yesterday: int = 0
    today: int = 0

    @property
    def lots(self):
        return self.yesterday + self.today

    def closing_parts(self, amount, today_first):
        order = ("today", "yesterday") if today_first else ("yesterday", "today")
        result = []
        for bucket in order:
            current = getattr(self, bucket)
            take = min(amount, abs(current))
            if take:
                result.append(("close_today" if bucket == "today" else "close_yesterday", -take if current > 0 else take))
                amount -= take
        return result


@dataclass(frozen=True)
class Mark:
    price: Decimal
    multiplier: Decimal
    margin_rate: Decimal

    @property
    def margin_per_lot(self):
        return money(abs(self.price) * self.multiplier * self.margin_rate)


@dataclass(frozen=True)
class Fill:
    contract: str
    delta: int
    offset: str
    price: Decimal
    reference: Decimal
    multiplier: Decimal
    fee: Decimal

    @property
    def slippage(self):
        return money(decimal(self.delta) * (self.price - self.reference) * self.multiplier)


class FuturesBook:
    def __init__(self, equity):
        self.equity = money(decimal(equity))
        self.positions = {}
        self.marks = {}
        self.opening_bases = {}
        self.bases = {}
        self.fills = []
        self.settled = True

    def begin_day(self):
        if not self.settled:
            raise ValueError("Settle the current futures trading day before opening another day")
        self.opening_bases = {
            (contract, position.lots > 0): decimal(position.lots) * self.marks[contract].price * self.marks[contract].multiplier
            for contract, position in self.positions.items()
        }
        self.bases = {contract: basis for (contract, _), basis in self.opening_bases.items()}
        for position in self.positions.values():
            position.yesterday, position.today = position.lots, 0
        self.fills = []
        self.settled = False

    def lots(self, contract):
        position = self.positions.get(contract)
        return position.lots if position else 0

    def update_mark(self, contract, mark):
        self.marks[contract] = mark

    def add_fill(self, fill):
        if self.settled:
            raise ValueError("Begin a new trading day before booking a futures fill")
        position = self.positions.setdefault(fill.contract, Position())
        if fill.offset == "open":
            if position.lots * fill.delta < 0:
                raise ValueError("Close opposing futures lots before opening")
            position.today += fill.delta
        else:
            bucket = "today" if fill.offset == "close_today" else "yesterday"
            old = getattr(position, bucket)
            if old * fill.delta >= 0 or abs(fill.delta) > abs(old):
                raise ValueError("Futures close exceeds the eligible position bucket")
            setattr(position, bucket, old + fill.delta)

        self.bases[fill.contract] = self.bases.get(fill.contract, ZERO) + decimal(fill.delta) * fill.price * fill.multiplier
        self.fills.append(fill)
        if position.lots == 0:
            del self.positions[fill.contract]

    def position_pnl(self):
        return {
            contract: money(
                decimal(self.lots(contract)) * self.marks[contract].price * self.marks[contract].multiplier - basis
                if self.lots(contract) else -basis
            )
            for contract, basis in self.bases.items()
        }

    @property
    def intraday_equity(self):
        if self.settled:
            return self.equity
        return self.equity + sum(self.position_pnl().values(), ZERO) - sum((fill.fee for fill in self.fills), ZERO)

    @property
    def margin(self):
        return sum((abs(position.lots) * self.marks[contract].margin_per_lot
                    for contract, position in self.positions.items()), ZERO)

    @property
    def available(self):
        return self.intraday_equity - self.margin

    def _position_details(self, pnl):
        basis = defaultdict(lambda: ZERO, self.opening_bases)
        fees = defaultdict(lambda: ZERO)
        slippage = defaultdict(lambda: ZERO)
        for fill in self.fills:
            side = fill.delta if fill.offset == "open" else -fill.delta
            key = (fill.contract, side > 0)
            basis[key] += decimal(fill.delta) * fill.price * fill.multiplier
            fees[key] += fill.fee
            slippage[fill.contract] += fill.slippage

        details = {}
        for contract, amount in pnl.items():
            long, short = (contract, True), (contract, False)
            if long in basis and short in basis:
                lots = max(self.lots(contract), 0)
                mark = self.marks[contract]
                # Preserve contract rounding when a single day spans both directions.
                long_pnl = money(decimal(lots) * mark.price * mark.multiplier - basis[long])
            else:
                long_pnl = amount if long in basis else ZERO
            details[contract] = {
                "market_pnl": amount,
                "gross_pnl": amount + slippage[contract],
                "fees": fees[long] + fees[short],
                "slippage": slippage[contract],
                "net_pnl": amount - fees[long] - fees[short],
                "long_net_pnl": long_pnl - fees[long],
                "short_net_pnl": amount - long_pnl - fees[short],
            }
        return details

    def settle(self):
        if self.settled:
            raise ValueError("The futures trading day has already been settled")
        pnl_by_contract = self.position_pnl()
        fees = sum((fill.fee for fill in self.fills), ZERO)
        slippage = sum((fill.slippage for fill in self.fills), ZERO)
        after_slippage = sum(pnl_by_contract.values(), ZERO)
        details = self._position_details(pnl_by_contract)
        prior_equity = self.equity
        self.equity += after_slippage - fees
        self.settled = True
        return {
            "prior_equity": prior_equity,
            "gross_pnl": after_slippage + slippage,
            "slippage": slippage,
            "fees": fees,
            "net_pnl": after_slippage - fees,
            "long_net_pnl": sum((row["long_net_pnl"] for row in details.values()), ZERO),
            "short_net_pnl": sum((row["short_net_pnl"] for row in details.values()), ZERO),
            "equity": self.equity,
            "margin": self.margin,
            "frozen_cash": ZERO,
            "available_cash": self.equity - self.margin,
        }, details


def fee_for_lots(rate, basis, price, multiplier, lots, fee_multiplier=1):
    per_lot = decimal(rate) * decimal(fee_multiplier)
    if basis == "notional_rate":
        per_lot *= abs(price) * multiplier
    return money(lots * per_lot)
