import sys
sys.path.insert(0,'.')
from config.settings import settings
import requests

print("Testing Telegram...")
print("Token:", settings.telegram_bot_token[:15]+"...")
print("Chat ID:", settings.telegram_chat_id)
url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage"
r = requests.post(url, json={"chat_id": settings.telegram_chat_id, "text": "SENTINEL-X LIVE - Alerts working!"}, timeout=10)
print("Result:", r.json())

print("\nTesting WhatsApp...")
print("SID:", settings.twilio_account_sid[:10]+"...")
print("To:", settings.twilio_whatsapp_to)
try:
    from twilio.rest import Client
    client = Client(settings.twilio_account_sid, settings.twilio_auth_token)
    msg = client.messages.create(
        body="SENTINEL-X LIVE - WhatsApp alerts working!",
        from_=settings.twilio_whatsapp_from,
        to=settings.twilio_whatsapp_to
    )
    print("WhatsApp sent! SID:", msg.sid, "Status:", msg.status)
except Exception as e:
    print("WhatsApp error:", e)
