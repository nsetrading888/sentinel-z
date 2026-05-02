"""
Debug report — run this while bot is running to see exactly what's happening.
python debug_report.py
"""
import sqlite3
import requests
import json

print("=" * 60)
print("STEP 1: Direct DB check")
print("=" * 60)
try:
    conn = sqlite3.connect("data/db/sentinel.db")
    conn.row_factory = sqlite3.Row
    rows = conn.execute("""
        SELECT symbol, entry_price, exit_price, pnl, 
               status, exit_reason, created_at, closed_at, lots
        FROM trades ORDER BY created_at DESC LIMIT 10
    """).fetchall()
    print(f"Total trades in DB: {len(rows)}")
    for r in rows:
        print(f"  {dict(r)}")
    conn.close()
except Exception as e:
    print(f"DB error: {e}")

print()
print("=" * 60)
print("STEP 2: What does /reports/summary API return?")
print("=" * 60)
try:
    resp = requests.get("http://localhost:5000/reports/summary", timeout=5)
    print(f"Status code: {resp.status_code}")
    data = resp.json()
    print(f"total_trades: {data.get('total_trades')}")
    print(f"total_pnl: {data.get('total_pnl')}")
    print(f"wins: {data.get('wins')}")
    print(f"trade_log: {data.get('trade_log')}")
    print(f"daily: {data.get('daily')}")
    print(f"\nFull response:")
    print(json.dumps(data, indent=2))
except Exception as e:
    print(f"API error: {e}")

print()
print("=" * 60)
print("STEP 3: Check signal_feed.json")
print("=" * 60)
try:
    import pathlib
    sf = pathlib.Path("data/signal_feed.json")
    if sf.exists():
        content = json.loads(sf.read_text())
        print(f"Entries in signal_feed.json: {len(content)}")
        for s in content:
            print(f"  {s.get('symbol')} status={s.get('status')} pnl={s.get('pnl')}")
    else:
        print("signal_feed.json does not exist")
except Exception as e:
    print(f"Feed error: {e}")

print()
print("=" * 60)
print("STEP 4: Check what frontend JS calls")
print("=" * 60)
try:
    resp2 = requests.get("http://localhost:5000/trades", timeout=5)
    print(f"/trades status: {resp2.status_code}")
    d2 = resp2.json()
    print(f"open: {len(d2.get('open',[]))}")
    print(f"history: {len(d2.get('history',[]))}")
    if d2.get('history'):
        print(f"First history entry: {d2['history'][0]}")
except Exception as e:
    print(f"/trades error: {e}")
