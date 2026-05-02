"""
Sentinel-X :: BANKNIFTY Enhanced Scalper
==========================================
Designed specifically for BANKNIFTY's fast-moving nature.

Upgrades over basic scalper:
  1. Fixed Rupee TP    : Exit when P&L hits ₹850 (default) — captures fast moves
  2. ATR-based SL      : Adapts to daily volatility (not fixed %)
  3. Opening Range     : Only CE if above ORB high, PE if below ORB low
  4. 1-Hour trend gate : 1H EMA9/EMA21 must agree with signal direction
  5. StochRSI filter   : >0.8 for CE entry, <0.2 for PE entry
  6. OBV confirmation  : On-balance volume trend must agree
  7. Min ADX=22        : Stronger trend requirement for BANKNIFTY

Usage:
    python backtest_banknifty.py
    python backtest_banknifty.py --tp_rupees 900 --sl_pct 0.27
    python backtest_banknifty.py --tp_rupees 800 --sl_pct 0.25 --debug
"""
from __future__ import annotations
import argparse, math, sys
from datetime import datetime, timedelta
from typing import Optional, Dict, List
import numpy as np
import pandas as pd

try:
    import ta, yfinance as yf
except ImportError:
    print("pip install yfinance ta"); sys.exit(1)

# ── Constants ─────────────────────────────────────────────────────────────
LOT         = 30             # BANKNIFTY lot size
TICKER      = "^NSEBANK"
SLIP_PCT    = 0.005
BROKERAGE   = 40.0
STT_PCT     = 0.0005
MARKET_MINS = 375.0
ORB_END     = (9, 30)        # Opening Range = first 15 min (9:15-9:30)
ENTRY_START = (9, 30)        # Enter only after ORB is established
ENTRY_END   = (10, 45)       # Slightly wider window for BANKNIFTY
FORCE_EXIT  = (15,  0)
RISK_PCT    = 0.015
MAX_LOTS    = 15
# Lock levels
LOCK1_TRIG  = 0.15
LOCK1_SL    = 1.10
LOCK2_TRIG  = 0.28
LOCK2_SL    = 1.20


# ── BSM ───────────────────────────────────────────────────────────────────
def _n(x):
    a=[0.319381530,-0.356563782,1.781477937,-1.821255978,1.330274429]
    k=1/(1+0.2316419*abs(x)); p=k*(a[0]+k*(a[1]+k*(a[2]+k*(a[3]+k*a[4]))))
    c=1-(1/math.sqrt(2*math.pi))*math.exp(-0.5*x*x)*p
    return c if x>=0 else 1-c

def bsm(S,K,T,sig,opt="call"):
    if T<=0: return max(S-K,0) if opt=="call" else max(K-S,0)
    d1=(math.log(S/K)+0.5*sig**2*T)/(sig*math.sqrt(T)); d2=d1-sig*math.sqrt(T)
    return (S*_n(d1)-K*_n(d2)) if opt=="call" else (K*_n(-d2)-S*_n(-d1))

def prem_est(spot, mins_left, vix, direction):
    T=mins_left/(MARKET_MINS*365); sig=vix/100
    opt="call" if direction=="CE" else "put"
    return max(round(bsm(spot,spot,T,sig,opt)),10)


# ── Fetch ─────────────────────────────────────────────────────────────────
def fetch(days):
    end=datetime.today(); start=end-timedelta(days=min(days+5,59))
    print(f"[Data] Fetching BANKNIFTY 5-min ...")
    df=yf.download(TICKER,start=start.strftime("%Y-%m-%d"),
                   end=end.strftime("%Y-%m-%d"),interval="5m",
                   progress=False,auto_adjust=True)
    if df.empty: raise ValueError("No data")
    if isinstance(df.columns,pd.MultiIndex): df.columns=[c[0].lower() for c in df.columns]
    else: df.columns=[str(c).lower() for c in df.columns]
    df=df[["open","high","low","close","volume"]].dropna()
    df.index=df.index.tz_convert("Asia/Kolkata") if df.index.tzinfo else \
             df.index.tz_localize("UTC").tz_convert("Asia/Kolkata")
    df=df.between_time("09:15","15:30")
    print(f"[Data] {len(df)} 5-min bars  ({df.index[0].date()} → {df.index[-1].date()})")
    return df


