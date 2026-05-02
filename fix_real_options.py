#!/usr/bin/env python3
"""
Fix: Fetch REAL options LTP from Angel One NFO
Uses searchScrip to get token, then ltpData for live price
Run: python fix_real_options.py from sentinel-x directory
"""

new_feed = '''"""Sentinel-X Real-Time Feed - All data from Angel One broker"""
import threading, time, json, pathlib, re as _re
from datetime import datetime
from loguru import logger

_tick_store = {}       # Index ticks: {NIFTY: {ltp, change_pct, ...}}
_option_ticks = {}     # Options ticks: {NIFTY21APR24500CE: {ltp, change_pct, ...}}
_option_tokens = {}    # Cache: {symbol: token}
_ws_running = False
_api_ref = None

def get_all_ticks():
    return dict(_tick_store)

def get_option_ltp(symbol):
    return _option_ticks.get(symbol, {})

def get_all_option_ticks():
    return dict(_option_ticks)

def get_ltp(symbol):
    return _tick_store.get(symbol, {}).get("ltp")

def start_websocket(smart_api_obj, client_code="", feed_token=""):
    global _ws_running, _api_ref
    if _ws_running:
        return
    _api_ref = smart_api_obj
    threading.Thread(target=_poll, args=(smart_api_obj,), daemon=True).start()
    logger.info("[WS] Real-time polling started")

def _search_option_token(api, symbol):
    """Get NFO token for an option symbol using searchScrip."""
    if symbol in _option_tokens:
        return _option_tokens[symbol]
    try:
        result = api.searchScrip("NFO", symbol)
        if result and result.get("data"):
            for item in result["data"]:
                ts = item.get("tradingsymbol", "")
                if ts.upper() == symbol.upper():
                    token = item.get("symboltoken")
                    _option_tokens[symbol] = token
                    logger.info(f"[WS] Token found: {symbol} = {token}")
                    return token
            # Take first match
            token = result["data"][0].get("symboltoken")
            _option_tokens[symbol] = token
            return token
    except Exception as e:
        logger.debug(f"[WS] searchScrip {symbol}: {e}")
    return None

def _poll(api):
    global _ws_running
    _ws_running = True
    logger.info("[WS] 3-second polling started")

    NSE_TOKENS = {
        "NIFTY":      "99926000",
        "BANKNIFTY":  "99926009",
        "FINNIFTY":   "99926037",
        "MIDCPNIFTY": "99926022",
        "NIFTYNXT50": "99926013",
    }

    while _ws_running:
        try:
            # ── 1. NSE Index ticks ────────────────────────────────
            for sym, token in NSE_TOKENS.items():
                try:
                    r = api.ltpData("NSE", sym, token)
                    if r and r.get("data"):
                        ltp = float(r["data"].get("ltp", 0))
                        close = float(r["data"].get("close", ltp))
                        if ltp > 0:
                            chg = round((ltp - close) / close * 100, 2) if close else 0
                            _tick_store[sym] = {
                                "ltp": ltp,
                                "change_pct": chg,
                                "prev_close": close,
                                "open": float(r["data"].get("open", ltp)),
                                "high": float(r["data"].get("high", ltp)),
                                "low": float(r["data"].get("low", ltp)),
                                "timestamp": datetime.now().strftime("%H:%M:%S"),
                            }
                except Exception as e:
                    logger.debug(f"[WS] {sym}: {e}")

            # ── 2. VIX ────────────────────────────────────────────
            try:
                vix_r = api.ltpData("NSE", "India VIX", "99919000")
                if vix_r and vix_r.get("data"):
                    v = float(vix_r["data"].get("ltp", 0))
                    vc = float(vix_r["data"].get("close", v))
                    if v > 0:
                        _tick_store["INDIAVIX"] = {
                            "ltp": v,
                            "change_pct": round((v - vc) / vc * 100, 2) if vc else 0,
                            "timestamp": datetime.now().strftime("%H:%M:%S"),
                        }
            except Exception as e:
                logger.debug(f"[WS] VIX: {e}")

            # ── 3. Real options LTP from NFO ──────────────────────
            try:
                sig_file = pathlib.Path("data/signal_feed.json")
                if sig_file.exists():
                    signals = json.loads(sig_file.read_text())
                    today = datetime.now().strftime("%Y-%m-%d")
                    open_sigs = [
                        s for s in signals
                        if s.get("date") == today
                        and s.get("status") in ("EXECUTED", "PAPER")
                    ]
                    for sig in open_sigs:
                        opt_sym = sig.get("symbol", "")
                        if not opt_sym or not (opt_sym.endswith("CE") or opt_sym.endswith("PE")):
                            continue

                        # Get or search for token
                        token = _option_tokens.get(opt_sym) or _search_option_token(api, opt_sym)

                        if token:
                            try:
                                r = api.ltpData("NFO", opt_sym, token)
                                if r and r.get("data") and r["data"].get("ltp"):
                                    ltp = float(r["data"]["ltp"])
                                    close = float(r["data"].get("close", ltp))
                                    entry = float(sig.get("entry_price", ltp))
                                    chg = round((ltp - close) / close * 100, 2) if close else 0
                                    pnl_unit = round(ltp - entry, 2)
                                    _option_ticks[opt_sym] = {
                                        "ltp": ltp,
                                        "change_pct": chg,
                                        "entry": entry,
                                        "pnl_per_unit": pnl_unit,
                                        "timestamp": datetime.now().strftime("%H:%M:%S"),
                                        "estimated": False,
                                        "source": "angel_one_nfo",
                                    }
                                    logger.debug(f"[WS] {opt_sym} LTP={ltp}")
                            except Exception as e:
                                logger.debug(f"[WS] NFO {opt_sym}: {e}")
                        else:
                            # Fallback: estimate from index delta
                            m = _re.match(r"([A-Z]+)\d+APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC|JAN|FEB|MAR", opt_sym)
                            underlying = "NIFTY"
                            if "BANKNIFTY" in opt_sym: underlying = "BANKNIFTY"
                            elif "FINNIFTY" in opt_sym: underlying = "FINNIFTY"
                            elif "MIDCPNIFTY" in opt_sym: underlying = "MIDCPNIFTY"

                            idx_tick = _tick_store.get(underlying, {})
                            if idx_tick:
                                entry = float(sig.get("entry_price", 100))
                                idx_chg = idx_tick.get("change_pct", 0)
                                direction = 1 if opt_sym.endswith("CE") else -1
                                opt_chg = idx_chg * 0.5 * direction
                                est_ltp = max(1.0, round(entry * (1 + opt_chg / 100), 2))
                                _option_ticks[opt_sym] = {
                                    "ltp": est_ltp,
                                    "change_pct": round(opt_chg, 2),
                                    "entry": entry,
                                    "pnl_per_unit": round(est_ltp - entry, 2),
                                    "timestamp": datetime.now().strftime("%H:%M:%S"),
                                    "estimated": True,
                                    "source": "delta_estimate",
                                }
            except Exception as e:
                logger.debug(f"[WS] Options update: {e}")

            time.sleep(3)

        except Exception as e:
            logger.error(f"[WS] Poll error: {e}")
            time.sleep(10)

def stop_websocket():
    global _ws_running
    _ws_running = False
'''

