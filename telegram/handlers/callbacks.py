"""
handlers/callbacks.py — inline button callback dispatcher.
"""

import html

from telegram import Update, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.ext import ContextTypes

from keyboards.menus import main_menu, strategy_selection, strategy_action, back_only, backtest_selection
from services.backtest_summary import get_summary_text
from services.scheduler import status_footer, is_running
from config import STRATEGIES


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    data = query.data

    # ── Back to main ──────────────────────────────────────────────────────────
    if data == "back_main":
        footer = status_footer(context.bot_data)
        await query.edit_message_text(
            "Main menu — choose an option:" + footer,
            parse_mode="HTML",
            reply_markup=main_menu(),
        )

    # ── Set Strategy ──────────────────────────────────────────────────────────
    elif data == "menu_set_strategy":
        await query.edit_message_text(
            "Select a strategy to configure:",
            reply_markup=strategy_selection(),
        )

    # ── Strategy drill-down ───────────────────────────────────────────────────
    elif data.startswith("strategy_"):
        sid = data.removeprefix("strategy_")
        if sid not in STRATEGIES:
            await query.edit_message_text("Unknown strategy.", reply_markup=back_only())
            return
        info = STRATEGIES[sid]
        running = is_running(context.bot_data, sid)
        status  = "🟢 Auto-refresh ON" if running else "🔴 Auto-refresh OFF"
        text = (
            f"<b>{html.escape(sid)} — {html.escape(info['name'])}</b>\n\n"
            f"📌 Asset: {html.escape(info['asset'])}\n"
            f"⏱ Timeframe: {html.escape(info['timeframe'])}\n"
            f"📝 {html.escape(info['description'])}\n\n"
            f"{status}"
        )
        await query.edit_message_text(
            text,
            parse_mode="HTML",
            reply_markup=strategy_action(sid, context.bot_data),
        )

    # ── Strategy info ─────────────────────────────────────────────────────────
    elif data.startswith("info_"):
        sid = data.removeprefix("info_")
        if sid not in STRATEGIES:
            return
        info = STRATEGIES[sid]
        await query.edit_message_text(
            f"<b>{html.escape(sid)} — {html.escape(info['name'])}</b>\n\n"
            f"{html.escape(info['description'])}\n\n"
            f"Asset: {html.escape(info['asset'])}\n"
            f"Timeframe: {html.escape(info['timeframe'])}",
            parse_mode="HTML",
            reply_markup=strategy_action(sid, context.bot_data),
        )

    # ── Get Signal ────────────────────────────────────────────────────────────
    elif data.startswith("signal_"):
        sid = data.removeprefix("signal_")
        await query.answer()

        if sid == "STRATEGY_001":
            import sys, os
            sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "strategies"))
            from orb15.signal import get_all_signals
            signals = get_all_signals()
            lines = []
            for s in signals:
                arrow      = {"BUY": "🟢 BUY", "SELL": "🔴 SELL", "FLAT": "⚪ FLAT"}[s["direction"]]
                entry      = s.get("entry_price")
                orb_h      = s.get("orb_high")
                orb_l      = s.get("orb_low")
                orb_mid    = s.get("orb_mid")
                sl         = s.get("stop_loss")
                tp         = s.get("take_profit")
                rr         = s.get("rr_ratio")

                entry_str  = f"  @<b>{entry}</b>" if entry else ""
                orb_str    = f"\n  📐 ORB: {orb_l} – {orb_h}  |  Mid: {orb_mid}" if orb_h else ""
                sl_str     = f"\n  🛑 SL: <b>{sl}</b>" if sl else ""
                tp_str     = f"  |  🎯 TP: <b>{tp}</b>" if tp else ""
                rr_str     = f"  |  R:R <b>{rr}:1</b>" if rr else ""

                lines.append(
                    f"<b>{html.escape(s['ticker'])}</b> {arrow}{entry_str}"
                    f"{orb_str}"
                    f"{sl_str}{tp_str}{rr_str}"
                    f"\n  <i>{html.escape(s['reason'])}</i>"
                )
            text = "📊 <b>15-min ORB Signals</b>\n\n" + "\n\n".join(lines)
        else:
            text = (
                f"⚙️ Signal engine for <b>{html.escape(sid)}</b> not yet connected.\n"
                "Come back once the strategy module is built."
            )

        await query.edit_message_text(text, parse_mode="HTML", reply_markup=back_only())

    # ── Scheduler toggle ──────────────────────────────────────────────────────
    elif data.startswith("sched_toggle_"):
        sid = data.removeprefix("sched_toggle_")
        await query.edit_message_text(
            f"⚙️ Scheduler for <b>{html.escape(sid)}</b> not yet wired.\n"
            "Will be connected in the scheduler module.",
            parse_mode="HTML",
            reply_markup=back_only(),
        )

    # ── Portfolio ─────────────────────────────────────────────────────────────
    elif data == "menu_portfolio":
        await query.edit_message_text(
            "💼 <b>Portfolio</b>\n\nPortfolio module coming soon.",
            parse_mode="HTML",
            reply_markup=back_only(),
        )

    # ── Database status ───────────────────────────────────────────────────────
    elif data == "menu_db_status":
        await query.edit_message_text(
            "🗄️ <b>Database</b>\n\nDatabase module coming soon.",
            parse_mode="HTML",
            reply_markup=back_only(),
        )

    # ── Reports ───────────────────────────────────────────────────────────────
    elif data == "reports_menu":
        await query.edit_message_text(
            "📋 <b>Reports</b>\n\nReports module coming soon.",
            parse_mode="HTML",
            reply_markup=back_only(),
        )

    # ── Help ──────────────────────────────────────────────────────────────────
    elif data == "menu_help":
        await query.edit_message_text(
            "❓ <b>Help</b>\n\n"
            "/start or /menu — open main dashboard\n\n"
            "<b>Set Strategy</b> — configure and monitor each strategy\n"
            "<b>Portfolio</b> — live positions and P&amp;L\n"
            "<b>Database</b> — data pipeline status\n"
            "<b>Reports</b> — performance reports\n"
            "<b>Calendar</b> — earnings calendar\n"
            "<b>Follow List</b> — watchlist management",
            parse_mode="HTML",
            reply_markup=back_only(),
        )

    # ── Backtesting — strategy picker ─────────────────────────────────────────
    elif data == "menu_backtesting":
        await query.edit_message_text(
            "📊 <b>Backtesting</b>\n\nSelect a strategy to view results:",
            parse_mode="HTML",
            reply_markup=backtest_selection(),
        )

    # ── Backtesting — summary for one strategy ────────────────────────────────
    elif data.startswith("backtest_"):
        sid = data.removeprefix("backtest_")
        text = get_summary_text(sid)
        await query.edit_message_text(
            text,
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("« Back", callback_data="menu_backtesting")]
            ]),
        )
