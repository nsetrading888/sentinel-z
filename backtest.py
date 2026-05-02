"""
Sentinel-X :: Standalone Backtester
====================================
Runs the VIXOptionsStrategy over historical NIFTY/BANKNIFTY data.
Uses yfinance for data. Outputs CAGR, Win Rate, Profit Factor, Sharpe, Max DD.

Usage:
    pip install yfinance ta pandas numpy
    python backtest.py --symbol BANKNIFTY --days 365
    python backtest.py --symbol NIFTY --days 180 --capital 200000
"""
from __future__ import annotations
import argparse
import math
import sys
from datetime import datetime, timedelta, date
from typing import List, Dict, Optional, Tuple
import numpy as np
import pandas as pd

# ── Try ta import ─────────────────────────────────────────────────────────
try:
    import ta
except ImportError:
    print("Installing ta...  run: pip install ta")
    sys.exit(1)

try:
    import yfinance as yf
except ImportError:
    print("Installing yfinance...  run: pip install yfinance")
    sys.exit(1)


# ── Config ────────────────────────────────────────────────────────────────
CAPITAL        = 200_000.0   # starting capital (INR)
SLIPPAGE_PCT   = 0.005       # 0.5% slippage per trade
BROKERAGE      = 40.0        # per round trip (₹20 x 2 legs)
STT_PCT        = 0.0005      # 0.05% STT on options sell side
VIX_DEFAULT    = 15.5        # fallback when VIX not in data

TICKER_MAP = {
    "BANKNIFTY": "^NSEBANK",
    "NIFTY":     "^NSEI",
    "NIFTY50":   "^NSEI",
}

LOT_SIZE = {
    "BANKNIFTY": 15,
    "NIFTY":     25,
    "NIFTY50":   25,
}


# ── Expiry Parameters (same as strategy_engine) ───────────────────────────
def get_expiry_params(days_ahead: int) -> Dict:
    if days_ahead > 14:
        return {"sl_pct": 0.18, "target_pct": 0.55, "label": ">14d", "blocked": False}
    elif days_ahead >= 7:
        return {"sl_pct": 0.15, "target_pct": 0.45, "label": "7-14d", "blocked": False}
    elif days_ahead >= 3:
        return {"sl_pct": 0.12, "target_pct": 0.35, "label": "3-7d", "blocked": False}
    else:
        return {"sl_pct": 0.10, "target_pct": 0.28, "label": "<=2d", "blocked": True}


# ── Data Fetcher ──────────────────────────────────────────────────────────
def fetch_data(symbol: str, days: int) -> pd.DataFrame:
    ticker = TICKER_MAP.get(symbol.upper(), f"{symbol}.NS")
    end    = datetime.today()
    start  = end - timedelta(days=days + 30)  # extra buffer for indicators

    print(f"[Data] Fetching {symbol} ({ticker}) — {days} days...")
    df = yf.download(ticker, start=start.strftime("%Y-%m-%d"),
                     end=end.strftime("%Y-%m-%d"),
                     interval="1d", progress=False, auto_adjust=True)

    if df.empty:
        raise ValueError(f"No data returned for {ticker}. Check internet / ticker.")

    # yfinance 1.3+ returns MultiIndex columns — flatten them
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [col[0].lower() for col in df.columns]
    else:
        df.columns = [str(c).lower() for c in df.columns]

    df = df.rename(columns={"adj close": "close"}) if "adj close" in df.columns else df
    # keep only OHLCV columns we need
    available = [c for c in ["open", "high", "low", "close", "volume"] if c in df.columns]
    df = df[available].copy()
    if "close" not in df.columns:
        raise ValueError(f"Could not find 'close' column. Got: {list(df.columns)}")
    df.dropna(inplace=True)
    print(f"[Data] {len(df)} daily candles  ({df.index[0].date()} → {df.index[-1].date()})")
    return df


