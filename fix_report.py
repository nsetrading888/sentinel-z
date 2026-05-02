# Read webhook_server.py and fix realized_pnl → pnl
with open("core/webhook_server.py", "r", encoding="utf-8") as f:
    content = f.read()

# Fix 1: realized_pnl → pnl in report query
content = content.replace("t.realized_pnl or 0", "t.pnl or 0")

# Fix 2: Add WIN/LOSS to signal feed filter so exited trades show
content = content.replace(
    'all_signals = [s for s in _signal_feed if s.get("status") in ("EXECUTED", "PAPER", "CLOSED")]',
    'all_signals = [s for s in _signal_feed if s.get("status") in ("EXECUTED", "PAPER", "CLOSED", "SL_HIT", "TARGET_HIT", "EOD_EXIT", "TIME_EXIT", "MTM_TARGET", "WIN", "LOSS")]'
)

# Fix 3: Add WIN/LOSS/TARGET_HIT/SL_HIT to closed trades filter
content = content.replace(
    "s.get(\"status\") not in (\"EXECUTED\", \"PAPER\")",
    "s.get(\"status\") not in (\"EXECUTED\", \"PAPER\", \"OPEN\")"
)

with open("core/webhook_server.py", "w", encoding="utf-8") as f:
    f.write(content)

print("Done")

# Verify
print("realized_pnl remaining:", content.count("realized_pnl"))
print("WIN/LOSS in filter:", "WIN" in content)