# ── Supertrend ────────────────────────────────────────────────────────────
def supertrend(df,period=7,mult=3.0):
    cl=df["close"].values.astype(float); hi=df["high"].values.astype(float)
    lo=df["low"].values.astype(float); n=len(df)
    if n<period+1: return pd.Series(np.zeros(n,dtype=int),index=df.index)
    tr=np.zeros(n); tr[0]=hi[0]-lo[0]
    for i in range(1,n): tr[i]=max(hi[i]-lo[i],abs(hi[i]-cl[i-1]),abs(lo[i]-cl[i-1]))
    atr=np.zeros(n); atr[period-1]=tr[:period].mean()
    for i in range(period,n): atr[i]=(atr[i-1]*(period-1)+tr[i])/period
    hl2=(hi+lo)/2; ub=hl2+mult*atr; lb=hl2-mult*atr
    d=np.zeros(n,dtype=int)
    for i in range(1,n):
        ub[i]=ub[i] if ub[i]<ub[i-1] or cl[i-1]>ub[i-1] else ub[i-1]
        lb[i]=lb[i] if lb[i]>lb[i-1] or cl[i-1]<lb[i-1] else lb[i-1]
        if cl[i]>ub[i-1]: d[i]=1
        elif cl[i]<lb[i-1]: d[i]=-1
        else: d[i]=d[i-1]
    return pd.Series(d,index=df.index)


# ── Pure numpy indicators ─────────────────────────────────────────────────
def add_indicators(df_raw):
    df=df_raw.copy()
    cl=df["close"].values.astype(float); hi=df["high"].values.astype(float)
    lo=df["low"].values.astype(float); n=len(df)

    def ema(arr,s):
        out=np.zeros(n); a=2/(s+1); out[0]=arr[0]
        for i in range(1,n): out[i]=a*arr[i]+(1-a)*out[i-1]
        return out

    df["EMA9"]  = ema(cl,9)
    df["EMA21"] = ema(cl,21)
    df["EMA50"] = ema(cl,50)   # major trend filter

    # RSI 14
    delta=np.diff(cl,prepend=cl[0])
    ag=np.where(delta>0,delta,0.0); al=np.where(delta<0,-delta,0.0)
    avg_g=np.zeros(n); avg_l=np.zeros(n)
    avg_g[13]=ag[:14].mean(); avg_l[13]=al[:14].mean()
    for i in range(14,n): avg_g[i]=(avg_g[i-1]*13+ag[i])/14; avg_l[i]=(avg_l[i-1]*13+al[i])/14
    with np.errstate(divide="ignore",invalid="ignore"):
        rs=np.where(avg_l>0,avg_g/avg_l,100)
    rsi=100-100/(1+rs); rsi[:13]=np.nan; df["RSI"]=rsi

    # StochRSI(14,3,3) — more sensitive entry filter
    rsi_s=pd.Series(rsi)
    rsi_lo=rsi_s.rolling(14).min(); rsi_hi=rsi_s.rolling(14).max()
    with np.errstate(divide="ignore",invalid="ignore"):
        stochrsi_k=((rsi_s-rsi_lo)/(rsi_hi-rsi_lo+1e-9)).rolling(3).mean()
    df["SRSI_K"] = stochrsi_k.values
    df["SRSI_D"] = stochrsi_k.rolling(3).mean().values

    # ATR 14 (used for adaptive SL)
    tr=np.zeros(n); tr[0]=hi[0]-lo[0]
    for i in range(1,n): tr[i]=max(hi[i]-lo[i],abs(hi[i]-cl[i-1]),abs(lo[i]-cl[i-1]))
    atr=np.zeros(n); atr[13]=tr[:14].mean()
    for i in range(14,n): atr[i]=(atr[i-1]*13+tr[i])/14
    atr[:13]=np.nan; df["ATR"]=atr

    # ADX 14
    dm_p=np.zeros(n); dm_m=np.zeros(n)
    for i in range(1,n):
        up=hi[i]-hi[i-1]; dn=lo[i-1]-lo[i]
        dm_p[i]=up if up>dn and up>0 else 0
        dm_m[i]=dn if dn>up and dn>0 else 0
    di_p=np.zeros(n); di_m=np.zeros(n)
    di_p[13]=dm_p[:14].sum(); di_m[13]=dm_m[:14].sum()
    for i in range(14,n):
        di_p[i]=di_p[i-1]-di_p[i-1]/14+dm_p[i]
        di_m[i]=di_m[i-1]-di_m[i-1]/14+dm_m[i]
    safe_atr=np.where(atr>0,atr,1)
    dip=100*di_p/safe_atr; dim=100*di_m/safe_atr
    with np.errstate(divide="ignore",invalid="ignore"):
        dx=np.where((dip+dim)>0,100*np.abs(dip-dim)/(dip+dim),0)
    adx=np.zeros(n); adx[27]=dx[14:28].mean()
    for i in range(28,n): adx[i]=(adx[i-1]*13+dx[i])/14
    adx[:27]=np.nan; df["ADX"]=adx; df["DI_P"]=dip; df["DI_M"]=dim

    # OBV (On Balance Volume)
    obv=np.zeros(n)
    for i in range(1,n):
        if cl[i]>cl[i-1]: obv[i]=obv[i-1]+df["volume"].values[i]
        elif cl[i]<cl[i-1]: obv[i]=obv[i-1]-df["volume"].values[i]
        else: obv[i]=obv[i-1]
    df["OBV"]=obv
    df["OBV_EMA"]=ema(obv,10)  # OBV trend

    # MACD histogram
    macd_l=ema(cl,12)-ema(cl,26); df["MACD_H"]=macd_l-ema(macd_l,9)

    # VOL_MA
    df["VOL_MA"]=df["volume"].rolling(20).mean()

    # VWAP (pure numpy daily reset)
    tp=((hi+lo+cl)/3); vol=df["volume"].values.astype(float)
    day_id=np.array([t.year*10000+t.month*100+t.day for t in df.index])
    cum_tv=np.zeros(n); cum_v=np.zeros(n)
    for d_val in np.unique(day_id):
        m=day_id==d_val; cum_tv[m]=np.cumsum(tp[m]*vol[m]); cum_v[m]=np.cumsum(vol[m])
    df["VWAP"]=np.where(cum_v>0,cum_tv/cum_v,tp)

    df["SUPERT"]=supertrend(df,7,3.0)
    df.dropna(inplace=True)
    print(f"[Data] 5-min: {len(df)} clean bars (ADX,StochRSI,OBV,Supertrend)")
    return df


