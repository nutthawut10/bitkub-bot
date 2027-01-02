from functools import wraps

from datetime import datetime
import html
from io import StringIO
import csv
import re

from flask import Blueprint, Response, render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user

from app import db
from app.models import (
    User,
    TradeSettings,
    TradeHistory,
    PaymentOrder,
    ContactMessage,
    PlatformSetting,
    ContentReport,
    SocialPost,
    AuditLog,
    AndroidTesterSignup,
    get_platform_setting,
    set_platform_setting,
    log_audit_event,
)
from app.android_testers import TESTER_STATUSES, tester_counts
from app.rbac import (
    ROLE_ADMIN,
    ROLE_LABELS,
    ROLE_PERMISSION_MATRIX,
    ROLE_USER,
    VALID_ROLES,
    admin_required,
    count_active_admins,
    get_user_role,
    set_user_role,
)

bp = Blueprint('admin', __name__, url_prefix='/admin')


@bp.route('/')
@admin_required
def index():
    users = User.query.order_by(User.id.asc()).all()
    orders = PaymentOrder.query.order_by(PaymentOrder.created_at.desc()).limit(100).all()
    messages = ContactMessage.query.order_by(ContactMessage.created_at.desc()).limit(100).all()
    all_bots = TradeSettings.query.all()

    bot_counts = {}
    for b in all_bots:
        bot_counts[b.user_id] = bot_counts.get(b.user_id, 0) + 1

    paid_orders = [o for o in orders if o.status == 'PAID']
    pending_orders = [o for o in orders if o.status == 'PENDING']
    unread_messages = [m for m in messages if m.status == 'NEW']

    pending_users = [u for u in users if getattr(u, 'approval_state', 'APPROVED') == 'PENDING']
    rejected_users = [u for u in users if getattr(u, 'approval_state', 'APPROVED') == 'REJECTED']
    stats = {
        'total_users': len(users),
        'active_plans': sum(1 for u in users if getattr(u, 'can_use_app', False)),
        'suspended_users': sum(1 for u in users if not getattr(u, 'is_active_account', True)),
        'pending_users': len(pending_users),
        'rejected_users': len(rejected_users),
        'total_revenue_thb': sum(float(o.amount_thb or 0) for o in paid_orders),
        'active_bots': sum(1 for b in all_bots if b.is_active),
        'pending_payments': len(pending_orders),
        'unread_messages': len(unread_messages),
        'open_reports': ContentReport.query.filter_by(status='OPEN').count(),
        'tester_new': 0,
        'tester_total': 0,
    }

    testers = []
    tester_stats = tester_counts([])
    tester_user_map = {}
    try:
        testers = AndroidTesterSignup.query.order_by(AndroidTesterSignup.created_at.desc()).limit(500).all()
        tester_stats = tester_counts(testers)
        stats['tester_new'] = tester_stats.get('NEW', 0)
        stats['tester_total'] = tester_stats.get('total', 0)
        tester_user_ids = [t.matched_user_id for t in testers if t.matched_user_id]
        if tester_user_ids:
            for u in User.query.filter(User.id.in_(tester_user_ids)).all():
                tester_user_map[u.id] = u.username
    except Exception:
        db.session.rollback()
        testers = []
        tester_stats = tester_counts([])
        tester_user_map = {}

    raw_groq = get_platform_setting('groq_api_key', '')
    masked_groq = (
        f"{raw_groq[:6]}••••••••{raw_groq[-4:]}"
        if len(raw_groq) > 10
        else ('••••••••' if raw_groq else '')
    )
    platform_cfg = {
        'has_groq_key': bool(raw_groq),
        'masked_groq_key': masked_groq,
        'system_announcement': get_platform_setting('system_announcement', ''),
    }

    user_map = {u.id: u.username for u in users}

    reports = ContentReport.query.order_by(ContentReport.created_at.desc()).limit(100).all()
    post_ids = [r.target_id for r in reports if (r.target_type or '').strip().upper() == 'POST' and r.target_id]
    report_posts = {}
    if post_ids:
        for p in SocialPost.query.filter(SocialPost.id.in_(post_ids)).all():
            report_posts[p.id] = p

    raw_smtp_pw = get_platform_setting('smtp_app_password', '')
    smtp_email_val = get_platform_setting('smtp_email', '')
    smtp_enabled_val = str(get_platform_setting('smtp_enabled', '0')).strip().lower() in ('1', 'true', 'yes', 'on')
    gmail_cfg = {
        'smtp_email': smtp_email_val,
        'has_smtp_password': bool(raw_smtp_pw),
        'masked_smtp_password': f"••••••••{raw_smtp_pw[-4:]}" if len(raw_smtp_pw) >= 4 else ('••••••••' if raw_smtp_pw else ''),
        'smtp_from_name': get_platform_setting('smtp_from_name', 'Stupid Bot') or 'Stupid Bot',
        'smtp_enabled': smtp_enabled_val,
        'smtp_configured': bool(smtp_enabled_val and smtp_email_val and raw_smtp_pw),
        'smtp_last_test_at': get_platform_setting('smtp_last_test_at', ''),
        'smtp_last_test_ok': get_platform_setting('smtp_last_test_ok', ''),
        'smtp_last_test_to': get_platform_setting('smtp_last_test_to', ''),
        'smtp_last_test_msg': get_platform_setting('smtp_last_test_msg', ''),
        'verified_count': sum(1 for u in users if bool(u.email_verified)),
        'unverified_count': sum(1 for u in users if not u.is_admin and not bool(u.email_verified)),
        'unverified_approved_count': sum(
            1 for u in users
            if not u.is_admin and not bool(u.email_verified) and (u.approval_status or '').upper() == 'APPROVED'
        ),
    }

    from app.playstore_api import get_playstore_config
    import os as _os
    playstore_cfg = get_playstore_config()
    project_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    local_aab_path = _os.path.join(project_root, 'mobile', 'dist', 'bitkub-bot-release.aab')
    playstore_cfg['has_local_aab'] = _os.path.exists(local_aab_path)
    playstore_cfg['local_aab_mb'] = round(_os.path.getsize(local_aab_path) / (1024 * 1024), 2) if playstore_cfg['has_local_aab'] else 0.0

    audit_logs = AuditLog.query.order_by(AuditLog.created_at.desc()).limit(40).all()

    return render_template(
        'admin.html',
        stats=stats,
        users=users,
        pending_users=pending_users,
        user_map=user_map,
        bot_counts=bot_counts,
        orders=orders,
        messages=messages,
        reports=reports,
        report_posts=report_posts,
        platform_cfg=platform_cfg,
        gmail_cfg=gmail_cfg,
        playstore_cfg=playstore_cfg,
        audit_logs=audit_logs,
        testers=testers,
        tester_stats=tester_stats,
        tester_user_map=tester_user_map,
        role_matrix=ROLE_PERMISSION_MATRIX,
        role_labels=ROLE_LABELS,
    )


