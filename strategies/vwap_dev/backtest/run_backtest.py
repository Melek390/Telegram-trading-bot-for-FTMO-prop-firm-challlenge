"""
strategies/vwap_dev/backtest/run_backtest.py

VWAP Pullback (trend continuation) strategy — as used by profitable prop firm traders.

Strategy logic:
  Trend   — price stays on ONE side of VWAP for N_TREND_BARS consecutive 1-min closes
  Entry   — first bar that PULLS BACK to the VWAP zone AND closes back in trend direction
             (this is the "confirmation candle" that institutional algos act on)
  TP      — ±TP_SIGMA × σ from VWAP in the trend direction
  SL      — ±SL_SIGMA × σ from VWAP just beyond VWAP (tight stop)

Direction:
  Uptrend   (N bars all above VWAP) + low touches VWAP zone + close > VWAP → BUY
  Downtrend (N bars all below VWAP) + high touches VWAP zone + close < VWAP → SELL

Why it works: institutions benchmark execution vs VWAP. Real buy/sell orders cluster
at VWAP on pullbacks — you trade WITH that flow, not against it.

Usage:
    cd "Desktop/Personal trading"
    python -m strategies.vwap_dev.backtest.run_backtest          # all tickers
    python -m strategies.vwap_dev.backtest.run_backtest SPY      # single ticker
"""

import sys
import logging
from pathlib import Path
from datetime import time as dtime

import numpy as np
import pandas as pd

_HERE = Path(__file__).parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parents[0].parent / "common"))

from fetch_data import load, TICKERS
from report import print_report

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger(__name__)

_RESULTS = _HERE / "results"

# ── Strategy parameters ────────────────────────────────────────────────────────
N_TREND_BARS = 45       # consecutive 1-min closes on same VWAP side = confirmed trend
TOUCH_SIGMA  = 0.3      # within this many σ of VWAP = "pullback zone"
SL_SIGMA     = 0.5      # SL at SL_SIGMA × σ beyond VWAP (tight — VWAP is invalidated)
TP_SIGMA     = 1.0      # TP at TP_SIGMA × σ from VWAP in trend direction
ENTRY_START  = dtime(10, 15)   # allow VWAP 45 min to stabilise
ENTRY_END    = dtime(15, 0)    # no new entries after 3 PM
TIME_STOP    = dtime(15, 45)   # force-close all positions


# ── VWAP computation ───────────────────────────────────────────────────────────

def _vwap_bands(day: pd.DataFrame) -> pd.DataFrame:
    """Intraday VWAP + cumulative std per bar. Same index as day."""
    tp      = (day["high"] + day["low"] + day["close"]) / 3
    cum_vol = day["volume"].cumsum().replace(0, np.nan)
    vwap    = (tp * day["volume"]).cumsum() / cum_vol
    cum_std = (tp - vwap).expanding().std().fillna(0)
    return pd.DataFrame({"vwap": vwap, "cum_std": cum_std}, index=day.index)


# ── Core backtest ──────────────────────────────────────────────────────────────

