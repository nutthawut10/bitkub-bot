import hashlib
import hmac
import logging
import re
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from urllib.parse import urljoin, urlparse

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from app import db
from app.mailer import is_gmail_configured, send_password_reset_email, send_verification_email
from app.models import User, log_audit_event

logger = logging.getLogger(__name__)
bp = Blueprint('auth', __name__)

USERNAME_PATTERN = re.compile(r'^[A-Za-z0-9_]{3,30}$')
EMAIL_PATTERN = re.compile(r'^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$')
MIN_PASSWORD_LENGTH = 8
OTP_EXPIRE_MINUTES = 30
OTP_RESEND_COOLDOWN_SEC = 60
PASSWORD_POLICY_MESSAGE = 'รหัสผ่านต้องมีอย่างน้อย 8 ตัวอักษร และประกอบด้วยตัวอักษรภาษาอังกฤษกับตัวเลข'


def find_user_by_identifier(identifier: str):
    """Look up a User cleanly by either username or email (case-insensitive)."""
    raw = str(identifier or '').strip()
    if not raw:
        return None
    low = raw.lower()
    return User.query.filter(
        (func.lower(User.username) == low) | (func.lower(User.email) == low)
    ).first()


def _password_fingerprint(password_hash: str) -> str:
    """Return a short digest of the full password hash so any change invalidates reset tokens."""
    return hashlib.sha256((password_hash or '').encode('utf-8')).hexdigest()[:16]


def dispatch_password_reset(user: User, client_ip: str = '') -> dict:
    """Issue a single-use 15-min password reset token and send via Gmail and/or LINE."""
    result = {'email_sent': False, 'line_sent': False}
    if user is None:
        return result
    pw_fp = _password_fingerprint(user.password_hash)
    token = _reset_serializer().dumps(
        {'uid': user.id, 'u': user.username, 'pfp': pw_fp},
        salt='password-reset-v1',
    )
    reset_url = url_for('auth.reset_password', token=token, _external=True)
    log_audit_event(user.id, 'PASSWORD_RESET_REQUEST', f'username={user.username}', client_ip)

    if is_gmail_configured() and (user.email or '').strip():
        try:
            mail_res = send_password_reset_email(user, reset_url)
            result['email_sent'] = bool(mail_res.get('ok'))
        except Exception as exc:
            logger.warning('Password reset email failed for user_id=%s: %s', user.id, exc)

    line_uid = (getattr(user, 'line_user_id', '') or '').strip()
    if line_uid:
        try:
            from app.line_bot import push_line_messages
            push_line_messages(line_uid, [{
                'type': 'text',
                'text': f'คำขอรีเซ็ตรหัสผ่าน Stupid Bot (@{user.username})\nกดลิงก์นี้ภายใน 15 นาที:\n{reset_url}',
            }])
            result['line_sent'] = True
        except Exception as exc:
            logger.warning('Password reset LINE push failed for user_id=%s: %s', user.id, exc)
    return result


def _home_url_for(user):
    if user is not None and not getattr(user, 'is_admin', False) and not getattr(user, 'can_use_app', True):
        return url_for('auth.pending_approval')
    return url_for('main.dashboard')


def password_policy_error(password: str) -> str:
    value = password or ''
    if len(value) < MIN_PASSWORD_LENGTH or not re.search(r'[A-Za-z]', value) or not re.search(r'\d', value):
        return PASSWORD_POLICY_MESSAGE
    return ''


def _hash_otp(otp_code: str, user_id: int) -> str:
    secret = str(current_app.config.get('SECRET_KEY') or '').strip()
    if not secret:
        raise RuntimeError('SECRET_KEY must be configured for OTP hashing')
    return hashlib.sha256(f'{user_id}:{otp_code}:{secret}'.encode('utf-8')).hexdigest()


def _mask_email(email: str) -> str:
    s = (email or '').strip()
    if '@' not in s:
        return s
    local, domain = s.split('@', 1)
    if len(local) <= 2:
        masked_local = local[0] + '***'
    else:
        masked_local = local[:2] + '***' + local[-1]
    return f'{masked_local}@{domain}'


