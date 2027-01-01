"""
Gmail SMTP Mailer for Email Verification (6-Digit OTP + 1-Click Link) & Password Reset.

Reads encrypted Gmail App Password from PlatformSetting (`smtp_email`, `smtp_app_password`,
`smtp_from_name`, `smtp_enabled`) with `.env` fallback (`GMAIL_USER`, `GMAIL_APP_PASSWORD`).
"""

from email.message import EmailMessage
import html
import logging
import os
import smtplib

from app.models import get_platform_setting

logger = logging.getLogger(__name__)

GMAIL_SMTP_HOST = 'smtp.gmail.com'
GMAIL_SMTP_PORT = 587
GMAIL_SMTP_TIMEOUT = 12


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
    if not target or '@' not in target:
        return {'ok': False, 'error': 'Invalid recipient email address'}

    cfg = get_gmail_config()
    if not cfg['configured']:
        return {'ok': False, 'error': 'Gmail SMTP is not configured or disabled'}

    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = f"{cfg['from_name']} <{cfg['email']}>"
    msg['To'] = target
    msg.set_content(text_body or subject)
    msg.add_alternative(html_body, subtype='html')

    try:
        with smtplib.SMTP(GMAIL_SMTP_HOST, GMAIL_SMTP_PORT, timeout=GMAIL_SMTP_TIMEOUT) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(cfg['email'], cfg['app_password'])
            server.send_message(msg)
        return {'ok': True, 'error': ''}
    except Exception as exc:
        logger.warning('Gmail SMTP send failed to %s: %s', target, exc)
        return {'ok': False, 'error': str(exc)}


def send_verification_email(user, otp_code: str, verify_url: str) -> dict:
    """Send a clean Fintech HTML verification email with 6-digit OTP + 1-click verify button."""
    to_email = (getattr(user, 'email', '') or '').strip()
    display_name = getattr(user, 'public_name', None) or getattr(user, 'username', 'Member')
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

    html_body = f"""<!DOCTYPE html>
<html lang="th">
<head><meta charset="utf-8"></head>
<body style="margin:0;padding:24px;background:#F7F8FA;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#0F172A;">
  <div style="max-width:520px;margin:0 auto;background:#FFFFFF;border:1px solid #E2E8F0;border-radius:16px;padding:32px;">
    <div style="font-size:13px;font-weight:700;letter-spacing:0.06em;color:#1F5FA8;text-transform:uppercase;margin-bottom:8px;">STUPID BOT</div>
    <h2 style="margin:0 0 12px 0;font-size:20px;font-weight:700;color:#0F172A;">ยืนยันอีเมลของคุณ</h2>
    <p style="margin:0 0 20px 0;font-size:14px;line-height:1.6;color:#526071;">
      สวัสดีคุณ <strong>{safe_name}</strong> กรุณากรอกรหัส OTP 6 หลักด้านล่างในหน้ายืนยันตัวตน หรือกดปุ่มเพื่อยืนยันทันที (มีอายุ 30 นาที)
    </p>
    <div style="background:#F7F8FA;border:1px solid #E2E8F0;border-radius:12px;padding:18px;text-align:center;margin-bottom:22px;">
      <div style="font-size:12px;color:#64748B;margin-bottom:6px;">รหัสยืนยัน 6 หลัก (OTP)</div>
      <div style="font-size:32px;font-weight:800;letter-spacing:0.28em;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;color:#0F172A;">{safe_otp}</div>
    </div>
    <div style="text-align:center;margin-bottom:24px;">
      <a href="{safe_url}" style="display:inline-block;background:#1F5FA8;color:#FFFFFF;text-decoration:none;font-weight:600;font-size:14px;padding:12px 28px;border-radius:10px;">
        ยืนยันอีเมลทันที
      </a>
    </div>
    <p style="margin:0;font-size:12px;color:#64748B;line-height:1.5;border-top:1px solid #E2E8F0;padding-top:16px;">
      หากปุ่มใช้งานไม่ได้ สามารถคัดลอกลิงก์นี้ไปเปิดในเบราว์เซอร์:<br>
      <a href="{safe_url}" style="color:#1F5FA8;word-break:break-all;">{safe_url}</a>
    </p>
  </div>
</body>
</html>"""
    return send_gmail_html(to_email, subject, html_body, text_body=text_body)


def send_password_reset_email(user, reset_url: str) -> dict:
    """Send a clean Fintech HTML password reset email (15-min expiry)."""
    to_email = (getattr(user, 'email', '') or '').strip()
    display_name = getattr(user, 'public_name', None) or getattr(user, 'username', 'Member')
    subject = 'รีเซ็ตรหัสผ่านบัญชี Stupid Bot'

    text_body = (
        f'สวัสดีคุณ {display_name}\n\n'
        f'คุณได้ขอรีเซ็ตรหัสผ่านบัญชี Stupid Bot (@{getattr(user, "username", "")})\n'
        f'กดลิงก์ด้านล่างภายใน 15 นาทีเพื่อตั้งรหัสผ่านใหม่:\n{reset_url}\n\n'
        'หากคุณไม่ได้ทำรายการนี้ กรุณาเพิกเฉยต่ออีเมลนี้'
    )

    safe_name = html.escape(str(display_name))
    safe_url = html.escape(str(reset_url), quote=True)

    html_body = f"""<!DOCTYPE html>
<html lang="th">
<head><meta charset="utf-8"></head>
<body style="margin:0;padding:24px;background:#F7F8FA;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#0F172A;">
  <div style="max-width:520px;margin:0 auto;background:#FFFFFF;border:1px solid #E2E8F0;border-radius:16px;padding:32px;">
    <div style="font-size:13px;font-weight:700;letter-spacing:0.06em;color:#1F5FA8;text-transform:uppercase;margin-bottom:8px;">STUPID BOT</div>
    <h2 style="margin:0 0 12px 0;font-size:20px;font-weight:700;color:#0F172A;">คำขอรีเซ็ตรหัสผ่าน</h2>
    <p style="margin:0 0 22px 0;font-size:14px;line-height:1.6;color:#526071;">
      สวัสดีคุณ <strong>{safe_name}</strong> กดปุ่มด้านล่างเพื่อตั้งรหัสผ่านใหม่สำหรับบัญชีของคุณ (ลิงก์มีอายุ 15 นาที และใช้ได้เพียงครั้งเดียว)
    </p>
    <div style="text-align:center;margin-bottom:24px;">
      <a href="{safe_url}" style="display:inline-block;background:#1F5FA8;color:#FFFFFF;text-decoration:none;font-weight:600;font-size:14px;padding:12px 28px;border-radius:10px;">
        ตั้งรหัสผ่านใหม่
      </a>
    </div>
    <p style="margin:0;font-size:12px;color:#64748B;line-height:1.5;border-top:1px solid #E2E8F0;padding-top:16px;">
      หากคุณไม่ได้เป็นผู้ขอรีเซ็ตรหัสผ่าน รหัสผ่านเดิมของคุณจะยังคงปลอดภัยและไม่มีการเปลี่ยนแปลง
    </p>
  </div>
</body>
</html>"""
    return send_gmail_html(to_email, subject, html_body, text_body=text_body)
