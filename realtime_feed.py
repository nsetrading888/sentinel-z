"""Sentinel-X Real-Time Feed — Fixed with nearest-expiry fallback"""
import threading, time, json, pathlib, re as _re
from datetime import datetime
from loguru import logger

_tick_store = {}
_option_ticks = {}
_ws_running = False
_nfo_tokens = {}
_token_cache = {}
_api_ref = None

def _load_tokens():
    global _nfo_tokens
    p = pathlib.Path("data/nfo_tokens.json")
    if p.exists():
        _nfo_tokens = json.loads(p.read_text())
        logger.info(f"[WS] Loaded {len(_nfo_tokens)} NFO tokens")
    else:
        logger.warning("[WS] nfo_tokens.json not found — run download_tokens.py first!")

def get_all_ticks():
    return dict(_tick_store)

def get_all_option_ticks():
    return dict(_option_ticks)

def get_ltp(symbol):
    return _tick_store.get(symbol, {}).get("ltp")

def start_websocket(smart_api_obj, client_code="", feed_token=""):
    global _ws_running, _api_ref
    if _ws_running:
        return
    _api_ref = smart_api_obj
    _load_tokens()
    threading.Thread(target=_poll, args=(smart_api_obj,), daemon=True).start()
    logger.info("[WS] Polling thread started")

def _find_nearest_token(opt_sym):
    """
    If exact symbol not found, find nearest expiry for same underlying+strike+type.
    e.g. NIFTY21APR2624300PE (expired) → NIFTY28APR2624300PE (next expiry)
    """
    m = _re.match(r"^(NIFTY|BANKNIFTY|FINNIFTY|MIDCPNIFTY|NIFTYNXT50)(\d{2}[A-Z]{3}\d{2})(\d+)(CE|PE)$", opt_sym)
    if not m:
        return None, None

    underlying = m.group(1)
    strike = m.group(3)
    otype = m.group(4)

    # Find all tokens matching same underlying+strike+type
    pattern = _re.compile(rf"^{underlying}\d{{2}}[A-Z]{{3}}\d{{2}}{strike}{otype}$")
    matches = [(sym, tok) for sym, tok in _nfo_tokens.items() if pattern.match(sym)]

    if not matches:
        return None, None

    # Sort by expiry date, return nearest future expiry
    from datetime import datetime as _dt
    today = _dt.now().date()

    def parse_expiry(sym):
        em = _re.search(r"(\d{2})([A-Z]{3})(\d{2})", sym)
        if em:
            try:
                return _dt.strptime(f"{em.group(1)}{em.group(2)}20{em.group(3)}", "%d%b%Y").date()
            except:
                pass
        return _dt(2099, 1, 1).date()

    # Prefer future expiries, sort ascending
    future = [(sym, tok) for sym, tok in matches if parse_expiry(sym) >= today]
    if future:
        future.sort(key=lambda x: parse_expiry(x[0]))
        nearest_sym, nearest_tok = future[0]
    else:
        matches.sort(key=lambda x: parse_expiry(x[0]))
        nearest_sym, nearest_tok = matches[-1]

    logger.info(f"[WS] Nearest expiry fallback: {opt_sym} → {nearest_sym}")
    return nearest_sym, nearest_tok


def _get_option_ltp(api, opt_sym, entry_price):
    """
    Fetch real LTP. Priority:
    1) Exact token → ltpData
    2) Nearest expiry token → ltpData
    3) searchScrip
    4) Estimate from index
    """
    # 1. Exact token
    token = _nfo_tokens.get(opt_sym) or _token_cache.get(opt_sym)
    actual_sym = opt_sym

    # 2. Nearest expiry fallback
    if not token:
        nearest_sym, token = _find_nearest_token(opt_sym)
        if nearest_sym and token:
            actual_sym = nearest_sym
            _token_cache[opt_sym] = token

    if token:
        try:
            r = api.ltpData("NFO", actual_sym, token)
            if r and r.get("data") and r["data"].get("ltp"):
                ltp = float(r["data"]["ltp"])
                if ltp > 0:
                    return ltp, False
        except Exception as e:
            logger.debug(f"[WS] ltpData {actual_sym}: {e}")

    # 3. searchScrip fallback
    try:
        result = api.searchScrip("NFO", opt_sym)
        if result and result.get("data"):
            for item in result["data"]:
                ts = item.get("tradingsymbol", "")
                tok2 = item.get("symboltoken", "")
                if ts and tok2:
                    try:
                        r = api.ltpData("NFO", ts, tok2)
                        if r and r.get("data") and r["data"].get("ltp"):
                            ltp = float(r["data"]["ltp"])
                            if ltp > 0:
                                _token_cache[opt_sym] = tok2
                                return ltp, False
                    except:
                        pass
    except Exception as e:
        logger.debug(f"[WS] searchScrip {opt_sym}: {e}")

    # 4. Estimate from index
    m = _re.match(r"([A-Z]+)\d+[A-Z]+(\d{4,6})(CE|PE)", opt_sym)
    if m:
        underlying = m.group(1)
        otype = m.group(3)
        idx = _tick_store.get(underlying, {})
        if idx and idx.get("change_pct") is not None:
            chg = idx.get("change_pct", 0) * (1 if otype == "CE" else -1) * 0.5
            est = max(1.0, round(entry_price * (1 + chg / 100), 2))
            return est, True

    return 0, True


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
            # ── Index LTPs ───────────────────────────────────────────────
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
                                "prev_close": close,
                                "timestamp": datetime.now().strftime("%H:%M:%S"),
                            }
                except Exception as e:
                    logger.debug(f"[WS] {sym}: {e}")

            # ── India VIX ────────────────────────────────────────────────
            try:
                r = api.ltpData("NSE", "India VIX", "99919000")
                if r and r.get("data") and r["data"].get("ltp"):
                    v = float(r["data"]["ltp"])
                    vc = float(r["data"].get("close", v))
                    _tick_store["INDIAVIX"] = {
                        "ltp": v,
                        "change_pct": round((v - vc) / vc * 100, 2) if vc else 0,
                        "timestamp": datetime.now().strftime("%H:%M:%S"),
                    }
            except:
                pass

            # ── Option LTPs for open positions ───────────────────────────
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
                        entry = float(sig.get("entry_price", 100))

                        ltp, is_estimated = _get_option_ltp(api, opt_sym, entry)

                        if ltp > 0:
                            prev_ltp = float(_option_ticks.get(opt_sym, {}).get("ltp", ltp))
                            chg = round((ltp - prev_ltp) / prev_ltp * 100, 2) if prev_ltp else 0
                            _option_ticks[opt_sym] = {
                                "ltp": ltp,
                                "change_pct": chg,
                                "entry": entry,
                                "pnl_per_unit": round(ltp - entry, 2),
                                "timestamp": datetime.now().strftime("%H:%M:%S"),
                                "estimated": is_estimated,
                            }
                            status = "EST" if is_estimated else "REAL"
                            logger.info(f"[WS] {opt_sym} LTP=₹{ltp} [{status}] PnL/unit=₹{ltp-entry:.1f}")

            except Exception as e:
                logger.debug(f"[WS] Options poll: {e}")

            time.sleep(3)

        except Exception as e:
            logger.error(f"[WS] Error: {e}")
            time.sleep(10)


def stop_websocket():
    global _ws_running
    _ws_running = False
