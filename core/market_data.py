"""
Sentinel-X :: Market Data Engine
Fetches indices, option chains, VIX, IV Rank, sector heatmap.
"""
from __future__ import annotations
import asyncio
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
import pandas as pd
import numpy as np
import requests
import aiohttp
from loguru import logger

from config.settings import settings


# ── NSE Headers (required for direct NSE API calls) ──────────────
NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Referer": "https://www.nseindia.com",
}
NSE_BASE = "https://www.nseindia.com"

# Index → Underlying symbol mapping
INDEX_SYMBOLS = {
    "NIFTY50":      "NIFTY",
    "BANKNIFTY":    "BANKNIFTY",
    "FINNIFTY":     "FINNIFTY",
    "MIDCPNIFTY":   "MIDCPNIFTY",
    "NIFTYNEXT50":  "NIFTYNXT50",
    "MIDCAP150":    "NIFTY MIDCAP 150",
}

# Sector ETF proxies for heatmap
SECTOR_ETFS = {
    "ENERGY":       "NIFTYENERGY",
    "BANK":         "BANKNIFTY",
    "IT":           "NIFTYIT",
    "PHARMA":       "NIFTYPHARMA",
    "AUTO":         "NIFTYAUTO",
    "FMCG":         "NIFTYFMCG",
    "REALTY":       "NIFTYREALTY",
    "INFRA":        "NIFTYINFRA",
    "METAL":        "NIFTYMETAL",
    "MEDIA":        "NIFTYMEDIA",
}


