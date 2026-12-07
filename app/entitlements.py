"""Centralized Membership Tier Quota Engine & Atomic Credit Ledger."""

from datetime import datetime, timedelta
from sqlalchemy import func

from app import db
from app.models import CreditTransaction, SmartTrade, TradeSettings, User, WalletAccount


TIER_LIMITS = {
    'FREE': {
        'code': 'FREE',
        'name_th': 'ฟรี (Free)',
        'name_en': 'Free',
        'max_live_bots': 0,
        'max_paper_bots': 3,
        'max_smart_trades': 2,
        'max_bot_vaults': 1,
        'monthly_free_credits': 0,
        'allow_live_trading': False,
        'allow_webhooks': False,
    },
    'TRIAL': {
        'code': 'TRIAL',
        'name_th': 'ทดลองใช้ฟรี (Trial)',
        'name_en': 'Free Trial',
        'max_live_bots': 2,
        'max_paper_bots': 10,
        'max_smart_trades': 5,
        'max_bot_vaults': 3,
        'monthly_free_credits': 0,
        'allow_live_trading': True,
        'allow_webhooks': True,
    },
    'PRO_MONTHLY': {
        'code': 'PRO_MONTHLY',
        'name_th': 'Pro รายเดือน',
        'name_en': 'Pro Monthly',
        'max_live_bots': 15,
        'max_paper_bots': 30,
        'max_smart_trades': 25,
        'max_bot_vaults': 15,
        'monthly_free_credits': 300,
        'allow_live_trading': True,
        'allow_webhooks': True,
    },
    'LIFETIME': {
        'code': 'LIFETIME',
        'name_th': 'ตลอดชีพ (Lifetime)',
        'name_en': 'Lifetime Access',
        'max_live_bots': 999,
        'max_paper_bots': 999,
        'max_smart_trades': 999,
        'max_bot_vaults': 999,
        'monthly_free_credits': 500,
        'allow_live_trading': True,
        'allow_webhooks': True,
    },
}

CREDIT_PACKS = {
    'CREDIT_STARTER': {
        'code': 'CREDIT_STARTER',
        'name_th': 'Starter Pack',
        'name_en': 'Starter Credit Pack',
        'price_thb': 99.0,
        'credits': 250,
        'per_credit_thb': 0.40,
        'bonus_label': 'เหมาะสำหรับเริ่มต้น (~0.40 ฿/Cr)',
        'popular': False,
    },
    'CREDIT_TRADER': {
        'code': 'CREDIT_TRADER',
        'name_th': 'Trader Pack',
        'name_en': 'Trader Credit Pack',
        'price_thb': 299.0,
        'credits': 900,
        'per_credit_thb': 0.33,
        'bonus_label': 'ยอดนิยม ประหยัด 17% (~0.33 ฿/Cr)',
        'popular': True,
    },
    'CREDIT_PRO': {
        'code': 'CREDIT_PRO',
        'name_th': 'Pro Pack',
        'name_en': 'Pro Credit Pack',
        'price_thb': 899.0,
        'credits': 3200,
        'per_credit_thb': 0.28,
        'bonus_label': 'คุ้มสุด ประหยัด 29% (~0.28 ฿/Cr)',
        'popular': False,
    },
}

CREDIT_COSTS = {
    'ai_analyze': 2,
    'agent_chat': 1,
    'llm_bot': 1,
}


def get_effective_tier(user) -> str:
    """Resolve user's effective membership tier considering admin status & plan expiry."""
    if user is None:
        return 'FREE'
    if getattr(user, 'is_admin', False):
        return 'LIFETIME'
    plan = (getattr(user, 'plan', '') or 'FREE').upper().strip()
    if plan == 'LIFETIME':
        return 'LIFETIME'
    if plan in ('TRIAL', 'PRO_MONTHLY'):
        if getattr(user, 'has_active_plan', False):
            return plan
        return 'FREE'
    return 'FREE'


def get_tier_limits(user) -> dict:
    """Return the TIER_LIMITS dict for the user's effective tier."""
    tier = get_effective_tier(user)
    return dict(TIER_LIMITS.get(tier, TIER_LIMITS['FREE']))


def _refresh_cached_user(user_id: int) -> None:
    """Keep any User object already in the SQLAlchemy session identity map in sync."""
    try:
        u = db.session.get(User, int(user_id))
        if u is not None:
            db.session.refresh(u)
    except Exception:
        pass


