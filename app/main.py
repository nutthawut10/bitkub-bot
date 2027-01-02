import json
import math
import os
import traceback
from datetime import datetime, timedelta, timezone

from flask import Blueprint, current_app, render_template, request, redirect, url_for, flash, jsonify
from flask_login import login_required, current_user
from sqlalchemy import text

from app import db
from app.models import (
    TradeSettings,
    TradeHistory,
    User,
    TransactionHistory,
    PortfolioLog,
    PaymentOrder,
    ContactMessage,
    log_audit_event,
)
from app.bitkub_client import BitkubClient

bp = Blueprint('main', __name__)


def _clean_pnl_zero(value, eps=0.005):
    try:
        number = float(value or 0.0)
    except (TypeError, ValueError):
        number = 0.0
    return 0.0 if abs(number) < eps else number


def is_plausible_portfolio_baseline(baseline, current_balance):
    """Reject empty or collapsed snapshots that would explode period PnL."""
    try:
        base = float(baseline or 0.0)
        current = float(current_balance or 0.0)
    except (TypeError, ValueError):
        return False
    if base <= 0:
        return False
    if current >= 100 and base < max(20.0, current * 0.2):
        return False
    return True


def should_record_portfolio_snapshot(total_balance, previous_balance=None):
    """Skip snapshots that look like a failed or partial balance fetch."""
    try:
        current = float(total_balance or 0.0)
    except (TypeError, ValueError):
        return False
    if current < 0:
        return False
    if previous_balance is None:
        return True
    try:
        previous = float(previous_balance or 0.0)
    except (TypeError, ValueError):
        return True
    if previous >= 100 and current < previous * 0.2:
        return False
    return True


def _is_completed_cashflow_status(status) -> bool:
    st = str(status or '').strip().lower()
    if not st:
        return True
    return st in ('complete', 'completed', 'success', 'succeeded', 'done', 'confirmed', 'finished')


def _normalize_thb_cashflows(cashflows):
    """Return ascending list of (timestamp, txn_type, amount_thb) for completed THB deposits/withdrawals."""
    items = []
    for cf in cashflows or []:
        cur = str(getattr(cf, 'currency', '') or '').strip().upper()
        if cur != 'THB':
            continue
        if not _is_completed_cashflow_status(getattr(cf, 'status', 'complete')):
            continue
        ttype = str(getattr(cf, 'txn_type', '') or '').strip().upper()
        if ttype not in ('DEPOSIT', 'WITHDRAW'):
            continue
        ts = getattr(cf, 'timestamp', None)
        if ts is None:
            continue
        try:
            amt = float(getattr(cf, 'amount', 0.0) or 0.0)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(amt) or amt <= 0:
            continue
        items.append((ts, ttype, amt))
    items.sort(key=lambda x: x[0])
    return items


def compute_portfolio_pnl(current_balance, logs, now, delta_days, is_all_time=False, cashflows=None):
    """Compute cashflow-adjusted & cycle-reset-aware portfolio PnL.

    - Adjusts for completed THB deposits/withdrawals inside (baseline_time, now] so
      new deposits are NEVER reported as phantom trading profit.
    - Detects near-zero account resets (e.g. full withdrawal -> later re-deposit) and
      starts the current cycle cleanly at the trough (when bridged by a THB deposit)
      or at the first plausible post-trough snapshot.
    """
    current = float(current_balance or 0.0)
    rows = []
    for log in logs or []:
        stamp = getattr(log, 'timestamp', None)
        balance = getattr(log, 'total_balance_thb', None)
        if stamp is None:
            continue
        try:
            bval = float(balance or 0.0)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(bval) or bval < 0:
            continue
        rows.append((stamp, bval))
    rows.sort(key=lambda x: x[0])
    if not rows:
        return {'change': 0.0, 'percent': 0.0, 'baseline': 0.0, 'net_flow': 0.0, 'basis_time': None, 'cycle_reset': False}

    cf_items = _normalize_thb_cashflows(cashflows)

    # Identify latest near-zero cycle reset trough followed by a plausible recovery snapshot
    reset_thresh = max(20.0, current * 0.15) if current >= 100.0 else 0.0
    last_trough_idx = None
    if reset_thresh > 0:
        for idx, (_, bval) in enumerate(rows):
            if bval < reset_thresh:
                has_recovery_after = any(rb >= reset_thresh for _, rb in rows[idx + 1:])
                if has_recovery_after:
                    last_trough_idx = idx

    cycle_reset = False
    bridged_trough = False
    cycle_rows = rows
    if last_trough_idx is not None:
        first_post_idx = next(
            (j for j in range(last_trough_idx + 1, len(rows)) if rows[j][1] >= reset_thresh),
            None,
        )
        if first_post_idx is not None:
            cycle_reset = True
            trough_ts, trough_val = rows[last_trough_idx]
            post_ts, post_val = rows[first_post_idx]
            bridge_dep = sum(
                amt for cts, ttype, amt in cf_items
                if trough_ts < cts <= post_ts and ttype == 'DEPOSIT'
            )
            bridge_wd = sum(
                amt for cts, ttype, amt in cf_items
                if trough_ts < cts <= post_ts and ttype == 'WITHDRAW'
            )
            expected_post = trough_val + bridge_dep - bridge_wd
            if bridge_dep > 0 and expected_post > 0 and abs(expected_post - post_val) <= max(50.0, post_val * 0.25):
                # True deposit bridges trough -> post-trough cleanly; keep trough as cycle origin
                cycle_rows = rows[last_trough_idx:]
                bridged_trough = True
            else:
                # No matching deposit record bridges the reset; start cleanly at first post-trough snapshot
                cycle_rows = rows[first_post_idx:]

    if not cycle_rows:
        return {'change': 0.0, 'percent': 0.0, 'baseline': 0.0, 'net_flow': 0.0, 'basis_time': None, 'cycle_reset': cycle_reset}

    def _row_is_usable(idx_in_cycle, bval):
        if bridged_trough and idx_in_cycle == 0:
            return True
        return is_plausible_portfolio_baseline(bval, current)

    if is_all_time:
        candidates = [(i, row) for i, row in enumerate(cycle_rows)]
    else:
        target = now - timedelta(days=delta_days)
        older = [(i, row) for i, row in enumerate(cycle_rows) if row[0] <= target]
        candidates = list(reversed(older)) if older else [(i, row) for i, row in enumerate(cycle_rows)]

    baseline = None
    baseline_time = None
    for idx_in_cycle, (stamp, bval) in candidates:
        if _row_is_usable(idx_in_cycle, bval):
            baseline = float(bval)
            baseline_time = stamp
            break

    if baseline is None or baseline_time is None:
        return {'change': 0.0, 'percent': 0.0, 'baseline': 0.0, 'net_flow': 0.0, 'basis_time': None, 'cycle_reset': cycle_reset}
    if (now - baseline_time).total_seconds() < 5:
        return {'change': 0.0, 'percent': 0.0, 'baseline': round(baseline, 2), 'net_flow': 0.0, 'basis_time': baseline_time, 'cycle_reset': cycle_reset}

    deposits = sum(
        amt for cts, ttype, amt in cf_items
        if baseline_time < cts <= now and ttype == 'DEPOSIT'
    )
    withdrawals = sum(
        amt for cts, ttype, amt in cf_items
        if baseline_time < cts <= now and ttype == 'WITHDRAW'
    )
    net_flow = deposits - withdrawals
    denom = baseline + deposits
    if denom <= 0:
        return {'change': 0.0, 'percent': 0.0, 'baseline': round(baseline, 2), 'net_flow': round(net_flow, 2), 'basis_time': baseline_time, 'cycle_reset': cycle_reset}

    change = _clean_pnl_zero((current - baseline) - net_flow)
    percent = _clean_pnl_zero((change / denom) * 100.0)
    return {
        'change': change,
        'percent': percent,
        'baseline': round(baseline, 2),
        'net_flow': round(net_flow, 2),
        'basis_time': baseline_time,
        'cycle_reset': cycle_reset,
    }


def _compute_asset_version() -> str:
    base_dir = os.path.dirname(os.path.abspath(__file__))
    mtimes = []
    for rel in (
        'static/css/modern.css',
        'static/js/app.js',
        'static/js/i18n.js',
        'static/js/web_chat.js',
        'static/js/modern_select.js',
        'static/js/coin_picker.js',
        'static/js/strategy_guide.js',
        'static/js/backtest_modal.js',
        'static/js/guided_tour.js',
        'static/js/command_palette.js',
        'static/js/notifications.js',
    ):
        p = os.path.join(base_dir, rel)
        try:
            mtimes.append(int(os.path.getmtime(p)))
        except OSError:
            pass
    return str(max(mtimes)) if mtimes else '20261206'


_ASSET_VER = _compute_asset_version()


_ADMIN_PENDING_CACHE = {'ts': 0.0, 'count': 0}


@bp.app_context_processor
def inject_social_globals():
    import time as _time
    unread = 0
    try:
        if current_user.is_authenticated:
            from app.models import SocialNotification
            unread = SocialNotification.query.filter_by(user_id=current_user.id, is_read=False).count()
    except Exception:
        unread = 0
    ua = (request.headers.get('User-Agent') or '') if request else ''
    admin_pending_count = 0
    try:
        if current_user.is_authenticated and getattr(current_user, 'is_admin', False):
            now_mono = _time.monotonic()
            if now_mono - _ADMIN_PENDING_CACHE['ts'] > 15.0:
                _ADMIN_PENDING_CACHE['count'] = User.query.filter_by(approval_status='PENDING').count()
                _ADMIN_PENDING_CACHE['ts'] = now_mono
            admin_pending_count = _ADMIN_PENDING_CACHE['count']
    except Exception:
        admin_pending_count = 0
    from app.rbac import ROLE_LABELS, get_user_role
    u_role = get_user_role(current_user) if current_user.is_authenticated else 'USER'
    return {
        'social_unread_count': unread,
        'user_credit_balance': 0,
        'user_role': u_role,
        'user_role_label': ROLE_LABELS.get(u_role, ROLE_LABELS['USER']),
        'asset_ver': _ASSET_VER,
        'is_ios_app': ('BitkubBotIOS' in ua),
        'admin_pending_count': admin_pending_count,
        'app_name': 'Stupid Bot',
        'app_brand': 'Stupid Bot | บอทโง่',
        'app_credit': 'Dev.by Nutthawut (คิว) 2027',
    }

DEFAULT_SYMBOLS = [
    'BTC_THB', 'ETH_THB', 'USDT_THB', 'KUB_THB',
    'SOL_THB', 'XRP_THB', 'ADA_THB', 'DOGE_THB',
    'BNB_THB', 'DOT_THB', 'AVAX_THB', 'LINK_THB'
]

STRATEGY_META = {
    'DCA': {'risk': 'LOW', 'horizon': 'LONG', 'label': 'Smart DCA'},
    'REBALANCE': {'risk': 'LOW', 'horizon': 'LONG', 'label': 'Portfolio Rebalance'},
    'VALUE_AVG': {'risk': 'LOW', 'horizon': 'LONG', 'label': 'Value Averaging'},
    'RSI': {'risk': 'MEDIUM', 'horizon': 'SHORT', 'label': 'RSI Mean Reversion'},
    'TREND_EMA': {'risk': 'MEDIUM', 'horizon': 'LONG', 'label': 'EMA Trend Following'},
    'GRID': {'risk': 'MEDIUM', 'horizon': 'SHORT', 'label': 'Grid Trading'},
    'BREAKOUT': {'risk': 'HIGH', 'horizon': 'SHORT', 'label': 'Volatility Breakout'},
    'MOMENTUM': {'risk': 'HIGH', 'horizon': 'SHORT', 'label': 'Momentum Scalper'},
    'LLM_AI': {'risk': 'MEDIUM', 'horizon': 'SHORT', 'label': 'Groq AI Trader'},
    'CUSTOM': {'risk': 'MEDIUM', 'horizon': 'SHORT', 'label': 'Custom Rules'},
    # Backward-compatible legacy strategy types
    'CDC_ACTION_ZONE': {'risk': 'MEDIUM', 'horizon': 'LONG', 'label': 'CDC Action Zone'},
    'RSI_SCALP': {'risk': 'HIGH', 'horizon': 'SHORT', 'label': 'RSI Scalper'},
    'MACD_TREND': {'risk': 'MEDIUM', 'horizon': 'LONG', 'label': 'MACD Trend'},
    'EMA_CROSS': {'risk': 'MEDIUM', 'horizon': 'LONG', 'label': 'EMA Cross'},
    'MACD': {'risk': 'MEDIUM', 'horizon': 'LONG', 'label': 'MACD Trend'},
    'BB': {'risk': 'HIGH', 'horizon': 'SHORT', 'label': 'Bollinger Breakout'},
}

VALID_RISK_LEVELS = {'LOW', 'MEDIUM', 'HIGH'}
VALID_HORIZONS = {'LONG', 'SHORT'}


def safe_float(value, default=0.0, min_val=None, max_val=None):
    """Safely convert any form value to a finite float."""
    try:
        if value is None or str(value).strip() == '':
            result = float(default)
        else:
            result = float(str(value).strip())
        if not math.isfinite(result):
            result = float(default)
    except (ValueError, TypeError):
        result = float(default)

    if min_val is not None and result < min_val:
        result = min_val
    if max_val is not None and result > max_val:
        result = max_val
    return result


def safe_int(value, default=0, min_val=None, max_val=None):
    """Safely convert any form value to an integer."""
    try:
        if value is None or str(value).strip() == '':
            result = int(default)
        else:
            fval = float(str(value).strip())
            if not math.isfinite(fval):
                result = int(default)
            else:
                result = int(fval)
    except (ValueError, TypeError):
        result = int(default)

    if min_val is not None and result < min_val:
        result = min_val
    if max_val is not None and result > max_val:
        result = max_val
    return result


def parse_bool(value):
    return str(value).strip().lower() in ('on', 'true', '1', 'yes')


def get_client(user):
    if user and user.bitkub_api_key and user.bitkub_api_secret:
        return BitkubClient(user.bitkub_api_key, user.bitkub_api_secret)
    return None


def resolve_ticker_price(tickers, symbol):
    """Resolve last price from Bitkub ticker dict regardless of BTC_THB vs THB_BTC format."""
    if not tickers or not isinstance(tickers, dict) or 'error' in tickers:
        return 0.0
    if not symbol:
        return 0.0

    if symbol in tickers and isinstance(tickers[symbol], dict):
        return safe_float(tickers[symbol].get('last', 0))

    if '_' in symbol:
        p1, p2 = symbol.split('_', 1)
        base = p2 if p1.upper() == 'THB' else p1
    else:
        base = symbol

    base = base.upper()
    for key in (f"THB_{base}", f"{base}_THB", symbol):
        if key in tickers and isinstance(tickers[key], dict):
            return safe_float(tickers[key].get('last', 0))
    return 0.0


