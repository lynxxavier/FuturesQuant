#!/usr/bin/env python3
"""
FuturesQuant unified launcher.

Usage:
    python launcher.py mine --config-path configs/futures.yaml
    python launcher.py backtest --futures-config configs/futures.yaml
    python launcher.py mine --agent --direction "futures trend and open interest" --config-path configs/futures.yaml
    python launcher.py health_check
"""

from quantaalpha.cli import app

if __name__ == "__main__":
    app()
