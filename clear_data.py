import json, os, pathlib

print("Clearing all mock/paper trade data...")

data_dir = pathlib.Path("data")
data_dir.mkdir(exist_ok=True)

# Files to completely empty
clear_files = [
    "signal_feed.json",
    "trades.json",
    "positions.json",
    "pnl.json",
    "daily_pnl.json",
    "reports.json",
    "equity_curve.json",
    "open_positions.json",
    "closed_trades.json",
    "trade_history.json",
    "performance.json",
]

for fname in clear_files:
    fp = data_dir / fname
    if fp.exists():
        try:
            content = json.loads(fp.read_text(encoding="utf-8"))
            empty = "[]" if isinstance(content, list) else "{}"
        except:
            empty = "[]"
        fp.write_text(empty, encoding="utf-8")
        print(f"  Cleared: {fname}")
    else:
        fp.write_text("[]", encoding="utf-8")
        print(f"  Created empty: {fname}")

print("\nAll mock data cleared!")
print("Now run: python fix_options_live.py")
print("Then run: python main.py")
print("Then refresh dashboard: Ctrl+Shift+R")
