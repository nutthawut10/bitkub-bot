"""
3Commas.io-Inspired SmartTrade Terminal Blueprint & 1-Minute Evaluator.

Features:
- Market & Limit entry (Paper Simulation & Live Bitkub)
- Multi-Step Split Take-Profit (TP1 / TP2 / TP3 with configurable % and volume %)
- Move Stop-Loss to Breakeven automatically after TP1 hits
- Trailing Take-Profit tracking highest_price
- Stop-Loss protection & 1-click Close at Market / Cancel Pending
- Strict multi-tenant isolation (every read/write scoped to current_user.id)
"""

from datetime import datetime, timedelta, timezone
import json
import logging
import math

from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user, login_required

from app import db
from app.bitkub_client import BitkubClient
from app.models import SmartTrade, TradeHistory, User
from app.trading import (
    MIN_ORDER_THB,
    check_daily_circuit_breaker,
    execute_paper_trade,
    to_order_symbol,
)

logger = logging.getLogger(__name__)

bp = Blueprint('smart_trade', __name__)
smart_trade_bp = bp

BKK_TZ = timezone(timedelta(hours=7))

DEFAULT_SYMBOLS = [
    'BTC_THB', 'ETH_THB', 'SOL_THB', 'XRP_THB', 'ADA_THB',
    'KUB_THB', 'DOGE_THB', 'BNB_THB', 'DOT_THB', 'AVAX_THB', 'USDT_THB',
]


def _safe_float(val, default=0.0, min_val=None, max_val=None) -> float:
    try:
        if val is None or str(val).strip() == '':
            res = float(default)
        else:
            res = float(str(val).strip())
        if not math.isfinite(res):
            res = float(default)
    except (TypeError, ValueError):
        res = float(default)
    if min_val is not None and res < min_val:
        res = min_val
    if max_val is not None and res > max_val:
        res = max_val
    return res


def _parse_bool(val, default=False) -> bool:
    if isinstance(val, bool):
        return val
    if val is None:
        return default
    return str(val).strip().lower() in ('1', 'true', 'yes', 'on')


def _fmt_bkk(dt) -> str:
    if not dt:
        return ''
    return (dt + timedelta(hours=7)).strftime('%d/%m/%Y %H:%M')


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


def _extract_symbols_and_prices(tickers: dict) -> tuple:
    if not tickers:
        return list(DEFAULT_SYMBOLS), {}
    syms = []
    prices = {}
    for k, v in tickers.items():
        if not isinstance(v, dict) or not str(k).startswith('THB_'):
            continue
        base = str(k)[4:].upper()
        if not base:
            continue
        norm = f'{base}_THB'
        px = _safe_float(v.get('last'), 0.0)
        if px > 0:
            syms.append(norm)
            prices[norm] = px
    if not syms:
        return list(DEFAULT_SYMBOLS), {}
    priority = {s: i for i, s in enumerate(DEFAULT_SYMBOLS)}
    syms.sort(key=lambda s: (priority.get(s, 999), s))
    return syms, prices


def _parse_tp_targets(raw_targets, base_price: float = 0.0) -> tuple:
    """
    Validate and normalize 0–3 split TP targets.
    Returns (ok: bool, targets_or_error).
    """
    if raw_targets is None or raw_targets == '' or raw_targets == []:
        return True, []
    if isinstance(raw_targets, str):
        try:
            raw_targets = json.loads(raw_targets)
        except ValueError:
            return False, 'Invalid tp_targets JSON'
    if not isinstance(raw_targets, list):
        return False, 'tp_targets must be a list'

    cleaned = []
    total_vol = 0.0
    for item in raw_targets[:3]:
        if not isinstance(item, dict):
            continue
        pct = _safe_float(item.get('pct'), 0.0)
        vol = _safe_float(item.get('volume_pct', item.get('vol_pct', 0.0)), 0.0)
        if pct <= 0 or vol <= 0:
            continue
        if pct > 500.0:
            return False, 'TP target % must be <= 500%'
        total_vol += vol
        price = round(base_price * (1.0 + pct / 100.0), 8) if base_price > 0 else _safe_float(item.get('price'), 0.0)
        cleaned.append({
            'pct': round(pct, 2),
            'volume_pct': round(vol, 2),
            'price': price,
            'hit': bool(item.get('hit', False)),
            'hit_at': item.get('hit_at'),
        })

    if total_vol > 100.01:
        return False, f'Total TP volume ({total_vol:.1f}%) cannot exceed 100%'

    cleaned.sort(key=lambda x: x['pct'])
    for idx, t in enumerate(cleaned, start=1):
        t['step'] = idx
    return True, cleaned


