"""
Sentinel-X :: Calibrated Walk-Forward Backtest v5

CALIBRATED FROM REAL TRADE (24 Apr 2026):
  NIFTY PE 24100 | Buy above 168.65 | SL 110
  T1=186 (+10.3%) | T2=220 (+30.4%) | T3=253 (+50.1%)

KEY FIXES:
  1. Multi-target partial exit (T1=50% qty, T2=30% qty, T3=20% qty)
  2. SL calibrated at 35% (wide, matches real trade structure)
  3. Breakout entry — only enter if bar opens above prev-close (momentum)
  4. Min ₹800 profit filter — skip signals where T1 profit < ₹800
  5. NIFTY lot size = 65, BANKNIFTY = 30 (confirmed)
  6. PF gate removed from entry (was blocking all trades) — applied to
     lot sizing instead (reduce size when PF < 1.35)
  7. yfinance 7-year data for proper independent windows
"""
import asyncio
import threading
import numpy as np
import pandas as pd
from datetime import datetime, timedelta
from loguru import logger

try:
    import yfinance as yf
except ImportError:
    import subprocess, sys
    subprocess.check_call([sys.executable,"-m","pip","install",
                           "yfinance","--break-system-packages","-q"])
    import yfinance as yf

# ── Config ─────────────────────────────────────────────────────────────────
SYMBOLS      = ["NIFTY", "BANKNIFTY"]
STRATEGY     = "vix_options_strategy"
IN_SAMPLE    = 252
OUT_SAMPLE   = 63
WINDOWS      = 8
FETCH_YEARS  = 7
BASE_CAPITAL = 100_000

# ── Trade structure (calibrated from real trade) ────────────────────────────
SL_PCT      = 0.35    # 35%  — wide, protects against intraday noise
T1_PCT      = 0.103   # 10.3% first target — quick book, ensures min profit
T2_PCT      = 0.304   # 30.4% second target
T3_PCT      = 0.501   # 50.1% home run

# Partial exit quantities (fractions of position)
T1_FRAC     = 0.50    # book 50% at T1
T2_FRAC     = 0.30    # book 30% at T2
T3_FRAC     = 0.20    # book remaining 20% at T3 or EOD

MIN_PROFIT_PER_TRADE = 800   # ₹ — skip signal if T1 P&L < this

# MTM
MTM_TARGET_PCT  = 0.03   # 3% of capital → close session
PF_LOOKBACK     = 20
MIN_PF_LOT_FULL = 1.35   # PF above this → full lots
MAX_LOTS        = 5

YFINANCE_TICKERS = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK"}
LOT_SIZES        = {"NIFTY": 65, "BANKNIFTY": 30}   # current lot sizes

BROKERAGE    = 40.0
STT_PCT      = 0.0005
SLIPPAGE_PCT = 0.001

PARAM_GRID = {
    "min_adx_filter":  [18, 22, 26],
    "min_confidence":  [0.55, 0.62, 0.70],
}
# ───────────────────────────────────────────────────────────────────────────

_DATA_CACHE: dict = {}
_bar_ctx    = threading.local()
_window_ctx = threading.local()


# ── Profit calculation helpers ──────────────────────────────────────────────
def lot_size(symbol: str) -> int:
    base = symbol.upper().replace(" ","")
    for k, v in LOT_SIZES.items():
        if k in base: return v
    return 75


def t1_profit(entry_opt: float, symbol: str) -> float:
    """Profit in ₹ from T1 exit (50% of position)."""
    ls   = lot_size(symbol)
    qty  = ls * 1   # 1 base lot
    gain = entry_opt * T1_PCT
    return gain * qty * T1_FRAC


# ── Profit lock levels (from dynamic_params) ──────────────────────────────
# (gain_trigger_pct, locked_sl_as_fraction_of_entry)
# Regime-aware: wider gaps in higher VIX so normal chop doesn't stop us out
PROFIT_LOCK_LEVELS = {
    "NORMAL":   [(0.08, 1.00), (0.15, 1.07), (0.22, 1.14)],
    "ELEVATED": [(0.10, 1.00), (0.18, 1.08), (0.26, 1.16)],
    "HIGH":     [(0.12, 1.00), (0.20, 1.10), (0.30, 1.18)],
}


