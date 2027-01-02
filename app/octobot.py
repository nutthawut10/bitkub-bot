"""
OctoBot-Style Automation Hub for Stupid Bot.

Features inspired by OctoBot:
1. TradingView Webhook Automation (POST /api/webhook/tradingview/<token>)
2. Multi-Evaluator Signal Matrix (RSI + EMA20/50 + MACD + Bollinger consensus heatmap)
3. One-Click Multi-Bot Strategy Profiles (Index Basket, Dip DCA, AI Scalper, Grid Farmer)
4. Telegram & Discord Alert Notifications
"""

from datetime import datetime, timedelta
import json
import logging
import math
import re
import secrets
import threading
import time
from urllib.parse import urlparse
import requests
from sqlalchemy.exc import IntegrityError
from flask import Blueprint, jsonify, redirect, request, url_for
from flask_login import current_user, login_required

logger = logging.getLogger(__name__)

_DISCORD_WEBHOOK_HOSTS = {'discord.com', 'discordapp.com', 'ptb.discord.com', 'canary.discord.com'}
_DISCORD_WEBHOOK_PATH_RE = re.compile(r'^/api/(?:v\d+/)?webhooks/\d+/[A-Za-z0-9._-]+/?$')
_TELEGRAM_TOKEN_RE = re.compile(r'^\d{5,20}:[A-Za-z0-9_-]{20,100}$')


def _is_valid_discord_webhook_url(url: str) -> bool:
    u = str(url or '').strip()
    if not u:
        return True
    try:
        parsed = urlparse(u)
    except ValueError:
        return False
    return (
        parsed.scheme == 'https'
        and (parsed.hostname or '').lower() in _DISCORD_WEBHOOK_HOSTS
        and parsed.port is None
        and not parsed.username
        and not parsed.password
        and bool(_DISCORD_WEBHOOK_PATH_RE.match(parsed.path or ''))
    )


def _is_valid_telegram_token(token: str) -> bool:
    t = str(token or '').strip()
    return (not t) or bool(_TELEGRAM_TOKEN_RE.match(t))

from app import db
from app.backtest import _bb_last, _ema_last, _rsi_last, fetch_ohlc_candles
from app.bitkub_client import BitkubClient
from app.models import TradeHistory, TradeSettings, User, WebhookLog
from app.trading import (
    MIN_ORDER_THB,
    calculate_macd,
    execute_paper_trade,
    to_order_symbol,
)

bp = Blueprint('octobot', __name__)

MATRIX_DEFAULT_SYMBOLS = ['BTC_THB', 'ETH_THB', 'SOL_THB', 'XRP_THB', 'ADA_THB', 'KUB_THB']

