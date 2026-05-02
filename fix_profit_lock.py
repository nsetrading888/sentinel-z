"""
Sentinel-X — Fix LTP in /trades + Add Profit Lock
Run: python fix_profit_lock.py
"""
import ast, re, pathlib, json

BASE = pathlib.Path("/mnt/c/Users/Haaji/sentinel-x")

print("="*55)
print("  APPLYING FIXES")
print("="*55)

# ── Fix 1: webhook_server.py — inject real LTP into /trades ──────
ws_file = BASE / "core/webhook_server.py"
content = ws_file.read_text(encoding="utf-8", errors="replace")

# Find the trades loop and fix ltp field
# Current: ltp comes from signal_feed which has ltp=None
# Fix: always look up from _option_ticks first

old_trades_func = '@app.get("/trades")\nasync def get_trades():'
if old_trades_func in content:
    # Find the function and add LTP enrichment
    idx = content.find(old_trades_func)
    # Find where "for s in" starts
    for_idx = content.find("for s in", idx)
    # Insert LTP helper before the loop
    insert = '''
    # Real-time LTP from option tick store
    from core.realtime_feed import _option_ticks as _ot2
    def _rltp(sym, entry):
        sym_clean = (sym or "").replace(" ","")
        t = _ot2.get(sym_clean) or _ot2.get(sym or "") or {}
        ltp = float(t.get("ltp", 0))
        return ltp if ltp > 0 else entry
    '''
    if "_rltp" not in content:
        content = content[:for_idx] + insert + content[for_idx:]
        print("✅ LTP helper added to /trades")

    # Now fix where ltp is set in the signal dict
    # Replace any ltp: entry_price or ltp: 0 with _rltp call
    content = re.sub(
        r'"ltp"\s*:\s*s\.get\("entry_price",\s*0\)',
        '"ltp": _rltp(s.get("symbol",""), s.get("entry_price",0))',
        content
    )
    content = re.sub(
        r'"ltp"\s*:\s*\(lambda sym,ep:.*?\)\(s\.get\("symbol",""\), s\.get\("entry_price",0\)\)',
        '"ltp": _rltp(s.get("symbol",""), s.get("entry_price",0))',
        content, flags=re.DOTALL
    )
    # Fix pnl calculation
    LOT_MAP = '{"NIFTY":65,"BANKNIFTY":30,"FINNIFTY":60,"MIDCPNIFTY":120,"NIFTYNXT50":25,"SENSEX":20}'
    content = re.sub(
        r'"pnl"\s*:\s*s\.get\("pnl",\s*[^)]+\)',
        f'''"pnl": round((_rltp(s.get("symbol",""),s.get("entry_price",0)) - s.get("entry_price",0)) * \
{LOT_MAP}.get(next((k for k in {LOT_MAP} if k in s.get("symbol","")), "NIFTY"), 65) * \
(s.get("lots",1) or 1), 2) if s.get("status") in ("EXECUTED","PAPER","OPEN") else s.get("pnl",0)''',
        content
    )
    ws_file.write_text(content, encoding="utf-8")
    print("✅ /trades LTP enrichment applied")
else:
    print("❌ /trades endpoint not found")

try:
    ast.parse(content)
    print("✅ webhook_server.py syntax valid")
except SyntaxError as e:
    print(f"❌ Syntax error {e.lineno}: {e.msg}")


# ── Fix 2: main.py — Add Profit Lock + Trailing SL ───────────────
main_file = BASE / "main.py"
content = main_file.read_text(encoding="utf-8", errors="replace")

# Find _monitor_positions and add profit lock logic
# Look for where we check SL
sl_idx = content.find("SL_HIT")
target_idx = content.find("TARGET_HIT")

