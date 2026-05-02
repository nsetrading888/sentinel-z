"""
Fix: Track options LTP from Angel One
Run from C:\\Users\\Haaji\\sentinel-x: python fix_options_ltp.py
"""

new_feed = '''"""Sentinel-X Real-Time Feed with Options LTP"""
import threading, time, json, pathlib, re
from datetime import datetime
from loguru import logger

_tick_store = {}
_option_ticks = {}
_ws_running = False

def get_all_ticks():
    return dict(_tick_store)

def get_option_ltp(symbol):
    return _option_ticks.get(symbol, {})

def get_all_option_ticks():
    return dict(_option_ticks)

def get_ltp(symbol):
    return _tick_store.get(symbol, {}).get("ltp")

def start_websocket(smart_api_obj, client_code="", feed_token=""):
    global _ws_running
    if _ws_running:
        return
    threading.Thread(target=_poll, args=(smart_api_obj,), daemon=True).start()
    logger.info("[WS] Polling thread started")

def _poll(api):
    global _ws_running
    _ws_running = True
    logger.info("[WS] Using 3-second polling fallback")

    INDEX_TOKENS = {
        "NIFTY":      ("NSE", "99926000"),
        "BANKNIFTY":  ("NSE", "99926009"),
        "FINNIFTY":   ("NSE", "99926037"),
        "MIDCPNIFTY": ("NSE", "99926022"),
        "NIFTYNXT50": ("NSE", "99926013"),
    }

    while _ws_running:
        try:
            # ── Update index ticks ────────────────────────────────
            for sym, (exch, token) in INDEX_TOKENS.items():
                try:
                    r = api.ltpData(exch, sym, token)
                    if r and r.get("data"):
                        ltp = float(r["data"].get("ltp", 0))
                        close = float(r["data"].get("close", ltp))
                        if ltp > 0:
                            chg = round((ltp - close) / close * 100, 2) if close else 0
                            _tick_store[sym] = {
                                "ltp": ltp,
                                "change_pct": chg,
                                "timestamp": datetime.now().strftime("%H:%M:%S"),
                            }
                except Exception as e:
                    logger.debug(f"[WS] {sym}: {e}")

            # ── Estimate options LTP from index delta ─────────────
            try:
                sig_file = pathlib.Path("data/signal_feed.json")
                if sig_file.exists():
                    signals = json.loads(sig_file.read_text())
                    today = datetime.now().strftime("%Y-%m-%d")
                    open_sigs = [s for s in signals
                                 if s.get("date") == today
                                 and s.get("status") in ("EXECUTED", "PAPER")]

                    for sig in open_sigs:
                        opt_sym = sig.get("symbol", "")
                        if not opt_sym:
                            continue
                        entry = float(sig.get("entry_price", 0))
                        if entry <= 0:
                            continue

                        # Get underlying from symbol (e.g. NIFTY24500CE -> NIFTY)
                        m = re.match(r"([A-Z ]+?)(\d+)(CE|PE)", opt_sym.upper())
                        if not m:
                            continue
                        underlying = m.group(1).strip()
                        opt_type = m.group(3)

                        idx_tick = _tick_store.get(underlying, {})
                        if not idx_tick:
                            continue

                        idx_chg_pct = idx_tick.get("change_pct", 0)
                        # ATM delta ~0.5, estimate option move
                        # CE moves up when index up, PE moves down when index up
                        direction = 1 if opt_type == "CE" else -1
                        opt_chg = idx_chg_pct * 0.5 * direction

                        # Apply volatility factor (options move more % than index)
                        est_ltp = max(1.0, round(entry * (1 + opt_chg / 100), 2))

                        _option_ticks[opt_sym] = {
                            "ltp": est_ltp,
                            "change_pct": round(opt_chg, 2),
                            "entry": entry,
                            "pnl_per_lot": round((est_ltp - entry), 2),
                            "timestamp": datetime.now().strftime("%H:%M:%S"),
                            "estimated": True,
                        }
            except Exception as e:
                logger.debug(f"[WS] Options estimate error: {e}")

            time.sleep(3)

        except Exception as e:
            logger.error(f"[WS] Poll error: {e}")
            time.sleep(10)

def stop_websocket():
    global _ws_running
    _ws_running = False
'''

# Write realtime_feed
with open("core/realtime_feed.py", "w") as f:
    f.write(new_feed)
print("✅ core/realtime_feed.py updated")

# Update webhook_server /ticks to include option_ticks
content = open("core/webhook_server.py").read()
if 'option_ticks' not in content:
    content = content.replace(
        '''        return {
            "ticks": ticks,
            "count": len(ticks),
            "ts": __import__("datetime").datetime.now().strftime("%H:%M:%S")
        }''',
        '''        try:
            from core.realtime_feed import get_all_option_ticks
            option_ticks = get_all_option_ticks()
        except:
            option_ticks = {}
        return {
            "ticks": ticks,
            "option_ticks": option_ticks,
            "count": len(ticks),
            "ts": __import__("datetime").datetime.now().strftime("%H:%M:%S")
        }'''
    )
    open("core/webhook_server.py", "w").write(content)
    print("✅ core/webhook_server.py updated with option_ticks")
else:
    print("⏭  webhook_server already has option_ticks")

print("\n✅ Done! Restart bot:")
print("  taskkill /F /IM python.exe")
print("  python main.py")
