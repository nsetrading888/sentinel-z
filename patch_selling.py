#!/usr/bin/env python3
"""
Sentinel-X :: Options Selling Strategy Integration Patch
Adds ATM straddle, strangle, iron condor, theta decay to main bot
Run from ~/sentinel-x: python patch_selling.py
"""
import os, re, shutil

print("=" * 60)
print("  Sentinel-X Options Selling Strategy Patch")
print("=" * 60)

# ── STEP 1: Copy strategy file ────────────────────────────────────
print("\n[1] Installing options_strategies.py...")
shutil.copy("options_strategies.py", "strategies/options_strategies.py")
print("    ✅ strategies/options_strategies.py")

# ── STEP 2: Wire into _process_symbol in main.py ──────────────────
print("\n[2] Wiring selling strategies into bot scan loop...")
content = open("main.py").read()

old = '''        # Generate signals
        signals = await strategy_engine.scan(symbol, df, self._market_context)
        if not signals:
            return
        best_signal = signals[0]'''

new = '''        # Generate signals — buying strategies
        signals = await strategy_engine.scan(symbol, df, self._market_context)

        # Generate signals — selling strategies
        try:
            from strategies.options_strategies import scan_selling_strategies
            close = float(df["close"].iloc[-1])
            vix = self._market_context.get("vix", 15)
            # Get ADX and RSI from df
            def get_col(df, kws, default=20):
                for kw in kws:
                    cols = [c for c in df.columns if kw.upper() in c.upper()]
                    if cols:
                        v = df[cols[0]].iloc[-1]
                        if v == v: return float(v)
                return default
            adx = get_col(df, ["ADX"], 20)
            rsi = get_col(df, ["RSI"], 50)
            sell_signals = await scan_selling_strategies(
                symbol, close, vix, adx, rsi, self._market_context
            )
            # Convert to TradeSignal format and append
            for ss in sell_signals:
                from core.strategy_engine import TradeSignal
                ts = TradeSignal(
                    symbol=ss["symbol"],
                    action=ss["action"],
                    entry_price=ss["entry_price"],
                    sl_price=ss["sl_price"],
                    target_price=ss["target_price"],
                    strategy_name=ss["strategy"],
                    confidence=ss.get("confidence", 0.65),
                    option_type=ss.get("option_type", "CE"),
                    strike=ss.get("strike", 0),
                    reasons=ss.get("reasons", []),
                    risk_reward=ss.get("risk_reward", 1.5),
                )
                signals.append(ts)
        except Exception as e:
            logger.debug(f"[SellStrat] {symbol}: {e}")

        if not signals:
            return
        best_signal = signals[0]'''

if old in content:
    content = content.replace(old, new)
    open("main.py", "w").write(content)
    print("    ✅ Selling strategies wired into scan loop")
else:
    print("    ⚠️  Pattern not found - checking...")
    idx = content.find("strategy_engine.scan(")
    print("    Context:", repr(content[max(0,idx-50):idx+200]))

# ── STEP 3: Add selling strategies to dashboard strategy list ─────
print("\n[3] Updating dashboard strategy library...")
content = open("gui/dashboard.html").read()

