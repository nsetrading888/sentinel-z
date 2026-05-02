"""
Sentinel-X :: Token Refresh Script
Run this manually or schedule it at 8:50 AM IST daily via cron.

Cron: 50 8 * * 1-5 /home/ubuntu/sentinel-x/venv/bin/python /home/ubuntu/sentinel-x/scripts/refresh_token.py
"""
import asyncio
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger
from config.settings import settings


async def refresh_zerodha_token():
    """Auto-login to Zerodha using TOTP and refresh access token."""
    try:
        from kiteconnect import KiteConnect
        import pyotp
        import requests

        kite = KiteConnect(api_key=settings.zerodha_api_key)
        login_url = kite.login_url()

        # Step 1: Login with password
        session = requests.Session()
        r = session.post(
            "https://kite.zerodha.com/api/login",
            data={
                "user_id": settings.zerodha_user_id,
                "password": settings.zerodha_password,
            }
        )
        login_data = r.json()

        if login_data.get("status") != "success":
            raise Exception(f"Login failed: {login_data.get('message')}")

        request_id = login_data["data"]["request_id"]

        # Step 2: TOTP 2FA
        totp = pyotp.TOTP(settings.zerodha_totp_secret).now()
        r2 = session.post(
            "https://kite.zerodha.com/api/twofa",
            data={
                "user_id": settings.zerodha_user_id,
                "request_id": request_id,
                "twofa_value": totp,
                "twofa_type": "totp",
            }
        )
        twofa_data = r2.json()

        if twofa_data.get("status") != "success":
            raise Exception(f"TOTP failed: {twofa_data.get('message')}")

        # Step 3: Get request token
        enc_token = session.cookies.get("enctoken")
        r3 = session.get(
            f"https://kite.zerodha.com/connect/login?v=3&api_key={settings.zerodha_api_key}",
            allow_redirects=False
        )
        redirect_url = r3.headers.get("Location", "")
        request_token = redirect_url.split("request_token=")[-1].split("&")[0]

        # Step 4: Generate access token
        data = kite.generate_session(request_token, settings.zerodha_api_secret)
        access_token = data["access_token"]

        # Step 5: Write to .env
        env_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
        if os.path.exists(env_path):
            with open(env_path, "r") as f:
                content = f.read()
            if "ZERODHA_ACCESS_TOKEN=" in content:
                lines = content.split("\n")
                new_lines = []
                for line in lines:
                    if line.startswith("ZERODHA_ACCESS_TOKEN="):
                        new_lines.append(f"ZERODHA_ACCESS_TOKEN={access_token}")
                    else:
                        new_lines.append(line)
                with open(env_path, "w") as f:
                    f.write("\n".join(new_lines))
            else:
                with open(env_path, "a") as f:
                    f.write(f"\nZERODHA_ACCESS_TOKEN={access_token}")

        logger.info(f"✅ Zerodha token refreshed successfully.")
        print(f"Access Token: {access_token[:8]}...{access_token[-4:]}")

    except Exception as e:
        logger.error(f"❌ Token refresh failed: {e}")
        # Alert via Telegram
        try:
            import requests as req
            req.get(
                f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage",
                params={
                    "chat_id": settings.telegram_chat_id,
                    "text": f"🔴 Sentinel-X: Zerodha token refresh FAILED!\nError: {e}"
                }
            )
        except Exception:
            pass
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(refresh_zerodha_token())
