"""
Sentinel-X :: Dynamic Parameter Engine
Calculates SL%, Target%, confidence threshold, lot-size multiplier,
profit-lock levels, and time-based exit rules from live VIX + DTE.

Usage:
    from config.dynamic_params import get_trade_params, should_force_exit

    params = get_trade_params(vix=19.3, dte=4)
    # => TradeParams(sl_pct=0.05, target_pct=0.12, min_confidence=0.70 ...)

    exit_now, reason = should_force_exit(dte=1, entry_time_str="09:45:00")
"""

from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, time as dtime
from typing import Tuple, List
from loguru import logger
import pytz

IST = pytz.timezone("Asia/Kolkata")


# ── VIX regime thresholds ──────────────────────────────────────────────────
VIX_LOW      = 13.0   # IV cheap  → wider targets, prefer selling
VIX_NORMAL   = 17.0   # Sweet spot for directional option buying
VIX_ELEVATED = 20.0   # Elevated  → tighter entries, smaller targets
VIX_HIGH     = 25.0   # High      → option buying dangerous (IV crush)
VIX_EXTREME  = 30.0   # Extreme   → no new long option positions at all


# ── Hard time-based exit rules (IST) ──────────────────────────────────────
EOD_EXIT_TIME       = dtime(15, 15)   # Universal: always flat before close
DTE1_EXIT_TIME      = dtime(14,  0)   # DTE=1: exit by 2 PM
DTE0_EXIT_TIME      = dtime(12, 30)   # Expiry day: exit by 12:30 PM
DTE0_NO_ENTRY_AFTER = dtime(11,  0)   # Expiry day: no new entries after 11 AM
NO_NEW_ENTRY_AFTER  = dtime(15,  0)   # Universal: no new entries last 30 min
MIN_HOLD_MINUTES    = 15              # Min hold before time-exit fires


# ── Parameter matrix ───────────────────────────────────────────────────────
# Cell = (sl_pct, target_pct, trail_pct, min_confidence, lot_multiplier)
# None = skip this trade entirely (too risky)
#
#              DTE 5-7d            DTE 3-4d            DTE 2d              DTE 1d
_MATRIX = {
    "LOW":     [(0.09,0.25,0.36,0.50,1.00),
                (0.08,0.22,0.32,0.50,1.00),
                (0.05,0.12,0.20,0.50,0.75),
                (0.03,0.08,0.14,0.50,0.50)],

    "NORMAL":  [(0.08,0.22,0.32,0.50,1.00),
                (0.07,0.18,0.28,0.50,1.00),   # ← today's trades should use this
                (0.05,0.12,0.20,0.50,0.75),
                (0.03,0.08,0.14,0.50,0.50)],

    "ELEVATED":[(0.06,0.15,0.24,0.50,0.80),
                (0.05,0.12,0.20,0.50,0.75),   # ← today's actual VIX=19.3 lands here
                (0.04,0.10,0.16,0.50,0.50),
                (None,None,None,None,None)],   # DTE=1 + elevated VIX = skip

    "HIGH":    [(0.05,0.12,0.20,0.50,0.60),
                (0.04,0.10,0.16,0.50,0.50),
                (None,None,None,None,None),
                (None,None,None,None,None)],

    "EXTREME": [(None,None,None,None,None),
                (None,None,None,None,None),
                (None,None,None,None,None),
                (None,None,None,None,None)],
}

# Profit-lock levels per regime:
# (gain_trigger_pct, new_sl_as_fraction_of_entry)
# Wider gaps in high-VIX regimes to avoid being shaken out by option chop
_LOCK_LEVELS = {
    "LOW":      [(0.06, 1.00), (0.12, 1.05), (0.18, 1.10)],
    "NORMAL":   [(0.08, 1.00), (0.15, 1.07), (0.22, 1.14)],
    "ELEVATED": [(0.10, 1.00), (0.18, 1.08), (0.26, 1.16)],
    "HIGH":     [(0.12, 1.00), (0.20, 1.10), (0.30, 1.18)],
    "EXTREME":  [(0.15, 1.00), (0.25, 1.12), (0.35, 1.20)],
}


def _vix_regime(vix: float) -> str:
    if vix < VIX_LOW:       return "LOW"
    if vix < VIX_NORMAL:    return "NORMAL"
    if vix < VIX_ELEVATED:  return "ELEVATED"
    if vix < VIX_HIGH:      return "HIGH"
    return "EXTREME"


def _dte_band(dte: int) -> int:
    if dte >= 5:            return 0   # DTE 5-7
    if dte in (3, 4):       return 1   # DTE 3-4
    if dte == 2:            return 2   # DTE 2
    return 3                           # DTE 1


