"""Resumable full-market GM import. Each part covers at most one quarter."""
import json
from pathlib import Path

import pandas as pd

from .gm_data import _calendar, _daily, _snapshots, _tables, credentials


def fetch_parts(config, folder, first, last, api=None):
    if api is None:
        from gm import api
        api.set_token(credentials()[0])
    folder = Path(folder)
    folder.mkdir(exist_ok=True, parents=True)
    calendars = {ex: _calendar(api, ex, first, last, config.universe.roll_before_days)
                 for ex in config.exchanges}
    days = sorted({d for dates in calendars.values() for d in dates if str(first) <= d <= str(last)})
    if not days:
        raise ValueError("No GM sessions in selected range")
    (folder/'calendar.json').write_text(json.dumps(calendars), encoding="utf8")
    parts = []
    for period in pd.period_range(days[0], days[-1], freq='Q'):
        block = [d for d in days if str(period.start_time.date()) <= d <= str(period.end_time.date())]
        if not block:
            continue
        part = folder / (block[0] + "_" + block[-1] + ".parquet")
        # The bootstrap import may already have populated a dated all-market cache.
        if not part.is_file() and folder.name == "formal-all":
            cached = sorted(folder.parent.glob("formal-*/" + part.name))
            if cached:
                parts.append(cached[0])
                continue
        parts.append(part)
        if part.is_file():
            continue
        print(period, block[0], block[-1], "loading", flush=True)
        snap = _snapshots(api, config.exchanges, block, set())
        frame = _daily(api, snap, block)
        if frame.volume.notna().groupby([frame.exchange, frame.trade_date]).sum().eq(0).any():
            raise ValueError("Missing GM exchange/day prices in " + str(period))
        cols = ["exchange", "product", "contract_code", "delivery_month", "listed_on", "last_trade_date",
                "multiplier", "price_tick", "symbol", "available_at", "source", "margin_ratio", "trade_date",
                "is_suspended", "upper_limit", "lower_limit", "open", "high", "low", "close", "settle_price",
                "pre_settle", "volume", "position", "amount"]
        tmp = part.with_suffix(".tmp")
        frame[cols].to_parquet(tmp, index=False)
        tmp.replace(part)
        print(period, len(frame), "contracts x days", int(frame.margin_ratio.le(0).sum()), "nonpositive margins", flush=True)
    return parts, calendars


def assemble(config, parts, calendars, root):
    """Normalize reusable CZCE vendor symbols using their dated delivery year."""
    import os
    from uuid import uuid4
    from dataclasses import replace
    from .market_data import load_market_data, load_opening_prices

    root = Path(root)
    if root.exists():
        raise FileExistsError(root)
    tmp = root.with_name("." + root.name + "-" + uuid4().hex)
    tmp.mkdir(parents=True)
    (tmp / ".formal-snapshot").write_text("FuturesQuant\n", encoding="utf8")
    frame = pd.concat([pd.read_parquet(part) for part in parts], ignore_index=True)
    mask = frame.exchange.eq("CZCE") & frame.contract_code.str.fullmatch("[A-Z]+[0-9]{3}")
    frame.loc[mask, "contract_code"] += "-" + frame.loc[mask, "delivery_month"].str[:4]
    if frame.duplicated(["exchange", "contract_code", "trade_date"]).any():
        raise ValueError("Overlapping GM history blocks")
    summary = dict(first=frame.trade_date.min(), last=frame.trade_date.max(), trading_days=frame.trade_date.nunique(),
                   products=frame.groupby(["exchange", "product"]).ngroups,
                   contracts=frame.groupby(["exchange", "contract_code"]).ngroups,
                   daily_bars=int(frame.volume.notna().sum()), missing_daily_bars=int(frame.volume.isna().sum()),
                   exchanges=sorted(frame.exchange.unique().tolist()), scope="all")
    prices = ["open", "high", "low", "close"]
    bad = (frame.low.gt(frame[["open", "close", "high"]].min(axis=1))
           | frame.high.lt(frame[["open", "close", "low"]].max(axis=1))
           | (frame.volume.gt(0) & (frame[prices].isna() | frame[prices].le(0)).any(axis=1)))
    summary["excluded_ohlc"] = int(bad.sum())
    frame.loc[bad].to_parquet(tmp / "excluded_ohlc.parquet", index=False)
    frame.loc[bad, prices] = float("nan")
    tables = _tables(frame, calendars, config.gm.commission_ratio)
    summary["trading_rows"] = int(tables["bars"].status.eq("trading").sum())
    del frame
    for key, table in tables.items():
        table.to_parquet(tmp / (key + ".parquet"), index=False)
    del tables
    check = replace(config, tables={k: tmp / (k + ".parquet") for k in config.tables},
                    openings=tmp / "openings.parquet")
    load_opening_prices(check, load_market_data(check))
    (tmp / 'snapshot.json').write_text(json.dumps(summary, indent=2), encoding="utf8")
    os.rename(tmp, root)
    return summary


def sync_formal(config, profile, start, end, destination=None, api=None):
    from uuid import uuid4
    from .config import read_config
    import yaml
    base = config.output_dir.parent.parent / "gm"
    root = Path(destination or base / ("formal-" + uuid4().hex)).resolve()
    from .formal import today
    if start > config.formal.warmup_start or end > today():
        raise ValueError("请从预热开始日或更早同步，结束日不得晚于今天")
    parts, calendars = fetch_parts(config, base / ".parts" / "formal-all", start, end, api)
    summary = assemble(config, parts, calendars, root)
    fund_info = None
    try:
        from .gm_fundamentals import sync_snapshot_fundamentals
        fund_info = sync_snapshot_fundamentals(root, api=api, include_rankings=False)
        if fund_info.get("rows", 0) > 0:
            summary["fundamentals_rows"] = fund_info["rows"]
            summary["fundamentals_fields"] = fund_info["fields"]
    except Exception as exc:  # noqa: BLE001
        summary["fundamentals_warning"] = str(exc)
        fund_info = None
    raw = read_config(profile)
    raw["formal"].pop("review_end", None)
    raw["research"]["validation_end"] = str(config.validation_end)
    raw["data"].update(version="gm-daily-formal-" + root.name)
    for key in (*config.tables, "openings"):
        raw["data"][key] = key + ".parquet"
    for key in ("fundamentals", "cash_settlements"):
        if getattr(config, key):
            raw["data"][key] = str(getattr(config, key))
    if fund_info and fund_info.get("rows", 0) > 0:
        raw["data"]["fundamentals"] = "fundamentals.parquet"
    for key in ("report", "seed_library"):
        if getattr(config.agent, key):
            raw["agent"][key] = str(getattr(config.agent, key))
    raw["output_dir"] = str(config.output_dir)
    path = root / "futures.yaml"
    path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf8")
    return dict(summary, config=str(path))