def _load_tp_targets(st: SmartTrade) -> list:
    try:
        parsed = json.loads(st.tp_targets_json or '[]')
        return parsed if isinstance(parsed, list) else []
    except Exception:
        return []


def serialize_smart_trade(st: SmartTrade, tickers: dict = None) -> dict:
    tk = tickers if isinstance(tickers, dict) else {}
    current_price = _resolve_price(tk, st.symbol)
    entry_ref = float(st.filled_entry_price or st.entry_price or 0.0)

    tp_targets = _load_tp_targets(st)
    for t in tp_targets:
        if entry_ref > 0 and not t.get('price'):
            t['price'] = round(entry_ref * (1.0 + float(t.get('pct', 0)) / 100.0), 8)

    sl_price = 0.0
    if st.sl_moved_to_be and entry_ref > 0:
        sl_price = round(entry_ref, 8)
    elif (st.sl_pct or 0) > 0 and entry_ref > 0:
        sl_price = round(entry_ref * (1.0 - float(st.sl_pct) / 100.0), 8)

    unrealized_pnl_thb = 0.0
    unrealized_pnl_pct = 0.0
    if st.status == 'ACTIVE' and (st.qty_remaining or 0) > 0 and current_price > 0 and entry_ref > 0:
        unrealized_pnl_thb = round((current_price - entry_ref) * float(st.qty_remaining), 2)
        unrealized_pnl_pct = round(((current_price - entry_ref) / entry_ref) * 100.0, 2)

    return {
        'id': st.id,
        'symbol': st.symbol,
        'is_paper': bool(st.is_paper),
        'status': st.status,
        'entry_type': st.entry_type,
        'entry_price': round(float(st.entry_price or 0.0), 4),
        'filled_entry_price': round(float(st.filled_entry_price or 0.0), 4),
        'current_price': round(current_price, 4),
        'amount_thb': round(float(st.amount_thb or 0.0), 2),
        'qty_total': round(float(st.qty_total or 0.0), 8),
        'qty_remaining': round(float(st.qty_remaining or 0.0), 8),
        'tp_targets': tp_targets,
        'trailing_tp_pct': round(float(st.trailing_tp_pct or 0.0), 2),
        'highest_price': round(float(st.highest_price or 0.0), 4),
        'sl_pct': round(float(st.sl_pct or 0.0), 2),
        'sl_price': sl_price,
        'move_sl_to_breakeven': bool(st.move_sl_to_breakeven),
        'sl_moved_to_be': bool(st.sl_moved_to_be),
        'unrealized_pnl_thb': unrealized_pnl_thb,
        'unrealized_pnl_pct': unrealized_pnl_pct,
        'realized_pnl_thb': round(float(st.realized_pnl_thb or 0.0), 2),
        'note': st.note or '',
        'created_at': _fmt_bkk(st.created_at),
        'closed_at': _fmt_bkk(st.closed_at),
    }


