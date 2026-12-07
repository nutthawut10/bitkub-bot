from datetime import datetime, timedelta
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
    get_platform_setting,
    set_platform_setting,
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

    stats = {
        'total_users': len(users),
        'active_plans': sum(1 for u in users if getattr(u, 'has_active_plan', False)),
        'total_revenue_thb': sum(float(o.amount_thb or 0) for o in paid_orders),
        'active_bots': sum(1 for b in all_bots if b.is_active),
        'pending_payments': len(pending_orders),
        'unread_messages': len(unread_messages),
    }

    raw_groq = get_platform_setting('groq_api_key', '')
    masked_groq = (
        f"{raw_groq[:6]}••••••••{raw_groq[-4:]}"
        if len(raw_groq) > 10
        else ('••••••••' if raw_groq else '')
    )
    raw_wh = get_platform_setting('payment_webhook_secret', '')
    masked_wh = f"{raw_wh[:4]}••••{raw_wh[-4:]}" if len(raw_wh) > 8 else ('••••' if raw_wh else '')

    platform_cfg = {
        'has_groq_key': bool(raw_groq),
        'masked_groq_key': masked_groq,
        'promptpay_id': get_platform_setting('promptpay_id', '0812345678'),
        'has_webhook_secret': bool(raw_wh),
        'masked_webhook_secret': masked_wh,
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

    return render_template(
        'admin.html',
        stats=stats,
        users=users,
        user_map=user_map,
        bot_counts=bot_counts,
        orders=orders,
        messages=messages,
        reports=reports,
        report_posts=report_posts,
        platform_cfg=platform_cfg,
        gmail_cfg=gmail_cfg,
        playstore_cfg=playstore_cfg,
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
    user = User.query.get_or_404(user_id)
    try:
        amount = int(request.form.get('amount', 0))
    except (ValueError, TypeError):
        amount = 0
    reason = (request.form.get('reason') or '').strip()[:200]
    if amount == 0:
        flash('กรุณาระบุจำนวนเครดิตที่ไม่เป็น 0 (เช่น 100 หรือ -50)', 'warning')
        return redirect(url_for('admin.index'))
    amount = max(-100000, min(100000, amount))

    from app.entitlements import grant_credits
    from app.models import log_audit_event
    ok, bal_after = grant_credits(
        user.id,
        amount,
        'ADMIN_ADJUST',
        description=reason or f'Admin adjust by {current_user.username}',
        ref_id=f'admin:{current_user.id}',
    )
    if ok:
        try:
            log_audit_event(
                current_user.id,
                'ADMIN_CREDIT_ADJUST',
                f'target={user.username} delta={amount:+d} balance={bal_after} reason={reason}',
                request.remote_addr or '',
            )
        except Exception:
            pass
        flash(f'ปรับเครดิตของ {user.username} ({amount:+d} Cr) สำเร็จ คงเหลือ {bal_after:,} Cr', 'success')
    else:
        flash('ไม่สามารถปรับเครดิตได้', 'danger')
    return redirect(url_for('admin.index'))


@bp.route('/users/<int:user_id>/update', methods=['POST'])
@admin_required
def update_user(user_id):
    user = User.query.get_or_404(user_id)
    action = (request.form.get('action') or '').strip()

    if action == 'set_plan':
        plan = (request.form.get('plan') or 'TRIAL').strip().upper()
        if plan not in ('TRIAL', 'PRO_MONTHLY', 'LIFETIME', 'FREE'):
            flash('Invalid plan code.', 'danger')
            return redirect(url_for('admin.index'))
        user.plan = plan
        if plan == 'LIFETIME':
            user.plan_expires_at = None
        elif plan == 'PRO_MONTHLY':
            user.plan_expires_at = datetime.utcnow() + timedelta(days=30)
        elif plan == 'TRIAL':
            user.plan_expires_at = datetime.utcnow() + timedelta(days=60)
        else:
            user.plan_expires_at = datetime.utcnow()
        db.session.commit()
        flash(f'อัปเดตแพ็กเกจของ {user.username} เป็น {plan} แล้ว', 'success')

    elif action == 'extend_days':
        try:
            days = int(request.form.get('days', 30))
        except (ValueError, TypeError):
            days = 30
        days = max(1, min(days, 3650))
        base = user.plan_expires_at if (user.plan_expires_at and user.plan_expires_at > datetime.utcnow()) else datetime.utcnow()
        user.plan_expires_at = base + timedelta(days=days)
        if user.plan == 'FREE':
            user.plan = 'PRO_MONTHLY'
        db.session.commit()
        flash(f'ต่ออายุให้ {user.username} เพิ่ม +{days} วันแล้ว', 'success')

    elif action == 'toggle_active':
        if user.id == current_user.id:
            flash('ไม่สามารถระงับบัญชีตัวเองได้', 'warning')
            return redirect(url_for('admin.index'))
        user.is_active_account = not bool(user.is_active_account)
        db.session.commit()
        state = 'เปิดใช้งาน' if user.is_active_account else 'ระงับบัญชี'
        flash(f'{state} {user.username} แล้ว', 'success')

    elif action == 'toggle_admin':
        if user.id == current_user.id:
            flash('ไม่สามารถถอดสิทธิ์ Admin ของตัวเองได้', 'warning')
            return redirect(url_for('admin.index'))
        user.is_admin = not bool(user.is_admin)
        db.session.commit()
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

    return redirect(url_for('admin.index'))


@bp.route('/payments/<int:order_id>/<decision>', methods=['POST'])
@admin_required
def manage_payment(order_id, decision):
    order = PaymentOrder.query.get_or_404(order_id)
    if decision == 'approve':
        try:
            from app.payments import activate_order_payment
            activate_order_payment(order, raw_payload=f'admin_approved_by:{current_user.username}')
            flash(f'อนุมัติคำสั่งซื้อ {order.order_ref} และเปิดใช้งานแพ็กเกจแล้ว', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'ไม่สามารถอนุมัติได้: {e}', 'danger')
    elif decision == 'reject':
        order.status = 'FAILED'
        db.session.commit()
        flash(f'ปฏิเสธคำสั่งซื้อ {order.order_ref} แล้ว', 'warning')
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
    promptpay_id = (request.form.get('promptpay_id') or '').strip()
    webhook_secret = (request.form.get('payment_webhook_secret') or '').strip()
    announcement = (request.form.get('system_announcement') or '').strip()

    if groq_key:
        set_platform_setting('groq_api_key', groq_key, is_secret=True)
    if promptpay_id:
        set_platform_setting('promptpay_id', promptpay_id, is_secret=False)
    if webhook_secret:
        set_platform_setting('payment_webhook_secret', webhook_secret, is_secret=True)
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
