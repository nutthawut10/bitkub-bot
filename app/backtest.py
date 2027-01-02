"""
Backtest & Forward Test Engine for Stupid Bot.

- Backtest: Fetches real historical OHLC candles from Bitkub (/tradingview/history)
  and simulates all 9 strategies (including Multi-Coin Fund Rebalance) with realistic
  fees, Stop-Loss / Take-Profit / Trailing Stop, Buy & Hold benchmark, and decision metrics.
- Forward Test: Tracks a bot's real recorded execution history (Paper Simulation or Live)
  marked-to-market against live Bitkub candles up to the current moment, plus evaluates
  the live real-time strategy signal (BUY / SELL / HOLD).
"""

from datetime import datetime, timedelta, timezone
import logging
import math
import threading
import time

from app.bitkub_client import BitkubClient
from app.models import TradeHistory, TradeSettings
from app.trading import (
    MIN_ORDER_THB,
    calculate_bollinger_bands,
    calculate_ema,
    calculate_rsi,
    parse_rebalance_basket,
    to_order_symbol,
)

STRATEGY_ALIASES = {
    'RSI_SCALP': 'RSI',
    'EMA_CROSS': 'TREND_EMA',
    'CDC_ACTION_ZONE': 'TREND_EMA',
    'MACD_TREND': 'TREND_EMA',
    'MACD': 'TREND_EMA',
    'BB': 'BREAKOUT',
}


def normalize_strategy_type(raw):
    key = str(raw or 'DCA').strip().upper()
    return STRATEGY_ALIASES.get(key, key)


def normalize_symbol(symbol):
    return to_order_symbol(symbol or 'BTC_THB')


def resolve_ticker_price(tickers, symbol):
    if not isinstance(tickers, dict) or 'error' in tickers:
        return 0.0
    sym = normalize_symbol(symbol)
    base = sym.split('_')[0] if '_' in sym else sym
    for key in (sym, f'THB_{base}', f'{base}_THB'):
        entry = tickers.get(key)
        if isinstance(entry, dict):
            try:
                return float(entry.get('last', 0.0) or 0.0)
            except (TypeError, ValueError):
                return 0.0
    return 0.0

logger = logging.getLogger(__name__)

# Short-lived in-memory OHLC cache for fast interactive backtesting (60s TTL)
_OHLC_CACHE_LOCK = threading.RLock()
_OHLC_CACHE = {}
_OHLC_CACHE_TTL = 60.0

DEFAULT_FEE_PCT = 0.25  # Bitkub standard spot fee 0.25%


def _pick_resolution(lookback_days, requested=None):
    """Choose a Bitkub TradingView resolution appropriate for the lookback window."""
    valid = {'15', '60', '240', '1D'}
    if requested and str(requested) in valid:
        req = str(requested)
        # Avoid asking for 15m candles over 180+ days (too many bars / truncated by exchange)
        if lookback_days <= 14:
            return req
        if lookback_days <= 60 and req in {'60', '240', '1D'}:
            return req
        if lookback_days <= 180 and req in {'240', '1D'}:
            return req
    if lookback_days <= 7:
        return '60'
    if lookback_days <= 45:
        return '60'
    if lookback_days <= 120:
        return '240'
    return '1D'


_BKK_TZ = timezone(timedelta(hours=7))


def fetch_ohlc_candles(symbol, resolution='60', lookback_days=30, client=None):
    """Fetch real historical OHLC candles from Bitkub /tradingview/history."""
    sym = normalize_symbol(symbol)
    res = str(resolution or '60')
    if res not in ('5', '15', '60', '240', '1D'):
        res = '60'
    days = max(1, min(int(lookback_days or 30), 2000))
    cache_key = (sym, res, days)

    now_mono = time.monotonic()
    with _OHLC_CACHE_LOCK:
        cached = _OHLC_CACHE.get(cache_key)
        if cached and now_mono < cached[0]:
            return cached[1]

    to_ts = int(time.time())
    # Add extra warmup bars for indicators (EMA50 / RSI14 / BB20)
    warmup_sec = {
        '15': 60 * 15 * 60,
        '60': 60 * 60 * 60,
        '240': 60 * 240 * 60,
        '1D': 60 * 86400,
    }.get(res, 60 * 3600)
    from_ts = max(0, to_ts - (days * 86400) - warmup_sec)

    api = client or BitkubClient('', '')
    raw = api.get_history_ohlc(sym, res, from_ts, to_ts)

    # Bitkub TradingView API sometimes expects THB_BTC instead of BTC_THB or vice versa
    if not isinstance(raw, dict) or not raw.get('c'):
        if '_' in sym:
            base, quote = sym.split('_', 1)
            alt = f"{quote}_{base}"
            raw = api.get_history_ohlc(alt, res, from_ts, to_ts)

    candles = []
    if isinstance(raw, dict) and raw.get('c') and raw.get('t'):
        closes = raw.get('c', [])
        opens = raw.get('o', closes)
        highs = raw.get('h', closes)
        lows = raw.get('l', closes)
        vols = raw.get('v', [0.0] * len(closes))
        times = raw.get('t', [])
        n = min(len(closes), len(times))
        for i in range(n):
            try:
                c = float(closes[i])
                if not math.isfinite(c) or c <= 0:
                    continue
                o = float(opens[i]) if i < len(opens) else c
                h = float(highs[i]) if i < len(highs) else c
                l = float(lows[i]) if i < len(lows) else c
                v = float(vols[i]) if i < len(vols) else 0.0
                candles.append({
                    't': int(times[i]),
                    'o': o if math.isfinite(o) and o > 0 else c,
                    'h': h if math.isfinite(h) and h > 0 else c,
                    'l': l if math.isfinite(l) and l > 0 else c,
                    'c': c,
                    'v': v if math.isfinite(v) and v >= 0 else 0.0,
                })
            except (TypeError, ValueError):
                continue

    candles.sort(key=lambda x: x['t'])

    with _OHLC_CACHE_LOCK:
        if candles:
            if len(_OHLC_CACHE) >= 128:
                expired = [k for k, (exp, _) in _OHLC_CACHE.items() if now_mono >= exp]
                for k in expired:
                    _OHLC_CACHE.pop(k, None)
                if len(_OHLC_CACHE) >= 256:
                    evict = sorted(_OHLC_CACHE.items(), key=lambda kv: kv[1][0])
                    for k, _ in evict[:len(_OHLC_CACHE) - 127]:
                        _OHLC_CACHE.pop(k, None)
            _OHLC_CACHE[cache_key] = (now_mono + _OHLC_CACHE_TTL, candles)
    return candles


def _format_ts_label(ts, span_days):
    dt = datetime.fromtimestamp(ts, tz=_BKK_TZ)
    if span_days <= 7:
        return dt.strftime('%d/%m %H:%M')
    return dt.strftime('%d/%m/%y')


def _downsample_indices(total, max_points=90):
    if total <= max_points:
        return list(range(total))
    step = (total - 1) / float(max_points - 1)
    idxs = sorted({int(round(i * step)) for i in range(max_points)})
    if idxs[-1] != total - 1:
        idxs.append(total - 1)
    return idxs