def _execute_smart_buy(user: User, symbol: str, amount_thb: float, live_price: float, is_paper: bool, label: str = 'SmartTrade') -> tuple:
    """
    Execute a Market BUY for SmartTrade (paper or live).
    Returns (ok: bool, fill_price: float, fill_qty: float, error_msg: str).
    """
    norm_sym = to_order_symbol(symbol)
    if is_paper:
        res = execute_paper_trade(
            user, norm_sym, 'BUY', amount_thb, live_price,
            strategy_label=f'[PAPER] {label}',
        )
        if not res.get('ok'):
            return False, 0.0, 0.0, res.get('message') or 'Insufficient paper balance'
        qty = float(res.get('amount', 0.0) or 0.0)
        return True, live_price, qty, ''

    # Live Bitkub order
    if not user.bitkub_api_key or not user.bitkub_api_secret:
        return False, 0.0, 0.0, 'กรุณาตั้งค่า Bitkub API Key ในหน้าตั้งค่าก่อนเทรดเงินจริง'
    cb_ok, cb_reason = check_daily_circuit_breaker(user.id)
    if not cb_ok:
        return False, 0.0, 0.0, cb_reason

    client = BitkubClient(user.bitkub_api_key, user.bitkub_api_secret)
    resp = client.place_bid(norm_sym, amount_thb, 0, 'market')
    if not isinstance(resp, dict) or resp.get('error') != 0:
        return False, 0.0, 0.0, f'Bitkub order failed: {resp}'

    res_obj = resp.get('result') if isinstance(resp.get('result'), dict) else {}
    fill_fee = _safe_float(res_obj.get('fee'), 0.0)
    fill_rec = _safe_float(res_obj.get('rec'), 0.0)
    fill_amt = _safe_float(res_obj.get('amt'), amount_thb)
    fill_rat = _safe_float(res_obj.get('rat'), 0.0)

    qty = fill_rec if fill_rec > 0 else (max(0.0, fill_amt - fill_fee) / live_price)
    fill_px = fill_rat if fill_rat > 0 else (fill_amt / qty if qty > 0 else live_price)

    db.session.add(TradeHistory(
        user_id=user.id,
        symbol=norm_sym,
        side='BUY',
        price=fill_px,
        amount=qty,
        cost=fill_amt,
        fee=fill_fee,
        strategy_label=label[:64],
        is_paper=False,
        timestamp=datetime.utcnow(),
    ))
    try:
        from app.line_bot import notify_trade_execution
        notify_trade_execution(user.id, norm_sym, 'BUY', fill_px, qty, fill_amt, False, label)
    except Exception:
        pass
    return True, fill_px, qty, ''


def _execute_smart_sell(st: SmartTrade, user: User, sell_qty: float, live_price: float, reason_label: str) -> tuple:
    """
    Execute a Market SELL for SmartTrade partial TP, SL, Trailing TP, or Manual Close.
    Returns (ok: bool, sold_qty: float, realized_delta_thb: float, error_msg: str).
    """
    qty = min(float(sell_qty or 0.0), float(st.qty_remaining or 0.0))
    if qty <= 1e-10 or live_price <= 0:
        return False, 0.0, 0.0, 'Nothing remaining to sell'

    norm_sym = to_order_symbol(st.symbol)
    entry_px = float(st.filled_entry_price or st.entry_price or live_price)
    label = f'SmartTrade {reason_label}'

    if st.is_paper:
        res = execute_paper_trade(
            user, norm_sym, 'SELL', qty, live_price,
            strategy_label=f'[PAPER] {label}'[:64],
        )
        if not res.get('ok'):
            return False, 0.0, 0.0, res.get('message') or 'Insufficient paper balance'
        fill_px = live_price
        fee_thb = qty * live_price * 0.0025
    else:
        if not user.bitkub_api_key or not user.bitkub_api_secret:
            return False, 0.0, 0.0, 'Missing Bitkub API keys'
        client = BitkubClient(user.bitkub_api_key, user.bitkub_api_secret)
        resp = client.place_ask(norm_sym, qty, 0, 'market')
        if not isinstance(resp, dict) or resp.get('error') != 0:
            return False, 0.0, 0.0, f'Bitkub sell failed: {resp}'
        res_obj = resp.get('result') if isinstance(resp.get('result'), dict) else {}
        fee_thb = _safe_float(res_obj.get('fee'), 0.0)
        fill_amt = _safe_float(res_obj.get('amt'), qty)
        fill_rec = _safe_float(res_obj.get('rec'), qty * live_price)
        fill_rat = _safe_float(res_obj.get('rat'), 0.0)
        exec_qty = fill_amt if fill_amt > 0 else qty
        fill_px = fill_rat if fill_rat > 0 else (fill_rec / exec_qty if exec_qty > 0 else live_price)
        qty = min(exec_qty, float(st.qty_remaining or exec_qty))
        db.session.add(TradeHistory(
            user_id=user.id,
            symbol=norm_sym,
            side='SELL',
            price=fill_px,
            amount=exec_qty,
            cost=fill_rec,
            fee=fee_thb,
            strategy_label=label[:64],
            is_paper=False,
            timestamp=datetime.utcnow(),
        ))

    realized_delta = ((fill_px - entry_px) * qty) - fee_thb
    st.qty_remaining = max(0.0, round(float(st.qty_remaining or 0.0) - qty, 8))
    st.realized_pnl_thb = round(float(st.realized_pnl_thb or 0.0) + realized_delta, 2)

    try:
        from app.line_bot import notify_trade_execution
        notify_trade_execution(user.id, norm_sym, 'SELL', fill_px, qty, qty * fill_px, bool(st.is_paper), label)
    except Exception:
        pass
    return True, qty, realized_delta, ''