def get_locked_sl(entry_opt: float, current_opt: float,
                  original_sl: float, vix_regime: str) -> float:
    """
    Return the most protective SL given how far the option has moved.
    Once a lock level triggers, SL can only move UP (never back down).

    Example (NORMAL regime):
      +8%  hit → SL moves to entry       (breakeven)
      +15% hit → SL moves to entry×1.07  (lock 7%)
      +22% hit → SL moves to entry×1.14  (lock 14%)
    """
    levels = PROFIT_LOCK_LEVELS.get(vix_regime, PROFIT_LOCK_LEVELS["NORMAL"])
    locked_sl = original_sl   # start with original SL
    gain_pct  = (current_opt - entry_opt) / entry_opt

    for trigger_pct, sl_frac in levels:
        if gain_pct >= trigger_pct:
            locked_sl = max(locked_sl, round(entry_opt * sl_frac, 2))

    return locked_sl


def multi_target_exit(entry_opt, entry_idx, bar_high, bar_low,
                       bar_close, sl, t1, t2, t3, opt_type,
                       total_qty: int, vix_regime: str = "NORMAL"):
    """
    Multi-target intraday exit with PROFIT LOCKING.

    Simulates intraday price path in 4 steps (open → peak → trough → close)
    to check SL / profit-lock SL / T1 / T2 / T3 in realistic order.

    Returns (total_pnl, exit_reason, avg_exit_price)
    """
    DELTA     = 0.5
    direction = -1.0 if opt_type == "PE" else 1.0

    def opt_at_idx(idx_price):
        return round(max(1., entry_opt + direction * DELTA * (idx_price - entry_idx)), 2)

    def idx_for_opt(opt_target):
        """Index move required to reach an option price target."""
        return abs(opt_target - entry_opt) / DELTA

    # Favourable and adverse index moves this session
    if opt_type == "PE":
        peak_opt    = opt_at_idx(entry_idx - (entry_idx - bar_low))   # max gain (idx falls)
        trough_opt  = opt_at_idx(entry_idx + (bar_high - entry_idx))  # max loss (idx rises)
        adverse_mv  = bar_high - entry_idx
        favor_mv    = entry_idx - bar_low
    else:
        peak_opt    = opt_at_idx(entry_idx + (bar_high - entry_idx))
        trough_opt  = opt_at_idx(entry_idx - (entry_idx - bar_low))
        adverse_mv  = entry_idx - bar_low
        favor_mv    = bar_high - entry_idx

    # Effective SL after profit locking at peak
    locked_sl = get_locked_sl(entry_opt, peak_opt, sl, vix_regime)
    # Reverse move that would trigger locked SL
    locked_sl_hit = (peak_opt - trough_opt) >= (peak_opt - locked_sl)

    # ── Case 1: Original SL hit before any gain ───────────────────────────
    idx_sl = idx_for_opt(sl)
    if adverse_mv >= idx_sl and favor_mv < idx_for_opt(t1):
        return (sl - entry_opt) * total_qty, "SL", sl

    # ── Case 2: Locked SL triggered (after partial gain then reversal) ────
    if locked_sl_hit and locked_sl > sl:
        reason = "LOCK_SL_BE" if locked_sl <= entry_opt * 1.001 else "LOCK_SL_PROFIT"
        pnl = (locked_sl - entry_opt) * total_qty
        return pnl, reason, locked_sl

    # ── Case 3: Partial target exits ─────────────────────────────────────
    q1 = round(total_qty * T1_FRAC)
    q2 = round(total_qty * T2_FRAC)
    q3 = total_qty - q1 - q2
    eod_opt = opt_at_idx(bar_close)

    if favor_mv >= idx_for_opt(t3):
        pnl    = (t1-entry_opt)*q1 + (t2-entry_opt)*q2 + (t3-entry_opt)*q3
        reason = "T3"
    elif favor_mv >= idx_for_opt(t2):
        pnl    = (t1-entry_opt)*q1 + (t2-entry_opt)*q2 + (eod_opt-entry_opt)*q3
        reason = "T2+EOD"
    elif favor_mv >= idx_for_opt(t1):
        pnl    = (t1-entry_opt)*q1 + (eod_opt-entry_opt)*(total_qty-q1)
        reason = "T1+EOD"
    else:
        pnl    = (eod_opt - entry_opt) * total_qty
        reason = "EOD"

    avg_exit = entry_opt + pnl / max(total_qty, 1)
    return pnl, reason, round(avg_exit, 2)