def _compute_metrics(initial_capital, equity_series, buy_hold_series, closed_pnls, total_trades, buy_count, sell_count, total_fees, bars_per_year):
    final_equity = equity_series[-1] if equity_series else initial_capital
    net_profit_thb = final_equity - initial_capital
    net_profit_pct = (net_profit_thb / initial_capital * 100.0) if initial_capital > 0 else 0.0

    bh_final = buy_hold_series[-1] if buy_hold_series else initial_capital
    bh_pct = ((bh_final - initial_capital) / initial_capital * 100.0) if initial_capital > 0 else 0.0
    alpha_pct = net_profit_pct - bh_pct

    # Max Drawdown
    peak = equity_series[0] if equity_series else initial_capital
    max_dd_pct = 0.0
    for eq in equity_series:
        if eq > peak:
            peak = eq
        if peak > 0:
            dd = (peak - eq) / peak * 100.0
            if dd > max_dd_pct:
                max_dd_pct = dd

    # Annualized Sharpe Ratio from bar returns
    returns = []
    for i in range(1, len(equity_series)):
        prev = equity_series[i - 1]
        if prev > 0:
            returns.append((equity_series[i] - prev) / prev)
    sharpe = 0.0
    if len(returns) >= 3:
        mean_r = sum(returns) / len(returns)
        var_r = sum((r - mean_r) ** 2 for r in returns) / len(returns)
        std_r = math.sqrt(var_r)
        if std_r > 1e-9:
            sharpe = (mean_r / std_r) * math.sqrt(max(1.0, bars_per_year))

    # Win rate & profit factor from closed trades
    wins = [p for p in closed_pnls if p > 0]
    losses = [abs(p) for p in closed_pnls if p < 0]
    if closed_pnls:
        win_rate_pct = len(wins) / len(closed_pnls) * 100.0
    else:
        win_rate_pct = 100.0 if net_profit_thb > 0 and total_trades > 0 else 0.0

    gross_win = sum(wins)
    gross_loss = sum(losses)
    if gross_loss > 0:
        profit_factor = gross_win / gross_loss
    elif gross_win > 0:
        profit_factor = 9.99
    else:
        profit_factor = 1.0 if net_profit_thb >= 0 else 0.0

    # Decision Verdict
    if net_profit_pct > 2.0 and alpha_pct >= 0 and max_dd_pct < 20.0:
        verdict = {
            'code': 'STRONG',
            'label_th': 'น่าสนใจมาก • ชนะตลาด (Outperforms)',
            'label_en': 'Strong • Outperforms Buy & Hold',
            'summary_th': f'ทำกำไร {net_profit_pct:+.2f}% เหนือกว่า Buy & Hold ({alpha_pct:+.2f}%) โดย Drawdown สูงสุดเพียง {max_dd_pct:.1f}%',
            'summary_en': f'Returned {net_profit_pct:+.2f}% beating Buy & Hold by {alpha_pct:+.2f}% with {max_dd_pct:.1f}% max drawdown.',
        }
    elif net_profit_pct > 0:
        verdict = {
            'code': 'GOOD',
            'label_th': 'ทำกำไรได้ • เหมาะเริ่มทดสอบ Forward',
            'label_en': 'Profitable • Ready for Forward Test',
            'summary_th': f'มีกำไรสุทธิ {net_profit_pct:+.2f}% (Drawdown {max_dd_pct:.1f}%) แนะนำเปิด Forward Test โหมดจำลองดูก่อนใช้เงินจริง',
            'summary_en': f'Positive return of {net_profit_pct:+.2f}% ({max_dd_pct:.1f}% max DD). Recommended to validate with Live Forward Test.',
        }
    elif abs(net_profit_pct) <= 2.0 and alpha_pct > 0:
        verdict = {
            'code': 'MODERATE',
            'label_th': 'ทรงตัว • ลดความเสี่ยงได้ดีกว่าถือเฉยๆ',
            'label_en': 'Defensive • Better Drawdown Control',
            'summary_th': f'ช่วยลดความเสียหายดีกว่า Buy & Hold ({alpha_pct:+.2f}%) ลองปรับ Stop-Loss หรือ Timeframe เพื่อเพิ่มโอกาสทำกำไร',
            'summary_en': f'Protected capital better than Buy & Hold ({alpha_pct:+.2f}%). Consider tuning SL/TP or timeframe.',
        }
    else:
        verdict = {
            'code': 'CAUTION',
            'label_th': 'ควรปรับพารามิเตอร์ก่อนใช้งานจริง',
            'label_en': 'Caution • Tune Parameters First',
            'summary_th': f'ช่วงย้อนหลังนี้ขาดทุน {net_profit_pct:.2f}% (Drawdown {max_dd_pct:.1f}%) แนะนำลองเปลี่ยน Timeframe, ตั้ง Stop-Loss หรือใช้โหมดจำลอง',
            'summary_en': f'Backtest returned {net_profit_pct:.2f}% ({max_dd_pct:.1f}% max DD). Adjust parameters or test another timeframe.',
        }

    return {
        'initial_capital': round(initial_capital, 2),
        'final_equity': round(final_equity, 2),
        'net_profit_thb': round(net_profit_thb, 2),
        'net_profit_pct': round(net_profit_pct, 2),
        'buy_hold_final': round(bh_final, 2),
        'buy_hold_pct': round(bh_pct, 2),
        'alpha_pct': round(alpha_pct, 2),
        'max_drawdown_pct': round(max_dd_pct, 2),
        'sharpe_ratio': round(sharpe, 2),
        'win_rate_pct': round(win_rate_pct, 1),
        'profit_factor': round(min(profit_factor, 99.9), 2),
        'total_trades': total_trades,
        'buy_count': buy_count,
        'sell_count': sell_count,
        'total_fees_thb': round(total_fees, 2),
        'verdict': verdict,
    }


def _last_val(val):
    if val is None:
        return None
    if isinstance(val, (list, tuple)):
        for item in reversed(val):
            if item is not None:
                return float(item)
        return None
    return float(val)


def _rsi_last(window, period):
    return _last_val(calculate_rsi(window, period))


def _ema_last(window, period):
    return _last_val(calculate_ema(window, period))


def _bb_last(window, period, mult):
    res = calculate_bollinger_bands(window, period, mult)
    if not isinstance(res, tuple) or len(res) != 3:
        return (None, None, None)
    return (_last_val(res[0]), _last_val(res[1]), _last_val(res[2]))