@bp.route('/gmail-config', methods=['POST'])
@admin_required
def update_gmail_config():
    smtp_email = (request.form.get('smtp_email') or '').strip().lower()
    smtp_app_password = (request.form.get('smtp_app_password') or '').strip().replace(' ', '')
    smtp_from_name = (request.form.get('smtp_from_name') or 'Stupid Bot').replace('\r', ' ').replace('\n', ' ').strip()[:80] or 'Stupid Bot'
    smtp_enabled = '1' if str(request.form.get('smtp_enabled') or '').strip().lower() in ('1', 'true', 'on', 'yes') else '0'

    existing_pw = get_platform_setting('smtp_app_password', '') or ''
    effective_pw = smtp_app_password or existing_pw
    if smtp_enabled == '1' and (not smtp_email or '@' not in smtp_email or not effective_pw):
        flash('กรุณากรอกอีเมล Gmail และ Google App Password 16 หลักให้ครบก่อนเปิดใช้งาน', 'warning')
        return _admin_redirect('gmail')

    set_platform_setting('smtp_email', smtp_email, is_secret=False, commit=False)
    if smtp_app_password:
        set_platform_setting('smtp_app_password', smtp_app_password, is_secret=True, commit=False)
    set_platform_setting('smtp_from_name', smtp_from_name, is_secret=False, commit=False)
    set_platform_setting('smtp_enabled', smtp_enabled, is_secret=False, commit=True)
    log_audit_event(current_user.id, 'ADMIN_GMAIL_CONFIG', f'enabled={smtp_enabled} email={smtp_email}', request.remote_addr or '')
    status_lbl = 'เปิดใช้งานแล้ว' if smtp_enabled == '1' else 'บันทึกไว้ (ยังปิดอยู่)'
    flash(f'บันทึกการตั้งค่า Gmail SMTP เรียบร้อยแล้ว — {status_lbl} (App Password เข้ารหัส Fernet)', 'success')
    return _admin_redirect('gmail')


@bp.route('/gmail-toggle', methods=['POST'])
@admin_required
def toggle_gmail_enabled():
    currently_on = str(get_platform_setting('smtp_enabled', '0')).strip().lower() in ('1', 'true', 'yes', 'on')
    target_on = not currently_on
    email = (get_platform_setting('smtp_email', '') or '').strip()
    pw = get_platform_setting('smtp_app_password', '') or ''
    if target_on and (not email or '@' not in email or not pw):
        flash('ยังเปิดใช้งานไม่ได้ — กรุณาตั้งค่าอีเมล Gmail และ App Password 16 หลักก่อน', 'warning')
        return _admin_redirect('gmail')
    set_platform_setting('smtp_enabled', '1' if target_on else '0', is_secret=False)
    log_audit_event(current_user.id, 'ADMIN_GMAIL_TOGGLE', f'enabled={"1" if target_on else "0"}', request.remote_addr or '')
    flash('เปิดใช้งานการยืนยันอีเมลสมาชิกแล้ว' if target_on else 'ปิดการบังคับยืนยันอีเมลชั่วคราวแล้ว', 'success')
    return _admin_redirect('gmail')


