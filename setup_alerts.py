#!/usr/bin/env python3
"""
Sentinel-X Alerts + Live Mode Setup
Run: python setup_alerts.py
"""
import os, re, pathlib

print("=" * 60)
print("  Sentinel-X Alerts + Live Mode Setup")
print("=" * 60)

# ── PATCH 1: Wire Telegram + WhatsApp into alert_manager.py ──────
alert_content = open("alerts/alert_manager.py").read()

if "telegram_bot_token" not in alert_content.lower() and "TELEGRAM" not in alert_content:
    print("\n[1] Adding Telegram + WhatsApp to alert_manager.py...")

    new_alert = '''"""Sentinel-X Alert Manager - Telegram + WhatsApp"""
import asyncio
import aiohttp
from loguru import logger
from config.settings import settings


class AlertManager:
    def __init__(self):
        self.telegram_token = getattr(settings, 'telegram_bot_token', '')
        self.telegram_chat_id = getattr(settings, 'telegram_chat_id', '')
        self.twilio_sid = getattr(settings, 'twilio_account_sid', '')
        self.twilio_token = getattr(settings, 'twilio_auth_token', '')
        self.twilio_from = getattr(settings, 'twilio_whatsapp_from', '')
        self.twilio_to = getattr(settings, 'twilio_whatsapp_to', '')

    async def start(self):
        if self.telegram_token:
            logger.info("[Alerts] Telegram configured")
        else:
            logger.warning("[Alerts] Telegram not configured.")
        if self.twilio_sid:
            logger.info("[Alerts] WhatsApp configured")
        logger.info("[Alerts] Alert Manager started.")

    async def send_telegram(self, message: str):
        """Send Telegram message."""
        if not self.telegram_token or not self.telegram_chat_id:
            return
        try:
            url = f"https://api.telegram.org/bot{self.telegram_token}/sendMessage"
            async with aiohttp.ClientSession() as session:
                await session.post(url, json={
                    "chat_id": self.telegram_chat_id,
                    "text": message,
                    "parse_mode": "HTML"
                })
            logger.info(f"[Alerts] Telegram sent: {message[:50]}")
        except Exception as e:
            logger.error(f"[Alerts] Telegram error: {e}")

    def send_whatsapp(self, message: str):
        """Send WhatsApp message via Twilio."""
        if not self.twilio_sid or not self.twilio_token:
            return
        try:
            from twilio.rest import Client
            client = Client(self.twilio_sid, self.twilio_token)
            client.messages.create(
                body=message,
                from_=self.twilio_from,
                to=self.twilio_to
            )
            logger.info(f"[Alerts] WhatsApp sent: {message[:50]}")
        except Exception as e:
            logger.error(f"[Alerts] WhatsApp error: {e}")

    async def send_trade_alert(self, trade: dict):
        """Send trade alert on both channels."""
        sym = trade.get("symbol", "")
        action = trade.get("action", "BUY")
        entry = trade.get("entry_price", 0)
        sl = trade.get("sl_price", 0)
        target = trade.get("target_price", 0)
        rr = trade.get("risk_reward", 0)
        strategy = trade.get("strategy_name", "")
        emoji = "🟢" if action == "BUY" else "🔴"

        msg = (
            f"{emoji} <b>SENTINEL-X SIGNAL</b>\\n"
            f"━━━━━━━━━━━━━━━━━━\\n"
            f"📌 <b>{sym}</b>\\n"
            f"Action: <b>{action}</b>\\n"
            f"Entry: ₹{entry:.2f}\\n"
            f"SL: ₹{sl:.2f}\\n"
            f"Target: ₹{target:.2f}\\n"
            f"R:R = {rr:.1f}x\\n"
            f"Strategy: {strategy}\\n"
            f"━━━━━━━━━━━━━━━━━━\\n"
            f"<i>Paper Trade</i>"
        )

        wa_msg = (
            f"SENTINEL-X SIGNAL\\n"
            f"{action} {sym}\\n"
            f"Entry: Rs.{entry:.2f} | SL: Rs.{sl:.2f} | Target: Rs.{target:.2f}\\n"
            f"R:R = {rr:.1f}x | {strategy}"
        )

        await self.send_telegram(msg)
        if self.twilio_sid:
            self.send_whatsapp(wa_msg)

    async def send_pnl_alert(self, symbol: str, pnl: float, result: str):
        """Send P&L alert when trade closes."""
        emoji = "✅" if pnl > 0 else "❌"
        msg = (
            f"{emoji} <b>TRADE CLOSED</b>\\n"
            f"Symbol: {symbol}\\n"
            f"Result: <b>{result}</b>\\n"
            f"P&L: {'+'if pnl>0 else ''}₹{pnl:.0f}"
        )
        await self.send_telegram(msg)
        if self.twilio_sid:
            self.send_whatsapp(msg.replace('<b>','').replace('</b>','').replace('<i>','').replace('</i>',''))

    async def send_daily_summary(self, trades_today: int, pnl: float, win_rate: float):
        """Send end-of-day summary."""
        emoji = "📈" if pnl > 0 else "📉"
        msg = (
            f"{emoji} <b>DAILY SUMMARY</b>\\n"
            f"━━━━━━━━━━━━━━━━━━\\n"
            f"Trades: {trades_today}\\n"
            f"P&L: {'+'if pnl>0 else ''}₹{pnl:.0f}\\n"
            f"Win Rate: {win_rate:.1f}%\\n"
            f"━━━━━━━━━━━━━━━━━━"
        )
        await self.send_telegram(msg)


alert_manager = AlertManager()
'''
    with open("alerts/alert_manager.py", "w") as f:
        f.write(new_alert)
    print("    ✅ alert_manager.py rewritten with Telegram + WhatsApp")
