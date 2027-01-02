"""
Google Play Developer API v3 (androidpublisher/v3) integration for Stupid Bot.

Allows admins to manage Google Play releases, store listing metadata, graphic assets,
and .aab uploads directly from /admin using a Fernet-encrypted Google Service Account JSON
stored in PlatformSetting (zero external Google SDK bloat — uses cryptography + requests).
"""

import base64
import json
import os
import re
import time
from typing import Optional
from urllib.parse import urlparse

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from app.models import get_platform_setting, set_platform_setting

GOOGLE_TOKEN_URI = 'https://oauth2.googleapis.com/token'
_ALLOWED_GOOGLE_TOKEN_HOSTS = {'oauth2.googleapis.com', 'accounts.google.com', 'www.googleapis.com'}
_ANDROID_PKG_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$')


def _safe_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
PLAY_SCOPE = 'https://www.googleapis.com/auth/androidpublisher'
PLAY_API_BASE = 'https://androidpublisher.googleapis.com/androidpublisher/v3/applications'
PLAY_UPLOAD_BASE = 'https://androidpublisher.googleapis.com/upload/androidpublisher/v3/applications'

DEFAULT_PACKAGE_NAME = 'com.quehome.bitkubbot'
DEFAULT_LISTING_TH = {
    'title': 'Stupid Bot — AI Crypto DCA',
    'shortDescription': 'บอทเทรดคริปโต AI, SmartTrade และกระเป๋าแยกบอทสำหรับ Bitkub THB',
    'fullDescription': (
        'Stupid Bot คือแพลตฟอร์มบอทเทรดคริปโตอัตโนมัติและวิเคราะห์พอร์ตสำหรับผู้ใช้งาน Bitkub (THB Spot)\n\n'
        'ฟีเจอร์หลัก:\n'
        '• บอทเทรดอัตโนมัติ 12 กลยุทธ์: Smart DCA พร้อม Safety Orders, Rebalance หลายเหรียญ, CDC Action Zone, '
        'Grid Trading, RSI, EMA Trend, Breakout, Momentum, Groq AI Trader และกฎที่ออกแบบเอง\n'
        '• SmartTrade Terminal: กราฟราคาสดพร้อมเส้น Entry, Split Take-Profit 3 ไม้, Trailing TP, Stop-Loss และเลื่อน SL จุดคุ้มทุนอัตโนมัติ\n'
        '• กระเป๋าแยกบอท (Dedicated Bot Vaults) & ออมอัตโนมัติเข้ากระเป๋า (Wallet DCA): แยกเงินทุนแต่ละบอทและคำนวณต้นทุนกำไรสุทธิรวมค่าธรรมเนียม 0.25%\n'
        '• พอร์ตจำลองฟรี ฿100,000: ทดลองกลยุทธ์ด้วยราคาจริงก่อนเทรดจริง\n'
        '• ผู้ช่วย AI และชุมชนเทรด: ถาม-ตอบ วิเคราะห์เหรียญ และแชร์ไอเดียกับนักเทรด\n\n'
        'หมายเหตุ: Stupid Bot เป็นเครื่องมือซอฟต์แวร์เชื่อมต่อผ่าน API ไม่มีการถือครองเงินทุนของผู้ใช้ และไม่ใช่คำแนะนำการลงทุน'
    ),
}


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def get_playstore_config() -> dict:
    raw_sa = (get_platform_setting('playstore_service_account_json', '') or '').strip()
    pkg = (get_platform_setting('playstore_package_name', DEFAULT_PACKAGE_NAME) or DEFAULT_PACKAGE_NAME).strip()
    track = (get_platform_setting('playstore_default_track', 'internal') or 'internal').strip().lower()
    latest_ver_name = (get_platform_setting('app_latest_version_name', '1.0.3') or '1.0.3').strip()
    latest_ver_code = _safe_int(get_platform_setting('app_latest_version_code', '5'), 5)
    min_ver_code = _safe_int(get_platform_setting('app_min_version_code', '1'), 1)
    release_notes = (get_platform_setting('app_latest_release_notes', '') or '').strip()
    opt_in_url = (
        get_platform_setting(
            'playstore_opt_in_url',
            'https://play.google.com/apps/testing/com.quehome.bitkubbot',
        )
        or 'https://play.google.com/apps/testing/com.quehome.bitkubbot'
    ).strip()

    sa_email = ''
    sa_project = ''
    configured = False
    if raw_sa:
        try:
            parsed = json.loads(raw_sa)
            sa_email = str(parsed.get('client_email') or '')
            sa_project = str(parsed.get('project_id') or '')
            configured = bool(sa_email and parsed.get('private_key'))
        except Exception:
            configured = False

    return {
        'configured': configured,
        'package_name': pkg,
        'default_track': track if track in ('internal', 'alpha', 'beta', 'production') else 'internal',
        'service_account_email': sa_email,
        'project_id': sa_project,
        'latest_version_name': latest_ver_name,
        'latest_version_code': latest_ver_code,
        'min_version_code': min_ver_code,
        'release_notes': release_notes,
        'play_store_url': f'https://play.google.com/store/apps/details?id={pkg}',
        'opt_in_url': opt_in_url,
    }


