"""
strategies/vwap_dev/backtest/run_realistic.py

VWAP Pullback under LIVE-LIKE conditions — answers "is the edge still there
when we trade it the way the bot actually can?"

Differences vs run_backtest.py (the optimistic version):
  ENTRY  : MARKET at the CLOSE of the confirming bar (no limit-at-VWAP look-ahead)
  BRACKET: anchored to VWAP (the fix being deployed live):
             long  SL = VWAP − SL_SIG·σ   TP = VWAP + TP_SIG·σ
           → sl_dist = (close − VWAP) + SL_SIG·σ  (bigger than 0.5σ)
             tp_dist = (VWAP + TP_SIG·σ) − close  (smaller than TP_SIG·σ)
  SPREAD : SPREAD_PTS charged per round turn; extra SLIP_PTS on stop exits
  FILTER : skip if stop distance < MIN_SL_PTS (spread-level stops = untradeable)
           skip if tp_dist <= 0 (already past target)
  TIME   : 15:45 ET force close (market, spread charged)

Usage:
    python -m strategies.vwap_dev.backtest.run_realistic US100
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

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger(__name__)

# live params
N_TREND, TOUCH_SIG, SL_SIG, TP_SIG = 45, 0.3, 0.5, 1.0
ENTRY_START, ENTRY_END, TIME_STOP = dtime(10, 15), dtime(15, 0), dtime(15, 45)
# live-condition model (US100)
SPREAD_PTS = 2.5     # round-turn spread cost, points
SLIP_PTS   = 1.5     # extra slippage when the STOP is hit
MIN_SL_PTS = 10.0    # skip trades whose stop distance is spread-level


def run_realistic(ticker: str) -> pd.DataFrame:
    df = load(ticker)
    logger.info("%s: %d bars | %s → %s", ticker, len(df),
                df.index.min().date(), df.index.max().date())
    trades = []
    for day_ts, day in df.groupby(df.index.normalize()):
        if len(day) < N_TREND + 1:
            continue
        tp_price = (day["high"] + day["low"] + day["close"]) / 3
        cvol = day["volume"].cumsum().replace(0, np.nan)
        vwap = (tp_price * day["volume"]).cumsum() / cvol
        sd   = (tp_price - vwap).expanding().std().fillna(0)
        above = (day["close"] > vwap).astype(float)
        below = (day["close"] < vwap).astype(float)
        t_up = above.rolling(N_TREND, min_periods=N_TREND).min()
        t_dn = below.rolling(N_TREND, min_periods=N_TREND).min()

        entry = direction = sl = tp = entry_ts = None
        for i, (ts, bar) in enumerate(day.iterrows()):
            if not (ENTRY_START <= ts.time() <= ENTRY_END):
                continue
            v, s = float(vwap.iloc[i]), float(sd.iloc[i])
            if s <= 0:
                continue
            c, lo, hi = float(bar["close"]), float(bar["low"]), float(bar["high"])
            if t_up.iloc[i] == 1.0 and lo <= v + TOUCH_SIG * s and c > v:
                sl_p, tp_p = v - SL_SIG * s, v + TP_SIG * s
                if (c - sl_p) >= MIN_SL_PTS and tp_p > c:
                    direction, entry, sl, tp, entry_ts = "BUY", c, sl_p, tp_p, ts
                    break
            elif t_dn.iloc[i] == 1.0 and hi >= v - TOUCH_SIG * s and c < v:
                sl_p, tp_p = v + SL_SIG * s, v - TP_SIG * s
                if (sl_p - c) >= MIN_SL_PTS and tp_p < c:
                    direction, entry, sl, tp, entry_ts = "SELL", c, sl_p, tp_p, ts
                    break
        if direction is None:
            continue

        remaining = day[(day.index > entry_ts) & (day.index.time <= TIME_STOP)]
        exit_px, reason = None, "TIME"
        for _, row in remaining.iterrows():
            lo, hi = float(row["low"]), float(row["high"])
            if direction == "BUY":
                if lo <= sl:  exit_px, reason = sl - SLIP_PTS, "SL"; break
                if hi >= tp:  exit_px, reason = tp, "TP"; break
            else:
                if hi >= sl:  exit_px, reason = sl + SLIP_PTS, "SL"; break
                if lo <= tp:  exit_px, reason = tp, "TP"; break
        if exit_px is None:
            exit_px = float(remaining["close"].iloc[-1]) if len(remaining) else entry
        gross = (exit_px - entry) if direction == "BUY" else (entry - exit_px)
        trades.append({"date": day_ts.date(), "direction": direction,
                       "exit_reason": reason, "pnl_pts": gross - SPREAD_PTS})
    return pd.DataFrame(trades)


if __name__ == "__main__":
    ticker = (sys.argv[1].upper() if len(sys.argv) > 1 else "US100")
    t = run_realistic(ticker)
    p = t["pnl_pts"]
    pf = p[p > 0].sum() / abs(p[p < 0].sum())
    cum = p.cumsum(); mdd = (cum.cummax() - cum).max()
    print(f"\nREALISTIC VWAP ({ticker}, live conditions: market@close, VWAP-anchored bracket, "
          f"spread {SPREAD_PTS}+slip {SLIP_PTS}, minSL {MIN_SL_PTS}pts)")
    print(f"TOTAL: {len(t)} trades | WR {(p>0).mean()*100:.1f}% | PF {pf:.2f} | "
          f"totPts {p.sum():.0f} | maxDD {mdd:.0f}pts")
    t["yr"] = pd.to_datetime(t["date"]).dt.year
    print(f"{'year':>5} {'trades':>6} {'WR%':>5} {'PF':>5} {'totPts':>8}")
    for y, g in t.groupby("yr"):
        q = g["pnl_pts"]; pfy = q[q > 0].sum() / abs(q[q < 0].sum()) if (q < 0).any() else 99
        print(f"{y:>5} {len(g):>6} {(q>0).mean()*100:>5.1f} {pfy:>5.2f} {q.sum():>8.0f}")
    print("exit mix:", t["exit_reason"].value_counts().to_dict())
    print("DONE")
