"""
LINE Official Account Chatbot + Modern Flex Message Cards + Daily Morning LLM Briefing.

Features:
- Webhook `POST /api/line/webhook` with HMAC-SHA256 `X-Line-Signature` verification
- Interactive Text & Postback commands: Menu, Portfolio, Bot Monitor Carousel,
  Toggle Bot ON/OFF & LIVE/SIM, Groq AI Coin Analysis, Morning Top Coins LLM Briefing,
  Simulation Studio, Account Linking, and Free-Form Groq Crypto Assistant
- Web Management APIs: `/api/line/config` (GET/POST), `/api/line/send-test`, `/api/line/send-morning`
- Daily Asia/Bangkok scheduled morning briefing helper for APScheduler
"""

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import io
import json
import logging
import math
import os
import re
import secrets
import threading
from urllib.parse import parse_qs

import requests
from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required

from app import db
from app.bitkub_client import BitkubClient
from app.llm_trader import DEFAULT_GROQ_MODEL, FALLBACK_GROQ_MODELS, GROQ_API_URL, _resolve_groq_api_key
from app.models import (
    PriceAlert,
    TradeSettings,
    User,
    get_platform_setting,
    set_platform_setting,
)
from app.octobot import compute_evaluator_matrix
from app.simulation import build_sim_state
from app.trading import (
    calculate_bot_pnl_summary,
    get_market_opportunities,
    get_paper_wallet,
    run_live_ai_analysis,
    to_order_symbol,
)
from app.wallets import get_user_wallets_summary

logger = logging.getLogger(__name__)

bp = Blueprint('line_bot', __name__)

LINE_REPLY_URL = 'https://api.line.me/v2/bot/message/reply'
LINE_PUSH_URL = 'https://api.line.me/v2/bot/message/push'
LINE_RICHMENU_URL = 'https://api.line.me/v2/bot/richmenu'
LINE_RICHMENU_DATA_URL = 'https://api-data.line.me/v2/bot/richmenu'
LINE_RICHMENU_DEFAULT_URL = 'https://api.line.me/v2/bot/user/all/richmenu'
LINE_API_TIMEOUT = 12
WEB_BASE_URL = 'https://saving.nutthawut.dev'
WEBHOOK_PUBLIC_URL = f'{WEB_BASE_URL}/api/line/webhook'

BKK_TZ = timezone(timedelta(hours=7))
_HHMM_RE = re.compile(r'^([01]\d|2[0-3]):([0-5]\d)$')


# ==========================================
# SETTINGS & SECURITY HELPERS
# ==========================================

def _mask_secret(val: str) -> str:
    if not val:
        return ''
    s = str(val).strip()
    if len(s) <= 6:
        return '****'
    return f'****{s[-4:]}'


def _parse_bool(val, default=True) -> bool:
    if isinstance(val, bool):
        return val
    if val is None:
        return default
    s = str(val).strip().lower()
    if s in ('1', 'true', 'yes', 'on'):
        return True
    if s in ('0', 'false', 'no', 'off'):
        return False
    return default


def _get_payload() -> dict:
    if request.is_json:
        data = request.get_json(silent=True)
        if isinstance(data, dict):
            return data
    return request.form.to_dict()


def get_line_config_dict(user=None) -> dict:
    is_admin = bool(getattr(user, 'is_admin', False)) if user else False
    token = get_platform_setting('line_channel_access_token', '')
    secret = get_platform_setting('line_channel_secret', '')
    linked_id = (getattr(user, 'line_user_id', '') or '').strip() if user else ''
    link_code = (getattr(user, 'line_link_code', '') or '').strip() if user else ''
    link_exp = getattr(user, 'line_link_expires_at', None) if user else None
    if link_code and (not link_exp or link_exp < datetime.utcnow()):
        link_code = ''

    cfg = {
        'ok': True,
        'is_admin': is_admin,
        'has_token': bool(token),
        'has_secret': bool(secret),
        'linked_line_id': linked_id,
        'link_code': link_code,
        'line_notify_trades': True if (user is None or getattr(user, 'line_notify_trades', None) is None) else bool(user.line_notify_trades),
        'line_notify_morning': True if (user is None or getattr(user, 'line_notify_morning', None) is None) else bool(user.line_notify_morning),
        'line_notify_evening': True if (user is None or getattr(user, 'line_notify_evening', None) is None) else bool(user.line_notify_evening),
        'webhook_url': WEBHOOK_PUBLIC_URL,
    }
    if is_admin:
        cfg.update({
            'token_masked': _mask_secret(token),
            'secret_masked': _mask_secret(secret),
            'default_user_id': get_platform_setting('line_default_user_id', ''),
            'morning_enabled': _parse_bool(get_platform_setting('line_morning_enabled', '1'), default=True),
            'morning_time': get_platform_setting('line_morning_time', '08:00') or '08:00',
            'last_morning_date': get_platform_setting('line_last_morning_date', ''),
            'evening_enabled': _parse_bool(get_platform_setting('line_evening_enabled', '1'), default=True),
            'last_evening_date': get_platform_setting('line_last_evening_date', ''),
        })
    return cfg


def verify_line_signature(body_bytes: bytes, signature: str, channel_secret: str) -> bool:
    """Verify LINE Messaging API X-Line-Signature (HMAC-SHA256 base64)."""
    if not channel_secret or not signature:
        return False
    mac = hmac.new(channel_secret.encode('utf-8'), body_bytes, hashlib.sha256).digest()
    expected = base64.b64encode(mac)
    return hmac.compare_digest(expected, str(signature).strip().encode('utf-8'))


def reply_line_messages(reply_token: str, messages: list, access_token: str = None) -> dict:
    token = (access_token or get_platform_setting('line_channel_access_token', '')).strip()
    if not token:
        return {'ok': False, 'status_code': 0, 'error': 'LINE Channel Access Token not configured'}
    if not reply_token:
        return {'ok': False, 'status_code': 0, 'error': 'Missing reply token'}
    try:
        resp = requests.post(
            LINE_REPLY_URL,
            headers={
                'Authorization': f'Bearer {token}',
                'Content-Type': 'application/json',
            },
            json={'replyToken': reply_token, 'messages': messages[:5]},
            timeout=LINE_API_TIMEOUT,
        )
        if resp.status_code == 200:
            return {'ok': True, 'status_code': 200}
        return {'ok': False, 'status_code': resp.status_code, 'error': resp.text[:240]}
    except Exception as exc:
        logger.warning('LINE reply failed (%s)', type(exc).__name__)
        return {'ok': False, 'status_code': 0, 'error': 'LINE reply request failed'}


def push_line_messages(to_user_id: str, messages: list, access_token: str = None) -> dict:
    token = (access_token or get_platform_setting('line_channel_access_token', '')).strip()
    target = (to_user_id or '').strip()
    if not token:
        return {'ok': False, 'status_code': 0, 'error': 'ยังไม่ได้ตั้งค่า LINE Channel Access Token'}
    if not target:
        return {'ok': False, 'status_code': 0, 'error': 'ยังไม่ได้ระบุ LINE User ID เป้าหมาย'}
    try:
        resp = requests.post(
            LINE_PUSH_URL,
            headers={
                'Authorization': f'Bearer {token}',
                'Content-Type': 'application/json',
            },
            json={'to': target, 'messages': messages[:5]},
            timeout=LINE_API_TIMEOUT,
        )
        if resp.status_code == 200:
            return {'ok': True, 'status_code': 200}
        return {'ok': False, 'status_code': resp.status_code, 'error': resp.text[:240]}
    except Exception as exc:
        logger.warning('LINE push failed (%s)', type(exc).__name__)
        return {'ok': False, 'status_code': 0, 'error': 'LINE push request failed'}


# ==========================================
# FLEX MESSAGE BUILDING BLOCKS (Apple/LINE Fintech Style)
# ==========================================

def _fmt_thb(val) -> str:
    try:
        v = float(val or 0.0)
        if abs(v) >= 1000:
            return f'฿{v:,.0f}'
        return f'฿{v:,.2f}'
    except (TypeError, ValueError):
        return '฿0.00'


def _fmt_signed_thb(val) -> str:
    try:
        v = float(val or 0.0)
        sign = '+' if v > 0 else ''
        if abs(v) >= 1000:
            return f'{sign}฿{v:,.0f}'
        return f'{sign}฿{v:,.2f}'
    except (TypeError, ValueError):
        return '฿0.00'


def _fmt_pct(val) -> str:
    try:
        v = float(val or 0.0)
        sign = '+' if v > 0 else ''
        return f'{sign}{v:.2f}%'
    except (TypeError, ValueError):
        return '0.00%'


def _quick_reply() -> dict:
    return {
        'items': [
            {
                'type': 'action',
                'action': {'type': 'postback', 'label': 'เมนูหลัก', 'data': 'action=menu', 'displayText': 'เมนู'},
            },
            {
                'type': 'action',
                'action': {'type': 'postback', 'label': 'สรุปพอร์ต', 'data': 'action=portfolio', 'displayText': 'พอร์ต'},
            },
            {
                'type': 'action',
                'action': {'type': 'postback', 'label': 'มอนิเตอร์บอท', 'data': 'action=bots', 'displayText': 'บอท'},
            },
            {
                'type': 'action',
                'action': {'type': 'postback', 'label': 'เหรียญเด่นเช้านี้', 'data': 'action=morning', 'displayText': 'เด่น'},
            },
            {
                'type': 'action',
                'action': {'type': 'postback', 'label': 'วิเคราะห์ BTC', 'data': 'action=ai&symbol=BTC_THB', 'displayText': 'วิเคราะห์ BTC'},
            },
            {
                'type': 'action',
                'action': {'type': 'postback', 'label': 'พอร์ตจำลอง', 'data': 'action=sim', 'displayText': 'จำลอง'},
            },
        ]
    }


def _kv_row(label: str, value: str, value_color: str = '#0F172A', bold: bool = True) -> dict:
    return {
        'type': 'box',
        'layout': 'horizontal',
        'spacing': 'sm',
        'contents': [
            {'type': 'text', 'text': str(label), 'size': 'sm', 'color': '#64748B', 'flex': 5},
            {
                'type': 'text',
                'text': str(value),
                'size': 'sm',
                'color': value_color,
                'weight': 'bold' if bold else 'regular',
                'align': 'end',
                'flex': 6,
                'wrap': True,
            },
        ],
    }


def _sep(margin: str = 'md') -> dict:
    return {'type': 'separator', 'margin': margin, 'color': '#E2E8F0'}


def _pill(text: str, bg: str = '#EFF6FF', fg: str = '#1F5FA8') -> dict:
    return {
        'type': 'box',
        'layout': 'vertical',
        'backgroundColor': bg,
        'cornerRadius': '99px',
        'paddingStart': '10px',
        'paddingEnd': '10px',
        'paddingTop': '3px',
        'paddingBottom': '3px',
        'flex': 0,
        'contents': [
            {'type': 'text', 'text': str(text), 'size': 'xxs', 'weight': 'bold', 'color': fg}
        ],
    }


def _wrap_flex(alt_text: str, contents: dict, with_quick_reply: bool = True) -> dict:
    msg = {
        'type': 'flex',
        'altText': alt_text[:390],
        'contents': contents,
    }
    if with_quick_reply:
        msg['quickReply'] = _quick_reply()
    return msg


def _safe_fetch_tickers() -> dict:
    try:
        data = BitkubClient('', '').get_ticker()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _resolve_ticker_price_local(tickers: dict, symbol: str) -> float:
    if not isinstance(tickers, dict) or 'error' in tickers:
        return 0.0
    sym = to_order_symbol(symbol)
    base = sym.split('_')[0] if '_' in sym else sym
    for key in (sym, f'THB_{base}', f'{base}_THB'):
        item = tickers.get(key)
        if isinstance(item, dict):
            try:
                return float(item.get('last', 0) or 0)
            except (TypeError, ValueError):
                return 0.0
    return 0.0


# ==========================================
# FLEX CARD BUILDERS
# ==========================================

