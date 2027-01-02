"""In-app notifications for bot activity and community events."""

from datetime import datetime

from app import db
from app.models import SocialNotification


def notify_user(user_id, notif_type, message, post_id=None, actor_id=None, target_url='', commit=True):
    """Create an in-app notification. Safe to call from trading loops."""
    if not user_id:
        return None
    try:
        row = SocialNotification(
            user_id=int(user_id),
            actor_id=int(actor_id) if actor_id else None,
            notif_type=str(notif_type or 'SYSTEM')[:24],
            post_id=post_id,
            message=str(message or '')[:240],
            target_url=str(target_url or '')[:180],
            is_read=False,
            created_at=datetime.utcnow(),
        )
        if commit:
            db.session.add(row)
            db.session.commit()
        else:
            with db.session.begin_nested():
                db.session.add(row)
                db.session.flush()
        return row
    except Exception:
        if commit:
            try:
                db.session.rollback()
            except Exception:
                pass
        return None


def notify_bot_trade(user_id, symbol, side, price, cost_thb, paper=False, label=''):
    mode = 'จำลอง' if paper else 'จริง'
    side_th = 'ซื้อ' if str(side).upper() == 'BUY' else 'ขาย'
    msg = f'บอท{mode} {side_th} {symbol} ฿{float(cost_thb or 0):,.2f} @ ฿{float(price or 0):,.2f}'
    if label:
        msg = f'{label}: {msg}'
    return notify_user(user_id, 'BOT_TRADE', msg, target_url='/bot')


def notify_bot_event(user_id, message, notif_type='BOT_EVENT'):
    return notify_user(user_id, notif_type, message, target_url='/bot')


def notify_admins(notif_type, message, target_url='/admin', actor_id=None):
    """Fan out an in-app + browser notification to every active ADMIN account."""
    try:
        from app.models import User
        admins = User.query.filter(
            (User.is_admin.is_(True)) | (User.role == 'ADMIN'),
            (User.is_active_account.is_(True)) | (User.is_active_account.is_(None)),
        ).all()
        if not admins:
            return []
        now = datetime.utcnow()
        created = []
        for adm in admins:
            if actor_id and int(adm.id) == int(actor_id):
                continue
            row = SocialNotification(
                user_id=int(adm.id),
                actor_id=int(actor_id) if actor_id else None,
                notif_type=str(notif_type or 'SYSTEM')[:24],
                post_id=None,
                message=str(message or '')[:240],
                target_url=str(target_url or '/admin')[:180],
                is_read=False,
                created_at=now,
            )
            db.session.add(row)
            created.append(row)
        if created:
            db.session.commit()
        return created
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass
        return []
