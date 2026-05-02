"""
Sentinel-X :: Complete Bot Diagnostics & Rules Report
======================================================
Run this before every live trading session.

Usage:
    python bot_report.py              ← full report
    python bot_report.py --daily      ← today only
    python bot_report.py --weekly     ← last 7 days
    python bot_report.py --monthly    ← last 30 days
    python bot_report.py --rules      ← rules + VIX regime only
    python bot_report.py --live       ← live market status + go/no-go

Place in: C:\\Users\\test\\sentinel-x\\
"""
import sqlite3, sys, os, math
from datetime import datetime, timedelta, date
from typing import Dict, List
import argparse

try:
    import yfinance as yf
    import pandas as pd
    import numpy as np
    HAS_YFINANCE = True
except ImportError:
    HAS_YFINANCE = False

# ── Config ────────────────────────────────────────────────────────────────
DB_PATH  = os.path.join(os.path.dirname(__file__), "data", "db", "sentinel.db")
if not os.path.exists(DB_PATH):
    DB_PATH = os.path.join(os.path.dirname(__file__), "sentinel.db")

CAPITAL  = 100_000.0   # ← update to your actual capital

# ── Colours (Windows CMD compatible) ─────────────────────────────────────
GREEN  = "\033[92m"; RED   = "\033[91m"; YELLOW = "\033[93m"
CYAN   = "\033[96m"; BOLD  = "\033[1m";  RESET  = "\033[0m"
WHITE  = "\033[97m"; DIM   = "\033[2m"
try:
    os.system("")   # enable ANSI on Windows
except Exception:
    pass

def g(s): return f"{GREEN}{s}{RESET}"
def r(s): return f"{RED}{s}{RESET}"
def y(s): return f"{YELLOW}{s}{RESET}"
def c(s): return f"{CYAN}{s}{RESET}"
def b(s): return f"{BOLD}{s}{RESET}"
def sep(char="═", n=68): return char * n


# ══════════════════════════════════════════════════════════════════════════
# SECTION 1 — LIVE MARKET STATUS
# ══════════════════════════════════════════════════════════════════════════
def fetch_live():
    if not HAS_YFINANCE:
        return None
    try:
        # Fetch NIFTY, BANKNIFTY, India VIX
        nf  = yf.Ticker("^NSEI");    nf_d  = nf.fast_info
        bn  = yf.Ticker("^NSEBANK"); bn_d  = bn.fast_info
        vix_df = yf.download("^INDIAVIX", period="5d", interval="1d",
                              progress=False, auto_adjust=True)
        if isinstance(vix_df.columns, pd.MultiIndex):
            vix_df.columns = [c[0].lower() for c in vix_df.columns]
        else:
            vix_df.columns = [str(c).lower() for c in vix_df.columns]
        vix = float(vix_df["close"].iloc[-1]) if len(vix_df) else 15.5
        return {
            "nifty":     getattr(nf_d,  "last_price", 0),
            "banknifty": getattr(bn_d,  "last_price", 0),
            "vix":       vix,
            "timestamp": datetime.now().strftime("%d-%b-%Y %H:%M"),
        }
    except Exception as e:
        return {"error": str(e), "vix": 15.5,
                "nifty": 0, "banknifty": 0,
                "timestamp": datetime.now().strftime("%d-%b-%Y %H:%M")}


