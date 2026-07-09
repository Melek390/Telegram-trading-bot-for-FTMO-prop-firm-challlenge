"""
live/live_trader.py — live execution of the two winning strategies on cTrader.

  VWAP Pullback  → US100.cash  (intraday trend; SL/TP managed by cTrader)
  IBS Mean Rev   → US500.cash  (daily swing, long-only; exit on IBS>0.8)

Runs a 60-second loop on the Twisted reactor (alongside the cTrader connection).
Sends a clean Telegram message ONLY when a trade EXITS (no emojis). No heartbeat.

    python ~/trading/live/live_trader.py
"""

import os
import json
import logging
from pathlib import Path
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests
from dotenv import load_dotenv
from twisted.internet import reactor, task
from twisted.internet.defer import inlineCallbacks
from twisted.internet.threads import deferToThread

import journal
from ctrader_client import CTraderClient

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
ET = ZoneInfo("America/New_York")
logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("live")

TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TG_CHAT  = os.environ.get("TELEGRAM_CHAT_ID", "")

# ── instruments ───────────────────────────────────────────────────────────────
SYM_US100 = "US100.cash"
SYM_US500 = "US500.cash"
V2_SYMS   = [SYM_US100, SYM_US500]   # VWAP v2 trades BOTH indices
SYM_IBS   = SYM_US500                # IBS stays on the S&P
# positions are identified by LABEL now (US500 can hold IBS *and* VWAP);
# STRAT_BY_SYM kept only as a fallback for unlabeled positions.
SYM_DONCH = "BTCUSD"                 # Donchian momentum → BTC (24/7)
LABEL_NAMES  = {"VWAP": "VWAP Pullback", "IBS": "IBS Mean Reversion", "DONCH": "Donchian BTC"}
STRAT_BY_SYM = {SYM_US100: ("VWAP", "VWAP Pullback"), SYM_US500: ("IBS", "IBS Mean Reversion"),
                SYM_DONCH: ("DONCH", "Donchian BTC")}

# ── VWAP v2 params (honest limit-execution backtest, validated 2026-07-03) ────
# Resting LIMIT at VWAP−0.1σ (deeper pullback, real fills only), SL 0.75σ beyond
# VWAP, TP 1.0σ. 8yr after costs: US100 PF 1.46 / US500 PF 1.69 (cross-validated).
N_TREND = 45
OFF_SIG, SL_SIG, TP_SIG = 0.10, 0.75, 1.0
MIN_SL = {SYM_US100: 10.0, SYM_US500: 3.0}   # skip when σ so small the stop ≈ spread
V_ENTRY_START, V_ENTRY_END, V_TIME_STOP = dtime(10, 15), dtime(15, 0), dtime(15, 45)

# ── IBS params ───────────────────────────────────────────────────────────────
IBS_ENTRY, IBS_EXIT, IBS_SMA = 0.20, 0.80, 200
IBS_EVAL = dtime(15, 55)    # evaluate near the cash close

# ── Donchian momentum params (BTC, 1h — validated 2026-07-09) ────────────────
# Buy N_ENTRY-bar high / sell N_ENTRY-bar low; ATR chandelier trail; exit on the
# opposite N_EXIT-bar channel. 1h 168/48 @25bps: 0/10 neg years, long+short both work.
DONCH_N_ENTRY, DONCH_N_EXIT = 168, 48
DONCH_ATR_LEN, DONCH_ATR_MULT = 14, 2.0
DONCH_VOL = 10              # fixed 0.1 BTC (BTCUSD lotSize=100 → vol 100 = 1 BTC)

# ── Position sizing (DOUBLED 2026-07-04 per user — faster challenge pace) ─────
# cTrader volume is in 1/100 lot units; lotSize/10000 = $ per point per volume unit
# (verified live: lotSize=100 -> 1.0 lot = $1/pt, so $0.01/pt per volume unit).
ACCOUNT_USD     = 10000.0    # $10k challenge base
VWAP_RISK_PCT   = 0.01       # VWAP: risk 1% ($100) per trade, sized off the 0.65σ stop
VWAP_VOL_CAP    = 1000       # safety cap (10 lots)
IBS_LOTS        = 2.0        # IBS: fixed 2 lots (no stop)