def run_one(
    ticker:       str,
    n_trend_bars: int   = N_TREND_BARS,
    sl_sigma:     float = SL_SIGMA,
    tp_sigma:     float = TP_SIGMA,
    df:           pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Run full VWAP-pullback backtest for one ticker."""
    if df is None:
        logger.info("Loading %s data...", ticker)
        df = load(ticker)

    start_str = df.index.normalize().min().strftime("%Y-%m-%d")
    end_str   = df.index.normalize().max().strftime("%Y-%m-%d")
    logger.info("%s: %d bars | %s → %s", ticker, len(df), start_str, end_str)

    trading_dates = df.index.normalize().unique().sort_values()
    counters = dict(total=0, too_short=0, no_trend=0, no_pullback=0, traded=0)
    trades: list[dict] = []

    for ts_date in trading_dates:
        d = ts_date.date()
        counters["total"] += 1

        day = df[df.index.normalize() == ts_date]
        if len(day) < n_trend_bars + 1:
            counters["too_short"] += 1
            continue

        bands = _vwap_bands(day)

        # ── Precompute rolling trend signals ──────────────────────────────────
        # 1 if bar close is above VWAP, else 0
        above = (day["close"] > bands["vwap"]).astype(float)
        below = (day["close"] < bands["vwap"]).astype(float)

        # Rolling min over last n_trend_bars — equals 1 only if ALL bars above/below
        trend_up   = above.rolling(n_trend_bars, min_periods=n_trend_bars).min()
        trend_down = below.rolling(n_trend_bars, min_periods=n_trend_bars).min()

        # ── Scan for first valid pullback entry ───────────────────────────────
        direction   = None
        entry_price = None
        entry_time  = None
        tp = sl     = None
        had_trend   = False
        trend_bars_count = 0

        for i, (ts, bar) in enumerate(day.iterrows()):
            if not (ENTRY_START <= ts.time() <= ENTRY_END):
                continue

            is_uptrend   = trend_up.iloc[i]   == 1.0
            is_downtrend = trend_down.iloc[i]  == 1.0

            if not (is_uptrend or is_downtrend):
                continue

            had_trend = True

            vwap_e = float(bands.at[ts, "vwap"])
            std_e  = float(bands.at[ts, "cum_std"])
            if std_e == 0:
                continue

            price = float(bar["close"])
            low   = float(bar["low"])
            high  = float(bar["high"])
            touch = TOUCH_SIGMA * std_e

            if is_uptrend:
                # Pullback: bar low touched VWAP zone; close confirms above VWAP
                if low <= vwap_e + touch and price > vwap_e:
                    direction        = "BUY"
                    entry_price      = vwap_e          # limit order filled at VWAP
                    entry_time       = ts
                    tp               = vwap_e + tp_sigma * std_e
                    sl               = vwap_e - sl_sigma * std_e
                    trend_bars_count = n_trend_bars
                    break

            elif is_downtrend:
                # Bounce: bar high touched VWAP zone; close confirms below VWAP
                if high >= vwap_e - touch and price < vwap_e:
                    direction        = "SELL"
                    entry_price      = vwap_e          # limit order filled at VWAP
                    entry_time       = ts
                    tp               = vwap_e - tp_sigma * std_e
                    sl               = vwap_e + sl_sigma * std_e
                    trend_bars_count = int(trend_down.iloc[i] * n_trend_bars)
                    break

        if direction is None:
            if had_trend:
                counters["no_pullback"] += 1
            else:
                counters["no_trend"] += 1
            continue

        counters["traded"] += 1

        # ── Simulate trade on remaining 1-min bars ────────────────────────────
        remaining = day[
            (day.index > entry_time) &
            (day.index.time <= TIME_STOP)
        ]

        exit_price  = None
        exit_reason = "TIME"

        for _, row in remaining.iterrows():
            lo, hi = float(row["low"]), float(row["high"])
            if direction == "BUY":
                if lo <= sl:
                    exit_price, exit_reason = sl, "SL"; break
                if hi >= tp:
                    exit_price, exit_reason = tp, "TP"; break
            else:
                if hi >= sl:
                    exit_price, exit_reason = sl, "SL"; break
                if lo <= tp:
                    exit_price, exit_reason = tp, "TP"; break

        if exit_price is None:
            exit_price = float(remaining.iloc[-1]["close"]) if not remaining.empty else entry_price

        raw_pnl  = (exit_price - entry_price) if direction == "BUY" else (entry_price - exit_price)
        risk_pts = abs(entry_price - sl)

        trades.append({
            "date":         d,
            "ticker":       ticker,
            "direction":    direction,
            "entry_time":   entry_time,
            "entry_price":  round(entry_price, 4),
            "stop_loss":    round(sl, 4),
            "take_profit":  round(tp, 4),
            "exit_price":   round(exit_price, 4),
            "exit_reason":  exit_reason,
            "trend_bars":   trend_bars_count,
            "risk_pts":     round(risk_pts, 4),
            "pnl_pts":      round(raw_pnl, 4),
            "pnl_pct":      round(raw_pnl / entry_price * 100, 4),
            "rr_achieved":  round(raw_pnl / risk_pts, 2) if risk_pts > 0 else 0,
        })

    logger.info(
        "%s → total: %d | too short: %d | no trend: %d | no pullback: %d | traded: %d",
        ticker, counters["total"], counters["too_short"],
        counters["no_trend"], counters["no_pullback"], counters["traded"],
    )
    return pd.DataFrame(trades)


# ── Entry point ────────────────────────────────────────────────────────────────

def main(tickers: list[str] | None = None):
    targets = tickers or TICKERS

    # ── Step 1: data coverage ─────────────────────────────────────────────────
    loaded: dict[str, pd.DataFrame] = {}
    print("\n── Data coverage " + "─" * 38)
    for ticker in targets:
        try:
            df = load(ticker)
            n_days = df.index.normalize().nunique()
            start  = df.index.normalize().min().date()
            end    = df.index.normalize().max().date()
            loaded[ticker] = df
            print(f"  {ticker:<6}  {n_days} trading days  [{start} → {end}]")
        except FileNotFoundError:
            print(f"  {ticker:<6}  no data — run fetch_polygon.py first")

    if not loaded:
        print("  No data found. Exiting.")
        return

    # ── Step 2: parameter prompt ──────────────────────────────────────────────
    print(f"\n  Strategy: VWAP Pullback (trend continuation)")
    print(f"  Entry: pullback to VWAP after N consecutive bars on one side")
    print(f"  TP: ±TP_σ from VWAP in trend direction  |  SL: ±SL_σ beyond VWAP")
    print()

    def _ask(prompt, default):
        try:
            val = input(f"  {prompt} [Enter = {default}]: ").strip()
            return type(default)(val) if val else default
        except (ValueError, EOFError):
            return default

    n_trend_bars = _ask(f"Trend bars (consecutive closes same side)", N_TREND_BARS)
    sl_sigma     = _ask(f"SL sigma (beyond VWAP)", SL_SIGMA)
    tp_sigma     = _ask(f"TP sigma (from VWAP in trend direction)", TP_SIGMA)

    rr = tp_sigma / max(sl_sigma, 0.01)
    print(f"\n  → {n_trend_bars} trend bars | SL ±{sl_sigma}σ | TP ±{tp_sigma}σ | R:R ≈ {rr:.1f}:1\n")

    # ── Step 3: run backtest ──────────────────────────────────────────────────
    _RESULTS.mkdir(exist_ok=True)

    for ticker, df in loaded.items():
        trades = run_one(ticker, n_trend_bars=n_trend_bars,
                         sl_sigma=sl_sigma, tp_sigma=tp_sigma, df=df)
        if not trades.empty:
            print_report(trades, ticker)
            path = _RESULTS / f"{ticker}_trades.csv"
            trades.to_csv(path, index=False)
            print(f"  Trade log saved → {path}")


if __name__ == "__main__":
    args = sys.argv[1:]
    main([a.upper() for a in args] if args else None)