@bp.route('/gmail-clear', methods=['POST'])
@admin_required
def clear_gmail_config():
    set_platform_setting('smtp_app_password', '', is_secret=True, commit=False)
    set_platform_setting('smtp_enabled', '0', is_secret=False, commit=False)
    set_platform_setting('smtp_last_test_ok', '', is_secret=False, commit=False)
    set_platform_setting('smtp_last_test_msg', '', is_secret=False, commit=True)
    log_audit_event(current_user.id, 'ADMIN_GMAIL_CLEAR', 'cleared smtp_app_password and disabled smtp', request.remote_addr or '')
    flash('ล้าง Google App Password และปิดการยืนยันอีเมลเรียบร้อยแล้ว', 'info')
    return _admin_redirect('gmail')


@bp.route('/gmail-verify-approved', methods=['POST'])
@admin_required
def mark_approved_emails_verified():
    from datetime import datetime
    now = datetime.utcnow()
    rows = User.query.filter(
        User.is_admin.is_(False),
        User.approval_status == 'APPROVED',
        User.email_verified.is_(False),
    ).all()
    for u in rows:
        u.email_verified = True
        u.email_verified_at = now
        u.email_otp_hash = ''
        u.email_otp_expires_at = None
    db.session.commit()
    log_audit_event(current_user.id, 'ADMIN_VERIFY_APPROVED_EMAILS', f'count={len(rows)}', request.remote_addr or '')
    flash(f'ยืนยันอีเมลให้สมาชิกเดิมที่อนุมัติแล้วจำนวน {len(rows)} บัญชีเรียบร้อยแล้ว', 'success')
    return _admin_redirect('gmail')


@bp.route('/gmail-test', methods=['POST'])
@admin_required
def test_gmail_config():
    from datetime import datetime, timedelta
    to_email = (request.form.get('test_email') or '').strip().lower()
    if not to_email:
        to_email = (get_platform_setting('smtp_email', '') or getattr(current_user, 'email', '') or '').strip().lower()
    if not to_email or '@' not in to_email:
        flash('กรุณาระบุอีเมลปลายทางสำหรับทดสอบ', 'warning')
        return _admin_redirect('gmail')
    stamp = (datetime.utcnow() + timedelta(hours=7)).strftime('%d %b %Y %H:%M')
    try:
        from app.mailer import _render_email_shell, send_gmail_html
        test_html = _render_email_shell(
            accent_color='linear-gradient(90deg,#1F5FA8,#10B981)',
            badge_bg='#DCFCE7',
            badge_text_color='#166534',
            badge_label='เชื่อมต่อสำเร็จ ✓',
            title='ทดสอบการเชื่อมต่อ Gmail SMTP',
            body_html='<p style="margin:0;font-size:14px;line-height:1.65;color:#475569;">การเชื่อมต่อ Gmail SMTP สำหรับส่งรหัสยืนยันอีเมล แจ้งอนุมัติสมาชิก แจ้งสิทธิ์ Android และรีเซ็ตรหัสผ่านพร้อมใช้งานแล้ว</p>',
            footer_note='ส่งจากการทดสอบในหน้าแอดมิน saving.nutthawut.dev/admin#gmail',
        )
        res = send_gmail_html(
            to_email,
            'Stupid Bot — ทดสอบการเชื่อมต่อ Gmail SMTP สำเร็จ',
            test_html,
            text_body='Stupid Bot — การเชื่อมต่อ Gmail SMTP พร้อมใช้งานแล้ว',
        )
        set_platform_setting('smtp_last_test_at', stamp, is_secret=False)
        set_platform_setting('smtp_last_test_to', to_email, is_secret=False)
        if res.get('ok'):
            set_platform_setting('smtp_last_test_ok', '1', is_secret=False)
            set_platform_setting('smtp_last_test_msg', 'ส่งอีเมลทดสอบสำเร็จ', is_secret=False)
            flash(f'ส่งอีเมลทดสอบไปยัง {to_email} เรียบร้อยแล้ว', 'success')
        else:
            err = str(res.get('error', 'Unknown error'))[:180]
            set_platform_setting('smtp_last_test_ok', '0', is_secret=False)
            set_platform_setting('smtp_last_test_msg', err, is_secret=False)
            flash(f'ส่งอีเมลไม่สำเร็จ: {err}', 'danger')
    except Exception as exc:
        err = str(exc)[:180]
        set_platform_setting('smtp_last_test_at', stamp, is_secret=False)
        set_platform_setting('smtp_last_test_to', to_email, is_secret=False)
        set_platform_setting('smtp_last_test_ok', '0', is_secret=False)
        set_platform_setting('smtp_last_test_msg', err, is_secret=False)
        flash(f'ส่งอีเมลไม่สำเร็จ: {err}', 'danger')
    return _admin_redirect('gmail')


