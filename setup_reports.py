"""
Sentinel-X Trade Logger & Report System
- Persistent trade database (never cleared)
- Daily / Weekly / Monthly reports
- Auto-installs into bot via patch

Run: python3 setup_reports.py
"""
import json, pathlib, ast, shutil, os
from datetime import datetime, date, timedelta

BASE = None
for p in ["/mnt/c/Users/Haaji/sentinel-x", "/home/dev/sentinel-x"]:
    if pathlib.Path(p).exists():
        BASE = pathlib.Path(p)
        break

if not BASE:
    print("ERROR: sentinel-x not found")
    exit(1)

print(f"Found project at: {BASE}")
DATA_DIR = BASE / "data"
DATA_DIR.mkdir(exist_ok=True)

# ══════════════════════════════════════════════════════════════════
# 1. CREATE PERSISTENT TRADE DATABASE
# ══════════════════════════════════════════════════════════════════
DB_FILE = DATA_DIR / "trades_db.json"
if not DB_FILE.exists():
    DB_FILE.write_text(json.dumps({
        "trades": [],
        "created": datetime.now().isoformat(),
        "version": "1.0"
    }, indent=2))
    print("✅ Created trades_db.json")
else:
    print(f"✅ trades_db.json exists ({DB_FILE.stat().st_size:,} bytes)")


# ══════════════════════════════════════════════════════════════════
# 2. CREATE trade_logger.py
# ══════════════════════════════════════════════════════════════════
logger_code = '''"""
Sentinel-X Persistent Trade Logger
Records every trade event to trades_db.json (never cleared)
"""
import json, pathlib, threading
from datetime import datetime
import pytz

IST = pytz.timezone("Asia/Kolkata")
DB  = pathlib.Path("data/trades_db.json")
_lock = threading.Lock()

def _load():
    if DB.exists():
        try:
            return json.loads(DB.read_text(encoding="utf-8"))
        except:
            pass
    return {"trades": [], "created": datetime.now().isoformat(), "version": "1.0"}

def _save(db):
    with _lock:
        DB.write_text(json.dumps(db, indent=2, default=str), encoding="utf-8")

def log_entry(symbol, side, lots, lot_size, entry_price,
              sl_price, target_price, option_type, strategy,
              confidence, reason, trade_id=None):
    """Call when trade is EXECUTED."""
    now = datetime.now(IST)
    db  = _load()
    rec = {
        "id":           trade_id or f"{symbol}_{now.strftime('%Y%m%d%H%M%S')}",
        "date":         now.strftime("%Y-%m-%d"),
        "week":         f"{now.year}-W{now.isocalendar()[1]:02d}",
        "month":        now.strftime("%Y-%m"),
        "entry_time":   now.strftime("%H:%M:%S"),
        "symbol":       symbol,
        "option_type":  option_type,
        "side":         side,
        "lots":         lots,
        "lot_size":     lot_size,
        "qty":          lots * lot_size,
        "entry_price":  entry_price,
        "sl_price":     sl_price,
        "target_price": target_price,
        "exit_price":   None,
        "exit_time":    None,
        "exit_reason":  None,
        "pnl":          None,
        "pnl_pct":      None,
        "max_ltp":      entry_price,
        "min_ltp":      entry_price,
        "status":       "OPEN",
        "strategy":     strategy,
        "confidence":   confidence,
        "reason":       reason,
        "profit_locked": None,
        "sl_adjustments": [],
    }
    db["trades"].append(rec)
    _save(db)
    return rec["id"]

def log_exit(trade_id, exit_price, exit_reason, pnl=None):
    """Call when trade is CLOSED (SL/Target/EOD)."""
    now = datetime.now(IST)
    db  = _load()
    for t in db["trades"]:
        if t["id"] == trade_id and t["status"] == "OPEN":
            ep   = float(t["entry_price"])
            xp   = float(exit_price)
            qty  = int(t["qty"])
            pnl  = round((xp - ep) * qty if t["side"] == "BUY" else (ep - xp) * qty, 2)
            pct  = round((pnl / (ep * qty)) * 100, 2) if ep and qty else 0
            t.update({
                "exit_price":  xp,
                "exit_time":   now.strftime("%H:%M:%S"),
                "exit_reason": exit_reason,
                "pnl":         pnl,
                "pnl_pct":     pct,
                "status":      "WIN" if pnl > 0 else "LOSS",
            })
            _save(db)
            return pnl
    return None

def log_ltp_update(trade_id, ltp, sl_price=None):
    """Call on every LTP update to track max/min and SL changes."""
    db = _load()
    for t in db["trades"]:
        if t["id"] == trade_id and t["status"] == "OPEN":
            changed = False
            if ltp > t.get("max_ltp", 0):
                t["max_ltp"] = ltp; changed = True
            if ltp < t.get("min_ltp", float("inf")):
                t["min_ltp"] = ltp; changed = True
            if sl_price and sl_price != t.get("sl_price"):
                t["sl_adjustments"].append({
                    "time": datetime.now(IST).strftime("%H:%M:%S"),
                    "old_sl": t["sl_price"],
                    "new_sl": sl_price,
                    "ltp_at_change": ltp,
                })
                t["sl_price"] = sl_price; changed = True
            if changed:
                _save(db)
            return

def get_trades(period="day", ref_date=None):
    """Get trades for day/week/month."""
    db = _load()
    if ref_date is None:
        ref_date = datetime.now(IST)
    if period == "day":
        key = ref_date.strftime("%Y-%m-%d")
        return [t for t in db["trades"] if t.get("date") == key]
    elif period == "week":
        key = f"{ref_date.year}-W{ref_date.isocalendar()[1]:02d}"
        return [t for t in db["trades"] if t.get("week") == key]
    elif period == "month":
        key = ref_date.strftime("%Y-%m")
        return [t for t in db["trades"] if t.get("month") == key]
    return db["trades"]

def get_all():
    return _load()["trades"]
'''