def opt_cost(entry_opt, exit_opt, qty):
    t = (entry_opt + exit_opt) * qty
    return round(BROKERAGE + t * STT_PCT + t * SLIPPAGE_PCT, 2)


def rolling_pf(trades, n=PF_LOOKBACK):
    recent = trades[-n:] if len(trades) >= n else trades
    if len(recent) < 3: return 2.0
    gw = sum(t["pnl"] for t in recent if t["pnl"] > 0)
    gl = abs(sum(t["pnl"] for t in recent if t["pnl"] <= 0))
    return round(gw / gl, 2) if gl > 0 else 2.0


def dynamic_lots(equity, base_capital, rpf):
    scale = equity / base_capital
    lots  = max(1, min(MAX_LOTS, int(scale)))
    # Reduce to 1 if PF is poor
    if rpf < MIN_PF_LOT_FULL:
        lots = max(1, lots - 1)
    return lots


# ── Indicators ──────────────────────────────────────────────────────────────
def add_indicators(df):
    c, h, lo = (df[x].astype(float) for x in ["close","high","low"])
    df["EMA9"]  = c.ewm(span=9,  adjust=False).mean()
    df["EMA21"] = c.ewm(span=21, adjust=False).mean()
    d = c.diff()
    g = d.clip(lower=0).ewm(span=14,adjust=False).mean()
    l = (-d.clip(upper=0)).ewm(span=14,adjust=False).mean()
    df["RSI"] = (100 - 100/(1 + g/l.replace(0,np.nan))).fillna(50)
    tr = pd.concat([(h-lo),(h-c.shift()).abs(),(lo-c.shift()).abs()],axis=1).max(axis=1)
    df["ATR"] = tr.ewm(span=14,adjust=False).mean()
    pdm = (h.diff()).clip(lower=0); ndm = (-lo.diff()).clip(lower=0)
    ps  = pdm.where(pdm>ndm,0.).ewm(span=14,adjust=False).mean()
    ns  = ndm.where(ndm>pdm,0.).ewm(span=14,adjust=False).mean()
    a14 = tr.ewm(span=14,adjust=False).mean()
    pdi = 100*ps/a14.replace(0,np.nan); ndi = 100*ns/a14.replace(0,np.nan)
    dx  = 100*(pdi-ndi).abs()/(pdi+ndi).replace(0,np.nan)
    df["ADX"]  = dx.ewm(span=14,adjust=False).mean().fillna(20)
    df["VWAP"] = (h+lo+c)/3
    lr = np.log(c/c.shift(1))
    df["vix"] = (lr.rolling(20).std()*np.sqrt(252)*100).fillna(15).clip(8,40)
    return df


def install_expiry_patch():
    import core.strategy_engine as _se
    def _bt_expiry(symbol):
        ref = getattr(_bar_ctx,"date",None) or datetime.now()
        d   = (3 - ref.weekday()) % 7
        if d < 3: d += 7
        exp = ref + timedelta(days=d)
        return exp.strftime("%d%b%y").upper(),(exp.date()-ref.date()).days
    _se._get_expiry_info = _bt_expiry


async def prefetch_yfinance(symbol):
    ticker = YFINANCE_TICKERS.get(symbol)
    if not ticker: return None
    try:
        loop = asyncio.get_event_loop()
        raw  = await loop.run_in_executor(
            None,
            lambda: yf.download(ticker, period=f"{FETCH_YEARS}y",
                                 interval="1d", progress=False, auto_adjust=True)
        )
        if raw is None or len(raw) == 0: return None
        df = raw.reset_index()
        df.columns = [c.lower() if isinstance(c,str) else c[0].lower() for c in df.columns]
        df["date"] = pd.to_datetime(df["date"])
        df = df.sort_values("date").reset_index(drop=True)
        df = add_indicators(df)
        _DATA_CACHE[symbol] = df
        logger.info(f"[Prefetch] {symbol}: {len(df)} bars "
                    f"({str(df['date'].min())[:10]}→{str(df['date'].max())[:10]})")
        return df
    except Exception as e:
        logger.error(f"[Prefetch] {symbol}: {e}"); return None


