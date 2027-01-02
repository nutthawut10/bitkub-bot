"""
Full-Featured Paper Trading Simulation Studio (Real Bitkub Prices + Virtual Money).

Provides:
- Sub-portfolios / Vaults inside Simulation (MAIN, TRADING, SAVINGS, RESERVE, Custom)
- Market & Limit BUY/SELL orders with realistic 0.25% Bitkub fee & auto-fill on live price ticks
- Weighted average entry cost & live Unrealized PnL per coin
- Live equity curve history
- 100% AJAX/Fetch JSON APIs (zero full-page reloads)
"""

from datetime import datetime, timedelta
import json
import math
import secrets
import time
from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user, login_required

from app import db
from app.bitkub_client import BitkubClient
from app.models import TradeHistory, TradeSettings, User
from app.trading import MIN_ORDER_THB, to_order_symbol

bp = Blueprint('simulation', __name__)

SIM_FEE_RATE = 0.0025  # 0.25% Bitkub spot fee


def _default_sim_vaults(total_thb=100000.0):
    t = max(0.0, round(float(total_thb or 100000.0), 2))
    main_v = round(t * 0.60, 2)
    trad_v = round(t * 0.25, 2)
    save_v = round(t - main_v - trad_v, 2)
    return [
        {'id': 'MAIN', 'name': 'พอร์ตหลัก (Main)', 'type': 'MAIN', 'balance_thb': main_v, 'color': '#1F5FA8', 'icon': 'fa-building-columns', 'locked': False},
        {'id': 'TRADING', 'name': 'พอร์ตเทรด (Trading)', 'type': 'TRADING', 'balance_thb': trad_v, 'color': '#FF9500', 'icon': 'fa-bolt', 'locked': False},
        {'id': 'SAVINGS', 'name': 'พอร์ตเก็บออม (Savings)', 'type': 'SAVINGS', 'balance_thb': save_v, 'color': '#34C759', 'icon': 'fa-piggy-bank', 'locked': False},
        {'id': 'RESERVE', 'name': 'พอร์ตล็อกกำไร (Reserve)', 'type': 'RESERVE', 'balance_thb': 0.0, 'color': '#5856D6', 'icon': 'fa-vault', 'locked': True},
    ]


def _load_holdings(user: User) -> dict:
    try:
        raw = json.loads(user.paper_holdings_json or '{}')
        if isinstance(raw, dict):
            out = {}
            for k, v in raw.items():
                try:
                    fv = float(v or 0)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(fv) and fv > 1e-12:
                    out[str(k).upper()] = fv
            return out
    except Exception:
        pass
    return {}


def _save_holdings(user: User, holdings: dict):
    clean = {}
    for k, v in (holdings or {}).items():
        try:
            fv = float(v or 0)
        except (TypeError, ValueError):
            continue
        if math.isfinite(fv) and fv > 1e-10:
            clean[str(k).upper()] = round(fv, 8)
    user.paper_holdings_json = json.dumps(clean)


def _reserved_sell_qty_map(open_orders) -> dict:
    res = {}
    for o in (open_orders or []):
        if isinstance(o, dict) and o.get('side') == 'SELL':
            b = str(o.get('symbol') or '').split('_')[0].upper()
            try:
                rq = float(o.get('reserved_qty', 0) or 0)
            except (TypeError, ValueError):
                rq = 0.0
            if b and math.isfinite(rq) and rq > 0:
                res[b] = res.get(b, 0.0) + rq
    return res


