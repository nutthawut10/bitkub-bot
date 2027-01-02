import json
import logging
import math
import os
import re
import time

import requests

logger = logging.getLogger(__name__)

GROQ_API_URL = 'https://api.groq.com/openai/v1/chat/completions'
DEFAULT_GROQ_MODEL = 'openai/gpt-oss-120b'
FALLBACK_GROQ_MODELS = [
    'openai/gpt-oss-120b',
    'qwen/qwen3.8-27b',
    'openai/gpt-oss-20b',
]
GROQ_TIMEOUT_SECONDS = 15
GROQ_TOTAL_BUDGET_SECONDS = 25.0


def _resolve_groq_api_key(api_key=None):
    """Resolve Groq API key from explicit argument, encrypted PlatformSetting, or env var."""
    if api_key and str(api_key).strip():
        return str(api_key).strip()
    try:
        from app.models import get_platform_setting
        stored = get_platform_setting('groq_api_key', '')
        if stored and str(stored).strip():
            return str(stored).strip()
    except Exception:
        pass
    return (os.environ.get('GROQ_API_KEY') or '').strip()


def _safe_float(value, default=0.0):
    try:
        if value is None or value == '':
            return default
        num = float(value)
        if not math.isfinite(num):
            return default
        return num
    except (TypeError, ValueError):
        return default


def _clamp(val, lo, hi):
    if not isinstance(val, (int, float)) or not math.isfinite(val):
        return lo
    return max(lo, min(hi, val))


def _fallback_hold(reason_th, reason_en, model=DEFAULT_GROQ_MODEL, error=None):
    res = {
        'ok': False,
        'action': 'HOLD',
        'confidence': 0.0,
        'allocation_pct': 0.0,
        'stop_loss_pct': 3.0,
        'take_profit_pct': 6.0,
        'reason_th': reason_th,
        'reason_en': reason_en,
        'model': model,
    }
    if error:
        res['error'] = str(error)
    return res


def _extract_json_object(raw_text):
    """Strip markdown fences and parse JSON object defensively."""
    if not raw_text or not isinstance(raw_text, str):
        return None
    raw_clean = raw_text.strip()
    text = raw_clean
    # Strip ```json ... ``` or ``` ... ```
    fence_match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', raw_clean, re.DOTALL)
    if fence_match:
        text = fence_match.group(1).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except (ValueError, TypeError):
        pass

    # Fallback: extract outermost {...} from original text (handles } ``` inside strings)
    start = raw_clean.find('{')
    end = raw_clean.rfind('}')
    if start != -1 and end != -1 and end > start:
        try:
            parsed = json.loads(raw_clean[start:end + 1])
            if isinstance(parsed, dict):
                return parsed
        except (ValueError, TypeError):
            pass
    return None


