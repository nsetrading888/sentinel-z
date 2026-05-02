#!/usr/bin/env python3
"""
Clean patch - inserts VIXOptionsStrategy BEFORE STRATEGY_REGISTRY
so it can be referenced in the dict.
Run from ~/sentinel-x directory.
"""

VIX_CLASS = '''

# ── Strategy 4: VIX-Based Options Strategy ────────────────────────
class VIXOptionsStrategy(BaseStrategy):
    """
    VIX-driven strategy that automatically switches between:

    LOW VIX  (<15): Option BUYING mode
      - Buy ATM CE or PE based on trend direction
      - Uses: ADX + RSI + VWAP + EMA for direction
      - SL: 30% of premium | Target: 100% of premium

    MID VIX  (15-20): Selective buying with reduced size (50%)
      - Only take high ADX (>30) setups

    HIGH VIX (>20): Option SELLING mode
      - Sell ATM straddle (CE + PE simultaneously)
      - Buy OTM strangle hedge 3% away
      - SL: 40% of premium | Target: 50% decay

    EXTREME VIX (>25): No new trades — capital protection
    """
    name = "vix_options_strategy"
    description = "VIX-adaptive: buy options in low VIX, sell premium in high VIX"

    def default_params(self) -> Dict:
        return {
            "vix_buy_threshold":      15.0,
            "vix_sell_threshold":     20.0,
            "vix_extreme_threshold":  25.0,
            "adx_min":                22.0,
            "rsi_bull_min":           52.0,
            "rsi_bear_max":           48.0,
            "sl_buy_pct":             0.30,
            "target_buy_pct":         1.00,
            "sl_sell_pct":            0.40,
            "target_sell_pct":        0.50,
            "hedge_width_pct":         3.0,
            "mid_vix_size_reduction":  0.5,
        }

    async def generate_signal(
        self,
        symbol: str,
        df: pd.DataFrame,
        market_context: Dict,
    ) -> Optional[TradeSignal]:

        if df is None or len(df) < 20:
            return None

        vix = float(market_context.get("vix", 15.0))
        p = self.params

        # EXTREME VIX — no trading
        if vix >= p["vix_extreme_threshold"]:
            logger.warning(f"[VIXStrategy] VIX={vix:.1f} EXTREME — halting new positions")
            return None

        try:
            close  = float(df["close"].iloc[-1])
            rsi    = float(df[[c for c in df.columns if "RSI"  in c.upper()] or ["close"]][0 if any("RSI" in c.upper() for c in df.columns) else "close"].iloc[-1]) if any("RSI" in c.upper() for c in df.columns) else 50.0
            adx    = float(df[[c for c in df.columns if "ADX"  in c.upper()][0]].iloc[-1]) if any("ADX" in c.upper() for c in df.columns) else 20.0
            vwap   = float(df[[c for c in df.columns if "VWAP" in c.upper()][0]].iloc[-1]) if any("VWAP" in c.upper() for c in df.columns) else close
            ema9   = float(df[[c for c in df.columns if "EMA_9" in c.upper()][0]].iloc[-1]) if any("EMA_9" in c.upper() for c in df.columns) else close
            ema21  = float(df[[c for c in df.columns if "EMA_21" in c.upper()][0]].iloc[-1]) if any("EMA_21" in c.upper() for c in df.columns) else close
            atr    = float(df[[c for c in df.columns if "ATR"  in c.upper()][0]].iloc[-1]) if any("ATR" in c.upper() for c in df.columns) else close * 0.005
        except Exception as e:
            logger.error(f"[VIXStrategy] Indicator read error: {e}")
            return None

        if vix < p["vix_buy_threshold"]:
            return self._buying_signal(symbol, close, rsi, adx, vwap, ema9, ema21, atr, vix, p)
        elif vix >= p["vix_sell_threshold"]:
            return self._selling_signal(symbol, close, rsi, adx, vwap, ema9, ema21, atr, vix, p)
        else:
            # Mid VIX — selective buying only
            if adx > 30:
                return self._buying_signal(symbol, close, rsi, adx, vwap, ema9, ema21, atr, vix, p,
                                           size_mult=p["mid_vix_size_reduction"])
            return None

    def _buying_signal(self, symbol, close, rsi, adx, vwap, ema9, ema21, atr, vix, p, size_mult=1.0):
        if adx < p["adx_min"]:
            return None

        is_bull = (close > vwap and rsi > p["rsi_bull_min"] and ema9 > ema21)
        is_bear = (close < vwap and rsi < p["rsi_bear_max"] and ema9 < ema21)

        if not is_bull and not is_bear:
            return None

        opt_type = "CE" if is_bull else "PE"
        rounding = 100 if "BANK" in symbol.upper() else 50
        atm = round(close / rounding) * rounding
        est_prem = close * 0.012
        sl  = round(est_prem * (1 - p["sl_buy_pct"]), 2)
        tgt = round(est_prem * (1 + p["target_buy_pct"]), 2)

        reasons = [
            f"VIX={vix:.1f} — BUYING mode",
            f"Direction: {'BULLISH' if is_bull else 'BEARISH'}",
            f"Price {'>' if is_bull else '<'} VWAP={vwap:.0f}",
            f"RSI={rsi:.1f} | ADX={adx:.1f}",
            f"EMA9 {'>' if is_bull else '<'} EMA21",
            f"Strike: {atm}{opt_type}",
        ]
        if size_mult < 1.0:
            reasons.append(f"Mid-VIX: size at {int(size_mult*100)}%")

        return TradeSignal(
            symbol=f"{symbol}{atm}{opt_type}",
            action="BUY",
            entry_price=round(est_prem, 2),
            sl_price=sl,
            target_price=tgt,
            strategy_name=self.name,
            confidence=min(0.5 + (adx - p["adx_min"]) / 80, 0.95),
            option_type=opt_type,
            strike=float(atm),
            reasons=reasons,
            indicators={"rsi": rsi, "adx": adx, "vwap": vwap, "vix": vix,
                        "mode": "BUYING", "size_mult": size_mult},
        )

    def _selling_signal(self, symbol, close, rsi, adx, vwap, ema9, ema21, atr, vix, p):
        if adx > 35:
            logger.info(f"[VIXStrategy] ADX={adx:.1f} too directional — skip selling")
            return None

        rounding = 100 if "BANK" in symbol.upper() else 50
        atm = round(close / rounding) * rounding
        total_prem = close * 0.020
        sl  = round(total_prem * (1 + p["sl_sell_pct"]), 2)
        tgt = round(total_prem * (1 - p["target_sell_pct"]), 2)
        hw  = close * (p["hedge_width_pct"] / 100)
        otm_c = round((close + hw) / rounding) * rounding
        otm_p = round((close - hw) / rounding) * rounding

        reasons = [
            f"VIX={vix:.1f} — SELLING mode",
            f"Sell ATM Straddle: {atm}CE + {atm}PE",
            f"Hedge: Buy {otm_c}CE + {otm_p}PE",
            f"ADX={adx:.1f} non-directional",
            f"Total premium est: {total_prem:.1f}",
            f"SL={sl:.1f} | Target={tgt:.1f}",
        ]

        return TradeSignal(
            symbol=f"{symbol}{atm}STRADDLE",
            action="SELL",
            entry_price=round(total_prem, 2),
            sl_price=sl,
            target_price=tgt,
            strategy_name=self.name,
            confidence=0.75,
            option_type="STRADDLE",
            strike=float(atm),
            reasons=reasons,
            indicators={"rsi": rsi, "adx": adx, "vwap": vwap, "vix": vix,
                        "mode": "SELLING", "otm_call_hedge": otm_c, "otm_put_hedge": otm_p},
        )

'''