# ── Patched run() ───────────────────────────────────────────────────────────
def patch_run(backtest_engine):

    async def patched_run(strategy_name, symbol, params=None,
                          days_back=60, interval="5minute",
                          capital=BASE_CAPITAL):
        from core.strategy_engine import STRATEGY_REGISTRY
        from backtesting.backtest_engine import BacktestResult
        from config.settings import settings

        result = BacktestResult(strategy_name, symbol, params or {})
        cls = STRATEGY_REGISTRY.get(strategy_name)
        if not cls: return result
        defaults = cls().default_params() if hasattr(cls,"default_params") else {}
        strategy = cls(params={**defaults, **(params or {})})

        if symbol not in _DATA_CACHE: return result

        df_full = _DATA_CACHE[symbol]
        sd = getattr(_window_ctx,"start_date",None)
        ed = getattr(_window_ctx,"end_date",  None)

        if sd is not None and ed is not None:
            df = df_full[
                (df_full["date"] >= pd.Timestamp(sd)) &
                (df_full["date"] <= pd.Timestamp(ed))
            ].reset_index(drop=True)
        else:
            cutoff = df_full["date"].max() - pd.Timedelta(days=days_back)
            df     = df_full[df_full["date"] >= cutoff].reset_index(drop=True)

        if len(df) < 20: return result

        p_min_adx  = float(params.get("min_adx_filter", 18)   if params else 18)
        p_min_conf = float(params.get("min_confidence", 0.55)  if params else 0.55)

        equity  = float(capital)
        rr_min  = getattr(settings, "reward_risk_ratio", 1.0)
        result.equity_curve.append(equity)
        day_pnl = 0.0
        ls      = lot_size(symbol)

        for i in range(min(30, len(df)-1), len(df)):
            bar    = df.iloc[i]
            hist   = df.iloc[:i+1].copy()
            bar_dt = pd.Timestamp(bar["date"]).to_pydatetime()
            if bar_dt.weekday() >= 5: continue

            # Reset MTM at new day
            if i > 0:
                prev_dt = pd.Timestamp(df.iloc[i-1]["date"]).to_pydatetime()
                if bar_dt.date() != prev_dt.date():
                    day_pnl = 0.0

            # MTM already hit today → skip
            if day_pnl >= equity * MTM_TARGET_PCT:
                continue

            _bar_ctx.date = bar_dt
            entry_idx = float(bar.get("open", bar["close"]))
            bar_vix   = float(bar.get("vix", 15.0))

            context = {
                "vix":            bar_vix,
                "vix_regime":     "HIGH" if bar_vix>20 else
                                  "ELEVATED" if bar_vix>17 else "NORMAL",
                "iv_rank":        min(100, bar_vix*4),
                "spot_price":     entry_idx,
                "is_expiry_day":  bar_dt.weekday() == 3,
                "sector_heatmap": {},
                "symbol":         symbol,
            }

            try:
                signal = await strategy.generate_signal(symbol, hist, context)
            except Exception as e:
                logger.debug(f"[BT] bar {i}: {e}"); continue

            if not signal or signal.risk_reward < rr_min: continue

            sig_adx  = float(signal.indicators.get("adx",0)) if signal.indicators else 0
            sig_conf = float(getattr(signal,"confidence",0.5))
            if sig_adx < p_min_adx or sig_conf < p_min_conf: continue

            # ── Calibrated SL / 3 targets ─────────────────────────────────
            entry_opt  = float(signal.entry_price)
            sl_opt     = round(entry_opt * (1 - SL_PCT))
            t1_opt     = round(entry_opt * (1 + T1_PCT))
            t2_opt     = round(entry_opt * (1 + T2_PCT))
            t3_opt     = round(entry_opt * (1 + T3_PCT))

            # ── Min profit filter (₹800 at T1 with 1 lot) ────────────────
            t1_pnl_1lot = (t1_opt - entry_opt) * ls * T1_FRAC
            if t1_pnl_1lot < MIN_PROFIT_PER_TRADE:
                logger.debug(f"[BT] {bar_dt.date()} skip — T1 profit "
                             f"₹{t1_pnl_1lot:.0f} < ₹{MIN_PROFIT_PER_TRADE}")
                continue

            # ── Dynamic lot sizing ────────────────────────────────────────
            rpf  = rolling_pf(result.trades)
            lots = dynamic_lots(equity, capital, rpf)
            qty  = lots * ls
            opt_type = getattr(signal,"option_type","CE")

            # ── Multi-target exit ─────────────────────────────────────────
            pnl, exit_reason, avg_exit = multi_target_exit(
                entry_opt, entry_idx,
                float(bar["high"]), float(bar["low"]), float(bar["close"]),
                sl_opt, t1_opt, t2_opt, t3_opt,
                opt_type, qty,
                vix_regime=context["vix_regime"],
            )
            cost = opt_cost(entry_opt, avg_exit, qty)
            net  = pnl - cost
            day_pnl += net

            # MTM check
            if day_pnl >= equity * MTM_TARGET_PCT:
                exit_reason += "+MTM"

            result.trades.append({
                "symbol":          signal.symbol,
                "action":          "BUY",
                "entry":           entry_opt,
                "sl":              sl_opt,
                "t1": t1_opt, "t2": t2_opt, "t3": t3_opt,
                "exit_price":      round(avg_exit, 2),
                "exit_reason":     exit_reason,
                "quantity":        qty,
                "lots":            lots,
                "opt_type":        opt_type,
                "pnl":             round(pnl,  2),
                "pnl_after_costs": round(net,  2),
                "pnl_pct":         round(net/equity*100, 4),
                "rolling_pf":      rpf,
                "adx":             sig_adx,
                "confidence":      sig_conf,
                "t1_profit_1lot":  round(t1_pnl_1lot, 2),
                "entry_time":      str(bar_dt.date()),
                "exit_time":       str(bar_dt.date()),
            })
            equity += net
            result.equity_curve.append(equity)

        result.equity_curve.append(equity)

        # Extra stats
        if result.trades:
            avg_net = result.net_pnl_after_costs / result.total_trades
            mtm_hits = sum(1 for t in result.trades if "MTM" in t.get("exit_reason",""))
            t1_hits  = sum(1 for t in result.trades if "T1" in t.get("exit_reason",""))
            t2_hits  = sum(1 for t in result.trades if "T2" in t.get("exit_reason",""))
            t3_hits  = sum(1 for t in result.trades if "T3" in t.get("exit_reason",""))
            sl_hits   = sum(1 for t in result.trades if t.get("exit_reason","")=="SL")
            lock_hits = sum(1 for t in result.trades if "LOCK_SL" in t.get("exit_reason",""))
            result._extra = {
                "avg_net_per_trade": round(avg_net,2),
                "mtm_exits":  mtm_hits,
                "t1_exits":   t1_hits,
                "t2_exits":   t2_hits,
                "t3_exits":   t3_hits,
                "sl_exits":   sl_hits,
                "lock_exits": lock_hits,
            }
        else:
            result._extra = {}

        logger.info(
            f"[BT] {symbol} "
            f"({str(getattr(_window_ctx,'start_date','?'))[:10]}→"
            f"{str(getattr(_window_ctx,'end_date','?'))[:10]}): "
            f"Tr={result.total_trades} WR={result.win_rate:.1f}% "
            f"PF={result.profit_factor:.2f} "
            f"AvgNet=₹{result._extra.get('avg_net_per_trade',0):,.0f} "
            f"PnL=₹{result.net_pnl_after_costs:,.0f} DD={result.max_drawdown:.1f}%"
        )
        return result

    backtest_engine.run = patched_run


