#!/usr/bin/env python3
"""
Sentinel-X Backend Fix Patch
Fixes: live ticks, VIX in ticks, real reports from signal feed
Run from ~/sentinel-x: python patch_backend_fix.py
"""
import re

# ── FIX 1: realtime_feed.py - add VIX to polling fallback ────────
content = open('core/realtime_feed.py').read()

old_polling = '''def _run_polling_fallback(smart_api_obj):
    """Fallback: Poll Angel One REST API every 2 seconds."""
    global _ws_running
    _ws_running = True
    logger.info("[WS] Using 2-second polling fallback")

    TOKEN_MAP = {v["token"]: k for k, v in SYMBOL_TOKENS.items()}

    while _ws_running:
        try:
            for symbol, info in SYMBOL_TOKENS.items():
                try:
                    result = smart_api_obj.ltpData(
                        info["exchange"], symbol if info["exchange"] == "NSE" else f"{symbol}-EQ",
                        info["token"]
                    )
                    if result and result.get("data"):
                        ltp = float(result["data"].get("ltp", 0))
                        if ltp > 0:
                            prev = _tick_store.get(symbol, {})
                            prev_ltp = prev.get("ltp", ltp)
                            change = ((ltp - prev_ltp) / prev_ltp * 100) if prev_ltp else 0
                            _tick_store[symbol] = {
                                "ltp": ltp,
                                "change_pct": round(change, 2),
                                "timestamp": datetime.now().strftime("%H:%M:%S"),
                            }
                except Exception:
                    pass

            import time
            time.sleep(2)

        except Exception as e:
            logger.error(f"[WS Fallback] Error: {e}")
            import time
            time.sleep(5)'''

new_polling = '''def _run_polling_fallback(smart_api_obj):
    """Fallback: Poll Angel One REST API every 2 seconds."""
    global _ws_running
    _ws_running = True
    logger.info("[WS] Using 2-second polling fallback")
    import time

    while _ws_running:
        try:
            for symbol, info in SYMBOL_TOKENS.items():
                try:
                    result = smart_api_obj.ltpData(
                        info["exchange"],
                        symbol if info["exchange"] == "NSE" else f"{symbol}-EQ",
                        info["token"]
                    )
                    if result and result.get("data"):
                        ltp = float(result["data"].get("ltp", 0))
                        if ltp > 0:
                            prev = _tick_store.get(symbol, {})
                            prev_ltp = prev.get("ltp", ltp)
                            prev_close = prev.get("prev_close", ltp)
                            change_from_prev = ((ltp - prev_close) / prev_close * 100) if prev_close else 0
                            _tick_store[symbol] = {
                                "ltp": ltp,
                                "change_pct": round(change_from_prev, 2),
                                "prev_close": prev_close if prev.get("prev_close") else ltp,
                                "timestamp": datetime.now().strftime("%H:%M:%S"),
                            }
                except Exception as e:
                    logger.debug(f"[WS] {symbol} tick failed: {e}")

            # Also fetch VIX separately
            try:
                vix_result = smart_api_obj.ltpData("NSE", "India VIX", "99919000")
                if not vix_result or not vix_result.get("data"):
                    # Try alternate VIX token
                    vix_result = smart_api_obj.ltpData("NSE", "INDIAVIX", "99915001")
                if vix_result and vix_result.get("data"):
                    vix_ltp = float(vix_result["data"].get("ltp", 0))
                    if vix_ltp > 0:
                        prev = _tick_store.get("INDIAVIX", {})
                        prev_ltp = prev.get("ltp", vix_ltp)
                        change = ((vix_ltp - prev_ltp) / prev_ltp * 100) if prev_ltp else 0
                        _tick_store["INDIAVIX"] = {
                            "ltp": vix_ltp,
                            "change_pct": round(change, 2),
                            "timestamp": datetime.now().strftime("%H:%M:%S"),
                        }
            except Exception:
                pass

            for cb in _callbacks:
                try:
                    cb("TICK_UPDATE", _tick_store)
                except Exception:
                    pass

            time.sleep(2)

        except Exception as e:
            logger.error(f"[WS Fallback] Error: {e}")
            time.sleep(5)'''

if old_polling in content:
    content = content.replace(old_polling, new_polling)
    open('core/realtime_feed.py', 'w').write(content)
    print("✅ realtime_feed.py polling fixed with VIX + prev_close")
else:
    print("⚠️  polling pattern not found, trying partial fix...")
    if '_run_polling_fallback' in content:
        print("    Function exists but pattern changed")

# ── FIX 2: webhook_server.py - fix /ticks and /reports ───────────
content = open('core/webhook_server.py').read()

# Add prev_close to tick initialization from indices API
if 'prev_close_cache' not in content:
    # Add cache dict after _tick_store
    content = content.replace(
        '_bot_state = {',
        '_prev_close_cache = {}  # Store prev close for change % calc\n\n_bot_state = {'
    )

# Fix /reports/summary to use signal feed properly  
old_reports = re.search(
    r'@app\.get\("/reports/summary"\)\nasync def get_report_summary\(\):.*?(?=\n@app\.)',
    content, re.DOTALL
)

