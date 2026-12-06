import re
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from urllib.parse import urljoin, urlparse

from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app import db
from app.models import User, log_audit_event

bp = Blueprint('auth', __name__)

USERNAME_PATTERN = re.compile(r'^[A-Za-z0-9_.-]{3,64}$')
MIN_PASSWORD_LENGTH = 8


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
    # Reject protocol-relative URLs like //evil.com
    if target.startswith('//'):
        return False
    ref_url = urlparse(request.host_url)
    test_url = urlparse(urljoin(request.host_url, target))
    return test_url.scheme in ('http', 'https') and ref_url.netloc == test_url.netloc


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))

    if request.method == 'POST':
        ip_key = f'ip:{_client_ip()}'
        username = (request.form.get('username') or '').strip()
        password = request.form.get('password') or ''
        user_key = f'user:{username.lower()}' if username else ''

        if _login_limiter.is_limited(ip_key) or (user_key and _login_limiter.is_limited(user_key)):
            flash('Too many login attempts. Please wait a few minutes and try again.', 'danger')
            return render_template('login.html'), 429

        user = User.query.filter_by(username=username).first() if username else None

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

        _login_limiter.clear(ip_key)
        if user_key:
            _login_limiter.clear(user_key)

        login_user(user)
        session.permanent = True
        session['_csrf_token'] = secrets.token_hex(32)
        session['_sv'] = int(getattr(user, 'session_version', 1) or 1)
        log_audit_event(user.id, 'LOGIN_SUCCESS', f'username={username}', _client_ip())

        next_page = request.args.get('next') or request.form.get('next')
        if next_page and _is_safe_redirect_url(next_page):
            return redirect(next_page)
        return redirect(url_for('main.dashboard'))

    return render_template('login.html')


@bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))

    if request.method == 'POST':
        ip_key = f'reg:{_client_ip()}'
        if _register_limiter.is_limited(ip_key):
            flash('Too many registration attempts. Please try again later.', 'danger')
            return render_template('register.html'), 429

        username = (request.form.get('username') or '').strip()
        password = request.form.get('password') or ''
        confirm_password = request.form.get('confirm_password')

        if not USERNAME_PATTERN.match(username):
            flash('Username must be 3-64 characters (letters, numbers, _, -, .).', 'warning')
            return redirect(url_for('auth.register'))

        if len(password) < MIN_PASSWORD_LENGTH:
            flash(f'Password must be at least {MIN_PASSWORD_LENGTH} characters long.', 'warning')
            return redirect(url_for('auth.register'))

        if confirm_password is not None and password != confirm_password:
            flash('Passwords do not match.', 'warning')
            return redirect(url_for('auth.register'))

        if User.query.filter_by(username=username).first():
            _register_limiter.record(ip_key)
            flash('Username already exists', 'warning')
            return redirect(url_for('auth.register'))

        now = datetime.utcnow()
        ref_input = (request.form.get('referral_code') or request.args.get('ref') or '').strip().upper()[:16]
        referrer = User.query.filter_by(referral_code=ref_input).first() if ref_input else None
        trial_days = 75 if referrer else 60

        user = User(
            username=username,
            is_admin=False,
            is_active_account=True,
            plan='TRIAL',
            plan_expires_at=now + timedelta(days=trial_days),
            paper_thb=100000.0,
            paper_holdings_json='{}',
            referral_code=f'KB{secrets.token_hex(4).upper()}',
            referred_by_id=referrer.id if referrer else None,
            created_at=now,
        )
        user.set_password(password)
        db.session.add(user)

        if referrer is not None and not referrer.is_admin and (referrer.plan or '').upper() != 'LIFETIME':
            base_dt = referrer.plan_expires_at if (referrer.plan_expires_at and referrer.plan_expires_at > now) else now
            referrer.plan_expires_at = base_dt + timedelta(days=15)

        db.session.commit()
        _register_limiter.record(ip_key)
        log_audit_event(user.id, 'REGISTER', f'ref={ref_input or "-"}', _client_ip())

        if referrer:
            flash('Registration successful! 75-day Free Trial (+15 referral bonus days!) & 100,000 THB simulation wallet activated. Please login.', 'success')
        else:
            flash('Registration successful! 60-day Free Trial & 100,000 THB simulation wallet activated. Please login.', 'success')
        return redirect(url_for('auth.login'))

    return render_template('register.html')


def _reset_serializer():
    return URLSafeTimedSerializer(current_app.config['SECRET_KEY'])


@bp.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))

    if request.method == 'POST':
        ip = _client_ip()
        if not check_rate_limit('forgot_pwd', ip, limit=5, window_sec=600):
            flash('Too many password reset requests. Please try again later.', 'danger')
            return render_template('forgot_password.html', mode='request', token=''), 429

        username = (request.form.get('username') or '').strip()
        user = User.query.filter_by(username=username).first() if username else None
        if user is not None:
            pw_fp = (user.password_hash or '')[:16]
            token = _reset_serializer().dumps({'uid': user.id, 'u': user.username, 'pfp': pw_fp}, salt='password-reset-v1')
            reset_url = url_for('auth.reset_password', token=token, _external=True)
            log_audit_event(user.id, 'PASSWORD_RESET_REQUEST', f'username={username}', ip)

            line_uid = (getattr(user, 'line_user_id', '') or '').strip()
            if line_uid:
                try:
                    from app.line_bot import push_line_messages
                    push_line_messages(line_uid, [{
                        'type': 'text',
                        'text': f'คำขอรีเซ็ตรหัสผ่าน Bitkub Bot (@{user.username})\nกดลิงก์นี้ภายใน 15 นาที:\n{reset_url}',
                    }])
                except Exception:
                    pass

        flash('หากบัญชีนี้มีอยู่ในระบบและเชื่อม LINE OA ไว้ เราได้ส่งลิงก์รีเซ็ตรหัสผ่าน (มีอายุ 15 นาที) ไปยัง LINE ของคุณแล้ว หรือติดต่อแอดมินเพื่อช่วยเหลือ', 'info')
        return redirect(url_for('auth.forgot_password'))

    return render_template('forgot_password.html', mode='request', token='')


@bp.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))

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
    expected_fp = (user.password_hash or '')[:16]
    if payload.get('pfp') is not None and payload.get('pfp') != expected_fp:
        flash('ลิงก์รีเซ็ตรหัสผ่านนี้ถูกใช้งานไปแล้ว กรุณาขอลิงก์ใหม่', 'danger')
        return redirect(url_for('auth.forgot_password'))

    if request.method == 'POST':
        password = request.form.get('password') or ''
        confirm = request.form.get('confirm_password') or ''
        if len(password) < MIN_PASSWORD_LENGTH:
            flash(f'Password must be at least {MIN_PASSWORD_LENGTH} characters long.', 'warning')
            return render_template('forgot_password.html', mode='reset', token=token)
        if password != confirm:
            flash('Passwords do not match.', 'warning')
            return render_template('forgot_password.html', mode='reset', token=token)

        user.set_password(password)
        user.session_version = int(getattr(user, 'session_version', 1) or 1) + 1
        db.session.commit()
        log_audit_event(user.id, 'PASSWORD_RESET_SUCCESS', f'username={user.username}', _client_ip())
        flash('รีเซ็ตรหัสผ่านสำเร็จแล้ว! กรุณาเข้าสู่ระบบด้วยรหัสผ่านใหม่', 'success')
        return redirect(url_for('auth.login'))

    return render_template('forgot_password.html', mode='reset', token=token)


@bp.route('/logout')
@login_required
def logout():
    logout_user()
    session.pop('_csrf_token', None)
    return redirect(url_for('auth.login'))
