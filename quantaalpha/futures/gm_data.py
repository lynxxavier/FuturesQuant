"""Point-in-time GM daily snapshots. Requires an authenticated GM terminal."""
import json
import os
import re
from datetime import date, time, timedelta
from pathlib import Path
from uuid import uuid4

import pandas as pd
import yaml

from .config import load_futures_config, read_config
from .market_data import load_market_data, load_opening_prices


def credentials(*, backtest=False):
    token, strategy = os.getenv("GM_TOKEN"), os.getenv("GM_STRATEGY_ID")
    if not token or (backtest and not strategy):
        if os.name == "nt":
            import win32cred
            import pywintypes
            try:
                entry = win32cred.CredRead("FuturesQuant/GM", 1, 0)
            except pywintypes.error:
                entry = None
            if entry:
                blob = entry["CredentialBlob"]
                token = token or (blob.decode("utf-16-le") if isinstance(blob, bytes) else blob)
                strategy = strategy or entry["UserName"]
    if not token or (backtest and not strategy):
        raise ValueError("Set GM_TOKEN and GM_STRATEGY_ID locally or configure FuturesQuant/GM in Windows Credentials")
    return token, strategy


def _calendar(api, exchange, start, end, extra):
    # The roll buffer must extend beyond the last day of the research window.
    stop = end + timedelta(days=extra * 3 + 15)
    dates = api.get_trading_dates_by_year(exchange, start.year, stop.year)
    if dates is None or dates.empty:
        raise ValueError(f"GM returned no calendar for {exchange}")
    return sorted({d for d in dates.trade_date if isinstance(d, str) and str(start) <= d <= str(stop)})


def _snapshots(api, exchanges, days, products):
    frames = []
    for day in days:
        frame = api.get_symbols(sec_type1=1040, exchanges=",".join(exchanges),
                                trade_date=day, skip_suspended=False, df=True)
        if frame.empty:
            raise ValueError(f"No GM futures snapshot for {day}")
        parts = frame.sec_id.str.extract(r"^([A-Za-z]+)(\d{3,4})$")
        frame = frame.loc[parts[0].notna()].copy()
        frame["product"] = parts[0].str.upper()
        frame["month"] = parts[1].str[-2:].astype("Int64")
        if products:
            frame = frame.loc[(frame.exchange + "." + frame["product"]).isin(products)].copy()
        if frame.empty:
            continue
        if not frame.trade_date.dt.strftime("%Y-%m-%d").eq(day).all():
            raise ValueError(f"GM returned a different trading date for {day}")
        frame["trade_date"] = day
        frames.append(frame)
    if not frames:
        raise ValueError("No matching dated GM futures contracts")
    f = pd.concat(frames, ignore_index=True)
    missing = products - set(f.exchange + "." + f["product"])
    if missing:
        raise ValueError(f"No GM contracts for {sorted(missing)}")
    f["contract_code"] = f.sec_id.str.upper()
    f["available_at"] = f.trade_date + "T18:00:00+08:00"
    f["source"] = "gm.get_symbols"
    f["listed_on"] = f.listed_date.dt.strftime("%Y-%m-%d")
    f["last_trade_date"] = f.delisted_date.dt.strftime("%Y-%m-%d")
    # Some contracts expire in the month before delivery. Resolve CZCE's one-digit year near expiry.
    def delivery(row):
        digits = re.search(r"\d+$", row.sec_id).group()
        period = 10 ** (len(digits) - 2)
        year = int(digits[:-2])
        expiry = row.delisted_date.year
        year += round((expiry - year) / period) * period
        if not 1 <= row.month <= 12 or abs(expiry - year) > 1:
            raise ValueError(f"Invalid GM delivery month for {row.symbol}")
        return f"{year:04d}-{row.month:02d}"

    unique = f.drop_duplicates(["symbol", "last_trade_date"])
    months = {(r.symbol, r.last_trade_date): delivery(r) for r in unique.itertuples()}
    f["delivery_month"] = [months[k] for k in zip(f.symbol, f.last_trade_date)]
    if (f.groupby("symbol").delivery_month.nunique() > 1).any():
        raise ValueError("Reused GM contract codes in this period. Split the snapshot by decade.")
    return f


