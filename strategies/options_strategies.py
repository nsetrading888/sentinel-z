"""
Sentinel-X :: Advanced Options Strategies
Includes ATM straddle/strangle selling with auto profit booking
Per-instrument profit targets and risk management
"""
from __future__ import annotations
import asyncio
from datetime import datetime, date
from typing import Optional, List, Dict
from loguru import logger


# ── Per-instrument profit targets (in points) ─────────────────────
PROFIT_TARGETS = {
    # Option selling: points collected per leg
    "NIFTY":        {"sell_target": 18, "sl_points": 40,  "lot_size": 65},
    "BANKNIFTY":    {"sell_target": 35, "sl_points": 80,  "lot_size": 30},
    "FINNIFTY":     {"sell_target": 20, "sl_points": 45,  "lot_size": 65},
    "MIDCPNIFTY":   {"sell_target": 15, "sl_points": 35,  "lot_size": 120},
    "SENSEX":       {"sell_target": 40, "sl_points": 90,  "lot_size": 10},
    "NIFTYNXT50":   {"sell_target": 25, "sl_points": 55,  "lot_size": 25},
}

# ── Strategy parameters ──────────────────────────────────────────
STRATEGY_PARAMS = {
    "atm_straddle_sell": {
        "name": "ATM Straddle Sell",
        "description": "Sell ATM CE + PE simultaneously. Auto-book at target points.",
        "vix_min": 15, "vix_max": 100,
        "adx_max": 25,          # Works best in low-trend market
        "entry_time": "09:30",  # Enter after opening range
        "exit_time": "15:00",   # Exit before close
        "sl_multiplier": 2.5,   # SL = 2.5x premium collected
        "target_pct": 0.40,     # Take profit at 40% premium decay
    },
    "otm_strangle_sell": {
        "name": "OTM Strangle Sell",
        "description": "Sell 1% OTM CE + 1% OTM PE. Higher probability.",
        "vix_min": 18, "vix_max": 100,
        "adx_max": 30,
        "otm_pct": 0.01,        # 1% away from ATM
        "sl_multiplier": 3.0,
        "target_pct": 0.50,
    },
    "bull_put_spread": {
        "name": "Bull Put Spread",
        "description": "Sell ATM PE + Buy 1% lower PE. Bullish bias.",
        "vix_min": 15, "vix_max": 100,
        "width_pct": 0.01,
        "target_pct": 0.60,     # Target 60% of max profit
        "sl_multiplier": 2.0,
    },
    "bear_call_spread": {
        "name": "Bear Call Spread",
        "description": "Sell ATM CE + Buy 1% higher CE. Bearish bias.",
        "vix_min": 15, "vix_max": 100,
        "width_pct": 0.01,
        "target_pct": 0.60,
        "sl_multiplier": 2.0,
    },
    "iron_condor": {
        "name": "Iron Condor",
        "description": "Sell OTM CE+PE, buy further OTM for hedge.",
        "vix_min": 14, "vix_max": 22,
        "adx_max": 20,
        "inner_otm_pct": 0.01,
        "outer_otm_pct": 0.02,
        "target_pct": 0.50,
        "sl_multiplier": 2.0,
    },
    "theta_decay_daily": {
        "name": "Theta Decay Daily",
        "description": "Sell ATM options at open, ride theta decay.",
        "entry_window": ("09:20", "09:45"),
        "exit_time": "15:15",
        "vix_min": 14, "vix_max": 25,
        "target_pct": 0.35,
        "sl_multiplier": 2.0,
    },
}


def get_atm_strike(price: float, symbol: str) -> int:
    """Get ATM strike for a symbol based on current price."""
    strike_gaps = {
        "NIFTY": 50, "BANKNIFTY": 100, "FINNIFTY": 50,
        "MIDCPNIFTY": 25, "SENSEX": 200, "NIFTYNXT50": 100,
    }
    gap = strike_gaps.get(symbol.upper(), 50)
    return round(price / gap) * gap