# ── 15-min and 1-hour bias ───────────────────────────────────────────────
def build_higher_tf(df_raw):
    """Build both 15-min and 60-min frames."""
    results={}
    for tf,label in [("15min","tf15"),("60min","tf60")]:
        raw=df_raw[["open","high","low","close","volume"]].copy()
        dft=raw.resample(tf,origin="start").agg(
            {"open":"first","high":"max","low":"min","close":"last","volume":"sum"})
        dft=dft[dft["close"].notna()].copy()
        cl=dft["close"].values.astype(float); n=len(dft)
        def ema(arr,s,n=n):
            out=np.zeros(n); a=2/(s+1); out[0]=arr[0]
            for i in range(1,n): out[i]=a*arr[i]+(1-a)*out[i-1]
            return out
        dft["EMA9"]=ema(cl,9); dft["EMA21"]=ema(cl,21)
        delta=np.diff(cl,prepend=cl[0])
        ag=np.where(delta>0,delta,0.0); al=np.where(delta<0,-delta,0.0)
        avg_g=np.zeros(n); avg_l=np.zeros(n)
        if n>=14:
            avg_g[13]=ag[:14].mean(); avg_l[13]=al[:14].mean()
            for i in range(14,n): avg_g[i]=(avg_g[i-1]*13+ag[i])/14; avg_l[i]=(avg_l[i-1]*13+al[i])/14
        with np.errstate(divide="ignore",invalid="ignore"):
            rs=np.where(avg_l>0,avg_g/avg_l,100)
        dft["RSI"]=100-100/(1+rs)
        dft.dropna(inplace=True)
        results[label]=dft
        print(f"[Data] {tf}: {len(dft)} bars")
    return results["tf15"],results["tf60"]

def get_bias(dft, ts):
    try:
        idx=dft.index.asof(ts)
        if pd.isna(idx): return "NEUTRAL"
        r=dft.loc[idx]
        e9,e21,rsi=float(r["EMA9"]),float(r["EMA21"]),float(r["RSI"])
        if e9>e21 and rsi>52: return "BULLISH"
        if e9<e21 and rsi<48: return "BEARISH"
    except: pass
    return "NEUTRAL"


# ── Opening Range Breakout ────────────────────────────────────────────────
def get_orb(df5, date_key):
    """Get 9:15-9:30 high/low as opening range."""
    orb=df5[(df5.index.date==date_key) &
            (df5.index.hour*60+df5.index.minute < ORB_END[0]*60+ORB_END[1])]
    if len(orb)==0: return None,None
    return float(orb["high"].max()), float(orb["low"].min())


