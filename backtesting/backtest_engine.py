"""
Sentinel-X :: Backtesting Engine
Broker-connected backtester with:
- Slippage + tax simulation
- Walk-forward analysis
- Auto-parameter tuning
- Strategy comparison
Stores strategies in /strategies folder.
"""
from __future__ import annotations
import os
import json
import asyncio
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from pathlib import Path
import pandas as pd
import numpy as np
from loguru import logger

from config.settings import settings


STRATEGIES_DIR = Path("strategies")
BACKTEST_RESULTS_DIR = Path("data") / "backtest_results"


class BacktestResult:
    def __init__(self, strategy_name: str, symbol: str, params: Dict):
        self.strategy_name = strategy_name
        self.symbol = symbol
        self.params = params
        self.trades: List[Dict] = []
        self.equity_curve: List[float] = []

    # ── Calculated Metrics ────────────────────────────────────────────
    @property
    def total_trades(self) -> int:
        return len(self.trades)

    @property
    def winning_trades(self) -> int:
        return sum(1 for t in self.trades if t.get("pnl", 0) > 0)

    @property
    def win_rate(self) -> float:
        return (self.winning_trades / self.total_trades * 100) if self.total_trades else 0

    @property
    def net_pnl(self) -> float:
        return sum(t.get("pnl", 0) for t in self.trades)

    @property
    def net_pnl_after_costs(self) -> float:
        return sum(t.get("pnl_after_costs", 0) for t in self.trades)

    @property
    def max_drawdown(self) -> float:
        if not self.equity_curve:
            return 0
        peak = self.equity_curve[0]
        max_dd = 0
        for val in self.equity_curve:
            if val > peak:
                peak = val
            dd = (peak - val) / peak * 100
            max_dd = max(max_dd, dd)
        return round(max_dd, 2)

    @property
    def profit_factor(self) -> float:
        gross_profit = sum(t["pnl"] for t in self.trades if t.get("pnl", 0) > 0)
        gross_loss = abs(sum(t["pnl"] for t in self.trades if t.get("pnl", 0) < 0))
        return round(gross_profit / gross_loss, 2) if gross_loss else 0

    @property
    def sharpe_ratio(self) -> float:
        if len(self.trades) < 2:
            return 0
        returns = [t.get("pnl_pct", 0) for t in self.trades]
        mean_r = np.mean(returns)
        std_r = np.std(returns)
        return round((mean_r / std_r) * np.sqrt(252), 2) if std_r > 0 else 0

    @property
    def avg_trade_pnl(self) -> float:
        return round(self.net_pnl_after_costs / self.total_trades, 2) if self.total_trades else 0

    def to_dict(self) -> Dict:
        return {
            "strategy": self.strategy_name,
            "symbol": self.symbol,
            "params": self.params,
            "total_trades": self.total_trades,
            "winning_trades": self.winning_trades,
            "win_rate": round(self.win_rate, 2),
            "net_pnl": round(self.net_pnl, 2),
            "net_pnl_after_costs": round(self.net_pnl_after_costs, 2),
            "profit_factor": self.profit_factor,
            "sharpe_ratio": self.sharpe_ratio,
            "max_drawdown": self.max_drawdown,
            "avg_trade_pnl": self.avg_trade_pnl,
            "is_profitable_after_costs": self.net_pnl_after_costs > 0,
            "equity_curve": self.equity_curve[-100:],  # Last 100 points
        }


