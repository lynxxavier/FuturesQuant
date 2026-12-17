"""Rich factor diagnostics, orthogonalized incremental IC, and hard statistical gates.

Moves statistical judgment from the LLM supervisor into deterministic rules while
giving the strong model rich economic diagnostics:
  - Yearly & sector IC stability
  - Tradable open-to-open multi-horizon IC decay (1/5/10/20d, excluding close->next_open gap)
  - Non-overlapping h-day staggered-tranche turnover & cost-adjusted Sharpe using raw returns
  - Roll-day return attribution
  - Orthogonalized incremental IC vs baseline + classic styles + prior library
  - Global multiple-testing haircut (full sqrt(2 * ln(N))) wired into hard gates
"""
from __future__ import annotations

import math
from collections import deque
from typing import Any

import numpy as np
import pandas as pd

from .formal import SECTORS


def _finite(value: Any, digits: int = 6) -> float | None:
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return round(num, digits) if math.isfinite(num) else None


def _daily_rank_ic_series(df: pd.DataFrame, score_col: str = "score", label_col: str = "label") -> pd.Series:
    """Compute cross-sectional Spearman RankIC per trade date."""
    out: dict[Any, float] = {}
    for dt, grp in df.groupby(level="datetime", sort=True):
        x, y = grp[score_col], grp[label_col]
        if x.nunique() > 1 and y.nunique() > 1:
            corr = x.rank().corr(y.rank())
            if pd.notna(corr) and math.isfinite(float(corr)):
                out[dt] = float(corr)
    return pd.Series(out, dtype=float)


def _orthogonalize_cross_section(df: pd.DataFrame, target_col: str, control_cols: list[str]) -> pd.Series:
    """Cross-sectionally regress ``target_col`` on ``control_cols`` per date and return residuals."""
    valid_controls = [c for c in control_cols if c in df.columns]
    if not valid_controls:
        return df[target_col].copy()

    residuals = pd.Series(np.nan, index=df.index, dtype=float)
    for _, grp in df.groupby(level="datetime", sort=False):
        sub = grp[[target_col, *valid_controls]].dropna()
        if len(sub) < len(valid_controls) + 3:
            continue
        y = sub[target_col].rank(pct=True).to_numpy(dtype=float)
        x_cols = [np.ones(len(sub), dtype=float)]
        for col in valid_controls:
            v = sub[col].rank(pct=True).to_numpy(dtype=float)
            if np.nanstd(v) > 1e-12:
                x_cols.append(v)
        if len(x_cols) == 1:
            residuals.loc[sub.index] = y - np.mean(y)
            continue
        X = np.column_stack(x_cols)
        beta, *_ = np.linalg.lstsq(X, y, rcond=None)
        resid = y - X @ beta
        residuals.loc[sub.index] = resid
    return residuals


def _open_to_open_forward_returns(
    panel_fields: pd.DataFrame,
    last_val: Any,
    horizon: int,
) -> pd.Series | None:
    """Compute strictly tradable h-day open-to-open forward return: adj_open[t+1+h] / adj_open[t+1] - 1.

    Signal is formed after day t close, enters at day t+1 open, and exits at day t+1+h open.
    Strictly excludes the untradable close_t -> open_{t+1} overnight gap and seals at last_val.
    """
    sealed = panel_fields.loc[panel_fields.index.get_level_values("datetime") <= last_val]
    if sealed.empty:
        return None
    if "adj_open" in sealed.columns and sealed["adj_open"].notna().any():
        ao = sealed["adj_open"].unstack("instrument").sort_index()
        entry_open = ao.shift(-1)
        exit_open = ao.shift(-(1 + horizon))
        fwd = (exit_open / entry_open.where(entry_open.gt(0))) - 1.0
        s = fwd.stack(future_stack=True).rename("fwd")
        s.index.names = ["datetime", "instrument"]
        return s.replace([np.inf, -np.inf], np.nan)
    if "return" in sealed.columns:
        # Fallback for minimal synthetic tests without adj_open: shift by 1 extra day to avoid same-night gap
        ret_wide = sealed["return"].unstack("instrument").sort_index().clip(lower=-0.95)
        fwd = (1.0 + ret_wide).rolling(horizon).apply(np.prod, raw=True).shift(-(horizon + 1)) - 1.0
        s = fwd.stack(future_stack=True).rename("fwd")
        s.index.names = ["datetime", "instrument"]
        return s.replace([np.inf, -np.inf], np.nan)
    return None