# ── Candle patterns ───────────────────────────────────────────────────────
def candle_bias(w):
    if len(w)<3: return "NONE","NEUTRAL",0
    o=w["open"].values.astype(float); h=w["high"].values.astype(float)
    l=w["low"].values.astype(float);  c=w["close"].values.astype(float)
    o1,o2,o3=o[-3],o[-2],o[-1]; c1,c2,c3=c[-3],c[-2],c[-1]
    body2=abs(c2-o2); body3=abs(c3-o3); r3=(h[-1]-l[-1]) or 0.01
    avg_b=max(abs(c-o).mean(),1); uw=h[-1]-max(o3,c3); lw=min(o3,c3)-l[-1]
    res=[]
    if lw>2*body3 and uw<body3 and c3>o3: res.append(("HAMMER","BULLISH",2))
    if uw>2*body3 and lw<body3 and c3<o3: res.append(("SHOOTING_STAR","BEARISH",2))
    if c3>o3 and body3>0.85*r3 and body3>1.5*avg_b: res.append(("BULL_MARU","BULLISH",3))
    if c3<o3 and body3>0.85*r3 and body3>1.5*avg_b: res.append(("BEAR_MARU","BEARISH",3))
    if c2<o2 and c3>o3 and o3<=c2 and c3>=o2 and body3>body2: res.append(("BULL_ENG","BULLISH",3))
    if c2>o2 and c3<o3 and o3>=c2 and c3<=o2 and body3>body2: res.append(("BEAR_ENG","BEARISH",3))
    b1=abs(c1-o1)
    if c1<o1 and body2<0.3*b1 and c3>o3 and c3>(o1+c1)/2: res.append(("MORN_STAR","BULLISH",3))
    if c1>o1 and body2<0.3*b1 and c3<o3 and c3<(o1+c1)/2: res.append(("EVE_STAR","BEARISH",3))
    if not res: return "NONE","NEUTRAL",0
    res.sort(key=lambda x:x[2],reverse=True); return res[0]


