"""
Reruns backtest with optimised 2-year parameters on saved CSV.
No re-download needed.
Run: python rerun_optimised.py
"""
import sys, os, math
import numpy as np
import pandas as pd
from datetime import datetime

# ── Import the backtest module ────────────────────────────────────────────
sys.path.insert(0, os.path.dirname(__file__))
import backtest_6yr_angel as b

# ── Override with 2-year optimised parameters ────────────────────────────
# Root cause analysis (2026-05-02):
# BANKNIFTY: LOCK at 15% was killing R:R — lock exits avg ₹500 vs SL avg ₹1914
#            Fix: raise lock to 40%, tighten SL to 25%, raise TP to 35%
# NIFTY:     380 trades in 380 days — signal too loose (ADX25 + 5/10 score)
#            Fix: ADX>=30, score 7/10, adjust TP/SL for volatile market

b.PARAMS["BANKNIFTY"] = {
    "tp_pct": 0.35,   "sl_pct": 0.25,   # TP 35%, SL 25%
    "adx_min": 18,    "score_min": 4,
    "lock1": 0.40,    "lock1_sl": 1.25,  # lock only at +40% gain
    "lock2": 0.60,    "lock2_sl": 1.40,
}
b.PARAMS["NIFTY"] = {
    "tp_pct": 0.22,   "sl_pct": 0.15,   # TP 22%, SL 15%
    "adx_min": 30,    "score_min": 7,    # stricter: ADX30 + 7/10 conditions
    "lock1": 0.35,    "lock1_sl": 1.15,
    "lock2": 0.55,    "lock2_sl": 1.30,
}

print("="*68)
print("  SENTINEL-Z — RERUN WITH OPTIMISED 2-YEAR PARAMETERS")
print("  Using saved CSV data (no re-download)")
print("="*68)
print()
print("  BANKNIFTY: TP=35% SL=25% ADX>=18 LOCK@40% (was TP28/SL35/LOCK@15%)")
print("  NIFTY    : TP=22% SL=15% ADX>=30 Score7/10 (was TP15/SL18/ADX25/Score5)")
print()

all_results = {}
for sym in ["BANKNIFTY", "NIFTY"]:
    print(f"\n{'='*68}")
    print(f"  Processing {sym} ...")

    # Load saved CSV
    df = b.load_csv(sym, "FIVE_MINUTE")

    # Add indicators
    print(f"[Indicators] Computing for {len(df)} bars ...")
    df5 = b.add_indicators(df)
    print(f"[Indicators] Done — {len(df5)} clean bars")

    # Try yfinance for real VIX first
    vix_df = pd.DataFrame()
    try:
        import yfinance as yf
        from datetime import timedelta
        end = datetime.now()
        start = end - timedelta(days=800)
        vdf = yf.download("^INDIAVIX", start=start.strftime("%Y-%m-%d"),
                          end=end.strftime("%Y-%m-%d"),
                          interval="1d", progress=False, auto_adjust=True)
        if not vdf.empty:
            if isinstance(vdf.columns, pd.MultiIndex):
                vdf.columns = [c[0].lower() for c in vdf.columns]
            else:
                vdf.columns = [str(c).lower() for c in vdf.columns]
            vdf = vdf[["close"]].copy()
            vdf.index = pd.to_datetime(vdf.index)
            vdf["date"] = vdf.index.date
            vdf = vdf.groupby("date")["close"].mean().reset_index()
            vdf.columns = ["date","vix"]
            vix_df = vdf
            print(f"[VIX] yfinance: {len(vix_df)} days | "
                  f"{vix_df['vix'].min():.1f}–{vix_df['vix'].max():.1f} ✅")
        else:
            print("[VIX] yfinance empty — using fixed 16.5")
    except Exception as e:
        print(f"[VIX] yfinance error ({e}) — using fixed 16.5")

    # Run backtest
    result = b.run_backtest(df5, sym, 100000, vix_df, 16.5)
    m = b.calc_metrics(result)

    if "error" in m:
        print(f"[ERROR] {m['error']}")
        continue

    b.print_report(sym, m, result)
    all_results[sym] = (m, result)

# ── Combined summary ──────────────────────────────────────────────────────
if len(all_results) == 2:
    print(f"\n{'='*68}")
    print("  COMBINED SUMMARY (OPTIMISED PARAMS)")
    print(f"{'='*68}")
    total_eq  = sum(r[0]["eq"] for r in all_results.values())
    total_net = total_eq - 200000
    avg_cagr  = sum(r[0]["cagr"] for r in all_results.values()) / 2
    print(f"  Total Capital : ₹200,000  (₹100,000 each)")
    print(f"  Total Equity  : ₹{total_eq:,.0f}")
    print(f"  Total Net P&L : ₹{total_net:+,.0f}")
    print(f"  Avg CAGR      : {avg_cagr:+.2f}%")
    for sym,(m,_) in all_results.items():
        icon = "✅" if m["cagr"] > 0 else "❌"
        print(f"  {sym:<12}: CAGR {m['cagr']:+.1f}% | WR {m['wr']}% | "
              f"PF {m['pf']} | DD {m['maxdd']}%  {icon}")
    print(f"\n  vs PREVIOUS (old params):")
    print(f"  BANKNIFTY was: CAGR +4.0%  | WR 72.5% | PF 1.03 | DD 39.6%")
    print(f"  NIFTY     was: CAGR -43.7% | WR 48.9% | PF 0.70 | DD 61.4%")
    print(f"{'='*68}")