def build_menu_flex(user=None) -> dict:
    """Clean minimalist iOS-style Main Menu Flex Card."""
    greeting = f'สวัสดี {user.public_name}' if user else 'Stupid Bot Assistant'
    plan_tag = (getattr(user, 'plan', 'TRIAL') or 'TRIAL').upper() if user else 'AI BOT'

    bubble = {
        'type': 'bubble',
        'size': 'mega',
        'header': {
            'type': 'box',
            'layout': 'vertical',
            'backgroundColor': '#0F172A',
            'paddingAll': '18px',
            'contents': [
                {
                    'type': 'box',
                    'layout': 'horizontal',
                    'alignItems': 'center',
                    'contents': [
                        {'type': 'text', 'text': 'STUPID BOT', 'color': '#38BDF8', 'size': 'xs', 'weight': 'bold', 'flex': 1},
                        _pill(plan_tag, bg='#1E293B', fg='#E2E8F0'),
                    ],
                },
                {'type': 'text', 'text': greeting, 'color': '#FFFFFF', 'size': 'lg', 'weight': 'bold', 'margin': 'sm'},
                {'type': 'text', 'text': 'ควบคุมบอท เช็กพอร์ต และวิเคราะห์เหรียญด้วย AI', 'color': '#94A3B8', 'size': 'xs', 'margin': 'xs', 'wrap': True},
            ],
        },
        'body': {
            'type': 'box',
            'layout': 'vertical',
            'backgroundColor': '#FFFFFF',
            'paddingAll': '16px',
            'spacing': 'sm',
            'contents': [
                {
                    'type': 'box',
                    'layout': 'horizontal',
                    'spacing': 'sm',
                    'contents': [
                        {
                            'type': 'button',
                            'style': 'primary',
                            'color': '#1F5FA8',
                            'height': 'sm',
                            'action': {'type': 'postback', 'label': 'สรุปพอร์ต', 'data': 'action=portfolio', 'displayText': 'พอร์ต'},
                        },
                        {
                            'type': 'button',
                            'style': 'primary',
                            'color': '#0F172A',
                            'height': 'sm',
                            'action': {'type': 'postback', 'label': 'มอนิเตอร์บอท', 'data': 'action=bots', 'displayText': 'บอท'},
                        },
                    ],
                },
                {
                    'type': 'box',
                    'layout': 'horizontal',
                    'spacing': 'sm',
                    'contents': [
                        {
                            'type': 'button',
                            'style': 'primary',
                            'color': '#5856D6',
                            'height': 'sm',
                            'action': {'type': 'postback', 'label': 'เหรียญเด่น (AI)', 'data': 'action=morning', 'displayText': 'เด่น'},
                        },
                        {
                            'type': 'button',
                            'style': 'secondary',
                            'height': 'sm',
                            'action': {'type': 'postback', 'label': 'วิเคราะห์ BTC', 'data': 'action=ai&symbol=BTC_THB', 'displayText': 'วิเคราะห์ BTC'},
                        },
                    ],
                },
                {
                    'type': 'box',
                    'layout': 'horizontal',
                    'spacing': 'sm',
                    'contents': [
                        {
                            'type': 'button',
                            'style': 'secondary',
                            'height': 'sm',
                            'action': {'type': 'postback', 'label': 'พอร์ตจำลอง', 'data': 'action=sim', 'displayText': 'จำลอง'},
                        },
                        {
                            'type': 'button',
                            'style': 'link',
                            'height': 'sm',
                            'action': {'type': 'uri', 'label': 'เปิดเว็บพอร์ต', 'uri': f'{WEB_BASE_URL}/dashboard'},
                        },
                    ],
                },
                _sep('md'),
                {
                    'type': 'text',
                    'text': 'พิมพ์คำสั่งได้ทันที: พอร์ต · บอท · เด่น · วิเคราะห์ ETH · จำลอง · หรือถาม AI ได้เลย',
                    'size': 'xxs',
                    'color': '#64748B',
                    'wrap': True,
                    'margin': 'sm',
                },
            ],
        },
    }
    return _wrap_flex('Stupid Bot — เมนูหลัก', bubble)


def build_portfolio_flex(user: User, tickers: dict = None) -> dict:
    """Portfolio Summary Flex Card (Live Bitkub + Multi-Wallet + Simulation + Bot PnL)."""
    tk = tickers if isinstance(tickers, dict) else _safe_fetch_tickers()

    # 1. Live Bitkub balance (optional if API keys configured)
    live_equity = None
    live_thb = None
    if user.bitkub_api_key and user.bitkub_api_secret:
        try:
            client = BitkubClient(user.bitkub_api_key, user.bitkub_api_secret)
            bal_res = client.get_balances()
            if isinstance(bal_res, dict) and bal_res.get('error') == 0:
                res_map = bal_res.get('result') or {}
                thb_info = res_map.get('THB') or {}
                live_thb = float(thb_info.get('available', 0) or 0) + float(thb_info.get('reserved', 0) or 0)
                total_live = live_thb
                for coin, info in res_map.items():
                    if coin == 'THB' or not isinstance(info, dict):
                        continue
                    qty = float(info.get('available', 0) or 0) + float(info.get('reserved', 0) or 0)
                    if qty <= 1e-10:
                        continue
                    t_item = tk.get(f'THB_{coin}') or tk.get(f'{coin}_THB') or {}
                    price = float(t_item.get('last', 0) or 0) if isinstance(t_item, dict) else 0.0
                    total_live += qty * price
                live_equity = total_live
        except Exception as exc:
            logger.debug('LINE portfolio live fetch skipped: %s', exc)

    # 2. Multi-Wallet Vaults summary
    vault_summary = get_user_wallets_summary(user.id, bitkub_thb=live_thb, tickers=tk)
    total_vault_thb = float(vault_summary.get('total_vault_thb', 0.0) or 0.0)
    locked_vault_thb = float(vault_summary.get('total_locked_thb', 0.0) or 0.0)

    # 3. Paper Simulation Wallet
    paper = get_paper_wallet(user, tickers=tk)
    sim_equity = float(paper.get('total_value_thb', 100000.0) or 100000.0)
    sim_pnl = float(paper.get('pnl_thb', 0.0) or 0.0)
    sim_pnl_pct = float(paper.get('pnl_pct', 0.0) or 0.0)

    # 4. Per-Bot PnL Summary
    bot_summary = calculate_bot_pnl_summary(user.id, tickers=tk)
    totals = bot_summary.get('totals') or {}
    active_bots = int(totals.get('active_bots', 0) or 0)
    total_bots = len(bot_summary.get('per_bot') or {})
    bot_pnl = float(totals.get('total_pnl_thb', 0.0) or 0.0)

    sim_color = '#16A34A' if sim_pnl >= 0 else '#DC2626'
    bot_color = '#16A34A' if bot_pnl >= 0 else '#DC2626'
    now_str = datetime.now(BKK_TZ).strftime('%d/%m %H:%M น.')

    rows = [
        _kv_row('พอร์ตจริง Bitkub', _fmt_thb(live_equity) if live_equity is not None else 'ยังไม่เชื่อม API', '#0F172A'),
        _kv_row('กระเป๋า Multi-Wallet', f'{_fmt_thb(total_vault_thb)} (ล็อก {_fmt_thb(locked_vault_thb)})', '#0F172A', bold=False),
        _sep('sm'),
        _kv_row('พอร์ตจำลอง (Sim)', _fmt_thb(sim_equity), '#0F172A'),
        _kv_row('กำไร/ขาดทุน Sim', f'{_fmt_signed_thb(sim_pnl)} ({_fmt_pct(sim_pnl_pct)})', sim_color),
        _sep('sm'),
        _kv_row('บอทที่กำลังทำงาน', f'{active_bots} / {total_bots} ตัว', '#1F5FA8'),
        _kv_row('กำไรรวมจากบอท', _fmt_signed_thb(bot_pnl), bot_color),
    ]

    bubble = {
        'type': 'bubble',
        'size': 'mega',
        'header': {
            'type': 'box',
            'layout': 'vertical',
            'backgroundColor': '#FFFFFF',
            'paddingAll': '16px',
            'contents': [
                {'type': 'box', 'layout': 'vertical', 'height': '4px', 'backgroundColor': '#1F5FA8', 'cornerRadius': '4px', 'contents': []},
                {
                    'type': 'box',
                    'layout': 'horizontal',
                    'margin': 'md',
                    'alignItems': 'center',
                    'contents': [
                        {'type': 'text', 'text': 'สรุปพอร์ตการลงทุน', 'weight': 'bold', 'size': 'lg', 'color': '#0F172A', 'flex': 1},
                        {'type': 'text', 'text': now_str, 'size': 'xxs', 'color': '#64748B', 'align': 'end', 'flex': 0},
                    ],
                },
                {'type': 'text', 'text': f'บัญชี: {user.public_name} (@{user.username})', 'size': 'xs', 'color': '#64748B', 'margin': 'xs'},
            ],
        },
        'body': {
            'type': 'box',
            'layout': 'vertical',
            'backgroundColor': '#FFFFFF',
            'paddingStart': '16px',
            'paddingEnd': '16px',
            'paddingTop': '4px',
            'paddingBottom': '14px',
            'spacing': 'sm',
            'contents': rows,
        },
        'footer': {
            'type': 'box',
            'layout': 'horizontal',
            'spacing': 'sm',
            'paddingAll': '12px',
            'contents': [
                {
                    'type': 'button',
                    'style': 'primary',
                    'color': '#1F5FA8',
                    'height': 'sm',
                    'action': {'type': 'postback', 'label': 'ดูบอททั้งหมด', 'data': 'action=bots', 'displayText': 'บอท'},
                },
                {
                    'type': 'button',
                    'style': 'secondary',
                    'height': 'sm',
                    'action': {'type': 'uri', 'label': 'เปิดแดชบอร์ด', 'uri': f'{WEB_BASE_URL}/dashboard'},
                },
            ],
        },
    }
    return _wrap_flex(f'สรุปพอร์ต {user.public_name} | Sim {_fmt_thb(sim_equity)}', bubble)