def extract_available_symbols(tickers):
    """Extract sorted *_THB pairs from Bitkub tickers with safe fallback."""
    symbols = []
    if isinstance(tickers, dict) and 'error' not in tickers:
        for t_key in tickers.keys():
            if isinstance(t_key, str) and t_key.startswith('THB_'):
                symbols.append(f"{t_key.split('_', 1)[1]}_THB")
        symbols.sort()
    return symbols if symbols else list(DEFAULT_SYMBOLS)


def extract_symbol_prices(tickers, symbols):
    """Build { 'BTC_THB': 3100000.0, ... } map for Coin Picker live price pills."""
    prices = {}
    if not isinstance(tickers, dict) or 'error' in tickers:
        return prices
    for sym in symbols:
        price = resolve_ticker_price(tickers, sym)
        if price > 0:
            prices[sym] = price
    return prices


def parse_rebalance_basket(raw):
    """Safely parse rebalance_basket JSON string into a normalized list of dicts."""
    if not raw or not str(raw).strip():
        return []
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(data, list):
            return []
        cleaned = []
        for item in data:
            if not isinstance(item, dict):
                continue
            sym = str(item.get('symbol') or '').strip().upper()
            pct = safe_float(item.get('target_pct'), 0.0, min_val=0.0, max_val=100.0)
            if not sym or pct <= 0:
                continue
            if sym in ('THB', 'THB_THB'):
                norm_sym = 'THB'
            else:
                from app.trading import to_order_symbol
                norm_sym = to_order_symbol(sym)
            cleaned.append({'symbol': norm_sym, 'target_pct': round(pct, 2)})
        return cleaned
    except (ValueError, TypeError):
        return []


def get_recommended_presets():
    """Import RECOMMENDED_PRESETS from app.trading safely."""
    try:
        from app.trading import RECOMMENDED_PRESETS
        return RECOMMENDED_PRESETS
    except Exception:
        return []


_TX_SYNC_COOLDOWN = {}
_TX_SYNC_TTL_SEC = 300.0


def sync_transactions(user, force: bool = False):
    """Sync latest crypto deposits and withdrawals safely with a 5-min per-user TTL cooldown."""
    client = get_client(user)
    if not client:
        return
    import time as _time
    now_m = _time.monotonic()
    uid = getattr(user, 'id', None)
    if not force and uid is not None:
        last_m = _TX_SYNC_COOLDOWN.get(uid, 0.0)
        if (now_m - last_m) < _TX_SYNC_TTL_SEC:
            return

    try:
        added = False

        def _ingest(resp, prefix, txn_type, default_currency='UNKNOWN'):
            nonlocal added
            if not isinstance(resp, dict):
                return
            items = None
            if resp.get('error') == 0 and isinstance(resp.get('result'), list):
                items = resp.get('result')
            elif str(resp.get('code')) == '0' and isinstance(resp.get('data'), list):
                items = resp.get('data')
            if not isinstance(items, list):
                return
            candidates = []
            seen_ids = set()
            for item in items:
                if not isinstance(item, dict):
                    continue
                raw_id = item.get('txn_id') or item.get('hash')
                if not raw_id:
                    continue
                txn_id = f"{prefix}_{raw_id}"[:64]
                if txn_id in seen_ids:
                    continue
                seen_ids.add(txn_id)
                candidates.append((txn_id, raw_id, item))
            if not candidates:
                return
            existing_ids = {
                row[0]
                for row in db.session.query(TransactionHistory.txn_id)
                .filter(TransactionHistory.txn_id.in_([c[0] for c in candidates]))
                .all()
            }
            for txn_id, raw_id, item in candidates:
                if txn_id in existing_ids:
                    continue
                raw_ts = item.get('time')
                try:
                    ts = datetime.utcfromtimestamp(float(raw_ts)) if raw_ts else datetime.utcnow()
                except (ValueError, TypeError, OSError):
                    ts = datetime.utcnow()

                t = TransactionHistory(
                    user_id=user.id,
                    txn_id=txn_id,
                    hash=str(item.get('hash') or raw_id)[:128],
                    currency=str(item.get('currency') or default_currency)[:10].upper(),
                    amount=safe_float(item.get('amount'), 0.0),
                    txn_type=txn_type,
                    status=str(item.get('status') or 'complete')[:20],
                    timestamp=ts,
                )
                db.session.add(t)
                added = True

        _ingest(client.get_crypto_deposit_history(limit=15), 'DEP', 'DEPOSIT')
        _ingest(client.get_crypto_withdraw_history(limit=15), 'WD', 'WITHDRAW')
        _ingest(client.get_fiat_deposit_history(limit=50), 'DEP_FIAT', 'DEPOSIT', default_currency='THB')
        _ingest(client.get_fiat_withdraw_history(limit=50), 'WD_FIAT', 'WITHDRAW', default_currency='THB')

        if added:
            db.session.commit()
        if uid is not None:
            if len(_TX_SYNC_COOLDOWN) >= 512:
                stale_uids = [k for k, ts in _TX_SYNC_COOLDOWN.items() if (now_m - ts) >= _TX_SYNC_TTL_SEC]
                for k in stale_uids:
                    _TX_SYNC_COOLDOWN.pop(k, None)
            _TX_SYNC_COOLDOWN[uid] = now_m
    except Exception as e:
        db.session.rollback()
        print(f"Sync error: {e}")


def _apply_strategy_fields(strat, form, is_new=False):
    """Validate and apply form parameters onto a TradeSettings instance.
    Returns (ok: bool, error_message: str | None).
    """
    strat_type = (strat.strategy_type or 'DCA').upper()
    meta = STRATEGY_META.get(strat_type, {'risk': 'MEDIUM', 'horizon': 'LONG'})

    # Risk & Horizon metadata
    risk_level = (form.get('risk_level') or meta['risk']).upper()
    if risk_level not in VALID_RISK_LEVELS:
        risk_level = meta['risk']
    horizon = (form.get('timeframe_horizon') or meta['horizon']).upper()
    if horizon not in VALID_HORIZONS:
        horizon = meta['horizon']

    strat.risk_level = risk_level
    strat.timeframe_horizon = horizon

    # Universal Risk Management & Execution Controls
    strat.stop_loss_pct = safe_float(form.get('stop_loss_pct'), 0.0, min_val=0.0, max_val=95.0)
    strat.take_profit_pct = safe_float(form.get('take_profit_pct'), 0.0, min_val=0.0, max_val=1000.0)
    strat.trailing_stop_pct = safe_float(form.get('trailing_stop_pct'), 0.0, min_val=0.0, max_val=95.0)
    strat.cooldown_minutes = safe_int(form.get('cooldown_minutes'), 15, min_val=0, max_val=10080)
    strat.paper_mode = parse_bool(form.get('paper_mode'))

    # Multi-Wallet Vault, Full-Wallet Sizing & Per-Strategy Hard Budget Cap
    strat.max_allocation_thb = safe_float(form.get('max_allocation_thb'), 0.0, min_val=0.0, max_val=100000000.0)
    raw_sizing = (form.get('sizing_mode') or 'FIXED').strip().upper()
    strat.sizing_mode = 'FULL_WALLET' if raw_sizing == 'FULL_WALLET' else 'FIXED'
    strat.wallet_deploy_pct = safe_float(form.get('wallet_deploy_pct'), 100.0, min_val=10.0, max_val=100.0)
    if 'deploy_topup_in_trend' in form:
        strat.deploy_topup_in_trend = parse_bool(form.get('deploy_topup_in_trend'))
    elif is_new:
        strat.deploy_topup_in_trend = True

    raw_wallet_str = (form.get('wallet_id') or '').strip().upper()
    if raw_wallet_str == 'AUTO_NEW':
        # Dedicated BOT_VAULT will be created right after strategy has an id
        pass
    else:
        raw_wallet_id = safe_int(form.get('wallet_id'), 0, min_val=0)
        if raw_wallet_id > 0:
            from app.models import WalletAccount
            w_obj = WalletAccount.query.filter_by(id=raw_wallet_id, user_id=strat.user_id).first()
            if w_obj:
                if w_obj.is_locked:
                    return False, f'กระเป๋า "{w_obj.name}" ถูกล็อกอยู่ กรุณาปลดล็อกหรือเลือกกระเป๋าอื่น'
                strat.wallet_id = w_obj.id
        elif is_new and not strat.wallet_id:
            from app.wallets import get_default_wallet_for_strategy
            default_w = get_default_wallet_for_strategy(strat.user_id, strat_type)
            if default_w and not default_w.is_locked:
                strat.wallet_id = default_w.id

    # Strategy-specific parameters
    if strat_type == 'DCA':
        dca_amount = safe_float(form.get('dca_amount'), 0.0, min_val=0.0)
        if dca_amount < 10:
            return False, 'DCA Amount must be at least 10 THB (Bitkub minimum order).'
        strat.dca_amount = dca_amount
        interval = form.get('dca_interval') or 'daily'
        strat.dca_interval = interval if interval in ('hourly', 'daily', 'weekly', 'monthly') else 'daily'
        dca_time = (form.get('dca_time') or '09:00').strip()
        if ':' in dca_time:
            t_parts = dca_time.split(':', 1)
            try:
                hh = max(0, min(23, int(t_parts[0])))
                mm = max(0, min(59, int(t_parts[1])))
                dca_time = f'{hh:02d}:{mm:02d}'
            except (TypeError, ValueError):
                dca_time = '09:00'
        else:
            dca_time = '09:00'
        strat.dca_time = dca_time
        strat.timeframe = form.get('timeframe') or '1D'
        strat.buy_threshold = safe_float(form.get('buy_threshold'), 35.0, min_val=0.0, max_val=100.0)
        strat.safety_order_count = safe_int(form.get('safety_order_count'), 0, min_val=0, max_val=20)
        strat.safety_order_step_pct = safe_float(form.get('safety_order_step_pct'), 2.0, min_val=0.5, max_val=50.0)
        strat.safety_order_volume_scale = safe_float(form.get('safety_order_volume_scale'), 1.5, min_val=1.0, max_val=5.0)

    elif strat_type == 'REBALANCE':
        thresh = safe_float(form.get('rebalance_threshold'), -1.0)
        if thresh <= 0:
            return False, 'Rebalance Threshold must be greater than 0.'

        rebal_scope = (form.get('rebalance_scope') or '').strip().lower()
        raw_basket = (form.get('rebalance_basket') or '').strip()

        if rebal_scope == 'basket' or (rebal_scope != 'single' and raw_basket):
            basket = parse_rebalance_basket(raw_basket)
            if len(basket) < 2:
                return False, 'Multi-Coin Fund requires at least 2 assets in the basket.'
            seen = set()
            for item in basket:
                if item['symbol'] in seen:
                    return False, f"Duplicate asset in basket: {item['symbol']}"
                seen.add(item['symbol'])
            total_pct = round(sum(item['target_pct'] for item in basket), 2)
            if abs(total_pct - 100.0) > 0.5:
                return False, f'Multi-Coin Fund total allocation must equal 100% (currently {total_pct}%).'

            strat.rebalance_basket = json.dumps(basket, separators=(',', ':'))
            non_thb = [b for b in basket if b['symbol'] != 'THB']
            if non_thb:
                strat.symbol = non_thb[0]['symbol']
                strat.target_percent = non_thb[0]['target_pct']
            else:
                strat.target_percent = 100.0
        else:
            tgt_pct = safe_float(form.get('target_percent'), -1.0)
            if tgt_pct <= 0 or tgt_pct > 100:
                return False, 'Target Allocation must be between 0.1% and 100%.'
            strat.target_percent = tgt_pct
            strat.rebalance_basket = ''

        strat.rebalance_threshold = thresh
        mode = form.get('rebalance_mode', 'percent')
        strat.rebalance_mode = mode if mode in ('percent', 'amount') else 'percent'

        budget_raw = form.get('budget')
        if budget_raw is not None and str(budget_raw).strip() != '':
            budget_val = safe_float(budget_raw, 0.0, min_val=0.0)
            strat.budget = budget_val if budget_val > 0 else None
            if is_new and budget_val > 0:
                strat.current_cash_qty = budget_val
                strat.current_asset_qty = 0.0
        else:
            strat.budget = None

    elif strat_type == 'VALUE_AVG':
        trade_size = safe_float(form.get('dca_amount'), 0.0, min_val=0.0)
        if trade_size < 10:
            return False, 'Base Buy Amount must be at least 10 THB.'
        strat.dca_amount = trade_size
        strat.timeframe = form.get('timeframe') or '1D'
        strat.period_1 = safe_int(form.get('period_1'), 50, min_val=5, max_val=300)
        strat.buy_threshold = safe_float(form.get('buy_threshold'), 10.0, min_val=0.0, max_val=100.0)

    elif strat_type == 'GRID':
        trade_size = safe_float(form.get('dca_amount'), 0.0, min_val=0.0)
        budget_raw = form.get('budget')
        budget_val = safe_float(budget_raw, 0.0, min_val=0.0) if budget_raw not in (None, '') else 0.0
        grid_lower = safe_float(form.get('grid_lower'), 0.0, min_val=0.0)
        grid_upper = safe_float(form.get('grid_upper'), 0.0, min_val=0.0)
        grid_levels = safe_int(form.get('grid_levels'), 5, min_val=2, max_val=100)

        if trade_size < 10 and (budget_val / grid_levels) < 10:
            return False, 'Order Size per Grid (or Budget / Levels) must be at least 10 THB.'
        if grid_lower <= 0 or grid_upper <= grid_lower:
            return False, 'Grid Upper Price must be greater than Grid Lower Price (> 0).'

        strat.dca_amount = trade_size if trade_size > 0 else round(budget_val / grid_levels, 2)
        strat.budget = budget_val if budget_val > 0 else None
        strat.grid_lower = grid_lower
        strat.grid_upper = grid_upper
        strat.grid_levels = grid_levels
        strat.timeframe = form.get('timeframe') or '60'

    elif strat_type == 'CDC_ACTION_ZONE':
        strat.timeframe = form.get('timeframe') or '1D'
        cdc_amt = form.get('cdc_amount')
        if cdc_amt is not None and str(cdc_amt).strip() != '':
            strat.dca_amount = safe_float(cdc_amt, 0.0, min_val=0.0)
        else:
            strat.dca_amount = safe_float(form.get('dca_amount'), 0.0, min_val=0.0)

    elif strat_type in ('RSI', 'RSI_SCALP'):
        trade_size = safe_float(form.get('dca_amount'), 0.0, min_val=0.0)
        if trade_size < 10:
            return False, 'Trade Size must be at least 10 THB.'
        strat.dca_amount = trade_size
        strat.timeframe = form.get('timeframe') or '60'
        strat.period_1 = safe_int(form.get('period_1'), 14, min_val=2, max_val=100)
        strat.period_2 = safe_int(form.get('period_2'), 50, min_val=5, max_val=300)
        strat.buy_threshold = safe_float(form.get('buy_threshold'), 30.0, min_val=5.0, max_val=60.0)
        strat.sell_threshold = safe_float(form.get('sell_threshold'), 70.0, min_val=40.0, max_val=95.0)
        if strat.buy_threshold >= strat.sell_threshold:
            return False, 'RSI Buy Threshold must be lower than Sell Threshold.'

    elif strat_type in ('TREND_EMA', 'EMA_CROSS'):
        trade_size = safe_float(form.get('dca_amount'), 0.0, min_val=0.0)
        if trade_size < 10:
            return False, 'Trade Size must be at least 10 THB.'
        strat.dca_amount = trade_size
        strat.timeframe = form.get('timeframe') or '240'
        p1 = safe_int(form.get('period_1'), 20, min_val=2, max_val=200)
        p2 = safe_int(form.get('period_2'), 50, min_val=3, max_val=400)
        if p1 >= p2:
            return False, 'Fast EMA period must be smaller than Slow EMA period.'
        strat.period_1 = p1
        strat.period_2 = p2

    elif strat_type in ('BREAKOUT', 'BB'):
        trade_size = safe_float(form.get('dca_amount'), 0.0, min_val=0.0)
        if trade_size < 10:
            return False, 'Trade Size must be at least 10 THB.'
        strat.dca_amount = trade_size
        strat.timeframe = form.get('timeframe') or '15'
        strat.period_1 = safe_int(form.get('period_1'), 20, min_val=5, max_val=200)
        strat.buy_threshold = safe_float(form.get('buy_threshold'), 2.0, min_val=0.5, max_val=5.0)

    elif strat_type == 'MOMENTUM':
        trade_size = safe_float(form.get('dca_amount'), 0.0, min_val=0.0)
        if trade_size < 10:
            return False, 'Trade Size must be at least 10 THB.'
        strat.dca_amount = trade_size
        strat.timeframe = form.get('timeframe') or '15'
        strat.period_1 = safe_int(form.get('period_1'), 9, min_val=2, max_val=100)
        strat.period_2 = safe_int(form.get('period_2'), 21, min_val=3, max_val=200)
        strat.period_3 = safe_int(form.get('period_3'), 7, min_val=2, max_val=100)

    elif strat_type == 'LLM_AI':
        trade_size = safe_float(form.get('dca_amount'), 0.0, min_val=0.0)
        if trade_size < 10:
            return False, 'Trade Size must be at least 10 THB.'
        strat.dca_amount = trade_size
        strat.timeframe = form.get('timeframe') or '60'
        strat.ai_confidence_min = safe_float(form.get('ai_confidence_min'), 70.0, min_val=50.0, max_val=99.0)
        strat.ai_model = (form.get('ai_model') or 'openai/gpt-oss-120b').strip()[:64]

    elif strat_type == 'CUSTOM':
        from app.custom_rules import dumps_ruleset, ruleset_is_valid
        trade_size = safe_float(form.get('dca_amount'), 0.0, min_val=0.0)
        if trade_size < 10:
            return False, 'Trade Size must be at least 10 THB.'
        raw_rules = form.get('custom_rules_json') or form.get('custom_rules') or ''
        if not ruleset_is_valid(raw_rules):
            return False, 'กรุณาตั้งกฎซื้อหรือขายอย่างน้อย 1 ข้อ'
        strat.dca_amount = trade_size
        strat.timeframe = form.get('timeframe') or '60'
        strat.custom_rules_json = dumps_ruleset(raw_rules)

    elif strat_type in ('MACD_TREND', 'MACD'):
        trade_size = safe_float(form.get('dca_amount'), 0.0, min_val=0.0)
        if trade_size < 10:
            return False, 'Trade Size must be at least 10 THB.'
        strat.dca_amount = trade_size
        strat.timeframe = form.get('timeframe') or '60'
        strat.period_1 = safe_int(form.get('period_1'), 12, min_val=2, max_val=100)
        strat.period_2 = safe_int(form.get('period_2'), 26, min_val=3, max_val=200)
        strat.period_3 = safe_int(form.get('period_3'), 9, min_val=2, max_val=100)

    else:
        return False, f'Unsupported strategy type: {strat_type}'

    return True, None


