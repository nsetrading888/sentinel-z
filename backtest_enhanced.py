"""
Sentinel-Z :: Enhanced Backtest — 10-Filter Regime-Aware Strategy
=================================================================
Targets replication of the 55-day CAGR (+111% BN / +62% NIFTY)
across the full 2-year dataset using regime detection filters.

NEW FILTERS vs basic backtest:
  1. Daily EMA21 trend gate     (blocks counter-trend trades)
  2. Weekly EMA10 trend gate    (blocks multi-week correction entries)
  3. ATR regime filter          (blocks election/crisis spike days)
  4. Consecutive loss breaker   (halts after 3 losses, waits 2 days)
  5. Gap day filter             (skips large gap-open days)
  6. VIX tighter range 13-22   (avoids expensive premiums)
  7. Entry window 9:20-9:55    (max time remaining, less theta)
  8. Donchian breakout confirm  (real momentum confirmation)
  9. Heikin Ashi trend filter   (noise-filtered candle direction)
  10. 3-day daily momentum      (avoids exhaustion entries)

Run: python backtest_enhanced.py
"""
from __future__ import annotations
import sys, os, math
from datetime import datetime, timedelta
from typing import Optional, Dict, List
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
import backtest_6yr_angel as b   # reuses data loading + BSM pricer

# ══════════════════════════════════════════════════════════════════════════
# ENHANCED PARAMETERS (regime-aware)
# ══════════════════════════════════════════════════════════════════════════
PARAMS = {
    "BANKNIFTY": {
        "tp_pct": 0.35, "sl_pct": 0.25, "adx_min": 18, "score_min": 4,
        "lock1": 0.40,  "lock1_sl": 1.25,
        "lock2": 0.60,  "lock2_sl": 1.40,
    },
    "NIFTY": {
        "tp_pct": 0.22, "sl_pct": 0.15, "adx_min": 28, "score_min": 6,
        "lock1": 0.35,  "lock1_sl": 1.15,
        "lock2": 0.55,  "lock2_sl": 1.30,
    },
}

# Filter controls — toggle to see individual impact
FILTERS = {
    "daily_ema_gate":      True,   # F1: daily EMA21 trend gate
    "weekly_ema_gate":     False,  # F2: too strict combined with F1 — removed
    "atr_regime":          True,   # F3: ATR spike filter
    "consec_loss_breaker": True,   # F4: circuit breaker after 3 losses
    "gap_day_filter":      True,   # F5: skip large gap days
    "vix_tight":           True,   # F6: VIX 13-22 only
    "early_entry_only":    True,   # F7: 9:20-9:55 window
    "donchian_confirm":    True,   # F8: breakout confirmation
    "heikin_ashi":         False,  # F9: too strict combined with F1 — removed
    "daily_momentum":      True,   # F10: 3-day daily close momentum
}

CAPITAL      = 100_000.0
RISK_PCT     = 0.015
MAX_LOTS     = 15
ENTRY_START  = (9, 20)
ENTRY_END    = (9, 55)    # F7: tighter window — 9:20-9:55 (was 10:30)
FORCE_EXIT   = (15,  0)
VIX_MIN      = 13.0       # F6: tighter (was 11)
VIX_MAX      = 22.0       # F6: tighter (was 25)
MAX_CONSEC_L = 3          # F4: pause after 3 consecutive losses
PAUSE_DAYS   = 2          # F4: pause duration
GAP_THRESHOLD= 0.012      # F5: 1.2% gap = skip day
ATR_SPIKE    = 1.8        # F3: 1.8× normal ATR = skip day