def analyze_market_with_groq(
    symbol,
    market_snapshot,
    risk_level='MEDIUM',
    model=DEFAULT_GROQ_MODEL,
    api_key=None,
):
    """
    Call Groq's OpenAI-compatible chat completions API to analyze a crypto market snapshot.
    Always returns a normalized dict with keys:
      ok, action ('BUY'|'SELL'|'HOLD'), confidence (0-100), allocation_pct (10-100),
      stop_loss_pct, take_profit_pct, reason_th, reason_en, model.
    Never raises on network/parse failures — falls back safely to HOLD.
    """
    use_model = (model or DEFAULT_GROQ_MODEL).strip()
    key = _resolve_groq_api_key(api_key)
    if not key:
        return _fallback_hold(
            'ยังไม่ได้ตั้งค่า Groq API Key ในระบบ (ถือรอดูสถานการณ์)',
            'Groq API key is not configured; defaulting to safe HOLD.',
            model=use_model,
            error='missing_api_key',
        )

    risk = str(risk_level or 'MEDIUM').strip().upper()
    if risk not in ('LOW', 'MEDIUM', 'HIGH'):
        risk = 'MEDIUM'

    snapshot = market_snapshot if isinstance(market_snapshot, dict) else {}
    raw_recent = snapshot.get('recent_closes')
    recent_closes = raw_recent[-12:] if isinstance(raw_recent, list) else []
    compact_snapshot = {
        'symbol': symbol,
        'risk_level': risk,
        'price_thb': snapshot.get('price'),
        'pct_change_24h': snapshot.get('pct_change_24h'),
        'rsi_14': snapshot.get('rsi_14'),
        'ema_20': snapshot.get('ema_20'),
        'ema_50': snapshot.get('ema_50'),
        'bb_upper': snapshot.get('bb_upper'),
        'bb_mid': snapshot.get('bb_mid'),
        'bb_lower': snapshot.get('bb_lower'),
        'recent_closes': recent_closes,
        'position_qty': snapshot.get('position_qty', 0.0),
        'last_entry_price': snapshot.get('last_entry_price', 0.0),
    }

    system_prompt = (
        'You are an institutional quantitative crypto trading analyst for Bitkub (THB pairs). '
        'Analyze the provided market snapshot and risk profile, then respond ONLY with a valid JSON object '
        '(no markdown, no extra text) using this exact schema: '
        '{"action": "BUY"|"SELL"|"HOLD", "confidence": 0-100, "allocation_pct": 10-100, '
        '"stop_loss_pct": number, "take_profit_pct": number, '
        '"reason_th": "concise Thai explanation under 160 chars", '
        '"reason_en": "concise English explanation under 160 chars"}. '
        'Be disciplined: return HOLD if signals conflict or edge is weak. '
        'Only suggest SELL if position_qty > 0 or bearish reversal is clear.'
    )

    headers = {
        'Authorization': f'Bearer {key}',
        'Content-Type': 'application/json',
    }

    # Build ordered list of candidate models: requested model first, then active fallbacks
    candidate_models = [use_model]
    for fb in FALLBACK_GROQ_MODELS:
        if fb not in candidate_models:
            candidate_models.append(fb)

    last_error = None
    last_status = None
    deadline = time.monotonic() + GROQ_TOTAL_BUDGET_SECONDS

    for idx, active_model in enumerate(candidate_models):
        remaining = deadline - time.monotonic()
        if remaining <= 1.0:
            break
        req_timeout = min(GROQ_TIMEOUT_SECONDS, max(2.0, remaining))
        payload = {
            'model': active_model,
            'temperature': 0.2,
            'max_tokens': 600,
            'response_format': {'type': 'json_object'},
            'messages': [
                {'role': 'system', 'content': system_prompt},
                {'role': 'user', 'content': json.dumps(compact_snapshot, ensure_ascii=False)},
            ],
        }

        try:
            resp = requests.post(
                GROQ_API_URL,
                headers=headers,
                json=payload,
                timeout=req_timeout,
            )

            # Retry with next fallback model if requested model returns HTTP 404 (deprecated/unavailable)
            if resp.status_code == 404 and idx + 1 < len(candidate_models):
                logger.warning('Groq model %s returned 404; retrying with fallback %s', active_model, candidate_models[idx + 1])
                last_status = 404
                continue

            # Some models reject response_format=json_object with HTTP 400; retry once without it
            if resp.status_code == 400 and 'response_format' in payload:
                rem2 = deadline - time.monotonic()
                if rem2 > 1.0:
                    payload_no_fmt = {k: v for k, v in payload.items() if k != 'response_format'}
                    resp = requests.post(
                        GROQ_API_URL,
                        headers=headers,
                        json=payload_no_fmt,
                        timeout=min(GROQ_TIMEOUT_SECONDS, max(2.0, rem2)),
                    )

            if resp.status_code != 200:
                logger.warning('Groq API HTTP %s for %s (model=%s)', resp.status_code, symbol, active_model)
                last_status = resp.status_code
                if resp.status_code in (400, 404, 429, 500, 502, 503, 504) and idx + 1 < len(candidate_models):
                    continue
                return _fallback_hold(
                    f'Groq AI ตอบกลับผิดพลาด (HTTP {resp.status_code}) — ถือรอปลอดภัย',
                    f'Groq API returned HTTP {resp.status_code}; defaulting to HOLD.',
                    model=active_model,
                    error=f'http_{resp.status_code}',
                )

            body = resp.json()
            choices = body.get('choices') or []
            content = ''
            if choices and isinstance(choices[0], dict):
                content = ((choices[0].get('message') or {}).get('content')) or ''

            parsed = _extract_json_object(content)
            if not parsed:
                if idx + 1 < len(candidate_models):
                    last_error = 'invalid_json'
                    continue
                return _fallback_hold(
                    'ไม่สามารถอ่านผลลัพธ์ JSON จาก Groq AI ได้ — ถือรอปลอดภัย',
                    'Could not parse JSON decision from Groq AI; defaulting to HOLD.',
                    model=active_model,
                    error='invalid_json',
                )

            action = str(parsed.get('action') or 'HOLD').strip().upper()
            if action not in ('BUY', 'SELL', 'HOLD'):
                action = 'HOLD'

            confidence = _clamp(_safe_float(parsed.get('confidence'), 0.0), 0.0, 100.0)
            allocation_pct = _clamp(_safe_float(parsed.get('allocation_pct'), 50.0), 10.0, 100.0)
            stop_loss_pct = _clamp(_safe_float(parsed.get('stop_loss_pct'), 3.0), 0.5, 50.0)
            take_profit_pct = _clamp(_safe_float(parsed.get('take_profit_pct'), 6.0), 0.5, 200.0)
            reason_th = (str(parsed.get('reason_th') or '').strip() or f'สัญญาณ AI: {action} ({confidence:.0f}%)')[:240]
            reason_en = (str(parsed.get('reason_en') or '').strip() or f'AI signal: {action} ({confidence:.0f}%)')[:240]

            return {
                'ok': True,
                'action': action,
                'confidence': round(confidence, 1),
                'allocation_pct': round(allocation_pct, 1),
                'stop_loss_pct': round(stop_loss_pct, 2),
                'take_profit_pct': round(take_profit_pct, 2),
                'reason_th': reason_th,
                'reason_en': reason_en,
                'model': active_model,
            }

        except requests.Timeout:
            logger.warning('Groq API timeout for %s (model=%s)', symbol, active_model)
            return _fallback_hold(
                'การเชื่อมต่อ Groq AI หมดเวลา — ถือรอปลอดภัย',
                'Groq AI request timed out; defaulting to safe HOLD.',
                model=active_model,
                error='timeout',
            )
        except Exception as exc:
            logger.warning('Groq API error for %s: %s', symbol, exc)
            last_error = str(exc)
            return _fallback_hold(
                'เกิดข้อผิดพลาดในการวิเคราะห์ AI — ถือรอปลอดภัย',
                'Unexpected error during AI analysis; defaulting to safe HOLD.',
                model=active_model,
                error='request_error',
            )

    return _fallback_hold(
        f'Groq AI ไม่พร้อมใช้งาน (HTTP {last_status or "error"}) — ถือรอปลอดภัย',
        f'Groq AI unavailable (HTTP {last_status or last_error}); defaulting to safe HOLD.',
        model=use_model,
        error=f'http_{last_status}' if last_status else 'unavailable',
    )
