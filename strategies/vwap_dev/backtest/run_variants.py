"""
strategies/vwap_dev/backtest/run_variants.py

Attribution: WHERE did the optimistic PF 2.66 go?
  A) entry at confirming bar CLOSE, VWAP-anchored bracket, ZERO costs
     → isolates the entry-price effect (vs phantom limit-at-VWAP fills)
  B) honest LIMIT at VWAP: after 45-bar trend, rest a limit at VWAP; fill ONLY
     when a bar's LOW actually trades through VWAP (low <= vwap). No close-
     confirmation (can't condition a resting order on the future close).
     Bracket: SL vwap−0.5σ / TP vwap+1σ. Tradeable on cTrader (LIMIT orders
     allow absolute SL/TP). Run with zero costs AND with spread.
"""

import sys
import logging
from pathlib import Path
from datetime import time as dtime

import numpy as np
import pandas as pd

_HERE = Path(__file__).parent
sys.path.insert(0, str(_HERE))
from fetch_data import load

logging.basicConfig(level=logging.WARNING)

N_TREND, TOUCH_SIG, SL_SIG, TP_SIG = 45, 0.3, 0.5, 1.0
ENTRY_START, ENTRY_END, TIME_STOP = dtime(10, 15), dtime(15, 0), dtime(15, 45)


def run(ticker, variant, spread=0.0, slip=0.0, min_sl=0.0):
    df = load(ticker)
    trades = []
    for day_ts, day in df.groupby(df.index.normalize()):
        if len(day) < N_TREND + 1:
            continue
        tpx = (day["high"] + day["low"] + day["close"]) / 3
        cvol = day["volume"].cumsum().replace(0, np.nan)
        vwap = (tpx * day["volume"]).cumsum() / cvol
        sd = (tpx - vwap).expanding().std().fillna(0)
        above = (day["close"] > vwap).astype(float)
        below = (day["close"] < vwap).astype(float)
        t_up = above.rolling(N_TREND, min_periods=N_TREND).min()
        t_dn = below.rolling(N_TREND, min_periods=N_TREND).min()

        direction = entry = sl = tp = entry_ts = None
        for i, (ts, bar) in enumerate(day.iterrows()):
            if not (ENTRY_START <= ts.time() <= ENTRY_END):
                continue
            v, s = float(vwap.iloc[i]), float(sd.iloc[i])
            if s <= 0:
                continue
            c, lo, hi = float(bar["close"]), float(bar["low"]), float(bar["high"])
            if variant == "A":   # market at close of confirming bar, VWAP bracket
                if t_up.iloc[i] == 1.0 and lo <= v + TOUCH_SIG * s and c > v:
                    sl_p, tp_p = v - SL_SIG * s, v + TP_SIG * s
                    if (c - sl_p) >= min_sl and tp_p > c:
                        direction, entry, sl, tp, entry_ts = "BUY", c, sl_p, tp_p, ts; break
                elif t_dn.iloc[i] == 1.0 and hi >= v - TOUCH_SIG * s and c < v:
                    sl_p, tp_p = v + SL_SIG * s, v - TP_SIG * s
                    if (sl_p - c) >= min_sl and tp_p < c:
                        direction, entry, sl, tp, entry_ts = "SELL", c, sl_p, tp_p, ts; break
            else:                # B: honest limit AT vwap — fill only if traded through
                if t_up.iloc[i] == 1.0 and lo <= v:
                    sl_p, tp_p = v - SL_SIG * s, v + TP_SIG * s
                    if (v - sl_p) >= min_sl:
                        direction, entry, sl, tp, entry_ts = "BUY", v, sl_p, tp_p, ts; break
                elif t_dn.iloc[i] == 1.0 and hi >= v:
                    sl_p, tp_p = v + SL_SIG * s, v - TP_SIG * s
                    if (sl_p - v) >= min_sl:
                        direction, entry, sl, tp, entry_ts = "SELL", v, sl_p, tp_p, ts; break
        if direction is None:
            continue

        # same-bar adverse move can stop the LIMIT fill immediately (bar traded through)
        first_bar = day.loc[entry_ts]
        exit_px, reason = None, None
        if variant == "B":
            flo, fhi = float(first_bar["low"]), float(first_bar["high"])
            if direction == "BUY" and flo <= sl:   exit_px, reason = sl - slip, "SL"
            if direction == "SELL" and fhi >= sl:  exit_px, reason = sl + slip, "SL"

        if exit_px is None:
            remaining = day[(day.index > entry_ts) & (day.index.time <= TIME_STOP)]
            reason = "TIME"
            for _, row in remaining.iterrows():
                lo, hi = float(row["low"]), float(row["high"])
                if direction == "BUY":
                    if lo <= sl: exit_px, reason = sl - slip, "SL"; break
                    if hi >= tp: exit_px, reason = tp, "TP"; break
                else:
                    if hi >= sl: exit_px, reason = sl + slip, "SL"; break
                    if lo <= tp: exit_px, reason = tp, "TP"; break
            if exit_px is None:
                exit_px = float(remaining["close"].iloc[-1]) if len(remaining) else entry
        gross = (exit_px - entry) if direction == "BUY" else (entry - exit_px)
        trades.append({"date": day_ts.date(), "pnl_pts": gross - spread, "exit_reason": reason})
    return pd.DataFrame(trades)


def report(label, t):
    p = t["pnl_pts"]
    pf = p[p > 0].sum() / abs(p[p < 0].sum()) if (p < 0).any() else 99
    print(f"{label:48} {len(t):>5} tr | WR {(p>0).mean()*100:>4.1f}% | PF {pf:>4.2f} | tot {p.sum():>7.0f} pts")


if __name__ == "__main__":
    tk = sys.argv[1].upper() if len(sys.argv) > 1 else "US100"
    report("A entry@close, VWAP bracket, ZERO cost",      run(tk, "A"))
    report("B LIMIT@vwap honest fill, ZERO cost",          run(tk, "B"))
    report("B LIMIT@vwap honest fill, spread2.5/slip1.5",  run(tk, "B", spread=2.5, slip=1.5, min_sl=10))
    print("DONE")
