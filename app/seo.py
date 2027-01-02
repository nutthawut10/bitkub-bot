"""SEO endpoints and helpers for search, social, and AI crawlers."""

from datetime import datetime
from urllib.parse import quote
from xml.sax.saxutils import escape

from flask import Blueprint, Response, request

from app.brand import APP_BRAND, APP_NAME, APP_TAGLINE

bp = Blueprint('seo', __name__)

SITE_NAME = APP_NAME
DEFAULT_DESCRIPTION = (
    f'{APP_BRAND} — {APP_TAGLINE} '
    'พร้อม Groq AI, กองทุน Rebalance, Smart DCA, Grid Bot, กฎบอทที่ออกแบบเอง และพอร์ตจำลอง ฿100,000'
)

PUBLIC_PAGES = [
    ('/', 'daily', '1.0'),
    ('/register', 'weekly', '0.9'),
    ('/download', 'weekly', '0.9'),
    ('/community', 'daily', '0.8'),
    ('/pricing', 'monthly', '0.7'),
    ('/contact', 'monthly', '0.7'),
    ('/terms', 'yearly', '0.4'),
    ('/privacy', 'yearly', '0.4'),
]

# Search, social preview, and AI crawlers that should see the same public rules.
CRAWLER_AGENTS = [
    '*',
    'Googlebot',
    'Googlebot-Image',
    'Googlebot-News',
    'Google-InspectionTool',
    'Storebot-Google',
    'Bingbot',
    'BingPreview',
    'Slurp',
    'DuckDuckBot',
    'DuckAssistBot',
    'Baiduspider',
    'YandexBot',
    'YandexImages',
    'Applebot',
    'facebookexternalhit',
    'Facebot',
    'Twitterbot',
    'LinkedInBot',
    'Discordbot',
    'Slackbot',
    'TelegramBot',
    'WhatsApp',
    'Pinterestbot',
    'redditbot',
    'GPTBot',
    'ChatGPT-User',
    'OAI-SearchBot',
    'ClaudeBot',
    'anthropic-ai',
    'PerplexityBot',
    'Google-Extended',
    'Applebot-Extended',
    'Amazonbot',
    'Bytespider',
    'CCBot',
    'meta-externalagent',
    'meta-externalfetcher',
    'YouBot',
    'cohere-ai',
]

DISALLOW_PATHS = [
    '/admin',
    '/api/',
    '/dashboard',
    '/bot',
    '/bot-control',
    '/wallets',
    '/settings',
    '/simulation',
    '/smart-trade',
    '/octobot',
    '/profile',
    '/credits',
    '/verify-email',
    '/forgot-password',
    '/reset-password',
    '/logout',
    '/pending',
    '/manual_trade',
    '/paper/',
    '/health',
]


def site_base():
    return request.url_root.rstrip('/')


def absolute_url(path):
    if not path.startswith('/'):
        path = '/' + path
    return site_base() + path


def is_public_path(path):
    if path in {item[0] for item in PUBLIC_PAGES} or path == '/login':
        return True
    if path.startswith('/u/') and path.count('/') == 2 and len(path) > 3:
        return True
    return False


def _profile_is_indexable(path):
    username = path.split('/', 2)[-1].strip()
    if not username:
        return False
    try:
        from app.models import User
        user = User.query.filter_by(username=username).first()
        if user is None:
            return False
        if user.is_active_account is False:
            return False
        return user.is_public_profile is not False
    except Exception:
        try:
            from app import db
            db.session.rollback()
        except Exception:
            pass
        return False


def robots_directive():
    path = request.path or '/'
    if path.startswith('/static/') or path in ('/robots.txt', '/sitemap.xml', '/llms.txt'):
        return None
    if not is_public_path(path):
        return 'noindex, nofollow'
    if path.startswith('/u/') and not _profile_is_indexable(path):
        return 'noindex, nofollow'
    if path == '/community':
        q = (request.args.get('q') or '').strip()
        filt = (request.args.get('filter') or 'all').strip().lower()
        symbol = (request.args.get('symbol') or '').strip()
        if q or symbol or (filt and filt != 'all'):
            return 'noindex, follow'
    return 'index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1'


