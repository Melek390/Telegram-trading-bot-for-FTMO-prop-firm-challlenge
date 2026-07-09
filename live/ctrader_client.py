"""
live/ctrader_client.py — reusable cTrader Open API connector (Twisted).

Handles: connect → app auth → account auth → symbol cache. Then exposes
deferred-returning helpers used by the live trader:
    get_trendbars(symbol, period, count)  -> pandas DataFrame (ET OHLCV)
    market_order(symbol, side, volume, label)
    close_position(position_id, volume)
    get_positions()  -> {positionId: {...}}

Position state is tracked from ProtoOAExecutionEvent messages.
Runs on the VM (Linux) where ctrader-open-api installs.
"""

import os
import time
import logging
from pathlib import Path
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd
from dotenv import load_dotenv
from twisted.internet import reactor, defer
from ctrader_open_api import Client, Protobuf, TcpProtocol, EndPoints
from ctrader_open_api.messages.OpenApiModelMessages_pb2 import (
    ProtoOAPayloadType, ProtoOAOrderType, ProtoOATradeSide, ProtoOATrendbarPeriod,
)
from ctrader_open_api.messages.OpenApiMessages_pb2 import (
    ProtoOAApplicationAuthReq, ProtoOAAccountAuthReq,
    ProtoOASymbolsListReq, ProtoOASymbolByIdReq, ProtoOAGetTrendbarsReq,
    ProtoOANewOrderReq, ProtoOAClosePositionReq, ProtoOAReconcileReq,
    ProtoOAAmendOrderReq, ProtoOACancelOrderReq, ProtoOAAmendPositionSLTPReq,
)

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
ET = ZoneInfo("America/New_York")
logger = logging.getLogger("ctrader")

PERIODS = {"M1": ProtoOATrendbarPeriod.M1, "M5": ProtoOATrendbarPeriod.M5,
           "M15": ProtoOATrendbarPeriod.M15, "H1": ProtoOATrendbarPeriod.H1,
           "D1": ProtoOATrendbarPeriod.D1}
SIDES   = {"BUY": ProtoOATradeSide.BUY, "SELL": ProtoOATradeSide.SELL}


