@echo off
title Sentinel-X Trading Bot - Daily Startup
color 0A
cls

echo.
echo  ╔══════════════════════════════════════════════════════╗
echo  ║           SENTINEL-X TRADING BOT v1.2               ║
echo  ║        NSE/BSE Derivatives - Paper Mode              ║
echo  ╚══════════════════════════════════════════════════════╝
echo.

:: Set working directory
cd /d C:\Users\Haaji\sentinel-x

:: Activate virtual environment
echo [1/7] Activating Python environment...
call venv\Scripts\activate.bat
if errorlevel 1 (
    echo ERROR: Virtual environment not found!
    echo Run: python -m venv venv
    pause & exit
)
echo       OK - Python environment ready

:: Check internet connection
echo [2/7] Checking internet connection...
ping -n 1 8.8.8.8 >nul 2>&1
if errorlevel 1 (
    echo ERROR: No internet connection! Please check your network.
    pause & exit
)
echo       OK - Internet connected

:: Check Angel One API connectivity
echo [3/7] Testing Angel One connection...
python -c "
import sys
sys.path.insert(0,'.')
try:
    from config.settings import settings
    from SmartApi import SmartConnect
    import pyotp
    api = SmartConnect(api_key=settings.angel_api_key)
    totp = pyotp.TOTP(settings.angel_totp_secret).now()
    d = api.generateSession(settings.angel_client_id, settings.angel_password, totp)
    if d.get('status'):
        print('      OK - Angel One connected: ' + settings.angel_client_id)
    else:
        print('      ERROR: Login failed - ' + str(d.get('message','')))
        sys.exit(1)
except Exception as e:
    print('      ERROR: ' + str(e))
    sys.exit(1)
"
if errorlevel 1 (
    echo ERROR: Angel One connection failed! Check credentials in .env
    pause & exit
)

:: Refresh NFO tokens
echo [4/7] Refreshing NFO instrument tokens...
python fix_options_live.py >nul 2>&1
if errorlevel 1 (
    echo WARNING: Token refresh failed, using cached tokens
) else (
    echo       OK - NFO tokens refreshed
)

:: Check market hours
echo [5/7] Checking market status...
python -c "
from datetime import datetime, time
import pytz
ist = pytz.timezone('Asia/Kolkata')
now = datetime.now(ist)
market_open = time(9, 15)
market_close = time(15, 30)
pre_open = time(9, 0)
current_time = now.time()
day = now.strftime('%A')
print(f'      IST Time: {now.strftime(\"%H:%M:%S\")} ({day})')
if day in ['Saturday','Sunday']:
    print('      INFO: Market CLOSED today (Weekend)')
elif current_time < pre_open:
    mins = (datetime.combine(now.date(), market_open) - datetime.combine(now.date(), current_time)).seconds // 60
    print(f'      INFO: Market opens in {mins} minutes (Pre-market)')
elif current_time > market_close:
    print('      INFO: Market CLOSED for today')
else:
    print('      OK - Market is OPEN')
"

:: Check existing positions
echo [6/7] Checking previous positions...
python -c "
import json, pathlib
from datetime import date
p = pathlib.Path('data/signal_feed.json')
if p.exists():
    signals = json.loads(p.read_text())
    today = date.today().isoformat()
    open_pos = [s for s in signals if s.get('date')==today and s.get('status') in ('EXECUTED','PAPER')]
    old_pos = [s for s in signals if s.get('date')!=today and s.get('status') in ('EXECUTED','PAPER')]
    if old_pos:
        print(f'      WARNING: {len(old_pos)} stale positions from previous days - clearing...')
        clean = [s for s in signals if s.get('date')==today]
        p.write_text(json.dumps(clean))
    print(f'      OK - {len(open_pos)} open positions today')
else:
    pathlib.Path('data').mkdir(exist_ok=True)
    p.write_text('[]')
    print('      OK - Fresh start, no previous positions')
"

:: Check .env mode
echo [7/7] Checking trading mode...
python -c "
import os
env = open('.env').read()
mode = 'LIVE' if 'ENV=live' in env else 'PAPER'
capital = 'unknown'
for line in env.split('\n'):
    if 'PAPER_TRADING_CAPITAL' in line:
        capital = line.split('=')[1].strip()
print(f'      Mode: {mode} | Capital: Rs.{capital}')
if mode == 'LIVE':
    print('      WARNING: LIVE MODE - Real money will be used!')
"

echo.
echo ════════════════════════════════════════════════════════
echo  All checks passed! Starting Sentinel-X...
echo  Dashboard: http://localhost:5000
echo  Press Ctrl+C to stop the bot
echo ════════════════════════════════════════════════════════
echo.

:: Start the bot
python main.py

:: If bot exits
echo.
echo Bot stopped at %TIME%
echo Check logs above for any errors.
pause