# ══════════════════════════════════════════════════════════════════════════
# HIGHER TIMEFRAME BUILDERS
# ══════════════════════════════════════════════════════════════════════════
def build_daily(df5: pd.DataFrame) -> pd.DataFrame:
    """Daily OHLCV from 5-min data — handles all Angel One timestamp formats."""
    raw = df5[["timestamp","open","high","low","close","volume"]].copy()

    # Parse timestamp robustly
    raw["timestamp"] = pd.to_datetime(raw["timestamp"], utc=False, errors="coerce")

    # Strip timezone completely — resample needs tz-naive index
    if raw["timestamp"].dt.tz is not None:
        try:
            raw["timestamp"] = raw["timestamp"].dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
        except Exception:
            raw["timestamp"] = raw["timestamp"].dt.tz_localize(None)

    # Filter to market hours only (09:00–16:00)
    raw = raw[(raw["timestamp"].dt.hour >= 9) & (raw["timestamp"].dt.hour <= 16)]
    raw = raw.set_index("timestamp").sort_index()

    # Verify we have data
    if len(raw) == 0:
        raise ValueError("build_daily: raw df empty after timestamp parse")

    dd = raw[["open","high","low","close","volume"]].resample("1D").agg(
        {"open":"first","high":"max","low":"min","close":"last","volume":"sum"})

    # Keep only days with real trading data (volume>0 and close not null)
    dd = dd[dd["close"].notna() & (dd["volume"] > 0)].copy()

    if len(dd) == 0:
        # Fallback: try without volume filter (some index data has volume=0)
        dd = raw[["open","high","low","close","volume"]].resample("1D").agg(
            {"open":"first","high":"max","low":"min","close":"last","volume":"sum"})
        dd = dd[dd["close"].notna()].copy()

    if len(dd) == 0:
        raise ValueError(f"build_daily: still empty after resample. "
                         f"Raw index sample: {raw.index[:3].tolist()}")

    cl = dd["close"].values.astype(float)
    hi = dd["high"].values.astype(float)
    lo = dd["low"].values.astype(float)
    n  = len(dd)

    def ema(arr, s):
        out=np.zeros(n); a=2/(s+1); out[0]=arr[0]
        for i in range(1,n): out[i]=a*arr[i]+(1-a)*out[i-1]
        return out

    dd["EMA21"] = ema(cl, 21)
    dd["EMA50"] = ema(cl, 50)

    # Daily ATR
    tr = np.zeros(n); tr[0] = hi[0]-lo[0]
    for i in range(1,n):
        tr[i] = max(hi[i]-lo[i], abs(hi[i]-cl[i-1]), abs(lo[i]-cl[i-1]))
    atr = np.zeros(n); atr[13] = tr[:14].mean()
    for i in range(14,n): atr[i] = (atr[i-1]*13+tr[i])/14
    dd["ATR"]    = atr
    dd["ATR_MA"] = pd.Series(atr, index=dd.index).rolling(20).mean()

    # 3-day momentum (count of up-closes in last 3 days)
    up = pd.Series((cl > np.roll(cl,1)).astype(int), index=dd.index)
    dd["UP3"] = up.rolling(3).sum()    # 0-3: higher = more bullish momentum
    dd["PREV_CLOSE"] = dd["close"].shift(1)
    dd.dropna(inplace=True)
    return dd


def build_weekly(df_daily: pd.DataFrame) -> pd.DataFrame:
    """Weekly OHLCV from daily data with EMA10."""
    dw = df_daily[["open","high","low","close","volume"]].copy()
    # Ensure tz-naive
    if dw.index.tzinfo is not None:
        dw.index = dw.index.tz_localize(None)
    dw = dw.resample("W").agg(
        {"open":"first","high":"max","low":"min","close":"last","volume":"sum"})
    dw = dw[dw["close"].notna()].copy()
    cl = dw["close"].values.astype(float); n = len(dw)
    def ema(arr,s):
        out=np.zeros(n); a=2/(s+1); out[0]=arr[0]
        for i in range(1,n): out[i]=a*arr[i]+(1-a)*out[i-1]
        return out
    dw["EMA10"] = ema(cl, 10)
    dw["EMA21"] = ema(cl, 21)
    dw.dropna(inplace=True)
    return dw


def heikin_ashi(df5: pd.DataFrame) -> pd.DataFrame:
    """Compute Heikin Ashi OHLC — noise-filtered candles."""
    ha = df5[["timestamp","open","high","low","close"]].copy().reset_index(drop=True)
    ha["ha_close"] = (ha["open"]+ha["high"]+ha["low"]+ha["close"])/4
    ha["ha_open"]  = ha["ha_close"].copy()
    for i in range(1, len(ha)):
        ha.at[i,"ha_open"] = (ha.at[i-1,"ha_open"] + ha.at[i-1,"ha_close"]) / 2
    ha["ha_bullish"] = ha["ha_close"] > ha["ha_open"]
    return ha[["timestamp","ha_bullish"]]


