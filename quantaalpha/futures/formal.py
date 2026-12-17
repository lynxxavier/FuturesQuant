"""Formal windows: access checks, frozen batches and a per-project research log."""
import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

from .cache import fingerprint
from .windows import trading_days, window_dates


def today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def coverage(config, days=None):
    days = trading_days(config) if days is None else days
    w, a, b, c, d = map(str, (config.formal.warmup_start, config.start_date, config.train_end,
                             config.validation_end, config.test_end))
    warmup_days = sum(w <= day < a for day in days)
    counts = [sum(a <= day <= b for day in days), sum(b < day <= c for day in days),
              sum(c < day <= d for day in days)]
    issue = None
    if not days or date.fromisoformat(days[0]) > config.formal.warmup_start + timedelta(days=15):
        issue = "请先同步覆盖预热期的全市场快照"
    elif not warmup_days or counts[0] <= config.label_horizon_days:
        issue = "预热或训练交易日不足"
    elif counts[1] < config.agent.min_validation_days + config.label_horizon_days + 1:
        issue = "验证集未覆盖要求的有效交易日和持有期"
    elif config.validation_end > today() or not through(config.validation_end, days):
        issue = "行情尚未覆盖验证截止日"
    test = issue
    if not test and (config.test_end > today() or not through(config.test_end, days) or counts[2] < 2):
        test = "封存期尚未完整覆盖，请等待到期并同步行情"
    return dict(counts=counts, warmup_days=warmup_days, first=days[0] if days else None,
                last=days[-1] if days else None, development=issue, test=test)


def through(end, days):
    return bool(days) and date.fromisoformat(days[-1]) >= end - timedelta(days=7)


def snapshot_check(config, data, until):
    """Reject gaps even if both ends of the period have observations."""
    dates = data.sessions
    wanted = dates.loc[dates.trade_date.between(config.formal.warmup_start, until) & dates.is_open]
    bars = data.bars.loc[data.bars.status.eq("trading"), ["exchange", "trade_date"]].drop_duplicates()
    first = data.contracts.groupby("exchange").listed_on.min().to_dict()
    for exchange in config.exchanges:
        dates = set(bars.loc[bars.exchange.eq(exchange), "trade_date"])
        if not dates:
            raise ValueError(f"快照未覆盖交易所 {exchange}")
        # GFEX and INE calendars also contain dates before their first listed products.
        start = first.get(exchange, min(dates))
        expected = wanted.loc[wanted.exchange.eq(exchange) & wanted.trade_date.ge(start), "trade_date"]
        missing = set(expected) - dates
        if missing:
            raise ValueError(f"{exchange} 存在无有效日线的交易日 {min(missing)}，请补齐正式快照")


def guard(config, mode, *, winner=None, agent_mode=None):
    if not config.formal or mode == "sync":
        return
    if mode in ("simulation", "simulate", "pipeline"):
        raise ValueError("正式研究禁止本地模拟解封测试集，请使用获批候选和掘金回测")
    if mode == "gm" and not winner:
        raise ValueError("正式测试必须指定已通过主 Agent 终审的冻结候选")
    if mode == "agent" and (agent_mode or config.agent.mode) != "semi_auto":
        raise ValueError("正式研究要求半自动模式，由独立主 Agent 负责终审")
    if config.portfolio.strategy != "cross_sectional":
        raise ValueError("正式研究使用全市场横截面策略")
    if mode in ("gm", "agent", "research"):
        key = "test" if mode == "gm" else "development"
        issue = coverage(config)[key]
        if issue:
            raise ValueError(issue)


def audit_db(config):
    config.output_dir.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(config.output_dir / ".formal-audit.sqlite3", timeout=30)
    db.execute("""CREATE TABLE IF NOT EXISTS audit (
        id INTEGER PRIMARY KEY, ts TEXT NOT NULL, event TEXT NOT NULL, run TEXT NOT NULL,
        batch TEXT, first TEXT, last TEXT, horizon INTEGER, detail TEXT, UNIQUE(event,batch))""")
    return db


def _log(db, config, event, run, first, last, batch=None, detail=None):
    db.execute("INSERT INTO audit(ts,event,run,batch,first,last,horizon,detail) VALUES(?,?,?,?,?,?,?,?)",
               (datetime.now(timezone.utc).isoformat(), event, run, batch, str(first), str(last),
                config.label_horizon_days, json.dumps(detail or {}, ensure_ascii=False, sort_keys=True)))


