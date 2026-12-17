"""Trading-day boundaries shared by the research UI and its worker process."""

from dataclasses import replace
from datetime import date
from functools import lru_cache

from .config import FuturesConfig


BOUNDARIES = ("start_date", "train_end", "validation_end", "test_end")


def window_dates(config: FuturesConfig) -> dict:
    dates = {key: value.isoformat() if (value := getattr(config, key)) else None for key in BOUNDARIES}
    if config.formal:
        dates["horizon"] = config.label_horizon_days
    return dates


@lru_cache(maxsize=12)
def _pairs(path, exchanges, size, mtime_ns):
    # Size and mtime invalidate the calendar on snapshot replacement. Only
    # distinct dates are kept, never the full quotes or a training panel.
    import pandas as pd

    fields = ["exchange", "trade_date"]
    if path.suffix.lower() == ".csv":
        frames = pd.read_csv(path, encoding="utf-8-sig", usecols=fields, dtype=str, chunksize=100_000)
    else:
        from pyarrow.parquet import ParquetFile
        frames = (batch.to_pandas() for batch in ParquetFile(path).iter_batches(columns=fields))
    result = set()
    for frame in frames:
        for exchange, day in frame[fields].drop_duplicates().itertuples(index=False, name=None):
            exchange = str(exchange).strip().upper()
            if exchange in exchanges:
                result.add((exchange, date.fromisoformat(str(day).strip())))
    return frozenset(result)


def trading_days(config: FuturesConfig) -> list[str]:
    """Only offer sessions with corresponding data from the configured exchanges."""
    def pairs(name):
        path = config.tables[name]
        info = path.stat()
        return _pairs(path, config.exchanges, info.st_size, info.st_mtime_ns)

    try:
        days = {day for _, day in pairs("bars") & pairs("sessions")
                if config.formal or ((config.start_date is None or config.start_date <= day)
                and (config.end_date is None or day <= config.end_date))}
        return [day.isoformat() for day in sorted(days)]
    except (KeyError, ValueError, OSError, TypeError) as exc:
        raise ValueError("无法读取行情和交易日历，请检查快照中的 exchange、trade_date 两列") from exc


def apply_window(config: FuturesConfig, values: dict, *, mining=False, supervised=False, gm=False) -> FuturesConfig:
    """Create an isolated config, keeping the original files available for rolling lookbacks."""
    if config.formal:
        horizon = values.get("horizon", config.label_horizon_days)
        if (set(values) - {"horizon"} != set(BOUNDARIES)
                or type(horizon) is not int or horizon not in (1, 5, 10, 20)):
            raise ValueError("正式划分需要训练开始、训练截止、验证截止、测试截止和有效预测周期")
        try:
            a, b, c, d = (date.fromisoformat(values[k]) for k in BOUNDARIES)
        except (TypeError, ValueError) as exc:
            raise ValueError("请使用有效的正式研究日期") from exc
        if not config.formal.warmup_start < a <= b < c < d:
            raise ValueError("须依次划分训练、验证和封存测试，保留训练前的指标预热数据")
        return replace(config, start_date=a, train_end=b, validation_end=c, test_end=d, end_date=d,
                       label_horizon_days=horizon)
    if set(values) != set(BOUNDARIES):
        raise ValueError("请完整指定训练开始日、训练截止日、验证截止日和测试截止日")
    days = trading_days(config)
    try:
        start, train, valid, test = [days.index(values[key]) for key in BOUNDARIES]
    except ValueError as exc:
        raise ValueError("所选日期不在当前快照的交易日中，请重新加载配置") from exc
    if not start <= train < valid < test:
        raise ValueError("请按时间顺序划分训练、验证、测试集，每段至少保留一个交易日")
    if mining:
        # One session to enter, then the configured holding period before exit.
        minimum = (config.agent.min_validation_days if supervised else 1) + config.label_horizon_days + 1
        if valid - train < minimum:
            raise ValueError(f"挖掘至少需要 {minimum} 个验证交易日（含入场和持有期）")
        if train - start + 1 <= config.label_horizon_days:
            raise ValueError("训练区间过短，请预留足够的交易日以形成收益标签")
    if gm and test - valid < 2:
        raise ValueError("掘金回测至少需要两个测试交易日")
    dates = {key: date.fromisoformat(value) for key, value in values.items()}
    return replace(config, **dates, end_date=dates["test_end"])
