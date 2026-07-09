"""
strategies/vwap_meanrev/backtest/run_backtest.py

Intraday VWAP MEAN-REVERSION — fade stretched moves back to VWAP.
Reuses the same VWAP/σ machinery as the live VWAP Pullback, but trades the
OPPOSITE edge: instead of buying pullbacks in a trend, it FADES extremes.

This is a different edge from both live strats:
  VWAP Pullback = intraday trend-following (buy dips toward VWAP in a trend)
  IBS           = daily mean-reversion (multi-day hold)
  THIS          = intraday mean-reversion (fade 2σ extremes, flat by close)

Rules (5-min bars, US cash session, VWAP anchored at 09:30):
  bands     : VWAP ± K_ENTRY × σ   (σ = expanding std of typical-price − VWAP, intraday)
  ENTRY long : close < lower band (VWAP − K_ENTRY·σ)  → buy (oversold)
  ENTRY short: close > upper band (VWAP + K_ENTRY·σ)  → sell (overbought)
  TARGET    : reversion to VWAP (exit when price crosses back to the mean)
  STOP      : VWAP ∓ STOP_K × σ  (a further extreme)   →  R = |entry − stop|
  TIME      : flat by FLAT_T (no overnight) ; entries only in [ENTRY_START, ENTRY_END]
  TREND FILTER (optional): skip fading when VWAP is strongly sloped (don't fight a trend)
  COST      : COST_BPS round-turn (bps of price) → expressed in R

P&L reported in R-MULTIPLES (pnl_pts column = R). exit_reason:
  TP = reverted to VWAP, SL = stop, TIME = EOD/flat.

Usage:
    cd "Desktop/Personal trading"
    python -m strategies.vwap_meanrev.backtest.run_backtest                 # US500 US100 QQQ
    python -m strategies.vwap_meanrev.backtest.run_backtest US500 --filter
    python -m strategies.vwap_meanrev.backtest.run_backtest --sweep US500
"""

import sys
import logging
from datetime import time as dtime
from pathlib import Path

import numpy as np
import pandas as pd

_HERE = Path(__file__).parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parents[1] / "orb15" / "backtest"))  # report.py

from fetch_data import load, TICKERS
from report import print_report

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger(__name__)
_RESULTS = _HERE / "results"

# ── Parameters ───────────────────────────────────────────────────────────────────
K_ENTRY     = 2.0                 # enter when price is this many σ from VWAP
STOP_K      = 3.5                 # stop at this many σ from VWAP (beyond entry)
ENTRY_START = dtime(9, 45)        # skip the first 15 min (noisy)
ENTRY_END   = dtime(15, 30)
FLAT_T      = dtime(15, 55)       # force flat by here (no overnight)
COST_BPS    = 1.0
TREND_SLOPE_BARS = 6              # filter: VWAP slope lookback (6 bars = 30 min)


def _resample_5m(df1: pd.DataFrame) -> pd.DataFrame:
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    d5 = df1.resample("5min").agg(agg).dropna()
    return d5[(d5.index.time >= dtime(9, 30)) & (d5.index.time < dtime(16, 0))]


