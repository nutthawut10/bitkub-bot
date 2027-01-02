"""
Social Trading Community & Facebook-Style Member Profile Blueprint.

Page Routes:
- GET  /community                                 : Social Trading Feed (public read-only for guests)
- GET  /profile                                   : Redirect to /u/<current_user.username>
- GET  /u/<username>                              : Facebook-style Member Profile (public read-only for guests)

AJAX JSON APIs:
- GET  /api/social/posts                          : Search + Filter + Cursor Pagination
- POST /api/social/posts                          : Create a post (with optional shared_strategy snapshot)
- POST /api/social/posts/<id>/edit                : Edit a post (owner or admin)
- POST /api/social/posts/<id>/delete              : Delete a post (owner or admin)
- POST /api/social/posts/<id>/react               : Toggle / switch multi-emotion reaction
- POST /api/social/posts/<id>/comment             : Add a comment to a post
- POST /api/social/comments/<id>/delete           : Delete a comment (commenter, post owner, or admin)
- POST /api/social/posts/<id>/bookmark            : Toggle bookmark on a post
- POST /api/social/follow/<target_user_id>        : Toggle follow / unfollow
- POST /api/social/block/<target_user_id>         : Toggle block / unblock user
- POST /api/social/report                         : Report abusive post / comment / user
- GET  /api/social/notifications                  : List recent notifications for current user
- POST /api/social/notifications/read             : Mark notifications as read
- GET  /api/social/users/<id>/connections         : Followers / Following modal list
- POST /api/profile/update                        : Update current user's profile
"""

from datetime import datetime, timedelta, timezone
import io
import json
import math
import os
import re
import secrets
from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from PIL import Image, ImageOps

Image.MAX_IMAGE_PIXELS = 25_000_000
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, selectinload

from app import db
from app.auth import check_rate_limit
from app.models import (
    ContentReport,
    PostBookmark,
    PostComment,
    PostReaction,
    BotReview,
    SocialNotification,
    SocialPost,
    TradeSettings,
    User,
    UserBlock,
    UserFollow,
)

bp = Blueprint('social', __name__)

VALID_EMOTIONS = ('LIKE', 'LOVE', 'BULLISH', 'FIRE', 'HAHA', 'INSIGHT')
EMOTION_META = {
    'LIKE': {'emoji': '👍', 'label_th': 'ถูกใจ', 'label_en': 'Like'},
    'LOVE': {'emoji': '❤️', 'label_th': 'รักเลย', 'label_en': 'Love'},
    'BULLISH': {'emoji': '🚀', 'label_th': 'ขาขึ้น', 'label_en': 'Bullish'},
    'FIRE': {'emoji': '🔥', 'label_th': 'เดือดมาก', 'label_en': 'Fire'},
    'HAHA': {'emoji': '😂', 'label_th': 'ฮา', 'label_en': 'Haha'},
    'INSIGHT': {'emoji': '💡', 'label_th': 'ไอเดียดี', 'label_en': 'Insight'},
}

VALID_SENTIMENTS = ('BULLISH', 'BEARISH', 'NEUTRAL')
VALID_COVER_THEMES = ('ocean', 'slate', 'emerald', 'sunset', 'midnight')
AVATAR_COLORS = (
    '#1F5FA8', '#2F74B8', '#3D5A80', '#0EA5E9', '#163A66',
    '#34C759', '#FF9500', '#AF52DE', '#F43F5E', '#1E293B',
)
POPULAR_SYMBOLS = ['BTC_THB', 'ETH_THB', 'SOL_THB', 'XRP_THB', 'ADA_THB', 'KUB_THB', 'DOGE_THB', 'USDT_THB']
POPULAR_STRATEGIES = ['DCA', 'REBALANCE', 'VALUE_AVG', 'RSI', 'TREND_EMA', 'GRID', 'BREAKOUT', 'MOMENTUM', 'LLM_AI', 'CUSTOM']
TRADING_STYLES = [
    'Smart DCA',
    'Swing Trader',
    'Grid Farmer',
    'AI Quant',
    'Index Rebalancer',
    'Scalper',
    'HODLer',
]

_HEX_COLOR_RE = re.compile(r'^#[0-9A-Fa-f]{6}$')
_SYMBOL_TAG_RE = re.compile(r'^[A-Z0-9_]{2,20}$')
_STRATEGY_TAG_RE = re.compile(r'^[A-Z0-9_]{2,24}$')
_MENTION_RE = re.compile(r'(?<![A-Za-z0-9_.-])@([A-Za-z0-9_.-]{2,64})')
_BKK_OFFSET = timedelta(hours=7)
MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB
_ALLOWED_UPLOAD_SUBDIRS = {'avatars', 'covers', 'posts'}


def _uploads_root() -> str:
    return os.path.join(current_app.root_path, 'static', 'uploads')


def _remove_local_upload(url_path: str):
    """Safely delete a previously uploaded image strictly under app/static/uploads/."""
    if not url_path or not isinstance(url_path, str):
        return
    clean = url_path.strip()
    if not clean.startswith('/static/uploads/') or '..' in clean:
        return
    rel = clean[len('/static/uploads/'):].replace('\\', '/')
    parts = rel.split('/')
    if len(parts) != 2 or parts[0] not in _ALLOWED_UPLOAD_SUBDIRS:
        return
    full = os.path.abspath(os.path.join(_uploads_root(), parts[0], parts[1]))
    root_abs = os.path.abspath(_uploads_root())
    if full.startswith(root_abs + os.sep) and os.path.isfile(full):
        try:
            os.remove(full)
        except OSError:
            pass


def _save_uploaded_image(file_storage, subdir: str, max_dim: int, crop_ratio=None, owner_id=None) -> tuple:
    """
    Validate, strip EXIF, resize/center-crop, and save an uploaded image safely.
    Returns (ok: bool, url_or_error: str).
    """
    if subdir not in _ALLOWED_UPLOAD_SUBDIRS:
        return False, 'Invalid upload directory'
    if file_storage is None or not getattr(file_storage, 'filename', ''):
        return False, 'กรุณาเลือกไฟล์รูปภาพ'

    raw = file_storage.read(MAX_UPLOAD_BYTES + 1)
    if not raw:
        return False, 'ไฟล์รูปภาพว่างเปล่า'
    if len(raw) > MAX_UPLOAD_BYTES:
        return False, 'ขนาดไฟล์ต้องไม่เกิน 5 MB'

    # 1. Verify genuine image via Pillow
    try:
        img_verify = Image.open(io.BytesIO(raw))
        img_verify.verify()
    except Exception:
        return False, 'ไฟล์ไม่ใช่รูปภาพที่ถูกต้อง (รองรับ JPG, PNG, WebP)'

    # 2. Reopen, apply EXIF orientation, strip metadata by converting to RGB
    try:
        img = Image.open(io.BytesIO(raw))
        img = ImageOps.exif_transpose(img)
        if img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info):
            bg = Image.new('RGB', img.size, (255, 255, 255))
            rgba = img.convert('RGBA')
            bg.paste(rgba, mask=rgba.split()[3])
            img = bg
        else:
            img = img.convert('RGB')

        if crop_ratio:
            target_w, target_h = crop_ratio
            img = ImageOps.fit(img, (target_w, target_h), method=Image.Resampling.LANCZOS)
        else:
            img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

        out_dir = os.path.join(_uploads_root(), subdir)
        os.makedirs(out_dir, exist_ok=True)
        if owner_id and subdir == 'posts':
            fname = f'posts_u{int(owner_id)}_{secrets.token_hex(12)}.jpg'
        else:
            fname = f'{subdir[:-1]}_{secrets.token_hex(12)}.jpg'
        out_path = os.path.join(out_dir, fname)
        img.save(out_path, format='JPEG', quality=86, optimize=True)
        return True, f'/static/uploads/{subdir}/{fname}'
    except Exception:
        return False, 'ไม่สามารถประมวลผลรูปภาพได้ กรุณาลองไฟล์อื่น'


def _sanitize_post_image_url(raw, owner_id=None) -> str:
    val = str(raw or '').strip()[:255]
    if not val:
        return ''
    prefix = '/static/uploads/posts/'
    if not val.startswith(prefix) or '..' in val:
        return ''
    fname = val[len(prefix):]
    if not fname or '/' in fname or '\\' in fname:
        return ''
    if owner_id is not None and not fname.startswith(f'posts_u{int(owner_id)}_'):
        return ''
    full = os.path.join(_uploads_root(), 'posts', fname)
    if not os.path.isfile(full):
        return ''
    if SocialPost.query.filter_by(image_url=val).first() is not None:
        return ''
    return val


def _escape_like(text: str) -> str:
    return str(text or '').replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