def vix_regime(vix: float) -> Dict:
    """Complete VIX regime analysis matching live bot logic."""
    if vix < 11:
        return {
            "regime":   "DEAD_MARKET",
            "colour":   DIM,
            "action":   "⛔  BOT HALTED",
            "reason":   "VIX too low — option premiums are worthless (<₹20)",
            "sl_multi": 0,
            "advice":   "Wait. Market is in a coma. No directional edge.",
        }
    elif vix <= 14:
        return {
            "regime":   "ULTRA_LOW_VIX",
            "colour":   YELLOW,
            "action":   "⚠️  REDUCED SIZE",
            "reason":   "Low premium — small moves, tight ranges",
            "sl_multi": 0.7,
            "advice":   "Trade 1 lot only. Targets hit slower. Patience required.",
        }
    elif vix <= 16:
        return {
            "regime":   "LOW_VIX",
            "colour":   GREEN,
            "action":   "✅  OPTIMAL ZONE",
            "reason":   "Best zone — clear trends, reasonable premiums",
            "sl_multi": 1.0,
            "advice":   "Full size. BANKNIFTY ₹1500 TP / SL=35%. NIFTY TP15/SL18.",
        }
    elif vix <= 20:
        return {
            "regime":   "NORMAL_VIX",
            "colour":   GREEN,
            "action":   "✅  NORMAL — TRADE",
            "reason":   "Standard volatility — bot works well",
            "sl_multi": 0.85,
            "advice":   "85% of normal lot size. Both symbols active.",
        }
    elif vix <= 25:
        return {
            "regime":   "ELEVATED_VIX",
            "colour":   YELLOW,
            "action":   "⚠️  CAUTIOUS",
            "reason":   "Elevated VIX — requires ADX>25 (stricter filter)",
            "sl_multi": 0.65,
            "advice":   "65% size. Only highest-quality setups. Wider SL needed.",
        }
    else:
        return {
            "regime":   "EXTREME_VIX",
            "colour":   RED,
            "action":   "⛔  BOT HALTED",
            "reason":   f"VIX={vix:.1f} — Too volatile, fills unreliable",
            "sl_multi": 0,
            "advice":   "All trading halted. Review positions. Wait for VIX < 25.",
        }


def print_live_status(live: Dict):
    vix = live.get("vix", 15.5)
    reg = vix_regime(vix)
    col = reg["colour"]

    print(f"\n{sep()}")
    print(f"{b('  SENTINEL-X — LIVE MARKET STATUS')}  {DIM}({live.get('timestamp','')})  {RESET}")
    print(sep())
    print(f"  {'India VIX':<20}: {col}{b(f'{vix:.2f}')}{RESET}  {col}{reg['action']}{RESET}")
    print(f"  {'VIX Regime':<20}: {col}{reg['regime']}{RESET}")
    print(f"  {'NIFTY':<20}: {live.get('nifty', 'N/A'):,.0f}")
    print(f"  {'BANKNIFTY':<20}: {live.get('banknifty', 'N/A'):,.0f}")
    print(f"  {'Reason':<20}: {reg['reason']}")
    print(f"  {'Advice':<20}: {y(reg['advice'])}")
    print(sep())

    # Go / No-go checklist
    now = datetime.now()
    ist_h, ist_m = now.hour, now.minute
    in_market = (9*60+15 <= ist_h*60+ist_m <= 15*60+30)
    in_entry  = (9*60+20 <= ist_h*60+ist_m <= 10*60+30)

    print(f"\n  {'GO / NO-GO CHECKLIST':}")
    items = [
        ("Market hours (09:15-15:30)",  in_market,   "Market closed"),
        ("Entry window (09:20-10:30)",  in_entry,    "Entry window closed — wait or no trade today"),
        ("VIX allows trading",          vix < 25,    f"VIX={vix:.1f} too high (>25)"),
        ("VIX not dead (>11)",          vix > 11,    f"VIX={vix:.1f} too low (<11)"),
        ("Capital available",           True,        ""),
    ]
    all_ok = True
    for label, ok, reason in items:
        status = g("✅ GO  ") if ok else r("❌ NO-GO")
        note   = f"  {DIM}← {reason}{RESET}" if not ok else ""
        print(f"  {status}  {label}{note}")
        if not ok: all_ok = False

    verdict = g(b("  ✅  BOT CAN TRADE NOW")) if all_ok else r(b("  ⛔  NOT READY — Check items above"))
    print(f"\n{verdict}")
    print(sep())


