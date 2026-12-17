"""Expanding-window development and a frozen final futures evaluation."""

from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from quantaalpha.futures.config import FuturesConfig
from quantaalpha.futures.factors import FactorPanel


@dataclass
class TrainingResult:
    predictions: pd.DataFrame
    folds: list[dict]
    models: dict[str, dict]
    validation_metrics: dict
    test_metrics: dict | None
    selection: dict


def _fit(train, target, settings, seed):
    medians = train.median().dropna()
    if medians.empty:
        raise ValueError("No factors have valid observations in the training fold")
    fitted = train[list(medians.index)].fillna(medians)
    centers = fitted.mean()
    scales = fitted.std(ddof=0).replace(0, 1)
    matrix = ((fitted - centers) / scales).to_numpy()
    y = target.to_numpy()
    state = {
        "kind": settings.model, "factors": list(medians.index),
        "medians": medians.to_dict(), "centers": centers.to_dict(), "scales": scales.to_dict(),
        "seed": seed,
    }

    def transform(values):
        return ((values[state["factors"]].fillna(medians) - centers) / scales).to_numpy()

    if settings.model == "ridge":
        mean = float(y.mean())
        alpha = settings.ridge_alpha
        if alpha == 0:
            values = np.linalg.lstsq(matrix, y - mean, rcond=None)[0]
        else:
            gram = matrix.T @ matrix + alpha * np.eye(matrix.shape[1])
            values = np.linalg.solve(gram, matrix.T @ (y - mean))
        state.update(intercept=mean, coefficients=values.tolist(), alpha=alpha)
        return state, lambda values_to_score: mean + transform(values_to_score) @ values

    import lightgbm as lgb

    params = {
        "objective": "regression", "verbosity": -1, "num_threads": 1,
        "deterministic": True, "force_col_wise": True, "seed": seed,
        "min_data_in_leaf": settings.min_leaf_samples,
    }
    if settings.model == "qlib":
        return _qlib_fit(fitted, target, state, params, settings.boosting_rounds, lgb)

    model = lgb.train(params, lgb.Dataset(matrix, label=y), num_boost_round=settings.boosting_rounds)
    state.update(model=model.model_to_string(), lightgbm_version=lgb.__version__, parameters=params)
    return state, lambda values_to_score: model.predict(transform(values_to_score), num_threads=1)


def _qlib_fit(fitted, target, state, params, rounds, lgb):
    """Use Qlib's in-memory handler, LGBModel dataset conversion and inference for each purged fold."""
    import sys
    from contextlib import redirect_stdout
    import qlib
    from qlib.data.dataset import DatasetH
    from qlib.data.dataset.handler import DataHandlerLP
    with redirect_stdout(sys.stderr):  # Qlib prints optional model availability on first import.
        from qlib.contrib.model.gbdt import LGBModel

    def dataset(features, segment, y=None):
        parts = {"feature": features}
        if y is not None:
            parts["label"] = y.rename("LABEL0").to_frame()
        handler = DataHandlerLP.from_df(pd.concat(parts, axis=1))
        return DatasetH(handler=handler, segments={segment: (None, None)})

    model = LGBModel(num_boost_round=rounds, early_stopping_rounds=0, **params)
    # LGBModel.fit starts the global Qlib recorder. Use its prepared dataset and the same
    # booster directly so parallel tasks keep their own artifacts, without global MLflow state.
    train_set, _ = model._prepare_data(dataset(fitted, "train", target))[0]
    model.model = lgb.train(model.params, train_set, num_boost_round=rounds)
    state.update(qlib_version=qlib.__version__, lightgbm_version=lgb.__version__, parameters=model.params,
                 model=model.model.model_to_string(), adapter="DatasetH/LGBModel", transform="median_fill")

    def predict(values):
        data = values[state["factors"]].fillna(state["medians"])
        return model.predict(dataset(data, "test")).reindex(values.index).to_numpy()
    return state, predict


def _correlation(left, right):
    if len(left) < 2 or left.nunique() < 2 or right.nunique() < 2:
        return None
    return float(left.corr(right))


