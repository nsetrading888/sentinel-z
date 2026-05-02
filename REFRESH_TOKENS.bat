@echo off
title Sentinel-X :: Token Refresher
color 0A
echo.
echo  ============================================
echo    SENTINEL-X - Weekly Token Refresh
echo    %date% %time%
echo  ============================================
echo.

cd /d C:\Users\Haaji\sentinel-x

echo  Activating virtual environment...
call venv\Scripts\activate

echo  Downloading latest NFO tokens from Angel One...
python download_tokens.py

echo.
echo  ============================================
echo    Token refresh complete!
echo    Next run: Next Sunday 9:00 AM
echo  ============================================
echo.

timeout /t 5 /nobreak >nul
exit
