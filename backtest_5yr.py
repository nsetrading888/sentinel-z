#!/usr/bin/env python3
"""
Sentinel-X 5-Year Backtest Engine
Uses Angel One getCandleData API for real historical data
Instruments: NIFTY, BANKNIFTY, FINNIFTY, SENSEX
Run: python backtest_5yr.py
"""
import sys, json, time, math
from datetime import datetime, date, timedelta
from dataclasses import dataclass, field
from typing import List, Dict, Optional
import statistics

sys.path.insert(0, '.')

# ── Connect to Angel One ──────────────────────────────────────────
print("Connecting to Angel One...")
from config.settings import settings
from SmartApi import SmartConnect
import pyotp

api = SmartConnect(api_key=settings.angel_api_key)
totp = pyotp.TOTP(settings.angel_totp_secret).now()
d = api.generateSession(settings.angel_client_id, settings.angel_password, totp)
if not d.get('status'):
    print("Login failed:", d)
    sys.exit(1)
print(f"✅ Connected: {settings.angel_client_id}")

# ── Instrument config ─────────────────────────────────────────────
INSTRUMENTS = {
    "NIFTY":     {"token": "99926000", "exchange": "NSE", "lot": 65,  "strike_gap": 50},
    "BANKNIFTY": {"token": "99926009", "exchange": "NSE", "lot": 30,  "strike_gap": 100},
    "FINNIFTY":  {"token": "99926037", "exchange": "NSE", "lot": 60,  "strike_gap": 50},
    "MIDCPNIFTY":{"token": "99926022", "exchange": "NSE", "lot": 120, "strike_gap": 25},
}

# ── Strategy parameters ───────────────────────────────────────────
PARAMS = {
    "adx_min":      18,
    "rsi_bull_min": 50,
    "rsi_bull_max": 72,
    "rsi_bear_min": 28,
    "rsi_bear_max": 50,
    "sl_pct":       0.35,   # 35% SL on premium
    "target_pct":   0.80,   # 80% target on premium
    "vix_buy_max":  20,
    "vix_sell_min": 20,
}

# ── Data structures ───────────────────────────────────────────────
@dataclass
class Trade:
    date: str
    symbol: str
    action: str       # BUY_CE, BUY_PE
    entry: float
    sl: float
    target: float
    exit_price: float = 0
    exit_reason: str = ""
    pnl: float = 0
    lots: int = 1
    lot_size: int = 65

@dataclass
class BacktestResult:
    symbol: str
    total_trades: int = 0
    wins: int = 0
    losses: int = 0
    total_pnl: float = 0
    max_drawdown: float = 0
    win_rate: float = 0
    avg_win: float = 0
    avg_loss: float = 0
    profit_factor: float = 0
    sharpe: float = 0
    trades: List[Trade] = field(default_factory=list)
    monthly_pnl: Dict = field(default_factory=dict)

# ── Indicator calculations ────────────────────────────────────────
def calc_ema(closes, period):
    k = 2 / (period + 1)
    ema = closes[0]
    result = [ema]
    for c in closes[1:]:
        ema = c * k + ema * (1 - k)
        result.append(ema)
    return result

def calc_rsi(closes, period=14):
    if len(closes) < period + 1:
        return [50] * len(closes)
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i-1]
        gains.append(max(d, 0))
        losses.append(max(-d, 0))
    ag = sum(gains[:period]) / period
    al = sum(losses[:period]) / period
    rsi = [50] * (period + 1)
    for i in range(period, len(gains)):
        ag = (ag * (period-1) + gains[i]) / period
        al = (al * (period-1) + losses[i]) / period
        rs = ag / al if al > 0 else 100
        rsi.append(100 - 100 / (1 + rs))
    return rsi