def _search_matched_users(search_q: str, viewer_id=None, following_ids=None, blocked_ids=None, limit: int = 5) -> list:
    if not search_q:
        return []
    like_pat = f'%{_escape_like(search_q)}%'
    q = (
        User.query
        .filter((User.is_active_account == True) | (User.is_active_account == None))  # noqa: E711, E712
        .filter((User.is_public_profile == True) | (User.is_public_profile == None))  # noqa: E711, E712
        .filter(or_(User.username.ilike(like_pat, escape='\\'), User.display_name.ilike(like_pat, escape='\\')))
    )
    if blocked_ids:
        q = q.filter(~User.id.in_(blocked_ids))
    rows = q.order_by(User.id.asc()).limit(limit).all()
    return [serialize_user_mini(u, viewer_id=viewer_id, following_ids=following_ids) for u in rows]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _format_bkk(dt) -> str:
    if not dt:
        return ''
    return (dt + _BKK_OFFSET).strftime('%d/%m/%Y %H:%M')


def _get_payload() -> dict:
    if request.is_json:
        data = request.get_json(silent=True)
        if isinstance(data, dict):
            return data
    return request.form.to_dict()


def _parse_bool(val, default=True) -> bool:
    if isinstance(val, bool):
        return val
    if val is None:
        return default
    s = str(val).strip().lower()
    if s in ('1', 'true', 'yes', 'on'):
        return True
    if s in ('0', 'false', 'no', 'off'):
        return False
    return default


def _time_ago(dt) -> str:
    if not dt:
        return ''
    diff = max(0, int((_utcnow() - dt).total_seconds()))
    if diff < 60:
        return 'เมื่อสักครู่'
    if diff < 3600:
        return f'{diff // 60} นาทีที่แล้ว'
    if diff < 86400:
        return f'{diff // 3600} ชม. ที่แล้ว'
    if diff < 86400 * 7:
        return f'{diff // 86400} วันที่แล้ว'
    return (dt + _BKK_OFFSET).strftime('%d/%m/%Y')


def _viewer_user():
    if current_user and current_user.is_authenticated:
        return current_user
    return None


def _is_user_active(user: User) -> bool:
    return user is not None and user.is_active_account is not False


def _is_profile_private_for(target_user: User, viewer) -> bool:
    if target_user is None:
        return True
    if target_user.is_public_profile is not False:
        return False
    if viewer and getattr(viewer, 'is_authenticated', False):
        if viewer.id == target_user.id or getattr(viewer, 'is_admin', False):
            return False
    return True


def _get_blocked_ids(viewer_id) -> set:
    if not viewer_id:
        return set()
    rows = db.session.query(UserBlock.blocker_id, UserBlock.blocked_id).filter(
        or_(UserBlock.blocker_id == viewer_id, UserBlock.blocked_id == viewer_id)
    ).all()
    blocked = set()
    for b1, b2 in rows:
        if b1 != viewer_id:
            blocked.add(b1)
        if b2 != viewer_id:
            blocked.add(b2)
    return blocked


def _is_blocked_between(uid_a: int, uid_b: int) -> bool:
    if not uid_a or not uid_b or uid_a == uid_b:
        return False
    return UserBlock.query.filter(
        or_(
            (UserBlock.blocker_id == uid_a) & (UserBlock.blocked_id == uid_b),
            (UserBlock.blocker_id == uid_b) & (UserBlock.blocked_id == uid_a),
        )
    ).first() is not None


def _sanitize_symbol_tag(raw) -> str:
    val = str(raw or '').strip().upper()[:20]
    if val and _SYMBOL_TAG_RE.match(val):
        return val
    return ''


def _sanitize_strategy_tag(raw) -> str:
    val = str(raw or '').strip().upper()[:24]
    if val in POPULAR_STRATEGIES:
        return val
    if val and _STRATEGY_TAG_RE.match(val):
        return val
    return ''


def _sanitize_shared_strategy(raw) -> str:
    if not raw:
        return ''
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return ''
    if not isinstance(raw, dict):
        return ''
    symbol = _sanitize_symbol_tag(raw.get('symbol'))
    strategy_type = _sanitize_strategy_tag(raw.get('strategy_type'))
    if not symbol or not strategy_type:
        return ''
    cleaned = {
        'symbol': symbol,
        'strategy_type': strategy_type,
        'label': str(raw.get('label') or f'{strategy_type} • {symbol}')[:80],
        'summary': str(raw.get('summary') or '')[:180],
    }
    try:
        amt = float(raw.get('dca_amount') or 0)
        if math.isfinite(amt) and amt > 0:
            cleaned['dca_amount'] = round(amt, 2)
    except (ValueError, TypeError):
        pass
    tf = str(raw.get('timeframe') or '').strip()[:16]
    if tf:
        cleaned['timeframe'] = tf
    for key in ('stop_loss_pct', 'take_profit_pct'):
        try:
            val = float(raw.get(key) or 0)
            if math.isfinite(val) and val > 0:
                cleaned[key] = round(val, 2)
        except (ValueError, TypeError):
            pass
    if strategy_type == 'CUSTOM':
        from app.custom_rules import sanitize_ruleset, ruleset_is_valid
        rules = sanitize_ruleset(raw.get('custom_rules') or raw.get('custom_rules_json') or {})
        if ruleset_is_valid(rules):
            cleaned['custom_rules'] = rules
    return json.dumps(cleaned, ensure_ascii=False, allow_nan=False)


def _parse_shared_strategy(raw_json):
    if not raw_json:
        return None
    try:
        data = json.loads(raw_json) if isinstance(raw_json, str) else raw_json
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _create_notification(recipient_id: int, actor: User, notif_type: str, post_id=None, message: str = ''):
    if not recipient_id or not actor or recipient_id == actor.id:
        return
    try:
        db.session.add(SocialNotification(
            user_id=recipient_id,
            actor_id=actor.id,
            notif_type=notif_type[:24],
            post_id=post_id,
            message=(message or '')[:240],
            is_read=False,
            created_at=_utcnow(),
        ))
    except Exception:
        pass


def serialize_user_mini(user: User, viewer_id=None, following_ids=None, redact_private=False) -> dict:
    is_pub = True if user.is_public_profile is None else bool(user.is_public_profile)
    return {
        'id': user.id,
        'username': user.username,
        'display_name': (user.display_name or '').strip(),
        'public_name': user.public_name,
        'avatar_color': user.avatar_color or '#1F5FA8',
        'avatar_url': (getattr(user, 'avatar_url', '') or '').strip(),
        'avatar_initials': user.avatar_initials,
        'cover_theme': user.cover_theme or 'ocean',
        'cover_url': '' if redact_private else (getattr(user, 'cover_url', '') or '').strip(),
        'trading_style': '' if redact_private else (user.trading_style or 'Smart DCA'),
        'location': '' if redact_private else (user.location or ''),
        'bio': '' if redact_private else (user.bio or ''),
        'plan': (user.plan or 'TRIAL').upper(),
        'role': ('ADMIN' if bool(user.is_admin) else 'USER'),
        'is_admin': bool(user.is_admin),
        'is_public_profile': is_pub,
        'profile_url': f'/u/{user.username}',
        'is_following': (user.id in following_ids) if following_ids is not None else False,
        'is_self': (viewer_id == user.id) if viewer_id is not None else False,
    }


def serialize_comment(comment: PostComment, viewer=None, post_owner_id=None) -> dict:
    viewer_id = viewer.id if viewer else None
    is_admin = bool(viewer and getattr(viewer, 'is_admin', False))
    owner_id = post_owner_id if post_owner_id is not None else (comment.post.user_id if getattr(comment, 'post', None) else None)
    return {
        'id': comment.id,
        'post_id': comment.post_id,
        'user_id': comment.user_id,
        'author': serialize_user_mini(comment.user, viewer_id=viewer_id),
        'content': comment.content,
        'created_at': _format_bkk(comment.created_at),
        'created_at_iso': comment.created_at.isoformat() if comment.created_at else '',
        'time_ago': _time_ago(comment.created_at),
        'can_delete': bool(viewer and (viewer.id == comment.user_id or viewer.id == owner_id or is_admin)),
    }


def _compute_reaction_summary(post: SocialPost, viewer=None) -> tuple:
    counts = {e: 0 for e in VALID_EMOTIONS}
    my_reaction = None
    for r in post.reactions:
        emo = (r.emotion or 'LIKE').upper()
        if emo in counts:
            counts[emo] += 1
        if viewer and r.user_id == viewer.id:
            my_reaction = emo
    total = sum(counts.values())
    top_emotions = [e for e, c in sorted(counts.items(), key=lambda kv: (-kv[1], VALID_EMOTIONS.index(kv[0]))) if c > 0][:3]
    return counts, total, top_emotions, my_reaction


