"""
Gmail SMTP Mailer & Branded HTML Email Design System for Stupid Bot.

Supports:
- Email verification (6-Digit OTP + 1-Click Link)
- Password reset (15-min single-use link)
- Member approval / rejection notifications
- Android Closed Testing tester status & Google Play invite notifications

Reads encrypted Gmail App Password from PlatformSetting (`smtp_email`, `smtp_app_password`,
`smtp_from_name`, `smtp_enabled`) with `.env` fallback (`GMAIL_USER`, `GMAIL_APP_PASSWORD`).
"""

from email.message import EmailMessage
import html
import logging
import os
import re
import smtplib
import ssl

from app.models import get_platform_setting

logger = logging.getLogger(__name__)

GMAIL_SMTP_HOST = 'smtp.gmail.com'
GMAIL_SMTP_PORT = 587
GMAIL_SMTP_TIMEOUT = 12

DEFAULT_SITE_URL = 'https://saving.nutthawut.dev'
DEFAULT_OPT_IN_URL = 'https://play.google.com/apps/testing/com.quehome.bitkubbot'
DEFAULT_STORE_URL = 'https://play.google.com/store/apps/details?id=com.quehome.bitkubbot'


def get_gmail_config() -> dict:
    """Return effective Gmail SMTP config from PlatformSetting with .env fallback."""
    db_email = (get_platform_setting('smtp_email', '') or '').strip()
    db_pass = (get_platform_setting('smtp_app_password', '') or '').strip()
    db_from_name = (get_platform_setting('smtp_from_name', '') or '').strip()
    db_enabled_raw = get_platform_setting('smtp_enabled', '')

    env_email = (os.environ.get('GMAIL_USER') or '').strip()
    env_pass = (os.environ.get('GMAIL_APP_PASSWORD') or '').strip()

    email = db_email or env_email
    app_password = db_pass or env_pass
    from_name = db_from_name or 'Stupid Bot'

    if db_enabled_raw != '':
        enabled = str(db_enabled_raw).strip().lower() in ('1', 'true', 'yes', 'on')
    else:
        enabled = bool(env_email and env_pass)

    configured = bool(enabled and email and app_password)
    return {
        'enabled': enabled,
        'email': email,
        'app_password': app_password,
        'from_name': from_name,
        'has_password': bool(app_password),
        'configured': configured,
    }


def is_gmail_configured() -> bool:
    """Return True when Gmail SMTP is enabled and both email and App Password are set."""
    return bool(get_gmail_config().get('configured', False))


def send_gmail_html(to_email: str, subject: str, html_body: str, text_body: str = '') -> dict:
    """Send an HTML + plain-text email via Gmail SMTP (STARTTLS on port 587)."""
    target = str(to_email or '').strip()
    if not target or not re.fullmatch(r'[^@\s\r\n]+@[^@\s\r\n]+\.[^@\s\r\n]+', target):
        return {'ok': False, 'error': 'Invalid recipient email address'}

    cfg = get_gmail_config()
    if not cfg['configured']:
        return {'ok': False, 'error': 'Gmail SMTP is not configured or disabled'}

    safe_subject = str(subject or '').replace('\r', ' ').replace('\n', ' ').strip()
    safe_from_name = str(cfg['from_name'] or 'Stupid Bot').replace('\r', ' ').replace('\n', ' ').strip()
    safe_from_email = str(cfg['email'] or '').replace('\r', '').replace('\n', '').strip()

    msg = EmailMessage()
    msg['Subject'] = safe_subject
    msg['From'] = f'{safe_from_name} <{safe_from_email}>'
    msg['To'] = target
    msg.set_content(text_body or safe_subject)
    msg.add_alternative(html_body, subtype='html')

    try:
        tls_ctx = ssl.create_default_context()
        with smtplib.SMTP(GMAIL_SMTP_HOST, GMAIL_SMTP_PORT, timeout=GMAIL_SMTP_TIMEOUT) as server:
            server.ehlo()
            server.starttls(context=tls_ctx)
            server.ehlo()
            server.login(safe_from_email, cfg['app_password'])
            server.send_message(msg)
        return {'ok': True, 'error': ''}
    except Exception as exc:
        logger.warning('Gmail SMTP send failed to %s: %s', target, exc)
        return {'ok': False, 'error': str(exc)}