def build_bots_carousel_flex(user: User, tickers: dict = None) -> dict:
    """Bot Monitor & Control Carousel Flex Message (1 bubble per bot, interactive ON/OFF)."""
    tk = tickers if isinstance(tickers, dict) else _safe_fetch_tickers()
    bots = TradeSettings.query.filter_by(user_id=user.id).order_by(TradeSettings.id.asc()).limit(10).all()

    if not bots:
        empty_bubble = {
            'type': 'bubble',
            'body': {
                'type': 'box',
                'layout': 'vertical',
                'paddingAll': '18px',
                'spacing': 'md',
                'contents': [
                    {'type': 'text', 'text': 'ยังไม่มีบอทในบัญชีของคุณ', 'weight': 'bold', 'size': 'md', 'color': '#0F172A'},
                    {'type': 'text', 'text': 'สร้างบอท Smart DCA, Grid, Rebalance หรือ Groq AI ได้ง่ายๆ ผ่านหน้าเว็บ', 'size': 'xs', 'color': '#64748B', 'wrap': True},
                ],
            },
            'footer': {
                'type': 'box',
                'layout': 'vertical',
                'paddingAll': '12px',
                'contents': [
                    {
                        'type': 'button',
                        'style': 'primary',
                        'color': '#1F5FA8',
                        'height': 'sm',
                        'action': {'type': 'uri', 'label': 'สร้างบอทใหม่บนเว็บ', 'uri': f'{WEB_BASE_URL}/bot'},
                    }
                ],
            },
        }
        return _wrap_flex('มอนิเตอร์บอท: ยังไม่มีบอท', empty_bubble)

    pnl_map = (calculate_bot_pnl_summary(user.id, tickers=tk).get('per_bot')) or {}
    bubbles = []

    for b in bots:
        b_pnl = pnl_map.get(b.id) or {}
        pnl_thb = float(b_pnl.get('pnl_thb', 0.0) or 0.0)
        pnl_pct = float(b_pnl.get('pnl_pct', 0.0) or 0.0)
        pnl_color = '#16A34A' if pnl_thb >= 0 else '#DC2626'

        is_on = bool(b.is_active)
        is_sim = bool(b.paper_mode)
        status_pill = _pill('ON • กำลังทำงาน', bg='#DCFCE7', fg='#16A34A') if is_on else _pill('OFF • หยุดชั่วคราว', bg='#F1F5F9', fg='#64748B')
        mode_pill = _pill('SIM', bg='#EEF2FF', fg='#4F46E5') if is_sim else _pill('LIVE', bg='#FEF2F2', fg='#DC2626')
        accent = '#16A34A' if is_on else '#94A3B8'

        cap_val = float(getattr(b, 'max_allocation_thb', 0.0) or 0.0)
        used_val = float(getattr(b, 'used_allocation_thb', 0.0) or 0.0)
        cap_text = f'{_fmt_thb(used_val)} / {_fmt_thb(cap_val)}' if cap_val > 0 else 'ไม่จำกัด (ตามกระเป๋า)'

        toggle_label = 'หยุดบอททันที' if is_on else 'เปิดบอททันที'
        toggle_color = '#DC2626' if is_on else '#16A34A'

        bubbles.append({
            'type': 'bubble',
            'size': 'kilo',
            'header': {
                'type': 'box',
                'layout': 'vertical',
                'backgroundColor': '#FFFFFF',
                'paddingAll': '14px',
                'contents': [
                    {'type': 'box', 'layout': 'vertical', 'height': '4px', 'backgroundColor': accent, 'cornerRadius': '4px', 'contents': []},
                    {
                        'type': 'box',
                        'layout': 'horizontal',
                        'margin': 'sm',
                        'alignItems': 'center',
                        'contents': [
                            {'type': 'text', 'text': f'#{b.id} {b.symbol}', 'weight': 'bold', 'size': 'md', 'color': '#0F172A', 'flex': 1},
                            mode_pill,
                        ],
                    },
                    {
                        'type': 'box',
                        'layout': 'horizontal',
                        'margin': 'xs',
                        'alignItems': 'center',
                        'contents': [
                            {'type': 'text', 'text': str(b.strategy_type or 'DCA'), 'size': 'xs', 'color': '#64748B', 'flex': 1},
                            status_pill,
                        ],
                    },
                ],
            },
            'body': {
                'type': 'box',
                'layout': 'vertical',
                'backgroundColor': '#FFFFFF',
                'paddingStart': '14px',
                'paddingEnd': '14px',
                'paddingTop': '4px',
                'paddingBottom': '12px',
                'spacing': 'xs',
                'contents': [
                    _kv_row('PnL', f'{_fmt_signed_thb(pnl_thb)} ({_fmt_pct(pnl_pct)})', pnl_color),
                    _kv_row('ขนาดไม้ / งบ', _fmt_thb(b.dca_amount or b.budget or 0), '#0F172A', bold=False),
                    _kv_row('Budget Cap', cap_text, '#475569', bold=False),
                ],
            },
            'footer': {
                'type': 'box',
                'layout': 'vertical',
                'spacing': 'xs',
                'paddingAll': '12px',
                'contents': [
                    {
                        'type': 'button',
                        'style': 'primary',
                        'color': toggle_color,
                        'height': 'sm',
                        'action': {
                            'type': 'postback',
                            'label': toggle_label,
                            'data': f'action=toggle_bot&id={b.id}',
                            'displayText': f'{"ปิดบอท" if is_on else "เปิดบอท"} {b.id}',
                        },
                    },
                    {
                        'type': 'button',
                        'style': 'secondary',
                        'height': 'sm',
                        'action': {
                            'type': 'postback',
                            'label': f'สลับเป็น {"LIVE" if is_sim else "SIM"}',
                            'data': f'action=paper_toggle&id={b.id}',
                            'displayText': f'สลับโหมดบอท #{b.id}',
                        },
                    },
                ],
            },
        })

    carousel = {'type': 'carousel', 'contents': bubbles}
    return _wrap_flex(f'มอนิเตอร์บอท ({len(bots)} ตัว)', carousel)


def build_bot_status_flex(bot: TradeSettings, action_note: str = '') -> dict:
    """Updated Status Flex Card after toggling bot ON/OFF or LIVE/SIM."""
    is_on = bool(bot.is_active)
    is_sim = bool(bot.paper_mode)
    accent = '#16A34A' if is_on else '#DC2626'
    status_txt = 'เปิดใช้งาน (ON)' if is_on else 'หยุดทำงาน (OFF)'
    mode_txt = 'Simulation (SIM)' if is_sim else 'Live Bitkub (LIVE)'

    bubble = {
        'type': 'bubble',
        'body': {
            'type': 'box',
            'layout': 'vertical',
            'paddingAll': '16px',
            'spacing': 'sm',
            'contents': [
                {'type': 'box', 'layout': 'vertical', 'height': '4px', 'backgroundColor': accent, 'cornerRadius': '4px', 'contents': []},
                {'type': 'text', 'text': action_note or f'อัปเดตสถานะบอท #{bot.id}', 'weight': 'bold', 'size': 'md', 'color': '#0F172A', 'margin': 'md'},
                _sep('sm'),
                _kv_row('เหรียญ / กลยุทธ์', f'{bot.symbol} • {bot.strategy_type}', '#0F172A'),
                _kv_row('สถานะปัจจุบัน', status_txt, '#16A34A' if is_on else '#DC2626'),
                _kv_row('โหมดการเทรด', mode_txt, '#5856D6' if is_sim else '#0F172A'),
            ],
        },
        'footer': {
            'type': 'box',
            'layout': 'horizontal',
            'spacing': 'sm',
            'paddingAll': '12px',
            'contents': [
                {
                    'type': 'button',
                    'style': 'secondary',
                    'height': 'sm',
                    'action': {'type': 'postback', 'label': 'ดูบอททั้งหมด', 'data': 'action=bots', 'displayText': 'บอท'},
                },
                {
                    'type': 'button',
                    'style': 'primary',
                    'color': '#1F5FA8',
                    'height': 'sm',
                    'action': {'type': 'uri', 'label': 'จัดการบนเว็บ', 'uri': f'{WEB_BASE_URL}/bot'},
                },
            ],
        },
    }
    return _wrap_flex(f'บอท #{bot.id} ({bot.symbol}): {status_txt}', bubble)


def build_ai_signal_flex(symbol: str, analysis: dict) -> dict:
    """Sleek Groq LLM AI Signal Flex Card."""
    norm_sym = to_order_symbol(symbol)
    action = str(analysis.get('action') or 'HOLD').upper()
    conf = float(analysis.get('confidence', 0.0) or 0.0)
    sl = float(analysis.get('stop_loss_pct', 3.0) or 3.0)
    tp = float(analysis.get('take_profit_pct', 6.0) or 6.0)
    reason_th = str(analysis.get('reason_th') or 'ถือรอดูสัญญาณยืนยัน').strip()
    model_name = str(analysis.get('model') or DEFAULT_GROQ_MODEL)

    snap = analysis.get('snapshot') if isinstance(analysis.get('snapshot'), dict) else {}
    price = float(snap.get('price', analysis.get('price', 0.0)) or 0.0)
    rsi = snap.get('rsi_14', analysis.get('rsi_14'))
    ema20 = snap.get('ema_20', analysis.get('ema_20'))
    pct_24h = snap.get('pct_change_24h', analysis.get('pct_change_24h'))

    if action == 'BUY':
        accent, pill_bg, pill_fg = '#16A34A', '#DCFCE7', '#16A34A'
    elif action == 'SELL':
        accent, pill_bg, pill_fg = '#DC2626', '#FEE2E2', '#DC2626'
    else:
        accent, pill_bg, pill_fg = '#475569', '#F1F5F9', '#475569'

    rows = [
        _kv_row('ความมั่นใจ AI', f'{conf:.0f}%', accent),
        _kv_row('ราคาล่าสุด', _fmt_thb(price) if price > 0 else '-', '#0F172A'),
    ]
    if pct_24h is not None:
        p_col = '#16A34A' if float(pct_24h) >= 0 else '#DC2626'
        rows.append(_kv_row('เปลี่ยนแปลง 24 ชม.', _fmt_pct(pct_24h), p_col))
    if rsi is not None:
        rows.append(_kv_row('RSI (14)', f'{float(rsi):.1f}', '#0F172A', bold=False))
    if ema20:
        rows.append(_kv_row('EMA (20)', _fmt_thb(ema20), '#0F172A', bold=False))
    rows.append(_kv_row('แนะนำ SL / TP', f'-{sl:.1f}% / +{tp:.1f}%', '#5856D6'))
    rows.append(_sep('sm'))
    rows.append({'type': 'text', 'text': reason_th, 'size': 'xs', 'color': '#334155', 'wrap': True, 'margin': 'sm'})
    rows.append({'type': 'text', 'text': f'Model: {model_name}', 'size': 'xxs', 'color': '#94A3B8', 'margin': 'xs'})

    bubble = {
        'type': 'bubble',
        'size': 'mega',
        'header': {
            'type': 'box',
            'layout': 'vertical',
            'backgroundColor': '#FFFFFF',
            'paddingAll': '16px',
            'contents': [
                {'type': 'box', 'layout': 'vertical', 'height': '4px', 'backgroundColor': accent, 'cornerRadius': '4px', 'contents': []},
                {
                    'type': 'box',
                    'layout': 'horizontal',
                    'margin': 'md',
                    'alignItems': 'center',
                    'contents': [
                        {'type': 'text', 'text': f'AI Signal • {norm_sym}', 'weight': 'bold', 'size': 'lg', 'color': '#0F172A', 'flex': 1},
                        _pill(action, bg=pill_bg, fg=pill_fg),
                    ],
                },
            ],
        },
        'body': {
            'type': 'box',
            'layout': 'vertical',
            'backgroundColor': '#FFFFFF',
            'paddingStart': '16px',
            'paddingEnd': '16px',
            'paddingTop': '4px',
            'paddingBottom': '14px',
            'spacing': 'xs',
            'contents': rows,
        },
        'footer': {
            'type': 'box',
            'layout': 'horizontal',
            'spacing': 'sm',
            'paddingAll': '12px',
            'contents': [
                {
                    'type': 'button',
                    'style': 'primary',
                    'color': '#1F5FA8',
                    'height': 'sm',
                    'action': {'type': 'uri', 'label': 'ตั้งบอท AI บนเว็บ', 'uri': f'{WEB_BASE_URL}/bot'},
                },
                {
                    'type': 'button',
                    'style': 'secondary',
                    'height': 'sm',
                    'action': {'type': 'postback', 'label': 'เหรียญเด่นวันนี้', 'data': 'action=morning', 'displayText': 'เด่น'},
                },
            ],
        },
    }
    return _wrap_flex(f'AI วิเคราะห์ {norm_sym}: {action} ({conf:.0f}%)', bubble)


def _generate_morning_llm_summary(candidates: list, opp: dict) -> dict:
    """Call Groq LLM once to produce concise Thai morning overview + per-coin insight."""
    key = _resolve_groq_api_key()
    default_out = {
        'headline_th': 'ตลาดคริปโตเช้านี้เน้นคัดเหรียญที่มีโมเมนตัมและแนวรับแข็งแกร่ง',
        'insights': {c['symbol']: f"คะแนนเทคนิค {c.get('verdict', 'NEUTRAL')} (RSI {c.get('rsi_val') or '-'}) เหมาะติดตามจังหวะย่อตัว" for c in candidates},
    }
    if not key or not candidates:
        return default_out

    compact = {
        'top_candidates': [
            {
                'symbol': c['symbol'],
                'price_thb': c.get('price'),
                'pct_24h': c.get('pct_24h'),
                'rsi': c.get('rsi_val'),
                'verdict': c.get('verdict'),
                'consensus': c.get('consensus'),
            }
            for c in candidates
        ],
        'top_gainers': (opp.get('top_gainers') or [])[:3],
        'dip_watch': (opp.get('dip_watch') or [])[:3],
    }

    prompt = (
        'You are a concise Thai crypto market strategist for Bitkub. '
        'Given the morning market data, return ONLY valid JSON: '
        '{"headline_th": "1 concise Thai sentence under 110 chars summarizing today market", '
        '"insights": {"BTC_THB": "concise Thai trading watch note under 100 chars", ...}} '
        'Include an insight key for each symbol in top_candidates.'
    )

    headers = {'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'}
    for model_name in FALLBACK_GROQ_MODELS:
        try:
            resp = requests.post(
                GROQ_API_URL,
                headers=headers,
                json={
                    'model': model_name,
                    'temperature': 0.3,
                    'max_tokens': 500,
                    'response_format': {'type': 'json_object'},
                    'messages': [
                        {'role': 'system', 'content': prompt},
                        {'role': 'user', 'content': json.dumps(compact, ensure_ascii=False)},
                    ],
                },
                timeout=14,
            )
            if resp.status_code == 404:
                continue
            if resp.status_code == 200:
                content = (((resp.json().get('choices') or [{}])[0].get('message') or {}).get('content')) or ''
                parsed = json.loads(content) if content.strip().startswith('{') else None
                if isinstance(parsed, dict):
                    return {
                        'headline_th': str(parsed.get('headline_th') or default_out['headline_th']).strip()[:180],
                        'insights': parsed.get('insights') if isinstance(parsed.get('insights'), dict) else default_out['insights'],
                    }
        except Exception as exc:
            logger.debug('Morning LLM summary fallback (%s): %s', model_name, exc)
    return default_out