def _evaluate_signal_at_bar(strategy_type, closes, config, bar_idx, state):
    """Evaluate a deterministic trading signal at bar_idx using only past/current closes."""
    price = closes[bar_idx]
    window = closes[:bar_idx + 1]
    stype = normalize_strategy_type(strategy_type)

    p1 = int(float(config.get('period_1') or 14))
    p2 = int(float(config.get('period_2') or 50))
    p3 = int(float(config.get('period_3') or 7))
    buy_th = float(config.get('buy_threshold') or 30.0)
    sell_th = float(config.get('sell_threshold') or 70.0)

    if stype == 'DCA':
        interval = str(config.get('dca_interval') or 'daily').lower()
        step_sec = {'hourly': 3600, 'daily': 86400, 'weekly': 86400 * 7, 'monthly': 86400 * 30}.get(interval, 86400)
        ts = state['ts']
        if state['last_dca_ts'] is None or (ts - state['last_dca_ts']) >= step_sec:
            rsi_val = _rsi_last(window, 14)
            mult = 1.25 if (rsi_val is not None and rsi_val < 35.0) else 1.0
            state['last_dca_ts'] = ts
            reason = f'Smart DCA (RSI {rsi_val:.1f} -> 1.25x Dip)' if mult > 1.0 else 'Scheduled DCA'
            return ('BUY', mult, reason)
        return ('HOLD', 0.0, '')

    if stype == 'VALUE_AVG':
        ema_p = max(5, p1 if p1 >= 5 else 50)
        overheat = buy_th if buy_th > 0 else 10.0
        ema_val = _ema_last(window, ema_p)
        if ema_val is None or ema_val <= 0:
            return ('HOLD', 0.0, '')
        ts = state['ts']
        if state['last_dca_ts'] is not None and (ts - state['last_dca_ts']) < 86400:
            return ('HOLD', 0.0, '')
        diff_pct = (price - ema_val) / ema_val * 100.0
        if diff_pct <= -5.0:
            state['last_dca_ts'] = ts
            return ('BUY', 1.5, f'Deep Value ({diff_pct:.1f}% vs EMA{ema_p})')
        if diff_pct <= 0.0:
            state['last_dca_ts'] = ts
            return ('BUY', 1.2, f'Below EMA{ema_p} ({diff_pct:.1f}%)')
        if diff_pct < overheat:
            state['last_dca_ts'] = ts
            return ('BUY', 0.8, f'Fair Zone ({diff_pct:+.1f}%)')
        return ('HOLD', 0.0, f'Overheated ({diff_pct:+.1f}%)')

    if stype == 'RSI':
        rsi_p = max(2, p1 if p1 >= 2 else 14)
        ema_p = max(5, p2 if p2 >= 5 else 50)
        rsi_val = _rsi_last(window, rsi_p)
        ema_val = _ema_last(window, ema_p)
        if rsi_val is None:
            return ('HOLD', 0.0, '')
        if rsi_val <= buy_th and (ema_val is None or price >= ema_val * 0.92):
            return ('BUY', 1.0, f'RSI Oversold ({rsi_val:.1f} <= {buy_th:.0f})')
        if rsi_val >= sell_th:
            return ('SELL', 1.0, f'RSI Overbought ({rsi_val:.1f} >= {sell_th:.0f})')
        return ('HOLD', 0.0, '')

    if stype == 'TREND_EMA':
        fast_p = max(2, p1 if p1 >= 2 else 20)
        slow_p = max(fast_p + 1, p2 if p2 > fast_p else 50)
        if len(window) < slow_p + 2:
            return ('HOLD', 0.0, '')
        fast_now = _ema_last(window, fast_p)
        slow_now = _ema_last(window, slow_p)
        fast_prev = _ema_last(window[:-1], fast_p)
        slow_prev = _ema_last(window[:-1], slow_p)
        if None in (fast_now, slow_now, fast_prev, slow_prev):
            return ('HOLD', 0.0, '')
        if fast_prev <= slow_prev and fast_now > slow_now:
            return ('BUY', 1.0, f'Golden Cross EMA{fast_p}/{slow_p}')
        if fast_prev >= slow_prev and fast_now < slow_now:
            return ('SELL', 1.0, f'Death Cross EMA{fast_p}/{slow_p}')
        return ('HOLD', 0.0, '')

    if stype == 'GRID':
        lower = float(config.get('grid_lower') or 0.0)
        upper = float(config.get('grid_upper') or 0.0)
        levels = max(2, int(float(config.get('grid_levels') or 5)))
        if lower <= 0 or upper <= lower:
            # Auto-calibrate grid range from initial warmup window (+/- 8%)
            ref_slice = closes[max(0, bar_idx - 40):bar_idx + 1]
            mid = sum(ref_slice) / len(ref_slice)
            lower = state.setdefault('auto_grid_lower', mid * 0.92)
            upper = state.setdefault('auto_grid_upper', mid * 1.08)
        step = (upper - lower) / levels
        if step <= 0:
            return ('HOLD', 0.0, '')
        cur_lvl = max(0, min(levels, int((price - lower) / step)))
        prev_lvl = state.get('grid_level')
        state['grid_level'] = cur_lvl
        if prev_lvl is None:
            return ('BUY', 1.0, f'Grid Init L{cur_lvl}/{levels}')
        if cur_lvl < prev_lvl:
            return ('BUY', 1.0, f'Grid Buy L{cur_lvl}/{levels}')
        if cur_lvl > prev_lvl:
            return ('SELL', 1.0, f'Grid Sell L{cur_lvl}/{levels}')
        return ('HOLD', 0.0, '')

    if stype == 'BREAKOUT':
        bb_p = max(5, p1 if p1 >= 5 else 20)
        std_m = buy_th if 0.5 <= buy_th <= 4.0 else 2.0
        upper_b, mid_b, lower_b = _bb_last(window, bb_p, std_m)
        if upper_b is None:
            return ('HOLD', 0.0, '')
        if price > upper_b:
            return ('BUY', 1.0, f'BB Upper Breakout (> {upper_b:,.2f})')
        if price < mid_b:
            return ('SELL', 1.0, f'Below BB Mid ({mid_b:,.2f})')
        return ('HOLD', 0.0, '')

    if stype == 'MOMENTUM':
        f_p = max(2, p1 if p1 >= 2 else 9)
        s_p = max(f_p + 1, p2 if p2 > f_p else 21)
        r_p = max(2, p3 if p3 >= 2 else 7)
        ef = _ema_last(window, f_p)
        es = _ema_last(window, s_p)
        rv = _rsi_last(window, r_p)
        if None in (ef, es, rv):
            return ('HOLD', 0.0, '')
        if ef > es and 52.0 <= rv <= 78.0:
            return ('BUY', 1.0, f'Momentum Up (EMA{f_p}>{s_p}, RSI {rv:.1f})')
        if ef < es or rv >= 82.0:
            return ('SELL', 1.0, f'Momentum Fade (RSI {rv:.1f})')
        return ('HOLD', 0.0, '')

    if stype == 'LLM_AI':
        # Fast multi-factor AI proxy for historical backtest (EMA20/50 + RSI14 + BB)
        rsi_val = _rsi_last(window, 14)
        ema20 = _ema_last(window, 20)
        ema50 = _ema_last(window, 50)
        upper_b, mid_b, lower_b = _bb_last(window, 20, 2.0)
        if None in (rsi_val, ema20, ema50, upper_b, lower_b):
            return ('HOLD', 0.0, '')
        score = 50.0
        if ema20 > ema50:
            score += 18.0
        else:
            score -= 18.0
        if rsi_val < 35.0:
            score += 22.0
        elif rsi_val > 70.0:
            score -= 24.0
        elif 45.0 <= rsi_val <= 62.0 and ema20 > ema50:
            score += 10.0
        if price <= lower_b * 1.01:
            score += 15.0
        elif price >= upper_b * 0.99:
            score -= 15.0
        conf_min = float(config.get('ai_confidence_min') or 70.0)
        if score >= conf_min:
            return ('BUY', 1.0, f'AI Multi-Factor BUY (Conf {min(99, score):.0f}%)')
        if (100.0 - score) >= conf_min:
            return ('SELL', 1.0, f'AI Multi-Factor SELL (Conf {min(99, 100 - score):.0f}%)')
        return ('HOLD', 0.0, '')

    return ('HOLD', 0.0, '')