def _render_email_shell(
    *,
    accent_color: str,
    badge_bg: str,
    badge_text_color: str,
    badge_label: str,
    title: str,
    body_html: str,
    footer_note: str = 'หากคุณไม่ได้ทำรายการนี้ สามารถเพิกเฉยต่ออีเมลฉบับนี้ได้',
    site_url: str = DEFAULT_SITE_URL,
) -> str:
    safe_badge = html.escape(badge_label)
    safe_title = html.escape(title)
    safe_footer = html.escape(footer_note)
    safe_site = html.escape(site_url.rstrip('/'), quote=True)
    return f"""<!DOCTYPE html>
<html lang="th">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>{safe_title}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Prompt:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
  @import url('https://fonts.googleapis.com/css2?family=Prompt:wght@400;500;600;700&display=swap');
  body, table, td, p, a, h1, h2, span, div, li {{
    font-family: 'Prompt', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Noto Sans Thai', sans-serif !important;
  }}
</style>
</head>
<body style="margin:0;padding:0;background:#F1F5F9;font-family:'Prompt',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Noto Sans Thai',sans-serif;color:#0F172A;-webkit-font-smoothing:antialiased;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background:#F1F5F9;padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="max-width:520px;background:#FFFFFF;border:1px solid #E2E8F0;border-radius:18px;overflow:hidden;box-shadow:0 8px 24px -12px rgba(15,23,42,0.12);">
          <tr>
            <td style="height:5px;background:{accent_color};font-size:0;line-height:0;">&nbsp;</td>
          </tr>
          <tr>
            <td style="padding:26px 26px 10px 26px;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                <tr>
                  <td style="vertical-align:middle;">
                    <span style="display:inline-block;width:28px;height:28px;line-height:28px;text-align:center;border-radius:9px;background:#1F5FA8;color:#FFFFFF;font-weight:800;font-size:12px;vertical-align:middle;">SB</span>
                    <span style="font-size:14px;font-weight:800;letter-spacing:0.03em;color:#0F172A;vertical-align:middle;margin-left:8px;">STUPID BOT</span>
                    <span style="font-size:12px;color:#64748B;vertical-align:middle;"> · บอทโง่</span>
                  </td>
                  <td align="right" style="vertical-align:middle;">
                    <span style="display:inline-block;background:{badge_bg};color:{badge_text_color};font-size:11px;font-weight:700;padding:4px 10px;border-radius:999px;white-space:nowrap;">{safe_badge}</span>
                  </td>
                </tr>
              </table>
            </td>
          </tr>
          <tr>
            <td style="padding:10px 26px 26px 26px;">
              <h1 style="margin:0 0 12px 0;font-size:21px;font-weight:800;line-height:1.3;color:#0F172A;">{safe_title}</h1>
              {body_html}
              <div style="margin-top:24px;padding-top:16px;border-top:1px solid #E2E8F0;font-size:12px;line-height:1.55;color:#64748B;">
                <p style="margin:0 0 6px 0;">{safe_footer}</p>
                <p style="margin:0;">
                  <a href="{safe_site}" style="color:#1F5FA8;text-decoration:none;font-weight:600;">saving.nutthawut.dev</a>
                  &nbsp;·&nbsp;
                  <a href="{safe_site}/download" style="color:#64748B;text-decoration:none;">แอป Android</a>
                  &nbsp;·&nbsp;
                  <a href="{safe_site}/contact" style="color:#64748B;text-decoration:none;">ติดต่อทีมงาน</a>
                </p>
              </div>
            </td>
          </tr>
        </table>
        <div style="max-width:520px;margin:12px auto 0;font-size:11px;color:#94A3B8;text-align:center;">
          อีเมลอัตโนมัติจาก Stupid Bot — AI Crypto DCA &amp; Automation
        </div>
      </td>
    </tr>
  </table>
</body>
</html>"""