def build_morning_briefing_flex(tickers: dict = None, matrix_rows: list = None, llm_briefing: dict = None) -> dict:
    """Morning LLM Top Coins Briefing Carousel (Overview + Top 3 Coins to watch)."""
    tk = tickers if isinstance(tickers, dict) else _safe_fetch_tickers()
    opp = get_market_opportunities(tk, limit=3)

    if matrix_rows is None:
        try:
            matrix_rows = compute_evaluator_matrix()
        except Exception:
            matrix_rows = []

    # Enrich matrix rows with 24h change from tickers
    enriched = []
    for row in (matrix_rows or []):
        sym = to_order_symbol(row.get('symbol', 'BTC_THB'))
        base = sym.split('_')[0]
        t_item = tk.get(f'THB_{base}') or tk.get(sym) or {}
        pct_24h = float(t_item.get('percentChange', 0.0) or 0.0) if isinstance(t_item, dict) else 0.0
        item = dict(row)
        item['symbol'] = sym
        item['pct_24h'] = round(pct_24h, 2)
        enriched.append(item)

    if not enriched:
        # Fallback from market opportunities if OHLC matrix unavailable
        for g in (opp.get('top_gainers') or [])[:3]:
            enriched.append({
                'symbol': g['symbol'],
                'base': g['symbol'].split('_')[0],
                'price': g.get('price', 0.0),
                'pct_24h': g.get('pct_change', g.get('change_pct', 0.0)),
                'rsi_val': None,
                'consensus': 0.35,
                'verdict': 'BUY',
            })

    top3 = enriched[:3]
    briefing = llm_briefing if isinstance(llm_briefing, dict) else _generate_morning_llm_summary(top3, opp)
    headline_th = briefing.get('headline_th') or 'สรุปเหรียญเด่นน่าจับตาเช้านี้โดย Groq AI'
    insights_map = briefing.get('insights') or {}

    today_str = datetime.now(BKK_TZ).strftime('%d/%m/%Y %H:%M น.')
    top_gainer_txt = '-'
    if opp.get('top_gainers'):
        g0 = opp['top_gainers'][0]
        top_gainer_txt = f"{g0['symbol'].split('_')[0]} ({_fmt_pct(g0.get('pct_change', g0.get('change_pct', 0)))})"
    dip_txt = '-'
    if opp.get('dip_watch'):
        d0 = opp['dip_watch'][0]
        dip_txt = f"{d0['symbol'].split('_')[0]} ({_fmt_pct(d0.get('pct_change', d0.get('change_pct', 0)))})"

    bubbles = [
        {
            'type': 'bubble',
            'size': 'kilo',
            'header': {
                'type': 'box',
                'layout': 'vertical',
                'backgroundColor': '#0F172A',
                'paddingAll': '16px',
                'contents': [
                    {'type': 'text', 'text': 'MORNING AI BRIEFING', 'size': 'xxs', 'weight': 'bold', 'color': '#38BDF8'},
                    {'type': 'text', 'text': 'เหรียญเด่นน่าจับตาเช้านี้', 'size': 'lg', 'weight': 'bold', 'color': '#FFFFFF', 'margin': 'xs'},
                    {'type': 'text', 'text': today_str, 'size': 'xxs', 'color': '#94A3B8', 'margin': 'xs'},
                ],
            },
            'body': {
                'type': 'box',
                'layout': 'vertical',
                'backgroundColor': '#FFFFFF',
                'paddingAll': '14px',
                'spacing': 'sm',
                'contents': [
                    {'type': 'text', 'text': headline_th, 'size': 'xs', 'color': '#1E293B', 'wrap': True},
                    _sep('sm'),
                    _kv_row('Top Gainer 24h', top_gainer_txt, '#16A34A'),
                    _kv_row('Dip Watch 24h', dip_txt, '#DC2626'),
                    _kv_row('คัดเหรียญเด่น', f'{len(top3)} เหรียญ (ปัดขวา →)', '#1F5FA8'),
                ],
            },
            'footer': {
                'type': 'box',
                'layout': 'vertical',
                'paddingAll': '12px',
                'contents': [
                    {
                        'type': 'button',
                        'style': 'primary',
                        'color': '#1F5FA8',
                        'height': 'sm',
                        'action': {'type': 'uri', 'label': 'เปิดแดชบอร์ด', 'uri': f'{WEB_BASE_URL}/dashboard'},
                    }
                ],
            },
        }
    ]

    for rank, coin in enumerate(top3, start=1):
        sym = coin['symbol']
        verdict = str(coin.get('verdict') or 'NEUTRAL').upper()
        if 'BUY' in verdict:
            accent, p_bg, p_fg = '#16A34A', '#DCFCE7', '#16A34A'
        elif 'SELL' in verdict:
            accent, p_bg, p_fg = '#DC2626', '#FEE2E2', '#DC2626'
        else:
            accent, p_bg, p_fg = '#5856D6', '#EEF2FF', '#5856D6'

        pct_val = float(coin.get('pct_24h', 0.0) or 0.0)
        pct_col = '#16A34A' if pct_val >= 0 else '#DC2626'
        insight = str(insights_map.get(sym) or f'สัญญาณรวม {verdict} (Score {float(coin.get("consensus", 0) or 0):+.2f})').strip() or f'สัญญาณรวม {verdict}'

        bubbles.append({
            'type': 'bubble',
            'size': 'kilo',
            'header': {
                'type': 'box',
                'layout': 'vertical',
                'backgroundColor': '#FFFFFF',
                'paddingAll': '14px',
                'contents': [
                    {'type': 'box', 'layout': 'vertical', 'height': '4px', 'backgroundColor': accent, 'cornerRadius': '4px', 'contents': []},
                    {
                        'type': 'box',
                        'layout': 'horizontal',
                        'margin': 'sm',
                        'alignItems': 'center',
                        'contents': [
                            {'type': 'text', 'text': f'#{rank} {sym}', 'weight': 'bold', 'size': 'md', 'color': '#0F172A', 'flex': 1},
                            _pill(verdict, bg=p_bg, fg=p_fg),
                        ],
                    },
                ],
            },
            'body': {
                'type': 'box',
                'layout': 'vertical',
                'backgroundColor': '#FFFFFF',
                'paddingStart': '14px',
                'paddingEnd': '14px',
                'paddingTop': '4px',
                'paddingBottom': '12px',
                'spacing': 'xs',
                'contents': [
                    _kv_row('ราคาล่าสุด', _fmt_thb(coin.get('price', 0)), '#0F172A'),
                    _kv_row('24 ชม.', _fmt_pct(pct_val), pct_col),
                    _kv_row('RSI / Score', f'{coin.get("rsi_val") or "-"} / {float(coin.get("consensus", 0) or 0):+.2f}', '#475569', bold=False),
                    _sep('sm'),
                    {'type': 'text', 'text': insight, 'size': 'xs', 'color': '#334155', 'wrap': True, 'margin': 'xs'},
                ],
            },
            'footer': {
                'type': 'box',
                'layout': 'vertical',
                'paddingAll': '12px',
                'contents': [
                    {
                        'type': 'button',
                        'style': 'primary',
                        'color': '#5856D6',
                        'height': 'sm',
                        'action': {
                            'type': 'postback',
                            'label': f'วิเคราะห์เจาะลึก {sym.split("_")[0]}',
                            'data': f'action=ai&symbol={sym}',
                            'displayText': f'วิเคราะห์ {sym.split("_")[0]}',
                        },
                    }
                ],
            },
        })

    return _wrap_flex(f'เหรียญเด่นเช้านี้ (AI Briefing) — {", ".join(c["symbol"].split("_")[0] for c in top3)}', {'type': 'carousel', 'contents': bubbles})


def build_sim_flex(user: User, tickers: dict = None) -> dict:
    """Simulation Studio Flex Card."""
    tk = tickers if isinstance(tickers, dict) else _safe_fetch_tickers()
    st = build_sim_state(user, tickers=tk)
    summary = st.get('summary') or {}
    equity = float(summary.get('total_equity', 100000.0) or 100000.0)
    cash = float(summary.get('cash_thb', 100000.0) or 100000.0)
    pnl = float(summary.get('pnl_thb', summary.get('total_pnl_thb', 0.0)) or 0.0)
    pnl_pct = float(summary.get('pnl_pct', summary.get('total_pnl_pct', 0.0)) or 0.0)
    pnl_col = '#16A34A' if pnl >= 0 else '#DC2626'

    holdings = st.get('holdings') or []
    rows = [
        _kv_row('มูลค่าพอร์ตจำลองรวม', _fmt_thb(equity), '#0F172A'),
        _kv_row('เงินสดคงเหลือ (THB)', _fmt_thb(cash), '#0F172A', bold=False),
        _kv_row('Unrealized / Total PnL', f'{_fmt_signed_thb(pnl)} ({_fmt_pct(pnl_pct)})', pnl_col),
    ]
    if holdings:
        rows.append(_sep('sm'))
        for h in holdings[:4]:
            h_pnl = float(h.get('pnl_pct', 0.0) or 0.0)
            rows.append(_kv_row(
                f"{h.get('base', '')} ({float(h.get('total_qty', h.get('amount', 0)) or 0):.4f})",
                f"{_fmt_thb(h.get('value_thb', 0))} ({_fmt_pct(h_pnl)})",
                '#16A34A' if h_pnl >= 0 else '#DC2626',
                bold=False,
            ))
    else:
        rows.append(_sep('sm'))
        rows.append({'type': 'text', 'text': 'ยังไม่มีเหรียญถือครองในพอร์ตจำลอง — ทดลองซื้อขายได้ฟรีบนเว็บ', 'size': 'xs', 'color': '#64748B', 'wrap': True})

    bubble = {
        'type': 'bubble',
        'size': 'mega',
        'header': {
            'type': 'box',
            'layout': 'vertical',
            'backgroundColor': '#FFFFFF',
            'paddingAll': '16px',
            'contents': [
                {'type': 'box', 'layout': 'vertical', 'height': '4px', 'backgroundColor': '#5856D6', 'cornerRadius': '4px', 'contents': []},
                {'type': 'text', 'text': 'Simulation Studio (พอร์ตจำลอง)', 'weight': 'bold', 'size': 'lg', 'color': '#0F172A', 'margin': 'md'},
                {'type': 'text', 'text': 'ราคาจริงจาก Bitkub • เงินจำลอง ฿100,000', 'size': 'xs', 'color': '#64748B', 'margin': 'xs'},
            ],
        },
        'body': {
            'type': 'box',
            'layout': 'vertical',
            'backgroundColor': '#FFFFFF',
            'paddingStart': '16px',
            'paddingEnd': '16px',
            'paddingTop': '4px',
            'paddingBottom': '14px',
            'spacing': 'xs',
            'contents': rows,
        },
        'footer': {
            'type': 'box',
            'layout': 'vertical',
            'paddingAll': '12px',
            'contents': [
                {
                    'type': 'button',
                    'style': 'primary',
                    'color': '#5856D6',
                    'height': 'sm',
                    'action': {'type': 'uri', 'label': 'เปิด Simulation Studio', 'uri': f'{WEB_BASE_URL}/simulation'},
                }
            ],
        },
    }
    return _wrap_flex(f'พอร์ตจำลอง: {_fmt_thb(equity)} ({_fmt_pct(pnl_pct)})', bubble)


