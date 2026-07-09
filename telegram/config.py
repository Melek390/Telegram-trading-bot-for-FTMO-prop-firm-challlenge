"""
config.py — strategy definitions and environment config.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env")

TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHAT_ID   = int(os.environ["TELEGRAM_CHAT_ID"])
POLYGON_API_KEY    = os.environ["POLYGON_API_KEY"]

# ── Strategy registry ─────────────────────────────────────────────────────────
# schedulable : bot can auto-refresh this strategy on a timer
# signal      : strategy produces a buy/sell signal to display
# tradeable   : strategy can send live orders (disabled until live execution phase)

STRATEGIES = {
    "STRATEGY_001": {
        "name":        "15-min ORB",
        "description": "Opening Range Breakout — first 15-min candle H/L break + volume filter",
        "asset":       "SPY / QQQ / NQ",
        "timeframe":   "15 min",
        "schedulable": True,
        "signal":      True,
        "tradeable":   False,
    },
    "STRATEGY_002": {
        "name":        "VWAP Deviation",
        "description": "Fade ±2σ VWAP extremes back to mean. Sharpe ~2.1 in backtest.",
        "asset":       "SPY / QQQ",
        "timeframe":   "1–5 min",
        "schedulable": True,
        "signal":      True,
        "tradeable":   False,
    },
    "STRATEGY_003": {
        "name":        "Intraday Momentum",
        "description": "First 30-min return predicts last 30-min return on SPY. 19.6% CAGR, Sharpe 1.33.",
        "asset":       "SPY / QQQ / ETFs",
        "timeframe":   "30 min",
        "schedulable": True,
        "signal":      True,
        "tradeable":   False,
    },
    "STRATEGY_004": {
        "name":        "Order Flow Imbalance",
        "description": "OFI from Polygon NBBO + trade tape. Sustained bid pressure = buy signal.",
        "asset":       "SPY / Liquid US Equities",
        "timeframe":   "Tick → 1 min",
        "schedulable": False,
        "signal":      True,
        "tradeable":   False,
    },
}
