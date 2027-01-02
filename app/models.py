import base64
import hashlib
import hmac
import secrets
from datetime import datetime
from flask import current_app, has_app_context
from werkzeug.security import generate_password_hash, check_password_hash
from flask_login import UserMixin
from app import db, login_manager
from config import Config, derive_fernet_key

try:
    from cryptography.fernet import Fernet, InvalidToken
    _HAS_FERNET = True
except ImportError:
    Fernet = None
    InvalidToken = Exception
    _HAS_FERNET = False

_ENC_PREFIX_FERNET = 'enc:v1:'
_ENC_PREFIX_FALLBACK = 'enc:fb1:'


def _get_secret_material() -> str:
    if has_app_context():
        return (
            current_app.config.get('ENCRYPTION_KEY')
            or current_app.config.get('SECRET_KEY')
            or Config.SECRET_KEY
        )
    return Config.ENCRYPTION_KEY or Config.SECRET_KEY


def _fallback_keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hashlib.sha256(key + nonce + counter.to_bytes(4, 'big')).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_secret(value):
    """Encrypt an API key/secret for storage at rest. Idempotent if already encrypted."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return ''
    if text.startswith(_ENC_PREFIX_FERNET) or text.startswith(_ENC_PREFIX_FALLBACK):
        return text

    secret = _get_secret_material()
    if _HAS_FERNET:
        token = Fernet(derive_fernet_key(secret)).encrypt(text.encode('utf-8')).decode('ascii')
        return f'{_ENC_PREFIX_FERNET}{token}'

    # Stdlib HMAC-SHA256 + SHA256-CTR fallback
    key = hashlib.sha256(secret.encode('utf-8')).digest()
    nonce = secrets.token_bytes(16)
    plain = text.encode('utf-8')
    stream = _fallback_keystream(key, nonce, len(plain))
    ct = bytes(a ^ b for a, b in zip(plain, stream))
    mac = hmac.new(key, nonce + ct, hashlib.sha256).digest()
    blob = base64.urlsafe_b64encode(nonce + mac + ct).decode('ascii')
    return f'{_ENC_PREFIX_FALLBACK}{blob}'


def decrypt_secret(value):
    """Transparently decrypt stored secrets; returns legacy plaintext values as-is."""
    if value is None:
        return None
    text = str(value)
    if not text:
        return ''

    secret = _get_secret_material()
    if text.startswith(_ENC_PREFIX_FERNET):
        if not _HAS_FERNET:
            return ''
        token = text[len(_ENC_PREFIX_FERNET):].encode('ascii')
        try:
            return Fernet(derive_fernet_key(secret)).decrypt(token).decode('utf-8')
        except (InvalidToken, ValueError, TypeError):
            return ''

    if text.startswith(_ENC_PREFIX_FALLBACK):
        try:
            raw = base64.urlsafe_b64decode(text[len(_ENC_PREFIX_FALLBACK):].encode('ascii'))
            if len(raw) < 48:
                return ''
            nonce, mac, ct = raw[:16], raw[16:48], raw[48:]
            key = hashlib.sha256(secret.encode('utf-8')).digest()
            expected = hmac.new(key, nonce + ct, hashlib.sha256).digest()
            if not hmac.compare_digest(mac, expected):
                return ''
            stream = _fallback_keystream(key, nonce, len(ct))
            return bytes(a ^ b for a, b in zip(ct, stream)).decode('utf-8')
        except Exception:
            return ''

    # Backward compatibility: existing plaintext key in DB
    return text


def is_encrypted_value(value) -> bool:
    if not value or not isinstance(value, str):
        return False
    return value.startswith(_ENC_PREFIX_FERNET) or value.startswith(_ENC_PREFIX_FALLBACK)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False)
    password_hash = db.Column(db.String(256))
    _bitkub_api_key = db.Column('bitkub_api_key', db.String(512))
    _bitkub_api_secret = db.Column('bitkub_api_secret', db.String(512))

    # SaaS & RBAC (2 roles: USER | ADMIN; kept in sync with legacy is_admin)
    role = db.Column(db.String(16), default='USER', nullable=False, index=True)
    is_admin = db.Column(db.Boolean, default=False)
    is_active_account = db.Column(db.Boolean, default=True)
    approval_status = db.Column(db.String(16), default='APPROVED', index=True)  # PENDING | APPROVED | REJECTED
    approval_note = db.Column(db.String(255), default='')
    approved_at = db.Column(db.DateTime, nullable=True)
    approved_by_id = db.Column(db.Integer, nullable=True)
    plan = db.Column(db.String(20), default='MEMBER')  # MEMBER (legacy: TRIAL, PRO_MONTHLY, LIFETIME, FREE)
    plan_expires_at = db.Column(db.DateTime, nullable=True)
    paper_thb = db.Column(db.Float, default=100000.0)
    paper_holdings_json = db.Column(db.Text, default='{}')
    paper_state_json = db.Column(db.Text, default='{}')
    webhook_token = db.Column(db.String(64), default=lambda: 'tv_' + secrets.token_hex(16), unique=True, index=True)
    _notify_telegram_token = db.Column('notify_telegram_token', db.String(512), default='')
    notify_telegram_chat_id = db.Column(db.String(64), default='')
    _notify_discord_webhook = db.Column('notify_discord_webhook', db.String(512), default='')
    line_user_id = db.Column(db.String(64), default='', index=True)
    line_link_code = db.Column(db.String(20), default='', index=True)
    line_link_expires_at = db.Column(db.DateTime, nullable=True)
    line_notify_trades = db.Column(db.Boolean, default=True)
    line_notify_morning = db.Column(db.Boolean, default=True)
    line_notify_evening = db.Column(db.Boolean, default=True)
    session_version = db.Column(db.Integer, default=1)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Member Profile & Social Community fields
    display_name = db.Column(db.String(80), default='')
    bio = db.Column(db.String(280), default='')
    avatar_color = db.Column(db.String(24), default='#1F5FA8')
    avatar_url = db.Column(db.String(255), default='')
    cover_theme = db.Column(db.String(32), default='ocean')
    cover_url = db.Column(db.String(255), default='')
    trading_style = db.Column(db.String(48), default='Smart DCA')
    location = db.Column(db.String(64), default='')
    is_public_profile = db.Column(db.Boolean, default=True)

    # Risk Circuit Breaker & Referral fields
    daily_max_loss_pct = db.Column(db.Float, default=0.0)  # 0 = disabled
    referral_code = db.Column(db.String(16), default='', index=True)
    referred_by_id = db.Column(db.Integer, nullable=True, index=True)

    # Email & Production Registration Verification fields
    email = db.Column(db.String(120), default='', index=True)
    email_verified = db.Column(db.Boolean, default=False)
    email_verified_at = db.Column(db.DateTime, nullable=True)
    email_otp_hash = db.Column(db.String(256), default='')
    email_otp_expires_at = db.Column(db.DateTime, nullable=True)
    email_otp_sent_at = db.Column(db.DateTime, nullable=True)
    terms_accepted_at = db.Column(db.DateTime, nullable=True)

    # Legacy credit columns retained for schema compatibility; product is free.
    credit_balance = db.Column(db.Integer, default=0, nullable=False)
    monthly_credit_grant_at = db.Column(db.DateTime, nullable=True)

    @property
    def public_name(self) -> str:
        name = (self.display_name or '').strip()
        return name if name else self.username

    @property
    def avatar_initials(self) -> str:
        name = self.public_name.strip()
        if not name:
            return 'U'
        parts = name.split()
        if len(parts) >= 2:
            return (parts[0][0] + parts[1][0]).upper()
        return name[:2].upper()

    @property
    def role_name(self) -> str:
        from app.rbac import get_user_role
        return get_user_role(self)

    @property
    def role_label(self) -> str:
        from app.rbac import ROLE_LABELS
        return ROLE_LABELS.get(self.role_name, ROLE_LABELS['USER'])

    @property
    def is_active(self):
        return bool(True if self.is_active_account is None else self.is_active_account)

    @property
    def approval_state(self) -> str:
        if self.is_admin:
            return 'APPROVED'
        status = (self.approval_status or 'APPROVED').strip().upper()
        if status in ('PENDING', 'APPROVED', 'REJECTED'):
            return status
        return 'APPROVED'

    @property
    def is_approved(self) -> bool:
        return self.approval_state == 'APPROVED'

    @property
    def is_pending_approval(self) -> bool:
        return self.approval_state == 'PENDING'

    @property
    def can_use_app(self) -> bool:
        return bool(self.is_active and self.is_approved)

    @property
    def has_active_plan(self) -> bool:
        """Approved active accounts have full free access."""
        return bool(self.can_use_app)

    @property
    def plan_days_left(self) -> int:
        return 0

    @property
    def bitkub_api_key(self):
        return decrypt_secret(self._bitkub_api_key)

    @bitkub_api_key.setter
    def bitkub_api_key(self, value):
        self._bitkub_api_key = encrypt_secret(value) if value else value

    @property
    def bitkub_api_secret(self):
        return decrypt_secret(self._bitkub_api_secret)

    @bitkub_api_secret.setter
    def bitkub_api_secret(self, value):
        self._bitkub_api_secret = encrypt_secret(value) if value else value

    @property
    def api_keys_encrypted(self) -> bool:
        return is_encrypted_value(self._bitkub_api_key) and is_encrypted_value(self._bitkub_api_secret)

    @property
    def notify_telegram_token(self):
        return decrypt_secret(self._notify_telegram_token) or ''

    @notify_telegram_token.setter
    def notify_telegram_token(self, value):
        self._notify_telegram_token = encrypt_secret(value) if value else ''

    @property
    def notify_discord_webhook(self):
        return decrypt_secret(self._notify_discord_webhook) or ''

    @notify_discord_webhook.setter
    def notify_discord_webhook(self, value):
        self._notify_discord_webhook = encrypt_secret(value) if value else ''

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        if not self.password_hash or not password:
            return False
        return check_password_hash(self.password_hash, password)

    trade_settings = db.relationship('TradeSettings', backref='user', lazy=True)
    trade_history = db.relationship('TradeHistory', backref='user', lazy=True)


@login_manager.user_loader
def load_user(id):
    try:
        uid = int(id)
    except (TypeError, ValueError):
        return None
    return db.session.get(User, uid)


class TradeSettings(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    symbol = db.Column(db.String(20), nullable=False)  # User input: BTC_THB
    strategy_type = db.Column(db.String(32), nullable=False)
    # Types: 'DCA', 'REBALANCE', 'VALUE_AVG', 'RSI', 'TREND_EMA', 'GRID', 'BREAKOUT', 'MOMENTUM', 'LLM_AI'
    # Legacy compatible: 'CDC_ACTION_ZONE', 'RSI_SCALP', 'MACD_TREND', 'EMA_CROSS'

    # DCA / Order Size Parameters
    dca_amount = db.Column(db.Float, nullable=True)  # Used as "Trade Size" for other bots too
    dca_interval = db.Column(db.String(20), nullable=True)
    dca_time = db.Column(db.String(20), nullable=True)

    # Rebalance Parameters
    target_percent = db.Column(db.Float, nullable=True)
    rebalance_threshold = db.Column(db.Float, nullable=True)
    budget = db.Column(db.Float, nullable=True)
    rebalance_mode = db.Column(db.String(20), default='percent')
    rebalance_basket = db.Column(db.Text, default='')  # JSON array: [{"symbol":"BTC_THB","target_pct":50}, ...]

    # Isolated Portfolio State
    current_asset_qty = db.Column(db.Float, default=0.0)
    current_cash_qty = db.Column(db.Float, default=0.0)

    # Technical Indicators Parameters
    timeframe = db.Column(db.String(10), default='1D')  # 15, 60, 240, 1D

    # Generic Params for Indicators
    period_1 = db.Column(db.Integer, nullable=True)  # e.g., RSI Period, Fast EMA
    period_2 = db.Column(db.Integer, nullable=True)  # e.g., Slow EMA
    period_3 = db.Column(db.Integer, nullable=True)  # e.g., Signal

    buy_threshold = db.Column(db.Float, nullable=True)  # e.g. RSI < 30
    sell_threshold = db.Column(db.Float, nullable=True)  # e.g. RSI > 70

    # Multi-Risk, Grid, Paper Mode & Risk Management Parameters
    risk_level = db.Column(db.String(16), default='LOW')  # 'LOW', 'MEDIUM', 'HIGH'
    timeframe_horizon = db.Column(db.String(16), default='LONG')  # 'LONG', 'SHORT'
    stop_loss_pct = db.Column(db.Float, default=0.0)
    take_profit_pct = db.Column(db.Float, default=0.0)
    trailing_stop_pct = db.Column(db.Float, default=0.0)
    grid_lower = db.Column(db.Float, default=0.0)
    grid_upper = db.Column(db.Float, default=0.0)
    grid_levels = db.Column(db.Integer, default=5)
    paper_mode = db.Column(db.Boolean, default=False)
    last_entry_price = db.Column(db.Float, default=0.0)
    highest_price_since_entry = db.Column(db.Float, default=0.0)
    cooldown_minutes = db.Column(db.Integer, default=15)

    # Groq LLM AI Strategy Parameters
    ai_confidence_min = db.Column(db.Float, default=70.0)
    ai_model = db.Column(db.String(64), default='openai/gpt-oss-120b')
    last_ai_reason = db.Column(db.Text, default='')
    custom_rules_json = db.Column(db.Text, default='')

    # Multi-Wallet Vault & Per-Strategy Hard Budget Cap
    wallet_id = db.Column(db.Integer, nullable=True, index=True)
    max_allocation_thb = db.Column(db.Float, default=0.0)   # 0 = use source wallet available balance
    used_allocation_thb = db.Column(db.Float, default=0.0)  # currently deployed THB

    # 3Commas-Style DCA Safety Orders (averaging-down)
    safety_order_count = db.Column(db.Integer, default=0)
    safety_order_step_pct = db.Column(db.Float, default=2.0)
    safety_order_volume_scale = db.Column(db.Float, default=1.5)
    safety_orders_filled = db.Column(db.Integer, default=0)

    # Full-Wallet Deploy & Sizing Controls
    sizing_mode = db.Column(db.String(20), default='FIXED')  # FIXED | FULL_WALLET
    wallet_deploy_pct = db.Column(db.Float, default=100.0)
    deploy_topup_in_trend = db.Column(db.Boolean, default=True)

    is_active = db.Column(db.Boolean, default=False)
    next_run_time = db.Column(db.DateTime, nullable=True)
    last_run = db.Column(db.DateTime, nullable=True)


class TradeHistory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    strategy_id = db.Column(db.Integer, nullable=True, index=True)
    symbol = db.Column(db.String(20), nullable=False)
    side = db.Column(db.String(10), nullable=False)
    price = db.Column(db.Float, nullable=False)
    amount = db.Column(db.Float, nullable=False)
    cost = db.Column(db.Float, nullable=False)
    fee = db.Column(db.Float, default=0.0)
    gross_cost = db.Column(db.Float, default=0.0)
    net_cost = db.Column(db.Float, default=0.0)
    fee_thb = db.Column(db.Float, default=0.0)
    realized_pnl_thb = db.Column(db.Float, default=0.0)
    strategy_label = db.Column(db.String(64))
    is_paper = db.Column(db.Boolean, default=False)
    ai_reason = db.Column(db.Text, default='')
    timestamp = db.Column(db.DateTime, index=True, default=datetime.utcnow)


class TransactionHistory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    txn_id = db.Column(db.String(64), unique=True)
    hash = db.Column(db.String(128))
    currency = db.Column(db.String(10), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    fee = db.Column(db.Float, default=0.0)
    txn_type = db.Column(db.String(20), nullable=False)
    status = db.Column(db.String(20))
    timestamp = db.Column(db.DateTime, index=True, default=datetime.utcnow)


class PortfolioLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    total_balance_thb = db.Column(db.Float, nullable=False)
    timestamp = db.Column(db.DateTime, index=True, default=datetime.utcnow)


class PaymentOrder(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_ref = db.Column(db.String(40), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    plan_code = db.Column(db.String(32), nullable=False)  # PRO_MONTHLY | LIFETIME
    amount_thb = db.Column(db.Float, nullable=False)
    provider = db.Column(db.String(32), default='PROMPTPAY_AUTO')
    status = db.Column(db.String(20), default='PENDING', index=True)  # PENDING | PAID | FAILED | EXPIRED
    qr_payload = db.Column(db.Text, default='')
    slip_ref = db.Column(db.String(128), default='')
    raw_webhook = db.Column(db.Text, default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    paid_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship('User', backref=db.backref('payment_orders', lazy=True))


class ContactMessage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True, index=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), nullable=False)
    subject = db.Column(db.String(160), nullable=False)
    message = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(20), default='NEW', index=True)  # NEW | READ | REPLIED
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship('User', backref=db.backref('contact_messages', lazy=True))


class AndroidTesterSignup(db.Model):
    """Public Gmail/email signup for Google Play closed testing. No login required."""
    __tablename__ = 'android_tester_signup'
    __table_args__ = (
        db.UniqueConstraint('email', name='uq_android_tester_email'),
    )

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), nullable=False, unique=True, index=True)
    display_name = db.Column(db.String(80), default='')
    note = db.Column(db.String(240), default='')
    status = db.Column(db.String(20), default='NEW', index=True)  # NEW | ADDED | INVITED | JOINED | REJECTED
    is_google_email = db.Column(db.Boolean, default=False)
    matched_user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True, index=True)
    admin_note = db.Column(db.String(240), default='')
    source = db.Column(db.String(32), default='download')
    ip_hash = db.Column(db.String(64), default='')
    user_agent = db.Column(db.String(180), default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    processed_at = db.Column(db.DateTime, nullable=True)
    processed_by_id = db.Column(db.Integer, nullable=True)

    matched_user = db.relationship('User', foreign_keys=[matched_user_id])


class PlatformSetting(db.Model):
    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.Text, default='')
    is_secret = db.Column(db.Boolean, default=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class WalletAccount(db.Model):
    """Logical Multi-Wallet Vault per user (Main, Trading, Savings, Reserve, Custom, BOT_VAULT)."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    code = db.Column(db.String(32), nullable=False)  # MAIN, TRADING, SAVINGS, RESERVE, CUSTOM_..., BOT_<id>
    name = db.Column(db.String(80), nullable=False)
    wallet_type = db.Column(db.String(20), nullable=False, default='CUSTOM')  # MAIN | TRADING | SAVINGS | RESERVE | CUSTOM | BOT_VAULT
    balance_thb = db.Column(db.Float, default=0.0)
    is_locked = db.Column(db.Boolean, default=False)  # When True, bots cannot spend from this wallet
    color = db.Column(db.String(24), default='#1F5FA8')
    icon = db.Column(db.String(40), default='fa-wallet')
    description = db.Column(db.String(200), default='')
    # Per-Bot Dedicated Vault & Institutional Net-Fee Cost-Basis Accounting
    strategy_id = db.Column(db.Integer, nullable=True, index=True)
    held_symbol = db.Column(db.String(20), default='')
    held_qty = db.Column(db.Float, default=0.0)
    holdings_json = db.Column(db.Text, default='{}')
    cost_basis_thb = db.Column(db.Float, default=0.0)
    total_deposited_thb = db.Column(db.Float, default=0.0)
    total_fees_thb = db.Column(db.Float, default=0.0)
    realized_pnl_thb = db.Column(db.Float, default=0.0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', backref=db.backref('wallets', lazy=True))


class WalletDcaRule(db.Model):
    """Scheduled Auto-Save Wallet DCA transfer rule (Main -> Target Vault)."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    wallet_id = db.Column(db.Integer, db.ForeignKey('wallet_account.id'), nullable=False, index=True)
    source_wallet_id = db.Column(db.Integer, nullable=True)
    amount_thb = db.Column(db.Float, nullable=False)
    interval = db.Column(db.String(16), default='daily')      # daily | weekly | monthly
    schedule_time = db.Column(db.String(8), default='09:00')  # HH:MM Asia/Bangkok
    day_of_week = db.Column(db.Integer, default=0)            # 0=Mon .. 6=Sun
    day_of_month = db.Column(db.Integer, default=1)           # 1..28
    is_active = db.Column(db.Boolean, default=True)
    last_run_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', backref=db.backref('wallet_dca_rules', lazy=True))
    wallet = db.relationship('WalletAccount', foreign_keys=[wallet_id], backref=db.backref('dca_rules', lazy=True, cascade='all, delete-orphan'))


class WalletTransfer(db.Model):
    """Audit log of internal transfers, deposits, and profit sweeps across wallets."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    from_wallet_id = db.Column(db.Integer, nullable=True)
    to_wallet_id = db.Column(db.Integer, nullable=True)
    amount_thb = db.Column(db.Float, nullable=False)
    transfer_type = db.Column(db.String(24), default='TRANSFER')  # TRANSFER | DEPOSIT | PROFIT_SWEEP | ADJUST
    note = db.Column(db.String(200), default='')
    timestamp = db.Column(db.DateTime, default=datetime.utcnow, index=True)


class WebhookLog(db.Model):
    """Execution audit log for TradingView / external OctoBot-style webhooks."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    source = db.Column(db.String(32), default='TRADINGVIEW')
    symbol = db.Column(db.String(24), default='')
    action = db.Column(db.String(16), default='')
    mode = db.Column(db.String(12), default='PAPER')
    status = db.Column(db.String(20), default='EXECUTED')  # EXECUTED | REJECTED | ERROR
    detail = db.Column(db.String(255), default='')
    payload_json = db.Column(db.Text, default='')
    timestamp = db.Column(db.DateTime, default=datetime.utcnow, index=True)


class SocialPost(db.Model):
    """Community trading post / idea shared by a member."""
    __table_args__ = (
        db.UniqueConstraint('image_url', name='uq_social_post_image_url'),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    content = db.Column(db.Text, nullable=False)
    symbol_tag = db.Column(db.String(20), default='')
    sentiment = db.Column(db.String(16), default='NEUTRAL')  # BULLISH | BEARISH | NEUTRAL
    strategy_tag = db.Column(db.String(24), default='')
    image_url = db.Column(db.String(255), nullable=True, default=None)
    is_pinned = db.Column(db.Boolean, default=False)
    shared_strategy_json = db.Column(db.Text, default='')
    edited_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship('User', backref=db.backref('social_posts', lazy=True))
    reactions = db.relationship('PostReaction', backref='post', lazy=True, cascade='all, delete-orphan')
    comments = db.relationship('PostComment', backref='post', lazy=True, cascade='all, delete-orphan')
    bookmarks = db.relationship('PostBookmark', backref='post', lazy=True, cascade='all, delete-orphan')


class PostReaction(db.Model):
    """Multi-emotion reaction on a SocialPost (one active emotion per user per post)."""
    __table_args__ = (
        db.UniqueConstraint('post_id', 'user_id', name='uq_post_reaction_post_user'),
    )

    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey('social_post.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    emotion = db.Column(db.String(16), nullable=False, default='LIKE')  # LIKE | LOVE | BULLISH | FIRE | HAHA | INSIGHT
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', backref=db.backref('post_reactions', lazy=True))


class PostComment(db.Model):
    """Comment on a SocialPost."""
    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey('social_post.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    content = db.Column(db.String(500), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', backref=db.backref('post_comments', lazy=True))


class UserFollow(db.Model):
    """Member-to-member follow relationship."""
    __table_args__ = (
        db.UniqueConstraint('follower_id', 'following_id', name='uq_user_follow_pair'),
    )

    id = db.Column(db.Integer, primary_key=True)
    follower_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    following_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    follower = db.relationship('User', foreign_keys=[follower_id], backref=db.backref('following_links', lazy=True))
    following = db.relationship('User', foreign_keys=[following_id], backref=db.backref('follower_links', lazy=True))


class SocialNotification(db.Model):
    """In-app social notification (reaction, comment, follow)."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True, index=True)
    notif_type = db.Column(db.String(24), nullable=False, default='SYSTEM')  # REACT | COMMENT | FOLLOW | SYSTEM
    post_id = db.Column(db.Integer, nullable=True, index=True)
    message = db.Column(db.String(255), default='')
    target_url = db.Column(db.String(180), default='')
    is_read = db.Column(db.Boolean, default=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship('User', foreign_keys=[user_id], backref=db.backref('social_notifications', lazy=True))
    actor = db.relationship('User', foreign_keys=[actor_id])


class BotReview(db.Model):
    """Member review of a bot strategy shared into the community."""
    __table_args__ = (
        db.UniqueConstraint('user_id', 'post_id', name='uq_bot_review_user_post'),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    post_id = db.Column(db.Integer, db.ForeignKey('social_post.id'), nullable=False, index=True)
    rating = db.Column(db.Integer, nullable=False, default=5)
    comment = db.Column(db.String(280), default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship('User', backref=db.backref('bot_reviews', lazy=True))
    post = db.relationship('SocialPost', backref=db.backref('bot_reviews', lazy=True, cascade='all, delete-orphan'))


class PostBookmark(db.Model):
    """Saved/bookmarked SocialPost per user."""
    __table_args__ = (
        db.UniqueConstraint('user_id', 'post_id', name='uq_post_bookmark_user_post'),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    post_id = db.Column(db.Integer, db.ForeignKey('social_post.id'), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class ContentReport(db.Model):
    """Moderation report for a post, comment, or user."""
    id = db.Column(db.Integer, primary_key=True)
    reporter_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    target_type = db.Column(db.String(16), nullable=False, default='POST')  # POST | COMMENT | USER
    target_id = db.Column(db.Integer, nullable=False, index=True)
    reason = db.Column(db.String(255), default='')
    status = db.Column(db.String(20), default='OPEN', index=True)  # OPEN | REVIEWED | DISMISSED
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)


class UserBlock(db.Model):
    """User-to-user block relationship."""
    __table_args__ = (
        db.UniqueConstraint('blocker_id', 'blocked_id', name='uq_user_block_pair'),
    )
    id = db.Column(db.Integer, primary_key=True)
    blocker_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    blocked_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class AuditLog(db.Model):
    """Security and account activity audit trail."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True, index=True)
    action = db.Column(db.String(48), nullable=False, index=True)
    detail = db.Column(db.String(255), default='')
    ip_address = db.Column(db.String(64), default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)


class PriceAlert(db.Model):
    """User-configured crypto price target alert (pushed via LINE when crossed)."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    symbol = db.Column(db.String(20), nullable=False)
    target_price = db.Column(db.Float, nullable=False)
    direction = db.Column(db.String(10), default='ABOVE')  # ABOVE | BELOW
    is_triggered = db.Column(db.Boolean, default=False, index=True)
    triggered_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', backref=db.backref('price_alerts', lazy=True))


class SmartTrade(db.Model):
    """3Commas-style SmartTrade with Split TP1/TP2/TP3, Trailing TP, Stop-Loss & Breakeven."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    symbol = db.Column(db.String(20), nullable=False)
    is_paper = db.Column(db.Boolean, default=True)
    status = db.Column(db.String(16), default='ACTIVE', index=True)  # PENDING | ACTIVE | CLOSED | CANCELLED
    entry_type = db.Column(db.String(12), default='MARKET')          # MARKET | LIMIT
    entry_price = db.Column(db.Float, default=0.0)
    filled_entry_price = db.Column(db.Float, default=0.0)
    amount_thb = db.Column(db.Float, default=0.0)
    qty_total = db.Column(db.Float, default=0.0)
    qty_remaining = db.Column(db.Float, default=0.0)
    tp_targets_json = db.Column(db.Text, default='[]')
    trailing_tp_pct = db.Column(db.Float, default=0.0)
    highest_price = db.Column(db.Float, default=0.0)
    sl_pct = db.Column(db.Float, default=0.0)
    move_sl_to_breakeven = db.Column(db.Boolean, default=False)
    sl_moved_to_be = db.Column(db.Boolean, default=False)
    realized_pnl_thb = db.Column(db.Float, default=0.0)
    note = db.Column(db.String(200), default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    closed_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship('User', backref=db.backref('smart_trades', lazy=True))


class ChatMessage(db.Model):
    """Persistent per-user conversation memory for In-Web & LINE OA Agentic AI Chatbot."""
    __table_args__ = (
        db.Index('ix_chat_message_user_created', 'user_id', 'created_at'),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    channel = db.Column(db.String(16), default='web')  # 'web' | 'line'
    role = db.Column(db.String(16), nullable=False)    # 'user' | 'assistant'
    content = db.Column(db.Text, nullable=False)
    actions_json = db.Column(db.Text, default='[]')
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship('User', backref=db.backref('chat_messages', lazy=True))


class CreditTransaction(db.Model):
    """Immutable ledger of all user credit grants, purchases, and AI consumption."""
    __table_args__ = (
        db.Index('ix_credit_tx_user_created', 'user_id', 'created_at'),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    tx_type = db.Column(db.String(32), nullable=False, index=True)
    # SIGNUP_BONUS | REFERRAL_BONUS | MONTHLY_GRANT | TOPUP_PACK | ADMIN_ADJUST | AI_ANALYZE | AGENT_CHAT | LLM_BOT
    amount = db.Column(db.Integer, nullable=False)
    balance_after = db.Column(db.Integer, nullable=False, default=0)
    ref_id = db.Column(db.String(80), default='')
    description = db.Column(db.String(240), default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship('User', backref=db.backref('credit_transactions', lazy=True))


def log_audit_event(user_id, action: str, detail: str = '', ip: str = '', commit: bool = True):
    """Record a security/activity audit event without disrupting caller flow."""
    try:
        row = AuditLog(
            user_id=user_id,
            action=str(action or 'UNKNOWN')[:48],
            detail=str(detail or '')[:255],
            ip_address=str(ip or '')[:64],
            created_at=datetime.utcnow(),
        )
        db.session.add(row)
        if commit:
            db.session.commit()
        return row
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass
        return None


def get_platform_setting(key: str, default: str = '') -> str:
    """Read a platform setting, transparently decrypting secret values."""
    try:
        row = db.session.get(PlatformSetting, key)
        if not row or row.value is None or row.value == '':
            return default
        if row.is_secret or is_encrypted_value(row.value):
            decrypted = decrypt_secret(row.value)
            return decrypted if decrypted != '' else default
        return row.value
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass
        return default


def set_platform_setting(key: str, value: str, is_secret: bool = False, commit: bool = True):
    """Upsert a platform setting, encrypting secret values with Fernet at rest."""
    stored_value = encrypt_secret(value) if (is_secret and value) else (value or '')
    row = db.session.get(PlatformSetting, key)
    if row is None:
        row = PlatformSetting(
            key=key,
            value=stored_value,
            is_secret=bool(is_secret),
            updated_at=datetime.utcnow(),
        )
        db.session.add(row)
    else:
        row.value = stored_value
        row.is_secret = bool(is_secret)
        row.updated_at = datetime.utcnow()
    if commit:
        db.session.commit()
    return row