OCTOBOT_PROFILES = [
    {
        'id': 'crypto_index_basket',
        'name_th': 'Crypto Index Basket (กองทุนดัชนี)',
        'name_en': 'Crypto Index Basket',
        'badge': 'LOW RISK • LONG',
        'risk': 'LOW',
        'icon': 'fa-chart-pie',
        'color': '#34C759',
        'desc_th': 'สไตล์ OctoBot Index Trading กระจายความเสี่ยงอัตโนมัติ BTC 45% / ETH 30% / SOL 15% / THB 10%',
        'desc_en': 'Auto-rebalanced crypto index basket: BTC 45% / ETH 30% / SOL 15% / THB 10%.',
        'bots': [
            {
                'symbol': 'BTC_THB', 'strategy_type': 'REBALANCE', 'risk_level': 'LOW', 'timeframe_horizon': 'LONG',
                'budget': 20000.0, 'rebalance_threshold': 5.0, 'target_percent': 45.0,
                'rebalance_basket': json.dumps([
                    {'symbol': 'BTC_THB', 'target_pct': 45.0},
                    {'symbol': 'ETH_THB', 'target_pct': 30.0},
                    {'symbol': 'SOL_THB', 'target_pct': 15.0},
                    {'symbol': 'THB', 'target_pct': 10.0},
                ]),
            }
        ],
    },
    {
        'id': 'dip_analyzer_dca',
        'name_th': 'Dip Analyzer & Smart DCA',
        'name_en': 'Dip Analyzer & Smart DCA',
        'badge': 'LOW RISK • LONG',
        'risk': 'LOW',
        'icon': 'fa-water',
        'color': '#1F5FA8',
        'desc_th': 'จับจังหวะย่อตัวอัตโนมัติ: Smart DCA บน BTC + Value Averaging สะสมเพิ่มเมื่อ ETH ต่ำกว่า EMA50',
        'desc_en': 'Accumulates dips automatically: Smart DCA on BTC + Value Averaging on ETH.',
        'bots': [
            {'symbol': 'BTC_THB', 'strategy_type': 'DCA', 'risk_level': 'LOW', 'timeframe_horizon': 'LONG', 'dca_amount': 500.0, 'dca_interval': 'daily', 'timeframe': '60'},
            {'symbol': 'ETH_THB', 'strategy_type': 'VALUE_AVG', 'risk_level': 'LOW', 'timeframe_horizon': 'LONG', 'dca_amount': 500.0, 'timeframe': '1D', 'period_1': 50, 'buy_threshold': 10.0},
        ],
    },
    {
        'id': 'ai_momentum_scalper',
        'name_th': 'Groq AI + Breakout Scalper',
        'name_en': 'Groq AI + Breakout Scalper',
        'badge': 'HIGH RISK • SHORT',
        'risk': 'HIGH',
        'icon': 'fa-brain',
        'color': '#AF52DE',
        'desc_th': 'ผสาน Groq LLM AI ตัดสินใจบน BTC คู่กับ Bollinger Breakout บน SOL พร้อม SL/TP เข้มงวด',
        'desc_en': 'Combines Groq LLM AI on BTC with Bollinger Breakout on SOL with strict SL/TP.',
        'bots': [
            {'symbol': 'BTC_THB', 'strategy_type': 'LLM_AI', 'risk_level': 'MEDIUM', 'timeframe_horizon': 'SHORT', 'dca_amount': 1500.0, 'timeframe': '60', 'ai_confidence_min': 72.0, 'ai_model': 'openai/gpt-oss-120b', 'stop_loss_pct': 4.0, 'take_profit_pct': 8.0, 'trailing_stop_pct': 2.5},
            {'symbol': 'SOL_THB', 'strategy_type': 'BREAKOUT', 'risk_level': 'HIGH', 'timeframe_horizon': 'SHORT', 'dca_amount': 1000.0, 'timeframe': '15', 'period_1': 20, 'buy_threshold': 2.0, 'stop_loss_pct': 3.0, 'take_profit_pct': 6.0, 'trailing_stop_pct': 2.0},
        ],
    },
    {
        'id': 'sideways_grid_farmer',
        'name_th': 'Sideways Grid Farmer',
        'name_en': 'Sideways Grid Farmer',
        'badge': 'MEDIUM • SWING',
        'risk': 'MEDIUM',
        'icon': 'fa-grip',
        'color': '#FF9500',
        'desc_th': 'เก็บกำไรตลาดไซด์เวย์ด้วย Grid Trading อัตโนมัติ 6 ชั้น บน BTC และ ETH',
        'desc_en': 'Harvests sideways volatility using 6-level Grid Trading on BTC & ETH.',
        'bots': [
            {'symbol': 'BTC_THB', 'strategy_type': 'GRID', 'risk_level': 'MEDIUM', 'timeframe_horizon': 'SHORT', 'budget': 12000.0, 'dca_amount': 2000.0, 'grid_levels': 6, 'stop_loss_pct': 8.0},
            {'symbol': 'ETH_THB', 'strategy_type': 'GRID', 'risk_level': 'MEDIUM', 'timeframe_horizon': 'SHORT', 'budget': 6000.0, 'dca_amount': 1000.0, 'grid_levels': 6, 'stop_loss_pct': 8.0},
        ],
    },
]


def _is_valid_webhook_token(token) -> bool:
    value = str(token or '').strip()
    return value.startswith('tv_') and len(value) >= 20