def _issue_email_verification(user: User, send_now: bool = True) -> tuple:
    now = datetime.utcnow()
    otp_code = f'{secrets.randbelow(1000000):06d}'
    user.email_otp_hash = _hash_otp(otp_code, user.id)
    user.email_otp_expires_at = now + timedelta(minutes=OTP_EXPIRE_MINUTES)
    user.email_otp_sent_at = now

    token = _reset_serializer().dumps({'uid': user.id, 'email': (user.email or '').lower()}, salt='email-verify')
    verify_url = url_for('auth.verify_email_token', token=token, _external=True)

    mail_res = {'ok': False, 'error': 'Gmail not configured'}
    if send_now and is_gmail_configured() and user.email:
        mail_res = send_verification_email(user, otp_code, verify_url)
    return otp_code, verify_url, mail_res


class _InMemoryRateLimiter:
    """Thread-safe sliding-window rate limiter keyed by IP/username."""

    def __init__(self, max_attempts: int, window_seconds: int):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._hits = {}

    def _prune(self, bucket, now):
        cutoff = now - self.window_seconds
        while bucket and bucket[0] < cutoff:
            bucket.popleft()

    def is_limited(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            bucket = self._hits.get(key)
            if not bucket:
                return False
            self._prune(bucket, now)
            return len(bucket) >= self.max_attempts

    def record(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            if len(self._hits) >= 512:
                stale_keys = []
                for k, b in self._hits.items():
                    self._prune(b, now)
                    if not b:
                        stale_keys.append(k)
                for k in stale_keys:
                    self._hits.pop(k, None)
                if len(self._hits) >= 4096:
                    for k in list(self._hits.keys())[:len(self._hits) - 2048]:
                        self._hits.pop(k, None)
            bucket = self._hits.setdefault(key, deque())
            self._prune(bucket, now)
            bucket.append(now)

    def clear(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


_login_limiter = _InMemoryRateLimiter(max_attempts=10, window_seconds=300)
_register_limiter = _InMemoryRateLimiter(max_attempts=5, window_seconds=600)
_dynamic_limiters_lock = threading.Lock()
_dynamic_limiters = {}


def check_rate_limit(bucket: str, key: str, limit: int = 20, window_sec: int = 60) -> bool:
    """
    Reusable sliding-window rate limiter for API routes (/api/ai-analyze, /api/social/*, etc.).
    Returns True if allowed (and records the hit); returns False if rate limit is exceeded.
    """
    bucket_key = (str(bucket), int(limit), int(window_sec))
    with _dynamic_limiters_lock:
        limiter = _dynamic_limiters.get(bucket_key)
        if limiter is None:
            limiter = _InMemoryRateLimiter(max_attempts=int(limit), window_seconds=int(window_sec))
            _dynamic_limiters[bucket_key] = limiter
    full_key = f'{bucket}:{key}'
    if limiter.is_limited(full_key):
        return False
    limiter.record(full_key)
    return True


def _client_ip() -> str:
    # ProxyFix already sanitizes X-Forwarded-For into request.remote_addr
    return request.remote_addr or 'unknown'


def _is_safe_redirect_url(target: str) -> bool:
    if not target or '\\' in target:
        return False
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in target):
        return False
    cleaned = target.strip()
    # Reject protocol-relative URLs like //evil.com
    if not cleaned or cleaned.startswith('//'):
        return False
    ref_url = urlparse(request.host_url)
    test_url = urlparse(urljoin(request.host_url, cleaned))
    return test_url.scheme in ('http', 'https') and ref_url.netloc == test_url.netloc


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(_home_url_for(current_user))

    if request.method == 'POST':
        ip_key = f'ip:{_client_ip()}'
        username = (request.form.get('username') or request.form.get('identifier') or '').strip()[:120]
        password = request.form.get('password') or ''
        user_key = f'user:{username.lower()}' if username else ''

        if _login_limiter.is_limited(ip_key) or (user_key and _login_limiter.is_limited(user_key)):
            flash('Too many login attempts. Please wait a few minutes and try again.', 'danger')
            return render_template('login.html'), 429

        user = find_user_by_identifier(username)

        if user is None or not user.check_password(password):
            _login_limiter.record(ip_key)
            if user_key:
                _login_limiter.record(user_key)
            log_audit_event(user.id if user else None, 'LOGIN_FAILED', f'username={username}', _client_ip())
            flash('Invalid username or password', 'danger')
            return redirect(url_for('auth.login'))

        if user.is_active_account is False:
            log_audit_event(user.id, 'LOGIN_SUSPENDED', f'username={username}', _client_ip())
            flash('Account suspended. Please contact support.', 'danger')
            return redirect(url_for('auth.login'))

        if is_gmail_configured() and not user.is_admin and (user.email or '').strip() and not bool(user.email_verified):
            session['pending_verify_uid'] = user.id
            flash('กรุณายืนยันอีเมลของคุณก่อนเข้าสู่ระบบ (กรอกรหัส OTP 6 หลักจากอีเมลของคุณ)', 'warning')
            return redirect(url_for('auth.verify_email'))

        if user_key:
            _login_limiter.clear(user_key)

        session.clear()
        login_user(user)
        session.permanent = True
        session['_csrf_token'] = secrets.token_hex(32)
        session['_sv'] = int(getattr(user, 'session_version', 1) or 1)
        log_audit_event(user.id, 'LOGIN_SUCCESS', f'username={username}', _client_ip())

        next_page = request.args.get('next') or request.form.get('next')
        if getattr(user, 'can_use_app', True) and next_page and _is_safe_redirect_url(next_page):
            return redirect(next_page)
        if not getattr(user, 'can_use_app', True):
            flash('บัญชีของคุณรอแอดมินอนุมัติก่อน จึงจะใช้งานระบบได้', 'info')
        return redirect(_home_url_for(user))

    return render_template('login.html')


@bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(_home_url_for(current_user))

    if request.method == 'POST':
        ip_key = f'reg:{_client_ip()}'
        if _register_limiter.is_limited(ip_key):
            flash('Too many registration attempts. Please try again later.', 'danger')
            return render_template('register.html'), 429

        username = (request.form.get('username') or '').strip()
        email = (request.form.get('email') or '').strip().lower()
        password = request.form.get('password') or ''
        confirm_password = request.form.get('confirm_password')
        accept_terms = str(request.form.get('accept_terms') or '').strip().lower() in ('1', 'on', 'true', 'yes')

        if not USERNAME_PATTERN.match(username):
            flash('ชื่อผู้ใช้ต้องยาว 3–30 ตัวอักษร (ภาษาอังกฤษ ตัวเลข หรือ _ เท่านั้น)', 'warning')
            return redirect(url_for('auth.register'))

        if not email or not EMAIL_PATTERN.match(email) or len(email) > 120:
            flash('กรุณากรอกอีเมลที่ถูกต้อง', 'warning')
            return redirect(url_for('auth.register'))

        pw_error = password_policy_error(password)
        if pw_error:
            flash(pw_error, 'warning')
            return redirect(url_for('auth.register'))

        if confirm_password is not None and password != confirm_password:
            flash('รหัสผ่านและยืนยันรหัสผ่านไม่ตรงกัน', 'warning')
            return redirect(url_for('auth.register'))

        if not accept_terms:
            flash('กรุณายอมรับเงื่อนไขการใช้งานและคำเตือนความเสี่ยงก่อนสมัครสมาชิก', 'warning')
            return redirect(url_for('auth.register'))

        if User.query.filter(func.lower(User.username) == username.lower()).first():
            _register_limiter.record(ip_key)
            flash('ชื่อผู้ใช้นี้มีอยู่ในระบบแล้ว', 'warning')
            return redirect(url_for('auth.register'))

        if User.query.filter(func.lower(User.email) == email).first():
            _register_limiter.record(ip_key)
            flash('อีเมลนี้ถูกใช้สมัครสมาชิกไปแล้ว', 'warning')
            return redirect(url_for('auth.register'))

        now = datetime.utcnow()
        ref_input = (request.form.get('referral_code') or request.args.get('ref') or '').strip().upper()[:16]
        referrer = User.query.filter_by(referral_code=ref_input).first() if ref_input else None

        user = User(
            username=username,
            email=email,
            email_verified=False,
            terms_accepted_at=now,
            role='USER',
            is_admin=False,
            is_active_account=True,
            approval_status='PENDING',
            approval_note='',
            plan='MEMBER',
            plan_expires_at=None,
            paper_thb=100000.0,
            paper_holdings_json='{}',
            webhook_token='tv_' + secrets.token_hex(16),
            referral_code=f'KB{secrets.token_hex(4).upper()}',
            referred_by_id=referrer.id if referrer else None,
            credit_balance=0,
            created_at=now,
        )
        user.set_password(password)
        db.session.add(user)
        db.session.flush()

        gmail_ready = is_gmail_configured()
        _, _, mail_res = _issue_email_verification(user, send_now=gmail_ready)

        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash('ชื่อผู้ใช้หรืออีเมลนี้ถูกใช้งานไปแล้ว กรุณาลองใหม่อีกครั้ง', 'warning')
            return redirect(url_for('auth.register'))
        _register_limiter.record(ip_key)
        log_audit_event(user.id, 'REGISTER', f'email={email} ref={ref_input or "-"} mail_ok={int(bool(mail_res.get("ok")))}', _client_ip())
        try:
            from app.notify import notify_admins
            notify_admins(
                'NEW_USER',
                f'สมาชิกใหม่ @{user.username} ({email}) สมัครเข้ามาและรออนุมัติ',
                target_url='/admin#approvals',
                actor_id=user.id,
            )
        except Exception:
            pass

        if gmail_ready:
            session['pending_verify_uid'] = user.id
            if mail_res.get('ok'):
                flash(f'สมัครสมาชิกสำเร็จ! ส่งรหัส OTP 6 หลักไปยัง {_mask_email(email)} แล้ว ยืนยันอีเมลแล้วรอแอดมินอนุมัติก่อนใช้งาน', 'success')
            else:
                flash(f'สมัครสมาชิกสำเร็จ แต่ส่งอีเมลไปยัง {_mask_email(email)} ยังไม่สำเร็จ กรุณากด "ส่งรหัสยืนยันอีกครั้ง" ด้านล่าง', 'warning')
            return redirect(url_for('auth.verify_email'))

        flash('สมัครสมาชิกสำเร็จ กรุณาเข้าสู่ระบบ แล้วรอแอดมินอนุมัติก่อนใช้งาน', 'success')
        return redirect(url_for('auth.login'))

    return render_template('register.html')


def _resolve_pending_verify_user():
    if current_user.is_authenticated:
        return current_user
    uid = session.get('pending_verify_uid')
    if uid:
        try:
            user = db.session.get(User, int(uid))
        except (TypeError, ValueError):
            session.pop('pending_verify_uid', None)
            return None
        if user is not None and user.is_active_account is False:
            session.pop('pending_verify_uid', None)
            return None
        return user
    return None


@bp.route('/verify-email', methods=['GET', 'POST'])
def verify_email():
    user = _resolve_pending_verify_user()
    if user is None:
        flash('กรุณาเข้าสู่ระบบหรือสมัครสมาชิกก่อนยืนยันอีเมล', 'info')
        return redirect(url_for('auth.login'))

    if bool(user.email_verified):
        session.pop('pending_verify_uid', None)
        flash('อีเมลของคุณได้รับการยืนยันเรียบร้อยแล้ว', 'success')
        return redirect(_home_url_for(user) if current_user.is_authenticated else url_for('auth.login'))

    now = datetime.utcnow()
    cooldown_left = 0
    if user.email_otp_sent_at:
        elapsed = (now - user.email_otp_sent_at).total_seconds()
        if elapsed < OTP_RESEND_COOLDOWN_SEC:
            cooldown_left = max(1, int(OTP_RESEND_COOLDOWN_SEC - elapsed))

    if request.method == 'POST':
        if not check_rate_limit('verify_otp', str(user.id), limit=10, window_sec=600):
            flash('ลองกรอกรหัส OTP ผิดเกินกำหนด กรุณารอสักครู่แล้วลองใหม่', 'danger')
            return render_template(
                'verify_email.html',
                masked_email=_mask_email(user.email),
                cooldown_left=cooldown_left,
                gmail_configured=is_gmail_configured(),
            ), 429

        otp_code = re.sub(r'\D', '', (request.form.get('otp_code') or '').strip())
        if len(otp_code) != 6 or not user.email_otp_hash or not user.email_otp_expires_at:
            flash('กรุณากรอกรหัส OTP 6 หลักให้ครบถ้วน', 'warning')
            return redirect(url_for('auth.verify_email'))

        if user.email_otp_expires_at < now:
            flash('รหัส OTP หมดอายุแล้ว กรุณากดส่งรหัสใหม่', 'warning')
            return redirect(url_for('auth.verify_email'))

        expected_hash = _hash_otp(otp_code, user.id)
        if not hmac.compare_digest(expected_hash, user.email_otp_hash):
            flash('รหัส OTP ไม่ถูกต้อง กรุณาตรวจสอบอีกครั้ง', 'danger')
            return redirect(url_for('auth.verify_email'))

        user.email_verified = True
        user.email_verified_at = now
        user.email_otp_hash = ''
        user.email_otp_expires_at = None
        db.session.commit()
        session.pop('pending_verify_uid', None)
        log_audit_event(user.id, 'EMAIL_VERIFIED', f'method=otp email={user.email}', _client_ip())

        if not current_user.is_authenticated:
            session.clear()
            login_user(user)
            session.permanent = True
            session['_csrf_token'] = secrets.token_hex(32)
            session['_sv'] = int(getattr(user, 'session_version', 1) or 1)

        if getattr(user, 'can_use_app', True):
            flash('ยืนยันอีเมลสำเร็จ! ยินดีต้อนรับสู่ Stupid Bot', 'success')
        else:
            flash('ยืนยันอีเมลสำเร็จ บัญชีของคุณรอแอดมินอนุมัติก่อนใช้งาน', 'success')
        return redirect(_home_url_for(user))

    return render_template(
        'verify_email.html',
        masked_email=_mask_email(user.email),
        cooldown_left=cooldown_left,
        gmail_configured=is_gmail_configured(),
    )


@bp.route('/verify-email/<token>', methods=['GET'])
def verify_email_token(token):
    try:
        payload = _reset_serializer().loads(token, salt='email-verify', max_age=OTP_EXPIRE_MINUTES * 60)
        uid = int(payload.get('uid', 0))
        tok_email = (payload.get('email') or '').strip().lower()
    except (BadSignature, SignatureExpired, ValueError, TypeError):
        flash('ลิงก์ยืนยันอีเมลไม่ถูกต้องหรือหมดอายุแล้ว (30 นาที)', 'danger')
        return redirect(url_for('auth.login'))

    user = db.session.get(User, uid)
    if user is None or (user.email or '').strip().lower() != tok_email:
        flash('ลิงก์ยืนยันอีเมลไม่ตรงกับบัญชีผู้ใช้', 'danger')
        return redirect(url_for('auth.login'))

    now = datetime.utcnow()
    if not bool(user.email_verified):
        user.email_verified = True
        user.email_verified_at = now
        user.email_otp_hash = ''
        user.email_otp_expires_at = None
        db.session.commit()
        log_audit_event(user.id, 'EMAIL_VERIFIED', f'method=link email={user.email}', _client_ip())

    session.pop('pending_verify_uid', None)
    flash('ยืนยันอีเมลสำเร็จเรียบร้อยแล้ว!', 'success')
    if current_user.is_authenticated:
        return redirect(_home_url_for(current_user))
    return redirect(url_for('auth.login'))


@bp.route('/resend-verification', methods=['POST'])
def resend_verification():
    user = _resolve_pending_verify_user()
    wants_json = request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest'

    if user is None:
        if wants_json:
            return jsonify({'ok': False, 'error': 'Unauthorized'}), 401
        return redirect(url_for('auth.login'))

    if bool(user.email_verified):
        if wants_json:
            return jsonify({'ok': True, 'message': 'อีเมลของคุณยืนยันเรียบร้อยแล้ว'}), 200
        flash('อีเมลของคุณยืนยันเรียบร้อยแล้ว', 'info')
        return redirect(url_for('main.settings') if current_user.is_authenticated else url_for('auth.login'))

    if not (user.email or '').strip():
        msg = 'บัญชีของคุณยังไม่ได้กรอกอีเมล กรุณาเพิ่มอีเมลในหน้าตั้งค่าบัญชี'
        if wants_json:
            return jsonify({'ok': False, 'error': msg}), 400
        flash(msg, 'warning')
        return redirect(url_for('main.settings') if current_user.is_authenticated else url_for('auth.verify_email'))

    now = datetime.utcnow()
    if user.email_otp_sent_at:
        elapsed = (now - user.email_otp_sent_at).total_seconds()
        if elapsed < OTP_RESEND_COOLDOWN_SEC:
            wait_s = max(1, int(OTP_RESEND_COOLDOWN_SEC - elapsed))
            msg = f'กรุณารออีก {wait_s} วินาทีก่อนขอส่งรหัสใหม่'
            if wants_json:
                return jsonify({'ok': False, 'error': msg, 'cooldown_left': wait_s}), 429
            flash(msg, 'warning')
            return redirect(url_for('auth.verify_email'))

    if not check_rate_limit('resend_verify_ip', _client_ip(), limit=10, window_sec=600):
        msg = 'ขอส่งอีเมลบ่อยเกินกำหนดจากเครือข่ายนี้ กรุณารอสักครู่แล้วลองใหม่'
        if wants_json:
            return jsonify({'ok': False, 'error': msg}), 429
        flash(msg, 'danger')
        return redirect(url_for('auth.verify_email'))

    if not is_gmail_configured():
        msg = 'ระบบยังไม่ได้เปิดใช้งาน Gmail SMTP (ผู้ดูแลสามารถตั้งค่าได้ที่หน้า Admin)'
        if wants_json:
            return jsonify({'ok': False, 'error': msg}), 400
        flash(msg, 'warning')
        return redirect(url_for('auth.verify_email'))

    _, _, mail_res = _issue_email_verification(user, send_now=True)
    db.session.commit()

    if mail_res.get('ok'):
        msg = f'ส่งรหัส OTP 6 หลักและลิงก์ยืนยันใหม่ไปยัง {_mask_email(user.email)} แล้ว'
        if wants_json:
            return jsonify({'ok': True, 'message': msg, 'cooldown_left': OTP_RESEND_COOLDOWN_SEC}), 200
        flash(msg, 'success')
    else:
        logger.warning('Verification email resend failed for user_id=%s: %s', user.id, mail_res.get('error', 'SMTP error'))
        msg = 'ไม่สามารถส่งอีเมลยืนยันได้ในขณะนี้ กรุณาลองใหม่อีกครั้งหรือติดต่อผู้ดูแลระบบ'
        if wants_json:
            return jsonify({'ok': False, 'error': msg}), 500
        flash(msg, 'danger')

    if current_user.is_authenticated and urlparse(request.referrer or '').path == '/settings':
        return redirect(url_for('main.settings'))
    return redirect(url_for('auth.verify_email'))


@bp.route('/verify-email/change-email', methods=['POST'])
def change_verify_email():
    user = _resolve_pending_verify_user()
    if user is None:
        flash('กรุณาเข้าสู่ระบบหรือสมัครสมาชิกก่อนแก้ไขอีเมล', 'info')
        return redirect(url_for('auth.login'))
    if bool(user.email_verified):
        flash('อีเมลนี้ยืนยันไปแล้ว (เปลี่ยนอีเมลได้ที่หน้าตั้งค่า)', 'info')
        return redirect(_home_url_for(user) if current_user.is_authenticated else url_for('auth.login'))
    if not check_rate_limit('change_verify_email_ip', _client_ip(), limit=10, window_sec=600) or not check_rate_limit('change_verify_email', str(user.id), limit=5, window_sec=600):
        flash('เปลี่ยนอีเมลบ่อยเกินไป กรุณารอสักครู่แล้วลองใหม่', 'danger')
        return redirect(url_for('auth.verify_email'))

    new_email = (request.form.get('new_email') or '').strip().lower()
    if not new_email or not EMAIL_PATTERN.match(new_email) or len(new_email) > 120:
        flash('กรุณากรอกอีเมลใหม่ที่ถูกต้อง', 'warning')
        return redirect(url_for('auth.verify_email'))

    dup = User.query.filter(func.lower(User.email) == new_email, User.id != user.id).first()
    if dup:
        flash('อีเมลนี้ถูกใช้กับบัญชีอื่นแล้ว', 'warning')
        return redirect(url_for('auth.verify_email'))

    old_email = user.email
    user.email = new_email
    user.email_verified = False
    user.email_verified_at = None
    gmail_ready = is_gmail_configured()
    _, _, mail_res = _issue_email_verification(user, send_now=gmail_ready)
    db.session.commit()
    log_audit_event(user.id, 'CHANGE_VERIFY_EMAIL', f'{old_email} -> {new_email}', _client_ip())

    if gmail_ready and mail_res.get('ok'):
        flash(f'เปลี่ยนอีเมลเป็น {_mask_email(new_email)} และส่งรหัส OTP ใหม่แล้ว', 'success')
    elif gmail_ready:
        flash(f'เปลี่ยนอีเมลเป็น {_mask_email(new_email)} แล้ว แต่ส่งอีเมลไม่สำเร็จ กรุณากดส่งรหัสอีกครั้ง', 'warning')
    else:
        flash(f'เปลี่ยนอีเมลเป็น {_mask_email(new_email)} เรียบร้อยแล้ว', 'success')
    return redirect(url_for('auth.verify_email'))


def _reset_serializer():
    return URLSafeTimedSerializer(current_app.config['SECRET_KEY'])


@bp.route('/pending')
@login_required
def pending_approval():
    if getattr(current_user, 'can_use_app', False) or getattr(current_user, 'is_admin', False):
        return redirect(url_for('main.dashboard'))
    return render_template('pending.html')


@bp.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if current_user.is_authenticated:
        return redirect(_home_url_for(current_user))

    if request.method == 'POST':
        ip = _client_ip()
        if not check_rate_limit('forgot_pwd', ip, limit=5, window_sec=600):
            flash('Too many password reset requests. Please try again later.', 'danger')
            return render_template('forgot_password.html', mode='request', token=''), 429

        identifier = (request.form.get('identifier') or request.form.get('username') or '').strip()[:120]
        user = find_user_by_identifier(identifier)
        if user is not None:
            dispatch_password_reset(user, client_ip=ip)

        flash('หากบัญชีนี้มีอยู่ในระบบ เราได้ส่งลิงก์ยืนยันตัวตนเพื่อรีเซ็ตรหัสผ่าน (อายุ 15 นาที) ไปยังอีเมล / LINE ของคุณแล้ว', 'info')
        return redirect(url_for('auth.forgot_password'))

    return render_template('forgot_password.html', mode='request', token='')


@bp.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    if current_user.is_authenticated:
        return redirect(_home_url_for(current_user))

    try:
        payload = _reset_serializer().loads(token, salt='password-reset-v1', max_age=900)
        uid = int(payload.get('uid', 0))
    except (BadSignature, SignatureExpired, ValueError, TypeError):
        flash('ลิงก์รีเซ็ตรหัสผ่านไม่ถูกต้องหรือหมดอายุแล้ว (15 นาที)', 'danger')
        return redirect(url_for('auth.forgot_password'))

    user = db.session.get(User, uid)
    if user is None:
        flash('ไม่พบบัญชีผู้ใช้ในระบบ', 'danger')
        return redirect(url_for('auth.forgot_password'))

    # Single-use guard: reject token if password was already changed after token issuance
    expected_fp = _password_fingerprint(user.password_hash)
    if payload.get('pfp') is not None and not hmac.compare_digest(str(payload.get('pfp')), expected_fp):
        flash('ลิงก์รีเซ็ตรหัสผ่านนี้ถูกใช้งานไปแล้ว กรุณาขอลิงก์ใหม่', 'danger')
        return redirect(url_for('auth.forgot_password'))

    if request.method == 'POST':
        password = request.form.get('password') or ''
        confirm = request.form.get('confirm_password') or ''
        pw_error = password_policy_error(password)
        if pw_error:
            flash(pw_error, 'warning')
            return render_template('forgot_password.html', mode='reset', token=token)
        if password != confirm:
            flash('Passwords do not match.', 'warning')
            return render_template('forgot_password.html', mode='reset', token=token)

        user.set_password(password)
        user.session_version = int(getattr(user, 'session_version', 1) or 1) + 1
        db.session.commit()
        log_audit_event(user.id, 'PASSWORD_RESET_SUCCESS', f'username={user.username}', _client_ip())
        try:
            from app.notify import notify_user
            notify_user(user.id, 'SYSTEM', 'รหัสผ่านบัญชีของคุณถูกเปลี่ยนเรียบร้อยแล้ว', target_url='/settings')
        except Exception:
            pass
        flash('รีเซ็ตรหัสผ่านสำเร็จแล้ว! กรุณาเข้าสู่ระบบด้วยรหัสผ่านใหม่', 'success')
        return redirect(url_for('auth.login'))

    return render_template('forgot_password.html', mode='reset', token=token)


@bp.route('/logout')
@login_required
def logout():
    logout_user()
    session.clear()
    return redirect(url_for('auth.login'))
