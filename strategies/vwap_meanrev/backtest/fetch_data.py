"""
strategies/orb_zarattini/backtest/fetch_data.py

Loads 1-min RTH bars (shared central data/) for the Zarattini ORB backtest.
1-min is needed so we can (a) build the first 5-min opening-range candle and
(b) resolve intrabar stop/target hits.

Instruments (FTMO-tradable index CFD ↔ paper benchmark):
    US100  → FTMO Nasdaq-100 CFD  (live-tradable; the paper's edge instrument)
    US500  → FTMO S&P 500 CFD     (live-tradable)
    QQQ    → Nasdaq-100 ETF        (the paper's actual benchmark — validation only)

Data already downloaded by orb15/vwap fetchers; no separate download needed.
"""

from pathlib import Path
import pandas as pd

DATA_DIR = Path(__file__).parents[3] / "data"
TICKERS = ["US100", "US500", "QQQ"]


def load(ticker: str) -> pd.DataFrame:
    """Load cached 1-min bars (America/New_York, RTH) for a ticker."""
    path = DATA_DIR / f"{ticker}_1min.parquet"
    if not path.exists():
        raise FileNotFoundError(f"No 1-min data for {ticker} at {path}")
    df = pd.read_parquet(path)
    return df.sort_index()
