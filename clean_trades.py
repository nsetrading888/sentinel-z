import sqlite3

conn = sqlite3.connect("data/db/sentinel.db")
cursor = conn.cursor()

# Delete the 5 false loss trades (all from bug period, same exit time)
cursor.execute("""
    DELETE FROM trades 
    WHERE symbol = 'BANKNIFTY26MAY2655400PE' 
    AND status = 'LOSS'
""")
print(f"Deleted {cursor.rowcount} false trades")

# Verify what remains
cursor.execute("SELECT symbol, entry_price, exit_price, pnl, status, created_at FROM trades")
for r in cursor.fetchall():
    print(r)

conn.commit()
conn.close()