def patch_walk_forward(backtest_engine):

    async def patched_wf(strategy_name, symbol, param_grid,
                          in_sample_days=30, out_sample_days=10, windows=4):
        from backtesting.backtest_engine import BacktestEngine

        if symbol not in _DATA_CACHE:
            return {"windows":[], "recommendation":{}}
        df = _DATA_CACHE[symbol]; n = len(df)
        results = []; combos = BacktestEngine._expand_grid(param_grid)
        logger.info(f"[WF] {symbol}: {len(combos)} combos × {windows} windows")

        for w in range(windows):
            oos_end_i   = n - 1 - w * out_sample_days
            oos_start_i = oos_end_i - out_sample_days + 1
            in_end_i    = oos_start_i - 1
            in_start_i  = max(0, in_end_i - in_sample_days + 1)
            if in_start_i >= in_end_i or oos_start_i > oos_end_i or oos_end_i >= n:
                continue

            isd=df.iloc[in_start_i]["date"]; ied=df.iloc[in_end_i]["date"]
            osd=df.iloc[oos_start_i]["date"]; oed=df.iloc[oos_end_i]["date"]
            logger.info(f"[WF] W{w+1}: IS {str(isd)[:10]}→{str(ied)[:10]} | "
                        f"OOS {str(osd)[:10]}→{str(oed)[:10]}")

            best_params, best_pnl = None, float("-inf")
            for params in combos:
                _window_ctx.start_date = isd; _window_ctx.end_date = ied
                r = await backtest_engine.run(strategy_name, symbol, params=params,
                                              days_back=in_sample_days+5)
                if r.net_pnl_after_costs > best_pnl and r.net_pnl_after_costs > 0:
                    best_pnl = r.net_pnl_after_costs; best_params = params

            if not best_params:
                logger.info(f"[WF] W{w+1}: no profitable IS params"); continue

            _window_ctx.start_date = osd; _window_ctx.end_date = oed
            oos = await backtest_engine.run(strategy_name, symbol, params=best_params,
                                            days_back=out_sample_days+5)
            ex  = getattr(oos,"_extra",{})
            results.append({
                "window":            w+1,
                "is_period":         f"{str(isd)[:10]} → {str(ied)[:10]}",
                "oos_period":        f"{str(osd)[:10]} → {str(oed)[:10]}",
                "best_params":       best_params,
                "in_sample_pnl":     best_pnl,
                "oos_pnl":           oos.net_pnl_after_costs,
                "oos_win_rate":      oos.win_rate,
                "oos_profit_factor": oos.profit_factor,
                "oos_sharpe":        oos.sharpe_ratio,
                "oos_trades":        oos.total_trades,
                "oos_drawdown":      oos.max_drawdown,
                "avg_net_per_trade": ex.get("avg_net_per_trade",0),
                "sl_exits":          ex.get("sl_exits",0),
                "lock_exits":        ex.get("lock_exits",0),
                "t1_exits":          ex.get("t1_exits",0),
                "t2_exits":          ex.get("t2_exits",0),
                "t3_exits":          ex.get("t3_exits",0),
                "mtm_exits":         ex.get("mtm_exits",0),
                "is_robust":         oos.net_pnl_after_costs > 0,
            })

        if results:
            best = max(results, key=lambda x: x["oos_pnl"])
            backtest_engine._save_strategy_params(strategy_name, best["best_params"])

        return {"windows": results, "recommendation": results[-1] if results else {}}

    backtest_engine.walk_forward = patched_wf


