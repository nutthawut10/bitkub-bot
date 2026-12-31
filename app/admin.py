from functools import wraps

from flask import Blueprint, render_template, request, redirect, url_for, flash, abort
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
    get_platform_setting,
    set_platform_setting,
    log_audit_event,
)

bp = Blueprint('admin', __name__, url_prefix='/admin')


def admin_required(fn):
    @wraps(fn)
    @login_required
    def wrapper(*args, **kwargs):
        if not getattr(current_user, 'is_admin', False):
            abort(403)
        return fn(*args, **kwargs)
    return wrapper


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
        'open_reports': sum(1 for r in ContentReport.query.filter_by(status='OPEN').all()),
    }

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
    gmail_cfg = {
        'smtp_email': get_platform_setting('smtp_email', ''),
        'has_smtp_password': bool(raw_smtp_pw),
        'masked_smtp_password': f"••••••••{raw_smtp_pw[-4:]}" if len(raw_smtp_pw) >= 4 else ('••••••••' if raw_smtp_pw else ''),
        'smtp_from_name': get_platform_setting('smtp_from_name', 'Bitkub Bot') or 'Bitkub Bot',
        'smtp_enabled': str(get_platform_setting('smtp_enabled', '0')).strip().lower() in ('1', 'true', 'yes', 'on'),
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
    )


@bp.route('/gmail-config', methods=['POST'])
@admin_required
def update_gmail_config():
    smtp_email = (request.form.get('smtp_email') or '').strip().lower()
    smtp_app_password = (request.form.get('smtp_app_password') or '').strip().replace(' ', '')
    smtp_from_name = (request.form.get('smtp_from_name') or 'Bitkub Bot').strip()[:80] or 'Bitkub Bot'
    smtp_enabled = '1' if str(request.form.get('smtp_enabled') or '').strip().lower() in ('1', 'true', 'on', 'yes') else '0'

    set_platform_setting('smtp_email', smtp_email, is_secret=False)
    if smtp_app_password:
        set_platform_setting('smtp_app_password', smtp_app_password, is_secret=True)
    set_platform_setting('smtp_from_name', smtp_from_name, is_secret=False)
    set_platform_setting('smtp_enabled', smtp_enabled, is_secret=False)
    flash('บันทึกการตั้งค่า Gmail SMTP เรียบร้อยแล้ว (App Password เข้ารหัส Fernet)', 'success')
    return redirect(url_for('admin.index'))


@bp.route('/gmail-test', methods=['POST'])
@admin_required
def test_gmail_config():
    to_email = (request.form.get('test_email') or '').strip().lower()
    if not to_email:
        to_email = (get_platform_setting('smtp_email', '') or getattr(current_user, 'email', '') or '').strip().lower()
    if not to_email or '@' not in to_email:
        flash('กรุณาระบุอีเมลปลายทางสำหรับทดสอบ', 'warning')
        return redirect(url_for('admin.index'))
    try:
        from app.mailer import send_gmail_html
        res = send_gmail_html(
            to_email,
            'Bitkub Bot — ทดสอบการเชื่อมต่อ Gmail SMTP สำเร็จ',
            '<div style="font-family:sans-serif;padding:24px;background:#F7F8FA;"><div style="max-width:480px;margin:0 auto;background:#FFFFFF;border:1px solid #E2E8F0;border-radius:12px;padding:24px;"><h2 style="margin:0 0 8px;color:#0F172A;">Bitkub Bot</h2><p style="color:#526071;margin:0;">การเชื่อมต่อ Gmail SMTP สำหรับส่งรหัสยืนยันอีเมลและรีเซ็ตรหัสผ่านพร้อมใช้งานแล้ว</p></div></div>',
            text_body='Bitkub Bot — การเชื่อมต่อ Gmail SMTP พร้อมใช้งานแล้ว',
        )
        if res.get('ok'):
            flash(f'ส่งอีเมลทดสอบไปยัง {to_email} เรียบร้อยแล้ว', 'success')
        else:
            flash(f"ส่งอีเมลไม่สำเร็จ: {res.get('error', 'Unknown error')}", 'danger')
    except Exception as exc:
        flash(f'ส่งอีเมลไม่สำเร็จ: {str(exc)}', 'danger')
    return redirect(url_for('admin.index'))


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
    return redirect(url_for('admin.index') + f'#{tab}')


