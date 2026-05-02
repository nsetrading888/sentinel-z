# ⚡ Sentinel-X — Quantitative Trading Bot

> **A 24/7 cloud-native algorithmic trading system for the Indian equity and derivatives markets (NSE/BSE).**
> Built for Nifty, Bank Nifty, FinNifty options — with hard 15% daily drawdown protection.

---

## 📋 Table of Contents

1. [Architecture Overview](#architecture-overview)
2. [Prerequisites](#prerequisites)
3. [Installation Guide](#installation-guide)
   - [Local Setup](#local-setup)
   - [Cloud Deployment (VPS/AWS)](#cloud-deployment)
   - [Docker Deployment](#docker-deployment)
4. [Broker Configuration](#broker-configuration)
   - [Zerodha Kite](#zerodha-kite)
   - [Angel One SmartAPI](#angel-one-smartapi)
   - [Fyers](#fyers)
5. [TradingView Integration](#tradingview-webhook-setup)
6. [Running the Bot](#running-the-bot)
7. [Dashboard Guide](#dashboard-guide)
8. [Strategy System](#strategy-system)
9. [Backtesting Guide](#backtesting-guide)
10. [Risk Management Rules](#risk-management-rules)
11. [Telegram Bot Commands](#telegram-bot-commands)
12. [Troubleshooting](#troubleshooting)
13. [Patching & Updates](#patching--updates)
14. [FAQ](#faq)

---

## 🏗️ Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                        SENTINEL-X                               │
├─────────────┬───────────────┬──────────────┬────────────────────┤
│  Market     │  Strategy     │  Risk        │  Execution         │
│  Data       │  Engine       │  Manager     │  Engine            │
│  ─────────  │  ──────────   │  ─────────   │  ─────────────     │
│  NSE API    │  Momentum     │  Daily DD    │  Limit→Market      │
│  Option     │  IV Crush     │  Kill Switch │  Order Slicing     │
│  Chain      │  Mean Rev     │  Lot Sizing  │  Failover Broker   │
│  VIX        │  Custom       │  Position    │  Paper Mode        │
│  Heatmap    │  Builder      │  Limits      │                    │
├─────────────┴───────────────┴──────────────┴────────────────────┤
│  Signal Gateway: TradingView Webhooks │ Broker Webhooks         │
├────────────────────────────┬────────────────────────────────────┤
│  Alert Manager             │  Backtesting Engine                │
│  Telegram Bot + WhatsApp   │  Walk-Forward + Auto-Tune          │
├────────────────────────────┴────────────────────────────────────┤
│  Web Dashboard (Streamlit) · SQLite / PostgreSQL DB             │
└─────────────────────────────────────────────────────────────────┘
```

### Key Files

```
sentinel-x/
├── main.py                    ← Bot entry point (run this)
├── config/settings.py         ← All configuration (Pydantic)
├── core/
│   ├── risk_manager.py        ← Circuit breaker, kill switch, lot sizing
│   ├── market_data.py         ← NSE data, VIX, option chain, heatmap
│   ├── strategy_engine.py     ← All strategies + custom builder
│   ├── execution_engine.py    ← Order placement, slicing, failover
│   └── webhook_server.py      ← TradingView/broker signal receiver
├── backtesting/
│   └── backtest_engine.py     ← Full backtester + walk-forward
├── alerts/
│   └── alert_manager.py       ← Telegram + WhatsApp alerts
├── gui/
│   └── dashboard.py           ← Streamlit monitoring dashboard
├── data/
│   └── models.py              ← SQLAlchemy ORM (trade state DB)
├── strategies/                ← ← ← YOUR STRATEGY FILES LIVE HERE
│   ├── equity/                ← Stock strategies
│   ├── options/               ← Options strategies
│   ├── spreads/               ← Spread strategies
│   └── custom/                ← Your custom JSON strategies
├── logs/                      ← Auto-rotating daily log files
├── .env.example               ← Copy to .env and fill credentials
├── docker-compose.yml
├── Dockerfile
└── ecosystem.config.js        ← PM2 config (non-Docker)
```

---

## 🔧 Prerequisites

| Requirement | Version | Notes |
|---|---|---|
| Python | 3.10+ | 3.11 recommended |
| pip | Latest | `pip install --upgrade pip` |
| Node.js | 18+ | Only needed for PM2 deployment |
| PM2 | Latest | `npm i -g pm2` — for non-Docker |
| Docker | 24+ | For containerized deployment |
| RAM | 2 GB+ | 4 GB recommended for live trading |
| OS | Ubuntu 22.04 / macOS | Windows (WSL2 recommended) |

---

## 🚀 Installation Guide

### Local Setup

**Step 1: Clone / Extract the project**
```bash
cd ~
unzip sentinel-x.zip    # or: git clone <your-repo>
cd sentinel-x
```

**Step 2: Create Python virtual environment**
```bash
python3 -m venv venv
source venv/bin/activate          # Linux/macOS
# venv\Scripts\activate           # Windows
```

**Step 3: Install dependencies**
```bash
pip install --upgrade pip
pip install -r requirements.txt
```
> ⏱️ This takes 3–5 minutes. TA-Lib may require system packages (see Troubleshooting).

**Step 4: Configure your credentials**
```bash
cp .env.example .env
nano .env           # or use any text editor
```
Fill in your broker credentials, Telegram token, and capital settings (see [Broker Configuration](#broker-configuration)).

**Step 5: Initialize the database**
```bash
python -c "import asyncio; from data.models import init_db; asyncio.run(init_db())"
```

**Step 6: Run in Paper Trading mode first** ✅
```bash
# In .env: ENV=paper
python main.py
```

**Step 7: Open the Dashboard**
```bash
# In a new terminal:
streamlit run gui/dashboard.py
# Open: http://localhost:8501
```

---

### Cloud Deployment

**Recommended: AWS EC2 t3.small / DigitalOcean 2GB Droplet / Hetzner CX21**

```bash
# On your VPS (Ubuntu 22.04):
sudo apt update && sudo apt upgrade -y
sudo apt install python3.11 python3.11-venv python3-pip git curl -y

# Install Node.js (for PM2)
curl -fsSL https://deb.nodesource.com/setup_18.x | sudo -E bash -
sudo apt-get install -y nodejs
npm install -g pm2

# Upload your project (from local machine):
scp -r ./sentinel-x user@YOUR_VPS_IP:~/

# On the VPS:
cd ~/sentinel-x
python3.11 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Configure .env
cp .env.example .env && nano .env

# Start with PM2 (auto-restarts on crash)
pm2 start ecosystem.config.js
pm2 save
pm2 startup    # Follow the instructions to survive reboots

# Monitor
pm2 logs sentinel-bot
pm2 status
```

**Open Dashboard Port on VPS:**
```bash
sudo ufw allow 8501/tcp   # Dashboard
sudo ufw allow 5000/tcp   # Webhook server
```

---

### Docker Deployment

```bash
# Build and start all services
docker-compose up -d --build

# Check logs
docker-compose logs -f sentinel-bot

# Restart just the bot
docker-compose restart sentinel-bot

# Stop everything
docker-compose down
```

Access Dashboard: `http://YOUR_IP:8501`
Webhook endpoint: `http://YOUR_IP:5000/webhook/tv`

---

## 🔑 Broker Configuration

### Zerodha Kite

1. Go to [kite.trade/developers](https://kite.trade/developers) → Create App
2. Set Redirect URL to `http://127.0.0.1`
3. Copy `api_key` and `api_secret` to `.env`
4. For TOTP auto-login:
   - Enable 2FA on your Zerodha account
   - Get the TOTP secret from the QR code (use any TOTP app to scan it first, then find the secret key in app settings)
   - Set `ZERODHA_TOTP_SECRET=xxxxx` in `.env`
5. The bot auto-refreshes the access token daily at 8:50 AM IST

```env
ZERODHA_API_KEY=abcdef1234
ZERODHA_API_SECRET=your_secret_here
ZERODHA_USER_ID=ZX1234
ZERODHA_PASSWORD=your_password
ZERODHA_TOTP_SECRET=BASE32TOTPSECRET
```

### Angel One SmartAPI

1. Login to [smartapi.angelbroking.com](https://smartapi.angelbroking.com)
2. Create an app → get API Key
3. Enable TOTP in your Angel account settings

```env
ANGEL_API_KEY=abc123xyz
ANGEL_CLIENT_ID=A123456
ANGEL_PASSWORD=your_password
ANGEL_TOTP_SECRET=BASE32SECRET
```

### Fyers

1. Go to [myapi.fyers.in](https://myapi.fyers.in) → Apps → Create App
2. Set redirect URL, get App ID and Secret

```env
FYERS_APP_ID=XYZ12345-100
FYERS_SECRET_KEY=your_secret
```

---

## 📡 TradingView Webhook Setup

1. In TradingView, go to your Alert → "Notifications" tab
2. Enable **Webhook URL** and enter:
   ```
   http://YOUR_VPS_IP:5000/webhook/tv
   ```
3. Set Alert Message to this JSON format:
   ```json
   {
     "symbol": "{{ticker}}",
     "action": "{{strategy.order.action}}",
     "entry": {{close}},
     "sl": {{plot_0}},
     "target": {{plot_1}},
     "strategy": "my_pine_strategy",
     "option_type": "CE"
   }
   ```
4. Add webhook secret header in `.env`:
   ```env
   WEBHOOK_SECRET=your_random_secret_here
   ```

**Pine Script v5 Example:**
```pine
//@version=5
strategy("Sentinel-X Signal", overlay=true)

// Your strategy logic here
longCondition = ta.crossover(ta.ema(close, 9), ta.ema(close, 21))
if longCondition
    alert('{"symbol":"' + syminfo.ticker + '","action":"BUY","entry":' + str.tostring(close) + ',"sl":' + str.tostring(close * 0.99) + ',"target":' + str.tostring(close * 1.03) + ',"strategy":"ema_cross"}', alert.freq_once_per_bar_close)
```

---

## ▶️ Running the Bot

### Modes

| Mode | Command | Description |
|---|---|---|
| **Paper Trading** | `ENV=paper python main.py` | Simulate trades, no real orders |
| **Live Trading** | `ENV=production python main.py` | Real broker orders |
| **Backtest** | Use dashboard or CLI below | Historical strategy testing |

### Start Commands

```bash
# Activate virtualenv first
source venv/bin/activate

# Paper mode (recommended to start)
python main.py

# Live mode
ENV=production python main.py

# Dashboard only
streamlit run gui/dashboard.py

# Webhook server only (if running separately)
uvicorn core.webhook_server:app --host 0.0.0.0 --port 5000

# Run a quick backtest via CLI
python -c "
import asyncio
from backtesting.backtest_engine import backtest_engine

async def run():
    result = await backtest_engine.run('momentum_breakout', 'NIFTY', days_back=60)
    print(result.to_dict())

asyncio.run(run())
"
```

---

## 📊 Dashboard Guide

Open `http://localhost:8501` (or `http://YOUR_VPS_IP:8501`)

| Tab | Description |
|---|---|
| **📊 Dashboard** | Live PnL, equity curve, sector heatmap, open trades |
| **📈 Positions** | All open positions with real-time P&L |
| **🔬 Backtest** | Run backtests, walk-forward, auto-suggest best trade |
| **⚙️ Strategies** | View/create custom strategies in the JSON builder |
| **📋 Logs** | Decision audit log — every entry reason is recorded |

**One-Click Pause:** Sidebar → "⏹ KILL" button pauses all new trades and triggers emergency exit.

---

## 🎯 Strategy System

### Built-in Strategies

| Name | Type | Best VIX | Description |
|---|---|---|---|
| `momentum_breakout` | Option Buying | >16 | ADX + VWAP + RSI triple confirmation |
| `iv_crush_spread` | Option Selling | <18 | ATM straddle when IV Rank > 80% |
| `mean_reversion_bollinger` | Equity/Options | <15 | Bollinger Band mean reversion |

### Adding a Custom Strategy

**Method 1: JSON File** (recommended)

Create a file in `strategies/custom/my_strategy.json`:
```json
{
  "name": "my_macd_strategy",
  "description": "MACD histogram + RSI combo",
  "action": "BUY",
  "conditions": [
    {"indicator": "MACD_12_26_9", "op": ">", "value": 0},
    {"indicator": "RSI_14", "op": ">", "value": 50},
    {"indicator": "close", "op": ">", "indicator2": "EMA_21"}
  ],
  "logic": "AND",
  "sl_atr_mult": 1.5,
  "target_rr": 3.0
}
```
The bot loads it automatically on next restart.

**Method 2: Dashboard Builder**
Go to `⚙️ Strategies` → `🛠️ Custom Builder` tab → enter JSON → click Save.

**Supported indicators (auto-calculated from pandas_ta):**
`RSI_14`, `EMA_9`, `EMA_21`, `EMA_50`, `VWAP_D`, `ATRr_14`, `ADX_14`, `BBU_20_2.0`, `BBL_20_2.0`, `MACD_12_26_9`, `SUPERTd_7_3.0`

---

## 🔬 Backtesting Guide

### Basic Backtest
```python
from backtesting.backtest_engine import backtest_engine
import asyncio

async def main():
    result = await backtest_engine.run(
        strategy_name="momentum_breakout",
        symbol="NIFTY",
        days_back=90,
        capital=500_000,
    )
    print(f"Win Rate: {result.win_rate:.1f}%")
    print(f"Net PnL (after costs): ₹{result.net_pnl_after_costs:,.0f}")
    print(f"Max Drawdown: {result.max_drawdown:.1f}%")
    print(f"Sharpe Ratio: {result.sharpe_ratio:.2f}")

asyncio.run(main())
```

### Walk-Forward (Auto-Tune)
```python
async def wf():
    result = await backtest_engine.walk_forward(
        strategy_name="momentum_breakout",
        symbol="NIFTY",
        param_grid={
            "adx_min": [20, 25, 30],
            "atr_sl_multiplier": [1.0, 1.5, 2.0],
        },
        windows=4,
    )
    print(result)
asyncio.run(wf())
```

### Auto-Suggest Best Trade
```python
async def suggest():
    result = await backtest_engine.suggest_best_trade(
        symbols=["NIFTY", "BANKNIFTY", "FINNIFTY"],
    )
    print(result["recommendation"])
asyncio.run(suggest())
```

### Cost Model
Every backtest automatically deducts:
- ₹20 brokerage (entry + exit = ₹40)
- 0.05% STT on options
- 0.5% slippage simulation

If `is_profitable_after_costs = False` → the bot will **not** go live with that strategy.

---

## 🛡️ Risk Management Rules

| Rule | Default | Config Key |
|---|---|---|
| Daily Drawdown Kill Switch | 15% | `DAILY_DRAWDOWN_LIMIT_PCT` |
| Soft Alert (Telegram warning) | 8% | `SOFT_DRAWDOWN_ALERT_PCT` |
| Lot size reduction trigger | 5% loss | `REDUCE_SIZE_AFTER_LOSS_PCT` |
| Lot size after trigger | 50% | Hardcoded |
| Max concurrent positions | 5 | `MAX_OPEN_POSITIONS` |
| Risk per trade | 1% of capital | `RISK_PER_TRADE_PCT` |
| Default R:R ratio | 1:3 | `REWARD_RISK_RATIO` |
| Max orders per second (fat finger) | 5 | `MAX_ORDERS_PER_SECOND` |
| Max bid-ask spread | 1.5% | `MAX_BID_ASK_SPREAD_PCT` |
| Order timeout before market | 2 sec | `ORDER_TIMEOUT_SECONDS` |
| Max slippage allowed | 0.2% | `MAX_SLIPPAGE_PCT` |

### VIX Regime Rules
| VIX Level | Regime | Bot Behaviour |
|---|---|---|
| < 15 | Low Volatility | Mean Reversion / Option Selling preferred |
| 15–20 | Neutral | All strategies active |
| > 20 | High Volatility | Breakout / Option Buying preferred |
| 1hr change > 10% | Emergency | Hedge-Only mode — only spreads allowed |

---

## 🤖 Telegram Bot Commands

| Command | Action |
|---|---|
| `/kill` | **Emergency exit** — closes all positions + halts all trading |
| `/pause` | Halt new entries (keeps tracking existing positions) |
| `/resume` | Re-enable trading |
| `/status` | Show live P&L, open positions, drawdown, win rate |
| `/help` | List all commands |

**Setup:**
1. Message [@BotFather](https://t.me/BotFather) → `/newbot` → get token
2. Set `TELEGRAM_BOT_TOKEN=` and `TELEGRAM_CHAT_ID=` in `.env`
3. To get your Chat ID: message [@userinfobot](https://t.me/userinfobot)

---

## 🔧 Troubleshooting

### TA-Lib installation fails
```bash
# Ubuntu/Debian
sudo apt-get install -y ta-lib
pip install TA-Lib

# macOS
brew install ta-lib
pip install TA-Lib

# If still failing, use pandas-ta instead (already in requirements.txt)
```

### NSE API returning 401/403
NSE blocks requests without valid cookies. The bot auto-refreshes cookies. If persistent:
```python
# Manually test NSE access
import requests
s = requests.Session()
s.get("https://www.nseindia.com/")
r = s.get("https://www.nseindia.com/api/allIndices")
print(r.status_code)
```
> 💡 Cloud VPS IPs are sometimes blocked by NSE. Use a datacenter in India (Mumbai) for reliability, or add a proxy.

### Broker API Token Expired
Zerodha access tokens expire at 6 AM. The bot handles auto-refresh if TOTP secret is set.
```bash
# Manual refresh:
python scripts/refresh_token.py
```

### Bot crashes silently
```bash
# Check PM2 logs
pm2 logs sentinel-bot --lines 100

# Check application logs
tail -f logs/sentinel_$(date +%Y-%m-%d).log

# Docker logs
docker-compose logs --tail=100 sentinel-bot
```

### Port 8501 / 5000 already in use
```bash
# Find and kill the occupying process
sudo lsof -i :8501
sudo kill -9 <PID>
```

### Database locked (SQLite)
If running multiple instances:
```bash
rm data/db/sentinel.db    # Only do this if safe to lose trade history
python -c "import asyncio; from data.models import init_db; asyncio.run(init_db())"
```
For production, switch to PostgreSQL: set `DB_URL=postgresql://...` in `.env`.

### Telegram bot not responding
```bash
# Test your token
curl "https://api.telegram.org/bot<YOUR_TOKEN>/getMe"

# Test sending a message
curl -X POST "https://api.telegram.org/bot<YOUR_TOKEN>/sendMessage" \
  -d "chat_id=<YOUR_CHAT_ID>&text=Test"
```

### Webhook not receiving TradingView alerts
```bash
# Check if webhook server is running
curl http://localhost:5000/health

# Test with a mock signal
curl -X POST http://localhost:5000/webhook/tv \
  -H "Content-Type: application/json" \
  -d '{"symbol":"NIFTY","action":"BUY","entry":19500,"sl":19400,"target":19700,"strategy":"test"}'
```
> Make sure port 5000 is open in your VPS firewall.

---

## 🔄 Patching & Updates

The bot is designed to be updated without full restarts.

### Apply a patch (new strategy, bug fix):
```bash
# Pull update
git pull origin main

# Restart just the bot (not DB or Redis)
pm2 restart sentinel-bot

# Or Docker:
docker-compose up -d --build sentinel-bot
```

### Update strategy parameters without restart:
Edit any `.json` file in `strategies/` folder.
The bot reloads strategies at each daily reset (9:15 AM) and after walk-forward analysis.

### Add a new broker:
1. Create a new class in `core/execution_engine.py` inheriting `BrokerBase`
2. Add it to `_init_broker()` method
3. Set `PRIMARY_BROKER=your_broker` in `.env`

---

## ❓ FAQ

**Q: Can I run multiple bots simultaneously?**
A: Yes. Use separate `.env` files with different capital allocations and run in different directories.

**Q: How does the bot handle NSE market holidays?**
A: It checks market hours (9:16 AM – 3:30 PM IST) before scanning. On holidays, it simply sleeps until next market day.

**Q: What happens if my internet goes down mid-trade?**
A: The bot stores all open trade state in the SQLite database. On restart, it reads active positions and resumes tracking SL/targets. Set `RESTART_ON_CRASH=true` in `.env`.

**Q: Can I trade US markets with this?**
A: Not natively. The NSE-specific code (option chain, VIX, lot sizes) is India-specific. However, the strategy engine and risk manager are generic.

**Q: How do I switch from Paper to Live?**
A: Change `ENV=production` in `.env` and restart. Make sure broker credentials are configured and tested first.

**Q: What are realistic returns?**
A: Backtests show 2–4% monthly with the default strategies. Real returns depend on market conditions, execution quality, and your position sizing. Always paper trade for at least 2 weeks before going live.

---

## 📞 Support & Customization

- 📁 All strategies: `strategies/` folder
- 📋 All logs: `logs/sentinel_YYYY-MM-DD.log`  
- 🗄️ Trade history: `data/db/sentinel.db` (open with DB Browser for SQLite)
- ⚙️ All settings: `.env` file

> **⚠️ Disclaimer:** This software is for educational purposes. Algorithmic trading involves substantial financial risk. Always paper trade before using real capital. Past backtest performance does not guarantee future results.

---

*Sentinel-X v1.0.0 · Built for NSE/BSE · Python 3.11*