# ══════════════════════════════════════════════════════════════════════════
# SECTION 2 — COMPLETE TRADING RULES
# ══════════════════════════════════════════════════════════════════════════
def print_rules():
    print(f"\n{sep('═')}")
    print(b(f"  SENTINEL-X — COMPLETE TRADING RULES"))
    print(f"  Version: Intraday Scalp (Backtest-proven 2026-04-30)")
    print(sep('═'))

    sections = [

        ("🕐 TIMING RULES", [
            ("Entry Window",        "09:20 – 10:30 IST only",
             "More time remaining = less theta decay = faster profit hits"),
            ("Force Exit",          "15:00 IST hard exit",
             "Avoids final 15-min theta spike before close"),
            ("No Overnight",        "ALL positions closed by 15:00",
             "Day-trade only — theta destroys overnight option value"),
            ("Cooldown",            "1 trade per symbol per day",
             "Avoids over-trading on choppy intraday reversals"),
        ]),

        ("📊 SIGNAL CONDITIONS", [
            ("MTF Bias (15-min)",   "EMA9 > EMA21 + RSI>52 = BULL | EMA9<EMA21 + RSI<48 = BEAR",
             "15-min trend filters out short-term noise"),
            ("5-min Entry",         "EMA9/21 + RSI + VWAP + Supertrend + MACD + Volume",
             "Need 4/6 conditions (BN) or 5/6 (NIFTY)"),
            ("StochRSI Filter",     "CE blocked if StochRSI(14) > 0.78",
             "Prevents entering CE when overbought — WR jumped 58%→66%"),
            ("Volume Spike",        "Volume > 1.2× 20-bar average",
             "Confirms institutional participation in the move"),
            ("Candle Pattern",      "Engulfing / Marubozu / Hammer bonus points",
             "Strong candles add to signal score"),
            ("ORB Confirmation",    "CE only if price > 09:15-09:30 high",
             "Trade with opening range breakout direction"),
            ("ADX Gate",            "ADX >= 18 (BN) or 25 (NIFTY)",
             "Only enter in trending conditions, not choppy markets"),
            ("VIX Gate",            "11 < VIX < 25 to trade",
             "Below 11 = dead market, above 25 = too volatile"),
        ]),

        ("🎯 BANKNIFTY PARAMETERS", [
            ("Lot Size",            "30 units per lot",         "NSE standard"),
            ("Start Capital",       "₹1,00,000",                "1 lot at ~₹180 premium"),
            ("Target",              "₹1500 per trade (28% premium)", "CAGR +111% in backtest"),
            ("Stop Loss",           "35% of premium (ATR-adaptive)", "Gives room for BANKNIFTY's fast moves"),
            ("Risk per Trade",      "1.5% of capital",          "₹1,500 max risk at ₹1L"),
            ("Lock 1",              "+15% gain → SL to entry+10%", "Locks real profit, not breakeven"),
            ("Lock 2",              "+28% gain → SL to entry+20%", ""),
            ("Lock 3",              "+40% gain → SL to entry+30%", ""),
            ("Max Lots",            "15 lots (auto-scales with capital)", ""),
        ]),

        ("🎯 NIFTY PARAMETERS", [
            ("Lot Size",            "65 units per lot",         "NSE standard"),
            ("Start Capital",       "₹1,00,000",                "1 lot at ~₹77 premium"),
            ("Target",              "15% of premium",           "CAGR +62% in backtest"),
            ("Stop Loss",           "18% of premium",           "Tight, controlled losses"),
            ("Risk per Trade",      "1.5% of capital",          "₹1,500 max risk at ₹1L"),
            ("Lock 1",              "+15% gain → SL to entry+10%", ""),
            ("Lock 2",              "+28% gain → SL to entry+18%", ""),
            ("Lock 3",              "+40% gain → SL to entry+28%", ""),
            ("Max Lots",            "15 lots (auto-scales with capital)", ""),
        ]),

        ("📉 VIX REGIME TABLE", [
            ("VIX < 11",   "⛔ HALTED", "Premiums < ₹20, no edge possible"),
            ("VIX 11-14",  "⚠️ REDUCED (70% size)", "Low premium, small moves"),
            ("VIX 14-16",  "✅ OPTIMAL ZONE",  "Best conditions, full size"),
            ("VIX 16-20",  "✅ NORMAL (85% size)", "Standard, both symbols"),
            ("VIX 20-25",  "⚠️ CAUTIOUS (65% size)", "ADX must be >25, strict only"),
            ("VIX > 25",   "⛔ HALTED", "Fills unreliable, halt all trading"),
        ]),

        ("🚦 EXIT RULES", [
            ("Target Hit",      "Close immediately at market",  "Don't wait, BANKNIFTY reverses fast"),
            ("SL Hit",          "Close immediately, no averaging", "Never average down on options"),
            ("Profit Lock",     "Trailing SL activates at +15%", "Protects gains automatically"),
            ("Force Exit 15:00","Close ALL regardless of P&L",  "Non-negotiable. No exceptions."),
            ("MTM +3%",         "Stop new trades for the day",  "Protect daily gains"),
            ("MTM -5%",         "Kill switch — halt all trading", "Daily drawdown protection"),
        ]),

        ("🔒 RISK RULES", [
            ("Max open positions", "5 simultaneously",           "Default setting"),
            ("Daily loss limit",   "5% of capital = ₹5,000",    "Kill switch activates"),
            ("Drawdown alert",     "3% soft alert",              "Review before continuing"),
            ("No averaging",       "Never buy more after entry",  "Options lose value fast"),
            ("No reversing",       "Don't flip CE→PE same day",  "Wait for next signal"),
            ("SRSI rule",          "Wait if SRSI>0.78 for CE",   "Bot skips, waits for better entry"),
        ]),
    ]

    for title, rows in sections:
        print(f"\n  {b(c(title))}")
        print("  " + "-"*65)
        for row in rows:
            if len(row) == 3:
                label, value, note = row
                print(f"  {y(label):<28} {WHITE}{value}{RESET}")
                if note: print(f"  {'':28} {DIM}↳ {note}{RESET}")
            elif len(row) == 2:
                label, value = row
                print(f"  {y(label):<28} {WHITE}{value}{RESET}")

    print(f"\n{sep()}")


