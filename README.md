<div align="center">

<img src="app/static/img/og-banner.png" alt="Stupid Bot Banner" width="100%" style="max-width: 960px; border-radius: 16px;" />

# Stupid Bot — AI Automated Crypto Trading Platform

**Production-Grade Multi-User Crypto Trading Bot, SmartTrade Terminal, Dedicated Bot Vaults, Agentic AI Assistant & Social Community for Bitkub THB Spot**

[![Live Production](https://img.shields.io/badge/Live-saving.nutthawut.dev-1652F0?style=flat-square&logo=googlechrome&logoColor=white)](https://saving.nutthawut.dev)
[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-Waitress%20WSGI-0F172A?style=flat-square&logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![Bitkub API](https://img.shields.io/badge/Bitkub%20API-v3%20%2F%20v4-15803D?style=flat-square)](https://github.com/bitkub/bitkub-official-api-docs)
[![LINE OA](https://img.shields.io/badge/LINE%20OA-@091icunf-06C755?style=flat-square&logo=line&logoColor=white)](https://saving.nutthawut.dev/octobot)
[![Unit Tests](https://img.shields.io/badge/Tests-112%20Passed-15803D?style=flat-square)](test_logic.py)

[English](#-english) • [ภาษาไทย](#-ภาษาไทย) • [Screenshots](#-screenshots--visual-showcase) • [Architecture](#-system-architecture) • [Quick Start](#-quick-start--deployment)

</div>

---

## 📸 Screenshots & Visual Showcase

### 1. Portfolio Dashboard & 3Commas-Grade SmartTrade Terminal (Light & Dark Mode)
| Portfolio Dashboard (Light) | SmartTrade Terminal (Dark) |
| :---: | :---: |
| <img src="docs/screenshots/dashboard-light.png" alt="Dashboard Light Mode" width="100%" /> | <img src="docs/screenshots/smart-trade-dark.png" alt="SmartTrade Terminal Dark Mode" width="100%" /> |

### 2. Dedicated Bot Vaults, Auto-Save Wallet DCA & Multi-Strategy Bot Control
| Dedicated Bot Vaults & Wallet DCA | Bot Control & Linked Vaults (Dark) |
| :---: | :---: |
| <img src="docs/screenshots/wallets-vaults.png" alt="Multi-Wallet Vaults & Auto-Save DCA" width="100%" /> | <img src="docs/screenshots/bot-control-dark.png" alt="Bot Control Dark Mode" width="100%" /> |

### 3. Agentic AI Chatbot (Web + LINE OA) & LINE Rich Menu (`@091icunf`)
| Floating Agentic AI Chat (Dark) | Clean 6-Tile LINE Rich Menu (`2500×1686`) |
| :---: | :---: |
| <img src="docs/screenshots/web-ai-chat-dark.png" alt="Floating Agentic AI Chat" width="100%" /> | <img src="app/static/img/line-rich-menu.png" alt="LINE Rich Menu" width="100%" /> |

### 4. Social Trading Community, Member Profiles & Per-User Isolated Settings
| Social Trading Community | Facebook-Style Member Profile |
| :---: | :---: |
| <img src="docs/screenshots/community-social.png" alt="Social Community" width="100%" /> | <img src="docs/screenshots/profile-social.png" alt="Member Profile" width="100%" /> |

| Per-User Isolated Settings Hub | Galaxy Z Fold 7 (`344×882`) Native Mobile UI |
| :---: | :---: |
| <img src="docs/screenshots/settings-per-user.png" alt="Per-User Settings" width="100%" /> | <img src="docs/screenshots/fold7-mobile.png" alt="Fold 7 344px Mobile UI" width="240" /> |

---

## 🇬🇧 English

### Overview
**Stupid Bot** is a full-stack, multi-tenant crypto trading automation platform built specifically for **Bitkub (THB Spot)** with a calm, institutional Fintech interface (Light & Dark mode, Desktop `1440px+`, Mobile `390px`, and true Galaxy Z Fold 7 `344px` cover screen support). The product is free after admin approval: no monthly plans, credits, or checkout. Every user gets strictly isolated API credentials (Fernet AES encrypted), dedicated per-bot vaults, free ฿100,000 Paper Simulation, Groq LLM AI market intelligence, and a unified Agentic AI Assistant across both the Web App and LINE Official Account.

### Core Features

#### 1. 12 Automated Trading Strategies + 3Commas-Style Enhancements
- **Low Risk / Long-Term:** `Smart DCA` (with **3Commas-style Safety Orders** averaging down), `Portfolio Rebalance` (Single-Coin or **Multi-Coin Fund Basket**), `Value Averaging` (EMA-aware dip accumulation).
- **Medium Risk / Swing:** `RSI Mean Reversion`, `EMA Trend Following (20/50)`, `Grid Trading` (auto-seeded bounds), `CDC Action Zone`, `MACD Trend`.
- **High Risk / AI:** `Bollinger Breakout`, `Fast Momentum Scalper`, and **`Groq AI Trader (LLM_AI)`** powered by `openai/gpt-oss-120b` with automatic model fallback and cooldown protection.
- **Custom:** `Custom Rules` so members can define buy/sell conditions from RSI, EMA, price, percent change, and volume.
- **Universal Risk Controls:** Stop-Loss, Take-Profit, Trailing Stop, Cooldown, Per-User **Global Daily Circuit Breaker (%)**, and **100% Free Paper Mode** (runs every strategy without Bitkub API keys).

#### 2. SmartTrade Terminal (`/smart-trade`)
- Live Bitkub OHLC chart (`15m / 1H / 4H / 1D`) with real-time horizontal **Entry / TP1 / TP2 / TP3 / SL** target overlays.
- **Split Take-Profit (up to 3 steps)** + **Trailing Take-Profit** + **Auto Move SL to Breakeven after TP1** + live Risk/Reward bar.
- **1-Click Groq AI Entry & TP/SL Suggestion** directly inside the terminal.
- 1-minute background monitor in `APScheduler` with real-time LINE OA execution receipts and 1-click Close at Market.

#### 3. Dedicated Per-Bot Vaults, Auto-Save Wallet DCA & 0.25% Net Fee Accounting (`/wallets`)
- **Dedicated Bot Vault (`BOT_VAULT`):** Automatically creates an isolated vault per bot (or assign/switch manually) separating cash THB, held coin quantity, and cost basis per bot so bots never collide on shared Bitkub balances.
- **Auto-Save Wallet DCA (`WalletDcaRule`):** Schedule recurring transfers (`daily` / `weekly` / `monthly`, Asia/Bangkok time) from Main Wallet into any bot vault — accumulate savings safely during downtrends.
- **Full-Wallet Deploy (`FULL_WALLET`):** Ideal for trend strategies like `CDC Action Zone` — accumulate THB in Red Zone, automatically deploy 100% of vault cash in Green Zone, optionally deploy mid-trend top-ups, and compound net proceeds back into the vault on Red Zone exits.
- **Institutional Net Fee Accounting:** Tracks exact `gross_cost`, `net_cost`, `0.25%` Bitkub exchange fee (or real API fill fee), weighted-average net cost basis, realized PnL, unrealized PnL (net of estimated exit fee), and cumulative fees paid.

#### 4. Unified Agentic AI Chatbot (Web Floating Dock + LINE OA `@091icunf`)
- **Persistent Multi-Turn Memory (`ChatMessage`):** Remembers conversation history per user across turns in MySQL with a 1-click Clear History control.
- **8 User-Scoped Agentic Tools:** `get_portfolio_summary`, `list_bots`, `toggle_bot`, `create_paper_bot`, `create_price_alert`, `open_paper_smart_trade`, `analyze_coin`, and `get_morning_top_coins`.
- **LINE Official Account Integration:** Clean `2500×1686` 6-tile Rich Menu, secure 10-minute One-Time Link Code (`LNK-XXXXXX`), 08:00 AM Morning LLM Top-Coins Briefing, 21:00 PM Evening PnL Recap, real-time trade receipts, and natural-language chat commands.

#### 5. Backtest Lab, Simulation Studio, OctoBot Hub & Social Community
- **5-Year Backtest & Live Forward Test Lab:** Historical Bitkub OHLC backtesting vs Buy & Hold benchmark + live bot forward-test tracking.
- **Zero-Refresh Simulation Studio (`/simulation`):** ฿100,000 virtual portfolio with Market/Limit orders (auto-matched every 1 min in background) and simulated sub-vaults.
- **OctoBot Hub (`/octobot`):** Live Multi-Evaluator Signal Matrix (RSI + EMA + MACD + Bollinger), 1-click Strategy Profiles, and TradingView Webhook Automation.
- **Social Community & Profiles (`/community`, `/u/<username>`):** Avatar/Cover/Post photo uploads (Pillow EXIF-stripped & auto-resized), Pin Post, Reactions, Comments & `@mention` notifications, `$COIN`/`#COIN` auto-linking, Bookmarks, Follow/Block/Report, and Admin Moderation Queue.

---

## 🇹🇭 ภาษาไทย

### ภาพรวมระบบ
**Stupid Bot** คือแพลตฟอร์มบอทเทรดคริปโตอัตโนมัติระดับ Production สำหรับกระดาน **Bitkub (THB Spot)** ที่ออกแบบด้วย Design System สไตล์ Fintech เรียบหรูเป็นหนึ่งเดียวทั้งเว็บ (รองรับทั้ง Light/Dark Mode, Desktop `1440px+`, มือถือ `390px` และหน้าจอนอก Galaxy Z Fold 7 `344px`) ใช้งานฟรีหลังแอดมินอนุมัติ ไม่มีแพ็กเกจรายเดือน ระบบเครดิต หรือการชำระเงิน รองรับหลายผู้ใช้งานแบบแยกบัญชีอิสระ 100% เข้ารหัส API Key ด้วย Fernet AES พร้อมพอร์ตจำลองฟรี ฿100,000, Groq AI วิเคราะห์ตลาด, แชทบอท Agentic ทั้งบนเว็บและ LINE OA

### ฟีเจอร์หลักครบวงจร

#### 1. บอทเทรดอัตโนมัติ 12 กลยุทธ์ + ฟีเจอร์ระดับ 3Commas
- **ความเสี่ยงต่ำ / ออมระยะยาว:** `Smart DCA` (รองรับ **Safety Orders ไม้ถัวเฉลี่ยแบบ 3Commas**), `Rebalance` (เหรียญเดียวและ **กองทุนหลายเหรียญ Multi-Coin Fund**), `Value Averaging`
- **ความเสี่ยงปานกลาง / เทรดรอบ:** `RSI Mean Reversion`, `EMA Trend Following (20/50)`, `Grid Trading`, `CDC Action Zone`, `MACD Trend`
- **ความเสี่ยงสูง / AI:** `Bollinger Breakout`, `Fast Momentum Scalper` และ **`Groq AI Trader (LLM_AI)`** ขับเคลื่อนด้วยโมเดล `openai/gpt-oss-120b` พร้อมระบบ Auto-Fallback
- **ออกแบบเอง:** `Custom Rules` ให้สมาชิกตั้งเงื่อนไขซื้อขายจาก RSI, EMA, ราคา, % เปลี่ยนแปลง และปริมาณซื้อขาย
- **ระบบบริหารความเสี่ยง:** Stop-Loss, Take-Profit, Trailing Stop, Cooldown, **Global Daily Circuit Breaker (%)** รายบัญชี และ **โหมดจำลอง (Paper Mode) ฟรี 100%** (รันได้ครบทุกกลยุทธ์โดยไม่ต้องใส่ Bitkub API Key)

#### 2. SmartTrade Terminal (`/smart-trade`)
- กราฟราคาสดจาก Bitkub (`15m / 1H / 4H / 1D`) พร้อมเส้นประ **Entry / TP1 / TP2 / TP3 / Stop-Loss** บนกราฟแบบเรียลไทม์
- **แบ่งขายทำกำไร 3 ไม้ (Split TP)** + **Trailing Take-Profit** + **เลื่อน SL มาจุดคุ้มทุนอัตโนมัติหลัง TP1 (Breakeven)** + แถบคำนวณ Risk/Reward
- ปุ่ม **"Groq AI แนะนำจุดเข้า + TP/SL"** ในคลิกเดียว และแจ้งเตือนเข้า LINE ทันทีเมื่อออเดอร์แตะเป้า

#### 3. กระเป๋าแยกบอทอัตโนมัติ, ระบบออม DCA เข้ากระเป๋า และบัญชีสุทธิรวมค่า Fee 0.25% (`/wallets`)
- **กระเป๋าแยกบอทส่วนตัว (`BOT_VAULT`):** สร้างกระเป๋าแยกเฉพาะบอทอัตโนมัติตอนสร้างบอท (หรือปรับย้ายเองได้) แยกทั้งเงินสด THB, จำนวนเหรียญที่ถือ และต้นทุนสุทธิ ป้องกันบอทขายชนเหรียญกัน
- **ตั้งออมอัตโนมัติเข้ากระเป๋า (`WalletDcaRule`):** ตั้งเวลาโอนเงินจากกระเป๋าหลัก (Main) เข้ากระเป๋าบอทแบบ รายวัน / รายสัปดาห์ / รายเดือน ตามเวลาไทย (`UTC+7`) หรือกดเติมเงินเองเมื่อไรก็ได้
- **โหมดใช้เงินทั้งหมดในกระเป๋า (`FULL_WALLET`):** เหมาะมากกับ `CDC Action Zone` และบอทตามเทรนด์ — ช่วงขาลงค่อยๆ ออมเงินสะสมไว้เป็น THB ในกระเป๋า พอเข้าโซนเขียวบอทหยิบเงินทั้งหมดไปซื้อ และเมื่อเข้าโซนแดงขายเฉพาะเหรียญของกระเป๋านั้นกลับเป็น THB ทบต้นต่อรอบหน้า
- **คำนวณต้นทุนกำไรสุทธิรวมค่าธรรมเนียม Bitkub (`0.25%`):** แยกชัดทั้ง `gross_cost`, `net_cost`, `fee_thb`, ต้นทุนเฉลี่ยสุทธิ, กำไรที่ปิดแล้ว/ยังไม่ปิด (หักค่า Fee ขายคาดการณ์) และค่า Fee สะสม

#### 4. แชทบอท Agentic AI พร้อมจำประวัติการคุย (บนเว็บ + LINE OA `@091icunf`)
- **จำบริบทการสนทนาข้ามรอบ (`ChatMessage`):** บันทึกประวัติแชทแยกตามผู้ใช้บน MySQL คุยต่อเนื่องได้ทั้งบนหน้าเว็บ (มุมล่างขวาคู่กับปุ่ม Scroll-Up) และในแชท LINE
- **สั่งงานจริงแบบ Agentic ได้ 8 คำสั่ง (จำกัดสิทธิ์เฉพาะบัญชีตัวเอง):** สรุปพอร์ต, ดูรายการบอท, เปิด/ปิดบอท, สร้างบอทจำลอง, ตั้งแจ้งเตือนราคา, เปิด SmartTrade จำลอง, วิเคราะห์เหรียญสดด้วย Groq AI และคัด 3 เหรียญเด่นวันนี้
- **LINE Official Account (`@091icunf`):** Rich Menu 6 ปุ่มสไตล์ Clean iOS, เชื่อมบัญชีปลอดภัยด้วย One-Time Link Code (`LNK-XXXXXX`), สรุปเหรียญเด่น AI 08:00 น., สรุปพอร์ตเย็น 21:00 น. และแจ้งเตือนทุกการซื้อ-ขาย

#### 5. Backtest ย้อนหลัง 5 ปี, พอร์ตจำลอง, OctoBot Hub และชุมชนเทรด Social
- **Backtest & Forward Test:** ทดสอบกลยุทธ์ย้อนหลังด้วยแท่งเทียนจริงจาก Bitkub เทียบ Buy & Hold
- **Simulation Studio (`/simulation`):** พอร์ตจำลอง ฿100,000 รองรับ Market & Limit Order (แมตช์อัตโนมัติทุก 1 นาที)
- **OctoBot Hub (`/octobot`):** Signal Matrix สด (RSI + EMA + MACD + Bollinger), โปรไฟล์บอท 1-Click และ TradingView Webhook
- **Social Community & Profile (`/community`, `/u/<username>`):** อัปโหลดรูปโปรไฟล์/ภาพปก/แนบรูปกราฟในโพสต์ (ล้าง EXIF + ย่อขนาดอัตโนมัติด้วย Pillow), ปักหมุดโพสต์, กดรีแอคชัน, คอมเมนต์ & แจ้งเตือน `@mention`, คลิกลิงก์ `$BTC`/`#BTC`, บันทึกโพสต์, ค้นหาสมาชิก และระบบตรวจสอบรายงานสำหรับ Admin

---

## 🏗 System Architecture

```mermaid
flowchart LR
    User["Web / Mobile / Fold 7 Browser"] -->|HTTPS TLS 1.3| Nginx["Nginx Reverse Proxy<br/>HSTS + Gzip + Static Cache"]
    Android["Android App (Capacitor)<br/>Google Play Closed Testing"] -->|HTTPS + App Links| Nginx
    LineUser["LINE App (@091icunf)"] -->|Webhook HTTPS| Nginx
    Nginx --> Waitress["Flask + Waitress WSGI<br/>Port 8005 / 4500"]

    subgraph Core["Stupid Bot Platform"]
        Waitress --> Auth["Auth & Multi-Tenant<br/>Fernet AES + CSRF + Email OTP"]
        Waitress --> Trading["Trading Engine (12 Strategies)<br/>SmartTrade + Bot Vaults"]
        Waitress --> Agent["Unified Agentic AI Brain<br/>Groq LLM + 8 Tools + Memory"]
        Waitress --> Social["Social Community & Alerts<br/>Service Worker + In-App Notifs"]
        Scheduler["APScheduler (1-Min Cycle)<br/>Bots, SmartTrade, DCA, Alerts"] --> Trading
    end

    Trading <--> Bitkub["Bitkub REST API v3/v4<br/>Pooled + Retry + Cache"]
    Agent <--> Groq["Groq LLM API<br/>gpt-oss-120b / qwen3.8"]
    Trading --> DB[("MariaDB / MySQL / SQLite<br/>utf8mb4 Multi-Tenant Schema")]
    Auth --> DB
    Social --> DB
    Auth --> Gmail["Gmail SMTP (STARTTLS)<br/>OTP, Approvals, Play Invites"]
    Social --> LineAPI["LINE Messaging API<br/>Flex Cards + Rich Menu"]
```

---

## 🛠 Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Backend** | Python 3.11+, Flask, Flask-Login, SQLAlchemy, Waitress WSGI, APScheduler |
| **Database** | MariaDB 10.6 / MySQL 8+ (Production `utf8mb4_unicode_ci` + DB Gateway) / SQLite (Local & Tests) |
| **AI & Messaging** | Groq LLM (`openai/gpt-oss-120b`, `qwen/qwen3.8-27b`), LINE Messaging API, Gmail SMTP (`STARTTLS` OTP & Branded HTML) |
| **Frontend** | Bootstrap 5.3, Custom Fintech CSS (`modern.css`), Chart.js 4, Service Worker (`sw.js`), Prompt Font, TH/EN i18n |
| **Mobile** | Capacitor 6 Android App (`com.quehome.bitkubbot`, Google Play Closed Testing Alpha) |
| **Security** | Fernet AES Secret Encryption, CSRF Protection, `ProxyFix`, HSTS, CSP, Rate Limiting, Pillow Image Validation |
| **DevOps** | Vultr Linux + Nginx (Gzip Level 6, Static Cache) + Let's Encrypt SSL (Certbot), Daily Automated DB Backups |

---

## 🚀 Quick Start & Deployment

### 1. Clone & Install Dependencies
```bash
git clone https://github.com/nutthawut10/bitkub-bot.git
cd bitkub-bot
pip install -r requirements.txt
```

### 2. Configure Environment Variables (`.env`)
Create a `.env` file in the project root (never commit `.env` to Git):
```env
SECRET_KEY=replace-with-strong-random-secret
DATABASE_URL=mysql+pymysql://user:password@127.0.0.1:3306/bitkub_bot?charset=utf8mb4
# Or omit DATABASE_URL to run locally on SQLite (instance/bitkub_bot.db)
SESSION_COOKIE_SECURE=1
PORT=4500
OPEN_BROWSER=0
```

### 3. Run the Server
```bash
# Production WSGI server (Waitress + Background Scheduler)
python run.py
```
Access the app at `http://127.0.0.1:4500` (or behind Nginx HTTPS at `https://saving.nutthawut.dev`).

### 4. Run Full Unit Test Suite (112 Tests)
```bash
python -m unittest test_logic.py -v
```

---

## 🔒 Security & Multi-User Isolation Highlights
- **Per-User Encryption:** Bitkub API Keys, Secrets, Telegram Bot Tokens, and Discord Webhooks are Fernet-encrypted per user (`app/models.py`).
- **One-Time LINE Linking:** Users link LINE via a 10-minute `LNK-XXXXXX` code generated after web login; global LINE OA & Rich Menu configuration is strictly admin-only.
- **Session & Reset Safety:** Password reset tokens are single-use (bound to `password_hash` fingerprint) and changing passwords increments `session_version` to revoke other active sessions.
- **Strict Tenant Isolation:** Every bot, SmartTrade, vault, transfer, price alert, chat message, and social action enforces `user_id == current_user.id` ownership checks.

---

<div align="center">
  <sub>Built for Bitkub THB Spot traders • Live at <a href="https://saving.nutthawut.dev">saving.nutthawut.dev</a> • LINE OA <code>@091icunf</code></sub>
</div>