def get_otm_strike(price: float, symbol: str, pct: float, direction: str) -> int:
    """Get OTM strike at given % away from ATM."""
    atm = get_atm_strike(price, symbol)
    offset = price * pct
    strike_gaps = {"NIFTY": 50, "BANKNIFTY": 100, "FINNIFTY": 50, "MIDCPNIFTY": 25}
    gap = strike_gaps.get(symbol.upper(), 50)
    if direction == "CE":  # OTM CE = higher strike
        raw = atm + offset
    else:  # OTM PE = lower strike
        raw = atm - offset
    return round(raw / gap) * gap


def estimate_option_premium(spot: float, strike: float, opt_type: str,
                            vix: float, days_to_expiry: int = 7) -> float:
    """
    Quick Black-Scholes approximation for option premium.
    Used for paper trading premium estimation.
    """
    import math
    iv = vix / 100
    t = days_to_expiry / 365
    if t <= 0:
        return max(0, (spot - strike) if opt_type == "CE" else (strike - spot))

    # Simplified premium estimation
    atm_premium = spot * iv * math.sqrt(t) * 0.4  # ~0.4 * sigma * S * sqrt(T)
    moneyness = abs(spot - strike) / spot

    if moneyness < 0.005:  # Near ATM
        premium = atm_premium
    elif moneyness < 0.01:
        premium = atm_premium * 0.7
    elif moneyness < 0.02:
        premium = atm_premium * 0.4
    else:
        premium = atm_premium * 0.2

    return max(5.0, round(premium, 2))


class ATMStraddleSell:
    """
    Sell ATM Call + Put simultaneously.
    Auto profit book when either leg hits target points.
    """
    name = "atm_straddle_sell"
    strategy_type = "selling"

    async def generate_signals(
        self,
        symbol: str,
        spot_price: float,
        vix: float,
        adx: float,
        rsi: float,
        market_context: dict,
    ) -> List[dict]:
        """Generate straddle sell signals."""
        params = STRATEGY_PARAMS[self.name]
        pt = PROFIT_TARGETS.get(symbol.upper(), PROFIT_TARGETS["NIFTY"])

        # VIX check
        if not (params["vix_min"] <= vix <= params["vix_max"]):
            return []

        # Low ADX = sideways market = good for selling
        if adx > params.get("adx_max", 30):
            logger.info(f"[Straddle] {symbol} ADX={adx:.1f} too high for straddle")
            return []

        # Don't sell in extreme RSI
        if rsi > 75 or rsi < 25:
            logger.info(f"[Straddle] {symbol} RSI={rsi:.1f} too extreme")
            return []

        atm = get_atm_strike(spot_price, symbol)
        days_to_expiry = self._days_to_expiry()

        ce_premium = estimate_option_premium(spot_price, atm, "CE", vix, days_to_expiry)
        pe_premium = estimate_option_premium(spot_price, atm, "PE", vix, days_to_expiry)
        total_premium = ce_premium + pe_premium

        target_pts = pt["sell_target"]
        sl_pts = pt["sl_points"]

        signals = []

        # SELL CE
        signals.append({
            "symbol": f"{symbol}{atm}CE",
            "action": "SELL",
            "option_type": "CE",
            "strike": atm,
            "underlying": symbol,
            "entry_price": ce_premium,
            "target_price": max(ce_premium - target_pts, 5.0),  # Buy back cheaper
            "sl_price": ce_premium + sl_pts,                     # Buy back if goes higher
            "strategy": self.name,
            "strategy_label": "ATM Straddle — SELL CE",
            "lot_size": pt["lot_size"],
            "risk_reward": round(target_pts / sl_pts, 2),
            "total_premium": total_premium,
            "reasons": [
                f"VIX={vix:.1f} — premium selling mode",
                f"ATM Straddle: Sell CE+PE at {atm}",
                f"CE Premium: ₹{ce_premium:.2f}",
                f"Target: -{target_pts}pts | SL: +{sl_pts}pts",
                f"ADX={adx:.1f} (sideways market)",
            ],
            "confidence": self._confidence(vix, adx, rsi),
        })

        # SELL PE
        signals.append({
            "symbol": f"{symbol}{atm}PE",
            "action": "SELL",
            "option_type": "PE",
            "strike": atm,
            "underlying": symbol,
            "entry_price": pe_premium,
            "target_price": max(pe_premium - target_pts, 5.0),
            "sl_price": pe_premium + sl_pts,
            "strategy": self.name,
            "strategy_label": "ATM Straddle — SELL PE",
            "lot_size": pt["lot_size"],
            "risk_reward": round(target_pts / sl_pts, 2),
            "total_premium": total_premium,
            "reasons": [
                f"VIX={vix:.1f} — premium selling mode",
                f"ATM Straddle: Sell CE+PE at {atm}",
                f"PE Premium: ₹{pe_premium:.2f}",
                f"Target: -{target_pts}pts | SL: +{sl_pts}pts",
                f"RSI={rsi:.1f} neutral",
            ],
            "confidence": self._confidence(vix, adx, rsi),
        })

        logger.info(
            f"[Straddle] {symbol} ATM={atm} CE=₹{ce_premium:.0f} PE=₹{pe_premium:.0f} "
            f"Total=₹{total_premium:.0f} Target=-{target_pts}pts SL=+{sl_pts}pts"
        )
        return signals

    def _days_to_expiry(self) -> int:
        """Estimate days to weekly expiry (Thursday)."""
        today = date.today()
        days_until_thursday = (3 - today.weekday()) % 7
        return max(1, days_until_thursday)

    def _confidence(self, vix: float, adx: float, rsi: float) -> float:
        score = 0.5
        if 15 <= vix <= 20: score += 0.15
        if adx < 20: score += 0.15
        if 40 <= rsi <= 60: score += 0.10
        return round(min(score, 0.95), 2)


