"""place_ibs.py — manually open the IBS US500 BUY (min volume, no SL, IBS spec).
The running livetrader adopts it via the execution event and exits when IBS>0.80."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from twisted.internet import reactor
from ctrader_client import CTraderClient, Protobuf

def ready(c):
    def go(sym):
        vol = sym.minVolume
        print(f"US500.cash minVolume={vol} -> placing MARKET BUY label=IBS (no SL)")
        c.market_order("US500.cash", "BUY", vol, "IBS")
        reactor.callLater(6, reactor.stop)
    c.get_symbol_full("US500.cash").addCallbacks(go, lambda f: (print("ERR", f), reactor.stop()))

c = CTraderClient(on_ready=ready)
c.start()
reactor.run()
