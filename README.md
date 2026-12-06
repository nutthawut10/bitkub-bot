# Bitkub Bot — AI Crypto Trading, Simulation Studio & Social Community

Production-grade automated crypto trading web application for **Bitkub (API v3 & v4)** built with Flask, Waitress, MySQL/SQLite, Chart.js 4, and Groq LLM AI.

## Key Features
- **9 Automated Trading Strategies:** Smart DCA, Multi-Coin Fund Rebalance, Value Averaging, RSI Mean Reversion, EMA 20/50 Trend, Grid Trader, Bollinger Breakout, Momentum Scalp, and **Groq LLM AI Trader (`LLM_AI`)** with Stop-Loss, Take-Profit, Trailing Stop, and Cooldown guards.
- **Backtest & Live Forward Test Lab:** Real Bitkub historical OHLC backtesting up to **5 Years (`7D` – `5Y`)**, 9-strategy side-by-side comparison leaderboard, and live real-time Forward Test with market signals.
- **Simulation Trading Studio (`/simulation`):** Full zero-refresh dynamic paper trading platform with live Bitkub prices, virtual THB sub-portfolios, Market & Limit orders (auto-fill on live price ticks), and live unrealized PnL.
- **Multi-Wallet Vaults (`/wallets`):** Isolate Main, Trading, Savings, Reserve (locked), and Custom vaults with hard per-bot budget caps (`max_allocation_thb`).
- **OctoBot Hub (`/octobot`):** TradingView Webhook Automation, Multi-Evaluator Signal Matrix (`RSI + EMA + MACD + BB`), One-Click Multi-Bot Profiles, and Telegram/Discord alerts.
- **Social Community & Facebook-Style Profiles (`/community`, `/u/<username>`):** Share trading ideas with coin/sentiment/strategy tags, 6-emotion reactions, live comments, follow system, and customizable member profiles.
- **Multi-User SaaS, PromptPay Auto-Payment & Admin Console (`/pricing`, `/admin/`, `/contact`):** 2-month free trial, Monthly/Lifetime plans, Thai PromptPay EMVCo QR + HMAC webhook, full Admin panel, and SEO (`/robots.txt`, `/sitemap.xml`, JSON-LD).
- **Modern iOS Design & Fold 7 Support:** Clean light/dark iOS design, Prompt font, Thai/English i18n, native-app zoom lock, and verified responsive layout down to `344×882px` (Galaxy Z Fold 7 cover screen).

## Quick Start
```bash
pip install -r requirements.txt
# Optional: create .env with DATABASE_URL and GROQ_API_KEY
python run.py
```
Open `http://127.0.0.1:4500/login`.

## Run Tests
```bash
python -m unittest test_logic.py -v
```
