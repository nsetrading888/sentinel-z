"""
Sentinel-X :: Core Settings
Loads and validates all configuration from .env
"""
from __future__ import annotations
from typing import List, Optional
from pydantic import Field, validator
from pydantic_settings import BaseSettings, SettingsConfigDict, SettingsConfigDict, SettingsConfigDict


class Settings(BaseSettings):
    # ── Bot Identity ─────────────────────────────────────────
    bot_name: str = "Sentinel-X"
    bot_version: str = "1.0.0"
    env: str = "paper"
    buying_only: bool = True
    log_level: str = "INFO"

    # ── Broker ───────────────────────────────────────────────
    primary_broker: str = "zerodha"
    secondary_broker: str = "angel"

    # Zerodha
    zerodha_api_key: str = ""
    zerodha_api_secret: str = ""
    zerodha_access_token: str = ""
    zerodha_user_id: str = ""
    zerodha_password: str = ""
    zerodha_totp_secret: str = ""

    # Angel One
    angel_api_key: str = ""
    angel_client_id: str = ""
    angel_password: str = ""
    angel_totp_secret: str = ""

    # Fyers
    fyers_app_id: str = ""
    fyers_secret_key: str = ""
    fyers_access_token: str = ""

    # ── Capital & Risk ────────────────────────────────────────
    total_capital: float = 1_000_000.0
    risk_per_trade_pct: float = 1.0
    daily_drawdown_limit_pct: float = 15.0
    soft_drawdown_alert_pct: float = 8.0
    reduce_size_after_loss_pct: float = 5.0
    max_open_positions: int = 5
    reward_risk_ratio: float = 3.0
    max_lots_per_trade: int = 10
    order_slice_threshold: int = 5

    # ── Strategy ──────────────────────────────────────────────
    active_strategies: str = "vix_options_strategy"
    default_timeframe: str = "5m"
    adx_threshold: float = 25.0
    iv_rank_threshold: float = 80.0
    vix_low: float = 15.0
    vix_high: float = 20.0
    vix_emergency_change_pct: float = 10.0

    # ── Execution ─────────────────────────────────────────────
    order_type: str = "LIMIT"
    limit_order_buffer_pct: float = 0.1
    order_timeout_seconds: int = 2
    max_slippage_pct: float = 0.2
    max_bid_ask_spread_pct: float = 1.5
    max_orders_per_second: int = 5

    # ── Watchlists ────────────────────────────────────────────
    scan_indices: str = "NIFTY,BANKNIFTY"
    top_momentum_stocks: int = 5
    enable_sector_heatmap: bool = True

    # ── Alerts ────────────────────────────────────────────────
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_alert_channel: str = ""
    whatsapp_account_sid: str = ""
    whatsapp_auth_token: str = ""
    whatsapp_from: str = ""
    whatsapp_to: str = ""

    # ── Database ──────────────────────────────────────────────
    db_type: str = "sqlite"
    db_path: str = "data/db/sentinel.db"
    db_url: str = ""

    # ── GUI ───────────────────────────────────────────────────
    gui_host: str = "0.0.0.0"
    gui_port: int = 8501
    gui_secret_key: str = "change_me"
    gui_username: str = "admin"
    gui_password: str = "password"

    # ── Webhook ───────────────────────────────────────────────
    webhook_host: str = "0.0.0.0"
    webhook_port: int = 5000
    webhook_secret: str = ""
    tradingview_webhook_path: str = "/webhook/tv"
    broker_webhook_path: str = "/webhook/broker"

    # ── Health ────────────────────────────────────────────────
    health_check_interval_secs: int = 10
    api_down_retry_attempts: int = 3

    # ── Paper / Backtest ──────────────────────────────────────
    paper_trading_capital: float = 100_000.0
    paper_slippage_pct: float = 0.5
    backtest_slippage_pct: float = 0.5
    backtest_brokerage_per_order: float = 20.0
    backtest_stt_options_pct: float = 0.05

    @property
    def indices_list(self) -> List[str]:
        return [x.strip() for x in self.scan_indices.split(",")]

    @property
    def strategies_list(self) -> List[str]:
        return [x.strip() for x in self.active_strategies.split(",")]

    @property
    def database_url(self) -> str:
        if self.db_url:
            return self.db_url
        return f"sqlite+aiosqlite:///{self.db_path}"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


# Singleton

    # Telegram
    telegram_bot_token: str = Field(default="", env="TELEGRAM_BOT_TOKEN")
    telegram_chat_id: str = Field(default="", env="TELEGRAM_CHAT_ID")

    # WhatsApp
    twilio_account_sid: str = Field(default="", env="TWILIO_ACCOUNT_SID")
    twilio_auth_token: str = Field(default="", env="TWILIO_AUTH_TOKEN")
    twilio_whatsapp_from: str = Field(default="", env="TWILIO_WHATSAPP_FROM")
    twilio_whatsapp_to: str = Field(default="", env="TWILIO_WHATSAPP_TO")

settings = Settings()