def ensure_user_webhook_token(user: User) -> str:
    token = str(getattr(user, 'webhook_token', None) or '').strip()
    if _is_valid_webhook_token(token):
        clash = User.query.filter(User.webhook_token == token, User.id != user.id).first()
        if clash is None:
            return token
    for _ in range(6):
        candidate = 'tv_' + secrets.token_hex(16)
        if User.query.filter_by(webhook_token=candidate).first() is None:
            user.webhook_token = candidate
            try:
                db.session.commit()
                return candidate
            except IntegrityError:
                db.session.rollback()
                continue
    raise RuntimeError('Could not allocate a unique webhook token')


def send_user_notification(user: User, message: str) -> dict:
    """Send alert to user's configured Telegram and/or Discord channels."""
    results = {'telegram': None, 'discord': None}
    tg_token = (getattr(user, 'notify_telegram_token', '') or '').strip()
    tg_chat = (getattr(user, 'notify_telegram_chat_id', '') or '').strip()
    dc_url = (getattr(user, 'notify_discord_webhook', '') or '').strip()

    if tg_token and tg_chat and _is_valid_telegram_token(tg_token):
        try:
            r = requests.post(
                f'https://api.telegram.org/bot{tg_token}/sendMessage',
                json={'chat_id': tg_chat, 'text': message},
                timeout=6,
            )
            results['telegram'] = r.ok
        except Exception as exc:
            logger.warning('Telegram alert failed for user_id=%s (%s)', getattr(user, 'id', None), type(exc).__name__)
            results['telegram'] = False

    if dc_url and _is_valid_discord_webhook_url(dc_url):
        try:
            r = requests.post(dc_url, json={'content': message}, timeout=6)
            results['discord'] = r.ok
        except Exception as exc:
            logger.warning('Discord alert failed for user_id=%s (%s)', getattr(user, 'id', None), type(exc).__name__)
            results['discord'] = False
    elif dc_url:
        logger.warning('Blocked invalid/non-Discord webhook URL for user_id=%s', getattr(user, 'id', None))
        results['discord'] = False

    return results


_MATRIX_CACHE_LOCK = threading.Lock()
_MATRIX_CACHE = {'ts': 0.0, 'key': None, 'rows': None}
MATRIX_CACHE_TTL_SEC = 60.0


