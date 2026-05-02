"""
Precise fix for gui/dashboard.html trade log.
python fix_dashboard3.py
"""

with open("gui/dashboard.html", "r", encoding="utf-8") as f:
    content = f.read()

fixes = 0

# ── Fix 1: rfTrades reads /reports/summary for history ───────────────────
# Original calls apig('/trades') and reads d.history (empty)
# New version also calls /reports/summary and uses trade_log for history

old_rftrades = """function rfTrades(){
  apig('/trades').then(function(d){
    var open = d.open||[];
    var hist = d.history||[];"""

new_rftrades = """function rfTrades(){
  apig('/trades').then(function(d){
    var open = d.open||[];
    // trade_log comes from /reports/summary which reads from DB
    apig('/reports/summary').then(function(rep){
      cachedHistory = (rep.trade_log||[]);
      renderReport(cachedHistory);
      updateReportStats(rep);
    }).catch(function(){});
    var hist = d.history||[];"""

if old_rftrades in content:
    content = content.replace(old_rftrades, new_rftrades, 1)
    fixes += 1
    print("✅ Fix 1: rfTrades now fetches /reports/summary for history")
else:
    # Try alternate spacing
    import re
    # Find the function and patch it differently
    pattern = r"function rfTrades\(\)\{[^}]*apig\('/trades'\)\.then\(function\(d\)\{"
    match = re.search(pattern, content)
    if match:
        print(f"Found rfTrades at index {match.start()} with different spacing")
        print(f"Snippet: {content[match.start():match.start()+200]}")
    else:
        print("⚠️  Fix 1: Could not find rfTrades pattern — check spacing")

# ── Fix 2: find renderReport / report rendering and wire to summary ────────
# Look for where reports tab calls something
report_patterns = [
    "renderReport",
    "rfReport",
    "loadReport",
    "reportData",
    "apig('/reports",
]
print("\nReport rendering patterns found:")
import re
for pat in report_patterns:
    for m in re.finditer(re.escape(pat), content):
        print(f"  '{pat}' at {m.start()}: ...{content[m.start():m.start()+120]}...")

# ── Fix 3: Find where report tab click / render happens ───────────────────
# Patch it to use /reports/summary and map fields correctly
old_report_fetch = "apig('/reports/summary').then(function(d){"
if old_report_fetch in content:
    print(f"\n✅ /reports/summary already called in dashboard")
    # Check what fields it uses
    idx = content.find(old_report_fetch)
    print(f"Context: {content[idx:idx+500]}")
else:
    print("\n⚠️  /reports/summary not called anywhere in dashboard")
    # Find the tab switching or report loading logic
    tab_idx = content.find("'reports'")
    if tab_idx == -1:
        tab_idx = content.find('"reports"')
    if tab_idx > -1:
        print(f"Reports tab reference: {content[max(0,tab_idx-50):tab_idx+300]}")

# ── Fix 4: updateReportStats function ─────────────────────────────────────
# Check if it exists and what fields it expects
stats_idx = content.find("updateReportStats")
if stats_idx > -1:
    print(f"\nupdateReportStats: {content[stats_idx:stats_idx+400]}")
else:
    print("\n⚠️  updateReportStats not found — need to inject it")

if fixes > 0:
    with open("gui/dashboard.html", "w", encoding="utf-8") as f:
        f.write(content)
    print(f"\n✅ Saved {fixes} fix(es) to dashboard.html")

print("\nDone — paste full output to get precise fix")