def build_verification_email(display_name: str, otp_code: str, verify_url: str) -> tuple:
    subject = f'รหัสยืนยันอีเมล Stupid Bot: {otp_code}'
    text_body = (
        f'สวัสดีคุณ {display_name}\n\n'
        f'รหัส OTP 6 หลักสำหรับยืนยันอีเมล Stupid Bot ของคุณคือ: {otp_code}\n'
        f'หรือคลิกลิงก์เพื่อยืนยันทันที (หมดอายุใน 30 นาที):\n{verify_url}\n\n'
        'หากคุณไม่ได้ทำการสมัครสมาชิก กรุณาเพิกเฉยต่ออีเมลนี้'
    )
    safe_name = html.escape(str(display_name))
    safe_otp = html.escape(str(otp_code))
    safe_url = html.escape(str(verify_url), quote=True)
    body_html = f"""
      <p style="margin:0 0 18px 0;font-size:14px;line-height:1.65;color:#475569;">
        สวัสดีคุณ <strong>{safe_name}</strong> กรุณากรอกรหัส OTP 6 หลักด้านล่างในหน้ายืนยันตัวตน หรือกดปุ่มเพื่อยืนยันทันที (มีอายุ <strong>30 นาที</strong>)
      </p>
      <div style="background:#F8FAFC;border:1px solid #CBD5E1;border-radius:14px;padding:18px;text-align:center;margin-bottom:20px;">
        <div style="font-size:11px;font-weight:700;letter-spacing:0.06em;color:#64748B;text-transform:uppercase;margin-bottom:6px;">รหัสยืนยัน 6 หลัก (OTP)</div>
        <div style="font-size:32px;font-weight:800;letter-spacing:0.28em;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;color:#0F172A;">{safe_otp}</div>
      </div>
      <div style="text-align:center;margin-bottom:18px;">
        <a href="{safe_url}" style="display:inline-block;background:#1F5FA8;color:#FFFFFF;text-decoration:none;font-weight:700;font-size:14px;padding:13px 30px;border-radius:12px;">
          ยืนยันอีเมลทันที
        </a>
      </div>
      <p style="margin:0;font-size:12px;color:#64748B;line-height:1.5;word-break:break-all;">
        หากปุ่มใช้งานไม่ได้ คัดลอกลิงก์นี้ไปเปิดในเบราว์เซอร์:<br>
        <a href="{safe_url}" style="color:#1F5FA8;">{safe_url}</a>
      </p>"""
    html_body = _render_email_shell(
        accent_color='linear-gradient(90deg,#1F5FA8,#38BDF8)',
        badge_bg='#DBEAFE',
        badge_text_color='#1E40AF',
        badge_label='ยืนยันอีเมล',
        title='ยืนยันอีเมลของคุณ',
        body_html=body_html,
        footer_note='หากคุณไม่ได้สมัครสมาชิก Stupid Bot สามารถเพิกเฉยต่ออีเมลนี้ได้',
    )
    return subject, html_body, text_body


def send_verification_email(user, otp_code: str, verify_url: str) -> dict:
    to_email = (getattr(user, 'email', '') or '').strip()
    display_name = getattr(user, 'public_name', None) or getattr(user, 'username', 'Member')
    subject, html_body, text_body = build_verification_email(display_name, otp_code, verify_url)
    return send_gmail_html(to_email, subject, html_body, text_body=text_body)


