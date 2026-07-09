"""
strategies/crypto_momentum/backtest/run_backtest.py

CRYPTO MOMENTUM — Donchian / "MAX" breakout with ATR trailing stop, daily, on
BTC/ETH/XRP. The momentum family QuantPedia validated on Bitcoin (MAX strategy)
and the same engine that gave gold PF 2.74. Long AND short (crypto trends both ways).

Rules (daily):
  ENTRY long  : close > highest HIGH of prior N_ENTRY days  (new N-day high = trend on)
  ENTRY short : close < lowest  LOW  of prior N_ENTRY days
  STOP        : ATR_MULT × ATR(14) CHANDELIER trailing stop (ratchets, never loosens)
  EXIT (trend): close crosses the opposite N_EXIT-day Donchian channel
  COST        : COST_BPS round-turn (bps of price) → expressed in R

P&L in R-MULTIPLES (pnl_pts = R; R = initial ATR_MULT×ATR risk) so coins at very
different prices (BTC ~$60k vs XRP ~$0.5) are directly comparable. pnl_pct also kept.

Usage:
    cd "Desktop/Personal trading"
    python -m strategies.crypto_momentum.backtest.run_backtest                 # all
    python -m strategies.crypto_momentum.backtest.run_backtest BTCUSD
    python -m strategies.crypto_momentum.backtest.run_backtest --sweep BTCUSD
"""

import sys
import logging
from pathlib import Path

import numpy as np
import pandas as pd

_HERE = Path(__file__).parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parents[1] / "common"))   # report.py

from fetch_data import load, TICKERS
from report import print_report

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger(__name__)
_RESULTS = _HERE / "results"

# ── Parameters ───────────────────────────────────────────────────────────────────
N_ENTRY  = 20      # Donchian breakout lookback (entry)
N_EXIT   = 10      # opposite Donchian channel (trend exit)
ATR_LEN  = 14
ATR_MULT = 3.0     # trailing stop = ATR_MULT × ATR
COST_BPS = 10.0    # crypto round-turn cost (spread+slippage), bps of price


def _atr(df, n):
    h, l, c = df["high"], df["low"], df["close"]
    pc = c.shift(1)
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean()


def run_one(ticker, n_entry=N_ENTRY, n_exit=N_EXIT, atr_mult=ATR_MULT, cost_bps=COST_BPS, df=None):
    df = (df if df is not None else load(ticker)).copy()
    df["ehi"] = df["high"].rolling(n_entry).max().shift(1)
    df["elo"] = df["low"].rolling(n_entry).min().shift(1)
    df["xlo"] = df["low"].rolling(n_exit).min().shift(1)
    df["xhi"] = df["high"].rolling(n_exit).max().shift(1)
    df["atr"] = _atr(df, ATR_LEN)
    logger.info("%s: %d daily bars | %s → %s", ticker, len(df), df.index.min().date(), df.index.max().date())

    trades = []
    pos = 0
    entry = stop = entry_dt = R0 = None

    def close_t(dt, px, reason):
        nonlocal pos, entry, stop, entry_dt, R0
        gross = (px - entry) if pos > 0 else (entry - px)
        cost_r = (cost_bps / 10000.0 * entry) / R0 if R0 > 0 else 0
        trades.append({
            "date": entry_dt.date(), "ticker": ticker,
            "direction": "BUY" if pos > 0 else "SELL",
            "entry_date": entry_dt.date(), "entry_price": round(entry, 6),
            "exit_date": dt.date(), "exit_price": round(px, 6), "exit_reason": reason,
            "pnl_pts": round(gross / R0 - cost_r if R0 > 0 else 0, 4),       # R-multiple
            "pnl_pct": round((px - entry) / entry * 100 * (1 if pos > 0 else -1), 4),
        })
        pos = 0; entry = stop = entry_dt = R0 = None

    for dt, r in df.iterrows():
        c, atr = float(r["close"]), r["atr"]
        if np.isnan(atr) or np.isnan(r["ehi"]):
            continue
        if pos == 0:
            if c > r["ehi"]:
                pos, entry, entry_dt, R0 = 1, c, dt, atr_mult * atr; stop = c - atr_mult * atr
            elif c < r["elo"]:
                pos, entry, entry_dt, R0 = -1, c, dt, atr_mult * atr; stop = c + atr_mult * atr
            continue
        if pos > 0:
            stop = max(stop, c - atr_mult * atr)
            if c <= stop:       close_t(dt, stop, "SL")
            elif c < r["xlo"]:  close_t(dt, c, "TIME")
        else:
            stop = min(stop, c + atr_mult * atr)
            if c >= stop:       close_t(dt, stop, "SL")
            elif c > r["xhi"]:  close_t(dt, c, "TIME")

    n = len(trades)
    yrs = max((df.index.max() - df.index.min()).days / 365.25, 0.1)
    logger.info("%s → %d trades (%.0f/yr)", ticker, n, n / yrs)
    return pd.DataFrame(trades)


def _sweep(ticker):
    df = load(ticker)
    print(f"\n── Sweep — {ticker}  (N_entry, N_exit, ATR mult) " + "─" * 8)
    print(f"  {'Nent':>4} {'Nex':>4} {'ATRx':>5} {'trades':>6} {'WR%':>5} {'PF':>5} {'totR':>8} "
          f"{'expR':>7} {'maxDD':>7} {'tot%':>8}")
    for ne in (10, 20, 40):
        for nx in (10, 20):
            for am in (2.0, 3.0):
                t = run_one(ticker, n_entry=ne, n_exit=nx, atr_mult=am, df=df)
                if t.empty:
                    continue
                p = t["pnl_pts"]
                pf = p[p > 0].sum() / abs(p[p < 0].sum()) if (p < 0).any() else float("inf")
                cum = p.cumsum(); mdd = (cum.cummax() - cum).max()
                print(f"  {ne:>4} {nx:>4} {am:>5.1f} {len(t):>6} {(p>0).mean()*100:>5.1f} {pf:>5.2f} "
                      f"{p.sum():>8.1f} {p.mean():>7.3f} {mdd:>7.1f} {t['pnl_pct'].sum():>7.0f}%")


def main(tickers=None):
    targets = tickers or TICKERS
    _RESULTS.mkdir(exist_ok=True)
    print(f"\n  Crypto Momentum — Donchian {N_ENTRY}/{N_EXIT} breakout, {ATR_MULT}×ATR trailing stop, "
          f"cost {COST_BPS}bps  [P&L in R]")
    for ticker in targets:
        try:
            df = load(ticker)
        except FileNotFoundError as e:
            print(f"  {ticker}: {e}"); continue
        t = run_one(ticker, df=df)
        if t.empty:
            print(f"  {ticker}: no trades"); continue
        print_report(t, f"{ticker}  (Crypto Momentum / Donchian — units = R)")
        print(f"  Sum % return (1 unit/trade): {t['pnl_pct'].sum():.0f}%   Long {(t.direction=='BUY').sum()} / Short {(t.direction=='SELL').sum()}")
        t.to_csv(_RESULTS / f"{ticker}_trades.csv", index=False)


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--sweep" in args:
        args.remove("--sweep")
        for t in ([a.upper() for a in args] or TICKERS):
            _sweep(t)
    else:
        main([a.upper() for a in args] if args else None)