# ── Indicator Engine ──────────────────────────────────────────────────────
def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["RSI_14"]  = ta.momentum.RSIIndicator(df["close"], window=14).rsi()
    df["EMA_9"]   = ta.trend.EMAIndicator(df["close"], window=9).ema_indicator()
    df["EMA_21"]  = ta.trend.EMAIndicator(df["close"], window=21).ema_indicator()
    df["ATR_14"]  = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=14).average_true_range()
    adx           = ta.trend.ADXIndicator(df["high"], df["low"], df["close"], window=14)
    df["ADX_14"]  = adx.adx()
    vwap          = ta.volume.VolumeWeightedAveragePrice(df["high"], df["low"], df["close"], df["volume"])
    df["VWAP"]    = vwap.volume_weighted_average_price()
    df.dropna(inplace=True)
    return df


# ── Black-Scholes pricer (no scipy needed) ───────────────────────────────
def _norm_cdf(x: float) -> float:
    """Standard normal CDF approximation."""
    a = [0.319381530, -0.356563782, 1.781477937, -1.821255978, 1.330274429]
    k = 1.0 / (1.0 + 0.2316419 * abs(x))
    poly = k * (a[0] + k * (a[1] + k * (a[2] + k * (a[3] + k * a[4]))))
    cdf  = 1.0 - (1.0 / math.sqrt(2 * math.pi)) * math.exp(-0.5 * x * x) * poly
    return cdf if x >= 0 else 1.0 - cdf

def bsm_price(S: float, K: float, T: float, sigma: float, option: str = "call") -> float:
    """BSM option price. T in years, sigma annualised."""
    if T <= 0:
        return max(S - K, 0) if option == "call" else max(K - S, 0)
    d1 = (math.log(S / K) + 0.5 * sigma ** 2 * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)
    if option == "call":
        return S * _norm_cdf(d1) - K * _norm_cdf(d2)
    else:
        return K * _norm_cdf(-d2) - S * _norm_cdf(-d1)


# ── Option Premium Estimator ──────────────────────────────────────────────
def estimate_premium(spot: float, days: int, vix: float, option_type: str) -> float:
    """ATM option premium via BSM."""
    sigma = vix / 100.0
    T     = max(days, 1) / 365.0
    opt   = "call" if option_type == "CE" else "put"
    prem  = bsm_price(spot, spot, T, sigma, opt)   # ATM: S = K
    return max(round(prem), 10)


# ── Signal Generator (mirrors VIXOptionsStrategy._buying_signal) ─────────
def generate_signal(row: pd.Series, symbol: str, vix: float,
                    days_ahead: int = 7) -> Optional[Dict]:
    close = float(row["close"])
    rsi   = float(row["RSI_14"])
    adx   = float(row["ADX_14"])
    ema9  = float(row["EMA_9"])
    ema21 = float(row["EMA_21"])

    # VIX extreme guard
    if vix >= 25.0:
        return None

    # ADX filter
    if adx < 18:
        return None

    # Block <=2d expiry (backtest-proven rule)
    ep = get_expiry_params(days_ahead)
    if ep["blocked"]:
        return None

    macd_proxy = ema9 - ema21
    atr_pct    = (float(row["ATR_14"]) / close * 100) if close > 0 else 1.0
    atr_ok     = 0.3 < atr_pct < 3.0

    # Bullish conditions (scores)
    b_sc = [ema9 > ema21, close > ema21 * 1.001, 45 < rsi < 80,
            rsi > 40, macd_proxy > 0, adx > 18 and atr_ok]
    # Bearish conditions
    r_sc = [ema9 < ema21, close < ema21 * 0.999, 15 < rsi < 55,
            rsi < 50, macd_proxy < 0, adx > 18 and atr_ok]

    is_bull = sum(b_sc) >= 4
    is_bear = sum(r_sc) >= 4

    if not is_bull and not is_bear:
        return None

    direction  = "CE" if is_bull else "PE"
    premium    = estimate_premium(close, days_ahead, vix, direction)
    sl         = round(premium * (1 - ep["sl_pct"]))
    target     = round(premium * (1 + ep["target_pct"]))
    confidence = min(0.5 + (adx - 20) / 80, 0.95)

    rounding = 100 if "BANK" in symbol.upper() else 50
    strike   = round(close / rounding) * rounding

    return {
        "direction":   direction,
        "strike":      strike,
        "premium":     premium,
        "sl":          sl,
        "target":      target,
        "confidence":  confidence,
        "days_ahead":  days_ahead,
        "label":       ep["label"],
        "sl_pct":      ep["sl_pct"],
        "target_pct":  ep["target_pct"],
        "rsi":         round(rsi, 1),
        "adx":         round(adx, 1),
        "bull_score":  sum(b_sc),
        "bear_score":  sum(r_sc),
    }