def canonical_url():
    path = request.path or '/'
    if path == '/login':
        return absolute_url('/')
    if path == '/community':
        post_id = (request.args.get('post') or '').strip()
        if post_id.isdigit():
            return absolute_url('/community') + '?post=' + post_id
        return absolute_url('/community')
    if path.startswith('/u/'):
        return absolute_url(path)
    if path == '/':
        return absolute_url('/')
    return absolute_url(path)


def default_jsonld():
    base = site_base()
    logo = absolute_url('/static/img/icon-512.png')
    image = absolute_url('/static/img/og-banner.png')
    return {
        '@context': 'https://schema.org',
        '@graph': [
            {
                '@type': 'Organization',
                '@id': base + '/#organization',
                'name': SITE_NAME,
                'url': base + '/',
                'logo': logo,
                'image': image,
            },
            {
                '@type': 'WebSite',
                '@id': base + '/#website',
                'name': SITE_NAME,
                'url': base + '/',
                'inLanguage': 'th-TH',
                'publisher': {'@id': base + '/#organization'},
                'potentialAction': {
                    '@type': 'SearchAction',
                    'target': base + '/community?q={search_term_string}',
                    'query-input': 'required name=search_term_string',
                },
            },
            {
                '@type': 'SoftwareApplication',
                '@id': base + '/#app',
                'name': SITE_NAME,
                'applicationCategory': 'FinanceApplication',
                'operatingSystem': 'Web, Android',
                'url': base + '/',
                'image': image,
                'description': DEFAULT_DESCRIPTION,
                'offers': {
                    '@type': 'Offer',
                    'price': '0',
                    'priceCurrency': 'THB',
                    'availability': 'https://schema.org/InStock',
                },
                'publisher': {'@id': base + '/#organization'},
            },
        ],
    }


def _robots_group(agent):
    lines = [f'User-agent: {agent}', 'Allow: /']
    for path, _freq, _pri in PUBLIC_PAGES:
        if path != '/':
            lines.append(f'Allow: {path}')
    lines.append('Allow: /login')
    lines.append('Allow: /u/')
    lines.append('Allow: /static/')
    lines.append('Allow: /llms.txt')
    for path in DISALLOW_PATHS:
        lines.append(f'Disallow: {path}')
    lines.append('')
    return lines


def _url_entry(loc, lastmod, freq, priority):
    return (
        '  <url>\n'
        f'    <loc>{escape(loc)}</loc>\n'
        f'    <lastmod>{escape(lastmod)}</lastmod>\n'
        f'    <changefreq>{escape(freq)}</changefreq>\n'
        f'    <priority>{escape(priority)}</priority>\n'
        '  </url>'
    )


@bp.app_context_processor
def inject_seo():
    try:
        robots = robots_directive() or 'noindex, nofollow'
        canonical = canonical_url()
        jsonld = default_jsonld()
    except Exception:
        robots = 'noindex, nofollow'
        canonical = request.base_url
        jsonld = {'@context': 'https://schema.org', '@type': 'WebSite', 'name': SITE_NAME}
    return {
        'seo_robots': robots,
        'seo_canonical': canonical,
        'seo_jsonld': jsonld,
        'seo_site_name': SITE_NAME,
        'seo_default_description': DEFAULT_DESCRIPTION,
        'seo_og_image': absolute_url('/static/img/og-banner.png') if request else '/static/img/og-banner.png',
    }


@bp.route('/robots.txt')
def robots_txt():
    base_url = site_base()
    lines = [
        '# Stupid Bot crawler policy',
        '# Public pages are open to search, social preview, and AI crawlers.',
        '# Signed-in app, admin, and API paths stay closed.',
        '',
    ]
    for agent in CRAWLER_AGENTS:
        lines.extend(_robots_group(agent))
    lines.append(f'Sitemap: {base_url}/sitemap.xml')
    lines.append(f'# LLM summary: {base_url}/llms.txt')
    lines.append('')
    resp = Response('\n'.join(lines), mimetype='text/plain; charset=utf-8')
    resp.headers['Cache-Control'] = 'public, max-age=3600'
    resp.headers['X-Robots-Tag'] = 'noindex'
    return resp


