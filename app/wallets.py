"""
Multi-Wallet Vault, Dedicated Per-Bot Vaults, Auto-Save Wallet DCA,
and Institutional Net-Fee (0.25%) Cost-Basis Accounting Manager.
"""

from datetime import datetime, timedelta, timezone
import json
import logging
import math
import re
import secrets

from app import db
from app.models import TradeHistory, TradeSettings, WalletAccount, WalletDcaRule, WalletTransfer

logger = logging.getLogger(__name__)

MIN_WALLET_ORDER_THB = 10.0
DEFAULT_EXCHANGE_FEE_RATE = 0.0025  # 0.25% Bitkub spot fee
BKK_TZ = timezone(timedelta(hours=7))
_HHMM_RE = re.compile(r'^([01]\d|2[0-3]):([0-5]\d)$')

DEFAULT_WALLETS = [
    {
        'code': 'MAIN',
        'name': 'กระเป๋าหลัก (Main)',
        'wallet_type': 'MAIN',
        'is_locked': False,
        'color': '#1F5FA8',
        'icon': 'fa-building-columns',
        'description': 'เงินทุนหลักก่อนแบ่งไปเทรดหรือเก็บออม ป้องกันบอทดึงเงินเกินงบ',
    },
    {
        'code': 'TRADING',
        'name': 'กระเป๋าเทรด (Trading)',
        'wallet_type': 'TRADING',
        'is_locked': False,
        'color': '#475569',
        'icon': 'fa-bolt',
        'description': 'งบสำหรับบอทเทรดระยะสั้น-กลาง (RSI, Grid, AI, Breakout, Momentum)',
    },
    {
        'code': 'SAVINGS',
        'name': 'กระเป๋าเก็บออม (Savings)',
        'wallet_type': 'SAVINGS',
        'is_locked': False,
        'color': '#15803D',
        'icon': 'fa-piggy-bank',
        'description': 'งบสำหรับออมระยะยาวความเสี่ยงต่ำ (Smart DCA, Value Avg, Rebalance)',
    },
    {
        'code': 'RESERVE',
        'name': 'กระเป๋าสำรอง / ล็อกกำไร',
        'wallet_type': 'RESERVE',
        'is_locked': True,
        'color': '#334155',
        'icon': 'fa-vault',
        'description': 'กันเงินฉุกเฉินและล็อกกำไร (ล็อกอัตโนมัติ บอทห้ามดึงเงิน)',
    },
]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _resolve_ticker_price(tickers: dict, symbol: str) -> float:
    if not isinstance(tickers, dict) or not symbol or 'error' in tickers:
        return 0.0
    sym = str(symbol).strip().upper()
    base = sym.split('_')[0] if '_' in sym and not sym.startswith('THB_') else (sym.split('_')[1] if sym.startswith('THB_') else sym)
    for key in (sym, f'THB_{base}', f'{base}_THB'):
        item = tickers.get(key)
        if isinstance(item, dict):
            try:
                px = float(item.get('last', 0) or 0)
                if px > 0:
                    return px
            except (TypeError, ValueError):
                pass
    return 0.0


def _norm_hold_symbol(symbol: str) -> str:
    raw = str(symbol or '').strip().upper()
    if not raw or raw in ('THB', 'THB_THB', 'MULTI'):
        return ''
    base = raw.replace('THB_', '').replace('_THB', '')
    return f'{base}_THB' if base else ''


def _safe_nonneg_float(value, default=0.0) -> float:
    try:
        num = float(value if value is not None else default)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num) or num < 0.0:
        return default
    return num


def load_wallet_holdings(wallet) -> dict:
    """Return {SYMBOL_THB: {qty, cost_basis}} for a vault, with legacy single-coin fallback."""
    holdings = {}
    raw = str(getattr(wallet, 'holdings_json', '') or '').strip()
    parsed = None
    if raw and raw not in ('{}', 'null', 'None'):
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            parsed = None
    if isinstance(parsed, dict):
        for sym, item in parsed.items():
            key = _norm_hold_symbol(sym)
            if not key:
                continue
            if isinstance(item, dict):
                qty = _safe_nonneg_float(item.get('qty'), 0.0)
                basis = _safe_nonneg_float(item.get('cost_basis'), 0.0)
            else:
                qty = _safe_nonneg_float(item, 0.0)
                basis = 0.0
            if qty > 1e-12:
                holdings[key] = {'qty': round(qty, 8), 'cost_basis': round(basis, 4)}
        if holdings or (raw and raw not in ('', '{}')):
            return holdings

    held_sym = _norm_hold_symbol(getattr(wallet, 'held_symbol', ''))
    held_qty = _safe_nonneg_float(getattr(wallet, 'held_qty', 0.0), 0.0)
    if held_sym and held_qty > 1e-12:
        holdings[held_sym] = {
            'qty': round(held_qty, 8),
            'cost_basis': round(_safe_nonneg_float(getattr(wallet, 'cost_basis_thb', 0.0), 0.0), 4),
        }
    return holdings


def save_wallet_holdings(wallet, holdings: dict):
    """Persist per-coin holdings and keep legacy single-coin columns in sync."""
    clean = {}
    total_basis = 0.0
    for sym, item in (holdings or {}).items():
        key = _norm_hold_symbol(sym)
        if not key or not isinstance(item, dict):
            continue
        qty = max(0.0, float(item.get('qty') or 0.0))
        basis = max(0.0, float(item.get('cost_basis') or 0.0))
        if qty <= 1e-12:
            continue
        clean[key] = {'qty': round(qty, 8), 'cost_basis': round(basis, 4)}
        total_basis += clean[key]['cost_basis']

    wallet.holdings_json = json.dumps(clean, separators=(',', ':'), ensure_ascii=True)
    wallet.cost_basis_thb = round(total_basis, 4)
    if len(clean) == 1:
        only_sym, only_item = next(iter(clean.items()))
        wallet.held_symbol = only_sym
        wallet.held_qty = only_item['qty']
    elif not clean:
        wallet.held_qty = 0.0
    else:
        wallet.held_symbol = 'MULTI'
        wallet.held_qty = 0.0
    db.session.add(wallet)
    return clean


