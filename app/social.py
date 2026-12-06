"""
Social Trading Community & Facebook-Style Member Profile Blueprint.

Routes:
- GET  /community                          : Social Trading Feed
- GET  /profile                            : Redirect to /u/<current_user.username>
- GET  /u/<username>                       : Facebook-style Member Profile page
- POST /api/social/posts                   : Create a post (JSON)
- POST /api/social/posts/<id>/delete       : Delete a post (owner or admin)
- POST /api/social/posts/<id>/react        : Toggle / switch multi-emotion reaction
- POST /api/social/posts/<id>/comment      : Add a comment to a post
- POST /api/social/comments/<id>/delete    : Delete a comment (owner or admin)
- POST /api/social/follow/<target_user_id> : Toggle follow / unfollow
- POST /api/profile/update                 : Update current user's profile
"""

from collections import Counter
from datetime import datetime
import re
from flask import Blueprint, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.orm import joinedload, selectinload

from app import db
from app.auth import check_rate_limit
from app.models import PostComment, PostReaction, SocialPost, TradeSettings, User, UserFollow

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
    '#007AFF', '#34C759', '#FF9500', '#AF52DE', '#FF3B30',
    '#5856D6', '#0EA5E9', '#14B8A6', '#F43F5E', '#1E293B',
)
POPULAR_SYMBOLS = ['BTC_THB', 'ETH_THB', 'SOL_THB', 'XRP_THB', 'ADA_THB', 'KUB_THB', 'DOGE_THB', 'USDT_THB']
POPULAR_STRATEGIES = ['DCA', 'REBALANCE', 'VALUE_AVG', 'RSI', 'TREND_EMA', 'GRID', 'BREAKOUT', 'MOMENTUM', 'LLM_AI']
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
    diff = max(0, int((datetime.utcnow() - dt).total_seconds()))
    if diff < 60:
        return 'เมื่อสักครู่'
    if diff < 3600:
        return f'{diff // 60} นาทีที่แล้ว'
    if diff < 86400:
        return f'{diff // 3600} ชม. ที่แล้ว'
    if diff < 86400 * 7:
        return f'{diff // 86400} วันที่แล้ว'
    return dt.strftime('%d/%m/%Y')


def serialize_user_mini(user: User, viewer_id=None, following_ids=None) -> dict:
    return {
        'id': user.id,
        'username': user.username,
        'display_name': (user.display_name or '').strip(),
        'public_name': user.public_name,
        'avatar_color': user.avatar_color or '#007AFF',
        'avatar_initials': user.avatar_initials,
        'cover_theme': user.cover_theme or 'ocean',
        'trading_style': user.trading_style or 'Smart DCA',
        'location': user.location or '',
        'bio': user.bio or '',
        'plan': (user.plan or 'TRIAL').upper(),
        'is_admin': bool(user.is_admin),
        'is_public_profile': True if user.is_public_profile is None else bool(user.is_public_profile),
        'profile_url': f'/u/{user.username}',
        'is_following': (user.id in following_ids) if following_ids is not None else False,
        'is_self': (viewer_id == user.id) if viewer_id is not None else False,
    }


