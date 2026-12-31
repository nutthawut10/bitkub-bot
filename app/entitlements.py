"""Free membership access for admin-approved Bitkub Bot users.

The product is free after admin approval. Credits, paid tiers, and checkout are retired.
Operational caps remain only as anti-abuse limits.
"""

from datetime import datetime

from app.models import SmartTrade, TradeSettings, User, WalletAccount


MEMBER_LIMITS = {
    'code': 'MEMBER',
    'name_th': 'สมาชิก',
    'name_en': 'Member',
    'max_live_bots': 30,
    'max_paper_bots': 50,
    'max_smart_trades': 40,
    'max_bot_vaults': 80,
    'monthly_free_credits': 0,
    'allow_live_trading': True,
    'allow_webhooks': True,
}

# Kept for import compatibility with older call sites.
TIER_LIMITS = {
    'FREE': dict(MEMBER_LIMITS, code='FREE', name_th='สมาชิก', name_en='Member'),
    'TRIAL': dict(MEMBER_LIMITS, code='TRIAL', name_th='สมาชิก', name_en='Member'),
    'PRO_MONTHLY': dict(MEMBER_LIMITS, code='PRO_MONTHLY', name_th='สมาชิก', name_en='Member'),
    'LIFETIME': dict(MEMBER_LIMITS, code='LIFETIME', name_th='สมาชิก', name_en='Member'),
    'MEMBER': dict(MEMBER_LIMITS),
}

# Legacy catalog kept so leftover payment modules can still import.
CREDIT_PACKS = {
    'CREDIT_STARTER': {
        'code': 'CREDIT_STARTER',
        'name_th': 'Starter Pack',
        'name_en': 'Starter Credit Pack',
        'price_thb': 0.0,
        'credits': 0,
        'per_credit_thb': 0.0,
        'bonus_label': '',
        'popular': False,
    },
    'CREDIT_TRADER': {
        'code': 'CREDIT_TRADER',
        'name_th': 'Trader Pack',
        'name_en': 'Trader Credit Pack',
        'price_thb': 0.0,
        'credits': 0,
        'per_credit_thb': 0.0,
        'bonus_label': '',
        'popular': False,
    },
    'CREDIT_PRO': {
        'code': 'CREDIT_PRO',
        'name_th': 'Pro Pack',
        'name_en': 'Pro Credit Pack',
        'price_thb': 0.0,
        'credits': 0,
        'per_credit_thb': 0.0,
        'bonus_label': '',
        'popular': False,
    },
}
CREDIT_COSTS = {
    'ai_analyze': 0,
    'agent_chat': 0,
    'llm_bot': 0,
}


def get_effective_tier(user) -> str:
    if user is None:
        return 'MEMBER'
    return 'MEMBER'


def get_tier_limits(user) -> dict:
    return dict(MEMBER_LIMITS)


def consume_credits(user_id: int, cost: int, tx_type: str, description: str = '', ref_id: str = '') -> tuple:
    """Credits are retired. Registered members can use AI features without a balance."""
    return True, 0, ''


def grant_credits(user_id: int, amount: int, tx_type: str, description: str = '', ref_id: str = '') -> tuple:
    """Credits are retired. Keep a no-op for leftover admin/import paths."""
    return True, 0


def _pct(used: int, limit: int) -> int:
    if limit <= 0:
        return 100 if used > 0 else 0
    if limit >= 999:
        return min(100, int(round((used / 100.0) * 100))) if used > 0 else 0
    return min(100, int(round((used / float(limit)) * 100)))


def get_user_tier_usage(user) -> dict:
    limits = dict(MEMBER_LIMITS)
    uid = int(user.id)

    live_bots = TradeSettings.query.filter_by(user_id=uid, paper_mode=False).count()
    paper_bots = TradeSettings.query.filter_by(user_id=uid, paper_mode=True).count()
    smart_trades = SmartTrade.query.filter(
        SmartTrade.user_id == uid,
        SmartTrade.status.in_(['PENDING', 'ACTIVE']),
    ).count()
    bot_vaults = WalletAccount.query.filter_by(user_id=uid, wallet_type='BOT_VAULT').count()

    return {
        'tier': 'MEMBER',
        'tier_name_th': limits['name_th'],
        'tier_name_en': limits['name_en'],
        'limits': limits,
        'credit_balance': 0,
        'monthly_free_credits': 0,
        'live_bots_used': live_bots,
        'paper_bots_used': paper_bots,
        'smart_trades_used': smart_trades,
        'bot_vaults_used': bot_vaults,
        'live_bots_pct': _pct(live_bots, limits['max_live_bots']),
        'paper_bots_pct': _pct(paper_bots, limits['max_paper_bots']),
        'smart_trades_pct': _pct(smart_trades, limits['max_smart_trades']),
        'bot_vaults_pct': _pct(bot_vaults, limits['max_bot_vaults']),
    }


def _access_block_reason(user, action_label: str) -> str:
    if user is None:
        return f'กรุณาเข้าสู่ระบบก่อน{action_label}'
    if getattr(user, 'is_active_account', True) is False:
        return 'บัญชีนี้ถูกระงับการใช้งาน'
    if not getattr(user, 'can_use_app', True):
        return 'บัญชีนี้รอแอดมินอนุมัติก่อนใช้งาน'
    return ''


def can_create_bot(user, is_paper: bool = False) -> tuple:
    blocked = _access_block_reason(user, 'สร้างบอท')
    if blocked:
        return False, blocked

    paper = bool(is_paper)
    max_allowed = int(MEMBER_LIMITS['max_paper_bots'] if paper else MEMBER_LIMITS['max_live_bots'])
    current_count = TradeSettings.query.filter_by(user_id=user.id, paper_mode=paper).count()
    if current_count >= max_allowed:
        mode_label = 'Paper Bot' if paper else 'Live Bot'
        return (
            False,
            f"คุณสร้าง {mode_label} ครบจำนวนสูงสุดแล้ว ({current_count}/{max_allowed} ตัว)",
        )
    return True, ''


def can_create_smart_trade(user) -> tuple:
    blocked = _access_block_reason(user, 'สร้าง SmartTrade')
    if blocked:
        return False, blocked

    max_allowed = int(MEMBER_LIMITS['max_smart_trades'])
    current_count = SmartTrade.query.filter(
        SmartTrade.user_id == user.id,
        SmartTrade.status.in_(['PENDING', 'ACTIVE']),
    ).count()
    if current_count >= max_allowed:
        return (
            False,
            f"คุณเปิด SmartTrade ครบจำนวนสูงสุดแล้ว ({current_count}/{max_allowed} รายการ) กรุณาปิดรายการเดิมก่อน",
        )
    return True, ''


def can_create_bot_vault(user) -> tuple:
    blocked = _access_block_reason(user, 'สร้าง Bot Vault')
    if blocked:
        return False, blocked

    max_allowed = int(MEMBER_LIMITS['max_bot_vaults'])
    current_count = WalletAccount.query.filter_by(user_id=user.id, wallet_type='BOT_VAULT').count()
    if current_count >= max_allowed:
        return (
            False,
            f"คุณสร้าง Bot Vault ครบจำนวนสูงสุดแล้ว ({current_count}/{max_allowed} กระเป๋า)",
        )
    return True, ''


def grant_monthly_tier_credits_cycle(app) -> int:
    """Credits are retired; keep the scheduler hook as a no-op."""
    return 0
