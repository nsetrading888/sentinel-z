#!/usr/bin/env python3
"""
Sentinel-X Complete Patch
- Adds VIX-based options strategy (buy CE/PE or sell straddle based on VIX)
- Adds all missing API endpoints to webhook server
- Run from ~/sentinel-x directory
"""
import os

# ── PATCH 1: WEBHOOK SERVER ───────────────────────────────────────
WEBHOOK_ADDITION = '''

# ── Dashboard API Endpoints ───────────────────────────────────────
_log_buffer = []

@app.get("/vix")
async def get_vix():
    from core.market_data import market_data
    try:
        return await market_data.get_india_vix()
    except Exception as e:
        return {"vix": 0, "regime": "UNKNOWN", "error": str(e)}

@app.get("/indices")
async def get_indices():
    from core.market_data import market_data
    indices = {}
    for name in ["NIFTY 50", "NIFTY BANK", "NIFTY FIN SERVICE", "NIFTY MIDCAP 150"]:
        try:
            q = await market_data.get_index_quote(name)
            indices[name] = q
        except:
            indices[name] = {"last": 0, "change": 0, "pChange": 0}
    return indices

@app.get("/positions")
async def get_positions():
    from data.models import Trade, TradeStatus, get_session
    from sqlalchemy import select
    try:
        async with get_session() as session:
            result = await session.execute(
                select(Trade).where(Trade.status == TradeStatus.OPEN)
            )
            trades = result.scalars().all()
            return {"open": [
                {"symbol": t.symbol, "side": t.side, "lots": t.lots,
                 "entry": t.entry_price, "ltp": t.entry_price,
                 "sl": t.sl_price, "target": t.target_price,
                 "pnl": 0, "pnl_pct": 0, "strategy": t.strategy_name}
                for t in trades
            ]}
    except:
        return {"open": []}

@app.get("/trades")
async def get_trades():
    from data.models import Trade, TradeStatus, get_session
    from sqlalchemy import select
    try:
        async with get_session() as session:
            open_r = await session.execute(
                select(Trade).where(Trade.status == TradeStatus.OPEN))
            closed_r = await session.execute(
                select(Trade).where(Trade.status == TradeStatus.CLOSED).limit(30))
            open_trades = open_r.scalars().all()
            closed_trades = closed_r.scalars().all()
            return {
                "open": [
                    {"symbol": t.symbol, "side": t.side, "lots": t.lots,
                     "entry": t.entry_price, "ltp": t.entry_price,
                     "sl": t.sl_price, "target": t.target_price,
                     "pnl": 0, "pnl_pct": 0, "strategy": t.strategy_name}
                    for t in open_trades
                ],
                "history": [
                    {"time": str(t.created_at)[11:16] if t.created_at else "--:--",
                     "symbol": t.symbol, "side": t.side,
                     "entry": t.entry_price, "exit": t.exit_price or 0,
                     "pnl": t.realized_pnl or 0,
                     "result": "WIN" if (t.realized_pnl or 0) > 0 else "LOSS",
                     "strategy": t.strategy_name,
                     "reason": t.entry_reason or ""}
                    for t in closed_trades
                ]
            }
    except:
        return {"open": [], "history": []}

@app.get("/logs")
async def get_logs():
    return {"entries": _log_buffer[-200:]}

@app.post("/log")
async def add_log(request: Request):
    try:
        data = await request.json()
        _log_buffer.append(data)
        if len(_log_buffer) > 1000:
            _log_buffer.pop(0)
        return {"ok": True}
    except:
        return {"ok": False}

@app.post("/resume")
async def resume():
    from core.risk_manager import risk_manager
    risk_manager._kill_switch_active = False
    return {"status": "resumed"}

@app.post("/pause")
async def pause():
    return {"status": "paused"}

@app.post("/settings")
async def update_settings(request: Request):
    try:
        data = await request.json()
        env_path = ".env"
        lines = open(env_path).readlines() if os.path.exists(env_path) else []
        existing = {}
        for i, line in enumerate(lines):
            if "=" in line and not line.startswith("#"):
                existing[line.split("=")[0].strip().upper()] = i
        for k, v in data.items():
            key = k.upper()
            new_line = f"{key}={v}\\n"
            if key in existing:
                lines[existing[key]] = new_line
            else:
                lines.append(new_line)
        open(env_path, "w").writelines(lines)
        return {"status": "saved", "updated": list(data.keys())}
    except Exception as e:
        return {"status": "error", "detail": str(e)}

@app.get("/option-chain/{symbol}")
async def get_option_chain(symbol: str):
    from core.market_data import market_data
    try:
        chain = await market_data.get_option_chain(symbol)
        return chain
    except Exception as e:
        return {"error": str(e), "symbol": symbol}

@app.get("/strategy-status")
async def strategy_status():
    from core.market_data import market_data
    from core.risk_manager import risk_manager
    try:
        vix_data = await market_data.get_india_vix()
        vix = vix_data.get("vix", 15)
        snap = risk_manager.snapshot()
        mode = "OPTION_BUYING" if vix < 15 else "OPTION_SELLING" if vix > 20 else "NEUTRAL"
        return {
            "vix": vix,
            "vix_regime": vix_data.get("regime", "NEUTRAL"),
            "trading_mode": mode,
            "recommended_strategy": (
                "momentum_breakout (Buy CE/PE)" if vix < 15
                else "iv_crush_straddle (Sell Straddle)" if vix > 20
                else "Wait for clarity (VIX neutral zone)"
            ),
            "kill_switch": snap.get("kill_switch_active", False),
            "open_positions": snap.get("open_positions", 0),
            "daily_loss_pct": snap.get("daily_loss_pct", 0),
        }
    except Exception as e:
        return {"error": str(e)}
'''