def donchian(df5: pd.DataFrame, period: int = 10) -> pd.DataFrame:
    """Donchian channel — breakout confirmation."""
    dc = df5[["timestamp","high","low","close"]].copy().reset_index(drop=True)
    dc["dc_high"] = dc["high"].rolling(period).max().shift(1)
    dc["dc_low"]  = dc["low"].rolling(period).min().shift(1)
    dc["breakout_up"]   = dc["close"] > dc["dc_high"]
    dc["breakout_down"] = dc["close"] < dc["dc_low"]
    return dc[["timestamp","breakout_up","breakout_down"]]


# ══════════════════════════════════════════════════════════════════════════
# FILTER APPLICATION
# ══════════════════════════════════════════════════════════════════════════
def check_all_filters(ts, row, daily_close, weekly_close,
                      day_vix, day_atr, avg_atr, prev_close,
                      up3, ha_bull, dc_breakup, dc_breakdn,
                      direction, consec_loss, pause_until,
                      skip_log: list) -> bool:
    """Returns True if trade is ALLOWED, False if filtered out."""
    hm  = ts.hour*60 + ts.minute
    date_key = ts.date()

    # F4: Circuit breaker
    if FILTERS["consec_loss_breaker"] and pause_until and date_key < pause_until:
        skip_log.append(f"F4-PAUSE {date_key}")
        return False

    # F7: Entry window 9:20-9:55
    if FILTERS["early_entry_only"]:
        if not(ENTRY_START[0]*60+ENTRY_START[1] <= hm <= ENTRY_END[0]*60+ENTRY_END[1]):
            return False   # not logged (too many)

    # F6: Tighter VIX
    if FILTERS["vix_tight"] and (day_vix > VIX_MAX or day_vix < VIX_MIN):
        skip_log.append(f"F6-VIX {day_vix:.1f}")
        return False

    # F5: Gap day
    if FILTERS["gap_day_filter"] and prev_close and prev_close > 0:
        gap = abs(daily_close - prev_close) / prev_close
        if gap > GAP_THRESHOLD:
            skip_log.append(f"F5-GAP {gap*100:.1f}%")
            return False

    # F3: ATR regime
    if FILTERS["atr_regime"] and avg_atr and avg_atr > 0:
        if day_atr > avg_atr * ATR_SPIKE:
            skip_log.append(f"F3-ATR spike {day_atr:.0f} vs avg {avg_atr:.0f}")
            return False

    # F1: Daily EMA21 gate
    if FILTERS["daily_ema_gate"] and daily_close:
        pass   # checked inline in run_enhanced via daily_trend

    # F8: Donchian breakout
    if FILTERS["donchian_confirm"]:
        if direction == "CE" and not dc_breakup:
            skip_log.append("F8-DONCH no upbreak")
            return False
        if direction == "PE" and not dc_breakdn:
            skip_log.append("F8-DONCH no downbreak")
            return False

    # F9: Heikin Ashi
    if FILTERS["heikin_ashi"]:
        if direction == "CE" and not ha_bull:
            skip_log.append("F9-HA bearish candle for CE")
            return False
        if direction == "PE" and ha_bull:
            skip_log.append("F9-HA bullish candle for PE")
            return False

    # F10: 3-day daily momentum
    if FILTERS["daily_momentum"] and up3 is not None:
        if direction == "CE" and up3 < 1:   # at least 1 up day in last 3
            skip_log.append(f"F10-MOM all 3 daily closes red for CE")
            return False
        if direction == "PE" and up3 > 2:   # at least 1 down day in last 3
            skip_log.append(f"F10-MOM all 3 daily closes green for PE")
            return False

    return True


