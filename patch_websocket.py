#!/usr/bin/env python3
"""
Sentinel-X WebSocket Patch
Adds real-time 1-second data feed to the dashboard
Run from ~/sentinel-x: python patch_websocket.py
"""
import os, re, shutil

print("=" * 60)
print("  Sentinel-X WebSocket Real-Time Patch")
print("=" * 60)

# ── PATCH 1: Add realtime_feed.py ─────────────────────────────
print("\n[1] Installing realtime_feed.py...")
shutil.copy("realtime_feed.py", "core/realtime_feed.py")
print("    ✅ core/realtime_feed.py created")

# ── PATCH 2: Wire WebSocket into execution_engine ──────────────
print("\n[2] Wiring WebSocket into execution engine...")
content = open("core/execution_engine.py").read()

if "realtime_feed" not in content:
    # Find the connect method of AngelOneBroker
    # Add WebSocket start after successful login
    old = '''            logger.info("[Angel] Connected successfully.")
            return True'''
    new = '''            logger.info("[Angel] Connected successfully.")
            # Start real-time WebSocket feed
            try:
                from core.realtime_feed import start_websocket
                feed_token = data.get("data", {}).get("feedToken", "")
                client_code = self._client_code
                start_websocket(self._smart_api, client_code, feed_token)
                logger.info("[Angel] Real-time WebSocket feed started")
            except Exception as e:
                logger.warning(f"[Angel] WebSocket start failed: {e} (polling fallback active)")
            return True'''
    if old in content:
        content = content.replace(old, new)
        open("core/execution_engine.py", "w").write(content)
        print("    ✅ WebSocket wired into Angel One connect")
    else:
        print("    ⚠️  Pattern not found - checking...")
        idx = content.find("Connected successfully")
        print("    Context:", repr(content[idx-50:idx+200]))
else:
    print("    ⏭  Already patched")

# ── PATCH 3: Add /ticks endpoint to webhook_server ─────────────
print("\n[3] Adding /ticks endpoint...")
content = open("core/webhook_server.py").read()

ticks_endpoint = '''
@app.get("/ticks")
async def get_ticks():
    """Real-time tick data from WebSocket feed."""
    try:
        from core.realtime_feed import get_all_ticks
        ticks = get_all_ticks()
        return {"ticks": ticks, "count": len(ticks), "ts": __import__("datetime").datetime.now().strftime("%H:%M:%S")}
    except Exception as e:
        return {"ticks": {}, "error": str(e)}
'''

if '/ticks' not in content:
    content = content.replace(
        '@app.get("/health")',
        ticks_endpoint + '\n@app.get("/health")'
    )
    open("core/webhook_server.py", "w").write(content)
    print("    ✅ /ticks endpoint added")
else:
    print("    ⏭  Already exists")

# ── PATCH 4: Update dashboard to use /ticks for real-time ──────
print("\n[4] Updating dashboard for real-time ticks...")
content = open("gui/dashboard.html").read()

# Add fetchTicks function that updates faster
tick_fn = '''
// ── REAL-TIME TICKS (1-2 second updates) ─────────────────────
async function fetchTicks(){
  try{
    const d = await fetch(API+'/ticks').then(r=>r.json());
    const ticks = d.ticks || {};
    
    // Update index ticker cards
    const map = {
      'NIFTY':      ['v-nifty','c-nifty'],
      'BANKNIFTY':  ['v-bnf','c-bnf'],
      'FINNIFTY':   ['v-fin','c-fin'],
      'MIDCPNIFTY': ['v-mid','c-mid'],
      'NIFTY':      ['v-nifty','c-nifty'],
    };
    
    Object.entries(ticks).forEach(([sym, tick]) => {
      const ids = {
        'NIFTY':      ['v-nifty','c-nifty'],
        'BANKNIFTY':  ['v-bnf','c-bnf'],
        'FINNIFTY':   ['v-fin','c-fin'],
        'MIDCPNIFTY': ['v-mid','c-mid'],
        'NIFTYNXT50': ['v-nxt','c-nxt'],
      }[sym];
      
      if(ids && tick.ltp){
        const vi=$(ids[0]), ci=$(ids[1]);
        if(vi) vi.textContent = new Intl.NumberFormat('en-IN',{maximumFractionDigits:2}).format(tick.ltp);
        if(ci){
          ci.textContent = (tick.change_pct>=0?'+':'')+tick.change_pct.toFixed(2)+'%';
          ci.className = 'tch '+(tick.change_pct>=0?'up':'dn');
        }
        // Flash effect
        if(vi){
          vi.style.color = tick.change_pct >= 0 ? 'var(--green)' : 'var(--red)';
          setTimeout(()=>{ if(vi) vi.style.color = ''; }, 500);
        }
      }
      
      // Update VIX separately
      if(sym === 'INDIAVIX' || sym === 'VIX'){
        if($('vixv')) $('vixv').textContent = tick.ltp.toFixed(2);
        if($('v-vix2')) $('v-vix2').textContent = tick.ltp.toFixed(2);
      }
    });
    
    if($('sbt')) $('sbt').textContent = 'Live · '+new Date().toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata'});
  }catch(e){}
}
'''

if 'fetchTicks' not in content:
    content = content.replace(
        '// ── REAL-TIME',
        tick_fn + '\n// ── REAL-TIME'
    )
    if 'fetchTicks' not in content:
        # Inject before refreshAll
        content = content.replace(
            'async function refreshAll()',
            tick_fn + '\nasync function refreshAll()'
        )

# Add tick polling loop (every 2 seconds, separate from main 5s loop)
old_poll = '''  // Robust polling loop - restarts if it fails
  async function pollLoop(){
    while(true){
      try{
        await refreshAll();
      }catch(e){
        console.error('Poll error:',e);
      }
      await new Promise(r=>setTimeout(r,3000));
    }
  }
  pollLoop();'''

new_poll = '''  // Main data loop every 5 seconds
  async function pollLoop(){
    while(true){
      try{ await refreshAll(); }catch(e){ console.error('Poll:',e); }
      await new Promise(r=>setTimeout(r,5000));
    }
  }
  pollLoop();

  // Fast tick loop every 2 seconds for live prices
  async function tickLoop(){
    while(true){
      await new Promise(r=>setTimeout(r,2000));
      try{ await fetchTicks(); }catch(e){}
    }
  }
  tickLoop();'''

if old_poll in content:
    content = content.replace(old_poll, new_poll)
    print("    ✅ Fast tick loop added (2 second updates)")
else:
    print("    ⚠️  Poll loop pattern not found - adding tick loop manually")
    content = content.replace(
        'pollLoop();',
        '''pollLoop();
  async function tickLoop(){while(true){await new Promise(r=>setTimeout(r,2000));try{await fetchTicks();}catch(e){}}}
  tickLoop();'''
    )

open("gui/dashboard.html", "w").write(content)
print("    ✅ Dashboard updated")

print("\n" + "=" * 60)
print("  Patch complete! Now:")
print("  1. cp core/realtime_feed.py /mnt/c/Users/Haaji/sentinel-x/core/")
print("  2. cp core/execution_engine.py /mnt/c/Users/Haaji/sentinel-x/core/")
print("  3. cp core/webhook_server.py /mnt/c/Users/Haaji/sentinel-x/core/")
print("  4. cp gui/dashboard.html /mnt/c/Users/Haaji/sentinel-x/gui/")
print("  5. Restart: python main.py")
print("  Test: curl http://localhost:5000/ticks")
print("=" * 60)