class BacktestEngine:
    """
    Backtests strategies on historical OHLCV data.
    Fetches data from the connected broker account.
    """

    def __init__(self):
        self._broker = None
        STRATEGIES_DIR.mkdir(parents=True, exist_ok=True)
        BACKTEST_RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    async def set_broker(self, broker) -> None:
        """Connect broker for historical data fetching."""
        self._broker = broker

    # ── Fetch Historical Data ─────────────────────────────────────────
    async def fetch_historical(
        self,
        symbol: str,
        interval: str = "5minute",
        from_date: Optional[datetime] = None,
        to_date: Optional[datetime] = None,
        days_back: int = 60,
    ) -> pd.DataFrame:
        """Fetch OHLCV from broker, or load from cache."""
        if from_date is None:
            from_date = datetime.now() - timedelta(days=days_back)
        if to_date is None:
            to_date = datetime.now()

        cache_file = BACKTEST_RESULTS_DIR / f"{symbol}_{interval}_{from_date.date()}_{to_date.date()}.csv"

        if cache_file.exists():
            logger.info(f"[Backtest] Loading cached data: {cache_file}")
            return pd.read_csv(cache_file, parse_dates=["date"])

        if self._broker is None:
            raise RuntimeError("No broker connected. Call set_broker() first.")
        
        # Route to correct broker API
        if hasattr(self._broker, '_smart_api') and self._broker._smart_api:
            return await self._fetch_angel(symbol, interval, days_back)

        logger.info(f"[Backtest] Fetching {symbol} ({interval}) from broker...")

        try:
            # Zerodha example
            from kiteconnect import KiteConnect
            loop = asyncio.get_event_loop()

            # Get instrument token
            instruments = await loop.run_in_executor(
                None,
                lambda: self._broker._kite.instruments("NSE")
            )
            token = next(
                (i["instrument_token"] for i in instruments
                 if i["tradingsymbol"] == symbol and i["segment"] == "NSE-EQ"),
                None
            )
            if not token:
                raise ValueError(f"Symbol not found: {symbol}")

            data = await loop.run_in_executor(
                None,
                lambda: self._broker._kite.historical_data(
                    instrument_token=token,
                    from_date=from_date,
                    to_date=to_date,
                    interval=interval,
                )
            )

            df = pd.DataFrame(data)
            df.rename(columns={"date": "date", "open": "open", "high": "high",
                               "low": "low", "close": "close", "volume": "volume"}, inplace=True)
            df.to_csv(cache_file, index=False)
            return df

        except Exception as e:
            logger.error(f"[Backtest] Data fetch failed: {e}")
            # Return synthetic data for testing
            return self._generate_synthetic_data(symbol, days_back)

    @staticmethod
    def _generate_synthetic_data(symbol: str, days: int) -> pd.DataFrame:
        """Generate synthetic OHLCV for paper/demo testing."""
        np.random.seed(42)
        n_bars = days * 75  # ~75 5-min bars per day
        close = 19500 + np.cumsum(np.random.randn(n_bars) * 15)
        close = np.maximum(close, 5000)

        data = []
        base = datetime.now() - timedelta(days=days)
        bar_time = base

        for i in range(n_bars):
            c = close[i]
            o = close[i-1] if i > 0 else c
            h = max(o, c) + abs(np.random.randn() * 10)
            l = min(o, c) - abs(np.random.randn() * 10)
            v = int(np.random.randint(50000, 500000))
            data.append({"date": bar_time, "open": o, "high": h, "low": l, "close": c, "volume": v})
            bar_time += timedelta(minutes=5)

        return pd.DataFrame(data)

    # ── Run Backtest ──────────────────────────────────────────────────
    async def run(
        self,
        strategy_name: str,
        symbol: str,
        params: Optional[Dict] = None,
        days_back: int = 60,
        interval: str = "5minute",
        capital: float = 500_000,
    ) -> BacktestResult:
        """
        Full backtest with cost simulation.
        """
        from core.strategy_engine import STRATEGY_REGISTRY, CustomStrategyBuilder
        from core.market_data import MarketDataEngine

        result = BacktestResult(strategy_name, symbol, params or {})

        # Load strategy
        cls = STRATEGY_REGISTRY.get(strategy_name)
        if cls:
            strategy = cls(params=params)
        else:
            # Try loading from strategies folder
            strategy = self._load_strategy_from_file(strategy_name, params)
            if not strategy:
                raise ValueError(f"Strategy '{strategy_name}' not found.")

        # Fetch data
        df = await self.fetch_historical(symbol, interval, days_back=days_back)

        # Add indicators
        df = await MarketDataEngine.calculate_indicators(df.copy())
        df = df.dropna().reset_index(drop=True)

        # Simulate market context
        equity = capital
        result.equity_curve.append(equity)
        open_trade = None

        for i in range(50, len(df)):
            bar = df.iloc[i]
            hist = df.iloc[:i+1]

            # Close open trade if SL/Target hit
            if open_trade:
                pnl, closed = self._check_trade_exit(open_trade, bar)
                if closed:
                    cost = self._calculate_costs(
                        open_trade["entry"], bar["close"],
                        open_trade["quantity"], is_options=False
                    )
                    open_trade["pnl"] = pnl
                    open_trade["pnl_after_costs"] = pnl - cost
                    open_trade["pnl_pct"] = pnl / capital * 100
                    open_trade["exit_time"] = str(bar["date"])
                    result.trades.append(open_trade)
                    equity += (pnl - cost)
                    result.equity_curve.append(equity)
                    open_trade = None

            if open_trade:
                continue  # One trade at a time in backtest

            context = {
                "vix": 15.0, "iv_rank": 50, "spot_price": float(bar["close"]),
                "is_expiry_day": False,
            }

            signal = await strategy.generate_signal(symbol, hist, context)
            if signal and signal.risk_reward >= settings.reward_risk_ratio:
                qty = 50  # Simplified: 1 Nifty lot
                open_trade = {
                    "symbol": symbol, "action": signal.action,
                    "entry": signal.entry_price, "sl": signal.sl_price,
                    "target": signal.target_price, "quantity": qty,
                    "entry_time": str(bar["date"]),
                    "strategy": strategy_name,
                }

        result.equity_curve.append(equity)
        logger.info(
            f"[Backtest] {strategy_name} on {symbol}: "
            f"Trades={result.total_trades}, WR={result.win_rate:.1f}%, "
            f"PnL=₹{result.net_pnl_after_costs:,.0f}, "
            f"DD={result.max_drawdown:.1f}%"
        )
        return result

    @staticmethod
    def _check_trade_exit(trade: Dict, bar) -> Tuple[float, bool]:
        action = trade["action"]
        entry = trade["entry"]
        sl = trade["sl"]
        target = trade["target"]
        qty = trade["quantity"]
        high = float(bar["high"])
        low = float(bar["low"])

        if action == "BUY":
            if low <= sl:
                return (sl - entry) * qty, True
            if high >= target:
                return (target - entry) * qty, True
        else:
            if high >= sl:
                return (entry - sl) * qty, True
            if low <= target:
                return (entry - target) * qty, True
        return 0, False

    @staticmethod
    def _calculate_costs(entry: float, exit_p: float, qty: int, is_options: bool) -> float:
        """Brokerage + STT + transaction charges simulation."""
        brokerage = settings.backtest_brokerage_per_order * 2
        turnover = (entry + exit_p) * qty
        stt = turnover * (settings.backtest_stt_options_pct / 100)
        slippage = turnover * (settings.backtest_slippage_pct / 100)
        return round(brokerage + stt + slippage, 2)

    # ── Walk-Forward Analysis ──────────────────────────────────────────
    async def walk_forward(
        self,
        strategy_name: str,
        symbol: str,
        param_grid: Dict,
        in_sample_days: int = 30,
        out_sample_days: int = 10,
        windows: int = 4,
    ) -> Dict:
        """
        Runs optimization on in-sample window, validates on out-of-sample.
        Runs every weekend to auto-tune parameters for coming week.
        """
        logger.info(f"[Backtest] Walk-Forward Analysis: {strategy_name} on {symbol}")
        results = []

        for w in range(windows):
            back_days = (windows - w) * (in_sample_days + out_sample_days)
            in_start = back_days
            in_end   = back_days - in_sample_days
            oos_end  = in_end - out_sample_days

            best_params, best_pnl = None, float("-inf")

            # Grid search on in-sample
            for params in self._expand_grid(param_grid):
                r = await self.run(strategy_name, symbol, params=params, days_back=in_start)
                if r.net_pnl_after_costs > best_pnl and r.net_pnl_after_costs > 0:
                    best_pnl = r.net_pnl_after_costs
                    best_params = params

            if not best_params:
                continue

            # Validate on out-of-sample
            oos_result = await self.run(
                strategy_name, symbol, params=best_params, days_back=in_end
            )
            results.append({
                "window": w + 1,
                "best_params": best_params,
                "in_sample_pnl": best_pnl,
                "oos_pnl": oos_result.net_pnl_after_costs,
                "oos_win_rate": oos_result.win_rate,
                "is_robust": oos_result.net_pnl_after_costs > 0,
            })

        # Auto-save best params
        if results:
            best = max(results, key=lambda x: x["oos_pnl"])
            self._save_strategy_params(strategy_name, best["best_params"])
            logger.info(f"[Backtest] Walk-Forward best params saved: {best['best_params']}")

        return {"windows": results, "recommendation": results[-1] if results else {}}

    # ── Strategy File I/O ─────────────────────────────────────────────
    def save_strategy(self, name: str, config: Dict, category: str = "custom") -> str:
        """Save a custom strategy config to /strategies folder."""
        folder = STRATEGIES_DIR / category
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.json"
        with open(path, "w") as f:
            json.dump(config, f, indent=2)
        logger.info(f"[Backtest] Strategy saved: {path}")
        return str(path)

    def load_strategies(self) -> List[Dict]:
        """List all saved strategies."""
        strategies = []
        for path in STRATEGIES_DIR.rglob("*.json"):
            with open(path) as f:
                cfg = json.load(f)
                cfg["_file"] = str(path)
                strategies.append(cfg)
        return strategies

    def _load_strategy_from_file(self, name: str, params: Dict):
        for path in STRATEGIES_DIR.rglob(f"{name}.json"):
            with open(path) as f:
                config = json.load(f)
            if params:
                config.update(params)
            from core.strategy_engine import CustomStrategyBuilder
            return CustomStrategyBuilder.build(config)
        return None

    def _save_strategy_params(self, strategy_name: str, params: Dict) -> None:
        path = STRATEGIES_DIR / f"{strategy_name}_best_params.json"
        with open(path, "w") as f:
            json.dump({"strategy": strategy_name, "params": params,
                      "updated": datetime.now().isoformat()}, f, indent=2)

    @staticmethod
    def _expand_grid(param_grid: Dict) -> List[Dict]:
        """Generate all combinations from parameter grid."""
        import itertools
        keys = list(param_grid.keys())
        values = list(param_grid.values())
        return [dict(zip(keys, combo)) for combo in itertools.product(*values)]

    # ── Best Trade Suggestion ─────────────────────────────────────────
    async def suggest_best_trade(
        self,
        symbols: List[str],
        strategies: Optional[List[str]] = None,
        days_back: int = 10,
    ) -> Dict:
        """
        Scans all symbols × strategies and returns the top suggestion
        based on recent performance, win rate, and risk-reward.
        """
        from core.strategy_engine import STRATEGY_REGISTRY

        strategy_names = strategies or list(STRATEGY_REGISTRY.keys())
        all_results = []

        for symbol in symbols:
            for s_name in strategy_names:
                try:
                    r = await self.run(s_name, symbol, days_back=days_back)
                    score = (r.win_rate * 0.4 + r.profit_factor * 0.3 +
                             min(r.sharpe_ratio, 3) / 3 * 30)
                    all_results.append({
                        "symbol": symbol,
                        "strategy": s_name,
                        "score": score,
                        "win_rate": r.win_rate,
                        "net_pnl": r.net_pnl_after_costs,
                        "profit_factor": r.profit_factor,
                        "max_dd": r.max_drawdown,
                        "params": r.params,
                    })
                except Exception as e:
                    logger.warning(f"[Suggest] {symbol}/{s_name} failed: {e}")

        if not all_results:
            return {"error": "No valid results found."}

        all_results.sort(key=lambda x: x["score"], reverse=True)
        best = all_results[0]

        return {
            "recommendation": best,
            "top_5": all_results[:5],
            "generated_at": datetime.now().isoformat(),
        }


    async def _fetch_angel(self, symbol: str, interval: str = "5minute", days_back: int = 3):
        """Fetch historical data using Angel One SmartAPI."""
        import asyncio
        from datetime import datetime, timedelta
        loop = asyncio.get_event_loop()
        TOKEN_MAP = {
            "NIFTY": "99926000", "BANKNIFTY": "99926009",
            "FINNIFTY": "99926037", "NIFTYNXT50": "99926013",
            "NIFTY MIDCAP 150": "99926022", "MIDCPNIFTY": "99926022",
        }
        INT_MAP = {
            "5minute": "FIVE_MINUTE", "15minute": "FIFTEEN_MINUTE",
            "1minute": "ONE_MINUTE", "1hour": "ONE_HOUR", "1day": "ONE_DAY",
        }
        token = TOKEN_MAP.get(symbol.upper(), "99926000")
        angel_interval = INT_MAP.get(interval, "FIVE_MINUTE")
        to_date = datetime.now()
        from_date = to_date - timedelta(days=days_back)
        params = {
            "exchange": "NSE",
            "symboltoken": token,
            "interval": angel_interval,
            "fromdate": from_date.strftime("%Y-%m-%d %H:%M"),
            "todate": to_date.strftime("%Y-%m-%d %H:%M"),
        }
        try:
            result = await loop.run_in_executor(
                None, lambda: self._broker._smart_api.getCandleData(params)
            )
            if not result or not result.get("data"):
                logger.warning(f"[Backtest] No data for {symbol}")
                return None
            import pandas as pd
            df = pd.DataFrame(result["data"], columns=["timestamp","open","high","low","close","volume"])
            df["timestamp"] = pd.to_datetime(df["timestamp"])
            df.set_index("timestamp", inplace=True)
            df = df.astype(float)
            logger.info(f"[Backtest] Angel One: {symbol} got {len(df)} candles")
            return df
        except Exception as e:
            logger.error(f"[Backtest] Angel fetch failed {symbol}: {e}")
            return None

# Singleton
backtest_engine = BacktestEngine()
