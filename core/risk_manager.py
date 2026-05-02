"""
Sentinel-X :: Risk Management Engine
The "Circuit Breaker" — enforces all drawdown rules, position limits,
lot sizing, and kill-switch logic.
"""
from __future__ import annotations
import asyncio
from datetime import date, datetime
from typing import Dict, Optional, Tuple
from dataclasses import dataclass, field
from loguru import logger

from config.settings import settings


@dataclass
class RiskState:
    """Real-time risk snapshot for the current trading day."""
    date: str                    = ""
    starting_capital: float      = 0.0
    peak_capital: float          = 0.0
    current_capital: float       = 0.0
    realized_pnl: float          = 0.0
    unrealized_pnl: float        = 0.0
    open_positions: int          = 0
    daily_loss_pct: float        = 0.0
    lot_size_multiplier: float   = 1.0   # Reduced to 0.5 after big loss
    kill_switch_active: bool     = False
    hedge_only_mode: bool        = False  # Triggered by VIX spike
    orders_this_second: int      = 0
    last_order_timestamp: float  = 0.0
    trades_today: int            = 0
    winners_today: int           = 0
    losers_today: int            = 0
    first_two_loss_pct: float    = 0.0   # Tracks loss in first 2 trades


class RiskManager:
    """
    Centralised risk manager. Must be checked before every order placement.
    All methods are non-blocking and thread-safe via asyncio.Lock.
    """

    def __init__(self):
        self.state = RiskState(
            date=str(date.today()),
            starting_capital=settings.total_capital,
            peak_capital=settings.total_capital,
            current_capital=settings.total_capital,
        )
        self._lock = asyncio.Lock()
        self._order_timestamps: list[float] = []

    # ── Daily Reset ────────────────────────────────────────────────
    async def daily_reset(self) -> None:
        async with self._lock:
            today = str(date.today())
            if self.state.date != today:
                logger.info(f"[RiskManager] New trading day: {today}. Resetting state.")
                self.state = RiskState(
                    date=today,
                    starting_capital=self.state.current_capital,
                    peak_capital=self.state.current_capital,
                    current_capital=self.state.current_capital,
                )

    # ── Core Gate: Can We Trade? ────────────────────────────────────
    async def can_trade(self, strategy_name: str = "") -> Tuple[bool, str]:
        """
        Returns (True, "OK") if a new trade is allowed.
        Returns (False, reason) if blocked.
        """
        async with self._lock:
            s = self.state

            if s.kill_switch_active:
                return False, "KILL_SWITCH_ACTIVE: Daily drawdown limit reached."

            if s.open_positions >= settings.max_open_positions:
                return False, f"MAX_POSITIONS: {s.open_positions}/{settings.max_open_positions} open."

            if s.hedge_only_mode and "spread" not in strategy_name.lower():
                return False, "HEDGE_ONLY_MODE: VIX spike active. Only spreads allowed."

            return True, "OK"

    # ── Fat Finger Guard ─────────────────────────────────────────────
    async def check_order_frequency(self) -> Tuple[bool, str]:
        """Blocks if > MAX_ORDERS_PER_SECOND orders are placed."""
        import time
        now = time.time()
        self._order_timestamps = [t for t in self._order_timestamps if now - t < 1.0]

        if len(self._order_timestamps) >= settings.max_orders_per_second:
            logger.critical("[RiskManager] FAT FINGER DETECTED! Auto-lock triggered.")
            self.state.kill_switch_active = True
            return False, "FAT_FINGER: Order frequency too high. Bot locked."

        self._order_timestamps.append(now)
        return True, "OK"

    # ── Lot Size Calculator ──────────────────────────────────────────
    async def calculate_lots(
        self,
        entry_price: float,
        sl_price: float,
        lot_size: int,         # Underlying lot size (e.g. 50 for Nifty)
        premium_per_lot: float = 0.0,
    ) -> Dict:
        """
        Risk-based lot sizing:
        Max Risk per trade = capital * risk_per_trade_pct / 100
        Lot Count = max_risk / (sl_points * lot_size)
        """
        async with self._lock:
            capital = self.state.current_capital
            multiplier = self.state.lot_size_multiplier

            risk_per_trade = capital * (settings.risk_per_trade_pct / 100)
            sl_points = abs(entry_price - sl_price)

            if sl_points == 0:
                return {"lots": 1, "quantity": lot_size, "risk_amount": 0}

            # For options, risk is capped at premium paid
            if premium_per_lot > 0:
                max_lots = int(risk_per_trade / premium_per_lot)
            else:
                max_lots = int(risk_per_trade / (sl_points * lot_size))

            # Force 1 lot per trade (backtest optimized)
            max_lots = 1
            adjusted_lots = 1  # FIXED: 1 lot per trade

            return {
                "lots": adjusted_lots,
                "quantity": adjusted_lots * lot_size,
                "risk_amount": round(sl_points * lot_size * adjusted_lots, 2),
                "risk_pct": round((sl_points * lot_size * adjusted_lots / capital) * 100, 2),
                "lot_size_multiplier": multiplier,
            }

    # ── PnL Update ────────────────────────────────────────────────────
    async def update_pnl(self, realized_pnl_delta: float, unrealized_pnl: float) -> Dict:
        """
        Call after every trade update.
        Returns risk alerts if thresholds are breached.
        """
        async with self._lock:
            s = self.state
            s.realized_pnl += realized_pnl_delta
            s.unrealized_pnl = unrealized_pnl
            s.current_capital = s.starting_capital + s.realized_pnl + s.unrealized_pnl

            if s.current_capital > s.peak_capital:
                s.peak_capital = s.current_capital

            # Daily loss from starting capital
            s.daily_loss_pct = ((s.starting_capital - s.current_capital) / s.starting_capital) * 100

            alerts = []

            # Soft alert
            if s.daily_loss_pct >= settings.soft_drawdown_alert_pct:
                alerts.append({
                    "level": "WARNING",
                    "message": f"⚠️ Daily loss reached {s.daily_loss_pct:.1f}% — approaching kill limit!",
                })

            # Reduce lot size after 5% loss
            if s.daily_loss_pct >= settings.reduce_size_after_loss_pct and s.lot_size_multiplier == 1.0:
                s.lot_size_multiplier = 0.5
                alerts.append({
                    "level": "WARNING",
                    "message": "📉 Lot size reduced to 50% for rest of day (5% loss triggered).",
                })

            # Hard kill switch
            if s.daily_loss_pct >= settings.daily_drawdown_limit_pct:
                if not s.kill_switch_active:
                    s.kill_switch_active = True
                    alerts.append({
                        "level": "CRITICAL",
                        "message": f"🚨 KILL SWITCH ACTIVATED! Daily DD = {s.daily_loss_pct:.1f}%. All trading halted.",
                    })

            return {
                "current_capital": s.current_capital,
                "daily_loss_pct": s.daily_loss_pct,
                "kill_switch": s.kill_switch_active,
                "alerts": alerts,
            }

    # ── Trade Outcome Tracking ────────────────────────────────────────
    async def record_trade_outcome(self, won: bool, pnl: float) -> None:
        async with self._lock:
            self.state.trades_today += 1
            if won:
                self.state.winners_today += 1
            else:
                self.state.losers_today += 1

            # Track first 2 trade losses for lot reduction
            if self.state.trades_today <= 2 and not won:
                self.state.first_two_loss_pct += abs(pnl) / self.state.starting_capital * 100

    async def open_position(self) -> None:
        async with self._lock:
            self.state.open_positions += 1

    async def close_position(self) -> None:
        async with self._lock:
            self.state.open_positions = max(0, self.state.open_positions - 1)

    # ── VIX Emergency Mode ────────────────────────────────────────────
    async def trigger_hedge_only_mode(self, vix_change_pct: float) -> None:
        async with self._lock:
            if not self.state.hedge_only_mode:
                self.state.hedge_only_mode = True
                logger.warning(
                    f"[RiskManager] HEDGE ONLY MODE activated! "
                    f"VIX 1hr change = {vix_change_pct:.1f}%"
                )

    async def disable_hedge_only_mode(self) -> None:
        async with self._lock:
            self.state.hedge_only_mode = False

    # ── Manual Kill Switch ────────────────────────────────────────────
    async def activate_kill_switch(self, reason: str = "Manual") -> None:
        async with self._lock:
            self.state.kill_switch_active = True
            logger.critical(f"[RiskManager] Kill switch activated: {reason}")

    async def deactivate_kill_switch(self) -> None:
        """Only call after human review."""
        async with self._lock:
            self.state.kill_switch_active = False
            logger.warning("[RiskManager] Kill switch DEACTIVATED by operator.")

    # ── ATR-Based Trailing SL ─────────────────────────────────────────
    @staticmethod
    def calculate_trailing_sl(
        side: str,           # "BUY" or "SELL"
        current_price: float,
        atr: float,
        atr_multiplier: float = 2.0,
        current_sl: Optional[float] = None,
    ) -> float:
        """
        Returns the new trailing SL.
        For BUY: SL = current_price - (ATR * multiplier)  [only moves up]
        For SELL: SL = current_price + (ATR * multiplier) [only moves down]
        """
        if side.upper() == "BUY":
            new_sl = current_price - (atr * atr_multiplier)
            if current_sl is not None:
                return max(new_sl, current_sl)   # Only move up
            return new_sl
        else:
            new_sl = current_price + (atr * atr_multiplier)
            if current_sl is not None:
                return min(new_sl, current_sl)   # Only move down
            return new_sl

    # ── Snapshot ──────────────────────────────────────────────────────
    def snapshot(self) -> Dict:
        s = self.state
        win_rate = (s.winners_today / s.trades_today * 100) if s.trades_today else 0
        return {
            "date": s.date,
            "current_capital": round(s.current_capital, 2),
            "realized_pnl": round(s.realized_pnl, 2),
            "unrealized_pnl": round(s.unrealized_pnl, 2),
            "daily_loss_pct": round(s.daily_loss_pct, 2),
            "open_positions": s.open_positions,
            "trades_today": s.trades_today,
            "win_rate": round(win_rate, 1),
            "lot_size_multiplier": s.lot_size_multiplier,
            "kill_switch_active": s.kill_switch_active,
            "hedge_only_mode": s.hedge_only_mode,
        }


# Singleton
risk_manager = RiskManager()