def _run_rebalance_backtest(config, lookback_days, initial_capital, fee_pct, resolution, client=None, basket_candles=None, slippage_pct=0.0):
    """Simulate Single-Coin or Multi-Coin Fund Rebalance on real historical OHLC data."""
    basket = parse_rebalance_basket(config.get('rebalance_basket'))
    symbol = normalize_symbol(config.get('symbol') or 'BTC_THB')
    threshold = max(1.0, float(config.get('rebalance_threshold') or 5.0))
    fee_rate = max(0.0, float(fee_pct)) / 100.0
    slip_rate = max(0.0, min(float(slippage_pct or 0.0), 5.0)) / 100.0

    if not basket:
        target_pct = max(5.0, min(95.0, float(config.get('target_percent') or 50.0)))
        basket = [
            {'symbol': symbol, 'target_pct': target_pct},
            {'symbol': 'THB', 'target_pct': round(100.0 - target_pct, 2)},
        ]

    # Normalize basket weights to 100% so >100% baskets never create negative cash / free leverage
    total_target_pct = sum(float(item.get('target_pct') or 0.0) for item in basket)
    if total_target_pct <= 0:
        return {'ok': False, 'error': 'Rebalance basket weights must sum to > 0%.'}
    basket = [
        {**item, 'target_pct': (float(item['target_pct']) / total_target_pct) * 100.0}
        for item in basket
    ]

    coin_legs = [item for item in basket if item['symbol'] != 'THB']
    if not coin_legs:
        return {'ok': False, 'error': 'Rebalance basket must include at least one coin.'}

    # Fetch candles for every coin in the basket
    series_map = {}
    for leg in coin_legs:
        sym = leg['symbol']
        if basket_candles and sym in basket_candles:
            c_list = basket_candles[sym]
        else:
            c_list = fetch_ohlc_candles(sym, resolution, lookback_days, client=client)
        if not c_list:
            return {'ok': False, 'error': f'No historical candles available for {sym}.'}
        series_map[sym] = c_list

    # Align timestamps across all coins using the primary coin's timeline
    primary_sym = coin_legs[0]['symbol']
    cutoff_ts = series_map[primary_sym][-1]['t'] - (lookback_days * 86400)
    primary_candles = [c for c in series_map[primary_sym] if c['t'] >= cutoff_ts]
    if len(primary_candles) < 5:
        primary_candles = series_map[primary_sym][-min(len(series_map[primary_sym]), 60):]

    # Build lookup for secondary coins (forward-fill last known price; 0.0 before listing to avoid look-ahead)
    price_maps = {}
    for sym, c_list in series_map.items():
        price_maps[sym] = [(c['t'], c['c']) for c in c_list]

    def price_at(sym, ts):
        arr = price_maps[sym]
        if not arr or ts < arr[0][0]:
            return 0.0
        lo, hi = 0, len(arr) - 1
        best = arr[0][1]
        while lo <= hi:
            mid = (lo + hi) // 2
            if arr[mid][0] <= ts:
                best = arr[mid][1]
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    # Initialize portfolio at bar 0 with target weights
    t0 = primary_candles[0]['t']
    cash_thb = initial_capital
    holdings = {leg['symbol']: 0.0 for leg in coin_legs}
    total_fees = 0.0
    trades = []
    buy_markers = []
    sell_markers = []
    closed_pnls = []
    avg_cost = {leg['symbol']: 0.0 for leg in coin_legs}

    # Initial allocation
    for leg in coin_legs:
        sym = leg['symbol']
        p = price_at(sym, t0)
        alloc_thb = initial_capital * (leg['target_pct'] / 100.0)
        if alloc_thb >= MIN_ORDER_THB and p > 0:
            exec_p = p * (1.0 + slip_rate)
            fee = alloc_thb * fee_rate
            qty = (alloc_thb - fee) / exec_p
            holdings[sym] = qty
            avg_cost[sym] = alloc_thb / qty if qty > 0 else exec_p
            cash_thb -= alloc_thb
            total_fees += fee
            trades.append({
                't': t0,
                'time': _format_ts_label(t0, lookback_days),
                'symbol': sym,
                'side': 'BUY',
                'price': round(exec_p, 4),
                'amount': round(qty, 6),
                'cost_thb': round(alloc_thb, 2),
                'pnl_thb': 0.0,
                'reason': f'Init Fund {leg["target_pct"]:.0f}%',
            })

    # Buy & Hold benchmark (100% into primary coin at t0)
    bh_qty = (initial_capital * (1.0 - fee_rate)) / primary_candles[0]['c']

    equity_full = []
    bh_full = []
    price_full = []
    ts_full = []
    buy_count = len(trades)
    sell_count = 0

    for idx, bar in enumerate(primary_candles):
        ts = bar['t']
        cur_prices = {leg['symbol']: price_at(leg['symbol'], ts) for leg in coin_legs}
        total_val = cash_thb + sum(holdings[s] * cur_prices[s] for s in holdings)

        if idx > 0 and total_val > 0:
            # 1. SELL overweight coins first
            for leg in coin_legs:
                sym = leg['symbol']
                p = cur_prices[sym]
                val = holdings[sym] * p
                cur_pct = val / total_val * 100.0
                diff_pct = cur_pct - leg['target_pct']
                if diff_pct >= threshold:
                    sell_thb = (diff_pct / 100.0) * total_val
                    if sell_thb >= MIN_ORDER_THB and p > 0:
                        exec_p = p * (1.0 - slip_rate)
                        sell_qty = min(holdings[sym], sell_thb / p)
                        gross = sell_qty * exec_p
                        fee = gross * fee_rate
                        net = gross - fee
                        pnl = (exec_p - avg_cost[sym]) * sell_qty - fee if avg_cost[sym] > 0 else 0.0
                        holdings[sym] -= sell_qty
                        cash_thb += net
                        total_fees += fee
                        sell_count += 1
                        closed_pnls.append(pnl)
                        trades.append({
                            't': ts,
                            'time': _format_ts_label(ts, lookback_days),
                            'symbol': sym,
                            'side': 'SELL',
                            'price': round(exec_p, 4),
                            'amount': round(sell_qty, 6),
                            'cost_thb': round(gross, 2),
                            'pnl_thb': round(pnl, 2),
                            'reason': f'Rebalance Trim ({cur_pct:.1f}% -> {leg["target_pct"]:.0f}%)',
                        })
                        if sym == primary_sym:
                            sell_markers.append((idx, exec_p))

            # 2. BUY underweight coins second
            total_val = cash_thb + sum(holdings[s] * cur_prices[s] for s in holdings)
            for leg in coin_legs:
                sym = leg['symbol']
                p = cur_prices[sym]
                val = holdings[sym] * p
                cur_pct = val / total_val * 100.0
                diff_pct = leg['target_pct'] - cur_pct
                if diff_pct >= threshold:
                    buy_thb = min(cash_thb, (diff_pct / 100.0) * total_val)
                    if buy_thb >= MIN_ORDER_THB and p > 0:
                        exec_p = p * (1.0 + slip_rate)
                        fee = buy_thb * fee_rate
                        qty = (buy_thb - fee) / exec_p
                        old_qty = holdings[sym]
                        if old_qty + qty > 0:
                            avg_cost[sym] = (old_qty * avg_cost[sym] + buy_thb) / (old_qty + qty)
                        holdings[sym] += qty
                        cash_thb -= buy_thb
                        total_fees += fee
                        buy_count += 1
                        trades.append({
                            't': ts,
                            'time': _format_ts_label(ts, lookback_days),
                            'symbol': sym,
                            'side': 'BUY',
                            'price': round(exec_p, 4),
                            'amount': round(qty, 6),
                            'cost_thb': round(buy_thb, 2),
                            'pnl_thb': 0.0,
                            'reason': f'Rebalance Add ({cur_pct:.1f}% -> {leg["target_pct"]:.0f}%)',
                        })
                        if sym == primary_sym:
                            buy_markers.append((idx, exec_p))

        eq = cash_thb + sum(holdings[s] * cur_prices[s] for s in holdings)
        equity_full.append(eq)
        bh_full.append(bh_qty * bar['c'])
        price_full.append(bar['c'])
        ts_full.append(ts)

    sample_idxs = _downsample_indices(len(equity_full), 90)
    idx_map = {orig: pos for pos, orig in enumerate(sample_idxs)}

    labels = [_format_ts_label(ts_full[i], lookback_days) for i in sample_idxs]
    eq_curve = [round(equity_full[i], 2) for i in sample_idxs]
    bh_curve = [round(bh_full[i], 2) for i in sample_idxs]
    price_curve = [round(price_full[i], 4) for i in sample_idxs]

    buy_pts = [None] * len(sample_idxs)
    sell_pts = [None] * len(sample_idxs)
    for orig_i, p in buy_markers:
        nearest = min(sample_idxs, key=lambda s: abs(s - orig_i))
        buy_pts[idx_map[nearest]] = round(p, 4)
    for orig_i, p in sell_markers:
        nearest = min(sample_idxs, key=lambda s: abs(s - orig_i))
        sell_pts[idx_map[nearest]] = round(p, 4)

    bars_per_year = {'15': 35040, '60': 8760, '240': 2190, '1D': 365}.get(resolution, 8760)
    metrics = _compute_metrics(
        initial_capital, equity_full, bh_full, closed_pnls,
        len(trades), buy_count, sell_count, total_fees, bars_per_year
    )
    deployed_pct = min(100.0, sum(leg['target_pct'] for leg in coin_legs))
    metrics['deployed_capital'] = round(initial_capital * deployed_pct / 100.0, 2)
    metrics['deployed_pct'] = round(deployed_pct, 1)

    basket_desc = ' / '.join(f"{b['symbol'].replace('_THB', '')} {b['target_pct']:.0f}%" for b in basket)
    return {
        'ok': True,
        'mode': 'backtest',
        'strategy_type': 'REBALANCE',
        'symbol': primary_sym,
        'lookback_days': lookback_days,
        'resolution': resolution,
        'candle_count': len(primary_candles),
        'labels': labels,
        'equity_curve': eq_curve,
        'buy_hold_curve': bh_curve,
        'price_curve': price_curve,
        'buy_markers': buy_pts,
        'sell_markers': sell_pts,
        'metrics': metrics,
        'trades': list(reversed(trades[-40:])),
        'note_th': f'จำลอง Rebalance แบบกองทุน ({basket_desc}) จากราคาจริงย้อนหลัง {lookback_days} วัน บน Bitkub (ค่าธรรมเนียม {fee_pct}%)',
        'note_en': f'Fund Rebalance simulation ({basket_desc}) using {lookback_days}d real Bitkub OHLC (fee {fee_pct}%).',
    }


