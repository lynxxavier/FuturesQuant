"""Futures backtest command for scripts using the original module path."""

from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from quantaalpha.cli import backtest_app as main

if __name__ == "__main__":
    main()
