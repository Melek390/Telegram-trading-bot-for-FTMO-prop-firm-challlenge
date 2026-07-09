"""
strategies/vwap_dev/backtest/fetch_data.py

Loads 1-min parquet files already downloaded by:
    strategies/orb15/backtest/fetch_polygon.py  (SPY, QQQ, TSLA)
    strategies/orb15/backtest/fetch_nq.py       (NQ)

No separate download needed — data is shared across strategies.

To add a new ticker:
    cd "Desktop/Personal trading"
    python -m strategies.orb15.backtest.fetch_polygon
"""

from pathlib import Path

import pandas as pd

# Shared 1-min parquet directory (populated by orb15 fetchers)
DATA_DIR = Path(__file__).parents[3] / "data"   # central shared data folder (Personal trading/data)

TICKERS = ["SPY", "QQQ", "TSLA", "NQ"]


def load(ticker: str) -> pd.DataFrame:
    """Load cached 1-min bars for ticker. Raises FileNotFoundError if missing."""
    path = DATA_DIR / f"{ticker}_1min.parquet"
    if not path.exists():
        raise FileNotFoundError(
            f"No data for {ticker}. "
            f"Run: python -m strategies.orb15.backtest.fetch_polygon"
        )
    return pd.read_parquet(path)