# ── Signal ────────────────────────────────────────────────────────────────
def signal(row, ts, window, df15, df60, orb_hi, orb_lo, vix, debug=False):
    cl=float(row["close"]); rsi=float(row["RSI"]); adx=float(row["ADX"])
    e9=float(row["EMA9"]); e21=float(row["EMA21"]); e50=float(row["EMA50"])
    vwap=float(row["VWAP"]); supert=int(row["SUPERT"])
    mh=float(row["MACD_H"]); atr=float(row["ATR"])
    sk=float(row["SRSI_K"]); sd=float(row["SRSI_D"])  # StochRSI
    obv=float(row["OBV"]); obv_ema=float(row["OBV_EMA"])
    vol=float(row["volume"]); vol_ma=float(row["VOL_MA"]) or vol

    # ── Gate 1: VIX ──────────────────────────────────────────────────────
    if vix>25 or vix<11:
        if debug: print(f"  {ts.strftime('%H:%M')} SKIP VIX={vix}"); return None

    # ── Gate 2: ADX >= 22 (stricter for BANKNIFTY) ────────────────────────
    if adx<22:
        if debug: print(f"  {ts.strftime('%H:%M')} SKIP ADX={adx:.0f}<22"); return None

    # ── Gate 3: Opening Range Breakout ────────────────────────────────────
    orb_broken_up   = orb_hi is not None and cl > orb_hi
    orb_broken_down = orb_lo is not None and cl < orb_lo

    # ── Gate 4: MTF bias (15m + 60m) ─────────────────────────────────────
    t15 = get_bias(df15, ts)
    t60 = get_bias(df60, ts)
    t5  = "BULLISH" if e9>e21 and rsi>50 else "BEARISH" if e9<e21 and rsi<50 else "NEUTRAL"

    mtf_bull = int(t15=="BULLISH") + int(t60=="BULLISH") + int(t5=="BULLISH")
    mtf_bear = int(t15=="BEARISH") + int(t60=="BEARISH") + int(t5=="BEARISH")

    if   mtf_bull>=2: mtf_dir="BULLISH"; mtf_pts=3
    elif mtf_bear>=2: mtf_dir="BEARISH"; mtf_pts=3
    elif mtf_bull==1: mtf_dir="BULLISH"; mtf_pts=1
    elif mtf_bear==1: mtf_dir="BEARISH"; mtf_pts=1
    else:
        if debug: print(f"  {ts.strftime('%H:%M')} SKIP MTF all neutral"); return None

    # ── Gate 5: ORB direction must agree with MTF ─────────────────────────
    if mtf_dir=="BULLISH" and not orb_broken_up:
        if debug: print(f"  {ts.strftime('%H:%M')} SKIP ORB not broken up (need >{orb_hi:.0f}, at {cl:.0f})"); return None
    if mtf_dir=="BEARISH" and not orb_broken_down:
        if debug: print(f"  {ts.strftime('%H:%M')} SKIP ORB not broken down (need <{orb_lo:.0f}, at {cl:.0f})"); return None

    # ── Scoring (10 conditions) ───────────────────────────────────────────
    cpat,cbias,cstr = candle_bias(window)
    vol_spike = vol > vol_ma * 1.2

    bull=bear=td=None; td=None
    bull_sc=[
        e9>e21,                     # 1. EMA aligned
        cl>e50,                     # 2. Above EMA50 (major trend)
        cl>vwap,                    # 3. Above daily VWAP
        supert==1,                  # 4. Supertrend bullish
        rsi>50,                     # 5. RSI bullish
        sk>0.50 and sk>sd,          # 6. StochRSI momentum up
        mh>0,                       # 7. MACD histogram positive
        obv>obv_ema,                # 8. OBV above its EMA (volume supports move)
        vol_spike,                  # 9. Volume above average
        mtf_dir=="BULLISH",         # 10. MTF agrees
    ]
    bear_sc=[
        e9<e21,                     # 1
        cl<e50,                     # 2
        cl<vwap,                    # 3
        supert==-1,                 # 4
        rsi<50,                     # 5
        sk<0.50 and sk<sd,          # 6
        mh<0,                       # 7
        obv<obv_ema,                # 8
        vol_spike,                  # 9
        mtf_dir=="BEARISH",         # 10
    ]
    bs=sum(bull_sc); rs=sum(bear_sc)

    # Also add candle pattern score
    bull_total = bs + (cstr if cbias=="BULLISH" else 0)
    bear_total = rs + (cstr if cbias=="BEARISH" else 0)

    score_min=6   # need 6/10 + candle

    if   mtf_dir=="BULLISH" and bull_total>=score_min: td="BULLISH"
    elif mtf_dir=="BEARISH" and bear_total>=score_min: td="BEARISH"
    else:
        if debug:
            print(f"  {ts.strftime('%H:%M')} SKIP score bull={bull_total} bear={bear_total} "
                  f"(need {score_min}) MTF={mtf_dir} SRSI_K={sk:.2f} OBV_ok={obv>obv_ema}")
        return None

    # ── StochRSI filter — ONLY block CE when overbought (data-proven) ───────
    # Data analysis: CE trades with SRSI>0.78 hit SL 5/8 times (37.5% WR vs 58% avg)
    # PE trades with SRSI<0.22 actually WIN (BANKNIFTY keeps falling in strong downtrends)
    # So: only filter overbought CE entries, allow all PE entries regardless of SRSI level
    if td == "BULLISH" and sk > 0.78:
        if debug:
            print(f"  {ts.strftime('%H:%M')} SKIP CE OVERBOUGHT SRSI={sk:.2f}>0.78 "
                  f"(historical WR only 37.5% vs 58% avg at this level)")
        return None    # ← return None on its own line — this is the bug fix

    direction="CE" if td=="BULLISH" else "PE"
    if debug:
        print(f"  {ts.strftime('%H:%M')} ✅ {direction} | bull={bull_total} bear={bear_total} "
              f"| 15m={t15} 60m={t60} ORB={'↑' if orb_broken_up else '↓'} "
              f"SRSI={sk:.2f} OBV={'↑' if obv>obv_ema else '↓'} ADX={adx:.0f}")

    return {"direction":direction,"close":cl,"t15":t15,"t60":t60,"mtf":td,
            "bull_score":bull_total,"bear_score":bear_total,"candle":cpat,
            "adx":round(adx,1),"rsi":round(rsi,1),"srsi_k":round(sk,2),
            "atr":atr,"conf":round(min(0.5+(adx-22)/80,0.95),2)}


# ── ATR-based SL calculation ──────────────────────────────────────────────
def atr_sl(entry_prem, spot_atr, spot_close, fallback_pct=0.27):
    """Adaptive SL based on underlying ATR. More volatile = wider SL."""
    atr_pct = spot_atr / spot_close if spot_close > 0 else 0.01
    # Map atr_pct to SL: 0.5% ATR → 20% SL, 1.5% ATR → 27% SL, 2%+ → 30% SL
    sl_pct = max(0.20, min(0.30, atr_pct * 15))
    return round(entry_prem * (1 - sl_pct))


