import sys,json,time,math,statistics,pathlib
from datetime import datetime,date
sys.path.insert(0,'.')
from config.settings import settings
from SmartApi import SmartConnect
import pyotp

api=SmartConnect(api_key=settings.angel_api_key)
totp=pyotp.TOTP(settings.angel_totp_secret).now()
d=api.generateSession(settings.angel_client_id,settings.angel_password,totp)
print("Login:",d.get('status'))

INSTRUMENTS={
    "NIFTY":     {"token":"99926000","exchange":"NSE","lot":65},
    "BANKNIFTY": {"token":"99926009","exchange":"NSE","lot":30},
    "MIDCPNIFTY":{"token":"99926022","exchange":"NSE","lot":120},
    "NIFTYNXT50":{"token":"99926013","exchange":"NSE","lot":25},
}

def ema(c,p):
    k=2/(p+1);e=c[0];r=[e]
    for x in c[1:]:e=x*k+e*(1-k);r.append(e)
    return r

def rsi(c,p=14):
    if len(c)<p+1:return [50]*len(c)
    g,l=[],[]
    for i in range(1,len(c)):
        dv=c[i]-c[i-1];g.append(max(dv,0));l.append(max(-dv,0))
    ag=sum(g[:p])/p;al=sum(l[:p])/p;r=[50]*(p+1)
    for i in range(p,len(g)):
        ag=(ag*(p-1)+g[i])/p;al=(al*(p-1)+l[i])/p
        rs=ag/al if al>0 else 100;r.append(100-100/(1+rs))
    return r

def macd(c,fast=12,slow=26,signal=9):
    ef=ema(c,fast);es=ema(c,slow)
    ml=[ef[i]-es[i] for i in range(len(c))]
    k=2/(signal+1);sg=ml[0];sl_=[sg]
    for v in ml[1:]:sg=v*k+sg*(1-k);sl_.append(sg)
    hist=[ml[i]-sl_[i] for i in range(len(c))]
    return ml,sl_,hist

def atr_s(h,l2,c,p=14):
    trs=[]
    for i in range(1,len(c)):
        trs.append(max(h[i]-l2[i],abs(h[i]-c[i-1]),abs(l2[i]-c[i-1])))
    a=trs[0];res=[trs[0]]
    for v in trs[1:]:a=(a*(p-1)+v)/p;res.append(a)
    return [res[0]]+res

def supertrend(h,l2,c,p=10,mult=3.0):
    at=atr_s(h,l2,c,p);n=len(c)
    ub=[((h[i]+l2[i])/2)+mult*at[i] for i in range(n)]
    lb=[((h[i]+l2[i])/2)-mult*at[i] for i in range(n)]
    f_ub=[ub[0]];f_lb=[lb[0]]
    for i in range(1,n):
        f_lb.append(lb[i] if lb[i]>f_lb[-1] or c[i-1]<f_lb[-1] else f_lb[-1])
        f_ub.append(ub[i] if ub[i]<f_ub[-1] or c[i-1]>f_ub[-1] else f_ub[-1])
    trend=[1]*n;st_line=[f_lb[0]]
    for i in range(1,n):
        prev=st_line[-1]
        if prev==f_ub[i-1]:
            cur=f_lb[i] if c[i]>f_ub[i-1] else f_ub[i]
        else:
            cur=f_ub[i] if c[i]<f_lb[i-1] else f_lb[i]
        st_line.append(cur);trend[i]=1 if c[i]>cur else -1
    return trend,st_line

def adx_s(h,l2,c,p=14):
    if len(c)<p+2:return [20]*len(c)
    tr,pd,nd=[],[],[]
    for i in range(1,len(c)):
        tr.append(max(h[i]-l2[i],abs(h[i]-c[i-1]),abs(l2[i]-c[i-1])))
        pdm=h[i]-h[i-1];ndm=l2[i-1]-l2[i]
        pd.append(max(pdm,0) if pdm>ndm else 0)
        nd.append(max(ndm,0) if ndm>pdm else 0)
    def sm(x):
        s=sum(x[:p]);r=[s]
        for v in x[p:]:s=s-s/p+v;r.append(s)
        return r
    at=sm(tr);ps=sm(pd);ns=sm(nd);dx=[]
    for i in range(len(at)):
        pi=100*ps[i]/at[i] if at[i]>0 else 0
        ni=100*ns[i]/at[i] if at[i]>0 else 0
        dx.append(100*abs(pi-ni)/(pi+ni) if pi+ni>0 else 0)
    av=sum(dx[:p])/p;res=[20]*(p+1);res.append(av)
    for x in dx[p:]:av=(av*(p-1)+x)/p;res.append(av)
    return res[:len(c)]

def vol_avg(v,p=20):
    return [sum(v[max(0,i-p):i+1])/min(i+1,p) for i in range(len(v))]

def prem(spot,days=5):
    return max(20,round(0.4*0.15*spot*math.sqrt(max(days,1)/365),2))