def _render_sample_email(kind: str) -> tuple:
    from app.mailer import (
        build_android_tester_email,
        build_approval_status_email,
        build_password_reset_email,
        build_verification_email,
    )
    k = str(kind or 'approved').strip().lower()
    if k == 'verify':
        return build_verification_email('คิว (ตัวอย่าง)', '482913', 'https://saving.nutthawut.dev/verify-email/sample-token')
    if k == 'rejected':
        return build_approval_status_email('คิว (ตัวอย่าง)', 'demo_user', False, note='กรุณาใช้อีเมลที่ติดต่อได้จริงแล้วสมัครใหม่อีกครั้ง')
    if k == 'tester_new':
        return build_android_tester_email('demo@gmail.com', 'NEW', display_name='คิว (ตัวอย่าง)')
    if k == 'tester_invited':
        return build_android_tester_email('demo@gmail.com', 'INVITED', display_name='คิว (ตัวอย่าง)', admin_note='เพิ่มสิทธิ์เข้า Closed Testing - Alpha เรียบร้อยครับ')
    if k == 'tester_joined':
        return build_android_tester_email('demo@gmail.com', 'JOINED', display_name='คิว (ตัวอย่าง)')
    if k == 'reset':
        return build_password_reset_email('คิว (ตัวอย่าง)', 'demo_user', 'https://saving.nutthawut.dev/reset-password/sample-token')
    return build_approval_status_email('คิว (ตัวอย่าง)', 'demo_user', True)


@bp.route('/gmail-preview/<kind>')
@admin_required
def preview_gmail_template(kind):
    from flask import Response
    _, html_body, _ = _render_sample_email(kind)
    return Response(html_body, mimetype='text/html; charset=utf-8')


@bp.route('/gmail-send-preview', methods=['POST'])
@admin_required
def send_gmail_preview_pack():
    from app.mailer import is_gmail_configured, send_gmail_html
    if not is_gmail_configured():
        flash('กรุณาเปิดใช้งาน Gmail SMTP ก่อนส่งตัวอย่างอีเมล', 'warning')
        return _admin_redirect('gmail')
    to_email = (request.form.get('preview_email') or get_platform_setting('smtp_email', '') or getattr(current_user, 'email', '') or '').strip().lower()
    if not to_email or '@' not in to_email:
        flash('กรุณาระบุอีเมลปลายทางสำหรับรับตัวอย่าง', 'warning')
        return _admin_redirect('gmail')
    ok_cnt = 0
    for kind in ('approved', 'tester_invited'):
        subj, html_body, text_body = _render_sample_email(kind)
        res = send_gmail_html(to_email, f'[ตัวอย่าง] {subj}', html_body, text_body=text_body)
        if res.get('ok'):
            ok_cnt += 1
    if ok_cnt == 2:
        flash(f'ส่งอีเมลตัวอย่างทั้ง 2 แบบ (อนุมัติสมาชิก + แจ้งสิทธิ์ Android) ไปยัง {to_email} แล้ว', 'success')
    elif ok_cnt > 0:
        flash(f'ส่งตัวอย่างสำเร็จบางส่วน ({ok_cnt}/2) ไปยัง {to_email}', 'warning')
    else:
        flash('ส่งอีเมลตัวอย่างไม่สำเร็จ กรุณาตรวจสอบการตั้งค่า Gmail SMTP', 'danger')
    return _admin_redirect('gmail')


@bp.route('/reports/<int:report_id>/resolve', methods=['POST'])
@admin_required
def resolve_report(report_id):
    report = ContentReport.query.get_or_404(report_id)
    action = (request.form.get('action') or 'dismiss').strip().lower()
    if action == 'delete_post':
        if (report.target_type or '').strip().upper() == 'POST' and report.target_id:
            post = SocialPost.query.get(report.target_id)
            if post:
                db.session.delete(post)
        report.status = 'RESOLVED'
        db.session.commit()
        flash(f'ลบโพสต์และปิดรายงาน #{report.id} เรียบร้อยแล้ว', 'success')
    else:
        report.status = 'DISMISSED'
        db.session.commit()
        flash(f'ยกฟ้องรายงาน #{report.id} เรียบร้อยแล้ว', 'info')
    return redirect(url_for('admin.index'))


@bp.route('/users/<int:user_id>/credits', methods=['POST'])
@admin_required
def adjust_user_credits(user_id):
    User.query.get_or_404(user_id)
    flash('ระบบเครดิตถูกยกเลิกแล้ว สมาชิกใช้งานได้ฟรีทุกฟีเจอร์', 'info')
    return redirect(url_for('admin.index'))


def _admin_redirect(tab='users'):
    safe_tab = re.sub(r'[^a-z0-9_-]', '', str(tab or 'users').strip().lower()) or 'users'
    return redirect(url_for('admin.index') + f'#{safe_tab}')


def _pause_user_bots(user_id):
    TradeSettings.query.filter_by(user_id=user_id, is_active=True).update({'is_active': False})


def _notify_approval(user, approved):
    email = (getattr(user, 'email', '') or '').strip()
    if not email:
        return False
    try:
        from app.mailer import is_gmail_configured, send_approval_status_email
        if not is_gmail_configured():
            return False
        res = send_approval_status_email(user, approved, note=(getattr(user, 'approval_note', '') or '').strip())
        return bool(res.get('ok'))
    except Exception:
        return False


def _approve_user(user, admin_id):
    from datetime import datetime
    user.approval_status = 'APPROVED'
    user.approval_note = ''
    user.approved_at = datetime.utcnow()
    user.approved_by_id = admin_id
    user.is_active_account = True


def _send_approval_in_app_notify(user_id):
    try:
        from app.notify import notify_user
        notify_user(user_id, 'APPROVAL', 'บัญชีของคุณได้รับการอนุมัติแล้ว — พร้อมใช้งานทุกฟีเจอร์!', target_url='/dashboard')
    except Exception:
        pass


