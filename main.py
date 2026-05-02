"""
Sentinel-X :: Main Bot Orchestrator
- Dynamic lot sizing based on actual fund size (Angel One balance)
- Option prices rounded to nearest integer to avoid order rejection
- Trailing SL uses updated sl_price after lock (critical fix)

FIXES APPLIED (2026-04-29):
  1. SQLite: exit_time → closed_at, entry_time → created_at (trades table schema)
  2. Live LTP sanity check before entry — skips if price >8% from signal price
  3. Lot multiplier uses round() instead of int() to prevent always flooring to 1
"""
from __future__ import annotations
import asyncio
import signal as os_signal
from datetime import datetime, time as dtime
from typing import Dict, List
from loguru import logger
import pytz

from config.settings import settings
try:
    from core.webhook_server import increment_scan, is_paused, add_signal_to_feed
except ImportError:
    def increment_scan(): pass
    def is_paused(): return False
    def add_signal_to_feed(*a, **k): pass
from core.risk_manager import risk_manager
from core.market_data import market_data, INDEX_SYMBOLS
from core.strategy_engine import strategy_engine
from core.execution_engine import execution_engine
from alerts.alert_manager import alert_manager
from data.models import init_db

IST          = pytz.timezone("Asia/Kolkata")
MARKET_CLOSE = dtime(15, 30)
SCAN_START   = dtime(9, 16)

# ── Portfolio MTM target ───────────────────────────────────────────────────
# If total notional P&L across ALL open positions reaches this fraction of
# starting capital for the day, close every position immediately.
MTM_TARGET_PCT = 0.03   # 3% of fund = book-all trigger


# ── Dynamic Lot Sizing ─────────────────────────────────────────────────────
async def get_available_capital() -> float:
    """
    Fetch actual available capital from Angel One (live mode).
    Paper mode uses settings.paper_trading_capital.
    Fallback to settings.total_capital if API fails.
    """
    if settings.env == "paper":
        return float(settings.paper_trading_capital)
    try:
        broker = execution_engine._active_broker
        if broker and hasattr(broker, "_smart_api") and broker._smart_api:
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(
                None, lambda: broker._smart_api.rmsLimit())
            if result and result.get("status") and result.get("data"):
                data = result["data"]
                net = float(data.get("net", 0) or
                            data.get("availablecash", 0) or 0)
                if net > 0:
                    logger.info(f"[Capital] Angel One fund: ₹{net:,.0f}")
                    return net
    except Exception as e:
        logger.debug(f"[Capital] API fetch failed: {e}")
    cap = float(settings.total_capital)
    logger.info(f"[Capital] Using configured capital: ₹{cap:,.0f}")
    return cap


def calculate_dynamic_lots(
    entry_price: float,
    sl_price: float,
    lot_size: int,
    capital: float,
) -> Dict:
    """
    Dynamic lot sizing — risk 2% of capital per trade.

    Capital ₹1L  → risk ₹2,000  → e.g. 1 lot NIFTY
    Capital ₹2L  → risk ₹4,000  → e.g. 2 lots NIFTY
    Capital ₹5L  → risk ₹10,000 → e.g. 5 lots NIFTY
    Capital ₹10L → risk ₹20,000 → e.g. 10 lots (capped by MAX_LOTS_PER_TRADE)
    """
    risk_pct    = float(getattr(settings, "risk_per_trade_pct", 2.0)) / 100
    risk_amount = capital * risk_pct
    risk_per_lot = abs(entry_price - sl_price) * lot_size

    lots = max(1, int(risk_amount / risk_per_lot)) if risk_per_lot > 0 else 1
    max_lots = int(getattr(settings, "max_lots_per_trade", 5))
    lots = min(lots, max_lots)
    quantity = lots * lot_size

    logger.info(
        f"[Lots] Capital=₹{capital:,.0f} | Risk={risk_pct*100:.0f}% "
        f"(₹{risk_amount:,.0f}) | Risk/lot=₹{risk_per_lot:,.0f} | "
        f"Lots={lots} Qty={quantity}"
    )
    return {"lots": lots, "quantity": quantity, "risk_amount": round(risk_amount, 2)}