def rebuild_vault_holdings_from_trades(wallet) -> bool:
    """Rebuild per-coin qty and cost basis from this vault's strategy trades."""
    if wallet is None or not getattr(wallet, 'strategy_id', None):
        return False
    trades = (
        TradeHistory.query
        .filter_by(strategy_id=wallet.strategy_id)
        .order_by(TradeHistory.timestamp.asc(), TradeHistory.id.asc())
        .all()
    )
    if not trades:
        return False

    holdings = {}
    for trade in trades:
        key = _norm_hold_symbol(trade.symbol)
        if not key:
            continue
        qty = max(0.0, float(trade.amount or 0.0))
        cost = max(0.0, float(getattr(trade, 'gross_cost', 0.0) or trade.cost or 0.0))
        slot = holdings.setdefault(key, {'qty': 0.0, 'cost_basis': 0.0})
        side = str(trade.side or '').upper()
        if side == 'BUY':
            slot['qty'] += qty
            slot['cost_basis'] += cost
        elif side == 'SELL':
            before = slot['qty']
            sold = min(qty, before) if before > 0 else 0.0
            proportion = min(1.0, sold / before) if before > 1e-12 else 0.0
            slot['qty'] = max(0.0, before - sold)
            slot['cost_basis'] = max(0.0, slot['cost_basis'] * (1.0 - proportion))
    save_wallet_holdings(wallet, holdings)
    return True


def ensure_wallet_holdings(wallet) -> dict:
    """Load holdings, rebuilding from trade history when a multi-coin vault was stored as one mixed qty."""
    if wallet is None:
        return {}
    raw = str(getattr(wallet, 'holdings_json', '') or '').strip()
    if raw and raw not in ('{}', 'null', 'None'):
        return load_wallet_holdings(wallet)

    # '{}' is a valid empty book after a full sell. Rebuild only for legacy vaults
    # that still have a mixed held_qty and have never stored per-coin holdings.
    legacy_qty = max(0.0, float(getattr(wallet, 'held_qty', 0.0) or 0.0))
    if (
        str(getattr(wallet, 'wallet_type', '') or '').upper() == 'BOT_VAULT'
        and legacy_qty > 1e-12
        and rebuild_vault_holdings_from_trades(wallet)
    ):
        return load_wallet_holdings(wallet)
    return load_wallet_holdings(wallet)


def wallet_holding_qty(wallet, symbol: str) -> float:
    holdings = ensure_wallet_holdings(wallet)
    key = _norm_hold_symbol(symbol)
    if not key:
        return 0.0
    return max(0.0, float((holdings.get(key) or {}).get('qty') or 0.0))


def ensure_default_wallets(user_id, initial_main_thb=0.0):
    """Ensure the 4 core logical wallets exist for this user and return all user wallets."""
    existing = WalletAccount.query.filter_by(user_id=user_id).order_by(WalletAccount.id.asc()).all()
    existing_codes = {w.code for w in existing}
    created_any = False

    for spec in DEFAULT_WALLETS:
        if spec['code'] not in existing_codes:
            bal = max(0.0, float(initial_main_thb or 0.0)) if spec['code'] == 'MAIN' else 0.0
            w = WalletAccount(
                user_id=user_id,
                code=spec['code'],
                name=spec['name'],
                wallet_type=spec['wallet_type'],
                balance_thb=bal,
                total_deposited_thb=bal,
                is_locked=spec['is_locked'],
                color=spec['color'],
                icon=spec['icon'],
                description=spec['description'],
            )
            db.session.add(w)
            created_any = True

    if created_any:
        db.session.commit()
        existing = WalletAccount.query.filter_by(user_id=user_id).order_by(WalletAccount.id.asc()).all()
    return existing


def get_default_wallet_for_strategy(user_id, strategy_type):
    """Suggest the appropriate default wallet (SAVINGS for long-term, TRADING for active)."""
    wallets = ensure_default_wallets(user_id)
    st = str(strategy_type or 'DCA').strip().upper()
    target_code = 'SAVINGS' if st in ('DCA', 'VALUE_AVG', 'REBALANCE') else 'TRADING'
    for w in wallets:
        if w.code == target_code:
            return w
    return wallets[0] if wallets else None


def create_dedicated_bot_wallet(user_id: int, strategy: TradeSettings) -> WalletAccount:
    """Create (or reuse) a dedicated BOT_VAULT wallet isolated to a single strategy."""
    ensure_default_wallets(user_id)
    code = f'BOT_{strategy.id}'
    existing = WalletAccount.query.filter_by(user_id=user_id, code=code).first()
    if existing is None and getattr(strategy, 'id', None):
        existing = WalletAccount.query.filter_by(user_id=user_id, strategy_id=strategy.id).first()

    if existing is not None:
        existing.strategy_id = strategy.id
        if not existing.held_symbol:
            existing.held_symbol = strategy.symbol
        strategy.wallet_id = existing.id
        db.session.commit()
        return existing

    from app.entitlements import can_create_bot_vault
    from app.models import User
    owner = db.session.get(User, user_id)
    ok_vault, vault_reason = can_create_bot_vault(owner)
    if not ok_vault:
        raise ValueError(vault_reason)

    base = str(strategy.symbol or 'COIN').upper().replace('_THB', '').replace('THB_', '')
    stype = str(strategy.strategy_type or 'BOT').upper()
    w = WalletAccount(
        user_id=user_id,
        code=code[:32],
        name=f'กระเป๋าบอท #{strategy.id} {base} ({stype})'[:80],
        wallet_type='BOT_VAULT',
        balance_thb=0.0,
        is_locked=False,
        color='#1F5FA8',
        icon='fa-robot',
        description=f'กระเป๋าแยกเฉพาะบอท #{strategy.id} • {stype} {strategy.symbol}'[:200],
        strategy_id=strategy.id,
        held_symbol=strategy.symbol,
        held_qty=0.0,
        holdings_json='{}',
        cost_basis_thb=0.0,
        total_deposited_thb=0.0,
        total_fees_thb=0.0,
        realized_pnl_thb=0.0,
    )
    db.session.add(w)
    db.session.flush()
    strategy.wallet_id = w.id
    db.session.commit()
    return w


# ==========================================
# INSTITUTIONAL NET-FEE COST-BASIS ACCOUNTING
# ==========================================