def serialize_comment(comment: PostComment, viewer=None) -> dict:
    viewer_id = viewer.id if viewer else None
    return {
        'id': comment.id,
        'post_id': comment.post_id,
        'user_id': comment.user_id,
        'author': serialize_user_mini(comment.user, viewer_id=viewer_id),
        'content': comment.content,
        'created_at': comment.created_at.strftime('%d/%m/%Y %H:%M') if comment.created_at else '',
        'created_at_iso': comment.created_at.isoformat() if comment.created_at else '',
        'time_ago': _time_ago(comment.created_at),
        'can_delete': bool(viewer and (viewer.id == comment.user_id or viewer.is_admin)),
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


def serialize_post(post: SocialPost, viewer=None, following_ids=None) -> dict:
    viewer_id = viewer.id if viewer else None
    counts, total_reactions, top_emotions, my_reaction = _compute_reaction_summary(post, viewer=viewer)
    sorted_comments = sorted(post.comments, key=lambda c: c.created_at or datetime.min)
    serialized_comments = [serialize_comment(c, viewer=viewer) for c in sorted_comments]

    return {
        'id': post.id,
        'user_id': post.user_id,
        'author': serialize_user_mini(post.user, viewer_id=viewer_id, following_ids=following_ids),
        'content': post.content,
        'symbol_tag': post.symbol_tag or '',
        'sentiment': (post.sentiment or 'NEUTRAL').upper(),
        'strategy_tag': post.strategy_tag or '',
        'is_pinned': bool(post.is_pinned),
        'created_at': post.created_at.strftime('%d/%m/%Y %H:%M') if post.created_at else '',
        'created_at_iso': post.created_at.isoformat() if post.created_at else '',
        'time_ago': _time_ago(post.created_at),
        'reaction_counts': counts,
        'total_reactions': total_reactions,
        'top_emotions': top_emotions,
        'my_reaction': my_reaction,
        'comments': serialized_comments,
        'comments_count': len(serialized_comments),
        'can_delete': bool(viewer and (viewer.id == post.user_id or viewer.is_admin)),
    }


def _build_top_traders(viewer_id: int, following_ids: set, limit: int = 6) -> list:
    users = User.query.filter(
        (User.is_active_account == True) | (User.is_active_account == None)  # noqa: E711, E712
    ).all()

    post_counts = Counter(row[0] for row in db.session.query(SocialPost.user_id).all())
    follower_counts = Counter(row[0] for row in db.session.query(UserFollow.following_id).all())
    active_bot_counts = Counter(
        row[0] for row in db.session.query(TradeSettings.user_id).filter_by(is_active=True).all()
    )

    ranked = []
    for u in users:
        if u.is_public_profile is False and u.id != viewer_id:
            continue
        p_cnt = post_counts.get(u.id, 0)
        f_cnt = follower_counts.get(u.id, 0)
        b_cnt = active_bot_counts.get(u.id, 0)
        score = f_cnt * 3 + p_cnt * 2 + b_cnt
        item = serialize_user_mini(u, viewer_id=viewer_id, following_ids=following_ids)
        item['posts_count'] = p_cnt
        item['followers_count'] = f_cnt
        item['active_bots_count'] = b_cnt
        item['score'] = score
        ranked.append(item)

    ranked.sort(key=lambda x: (-x['score'], -x['followers_count'], -x['posts_count'], x['id']))
    return ranked[:limit]


# ==========================================
# PAGE ROUTES
# ==========================================

@bp.route('/community')
@login_required
def community():
    active_filter = (request.args.get('filter') or 'all').strip().lower()
    if active_filter not in ('all', 'following', 'bullish', 'top'):
        active_filter = 'all'
    active_symbol = (request.args.get('symbol') or '').strip().upper()[:20]

    following_ids = {
        row[0] for row in db.session.query(UserFollow.following_id).filter_by(follower_id=current_user.id).all()
    }

    q = SocialPost.query.options(
        joinedload(SocialPost.user),
        selectinload(SocialPost.reactions),
        selectinload(SocialPost.comments).joinedload(PostComment.user),
    )
    if active_symbol:
        q = q.filter(SocialPost.symbol_tag == active_symbol)
    if active_filter == 'following':
        allowed_ids = following_ids | {current_user.id}
        q = q.filter(SocialPost.user_id.in_(allowed_ids))
    elif active_filter == 'bullish':
        q = q.filter(SocialPost.sentiment == 'BULLISH')

    raw_posts = q.order_by(SocialPost.is_pinned.desc(), SocialPost.created_at.desc()).limit(80).all()
    posts = [serialize_post(p, viewer=current_user, following_ids=following_ids) for p in raw_posts]

    if active_filter == 'top':
        posts.sort(
            key=lambda p: (-(p['total_reactions'] + p['comments_count'] * 2), -p['id'])
        )
    posts = posts[:60]

    # Trending symbols from recent posts
    sym_rows = db.session.query(SocialPost.symbol_tag).filter(SocialPost.symbol_tag != '').all()
    sym_counter = Counter(r[0].upper() for r in sym_rows if r[0])
    trending_symbols = [{'symbol': sym, 'count': cnt} for sym, cnt in sym_counter.most_common(6)]

    # Community overview stats
    total_posts = SocialPost.query.count()
    bullish_posts = SocialPost.query.filter_by(sentiment='BULLISH').count()
    total_members = User.query.count()
    bullish_pct = round((bullish_posts / total_posts) * 100) if total_posts > 0 else 0

    top_traders = _build_top_traders(current_user.id, following_ids, limit=6)

    return render_template(
        'community.html',
        posts=posts,
        active_filter=active_filter,
        active_symbol=active_symbol,
        top_traders=top_traders,
        trending_symbols=trending_symbols,
        popular_symbols=POPULAR_SYMBOLS,
        popular_strategies=POPULAR_STRATEGIES,
        emotion_meta=EMOTION_META,
        valid_emotions=VALID_EMOTIONS,
        community_stats={
            'total_posts': total_posts,
            'total_members': total_members,
            'bullish_pct': bullish_pct,
        },
        current_profile=serialize_user_mini(current_user, viewer_id=current_user.id, following_ids=following_ids),
    )


@bp.route('/profile')
@login_required
def my_profile():
    return redirect(url_for('social.member_profile', username=current_user.username))


@bp.route('/u/<username>')
@login_required
def member_profile(username):
    profile_user = User.query.filter_by(username=username).first_or_404()
    is_own_profile = (current_user.id == profile_user.id)

    following_ids = {
        row[0] for row in db.session.query(UserFollow.following_id).filter_by(follower_id=current_user.id).all()
    }
    is_following = profile_user.id in following_ids

    followers_count = UserFollow.query.filter_by(following_id=profile_user.id).count()
    following_count = UserFollow.query.filter_by(follower_id=profile_user.id).count()
    posts_count = SocialPost.query.filter_by(user_id=profile_user.id).count()
    active_bots_count = TradeSettings.query.filter_by(user_id=profile_user.id, is_active=True).count()
    total_bots_count = TradeSettings.query.filter_by(user_id=profile_user.id).count()

    profile_private = (
        not is_own_profile
        and not current_user.is_admin
        and (profile_user.is_public_profile is False)
    )

    if profile_private:
        posts = []
    else:
        raw_posts = (
            SocialPost.query.options(
                joinedload(SocialPost.user),
                selectinload(SocialPost.reactions),
                selectinload(SocialPost.comments).joinedload(PostComment.user),
            )
            .filter_by(user_id=profile_user.id)
            .order_by(SocialPost.is_pinned.desc(), SocialPost.created_at.desc())
            .limit(60)
            .all()
        )
        posts = [serialize_post(p, viewer=current_user, following_ids=following_ids) for p in raw_posts]

    profile_data = serialize_user_mini(profile_user, viewer_id=current_user.id, following_ids=following_ids)
    joined_date = profile_user.created_at.strftime('%b %Y') if profile_user.created_at else 'Member'

    return render_template(
        'profile.html',
        profile_user=profile_user,
        profile=profile_data,
        stats={
            'followers': followers_count,
            'following': following_count,
            'posts': posts_count,
            'active_bots': active_bots_count,
            'total_bots': total_bots_count,
        },
        is_own_profile=is_own_profile,
        is_following=is_following,
        profile_private=profile_private,
        joined_date=joined_date,
        posts=posts,
        popular_symbols=POPULAR_SYMBOLS,
        popular_strategies=POPULAR_STRATEGIES,
        trading_styles=TRADING_STYLES,
        cover_themes=VALID_COVER_THEMES,
        avatar_colors=AVATAR_COLORS,
        emotion_meta=EMOTION_META,
        valid_emotions=VALID_EMOTIONS,
    )


# ==========================================
# AJAX JSON APIs (CSRF-protected)
# ==========================================

@bp.route('/api/social/posts', methods=['POST'])
@login_required
def api_create_post():
    if not check_rate_limit('social_post', str(current_user.id), limit=20, window_sec=300):
        return jsonify({'ok': False, 'error': 'Posting too fast. Please wait a moment.'}), 429
    data = _get_payload()
    content = str(data.get('content') or '').strip()
    if not content:
        return jsonify({'ok': False, 'error': 'Post content cannot be empty'}), 400
    if len(content) > 2000:
        return jsonify({'ok': False, 'error': 'Post content exceeds 2000 characters'}), 400

    symbol_tag = str(data.get('symbol_tag') or '').strip().upper()[:20]
    sentiment = str(data.get('sentiment') or 'NEUTRAL').strip().upper()
    if sentiment not in VALID_SENTIMENTS:
        sentiment = 'NEUTRAL'
    strategy_tag = str(data.get('strategy_tag') or '').strip().upper()[:24]

    post = SocialPost(
        user_id=current_user.id,
        content=content,
        symbol_tag=symbol_tag,
        sentiment=sentiment,
        strategy_tag=strategy_tag,
        created_at=datetime.utcnow(),
    )
    db.session.add(post)
    db.session.commit()

    return jsonify({
        'ok': True,
        'post': serialize_post(post, viewer=current_user, following_ids=set()),
    }), 201


@bp.route('/api/social/posts/<int:post_id>/delete', methods=['POST'])
@login_required
def api_delete_post(post_id):
    post = db.session.get(SocialPost, post_id)
    if post is None:
        return jsonify({'ok': False, 'error': 'Post not found'}), 404
    if post.user_id != current_user.id and not current_user.is_admin:
        return jsonify({'ok': False, 'error': 'Permission denied'}), 403

    db.session.delete(post)
    db.session.commit()
    return jsonify({'ok': True, 'deleted_post_id': post_id})


@bp.route('/api/social/posts/<int:post_id>/react', methods=['POST'])
@login_required
def api_react_post(post_id):
    post = db.session.get(SocialPost, post_id)
    if post is None:
        return jsonify({'ok': False, 'error': 'Post not found'}), 404

    data = _get_payload()
    emotion = str(data.get('emotion') or '').strip().upper()
    if emotion not in VALID_EMOTIONS:
        return jsonify({'ok': False, 'error': f'Invalid emotion. Must be one of: {", ".join(VALID_EMOTIONS)}'}), 400

    existing = PostReaction.query.filter_by(post_id=post_id, user_id=current_user.id).first()
    if existing:
        if existing.emotion == emotion:
            db.session.delete(existing)
        else:
            existing.emotion = emotion
            existing.created_at = datetime.utcnow()
    else:
        db.session.add(PostReaction(
            post_id=post_id,
            user_id=current_user.id,
            emotion=emotion,
            created_at=datetime.utcnow(),
        ))
    db.session.commit()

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
        return jsonify({'ok': False, 'error': 'Commenting too fast. Please wait a moment.'}), 429
    post = db.session.get(SocialPost, post_id)
    if post is None:
        return jsonify({'ok': False, 'error': 'Post not found'}), 404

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
        created_at=datetime.utcnow(),
    )
    db.session.add(comment)
    db.session.commit()

    comments_count = PostComment.query.filter_by(post_id=post_id).count()
    return jsonify({
        'ok': True,
        'comment': serialize_comment(comment, viewer=current_user),
        'comments_count': comments_count,
    }), 201


