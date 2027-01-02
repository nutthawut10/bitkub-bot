"""Public Android closed-testing signup helpers."""

import hashlib
import re
from datetime import datetime

from flask import current_app
from sqlalchemy import func

from app.models import AndroidTesterSignup, User

EMAIL_PATTERN = re.compile(r'^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$')
GOOGLE_EMAIL_DOMAINS = {'gmail.com', 'googlemail.com'}

TESTER_STATUSES = ('NEW', 'ADDED', 'INVITED', 'JOINED', 'REJECTED')
TESTER_STATUS_LABELS = {
    'NEW': 'รอเพิ่มสิทธิ์',
    'ADDED': 'เพิ่มใน Play Console แล้ว',
    'INVITED': 'ส่งคำเชิญแล้ว',
    'JOINED': 'เข้าร่วมแล้ว',
    'REJECTED': 'ไม่รับรายชื่อนี้',
}
TESTER_STATUS_PUBLIC = {
    'NEW': 'ได้รับอีเมลแล้ว กำลังรอแอดมินเพิ่มสิทธิ์ใน Google Play',
    'ADDED': 'แอดมินเพิ่มสิทธิ์แล้ว กดลิงก์เข้าร่วมทดสอบ แล้วติดตั้งจาก Google Play',
    'INVITED': 'ส่งคำเชิญแล้ว เปิดลิงก์ Google Play แล้วยอมรับคำเชิญเพื่อติดตั้งแอป',
    'JOINED': 'คุณอยู่ในรายชื่อผู้ทดสอบแล้ว เปิด Google Play เพื่อติดตั้งหรืออัปเดตแอปได้',
    'REJECTED': 'รายชื่อนี้ยังใช้ทดลองแอปไม่ได้ หากคิดว่าผิดพลาด ให้ติดต่อแอดมิน',
}


def normalize_email(value: str) -> str:
    return str(value or '').strip().lower().replace(' ', '')[:120]


def is_valid_email(value: str) -> bool:
    raw = str(value or '').strip().lower().replace(' ', '')
    return bool(raw) and len(raw) <= 120 and bool(EMAIL_PATTERN.match(raw))


def is_google_email(value: str) -> bool:
    email = normalize_email(value)
    if '@' not in email:
        return False
    return email.rsplit('@', 1)[-1] in GOOGLE_EMAIL_DOMAINS


def hash_client_ip(ip: str) -> str:
    secret = ''
    try:
        secret = str(current_app.config.get('SECRET_KEY') or '')
    except Exception:
        secret = ''
    raw = f'{secret}|{str(ip or "").strip()}'.encode('utf-8')
    return hashlib.sha256(raw).hexdigest()[:32]


def status_label(status: str) -> str:
    key = str(status or 'NEW').strip().upper()
    return TESTER_STATUS_LABELS.get(key, TESTER_STATUS_LABELS['NEW'])


def public_status_message(status: str) -> str:
    key = str(status or 'NEW').strip().upper()
    return TESTER_STATUS_PUBLIC.get(key, TESTER_STATUS_PUBLIC['NEW'])


def match_user_id_for_email(email: str):
    email = normalize_email(email)
    if not email:
        return None
    user = User.query.filter(func.lower(User.email) == email).first()
    return user.id if user is not None else None


def upsert_tester_signup(
    email: str,
    display_name: str = '',
    note: str = '',
    ip: str = '',
    user_agent: str = '',
    source: str = 'download',
):
    """Create or refresh a tester signup. Returns (row, created)."""
    email = normalize_email(email)
    display_name = str(display_name or '').strip()[:80]
    note = str(note or '').strip()[:240]
    now = datetime.utcnow()
    row = AndroidTesterSignup.query.filter_by(email=email).first()
    created = row is None
    if created:
        row = AndroidTesterSignup(
            email=email,
            display_name=display_name,
            note=note,
            status='NEW',
            is_google_email=is_google_email(email),
            matched_user_id=match_user_id_for_email(email),
            source=str(source or 'download')[:32],
            ip_hash=hash_client_ip(ip),
            user_agent=str(user_agent or '')[:180],
            created_at=now,
            updated_at=now,
        )
    else:
        if display_name:
            row.display_name = display_name
        if note:
            row.note = note
        row.is_google_email = is_google_email(email)
        if not row.matched_user_id:
            row.matched_user_id = match_user_id_for_email(email)
        row.ip_hash = hash_client_ip(ip) or row.ip_hash
        if user_agent:
            row.user_agent = str(user_agent)[:180]
        row.updated_at = now
        if (row.status or '').upper() == 'REJECTED':
            row.status = 'NEW'
            row.processed_at = None
            row.processed_by_id = None
    return row, created


def tester_counts(rows) -> dict:
    counts = {key: 0 for key in TESTER_STATUSES}
    counts['total'] = 0
    counts['google'] = 0
    for row in rows:
        status = str(getattr(row, 'status', '') or 'NEW').upper()
        if status not in counts:
            status = 'NEW'
        counts[status] += 1
        counts['total'] += 1
        if getattr(row, 'is_google_email', False):
            counts['google'] += 1
    return counts