def patch_fetch(backtest_engine):
    original = backtest_engine._fetch_angel
    async def patched(symbol, interval="5minute", days_back=3):
        if symbol in _DATA_CACHE:
            df = _DATA_CACHE[symbol].copy()
            cutoff = df["date"].max()-pd.Timedelta(days=days_back)
            s = df[df["date"]>=cutoff].set_index("date")
            s.index.name = "timestamp"; return s
        return await original(symbol, interval, days_back)
    backtest_engine._fetch_angel = patched


# ── Result printer ──────────────────────────────────────────────────────────
def print_result(symbol, result):
    print(f"\n{'═'*75}")
    print(f"  {symbol} — Walk-Forward Results  (Calibrated: SL=35% T1=10% T2=30% T3=50%)")
    print(f"{'═'*75}")
    windows = result.get("windows",[])
    if not windows:
        print("  No profitable IS windows found."); return

    pnls = [w["oos_pnl"]          for w in windows]
    wrs  = [w["oos_win_rate"]      for w in windows]
    pfs  = [w["oos_profit_factor"] for w in windows]
    sh   = [w["oos_sharpe"]        for w in windows]
    dds  = [w["oos_drawdown"]      for w in windows]
    avg_nets = [w["avg_net_per_trade"] for w in windows]
    rb   = [w for w in windows if w["is_robust"]]
    avg  = lambda lst: sum(lst)/max(len(lst),1)

    print(f"  Windows completed    : {len(windows)}/{WINDOWS}")
    print(f"  Robust (OOS +ve)     : {len(rb)}/{len(windows)}")
    print(f"  Total OOS P&L        : ₹{sum(pnls):,.0f}")
    print(f"  Avg OOS P&L / qtr    : ₹{avg(pnls):,.0f}")
    print(f"  Avg Win Rate         : {avg(wrs):.1f}%")
    print(f"  Avg Profit Factor    : {avg(pfs):.2f}   (target ≥1.35)")
    print(f"  Avg Sharpe           : {avg(sh):.2f}")
    print(f"  Avg Max Drawdown     : {avg(dds):.1f}%")
    print(f"  Avg Net/trade        : ₹{avg(avg_nets):,.0f}  (target ≥₹800)")

    rec = result.get("recommendation",{})
    if rec:
        bp = rec.get("best_params",{})
        print(f"\n  ★ Best params: adx≥{bp.get('min_adx_filter')} | "
              f"conf≥{bp.get('min_confidence')}")
        print(f"    OOS P&L ₹{rec.get('oos_pnl',0):,.0f} | "
              f"WR {rec.get('oos_win_rate',0):.1f}% | "
              f"PF {rec.get('oos_profit_factor',0):.2f} | "
              f"Avg ₹{rec.get('avg_net_per_trade',0):,.0f}/trade")

    print(f"\n  {'W':3}  {'OOS Period':>23}  {'P&L':>10}  {'WR':>5}  {'PF':>5}  "
          f"{'Avg₹':>7}  {'SL':>3}  {'T1':>3}  {'T2':>3}  {'T3':>3}  {'MTM':>3}  Params")
    print(f"  {'─'*3}  {'─'*23}  {'─'*10}  {'─'*5}  {'─'*5}  {'─'*7}  {'─'*3}  "
          f"{'─'*3}  {'─'*3}  {'─'*3}  {'─'*3}")
    for w in windows:
        flag = "✓" if w["is_robust"] else "✗"
        bp   = w["best_params"]
        print(
            f"  W{w['window']:02d}{flag}  "
            f"{w.get('oos_period',''):>23}  "
            f"₹{w['oos_pnl']:>9,.0f}  "
            f"{w['oos_win_rate']:>4.1f}%  "
            f"{w['oos_profit_factor']:>5.2f}  "
            f"₹{w['avg_net_per_trade']:>6,.0f}  "
            f"{w['sl_exits']:>3}  "
            f"{w.get('lock_exits',0):>3}  "
            f"{w['t1_exits']:>3}  "
            f"{w['t2_exits']:>3}  "
            f"{w['t3_exits']:>3}  "
            f"{w['mtm_exits']:>3}  "
            f"adx={bp.get('min_adx_filter')} conf={bp.get('min_confidence')}"
        )


