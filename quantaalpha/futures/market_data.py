"""Load tabular snapshots of actual futures contracts and historical rules."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from quantaalpha.futures.config import EXCHANGES, FuturesConfig


SHANGHAI = "Asia/Shanghai"
PRICE_COLUMNS = ("open", "high", "low", "close", "settlement", "prev_settlement", "upper_limit", "lower_limit")
REQUIRED = {
    "contracts": (
        "exchange", "product", "contract_code", "delivery_month", "listed_on", "last_trade_date",
        "delivery_type", "multiplier", "tick_size", "quote_unit", "available_at", "source",
    ),
    "bars": (
        "exchange", "contract_code", "trade_date", *PRICE_COLUMNS,
        "volume", "open_interest", "turnover", "status", "available_at", "source",
    ),
    "sessions": (
        "exchange", "product", "trade_date", "session", "session_type", "start_at", "end_at", "available_at", "source",
    ),
    "rules": (
        "exchange", "product", "valid_from", "valid_until", "margin_rate", "open_fee", "close_fee", "close_today_fee",
        "open_fee_basis", "close_fee_basis", "close_today_fee_basis", "available_at", "source",
    ),
    "openings": (
        "exchange", "contract_code", "trade_date", "session", "quote_at", "open_price",
        "can_buy", "can_sell", "available_at", "source",
    ),
    "fundamentals": ("exchange", "product", "trade_date", "field", "value", "unit", "available_at", "source"),
    "cash_settlements": ("exchange", "contract_code", "trade_date", "settlement_price", "available_at", "source"),
}
OPTIONAL = {
    "contracts": {"vendor_code": ""},
    "bars": {},
    "sessions": {"is_open": "true"},
    "rules": {
        "contract_code": "*", "last_position_date": "", "position_limit": "",
        "delivery_fee": 0, "delivery_fee_basis": "per_lot",
    },
    "openings": {"available_buy_lots": "", "available_sell_lots": "", "upper_limit": "", "lower_limit": ""},
    "fundamentals": {},
    "cash_settlements": {},
}
KEYS = {
    "contracts": ["exchange", "contract_code", "available_at"],
    "bars": ["exchange", "contract_code", "trade_date", "available_at"],
    "sessions": ["exchange", "product", "trade_date", "session", "available_at"],
    "rules": ["exchange", "product", "contract_code", "valid_from", "available_at"],
    "openings": ["exchange", "contract_code", "trade_date", "session", "available_at"],
    "fundamentals": ["exchange", "product", "trade_date", "field", "available_at"],
    "cash_settlements": ["exchange", "contract_code", "trade_date", "available_at"],
}


@dataclass
class MarketData:
    contracts: pd.DataFrame
    bars: pd.DataFrame
    sessions: pd.DataFrame
    rules: pd.DataFrame
    inputs: dict[str, dict]


def _check(mask, frame, name, message):
    if mask.any():
        row = frame.loc[mask, [column for column in KEYS[name] if column in frame]].iloc[0].to_dict()
        raise ValueError(f"data.{name}: {message}: {row}")


def _strings(frame, name, column, required=True):
    values = frame[column].astype("string").fillna("").str.strip()
    if required:
        _check(values.eq(""), frame, name, f"missing {column}")
    frame[column] = values
    return values


def _category(frame, name, column, allowed):
    values = _strings(frame, name, column)
    _check(~values.isin(allowed), frame, name, f"invalid {column}; expected {', '.join(allowed)}")


def _boolean(frame, name, column):
    values = _strings(frame, name, column).str.lower()
    _check(~values.isin(("true", "false")), frame, name, f"{column} must be true or false")
    frame[column] = values.eq("true")


def _dates(frame, name, columns, optional=()):
    for column in columns:
        values = _strings(frame, name, column, required=column not in optional)
        present = values.ne("")
        valid = values.str.fullmatch(r"\d{4}-\d{2}-\d{2}")
        parsed = pd.to_datetime(values.where(present & valid), format="%Y-%m-%d", errors="coerce")
        _check(present & parsed.isna(), frame, name, f"{column} must use YYYY-MM-DD")
        frame[column] = parsed.dt.date


def _timestamps(frame, name, columns):
    for column in columns:
        values = _strings(frame, name, column)
        _check(~values.str.contains(r"(?:Z|[+-]\d{2}:\d{2})$"), frame, name, f"{column} requires a UTC offset")
        try:
            parsed = pd.to_datetime(values, utc=True, errors="raise")
        except ValueError:
            try:
                parsed = pd.to_datetime(values.map(pd.Timestamp), utc=True, errors="raise")
            except (ValueError, TypeError) as err:
                raise ValueError(f"data.{name}: invalid timestamp in {column}: {err}") from err
        frame[column] = parsed


def _numbers(frame, name, columns, optional=(), minimum=None, positive=False, integer=False):
    for column in columns:
        if pd.api.types.is_bool_dtype(frame[column]):
            raise ValueError(f"data.{name}: {column} must contain numbers")
        values = _strings(frame, name, column, required=column not in optional)
        present = values.ne("")
        parsed = pd.to_numeric(values.where(present), errors="coerce").astype(float)
        invalid = present & ~np.isfinite(parsed)
        if minimum is not None:
            invalid |= parsed.lt(minimum)
        if positive:
            invalid |= parsed.le(0)
        if integer:
            invalid |= present & parsed.mod(1).ne(0)
        _check(invalid, frame, name, f"invalid {column}")
        frame[column] = parsed


def _normalize(frame, name, exchanges):
    frame["exchange"] = _strings(frame, name, "exchange").str.upper()
    _check(~frame["exchange"].isin(EXCHANGES), frame, name, "unknown exchange")
    frame = frame.loc[frame["exchange"].isin(exchanges)].copy()
    _strings(frame, name, "source")

    for field in ("product", "contract_code"):
        if field not in frame:
            continue
        values = _strings(frame, name, field).str.upper()
        valid = values.str.fullmatch(r"[A-Z0-9][A-Z0-9_-]*")
        if name in ("sessions", "rules"):
            valid |= values.eq("*")
        _check(~valid, frame, name, f"invalid {field}")
        frame[field] = values

    _timestamps(frame, name, ["available_at"])
    if name == "contracts":
        _dates(frame, name, ["listed_on", "last_trade_date"])
        _check(frame["listed_on"].gt(frame["last_trade_date"]), frame, name, "listing is after last trade")
        month = _strings(frame, name, "delivery_month")
        _check(~month.str.fullmatch(r"\d{4}-(0[1-9]|1[0-2])"), frame, name, "invalid delivery_month")
        _category(frame, name, "delivery_type", ("physical", "cash"))
        _strings(frame, name, "quote_unit")
        _strings(frame, name, "vendor_code", required=False)
        _numbers(frame, name, ["multiplier", "tick_size"], positive=True)
    elif name == "bars":
        _dates(frame, name, ["trade_date"])
        _category(frame, name, "status", ("trading", "halted", "no_trade"))
        _numbers(frame, name, PRICE_COLUMNS, optional=PRICE_COLUMNS)
        _numbers(frame, name, ["volume", "open_interest"], optional=("volume", "open_interest"), minimum=0, integer=True)
        _numbers(frame, name, ["turnover"], optional=("turnover",), minimum=0)
        _check(frame["lower_limit"].gt(frame["upper_limit"]), frame, name, "lower limit exceeds upper limit")
        _check(
            frame["low"].gt(frame[["open", "close", "high"]].min(axis=1))
            | frame["high"].lt(frame[["open", "close", "low"]].max(axis=1)),
            frame, name, "inconsistent OHLC",
        )
        published_date = frame["available_at"].dt.tz_convert(SHANGHAI).dt.date
        _check(published_date.lt(frame["trade_date"]), frame, name, "daily bar published before its trading date")
    elif name == "sessions":
        _dates(frame, name, ["trade_date"])
        _strings(frame, name, "session")
        _category(frame, name, "session_type", ("day", "night"))
        _boolean(frame, name, "is_open")
        _timestamps(frame, name, ["start_at", "end_at"])
        _check(frame["start_at"].ge(frame["end_at"]), frame, name, "session must end after it starts")
        local_date = frame["start_at"].dt.tz_convert(SHANGHAI).dt.date
        _check(
            (frame["session_type"].eq("day") & local_date.ne(frame["trade_date"]))
            | (frame["session_type"].eq("night") & local_date.gt(frame["trade_date"])),
            frame, name, "session start does not match its trading date",
        )
    elif name == "rules":
        _dates(frame, name, ["valid_from", "valid_until", "last_position_date"], optional=("valid_until", "last_position_date"))
        _check(
            frame["valid_until"].notna() & frame["valid_until"].lt(frame["valid_from"]),
            frame, name, "valid_until is before valid_from",
        )
        _check(
            frame["product"].eq("*") & frame["contract_code"].ne("*"),
            frame, name, "contract-specific rules require a product",
        )
        _numbers(frame, name, ["margin_rate"], positive=True)
        _numbers(frame, name, ["open_fee", "close_fee", "close_today_fee", "delivery_fee"], minimum=0)
        _numbers(frame, name, ["position_limit"], optional=("position_limit",), minimum=0, integer=True)
        for column in ("open_fee_basis", "close_fee_basis", "close_today_fee_basis", "delivery_fee_basis"):
            _category(frame, name, column, ("per_lot", "notional_rate"))
    elif name == "openings":
        _dates(frame, name, ["trade_date"])
        _strings(frame, name, "session")
        _timestamps(frame, name, ["quote_at"])
        _numbers(frame, name, ["open_price"], optional=("open_price",))
        _boolean(frame, name, "can_buy")
        _boolean(frame, name, "can_sell")
        caps = ["available_buy_lots", "available_sell_lots"]
        _numbers(frame, name, caps, optional=caps, minimum=0, integer=True)
        limits = ["lower_limit", "upper_limit"]
        _numbers(frame, name, limits, optional=limits)
        _check(frame["lower_limit"].gt(frame["upper_limit"]), frame, name, "lower limit exceeds upper limit")
        _check(frame["available_at"].lt(frame["quote_at"]), frame, name, "quote published before its event time")
        _check(
            (frame["can_buy"] | frame["can_sell"]) & frame["open_price"].isna(),
            frame, name, "tradable opening requires open_price",
        )
    elif name == "fundamentals":
        _dates(frame, name, ["trade_date"])
        labels = _strings(frame, name, "field")
        _check(~labels.str.fullmatch(r"[a-z][a-z0-9_]*"), frame, name, "invalid field name")
        _strings(frame, name, "unit")
        _numbers(frame, name, ["value"])
        frame["product_id"] = frame["exchange"] + "." + frame["product"]
    else:
        _dates(frame, name, ["trade_date"])
        _numbers(frame, name, ["settlement_price"])

    frame = frame.drop_duplicates()
    _check(frame.duplicated(KEYS[name], keep=False), frame, name, "conflicting revisions at the same publication time")
    if name in ("contracts", "bars", "openings", "cash_settlements"):
        frame["contract_id"] = frame["exchange"] + "." + frame["contract_code"]
    if name == "contracts":
        frame["product_id"] = frame["exchange"] + "." + frame["product"]
    return frame.sort_values(KEYS[name]).reset_index(drop=True)


def _load_table(path: Path, name: str, exchanges: tuple[str, ...]) -> tuple[pd.DataFrame, dict]:
    if not path.is_file():
        raise ValueError(f"data.{name}: file not found: {path}")
    columns = [*REQUIRED[name], *OPTIONAL[name]]
    before = path.stat()
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    if path.suffix.lower() == ".csv":
        frame = pd.read_csv(
            path, encoding="utf-8-sig", keep_default_na=False,
            usecols=lambda column: column in columns,
            dtype={"exchange": "string", "product": "string", "contract_code": "string", "vendor_code": "string"},
        )
    else:
        try:
            import pyarrow.parquet as parquet
        except ImportError as err:
            raise ValueError(f"data.{name}: reading Parquet requires pyarrow") from err
        schema = parquet.read_schema(path)
        frame = pd.read_parquet(path, columns=[column for column in columns if column in schema.names], engine="pyarrow")
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError(f"data.{name}: source changed while reading: {path}")
    missing = set(REQUIRED[name]) - set(frame)
    if missing:
        raise ValueError(f"data.{name}: missing columns: {', '.join(sorted(missing))}")
    for column, default in OPTIONAL[name].items():
        if column not in frame:
            frame[column] = default
    original_count = len(frame)
    frame = _normalize(frame[columns], name, exchanges)
    return frame, {
        "path": str(path),
        "sha256": checksum.hexdigest(),
        "input_rows": original_count,
        "normalized_rows": len(frame),
    }


def load_market_data(config: FuturesConfig) -> MarketData:
    tables = {}
    inputs = {}
    for name, path in config.tables.items():
        tables[name], inputs[name] = _load_table(path, name, config.exchanges)

    contracts = tables["contracts"]
    bars = tables["bars"]
    sessions = tables["sessions"]
    for name in ("contracts", "bars", "sessions"):
        if tables[name].empty:
            raise ValueError(f"data.{name}: no rows for the configured exchanges")

    identities = contracts[["contract_id", "product", "delivery_month"]].drop_duplicates()
    _check(
        contracts["contract_id"].isin(identities.loc[identities.duplicated("contract_id", keep=False), "contract_id"]),
        contracts, "contracts", "contract_code is ambiguous across products or delivery months",
    )
    _check(~bars["contract_id"].isin(contracts["contract_id"]), bars, "bars", "contract missing from contract master")
    bars["product"] = bars["contract_id"].map(identities.set_index("contract_id")["product"])
    if getattr(config, "sectors", ()):
        from quantaalpha.futures.formal import sector_product_set
        allowed_products = sector_product_set(config.sectors)
        if allowed_products is not None:
            contracts = contracts.loc[contracts["product"].str.upper().isin(allowed_products)].reset_index(drop=True)
            bars = bars.loc[bars["contract_id"].isin(contracts["contract_id"])].reset_index(drop=True)
            if contracts.empty or bars.empty:
                raise ValueError(f"data: no rows for the configured sectors ({', '.join(config.sectors)})")
            tables["contracts"] = contracts
            tables["bars"] = bars
    existing_scopes = set(zip(sessions["exchange"], sessions["product"]))
    calendar_products = set(zip(contracts["exchange"], contracts["product"]))
    missing_scopes = {scope for scope in calendar_products if scope not in existing_scopes and (scope[0], "*") not in existing_scopes}
    if missing_scopes:
        formatted = ", ".join(f"{exchange}.{product}" for exchange, product in sorted(missing_scopes))
        raise ValueError(f"data.sessions: missing calendar for {formatted}")
    return MarketData(**tables, inputs=inputs)


def load_opening_prices(config: FuturesConfig, markets: MarketData) -> tuple[pd.DataFrame, dict]:
    if config.openings is None:
        raise ValueError("data.openings: a session-opening price table is required for futures research")
    openings, info = _load_table(config.openings, "openings", config.exchanges)
    if getattr(config, "sectors", ()):
        openings = openings.loc[openings["contract_id"].isin(markets.contracts["contract_id"])].reset_index(drop=True)
    _check(
        ~openings["contract_id"].isin(markets.contracts["contract_id"]), openings, "openings",
        "contract missing from contract master",
    )
    return openings, info


def load_fundamentals(config: FuturesConfig):
    if config.fundamentals is None:
        return None, None
    frame, info = _load_table(config.fundamentals, "fundamentals", config.exchanges)
    if getattr(config, "sectors", ()):
        from quantaalpha.futures.sectors import sector_product_set
        allowed = sector_product_set(config.sectors)
        if allowed is not None and "product" in frame.columns:
            frame = frame.loc[frame["product"].str.upper().isin(allowed)].reset_index(drop=True)
    return frame, info


def load_cash_settlements(config: FuturesConfig, markets: MarketData):
    if config.cash_settlements is None:
        return None, None
    prices, info = _load_table(config.cash_settlements, "cash_settlements", config.exchanges)
    if getattr(config, "sectors", ()):
        prices = prices.loc[prices["contract_id"].isin(markets.contracts["contract_id"])].reset_index(drop=True)
    _check(~prices["contract_id"].isin(markets.contracts["contract_id"]), prices,
           "cash_settlements", "contract missing from contract master")
    return prices, info