def build_link_confirmation_flex(user: User) -> dict:
    bubble = {
        'type': 'bubble',
        'body': {
            'type': 'box',
            'layout': 'vertical',
            'paddingAll': '16px',
            'spacing': 'sm',
            'contents': [
                {'type': 'box', 'layout': 'vertical', 'height': '4px', 'backgroundColor': '#16A34A', 'cornerRadius': '4px', 'contents': []},
                {'type': 'text', 'text': 'เชื่อมบัญชี LINE สำเร็จ', 'weight': 'bold', 'size': 'lg', 'color': '#0F172A', 'margin': 'md'},
                _sep('sm'),
                _kv_row('บัญชี Stupid Bot', f'{user.public_name} (@{user.username})', '#0F172A'),
                _kv_row('แพ็กเกจ', (user.plan or 'TRIAL').upper(), '#1F5FA8'),
            ],
        },
        'footer': {
            'type': 'box',
            'layout': 'vertical',
            'paddingAll': '12px',
            'contents': [
                {
                    'type': 'button',
                    'style': 'primary',
                    'color': '#1F5FA8',
                    'height': 'sm',
                    'action': {'type': 'postback', 'label': 'เปิดเมนูหลัก', 'data': 'action=menu', 'displayText': 'เมนู'},
                }
            ],
        },
    }
    return _wrap_flex(f'เชื่อมบัญชี @{user.username} สำเร็จ', bubble)


def _ask_groq_chat_assistant(question: str, tickers: dict = None) -> str:
    """Concise Thai/English crypto assistant powered by Groq LLM with live Bitkub prices."""
    key = _resolve_groq_api_key()
    tk = tickers if isinstance(tickers, dict) else _safe_fetch_tickers()
    price_lines = []
    for base in ('BTC', 'ETH', 'SOL', 'XRP', 'KUB'):
        item = tk.get(f'THB_{base}')
        if isinstance(item, dict) and item.get('last'):
            try:
                px_v = float(item['last'])
                chg_v = float(item.get('percentChange', 0) or 0)
                if math.isfinite(px_v) and math.isfinite(chg_v):
                    price_lines.append(f"{base}: {px_v:,.2f} THB ({chg_v:+.2f}%)")
            except (TypeError, ValueError):
                continue
    market_ctx = ', '.join(price_lines) if price_lines else 'Live Bitkub prices unavailable'

    if not key:
        return f'ราคาตลาด Bitkub ล่าสุด:\n{market_ctx}\n\nพิมพ์ "เมนู" เพื่อดูคำสั่งทั้งหมดครับ'

    headers = {'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'}
    sys_prompt = (
        'You are Stupid Bot LINE Assistant — a concise, helpful Thai/English crypto trading assistant. '
        f'Live Bitkub THB prices right now: {market_ctx}. '
        'Answer in the same language as the user (Thai preferred if Thai), under 450 characters, clean plain text without markdown tables.'
    )
    for model_name in FALLBACK_GROQ_MODELS:
        try:
            resp = requests.post(
                GROQ_API_URL,
                headers=headers,
                json={
                    'model': model_name,
                    'temperature': 0.35,
                    'max_tokens': 300,
                    'messages': [
                        {'role': 'system', 'content': sys_prompt},
                        {'role': 'user', 'content': question[:500]},
                    ],
                },
                timeout=12,
            )
            if resp.status_code == 404:
                continue
            if resp.status_code == 200:
                content = (((resp.json().get('choices') or [{}])[0].get('message') or {}).get('content')) or ''
                if content.strip():
                    return content.strip()[:900]
        except Exception as exc:
            logger.debug('LINE chat assistant fallback (%s): %s', model_name, exc)

    return f'ขออภัย AI ตอบกลับช้าชั่วคราวครับ\nราคาล่าสุด: {market_ctx}\nพิมพ์ "เมนู" เพื่อใช้คำสั่งลัด'


# ==========================================
# USER RESOLUTION & COMMAND DISPATCHER
# ==========================================

def _resolve_user_for_line(source_user_id: str):
    if not source_user_id:
        return None
    u = User.query.filter_by(line_user_id=source_user_id).first()
    if u and getattr(u, 'can_use_app', getattr(u, 'is_active_account', True) is not False):
        return u
    return None


def _text_msg(text: str, max_len: int = 1000) -> dict:
    clean = str(text or '').strip()[:max_len] or '-'
    return {'type': 'text', 'text': clean, 'quickReply': _quick_reply()}


def process_line_command(text: str = '', postback_data: str = '', source_user_id: str = '') -> list:
    """
    Pure command router returning a list of LINE message objects.
    Handles both natural text commands and Flex/QuickReply postback actions.
    """
    # 1. Handle Postback actions
    if postback_data:
        qs = parse_qs(postback_data, keep_blank_values=True)
        action = (qs.get('action', [''])[0] or '').strip().lower()
        user = _resolve_user_for_line(source_user_id)
        rl_key = f'line:{source_user_id or "anon"}'

        if action == 'menu':
            return [build_menu_flex(user)]
        if action == 'morning':
            from app.auth import check_rate_limit
            if not check_rate_limit('line_llm', rl_key, limit=10, window_sec=300):
                return [_text_msg('เรียกดูสรุปเช้านี้ถี่เกินไป กรุณารอสักครู่')]
            return [build_morning_briefing_flex()]
        if action == 'ai':
            from app.auth import check_rate_limit
            if not check_rate_limit('line_llm', rl_key, limit=10, window_sec=300):
                return [_text_msg('เรียกใช้ AI วิเคราะห์ถี่เกินไป กรุณารอสักครู่')]
            sym = (qs.get('symbol', ['BTC_THB'])[0] or 'BTC_THB').strip().upper()
            analysis = run_live_ai_analysis(to_order_symbol(sym))
            return [build_ai_signal_flex(sym, analysis)]

        if not user:
            return [_text_msg(f'ยังไม่พบบัญชีที่เชื่อมไว้ กรุณาสร้างรหัสเชื่อมบัญชี (LNK-XXXXXX) ที่ {WEB_BASE_URL}/settings#alerts แล้วส่ง "เชื่อมบัญชี LNK-XXXXXX"')]

        if action == 'portfolio':
            return [build_portfolio_flex(user)]
        if action == 'bots':
            return [build_bots_carousel_flex(user)]
        if action == 'sim':
            return [build_sim_flex(user)]
        if action in ('toggle_bot', 'paper_toggle'):
            try:
                bot_id = int(qs.get('id', ['0'])[0])
            except (TypeError, ValueError):
                bot_id = 0
            bot = TradeSettings.query.filter_by(id=bot_id, user_id=user.id).first()
            if not bot:
                return [_text_msg(f'ไม่พบบอทหมายเลข #{bot_id} ในบัญชีของคุณ')]
            if action == 'toggle_bot':
                bot.is_active = not bool(bot.is_active)
                note = f'{"เปิดใช้งาน" if bot.is_active else "หยุดทำงาน"}บอท #{bot.id} แล้ว'
            else:
                bot.paper_mode = not bool(bot.paper_mode)
                note = f'สลับบอท #{bot.id} เป็นโหมด {"SIM" if bot.paper_mode else "LIVE"} แล้ว'
            db.session.commit()
            return [build_bot_status_flex(bot, action_note=note)]

        return [build_menu_flex(user)]

    # 2. Handle Text messages
    raw = (text or '').strip()
    low = raw.lower()

    # Account linking via 10-min One-Time Link Code: "เชื่อมบัญชี LNK-XXXXXX" or "link LNK-XXXXXX"
    m_code = re.match(r'^(?:เชื่อมบัญชี|link)\s+(LNK-[A-Za-z0-9]{4,12})$', raw, re.IGNORECASE)
    if m_code:
        if not source_user_id:
            return [_text_msg('กรุณาส่งรหัสเชื่อมบัญชีในห้องแชตส่วนตัวกับ LINE OA เท่านั้น')]
        from app.auth import check_rate_limit
        if not check_rate_limit('line_link', f'line:{source_user_id}', limit=10, window_sec=600):
            return [_text_msg('ลองรหัสเชื่อมบัญชีบ่อยเกินไป กรุณารอสักครู่')]
        code = m_code.group(1).strip().upper()
        now_utc = datetime.utcnow()
        target_user = User.query.filter_by(line_link_code=code).first()
        if not target_user or not target_user.line_link_expires_at or target_user.line_link_expires_at < now_utc:
            return [_text_msg(f'รหัสเชื่อมบัญชี "{code}" ไม่ถูกต้องหรือหมดอายุแล้ว (มีอายุ 10 นาที) กรุณากดสร้างรหัสใหม่ที่ {WEB_BASE_URL}/settings#alerts')]
        if not getattr(target_user, 'can_use_app', getattr(target_user, 'is_active_account', True) is not False):
            return [_text_msg('บัญชีนี้ถูกระงับหรือยังรอการอนุมัติ ไม่สามารถเชื่อม LINE ได้')]
        # Atomic one-time claim to prevent concurrent replay
        claimed = (
            User.query.filter(
                User.id == target_user.id,
                User.line_link_code == code,
                User.line_link_expires_at >= now_utc,
            )
            .update({'line_link_code': '', 'line_link_expires_at': None}, synchronize_session=False)
        )
        if not claimed:
            db.session.rollback()
            return [_text_msg(f'รหัสเชื่อมบัญชี "{code}" ถูกใช้งานไปแล้ว กรุณาสร้างรหัสใหม่')]
        # Detach this LINE ID from any other user to keep 1:1 isolation
        User.query.filter(User.line_user_id == source_user_id, User.id != target_user.id).update({'line_user_id': ''}, synchronize_session=False)
        target_user.line_user_id = source_user_id
        db.session.commit()
        return [build_link_confirmation_flex(target_user)]

    if re.match(r'^(?:เชื่อมบัญชี|link)(?:\s+.*)?$', raw, re.IGNORECASE):
        return [_text_msg(f'เพื่อความปลอดภัย กรุณาล็อกอินที่ {WEB_BASE_URL}/settings#alerts แล้วกดปุ่ม "สร้างรหัสเชื่อม LINE" (LNK-XXXXXX) จากนั้นส่งข้อความ: เชื่อมบัญชี LNK-XXXXXX')]

    user = _resolve_user_for_line(source_user_id)

    # Menu
    if low in ('เมนู', 'menu', 'help', 'start', 'สวัสดี', 'hi', 'hello', '?'):
        return [build_menu_flex(user)]

    # Morning briefing
    if low in ('เด่น', 'เช้า', 'morning', 'เหรียญเด่น', 'สรุปเช้า'):
        from app.auth import check_rate_limit
        if not check_rate_limit('line_llm', f'line:{source_user_id or "anon"}', limit=10, window_sec=300):
            return [_text_msg('เรียกดูสรุปเช้านี้ถี่เกินไป กรุณารอสักครู่')]
        return [build_morning_briefing_flex()]

    # AI analysis: "วิเคราะห์ BTC" or "ai ETH"
    m_ai = re.match(r'^(?:วิเคราะห์|ai)\s+([A-Za-z0-9_]{2,16})$', raw, re.IGNORECASE)
    if m_ai:
        from app.auth import check_rate_limit
        if not check_rate_limit('line_llm', f'line:{source_user_id or "anon"}', limit=10, window_sec=300):
            return [_text_msg('เรียกใช้ AI วิเคราะห์ถี่เกินไป กรุณารอสักครู่')]
        coin = m_ai.group(1).strip().upper()
        sym = to_order_symbol(coin if '_' in coin else f'{coin}_THB')
        analysis = run_live_ai_analysis(sym)
        return [build_ai_signal_flex(sym, analysis)]

    if not user:
        account_cmds = (
            'พอร์ต', 'port', 'portfolio', 'สรุป', 'สรุปพอร์ต',
            'บอท', 'bot', 'bots', 'monitor', 'มอนิเตอร์บอท',
            'จำลอง', 'sim', 'simulation', 'พอร์ตจำลอง',
            'รายการเตือน', 'alerts', 'ดูเตือน', 'แจ้งเตือนราคา',
        )
        is_account_cmd = (
            low in account_cmds
            or bool(re.match(r'^(?:เปิดบอท|ปิดบอท|เตือน|alert)\b', raw, re.IGNORECASE))
        )
        if is_account_cmd:
            return [_text_msg(f'ยังไม่พบบัญชีที่เชื่อมไว้ กรุณาสร้างรหัสเชื่อมบัญชี (LNK-XXXXXX) ที่ {WEB_BASE_URL}/settings#alerts แล้วพิมพ์: เชื่อมบัญชี LNK-XXXXXX')]
        from app.auth import check_rate_limit
        if not check_rate_limit('line_qa', f'line:{source_user_id or "anon"}', limit=12, window_sec=300):
            return [_text_msg('ส่งคำถามถี่เกินไป กรุณารอสักครู่')]
        # Unlinked users stay safely in read-only Q&A mode (no account actions)
        answer = _ask_groq_chat_assistant(raw)
        return [_text_msg(answer)]

    # Portfolio
    if low in ('พอร์ต', 'port', 'portfolio', 'สรุป', 'สรุปพอร์ต'):
        return [build_portfolio_flex(user)]

    # Bots monitor
    if low in ('บอท', 'bot', 'bots', 'monitor', 'มอนิเตอร์บอท'):
        return [build_bots_carousel_flex(user)]

    # Simulation
    if low in ('จำลอง', 'sim', 'simulation', 'พอร์ตจำลอง'):
        return [build_sim_flex(user)]

    # Toggle bot by text: "เปิดบอท 1" / "ปิดบอท 1"
    m_bot = re.match(r'^(เปิดบอท|ปิดบอท)\s+#?(\d+)$', raw)
    if m_bot:
        cmd_word, bot_id = m_bot.group(1), int(m_bot.group(2))
        bot = TradeSettings.query.filter_by(id=bot_id, user_id=user.id).first()
        if not bot:
            return [_text_msg(f'ไม่พบบอทหมายเลข #{bot_id} ในบัญชีของคุณ')]
        bot.is_active = (cmd_word == 'เปิดบอท')
        db.session.commit()
        note = f'{"เปิดใช้งาน" if bot.is_active else "หยุดทำงาน"}บอท #{bot.id} แล้ว'
        return [build_bot_status_flex(bot, action_note=note)]

    # Price Alert command: "เตือน BTC 2000000" or "alert ETH 95000"
    m_alert = re.match(r'^(?:เตือน|alert)\s+([A-Za-z0-9_]{2,16})\s+([0-9][0-9,\.]*)$', raw, re.IGNORECASE)
    if m_alert:
        coin = m_alert.group(1).strip().upper()
        sym = to_order_symbol(coin if '_' in coin else f'{coin}_THB')
        try:
            target_px = float(m_alert.group(2).replace(',', ''))
        except ValueError:
            return [_text_msg('รูปแบบราคาไม่ถูกต้อง ตัวอย่าง: เตือน BTC 2000000')]
        if not math.isfinite(target_px) or target_px <= 0 or target_px > 1e12:
            return [_text_msg('ราคาเป้าหมายต้องมากกว่า 0 บาท')]
        if PriceAlert.query.filter_by(user_id=user.id, is_triggered=False).count() >= 50:
            return [_text_msg('คุณตั้งเตือนราคาที่ยังไม่ทำงานครบสูงสุด 50 รายการแล้ว')]

        tk = _safe_fetch_tickers()
        live_px = _resolve_ticker_price_local(tk, sym)
        if live_px <= 0:
            return [_text_msg(f'ยังไม่สามารถดึงราคาปัจจุบันของ {sym} ได้ กรุณาลองใหม่อีกครั้ง')]
        direction = 'ABOVE' if target_px >= live_px else 'BELOW'

        alert = PriceAlert(
            user_id=user.id,
            symbol=sym,
            target_price=target_px,
            direction=direction,
            is_triggered=False,
            created_at=datetime.utcnow(),
        )
        db.session.add(alert)
        db.session.commit()
        return [build_price_alert_confirm_flex(alert, live_px)]

    # List active Price Alerts
    if low in ('รายการเตือน', 'alerts', 'ดูเตือน', 'แจ้งเตือนราคา'):
        active_alerts = (
            PriceAlert.query.filter_by(user_id=user.id, is_triggered=False)
            .order_by(PriceAlert.created_at.desc())
            .limit(10)
            .all()
        )
        return [build_price_alerts_list_flex(active_alerts)]

    # Natural language Agentic AI Chat with persistent memory & user-scoped actions
    from app.auth import check_rate_limit
    if not check_rate_limit('agent_chat', str(user.id), limit=30, window_sec=300):
        return [_text_msg('ส่งข้อความถี่เกินไป กรุณารอสักครู่')]
    try:
        from app.agent_chat import run_agentic_chat
        res = run_agentic_chat(user, raw, channel='line')
        if isinstance(res, dict) and res.get('ok') and res.get('reply'):
            parts = [str(res['reply']).strip()]
            actions = res.get('actions') or []
            if actions:
                action_lines = [
                    f"- {a.get('summary') or a.get('tool')}"
                    for a in actions
                    if isinstance(a, dict) and (a.get('summary') or a.get('tool'))
                ]
                if action_lines:
                    parts.append('ดำเนินการแล้ว:\n' + '\n'.join(action_lines))
            links = res.get('links') or []
            if links:
                link_lines = []
                for lk in links[:2]:
                    if isinstance(lk, dict) and lk.get('url'):
                        u = str(lk['url'])
                        full_u = u if u.startswith('http') else f'{WEB_BASE_URL}{u if u.startswith("/") else "/" + u}'
                        lbl = str(lk.get('label') or 'เปิดดูบนเว็บ')
                        link_lines.append(f'- {lbl}: {full_u}')
                if link_lines:
                    parts.append('\n'.join(link_lines))
            return [_text_msg('\n\n'.join(parts), max_len=4500)]
    except Exception as exc:
        logger.warning('LINE agentic chat error for user_id=%s: %s', user.id, exc)
        try:
            db.session.rollback()
        except Exception:
            pass

    # Graceful fallback via stateless Groq Q&A
    answer = _ask_groq_chat_assistant(raw)
    return [_text_msg(answer)]