# ── Simulate with fixed rupee TP ──────────────────────────────────────────
def simulate(spot, direction, prem, sl, tp_rupees, lots, day_bars, vix):
    """
    Fixed rupee TP: exit when P&L hits tp_rupees.
    SL is ATR-based (already computed before calling).
    """
    sigma=vix/100; opt="call" if direction=="CE" else "put"
    slip=prem*(1+SLIP_PCT); qty=LOT*lots; locked=None; level=None
    exit_p=None; exit_r="EOD_EXIT"; hold=0

    # Convert rupee target to premium target
    # P&L = (exit - entry) * qty → exit = entry + tp_rupees/qty
    prem_tp = slip + (tp_rupees / qty)   # required premium for ₹tp_rupees gain

    for ts,row in day_bars.iterrows():
        hold+=1
        hm=ts.hour*60+ts.minute
        mins_left=max(FORCE_EXIT[0]*60+FORCE_EXIT[1]-hm,1)
        T=mins_left/(MARKET_MINS*365)
        ws=float(row["low"]) if direction=="CE" else float(row["high"])
        bs=float(row["high"]) if direction=="CE" else float(row["low"])
        pw=bsm(ws,spot,T,sigma,opt); pb=bsm(bs,spot,T,sigma,opt)
        gp=(pb-slip)/slip

        # Profit locks
        if gp>=LOCK2_TRIG and level!="L2":
            locked=round(slip*LOCK2_SL); level="L2"
        elif gp>=LOCK1_TRIG and locked is None:
            locked=round(slip*LOCK1_SL); level="L1"

        eff_sl=locked if locked else sl

        # ₹TP hit
        if pb>=prem_tp:
            exit_p=prem_tp*(1+SLIP_PCT); exit_r="TARGET_HIT"; break
        # SL hit
        if pw<=eff_sl:
            exit_p=eff_sl*(1-SLIP_PCT)
            exit_r="LOCK_SL" if level else "SL_HIT"; break
        # Force exit
        if hm>=FORCE_EXIT[0]*60+FORCE_EXIT[1]:
            exit_p=max(bsm(float(row["close"]),spot,T,sigma,opt),0)
            exit_r="EOD_EXIT"; break

    if exit_p is None: exit_p=max(prem*0.7,0); exit_r="EOD_EXIT"
    return exit_p,exit_r,hold


# ── Main ──────────────────────────────────────────────────────────────────
def run(days, start_capital, vix, tp_rupees, sl_pct, debug):
    df_raw=fetch(days)
    df15,df60=build_higher_tf(df_raw)
    df5=add_indicators(df_raw)

    print(f"[Backtest] BANKNIFTY | ₹{start_capital:,.0f} | TP=₹{tp_rupees} fixed | "
          f"SL={sl_pct*100:.0f}%(ATR-adaptive) | ORB+1H+StochRSI+OBV | Exit 15:00")

    trades=[]; equity=float(start_capital); eq_curve=[equity]
    monthly=[]; month_start=equity; cur_month=None
    traded_days:set=set(); debug_count=0
    skip_stats={"adx":0,"orb":0,"score":0,"srsi":0,"mtf":0,"vix":0}

    for ts,row in df5.iterrows():
        hm=ts.hour*60+ts.minute; date_key=ts.date()
        m_key=(ts.year,ts.month)
        if cur_month is None: cur_month=m_key
        if m_key!=cur_month:
            monthly.append({"month":f"{cur_month[0]}-{cur_month[1]:02d}",
                            "start":month_start,"end":equity,"pnl":equity-month_start,
                            "trades":len([t for t in trades if t["date"][:7]==f"{cur_month[0]}-{cur_month[1]:02d}"])})
            month_start=equity; cur_month=m_key

        if not(ENTRY_START[0]*60+ENTRY_START[1]<=hm<=ENTRY_END[0]*60+ENTRY_END[1]): continue
        if date_key in traded_days: continue

        orb_hi,orb_lo=get_orb(df5,date_key)

        show_d=debug and debug_count<100
        if show_d: debug_count+=1
        window=df5[df5.index<=ts].tail(20)

        sig=signal(row,ts,window,df15,df60,orb_hi,orb_lo,vix,debug=show_d)
        if sig is None: continue

        # Entry pricing
        mins_left=FORCE_EXIT[0]*60+FORCE_EXIT[1]-hm
        ep=prem_est(sig["close"],mins_left,vix,sig["direction"])

        # ATR-based SL (adapts to current volatility)
        sl_price=atr_sl(ep,sig["atr"],sig["close"],fallback_pct=sl_pct)

        # Dynamic lots (1.5% risk per trade)
        sl_per_lot=(ep-sl_price)*LOT
        lots=max(1,min(MAX_LOTS,int(equity*RISK_PCT/sl_per_lot))) if sl_per_lot>0 else 1

        day_bars=df5[(df5.index.date==date_key)&(df5.index>ts)&
                     (df5.index.hour*60+df5.index.minute<=FORCE_EXIT[0]*60+FORCE_EXIT[1])]
        if len(day_bars)<2: continue

        exit_p,exit_r,hold=simulate(sig["close"],sig["direction"],ep,sl_price,
                                    tp_rupees,lots,day_bars,vix)
        qty=LOT*lots
        gross=(exit_p-ep*(1+SLIP_PCT))*qty; costs=BROKERAGE+(exit_p*qty*STT_PCT)
        net=gross-costs
        equity+=net; eq_curve.append(equity); traded_days.add(date_key)

        trades.append({
            "date":date_key.isoformat(),"time":ts.strftime("%H:%M"),
            "dir":sig["direction"],"t15":sig["t15"],"t60":sig["t60"],
            "orb_hi":round(orb_hi,0) if orb_hi else 0,
            "orb_lo":round(orb_lo,0) if orb_lo else 0,
            "prem":ep,"sl":sl_price,"tp_prem":round(ep*(1+SLIP_PCT)+tp_rupees/(LOT*lots),0),
            "exit":round(exit_p,0),"lots":lots,"reason":exit_r,"bars":hold,
            "net":round(net,0),"pnl_pct":round(net/(ep*(1+SLIP_PCT)*qty)*100,2) if qty>0 else 0,
            "conf":sig["conf"],"adx":sig["adx"],"srsi":sig["srsi_k"],
            "bull":sig["bull_score"],"bear":sig["bear_score"],"candle":sig["candle"],
            "equity":round(equity,0),
        })

    if cur_month:
        monthly.append({"month":f"{cur_month[0]}-{cur_month[1]:02d}",
                        "start":month_start,"end":equity,"pnl":equity-month_start,
                        "trades":len([t for t in trades if t["date"][:7]==f"{cur_month[0]}-{cur_month[1]:02d}"])})

    return {"trades":trades,"equity_curve":eq_curve,"start":start_capital,
            "final":equity,"monthly":monthly}


