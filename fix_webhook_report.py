"""
Fix webhook_server.py /reports/summary endpoint to read directly from SQLite.
Run once: python fix_webhook_report.py
"""

REPORT_FUNC = '''@app.get("/reports/summary")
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

'''

with open("core/webhook_server.py", "r", encoding="utf-8") as f:
    content = f.read()

# Find and replace the existing get_report_summary function
start = content.find('@app.get("/reports/summary")')
if start == -1:
    print("ERROR: Could not find /reports/summary endpoint")
    exit(1)

# Find the next @app. decorator after this function
end = content.find('\n@app.', start + 1)
if end == -1:
    print("ERROR: Could not find end of function")
    exit(1)

old_func = content[start:end]
content = content[:start] + REPORT_FUNC + content[end:]

with open("core/webhook_server.py", "w", encoding="utf-8") as f:
    f.write(content)

print("✅ webhook_server.py patched successfully")
print(f"   Replaced {len(old_func.splitlines())} lines with {len(REPORT_FUNC.splitlines())} lines")
print("\nNow restart the bot: python main.py")
print("Then refresh http://localhost:5000/reports")
