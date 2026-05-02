"""
Sentinel-X :: EOD Report Generator
Run after market close to get a full summary of the day's trades.
Usage: python eod_report.py
"""
import json
import pathlib
from datetime import datetime
import pytz

IST = pytz.timezone("Asia/Kolkata")
TODAY = datetime.now(IST).strftime("%Y-%m-%d")

# ── Load signal feed ──────────────────────────────────────────────────────
sig_file = pathlib.Path("data/signal_feed.json")
if not sig_file.exists():
    print("No signal_feed.json found. No trades today.")
    exit()

signals = json.loads(sig_file.read_text(encoding="utf-8"))
today_trades = [s for s in signals if s.get("date") == TODAY]

if not today_trades:
    print(f"No trades found for {TODAY}.")
    exit()

# ── Calculate summary ─────────────────────────────────────────────────────
total_trades  = len(today_trades)
wins          = [t for t in today_trades if t.get("result") == "WIN"]
losses        = [t for t in today_trades if t.get("result") == "LOSS"]
open_trades   = [t for t in today_trades if t.get("status") in ("EXECUTED","PAPER","OPEN")]
total_pnl     = sum(float(t.get("pnl", 0)) for t in today_trades)
win_pnl       = sum(float(t.get("pnl", 0)) for t in wins)
loss_pnl      = sum(float(t.get("pnl", 0)) for t in losses)
win_rate      = (len(wins) / total_trades * 100) if total_trades > 0 else 0

LOT_SIZES = {
    "NIFTY": 65, "BANKNIFTY": 30, "FINNIFTY": 60,
    "MIDCPNIFTY": 120, "SENSEX": 20, "NIFTYNXT50": 25
}

# ── Print Report ──────────────────────────────────────────────────────────
print()
print("=" * 65)
print(f"  SENTINEL-X EOD REPORT — {TODAY}")
print("=" * 65)

print(f"""
  Total Trades : {total_trades}
  Wins         : {len(wins)}
  Losses       : {len(losses)}
  Open         : {len(open_trades)}
  Win Rate     : {win_rate:.1f}%
  Total P&L    : {'+'if total_pnl>=0 else ''}₹{total_pnl:,.0f}
  Win P&L      : +₹{win_pnl:,.0f}
  Loss P&L     : ₹{loss_pnl:,.0f}
""")

print("-" * 65)
print(f"  {'#':<3} {'SYMBOL':<30} {'ENTRY':>7} {'EXIT':>7} {'P&L':>9} {'STATUS':<12} {'EXIT REASON'}")
print("-" * 65)

for i, t in enumerate(today_trades, 1):
    sym        = t.get("symbol", "")[:28]
    entry      = float(t.get("entry_price", 0))
    exit_price = float(t.get("exit_price", 0))
    pnl        = float(t.get("pnl", 0))
    status     = t.get("status", "")[:10]
    reason     = t.get("exit_reason", t.get("status", "OPEN"))
    pnl_str    = f"{'+'if pnl>=0 else ''}₹{pnl:,.0f}"

    print(f"  {i:<3} {sym:<30} {entry:>7.1f} {exit_price:>7.1f} {pnl_str:>9} {status:<12} {reason}")

print("-" * 65)
print(f"  {'TOTAL P&L':>51} {'+'if total_pnl>=0 else ''}₹{total_pnl:,.0f}")
print("=" * 65)

# ── Strategy Breakdown ────────────────────────────────────────────────────
print("\n  STRATEGY BREAKDOWN")
print("  " + "-" * 45)
strategies = {}
for t in today_trades:
    strat = t.get("strategy", t.get("strategy_name", "unknown"))
    if strat not in strategies:
        strategies[strat] = {"trades": 0, "wins": 0, "pnl": 0}
    strategies[strat]["trades"] += 1
    if t.get("result") == "WIN":
        strategies[strat]["wins"] += 1
    strategies[strat]["pnl"] += float(t.get("pnl", 0))

for strat, data in strategies.items():
    wr = data["wins"] / data["trades"] * 100 if data["trades"] > 0 else 0
    pnl = data["pnl"]
    print(f"  {strat:<35} Trades={data['trades']} WR={wr:.0f}% P&L={'+'if pnl>=0 else ''}₹{pnl:,.0f}")

# ── Trailing SL Activity ──────────────────────────────────────────────────
locked = [t for t in today_trades if t.get("profit_locked")]
if locked:
    print(f"\n  TRAILING SL LOCKS TRIGGERED: {len(locked)}")
    print("  " + "-" * 45)
    for t in locked:
        print(f"  {t.get('symbol',''):<30} Lock={t.get('profit_locked','')}")

# ── Open Positions Warning ────────────────────────────────────────────────
if open_trades:
    print(f"\n  ⚠ WARNING: {len(open_trades)} POSITION(S) STILL OPEN")
    print("  " + "-" * 45)
    for t in open_trades:
        print(f"  {t.get('symbol',''):<30} Entry=₹{float(t.get('entry_price',0)):.2f} SL=₹{float(t.get('sl_price',0)):.2f}")

print()

# ── Send to Telegram ──────────────────────────────────────────────────────
try:
    import sys
    sys.path.insert(0, ".")
    from config.settings import settings
    import requests

    emoji = "✅" if total_pnl >= 0 else "❌"
    msg = (
        f"{emoji} SENTINEL-X EOD REPORT — {TODAY}\n"
        f"{'='*30}\n"
        f"Trades: {total_trades} | Wins: {len(wins)} | Losses: {len(losses)}\n"
        f"Win Rate: {win_rate:.1f}%\n"
        f"Total P&L: {'+'if total_pnl>=0 else ''}₹{total_pnl:,.0f}\n"
        f"{'='*30}\n"
    )
    for i, t in enumerate(today_trades, 1):
        sym    = t.get("symbol","")
        pnl    = float(t.get("pnl", 0))
        reason = t.get("exit_reason", t.get("status","OPEN"))
        msg   += f"{i}. {sym}\n   P&L: {'+'if pnl>=0 else ''}₹{pnl:,.0f} | {reason}\n"

    if open_trades:
        msg += f"\n⚠ {len(open_trades)} position(s) still open!"

    resp = requests.post(
        f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage",
        json={"chat_id": settings.telegram_chat_id, "text": msg},
        timeout=10
    )
    if resp.status_code == 200:
        print("  ✅ EOD report sent to Telegram!")
    else:
        print(f"  ⚠ Telegram send failed: {resp.text}")
except Exception as e:
    print(f"  ⚠ Telegram not sent: {e}")

print()