def begin_access(config, run, *, development=False, test_ticket=None):
    """Serialize test openings and record any use of reviewed ranges in later research."""
    w = config.formal.warmup_start
    last = config.test_end if test_ticket else config.validation_end
    with closing(audit_db(config)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if development and db.execute(
            "SELECT 1 FROM audit WHERE event='reserved' AND first<=? AND last>=?",
            (str(last), str(w)),
        ).fetchone():
            raise ValueError("研究区间侵入已冻结方案的测试期，禁止用于开发")
        # Historical review observations must remain disqualified from new holdouts.
        seen = db.execute("SELECT event,run,first,last,horizon FROM audit WHERE event IN ('v2','test','development') "
                          "AND first<=? AND last>=?", (str(last), str(w))).fetchall()
        if any(e == "test" and (a <= str(config.validation_end) or h == config.label_horizon_days)
               for e, _, a, _, h in seen):
            raise ValueError("区间与已开启的封存测试重叠，禁止复用或回流开发")
        if test_ticket:
            if any(a <= str(last) and b > str(config.validation_end) for a, b in legacy_ranges(config)):
                raise ValueError("此前试点已使用该测试区间，请勿标为独立测试")
            if any(e in ("development", "v2") and b > str(config.validation_end) for e, _, _, b, _ in seen):
                raise ValueError("该测试期已被用于开发或复核，不能作为独立测试")
            _log(db, config, "test", run, config.validation_end + timedelta(days=1), last, test_ticket)
        elif development:
            overlaps = [r for e, r, a, _, _ in seen if e == "v2" and a <= str(last)]
            _log(db, config, "development", run, w, last, detail={"reused_reviews": overlaps})
            return overlaps


def save_decision(config, run, batch, decision, ticket):
    with closing(audit_db(config)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM audit WHERE event IN ('approved','rejected') AND batch=?", (batch,)).fetchone():
            raise ValueError("该任务已完成终审")
        if decision == "approved":
            if db.execute("SELECT 1 FROM audit WHERE event='test' AND first<=? AND last>?",
                          (str(config.test_end), str(config.validation_end))).fetchone():
                raise ValueError("封存测试已经开启，禁止追加候选")
            _log(db, config, "reserved", run, config.validation_end + timedelta(days=1),
                 config.test_end, batch)
        _log(db, config, decision, run, config.train_end + timedelta(days=1),
             config.validation_end, batch, {"ticket": fingerprint(ticket)})


def approved(config, source):
    ticket = source.get("formal_approval")
    if not ticket or ticket.get("run") != source.get("run_id"):
        raise ValueError("未找到 终审冻结凭证")
    with closing(audit_db(config)) as db:
        row = db.execute("SELECT detail FROM audit WHERE event='approved' AND run=? AND batch=?",
                         (source["run_id"], ticket.get("batch"))).fetchone()
    if not row or json.loads(row[0])["ticket"] != fingerprint(ticket):
        raise ValueError("终审审批记录不匹配")
    return ticket


def fixed_settings(training, params):
    return replace(training, ridge_alpha_grid=(), boosting_round_grid=(), **params)


def history_digest(config, data, prepared):
    """Permit newly appended test data while pinning all inputs seen by the reviewer."""
    import hashlib
    import pandas as pd
    cutoff = config.validation_end
    seal = pd.Timestamp(cutoff, tz="Asia/Shanghai") + pd.Timedelta(days=1)
    hashes = {}
    for name, frame in (("contracts", data.contracts), ("bars", data.bars), ("rules", data.rules),
                        ("sessions", data.sessions), ("fundamentals", prepared[0][0]), ("openings", prepared[1][0])):
        if frame is None:
            continue
        visible = frame["available_at"].lt(seal)
        if "trade_date" in frame:
            visible &= frame.trade_date.le(cutoff)
        prefix = frame.loc[visible].sort_index(axis=1)
        rows = pd.util.hash_pandas_object(prefix, index=False).to_numpy()
        rows.sort()
        hashes[name] = hashlib.sha256(rows.tobytes()).hexdigest()
    return fingerprint(hashes)


def legacy_ranges(config):
    """Older runs may predate the access log. Conservatively flag overlapping pilot studies."""
    for file in config.output_dir.glob("*/manifest.json"):
        try:
            m = json.loads(file.read_text(encoding="utf8"))
            if m.get("stage") not in ("futures_agent", "futures_research", "futures_gm", "futures_simulation"):
                continue
            cfg = json.loads((file.parent / "config.json").read_text(encoding="utf8"))
            if cfg.get("formal"):
                continue
            end = cfg.get("validation_end" if m.get("task_kind") == "mining" else "test_end")
            if end:
                yield cfg.get("start_date") or "", end
        except (OSError, ValueError):
            continue


SECTORS = {
    "黑色系": "RB HC SS WR I J JM SF SM ZC FG SA",
    "有色金属": "CU AL ZN PB NI SN BC AO AD SI LC PS",
    "贵金属": "AU AG PT PD",
    "能源化工": "SC FU BU RU NR LU SP BR EC L V PP EB EG PG BZ FB BB TA MA PF PX SH PR UR PL OP",
    "农产品": "A B C CS M Y P JD LH RR LG CF SR OI RM RS AP CJ PK WH PM RI JR LR CY RO ER WS WT",
    "股指期货": "IF IH IC IM",
    "国债期货": "T TF TS TL",
}


def sector_metrics(scores):
    from .supervision import _ic
    groups = {p: group for group, symbols in SECTORS.items() for p in symbols.split()}
    product = scores.index.get_level_values("instrument").str.split(".").str[-1].str.upper()
    labels = product.map(lambda p: groups.get(p, "其他"))
    result = {}
    for sector in [*SECTORS, "其他"]:
        rows = scores.loc[labels == sector]
        result[sector] = {"samples": len(rows), "products": int(rows.index.get_level_values("instrument").nunique()),
                          "rank_ic": _ic(rows, "cross_sectional")}
    return result


def _parameters(folder):
    selection = json.loads((folder / "development_selection.json").read_text(encoding="utf8"))
    return selection["candidates"][selection["selected_candidate"]]["parameters"]


def validation_evidence(supervisor, trial):
    """Compare the augmented baseline and the existing predictions on one validation set."""
    from .factors import build_factors
    from .labels import build_labels
    from .training import train_futures_panel
    from .research import seal_labels
    from .supervision import _ic, _finite, _scores

    session = supervisor.session
    config = session.config
    end = config.validation_end
    candidate = _scores(session.root / "trials" / trial["candidate"])
    reference = supervisor.reference
    factors = trial["expressions"]
    base = config.factors.expressions
    combined = {**{f"base_{i}": v for i, v in enumerate(base.values())},
                **{f"extra_{i}": v for i, v in enumerate(factors.values()) if v not in base.values()}}
    settings = fixed_settings(config.training, _parameters(session.root / "reference"))
    cfg = replace(config, training=settings, factors=replace(config.factors, expressions=combined))
    panel = build_factors(session.universe, cfg, fundamentals=session.prepared[0][0]).between(cfg.start_date, end)
    labels = build_labels(panel, session.data, session.universe, session.prepared[1][0], cfg, outcome_end=end)
    seal_labels(labels, end, False)
    model = train_futures_panel(panel, labels, cfg, include_test=False)
    augmented = model.predictions[["score"]].join(labels[["label"]]).dropna()
    paired = augmented.join(reference.score.rename("base"), how="inner")
    paired = paired.groupby(level="datetime").filter(
        lambda g: min(g.score.nunique(), g.base.nunique(), g.label.nunique()) > 1)
    delta = None
    if len(paired):
        delta = _finite(_ic(paired, "cross_sectional") - _ic(paired, "cross_sectional", "base"))
    return dict(sectors=sector_metrics(candidate), paired_ic_delta=delta,
                paired_days=int(paired.index.get_level_values("datetime").nunique()), paired_samples=len(paired))


def review_candidate(supervisor, trial):
    from .ledger import ResearchStopped
    from .research import _write_json
    from .supervision import _decision
    from .gm_backtest import selection_profile

    session = supervisor.session
    cfg, log = session.config, supervisor.ledger
    if supervisor.reference is None:
        raise ResearchStopped("验证集缺少配置基准，无法进行增量检验")
    candidate = trial["candidate"]
    params = _parameters(session.root / "trials" / candidate)
    run = session.manifest["run_id"]
    summary = dict(candidate=candidate, status="pending")
    session.manifest["formal_review"] = summary
    if "validation_evidence" not in log.data:
        log.save("正在验证集上计算板块表现与相对基准的增量")
        log.data["validation_evidence"] = validation_evidence(supervisor, trial)
        log.save("验证集增量检验完成，等待主 Agent 终审")
    evidence = log.data["validation_evidence"]
    batch = fingerprint([run, candidate, trial["expressions"], params, window_dates(cfg)])

    def validate(obj):
        _decision(obj, ("ACCEPT", "REJECT"))
        if obj["action"] == "ACCEPT" and obj.get("candidate") != candidate:
            raise ValueError

    try:
        if evidence["paired_days"] < cfg.agent.min_validation_days or evidence["paired_ic_delta"] is None:
            raise ResearchStopped("验证集与配置基准配对的可评价天数不足，停止终审")
        supervisor.review("最终审查", """
仅依据同一验证集上的候选表现、板块稳定性和基准加入候选后的配对 Rank IC 增量做决定。
候选已通过验证集筛选，不能将验证结果视为独立样本外证据。只能批准或拒绝该候选。
仅输出 {"action":"ACCEPT 或 REJECT","candidate":"原编号","reason":"简短结论及局限"}。""",
                          dict(candidate=candidate, plan=supervisor.plan, validation=supervisor.diagnostics[candidate],
                               expressions=trial["expressions"], parameters=params, incremental=evidence), validate)
    except ResearchStopped:
        summary.update(status="rejected")
        save_decision(cfg, run, batch, "rejected", {})
        raise
    ticket = dict(run=run, batch=batch, parameters=params, candidate=candidate,
                  profile=selection_profile(cfg), expressions=fingerprint(trial["expressions"]),
                  history=history_digest(cfg, session.data, session.prepared),
                  provenance=fingerprint(session.manifest["provenance"]),
                  frozen_at=datetime.now(timezone.utc).isoformat())
    _write_json(session.root / "frozen_plan.json", dict(approval=ticket, window=window_dates(cfg),
                                                       expressions=trial["expressions"]))
    save_decision(cfg, run, batch, "approved", ticket)
    session.manifest["files"]["frozen_plan"] = "frozen_plan.json"
    session.manifest["formal_approval"] = ticket
    summary.update(status="approved", frozen_at=ticket["frozen_at"])
    return trial
