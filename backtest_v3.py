import sys, json, time, math, statistics, pathlib
from datetime import datetime, date, timedelta
sys.path.insert(0,'.')
from config.settings import settings
from SmartApi import SmartConnect
import pyotp

api = SmartConnect(api_key=settings.angel_api_key)
totp = pyotp.TOTP(settings.angel_totp_secret).now()
d = api.generateSession(settings.angel_client_id, settings.angel_password, totp)
print("Login:", d.get('status'))

INSTRUMENTS = {
    "NIFTY":     {"token":"99926000","exchange":"NSE","lot":65},
    "BANKNIFTY": {"token":"99926009","exchange":"NSE","lot":30},
    "FINNIFTY":  {"token":"99926037","exchange":"NSE","lot":60},
    "MIDCPNIFTY":{"token":"99926022","exchange":"NSE","lot":120},
}

def ema(c,p):
    k=2/(p+1);e=c[0];r=[e]
    for x in c[1:]:e=x*k+e*(1-k);r.append(e)
    return r

def rsi(c,p=14):
    if len(c)<p+1:return [50]*len(c)
    g,l=[],[]
    for i in range(1,len(c)):
        d=c[i]-c[i-1];g.append(max(d,0));l.append(max(-d,0))
    ag=sum(g[:p])/p;al=sum(l[:p])/p;r=[50]*(p+1)
    for i in range(p,len(g)):
        ag=(ag*(p-1)+g[i])/p;al=(al*(p-1)+l[i])/p
        rs=ag/al if al>0 else 100;r.append(100-100/(1+rs))
    return r

def adx(h,l2,c,p=14):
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
    a=sum(dx[:p])/p;res=[20]*(p*2+1)
    for x in dx[p:]:a=(a*(p-1)+x)/p;res.append(a)
    return res[:len(c)]

def prem(spot,days=5):
    return max(15,round(0.4*0.15*spot*math.sqrt(max(days,1)/365),2))

def fetch(sym,tok,exch):
    try:
        r=api.getCandleData({"exchange":exch,"symboltoken":tok,
            "interval":"ONE_DAY",
            "fromdate":"2021-04-01 09:00",
            "todate":"2026-04-17 15:30"})
        if r and r.get("data"):
            D=r["data"]
            return {"dt":[x[0][:10] for x in D],
                    "h":[float(x[2]) for x in D],
                    "l":[float(x[3]) for x in D],
                    "c":[float(x[4]) for x in D]}
    except Exception as e:
        print(f"  Error: {e}")
    return None

def bt(sym,cfg):
    print(f"\n  📊 {sym}...",end=" ")
    data=fetch(sym,cfg["token"],cfg["exchange"])
    if not data:print("No data");return None
    C=data["c"];H=data["h"];L=data["l"];DT=data["dt"]
    n=len(C);print(f"{n} candles")
    if n<60:return None

    e9=ema(C,9);e21=ema(C,21);e50=ema(C,50)
    R=rsi(C);A=adx(H,L,C)

    lot=cfg["lot"];trades=[];wins=losses=0
    total_pnl=0.0;capital=500000.0;equity=[capital]
    monthly={};ot=None;last_dt=""

    for i in range(55,n):
        c=C[i];r=R[i];a=A[i];dt=DT[i];mk=dt[:7]
        e9i=e9[i];e21i=e21[i];e50i=e50[i]

        # Exit
        if ot:
            ir=(c-C[i-1])/C[i-1]
            d2=1 if ot["a"]=="CE" else -1
            np=max(1.0,ot["en"]*(1+ir*0.5*d2))
            ex=None;ep=np
            if np<=ot["sl"]:ex="SL";ep=ot["sl"]
            elif np>=ot["tg"]:ex="TGT";ep=ot["tg"]
            elif i-ot["b"]>=5:ex="5D";ep=np
            # Early exit if trend reverses
            elif ot["a"]=="CE" and e9i<e21i:ex="REV";ep=np
            elif ot["a"]=="PE" and e9i>e21i:ex="REV";ep=np
            if ex:
                pnl=(ep-ot["en"])*lot
                total_pnl+=pnl;capital+=pnl
                equity.append(capital)
                monthly[mk]=monthly.get(mk,0)+pnl
                wins+=pnl>0;losses+=pnl<=0
                trades.append({"dt":dt,"a":ot["a"],"en":ot["en"],
                    "ex":round(ep,2),"pnl":round(pnl,2),"r":ex})
                ot=None
            continue

        if dt==last_dt:continue

        # Optimized conditions - 3 filters must pass
        # Filter 1: Trend alignment (EMA9 > EMA21 > EMA50)
        bull_trend = e9i > e21i > e50i
        bear_trend = e9i < e21i < e50i

        # Filter 2: RSI in right zone
        bull_rsi = 52 <= r <= 70
        bear_rsi = 30 <= r <= 48

        # Filter 3: ADX trending (not necessarily >25, just trending up)
        adx_ok = a > 20

        # Filter 4: Momentum (price making new direction)
        bull_mom = c > C[i-1] and H[i] > H[i-1]  # Bullish candle
        bear_mom = c < C[i-1] and L[i] < L[i-1]  # Bearish candle

        is_bull = bull_trend and bull_rsi and adx_ok and bull_mom
        is_bear = bear_trend and bear_rsi and adx_ok and bear_mom

        if not is_bull and not is_bear:continue

        try:
            dto=datetime.strptime(dt,"%Y-%m-%d")
            days=(1-dto.weekday())%7 or 7
        except:days=5

        p=prem(c,days)
        sl=round(p*0.70,2)   # 30% SL
        tg=round(p*1.80,2)   # 80% target = ~2.67:1 R:R

        action="CE" if is_bull else "PE"
        ot={"a":action,"en":p,"b":i,"sl":sl,"tg":tg}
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
            "max_dd":round(mdd,2),"monthly":monthly,
            "exit_reasons":reasons}