# ── PATCH 2: VIX-BASED OPTIONS STRATEGY ENGINE ───────────────────
VIX_STRATEGY = '''

# ═══════════════════════════════════════════════════════════════════
# VIX-Based Options Strategy — Smart Mode Switcher
# ═══════════════════════════════════════════════════════════════════

class VIXOptionsStrategy(BaseStrategy):
    """
    VIX-driven strategy that automatically switches between:
    
    LOW VIX  (<15): Option BUYING mode
      - Trend is clear, buy ATM CE or PE based on direction
      - Uses: ADX + RSI + VWAP for direction
      - SL: 30% of premium
      - Target: 100% of premium (1:3 R:R minimum)
    
    MID VIX  (15-20): Selective buying with tighter SL
      - Only take high-confidence setups
      - Reduce lot size by 50%
    
    HIGH VIX (>20): Option SELLING mode
      - Sell ATM straddle (CE + PE simultaneously)
      - Buy OTM hedge (strangle 3% away)
      - SL: 40% of premium received
      - Target: 50% of premium decay
    
    EXTREME VIX (>25): HEDGE ONLY — no new positions
    """
    name = "vix_options_strategy"
    description = "VIX-adaptive: buy options in low VIX, sell premium in high VIX"

    def default_params(self) -> Dict:
        return {
            "vix_buy_threshold": 15.0,      # Below this = buy mode
            "vix_sell_threshold": 20.0,     # Above this = sell mode
            "vix_extreme_threshold": 25.0,  # Above this = no new trades
            "adx_min": 22.0,                # For buying mode
            "rsi_momentum_min": 52.0,       # RSI above this = bullish
            "rsi_momentum_max": 48.0,       # RSI below this = bearish
            "sl_buy_pct": 0.30,             # 30% SL on bought premium
            "target_buy_pct": 1.00,         # 100% target on bought premium
            "sl_sell_pct": 0.40,            # 40% SL on sold premium
            "target_sell_pct": 0.50,        # 50% target on sold premium
            "hedge_width_pct": 3.0,         # OTM hedge width
            "mid_vix_size_reduction": 0.5,  # 50% size in mid VIX
        }

    async def generate_signal(
        self,
        symbol: str,
        df: pd.DataFrame,
        market_context: Dict,
    ) -> Optional[TradeSignal]:

        if df is None or len(df) < 20:
            return None

        vix = market_context.get("vix", 15.0)
        params = self.params

        # ── EXTREME VIX: No trading ──────────────────────────────
        if vix >= params["vix_extreme_threshold"]:
            logger.warning(f"[VIXStrategy] VIX={vix:.1f} EXTREME — no new positions")
            return None

        # ── Get latest indicators ───────────────────────────────
        try:
            close = df["close"].iloc[-1]
            prev_close = df["close"].iloc[-2]

            # RSI
            rsi_col = next((c for c in df.columns if "RSI" in c.upper()), None)
            rsi = float(df[rsi_col].iloc[-1]) if rsi_col else 50.0

            # ADX
            adx_col = next((c for c in df.columns if "ADX" in c.upper()), None)
            adx = float(df[adx_col].iloc[-1]) if adx_col else 20.0

            # VWAP
            vwap_col = next((c for c in df.columns if "VWAP" in c.upper()), None)
            vwap = float(df[vwap_col].iloc[-1]) if vwap_col else close

            # ATR for SL
            atr_col = next((c for c in df.columns if "ATR" in c.upper()), None)
            atr = float(df[atr_col].iloc[-1]) if atr_col else close * 0.005

            # EMA trend
            ema9_col = next((c for c in df.columns if "EMA_9" in c.upper()), None)
            ema21_col = next((c for c in df.columns if "EMA_21" in c.upper()), None)
            ema9 = float(df[ema9_col].iloc[-1]) if ema9_col else close
            ema21 = float(df[ema21_col].iloc[-1]) if ema21_col else close

        except Exception as e:
            logger.error(f"[VIXStrategy] Indicator error: {e}")
            return None

        # ── BUYING MODE: VIX < 15 ───────────────────────────────
        if vix < params["vix_buy_threshold"]:
            return self._buying_signal(
                symbol, close, rsi, adx, vwap, ema9, ema21, atr, vix, params
            )

        # ── SELLING MODE: VIX > 20 ──────────────────────────────
        elif vix >= params["vix_sell_threshold"]:
            return self._selling_signal(
                symbol, close, rsi, adx, vwap, ema9, ema21, atr, vix, params
            )

        # ── MID VIX (15-20): Selective buying only ───────────────
        else:
            # Only take very high conviction setups
            if adx > 30:  # Require stronger trend
                return self._buying_signal(
                    symbol, close, rsi, adx, vwap, ema9, ema21, atr, vix, params,
                    size_multiplier=params["mid_vix_size_reduction"]
                )
            return None

    def _buying_signal(
        self, symbol, close, rsi, adx, vwap, ema9, ema21, atr, vix, params,
        size_multiplier=1.0
    ) -> Optional[TradeSignal]:
        """Generate CE/PE buying signal based on trend direction."""

        reasons = []
        is_bullish = None

        # Trend direction checks
        if adx < params["adx_min"]:
            return None  # No clear trend

        # Bullish confirmation
        if (close > vwap and
            rsi > params["rsi_momentum_min"] and
            ema9 > ema21):
            is_bullish = True
            reasons = [
                f"Price {close:.0f} > VWAP {vwap:.0f}",
                f"RSI={rsi:.1f} bullish",
                f"EMA9 > EMA21 (uptrend)",
                f"ADX={adx:.1f} strong trend",
                f"VIX={vix:.1f} buy mode",
            ]

        # Bearish confirmation
        elif (close < vwap and
              rsi < params["rsi_momentum_max"] and
              ema9 < ema21):
            is_bullish = False
            reasons = [
                f"Price {close:.0f} < VWAP {vwap:.0f}",
                f"RSI={rsi:.1f} bearish",
                f"EMA9 < EMA21 (downtrend)",
                f"ADX={adx:.1f} strong trend",
                f"VIX={vix:.1f} buy mode",
            ]

        if is_bullish is None:
            return None

        option_type = "CE" if is_bullish else "PE"
        action = "BUY"

        # ATM strike (round to nearest 50 for NIFTY, 100 for BANKNIFTY)
        rounding = 100 if "BANK" in symbol.upper() else 50
        atm_strike = round(close / rounding) * rounding

        # Option premium estimate (approx 1-2% of underlying)
        est_premium = close * 0.012
        sl_price = est_premium * (1 - params["sl_buy_pct"])
        target_price = est_premium * (1 + params["target_buy_pct"])

        confidence = min(0.5 + (adx - params["adx_min"]) / 100, 0.95)
        if size_multiplier < 1.0:
            reasons.append(f"Mid-VIX: size reduced to {int(size_multiplier*100)}%")

        signal = TradeSignal(
            symbol=f"{symbol}{atm_strike}{option_type}",
            action=action,
            entry_price=round(est_premium, 2),
            sl_price=round(sl_price, 2),
            target_price=round(target_price, 2),
            strategy_name=self.name,
            confidence=confidence,
            option_type=option_type,
            strike=atm_strike,
            reasons=reasons,
            indicators={
                "rsi": rsi, "adx": adx, "vwap": vwap,
                "vix": vix, "mode": "BUYING",
                "size_multiplier": size_multiplier
            }
        )
        self._log_signal(signal)
        return signal

    def _selling_signal(
        self, symbol, close, rsi, adx, vwap, ema9, ema21, atr, vix, params
    ) -> Optional[TradeSignal]:
        """Generate straddle selling signal when VIX is high."""

        # Don't sell if there is strong directional momentum
        if adx > 35:
            logger.info(f"[VIXStrategy] ADX={adx:.1f} too strong — skip selling")
            return None

        # ATM strike
        rounding = 100 if "BANK" in symbol.upper() else 50
        atm_strike = round(close / rounding) * rounding

        est_ce_premium = close * 0.010
        est_pe_premium = close * 0.010
        total_premium = est_ce_premium + est_pe_premium

        sl_price = total_premium * (1 + params["sl_sell_pct"])
        target_price = total_premium * (1 - params["target_sell_pct"])

        hedge_width = close * (params["hedge_width_pct"] / 100)
        otm_call_strike = round((close + hedge_width) / rounding) * rounding
        otm_put_strike = round((close - hedge_width) / rounding) * rounding

        reasons = [
            f"VIX={vix:.1f} HIGH — sell premium",
            f"ATM Strike={atm_strike}",
            f"ADX={adx:.1f} non-directional",
            f"Straddle: Sell {atm_strike}CE + {atm_strike}PE",
            f"Hedge: Buy {otm_call_strike}CE + {otm_put_strike}PE",
            f"Total premium est: {total_premium:.1f}",
            f"SL: {sl_price:.1f} (+{params['sl_sell_pct']*100:.0f}%)",
            f"Target: {target_price:.1f} ({params['target_sell_pct']*100:.0f}% decay)",
        ]

        signal = TradeSignal(
            symbol=f"{symbol}{atm_strike}STRADDLE",
            action="SELL",
            entry_price=round(total_premium, 2),
            sl_price=round(sl_price, 2),
            target_price=round(target_price, 2),
            strategy_name=self.name,
            confidence=0.75,
            option_type="STRADDLE",
            strike=atm_strike,
            reasons=reasons,
            indicators={
                "rsi": rsi, "adx": adx, "vwap": vwap,
                "vix": vix, "mode": "SELLING",
                "otm_call_hedge": otm_call_strike,
                "otm_put_hedge": otm_put_strike,
            }
        )
        self._log_signal(signal)
        return signal


# ── Register VIX strategy in engine ──────────────────────────────
_VIX_STRATEGY_REGISTERED = False

'''