# ── Trade Simulator (BSM re-pricing each day) ────────────────────────────
def simulate_trade(entry_premium: float, sl: float, target: float,
                   future_rows: pd.DataFrame, symbol: str,
                   direction: str, days_ahead: int,
                   entry_spot: float, vix: float) -> Dict:
    """
    Proper BSM re-pricing at each daily close.
    - Entry: BSM price at (spot0, T=days_ahead)
    - Each day: BSM re-price at (spot_i, T=remaining)
    - SL / Target checked on daily high/low via delta approximation
    """
    sigma    = vix / 100.0
    opt_type = "call" if direction == "CE" else "put"
    strike   = entry_spot            # ATM at entry
    entry_w_slip = entry_premium * (1 + SLIPPAGE_PCT)

    exit_price  = None
    exit_reason = "TIME_EXIT"
    holding_days = 0
    rows_list = list(future_rows.iterrows())

    for i, (idx, row) in enumerate(rows_list):
        holding_days += 1
        spot      = float(row["close"])
        remaining = max(days_ahead - i - 1, 0.1)     # days left after this candle
        T_rem     = remaining / 365.0
        day_high  = float(row["high"])
        day_low   = float(row["low"])

        # Re-price option at this day's close via BSM
        cur_prem = bsm_price(spot, strike, T_rem, sigma, opt_type)
        cur_prem = max(cur_prem, 0.5)

        # Intraday: check if worst-case intraday move hit SL or best-case hit target
        # For CE: worst intraday = low; best intraday = high
        # For PE: worst intraday = high; best intraday = low
        if direction == "CE":
            worst_spot = day_low
            best_spot  = day_high
        else:
            worst_spot = day_high
            best_spot  = day_low

        prem_worst = bsm_price(worst_spot, strike, T_rem, sigma, opt_type)
        prem_best  = bsm_price(best_spot,  strike, T_rem, sigma, opt_type)

        # Target hit intraday?
        if prem_best >= target:
            exit_price  = target * (1 + SLIPPAGE_PCT)
            exit_reason = "TARGET_HIT"
            break

        # SL hit intraday?
        if prem_worst <= sl:
            exit_price  = sl * (1 - SLIPPAGE_PCT)
            exit_reason = "SL_HIT"
            break

        # Expiry
        if i >= days_ahead - 1 or remaining <= 0.1:
            intrinsic  = max(spot - strike, 0) if direction == "CE" else max(strike - spot, 0)
            exit_price = max(intrinsic, 0)
            exit_reason = "EXPIRY"
            break

    if exit_price is None:
        # Time exit: use last BSM price
        last_spot = float(rows_list[-1][1]["close"]) if rows_list else entry_spot
        rem_last  = max(days_ahead - len(rows_list), 0.1) / 365.0
        exit_price  = max(bsm_price(last_spot, strike, rem_last, sigma, opt_type), 0)
        exit_reason = "TIME_EXIT"

    lot_size  = LOT_SIZE.get(symbol.upper().replace("NIFTY50", "NIFTY"), 25)
    qty       = lot_size
    gross_pnl = (exit_price - entry_w_slip) * qty
    costs     = BROKERAGE + (exit_price * qty * STT_PCT)
    net_pnl   = gross_pnl - costs
    pnl_pct   = (net_pnl / (entry_w_slip * qty)) * 100 if entry_w_slip > 0 else 0

    return {
        "entry_premium":  round(entry_w_slip, 2),
        "exit_price":     round(exit_price, 2),
        "exit_reason":    exit_reason,
        "holding_days":   holding_days,
        "gross_pnl":      round(gross_pnl, 2),
        "net_pnl":        round(net_pnl, 2),
        "pnl_pct":        round(pnl_pct, 2),
        "qty":            qty,
        "costs":          round(costs, 2),
    }