def calc_adx(highs, lows, closes, period=14):
    if len(closes) < period + 2:
        return [20] * len(closes)
    tr_list, pdm_list, ndm_list = [], [], []
    for i in range(1, len(closes)):
        tr = max(highs[i]-lows[i], abs(highs[i]-closes[i-1]), abs(lows[i]-closes[i-1]))
        pdm = max(highs[i]-highs[i-1], 0) if highs[i]-highs[i-1] > lows[i-1]-lows[i] else 0
        ndm = max(lows[i-1]-lows[i], 0) if lows[i-1]-lows[i] > highs[i]-highs[i-1] else 0
        tr_list.append(tr)
        pdm_list.append(pdm)
        ndm_list.append(ndm)

    def smooth(lst, p):
        s = sum(lst[:p])
        result = [s]
        for v in lst[p:]:
            s = s - s/p + v
            result.append(s)
        return result

    atr = smooth(tr_list, period)
    pdms = smooth(pdm_list, period)
    ndms = smooth(ndm_list, period)
    adx_vals = [20] * (period + 1)
    dx_list = []
    for i in range(len(atr)):
        pdi = 100 * pdms[i] / atr[i] if atr[i] > 0 else 0
        ndi = 100 * ndms[i] / atr[i] if atr[i] > 0 else 0
        dx = 100 * abs(pdi-ndi) / (pdi+ndi) if (pdi+ndi) > 0 else 0
        dx_list.append(dx)
    adx = sum(dx_list[:period]) / period
    adx_result = [20] * (period*2)
    adx_result.append(adx)
    for dx in dx_list[period:]:
        adx = (adx * (period-1) + dx) / period
        adx_result.append(adx)
    return adx_result[:len(closes)]

def estimate_premium(spot, vix=15, days=7):
    """Black-Scholes ATM premium approximation"""
    IV = vix / 100
    T = max(days, 1) / 365
    return max(20, round(0.4 * IV * spot * math.sqrt(T), 2))

# ── Fetch historical data ─────────────────────────────────────────
def fetch_data(symbol, token, exchange, from_date, to_date, interval="FIVE_MINUTE"):
    """Fetch candle data from Angel One"""
    try:
        params = {
            "exchange": exchange,
            "symboltoken": token,
            "interval": interval,
            "fromdate": from_date,
            "todate": to_date,
        }
        resp = api.getCandleData(params)
        if resp and resp.get("data"):
            candles = resp["data"]
            return {
                "dates":  [c[0] for c in candles],
                "opens":  [float(c[1]) for c in candles],
                "highs":  [float(c[2]) for c in candles],
                "lows":   [float(c[3]) for c in candles],
                "closes": [float(c[4]) for c in candles],
                "vols":   [float(c[5]) for c in candles],
            }
    except Exception as e:
        print(f"  Fetch error {symbol}: {e}")
    return None

def fetch_daily_data(symbol, token, exchange, from_date, to_date):
    return fetch_data(symbol, token, exchange, from_date, to_date, "ONE_DAY")