class OTMStrangleSell:
    """Sell OTM Strangle — higher probability than straddle."""
    name = "otm_strangle_sell"
    strategy_type = "selling"

    async def generate_signals(self, symbol, spot_price, vix, adx, rsi, market_context):
        params = STRATEGY_PARAMS[self.name]
        pt = PROFIT_TARGETS.get(symbol.upper(), PROFIT_TARGETS["NIFTY"])

        if not (params["vix_min"] <= vix <= params["vix_max"]):
            return []
        if adx > params.get("adx_max", 30):
            return []

        otm_pct = params["otm_pct"]
        ce_strike = get_otm_strike(spot_price, symbol, otm_pct, "CE")
        pe_strike = get_otm_strike(spot_price, symbol, otm_pct, "PE")
        days = max(1, (3 - date.today().weekday()) % 7)

        ce_prem = estimate_option_premium(spot_price, ce_strike, "CE", vix, days)
        pe_prem = estimate_option_premium(spot_price, pe_strike, "PE", vix, days)
        target_pts = pt["sell_target"] * 0.6  # OTM = smaller target
        sl_pts = pt["sl_points"] * 0.8

        signals = []
        for opt_type, strike, prem in [("CE", ce_strike, ce_prem), ("PE", pe_strike, pe_prem)]:
            signals.append({
                "symbol": f"{symbol}{strike}{opt_type}",
                "action": "SELL", "option_type": opt_type,
                "strike": strike, "underlying": symbol,
                "entry_price": prem,
                "target_price": max(prem - target_pts, 2.0),
                "sl_price": prem + sl_pts,
                "strategy": self.name,
                "strategy_label": f"OTM Strangle — SELL {opt_type}",
                "lot_size": pt["lot_size"],
                "risk_reward": round(target_pts / sl_pts, 2),
                "reasons": [
                    f"VIX={vix:.1f} high IV",
                    f"OTM {opt_type} at {strike} ({otm_pct*100:.0f}% away)",
                    f"Premium: ₹{prem:.2f}",
                    f"Target: -{target_pts:.0f}pts | SL: +{sl_pts:.0f}pts",
                ],
                "confidence": 0.72,
            })
        return signals


