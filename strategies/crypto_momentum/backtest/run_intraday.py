"""
strategies/crypto_momentum/backtest/run_intraday.py

Does the daily Donchian breakout (PF 3-5, but only ~7-13 trades/yr) survive on
LOWER timeframes for more trades? Runs the SAME engine (run_one) on Binance
1h + 15m BTC/ETH (data_collecting/), sweeping the channel length in BARS.

Honest prior: trend/breakout edges usually DEGRADE at higher frequency (worse
trend:noise, costs bite more). Testing, not assuming.

Usage:  python -m strategies.crypto_momentum.backtest.run_intraday
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

_HERE = Path(__file__).parent
sys.path.insert(0, str(_HERE))
from run_backtest import run_one            # Donchian + ATR chandelier, P&L in R

DATA = _HERE.parents[1] / "ppo_trader" / "data_collecting"
COST_BPS = 10.0                              # crypto round-turn (taker+spread), bps

# channel lengths per TF (in BARS). BARS_DAY = bars per calendar day.
BARS_DAY = {"1d": 1, "1h": 24, "15m": 96, "5m": 288}
GRID = {
    "1d":  [(10, 5), (20, 10), (40, 20)],                    # 10d,20d,40d
    "1h":  [(24, 12), (72, 24), (168, 48), (480, 120)],      # 1d,3d,7d,20d
    "15m": [(96, 48), (192, 96), (480, 120), (960, 240)],    # 1d,2d,5d,10d
    "5m":  [(288, 144), (576, 288), (1440, 360), (2880, 720)],  # 1d,2d,5d,10d
}


def stats(t):
    p = t["pnl_pts"]
    pf = p[p > 0].sum() / abs(p[p < 0].sum()) if (p < 0).any() else 99.0
    cum = p.cumsum(); mdd = (cum.cummax() - cum).max()
    return len(t), (p > 0).mean() * 100, pf, p.sum(), mdd


if __name__ == "__main__":
    only = sys.argv[1] if len(sys.argv) > 1 else None   # optional: run one TF
    print("DONCHIAN breakout across timeframes (ATR 2.0x trail, cost 10bps, P&L in R)\n")
    print(f"{'TF':>4} {'sym':>4} {'chan~days':>9} {'Nent':>5} {'Nex':>5} {'trades':>7} "
          f"{'tr/yr':>6} {'WR%':>5} {'PF':>5} {'totR':>7} {'maxDD':>6}")
    for tf, grid in GRID.items():
        if only and tf != only:
            continue
        for sym in ["BTCUSDT", "ETHUSDT"]:
            path = DATA / f"{sym}_{tf}.parquet"
            if not path.exists():
                print(f"{tf:>4} {sym[:3]:>4}  (no data yet: {path.name})"); continue
            df = pd.read_parquet(path)
            yrs = max((df.index.max() - df.index.min()).days / 365.25, 0.1)
            for ne, nx in grid:
                t = run_one(sym, n_entry=ne, n_exit=nx, atr_mult=2.0, cost_bps=COST_BPS, df=df)
                if t.empty:
                    continue
                n, wr, pf, tot, mdd = stats(t)
                cd = ne / BARS_DAY[tf]
                print(f"{tf:>4} {sym[:3]:>4} {cd:>8.0f}d {ne:>5} {nx:>5} {n:>7} {n/yrs:>6.0f} "
                      f"{wr:>5.1f} {pf:>5.2f} {tot:>7.1f} {mdd:>6.1f}")
        print()
