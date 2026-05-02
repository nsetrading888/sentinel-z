"""
Fix gui/dashboard.html to render trade log from /reports/summary instead of /trades
python fix_dashboard2.py
"""

with open("gui/dashboard.html", "r", encoding="utf-8") as f:
    content = f.read()

print(f"Dashboard size: {len(content)} chars")

# Find all fetch calls
import re
fetches = re.findall(r"fetch\(['\"`][^'\"`)]+['\"`]\)", content)
print("\nAll fetch() calls found:")
for f in fetches:
    print(f"  {f}")

# Find trade log rendering code
keywords = ["trade_log", "tradeLog", "trade-log", "TRADE LOG",
            "history", "No trades", "no trades", "/trades"]
print("\nKeyword locations:")
for kw in keywords:
    idx = content.find(kw)
    if idx > -1:
        print(f"\n  '{kw}' at index {idx}:")
        print(f"  ...{content[max(0,idx-100):idx+150]}...")

# Fix 1: replace /trades fetch with /reports/summary in the reports section
fixes = 0

# Common patterns to fix
old_patterns = [
    ("fetch('/trades')", "fetch('/reports/summary')"),
    ('fetch("/trades")', 'fetch("/reports/summary")'),
    ("fetch(`/trades`)", "fetch(`/reports/summary`)"),
]

for old, new in old_patterns:
    if old in content:
        content = content.replace(old, new)
        fixes += 1
        print(f"\n✅ Fixed: {old} → {new}")

# Fix 2: if trade log table reads from 'history' key, change to 'trade_log'
old_history = [
    ("data.history", "data.trade_log"),
    ("res.history", "res.trade_log"),
    (".history.forEach", ".trade_log.forEach"),
    (".history.map", ".trade_log.map"),
    ("data.open_trades", "[]"),
]
for old, new in old_history:
    if old in content:
        content = content.replace(old, new)
        fixes += 1
        print(f"✅ Fixed: {old} → {new}")

# Fix 3: map old field names to new ones from /reports/summary
field_fixes = [
    ("trade.entry", "trade.entry_rs"),
    ("trade.exit",  "trade.exit_rs"),
    ("trade.pnl",   "trade.pnl_rs"),
    (".entry_price", ".entry_rs"),
    (".exit_price",  ".exit_rs"),
]
for old, new in field_fixes:
    if old in content:
        content = content.replace(old, new)
        fixes += 1
        print(f"✅ Fixed field: {old} → {new}")

print(f"\nTotal fixes applied: {fixes}")

if fixes > 0:
    with open("gui/dashboard.html", "w", encoding="utf-8") as f:
        f.write(content)
    print("✅ dashboard.html saved")
else:
    print("\n⚠️  No automatic fixes applied.")
    print("The dashboard may use a different pattern.")
    print("Check the fetch calls above and share them.")