def _metrics(predictions, labels):
    scored = predictions.loc[predictions["score"].notna(), "score"]
    targets = labels.reindex(scored.index)
    observed = targets["label"].dropna().rename("label").to_frame().join(scored)
    rank_ic, daily_ic = [], []
    for _, group in observed.groupby(level="datetime"):
        ic = _correlation(group["score"], group["label"])
        if ic is not None:
            daily_ic.append(ic)
        value = _correlation(group["score"].rank(), group["label"].rank())
        if value is not None:
            rank_ic.append(value)
    time_series_ic = []
    for _, group in observed.groupby(level="instrument"):
        value = _correlation(group["score"], group["label"])
        if value is not None:
            time_series_ic.append(value)
    return {
        "scored_samples": len(scored), "evaluated_samples": len(observed),
        "mean_daily_rank_ic": float(np.mean(rank_ic)) if rank_ic else None,
        "rank_ic_days": len(rank_ic),
        "mean_daily_ic": float(np.mean(daily_ic)) if daily_ic else None,
        "daily_rank_icir": float(np.mean(rank_ic) / np.std(rank_ic, ddof=1))
        if len(rank_ic) > 1 and np.std(rank_ic, ddof=1) > 0 else None,
        "daily_icir": float(np.mean(daily_ic) / np.std(daily_ic, ddof=1))
        if len(daily_ic) > 1 and np.std(daily_ic, ddof=1) > 0 else None,
        "mean_instrument_ic": float(np.mean(time_series_ic)) if time_series_ic else None,
        "time_series_ic_instruments": len(time_series_ic),
        "mean_absolute_error": float((observed["score"] - observed["label"]).abs().mean()) if len(observed) else None,
    }


def _training_candidates(settings):
    yield settings
    if settings.model == "ridge":
        for alpha in dict.fromkeys(settings.ridge_alpha_grid):
            if alpha != settings.ridge_alpha:
                yield replace(settings, ridge_alpha=alpha)
    else:
        for rounds in dict.fromkeys(settings.boosting_round_grid):
            if rounds != settings.boosting_rounds:
                yield replace(settings, boosting_rounds=rounds)


def _selection_key(metrics, criterion):
    ic = metrics[criterion]
    mae = metrics["mean_absolute_error"]
    return (ic is not None, ic if ic is not None else 0, -mae if mae is not None else -np.inf)