@dataclass
class TradeParams:
    """All dynamic parameters for a single trade decision."""
    vix:              float
    dte:              int
    vix_regime:       str

    # Entry gate
    allow_entry:      bool
    skip_reason:      str = ""

    # Risk params
    sl_pct:           float = 0.07
    target_pct:       float = 0.18
    trail_target_pct: float = 0.28
    min_confidence:   float = 0.65
    lot_multiplier:   float = 1.00

    # Profit lock: [(gain_trigger, sl_fraction_of_entry), ...]
    lock_levels:      List[Tuple[float, float]] = field(
        default_factory=lambda: [(0.08, 1.00), (0.15, 1.07), (0.22, 1.14)]
    )

    # Time-based exit
    force_exit_time:   dtime = EOD_EXIT_TIME
    force_exit_reason: str   = "EOD exit"

    @property
    def risk_reward(self) -> float:
        if self.sl_pct == 0:
            return 0.0
        return round(self.target_pct / self.sl_pct, 2)

    def summary(self) -> str:
        if not self.allow_entry:
            return f"[DynParams] SKIP — {self.skip_reason}"
        return (
            f"[DynParams] VIX={self.vix:.1f}({self.vix_regime}) DTE={self.dte} | "
            f"SL={self.sl_pct*100:.0f}% "
            f"Tgt={self.target_pct*100:.0f}% "
            f"Trail={self.trail_target_pct*100:.0f}% "
            f"R:R={self.risk_reward}x "
            f"MinConf={self.min_confidence*100:.0f}% "
            f"Lots×{self.lot_multiplier} | "
            f"Exit@{self.force_exit_time.strftime('%H:%M')} ({self.force_exit_reason})"
        )


def get_trade_params(vix: float, dte: int) -> TradeParams:
    """
    Return dynamic trade parameters based on current VIX and days-to-expiry.

    Called once per signal before executing a trade.
    Also call on every monitor tick to refresh lock/exit levels.

    Example:
        params = get_trade_params(vix=19.3, dte=4)
        if not params.allow_entry:
            return  # skip trade
        sl_price = round(entry * (1 - params.sl_pct))
        tgt_price = round(entry * (1 + params.target_pct))
    """
    regime = _vix_regime(vix)

    # ── Expiry day: no new entries, early exit ─────────────────────────────
    if dte <= 0:
        return TradeParams(
            vix=vix, dte=dte, vix_regime=regime,
            allow_entry=False,
            skip_reason="Expiry day — no new entries",
            force_exit_time=DTE0_EXIT_TIME,
            force_exit_reason="Expiry day exit",
        )

    band  = _dte_band(dte)
    row   = _MATRIX.get(regime, _MATRIX["NORMAL"])
    cell  = row[band]
    sl, tgt, trail, conf, lot_mult = cell

    # ── None cell = skip ──────────────────────────────────────────────────
    if sl is None:
        return TradeParams(
            vix=vix, dte=dte, vix_regime=regime,
            allow_entry=False,
            skip_reason=(
                f"VIX={vix:.1f} ({regime}) × DTE={dte} — "
                f"risk/reward not viable, skip option buying"
            ),
        )

    # ── Time-based exit rule for this DTE ─────────────────────────────────
    if dte == 1:
        exit_t, exit_r = DTE1_EXIT_TIME, "DTE=1 time exit"
    else:
        exit_t, exit_r = EOD_EXIT_TIME,  "EOD exit"

    params = TradeParams(
        vix=vix, dte=dte, vix_regime=regime,
        allow_entry=True,
        sl_pct=sl,
        target_pct=tgt,
        trail_target_pct=trail,
        min_confidence=conf,
        lot_multiplier=lot_mult,
        lock_levels=_LOCK_LEVELS.get(regime, _LOCK_LEVELS["NORMAL"]),
        force_exit_time=exit_t,
        force_exit_reason=exit_r,
    )

    logger.info(params.summary())
    return params


def should_force_exit(
    dte: int,
    entry_time_str: str,
    current_time: datetime | None = None,
) -> Tuple[bool, str]:
    """
    Check whether a live position must be force-exited right now.

    Call this on every monitor tick for every OPEN position.

    Args:
        dte:            Days to expiry of this specific contract.
        entry_time_str: Entry time string "HH:MM:SS" from signal_feed.json.
        current_time:   Override (defaults to datetime.now(IST)).

    Returns:
        (True, reason_str)  → exit immediately
        (False, "")         → hold
    """
    now      = current_time or datetime.now(IST)
    now_t    = now.time()

    # Respect minimum hold period to avoid entry-to-exit churn
    try:
        h, m = int(entry_time_str[:2]), int(entry_time_str[3:5])
        hold  = (now_t.hour * 60 + now_t.minute) - (h * 60 + m)
        if hold < MIN_HOLD_MINUTES:
            return False, ""
    except Exception:
        pass

    if dte <= 0 and now_t >= DTE0_EXIT_TIME:
        return True, f"Expiry day — force exit by {DTE0_EXIT_TIME.strftime('%H:%M')}"

    if dte == 1 and now_t >= DTE1_EXIT_TIME:
        return True, f"DTE=1 — force exit by {DTE1_EXIT_TIME.strftime('%H:%M')}"

    if now_t >= EOD_EXIT_TIME:
        return True, f"EOD — force exit by {EOD_EXIT_TIME.strftime('%H:%M')}"

    return False, ""


def can_enter_new_position(
    dte: int,
    current_time: datetime | None = None,
) -> Tuple[bool, str]:
    """
    Check whether new entries are allowed right now (time-gate only).

    Call this at the top of _scan_and_trade before running strategy scans.
    """
    now   = current_time or datetime.now(IST)
    now_t = now.time()

    if dte <= 0 and now_t >= DTE0_NO_ENTRY_AFTER:
        return False, f"Expiry day — no new entries after {DTE0_NO_ENTRY_AFTER.strftime('%H:%M')}"

    if now_t >= NO_NEW_ENTRY_AFTER:
        return False, f"Last 30 min — no new entries after {NO_NEW_ENTRY_AFTER.strftime('%H:%M')}"

    return True, ""