def build_price_alert_confirm_flex(alert: PriceAlert, live_price: float = 0.0) -> dict:
    dir_txt = 'ราคาทะลุขึ้น ≥' if alert.direction == 'ABOVE' else 'ราคาหลุดลง ≤'
    accent = '#16A34A' if alert.direction == 'ABOVE' else '#DC2626'
    bubble = {
        'type': 'bubble',
        'body': {
            'type': 'box',
            'layout': 'vertical',
            'paddingAll': '16px',
            'spacing': 'sm',
            'contents': [
                {'type': 'box', 'layout': 'vertical', 'height': '4px', 'backgroundColor': accent, 'cornerRadius': '4px', 'contents': []},
                {'type': 'text', 'text': f'ตั้งเตือนราคา #{alert.id} สำเร็จ', 'weight': 'bold', 'size': 'md', 'color': '#0F172A', 'margin': 'md'},
                _sep('sm'),
                _kv_row('เหรียญ', alert.symbol, '#0F172A'),
                _kv_row('เงื่อนไข', f'{dir_txt} {_fmt_thb(alert.target_price)}', accent),
                _kv_row('ราคาปัจจุบัน', _fmt_thb(live_price) if live_price > 0 else '-', '#64748B', bold=False),
            ],
        },
        'footer': {
            'type': 'box',
            'layout': 'vertical',
            'paddingAll': '12px',
            'contents': [
                {
                    'type': 'button',
                    'style': 'secondary',
                    'height': 'sm',
                    'action': {'type': 'message', 'label': 'ดูรายการเตือนทั้งหมด', 'text': 'รายการเตือน'},
                }
            ],
        },
    }
    return _wrap_flex(f'ตั้งเตือน {alert.symbol} {dir_txt} {_fmt_thb(alert.target_price)}', bubble)


def build_price_alerts_list_flex(alerts: list) -> dict:
    if not alerts:
        return _text_msg('ยังไม่มีรายการเตือนราคาที่เปิดอยู่\nพิมพ์ตัวอย่าง: เตือน BTC 2000000')
    rows = []
    for a in alerts[:8]:
        arrow = '↑ ≥' if a.direction == 'ABOVE' else '↓ ≤'
        col = '#16A34A' if a.direction == 'ABOVE' else '#DC2626'
        rows.append(_kv_row(f'#{a.id} {a.symbol}', f'{arrow} {_fmt_thb(a.target_price)}', col))
    bubble = {
        'type': 'bubble',
        'body': {
            'type': 'box',
            'layout': 'vertical',
            'paddingAll': '16px',
            'spacing': 'sm',
            'contents': [
                {'type': 'box', 'layout': 'vertical', 'height': '4px', 'backgroundColor': '#1F5FA8', 'cornerRadius': '4px', 'contents': []},
                {'type': 'text', 'text': f'รายการเตือนราคา ({len(alerts)})', 'weight': 'bold', 'size': 'md', 'color': '#0F172A', 'margin': 'md'},
                _sep('sm'),
                *rows,
            ],
        },
    }
    return _wrap_flex(f'รายการเตือนราคา ({len(alerts)} รายการ)', bubble)


def build_price_alert_triggered_flex(alert: PriceAlert, current_price: float) -> dict:
    dir_txt = 'ทะลุเป้าหมายขึ้น' if alert.direction == 'ABOVE' else 'หลุดเป้าหมายลง'
    accent = '#16A34A' if alert.direction == 'ABOVE' else '#DC2626'
    bubble = {
        'type': 'bubble',
        'body': {
            'type': 'box',
            'layout': 'vertical',
            'paddingAll': '16px',
            'spacing': 'sm',
            'contents': [
                {'type': 'box', 'layout': 'vertical', 'height': '4px', 'backgroundColor': accent, 'cornerRadius': '4px', 'contents': []},
                {'type': 'text', 'text': f'แจ้งเตือนราคา: {alert.symbol}', 'weight': 'bold', 'size': 'lg', 'color': '#0F172A', 'margin': 'md'},
                {'type': 'text', 'text': f'ราคา{dir_txt}ที่คุณตั้งไว้แล้ว!', 'size': 'xs', 'color': '#64748B'},
                _sep('sm'),
                _kv_row('ราคาเป้าหมาย', _fmt_thb(alert.target_price), '#0F172A', bold=False),
                _kv_row('ราคาล่าสุด', _fmt_thb(current_price), accent),
            ],
        },
        'footer': {
            'type': 'box',
            'layout': 'horizontal',
            'spacing': 'sm',
            'paddingAll': '12px',
            'contents': [
                {
                    'type': 'button',
                    'style': 'primary',
                    'color': '#5856D6',
                    'height': 'sm',
                    'action': {'type': 'postback', 'label': 'วิเคราะห์ AI', 'data': f'action=ai&symbol={alert.symbol}', 'displayText': f'วิเคราะห์ {alert.symbol.split("_")[0]}'},
                },
                {
                    'type': 'button',
                    'style': 'secondary',
                    'height': 'sm',
                    'action': {'type': 'uri', 'label': 'เปิดเว็บ', 'uri': f'{WEB_BASE_URL}/bot'},
                },
            ],
        },
    }
    return _wrap_flex(f'แจ้งเตือนราคา {alert.symbol}: {_fmt_thb(current_price)}', bubble)


def build_trade_receipt_flex(symbol: str, side: str, price: float, amount: float, cost: float, is_paper: bool, label: str) -> dict:
    side_u = str(side or 'BUY').upper()
    accent = '#16A34A' if side_u == 'BUY' else '#DC2626'
    mode_txt = 'SIM (พอร์ตจำลอง)' if is_paper else 'LIVE (Bitkub จริง)'
    now_str = datetime.now(BKK_TZ).strftime('%d/%m %H:%M น.')
    bubble = {
        'type': 'bubble',
        'body': {
            'type': 'box',
            'layout': 'vertical',
            'paddingAll': '16px',
            'spacing': 'xs',
            'contents': [
                {'type': 'box', 'layout': 'vertical', 'height': '4px', 'backgroundColor': accent, 'cornerRadius': '4px', 'contents': []},
                {
                    'type': 'box',
                    'layout': 'horizontal',
                    'margin': 'md',
                    'alignItems': 'center',
                    'contents': [
                        {'type': 'text', 'text': f'{side_u} {symbol}', 'weight': 'bold', 'size': 'lg', 'color': '#0F172A', 'flex': 1},
                        _pill('SIM' if is_paper else 'LIVE', bg='#EEF2FF' if is_paper else '#FEF2F2', fg='#4F46E5' if is_paper else '#DC2626'),
                    ],
                },
                {'type': 'text', 'text': f'{label} • {now_str}', 'size': 'xxs', 'color': '#64748B'},
                _sep('sm'),
                _kv_row('ราคาที่จับคู่', _fmt_thb(price), '#0F172A'),
                _kv_row('จำนวนเหรียญ', f'{float(amount or 0):.6f}', '#0F172A', bold=False),
                _kv_row('มูลค่ารวม', _fmt_thb(cost), accent),
                _kv_row('โหมด', mode_txt, '#64748B', bold=False),
            ],
        },
    }
    return _wrap_flex(f'[{ "SIM" if is_paper else "LIVE" }] {side_u} {symbol} {_fmt_thb(cost)} @ {_fmt_thb(price)}', bubble)


