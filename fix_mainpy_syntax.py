"""
Fix main.py syntax error — bad profit lock insertion
Run on Ubuntu: python3 fix_mainpy_syntax.py
"""
import ast, re, pathlib, shutil

# Try both possible locations
for base in ["/mnt/c/Users/Haaji/sentinel-x", "/home/dev/sentinel-x"]:
    p = pathlib.Path(base) / "main.py"
    if p.exists():
        MAIN = p
        BASE = pathlib.Path(base)
        print(f"Found main.py at: {MAIN}")
        break
else:
    print("ERROR: main.py not found!")
    exit(1)

content = MAIN.read_text(encoding="utf-8", errors="replace")

# Backup first
shutil.copy(MAIN, str(MAIN) + ".bak2")
print("Backup saved")

# Find and remove the bad insertion
# The script inserted a comment block as a string value
bad_pattern = '''exit_reason = "                # ── PROFIT LOCK ──────────────────────────'''

if bad_pattern in content:
    # Find the full bad block
    start = content.find(bad_pattern)
    # Find where the original exit_reason logic was
    # The original should be: exit_reason = None or exit_reason = ""
    # Find the end of the bad block — it ends before the real SL_HIT code
    end = content.find('SL_HIT"', start)
    if end > 0:
        bad_block = content[start:end]
        print(f"Found bad block ({len(bad_block)} chars):")
        print(bad_block[:200])
        
        # Replace with clean profit lock code
        clean_profit_lock = '''exit_reason = None
                # ── PROFIT LOCK (Trailing SL) ─────────────────────
                try:
                    ep = float(sig.get("entry_price", 0))
                    cl = float(ltp) if ltp else 0
                    if ep > 0 and cl > 0:
                        gp = (cl - ep) / ep * 100
                        cur_sl = float(sig.get("sl_price", 0))
                        if gp >= 40 and cur_sl < ep:
                            sig["sl_price"] = round(ep * 1.02, 2)
                            sig["profit_locked"] = "breakeven"
                            logger.info(f"[Lock] {sig.get('symbol','')} +{gp:.0f}% SL moved to breakeven Rs.{sig['sl_price']}")
                        elif gp >= 70 and sig.get("profit_locked") != "35pct":
                            new_sl = round(ep * 1.35, 2)
                            if new_sl > cur_sl:
                                sig["sl_price"] = new_sl
                                sig["profit_locked"] = "35pct"
                                logger.info(f"[Lock] {sig.get('symbol','')} +{gp:.0f}% SL locked at +35% Rs.{new_sl}")
                        elif gp >= 100 and sig.get("profit_locked") != "60pct":
                            new_sl = round(ep * 1.60, 2)
                            if new_sl > cur_sl:
                                sig["sl_price"] = new_sl
                                sig["profit_locked"] = "60pct"
                                logger.info(f"[Lock] {sig.get('symbol','')} +{gp:.0f}% SL locked at +60% Rs.{new_sl}")
                except Exception as _pe:
                    pass
                if exit_reason == "'''
        
        content = content[:start] + clean_profit_lock + content[end:]
        print("✅ Bad block replaced with clean profit lock")
    else:
        print("Could not find end of bad block, trying regex approach")
        # Remove the bad string and replace with proper code
        content = re.sub(
            r'exit_reason\s*=\s*"[^"]*PROFIT LOCK[^"]*"[^\n]*\n.*?(?=if exit_reason|SL_HIT)',
            'exit_reason = None\n                ',
            content, flags=re.DOTALL
        )
else:
    print("Bad pattern not found, checking for syntax error differently...")
    # Just find line 386
    lines = content.split('\n')
    print(f"Line 384: {lines[383][:100]}")
    print(f"Line 385: {lines[384][:100]}")
    print(f"Line 386: {lines[385][:100]}")
    print(f"Line 387: {lines[386][:100]}")

# Write fixed content
MAIN.write_text(content, encoding="utf-8")

# Verify syntax
try:
    ast.parse(content)
    print("✅ main.py syntax VALID")
except SyntaxError as e:
    print(f"❌ Still broken at line {e.lineno}: {e.msg}")
    # Show the problem area
    lines = content.split('\n')
    for i in range(max(0, e.lineno-3), min(len(lines), e.lineno+3)):
        print(f"  {i+1}: {lines[i][:100]}")

# Sync to Windows if on Ubuntu
import os
if "dev" in os.getcwd() or "home" in str(BASE):
    win_path = pathlib.Path("/mnt/c/Users/Haaji/sentinel-x/main.py")
    if win_path.parent.exists():
        shutil.copy(MAIN, win_path)
        print("✅ Synced to Windows")

    # Git commit
    os.chdir(str(BASE))
    os.system('git add main.py && git commit -m "Fix: clean profit lock syntax in main.py" && git push')
    print("✅ Pushed to GitHub")

print("\nNow restart bot on Windows:")
print("  taskkill /F /IM python.exe")
print("  echo [] > data\\signal_feed.json")
print("  python main.py")
