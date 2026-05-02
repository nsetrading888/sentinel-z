import sqlite3

conn = sqlite3.connect("data/db/sentinel.db")
cursor = conn.cursor()

# Fix the WIN trade to use correct TradeStatus enum value
cursor.execute("""
    UPDATE trades 
    SET status = 'TARGET_HIT',
        exit_reason = 'TARGET_HIT'
    WHERE symbol = 'BANKNIFTY26MAY2656100PE' 
    AND status = 'WIN'
""")
print(f"Fixed {cursor.rowcount} trade(s)")

cursor.execute("SELECT symbol, entry_price, exit_price, pnl, status, exit_reason FROM trades")
for r in cursor.fetchall():
    print(r)

conn.commit()
conn.close()