@bp.route('/api/app-version')
def api_app_version():
    """Public endpoint for Android/iOS apps to check latest version & Play Store update URL."""
    from app.playstore_api import get_playstore_config
    cfg = get_playstore_config()
    return jsonify({
        'ok': True,
        'package_name': cfg['package_name'],
        'latest_version_name': cfg['latest_version_name'],
        'latest_version_code': cfg['latest_version_code'],
        'min_supported_version_code': cfg['min_version_code'],
        'play_store_url': cfg['play_store_url'],
        'release_notes_th': cfg['release_notes'] or 'อัปเดตประสิทธิภาพและฟีเจอร์ล่าสุดของ Stupid Bot',
    }), 200


@bp.route('/.well-known/assetlinks.json')
def android_assetlinks():
    payload = [
        {
            'relation': ['delegate_permission/common.handle_all_urls'],
            'target': {
                'namespace': 'android_app',
                'package_name': 'com.quehome.bitkubbot',
                'sha256_cert_fingerprints': [
                    '15:35:7B:B9:E4:FD:05:D0:F2:22:B5:6B:D4:EA:C5:F2:86:4A:E9:11:25:A7:50:E1:97:00:96:A7:27:86:01:20'
                ],
            },
        }
    ]
    return jsonify(payload), 200


@bp.route('/privacy')
def privacy_policy():
    return render_template('privacy.html')


@bp.route('/terms')
def terms_of_service():
    return render_template('terms.html')


def _download_page_context(tester_result=None, tester_email=''):
    from app.playstore_api import get_playstore_config

    cfg = get_playstore_config()
    prefill_email = tester_email
    prefill_name = ''
    if current_user.is_authenticated:
        prefill_email = prefill_email or (getattr(current_user, 'email', '') or '')
        prefill_name = getattr(current_user, 'display_name', '') or getattr(current_user, 'username', '') or ''
    return {
        'playstore': cfg,
        'tester_result': tester_result,
        'tester_email': prefill_email,
        'tester_name': prefill_name,
    }


@bp.route('/download')
def download_app():
    return render_template('download.html', **_download_page_context())


@bp.route('/download/tester', methods=['POST'])
def download_tester_signup():
    from app.android_testers import (
        is_google_email,
        is_valid_email,
        normalize_email,
        public_status_message,
        status_label,
        upsert_tester_signup,
    )
    from app.auth import check_rate_limit
    from app.models import AndroidTesterSignup

    honeypot = (request.form.get('website') or '').strip()
    email = normalize_email(request.form.get('email'))
    display_name = (request.form.get('display_name') or '').strip()[:80]
    note = (request.form.get('note') or '').strip()[:240]
    ip = request.remote_addr or 'unknown'

    if honeypot:
        return render_template(
            'download.html',
            **_download_page_context(
                tester_result={
                    'ok': True,
                    'created': True,
                    'email': email or 'your-email@gmail.com',
                    'status': 'NEW',
                    'status_label': status_label('NEW'),
                    'message': public_status_message('NEW'),
                    'is_google_email': True,
                },
                tester_email=email,
            ),
        )

    try:
        if not check_rate_limit('android_tester_signup', ip, limit=8, window_sec=600):
            flash('ส่งคำขอบ่อยเกินไป กรุณารอสักครู่แล้วลองใหม่', 'warning')
            return redirect(url_for('main.download_app') + '#tester')
    except Exception:
        pass

    if not is_valid_email(email):
        flash('กรุณากรอก Gmail หรืออีเมลให้ถูกต้อง เช่น name@gmail.com', 'danger')
        return redirect(url_for('main.download_app') + '#tester')

    from sqlalchemy.exc import IntegrityError
    row, created = upsert_tester_signup(
        email=email,
        display_name=display_name,
        note=note,
        ip=ip,
        user_agent=request.headers.get('User-Agent') or '',
        source='download',
    )
    try:
        db.session.add(row)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        created = False
    saved = AndroidTesterSignup.query.filter_by(email=email).first() or row
    log_audit_event(
        current_user.id if current_user.is_authenticated else None,
        'ANDROID_TESTER_SIGNUP',
        f'email={email} created={int(created)} google={int(is_google_email(email))}',
        ip,
    )
    if created:
        try:
            from app.notify import notify_admins
            notify_admins(
                'NEW_TESTER',
                f'มีผู้สมัครทดสอบแอป Android ใหม่: {saved.email}',
                target_url='/admin#testers',
            )
        except Exception:
            pass
        try:
            from app.mailer import is_gmail_configured, send_android_tester_status_email
            if is_gmail_configured():
                send_android_tester_status_email(saved)
        except Exception:
            pass
    return render_template(
        'download.html',
        **_download_page_context(
            tester_result={
                'ok': True,
                'created': created,
                'email': saved.email,
                'status': saved.status or 'NEW',
                'status_label': status_label(saved.status),
                'message': public_status_message(saved.status),
                'is_google_email': bool(saved.is_google_email),
            },
            tester_email=saved.email,
        ),
    )


@bp.route('/download/tester/status', methods=['POST'])
def download_tester_status():
    from app.android_testers import (
        is_valid_email,
        normalize_email,
        public_status_message,
        status_label,
    )
    from app.auth import check_rate_limit
    from app.models import AndroidTesterSignup

    email = normalize_email(request.form.get('email'))
    ip = request.remote_addr or 'unknown'
    try:
        if not check_rate_limit('android_tester_status', ip, limit=20, window_sec=600):
            flash('เช็กสถานะบ่อยเกินไป กรุณารอสักครู่แล้วลองใหม่', 'warning')
            return redirect(url_for('main.download_app') + '#tester-status')
    except Exception:
        pass

    if not is_valid_email(email):
        flash('กรุณากรอกอีเมลที่ใช้สมัครทดลองแอป', 'danger')
        return redirect(url_for('main.download_app') + '#tester-status')

    row = AndroidTesterSignup.query.filter_by(email=email).first()
    if row is None:
        result = {
            'ok': False,
            'created': False,
            'email': email,
            'status': '',
            'status_label': 'ยังไม่พบรายชื่อ',
            'message': 'ยังไม่พบอีเมลนี้ในรายชื่อผู้ทดสอบ กรอกแบบฟอร์มด้านบนเพื่อสมัคร',
            'is_google_email': False,
        }
    else:
        result = {
            'ok': True,
            'created': False,
            'email': row.email,
            'status': row.status or 'NEW',
            'status_label': status_label(row.status),
            'message': public_status_message(row.status),
            'is_google_email': bool(row.is_google_email),
        }
    return render_template(
        'download.html',
        **_download_page_context(tester_result=result, tester_email=email),
    )


@bp.route('/download/android.apk')
def download_android_apk():
    from app.playstore_api import get_playstore_config

    cfg = get_playstore_config()
    return redirect(cfg.get('opt_in_url') or 'https://play.google.com/apps/testing/com.quehome.bitkubbot')


@bp.route('/health')
def health():
    try:
        db.session.execute(text('SELECT 1'))
        sched_sec = None
        try:
            from app.scheduler import get_scheduler_last_run_sec_ago
            sched_sec = get_scheduler_last_run_sec_ago()
        except Exception:
            pass
        gw_status = 'unconfigured'
        try:
            from app.db_gateway import is_gateway_configured, gateway_health
            if is_gateway_configured():
                gw_status = 'ok' if gateway_health().get('ok') else 'degraded'
        except Exception:
            gw_status = 'error'
        return {
            'status': 'ok',
            'app': 'Stupid Bot',
            'db': 'ok',
            'db_gateway': gw_status,
            'scheduler_last_run_sec_ago': sched_sec,
        }, 200
    except Exception:
        return {'status': 'error', 'app': 'Stupid Bot', 'db': 'error'}, 503


@bp.route('/')
def index():
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))
    return render_template('login.html')


