"""SaaS Pricing Catalog, Thai PromptPay EMVCo QR Generator, and Auto-Payment Webhook."""

import hashlib
import hmac
import json
import re
import secrets
import time
from datetime import datetime, timedelta

from flask import Blueprint, jsonify, request
import requests

from app import db
from app.entitlements import CREDIT_PACKS, grant_credits
from app.models import PaymentOrder, get_platform_setting, log_audit_event

bp = Blueprint('payments', __name__)

PLAN_CATALOG = {
    'TRIAL': {
        'code': 'TRIAL',
        'name_th': 'ทดลองใช้ฟรี 2 เดือน',
        'name_en': '2-Month Free Trial',
        'price_thb': 0.0,
        'duration_days': 60,
        'is_lifetime': False,
    },
    'PRO_MONTHLY': {
        'code': 'PRO_MONTHLY',
        'name_th': 'Pro รายเดือน',
        'name_en': 'Pro Monthly',
        'price_thb': 500.0,
        'duration_days': 30,
        'is_lifetime': False,
    },
    'LIFETIME': {
        'code': 'LIFETIME',
        'name_th': 'ซื้อขาดตลอดชีพ (Lifetime)',
        'name_en': 'Lifetime Access',
        'price_thb': 5000.0,
        'duration_days': None,
        'is_lifetime': True,
        'is_credit_pack': False,
    },
    'CREDIT_STARTER': {
        'code': 'CREDIT_STARTER',
        'name_th': CREDIT_PACKS['CREDIT_STARTER']['name_th'],
        'name_en': CREDIT_PACKS['CREDIT_STARTER']['name_en'],
        'price_thb': CREDIT_PACKS['CREDIT_STARTER']['price_thb'],
        'credits': CREDIT_PACKS['CREDIT_STARTER']['credits'],
        'duration_days': None,
        'is_lifetime': False,
        'is_credit_pack': True,
    },
    'CREDIT_TRADER': {
        'code': 'CREDIT_TRADER',
        'name_th': CREDIT_PACKS['CREDIT_TRADER']['name_th'],
        'name_en': CREDIT_PACKS['CREDIT_TRADER']['name_en'],
        'price_thb': CREDIT_PACKS['CREDIT_TRADER']['price_thb'],
        'credits': CREDIT_PACKS['CREDIT_TRADER']['credits'],
        'duration_days': None,
        'is_lifetime': False,
        'is_credit_pack': True,
    },
    'CREDIT_PRO': {
        'code': 'CREDIT_PRO',
        'name_th': CREDIT_PACKS['CREDIT_PRO']['name_th'],
        'name_en': CREDIT_PACKS['CREDIT_PRO']['name_en'],
        'price_thb': CREDIT_PACKS['CREDIT_PRO']['price_thb'],
        'credits': CREDIT_PACKS['CREDIT_PRO']['credits'],
        'duration_days': None,
        'is_lifetime': False,
        'is_credit_pack': True,
    },
}


def _tlv(tag: str, value: str) -> str:
    return f'{tag}{len(value):02d}{value}'


def _crc16_ccitt(data: str) -> str:
    """Calculate CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) as 4-char uppercase hex."""
    crc = 0xFFFF
    for byte in data.encode('utf-8'):
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return f'{crc:04X}'


def generate_promptpay_payload(target_id: str, amount_thb: float = None) -> str:
    """Generate a standard Thai PromptPay EMVCo QR payload with valid CRC16-CCITT."""
    digits = re.sub(r'\D', '', str(target_id or ''))
    if not digits:
        digits = '0812345678'

    if len(digits) == 10 and digits.startswith('0'):
        # Thai mobile number -> subtag 01 formatted as 0066XXXXXXXXX
        target_tag = _tlv('01', f'0066{digits[1:]}')
    elif len(digits) == 11 and digits.startswith('66'):
        target_tag = _tlv('01', f'00{digits}')
    elif len(digits) == 13:
        # Thai National ID / Tax ID -> subtag 02
        target_tag = _tlv('02', digits)
    elif len(digits) >= 15:
        # e-Wallet ID -> subtag 03
        target_tag = _tlv('03', digits[:15])
    else:
        target_tag = _tlv('01', digits.zfill(13))

    has_amount = amount_thb is not None and float(amount_thb) > 0
    merchant_info = _tlv('00', 'A000000677010111') + target_tag

    parts = [
        _tlv('00', '01'),  # Payload Format Indicator
        _tlv('01', '12' if has_amount else '11'),  # Dynamic vs Static
        _tlv('29', merchant_info),  # PromptPay Merchant Account Info
        _tlv('53', '764'),  # Currency: THB
    ]
    if has_amount:
        parts.append(_tlv('54', f'{float(amount_thb):.2f}'))
    parts.append(_tlv('58', 'TH'))  # Country Code

    body = ''.join(parts) + '6304'
    return body + _crc16_ccitt(body)