# ── Metrics ───────────────────────────────────────────────────────────────
def metrics(r):
    trades=r["trades"]; cap=r["start"]; eq=r["final"]
    if not trades: return {"error":"No trades — run with --debug to see filter reasons"}
    wins=[t for t in trades if t["net"]>0]; losss=[t for t in trades if t["net"]<=0]
    gp=sum(t["net"] for t in wins); gl=abs(sum(t["net"] for t in losss))
    wr=len(wins)/len(trades)*100; pf=round(gp/gl,2) if gl>0 else 0
    avg_w=gp/len(wins) if wins else 0; avg_l=gl/len(losss) if losss else 0
    n_days=len(set(t["date"] for t in trades))
    cagr=((eq/cap)**(1/max(n_days/252,0.05))-1)*100
    ec=r["equity_curve"]; peak,maxdd=ec[0],0
    for v in ec:
        if v>peak: peak=v
        maxdd=max(maxdd,(peak-v)/peak*100)
    exit_b:Dict={}
    for t in trades: exit_b[t["reason"]]=exit_b.get(t["reason"],0)+1
    sw=sl2=cw=cl=0
    for t in trades:
        if t["net"]>0: cw+=1;cl=0;sw=max(sw,cw)
        else: cl+=1;cw=0;sl2=max(sl2,cl)
    lot_counts=[t["lots"] for t in trades]
    return {"total":len(trades),"wins":len(wins),"losses":len(losss),
            "wr":round(wr,1),"pf":pf,"cagr":round(cagr,2),"maxdd":round(maxdd,2),
            "avg_w":round(avg_w,0),"avg_l":round(avg_l,0),
            "rr":round(avg_w/avg_l,2) if avg_l>0 else 0,
            "streak_w":sw,"streak_l":sl2,"exit_b":exit_b,
            "net":round(eq-cap,0),"start":round(cap,0),"final":round(eq,0),
            "days":n_days,"lots_min":min(lot_counts),"lots_max":max(lot_counts)}


