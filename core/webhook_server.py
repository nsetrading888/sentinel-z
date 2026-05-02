"""
Sentinel-X :: Webhook + Dashboard API Server
Full backend: logs, signals, state, reports, controls
"""
from __future__ import annotations
import hashlib, hmac, json, os, pathlib
from datetime import datetime, date
from typing import Optional, List
from fastapi import FastAPI, Request, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from loguru import logger
from config.settings import settings
from core.strategy_engine import SignalGateway, TradeSignal

app = FastAPI(title="Sentinel-X API", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

#  In-memory state 
_log_buffer: List[dict] = []
_signal_feed: List[dict] = []

def _load_signal_feed():
    """Load persisted signals from disk."""
    import json, pathlib
    p = pathlib.Path("data/signal_feed.json")
    if p.exists():
        try:
            data = json.loads(p.read_text())
            from datetime import date
            today = date.today().isoformat()
            return [s for s in data if s.get("date") == today]
        except:
            pass
    return []

def _save_signal_feed():
    """Persist signal feed to disk."""
    import json, pathlib
    pathlib.Path("data").mkdir(exist_ok=True)
    pathlib.Path("data/signal_feed.json").write_text(json.dumps(_signal_feed[-200:]))

_signal_feed = _load_signal_feed()
_prev_close_cache = {}  # Store prev close for change % calc

_bot_state = {
    "status": "RUNNING",
    "mode": settings.env,
    "started_at": datetime.now().isoformat(),
    "paused_at": None,
    "scan_count": 0,
    "last_scan": None,
    "signals_today": 0,
    "active_strategy": settings.active_strategies,
}
_trade_stats = {
    "daily": {},
    "monthly": {},
    "total_pnl": 0.0,
    "total_trades": 0,
    "wins": 0,
    "losses": 0,
}

#  Loguru  log buffer 
def _log_sink(message):
    rec = message.record
    lvl = rec["level"].name.lower()
    msg = str(rec["message"])
    ltype = "trade" if any(x in msg for x in ["SIGNAL:", "Trade executed", "SL HIT", "Target hit", "EXIT", "ENTRY"]) else             "error" if lvl in ("error", "critical") else             "warn" if lvl == "warning" else "info"
    _log_buffer.append({
        "time": rec["time"].strftime("%H:%M:%S"),
        "type": ltype,
        "message": msg,
        "module": rec["name"],
        "level": lvl.upper(),
    })
    if len(_log_buffer) > 2000:
        _log_buffer.pop(0)

logger.add(_log_sink, format="{message}", level="DEBUG", colorize=False)

#  Helpers 
def _verify_sig(payload: bytes, sig: str) -> bool:
    if not settings.webhook_secret: return True
    exp = hmac.new(settings.webhook_secret.encode(), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(exp, sig)

async def _process_signal(signal: TradeSignal):
    from core.risk_manager import risk_manager
    from core.execution_engine import execution_engine
    from alerts.alert_manager import alert_manager
    ok, reason = await risk_manager.can_trade(signal.strategy_name)
    if not ok:
        logger.warning(f"[Webhook] Blocked: {reason}")
        return
    lot_info = await risk_manager.calculate_lots(
        entry_price=signal.entry_price, sl_price=signal.sl_price, lot_size=50)
    await risk_manager.open_position()
    await alert_manager.send_trade_alert({
        "symbol": signal.symbol, "action": signal.action,
        "entry_price": signal.entry_price, "sl_price": signal.sl_price,
        "target_price": signal.target_price, "risk_reward": signal.risk_reward,
        "strategy_name": signal.strategy_name, "reasons": signal.reasons,
    })
    result = await execution_engine.execute_signal(signal, lot_info)
    logger.info(f"[Webhook] Executed: {result}")
    # Record to signal feed
    _add_signal(signal, result)

def _add_signal(signal: TradeSignal, result: dict = None):
    entry = {
        "id": len(_signal_feed) + 1,
        "time": datetime.now().strftime("%H:%M:%S"),
        "date": date.today().isoformat(),
        "symbol": signal.symbol,
        "action": signal.action,
        "option_type": signal.option_type or "EQ",
        "strike": signal.strike,
        "entry_price": signal.entry_price,
        "sl_price": signal.sl_price,
        "target_price": signal.target_price,
        "strategy": signal.strategy_name,
        "confidence": round(signal.confidence * 100, 1),
        "reasons": signal.reasons,
        "status": "EXECUTED" if result else "PAPER",
        "pnl": 0.0,
        "result": None,
    }
    _signal_feed.append(entry)
    _bot_state["signals_today"] += 1
    if len(_signal_feed) > 500:
        _signal_feed.pop(0)
    _save_signal_feed()

# 
# DASHBOARD SERVE
# 
@app.get("/", response_class=HTMLResponse)
async def serve_dashboard():
    p = pathlib.Path(__file__).parent.parent / "gui" / "dashboard.html"
    return HTMLResponse(p.read_text(encoding="utf-8") if p.exists() else "<h1>dashboard.html not found</h1>", status_code=200 if p.exists() else 404)

# 
# BOT STATUS & CONTROLS
# 

@app.get("/plotly.min.js")
async def serve_plotly():
    from fastapi.responses import FileResponse
    import pathlib
    p = pathlib.Path(__file__).parent.parent / "gui" / "plotly.min.js"
    return FileResponse(str(p), media_type="application/javascript")



@app.get("/option-ticks")
async def get_option_ticks():
    """Return real option LTPs — enriches missing ones from Angel One"""
    from core.realtime_feed import _option_ticks
    import json, pathlib
    from datetime import date

    ticks = dict(_option_ticks)

    # Find open positions not yet in tick store and fetch their LTP
    try:
        sf = pathlib.Path("data/signal_feed.json")
        if sf.exists():
            sigs = json.loads(sf.read_text(encoding="utf-8"))
            today = date.today().isoformat()
            missing = [s["symbol"] for s in sigs
                      if s.get("date","") == today
                      and s.get("status","") in ("EXECUTED","PAPER","OPEN")
                      and s.get("symbol","") not in ticks]
            if missing:
                # Fetch real LTP for missing symbols from Angel One
                from core.execution_engine import broker
                for sym in missing:
                    try:
                        from data.models import NFO_TOKENS
                        tokens = json.loads(open("data/nfo_tokens.json").read())
                        tok = tokens.get(sym)
                        if tok:
                            resp = broker._api.ltpData("NFO", sym, tok)
                            if resp and isinstance(resp, dict):
                                d = resp.get("data", {})
                                ltp = float(d.get("ltp", 0))
                                if ltp > 0:
                                    entry = next((s["entry_price"] for s in sigs if s["symbol"]==sym), ltp)
                                    ticks[sym] = {
                                        "ltp": ltp,
                                        "entry": entry,
                                        "pnl_per_unit": round(ltp - entry, 2),
                                        "timestamp": __import__("datetime").datetime.now().strftime("%H:%M:%S"),
                                        "estimated": False
                                    }
                                    _option_ticks[sym] = ticks[sym]
                    except Exception as _e:
                        pass
    except Exception as _oe:
        pass

    return {"ticks": ticks, "count": len(ticks)}

@app.get("/ticks")
async def get_ticks():
    try:
        from core.realtime_feed import get_all_ticks
        return {"ticks": get_all_ticks(), "ts": __import__("datetime").datetime.now().strftime("%H:%M:%S")}
    except Exception as e:
        return {"ticks": {}, "error": str(e)}


@app.get("/mode")
async def get_mode():
    return {"mode": _bot_state.get("mode", "paper"), "status": _bot_state.get("status", "RUNNING")}

@app.post("/mode/{new_mode}")
async def switch_mode(new_mode: str):
    if new_mode not in ("paper", "live"):
        raise HTTPException(status_code=400, detail="Mode must be 'paper' or 'live'")
    _bot_state["mode"] = new_mode
    # Update .env
    import os
    env = open(".env").read() if os.path.exists(".env") else ""
    if "ENV=" in env:
        env = __import__("re").sub(r"ENV=\w+", f"ENV={new_mode}", env)
    else:
        env += f"\nENV={new_mode}\n"
    open(".env", "w").write(env)
    logger.info(f"[Mode] Switched to {new_mode.upper()}")
    return {"mode": new_mode, "message": f"Mode set to {new_mode}"}

@app.get("/health")
async def health():
    return {"status": "ok", "ts": datetime.now().isoformat()}

@app.get("/status")
async def get_status():
    from core.risk_manager import risk_manager
    snap = risk_manager.snapshot()
    snap["lot_sizes"] = {"NIFTY":65,"BANKNIFTY":30,"FINNIFTY":60,"MIDCPNIFTY":120,"SENSEX":20,"NIFTYNXT50":25}
    snap["profit_targets"] = {"NIFTY":{"sell_target":18,"sl_points":40},"BANKNIFTY":{"sell_target":35,"sl_points":80},"FINNIFTY":{"sell_target":20,"sl_points":45}}
    snap.update({
        "bot_status": _bot_state["status"],
        "bot_mode": _bot_state["mode"],
        "started_at": _bot_state["started_at"],
        "scan_count": _bot_state["scan_count"],
        "last_scan": _bot_state["last_scan"],
        "signals_today": _bot_state["signals_today"],
        "active_strategy": _bot_state["active_strategy"],
        "env": settings.env,
    })
    return snap

@app.get("/bot-state")
async def get_bot_state():
    return _bot_state

@app.post("/pause")
async def pause_bot():
    _bot_state["status"] = "PAUSED"
    _bot_state["paused_at"] = datetime.now().isoformat()
    logger.warning("[Bot] Paused via dashboard")
    _log_buffer.append({"time": datetime.now().strftime("%H:%M:%S"), "type": "warn", "message": "Bot PAUSED via dashboard control", "module": "dashboard", "level": "WARNING"})
    return {"status": "PAUSED", "message": "Bot paused  no new trades will be placed"}

@app.post("/resume")
async def resume_bot():
    from core.risk_manager import risk_manager
    _bot_state["status"] = "RUNNING"
    _bot_state["paused_at"] = None
    risk_manager._kill_switch_active = False
    logger.info("[Bot] Resumed via dashboard")
    _log_buffer.append({"time": datetime.now().strftime("%H:%M:%S"), "type": "info", "message": "Bot RESUMED via dashboard control", "module": "dashboard", "level": "INFO"})
    return {"status": "RUNNING", "message": "Bot resumed"}

@app.post("/kill")
async def kill_bot(request: Request):
    from core.risk_manager import risk_manager
    from core.execution_engine import execution_engine
    _bot_state["status"] = "KILLED"
    await risk_manager.activate_kill_switch("Dashboard /kill")
    await execution_engine.emergency_close_all("Dashboard kill switch")
    logger.critical("[Bot] KILL SWITCH activated via dashboard")
    _log_buffer.append({"time": datetime.now().strftime("%H:%M:%S"), "type": "error", "message": " KILL SWITCH ACTIVATED  all positions closed", "module": "dashboard", "level": "CRITICAL"})
    return {"status": "KILLED", "message": "Kill switch activated  all positions closed"}

@app.post("/start")
async def start_bot():
    _bot_state["status"] = "RUNNING"
    _bot_state["started_at"] = datetime.now().isoformat()
    return {"status": "RUNNING"}

# 
# MARKET DATA
# 
@app.get("/vix")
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
        return {"vix": 0, "regime": "UNKNOWN", "error": str(e)}

@app.get("/indices")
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
    return results

@app.get("/strategy-status")
async def strategy_status():
    from core.market_data import market_data
    from core.risk_manager import risk_manager
    try:
        vix_data = await market_data.get_india_vix()
        vix = vix_data.get("vix", 15)
        snap = risk_manager.snapshot()
        mode = "OPTION_BUYING" if vix < 15 else "OPTION_SELLING" if vix > 20 else "NEUTRAL"
        return {
            "vix": vix,
            "vix_regime": vix_data.get("regime", "NEUTRAL"),
            "trading_mode": mode,
            "bot_status": _bot_state["status"],
            "recommended_strategy": (
                "momentum_breakout  Buy ATM CE/PE based on trend" if vix < 15
                else "atm_straddle_sell  Sell straddle + OTM hedge" if vix > 20
                else "Wait  VIX in neutral zone (15-20)"
            ),
            "kill_switch": snap.get("kill_switch_active", False),
            "open_positions": snap.get("open_positions", 0),
            "daily_loss_pct": snap.get("daily_loss_pct", 0),
            "active_strategy": _bot_state["active_strategy"],
        }
    except Exception as e:
        return {"error": str(e)}

# 
# TRADES & POSITIONS
# 
@app.get("/positions")
async def get_positions():
    from data.models import Trade, TradeStatus, get_session
    from sqlalchemy import select
    try:
        async with get_session() as session:
            r = await session.execute(select(Trade).where(Trade.status == TradeStatus.OPEN))
            trades = r.scalars().all()
            return {"open": [{"symbol": t.symbol, "side": t.side, "lots": t.lots,
                "option_type": getattr(t, "option_type", "EQ"),
                "entry": t.entry_price, "ltp": t.entry_price,
                "sl": t.sl_price, "target": t.target_price,
                "pnl": 0, "pnl_pct": round((s.get("ltp", s.get("entry_price",1)) / max(s.get("entry_price",1),1) - 1)*100, 2), "strategy": t.strategy_name} for t in trades]}
    except:
        return {"open": []}

@app.get("/trades")
async def get_trades():
    """Get open + closed trades from signal feed."""
    from datetime import date as dt
    today = dt.today().isoformat()
    open_trades = []
    history = []
    
    # LOT sizes (NSE Jan 2026)
    LOT_SIZES = {"NIFTY":65,"BANKNIFTY":30,"FINNIFTY":60,
                 "MIDCPNIFTY":120,"SENSEX":20,"NIFTYNXT50":25}
    
        # Inject real LTP from tick store
    from core.realtime_feed import _option_ticks as _ot
    def _get_ltp(sym, entry):
        t = _ot.get(sym, {})
        ltp = float(t.get("ltp", 0))
        return ltp if ltp > 0 else entry
    
    # Real-time LTP from option tick store
    from core.realtime_feed import _option_ticks as _ot2
    def _rltp(sym, entry):
        sym_clean = (sym or "").replace(" ","")
        t = _ot2.get(sym_clean) or _ot2.get(sym or "") or {}
        ltp = float(t.get("ltp", 0))
        return ltp if ltp > 0 else entry
    for s in reversed(_signal_feed[-200:]):
        sym = s.get("symbol","")
        underlying = ''.join(c for c in sym if not c.isdigit()).replace("CE","").replace("PE","").replace("IC","").strip()
        lot_size = LOT_SIZES.get(underlying, 65)
        
        trade = {
            "symbol": sym,
            "option_type": s.get("option_type","CE"),
            "side": s.get("action","BUY"),
            "lots": 1,
            "lot_size": lot_size,
            "entry": float(s.get("entry_price",0)),
            "ltp": float(s.get("entry_price",0)),
            "sl": float(s.get("sl_price",0)),
            "target": float(s.get("target_price",0)),
            "pnl": float(s.get("pnl",0)),
            "pnl_pct": round((s.get("ltp", s.get("entry_price",1)) / max(s.get("entry_price",1),1) - 1)*100, 2),
            "strategy": s.get("strategy",""),
            "time": s.get("time",""),
            "date": s.get("date",today),
            "result": "WIN" if float(s.get("pnl",0))>0 else "LOSS" if float(s.get("pnl",0))<0 else "OPEN",
            "reason": ", ".join(s.get("reasons",[])),
            "confidence": s.get("confidence",0),
        }
        if s.get("date") == today and s.get("status") in ("EXECUTED","PAPER"):
            open_trades.append(trade)
        elif s.get("status") in ("CLOSED","SL_HIT","TARGET_HIT","EXPIRED"):
            history.append(trade)
    
    return {"open": open_trades, "history": history[:50]}


@app.get("/positions/live")
async def get_live_positions():
    """Get positions from signal feed."""
    open_positions = [s for s in _signal_feed if s.get("status") in ("EXECUTED","PAPER") and s.get("pnl") == 0.0]
    return {"open": open_positions[-10:], "count": len(open_positions)}

@app.get("/signals")
async def get_signals():
    return {
        "signals": list(reversed(_signal_feed[-50:])),
        "total_today": _bot_state["signals_today"],
        "bot_status": _bot_state["status"],
    }

@app.get("/signals/test")
@app.post("/signals/test")
async def add_test_signal():
    """Add a test signal to verify feed is working"""
    from core.strategy_engine import TradeSignal
    sig = TradeSignal(
        symbol="NIFTY24500CE", action="BUY", entry_price=285.50,
        sl_price=200.00, target_price=570.00,
        strategy_name="vix_options_strategy", confidence=0.75,
        option_type="CE", strike=24500.0,
        reasons=["ADX=28.4>25", "Price>VWAP", "RSI=54 bullish", "VIX=18.67 NEUTRAL"],
    )
    _add_signal(sig)
    return {"status": "ok", "signal": sig.symbol}

# 
# LOGS
# 
@app.get("/logs")
async def get_logs(limit: int = 200):
    return {"entries": list(reversed(_log_buffer[-limit:]))}

@app.post("/log")
async def add_log(request: Request):
    try:
        data = await request.json()
        _log_buffer.append(data)
        return {"ok": True}
    except:
        return {"ok": False}

@app.delete("/logs")
async def clear_logs():
    _log_buffer.clear()
    return {"ok": True}

# 
# REPORTS
# 
@app.get("/reports/summary")
async def get_report_summary():
    """Real reports — reads directly from sentinel.db trades table."""
    import sqlite3 as _sq3

    # ── Read directly from DB (source of truth) ───────────────────────────
    db_trades = []
    try:
        c = _sq3.connect("data/db/sentinel.db")
        c.row_factory = _sq3.Row
        rows = c.execute("""
            SELECT symbol, side, entry_price, exit_price, pnl,
                   status, exit_reason, strategy_name, entry_reason,
                   created_at, closed_at, lots, quantity, is_paper
            FROM trades
            WHERE status IN ('SL_HIT','TARGET_HIT','MANUAL_EXIT',
                             'EXPIRED','WIN','LOSS')
            ORDER BY created_at DESC
        """).fetchall()
        db_trades = [dict(r) for r in rows]
        c.close()
    except Exception as e:
        logger.warning(f"[Report] DB read failed: {e}")

    # ── Also include signal_feed entries not yet in DB ────────────────────
    feed_trades = [s for s in _signal_feed if s.get("status") not in
                   ("EXECUTED", "PAPER", "OPEN")]

    db_syms = {(t["symbol"], (t.get("created_at") or "")[:10])
               for t in db_trades}

    all_trades = list(db_trades)
    for s in feed_trades:
        s_date = s.get("date", "")
        s_sym  = s.get("symbol", "")
        if (s_sym, s_date) not in db_syms:
            all_trades.append({
                "symbol":        s_sym,
                "side":          s.get("action", "BUY"),
                "entry_price":   s.get("entry_price", 0),
                "exit_price":    s.get("exit_price", 0),
                "pnl":           s.get("pnl", 0),
                "status":        s.get("status", ""),
                "exit_reason":   s.get("status", ""),
                "strategy_name": s.get("strategy", "vix_options_strategy"),
                "entry_reason":  "",
                "created_at":    f"{s_date} {s.get('time', '')}",
                "closed_at":     f"{s_date} {s.get('exit_time', '')}",
                "lots":          s.get("lots", 1),
                "is_paper":      True,
            })

    if not all_trades:
        return {
            "total_trades": 0, "total_pnl": 0.0, "wins": 0, "losses": 0,
            "win_rate": 0.0, "avg_win": 0.0, "avg_loss": 0.0,
            "best": 0.0, "worst": 0.0,
            "daily": [], "monthly": [], "strategy_breakdown": {},
            "trade_log": [],
        }

    # ── Aggregate stats ───────────────────────────────────────────────────
    total_pnl = sum(float(t.get("pnl") or 0) for t in all_trades)
    wins      = [t for t in all_trades if float(t.get("pnl") or 0) > 0]
    losses    = [t for t in all_trades if float(t.get("pnl") or 0) <= 0]
    avg_win   = sum(float(t["pnl"]) for t in wins)   / len(wins)   if wins   else 0
    avg_loss  = sum(float(t["pnl"]) for t in losses) / len(losses) if losses else 0
    best      = max((float(t.get("pnl") or 0) for t in all_trades), default=0)
    worst     = min((float(t.get("pnl") or 0) for t in all_trades), default=0)

    # ── Daily breakdown ───────────────────────────────────────────────────
    daily: dict = {}
    for t in all_trades:
        d = (t.get("created_at") or "")[:10]
        if not d:
            continue
        if d not in daily:
            daily[d] = {"date": d, "pnl": 0.0, "trades": 0, "wins": 0}
        daily[d]["pnl"]    += float(t.get("pnl") or 0)
        daily[d]["trades"] += 1
        if float(t.get("pnl") or 0) > 0:
            daily[d]["wins"] += 1

    # ── Monthly breakdown ─────────────────────────────────────────────────
    monthly: dict = {}
    for t in all_trades:
        m = (t.get("created_at") or "")[:7]
        if not m:
            continue
        if m not in monthly:
            monthly[m] = {"month": m, "pnl": 0.0, "trades": 0, "wins": 0}
        monthly[m]["pnl"]    += float(t.get("pnl") or 0)
        monthly[m]["trades"] += 1
        if float(t.get("pnl") or 0) > 0:
            monthly[m]["wins"] += 1

    # ── Strategy breakdown ────────────────────────────────────────────────
    strat: dict = {}
    for t in all_trades:
        st = t.get("strategy_name") or "unknown"
        if st not in strat:
            strat[st] = {"trades": 0, "pnl": 0.0, "wins": 0}
        strat[st]["trades"] += 1
        strat[st]["pnl"]    += float(t.get("pnl") or 0)
        if float(t.get("pnl") or 0) > 0:
            strat[st]["wins"] += 1

    # ── Trade log (for dashboard table) ──────────────────────────────────
    trade_log = []
    for t in all_trades:
        pnl_val = float(t.get("pnl") or 0)
        trade_log.append({
            "date":          (t.get("created_at") or "")[:10],
            "entry_time":    (t.get("created_at") or "")[11:16],
            "exit_time":     (t.get("closed_at")  or "")[11:16],
            "symbol":        t.get("symbol", ""),
            "type":          "PE" if str(t.get("symbol", "")).endswith("PE") else "CE",
            "side":          t.get("side", "BUY"),
            "lots":          t.get("lots", 1),
            "entry_rs":      round(float(t.get("entry_price") or 0), 2),
            "exit_rs":       round(float(t.get("exit_price")  or 0), 2),
            "pnl_rs":        round(pnl_val, 2),
            "result":        "WIN" if pnl_val > 0 else "LOSS",
            "exit_reason":   t.get("exit_reason", ""),
            "strategy":      t.get("strategy_name", ""),
            "signal_reason": t.get("entry_reason", ""),
        })

    return {
        "total_trades":       len(all_trades),
        "total_pnl":          round(total_pnl, 2),
        "wins":               len(wins),
        "losses":             len(losses),
        "win_rate":           round(len(wins) / len(all_trades) * 100, 2),
        "avg_win":            round(avg_win,  2),
        "avg_loss":           round(avg_loss, 2),
        "best":               round(best,  2),
        "worst":              round(worst, 2),
        "daily":   sorted(daily.values(),   key=lambda x: x["date"],  reverse=True),
        "monthly": sorted(monthly.values(), key=lambda x: x["month"], reverse=True),
        "strategy_breakdown": strat,
        "trade_log":          trade_log,
    }


@app.post("/settings")
async def update_settings(request: Request):
    try:
        data = await request.json()

        # Handle mode switch specially
        if 'env' in data:
            new_mode = data['env']
            _bot_state['mode'] = new_mode
            if new_mode == 'live':
                logger.critical("[MODE]  SWITCHING TO LIVE TRADING MODE  Real orders will be placed!")
                _log_buffer.append({"time": __import__("datetime").datetime.now().strftime("%H:%M:%S"),
                    "type": "error", "message": " LIVE MODE ACTIVATED  Real money orders enabled!", "module": "settings", "level": "CRITICAL"})
            else:
                logger.info("[MODE]  Switched to PAPER mode  simulated orders only")
                _log_buffer.append({"time": __import__("datetime").datetime.now().strftime("%H:%M:%S"),
                    "type": "warn", "message": " PAPER MODE activated  no real orders", "module": "settings", "level": "INFO"})

        env_path = ".env"
        lines = open(env_path).readlines() if os.path.exists(env_path) else []
        existing = {l.split("=")[0].strip().upper(): i for i, l in enumerate(lines) if "=" in l and not l.startswith("#")}
        for k, v in data.items():
            key = k.upper()
            new_line = f"{key}={v}\n"
            if key in existing:
                lines[existing[key]] = new_line
            else:
                lines.append(new_line)
        open(env_path, "w").writelines(lines)
        if "active_strategies" in data:
            _bot_state["active_strategy"] = data["active_strategies"]
        if "env" in data:
            _bot_state["mode"] = data["env"]
        return {"status": "saved", "updated": list(data.keys())}
    except Exception as e:
        return {"status": "error", "detail": str(e)}

@app.get("/settings")
async def get_settings():
    env = {}
    env_path = ".env"
    if os.path.exists(env_path):
        for line in open(env_path):
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, _, v = line.partition("=")
                if not any(x in k.upper() for x in ["KEY", "SECRET", "TOKEN", "PASSWORD", "PIN", "TOTP"]):
                    env[k.strip().lower()] = v.strip()
    return env

@app.get("/test-broker/{broker}")
async def test_broker(broker: str):
    try:
        if broker == "angel":
            from SmartApi import SmartConnect
            import pyotp
            api = SmartConnect(api_key=settings.angel_api_key)
            totp = pyotp.TOTP(settings.angel_totp_secret).now()
            data = api.generateSession(settings.angel_client_id, settings.angel_password, totp)
            return {"connected": bool(data.get("status")), "name": data.get("data", {}).get("name", ""), "error": data.get("message", "")}
        return {"connected": False, "error": f"Unknown broker: {broker}"}
    except Exception as e:
        return {"connected": False, "error": str(e)}

@app.post("/test-alert/{channel}")
async def test_alert(channel: str):
    from alerts.alert_manager import alert_manager
    await alert_manager.send(f" Sentinel-X test alert via {channel}  bot is running!", level="INFO")
    return {"ok": True}

# 
# WEBHOOKS (TradingView + Broker)
# 
@app.post(settings.tradingview_webhook_path)
async def tradingview_webhook(request: Request, background_tasks: BackgroundTasks):
    body = await request.body()
    sig = request.headers.get("X-Signature", "")
    if settings.webhook_secret and not _verify_sig(body, sig):
        raise HTTPException(status_code=401, detail="Invalid signature")
    try:
        payload = json.loads(body)
    except:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    signal = SignalGateway.parse_tradingview(payload)
    if not signal:
        raise HTTPException(status_code=422, detail="Could not parse signal")
    background_tasks.add_task(_process_signal, signal)
    return {"status": "queued", "signal": signal.symbol, "action": signal.action}

@app.post(settings.broker_webhook_path)
async def broker_webhook(request: Request, background_tasks: BackgroundTasks):
    body = await request.body()
    payload = json.loads(body)
    signal = SignalGateway.parse_broker_alert(payload)
    if not signal:
        raise HTTPException(status_code=422, detail="Could not parse signal")
    background_tasks.add_task(_process_signal, signal)
    return {"status": "queued"}

# 
# BOT SCAN COUNTER (called by main loop)
# 
def increment_scan():
    _bot_state["scan_count"] += 1
    _bot_state["last_scan"] = datetime.now().strftime("%H:%M:%S")

def is_paused() -> bool:
    return _bot_state["status"] == "PAUSED"

def add_signal_to_feed(signal: TradeSignal, result: dict = None):
    _add_signal(signal, result)
