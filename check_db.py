import sqlite3

conn = sqlite3.connect("data/db/sentinel.db")
cursor = conn.cursor()

print("=== ALL TRADES ===")
cursor.execute("SELECT symbol, side, entry_price, exit_price, pnl, status, closed_at, created_at FROM trades ORDER BY created_at DESC LIMIT 20")
rows = cursor.fetchall()
if not rows:
    print("NO TRADES IN DB")
for r in rows:
    print(r)

print("\n=== TRADE COUNT BY STATUS ===")
cursor.execute("SELECT status, COUNT(*) FROM trades GROUP BY status")
for r in cursor.fetchall():
    print(r)

conn.close()