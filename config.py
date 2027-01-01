import base64
import hashlib
import os
import secrets
from datetime import timedelta

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SECRET_KEY_FILE = os.path.join(BASE_DIR, '.secret_key')
ENV_FILE = os.path.join(BASE_DIR, '.env')


def _load_dotenv():
    if not os.path.exists(ENV_FILE):
        return
    try:
        with open(ENV_FILE, 'r', encoding='utf-8') as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith('#') or '=' not in s:
                    continue
                k, v = s.split('=', 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except OSError:
        pass


_load_dotenv()


def _load_or_create_secret_key():
    env_key = os.environ.get('SECRET_KEY')
    if env_key and env_key.strip():
        return env_key.strip()

    try:
        if os.path.exists(SECRET_KEY_FILE):
            with open(SECRET_KEY_FILE, 'r', encoding='utf-8') as f:
                existing = f.read().strip()
                if len(existing) >= 32:
                    return existing
    except OSError:
        pass

    generated = secrets.token_hex(32)
    try:
        with open(SECRET_KEY_FILE, 'w', encoding='utf-8') as f:
            f.write(generated + '\n')
        try:
            os.chmod(SECRET_KEY_FILE, 0o600)
        except OSError:
            pass
    except OSError:
        pass
    return generated


def derive_fernet_key(secret: str) -> bytes:
    """Derive a valid 32-byte URL-safe base64 Fernet key from a secret string."""
    digest = hashlib.sha256(secret.encode('utf-8')).digest()
    return base64.urlsafe_b64encode(digest)


class Config:
    SECRET_KEY = _load_or_create_secret_key()
    ENCRYPTION_KEY = os.environ.get('ENCRYPTION_KEY') or SECRET_KEY

    # Database Connection (set DATABASE_URL in .env for MySQL; defaults to local SQLite)
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        'DATABASE_URL',
        f"sqlite:///{os.path.join(BASE_DIR, 'bitkub_bot.db')}"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        'pool_pre_ping': True,
        'pool_recycle': 280,
    }

    # Session & Cookie Security
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = os.environ.get('SESSION_COOKIE_SECURE', '0') == '1'
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = 'Lax'
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE
    PERMANENT_SESSION_LIFETIME = timedelta(hours=12)

    # CSRF, Upload Cap & Performance
    CSRF_ENABLED = True
    MAX_CONTENT_LENGTH = 25 * 1024 * 1024
    SEND_FILE_MAX_AGE_DEFAULT = timedelta(days=7)