def run_strategy_backtest(config, lookback_days=30, initial_capital=100000.0, fee_pct=DEFAULT_FEE_PCT, client=None, candles=None, basket_candles=None, slippage_pct=None):
    """Run a realistic historical backtest for any of the 9 strategies on real Bitkub OHLC."""
    lookback_days = max(1, min(int(lookback_days or 30), 2000))
    initial_capital = max(1000.0, float(initial_capital or 100000.0))
    fee_pct = max(0.0, min(float(fee_pct if fee_pct is not None else DEFAULT_FEE_PCT), 5.0))
    fee_rate = fee_pct / 100.0
    slippage_pct = max(0.0, min(float(slippage_pct if slippage_pct is not None else (config.get('slippage_pct') if config.get('slippage_pct') is not None else 0.0)), 5.0))
    slip_rate = slippage_pct / 100.0

    stype = normalize_strategy_type(config.get('strategy_type') or 'DCA')
    symbol = normalize_symbol(config.get('symbol') or 'BTC_THB')
    resolution = _pick_resolution(lookback_days, config.get('timeframe'))

    if stype == 'REBALANCE':
        return _run_rebalance_backtest(
            config, lookback_days, initial_capital, fee_pct, resolution,
            client=client, basket_candles=basket_candles, slippage_pct=slippage_pct
        )

    all_candles = candles if candles is not None else fetch_ohlc_candles(symbol, resolution, lookback_days, client=client)
    if not all_candles or len(all_candles) < 10:
        return {
            'ok': False,
            'error': f'ไม่พบข้อมูลกราฟย้อนหลังเพียงพอสำหรับ {symbol} (ต้องการอย่างน้อย 10 แท่งเทียน)',
        }

    closes = [c['c'] for c in all_candles]
    cutoff_ts = all_candles[-1]['t'] - (lookback_days * 86400)
    start_idx = 0
    for i, c in enumerate(all_candles):
        if c['t'] >= cutoff_ts:
            start_idx = i
            break
    # Ensure at least 10 bars in test window
    if len(all_candles) - start_idx < 10:
        start_idx = max(0, len(all_candles) - min(len(all_candles), 30))

    cash_thb = initial_capital
    qty = 0.0
    avg_entry = 0.0
    highest_price = 0.0
    total_fees = 0.0

    sl_pct = max(0.0, float(config.get('stop_loss_pct') or 0.0))
    tp_pct = max(0.0, float(config.get('take_profit_pct') or 0.0))
    trail_pct = max(0.0, float(config.get('trailing_stop_pct') or 0.0))
    cd_raw = config.get('cooldown_minutes')
    cooldown_sec = max(0, int(float(15 if cd_raw is None else cd_raw))) * 60

    # Signal-based strategies enter once when flat (avoid pyramiding 60+ consecutive bars)
    is_signal_strategy = stype in ('RSI', 'TREND_EMA', 'BREAKOUT', 'MOMENTUM', 'LLM_AI')

    # Determine per-order THB size
    raw_order = float(config.get('dca_amount') or config.get('budget') or 0.0)
    if stype in ('DCA', 'VALUE_AVG'):
        base_order_thb = raw_order if raw_order >= MIN_ORDER_THB else max(500.0, initial_capital * 0.05)
    elif stype == 'GRID':
        levels = max(2, int(float(config.get('grid_levels') or 5)))
        base_order_thb = raw_order if raw_order >= MIN_ORDER_THB else (initial_capital / levels)
    else:
        # For signal-based strategies, allocate meaningful position size (at least 25% of capital or configured amount)
        base_order_thb = max(raw_order, initial_capital * 0.5) if raw_order >= MIN_ORDER_THB else initial_capital * 0.8

    bh_qty = (initial_capital * (1.0 - fee_rate)) / all_candles[start_idx]['c']
    deployed_capital = 0.0

    equity_full = []
    bh_full = []
    price_full = []
    ts_full = []
    buy_markers = []
    sell_markers = []
    trades = []
    closed_pnls = []
    buy_count = 0
    sell_count = 0
    last_trade_ts = None

    state = {'last_dca_ts': None, 'grid_level': None, 'ts': 0}

    for i in range(start_idx, len(all_candles)):
        bar = all_candles[i]
        ts = bar['t']
        price = bar['c']
        state['ts'] = ts

        if qty > 0 and price > highest_price:
            highest_price = price

        # 1. Universal Risk Management Exit Check (SL / TP / Trailing Stop)
        risk_exit_reason = None
        if qty > 0 and avg_entry > 0:
            pnl_pct = (price - avg_entry) / avg_entry * 100.0
            if sl_pct > 0 and pnl_pct <= -sl_pct:
                risk_exit_reason = f'Stop-Loss ({pnl_pct:.1f}%)'
            elif tp_pct > 0 and pnl_pct >= tp_pct:
                risk_exit_reason = f'Take-Profit (+{pnl_pct:.1f}%)'
            elif trail_pct > 0 and highest_price > avg_entry:
                drop_from_high = (highest_price - price) / highest_price * 100.0
                if drop_from_high >= trail_pct:
                    risk_exit_reason = f'Trailing Stop (-{drop_from_high:.1f}% from peak)'

        rel_idx = i - start_idx

        if risk_exit_reason:
            exec_price = price * (1.0 - slip_rate)
            gross = qty * exec_price
            if gross >= MIN_ORDER_THB:
                fee = gross * fee_rate
                net = gross - fee
                pnl = (exec_price - avg_entry) * qty - fee
                cash_thb += net
                total_fees += fee
                closed_pnls.append(pnl)
                sell_count += 1
                trades.append({
                    't': ts,
                    'time': _format_ts_label(ts, lookback_days),
                    'symbol': symbol,
                    'side': 'SELL',
                    'price': round(exec_price, 4),
                    'amount': round(qty, 6),
                    'cost_thb': round(gross, 2),
                    'pnl_thb': round(pnl, 2),
                    'reason': risk_exit_reason,
                })
                sell_markers.append((rel_idx, exec_price))
                qty = 0.0
                avg_entry = 0.0
                highest_price = 0.0
                last_trade_ts = ts
        else:
            in_cooldown = (last_trade_ts is not None and (ts - last_trade_ts) < cooldown_sec and stype not in ('DCA', 'VALUE_AVG'))
            if not in_cooldown:
                action, mult, reason = _evaluate_signal_at_bar(stype, closes, config, i, state)
                if action == 'BUY' and cash_thb >= MIN_ORDER_THB and (not is_signal_strategy or qty <= 1e-10):
                    spend = min(cash_thb, base_order_thb * max(0.1, mult))
                    if spend >= MIN_ORDER_THB:
                        exec_price = price * (1.0 + slip_rate)
                        fee = spend * fee_rate
                        bought = (spend - fee) / exec_price
                        if qty + bought > 0:
                            avg_entry = (qty * avg_entry + spend) / (qty + bought)
                        qty += bought
                        highest_price = max(highest_price, exec_price)
                        cash_thb -= spend
                        deployed_capital = max(deployed_capital, initial_capital - cash_thb)
                        total_fees += fee
                        buy_count += 1
                        last_trade_ts = ts
                        trades.append({
                            't': ts,
                            'time': _format_ts_label(ts, lookback_days),
                            'symbol': symbol,
                            'side': 'BUY',
                            'price': round(exec_price, 4),
                            'amount': round(bought, 6),
                            'cost_thb': round(spend, 2),
                            'pnl_thb': 0.0,
                            'reason': reason,
                        })
                        buy_markers.append((rel_idx, exec_price))
                elif action == 'SELL' and qty > 0:
                    sell_qty = min(qty, (base_order_thb / price)) if stype == 'GRID' else qty
                    exec_price = price * (1.0 - slip_rate)
                    gross = sell_qty * exec_price
                    if gross >= MIN_ORDER_THB:
                        fee = gross * fee_rate
                        net = gross - fee
                        pnl = (exec_price - avg_entry) * sell_qty - fee if avg_entry > 0 else 0.0
                        qty -= sell_qty
                        if qty <= 1e-10:
                            qty = 0.0
                            avg_entry = 0.0
                            highest_price = 0.0
                        cash_thb += net
                        total_fees += fee
                        closed_pnls.append(pnl)
                        sell_count += 1
                        last_trade_ts = ts
                        trades.append({
                            't': ts,
                            'time': _format_ts_label(ts, lookback_days),
                            'symbol': symbol,
                            'side': 'SELL',
                            'price': round(exec_price, 4),
                            'amount': round(sell_qty, 6),
                            'cost_thb': round(gross, 2),
                            'pnl_thb': round(pnl, 2),
                            'reason': reason,
                        })
                        sell_markers.append((rel_idx, exec_price))

        equity_full.append(cash_thb + qty * price)
        bh_full.append(bh_qty * price)
        price_full.append(price)
        ts_full.append(ts)

    sample_idxs = _downsample_indices(len(equity_full), 90)
    idx_map = {orig: pos for pos, orig in enumerate(sample_idxs)}

    labels = [_format_ts_label(ts_full[i], lookback_days) for i in sample_idxs]
    eq_curve = [round(equity_full[i], 2) for i in sample_idxs]
    bh_curve = [round(bh_full[i], 2) for i in sample_idxs]
    price_curve = [round(price_full[i], 4) for i in sample_idxs]

    buy_pts = [None] * len(sample_idxs)
    sell_pts = [None] * len(sample_idxs)
    for orig_i, p in buy_markers:
        nearest = min(sample_idxs, key=lambda s: abs(s - orig_i))
        buy_pts[idx_map[nearest]] = round(p, 4)
    for orig_i, p in sell_markers:
        nearest = min(sample_idxs, key=lambda s: abs(s - orig_i))
        sell_pts[idx_map[nearest]] = round(p, 4)

    bars_per_year = {'15': 35040, '60': 8760, '240': 2190, '1D': 365}.get(resolution, 8760)
    metrics = _compute_metrics(
        initial_capital, equity_full, bh_full, closed_pnls,
        len(trades), buy_count, sell_count, total_fees, bars_per_year
    )
    metrics['deployed_capital'] = round(deployed_capital, 2)
    metrics['deployed_pct'] = round((deployed_capital / initial_capital * 100.0) if initial_capital > 0 else 0.0, 1)

    if stype == 'LLM_AI':
        note_th = f'จำลอง {symbol} ย้อนหลัง {lookback_days} วันด้วย AI Multi-Factor Proxy (EMA20/50 + RSI14 + BB) บนราคาจริงจาก Bitkub'
        note_en = f'Backtested {symbol} over {lookback_days}d using deterministic AI Multi-Factor Proxy on real Bitkub OHLC.'
    else:
        note_th = f'จำลองกลยุทธ์ {stype} บนคู่ {symbol} ด้วยข้อมูลราคาจริงย้อนหลัง {lookback_days} วัน (TF {resolution}, ค่าธรรมเนียม {fee_pct}%)'
        note_en = f'Simulated {stype} on {symbol} using {lookback_days}d real Bitkub OHLC (TF {resolution}, fee {fee_pct}%).'

    return {
        'ok': True,
        'mode': 'backtest',
        'strategy_type': stype,
        'symbol': symbol,
        'lookback_days': lookback_days,
        'resolution': resolution,
        'candle_count': len(equity_full),
        'labels': labels,
        'equity_curve': eq_curve,
        'buy_hold_curve': bh_curve,
        'price_curve': price_curve,
        'buy_markers': buy_pts,
        'sell_markers': sell_pts,
        'metrics': metrics,
        'trades': list(reversed(trades[-40:])),
        'note_th': note_th,
        'note_en': note_en,
    }