@bp.route('/users/bulk-approve', methods=['POST'])
@admin_required
def bulk_approve_users():
    ids = request.form.getlist('user_ids')
    approved_users = []
    for raw in ids:
        try:
            uid = int(raw)
        except (TypeError, ValueError):
            continue
        user = db.session.get(User, uid)
        if user is None or user.is_admin:
            continue
        _approve_user(user, current_user.id)
        approved_users.append(user)
        log_audit_event(current_user.id, 'ADMIN_APPROVE', f'user={user.username}', request.remote_addr or '', commit=False)
    db.session.commit()
    for user in approved_users:
        _send_approval_in_app_notify(user.id)
    for user in approved_users[:20]:
        _notify_approval(user, True)
    flash(f'อนุมัติสมาชิกแล้ว {len(approved_users)} บัญชี', 'success' if approved_users else 'info')
    return _admin_redirect('approvals')


@bp.route('/users/<int:user_id>/update', methods=['POST'])
@admin_required
def update_user(user_id):
    user = User.query.get_or_404(user_id)
    action = (request.form.get('action') or '').strip()
    tab = (request.form.get('tab') or 'users').strip() or 'users'

    if action in ('set_plan', 'extend_days'):
        flash('ระบบนี้ใช้งานฟรีสำหรับสมาชิก ไม่มีแพ็กเกจหรือวันหมดอายุ', 'info')
        return _admin_redirect(tab)

    elif action == 'approve':
        if user.is_admin:
            flash('บัญชีแอดมินใช้งานได้อยู่แล้ว', 'info')
            return _admin_redirect(tab)
        _approve_user(user, current_user.id)
        db.session.commit()
        _send_approval_in_app_notify(user.id)
        log_audit_event(current_user.id, 'ADMIN_APPROVE', f'user={user.username}', request.remote_addr or '')
        _notify_approval(user, True)
        flash(f'อนุมัติ {user.username} แล้ว สมาชิกเข้าใช้งานได้ทันที', 'success')
        return _admin_redirect('approvals' if tab == 'approvals' else tab)

    elif action == 'reject':
        if user.id == current_user.id or user.is_admin:
            flash('ไม่สามารถปฏิเสธบัญชีนี้ได้', 'warning')
            return _admin_redirect(tab)
        user.approval_status = 'REJECTED'
        user.approval_note = (request.form.get('approval_note') or '').strip()[:255]
        user.approved_at = None
        user.approved_by_id = current_user.id
        _pause_user_bots(user.id)
        user.session_version = int(getattr(user, 'session_version', 1) or 1) + 1
        db.session.commit()
        log_audit_event(current_user.id, 'ADMIN_REJECT', f'user={user.username}', request.remote_addr or '')
        _notify_approval(user, False)
        flash(f'ปฏิเสธ {user.username} แล้ว', 'success')
        return _admin_redirect('approvals' if tab == 'approvals' else tab)

    elif action == 'toggle_active':
        if user.id == current_user.id:
            flash('ไม่สามารถระงับบัญชีตัวเองได้', 'warning')
            return _admin_redirect(tab)
        currently_active = True if user.is_active_account is None else bool(user.is_active_account)
        if currently_active and get_user_role(user) == ROLE_ADMIN and count_active_admins() <= 1:
            flash('ไม่สามารถระงับผู้ดูแลระบบคนสุดท้ายของระบบได้', 'warning')
            return _admin_redirect(tab)
        user.is_active_account = not currently_active
        if not user.is_active_account:
            _pause_user_bots(user.id)
            user.session_version = int(getattr(user, 'session_version', 1) or 1) + 1
        db.session.commit()
        log_audit_event(current_user.id, 'ADMIN_TOGGLE_ACTIVE', f'user={user.username} active={user.is_active_account}', request.remote_addr or '')
        state = 'เปิดใช้งาน' if user.is_active_account else 'ระงับบัญชี'
        flash(f'{state} {user.username} แล้ว', 'success')

    elif action in ('set_role', 'toggle_admin'):
        if user.id == current_user.id:
            flash('ไม่สามารถเปลี่ยนสิทธิ์ Role ของตัวเองได้', 'warning')
            return _admin_redirect(tab)
        cur_role = get_user_role(user)
        if action == 'set_role':
            target_role = (request.form.get('role') or '').strip().upper()
            if target_role not in VALID_ROLES:
                flash('Role ไม่ถูกต้อง (รองรับเฉพาะ USER และ ADMIN)', 'warning')
                return _admin_redirect(tab)
        else:
            target_role = ROLE_USER if cur_role == ROLE_ADMIN else ROLE_ADMIN
        if cur_role == ROLE_ADMIN and target_role == ROLE_USER and count_active_admins() <= 1:
            flash('ไม่สามารถลดสิทธิ์ผู้ดูแลระบบคนสุดท้ายของระบบได้', 'warning')
            return _admin_redirect(tab)
        set_user_role(user, target_role)
        if target_role == ROLE_ADMIN:
            _approve_user(user, current_user.id)
        else:
            user.session_version = int(getattr(user, 'session_version', 1) or 1) + 1
        db.session.commit()
        if target_role == ROLE_ADMIN:
            _send_approval_in_app_notify(user.id)
        log_audit_event(
            current_user.id,
            'ADMIN_SET_ROLE',
            f'user={user.username} {cur_role}->{target_role}',
            request.remote_addr or '',
        )
        try:
            from app.notify import notify_user
            notify_user(
                user.id,
                'SYSTEM',
                f'สิทธิ์บัญชีของคุณถูกปรับเป็น {ROLE_LABELS[target_role]}',
                target_url='/settings',
            )
        except Exception:
            pass
        flash(f'เปลี่ยนสิทธิ์ {user.username} เป็น {ROLE_LABELS[target_role]} แล้ว', 'success')

    elif action == 'reset_paper':
        try:
            from app.trading import reset_paper_wallet
            reset_paper_wallet(user, 100000.0)
        except Exception:
            user.paper_thb = 100000.0
            user.paper_holdings_json = '{}'
            db.session.commit()
        flash(f'รีเซ็ตพอร์ตจำลอง ฿100,000 ของ {user.username} แล้ว', 'success')

    elif action == 'pause_bots':
        _pause_user_bots(user.id)
        db.session.commit()
        log_audit_event(current_user.id, 'ADMIN_PAUSE_BOTS', f'user={user.username}', request.remote_addr or '')
        flash(f'หยุดบอททั้งหมดของ {user.username} แล้ว', 'success')

    elif action == 'force_logout':
        if user.id == current_user.id:
            flash('ไม่สามารถบังคับออกจากระบบของตัวเองจากหน้านี้ได้', 'warning')
            return _admin_redirect(tab)
        user.session_version = int(getattr(user, 'session_version', 1) or 1) + 1
        db.session.commit()
        log_audit_event(current_user.id, 'ADMIN_FORCE_LOGOUT', f'user={user.username}', request.remote_addr or '')
        flash(f'บังคับให้ {user.username} เข้าสู่ระบบใหม่แล้ว', 'success')

    elif action == 'verify_email':
        from datetime import datetime
        user.email_verified = True
        user.email_verified_at = datetime.utcnow()
        user.email_otp_hash = ''
        user.email_otp_expires_at = None
        db.session.commit()
        log_audit_event(current_user.id, 'ADMIN_VERIFY_EMAIL', f'user={user.username}', request.remote_addr or '')
        try:
            from app.notify import notify_user
            notify_user(user.id, 'SYSTEM', 'อีเมลของคุณได้รับการยืนยันเรียบร้อยแล้ว', target_url='/settings')
        except Exception:
            pass
        flash(f'ยืนยันอีเมลของ {user.username} แล้ว', 'success')

    return _admin_redirect(tab)


