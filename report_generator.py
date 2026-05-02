"""
Sentinel-X Report Generator
Usage:
  python report_generator.py day
  python report_generator.py week
  python report_generator.py month
  python report_generator.py day 2026-04-21
  python report_generator.py csv day
"""
import sys, json, pathlib
from datetime import datetime
import pytz

IST = pytz.timezone("Asia/Kolkata")
sys.path.insert(0, ".")
import trade_logger as tl

def calc_stats(trades):
    closed = [t for t in trades if t.get("pnl") is not None]
    open_t = [t for t in trades if t.get("status") == "OPEN"]
    wins   = [t for t in closed if t.get("pnl",0) > 0]
    losses = [t for t in closed if t.get("pnl",0) <= 0]
    total  = sum(t["pnl"] for t in closed)
    wr     = round(len(wins)/len(closed)*100,1) if closed else 0
    avg_w  = round(sum(t["pnl"] for t in wins)/len(wins),2) if wins else 0
    avg_l  = round(sum(t["pnl"] for t in losses)/len(losses),2) if losses else 0
    return {
        "total":len(trades),"closed":len(closed),"open":len(open_t),
        "wins":len(wins),"losses":len(losses),"win_rate":wr,
        "total_pnl":round(total,2),"avg_win":avg_w,"avg_loss":avg_l,
        "best":round(max((t["pnl"] for t in closed),default=0),2),
        "worst":round(min((t["pnl"] for t in closed),default=0),2),
    }

def print_report(period, ref_str=None, do_csv=False):
    from datetime import datetime
    ref = datetime.strptime(ref_str,"%Y-%m-%d").replace(tzinfo=IST) if ref_str else datetime.now(IST)
    trades = tl.get_trades(period, ref)
    
    if period=="day":   label = ref.strftime("%Y-%m-%d")
    elif period=="week": label = f"{ref.year}-W{ref.isocalendar()[1]:02d}"
    else:               label = ref.strftime("%Y-%m")

    W = 70
    print("="*W)
    print(f"  SENTINEL-X [{period.upper()}] REPORT  —  {label}")
    print(f"  Generated: {datetime.now(IST).strftime('%d %b %Y %H:%M:%S IST')}")
    print("="*W)

    if not trades:
        print("  No trades found for this period.")
        print("="*W); return

    s = calc_stats(trades)
    sign = "+" if s["total_pnl"] >= 0 else ""
    print(f"""
  SUMMARY
  {"Total Trades":<24} {s["total"]:>6}
  {"Closed":<24} {s["closed"]:>6}
  {"Open":<24} {s["open"]:>6}
  {"Wins":<24} {s["wins"]:>6}  ({s["win_rate"]}%)
  {"Losses":<24} {s["losses"]:>6}
  {"-"*34}
  {"Net P&L":<24} {sign}Rs.{abs(s["total_pnl"]):>10,.2f}
  {"Avg Win":<24} Rs.{s["avg_win"]:>10,.2f}
  {"Avg Loss":<24} Rs.{s["avg_loss"]:>10,.2f}
  {"Best Trade":<24} Rs.{s["best"]:>10,.2f}
  {"Worst Trade":<24} Rs.{s["worst"]:>10,.2f}""")

    # Daily breakdown for week/month
    if period in ("week","month"):
        print(f"\n  DAILY BREAKDOWN")
        print(f"  {'Date':<12} {'Trades':>6} {'W':>4} {'L':>4} {'P&L':>14}")
        print(f"  {'-'*44}")
        days = {}
        for t in trades:
            d = t.get("date","?")
            if d not in days: days[d] = []
            days[d].append(t)
        for d in sorted(days):
            ds = calc_stats(days[d])
            sg = "+" if ds["total_pnl"]>=0 else ""
            print(f"  {d:<12} {ds['total']:>6} {ds['wins']:>4} {ds['losses']:>4}  {sg}Rs.{abs(ds['total_pnl']):>9,.2f}")

    print(f"\n  TRADE LOG")
    print(f"  {'#':<3} {'Date':<12} {'In':<8} {'Out':<8} {'Symbol':<28} {'Entry':>7} {'Exit':>7} {'P&L':>10}  {'Result':<7} {'Reason'}")
    print(f"  {'-'*W}")
    for i,t in enumerate(sorted(trades, key=lambda x: x.get("date","")+x.get("entry_time","")),1):
        pnl  = t.get("pnl") or 0
        sg   = "+" if pnl>=0 else "-"
        res  = t.get("status","OPEN")
        xr   = t.get("exit_reason","—")
        ep   = t.get("entry_price",0)
        xp   = t.get("exit_price") or 0
        sym  = t.get("symbol","")[:26]
        print(f"  {i:<3} {t.get('date',''):<12} {t.get('entry_time',''):<8} {t.get('exit_time','') or '—':<8} {sym:<28} {ep:>7.2f} {xp:>7.2f} {sg}Rs.{abs(pnl):>7,.0f}  {res:<7} {xr}")
        if t.get("sl_adjustments"):
            for adj in t["sl_adjustments"]:
                print(f"       {'':12} SL adjusted {adj['time']}: Rs.{adj['old_sl']:.2f} -> Rs.{adj['new_sl']:.2f}")
        if t.get("reason"):
            print(f"       Signal: {t['reason'][:80]}")
        print()

    print("="*W)

    if do_csv:
        fname = f"SentinelX_{period}_{label}.csv"
        with open(fname,"w",encoding="utf-8") as f:
            f.write("Date,Entry,Exit,Symbol,Type,Side,Lots,Lot Sz,Entry Px,Exit Px,P&L,P&L%,Result,Exit Reason,SL,Target,Strategy,Confidence,Signal Reason\n")
            for t in trades:
                r = (t.get("reason","")).replace(",",";")
                f.write(",".join([
                    t.get("date",""), t.get("entry_time",""), t.get("exit_time","") or "",
                    t.get("symbol",""), t.get("option_type",""), t.get("side",""),
                    str(t.get("lots",1)), str(t.get("lot_size",65)),
                    str(t.get("entry_price",0)), str(t.get("exit_price") or ""),
                    str(t.get("pnl") or ""), str(t.get("pnl_pct") or ""),
                    t.get("status",""), t.get("exit_reason","") or "",
                    str(t.get("sl_price",0)), str(t.get("target_price",0)),
                    t.get("strategy",""), str(t.get("confidence",0)), r
                ]) + "\n")
        print(f"  CSV saved: {fname}")

if __name__ == "__main__":
    args   = sys.argv[1:]
    do_csv = "csv" in args
    args   = [a for a in args if a != "csv"]
    period = args[0] if args else "day"
    ref    = args[1] if len(args) > 1 else None
    print_report(period, ref, do_csv)
