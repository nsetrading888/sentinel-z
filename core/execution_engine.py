"""
Sentinel-X :: Execution Engine
Handles order placement with anti-slippage logic, order slicing,
multi-leg options execution, and health monitoring.
"""
from __future__ import annotations
import asyncio
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from loguru import logger

from config.settings import settings
from core.risk_manager import risk_manager
from core.strategy_engine import TradeSignal


# ── Abstract Broker Interface ─────────────────────────────────────
class BrokerBase:
    name: str = "base"

    async def connect(self) -> bool:
        raise NotImplementedError

    async def get_quote(self, symbol: str, exchange: str = "NSE") -> Dict:
        raise NotImplementedError

    async def place_order(self, order: Dict) -> Dict:
        raise NotImplementedError

    async def modify_order(self, order_id: str, params: Dict) -> Dict:
        raise NotImplementedError

    async def cancel_order(self, order_id: str) -> Dict:
        raise NotImplementedError

    async def get_positions(self) -> List[Dict]:
        raise NotImplementedError

    async def get_order_status(self, order_id: str) -> Dict:
        raise NotImplementedError

    async def close_all_positions(self) -> List[Dict]:
        raise NotImplementedError

    async def health_check(self) -> bool:
        raise NotImplementedError


# ── Zerodha Kite Broker ───────────────────────────────────────────
class ZerodhaBroker(BrokerBase):
    name = "zerodha"

    def __init__(self):
        self._kite = None
        self._connected = False

    async def connect(self) -> bool:
        try:
            from kiteconnect import KiteConnect
            self._kite = KiteConnect(api_key=settings.zerodha_api_key)
            self._kite.set_access_token(settings.zerodha_access_token)
            profile = self._kite.profile()
            logger.info(f"[Zerodha] Connected: {profile.get('user_name', 'Unknown')}")
            self._connected = True
            return True
        except Exception as e:
            logger.error(f"[Zerodha] Connection failed: {e}")
            return False

    async def get_quote(self, symbol: str, exchange: str = "NSE") -> Dict:
        loop = asyncio.get_event_loop()
        key = f"{exchange}:{symbol}"
        result = await loop.run_in_executor(None, lambda: self._kite.quote([key]))
        return result.get(key, {})

    async def place_order(self, order: Dict) -> Dict:
        from kiteconnect import KiteConnect
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            lambda: self._kite.place_order(
                variety=order.get("variety", KiteConnect.VARIETY_REGULAR),
                exchange=order.get("exchange", "NSE"),
                tradingsymbol=order["symbol"],
                transaction_type=order["side"],
                quantity=order["quantity"],
                order_type=order.get("order_type", "LIMIT"),
                product=order.get("product", "MIS"),
                price=order.get("price"),
                trigger_price=order.get("trigger_price"),
                tag=order.get("tag", "SENTINEL-X"),
            )
        )
        return {"order_id": result, "status": "PLACED"}

    async def cancel_order(self, order_id: str) -> Dict:
        from kiteconnect import KiteConnect
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            lambda: self._kite.cancel_order(
                variety=KiteConnect.VARIETY_REGULAR,
                order_id=order_id,
            )
        )
        return {"order_id": result, "status": "CANCELLED"}

    async def get_positions(self) -> List[Dict]:
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(None, self._kite.positions)
        return result.get("day", [])

    async def close_all_positions(self) -> List[Dict]:
        positions = await self.get_positions()
        results = []
        for pos in positions:
            if pos.get("quantity", 0) != 0:
                side = "SELL" if pos["quantity"] > 0 else "BUY"
                order = {
                    "symbol": pos["tradingsymbol"],
                    "exchange": pos.get("exchange", "NSE"),
                    "side": side,
                    "quantity": abs(pos["quantity"]),
                    "order_type": "MARKET",
                    "product": pos.get("product", "MIS"),
                }
                result = await self.place_order(order)
                results.append(result)
        return results

    async def health_check(self) -> bool:
        try:
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(None, self._kite.profile)
            return True
        except Exception:
            return False


