"""
External API & Gateway client for db.nutthawut.dev (MySQL Studio Pro).

Allows Stupid Bot (saving.nutthawut.dev) to authenticate with the centralized
db.nutthawut.dev External API & Gateway (/api/v1/external/*) using X-API-Key,
enabling centralized DB auditing, health telemetry, and gateway SQL/CRUD access.
"""

import os
import re
import time
from typing import Any, Optional
from urllib.parse import quote

import requests

DEFAULT_GATEWAY_URL = 'https://db.nutthawut.dev'
DEFAULT_GATEWAY_DB = 'bitkub_bot'
_IDENT_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}$')


def _validate_ident(value: str, label: str) -> str:
    clean = str(value or '').strip()
    if not _IDENT_RE.fullmatch(clean):
        raise ValueError(f'Invalid {label}')
    return clean

_HEALTH_CACHE: dict[str, Any] = {'ts': 0.0, 'ok': None, 'detail': ''}
_HEALTH_TTL_SEC = 60.0


def get_gateway_config() -> dict[str, str]:
    url = (os.environ.get('DB_GATEWAY_URL') or DEFAULT_GATEWAY_URL).strip().rstrip('/')
    api_key = (os.environ.get('DB_GATEWAY_API_KEY') or '').strip()
    db_name = (os.environ.get('DB_GATEWAY_DB') or DEFAULT_GATEWAY_DB).strip()
    return {'url': url, 'api_key': api_key, 'db': db_name}


def is_gateway_configured() -> bool:
    cfg = get_gateway_config()
    return bool(cfg['url'] and cfg['api_key'])


def _headers(api_key: str) -> dict[str, str]:
    return {
        'X-API-Key': api_key,
        'Accept': 'application/json',
        'Content-Type': 'application/json',
        'Origin': (os.environ.get('PUBLIC_BASE_URL') or 'https://saving.nutthawut.dev').strip().rstrip('/'),
    }


def gateway_health(force: bool = False, timeout: float = 4.0) -> dict[str, Any]:
    """Ping db.nutthawut.dev External API & Gateway /api/v1/external/health (60s cached)."""
    cfg = get_gateway_config()
    if not cfg['api_key']:
        return {'configured': False, 'ok': False, 'status': 'unconfigured'}

    now = time.monotonic()
    if not force and _HEALTH_CACHE['ok'] is not None and (now - _HEALTH_CACHE['ts']) < _HEALTH_TTL_SEC:
        return {
            'configured': True,
            'ok': bool(_HEALTH_CACHE['ok']),
            'status': 'ok' if _HEALTH_CACHE['ok'] else 'degraded',
            'detail': _HEALTH_CACHE['detail'],
            'gateway_url': cfg['url'],
        }

    try:
        resp = requests.get(
            f"{cfg['url']}/api/v1/external/health",
            headers=_headers(cfg['api_key']),
            timeout=timeout,
        )
        ok = resp.status_code == 200 and bool(resp.json().get('ok'))
        detail = 'connected' if ok else f'HTTP {resp.status_code}'
    except Exception as exc:
        ok = False
        detail = str(exc)[:120]

    _HEALTH_CACHE['ts'] = now
    _HEALTH_CACHE['ok'] = ok
    _HEALTH_CACHE['detail'] = detail
    return {
        'configured': True,
        'ok': ok,
        'status': 'ok' if ok else 'degraded',
        'detail': detail,
        'gateway_url': cfg['url'],
    }


def gateway_tables(db_name: Optional[str] = None, timeout: float = 8.0) -> dict[str, Any]:
    cfg = get_gateway_config()
    if not cfg['api_key']:
        return {'ok': False, 'error': 'DB_GATEWAY_API_KEY not configured'}
    target_db = db_name or cfg['db']
    resp = requests.get(
        f"{cfg['url']}/api/v1/external/tables",
        params={'database': target_db},
        headers=_headers(cfg['api_key']),
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def gateway_query(sql: str, db_name: Optional[str] = None, timeout: float = 10.0) -> dict[str, Any]:
    cfg = get_gateway_config()
    if not cfg['api_key']:
        return {'ok': False, 'error': 'DB_GATEWAY_API_KEY not configured'}
    target_db = db_name or cfg['db']
    resp = requests.post(
        f"{cfg['url']}/api/v1/external/query",
        headers=_headers(cfg['api_key']),
        json={'database': target_db, 'sql': sql},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def gateway_fetch_rows(
    table_name: str,
    db_name: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    timeout: float = 8.0,
) -> dict[str, Any]:
    cfg = get_gateway_config()
    if not cfg['api_key']:
        return {'ok': False, 'error': 'DB_GATEWAY_API_KEY not configured'}
    target_db = _validate_ident(db_name or cfg['db'], 'database name')
    safe_table = _validate_ident(table_name, 'table name')
    resp = requests.get(
        f"{cfg['url']}/api/v1/external/data/{quote(target_db, safe='')}/{quote(safe_table, safe='')}",
        params={'limit': limit, 'offset': offset},
        headers=_headers(cfg['api_key']),
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()