def create_payment_order(user, plan_code: str, provider: str = 'PROMPTPAY_AUTO') -> PaymentOrder:
    """Create a PENDING PaymentOrder with a PromptPay EMVCo QR payload."""
    code = (plan_code or '').upper().strip()
    if code not in ('PRO_MONTHLY', 'LIFETIME', 'CREDIT_STARTER', 'CREDIT_TRADER', 'CREDIT_PRO'):
        raise ValueError(f'Unsupported paid plan_code: {plan_code}')

    plan = PLAN_CATALOG[code]
    amount = float(plan['price_thb'])
    promptpay_id = get_platform_setting('promptpay_id', '0812345678')
    qr_payload = generate_promptpay_payload(promptpay_id, amount)

    order_ref = f"PAY-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(4).upper()}"
    order = PaymentOrder(
        order_ref=order_ref,
        user_id=user.id,
        plan_code=code,
        amount_thb=amount,
        provider=provider,
        status='PENDING',
        qr_payload=qr_payload,
        created_at=datetime.utcnow(),
    )
    db.session.add(order)
    db.session.commit()
    return order


def activate_order_payment(order: PaymentOrder, raw_payload: str = '', slip_ref: str = None) -> bool:
    """Idempotently mark an order PAID and upgrade the user's plan."""
    if order is None:
        return False
    if order.status == 'PAID':
        return True

    user = order.user
    if user is None:
        return False

    now = datetime.utcnow()
    code = (order.plan_code or '').upper()
    plan = PLAN_CATALOG.get(code)
    if not plan:
        return False

    order.status = 'PAID'
    order.paid_at = now
    if raw_payload:
        order.raw_webhook = str(raw_payload)[:4000]
    if slip_ref:
        order.slip_ref = str(slip_ref)[:128]

    if plan.get('is_credit_pack'):
        credits_to_add = int(plan.get('credits') or 0)
        db.session.commit()
        if credits_to_add > 0:
            grant_credits(
                user.id,
                credits_to_add,
                'TOPUP_PACK',
                description=f"เติมเครดิต {plan['name_th']} (+{credits_to_add} Cr)",
                ref_id=order.order_ref,
            )
        log_audit_event(user.id, 'CREDIT_TOPUP', f'pack={code} credits={credits_to_add} order={order.order_ref}', '')
        return True

    user.plan = code
    if plan.get('is_lifetime'):
        user.plan_expires_at = None
    else:
        days = int(plan.get('duration_days') or 30)
        base_dt = user.plan_expires_at if (user.plan_expires_at and user.plan_expires_at > now) else now
        user.plan_expires_at = base_dt + timedelta(days=days)

    db.session.commit()
    log_audit_event(user.id, 'PLAN_UPGRADE', f'plan={code} order={order.order_ref}', '')
    return True


