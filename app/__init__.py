import hmac
import logging
from logging.handlers import RotatingFileHandler
import os
import secrets
from flask import Flask, jsonify, redirect, render_template, request, session, url_for
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, current_user, logout_user
from config import Config

db = SQLAlchemy()
login_manager = LoginManager()
login_manager.login_view = 'auth.login'

_CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://code.jquery.com; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://fonts.googleapis.com; "
    "font-src 'self' data: https://fonts.gstatic.com https://cdnjs.cloudflare.com https://cdn.jsdelivr.net; "
    "img-src 'self' data: blob: https:; "
    "connect-src 'self' https://api.bitkub.com https://cdn.jsdelivr.net; "
    "worker-src 'self'; "
    "frame-ancestors 'self'; "
    "base-uri 'self'; "
    "form-action 'self'"
)

_CSRF_EXEMPT_PATHS = {'/api/payments/webhook'}


def generate_csrf_token():
    """Return the per-session CSRF token, creating one if needed."""
    token = session.get('_csrf_token')
    if not token:
        token = secrets.token_hex(32)
        session['_csrf_token'] = token
    return token


def _is_json_request():
    if request.path.startswith('/api/'):
        return True
    if request.is_json:
        return True
    return request.headers.get('X-Requested-With') == 'XMLHttpRequest'


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)

    # Persistent RotatingFileHandler (5MB x 5 backups) for production observability
    if not app.config.get('TESTING', False):
        try:
            log_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'logs')
            os.makedirs(log_dir, exist_ok=True)
            log_path = os.path.join(log_dir, 'bitkub_bot.log')
            if not any(isinstance(h, RotatingFileHandler) for h in app.logger.handlers):
                fh = RotatingFileHandler(log_path, maxBytes=5 * 1024 * 1024, backupCount=5, encoding='utf-8')
                fh.setLevel(logging.INFO)
                fh.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(name)s: %(message)s'))
                app.logger.addHandler(fh)
                app.logger.setLevel(logging.INFO)
                app.logger.propagate = False
        except OSError:
            pass

    # Respect X-Forwarded-For / X-Forwarded-Proto / X-Forwarded-Host behind Nginx HTTPS proxy
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    # High-Scale Level A: tune MySQL SQLAlchemy connection pool (skip SQLite in-memory tests)
    db_uri = str(app.config.get('SQLALCHEMY_DATABASE_URI') or '').lower()
    if db_uri.startswith('mysql'):
        eng_opts = dict(app.config.get('SQLALCHEMY_ENGINE_OPTIONS') or {})
        eng_opts.setdefault('pool_size', int(os.environ.get('DB_POOL_SIZE', '20')))
        eng_opts.setdefault('max_overflow', int(os.environ.get('DB_MAX_OVERFLOW', '30')))
        eng_opts.setdefault('pool_pre_ping', True)
        eng_opts.setdefault('pool_recycle', int(os.environ.get('DB_POOL_RECYCLE', '1800')))
        app.config['SQLALCHEMY_ENGINE_OPTIONS'] = eng_opts

    db.init_app(app)
    login_manager.init_app(app)

    @login_manager.unauthorized_handler
    def _unauthorized():
        if _is_json_request():
            return jsonify({'ok': False, 'error': 'กรุณาเข้าสู่ระบบ'}), 401
        return redirect(url_for('auth.login', next=request.path))

    # Expose csrf_token() globally in Jinja templates
    app.jinja_env.globals['csrf_token'] = generate_csrf_token

    @app.before_request
    def enforce_session_version():
        if request.path.startswith('/static/') or request.path == '/health':
            return None
        if current_user.is_authenticated:
            if getattr(current_user, 'is_active_account', True) is False:
                logout_user()
                session.clear()
                if _is_json_request():
                    return jsonify({'error': 'Account suspended'}), 401
                return redirect(url_for('auth.login'))
            user_sv = int(getattr(current_user, 'session_version', 1) or 1)
            sess_sv = session.get('_sv')
            if sess_sv is not None and int(sess_sv) != user_sv:
                logout_user()
                session.clear()
                if _is_json_request():
                    return jsonify({'error': 'Session expired. Please login again.'}), 401
                return redirect(url_for('auth.login'))
            if not getattr(current_user, 'is_admin', False) and not getattr(current_user, 'can_use_app', True):
                allowed = (
                    request.path in (
                        '/pending', '/logout', '/contact', '/privacy', '/terms',
                        '/download', '/download/android.apk',
                        '/download/tester', '/download/tester/status',
                        '/api/app-version', '/.well-known/assetlinks.json',
                        '/robots.txt', '/sitemap.xml', '/llms.txt',
                        '/resend-verification', '/sw.js',
                    )
                    or request.path.startswith('/static/')
                    or request.path.startswith('/verify-email')
                )
                if not allowed:
                    if _is_json_request():
                        return jsonify({'ok': False, 'error': 'บัญชีนี้รอแอดมินอนุมัติก่อนใช้งาน'}), 403
                    return redirect(url_for('auth.pending_approval'))
        return None

    @app.before_request
    def csrf_protect():
        if not app.config.get('CSRF_ENABLED', True):
            return None
        if request.method == 'GET':
            if not request.path.startswith('/static/') and request.path != '/health':
                generate_csrf_token()
            return None
        if request.method not in ('POST', 'PUT', 'PATCH', 'DELETE'):
            return None
        if (
            request.path in _CSRF_EXEMPT_PATHS
            or request.path.startswith('/api/webhook/tradingview/')
            or request.path == '/api/line/webhook'
        ):
            return None

        expected = session.get('_csrf_token')
        submitted = (
            request.form.get('csrf_token')
            or request.headers.get('X-CSRFToken')
            or request.headers.get('X-CSRF-Token')
        )
        if not submitted and request.is_json:
            body = request.get_json(silent=True) or {}
            if isinstance(body, dict):
                submitted = body.get('csrf_token')

        if not expected or not submitted or not hmac.compare_digest(str(expected), str(submitted)):
            if _is_json_request():
                return jsonify({'error': 'Invalid or missing CSRF token'}), 400
            return render_template(
                'error.html',
                code=400,
                message='Invalid or expired security token. Please refresh the page and try again.'
            ), 400
        return None

    @app.after_request
    def set_security_and_cache_headers(response):
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
        response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        response.headers.setdefault(
            'Permissions-Policy',
            'geolocation=(), microphone=(), camera=(), payment=(), usb=()'
        )
        response.headers.setdefault('Cross-Origin-Opener-Policy', 'same-origin')
        response.headers.setdefault('Cross-Origin-Resource-Policy', 'same-origin')
        response.headers.setdefault('X-Permitted-Cross-Domain-Policies', 'none')
        response.headers.setdefault('Content-Security-Policy', _CSP_POLICY)
        if request.is_secure:
            response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')

        if request.path == '/sw.js':
            response.headers['Cache-Control'] = 'no-cache, must-revalidate'
        elif request.path.startswith('/static/') and not request.path.startswith('/static/uploads/'):
            if request.args.get('v'):
                response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
            else:
                response.headers.setdefault('Cache-Control', 'public, max-age=604800')
        elif (
            request.path.startswith((
                '/settings', '/admin', '/wallets', '/bot', '/simulation',
                '/dashboard', '/smart-trade', '/octobot', '/agent', '/api/',
            ))
            and request.path not in ('/api/app-version',)
            and not request.path.startswith('/api/social/media/')
        ):
            response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, private'
            response.headers['Pragma'] = 'no-cache'
        try:
            from app.seo import apply_seo_headers
            apply_seo_headers(response)
        except Exception:
            pass
        return response

    @app.template_filter('bkk_time')
    def _bkk_time_filter(dt, fmt='%d/%m/%Y %H:%M'):
        if not dt:
            return '-'
        from datetime import timedelta as _td
        try:
            return (dt + _td(hours=7)).strftime(fmt)
        except Exception:
            return str(dt)

    # Register Blueprints
    from app.auth import bp as auth_bp
    app.register_blueprint(auth_bp)

    from app.main import bp as main_bp
    app.register_blueprint(main_bp)

    from app.payments import bp as payments_bp
    app.register_blueprint(payments_bp)

    from app.seo import bp as seo_bp
    app.register_blueprint(seo_bp)

    from app.simulation import bp as simulation_bp
    app.register_blueprint(simulation_bp)

    from app.octobot import bp as octobot_bp
    app.register_blueprint(octobot_bp)

    from app.line_bot import bp as line_bp
    app.register_blueprint(line_bp)

    from app.social import bp as social_bp
    app.register_blueprint(social_bp)

    from app.smart_trade import bp as smart_trade_bp
    app.register_blueprint(smart_trade_bp)

    from app.agent_chat import bp as agent_chat_bp
    app.register_blueprint(agent_chat_bp)

    try:
        from app.admin import bp as admin_bp
        app.register_blueprint(admin_bp)
    except ImportError:
        pass

    # Ensure models are imported and DB schema is up to date
    from app import models  # noqa: F401
    if not app.config.get('SKIP_DB_MIGRATE', False):
        from app.db_migrate import ensure_schema
        ensure_schema(app)

    @app.errorhandler(400)
    def bad_request(e):
        if _is_json_request():
            return jsonify({'error': 'Bad request'}), 400
        return render_template('error.html', code=400, message='Bad request. Please check your input and try again.'), 400

    @app.errorhandler(403)
    def forbidden(e):
        if _is_json_request():
            return jsonify({'error': 'Forbidden'}), 403
        return render_template('error.html', code=403, message='Access denied. Administrator privileges required.'), 403

    @app.errorhandler(404)
    def not_found(e):
        if _is_json_request():
            return jsonify({'error': 'Not found'}), 404
        return render_template('error.html', code=404, message='Page not found.'), 404

    @app.errorhandler(413)
    def payload_too_large(e):
        if _is_json_request():
            return jsonify({'error': 'File or request payload exceeds 25 MB limit.'}), 413
        return render_template('error.html', code=413, message='ไฟล์หรือข้อมูลมีขนาดใหญ่เกินกำหนด (สูงสุด 25 MB)'), 413

    @app.errorhandler(429)
    def too_many_requests(e):
        if _is_json_request():
            return jsonify({'error': 'Too many requests. Please try again later.'}), 429
        return render_template('error.html', code=429, message='Too many attempts. Please wait a few minutes and try again.'), 429

    @app.errorhandler(500)
    def server_error(e):
        try:
            db.session.rollback()
        except Exception:
            pass
        if _is_json_request():
            return jsonify({'error': 'Internal server error'}), 500
        return render_template('error.html', code=500, message='Something went wrong. Please try again.'), 500

    return app