@bp.route('/dashboard')
@login_required
def dashboard():
    try:
        sync_transactions(current_user)
    except Exception as e:
        print(f"Sync skipped: {e}")

    settings_list = TradeSettings.query.filter_by(user_id=current_user.id).all()
    history_rows, history_meta = _build_paginated_trades(
        current_user.id, exclude_manual=False, page=1, per_page=10
    )
    history = history_rows
    transactions = (
        TransactionHistory.query.filter_by(user_id=current_user.id)
        .order_by(TransactionHistory.timestamp.desc())
        .limit(30)
        .all()
    )

    active_bots_count = sum(1 for s in settings_list if s.is_active)
    paper_bots_count = sum(1 for s in settings_list if s.is_active and getattr(s, 'paper_mode', False))

    total_balance = 0.0
    asset_breakdown = {}
    chart_labels = []
    chart_data = []
    available_symbols = list(DEFAULT_SYMBOLS)
    symbol_prices = {}
    api_warning = None
    api_connected = False
    tickers = {}

    client = get_client(current_user)
    if client:
        try:
            balances_resp = client.get_balances()
            tickers = client.get_ticker() or {}

            if isinstance(tickers, dict) and 'error' not in tickers:
                available_symbols = extract_available_symbols(tickers)
                symbol_prices = extract_symbol_prices(tickers, available_symbols)
            elif isinstance(tickers, dict) and tickers.get('error'):
                api_warning = 'Could not load live market prices. Check your connection or API keys.'

            if isinstance(balances_resp, dict) and balances_resp.get('error') == 0 and 'result' in balances_resp:
                api_connected = True
                raw_balances = balances_resp['result'] or {}
                portfolio_items = []

                for symbol, bal in raw_balances.items():
                    if not isinstance(bal, dict):
                        continue
                    amount = safe_float(bal.get('available', 0)) + safe_float(bal.get('reserved', 0))
                    if amount > 0:
                        if symbol == 'THB':
                            current_val = amount
                            unit_price = 1.0
                        else:
                            unit_price = resolve_ticker_price(tickers, symbol)
                            current_val = amount * unit_price

                        total_balance += current_val
                        portfolio_items.append({
                            'symbol': symbol,
                            'amount': amount,
                            'price': unit_price,
                            'value': current_val,
                        })

                portfolio_items.sort(key=lambda x: x['value'], reverse=True)

                other_value = 0.0
                for item in portfolio_items:
                    item['percent'] = (item['value'] / total_balance * 100.0) if total_balance > 0 else 0.0
                    asset_breakdown[item['symbol']] = item

                    if item['value'] >= 10 and len(chart_labels) < 7:
                        chart_labels.append(item['symbol'])
                        chart_data.append(round(item['value'], 2))
                    elif item['value'] > 0:
                        other_value += item['value']

                if other_value > 0:
                    if not chart_labels:
                        # Include top items even if small
                        for item in portfolio_items[:6]:
                            chart_labels.append(item['symbol'])
                            chart_data.append(round(item['value'], 2))
                    elif other_value >= 1:
                        chart_labels.append('Other')
                        chart_data.append(round(other_value, 2))

                # Log portfolio snapshot at most once per hour
                last_log = (
                    PortfolioLog.query.filter_by(user_id=current_user.id)
                    .order_by(PortfolioLog.timestamp.desc())
                    .first()
                )
                should_log = (
                    last_log is None
                    or (datetime.utcnow() - last_log.timestamp).total_seconds() > 3600
                )
                if should_log and should_record_portfolio_snapshot(total_balance, last_log.total_balance_thb if last_log else None):
                    try:
                        new_log = PortfolioLog(user_id=current_user.id, total_balance_thb=total_balance)
                        db.session.add(new_log)
                        db.session.commit()
                    except Exception:
                        db.session.rollback()
            elif isinstance(balances_resp, dict) and balances_resp.get('error'):
                err_msg = balances_resp.get('message') or f"Error {balances_resp.get('error')}"
                api_warning = f'Could not load wallet balance ({err_msg}). Check your API keys in Settings.'
        except Exception as e:
            print(f"Error fetching dashboard data: {e}")
            traceback.print_exc()
            api_warning = 'Failed to connect to Bitkub API. Please try again shortly.'
    else:
        api_warning = 'เชื่อมต่อ Bitkub API Keys ในหน้าตั้งค่าเพื่อดูพอร์ตและเปิดใช้งานบอทอัตโนมัติ'
        try:
            public_tickers = BitkubClient('', '').get_ticker()
            if isinstance(public_tickers, dict) and 'error' not in public_tickers:
                tickers = public_tickers
                available_symbols = extract_available_symbols(public_tickers)
                symbol_prices = extract_symbol_prices(public_tickers, available_symbols)
        except Exception:
            pass

    # Phase 3: Paper Simulation Wallet, Per-Bot PnL & Market Opportunity Radar
    paper_wallet = {
        'thb': float(getattr(current_user, 'paper_thb', 100000.0) or 100000.0),
        'holdings': {},
        'total_value_thb': float(getattr(current_user, 'paper_thb', 100000.0) or 100000.0),
        'initial_thb': 100000.0,
        'pnl_thb': 0.0,
        'pnl_pct': 0.0,
    }
    bot_pnl = {
        'per_bot': {},
        'totals': {
            'total_invested_thb': 0.0,
            'total_value_thb': 0.0,
            'total_pnl_thb': 0.0,
            'total_pnl_pct': 0.0,
            'active_bots': active_bots_count,
            'profitable_bots': 0,
            'best_bot_name': '-',
            'best_bot_pnl_thb': 0.0,
        },
    }
    opportunities = {'top_gainers': [], 'dip_watch': []}
    try:
        from app.trading import get_paper_wallet, calculate_bot_pnl_summary, get_market_opportunities
        paper_wallet = get_paper_wallet(current_user, tickers)
        bot_pnl = calculate_bot_pnl_summary(current_user.id, tickers)
        opportunities = get_market_opportunities(tickers, limit=6)
    except Exception as e:
        print(f"Analytics helper warning: {e}")

    # Normalize near-zero negative floats so templates never display "-0" or "+-0.00%"
    def _clean_zero(v, eps=0.005):
        fv = safe_float(v, 0.0)
        return 0.0 if abs(fv) < eps else fv

    if isinstance(paper_wallet, dict):
        paper_wallet['pnl_thb'] = _clean_zero(paper_wallet.get('pnl_thb'), eps=0.005)
        paper_wallet['pnl_pct'] = _clean_zero(paper_wallet.get('pnl_pct'), eps=0.005)
    if isinstance(bot_pnl, dict) and isinstance(bot_pnl.get('totals'), dict):
        bt = bot_pnl['totals']
        bt['total_pnl_thb'] = _clean_zero(bt.get('total_pnl_thb'), eps=0.005)
        bt['total_pnl_pct'] = _clean_zero(bt.get('total_pnl_pct'), eps=0.005)
        bt['best_bot_pnl_thb'] = _clean_zero(bt.get('best_bot_pnl_thb'), eps=0.005)

    now = datetime.utcnow()
    pnl_logs = (
        PortfolioLog.query.filter_by(user_id=current_user.id)
        .order_by(PortfolioLog.timestamp.asc())
        .all()
    )
    thb_cashflows = (
        TransactionHistory.query.filter_by(user_id=current_user.id, currency='THB')
        .order_by(TransactionHistory.timestamp.asc())
        .all()
    )
    pnls = {
        'day': compute_portfolio_pnl(total_balance, pnl_logs, now, 1, cashflows=thb_cashflows),
        'week': compute_portfolio_pnl(total_balance, pnl_logs, now, 7, cashflows=thb_cashflows),
        'month': compute_portfolio_pnl(total_balance, pnl_logs, now, 30, cashflows=thb_cashflows),
        'year': compute_portfolio_pnl(total_balance, pnl_logs, now, 365, is_all_time=True, cashflows=thb_cashflows),
    }

    coin_count = sum(
        1 for sym, item in asset_breakdown.items()
        if sym != 'THB' and safe_float(item.get('value'), 0.0) >= 1.0
    )
    dust_count = sum(
        1 for sym, item in asset_breakdown.items()
        if sym != 'THB' and 0.0 < safe_float(item.get('value'), 0.0) < 1.0
    )
    has_thb_cash = safe_float((asset_breakdown.get('THB') or {}).get('amount'), 0.0) >= 1.0

    # Build Portfolio Performance time series for Area Chart
    recent_logs = (
        PortfolioLog.query.filter_by(user_id=current_user.id)
        .order_by(PortfolioLog.timestamp.desc())
        .limit(24)
        .all()
    )
    recent_logs.reverse()

    perf_labels = []
    perf_data = []
    if recent_logs:
        span_days = (recent_logs[-1].timestamp - recent_logs[0].timestamp).days
        fmt = '%d %b' if span_days >= 3 else '%d %b %H:%M'
        for log in recent_logs:
            perf_labels.append((log.timestamp + timedelta(hours=7)).strftime(fmt))
            perf_data.append(round(safe_float(log.total_balance_thb), 2))
        # Append live point if notably newer than last logged snapshot
        if api_connected and (now - recent_logs[-1].timestamp).total_seconds() > 120:
            perf_labels.append('Now')
            perf_data.append(round(total_balance, 2))
    elif total_balance > 0:
        perf_labels = ['Now']
        perf_data = [round(total_balance, 2)]

    wallet_summary = {'wallet_cards': [], 'total_vault_thb': 0.0, 'total_locked_thb': 0.0}
    try:
        from app.wallets import get_user_wallets_summary
        thb_item = asset_breakdown.get('THB', {})
        bitkub_thb_val = thb_item.get('amount') if isinstance(thb_item, dict) else None
        wallet_summary = get_user_wallets_summary(current_user.id, bitkub_thb=bitkub_thb_val, tickers=tickers)
    except Exception:
        pass

    has_post = False
    try:
        from app.models import SocialPost
        has_post = SocialPost.query.filter_by(user_id=current_user.id).first() is not None
    except Exception:
        has_post = False
    has_sim_or_bot = bool(len(settings_list) > 0 or len(history) > 0)
    has_api_or_line = bool(
        (current_user.bitkub_api_key and current_user.bitkub_api_secret)
        or (getattr(current_user, 'line_user_id', '') or '').strip()
    )
    onboarding = {
        'has_sim_or_bot': has_sim_or_bot,
        'has_api_or_line': has_api_or_line,
        'has_post': has_post,
        'completed_count': int(has_sim_or_bot) + int(has_api_or_line) + int(has_post),
    }

    return render_template(
        'dashboard.html',
        settings=settings_list,
        active_bots_count=active_bots_count,
        paper_bots_count=paper_bots_count,
        history=history,
        history_meta=history_meta,
        transactions=transactions,
        assets=asset_breakdown,
        coin_count=coin_count,
        dust_count=dust_count,
        has_thb_cash=has_thb_cash,
        total_balance=total_balance,
        chart_labels=chart_labels,
        chart_data=chart_data,
        perf_labels=perf_labels,
        perf_data=perf_data,
        pnls=pnls,
        paper_wallet=paper_wallet,
        bot_pnl=bot_pnl,
        opportunities=opportunities,
        wallet_summary=wallet_summary,
        available_symbols=available_symbols,
        symbol_prices=symbol_prices,
        api_warning=api_warning,
        api_connected=api_connected,
        onboarding=onboarding,
    )


@bp.route('/paper/reset', methods=['POST'])
@login_required
def reset_paper():
    try:
        from app.trading import reset_paper_wallet
        reset_paper_wallet(current_user, 100000.0)
    except Exception:
        db.session.rollback()
        try:
            current_user.paper_thb = 100000.0
            current_user.paper_holdings_json = '{}'
            db.session.commit()
        except Exception:
            db.session.rollback()
    flash('รีเซ็ตพอร์ตจำลองเป็น ฿100,000 เรียบร้อยแล้ว', 'success')
    return redirect(url_for('main.dashboard'))


@bp.route('/manual_trade', methods=['POST'])
@login_required
def manual_trade():
    from app.trading import PAPER_FEE_RATE, to_order_symbol
    raw_symbol = (request.form.get('symbol') or 'BTC_THB').strip().upper()[:20]
    symbol = to_order_symbol(raw_symbol)
    if not symbol or symbol == 'THB_THB':
        flash('Invalid trading pair symbol.', 'danger')
        return redirect(url_for('main.dashboard'))
    side = (request.form.get('side') or '').strip().upper()
    amount = safe_float(request.form.get('amount'), 0.0, min_val=0.0, max_val=100000000.0)
    trade_mode = (request.form.get('trade_mode') or 'live').strip().lower()

    if side not in ('BUY', 'SELL'):
        flash('Invalid trade side. Choose BUY or SELL.', 'danger')
        return redirect(url_for('main.dashboard'))

    if amount <= 0:
        flash('Trade amount must be greater than 0.', 'danger')
        return redirect(url_for('main.dashboard'))

    if side == 'BUY' and amount < 10:
        flash('ยอดซื้อขั้นต่ำบน Bitkub คือ 10 บาท', 'warning')
        return redirect(url_for('main.dashboard'))

    if trade_mode == 'paper':
        try:
            tickers = BitkubClient('', '').get_ticker()
            price = resolve_ticker_price(tickers, symbol)
            if price <= 0:
                flash(f'ไม่พบราคาตลาดล่าสุดสำหรับ {symbol}', 'danger')
                return redirect(url_for('main.dashboard'))
            from app.trading import execute_paper_trade
            res = execute_paper_trade(
                current_user,
                symbol,
                side,
                amount,
                price,
                strategy_label='[PAPER] Manual',
            )
            if res.get('ok'):
                flash(f'[จำลอง] {side} {symbol} สำเร็จที่ ฿{price:,.2f}', 'success')
            else:
                flash(res.get('message') or res.get('error') or 'ไม่สามารถส่งคำสั่งจำลองได้', 'warning')
        except Exception as e:
            db.session.rollback()
            flash(f'Simulation Error: {str(e)}', 'danger')
        return redirect(url_for('main.dashboard'))

    client = get_client(current_user)
    if not client:
        flash('API Key missing or invalid. Please configure your keys in Settings.', 'danger')
        return redirect(url_for('main.dashboard'))

    try:
        tickers = client.get_ticker()
        price = resolve_ticker_price(tickers, symbol)

        if side == 'SELL' and price <= 0:
            flash(f'ไม่พบราคาตลาดล่าสุดสำหรับ {symbol} ไม่สามารถส่งคำสั่งขายได้', 'danger')
            return redirect(url_for('main.dashboard'))
        if side == 'SELL' and (amount * price) < 10:
            flash('Estimated SELL value is below Bitkub minimum (10 THB).', 'warning')
            return redirect(url_for('main.dashboard'))

        if side == 'BUY':
            response = client.place_bid(symbol, amount, 0, 'market')
        else:
            response = client.place_ask(symbol, amount, 0, 'market')

        if isinstance(response, dict) and response.get('error') == 0:
            res_obj = response.get('result') if isinstance(response.get('result'), dict) else {}
            fill_fee = safe_float(res_obj.get('fee'), 0.0, min_val=0.0)
            fill_rat = safe_float(res_obj.get('rat'), 0.0, min_val=0.0)
            fill_rec = safe_float(res_obj.get('rec'), 0.0, min_val=0.0)
            fill_amt = safe_float(res_obj.get('amt'), 0.0, min_val=0.0)
            eff_price = fill_rat if fill_rat > 0 else price
            if side == 'BUY':
                cost = fill_amt if fill_amt > 0 else amount
                eff_fee = fill_fee if fill_fee > 0 else round(cost * PAPER_FEE_RATE, 4)
                coin_amt = fill_rec if fill_rec > 0 else (max(0.0, cost - eff_fee) / eff_price if eff_price > 0 else 0.0)
                gross_val = cost
                net_val = max(0.0, cost - eff_fee)
            else:
                coin_amt = fill_amt if fill_amt > 0 else amount
                gross_val = (coin_amt * eff_price) if (coin_amt > 0 and eff_price > 0) else 0.0
                eff_fee = fill_fee if fill_fee > 0 else round(gross_val * PAPER_FEE_RATE, 4)
                cost = fill_rec if fill_rec > 0 else max(0.0, gross_val - eff_fee)
                net_val = cost

            t = TradeHistory(
                user_id=current_user.id,
                symbol=symbol,
                side=side,
                price=eff_price,
                amount=coin_amt,
                cost=cost,
                fee=eff_fee,
                gross_cost=round(gross_val, 4),
                net_cost=round(net_val, 4),
                fee_thb=round(eff_fee, 4),
                is_paper=False,
                strategy_label='Manual-Web',
                timestamp=datetime.utcnow(),
            )
            db.session.add(t)
            db.session.commit()
            flash(f'Order {side} {symbol} executed successfully!', 'success')
        else:
            err_code = response.get('error', 'Unknown') if isinstance(response, dict) else 'Invalid response'
            err_msg = response.get('message', '') if isinstance(response, dict) else ''
            detail = f' ({err_msg})' if err_msg else ''
            flash(f'Order failed. Error Code: {err_code}{detail}', 'danger')
    except Exception as e:
        db.session.rollback()
        flash(f'System Error: {str(e)}', 'danger')

    return redirect(url_for('main.dashboard'))


