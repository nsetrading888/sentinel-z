#!/usr/bin/env python3
"""
Sentinel-X Live Mode + Positions Patch
Run from ~/sentinel-x: python patch_livemode.py
"""
import re

# ── PATCH 1: webhook_server.py - add live mode switch ─────────────
content = open('core/webhook_server.py').read()

# Add mode switch to /settings endpoint
if 'switch_to_live' not in content:
    old_settings = '''@app.post("/settings")
async def update_settings(request: Request):
    try:
        data = await request.json()
        env_path = ".env"'''

    new_settings = '''@app.post("/settings")
async def update_settings(request: Request):
    try:
        data = await request.json()

        # Handle mode switch specially
        if 'env' in data:
            new_mode = data['env']
            _bot_state['mode'] = new_mode
            if new_mode == 'live':
                logger.critical("[MODE] ⚡ SWITCHING TO LIVE TRADING MODE — Real orders will be placed!")
                _log_buffer.append({"time": __import__("datetime").datetime.now().strftime("%H:%M:%S"),
                    "type": "error", "message": "⚡ LIVE MODE ACTIVATED — Real money orders enabled!", "module": "settings", "level": "CRITICAL"})
            else:
                logger.info("[MODE] 📄 Switched to PAPER mode — simulated orders only")
                _log_buffer.append({"time": __import__("datetime").datetime.now().strftime("%H:%M:%S"),
                    "type": "warn", "message": "📄 PAPER MODE activated — no real orders", "module": "settings", "level": "INFO"})

        env_path = ".env"'''

    if old_settings in content:
        content = content.replace(old_settings, new_settings)
        print("✅ Mode switch logic added to /settings")

# Fix /trades to properly show signals as positions
old_trades = re.search(r'@app\.get\("/trades"\)\nasync def get_trades\(\):.*?(?=\n@app\.)', content, re.DOTALL)
if old_trades:
    new_trades = '''@app.get("/trades")
async def get_trades():
    from datetime import date as dt
    today = dt.today().isoformat()
    open_trades = []
    history = []
    for s in reversed(_signal_feed[-200:]):
        trade = {
            "symbol": s.get("symbol",""),
            "option_type": s.get("option_type","CE"),
            "side": s.get("action","BUY"),
            "lots": 1,
            "entry": float(s.get("entry_price",0)),
            "ltp": float(s.get("entry_price",0)),
            "sl": float(s.get("sl_price",0)),
            "target": float(s.get("target_price",0)),
            "pnl": float(s.get("pnl",0)),
            "pnl_pct": 0.0,
            "strategy": s.get("strategy",""),
            "time": s.get("time",""),
            "date": s.get("date",today),
            "result": "WIN" if float(s.get("pnl",0))>0 else "LOSS" if float(s.get("pnl",0))<0 else "OPEN",
            "reason": ", ".join(s.get("reasons",[])),
            "confidence": s.get("confidence",0),
        }
        if s.get("date") == today and s.get("status") in ("EXECUTED","PAPER"):
            open_trades.append(trade)
        elif s.get("status") in ("CLOSED","SL_HIT","TARGET_HIT","EXPIRED"):
            history.append(trade)
    return {"open": open_trades, "history": history[:50]}

'''
    content = content[:old_trades.start()] + new_trades + content[old_trades.end():]
    print("✅ /trades endpoint fixed")

# Add /mode endpoint
if '/mode' not in content:
    mode_endpoint = '''
@app.get("/mode")
async def get_mode():
    return {"mode": _bot_state.get("mode", "paper"), "status": _bot_state.get("status", "RUNNING")}

@app.post("/mode/{new_mode}")
async def switch_mode(new_mode: str):
    if new_mode not in ("paper", "live"):
        raise HTTPException(status_code=400, detail="Mode must be 'paper' or 'live'")
    _bot_state["mode"] = new_mode
    # Update .env
    import os
    env = open(".env").read() if os.path.exists(".env") else ""
    if "ENV=" in env:
        env = __import__("re").sub(r"ENV=\\w+", f"ENV={new_mode}", env)
    else:
        env += f"\\nENV={new_mode}\\n"
    open(".env", "w").write(env)
    logger.info(f"[Mode] Switched to {new_mode.upper()}")
    return {"mode": new_mode, "message": f"Mode set to {new_mode}"}
'''
    content = content.replace('@app.get("/health")', mode_endpoint + '\n@app.get("/health")')
    print("✅ /mode endpoint added")

open('core/webhook_server.py', 'w').write(content)
print("webhook_server.py patched")

# ── PATCH 2: /status to include lot sizes and strategy details ────
content = open('core/webhook_server.py').read()
if 'lot_sizes' not in content:
    old_status_return = 'snap.update({'
    new_status_return = '''snap["lot_sizes"] = {"NIFTY":75,"BANKNIFTY":30,"FINNIFTY":65,"MIDCPNIFTY":120,"SENSEX":10,"NIFTYNXT50":25}
    snap["profit_targets"] = {"NIFTY":{"sell_target":18,"sl_points":40},"BANKNIFTY":{"sell_target":35,"sl_points":80},"FINNIFTY":{"sell_target":20,"sl_points":45}}
    snap.update({'''
    content = content.replace(old_status_return, new_status_return)
    open('core/webhook_server.py', 'w').write(content)
    print("✅ Lot sizes added to /status")

print("\n✅ All patches applied!")
print("\nSync commands:")
print("  cp core/webhook_server.py /mnt/c/Users/Haaji/sentinel-x/core/")
print("  cp gui/dashboard.html /mnt/c/Users/Haaji/sentinel-x/gui/")