@bp.route('/payments/<int:order_id>/<decision>', methods=['POST'])
@admin_required
def manage_payment(order_id, decision):
    PaymentOrder.query.get_or_404(order_id)
    flash('ระบบชำระเงินถูกยกเลิกแล้ว ประวัติเดิมดูได้อย่างเดียว', 'info')
    return redirect(url_for('admin.index'))


@bp.route('/messages/<int:msg_id>/<new_status>', methods=['POST'])
@admin_required
def update_message(msg_id, new_status):
    msg = ContactMessage.query.get_or_404(msg_id)
    status_up = (new_status or '').upper()
    if status_up in ('READ', 'REPLIED', 'NEW'):
        msg.status = status_up
        db.session.commit()
        flash(f'อัปเดตสถานะข้อความ #{msg.id} เป็น {status_up} แล้ว', 'success')
    return redirect(url_for('admin.index'))


@bp.route('/settings', methods=['POST'])
@admin_required
def update_platform_settings():
    groq_key = (request.form.get('groq_api_key') or '').strip()
    announcement = (request.form.get('system_announcement') or '').strip()

    if groq_key:
        set_platform_setting('groq_api_key', groq_key, is_secret=True, commit=False)
    set_platform_setting('system_announcement', announcement, is_secret=False, commit=True)
    log_audit_event(current_user.id, 'ADMIN_PLATFORM_SETTINGS', f'groq_updated={int(bool(groq_key))}', request.remote_addr or '')

    flash('บันทึกการตั้งค่าระบบ (Platform Settings) เรียบร้อยแล้ว', 'success')
    return redirect(url_for('admin.index'))


@bp.route('/playstore/config', methods=['POST'])
@admin_required
def update_playstore_config():
    from app.playstore_api import save_playstore_config
    pkg = (request.form.get('package_name') or 'com.quehome.bitkubbot').strip()
    track = (request.form.get('default_track') or 'internal').strip().lower()
    sa_json = (request.form.get('service_account_json') or '').strip()
    ver_name = (request.form.get('latest_version_name') or '1.0.0').strip()
    try:
        ver_code = int(request.form.get('latest_version_code', 1))
    except (ValueError, TypeError):
        ver_code = 1
    try:
        min_code = int(request.form.get('min_version_code', 1))
    except (ValueError, TypeError):
        min_code = 1
    notes = (request.form.get('release_notes') or '').strip()

    ok, msg = save_playstore_config(
        package_name=pkg,
        default_track=track,
        service_account_json=sa_json if sa_json else '__KEEP__',
        latest_version_name=ver_name,
        latest_version_code=ver_code,
        min_version_code=min_code,
        release_notes=notes,
    )
    if ok:
        log_audit_event(current_user.id, 'ADMIN_PLAYSTORE_CONFIG', f'pkg={pkg} track={track} ver={ver_name}({ver_code})', request.remote_addr or '')
    flash(msg, 'success' if ok else 'danger')
    return redirect(url_for('admin.index') + '#playstore')


