"""Sentinel-X Real-Time Feed"""
import threading, time, json, pathlib, re as _re
from datetime import datetime
from loguru import logger

_tick_store = {}
_option_ticks = {}
_ws_running = False
_nfo_tokens = {}

def _load_tokens():
    global _nfo_tokens
    p = pathlib.Path("data/nfo_tokens.json")
    if p.exists():
        _nfo_tokens = json.loads(p.read_text())
        logger.info(f"[WS] Loaded {len(_nfo_tokens)} NFO tokens")

def get_all_ticks():
    return dict(_tick_store)

def get_all_option_ticks():
    return dict(_option_ticks)

def get_ltp(symbol):
    return _tick_store.get(symbol, {}).get("ltp")

def start_websocket(smart_api_obj, client_code="", feed_token=""):
    global _ws_running
    if _ws_running:
        return
    _load_tokens()
    threading.Thread(target=_poll, args=(smart_api_obj,), daemon=True).start()
    logger.info("[WS] Polling thread started")

def _poll(api):
    global _ws_running
    _ws_running = True
    logger.info("[WS] Using 3-second polling fallback")
    INDEX_TOKENS = {
        "NIFTY":      ("NSE","99926000"),
        "BANKNIFTY":  ("NSE","99926009"),
        "FINNIFTY":   ("NSE","99926037"),
        "MIDCPNIFTY": ("NSE","99926022"),
        "NIFTYNXT50": ("NSE","99926013"),
    }
    while _ws_running:
        try:
            for sym,(exch,token) in INDEX_TOKENS.items():
                try:
                    r = api.ltpData(exch, sym, token)
                    if r and r.get("data"):
                        ltp = float(r["data"].get("ltp",0))
                        close = float(r["data"].get("close",ltp))
                        if ltp > 0:
                            chg = round((ltp-close)/close*100,2) if close else 0
                            _tick_store[sym] = {
                                "ltp":ltp,"change_pct":chg,
                                "prev_close":close,
                                "timestamp":datetime.now().strftime("%H:%M:%S"),
                            }
                except Exception as e:
                    logger.debug(f"[WS] {sym}: {e}")

            try:
                r = api.ltpData("NSE","India VIX","99926017")
                if r and r.get("data") and r["data"].get("ltp"):
                    v = float(r["data"]["ltp"])
                    vc = float(r["data"].get("close",v))
                    _tick_store["INDIAVIX"] = {
                        "ltp":v,
                        "change_pct":round((v-vc)/vc*100,2) if vc else 0,
                        "timestamp":datetime.now().strftime("%H:%M:%S"),
                    }
            except:
                pass

            try:
                sig_file = pathlib.Path("data/signal_feed.json")
                if sig_file.exists():
                    signals = json.loads(sig_file.read_text())
                    today = datetime.now().strftime("%Y-%m-%d")
                    for sig in [s for s in signals if s.get("date")==today and s.get("status") in ("EXECUTED","PAPER")]:
                        opt_sym = sig.get("symbol","")
                        if not opt_sym:
                            continue
                        entry = float(sig.get("entry_price",100))
                        token = _nfo_tokens.get(opt_sym)
                        if token:
                            try:
                                r = api.ltpData("NFO", opt_sym, token)
                                if r and r.get("data") and r["data"].get("ltp"):
                                    ltp = float(r["data"]["ltp"])
                                    close = float(r["data"].get("close",ltp))
                                    chg = round((ltp-close)/close*100,2) if close else 0
                                    _option_ticks[opt_sym] = {
                                        "ltp":ltp,"change_pct":chg,
                                        "entry":entry,
                                        "pnl_per_unit":round(ltp-entry,2),
                                        "timestamp":datetime.now().strftime("%H:%M:%S"),
                                        "estimated":False,
                                    }
                                    logger.debug(f"[WS] {opt_sym} LTP={ltp}")
                            except Exception as e:
                                logger.debug(f"[WS] {opt_sym}: {e}")
                        else:
                            m = _re.match(r"([A-Z]+)\d+[A-Z]+(\d{4,6})(CE|PE)", opt_sym)
                            if m:
                                underlying = m.group(1)
                                otype = m.group(3)
                                idx = _tick_store.get(underlying,{})
                                if idx:
                                    chg = idx.get("change_pct",0)*(1 if otype=="CE" else -1)*0.5
                                    est = max(1.0, round(entry*(1+chg/100),2))
                                    _option_ticks[opt_sym] = {
                                        "ltp":est,"change_pct":round(chg,2),
                                        "entry":entry,
                                        "pnl_per_unit":round(est-entry,2),
                                        "timestamp":datetime.now().strftime("%H:%M:%S"),
                                        "estimated":True,
                                    }
            except Exception as e:
                logger.debug(f"[WS] Options: {e}")

            time.sleep(3)

        except Exception as e:
            logger.error(f"[WS] Error: {e}")
            time.sleep(10)

def stop_websocket():
    global _ws_running
    _ws_running = False