# ── Main Backtest Runner ──────────────────────────────────────────────────
def run_backtest(symbol: str, days: int, capital: float,
                 vix_override: float = VIX_DEFAULT,
                 days_ahead: int = 7) -> Dict:

    df = fetch_data(symbol, days)
    df = add_indicators(df)

    # Trim to requested period
    cutoff = df.index[-1] - pd.Timedelta(days=days)
    df     = df[df.index >= cutoff]
    print(f"[Backtest] Running on {len(df)} candles after indicator warmup")

    trades    = []
    equity    = capital
    equity_curve = [capital]
    in_trade  = False
    skip_days = 0

    for i in range(20, len(df) - 1):
        if skip_days > 0:
            skip_days -= 1
            continue

        row    = df.iloc[i]
        future = df.iloc[i + 1: i + 1 + days_ahead + 10]
        if len(future) < 2:
            continue

        sig = generate_signal(row, symbol, vix_override, days_ahead)
        if sig is None:
            continue

        # Position sizing: risk 1% of equity per trade
        risk_amount   = equity * 0.01
        lot_size      = LOT_SIZE.get(symbol.upper().replace("NIFTY50", "NIFTY"), 25)
        risk_per_unit = sig["premium"] - sig["sl"]
        lots          = max(1, int(risk_amount / (risk_per_unit * lot_size))) if risk_per_unit > 0 else 1
        lots          = min(lots, 10)  # cap at 10 lots

        result = simulate_trade(
            entry_premium=sig["premium"],
            sl=sig["sl"],
            target=sig["target"],
            future_rows=future,
            symbol=symbol,
            direction=sig["direction"],
            days_ahead=days_ahead,
            entry_spot=float(row["close"]),
            vix=vix_override,
        )

        # Scale pnl by lots
        result["lots"]    = lots
        result["net_pnl"] = result["net_pnl"] * lots
        result["gross_pnl"] = result["gross_pnl"] * lots

        equity   += result["net_pnl"]
        skip_days = result["holding_days"]  # no overlapping trades

        trade = {
            "date":         df.index[i].date().isoformat(),
            "symbol":       symbol,
            "direction":    sig["direction"],
            "strike":       sig["strike"],
            "premium":      sig["premium"],
            "sl":           sig["sl"],
            "target":       sig["target"],
            "lots":         lots,
            "rsi":          sig["rsi"],
            "adx":          sig["adx"],
            "confidence":   round(sig["confidence"], 2),
            "label":        sig["label"],
            **result,
            "equity":       round(equity, 2),
        }
        trades.append(trade)
        equity_curve.append(equity)

    return {
        "symbol":       symbol,
        "days":         days,
        "capital":      capital,
        "trades":       trades,
        "equity_curve": equity_curve,
        "final_equity": equity,
    }