class CTraderClient:
    def __init__(self, on_ready=None, on_exit=None, on_entry=None):
        self.cid    = os.environ["CTRADER_CLIENT_ID"]
        self.secret = os.environ["CTRADER_CLIENT_SECRET"]
        self.token  = os.environ["CTRADER_ACCESS_TOKEN"]
        self.account = int(os.environ["CTRADER_ACCOUNT_ID"])
        self.on_ready = on_ready
        self.on_exit  = on_exit          # called(position_id, info) when a position closes
        self.on_entry = on_entry         # called(position_id, info) when a NEW position opens
        self.symbols  = {}               # name -> symbolId
        self.sym_name = {}               # symbolId -> name
        self.positions = {}              # positionId -> {symbolId, side, volume, label}
        self.startup_orders = []         # [(orderId, label, symbol)] pending at reconcile
        host = EndPoints.PROTOBUF_LIVE_HOST
        self.client = Client(host, EndPoints.PROTOBUF_PORT, TcpProtocol)
        self.client.setConnectedCallback(self._connected)
        self.client.setDisconnectedCallback(self._disconnected)
        self.client.setMessageReceivedCallback(self._message)

    # ── lifecycle ────────────────────────────────────────────────────────────
    def start(self):
        self.client.startService()

    def _connected(self, _):
        logger.info("connected → app auth")
        r = ProtoOAApplicationAuthReq(); r.clientId = self.cid; r.clientSecret = self.secret
        self.client.send(r).addCallbacks(self._app_authed, self._err)

    def _app_authed(self, msg):
        if self._is_err(msg): return
        r = ProtoOAAccountAuthReq(); r.ctidTraderAccountId = self.account; r.accessToken = self.token
        self.client.send(r).addCallbacks(self._acct_authed, self._err)

    def _acct_authed(self, msg):
        if self._is_err(msg): return
        logger.info("account authed → caching symbols")
        r = ProtoOASymbolsListReq(); r.ctidTraderAccountId = self.account
        self.client.send(r).addCallbacks(self._symbols_cached, self._err)

    def _symbols_cached(self, msg):
        if self._is_err(msg): return
        res = Protobuf.extract(msg)
        for s in res.symbol:
            self.symbols[s.symbolName.upper()] = s.symbolId
            self.sym_name[s.symbolId] = s.symbolName
        logger.info("cached %d symbols → reconciling open positions", len(self.symbols))
        r = ProtoOAReconcileReq(); r.ctidTraderAccountId = self.account
        self.client.send(r).addCallbacks(self._reconciled, self._err)

    def _reconciled(self, msg):
        """Re-adopt any positions already open on cTrader (survives restarts)."""
        if not self._is_err(msg):
            res = Protobuf.extract(msg)
            for p in res.position:
                self.positions[p.positionId] = {
                    "symbolId": p.tradeData.symbolId,
                    "symbol":   self.sym_name.get(p.tradeData.symbolId, "?"),
                    "side":     "BUY" if p.tradeData.tradeSide == ProtoOATradeSide.BUY else "SELL",
                    "volume":   p.tradeData.volume,
                    "label":    p.tradeData.label,
                    "entry":    p.price if p.HasField("price") else None,
                    "sl":       p.stopLoss if p.HasField("stopLoss") else None,
                    "opened":   datetime.now(ET),
                }
            if res.position:
                logger.info("re-adopted %d open position(s): %s",
                            len(res.position),
                            [(pid, i["symbol"], i["label"]) for pid, i in self.positions.items()])
            # pending orders left from a previous run (caller decides what to cancel)
            self.startup_orders = [(o.orderId, o.tradeData.label,
                                    self.sym_name.get(o.tradeData.symbolId, "?"))
                                   for o in res.order]
            if self.startup_orders:
                logger.info("found %d pending order(s) at startup: %s",
                            len(self.startup_orders), self.startup_orders)
        logger.info("ready")
        if self.on_ready:
            self.on_ready(self)

    def _disconnected(self, _, reason):
        logger.warning("disconnected: %s — reconnecting in 10s", reason)
        reactor.callLater(10, self.client.startService)

    # ── helpers ──────────────────────────────────────────────────────────────
    def _err(self, failure):
        logger.error("send error: %s", failure)

    def _is_err(self, msg):
        if msg.payloadType == ProtoOAPayloadType.PROTO_OA_ERROR_RES:
            res = Protobuf.extract(msg)
            logger.error("cTrader ERROR: %s — %s", res.errorCode, res.description)
            return True
        return False

    def symbol_id(self, name):
        n = name.upper()
        for key, sid in self.symbols.items():
            if n.replace("/", "") in key.replace("/", ""):
                return sid
        return None

    # ── data: trendbars → DataFrame ──────────────────────────────────────────
    def get_trendbars(self, symbol, period, count):
        sid = self.symbol_id(symbol)
        if sid is None:
            return defer.fail(Exception(f"symbol {symbol} not found"))
        per = PERIODS[period]
        now_ms = int(time.time() * 1000)
        per_min = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "D1": 1440}[period]
        span_ms = count * per_min * 60 * 1000
        if period == "D1":
            span_ms = int(span_ms * 1.7)   # daily bars only on trading days (~5/7 + holidays)
        r = ProtoOAGetTrendbarsReq()
        r.ctidTraderAccountId = self.account
        r.symbolId = sid
        r.period = per
        r.fromTimestamp = now_ms - span_ms
        r.toTimestamp = now_ms
        d = defer.Deferred()

        def _ok(msg):
            if self._is_err(msg):
                d.errback(Exception("trendbar error")); return
            res = Protobuf.extract(msg)
            rows = []
            for tb in res.trendbar:
                low = tb.low
                rows.append({
                    "ts": datetime.fromtimestamp(tb.utcTimestampInMinutes * 60, tz=timezone.utc).astimezone(ET),
                    "open":  (low + tb.deltaOpen) / 1e5,
                    "high":  (low + tb.deltaHigh) / 1e5,
                    "low":   low / 1e5,
                    "close": (low + tb.deltaClose) / 1e5,
                    "volume": tb.volume,
                })
            df = pd.DataFrame(rows).set_index("ts").sort_index() if rows else pd.DataFrame()
            d.callback(df)

        self.client.send(r).addCallbacks(_ok, lambda f: d.errback(f))
        return d

    def get_symbol_full(self, symbol):
        """Deferred → ProtoOASymbol (minVolume, stepVolume, digits, ...)."""
        sid = self.symbol_id(symbol)
        r = ProtoOASymbolByIdReq(); r.ctidTraderAccountId = self.account; r.symbolId.append(sid)
        d = defer.Deferred()
        def _ok(msg):
            if self._is_err(msg): d.errback(Exception("symbol detail error")); return
            d.callback(Protobuf.extract(msg).symbol[0])
        self.client.send(r).addCallbacks(_ok, lambda f: d.errback(f))
        return d

    # ── orders ───────────────────────────────────────────────────────────────
    def market_order(self, symbol, side, volume, label="", sl_dist=None, tp_dist=None):
        """Market order. SL/TP given as DISTANCES in price (cTrader requires RELATIVE
        SL/TP on market orders — absolute is rejected with INVALID_REQUEST)."""
        sid = self.symbol_id(symbol)
        r = ProtoOANewOrderReq()
        r.ctidTraderAccountId = self.account
        r.symbolId = sid
        r.orderType = ProtoOAOrderType.MARKET
        r.tradeSide = SIDES[side]
        r.volume = int(volume)
        if label:
            r.label = label
        if sl_dist is not None:
            r.relativeStopLoss = int(round(abs(sl_dist) * 1e5))
        if tp_dist is not None:
            r.relativeTakeProfit = int(round(abs(tp_dist) * 1e5))
        logger.info("ORDER %s %s vol=%s relSL=%s relTP=%s (%s)", side, symbol, volume,
                    r.relativeStopLoss if sl_dist else None, r.relativeTakeProfit if tp_dist else None, label)
        d = self.client.send(r)
        d.addCallbacks(self._order_resp, self._err)
        return d

    def _order_resp(self, msg):
        ev = Protobuf.extract(msg)
        name = type(ev).__name__
        if name == "ProtoOAOrderErrorEvent":
            logger.error("ORDER REJECTED: %s - %s", ev.errorCode, getattr(ev, "description", ""))
        elif name == "ProtoOAExecutionEvent":
            logger.info("order exec: executionType=%s", ev.executionType)

    def _order_resp_id(self, msg):
        """Like _order_resp but returns the orderId (None on rejection) so callers
        can track pending LIMIT orders."""
        ev = Protobuf.extract(msg)
        name = type(ev).__name__
        if name == "ProtoOAOrderErrorEvent":
            logger.error("ORDER REJECTED: %s - %s", ev.errorCode, getattr(ev, "description", ""))
            return None
        if name == "ProtoOAExecutionEvent" and ev.HasField("order"):
            return ev.order.orderId
        return None

    def limit_order(self, symbol, side, volume, price, label="", sl_price=None, tp_price=None):
        """Resting LIMIT order. cTrader allows ABSOLUTE stopLoss/takeProfit on
        LIMIT orders (unlike market orders). Deferred → orderId (None if rejected)."""
        sid = self.symbol_id(symbol)
        r = ProtoOANewOrderReq()
        r.ctidTraderAccountId = self.account
        r.symbolId = sid
        r.orderType = ProtoOAOrderType.LIMIT
        r.tradeSide = SIDES[side]
        r.volume = int(volume)
        r.limitPrice = float(price)
        if label:
            r.label = label
        if sl_price is not None:
            r.stopLoss = float(sl_price)
        if tp_price is not None:
            r.takeProfit = float(tp_price)
        logger.info("LIMIT %s %s vol=%s @%s SL=%s TP=%s (%s)",
                    side, symbol, volume, price, sl_price, tp_price, label)
        d = self.client.send(r)
        d.addCallbacks(self._order_resp_id, self._err)
        return d

    def amend_order(self, order_id, volume=None, price=None, sl=None, tp=None):
        """Amend a pending order in place (price/SL/TP/volume). Safe on races:
        if the order just filled/cancelled, cTrader rejects → deferred → None."""
        r = ProtoOAAmendOrderReq()
        r.ctidTraderAccountId = self.account
        r.orderId = int(order_id)
        if volume is not None:
            r.volume = int(volume)
        if price is not None:
            r.limitPrice = float(price)
        if sl is not None:
            r.stopLoss = float(sl)
        if tp is not None:
            r.takeProfit = float(tp)
        d = self.client.send(r)
        d.addCallbacks(self._order_resp_id, self._err)
        return d

    def cancel_order(self, order_id):
        r = ProtoOACancelOrderReq()
        r.ctidTraderAccountId = self.account
        r.orderId = int(order_id)
        logger.info("CANCEL order %s", order_id)
        d = self.client.send(r)
        d.addCallbacks(self._order_resp, self._err)
        return d

    def close_position(self, position_id, volume):
        r = ProtoOAClosePositionReq()
        r.ctidTraderAccountId = self.account
        r.positionId = int(position_id)
        r.volume = int(volume)
        logger.info("CLOSE position %s vol=%s", position_id, volume)
        return self.client.send(r)

    def amend_position_sltp(self, position_id, sl=None, tp=None):
        """Set/trail an OPEN position's SL/TP (ABSOLUTE prices — allowed on positions)."""
        r = ProtoOAAmendPositionSLTPReq()
        r.ctidTraderAccountId = self.account
        r.positionId = int(position_id)
        if sl is not None:
            r.stopLoss = float(sl)
        if tp is not None:
            r.takeProfit = float(tp)
        d = self.client.send(r)
        d.addErrback(self._err)
        return d

    # ── execution events → position tracking ─────────────────────────────────
    def _message(self, _, msg):
        if msg.payloadType != ProtoOAPayloadType.PROTO_OA_EXECUTION_EVENT:
            return
        ev = Protobuf.extract(msg)
        # OPEN: track newly opened positions (status 1)
        if ev.HasField("position") and ev.position.positionStatus == 1:
            pos = ev.position
            if pos.positionId not in self.positions:
                info = {
                    "symbolId": pos.tradeData.symbolId,
                    "symbol":   self.sym_name.get(pos.tradeData.symbolId, "?"),
                    "side":     "BUY" if pos.tradeData.tradeSide == ProtoOATradeSide.BUY else "SELL",
                    "volume":   pos.tradeData.volume,
                    "label":    pos.tradeData.label,
                    "entry":    pos.price if pos.HasField("price") else None,
                    "opened":   datetime.now(ET),
                }
                self.positions[pos.positionId] = info
                logger.info("position %s OPEN (%s) %s vol=%s entry=%s",
                            pos.positionId, info["label"], info["side"], info["volume"], info["entry"])
                if self.on_entry:
                    self.on_entry(pos.positionId, info)
        # CLOSE: the closing DEAL carries the realized P&L. Keying off the deal
        # (not position-status==2) is essential — the status event often arrives
        # WITHOUT the deal, which silently recorded $0 P&L before.
        if ev.HasField("deal") and ev.deal.HasField("closePositionDetail"):
            deal = ev.deal
            pid = deal.positionId
            if pid in self.positions:
                cpd = deal.closePositionDetail
                md = cpd.moneyDigits if cpd.HasField("moneyDigits") else 2
                pnl = (cpd.grossProfit + cpd.swap + cpd.commission) / (10 ** md)
                info = self.positions.pop(pid)
                info["pnl"] = pnl
                info["exit_price"] = deal.executionPrice
                if cpd.HasField("entryPrice"):
                    info["entry"] = cpd.entryPrice   # authoritative entry from the close deal
                logger.info("position %s CLOSED (%s) pnl=$%.2f", pid, info.get("label"), pnl)
                if self.on_exit:
                    self.on_exit(pid, info, ev)