# ── Run backtest for one instrument ──────────────────────────────
def backtest_instrument(symbol, config, start_date, end_date):
    print(f"\n  Backtesting {symbol}...")
    result = BacktestResult(symbol=symbol)

    # Fetch data in chunks (Angel One max 30 days per 5-min request)
    all_dates, all_closes, all_highs, all_lows = [], [], [], []

    current = start_date
    while current < end_date:
        chunk_end = min(current + timedelta(days=30), end_date)
        from_str = current.strftime("%Y-%m-%d %H:%M")
        to_str = chunk_end.strftime("%Y-%m-%d %H:%M")

        data = fetch_data(
            symbol, config["token"], config["exchange"],
            from_str, to_str
        )
        if data and len(data["closes"]) > 0:
            all_dates.extend(data["dates"])
            all_closes.extend(data["closes"])
            all_highs.extend(data["highs"])
            all_lows.extend(data["lows"])

        current = chunk_end + timedelta(days=1)
        time.sleep(0.3)  # Rate limit

    if len(all_closes) < 50:
        print(f"    Insufficient data: {len(all_closes)} candles")
        return result

    print(f"    Got {len(all_closes)} candles")

    # Calculate indicators
    ema9  = calc_ema(all_closes, 9)
    ema21 = calc_ema(all_closes, 21)
    rsi   = calc_rsi(all_closes)
    adx   = calc_adx(all_highs, all_lows, all_closes)

    # Default VIX (use historical average ~15)
    vix = 15.0
    lot_size = config["lot"]
    capital = 500000.0
    equity_curve = [capital]
    open_trade = None
    pnl_by_month = {}

    # Run strategy
    for i in range(30, len(all_closes)):
        close = all_closes[i]
        e9 = ema9[i]
        e21 = ema21[i]
        r = rsi[i]
        dx = adx[i]
        dt_str = all_dates[i][:10]
        month_key = dt_str[:7]

        # Check open trade exit
        if open_trade:
            entry = open_trade.entry
            sl = open_trade.sl
            target = open_trade.target

            # Simulate option price movement
            if open_trade.action == "BUY_CE":
                # CE gains when market rises
                idx_chg = (close - all_closes[i-1]) / all_closes[i-1]
                opt_chg = idx_chg * 0.5  # delta ~0.5
            else:
                idx_chg = (close - all_closes[i-1]) / all_closes[i-1]
                opt_chg = -idx_chg * 0.5

            current_prem = max(1.0, entry * (1 + opt_chg))

            exit_reason = None
            if current_prem <= sl:
                exit_reason = "SL_HIT"
                exit_price = sl
            elif current_prem >= target:
                exit_reason = "TARGET_HIT"
                exit_price = target
            # EOD check (candle at 15:15)
            elif "15:1" in str(all_dates[i]) or "15:2" in str(all_dates[i]):
                exit_reason = "EOD_EXIT"
                exit_price = current_prem

            if exit_reason:
                pnl = (exit_price - entry) * lot_size * open_trade.lots
                open_trade.exit_price = exit_price
                open_trade.exit_reason = exit_reason
                open_trade.pnl = round(pnl, 2)
                result.trades.append(open_trade)
                result.total_pnl += pnl
                capital += pnl
                equity_curve.append(capital)
                if pnl > 0:
                    result.wins += 1
                else:
                    result.losses += 1
                if month_key not in pnl_by_month:
                    pnl_by_month[month_key] = 0
                pnl_by_month[month_key] += pnl
                open_trade = None
                result.total_trades += 1
                continue

        # Look for new signal (only if no open trade)
        if open_trade:
            continue

        is_bull = (e9 > e21 and r > PARAMS["rsi_bull_min"] and
                   r < PARAMS["rsi_bull_max"] and dx > PARAMS["adx_min"])
        is_bear = (e9 < e21 and r < PARAMS["rsi_bear_max"] and
                   r > PARAMS["rsi_bear_min"] and dx > PARAMS["adx_min"])

        if is_bull or is_bear:
            # Days to next Tuesday
            try:
                dt = datetime.fromisoformat(all_dates[i][:10])
                days_to_exp = (1 - dt.weekday()) % 7 or 7
            except:
                days_to_exp = 5

            prem = estimate_premium(close, vix, days_to_exp)
            sl_price = round(prem * (1 - PARAMS["sl_pct"]), 2)
            tgt_price = round(prem * (1 + PARAMS["target_pct"]), 2)
            action = "BUY_CE" if is_bull else "BUY_PE"

            open_trade = Trade(
                date=dt_str, symbol=symbol, action=action,
                entry=prem, sl=sl_price, target=tgt_price,
                lot_size=lot_size
            )

    # Calculate metrics
    if result.total_trades > 0:
        result.win_rate = round(result.wins / result.total_trades * 100, 2)
        win_pnls = [t.pnl for t in result.trades if t.pnl > 0]
        loss_pnls = [abs(t.pnl) for t in result.trades if t.pnl <= 0]
        result.avg_win = round(sum(win_pnls)/len(win_pnls), 2) if win_pnls else 0
        result.avg_loss = round(sum(loss_pnls)/len(loss_pnls), 2) if loss_pnls else 0
        total_wins = sum(win_pnls)
        total_losses = sum(loss_pnls)
        result.profit_factor = round(total_wins/total_losses, 2) if total_losses > 0 else 999

        # Max drawdown
        peak = equity_curve[0]
        max_dd = 0
        for val in equity_curve:
            if val > peak:
                peak = val
            dd = (peak - val) / peak * 100
            if dd > max_dd:
                max_dd = dd
        result.max_drawdown = round(max_dd, 2)

        # Sharpe ratio (simplified)
        if len(result.trades) > 1:
            pnl_list = [t.pnl for t in result.trades]
            avg = sum(pnl_list) / len(pnl_list)
            std = statistics.stdev(pnl_list) if len(pnl_list) > 1 else 1
            result.sharpe = round(avg / std * math.sqrt(252), 2) if std > 0 else 0

    result.monthly_pnl = pnl_by_month
    return result