# ── Metrics Calculator ────────────────────────────────────────────────────
def calc_metrics(result: Dict) -> Dict:
    trades      = result["trades"]
    capital     = result["capital"]
    final_eq    = result["final_equity"]
    years        = result["days"] / 365.0

    if not trades:
        return {"error": "No trades generated"}

    wins        = [t for t in trades if t["net_pnl"] > 0]
    losses      = [t for t in trades if t["net_pnl"] <= 0]
    gross_profit= sum(t["net_pnl"] for t in wins)
    gross_loss  = abs(sum(t["net_pnl"] for t in losses))

    # CAGR
    cagr = ((final_eq / capital) ** (1 / years) - 1) * 100 if years > 0 and capital > 0 else 0

    # Max drawdown
    eq_curve = result["equity_curve"]
    peak, max_dd = eq_curve[0], 0
    for val in eq_curve:
        if val > peak:
            peak = val
        dd = (peak - val) / peak * 100 if peak > 0 else 0
        max_dd = max(max_dd, dd)

    # Sharpe
    returns = [t["pnl_pct"] for t in trades]
    sharpe  = 0.0
    if len(returns) >= 2:
        mean_r = np.mean(returns)
        std_r  = np.std(returns)
        sharpe = round((mean_r / std_r) * np.sqrt(252 / 7), 2) if std_r > 0 else 0

    # Avg winner / loser
    avg_win  = gross_profit / len(wins)   if wins   else 0
    avg_loss = gross_loss   / len(losses) if losses else 0

    # Consecutive stats
    streak_w, streak_l, cur_w, cur_l = 0, 0, 0, 0
    for t in trades:
        if t["net_pnl"] > 0:
            cur_w += 1; cur_l = 0; streak_w = max(streak_w, cur_w)
        else:
            cur_l += 1; cur_w = 0; streak_l = max(streak_l, cur_l)

    # Exit reason breakdown
    exit_counts = {}
    for t in trades:
        exit_counts[t["exit_reason"]] = exit_counts.get(t["exit_reason"], 0) + 1

    return {
        "total_trades":    len(trades),
        "winning_trades":  len(wins),
        "losing_trades":   len(losses),
        "win_rate":        round(len(wins) / len(trades) * 100, 1),
        "gross_profit":    round(gross_profit, 0),
        "gross_loss":      round(gross_loss, 0),
        "net_pnl":         round(final_eq - capital, 0),
        "net_pnl_pct":     round((final_eq - capital) / capital * 100, 2),
        "cagr":            round(cagr, 2),
        "profit_factor":   round(gross_profit / gross_loss, 2) if gross_loss > 0 else 0,
        "max_drawdown":    round(max_dd, 2),
        "sharpe_ratio":    sharpe,
        "avg_winner":      round(avg_win, 0),
        "avg_loser":       round(avg_loss, 0),
        "reward_risk":     round(avg_win / avg_loss, 2) if avg_loss > 0 else 0,
        "max_consec_wins": streak_w,
        "max_consec_loss": streak_l,
        "exit_breakdown":  exit_counts,
        "start_capital":   round(capital, 0),
        "final_equity":    round(final_eq, 0),
    }