def _daily(api, snap, days):
    chunks = []
    for offset in range(0, len(days), 90):
        block = days[offset:offset + 90]
        symbols = sorted(snap.loc[snap.trade_date.isin(block), "symbol"].unique())
        for i in range(0, len(symbols), 48):
            bars = api.history(symbol=",".join(symbols[i:i + 48]), frequency="1d", start_time=block[0],
                               end_time=block[-1] + " 23:59:59", adjust=api.ADJUST_NONE, df=True)
            if not bars.empty:
                chunks.append(bars)
    if not chunks:
        raise ValueError("GM returned no daily bars")
    quotes = pd.concat(chunks, ignore_index=True)
    quotes["trade_date"] = quotes.eob.dt.strftime("%Y-%m-%d")
    return snap.merge(quotes[["symbol", "trade_date", "open", "high", "low", "close", "volume", "amount"]],
                      how="left", on=["symbol", "trade_date"], validate="one_to_one")


def _tables(f, calendars, commission):
    f = f.copy()
    f["tick_size"], f["vendor_code"], f["quote_unit"] = f.price_tick, f.symbol, "GM native quote"
    f["delivery_type"] = "physical"
    f.loc[f.exchange.eq("CFFEX") & f["product"].isin(["IF", "IH", "IC", "IM"]), "delivery_type"] = "cash"
    keys = ["exchange", "contract_code"]
    attrs = keys + ["product", "delivery_month", "listed_on", "last_trade_date", "delivery_type", "multiplier",
                    "tick_size", "quote_unit", "vendor_code", "source"]
    # Preserve revisions, including a return to a previously observed value.
    changed = f[attrs].ne(f.groupby(keys)[attrs].shift()).any(axis=1)
    contracts = f.loc[changed, attrs + ["available_at"]].copy()
    if not (f.margin_ratio > 0).all():
        raise ValueError("GM returned missing or non-positive historical margin")
    rules = f.loc[f.margin_ratio.ne(f.groupby(keys).margin_ratio.shift()),
                  keys + ["product", "trade_date", "margin_ratio", "available_at"]].copy()
    rules.rename(columns={"trade_date": "valid_from", "margin_ratio": "margin_rate"}, inplace=True)
    rules["valid_until"] = ""
    rules["source"] = "GM historical margin, configured commission ratio"
    for col in ["open_fee", "close_fee", "close_today_fee"]:
        rules[col], rules[col + "_basis"] = commission, "notional_rate"
    # These are logical daily buckets, not reconstructed exchange sessions or tick timestamps.
    sessions = pd.DataFrame([
        dict(exchange=ex, product="*", trade_date=d, session="gm_daily", session_type="day",
             start_at=d + "T00:00:00+08:00", end_at=d + "T16:00:00+08:00",
             available_at=calendars[ex][0] + "T00:00:00+08:00", source="GM calendar, logical 1d bucket")
        for ex in sorted(f.exchange.unique()) for d in calendars[ex]
    ])
    f["status"] = "no_trade"
    active = f.volume.gt(0) & f.open.gt(0) & ~f.is_suspended
    f.loc[active, "status"] = "trading"
    f.loc[f.is_suspended, "status"] = "halted"
    f["source"] = "gm.history(1d,ADJUST_NONE) + gm.get_symbols"
    cols = keys + ["trade_date", "upper_limit", "lower_limit", "available_at", "source"]
    bars = f[cols + ["open", "high", "low", "close", "settle_price", "pre_settle", "volume",
                     "position", "amount", "status"]].rename(columns={
                         "settle_price": "settlement", "pre_settle": "prev_settlement",
                         "position": "open_interest", "amount": "turnover"})
    openings = f[cols].copy()
    openings["session"] = "gm_daily"
    openings["quote_at"] = f.trade_date + "T00:00:00+08:00"
    openings["open_price"] = f.open
    openings["can_buy"] = active & f.open.lt(f.upper_limit)
    openings["can_sell"] = active & f.open.gt(f.lower_limit)
    return dict(contracts=contracts, sessions=sessions, bars=bars, openings=openings, rules=rules)