def compute_evaluator_matrix(symbols=None, client=None, use_cache=True):
    """
    Compute OctoBot-style Multi-Evaluator Signal Matrix across symbols.
    Each evaluator scores in [-1.0 (Strong Bearish/Sell) .. +1.0 (Strong Bullish/Buy)].
    Cached for 60s when using default symbols and default client.
    """
    syms = symbols or MATRIX_DEFAULT_SYMBOLS
    cache_key = tuple(syms)
    if use_cache and client is None:
        now_m = time.monotonic()
        with _MATRIX_CACHE_LOCK:
            if (
                _MATRIX_CACHE['rows'] is not None
                and _MATRIX_CACHE['key'] == cache_key
                and (now_m - _MATRIX_CACHE['ts']) < MATRIX_CACHE_TTL_SEC
            ):
                return list(_MATRIX_CACHE['rows'])

    api = client or BitkubClient('', '')
    rows = []

    for sym in syms:
        norm_sym = to_order_symbol(sym)
        candles = fetch_ohlc_candles(norm_sym, '60', 14, client=api)
        if not candles or len(candles) < 30:
            continue
        closes = [c['c'] for c in candles]
        price = closes[-1]

        # 1. RSI(14) Evaluator
        rsi_val = _rsi_last(closes, 14)
        if rsi_val is None:
            rsi_score = 0.0
        elif rsi_val <= 30:
            rsi_score = 0.9
        elif rsi_val <= 40:
            rsi_score = 0.45
        elif rsi_val >= 70:
            rsi_score = -0.9
        elif rsi_val >= 60:
            rsi_score = -0.4
        else:
            rsi_score = round((50.0 - rsi_val) / 40.0, 2)

        # 2. EMA 20/50 Trend Evaluator
        ema20 = _ema_last(closes, 20)
        ema50 = _ema_last(closes, 50)
        if ema20 and ema50 and ema50 > 0:
            spread = (ema20 - ema50) / ema50 * 100.0
            ema_score = max(-1.0, min(1.0, round(spread / 3.0, 2)))
        else:
            ema_score = 0.0

        # 3. MACD Histogram Evaluator
        macd_res = calculate_macd(closes)
        macd_score = 0.0
        if isinstance(macd_res, tuple) and len(macd_res) >= 2:
            m_line, s_line = macd_res[0], macd_res[1]
            m_last = next((v for v in reversed(m_line) if v is not None), None) if isinstance(m_line, list) else m_line
            s_last = next((v for v in reversed(s_line) if v is not None), None) if isinstance(s_line, list) else s_line
            if m_last is not None and s_last is not None and price > 0:
                last_h = float(m_last) - float(s_last)
                norm_h = (last_h / price) * 500.0
                macd_score = max(-1.0, min(1.0, round(norm_h, 2)))

        # 4. Bollinger Bands Position Evaluator
        up_b, mid_b, low_b = _bb_last(closes, 20, 2.0)
        bb_score = 0.0
        if up_b and low_b and up_b > low_b:
            pos = (price - low_b) / (up_b - low_b)  # 0 at lower band (buy), 1 at upper band (sell)
            bb_score = max(-1.0, min(1.0, round((0.5 - pos) * 1.8, 2)))

        # Weighted consensus score
        consensus = round(0.30 * rsi_score + 0.30 * ema_score + 0.20 * macd_score + 0.20 * bb_score, 2)
        if consensus >= 0.45:
            verdict = 'STRONG BUY'
        elif consensus >= 0.15:
            verdict = 'BUY'
        elif consensus <= -0.45:
            verdict = 'STRONG SELL'
        elif consensus <= -0.15:
            verdict = 'SELL'
        else:
            verdict = 'NEUTRAL'

        rows.append({
            'symbol': norm_sym,
            'base': norm_sym.split('_')[0],
            'price': round(price, 4),
            'rsi_val': round(rsi_val, 1) if rsi_val is not None else None,
            'rsi_score': round(rsi_score, 2),
            'ema_score': round(ema_score, 2),
            'macd_score': round(macd_score, 2),
            'bb_score': round(bb_score, 2),
            'consensus': consensus,
            'verdict': verdict,
        })

    rows.sort(key=lambda r: r['consensus'], reverse=True)
    if use_cache and client is None and rows:
        with _MATRIX_CACHE_LOCK:
            _MATRIX_CACHE['ts'] = time.monotonic()
            _MATRIX_CACHE['key'] = cache_key
            _MATRIX_CACHE['rows'] = list(rows)
    return rows


@bp.route('/octobot')
@login_required
def octobot_hub():
    if getattr(current_user, 'is_admin', False):
        return redirect(url_for('admin.index') + '#line')
    return redirect(url_for('main.settings') + '#alerts')


@bp.route('/api/octobot/matrix', methods=['GET'])
@login_required
def api_octobot_matrix():
    try:
        rows = compute_evaluator_matrix()
        bkk_now = datetime.utcnow() + timedelta(hours=7)
        return jsonify({'ok': True, 'updated_at': bkk_now.strftime('%H:%M:%S'), 'matrix': rows}), 200
    except Exception:
        logger.exception('api_octobot_matrix error')
        return jsonify({'ok': False, 'error': 'ไม่สามารถคำนวณสัญญาณตลาดได้ในขณะนี้'}), 200