@bp.route('/api/test-connection', methods=['GET', 'POST'])
@login_required
def test_connection():
    """Live-test Bitkub API connection using submitted or saved credentials."""
    api_key = None
    api_secret = None

    if request.method == 'POST':
        payload = request.get_json(silent=True) or request.form
        if payload:
            submitted_key = (payload.get('api_key') or '').strip()
            submitted_secret = (payload.get('api_secret') or '').strip()
            if submitted_key:
                api_key = submitted_key
            if submitted_secret:
                api_secret = submitted_secret
            elif submitted_key and submitted_key != (current_user.bitkub_api_key or ''):
                return jsonify({
                    'ok': False,
                    'connected': False,
                    'error': 'API Secret is required when testing a new API Key.',
                    'message': 'Please provide the matching API Secret for this API Key.',
                }), 200

    api_key = api_key or current_user.bitkub_api_key
    api_secret = api_secret or current_user.bitkub_api_secret

    if not api_key or not api_secret:
        return jsonify({
            'ok': False,
            'connected': False,
            'error': 'API Key and Secret are required.',
            'message': 'No API credentials configured yet.',
        }), 200

    try:
        client = BitkubClient(api_key, api_secret)
        resp = client.get_balances(use_cache=False)
        if isinstance(resp, dict) and resp.get('error') == 0 and isinstance(resp.get('result'), dict):
            result = resp['result']
            non_zero = sum(
                1 for b in result.values()
                if isinstance(b, dict) and (safe_float(b.get('available')) + safe_float(b.get('reserved'))) > 0
            )
            return jsonify({
                'ok': True,
                'connected': True,
                'non_zero_assets': non_zero,
                'total_currencies': len(result),
                'message': f'Connected to Bitkub API ({non_zero} active asset{"s" if non_zero != 1 else ""} found)',
            }), 200

        err_code = resp.get('error', -1) if isinstance(resp, dict) else -1
        err_msg = resp.get('message', 'Authentication or API error') if isinstance(resp, dict) else 'Invalid response'
        return jsonify({
            'ok': False,
            'connected': False,
            'code': err_code,
            'error': f'{err_msg} (code {err_code})',
            'message': f'Connection failed: {err_msg} (code {err_code})',
        }), 200
    except Exception as e:
        return jsonify({
            'ok': False,
            'connected': False,
            'error': str(e),
            'message': f'Connection error: {str(e)}',
        }), 200


@bp.route('/settings', methods=['GET', 'POST'])
@login_required
def settings():
    if request.method == 'POST':
        action = (request.form.get('action') or '').strip().lower()
        form_section = (request.form.get('form_section') or 'api_keys').strip().lower()

        if action == 'clear_keys' or form_section == 'clear_keys':
            current_user.bitkub_api_key = ''
            current_user.bitkub_api_secret = ''
            db.session.commit()
            try:
                log_audit_event(current_user.id, 'API_KEY_CLEAR', 'Disconnected and cleared Bitkub API keys', request.remote_addr)
            except Exception:
                pass
            flash('ลบและตัดการเชื่อมต่อ Bitkub API Key เรียบร้อยแล้ว', 'info')
            return redirect(url_for('main.settings'))

        if form_section == 'account':
            display_name = (request.form.get('display_name') or '').strip()[:80]
            email = (request.form.get('email') or '').strip()[:120]
            is_public = request.form.get('is_public_profile') in ('1', 'on', 'true', 'yes')
            if email and '@' not in email:
                flash('รูปแบบอีเมลไม่ถูกต้อง', 'danger')
                return redirect(url_for('main.settings') + '#account')
            if hasattr(current_user, 'display_name'):
                current_user.display_name = display_name or current_user.username
            if hasattr(current_user, 'email'):
                current_user.email = email
            if hasattr(current_user, 'is_public_profile'):
                current_user.is_public_profile = is_public
            db.session.commit()
            flash(f'บันทึกข้อมูลส่วนตัวของบัญชี @{current_user.username} เรียบร้อยแล้ว', 'success')
            return redirect(url_for('main.settings') + '#account')

        if form_section == 'delete_account':
            pw = request.form.get('delete_password') or ''
            if not current_user.check_password(pw):
                flash('รหัสผ่านไม่ถูกต้อง ไม่สามารถลบบัญชีได้', 'danger')
                return redirect(url_for('main.settings') + '#account')
            if current_user.is_admin:
                flash('บัญชีผู้ดูแลระบบไม่สามารถลบบัญชีด้วยตนเองได้ กรุณาโอนสิทธิ์ก่อน', 'warning')
                return redirect(url_for('main.settings') + '#account')
            uid = current_user.id
            from flask_login import logout_user
            from app.models import (
                AndroidTesterSignup, AuditLog, BotReview, ChatMessage, ContentReport,
                CreditTransaction, PostBookmark, PostComment, PostReaction, PriceAlert,
                SmartTrade, SocialNotification, SocialPost, UserBlock, UserFollow,
                WalletAccount, WalletDcaRule, WalletTransfer, WebhookLog,
            )
            try:
                AndroidTesterSignup.query.filter_by(matched_user_id=uid).update({'matched_user_id': None}, synchronize_session=False)
                for model_cls, col in (
                    (TradeSettings, 'user_id'), (TradeHistory, 'user_id'), (TransactionHistory, 'user_id'),
                    (PortfolioLog, 'user_id'), (WalletDcaRule, 'user_id'), (WalletTransfer, 'user_id'),
                    (WalletAccount, 'user_id'), (SmartTrade, 'user_id'), (PriceAlert, 'user_id'),
                    (ChatMessage, 'user_id'), (WebhookLog, 'user_id'), (CreditTransaction, 'user_id'),
                    (BotReview, 'user_id'), (PostBookmark, 'user_id'), (PostReaction, 'user_id'),
                    (PostComment, 'user_id'), (SocialPost, 'user_id'),
                    (SocialNotification, 'user_id'), (SocialNotification, 'actor_id'),
                    (UserFollow, 'follower_id'), (UserFollow, 'following_id'),
                    (UserBlock, 'blocker_id'), (UserBlock, 'blocked_id'),
                    (ContentReport, 'reporter_id'), (PaymentOrder, 'user_id'), (AuditLog, 'user_id'),
                ):
                    model_cls.query.filter(getattr(model_cls, col) == uid).delete(synchronize_session=False)
                target_u = db.session.get(User, uid)
                if target_u is not None:
                    db.session.delete(target_u)
                db.session.commit()
            except Exception:
                db.session.rollback()
                flash('ไม่สามารถลบบัญชีได้ในขณะนี้ กรุณาลองใหม่หรือติดต่อผู้ดูแลระบบ', 'danger')
                return redirect(url_for('main.settings') + '#account')
            logout_user()
            flash('ลบบัญชีและข้อมูลส่วนตัวทั้งหมดออกจากระบบเรียบร้อยแล้ว', 'info')
            return redirect(url_for('auth.login'))

        if form_section == 'change_password':
            cur_pw = request.form.get('current_password') or ''
            new_pw = request.form.get('new_password') or ''
            confirm_pw = request.form.get('confirm_password') or ''
            if not current_user.check_password(cur_pw):
                flash('รหัสผ่านปัจจุบันไม่ถูกต้อง', 'danger')
                return redirect(url_for('main.settings') + '#account')
            from app.auth import password_policy_error
            pw_error = password_policy_error(new_pw)
            if pw_error:
                flash(pw_error, 'danger')
                return redirect(url_for('main.settings') + '#account')
            if new_pw != confirm_pw:
                flash('รหัสผ่านใหม่และการยืนยันไม่ตรงกัน', 'danger')
                return redirect(url_for('main.settings') + '#account')
            current_user.set_password(new_pw)
            if hasattr(current_user, 'session_version'):
                current_user.session_version = int(current_user.session_version or 1) + 1
                from flask import session as flask_session
                flask_session['_sv'] = current_user.session_version
            db.session.commit()
            try:
                log_audit_event(current_user.id, 'PASSWORD_CHANGE', 'User changed password from /settings', request.remote_addr)
            except Exception:
                pass
            flash('เปลี่ยนรหัสผ่านเรียบร้อยแล้ว (อุปกรณ์อื่นที่ล็อกอินอยู่จะถูกออกจากระบบอัตโนมัติ)', 'success')
            return redirect(url_for('main.settings') + '#account')

        if form_section == 'line_prefs':
            if action == 'unlink_line':
                current_user.line_user_id = ''
                current_user.line_link_code = ''
                current_user.line_link_expires_at = None
                db.session.commit()
                flash('ยกเลิกการเชื่อมต่อ LINE OA ของบัญชีคุณเรียบร้อยแล้ว', 'info')
                return redirect(url_for('main.settings') + '#alerts')
            current_user.line_notify_trades = request.form.get('line_notify_trades') in ('1', 'on', 'true', 'yes')
            current_user.line_notify_morning = request.form.get('line_notify_morning') in ('1', 'on', 'true', 'yes')
            current_user.line_notify_evening = request.form.get('line_notify_evening') in ('1', 'on', 'true', 'yes')
            db.session.commit()
            flash('บันทึกการตั้งค่าแจ้งเตือน LINE ส่วนตัวเรียบร้อยแล้ว', 'success')
            return redirect(url_for('main.settings') + '#alerts')

        if form_section == 'notify_channels':
            tg_token = (request.form.get('notify_telegram_token') or '').strip()
            tg_chat = (request.form.get('notify_telegram_chat_id') or '').strip()[:80]
            dc_hook = (request.form.get('notify_discord_webhook') or '').strip()
            if tg_token != '__KEEP__':
                current_user.notify_telegram_token = tg_token
            current_user.notify_telegram_chat_id = tg_chat
            if dc_hook != '__KEEP__':
                current_user.notify_discord_webhook = dc_hook
            db.session.commit()
            flash('บันทึกช่องทางแจ้งเตือน Telegram / Discord ส่วนตัวเรียบร้อยแล้ว', 'success')
            return redirect(url_for('main.settings') + '#alerts')

        if form_section == 'circuit_breaker':
            max_loss = safe_float(request.form.get('daily_max_loss_pct'), 0.0, min_val=0.0, max_val=50.0)
            if hasattr(current_user, 'daily_max_loss_pct'):
                current_user.daily_max_loss_pct = round(max_loss, 2)
                db.session.commit()
            if max_loss > 0:
                flash(f'บันทึก Global Circuit Breaker: หยุดซื้ออัตโนมัติเมื่อขาดทุนรายวันเกิน {max_loss:.1f}%', 'success')
            else:
                flash('ปิดการใช้งาน Global Circuit Breaker แล้ว (0%)', 'info')
            return redirect(url_for('main.settings'))

        api_key = (request.form.get('api_key') or '').strip()
        api_secret = (request.form.get('api_secret') or '').strip()

        if api_key and current_user.bitkub_api_key and api_key != current_user.bitkub_api_key and not api_secret:
            flash('กรุณากรอก API Secret ใหม่ควบคู่กับ API Key ใหม่', 'danger')
            return redirect(url_for('main.settings'))

        if api_key:
            current_user.bitkub_api_key = api_key
        elif not current_user.bitkub_api_key:
            flash('API Key cannot be empty.', 'danger')
            return redirect(url_for('main.settings'))

        if api_secret:
            current_user.bitkub_api_secret = api_secret
        elif not current_user.bitkub_api_secret:
            flash('API Secret is required when setting up for the first time.', 'danger')
            return redirect(url_for('main.settings'))

        if 'daily_max_loss_pct' in request.form and hasattr(current_user, 'daily_max_loss_pct'):
            current_user.daily_max_loss_pct = round(
                safe_float(request.form.get('daily_max_loss_pct'), 0.0, min_val=0.0, max_val=50.0), 2
            )

        db.session.commit()
        try:
            log_audit_event(current_user.id, 'API_KEY_UPDATE', 'Updated Bitkub API credentials', request.remote_addr)
        except Exception:
            pass
        flash('Bitkub API credentials saved securely.', 'success')
        return redirect(url_for('main.settings'))

    raw_key = current_user.bitkub_api_key or ''
    masked_key = f"{raw_key[:4]}••••••••{raw_key[-4:]}" if len(raw_key) > 8 else ('••••••••' if raw_key else '')
    has_api_keys = bool(current_user.bitkub_api_key and current_user.bitkub_api_secret)
    invited_friends = (
        User.query.filter_by(referred_by_id=current_user.id)
        .order_by(User.created_at.desc())
        .limit(20)
        .all()
    )

    from app.octobot import ensure_user_webhook_token
    webhook_token = ensure_user_webhook_token(current_user)
    webhook_url = f"{request.host_url.rstrip('/')}/api/webhook/tradingview/{webhook_token}"

    return render_template(
        'settings.html',
        has_api_keys=has_api_keys,
        masked_key=masked_key,
        invited_friends=invited_friends,
        invited_count=User.query.filter_by(referred_by_id=current_user.id).count(),
        tradingview_webhook_url=webhook_url,
    )


@bp.route('/bot-control')
@login_required
def bot_control_alias():
    return redirect(url_for('main.bot_control'))