logger_file = BASE / "trade_logger.py"
logger_file.write_text(logger_code, encoding="utf-8")
print("✅ Created trade_logger.py")


# ══════════════════════════════════════════════════════════════════
# 3. PATCH main.py — hook trade_logger into entry/exit events
# ══════════════════════════════════════════════════════════════════
main_file = BASE / "main.py"
content = main_file.read_text(encoding="utf-8", errors="replace")
backup  = str(main_file) + ".bak_reports"
shutil.copy(main_file, backup)

patched = False

# Patch 1: import trade_logger at top
if "import trade_logger" not in content:
    content = content.replace(
        "from loguru import logger",
        "from loguru import logger\ntry:\n    import trade_logger as _tl\n    _TL_OK = True\nexcept Exception:\n    _TL_OK = False",
        1
    )
    print("✅ trade_logger import added")
    patched = True

# Patch 2: log entry after paper execute
if "_tl.log_entry" not in content:
    old_exec = '[Bot] Trade executed:'
    idx = content.find(old_exec)
    if idx > 0:
        line_end = content.find('\n', idx)
        entry_hook = '''
                if _TL_OK:
                    try:
                        _tl_id = _tl.log_entry(
                            symbol       = signal.get("symbol",""),
                            side         = signal.get("side","BUY"),
                            lots         = signal.get("lots",1),
                            lot_size     = signal.get("lot_size",65),
                            entry_price  = signal.get("entry_price",0),
                            sl_price     = signal.get("sl_price",0),
                            target_price = signal.get("target_price",0),
                            option_type  = signal.get("option_type",""),
                            strategy     = signal.get("strategy",""),
                            confidence   = signal.get("confidence",0),
                            reason       = signal.get("reason",""),
                        )
                        signal["_tl_id"] = _tl_id
                        logger.info(f"[TradeLog] Entry logged: {_tl_id}")
                    except Exception as _tle:
                        logger.debug(f"[TradeLog] Entry error: {_tle}")'''
        content = content[:line_end] + entry_hook + content[line_end:]
        print("✅ Trade entry logging hooked")
        patched = True

