"""Fix ADX index error in strategy_v4_elite.py"""
content = open('strategy_v4_elite.py', encoding='utf-8').read()

# Fix 1: Pad all indicator lists to same length as C
old_inds = """    e9=ema(C,9);e21=ema(C,21);e50=ema(C,50)
    R=rsi(C,14);R_MA=ema(R,9)
    _,_,HIST=macd(C,12,26,9)
    AT14=atr_s(H,L,C,14)
    ADX=adx_s(H,L,C,14)
    VA=vol_avg(V,20)
    ST1,_=supertrend(H,L,C,10,3.0)
    ST2,_=supertrend(H,L,C,14,2.0)
    ST3,_=supertrend(H,L,C,7,3.0)"""

new_inds = """    e9=ema(C,9);e21=ema(C,21);e50=ema(C,50)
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
    e9=pad(e9,n,C[0]);e21=pad(e21,n,C[0]);e50=pad(e50,n,C[0])"""

if old_inds in content:
    content = content.replace(old_inds, new_inds)
    open('strategy_v4_elite.py','w',encoding='utf-8').write(content)
    print("Fixed! Now run: python strategy_v4_elite.py")
else:
    print("Pattern not found - manual fix needed")
    idx = content.find('ST3,_=supertrend')
    print("Context:", content[idx:idx+200])
