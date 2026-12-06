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
    )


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