def serialize_post(post: SocialPost, viewer=None, following_ids=None, bookmarked_ids=None) -> dict:
    viewer_id = viewer.id if viewer else None
    is_admin = bool(viewer and getattr(viewer, 'is_admin', False))
    counts, total_reactions, top_emotions, my_reaction = _compute_reaction_summary(post, viewer=viewer)
    sorted_comments = sorted(post.comments, key=lambda c: c.created_at or datetime.min)
    serialized_comments = [serialize_comment(c, viewer=viewer, post_owner_id=post.user_id) for c in sorted_comments]

    edited_at = getattr(post, 'edited_at', None)
    return {
        'id': post.id,
        'user_id': post.user_id,
        'author': serialize_user_mini(post.user, viewer_id=viewer_id, following_ids=following_ids),
        'content': post.content,
        'symbol_tag': post.symbol_tag or '',
        'sentiment': (post.sentiment or 'NEUTRAL').upper(),
        'strategy_tag': post.strategy_tag or '',
        'image_url': (getattr(post, 'image_url', '') or '').strip(),
        'shared_strategy': _parse_shared_strategy(getattr(post, 'shared_strategy_json', '')),
        'is_pinned': bool(post.is_pinned),
        'is_edited': bool(edited_at),
        'edited_at': _format_bkk(edited_at) if edited_at else '',
        'created_at': _format_bkk(post.created_at),
        'created_at_iso': post.created_at.isoformat() if post.created_at else '',
        'time_ago': _time_ago(post.created_at),
        'reaction_counts': counts,
        'total_reactions': total_reactions,
        'top_emotions': top_emotions,
        'my_reaction': my_reaction,
        'bookmarked': (post.id in bookmarked_ids) if bookmarked_ids is not None else False,
        'comments': serialized_comments,
        'comments_count': len(serialized_comments),
        'can_delete': bool(viewer and (viewer.id == post.user_id or is_admin)),
        'can_edit': bool(viewer and (viewer.id == post.user_id or is_admin)),
        **_review_summary(post, viewer),
    }


def _review_summary(post, viewer=None):
    reviews = list(getattr(post, 'bot_reviews', None) or [])
    count = len(reviews)
    avg = round(sum(int(r.rating or 0) for r in reviews) / count, 2) if count else 0
    mine = None
    if viewer:
        mine = next((r for r in reviews if r.user_id == viewer.id), None)
    return {
        'review_count': count,
        'review_avg': avg,
        'my_review': ({'rating': mine.rating, 'comment': mine.comment or ''} if mine else None),
    }


def _build_top_traders(viewer_id, following_ids: set, blocked_ids: set = None, limit: int = 6) -> list:
    """SQL-aggregated Top Active Traders (avoids loading all tables into Python memory)."""
    post_subq = (
        db.session.query(SocialPost.user_id.label('uid'), func.count(SocialPost.id).label('p_cnt'))
        .group_by(SocialPost.user_id)
        .subquery()
    )
    follow_subq = (
        db.session.query(UserFollow.following_id.label('uid'), func.count(UserFollow.id).label('f_cnt'))
        .group_by(UserFollow.following_id)
        .subquery()
    )
    bot_subq = (
        db.session.query(TradeSettings.user_id.label('uid'), func.count(TradeSettings.id).label('b_cnt'))
        .filter(TradeSettings.is_active == True)  # noqa: E712
        .group_by(TradeSettings.user_id)
        .subquery()
    )

    p_col = func.coalesce(post_subq.c.p_cnt, 0)
    f_col = func.coalesce(follow_subq.c.f_cnt, 0)
    b_col = func.coalesce(bot_subq.c.b_cnt, 0)
    score_expr = f_col * 3 + p_col * 2 + b_col

    q = (
        db.session.query(User, p_col.label('p_cnt'), f_col.label('f_cnt'), b_col.label('b_cnt'), score_expr.label('score'))
        .outerjoin(post_subq, User.id == post_subq.c.uid)
        .outerjoin(follow_subq, User.id == follow_subq.c.uid)
        .outerjoin(bot_subq, User.id == bot_subq.c.uid)
        .filter((User.is_active_account == True) | (User.is_active_account == None))  # noqa: E711, E712
        .filter((User.is_public_profile == True) | (User.is_public_profile == None))  # noqa: E711, E712
    )
    if blocked_ids:
        q = q.filter(~User.id.in_(blocked_ids))

    rows = q.order_by(score_expr.desc(), f_col.desc(), p_col.desc(), User.id.asc()).limit(limit).all()
    ranked = []
    for u, p_cnt, f_cnt, b_cnt, score in rows:
        item = serialize_user_mini(u, viewer_id=viewer_id, following_ids=following_ids)
        item['posts_count'] = int(p_cnt or 0)
        item['followers_count'] = int(f_cnt or 0)
        item['active_bots_count'] = int(b_cnt or 0)
        item['score'] = int(score or 0)
        ranked.append(item)
    return ranked


def _build_trending_symbols(limit: int = 6) -> list:
    """SQL-aggregated trending symbols over the last 7 days (fallback to all-time if empty)."""
    cutoff = _utcnow() - timedelta(days=7)
    base_q = (
        db.session.query(SocialPost.symbol_tag, func.count(SocialPost.id).label('cnt'))
        .join(User, SocialPost.user_id == User.id)
        .filter(SocialPost.symbol_tag != '')
        .filter((User.is_active_account == True) | (User.is_active_account == None))  # noqa: E711, E712
        .filter((User.is_public_profile == True) | (User.is_public_profile == None))  # noqa: E711, E712
    )
    rows = (
        base_q.filter(SocialPost.created_at >= cutoff)
        .group_by(SocialPost.symbol_tag)
        .order_by(func.count(SocialPost.id).desc())
        .limit(limit)
        .all()
    )
    if not rows:
        rows = (
            base_q.group_by(SocialPost.symbol_tag)
            .order_by(func.count(SocialPost.id).desc())
            .limit(limit)
            .all()
        )
    return [{'symbol': sym.upper(), 'count': int(cnt)} for sym, cnt in rows if sym]


def _query_visible_posts(viewer, active_filter='all', active_symbol='', search_q='', cursor=None, limit=20,
                         following_ids=None, blocked_ids=None, bookmarked_ids=None):
    """Shared privacy-safe post query for /community and GET /api/social/posts."""
    viewer_id = viewer.id if viewer else None
    is_admin = bool(viewer and getattr(viewer, 'is_admin', False))

    q = (
        SocialPost.query.join(User, SocialPost.user_id == User.id)
        .options(
            joinedload(SocialPost.user),
            selectinload(SocialPost.reactions),
            selectinload(SocialPost.comments).joinedload(PostComment.user),
            selectinload(SocialPost.bot_reviews),
        )
        .filter((User.is_active_account == True) | (User.is_active_account == None))  # noqa: E711, E712
    )

    # Privacy enforcement: hide private profiles' posts from non-owners/non-admins
    if not is_admin:
        if viewer_id:
            q = q.filter(
                (User.is_public_profile == True) | (User.is_public_profile == None) | (SocialPost.user_id == viewer_id)  # noqa: E711, E712
            )
        else:
            q = q.filter((User.is_public_profile == True) | (User.is_public_profile == None))  # noqa: E711, E712

    if blocked_ids:
        q = q.filter(~SocialPost.user_id.in_(blocked_ids))

    if active_symbol:
        q = q.filter(SocialPost.symbol_tag == active_symbol)

    if search_q:
        like_pat = f'%{_escape_like(search_q)}%'
        q = q.filter(
            or_(
                SocialPost.content.ilike(like_pat, escape='\\'),
                SocialPost.symbol_tag.ilike(like_pat, escape='\\'),
                SocialPost.strategy_tag.ilike(like_pat, escape='\\'),
                User.username.ilike(like_pat, escape='\\'),
                User.display_name.ilike(like_pat, escape='\\'),
            )
        )

    if active_filter == 'following' and viewer_id:
        allowed_ids = (following_ids or set()) | {viewer_id}
        q = q.filter(SocialPost.user_id.in_(allowed_ids))
    elif active_filter == 'bullish':
        q = q.filter(SocialPost.sentiment == 'BULLISH')
    elif active_filter == 'bookmarks' and viewer_id:
        if bookmarked_ids:
            q = q.filter(SocialPost.id.in_(bookmarked_ids))
        else:
            return [], None, False

    if cursor and active_filter != 'top':
        q = q.filter(
            ~((SocialPost.is_pinned == True) & (User.is_admin == True)),  # noqa: E712
            SocialPost.id < cursor,
        )

    fetch_n = limit + 1 if active_filter != 'top' else min(80, limit * 3)
    from sqlalchemy import case
    admin_pin_rank = case(
        ((SocialPost.is_pinned == True) & (User.is_admin == True), 1),  # noqa: E712
        else_=0,
    )
    raw_posts = q.order_by(admin_pin_rank.desc(), SocialPost.id.desc()).limit(fetch_n).all()

    posts = [
        serialize_post(p, viewer=viewer, following_ids=following_ids, bookmarked_ids=bookmarked_ids)
        for p in raw_posts
    ]

    if active_filter == 'top':
        posts.sort(key=lambda p: (-(p['total_reactions'] + p['comments_count'] * 2), -p['id']))
        has_more = False
        posts = posts[:limit]
        next_cursor = None
    else:
        has_more = len(posts) > limit
        posts = posts[:limit]
        next_cursor = posts[-1]['id'] if (has_more and posts) else None

    return posts, next_cursor, has_more