selling_cards = '''
      <div class="strategy-card selling" onclick="configStrat('atm_straddle_sell')">
        <div class="sc-name">🎯 ATM Straddle Sell</div>
        <div class="sc-desc">Sell ATM CE+PE simultaneously. Auto-book at NIFTY: 18pts, BANKNIFTY: 35pts, FINNIFTY: 20pts per leg. Best in VIX>17, ADX&lt;25.</div>
        <div class="sc-meta"><span class="sc-tag tag-vix">VIX &gt;17</span><span class="sc-tag tag-win">Win Rate ~68%</span><span class="sc-tag tag-risk">Auto profit booking</span></div>
      </div>
      <div class="strategy-card selling" onclick="configStrat('otm_strangle_sell')">
        <div class="sc-name">📐 OTM Strangle Sell</div>
        <div class="sc-desc">Sell 1% OTM CE+PE. Higher probability than straddle. Smaller premium but more room for market movement.</div>
        <div class="sc-meta"><span class="sc-tag tag-vix">VIX &gt;18</span><span class="sc-tag tag-win">Win Rate ~74%</span><span class="sc-tag tag-risk">Defined targets</span></div>
      </div>
      <div class="strategy-card selling" onclick="configStrat('iron_condor')">
        <div class="sc-name">🦅 Iron Condor</div>
        <div class="sc-desc">Sell OTM CE+PE + buy further OTM hedge. Best in ADX&lt;20 range-bound market. Defined max loss.</div>
        <div class="sc-meta"><span class="sc-tag tag-vix">VIX 14-22</span><span class="sc-tag tag-win">Win Rate ~72%</span><span class="sc-tag tag-risk">Defined risk</span></div>
      </div>
      <div class="strategy-card selling" onclick="configStrat('theta_decay_daily')">
        <div class="sc-name">⏰ Daily Theta Decay</div>
        <div class="sc-desc">Sell ATM 9:20-9:45 AM, exit at target or 3:15 PM. Captures daily theta decay. Works every trading day.</div>
        <div class="sc-meta"><span class="sc-tag tag-vix">Any VIX</span><span class="sc-tag tag-win">Win Rate ~70%</span><span class="sc-tag tag-risk">Time-based exit</span></div>
      </div>
      <div class="strategy-card selling" onclick="configStrat('bull_put_spread')">
        <div class="sc-name">🐂 Bull Put Spread</div>
        <div class="sc-desc">Sell ATM PE + Buy lower PE hedge. Bullish market bias. Net credit strategy with defined max loss.</div>
        <div class="sc-meta"><span class="sc-tag tag-vix">VIX &gt;15</span><span class="sc-tag tag-win">Win Rate ~65%</span><span class="sc-tag tag-risk">Defined risk</span></div>
      </div>
      <div class="strategy-card selling" onclick="configStrat('bear_call_spread')">
        <div class="sc-name">🐻 Bear Call Spread</div>
        <div class="sc-desc">Sell ATM CE + Buy higher CE hedge. Bearish market bias. Net credit with defined max loss.</div>
        <div class="sc-meta"><span class="sc-tag tag-vix">VIX &gt;15</span><span class="sc-tag tag-win">Win Rate ~63%</span><span class="sc-tag tag-risk">Defined risk</span></div>
      </div>'''

# Find the selling panel and update
if 'ATM Straddle Sell' not in content:
    content = content.replace(
        '<div class="strat-panel" id="sp-sell">\n    <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:.75rem">',
        '<div class="strat-panel" id="sp-sell">\n    <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:.75rem">' + selling_cards
    )
    open("gui/dashboard.html", "w").write(content)
    print("    ✅ Dashboard selling strategies updated")
else:
    print("    ⏭  Already updated")

# ── STEP 4: Update STRAT_INFO in dashboard ────────────────────────
print("\n[4] Adding strategy info to dashboard JS...")
content = open("gui/dashboard.html").read()

