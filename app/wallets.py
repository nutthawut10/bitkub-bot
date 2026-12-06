"""
Multi-Wallet Vault & Per-Strategy Budget Allocation Manager.

Protects the user's Main Wallet by separating funds into logical sub-wallets
(MAIN, TRADING, SAVINGS, RESERVE, and custom vaults) and enforcing hard
per-strategy spending caps (max_allocation_thb).
"""

from datetime import datetime
import re

from app import db
from app.models import TradeSettings, WalletAccount, WalletTransfer

MIN_WALLET_ORDER_THB = 10.0

DEFAULT_WALLETS = [
    {
        'code': 'MAIN',
        'name': 'กระเป๋าหลัก (Main)',
        'wallet_type': 'MAIN',
        'is_locked': False,
        'color': '#007AFF',
        'icon': 'fa-building-columns',
        'description': 'เงินทุนหลักก่อนแบ่งไปเทรดหรือเก็บออม ป้องกันบอทดึงเงินเกินงบ',
    },
    {
        'code': 'TRADING',
        'name': 'กระเป๋าเทรด (Trading)',
        'wallet_type': 'TRADING',
        'is_locked': False,
        'color': '#FF9500',
        'icon': 'fa-bolt',
        'description': 'งบสำหรับบอทเทรดระยะสั้น-กลาง (RSI, Grid, AI, Breakout, Momentum)',
    },
    {
        'code': 'SAVINGS',
        'name': 'กระเป๋าเก็บออม (Savings)',
        'wallet_type': 'SAVINGS',
        'is_locked': False,
        'color': '#34C759',
        'icon': 'fa-piggy-bank',
        'description': 'งบสำหรับออมระยะยาวความเสี่ยงต่ำ (Smart DCA, Value Avg, Rebalance)',
    },
    {
        'code': 'RESERVE',
        'name': 'กระเป๋าสำรอง / ล็อกกำไร',
        'wallet_type': 'RESERVE',
        'is_locked': True,
        'color': '#5856D6',
        'icon': 'fa-vault',
        'description': 'กันเงินฉุกเฉินและล็อกกำไร (ล็อกอัตโนมัติ บอทห้ามดึงเงิน)',
    },
]