def build_password_reset_email(display_name: str, username: str, reset_url: str) -> tuple:
    subject = 'รีเซ็ตรหัสผ่านบัญชี Stupid Bot'
    text_body = (
        f'สวัสดีคุณ {display_name}\n\n'
        f'คุณได้ขอรีเซ็ตรหัสผ่านบัญชี Stupid Bot (@{username})\n'
        f'กดลิงก์ด้านล่างภายใน 15 นาทีเพื่อตั้งรหัสผ่านใหม่:\n{reset_url}\n\n'
        'หากคุณไม่ได้ทำรายการนี้ กรุณาเพิกเฉยต่ออีเมลนี้'
    )
    safe_name = html.escape(str(display_name))
    safe_user = html.escape(str(username))
    safe_url = html.escape(str(reset_url), quote=True)
    body_html = f"""
      <p style="margin:0 0 20px 0;font-size:14px;line-height:1.65;color:#475569;">
        สวัสดีคุณ <strong>{safe_name}</strong> (<code>@{safe_user}</code>) กดปุ่มด้านล่างเพื่อตั้งรหัสผ่านใหม่ ลิงก์มีอายุ <strong>15 นาที</strong> และใช้ได้เพียงครั้งเดียว
      </p>
      <div style="text-align:center;margin-bottom:18px;">
        <a href="{safe_url}" style="display:inline-block;background:#1F5FA8;color:#FFFFFF;text-decoration:none;font-weight:700;font-size:14px;padding:13px 30px;border-radius:12px;">
          ตั้งรหัสผ่านใหม่
        </a>
      </div>
      <p style="margin:0;font-size:11px;color:#64748B;line-height:1.5;word-break:break-all;">
        หากปุ่มใช้งานไม่ได้ คัดลอกลิงก์นี้ไปเปิดในเบราว์เซอร์:<br>
        <a href="{safe_url}" style="color:#1F5FA8;">{safe_url}</a>
      </p>"""
    html_body = _render_email_shell(
        accent_color='linear-gradient(90deg,#1F5FA8,#6366F1)',
        badge_bg='#E0E7FF',
        badge_text_color='#3730A3',
        badge_label='ความปลอดภัย',
        title='คำขอรีเซ็ตรหัสผ่าน',
        body_html=body_html,
        footer_note='หากคุณไม่ได้ขอรีเซ็ตรหัสผ่าน รหัสผ่านเดิมของคุณจะยังคงปลอดภัยและไม่มีการเปลี่ยนแปลง',
    )
    return subject, html_body, text_body


def send_password_reset_email(user, reset_url: str) -> dict:
    to_email = (getattr(user, 'email', '') or '').strip()
    display_name = getattr(user, 'public_name', None) or getattr(user, 'username', 'Member')
    username = getattr(user, 'username', '')
    subject, html_body, text_body = build_password_reset_email(display_name, username, reset_url)
    return send_gmail_html(to_email, subject, html_body, text_body=text_body)