def run_one(ticker: str, k_entry=K_ENTRY, stop_k=STOP_K, cost_bps=COST_BPS,
            trend_filter=False, df: pd.DataFrame | None = None) -> pd.DataFrame:
    df1 = df if df is not None else load(ticker)
    d5 = _resample_5m(df1)
    logger.info("%s: %d 5-min bars | %s → %s", ticker, len(d5),
                d5.index.min().date(), d5.index.max().date())

    trades: list[dict] = []
    for day, d in d5.groupby(d5.index.normalize()):
        if len(d) < 12:
            continue
        tp   = (d["high"] + d["low"] + d["close"]) / 3
        cvol = d["volume"].cumsum().replace(0, np.nan)
        vwap = (tp * d["volume"]).cumsum() / cvol
        sd   = (tp - vwap).expanding().std().fillna(0.0)
        slope = vwap.diff(TREND_SLOPE_BARS)

        pos = 0
        entry = stop = entry_ts = None
        rows = list(zip(d.index, d["open"], d["high"], d["low"], d["close"],
                        vwap.values, sd.values, slope.values))
        for i, (ts, o, h, l, c, vw, s, slp) in enumerate(rows):
            t = ts.time()
            if pos == 0:
                if not (ENTRY_START <= t <= ENTRY_END) or s <= 0:
                    continue
                # optional trend filter: don't fade a strongly sloped VWAP
                strong_up   = trend_filter and (slp > 0.5 * s)
                strong_down = trend_filter and (slp < -0.5 * s)
                if c < vw - k_entry * s and not strong_down:        # fade oversold → long
                    sp = vw - stop_k * s
                    if c > sp:
                        pos, entry, stop, entry_ts = 1, c, sp, ts
                elif c > vw + k_entry * s and not strong_up:        # fade overbought → short
                    sp = vw + stop_k * s
                    if c < sp:
                        pos, entry, stop, entry_ts = -1, c, sp, ts
            else:
                last = (i == len(rows) - 1) or (t >= FLAT_T)
                exit_px = reason = None
                if pos > 0:
                    if l <= stop:        exit_px, reason = stop, "SL"
                    elif c >= vw:        exit_px, reason = c, "TP"      # reverted to mean
                    elif last:           exit_px, reason = c, "TIME"
                else:
                    if h >= stop:        exit_px, reason = stop, "SL"
                    elif c <= vw:        exit_px, reason = c, "TP"
                    elif last:           exit_px, reason = c, "TIME"
                if exit_px is not None:
                    R = abs(entry - stop)
                    gross = (exit_px - entry) if pos > 0 else (entry - exit_px)
                    cost_r = (cost_bps / 10000.0 * entry) / R if R > 0 else 0
                    trades.append({
                        "date":        day.date(),
                        "ticker":      ticker,
                        "direction":   "BUY" if pos > 0 else "SELL",
                        "entry_time":  entry_ts.strftime("%H:%M"),
                        "entry_price": round(entry, 4),
                        "exit_price":  round(exit_px, 4),
                        "exit_reason": reason,
                        "pnl_pts":     round(gross / R - cost_r if R > 0 else 0, 4),  # R-multiples
                        "pnl_pct":     round((exit_px - entry) / entry * 100 * (1 if pos > 0 else -1), 4),
                    })
                    pos, entry, stop, entry_ts = 0, None, None, None

    n = len(trades)
    yrs = max((d5.index.max() - d5.index.min()).days / 365.25, 0.1)
    logger.info("%s → %d trades (%.0f/yr)", ticker, n, n / yrs)
    return pd.DataFrame(trades)


def _sweep(ticker: str):
    df = load(ticker)
    print(f"\n── Sweep — {ticker}  (K_entry, STOP_k, trend filter) " + "─" * 8)
    print(f"  {'Kentry':>6} {'STOPk':>5} {'filt':>4} {'trades':>6} {'WR%':>5} {'PF':>5} {'totR':>8} {'expR':>7}")
    for k in (1.5, 2.0, 2.5):
        for sk in (3.0, 3.5):
            for filt in (False, True):
                t = run_one(ticker, k_entry=k, stop_k=sk, trend_filter=filt, df=df)
                if t.empty:
                    continue
                p = t["pnl_pts"]
                pf = p[p > 0].sum() / abs(p[p < 0].sum()) if (p < 0).any() else float("inf")
                print(f"  {k:>6.1f} {sk:>5.1f} {str(filt):>4} {len(t):>6} {(p>0).mean()*100:>5.1f} "
                      f"{pf:>5.2f} {p.sum():>8.1f} {p.mean():>7.3f}")


def main(tickers=None, trend_filter=False):
    targets = tickers or TICKERS
    _RESULTS.mkdir(exist_ok=True)
    print(f"\n  VWAP Mean-Reversion  (fade ±{K_ENTRY}σ → VWAP, stop {STOP_K}σ, flat {FLAT_T}, "
          f"cost {COST_BPS}bps{', trend-filter' if trend_filter else ''})   [P&L in R]")
    for ticker in targets:
        try:
            df = load(ticker)
        except FileNotFoundError as e:
            print(f"  {ticker}: {e}"); continue
        trades = run_one(ticker, trend_filter=trend_filter, df=df)
        if trades.empty:
            print(f"  {ticker}: no trades"); continue
        print_report(trades, f"{ticker}  (VWAP Mean-Rev — units = R)")
        path = _RESULTS / f"{ticker}_trades.csv"
        trades.to_csv(path, index=False)
        print(f"  Trade log saved → {path}")


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--sweep" in args:
        args.remove("--sweep")
        for t in ([a.upper() for a in args] or ["US500"]):
            _sweep(t)
    else:
        filt = "--filter" in args
        if filt: args.remove("--filter")
        main([a.upper() for a in args] if args else None, trend_filter=filt)