def train_futures_panel(
    panel: FactorPanel, labels: pd.DataFrame, config: FuturesConfig, *, include_test: bool, test_only: bool = False,
) -> TrainingResult:
    if config.train_end is None or config.validation_end is None or config.test_end is None:
        raise ValueError("Set research.train_end, validation_end and test_end before running futures research")
    if config.formal and include_test and not test_only:
        raise ValueError("正式研究不能在训练阶段计算测试期指标")
    samples = panel.samples
    days = samples["trade_date"]
    validation_days = sorted(days.loc[days.gt(config.train_end) & days.le(config.validation_end)].unique())
    test_mask = days.gt(config.validation_end) & days.le(config.test_end)
    test_begin = pd.Timestamp(config.validation_end, tz="Asia/Shanghai") + pd.Timedelta(days=1)
    if not validation_days:
        raise ValueError("No futures observations in the configured development validation window")
    if include_test and not test_mask.any():
        raise ValueError("No futures observations in the configured sealed test window")

    template = samples[[
        "trade_date", "decision_at", "exchange", "product_id", "instrument", "group",
        "leg_a", "leg_b", "eligible", "factor_valid", "effective_at", "target_trade_date", "target_session",
    ]].copy()
    template["score"] = np.nan
    template["phase"] = ""
    template["fold"] = ""
    label_ready = labels["label_available_at"]
    exits_in_development = labels["scheduled_exit_trade_date"].le(config.validation_end)
    development_labels = labels.loc[exits_in_development & label_ready.lt(test_begin)]
    train_valid = samples["factor_valid"] & labels["label"].notna() & exits_in_development
    width = config.training.validation_block_days

    def score_block(block, phase, name, cutoff, settings, predictions, folds, fitted):
        first_date = days.loc[block].min()
        fit_rows = train_valid & days.lt(first_date) & label_ready.lt(cutoff)
        if config.formal:
            fit_rows &= (labels["scheduled_exit_at"].lt(cutoff) & labels["exit_at"].lt(cutoff)
                         & labels["scheduled_exit_trade_date"].lt(first_date))
        score_rows = block & samples["factor_valid"]
        predictions.loc[block, "phase"] = phase
        predictions.loc[block, "fold"] = name
        detail = {
            "fold": name, "phase": phase, "score_start": first_date, "score_end": days.loc[block].max(),
            "fit_as_of": cutoff, "train_samples": int(fit_rows.sum()),
            "last_train_date": days.loc[fit_rows].max() if fit_rows.any() else None,
            "last_train_label_available_at": label_ready.loc[fit_rows].max() if fit_rows.any() else None,
            "purged_unavailable_labels": int((train_valid & days.lt(first_date) & ~label_ready.lt(cutoff)).sum()),
            "scored_samples": 0,
        }
        folds.append(detail)
        if detail["train_samples"] < settings.min_train_samples:
            detail["status"] = "insufficient_training_samples"
            return
        training = panel.values.loc[fit_rows]
        if int(training.notna().any().sum()) < config.factors.min_valid_factors:
            detail["status"] = "insufficient_training_factors"
            return
        state, predict = _fit(training, labels.loc[fit_rows, "label"], settings, config.seed)
        fitted[name] = state
        active_factor = panel.values[state["factors"]].notna().sum(axis=1).ge(config.factors.min_valid_factors)
        score_rows &= active_factor
        if score_rows.any():
            predictions.loc[score_rows, "score"] = predict(panel.values.loc[score_rows])
        detail["status"] = "fitted"
        detail["scored_samples"] = int(score_rows.sum())

    if test_only:
        predictions, folds, fitted = template.copy(), [], {}
        score_block(test_mask, "test", "test_frozen", test_begin, config.training, predictions, folds, fitted)
        selected = predictions.loc[test_mask]
        if selected["score"].isna().all():
            raise ValueError("冻结模型无法形成有效信号")
        return TrainingResult(selected, folds, fitted, {"scored_samples": 0}, None, {"frozen": True})

    criterion = "mean_daily_rank_ic" if config.portfolio.strategy == "cross_sectional" else "mean_instrument_ic"
    candidates = []
    best_key = None
    winner = None
    for candidate_number, settings in enumerate(_training_candidates(config.training)):
        predictions, folds, fitted = template.copy(), [], {}
        for start in range(0, len(validation_days), width):
            block = days.isin(validation_days[start:start + width])
            cutoff = samples.loc[block, "decision_at"].min()
            if config.formal:
                # Purge labels that would resolve during the first scoring day, too.
                before = config.train_end if start == 0 else validation_days[start - 1]
                cutoff = pd.Timestamp(before, tz="Asia/Shanghai") + pd.Timedelta(days=1)
            score_block(block, "validation", f"validation_{start // width + 1:03d}", cutoff, settings, predictions, folds, fitted)
        validation = predictions.loc[predictions["phase"].eq("validation")]
        metrics = _metrics(validation, development_labels)
        parameters = {"ridge_alpha": settings.ridge_alpha} if settings.model == "ridge" else {
            "boosting_rounds": settings.boosting_rounds,
        }
        candidates.append({"candidate": candidate_number, "parameters": parameters, "validation": metrics})
        key = (metrics["scored_samples"] > 0, *_selection_key(metrics, criterion))
        if best_key is None or key > best_key:
            best_key = key
            winner = (candidate_number, settings, predictions, folds, fitted, metrics)

    candidate_number, settings, predictions, folds, fitted, validation_metrics = winner
    if not validation_metrics["scored_samples"]:
        raise ValueError("No development predictions were produced; check factor coverage and minimum training samples")

    test_metrics = None
    if include_test:
        # The same pre-test model serves the entire held-out window.
        score_block(test_mask, "test", "test_frozen", test_begin, settings, predictions, folds, fitted)
        test_predictions = predictions.loc[predictions["phase"].eq("test")]
        test_metrics = _metrics(test_predictions, labels)
        if not test_metrics["scored_samples"]:
            raise ValueError("No sealed-test predictions were produced; check the held-out window and factor coverage")

    factor_validation = []
    development = samples["eligible"] & days.isin(validation_days)
    for factor in panel.values:
        diagnostics = _metrics(panel.values.loc[development, factor].rename("score").to_frame(), development_labels)
        signal = diagnostics[criterion]
        direction = "positive" if signal is not None and signal > 0 else "negative" if signal is not None and signal < 0 else None
        factor_validation.append({"factor": factor, "development_direction": direction, **diagnostics})

    selection = {
        "criterion": criterion, "selected_candidate": candidate_number,
        "candidates": candidates, "factor_validation": factor_validation,
    }
    return TrainingResult(predictions.loc[predictions["phase"].ne("")], folds, fitted,
                          validation_metrics, test_metrics, selection)
