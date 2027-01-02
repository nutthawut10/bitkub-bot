"""Safe custom bot rules designed by members. No eval / exec."""

from __future__ import annotations

import json
import math

ALLOWED_METRICS = {
    'rsi',
    'ema',
    'price',
    'change_pct',
    'price_vs_ema_pct',
    'volume_ratio',
}
ALLOWED_OPS = {'<', '<=', '>', '>='}
ALLOWED_MATCH = {'ALL', 'ANY'}
MAX_RULES = 6


def _safe_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def sanitize_rule(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    metric = str(raw.get('metric') or '').strip().lower()
    op = str(raw.get('op') or '').strip()
    if metric not in ALLOWED_METRICS or op not in ALLOWED_OPS:
        return None
    value = _safe_float(raw.get('value'), None)
    if value is None or not math.isfinite(value):
        return None
    period = _safe_int(raw.get('period'), 14)
    lookback = _safe_int(raw.get('lookback'), 1)
    period = max(2, min(period, 200))
    lookback = max(1, min(lookback, 48))
    if metric == 'rsi':
        value = max(1.0, min(value, 99.0))
    elif metric == 'change_pct':
        value = max(-80.0, min(value, 80.0))
    elif metric == 'price_vs_ema_pct':
        value = max(-50.0, min(value, 50.0))
    elif metric == 'volume_ratio':
        value = max(0.1, min(value, 20.0))
    elif metric == 'price':
        value = max(0.0, value)
    return {
        'metric': metric,
        'op': op,
        'value': round(value, 8) if metric in ('price', 'ema') else round(value, 4),
        'period': period,
        'lookback': lookback,
    }


def sanitize_ruleset(raw) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else {}
        except Exception:
            raw = {}
    if not isinstance(raw, dict):
        raw = {}
    match = str(raw.get('match') or 'ALL').strip().upper()
    if match not in ALLOWED_MATCH:
        match = 'ALL'
    buy = []
    sell = []
    buy_raw = raw.get('buy') if isinstance(raw.get('buy'), list) else []
    sell_raw = raw.get('sell') if isinstance(raw.get('sell'), list) else []
    for item in buy_raw[:MAX_RULES]:
        cleaned = sanitize_rule(item)
        if cleaned:
            buy.append(cleaned)
    for item in sell_raw[:MAX_RULES]:
        cleaned = sanitize_rule(item)
        if cleaned:
            sell.append(cleaned)
    return {'match': match, 'buy': buy, 'sell': sell}


def dumps_ruleset(raw) -> str:
    return json.dumps(sanitize_ruleset(raw), ensure_ascii=False, separators=(',', ':'))


def ruleset_is_valid(raw) -> bool:
    data = sanitize_ruleset(raw)
    return bool(data['buy'] or data['sell'])


def _cmp(left, op, right) -> bool:
    if op == '<':
        return left < right
    if op == '<=':
        return left <= right
    if op == '>':
        return left > right
    if op == '>=':
        return left >= right
    return False


def metric_value(metric, closes, volumes, period, lookback, calculate_rsi, calculate_ema):
    if not closes:
        return None
    price = float(closes[-1])
    if metric == 'price':
        return price
    if metric == 'rsi':
        series = calculate_rsi(closes, period)
        return float(series[-1]) if series else None
    if metric == 'ema':
        series = calculate_ema(closes, period)
        return float(series[-1]) if series else None
    if metric == 'price_vs_ema_pct':
        series = calculate_ema(closes, period)
        if not series or series[-1] == 0:
            return None
        return ((price - float(series[-1])) / float(series[-1])) * 100.0
    if metric == 'change_pct':
        if len(closes) <= lookback:
            return None
        prev = float(closes[-1 - lookback])
        if prev == 0:
            return None
        return ((price - prev) / prev) * 100.0
    if metric == 'volume_ratio':
        if not volumes or len(volumes) < period + 1:
            return None
        window = [float(v or 0) for v in volumes[-period - 1:-1]]
        avg = sum(window) / len(window) if window else 0.0
        if avg <= 0:
            return None
        return float(volumes[-1] or 0) / avg
    return None


def evaluate_side(rules, match, closes, volumes, calculate_rsi, calculate_ema) -> bool:
    if not rules:
        return False
    results = []
    for rule in rules:
        value = metric_value(
            rule['metric'],
            closes,
            volumes,
            rule.get('period') or 14,
            rule.get('lookback') or 1,
            calculate_rsi,
            calculate_ema,
        )
        if value is None:
            results.append(False)
            continue
        results.append(_cmp(value, rule['op'], float(rule['value'])))
    if match == 'ANY':
        return any(results)
    return all(results)


def decide_custom_action(ruleset, closes, volumes, calculate_rsi, calculate_ema) -> str:
    data = sanitize_ruleset(ruleset)
    match = data['match']
    if evaluate_side(data['sell'], match, closes, volumes, calculate_rsi, calculate_ema):
        return 'SELL'
    if evaluate_side(data['buy'], match, closes, volumes, calculate_rsi, calculate_ema):
        return 'BUY'
    return ''