# ── Angel One Broker (Fallback) ───────────────────────────────────
class AngelOneBroker(BrokerBase):
    name = "angel"

    def __init__(self):
        self._smart_api = None

    async def connect(self) -> bool:
        try:
            from SmartApi import SmartConnect
            import pyotp

            self._smart_api = SmartConnect(api_key=settings.angel_api_key)
            totp = pyotp.TOTP(settings.angel_totp_secret).now()
            data = self._smart_api.generateSession(
                settings.angel_client_id, settings.angel_password, totp
            )
            if data.get("status"):
                logger.info("[Angel] Connected successfully.")
                try:
                    from core.realtime_feed import start_websocket
                    feed_token = data.get("data", {}).get("feedToken", "")
                    start_websocket(self._smart_api, settings.angel_client_id, feed_token)
                    logger.info("[Angel] Real-time feed started")
                except Exception as e:
                    logger.warning(f"[Angel] WebSocket fallback: {e}")
                return True
        except Exception as e:
            logger.error(f"[Angel] Connection failed: {e}")
        return False

    async def place_order(self, order: Dict) -> Dict:
        loop = asyncio.get_event_loop()
        params = {
            "variety": "NORMAL",
            "tradingsymbol": order["symbol"],
            "symboltoken": order.get("symbol_token", ""),
            "transactiontype": order["side"],
            "exchange": order.get("exchange", "NSE"),
            "ordertype": order.get("order_type", "LIMIT"),
            "producttype": "INTRADAY",
            "duration": "DAY",
            "price": str(order.get("price", 0)),
            "quantity": str(order["quantity"]),
        }
        result = await loop.run_in_executor(
            None, lambda: self._smart_api.placeOrder(params)
        )
        return {"order_id": result.get("data", {}).get("orderid"), "status": "PLACED"}

    async def health_check(self) -> bool:
        try:
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(None, self._smart_api.getProfile, "")
            return result.get("status", False)
        except Exception:
            return False

    async def close_all_positions(self) -> List[Dict]:
        return []