def _multi_horizon_decay(
    scores: pd.DataFrame,
    panel_fields: pd.DataFrame | None,
    horizons: tuple[int, ...] = (1, 5, 10, 20),
) -> dict[str, float | None]:
    """Compute Spearman RankIC of validation score against tradable 1/5/10/20d open-to-open returns."""
    if panel_fields is None or scores.empty:
        return {}
    last_val = scores.index.get_level_values("datetime").max()
    decay: dict[str, float | None] = {}
    for h in horizons:
        fwd_s = _open_to_open_forward_returns(panel_fields, last_val, h)
        if fwd_s is None or fwd_s.empty:
            decay[f"{h}d"] = None
            continue
        joined = scores[["score"]].join(fwd_s, how="inner").dropna()
        if len(joined) < 20:
            decay[f"{h}d"] = None
            continue
        ic_s = _daily_rank_ic_series(joined, "score", "fwd")
        decay[f"{h}d"] = _finite(ic_s.mean()) if len(ic_s) >= 5 else None
    return decay


def _newey_west_std(arr: np.ndarray, max_lag: int) -> float:
    """Bartlett-kernel Newey-West long-run daily std correcting for h-day overlapping autocorrelation."""
    n = len(arr)
    if n < 2:
        return 0.0
    centered = arr - float(np.mean(arr))
    gamma0 = float(np.dot(centered, centered) / (n - 1))
    var = gamma0
    for lag in range(1, min(max_lag, n - 1) + 1):
        weight = 1.0 - lag / (max_lag + 1.0)
        cov = float(np.dot(centered[lag:], centered[:-lag]) / (n - 1))
        var += 2.0 * weight * cov
    return math.sqrt(max(var, gamma0, 0.0))