# ══════════════════════════════════════════════════════════════════════════
# ENHANCED BACKTEST RUNNER
# ══════════════════════════════════════════════════════════════════════════
def run_enhanced(df5: pd.DataFrame, symbol: str,
                 vix_df: pd.DataFrame, verbose=False) -> Dict:
    p    = PARAMS[symbol.upper()]
    LOT  = b.LOT_SIZES.get(symbol.upper(), 30)
    df15 = b.build_15min(df5)

    # Build higher timeframes
    print(f"  [HiTF] Building daily + weekly frames ...")
    daily  = build_daily(df5)
    weekly = build_weekly(daily)
    ha_df  = heikin_ashi(df5)
    dc_df  = donchian(df5, period=10)

    # Merge HA and Donchian into df5
    df5 = df5.copy()
    df5 = df5.merge(ha_df[["timestamp","ha_bullish"]], on="timestamp", how="left")
    df5 = df5.merge(dc_df[["timestamp","breakout_up","breakout_down"]], on="timestamp", how="left")

    # VIX map
    vix_map = {}
    if len(vix_df):
        vix_df["date"] = pd.to_datetime(vix_df["date"]).dt.date
        vix_map = dict(zip(vix_df["date"], vix_df["vix"]))

    print(f"  [HiTF] Done — daily={len(daily)} weekly={len(weekly)} HA={len(ha_df)}")

    trades=[]; equity=float(CAPITAL); eq_curve=[CAPITAL]
    traded_days:set=set(); yearly:Dict={}
    skip_log=[]; filter_counts:Dict={}

    consec_loss = 0
    pause_until = None

    for _, row in df5.iterrows():
        ts       = row["timestamp"]
        hm       = ts.hour*60+ts.minute
        date_key = ts.date()
        year_key = ts.year

        # Only consider entry window (loose check — tighter in filter)
        if not(ENTRY_START[0]*60+ENTRY_START[1] <= hm <= 11*60): continue
        if date_key in traded_days: continue

        day_vix = vix_map.get(date_key, 16.5)

        # Raw signal (same as basic strategy)
        sig = b.signal(row, ts, df15, symbol, day_vix)
        if sig is None: continue

        direction = sig["direction"]

        # ── F1: Daily EMA21 gate ──────────────────────────────────────────
        daily_close = None; daily_ema21 = None; daily_ema50 = None
        day_atr = None; avg_atr = None; prev_close = None; up3 = None
        if FILTERS["daily_ema_gate"]:
            try:
                d_idx = daily.index.asof(pd.Timestamp(date_key))
                if not pd.isna(d_idx):
                    dr = daily.loc[d_idx]
                    daily_close = float(dr["close"])
                    daily_ema21 = float(dr["EMA21"])
                    daily_ema50 = float(dr["EMA50"])
                    day_atr     = float(dr["ATR"])
                    avg_atr     = float(dr["ATR_MA"]) if not pd.isna(dr["ATR_MA"]) else None
                    prev_close  = float(dr["PREV_CLOSE"]) if not pd.isna(dr["PREV_CLOSE"]) else None
                    up3         = float(dr["UP3"]) if not pd.isna(dr["UP3"]) else None

                    # F1 gate
                    if direction == "CE" and daily_close < daily_ema21:
                        fc = "F1-DAILY-EMA-CE-below"
                        filter_counts[fc] = filter_counts.get(fc,0)+1
                        continue
                    if direction == "PE" and daily_close > daily_ema21:
                        fc = "F1-DAILY-EMA-PE-above"
                        filter_counts[fc] = filter_counts.get(fc,0)+1
                        continue
            except: pass

        # ── F2: Weekly EMA10 gate ─────────────────────────────────────────
        if FILTERS["weekly_ema_gate"]:
            try:
                w_idx = weekly.index.asof(pd.Timestamp(date_key))
                if not pd.isna(w_idx):
                    wr    = weekly.loc[w_idx]
                    wema  = float(wr["EMA10"])
                    wcl   = float(wr["close"])
                    if direction == "CE" and wcl < wema:
                        fc="F2-WEEKLY-EMA-CE"; filter_counts[fc]=filter_counts.get(fc,0)+1; continue
                    if direction == "PE" and wcl > wema:
                        fc="F2-WEEKLY-EMA-PE"; filter_counts[fc]=filter_counts.get(fc,0)+1; continue
            except: pass

        # ── HA and Donchian for this bar ──────────────────────────────────
        ha_bull  = bool(row.get("ha_bullish", True))
        dc_bup   = bool(row.get("breakout_up", False))
        dc_bdn   = bool(row.get("breakout_down", False))

        # ── Apply all remaining filters ───────────────────────────────────
        sl  = []
        ok  = check_all_filters(ts, row, daily_close or 0,
                                 None, day_vix, day_atr, avg_atr,
                                 prev_close, up3, ha_bull,
                                 dc_bup, dc_bdn, direction,
                                 consec_loss, pause_until, sl)
        if not ok:
            for s in sl:
                key=s.split()[0]
                filter_counts[key]=filter_counts.get(key,0)+1
            continue

        # ── Entry ─────────────────────────────────────────────────────────
        mins_left = FORCE_EXIT[0]*60+FORCE_EXIT[1]-hm
        ep        = b.prem_est(sig["close"], mins_left, day_vix, direction)
        sl_price  = round(ep*(1-p["sl_pct"]))
        tp_price  = round(ep*(1+p["tp_pct"]))
        sl_per_lot= (ep-sl_price)*LOT
        lots      = max(1,min(MAX_LOTS,int(equity*RISK_PCT/sl_per_lot))) if sl_per_lot>0 else 1

        # VIX-based position sizing
        if day_vix > 20:   lots = max(1, int(lots*0.65))
        elif day_vix < 14: lots = max(1, int(lots*0.70))

        day_bars = df5[(df5["timestamp"].dt.date==date_key)&
                       (df5["timestamp"]>ts)&
                       (df5["timestamp"].dt.hour*60+df5["timestamp"].dt.minute<=FORCE_EXIT[0]*60+FORCE_EXIT[1])]
        if len(day_bars)<2: continue

        exit_p,exit_r,hold = b.simulate(sig["close"],direction,ep,sl_price,
                                        tp_price,day_bars,day_vix,p,symbol)
        qty   = LOT*lots
        gross = (exit_p-ep*(1+b.SLIP_PCT))*qty
        costs = b.BROKERAGE+(exit_p*qty*b.STT_PCT)
        net   = gross-costs
        equity+=net; eq_curve.append(equity); traded_days.add(date_key)

        # F4: Update consecutive loss counter
        if net < 0:
            consec_loss += 1
            if FILTERS["consec_loss_breaker"] and consec_loss >= MAX_CONSEC_L:
                pause_until = date_key + timedelta(days=PAUSE_DAYS+2)
                if verbose: print(f"  [F4] Circuit breaker → pause until {pause_until}")
        else:
            consec_loss = 0

        if year_key not in yearly:
            yearly[year_key]={"trades":0,"wins":0,"pnl":0,"start_eq":equity-net}
        yearly[year_key]["trades"]+=1
        if net>0: yearly[year_key]["wins"]+=1
        yearly[year_key]["pnl"]+=net
        yearly[year_key]["end_eq"]=equity

        trades.append({
            "date":date_key.isoformat(),"time":ts.strftime("%H:%M"),
            "year":year_key,"dir":direction,"vix":round(day_vix,1),
            "prem":ep,"sl":sl_price,"tp":tp_price,"exit":round(exit_p,0),
            "lots":lots,"reason":exit_r,"net":round(net,0),
            "pnl_pct":round(net/(ep*(1+b.SLIP_PCT)*qty)*100,2) if qty>0 else 0,
            "adx":sig["adx"],"srsi":sig["srsi"],"equity":round(equity,0),
        })

    return {"symbol":symbol,"trades":trades,"equity_curve":eq_curve,
            "start":CAPITAL,"final":equity,"yearly":yearly,
            "filter_counts":filter_counts}


