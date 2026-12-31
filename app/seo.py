"""SEO endpoints: /robots.txt and /sitemap.xml."""

from datetime import datetime
from flask import Blueprint, Response, request

bp = Blueprint('seo', __name__)

PUBLIC_PATHS = [
    ('/login', 'daily', '1.0'),
    ('/register', 'weekly', '0.9'),
    ('/download', 'weekly', '0.9'),
    ('/pricing', 'monthly', '0.5'),
    ('/contact', 'monthly', '0.7'),
    ('/community', 'daily', '0.8'),
]


@bp.route('/robots.txt')
def robots_txt():
    base_url = request.url_root.rstrip('/')
    lines = [
        'User-agent: *',
        'Allow: /login',
        'Allow: /register',
        'Allow: /download',
        'Allow: /pricing',
        'Allow: /contact',
        'Allow: /community',
        'Allow: /u/',
        'Disallow: /admin',
        'Disallow: /api/',
        'Disallow: /dashboard',
        'Disallow: /bot',
        'Disallow: /settings',
        f'Sitemap: {base_url}/sitemap.xml',
        '',
    ]
    return Response('\n'.join(lines), mimetype='text/plain; charset=utf-8')


@bp.route('/sitemap.xml')
def sitemap_xml():
    from app.models import User

    base_url = request.url_root.rstrip('/')
    today = datetime.utcnow().strftime('%Y-%m-%d')
    url_entries = []
    for path, freq, priority in PUBLIC_PATHS:
        url_entries.append(
            f'  <url>\n'
            f'    <loc>{base_url}{path}</loc>\n'
            f'    <lastmod>{today}</lastmod>\n'
            f'    <changefreq>{freq}</changefreq>\n'
            f'    <priority>{priority}</priority>\n'
            f'  </url>'
        )

    # Dynamically include active, public member profiles (/u/<username>)
    try:
        public_users = (
            User.query.filter(
                (User.is_public_profile == True) | (User.is_public_profile == None),  # noqa: E711, E712
                (User.is_active_account == True) | (User.is_active_account == None),  # noqa: E711, E712
            )
            .limit(200)
            .all()
        )
        for u in public_users:
            url_entries.append(
                f'  <url>\n'
                f'    <loc>{base_url}/u/{u.username}</loc>\n'
                f'    <lastmod>{today}</lastmod>\n'
                f'    <changefreq>weekly</changefreq>\n'
                f'    <priority>0.6</priority>\n'
                f'  </url>'
            )
    except Exception:
        pass

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + '\n'.join(url_entries)
        + '\n</urlset>\n'
    )
    return Response(xml, mimetype='application/xml; charset=utf-8')
