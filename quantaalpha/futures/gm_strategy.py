"""Isolated callback module. Only launched by the GM test-window runner."""
import json
import math
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from .gm_data import credentials
from .portfolio import AccountSnapshot, plan_portfolios
from .research import _write_json


def _root():
    return Path(os.environ["FQ_GM_RUN"])


def _load(name):
    return json.loads((_root() / name).read_text(encoding="utf-8"))


def _value(obj, name, default=None):
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)


def _request_name():
    return os.environ.get("FQ_GM_REQUEST") or "gm_request.json"


def _prefix():
    try:
        req = _load(_request_name())
        return str(req.get("artifact_prefix") or "gm_")
    except Exception:
        return "gm_"


def _fail(reason):
    _write_json(_root() / f"{_prefix()}error.json", {"error": reason})
    raise RuntimeError(reason)


def init(context):
    from gm import api
    if context.mode != api.MODE_BACKTEST:
        _fail("Only MODE_BACKTEST is permitted")
    request = _load(_request_name())
    phase = str(request.get("phase") or "test")
    if phase not in ("test", "validation"):
        _fail(f"Unsupported GM backtest phase: {phase}")
    context.fq_phase = phase
    context.fq_prefix = str(request.get("artifact_prefix") or "gm_")
    context.fq_meta = {
        k: request[k] for k in ("candidate", "factor_name", "strategy_name", "expressions", "start", "end", "rebalance_every")
        if k in request
    }
    cfg_path = Path(request["config_path"]) if request.get("config_path") else (_root() / "config.json")
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    context.fq_rebalance_every = max(1, int(request.get("rebalance_every") or raw.get("label_horizon_days") or 1))
    context.fq_meta["rebalance_every"] = context.fq_rebalance_every
    context.fq_config = SimpleNamespace(portfolio=SimpleNamespace(**raw["portfolio"]),
                                        max_gross_leverage=raw["max_gross_leverage"],
                                        max_margin_fraction=raw["max_margin_fraction"])
    pred_path = Path(request["predictions_path"]) if request.get("predictions_path") else (_root() / "predictions.parquet")
    cand_path = Path(request["candidates_path"]) if request.get("candidates_path") else (_root() / "contract_candidates.parquet")
    scores = pd.read_parquet(pred_path)
    scores = scores.loc[scores.phase.eq(phase)]
    context.fq_scores = dict(tuple(scores.groupby("trade_date")))
    context.fq_sorted_dates = sorted(context.fq_scores)
    context.fq_date_index = {d: idx for idx, d in enumerate(context.fq_sorted_dates)}
    quotes = pd.read_parquet(cand_path)
    context.fq_candidates = dict(tuple(quotes.loc[quotes.trade_date.isin(context.fq_scores)].groupby("trade_date")))
    context.fq_symbols = request["symbols"]
    context.fq_contract_ids = {v.upper(): k for k, v in context.fq_symbols.items()}
    context.fq_orders, context.fq_fills, context.fq_equity, context.fq_decisions = [], [], [], []
    context.fq_rejections = 0
    context.fq_rebalance_days = 0
    context.fq_roll_events = 0
    syms = list(context.fq_symbols.values())
    for i in range(0, len(syms), 200):
        api.subscribe(symbols=",".join(syms[i:i + 200]), frequency="1d", count=1)
    api.schedule(schedule_func=rebalance, date_rule="1d", time_rule=request["decision_time"])


def _build_roll_only_orders(positions, day_scores, day_candidates, symbols):
    """On non-rebalance days, hold positions untouched except rolling switching/expiring contracts."""
    if not positions:
        return []
    # Map each contract_id -> (product_id, eligible) from today's candidates table
    cand_info = {}
    if day_candidates is not None and not day_candidates.empty:
        for row in day_candidates[["contract_id", "product_id", "eligible"]].itertuples(index=False):
            cand_info[row.contract_id] = (row.product_id, bool(row.eligible))
    # Map each product_id -> active dominant contract (leg_a) from today's scores
    dom_by_product = {}
    if day_scores is not None and not day_scores.empty and "leg_a" in day_scores.columns:
        for row in day_scores[["product_id", "leg_a", "eligible"]].itertuples(index=False):
            if pd.notna(row.leg_a) and bool(row.eligible):
                dom_by_product[row.product_id] = str(row.leg_a)

    orders = []
    for contract_id, net_lots in sorted(positions.items()):
        if not net_lots:
            continue
        info = cand_info.get(contract_id)
        if info is None:
            # Held contract no longer in active candidate table -> close to avoid delivery/delisting
            close_side = "sell" if net_lots > 0 else "buy"
            orders.append(SimpleNamespace(contract_id=contract_id, side=close_side, action="close", lots=abs(int(net_lots))))
            continue
        product_id, still_eligible = info
        new_dom = dom_by_product.get(product_id)
        needs_roll = (not still_eligible) or (new_dom is not None and new_dom != contract_id and new_dom in symbols)
        if not needs_roll:
            continue
        close_side = "sell" if net_lots > 0 else "buy"
        open_side = "buy" if net_lots > 0 else "sell"
        lots = abs(int(net_lots))
        orders.append(SimpleNamespace(contract_id=contract_id, side=close_side, action="close", lots=lots))
        if new_dom and new_dom != contract_id and new_dom in symbols:
            new_info = cand_info.get(new_dom)
            if new_info is None or new_info[1]:
                orders.append(SimpleNamespace(contract_id=new_dom, side=open_side, action="open", lots=lots))
    return orders


