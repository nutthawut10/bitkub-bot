import copy
import hashlib
import hmac
import json
import threading
import time
from datetime import datetime
from urllib.parse import urlencode
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

API_HOST = 'https://api.bitkub.com'
REQUEST_TIMEOUT = (4.0, 8.0)
TICKER_CACHE_TTL = 15.0
TICKER_STALE_TTL = 300.0
BALANCE_CACHE_TTL = 10.0
OHLC_CACHE_TTL = 45.0


class _TTLCache:
    """Thread-safe in-memory TTL cache."""

    def __init__(self):
        self._lock = threading.RLock()
        self._store = {}

    def get(self, key):
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if not entry:
                return None
            expires_at, value = entry
            if now >= expires_at:
                self._store.pop(key, None)
                return None
            return copy.deepcopy(value)

    def set(self, key, value, ttl: float):
        now = time.monotonic()
        expires_at = now + ttl
        with self._lock:
            if len(self._store) >= 256:
                expired = [k for k, (exp, _) in self._store.items() if now >= exp]
                for k in expired:
                    self._store.pop(k, None)
                if len(self._store) >= 512:
                    # Bound memory under bursts of unique OHLC/user cache keys
                    evict_order = sorted(self._store.items(), key=lambda kv: kv[1][0])
                    for k, _ in evict_order[:len(self._store) - 255]:
                        self._store.pop(k, None)
            self._store[key] = (expires_at, copy.deepcopy(value))

    def delete(self, key):
        with self._lock:
            self._store.pop(key, None)

    def delete_prefix(self, prefix: str):
        with self._lock:
            for k in [k for k in self._store if k.startswith(prefix)]:
                self._store.pop(k, None)

    def clear(self):
        with self._lock:
            self._store.clear()


def _create_shared_session() -> requests.Session:
    sess = requests.Session()
    retry = Retry(
        total=1,
        backoff_factor=0.25,
        status_forcelist=[502, 503, 504],
        allowed_methods=['GET'],
        raise_on_status=False,
    )
    adapter = HTTPAdapter(pool_connections=16, pool_maxsize=32, max_retries=retry)
    sess.mount('https://', adapter)
    sess.headers.update({'Accept': 'application/json'})
    return sess


_SHARED_SESSION = _create_shared_session()
_CACHE = _TTLCache()
_SERVER_TIME_LOCK = threading.Lock()
_SERVER_TIME_STATE = {'offset_ms': 0, 'expires_at': 0.0}
SERVER_TIME_CACHE_TTL = 300.0