def _load_sim_state(user: User) -> dict:
    raw = {}
    try:
        parsed = json.loads(getattr(user, 'paper_state_json', '') or '{}')
        if isinstance(parsed, dict):
            raw = parsed
    except Exception:
        raw = {}

    paper_thb = float(user.paper_thb if user.paper_thb is not None else 100000.0)
    vaults = raw.get('vaults')
    if not isinstance(vaults, list) or not vaults:
        vaults = _default_sim_vaults(paper_thb)
    else:
        # Keep vault sum reconciled with user.paper_thb if external paper bots changed paper_thb
        v_sum = round(sum(float(v.get('balance_thb', 0) or 0) for v in vaults), 2)
        diff = round(paper_thb - v_sum, 2)
        if diff >= 0.05:
            target = next((v for v in vaults if v.get('id') == 'TRADING' and not v.get('locked')), vaults[0])
            target['balance_thb'] = round(float(target.get('balance_thb', 0) or 0) + diff, 2)
        elif diff <= -0.05:
            # Cascade negative deduction across unlocked vaults so sum(vaults) never exceeds paper_thb
            remaining_deduct = abs(diff)
            priority_ids = ['TRADING', 'MAIN', 'SAVINGS']
            ordered = [v for pid in priority_ids for v in vaults if v.get('id') == pid and not v.get('locked')]
            ordered += [v for v in vaults if v not in ordered and not v.get('locked')]
            # Continue into locked vaults if unlocked vaults cannot cover external paper spend
            ordered += [v for v in vaults if v not in ordered]
            for v in ordered:
                if remaining_deduct <= 1e-6:
                    break
                cur = float(v.get('balance_thb', 0) or 0)
                take = min(cur, remaining_deduct)
                v['balance_thb'] = round(max(0.0, cur - take), 2)
                remaining_deduct = round(max(0.0, remaining_deduct - take), 2)

    state = {
        'initial_capital': float(raw.get('initial_capital') or 100000.0),
        'vaults': vaults,
        'avg_costs': raw.get('avg_costs') if isinstance(raw.get('avg_costs'), dict) else {},
        'open_orders': raw.get('open_orders') if isinstance(raw.get('open_orders'), list) else [],
        'transfers': raw.get('transfers') if isinstance(raw.get('transfers'), list) else [],
        'equity_history': raw.get('equity_history') if isinstance(raw.get('equity_history'), list) else [],
    }
    return state


def _save_sim_state(user: User, state: dict):
    # Always sync user.paper_thb to exact sum of vault balances
    total_thb = round(sum(float(v.get('balance_thb', 0) or 0) for v in state['vaults']), 2)
    user.paper_thb = total_thb
    state['transfers'] = state['transfers'][:40]
    state['equity_history'] = state['equity_history'][-60:]
    user.paper_state_json = json.dumps(state)


def _resolve_price(tickers: dict, symbol: str) -> float:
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


def process_open_sim_orders(user: User, state: dict, holdings: dict, tickers: dict):
    """Check open Limit BUY/SELL orders against live Bitkub prices and auto-fill triggered orders."""
    if not state['open_orders'] or not isinstance(tickers, dict):
        return []

    filled_msgs = []
    remaining = []
    changed = False

    for order in state['open_orders']:
        sym = order.get('symbol', 'BTC_THB')
        base = sym.split('_')[0]
        side = order.get('side', 'BUY')
        limit_price = float(order.get('limit_price', 0) or 0)
        live_p = _resolve_price(tickers, sym)

        triggered = False
        if live_p > 0 and limit_price > 0:
            if side == 'BUY' and live_p <= limit_price:
                triggered = True
            elif side == 'SELL' and live_p >= limit_price:
                triggered = True

        if not triggered:
            remaining.append(order)
            continue

        changed = True
        fill_price = live_p
        vault_id = order.get('vault_id', 'TRADING')
        vault = next((v for v in state['vaults'] if v['id'] == vault_id), state['vaults'][0])

        if side == 'BUY':
            reserved_thb = float(order.get('reserved_thb', 0) or 0)
            fee = reserved_thb * SIM_FEE_RATE
            coin_qty = (reserved_thb - fee) / fill_price if fill_price > 0 else 0.0
            res_map = _reserved_sell_qty_map(remaining + [o for o in state['open_orders'] if o is not order])
            old_total = holdings.get(base, 0.0) + res_map.get(base, 0.0)
            old_avg = float(state['avg_costs'].get(base, 0.0) or 0.0)
            if old_total + coin_qty > 0:
                state['avg_costs'][base] = round((old_total * old_avg + reserved_thb) / (old_total + coin_qty), 8)
            holdings[base] = holdings.get(base, 0.0) + coin_qty
            db.session.add(TradeHistory(
                user_id=user.id,
                symbol=sym,
                side='BUY',
                price=fill_price,
                amount=coin_qty,
                cost=reserved_thb,
                fee=round(fee, 4),
                strategy_label='[SIM] Limit',
                is_paper=True,
                ai_reason=f'Limit BUY filled @ ฿{fill_price:,.2f} (target ≤ ฿{limit_price:,.2f})',
                timestamp=datetime.utcnow(),
            ))
            filled_msgs.append(f'Limit BUY {base} แมตช์แล้ว @ ฿{fill_price:,.2f}')
        else:
            reserved_qty = float(order.get('reserved_qty', 0) or 0)
            gross_thb = reserved_qty * fill_price
            fee = gross_thb * SIM_FEE_RATE
            net_thb = gross_thb - fee
            vault['balance_thb'] = round(float(vault.get('balance_thb', 0)) + net_thb, 2)
            # Clear avg_cost only when both available and other open sell orders reach zero
            other_res = _reserved_sell_qty_map(remaining)
            if holdings.get(base, 0.0) + other_res.get(base, 0.0) <= 1e-10:
                state['avg_costs'].pop(base, None)
            db.session.add(TradeHistory(
                user_id=user.id,
                symbol=sym,
                side='SELL',
                price=fill_price,
                amount=reserved_qty,
                cost=round(net_thb, 2),
                fee=round(fee, 4),
                strategy_label='[SIM] Limit',
                is_paper=True,
                ai_reason=f'Limit SELL filled @ ฿{fill_price:,.2f} (target ≥ ฿{limit_price:,.2f})',
                timestamp=datetime.utcnow(),
            ))
            filled_msgs.append(f'Limit SELL {base} แมตช์แล้ว @ ฿{fill_price:,.2f}')

    if changed:
        state['open_orders'] = remaining
        _save_holdings(user, holdings)
        _save_sim_state(user, state)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            return []

    return filled_msgs


