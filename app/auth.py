import re
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from urllib.parse import urljoin, urlparse

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user

from app import db
from app.models import User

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


def _client_ip() -> str:
    forwarded = request.headers.get('X-Forwarded-For', '')
    if forwarded:
        return forwarded.split(',')[0].strip()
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
            flash('Invalid username or password', 'danger')
            return redirect(url_for('auth.login'))

        if user.is_active_account is False:
            flash('Account suspended. Please contact support.', 'danger')
            return redirect(url_for('auth.login'))

        _login_limiter.clear(ip_key)
        if user_key:
            _login_limiter.clear(user_key)

        login_user(user)
        session.permanent = True
        session['_csrf_token'] = secrets.token_hex(32)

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
        user = User(
            username=username,
            is_admin=False,
            is_active_account=True,
            plan='TRIAL',
            plan_expires_at=now + timedelta(days=60),
            paper_thb=100000.0,
            paper_holdings_json='{}',
            created_at=now,
        )
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        _register_limiter.record(ip_key)

        flash('Registration successful! 60-day Free Trial & 100,000 THB simulation wallet activated. Please login.', 'success')
        return redirect(url_for('auth.login'))

    return render_template('register.html')


@bp.route('/logout')
@login_required
def logout():
    logout_user()
    session.pop('_csrf_token', None)
    return redirect(url_for('auth.login'))