def _turnover_and_cost_proxy(
    scores: pd.DataFrame,
    *,
    panel_fields: pd.DataFrame | None = None,
    horizon: int = 1,
    tail_fraction: float = 0.2,
    one_way_cost_bps: float = 2.0,
) -> dict[str, float | None]:
    """Estimate staggered h-day portfolio daily turnover and cost-adjusted net Sharpe.

    - Uses exact 1-day open-to-open returns on the h-tranche average weight vector ``W_t``
      whenever ``adj_open`` is available (eliminating multi-day overlap inflation).
    - Always uses unstandardized ``raw_label`` (when present) in fallback mode so cost bps
      and return units strictly match, dividing by ``horizon`` and applying Newey-West lag
      ``horizon - 1`` variance adjustment.
    """
    if scores.empty:
        return {
            "daily_turnover": None,
            "gross_ann_return": None,
            "net_ann_return": None,
            "net_sharpe": None,
        }

    h = max(1, int(horizon))
    cost_rate = one_way_cost_bps / 10000.0
    last_val = scores.index.get_level_values("datetime").max()
    exact_1d = (
        _open_to_open_forward_returns(panel_fields, last_val, 1)
        if panel_fields is not None and "adj_open" in panel_fields.columns and panel_fields["adj_open"].notna().any()
        else None
    )
    ret_col = "raw_label" if "raw_label" in scores.columns and scores["raw_label"].notna().any() else "label"

    tranche_queue: deque[dict[str, float]] = deque(maxlen=h)
    prev_portfolio: dict[str, float] = {}
    turnovers: list[float] = []
    gross_rets: list[float] = []
    net_rets: list[float] = []
    used_exact_1d = False

    exact_by_day: dict[Any, dict[str, float]] = {}
    if exact_1d is not None and not exact_1d.empty:
        for dt, grp in exact_1d.dropna().groupby(level="datetime", sort=False):
            exact_by_day[dt] = {
                str(inst): float(val)
                for inst, val in zip(grp.index.get_level_values("instrument"), grp.to_numpy())
            }

    for dt, grp in scores.groupby(level="datetime", sort=True):
        s = grp["score"].dropna()
        y = grp[ret_col].reindex(s.index)
        valid = s.notna() & y.notna()
        s, y = s[valid], y[valid]
        n = len(s)
        if n < 5 or s.nunique() <= 1:
            continue
        k = max(1, int(math.floor(n * tail_fraction)))
        ranked = s.sort_values()
        short_names = list(ranked.index.get_level_values("instrument")[:k])
        long_names = list(ranked.index.get_level_values("instrument")[-k:])
        tranche: dict[str, float] = {}
        w_leg = 0.5 / k
        for name in long_names:
            tranche[str(name)] = tranche.get(str(name), 0.0) + w_leg
        for name in short_names:
            tranche[str(name)] = tranche.get(str(name), 0.0) - w_leg

        tranche_queue.append(tranche)
        active_n = len(tranche_queue)
        portfolio: dict[str, float] = {}
        for tr in tranche_queue:
            for inst, w in tr.items():
                portfolio[inst] = portfolio.get(inst, 0.0) + w / active_n

        all_keys = set(portfolio) | set(prev_portfolio)
        to = sum(abs(portfolio.get(inst, 0.0) - prev_portfolio.get(inst, 0.0)) for inst in all_keys)
        if prev_portfolio:
            turnovers.append(to)
        prev_portfolio = portfolio

        if dt in exact_by_day and exact_by_day[dt]:
            used_exact_1d = True
            day_r = exact_by_day[dt]
            gross = sum(w * day_r.get(inst, 0.0) for inst, w in portfolio.items())
            net = gross - to * cost_rate
            gross_rets.append(gross)
            net_rets.append(net)
        else:
            # Fallback: de-annualize overlapping h-day raw tranche return to per-day equivalent
            y_by_inst = {str(inst): float(val) for inst, val in zip(y.index.get_level_values("instrument"), y.to_numpy())}
            gross = sum(w * y_by_inst.get(inst, 0.0) for inst, w in tranche.items()) / h
            net = gross - to * cost_rate
            gross_rets.append(gross)
            net_rets.append(net)

    if len(net_rets) < 5:
        return {
            "daily_turnover": _finite(np.mean(turnovers), 4) if turnovers else None,
            "gross_ann_return": None,
            "net_ann_return": None,
            "net_sharpe": None,
        }
    g_arr = np.asarray(gross_rets, dtype=float)
    n_arr = np.asarray(net_rets, dtype=float)
    # If fallback mode used overlapping h-day tranche returns, correct std with Newey-West lag h-1
    if used_exact_1d or h == 1:
        std = float(np.std(n_arr, ddof=1))
    else:
        std = _newey_west_std(n_arr, max_lag=h - 1)
    sharpe = (float(np.mean(n_arr)) / std * math.sqrt(252.0)) if std > 1e-12 else None
    return {
        "daily_turnover": _finite(float(np.mean(turnovers)), 4) if turnovers else None,
        "gross_ann_return": _finite(float(np.mean(g_arr) * 252.0), 4),
        "net_ann_return": _finite(float(np.mean(n_arr) * 252.0), 4),
        "net_sharpe": _finite(sharpe, 3),
    }


def _roll_day_attribution(
    scores: pd.DataFrame,
    panel_fields: pd.DataFrame | None,
) -> dict[str, float | None]:
    """Measure whether predictive IC / returns are artificially concentrated on contract roll days."""
    if panel_fields is None or "is_roll_day" not in panel_fields.columns or scores.empty:
        return {"roll_day_ic": None, "non_roll_day_ic": None, "roll_day_return_share": None}
    ret_col = "raw_label" if "raw_label" in scores.columns and scores["raw_label"].notna().any() else "label"
    joined = scores[["score", ret_col]].rename(columns={ret_col: "label"}).join(panel_fields[["is_roll_day"]], how="left")
    joined["is_roll_day"] = joined["is_roll_day"].fillna(0.0)
    roll_rows = joined.loc[joined["is_roll_day"].gt(0.5)]
    non_roll_rows = joined.loc[joined["is_roll_day"].le(0.5)]

    roll_ic = _daily_rank_ic_series(roll_rows).mean() if len(roll_rows) >= 10 else None
    non_roll_ic = _daily_rank_ic_series(non_roll_rows).mean() if len(non_roll_rows) >= 10 else None

    z = joined.groupby(level="datetime")["score"].transform(
        lambda x: (x - x.mean()) / x.std() if x.std() and x.std() > 1e-12 else 0.0
    )
    contrib = (z * joined["label"]).fillna(0.0)
    total_abs = float(contrib.abs().sum())
    roll_abs = float(contrib.loc[joined["is_roll_day"].gt(0.5)].abs().sum())
    share = (roll_abs / total_abs) if total_abs > 1e-12 else None
    return {
        "roll_day_ic": _finite(roll_ic),
        "non_roll_day_ic": _finite(non_roll_ic),
        "roll_day_return_share": _finite(share, 4),
    }