def process_all_open_sim_orders(app):
    """Background 1-minute sweep: fill triggered Simulation Studio limit orders for all users."""
    filled_total = 0
    with app.app_context():
        try:
            candidates = (
                User.query
                .filter(User.paper_state_json.isnot(None))
                .filter(User.paper_state_json.contains('"open_orders"'))
                .all()
            )
            users_with_orders = []
            for u in candidates:
                try:
                    raw = json.loads(u.paper_state_json or '{}')
                    if isinstance(raw, dict) and raw.get('open_orders'):
                        users_with_orders.append(u)
                except Exception:
                    continue
            if not users_with_orders:
                return 0

            tickers = BitkubClient('', '').get_ticker() or {}
            if not isinstance(tickers, dict) or 'error' in tickers:
                return 0

            for u in users_with_orders:
                try:
                    locked_u = User.query.filter_by(id=u.id).with_for_update().first()
                    if not locked_u:
                        continue
                    state = _load_sim_state(locked_u)
                    holdings = _load_holdings(locked_u)
                    msgs = process_open_sim_orders(locked_u, state, holdings, tickers)
                    filled_total += len(msgs)
                except Exception:
                    db.session.rollback()
        except Exception:
            db.session.rollback()
        finally:
            try:
                db.session.remove()
            except Exception:
                pass
    return filled_total