def fetch(sym,tok,exch):
    try:
        r=api.getCandleData({"exchange":exch,"symboltoken":tok,
            "interval":"ONE_DAY",
            "fromdate":"2021-04-01 09:00",
            "todate":"2026-04-19 15:30"})
        if r and r.get("data"):
            D=r["data"]
            return {"dt":[x[0][:10] for x in D],
                    "h":[float(x[2]) for x in D],
                    "l":[float(x[3]) for x in D],
                    "c":[float(x[4]) for x in D],
                    "v":[float(x[5]) for x in D]}
    except Exception as e:print(f" err:{e}")
    return None

def bt(sym,cfg):
    print(f"\n  {sym}...",end=" ",flush=True)
    data=fetch(sym,cfg["token"],cfg["exchange"])
    if not data:print("No data");return None
    C=data["c"];H=data["h"];L=data["l"];V=data["v"];DT=data["dt"]
    n=len(C);print(f"{n} candles")
    if n<100:return None

    e9=ema(C,9);e21=ema(C,21);e50=ema(C,50)
    R=rsi(C,14);R_MA=ema(R,9)
    _,_,HIST=macd(C,12,26,9)
    AT14=atr_s(H,L,C,14)
    ADX=adx_s(H,L,C,14)
    VA=vol_avg(V,20)
    ST1,_=supertrend(H,L,C,10,3.0)
    ST2,_=supertrend(H,L,C,14,2.0)
    ST3,_=supertrend(H,L,C,7,3.0)
    # Pad all lists to length n
    def pad(lst,n,val=20):
        return [val]*(n-len(lst))+lst if len(lst)<n else lst
    ADX=pad(ADX,n,20);HIST=pad(HIST,n,0)
    AT14=pad(AT14,n,1);VA=pad(VA,n,1)
    ST1=pad(ST1,n,1);ST2=pad(ST2,n,1);ST3=pad(ST3,n,1)
    R=pad(R,n,50);R_MA=pad(R_MA,n,50)
    e9=pad(e9,n,C[0]);e21=pad(e21,n,C[0]);e50=pad(e50,n,C[0])

    lot=cfg["lot"];trades=[];wins=losses=0
    total_pnl=0.0;capital=500000.0;equity=[capital]
    monthly={};ot=None;last_dt="";best_p=0

    for i in range(90,n):
        c=C[i];r=R[i];dt=DT[i];mk=dt[:7]
        rma=R_MA[i];hist=HIST[i]
        e9i=e9[i];e21i=e21[i];e50i=e50[i]
        st1=ST1[i];st2=ST2[i];st3=ST3[i]
        adxi=ADX[i];vol=V[i];va=VA[i];at14=AT14[i]

        if ot:
            ir=(c-C[i-1])/C[i-1]
            d2=1 if ot["a"]=="CE" else -1
            np=max(1.0,ot["en"]*(1+ir*0.5*d2))
            if d2==1 and np>best_p:best_p=np
            if d2==-1 and np<best_p:best_p=np

            # Trailing SL
            trail=ot["sl"]
            gain=(np-ot["en"])/ot["en"]*100 if d2==1 else (ot["en"]-np)/ot["en"]*100
            if gain>30:trail=ot["en"]*1.10 if d2==1 else ot["en"]*0.90
            if gain>60:
                if d2==1:trail=ot["en"]+(best_p-ot["en"])*0.5
                else:trail=ot["en"]-(ot["en"]-best_p)*0.5

            ex=None;ep=np
            if d2==1 and np<=trail:ex="SL";ep=trail
            elif d2==-1 and np>=trail:ex="SL";ep=trail
            elif d2==1 and np>=ot["tg"]:ex="TGT";ep=ot["tg"]
            elif d2==-1 and np<=ot["tg"]:ex="TGT";ep=ot["tg"]
            elif i-ot["b"]>=6:ex="6D";ep=np
            elif ot["a"]=="CE" and st3==-1 and st1==-1:ex="STREV";ep=np
            elif ot["a"]=="PE" and st3==1 and st1==1:ex="STREV";ep=np

            if ex:
                pnl=(ep-ot["en"])*lot if d2==1 else (ot["en"]-ep)*lot
                total_pnl+=pnl;capital+=pnl;equity.append(capital)
                monthly[mk]=monthly.get(mk,0)+pnl
                wins+=pnl>0;losses+=pnl<=0
                trades.append({"dt":dt,"a":ot["a"],"en":ot["en"],
                    "ex":round(ep,2),"pnl":round(pnl,2),"r":ex})
                ot=None;best_p=0
            continue

        if dt==last_dt:continue

        b_sc=[st1==1,st2==1,st3==1,e9i>e21i>e50i,
              52<r<70 and r>rma,
              hist>0 and HIST[i]>HIST[i-1],
              adxi>22,
              vol>va*1.15 and H[i]>H[i-1]]
        bear_sc=[st1==-1,st2==-1,st3==-1,e9i<e21i<e50i,
                 28<r<48 and r<rma,
                 hist<0 and HIST[i]<HIST[i-1],
                 adxi>22,
                 vol>va*1.15 and L[i]<L[i-1]]

        bc=sum(b_sc);brc=sum(bear_sc)
        is_bull=bc>=6;is_bear=brc>=6

        if is_bull and i>5:
            if C[i]>max(C[i-5:i]) and R[i]<max(R[i-5:i])-3:is_bull=False
        if is_bear and i>5:
            if C[i]<min(C[i-5:i]) and R[i]>min(R[i-5:i])+3:is_bear=False

        if not is_bull and not is_bear:continue

        try:
            dto=datetime.strptime(dt,"%Y-%m-%d")
            days=(1-dto.weekday())%7 or 7
        except:days=5

        p=prem(c,days=days)
        atr_m=1.2 if adxi>30 else 1.5
        sl_pts=at14*atr_m/c*p
        sl=round(max(p*0.72,p-sl_pts),2)
        rr=3.0
        if adxi>35:rr=3.5
        if bc==8 or brc==8:rr=4.0
        tg=round(p+(p-sl)*rr,2)
        action="CE" if is_bull else "PE"
        best_p=p;score=bc if is_bull else brc
        ot={"a":action,"en":p,"b":i,"sl":sl,"tg":tg,"score":score}
        last_dt=dt

    nt=len(trades)
    if nt==0:return {"symbol":sym,"trades":0}
    wr=round(wins/nt*100,2)
    wp=[t["pnl"] for t in trades if t["pnl"]>0]
    lp=[abs(t["pnl"]) for t in trades if t["pnl"]<=0]
    aw=round(sum(wp)/len(wp),2) if wp else 0
    al=round(sum(lp)/len(lp),2) if lp else 0
    pf=round(sum(wp)/sum(lp),2) if sum(lp)>0 else 9.99
    peak=equity[0];mdd=0
    for v in equity:
        if v>peak:peak=v
        dd=(peak-v)/peak*100
        if dd>mdd:mdd=dd
    reasons={}
    for t in trades:reasons[t["r"]]=reasons.get(t["r"],0)+1
    return {"symbol":sym,"trades":nt,"wins":wins,"losses":losses,
            "win_rate":wr,"total_pnl":round(total_pnl,2),
            "avg_win":aw,"avg_loss":al,"profit_factor":pf,
            "max_dd":round(mdd,2),"exit_reasons":reasons,"monthly":monthly}