class BitkubClient:
    def __init__(self, api_key, api_secret):
        self.api_key = api_key.strip() if api_key else ''
        self.api_secret = api_secret.strip() if api_secret else ''

    @staticmethod
    def _api_key_hash(api_key: str) -> str:
        return hashlib.sha256((api_key or '').encode('utf-8')).hexdigest()[:16]

    def invalidate_balance_cache(self):
        """Invalidate cached balance for this client's API key."""
        if self.api_key:
            _CACHE.delete(f'balances:{self._api_key_hash(self.api_key)}')

    @classmethod
    def clear_cache(cls):
        """Clear all cached ticker and balance entries."""
        _CACHE.clear()

    def _resolve_ticker_key(self, symbol, tickers):
        if not symbol or not tickers:
            return None
        sym_up = str(symbol).strip().upper()
        if sym_up in tickers:
            return sym_up
        if '_' in sym_up:
            base, quote = sym_up.split('_', 1)
            alt = f"{quote}_{base}"
            if alt in tickers:
                return alt
        return None

    def _get_timestamp(self):
        now_mono = time.monotonic()
        with _SERVER_TIME_LOCK:
            if now_mono < _SERVER_TIME_STATE['expires_at']:
                return int(time.time() * 1000) + _SERVER_TIME_STATE['offset_ms']
        try:
            local_before = int(time.time() * 1000)
            response = _SHARED_SESSION.get(f'{API_HOST}/api/v3/servertime', timeout=REQUEST_TIMEOUT)
            if response.status_code == 200:
                server_ts = int(response.text.strip())
                offset_ms = server_ts - local_before
                with _SERVER_TIME_LOCK:
                    _SERVER_TIME_STATE['offset_ms'] = offset_ms
                    _SERVER_TIME_STATE['expires_at'] = time.monotonic() + SERVER_TIME_CACHE_TTL
                return server_ts
        except Exception:
            pass
        return int(time.time() * 1000)

    def _parse_iso_timestamp(self, value):
        if isinstance(value, (int, float)):
            return int(value)
        if isinstance(value, str) and value:
            try:
                return int(datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp())
            except ValueError:
                pass
        return int(time.time())

    def _normalize_v4_crypto_history(self, resp):
        if not isinstance(resp, dict):
            return {'error': -1, 'message': 'Invalid API response'}
        if str(resp.get('code')) != '0':
            return {'error': resp.get('code', -1), 'message': resp.get('message', 'API error')}
        items = resp.get('data', {}).get('items', []) if isinstance(resp.get('data'), dict) else []
        normalized = []
        for item in items:
            normalized.append({
                'txn_id': item.get('txn_id', ''),
                'hash': item.get('hash') or item.get('txn_id', ''),
                'currency': item.get('symbol') or item.get('currency', ''),
                'amount': float(item.get('amount', 0) or 0),
                'status': item.get('status', ''),
                'time': self._parse_iso_timestamp(item.get('created_at') or item.get('completed_at')),
            })
        return {'error': 0, 'result': normalized}

    def _sign(self, payload_string):
        return hmac.new(
            self.api_secret.encode('utf-8'),
            payload_string.encode('utf-8'),
            hashlib.sha256
        ).hexdigest()

    def _secure_request(self, method, endpoint, payload=None):
        if payload is None:
            payload = {}
        ts = str(self._get_timestamp())

        # Prepare Body/Query
        if method == 'POST':
            body_str = json.dumps(payload, separators=(',', ':'), sort_keys=False)
            query_str = ''
        else:
            body_str = ''
            query_str = urlencode([(k, v) for k, v in payload.items()]) if payload else ''
            if query_str:
                query_str = '?' + query_str

        sig_path = endpoint + query_str
        payload_to_sign = f"{ts}{method}{sig_path}{body_str}"
        signature = self._sign(payload_to_sign)

        headers = {
            'Accept': 'application/json',
            'Content-Type': 'application/json',
            'X-BTK-APIKEY': self.api_key,
            'X-BTK-TIMESTAMP': ts,
            'X-BTK-SIGN': signature
        }

        url = f"{API_HOST}{endpoint}{query_str}"

        try:
            if method == 'POST':
                response = _SHARED_SESSION.post(url, headers=headers, data=body_str, timeout=REQUEST_TIMEOUT)
            else:
                response = _SHARED_SESSION.get(url, headers=headers, timeout=REQUEST_TIMEOUT)
        except requests.RequestException as e:
            return {'error': -1, 'message': str(e)}

        try:
            return response.json()
        except ValueError:
            return {'error': -1, 'message': f'Invalid API response ({response.status_code})'}

    def get_balances(self, use_cache=True):
        cache_key = f'balances:{self._api_key_hash(self.api_key)}' if self.api_key else None
        if use_cache and cache_key:
            cached = _CACHE.get(cache_key)
            if cached is not None:
                return cached

        resp = self._secure_request('GET', '/api/v4/wallet/balances')
        if not isinstance(resp, dict):
            return {'error': -1, 'message': 'Invalid API response'}
        if str(resp.get('code')) == '0' and isinstance(resp.get('data'), list):
            result = {}
            for item in resp['data']:
                currency = item.get('currency')
                if currency:
                    result[currency] = {
                        'available': float(item.get('available', 0) or 0),
                        'reserved': float(item.get('reserved', 0) or 0),
                    }
            normalized = {'error': 0, 'result': result}
            if cache_key:
                _CACHE.set(cache_key, normalized, BALANCE_CACHE_TTL)
            return normalized
        return {'error': resp.get('code', resp.get('error', -1)), 'message': resp.get('message', 'Failed to fetch balances')}

    def get_ticker(self, symbol=None, use_cache=True):
        data = _CACHE.get('ticker:all') if use_cache else None
        if data is None:
            try:
                response = _SHARED_SESSION.get(f'{API_HOST}/api/market/ticker', timeout=REQUEST_TIMEOUT)
                if response.status_code != 200:
                    data = _CACHE.get('ticker:last_good') if use_cache else None
                    if data is None:
                        return {'error': response.status_code, 'message': f'HTTP {response.status_code}'} if symbol is None else None
                else:
                    parsed = response.json()
                    if isinstance(parsed, dict) and 'error' not in parsed:
                        data = parsed
                        _CACHE.set('ticker:all', data, TICKER_CACHE_TTL)
                        _CACHE.set('ticker:last_good', data, TICKER_STALE_TTL)
                    else:
                        data = _CACHE.get('ticker:last_good') if use_cache else None
                        if data is None:
                            return parsed if symbol is None else None
            except (requests.RequestException, ValueError) as e:
                data = _CACHE.get('ticker:last_good') if use_cache else None
                if data is None:
                    return {'error': -1, 'message': str(e)} if symbol is None else None

        if symbol:
            key = self._resolve_ticker_key(symbol, data)
            return data.get(key) if key else None
        return data

    def place_bid(self, symbol, amount, rate, order_type='limit'):
        payload = {
            'sym': symbol,
            'amt': amount,
            'rat': rate,
            'typ': order_type
        }
        try:
            return self._secure_request('POST', '/api/v3/market/place-bid', payload)
        finally:
            self.invalidate_balance_cache()

    def place_ask(self, symbol, amount, rate, order_type='limit'):
        payload = {
            'sym': symbol,
            'amt': amount,
            'rat': rate,
            'typ': order_type
        }
        try:
            return self._secure_request('POST', '/api/v3/market/place-ask', payload)
        finally:
            self.invalidate_balance_cache()

    def get_my_open_orders(self, symbol):
        return self._secure_request('GET', '/api/v3/market/my-open-orders', {'sym': symbol})

    def get_history_ohlc(self, symbol, resolution, from_ts, to_ts, use_cache=True):
        # /tradingview/history — shared 45s TTL cache so all users share market candles
        sym_norm = str(symbol or '').strip().upper()
        res_norm = str(resolution or '').strip()
        try:
            from_bucket = int(from_ts) // 60
            to_bucket = int(to_ts) // 60
        except (TypeError, ValueError):
            from_bucket, to_bucket = 0, 0
        cache_key = f'ohlc:{sym_norm}:{res_norm}:{from_bucket}:{to_bucket}'
        if use_cache:
            cached = _CACHE.get(cache_key)
            if cached is not None:
                return cached

        params = {
            'symbol': symbol,
            'resolution': resolution,
            'from': from_ts,
            'to': to_ts
        }
        try:
            response = _SHARED_SESSION.get(f'{API_HOST}/tradingview/history', params=params, timeout=REQUEST_TIMEOUT)
            data = response.json()
            if use_cache and isinstance(data, dict) and data.get('s') == 'ok':
                _CACHE.set(cache_key, data, OHLC_CACHE_TTL)
            return data
        except (requests.RequestException, ValueError) as e:
            return {'s': 'error', 'message': str(e)}

    def get_crypto_deposit_history(self, p=1, limit=10):
        # /api/v4/crypto/deposits
        resp = self._secure_request('GET', '/api/v4/crypto/deposits', {'page': p, 'limit': limit})
        return self._normalize_v4_crypto_history(resp)

    def get_crypto_withdraw_history(self, p=1, limit=10):
        # /api/v4/crypto/withdraws
        resp = self._secure_request('GET', '/api/v4/crypto/withdraws', {'page': p, 'limit': limit})
        return self._normalize_v4_crypto_history(resp)

    def get_fiat_deposit_history(self, p=1, limit=10):
        # /api/v4/fiat/deposit/history
        return self._secure_request('GET', '/api/v4/fiat/deposit/history', {'page': p, 'limit': limit})

    def get_fiat_withdraw_history(self, p=1, limit=10):
        # /api/v4/fiat/withdraw/history
        return self._secure_request('GET', '/api/v4/fiat/withdraw/history', {'page': p, 'limit': limit})

    def get_my_order_history(self, symbol, p=1, limit=10):
        # /api/v3/market/my-order-history
        return self._secure_request('GET', '/api/v3/market/my-order-history', {'sym': symbol, 'p': p, 'lmt': limit})