def build_approval_status_email(display_name: str, username: str, approved: bool, note: str = '', site_url: str = DEFAULT_SITE_URL) -> tuple:
    safe_name = html.escape(str(display_name or username or 'สมาชิก'))
    safe_user = html.escape(str(username or ''))
    safe_site = site_url.rstrip('/')
    login_url = f'{safe_site}/login'
    download_url = f'{safe_site}/download'
    contact_url = f'{safe_site}/contact'

    if approved:
        subject = 'Stupid Bot — บัญชีของคุณได้รับอนุมัติแล้ว ✓ พร้อมใช้งานทันที'
        text_body = (
            f'สวัสดีคุณ {display_name}\n\n'
            f'ข่าวดี! บัญชี Stupid Bot (@{username}) ของคุณได้รับอนุมัติเรียบร้อยแล้ว\n'
            f'เข้าสู่ระบบได้เลยที่: {login_url}\n'
            f'หรือติดตั้งแอป Android ได้ที่: {download_url}\n'
        )
        body_html = f"""
          <p style="margin:0 0 16px 0;font-size:14px;line-height:1.65;color:#475569;">
            สวัสดีคุณ <strong>{safe_name}</strong> (<code>@{safe_user}</code>) ข่าวดีครับ — แอดมินได้ <strong>อนุมัติบัญชีของคุณเรียบร้อยแล้ว</strong> สามารถเข้าสู่ระบบและใช้งานได้ฟรีทุกฟีเจอร์ทันที
          </p>
          <div style="background:#F0FDF4;border:1px solid #BBF7D0;border-radius:14px;padding:14px 16px;margin-bottom:20px;">
            <div style="font-size:12px;font-weight:700;color:#166534;margin-bottom:8px;">ฟีเจอร์ที่คุณเริ่มใช้งานได้ทันที</div>
            <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="font-size:13px;color:#1E293B;line-height:1.7;">
              <tr><td>• แดชบอร์ดพอร์ตสด &amp; กราฟวิเคราะห์ Bitkub</td></tr>
              <tr><td>• บอทอัตโนมัติ DCA, Rebalance, Grid, RSI, EMA &amp; Groq AI</td></tr>
              <tr><td>• พอร์ตจำลองเสมือนจริงเริ่มต้น <strong>฿100,000</strong></td></tr>
              <tr><td>• SmartTrade (Split TP / Stop-Loss) &amp; ชุมชนแชร์กลยุทธ์</td></tr>
            </table>
          </div>
          <div style="text-align:center;margin-bottom:12px;">
            <a href="{html.escape(login_url, quote=True)}" style="display:inline-block;background:#10B981;color:#FFFFFF;text-decoration:none;font-weight:700;font-size:14px;padding:13px 32px;border-radius:12px;">
              เข้าสู่ระบบ Stupid Bot
            </a>
          </div>
          <div style="text-align:center;">
            <a href="{html.escape(download_url, quote=True)}" style="font-size:12.5px;color:#1F5FA8;text-decoration:none;font-weight:600;">
              ดาวน์โหลดแอป Android (Google Play Closed Testing) →
            </a>
          </div>"""
        html_body = _render_email_shell(
            accent_color='linear-gradient(90deg,#10B981,#34D399)',
            badge_bg='#DCFCE7',
            badge_text_color='#166534',
            badge_label='อนุมัติแล้ว ✓',
            title='บัญชีของคุณได้รับอนุมัติแล้ว!',
            body_html=body_html,
            footer_note='ขอบคุณที่ไว้วางใจใช้งาน Stupid Bot หากต้องการเริ่มต้นเร็ว ลองกดปุ่มคู่มือแนะนำ (?) บนหน้าแดชบอร์ดได้เลยครับ',
            site_url=site_url,
        )
        return subject, html_body, text_body

    clean_note = str(note or '').strip()
    safe_note = html.escape(clean_note)
    subject = 'Stupid Bot — แจ้งสถานะคำขอใช้งานบัญชี'
    text_body = (
        f'สวัสดีคุณ {display_name}\n\n'
        f'บัญชี Stupid Bot (@{username}) ยังไม่ได้รับอนุมัติในขณะนี้\n'
        + (f'หมายเหตุจากแอดมิน: {clean_note}\n' if clean_note else '')
        + f'หากมีข้อสงสัยสามารถติดต่อทีมงานได้ที่: {contact_url}\n'
    )
    note_box = (
        f'<div style="background:#FFFBEB;border:1px solid #FDE68A;border-radius:12px;padding:12px 14px;margin-bottom:18px;font-size:13px;color:#92400E;">'
        f'<strong>หมายเหตุจากแอดมิน:</strong> {safe_note}</div>'
        if safe_note else ''
    )
    body_html = f"""
      <p style="margin:0 0 16px 0;font-size:14px;line-height:1.65;color:#475569;">
        สวัสดีคุณ <strong>{safe_name}</strong> (<code>@{safe_user}</code>) ขออภัยครับ บัญชีของคุณยังไม่ได้รับอนุมัติให้เข้าใช้งานในรอบนี้
      </p>
      {note_box}
      <div style="text-align:center;">
        <a href="{html.escape(contact_url, quote=True)}" style="display:inline-block;background:#1F5FA8;color:#FFFFFF;text-decoration:none;font-weight:700;font-size:14px;padding:12px 26px;border-radius:12px;">
          ติดต่อทีมงานเพื่อตรวจสอบ
        </a>
      </div>"""
    html_body = _render_email_shell(
        accent_color='linear-gradient(90deg,#F59E0B,#EF4444)',
        badge_bg='#FEE2E2',
        badge_text_color='#991B1B',
        badge_label='ยังไม่อนุมัติ',
        title='แจ้งสถานะบัญชีของคุณ',
        body_html=body_html,
        footer_note='หากคิดว่าเกิดความผิดพลาด สามารถตอบกลับหรือติดต่อผ่านหน้าเว็บไซต์ได้ตลอดเวลา',
        site_url=site_url,
    )
    return subject, html_body, text_body


def send_approval_status_email(user, approved: bool, note: str = '') -> dict:
    to_email = (getattr(user, 'email', '') or '').strip()
    display_name = getattr(user, 'public_name', None) or getattr(user, 'username', 'Member')
    username = getattr(user, 'username', '')
    subject, html_body, text_body = build_approval_status_email(display_name, username, approved, note=note)
    return send_gmail_html(to_email, subject, html_body, text_body=text_body)