# ==========================================
# PAGE ROUTES
# ==========================================

@bp.route('/community')
def community():
    viewer = _viewer_user()
    viewer_id = viewer.id if viewer else None

    active_filter = (request.args.get('filter') or 'all').strip().lower()
    if active_filter not in ('all', 'following', 'bullish', 'top', 'bookmarks'):
        active_filter = 'all'
    if not viewer_id and active_filter in ('following', 'bookmarks'):
        active_filter = 'all'

    active_symbol = _sanitize_symbol_tag(request.args.get('symbol'))
    search_q = (request.args.get('q') or '').strip()[:80]
    try:
        highlight_post_id = int(request.args.get('post') or 0) or None
    except ValueError:
        highlight_post_id = None

    following_ids = set()
    bookmarked_ids = set()
    blocked_ids = set()
    user_strategies = []
    if viewer_id:
        following_ids = {
            row[0] for row in db.session.query(UserFollow.following_id).filter_by(follower_id=viewer_id).all()
        }
        bookmarked_ids = {
            row[0] for row in db.session.query(PostBookmark.post_id).filter_by(user_id=viewer_id).all()
        }
        blocked_ids = _get_blocked_ids(viewer_id)
        user_strategies = (
            TradeSettings.query.filter_by(user_id=viewer_id)
            .order_by(TradeSettings.is_active.desc(), TradeSettings.id.desc())
            .limit(12)
            .all()
        )

    posts, next_cursor, has_more = _query_visible_posts(
        viewer=viewer,
        active_filter=active_filter,
        active_symbol=active_symbol,
        search_q=search_q,
        limit=20,
        following_ids=following_ids,
        blocked_ids=blocked_ids,
        bookmarked_ids=bookmarked_ids,
    )

    # If ?post=<id> is requested and visible but not on page 1, prepend it for highlight
    if highlight_post_id and not any(p['id'] == highlight_post_id for p in posts):
        hp = db.session.get(SocialPost, highlight_post_id)
        if (
            hp is not None
            and _is_user_active(hp.user)
            and not _is_profile_private_for(hp.user, viewer)
            and hp.user_id not in blocked_ids
        ):
            posts.insert(0, serialize_post(hp, viewer=viewer, following_ids=following_ids, bookmarked_ids=bookmarked_ids))

    matched_users = _search_matched_users(search_q, viewer_id=viewer_id, following_ids=following_ids, blocked_ids=blocked_ids, limit=5) if search_q else []

    trending_symbols = _build_trending_symbols(limit=6)

    # Community overview stats (only public active posts/members)
    pub_post_q = (
        SocialPost.query.join(User, SocialPost.user_id == User.id)
        .filter((User.is_active_account == True) | (User.is_active_account == None))  # noqa: E711, E712
        .filter((User.is_public_profile == True) | (User.is_public_profile == None))  # noqa: E711, E712
    )
    total_posts = pub_post_q.count()
    bullish_posts = pub_post_q.filter(SocialPost.sentiment == 'BULLISH').count()
    total_members = User.query.filter(
        (User.is_active_account == True) | (User.is_active_account == None)  # noqa: E711, E712
    ).count()
    bullish_pct = round((bullish_posts / total_posts) * 100) if total_posts > 0 else 0

    top_traders = _build_top_traders(viewer_id, following_ids, blocked_ids=blocked_ids, limit=6)
    current_profile = serialize_user_mini(viewer, viewer_id=viewer_id, following_ids=following_ids) if viewer else None

    return render_template(
        'community.html',
        posts=posts,
        next_cursor=next_cursor,
        has_more=has_more,
        active_filter=active_filter,
        active_symbol=active_symbol,
        search_q=search_q,
        highlight_post_id=highlight_post_id,
        matched_users=matched_users,
        top_traders=top_traders,
        trending_symbols=trending_symbols,
        popular_symbols=POPULAR_SYMBOLS,
        popular_strategies=POPULAR_STRATEGIES,
        user_strategies=user_strategies,
        emotion_meta=EMOTION_META,
        valid_emotions=VALID_EMOTIONS,
        community_stats={
            'total_posts': total_posts,
            'total_members': total_members,
            'bullish_pct': bullish_pct,
        },
        current_profile=current_profile,
        is_guest=(viewer is None),
    )


@bp.route('/profile')
@login_required
def my_profile():
    return redirect(url_for('social.member_profile', username=current_user.username))


@bp.route('/u/<username>')
def member_profile(username):
    viewer = _viewer_user()
    viewer_id = viewer.id if viewer else None
    is_admin = bool(viewer and getattr(viewer, 'is_admin', False))

    profile_user = User.query.filter_by(username=username).first_or_404()
    if not _is_user_active(profile_user) and not is_admin:
        abort(404)

    is_own_profile = bool(viewer_id and viewer_id == profile_user.id)
    user_strategies = []
    if is_own_profile:
        user_strategies = (
            TradeSettings.query.filter_by(user_id=viewer_id)
            .order_by(TradeSettings.is_active.desc(), TradeSettings.id.desc())
            .limit(12)
            .all()
        )
    is_blocked = bool(viewer_id and not is_own_profile and _is_blocked_between(viewer_id, profile_user.id))
    viewer_blocked = bool(
        viewer_id and not is_own_profile
        and UserBlock.query.filter_by(blocker_id=viewer_id, blocked_id=profile_user.id).first() is not None
    )

    following_ids = set()
    bookmarked_ids = set()
    if viewer_id:
        following_ids = {
            row[0] for row in db.session.query(UserFollow.following_id).filter_by(follower_id=viewer_id).all()
        }
        bookmarked_ids = {
            row[0] for row in db.session.query(PostBookmark.post_id).filter_by(user_id=viewer_id).all()
        }
    is_following = profile_user.id in following_ids

    profile_private = _is_profile_private_for(profile_user, viewer) or is_blocked

    followers_count = UserFollow.query.filter_by(following_id=profile_user.id).count()
    following_count = UserFollow.query.filter_by(follower_id=profile_user.id).count()
    posts_count = SocialPost.query.filter_by(user_id=profile_user.id).count()
    active_bots_count = TradeSettings.query.filter_by(user_id=profile_user.id, is_active=True).count()
    total_bots_count = TradeSettings.query.filter_by(user_id=profile_user.id).count()

    if profile_private:
        posts = []
        stats_payload = {
            'followers': 0,
            'following': 0,
            'posts': 0,
            'active_bots': 0,
            'total_bots': 0,
        }
    else:
        raw_posts = (
            SocialPost.query.options(
                joinedload(SocialPost.user),
                selectinload(SocialPost.reactions),
                selectinload(SocialPost.comments).joinedload(PostComment.user),
                selectinload(SocialPost.bot_reviews),
            )
            .filter_by(user_id=profile_user.id)
            .order_by(SocialPost.is_pinned.desc(), SocialPost.id.desc())
            .limit(40)
            .all()
        )
        posts = [
            serialize_post(p, viewer=viewer, following_ids=following_ids, bookmarked_ids=bookmarked_ids)
            for p in raw_posts
        ]
        stats_payload = {
            'followers': followers_count,
            'following': following_count,
            'posts': posts_count,
            'active_bots': active_bots_count,
            'total_bots': total_bots_count,
        }

    profile_data = serialize_user_mini(
        profile_user,
        viewer_id=viewer_id,
        following_ids=following_ids,
        redact_private=profile_private,
    )
    joined_date = profile_user.created_at.strftime('%b %Y') if profile_user.created_at else ''

    return render_template(
        'profile.html',
        profile_user=profile_user,
        profile=profile_data,
        stats=stats_payload,
        is_own_profile=is_own_profile,
        is_following=is_following,
        is_blocked=is_blocked,
        viewer_blocked=viewer_blocked,
        profile_private=profile_private,
        is_guest=(viewer is None),
        joined_date=joined_date,
        posts=posts,
        popular_symbols=POPULAR_SYMBOLS,
        popular_strategies=POPULAR_STRATEGIES,
        user_strategies=user_strategies,
        trading_styles=TRADING_STYLES,
        cover_themes=VALID_COVER_THEMES,
        avatar_colors=AVATAR_COLORS,
        emotion_meta=EMOTION_META,
        valid_emotions=VALID_EMOTIONS,
    )


# ==========================================
# AJAX JSON APIs
# ==========================================