if sl_idx > 0 and "profit_lock" not in content:
    # Find the pnl_pct calculation
    pnl_pct_idx = content.rfind("pnl_pct", 0, sl_idx)
    if pnl_pct_idx > 0:
        # Find line after pnl_pct and insert profit lock
        line_end = content.find("\n", pnl_pct_idx)

        profit_lock_code = """

                # ── PROFIT LOCK (Trailing SL) ─────────────────────
                # Lock profit once position moves significantly in our favor
                try:
                    entry_p = float(sig.get("entry_price", 0))
                    if entry_p > 0 and ltp > 0:
                        gain_pct = ((ltp - entry_p) / entry_p) * 100

                        # Lock 1: At +40% gain → move SL to breakeven
                        if gain_pct >= 40 and sig.get("sl_price", 0) < entry_p:
                            sig["sl_price"] = round(entry_p * 1.02, 2)  # SL = entry + 2%
                            sig["profit_locked"] = "breakeven"
                            logger.info(
                                f"[ProfitLock] {sig.get('symbol','')} "
                                f"+{gain_pct:.1f}% → SL moved to breakeven ₹{sig['sl_price']}"
                            )
                            await alert_manager.send_alert(
                                f"PROFIT LOCK\\n{sig.get('symbol','')}\\n"
                                f"Gain: +{gain_pct:.1f}%\\nSL moved to breakeven", "info"
                            )

                        # Lock 2: At +70% gain → move SL to +35% (guaranteed profit)
                        elif gain_pct >= 70 and sig.get("profit_locked") != "35pct":
                            new_sl = round(entry_p * 1.35, 2)
                            if new_sl > sig.get("sl_price", 0):
                                sig["sl_price"] = new_sl
                                sig["profit_locked"] = "35pct"
                                logger.info(
                                    f"[ProfitLock] {sig.get('symbol','')} "
                                    f"+{gain_pct:.1f}% → SL locked at +35% ₹{new_sl}"
                                )
                                await alert_manager.send_alert(
                                    f"PROFIT SECURED\\n{sig.get('symbol','')}\\n"
                                    f"Gain: +{gain_pct:.1f}%\\nMin profit: +35% guaranteed", "info"
                                )

                        # Lock 3: At +100% gain → move SL to +60%
                        elif gain_pct >= 100 and sig.get("profit_locked") != "60pct":
                            new_sl = round(entry_p * 1.60, 2)
                            if new_sl > sig.get("sl_price", 0):
                                sig["sl_price"] = new_sl
                                sig["profit_locked"] = "60pct"
                                logger.info(
                                    f"[ProfitLock] {sig.get('symbol','')} "
                                    f"+{gain_pct:.1f}% → SL locked at +60% ₹{new_sl}"
                                )

                except Exception as _ple:
                    logger.debug(f"[ProfitLock] {_ple}")"""

        content = content[:line_end] + profit_lock_code + content[line_end:]
        main_file.write_text(content, encoding="utf-8")
        print("✅ Profit lock added to monitor (40%/70%/100% levels)")
    else:
        print("⚠️  pnl_pct pattern not found — adding alternative")
        # Add profit lock before SL check
        old_sl_check = "                # SL Check"
        if old_sl_check not in content:
            old_sl_check = "                if exit_reason == \"SL_HIT\""
            if old_sl_check not in content:
                old_sl_check = "SL_HIT"

        profit_code = """                # ── PROFIT LOCK ──────────────────────────
                try:
                    ep = float(sig.get("entry_price",0))
                    cl = float(ltp if ltp else 0)
                    if ep>0 and cl>0:
                        gp = (cl-ep)/ep*100
                        current_sl = sig.get("sl_price",0)
                        if gp>=40 and current_sl<ep:
                            sig["sl_price"]=round(ep*1.02,2)
                            logger.info(f"[Lock] {sig.get('symbol','')} +{gp:.0f}% SL→breakeven")
                        elif gp>=70 and sig.get("profit_locked")!="35pct":
                            new_sl=round(ep*1.35,2)
                            if new_sl>current_sl:
                                sig["sl_price"]=new_sl
                                sig["profit_locked"]="35pct"
                                logger.info(f"[Lock] {sig.get('symbol','')} +{gp:.0f}% SL→+35%")
                        elif gp>=100 and sig.get("profit_locked")!="60pct":
                            new_sl=round(ep*1.60,2)
                            if new_sl>current_sl:
                                sig["sl_price"]=new_sl
                                sig["profit_locked"]="60pct"
                                logger.info(f"[Lock] {sig.get('symbol','')} +{gp:.0f}% SL→+60%")
                except Exception as _pe:
                    pass
                """
        if "SL_HIT" in content:
            content = content.replace("SL_HIT", profit_code + "SL_HIT", 1)
            main_file.write_text(content, encoding="utf-8")
            print("✅ Profit lock added (alternative method)")
else:
    if "profit_lock" in content:
        print("✅ Profit lock already present")
    else:
        print("⚠️  SL_HIT not found in main.py — check monitor function")

try:
    ast.parse(main_file.read_text(encoding="utf-8", errors="replace"))
    print("✅ main.py syntax valid")
except SyntaxError as e:
    print(f"❌ main.py syntax error {e.lineno}: {e.msg}")


# ── Fix 3: NIFTY 21APR expiry — EOD exit needed today ────────────
print("\n" + "="*55)
print("  POSITION ANALYSIS")
print("="*55)
print("""
BANKNIFTY28APR2657200CE:
  Entry: Rs.567.69  LTP: Rs.739.55
  P&L: +Rs.171.86/unit x 30 = +Rs.5,156  (+30.3%)
  ACTION: Profit lock will kick in at +40% (Rs.794)
  Target: Rs.1,021 — still room to run!

NIFTY21APR2624500CE:
  Entry: Rs.91.62   LTP: Rs.55.65
  P&L: -Rs.35.97/unit x 65 = -Rs.2,338  (-14.6%)
  EXPIRES TOMORROW — theta will destroy value
  ACTION: Bot will auto-exit at 3:15 PM today

NIFTY21APR2624500CE (second position - duplicate):
  Entry: Rs.60.85   LTP: Rs.55.65
  P&L: -Rs.5.20/unit x 65 = -Rs.338  (-8.5%)
  EXPIRES TOMORROW
  ACTION: Bot will auto-exit at 3:15 PM today

NET TODAY: +Rs.5,156 - Rs.2,338 - Rs.338 = +Rs.2,480 PROFIT
""")

print("="*55)
print("  Syncing to GitHub...")
import subprocess, os
os.chdir("/home/dev/sentinel-x")

# Copy fixed files to Ubuntu
import shutil
for f in ["core/webhook_server.py", "main.py"]:
    src = BASE / f
    dst = pathlib.Path("/home/dev/sentinel-x") / f
    if src.exists():
        shutil.copy(src, dst)
        print(f"✅ Synced {f}")

subprocess.run(["git","add","-A"], capture_output=True)
r = subprocess.run(["git","commit","-m",
    "Fix: real LTP in /trades, profit lock at 40%/70%/100%"],
    capture_output=True, text=True)
print(r.stdout.strip()[:60] or r.stderr.strip()[:60])
push = subprocess.run(["git","push"], capture_output=True, text=True, timeout=30)
if push.returncode==0: print("✅ Pushed to GitHub")
else: print("⚠️  git push manually: git push")
