"""
strategies/ibs_meanrev/backtest/run_backtest.py

IBS (Internal Bar Strength) mean-reversion backtest — daily/swing.

IBS = (Close − Low) / (High − Low)   ∈ [0, 1]
  IBS near 0  → close slammed at the day's low  → oversold → buy
  IBS near 1  → close at the day's high          → overbought → exit

Rules (long-only — indices/gold drift up over time, so longs mean-revert cleanly):
  ENTRY : when flat and IBS < ENTRY_IBS (default 0.2)   → buy at that day's close
  EXIT  : when long and IBS > EXIT_IBS  (default 0.8)    → sell at that day's close
  Optional trend filter: only enter when Close > SMA(TREND_SMA)  (trade with the
  long-term uptrend). Set TREND_SMA = 0 to disable.

This is a daily/overnight strategy (holds 1+ days) — diversifies the intraday
VWAP Pullback (different timeframe AND mean-reversion vs trend).

Usage:
    cd "Desktop/Personal trading"
    python -m strategies.ibs_meanrev.backtest.run_backtest             # all names
    python -m strategies.ibs_meanrev.backtest.run_backtest US500 US100
"""

import sys
import logging
from pathlib import Path

import numpy as np
import pandas as pd

_HERE = Path(__file__).parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parents[1] / "common"))   # reuse report.py

from fetch_data import load, TICKERS
from report import print_report

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger(__name__)

_RESULTS = _HERE / "results"

# ── Strategy parameters ──────────────────────────────────────────────────────────
ENTRY_IBS = 0.20    # buy when IBS below this
EXIT_IBS  = 0.80    # sell when IBS above this
TREND_SMA = 200     # only buy when Close > SMA(200); 0 = disable trend filter
MAX_HOLD  = 10      # safety: force-exit after this many days (avoid stuck trades)


def run_one(ticker: str, entry_ibs: float = ENTRY_IBS, exit_ibs: float = EXIT_IBS,
            trend_sma: int = TREND_SMA, df: pd.DataFrame | None = None) -> pd.DataFrame:
    """Run the IBS mean-reversion backtest for one instrument."""
    if df is None:
        df = load(ticker)
    df = df.copy()

    rng = (df["high"] - df["low"]).replace(0, np.nan)
    df["ibs"] = ((df["close"] - df["low"]) / rng).clip(0, 1)
    df["sma"] = df["close"].rolling(trend_sma).mean() if trend_sma else 0.0

    logger.info("%s: %d daily bars | %s → %s", ticker, len(df),
                df.index.min().date(), df.index.max().date())

    trades: list[dict] = []
    in_pos = False
    entry_price = entry_date = None
    hold = 0

    for dt, row in df.iterrows():
        ibs = row["ibs"]
        if np.isnan(ibs):
            continue

        if not in_pos:
            trend_ok = (trend_sma == 0) or (not np.isnan(row["sma"]) and row["close"] > row["sma"])
            if ibs < entry_ibs and trend_ok:
                in_pos = True
                entry_price = float(row["close"])
                entry_date  = dt
                hold = 0
        else:
            hold += 1
            exit_now = ibs > exit_ibs or hold >= MAX_HOLD
            if exit_now:
                exit_price = float(row["close"])
                pnl = exit_price - entry_price                      # long-only
                trades.append({
                    "date":        entry_date.date(),
                    "ticker":      ticker,
                    "direction":   "BUY",
                    "entry_date":  entry_date.date(),
                    "entry_price": round(entry_price, 4),
                    "exit_date":   dt.date(),
                    "exit_price":  round(exit_price, 4),
                    "exit_reason": "IBS" if ibs > exit_ibs else "MAXHOLD",
                    "hold_days":   hold,
                    "pnl_pts":     round(pnl, 4),
                    "pnl_pct":     round(pnl / entry_price * 100, 4),
                })
                in_pos = False

    n = len(trades)
    logger.info("%s → %d trades | avg hold %.1f days",
                ticker, n, (sum(t["hold_days"] for t in trades) / n) if n else 0)
    return pd.DataFrame(trades)


# ── Entry point ────────────────────────────────────────────────────────────────

def main(tickers: list[str] | None = None):
    targets = tickers or TICKERS

    loaded: dict[str, pd.DataFrame] = {}
    print("\n── Data coverage " + "─" * 38)
    for ticker in targets:
        try:
            df = load(ticker)
            print(f"  {ticker:<7} {len(df):>5} daily bars  [{df.index.min().date()} → {df.index.max().date()}]")
            loaded[ticker] = df
        except FileNotFoundError:
            print(f"  {ticker:<7} no data — run: python -m strategies.ibs_meanrev.backtest.fetch_data {ticker}")

    if not loaded:
        print("  No data found. Exiting.")
        return

    print(f"\n  IBS Mean Reversion  |  buy IBS<{ENTRY_IBS}, sell IBS>{EXIT_IBS}"
          f"{f', trend filter Close>SMA{TREND_SMA}' if TREND_SMA else ''}")
    print()
    try:
        val = input(f"  Entry IBS threshold [Enter = {ENTRY_IBS}]: ").strip()
        entry_ibs = float(val) if val else ENTRY_IBS
    except (ValueError, EOFError):
        entry_ibs = ENTRY_IBS
    print()

    _RESULTS.mkdir(exist_ok=True)
    for ticker, df in loaded.items():
        trades = run_one(ticker, entry_ibs=entry_ibs, df=df)
        if not trades.empty:
            print_report(trades, ticker)
            path = _RESULTS / f"{ticker}_trades.csv"
            trades.to_csv(path, index=False)
            print(f"  Trade log saved → {path}")


if __name__ == "__main__":
    args = sys.argv[1:]
    main([a.upper() for a in args] if args else None)