@bp.route('/api/social/posts', methods=['GET'])
def api_list_posts():
    """Search, filter & cursor-paginate visible social posts."""
    viewer = _viewer_user()
    viewer_id = viewer.id if viewer else None

    active_filter = (request.args.get('filter') or 'all').strip().lower()
    if active_filter not in ('all', 'following', 'bullish', 'top', 'bookmarks'):
        active_filter = 'all'
    if not viewer_id and active_filter in ('following', 'bookmarks'):
        active_filter = 'all'

    active_symbol = _sanitize_symbol_tag(request.args.get('symbol'))
    search_q = (request.args.get('q') or '').strip()[:80]
    try:
        highlight_post_id = int(request.args.get('post') or 0) or None
    except ValueError:
        highlight_post_id = None
    try:
        cursor = int(request.args.get('cursor') or 0) or None
    except ValueError:
        cursor = None
    try:
        limit = max(1, min(40, int(request.args.get('limit') or 20)))
    except ValueError:
        limit = 20

    following_ids = set()
    bookmarked_ids = set()
    blocked_ids = set()
    if viewer_id:
        following_ids = {
            row[0] for row in db.session.query(UserFollow.following_id).filter_by(follower_id=viewer_id).all()
        }
        bookmarked_ids = {
            row[0] for row in db.session.query(PostBookmark.post_id).filter_by(user_id=viewer_id).all()
        }
        blocked_ids = _get_blocked_ids(viewer_id)

    posts, next_cursor, has_more = _query_visible_posts(
        viewer=viewer,
        active_filter=active_filter,
        active_symbol=active_symbol,
        search_q=search_q,
        cursor=cursor,
        limit=limit,
        following_ids=following_ids,
        blocked_ids=blocked_ids,
        bookmarked_ids=bookmarked_ids,
    )
    matched_users = _search_matched_users(search_q, viewer_id=viewer_id, following_ids=following_ids, blocked_ids=blocked_ids, limit=5) if search_q else []
    return jsonify({
        'ok': True,
        'posts': posts,
        'matched_users': matched_users,
        'next_cursor': next_cursor,
        'has_more': has_more,
    })


@bp.route('/api/social/posts', methods=['POST'])
@login_required
def api_create_post():
    if not check_rate_limit('social_post', str(current_user.id), limit=20, window_sec=300):
        return jsonify({'ok': False, 'error': 'โพสต์ถี่เกินไป กรุณารอสักครู่'}), 429
    data = _get_payload()
    content = str(data.get('content') or '').strip()
    if not content:
        return jsonify({'ok': False, 'error': 'Post content cannot be empty'}), 400
    if len(content) > 2000:
        return jsonify({'ok': False, 'error': 'Post content exceeds 2000 characters'}), 400

    symbol_tag = _sanitize_symbol_tag(data.get('symbol_tag'))
    sentiment = str(data.get('sentiment') or 'NEUTRAL').strip().upper()
    if sentiment not in VALID_SENTIMENTS:
        sentiment = 'NEUTRAL'
    strategy_tag = _sanitize_strategy_tag(data.get('strategy_tag'))
    image_url = _sanitize_post_image_url(data.get('image_url'), owner_id=current_user.id)
    if data.get('image_url') and not image_url:
        return jsonify({'ok': False, 'error': 'รูปภาพนี้ใช้กับโพสต์ไม่ได้'}), 400
    shared_strategy_json = _sanitize_shared_strategy(data.get('shared_strategy'))

    # Optional: attach one of current user's own bots by strategy_id
    if not shared_strategy_json and data.get('shared_strategy_id'):
        try:
            sid = int(data.get('shared_strategy_id'))
            strat = TradeSettings.query.filter_by(id=sid, user_id=current_user.id).first()
            if strat:
                shared_strategy_json = _sanitize_shared_strategy({
                    'symbol': strat.symbol,
                    'strategy_type': strat.strategy_type,
                    'label': f'{strat.strategy_type} • {strat.symbol}',
                    'dca_amount': strat.dca_amount or 0,
                    'timeframe': strat.timeframe or strat.dca_interval or '',
                    'summary': f'SL {strat.stop_loss_pct or 0}% / TP {strat.take_profit_pct or 0}%',
                    'stop_loss_pct': strat.stop_loss_pct or 0,
                    'take_profit_pct': strat.take_profit_pct or 0,
                    'custom_rules': getattr(strat, 'custom_rules_json', '') or '',
                })
                if not symbol_tag:
                    symbol_tag = _sanitize_symbol_tag(strat.symbol)
                if not strategy_tag:
                    strategy_tag = _sanitize_strategy_tag(strat.strategy_type)
        except (ValueError, TypeError):
            pass

    post = SocialPost(
        user_id=current_user.id,
        content=content,
        symbol_tag=symbol_tag,
        sentiment=sentiment,
        strategy_tag=strategy_tag,
        image_url=image_url or None,
        shared_strategy_json=shared_strategy_json,
        created_at=_utcnow(),
    )
    db.session.add(post)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'ok': False, 'error': 'รูปภาพนี้ถูกใช้งานในโพสต์อื่นแล้ว กรุณาอัปโหลดใหม่'}), 409

    return jsonify({
        'ok': True,
        'post': serialize_post(post, viewer=current_user, following_ids=set(), bookmarked_ids=set()),
    }), 201


@bp.route('/api/social/posts/<int:post_id>/edit', methods=['POST'])
@login_required
def api_edit_post(post_id):
    if not check_rate_limit('social_edit', str(current_user.id), limit=20, window_sec=300):
        return jsonify({'ok': False, 'error': 'แก้ไขถี่เกินไป กรุณารอสักครู่'}), 429
    post = db.session.get(SocialPost, post_id)
    if post is None:
        return jsonify({'ok': False, 'error': 'Post not found'}), 404
    if post.user_id != current_user.id and not current_user.is_admin:
        return jsonify({'ok': False, 'error': 'Permission denied'}), 403

    data = _get_payload()
    content = str(data.get('content') or '').strip()
    if not content:
        return jsonify({'ok': False, 'error': 'Post content cannot be empty'}), 400
    if len(content) > 2000:
        return jsonify({'ok': False, 'error': 'Post content exceeds 2000 characters'}), 400

    post.content = content
    if 'symbol_tag' in data:
        post.symbol_tag = _sanitize_symbol_tag(data.get('symbol_tag'))
    if 'sentiment' in data:
        sent = str(data.get('sentiment') or 'NEUTRAL').strip().upper()
        if sent in VALID_SENTIMENTS:
            post.sentiment = sent
    if 'strategy_tag' in data:
        post.strategy_tag = _sanitize_strategy_tag(data.get('strategy_tag'))
    post.edited_at = _utcnow()
    db.session.commit()

    following_ids = {
        row[0] for row in db.session.query(UserFollow.following_id).filter_by(follower_id=current_user.id).all()
    }
    bookmarked_ids = {
        row[0] for row in db.session.query(PostBookmark.post_id).filter_by(user_id=current_user.id).all()
    }
    return jsonify({
        'ok': True,
        'post': serialize_post(post, viewer=current_user, following_ids=following_ids, bookmarked_ids=bookmarked_ids),
    })


@bp.route('/api/social/posts/<int:post_id>/delete', methods=['POST'])
@login_required
def api_delete_post(post_id):
    post = db.session.get(SocialPost, post_id)
    if post is None:
        return jsonify({'ok': False, 'error': 'Post not found'}), 404
    if post.user_id != current_user.id and not current_user.is_admin:
        return jsonify({'ok': False, 'error': 'Permission denied'}), 403

    old_img = getattr(post, 'image_url', '') or ''
    db.session.delete(post)
    db.session.commit()
    if old_img:
        _remove_local_upload(old_img)
    return jsonify({'ok': True, 'deleted_post_id': post_id})


@bp.route('/api/social/posts/<int:post_id>/pin', methods=['POST'])
@login_required
def api_pin_post(post_id):
    post = db.session.get(SocialPost, post_id)
    if post is None:
        return jsonify({'ok': False, 'error': 'Post not found'}), 404
    if post.user_id != current_user.id:
        return jsonify({'ok': False, 'error': 'Only the post owner can pin/unpin'}), 403

    new_state = not bool(post.is_pinned)
    if new_state:
        SocialPost.query.filter(SocialPost.user_id == current_user.id, SocialPost.id != post.id, SocialPost.is_pinned == True).update({'is_pinned': False})  # noqa: E712
    post.is_pinned = new_state
    db.session.commit()
    return jsonify({'ok': True, 'post_id': post.id, 'is_pinned': bool(post.is_pinned)})


