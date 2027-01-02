"""
Unified Agentic AI Chatbot with Persistent Memory for In-Web Floating Widget & LINE OA.

Routes:
- GET    /api/chat/history : Return last 30 persistent messages for current_user (BKK time)
- POST   /api/chat/send    : Send message -> run_agentic_chat() -> execute safe tools & persist memory
- DELETE /api/chat/history : Clear current_user's persistent chat history
"""

from datetime import datetime, timedelta, timezone
import json
import logging
import math

import requests
from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

from app import db
from app.auth import check_rate_limit
from app.bitkub_client import BitkubClient
from app.llm_trader import (
    FALLBACK_GROQ_MODELS,
    GROQ_API_URL,
    _extract_json_object,
    _resolve_groq_api_key,
)
from app.models import ChatMessage, PriceAlert, SmartTrade, TradeSettings, User
from app.octobot import compute_evaluator_matrix
from app.trading import (
    MIN_ORDER_THB,
    calculate_bot_pnl_summary,
    execute_paper_trade,
    get_paper_wallet,
    run_live_ai_analysis,
    to_order_symbol,
)

logger = logging.getLogger(__name__)

bp = Blueprint('agent_chat', __name__)
agent_chat_bp = bp

BKK_OFFSET = timedelta(hours=7)

ALLOWED_PAPER_STRATEGIES = {'DCA', 'RSI', 'TREND_EMA', 'GRID', 'LLM_AI', 'VALUE_AVG', 'BREAKOUT', 'MOMENTUM'}
ALLOWED_INTERNAL_LINKS = {
    '/dashboard', '/bot', '/smart-trade', '/simulation', '/wallets',
    '/community', '/profile', '/settings', '/pricing', '/contact',
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _fmt_bkk(dt) -> str:
    if not dt:
        return ''
    return (dt + BKK_OFFSET).strftime('%d/%m %H:%M')


def _safe_float(val, default=0.0, min_val=None, max_val=None) -> float:
    try:
        if val is None or str(val).strip() == '':
            res = float(default)
        else:
            res = float(str(val).replace(',', '').strip())
        if not math.isfinite(res):
            res = float(default)
    except (TypeError, ValueError):
        res = float(default)
    if min_val is not None and res < min_val:
        res = min_val
    if max_val is not None and res > max_val:
        res = max_val
    return res


def _safe_tickers() -> dict:
    try:
        tk = BitkubClient('', '').get_ticker()
        return tk if isinstance(tk, dict) and 'error' not in tk else {}
    except Exception:
        return {}


def _resolve_price(tickers: dict, symbol: str) -> float:
    if not isinstance(tickers, dict) or not symbol:
        return 0.0
    sym = to_order_symbol(symbol)
    base = sym.split('_')[0] if '_' in sym else sym
    for key in (sym, f'THB_{base}', f'{base}_THB'):
        item = tickers.get(key)
        if isinstance(item, dict):
            px = _safe_float(item.get('last'), 0.0)
            if px > 0:
                return px
    return 0.0


def _sanitize_links(raw_links) -> list:
    out = []
    seen = set()
    if not isinstance(raw_links, list):
        return out
    for item in raw_links[:4]:
        if not isinstance(item, dict):
            continue
        url = str(item.get('url') or '').strip()
        label = str(item.get('label') or '').strip()[:40]
        if not url or not label or url in seen:
            continue
        base_path = url.split('?', 1)[0].split('#', 1)[0]
        if base_path in ALLOWED_INTERNAL_LINKS or base_path.startswith('/u/'):
            seen.add(url)
            out.append({'label': label, 'url': url})
    return out


# ==========================================
# SAFE USER-SCOPED AGENTIC TOOLS
# ==========================================

def _execute_agent_tool(user: User, name: str, args: dict, tickers: dict) -> dict:
    """
    Execute one safe, strictly user.id-scoped agentic tool.
    Returns {'tool': name, 'ok': bool, 'summary': str, 'link': dict|None, 'data': dict}.
    """
    tool_name = str(name or '').strip().lower()
    a = args if isinstance(args, dict) else {}

    try:
        if tool_name == 'get_portfolio_summary':
            paper = get_paper_wallet(user, tickers=tickers)
            bot_pnl = calculate_bot_pnl_summary(user.id, tickers=tickers)
            totals = bot_pnl.get('totals') or {}
            total_bots_count = len(bot_pnl.get('per_bot') or {})
            summary = (
                f"พอร์ตจำลอง ฿{paper.get('total_value_thb', 0):,.0f} "
                f"(เงินสด ฿{paper.get('thb', 0):,.0f}, PnL {paper.get('pnl_thb', 0):+,.0f} / {paper.get('pnl_pct', 0):+.2f}%) • "
                f"บอทเปิดอยู่ {totals.get('active_bots', 0)}/{total_bots_count} ตัว"
            )
            return {
                'tool': tool_name,
                'ok': True,
                'summary': summary,
                'link': {'label': 'เปิดแดชบอร์ด', 'url': '/dashboard'},
                'data': {'paper': paper, 'bot_totals': totals},
            }

        if tool_name == 'list_bots':
            bots = TradeSettings.query.filter_by(user_id=user.id).order_by(TradeSettings.id.asc()).limit(15).all()
            if not bots:
                return {
                    'tool': tool_name,
                    'ok': True,
                    'summary': 'ยังไม่มีบอทในบัญชีของคุณ',
                    'link': {'label': 'สร้างบอทแรก', 'url': '/bot'},
                    'data': {'bots': []},
                }
            parts = [
                f"#{b.id} {b.symbol} {b.strategy_type} ({'ON' if b.is_active else 'OFF'}/{'SIM' if b.paper_mode else 'LIVE'})"
                for b in bots[:6]
            ]
            return {
                'tool': tool_name,
                'ok': True,
                'summary': f"บอททั้งหมด {len(bots)} ตัว: " + ', '.join(parts),
                'link': {'label': 'จัดการบอท', 'url': '/bot'},
                'data': {'count': len(bots)},
            }

        if tool_name == 'toggle_bot':
            bot_id = a.get('bot_id')
            sym_arg = str(a.get('symbol') or '').strip().upper()
            active_arg = a.get('active')
            bot = None
            if bot_id is not None and not isinstance(bot_id, bool) and str(bot_id).strip() != '':
                try:
                    bot = TradeSettings.query.filter_by(id=int(bot_id), user_id=user.id).first()
                except (TypeError, ValueError):
                    bot = None
            elif sym_arg:
                norm_s = to_order_symbol(sym_arg if '_' in sym_arg else f'{sym_arg}_THB')
                bot = TradeSettings.query.filter_by(user_id=user.id, symbol=norm_s).order_by(TradeSettings.id.desc()).first()

            if bot is None:
                return {'tool': tool_name, 'ok': False, 'summary': 'ไม่พบบอทที่ระบุในบัญชีของคุณ', 'link': {'label': 'ดูบอททั้งหมด', 'url': '/bot'}, 'data': {}}

            if active_arg is None:
                desired = not bool(bot.is_active)
            elif isinstance(active_arg, bool):
                desired = active_arg
            else:
                act_s = str(active_arg).strip().lower()
                if act_s in ('true', '1', 'yes', 'on'):
                    desired = True
                elif act_s in ('false', '0', 'no', 'off'):
                    desired = False
                else:
                    return {'tool': tool_name, 'ok': False, 'summary': 'ค่าสถานะเปิด/ปิดบอทไม่ถูกต้อง', 'link': {'label': 'ดูบอททั้งหมด', 'url': '/bot'}, 'data': {}}
            bot.is_active = desired
            db.session.commit()
            state_th = 'เปิดใช้งาน' if desired else 'หยุดทำงาน'
            return {
                'tool': tool_name,
                'ok': True,
                'summary': f"{state_th}บอท #{bot.id} ({bot.symbol} • {bot.strategy_type}) เรียบร้อย",
                'link': {'label': 'ดูบอทของฉัน', 'url': '/bot'},
                'data': {'bot_id': bot.id, 'is_active': bot.is_active},
            }

        if tool_name == 'create_paper_bot':
            raw_sym = str(a.get('symbol') or 'BTC_THB').strip().upper()
            norm_sym = to_order_symbol(raw_sym if '_' in raw_sym else f'{raw_sym}_THB')
            stype = str(a.get('strategy_type') or 'DCA').strip().upper()
            if stype not in ALLOWED_PAPER_STRATEGIES:
                stype = 'DCA'
            amount_thb = _safe_float(a.get('amount_thb'), 1000.0, min_val=MIN_ORDER_THB, max_val=1000000.0)

            if TradeSettings.query.filter_by(user_id=user.id, paper_mode=True).count() >= 30:
                return {'tool': tool_name, 'ok': False, 'summary': 'คุณมีบอทจำลองครบจำนวนสูงสุด 30 ตัวแล้ว', 'link': {'label': 'จัดการบอท', 'url': '/bot'}, 'data': {}}
            grid_lower = 0.0
            grid_upper = 0.0
            if stype == 'GRID':
                px = _resolve_price(tickers, norm_sym)
                if px <= 0:
                    return {'tool': tool_name, 'ok': False, 'summary': f'ไม่สามารถดึงราคาตลาดของ {norm_sym} เพื่อตั้งกรอบ Grid ได้', 'link': {'label': 'สร้างบอทเอง', 'url': '/bot'}, 'data': {}}
                grid_lower = round(px * 0.90, 4)
                grid_upper = round(px * 1.10, 4)

            bot = TradeSettings(
                user_id=user.id,
                symbol=norm_sym,
                strategy_type=stype,
                dca_amount=amount_thb,
                dca_interval='daily',
                budget=amount_thb * 5.0,
                grid_lower=grid_lower,
                grid_upper=grid_upper,
                grid_levels=5,
                paper_mode=True,
                is_active=True,
            )
            db.session.add(bot)
            db.session.commit()
            return {
                'tool': tool_name,
                'ok': True,
                'summary': f"สร้างบอทจำลอง #{bot.id} ({stype} • {norm_sym} • ฿{amount_thb:,.0f}) แล้ว",
                'link': {'label': 'ดูบอทที่สร้าง', 'url': '/bot'},
                'data': {'bot_id': bot.id, 'symbol': norm_sym, 'strategy_type': stype},
            }

        if tool_name == 'create_price_alert':
            raw_sym = str(a.get('symbol') or 'BTC_THB').strip().upper()
            norm_sym = to_order_symbol(raw_sym if '_' in raw_sym else f'{raw_sym}_THB')
            target_px = _safe_float(a.get('target_price'), 0.0, min_val=0.0)
            if target_px <= 0 or not math.isfinite(target_px) or target_px > 1e12:
                return {'tool': tool_name, 'ok': False, 'summary': 'กรุณาระบุราคาเป้าหมายที่มากกว่า 0 บาท', 'link': None, 'data': {}}
            if PriceAlert.query.filter_by(user_id=user.id, is_triggered=False).count() >= 50:
                return {'tool': tool_name, 'ok': False, 'summary': 'คุณตั้งเตือนราคาที่ยังไม่ทำงานครบสูงสุด 50 รายการแล้ว', 'link': None, 'data': {}}

            live_px = _resolve_price(tickers, norm_sym)
            if live_px <= 0:
                return {'tool': tool_name, 'ok': False, 'summary': f'ยังไม่สามารถดึงราคาปัจจุบันของ {norm_sym} เพื่อกำหนดทิศทางการเตือนได้ กรุณาลองใหม่', 'link': None, 'data': {}}
            direction = 'ABOVE' if target_px >= live_px else 'BELOW'
            alert = PriceAlert(
                user_id=user.id,
                symbol=norm_sym,
                target_price=target_px,
                direction=direction,
                is_triggered=False,
                created_at=_utcnow(),
            )
            db.session.add(alert)
            db.session.commit()
            dir_th = 'ทะลุขึ้น ≥' if direction == 'ABOVE' else 'หลุดลง ≤'
            return {
                'tool': tool_name,
                'ok': True,
                'summary': f"ตั้งเตือนราคา #{alert.id} {norm_sym} {dir_th} ฿{target_px:,.2f} แล้ว",
                'link': {'label': 'ตั้งค่า LINE OA', 'url': '/settings#alerts'},
                'data': {'alert_id': alert.id, 'symbol': norm_sym, 'target_price': target_px, 'direction': direction},
            }

        if tool_name == 'open_paper_smart_trade':
            raw_sym = str(a.get('symbol') or 'BTC_THB').strip().upper()
            norm_sym = to_order_symbol(raw_sym if '_' in raw_sym else f'{raw_sym}_THB')
            amount_thb = _safe_float(a.get('amount_thb'), 1000.0, min_val=MIN_ORDER_THB, max_val=1000000.0)
            sl_pct = _safe_float(a.get('sl_pct'), 5.0, min_val=0.0, max_val=80.0)
            tp1 = _safe_float(a.get('tp1_pct'), 3.0, min_val=0.0, max_val=500.0)
            tp2 = _safe_float(a.get('tp2_pct'), 6.0, min_val=0.0, max_val=500.0)
            tp3 = _safe_float(a.get('tp3_pct'), 10.0, min_val=0.0, max_val=500.0)

            live_px = _resolve_price(tickers, norm_sym)
            if live_px <= 0:
                return {'tool': tool_name, 'ok': False, 'summary': f'ไม่สามารถดึงราคาสดของ {norm_sym} ได้', 'link': {'label': 'เปิด SmartTrade', 'url': '/smart-trade'}, 'data': {}}

            res = execute_paper_trade(user, norm_sym, 'BUY', amount_thb, live_px, strategy_label='[PAPER] AI SmartTrade', commit=False)
            if not res.get('ok'):
                return {'tool': tool_name, 'ok': False, 'summary': res.get('message') or 'ยอดเงินจำลองไม่เพียงพอ', 'link': {'label': 'เปิด SmartTrade', 'url': '/smart-trade'}, 'data': {}}

            qty = float(res.get('amount', 0.0) or 0.0)
            raw_tps = [p for p in (tp1, tp2, tp3) if p > 0]
            if not raw_tps:
                raw_tps = [3.0, 6.0, 10.0]
            vols = [100.0] if len(raw_tps) == 1 else ([50.0, 50.0] if len(raw_tps) == 2 else [40.0, 30.0, 30.0])
            targets = [
                {'step': i + 1, 'pct': round(p, 2), 'volume_pct': vols[i], 'price': round(live_px * (1.0 + p / 100.0), 8), 'hit': False, 'hit_at': None}
                for i, p in enumerate(sorted(raw_tps))
            ]

            st = SmartTrade(
                user_id=user.id,
                symbol=norm_sym,
                is_paper=True,
                status='ACTIVE',
                entry_type='MARKET',
                entry_price=live_px,
                filled_entry_price=live_px,
                amount_thb=amount_thb,
                qty_total=qty,
                qty_remaining=qty,
                tp_targets_json=json.dumps(targets),
                trailing_tp_pct=0.0,
                highest_price=live_px,
                sl_pct=sl_pct,
                move_sl_to_breakeven=True,
                sl_moved_to_be=False,
                realized_pnl_thb=0.0,
                note='Opened via AI Assistant',
                created_at=_utcnow(),
            )
            db.session.add(st)
            db.session.commit()
            return {
                'tool': tool_name,
                'ok': True,
                'summary': f"เปิด SmartTrade จำลอง #{st.id} {norm_sym} ฿{amount_thb:,.0f} @ ฿{live_px:,.2f} (SL -{sl_pct:.1f}%, Split TP + Breakeven)",
                'link': {'label': 'ดู SmartTrade', 'url': '/smart-trade'},
                'data': {'smart_trade_id': st.id, 'symbol': norm_sym, 'entry_price': live_px},
            }

        if tool_name == 'analyze_coin':
            raw_sym = str(a.get('symbol') or 'BTC_THB').strip().upper()
            norm_sym = to_order_symbol(raw_sym if '_' in raw_sym else f'{raw_sym}_THB')
            risk = str(a.get('risk_level') or 'MEDIUM').strip().upper()
            res = run_live_ai_analysis(norm_sym, risk_level=risk)
            summary = (
                f"AI วิเคราะห์ {norm_sym}: {res.get('action', 'HOLD')} "
                f"(มั่นใจ {res.get('confidence', 0):.0f}%, SL -{res.get('stop_loss_pct', 3)}% / TP +{res.get('take_profit_pct', 6)}%) — "
                f"{res.get('reason_th', '')}"
            )
            return {
                'tool': tool_name,
                'ok': bool(res.get('ok', True)),
                'summary': summary,
                'link': {'label': 'เปิด SmartTrade', 'url': '/smart-trade'},
                'data': res,
            }

        if tool_name == 'get_morning_top_coins':
            rows = compute_evaluator_matrix() or []
            top3 = rows[:3]
            if not top3:
                return {'tool': tool_name, 'ok': False, 'summary': 'ยังดึงคะแนน Signal Matrix ไม่ได้ในขณะนี้', 'link': {'label': 'เปิดแดชบอร์ด', 'url': '/dashboard'}, 'data': {}}
            txt = ' | '.join(
                f"{r['symbol'].replace('_THB', '')}: {r['verdict']} ({r['consensus']:+.2f}, ฿{r['price']:,.2f})"
                for r in top3
            )
            return {
                'tool': tool_name,
                'ok': True,
                'summary': f"3 เหรียญเด่นตาม Signal Matrix: {txt}",
                'link': {'label': 'เปิดแดชบอร์ด', 'url': '/dashboard'},
                'data': {'top3': top3},
            }

        return {'tool': tool_name, 'ok': False, 'summary': f'Unknown tool: {tool_name}', 'link': None, 'data': {}}
    except Exception as exc:
        logger.warning('Agentic tool %s failed: %s', tool_name, exc)
        try:
            db.session.rollback()
        except Exception:
            pass
        return {'tool': tool_name, 'ok': False, 'summary': f'เกิดข้อผิดพลาดในการรัน {tool_name}', 'link': None, 'data': {}}


# ==========================================
# CORE AGENTIC CHAT ENGINE (PERSISTENT MEMORY)
# ==========================================

def _build_user_live_context(user: User, tickers: dict) -> dict:
    prices = {}
    for base in ('BTC', 'ETH', 'SOL', 'XRP', 'ADA', 'KUB', 'DOGE'):
        item = tickers.get(f'THB_{base}')
        if isinstance(item, dict) and item.get('last'):
            prices[f'{base}_THB'] = {
                'last': round(_safe_float(item.get('last')), 4),
                'chg_24h': round(_safe_float(item.get('percentChange')), 2),
            }

    bots = TradeSettings.query.filter_by(user_id=user.id).order_by(TradeSettings.id.asc()).limit(10).all()
    smart_trades = (
        SmartTrade.query.filter(SmartTrade.user_id == user.id, SmartTrade.status.in_(['ACTIVE', 'PENDING']))
        .order_by(SmartTrade.id.desc())
        .limit(6)
        .all()
    )
    alerts = PriceAlert.query.filter_by(user_id=user.id, is_triggered=False).limit(6).all()

    return {
        'user': {
            'username': user.username,
            'display_name': user.public_name,
            'plan': (user.plan or 'TRIAL').upper(),
            'has_active_plan': bool(user.has_active_plan),
            'paper_thb': round(float(user.paper_thb or 0.0), 2),
        },
        'live_bitkub_prices': prices,
        'bots': [
            {'id': b.id, 'symbol': b.symbol, 'strategy': b.strategy_type, 'active': bool(b.is_active), 'paper': bool(b.paper_mode)}
            for b in bots
        ],
        'active_smart_trades': [
            {'id': s.id, 'symbol': s.symbol, 'status': s.status, 'entry': s.filled_entry_price or s.entry_price, 'paper': bool(s.is_paper)}
            for s in smart_trades
        ],
        'active_price_alerts': [
            {'id': al.id, 'symbol': al.symbol, 'direction': al.direction, 'target': al.target_price}
            for al in alerts
        ],
    }


def _call_groq_agent(system_prompt: str, history_msgs: list, user_message: str) -> dict:
    """Call Groq LLM requesting structured JSON {reply_th, tool_calls, suggested_links}."""
    key = _resolve_groq_api_key()
    if not key:
        return {}

    messages = [{'role': 'system', 'content': system_prompt}]
    for h in history_msgs:
        messages.append({'role': 'assistant' if h.role == 'assistant' else 'user', 'content': (h.content or '')[:800]})
    messages.append({'role': 'user', 'content': user_message[:1500]})

    headers = {'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'}
    for model_name in FALLBACK_GROQ_MODELS:
        try:
            payload = {
                'model': model_name,
                'temperature': 0.25,
                'max_tokens': 700,
                'response_format': {'type': 'json_object'},
                'messages': messages,
            }
            resp = requests.post(GROQ_API_URL, headers=headers, json=payload, timeout=16)
            if resp.status_code == 404:
                continue
            if resp.status_code == 400:
                payload.pop('response_format', None)
                resp = requests.post(GROQ_API_URL, headers=headers, json=payload, timeout=16)
            if resp.status_code == 200:
                raw_content = (((resp.json().get('choices') or [{}])[0].get('message') or {}).get('content')) or ''
                parsed = _extract_json_object(raw_content)
                if isinstance(parsed, dict) and (parsed.get('reply_th') or parsed.get('tool_calls')):
                    return parsed
                if not isinstance(parsed, dict) and raw_content.strip():
                    return {'reply_th': raw_content.strip()[:1200], 'tool_calls': [], 'suggested_links': []}
        except Exception as exc:
            logger.debug('Agentic Groq call fallback (%s): %s', model_name, exc)
    return {}


def run_agentic_chat(user: User, message: str, channel: str = 'web') -> dict:
    """
    Unified Agentic AI Chatbot entry point shared by Web Widget & LINE OA.
    Loads last 14 messages of persistent memory, runs Groq LLM + safe tools, saves both turns.
    """
    clean_msg = str(message or '').strip()[:1500]
    if not clean_msg:
        return {'ok': False, 'error': 'ข้อความว่างเปล่า', 'reply': '', 'actions': [], 'links': [], 'created_at': ''}

    chan = 'line' if str(channel or '').lower() == 'line' else 'web'
    tickers = _safe_tickers()
    live_ctx = _build_user_live_context(user, tickers)

    # Load last 14 turns for persistent cross-turn memory
    recent_rows = (
        ChatMessage.query.filter_by(user_id=user.id)
        .order_by(ChatMessage.id.desc())
        .limit(14)
        .all()
    )
    history_msgs = list(reversed(recent_rows))

    system_prompt = (
        'You are the Stupid Bot Agentic AI Assistant (in-web & LINE OA @091icunf). '
        'You know every feature of Stupid Bot: /dashboard (Portfolio, PnL, Radar, 100k THB Paper Wallet), '
        '/bot (9 strategies: DCA + 3Commas Safety Orders, REBALANCE Single & Multi-Coin Basket, VALUE_AVG, RSI, TREND_EMA, GRID, BREAKOUT, MOMENTUM, LLM_AI), '
        '/smart-trade (3Commas SmartTrade: Market/Limit, Split TP1/TP2/TP3, Trailing TP, SL, Move SL to Breakeven), '
        '/simulation (Paper Studio 100k THB), /wallets (Multi-Wallet Vaults & Hard Budget Caps), '
        '/community & /profile (Social Trading), '
        '/settings (Fernet API keys, Global Circuit Breaker, Referral, personal LINE OA linking). Admin manages global LINE OA at /admin/#line. The product is free after admin approval: no paid plans and no credit purchases. '
        'Respond ONLY with valid JSON: '
        '{"reply_th": "helpful concise Thai (or English if user wrote English) reply under 700 chars", '
        '"tool_calls": [{"name": "tool_name", "args": {...}}], '
        '"suggested_links": [{"label": "button text", "url": "/path"}]}. '
        'Available tools (call ONLY when user explicitly asks to inspect, analyze, or perform an action): '
        '1) get_portfolio_summary {} '
        '2) list_bots {} '
        '3) toggle_bot {"bot_id": int, "symbol": "BTC_THB", "active": true|false} '
        '4) create_paper_bot {"symbol": "BTC_THB", "strategy_type": "DCA|RSI|TREND_EMA|GRID|LLM_AI", "amount_thb": 1000} '
        '5) create_price_alert {"symbol": "BTC_THB", "target_price": 2000000} '
        '6) open_paper_smart_trade {"symbol": "BTC_THB", "amount_thb": 1000, "sl_pct": 5, "tp1_pct": 3, "tp2_pct": 6, "tp3_pct": 10} '
        '7) analyze_coin {"symbol": "BTC_THB", "risk_level": "LOW|MEDIUM|HIGH"} '
        '8) get_morning_top_coins {}. '
        'Never invent fake balances or prices; always rely on LIVE_CONTEXT below:\n'
        + json.dumps(live_ctx, ensure_ascii=False)
    )

    llm_res = _call_groq_agent(system_prompt, history_msgs, clean_msg)

    executed_actions = []
    collected_links = _sanitize_links(llm_res.get('suggested_links'))

    if llm_res:
        reply_text = str(llm_res.get('reply_th') or '').strip()
        raw_tools = llm_res.get('tool_calls') if isinstance(llm_res.get('tool_calls'), list) else []
        for tc in raw_tools[:3]:
            if not isinstance(tc, dict) or not tc.get('name'):
                continue
            res = _execute_agent_tool(user, tc.get('name'), tc.get('args') or {}, tickers)
            executed_actions.append({
                'tool': res['tool'],
                'ok': bool(res['ok']),
                'summary': res['summary'],
            })
            if res.get('link') and all(l['url'] != res['link']['url'] for l in collected_links):
                collected_links.append(res['link'])

        # Append concrete tool results if reply didn't already include them
        if executed_actions:
            action_lines = '\n'.join(f"• {a['summary']}" for a in executed_actions)
            if not reply_text:
                reply_text = action_lines
            elif len(reply_text) < 420 and all(a['summary'][:24] not in reply_text for a in executed_actions):
                reply_text = f"{reply_text}\n\n{action_lines}"
    else:
        # Graceful offline/fallback reply with live BTC/ETH prices
        btc = live_ctx['live_bitkub_prices'].get('BTC_THB', {})
        eth = live_ctx['live_bitkub_prices'].get('ETH_THB', {})
        price_hint = ''
        if btc.get('last'):
            price_hint = f"ราคาล่าสุด: BTC ฿{btc['last']:,.0f} ({btc.get('chg_24h', 0):+.2f}%)"
            if eth.get('last'):
                price_hint += f" | ETH ฿{eth['last']:,.0f} ({eth.get('chg_24h', 0):+.2f}%)"
        reply_text = (
            f"สวัสดีครับ {user.public_name} ขณะนี้ระบบ AI ตอบกลับช้าชั่วคราว\n"
            f"{price_hint}\n"
            "คุณสามารถเปิดดูพอร์ต บอท หรือ SmartTrade ได้จากเมนูลัดด้านล่างครับ"
        ).strip()
        collected_links = [
            {'label': 'แดชบอร์ด', 'url': '/dashboard'},
            {'label': 'SmartTrade', 'url': '/smart-trade'},
            {'label': 'บอทของฉัน', 'url': '/bot'},
        ]

    now_utc = _utcnow()
    db.session.add(ChatMessage(
        user_id=user.id,
        channel=chan,
        role='user',
        content=clean_msg,
        actions_json='[]',
        created_at=now_utc,
    ))
    db.session.add(ChatMessage(
        user_id=user.id,
        channel=chan,
        role='assistant',
        content=reply_text[:4000],
        actions_json=json.dumps(executed_actions, ensure_ascii=False),
        created_at=now_utc + timedelta(milliseconds=10),
    ))
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception('run_agentic_chat commit failed for user_id=%s', user.id)

    return {
        'ok': True,
        'reply': reply_text,
        'actions': executed_actions,
        'links': collected_links[:4],
        'created_at': _fmt_bkk(now_utc),
    }


# ==========================================
# WEB CHAT APIs (CSRF-PROTECTED, USER-ISOLATED)
# ==========================================

@bp.route('/api/chat/history', methods=['GET'])
@login_required
def api_chat_history():
    rows = (
        ChatMessage.query.filter_by(user_id=current_user.id)
        .order_by(ChatMessage.id.desc())
        .limit(30)
        .all()
    )
    rows.reverse()
    msgs = []
    for r in rows:
        try:
            acts = json.loads(r.actions_json or '[]')
            if not isinstance(acts, list):
                acts = []
        except Exception:
            acts = []
        msgs.append({
            'id': r.id,
            'channel': r.channel or 'web',
            'role': r.role,
            'content': r.content,
            'actions': acts,
            'created_at': _fmt_bkk(r.created_at),
        })
    return jsonify({'ok': True, 'messages': msgs}), 200


@bp.route('/api/chat/send', methods=['POST'])
@login_required
def api_chat_send():
    if not check_rate_limit('agent_chat', str(current_user.id), limit=30, window_sec=300):
        return jsonify({'ok': False, 'error': 'ส่งข้อความถี่เกินไป กรุณารอสักครู่'}), 429

    data = request.get_json(silent=True) if request.is_json else request.form.to_dict()
    if not isinstance(data, dict):
        data = {}
    msg = str(data.get('message') or '').strip()
    if not msg:
        return jsonify({'ok': False, 'error': 'กรุณาพิมพ์ข้อความ'}), 400
    if len(msg) > 1500:
        return jsonify({'ok': False, 'error': 'ข้อความยาวเกิน 1,500 ตัวอักษร'}), 400

    res = run_agentic_chat(current_user, msg, channel='web')
    return jsonify(res), (200 if res.get('ok') else 400)


@bp.route('/api/chat/history', methods=['DELETE'])
@login_required
def api_chat_clear():
    deleted = ChatMessage.query.filter_by(user_id=current_user.id).delete()
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception('api_chat_clear commit failed for user_id=%s', current_user.id)
        return jsonify({'ok': False, 'error': 'ไม่สามารถล้างประวัติแชตได้'}), 500
    return jsonify({'ok': True, 'deleted': int(deleted or 0)}), 200