# Patch 3: log exit after SL/TARGET/EOD
if "_tl.log_exit" not in content:
    for exit_marker in ["EOD_EXIT", "SL_HIT", "TARGET_HIT"]:
        idx = content.find(f'exit_reason = "{exit_marker}"')
        while idx > 0:
            line_end = content.find('\n', idx)
            exit_hook = f'''
                    if _TL_OK:
                        try:
                            _tl.log_exit(
                                trade_id    = sig.get("_tl_id",""),
                                exit_price  = float(ltp or sig.get("entry_price",0)),
                                exit_reason = "{exit_marker}",
                            )
                        except Exception as _tle2:
                            logger.debug(f"[TradeLog] Exit error: {{_tle2}}")'''
            content = content[:line_end] + exit_hook + content[line_end:]
            print(f"✅ {exit_marker} exit logging hooked")
            patched = True
            idx = content.find(f'exit_reason = "{exit_marker}"', idx + len(exit_marker) + 100)

if patched:
    main_file.write_text(content, encoding="utf-8")
    try:
        ast.parse(content)
        print("✅ main.py syntax valid after patching")
    except SyntaxError as e:
        print(f"❌ Syntax error {e.lineno}: {e.msg} — restoring backup")
        shutil.copy(backup, main_file)


# ══════════════════════════════════════════════════════════════════
# 4. CREATE report_generator.py
# ══════════════════════════════════════════════════════════════════
report_code = '''"""
Sentinel-X Report Generator
Usage:
  python report_generator.py day        # Today
  python report_generator.py week       # This week
  python report_generator.py month      # This month
  python report_generator.py day 2026-04-21   # Specific date
  python report_generator.py csv day    # Export CSV
"""
import sys, json, pathlib, os
from datetime import datetime, date, timedelta
import pytz

IST = pytz.timezone("Asia/Kolkata")
DB  = pathlib.Path("data/trades_db.json")

def load():
    if DB.exists():
        return json.loads(DB.read_text(encoding="utf-8")).get("trades", [])
    return []

def filter_trades(trades, period, ref=None):
    if ref is None:
        ref = datetime.now(IST)
    if isinstance(ref, str):
        ref = datetime.strptime(ref, "%Y-%m-%d").replace(tzinfo=IST)
    if period == "day":
        k = ref.strftime("%Y-%m-%d")
        return [t for t in trades if t.get("date") == k], k
    elif period == "week":
        k = f"{ref.year}-W{ref.isocalendar()[1]:02d}"
        return [t for t in trades if t.get("week") == k], k
    elif period == "month":
        k = ref.strftime("%Y-%m")
        return [t for t in trades if t.get("month") == k], k
    return trades, "ALL"

def stats(trades):
    closed  = [t for t in trades if t.get("status") in ("WIN","LOSS") and t.get("pnl") is not None]
    open_t  = [t for t in trades if t.get("status") == "OPEN"]
    wins    = [t for t in closed if t.get("pnl", 0) > 0]
    losses  = [t for t in closed if t.get("pnl", 0) <= 0]
    total_pnl = sum(t.get("pnl", 0) for t in closed)
    open_pnl  = sum(t.get("pnl", 0) for t in open_t if t.get("pnl"))
    avg_w  = sum(t["pnl"] for t in wins)   / len(wins)   if wins   else 0
    avg_l  = sum(t["pnl"] for t in losses) / len(losses) if losses else 0
    best   = max((t["pnl"] for t in closed), default=0)
    worst  = min((t["pnl"] for t in closed), default=0)
    wr     = len(wins) / len(closed) * 100 if closed else 0
    return {
        "total":     len(trades),
        "closed":    len(closed),
        "open":      len(open_t),
        "wins":      len(wins),
        "losses":    len(losses),
        "win_rate":  round(wr, 1),
        "total_pnl": round(total_pnl, 2),
        "open_pnl":  round(open_pnl, 2),
        "net_pnl":   round(total_pnl + open_pnl, 2),
        "avg_win":   round(avg_w, 2),
        "avg_loss":  round(avg_l, 2),
        "best":      round(best, 2),
        "worst":     round(worst, 2),
    }

def print_report(period, ref=None, export_csv=False):
    trades, label = filter_trades(load(), period, ref)
    s = stats(trades)

    W = 62
    SEP = "=" * W

    print(f"\\n{SEP}")
    print(f"  SENTINEL-X TRADING REPORT  [{period.upper()}]  {label}")
    print(f"  Generated: {datetime.now(IST).strftime('%d %b %Y  %H:%M:%S IST')}")
    print(SEP)

    if not trades:
        print("  No trades found for this period.")
        print(SEP)
        return

    # Summary
    pnl_sign = "+" if s["net_pnl"] >= 0 else ""
    print(f"\\n  SUMMARY")
    print(f"  {'Total Trades':<22} {s['total']:>6}")
    print(f"  {'Executed/Closed':<22} {s['closed']:>6}")
    print(f"  {'Open Positions':<22} {s['open']:>6}")
    print(f"  {'Wins':<22} {s['wins']:>6}  ({s['win_rate']}%)")
    print(f"  {'Losses':<22} {s['losses']:>6}")
    print(f"  {'-'*38}")
    print(f"  {'Realised P&L':<22} Rs.{s['total_pnl']:>10,.2f}")
    print(f"  {'Open P&L':<22} Rs.{s['open_pnl']:>10,.2f}")
    print(f"  {'NET P&L':<22} Rs.{s['net_pnl']:>10,.2f}  {pnl_sign}{s['net_pnl']/1000:.1f}K")
    print(f"  {'Avg Win':<22} Rs.{s['avg_win']:>10,.2f}")
    print(f"  {'Avg Loss':<22} Rs.{s['avg_loss']:>10,.2f}")
    print(f"  {'Best Trade':<22} Rs.{s['best']:>10,.2f}")
    print(f"  {'Worst Trade':<22} Rs.{s['worst']:>10,.2f}")

    # Group by day for week/month view
    if period in ("week", "month"):
        print(f"\\n  DAILY BREAKDOWN")
        print(f"  {'Date':<12} {'Trades':>6} {'Wins':>5} {'Losses':>7} {'P&L':>14}")
        print(f"  {'-'*50}")
        days = {}
        for t in trades:
            d = t.get("date","?")
            if d not in days: days[d] = []
            days[d].append(t)
        for d in sorted(days):
            ds = stats(days[d])
            sign = "+" if ds["net_pnl"] >= 0 else ""
            print(f"  {d:<12} {ds['total']:>6} {ds['wins']:>5} {ds['losses']:>7}  {sign}Rs.{ds['net_pnl']:>10,.2f}")

    # Trade detail
    print(f"\\n  TRADE LOG")
    print(f"  {'#':<3} {'Date':<11} {'Time':<8} {'Symbol':<26} {'Side':<5} {'Entry':>8} {'Exit':>8} {'P&L':>10} {'Result':<8} {'Exit Reason'}")
    print(f"  {'-'*W}")
    for i, t in enumerate(sorted(trades, key=lambda x: x.get("date","") + x.get("entry_time","")), 1):
        sym   = t.get("symbol","")[:24]
        ep    = t.get("entry_price", 0)
        xp    = t.get("exit_price") or 0
        pnl   = t.get("pnl") or 0
        res   = t.get("status","OPEN")
        xr    = t.get("exit_reason","—")
        sign  = "+" if pnl >= 0 else ""
        print(f"  {i:<3} {t.get('date',''):<11} {t.get('entry_time',''):<8} {sym:<26} {t.get('side',''):<5} {ep:>8.2f} {xp:>8.2f} {sign}Rs.{abs(pnl):>7,.0f}  {res:<8} {xr}")

        # Show SL adjustments (profit locks)
        for adj in t.get("sl_adjustments", []):
            print(f"       {'':11} {'':8}  -> SL adjusted at {adj['time']}: Rs.{adj['old_sl']:.2f} -> Rs.{adj['new_sl']:.2f} (LTP={adj['ltp_at_change']:.2f})")

        # Signal reason
        reason = t.get("reason","")
        if reason:
            print(f"       {'':11} {'':8}  Signal: {reason[:70]}")
            if len(reason) > 70:
                print(f"       {'':11} {'':8}          {reason[70:140]}")
        print()

    print(SEP)

    # Export CSV
    if export_csv:
        fname = f"SentinelX_{period}_{label.replace(' ','-')}.csv"
        with open(fname, "w", encoding="utf-8") as f:
            f.write("Date,Entry Time,Exit Time,Symbol,Option Type,Side,Lots,Lot Size,Entry Price,Exit Price,P&L,P&L%,Result,Exit Reason,SL,Target,Max LTP,Strategy,Confidence,Signal Reason\\n")
            for t in trades:
                reason = (t.get("reason","")).replace(",",";")
                f.write(",".join([
                    t.get("date",""),
                    t.get("entry_time",""),
                    t.get("exit_time","") or "",
                    t.get("symbol",""),
                    t.get("option_type",""),
                    t.get("side",""),
                    str(t.get("lots",1)),
                    str(t.get("lot_size",65)),
                    str(t.get("entry_price",0)),
                    str(t.get("exit_price") or ""),
                    str(t.get("pnl") or ""),
                    str(t.get("pnl_pct") or ""),
                    t.get("status",""),
                    t.get("exit_reason","") or "",
                    str(t.get("sl_price",0)),
                    str(t.get("target_price",0)),
                    str(t.get("max_ltp",0)),
                    t.get("strategy",""),
                    str(t.get("confidence",0)),
                    reason,
                ]) + "\\n")
        print(f"\\n  CSV saved: {fname}")

if __name__ == "__main__":
    args     = sys.argv[1:]
    do_csv   = "csv" in args
    args     = [a for a in args if a != "csv"]
    period   = args[0] if args else "day"
    ref_date = args[1] if len(args) > 1 else None

    if period not in ("day","week","month","all"):
        print("Usage: python report_generator.py [csv] [day|week|month] [YYYY-MM-DD]")
        sys.exit(1)

    print_report(period, ref_date, do_csv)
'''