class SentinelX:
    def __init__(self):
        self._running = False
        self._scan_symbols: List[str] = []
        self._market_context: Dict = {}
        self._scan_interval = 300
        self._current_capital = 0.0
        self._tf_cache: Dict = {}          # {(symbol,interval): df} — reset each scan
        self._tf_cache_time: float = 0.0   # epoch of last cache fill

    async def start(self) -> None:
        logger.info("=" * 60)
        logger.info(f"  Sentinel-X v{settings.bot_version} Starting...")
        logger.info(f"  Mode: {settings.env.upper()}")
        logger.info("=" * 60)
        await init_db()
        await market_data.start()
        await execution_engine.start()
        await alert_manager.start()
        from backtesting.backtest_engine import backtest_engine
        await backtest_engine.set_broker(execution_engine._active_broker)
        logger.info(f"[Bot] Broker: {execution_engine._active_broker}")
        await self._build_watchlist()
        self._current_capital = await get_available_capital()
        logger.info(f"[Bot] Starting capital: ₹{self._current_capital:,.0f}")
        self._running = True
        await asyncio.gather(
            self._main_loop(), self._vix_monitor(),
            self._monitor_positions(), self._daily_reset_loop(),
            self._weekend_walk_forward(),
        )

    async def _main_loop(self) -> None:
        while self._running:
            now = datetime.now(IST).time()
            if not self._is_market_hours(now):
                if now.hour == 9 and now.minute == 16:
                    await self._morning_scan()
                await asyncio.sleep(60)
                continue
            await self._scan_and_trade()
            await asyncio.sleep(self._scan_interval)

    async def _scan_and_trade(self) -> None:
        increment_scan()
        if is_paused(): return
        logger.info(f"[Bot] Scanning {len(self._scan_symbols)} symbols...")
        # Reset TF cache at the start of every scan cycle
        self._tf_cache = {}
        import time as _time; self._tf_cache_time = _time.time()
        # Refresh capital on every scan
        self._current_capital = await get_available_capital()
        try:
            await asyncio.wait_for(self._refresh_market_context(), timeout=8.0)
        except Exception as e:
            logger.warning(f"[Bot] Context timeout: {e}")
        if risk_manager.snapshot()["kill_switch_active"]: return

        # ── Time-gate: block new entries near close or on expiry day ──────
        from config.dynamic_params import can_enter_new_position
        _dte_ctx = self._market_context.get("days_to_expiry", 4)
        _can, _why = can_enter_new_position(_dte_ctx)
        if not _can:
            logger.info(f"[Bot] Scan skipped — {_why}"); return

        for symbol in self._scan_symbols:
            try:
                await self._process_symbol(symbol)
            except Exception as e:
                logger.error(f"[Bot] Error {symbol}: {e}")

    async def _process_symbol(self, symbol: str) -> None:
        df = None
        try:
            from backtesting.backtest_engine import backtest_engine
            df = await asyncio.wait_for(
                backtest_engine.fetch_historical(symbol, days_back=1), timeout=15.0)
            if df is not None and len(df) > 0:
                df = await market_data.calculate_indicators(df)
                logger.info(f"[Bot] {symbol}: {len(df)} candles, indicators ready")
        except asyncio.TimeoutError:
            logger.warning(f"[Bot] {symbol}: timeout"); return
        except Exception as e:
            logger.warning(f"[Bot] {symbol}: {e}"); return

        # Duplicate guard
        try:
            import json as _j, pathlib as _pl
            _sf = _pl.Path("data/signal_feed.json")
            if _sf.exists():
                _sigs = _j.loads(_sf.read_text(encoding="utf-8"))
                _today = datetime.now(pytz.timezone("Asia/Kolkata")).strftime("%Y-%m-%d")
                _open = [s.get("underlying", s.get("symbol",""))
                         for s in _sigs
                         if s.get("date","") == _today
                         and s.get("status","") in ("EXECUTED","PAPER","OPEN")]
                _ul = symbol.replace("NIFTY MIDCAP 150","MIDCPNIFTY").replace("NIFTY NEXT 50","NIFTYNXT50")
                if any(_ul in o or symbol in o for o in _open):
                    logger.info(f"[Bot] {symbol}: already open today — skip")
                    return
        except Exception as e:
            logger.debug(f"[Bot] Dup guard: {e}")

        if df is None or len(df) < 50: return

        signals = await strategy_engine.scan(symbol, df, self._market_context)
        if not signals: return
        best = signals[0]

        # ══════════════════════════════════════════════════════════════════
        # COMBINED ANALYSIS ENGINE
        # Traditional (MTF + Candle + Volume) + ICT/SMT must AGREE to trade
        # ══════════════════════════════════════════════════════════════════
        try:
            import pandas as _pd

            # ── Layer 1: Multi-Timeframe Analysis ─────────────────────────
            mtf    = await self._mtf_direction(symbol)
            mtf_dir  = mtf["direction"]
            mtf_conf = mtf["confidence"]
            votes    = mtf["votes"]
            logger.info(
                f"[Analysis] MTF={mtf_dir} ({mtf_conf:.0%}) "
                f"D={votes['1D']} H={votes['1H']} 15m={votes['15m']} 5m={votes['5m']}"
            )

            # ── Layer 2: Candlestick + Volume on 5-min ────────────────────
            df5m = await self._fetch_tf(symbol, "FIVE_MINUTE", 1)
            candle = {"bias": "NEUTRAL", "pattern": "NONE", "strength": 0}
            volume = {"bias": "NEUTRAL", "spike": False, "ratio": 1.0}
            if df5m is not None and len(df5m) >= 10:
                candle = self._detect_candle_patterns(df5m)
                volume = self._volume_analysis(df5m)

            # Traditional score: MTF(3) + Candle(3) + Volume(2) = max 8
            trad_bull = trad_bear = 0
            if mtf_dir == "BULLISH":  trad_bull += 3
            elif mtf_dir == "BEARISH": trad_bear += 3
            if candle["bias"] == "BULLISH":  trad_bull += candle["strength"]
            elif candle["bias"] == "BEARISH": trad_bear += candle["strength"]
            if volume["bias"] == "BULLISH":  trad_bull += 2
            elif volume["bias"] == "BEARISH": trad_bear += 2
            trad_net  = trad_bull - trad_bear
            if   trad_net >=  3: trad_direction = "BULLISH"
            elif trad_net <= -3: trad_direction = "BEARISH"
            else:                trad_direction = "NEUTRAL"
            logger.info(
                f"[Analysis] Traditional → {trad_direction} "
                f"(bull={trad_bull} bear={trad_bear}) "
                f"| Candle={candle['pattern']} Vol={volume['bias']} spike={volume['spike']}"
            )

            # ── Layer 3: ICT / SMT Analysis ───────────────────────────────
            ict = await self._ict_analysis(symbol)
            ict_direction = ict["bias"]
            ict_conf      = ict["confidence"]
            logger.info(
                f"[Analysis] ICT → {ict_direction} (conf={ict_conf:.0%}) "
                f"| {ict['components']}"
            )

            # ── Combined Decision ─────────────────────────────────────────
            # RULE: Traditional AND ICT must agree. Neutral on either = skip.
            # If both bullish → BUY CALL
            # If both bearish → BUY PUT
            # Conflict or neutral → SKIP

            if trad_direction == "NEUTRAL":
                logger.info(
                    f"[Analysis] {symbol}: Traditional NEUTRAL — SKIPPING "
                    f"(need stronger traditional setup)"
                )
                return

            # ICT acts as a scoring bonus:
            # - If ICT agrees with Traditional → strong signal (proceed)
            # - If ICT is NEUTRAL → Traditional alone is enough (proceed with warning)
            # - If ICT CONFLICTS with Traditional → skip (smart money disagrees)
            if ict_direction != "NEUTRAL" and ict_direction != trad_direction:
                logger.info(
                    f"[Analysis] {symbol}: ICT CONFLICT — "
                    f"Traditional={trad_direction} ICT={ict_direction} — SKIPPING"
                )
                return

            final_direction = trad_direction
            combined_conf   = (mtf_conf + ict_conf) / 2

            if ict_direction == trad_direction:
                sync_label = "FULL SYNC ✅"
            else:
                sync_label = "TRADITIONAL ONLY ⚠️ (ICT neutral)"

            logger.info(
                f"[Analysis] {sync_label} {symbol}: {final_direction} "
                f"(trad_net={trad_net:+d} ict_score={ict['score']:+d} "
                f"combined_conf={combined_conf:.0%})"
            )

            # Apply direction to signal
            if final_direction == "BULLISH":
                best.action = "BUY"
                if best.symbol.endswith("PE"):
                    best.symbol = best.symbol[:-2] + "CE"
                    logger.info(f"[Analysis] Signal overridden → CALL (BULLISH)")
            elif final_direction == "BEARISH":
                best.action = "BUY"
                if best.symbol.endswith("CE"):
                    best.symbol = best.symbol[:-2] + "PE"
                    logger.info(f"[Analysis] Signal overridden → PUT (BEARISH)")

        except Exception as e:
            logger.warning(f"[Analysis] {symbol}: analysis failed ({e}) — using original signal")
        # ══════════════════════════════════════════════════════════════════

        # ── Dynamic params gate (VIX × DTE) ──────────────────────────────
        from config.dynamic_params import get_trade_params
        _vix = self._market_context.get("vix", 15)
        _dte = int((best.indicators or {}).get("days_ahead", 4))
        _params = get_trade_params(vix=_vix, dte=_dte)

        if not _params.allow_entry:
            logger.info(f"[Bot] [{symbol}] SKIP — {_params.skip_reason}"); return

        _conf = getattr(best, "confidence", 1.0)
        if _conf < _params.min_confidence:
            logger.info(
                f"[Bot] [{symbol}] SKIP — confidence {_conf:.0%} "
                f"< {_params.min_confidence:.0%} (VIX={_vix:.1f} DTE={_dte})"
            ); return

        # Override SL and target with dynamic values
        best.sl_price     = round(best.entry_price * (1 - _params.sl_pct))
        best.target_price = round(best.entry_price * (1 + _params.target_pct))
        logger.info(
            f"[DynParams] [{symbol}] "
            f"SL={_params.sl_pct*100:.0f}% ₹{best.sl_price} | "
            f"Tgt={_params.target_pct*100:.0f}% ₹{best.target_price} | "
            f"R:R={_params.risk_reward}x | Regime={_params.vix_regime}"
        )

        # Dynamic lot sizing
        lot_size = self._get_lot_size(symbol)
        lot_info = calculate_dynamic_lots(
            entry_price=best.entry_price,
            sl_price=best.sl_price,
            lot_size=lot_size,
            capital=self._current_capital,
        )

        # FIX 3: Use round() instead of int() so 1.6 → 2 instead of flooring to 1
        lot_info["lots"]     = max(1, round(lot_info["lots"] * _params.lot_multiplier))
        lot_info["quantity"] = lot_info["lots"] * lot_size

        ok, reason = await risk_manager.can_trade(best.strategy_name)
        if not ok:
            logger.info(f"[Bot] Blocked [{symbol}]: {reason}"); return

        # ── FIX 2: Live LTP sanity check — direct API call before entry ──
        # _option_ticks is empty at first scan so we call Angel One directly.
        try:
            import json as _json
            from pathlib import Path as _Path
            _tokens = _json.loads(_Path("data/nfo_tokens.json").read_text())
            _token  = _tokens.get(best.symbol)
            _live   = 0.0
            if _token:
                _broker = execution_engine._active_broker
                if _broker and hasattr(_broker, "_smart_api") and _broker._smart_api:
                    _loop = asyncio.get_event_loop()
                    _ltp_resp = await _loop.run_in_executor(
                        None,
                        lambda: _broker._smart_api.ltpData("NFO", best.symbol, _token)
                    )
                    if (_ltp_resp and _ltp_resp.get("status")
                            and _ltp_resp.get("data")):
                        _live = float(_ltp_resp["data"].get("ltp", 0) or 0)

            if _live > 0:
                _dev = abs(_live - best.entry_price) / best.entry_price
                if _dev > 0.08:  # stale strike — find a valid one in-range
                    logger.warning(
                        f"[Bot] {best.symbol}: live ₹{_live:.0f} vs signal "
                        f"₹{best.entry_price:.0f} ({_dev:.1%} deviation) — searching better strike"
                    )
                    _new = await self._find_valid_strike(best.symbol, _broker, _tokens)
                    if _new is None:
                        logger.warning(
                            f"[Bot] {symbol}: no valid strike in premium range — SKIPPING"
                        )
                        return
                    best.symbol       = _new["symbol"]
                    best.entry_price  = _new["ltp"]
                    best.sl_price     = round(_new["ltp"] * (1 - _params.sl_pct))
                    best.target_price = round(_new["ltp"] * (1 + _params.target_pct))
                    logger.info(
                        f"[Bot] Strike adjusted → {best.symbol} @ ₹{best.entry_price} "
                        f"| SL=₹{best.sl_price} TGT=₹{best.target_price}"
                    )
                else:
                    best.entry_price  = round(_live)
                    best.sl_price     = round(_live * (1 - _params.sl_pct))
                    best.target_price = round(_live * (1 + _params.target_pct))
                    logger.info(
                        f"[Bot] {best.symbol}: entry adjusted to live "
                        f"₹{_live:.0f} | SL=₹{best.sl_price} TGT=₹{best.target_price}"
                    )
            else:
                logger.warning(
                    f"[Bot] {best.symbol}: could not fetch live LTP — "
                    f"proceeding with signal price ₹{best.entry_price:.0f}"
                )
        except Exception as _e:
            logger.debug(f"[Bot] LTP sanity check: {_e}")
        # ─────────────────────────────────────────────────────────────────

        await alert_manager.send_trade_alert({
            "symbol": best.symbol, "action": best.action,
            "entry_price": best.entry_price, "sl_price": best.sl_price,
            "target_price": best.target_price, "risk_reward": best.risk_reward,
            "strategy_name": best.strategy_name, "reasons": best.reasons,
        })

        await risk_manager.open_position()
        result = await execution_engine.execute_signal(best, lot_info)

        if result:
            logger.info(
                f"[Bot] Executed: {best.symbol} {best.action} @ ₹{best.entry_price:.0f} | "
                f"Lots={lot_info['lots']} Qty={lot_info['quantity']} | "
                f"Capital=₹{self._current_capital:,.0f}"
            )
            try: add_signal_to_feed(best, result)
            except Exception as e: logger.debug(f"[Bot] Feed: {e}")

            try:
                import requests as _req
                from config.settings import settings as _s
                ind = best.indicators or {}
                _msg = (
                    f"📈 SENTINEL-X SIGNAL\n"
                    f"{best.action} {best.symbol}\n"
                    f"Entry: ₹{best.entry_price:.0f}\n"
                    f"SL: ₹{best.sl_price:.0f} ({ind.get('sl_pct',0)*100:.0f}%) | "
                    f"Target: ₹{best.target_price:.0f} ({ind.get('target_pct',0)*100:.0f}%)\n"
                    f"R:R={best.risk_reward:.1f}x | {ind.get('expiry_window','?')} "
                    f"({ind.get('days_ahead','?')}d)\n"
                    f"Lots={lot_info['lots']} | Capital=₹{self._current_capital:,.0f}\n"
                    f"Mode: {_s.env.upper()}"
                )
                _req.post(f"https://api.telegram.org/bot{_s.telegram_bot_token}/sendMessage",
                    json={"chat_id": _s.telegram_chat_id, "text": _msg}, timeout=5)
            except Exception as e: logger.debug(f"[Bot] Alert: {e}")

            await self._save_trade(best, lot_info, result)

    async def _vix_monitor(self) -> None:
        while self._running:
            try:
                vix_data = await market_data.get_india_vix()
                self._market_context["vix"]        = vix_data.get("vix", 15)
                self._market_context["vix_regime"] = vix_data.get("regime", "NEUTRAL")
                if vix_data.get("emergency"):
                    await risk_manager.trigger_hedge_only_mode(vix_data["vix_1hr_change"])
                    await alert_manager.send_critical(f"⚠ VIX EMERGENCY: {vix_data['vix_1hr_change']:.1f}%")
            except Exception as e:
                logger.error(f"[VIX] {e}")
            await asyncio.sleep(300)

    async def _monitor_positions(self) -> None:
        import pathlib, json, re
        _closed = set()

        while self._running:
            try:
                await asyncio.sleep(3)
                from core.realtime_feed import _option_ticks, _tick_store
                ist = pytz.timezone("Asia/Kolkata")
                now = datetime.now(ist)
                is_eod = now.time() >= dtime(15, 15)

                # Auto-restore from trades_db
                try:
                    import json as _rj, pathlib as _rp
                    _db  = _rp.Path("data/trades_db.json")
                    _sf  = _rp.Path("data/signal_feed.json")
                    _td  = datetime.now().strftime("%Y-%m-%d")
                    _cur = []
                    if _sf.exists():
                        try: _cur = _rj.loads(_sf.read_text(encoding="utf-8"))
                        except: pass
                    _syms = {s.get("symbol","") for s in _cur}
                    if _db.exists():
                        _dbj = _rj.loads(_db.read_text(encoding="utf-8"))
                        _new = [t for t in _dbj.get("trades",[])
                                if t.get("date","") == _td
                                and t.get("status") in ("OPEN","EXECUTED","PAPER")
                                and t.get("symbol","") not in _syms]
                        if _new:
                            for t in _new:
                                _cur.append({
                                    "symbol":t.get("symbol",""),
                                    "option_type":t.get("option_type",""),
                                    "side":t.get("side","BUY"),
                                    "lots":t.get("lots",1),
                                    "entry_price":t.get("entry_price",0),
                                    "sl_price":t.get("sl_price",0),
                                    "target_price":t.get("target_price",0),
                                    "strategy":t.get("strategy",""),
                                    "date":t.get("date",_td),
                                    "time":t.get("entry_time","09:15:00"),
                                    "status":"EXECUTED"})
                            _sf.write_text(_rj.dumps(_cur, indent=2))
                            logger.info(f"[Restore] {len(_new)} trade(s) restored")
                except Exception as e: logger.debug(f"[Restore] {e}")

                sig_file = pathlib.Path("data/signal_feed.json")
                if not sig_file.exists(): continue
                signals = json.loads(sig_file.read_text())
                today   = now.strftime("%Y-%m-%d")
                changed = False

                # ── Portfolio MTM tracker ──────────────────────────────────
                _open_pnls: dict = {}

                for sig in signals:
                    if sig.get("date") != today: continue
                    if sig.get("status") not in ("EXECUTED","PAPER"): continue

                    sym    = sig.get("symbol","")
                    sig_id = f"{sym}_{sig.get('time','')}"
                    if sig_id in _closed: continue

                    entry = float(sig.get("entry_price", 0))
                    side  = sig.get("action","BUY")
                    lots  = int(sig.get("lots",1))

                    opt_tick = _option_ticks.get(sym, {})
                    ltp = float(opt_tick.get("ltp", 0))
                    if ltp <= 0:
                        m = re.match(r"([A-Z]+)\d+[A-Z]+(\d+)(CE|PE)", sym)
                        if m:
                            idx_t = _tick_store.get(m.group(1), {})
                            if idx_t and idx_t.get("change_pct"):
                                chg = idx_t["change_pct"] * (1 if m.group(3)=="CE" else -1) * 0.5
                                ltp = max(1.0, round(entry * (1 + chg/100)))

                    if ltp <= 0 or entry <= 0: continue

                    LOT_SIZES = {"NIFTY":65,"BANKNIFTY":30,"FINNIFTY":60,
                                 "MIDCPNIFTY":120,"SENSEX":20,"NIFTYNXT50":25}
                    m2 = re.match(r"([A-Z]+)", sym)
                    qty = lots * LOT_SIZES.get(m2.group(1) if m2 else "NIFTY", 65)
                    pnl = (ltp-entry)*qty if side=="BUY" else (entry-ltp)*qty

                    _open_pnls[sig_id] = {
                        "sig": sig, "pnl": pnl, "ltp": ltp,
                        "entry": entry, "sym": sym, "qty": qty, "side": side
                    }

                    # ── Step 1: Trailing SL update ────────────────────────
                    try:
                        ind = sig.get("indicators", {})
                        l1t = float(ind.get("lock1_trigger", 8))
                        l1s = float(ind.get("lock1_sl",      1.02))
                        l2t = float(ind.get("lock2_trigger", 18))
                        l2s = float(ind.get("lock2_sl",      1.10))
                        l2k = ind.get("lock2_key",           "10pct")
                        l3t = float(ind.get("lock3_trigger", 28))
                        l3s = float(ind.get("lock3_sl",      1.22))
                        l3k = ind.get("lock3_key",           "22pct")
                        gp     = (ltp-entry)/entry*100 if side=="BUY" else (entry-ltp)/entry*100
                        cur_sl = float(sig.get("sl_price", 0))
                        if gp >= l1t and cur_sl < entry:
                            sig["sl_price"] = round(entry * l1s)
                            sig["profit_locked"] = "breakeven"
                            logger.info(f"[Lock] {sym} +{gp:.0f}% → breakeven ₹{sig['sl_price']}")
                            changed = True
                        elif gp >= l2t and sig.get("profit_locked") != l2k:
                            ns = round(entry * l2s)
                            if ns > cur_sl:
                                sig["sl_price"] = ns; sig["profit_locked"] = l2k
                                logger.info(f"[Lock] {sym} +{gp:.0f}% → lock {l2k} ₹{ns}")
                                changed = True
                        elif gp >= l3t and sig.get("profit_locked") != l3k:
                            ns = round(entry * l3s)
                            if ns > cur_sl:
                                sig["sl_price"] = ns; sig["profit_locked"] = l3k
                                logger.info(f"[Lock] {sym} +{gp:.0f}% → lock {l3k} ₹{ns}")
                                changed = True
                    except Exception as e: logger.debug(f"[Lock] {e}")

                    # ── Step 2: Exit check using UPDATED sl_price ─────────
                    is_est = not opt_tick.get("ltp")
                    if is_est and not is_eod:
                        sl_hit = tgt_hit = False
                    else:
                        live_sl  = float(sig.get("sl_price",  entry * 0.8))
                        live_tgt = float(sig.get("target_price", entry * 1.5))
                        sl_hit  = ltp <= live_sl  if side=="BUY" else ltp >= live_sl
                        tgt_hit = ltp >= live_tgt if side=="BUY" else ltp <= live_tgt

                    exit_reason = None
                    if is_eod:    exit_reason = "EOD_EXIT"
                    elif sl_hit:  exit_reason = "SL_HIT"
                    elif tgt_hit: exit_reason = "TARGET_HIT"

                    # ── DTE/time-based force exit ─────────────────────────
                    if exit_reason is None:
                        try:
                            from config.dynamic_params import should_force_exit
                            _sig_dte  = int(sig.get("indicators", {}).get("days_ahead", 4))
                            _sig_time = sig.get("time", "09:15:00")
                            _fe, _fr  = should_force_exit(_sig_dte, _sig_time, now)
                            if _fe:
                                exit_reason = "TIME_EXIT"
                                logger.info(f"[TimeExit] {sym} — {_fr}")
                        except Exception as _e:
                            logger.debug(f"[TimeExit] {_e}")

                    if exit_reason:
                        _closed.add(sig_id)
                        _open_pnls.pop(sig_id, None)
                        sig.update({"status":exit_reason,"exit_price":round(ltp),
                            "pnl":round(pnl,2),"result":"WIN" if pnl>0 else "LOSS",
                            "exit_time":now.strftime("%H:%M:%S")})
                        changed = True

                        # FIX 1: Use closed_at and created_at (correct trades table schema)
                        try:
                            import sqlite3 as _sq
                            c = _sq.connect("data/db/sentinel.db")
                            c.execute("""UPDATE trades SET exit_price=?,closed_at=?,
                                exit_reason=?,pnl=?,status=?
                                WHERE symbol=? AND date(created_at)=? AND status='OPEN'""",
                                (ltp, now.isoformat(), exit_reason, round(pnl, 2),
                                 "WIN" if pnl > 0 else "LOSS", sym, now.strftime("%Y-%m-%d")))
                            c.commit(); c.close()
                        except Exception as e: logger.debug(f"[SQLite] {e}")

                        logger.info(
                            f"[Monitor] {exit_reason}: {sym} | "
                            f"₹{entry:.0f}→₹{ltp:.0f} | {'+'if pnl>0 else ''}₹{pnl:.0f}")
                        try:
                            from config.settings import settings
                            import requests as _req
                            emoji = "✅" if pnl > 0 else "❌"
                            msg = (
                                f"{emoji} TRADE CLOSED — {exit_reason}\n{sym}\n"
                                f"Entry: ₹{entry:.0f} → Exit: ₹{ltp:.0f}\n"
                                f"P&L: {'+'if pnl>0 else ''}₹{pnl:.0f}\n"
                                f"Result: {sig['result']}"
                            )
                            _req.post(
                                f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage",
                                json={"chat_id":settings.telegram_chat_id,"text":msg},timeout=5)
                            if settings.twilio_account_sid:
                                from twilio.rest import Client
                                Client(settings.twilio_account_sid,settings.twilio_auth_token
                                    ).messages.create(
                                    body=msg.replace("✅","").replace("❌",""),
                                    from_=settings.twilio_whatsapp_from,
                                    to=settings.twilio_whatsapp_to)
                        except Exception as e: logger.debug(f"[Alert] {e}")
                        try: await risk_manager.close_position(pnl)
                        except: pass

                # ── Portfolio MTM target check ─────────────────────────────
                if _open_pnls:
                    total_open_pnl  = sum(v["pnl"] for v in _open_pnls.values())
                    mtm_target_amt  = self._current_capital * MTM_TARGET_PCT
                    mtm_pct         = total_open_pnl / self._current_capital * 100

                    if total_open_pnl >= mtm_target_amt:
                        logger.info(
                            f"[MTM] Portfolio target hit! "
                            f"Total P&L ₹{total_open_pnl:,.0f} "
                            f"({mtm_pct:.2f}%) ≥ "
                            f"{MTM_TARGET_PCT*100:.0f}% target "
                            f"(₹{mtm_target_amt:,.0f}) — closing ALL positions"
                        )

                        for sid, pos in list(_open_pnls.items()):
                            psig  = pos["sig"]
                            pltp  = pos["ltp"]
                            ppnl  = pos["pnl"]
                            psym  = pos["sym"]
                            _closed.add(sid)
                            psig.update({
                                "status":      "MTM_TARGET",
                                "exit_price":  round(pltp),
                                "pnl":         round(ppnl, 2),
                                "result":      "WIN" if ppnl > 0 else "LOSS",
                                "exit_time":   now.strftime("%H:%M:%S"),
                            })
                            changed = True

                            # FIX 1 (MTM block): closed_at and created_at
                            try:
                                import sqlite3 as _sq2
                                c2 = _sq2.connect("data/db/sentinel.db")
                                c2.execute(
                                    """UPDATE trades SET exit_price=?,closed_at=?,
                                       exit_reason=?,pnl=?,status=?
                                       WHERE symbol=? AND date(created_at)=?
                                       AND status='OPEN'""",
                                    (pltp, now.isoformat(), "MTM_TARGET",
                                     round(ppnl, 2),
                                     "WIN" if ppnl > 0 else "LOSS",
                                     psym, now.strftime("%Y-%m-%d")),
                                )
                                c2.commit(); c2.close()
                            except Exception as e:
                                logger.debug(f"[MTM][SQLite] {e}")

                            try: await risk_manager.close_position(ppnl)
                            except: pass

                            logger.info(
                                f"[MTM] Closed {psym} | "
                                f"₹{pos['entry']:.0f}→₹{pltp:.0f} | "
                                f"+₹{ppnl:.0f}"
                            )

                        try:
                            from config.settings import settings
                            import requests as _req2
                            pos_lines = "\n".join(
                                f"  • {p['sym']}: +₹{p['pnl']:,.0f}"
                                for p in _open_pnls.values()
                            )
                            mtm_msg = (
                                f"🎯 MTM TARGET HIT — ALL POSITIONS CLOSED\n"
                                f"{'─'*30}\n"
                                f"Portfolio P&L: +₹{total_open_pnl:,.0f} "
                                f"({mtm_pct:.2f}%)\n"
                                f"Target was: {MTM_TARGET_PCT*100:.0f}% "
                                f"(₹{mtm_target_amt:,.0f})\n"
                                f"Positions closed:\n{pos_lines}\n"
                                f"{'─'*30}\n"
                                f"Capital: ₹{self._current_capital:,.0f}"
                            )
                            _req2.post(
                                f"https://api.telegram.org/bot"
                                f"{settings.telegram_bot_token}/sendMessage",
                                json={"chat_id": settings.telegram_chat_id,
                                      "text": mtm_msg},
                                timeout=5,
                            )
                        except Exception as e:
                            logger.debug(f"[MTM][Alert] {e}")

                        _open_pnls.clear()

                if changed:
                    sig_file.write_text(json.dumps(signals))

            except Exception as e:
                logger.error(f"[Monitor] {e}")
                await asyncio.sleep(5)

    async def _daily_reset_loop(self) -> None:
        while self._running:
            now = datetime.now(IST)
            if now.hour == 9 and now.minute == 15:
                await risk_manager.daily_reset()
                await self._build_watchlist()
                self._current_capital = await get_available_capital()
                logger.info(f"[Bot] Capital at open: ₹{self._current_capital:,.0f}")
                await alert_manager.send(
                    f"📅 Daily reset. Capital: ₹{self._current_capital:,.0f}", level="INFO")
            await asyncio.sleep(60)

    async def _weekend_walk_forward(self) -> None:
        while self._running:
            try:
                now = datetime.now(IST)
                if now.weekday() == 5 and now.hour == 10:
                    from backtesting.backtest_engine import backtest_engine
                    for sn in settings.strategies_list:
                        if sn == "iv_crush_spread": continue
                        try:
                            await backtest_engine.walk_forward(sn,"NIFTY",
                                {"adx_min":[20,25,30],"atr_sl_multiplier":[1.0,1.5,2.0]})
                        except Exception as e:
                            logger.warning(f"[WalkForward] {sn} failed: {e}")
            except Exception as e:
                logger.warning(f"[WalkForward] Loop error: {e}")
            await asyncio.sleep(3600)

    async def _morning_scan(self) -> None:
        movers = await market_data.get_top_movers(n=settings.top_momentum_stocks)
        top = ([s["symbol"] for s in movers.get("top_gainers",[])] +
               [s["symbol"] for s in movers.get("top_losers",[])])
        self._scan_symbols = list(set(self._scan_symbols + top))

    def _is_market_hours(self, now: dtime) -> bool:
        return SCAN_START <= now <= MARKET_CLOSE

    async def _build_watchlist(self) -> None:
        self._scan_symbols = [INDEX_SYMBOLS.get(i,i) for i in settings.indices_list]
        logger.info(f"[Bot] Watchlist: {self._scan_symbols}")

    async def _refresh_market_context(self) -> None:
        try: vix = await asyncio.wait_for(market_data.get_india_vix(), timeout=4.0)
        except: vix = {"vix":15,"regime":"NEUTRAL"}
        try: heatmap = await asyncio.wait_for(market_data.get_sector_heatmap(), timeout=4.0)
        except: heatmap = {}
        self._market_context.update({
            "vix":vix.get("vix",15),"vix_regime":vix.get("regime","NEUTRAL"),
            "sector_heatmap":heatmap,"is_expiry_day":self._is_expiry_day()})
        logger.info(f"[Bot] VIX={vix.get('vix',15):.1f} Regime={vix.get('regime','?')}")

    def _is_expiry_day(self) -> bool:
        return datetime.now(IST).weekday() == 3



    async def _fetch_tf(self, symbol: str, interval: str, days_back: int) -> "pd.DataFrame | None":
        """
        Fetch OHLCV candles for a given Angel One interval string.
        interval: ONE_DAY | ONE_HOUR | FIFTEEN_MINUTE | FIVE_MINUTE
        Results are cached per scan cycle to avoid duplicate API calls.
        """
        import pandas as pd
        from datetime import timedelta

        # ── Cache check ───────────────────────────────────────────────────
        cache_key = (symbol.upper(), interval)
        if cache_key in self._tf_cache:
            logger.debug(f"[TFCache] HIT {symbol} {interval}")
            return self._tf_cache[cache_key]

        try:
            broker = execution_engine._active_broker
            if not (broker and hasattr(broker, "_smart_api") and broker._smart_api):
                return None

            INDEX_TOKENS = {
                "NIFTY":     "26000",
                "BANKNIFTY": "26009",
                "FINNIFTY":  "26037",
                "MIDCPNIFTY":"26074",
                "SENSEX":    "1",
            }
            token = INDEX_TOKENS.get(symbol.upper())
            if not token:
                return None

            ist      = pytz.timezone("Asia/Kolkata")
            now      = datetime.now(ist)
            from_dt  = now - timedelta(days=days_back)
            from_str = from_dt.strftime("%Y-%m-%d %H:%M")
            to_str   = now.strftime("%Y-%m-%d %H:%M")

            loop = asyncio.get_event_loop()
            # Wrap in timeout so one slow call does not block the whole scan
            resp = await asyncio.wait_for(
                loop.run_in_executor(None, lambda: broker._smart_api.getCandleData({
                    "exchange":    "NSE",
                    "symboltoken": token,
                    "interval":    interval,
                    "fromdate":    from_str,
                    "todate":      to_str,
                })),
                timeout=8.0
            )

            if not (resp and resp.get("status") and resp.get("data")):
                self._tf_cache[cache_key] = None
                return None

            df = pd.DataFrame(resp["data"],
                              columns=["timestamp","open","high","low","close","volume"])
            df["close"] = pd.to_numeric(df["close"], errors="coerce")
            df["open"]  = pd.to_numeric(df["open"],  errors="coerce")
            df["high"]  = pd.to_numeric(df["high"],  errors="coerce")
            df["low"]   = pd.to_numeric(df["low"],   errors="coerce")
            df["volume"]= pd.to_numeric(df["volume"],errors="coerce").fillna(0)
            df = df.dropna(subset=["close"]).reset_index(drop=True)
            result = df if len(df) >= 10 else None
            self._tf_cache[cache_key] = result   # store in cache
            logger.debug(f"[TFCache] MISS→fetched {symbol} {interval} ({len(df) if result is not None else 0} bars)")
            return result

        except asyncio.TimeoutError:
            logger.warning(f"[TF] Timeout fetching {symbol} {interval} — skipping")
            self._tf_cache[cache_key] = None
            return None
        except Exception as e:
            logger.debug(f"[MTF] _fetch_tf {symbol} {interval}: {e}")
            self._tf_cache[cache_key] = None
            return None

    def _tf_bias(self, df: "pd.DataFrame") -> str:
        """
        Calculate trend bias for a single timeframe dataframe.
        Returns: 'BULLISH' | 'BEARISH' | 'NEUTRAL'
        """
        try:
            import pandas as pd
            c = df["close"]
            # EMA 9 / 21
            ema9  = c.ewm(span=9,  adjust=False).mean().iloc[-1]
            ema21 = c.ewm(span=21, adjust=False).mean().iloc[-1]
            # RSI 14
            delta = c.diff()
            gain  = delta.clip(lower=0).rolling(14).mean()
            loss  = (-delta.clip(upper=0)).rolling(14).mean()
            rs    = gain / loss.replace(0, 1e-9)
            rsi   = (100 - 100 / (1 + rs)).iloc[-1]
            # ADX (simplified — DX average)
            high  = df["high"].astype(float)
            low   = df["low"].astype(float)
            tr    = pd.concat([
                high - low,
                (high - c.shift()).abs(),
                (low  - c.shift()).abs()
            ], axis=1).max(axis=1)
            atr14 = tr.rolling(14).mean().iloc[-1]
            dm_p  = (high.diff()).clip(lower=0)
            dm_m  = (-low.diff()).clip(lower=0)
            di_p  = 100 * dm_p.rolling(14).mean().iloc[-1] / (atr14 or 1)
            di_m  = 100 * dm_m.rolling(14).mean().iloc[-1] / (atr14 or 1)
            adx   = abs(di_p - di_m) / ((di_p + di_m) or 1) * 100

            bullish_score = 0
            if ema9  > ema21: bullish_score += 1
            if rsi   > 55:    bullish_score += 1
            if di_p  > di_m:  bullish_score += 1

            bearish_score = 0
            if ema9  < ema21: bearish_score += 1
            if rsi   < 45:    bearish_score += 1
            if di_m  > di_p:  bearish_score += 1

            if   bullish_score >= 2: return "BULLISH"
            elif bearish_score >= 2: return "BEARISH"
            else:                    return "NEUTRAL"
        except Exception as e:
            logger.debug(f"[MTF] _tf_bias: {e}")
            return "NEUTRAL"

    async def _mtf_direction(self, symbol: str) -> dict:
        """
        Fetch 4 timeframes, compute bias on each, return majority direction.

        Returns:
            {
              "direction": "BULLISH" | "BEARISH" | "NEUTRAL",
              "score":     int  (positive=bullish, negative=bearish),
              "votes":     {"1D":..., "1H":..., "15m":..., "5m":...},
              "confidence": float  (0.0 – 1.0),
            }
        """
        TF_MAP = {
            "1D":  ("ONE_DAY",          90),   # 90 days of daily candles
            "1H":  ("ONE_HOUR",         30),   # 30 days of hourly candles
            "15m": ("FIFTEEN_MINUTE",    5),   # 5 days of 15-min candles
            "5m":  ("FIVE_MINUTE",       1),   # today's 5-min candles
        }

        votes = {}
        for label, (interval, days) in TF_MAP.items():
            df = await self._fetch_tf(symbol, interval, days)
            if df is not None and len(df) >= 10:
                votes[label] = self._tf_bias(df)
            else:
                votes[label] = "NEUTRAL"
            logger.info(f"[MTF] {symbol} {label:>3s}: {votes[label]}")

        bull = sum(1 for v in votes.values() if v == "BULLISH")
        bear = sum(1 for v in votes.values() if v == "BEARISH")
        score = bull - bear

        if   score >=  2: direction = "BULLISH"
        elif score <= -2: direction = "BEARISH"
        else:             direction = "NEUTRAL"

        confidence = max(bull, bear) / len(votes)
        logger.info(
            f"[MTF] {symbol} → {direction} "
            f"(bull={bull} bear={bear} conf={confidence:.0%})"
        )
        return {
            "direction":  direction,
            "score":      score,
            "votes":      votes,
            "confidence": confidence,
        }


    # ═══════════════════════════════════════════════════════════════════════
    # SMT / ICT ANALYSIS ENGINE
    # ═══════════════════════════════════════════════════════════════════════

    def _find_swing_points(self, df: "pd.DataFrame", lookback: int = 5) -> dict:
        """
        Identify swing highs and swing lows using a rolling window.
        A swing high = candle whose high is highest in [i-lookback : i+lookback].
        Returns lists of (index, price) tuples.
        """
        import pandas as pd
        highs, lows = [], []
        h = df["high"].astype(float).values
        l = df["low"].astype(float).values
        for i in range(lookback, len(df) - lookback):
            if h[i] == max(h[i-lookback:i+lookback+1]):
                highs.append((i, h[i]))
            if l[i] == min(l[i-lookback:i+lookback+1]):
                lows.append((i, l[i]))
        return {"highs": highs, "lows": lows}

    def _market_structure(self, df: "pd.DataFrame") -> dict:
        """
        Determine market structure:
        - HH + HL  → BULLISH trend
        - LH + LL  → BEARISH trend
        - BOS UP   → Break of Structure bullish (price closes above last swing high)
        - BOS DOWN → Break of Structure bearish
        - ChoCH    → Change of Character (first BOS against prevailing trend)

        Returns {"trend": str, "bos": str|None, "choch": bool, "bias": BULLISH|BEARISH|NEUTRAL}
        """
        try:
            swings = self._find_swing_points(df, lookback=3)
            sh = swings["highs"]   # [(idx, price), ...]
            sl = swings["lows"]

            if len(sh) < 2 or len(sl) < 2:
                return {"trend": "UNKNOWN", "bos": None, "choch": False, "bias": "NEUTRAL"}

            # Last two swing highs and lows
            prev_sh, last_sh = sh[-2][1], sh[-1][1]
            prev_sl, last_sl = sl[-2][1], sl[-1][1]

            hh = last_sh > prev_sh   # higher high
            hl = last_sl > prev_sl   # higher low
            lh = last_sh < prev_sh   # lower high
            ll = last_sl < prev_sl   # lower low

            if hh and hl:   trend = "UPTREND"
            elif lh and ll: trend = "DOWNTREND"
            elif hh and ll: trend = "EXPANSION"
            else:           trend = "RANGING"

            # Break of Structure — current close vs last swing high/low
            cur_close = float(df["close"].iloc[-1])
            bos = None
            if cur_close > last_sh: bos = "BOS_UP"
            if cur_close < last_sl: bos = "BOS_DOWN"

            # Change of Character — first BOS opposite to trend
            choch = False
            if trend == "DOWNTREND" and bos == "BOS_UP":   choch = True
            if trend == "UPTREND"   and bos == "BOS_DOWN": choch = True

            if trend in ("UPTREND",) or bos == "BOS_UP" or choch and bos == "BOS_UP":
                bias = "BULLISH"
            elif trend in ("DOWNTREND",) or bos == "BOS_DOWN":
                bias = "BEARISH"
            else:
                bias = "NEUTRAL"

            logger.info(
                f"[MS] trend={trend} bos={bos} choch={choch} "
                f"| HH={hh} HL={hl} LH={lh} LL={ll} → {bias}"
            )
            return {"trend": trend, "bos": bos, "choch": choch, "bias": bias}

        except Exception as e:
            logger.debug(f"[MS] error: {e}")
            return {"trend": "UNKNOWN", "bos": None, "choch": False, "bias": "NEUTRAL"}

    def _find_order_blocks(self, df: "pd.DataFrame") -> dict:
        """
        Order Blocks:
        - Bullish OB: last BEARISH candle before a significant up-move (3%+ move up)
        - Bearish OB: last BULLISH candle before a significant down-move

        Returns whether current price is AT an OB zone (within 0.5% of OB).
        {"bullish_ob": price|None, "bearish_ob": price|None,
         "at_bullish_ob": bool, "at_bearish_ob": bool, "bias": str}
        """
        try:
            o = df["open"].astype(float).values
            c = df["close"].astype(float).values
            h = df["high"].astype(float).values
            l = df["low"].astype(float).values
            cur = c[-1]

            bullish_ob = None
            bearish_ob = None
            MOVE_THRESHOLD = 0.015   # 1.5% move to qualify

            for i in range(3, len(df) - 1):
                # Bullish OB: bearish candle followed by strong bullish move
                if c[i] < o[i]:   # bearish candle
                    future_move = (max(c[i+1:min(i+6, len(df))]) - c[i]) / c[i]
                    if future_move >= MOVE_THRESHOLD:
                        bullish_ob = (l[i], h[i])   # zone = (low, high) of that candle

                # Bearish OB: bullish candle followed by strong bearish move
                if c[i] > o[i]:   # bullish candle
                    future_move = (c[i] - min(c[i+1:min(i+6, len(df))])) / c[i]
                    if future_move >= MOVE_THRESHOLD:
                        bearish_ob = (l[i], h[i])

            PROXIMITY = 0.005   # within 0.5% = "at the OB"
            at_bull = (bullish_ob is not None
                       and bullish_ob[0] * (1 - PROXIMITY) <= cur <= bullish_ob[1] * (1 + PROXIMITY))
            at_bear = (bearish_ob is not None
                       and bearish_ob[0] * (1 - PROXIMITY) <= cur <= bearish_ob[1] * (1 + PROXIMITY))

            bias = "NEUTRAL"
            if at_bull: bias = "BULLISH"
            if at_bear: bias = "BEARISH"

            logger.info(
                f"[OB] bullish_ob={bullish_ob} bearish_ob={bearish_ob} "
                f"at_bull={at_bull} at_bear={at_bear} → {bias}"
            )
            return {
                "bullish_ob": bullish_ob, "bearish_ob": bearish_ob,
                "at_bullish_ob": at_bull, "at_bearish_ob": at_bear,
                "bias": bias,
            }
        except Exception as e:
            logger.debug(f"[OB] error: {e}")
            return {"bullish_ob": None, "bearish_ob": None,
                    "at_bullish_ob": False, "at_bearish_ob": False, "bias": "NEUTRAL"}

    def _find_fvg(self, df: "pd.DataFrame") -> dict:
        """
        Fair Value Gaps (FVG / Imbalance):
        - Bullish FVG: candle[i-2].high < candle[i].low  (gap between them)
        - Bearish FVG: candle[i-2].low  > candle[i].high

        Check if current price is inside a recent FVG (likely to fill).
        {"bullish_fvg": (low, high)|None, "bearish_fvg": (low, high)|None,
         "in_bullish_fvg": bool, "in_bearish_fvg": bool, "bias": str}
        """
        try:
            h = df["high"].astype(float).values
            l = df["low"].astype(float).values
            c = df["close"].astype(float).values
            cur = c[-1]

            bull_fvg = None
            bear_fvg = None

            # Scan last 20 candles for FVGs
            for i in range(2, min(22, len(df))):
                idx = len(df) - i
                if idx < 2: continue
                # Bullish FVG
                if h[idx-2] < l[idx]:
                    bull_fvg = (h[idx-2], l[idx])
                # Bearish FVG
                if l[idx-2] > h[idx]:
                    bear_fvg = (h[idx], l[idx-2])

            in_bull = bull_fvg is not None and bull_fvg[0] <= cur <= bull_fvg[1]
            in_bear = bear_fvg is not None and bear_fvg[0] <= cur <= bear_fvg[1]

            bias = "NEUTRAL"
            if in_bull: bias = "BULLISH"
            if in_bear: bias = "BEARISH"

            logger.info(
                f"[FVG] bull={bull_fvg} bear={bear_fvg} "
                f"in_bull={in_bull} in_bear={in_bear} → {bias}"
            )
            return {
                "bullish_fvg": bull_fvg, "bearish_fvg": bear_fvg,
                "in_bullish_fvg": in_bull, "in_bearish_fvg": in_bear,
                "bias": bias,
            }
        except Exception as e:
            logger.debug(f"[FVG] error: {e}")
            return {"bullish_fvg": None, "bearish_fvg": None,
                    "in_bullish_fvg": False, "in_bearish_fvg": False, "bias": "NEUTRAL"}

    def _liquidity_sweep(self, df: "pd.DataFrame") -> dict:
        """
        Liquidity Sweep detection:
        - Buyside sweep: price wicks above a recent equal high then closes below → BEARISH
        - Sellside sweep: price wicks below a recent equal low then closes above → BULLISH

        Equal levels = within 0.1% of each other (institutional stop clusters).
        {"sweep": BULLISH|BEARISH|NONE, "level": float|None}
        """
        try:
            h = df["high"].astype(float)
            l = df["low"].astype(float)
            c = df["close"].astype(float)
            EQ_THRESHOLD = 0.001   # 0.1% = "equal" level

            # Look for equal highs in last 20 candles (buyside liquidity)
            recent_highs = h.iloc[-20:-1].values
            cur_h = h.iloc[-1]
            cur_c = c.iloc[-1]

            buyside_swept = False
            sellside_swept = False
            sweep_level = None

            for prev_h in recent_highs:
                # Price spiked above equal high but closed below it
                if (cur_h > prev_h * (1 + EQ_THRESHOLD)
                        and cur_c < prev_h):
                    buyside_swept = True
                    sweep_level = prev_h
                    break

            # Look for equal lows (sellside liquidity)
            recent_lows = l.iloc[-20:-1].values
            cur_l = l.iloc[-1]
            for prev_l in recent_lows:
                if (cur_l < prev_l * (1 - EQ_THRESHOLD)
                        and cur_c > prev_l):
                    sellside_swept = True
                    sweep_level = prev_l
                    break

            if buyside_swept:
                result = {"sweep": "BEARISH", "level": sweep_level}
            elif sellside_swept:
                result = {"sweep": "BULLISH", "level": sweep_level}
            else:
                result = {"sweep": "NONE", "level": None}

            if result["sweep"] != "NONE":
                logger.info(
                    f"[Liquidity] {result['sweep']} sweep at ₹{result['level']:.0f}"
                )
            return result

        except Exception as e:
            logger.debug(f"[Liquidity] error: {e}")
            return {"sweep": "NONE", "level": None}

    async def _smt_divergence(self, symbol: str) -> dict:
        """
        SMT (Smart Money Technique) Divergence:
        Compare correlated indices. If NIFTY makes new high but BANKNIFTY does NOT
        (or vice versa), smart money is distributing — expect a reversal.

        For Indian markets: NIFTY ↔ BANKNIFTY ↔ FINNIFTY are highly correlated.

        Returns {"divergence": BULLISH|BEARISH|NONE, "detail": str}
        """
        try:
            PAIRS = {
                "BANKNIFTY": "NIFTY",
                "NIFTY":     "BANKNIFTY",
                "FINNIFTY":  "NIFTY",
            }
            peer = PAIRS.get(symbol.upper())
            if not peer:
                return {"divergence": "NONE", "detail": "no peer"}

            # Fetch 5-min data for both
            df_sym  = await self._fetch_tf(symbol, "FIVE_MINUTE", 1)
            df_peer = await self._fetch_tf(peer,   "FIVE_MINUTE", 1)

            if df_sym is None or df_peer is None or len(df_sym) < 5 or len(df_peer) < 5:
                return {"divergence": "NONE", "detail": "insufficient data"}

            # Last 10 candles
            sym_highs  = df_sym["high"].astype(float).tail(10)
            sym_lows   = df_sym["low"].astype(float).tail(10)
            peer_highs = df_peer["high"].astype(float).tail(10)
            peer_lows  = df_peer["low"].astype(float).tail(10)

            sym_new_high  = sym_highs.iloc[-1]  == sym_highs.max()
            sym_new_low   = sym_lows.iloc[-1]   == sym_lows.min()
            peer_new_high = peer_highs.iloc[-1] == peer_highs.max()
            peer_new_low  = peer_lows.iloc[-1]  == peer_lows.min()

            # Bearish divergence: symbol makes new high but peer does NOT
            if sym_new_high and not peer_new_high:
                detail = f"{symbol} new high but {peer} fails → BEARISH SMT"
                logger.info(f"[SMT] {detail}")
                return {"divergence": "BEARISH", "detail": detail}

            # Bullish divergence: symbol makes new low but peer does NOT
            if sym_new_low and not peer_new_low:
                detail = f"{symbol} new low but {peer} holds → BULLISH SMT"
                logger.info(f"[SMT] {detail}")
                return {"divergence": "BULLISH", "detail": detail}

            # Both aligned
            if sym_new_high and peer_new_high:
                return {"divergence": "NONE", "detail": "both making highs — aligned BULLISH"}
            if sym_new_low and peer_new_low:
                return {"divergence": "NONE", "detail": "both making lows — aligned BEARISH"}

            return {"divergence": "NONE", "detail": "no divergence detected"}

        except Exception as e:
            logger.debug(f"[SMT] error: {e}")
            return {"divergence": "NONE", "detail": str(e)}

    async def _ict_analysis(self, symbol: str) -> dict:
        """
        Full ICT/SMT analysis engine. Combines:
          1. SMT Divergence        (between correlated indices)
          2. Market Structure      (HH/HL, BOS, ChoCH)
          3. Order Blocks          (institutional supply/demand zones)
          4. Fair Value Gaps       (imbalance zones)
          5. Liquidity Sweeps      (stop hunts)

        Scores each component and returns a combined ICT bias.

        Returns:
          {"bias": BULLISH|BEARISH|NEUTRAL, "score": int,
           "confidence": float, "components": dict}
        """
        # Fetch 5-min and 15-min charts for ICT analysis
        df5  = await self._fetch_tf(symbol, "FIVE_MINUTE",    1)
        df15 = await self._fetch_tf(symbol, "FIFTEEN_MINUTE", 3)

        if df5 is None or len(df5) < 15:
            return {"bias": "NEUTRAL", "score": 0,
                    "confidence": 0.0, "components": {}}

        df = df5   # primary: 5-min

        # Run all ICT components
        smt  = await self._smt_divergence(symbol)
        ms   = self._market_structure(df15 if df15 is not None and len(df15) > 10 else df)
        ob   = self._find_order_blocks(df)
        fvg  = self._find_fvg(df)
        liq  = self._liquidity_sweep(df)

        # ── Scoring: +1 bullish, -1 bearish, 0 neutral ────────────────────
        bull_score = 0
        bear_score = 0

        # Market Structure (weight: 2 — most important)
        if ms["bias"] == "BULLISH":   bull_score += 2
        elif ms["bias"] == "BEARISH": bear_score += 2

        # BOS adds extra weight
        if ms.get("bos") == "BOS_UP":   bull_score += 1
        if ms.get("bos") == "BOS_DOWN": bear_score += 1

        # ChoCH is a strong reversal signal
        if ms.get("choch"):
            if ms["bias"] == "BULLISH": bull_score += 2
            else:                        bear_score += 2

        # Order Blocks (weight: 2)
        if ob["at_bullish_ob"]: bull_score += 2
        if ob["at_bearish_ob"]: bear_score += 2

        # Fair Value Gaps (weight: 1)
        if fvg["in_bullish_fvg"]: bull_score += 1
        if fvg["in_bearish_fvg"]: bear_score += 1

        # Liquidity Sweep (weight: 2 — strong reversal signal)
        if liq["sweep"] == "BULLISH": bull_score += 2
        if liq["sweep"] == "BEARISH": bear_score += 2

        # SMT Divergence (weight: 3 — strongest signal)
        if smt["divergence"] == "BULLISH": bull_score += 3
        if smt["divergence"] == "BEARISH": bear_score += 3

        net = bull_score - bear_score
        max_possible = 13  # 2+1+2+2+2+1+3 = max one-sided

        if   net >=  3: bias = "BULLISH"
        elif net <= -3: bias = "BEARISH"
        else:           bias = "NEUTRAL"

        confidence = abs(net) / max_possible

        components = {
            "smt":  smt["divergence"],
            "ms":   ms["bias"],
            "bos":  ms.get("bos"),
            "choch":ms.get("choch"),
            "ob":   ob["bias"],
            "fvg":  fvg["bias"],
            "liq":  liq["sweep"],
        }

        logger.info(
            f"[ICT] {symbol} | SMT={smt['divergence']} MS={ms['bias']} "
            f"BOS={ms.get('bos')} ChoCH={ms.get('choch')} "
            f"OB={ob['bias']} FVG={fvg['bias']} Liq={liq['sweep']} "
            f"→ {bias} (bull={bull_score} bear={bear_score} conf={confidence:.0%})"
        )
        return {
            "bias":       bias,
            "score":      net,
            "confidence": round(confidence, 2),
            "components": components,
        }

    def _detect_candle_patterns(self, df: "pd.DataFrame") -> dict:
        """
        Detect bullish/bearish candlestick patterns on last 3 candles.
        Returns {"pattern": str, "bias": BULLISH|BEARISH|NEUTRAL, "strength": 1-3}
        """
        try:
            import pandas as pd
            if len(df) < 3:
                return {"pattern": "NONE", "bias": "NEUTRAL", "strength": 0}
            o = df["open"].astype(float)
            h = df["high"].astype(float)
            l = df["low"].astype(float)
            c = df["close"].astype(float)
            o1,o2,o3 = o.iloc[-3],o.iloc[-2],o.iloc[-1]
            h1,h2,h3 = h.iloc[-3],h.iloc[-2],h.iloc[-1]
            l1,l2,l3 = l.iloc[-3],l.iloc[-2],l.iloc[-1]
            c1,c2,c3 = c.iloc[-3],c.iloc[-2],c.iloc[-1]
            body2 = abs(c2-o2); body3 = abs(c3-o3)
            range2 = (h2-l2) or 0.01; range3 = (h3-l3) or 0.01
            avg_body = abs(c-o).rolling(10).mean().iloc[-1] or 1
            upper_wick3 = h3 - max(o3,c3)
            lower_wick3 = min(o3,c3) - l3
            results = []
            if body3 < 0.10*range3:
                results.append(("DOJI","NEUTRAL",1))
            if lower_wick3>2*body3 and upper_wick3<body3 and c3>o3:
                results.append(("HAMMER","BULLISH",2))
            if upper_wick3>2*body3 and lower_wick3<body3 and c3<o3:
                results.append(("SHOOTING_STAR","BEARISH",2))
            if c3>o3 and body3>0.85*range3 and body3>1.5*avg_body:
                results.append(("BULL_MARUBOZU","BULLISH",3))
            if c3<o3 and body3>0.85*range3 and body3>1.5*avg_body:
                results.append(("BEAR_MARUBOZU","BEARISH",3))
            if c2<o2 and c3>o3 and o3<=c2 and c3>=o2 and body3>body2:
                results.append(("BULL_ENGULFING","BULLISH",3))
            if c2>o2 and c3<o3 and o3>=c2 and c3<=o2 and body3>body2:
                results.append(("BEAR_ENGULFING","BEARISH",3))
            body1 = abs(c1-o1)
            if c1<o1 and body2<0.3*body1 and c3>o3 and c3>(o1+c1)/2:
                results.append(("MORNING_STAR","BULLISH",3))
            if c1>o1 and body2<0.3*body1 and c3<o3 and c3<(o1+c1)/2:
                results.append(("EVENING_STAR","BEARISH",3))
            if c3>o3>c2>o2>c1>o1 and body3>0.6*range3 and body2>0.6*range2:
                results.append(("THREE_WHITE_SOLDIERS","BULLISH",3))
            if c3<o3<c2<o2<c1<o1 and body3>0.6*range3 and body2>0.6*range2:
                results.append(("THREE_BLACK_CROWS","BEARISH",3))
            if not results:
                return {"pattern":"NONE","bias":"NEUTRAL","strength":0}
            results.sort(key=lambda x:x[2],reverse=True)
            best = results[0]
            logger.info(f"[Candle] {best[0]} → {best[1]} (strength={best[2]})")
            return {"pattern":best[0],"bias":best[1],"strength":best[2]}
        except Exception as e:
            logger.debug(f"[Candle] {e}")
            return {"pattern":"ERROR","bias":"NEUTRAL","strength":0}

    def _volume_analysis(self, df: "pd.DataFrame") -> dict:
        """
        Volume confirmation analysis.
        Returns {"bias": str, "spike": bool, "ratio": float, "trend": str}
        """
        try:
            if "volume" not in df.columns or len(df) < 10:
                return {"bias":"NEUTRAL","spike":False,"ratio":1.0,"trend":"FLAT"}
            vol = df["volume"].astype(float)
            c   = df["close"].astype(float)
            o   = df["open"].astype(float)
            avg_vol = vol.rolling(20).mean().iloc[-1] or 1
            cur_vol = vol.iloc[-1]
            ratio   = cur_vol / avg_vol
            spike   = ratio >= 1.5
            vol_trend = "RISING" if vol.iloc[-1] > vol.iloc[-5] else "FALLING"
            last_green = c.iloc[-1] > o.iloc[-1]
            last_red   = c.iloc[-1] < o.iloc[-1]
            up_vol   = vol[c>o].tail(5).mean() or 0
            down_vol = vol[c<o].tail(5).mean() or 1
            if spike and last_green and up_vol > down_vol:    bias = "BULLISH"
            elif spike and last_red and down_vol > up_vol:    bias = "BEARISH"
            elif not spike and vol_trend == "FALLING":        bias = "NEUTRAL"
            elif up_vol > down_vol * 1.2:                     bias = "BULLISH"
            elif down_vol > up_vol * 1.2:                     bias = "BEARISH"
            else:                                             bias = "NEUTRAL"
            logger.info(
                f"[Volume] bias={bias} spike={spike} ratio={ratio:.1f}x trend={vol_trend}"
            )
            return {"bias":bias,"spike":spike,"ratio":round(ratio,2),"trend":vol_trend}
        except Exception as e:
            logger.debug(f"[Volume] {e}")
            return {"bias":"NEUTRAL","spike":False,"ratio":1.0,"trend":"FLAT"}

    async def _find_valid_strike(
        self,
        original_symbol: str,
        broker,
        tokens: dict,
        premium_min: float = 600.0,
        premium_max: float = 1200.0,
    ) -> dict | None:
        """
        Given a stale signal symbol (e.g. BANKNIFTY26MAY2655400PE), search nearby
        strikes for one whose live LTP falls in [premium_min, premium_max].

        Strategy:
          1. Parse underlying, expiry tag, option_type from the original symbol.
          2. Get the current index spot price to find ATM strike.
          3. Check strikes from ATM outward (ITM first for PE, OTM for CE)
             in steps of the underlying's tick (100 for BANKNIFTY, 50 for NIFTY).
          4. Return the first strike whose LTP is within the premium window,
             preferring the closest to mid-range (₹900).

        Returns: {"symbol": str, "ltp": float} or None if nothing found.
        """
        import re as _re
        import asyncio as _asyncio

        # ── Step 1: parse original symbol ────────────────────────────────
        m = _re.match(r"([A-Z]+)(\d{2}[A-Z]{3}\d{2})(\d+)(CE|PE)", original_symbol)
        if not m:
            logger.debug(f"[StrikeFinder] Cannot parse: {original_symbol}")
            return None

        underlying  = m.group(1)          # e.g. BANKNIFTY
        expiry_tag  = m.group(2)          # e.g. 26MAY26
        option_type = m.group(4)          # CE or PE

        STRIKE_STEPS = {"NIFTY": 50, "BANKNIFTY": 100,
                        "FINNIFTY": 50, "MIDCPNIFTY": 100,
                        "SENSEX": 100, "NIFTYNXT50": 50}
        step = STRIKE_STEPS.get(underlying, 100)

        # ── Step 2: get spot price ────────────────────────────────────────
        SPOT_TOKENS = {"NIFTY": "26000", "BANKNIFTY": "26009",
                       "FINNIFTY": "26037", "SENSEX": "1"}
        spot_token = SPOT_TOKENS.get(underlying)
        spot_price = 0.0
        try:
            if spot_token and broker and hasattr(broker, "_smart_api") and broker._smart_api:
                loop = _asyncio.get_event_loop()
                spot_resp = await loop.run_in_executor(
                    None,
                    lambda: broker._smart_api.ltpData("NSE", underlying, spot_token)
                )
                if spot_resp and spot_resp.get("status") and spot_resp.get("data"):
                    spot_price = float(spot_resp["data"].get("ltp", 0) or 0)
        except Exception as e:
            logger.debug(f"[StrikeFinder] Spot fetch failed: {e}")

        if spot_price <= 0:
            logger.warning(f"[StrikeFinder] Could not get spot for {underlying}")
            return None

        atm = round(spot_price / step) * step
        logger.info(f"[StrikeFinder] {underlying} spot=₹{spot_price:.0f} ATM={atm} type={option_type}")

        # ── Step 3: build candidate strikes ──────────────────────────────
        # For PE: go from ATM upward (ITM) then downward (OTM)
        # For CE: go from ATM downward (ITM) then upward (OTM)
        offsets = []
        for i in range(0, 15):          # check up to 14 strikes each side
            offsets.append(i * step)
            if i > 0:
                offsets.append(-i * step)

        if option_type == "PE":
            # ITM PE = strike > spot; OTM PE = strike < spot
            candidates = sorted(set(atm + o for o in offsets), reverse=True)
        else:
            # ITM CE = strike < spot; OTM CE = strike > spot
            candidates = sorted(set(atm + o for o in offsets))

        # ── Step 4: check each candidate LTP ─────────────────────────────
        best_match = None
        best_dist  = float("inf")
        target_mid = (premium_min + premium_max) / 2   # ₹900

        for strike in candidates:
            sym = f"{underlying}{expiry_tag}{int(strike)}{option_type}"
            tok = tokens.get(sym)
            if not tok:
                continue
            try:
                loop = _asyncio.get_event_loop()
                resp = await loop.run_in_executor(
                    None,
                    lambda t=tok, s=sym: broker._smart_api.ltpData("NFO", s, t)
                )
                if not (resp and resp.get("status") and resp.get("data")):
                    continue
                ltp = float(resp["data"].get("ltp", 0) or 0)
                logger.debug(f"[StrikeFinder] {sym} LTP=₹{ltp:.0f}")
                if premium_min <= ltp <= premium_max:
                    dist = abs(ltp - target_mid)
                    if dist < best_dist:
                        best_dist  = dist
                        best_match = {"symbol": sym, "ltp": round(ltp)}
                        # Once we have something close to mid-range, stop searching
                        if dist < 100:
                            break
            except Exception as e:
                logger.debug(f"[StrikeFinder] {sym}: {e}")
                continue

        if best_match:
            logger.info(
                f"[StrikeFinder] Best strike: {best_match['symbol']} "
                f"@ ₹{best_match['ltp']}"
            )
        else:
            logger.warning(
                f"[StrikeFinder] No strike found for {underlying}{expiry_tag}{option_type} "
                f"in ₹{premium_min:.0f}–₹{premium_max:.0f} range"
            )
        return best_match

    def _get_lot_size(self, symbol: str) -> int:
        return {"NIFTY":65,"BANKNIFTY":30,"FINNIFTY":60,
                "MIDCPNIFTY":120,"SENSEX":20,"NIFTYNXT50":25}.get(symbol.upper(), 65)

    async def _save_trade(self, signal, lot_info, result) -> None:
        from data.models import Trade, TradeStatus, get_session
        async with get_session() as session:
            trade = Trade(
                symbol=signal.symbol, side=signal.action,
                quantity=lot_info["quantity"], lots=lot_info["lots"],
                entry_price=signal.entry_price, sl_price=signal.sl_price,
                target_price=signal.target_price, status=TradeStatus.OPEN,
                strategy_name=signal.strategy_name,
                entry_reason=", ".join(signal.reasons),
                broker_order_id=str(result.get("order_id","")),
                broker=settings.primary_broker,
                vix_at_entry=self._market_context.get("vix",0),
                is_paper=(settings.env=="paper"),
            )
            session.add(trade); await session.commit()

    async def stop(self) -> None:
        self._running = False
        await market_data.stop()
        await alert_manager.send("🛑 Sentinel-X shutting down.", level="WARNING")
        logger.info("[Bot] Shutdown complete.")


async def main():
    import os; os.makedirs("logs", exist_ok=True)
    logger.add("logs/sentinel_{time:YYYY-MM-DD}.log",
        rotation="1 day", retention="30 days",
        level=settings.log_level,
        format="{time:YYYY-MM-DD HH:mm:ss} | {level} | {message}",
        enqueue=True)
    bot = SentinelX()
    import uvicorn
    from core.webhook_server import app as webhook_app
    ws = uvicorn.Server(uvicorn.Config(webhook_app,
        host=settings.webhook_host, port=settings.webhook_port, log_level="warning"))
    def _exit(*a): asyncio.create_task(bot.stop())
    os_signal.signal(os_signal.SIGINT, _exit)
    os_signal.signal(os_signal.SIGTERM, _exit)
    await asyncio.gather(bot.start(), ws.serve())


if __name__ == "__main__":
    asyncio.run(main())