def notify_trade_execution(user_id, symbol: str, side: str, price: float, amount: float, cost: float, is_paper: bool, label: str):
    """Asynchronously push a real-time trade receipt Flex Card to the user's LINE OA."""
    try:
        if current_app.config.get('TESTING', False):
            return False
        user = db.session.get(User, user_id) if user_id else None
        if not user or getattr(user, 'line_notify_trades', True) is False:
            return False
        target_uid = (getattr(user, 'line_user_id', '') or '').strip()
        if not target_uid:
            return False
        token = get_platform_setting('line_channel_access_token', '').strip()
        if not token:
            return False
        flex_msg = build_trade_receipt_flex(symbol, side, price, amount, cost, is_paper, label)

        def _send():
            push_line_messages(target_uid, [flex_msg], access_token=token)

        threading.Thread(target=_send, daemon=True).start()
        return True
    except Exception:
        return False


# ==========================================
# WEBHOOK ENDPOINT (CSRF-EXEMPT, HMAC-VERIFIED)
# ==========================================

def _dispatch_line_events(app_obj, events: list):
    with app_obj.app_context():
        for ev in events:
            if not isinstance(ev, dict):
                continue
            ev_type = ev.get('type')
            reply_token = ev.get('replyToken', '')
            source = ev.get('source') or {}
            source_uid = str(source.get('userId') or '').strip()

            try:
                messages = []
                if ev_type == 'message':
                    msg_obj = ev.get('message') or {}
                    if msg_obj.get('type') == 'text':
                        messages = process_line_command(
                            text=msg_obj.get('text', ''),
                            source_user_id=source_uid,
                        )
                elif ev_type == 'postback':
                    pb = ev.get('postback') or {}
                    messages = process_line_command(
                        postback_data=pb.get('data', ''),
                        source_user_id=source_uid,
                    )
                elif ev_type == 'follow':
                    user = _resolve_user_for_line(source_uid)
                    messages = [build_menu_flex(user)]

                if messages and reply_token:
                    reply_line_messages(reply_token, messages)
            except Exception as exc:
                logger.error('Error handling LINE event %s: %s', ev_type, exc)
                try:
                    db.session.rollback()
                except Exception:
                    pass


@bp.route('/api/line/webhook', methods=['POST'])
def line_webhook():
    body_bytes = request.get_data() or b''
    signature = request.headers.get('X-Line-Signature', '')
    channel_secret = (get_platform_setting('line_channel_secret', '') or '').strip()
    if not channel_secret:
        return jsonify({'ok': False, 'error': 'LINE channel secret is not configured'}), 503
    if not verify_line_signature(body_bytes, signature, channel_secret):
        return jsonify({'ok': False, 'error': 'Invalid X-Line-Signature'}), 401

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({'ok': False, 'error': 'Invalid JSON payload'}), 400
    events = payload.get('events')
    if not isinstance(events, list):
        events = []
    events = events[:10]

    # LINE Developers Console "Verify" sends {"events": []}
    if not events:
        return jsonify({'ok': True}), 200

    app_obj = current_app._get_current_object()
    if app_obj.config.get('TESTING', False):
        _dispatch_line_events(app_obj, events)
    else:
        # Return 200 OK immediately so LINE never times out during Groq LLM / Bitkub calls
        threading.Thread(target=_dispatch_line_events, args=(app_obj, events), daemon=True).start()

    return jsonify({'ok': True}), 200


# ==========================================
# WEB MANAGEMENT APIs (CSRF-PROTECTED)
# ==========================================

@bp.route('/api/line/config', methods=['GET'])
@login_required
def api_get_line_config():
    return jsonify(get_line_config_dict(current_user)), 200


@bp.route('/api/line/link-code', methods=['POST'])
@login_required
def api_generate_line_link_code():
    """Generate a 10-minute one-time link code (LNK-XXXXXX) for secure LINE OA binding."""
    code = f'LNK-{secrets.token_hex(3).upper()}'
    current_user.line_link_code = code
    current_user.line_link_expires_at = datetime.utcnow() + timedelta(minutes=10)
    db.session.commit()
    return jsonify({
        'ok': True,
        'link_code': code,
        'expires_in_seconds': 600,
        'instruction': f'ส่งข้อความ "เชื่อมบัญชี {code}" ไปที่ LINE OA ภายใน 10 นาที',
    }), 200


@bp.route('/api/line/config', methods=['POST'])
@login_required
def api_save_line_config():
    data = _get_payload()
    is_admin = bool(getattr(current_user, 'is_admin', False))

    global_fields = {'channel_access_token', 'channel_secret', 'default_user_id', 'morning_enabled', 'morning_time', 'evening_enabled'}
    if not is_admin:
        # Strict RBAC: reject ANY request from a USER that tries to touch global LINE OA settings
        if any(k in data for k in global_fields):
            return jsonify({'ok': False, 'error': 'ต้องมีสิทธิ์ผู้ดูแลระบบ (Admin) เพื่อแก้ไขการตั้งค่า LINE OA กลาง'}), 403
    else:
        token = str(data.get('channel_access_token') or '').strip()
        secret = str(data.get('channel_secret') or '').strip()
        if token:
            set_platform_setting('line_channel_access_token', token, is_secret=True, commit=False)
        if secret:
            set_platform_setting('line_channel_secret', secret, is_secret=True, commit=False)

        if 'default_user_id' in data:
            uid = str(data.get('default_user_id') or '').strip()[:64]
            set_platform_setting('line_default_user_id', uid, is_secret=False, commit=False)

        if 'morning_enabled' in data:
            enabled = _parse_bool(data.get('morning_enabled'), default=True)
            set_platform_setting('line_morning_enabled', '1' if enabled else '0', is_secret=False, commit=False)

        if 'evening_enabled' in data:
            ev_enabled = _parse_bool(data.get('evening_enabled'), default=True)
            set_platform_setting('line_evening_enabled', '1' if ev_enabled else '0', is_secret=False, commit=False)

        if 'morning_time' in data:
            m_time = str(data.get('morning_time') or '08:00').strip()
            if not _HHMM_RE.match(m_time):
                m_time = '08:00'
            set_platform_setting('line_morning_time', m_time, is_secret=False, commit=False)

    if 'user_line_id' in data or 'linked_line_id' in data:
        new_uid = str(data.get('user_line_id') if 'user_line_id' in data else data.get('linked_line_id') or '').strip()[:64]
        if not is_admin:
            # Non-admins may only unlink (''); binding requires the verified LNK-XXXXXX flow
            if new_uid and new_uid != (current_user.line_user_id or '').strip():
                return jsonify({'ok': False, 'error': 'กรุณาเชื่อมบัญชี LINE ผ่านรหัสยืนยัน LNK-XXXXXX เท่านั้น'}), 403
            current_user.line_user_id = new_uid
        else:
            if new_uid:
                User.query.filter(User.line_user_id == new_uid, User.id != current_user.id).update({'line_user_id': ''}, synchronize_session=False)
            current_user.line_user_id = new_uid
    elif is_admin and 'default_user_id' in data and not (current_user.line_user_id or '').strip():
        uid = str(data.get('default_user_id') or '').strip()[:64]
        if uid:
            User.query.filter(User.line_user_id == uid, User.id != current_user.id).update({'line_user_id': ''}, synchronize_session=False)
            current_user.line_user_id = uid

    if 'line_notify_trades' in data:
        current_user.line_notify_trades = _parse_bool(data.get('line_notify_trades'), default=True)
    if 'line_notify_morning' in data:
        current_user.line_notify_morning = _parse_bool(data.get('line_notify_morning'), default=True)
    if 'line_notify_evening' in data:
        current_user.line_notify_evening = _parse_bool(data.get('line_notify_evening'), default=True)

    db.session.commit()
    return jsonify(get_line_config_dict(current_user)), 200


@bp.route('/api/line/send-test', methods=['POST'])
@login_required
def api_line_send_test():
    from app.auth import check_rate_limit
    if not check_rate_limit('line_push_btn', str(current_user.id), limit=5, window_sec=300):
        return jsonify({'ok': False, 'error': 'ส่งข้อความทดสอบถี่เกินไป กรุณารอสักครู่'}), 429
    target = (current_user.line_user_id or '').strip()
    if not target and getattr(current_user, 'is_admin', False):
        target = get_platform_setting('line_default_user_id', '').strip()
    if not target:
        return jsonify({'ok': False, 'error': 'กรุณาเชื่อมบัญชี LINE ของคุณก่อน (สร้างรหัส LNK แล้วส่งใน LINE OA)', 'target_user_id': ''}), 400
    msg = build_menu_flex(current_user)
    res = push_line_messages(target, [msg])
    res['target_user_id'] = target
    return jsonify(res), 200 if res.get('ok') else 400


@bp.route('/api/line/send-morning', methods=['POST'])
@login_required
def api_line_send_morning():
    from app.auth import check_rate_limit
    if not check_rate_limit('line_push_btn', str(current_user.id), limit=5, window_sec=300):
        return jsonify({'ok': False, 'error': 'ส่งสรุปเช้านี้ถี่เกินไป กรุณารอสักครู่'}), 429
    target = (current_user.line_user_id or '').strip()
    if not target and getattr(current_user, 'is_admin', False):
        target = get_platform_setting('line_default_user_id', '').strip()
    if not target:
        return jsonify({'ok': False, 'error': 'กรุณาเชื่อมบัญชี LINE ของคุณก่อน (สร้างรหัส LNK แล้วส่งใน LINE OA)', 'target_user_id': ''}), 400
    msg = build_morning_briefing_flex()
    res = push_line_messages(target, [msg])
    res['target_user_id'] = target
    return jsonify(res), 200 if res.get('ok') else 400


# ==========================================
# LINE RICH MENU BUILDER & INSTALLER (2500x1686)
# ==========================================

def build_rich_menu_payload() -> dict:
    """Build 6-tile (3x2) 2500x1686 LINE Rich Menu JSON payload."""
    w1, w2, w3 = 833, 834, 833
    h1, h2 = 843, 843
    return {
        'size': {'width': 2500, 'height': 1686},
        'selected': True,
        'name': 'Stupid Bot Flagship Menu',
        'chatBarText': 'เมนู Stupid Bot',
        'areas': [
            {
                'bounds': {'x': 0, 'y': 0, 'width': w1, 'height': h1},
                'action': {'type': 'postback', 'label': 'สรุปพอร์ต', 'data': 'action=portfolio', 'displayText': 'พอร์ต'},
            },
            {
                'bounds': {'x': w1, 'y': 0, 'width': w2, 'height': h1},
                'action': {'type': 'postback', 'label': 'มอนิเตอร์บอท', 'data': 'action=bots', 'displayText': 'บอท'},
            },
            {
                'bounds': {'x': w1 + w2, 'y': 0, 'width': w3, 'height': h1},
                'action': {'type': 'postback', 'label': 'เหรียญเด่น AI', 'data': 'action=morning', 'displayText': 'เด่น'},
            },
            {
                'bounds': {'x': 0, 'y': h1, 'width': w1, 'height': h2},
                'action': {'type': 'postback', 'label': 'วิเคราะห์ BTC', 'data': 'action=ai&symbol=BTC_THB', 'displayText': 'วิเคราะห์ BTC'},
            },
            {
                'bounds': {'x': w1, 'y': h1, 'width': w2, 'height': h2},
                'action': {'type': 'postback', 'label': 'พอร์ตจำลอง', 'data': 'action=sim', 'displayText': 'จำลอง'},
            },
            {
                'bounds': {'x': w1 + w2, 'y': h1, 'width': w3, 'height': h2},
                'action': {'type': 'uri', 'label': 'เปิดแดชบอร์ด', 'uri': f'{WEB_BASE_URL}/dashboard'},
            },
        ],
    }