def save_playstore_config(
    package_name: str,
    default_track: str = 'internal',
    service_account_json: Optional[str] = None,
    latest_version_name: str = '1.0.0',
    latest_version_code: int = 1,
    min_version_code: int = 1,
    release_notes: str = '',
) -> tuple[bool, str]:
    pkg = (package_name or DEFAULT_PACKAGE_NAME).strip()
    if len(pkg) > 150 or not _ANDROID_PKG_RE.fullmatch(pkg):
        return False, 'รูปแบบ Package Name ไม่ถูกต้อง (เช่น com.quehome.bitkubbot)'

    track = (default_track or 'internal').strip().lower()
    if track not in ('internal', 'alpha', 'beta', 'production'):
        track = 'internal'

    if service_account_json is not None and service_account_json.strip() and service_account_json.strip() != '__KEEP__':
        try:
            parsed = json.loads(service_account_json.strip())
            if not isinstance(parsed, dict) or not parsed.get('client_email') or not parsed.get('private_key'):
                return False, 'Service Account JSON ต้องมี client_email และ private_key'
            serialization.load_pem_private_key(parsed['private_key'].encode('utf-8'), password=None)
        except Exception as exc:
            return False, f'Service Account JSON ไม่ถูกต้อง: {exc}'
        set_platform_setting('playstore_service_account_json', service_account_json.strip(), is_secret=True, commit=False)

    set_platform_setting('playstore_package_name', pkg, is_secret=False, commit=False)
    set_platform_setting('playstore_default_track', track, is_secret=False, commit=False)
    set_platform_setting('app_latest_version_name', (latest_version_name or '1.0.0').strip()[:24], is_secret=False, commit=False)
    set_platform_setting('app_latest_version_code', str(max(1, int(latest_version_code or 1))), is_secret=False, commit=False)
    set_platform_setting('app_min_version_code', str(max(1, int(min_version_code or 1))), is_secret=False, commit=False)
    set_platform_setting('app_latest_release_notes', (release_notes or '').strip()[:500], is_secret=False, commit=True)
    return True, 'บันทึกการตั้งค่า Google Play Developer API เรียบร้อยแล้ว'


def _get_oauth_access_token(sa_dict: dict) -> tuple[bool, str]:
    """Mint a signed RS256 JWT from the Google Service Account and exchange it for an access token."""
    try:
        now = int(time.time())
        token_uri = str(sa_dict.get('token_uri') or GOOGLE_TOKEN_URI).strip()
        parsed_uri = urlparse(token_uri)
        if parsed_uri.scheme != 'https' or (parsed_uri.hostname or '').lower() not in _ALLOWED_GOOGLE_TOKEN_HOSTS:
            return False, 'Invalid Google OAuth token_uri'
        header = {'alg': 'RS256', 'typ': 'JWT'}
        claim = {
            'iss': sa_dict['client_email'],
            'scope': PLAY_SCOPE,
            'aud': token_uri,
            'iat': now,
            'exp': now + 3600,
        }
        signing_input = f"{_b64url(json.dumps(header, separators=(',', ':')).encode())}.{_b64url(json.dumps(claim, separators=(',', ':')).encode())}"
        private_key = serialization.load_pem_private_key(sa_dict['private_key'].encode('utf-8'), password=None)
        signature = private_key.sign(signing_input.encode('ascii'), padding.PKCS1v15(), hashes.SHA256())
        assertion = f'{signing_input}.{_b64url(signature)}'

        resp = requests.post(
            claim['aud'],
            data={
                'grant_type': 'urn:ietf:params:oauth:grant-type:jwt-bearer',
                'assertion': assertion,
            },
            timeout=15,
        )
        if resp.status_code != 200:
            return False, f'OAuth token error (HTTP {resp.status_code}): {resp.text[:220]}'
        token = (resp.json() or {}).get('access_token', '')
        if not token:
            return False, 'Missing access_token in Google OAuth response'
        return True, token
    except Exception as exc:
        return False, f'JWT/OAuth error: {exc}'