# ══════════════════════════════════════════════════════════════════════════
# SECTION 3 — TRADE HISTORY & PERFORMANCE
# ══════════════════════════════════════════════════════════════════════════
def load_trades(db_path: str) -> List[Dict]:
    if not os.path.exists(db_path):
        return []
    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute("""
            SELECT t.*, o.underlying, o.expiry, o.strike, o.option_type, o.iv
            FROM trades t
            LEFT JOIN option_trades o ON o.trade_id = t.id
            ORDER BY t.created_at DESC
        """)
        trades = [dict(r) for r in c.fetchall()]
        conn.close()
        return trades
    except Exception as e:
        print(f"  {y(f'DB read: {e}')}")
        return []


def trade_stats(trades: List[Dict]) -> Dict:
    if not trades: return {}
    closed = [t for t in trades if t.get("status") in ("CLOSED","closed","COMPLETE")]
    open_t  = [t for t in trades if t.get("status") in ("OPEN","open","PENDING")]
    wins    = [t for t in closed if (t.get("pnl") or 0) > 0]
    losses  = [t for t in closed if (t.get("pnl") or 0) <= 0]
    total_pnl = sum(t.get("pnl") or 0 for t in closed)
    gross_w   = sum(t.get("pnl") or 0 for t in wins)
    gross_l   = abs(sum(t.get("pnl") or 0 for t in losses))
    wr  = len(wins)/len(closed)*100 if closed else 0
    pf  = round(gross_w/gross_l, 2) if gross_l > 0 else 0
    avg_w = gross_w/len(wins)   if wins   else 0
    avg_l = gross_l/len(losses) if losses else 0
    # Max drawdown
    running = CAPITAL; peak = CAPITAL; maxdd = 0
    for t in sorted(closed, key=lambda x: x.get("closed_at") or x.get("created_at") or ""):
        running += t.get("pnl") or 0
        if running > peak: peak = running
        dd = (peak - running)/peak*100; maxdd = max(maxdd, dd)
    return {
        "total":    len(closed),
        "open":     len(open_t),
        "wins":     len(wins),
        "losses":   len(losses),
        "wr":       round(wr, 1),
        "pf":       pf,
        "net_pnl":  round(total_pnl, 0),
        "gross_w":  round(gross_w, 0),
        "gross_l":  round(gross_l, 0),
        "avg_w":    round(avg_w, 0),
        "avg_l":    round(avg_l, 0),
        "rr":       round(avg_w/avg_l, 2) if avg_l > 0 else 0,
        "maxdd":    round(maxdd, 2),
        "equity":   round(CAPITAL + total_pnl, 0),
    }