@bp.route('/api/octobot/profile/activate', methods=['POST'])
@login_required
def api_octobot_activate_profile():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = {}
    profile_id = str(payload.get('profile_id') or '').strip()
    raw_pm = payload.get('paper_mode', True)
    if isinstance(raw_pm, bool):
        paper_mode = raw_pm
    elif raw_pm is None:
        paper_mode = True
    else:
        paper_mode = str(raw_pm).strip().lower() in ('1', 'true', 'yes', 'on')
    profile = next((p for p in OCTOBOT_PROFILES if p['id'] == profile_id), None)
    if not profile:
        return jsonify({'ok': False, 'error': 'ไม่พบโปรไฟล์ที่เลือก'}), 200

    from app.entitlements import MEMBER_LIMITS, can_create_bot
    from app.wallets import get_default_wallet_for_strategy
    from app.trading import resolve_current_price

    ok_quota, quota_reason = can_create_bot(current_user, is_paper=paper_mode)
    if not ok_quota:
        return jsonify({'ok': False, 'error': quota_reason}), 200
    needed = len(profile.get('bots') or [])
    current_count = TradeSettings.query.filter_by(user_id=current_user.id, paper_mode=paper_mode).count()
    max_allowed = int(MEMBER_LIMITS['max_paper_bots'] if paper_mode else MEMBER_LIMITS['max_live_bots'])
    if current_count + needed > max_allowed:
        mode_label = 'Paper Bot' if paper_mode else 'Live Bot'
        return jsonify({
            'ok': False,
            'error': f'โควตา {mode_label} ไม่พอสำหรับโปรไฟล์นี้ ({current_count}/{max_allowed} ตัว, ต้องการอีก {needed} ตัว)',
        }), 200

    tickers = None
    if any(spec.get('strategy_type') == 'GRID' for spec in profile['bots']):
        try:
            tickers = BitkubClient('', '').get_ticker() or {}
        except Exception:
            tickers = {}

    created = []
    try:
        for spec in profile['bots']:
            w = get_default_wallet_for_strategy(current_user.id, spec['strategy_type'])
            grid_lower = float(spec.get('grid_lower') or 0.0)
            grid_upper = float(spec.get('grid_upper') or 0.0)
            if spec.get('strategy_type') == 'GRID' and (grid_lower <= 0 or grid_upper <= grid_lower):
                live_px = resolve_current_price(None, spec['symbol'], tickers=tickers, fallback=0.0)
                if live_px <= 0:
                    db.session.rollback()
                    return jsonify({'ok': False, 'error': f'ไม่สามารถดึงราคาตลาดปัจจุบันของ {spec["symbol"]} เพื่อตั้งกรอบ Grid ได้'}), 200
                grid_lower = round(live_px * 0.90, 4)
                grid_upper = round(live_px * 1.10, 4)
            s = TradeSettings(
                user_id=current_user.id,
                symbol=spec['symbol'],
                strategy_type=spec['strategy_type'],
                risk_level=spec.get('risk_level', 'MEDIUM'),
                timeframe_horizon=spec.get('timeframe_horizon', 'LONG'),
                dca_amount=spec.get('dca_amount', 500.0),
                dca_interval=spec.get('dca_interval', 'daily'),
                budget=spec.get('budget', 10000.0),
                target_percent=spec.get('target_percent', 50.0),
                rebalance_threshold=spec.get('rebalance_threshold', 5.0),
                rebalance_basket=spec.get('rebalance_basket', ''),
                timeframe=spec.get('timeframe', '60'),
                period_1=spec.get('period_1'),
                buy_threshold=spec.get('buy_threshold'),
                grid_lower=grid_lower,
                grid_upper=grid_upper,
                grid_levels=spec.get('grid_levels', 5),
                stop_loss_pct=spec.get('stop_loss_pct', 0.0),
                take_profit_pct=spec.get('take_profit_pct', 0.0),
                trailing_stop_pct=spec.get('trailing_stop_pct', 0.0),
                ai_confidence_min=spec.get('ai_confidence_min', 70.0),
                ai_model=spec.get('ai_model', 'openai/gpt-oss-120b'),
                wallet_id=w.id if (w and not w.is_locked) else None,
                paper_mode=paper_mode,
                is_active=True,
            )
            db.session.add(s)
            created.append(f"{spec['strategy_type']} ({spec['symbol']})")
        db.session.commit()
        mode_txt = 'โหมดจำลอง (Paper)' if paper_mode else 'โหมดเงินจริง (Live)'
        return jsonify({
            'ok': True,
            'created': created,
            'message': f'เปิดใช้งานโปรไฟล์ "{profile["name_th"]}" ({len(created)} บอท • {mode_txt}) เรียบร้อยแล้ว!',
        }), 200
    except Exception:
        db.session.rollback()
        logger.exception('api_octobot_activate_profile error')
        return jsonify({'ok': False, 'error': 'ไม่สามารถเปิดใช้งานโปรไฟล์ได้ กรุณาลองใหม่'}), 200