def _load_sa_and_token() -> tuple[bool, str, str]:
    raw_sa = (get_platform_setting('playstore_service_account_json', '') or '').strip()
    pkg = (get_platform_setting('playstore_package_name', DEFAULT_PACKAGE_NAME) or DEFAULT_PACKAGE_NAME).strip()
    if not raw_sa:
        return False, 'ยังไม่ได้ตั้งค่า Google Service Account JSON', pkg
    try:
        sa_dict = json.loads(raw_sa)
    except Exception as exc:
        return False, f'Service Account JSON เสียหาย: {exc}', pkg
    ok, tok_or_err = _get_oauth_access_token(sa_dict)
    return ok, tok_or_err, pkg


def _open_edit(token: str, pkg: str) -> tuple[bool, str]:
    r = requests.post(
        f'{PLAY_API_BASE}/{pkg}/edits',
        headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
        json={},
        timeout=20,
    )
    if r.status_code != 200:
        return False, f'สร้าง Edit ไม่สำเร็จ (HTTP {r.status_code}): {r.text[:260]}'
    edit_id = (r.json() or {}).get('id', '')
    return (True, edit_id) if edit_id else (False, 'ไม่พบ edit id จาก Google Play API')


def _commit_edit(token: str, pkg: str, edit_id: str) -> tuple[bool, str]:
    r = requests.post(
        f'{PLAY_API_BASE}/{pkg}/edits/{edit_id}:commit',
        headers={'Authorization': f'Bearer {token}'},
        timeout=30,
    )
    if r.status_code != 200:
        return False, f'Commit Edit ไม่สำเร็จ (HTTP {r.status_code}): {r.text[:280]}'
    return True, 'Commit สำเร็จ'


def _delete_edit(token: str, pkg: str, edit_id: str):
    try:
        requests.delete(
            f'{PLAY_API_BASE}/{pkg}/edits/{edit_id}',
            headers={'Authorization': f'Bearer {token}'},
            timeout=10,
        )
    except Exception:
        pass


def test_playstore_connection() -> dict:
    ok, token, pkg = _load_sa_and_token()
    if not ok:
        return {'ok': False, 'error': token}
    ok_e, edit_id = _open_edit(token, pkg)
    if not ok_e:
        return {'ok': False, 'error': edit_id}
    try:
        r = requests.get(
            f'{PLAY_API_BASE}/{pkg}/edits/{edit_id}/tracks',
            headers={'Authorization': f'Bearer {token}'},
            timeout=20,
        )
        if r.status_code != 200:
            return {'ok': False, 'error': f'อ่าน Tracks ไม่สำเร็จ (HTTP {r.status_code}): {r.text[:220]}'}
        tracks = (r.json() or {}).get('tracks') or []
        summary = []
        for t in tracks:
            rels = t.get('releases') or []
            codes = []
            for rel in rels:
                codes.extend(rel.get('versionCodes') or [])
            summary.append({'track': t.get('track'), 'versionCodes': codes, 'releases_count': len(rels)})
        return {'ok': True, 'package_name': pkg, 'tracks': summary}
    finally:
        _delete_edit(token, pkg, edit_id)


def sync_store_listing_and_graphics(project_root: str, lang: str = 'th') -> dict:
    """Update Main Store Listing text + upload 512 icon, 1024x500 feature graphic & 5 screenshots via Play API."""
    ok, token, pkg = _load_sa_and_token()
    if not ok:
        return {'ok': False, 'error': token}
    ok_e, edit_id = _open_edit(token, pkg)
    if not ok_e:
        return {'ok': False, 'error': edit_id}

    headers_json = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}
    uploaded = []
    try:
        # 1. Update text listing
        r_txt = requests.put(
            f'{PLAY_API_BASE}/{pkg}/edits/{edit_id}/listings/{lang}',
            headers=headers_json,
            json={'language': lang, **DEFAULT_LISTING_TH},
            timeout=20,
        )
        if r_txt.status_code != 200:
            _delete_edit(token, pkg, edit_id)
            return {'ok': False, 'error': f'อัปเดตข้อความร้านค้าไม่สำเร็จ (HTTP {r_txt.status_code}): {r_txt.text[:240]}'}

        # 2. Upload images
        image_jobs = [
            ('icon', os.path.join(project_root, 'docs', 'playstore', 'playstore_icon_512.png')),
            ('featureGraphic', os.path.join(project_root, 'docs', 'playstore', 'playstore_feature_1024x500.png')),
        ]
        for idx in range(1, 6):
            p_shot = os.path.join(project_root, 'docs', 'appstore', f'appstore_0{idx}_' + [
                'dashboard', 'smarttrade', 'bots', 'wallets', 'community'
            ][idx - 1] + '.png')
            image_jobs.append(('phoneScreenshots', p_shot))

        for img_type, img_path in image_jobs:
            if not os.path.exists(img_path):
                continue
            with open(img_path, 'rb') as f:
                data = f.read()
            r_up = requests.post(
                f'{PLAY_UPLOAD_BASE}/{pkg}/edits/{edit_id}/listings/{lang}/{img_type}?uploadType=media',
                headers={'Authorization': f'Bearer {token}', 'Content-Type': 'image/png'},
                data=data,
                timeout=30,
            )
            if r_up.status_code == 200:
                uploaded.append(f'{img_type}:{os.path.basename(img_path)}')

        ok_c, msg_c = _commit_edit(token, pkg, edit_id)
        if not ok_c:
            _delete_edit(token, pkg, edit_id)
            return {'ok': False, 'error': msg_c}
        return {'ok': True, 'package_name': pkg, 'language': lang, 'uploaded_images': uploaded}
    except Exception as exc:
        _delete_edit(token, pkg, edit_id)
        return {'ok': False, 'error': str(exc)}