@bp.route('/api/social/comments/<int:comment_id>/delete', methods=['POST'])
@login_required
def api_delete_comment(comment_id):
    comment = db.session.get(PostComment, comment_id)
    if comment is None:
        return jsonify({'ok': False, 'error': 'Comment not found'}), 404
    if comment.user_id != current_user.id and not current_user.is_admin:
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


@bp.route('/api/social/follow/<int:target_user_id>', methods=['POST'])
@login_required
def api_toggle_follow(target_user_id):
    if target_user_id == current_user.id:
        return jsonify({'ok': False, 'error': 'Cannot follow yourself'}), 400

    target = db.session.get(User, target_user_id)
    if target is None:
        return jsonify({'ok': False, 'error': 'User not found'}), 404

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
            created_at=datetime.utcnow(),
        ))
        following = True

    db.session.commit()
    followers_count = UserFollow.query.filter_by(following_id=target_user_id).count()

    return jsonify({
        'ok': True,
        'target_user_id': target_user_id,
        'following': following,
        'followers_count': followers_count,
    })


@bp.route('/api/profile/update', methods=['POST'])
@login_required
def api_update_profile():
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
        current_user.is_public_profile = _parse_bool(data.get('is_public_profile'), default=True)

    db.session.commit()

    return jsonify({
        'ok': True,
        'profile': serialize_user_mini(current_user, viewer_id=current_user.id),
    })