@bp.route('/api/social/profile/avatar', methods=['POST'])
@login_required
def api_upload_avatar():
    if not check_rate_limit('social_avatar', str(current_user.id), limit=15, window_sec=300):
        return jsonify({'ok': False, 'error': 'อัปโหลดถี่เกินไป กรุณารอสักครู่'}), 429

    raw_json = request.get_json(silent=True)
    remove_flag = str(request.form.get('remove') or (raw_json.get('remove') if isinstance(raw_json, dict) else '') or '').strip().lower()
    if remove_flag in ('1', 'true', 'yes'):
        old_url = getattr(current_user, 'avatar_url', '') or ''
        current_user.avatar_url = ''
        db.session.commit()
        if old_url:
            _remove_local_upload(old_url)
        return jsonify({'ok': True, 'avatar_url': ''})

    ok, res = _save_uploaded_image(request.files.get('file'), 'avatars', max_dim=400, crop_ratio=(400, 400))
    if not ok:
        return jsonify({'ok': False, 'error': res}), 400

    old_url = getattr(current_user, 'avatar_url', '') or ''
    current_user.avatar_url = res
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        _remove_local_upload(res)
        return jsonify({'ok': False, 'error': 'บันทึกรูปโปรไฟล์ไม่สำเร็จ'}), 500
    if old_url and old_url != res:
        _remove_local_upload(old_url)
    return jsonify({'ok': True, 'avatar_url': res})


@bp.route('/api/social/profile/cover', methods=['POST'])
@login_required
def api_upload_cover():
    if not check_rate_limit('social_cover', str(current_user.id), limit=15, window_sec=300):
        return jsonify({'ok': False, 'error': 'อัปโหลดถี่เกินไป กรุณารอสักครู่'}), 429

    raw_json = request.get_json(silent=True)
    remove_flag = str(request.form.get('remove') or (raw_json.get('remove') if isinstance(raw_json, dict) else '') or '').strip().lower()
    if remove_flag in ('1', 'true', 'yes'):
        old_url = getattr(current_user, 'cover_url', '') or ''
        current_user.cover_url = ''
        db.session.commit()
        if old_url:
            _remove_local_upload(old_url)
        return jsonify({'ok': True, 'cover_url': ''})

    ok, res = _save_uploaded_image(request.files.get('file'), 'covers', max_dim=1200, crop_ratio=(1200, 400))
    if not ok:
        return jsonify({'ok': False, 'error': res}), 400

    old_url = getattr(current_user, 'cover_url', '') or ''
    current_user.cover_url = res
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        _remove_local_upload(res)
        return jsonify({'ok': False, 'error': 'บันทึกรูปปกไม่สำเร็จ'}), 500
    if old_url and old_url != res:
        _remove_local_upload(old_url)
    return jsonify({'ok': True, 'cover_url': res})


@bp.route('/api/social/posts/upload-image', methods=['POST'])
@login_required
def api_upload_post_image():
    if not check_rate_limit('social_post_img', str(current_user.id), limit=20, window_sec=300):
        return jsonify({'ok': False, 'error': 'อัปโหลดรูปภาพถี่เกินไป กรุณารอสักครู่'}), 429

    ok, res = _save_uploaded_image(request.files.get('file'), 'posts', max_dim=1280, crop_ratio=None, owner_id=current_user.id)
    if not ok:
        return jsonify({'ok': False, 'error': res}), 400
    return jsonify({'ok': True, 'image_url': res})


@bp.route('/api/social/posts/<int:post_id>/react', methods=['POST'])
@login_required
def api_react_post(post_id):
    if not check_rate_limit('social_react', str(current_user.id), limit=60, window_sec=300):
        return jsonify({'ok': False, 'error': 'กดความรู้สึกถี่เกินไป กรุณารอสักครู่'}), 429

    post = db.session.get(SocialPost, post_id)
    if post is None or not _is_user_active(post.user):
        return jsonify({'ok': False, 'error': 'Post not found'}), 404
    if _is_profile_private_for(post.user, current_user) or _is_blocked_between(current_user.id, post.user_id):
        return jsonify({'ok': False, 'error': 'Permission denied'}), 403

    data = _get_payload()
    emotion = str(data.get('emotion') or '').strip().upper()
    if emotion not in VALID_EMOTIONS:
        return jsonify({'ok': False, 'error': f'Invalid emotion. Must be one of: {", ".join(VALID_EMOTIONS)}'}), 400

    existing = PostReaction.query.filter_by(post_id=post_id, user_id=current_user.id).first()
    created_new = False
    if existing:
        if existing.emotion == emotion:
            db.session.delete(existing)
        else:
            existing.emotion = emotion
            existing.created_at = _utcnow()
    else:
        db.session.add(PostReaction(
            post_id=post_id,
            user_id=current_user.id,
            emotion=emotion,
            created_at=_utcnow(),
        ))
        created_new = True

    try:
        if created_new:
            emo_icon = EMOTION_META.get(emotion, {}).get('emoji', '👍')
            _create_notification(
                post.user_id,
                current_user,
                'REACT',
                post_id=post.id,
                message=f'{current_user.public_name} กด {emo_icon} ให้โพสต์ของคุณ',
            )
        db.session.commit()
    except IntegrityError:
        db.session.rollback()

    db.session.refresh(post)
    counts, total_reactions, top_emotions, my_reaction = _compute_reaction_summary(post, viewer=current_user)
    return jsonify({
        'ok': True,
        'post_id': post_id,
        'my_reaction': my_reaction,
        'reaction_counts': counts,
        'total_reactions': total_reactions,
        'top_emotions': top_emotions,
    })


@bp.route('/api/social/posts/<int:post_id>/comment', methods=['POST'])
@login_required
def api_comment_post(post_id):
    if not check_rate_limit('social_comment', str(current_user.id), limit=40, window_sec=300):
        return jsonify({'ok': False, 'error': 'แสดงความคิดเห็นถี่เกินไป กรุณารอสักครู่'}), 429
    post = db.session.get(SocialPost, post_id)
    if post is None or not _is_user_active(post.user):
        return jsonify({'ok': False, 'error': 'Post not found'}), 404
    if _is_profile_private_for(post.user, current_user) or _is_blocked_between(current_user.id, post.user_id):
        return jsonify({'ok': False, 'error': 'Permission denied'}), 403

    data = _get_payload()
    content = str(data.get('content') or '').strip()
    if not content:
        return jsonify({'ok': False, 'error': 'Comment cannot be empty'}), 400
    if len(content) > 500:
        return jsonify({'ok': False, 'error': 'Comment exceeds 500 characters'}), 400

    comment = PostComment(
        post_id=post_id,
        user_id=current_user.id,
        content=content,
        created_at=_utcnow(),
    )
    db.session.add(comment)
    _create_notification(
        post.user_id,
        current_user,
        'COMMENT',
        post_id=post.id,
        message=f'{current_user.public_name} แสดงความคิดเห็นบนโพสต์ของคุณ',
    )

    # Detect @username mentions in comment and notify mentioned active users who can view the post
    mentioned_names = list({m.strip() for m in _MENTION_RE.findall(content)})[:10]
    if mentioned_names:
        mentioned_users = User.query.filter(User.username.in_(mentioned_names)).all()
        notified_mentions = 0
        for mu in mentioned_users:
            if notified_mentions >= 5:
                break
            if (
                mu.id != current_user.id
                and mu.id != post.user_id
                and _is_user_active(mu)
                and not _is_profile_private_for(post.user, mu)
                and not _is_blocked_between(current_user.id, mu.id)
                and not _is_blocked_between(post.user_id, mu.id)
            ):
                _create_notification(
                    mu.id,
                    current_user,
                    'MENTION',
                    post_id=post.id,
                    message=f'{current_user.public_name} กล่าวถึงคุณในความคิดเห็น',
                )
                notified_mentions += 1
    db.session.commit()

    comments_count = PostComment.query.filter_by(post_id=post_id).count()
    return jsonify({
        'ok': True,
        'comment': serialize_comment(comment, viewer=current_user, post_owner_id=post.user_id),
        'comments_count': comments_count,
    }), 201


@bp.route('/api/social/comments/<int:comment_id>/delete', methods=['POST'])
@login_required
def api_delete_comment(comment_id):
    comment = db.session.get(PostComment, comment_id)
    if comment is None:
        return jsonify({'ok': False, 'error': 'Comment not found'}), 404
    post_owner_id = comment.post.user_id if getattr(comment, 'post', None) else None
    if comment.user_id != current_user.id and post_owner_id != current_user.id and not current_user.is_admin:
        return jsonify({'ok': False, 'error': 'Permission denied'}), 403

    post_id = comment.post_id
    db.session.delete(comment)
    db.session.commit()

    comments_count = PostComment.query.filter_by(post_id=post_id).count()
    return jsonify({
        'ok': True,
        'deleted_comment_id': comment_id,
        'post_id': post_id,
        'comments_count': comments_count,
    })