else:
    print("\n[1] Alert manager already configured")

# ── PATCH 2: Add alert settings to config/settings.py ────────────
print("\n[2] Adding alert settings to config...")
settings_content = open("config/settings.py").read()

if "telegram_bot_token" not in settings_content.lower():
    settings_content = settings_content.replace(
        "class Settings(",
        '''class Settings('''
    )
    # Add fields before the end of Settings class
    settings_content = settings_content.replace(
        "    # Angel One",
        '''    # Telegram Alerts
    telegram_bot_token: str = Field(default="", env="TELEGRAM_BOT_TOKEN")
    telegram_chat_id: str = Field(default="", env="TELEGRAM_CHAT_ID")

    # WhatsApp via Twilio
    twilio_account_sid: str = Field(default="", env="TWILIO_ACCOUNT_SID")
    twilio_auth_token: str = Field(default="", env="TWILIO_AUTH_TOKEN")
    twilio_whatsapp_from: str = Field(default="", env="TWILIO_WHATSAPP_FROM")
    twilio_whatsapp_to: str = Field(default="", env="TWILIO_WHATSAPP_TO")

    # Angel One'''
    )
    open("config/settings.py", "w").write(settings_content)
    print("    ✅ Alert settings added to config")
else:
    print("    Already configured")

# ── PATCH 3: Add test-alert endpoint to webhook_server ───────────
content = open("core/webhook_server.py").read()
if "/test-alert" not in content:
    test_endpoint = '''
@app.post("/test-alert/{channel}")
async def test_alert(channel: str):
    from alerts.alert_manager import alert_manager
    try:
        if channel == "telegram":
            await alert_manager.send_telegram(
                "SENTINEL-X TEST\\nTelegram alerts working! Bot is connected."
            )
            return {"status": "sent", "channel": "telegram"}
        elif channel == "whatsapp":
            alert_manager.send_whatsapp(
                "SENTINEL-X TEST - WhatsApp alerts working!"
            )
            return {"status": "sent", "channel": "whatsapp"}
        return {"status": "error", "message": "Unknown channel"}
    except Exception as e:
        return {"status": "error", "message": str(e)}

@app.post("/mode/{new_mode}")
async def switch_mode(new_mode: str):
    if new_mode not in ("paper", "live"):
        return {"error": "Mode must be paper or live"}
    # Update .env
    env = open(".env").read()
    env = __import__("re").sub(r"ENV=\\w+", f"ENV={new_mode}", env)
    open(".env", "w").write(env)
    _bot_state["mode"] = new_mode
    logger.info(f"[Mode] Switched to {new_mode.upper()}")
    if new_mode == "live":
        logger.critical("[Mode] LIVE MODE ACTIVATED - Real orders will be placed!")
    return {"mode": new_mode, "message": f"Switched to {new_mode}"}
'''
    content = content.replace('@app.get("/health")', test_endpoint + '\n@app.get("/health")')
    open("core/webhook_server.py", "w").write(content)
    print("\n[3] ✅ /test-alert and /mode endpoints added")

print("\n" + "=" * 60)
print("  Setup complete!")
print("\n  NEXT STEPS:")
print("\n  1. Add to .env file:")
print("     TELEGRAM_BOT_TOKEN=your_token_here")
print("     TELEGRAM_CHAT_ID=your_chat_id_here")
print("     TWILIO_ACCOUNT_SID=ACxxxxxxxx")
print("     TWILIO_AUTH_TOKEN=xxxxxxxx")
print("     TWILIO_WHATSAPP_FROM=whatsapp:+14155238886")
print("     TWILIO_WHATSAPP_TO=whatsapp:+91XXXXXXXXXX")
print("\n  2. Install Twilio:")
print("     pip install twilio aiohttp")
print("\n  3. Test alerts:")
print("     curl -X POST http://localhost:5000/test-alert/telegram")
print("     curl -X POST http://localhost:5000/test-alert/whatsapp")
print("\n  4. Switch to LIVE mode:")
print("     curl -X POST http://localhost:5000/mode/live")
print("     OR click PAPER badge in dashboard sidebar")
print("=" * 60)