def record_vault_buy_fill(wallet: WalletAccount, symbol: str, gross_spent_thb: float, fill_price: float, net_qty: float, fee_thb: float):
    """
    Record a filled BUY into a wallet vault with exact net cost-basis accounting:
    - Deducts gross_spent_thb from wallet.balance_thb
    - Adds net_qty (after exchange buy fee) to wallet.held_qty
    - Bakes full gross_spent_thb (including buy fee) into wallet.cost_basis_thb
    - Accumulates fee_thb into wallet.total_fees_thb
    """
    if wallet is None:
        return
    gross = _safe_nonneg_float(gross_spent_thb, 0.0)
    qty = _safe_nonneg_float(net_qty, 0.0)
    fee = _safe_nonneg_float(fee_thb, 0.0)
    if gross <= 0 or qty <= 0:
        return

    hold_sym = _norm_hold_symbol(symbol or wallet.held_symbol)
    holdings = ensure_wallet_holdings(wallet)
    slot = holdings.get(hold_sym, {'qty': 0.0, 'cost_basis': 0.0})
    slot['qty'] = round(float(slot.get('qty') or 0.0) + qty, 8)
    slot['cost_basis'] = round(float(slot.get('cost_basis') or 0.0) + gross, 4)
    if hold_sym:
        holdings[hold_sym] = slot

    wallet.balance_thb = round(max(0.0, float(wallet.balance_thb or 0.0) - gross), 2)
    wallet.total_fees_thb = round(float(wallet.total_fees_thb or 0.0) + fee, 4)
    save_wallet_holdings(wallet, holdings)

    db.session.add(WalletTransfer(
        user_id=wallet.user_id,
        from_wallet_id=wallet.id,
        to_wallet_id=None,
        amount_thb=round(gross, 2),
        transfer_type='BOT_TRADE',
        note=f'BUY {hold_sym or symbol} {qty:.6f} @ ฿{float(fill_price or 0):,.2f} (fee ฿{fee:,.2f})'[:200],
        timestamp=_utcnow(),
    ))


def record_vault_sell_fill(wallet: WalletAccount, symbol: str, sell_qty: float, fill_price: float, gross_proceeds: float, fee_thb: float) -> float:
    """
    Record a filled SELL out of a wallet vault with exact net-of-fee realized PnL:
    - net_proceeds = gross_proceeds - fee_thb credited back to wallet.balance_thb
    - Deducts proportional cost_basis_thb
    - realized_pnl = net_proceeds - sold_basis
    - Updates wallet.total_fees_thb & wallet.realized_pnl_thb
    Returns realized_pnl (float).
    """
    if wallet is None:
        return 0.0
    hold_sym = _norm_hold_symbol(symbol or wallet.held_symbol)
    holdings = ensure_wallet_holdings(wallet)
    slot = holdings.get(hold_sym) or {'qty': 0.0, 'cost_basis': 0.0}
    held_before = max(0.0, float(slot.get('qty') or 0.0))
    req_qty = max(0.0, float(sell_qty or 0.0))
    if held_before <= 1e-12 or req_qty <= 0:
        return 0.0
    actual_qty = min(req_qty, held_before)
    gross = _safe_nonneg_float(gross_proceeds, 0.0)
    fee = _safe_nonneg_float(fee_thb, 0.0)
    net_proceeds = max(0.0, gross - fee)

    basis_before = max(0.0, float(slot.get('cost_basis') or 0.0))
    proportion = min(1.0, actual_qty / held_before) if held_before > 1e-12 else 1.0
    sold_basis = basis_before * proportion
    realized_pnl = round(net_proceeds - sold_basis, 4)

    new_qty = max(0.0, round(held_before - actual_qty, 8))
    new_basis = max(0.0, round(basis_before - sold_basis, 4))
    if new_qty <= 1e-9:
        holdings.pop(hold_sym, None)
    else:
        holdings[hold_sym] = {'qty': new_qty, 'cost_basis': new_basis}

    wallet.balance_thb = round(float(wallet.balance_thb or 0.0) + net_proceeds, 2)
    wallet.total_fees_thb = round(float(wallet.total_fees_thb or 0.0) + fee, 4)
    wallet.realized_pnl_thb = round(float(wallet.realized_pnl_thb or 0.0) + realized_pnl, 4)
    save_wallet_holdings(wallet, holdings)

    sym_lbl = str(hold_sym or symbol or wallet.held_symbol or '').upper()[:20]
    db.session.add(WalletTransfer(
        user_id=wallet.user_id,
        from_wallet_id=None,
        to_wallet_id=wallet.id,
        amount_thb=round(net_proceeds, 2),
        transfer_type='BOT_TRADE',
        note=f'SELL {sym_lbl} {actual_qty:.6f} @ ฿{float(fill_price or 0):,.2f} (net ฿{net_proceeds:,.2f}, fee ฿{fee:,.2f})'[:200],
        timestamp=_utcnow(),
    ))
    return realized_pnl


# ==========================================
# SUMMARY & WALLET OPERATIONS
# ==========================================