# ==========================================
# PAGE ROUTE
# ==========================================

@bp.route('/smart-trade')
@login_required
def smart_trade_page():
    tickers = _safe_tickers()
    available_symbols, symbol_prices = _extract_symbols_and_prices(tickers)

    open_rows = (
        SmartTrade.query.filter_by(user_id=current_user.id)
        .filter(SmartTrade.status.in_(['ACTIVE', 'PENDING']))
        .order_by(SmartTrade.created_at.desc())
        .all()
    )
    hist_rows = (
        SmartTrade.query.filter_by(user_id=current_user.id)
        .filter(SmartTrade.status.in_(['CLOSED', 'CANCELLED']))
        .order_by(SmartTrade.created_at.desc())
        .limit(25)
        .all()
    )
    active_trades = [serialize_smart_trade(r, tickers) for r in open_rows]
    history_trades = [serialize_smart_trade(r, tickers) for r in hist_rows]

    live_thb = None
    if current_user.bitkub_api_key and current_user.bitkub_api_secret:
        try:
            bal = BitkubClient(current_user.bitkub_api_key, current_user.bitkub_api_secret).get_balances()
            if isinstance(bal, dict) and bal.get('error') == 0:
                thb = (bal.get('result') or {}).get('THB') or {}
                live_thb = float(thb.get('available', 0) or 0)
        except Exception:
            pass

    return render_template(
        'smart_trade.html',
        available_symbols=available_symbols,
        symbol_prices=symbol_prices,
        active_trades=active_trades,
        history_trades=history_trades,
        paper_thb=round(float(current_user.paper_thb or 0.0), 2),
        live_thb=live_thb,
        has_api_keys=bool(current_user.bitkub_api_key and current_user.bitkub_api_secret),
    )


# ==========================================
# AJAX JSON APIs (CSRF-PROTECTED, TENANT-ISOLATED)
# ==========================================

