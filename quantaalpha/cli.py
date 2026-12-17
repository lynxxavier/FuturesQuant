"""FuturesQuant command aliases for the futures research engine."""

import argparse
import json
import platform
import sys
from contextlib import redirect_stdout
from importlib import metadata
from pathlib import Path

from dotenv import load_dotenv

_ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(_ROOT))

from quantaalpha.futures.config import load_futures_config

load_dotenv(_ROOT / ".env")


def _profile(config_path, futures_config=None):
    if config_path is not None and futures_config is not None:
        raise SystemExit("Choose one of --config-path or --futures-config")
    path = config_path if config_path is not None else futures_config
    try:
        if path is None:
            local = Path("configs/futures.yaml")
            path = local if local.is_file() else _ROOT / local
        return load_futures_config(path)
    except (ValueError, OSError, TypeError) as err:
        raise SystemExit(f"Invalid futures configuration: {err}") from err


def _run(config_path, futures_config, kind, **options):
    from quantaalpha.futures.prepare import prepare_futures_run

    config = _profile(config_path, futures_config)
    try:
        return prepare_futures_run(config, task_kind=kind, **options)
    except (ValueError, OSError, ImportError) as err:
        raise SystemExit(f"Futures run failed: {err}") from err


def mine(config_path=None, futures_config=None, direction=None, stop_event=None,
         research=False, simulate=False, agent=False):
    """Prepare futures data or run the QuantaAlpha loop with --agent."""
    return _run(config_path, futures_config, "mining", research=research, simulate=simulate,
                agent=agent, direction=direction, stop_event=stop_event)


def backtest(futures_config=None, config_path=None, research=False, simulate=False,
             gm_backtest=False, winner_run=None):
    """Prepare a futures backtest, simulate settlement or submit frozen scores to GM."""
    if winner_run and not gm_backtest:
        raise SystemExit("--winner-run requires --gm-backtest")
    return _run(config_path, futures_config, "backtest", research=research, simulate=simulate,
                gm_backtest=gm_backtest, winner_run=winner_run)


def health_check(config_path=None):
    """Check configured futures inputs locally without starting any task."""
    config = _profile(config_path)
    inputs = dict(config.tables)
    if config.openings:
        inputs["openings"] = config.openings
    if config.execution.allow_cash_delivery:
        inputs["cash_settlements"] = config.cash_settlements
    return {name: bool(path and path.is_file()) for name, path in inputs.items()}


def collect_info():
    """Report Python and research engine versions."""
    versions = {"python": platform.python_version()}
    for package in ("pyqlib", "lightgbm", "gm", "pyarrow", "pandas", "openai"):
        try:
            versions[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            versions[package] = "missing"
    return versions


def _flag(value):
    if value.lower() in ("true", "1"):
        return True
    if value.lower() in ("false", "0"):
        return False
    raise argparse.ArgumentTypeError("Expected true or false")


def _research_args(parser, *, mining=False, require_path=False):
    paths = parser.add_mutually_exclusive_group(required=require_path)
    paths.add_argument("-c", "--config", "--config-path", "--config_path", dest="config_path")
    paths.add_argument("--futures-config", "--futures_config")
    parser.add_argument("--research", nargs="?", const=True, default=False, type=_flag)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--simulate", nargs="?", const=True, default=False, type=_flag)
    if mining:
        parser.add_argument("--direction", help="Research question for the QuantaAlpha loop")
        modes.add_argument("--agent", nargs="?", const=True, default=False, type=_flag)
    else:
        modes.add_argument("--gm-backtest", "--gm_backtest", nargs="?", const=True, default=False, type=_flag)
        parser.add_argument("--winner-run", "--winner_run", help="Freeze an approved development candidate")
    parser.set_defaults(command=mine if mining else backtest)


def _execute(parser, argv):
    # Validate the entire command before any task can create files or contact a service.
    args = vars(parser.parse_args(argv))
    command = args.pop("command")
    verbose = args.pop("verbose", False)
    if args.get("direction") and not args.get("agent"):
        parser.error("--direction requires --agent")
    if args.get("winner_run") and not args.get("gm_backtest"):
        parser.error("--winner-run requires --gm-backtest")
    with redirect_stdout(sys.stderr):
        result = command(**args)
    print(json.dumps(result, ensure_ascii=True, indent=2 if verbose else None))


def app(argv=None):
    parser = argparse.ArgumentParser(description="FuturesQuant research commands", allow_abbrev=False)
    commands = parser.add_subparsers(required=True)
    _research_args(commands.add_parser("mine", allow_abbrev=False, help=mine.__doc__), mining=True)
    _research_args(commands.add_parser("backtest", allow_abbrev=False, help=backtest.__doc__))
    health = commands.add_parser("health_check", allow_abbrev=False, help=health_check.__doc__)
    health.add_argument("-c", "--config-path", "--config_path")
    health.set_defaults(command=health_check)
    commands.add_parser("collect_info", help=collect_info.__doc__).set_defaults(command=collect_info)
    _execute(parser, argv)


def backtest_app(argv=None):
    parser = argparse.ArgumentParser(description="Futures research and backtest", allow_abbrev=False)
    _research_args(parser, require_path=True)
    parser.add_argument("-v", "--verbose", action="store_true")
    _execute(parser, argv)


if __name__ == "__main__":
    app()
