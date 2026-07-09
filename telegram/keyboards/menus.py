"""
keyboards/menus.py — all InlineKeyboardMarkup builders.
"""

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from config import STRATEGIES
from services.scheduler import is_running


# ── Main menu ──────────────────────────────────────────────────────────────────

def main_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("⚙️ Set Strategy",  callback_data="menu_set_strategy"),
            InlineKeyboardButton("💼 Portfolio",     callback_data="menu_portfolio"),
            InlineKeyboardButton("🗄️ Database",      callback_data="menu_db_status"),
        ],
        [
            InlineKeyboardButton("📋 Reports",       callback_data="reports_menu"),
            InlineKeyboardButton("📊 Backtesting",   callback_data="menu_backtesting"),
            InlineKeyboardButton("❓ Help",           callback_data="menu_help"),
        ],
    ])


# ── Strategy selection ─────────────────────────────────────────────────────────

def strategy_selection() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(
            f"{sid} — {info['name']}",
            callback_data=f"strategy_{sid}"
        )]
        for sid, info in STRATEGIES.items()
    ]
    rows.append([InlineKeyboardButton("« Back", callback_data="back_main")])
    return InlineKeyboardMarkup(rows)


# ── Strategy action ────────────────────────────────────────────────────────────

def strategy_action(strategy_id: str, bot_data: dict | None = None) -> InlineKeyboardMarkup:
    info = STRATEGIES[strategy_id]
    rows = []

    if info.get("signal"):
        rows.append([InlineKeyboardButton("📊  Get Signal", callback_data=f"signal_{strategy_id}")])

    if info.get("tradeable"):
        rows.append([InlineKeyboardButton("▶️  Execute Trade", callback_data=f"trade_{strategy_id}")])

    if info.get("schedulable"):
        running = is_running(bot_data or {}, strategy_id)
        label   = "🔴  Stop Auto-Refresh" if running else "⏱  Start Auto-Refresh"
        rows.append([InlineKeyboardButton(label, callback_data=f"sched_toggle_{strategy_id}")])

    rows.append([InlineKeyboardButton("ℹ️  Info", callback_data=f"info_{strategy_id}")])
    rows.append([InlineKeyboardButton("« Back", callback_data="menu_set_strategy")])
    return InlineKeyboardMarkup(rows)


# ── Backtest strategy selection ────────────────────────────────────────────────

def backtest_selection() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(
            f"{sid} — {info['name']}",
            callback_data=f"backtest_{sid}"
        )]
        for sid, info in STRATEGIES.items()
    ]
    rows.append([InlineKeyboardButton("« Back", callback_data="back_main")])
    return InlineKeyboardMarkup(rows)


# ── Generic back-to-main ───────────────────────────────────────────────────────

def back_only() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("« Back", callback_data="back_main")]
    ])
