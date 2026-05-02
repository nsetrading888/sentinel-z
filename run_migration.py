import sqlite3

conn = sqlite3.connect("data/db/sentinel.db")
cursor = conn.cursor()

# Show existing tables and columns first
print("=== Tables in sentinel.db ===")
cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
tables = cursor.fetchall()
for t in tables:
    print(f"\nTable: {t[0]}")
    cursor.execute(f"PRAGMA table_info({t[0]})")
    cols = cursor.fetchall()
    for col in cols:
        print(f"  {col[1]} ({col[2]})")

# Add missing columns to whichever table holds positions
migrations = [
    "ALTER TABLE positions ADD COLUMN exit_time TEXT",
    "ALTER TABLE positions ADD COLUMN exit_price REAL",
    "ALTER TABLE positions ADD COLUMN pnl REAL",
]

print("\n=== Running migrations ===")
for sql in migrations:
    try:
        cursor.execute(sql)
        print(f"OK: {sql}")
    except sqlite3.OperationalError as e:
        print(f"Skip: {e}")

conn.commit()
conn.close()
print("\nDone.")