def _process_tradingview_signal(user: User, payload: dict):
    if not isinstance(payload, dict):
        payload = {}
    symbol = to_order_symbol(str(payload.get('symbol') or 'BTC_THB').strip().upper())
    action = str(payload.get('action') or '').strip().upper()
    mode = str(payload.get('mode') or 'paper').strip().lower()
    comment = str(payload.get('comment') or 'TradingView Alert').strip()[:140]
    raw_amt = payload.get('amount_thb') if payload.get('amount_thb') is not None else payload.get('amount')
    try:
        amount_thb = 1000.0 if raw_amt is None or str(raw_amt).strip() == '' else float(raw_amt)
    except (TypeError, ValueError):
        amount_thb = 0.0
    if not math.isfinite(amount_thb) or amount_thb <= 0:
        log = WebhookLog(user_id=user.id, symbol=symbol, action=action, mode=mode.upper(), status='REJECTED', detail='Invalid amount_thb', payload_json=json.dumps(payload)[:1000])
        db.session.add(log)
        db.session.commit()
        return {'ok': False, 'error': 'Invalid amount_thb (must be a finite positive number)'}

    if action not in ('BUY', 'SELL'):
        log = WebhookLog(user_id=user.id, symbol=symbol, action=action, mode=mode.upper(), status='REJECTED', detail='Invalid action (use BUY or SELL)', payload_json=json.dumps(payload)[:1000])
        db.session.add(log)
        db.session.commit()
        return {'ok': False, 'error': 'Invalid action (must be BUY or SELL)'}

    tickers = BitkubClient('', '').get_ticker() or {}
    base = symbol.split('_')[0]
    live_price = 0.0
    for k in (symbol, f'THB_{base}', f'{base}_THB'):
        if isinstance(tickers.get(k), dict):
            try:
                px = float(tickers[k].get('last', 0) or 0)
                if math.isfinite(px) and px > 0:
                    live_price = px
                    break
            except (TypeError, ValueError):
                continue

    if live_price <= 0:
        log = WebhookLog(user_id=user.id, symbol=symbol, action=action, mode=mode.upper(), status='ERROR', detail='Cannot fetch live price', payload_json=json.dumps(payload)[:1000])
        db.session.add(log)
        db.session.commit()
        return {'ok': False, 'error': f'Cannot fetch live price for {symbol}'}

    if mode != 'live':
        # Paper Simulation execution
        amt_arg = amount_thb if action == 'BUY' else (amount_thb / live_price)
        res = execute_paper_trade(
            user, symbol, action, amt_arg, live_price,
            strategy_label='[TV-PAPER] Webhook',
            ai_reason=comment,
        )
        status = 'EXECUTED' if res.get('ok') else 'REJECTED'
        detail = f'{action} {symbol} @ ฿{live_price:,.2f} ({comment})' if res.get('ok') else res.get('message', 'Rejected')
        db.session.add(WebhookLog(user_id=user.id, symbol=symbol, action=action, mode='PAPER', status=status, detail=detail[:250], payload_json=json.dumps(payload)[:1000]))
        db.session.commit()
        if res.get('ok'):
            send_user_notification(user, f'🤖 TradingView [PAPER] {action} {symbol} @ ฿{live_price:,.2f} (฿{amount_thb:,.2f}) — {comment}')
        return {'ok': bool(res.get('ok')), 'mode': 'PAPER', 'detail': detail, 'price': live_price}

    # Live Bitkub execution
    if not user.bitkub_api_key or not user.bitkub_api_secret:
        db.session.add(WebhookLog(user_id=user.id, symbol=symbol, action=action, mode='LIVE', status='REJECTED', detail='Missing Bitkub API keys', payload_json=json.dumps(payload)[:1000]))
        db.session.commit()
        return {'ok': False, 'error': 'Bitkub API keys not configured'}

    if amount_thb < MIN_ORDER_THB:
        db.session.add(WebhookLog(user_id=user.id, symbol=symbol, action=action, mode='LIVE', status='REJECTED', detail=f'Below minimum {MIN_ORDER_THB:.0f} THB', payload_json=json.dumps(payload)[:1000]))
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
        return {'ok': False, 'error': 'Minimum order is 10 THB'}

    if action == 'BUY':
        from app.trading import check_daily_circuit_breaker
        cb_ok, cb_reason = check_daily_circuit_breaker(user.id)
        if not cb_ok:
            db.session.add(WebhookLog(user_id=user.id, symbol=symbol, action=action, mode='LIVE', status='REJECTED', detail=cb_reason[:250], payload_json=json.dumps(payload)[:1000]))
            db.session.commit()
            return {'ok': False, 'error': cb_reason}

    client = BitkubClient(user.bitkub_api_key, user.bitkub_api_secret)
    resp = client.place_bid(symbol, amount_thb, 0, 'market') if action == 'BUY' else client.place_ask(symbol, amount_thb / live_price, 0, 'market')
    ok = isinstance(resp, dict) and resp.get('error') == 0
    detail = f'LIVE {action} {symbol} @ ฿{live_price:,.2f}' if ok else f'Bitkub error: {resp}'
    if ok:
        from app.trading import PAPER_FEE_RATE
        res_obj = resp.get('result') if isinstance(resp.get('result'), dict) else {}
        def _pos_float(val, default=0.0):
            try:
                f = float(val if val is not None else default)
                return f if math.isfinite(f) and f >= 0 else default
            except (TypeError, ValueError):
                return default
        fill_fee = _pos_float(res_obj.get('fee'), 0.0)
        fill_rat = _pos_float(res_obj.get('rat'), 0.0)
        fill_rec = _pos_float(res_obj.get('rec'), 0.0)
        fill_amt = _pos_float(res_obj.get('amt'), 0.0)
        eff_price = fill_rat if fill_rat > 0 else live_price
        if action == 'BUY':
            cost_val = fill_amt if fill_amt > 0 else amount_thb
            eff_fee = fill_fee if fill_fee > 0 else round(cost_val * PAPER_FEE_RATE, 4)
            qty_val = fill_rec if fill_rec > 0 else (max(0.0, cost_val - eff_fee) / eff_price if eff_price > 0 else 0.0)
            gross_val = cost_val
            net_val = max(0.0, cost_val - eff_fee)
        else:
            qty_val = fill_amt if fill_amt > 0 else (amount_thb / live_price)
            gross_val = qty_val * eff_price if eff_price > 0 else amount_thb
            eff_fee = fill_fee if fill_fee > 0 else round(gross_val * PAPER_FEE_RATE, 4)
            cost_val = fill_rec if fill_rec > 0 else max(0.0, gross_val - eff_fee)
            net_val = cost_val
        detail = f'LIVE {action} {symbol} @ ฿{eff_price:,.2f}'
        db.session.add(TradeHistory(
            user_id=user.id,
            symbol=symbol,
            side=action,
            price=eff_price,
            amount=qty_val,
            cost=cost_val,
            fee=eff_fee,
            gross_cost=round(gross_val, 4),
            net_cost=round(net_val, 4),
            fee_thb=round(eff_fee, 4),
            is_paper=False,
            strategy_label='TV-Webhook',
            ai_reason=comment,
            timestamp=datetime.utcnow(),
        ))
    db.session.add(WebhookLog(user_id=user.id, symbol=symbol, action=action, mode='LIVE', status='EXECUTED' if ok else 'ERROR', detail=detail[:250], payload_json=json.dumps(payload)[:1000]))
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception('TradingView LIVE commit failed for user_id=%s %s %s', user.id, action, symbol)
    if ok:
        send_user_notification(user, f'⚡ TradingView [LIVE] {action} {symbol} @ ฿{live_price:,.2f} (฿{amount_thb:,.2f}) — {comment}')
    return {'ok': ok, 'mode': 'LIVE', 'detail': detail, 'price': live_price}


