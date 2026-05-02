#!/usr/bin/env python3
"""
Sentinel-X Final Fix: Sensex + VIX realtime + clean reports
Run: python fix_final.py from sentinel-x directory
"""
import re

# ── Fix 1: Add Sensex + VIX to realtime polling ───────────────────
new_feed = '''"""Sentinel-X Real-Time Feed"""
import threading, time, json, pathlib, re as _re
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

    NSE_TOKENS = {
        "NIFTY":      "99926000",
        "BANKNIFTY":  "99926009",
        "FINNIFTY":   "99926037",
        "MIDCPNIFTY": "99926022",
        "NIFTYNXT50": "99926013",
    }

    while _ws_running:
        try:
            # ── NSE Index ticks ───────────────────────────────────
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
                                "timestamp": datetime.now().strftime("%H:%M:%S"),
                            }
                except Exception as e:
                    logger.debug(f"[WS] {sym}: {e}")

            # ── VIX tick ──────────────────────────────────────────
            try:
                vix_r = api.ltpData("NSE", "India VIX", "99919000")
                if not (vix_r and vix_r.get("data")):
                    vix_r = api.ltpData("NSE", "INDIA VIX", "99919000")
                if vix_r and vix_r.get("data"):
                    v = float(vix_r["data"].get("ltp", 0))
                    vc = float(vix_r["data"].get("close", v))
                    if v > 0:
                        _tick_store["INDIAVIX"] = {
                            "ltp": v,
                            "change_pct": round((v-vc)/vc*100, 2) if vc else 0,
                            "timestamp": datetime.now().strftime("%H:%M:%S"),
                        }
            except Exception as e:
                logger.debug(f"[WS] VIX: {e}")

            # ── Sensex (BSE) ──────────────────────────────────────
            try:
                sx_r = api.ltpData("BSE", "SENSEX", "99919000")
                if not (sx_r and sx_r.get("data")):
                    sx_r = api.ltpData("BSE", "BSE SENSEX", "1")
                if sx_r and sx_r.get("data"):
                    s = float(sx_r["data"].get("ltp", 0))
                    sc = float(sx_r["data"].get("close", s))
                    if s > 0:
                        _tick_store["SENSEX"] = {
                            "ltp": s,
                            "change_pct": round((s-sc)/sc*100, 2) if sc else 0,
                            "timestamp": datetime.now().strftime("%H:%M:%S"),
                        }
            except Exception as e:
                logger.debug(f"[WS] Sensex: {e}")

            # ── Options LTP estimation ────────────────────────────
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
                        entry = float(sig.get("entry_price", 0))
                        if not opt_sym or entry <= 0:
                            continue
                        m = _re.match(r"([A-Z ]+?)(\d+)(CE|PE)", opt_sym.upper())
                        if not m:
                            continue
                        underlying = m.group(1).strip()
                        opt_type = m.group(3)
                        idx_tick = _tick_store.get(underlying, {})
                        if not idx_tick:
                            continue
                        idx_chg = idx_tick.get("change_pct", 0)
                        direction = 1 if opt_type == "CE" else -1
                        opt_chg = idx_chg * 0.5 * direction
                        est_ltp = max(1.0, round(entry * (1 + opt_chg / 100), 2))
                        _option_ticks[opt_sym] = {
                            "ltp": est_ltp,
                            "change_pct": round(opt_chg, 2),
                            "entry": entry,
                            "pnl_per_unit": round(est_ltp - entry, 2),
                            "timestamp": datetime.now().strftime("%H:%M:%S"),
                            "estimated": True,
                        }
            except Exception as e:
                logger.debug(f"[WS] Options: {e}")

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
print("✅ realtime_feed.py updated with Sensex + VIX + options")

# ── Fix 2: Add Sensex to /indices endpoint ────────────────────────
content = open("core/webhook_server.py").read()

old_indices = '''@app.get("/indices")
async def get_indices():
    from core.market_data import market_data
    results = {}
    for name in ["NIFTY 50", "NIFTY BANK", "NIFTY FIN SERVICE", "NIFTY MIDCAP 150"]:
        try:
            results[name] = await market_data.get_index_quote(name)
        except:
            results[name] = {"last": 0, "change_pct": 0, "prev_close": 0}
    return results'''

new_indices = '''@app.get("/indices")
async def get_indices():
    from core.market_data import market_data
    from core.realtime_feed import _tick_store
    results = {}
    # Get from tick store first (real-time)
    tick_map = {
        "NIFTY 50": "NIFTY",
        "NIFTY BANK": "BANKNIFTY",
        "NIFTY FIN SERVICE": "FINNIFTY",
        "NIFTY MIDCAP 150": "MIDCPNIFTY",
        "SENSEX": "SENSEX",
    }
    for name, tick_key in tick_map.items():
        tick = _tick_store.get(tick_key)
        if tick and tick.get("ltp"):
            results[name] = {
                "last": tick["ltp"],
                "change_pct": tick.get("change_pct", 0),
                "prev_close": tick.get("prev_close", tick["ltp"]),
                "symbol": name,
            }
        else:
            try:
                results[name] = await market_data.get_index_quote(name)
            except:
                results[name] = {"last": 0, "change_pct": 0, "prev_close": 0}
    return results'''

if old_indices in content:
    content = content.replace(old_indices, new_indices)
    print("✅ /indices updated with tick store + Sensex")
else:
    print("⚠️  /indices pattern not found - manual fix needed")

# ── Fix 3: Fix /vix to use tick store ────────────────────────────
old_vix = '''@app.get("/vix")
async def get_vix():
    from core.market_data import market_data
    try:
        return await market_data.get_india_vix()
    except Exception as e:
        return {"vix": 0, "regime": "UNKNOWN", "error": str(e)}'''

new_vix = '''@app.get("/vix")
async def get_vix():
    from core.market_data import market_data
    from core.realtime_feed import _tick_store
    # Use live tick if available
    vix_tick = _tick_store.get("INDIAVIX")
    if vix_tick and vix_tick.get("ltp"):
        v = vix_tick["ltp"]
        chg = vix_tick.get("change_pct", 0)
        regime = "LOW_VOL" if v < 15 else "HIGH_VOL" if v > 20 else "NEUTRAL"
        return {
            "vix": v,
            "change_pct": chg,
            "vix_1hr_change": chg,
            "regime": regime,
            "emergency": v > 25,
        }
    try:
        return await market_data.get_india_vix()
    except Exception as e:
        return {"vix": 0, "regime": "UNKNOWN", "error": str(e)}'''

if old_vix in content:
    content = content.replace(old_vix, new_vix)
    print("✅ /vix updated with tick store")

open("core/webhook_server.py", "w").write(content)
print("✅ webhook_server.py saved")

print("\n" + "="*50)
print("✅ All fixes applied!")
print("Sync + restart:")
print("  taskkill /F /IM python.exe")
print("  python main.py")
print("="*50)
