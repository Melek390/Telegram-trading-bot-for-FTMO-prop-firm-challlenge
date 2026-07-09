"""
bot.py — entry point. Run as: python telegram/bot.py
"""

import sys
import logging
from pathlib import Path

# Prepend this directory so local subpackages take priority
sys.path.insert(0, str(Path(__file__).parent))

from telegram.ext import ApplicationBuilder, CommandHandler, CallbackQueryHandler

from config import TELEGRAM_BOT_TOKEN
from handlers.commands import cmd_start, cmd_menu
from handlers.callbacks import handle_callback

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


def main() -> None:
    import asyncio
    asyncio.set_event_loop(asyncio.new_event_loop())

    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("menu",  cmd_menu))
    app.add_handler(CallbackQueryHandler(handle_callback))

    logger.info("Bot started — polling...")
    app.run_polling()


if __name__ == "__main__":
    main()