@bp.route('/api/webhook/tradingview/<token>', methods=['POST'])
def api_tradingview_webhook(token):
    """External TradingView Alert Webhook endpoint authenticated via user's unique secret token."""
    token = str(token or '').strip()
    if not _is_valid_webhook_token(token):
        return jsonify({'ok': False, 'error': 'Invalid webhook token'}), 401
    user = User.query.filter_by(webhook_token=token).first()
    if not user:
        return jsonify({'ok': False, 'error': 'Invalid webhook token'}), 401
    if not getattr(user, 'can_use_app', getattr(user, 'is_active_account', True)):
        return jsonify({'ok': False, 'error': 'Account is disabled or waiting for approval'}), 403
    from app.auth import check_rate_limit
    if not check_rate_limit('tv_webhook', f'user:{user.id}', limit=30, window_sec=60):
        return jsonify({'ok': False, 'error': 'Webhook rate limit exceeded'}), 429
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({'ok': False, 'error': 'JSON body required'}), 400
    res = _process_tradingview_signal(user, payload)
    return jsonify(res), (200 if res.get('ok') else 400)


@bp.route('/api/octobot/webhook/test', methods=['POST'])
@login_required
def api_octobot_webhook_test():
    from app.auth import check_rate_limit
    if not check_rate_limit('tv_webhook_test', f'user:{current_user.id}', limit=20, window_sec=60):
        return jsonify({'ok': False, 'error': 'Rate limit exceeded'}), 429
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = {}
    payload['mode'] = 'paper'  # Always safe paper test
    payload.setdefault('action', 'BUY')
    payload.setdefault('symbol', 'BTC_THB')
    payload.setdefault('amount_thb', 500)
    payload.setdefault('comment', 'Test TradingView Webhook')
    res = _process_tradingview_signal(current_user, payload)
    return jsonify(res), 200


@bp.route('/api/octobot/webhook/rotate', methods=['POST'])
@login_required
def api_octobot_webhook_rotate():
    current_user.webhook_token = ''
    ensure_user_webhook_token(current_user)
    new_url = f"{request.host_url.rstrip('/')}/api/webhook/tradingview/{current_user.webhook_token}"
    return jsonify({'ok': True, 'webhook_token': current_user.webhook_token, 'webhook_url': new_url}), 200


@bp.route('/api/octobot/notifications/save', methods=['POST'])
@login_required
def api_octobot_notify_save():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = {}
    tg_token = str(payload.get('telegram_token') or '').strip()[:250]
    tg_chat = str(payload.get('telegram_chat_id') or '').strip()[:60]
    dc_url = str(payload.get('discord_webhook') or '').strip()[:500]
    if tg_token and not _is_valid_telegram_token(tg_token):
        return jsonify({'ok': False, 'error': 'รูปแบบ Telegram Bot Token ไม่ถูกต้อง'}), 400
    if dc_url and not _is_valid_discord_webhook_url(dc_url):
        return jsonify({'ok': False, 'error': 'Discord Webhook ต้องเป็น URL https://discord.com/api/webhooks/... เท่านั้น'}), 400
    current_user.notify_telegram_token = tg_token
    current_user.notify_telegram_chat_id = tg_chat
    current_user.notify_discord_webhook = dc_url
    db.session.commit()
    return jsonify({'ok': True, 'message': 'บันทึกการตั้งค่าแจ้งเตือนเรียบร้อยแล้ว'}), 200


@bp.route('/api/octobot/notifications/test', methods=['POST'])
@login_required
def api_octobot_notify_test():
    res = send_user_notification(current_user, '✅ ทดสอบการแจ้งเตือนจาก Stupid Bot สำเร็จ!')
    sent = any(v is True for v in res.values())
    if not sent:
        return jsonify({'ok': False, 'error': 'ยังไม่ได้ตั้งค่า Telegram/Discord หรือ Token ไม่ถูกต้อง', 'results': res}), 200
    return jsonify({'ok': True, 'message': 'ส่งข้อความทดสอบสำเร็จ!', 'results': res}), 200