@bp.route('/api/smart-trade/create', methods=['POST'])
@login_required
def api_create_smart_trade():
    data = request.get_json(silent=True) if request.is_json else request.form.to_dict()
    if not isinstance(data, dict):
        data = {}

    symbol = to_order_symbol(str(data.get('symbol') or 'BTC_THB').strip().upper())
    if not symbol or '_' not in symbol:
        return jsonify({'ok': False, 'error': 'Invalid symbol'}), 400

    amount_thb = _safe_float(data.get('amount_thb'), 0.0, min_val=0.0)
    if amount_thb < MIN_ORDER_THB:
        return jsonify({'ok': False, 'error': f'Amount must be at least {MIN_ORDER_THB:.0f} THB'}), 400

    entry_type = str(data.get('entry_type') or 'MARKET').strip().upper()
    if entry_type not in ('MARKET', 'LIMIT'):
        return jsonify({'ok': False, 'error': 'entry_type must be MARKET or LIMIT'}), 400

    entry_price = _safe_float(data.get('entry_price'), 0.0, min_val=0.0)
    if entry_type == 'LIMIT' and entry_price <= 0:
        return jsonify({'ok': False, 'error': 'Limit entry_price must be > 0'}), 400

    is_paper = _parse_bool(data.get('is_paper'), default=True)
    trailing_tp_pct = _safe_float(data.get('trailing_tp_pct'), 0.0, min_val=0.0, max_val=50.0)
    sl_pct = _safe_float(data.get('sl_pct'), 0.0, min_val=0.0, max_val=80.0)
    move_sl_to_be = _parse_bool(data.get('move_sl_to_breakeven'), default=False)
    note = str(data.get('note') or '').strip()[:200]

    tickers = _safe_tickers()
    live_price = _resolve_price(tickers, symbol)

    if entry_type == 'MARKET' and live_price <= 0:
        return jsonify({'ok': False, 'error': f'Cannot fetch live price for {symbol}'}), 400

    ref_price = live_price if entry_type == 'MARKET' else entry_price
    ok_tp, tp_or_err = _parse_tp_targets(data.get('tp_targets'), base_price=ref_price)
    if not ok_tp:
        return jsonify({'ok': False, 'error': tp_or_err}), 400

    from app.entitlements import can_create_smart_trade
    ok_quota, quota_reason = can_create_smart_trade(current_user)
    if not ok_quota:
        return jsonify({'ok': False, 'error': quota_reason}), 403

    if not is_paper:
        if not current_user.bitkub_api_key or not current_user.bitkub_api_secret:
            return jsonify({'ok': False, 'error': 'กรุณาตั้งค่า Bitkub API Key ก่อนเทรดเงินจริง'}), 400

    if entry_type == 'MARKET':
        ok_buy, fill_px, fill_qty, err = _execute_smart_buy(
            current_user, symbol, amount_thb, live_price, is_paper=is_paper, label='SmartTrade Entry'
        )
        if not ok_buy:
            return jsonify({'ok': False, 'error': err}), 400

        # Recompute exact TP target prices from actual fill price
        _, tp_or_err = _parse_tp_targets(tp_or_err, base_price=fill_px)
        st = SmartTrade(
            user_id=current_user.id,
            symbol=symbol,
            is_paper=is_paper,
            status='ACTIVE',
            entry_type='MARKET',
            entry_price=fill_px,
            filled_entry_price=fill_px,
            amount_thb=amount_thb,
            qty_total=fill_qty,
            qty_remaining=fill_qty,
            tp_targets_json=json.dumps(tp_or_err),
            trailing_tp_pct=trailing_tp_pct,
            highest_price=fill_px,
            sl_pct=sl_pct,
            move_sl_to_breakeven=move_sl_to_be,
            sl_moved_to_be=False,
            realized_pnl_thb=0.0,
            note=note,
            created_at=datetime.utcnow(),
        )
    else:
        st = SmartTrade(
            user_id=current_user.id,
            symbol=symbol,
            is_paper=is_paper,
            status='PENDING',
            entry_type='LIMIT',
            entry_price=entry_price,
            filled_entry_price=0.0,
            amount_thb=amount_thb,
            qty_total=0.0,
            qty_remaining=0.0,
            tp_targets_json=json.dumps(tp_or_err),
            trailing_tp_pct=trailing_tp_pct,
            highest_price=0.0,
            sl_pct=sl_pct,
            move_sl_to_breakeven=move_sl_to_be,
            sl_moved_to_be=False,
            realized_pnl_thb=0.0,
            note=note,
            created_at=datetime.utcnow(),
        )

    try:
        db.session.add(st)
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception('api_create_smart_trade commit failed for user_id=%s', current_user.id)
        return jsonify({'ok': False, 'error': 'ไม่สามารถบันทึก SmartTrade ได้ กรุณาลองใหม่'}), 500
    return jsonify({
        'ok': True,
        'smart_trade': serialize_smart_trade(st, tickers),
        'paper_thb': round(float(current_user.paper_thb or 0.0), 2),
    }), 201


@bp.route('/api/smart-trade/list', methods=['GET'])
@login_required
def api_list_smart_trades():
    tickers = _safe_tickers()
    open_rows = (
        SmartTrade.query.filter_by(user_id=current_user.id)
        .filter(SmartTrade.status.in_(['ACTIVE', 'PENDING']))
        .order_by(SmartTrade.created_at.desc())
        .all()
    )
    hist_rows = (
        SmartTrade.query.filter_by(user_id=current_user.id)
        .filter(SmartTrade.status.in_(['CLOSED', 'CANCELLED']))
        .order_by(SmartTrade.created_at.desc())
        .limit(30)
        .all()
    )
    active = []
    history = []
    unrealized_sum = 0.0
    realized_sum = 0.0
    pending_count = 0

    for r in open_rows:
        item = serialize_smart_trade(r, tickers)
        realized_sum += item['realized_pnl_thb']
        active.append(item)
        if r.status == 'ACTIVE':
            unrealized_sum += item['unrealized_pnl_thb']
        else:
            pending_count += 1
    for r in hist_rows:
        item = serialize_smart_trade(r, tickers)
        realized_sum += item['realized_pnl_thb']
        history.append(item)

    return jsonify({
        'ok': True,
        'active': active,
        'history': history,
        'summary': {
            'active_count': sum(1 for a in active if a['status'] == 'ACTIVE'),
            'pending_count': pending_count,
            'unrealized_pnl_thb': round(unrealized_sum, 2),
            'realized_pnl_thb': round(realized_sum, 2),
            'paper_thb': round(float(current_user.paper_thb or 0.0), 2),
        },
    }), 200