class BullPutSpread:
    """Sell ATM PE + Buy lower PE. Defined risk."""
    name = "bull_put_spread"
    strategy_type = "selling"

    async def generate_signals(self, symbol, spot_price, vix, adx, rsi, market_context):
        if vix < 15: return []
        if rsi < 50: return []  # Need bullish bias

        pt = PROFIT_TARGETS.get(symbol.upper(), PROFIT_TARGETS["NIFTY"])
        atm = get_atm_strike(spot_price, symbol)
        lower = get_otm_strike(spot_price, symbol, 0.01, "PE")
        days = max(1, (3 - date.today().weekday()) % 7)

        sell_prem = estimate_option_premium(spot_price, atm, "PE", vix, days)
        buy_prem = estimate_option_premium(spot_price, lower, "PE", vix, days)
        net_credit = sell_prem - buy_prem
        max_loss = (atm - lower) - net_credit
        target = net_credit * 0.6

        return [{
            "symbol": f"{symbol}{atm}PE_SPREAD",
            "action": "SELL", "option_type": "PE",
            "strike": atm, "underlying": symbol,
            "entry_price": net_credit,
            "target_price": net_credit * 0.4,
            "sl_price": net_credit + max_loss * 0.5,
            "strategy": self.name,
            "strategy_label": "Bull Put Spread",
            "lot_size": pt["lot_size"],
            "risk_reward": round(target / (max_loss * 0.5), 2),
            "reasons": [
                f"Bullish bias: RSI={rsi:.1f}>50",
                f"Sell {atm}PE @ ₹{sell_prem:.2f}",
                f"Buy {lower}PE @ ₹{buy_prem:.2f}",
                f"Net credit: ₹{net_credit:.2f}",
                f"Max loss: ₹{max_loss:.2f} (defined risk)",
            ],
            "confidence": 0.68,
        }]


class IronCondor:
    """Sell OTM CE+PE, buy further OTM for hedge. Best for range-bound."""
    name = "iron_condor"
    strategy_type = "selling"

    async def generate_signals(self, symbol, spot_price, vix, adx, rsi, market_context):
        params = STRATEGY_PARAMS[self.name]
        if not (params["vix_min"] <= vix <= params["vix_max"]): return []
        if adx > params["adx_max"]: return []

        pt = PROFIT_TARGETS.get(symbol.upper(), PROFIT_TARGETS["NIFTY"])
        inner = params["inner_otm_pct"]
        outer = params["outer_otm_pct"]
        days = max(1, (3 - date.today().weekday()) % 7)

        sell_ce = get_otm_strike(spot_price, symbol, inner, "CE")
        buy_ce  = get_otm_strike(spot_price, symbol, outer, "CE")
        sell_pe = get_otm_strike(spot_price, symbol, inner, "PE")
        buy_pe  = get_otm_strike(spot_price, symbol, outer, "PE")

        sell_ce_p = estimate_option_premium(spot_price, sell_ce, "CE", vix, days)
        buy_ce_p  = estimate_option_premium(spot_price, buy_ce,  "CE", vix, days)
        sell_pe_p = estimate_option_premium(spot_price, sell_pe, "PE", vix, days)
        buy_pe_p  = estimate_option_premium(spot_price, buy_pe,  "PE", vix, days)
        net_credit = (sell_ce_p - buy_ce_p) + (sell_pe_p - buy_pe_p)
        target = net_credit * 0.5

        return [{
            "symbol": f"{symbol}_IRON_CONDOR",
            "action": "SELL", "option_type": "IC",
            "strike": get_atm_strike(spot_price, symbol),
            "underlying": symbol,
            "entry_price": net_credit,
            "target_price": net_credit * 0.5,
            "sl_price": net_credit * 2.0,
            "strategy": self.name,
            "strategy_label": "Iron Condor",
            "lot_size": pt["lot_size"],
            "risk_reward": round(target / net_credit, 2),
            "reasons": [
                f"Range-bound: ADX={adx:.1f}<{params['adx_max']}",
                f"Sell {sell_ce}CE + {sell_pe}PE",
                f"Buy {buy_ce}CE + {buy_pe}PE (hedge)",
                f"Net credit: ₹{net_credit:.2f}",
                f"VIX={vix:.1f} — IV selling opportunity",
            ],
            "confidence": 0.74,
        }]