def get_user_wallets_summary(user_id, bitkub_thb=None, tickers=None):
    """Return full Multi-Wallet overview, per-vault net PnL/fee accounting, bot allocations, and DCA rules."""
    wallets = ensure_default_wallets(user_id)
    strategies = TradeSettings.query.filter_by(user_id=user_id).all()
    dca_rules = WalletDcaRule.query.filter_by(user_id=user_id).order_by(WalletDcaRule.id.desc()).all()

    bots_by_wallet = {w.id: [] for w in wallets}
    for s in strategies:
        if s.wallet_id in bots_by_wallet:
            bots_by_wallet[s.wallet_id].append(s)

    rules_by_wallet = {w.id: [] for w in wallets}
    for r in dca_rules:
        if r.wallet_id in rules_by_wallet:
            rules_by_wallet[r.wallet_id].append(r)

    holdings_dirty = False
    for w in wallets:
        if str(getattr(w, 'wallet_type', '') or '').upper() == 'BOT_VAULT':
            before = str(getattr(w, 'holdings_json', '') or '')
            ensure_wallet_holdings(w)
            after = str(getattr(w, 'holdings_json', '') or '')
            if after != before:
                holdings_dirty = True
    if holdings_dirty:
        db.session.commit()

    total_vault_thb = sum(float(w.balance_thb or 0.0) for w in wallets)
    total_bot_cap_thb = sum(float(s.max_allocation_thb or 0.0) for s in strategies if s.is_active)
    total_bot_used_thb = sum(float(s.used_allocation_thb or 0.0) for s in strategies if s.is_active)
    total_vault_equity_thb = 0.0
    total_coin_value_thb = 0.0
    total_locked_equity_thb = 0.0
    total_fees_all = 0.0
    total_net_profit_all = 0.0

    tk = tickers if isinstance(tickers, dict) else {}
    wallet_cards = []
    for w in wallets:
        assigned = bots_by_wallet.get(w.id, [])
        active_assigned = [b for b in assigned if b.is_active]
        cap_sum = sum(float(b.max_allocation_thb or 0.0) for b in active_assigned)
        used_sum = sum(float(b.used_allocation_thb or 0.0) for b in active_assigned)
        bal = float(w.balance_thb or 0.0)

        holdings = ensure_wallet_holdings(w)
        holding_rows = []
        net_coin_val = 0.0
        cost_basis = 0.0
        priced_any = False
        for sym, item in holdings.items():
            qty = max(0.0, float(item.get('qty') or 0.0))
            basis = max(0.0, float(item.get('cost_basis') or 0.0))
            live_price = _resolve_ticker_price(tk, sym)
            if live_price > 0:
                gross_val = qty * live_price
                coin_val = round(gross_val * (1.0 - DEFAULT_EXCHANGE_FEE_RATE), 2)
                priced_any = True
            else:
                coin_val = round(basis, 2)
            net_coin_val += coin_val
            cost_basis += basis
            holding_rows.append({
                'symbol': sym,
                'base': sym.replace('_THB', ''),
                'qty': round(qty, 8),
                'cost_basis_thb': round(basis, 2),
                'avg_cost_net': round(basis / qty, 4) if qty > 1e-12 else 0.0,
                'live_price': round(live_price, 4),
                'net_value_thb': round(coin_val, 2),
            })
        holding_rows.sort(key=lambda row: row['net_value_thb'], reverse=True)
        net_coin_val = round(net_coin_val, 2)
        cost_basis = round(cost_basis if holdings else max(0.0, float(getattr(w, 'cost_basis_thb', 0.0) or 0.0)), 2)

        held_sym = ''
        held_qty = 0.0
        avg_cost_net = 0.0
        live_price = 0.0
        if len(holding_rows) == 1:
            held_sym = holding_rows[0]['symbol']
            held_qty = holding_rows[0]['qty']
            avg_cost_net = holding_rows[0]['avg_cost_net']
            live_price = holding_rows[0]['live_price']
        elif len(holding_rows) > 1:
            held_sym = 'MULTI'
            held_qty = 0.0

        total_dep = max(0.0, float(getattr(w, 'total_deposited_thb', 0.0) or 0.0))
        total_fees = max(0.0, float(getattr(w, 'total_fees_thb', 0.0) or 0.0))
        realized_pnl = float(getattr(w, 'realized_pnl_thb', 0.0) or 0.0)

        vault_equity = round(bal + net_coin_val, 2)
        unrealized_pnl = round(net_coin_val - cost_basis, 2) if (holding_rows and (priced_any or cost_basis > 0)) else 0.0
        net_profit = round(realized_pnl + unrealized_pnl, 2)
        if abs(net_profit) < 0.005:
            net_profit = 0.0

        denom = total_dep if total_dep > 0 else (cost_basis if cost_basis > 0 else 0.0)
        net_roi_pct = round((net_profit / denom) * 100.0, 2) if denom > 0 else 0.0
        if abs(net_roi_pct) < 0.005:
            net_roi_pct = 0.0

        total_vault_equity_thb += vault_equity
        total_coin_value_thb += net_coin_val
        if w.is_locked:
            total_locked_equity_thb += vault_equity
        total_fees_all += total_fees
        total_net_profit_all += net_profit

        wallet_cards.append({
            'wallet': w,
            'balance_thb': round(bal, 2),
            'pct_of_total': 0.0,
            'bot_count': len(assigned),
            'active_bot_count': len(active_assigned),
            'allocated_cap_thb': round(cap_sum, 2),
            'used_thb': round(used_sum, 2),
            'unallocated_thb': round(max(0.0, bal - cap_sum), 2),
            'held_symbol': held_sym,
            'held_qty': round(held_qty, 8),
            'holdings': holding_rows,
            'cost_basis_thb': round(cost_basis, 2),
            'avg_cost_net': avg_cost_net,
            'live_price': round(live_price, 4),
            'net_coin_value': net_coin_val,
            'vault_equity': vault_equity,
            'total_deposited_thb': round(total_dep, 2),
            'total_fees_thb': round(total_fees, 2),
            'realized_pnl_thb': round(realized_pnl, 2),
            'unrealized_pnl_thb': unrealized_pnl,
            'net_profit_thb': net_profit,
            'net_roi_pct': net_roi_pct,
            'dca_rules': rules_by_wallet.get(w.id, []),
        })

    equity_base = total_vault_equity_thb if total_vault_equity_thb > 0 else total_vault_thb
    for card in wallet_cards:
        share = card['vault_equity'] if total_vault_equity_thb > 0 else card['balance_thb']
        card['pct_of_total'] = round((share / equity_base * 100.0), 1) if equity_base > 0 else 0.0

    transfers = (
        WalletTransfer.query
        .filter_by(user_id=user_id)
        .order_by(WalletTransfer.timestamp.desc(), WalletTransfer.id.desc())
        .limit(30)
        .all()
    )
    wallet_name_map = {w.id: w.name for w in wallets}

    return {
        'wallets': wallets,
        'wallet_cards': wallet_cards,
        'wallet_card_map': {c['wallet'].id: c for c in wallet_cards},
        'wallet_map': {w.id: w for w in wallets},
        'wallet_name_map': wallet_name_map,
        'dca_rules': dca_rules,
        'total_vault_thb': round(total_vault_thb, 2),
        'total_vault_equity_thb': round(total_vault_equity_thb, 2),
        'total_coin_value_thb': round(total_coin_value_thb, 2),
        'total_fees_thb': round(total_fees_all, 2),
        'total_net_profit_thb': round(total_net_profit_all, 2),
        'total_locked_thb': round(total_locked_equity_thb, 2),
        'total_locked_cash_thb': round(sum(float(w.balance_thb or 0.0) for w in wallets if w.is_locked), 2),
        'total_bot_cap_thb': round(total_bot_cap_thb, 2),
        'total_bot_used_thb': round(total_bot_used_thb, 2),
        'bitkub_thb': round(float(bitkub_thb), 2) if bitkub_thb is not None else None,
        'over_allocated': (bitkub_thb is not None and total_vault_thb > float(bitkub_thb) + 0.01),
        'transfers': transfers,
    }