# ── Report Printer ────────────────────────────────────────────────────────
def print_report(symbol: str, days: int, metrics: Dict, trades: List[Dict]) -> None:
    sep = "═" * 62
    print(f"\n{sep}")
    print(f"  SENTINEL-X BACKTEST REPORT — {symbol}  ({days}d)")
    print(sep)
    print(f"  Period       : Last {days} days")
    print(f"  Start Capital: ₹{metrics['start_capital']:,.0f}")
    print(f"  Final Equity : ₹{metrics['final_equity']:,.0f}")
    print(f"  Net P&L      : ₹{metrics['net_pnl']:+,.0f}  ({metrics['net_pnl_pct']:+.2f}%)")
    print(f"  CAGR         : {metrics['cagr']:+.2f}%")
    print(sep)
    print(f"  Total Trades : {metrics['total_trades']}")
    print(f"  Win Rate     : {metrics['win_rate']}%  "
          f"({metrics['winning_trades']}W / {metrics['losing_trades']}L)")
    print(f"  Profit Factor: {metrics['profit_factor']}")
    print(f"  Sharpe Ratio : {metrics['sharpe_ratio']}")
    print(f"  Max Drawdown : {metrics['max_drawdown']}%")
    print(sep)
    print(f"  Avg Winner   : ₹{metrics['avg_winner']:,.0f}")
    print(f"  Avg Loser    : ₹{metrics['avg_loser']:,.0f}")
    print(f"  Reward:Risk  : {metrics['reward_risk']}x")
    print(f"  Max Win Streak : {metrics['max_consec_wins']}")
    print(f"  Max Loss Streak: {metrics['max_consec_loss']}")
    print(sep)
    print(f"  Exit Breakdown:")
    for reason, count in sorted(metrics["exit_breakdown"].items(), key=lambda x: -x[1]):
        pct = count / metrics["total_trades"] * 100
        print(f"    {reason:<15}: {count:3d} ({pct:.1f}%)")
    print(sep)

    # Trade log (last 20)
    print(f"\n  TRADE LOG (last 20 trades):")
    print(f"  {'Date':<12} {'Dir':<3} {'Prem':>5} {'SL':>5} {'Tgt':>5} "
          f"{'Exit':>5} {'PnL':>8} {'Reason':<12} {'Conf':>5}")
    print("  " + "-" * 65)
    for t in trades[-20:]:
        pnl_str = f"₹{t['net_pnl']:+,.0f}"
        print(f"  {t['date']:<12} {t['direction']:<3} "
              f"{t['premium']:>5.0f} {t['sl']:>5.0f} {t['target']:>5.0f} "
              f"{t['exit_price']:>5.0f} {pnl_str:>9} {t['exit_reason']:<12} "
              f"{t['confidence']:>5.2f}")
    print(sep)

    # Quality check
    print("\n  STRATEGY HEALTH:")
    pf = metrics["profit_factor"]
    wr = metrics["win_rate"]
    dd = metrics["max_drawdown"]
    print(f"  Profit Factor: {pf}  {'✅ Good (>1.5)' if pf > 1.5 else '⚠️  Weak (<1.5)' if pf > 1.0 else '❌ Losing (<1.0)'}")
    print(f"  Win Rate     : {wr}% {'✅ Strong (>50%)' if wr > 50 else '⚠️  Below 50%'}")
    print(f"  Max Drawdown : {dd}% {'✅ Controlled (<20%)' if dd < 20 else '⚠️  High (>20%)'}")
    print(sep)


# ── CSV Export ────────────────────────────────────────────────────────────
def export_csv(trades: List[Dict], filename: str) -> None:
    df = pd.DataFrame(trades)
    df.to_csv(filename, index=False)
    print(f"\n[Export] Trade log saved → {filename}")


# ── CLI Entry Point ───────────────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sentinel-X Backtester")
    parser.add_argument("--symbol",     default="BANKNIFTY",  help="BANKNIFTY or NIFTY")
    parser.add_argument("--days",       default=365,  type=int, help="Backtest period in days")
    parser.add_argument("--capital",    default=200000, type=float, help="Starting capital INR")
    parser.add_argument("--vix",        default=15.5, type=float, help="VIX override (default 15.5)")
    parser.add_argument("--days_ahead", default=25,   type=int, help="Days to expiry for options (default 25 = monthly)")
    parser.add_argument("--export",     action="store_true",   help="Export trades to CSV")
    args = parser.parse_args()

    result  = run_backtest(
        symbol=args.symbol, days=args.days,
        capital=args.capital, vix_override=args.vix,
        days_ahead=args.days_ahead,
    )
    metrics = calc_metrics(result)
    print_report(args.symbol, args.days, metrics, result["trades"])

    if args.export:
        export_csv(result["trades"], f"backtest_{args.symbol}_{args.days}d.csv")