def _pause_user_bots(user_id):
    TradeSettings.query.filter_by(user_id=user_id, is_active=True).update({'is_active': False})


def _notify_approval(user, approved):
    email = (getattr(user, 'email', '') or '').strip()
    if not email:
        return
    try:
        from app.mailer import is_gmail_configured, send_gmail_html
        if not is_gmail_configured():
            return
        if approved:
            subject = 'Bitkub Bot — บัญชีของคุณได้รับอนุมัติแล้ว'
            body = f'<p>บัญชี <strong>{user.username}</strong> ได้รับอนุมัติแล้ว เข้าสู่ระบบเพื่อเริ่มใช้งานได้ทันที</p>'
            text = f'บัญชี {user.username} ได้รับอนุมัติแล้ว'
        else:
            note = (user.approval_note or '').strip()
            subject = 'Bitkub Bot — บัญชียังไม่ได้รับอนุมัติ'
            body = f'<p>บัญชี <strong>{user.username}</strong> ยังไม่ได้รับอนุมัติ</p>' + (f'<p>{note}</p>' if note else '')
            text = f'บัญชี {user.username} ยังไม่ได้รับอนุมัติ'
        send_gmail_html(email, subject, body, text_body=text)
    except Exception:
        pass


def _approve_user(user, admin_id):
    from datetime import datetime
    user.approval_status = 'APPROVED'
    user.approval_note = ''
    user.approved_at = datetime.utcnow()
    user.approved_by_id = admin_id
    user.is_active_account = True


@bp.route('/users/bulk-approve', methods=['POST'])
@admin_required
def bulk_approve_users():
    ids = request.form.getlist('user_ids')
    approved = 0
    for raw in ids:
        try:
            uid = int(raw)
        except (TypeError, ValueError):
            continue
        user = db.session.get(User, uid)
        if user is None or user.is_admin:
            continue
        _approve_user(user, current_user.id)
        approved += 1
        log_audit_event(current_user.id, 'ADMIN_APPROVE', f'user={user.username}', request.remote_addr or '', commit=False)
        _notify_approval(user, True)
    db.session.commit()
    flash(f'อนุมัติสมาชิกแล้ว {approved} บัญชี', 'success' if approved else 'info')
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
        user.is_active_account = not bool(user.is_active_account)
        if not user.is_active_account:
            _pause_user_bots(user.id)
            user.session_version = int(getattr(user, 'session_version', 1) or 1) + 1
        db.session.commit()
        log_audit_event(current_user.id, 'ADMIN_TOGGLE_ACTIVE', f'user={user.username} active={user.is_active_account}', request.remote_addr or '')
        state = 'เปิดใช้งาน' if user.is_active_account else 'ระงับบัญชี'
        flash(f'{state} {user.username} แล้ว', 'success')

    elif action == 'toggle_admin':
        if user.id == current_user.id:
            flash('ไม่สามารถถอดสิทธิ์ Admin ของตัวเองได้', 'warning')
            return _admin_redirect(tab)
        user.is_admin = not bool(user.is_admin)
        if user.is_admin:
            _approve_user(user, current_user.id)
        db.session.commit()
        log_audit_event(current_user.id, 'ADMIN_TOGGLE_ADMIN', f'user={user.username} admin={user.is_admin}', request.remote_addr or '')
        flash(f'อัปเดตสิทธิ์ Admin ของ {user.username} แล้ว', 'success')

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
        set_platform_setting('groq_api_key', groq_key, is_secret=True)
    set_platform_setting('system_announcement', announcement, is_secret=False)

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
        aab_bytes = up_file.read()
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