def _reconstruct_strategy_holdings(strategy_id):
    holdings = {}
    if not strategy_id:
        return holdings
    trades = (
        TradeHistory.query
        .filter_by(strategy_id=strategy_id)
        .order_by(TradeHistory.timestamp.asc(), TradeHistory.id.asc())
        .all()
    )
    for trade in trades:
        key = _norm_hold_symbol(trade.symbol)
        if not key:
            continue
        qty = max(0.0, float(trade.amount or 0.0))
        slot = holdings.setdefault(key, 0.0)
        side = str(trade.side or '').upper()
        if side == 'BUY':
            holdings[key] = slot + qty
        elif side == 'SELL':
            holdings[key] = max(0.0, slot - qty)
    return {sym: round(qty, 8) for sym, qty in holdings.items() if qty > 1e-10}


def build_fund_snapshots(strategies, basket_map, tickers=None, wallet_map=None):
    """Current fund allocation with live THB amounts for donut charts."""
    tk = tickers if isinstance(tickers, dict) else {}
    wallets = wallet_map if isinstance(wallet_map, dict) else {}
    snapshots = {}
    for strategy in strategies or []:
        basket = (basket_map or {}).get(strategy.id) or []
        if str(getattr(strategy, 'strategy_type', '') or '').upper() != 'REBALANCE' or not basket:
            continue

        wallet = wallets.get(getattr(strategy, 'wallet_id', None))
        qty_map = {}
        cash_thb = 0.0
        if wallet is not None and str(getattr(wallet, 'wallet_type', '') or '').upper() == 'BOT_VAULT':
            holdings = ensure_wallet_holdings(wallet)
            qty_map = {sym: float(item.get('qty') or 0.0) for sym, item in holdings.items()}
            cash_thb = max(0.0, float(wallet.balance_thb or 0.0))
        else:
            qty_map = _reconstruct_strategy_holdings(strategy.id)
            if wallet is not None:
                cash_thb = max(0.0, float(wallet.balance_thb or 0.0))
            else:
                cash_thb = max(0.0, float(getattr(strategy, 'current_cash_qty', 0.0) or 0.0))

        legs = []
        total_value = cash_thb
        seen = set()
        for leg in basket:
            raw_sym = str(leg.get('symbol') or '').upper()
            target_pct = float(leg.get('target_pct') or 0.0)
            if raw_sym in ('THB', 'THB_THB'):
                legs.append({
                    'symbol': 'THB',
                    'base': 'THB',
                    'target_pct': round(target_pct, 2),
                    'qty': round(cash_thb, 2),
                    'price': 1.0,
                    'value_thb': round(cash_thb, 2),
                    'current_pct': 0.0,
                })
                seen.add('THB')
                continue
            key = _norm_hold_symbol(raw_sym)
            qty = max(0.0, float(qty_map.get(key) or 0.0))
            price = _resolve_ticker_price(tk, key)
            value = round(qty * price, 2) if price > 0 else 0.0
            total_value += value
            seen.add(key)
            legs.append({
                'symbol': key,
                'base': key.replace('_THB', ''),
                'target_pct': round(target_pct, 2),
                'qty': round(qty, 8),
                'price': round(price, 4),
                'value_thb': value,
                'current_pct': 0.0,
            })

        for key, qty in qty_map.items():
            if key in seen or qty <= 1e-12:
                continue
            price = _resolve_ticker_price(tk, key)
            value = round(qty * price, 2) if price > 0 else 0.0
            total_value += value
            legs.append({
                'symbol': key,
                'base': key.replace('_THB', ''),
                'target_pct': 0.0,
                'qty': round(qty, 8),
                'price': round(price, 4),
                'value_thb': value,
                'current_pct': 0.0,
            })

        if 'THB' not in seen and cash_thb > 0:
            legs.append({
                'symbol': 'THB',
                'base': 'THB',
                'target_pct': 0.0,
                'qty': round(cash_thb, 2),
                'price': 1.0,
                'value_thb': round(cash_thb, 2),
                'current_pct': 0.0,
            })

        total_value = round(total_value, 2)
        for leg in legs:
            leg['current_pct'] = round((leg['value_thb'] / total_value) * 100.0, 1) if total_value > 0 else 0.0

        snapshots[strategy.id] = {
            'total_thb': total_value,
            'cash_thb': round(cash_thb, 2),
            'coin_thb': round(max(0.0, total_value - cash_thb), 2),
            'legs': legs,
        }
    return snapshots


def transfer_between_wallets(user_id, from_wallet_id, to_wallet_id, amount_thb, note='', transfer_type='TRANSFER', commit=True):
    """Atomically transfer THB between two logical wallets owned by the same user."""
    try:
        amt = float(amount_thb if amount_thb is not None else 0.0)
    except (TypeError, ValueError):
        return False, 'จำนวนเงินโอนไม่ถูกต้อง'
    if not math.isfinite(amt) or amt <= 0:
        return False, 'จำนวนเงินโอนต้องมากกว่า 0 บาท'
    amt = round(amt, 2)
    if amt <= 0:
        return False, 'จำนวนเงินโอนต้องมากกว่า 0 บาท'
    try:
        from_id = int(from_wallet_id)
        to_id = int(to_wallet_id)
    except (TypeError, ValueError):
        return False, 'ไม่พบกระเป๋าที่เลือก'
    if from_id == to_id:
        return False, 'กรุณาเลือกกระเป๋าต้นทางและปลายทางที่ต่างกัน'

    pair_ids = sorted({from_id, to_id})
    locked_rows = (
        WalletAccount.query.filter(WalletAccount.id.in_(pair_ids), WalletAccount.user_id == user_id)
        .order_by(WalletAccount.id.asc())
        .with_for_update()
        .all()
    )
    row_map = {w.id: w for w in locked_rows}
    src = row_map.get(from_id)
    dst = row_map.get(to_id)
    if not src or not dst:
        return False, 'ไม่พบกระเป๋าที่เลือก'
    if float(src.balance_thb or 0.0) < amt:
        return False, f'ยอดเงินใน {src.name} ไม่เพียงพอ (คงเหลือ ฿{float(src.balance_thb or 0.0):,.2f})'

    src.balance_thb = round(float(src.balance_thb or 0.0) - amt, 2)
    dst.balance_thb = round(float(dst.balance_thb or 0.0) + amt, 2)
    if src.code != 'MAIN':
        src_dep = float(src.total_deposited_thb or 0.0)
        if src_dep > 0:
            src.total_deposited_thb = round(max(0.0, src_dep - amt), 2)
    if dst.code != 'MAIN':
        dst.total_deposited_thb = round(float(dst.total_deposited_thb or 0.0) + amt, 2)

    tx = WalletTransfer(
        user_id=user_id,
        from_wallet_id=src.id,
        to_wallet_id=dst.id,
        amount_thb=amt,
        transfer_type=transfer_type,
        note=(note or f'โอนจาก {src.name} ไป {dst.name}')[:200],
        timestamp=_utcnow(),
    )
    db.session.add(tx)
    if commit:
        try:
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            logger.error('transfer_between_wallets commit error: %s', exc)
            return False, 'ไม่สามารถบันทึกการโอนได้ กรุณาลองใหม่'
    return True, f'โอน ฿{amt:,.2f} จาก {src.name} → {dst.name} สำเร็จ'