def _load_rich_menu_font(size: int, bold: bool = False):
    from PIL import ImageFont
    candidates = [
        'C:/Windows/Fonts/LeelawUI.ttf',
        'C:/Windows/Fonts/leelawdb.ttf' if bold else 'C:/Windows/Fonts/leelawui.ttf',
        'C:/Windows/Fonts/tahomabd.ttf' if bold else 'C:/Windows/Fonts/tahoma.ttf',
        'C:/Windows/Fonts/segoeuib.ttf' if bold else 'C:/Windows/Fonts/segoeui.ttf',
        '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def generate_rich_menu_png() -> bytes:
    """Return the modern clean 2500x1686 6-tile Rich Menu PNG (uses static master artwork if present)."""
    static_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'img', 'line-rich-menu.png')
    if os.path.exists(static_path):
        try:
            with open(static_path, 'rb') as f:
                data = f.read()
            if data[:8] == b'\x89PNG\r\n\x1a\n' and len(data) <= 1024 * 1024:
                return data
        except Exception as exc:
            logger.debug('Fallback to Pillow Rich Menu render: %s', exc)

    from PIL import Image, ImageDraw

    W, H = 2500, 1686
    img = Image.new('RGB', (W, H), '#F2F5FA')
    draw = ImageDraw.Draw(img)

    tiles = [
        (0, 0, 833, 843, '#FFFFFF', '#1F5FA8', 'Portfolio & PnL', 'สรุปพอร์ต'),
        (833, 0, 1667, 843, '#FFFFFF', '#10B981', 'Auto Trading', 'มอนิเตอร์บอท'),
        (1667, 0, 2500, 843, '#FFFFFF', '#6366F1', 'Morning Briefing', 'เหรียญเด่น AI'),
        (0, 843, 833, 1686, '#FFFFFF', '#F59E0B', 'AI Signal', 'วิเคราะห์ BTC'),
        (833, 843, 1667, 1686, '#FFFFFF', '#0EA5E9', 'Sim Studio', 'พอร์ตจำลอง'),
        (1667, 843, 2500, 1686, '#1F5FA8', '#FFFFFF', 'saving.nutthawut.dev', 'เปิดแดชบอร์ด'),
    ]

    f_title = _load_rich_menu_font(76, bold=True)
    f_sub = _load_rich_menu_font(42, bold=False)

    pad = 26
    for x0, y0, x1, y1, bg, accent, sub, title in tiles:
        is_primary = (bg == '#1F5FA8')
        outline = '#0066FF' if is_primary else '#E2E8F0'
        draw.rounded_rectangle([x0 + pad, y0 + pad, x1 - pad, y1 - pad], radius=56, fill=bg, outline=outline, width=3)
        cx = (x0 + x1) // 2
        cy = y0 + 290
        badge_bg = '#2B8FFF' if is_primary else '#F1F5F9'
        draw.rounded_rectangle([cx - 125, cy - 125, cx + 125, cy + 125], radius=64, fill=badge_bg, outline=accent, width=5)
        draw.ellipse([cx - 38, cy - 38, cx + 38, cy + 38], fill=accent)
        title_col = '#FFFFFF' if is_primary else '#0F172A'
        sub_col = '#E0F2FE' if is_primary else '#64748B'
        draw.text((cx, y0 + 510), title, fill=title_col, font=f_title, anchor='mm')
        draw.text((cx, y0 + 600), sub, fill=sub_col, font=f_sub, anchor='mm')

    buf = io.BytesIO()
    img.save(buf, format='PNG', optimize=True)
    return buf.getvalue()


def install_line_rich_menu(access_token: str = None) -> dict:
    """Create, upload PNG image, and set the 6-tile Rich Menu as default for all LINE OA users."""
    token = (access_token or get_platform_setting('line_channel_access_token', '')).strip()
    if not token:
        return {'ok': False, 'error': 'ยังไม่ได้ตั้งค่า LINE Channel Access Token'}

    headers_json = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}
    try:
        # 1. Create Rich Menu metadata
        r1 = requests.post(LINE_RICHMENU_URL, headers=headers_json, json=build_rich_menu_payload(), timeout=15)
        if r1.status_code != 200:
            return {'ok': False, 'step': 'create', 'status_code': r1.status_code, 'error': r1.text[:240]}
        rich_menu_id = (r1.json() or {}).get('richMenuId', '')
        if not rich_menu_id:
            return {'ok': False, 'step': 'create', 'error': 'Missing richMenuId in LINE response'}

        # 2. Upload 2500x1686 PNG
        png_bytes = generate_rich_menu_png()
        r2 = requests.post(
            f'{LINE_RICHMENU_DATA_URL}/{rich_menu_id}/content',
            headers={'Authorization': f'Bearer {token}', 'Content-Type': 'image/png'},
            data=png_bytes,
            timeout=20,
        )
        if r2.status_code != 200:
            return {'ok': False, 'step': 'upload_image', 'status_code': r2.status_code, 'error': r2.text[:240]}

        # 3. Set as default Rich Menu for all users
        r3 = requests.post(
            f'{LINE_RICHMENU_DEFAULT_URL}/{rich_menu_id}',
            headers={'Authorization': f'Bearer {token}'},
            timeout=15,
        )
        if r3.status_code != 200:
            return {'ok': False, 'step': 'set_default', 'status_code': r3.status_code, 'error': r3.text[:240]}

        set_platform_setting('line_rich_menu_id', rich_menu_id, is_secret=False, commit=True)
        return {'ok': True, 'rich_menu_id': rich_menu_id}
    except Exception as exc:
        logger.warning('LINE Rich Menu install failed (%s)', type(exc).__name__)
        return {'ok': False, 'error': 'ติดตั้ง Rich Menu ไม่สำเร็จ กรุณาตรวจสอบ Token และลองใหม่'}


@bp.route('/api/line/rich-menu/install', methods=['POST'])
@login_required
def api_line_install_rich_menu():
    if not getattr(current_user, 'is_admin', False):
        return jsonify({'ok': False, 'error': 'Admin privileges required'}), 403
    res = install_line_rich_menu()
    return jsonify(res), 200 if res.get('ok') else 400


# ==========================================
# DAILY EVENING PNL SUMMARY & PRICE ALERTS SCHEDULER JOBS
# ==========================================

def run_evening_pnl_if_due(app, now_bkk: datetime = None) -> bool:
    """Push Daily Evening PnL Summary at 21:00 Asia/Bangkok (once per day)."""
    with app.app_context():
        try:
            if not _parse_bool(get_platform_setting('line_evening_enabled', '1'), default=True):
                return False
            token = get_platform_setting('line_channel_access_token', '').strip()
            if not token:
                return False

            now_local = now_bkk if now_bkk is not None else datetime.now(BKK_TZ)
            today_str = now_local.strftime('%Y-%m-%d')
            if get_platform_setting('line_last_evening_date', '') == today_str:
                return False
            if now_local.strftime('%H:%M') < '21:00':
                return False

            tk = _safe_fetch_tickers()
            users = User.query.filter(User.line_user_id != '').all()
            eligible = []
            for u in users:
                if getattr(u, 'line_notify_evening', True) is False:
                    continue
                if not getattr(u, 'can_use_app', getattr(u, 'is_active_account', True) is not False):
                    continue
                uid = (u.line_user_id or '').strip()
                if uid:
                    eligible.append((u, uid))

            default_uid = get_platform_setting('line_default_user_id', '').strip()
            admin_owner = User.query.filter_by(is_admin=True).first() if default_uid else None
            if not eligible and not (default_uid and admin_owner):
                return False

            # Claim date before external pushes so overlapping workers never double-send
            set_platform_setting('line_last_evening_date', today_str, is_secret=False, commit=True)

            sent_any = False
            sent_ids = set()
            for u, uid in eligible:
                if uid in sent_ids:
                    continue
                msg = build_portfolio_flex(u, tickers=tk)
                r = push_line_messages(uid, [msg], access_token=token)
                if r.get('ok'):
                    sent_any = True
                    sent_ids.add(uid)

            if default_uid and default_uid not in sent_ids and admin_owner:
                msg = build_portfolio_flex(admin_owner, tickers=tk)
                r = push_line_messages(default_uid, [msg], access_token=token)
                if r.get('ok'):
                    sent_any = True

            if not sent_any:
                set_platform_setting('line_last_evening_date', '', is_secret=False, commit=True)
            return sent_any
        except Exception as exc:
            logger.error('Evening LINE PnL scheduler error: %s', exc)
            try:
                db.session.rollback()
            except Exception:
                pass
            return False


def check_price_alerts_cycle(app, tickers: dict = None) -> int:
    """Check active PriceAlert rows against live Bitkub prices and push LINE alerts when crossed."""
    with app.app_context():
        try:
            active = PriceAlert.query.filter_by(is_triggered=False).all()
            if not active:
                return 0
            tk = tickers if isinstance(tickers, dict) else _safe_fetch_tickers()
            if not tk or 'error' in tk:
                return 0

            token = get_platform_setting('line_channel_access_token', '').strip()
            if not token:
                return 0
            triggered_count = 0

            for alert in active:
                px = _resolve_ticker_price_local(tk, alert.symbol)
                if px <= 0:
                    continue
                hit = (
                    (alert.direction == 'ABOVE' and px >= alert.target_price)
                    or (alert.direction == 'BELOW' and px <= alert.target_price)
                )
                if not hit:
                    continue

                # Only push to the owning active/approved user's own linked LINE ID (never fall back to admin)
                user = db.session.get(User, alert.user_id)
                if not user or not getattr(user, 'can_use_app', getattr(user, 'is_active_account', True) is not False):
                    continue
                target_uid = (getattr(user, 'line_user_id', '') or '').strip()
                if not target_uid:
                    continue

                # Atomically claim & commit before external HTTP push to prevent duplicate sends
                claimed = (
                    PriceAlert.query.filter_by(id=alert.id, is_triggered=False)
                    .update({'is_triggered': True, 'triggered_at': datetime.utcnow()}, synchronize_session=False)
                )
                db.session.commit()
                if not claimed:
                    continue
                triggered_count += 1
                push_line_messages(target_uid, [build_price_alert_triggered_flex(alert, px)], access_token=token)

            return triggered_count
        except Exception as exc:
            logger.error('PriceAlert scheduler error: %s', exc)
            try:
                db.session.rollback()
            except Exception:
                pass
            return 0


# ==========================================
# DAILY MORNING BRIEFING SCHEDULER JOB
# ==========================================

def run_morning_briefing_if_due(app, now_bkk: datetime = None) -> bool:
    """
    Check if the daily morning LLM briefing is due (Asia/Bangkok time) and push once per day.
    Returns True if a briefing was sent.
    """
    with app.app_context():
        try:
            if not _parse_bool(get_platform_setting('line_morning_enabled', '1'), default=True):
                return False
            token = get_platform_setting('line_channel_access_token', '').strip()
            if not token:
                return False

            now_local = now_bkk if now_bkk is not None else datetime.now(BKK_TZ)
            today_str = now_local.strftime('%Y-%m-%d')
            if get_platform_setting('line_last_morning_date', '') == today_str:
                return False

            target_time = get_platform_setting('line_morning_time', '08:00') or '08:00'
            if not _HHMM_RE.match(target_time):
                target_time = '08:00'
            if now_local.strftime('%H:%M') < target_time:
                return False

            # Gather unique LINE recipients respecting per-user line_notify_morning
            recipients = set()
            default_uid = get_platform_setting('line_default_user_id', '').strip()
            if default_uid:
                recipients.add(default_uid)
            for u in User.query.filter(User.line_user_id != '').all():
                if not getattr(u, 'can_use_app', getattr(u, 'is_active_account', True) is not False):
                    continue
                if getattr(u, 'line_notify_morning', True) is False:
                    uid_optout = (u.line_user_id or '').strip()
                    if uid_optout != default_uid:
                        recipients.discard(uid_optout)
                    continue
                uid = (u.line_user_id or '').strip()
                if uid:
                    recipients.add(uid)

            if not recipients:
                return False

            # Claim date before external pushes so overlapping workers never double-send
            set_platform_setting('line_last_morning_date', today_str, is_secret=False, commit=True)

            flex_msg = build_morning_briefing_flex()
            sent_any = False
            for rid in recipients:
                r = push_line_messages(rid, [flex_msg], access_token=token)
                if r.get('ok'):
                    sent_any = True

            if not sent_any:
                set_platform_setting('line_last_morning_date', '', is_secret=False, commit=True)
            return sent_any
        except Exception as exc:
            logger.error('Morning LINE briefing scheduler error: %s', exc)
            try:
                db.session.rollback()
            except Exception:
                pass
            return False