def upload_aab_release(
    aab_bytes: bytes,
    track: str = 'internal',
    release_name: str = '1.0.0',
    release_notes_th: str = '',
    status: str = 'draft',
) -> dict:
    """Upload a signed .aab binary to Google Play Console and attach it to a release track."""
    if not aab_bytes or len(aab_bytes) < 1024:
        return {'ok': False, 'error': 'ไฟล์ .aab ไม่ถูกต้องหรือมีขนาดเล็กเกินไป'}

    ok, token, pkg = _load_sa_and_token()
    if not ok:
        return {'ok': False, 'error': token}
    ok_e, edit_id = _open_edit(token, pkg)
    if not ok_e:
        return {'ok': False, 'error': edit_id}

    try:
        r_b = requests.post(
            f'{PLAY_UPLOAD_BASE}/{pkg}/edits/{edit_id}/bundles?uploadType=media',
            headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/octet-stream'},
            data=aab_bytes,
            timeout=120,
        )
        if r_b.status_code != 200:
            _delete_edit(token, pkg, edit_id)
            return {'ok': False, 'error': f'อัปโหลด .aab ไม่สำเร็จ (HTTP {r_b.status_code}): {r_b.text[:260]}'}
        version_code = (r_b.json() or {}).get('versionCode')
        if not version_code:
            _delete_edit(token, pkg, edit_id)
            return {'ok': False, 'error': 'Google Play API ไม่ได้ส่งคืน versionCode ของไฟล์ .aab'}

        track_clean = track if track in ('internal', 'alpha', 'beta', 'production') else 'internal'
        rel_status = status if status in ('draft', 'completed', 'inProgress') else 'draft'
        notes_text = (release_notes_th or f'อัปเดต Stupid Bot เวอร์ชัน {release_name}').strip()[:500]
        r_t = requests.put(
            f'{PLAY_API_BASE}/{pkg}/edits/{edit_id}/tracks/{track_clean}',
            headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
            json={
                'track': track_clean,
                'releases': [
                    {
                        'name': release_name,
                        'versionCodes': [str(version_code)],
                        'status': rel_status,
                        'releaseNotes': [{'language': 'th', 'text': notes_text}],
                    }
                ],
            },
            timeout=25,
        )
        if r_t.status_code != 200:
            _delete_edit(token, pkg, edit_id)
            return {'ok': False, 'error': f'ผูก Track ไม่สำเร็จ (HTTP {r_t.status_code}): {r_t.text[:260]}'}

        ok_c, msg_c = _commit_edit(token, pkg, edit_id)
        if not ok_c:
            _delete_edit(token, pkg, edit_id)
            return {'ok': False, 'error': msg_c}

        set_platform_setting('app_latest_version_name', release_name, is_secret=False, commit=False)
        if version_code:
            set_platform_setting('app_latest_version_code', str(version_code), is_secret=False, commit=False)
        set_platform_setting('app_latest_release_notes', notes_text, is_secret=False, commit=True)

        return {
            'ok': True,
            'package_name': pkg,
            'track': track_clean,
            'version_code': version_code,
            'release_name': release_name,
            'status': rel_status,
        }
    except Exception as exc:
        _delete_edit(token, pkg, edit_id)
        return {'ok': False, 'error': str(exc)}