def topup_wallet_from_main(user_id, target_wallet_id, amount_thb, note='', transfer_type='TRANSFER'):
    """Transfer THB from user's MAIN wallet into target sub-wallet / BOT_VAULT."""
    wallets = ensure_default_wallets(user_id)
    main_w = next((w for w in wallets if w.code == 'MAIN'), None)
    if not main_w:
        return False, 'ไม่พบกระเป๋าหลัก (Main)'
    if int(target_wallet_id or 0) == main_w.id:
        return deposit_or_adjust_wallet(user_id, main_w.id, amount_thb, mode='add', note=note)
    return transfer_between_wallets(
        user_id,
        main_w.id,
        int(target_wallet_id),
        amount_thb,
        note=note or 'เติมเงินจากกระเป๋าหลัก',
        transfer_type=transfer_type,
    )


def deposit_or_adjust_wallet(user_id, wallet_id, amount_thb, mode='add', note=''):
    """Top up or set balance of a wallet (e.g., syncing THB capital into Main Wallet)."""
    try:
        amt = float(amount_thb or 0.0)
    except (TypeError, ValueError):
        return False, 'จำนวนเงินไม่ถูกต้อง'
    if not math.isfinite(amt) or amt < 0:
        return False, 'จำนวนเงินต้องไม่ติดลบ'
    amt = round(amt, 2)
    w = WalletAccount.query.filter_by(id=wallet_id, user_id=user_id).with_for_update().first()
    if not w:
        return False, 'ไม่พบกระเป๋าที่เลือก'

    if mode == 'set':
        delta = round(amt - float(w.balance_thb or 0.0), 2)
        w.balance_thb = amt
        if delta > 0:
            w.total_deposited_thb = round(float(w.total_deposited_thb or 0.0) + delta, 2)
        tx_amt = abs(delta)
        tx_type = 'ADJUST'
    else:
        if amt <= 0:
            return False, 'กรุณาระบุจำนวนเงินที่ต้องการเติม'
        w.balance_thb = round(float(w.balance_thb or 0.0) + amt, 2)
        w.total_deposited_thb = round(float(w.total_deposited_thb or 0.0) + amt, 2)
        tx_amt = amt
        tx_type = 'DEPOSIT'

    if tx_amt > 0:
        db.session.add(WalletTransfer(
            user_id=user_id,
            from_wallet_id=None,
            to_wallet_id=w.id,
            amount_thb=round(tx_amt, 2),
            transfer_type=tx_type,
            note=(note or f'เติม/ปรับยอด {w.name}')[:200],
            timestamp=_utcnow(),
        ))
    try:
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('deposit_or_adjust_wallet commit error: %s', exc)
        return False, 'ไม่สามารถอัปเดตยอดกระเป๋าได้ กรุณาลองใหม่'
    return True, f'อัปเดตยอด {w.name} เป็น ฿{w.balance_thb:,.2f} เรียบร้อยแล้ว'


def sync_main_wallet_with_bitkub(user_id, bitkub_thb):
    """Sync total real Bitkub THB into Main Wallet without disturbing allocated sub-wallets."""
    try:
        real_thb = float(bitkub_thb if bitkub_thb is not None else 0.0)
    except (TypeError, ValueError):
        return False, 'ยอดเงินบาทจาก Bitkub ไม่ถูกต้อง'
    if not math.isfinite(real_thb) or real_thb < 0:
        return False, 'ยอดเงินบาทจาก Bitkub ไม่ถูกต้อง'
    real_thb = round(real_thb, 2)
    wallets = ensure_default_wallets(user_id)
    main_w = next((w for w in wallets if w.code == 'MAIN'), None)
    if not main_w:
        return False, 'ไม่พบกระเป๋าหลัก'
    sub_total = sum(float(w.balance_thb or 0.0) for w in wallets if w.id != main_w.id)
    target_main = max(0.0, round(real_thb - sub_total, 2))
    main_w.balance_thb = target_main
    db.session.add(WalletTransfer(
        user_id=user_id,
        from_wallet_id=None,
        to_wallet_id=main_w.id,
        amount_thb=real_thb,
        transfer_type='ADJUST',
        note=f'ซิงก์ยอดเงินบาทจาก Bitkub (฿{real_thb:,.2f})',
        timestamp=_utcnow(),
    ))
    try:
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('sync_main_wallet_with_bitkub commit error: %s', exc)
        return False, 'ไม่สามารถซิงก์ยอดกระเป๋าได้ กรุณาลองใหม่'
    return True, f'ซิงก์ยอดจาก Bitkub เรียบร้อย (กระเป๋าหลักคงเหลือ ฿{target_main:,.2f})'