def verify_slip_with_slipok(order: PaymentOrder, slip_ref: str) -> dict:
    """
    Verify a Thai PromptPay transfer slip via SlipOK API (when configured in PlatformSetting).
    Auto-activates the order on verified amount match.
    """
    if order is None:
        return {'ok': False, 'error': 'Order not found'}
    if order.status == 'PAID':
        return {'ok': True, 'already_paid': True}

    api_key = get_platform_setting('slipok_api_key', '').strip()
    branch_id = get_platform_setting('slipok_branch_id', '').strip()
    if not api_key or not branch_id:
        return {'ok': False, 'configured': False, 'error': 'SlipOK API is not configured'}

    clean_ref = str(slip_ref or '').strip()
    if not clean_ref:
        return {'ok': False, 'error': 'slip_ref / QR data is required'}

    try:
        resp = requests.post(
            f'https://api.slipok.com/api/line/apikey/{branch_id}',
            headers={'x-authorization': api_key, 'Content-Type': 'application/json'},
            json={'data': clean_ref, 'amount': float(order.amount_thb), 'log': True},
            timeout=12,
        )
        body = resp.json() if resp.headers.get('content-type', '').startswith('application/json') else {}
        if resp.status_code == 200 and body.get('success') is True:
            slip_data = body.get('data') or {}
            verified_amt = float(slip_data.get('amount', 0) or 0)
            if verified_amt + 0.01 >= float(order.amount_thb):
                trans_ref = str(slip_data.get('transRef') or clean_ref)[:128]
                activate_order_payment(order, raw_payload=json.dumps(body, ensure_ascii=False), slip_ref=trans_ref)
                return {'ok': True, 'verified_amount': verified_amt, 'trans_ref': trans_ref}
            return {'ok': False, 'error': f'Amount mismatch: got {verified_amt}, expected {order.amount_thb}'}
        return {'ok': False, 'error': body.get('message') or f'SlipOK HTTP {resp.status_code}'}
    except Exception as exc:
        return {'ok': False, 'error': str(exc)}


def verify_payment_webhook_signature(raw_body: bytes, signature: str, webhook_secret: str, timestamp_header: str = None, max_skew_sec: int = 300) -> tuple:
    """
    Verify HMAC-SHA256 webhook signature and optional ±300s replay-protection timestamp.
    Returns (ok: bool, error_message: str).
    """
    if not webhook_secret or not signature:
        return False, 'Missing webhook signature or secret'

    if timestamp_header is not None and str(timestamp_header).strip() != '':
        try:
            ts_val = int(float(str(timestamp_header).strip()))
            if abs(int(time.time()) - ts_val) > max_skew_sec:
                return False, 'Webhook timestamp outside allowed freshness window'
        except (TypeError, ValueError):
            return False, 'Invalid webhook timestamp header'

    expected = hmac.new(
        webhook_secret.encode('utf-8'),
        raw_body,
        hashlib.sha256,
    ).hexdigest()

    provided = signature[7:] if signature.lower().startswith('sha256=') else signature
    if not hmac.compare_digest(expected.lower(), provided.lower()):
        return False, 'Invalid webhook signature'
    return True, ''


@bp.route('/api/payments/webhook', methods=['POST'])
def payment_webhook():
    """HMAC-SHA256 verified Auto-Payment webhook endpoint."""
    raw_body = request.get_data() or b''
    signature = (request.headers.get('X-Payment-Signature') or '').strip()
    ts_header = request.headers.get('X-Webhook-Timestamp') or request.headers.get('X-Payment-Timestamp')
    webhook_secret = get_platform_setting('payment_webhook_secret', '')

    ok_sig, sig_err = verify_payment_webhook_signature(raw_body, signature, webhook_secret, timestamp_header=ts_header)
    if not ok_sig:
        return jsonify({'error': sig_err}), 401

    try:
        payload = json.loads(raw_body.decode('utf-8') or '{}')
    except ValueError:
        return jsonify({'error': 'Invalid JSON payload'}), 400

    order_ref = (payload.get('order_ref') or '').strip()
    event_status = (payload.get('status') or 'PAID').upper().strip()
    slip_ref = (payload.get('slip_ref') or payload.get('transaction_id') or '').strip()

    if not order_ref:
        return jsonify({'error': 'order_ref is required'}), 400

    order = PaymentOrder.query.filter_by(order_ref=order_ref).first()
    if not order:
        return jsonify({'error': 'Order not found'}), 404

    if event_status in ('PAID', 'SUCCESS', 'COMPLETED'):
        activate_order_payment(order, raw_payload=raw_body.decode('utf-8', errors='ignore'), slip_ref=slip_ref)
        return jsonify({
            'ok': True,
            'order_ref': order.order_ref,
            'status': order.status,
            'plan': order.user.plan if order.user else order.plan_code,
        }), 200

    if event_status in ('FAILED', 'EXPIRED'):
        if order.status != 'PAID':
            order.status = event_status
            order.raw_webhook = raw_body.decode('utf-8', errors='ignore')[:4000]
            db.session.commit()
        return jsonify({'ok': True, 'order_ref': order.order_ref, 'status': order.status}), 200

    return jsonify({'error': f'Unsupported status: {event_status}'}), 400