print("\n"+"="*65)
print("  SENTINEL-X OPTIMIZED BACKTEST v3")
print("  Filters: Triple EMA + RSI zone + ADX>20 + Momentum candle")
print("="*65)

results=[]
for sym,cfg in INSTRUMENTS.items():
    r=bt(sym,cfg)
    if r:results.append(r)
    time.sleep(0.5)

print("\n"+"="*65)
print("  RESULTS")
print("="*65)
print(f"  {'Symbol':<12}{'Trades':>7}{'WinRate':>9}{'PF':>7}{'MaxDD':>8}{'P&L':>14}")
print(f"  {'-'*56}")

grand_pnl=grand_trades=0
for r in results:
    if not r.get("trades"):continue
    e="✅" if r["total_pnl"]>0 else "❌"
    print(f"  {r['symbol']:<12}{r['trades']:>7}{r['win_rate']:>8}%{r['profit_factor']:>7}"
          f"{r['max_dd']:>7}%  {'+'if r['total_pnl']>0 else ''}₹{r['total_pnl']:>10,.0f} {e}")
    grand_pnl+=r["total_pnl"]
    grand_trades+=r["trades"]

print(f"  {'-'*56}")
print(f"  {'COMBINED':<12}{grand_trades:>7}{'':>9}{'':>7}{'':>8}  {'+'if grand_pnl>0 else ''}₹{grand_pnl:>10,.0f}")
print(f"\n  Return on ₹5L capital: {round(grand_pnl/500000*100,1)}%")
print(f"  Avg trades/year: {round(grand_trades/5,0):.0f}")

print("\n  DETAILED:")
for r in results:
    if not r.get("trades"):continue
    print(f"\n  {r['symbol']}")
    print(f"    Trades: {r['trades']} | WR: {r['win_rate']}% | PF: {r['profit_factor']}")
    print(f"    Avg Win: ₹{r['avg_win']:,} | Avg Loss: ₹{r['avg_loss']:,}")
    print(f"    Max DD: {r['max_dd']}% | Exit breakdown: {r['exit_reasons']}")
    if r.get("monthly"):
        bm=max(r["monthly"],key=r["monthly"].get)
        wm=min(r["monthly"],key=r["monthly"].get)
        print(f"    Best: {bm}=₹{r['monthly'][bm]:,.0f} | Worst: {wm}=₹{r['monthly'][wm]:,.0f}")

pathlib.Path("data").mkdir(exist_ok=True)
pathlib.Path("data/backtest_v3.json").write_text(json.dumps(results,indent=2))
print("\n  Saved: data/backtest_v3.json")
print("="*65)