def build_sim_state(user: User, tickers=None, record_equity=True):
    """Build complete dynamic JSON state for the Simulation Trading Studio."""
    if tickers is None:
        tickers = BitkubClient('', '').get_ticker() or {}

    state = _load_sim_state(user)
    holdings = _load_holdings(user)
    filled_alerts = process_open_sim_orders(user, state, holdings, tickers)

    # Reserved THB in open BUY orders & reserved coins in open SELL orders
    reserved_buy_thb = sum(float(o.get('reserved_thb', 0) or 0) for o in state['open_orders'] if o.get('side') == 'BUY')
    reserved_sell_coins = {}
    for o in state['open_orders']:
        if o.get('side') == 'SELL':
            b = o.get('symbol', '').split('_')[0]
            reserved_sell_coins[b] = reserved_sell_coins.get(b, 0.0) + float(o.get('reserved_qty', 0) or 0)

    # Compute live holdings breakdown with Unrealized PnL
    holding_items = []
    coins_value_thb = 0.0
    missing_price_any = False
    all_bases = sorted(set(list(holdings.keys()) + list(reserved_sell_coins.keys())))
    for base in all_bases:
        avail_qty = holdings.get(base, 0.0)
        res_qty = reserved_sell_coins.get(base, 0.0)
        total_qty = avail_qty + res_qty
        if total_qty <= 1e-10:
            continue
        sym = f'{base}_THB'
        live_p = _resolve_price(tickers, sym)
        if live_p <= 0:
            missing_price_any = True
        val_thb = total_qty * live_p
        avg_cost = float(state['avg_costs'].get(base, 0.0) or 0.0)
        cost_basis = total_qty * avg_cost if avg_cost > 0 else val_thb
        unrealized_thb = (val_thb - cost_basis) if (avg_cost > 0 and live_p > 0) else 0.0
        unrealized_pct = (unrealized_thb / cost_basis * 100.0) if (avg_cost > 0 and cost_basis > 0 and live_p > 0) else 0.0
        coins_value_thb += val_thb
        holding_items.append({
            'base': base,
            'symbol': sym,
            'available': round(avail_qty, 8),
            'reserved': round(res_qty, 8),
            'total_qty': round(total_qty, 8),
            'price': round(live_p, 4),
            'avg_cost': round(avg_cost, 4),
            'value_thb': round(val_thb, 2),
            'pnl_thb': round(unrealized_thb, 2),
            'pnl_pct': round(unrealized_pct, 2),
            'price_stale': live_p <= 0,
        })

    holding_items.sort(key=lambda x: x['value_thb'], reverse=True)

    cash_thb = round(sum(float(v.get('balance_thb', 0) or 0) for v in state['vaults']), 2)
    total_equity = round(cash_thb + reserved_buy_thb + coins_value_thb, 2)
    initial_cap = float(state.get('initial_capital') or 100000.0)
    total_pnl_thb = round(total_equity - initial_cap, 2)
    total_pnl_pct = round((total_pnl_thb / initial_cap * 100.0) if initial_cap > 0 else 0.0, 2)

    bkk_now = datetime.utcnow() + timedelta(hours=7)
    # Record equity snapshot every >= 60s (skip if any held coin is missing a live ticker price)
    if record_equity and not missing_price_any:
        now_str = bkk_now.strftime('%H:%M')
        now_ts = int(time.time())
        hist = state['equity_history']
        if not hist or (now_ts - int(hist[-1].get('ts', 0))) >= 60 or abs(total_equity - float(hist[-1].get('val', 0))) >= 1.0:
            hist.append({'ts': now_ts, 'label': now_str, 'val': total_equity})
            _save_sim_state(user, state)
            try:
                db.session.commit()
            except Exception:
                db.session.rollback()

    # Recent paper trades
    trades = (
        TradeHistory.query
        .filter_by(user_id=user.id, is_paper=True)
        .order_by(TradeHistory.timestamp.desc())
        .limit(35)
        .all()
    )
    trade_rows = [
        {
            'id': t.id,
            'time': (t.timestamp + timedelta(hours=7)).strftime('%d/%m %H:%M:%S') if t.timestamp else '-',
            'symbol': t.symbol,
            'side': t.side,
            'price': round(float(t.price or 0), 4),
            'amount': round(float(t.amount or 0), 6),
            'cost': round(float(t.cost or 0), 2),
            'fee': round(float(t.fee or 0), 2),
            'label': t.strategy_label or '[SIM]',
            'reason': t.ai_reason or '',
        }
        for t in trades
    ]

    # Active paper bots
    paper_bots = (
        TradeSettings.query
        .filter_by(user_id=user.id, paper_mode=True)
        .order_by(TradeSettings.id.desc())
        .all()
    )
    bot_rows = [
        {
            'id': b.id,
            'symbol': b.symbol,
            'strategy_type': b.strategy_type,
            'is_active': bool(b.is_active),
            'risk_level': b.risk_level or 'LOW',
            'dca_amount': float(b.dca_amount or 0),
        }
        for b in paper_bots
    ]

    # Live symbol price map for Coin Picker
    symbol_prices = {}
    if isinstance(tickers, dict) and 'error' not in tickers:
        for k, v in tickers.items():
            if k.startswith('THB_') and isinstance(v, dict):
                base = k.split('_', 1)[1]
                try:
                    symbol_prices[f'{base}_THB'] = float(v.get('last', 0) or 0)
                except (TypeError, ValueError):
                    pass

    return {
        'ok': True,
        'updated_at': bkk_now.strftime('%H:%M:%S'),
        'filled_alerts': filled_alerts,
        'summary': {
            'total_equity': total_equity,
            'cash_thb': cash_thb,
            'reserved_buy_thb': round(reserved_buy_thb, 2),
            'coins_value_thb': round(coins_value_thb, 2),
            'initial_capital': round(initial_cap, 2),
            'pnl_thb': total_pnl_thb,
            'pnl_pct': total_pnl_pct,
            'holdings_count': len(holding_items),
            'open_orders_count': len(state['open_orders']),
        },
        'vaults': state['vaults'],
        'holdings': holding_items,
        'open_orders': state['open_orders'],
        'trades': trade_rows,
        'transfers': state['transfers'][:20],
        'paper_bots': bot_rows,
        'equity_history': state['equity_history'],
        'symbol_prices': symbol_prices,
    }


@bp.route('/simulation')
@login_required
def simulation_page():
    tickers = BitkubClient('', '').get_ticker() or {}
    available_symbols = []
    symbol_prices = {}
    if isinstance(tickers, dict) and 'error' not in tickers:
        for k, v in tickers.items():
            if k.startswith('THB_') and isinstance(v, dict):
                sym = f"{k.split('_', 1)[1]}_THB"
                available_symbols.append(sym)
                try:
                    symbol_prices[sym] = float(v.get('last', 0) or 0)
                except (TypeError, ValueError):
                    pass
    available_symbols.sort()
    if not available_symbols:
        available_symbols = ['BTC_THB', 'ETH_THB', 'SOL_THB', 'USDT_THB', 'XRP_THB', 'KUB_THB']
    return render_template(
        'simulation.html',
        available_symbols=available_symbols,
        symbol_prices=symbol_prices,
    )