@bp.route('/playstore/test', methods=['POST'])
@admin_required
def test_playstore_api():
    from app.playstore_api import test_playstore_connection
    res = test_playstore_connection()
    if res.get('ok'):
        tracks_str = ', '.join(f"{t['track']}({len(t.get('versionCodes', []))} builds)" for t in (res.get('tracks') or []))
        flash(f"เชื่อมต่อ Google Play Developer API สำเร็จ ({res['package_name']}) • Tracks: {tracks_str or 'พร้อมใช้งาน'}", 'success')
    else:
        flash(f"เชื่อมต่อ Google Play API ไม่สำเร็จ: {res.get('error')}", 'danger')
    return redirect(url_for('admin.index') + '#playstore')


@bp.route('/playstore/sync-listing', methods=['POST'])
@admin_required
def playstore_sync_listing():
    import os as _os
    from app.playstore_api import sync_store_listing_and_graphics
    project_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    res = sync_store_listing_and_graphics(project_root=project_root, lang='th')
    if res.get('ok'):
        cnt = len(res.get('uploaded_images') or [])
        flash(f"ซิงก์ข้อมูลร้านค้าและอัปโหลดภาพขึ้น Google Play สำเร็จ ({cnt} ภาพ)!", 'success')
    else:
        flash(f"ซิงก์ข้อมูลร้านค้าไม่สำเร็จ: {res.get('error')}", 'danger')
    return redirect(url_for('admin.index') + '#playstore')


@bp.route('/playstore/upload-aab', methods=['POST'])
@admin_required
def playstore_upload_aab():
    import os as _os
    from app.playstore_api import upload_aab_release
    track = (request.form.get('track') or 'internal').strip().lower()
    release_name = (request.form.get('release_name') or '1.0.0').strip()[:32]
    release_notes = (request.form.get('release_notes') or '').strip()
    status = (request.form.get('release_status') or 'draft').strip()

    aab_bytes = b''
    up_file = request.files.get('aab_file')
    if up_file and up_file.filename:
        if not up_file.filename.lower().endswith('.aab'):
            flash('กรุณาอัปโหลดไฟล์นามสกุล .aab เท่านั้น', 'danger')
            return redirect(url_for('admin.index') + '#playstore')
        max_aab_bytes = 25 * 1024 * 1024
        aab_bytes = up_file.read(max_aab_bytes + 1)
        if len(aab_bytes) > max_aab_bytes:
            flash('ไฟล์ .aab ต้องมีขนาดไม่เกิน 25 MB', 'danger')
            return redirect(url_for('admin.index') + '#playstore')
    else:
        project_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
        local_aab = _os.path.join(project_root, 'mobile', 'dist', 'bitkub-bot-release.aab')
        if _os.path.exists(local_aab):
            with open(local_aab, 'rb') as f:
                aab_bytes = f.read()

    if not aab_bytes:
        flash('ไม่พบไฟล์ .aab กรุณาเลือกไฟล์ .aab หรือคอมไพล์ใน mobile/dist/bitkub-bot-release.aab ก่อน', 'danger')
        return redirect(url_for('admin.index') + '#playstore')

    res = upload_aab_release(
        aab_bytes=aab_bytes,
        track=track,
        release_name=release_name,
        release_notes_th=release_notes,
        status=status,
    )
    if res.get('ok'):
        flash(f"อัปโหลด .aab (versionCode {res.get('version_code')}) ขึ้นแทร็ก {res.get('track')} สำเร็จ ({res.get('status')})!", 'success')
    else:
        flash(f"อัปโหลด .aab ไม่สำเร็จ: {res.get('error')}", 'danger')
    return redirect(url_for('admin.index') + '#playstore')


def _tester_redirect():
    return redirect(url_for('admin.index') + '#testers')


def _apply_tester_status(row, status, admin_note=None):
    status = str(status or '').strip().upper()
    if status not in TESTER_STATUSES:
        return False
    row.status = status
    row.processed_at = datetime.utcnow()
    row.processed_by_id = current_user.id
    row.updated_at = datetime.utcnow()
    if admin_note is not None:
        row.admin_note = str(admin_note or '').strip()[:240]
    return True