@bp.route('/api/smart-trade/<int:st_id>/close', methods=['POST'])
@login_required
def api_close_smart_trade(st_id):
    st = SmartTrade.query.filter_by(id=st_id, user_id=current_user.id).with_for_update().first()
    if st is None:
        return jsonify({'ok': False, 'error': 'SmartTrade not found'}), 404
    if st.status != 'ACTIVE':
        return jsonify({'ok': False, 'error': f'Cannot close SmartTrade in status {st.status}'}), 400

    tickers = _safe_tickers()
    live_price = _resolve_price(tickers, st.symbol)
    if live_price <= 0:
        return jsonify({'ok': False, 'error': f'Cannot fetch live price for {st.symbol}'}), 400

    ok_sell, _, _, err = _execute_smart_sell(st, current_user, st.qty_remaining, live_price, 'Manual Close')
    if not ok_sell:
        return jsonify({'ok': False, 'error': err}), 400

    st.status = 'CLOSED'
    st.qty_remaining = 0.0
    st.closed_at = datetime.utcnow()
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception('api_close_smart_trade commit failed for st_id=%s', st_id)
        return jsonify({'ok': False, 'error': 'ไม่สามารถปิด SmartTrade ได้ กรุณาลองใหม่'}), 500
    return jsonify({
        'ok': True,
        'smart_trade': serialize_smart_trade(st, tickers),
        'paper_thb': round(float(current_user.paper_thb or 0.0), 2),
    }), 200


@bp.route('/api/smart-trade/<int:st_id>/cancel', methods=['POST'])
@login_required
def api_cancel_smart_trade(st_id):
    st = SmartTrade.query.filter_by(id=st_id, user_id=current_user.id).with_for_update().first()
    if st is None:
        return jsonify({'ok': False, 'error': 'SmartTrade not found'}), 404
    if st.status != 'PENDING':
        return jsonify({'ok': False, 'error': 'Only PENDING Limit SmartTrades can be cancelled'}), 400

    st.status = 'CANCELLED'
    st.closed_at = datetime.utcnow()
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        return jsonify({'ok': False, 'error': 'ไม่สามารถยกเลิก SmartTrade ได้ กรุณาลองใหม่'}), 500
    return jsonify({'ok': True, 'smart_trade': serialize_smart_trade(st, {})}), 200


# ==========================================
# 1-MINUTE SCHEDULER EVALUATOR
# ==========================================