# ── Main backtest run ─────────────────────────────────────────────
def run_backtest():
    print("\n" + "="*65)
    print("  SENTINEL-X 5-YEAR BACKTEST")
    print("  Strategy: VIX Options Strategy")
    print("  Period: Apr 2021 - Apr 2026")
    print("="*65)

    end_date = date.today()
    start_date = date(2021, 4, 1)

    all_results = []
    for symbol, config in INSTRUMENTS.items():
        result = backtest_instrument(symbol, config, start_date, end_date)
        all_results.append(result)
        time.sleep(1)

    # ── Print Report ──────────────────────────────────────────────
    print("\n" + "="*65)
    print("  BACKTEST RESULTS SUMMARY")
    print("="*65)

    total_pnl = 0
    total_trades = 0

    for r in all_results:
        if r.total_trades == 0:
            continue
        print(f"\n📊 {r.symbol}")
        print(f"   Trades:        {r.total_trades}")
        print(f"   Win Rate:      {r.win_rate}%")
        print(f"   Total P&L:    {'+'if r.total_pnl>0 else ''}₹{r.total_pnl:,.0f}")
        print(f"   Avg Win:       ₹{r.avg_win:,.0f}")
        print(f"   Avg Loss:     -₹{r.avg_loss:,.0f}")
        print(f"   Profit Factor: {r.profit_factor}")
        print(f"   Max Drawdown:  {r.max_drawdown}%")
        print(f"   Sharpe Ratio:  {r.sharpe}")
        total_pnl += r.total_pnl
        total_trades += r.total_trades

    print("\n" + "="*65)
    print("  COMBINED PORTFOLIO RESULTS")
    print("="*65)
    print(f"  Total Trades:  {total_trades}")
    print(f"  Total P&L:    {'+'if total_pnl>0 else ''}₹{total_pnl:,.0f}")
    print(f"  Capital Used:  ₹5,00,000")
    print(f"  Return:        {round(total_pnl/500000*100,1)}%")

    # Save results
    report = {
        "generated": datetime.now().isoformat(),
        "period": "2021-04-01 to 2026-04-19",
        "strategy": "VIX Options Strategy",
        "results": [
            {
                "symbol": r.symbol,
                "total_trades": r.total_trades,
                "wins": r.wins,
                "losses": r.losses,
                "win_rate": r.win_rate,
                "total_pnl": round(r.total_pnl, 2),
                "avg_win": r.avg_win,
                "avg_loss": r.avg_loss,
                "profit_factor": r.profit_factor,
                "max_drawdown": r.max_drawdown,
                "sharpe": r.sharpe,
                "monthly_pnl": r.monthly_pnl,
            }
            for r in all_results if r.total_trades > 0
        ]
    }

    import pathlib
    pathlib.Path("data").mkdir(exist_ok=True)
    pathlib.Path("data/backtest_report.json").write_text(
        json.dumps(report, indent=2)
    )
    print("\n  Report saved: data/backtest_report.json")
    print("="*65)
    return report

if __name__ == "__main__":
    run_backtest()