REGISTRY_OLD = '''STRATEGY_REGISTRY: Dict[str, type] = {
    "momentum_breakout":      MomentumBreakout,
    "iv_crush_spread":        IVCrushSpread,
    "mean_reversion_bollinger": MeanReversionBollinger,
}'''

REGISTRY_NEW = '''
# ── VIX Strategy inserted here so class is defined before registry ──
''' + VIX_CLASS + '''
STRATEGY_REGISTRY: Dict[str, type] = {
    "momentum_breakout":        MomentumBreakout,
    "iv_crush_spread":          IVCrushSpread,
    "mean_reversion_bollinger": MeanReversionBollinger,
    "vix_options_strategy":     VIXOptionsStrategy,
}'''

content = open('core/strategy_engine.py').read()

if 'class VIXOptionsStrategy' in content:
    print("⚠️  VIXOptionsStrategy already in file — restoring from git first")
    import subprocess
    subprocess.run(['git', 'checkout', 'core/strategy_engine.py'])
    content = open('core/strategy_engine.py').read()

if REGISTRY_OLD in content:
    content = content.replace(REGISTRY_OLD, REGISTRY_NEW)
    open('core/strategy_engine.py', 'w').write(content)
    print("✅ VIXOptionsStrategy added and registered successfully")
else:
    print("❌ Could not find STRATEGY_REGISTRY block — check file manually")
    print("Looking for:", repr(REGISTRY_OLD[:80]))