def compute_rich_diagnostics(
    scores: pd.DataFrame,
    *,
    strategy: str = "cross_sectional",
    horizon: int = 1,
    reference: pd.DataFrame | None = None,
    panel_fields: pd.DataFrame | None = None,
    library_scores: dict[str, pd.Series] | None = None,
    total_trials: int = 1,
    one_way_cost_bps: float = 2.0,
) -> dict[str, Any]:
    """Compute comprehensive quant diagnostics for a validation score table."""
    if scores.empty:
        return {
            "days": 0, "samples": 0, "mean_rank_ic": None, "t_stat": None,
            "mt_adjusted_t_stat": None, "total_trials": max(1, int(total_trials)),
            "by_year": {}, "by_sector": {}, "ic_decay": {},
            "incremental_ic": None, "max_library_corr": None,
        }

    ic_series = _daily_rank_ic_series(scores) if strategy == "cross_sectional" else pd.Series(dtype=float)
    n_days = int(len(ic_series))
    mean_ic = float(ic_series.mean()) if n_days else None
    std_ic = float(ic_series.std(ddof=1)) if n_days > 1 else None
    icir = (mean_ic / std_ic) if (mean_ic is not None and std_ic and std_ic > 1e-12) else None
    # Adjust t-stat denominator for overlapping h-day IC autocorrelation via Newey-West lag h-1
    if mean_ic is not None and n_days > 1:
        ic_lr_std = _newey_west_std(ic_series.to_numpy(dtype=float), max_lag=max(0, int(horizon) - 1)) if horizon > 1 else (std_ic or 0.0)
        t_stat = (mean_ic / (ic_lr_std / math.sqrt(n_days))) if ic_lr_std > 1e-12 else None
    else:
        t_stat = None

    # Full multiple-testing penalty: sqrt(2 * ln(N)) using global historical + current trial count
    trials_n = max(1, int(total_trials))
    mt_penalty = math.sqrt(2.0 * math.log(trials_n)) if trials_n > 1 else 0.0
    mt_adjusted_t = (t_stat - mt_penalty) if t_stat is not None else None

    # By-year IC stability
    by_year: dict[str, dict[str, Any]] = {}
    if n_days:
        years = pd.to_datetime(ic_series.index).year
        for yr, grp in ic_series.groupby(years):
            by_year[str(int(yr))] = {"days": int(len(grp)), "rank_ic": _finite(grp.mean())}
    year_ics = [v["rank_ic"] for v in by_year.values() if v["rank_ic"] is not None]
    pos_year_ratio = (sum(1 for x in year_ics if x > 0) / len(year_ics)) if year_ics else None
    worst_year_ic = min(year_ics) if year_ics else None

    # By-sector IC stability
    groups = {p: group for group, symbols in SECTORS.items() for p in symbols.split()}
    prod = scores.index.get_level_values("instrument").astype(str).str.split(".").str[-1].str.upper()
    sec_labels = prod.map(lambda p: groups.get(p, "其他"))
    by_sector: dict[str, dict[str, Any]] = {}
    for sector in [*SECTORS, "其他"]:
        sub = scores.loc[sec_labels == sector]
        if len(sub) < 10:
            continue
        sec_ic_s = _daily_rank_ic_series(sub)
        if len(sec_ic_s) >= 5:
            by_sector[sector] = {
                "samples": int(len(sub)),
                "products": int(sub.index.get_level_values("instrument").nunique()),
                "rank_ic": _finite(sec_ic_s.mean()),
            }
    sec_ics = [v["rank_ic"] for v in by_sector.values() if v["rank_ic"] is not None]
    pos_sec_count = sum(1 for x in sec_ics if x > 0)
    pos_sec_ratio = (pos_sec_count / len(sec_ics)) if sec_ics else None

    # Incremental orthogonalized IC (neutralize against reference + classic momentum/carry/vol styles + nearest library)
    ctrl_df = scores[["score", "label"]].copy()
    control_cols: list[str] = []
    if reference is not None and not reference.empty:
        ctrl_df["ctrl_ref"] = reference["score"].reindex(ctrl_df.index)
        control_cols.append("ctrl_ref")
    if panel_fields is not None and not panel_fields.empty:
        if "return" in panel_fields.columns:
            mom20 = panel_fields["return"].groupby(level="instrument").transform(lambda s: s.rolling(20, min_periods=10).sum())
            vol20 = panel_fields["return"].groupby(level="instrument").transform(lambda s: s.rolling(20, min_periods=10).std())
            ctrl_df["ctrl_mom20"] = mom20.reindex(ctrl_df.index)
            ctrl_df["ctrl_vol20"] = vol20.reindex(ctrl_df.index)
            control_cols.extend(["ctrl_mom20", "ctrl_vol20"])
        if "term_structure" in panel_fields.columns:
            ctrl_df["ctrl_carry"] = panel_fields["term_structure"].reindex(ctrl_df.index)
            control_cols.append("ctrl_carry")

    max_lib_corr: float | None = None
    max_lib_name: str | None = None
    if library_scores:
        for lib_name, lib_series in library_scores.items():
            aligned = pd.concat([scores["score"].rename("a"), lib_series.rename("b")], axis=1).dropna()
            if len(aligned) >= 20 and aligned["a"].nunique() > 1 and aligned["b"].nunique() > 1:
                c = float(aligned["a"].rank().corr(aligned["b"].rank()))
                if math.isfinite(c) and (max_lib_corr is None or abs(c) > abs(max_lib_corr)):
                    max_lib_corr = round(c, 4)
                    max_lib_name = lib_name
        if max_lib_name is not None:
            ctrl_df["ctrl_lib_nearest"] = library_scores[max_lib_name].reindex(ctrl_df.index)
            control_cols.append("ctrl_lib_nearest")

    inc_ic: float | None = None
    if control_cols and strategy == "cross_sectional":
        ctrl_df["resid"] = _orthogonalize_cross_section(ctrl_df, "score", control_cols)
        resid_valid = ctrl_df[["resid", "label"]].dropna()
        if len(resid_valid) >= 20:
            resid_ic_s = _daily_rank_ic_series(resid_valid, "resid", "label")
            if len(resid_ic_s) >= 5:
                inc_ic = _finite(resid_ic_s.mean())

    ic_decay = _multi_horizon_decay(scores, panel_fields) if strategy == "cross_sectional" else {}
    cost_proxy = (
        _turnover_and_cost_proxy(scores, panel_fields=panel_fields, horizon=horizon, one_way_cost_bps=one_way_cost_bps)
        if strategy == "cross_sectional" else {}
    )
    roll_attr = _roll_day_attribution(scores, panel_fields) if strategy == "cross_sectional" else {}

    return {
        "days": n_days,
        "samples": int(len(scores)),
        "mean_rank_ic": _finite(mean_ic),
        "icir": _finite(icir, 4),
        "t_stat": _finite(t_stat, 3),
        "total_trials": trials_n,
        "mt_penalty": _finite(mt_penalty, 3),
        "mt_adjusted_t_stat": _finite(mt_adjusted_t, 3),
        "positive_day_ratio": _finite(float((ic_series > 0).mean()), 4) if n_days else None,
        "by_year": by_year,
        "positive_year_ratio": _finite(pos_year_ratio, 4),
        "worst_year_ic": _finite(worst_year_ic),
        "by_sector": by_sector,
        "positive_sector_count": pos_sec_count,
        "active_sector_count": len(sec_ics),
        "positive_sector_ratio": _finite(pos_sec_ratio, 4),
        "ic_decay": ic_decay,
        **cost_proxy,
        **roll_attr,
        "incremental_ic": inc_ic,
        "max_library_corr": max_lib_corr,
        "nearest_library_factor": max_lib_name,
    }