def create_custom_wallet(user_id, name, initial_thb=0.0, color='#1F5FA8', icon='fa-piggy-bank', description='', is_locked=False):
    """Create a custom sub-wallet vault for a user."""
    clean_name = (name or '').strip()[:80]
    if not clean_name:
        return False, 'กรุณาระบุชื่อกระเป๋า'
    try:
        init_raw = float(initial_thb if initial_thb is not None else 0.0)
    except (TypeError, ValueError):
        return False, 'จำนวนเงินเริ่มต้นไม่ถูกต้อง'
    if not math.isfinite(init_raw) or init_raw < 0:
        return False, 'จำนวนเงินเริ่มต้นต้องไม่ติดลบ'
    slug = re.sub(r'[^A-Z0-9]+', '_', clean_name.upper()).strip('_')[:16] or 'VAULT'
    code = f'CUSTOM_{slug}_{secrets.token_hex(2).upper()}'[:32]
    init_bal = round(init_raw, 2)
    w = WalletAccount(
        user_id=user_id,
        code=code,
        name=clean_name,
        wallet_type='CUSTOM',
        balance_thb=init_bal,
        total_deposited_thb=init_bal,
        is_locked=bool(is_locked),
        color=(color or '#1F5FA8')[:24],
        icon=(icon or 'fa-wallet')[:40],
        description=(description or '')[:200],
    )
    try:
        db.session.add(w)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('create_custom_wallet commit error: %s', exc)
        return False, 'ไม่สามารถสร้างกระเป๋าได้ กรุณาลองใหม่'
    return True, f'สร้างกระเป๋า "{clean_name}" เรียบร้อยแล้ว'


# ==========================================
# AUTO-SAVE WALLET DCA RULES (CRUD + SCHEDULER)
# ==========================================

def upsert_wallet_dca_rule(user_id, wallet_id, amount_thb, interval='daily', schedule_time='09:00', day_of_week=0, day_of_month=1, source_wallet_id=None, rule_id=None):
    """Create or update a scheduled Auto-Save Wallet DCA transfer rule (owner-only)."""
    try:
        amt = float(amount_thb if amount_thb is not None else 0.0)
    except (TypeError, ValueError):
        return False, 'จำนวนเงินออมอัตโนมัติไม่ถูกต้อง', None
    if not math.isfinite(amt) or amt < MIN_WALLET_ORDER_THB:
        return False, f'จำนวนเงินออมอัตโนมัติต้องอย่างน้อย {MIN_WALLET_ORDER_THB:.0f} บาท', None

    try:
        dst_id = int(wallet_id or 0)
    except (TypeError, ValueError):
        return False, 'ไม่พบกระเป๋าปลายทาง', None
    dst = WalletAccount.query.filter_by(id=dst_id, user_id=user_id).first()
    if not dst:
        return False, 'ไม่พบกระเป๋าปลายทาง', None

    wallets = ensure_default_wallets(user_id)
    main_w = next((w for w in wallets if w.code == 'MAIN'), None)
    try:
        src_id = int(source_wallet_id) if source_wallet_id else (main_w.id if main_w else None)
    except (TypeError, ValueError):
        return False, 'ไม่พบกระเป๋าต้นทาง', None
    if src_id:
        src = WalletAccount.query.filter_by(id=src_id, user_id=user_id).first()
        if not src:
            return False, 'ไม่พบกระเป๋าต้นทาง', None
        if src.id == dst.id:
            return False, 'กระเป๋าต้นทางและปลายทางต้องต่างกัน', None

    iv = str(interval or 'daily').strip().lower()
    if iv not in ('daily', 'weekly', 'monthly'):
        iv = 'daily'
    stime = str(schedule_time or '09:00').strip()
    if not _HHMM_RE.match(stime):
        stime = '09:00'
    try:
        dow = max(0, min(6, int(day_of_week or 0)))
    except (TypeError, ValueError):
        dow = 0
    try:
        dom = max(1, min(28, int(day_of_month or 1)))
    except (TypeError, ValueError):
        dom = 1

    rule = None
    if rule_id:
        try:
            rid = int(rule_id)
        except (TypeError, ValueError):
            return False, 'ไม่พบกฎออมอัตโนมัติ', None
        rule = WalletDcaRule.query.filter_by(id=rid, user_id=user_id).first()
        if rule is None:
            return False, 'ไม่พบกฎออมอัตโนมัติ', None
    if rule is None:
        rule = WalletDcaRule(user_id=user_id, wallet_id=dst.id, created_at=_utcnow())
        db.session.add(rule)

    rule.wallet_id = dst.id
    rule.source_wallet_id = src_id
    rule.amount_thb = round(amt, 2)
    rule.interval = iv
    rule.schedule_time = stime
    rule.day_of_week = dow
    rule.day_of_month = dom
    rule.is_active = True
    try:
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('upsert_wallet_dca_rule commit error: %s', exc)
        return False, 'ไม่สามารถบันทึกกฎออมอัตโนมัติได้ กรุณาลองใหม่', None
    return True, f'บันทึกกฎออมอัตโนมัติ ฿{amt:,.0f} ({iv} {stime}) → {dst.name} แล้ว', rule


def toggle_wallet_dca_rule(user_id, rule_id):
    try:
        rid = int(rule_id or 0)
    except (TypeError, ValueError):
        return False, 'ไม่พบกฎออมอัตโนมัติ'
    rule = WalletDcaRule.query.filter_by(id=rid, user_id=user_id).first()
    if not rule:
        return False, 'ไม่พบกฎออมอัตโนมัติ'
    rule.is_active = not bool(rule.is_active)
    try:
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('toggle_wallet_dca_rule commit error: %s', exc)
        return False, 'ไม่สามารถอัปเดตกฎออมอัตโนมัติได้'
    return True, ('เปิดใช้งานกฎออมอัตโนมัติแล้ว' if rule.is_active else 'หยุดกฎออมอัตโนมัติชั่วคราวแล้ว')


def delete_wallet_dca_rule(user_id, rule_id):
    try:
        rid = int(rule_id or 0)
    except (TypeError, ValueError):
        return False, 'ไม่พบกฎออมอัตโนมัติ'
    rule = WalletDcaRule.query.filter_by(id=rid, user_id=user_id).first()
    if not rule:
        return False, 'ไม่พบกฎออมอัตโนมัติ'
    try:
        db.session.delete(rule)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('delete_wallet_dca_rule commit error: %s', exc)
        return False, 'ไม่สามารถลบกฎออมอัตโนมัติได้'
    return True, 'ลบกฎออมอัตโนมัติเรียบร้อยแล้ว'


def _is_wallet_dca_due(rule: WalletDcaRule, now_bkk: datetime) -> bool:
    stime = rule.schedule_time if (rule.schedule_time and _HHMM_RE.match(rule.schedule_time)) else '09:00'
    if now_bkk.strftime('%H:%M') < stime:
        return False

    last_bkk = None
    if rule.last_run_at:
        last_bkk = rule.last_run_at.replace(tzinfo=timezone.utc).astimezone(BKK_TZ)

    iv = (rule.interval or 'daily').lower()
    if iv == 'daily':
        return last_bkk is None or last_bkk.date() < now_bkk.date()
    if iv == 'weekly':
        if now_bkk.weekday() != int(rule.day_of_week or 0):
            return False
        return last_bkk is None or last_bkk.date() < now_bkk.date()
    if iv == 'monthly':
        if now_bkk.day != int(rule.day_of_month or 1):
            return False
        return last_bkk is None or (last_bkk.year, last_bkk.month) < (now_bkk.year, now_bkk.month)
    return False