@bp.route('/api/social/posts/<int:post_id>/bookmark', methods=['POST'])
@login_required
def api_toggle_bookmark(post_id):
    if not check_rate_limit('social_bookmark', str(current_user.id), limit=60, window_sec=300):
        return jsonify({'ok': False, 'error': 'ทำรายการถี่เกินไป กรุณารอสักครู่'}), 429
    post = db.session.get(SocialPost, post_id)
    if post is None or not _is_user_active(post.user):
        return jsonify({'ok': False, 'error': 'Post not found'}), 404
    if _is_profile_private_for(post.user, current_user) or _is_blocked_between(current_user.id, post.user_id):
        return jsonify({'ok': False, 'error': 'Permission denied'}), 403

    existing = PostBookmark.query.filter_by(user_id=current_user.id, post_id=post_id).first()
    if existing:
        db.session.delete(existing)
        bookmarked = False
    else:
        db.session.add(PostBookmark(user_id=current_user.id, post_id=post_id, created_at=_utcnow()))
        bookmarked = True
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        bookmarked = PostBookmark.query.filter_by(user_id=current_user.id, post_id=post_id).first() is not None

    return jsonify({'ok': True, 'post_id': post_id, 'bookmarked': bookmarked})


@bp.route('/api/social/follow/<int:target_user_id>', methods=['POST'])
@login_required
def api_toggle_follow(target_user_id):
    if not check_rate_limit('social_follow', str(current_user.id), limit=40, window_sec=300):
        return jsonify({'ok': False, 'error': 'ทำรายการถี่เกินไป กรุณารอสักครู่'}), 429
    if target_user_id == current_user.id:
        return jsonify({'ok': False, 'error': 'Cannot follow yourself'}), 400

    target = db.session.get(User, target_user_id)
    if target is None or not _is_user_active(target):
        return jsonify({'ok': False, 'error': 'User not found'}), 404
    if _is_profile_private_for(target, current_user) or _is_blocked_between(current_user.id, target_user_id):
        return jsonify({'ok': False, 'error': 'Cannot follow a private or blocked account'}), 403

    existing = UserFollow.query.filter_by(
        follower_id=current_user.id,
        following_id=target_user_id,
    ).first()

    if existing:
        db.session.delete(existing)
        following = False
    else:
        db.session.add(UserFollow(
            follower_id=current_user.id,
            following_id=target_user_id,
            created_at=_utcnow(),
        ))
        _create_notification(
            target_user_id,
            current_user,
            'FOLLOW',
            message=f'{current_user.public_name} เริ่มติดตามคุณแล้ว',
        )
        following = True

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        following = UserFollow.query.filter_by(follower_id=current_user.id, following_id=target_user_id).first() is not None

    followers_count = UserFollow.query.filter_by(following_id=target_user_id).count()
    return jsonify({
        'ok': True,
        'target_user_id': target_user_id,
        'following': following,
        'followers_count': followers_count,
    })


@bp.route('/api/social/block/<int:target_user_id>', methods=['POST'])
@login_required
def api_toggle_block(target_user_id):
    if not check_rate_limit('social_block', str(current_user.id), limit=20, window_sec=300):
        return jsonify({'ok': False, 'error': 'ทำรายการถี่เกินไป กรุณารอสักครู่'}), 429
    if target_user_id == current_user.id:
        return jsonify({'ok': False, 'error': 'Cannot block yourself'}), 400

    target = db.session.get(User, target_user_id)
    if target is None:
        return jsonify({'ok': False, 'error': 'User not found'}), 404

    existing = UserBlock.query.filter_by(blocker_id=current_user.id, blocked_id=target_user_id).first()
    if existing:
        db.session.delete(existing)
        blocked = False
    else:
        db.session.add(UserBlock(blocker_id=current_user.id, blocked_id=target_user_id, created_at=_utcnow()))
        # Remove mutual follow edges
        UserFollow.query.filter(
            or_(
                (UserFollow.follower_id == current_user.id) & (UserFollow.following_id == target_user_id),
                (UserFollow.follower_id == target_user_id) & (UserFollow.following_id == current_user.id),
            )
        ).delete(synchronize_session=False)
        blocked = True

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        blocked = UserBlock.query.filter_by(blocker_id=current_user.id, blocked_id=target_user_id).first() is not None

    return jsonify({'ok': True, 'target_user_id': target_user_id, 'blocked': blocked})


@bp.route('/api/social/report', methods=['POST'])
@login_required
def api_create_report():
    if not check_rate_limit('social_report', str(current_user.id), limit=10, window_sec=600):
        return jsonify({'ok': False, 'error': 'ส่งรายงานถี่เกินไป กรุณารอสักครู่'}), 429
    data = _get_payload()
    target_type = str(data.get('target_type') or '').strip().upper()
    if target_type not in ('POST', 'COMMENT', 'USER'):
        return jsonify({'ok': False, 'error': 'Invalid target_type'}), 400
    try:
        target_id = int(data.get('target_id') or 0)
    except (ValueError, TypeError):
        target_id = 0
    if target_id <= 0:
        return jsonify({'ok': False, 'error': 'Invalid target_id'}), 400
    if target_type == 'POST' and db.session.get(SocialPost, target_id) is None:
        return jsonify({'ok': False, 'error': 'ไม่พบโพสต์ที่รายงาน'}), 404
    if target_type == 'COMMENT' and db.session.get(PostComment, target_id) is None:
        return jsonify({'ok': False, 'error': 'ไม่พบความคิดเห็นที่รายงาน'}), 404
    if target_type == 'USER' and db.session.get(User, target_id) is None:
        return jsonify({'ok': False, 'error': 'ไม่พบผู้ใช้ที่รายงาน'}), 404
    existing = ContentReport.query.filter_by(
        reporter_id=current_user.id,
        target_type=target_type,
        target_id=target_id,
        status='OPEN',
    ).first()
    if existing:
        return jsonify({'ok': True, 'report_id': existing.id, 'duplicate': True}), 200
    reason = str(data.get('reason') or 'สแปมหรือเนื้อหาไม่เหมาะสม').strip()[:255]

    report = ContentReport(
        reporter_id=current_user.id,
        target_type=target_type,
        target_id=target_id,
        reason=reason,
        status='OPEN',
        created_at=_utcnow(),
    )
    db.session.add(report)
    db.session.commit()
    try:
        from app.notify import notify_admins
        notify_admins(
            'REPORT',
            f'มีรายงานเนื้อหาใหม่ ({target_type} #{target_id}): {reason[:80]}',
            target_url='/admin#reports',
            actor_id=current_user.id,
        )
    except Exception:
        pass
    return jsonify({'ok': True, 'report_id': report.id}), 201


_NOTIF_CATEGORIES = {
    'bot': ('BOT_TRADE', 'BOT_EVENT', 'BOT_CLONE', 'APPROVAL', 'SYSTEM'),
    'social': ('REACT', 'COMMENT', 'FOLLOW', 'MENTION', 'BOT_REVIEW'),
    'admin': ('NEW_USER', 'CONTACT_MSG', 'NEW_TESTER', 'REPORT'),
}


def _serialize_notification_row(n, viewer_id):
    actor = n.actor
    target_url = (getattr(n, 'target_url', '') or '').strip()
    if not target_url:
        if n.notif_type == 'FOLLOW' and actor:
            target_url = f'/u/{actor.username}'
        elif n.notif_type in ('BOT_TRADE', 'BOT_EVENT'):
            target_url = '/bot'
        elif n.notif_type == 'APPROVAL':
            target_url = '/dashboard'
        elif n.notif_type == 'NEW_USER':
            target_url = '/admin#approvals'
        elif n.notif_type == 'CONTACT_MSG':
            target_url = '/admin#inbox'
        elif n.notif_type == 'NEW_TESTER':
            target_url = '/admin#testers'
        elif n.notif_type == 'REPORT':
            target_url = '/admin#reports'
        elif n.post_id:
            target_url = f'/community?post={n.post_id}'
        else:
            target_url = '/community'
    return {
        'id': n.id,
        'notif_type': n.notif_type,
        'post_id': n.post_id,
        'message': n.message,
        'url': target_url,
        'is_read': bool(n.is_read),
        'created_at': _time_ago(n.created_at),
        'created_at_bkk': _format_bkk(n.created_at),
        'actor': serialize_user_mini(actor, viewer_id=viewer_id) if actor else None,
    }


@bp.route('/api/social/notifications', methods=['GET'])
@login_required
def api_list_notifications():
    category = (request.args.get('category') or 'all').strip().lower()
    try:
        limit = max(1, min(50, int(request.args.get('limit', 20))))
    except (TypeError, ValueError):
        limit = 20
    try:
        since_id = int(request.args.get('since_id', 0))
    except (TypeError, ValueError):
        since_id = 0

    q = SocialNotification.query.options(joinedload(SocialNotification.actor)).filter_by(user_id=current_user.id)
    if category == 'admin' and not getattr(current_user, 'is_admin', False):
        return jsonify({'ok': True, 'notifications': [], 'unread_count': 0, 'latest_id': 0})
    if category in _NOTIF_CATEGORIES:
        q = q.filter(SocialNotification.notif_type.in_(_NOTIF_CATEGORIES[category]))
    if since_id > 0:
        q = q.filter(SocialNotification.id > since_id)

    notifs = q.order_by(SocialNotification.id.desc()).limit(limit).all()
    unread_count = SocialNotification.query.filter_by(user_id=current_user.id, is_read=False).count()
    items = [_serialize_notification_row(n, current_user.id) for n in notifs]
    latest_id = items[0]['id'] if items else 0
    return jsonify({'ok': True, 'notifications': items, 'unread_count': unread_count, 'latest_id': latest_id})


