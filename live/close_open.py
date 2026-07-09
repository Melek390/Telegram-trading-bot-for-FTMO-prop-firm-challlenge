"""
live/close_open.py — list ALL open positions and close every one at its real volume.
Use to flatten the account (e.g., a stuck test position).

    python ~/trading/live/close_open.py
"""

import os
from pathlib import Path

from dotenv import load_dotenv
from twisted.internet import reactor
from ctrader_open_api import Client, Protobuf, TcpProtocol, EndPoints
from ctrader_open_api.messages.OpenApiModelMessages_pb2 import ProtoOAPayloadType
from ctrader_open_api.messages.OpenApiMessages_pb2 import (
    ProtoOAApplicationAuthReq, ProtoOAAccountAuthReq,
    ProtoOAReconcileReq, ProtoOAClosePositionReq,
)

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
CID    = os.environ["CTRADER_CLIENT_ID"]
SECRET = os.environ["CTRADER_CLIENT_SECRET"]
TOKEN  = os.environ["CTRADER_ACCESS_TOKEN"]
ACCT   = int(os.environ["CTRADER_ACCOUNT_ID"])

client = Client(EndPoints.PROTOBUF_LIVE_HOST, EndPoints.PROTOBUF_PORT, TcpProtocol)
state = {"to_close": 0, "closed": 0}


def err(f):
    print("ERROR:", f)
    if reactor.running: reactor.stop()


def is_err(msg):
    if msg.payloadType == ProtoOAPayloadType.PROTO_OA_ERROR_RES:
        print("cTrader ERROR:", Protobuf.extract(msg).errorCode, Protobuf.extract(msg).description)
        return True
    return False


def on_connected(_):
    r = ProtoOAApplicationAuthReq(); r.clientId = CID; r.clientSecret = SECRET
    client.send(r).addCallbacks(on_app, err)

def on_app(msg):
    if is_err(msg): return reactor.stop()
    r = ProtoOAAccountAuthReq(); r.ctidTraderAccountId = ACCT; r.accessToken = TOKEN
    client.send(r).addCallbacks(on_acct, err)

def on_acct(msg):
    if is_err(msg): return reactor.stop()
    print("reconciling open positions...")
    r = ProtoOAReconcileReq(); r.ctidTraderAccountId = ACCT
    client.send(r).addCallbacks(on_recon, err)

def on_recon(msg):
    if is_err(msg): return reactor.stop()
    res = Protobuf.extract(msg)
    open_pos = list(res.position)
    print(f"=== {len(open_pos)} open position(s) ===")
    if not open_pos:
        print("nothing to close — account is flat.")
        return reactor.stop()
    state["to_close"] = len(open_pos)
    for p in open_pos:
        vol = p.tradeData.volume
        print(f"  closing positionId={p.positionId} symbolId={p.tradeData.symbolId} vol={vol}")
        r = ProtoOAClosePositionReq()
        r.ctidTraderAccountId = ACCT; r.positionId = p.positionId; r.volume = vol
        client.send(r).addErrback(err)

def on_message(_, msg):
    if msg.payloadType != ProtoOAPayloadType.PROTO_OA_EXECUTION_EVENT:
        return
    ev = Protobuf.extract(msg)
    if ev.HasField("position") and ev.position.positionStatus == 2:
        state["closed"] += 1
        print(f"  CLOSED positionId={ev.position.positionId}  ({state['closed']}/{state['to_close']})")
        if state["closed"] >= state["to_close"]:
            print("all positions closed — account flat.")
            reactor.callLater(1, reactor.stop)


client.setConnectedCallback(on_connected)
client.setMessageReceivedCallback(on_message)
client.setDisconnectedCallback(lambda c, r: None)
client.startService()
reactor.run()
