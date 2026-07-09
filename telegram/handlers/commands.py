"""
handlers/commands.py — slash-command handlers (/start, /menu).
"""

import html

from telegram import Update
from telegram.ext import ContextTypes

from keyboards.menus import main_menu
from services.scheduler import status_footer


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    name   = html.escape(update.effective_user.first_name or "Trader")
    footer = status_footer(context.bot_data)
    await update.message.reply_text(
        f"Welcome, <b>{name}</b> 👋\n\n"
        "I manage your <b>Personal Trading Bot</b> strategies.\n\n"
        "Main menu — choose an option:" + footer,
        parse_mode="HTML",
        reply_markup=main_menu(),
    )


async def cmd_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    footer = status_footer(context.bot_data)
    await update.message.reply_text(
        "Main menu — choose an option:" + footer,
        parse_mode="HTML",
        reply_markup=main_menu(),
    )