def evaluate_smart_trades_cycle(app, tickers: dict = None) -> dict:
    """
    Evaluate all PENDING and ACTIVE SmartTrades against live Bitkub prices:
    - Fill PENDING limit entries when price <= entry_price
    - Trigger Stop-Loss (or Breakeven SL) when price <= sl_trigger
    - Trigger Multi-Step TP1 / TP2 / TP3 partial sells & move SL to breakeven after TP1
    - Track highest_price & trigger Trailing Take-Profit on pullback
    """
    stats = {'filled_limits': 0, 'tp_hits': 0, 'sl_hits': 0, 'trailing_hits': 0}
    with app.app_context():
        try:
            open_ids = [
                row[0]
                for row in db.session.query(SmartTrade.id)
                .filter(SmartTrade.status.in_(['PENDING', 'ACTIVE']))
                .order_by(SmartTrade.id.asc())
                .all()
            ]
            if not open_ids:
                return stats

            tk = tickers if isinstance(tickers, dict) else _safe_tickers()
            if not tk:
                return stats

            now_utc = datetime.utcnow()
            for st_id in open_ids:
                st = None
                try:
                    st = SmartTrade.query.filter_by(id=st_id).with_for_update().first()
                    if st is None or st.status not in ('PENDING', 'ACTIVE'):
                        db.session.rollback()
                        continue
                    live_price = _resolve_price(tk, st.symbol)
                    if live_price <= 0:
                        db.session.rollback()
                        continue
                    user = db.session.get(User, st.user_id)
                    if user is None or not getattr(user, 'can_use_app', getattr(user, 'is_active_account', True)):
                        db.session.rollback()
                        continue

                    # 1. PENDING Limit Entry Fill
                    if st.status == 'PENDING':
                        if st.entry_price > 0 and live_price <= st.entry_price:
                            ok_buy, fill_px, fill_qty, err = _execute_smart_buy(
                                user, st.symbol, st.amount_thb, live_price, is_paper=bool(st.is_paper), label='SmartTrade Limit'
                            )
                            if ok_buy:
                                st.status = 'ACTIVE'
                                st.filled_entry_price = fill_px
                                st.qty_total = fill_qty
                                st.qty_remaining = fill_qty
                                st.highest_price = fill_px
                                _, targets = _parse_tp_targets(_load_tp_targets(st), base_price=fill_px)
                                st.tp_targets_json = json.dumps(targets)
                                db.session.commit()
                                stats['filled_limits'] += 1
                            else:
                                logger.debug('SmartTrade #%s limit fill skipped: %s', st.id, err)
                        continue

                    # 2. ACTIVE SmartTrade Management
                    entry_px = float(st.filled_entry_price or st.entry_price or 0.0)
                    if entry_px <= 0 or (st.qty_remaining or 0.0) <= 1e-10:
                        st.status = 'CLOSED'
                        st.closed_at = now_utc
                        db.session.commit()
                        continue

                    if live_price > float(st.highest_price or 0.0):
                        st.highest_price = live_price

                    # 2a. Stop-Loss / Breakeven SL check
                    sl_trigger = 0.0
                    if st.sl_moved_to_be:
                        sl_trigger = entry_px
                    elif float(st.sl_pct or 0.0) > 0:
                        sl_trigger = entry_px * (1.0 - float(st.sl_pct) / 100.0)

                    if sl_trigger > 0 and live_price <= sl_trigger:
                        reason = 'Breakeven SL' if st.sl_moved_to_be else 'Stop-Loss'
                        ok_s, _, _, _ = _execute_smart_sell(st, user, st.qty_remaining, live_price, reason)
                        if ok_s:
                            st.status = 'CLOSED'
                            st.qty_remaining = 0.0
                            st.closed_at = now_utc
                            db.session.commit()
                            stats['sl_hits'] += 1
                        continue

                    # 2b. Multi-Step Split TP1 / TP2 / TP3 check (commit immediately per filled order)
                    targets = _load_tp_targets(st)
                    for idx, tgt in enumerate(targets):
                        if tgt.get('hit'):
                            continue
                        t_pct = float(tgt.get('pct', 0.0) or 0.0)
                        t_price = float(tgt.get('price', 0.0) or 0.0) or (entry_px * (1.0 + t_pct / 100.0))
                        if t_price > 0 and live_price >= t_price and st.qty_remaining > 1e-10:
                            vol_pct = float(tgt.get('volume_pct', 0.0) or 0.0)
                            sell_qty = float(st.qty_total or 0.0) * (vol_pct / 100.0)
                            # If remaining after this step is tiny dust, sell all remaining
                            if (st.qty_remaining - sell_qty) * live_price < 1.0:
                                sell_qty = st.qty_remaining
                            ok_s, _, _, _ = _execute_smart_sell(st, user, sell_qty, live_price, f'TP{idx + 1}')
                            if ok_s:
                                tgt['hit'] = True
                                tgt['hit_at'] = now_utc.isoformat()
                                if idx == 0 and st.move_sl_to_breakeven:
                                    st.sl_moved_to_be = True
                                st.tp_targets_json = json.dumps(targets)
                                if st.qty_remaining <= 1e-8 or (st.qty_remaining * live_price) < 1.0:
                                    st.status = 'CLOSED'
                                    st.qty_remaining = 0.0
                                    st.closed_at = now_utc
                                db.session.commit()
                                stats['tp_hits'] += 1
                                if st.status == 'CLOSED':
                                    break

                    if st.status != 'ACTIVE':
                        continue

                    # 2c. Trailing Take-Profit check (if still ACTIVE & in profit)
                    trail_pct = float(st.trailing_tp_pct or 0.0)
                    if trail_pct > 0 and st.status == 'ACTIVE' and st.qty_remaining > 1e-10:
                        peak = float(st.highest_price or 0.0)
                        if peak > entry_px and live_price <= peak * (1.0 - trail_pct / 100.0):
                            ok_s, _, _, _ = _execute_smart_sell(st, user, st.qty_remaining, live_price, 'Trailing TP')
                            if ok_s:
                                st.status = 'CLOSED'
                                st.qty_remaining = 0.0
                                st.closed_at = now_utc
                                stats['trailing_hits'] += 1

                    db.session.commit()
                except Exception as exc:
                    logger.error('SmartTrade #%s evaluation error: %s', getattr(st, 'id', None), exc)
                    try:
                        db.session.rollback()
                    except Exception:
                        pass
        except Exception as exc:
            logger.error('evaluate_smart_trades_cycle error: %s', exc)
            try:
                db.session.rollback()
            except Exception:
                pass
    return stats
