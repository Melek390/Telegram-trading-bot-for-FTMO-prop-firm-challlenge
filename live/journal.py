"""
live/journal.py — per-strategy trade journal + FTMO challenge tracker.

Every closed position is appended to journal.jsonl. Each strategy is then
evaluated as if it were running its OWN $10k FTMO 2-Step Challenge (Phase 1),
so we can see which strategy would pass and which would bust.

FTMO $10k Phase 1 rules:
  profit target  +10% = +$1,000   (balance reaches $11,000)
  max daily loss   5% = -$500      (equity, resets midnight CE(S)T)
  max overall loss 10% = -$1,000   (equity floor $9,000)
  min trading days 4

Note: we track REALIZED (closed) P&L per strategy. FTMO's live equity rule also
counts floating P/L — our strategies use stops, so closed P&L is a close proxy.
"""

import json
from pathlib import Path
from datetime import datetime
from collections import defaultdict
from zoneinfo import ZoneInfo

CET = ZoneInfo("Europe/Prague")     # FTMO daily reset is midnight CE(S)T
JOURNAL = Path(__file__).resolve().parents[1] / "journal.jsonl"

INITIAL        = 10_000.0
PROFIT_TARGET  = 1_000.0
MAX_DAILY_LOSS = 500.0
MAX_TOTAL_LOSS = 1_000.0
MIN_DAYS       = 4

STRATS = {"VWAP": "VWAP Pullback v2 (US100 + US500)", "IBS": "IBS Mean Reversion (US500)",
          "DONCH": "Donchian Momentum (BTCUSD)"}


def record_trade(strategy, instrument, side, entry_time, exit_time, volume, pnl):
    """Append a closed trade to the journal."""
    rec = {
        "ts":         datetime.utcnow().isoformat(),
        "strategy":   strategy,
        "instrument": instrument,
        "side":       side,
        "entry_time": entry_time.isoformat() if hasattr(entry_time, "isoformat") else str(entry_time),
        "exit_time":  exit_time.isoformat() if hasattr(exit_time, "isoformat") else str(exit_time),
        "volume":     volume,
        "pnl":        round(float(pnl), 2),
    }
    with JOURNAL.open("a") as f:
        f.write(json.dumps(rec) + "\n")
    return rec


def _load():
    if not JOURNAL.exists():
        return []
    out = []
    for line in JOURNAL.read_text().splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except Exception:
                pass
    return out


def _cet_day(iso_ts):
    try:
        return datetime.fromisoformat(iso_ts).astimezone(CET).date()
    except Exception:
        return datetime.utcnow().astimezone(CET).date()


def challenge_state(strategy):
    """Compute the simulated FTMO Phase-1 state for one strategy."""
    trades = [t for t in _load() if t.get("strategy") == strategy]
    n = len(trades)
    balance = INITIAL + sum(t["pnl"] for t in trades)

    # per-CET-day realized P&L → worst day (daily-loss rule)
    by_day = defaultdict(float)
    for t in trades:
        by_day[_cet_day(t["ts"])] += t["pnl"]
    worst_day = min(by_day.values()) if by_day else 0.0
    days_traded = len(by_day)

    # equity curve (chronological) → peak + lowest equity (max-loss rule)
    eq = INITIAL
    peak = INITIAL
    low_eq = INITIAL
    for t in sorted(trades, key=lambda x: x["ts"]):
        eq += t["pnl"]
        peak = max(peak, eq)
        low_eq = min(low_eq, eq)

    daily_breach = worst_day <= -MAX_DAILY_LOSS
    total_breach = low_eq <= INITIAL - MAX_TOTAL_LOSS
    target_hit   = balance >= INITIAL + PROFIT_TARGET

    if daily_breach:
        status = "FAILED — daily loss limit hit"
    elif total_breach:
        status = "FAILED — max loss limit hit"
    elif target_hit and days_traded >= MIN_DAYS:
        status = "PASSED Phase 1"
    elif target_hit:
        status = f"Target hit — need {MIN_DAYS - days_traded} more trading day(s)"
    else:
        status = "In Progress"

    return {
        "strategy": strategy, "name": STRATS.get(strategy, strategy),
        "status": status, "trades": n, "balance": balance,
        "pnl": balance - INITIAL, "pnl_pct": (balance - INITIAL) / INITIAL * 100,
        "target_pct": min(100, max(0, (balance - INITIAL) / PROFIT_TARGET * 100)),
        "worst_day": worst_day, "drawdown": low_eq - peak,
        "low_equity": low_eq, "days_traded": days_traded,
        "wins": sum(1 for t in trades if t["pnl"] > 0),
    }


def _bar(pct, width=10):
    """Segmented progress bar: filled blocks proportional to pct (0-100)."""
    pct = max(0.0, min(100.0, pct))
    filled = int(round(pct / 100.0 * width))
    return "█" * filled + "░" * (width - filled)


def _fmt_strat(s):
    wr = (s["wins"] / s["trades"] * 100) if s["trades"] else 0
    losses = s["trades"] - s["wins"]
    # progress toward target (good = fills up); risk used (bad = fills up)
    daily_used = min(100.0, max(0.0, -s["worst_day"]) / MAX_DAILY_LOSS * 100)
    loss_used  = min(100.0, max(0.0, INITIAL - s["low_equity"]) / MAX_TOTAL_LOSS * 100)
    below = min(0.0, s["low_equity"] - INITIAL)
    return (
        f"{s['name']}\n"
        f"Status   {s['status']}\n"
        f"Balance  ${s['balance']:,.2f}  ({s['pnl']:+,.2f} / {s['pnl_pct']:+.2f}%)\n"
        f"\n"
        f"{'Target +10%':<12} {_bar(s['target_pct'])} {s['target_pct']:3.0f}%   {s['pnl']:+,.0f} / +1000\n"
        f"{'Daily  -5%':<12} {_bar(daily_used)} {daily_used:3.0f}%   {s['worst_day']:+,.0f} / -500\n"
        f"{'Max DD -10%':<12} {_bar(loss_used)} {loss_used:3.0f}%   {below:+,.0f} / -1000\n"
        f"\n"
        f"Trades {s['trades']}  ({s['wins']}W {losses}L, {wr:.0f}% WR)   Days {s['days_traded']}/4"
    )


def summary_text():
    """Journal menu display — both strategies' FTMO challenge state. No emojis."""
    blocks = [ _fmt_strat(challenge_state(k)) for k in STRATS ]
    body = "\n\n".join(blocks) if blocks else "No trades journaled yet."
    return "FTMO Challenge Journal  (simulated $10k per strategy)\n\n" + body


def summary_html():
    """summary_text wrapped in <pre> so the bars/columns align (Telegram HTML mode)."""
    import html
    return "<pre>" + html.escape(summary_text(), quote=False) + "</pre>"