def rebalance(context):
    from gm import api
    if context.mode != api.MODE_BACKTEST:
        _fail("Invalid GM execution mode")
    day = context.now.date()
    if day not in context.fq_scores or str(day) in context.fq_decisions:
        return
    cash = context.account().cash
    nav, available = float(_value(cash, "nav")), float(_value(cash, "available"))
    context.fq_equity.append(dict(trade_date=str(day), phase=context.fq_phase, equity=nav, available_cash=available))
    if day == max(context.fq_scores):
        return  # No next bar inside the sealed window.
    positions = {}
    for p in api.get_position() or []:
        key, lots = _value(p, "symbol").upper(), int(_value(p, "volume"))
        if not lots:
            continue
        key = context.fq_contract_ids.get(key, key)
        if key not in context.fq_symbols or key in positions:
            _fail("Unmapped or hedged GM position. Cannot size a net portfolio.")
        positions[key] = lots if _value(p, "side") == api.PositionSide_Long else -lots

    day_idx = context.fq_date_index.get(day, 0)
    rebalance_every = getattr(context, "fq_rebalance_every", 1)
    is_rebalance_day = (rebalance_every <= 1) or (day_idx % rebalance_every == 0)
    if is_rebalance_day:
        account = AccountSnapshot(nav, max(available, 0), positions)
        plan = plan_portfolios(context.fq_scores[day], context.fq_candidates[day], context.fq_config, {day: account})
        order_rows = list(plan.orders.itertuples(index=False))
        context.fq_rebalance_days += 1
    else:
        order_rows = _build_roll_only_orders(positions, context.fq_scores[day], context.fq_candidates.get(day), context.fq_symbols)
        if order_rows:
            context.fq_roll_events += sum(1 for r in order_rows if r.action == "close")

    context.fq_decisions.append(str(day))
    for row in order_rows:
        symbol = context.fq_symbols[row.contract_id]
        context.fq_orders.append(dict(day=str(day), time=str(context.now), symbol=symbol, side=row.side,
                                      action=row.action, lots=int(row.lots)))
        api.order_volume(symbol=symbol, volume=int(row.lots),
                         side=api.OrderSide_Buy if row.side == "buy" else api.OrderSide_Sell,
                         position_effect=api.PositionEffect_Open if row.action == "open" else api.PositionEffect_Close,
                         order_type=api.OrderType_Market)


def on_order_status(context, order):
    from gm import api
    if _value(order, "status") == api.OrderStatus_Rejected:
        context.fq_rejections += 1


def on_execution_report(context, execrpt):
    from gm import api
    if _value(execrpt, "exec_type") != api.ExecType_Trade:
        return
    context.fq_fills.append({k: _value(execrpt, k) for k in
                             ("symbol", "created_at", "price", "volume", "side", "position_effect", "commission")})


def on_error(context, code, info):
    _fail(f"GM SDK error {int(code)}")


def on_backtest_finished(context, indicator):
    metrics = {}
    for key in ("pnl_ratio", "pnl_ratio_annual", "max_drawdown", "sharpe_ratio", "win_ratio",
                "open_count", "close_count", "win_count", "lose_count"):
        value = _value(indicator, key)
        if value is not None and math.isfinite(float(value)):
            metrics[key] = float(value)
    if "pnl_ratio" not in metrics:
        _fail("GM did not return pnl_ratio")
    prefix = getattr(context, "fq_prefix", "gm_")
    phase = getattr(context, "fq_phase", "test")
    meta = getattr(context, "fq_meta", {})
    _, strategy = credentials(backtest=True)
    _write_json(_root() / f"{prefix}orders.json", context.fq_orders)
    _write_json(_root() / f"{prefix}fills.json", context.fq_fills)
    _write_json(_root() / f"{prefix}equity.json", context.fq_equity)
    report_payload = {
        **meta,
        "indicator": metrics,
        "decision_dates": context.fq_decisions,
        "order_count": len(context.fq_orders),
        "fill_count": len(context.fq_fills),
        "rejections": context.fq_rejections,
        "rebalance_every": getattr(context, "fq_rebalance_every", 1),
        "rebalance_days": getattr(context, "fq_rebalance_days", len(context.fq_decisions)),
        "roll_events": getattr(context, "fq_roll_events", 0),
        "engine": "gm.MODE_BACKTEST",
        "phase": phase,
        "strategy_id": strategy,
    }
    _write_json(_root() / f"{prefix}report.json", report_payload)


def main():
    from gm import api
    if len(sys.argv) != 1:
        raise ValueError("The isolated GM worker accepts no command line overrides")
    request = _load(_request_name())
    token, strategy = credentials(backtest=True)
    api.set_token(token)
    api.run(strategy_id=strategy, filename="quantaalpha.futures.gm_strategy", mode=api.MODE_BACKTEST,
            token=token, backtest_start_time=request["start"] + " 00:00:00",
            backtest_end_time=request["end"] + " 23:59:59", backtest_adjust=api.ADJUST_NONE,
            backtest_initial_cash=request["initial_cash"], backtest_commission_ratio=request["commission_ratio"],
            backtest_slippage_ratio=request["slippage_ratio"], backtest_match_mode=0)


if __name__ == "__main__":
    try:
        main()
    except Exception as err:
        err_file = _root() / f"{_prefix()}error.json"
        if not err_file.exists():
            _write_json(err_file, {"error": f"{type(err).__name__}: {err}"})
        sys.exit(1)