def sync_gm(profile, start, end, *, products=(), destination=None, splits=None, api=None):
    config = load_futures_config(profile)
    start, end = date.fromisoformat(start), date.fromisoformat(end)
    if start >= end or config.decision_time < time(18) or config.execution_session != "next_open":
        raise ValueError("Use start < end and next_open with a decision time at or after 18:00 for daily GM bars")
    if config.formal:
        from .formal_data import sync_formal
        from .config import EXCHANGES
        if products or splits or set(config.exchanges) != set(EXCHANGES):
            raise ValueError("正式快照统一使用全部交易所及正式研究边界")
        return sync_formal(config, profile, start, end, destination, api)
    products = {p.strip().upper() for p in products}
    if api is None:
        from gm import api
        api.set_token(credentials()[0])
    exchanges = config.exchanges
    calendars = {ex: _calendar(api, ex, start, end, config.universe.roll_before_days) for ex in exchanges}
    days = sorted({d for dates in calendars.values() for d in dates if d <= str(end)})
    if len(days) < 5:
        raise ValueError("Select at least five trading days for a split")
    snap = _snapshots(api, exchanges, days, products)
    frame = _daily(api, snap, days)
    if frame.volume.notna().groupby([frame.exchange, frame.trade_date]).sum().eq(0).any():
        raise ValueError("A GM exchange/day has no bars. Check permissions and coverage.")
    tables = _tables(frame, calendars, config.gm.commission_ratio)
    root = Path(destination or config.output_dir.parent.parent / "gm" / uuid4().hex).resolve()
    root.mkdir(parents=True, exist_ok=False)
    raw = read_config(profile)
    raw["market"].update(start_date=days[0], end_date=days[-1])
    train, valid = splits or (days[len(days) * 3 // 5 - 1], days[len(days) * 4 // 5 - 1])
    if train not in days or valid not in days or not train < valid < days[-1]:
        raise ValueError("Choose trading days with start <= train_end < validation_end < end")
    raw.setdefault("research", {}).update(train_end=train, validation_end=valid, test_end=days[-1])
    raw["data"] = dict(version="gm-daily-" + root.name, rules_version="gm-daily-margin-configured-cost")
    raw["output_dir"] = str(config.output_dir)
    for key in ("report", "seed_library"):
        if getattr(config.agent, key):
            raw["agent"][key] = str(getattr(config.agent, key))
    if products:
        raw["market"]["exchanges"] = sorted(snap.exchange.unique())
    if config.fundamentals:
        raw["data"]["fundamentals"] = str(config.fundamentals)
    for name, table in tables.items():
        raw["data"][name] = name + ".parquet"
        table.to_parquet(root / (name + ".parquet"), index=False)
    path = root / "futures.yaml"
    generated = load_futures_config(path, raw)
    load_opening_prices(generated, load_market_data(generated))
    summary = dict(config=str(path), trading_days=len(days), contracts=int(snap.symbol.nunique()),
                   products=int((snap.exchange + "." + snap["product"]).nunique()),
                   scope=sorted(products) or "all", exchanges=sorted(snap.exchange.unique()),
                   absent_exchanges=sorted(set(exchanges) - set(snap.exchange)),
                   missing_daily_bars=int(frame.volume.isna().sum()), daily_bars=int(frame.volume.notna().sum()),
                   **{k: raw["research"][k] for k in ("train_end", "validation_end", "test_end")},
                   assumptions=["1d open includes any night session. 00:00 is a logical bucket, not a fill time.",
                                "Daily data assumed available at 18:00 Asia/Shanghai. Calendar treated as known.",
                                "GM daily margin and configured costs, not a historical exchange rule book."])
    (root / "snapshot.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return summary