STATE_FILE = Path(__file__).resolve().parents[1] / "trading_state.json"
API = f"https://api.telegram.org/bot{TG_TOKEN}"


def tg(text: str):
    if not (TG_TOKEN and TG_CHAT):
        log.info("[telegram off] %s", text); return
    try:
        requests.post(f"{API}/sendMessage", data={"chat_id": TG_CHAT, "text": text}, timeout=10)
    except Exception as e:
        log.error("telegram send failed: %s", e)


def _home_kb(trading):
    return {"inline_keyboard": [
        [{"text": "Stop Trading" if trading else "Start Trading", "callback_data": "toggle"}],
        [{"text": "Journal", "callback_data": "journal"}],
    ]}

def _back_kb():
    return {"inline_keyboard": [[{"text": "Back", "callback_data": "home"}]]}

def _home_text(trading):
    return ("Personal Trading Bot\n\n"
            f"Trading: {'ON' if trading else 'OFF'}\n"
            "Strategies:\n"
            "  VWAP Pullback v2 (US100 + US500, limit@VWAP)\n"
            "  IBS Mean Reversion (US500)\n"
            "  Donchian Momentum (BTCUSD, 1h)")


class LiveTrader:
    def __init__(self):
        self.c = CTraderClient(on_ready=self.on_ready, on_exit=self.on_exit, on_entry=self.on_entry)
        self.vols = {}; self.digits = {}; self.minvol = {}; self.lotsize = {}
        self.pending = {}                # symbol -> {"id": orderId|None, "side": "BUY"/"SELL"}
        self.vwap_done = {}              # symbol -> date of today's fill (one trade/day/symbol)
        self.ibs_eval_date = None
        self.donch_stop = None           # Donchian chandelier trailing-stop price (in memory)
        self.busy = False
        self.entry_time = {}             # positionId -> entry datetime (for journaling)
        self.trading = self._load_flag()
        self.tg_offset = 0
        self.tg_busy = False

    def _load_flag(self):
        try:
            return bool(json.loads(STATE_FILE.read_text()).get("trading", False))
        except Exception:
            return False

    def _save_flag(self):
        STATE_FILE.write_text(json.dumps({"trading": self.trading}))

    def start(self):
        self.c.start()

    @inlineCallbacks
    def on_ready(self, _):
        for sym in V2_SYMS + [SYM_DONCH]:
            s = yield self.c.get_symbol_full(sym)
            self.minvol[sym]  = s.minVolume
            self.lotsize[sym] = s.lotSize
            self.digits[sym]  = s.digits
            log.info("%s minVolume=%s lotSize=%s digits=%s", sym, s.minVolume, s.lotSize, s.digits)
        self.vols[SYM_IBS] = max(self.minvol[SYM_IBS], int(round(IBS_LOTS * self.lotsize[SYM_IBS])))
        log.info("IBS fixed size: vol=%s (%.2f lot)", self.vols[SYM_IBS], IBS_LOTS)
        # cancel VWAP limit orders left resting by a previous run (clean slate;
        # the engine re-places within a minute if conditions still hold)
        for oid, lbl, sym in self.c.startup_orders:
            if (lbl or "").upper() == "VWAP":
                log.info("cancelling stale VWAP pending order %s (%s)", oid, sym)
                self.c.cancel_order(oid)
        tg(f"Bot online. Trading is {'ON' if self.trading else 'OFF'}. Send /start for the menu.")
        task.LoopingCall(self.tick).start(60, now=True)
        task.LoopingCall(self.tg_poll).start(3, now=False)   # menu polling

    def vwap_volume(self, sym, sl_points):
        """VWAP size: risk VWAP_RISK_PCT of the account off the stop distance.
        $/pt per volume unit = lotSize/10000. Clamped to [minVolume, VWAP_VOL_CAP]."""
        usd_per_pt = self.lotsize[sym] / 10000.0
        risk = ACCOUNT_USD * VWAP_RISK_PCT
        vol = int(round(risk / (sl_points * usd_per_pt))) if sl_points > 0 else self.minvol[sym]
        return max(self.minvol[sym], min(vol, VWAP_VOL_CAP))

    def position_for(self, symbol, label):
        """Find an open position by SYMBOL + LABEL (US500 can hold IBS and VWAP)."""
        for pid, info in list(self.c.positions.items()):
            if (info.get("symbol", "").upper() == symbol.upper()
                    and (info.get("label") or "").upper() == label.upper()):
                return pid, info
        return None, None

    def _cancel_pending(self, sym, why=""):
        p = self.pending.pop(sym, None)
        if p and p.get("id"):
            log.info("VWAP v2 %s: cancelling pending order %s (%s)", sym, p["id"], why)
            self.c.cancel_order(p["id"])

    # ── Telegram home menu (Start Trading / Journal) ─────────────────────────
    def tg_poll(self):
        if self.tg_busy or not TG_TOKEN:
            return
        self.tg_busy = True
        d = deferToThread(self._get_updates)
        d.addCallback(self._handle_updates)
        d.addErrback(lambda f: log.error("tg poll: %s", f))
        d.addBoth(lambda _: setattr(self, "tg_busy", False))

    def _get_updates(self):
        r = requests.get(f"{API}/getUpdates",
                         params={"offset": self.tg_offset, "timeout": 2}, timeout=8)
        return r.json()

    def _handle_updates(self, data):
        for upd in data.get("result", []):
            self.tg_offset = upd["update_id"] + 1
            if "message" in upd:
                self._post("sendMessage", {"chat_id": upd["message"]["chat"]["id"],
                                           "text": _home_text(self.trading),
                                           "reply_markup": _home_kb(self.trading)})
            elif "callback_query" in upd:
                cq = upd["callback_query"]
                self._post("answerCallbackQuery", {"callback_query_id": cq["id"]})
                chat = cq["message"]["chat"]["id"]; mid = cq["message"]["message_id"]
                cmd = cq.get("data")
                if cmd == "toggle":
                    self.trading = not self.trading; self._save_flag()
                    log.info("trading toggled %s", "ON" if self.trading else "OFF")
                    self._edit(chat, mid, _home_text(self.trading), _home_kb(self.trading))
                elif cmd == "journal":
                    self._edit(chat, mid, journal.summary_html(), _back_kb(), parse_mode="HTML")
                elif cmd == "home":
                    self._edit(chat, mid, _home_text(self.trading), _home_kb(self.trading))

    def _post(self, method, payload):
        try:
            requests.post(f"{API}/{method}", json=payload, timeout=8)
        except Exception as e:
            log.error("tg %s failed: %s", method, e)

    def _edit(self, chat, mid, text, kb, parse_mode=None):
        payload = {"chat_id": chat, "message_id": mid, "text": text, "reply_markup": kb}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        self._post("editMessageText", payload)

    # ── main loop ────────────────────────────────────────────────────────────
    @inlineCallbacks
    def tick(self):
        if self.busy:
            return
        self.busy = True
        try:
            now = datetime.now(ET)
            yield self.check_donchian(now)          # BTC = 24/7 (runs weekends too)
            if now.weekday() < 5:
                for sym in V2_SYMS:
                    yield self.check_vwap(now, sym)
                yield self.check_ibs(now)
        except Exception as e:
            log.error("tick error: %s", e)
        finally:
            self.busy = False

    # ── VWAP Pullback v2 — resting LIMIT at VWAP−0.1σ (US100 + US500) ─────────
    @inlineCallbacks
    def check_vwap(self, now, sym):
        t = now.time()
        pid, _ = self.position_for(sym, "VWAP")

        # force-close at time stop (SL/TP are broker-managed otherwise)
        if pid and t >= V_TIME_STOP:
            log.info("VWAP time-stop → closing %s", sym)
            self.c.close_position(pid, self.c.positions[pid]["volume"])
            return
        if pid:
            return
        if not (V_ENTRY_START <= t <= V_ENTRY_END):
            self._cancel_pending(sym, "outside entry window")
            return
        if self.vwap_done.get(sym) == now.date():
            self._cancel_pending(sym, "already traded today")
            return
        if not self.trading:
            self._cancel_pending(sym, "trading off")
            return

        bars = yield self.c.get_trendbars(sym, "M1", 600)
        if bars.empty:
            return
        # anchor VWAP at the 9:30 ET cash open (match backtest = RTH session)
        day = bars[[(d.date() == now.date() and d.time() >= dtime(9, 30)) for d in bars.index]]
        if len(day) < N_TREND + 1:
            return
        tp = (day["high"] + day["low"] + day["close"]) / 3
        cumvol = day["volume"].cumsum().replace(0, np.nan)
        vwap = (tp * day["volume"]).cumsum() / cumvol
        sd = (tp - vwap).expanding().std().fillna(0)

        above = (day["close"] > vwap).astype(float)
        below = (day["close"] < vwap).astype(float)
        up = above.rolling(N_TREND, min_periods=N_TREND).min()
        dn = below.rolling(N_TREND, min_periods=N_TREND).min()

        i = -1
        v, s = float(vwap.iloc[i]), float(sd.iloc[i])
        if s <= 0:
            return
        side = "BUY" if up.iloc[i] == 1.0 else ("SELL" if dn.iloc[i] == 1.0 else None)
        if side is None:
            self._cancel_pending(sym, "no 45-bar trend")
            return

        dg = self.digits[sym]
        if side == "BUY":   # rest the limit 0.1σ BELOW vwap; bracket anchored to VWAP
            lim, slp, tpp = v - OFF_SIG * s, v - SL_SIG * s, v + TP_SIG * s
        else:
            lim, slp, tpp = v + OFF_SIG * s, v + SL_SIG * s, v - TP_SIG * s
        lim, slp, tpp = round(lim, dg), round(slp, dg), round(tpp, dg)
        stop_d = abs(lim - slp)                      # 0.65σ
        if stop_d < MIN_SL[sym]:
            self._cancel_pending(sym, "sigma too small vs spread")
            return
        vol = self.vwap_volume(sym, stop_d)

        p = self.pending.get(sym)
        log.info("VWAP v2 %s: vwap=%.2f sd=%.2f %s lim=%.2f sl=%.2f tp=%.2f vol=%s pend=%s",
                 sym, v, s, side, lim, slp, tpp, vol, (p or {}).get("id"))
        if p:
            if p["side"] != side:                     # trend flipped → cancel, re-place next tick
                self._cancel_pending(sym, "trend flipped")
                return
            if p.get("id"):                           # track VWAP: amend price/bracket/size
                d = self.c.amend_order(p["id"], volume=vol, price=lim, sl=slp, tp=tpp)
                # amend rejected (order filled/cancelled meanwhile) → forget; re-eval next tick
                d.addCallback(lambda oid, s_=sym: self.pending.pop(s_, None) if oid is None else None)
            return
        # no pending → place a fresh resting limit
        self.pending[sym] = {"id": None, "side": side}
        d = self.c.limit_order(sym, side, vol, lim, "VWAP", slp, tpp)

        def _placed(oid, s_=sym):
            if oid is None:
                self.pending.pop(s_, None)            # rejected → try again next tick
            elif s_ in self.pending:
                self.pending[s_]["id"] = oid
        d.addCallback(_placed)

    # ── IBS Mean Reversion (US500) ───────────────────────────────────────────
    @inlineCallbacks
    def check_ibs(self, now):
        t = now.time()
        if not (IBS_EVAL <= t <= dtime(IBS_EVAL.hour, IBS_EVAL.minute + 4)):
            return
        if self.ibs_eval_date == now.date():
            return
        self.ibs_eval_date = now.date()

        bars = yield self.c.get_trendbars(SYM_IBS, "D1", IBS_SMA + 30)
        if len(bars) < IBS_SMA + 1:
            log.info("IBS: not enough daily bars (%d)", len(bars))
            return
        row = bars.iloc[-1]
        rng = float(row["high"] - row["low"])
        if rng <= 0:
            return
        ibs = (float(row["close"]) - float(row["low"])) / rng
        sma = bars["close"].rolling(IBS_SMA).mean().iloc[-1]
        pid, _ = self.position_for(SYM_IBS, "IBS")
        log.info("IBS eval US500: IBS=%.2f close=%.2f sma200=%.2f holding=%s",
                 ibs, row["close"], sma, bool(pid))

        if pid is None and ibs < IBS_ENTRY and float(row["close"]) > float(sma) and self.trading:
            self.c.market_order(SYM_IBS, "BUY", self.vols[SYM_IBS], "IBS")
            log.info("IBS BUY US500 (IBS=%.2f)", ibs)
        elif pid is not None and ibs > IBS_EXIT:
            self.c.close_position(pid, self.c.positions[pid]["volume"])
            log.info("IBS EXIT US500 (IBS=%.2f)", ibs)

    # ── Donchian Momentum (BTCUSD, 1h — 24/7) ────────────────────────────────
    @inlineCallbacks
    def check_donchian(self, now):
        pid, info = self.position_for(SYM_DONCH, "DONCH")
        bars = yield self.c.get_trendbars(SYM_DONCH, "H1", DONCH_N_ENTRY + 60)
        if len(bars) < DONCH_N_ENTRY + 2:
            return
        hi, lo, cl = bars["high"], bars["low"], bars["close"]
        ehi = float(hi.rolling(DONCH_N_ENTRY).max().shift(1).iloc[-1])
        elo = float(lo.rolling(DONCH_N_ENTRY).min().shift(1).iloc[-1])
        xlo = float(lo.rolling(DONCH_N_EXIT).min().shift(1).iloc[-1])
        xhi = float(hi.rolling(DONCH_N_EXIT).max().shift(1).iloc[-1])
        pc = cl.shift(1)
        tr = pd.concat([hi - lo, (hi - pc).abs(), (lo - pc).abs()], axis=1).max(axis=1)
        atr = float(tr.ewm(span=DONCH_ATR_LEN, min_periods=DONCH_ATR_LEN).mean().iloc[-1])
        c = float(cl.iloc[-1]); dg = self.digits.get(SYM_DONCH, 2)
        if not (atr > 0):
            return

        if pid is None:                                     # flat → look for a breakout
            self.donch_stop = None
            if not self.trading:
                return
            if c > ehi:
                self.c.market_order(SYM_DONCH, "BUY", DONCH_VOL, "DONCH", round(DONCH_ATR_MULT * atr, dg), None)
                self.donch_stop = round(c - DONCH_ATR_MULT * atr, dg)
                log.info("DONCH BUY BTC c=%.2f > %d-hi %.2f | stop %.2f atr %.2f", c, DONCH_N_ENTRY, ehi, self.donch_stop, atr)
            elif c < elo:
                self.c.market_order(SYM_DONCH, "SELL", DONCH_VOL, "DONCH", round(DONCH_ATR_MULT * atr, dg), None)
                self.donch_stop = round(c + DONCH_ATR_MULT * atr, dg)
                log.info("DONCH SELL BTC c=%.2f < %d-lo %.2f | stop %.2f atr %.2f", c, DONCH_N_ENTRY, elo, self.donch_stop, atr)
            else:
                log.info("DONCH watch BTC c=%.2f [%d-chan %.2f..%.2f] flat", c, DONCH_N_ENTRY, elo, ehi)
            return

        # in position → chandelier trail (ratchet only) + opposite-channel exit
        if self.donch_stop is None:                          # restart: adopt broker SL
            self.donch_stop = info.get("sl")
        if info["side"] == "BUY":
            ns = round(c - DONCH_ATR_MULT * atr, dg)
            if self.donch_stop is None or ns > self.donch_stop:
                self.donch_stop = ns
                self.c.amend_position_sltp(pid, sl=ns)
                log.info("DONCH trail BTC long stop→%.2f (c=%.2f)", ns, c)
            if c < xlo:
                log.info("DONCH exit BTC long: c=%.2f < %d-lo %.2f", c, DONCH_N_EXIT, xlo)
                self.c.close_position(pid, info["volume"]); self.donch_stop = None
        else:
            ns = round(c + DONCH_ATR_MULT * atr, dg)
            if self.donch_stop is None or ns < self.donch_stop:
                self.donch_stop = ns
                self.c.amend_position_sltp(pid, sl=ns)
                log.info("DONCH trail BTC short stop→%.2f (c=%.2f)", ns, c)
            if c > xhi:
                log.info("DONCH exit BTC short: c=%.2f > %d-hi %.2f", c, DONCH_N_EXIT, xhi)
                self.c.close_position(pid, info["volume"]); self.donch_stop = None

    # ── notifications (no emojis) ─────────────────────────────────────────────
    def _strat_of(self, info):
        sym = info.get("symbol", "?")
        label = (info.get("label") or "").upper()
        if label in LABEL_NAMES:                      # label is authoritative now
            return sym, label, LABEL_NAMES[label]
        label, strat = STRAT_BY_SYM.get(sym, ("?", "?"))
        return sym, label, strat

    def _px(self, sym, price):
        if price is None:
            return "-"
        return f"{price:.{self.digits.get(sym, 2)}f}"

    def _lots(self, sym, vol):
        ls = self.lotsize.get(sym, 100)
        return f"{(vol or 0) / ls:.2f} lot ({vol})"

    def on_entry(self, pid, info):
        sym, label, strat = self._strat_of(info)
        if label == "VWAP":                          # limit filled → one trade/day/symbol
            self.vwap_done[sym] = datetime.now(ET).date()
            self.pending.pop(sym, None)
        opened = info.get("opened")
        tg("\n".join([
            "Trade opened",
            f"Strategy   {strat}",
            f"Instrument {sym}",
            f"Direction  {info.get('side', '?')}",
            f"Entry      {self._px(sym, info.get('entry'))}",
            f"Size       {self._lots(sym, info.get('volume'))}",
            f"Time       {opened.strftime('%Y-%m-%d %H:%M ET') if opened else '-'}",
        ]))

    def on_exit(self, pid, info, ev):
        sym, label, strat = self._strat_of(info)
        side = info.get("side", "?")
        pnl = float(info.get("pnl", 0.0))   # net realized P&L, computed in the connector from the close deal
        opened, now = info.get("opened"), datetime.now(ET)
        # journal the closed trade (per-strategy FTMO tracking)
        try:
            journal.record_trade(label, sym, side, opened, now, info.get("volume"), pnl)
        except Exception as e:
            log.error("journal record failed: %s", e)
        lines = [
            "Trade closed",
            f"Strategy   {strat}",
            f"Instrument {sym}",
            f"Direction  {side}",
            f"Entry      {self._px(sym, info.get('entry'))}",
            f"Exit       {self._px(sym, info.get('exit_price'))}",
            f"Size       {self._lots(sym, info.get('volume'))}",
            f"P/L        {pnl:+.2f}",
        ]
        if opened:
            mins = max(0, int((now - opened).total_seconds()) // 60)
            lines.append(f"Held       {mins//60}h {mins%60}m" if mins >= 60 else f"Held       {mins}m")
        lines.append(f"Closed     {now.strftime('%Y-%m-%d %H:%M ET')}")
        tg("\n".join(lines))


if __name__ == "__main__":
    LiveTrader().start()
    reactor.run()