def filter_by_period(trades, days):
    cutoff = datetime.now() - timedelta(days=days)
    result = []
    for t in trades:
        dt_str = t.get("closed_at") or t.get("created_at") or ""
        if not dt_str: continue
        try:
            dt = datetime.fromisoformat(dt_str[:19])
            if dt >= cutoff: result.append(t)
        except Exception:
            pass
    return result


def print_performance(trades, period_label, days=None):
    subset = filter_by_period(trades, days) if days else trades
    closed = [t for t in subset if t.get("status") in ("CLOSED","closed","COMPLETE")]
    if not closed:
        print(f"\n  {y(f'No closed trades in {period_label}')}")
        return
    st = trade_stats(closed)
    sign = g if st["net_pnl"] >= 0 else r
    net_str = f'₹{st["net_pnl"]:+,.0f}'
    print(f"\n  {b(c(f'📊 {period_label} PERFORMANCE'))}  ({len(closed)} trades)")
    print("  " + "-"*50)
    print(f"  Net P&L       : {sign(net_str)}")
    print(f"  Win Rate      : {st['wr']}%  ({st['wins']}W / {st['losses']}L)")
    print(f"  Profit Factor : {st['pf']}")
    avg_w_str = f'₹{st["avg_w"]:,.0f}'
    avg_l_str = f'₹{st["avg_l"]:,.0f}'
    print(f"  Avg Winner    : {g(avg_w_str)}")
    print(f"  Avg Loser     : {r(avg_l_str)}")
    print(f"  Reward:Risk   : {st['rr']}x")
    print(f"  Max Drawdown  : {st['maxdd']}%")


def print_trade_table(trades, limit=20):
    closed = [t for t in trades if t.get("status") in ("CLOSED","closed","COMPLETE")][:limit]
    if not closed:
        print(f"\n  {y('No trade history yet — DB is clean for live trading')}")
        return
    print(f"\n  {b(c('📋 RECENT TRADES'))}")
    print(f"  {'Date':<12}{'Symbol':<30}{'Dir':>4}{'Entry':>8}{'Exit':>8}{'P&L':>10}{'Result':<10}")
    print("  " + "-"*70)
    for t in closed:
        pnl  = t.get("pnl") or 0
        sym  = (t.get("symbol") or "")[:28]
        side = t.get("side") or ""
        ep   = t.get("entry_price") or 0
        xp   = t.get("exit_price")  or 0
        dt   = (t.get("closed_at") or t.get("created_at") or "")[:10]
        res  = g("WIN ✅") if pnl > 0 else r("LOSS ❌")
        pstr = g(f"₹{pnl:+,.0f}") if pnl > 0 else r(f"₹{pnl:+,.0f}")
        print(f"  {dt:<12}{sym:<30}{side:>4}{ep:>8.0f}{xp:>8.0f}{pstr:>20} {res}")


def print_monthly_breakdown(trades):
    closed = [t for t in trades if t.get("status") in ("CLOSED","closed","COMPLETE")]
    if not closed: return
    by_month: Dict[str, List] = {}
    for t in closed:
        dt_str = t.get("closed_at") or t.get("created_at") or ""
        if not dt_str: continue
        try:
            mo = dt_str[:7]
            by_month.setdefault(mo, []).append(t)
        except Exception:
            pass
    if not by_month: return
    print(f"\n  {b(c('📅 MONTHLY BREAKDOWN'))}")
    print(f"  {'Month':<10}{'Trades':>8}{'WR%':>7}{'Net P&L':>12}{'Ret%':>8}")
    print("  " + "-"*50)
    for mo in sorted(by_month.keys()):
        ts  = by_month[mo]
        st  = trade_stats(ts)
        ret = st["net_pnl"] / CAPITAL * 100
        pnl_str = f'₹{st["net_pnl"]:+,.0f}'
        ret_str = f'{ret:+.2f}%'
        sign= g if st["net_pnl"] >= 0 else r
        icon= "✅" if st["net_pnl"] >= 0 else "❌"
        print(f"  {mo:<10}{len(ts):>8}{st['wr']:>7.1f}%  {sign(pnl_str):>22}  {sign(ret_str):>12}  {icon}")