# ── Execution Engine ──────────────────────────────────────────────
class ExecutionEngine:
    """
    The smart order router.
    Anti-slippage, order slicing, spread monitoring, health checks.
    """

    def __init__(self):
        self._primary: Optional[BrokerBase] = None
        self._secondary: Optional[BrokerBase] = None
        self._active_broker: Optional[BrokerBase] = None
        self._health_task: Optional[asyncio.Task] = None
        self._is_paper = settings.env in ("paper", "backtest")

    async def start(self) -> None:
        """Initialize brokers."""
        self._primary = self._init_broker(settings.primary_broker)
        self._secondary = self._init_broker(settings.secondary_broker)

        connected = await self._primary.connect()
        if connected:
            self._active_broker = self._primary
        else:
            logger.warning("[Execution] Primary broker failed. Trying secondary.")
            connected = await self._secondary.connect()
            if connected:
                self._active_broker = self._secondary
        if self._is_paper:
            logger.info("[Execution] Paper mode — orders will be simulated.")

        # Start health monitor
        self._health_task = asyncio.create_task(self._health_monitor())
        logger.info(f"[Execution] Engine started. Mode={settings.env}")

    def _init_broker(self, name: str) -> BrokerBase:
        if name == "zerodha": return ZerodhaBroker()
        if name == "angel":   return AngelOneBroker()
        return BrokerBase()

    # ── Health Monitor ────────────────────────────────────────────────
    async def _health_monitor(self) -> None:
        from alerts.alert_manager import alert_manager

        while True:
            await asyncio.sleep(settings.health_check_interval_secs)
            if self._is_paper or not self._active_broker:
                continue

            try:
                ok = await self._active_broker.health_check()
                if not ok:
                    logger.error("[Health] Primary broker API DOWN!")
                    await alert_manager.send_critical(
                        "🔴 BROKER API DOWN! Attempting failover to secondary broker."
                    )
                    # Failover
                    if self._secondary:
                        ok2 = await self._secondary.connect()
                        if ok2:
                            self._active_broker = self._secondary
                            await alert_manager.send_critical(
                                "✅ Failover to secondary broker successful."
                            )
            except Exception as e:
                logger.error(f"[Health] Monitor error: {e}")

    # ── Main Execute ──────────────────────────────────────────────────
    async def execute_signal(self, signal: TradeSignal, lot_info: Dict) -> Optional[Dict]:
        """
        Full execution pipeline:
        1. Fat-finger check
        2. Paper mode bypass
        3. Bid-ask spread check
        4. Limit-to-market order
        5. Slicing if needed
        """
        # Fat finger
        ok, reason = await risk_manager.check_order_frequency()
        if not ok:
            from alerts.alert_manager import alert_manager
            await alert_manager.send_critical(f"🚫 FAT FINGER BLOCKED: {reason}")
            return None

        lots = lot_info["lots"]
        quantity = lot_info["quantity"]

        if self._is_paper:
            return await self._paper_execute(signal, quantity)

        # Bid-Ask spread check
        spread_ok = await self._check_bid_ask_spread(signal.symbol, signal.entry_price)
        if not spread_ok:
            logger.warning(f"[Execution] Wide spread. Skipping {signal.symbol}.")
            return None

        # Slice if needed
        if lots > settings.order_slice_threshold:
            return await self._slice_and_execute(signal, lots, quantity)
        else:
            return await self._place_limit_order(signal, quantity)

    # ── Bid-Ask Spread Check ──────────────────────────────────────────
    async def _check_bid_ask_spread(self, symbol: str, expected_price: float) -> bool:
        try:
            if not self._active_broker:
                return True
            quote = await self._active_broker.get_quote(symbol)
            bid = float(quote.get("depth", {}).get("buy", [{}])[0].get("price", 0))
            ask = float(quote.get("depth", {}).get("sell", [{}])[0].get("price", 0))
            if bid <= 0 or ask <= 0:
                return True

            spread_pct = ((ask - bid) / bid) * 100
            if spread_pct > settings.max_bid_ask_spread_pct:
                logger.warning(f"[Execution] Spread too wide: {spread_pct:.2f}% > {settings.max_bid_ask_spread_pct}%")
                return False
            return True
        except Exception:
            return True  # Allow if check fails

    # ── Limit-to-Market Hybrid ────────────────────────────────────────
    async def _place_limit_order(self, signal: TradeSignal, quantity: int) -> Optional[Dict]:
        """
        Place limit at Ask + buffer%. If unfilled in N seconds, re-place.
        """
        limit_price = round(signal.entry_price * (1 + settings.limit_order_buffer_pct / 100), 2)

        order = {
            "symbol": signal.symbol,
            "side": "BUY" if signal.action == "BUY" else "SELL",
            "quantity": quantity,
            "price": limit_price,
            "order_type": "LIMIT",
            "exchange": "NSE",
            "tag": f"SX_{signal.strategy_name[:10].upper()}",
        }

        result = await self._active_broker.place_order(order)
        order_id = result.get("order_id")
        logger.info(f"[Execution] Limit order placed: {order_id} @ {limit_price}")

        # Wait and check fill
        await asyncio.sleep(settings.order_timeout_seconds)
        status = await self._active_broker.get_order_status(order_id)

        if status.get("status") not in ("COMPLETE", "FILLED"):
            logger.info(f"[Execution] Limit unfilled. Converting to market.")
            await self._active_broker.cancel_order(order_id)
            order["order_type"] = "MARKET"
            order.pop("price", None)
            result = await self._active_broker.place_order(order)

        return result

    # ── Iceberg Order Slicing ─────────────────────────────────────────
    async def _slice_and_execute(
        self, signal: TradeSignal, total_lots: int, total_qty: int
    ) -> Dict:
        """Split large orders into chunks to avoid price impact."""
        lot_size = total_qty // total_lots
        chunk_size = settings.order_slice_threshold * lot_size
        chunks = []
        remaining = total_qty

        while remaining > 0:
            qty = min(chunk_size, remaining)
            result = await self._place_limit_order(signal, qty)
            chunks.append(result)
            remaining -= qty
            await asyncio.sleep(0.5)  # Small delay between slices

        logger.info(f"[Execution] Sliced {total_lots} lots into {len(chunks)} chunks.")
        return {"slices": chunks, "total_lots": total_lots, "total_qty": total_qty}

    # ── Paper Trade ───────────────────────────────────────────────────
    async def _paper_execute(self, signal: TradeSignal, quantity: int) -> Dict:
        """Simulate order fill with configured slippage."""
        # Cap to exactly 1 lot per trade
        LOT_SIZES = {"NIFTY":65,"BANKNIFTY":30,"FINNIFTY":60,
                     "MIDCPNIFTY":120,"SENSEX":20,"NIFTYNXT50":25}
        import re as _re
        sym = signal.symbol
        m = _re.match(r"([A-Z ]+?)[\d]", sym)
        underlying = m.group(1).strip() if m else "NIFTY"
        # Map NIFTY MIDCAP 150 -> MIDCPNIFTY
        if "MIDCAP" in underlying: underlying = "MIDCPNIFTY"
        elif "NIFTYNXT" in underlying: underlying = "NIFTYNXT50"
        lot_size = LOT_SIZES.get(underlying, 65)
        quantity = lot_size  # Always exactly 1 lot
        slippage = settings.paper_slippage_pct / 100
        if signal.action == "BUY":
            fill_price = signal.entry_price * (1 + slippage)
        else:
            fill_price = signal.entry_price * (1 - slippage)

        order_id = f"PAPER_{int(time.time())}"
        logger.info(
            f"[Paper] {signal.action} {quantity}x {signal.symbol} "
            f"@ {fill_price:.2f} (slip={slippage*100:.1f}%)"
        )
        return {
            "order_id": order_id, "status": "FILLED",
            "fill_price": round(fill_price, 2),
            "quantity": quantity, "is_paper": True,
        }

    # ── Kill Switch: Close All ────────────────────────────────────────

    async def _paper_execute_sell(self, signal: dict) -> dict:
        """Simulate SELL option execution in paper mode."""
        from core.realtime_feed import _option_ticks as _ot
        from loguru import logger

        sell_sym  = signal.get("sell_symbol", "")
        hedge_sym = signal.get("hedge_symbol", "")
        lots      = signal.get("lots", 1)

        # Get LTP for sold option
        tk_sell  = _ot.get(sell_sym.replace(" ","")) or {}
        tk_hedge = _ot.get(hedge_sym.replace(" ","")) or {}
        sell_premium  = float(tk_sell.get("ltp",0))
        hedge_premium = float(tk_hedge.get("ltp",0))

        if not sell_premium:
            logger.warning(f"[Paper-Sell] No LTP for {sell_sym} — using estimated")
            sell_premium = signal.get("estimated_premium", 50)

        # Net credit received
        net_credit = sell_premium - hedge_premium
        sl_price   = round(sell_premium * (1 + signal.get("sl_pct", 1.0)), 2)
        target_price = round(sell_premium * (1 - signal.get("target_pct", 0.5)), 2)

        result = {
            "sell_symbol":    sell_sym,
            "hedge_symbol":   hedge_sym,
            "sell_premium":   sell_premium,
            "hedge_premium":  hedge_premium,
            "net_credit":     round(net_credit, 2),
            "sl_price":       sl_price,       # Exit sell if sell option rises to this
            "target_price":   target_price,   # Exit when sell option falls to this
            "lots":           lots,
            "status":         "EXECUTED",
            "mode":           "PAPER",
            "time_exit":      signal.get("time_exit", "14:30"),
        }

        logger.info(
            f"[Paper-Sell] SELL {lots}x {sell_sym} @ Rs.{sell_premium:.2f} "
            f"| Hedge {hedge_sym} @ Rs.{hedge_premium:.2f} "
            f"| Net credit: Rs.{net_credit:.2f}/unit "
            f"| SL: Rs.{sl_price:.2f} Target: Rs.{target_price:.2f}"
        )
        return result

    async def emergency_close_all(self, reason: str = "Kill Switch") -> None:
        from alerts.alert_manager import alert_manager

        logger.critical(f"[Execution] EMERGENCY CLOSE ALL: {reason}")
        await alert_manager.send_critical(f"🚨 EMERGENCY EXIT: {reason}")

        if self._is_paper:
            logger.info("[Paper] All positions closed (paper).")
            return

        if self._active_broker:
            results = await self._active_broker.close_all_positions()
            await alert_manager.send_critical(
                f"✅ {len(results)} positions closed via market orders."
            )


# Singleton
execution_engine = ExecutionEngine()