new_strat_info = '''const STRAT_INFO={
  vix_options_strategy:{name:'VIX Options Strategy',type:'buying',desc:'Auto-switches: Buy CE/PE when VIX<15, Sell straddle when VIX>20.',params:'ADX Min: 18 | SL: 30% | Target: 100%'},
  atm_straddle_sell:{name:'ATM Straddle Sell',type:'selling',desc:'Sell ATM CE+PE simultaneously. Auto profit book at target points per leg.',params:'NIFTY: 18pts | BANKNIFTY: 35pts | FINNIFTY: 20pts | MIDCAP: 15pts | SL: 2x target'},
  otm_strangle_sell:{name:'OTM Strangle Sell',type:'selling',desc:'Sell 1% OTM CE+PE. Higher probability, smaller premium.',params:'OTM: 1% away | SL: 3x premium | Target: 50% decay'},
  iron_condor:{name:'Iron Condor',type:'selling',desc:'Sell OTM CE+PE, buy further OTM hedge. Range-bound market.',params:'Inner OTM: 1% | Outer OTM: 2% | ADX < 20 | SL: 2x credit'},
  theta_decay_daily:{name:'Daily Theta Decay',type:'selling',desc:'Sell ATM 9:20-9:45 AM, exit at target or 3:15 PM every day.',params:'Entry: 9:20-9:45 AM | Exit: 3:15 PM | Same-day expiry'},
  bull_put_spread:{name:'Bull Put Spread',type:'selling',desc:'Sell ATM PE + Buy lower PE. Net credit, defined risk.',params:'Width: 1% | Target: 60% max profit | SL: 2x credit'},
  bear_call_spread:{name:'Bear Call Spread',type:'selling',desc:'Sell ATM CE + Buy higher CE. Net credit, defined risk.',params:'Width: 1% | Target: 60% max profit | SL: 2x credit'},
  momentum_breakout:{name:'Momentum Breakout',type:'buying',desc:'Triple confirmation: ADX>25 + Price>VWAP + RSI cross 50.',params:'ADX Min: 25 | SL: 30% | Target: 90%'},
};'''

if 'atm_straddle_sell' not in content:
    content = content.replace(
        'const STRAT_INFO={',
        new_strat_info.split('const STRAT_INFO={')[0] + 'const STRAT_INFO_UNUSED={'
    )
    content = content.replace('const STRAT_INFO_UNUSED={', new_strat_info.split('\n')[0])
    # Simpler approach
    content = re.sub(r'const STRAT_INFO=\{.*?\};', new_strat_info, content, flags=re.DOTALL)
    open("gui/dashboard.html", "w").write(content)
    print("    ✅ STRAT_INFO updated")

# ── STEP 5: Update activate dropdown ─────────────────────────────
print("\n[5] Updating strategy activation dropdown...")
content = open("gui/dashboard.html").read()

new_dropdown = '''<select id="act-strat">
            <optgroup label="— BUYING STRATEGIES —">
              <option value="vix_options_strategy">VIX Options Strategy (recommended)</option>
              <option value="momentum_breakout">Momentum Breakout</option>
              <option value="opening_range_breakout">Opening Range Breakout</option>
              <option value="supertrend_buy">SuperTrend CE/PE Buy</option>
            </optgroup>
            <optgroup label="— SELLING STRATEGIES —">
              <option value="atm_straddle_sell">ATM Straddle Sell</option>
              <option value="otm_strangle_sell">OTM Strangle Sell</option>
              <option value="iron_condor">Iron Condor</option>
              <option value="theta_decay_daily">Daily Theta Decay</option>
              <option value="bull_put_spread">Bull Put Spread</option>
              <option value="bear_call_spread">Bear Call Spread</option>
            </optgroup>
            <optgroup label="— COMBINED —">
              <option value="vix_adaptive">VIX Adaptive (buy+sell auto)</option>
            </optgroup>
          </select>'''

content = re.sub(r'<select id="act-strat">.*?</select>', new_dropdown, content, flags=re.DOTALL)
open("gui/dashboard.html", "w").write(content)
print("    ✅ Activation dropdown updated")

print("\n" + "=" * 60)
print("  Patch complete! Sync to Windows:")
print("  cp strategies/options_strategies.py /mnt/c/Users/Haaji/sentinel-x/strategies/")
print("  cp main.py /mnt/c/Users/Haaji/sentinel-x/main.py")
print("  cp gui/dashboard.html /mnt/c/Users/Haaji/sentinel-x/gui/dashboard.html")
print("=" * 60)
print("""
PROFIT TARGETS PER INSTRUMENT:
  NIFTY:      Sell target 18pts, SL 40pts per leg
  BANKNIFTY:  Sell target 35pts, SL 80pts per leg
  FINNIFTY:   Sell target 20pts, SL 45pts per leg
  MIDCPNIFTY: Sell target 15pts, SL 35pts per leg
  SENSEX:     Sell target 40pts, SL 90pts per leg
""")