def ensure_default_wallets(user_id, initial_main_thb=0.0):
    """Ensure the 4 core logical wallets exist for this user and return all user wallets."""
    existing = WalletAccount.query.filter_by(user_id=user_id).order_by(WalletAccount.id.asc()).all()
    existing_codes = {w.code for w in existing}
    created_any = False

    for spec in DEFAULT_WALLETS:
        if spec['code'] not in existing_codes:
            bal = float(initial_main_thb or 0.0) if spec['code'] == 'MAIN' else 0.0
            w = WalletAccount(
                user_id=user_id,
                code=spec['code'],
                name=spec['name'],
                wallet_type=spec['wallet_type'],
                balance_thb=max(0.0, bal),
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


def get_user_wallets_summary(user_id, bitkub_thb=None):
    """Return full Multi-Wallet overview, bot allocations, and reconciliation vs Bitkub THB."""
    wallets = ensure_default_wallets(user_id)
    strategies = TradeSettings.query.filter_by(user_id=user_id).all()

    bots_by_wallet = {w.id: [] for w in wallets}
    for s in strategies:
        if s.wallet_id in bots_by_wallet:
            bots_by_wallet[s.wallet_id].append(s)

    total_vault_thb = sum(float(w.balance_thb or 0.0) for w in wallets)
    total_locked_thb = sum(float(w.balance_thb or 0.0) for w in wallets if w.is_locked)
    total_bot_cap_thb = sum(float(s.max_allocation_thb or 0.0) for s in strategies if s.is_active)
    total_bot_used_thb = sum(float(s.used_allocation_thb or 0.0) for s in strategies if s.is_active)

    wallet_cards = []
    for w in wallets:
        assigned = bots_by_wallet.get(w.id, [])
        active_assigned = [b for b in assigned if b.is_active]
        cap_sum = sum(float(b.max_allocation_thb or 0.0) for b in active_assigned)
        used_sum = sum(float(b.used_allocation_thb or 0.0) for b in active_assigned)
        bal = float(w.balance_thb or 0.0)
        pct_of_total = (bal / total_vault_thb * 100.0) if total_vault_thb > 0 else 0.0
        wallet_cards.append({
            'wallet': w,
            'balance_thb': bal,
            'pct_of_total': round(pct_of_total, 1),
            'bot_count': len(assigned),
            'active_bot_count': len(active_assigned),
            'allocated_cap_thb': round(cap_sum, 2),
            'used_thb': round(used_sum, 2),
            'unallocated_thb': round(max(0.0, bal - cap_sum), 2),
        })

    transfers = (
        WalletTransfer.query
        .filter_by(user_id=user_id)
        .order_by(WalletTransfer.timestamp.desc())
        .limit(30)
        .all()
    )
    wallet_name_map = {w.id: w.name for w in wallets}

    return {
        'wallets': wallets,
        'wallet_cards': wallet_cards,
        'wallet_map': {w.id: w for w in wallets},
        'wallet_name_map': wallet_name_map,
        'total_vault_thb': round(total_vault_thb, 2),
        'total_locked_thb': round(total_locked_thb, 2),
        'total_bot_cap_thb': round(total_bot_cap_thb, 2),
        'total_bot_used_thb': round(total_bot_used_thb, 2),
        'bitkub_thb': round(float(bitkub_thb), 2) if bitkub_thb is not None else None,
        'over_allocated': (bitkub_thb is not None and total_vault_thb > float(bitkub_thb) + 0.01),
        'transfers': transfers,
    }


def transfer_between_wallets(user_id, from_wallet_id, to_wallet_id, amount_thb, note='', transfer_type='TRANSFER'):
    """Atomically transfer THB between two logical wallets owned by the same user."""
    amt = float(amount_thb or 0.0)
    if amt <= 0:
        return False, 'จำนวนเงินโอนต้องมากกว่า 0 บาท'
    if from_wallet_id == to_wallet_id:
        return False, 'กรุณาเลือกกระเป๋าต้นทางและปลายทางที่ต่างกัน'

    src = WalletAccount.query.filter_by(id=from_wallet_id, user_id=user_id).first()
    dst = WalletAccount.query.filter_by(id=to_wallet_id, user_id=user_id).first()
    if not src or not dst:
        return False, 'ไม่พบกระเป๋าที่เลือก'
    if float(src.balance_thb or 0.0) < amt:
        return False, f'ยอดเงินใน {src.name} ไม่เพียงพอ (คงเหลือ ฿{float(src.balance_thb or 0.0):,.2f})'

    src.balance_thb = round(float(src.balance_thb or 0.0) - amt, 2)
    dst.balance_thb = round(float(dst.balance_thb or 0.0) + amt, 2)
    tx = WalletTransfer(
        user_id=user_id,
        from_wallet_id=src.id,
        to_wallet_id=dst.id,
        amount_thb=round(amt, 2),
        transfer_type=transfer_type,
        note=(note or f'โอนจาก {src.name} ไป {dst.name}')[:200],
        timestamp=datetime.utcnow(),
    )
    db.session.add(tx)
    db.session.commit()
    return True, f'โอน ฿{amt:,.2f} จาก {src.name} → {dst.name} สำเร็จ'


def deposit_or_adjust_wallet(user_id, wallet_id, amount_thb, mode='add', note=''):
    """Top up or set balance of a wallet (e.g., syncing THB capital into Main Wallet)."""
    amt = float(amount_thb or 0.0)
    if amt < 0:
        return False, 'จำนวนเงินต้องไม่ติดลบ'
    w = WalletAccount.query.filter_by(id=wallet_id, user_id=user_id).first()
    if not w:
        return False, 'ไม่พบกระเป๋าที่เลือก'

    if mode == 'set':
        delta = amt - float(w.balance_thb or 0.0)
        w.balance_thb = round(amt, 2)
        tx_amt = abs(delta)
        tx_type = 'ADJUST'
    else:
        if amt <= 0:
            return False, 'กรุณาระบุจำนวนเงินที่ต้องการเติม'
        w.balance_thb = round(float(w.balance_thb or 0.0) + amt, 2)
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
            timestamp=datetime.utcnow(),
        ))
    db.session.commit()
    return True, f'อัปเดตยอด {w.name} เป็น ฿{w.balance_thb:,.2f} เรียบร้อยแล้ว'


