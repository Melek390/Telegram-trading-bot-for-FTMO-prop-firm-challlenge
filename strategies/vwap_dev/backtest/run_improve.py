"""
strategies/vwap_dev/backtest/run_improve.py

Can HONEST-execution VWAP Pullback be made profitable? Sweep the evidence-backed
edits on the limit-at-VWAP engine (the only variant with residual edge):
  - wider SL (whipsaw at VWAP), TP re-sweep
  - min stop-distance vs spread (15/20 pts)
  - volatility regime filter (prior-day ATR >= its 60d median)
  - limit OFFSET below VWAP (deeper pullback, better fill)
All with spread 2.5 + stop slip 1.5, US100, 8yr. Preprocesses per-day arrays once
so the config sweep is fast. P&L in points, PF is the metric.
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

N_TREND, TOUCH_SIG = 45, 0.3
ENTRY_START, ENTRY_END, TIME_STOP = dtime(10, 15), dtime(15, 0), dtime(15, 45)
SPREAD, SLIP = 2.5, 1.5


def preprocess(ticker):
    df = load(ticker)
    days = []
    for day_ts, day in df.groupby(df.index.normalize()):
        if len(day) < N_TREND + 1:
            continue
        tpx = (day["high"] + day["low"] + day["close"]) / 3
        cvol = day["volume"].cumsum().replace(0, np.nan)
        vwap = ((tpx * day["volume"]).cumsum() / cvol).to_numpy()
        sd = (tpx - vwap).expanding().std().fillna(0).to_numpy()
        above = (day["close"].to_numpy() > vwap).astype(float)
        below = (day["close"].to_numpy() < vwap).astype(float)
        up = pd.Series(above).rolling(N_TREND, min_periods=N_TREND).min().to_numpy()
        dn = pd.Series(below).rolling(N_TREND, min_periods=N_TREND).min().to_numpy()
        times = np.array([t.time() for t in day.index])
        days.append(dict(date=day_ts, h=day["high"].to_numpy(), l=day["low"].to_numpy(),
                         c=day["close"].to_numpy(), vwap=vwap, sd=sd, up=up, dn=dn,
                         times=times, dh=float(day["high"].max()), dl=float(day["low"].min()),
                         dc=float(day["close"].iloc[-1])))
    # prior-day ATR(14) + 60d median for the regime filter
    dh = np.array([d["dh"] for d in days]); dl = np.array([d["dl"] for d in days])
    dc = np.array([d["dc"] for d in days])
    pc = np.roll(dc, 1); pc[0] = np.nan
    tr = np.nanmax(np.vstack([dh - dl, np.abs(dh - pc), np.abs(dl - pc)]), axis=0)
    atr = pd.Series(tr).rolling(14).mean()
    med = atr.rolling(60, min_periods=20).median()
    atr_prev = atr.shift(1).to_numpy(); med_prev = med.shift(1).to_numpy()
    return days, atr_prev, med_prev


def run_cfg(days, atr_prev, med_prev, sl_sig, tp_sig, off_sig=0.0, min_sl=10.0, regime=0.0):
    out = []
    for k, D in enumerate(days):
        if regime > 0:
            a, m = atr_prev[k], med_prev[k]
            if not (np.isfinite(a) and np.isfinite(m) and m > 0 and a / m >= regime):
                continue
        n = len(D["c"])
        entry = None
        for i in range(n):
            t = D["times"][i]
            if not (ENTRY_START <= t <= ENTRY_END):
                continue
            v, s = D["vwap"][i], D["sd"][i]
            if s <= 0:
                continue
            if D["up"][i] == 1.0:
                lim = v - off_sig * s; sl_p = v - sl_sig * s; tp_p = v + tp_sig * s
                if D["l"][i] <= lim and (lim - sl_p) >= min_sl:
                    entry, side, sl, tp, ei = lim, 1, sl_p, tp_p, i; break
            if D["dn"][i] == 1.0:
                lim = v + off_sig * s; sl_p = v + sl_sig * s; tp_p = v - tp_sig * s
                if D["h"][i] >= lim and (sl_p - lim) >= min_sl:
                    entry, side, sl, tp, ei = lim, -1, sl_p, tp_p, i; break
        if entry is None:
            continue
        # same-bar stop (bar can trade through limit AND stop)
        exit_px = None
        if side > 0 and D["l"][ei] <= sl:   exit_px = sl - SLIP
        if side < 0 and D["h"][ei] >= sl:   exit_px = sl + SLIP
        if exit_px is None:
            exit_px = None
            last_c = entry
            for j in range(ei + 1, n):
                if D["times"][j] > TIME_STOP:
                    break
                lo, hi = D["l"][j], D["h"][j]
                last_c = D["c"][j]
                if side > 0:
                    if lo <= sl: exit_px = sl - SLIP; break
                    if hi >= tp: exit_px = tp; break
                else:
                    if hi >= sl: exit_px = sl + SLIP; break
                    if lo <= tp: exit_px = tp; break
            if exit_px is None:
                exit_px = last_c
        pnl = (exit_px - entry) * side - SPREAD
        out.append((D["date"].year, pnl))
    return out


def stats(tr):
    p = np.array([x[1] for x in tr])
    if len(p) == 0 or not (p < 0).any():
        return len(p), 0, 0, 0
    pf = p[p > 0].sum() / abs(p[p < 0].sum())
    return len(p), (p > 0).mean() * 100, pf, p.sum()


if __name__ == "__main__":
    tk = sys.argv[1].upper() if len(sys.argv) > 1 else "US100"
    days, atrp, medp = preprocess(tk)
    print(f"{tk}: {len(days)} sessions preprocessed. spread {SPREAD} slip {SLIP}\n")
    cfgs = [
        # (label, sl, tp, off, min_sl, regime)
        ("baseline  sl.5 tp1  minSL10",        0.5, 1.0, 0.0, 10, 0.0),
        ("minSL15",                             0.5, 1.0, 0.0, 15, 0.0),
        ("minSL20",                             0.5, 1.0, 0.0, 20, 0.0),
        ("wider SL .75",                        0.75, 1.0, 0.0, 10, 0.0),
        ("wider SL 1.0",                        1.0, 1.0, 0.0, 10, 0.0),
        ("TP 1.5",                              0.5, 1.5, 0.0, 10, 0.0),
        ("TP 2.0",                              0.5, 2.0, 0.0, 10, 0.0),
        ("SL.75 TP1.5",                         0.75, 1.5, 0.0, 10, 0.0),
        ("offset .1",                           0.5, 1.0, 0.1, 10, 0.0),
        ("offset .2",                           0.5, 1.0, 0.2, 10, 0.0),
        ("offset .1 SL.75",                     0.75, 1.0, 0.1, 10, 0.0),
        ("regime1.1",                           0.5, 1.0, 0.0, 10, 1.1),
        ("regime1.1 SL.75",                     0.75, 1.0, 0.0, 10, 1.1),
        ("regime1.1 minSL15",                   0.5, 1.0, 0.0, 15, 1.1),
        ("regime1.1 SL.75 TP1.5",               0.75, 1.5, 0.0, 10, 1.1),
        ("regime1.1 off.1 SL.75",               0.75, 1.0, 0.1, 10, 1.1),
    ]
    print(f"{'config':30} {'trades':>6} {'WR%':>5} {'PF':>5} {'totPts':>8}")
    results = {}
    for label, sl, tp, off, ms, rg in cfgs:
        tr = run_cfg(days, atrp, medp, sl, tp, off, ms, rg)
        n, wr, pf, tot = stats(tr)
        results[label] = tr
        print(f"{label:30} {n:>6} {wr:>5.1f} {pf:>5.2f} {tot:>8.0f}")
    # per-year for the top-3 PF with >=250 trades
    ranked = sorted(results.items(),
                    key=lambda kv: -(stats(kv[1])[2] if stats(kv[1])[0] >= 250 else 0))[:3]
    for label, tr in ranked:
        p = pd.DataFrame(tr, columns=["yr", "pnl"])
        line = " ".join(
            f"{y}:{(g['pnl'][g['pnl']>0].sum()/abs(g['pnl'][g['pnl']<0].sum()) if (g['pnl']<0).any() else 99):.2f}"
            for y, g in p.groupby("yr"))
        print(f"\nper-year PF — {label}\n  {line}")
    print("\nDONE")