def build_forward_test_report(strategy: TradeSettings, user, client=None, lookback_days=14, candles=None):
    """
    Build a real-time Forward Test report for an existing bot:
    - Replays the bot's real recorded TradeHistory (Paper Simulation or Live) against
      real live Bitkub OHLC candles up to RIGHT NOW.
    - Evaluates the live current market signal (BUY / SELL / HOLD) right now.
    """
    api = client or BitkubClient('', '')
    symbol = normalize_symbol(strategy.symbol or 'BTC_THB')
    stype = normalize_strategy_type(strategy.strategy_type or 'DCA')
    resolution = _pick_resolution(lookback_days, strategy.timeframe or '60')

    # Fetch real trades executed by this bot
    bot_trades = (
        TradeHistory.query
        .filter_by(user_id=user.id, strategy_id=strategy.id)
        .order_by(TradeHistory.timestamp.asc())
        .all()
    )

    # Determine time window from first trade (or lookback_days) up to NOW
    if bot_trades and bot_trades[0].timestamp:
        days_since_first = max(1, int((datetime.utcnow() - bot_trades[0].timestamp).total_seconds() // 86400) + 1)
        span_days = max(min(days_since_first, 90), min(lookback_days, 14))
    else:
        span_days = max(1, min(int(lookback_days or 14), 90))

    all_candles = candles if candles is not None else fetch_ohlc_candles(symbol, resolution, span_days, client=api)
    tickers = api.get_ticker() if candles is None else {}
    live_price = resolve_ticker_price(tickers, symbol) if isinstance(tickers, dict) else 0.0
    if live_price <= 0 and all_candles:
        live_price = all_candles[-1]['c']

    # Evaluate LIVE signal on latest Bitkub candles
    closes = [c['c'] for c in all_candles] if all_candles else ([live_price] if live_price > 0 else [])
    rsi_now = _rsi_last(closes, 14) if len(closes) >= 15 else None
    ema20_now = _ema_last(closes, 20) if len(closes) >= 20 else None
    ema50_now = _ema_last(closes, 50) if len(closes) >= 50 else None

    config_dict = {
        'strategy_type': stype,
        'symbol': symbol,
        'dca_amount': strategy.dca_amount,
        'dca_interval': strategy.dca_interval,
        'timeframe': strategy.timeframe,
        'period_1': strategy.period_1,
        'period_2': strategy.period_2,
        'period_3': strategy.period_3,
        'buy_threshold': strategy.buy_threshold,
        'sell_threshold': strategy.sell_threshold,
        'grid_lower': strategy.grid_lower,
        'grid_upper': strategy.grid_upper,
        'grid_levels': strategy.grid_levels,
        'stop_loss_pct': strategy.stop_loss_pct,
        'take_profit_pct': strategy.take_profit_pct,
        'trailing_stop_pct': strategy.trailing_stop_pct,
        'ai_confidence_min': getattr(strategy, 'ai_confidence_min', 70.0),
        'rebalance_basket': getattr(strategy, 'rebalance_basket', ''),
        'rebalance_threshold': strategy.rebalance_threshold,
        'target_percent': strategy.target_percent,
    }

    live_action, live_reason = 'HOLD', 'รอสัญญาณตลาดที่เหมาะสม'
    if len(closes) >= 5:
        if stype == 'REBALANCE':
            live_action, live_reason = 'HOLD', 'เฝ้าติดตามสัดส่วนพอร์ตเทียบกับเป้าหมายแบบเรียลไทม์'
        else:
            last_dca_ts = None
            if bot_trades and bot_trades[-1].timestamp:
                last_dca_ts = int(bot_trades[-1].timestamp.replace(tzinfo=timezone.utc).timestamp())
            elif getattr(strategy, 'last_run', None):
                last_dca_ts = int(strategy.last_run.replace(tzinfo=timezone.utc).timestamp())
            grid_level = None
            if stype == 'GRID':
                anchor = float(getattr(strategy, 'last_entry_price', 0.0) or 0.0)
                g_lo = float(getattr(strategy, 'grid_lower', 0.0) or 0.0)
                g_hi = float(getattr(strategy, 'grid_upper', 0.0) or 0.0)
                g_lv = max(2, int(float(getattr(strategy, 'grid_levels', 5) or 5)))
                if anchor > 0 and g_lo > 0 and g_hi > g_lo:
                    step = (g_hi - g_lo) / g_lv
                    if step > 0:
                        grid_level = max(0, min(g_lv, int((anchor - g_lo) / step)))
            st = {'last_dca_ts': last_dca_ts, 'grid_level': grid_level, 'ts': all_candles[-1]['t']}
            act, _, rsn = _evaluate_signal_at_bar(stype, closes, config_dict, len(closes) - 1, st)
            live_action = act
            live_reason = rsn or ('เงื่อนไขยังไม่ถึงจุดเข้าเทรด' if act == 'HOLD' else f'{stype} Signal')

    # Build real mark-to-market Forward Equity Curve (per-symbol accounting for multi-coin bots)
    initial_capital = float(strategy.budget or 0.0)
    if initial_capital < 1000.0:
        initial_capital = 100000.0 if strategy.paper_mode else max(10000.0, float(strategy.dca_amount or 1000.0) * 10.0)

    cutoff_ts = int(time.time()) - (span_days * 86400)
    window_candles = [c for c in all_candles if c['t'] >= cutoff_ts] if all_candles else []
    if not window_candles and all_candles:
        window_candles = all_candles[-min(len(all_candles), 30):]

    cash = initial_capital
    qty_map = {}
    avg_entry_map = {}
    last_px_map = {}
    total_fees_fw = 0.0
    trade_ptr = 0
    closed_pnls = []
    buy_markers = []
    sell_markers = []
    trade_rows = []
    buy_count = 0
    sell_count = 0

    equity_full = []
    bh_full = []
    price_full = []
    ts_full = []

    if window_candles:
        bh_qty = initial_capital / window_candles[0]['c']
        for idx, bar in enumerate(window_candles):
            ts = bar['t']
            p = bar['c']
            last_px_map[symbol] = p
            while trade_ptr < len(bot_trades):
                tr = bot_trades[trade_ptr]
                tr_ts = int(tr.timestamp.replace(tzinfo=timezone.utc).timestamp()) if tr.timestamp else ts
                if tr_ts > ts and idx < len(window_candles) - 1:
                    break
                tr_sym = normalize_symbol(tr.symbol or symbol)
                tr_price = float(tr.price or p)
                tr_amt = max(0.0, float(tr.amount or 0.0))
                tr_cost = float(tr.cost or (tr_amt * tr_price))
                tr_fee = max(0.0, float(getattr(tr, 'fee_thb', None) or getattr(tr, 'fee', 0.0) or 0.0))
                total_fees_fw += tr_fee
                if tr_sym not in last_px_map:
                    live_alt = resolve_ticker_price(tickers, tr_sym) if isinstance(tickers, dict) else 0.0
                    last_px_map[tr_sym] = live_alt if live_alt > 0 else tr_price
                side = (tr.side or '').upper()
                pnl_val = 0.0
                if side == 'BUY':
                    prev_q = qty_map.get(tr_sym, 0.0)
                    prev_avg = avg_entry_map.get(tr_sym, 0.0)
                    if prev_q + tr_amt > 0:
                        avg_entry_map[tr_sym] = (prev_q * prev_avg + tr_cost) / (prev_q + tr_amt)
                    qty_map[tr_sym] = prev_q + tr_amt
                    cash -= tr_cost
                    buy_count += 1
                    if tr_sym == symbol:
                        buy_markers.append((idx, tr_price))
                elif side == 'SELL':
                    prev_q = qty_map.get(tr_sym, 0.0)
                    prev_avg = avg_entry_map.get(tr_sym, 0.0)
                    sold_q = min(prev_q, tr_amt)
                    if sold_q > 0 and prev_avg > 0:
                        pnl_val = (tr_cost * (sold_q / tr_amt) if tr_amt > 0 else tr_cost) - (prev_avg * sold_q)
                        closed_pnls.append(pnl_val)
                    rem_q = max(0.0, prev_q - sold_q)
                    qty_map[tr_sym] = rem_q
                    if rem_q <= 1e-10:
                        avg_entry_map.pop(tr_sym, None)
                    cash += tr_cost
                    sell_count += 1
                    if tr_sym == symbol:
                        sell_markers.append((idx, tr_price))
                trade_rows.append({
                    't': tr_ts,
                    'time': (tr.timestamp + timedelta(hours=7)).strftime('%d/%m %H:%M') if tr.timestamp else '-',
                    'symbol': tr_sym,
                    'side': side,
                    'price': round(tr_price, 4),
                    'amount': round(tr_amt, 6),
                    'cost_thb': round(tr_cost, 2),
                    'pnl_thb': round(pnl_val, 2),
                    'reason': tr.ai_reason or tr.strategy_label or stype,
                })
                trade_ptr += 1

            holdings_val = sum(q * last_px_map.get(sym_k, 0.0) for sym_k, q in qty_map.items() if q > 1e-12)
            equity_full.append(cash + holdings_val)
            bh_full.append(bh_qty * p)
            price_full.append(p)
            ts_full.append(ts)

    sample_idxs = _downsample_indices(len(equity_full), 90) if equity_full else []
    idx_map = {orig: pos for pos, orig in enumerate(sample_idxs)}

    labels = [_format_ts_label(ts_full[i], span_days) for i in sample_idxs]
    eq_curve = [round(equity_full[i], 2) for i in sample_idxs]
    bh_curve = [round(bh_full[i], 2) for i in sample_idxs]
    price_curve = [round(price_full[i], 4) for i in sample_idxs]

    buy_pts = [None] * len(sample_idxs)
    sell_pts = [None] * len(sample_idxs)
    for orig_i, p in buy_markers:
        if sample_idxs:
            nearest = min(sample_idxs, key=lambda s: abs(s - orig_i))
            buy_pts[idx_map[nearest]] = round(p, 4)
    for orig_i, p in sell_markers:
        if sample_idxs:
            nearest = min(sample_idxs, key=lambda s: abs(s - orig_i))
            sell_pts[idx_map[nearest]] = round(p, 4)

    bars_per_year = {'15': 35040, '60': 8760, '240': 2190, '1D': 365}.get(resolution, 8760)
    metrics = _compute_metrics(
        initial_capital,
        equity_full or [initial_capital],
        bh_full or [initial_capital],
        closed_pnls,
        len(trade_rows), buy_count, sell_count, total_fees_fw, bars_per_year,
    )

    return {
        'ok': True,
        'mode': 'forward',
        'strategy_id': strategy.id,
        'strategy_type': stype,
        'symbol': symbol,
        'is_active': bool(strategy.is_active),
        'paper_mode': bool(strategy.paper_mode),
        'live_price': round(live_price, 4),
        'live_signal': {
            'action': live_action,
            'reason': live_reason,
            'rsi_14': round(rsi_now, 1) if rsi_now is not None else None,
            'ema_20': round(ema20_now, 2) if ema20_now is not None else None,
            'ema_50': round(ema50_now, 2) if ema50_now is not None else None,
            'checked_at': datetime.now(tz=_BKK_TZ).strftime('%H:%M:%S'),
        },
        'labels': labels,
        'equity_curve': eq_curve,
        'buy_hold_curve': bh_curve,
        'price_curve': price_curve,
        'buy_markers': buy_pts,
        'sell_markers': sell_pts,
        'metrics': metrics,
        'trades': list(reversed(trade_rows[-40:])),
        'has_real_trades': len(trade_rows) > 0,
        'note_th': (
            f'ติดตามผล Forward Test จากออเดอร์จริงของบอท ({len(trade_rows)} รายการ) เทียบราคาตลาดสด Bitkub แบบเรียลไทม์'
            if trade_rows else
            'บอทนี้ยังไม่มีออเดอร์ Forward Test — กด "เริ่ม Forward Test สด (โหมดจำลอง)" เพื่อปล่อยบอทเทรดตามราคาตลาดจริงด้วยเงินจำลอง ฿100,000'
        ),
        'note_en': (
            f'Live Forward Test tracking {len(trade_rows)} recorded bot executions mark-to-market against live Bitkub prices.'
            if trade_rows else
            'No Forward Test trades recorded yet — click "Start Live Forward Test (Simulation)" to track live Bitkub prices with ฿100,000 virtual funds.'
        ),
    }


COMPARE_STRATEGY_LIST = [
    ('DCA', 'Smart DCA', 'LOW'),
    ('REBALANCE', 'Rebalance 50/50', 'LOW'),
    ('VALUE_AVG', 'Value Averaging', 'LOW'),
    ('RSI', 'RSI Reversion', 'MEDIUM'),
    ('TREND_EMA', 'EMA 20/50 Trend', 'MEDIUM'),
    ('GRID', 'Grid Trader', 'MEDIUM'),
    ('BREAKOUT', 'BB Breakout', 'HIGH'),
    ('MOMENTUM', 'Momentum Scalp', 'HIGH'),
    ('LLM_AI', 'Groq AI Proxy', 'MEDIUM'),
]


def compare_all_strategies(symbol, lookback_days=30, initial_capital=100000.0, fee_pct=DEFAULT_FEE_PCT, client=None, candles=None):
    """Run all 9 strategies on the exact same Bitkub historical candles and return a ranked leaderboard."""
    sym = normalize_symbol(symbol or 'BTC_THB')
    days = max(1, min(int(lookback_days or 30), 2000))
    cap = max(1000.0, float(initial_capital or 100000.0))
    fee = max(0.0, min(float(fee_pct if fee_pct is not None else DEFAULT_FEE_PCT), 5.0))
    resolution = _pick_resolution(days)

    shared_candles = candles if candles is not None else fetch_ohlc_candles(sym, resolution, days, client=client)
    if not shared_candles or len(shared_candles) < 10:
        return {'ok': False, 'error': f'ไม่พบข้อมูลกราฟย้อนหลังเพียงพอสำหรับ {sym}'}

    rows = []
    buy_hold_pct = 0.0
    for stype, label, risk in COMPARE_STRATEGY_LIST:
        cfg = {
            'strategy_type': stype,
            'symbol': sym,
            'dca_amount': max(1000.0, round(cap * 0.05, 2)) if stype in ('DCA', 'VALUE_AVG') else round(cap * 0.5, 2),
            'target_percent': 50.0,
            'rebalance_threshold': 5.0,
            'stop_loss_pct': 5.0 if risk in ('MEDIUM', 'HIGH') else 0.0,
            'take_profit_pct': 10.0 if risk in ('MEDIUM', 'HIGH') else 0.0,
            'trailing_stop_pct': 3.0 if risk == 'HIGH' else 0.0,
        }
        res = run_strategy_backtest(
            cfg,
            lookback_days=days,
            initial_capital=cap,
            fee_pct=fee,
            candles=shared_candles,
            basket_candles={sym: shared_candles},
        )
        if res.get('ok'):
            m = res['metrics']
            buy_hold_pct = m.get('buy_hold_pct', buy_hold_pct)
            rows.append({
                'strategy_type': stype,
                'label': label,
                'risk_level': risk,
                'net_profit_thb': m['net_profit_thb'],
                'net_profit_pct': m['net_profit_pct'],
                'alpha_pct': m['alpha_pct'],
                'max_drawdown_pct': m['max_drawdown_pct'],
                'win_rate_pct': m['win_rate_pct'],
                'sharpe_ratio': m['sharpe_ratio'],
                'total_trades': m['total_trades'],
                'final_equity': m['final_equity'],
                'verdict_code': m['verdict']['code'],
            })

    rows.sort(key=lambda r: (r['net_profit_pct'], -r['max_drawdown_pct']), reverse=True)
    best = rows[0] if rows else None

    return {
        'ok': True,
        'symbol': sym,
        'lookback_days': days,
        'resolution': resolution,
        'initial_capital': cap,
        'buy_hold_pct': round(buy_hold_pct, 2),
        'rankings': rows,
        'best_strategy': best,
    }


def execute_forward_tick(strategy: TradeSettings, user, client=None):
    """
    Evaluate the bot's live signal RIGHT NOW on real Bitkub data and, if triggered,
    execute a live Paper Simulation trade into the user's ฿100,000 simulation wallet.
    """
    from app.trading import execute_paper_trade, get_paper_wallet

    api = client or BitkubClient('', '')
    report = build_forward_test_report(strategy, user, client=api, lookback_days=14)
    if not report.get('ok'):
        return {'ok': False, 'error': report.get('error', 'Failed to evaluate live market.')}

    sig = report.get('live_signal', {})
    action = (sig.get('action') or 'HOLD').upper()
    live_price = float(report.get('live_price') or 0.0)
    symbol = report.get('symbol') or 'BTC_THB'
    stype = report.get('strategy_type') or 'DCA'

    if live_price <= 0:
        return {'ok': False, 'error': f'ไม่พบราคาตลาดสดสำหรับ {symbol}'}

    if action == 'HOLD':
        return {
            'ok': True,
            'executed': False,
            'action': 'HOLD',
            'price': live_price,
            'message_th': f'ตลาดยังอยู่ที่สัญญาณ HOLD ({sig.get("reason", "-")}) — ยังไม่เข้าออเดอร์',
            'message_en': f'Live signal is HOLD ({sig.get("reason", "-")}) — no trade executed.',
        }

    order_thb = max(MIN_ORDER_THB, float(strategy.dca_amount or 1000.0))
    label = f'[PAPER] {stype}'
    reason = f'Forward Tick: {sig.get("reason", stype)}'

    if action == 'BUY':
        res = execute_paper_trade(
            user, symbol, 'BUY', order_thb, live_price,
            strategy_id=strategy.id, strategy_label=label, ai_reason=reason,
        )
        if not res.get('ok'):
            return {'ok': False, 'error': res.get('message', 'Simulation BUY failed.')}
        from app import db
        strategy.last_run = datetime.utcnow()
        strategy.last_entry_price = live_price
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
        return {
            'ok': True,
            'executed': True,
            'action': 'BUY',
            'price': live_price,
            'cost_thb': order_thb,
            'message_th': f'ส่งออเดอร์จำลอง BUY {symbol} มูลค่า ฿{order_thb:,.2f} ที่ราคา ฿{live_price:,.2f} สำเร็จ!',
            'message_en': f'Executed simulation BUY {symbol} (฿{order_thb:,.2f} @ ฿{live_price:,.2f}).',
        }

    # SELL (scope strictly to this bot's own net position, capped by shared paper wallet)
    wallet = get_paper_wallet(user)
    base = symbol.split('_')[0] if '_' in symbol else symbol
    wallet_held = float(wallet.get('holdings', {}).get(base, {}).get('amount', 0.0))
    bot_net_qty = 0.0
    for tr in TradeHistory.query.filter_by(user_id=user.id, strategy_id=strategy.id).all():
        if normalize_symbol(tr.symbol or symbol) != symbol:
            continue
        side_t = str(tr.side or '').upper()
        if side_t == 'BUY':
            bot_net_qty += float(tr.amount or 0.0)
        elif side_t == 'SELL':
            bot_net_qty = max(0.0, bot_net_qty - float(tr.amount or 0.0))
    held = min(wallet_held, bot_net_qty)
    if held <= 0 or (held * live_price) < MIN_ORDER_THB:
        return {
            'ok': True,
            'executed': False,
            'action': 'SELL',
            'price': live_price,
            'message_th': f'สัญญาณ SELL แต่ยังไม่มีเหรียญ {base} ในพอร์ตของบอทนี้ (฿0)',
            'message_en': f'Signal is SELL, but no {base} balance held by this bot.',
        }

    res = execute_paper_trade(
        user, symbol, 'SELL', held, live_price,
        strategy_id=strategy.id, strategy_label=label, ai_reason=reason,
    )
    if not res.get('ok'):
        return {'ok': False, 'error': res.get('message', 'Simulation SELL failed.')}
    from app import db
    strategy.last_run = datetime.utcnow()
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
    return {
        'ok': True,
        'executed': True,
        'action': 'SELL',
        'price': live_price,
        'cost_thb': round(held * live_price, 2),
        'message_th': f'ส่งออเดอร์จำลอง SELL {held:.6f} {base} ที่ราคา ฿{live_price:,.2f} สำเร็จ!',
        'message_en': f'Executed simulation SELL {held:.6f} {base} @ ฿{live_price:,.2f}.',
    }