@bp.route('/testers/<int:tester_id>/status', methods=['POST'])
@admin_required
def update_tester_status(tester_id):
    row = AndroidTesterSignup.query.get_or_404(tester_id)
    prev_status = (row.status or 'NEW').upper()
    status = request.form.get('status')
    admin_note = request.form.get('admin_note')
    send_mail = str(request.form.get('send_email', '1')).strip().lower() not in ('0', 'false', 'off', 'no')
    if not _apply_tester_status(row, status, admin_note=admin_note if admin_note is not None else row.admin_note):
        flash('สถานะผู้ทดสอบไม่ถูกต้อง', 'danger')
        return _tester_redirect()
    db.session.commit()
    mailed = False
    if send_mail and (row.status != prev_status or row.status in ('ADDED', 'INVITED', 'JOINED', 'REJECTED')):
        try:
            from app.mailer import is_gmail_configured, send_android_tester_status_email
            if is_gmail_configured():
                mailed = bool(send_android_tester_status_email(row).get('ok'))
        except Exception:
            mailed = False
    log_audit_event(
        current_user.id,
        'ANDROID_TESTER_STATUS',
        f'id={row.id} email={row.email} status={row.status} mailed={int(mailed)}',
        request.remote_addr or '',
    )
    suffix = ' และส่งอีเมลแจ้งสถานะไปยัง Gmail แล้ว' if mailed else ''
    flash(f'อัปเดต {row.email} เป็น {row.status}{suffix}', 'success')
    return _tester_redirect()


@bp.route('/testers/<int:tester_id>/notify', methods=['POST'])
@admin_required
def notify_tester_email(tester_id):
    row = AndroidTesterSignup.query.get_or_404(tester_id)
    from app.mailer import is_gmail_configured, send_android_tester_status_email
    if not is_gmail_configured():
        flash('กรุณาเปิดใช้งาน Gmail SMTP ก่อนส่งอีเมลแจ้งสิทธิ์', 'warning')
        return _tester_redirect()
    res = send_android_tester_status_email(row)
    if res.get('ok'):
        log_audit_event(current_user.id, 'ANDROID_TESTER_NOTIFY', f'id={row.id} email={row.email} status={row.status}', request.remote_addr or '')
        flash(f'ส่งอีเมลแจ้งสถานะ ({row.status}) ไปยัง {row.email} เรียบร้อยแล้ว', 'success')
    else:
        flash(f"ส่งอีเมลไม่สำเร็จ: {res.get('error', 'SMTP error')}", 'danger')
    return _tester_redirect()


@bp.route('/testers/bulk', methods=['POST'])
@admin_required
def bulk_update_testers():
    status = str(request.form.get('status') or '').strip().upper()
    ids = []
    for raw in request.form.getlist('tester_ids'):
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    if status not in TESTER_STATUSES or not ids:
        flash('เลือกผู้ทดสอบและสถานะก่อนทำรายการ', 'warning')
        return _tester_redirect()
    rows = AndroidTesterSignup.query.filter(AndroidTesterSignup.id.in_(ids)).all()
    for row in rows:
        _apply_tester_status(row, status)
    db.session.commit()
    mailed_cnt = 0
    if status in ('ADDED', 'INVITED', 'JOINED', 'REJECTED'):
        try:
            from app.mailer import is_gmail_configured, send_android_tester_status_email
            if is_gmail_configured():
                for row in rows[:20]:
                    if send_android_tester_status_email(row).get('ok'):
                        mailed_cnt += 1
        except Exception:
            pass
    log_audit_event(current_user.id, 'ANDROID_TESTER_BULK', f'status={status} count={len(rows)} mailed={mailed_cnt}', request.remote_addr or '')
    suffix = f' (ส่งอีเมลแจ้งแล้ว {mailed_cnt} คน)' if mailed_cnt else ''
    flash(f'อัปเดตผู้ทดสอบ {len(rows)} รายการเป็น {status} แล้ว{suffix}', 'success')
    return _tester_redirect()


@bp.route('/testers/<int:tester_id>/delete', methods=['POST'])
@admin_required
def delete_tester(tester_id):
    row = AndroidTesterSignup.query.get_or_404(tester_id)
    email = row.email
    db.session.delete(row)
    db.session.commit()
    log_audit_event(current_user.id, 'ANDROID_TESTER_DELETE', f'email={email}', request.remote_addr or '')
    flash(f'ลบรายชื่อ {email} แล้ว', 'success')
    return _tester_redirect()


@bp.route('/testers/export.csv')
@admin_required
def export_testers_csv():
    status = str(request.args.get('status') or '').strip().upper()
    query = AndroidTesterSignup.query.order_by(AndroidTesterSignup.created_at.desc())
    if status in TESTER_STATUSES:
        query = query.filter_by(status=status)
    rows = query.all()
    buf = StringIO()
    buf.write('\ufeff')
    writer = csv.writer(buf)
    writer.writerow(['email', 'display_name', 'note', 'status', 'is_google_email', 'matched_user_id', 'admin_note', 'created_at', 'updated_at'])
    def _csv_safe(val):
        s = '' if val is None else str(val)
        if s and s[0] in ('=', '+', '-', '@', '\t', '\r'):
            return "'" + s
        return s

    for row in rows:
        writer.writerow([
            _csv_safe(row.email),
            _csv_safe(row.display_name or ''),
            _csv_safe(row.note or ''),
            _csv_safe(row.status or ''),
            '1' if row.is_google_email else '0',
            row.matched_user_id or '',
            _csv_safe(row.admin_note or ''),
            row.created_at.isoformat() if row.created_at else '',
            row.updated_at.isoformat() if row.updated_at else '',
        ])
    filename = 'android-testers.csv' if not status else f'android-testers-{status.lower()}.csv'
    return Response(
        buf.getvalue(),
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )
