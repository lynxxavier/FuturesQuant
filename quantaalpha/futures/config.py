"""Shared settings for the futures data preparation entry points."""

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from datetime import date, time
from pathlib import Path

import yaml


EXCHANGES = ("SHFE", "INE", "DCE", "CZCE", "GFEX", "CFFEX")
TABLE_NAMES = ("contracts", "bars", "sessions", "rules")


@dataclass(frozen=True)
class UniversePolicy:
    min_volume: int = 1
    min_open_interest: int = 1
    min_history_days: int = 1
    roll_confirmation_days: int = 2
    roll_open_interest_ratio: float = 1.1
    roll_before_days: int = 3


@dataclass(frozen=True)
class FactorSettings:
    expressions: dict[str, str] = field(default_factory=lambda: {
        "momentum": "TS_SUM($return, 20)",
        "volatility": "TS_STD($return, 20)",
        "oi_growth": "TS_MEAN($oi_change, 5)",
        "liquidity": "LOG(TS_MEAN($turnover, 20))",
        "curve": "$term_structure",
    })
    min_cross_section: int = 2
    min_valid_factors: int = 1


@dataclass(frozen=True)
class TrainingSettings:
    model: str = "lightgbm"
    validation_block_days: int = 21
    min_train_samples: int = 40
    boosting_rounds: int = 80
    min_leaf_samples: int = 10
    ridge_alpha: float = 1.0
    boosting_round_grid: tuple[int, ...] = ()
    ridge_alpha_grid: tuple[float, ...] = ()


@dataclass(frozen=True)
class PortfolioSettings:
    strategy: str = "cross_sectional"
    initial_equity: float = 1_000_000
    tail_fraction: float = 0.2
    min_score: float = 0.0
    max_net_fraction: float = 1.0
    max_product_fraction: float = 0.25
    max_group_fraction: float = 0.5
    near_lots: int = 1
    far_lots: int = 1
    product_groups: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ExecutionSettings:
    slippage_ticks: int = 0
    opening_lot_limit: int = 50
    quote_timeout_seconds: int = 60
    close_priority: str = "yesterday_first"
    fee_multiplier: float = 1.0
    allow_cash_delivery: bool = False


@dataclass(frozen=True)
class AgentSettings:
    provider: str = "fixed"
    rounds: int = 1
    candidates_per_round: int = 3
    report: Path | None = None
    model: str | None = None
    direction: str = "跨品种量价、持仓变化和期限结构的预测能力"
    directions: int = 1
    max_calls: int = 12
    seed_library: Path | None = None
    mode: str = "single"
    supervisor_max_calls: int = 3
    supervisor_max_tokens: int = 30000
    worker_max_tokens: int = 200000
    review_after_round: int = 2
    min_validation_days: int = 5


def validate_mining_mode(agent):
    if agent.mode not in ("single", "semi_auto"):
        raise ValueError("agent.mode must be single or semi_auto")
    if agent.mode == "semi_auto":
        if agent.provider != "workbuddy" or not agent.model:
            raise ValueError("半自动模式需要配置 WorkBuddy 执行模型")
        if not 1 <= agent.review_after_round < agent.rounds:
            raise ValueError("中期审查轮次必须早于最后一轮")
        if not 1 <= agent.directions <= 12:
            raise ValueError("双模型协同模式每次支持 1 到 12 个方向")


@dataclass(frozen=True)
class GMSettings:
    commission_ratio: float = 0.0001
    slippage_ratio: float = 0.0001


@dataclass(frozen=True)
class FormalPlan:
    warmup_start: date


@dataclass(frozen=True)
class FuturesConfig:
    exchanges: tuple[str, ...]
    frequency: str
    start_date: date | None
    end_date: date | None
    decision_time: time
    execution_session: str
    data_version: str
    rules_version: str
    tables: dict[str, Path]
    openings: Path | None
    fundamentals: Path | None
    cash_settlements: Path | None
    universe: UniversePolicy
    factors: FactorSettings
    training: TrainingSettings
    portfolio: PortfolioSettings
    execution: ExecutionSettings
    agent: AgentSettings
    label_horizon_days: int
    max_gross_leverage: float
    max_margin_fraction: float
    train_end: date | None
    validation_end: date | None
    test_end: date | None
    seed: int
    output_dir: Path
    gm: GMSettings = field(default_factory=GMSettings)
    formal: FormalPlan | None = None
    label_vol_standardized: bool = False
    sectors: tuple[str, ...] = ()

    def resolved(self) -> dict:
        payload = {"asset_class": "futures", **json.loads(json.dumps(asdict(self), default=str))}
        if not self.sectors:
            payload.pop("sectors", None)
        return payload

    def digest(self) -> str:
        contents = json.dumps(self.resolved(), sort_keys=True).encode()
        return hashlib.sha256(contents).hexdigest()


def read_config(path: str | Path) -> dict:
    """Read the YAML mapping for a futures research profile."""
    path = Path(path).expanduser().resolve()
    try:
        with path.open(encoding="utf-8-sig") as stream:
            document = yaml.safe_load(stream)
    except yaml.YAMLError as err:
        raise ValueError(f"{path}: invalid YAML: {err}") from err
    if not isinstance(document, dict):
        raise ValueError(f"{path}: expected a configuration mapping")
    return document


def _mapping(value, label, keys):
    if not isinstance(value, dict):
        raise ValueError(f"{label}: expected a mapping")
    unknown = value.keys() - keys
    if unknown:
        raise ValueError(f"{label}: unknown fields: {', '.join(sorted(map(str, unknown)))}")
    return value


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: expected nonempty text")
    return value.strip()


def _integer(value, label, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{label}: expected an integer >= {minimum}")
    return value


def _number(value, label, minimum, maximum=math.inf):
    if type(value) not in (int, float) or not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(f"{label}: expected a finite number in [{minimum}, {maximum}]")
    return float(value)


def _date(value, label):
    if value is None:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError as err:
        raise ValueError(f"{label}: expected YYYY-MM-DD") from err


def _research_settings(raw):
    factor_defaults, training_defaults, portfolio_defaults = FactorSettings(), TrainingSettings(), PortfolioSettings()
    factors = {**asdict(factor_defaults), **_mapping(raw.get("factors", {}), "factors", set(asdict(factor_defaults)))}
    training = {**asdict(training_defaults), **_mapping(raw.get("training", {}), "training", set(asdict(training_defaults)))}
    portfolio = {**asdict(portfolio_defaults), **_mapping(raw.get("portfolio", {}), "portfolio", set(asdict(portfolio_defaults)))}
    if not isinstance(factors["expressions"], dict) or not factors["expressions"]:
        raise ValueError("factors.expressions: expected a nonempty mapping of factor names to expressions")
    expressions = {
        _text(name, "factor name"): _text(expr, f"factors.expressions.{name}")
        for name, expr in factors["expressions"].items()
    }
    minimum = _integer(factors["min_valid_factors"], "factors.min_valid_factors", 1)
    if minimum > len(expressions):
        raise ValueError("factors.min_valid_factors cannot exceed the number of expressions")
    if training["model"] not in ("qlib", "lightgbm", "ridge"):
        raise ValueError("training.model: choose 'qlib', 'lightgbm' or 'ridge'")
    boosting_grid, ridge_grid = training["boosting_round_grid"], training["ridge_alpha_grid"]
    if not isinstance(boosting_grid, (list, tuple)) or not isinstance(ridge_grid, (list, tuple)):
        raise ValueError("training grids must be lists")
    if (boosting_grid and training["model"] == "ridge") or (ridge_grid and training["model"] != "ridge"):
        raise ValueError("Choose a tuning grid for the configured training model")
    if portfolio["strategy"] not in ("cross_sectional", "time_series", "calendar_spread"):
        raise ValueError("portfolio.strategy: choose 'cross_sectional', 'time_series' or 'calendar_spread'")
    if not isinstance(portfolio["product_groups"], dict):
        raise ValueError("portfolio.product_groups: expected a mapping from product id to group")
    groups = {
        _text(key, "portfolio.product_groups key").upper(): _text(value, f"portfolio.product_groups.{key}")
        for key, value in portfolio["product_groups"].items()
    }
    return (
        FactorSettings(expressions, _integer(factors["min_cross_section"], "factors.min_cross_section", 1), minimum),
        TrainingSettings(
            model=training["model"],
            validation_block_days=_integer(training["validation_block_days"], "training.validation_block_days", 1),
            min_train_samples=_integer(training["min_train_samples"], "training.min_train_samples", 2),
            boosting_rounds=_integer(training["boosting_rounds"], "training.boosting_rounds", 1),
            min_leaf_samples=_integer(training["min_leaf_samples"], "training.min_leaf_samples", 1),
            ridge_alpha=_number(training["ridge_alpha"], "training.ridge_alpha", 0),
            boosting_round_grid=tuple(_integer(value, "training.boosting_round_grid", 1) for value in boosting_grid),
            ridge_alpha_grid=tuple(_number(value, "training.ridge_alpha_grid", 0) for value in ridge_grid),
        ),
        PortfolioSettings(
            strategy=portfolio["strategy"], product_groups=groups,
            initial_equity=_number(portfolio["initial_equity"], "portfolio.initial_equity", 0.01),
            tail_fraction=_number(portfolio["tail_fraction"], "portfolio.tail_fraction", 0, 0.5),
            min_score=_number(portfolio["min_score"], "portfolio.min_score", 0),
            max_net_fraction=_number(portfolio["max_net_fraction"], "portfolio.max_net_fraction", 0),
            max_product_fraction=_number(portfolio["max_product_fraction"], "portfolio.max_product_fraction", 0),
            max_group_fraction=_number(portfolio["max_group_fraction"], "portfolio.max_group_fraction", 0),
            near_lots=_integer(portfolio["near_lots"], "portfolio.near_lots", 1),
            far_lots=_integer(portfolio["far_lots"], "portfolio.far_lots", 1),
        ),
    )


def _execution_settings(raw):
    defaults = asdict(ExecutionSettings())
    values = {**defaults, **_mapping(raw.get("execution", {}), "execution", set(defaults))}
    if values["close_priority"] not in ("yesterday_first", "today_first"):
        raise ValueError("execution.close_priority must be yesterday_first or today_first")
    if type(values["allow_cash_delivery"]) is not bool:
        raise ValueError("execution.allow_cash_delivery must be true or false")
    return ExecutionSettings(
        slippage_ticks=_integer(values["slippage_ticks"], "execution.slippage_ticks"),
        opening_lot_limit=_integer(values["opening_lot_limit"], "execution.opening_lot_limit", 1),
        quote_timeout_seconds=_integer(values["quote_timeout_seconds"], "execution.quote_timeout_seconds"),
        close_priority=values["close_priority"],
        fee_multiplier=_number(values["fee_multiplier"], "execution.fee_multiplier", 0),
        allow_cash_delivery=values["allow_cash_delivery"],
    )


def _agent_settings(raw, folder):
    defaults = asdict(AgentSettings())
    values = {**defaults, **_mapping(raw.get("agent", {}), "agent", set(defaults))}
    if values["provider"] not in ("fixed", "llm", "workbuddy"):
        raise ValueError("agent.provider must be fixed, llm or workbuddy")
    model = values["model"]
    if values["provider"] == "workbuddy" or model is not None:
        model = _text(model, "agent.model")
    report = values["report"]
    settings = AgentSettings(
        mode=_text(values["mode"], "agent.mode"),
        supervisor_max_calls=_integer(values["supervisor_max_calls"], "agent.supervisor_max_calls", 1),
        supervisor_max_tokens=_integer(values["supervisor_max_tokens"], "agent.supervisor_max_tokens", 1),
        worker_max_tokens=_integer(values["worker_max_tokens"], "agent.worker_max_tokens", 1),
        review_after_round=_integer(values["review_after_round"], "agent.review_after_round", 1),
        min_validation_days=_integer(values["min_validation_days"], "agent.min_validation_days", 1),
        provider=values["provider"], model=model,
        direction=_text(values["direction"], "agent.direction"),
        directions=_integer(values["directions"], "agent.directions", 1),
        max_calls=_integer(values["max_calls"], "agent.max_calls", 1),
        seed_library=(folder / _text(values["seed_library"], "agent.seed_library")).resolve()
        if values["seed_library"] is not None else None,
        rounds=_integer(values["rounds"], "agent.rounds", 1),
        candidates_per_round=_integer(values["candidates_per_round"], "agent.candidates_per_round", 1),
        report=(folder / Path(_text(report, "agent.report")).expanduser()).resolve() if report is not None else None,
    )
    validate_mining_mode(settings)
    return settings


def load_futures_config(path: str | Path, document: dict | None = None) -> FuturesConfig:
    path = Path(path).expanduser().resolve()
    raw = read_config(path) if document is None else document
    _mapping(raw, "futures config", {
        "asset_class", "data", "market", "universe", "research", "factors", "training", "portfolio", "execution",
        "agent", "output_dir", "gm", "formal",
    })
    if raw.get("asset_class") != "futures":
        raise ValueError(f"{path}: expected asset_class: futures")

    data = _mapping(
        raw.get("data"), "data", {"version", "rules_version", "openings", "fundamentals", "cash_settlements", *TABLE_NAMES},
    )
    market = _mapping(raw.get("market"), "market", {
        "exchanges", "sectors", "frequency", "start_date", "end_date", "decision_time", "execution_session",
    })
    universe = _mapping(raw.get("universe", {}), "universe", set(asdict(UniversePolicy())))
    research = _mapping(raw.get("research", {}), "research", {
        "label_horizon_days", "label_vol_standardized", "max_gross_leverage", "max_margin_fraction",
        "train_end", "validation_end", "test_end", "seed",
    })

    if market.get("frequency", "day") != "day":
        raise ValueError("market.frequency: this workflow supports 'day'")
    exchanges = market.get("exchanges", list(EXCHANGES))
    if (not isinstance(exchanges, list) or not exchanges
            or any(exchange not in EXCHANGES for exchange in exchanges)
            or len(set(exchanges)) != len(exchanges)):
        raise ValueError(f"market.exchanges: choose unique exchanges from {', '.join(EXCHANGES)}")
    raw_sectors = market.get("sectors")
    if raw_sectors is not None:
        from .formal import resolve_sector_selection
        if not isinstance(raw_sectors, (list, str)):
            raise ValueError("market.sectors: expected a list of sector names or 'commodity'")
        sectors = resolve_sector_selection(raw_sectors)
    else:
        sectors = ()
    start_date = _date(market.get("start_date"), "market.start_date")
    end_date = _date(market.get("end_date"), "market.end_date")
    if start_date and end_date and start_date > end_date:
        raise ValueError("market.start_date must be on or before market.end_date")
    try:
        decision_time = time.fromisoformat(_text(market.get("decision_time", "19:00"), "market.decision_time"))
    except ValueError as err:
        raise ValueError("market.decision_time: expected a local time such as 19:00") from err
    if decision_time.tzinfo is not None:
        raise ValueError("market.decision_time is in Asia/Shanghai and must omit a UTC offset")
    execution_session = market.get("execution_session", "next_open")
    if execution_session not in ("next_open", "day_open"):
        raise ValueError("market.execution_session: choose 'next_open' or 'day_open'")

    settings = asdict(UniversePolicy())
    settings.update(universe)
    ratio = settings.pop("roll_open_interest_ratio")
    policy = UniversePolicy(
        **{
            key: _integer(value, f"universe.{key}", 1 if key in ("min_history_days", "roll_confirmation_days") else 0)
            for key, value in settings.items()
        },
        roll_open_interest_ratio=_number(ratio, "universe.roll_open_interest_ratio", 1),
    )
    splits = [_date(research.get(key), f"research.{key}") for key in ("train_end", "validation_end", "test_end")]
    if any(splits) and (None in splits or not splits[0] < splits[1] < splits[2]):
        raise ValueError("research: train_end, validation_end and test_end must all be set in increasing order")

    factors, training, portfolio = _research_settings(raw)
    formal = None
    if "formal" in raw:
        section = _mapping(raw["formal"], "formal", {"warmup_start", "review_end"})
        warmup = _date(section.get("warmup_start"), "formal.warmup_start")
        if not (warmup and start_date and all(splits) and warmup < start_date <= splits[0]):
            raise ValueError("正式研究须依次设置训练、验证和封存测试日期，训练前须有预热数据")
        # Older generated GM profiles split validation in two. Preserve their test boundary.
        if "review_end" in section:
            previous_end = _date(section["review_end"], "formal.review_end")
            if not previous_end or not splits[1] < previous_end < splits[2]:
                raise ValueError("旧配置的复核截止日必须位于验证截止日和测试截止日之间")
            splits[1] = previous_end
        if (training.validation_block_days != 21 or research.get("label_horizon_days", 1) not in (1, 5, 10, 20)):
            raise ValueError("正式研究使用 21 日扩展窗口，预测期为 1、5、10 或 20 个交易区间")
        formal = FormalPlan(warmup)
        end_date = splits[2]

    def table_path(name):
        table = (path.parent / Path(_text(data.get(name), f"data.{name}")).expanduser()).resolve()
        if table.suffix.lower() not in (".csv", ".parquet"):
            raise ValueError(f"data.{name}: expected a .csv or .parquet path")
        return table

    tables = {name: table_path(name) for name in TABLE_NAMES}
    if formal is None and (str(data.get("version", "")).startswith("gm-daily-formal-") or
                           any((file.parent / ".formal-snapshot").exists() for file in tables.values())):
        raise ValueError("正式快照必须使用正式配置")
    openings = table_path("openings") if data.get("openings") is not None else None
    fundamentals = table_path("fundamentals") if data.get("fundamentals") is not None else None

    gm = _mapping(raw.get("gm", {}), "gm", set(asdict(GMSettings())))
    return FuturesConfig(
        gm=GMSettings(**{k: _number(v, f"gm.{k}", 0, 0.1) for k, v in gm.items()}),
        exchanges=tuple(exchanges),
        sectors=sectors,
        frequency="day",
        start_date=start_date,
        end_date=end_date,
        decision_time=decision_time,
        execution_session=execution_session,
        data_version=_text(data.get("version"), "data.version"),
        rules_version=_text(data.get("rules_version"), "data.rules_version"),
        tables=tables,
        openings=openings,
        fundamentals=fundamentals,
        cash_settlements=table_path("cash_settlements") if data.get("cash_settlements") is not None else None,
        universe=policy,
        factors=factors,
        training=training,
        portfolio=portfolio,
        execution=_execution_settings(raw),
        agent=_agent_settings(raw, path.parent),
        label_horizon_days=_integer(research.get("label_horizon_days", 1), "research.label_horizon_days", 1),
        label_vol_standardized=bool(research.get("label_vol_standardized", False)),
        max_gross_leverage=_number(research.get("max_gross_leverage", 1.0), "research.max_gross_leverage", 0),
        max_margin_fraction=_number(research.get("max_margin_fraction", 0.5), "research.max_margin_fraction", 0, 1),
        formal=formal,
        train_end=splits[0],
        validation_end=splits[1],
        test_end=splits[2],
        seed=_integer(research.get("seed", 42), "research.seed"),
        output_dir=(path.parent / Path(_text(raw.get("output_dir"), "output_dir")).expanduser()).resolve(),
    )