report_file = BASE / "report_generator.py"
report_file.write_text(report_code, encoding="utf-8")
print("✅ Created report_generator.py")


# ══════════════════════════════════════════════════════════════════
# 5. ALSO PATCH webhook_server — add /reports endpoint
# ══════════════════════════════════════════════════════════════════
ws_file = BASE / "core/webhook_server.py"
ws_content = ws_file.read_text(encoding="utf-8", errors="replace")

if '/reports/daily' not in ws_content:
    reports_endpoint = '''

@app.get("/reports/daily")
async def get_daily_report():
    """Get today\'s full trade report."""
    try:
        import sys; sys.path.insert(0,".")
        import trade_logger as tl
        from datetime import datetime
        import pytz
        IST = pytz.timezone("Asia/Kolkata")
        trades = tl.get_trades("day")
        closed = [t for t in trades if t.get("status") in ("WIN","LOSS")]
        open_t = [t for t in trades if t.get("status") == "OPEN"]
        wins   = [t for t in closed if t.get("pnl",0) > 0]
        losses = [t for t in closed if t.get("pnl",0) <= 0]
        total_pnl = sum(t.get("pnl",0) for t in closed)
        wr = round(len(wins)/len(closed)*100,1) if closed else 0
        return {
            "date":      datetime.now(IST).strftime("%Y-%m-%d"),
            "trades":    trades,
            "summary":   {
                "total":     len(trades),
                "closed":    len(closed),
                "open":      len(open_t),
                "wins":      len(wins),
                "losses":    len(losses),
                "win_rate":  wr,
                "total_pnl": round(total_pnl, 2),
            }
        }
    except Exception as e:
        return {"error": str(e), "trades": [], "summary": {}}

@app.get("/reports/weekly")
async def get_weekly_report():
    """Get this week\'s report."""
    try:
        import sys; sys.path.insert(0,".")
        import trade_logger as tl
        trades = tl.get_trades("week")
        closed = [t for t in trades if t.get("pnl") is not None]
        total_pnl = sum(t.get("pnl",0) for t in closed)
        wins = [t for t in closed if t.get("pnl",0) > 0]
        return {"trades": trades, "total_pnl": round(total_pnl,2),
                "wins": len(wins), "losses": len(closed)-len(wins),
                "win_rate": round(len(wins)/len(closed)*100,1) if closed else 0}
    except Exception as e:
        return {"error": str(e)}

@app.get("/reports/monthly")
async def get_monthly_report():
    """Get this month\'s report."""
    try:
        import sys; sys.path.insert(0,".")
        import trade_logger as tl
        trades = tl.get_trades("month")
        closed = [t for t in trades if t.get("pnl") is not None]
        total_pnl = sum(t.get("pnl",0) for t in closed)
        wins = [t for t in closed if t.get("pnl",0) > 0]
        return {"trades": trades, "total_pnl": round(total_pnl,2),
                "wins": len(wins), "losses": len(closed)-len(wins),
                "win_rate": round(len(wins)/len(closed)*100,1) if closed else 0}
    except Exception as e:
        return {"error": str(e)}
'''
    ws_content += reports_endpoint
    ws_file.write_text(ws_content, encoding="utf-8")
    print("✅ /reports/daily|weekly|monthly endpoints added")