@bp.route('/bot', methods=['GET', 'POST'])
@login_required
def bot_control():
    available_symbols = list(DEFAULT_SYMBOLS)
    symbol_prices = {}
    tickers = {}
    client = get_client(current_user)
    if client:
        try:
            tickers = client.get_ticker() or {}
            available_symbols = extract_available_symbols(tickers)
            symbol_prices = extract_symbol_prices(tickers, available_symbols)
        except Exception as e:
            print(f"Error fetching tickers: {e}")
    else:
        # Even without API keys, public ticker works for Coin Picker live prices!
        try:
            public_tickers = BitkubClient('', '').get_ticker()
            if isinstance(public_tickers, dict) and 'error' not in public_tickers:
                tickers = public_tickers
                available_symbols = extract_available_symbols(public_tickers)
                symbol_prices = extract_symbol_prices(public_tickers, available_symbols)
        except Exception:
            pass

    if request.method == 'POST':
        strat_type = (request.form.get('strategy_type') or 'DCA').strip().upper()[:32]
        symbol = (request.form.get('symbol') or '').strip().upper()[:20]
        rebal_scope = (request.form.get('rebalance_scope') or '').strip().lower()

        if not symbol and not (strat_type == 'REBALANCE' and rebal_scope == 'basket'):
            flash('Please select a trading pair symbol.', 'danger')
            return redirect(url_for('main.bot_control'))

        new_strat = TradeSettings(
            user_id=current_user.id,
            symbol=symbol or 'BTC_THB',
            strategy_type=strat_type,
            is_active=True,
        )

        ok, err_msg = _apply_strategy_fields(new_strat, request.form, is_new=True)
        if not ok:
            flash(err_msg, 'danger')
            return redirect(url_for('main.bot_control'))

        try:
            from app.entitlements import can_create_bot
            ok_quota, quota_reason = can_create_bot(current_user, is_paper=bool(new_strat.paper_mode))
        except Exception:
            flash('ตรวจสอบโควตาบอทไม่สำเร็จ กรุณาลองใหม่', 'danger')
            return redirect(url_for('main.bot_control'))
        if not ok_quota:
            flash(quota_reason, 'warning')
            return redirect(url_for('main.bot_control'))

        try:
            db.session.add(new_strat)
            db.session.flush()
            if (request.form.get('wallet_id') or '').strip().upper() == 'AUTO_NEW':
                from app.wallets import create_dedicated_bot_wallet
                create_dedicated_bot_wallet(current_user.id, new_strat)
            db.session.commit()
            mode_label = ' [PAPER]' if new_strat.paper_mode else ''
            flash(f'{strat_type}{mode_label} strategy for {new_strat.symbol} created.', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'Error saving strategy: {str(e)}', 'danger')
        return redirect(url_for('main.bot_control'))

    strategies = (
        TradeSettings.query.filter_by(user_id=current_user.id)
        .order_by(TradeSettings.id.desc())
        .all()
    )

    bot_logs, bot_logs_meta = _build_paginated_trades(
        current_user.id, exclude_manual=True, page=1, per_page=10
    )

    basket_map = {
        s.id: parse_rebalance_basket(getattr(s, 'rebalance_basket', ''))
        for s in strategies
    }

    bot_pnl = {'per_bot': {}, 'totals': {}}
    try:
        from app.trading import calculate_bot_pnl_summary
        bot_pnl = calculate_bot_pnl_summary(current_user.id, tickers)
    except Exception:
        pass

    wallet_summary = {'wallets': [], 'wallet_map': {}, 'wallet_card_map': {}}
    fund_map = {}
    try:
        from app.wallets import build_fund_snapshots, get_user_wallets_summary
        wallet_summary = get_user_wallets_summary(current_user.id, tickers=tickers)
        fund_map = build_fund_snapshots(
            strategies,
            basket_map,
            tickers=tickers,
            wallet_map=wallet_summary.get('wallet_map', {}),
        )
    except Exception:
        pass

    return render_template(
        'bot_control.html',
        strategies=strategies,
        basket_map=basket_map,
        fund_map=fund_map,
        bot_pnl=bot_pnl,
        bot_logs=bot_logs,
        bot_logs_meta=bot_logs_meta,
        wallets=wallet_summary.get('wallets', []),
        wallet_map=wallet_summary.get('wallet_map', {}),
        wallet_card_map=wallet_summary.get('wallet_card_map', {}),
        available_symbols=available_symbols,
        symbol_prices=symbol_prices,
        recommended_presets=get_recommended_presets(),
        strategy_meta=STRATEGY_META,
    )


@bp.route('/wallets')
@login_required
def wallets_page():
    """Multi-Wallet Vault Management page (Main, Trading, Savings, Reserve, Custom, Dedicated Bot Vaults)."""
    from app.wallets import get_user_wallets_summary

    bitkub_thb = None
    client = get_client(current_user)
    if client:
        try:
            bal = client.get_balances()
            if isinstance(bal, dict) and bal.get('error') == 0 and isinstance(bal.get('result'), dict):
                thb_obj = bal['result'].get('THB', {})
                bitkub_thb = safe_float(thb_obj.get('available', 0)) + safe_float(thb_obj.get('reserved', 0))
        except Exception:
            pass

    tickers = {}
    try:
        tickers = BitkubClient('', '').get_ticker() or {}
    except Exception:
        tickers = {}

    summary = get_user_wallets_summary(current_user.id, bitkub_thb=bitkub_thb, tickers=tickers)
    strategies = TradeSettings.query.filter_by(user_id=current_user.id).order_by(TradeSettings.id.desc()).all()
    return render_template(
        'wallets.html',
        summary=summary,
        strategies=strategies,
        dca_rules=summary.get('dca_rules', []),
    )


@bp.route('/wallets/transfer', methods=['POST'])
@login_required
def wallets_transfer():
    from app.wallets import transfer_between_wallets
    from_id = safe_int(request.form.get('from_wallet_id'), 0)
    to_id = safe_int(request.form.get('to_wallet_id'), 0)
    amount = safe_float(request.form.get('amount_thb'), 0.0, min_val=0.0)
    note = (request.form.get('note') or '').strip()
    ok, msg = transfer_between_wallets(current_user.id, from_id, to_id, amount, note=note)
    flash(msg, 'success' if ok else 'danger')
    return redirect(url_for('main.wallets_page'))


@bp.route('/wallets/deposit', methods=['POST'])
@login_required
def wallets_deposit():
    from app.wallets import deposit_or_adjust_wallet
    wallet_id = safe_int(request.form.get('wallet_id'), 0)
    amount = safe_float(request.form.get('amount_thb'), 0.0, min_val=0.0)
    mode = (request.form.get('mode') or 'add').strip().lower()
    note = (request.form.get('note') or '').strip()
    ok, msg = deposit_or_adjust_wallet(current_user.id, wallet_id, amount, mode=mode, note=note)
    flash(msg, 'success' if ok else 'danger')
    return redirect(url_for('main.wallets_page'))


@bp.route('/wallets/sync-bitkub', methods=['POST'])
@login_required
def wallets_sync_bitkub():
    from app.wallets import sync_main_wallet_with_bitkub
    client = get_client(current_user)
    if not client:
        flash('กรุณาตั้งค่า Bitkub API Key ในหน้าตั้งค่าก่อนซิงก์ยอด', 'warning')
        return redirect(url_for('main.wallets_page'))
    try:
        bal = client.get_balances(use_cache=False)
        if not isinstance(bal, dict) or bal.get('error') != 0:
            flash('ไม่สามารถดึงยอดจาก Bitkub API ได้', 'danger')
            return redirect(url_for('main.wallets_page'))
        thb_obj = bal.get('result', {}).get('THB', {})
        bitkub_thb = safe_float(thb_obj.get('available', 0)) + safe_float(thb_obj.get('reserved', 0))
        ok, msg = sync_main_wallet_with_bitkub(current_user.id, bitkub_thb)
        flash(msg, 'success' if ok else 'danger')
    except Exception as e:
        flash(f'เกิดข้อผิดพลาดในการซิงก์: {e}', 'danger')
    return redirect(url_for('main.wallets_page'))


@bp.route('/wallets/create', methods=['POST'])
@login_required
def wallets_create():
    from app.wallets import create_custom_wallet
    name = (request.form.get('name') or '').strip()
    initial = safe_float(request.form.get('initial_thb'), 0.0, min_val=0.0)
    color = (request.form.get('color') or '#AF52DE').strip()
    icon = (request.form.get('icon') or 'fa-wallet').strip()
    desc = (request.form.get('description') or '').strip()
    locked = parse_bool(request.form.get('is_locked'))
    ok, msg = create_custom_wallet(current_user.id, name, initial_thb=initial, color=color, icon=icon, description=desc, is_locked=locked)
    flash(msg, 'success' if ok else 'danger')
    return redirect(url_for('main.wallets_page'))


@bp.route('/wallets/<int:wallet_id>/toggle-lock', methods=['POST'])
@login_required
def wallets_toggle_lock(wallet_id):
    from app.models import WalletAccount
    w = WalletAccount.query.filter_by(id=wallet_id, user_id=current_user.id).first()
    if not w:
        flash('ไม่พบกระเป๋าที่เลือก', 'danger')
        return redirect(url_for('main.wallets_page'))
    w.is_locked = not bool(w.is_locked)
    db.session.commit()
    state_txt = 'ล็อกแล้ว (บอทไม่สามารถดึงเงินได้)' if w.is_locked else 'ปลดล็อกแล้ว'
    flash(f'{w.name}: {state_txt}', 'success')
    return redirect(url_for('main.wallets_page'))


@bp.route('/wallets/<int:wallet_id>/delete', methods=['POST'])
@login_required
def wallets_delete(wallet_id):
    from app.models import WalletAccount, WalletDcaRule, WalletTransfer
    w = WalletAccount.query.filter_by(id=wallet_id, user_id=current_user.id).with_for_update().first()
    if not w:
        flash('ไม่พบกระเป๋าที่เลือก', 'danger')
        return redirect(url_for('main.wallets_page'))
    if w.wallet_type != 'CUSTOM':
        flash('ไม่สามารถลบกระเป๋าหลักของระบบได้', 'warning')
        return redirect(url_for('main.wallets_page'))
    # Return any remaining balance to MAIN wallet & detach strategies / DCA rules
    main_w = WalletAccount.query.filter_by(user_id=current_user.id, code='MAIN').with_for_update().first()
    ret_bal = round(max(0.0, float(w.balance_thb or 0.0)), 2)
    try:
        if main_w and ret_bal > 0:
            main_w.balance_thb = round(float(main_w.balance_thb or 0.0) + ret_bal, 2)
            db.session.add(WalletTransfer(
                user_id=current_user.id,
                from_wallet_id=None,
                to_wallet_id=main_w.id,
                amount_thb=ret_bal,
                transfer_type='TRANSFER',
                note=f'คืนยอดจากการลบกระเป๋า "{w.name}"'[:200],
                timestamp=datetime.utcnow(),
            ))
        TradeSettings.query.filter_by(user_id=current_user.id, wallet_id=w.id).update({'wallet_id': main_w.id if main_w else None})
        WalletDcaRule.query.filter_by(user_id=current_user.id, source_wallet_id=w.id).update({'source_wallet_id': main_w.id if main_w else None})
        db.session.delete(w)
        db.session.commit()
    except Exception:
        db.session.rollback()
        flash('ไม่สามารถลบกระเป๋าได้ กรุณาลองใหม่', 'danger')
        return redirect(url_for('main.wallets_page'))
    flash(f'ลบกระเป๋า "{w.name}" และโอนเงินคงเหลือกลับกระเป๋าหลักเรียบร้อยแล้ว', 'success')
    return redirect(url_for('main.wallets_page'))


@bp.route('/wallets/topup', methods=['POST'])
@login_required
def wallets_topup():
    from app.wallets import topup_wallet_from_main
    target_wallet_id = safe_int(request.form.get('wallet_id') or request.form.get('target_wallet_id'), 0)
    amount_thb = safe_float(request.form.get('amount_thb'), 0.0, min_val=0.0)
    note = (request.form.get('note') or '').strip()
    ok, msg = topup_wallet_from_main(current_user.id, target_wallet_id, amount_thb, note=note)
    flash(msg, 'success' if ok else 'danger')
    next_url = (request.form.get('next') or '').strip()
    if next_url.startswith('/') and not next_url.startswith('//'):
        return redirect(next_url)
    return redirect(url_for('main.wallets_page'))


@bp.route('/wallets/dca-rule', methods=['POST'])
@login_required
def wallets_dca_rule():
    from app.wallets import upsert_wallet_dca_rule
    wallet_id = safe_int(request.form.get('wallet_id'), 0)
    source_wallet_id = safe_int(request.form.get('source_wallet_id'), 0) or None
    rule_id = safe_int(request.form.get('rule_id'), 0) or None
    amount_thb = safe_float(request.form.get('amount_thb'), 0.0, min_val=0.0)
    interval = (request.form.get('interval') or 'daily').strip().lower()
    schedule_time = (request.form.get('schedule_time') or '09:00').strip()
    day_of_week = safe_int(request.form.get('day_of_week'), 0, min_val=0, max_val=6)
    day_of_month = safe_int(request.form.get('day_of_month'), 1, min_val=1, max_val=28)
    ok, msg, _rule = upsert_wallet_dca_rule(
        current_user.id,
        wallet_id,
        amount_thb,
        interval=interval,
        schedule_time=schedule_time,
        day_of_week=day_of_week,
        day_of_month=day_of_month,
        source_wallet_id=source_wallet_id,
        rule_id=rule_id,
    )
    flash(msg, 'success' if ok else 'danger')
    return redirect(url_for('main.wallets_page'))


@bp.route('/wallets/dca-rule/<int:rule_id>/toggle', methods=['POST'])
@login_required
def wallets_dca_rule_toggle(rule_id):
    from app.wallets import toggle_wallet_dca_rule
    ok, msg = toggle_wallet_dca_rule(current_user.id, rule_id)
    flash(msg, 'success' if ok else 'danger')
    return redirect(url_for('main.wallets_page'))


@bp.route('/wallets/dca-rule/<int:rule_id>/delete', methods=['POST'])
@login_required
def wallets_dca_rule_delete(rule_id):
    from app.wallets import delete_wallet_dca_rule
    ok, msg = delete_wallet_dca_rule(current_user.id, rule_id)
    flash(msg, 'success' if ok else 'danger')
    return redirect(url_for('main.wallets_page'))


@bp.route('/wallets/assign-bot', methods=['POST'])
@login_required
def wallets_assign_bot():
    from app.models import WalletAccount
    from app.wallets import create_dedicated_bot_wallet
    strategy_id = safe_int(request.form.get('strategy_id'), 0)
    strat = TradeSettings.query.filter_by(id=strategy_id, user_id=current_user.id).first()
    if not strat:
        flash('ไม่พบบอทที่เลือก', 'danger')
        return redirect(url_for('main.wallets_page'))

    raw_wid = (request.form.get('wallet_id') or '').strip().upper()
    if raw_wid == 'AUTO_NEW':
        try:
            w = create_dedicated_bot_wallet(current_user.id, strat)
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            flash(str(exc), 'warning')
            return redirect(url_for('main.wallets_page'))
        flash(f'สร้างและผูกกระเป๋าแยก "{w.name}" ให้บอท {strat.symbol} ({strat.strategy_type}) เรียบร้อยแล้ว', 'success')
        return redirect(url_for('main.wallets_page'))

    wid = safe_int(raw_wid, 0)
    w = WalletAccount.query.filter_by(id=wid, user_id=current_user.id).first()
    if not w:
        flash('ไม่พบกระเป๋าที่เลือก', 'danger')
        return redirect(url_for('main.wallets_page'))
    if w.is_locked:
        flash(f'กระเป๋า "{w.name}" ถูกล็อกอยู่ ไม่สามารถผูกกับบอทได้', 'warning')
        return redirect(url_for('main.wallets_page'))

    strat.wallet_id = w.id
    db.session.commit()
    flash(f'ผูกบอท {strat.symbol} ({strat.strategy_type}) เข้ากับกระเป๋า "{w.name}" เรียบร้อยแล้ว', 'success')
    return redirect(url_for('main.wallets_page'))