@bp.route('/api/sim/state', methods=['GET'])
@login_required
def api_sim_state():
    return jsonify(build_sim_state(current_user)), 200


@bp.route('/api/sim/trade', methods=['POST'])
@login_required
def api_sim_trade():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = request.form or {}
    symbol = to_order_symbol(str(payload.get('symbol') or 'BTC_THB').strip().upper())
    base = symbol.split('_')[0]
    side = str(payload.get('side') or 'BUY').strip().upper()
    order_type = str(payload.get('order_type') or 'market').strip().lower()
    vault_id = str(payload.get('vault_id') or 'TRADING').strip()
    try:
        amount = float(payload.get('amount') or 0)
        limit_price = float(payload.get('limit_price') or 0)
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'จำนวนหรือราคาไม่ถูกต้อง'}), 200

    if not math.isfinite(amount) or not math.isfinite(limit_price):
        return jsonify({'ok': False, 'error': 'จำนวนหรือราคาไม่ถูกต้อง'}), 200
    if side not in ('BUY', 'SELL') or amount <= 0 or amount > 100000000.0 or limit_price < 0:
        return jsonify({'ok': False, 'error': 'กรุณาระบุฝั่งและจำนวนที่ถูกต้อง'}), 200

    tickers = BitkubClient('', '').get_ticker() or {}
    live_price = _resolve_price(tickers, symbol)
    if live_price <= 0:
        return jsonify({'ok': False, 'error': f'ไม่สามารถดึงราคาสดของ {symbol} ได้'}), 200

    locked_user = User.query.filter_by(id=current_user.id).with_for_update().first() or current_user
    state = _load_sim_state(locked_user)
    holdings = _load_holdings(locked_user)
    vault = next((v for v in state['vaults'] if v['id'] == vault_id), None)
    if vault is None:
        return jsonify({'ok': False, 'error': 'ไม่พบพอร์ตจำลองที่เลือก'}), 200

    if side == 'BUY' and vault.get('locked'):
        return jsonify({'ok': False, 'error': f'พอร์ต "{vault["name"]}" ถูกล็อกอยู่ กรุณาปลดล็อกหรือเลือกพอร์ตอื่น'}), 200

    bkk_stamp = (datetime.utcnow() + timedelta(hours=7)).strftime('%d/%m %H:%M')
    # LIMIT ORDER
    if order_type == 'limit':
        if limit_price <= 0:
            return jsonify({'ok': False, 'error': 'กรุณาระบุราคา Limit (THB)'}), 200
        # If Limit price is already marketable, execute as Market right away
        is_marketable = (side == 'BUY' and limit_price >= live_price) or (side == 'SELL' and limit_price <= live_price)
        if not is_marketable:
            if side == 'BUY':
                if amount < MIN_ORDER_THB:
                    return jsonify({'ok': False, 'error': 'ยอดซื้อขั้นต่ำ 10 บาท'}), 200
                if float(vault.get('balance_thb', 0)) < amount:
                    return jsonify({'ok': False, 'error': f'เงินใน {vault["name"]} ไม่เพียงพอ'}), 200
                vault['balance_thb'] = round(float(vault['balance_thb']) - amount, 2)
                order_obj = {
                    'id': secrets.token_hex(6),
                    'symbol': symbol,
                    'side': 'BUY',
                    'limit_price': round(limit_price, 8),
                    'reserved_thb': round(amount, 2),
                    'reserved_qty': round(amount / limit_price, 8),
                    'vault_id': vault['id'],
                    'created_at': bkk_stamp,
                }
                state['open_orders'].insert(0, order_obj)
                _save_sim_state(locked_user, state)
                db.session.commit()
                res = build_sim_state(locked_user, tickers=tickers)
                res['message'] = f'ตั้ง Limit BUY {base} @ ฿{limit_price:,.4f} (฿{amount:,.2f}) สำเร็จ'
                return jsonify(res), 200
            else:
                avail = holdings.get(base, 0.0)
                if amount > avail + 1e-10:
                    return jsonify({'ok': False, 'error': f'เหรียญ {base} คงเหลือไม่พอ ({avail:.6f})'}), 200
                if amount * limit_price < MIN_ORDER_THB:
                    return jsonify({'ok': False, 'error': 'มูลค่าขายขั้นต่ำ 10 บาท'}), 200
                holdings[base] = max(0.0, avail - amount)
                order_obj = {
                    'id': secrets.token_hex(6),
                    'symbol': symbol,
                    'side': 'SELL',
                    'limit_price': round(limit_price, 8),
                    'reserved_thb': round(amount * limit_price, 2),
                    'reserved_qty': round(amount, 8),
                    'vault_id': vault['id'],
                    'created_at': bkk_stamp,
                }
                state['open_orders'].insert(0, order_obj)
                _save_holdings(locked_user, holdings)
                _save_sim_state(locked_user, state)
                db.session.commit()
                res = build_sim_state(locked_user, tickers=tickers)
                res['message'] = f'ตั้ง Limit SELL {amount:.6f} {base} @ ฿{limit_price:,.4f} สำเร็จ'
                return jsonify(res), 200

    # MARKET ORDER (Instant Fill at Live Bitkub Price)
    if side == 'BUY':
        if amount < MIN_ORDER_THB:
            return jsonify({'ok': False, 'error': 'ยอดซื้อขั้นต่ำ 10 บาท'}), 200
        if float(vault.get('balance_thb', 0)) < amount:
            return jsonify({'ok': False, 'error': f'เงินใน {vault["name"]} ไม่เพียงพอ (คงเหลือ ฿{float(vault.get("balance_thb", 0)):,.2f})'}), 200
        fee = amount * SIM_FEE_RATE
        coin_qty = (amount - fee) / live_price
        res_map = _reserved_sell_qty_map(state['open_orders'])
        old_total = holdings.get(base, 0.0) + res_map.get(base, 0.0)
        old_avg = float(state['avg_costs'].get(base, 0.0) or 0.0)
        if old_total + coin_qty > 0:
            state['avg_costs'][base] = round((old_total * old_avg + amount) / (old_total + coin_qty), 8)
        holdings[base] = holdings.get(base, 0.0) + coin_qty
        vault['balance_thb'] = round(float(vault['balance_thb']) - amount, 2)
        db.session.add(TradeHistory(
            user_id=locked_user.id,
            symbol=symbol,
            side='BUY',
            price=live_price,
            amount=coin_qty,
            cost=round(amount, 2),
            fee=round(fee, 4),
            strategy_label='[SIM] Market',
            is_paper=True,
            ai_reason=f'ซื้อจาก {vault["name"]}',
            timestamp=datetime.utcnow(),
        ))
        _save_holdings(locked_user, holdings)
        _save_sim_state(locked_user, state)
        db.session.commit()
        res = build_sim_state(locked_user, tickers=tickers)
        res['message'] = f'ซื้อ {coin_qty:.6f} {base} ที่ราคาสด ฿{live_price:,.2f} สำเร็จ!'
        return jsonify(res), 200

    # MARKET SELL
    avail = holdings.get(base, 0.0)
    if amount > avail + 1e-10:
        return jsonify({'ok': False, 'error': f'เหรียญ {base} คงเหลือไม่พอ ({avail:.6f})'}), 200
    gross = amount * live_price
    if gross < MIN_ORDER_THB:
        return jsonify({'ok': False, 'error': 'มูลค่าขายขั้นต่ำ 10 บาท'}), 200
    fee = gross * SIM_FEE_RATE
    net = gross - fee
    holdings[base] = max(0.0, avail - amount)
    res_map = _reserved_sell_qty_map(state['open_orders'])
    if holdings[base] <= 1e-10:
        holdings.pop(base, None)
        if res_map.get(base, 0.0) <= 1e-10:
            state['avg_costs'].pop(base, None)
    vault['balance_thb'] = round(float(vault.get('balance_thb', 0)) + net, 2)
    db.session.add(TradeHistory(
        user_id=locked_user.id,
        symbol=symbol,
        side='SELL',
        price=live_price,
        amount=amount,
        cost=round(net, 2),
        fee=round(fee, 4),
        strategy_label='[SIM] Market',
        is_paper=True,
        ai_reason=f'ขายเข้า {vault["name"]}',
        timestamp=datetime.utcnow(),
    ))
    _save_holdings(locked_user, holdings)
    _save_sim_state(locked_user, state)
    db.session.commit()
    res = build_sim_state(locked_user, tickers=tickers)
    res['message'] = f'ขาย {amount:.6f} {base} รับ ฿{net:,.2f} เข้า {vault["name"]} สำเร็จ!'
    return jsonify(res), 200