async def run():
    from core.execution_engine import execution_engine
    from data.models import init_db
    from core.market_data import market_data
    from backtesting.backtest_engine import backtest_engine

    await init_db(); await market_data.start(); await execution_engine.start()
    broker = execution_engine._active_broker
    if not broker: logger.error("Broker is None"); return
    await backtest_engine.set_broker(broker)

    install_expiry_patch()
    patch_fetch(backtest_engine)
    patch_run(backtest_engine)
    patch_walk_forward(backtest_engine)

    print("\n"+"="*75)
    print("  Step 1 — Fetching 7-year data via yfinance")
    print("="*75)
    for sym in SYMBOLS:
        df = await prefetch_yfinance(sym)
        if df is not None:
            print(f"  {sym:15s}: {len(df)} bars "
                  f"({str(df['date'].min())[:10]}→{str(df['date'].max())[:10]})")
        else:
            print(f"  {sym:15s}: FAILED")

    n_combos = 1
    for v in PARAM_GRID.values(): n_combos *= len(v)

    print("\n"+"="*75)
    print(f"  Step 2 — Walk-Forward  ({n_combos} combos × {WINDOWS} windows)")
    print(f"  Capital=₹{BASE_CAPITAL:,.0f} | MTM={MTM_TARGET_PCT*100:.0f}% | "
          f"Min profit/trade=₹{MIN_PROFIT_PER_TRADE}")
    print(f"  Trade structure: SL={SL_PCT*100:.0f}% | "
          f"T1={T1_PCT*100:.1f}%(50%) | T2={T2_PCT*100:.1f}%(30%) | T3={T3_PCT*100:.1f}%(20%)")
    print("="*75)

    for sym in SYMBOLS:
        if sym not in _DATA_CACHE:
            print(f"\n  Skipping {sym}"); continue
        print(f"\n  Running {sym} ...")
        try:
            res = await backtest_engine.walk_forward(
                strategy_name   = STRATEGY,
                symbol          = sym,
                param_grid      = PARAM_GRID,
                in_sample_days  = IN_SAMPLE,
                out_sample_days = OUT_SAMPLE,
                windows         = WINDOWS,
            )
            print_result(sym, res)
        except Exception as e:
            logger.error(f"[{sym}] {e}")
            import traceback; traceback.print_exc()

    await market_data.stop()
    print(f"\n{'='*75}")
    print("  Done. Best params → strategies/")
    print(f"{'='*75}\n")


if __name__ == "__main__":
    asyncio.run(run())