@bp.route('/api/ai-analyze', methods=['POST'])
@login_required
def api_ai_analyze():
    try:
        from app.auth import check_rate_limit
        if not check_rate_limit('ai_analyze', str(current_user.id), limit=15, window_sec=300):
            return jsonify({'ok': False, 'error': 'เรียกใช้งาน AI ถี่เกินไป กรุณารอสักครู่แล้วลองใหม่'}), 429
    except Exception:
        pass
    payload = request.get_json(silent=True) or request.form or {}
    symbol = (payload.get('symbol') or 'BTC_THB').strip().upper()
    risk_level = (payload.get('risk_level') or 'MEDIUM').strip().upper()
    model = (payload.get('model') or 'openai/gpt-oss-120b').strip()

    try:
        from app.trading import run_live_ai_analysis
        result = run_live_ai_analysis(symbol, risk_level=risk_level, model=model)
        return jsonify({'ok': True, 'symbol': symbol, 'analysis': result}), 200
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 200


@bp.route('/api/backtest/run', methods=['POST'])
@login_required
def api_backtest_run():
    """Run real-data historical backtest for an existing bot or custom/preset config."""
    try:
        from app.auth import check_rate_limit
        if not check_rate_limit('backtest_run', str(current_user.id), limit=20, window_sec=300):
            return jsonify({'ok': False, 'error': 'รัน Backtest ถี่เกินไป กรุณารอสักครู่'}), 429
    except Exception:
        pass
    payload = request.get_json(silent=True) or request.form or {}
    lookback_days = safe_int(payload.get('lookback_days'), default=30, min_val=1, max_val=2000)
    initial_capital = safe_float(payload.get('initial_capital'), default=100000.0, min_val=1000.0, max_val=100000000.0)
    fee_pct = safe_float(payload.get('fee_pct'), default=0.25, min_val=0.0, max_val=5.0)
    strategy_id = safe_int(payload.get('strategy_id'), default=0, min_val=0)

    config = {}
    if strategy_id > 0:
        strat = TradeSettings.query.filter_by(id=strategy_id, user_id=current_user.id).first()
        if not strat:
            return jsonify({'ok': False, 'error': 'Strategy not found or unauthorized.'}), 404
        config = {
            'strategy_type': strat.strategy_type,
            'symbol': strat.symbol,
            'dca_amount': strat.dca_amount,
            'dca_interval': strat.dca_interval,
            'budget': strat.budget,
            'target_percent': strat.target_percent,
            'rebalance_threshold': strat.rebalance_threshold,
            'rebalance_basket': getattr(strat, 'rebalance_basket', ''),
            'timeframe': strat.timeframe,
            'period_1': strat.period_1,
            'period_2': strat.period_2,
            'period_3': strat.period_3,
            'buy_threshold': strat.buy_threshold,
            'sell_threshold': strat.sell_threshold,
            'grid_lower': strat.grid_lower,
            'grid_upper': strat.grid_upper,
            'grid_levels': strat.grid_levels,
            'stop_loss_pct': strat.stop_loss_pct,
            'take_profit_pct': strat.take_profit_pct,
            'trailing_stop_pct': strat.trailing_stop_pct,
            'cooldown_minutes': strat.cooldown_minutes,
            'ai_confidence_min': getattr(strat, 'ai_confidence_min', 70.0),
        }
        # Allow live SL/TP quick-tuning overrides inside Backtest Lab
        if payload.get('stop_loss_pct') is not None and str(payload.get('stop_loss_pct')).strip() != '':
            config['stop_loss_pct'] = safe_float(payload.get('stop_loss_pct'), default=strat.stop_loss_pct or 0.0, min_val=0.0, max_val=80.0)
        if payload.get('take_profit_pct') is not None and str(payload.get('take_profit_pct')).strip() != '':
            config['take_profit_pct'] = safe_float(payload.get('take_profit_pct'), default=strat.take_profit_pct or 0.0, min_val=0.0, max_val=500.0)
    else:
        raw_basket = payload.get('rebalance_basket', '')
        if isinstance(raw_basket, list):
            raw_basket = json.dumps(raw_basket)
        config = {
            'strategy_type': (payload.get('strategy_type') or 'DCA').strip().upper(),
            'symbol': (payload.get('symbol') or 'BTC_THB').strip().upper(),
            'dca_amount': safe_float(payload.get('dca_amount'), default=1000.0),
            'dca_interval': (payload.get('dca_interval') or 'daily').strip().lower(),
            'budget': safe_float(payload.get('budget'), default=10000.0),
            'target_percent': safe_float(payload.get('target_percent'), default=50.0),
            'rebalance_threshold': safe_float(payload.get('rebalance_threshold'), default=5.0),
            'rebalance_basket': raw_basket,
            'timeframe': (payload.get('timeframe') or '').strip(),
            'period_1': safe_int(payload.get('period_1'), default=14),
            'period_2': safe_int(payload.get('period_2'), default=50),
            'period_3': safe_int(payload.get('period_3'), default=7),
            'buy_threshold': safe_float(payload.get('buy_threshold'), default=30.0),
            'sell_threshold': safe_float(payload.get('sell_threshold'), default=70.0),
            'grid_lower': safe_float(payload.get('grid_lower'), default=0.0),
            'grid_upper': safe_float(payload.get('grid_upper'), default=0.0),
            'grid_levels': safe_int(payload.get('grid_levels'), default=5),
            'stop_loss_pct': safe_float(payload.get('stop_loss_pct'), default=0.0),
            'take_profit_pct': safe_float(payload.get('take_profit_pct'), default=0.0),
            'trailing_stop_pct': safe_float(payload.get('trailing_stop_pct'), default=0.0),
            'cooldown_minutes': safe_int(payload.get('cooldown_minutes'), default=15),
            'ai_confidence_min': safe_float(payload.get('ai_confidence_min'), default=70.0),
        }

    try:
        from app.backtest import run_strategy_backtest
        result = run_strategy_backtest(
            config,
            lookback_days=lookback_days,
            initial_capital=initial_capital,
            fee_pct=fee_pct,
        )
        return jsonify(result), 200
    except Exception as e:
        traceback.print_exc()
        return jsonify({'ok': False, 'error': str(e)}), 200


@bp.route('/api/forward-test/<int:strategy_id>', methods=['GET'])
@login_required
def api_forward_test(strategy_id):
    """Return real-time Forward Test equity curve & live signal for a user's bot."""
    strat = TradeSettings.query.filter_by(id=strategy_id, user_id=current_user.id).first()
    if not strat:
        return jsonify({'ok': False, 'error': 'Strategy not found or unauthorized.'}), 404

    lookback_days = safe_int(request.args.get('days'), default=14, min_val=1, max_val=90)
    try:
        from app.backtest import build_forward_test_report
        report = build_forward_test_report(strat, current_user, lookback_days=lookback_days)
        return jsonify(report), 200
    except Exception as e:
        traceback.print_exc()
        return jsonify({'ok': False, 'error': str(e)}), 200


@bp.route('/api/forward-test/<int:strategy_id>/start', methods=['POST'])
@login_required
def api_forward_test_start(strategy_id):
    """Enable Live Forward Test (active + paper simulation mode) on a user's bot."""
    strat = TradeSettings.query.filter_by(id=strategy_id, user_id=current_user.id).first()
    if not strat:
        return jsonify({'ok': False, 'error': 'Strategy not found or unauthorized.'}), 404
    try:
        strat.is_active = True
        strat.paper_mode = True
        db.session.commit()
        return jsonify({
            'ok': True,
            'strategy_id': strat.id,
            'is_active': True,
            'paper_mode': True,
            'message': 'เปิด Forward Test สด (โหมดจำลอง ฿100,000) เรียบร้อยแล้ว',
        }), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({'ok': False, 'error': str(e)}), 200


@bp.route('/api/backtest/compare', methods=['POST'])
@login_required
def api_backtest_compare():
    """Compare all 9 strategies side-by-side on real Bitkub historical OHLC."""
    try:
        from app.auth import check_rate_limit
        if not check_rate_limit('backtest_compare', str(current_user.id), limit=10, window_sec=300):
            return jsonify({'ok': False, 'error': 'เปรียบเทียบกลยุทธ์ถี่เกินไป กรุณารอสักครู่'}), 429
    except Exception:
        pass
    payload = request.get_json(silent=True) or request.form or {}
    symbol = (payload.get('symbol') or 'BTC_THB').strip().upper()
    lookback_days = safe_int(payload.get('lookback_days'), default=30, min_val=1, max_val=2000)
    initial_capital = safe_float(payload.get('initial_capital'), default=100000.0, min_val=1000.0, max_val=100000000.0)
    fee_pct = safe_float(payload.get('fee_pct'), default=0.25, min_val=0.0, max_val=5.0)
    try:
        from app.backtest import compare_all_strategies
        res = compare_all_strategies(symbol, lookback_days=lookback_days, initial_capital=initial_capital, fee_pct=fee_pct)
        return jsonify(res), 200
    except Exception as e:
        traceback.print_exc()
        return jsonify({'ok': False, 'error': str(e)}), 200


@bp.route('/api/forward-test/<int:strategy_id>/tick', methods=['POST'])
@login_required
def api_forward_test_tick(strategy_id):
    """Run one live Forward Test signal check & paper trade tick right now."""
    strat = TradeSettings.query.filter_by(id=strategy_id, user_id=current_user.id).first()
    if not strat:
        return jsonify({'ok': False, 'error': 'Strategy not found or unauthorized.'}), 404
    try:
        from app.backtest import execute_forward_tick
        res = execute_forward_tick(strat, current_user)
        return jsonify(res), 200
    except Exception as e:
        db.session.rollback()
        traceback.print_exc()
        return jsonify({'ok': False, 'error': str(e)}), 200


@bp.route('/api/market/ohlc', methods=['GET'])
@login_required
def api_market_ohlc():
    """Serve live Bitkub OHLC candles + EMA20/EMA50 + user's own BUY/SELL markers for Dashboard Trade Chart."""
    from app.backtest import _downsample_indices, _format_ts_label, _pick_resolution, fetch_ohlc_candles
    from app.trading import calculate_ema, to_order_symbol

    symbol = to_order_symbol((request.args.get('symbol') or 'BTC_THB').strip().upper())
    days = safe_int(request.args.get('days'), default=30, min_val=1, max_val=2000)
    resolution = _pick_resolution(days, request.args.get('tf'))

    candles = fetch_ohlc_candles(symbol, resolution, days)
    if not candles:
        return jsonify({'ok': False, 'error': f'ไม่พบข้อมูลกราฟสำหรับ {symbol}'}), 200

    cutoff = candles[-1]['t'] - (days * 86400)
    start_idx = 0
    for i, c in enumerate(candles):
        if c['t'] >= cutoff:
            start_idx = i
            break
    if len(candles) - start_idx < 5:
        start_idx = max(0, len(candles) - min(len(candles), 30))

    closes_all = [c['c'] for c in candles]
    ema20_all = calculate_ema(closes_all, 20)
    ema50_all = calculate_ema(closes_all, 50)

    win_candles = candles[start_idx:]
    win_ema20 = ema20_all[start_idx:] if isinstance(ema20_all, list) else [None] * len(win_candles)
    win_ema50 = ema50_all[start_idx:] if isinstance(ema50_all, list) else [None] * len(win_candles)

    sample = _downsample_indices(len(win_candles), 110)
    idx_map = {orig: pos for pos, orig in enumerate(sample)}

    labels = [_format_ts_label(win_candles[i]['t'], days) for i in sample]
    prices = [round(win_candles[i]['c'], 4) for i in sample]
    ema20 = [round(win_ema20[i], 4) if (i < len(win_ema20) and win_ema20[i] is not None) else None for i in sample]
    ema50 = [round(win_ema50[i], 4) if (i < len(win_ema50) and win_ema50[i] is not None) else None for i in sample]

    # Map user's own trades on this symbol onto the chart
    buy_pts = [None] * len(sample)
    sell_pts = [None] * len(sample)
    from app.trading import calculate_ema, to_order_symbol, to_ticker_symbol
    first_ts = win_candles[0]['t']
    sym_variants = list({symbol, to_ticker_symbol(symbol)})
    user_trades = (
        TradeHistory.query
        .filter(
            TradeHistory.user_id == current_user.id,
            TradeHistory.symbol.in_(sym_variants),
            TradeHistory.timestamp >= datetime.utcfromtimestamp(first_ts),
        )
        .order_by(TradeHistory.timestamp.asc())
        .all()
    )
    for tr in user_trades:
        tr_ts = int(tr.timestamp.replace(tzinfo=timezone.utc).timestamp()) if tr.timestamp else first_ts
        nearest_win = min(range(len(win_candles)), key=lambda k: abs(win_candles[k]['t'] - tr_ts))
        nearest_s = min(sample, key=lambda s: abs(s - nearest_win))
        pos = idx_map[nearest_s]
        p_val = round(float(tr.price or win_candles[nearest_win]['c']), 4)
        if (tr.side or '').upper() == 'BUY':
            buy_pts[pos] = p_val
        elif (tr.side or '').upper() == 'SELL':
            sell_pts[pos] = p_val

    first_p = prices[0] if prices else 0.0
    last_p = prices[-1] if prices else 0.0
    pct_change = ((last_p - first_p) / first_p * 100.0) if first_p > 0 else 0.0

    return jsonify({
        'ok': True,
        'symbol': symbol,
        'days': days,
        'resolution': resolution,
        'last_price': last_p,
        'pct_change': round(pct_change, 2),
        'labels': labels,
        'prices': prices,
        'ema20': ema20,
        'ema50': ema50,
        'buy_markers': buy_pts,
        'sell_markers': sell_pts,
    }), 200


@bp.route('/pricing')
def pricing():
    return render_template('pricing.html')


@bp.route('/credits')
def credits_page():
    return redirect(url_for('main.pricing'))


@bp.route('/pricing/checkout', methods=['POST'])
@bp.route('/pricing/create-order', methods=['POST'])
@login_required
def pricing_checkout():
    return jsonify({'ok': False, 'error': 'ระบบนี้ใช้งานฟรีสำหรับสมาชิก ไม่มีการชำระเงิน'}), 410


@bp.route('/pricing/sandbox-pay/<order_ref>', methods=['POST'])
@login_required
def pricing_sandbox_pay(order_ref):
    flash('ระบบนี้ใช้งานฟรีสำหรับสมาชิก ไม่มีการชำระเงิน', 'info')
    return redirect(url_for('main.pricing'))


@bp.route('/pricing/submit-slip/<order_ref>', methods=['POST'])
@login_required
def pricing_submit_slip(order_ref):
    flash('ระบบนี้ใช้งานฟรีสำหรับสมาชิก ไม่มีการชำระเงิน', 'info')
    return redirect(url_for('main.pricing'))


@bp.route('/pricing/receipt/<order_ref>')
@login_required
def pricing_receipt(order_ref):
    flash('ระบบนี้ใช้งานฟรีสำหรับสมาชิก ไม่มีใบเสร็จการชำระเงิน', 'info')
    return redirect(url_for('main.pricing'))


