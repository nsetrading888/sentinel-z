"""Sentinel-X Alert Manager - Telegram + WhatsApp"""
import requests
from loguru import logger
from config.settings import settings


class AlertManager:
    def __init__(self):
        self.tg_token = getattr(settings, 'telegram_bot_token', '')
        self.tg_chat = getattr(settings, 'telegram_chat_id', '')
        self.twilio_sid = getattr(settings, 'twilio_account_sid', '')
        self.twilio_token = getattr(settings, 'twilio_auth_token', '')
        self.wa_from = getattr(settings, 'twilio_whatsapp_from', '')
        self.wa_to = getattr(settings, 'twilio_whatsapp_to', '')

    async def start(self):
        if self.tg_token:
            logger.info("[Alerts] Telegram configured")
        else:
            logger.warning("[Alerts] Telegram not configured.")
        if self.twilio_sid:
            logger.info("[Alerts] WhatsApp configured")
        logger.info("[Alerts] Alert Manager started.")

    def _send_telegram(self, message: str):
        if not self.tg_token or not self.tg_chat:
            return
        try:
            url = f"https://api.telegram.org/bot{self.tg_token}/sendMessage"
            requests.post(url, json={
                "chat_id": self.tg_chat,
                "text": message,
                "parse_mode": "HTML"
            }, timeout=5)
            logger.info(f"[Alerts] Telegram sent")
        except Exception as e:
            logger.error(f"[Alerts] Telegram error: {e}")

    def _send_whatsapp(self, message: str):
        # WhatsApp disabled - Twilio free sandbox limit (50/day)
        # To enable: upgrade Twilio account at console.twilio.com
        pass

    async def send(self, message: str, level: str = "INFO"):
        """Generic send — routes message to all configured channels."""
        self._send_telegram(message)
        self._send_whatsapp(message)

    async def send_critical(self, message: str):
        """Send a critical/emergency alert to all configured channels."""
        logger.warning(f"[Alerts] CRITICAL: {message}")
        self._send_telegram(f"🚨 <b>CRITICAL ALERT</b>\n{message}")
        self._send_whatsapp(f"SENTINEL-X CRITICAL: {message}")

    async def send_trade_alert(self, trade: dict):
        sym = trade.get("symbol", "")
        action = trade.get("action", "BUY")
        entry = trade.get("entry_price", 0)
        sl = trade.get("sl_price", 0)
        target = trade.get("target_price", 0)
        rr = trade.get("risk_reward", 0)
        strategy = trade.get("strategy_name", "")
        mode = getattr(settings, 'env', 'paper').upper()
        emoji = "≡ƒƒó" if action == "BUY" else "≡ƒö┤"

        tg_msg = (
            f"{emoji} <b>SENTINEL-X SIGNAL</b>\n"
            f"ΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöü\n"
            f"≡ƒôî <b>{sym}</b>\n"
            f"Action: <b>{action}</b>\n"
            f"Entry: Γé╣{entry:.2f}\n"
            f"SL: Γé╣{sl:.2f}\n"
            f"Target: Γé╣{target:.2f}\n"
            f"R:R = {rr:.1f}x\n"
            f"Strategy: {strategy}\n"
            f"ΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöü\n"
            f"Mode: {mode}"
        )

        wa_msg = (
            f"SENTINEL-X {action} SIGNAL\n"
            f"{sym}\n"
            f"Entry: Rs.{entry:.2f} | SL: Rs.{sl:.2f} | Target: Rs.{target:.2f}\n"
            f"R:R={rr:.1f}x | {strategy} | {mode}"
        )

        self._send_telegram(tg_msg)
        self._send_whatsapp(wa_msg)

    async def send_pnl_alert(self, symbol: str, pnl: float, result: str):
        emoji = "Γ£à" if pnl > 0 else "Γ¥î"
        msg = (
            f"{emoji} <b>TRADE CLOSED - {result}</b>\n"
            f"Symbol: {symbol}\n"
            f"P&L: {'+'if pnl>0 else ''}Γé╣{pnl:.0f}"
        )
        self._send_telegram(msg)
        self._send_whatsapp(f"SENTINEL-X CLOSED: {symbol} | {result} | PnL: Rs.{pnl:.0f}")

    async def send_daily_summary(self, trades: int, pnl: float, win_rate: float):
        emoji = "≡ƒôê" if pnl > 0 else "≡ƒôë"
        msg = (
            f"{emoji} <b>DAILY SUMMARY</b>\n"
            f"ΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöüΓöü\n"
            f"Trades: {trades}\n"
            f"P&L: {'+'if pnl>0 else ''}Γé╣{pnl:.0f}\n"
            f"Win Rate: {win_rate:.1f}%"
        )
        self._send_telegram(msg)
        self._send_whatsapp(f"SENTINEL-X DAILY: {trades} trades | PnL: Rs.{pnl:.0f} | WR: {win_rate:.1f}%")


alert_manager = AlertManager()
