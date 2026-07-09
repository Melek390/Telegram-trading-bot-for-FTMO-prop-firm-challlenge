# Systematic Trading System

A production-grade algorithmic trading stack: three **independently validated** strategies plus a
fully automated live-execution bot that trades a broker account through the **cTrader Open API**,
controlled and monitored from **Telegram**.

It is purpose-built for **prop-firm evaluations (FTMO-style challenges)** — where the goal is to hit a
profit target while respecting a strict **maximum daily loss** and **overall drawdown** limit. Every
design choice serves that constraint: uncorrelated strategies to keep drawdown contained, a
volatility-scaled risk model, hard trading on/off gating, and honest expectancy so the account can pass
the challenge and then run a funded swing portfolio.

The emphasis of this project is not "a strategy that looks good on a chart" — it is **honest
validation**. Every edge here survived walk-forward testing, realistic transaction costs, and
look-ahead/fill-rate audits. One strategy was *rejected by my own re-backtest* and rebuilt from
scratch (see [Validation Methodology](#validation-methodology)); that story is the point.

---

## The three strategies

| # | Strategy | Style | Assets | Timeframe | Validated result |
|---|----------|-------|--------|-----------|------------------|
| 1 | **VWAP Pullback** | Intraday trend-continuation | US500, US100 (index CFDs) | 1-min, flat by EOD | PF **1.46 / 1.69** after costs, cross-validated |
| 2 | **IBS Mean-Reversion** | Daily swing | US500, US100, Gold, EURUSD | Daily, ~3-day holds | PF **1.64 – 2.02**, WR 66–72%, 21-yr backtest |
| 3 | **Donchian Momentum** | Breakout trend-following | BTCUSD (also ETH) | 1-hour, multi-day | PF **1.9 / 2.2**, **0 of 10 years negative**, long *and* short |

They are deliberately **uncorrelated** — mean-reversion vs. momentum, intraday vs. swing, indices vs.
crypto — so their equity curves smooth each other and keep portfolio drawdown inside a prop firm's
daily-loss and max-drawdown limits (the single hardest part of passing an **FTMO** challenge).

### 1. VWAP Pullback (`strategies/vwap_dev/`)
Anchors VWAP at the session open, waits for a confirmed trend (45 consecutive 1-min closes on one
side of VWAP), then enters on a pullback via a **resting limit order at VWAP**, with a volatility-scaled
stop (0.75σ) and target (1.0σ). Flat before the close. Intraday-only, no overnight risk.

### 2. IBS Mean-Reversion (`strategies/ibs_meanrev/`)
Internal Bar Strength = `(Close − Low) / (High − Low)`. Buys weakness (`IBS < 0.2`) but only in
uptrends (`Close > SMA200`), exits into strength (`IBS > 0.8`). Long-only, daily. Robust across 21
years and four asset classes.

### 3. Donchian Momentum (`strategies/crypto_momentum/`)
Classic breakout: enters on a 168-bar (1-week) channel break, trails an ATR chandelier stop
(2×ATR, ratchet-only), exits on the opposite 48-bar channel. Trades **both directions** — profitable
long and short, so it is not simply long crypto beta.

---

## Validation Methodology

The differentiator of this repo is the *discipline*, not the indicators.

- **Realistic transaction costs.** Every backtest charges spread + slippage (e.g. crypto validated at
  25 bps round-turn, robust to ~40 bps). Edges that only survive at zero cost are discarded.
- **Walk-forward / out-of-sample only.** Results are reported on data the rules were *not* tuned on.
  The Donchian edge shows **0 of 10 out-of-sample years negative** on both BTC and ETH.
- **Fill-rate & look-ahead audit — a rejected strategy.** The VWAP strategy's first version showed a
  seductive PF of **2.66**. Auditing the fills revealed it was **booking entries at prices the market
  never traded that bar** (phantom limit fills) plus look-ahead and zero costs. An honest re-backtest
  collapsed it to **PF 0.82 — no edge.** Rather than ship it, I rebuilt the execution model around
  *resting* limit orders and honest fills, producing the validated v2 above. The attribution scripts
  are included: [`run_realistic.py`](strategies/vwap_dev/backtest/run_realistic.py) and
  [`run_variants.py`](strategies/vwap_dev/backtest/run_variants.py).

> Reference: this fill-rate optimism is exactly the failure mode documented in Moallemi & Yuan (2017)
> on limit-order backtest bias — the single most common way a "profitable" backtest becomes a live loser.

---

## Live execution (`live/`)

A single always-on process runs all three strategies against a live cTrader account:

- **`ctrader_client.py`** — async connector over the cTrader Open API (Twisted + Protobuf): market &
  limit orders, order amend/cancel, absolute SL/TP amendment on open positions (for the ATR trailing
  stop), symbol/spec resolution, and **position reconciliation on restart** so a crash never loses
  track of open trades or trailing stops.
- **`live_trader.py`** — the strategy engine: schedules each strategy on its own clock (indices during
  RTH, crypto 24/7), sizes positions per rules, places and manages orders, and exposes a **Telegram
  control panel** (start/stop trading, positions, P&L, per-strategy journal). Trading defaults to
  **OFF** — a deliberate safety gate.
- **`journal.py`** — per-strategy trade journal and performance stats surfaced in Telegram.
- **`close_open.py`** — one-shot risk tool to flatten everything.

Credentials are loaded from a local `.env` (see [`.env.example`](.env.example)) and are **never**
committed.

---

## Repository structure

```
.
├── README.md
├── requirements.txt
├── .env.example              # template — real .env is git-ignored
├── strategies/
│   ├── common/               # shared backtest reporting
│   ├── vwap_dev/backtest/     # VWAP Pullback + honest-validation scripts
│   ├── ibs_meanrev/backtest/  # IBS Mean-Reversion
│   └── crypto_momentum/backtest/  # Donchian Momentum (+ multi-timeframe study)
└── live/                     # cTrader Open API bot + Telegram control
    ├── ctrader_client.py
    ├── live_trader.py
    ├── journal.py
    └── close_open.py
```

Market data (parquet) and the deep-RL research project are intentionally excluded from this portfolio
repo — see the run instructions for fetching data.

---

## Running it

```bash
pip install -r requirements.txt

# Backtests (IBS fetches its own free daily data from Yahoo):
python -m strategies.ibs_meanrev.backtest.fetch_data
python -m strategies.ibs_meanrev.backtest.run_backtest US500 US100 XAUUSD

# Crypto momentum (fetches free Binance klines):
python -m strategies.crypto_momentum.backtest.run_intraday

# Live bot (requires a configured .env):
cp .env.example .env      # then fill in your credentials
python live/live_trader.py
```

*The VWAP backtest expects 1-minute index data, which is not redistributed here.*

---

## Tech stack

**Python** · pandas / NumPy · cTrader Open API (Twisted + Protobuf) · Telegram Bot API ·
Binance & Yahoo data · parquet/pyarrow.

---

## Disclaimer

This is a personal research and engineering project shared for portfolio purposes, built to trade
prop-firm (FTMO) evaluation and funded accounts. Nothing here is financial advice. Trading leveraged
instruments carries substantial risk of loss. Past backtested or live performance does not guarantee
future results, and prop-firm challenges have strict rules that no strategy can be guaranteed to pass.
