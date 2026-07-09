"""
strategies/ibs_meanrev/backtest/fetch_data.py

Fetches DAILY OHLC bars from Yahoo Finance for the IBS mean-reversion strategy
and saves them to the central data folder (Personal trading/data/) as
`{NAME}_daily.parquet`.

Yahoo daily data is free and goes back decades (the 30-day cap only applies to
yfinance's *intraday* data, not daily) — ideal for a daily/swing backtest.

Tradable names → Yahoo symbol (FTMO instrument in brackets):
    US500   → ^GSPC     (S&P 500 index   → FTMO US500)
    US100   → ^NDX      (NASDAQ 100 index → FTMO US100)
    XAUUSD  → GC=F       (COMEX gold       → FTMO XAUUSD / gold)
    EURUSD  → EURUSD=X   (EUR/USD spot     → FTMO EURUSD)

Usage:
    cd "Desktop/Personal trading"
    python -m strategies.ibs_meanrev.backtest.fetch_data            # all, max history
    python -m strategies.ibs_meanrev.backtest.fetch_data US500      # one
    python -m strategies.ibs_meanrev.backtest.fetch_data --start 2005-01-01
"""

import sys
import logging
from pathlib import Path

import pandas as pd

_ROOT    = Path(__file__).parents[3]          # Personal trading/
DATA_DIR = _ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)

# Internal name → Yahoo Finance symbol
_YF = {
    "US500":  "^GSPC",
    "US100":  "^NDX",
    "XAUUSD": "GC=F",
    "EURUSD": "EURUSD=X",
}
TICKERS = list(_YF.keys())

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger(__name__)


def load(name: str) -> pd.DataFrame:
    """Load cached daily bars for a name from the central data folder."""
    path = DATA_DIR / f"{name}_daily.parquet"
    if not path.exists():
        raise FileNotFoundError(
            f"No daily data for {name}. Run: "
            f"python -m strategies.ibs_meanrev.backtest.fetch_data {name}"
        )
    return pd.read_parquet(path)


def fetch(name: str, start: str = "2005-01-01") -> pd.DataFrame:
    """Download daily OHLC from Yahoo and save to central data/."""
    import yfinance as yf
    symbol = _YF[name]
    logger.info("Fetching %s (%s) daily from %s ...", name, symbol, start)
    raw = yf.download(symbol, start=start, interval="1d", auto_adjust=False, progress=False)
    if raw.empty:
        logger.error("No data for %s (%s)", name, symbol)
        return pd.DataFrame()
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    df = raw.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna(subset=["close"])
    df.index = pd.to_datetime(df.index)
    df.index.name = "date"

    path = DATA_DIR / f"{name}_daily.parquet"
    df.to_parquet(path)
    logger.info("Saved %s → %s (%d daily bars, %s → %s)",
                name, path, len(df), df.index.min().date(), df.index.max().date())
    return df


if __name__ == "__main__":
    args  = sys.argv[1:]
    start = "2005-01-01"
    if "--start" in args:
        i = args.index("--start")
        start = args[i + 1]
        args = args[:i] + args[i + 2:]
    names = [a.upper() for a in args] or TICKERS
    for nm in names:
        if nm not in _YF:
            logger.error("Unknown name %s (have: %s)", nm, TICKERS)
            continue
        fetch(nm, start)