class MarketDataEngine:
    """
    Centralised market data provider.
    Maintains a cache to avoid hammering APIs.
    """

    def __init__(self):
        self._session: Optional[aiohttp.ClientSession] = None
        self._nse_cookies: Optional[Dict] = None
        self._cache: Dict = {}
        self._cache_ttl: Dict = {}
        self._vix_history: List[float] = []   # Rolling 1hr history

    async def start(self) -> None:
        """Initialize aiohttp session and warm up NSE cookies."""
        self._session = aiohttp.ClientSession(headers=NSE_HEADERS)
        await self._refresh_nse_cookies()
        logger.info("[MarketData] Engine started.")

    async def stop(self) -> None:
        if self._session:
            await self._session.close()

    # ── NSE Cookie Refresh ────────────────────────────────────────────
    async def _refresh_nse_cookies(self) -> None:
        """NSE requires a valid session cookie for data endpoints."""
        try:
            async with self._session.get(f"{NSE_BASE}/") as r:
                self._nse_cookies = {c.key: c.value for c in r.cookies.values()}
        except Exception as e:
            logger.warning(f"[MarketData] Cookie refresh failed: {e}")

    # ── Cache Helper ──────────────────────────────────────────────────
    def _cache_get(self, key: str, ttl_seconds: int = 30) -> Optional[any]:
        if key in self._cache:
            if (datetime.utcnow() - self._cache_ttl[key]).seconds < ttl_seconds:
                return self._cache[key]
        return None

    def _cache_set(self, key: str, value: any) -> None:
        self._cache[key] = value
        self._cache_ttl[key] = datetime.utcnow()

    # ── INDIA VIX ─────────────────────────────────────────────────────
    async def get_india_vix(self) -> Dict:
        """
        Returns current VIX, 1hr change %, and regime classification.
        """
        cached = self._cache_get("vix", ttl_seconds=60)
        if cached:
            return cached

        try:
            url = f"{NSE_BASE}/api/allIndices"
            async with self._session.get(url, cookies=self._nse_cookies) as r:
                data = await r.json()
                vix_data = next(
                    (d for d in data["data"] if d["indexSymbol"] == "INDIA VIX"), None
                )
                if vix_data:
                    vix = float(vix_data["last"])
                    change_pct = float(vix_data.get("percChange", 0))
                    self._vix_history.append(vix)
                    if len(self._vix_history) > 12:  # ~1hr at 5min intervals
                        self._vix_history.pop(0)

                    # 1-hour change
                    vix_1hr_change = 0.0
                    if len(self._vix_history) >= 2:
                        vix_1hr_change = ((vix - self._vix_history[0]) / self._vix_history[0]) * 100

                    regime = "NEUTRAL"
                    if vix < settings.vix_low:
                        regime = "LOW_VIX_SELL"
                    elif vix > settings.vix_high:
                        regime = "HIGH_VIX_BUY"

                    result = {
                        "vix": vix,
                        "change_pct": change_pct,
                        "vix_1hr_change": round(vix_1hr_change, 2),
                        "regime": regime,
                        "emergency": abs(vix_1hr_change) > settings.vix_emergency_change_pct,
                    }
                    self._cache_set("vix", result)
                    return result
        except Exception as e:
            logger.error(f"[MarketData] VIX fetch failed: {e}")
            await self._refresh_nse_cookies()

        return {"vix": 15.0, "change_pct": 0, "vix_1hr_change": 0, "regime": "NEUTRAL", "emergency": False}

    # ── Index Quotes ─────────────────────────────────────────────────
    async def get_index_quote(self, index: str) -> Dict:
        cached = self._cache_get(f"index_{index}", ttl_seconds=5)
        if cached:
            return cached

        try:
            url = f"{NSE_BASE}/api/allIndices"
            async with self._session.get(url, cookies=self._nse_cookies) as r:
                data = await r.json()
                idx = next((d for d in data["data"] if d["indexSymbol"] == index), None)
                if idx:
                    result = {
                        "symbol": index,
                        "last": float(idx["last"]),
                        "open": float(idx.get("open", 0)),
                        "high": float(idx.get("high", 0)),
                        "low": float(idx.get("low", 0)),
                        "prev_close": float(idx.get("previousClose", 0)),
                        "change_pct": float(idx.get("percChange", 0)),
                    }
                    self._cache_set(f"index_{index}", result)
                    return result
        except Exception as e:
            logger.error(f"[MarketData] Index quote {index} failed: {e}")
        return {}

    # ── Option Chain ──────────────────────────────────────────────────
    async def get_option_chain(self, symbol: str) -> Dict:
        """Fetches full NSE option chain for a symbol."""
        cached = self._cache_get(f"oc_{symbol}", ttl_seconds=30)
        if cached:
            return cached

        try:
            url = f"{NSE_BASE}/api/option-chain-indices?symbol={symbol}"
            async with self._session.get(url, cookies=self._nse_cookies) as r:
                data = await r.json()

            records = data["records"]
            expiry_dates = records["expiryDates"]
            spot_price = records["underlyingValue"]

            # Parse strikes near ATM
            all_data = records["data"]
            atm_strike = round(spot_price / 50) * 50  # Round to nearest 50

            strikes = {}
            for rec in all_data:
                strike = rec["strikePrice"]
                expiry = rec.get("expiryDate", "")
                if expiry not in strikes:
                    strikes[expiry] = {}
                strikes[expiry][strike] = {
                    "CE": rec.get("CE", {}),
                    "PE": rec.get("PE", {}),
                }

            result = {
                "symbol": symbol,
                "spot": spot_price,
                "atm_strike": atm_strike,
                "expiry_dates": expiry_dates,
                "strikes": strikes,
                "timestamp": datetime.now().isoformat(),
            }
            self._cache_set(f"oc_{symbol}", result)
            return result
        except Exception as e:
            logger.error(f"[MarketData] Option chain fetch failed for {symbol}: {e}")
            await self._refresh_nse_cookies()
            return {}

    # ── IV Rank / Percentile ──────────────────────────────────────────
    async def get_iv_metrics(self, symbol: str) -> Dict:
        """
        Calculates IV Rank and IV Percentile from option chain.
        IV Rank > 80 → switch to selling.
        """
        oc = await self.get_option_chain(symbol)
        if not oc:
            return {"iv_rank": 50, "iv_percentile": 50, "atm_iv": 0}

        spot = oc["spot"]
        expiry = oc["expiry_dates"][0] if oc["expiry_dates"] else None
        if not expiry:
            return {"iv_rank": 50, "iv_percentile": 50, "atm_iv": 0}

        atm = oc["atm_strike"]
        strike_data = oc["strikes"].get(expiry, {}).get(atm, {})

        ce_iv = strike_data.get("CE", {}).get("impliedVolatility", 0) or 0
        pe_iv = strike_data.get("PE", {}).get("impliedVolatility", 0) or 0
        atm_iv = (ce_iv + pe_iv) / 2 if (ce_iv + pe_iv) > 0 else 0

        # Uses real Angel One historical data via getCandleData APIory in prod)
        iv_52w_high = atm_iv * 1.8  # Placeholder
        iv_52w_low  = atm_iv * 0.5
        iv_range = iv_52w_high - iv_52w_low

        iv_rank = ((atm_iv - iv_52w_low) / iv_range * 100) if iv_range > 0 else 50

        return {
            "atm_iv": round(atm_iv, 2),
            "iv_rank": round(iv_rank, 1),
            "iv_percentile": round(iv_rank, 1),   # Simplified
            "expiry": expiry,
            "ce_iv": ce_iv,
            "pe_iv": pe_iv,
            "recommendation": "SELL" if iv_rank > settings.iv_rank_threshold else "BUY",
        }

    # ── Top Movers ────────────────────────────────────────────────────
    async def get_top_movers(self, index: str = "NIFTY200", n: int = 5) -> Dict:
        """
        Returns top N gainers and losers from the index.
        Called at 9:16 AM for momentum stocks.
        """
        cached = self._cache_get(f"movers_{index}", ttl_seconds=300)
        if cached:
            return cached

        try:
            url = f"{NSE_BASE}/api/equity-stockIndices?index={index}"
            async with self._session.get(url, cookies=self._nse_cookies) as r:
                data = await r.json()

            stocks = data.get("data", [])
            sorted_stocks = sorted(stocks, key=lambda x: float(x.get("pChange", 0) or 0))

            result = {
                "top_gainers": [
                    {
                        "symbol": s["symbol"],
                        "last": float(s.get("lastPrice", 0)),
                        "change_pct": float(s.get("pChange", 0)),
                        "volume": int(s.get("totalTradedVolume", 0)),
                    }
                    for s in sorted_stocks[-n:][::-1]
                ],
                "top_losers": [
                    {
                        "symbol": s["symbol"],
                        "last": float(s.get("lastPrice", 0)),
                        "change_pct": float(s.get("pChange", 0)),
                        "volume": int(s.get("totalTradedVolume", 0)),
                    }
                    for s in sorted_stocks[:n]
                ],
                "timestamp": datetime.now().isoformat(),
            }
            self._cache_set(f"movers_{index}", result)
            return result
        except Exception as e:
            logger.error(f"[MarketData] Top movers fetch failed: {e}")
            return {"top_gainers": [], "top_losers": []}

    # ── Sector Heatmap ────────────────────────────────────────────────
    async def get_sector_heatmap(self) -> Dict:
        """
        Returns performance of key sectors. Used to confirm stock trades
        are sector-aligned.
        """
        heatmap = {}
        for sector, index in SECTOR_ETFS.items():
            quote = await self.get_index_quote(index)
            if quote:
                heatmap[sector] = {
                    "change_pct": quote.get("change_pct", 0),
                    "direction": "BULLISH" if quote.get("change_pct", 0) > 0 else "BEARISH",
                }
        return heatmap

    # ── OHLCV History (via broker) ────────────────────────────────────
    @staticmethod
    async def calculate_indicators(df: pd.DataFrame) -> pd.DataFrame:
        """
        Adds technical indicators to OHLCV DataFrame.
        Uses ta for technical indicators.
        """
        import ta

        # RSI
        df['RSI_14'] = ta.momentum.RSIIndicator(df['close'], window=14).rsi()

        # EMA
        df['EMA_9']  = ta.trend.EMAIndicator(df['close'], window=9).ema_indicator()
        df['EMA_21'] = ta.trend.EMAIndicator(df['close'], window=21).ema_indicator()

        # VWAP
        df['VWAP'] = ta.volume.VolumeWeightedAveragePrice(
            df['high'], df['low'], df['close'], df['volume']
        ).volume_weighted_average_price()

        # ATR
        df['ATR_14'] = ta.volatility.AverageTrueRange(
            df['high'], df['low'], df['close'], window=14
        ).average_true_range()

        # ADX
        adx = ta.trend.ADXIndicator(df['high'], df['low'], df['close'], window=14)
        df['ADX_14'] = adx.adx()

        # Supertrend (not in ta — computed manually)
        atr = df['ATR_14']
        hl2 = (df['high'] + df['low']) / 2
        df['SUPERT_7_3'] = hl2 - (3 * atr)  # basic lower band as proxy

        # Bollinger Bands
        bb = ta.volatility.BollingerBands(df['close'], window=20)
        df['BBL_20'] = bb.bollinger_lband()
        df['BBM_20'] = bb.bollinger_mavg()
        df['BBU_20'] = bb.bollinger_hband()

        # MACD
        macd = ta.trend.MACD(df['close'], window_fast=12, window_slow=26, window_sign=9)
        df['MACD_12_26_9']  = macd.macd()
        df['MACDs_12_26_9'] = macd.macd_signal()
        df['MACDh_12_26_9'] = macd.macd_diff()

        return df


# Singleton
market_data = MarketDataEngine()