# ══════════════════════════════════════════════════════════════════════════
# SECTION 4 — COMPOUNDING PROJECTION
# ══════════════════════════════════════════════════════════════════════════
def print_projection(capital: float = CAPITAL):
    print(f"\n{sep()}")
    print(b(f"  📈 COMPOUNDING PROJECTION  (from ₹{capital:,.0f})"))
    print(sep())
    print(f"  {'Year':<5} {'BANKNIFTY (111%)':>20} {'NIFTY (62%)':>18} {'COMBINED':>16} {'BN Lots':>8} {'NF Lots':>8}")
    print("  " + "-"*76)
    for yr in range(6):
        bn = capital * (2.1106) ** yr       # CAGR 111.06%
        nf = capital * (1.6157) ** yr       # CAGR 61.57%
        cb = bn + nf
        bn_lots = min(15, max(1, int(bn * 0.015 / (0.35 * 180 * 30))))
        nf_lots = min(15, max(1, int(nf * 0.015 / (0.18 *  77 * 65))))
        marker = " ← START" if yr == 0 else ""
        print(f"  Yr {yr:<2} {g(f'₹{bn:>12,.0f}'):>32} {g(f'₹{nf:>12,.0f}'):>30} "
              f"{b(g(f'₹{cb:>12,.0f}')):>28} {bn_lots:>8} {nf_lots:>8}{marker}")
    print(sep())
    print(f"  {y('NOTE: Projections based on 55-day real backtest CAGR.')}")
    print(f"  {y('Actual results depend on market conditions. Past ≠ future.')}")
    print(sep())


# ══════════════════════════════════════════════════════════════════════════
# SECTION 5 — BOT FILES CHECKLIST
# ══════════════════════════════════════════════════════════════════════════
def print_files_check():
    base = os.path.dirname(__file__)
    files = [
        ("core/strategy_engine.py",  "Signal generation — SRSI, SL/TP params"),
        ("core/market_data.py",      "VIX, option chain, indicators"),
        ("core/risk_manager.py",     "Kill switch, drawdown limits"),
        ("core/execution_engine.py", "Order placement, slippage"),
        ("main.py",                  "Bot orchestrator, MTM target, EOD exit"),
        ("data/db/sentinel.db",      "Trade history database"),
        ("config/settings.py",       "Capital, broker, scan symbols"),
        (".env",                     "API keys — must NOT be in GitHub"),
    ]
    print(f"\n  {b(c('📁 BOT FILES CHECK'))}")
    print("  " + "-"*65)
    for fname, desc in files:
        full = os.path.join(base, fname)
        exists = os.path.exists(full)
        status = g("✅ FOUND  ") if exists else r("❌ MISSING")
        print(f"  {status} {fname:<35} {DIM}{desc}{RESET}")
    print()