try:
    ast.parse(ws_content)
    print("✅ webhook_server.py syntax valid")
except SyntaxError as e:
    print(f"❌ webhook_server.py error {e.lineno}: {e.msg}")


# ══════════════════════════════════════════════════════════════════
# 6. SYNC TO UBUNTU + PUSH TO GITHUB
# ══════════════════════════════════════════════════════════════════
print("\n" + "="*55)
print("  SYNCING TO GITHUB")
print("="*55)

import subprocess
ubuntu_base = pathlib.Path("/home/dev/sentinel-x")
if ubuntu_base.exists():
    for fname in ["main.py", "trade_logger.py", "report_generator.py",
                  "core/webhook_server.py", "data/trades_db.json"]:
        src = BASE / fname
        dst = ubuntu_base / fname
        if src.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src != dst:
                shutil.copy(src, dst)
                print(f"✅ Synced {fname}")

    os.chdir(str(ubuntu_base))
    subprocess.run(["git","add","-A"], capture_output=True)
    r = subprocess.run(["git","commit","-m",
        "Add persistent trade logger + daily/weekly/monthly reports"],
        capture_output=True, text=True)
    print(r.stdout.strip()[:70] or "nothing new")
    push = subprocess.run(["git","push"], capture_output=True, text=True, timeout=30)
    print("✅ Pushed to GitHub" if push.returncode==0 else "⚠️  run: git push")

print("""
Done! Usage:

  # Terminal reports
  python report_generator.py day
  python report_generator.py week
  python report_generator.py month

  # Specific date
  python report_generator.py day 2026-04-21

  # Export CSV
  python report_generator.py csv day
  python report_generator.py csv week
  python report_generator.py csv month

  # API endpoints
  curl http://localhost:5000/reports/daily
  curl http://localhost:5000/reports/weekly
  curl http://localhost:5000/reports/monthly
""")