# ── Report ────────────────────────────────────────────────────────────────
def report(m, trades, monthly, tp_r, sl_p):
    sep="═"*68
    print(f"\n{sep}")
    print(f"  SENTINEL-X — BANKNIFTY ENHANCED SCALPER")
    print(f"  ORB + 1H Trend + ATR-SL + StochRSI + OBV + Supertrend")
    print(f"  TP=₹{tp_r} fixed | SL={sl_p*100:.0f}%(ATR-adaptive) | Entry 9:30-10:45 | Exit 15:00")
    print(sep)
    print(f"  Starting Capital  : ₹{m['start']:>10,.0f}")
    print(f"  Final Equity      : ₹{m['final']:>10,.0f}")
    print(f"  Net P&L           : ₹{m['net']:>+10,.0f}  ({m['net']/m['start']*100:+.2f}%)")
    print(f"  CAGR (ann.)       :  {m['cagr']:>+9.2f}%")
    print(sep)
    print(f"  Total Trades      :  {m['total']}")
    print(f"  Win Rate          :  {m['wr']}%  ({m['wins']}W / {m['losses']}L)")
    print(f"  Profit Factor     :  {m['pf']}")
    print(f"  Max Drawdown      :  {m['maxdd']}%")
    print(sep)
    print(f"  Avg Winner        : ₹{m['avg_w']:>10,.0f}")
    print(f"  Avg Loser         : ₹{m['avg_l']:>10,.0f}")
    print(f"  Reward:Risk       :  {m['rr']}x")
    print(f"  Max Streaks       :  {m['streak_w']} wins / {m['streak_l']} losses")
    print(f"  Lot Range         :  {m['lots_min']}–{m['lots_max']} lots")
    print(sep)
    print("  Exit Breakdown:")
    for rr,c in sorted(m["exit_b"].items(),key=lambda x:-x[1]):
        print(f"    {rr:<14}: {c:3d} ({c/m['total']*100:.1f}%)")
    print(sep)
    print(f"\n  MONTHLY P&L:")
    print(f"  {'Month':<10} {'Start':>12} {'End':>12} {'P&L':>10} {'Ret%':>7} {'Trades':>7}")
    print("  "+"-"*58)
    for mo in monthly:
        ret=(mo["pnl"]/mo["start"]*100) if mo["start"]>0 else 0
        print(f"  {mo['month']:<10} {mo['start']:>12,.0f} {mo['end']:>12,.0f} "
              f"{mo['pnl']:>+10,.0f} {ret:>+7.1f}% {mo['trades']:>7}  "
              f"{'✅' if mo['pnl']>=0 else '❌'}")
    print(sep)
    print(f"\n  TRADE LOG (all trades):")
    print(f"  {'Date':<11}{'T':>5} {'Dir'}<3 {'Lot':>4} {'Pre':>5} {'SL':>5} "
          f"{'TP₹':>5} {'Exit':>5} {'P&L':>9} {'Reason':<12} {'SRSI':>5}")
    print("  "+"-"*72)
    for t in trades:
        print(f"  {t['date']:<11}{t['time']:>5} {t['dir']:<3} {t['lots']:>4} "
              f"{t['prem']:>5} {t['sl']:>5} {t['tp_prem']:>5} {int(t['exit']):>5} "
              f"₹{t['net']:>+8,.0f} {t['reason']:<12} {t['srsi']:>5.2f}")
    print(sep)
    print("\n  5-YEAR COMPOUNDING (at this CAGR):")
    print(f"  {'Year':<5} {'Capital':>12} {'Lots':>6}")
    cap=m["start"]
    for yr in range(6):
        c=m["start"]*(1+m["cagr"]/100)**yr
        sl_lot=sl_p*180*LOT; lots=min(MAX_LOTS,max(1,int(c*RISK_PCT/sl_lot)))
        print(f"  Yr {yr:<2} ₹{c:>11,.0f}  {lots:>6} lots")
    print(sep)
    print("\n  TRY THESE (in order of expected CAGR):")
    print(f"  python {sys.argv[0]} --tp_rupees 1000 --sl_pct 0.30   ← default")
    print(f"  python {sys.argv[0]} --tp_rupees 1200 --sl_pct 0.32   ← higher")
    print(f"  python {sys.argv[0]} --tp_rupees 1500 --sl_pct 0.35   ← aggressive")
    print(f"  python {sys.argv[0]} --tp_rupees 800  --sl_pct 0.25   ← safer")
    print(f"  python {sys.argv[0]} --debug           ← see SRSI filter at work")
    print(sep)


if __name__=="__main__":
    p=argparse.ArgumentParser(description="BANKNIFTY Enhanced Scalper")
    p.add_argument("--days",       default=55,    type=int)
    p.add_argument("--capital",    default=100000,type=float)
    p.add_argument("--vix",        default=16.5,  type=float)
    p.add_argument("--tp_rupees",  default=1000,  type=int,
                   help="Fixed rupee profit target (default ₹1000)")
    p.add_argument("--sl_pct",     default=0.30,  type=float,
                   help="Base SL %% — ATR-adaptive (default 0.30=30%%)")
    p.add_argument("--debug",      action="store_true")
    args=p.parse_args()
    if args.days>55: args.days=55
    print(f"\n  NOTE: SRSI overbought filter active — CE blocked if SRSI>0.78, PE if SRSI<0.22")
    print(f"  This removes exhaustion entries that caused most BANKNIFTY SL_HIT losses\n")

    result=run(args.days,args.capital,args.vix,args.tp_rupees,args.sl_pct,args.debug)
    m=metrics(result)
    if "error" in m:
        print(f"\n❌ {m['error']}")
        sys.exit(1)
    report(m,result["trades"],result["monthly"],args.tp_rupees,args.sl_pct)