@bp.route('/api/sim/order/<order_id>/cancel', methods=['POST'])
@login_required
def api_sim_cancel_order(order_id):
    locked_user = User.query.filter_by(id=current_user.id).with_for_update().first() or current_user
    state = _load_sim_state(locked_user)
    holdings = _load_holdings(locked_user)
    target = next((o for o in state['open_orders'] if o.get('id') == order_id), None)
    if not target:
        return jsonify({'ok': False, 'error': 'ไม่พบออเดอร์ที่ต้องการยกเลิก'}), 200

    state['open_orders'] = [o for o in state['open_orders'] if o.get('id') != order_id]
    if target.get('side') == 'BUY':
        vault = next((v for v in state['vaults'] if v['id'] == target.get('vault_id')), state['vaults'][0])
        vault['balance_thb'] = round(float(vault.get('balance_thb', 0)) + float(target.get('reserved_thb', 0)), 2)
    else:
        base = target.get('symbol', '').split('_')[0]
        holdings[base] = holdings.get(base, 0.0) + float(target.get('reserved_qty', 0))
        _save_holdings(locked_user, holdings)

    _save_sim_state(locked_user, state)
    db.session.commit()
    res = build_sim_state(locked_user)
    res['message'] = 'ยกเลิกออเดอร์ Limit และคืนเงินเรียบร้อยแล้ว'
    return jsonify(res), 200