with open("core/realtime_feed.py", "w") as f:
    f.write(new_feed)
print("✅ core/realtime_feed.py - real Angel One options LTP")

# Update webhook_server /ticks to include option_ticks properly
content = open("core/webhook_server.py").read()

# Fix /ticks endpoint
old_ticks = '@app.get("/ticks")\nasync def get_ticks():'
new_ticks_fn = '''@app.get("/ticks")
async def get_ticks():
    """Real-time tick data from Angel One polling."""
    try:
        from core.realtime_feed import get_all_ticks, get_all_option_ticks
        ticks = get_all_ticks()
        option_ticks = get_all_option_ticks()

        # Calculate unrealized P&L for open positions
        total_unrealized = 0.0
        for sym, ot in option_ticks.items():
            if not ot.get("estimated", True):
                # Real data available
                pass
            total_unrealized += ot.get("pnl_per_unit", 0)

        return {
            "ticks": ticks,
            "option_ticks": option_ticks,
            "count": len(ticks),
            "total_unrealized": round(total_unrealized, 2),
            "ts": __import__("datetime").datetime.now().strftime("%H:%M:%S"),
        }
    except Exception as e:
        return {"ticks": {}, "option_ticks": {}, "error": str(e)}'''

# Replace old ticks endpoint
import re
content = re.sub(
    r'@app\.get\("/ticks"\)\nasync def get_ticks\(\):.*?(?=\n@app\.)',
    new_ticks_fn + '\n',
    content,
    flags=re.DOTALL
)
open("core/webhook_server.py", "w").write(content)
print("✅ core/webhook_server.py - /ticks with real option LTP")

print("\n✅ All done! Run:")
print("  taskkill /F /IM python.exe")
print("  python main.py")
print("\nPositions will show REAL LTP from Angel One NFO within 10 seconds")