def _resolve_playstore_urls() -> tuple:
    try:
        from app.playstore_api import get_playstore_config
        cfg = get_playstore_config()
        return (
            cfg.get('opt_in_url') or DEFAULT_OPT_IN_URL,
            cfg.get('play_store_url') or DEFAULT_STORE_URL,
        )
    except Exception:
        return DEFAULT_OPT_IN_URL, DEFAULT_STORE_URL


def build_android_tester_email(
    email: str,
    status: str,
    display_name: str = '',
    admin_note: str = '',
    opt_in_url: str = DEFAULT_OPT_IN_URL,
    store_url: str = DEFAULT_STORE_URL,
    site_url: str = DEFAULT_SITE_URL,
) -> tuple:
    st = str(status or 'NEW').strip().upper()
    name = (display_name or email.split('@')[0] or 'ผู้ทดสอบ').strip()
    safe_name = html.escape(name)
    safe_email = html.escape(email)
    safe_note = html.escape(str(admin_note or '').strip())
    download_url = f'{site_url.rstrip("/")}/download#tester'
    safe_opt_in = html.escape(opt_in_url, quote=True)
    safe_store = html.escape(store_url, quote=True)
    safe_dl = html.escape(download_url, quote=True)

    note_block = (
        f'<div style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:12px;padding:12px 14px;margin:14px 0;font-size:13px;color:#334155;">'
        f'<strong>ข้อความจากแอดมิน:</strong> {safe_note}</div>'
        if safe_note else ''
    )

    if st in ('ADDED', 'INVITED'):
        subject = 'Stupid Bot Android — เพิ่มสิทธิ์ทดสอบบน Google Play เรียบร้อยแล้ว!'
        text_body = (
            f'สวัสดีคุณ {name}\n\n'
            f'แอดมินได้เพิ่ม Gmail ({email}) เข้ากลุ่ม Closed Testing บน Google Play เรียบร้อยแล้ว!\n\n'
            f'ขั้นตอนติดตั้งแอป:\n'
            f'1. เปิดลิงก์เข้าร่วมทดสอบ: {opt_in_url}\n'
            f'2. กดปุ่ม "Become a tester" ด้วยบัญชี {email}\n'
            f'3. กด "download it on Google Play" เพื่อติดตั้งแอป Stupid Bot\n'
        )
        body_html = f"""
          <p style="margin:0 0 16px 0;font-size:14px;line-height:1.65;color:#475569;">
            สวัสดีคุณ <strong>{safe_name}</strong> แอดมินได้เพิ่มบัญชี Google <strong>{safe_email}</strong> เข้ากลุ่มผู้ทดสอบแอป <strong>Stupid Bot — AI Crypto DCA</strong> บน Google Play เรียบร้อยแล้วครับ!
          </p>
          <div style="background:#EFF6FF;border:1px solid #BFDBFE;border-radius:14px;padding:15px 16px;margin-bottom:20px;">
            <div style="font-size:12px;font-weight:700;color:#1E40AF;margin-bottom:8px;">3 ขั้นตอนติดตั้งแอปบน Android</div>
            <ol style="margin:0;padding-left:18px;font-size:13px;color:#1E293B;line-height:1.7;">
              <li>กดปุ่มสีเขียวด้านล่าง (ใช้บัญชี Google <strong>{safe_email}</strong>)</li>
              <li>แตะปุ่ม <strong>"Become a tester / เข้าร่วมเป็นผู้ทดสอบ"</strong></li>
              <li>แตะ <strong>"download it on Google Play"</strong> เพื่อติดตั้งแอป</li>
            </ol>
          </div>
          {note_block}
          <div style="text-align:center;margin-bottom:12px;">
            <a href="{safe_opt_in}" style="display:inline-block;background:#10B981;color:#FFFFFF;text-decoration:none;font-weight:700;font-size:14px;padding:13px 28px;border-radius:12px;">
              เข้าร่วมทดสอบ &amp; ติดตั้งบน Google Play
            </a>
          </div>
          <div style="text-align:center;">
            <a href="{safe_dl}" style="font-size:12.5px;color:#1F5FA8;text-decoration:none;font-weight:600;">
              ดูคู่มือและเช็กสถานะสิทธิ์บนเว็บไซต์ →
            </a>
          </div>"""
        html_body = _render_email_shell(
            accent_color='linear-gradient(90deg,#10B981,#1F5FA8)',
            badge_bg='#DCFCE7',
            badge_text_color='#166534',
            badge_label='เพิ่มสิทธิ์แล้ว ✓',
            title='พร้อมติดตั้งแอปบน Google Play แล้ว!',
            body_html=body_html,
            footer_note='หมายเหตุ: หากกดลิงก์แล้วขึ้นไม่พบแอป ตรวจสอบว่าใน Google Play เลือกบัญชีอีเมลตรงกับที่ลงทะเบียนไว้ครับ',
            site_url=site_url,
        )
        return subject, html_body, text_body

    if st == 'JOINED':
        subject = 'Stupid Bot Android — ยินดีต้อนรับสู่ทีมผู้ทดสอบ!'
        text_body = (
            f'สวัสดีคุณ {name}\n\n'
            f'บัญชี {email} เข้าร่วมทดสอบแอป Stupid Bot บน Google Play เรียบร้อยแล้ว\n'
            f'เปิดหน้าแอปบน Google Play: {store_url}\n'
        )
        body_html = f"""
          <p style="margin:0 0 16px 0;font-size:14px;line-height:1.65;color:#475569;">
            ขอบคุณมากครับคุณ <strong>{safe_name}</strong>! บัญชี <strong>{safe_email}</strong> เข้าร่วมกลุ่ม Closed Testing เรียบร้อยแล้ว คุณสามารถติดตั้งและรับอัปเดตเวอร์ชันใหม่ผ่าน Google Play ได้อัตโนมัติ
          </p>
          {note_block}
          <div style="text-align:center;margin-bottom:10px;">
            <a href="{safe_store}" style="display:inline-block;background:#1F5FA8;color:#FFFFFF;text-decoration:none;font-weight:700;font-size:14px;padding:13px 28px;border-radius:12px;">
              เปิด Stupid Bot บน Google Play
            </a>
          </div>"""
        html_body = _render_email_shell(
            accent_color='linear-gradient(90deg,#1F5FA8,#10B981)',
            badge_bg='#DBEAFE',
            badge_text_color='#1E40AF',
            badge_label='เข้าร่วมแล้ว',
            title='ยินดีต้อนรับสู่ทีมผู้ทดสอบ Android!',
            body_html=body_html,
            footer_note='ช่วยเก็บแอปไว้บนเครื่องอย่างน้อย 14 วัน เพื่อให้ Google Play เปิดเวอร์ชันสาธารณะได้ไวขึ้นนะครับ ขอบคุณครับ!',
            site_url=site_url,
        )
        return subject, html_body, text_body

    if st == 'REJECTED':
        subject = 'Stupid Bot Android — แจ้งสถานะคำขอทดสอบแอป'
        text_body = (
            f'สวัสดีคุณ {name}\n\n'
            f'ขออภัย รายชื่อ {email} ยังไม่สามารถเพิ่มสิทธิ์ทดสอบแอป Android ได้ในขณะนี้\n'
            + (f'หมายเหตุ: {admin_note}\n' if admin_note else '')
            + f'ตรวจสอบหรือติดต่อแอดมินได้ที่ {download_url}\n'
        )
        body_html = f"""
          <p style="margin:0 0 14px 0;font-size:14px;line-height:1.65;color:#475569;">
            สวัสดีคุณ <strong>{safe_name}</strong> ขออภัยครับ รายชื่อ <strong>{safe_email}</strong> ยังไม่สามารถเปิดสิทธิ์ทดสอบแอป Android ได้ในรอบนี้ (มักเกิดจากไม่ใช่บัญชี Gmail ที่ใช้กับ Google Play)
          </p>
          {note_block}
          <div style="text-align:center;">
            <a href="{safe_dl}" style="display:inline-block;background:#1F5FA8;color:#FFFFFF;text-decoration:none;font-weight:700;font-size:14px;padding:12px 26px;border-radius:12px;">
              ส่ง Gmail ใหม่ / ตรวจสอบสถานะ
            </a>
          </div>"""
        html_body = _render_email_shell(
            accent_color='linear-gradient(90deg,#F59E0B,#EF4444)',
            badge_bg='#FEE2E2',
            badge_text_color='#991B1B',
            badge_label='ต้องตรวจสอบ',
            title='แจ้งสถานะรายชื่อผู้ทดสอบแอป',
            body_html=body_html,
            footer_note='สามารถกรอกบัญชี @gmail.com ที่ล็อกอินอยู่ใน Google Play บนหน้าเว็บใหม่ได้ทุกเมื่อครับ',
            site_url=site_url,
        )
        return subject, html_body, text_body

    # Default: NEW (received signup confirmation)
    subject = 'Stupid Bot Android — ได้รับคำขอทดสอบแอปแล้ว (รอเพิ่มสิทธิ์)'
    text_body = (
        f'สวัสดีคุณ {name}\n\n'
        f'ระบบได้รับอีเมล {email} สำหรับทดสอบแอป Stupid Bot บน Android เรียบร้อยแล้ว\n'
        f'เมื่อแอดมินเพิ่มสิทธิ์ใน Google Play Console เสร็จ จะส่งอีเมลพร้อมปุ่มติดตั้งแจ้งกลับทันที\n'
        f'เช็กสถานะได้ตลอดเวลาที่: {download_url}\n'
    )
    body_html = f"""
      <p style="margin:0 0 16px 0;font-size:14px;line-height:1.65;color:#475569;">
        สวัสดีคุณ <strong>{safe_name}</strong> ระบบได้รับอีเมล <strong>{safe_email}</strong> ของคุณสำหรับเข้าร่วมทดสอบแอป <strong>Stupid Bot — AI Crypto DCA</strong> บน Android เรียบร้อยแล้วครับ
      </p>
      <div style="background:#FFFBEB;border:1px solid #FDE68A;border-radius:14px;padding:14px 16px;margin-bottom:20px;font-size:13px;color:#92400E;line-height:1.6;">
        <strong>สถานะปัจจุบัน:</strong> รอแอดมินเพิ่มสิทธิ์เข้ากลุ่ม Google Play Closed Testing<br>
        ทันทีที่เพิ่มสิทธิ์เสร็จ ระบบจะส่งอีเมลพร้อม <strong>ปุ่มเข้าร่วมและติดตั้ง</strong> กลับมาที่อีเมลนี้ทันทีครับ
      </div>
      {note_block}
      <div style="text-align:center;">
        <a href="{safe_dl}" style="display:inline-block;background:#1F5FA8;color:#FFFFFF;text-decoration:none;font-weight:700;font-size:14px;padding:12px 26px;border-radius:12px;">
          เช็กสถานะสิทธิ์บนเว็บไซต์
        </a>
      </div>"""
    html_body = _render_email_shell(
        accent_color='linear-gradient(90deg,#F59E0B,#1F5FA8)',
        badge_bg='#FEF3C7',
        badge_text_color='#92400E',
        badge_label='รอเพิ่มสิทธิ์',
        title='ได้รับ Gmail สำหรับทดสอบแอปแล้ว!',
        body_html=body_html,
        footer_note='ระหว่างรอเพิ่มสิทธิ์ คุณสามารถใช้งาน Stupid Bot ผ่านเว็บเบราว์เซอร์ได้ทันที',
        site_url=site_url,
    )
    return subject, html_body, text_body


def send_android_tester_status_email(row) -> dict:
    to_email = (getattr(row, 'email', '') or '').strip()
    opt_in_url, store_url = _resolve_playstore_urls()
    subject, html_body, text_body = build_android_tester_email(
        email=to_email,
        status=getattr(row, 'status', 'NEW'),
        display_name=getattr(row, 'display_name', '') or '',
        admin_note=getattr(row, 'admin_note', '') or '',
        opt_in_url=opt_in_url,
        store_url=store_url,
    )
    return send_gmail_html(to_email, subject, html_body, text_body=text_body)
