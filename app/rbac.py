"""Role-Based Access Control (RBAC) — 2-role system: USER and ADMIN.

Single source of truth for role constants, checks, atomic updates,
route decorators, and the permission overview shown in the Admin Console.
"""

from functools import wraps

from flask import abort, jsonify, redirect, request, url_for
from flask_login import current_user, login_required

ROLE_USER = 'USER'
ROLE_ADMIN = 'ADMIN'
VALID_ROLES = (ROLE_USER, ROLE_ADMIN)

ROLE_LABELS = {
    ROLE_USER: 'ผู้ใช้ทั่วไป',
    ROLE_ADMIN: 'ผู้ดูแลระบบ (Admin)',
}

ROLE_PERMISSION_MATRIX = [
    {'feature': 'ใช้งานบอทเทรด (DCA / Grid / Rebalance)', 'user': True, 'admin': True},
    {'feature': 'พอร์ตจริง, กระเป๋าเงิน, SmartTrade, พอร์ตจำลอง', 'user': True, 'admin': True},
    {'feature': 'ชุมชนเทรด (โพสต์ / คอมเมนต์ / ติดตาม)', 'user': True, 'admin': True},
    {'feature': 'ตั้งค่าส่วนตัว (Bitkub API Key, รหัสผ่าน, แจ้งเตือนส่วนตัว)', 'user': True, 'admin': True},
    {'feature': 'หน้า Admin Console & อนุมัติสมาชิกใหม่', 'user': False, 'admin': True},
    {'feature': 'เปลี่ยน Role / ระงับบัญชี / บังคับออกจากระบบ', 'user': False, 'admin': True},
    {'feature': 'ตั้งค่าระบบ (Groq AI Key, Gmail SMTP, ประกาศระบบ)', 'user': False, 'admin': True},
    {'feature': 'ตั้งค่า LINE OA กลาง & ติดตั้ง Rich Menu', 'user': False, 'admin': True},
    {'feature': 'จัดการผู้ทดสอบ Android & Play Store API', 'user': False, 'admin': True},
    {'feature': 'ปักหมุดโพสต์ / ลบโพสต์ผู้อื่น / จัดการรายงาน & Audit Log', 'user': False, 'admin': True},
]


def _wants_json() -> bool:
    return (
        request.path.startswith('/api/')
        or request.is_json
        or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    )


def normalize_role(value) -> str:
    raw = str(value or '').strip().upper()
    if raw == ROLE_ADMIN:
        return ROLE_ADMIN
    return ROLE_USER


def get_user_role(user) -> str:
    if user is None:
        return ROLE_USER
    if bool(getattr(user, 'is_admin', False)):
        return ROLE_ADMIN
    return normalize_role(getattr(user, 'role', ROLE_USER))


def is_admin(user) -> bool:
    return get_user_role(user) == ROLE_ADMIN


def set_user_role(user, role: str) -> str:
    """Atomically sync both user.role and legacy user.is_admin boolean."""
    raw = str(role or '').strip().upper()
    if raw not in VALID_ROLES:
        raise ValueError(f'Unsupported role: {role}')
    user.role = raw
    user.is_admin = (raw == ROLE_ADMIN)
    return raw


def count_active_admins() -> int:
    from app.models import User
    return int(
        User.query.filter(
            (User.is_admin.is_(True)) | (User.role == ROLE_ADMIN),
            (User.is_active_account.is_(True)) | (User.is_active_account.is_(None)),
        ).count()
        or 0
    )


def role_required(*allowed_roles):
    allowed = {normalize_role(r) for r in allowed_roles} or {ROLE_ADMIN}

    def decorator(fn):
        @wraps(fn)
        @login_required
        def wrapper(*args, **kwargs):
            if get_user_role(current_user) not in allowed:
                if _wants_json():
                    return jsonify({'ok': False, 'error': 'ต้องมีสิทธิ์ผู้ดูแลระบบ (Admin) เท่านั้น'}), 403
                abort(403)
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def admin_required(fn):
    return role_required(ROLE_ADMIN)(fn)