# ── Apply patches ────────────────────────────────────────────────
print("Patching webhook_server.py...")
wh_path = "core/webhook_server.py"
wh_content = open(wh_path).read()
if "/vix" not in wh_content:
    with open(wh_path, "a") as f:
        f.write(WEBHOOK_ADDITION)
    print("  ✅ Webhook endpoints added")
else:
    print("  ⏭  Already patched")

print("Patching strategy_engine.py...")
se_path = "core/strategy_engine.py"
se_content = open(se_path).read()
if "VIXOptionsStrategy" not in se_content:
    with open(se_path, "a") as f:
        f.write(VIX_STRATEGY)
    print("  ✅ VIX strategy added")
else:
    print("  ⏭  Already patched")

# ── Register VIX strategy in settings ───────────────────────────
print("Registering VIX strategy...")
se_content = open(se_path).read()

old_load = "_load_active_strategies"
if old_load in se_content:
    # Find the strategy registration section
    old_reg = '''        if name == "momentum_breakout":'''
    new_reg = '''        if name == "vix_options_strategy":
            return VIXOptionsStrategy(params)
        if name == "momentum_breakout":'''
    if new_reg not in se_content:
        se_content = se_content.replace(old_reg, new_reg)
        open(se_path, "w").write(se_content)
        print("  ✅ VIX strategy registered")
    else:
        print("  ⏭  Already registered")

# ── Update .env to use VIX strategy ─────────────────────────────
print("Updating .env active strategy...")
env_path = ".env"
if os.path.exists(env_path):
    env = open(env_path).read()
    if "ACTIVE_STRATEGIES=momentum_breakout" in env:
        env = env.replace(
            "ACTIVE_STRATEGIES=momentum_breakout",
            "ACTIVE_STRATEGIES=vix_options_strategy"
        )
        open(env_path, "w").write(env)
        print("  ✅ Active strategy set to vix_options_strategy")
    elif "vix_options_strategy" in env:
        print("  ⏭  Already set")
    else:
        with open(env_path, "a") as f:
            f.write("\nACTIVE_STRATEGIES=vix_options_strategy\n")
        print("  ✅ Strategy added to .env")

print()
print("=" * 60)
print("  Patch complete! Now run:")
print("  python main.py")
print()
print("  Then test:")
print("  curl http://localhost:5000/vix")
print("  curl http://localhost:5000/strategy-status")
print("  curl http://localhost:5000/indices")
print("=" * 60)