def sync_main_wallet_with_bitkub(user_id, bitkub_thb):
    """Sync total real Bitkub THB into Main Wallet without disturbing allocated sub-wallets."""
    wallets = ensure_default_wallets(user_id)
    main_w = next((w for w in wallets if w.code == 'MAIN'), None)
    if not main_w:
        return False, 'ไม่พบกระเป๋าหลัก'
    sub_total = sum(float(w.balance_thb or 0.0) for w in wallets if w.id != main_w.id)
    target_main = max(0.0, round(float(bitkub_thb or 0.0) - sub_total, 2))
    main_w.balance_thb = target_main
    db.session.add(WalletTransfer(
        user_id=user_id,
        from_wallet_id=None,
        to_wallet_id=main_w.id,
        amount_thb=round(float(bitkub_thb or 0.0), 2),
        transfer_type='ADJUST',
        note=f'ซิงก์ยอดเงินบาทจาก Bitkub (฿{float(bitkub_thb or 0.0):,.2f})',
        timestamp=datetime.utcnow(),
    ))
    db.session.commit()
    return True, f'ซิงก์ยอดจาก Bitkub เรียบร้อย (กระเป๋าหลักคงเหลือ ฿{target_main:,.2f})'


def create_custom_wallet(user_id, name, initial_thb=0.0, color='#AF52DE', icon='fa-piggy-bank', description='', is_locked=False):
    """Create a custom sub-wallet vault for a user."""
    clean_name = (name or '').strip()[:80]
    if not clean_name:
        return False, 'กรุณาระบุชื่อกระเป๋า'
    slug = re.sub(r'[^A-Z0-9]+', '_', clean_name.upper()).strip('_')[:20] or 'VAULT'
    code = f'CUSTOM_{slug}_{int(datetime.utcnow().timestamp()) % 10000}'
    w = WalletAccount(
        user_id=user_id,
        code=code,
        name=clean_name,
        wallet_type='CUSTOM',
        balance_thb=max(0.0, round(float(initial_thb or 0.0), 2)),
        is_locked=bool(is_locked),
        color=(color or '#AF52DE')[:24],
        icon=(icon or 'fa-wallet')[:40],
        description=(description or '')[:200],
    )
    db.session.add(w)
    db.session.commit()
    return True, f'สร้างกระเป๋า "{clean_name}" เรียบร้อยแล้ว'


def check_and_cap_bot_buy(strategy: TradeSettings, requested_thb: float):
    """
    Enforce BOTH:
      1) Assigned Wallet Lock & Balance protection (prevents touching Main Wallet / other vaults)
      2) Per-Strategy Hard Budget Cap (max_allocation_thb - used_allocation_thb)
    Returns (allowed: bool, capped_thb: float, reason: str).
    """
    allowed_thb = float(requested_thb or 0.0)
    if allowed_thb < MIN_WALLET_ORDER_THB:
        return False, 0.0, 'Order below minimum 10 THB'

    # 1. Check Per-Strategy Hard Budget Cap
    max_cap = float(getattr(strategy, 'max_allocation_thb', 0.0) or 0.0)
    used_cap = float(getattr(strategy, 'used_allocation_thb', 0.0) or 0.0)
    if max_cap > 0:
        remaining_cap = max(0.0, max_cap - used_cap)
        if remaining_cap < MIN_WALLET_ORDER_THB:
            return False, 0.0, f'Reached bot budget cap (฿{used_cap:,.2f} / ฿{max_cap:,.2f})'
        allowed_thb = min(allowed_thb, remaining_cap)

    # 2. Check Source Wallet Lock & Balance
    wallet_id = getattr(strategy, 'wallet_id', None)
    if wallet_id:
        wallet = db.session.get(WalletAccount, wallet_id)
        if wallet and wallet.user_id == strategy.user_id:
            if wallet.is_locked:
                return False, 0.0, f'Source wallet "{wallet.name}" is locked'
            w_bal = float(wallet.balance_thb or 0.0)
            if w_bal < MIN_WALLET_ORDER_THB:
                return False, 0.0, f'Insufficient balance in "{wallet.name}" (฿{w_bal:,.2f})'
            allowed_thb = min(allowed_thb, w_bal)

    if allowed_thb < MIN_WALLET_ORDER_THB:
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
                timestamp=datetime.utcnow(),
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
                timestamp=datetime.utcnow(),
            ))