def consume_credits(user_id: int, cost: int, tx_type: str, description: str = '', ref_id: str = '') -> tuple:
    """
    Atomically deduct `cost` credits from `user_id` using a conditional SQL UPDATE
    (`WHERE id = :uid AND credit_balance >= :cost`) and append an immutable `CreditTransaction`.

    Returns `(ok: bool, balance_after: int, err_msg: str)`.
    """
    uid = int(user_id)
    amount = int(cost or 0)
    if amount <= 0:
        cur = db.session.execute(db.select(User.credit_balance).where(User.id == uid)).scalar()
        if cur is None:
            return False, 0, 'ไม่พบบัญชีผู้ใช้'
        return True, int(cur or 0), ''

    try:
        stmt = (
            db.update(User)
            .where(User.id == uid, User.credit_balance >= amount)
            .values(credit_balance=User.credit_balance - amount)
        )
        res = db.session.execute(stmt)
        if not res.rowcount:
            db.session.rollback()
            cur = db.session.execute(db.select(User.credit_balance).where(User.id == uid)).scalar()
            if cur is None:
                return False, 0, 'ไม่พบบัญชีผู้ใช้'
            cur_int = int(cur or 0)
            return (
                False,
                cur_int,
                f'เครดิตไม่เพียงพอ (ต้องใช้ {amount} Cr แต่คงเหลือ {cur_int} Cr) กรุณาเติมเครดิตที่หน้า /credits',
            )

        bal = db.session.execute(db.select(User.credit_balance).where(User.id == uid)).scalar()
        balance_after = int(bal or 0)

        tx = CreditTransaction(
            user_id=uid,
            tx_type=str(tx_type or 'SPEND').upper()[:32],
            amount=-amount,
            balance_after=balance_after,
            ref_id=str(ref_id or '')[:80],
            description=str(description or '')[:240],
            created_at=datetime.utcnow(),
        )
        db.session.add(tx)
        db.session.commit()
        _refresh_cached_user(uid)
        return True, balance_after, ''
    except Exception as exc:
        db.session.rollback()
        return False, 0, f'ไม่สามารถหักเครดิตได้: {exc}'


def grant_credits(user_id: int, amount: int, tx_type: str, description: str = '', ref_id: str = '') -> tuple:
    """
    Atomically grant (positive) or adjust/deduct (negative, floored at 0) credits
    for `user_id` and record an immutable `CreditTransaction`.

    Returns `(ok: bool, balance_after: int)`.
    """
    uid = int(user_id)
    delta = int(amount or 0)

    try:
        cur = db.session.execute(db.select(User.credit_balance).where(User.id == uid)).scalar()
        if cur is None:
            return False, 0
        cur_int = int(cur or 0)
        if delta == 0:
            return True, cur_int

        if delta > 0:
            stmt = (
                db.update(User)
                .where(User.id == uid)
                .values(credit_balance=func.coalesce(User.credit_balance, 0) + delta)
            )
            res = db.session.execute(stmt)
            if not res.rowcount:
                db.session.rollback()
                return False, 0
            actual_delta = delta
        else:
            # Admin deduction: floor at 0 so balance never becomes negative
            deduct = min(cur_int, abs(delta))
            if deduct > 0:
                stmt = (
                    db.update(User)
                    .where(User.id == uid, User.credit_balance >= deduct)
                    .values(credit_balance=User.credit_balance - deduct)
                )
                res = db.session.execute(stmt)
                if not res.rowcount:
                    db.session.rollback()
                    return False, cur_int
            actual_delta = -deduct

        bal = db.session.execute(db.select(User.credit_balance).where(User.id == uid)).scalar()
        balance_after = int(bal or 0)

        tx = CreditTransaction(
            user_id=uid,
            tx_type=str(tx_type or 'GRANT').upper()[:32],
            amount=actual_delta,
            balance_after=balance_after,
            ref_id=str(ref_id or '')[:80],
            description=str(description or '')[:240],
            created_at=datetime.utcnow(),
        )
        db.session.add(tx)
        db.session.commit()
        _refresh_cached_user(uid)
        return True, balance_after
    except Exception:
        db.session.rollback()
        return False, 0


def _pct(used: int, limit: int) -> int:
    if limit <= 0:
        return 100 if used > 0 else 0
    if limit >= 999:
        return min(100, int(round((used / 100.0) * 100))) if used > 0 else 0
    return min(100, int(round((used / float(limit)) * 100)))


def get_user_tier_usage(user) -> dict:
    """Return a structured dict of user's tier, limits, current usage counts, and credit balance."""
    tier = get_effective_tier(user)
    limits = dict(TIER_LIMITS.get(tier, TIER_LIMITS['FREE']))
    uid = int(user.id)

    live_bots = TradeSettings.query.filter_by(user_id=uid, paper_mode=False).count()
    paper_bots = TradeSettings.query.filter_by(user_id=uid, paper_mode=True).count()
    smart_trades = SmartTrade.query.filter(
        SmartTrade.user_id == uid,
        SmartTrade.status.in_(['PENDING', 'ACTIVE']),
    ).count()
    bot_vaults = WalletAccount.query.filter_by(user_id=uid, wallet_type='BOT_VAULT').count()

    return {
        'tier': tier,
        'tier_name_th': limits['name_th'],
        'tier_name_en': limits['name_en'],
        'limits': limits,
        'credit_balance': int(getattr(user, 'credit_balance', 0) or 0),
        'monthly_free_credits': int(limits.get('monthly_free_credits', 0)),
        'live_bots_used': live_bots,
        'paper_bots_used': paper_bots,
        'smart_trades_used': smart_trades,
        'bot_vaults_used': bot_vaults,
        'live_bots_pct': _pct(live_bots, limits['max_live_bots']),
        'paper_bots_pct': _pct(paper_bots, limits['max_paper_bots']),
        'smart_trades_pct': _pct(smart_trades, limits['max_smart_trades']),
        'bot_vaults_pct': _pct(bot_vaults, limits['max_bot_vaults']),
    }


