"""Time-series and cross-sectional primitives for indexed factor panels."""


def cross_section_rank(values, by="datetime", min_count=1):
    groups = values.groupby(by)
    ranks = groups.rank(pct=True)
    if min_count == 1:
        return ranks
    return ranks.where(groups.transform("count").ge(min_count))


def instrument_lag(values, periods):
    return values.groupby("instrument").shift(periods)