class ThetaDecayDaily:
    """
    Daily theta decay — sell ATM at open, auto-exit at target or 3:15 PM.
    Best strategy for daily theta capture.
    """
    name = "theta_decay_daily"
    strategy_type = "selling"

    async def generate_signals(self, symbol, spot_price, vix, adx, rsi, market_context):
        now = datetime.now()
        hour, minute = now.hour, now.minute

        # Entry window: 9:20 AM to 9:45 AM only
        if not (9 == hour and 20 <= minute <= 45):
            return []

        params = STRATEGY_PARAMS[self.name]
        if not (params["vix_min"] <= vix <= params["vix_max"]): return []

        pt = PROFIT_TARGETS.get(symbol.upper(), PROFIT_TARGETS["NIFTY"])
        atm = get_atm_strike(spot_price, symbol)
        days = 1  # Same day expiry (daily theta)

        ce_prem = estimate_option_premium(spot_price, atm, "CE", vix, days)
        pe_prem = estimate_option_premium(spot_price, atm, "PE", vix, days)
        total = ce_prem + pe_prem
        target_pts = pt["sell_target"]
        sl_pts = pt["sl_points"]

        signals = []
        for opt_type, prem in [("CE", ce_prem), ("PE", pe_prem)]:
            signals.append({
                "symbol": f"{symbol}{atm}{opt_type}",
                "action": "SELL", "option_type": opt_type,
                "strike": atm, "underlying": symbol,
                "entry_price": prem,
                "target_price": max(prem - target_pts, 2.0),
                "sl_price": prem + sl_pts,
                "strategy": self.name,
                "strategy_label": f"Daily Theta — SELL {opt_type}",
                "lot_size": pt["lot_size"],
                "risk_reward": round(target_pts / sl_pts, 2),
                "exit_time": "15:15",
                "reasons": [
                    f"Daily theta decay: 9:20-9:45 entry",
                    f"Sell ATM {opt_type} at {atm}",
                    f"Premium: ₹{prem:.2f} | Total: ₹{total:.2f}",
                    f"Target: -{target_pts}pts | SL: +{sl_pts}pts",
                    f"Exit: 3:15 PM (time-based)",
                ],
                "confidence": 0.70,
            })
        return signals


# ── Strategy Registry ─────────────────────────────────────────────
SELLING_STRATEGIES = {
    "atm_straddle_sell":  ATMStraddleSell(),
    "otm_strangle_sell":  OTMStrangleSell(),
    "bull_put_spread":    BullPutSpread(),
    "iron_condor":        IronCondor(),
    "theta_decay_daily":  ThetaDecayDaily(),
}


async def scan_selling_strategies(
    symbol: str,
    spot_price: float,
    vix: float,
    adx: float,
    rsi: float,
    market_context: dict,
    enabled: List[str] = None,
) -> List[dict]:
    """
    Run all enabled selling strategies and return signals.
    Called from main bot loop.
    """
    if enabled is None:
        # Default: use straddle when VIX > 17, iron condor when VIX 14-20, theta daily always
        enabled = []
        if vix > 17:
            enabled.append("atm_straddle_sell")
        if 14 <= vix <= 22 and adx < 20:
            enabled.append("iron_condor")
        if adx < 25:
            enabled.append("theta_decay_daily")
        if rsi > 55:
            enabled.append("bull_put_spread")

    all_signals = []
    for name in enabled:
        if name in SELLING_STRATEGIES:
            try:
                signals = await SELLING_STRATEGIES[name].generate_signals(
                    symbol, spot_price, vix, adx, rsi, market_context
                )
                all_signals.extend(signals)
            except Exception as e:
                logger.error(f"[SellStrat] {name} error: {e}")

    return all_signals
