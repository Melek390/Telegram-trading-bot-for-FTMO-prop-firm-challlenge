"""
strategies/crypto_momentum/backtest/fetch_data.py

FREE DAILY crypto bars (BTC/ETH/XRP) from Dukascopy for the momentum/Donchian
backtest. Crypto = 24/7, kept in UTC (daily boundary = UTC midnight). Daily bars
→ light, long history. (Dukascopy has no SOL/USD.)

Usage:
    cd "Desktop/Personal trading"
    python -m strategies.crypto_momentum.backtest.fetch_data            # all, max history
    python -m strategies.crypto_momentum.backtest.fetch_data BTCUSD
"""

import sys
import logging
from pathlib import Path
from datetime import datetime, timedelta

import pandas as pd
import dukascopy_python
from dukascopy_python.instruments import (
    INSTRUMENT_VCCY_BTC_USD, INSTRUMENT_VCCY_ETH_USD, INSTRUMENT_VCCY_XRP_USD,
)

_ROOT    = Path(__file__).parents[3]
DATA_DIR = _ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)

_INSTR = {
    "BTCUSD": INSTRUMENT_VCCY_BTC_USD,
    "ETHUSD": INSTRUMENT_VCCY_ETH_USD,
    "XRPUSD": INSTRUMENT_VCCY_XRP_USD,
}
TICKERS = list(_INSTR.keys())

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger(__name__)


def load(name: str) -> pd.DataFrame:
    path = DATA_DIR / f"{name}_daily.parquet"
    if not path.exists():
        raise FileNotFoundError(f"No daily data for {name}. Run: "
                                f"python -m strategies.crypto_momentum.backtest.fetch_data {name}")
    return pd.read_parquet(path).sort_index()


def fetch(name: str, start="2017-01-01") -> pd.DataFrame:
    end = datetime.utcnow()
    cur = datetime.fromisoformat(start)
    frames = []
    while cur < end:                       # 1-year chunks (daily is light)
        chunk_end = min(cur + timedelta(days=365), end)
        try:
            df = dukascopy_python.fetch(_INSTR[name], dukascopy_python.INTERVAL_DAY_1,
                                        dukascopy_python.OFFER_SIDE_BID, cur, chunk_end)
            if df is not None and not df.empty:
                frames.append(df)
        except Exception as exc:
            logger.warning("  %s chunk %s failed: %s", name, cur.date(), exc)
        cur = chunk_end
    if not frames:
        logger.error("No data for %s", name); return pd.DataFrame()
    df = pd.concat(frames)
    df = df[~df.index.duplicated(keep="first")].sort_index()
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    df = df[["open", "high", "low", "close", "volume"]].dropna(subset=["close"])
    df.index.name = "date"
    path = DATA_DIR / f"{name}_daily.parquet"
    df.to_parquet(path)
    logger.info("Saved %s → %s (%d daily bars, %s → %s)", name, path, len(df),
                df.index.min().date(), df.index.max().date())
    return df


if __name__ == "__main__":
    names = [a.upper() for a in sys.argv[1:]] or TICKERS
    for nm in names:
        if nm not in _INSTR:
            logger.error("Unknown %s (have %s)", nm, TICKERS); continue
        logger.info("=== fetching %s ===", nm)
        fetch(nm)