print("\n"+"="*65)
print("  SENTINEL-X ELITE STRATEGY v4")
print("  Triple Supertrend+ATR-SL+MACD+RSI-MA+ADX+Volume")
print("  Entry: 6/8 conditions | Trailing SL | Dynamic RR 3-4:1")
print("="*65)

results=[]
for sym,cfg in INSTRUMENTS.items():
    r=bt(sym,cfg)
    if r:results.append(r)
    time.sleep(0.5)

print("\n"+"="*65)
print(f"\n  {'Symbol':<12}{'Trades':>7}{'WinRate':>9}{'PF':>7}{'MaxDD':>8}{'P&L':>14}")
print(f"  {'-'*58}")
gp=gt=gw=0
for r in results:
    if not r.get("trades"):continue
    e="✅" if r["total_pnl"]>0 else "❌"
    pfe="✅" if r["profit_factor"]>=2.0 else "⚡"
    print(f"  {r['symbol']:<12}{r['trades']:>7}{r['win_rate']:>8}% "
          f" {pfe}{r['profit_factor']:>5}  {r['max_dd']:>5}%"
          f"  {'+'if r['total_pnl']>0 else ''}₹{r['total_pnl']:>10,.0f} {e}")
    gp+=r["total_pnl"];gt+=r["trades"];gw+=r["wins"]

print(f"  {'-'*58}")
ovr=round(gw/gt*100,2) if gt>0 else 0
print(f"  {'COMBINED':<12}{gt:>7}{ovr:>8}%")
print(f"\n  Combined P&L : ₹{gp:,.0f}")
print(f"  Monthly avg  : ₹{round(gp/60):,}")
print(f"  Trades/year  : {round(gt/5)}")

for r in results:
    if not r.get("trades"):continue
    print(f"\n  {r['symbol']} | WR:{r['win_rate']}% | PF:{r['profit_factor']} | DD:{r['max_dd']}%")
    print(f"    Exits: {r['exit_reasons']}")
    if r.get("monthly") and r["monthly"]:
        bm=max(r["monthly"],key=r["monthly"].get)
        wm=min(r["monthly"],key=r["monthly"].get)
        print(f"    Best:{bm} ₹{r['monthly'][bm]:,.0f} | Worst:{wm} ₹{r['monthly'][wm]:,.0f}")

pathlib.Path("data").mkdir(exist_ok=True)
pathlib.Path("data/backtest_v4.json").write_text(json.dumps(results,indent=2))
print("\n  Saved: data/backtest_v4.json")
print("="*65)