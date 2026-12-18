"""Time-series and cross-sectional primitives for indexed factor panels."""


def cross_section_rank(values, by="datetime", min_count=1):
    groups = values.groupby(by)
    ranks = groups.rank(pct=True)
    if min_count == 1:
        return ranks
    return ranks.where(groups.transform("count").ge(min_count))


def cross_section_demean(values, by="datetime", min_count=2):
    groups = values.groupby(by)
    demeaned = values - groups.transform("mean")
    if min_count <= 1:
        return demeaned
    return demeaned.where(groups.transform("count").ge(min_count))


def cross_section_zscore(values, by="datetime", min_count=2):
    groups = values.groupby(by)
    mean = groups.transform("mean")
    std = groups.transform("std")
    z = (values - mean) / std.where(std.gt(1e-12))
    if min_count <= 1:
        return z
    return z.where(groups.transform("count").ge(min_count))


def instrument_lag(values, periods):
    return values.groupby("instrument").shift(periods)