@bp.route('/sitemap.xml')
def sitemap_xml():
    from app.models import SocialPost, User

    base_url = site_base()
    today = datetime.utcnow().strftime('%Y-%m-%d')
    entries = []
    for path, freq, priority in PUBLIC_PAGES:
        entries.append(_url_entry(base_url + path, today, freq, priority))

    try:
        public_users = (
            User.query.filter(
                (User.is_public_profile == True) | (User.is_public_profile == None),  # noqa: E711, E712
                (User.is_active_account == True) | (User.is_active_account == None),  # noqa: E711, E712
            )
            .order_by(User.id.asc())
            .limit(2000)
            .all()
        )
        for user in public_users:
            username = (user.username or '').strip()
            if not username:
                continue
            lastmod = user.created_at.strftime('%Y-%m-%d') if user.created_at else today
            entries.append(_url_entry(f'{base_url}/u/{quote(username, safe="")}', lastmod, 'weekly', '0.6'))
    except Exception:
        try:
            from app import db
            db.session.rollback()
        except Exception:
            pass

    try:
        posts = (
            SocialPost.query.join(User, SocialPost.user_id == User.id)
            .filter((User.is_public_profile == True) | (User.is_public_profile == None))  # noqa: E711, E712
            .filter((User.is_active_account == True) | (User.is_active_account == None))  # noqa: E711, E712
            .order_by(SocialPost.created_at.desc())
            .limit(1000)
            .all()
        )
        for post in posts:
            lastmod = post.created_at.strftime('%Y-%m-%d') if post.created_at else today
            entries.append(_url_entry(f'{base_url}/community?post={int(post.id)}', lastmod, 'weekly', '0.5'))
    except Exception:
        try:
            from app import db
            db.session.rollback()
        except Exception:
            pass

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + '\n'.join(entries)
        + '\n</urlset>\n'
    )
    resp = Response(xml, mimetype='application/xml; charset=utf-8')
    resp.headers['Cache-Control'] = 'public, max-age=1800'
    return resp


@bp.route('/llms.txt')
def llms_txt():
    base = site_base()
    body = '\n'.join([
        f'# {SITE_NAME}',
        '',
        f'> {DEFAULT_DESCRIPTION}',
        '',
        'Stupid Bot is a free multi-user crypto trading web app for Bitkub THB spot.',
        'Public pages below may be crawled. Signed-in portfolio, bot, wallet, and API pages are private.',
        '',
        '## Public pages',
        f'- [Home]({base}/): product overview and sign in',
        f'- [Register]({base}/register): free signup',
        f'- [Community]({base}/community): public trader posts',
        f'- [Download]({base}/download): Android app and public Gmail tester signup',
        f'- [Pricing]({base}/pricing): free after admin approval',
        f'- [Contact]({base}/contact): support',
        f'- [Terms]({base}/terms)',
        f'- [Privacy]({base}/privacy)',
        '',
        '## Notes for crawlers',
        '- Language: Thai, with English UI available after load',
        '- Do not index /dashboard, /bot, /wallets, /settings, /admin, or /api/',
        f'- Sitemap: {base}/sitemap.xml',
        '',
    ])
    resp = Response(body, mimetype='text/plain; charset=utf-8')
    resp.headers['Cache-Control'] = 'public, max-age=3600'
    return resp


def apply_seo_headers(response):
    directive = robots_directive()
    if directive:
        response.headers['X-Robots-Tag'] = directive
    if request.path in ('/robots.txt', '/sitemap.xml', '/llms.txt'):
        response.headers.setdefault('Cache-Control', 'public, max-age=1800')
    return response