@bp.route('/contact', methods=['GET', 'POST'])
def contact():
    if request.method == 'POST':
        try:
            from app.auth import check_rate_limit
            ip = request.remote_addr or 'unknown'
            if not check_rate_limit('contact_form', ip, limit=5, window_sec=600):
                flash('ส่งข้อความถี่เกินไป กรุณารอสักครู่แล้วลองใหม่', 'warning')
                return redirect(url_for('main.contact'))
        except Exception:
            pass
        name = (request.form.get('name') or '').strip()[:100]
        email = (request.form.get('email') or '').strip()[:120]
        subject = (request.form.get('subject') or '').strip()[:160]
        message = (request.form.get('message') or '').strip()[:3000]

        if not name or not email or not subject or not message:
            flash('กรุณากรอกข้อมูลให้ครบทุกช่อง', 'danger')
            return redirect(url_for('main.contact'))

        msg = ContactMessage(
            user_id=current_user.id if current_user.is_authenticated else None,
            name=name,
            email=email,
            subject=subject,
            message=message,
            status='NEW',
        )
        try:
            db.session.add(msg)
            db.session.commit()
        except Exception:
            db.session.rollback()
            flash('ไม่สามารถส่งข้อความได้ในขณะนี้ กรุณาลองใหม่', 'danger')
            return redirect(url_for('main.contact'))
        try:
            from app.notify import notify_admins
            notify_admins(
                'CONTACT_MSG',
                f'ข้อความติดต่อใหม่จาก {name}: {subject[:80]}',
                target_url='/admin#inbox',
                actor_id=current_user.id if current_user.is_authenticated else None,
            )
        except Exception:
            pass
        flash('ส่งข้อความถึงทีมงานเรียบร้อยแล้ว ขอบคุณที่ติดต่อเรา', 'success')
        return redirect(url_for('main.contact'))

    return render_template('contact.html')


@bp.route('/edit_strategy/<int:id>', methods=['POST'])
@login_required
def edit_strategy(id):
    strat = TradeSettings.query.get_or_404(id)

    if strat.user_id != current_user.id:
        flash('Unauthorized access.', 'danger')
        return redirect(url_for('main.bot_control'))

    try:
        symbol = (request.form.get('symbol') or strat.symbol).strip().upper()[:20]
        if symbol:
            strat.symbol = symbol

        ok, err_msg = _apply_strategy_fields(strat, request.form, is_new=False)
        if not ok:
            db.session.rollback()
            flash(err_msg, 'warning')
            return redirect(url_for('main.bot_control'))

        strat.is_active = parse_bool(request.form.get('is_active'))

        if (request.form.get('wallet_id') or '').strip().upper() == 'AUTO_NEW':
            from app.wallets import create_dedicated_bot_wallet
            create_dedicated_bot_wallet(current_user.id, strat)

        db.session.commit()
        flash(f'Strategy {strat.symbol} ({strat.strategy_type}) updated.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error updating strategy: {str(e)}', 'danger')

    return redirect(url_for('main.bot_control'))


@bp.route('/toggle_strategy/<int:id>', methods=['POST'])
@login_required
def toggle_strategy(id):
    strat = TradeSettings.query.get_or_404(id)
    if strat.user_id != current_user.id:
        flash('Unauthorized access.', 'danger')
        return redirect(url_for('main.bot_control'))

    will_activate = not bool(strat.is_active)
    strat.is_active = will_activate
    db.session.commit()
    state = 'activated' if strat.is_active else 'paused'
    flash(f'{strat.symbol} ({strat.strategy_type}) {state}.', 'success')
    return redirect(url_for('main.bot_control'))


@bp.route('/delete_strategy/<int:id>', methods=['POST'])
@login_required
def delete_strategy(id):
    strat = TradeSettings.query.get_or_404(id)
    if strat.user_id != current_user.id:
        flash('Unauthorized access.', 'danger')
        return redirect(url_for('main.bot_control'))

    try:
        from app.models import WalletAccount
        WalletAccount.query.filter_by(user_id=current_user.id, strategy_id=strat.id).update({'strategy_id': None})
        db.session.delete(strat)
        db.session.commit()
    except Exception:
        db.session.rollback()
        flash('ไม่สามารถลบกลยุทธ์ได้ กรุณาลองใหม่', 'danger')
        return redirect(url_for('main.bot_control'))
    flash('Strategy deleted.', 'success')
    return redirect(url_for('main.bot_control'))


@bp.route('/api/bots/clone-shared', methods=['POST'])
@login_required
def api_clone_shared_bot():
    """Copy a community-shared bot into the current user's paper bots."""
    from app.models import SocialPost
    from app.custom_rules import dumps_ruleset, ruleset_is_valid
    from app.entitlements import can_create_bot

    payload = request.get_json(silent=True) or {}
    try:
        post_id = int(payload.get('post_id') or 0)
    except (TypeError, ValueError):
        post_id = 0
    post = db.session.get(SocialPost, post_id) if post_id else None
    if not post:
        return jsonify({'ok': False, 'error': 'ไม่พบโพสต์ที่แชร์บอท'}), 404
    raw = getattr(post, 'shared_strategy_json', '') or ''
    try:
        shared = json.loads(raw) if raw else {}
    except Exception:
        shared = {}
    if not isinstance(shared, dict) or not shared.get('strategy_type') or not shared.get('symbol'):
        return jsonify({'ok': False, 'error': 'โพสต์นี้ยังไม่ได้แชร์บอท'}), 400

    ok_quota, quota_reason = can_create_bot(current_user, is_paper=True)
    if not ok_quota:
        return jsonify({'ok': False, 'error': quota_reason}), 400

    strat_type = str(shared.get('strategy_type') or 'DCA').strip().upper()
    if strat_type not in STRATEGY_META:
        return jsonify({'ok': False, 'error': 'กลยุทธ์นี้ยังใช้กับบอทไม่ได้'}), 400

    tf_val = str(shared.get('timeframe') or '60').strip()
    if tf_val not in ('5', '15', '60', '240', '1D'):
        tf_val = '60'
    amount = safe_float(shared.get('dca_amount'), 500.0, min_val=10.0, max_val=1000000.0)
    new_strat = TradeSettings(
        user_id=current_user.id,
        symbol=str(shared.get('symbol')).strip().upper()[:20],
        strategy_type=strat_type,
        dca_amount=amount,
        timeframe=tf_val,
        stop_loss_pct=safe_float(shared.get('stop_loss_pct'), 0.0, min_val=0.0, max_val=95.0),
        take_profit_pct=safe_float(shared.get('take_profit_pct'), 0.0, min_val=0.0, max_val=1000.0),
        paper_mode=True,
        is_active=False,
        cooldown_minutes=15,
    )
    if strat_type == 'CUSTOM':
        rules = shared.get('custom_rules') or shared.get('custom_rules_json') or {}
        if not ruleset_is_valid(rules):
            return jsonify({'ok': False, 'error': 'กฎบอทที่แชร์มาไม่ครบ'}), 400
        new_strat.custom_rules_json = dumps_ruleset(rules)
    try:
        db.session.add(new_strat)
        db.session.commit()
    except Exception:
        db.session.rollback()
        return jsonify({'ok': False, 'error': 'ไม่สามารถคัดลอกบอทได้ กรุณาลองใหม่'}), 500
    try:
        from app.notify import notify_user
        notify_user(
            post.user_id,
            'BOT_CLONE',
            f'{current_user.public_name} นำบอทที่คุณแชร์ไปลองใช้',
            post_id=post.id,
            actor_id=current_user.id,
            target_url=f'/community?post={post.id}',
        )
    except Exception:
        pass
    return jsonify({'ok': True, 'strategy_id': new_strat.id, 'redirect': '/bot'})


def _csv_safe_cell(value):
    s = '' if value is None else str(value)
    if s and s[0] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + s
    return s


def _serialize_trade_row(t: TradeHistory) -> dict:
    ts = t.timestamp
    ts_bkk = (ts + timedelta(hours=7)) if ts else None
    sym = str(t.symbol or '')
    return {
        'id': t.id,
        'ts_short': ts_bkk.strftime('%m-%d %H:%M') if ts_bkk else '-',
        'ts_dash': ts_bkk.strftime('%d %b %H:%M') if ts_bkk else '-',
        'symbol': sym,
        'pair_slash': sym.replace('_THB', '/THB'),
        'coin': sym.replace('_THB', ''),
        'side': str(t.side or '').upper(),
        'is_paper': bool(t.is_paper),
        'price': float(t.price or 0.0),
        'amount': float(t.amount or 0.0),
        'cost': float(t.cost or 0.0),
        'strategy_label': str(t.strategy_label or ''),
    }


def _build_paginated_trades(
    user_id: int,
    *,
    exclude_manual: bool = False,
    page: int = 1,
    per_page: int = 10,
    mode: str = 'all',
    side: str = 'all',
    q: str = '',
):
    from sqlalchemy import or_

    if per_page not in (10, 20, 50, 100):
        per_page = 10
    page = max(1, int(page or 1))
    mode = str(mode or 'all').strip().lower()
    side = str(side or 'all').strip().upper()
    raw_q = str(q or '').strip()[:60]

    query = TradeHistory.query.filter_by(user_id=user_id)
    if exclude_manual:
        query = query.filter(TradeHistory.strategy_label != 'Manual-Web')
    if mode == 'paper':
        query = query.filter(TradeHistory.is_paper.is_(True))
    elif mode == 'live':
        query = query.filter(or_(TradeHistory.is_paper.is_(False), TradeHistory.is_paper.is_(None)))
    if side in ('BUY', 'SELL'):
        query = query.filter(TradeHistory.side == side)
    if raw_q:
        safe_q = raw_q.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        pattern = f'%{safe_q}%'
        query = query.filter(
            or_(
                TradeHistory.symbol.ilike(pattern, escape='\\'),
                TradeHistory.strategy_label.ilike(pattern, escape='\\'),
            )
        )

    total = int(query.count() or 0)
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, total_pages)
    rows = (
        query.order_by(TradeHistory.timestamp.desc(), TradeHistory.id.desc())
        .offset((page - 1) * per_page)
        .limit(per_page)
        .all()
    )
    start_idx = ((page - 1) * per_page + 1) if total > 0 else 0
    end_idx = min(total, page * per_page) if total > 0 else 0
    meta = {
        'total': total,
        'page': page,
        'per_page': per_page,
        'total_pages': total_pages,
        'start_idx': start_idx,
        'end_idx': end_idx,
        'mode': mode if mode in ('live', 'paper') else 'all',
        'side': side if side in ('BUY', 'SELL') else 'all',
        'q': raw_q,
    }
    return rows, meta


def _parse_trade_page_args():
    try:
        page = int(request.args.get('page', 1))
    except (TypeError, ValueError):
        page = 1
    try:
        per_page = int(request.args.get('per_page', 10))
    except (TypeError, ValueError):
        per_page = 10
    mode = (request.args.get('mode') or 'all').strip().lower()
    side = (request.args.get('side') or 'all').strip().upper()
    q = (request.args.get('q') or '').strip()[:60]
    return page, per_page, mode, side, q


@bp.route('/api/bot/history', methods=['GET'])
@login_required
def api_bot_history():
    page, per_page, mode, side, q = _parse_trade_page_args()
    rows, meta = _build_paginated_trades(
        current_user.id,
        exclude_manual=True,
        page=page,
        per_page=per_page,
        mode=mode,
        side=side,
        q=q,
    )
    return jsonify({'ok': True, 'items': [_serialize_trade_row(t) for t in rows], **meta})


@bp.route('/api/trades/history', methods=['GET'])
@login_required
def api_trades_history():
    page, per_page, mode, side, q = _parse_trade_page_args()
    rows, meta = _build_paginated_trades(
        current_user.id,
        exclude_manual=False,
        page=page,
        per_page=per_page,
        mode=mode,
        side=side,
        q=q,
    )
    return jsonify({'ok': True, 'items': [_serialize_trade_row(t) for t in rows], **meta})


@bp.route('/api/trades/export.csv')
@login_required
def export_trades_csv():
    import csv
    import io
    from flask import Response

    from sqlalchemy import or_
    mode = (request.args.get('mode') or '').strip().lower()
    q = TradeHistory.query.filter_by(user_id=current_user.id)
    if mode == 'paper':
        q = q.filter(TradeHistory.is_paper.is_(True))
    elif mode == 'live':
        q = q.filter(or_(TradeHistory.is_paper.is_(False), TradeHistory.is_paper.is_(None)))
    rows = q.order_by(TradeHistory.timestamp.desc()).limit(5000).all()

    buf = io.StringIO()
    buf.write('\ufeff')
    writer = csv.writer(buf)
    writer.writerow([
        'เวลา (BKK)', 'โหมด', 'คู่เหรียญ', 'ฝั่ง', 'ราคา (THB)',
        'จำนวนเหรียญ', 'มูลค่า (THB)', 'ค่าธรรมเนียม (THB)',
        'กำไร/ขาดทุนจริง (THB)', 'กลยุทธ์', 'หมายเหตุ AI',
    ])
    for t in rows:
        ts_bkk = (t.timestamp + timedelta(hours=7)).strftime('%Y-%m-%d %H:%M:%S') if t.timestamp else ''
        writer.writerow([
            ts_bkk,
            'PAPER' if t.is_paper else 'LIVE',
            _csv_safe_cell(t.symbol),
            _csv_safe_cell(t.side),
            f'{float(t.price or 0):.4f}',
            f'{float(t.amount or 0):.8f}',
            f'{float(t.cost or 0):.2f}',
            f'{float(t.fee_thb if t.fee_thb is not None else (t.fee or 0)):.2f}',
            f'{float(t.realized_pnl_thb or 0):.2f}',
            _csv_safe_cell(t.strategy_label or 'Manual'),
            _csv_safe_cell((t.ai_reason or '').replace('\r', ' ').replace('\n', ' ').strip()),
        ])

    stamp = (datetime.utcnow() + timedelta(hours=7)).strftime('%Y%m%d')
    suffix = f'_{mode}' if mode in ('paper', 'live') else ''
    return Response(
        buf.getvalue(),
        mimetype='text/csv; charset=utf-8',
        headers={
            'Content-Disposition': f'attachment; filename="stupidbot_trades{suffix}_{stamp}.csv"',
            'X-Content-Type-Options': 'nosniff',
        },
    )


@bp.route('/sw.js')
def service_worker():
    from flask import send_from_directory
    static_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')
    resp = send_from_directory(static_dir, 'sw.js', mimetype='application/javascript')
    resp.headers['Service-Worker-Allowed'] = '/'
    resp.headers['Cache-Control'] = 'no-cache, must-revalidate'
    return resp
