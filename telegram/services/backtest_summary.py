"""
services/backtest_summary.py

Loads a strategy's trade log CSV and returns a formatted Telegram HTML summary.
"""

import html
from pathlib import Path

import numpy as np
import pandas as pd

_RESULTS_DIR = (
    Path(__file__).resolve().parents[2]
    / "strategies" / "orb15" / "backtest" / "results"
)

# Map strategy ID → trades CSV filename
_CSV_MAP = {
    "STRATEGY_001": _RESULTS_DIR / "SPY_trades.csv",
}

TRADING_DAYS_PER_YEAR = 252


def _load(sid: str) -> pd.DataFrame | None:
    path = _CSV_MAP.get(sid)
    if path is None or not path.exists():
        return None
    df = pd.read_csv(path, parse_dates=["date"])
    return df if not df.empty else None


def _bar(value: float, max_val: float, width: int = 10) -> str:
    filled = int(round(abs(value) / max_val * width)) if max_val else 0
    filled = min(filled, width)
    char = "▓" if value >= 0 else "░"
    return char * filled + "·" * (width - filled)


def get_summary_text(sid: str) -> str:
    df = _load(sid)
    if df is None:
        return (
            f"📊 <b>{html.escape(sid)} — Backtest</b>\n\n"
            "No backtest results found.\n"
            "Run the backtest engine first."
        )

    pnl   = df["pnl_pts"]
    wins  = pnl[pnl > 0]
    losses = pnl[pnl < 0]
    n     = len(df)

    # ── Core metrics ──────────────────────────────────────────────────────────
    win_rate      = len(wins) / n * 100
    gross_profit  = wins.sum()
    gross_loss    = abs(losses.sum())
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float("inf")
    expectancy    = pnl.mean()

    daily_pnl = df.groupby("date")["pnl_pts"].sum()
    sharpe    = (
        daily_pnl.mean() / daily_pnl.std() * np.sqrt(TRADING_DAYS_PER_YEAR)
        if daily_pnl.std() > 0 else 0.0
    )

    cum_pnl  = pnl.cumsum()
    max_dd   = (cum_pnl.cummax() - cum_pnl).max()

    date_min  = df["date"].min().strftime("%Y-%m-%d")
    date_max  = df["date"].max().strftime("%Y-%m-%d")
    n_years   = max((df["date"].max() - df["date"].min()).days / 365.25, 1)
    days_traded = df["date"].nunique()

    # ── Exit breakdown ────────────────────────────────────────────────────────
    tp_n   = (df["exit_reason"] == "TP").sum()
    sl_n   = (df["exit_reason"] == "SL").sum()
    time_n = (df["exit_reason"] == "TIME").sum()

    # ── Direction breakdown ───────────────────────────────────────────────────
    long_n  = (df["direction"] == "BUY").sum()
    short_n = (df["direction"] == "SELL").sum()
    long_wr  = (df[df["direction"] == "BUY"]["pnl_pts"] > 0).mean() * 100
    short_wr = (df[df["direction"] == "SELL"]["pnl_pts"] > 0).mean() * 100

    # ── Monthly breakdown ─────────────────────────────────────────────────────
    df["month"] = df["date"].dt.to_period("M")
    monthly = df.groupby("month").agg(
        pnl=("pnl_pts", "sum"),
        trades=("pnl_pts", "count"),
        wr=("pnl_pts", lambda x: (x > 0).mean() * 100),
    )

    best_month  = monthly["pnl"].idxmax()
    worst_month = monthly["pnl"].idxmin()
    best_pnl    = monthly.loc[best_month, "pnl"]
    worst_pnl   = monthly.loc[worst_month, "pnl"]

    # ── Winning / losing months ───────────────────────────────────────────────
    pos_months = (monthly["pnl"] > 0).sum()
    neg_months = (monthly["pnl"] <= 0).sum()

    # ── Max consecutive losses ────────────────────────────────────────────────
    is_loss = (pnl <= 0).astype(int)
    max_consec = (
        is_loss * (is_loss.groupby((is_loss != is_loss.shift()).cumsum()).cumcount() + 1)
    ).max()

    # ── Mini monthly bar chart (last 12 months) ───────────────────────────────
    last12     = monthly.tail(12)
    max_abs    = last12["pnl"].abs().max()
    chart_rows = []
    for period, row in last12.iterrows():
        bar  = _bar(row["pnl"], max_abs)
        sign = "+" if row["pnl"] >= 0 else ""
        chart_rows.append(
            f"  {period}  {sign}{row['pnl']:>6.2f}  {bar}"
        )
    chart = "\n".join(chart_rows)

    # ── Assemble message ──────────────────────────────────────────────────────
    pf_str = f"{profit_factor:.2f}" if profit_factor != float("inf") else "∞"

    text = (
        f"📊 <b>STRATEGY_001 — 15-min ORB</b>  <i>(SPY)</i>\n"
        f"<code>{'─'*34}</code>\n"
        f"📅 <b>Period:</b> {date_min} → {date_max}  ({n_years:.1f} yrs)\n"
        f"🔢 <b>Trades:</b> {n}  over {days_traded} days\n"
        f"<code>{'─'*34}</code>\n"
        f"✅ <b>Win Rate:</b>      {win_rate:.1f}%\n"
        f"⚖️ <b>Profit Factor:</b> {pf_str}\n"
        f"📐 <b>Sharpe:</b>        {sharpe:.2f}\n"
        f"📉 <b>Max Drawdown:</b>  -{max_dd:.2f} pts\n"
        f"💡 <b>Expectancy:</b>    {expectancy:+.4f} pts/trade\n"
        f"🔴 <b>Max Consec L:</b>  {int(max_consec)}\n"
        f"<code>{'─'*34}</code>\n"
        f"<b>Exit breakdown</b>\n"
        f"  🎯 TP:    {tp_n} ({tp_n/n*100:.0f}%)\n"
        f"  🛑 SL:    {sl_n} ({sl_n/n*100:.0f}%)\n"
        f"  ⏱ Time:  {time_n} ({time_n/n*100:.0f}%)\n"
        f"<code>{'─'*34}</code>\n"
        f"<b>Direction</b>\n"
        f"  📈 Long:  {long_n}  WR {long_wr:.0f}%\n"
        f"  📉 Short: {short_n}  WR {short_wr:.0f}%\n"
        f"<code>{'─'*34}</code>\n"
        f"<b>Monthly P&amp;L  (last 12 months)</b>\n"
        f"<code>{chart}</code>\n"
        f"<code>{'─'*34}</code>\n"
        f"🏆 <b>Best:</b>   {best_month}  {best_pnl:+.2f} pts\n"
        f"💀 <b>Worst:</b>  {worst_month}  {worst_pnl:+.2f} pts\n"
        f"📆 <b>Months:</b> {pos_months} green / {neg_months} red\n"
    )
    return text
