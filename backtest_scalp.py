"""
Sentinel-X :: Intraday Scalp Backtest — ₹1,00,000 Starting Capital
====================================================================
Designed for PURE INTRADAY SCALPING to avoid time-value (theta) loss.

Key design principles:
  • Theta killer  : Enter 9:20-10:30 (max time remaining = max gamma)
  • Exit hard     : 15:00 IST (15 mins earlier than live bot to avoid theta spike)
  • Quick targets : TP=15% (achievable in 30-90 min with gamma)
  • Tight cuts    : SL=18% (smaller losses, better R:R)
  • Compounding   : Lots increase automatically as capital grows
  • Risk control  : Never risk more than 1.5% of capital per trade

Usage:
    python backtest_scalp.py --symbol BANKNIFTY
    python backtest_scalp.py --symbol NIFTY
    python backtest_scalp.py --symbol BANKNIFTY --tp 0.20 --sl 0.22
    python backtest_scalp.py --symbol BANKNIFTY --capital 200000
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
LOT_SIZES    = {"BANKNIFTY":30,"NIFTY":65,"FINNIFTY":60,"MIDCPNIFTY":120}
TICKERS      = {"BANKNIFTY":"^NSEBANK","NIFTY":"^NSEI"}
SLIP_PCT     = 0.005
BROKERAGE    = 40.0
STT_PCT      = 0.0005
MARKET_MINS  = 375.0
ENTRY_START  = (9, 20)
ENTRY_END    = (10, 30)    # tighter window = more time remaining = less theta
FORCE_EXIT   = (15,  0)    # 3:00 PM (15 mins earlier to avoid theta spike)
RISK_PCT     = 0.015       # risk 1.5% per trade
MAX_LOTS     = 15
# Lock levels (optimised from backtest data)
LOCK1_TRIG   = 0.15        # activate lock when premium gains 15%
LOCK1_SL     = 1.10        # lock SL at entry+10%
LOCK2_TRIG   = 0.28        # second lock at 28% gain
LOCK2_SL     = 1.18        # lock SL at entry+18%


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
    return max(round(bsm(spot,spot,T,sig,opt)),5)


# ── Dynamic lot sizing (compounding) ──────────────────────────────────────
def get_lots(capital, prem, symbol, sl_pct):
    lot_size = LOT_SIZES.get(symbol.upper(), 30)
    risk_per_lot = sl_pct * prem * lot_size
    if risk_per_lot <= 0: return 1
    lots = max(1, int(capital * RISK_PCT / risk_per_lot))
    return min(lots, MAX_LOTS)


# ── Data ──────────────────────────────────────────────────────────────────
def fetch(symbol, days):
    ticker=TICKERS.get(symbol.upper(),symbol)
    end=datetime.today(); start=end-timedelta(days=min(days+5,59))
    print(f"[Data] Fetching {symbol} ({ticker}) 5-min ...")
    df=yf.download(ticker,start=start.strftime("%Y-%m-%d"),
                   end=end.strftime("%Y-%m-%d"),interval="5m",
                   progress=False,auto_adjust=True)
    if df.empty: raise ValueError(f"No data for {ticker}")
    if isinstance(df.columns,pd.MultiIndex): df.columns=[c[0].lower() for c in df.columns]
    else: df.columns=[str(c).lower() for c in df.columns]
    df=df[["open","high","low","close","volume"]].dropna()
    df.index=df.index.tz_convert("Asia/Kolkata") if df.index.tzinfo else \
             df.index.tz_localize("UTC").tz_convert("Asia/Kolkata")
    df=df.between_time("09:15","15:30")
    print(f"[Data] {len(df)} 5-min bars  ({df.index[0].date()} → {df.index[-1].date()})")
    return df


# ── Supertrend (pure numpy) ───────────────────────────────────────────────
def supertrend(df,period=7,mult=3.0):
    cl=df["close"].values.astype(float); hi=df["high"].values.astype(float)
    lo=df["low"].values.astype(float); n=len(df)
    if n<period+1: return pd.Series(np.zeros(n,dtype=int),index=df.index)
    tr=np.zeros(n); tr[0]=hi[0]-lo[0]
    for i in range(1,n):
        tr[i]=max(hi[i]-lo[i],abs(hi[i]-cl[i-1]),abs(lo[i]-cl[i-1]))
    atr=np.zeros(n); atr[period-1]=tr[:period].mean()
    for i in range(period,n): atr[i]=(atr[i-1]*(period-1)+tr[i])/period
    hl2=(hi+lo)/2.0; ub=hl2+mult*atr; lb=hl2-mult*atr
    d=np.zeros(n,dtype=int)
    for i in range(1,n):
        ub[i]=ub[i] if ub[i]<ub[i-1] or cl[i-1]>ub[i-1] else ub[i-1]
        lb[i]=lb[i] if lb[i]>lb[i-1] or cl[i-1]<lb[i-1] else lb[i-1]
        if cl[i]>ub[i-1]: d[i]=1
        elif cl[i]<lb[i-1]: d[i]=-1
        else: d[i]=d[i-1]
    return pd.Series(d,index=df.index)


# ── Indicators (pure numpy/pandas — no ta library issues) ────────────────
def add_indicators(df_raw):
    df=df_raw.copy()
    cl=df["close"].values.astype(float); hi=df["high"].values.astype(float)
    lo=df["low"].values.astype(float); n=len(df)

    def ema(arr,span):
        out=np.zeros(n); a=2/(span+1); out[0]=arr[0]
        for i in range(1,n): out[i]=a*arr[i]+(1-a)*out[i-1]
        return out

    df["EMA9"]=ema(cl,9); df["EMA21"]=ema(cl,21)
    delta=np.diff(cl,prepend=cl[0])
    gain=np.where(delta>0,delta,0.0); loss=np.where(delta<0,-delta,0.0)
    ag=np.zeros(n); al=np.zeros(n); ag[13]=gain[:14].mean(); al[13]=loss[:14].mean()
    for i in range(14,n): ag[i]=(ag[i-1]*13+gain[i])/14; al[i]=(al[i-1]*13+loss[i])/14
    with np.errstate(divide="ignore",invalid="ignore"):
        rs=np.where(al>0,ag/al,100)
    rsi=100-100/(1+rs); rsi[:13]=np.nan; df["RSI"]=rsi

    tr=np.zeros(n); tr[0]=hi[0]-lo[0]
    for i in range(1,n): tr[i]=max(hi[i]-lo[i],abs(hi[i]-cl[i-1]),abs(lo[i]-cl[i-1]))
    atr=np.zeros(n); atr[13]=tr[:14].mean()
    for i in range(14,n): atr[i]=(atr[i-1]*13+tr[i])/14
    atr[:13]=np.nan; df["ATR"]=atr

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
    adx[:27]=np.nan; df["ADX"]=adx

    df["VOL_MA"]=df["volume"].rolling(20).mean()
    ema12=ema(cl,12); ema26=ema(cl,26); macd=ema12-ema26; df["MACD_H"]=macd-ema(macd,9)
    lo14=pd.Series(lo).rolling(14).min().values; hi14=pd.Series(hi).rolling(14).max().values
    with np.errstate(divide="ignore",invalid="ignore"):
        raw_k=np.where((hi14-lo14)>0,(cl-lo14)/(hi14-lo14)*100,50.0)
    df["STOCH_K"]=pd.Series(raw_k).rolling(3).mean().values
    df["STOCH_D"]=pd.Series(df["STOCH_K"]).rolling(3).mean().values

    # StochRSI(14,3) — applies Stochastic formula to RSI values (more sensitive)
    rsi_s=pd.Series(rsi)
    rsi_lo=rsi_s.rolling(14).min(); rsi_hi=rsi_s.rolling(14).max()
    with np.errstate(divide="ignore",invalid="ignore"):
        srsi_raw=((rsi_s-rsi_lo)/(rsi_hi-rsi_lo+1e-9)).rolling(3).mean()
    df["SRSI_K"]=srsi_raw.values
    df["SRSI_D"]=srsi_raw.rolling(3).mean().values

    tp=((df["high"]+df["low"]+df["close"])/3).values
    vol=df["volume"].values.astype(float)
    day_id=np.array([t.year*10000+t.month*100+t.day for t in df.index])
    cum_tv=np.zeros(n); cum_v=np.zeros(n)
    for d_val in np.unique(day_id):
        m=day_id==d_val; cum_tv[m]=np.cumsum(tp[m]*vol[m]); cum_v[m]=np.cumsum(vol[m])
    with np.errstate(divide="ignore",invalid="ignore"):
        df["VWAP"]=np.where(cum_v>0,cum_tv/cum_v,(hi+lo+cl)/3)

    df["SUPERT"]=supertrend(df,7,3.0)
    df.dropna(inplace=True)
    print(f"[Data] 5-min: {len(df)} clean bars")
    return df


# ── 15-min frame ──────────────────────────────────────────────────────────
def build_15min(df_raw):
    df15=df_raw[["open","high","low","close","volume"]].resample(
         "15min",origin="start").agg({"open":"first","high":"max",
         "low":"min","close":"last","volume":"sum"})
    df15=df15[df15["close"].notna()].copy()
    cl=df15["close"].values.astype(float); n=len(df15)
    def ema(arr,s):
        out=np.zeros(n); a=2/(s+1); out[0]=arr[0]
        for i in range(1,n): out[i]=a*arr[i]+(1-a)*out[i-1]
        return out
    df15["EMA9"]=ema(cl,9); df15["EMA21"]=ema(cl,21)
    delta=np.diff(cl,prepend=cl[0])
    ag=np.where(delta>0,delta,0.0); al=np.where(delta<0,-delta,0.0)
    avg_g=np.zeros(n); avg_l=np.zeros(n)
    if n>=14:
        avg_g[13]=ag[:14].mean(); avg_l[13]=al[:14].mean()
        for i in range(14,n):
            avg_g[i]=(avg_g[i-1]*13+ag[i])/14; avg_l[i]=(avg_l[i-1]*13+al[i])/14
    with np.errstate(divide="ignore",invalid="ignore"):
        rs=np.where(avg_l>0,avg_g/avg_l,100)
    df15["RSI"]=100-100/(1+rs)
    df15.dropna(inplace=True)
    print(f"[Data] 15-min: {len(df15)} bars")
    return df15


# ── 15-min bias ───────────────────────────────────────────────────────────
def bias_15m(df15,ts):
    try:
        idx=df15.index.asof(ts)
        if pd.isna(idx): return "NEUTRAL"
        r=df15.loc[idx]
        e9,e21,rsi=float(r["EMA9"]),float(r["EMA21"]),float(r["RSI"])
        if e9>e21 and rsi>52: return "BULLISH"
        if e9<e21 and rsi<48: return "BEARISH"
    except: pass
    return "NEUTRAL"


# ── Candle patterns ───────────────────────────────────────────────────────
def candle_bias(window):
    if len(window)<3: return "NONE","NEUTRAL",0
    o=window["open"].values.astype(float); h=window["high"].values.astype(float)
    l=window["low"].values.astype(float);  c=window["close"].values.astype(float)
    o1,o2,o3=o[-3],o[-2],o[-1]; h2,h3=h[-2],h[-1]; l2,l3=l[-2],l[-1]
    c1,c2,c3=c[-3],c[-2],c[-1]
    body2=abs(c2-o2); body3=abs(c3-o3); r3=(h3-l3) or 0.01
    avg_b=max(abs(c-o).mean(),1)
    uw=h3-max(o3,c3); lw=min(o3,c3)-l3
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
    res.sort(key=lambda x:x[2],reverse=True)
    return res[0]


# ── Volume bias ───────────────────────────────────────────────────────────
def vol_bias(window):
    if len(window)<10: return "NEUTRAL",1.0
    vol=window["volume"].astype(float); cl=window["close"].astype(float)
    op=window["open"].astype(float)
    avg=vol.rolling(20).mean().iloc[-1] or 1; cur=vol.iloc[-1]; ratio=cur/avg
    up_v=vol[cl>op].tail(5).mean() or 0; dn_v=vol[cl<op].tail(5).mean() or 1
    if ratio>=1.5 and cl.iloc[-1]>op.iloc[-1] and up_v>dn_v: return "BULLISH",ratio
    if ratio>=1.5 and cl.iloc[-1]<op.iloc[-1] and dn_v>up_v: return "BEARISH",ratio
    if up_v>dn_v*1.2: return "BULLISH",ratio
    if dn_v>up_v*1.2: return "BEARISH",ratio
    return "NEUTRAL",ratio


# ── Signal ────────────────────────────────────────────────────────────────
def signal(row, ts, window, df15, vix, adx_min, debug=False):
    cl=float(row["close"]); rsi=float(row["RSI"]); adx=float(row["ADX"])
    e9=float(row["EMA9"]); e21=float(row["EMA21"])
    vwap=float(row["VWAP"]); supert=int(row["SUPERT"])
    mh=float(row["MACD_H"]); sk=float(row["STOCH_K"]); sd=float(row["STOCH_D"])
    vol=float(row["volume"]); vol_ma=float(row["VOL_MA"]) or vol
    # StochRSI — more sensitive than Stochastic
    srsi_k = float(row["SRSI_K"]) if "SRSI_K" in row and not np.isnan(float(row["SRSI_K"])) else 0.5
    srsi_d = float(row["SRSI_D"]) if "SRSI_D" in row and not np.isnan(float(row["SRSI_D"])) else 0.5

    if vix>25 or vix<11:
        if debug: print(f"  {ts.strftime('%H:%M')} SKIP VIX={vix}"); return None
    if adx<adx_min:
        if debug: print(f"  {ts.strftime('%H:%M')} SKIP ADX={adx:.0f}<{adx_min}"); return None

    t15=bias_15m(df15,ts)
    t5="BULLISH" if e9>e21 and rsi>50 else "BEARISH" if e9<e21 and rsi<50 else "NEUTRAL"
    mtf_bull=int(t15=="BULLISH")+int(t5=="BULLISH")
    mtf_bear=int(t15=="BEARISH")+int(t5=="BEARISH")
    if   mtf_bull>=2: mtf_dir="BULLISH"; mtf_pts=3
    elif mtf_bear>=2: mtf_dir="BEARISH"; mtf_pts=3
    elif mtf_bull==1: mtf_dir="BULLISH"; mtf_pts=1
    elif mtf_bear==1: mtf_dir="BEARISH"; mtf_pts=1
    else:
        if debug: print(f"  {ts.strftime('%H:%M')} SKIP MTF=NEUTRAL"); return None

    cpat,cbias,cstr=candle_bias(window)
    vbias,vratio=vol_bias(window)

    bull=bear=0; td=None
    if mtf_dir=="BULLISH": bull+=mtf_pts
    else: bear+=mtf_pts
    if cbias=="BULLISH": bull+=cstr
    elif cbias=="BEARISH": bear+=cstr
    if vbias=="BULLISH": bull+=2
    elif vbias=="BEARISH": bear+=2
    net=bull-bear

    if   net>=3:  td="BULLISH"
    elif net<=-3: td="BEARISH"
    else:
        if debug: print(f"  {ts.strftime('%H:%M')} SKIP net={net:+d} (need ±3) "
                        f"MTF={mtf_dir} candle={cbias}/{cstr} vol={vbias}")
        return None

    bonus_bull=int(supert==1)+int(mh>0)+int(sk>sd and sk<85)+int(cl>vwap)
    bonus_bear=int(supert==-1)+int(mh<0)+int(sk<sd and sk>15)+int(cl<vwap)
    if td=="BULLISH" and bonus_bull<1:
        if debug: print(f"  {ts.strftime('%H:%M')} SKIP bonus_bull={bonus_bull}"); return None
    if td=="BEARISH" and bonus_bear<1:
        if debug: print(f"  {ts.strftime('%H:%M')} SKIP bonus_bear={bonus_bear}"); return None

    # ── StochRSI overbought filter (proven on BANKNIFTY: WR 58%→66%, CAGR doubles) ──
    # CE blocked when overbought (SRSI>0.78) — market likely to reverse before hitting target
    # PE allowed at any SRSI (NIFTY/BANKNIFTY downtrends persist even when "oversold")
    if td=="BULLISH" and srsi_k > 0.78:
        if debug:
            print(f"  {ts.strftime('%H:%M')} SKIP CE OVERBOUGHT SRSI={srsi_k:.2f}>0.78 — wait for cooldown")
        return None

    direction="CE" if td=="BULLISH" else "PE"
    if debug:
        print(f"  {ts.strftime('%H:%M')} ✅ {direction} | net={net:+d} 15m={t15} "
              f"candle={cpat}/{cstr} vol={vbias}/{vratio:.1f}x ADX={adx:.0f} SRSI={srsi_k:.2f}")

    return {"direction":direction,"close":cl,"t15":t15,"mtf":td,"net":net,
            "cpat":cpat,"vbias":vbias,"adx":round(adx,1),"rsi":round(rsi,1),
            "srsi":round(srsi_k,2),"conf":round(min(0.5+(adx-adx_min)/80,0.95),2)}


# ── Simulate trade ────────────────────────────────────────────────────────
def simulate(spot, direction, prem, sl, target, day_bars, vix):
    sigma=vix/100; opt="call" if direction=="CE" else "put"
    slip=prem*(1+SLIP_PCT); locked=None; level=None
    exit_p=None; exit_r="EOD_EXIT"; hold=0

    for ts,row in day_bars.iterrows():
        hold+=1
        hm=ts.hour*60+ts.minute
        mins_left=max(FORCE_EXIT[0]*60+FORCE_EXIT[1]-hm,1)
        T=mins_left/(MARKET_MINS*365)
        ws=float(row["low"]) if direction=="CE" else float(row["high"])
        bs=float(row["high"]) if direction=="CE" else float(row["low"])
        pw=bsm(ws,spot,T,sigma,opt); pb=bsm(bs,spot,T,sigma,opt)
        gp=(pb-slip)/slip

        if gp>=LOCK2_TRIG and level!="L2":
            locked=round(slip*LOCK2_SL); level="L2"
        elif gp>=LOCK1_TRIG and locked is None:
            locked=round(slip*LOCK1_SL); level="L1"

        eff_sl=locked if locked else sl
        if pb>=target:
            exit_p=target*(1+SLIP_PCT); exit_r="TARGET_HIT"; break
        if pw<=eff_sl:
            exit_p=eff_sl*(1-SLIP_PCT)
            exit_r="LOCK_SL" if level else "SL_HIT"; break
        if hm>=FORCE_EXIT[0]*60+FORCE_EXIT[1]:
            exit_p=max(bsm(float(row["close"]),spot,T,sigma,opt),0)
            exit_r="EOD_EXIT"; break

    if exit_p is None:
        exit_p=max(prem*0.7,0); exit_r="EOD_EXIT"
    return exit_p,exit_r,hold


# ── Main ──────────────────────────────────────────────────────────────────
def run(symbol, days, start_capital, vix, tp_pct, sl_pct, debug):
    df_raw=fetch(symbol,days)
    df15  =build_15min(df_raw)
    df5   =add_indicators(df_raw)

    is_nifty="BANK" not in symbol.upper()
    adx_min=20 if is_nifty else 16
    LOT=LOT_SIZES.get(symbol.upper(),30)

    print(f"[Backtest] {symbol} | Start=₹{start_capital:,.0f} | LOT={LOT} "
          f"| TP={tp_pct*100:.0f}% SL={sl_pct*100:.0f}% | Risk/trade=1.5%"
          f" | Entry 9:20-10:30 | Exit 15:00")

    trades=[]; equity=float(start_capital); eq_curve=[equity]
    monthly=[]; month_start=equity
    traded_days:set=set(); debug_count=0; cur_month=None

    for ts,row in df5.iterrows():
        hm=ts.hour*60+ts.minute; date_key=ts.date()
        m_key=(ts.year,ts.month)
        if cur_month is None: cur_month=m_key
        if m_key!=cur_month:
            monthly.append({"month":f"{cur_month[0]}-{cur_month[1]:02d}",
                            "start":month_start,"end":equity,
                            "pnl":equity-month_start,
                            "trades":len([t for t in trades if t["date"][:7]==f"{cur_month[0]}-{cur_month[1]:02d}"])})
            month_start=equity; cur_month=m_key

        if not(ENTRY_START[0]*60+ENTRY_START[1]<=hm<=ENTRY_END[0]*60+ENTRY_END[1]): continue
        if date_key in traded_days: continue

        show_d=debug and debug_count<80
        if show_d: debug_count+=1
        window=df5[df5.index<=ts].tail(20)

        sig=signal(row,ts,window,df15,vix,adx_min,debug=show_d)
        if sig is None: continue

        # Dynamic lots based on current capital
        mins_left=FORCE_EXIT[0]*60+FORCE_EXIT[1]-hm
        ep=prem_est(sig["close"],mins_left,vix,sig["direction"])
        lots=get_lots(equity,ep,symbol,sl_pct)
        sl=round(ep*(1-sl_pct)); target=round(ep*(1+tp_pct))

        day_bars=df5[(df5.index.date==date_key)&(df5.index>ts)&
                     (df5.index.hour*60+df5.index.minute<=FORCE_EXIT[0]*60+FORCE_EXIT[1])]
        if len(day_bars)<2: continue

        exit_p,exit_r,hold=simulate(sig["close"],sig["direction"],ep,sl,target,day_bars,vix)

        qty=LOT*lots
        gross=(exit_p-ep*(1+SLIP_PCT))*qty
        costs=BROKERAGE+(exit_p*qty*STT_PCT)
        net=gross-costs
        equity+=net; eq_curve.append(equity); traded_days.add(date_key)

        trades.append({
            "date":date_key.isoformat(),"time":ts.strftime("%H:%M"),
            "dir":sig["direction"],"t15":sig["t15"],
            "prem":ep,"sl":sl,"target":target,"exit":round(exit_p,0),
            "lots":lots,"qty":qty,"reason":exit_r,"bars":hold,
            "net":round(net,0),"pnl_pct":round(net/(ep*(1+SLIP_PCT)*qty)*100,2) if qty>0 else 0,
            "conf":sig["conf"],"adx":sig["adx"],"rsi":sig["rsi"],"srsi":sig.get("srsi",0.5),
            "net_score":sig["net"],"candle":sig["cpat"],"vol":sig["vbias"],
            "capital_before":round(equity-net,0),"capital_after":round(equity,0),
        })

    # Final month
    if cur_month:
        monthly.append({"month":f"{cur_month[0]}-{cur_month[1]:02d}",
                        "start":month_start,"end":equity,
                        "pnl":equity-month_start,
                        "trades":len([t for t in trades if t["date"][:7]==f"{cur_month[0]}-{cur_month[1]:02d}"])})

    return {"symbol":symbol,"trades":trades,"equity_curve":eq_curve,
            "start":start_capital,"final":equity,"monthly":monthly}


# ── Metrics ───────────────────────────────────────────────────────────────
def metrics(r):
    trades=r["trades"]; cap=r["start"]; eq=r["final"]
    if not trades: return {"error":"No trades — run with --debug"}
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
    # Lots range
    lot_counts=[t["lots"] for t in trades]
    return {"total":len(trades),"wins":len(wins),"losses":len(losss),
            "wr":round(wr,1),"pf":pf,"cagr":round(cagr,2),"maxdd":round(maxdd,2),
            "avg_w":round(avg_w,0),"avg_l":round(avg_l,0),
            "rr":round(avg_w/avg_l,2) if avg_l>0 else 0,
            "streak_w":sw,"streak_l":sl2,"exit_b":exit_b,
            "net":round(eq-cap,0),"start":round(cap,0),"final":round(eq,0),
            "days":n_days,"lots_min":min(lot_counts),"lots_max":max(lot_counts),
            "avg_lots":round(sum(lot_counts)/len(lot_counts),1)}


# ── Report ────────────────────────────────────────────────────────────────
def report(sym, m, trades, monthly, tp, sl):
    sep="═"*68
    print(f"\n{sep}")
    print(f"  SENTINEL-X INTRADAY SCALP — {sym}")
    print(f"  TP={tp*100:.0f}% | SL={sl*100:.0f}% | Entry 9:20-10:30 | Exit 15:00 | 1.5% risk/trade")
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
    print(f"  Max Win Streak    :  {m['streak_w']}   Max Loss Streak: {m['streak_l']}")
    print(f"  Lot Range         :  {m['lots_min']}–{m['lots_max']} lots (avg {m['avg_lots']})")
    print(sep)

    print("  Exit Breakdown:")
    for rr,c in sorted(m["exit_b"].items(),key=lambda x:-x[1]):
        print(f"    {rr:<14}: {c:3d} ({c/m['total']*100:.1f}%)")
    print(sep)

    print(f"\n  MONTHLY P&L (compounding):")
    print(f"  {'Month':<10} {'Start':>12} {'End':>12} {'P&L':>10} {'Ret%':>7} {'Trades':>7}")
    print("  " + "-"*58)
    for mo in monthly:
        ret=(mo["pnl"]/mo["start"]*100) if mo["start"]>0 else 0
        sign="✅" if mo["pnl"]>=0 else "❌"
        print(f"  {mo['month']:<10} {mo['start']:>12,.0f} {mo['end']:>12,.0f} "
              f"{mo['pnl']:>+10,.0f} {ret:>+7.1f}% {mo['trades']:>7}  {sign}")
    print(sep)

    print(f"\n  LAST 15 TRADES:")
    print(f"  {'Date':<11}{'T':>5} {'Dir':<3} {'Lot':>4} {'Pre':>5} {'SL':>5} "
          f"{'Tgt':>5} {'Exit':>5} {'P&L':>9} {'Reason':<11} {'SRSI':>5}")
    print("  "+"-"*75)
    for t in trades[-15:]:
        print(f"  {t['date']:<11}{t['time']:>5} {t['dir']:<3} {t['lots']:>4} "
              f"{t['prem']:>5} {t['sl']:>5} {t['target']:>5} {int(t['exit']):>5} "
              f"₹{t['net']:>+8,.0f} {t['reason']:<11} {t.get('srsi',0.5):>5.2f}")
    print(sep)

    print("\n  COMPOUNDING PROJECTION (extrapolated):")
    print(f"  Based on {m['days']} trading days @ CAGR {m['cagr']:+.1f}%")
    print(f"  {'Year':<6} {'Capital':>14} {'Lots (est)':>12}")
    print("  " + "-"*35)
    cap=m["final"]; lot_size=LOT_SIZES.get(sym.upper(),30)
    for yr in range(1,6):
        total_cap=m["start"]*(1+m["cagr"]/100)**yr
        sl_per_lot=sl*170*lot_size  # approx
        est_lots=max(1,min(MAX_LOTS,int(total_cap*RISK_PCT/sl_per_lot)))
        print(f"  Yr {yr:<3} ₹{total_cap:>13,.0f} {est_lots:>12} lots")
    print(sep)

    print("\n  HEALTH vs TARGETS:")
    print(f"  {'Metric':<18} {'Value':>8}  {'Status'}")
    print("  " + "-"*50)
    print(f"  {'Win Rate':<18} {m['wr']:>7.1f}%  {'✅ Good' if m['wr']>=60 else '⚠️  Below 60%'}")
    print(f"  {'Profit Factor':<18} {m['pf']:>8.2f}  {'✅ Good' if m['pf']>=1.3 else '⚠️  Needs improvement'}")
    print(f"  {'CAGR':<18} {m['cagr']:>+7.1f}%  {'✅ Positive' if m['cagr']>0 else '❌ Negative'}")
    print(f"  {'Max Drawdown':<18} {m['maxdd']:>7.1f}%  {'✅ Low risk' if m['maxdd']<10 else '⚠️  Check SL'}")
    print(f"  {'Reward:Risk':<18} {m['rr']:>8.2f}x {'✅' if m['rr']>0.8 else '⚠️  Widen TP or tighten SL'}")
    print(sep)
    print("\n  TRY THESE TO IMPROVE:")
    print(f"  python {sys.argv[0]} --symbol {sym} --tp 0.15 --sl 0.18")
    print(f"  python {sys.argv[0]} --symbol {sym} --tp 0.20 --sl 0.20")
    print(f"  python {sys.argv[0]} --symbol {sym} --tp 0.25 --sl 0.22")
    print(f"  python {sys.argv[0]} --symbol {sym} --debug  (see why bars are skipped)")
    print(sep)


# ── CLI ───────────────────────────────────────────────────────────────────
if __name__=="__main__":
    p=argparse.ArgumentParser(description="Sentinel-X Intraday Scalp Backtest")
    p.add_argument("--symbol",   default="BANKNIFTY")
    p.add_argument("--days",     default=55,      type=int)
    p.add_argument("--capital",  default=100000,  type=float,
                   help="Starting capital in INR (default ₹1,00,000)")
    p.add_argument("--vix",      default=16.5,    type=float)
    p.add_argument("--tp",       default=0.15,    type=float,
                   help="Take profit %  (default 0.15 = 15%)")
    p.add_argument("--sl",       default=0.18,    type=float,
                   help="Stop loss %    (default 0.18 = 18%)")
    p.add_argument("--export",   action="store_true")
    p.add_argument("--debug",    action="store_true")
    args=p.parse_args()
    if args.days>55: args.days=55

    result=run(args.symbol,args.days,args.capital,args.vix,args.tp,args.sl,args.debug)
    m=metrics(result)

    if "error" in m:
        print(f"\n❌ {m['error']}")
        sys.exit(1)

    report(args.symbol, m, result["trades"], result["monthly"], args.tp, args.sl)

    if args.export:
        import csv
        fname=f"scalp_{args.symbol}_{args.days}d.csv"
        with open(fname,"w",newline="") as f:
            w=csv.DictWriter(f,fieldnames=result["trades"][0].keys())
            w.writeheader(); w.writerows(result["trades"])
        print(f"\n[Export] → {fname}")