# ══════════════════════════════════════════════════════════════════════════
# FILTER IMPACT COMPARISON
# ══════════════════════════════════════════════════════════════════════════
def print_filter_impact(r: Dict):
    fc = r.get("filter_counts",{})
    if not fc: return
    total_blocked = sum(fc.values())
    print(f"\n  FILTER IMPACT (trades blocked):")
    print(f"  {'Filter':<30} {'Blocked':>8} {'%':>5}")
    print("  "+"-"*48)
    for k,v in sorted(fc.items(), key=lambda x:-x[1]):
        label = {
            "F1-DAILY-EMA-CE-below": "F1 Daily EMA (no CE below)",
            "F1-DAILY-EMA-PE-above": "F1 Daily EMA (no PE above)",
            "F2-WEEKLY-EMA-CE":      "F2 Weekly EMA (no CE)",
            "F2-WEEKLY-EMA-PE":      "F2 Weekly EMA (no PE)",
            "F3-ATR":                "F3 ATR spike day",
            "F4-PAUSE":              "F4 Circuit breaker pause",
            "F5-GAP":                "F5 Gap day skip",
            "F6-VIX":                "F6 VIX out of range",
            "F8-DONCH":              "F8 Donchian no breakout",
            "F9-HA":                 "F9 Heikin Ashi wrong dir",
            "F10-MOM":               "F10 Daily momentum block",
        }.get(k,k)
        pct = v/total_blocked*100 if total_blocked>0 else 0
        print(f"  {label:<30} {v:>8} {pct:>5.1f}%")
    print(f"  {'TOTAL BLOCKED':<30} {total_blocked:>8}")