def evaluate_hard_gates(
    evidence: dict[str, Any],
    *,
    min_validation_days: int = 5,
    formal: bool = False,
    enforce_strict: bool | None = None,
) -> dict[str, Any]:
    """Deterministic statistical gatekeeper.

    Enforces strict statistical, multiple-testing, incremental, correlation,
    roll-attribution, and sector-breadth rules whenever validation has >= 40 days.
    In formal mode, missing diagnostic fields fail closed instead of silently skipping.
    """
    days = int(evidence.get("days") or 0)
    strict = bool(enforce_strict) if enforce_strict is not None else (days >= 40)

    checks: list[dict[str, Any]] = []

    def _add(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    _add("min_validation_days", days >= min_validation_days, f"{days} / {min_validation_days} 日")

    if strict:
        ic = evidence.get("mean_rank_ic")
        if ic is None:
            ic = evidence.get("quality")
        min_ic = 0.005 if formal else 0.002
        _add("min_rank_ic", ic is not None and ic >= min_ic, f"RankIC={ic} (门槛 >= {min_ic})")

        t_stat = evidence.get("t_stat")
        if days >= 60:
            min_t = 1.96 if days >= 120 else 1.5
            _add("min_t_stat", t_stat is not None and t_stat >= min_t, f"t={t_stat} (门槛 >= {min_t})")

        mt_t = evidence.get("mt_adjusted_t_stat")
        trials_n = int(evidence.get("total_trials") or 1)
        if days >= 120 and trials_n > 1:
            _add(
                "multiple_testing_t_stat",
                mt_t is not None and mt_t >= 0.0,
                f"多重检验折扣后 t={mt_t} (N={trials_n}, 门槛 >= 0.0)",
            )

        confirm_ic = evidence.get("second_half_ic")
        if days >= 40:
            _add("confirm_half_positive", confirm_ic is not None and confirm_ic > 0, f"后半段确认 IC={confirm_ic} (> 0)")

        inc_ic = evidence.get("incremental_ic")
        paired_delta = evidence.get("paired_ic_delta")
        if inc_ic is not None or paired_delta is not None:
            ok_inc = (inc_ic is not None and inc_ic > 0.001) or (paired_delta is not None and paired_delta > 0)
            _add("incremental_alpha", ok_inc, f"正交增量 IC={inc_ic}, 配对增量={paired_delta}")
        elif formal:
            _add("incremental_alpha", False, "缺少基准/风格正交增量诊断")

        base_corr = evidence.get("baseline_score_corr")
        lib_corr = evidence.get("max_library_corr")
        max_corr = max(
            (abs(c) for c in (base_corr, lib_corr) if c is not None),
            default=0.0,
        )
        _add("max_correlation", max_corr <= 0.80, f"最高相关 |ρ|={round(max_corr, 4)} (门槛 <= 0.80)")

        roll_share = evidence.get("roll_day_return_share")
        if roll_share is not None:
            _add("roll_day_concentration", roll_share <= 0.60, f"换月日贡献占比={roll_share} (门槛 <= 0.60)")
        elif formal:
            _add("roll_day_concentration", False, "缺少换月日归因诊断")

        active_sec = int(evidence.get("active_sector_count") or 0)
        pos_sec_ratio = evidence.get("positive_sector_ratio")
        if active_sec >= 4 and pos_sec_ratio is not None:
            _add("sector_breadth", pos_sec_ratio >= 0.50, f"正 IC 板块占比={pos_sec_ratio} (门槛 >= 0.50)")

    failed = [f"{c['name']}: {c['detail']}" for c in checks if not c["passed"]]
    return {
        "passed": len(failed) == 0,
        "strict": strict,
        "checks": checks,
        "failed_reasons": failed,
    }