@bp.route('/api/notifications/unread', methods=['GET'])
@login_required
def api_notifications_unread():
    try:
        since_id = int(request.args.get('since_id', 0))
    except (TypeError, ValueError):
        since_id = 0
    unread_count = SocialNotification.query.filter_by(user_id=current_user.id, is_read=False).count()
    latest_row = (
        SocialNotification.query.options(joinedload(SocialNotification.actor))
        .filter_by(user_id=current_user.id)
        .order_by(SocialNotification.id.desc())
        .first()
    )
    latest_id = latest_row.id if latest_row else 0
    latest_payload = None
    if latest_row and (since_id == 0 or latest_row.id > since_id):
        latest_payload = _serialize_notification_row(latest_row, current_user.id)
    return jsonify({
        'ok': True,
        'unread_count': unread_count,
        'latest_id': latest_id,
        'latest': latest_payload,
    })


@bp.route('/api/notifications/test', methods=['POST'])
@login_required
def api_notifications_test():
    if not check_rate_limit('notif_test', str(current_user.id), limit=5, window_sec=300):
        return jsonify({'ok': False, 'error': 'ส่งแจ้งเตือนทดสอบถี่เกินไป กรุณารอสักครู่'}), 429
    from app.notify import notify_user
    row = notify_user(
        current_user.id,
        'SYSTEM',
        'ทดสอบการแจ้งเตือนแถบบน Android / ในแอป สำเร็จแล้ว!',
        target_url='/dashboard',
    )
    unread_count = SocialNotification.query.filter_by(user_id=current_user.id, is_read=False).count()
    payload = _serialize_notification_row(row, current_user.id) if row else None
    return jsonify({'ok': bool(row), 'notification': payload, 'unread_count': unread_count})


@bp.route('/api/social/notifications/read', methods=['POST'])
@login_required
def api_mark_notifications_read():
    SocialNotification.query.filter_by(user_id=current_user.id, is_read=False).update({'is_read': True})
    db.session.commit()
    return jsonify({'ok': True, 'unread_count': 0})


@bp.route('/api/social/notifications/<int:notif_id>/read', methods=['POST'])
@login_required
def api_mark_single_notification_read(notif_id):
    row = SocialNotification.query.filter_by(id=notif_id, user_id=current_user.id).first()
    if row is None:
        unread_count = SocialNotification.query.filter_by(user_id=current_user.id, is_read=False).count()
        return jsonify({'ok': False, 'error': 'Notification not found', 'unread_count': unread_count}), 404
    if not row.is_read:
        row.is_read = True
        db.session.commit()
    unread_count = SocialNotification.query.filter_by(user_id=current_user.id, is_read=False).count()
    return jsonify({'ok': True, 'id': row.id, 'unread_count': unread_count})


@bp.route('/api/social/users/<int:user_id>/connections', methods=['GET'])
def api_user_connections(user_id):
    viewer = _viewer_user()
    viewer_id = viewer.id if viewer else None
    target = db.session.get(User, user_id)
    if target is None or (not _is_user_active(target) and not (viewer and viewer.is_admin)):
        return jsonify({'ok': False, 'error': 'User not found'}), 404
    if _is_profile_private_for(target, viewer) or (viewer_id and _is_blocked_between(viewer_id, target.id)):
        return jsonify({'ok': False, 'error': 'Profile is private'}), 403

    conn_type = (request.args.get('type') or 'followers').strip().lower()
    if conn_type not in ('followers', 'following'):
        conn_type = 'followers'

    following_ids = set()
    if viewer_id:
        following_ids = {
            row[0] for row in db.session.query(UserFollow.following_id).filter_by(follower_id=viewer_id).all()
        }

    if conn_type == 'followers':
        rows = (
            db.session.query(User)
            .join(UserFollow, UserFollow.follower_id == User.id)
            .filter(UserFollow.following_id == target.id)
            .filter((User.is_active_account == True) | (User.is_active_account == None))  # noqa: E711, E712
            .order_by(UserFollow.created_at.desc())
            .limit(50)
            .all()
        )
    else:
        rows = (
            db.session.query(User)
            .join(UserFollow, UserFollow.following_id == User.id)
            .filter(UserFollow.follower_id == target.id)
            .filter((User.is_active_account == True) | (User.is_active_account == None))  # noqa: E711, E712
            .order_by(UserFollow.created_at.desc())
            .limit(50)
            .all()
        )

    users = [serialize_user_mini(u, viewer_id=viewer_id, following_ids=following_ids) for u in rows]
    return jsonify({'ok': True, 'type': conn_type, 'users': users})


@bp.route('/api/profile/update', methods=['POST'])
@login_required
def api_update_profile():
    if not check_rate_limit('profile_update', str(current_user.id), limit=15, window_sec=300):
        return jsonify({'ok': False, 'error': 'อัปเดตโปรไฟล์ถี่เกินไป กรุณารอสักครู่'}), 429
    data = _get_payload()

    if 'display_name' in data:
        current_user.display_name = str(data.get('display_name') or '').strip()[:80]
    if 'bio' in data:
        current_user.bio = str(data.get('bio') or '').strip()[:280]
    if 'trading_style' in data:
        style = str(data.get('trading_style') or '').strip()[:48]
        current_user.trading_style = style or 'Smart DCA'
    if 'location' in data:
        current_user.location = str(data.get('location') or '').strip()[:64]
    if 'avatar_color' in data:
        color = str(data.get('avatar_color') or '').strip()
        if _HEX_COLOR_RE.match(color):
            current_user.avatar_color = color
    if 'cover_theme' in data:
        theme = str(data.get('cover_theme') or '').strip().lower()
        if theme in VALID_COVER_THEMES:
            current_user.cover_theme = theme
    if 'is_public_profile' in data:
        current_user.is_public_profile = _parse_bool(data.get('is_public_profile'), default=bool(current_user.is_public_profile))

    db.session.commit()

    return jsonify({
        'ok': True,
        'profile': serialize_user_mini(current_user, viewer_id=current_user.id),
    })


@bp.route('/api/social/posts/<int:post_id>/review', methods=['POST'])
@login_required
def api_review_shared_bot(post_id):
    if not check_rate_limit('bot_review', str(current_user.id), limit=30, window_sec=300):
        return jsonify({'ok': False, 'error': 'รีวิวถี่เกินไป กรุณารอสักครู่'}), 429
    post = db.session.get(SocialPost, post_id)
    if not post or not _is_user_active(post.user):
        return jsonify({'ok': False, 'error': 'ไม่พบโพสต์'}), 404
    if _is_profile_private_for(post.user, current_user) or _is_blocked_between(current_user.id, post.user_id):
        return jsonify({'ok': False, 'error': 'Permission denied'}), 403
    if not _parse_shared_strategy(getattr(post, 'shared_strategy_json', '')):
        return jsonify({'ok': False, 'error': 'รีวิวได้เฉพาะโพสต์ที่แชร์บอท'}), 400
    if post.user_id == current_user.id:
        return jsonify({'ok': False, 'error': 'รีวิวบอทของตัวเองไม่ได้'}), 400
    data = _get_payload()
    try:
        rating = int(data.get('rating') or 0)
    except (TypeError, ValueError):
        rating = 0
    if rating < 1 or rating > 5:
        return jsonify({'ok': False, 'error': 'ให้คะแนน 1 ถึง 5 ดาว'}), 400
    comment = str(data.get('comment') or '').strip()[:280]
    row = BotReview.query.filter_by(user_id=current_user.id, post_id=post.id).first()
    if row:
        row.rating = rating
        row.comment = comment
    else:
        row = BotReview(user_id=current_user.id, post_id=post.id, rating=rating, comment=comment)
        db.session.add(row)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        row = BotReview.query.filter_by(user_id=current_user.id, post_id=post.id).first()
        if row:
            row.rating = rating
            row.comment = comment
            db.session.commit()
        else:
            return jsonify({'ok': False, 'error': 'ไม่สามารถบันทึกรีวิวได้ กรุณาลองใหม่'}), 409
    try:
        from app.notify import notify_user
        notify_user(
            post.user_id,
            'BOT_REVIEW',
            f'{current_user.public_name} ให้ {rating} ดาวกับบอทที่คุณแชร์',
            post_id=post.id,
            actor_id=current_user.id,
            target_url=f'/community?post={post.id}',
        )
    except Exception:
        pass
    return jsonify({'ok': True, **_review_summary(post, current_user)})