# ══════════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    print("="*68)
    print("  SENTINEL-Z — ENHANCED 10-FILTER BACKTEST")
    print("  Daily EMA + Weekly EMA + ATR + HA + Donchian + Circuit Breaker")
    print("="*68)

    # Load VIX
    vix_df = pd.DataFrame()
    try:
        import yfinance as yf
        from datetime import timedelta
        vdf = yf.download("^INDIAVIX",
                          start=(datetime.now()-timedelta(days=800)).strftime("%Y-%m-%d"),
                          end=datetime.now().strftime("%Y-%m-%d"),
                          interval="1d", progress=False, auto_adjust=True)
        if not vdf.empty:
            if isinstance(vdf.columns, pd.MultiIndex):
                vdf.columns = [c[0].lower() for c in vdf.columns]
            else:
                vdf.columns = [str(c).lower() for c in vdf.columns]
            vdf.index = pd.to_datetime(vdf.index)
            vdf["date"] = vdf.index.date
            vdf = vdf.groupby("date")["close"].mean().reset_index()
            vdf.columns = ["date","vix"]
            vix_df = vdf
            print(f"[VIX] {len(vix_df)} days | {vix_df['vix'].min():.1f}–{vix_df['vix'].max():.1f} ✅")
    except Exception as e:
        print(f"[VIX] Error: {e} — using fixed 16.5")

    all_results = {}
    for sym in ["BANKNIFTY", "NIFTY"]:
        print(f"\n{'='*68}")
        print(f"  {sym} — Enhanced Backtest")
        df  = b.load_csv(sym, "FIVE_MINUTE")
        print(f"[Indicators] ...")
        df5 = b.add_indicators(df)
        print(f"[Indicators] {len(df5)} clean bars")

        result = run_enhanced(df5, sym, vix_df, verbose=False)

        # Fix CAGR: use FULL date range of data, not just trading days
        # This gives honest "money deployed over period" CAGR
        all_dates = df5["timestamp"].dt.date
        date_range_years = (all_dates.max() - all_dates.min()).days / 365
        m = b.calc_metrics(result)
        if "error" not in m and date_range_years > 0:
            # Override CAGR with honest full-period calculation
            real_cagr = ((m["eq"]/m["cap"])**(1/date_range_years)-1)*100
            m["cagr"] = round(real_cagr, 2)
            m["years_full"] = round(date_range_years, 2)

        if "error" in m:
            print(f"[ERROR] {m['error']}"); continue

        b.print_report(sym, m, result)
        print_filter_impact(result)
        all_results[sym] = (m, result)

    if len(all_results) == 2:
        print(f"\n{'='*68}")
        print("  COMBINED — ENHANCED vs BASIC  (HONEST 2-YEAR CAGR)")
        print(f"{'='*68}")
        total_eq = sum(r[0]["eq"] for r in all_results.values())
        avg_cagr = sum(r[0]["cagr"] for r in all_results.values()) / 2
        total_net = total_eq - 200000
        print(f"  Total Capital : ₹200,000  (₹100,000 each)")
        print(f"  Total Equity  : ₹{total_eq:,.0f}")
        print(f"  Total Net P&L : ₹{total_net:+,.0f}  ({total_net/200000*100:+.1f}%)")
        print(f"  Avg CAGR      : {avg_cagr:+.2f}%  ← REAL annualised over full 2-year period")
        print(f"  Avg CAGR      : {avg_cagr:+.2f}%")
        for sym,(m,_) in all_results.items():
            icon="✅" if m["cagr"]>0 else "❌"
            print(f"  {sym:<12}: CAGR {m['cagr']:+.1f}% | WR {m['wr']}% | PF {m['pf']} | DD {m['maxdd']}%  {icon}")
        print()
        print("  BASELINE (no filters):")
        print("  BANKNIFTY    : CAGR  +4.0% | WR 72.5% | PF 1.03 | DD 39.6%")
        print("  NIFTY        : CAGR -43.7% | WR 48.9% | PF 0.70 | DD 61.4%")
        print(f"{'='*68}")
        print(f"\n  Toggle filters in FILTERS dict at top of file to see individual impact")
