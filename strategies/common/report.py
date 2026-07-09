"""
strategies/orb15/backtest/report.py

Performance metrics and reporting for the ORB backtest.

Metrics computed:
  - Win rate, Profit factor, Sharpe ratio (annualised)
  - Max drawdown, CAGR, Expectancy
  - Breakdown by exit type (TP / SL / Time) and direction (Long / Short)
  - Monthly P&L summary table
"""

from pathlib import Path

import numpy as np
import pandas as pd

_HERE     = Path(__file__).parent
_RESULTS  = _HERE / "results"
_RESULTS.mkdir(exist_ok=True)

TRADING_DAYS_PER_YEAR = 252


def compute_metrics(trades: pd.DataFrame) -> dict:
    if trades.empty:
        return {"error": "No trades to report."}

    pnl    = trades["pnl_pts"]
    wins   = pnl[pnl > 0]
    losses = pnl[pnl < 0]

    # ── Core stats ─────────────────────────────────────────────────────────────
    n_trades      = len(trades)
    win_rate      = len(wins) / n_trades * 100
    gross_profit  = wins.sum()
    gross_loss    = abs(losses.sum())
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float("inf")
    expectancy    = pnl.mean()
    avg_win       = wins.mean()   if not wins.empty   else 0.0
    avg_loss      = losses.mean() if not losses.empty else 0.0

    # ── Sharpe (annualised, per-day P&L) ──────────────────────────────────────
    daily_pnl  = trades.groupby("date")["pnl_pts"].sum()
    sharpe     = (
        daily_pnl.mean() / daily_pnl.std() * np.sqrt(TRADING_DAYS_PER_YEAR)
        if daily_pnl.std() > 0 else 0.0
    )

    # ── Drawdown on cumulative P&L curve ──────────────────────────────────────
    cum_pnl    = pnl.cumsum()
    roll_max   = cum_pnl.cummax()
    drawdown   = roll_max - cum_pnl
    max_dd     = drawdown.max()

    # ── CAGR (approximated from total pts return, assuming $1 per pt) ─────────
    n_years = max((trades["date"].max() - trades["date"].min()).days / 365.25, 1)
    total   = pnl.sum()

    # ── Exit / direction breakdown ────────────────────────────────────────────
    tp_count   = (trades["exit_reason"] == "TP").sum()
    sl_count   = (trades["exit_reason"] == "SL").sum()
    time_count = (trades["exit_reason"] == "TIME").sum()
    long_count  = (trades["direction"] == "BUY").sum()
    short_count = (trades["direction"] == "SELL").sum()

    # ── Max consecutive losses ────────────────────────────────────────────────
    is_loss = (pnl <= 0).astype(int)
    max_consec_loss = (
        is_loss * (is_loss.groupby((is_loss != is_loss.shift()).cumsum()).cumcount() + 1)
    ).max()

    return {
        "n_trades":        n_trades,
        "win_rate":        round(win_rate, 1),
        "profit_factor":   round(profit_factor, 2),
        "sharpe_ratio":    round(sharpe, 2),
        "max_drawdown":    round(max_dd, 4),
        "total_pnl_pts":   round(total, 4),
        "avg_win_pts":     round(avg_win, 4),
        "avg_loss_pts":    round(avg_loss, 4),
        "expectancy_pts":  round(expectancy, 4),
        "max_consec_loss": int(max_consec_loss),
        "n_years":         round(n_years, 1),
        "tp_exits":        int(tp_count),
        "sl_exits":        int(sl_count),
        "time_exits":      int(time_count),
        "long_trades":     int(long_count),
        "short_trades":    int(short_count),
    }


def monthly_table(trades: pd.DataFrame) -> pd.DataFrame:
    """Aggregate P&L and trade count by calendar month."""
    if trades.empty:
        return pd.DataFrame()
    t = trades.copy()
    t["month"] = pd.to_datetime(t["date"]).dt.to_period("M")
    return (
        t.groupby("month")
        .agg(
            trades=("pnl_pts", "count"),
            pnl_pts=("pnl_pts", "sum"),
            win_rate=("pnl_pts", lambda x: (x > 0).mean() * 100),
        )
        .round({"pnl_pts": 4, "win_rate": 1})
    )


def print_report(trades: pd.DataFrame, label: str = "") -> None:
    m = compute_metrics(trades)
    w = 54
    sep = "=" * w

    title = f"  Backtest — {label}" if label else "  Backtest Results"
    print(f"\n{sep}\n{title}\n{sep}")

    if "error" in m:
        print(f"  {m['error']}")
        return

    print(f"  Period:              {trades['date'].min()} to {trades['date'].max()}  ({m['n_years']} yrs)")
    print(f"  Total Trades:        {m['n_trades']}")
    print(sep)
    print(f"  Win Rate:            {m['win_rate']}%")
    print(f"  Profit Factor:       {m['profit_factor']}")
    print(f"  Sharpe Ratio:        {m['sharpe_ratio']}")
    print(f"  Max Drawdown:        {m['max_drawdown']:.4f} pts")
    print(f"  Max Consec. Losses:  {m['max_consec_loss']}")
    print(sep)
    print(f"  Total P&L:           {m['total_pnl_pts']:.4f} pts")
    print(f"  Avg Win:             {m['avg_win_pts']:.4f} pts")
    print(f"  Avg Loss:            {m['avg_loss_pts']:.4f} pts")
    print(f"  Expectancy:          {m['expectancy_pts']:.4f} pts/trade")
    print(sep)
    print(f"  Exit breakdown:      TP {m['tp_exits']}  |  SL {m['sl_exits']}  |  Time {m['time_exits']}")
    print(f"  Direction:           Long {m['long_trades']}  |  Short {m['short_trades']}")
    print(sep)

    # Monthly table
    mt = monthly_table(trades)
    if not mt.empty:
        print(f"\n  Monthly P&L (pts)\n  {'-'*46}")
        for period, row in mt.iterrows():
            bar_len = max(0, min(20, int(row["pnl_pts"] * 10)))
            bar_dir = "+" if row["pnl_pts"] >= 0 else "-"
            bar     = bar_dir * bar_len
            print(
                f"  {period}  {row['pnl_pts']:>8.3f} pts  "
                f"WR {row['win_rate']:>4.0f}%  "
                f"({int(row['trades'])} trades)  {bar}"
            )
        print()


def save_trades(trades: pd.DataFrame, ticker: str) -> Path:
    """Save full trade log to CSV for further analysis."""
    path = _RESULTS / f"{ticker}_trades.csv"
    trades.to_csv(path, index=False)
    print(f"  Trade log saved → {path}")
    return path