def can_create_bot(user, is_paper: bool = False) -> tuple:
    """Check whether user can create another Live or Paper bot under their tier quota."""
    if user is None:
        return False, 'กรุณาเข้าสู่ระบบก่อนสร้างบอท'
    if getattr(user, 'is_admin', False):
        return True, ''

    tier = get_effective_tier(user)
    limits = TIER_LIMITS.get(tier, TIER_LIMITS['FREE'])
    paper = bool(is_paper)

    if not paper and not limits.get('allow_live_trading', False):
        return (
            False,
            f"แพ็กเกจ {limits['name_th']} รองรับเฉพาะ Paper Bot (จำลอง) กรุณาอัปเกรดเป็น Pro หรือ Lifetime เพื่อรันบอทเทรดจริง",
        )

    max_allowed = int(limits['max_paper_bots'] if paper else limits['max_live_bots'])
    current_count = TradeSettings.query.filter_by(user_id=user.id, paper_mode=paper).count()
    if current_count >= max_allowed:
        mode_label = 'Paper Bot' if paper else 'Live Bot'
        return (
            False,
            f"คุณสร้าง {mode_label} ครบโควตาของแพ็กเกจ {limits['name_th']} แล้ว ({current_count}/{max_allowed} ตัว) กรุณาอัปเกรดแพ็กเกจที่ /pricing",
        )
    return True, ''


def can_create_smart_trade(user) -> tuple:
    """Check whether user can create another active SmartTrade under their tier quota."""
    if user is None:
        return False, 'กรุณาเข้าสู่ระบบก่อนสร้าง SmartTrade'
    if getattr(user, 'is_admin', False):
        return True, ''

    tier = get_effective_tier(user)
    limits = TIER_LIMITS.get(tier, TIER_LIMITS['FREE'])
    max_allowed = int(limits['max_smart_trades'])
    current_count = SmartTrade.query.filter(
        SmartTrade.user_id == user.id,
        SmartTrade.status.in_(['PENDING', 'ACTIVE']),
    ).count()
    if current_count >= max_allowed:
        return (
            False,
            f"คุณเปิด SmartTrade ครบโควตาของแพ็กเกจ {limits['name_th']} แล้ว ({current_count}/{max_allowed} รายการ) กรุณาปิดรายการเดิมหรืออัปเกรดที่ /pricing",
        )
    return True, ''


def can_create_bot_vault(user) -> tuple:
    """Check whether user can create another dedicated BOT_VAULT under their tier quota."""
    if user is None:
        return False, 'กรุณาเข้าสู่ระบบก่อนสร้าง Bot Vault'
    if getattr(user, 'is_admin', False):
        return True, ''

    tier = get_effective_tier(user)
    limits = TIER_LIMITS.get(tier, TIER_LIMITS['FREE'])
    max_allowed = int(limits['max_bot_vaults'])
    current_count = WalletAccount.query.filter_by(user_id=user.id, wallet_type='BOT_VAULT').count()
    if current_count >= max_allowed:
        return (
            False,
            f"คุณสร้าง Bot Vault ครบโควตาของแพ็กเกจ {limits['name_th']} แล้ว ({current_count}/{max_allowed} กระเป๋า) กรุณาอัปเกรดแพ็กเกจที่ /pricing",
        )
    return True, ''


def grant_monthly_tier_credits_cycle(app) -> int:
    """
    Daily scheduler job: grant monthly recurring free credits to active PRO_MONTHLY (+300 Cr)
    and LIFETIME (+500 Cr) members when >= 30 days have passed since their last grant.
    """
    granted = 0
    with app.app_context():
        now = datetime.utcnow()
        cutoff = now - timedelta(days=30)
        candidates = User.query.filter(
            User.plan.in_(['PRO_MONTHLY', 'LIFETIME'])
        ).all()

        for u in candidates:
            if u.is_active_account is False:
                continue
            tier = get_effective_tier(u)
            if tier not in ('PRO_MONTHLY', 'LIFETIME'):
                continue
            monthly_amount = int(TIER_LIMITS[tier].get('monthly_free_credits', 0))
            if monthly_amount <= 0:
                continue
            if u.monthly_credit_grant_at is not None and u.monthly_credit_grant_at > cutoff:
                continue

            u.monthly_credit_grant_at = now
            db.session.commit()
            ok, _ = grant_credits(
                u.id,
                monthly_amount,
                'MONTHLY_GRANT',
                description=f"เครดิตฟรีประจำเดือนแพ็กเกจ {TIER_LIMITS[tier]['name_th']} (+{monthly_amount} Cr)",
                ref_id=f"MONTHLY-{now.strftime('%Y%m')}",
            )
            if ok:
                granted += 1
    return granted
