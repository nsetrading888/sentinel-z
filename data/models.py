"""
Sentinel-X :: Database Models
SQLAlchemy ORM models for trade state persistence.
"""
from __future__ import annotations
import uuid
from datetime import datetime
from typing import Optional
from sqlalchemy import (
    Column, String, Float, Integer, Boolean,
    DateTime, Text, Enum, JSON, Index
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.ext.asyncio import (
    create_async_engine, async_sessionmaker, AsyncSession
)
import enum
from config.settings import settings


class Base(DeclarativeBase):
    pass


class TradeStatus(str, enum.Enum):
    PENDING    = "PENDING"
    OPEN       = "OPEN"
    SL_HIT     = "SL_HIT"
    TARGET_HIT = "TARGET_HIT"
    MANUAL_EXIT= "MANUAL_EXIT"
    EXPIRED    = "EXPIRED"
    ERROR      = "ERROR"


class OrderSide(str, enum.Enum):
    BUY  = "BUY"
    SELL = "SELL"


class ProductType(str, enum.Enum):
    INTRADAY = "INTRADAY"
    DELIVERY = "DELIVERY"
    OPTIONS  = "OPTIONS"
    FUTURES  = "FUTURES"


# ── Trade State (survives restarts) ────────────────────────────────
class Trade(Base):
    __tablename__ = "trades"

    id             = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    symbol         = Column(String(50), nullable=False, index=True)
    exchange       = Column(String(10), default="NSE")
    product_type   = Column(String(20))
    side           = Column(String(5))
    quantity       = Column(Integer, nullable=False)
    lots           = Column(Integer, default=1)
    entry_price    = Column(Float)
    sl_price       = Column(Float)
    target_price   = Column(Float)
    trailing_sl    = Column(Float)
    current_price  = Column(Float)
    exit_price     = Column(Float)
    pnl            = Column(Float, default=0.0)
    pnl_pct        = Column(Float, default=0.0)
    status         = Column(String(20), default=TradeStatus.PENDING)
    strategy_name  = Column(String(100))
    entry_reason   = Column(Text)         # Why the bot entered
    exit_reason    = Column(Text)
    broker_order_id= Column(String(100))
    broker         = Column(String(20))
    iv_at_entry    = Column(Float)
    vix_at_entry   = Column(Float)
    is_paper       = Column(Boolean, default=False)
    created_at     = Column(DateTime, default=datetime.utcnow)
    updated_at     = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    closed_at      = Column(DateTime)
    extra          = Column(JSON)         # Flexible metadata

    __table_args__ = (
        Index("ix_trades_status_created", "status", "created_at"),
    )


# ── Options-Specific Data ────────────────────────────────────────
class OptionTrade(Base):
    __tablename__ = "option_trades"

    id           = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    trade_id     = Column(String, index=True)
    underlying   = Column(String(30))
    expiry       = Column(String(20))
    strike       = Column(Float)
    option_type  = Column(String(2))     # CE | PE
    iv           = Column(Float)
    delta        = Column(Float)
    theta        = Column(Float)
    gamma        = Column(Float)
    vega         = Column(Float)
    iv_rank      = Column(Float)
    iv_percentile= Column(Float)
    leg_type     = Column(String(20))    # LONG | SHORT
    strategy_tag = Column(String(50))   # straddle | strangle | spread | naked
    created_at   = Column(DateTime, default=datetime.utcnow)


# ── Daily PnL Summary ────────────────────────────────────────────
class DailyPnL(Base):
    __tablename__ = "daily_pnl"

    id              = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    date            = Column(String(10), unique=True, index=True)  # YYYY-MM-DD
    starting_capital= Column(Float)
    realized_pnl    = Column(Float, default=0.0)
    unrealized_pnl  = Column(Float, default=0.0)
    total_trades    = Column(Integer, default=0)
    winning_trades  = Column(Integer, default=0)
    losing_trades   = Column(Integer, default=0)
    max_drawdown    = Column(Float, default=0.0)
    peak_capital    = Column(Float)
    kill_switch_hit = Column(Boolean, default=False)
    notes           = Column(Text)


# ── Strategy Performance ─────────────────────────────────────────
class StrategyPerformance(Base):
    __tablename__ = "strategy_performance"

    id             = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    strategy_name  = Column(String(100), index=True)
    date           = Column(String(10))
    total_trades   = Column(Integer, default=0)
    win_rate       = Column(Float)
    avg_pnl        = Column(Float)
    sharpe_ratio   = Column(Float)
    max_dd         = Column(Float)
    profit_factor  = Column(Float)
    last_backtest  = Column(DateTime)
    params         = Column(JSON)    # Current params (RSI period, etc.)


# ── Bot Event Log ─────────────────────────────────────────────────
class BotEvent(Base):
    __tablename__ = "bot_events"

    id         = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    event_type = Column(String(50), index=True)   # TRADE | ALERT | ERROR | SYSTEM
    severity   = Column(String(10))               # INFO | WARN | ERROR | CRITICAL
    message    = Column(Text)
    data       = Column(JSON)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


# ── Engine & Session Factory ─────────────────────────────────────
_engine = None
_session_factory = None


async def init_db() -> None:
    global _engine, _session_factory
    import os
    os.makedirs("data/db", exist_ok=True)

    _engine = create_async_engine(
        settings.database_url,
        echo=(settings.log_level == "DEBUG"),
        pool_pre_ping=True,
    )
    _session_factory = async_sessionmaker(
        bind=_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


def get_session() -> AsyncSession:
    if _session_factory is None:
        raise RuntimeError("Database not initialized. Call init_db() first.")
    return _session_factory()