def run_wallet_dca_rules_cycle(app, now_bkk: datetime = None) -> int:
    """1-min Asia/Bangkok scheduler job executing due Auto-Save Wallet DCA transfers."""
    executed = 0
    with app.app_context():
        try:
            rules = WalletDcaRule.query.filter_by(is_active=True).order_by(WalletDcaRule.id.asc()).all()
            if not rules:
                return 0
            now_local = now_bkk if now_bkk is not None else datetime.now(BKK_TZ)
            for rule in rules:
                try:
                    if not _is_wallet_dca_due(rule, now_local):
                        continue
                    src_id = rule.source_wallet_id
                    if not src_id:
                        main_w = WalletAccount.query.filter_by(user_id=rule.user_id, code='MAIN').first()
                        src_id = main_w.id if main_w else None
                    if not src_id:
                        continue
                    ok, msg = transfer_between_wallets(
                        rule.user_id,
                        src_id,
                        rule.wallet_id,
                        rule.amount_thb,
                        note=f'ออมอัตโนมัติ ({rule.interval} {rule.schedule_time})',
                        transfer_type='AUTO_DCA',
                        commit=False,
                    )
                    if ok:
                        rule.last_run_at = _utcnow()
                        db.session.commit()
                        executed += 1
                    else:
                        db.session.rollback()
                        logger.info('WalletDcaRule #%s skipped: %s', rule.id, msg)
                except Exception as exc:
                    logger.warning('WalletDcaRule #%s error: %s', getattr(rule, 'id', None), exc)
                    try:
                        db.session.rollback()
                    except Exception:
                        pass
        except Exception as exc:
            logger.error('run_wallet_dca_rules_cycle error: %s', exc)
            try:
                db.session.rollback()
            except Exception:
                pass
    return executed


# ==========================================
# BOT BUDGET GUARD & FLOW HELPERS
# ==========================================

def check_and_cap_bot_buy(strategy: TradeSettings, requested_thb: float):
    """
    Enforce BOTH:
      1) Assigned Wallet Lock & Balance protection (prevents touching Main Wallet / other vaults)
      2) Per-Strategy Hard Budget Cap (max_allocation_thb - used_allocation_thb)
    Returns (allowed: bool, capped_thb: float, reason: str).
    """
    allowed_thb = _safe_nonneg_float(requested_thb, 0.0)
    if not math.isfinite(allowed_thb) or allowed_thb < MIN_WALLET_ORDER_THB:
        return False, 0.0, 'Order below minimum 10 THB'

    # 1. Check Per-Strategy Hard Budget Cap
    max_cap = _safe_nonneg_float(getattr(strategy, 'max_allocation_thb', 0.0), 0.0)
    used_cap = _safe_nonneg_float(getattr(strategy, 'used_allocation_thb', 0.0), 0.0)
    if max_cap > 0:
        remaining_cap = max(0.0, max_cap - used_cap)
        if remaining_cap < MIN_WALLET_ORDER_THB:
            return False, 0.0, f'Reached bot budget cap (฿{used_cap:,.2f} / ฿{max_cap:,.2f})'
        allowed_thb = min(allowed_thb, remaining_cap)

    # 2. Check Source Wallet Lock & Balance
    wallet_id = getattr(strategy, 'wallet_id', None)
    if wallet_id:
        wallet = db.session.get(WalletAccount, wallet_id)
        if wallet is not None:
            if wallet.user_id != strategy.user_id:
                return False, 0.0, 'Assigned wallet does not belong to user'
            if wallet.is_locked:
                return False, 0.0, f'Source wallet "{wallet.name}" is locked'
            w_bal = _safe_nonneg_float(wallet.balance_thb, 0.0)
            if w_bal < MIN_WALLET_ORDER_THB:
                return False, 0.0, f'Insufficient balance in "{wallet.name}" (฿{w_bal:,.2f})'
            allowed_thb = min(allowed_thb, w_bal)

    if not math.isfinite(allowed_thb) or allowed_thb < MIN_WALLET_ORDER_THB:
        return False, 0.0, 'Remaining budget below 10 THB minimum'
    return True, round(allowed_thb, 2), ''


def record_bot_wallet_flow(strategy: TradeSettings, side: str, cost_thb: float):
    """Update assigned wallet balance and bot used_allocation_thb after a filled trade."""
    cost = max(0.0, float(cost_thb or 0.0))
    if cost <= 0:
        return
    side_u = (side or '').upper()
    used_now = float(getattr(strategy, 'used_allocation_thb', 0.0) or 0.0)
    wallet_id = getattr(strategy, 'wallet_id', None)
    wallet = db.session.get(WalletAccount, wallet_id) if wallet_id else None
    if wallet and wallet.user_id != strategy.user_id:
        wallet = None

    if side_u == 'BUY':
        strategy.used_allocation_thb = round(used_now + cost, 2)
        if wallet:
            wallet.balance_thb = round(max(0.0, float(wallet.balance_thb or 0.0) - cost), 2)
            db.session.add(WalletTransfer(
                user_id=strategy.user_id,
                from_wallet_id=wallet.id,
                to_wallet_id=None,
                amount_thb=round(cost, 2),
                transfer_type='BOT_TRADE',
                note=f'Bot BUY {strategy.symbol} ({strategy.strategy_type})'[:200],
                timestamp=_utcnow(),
            ))
    elif side_u == 'SELL':
        strategy.used_allocation_thb = round(max(0.0, used_now - cost), 2)
        if wallet:
            wallet.balance_thb = round(float(wallet.balance_thb or 0.0) + cost, 2)
            db.session.add(WalletTransfer(
                user_id=strategy.user_id,
                from_wallet_id=None,
                to_wallet_id=wallet.id,
                amount_thb=round(cost, 2),
                transfer_type='BOT_TRADE',
                note=f'Bot SELL {strategy.symbol} ({strategy.strategy_type})'[:200],
                timestamp=_utcnow(),
            ))