@bp.route('/api/sim/vault/transfer', methods=['POST'])
@login_required
def api_sim_vault_transfer():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = {}
    from_id = str(payload.get('from_id') or '').strip()
    to_id = str(payload.get('to_id') or '').strip()
    note = str(payload.get('note') or '').strip()[:120]
    try:
        amount = float(payload.get('amount') or 0)
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'จำนวนเงินไม่ถูกต้อง'}), 200

    if not math.isfinite(amount) or amount <= 0 or amount > 100000000.0 or from_id == to_id:
        return jsonify({'ok': False, 'error': 'กรุณาเลือกพอร์ตต้นทาง-ปลายทางและจำนวนเงินให้ถูกต้อง'}), 200

    locked_user = User.query.filter_by(id=current_user.id).with_for_update().first() or current_user
    state = _load_sim_state(locked_user)
    src = next((v for v in state['vaults'] if v['id'] == from_id), None)
    dst = next((v for v in state['vaults'] if v['id'] == to_id), None)
    if not src or not dst:
        return jsonify({'ok': False, 'error': 'ไม่พบพอร์ตที่เลือก'}), 200
    if src.get('locked'):
        return jsonify({'ok': False, 'error': f'พอร์ต "{src["name"]}" ถูกล็อกอยู่ กรุณาปลดล็อกก่อนโอนออก'}), 200
    if float(src.get('balance_thb', 0)) < amount:
        return jsonify({'ok': False, 'error': f'ยอดเงินใน {src["name"]} ไม่เพียงพอ'}), 200

    amount = round(amount, 2)
    src['balance_thb'] = round(float(src['balance_thb']) - amount, 2)
    dst['balance_thb'] = round(float(dst['balance_thb']) + amount, 2)
    state['transfers'].insert(0, {
        'time': (datetime.utcnow() + timedelta(hours=7)).strftime('%d/%m %H:%M'),
        'from': src['name'],
        'to': dst['name'],
        'amount': amount,
        'note': note or f'{src["name"]} → {dst["name"]}',
    })
    _save_sim_state(locked_user, state)
    db.session.commit()
    res = build_sim_state(locked_user)
    res['message'] = f'โอน ฿{amount:,.2f} จาก {src["name"]} → {dst["name"]} สำเร็จ'
    return jsonify(res), 200


@bp.route('/api/sim/vault/create', methods=['POST'])
@login_required
def api_sim_vault_create():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = {}
    name = str(payload.get('name') or '').strip()[:60]
    color = str(payload.get('color') or '#AF52DE').strip()[:20]
    raw_locked = payload.get('locked', False)
    locked = raw_locked if isinstance(raw_locked, bool) else str(raw_locked).strip().lower() in ('1', 'true', 'yes', 'on')
    try:
        initial = float(payload.get('initial_thb') or 0)
    except (TypeError, ValueError):
        initial = 0.0
    if not math.isfinite(initial) or initial < 0:
        return jsonify({'ok': False, 'error': 'จำนวนเงินเริ่มต้นไม่ถูกต้อง'}), 200
    initial = min(round(initial, 2), 100000000.0)

    if not name:
        return jsonify({'ok': False, 'error': 'กรุณาระบุชื่อพอร์ตจำลอง'}), 200

    locked_user = User.query.filter_by(id=current_user.id).with_for_update().first() or current_user
    state = _load_sim_state(locked_user)
    if len(state['vaults']) >= 20:
        return jsonify({'ok': False, 'error': 'สร้างพอร์ตจำลองได้สูงสุด 20 พอร์ต'}), 200
    state['vaults'].append({
        'id': 'CUSTOM_' + secrets.token_hex(4).upper(),
        'name': name,
        'type': 'CUSTOM',
        'balance_thb': initial,
        'color': color,
        'icon': 'fa-folder-open',
        'locked': locked,
    })
    if initial > 0:
        state['initial_capital'] = round(float(state.get('initial_capital', 100000.0)) + initial, 2)
    _save_sim_state(locked_user, state)
    db.session.commit()
    res = build_sim_state(locked_user)
    res['message'] = f'สร้างพอร์ตจำลอง "{name}" เรียบร้อยแล้ว'
    return jsonify(res), 200


