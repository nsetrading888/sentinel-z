
import json, pathlib, threading
from datetime import datetime
import pytz

IST   = pytz.timezone("Asia/Kolkata")
DB    = pathlib.Path("data/trades_db.json")
_lock = threading.Lock()

def _load():
    try: return json.loads(DB.read_text(encoding="utf-8"))
    except: return {"trades":[]}

def _save(db):
    with _lock:
        DB.write_text(json.dumps(db, indent=2, default=str), encoding="utf-8")

def log_entry(symbol, side, lots, lot_size, entry_price,
              sl_price, target_price, option_type, strategy,
              confidence, reason):
    now = datetime.now(IST)
    db  = _load()
    tid = f"{symbol}_{now.strftime('%Y%m%d%H%M%S')}"
    rec = {
        "id":           tid,
        "date":         now.strftime("%Y-%m-%d"),
        "week":         f"{now.year}-W{now.isocalendar()[1]:02d}",
        "month":        now.strftime("%Y-%m"),
        "entry_time":   now.strftime("%H:%M:%S"),
        "symbol":       symbol,
        "option_type":  option_type,
        "side":         side,
        "lots":         lots,
        "lot_size":     lot_size,
        "qty":          lots * lot_size,
        "entry_price":  entry_price,
        "sl_price":     sl_price,
        "target_price": target_price,
        "exit_price":   None,
        "exit_time":    None,
        "exit_reason":  None,
        "pnl":          None,
        "pnl_pct":      None,
        "status":       "OPEN",
        "strategy":     strategy,
        "confidence":   confidence,
        "reason":       reason,
        "sl_adjustments": [],
    }
    db["trades"].append(rec)
    _save(db)
    return tid

def log_exit(trade_id, exit_price, exit_reason):
    now = datetime.now(IST)
    db  = _load()
    for t in db["trades"]:
        if t["id"] == trade_id and t["status"] == "OPEN":
            ep  = float(t["entry_price"])
            xp  = float(exit_price)
            qty = int(t["qty"])
            pnl = round((xp-ep)*qty if t["side"]=="BUY" else (ep-xp)*qty, 2)
            pct = round(pnl/(ep*qty)*100, 2) if ep and qty else 0
            t.update({
                "exit_price":  xp,
                "exit_time":   now.strftime("%H:%M:%S"),
                "exit_reason": exit_reason,
                "pnl":         pnl,
                "pnl_pct":     pct,
                "status":      "WIN" if pnl > 0 else "LOSS",
            })
            _save(db)
            return pnl
    return None

def get_trades(period="day", ref_date=None):
    db = _load()
    if ref_date is None:
        ref_date = datetime.now(IST)
    if period == "day":
        k = ref_date.strftime("%Y-%m-%d")
        return [t for t in db["trades"] if t.get("date")==k]
    elif period == "week":
        k = f"{ref_date.year}-W{ref_date.isocalendar()[1]:02d}"
        return [t for t in db["trades"] if t.get("week")==k]
    elif period == "month":
        k = ref_date.strftime("%Y-%m")
        return [t for t in db["trades"] if t.get("month")==k]
    return db["trades"]

def get_all():
    return _load()["trades"]

def close_trade_by_symbol(symbol: str, exit_price: float,
                           exit_reason: str, date: str = None):
    """Find the most recent open trade for symbol and close it."""
    now = datetime.now(IST)
    if date is None:
        date = now.strftime("%Y-%m-%d")
    db = _load()
    for t in reversed(db["trades"]):
        if (t.get("symbol") == symbol
                and t.get("status") == "OPEN"
                and t.get("date") == date):
            ep  = float(t["entry_price"])
            xp  = float(exit_price)
            qty = int(t["qty"])
            pnl = round((xp - ep) * qty if t["side"] == "BUY" else (ep - xp) * qty, 2)
            pct = round(pnl / (ep * qty) * 100, 2) if ep and qty else 0
            t.update({
                "exit_price":  xp,
                "exit_time":   now.strftime("%H:%M:%S"),
                "exit_reason": exit_reason,
                "pnl":         pnl,
                "pnl_pct":     pct,
                "status":      "WIN" if pnl > 0 else "LOSS",
            })
            _save(db)
            return pnl
    return None