new_reports = '''@app.get("/reports/summary")
async def get_report_summary():
    """Real reports from signal feed + DB."""
    from datetime import date, datetime as dt2
    
    # Get all executed signals
    all_signals = [s for s in _signal_feed if s.get("status") in ("EXECUTED", "PAPER", "CLOSED")]
    
    if not all_signals:
        # Try from DB as fallback
        try:
            from data.models import Trade, TradeStatus, get_session
            from sqlalchemy import select
            async with get_session() as session:
                r = await session.execute(
                    select(Trade).where(Trade.status.in_([
                        TradeStatus.SL_HIT, TradeStatus.TARGET_HIT,
                        TradeStatus.MANUAL_EXIT, TradeStatus.EXPIRED
                    ]))
                )
                trades = r.scalars().all()
                if trades:
                    total_pnl = sum(t.realized_pnl or 0 for t in trades)
                    wins = sum(1 for t in trades if (t.realized_pnl or 0) > 0)
                    return {
                        "total_trades": len(trades), "total_pnl": round(total_pnl, 2),
                        "wins": wins, "losses": len(trades) - wins,
                        "win_rate": round(wins/len(trades)*100, 2) if trades else 0,
                        "avg_win": 0, "avg_loss": 0,
                        "daily": [], "monthly": [], "strategy_breakdown": {}
                    }
        except:
            pass
        return {"total_trades": 0, "total_pnl": 0, "win_rate": 0,
                "wins": 0, "losses": 0, "avg_win": 0, "avg_loss": 0,
                "daily": [], "monthly": [], "strategy_breakdown": {}}
    
    total = len(all_signals)
    wins = sum(1 for s in all_signals if s.get("pnl", 0) > 0)
    losses = sum(1 for s in all_signals if s.get("pnl", 0) < 0)
    total_pnl = sum(s.get("pnl", 0) for s in all_signals)
    win_pnls = [s.get("pnl", 0) for s in all_signals if s.get("pnl", 0) > 0]
    loss_pnls = [s.get("pnl", 0) for s in all_signals if s.get("pnl", 0) < 0]
    
    # Daily breakdown
    daily = {}
    for s in all_signals:
        d = s.get("date", date.today().isoformat())
        if d not in daily:
            daily[d] = {"date": d, "pnl": 0, "trades": 0, "wins": 0}
        daily[d]["trades"] += 1
        daily[d]["pnl"] += s.get("pnl", 0)
        if s.get("pnl", 0) > 0:
            daily[d]["wins"] += 1
    
    # Monthly
    monthly = {}
    for s in all_signals:
        m = s.get("date", date.today().isoformat())[:7]
        if m not in monthly:
            monthly[m] = {"month": m, "pnl": 0, "trades": 0}
        monthly[m]["trades"] += 1
        monthly[m]["pnl"] += s.get("pnl", 0)
    
    # Strategy breakdown
    strat = {}
    for s in all_signals:
        st = s.get("strategy", "unknown")
        if st not in strat:
            strat[st] = {"trades": 0, "pnl": 0, "wins": 0}
        strat[st]["trades"] += 1
        strat[st]["pnl"] += s.get("pnl", 0)
        if s.get("pnl", 0) > 0:
            strat[st]["wins"] += 1
    
    return {
        "total_trades": total, "total_pnl": round(total_pnl, 2),
        "wins": wins, "losses": losses,
        "win_rate": round(wins/total*100, 2) if total else 0,
        "avg_win": round(sum(win_pnls)/len(win_pnls), 2) if win_pnls else 0,
        "avg_loss": round(sum(loss_pnls)/len(loss_pnls), 2) if loss_pnls else 0,
        "daily": sorted(daily.values(), key=lambda x: x["date"]),
        "monthly": sorted(monthly.values(), key=lambda x: x["month"]),
        "strategy_breakdown": strat,
    }

'''

if old_reports:
    content = content[:old_reports.start()] + new_reports + content[old_reports.end():]
    print("✅ /reports/summary fixed with real signal data")
else:
    print("⚠️  reports endpoint not found by regex - check webhook_server.py")

# Fix /trades to properly use signal feed for open positions
old_trades_match = re.search(
    r'@app\.get\("/trades"\)\nasync def get_trades\(\):.*?(?=\n@app\.)',
    content, re.DOTALL
)

new_trades = '''@app.get("/trades")
async def get_trades():
    """Get open + closed trades from signal feed."""
    from datetime import date as dt
    today = dt.today().isoformat()
    open_trades = []
    history = []
    
    # LOT sizes (NSE Jan 2026)
    LOT_SIZES = {"NIFTY":65,"BANKNIFTY":30,"FINNIFTY":60,
                 "MIDCPNIFTY":120,"SENSEX":20,"NIFTYNXT50":25}
    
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
            "pnl_pct": 0.0,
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

'''

if old_trades_match:
    content = content[:old_trades_match.start()] + new_trades + content[old_trades_match.end():]
    print("✅ /trades endpoint fixed with lot sizes")

open('core/webhook_server.py', 'w').write(content)
print("✅ webhook_server.py saved")

print("\n" + "="*50)
print("Sync commands:")
print("  cp core/realtime_feed.py /mnt/c/Users/Haaji/sentinel-x/core/")
print("  cp core/webhook_server.py /mnt/c/Users/Haaji/sentinel-x/core/")
print("  cp gui/dashboard.html /mnt/c/Users/Haaji/sentinel-x/gui/")
print("="*50)