@bp.route('/api/sim/vault/toggle-lock', methods=['POST'])
@login_required
def api_sim_vault_toggle_lock():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = {}
    vid = str(payload.get('vault_id') or '').strip()
    locked_user = User.query.filter_by(id=current_user.id).with_for_update().first() or current_user
    state = _load_sim_state(locked_user)
    v = next((x for x in state['vaults'] if x['id'] == vid), None)
    if not v:
        return jsonify({'ok': False, 'error': 'ไม่พบพอร์ตที่เลือก'}), 200
    v['locked'] = not bool(v.get('locked'))
    _save_sim_state(locked_user, state)
    db.session.commit()
    res = build_sim_state(locked_user)
    res['message'] = f'{v["name"]}: {"ล็อกแล้ว" if v["locked"] else "ปลดล็อกแล้ว"}'
    return jsonify(res), 200


@bp.route('/api/sim/deposit', methods=['POST'])
@login_required
def api_sim_deposit():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = {}
    vid = str(payload.get('vault_id') or 'MAIN').strip()
    try:
        amount = float(payload.get('amount') or 0)
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'จำนวนเงินไม่ถูกต้อง'}), 200
    if not math.isfinite(amount) or amount <= 0 or amount > 100000000.0:
        return jsonify({'ok': False, 'error': 'ระบุจำนวนเงินระหว่าง 1 - 100,000,000 บาท'}), 200

    amount = round(amount, 2)
    locked_user = User.query.filter_by(id=current_user.id).with_for_update().first() or current_user
    state = _load_sim_state(locked_user)
    v = next((x for x in state['vaults'] if x['id'] == vid), state['vaults'][0])
    v['balance_thb'] = round(float(v.get('balance_thb', 0)) + amount, 2)
    state['initial_capital'] = round(float(state.get('initial_capital', 100000.0)) + amount, 2)
    state['transfers'].insert(0, {
        'time': (datetime.utcnow() + timedelta(hours=7)).strftime('%d/%m %H:%M'),
        'from': 'เติมเงินจำลอง',
        'to': v['name'],
        'amount': amount,
        'note': f'เติมเงินจำลอง +฿{amount:,.0f}',
    })
    _save_sim_state(locked_user, state)
    db.session.commit()
    res = build_sim_state(locked_user)
    res['message'] = f'เติมเงินจำลอง +฿{amount:,.2f} เข้า {v["name"]} สำเร็จ!'
    return jsonify(res), 200


@bp.route('/api/sim/reset', methods=['POST'])
@login_required
def api_sim_reset():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = {}
    try:
        initial = float(payload.get('initial_capital') or 100000.0)
    except (TypeError, ValueError):
        initial = 100000.0
    if not math.isfinite(initial):
        initial = 100000.0
    initial = max(1000.0, min(initial, 100000000.0))

    bkk_now = datetime.utcnow() + timedelta(hours=7)
    state = {
        'initial_capital': round(initial, 2),
        'vaults': _default_sim_vaults(initial),
        'avg_costs': {},
        'open_orders': [],
        'transfers': [{
            'time': bkk_now.strftime('%d/%m %H:%M'),
            'from': 'System',
            'to': 'พอร์ตจำลองทั้งหมด',
            'amount': round(initial, 2),
            'note': f'รีเซ็ตพอร์ตจำลองใหม่ ฿{initial:,.0f}',
        }],
        'equity_history': [{
            'ts': int(time.time()),
            'label': bkk_now.strftime('%H:%M'),
            'val': round(initial, 2),
        }],
    }
    locked_user = User.query.filter_by(id=current_user.id).with_for_update().first() or current_user
    _save_holdings(locked_user, {})
    _save_sim_state(locked_user, state)
    db.session.commit()
    res = build_sim_state(locked_user)
    res['message'] = f'รีเซ็ตพอร์ตจำลองเป็น ฿{initial:,.0f} เรียบร้อยแล้ว!'
    return jsonify(res), 200