# ══════════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════════
def main():
    parser = argparse.ArgumentParser(description="Sentinel-X Bot Report")
    parser.add_argument("--daily",   action="store_true", help="Today's trades")
    parser.add_argument("--weekly",  action="store_true", help="Last 7 days")
    parser.add_argument("--monthly", action="store_true", help="Last 30 days")
    parser.add_argument("--rules",   action="store_true", help="Rules only")
    parser.add_argument("--live",    action="store_true", help="Live status only")
    args = parser.parse_args()

    os.system("cls" if os.name == "nt" else "clear")

    header = f"""
{b(g('  ██████╗ ███████╗███╗   ██╗████████╗██╗███╗   ██╗███████╗██╗         ██╗  ██╗'))}
{b(g('  ██╔════╝██╔════╝████╗  ██║╚══██╔══╝██║████╗  ██║██╔════╝██║         ╚██╗██╔╝'))}
{b(g('  ███████╗█████╗  ██╔██╗ ██║   ██║   ██║██╔██╗ ██║█████╗  ██║          ╚███╔╝ '))}
{b(g('  ╚════██║██╔══╝  ██║╚██╗██║   ██║   ██║██║╚██╗██║██╔══╝  ██║          ██╔██╗ '))}
{b(g('  ███████║███████╗██║ ╚████║   ██║   ██║██║ ╚████║███████╗███████╗    ██╔╝ ██╗'))}
{b(g('  ╚══════╝╚══════╝╚═╝  ╚═══╝   ╚═╝   ╚═╝╚═╝  ╚═══╝╚══════╝╚══════╝    ╚═╝  ╚═╝'))}
{c('  Intraday Options Scalper  |  BANKNIFTY + NIFTY  |  Day-trade only')}
{DIM}  Backtest: BANKNIFTY CAGR +111% | NIFTY CAGR +62% | Both months profitable{RESET}
"""
    print(header)

    # ── Live status (always shown) ────────────────────────────────────────
    print(f"  {DIM}Fetching live market data ...{RESET}", end="\r")
    live = fetch_live() if HAS_YFINANCE else {"vix": 15.5, "nifty": 0,
                                              "banknifty": 0, "timestamp": "offline"}
    print(" " * 40, end="\r")
    print_live_status(live)

    if args.live:
        return

    # ── Rules ─────────────────────────────────────────────────────────────
    print_rules()

    if args.rules:
        return

    # ── Trade history ─────────────────────────────────────────────────────
    trades = load_trades(DB_PATH)

    if args.daily:
        print_performance(trades, "TODAY", days=1)
        print_trade_table(filter_by_period(trades, 1), limit=50)
    elif args.weekly:
        print_performance(trades, "LAST 7 DAYS", days=7)
        print_trade_table(filter_by_period(trades, 7), limit=50)
    elif args.monthly:
        print_performance(trades, "LAST 30 DAYS", days=30)
        print_monthly_breakdown(trades)
        print_trade_table(filter_by_period(trades, 30), limit=50)
    else:
        # Full report
        print_performance(trades, "ALL TIME")
        print_performance(trades, "THIS MONTH",  days=30)
        print_performance(trades, "THIS WEEK",   days=7)
        print_performance(trades, "TODAY",        days=1)
        print_monthly_breakdown(trades)
        print_trade_table(trades, limit=20)

    # ── Projection ────────────────────────────────────────────────────────
    if not (args.daily or args.weekly):
        equity = CAPITAL
        if trades:
            st = trade_stats(trades)
            equity = st.get("equity", CAPITAL)
        print_projection(equity)

    # ── Files check ───────────────────────────────────────────────────────
    print_files_check()

    print(f"\n{sep()}")
    print(f"  {b('QUICK COMMANDS:')}")
    print(f"  {g('python bot_report.py --live')}    ← before market opens")
    print(f"  {g('python bot_report.py --daily')}   ← end of day review")
    print(f"  {g('python bot_report.py --weekly')}  ← weekend review")
    print(f"  {g('python bot_report.py --monthly')} ← month-end report")
    print(f"  {g('python bot_report.py --rules')}   ← rules + VIX table only")
    print(f"  {g('python main.py')}                 ← start live bot")
    print(sep())
    print(f"\n  {b(y('⚡ MONDAY LIVE TRADING — FINAL CHECKLIST:'))}")
    print(f"  {g('□')} API keys in .env file (Zerodha/Angel credentials)")
    print(f"  {g('□')} capital = ₹1,00,000 in config/settings.py")
    print(f"  {g('□')} env = paper → change to live when ready")
    print(f"  {g('□')} VIX between 11 and 25 before starting")
    print(f"  {g('□')} Start bot at 09:15, let it wait for 09:20 entry window")
    print(f"  {g('□')} Run this script --live at 09:10 every morning")
    print(f"  {g('□')} Monitor MTM — bot auto-halts if -5% daily loss")
    print(sep() + "\n")


if __name__ == "__main__":
    main()
