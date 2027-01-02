from datetime import datetime, timedelta
import json
import logging
import math
import time

from app import db
from app.bitkub_client import BitkubClient
from app.models import TradeHistory, TradeSettings, User

logger = logging.getLogger(__name__)

# Bitkub minimum market order size in THB
MIN_ORDER_THB = 10.0
PAPER_FEE_RATE = 0.0025  # 0.25% Bitkub spot fee for realistic paper trading
BKK_OFFSET = timedelta(hours=7)

# Rate-limit identical guard-block log spam (strategy_id, reason) -> last monotonic ts
_GUARD_LOG_LAST = {}
_GUARD_LOG_INTERVAL_SEC = 1800.0  # 30 minutes


def _log_guard_block(strategy, block_reason):
    sid = getattr(strategy, 'id', None)
    reason_key = str(block_reason or '').split('(')[0].strip()[:80]
    key = (sid, reason_key)
    now_m = time.monotonic()
    if len(_GUARD_LOG_LAST) >= 256:
        stale = [k for k, ts in _GUARD_LOG_LAST.items() if (now_m - ts) >= _GUARD_LOG_INTERVAL_SEC]
        for k in stale:
            _GUARD_LOG_LAST.pop(k, None)
        if len(_GUARD_LOG_LAST) >= 512:
            _GUARD_LOG_LAST.clear()
    last_ts = _GUARD_LOG_LAST.get(key, 0.0)
    if (now_m - last_ts) >= _GUARD_LOG_INTERVAL_SEC:
        _GUARD_LOG_LAST[key] = now_m
        logger.info("BUY blocked by wallet/budget guard (%s): %s", strategy.symbol, block_reason)

# Canonical strategy metadata & recommended defaults (single source of truth for UI & engine)
STRATEGY_CATALOG = {
    'DCA': {
        'name': 'Smart DCA',
        'risk_level': 'LOW',
        'timeframe_horizon': 'LONG',
        'description': 'Regular interval accumulation with automatic 1.25x dip boost when RSI < 35.',
        'defaults': {
            'dca_amount': 500.0,
            'dca_interval': 'daily',
            'dca_time': '09:00',
            'timeframe': '60',
            'cooldown_minutes': 60,
            'stop_loss_pct': 0.0,
            'take_profit_pct': 0.0,
            'trailing_stop_pct': 0.0,
        },
    },
    'REBALANCE': {
        'name': 'Portfolio Rebalance',
        'risk_level': 'LOW',
        'timeframe_horizon': 'LONG',
        'description': 'Maintains target asset/THB ratio by selling rallies and buying dips past threshold.',
        'defaults': {
            'budget': 10000.0,
            'target_percent': 50.0,
            'rebalance_threshold': 5.0,
            'rebalance_mode': 'percent',
            'cooldown_minutes': 15,
        },
    },
    'VALUE_AVG': {
        'name': 'Value Averaging (Fear-Dip)',
        'risk_level': 'LOW',
        'timeframe_horizon': 'LONG',
        'description': 'Scales buy size up when price is below EMA50; pauses buying when overheated.',
        'defaults': {
            'dca_amount': 500.0,
            'timeframe': '1D',
            'period_1': 50,
            'buy_threshold': 10.0,  # % above EMA considered overheated
            'cooldown_minutes': 720,
            'take_profit_pct': 0.0,
        },
    },
    'RSI': {
        'name': 'RSI Mean Reversion',
        'risk_level': 'MEDIUM',
        'timeframe_horizon': 'SHORT',
        'description': 'Buys oversold dips with EMA trend filter and exits on overbought or SL/TP.',
        'defaults': {
            'dca_amount': 1000.0,
            'timeframe': '60',
            'period_1': 14,
            'period_2': 50,
            'buy_threshold': 30.0,
            'sell_threshold': 70.0,
            'stop_loss_pct': 5.0,
            'take_profit_pct': 10.0,
            'trailing_stop_pct': 3.0,
            'cooldown_minutes': 30,
        },
    },
    'TREND_EMA': {
        'name': 'EMA 20/50 Trend',
        'risk_level': 'MEDIUM',
        'timeframe_horizon': 'SHORT',
        'description': 'Follows medium-term trend via EMA 20/50 crossover with trailing take-profit.',
        'defaults': {
            'dca_amount': 1000.0,
            'timeframe': '240',
            'period_1': 20,
            'period_2': 50,
            'stop_loss_pct': 4.0,
            'take_profit_pct': 12.0,
            'trailing_stop_pct': 3.0,
            'cooldown_minutes': 60,
        },
    },
    'GRID': {
        'name': 'Automated Grid Trader',
        'risk_level': 'MEDIUM',
        'timeframe_horizon': 'SHORT',
        'description': 'Profits from sideways volatility by buying and selling across fixed price levels.',
        'defaults': {
            'budget': 10000.0,
            'dca_amount': 1000.0,
            'grid_lower': 0.0,
            'grid_upper': 0.0,
            'grid_levels': 5,
            'stop_loss_pct': 8.0,
            'cooldown_minutes': 5,
        },
    },
    'BREAKOUT': {
        'name': 'Bollinger Breakout Scalp',
        'risk_level': 'HIGH',
        'timeframe_horizon': 'SHORT',
        'description': 'Captures sharp volatility breakouts above upper Bollinger Band with tight SL/TP.',
        'defaults': {
            'dca_amount': 1000.0,
            'timeframe': '15',
            'period_1': 20,
            'buy_threshold': 2.0,  # Std dev multiplier
            'stop_loss_pct': 3.0,
            'take_profit_pct': 6.0,
            'trailing_stop_pct': 2.0,
            'cooldown_minutes': 15,
        },
    },
    'MOMENTUM': {
        'name': 'Fast Momentum Scalp',
        'risk_level': 'HIGH',
        'timeframe_horizon': 'SHORT',
        'description': 'Fast EMA 9/21 + RSI(7) momentum scalping protected by tight trailing stop.',
        'defaults': {
            'dca_amount': 1000.0,
            'timeframe': '15',
            'period_1': 9,
            'period_2': 21,
            'period_3': 7,
            'stop_loss_pct': 2.5,
            'take_profit_pct': 5.0,
            'trailing_stop_pct': 1.5,
            'cooldown_minutes': 10,
        },
    },
    'LLM_AI': {
        'name': 'Groq AI Trader',
        'risk_level': 'MEDIUM',
        'timeframe_horizon': 'SHORT',
        'description': 'Uses Groq LLM (GPT-OSS 120B / Qwen 3.8) to analyze RSI, EMA, Bollinger Bands & momentum before executing.',
        'defaults': {
            'dca_amount': 1000.0,
            'timeframe': '60',
            'ai_confidence_min': 70.0,
            'ai_model': 'openai/gpt-oss-120b',
            'stop_loss_pct': 4.0,
            'take_profit_pct': 8.0,
            'trailing_stop_pct': 2.5,
            'cooldown_minutes': 30,
        },
    },
}

# Legacy aliases mapped to canonical strategy executors
STRATEGY_ALIASES = {
    'RSI_SCALP': 'RSI',
    'EMA_CROSS': 'TREND_EMA',
    'BB': 'BREAKOUT',
    'MACD': 'MACD_TREND',
}

# Bilingual (TH / EN) Ready-to-Use Recommended Presets for UI & One-Click Setup
RECOMMENDED_PRESETS = [
    {
        'id': 'dca_smart',
        'strategy_type': 'DCA',
        'risk_level': 'LOW',
        'timeframe_horizon': 'LONG',
        'symbol': 'BTC_THB',
        'title_th': 'ออมเหรียญอัจฉริยะ (Smart DCA)',
        'title_en': 'Smart DCA Accumulator',
        'description_th': 'ทยอยซื้อ Bitcoin เป็นประจำทุกวัน และเพิ่มยอดซื้อ 1.25 เท่าอัตโนมัติเมื่อ RSI < 35',
        'description_en': 'Buys Bitcoin daily on schedule and automatically boosts size 1.25x when RSI < 35.',
        'reason_th': 'เหมาะสำหรับมือใหม่และสายออมระยะยาว ลดความเสี่ยงจากการจับจังหวะตลาดผิด',
        'reason_en': 'Ideal for long-term wealth building while automatically capturing fear dips.',
        'params': {
            'dca_amount': 500.0,
            'dca_interval': 'daily',
            'dca_time': '09:00',
            'timeframe': '60',
            'cooldown_minutes': 60,
            'stop_loss_pct': 0.0,
            'take_profit_pct': 0.0,
            'trailing_stop_pct': 0.0,
            'paper_mode': False,
        },
    },
    {
        'id': 'rebalance_core_fund',
        'strategy_type': 'REBALANCE',
        'risk_level': 'LOW',
        'timeframe_horizon': 'LONG',
        'symbol': 'BTC_THB',
        'title_th': 'กองทุนคริปโตหลัก (Core Crypto Fund)',
        'title_en': 'Core Crypto Fund (Multi-Coin)',
        'description_th': 'จัดพอร์ตกองทุน 3 สินทรัพย์อัตโนมัติ: BTC 50% / ETH 30% / THB 20% ขายตัวแพงไปซื้อตัวถูก',
        'description_en': 'Multi-coin fund allocation: BTC 50% / ETH 30% / THB 20%. Sells rallies to buy dips.',
        'reason_th': 'สมดุลระหว่างเหรียญหลักที่มีเสถียรภาพสูงกับเงินสดสำรอง 20% ลดความผันผวนของพอร์ต',
        'reason_en': 'Balances blue-chip crypto exposure with a 20% THB cash buffer to harvest volatility.',
        'params': {
            'budget': 20000.0,
            'target_percent': 50.0,
            'rebalance_threshold': 5.0,
            'rebalance_mode': 'percent',
            'rebalance_basket': [
                {'symbol': 'BTC_THB', 'target_pct': 50.0},
                {'symbol': 'ETH_THB', 'target_pct': 30.0},
                {'symbol': 'THB', 'target_pct': 20.0},
            ],
            'cooldown_minutes': 30,
            'paper_mode': False,
        },
    },
    {
        'id': 'rebalance_growth_fund',
        'strategy_type': 'REBALANCE',
        'risk_level': 'LOW',
        'timeframe_horizon': 'LONG',
        'symbol': 'BTC_THB',
        'title_th': 'กองทุนเติบโต (Growth Index Fund)',
        'title_en': 'Growth Index Fund (Multi-Coin)',
        'description_th': 'กระจายพอร์ต 4 สินทรัพย์: BTC 40% / ETH 25% / SOL 20% / THB 15% ปรับสมดุลเมื่อเบี่ยงเบน ≥ 5%',
        'description_en': 'Diversified 4-asset fund: BTC 40% / ETH 25% / SOL 20% / THB 15% with 5% threshold.',
        'reason_th': 'เพิ่มโอกาสเติบโตจาก Solana ควบคู่ BTC/ETH พร้อมระบบขายทำกำไรอัตโนมัติเมื่อเหรียญใดพุ่งแรง',
        'reason_en': 'Captures high-growth Layer-1 rotation alongside BTC/ETH with automatic profit locking.',
        'params': {
            'budget': 30000.0,
            'target_percent': 40.0,
            'rebalance_threshold': 5.0,
            'rebalance_mode': 'percent',
            'rebalance_basket': [
                {'symbol': 'BTC_THB', 'target_pct': 40.0},
                {'symbol': 'ETH_THB', 'target_pct': 25.0},
                {'symbol': 'SOL_THB', 'target_pct': 20.0},
                {'symbol': 'THB', 'target_pct': 15.0},
            ],
            'cooldown_minutes': 30,
            'paper_mode': False,
        },
    },
    {
        'id': 'rebalance_single',
        'strategy_type': 'REBALANCE',
        'risk_level': 'LOW',
        'timeframe_horizon': 'LONG',
        'symbol': 'BTC_THB',
        'title_th': 'ปรับสมดุลเหรียญเดี่ยว 50/50',
        'title_en': 'Classic 50/50 Rebalance',
        'description_th': 'รักษามูลค่า BTC 50% และเงินสด THB 50% ซื้อเมื่อลงและขายทำกำไรเมื่อขึ้นเกิน 5%',
        'description_en': 'Maintains a 50/50 BTC and THB split, rebalancing whenever drift exceeds 5%.',
        'reason_th': 'กลยุทธ์คลาสสิกที่ทำกำไรได้สม่ำเสมอในตลาดแกว่งตัวโดยไม่ต้องเฝ้าจอ',
        'reason_en': 'Time-tested volatility harvesting strategy for choppy or sideways markets.',
        'params': {
            'budget': 10000.0,
            'target_percent': 50.0,
            'rebalance_threshold': 5.0,
            'rebalance_mode': 'percent',
            'rebalance_basket': [],
            'cooldown_minutes': 15,
            'paper_mode': False,
        },
    },
    {
        'id': 'value_avg_dip',
        'strategy_type': 'VALUE_AVG',
        'risk_level': 'LOW',
        'timeframe_horizon': 'LONG',
        'symbol': 'BTC_THB',
        'title_th': 'เก็บของถูกช่วงตลาดกลัว (Fear-Dip)',
        'title_en': 'Value Averaging (Fear-Dip)',
        'description_th': 'ซื้อหนักขึ้นสูงสุด 2 เท่าเมื่อราคาต่ำกว่า EMA50 และหยุดซื้ออัตโนมัติเมื่อตลาดร้อนแรงเกิน +10%',
        'description_en': 'Scales buys up to 2x below EMA50 and pauses automatically when >10% overheated.',
        'reason_th': 'ได้ต้นทุนเฉลี่ยต่ำกว่า DCA ทั่วไป เพราะไม่ไล่ซื้อบนยอดดอย',
        'reason_en': 'Lowers average entry cost versus plain DCA by avoiding overbought peaks.',
        'params': {
            'dca_amount': 500.0,
            'timeframe': '1D',
            'period_1': 50,
            'buy_threshold': 10.0,
            'cooldown_minutes': 720,
            'take_profit_pct': 0.0,
            'paper_mode': False,
        },
    },
    {
        'id': 'rsi_swing',
        'strategy_type': 'RSI',
        'risk_level': 'MEDIUM',
        'timeframe_horizon': 'SHORT',
        'symbol': 'ETH_THB',
        'title_th': 'เล่นรอบกลับตัว RSI (Mean Reversion)',
        'title_en': 'RSI Mean Reversion Swing',
        'description_th': 'ซื้อเมื่อ RSI(14) ต่ำกว่า 30 พร้อมตัวกรองเทรนด์ EMA50 และขายเมื่อ RSI > 70 หรือชน SL/TP',
        'description_en': 'Buys oversold RSI(14) < 30 with EMA50 trend filter; exits at RSI > 70 or SL/TP.',
        'reason_th': 'เหมาะกับตลาดที่แกว่งตัวเป็นรอบ มี Stop-Loss 5% และ Trailing Stop 3% คุมความเสี่ยง',
        'reason_en': 'Great for oscillating swings with built-in 5% Stop-Loss and 3% Trailing Stop.',
        'params': {
            'dca_amount': 1000.0,
            'timeframe': '60',
            'period_1': 14,
            'period_2': 50,
            'buy_threshold': 30.0,
            'sell_threshold': 70.0,
            'stop_loss_pct': 5.0,
            'take_profit_pct': 10.0,
            'trailing_stop_pct': 3.0,
            'cooldown_minutes': 30,
            'paper_mode': False,
        },
    },
    {
        'id': 'trend_ema_swing',
        'strategy_type': 'TREND_EMA',
        'risk_level': 'MEDIUM',
        'timeframe_horizon': 'SHORT',
        'symbol': 'BTC_THB',
        'title_th': 'ตามเทรนด์ EMA 20/50 (Trend Follower)',
        'title_en': 'EMA 20/50 Trend Follower',
        'description_th': 'เข้าซื้อเมื่อ EMA20 ตัดขึ้นเหนือ EMA50 บนกราฟ 4 ชั่วโมง และล็อกกำไรด้วย Trailing Stop 3%',
        'description_en': 'Enters on 4H EMA20/50 golden cross and rides trends with a 3% trailing stop.',
        'reason_th': 'จับเทรนด์ขาขึ้นรอบใหญ่ได้แม่นยำ ตัดขาดทุนไวเมื่อตลาดเปลี่ยนทิศ',
        'reason_en': 'Captures sustained directional moves while cutting losses early on reversals.',
        'params': {
            'dca_amount': 1500.0,
            'timeframe': '240',
            'period_1': 20,
            'period_2': 50,
            'stop_loss_pct': 4.0,
            'take_profit_pct': 12.0,
            'trailing_stop_pct': 3.0,
            'cooldown_minutes': 60,
            'paper_mode': False,
        },
    },
    {
        'id': 'grid_sideways',
        'strategy_type': 'GRID',
        'risk_level': 'MEDIUM',
        'timeframe_horizon': 'SHORT',
        'symbol': 'ETH_THB',
        'title_th': 'กริดเทรดอัตโนมัติ (Grid Trader)',
        'title_en': 'Automated Grid Trader',
        'description_th': 'ตั้งตะข่ายซื้อถูก-ขายแพงอัตโนมัติ 6 ชั้นในกรอบราคา พร้อมระบบตัดขาดทุนฉุกเฉินใต้กรอบล่าง',
        'description_en': 'Buys low and sells high across 6 automated price levels with emergency stop-loss.',
        'reason_th': 'สร้างกระแสเงินสดต่อเนื่องในตลาด Sideways ที่ราคาวิ่งขึ้นลงในกรอบเดิม',
        'reason_en': 'Generates steady realized gains during range-bound sideways markets.',
        'params': {
            'budget': 12000.0,
            'dca_amount': 2000.0,
            'grid_lower': 80000.0,
            'grid_upper': 120000.0,
            'grid_levels': 6,
            'stop_loss_pct': 8.0,
            'cooldown_minutes': 5,
            'paper_mode': False,
        },
    },
    {
        'id': 'breakout_scalp',
        'strategy_type': 'BREAKOUT',
        'risk_level': 'HIGH',
        'timeframe_horizon': 'SHORT',
        'symbol': 'SOL_THB',
        'title_th': 'ทะลุกรอบโบลินเจอร์ (Breakout Scalp)',
        'title_en': 'Bollinger Breakout Scalper',
        'description_th': 'เข้าซื้อทันทีเมื่อราคาพุ่งทะลุกรอบบน Bollinger Band (15 นาที) พร้อม SL 3% / TP 6%',
        'description_en': 'Enters sharp 15m upper Bollinger Band breakouts with strict 3% SL and 6% TP.',
        'reason_th': 'เหมาะกับเหรียญผันผวนสูงอย่าง SOL เพื่อทำกำไรเร็วจากแรงระเบิดของราคา',
        'reason_en': 'Built for high-volatility pairs like SOL to capture explosive breakouts.',
        'params': {
            'dca_amount': 1000.0,
            'timeframe': '15',
            'period_1': 20,
            'buy_threshold': 2.0,
            'stop_loss_pct': 3.0,
            'take_profit_pct': 6.0,
            'trailing_stop_pct': 2.0,
            'cooldown_minutes': 15,
            'paper_mode': True,
        },
    },
    {
        'id': 'momentum_scalp',
        'strategy_type': 'MOMENTUM',
        'risk_level': 'HIGH',
        'timeframe_horizon': 'SHORT',
        'symbol': 'SOL_THB',
        'title_th': 'สแคลปโมเมนตัมเร็ว (Fast Momentum)',
        'title_en': 'Fast Momentum Scalper',
        'description_th': 'ผสาน EMA 9/21 และ RSI(7) จับจังหวะพุ่งระยะสั้น ปิดกำไรไวด้วย Trailing Stop 1.5%',
        'description_en': 'Combines EMA 9/21 and fast RSI(7) for rapid momentum bursts with 1.5% trailing stop.',
        'reason_th': 'ความเสี่ยงสูง-ผลตอบแทนไว แนะนำเริ่มทดลองในโหมด Paper Trade ก่อนใช้งานจริง',
        'reason_en': 'High-risk, fast-paced scalping; recommended to test in Paper Mode first.',
        'params': {
            'dca_amount': 1000.0,
            'timeframe': '15',
            'period_1': 9,
            'period_2': 21,
            'period_3': 7,
            'stop_loss_pct': 2.5,
            'take_profit_pct': 5.0,
            'trailing_stop_pct': 1.5,
            'cooldown_minutes': 10,
            'paper_mode': True,
        },
    },
    {
        'id': 'llm_ai_trader',
        'strategy_type': 'LLM_AI',
        'risk_level': 'MEDIUM',
        'timeframe_horizon': 'SHORT',
        'symbol': 'BTC_THB',
        'title_th': 'เทรดอัจฉริยะด้วย Groq AI (GPT-OSS 120B)',
        'title_en': 'Groq AI Quantitative Trader',
        'description_th': 'ให้ AI วิเคราะห์ RSI, EMA20/50 และ Bollinger Bands แบบเรียลไทม์ เทรดเฉพาะเมื่อความมั่นใจ ≥ 70%',
        'description_en': 'Groq AI (GPT-OSS 120B) analyzes RSI, EMA20/50 & Bollinger Bands, trading only when confidence ≥ 70%.',
        'reason_th': 'ผสานพลัง AI กับระบบคุมความเสี่ยง SL 4% / TP 8% / Trailing Stop 2.5% พร้อมคำอธิบายทุกออเดอร์',
        'reason_en': 'Combines LLM market reasoning with strict SL 4% / TP 8% / Trailing Stop 2.5% risk guards.',
        'params': {
            'dca_amount': 1000.0,
            'timeframe': '60',
            'ai_confidence_min': 70.0,
            'ai_model': 'openai/gpt-oss-120b',
            'stop_loss_pct': 4.0,
            'take_profit_pct': 8.0,
            'trailing_stop_pct': 2.5,
            'cooldown_minutes': 30,
            'paper_mode': True,
        },
    },
]


# ==============================================================================
# SYMBOL & HELPER FUNCTIONS
# ==============================================================================

def extract_base_asset(symbol):
    """
    Extract base crypto asset from any symbol format:
    'BTC_THB' -> 'BTC', 'THB_BTC' -> 'BTC', 'btc_thb' -> 'BTC', 'BTC' -> 'BTC'.
    """
    if not symbol or not isinstance(symbol, str):
        return ''
    clean = symbol.strip().upper()
    if '_' not in clean:
        return clean
    left, right = clean.split('_', 1)
    if left == 'THB' and right:
        return right
    return left


def to_order_symbol(symbol):
    """Normalize symbol to Bitkub v3 order / TradingView format: '<BASE>_THB'."""
    base = extract_base_asset(symbol)
    if not base:
        return symbol or ''
    return f'{base}_THB'


def to_ticker_symbol(symbol):
    """Normalize symbol to Bitkub ticker format: 'THB_<BASE>'."""
    base = extract_base_asset(symbol)
    if not base:
        return symbol or ''
    return f'THB_{base}'


def _safe_float(value, default=0.0):
    try:
        if value is None or value == '':
            return default
        result = float(value)
        if math.isnan(result) or math.isinf(result):
            return default
        return result
    except (TypeError, ValueError):
        return default


def _safe_int(value, default=0):
    try:
        if value is None or value == '':
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _get_attr(obj, name, default=None):
    val = getattr(obj, name, default)
    return default if val is None else val


def _set_attr_if_exists(obj, name, value):
    if hasattr(obj, name):
        setattr(obj, name, value)


def get_client(user_id):
    user = db.session.get(User, user_id)
    if user and user.bitkub_api_key and user.bitkub_api_secret:
        return BitkubClient(user.bitkub_api_key, user.bitkub_api_secret)
    return None


def resolve_current_price(client, symbol, tickers=None, fallback=0.0):
    """
    Safely resolve latest THB price for symbol from ticker dict or client.get_ticker().
    Handles both BTC_THB and THB_BTC formats without raising.
    """
    base = extract_base_asset(symbol)
    candidate_keys = []
    if symbol:
        candidate_keys.append(symbol.strip().upper())
    if base:
        candidate_keys.extend([f'THB_{base}', f'{base}_THB'])

    if isinstance(tickers, dict) and 'error' not in tickers:
        for key in candidate_keys:
            entry = tickers.get(key)
            if isinstance(entry, dict):
                price = _safe_float(entry.get('last'), 0.0)
                if price > 0:
                    return price

    if client is not None:
        try:
            t = client.get_ticker(symbol)
            if isinstance(t, dict) and 'last' in t:
                price = _safe_float(t.get('last'), 0.0)
                if price > 0:
                    return price
            # If client.get_ticker returned full dict or None, try full fetch once
            if not t:
                all_tickers = client.get_ticker()
                if isinstance(all_tickers, dict) and 'error' not in all_tickers:
                    for key in candidate_keys:
                        entry = all_tickers.get(key)
                        if isinstance(entry, dict):
                            price = _safe_float(entry.get('last'), 0.0)
                            if price > 0:
                                return price
        except Exception as exc:
            logger.warning("resolve_current_price error for %s: %s", symbol, exc)

    return _safe_float(fallback, 0.0)


def get_available_balances(client, symbol):
    """
    Returns (thb_available, asset_available) or (None, None) on API error.
    """
    try:
        balances = client.get_balances()
    except Exception as exc:
        logger.warning("get_balances failed: %s", exc)
        return None, None

    if not isinstance(balances, dict):
        return None, None
    if balances.get('error', 0) != 0 or not isinstance(balances.get('result'), dict):
        return None, None

    result = balances['result']
    base = extract_base_asset(symbol)
    thb_avail = _safe_float((result.get('THB') or {}).get('available'), 0.0)
    asset_avail = _safe_float((result.get(base) or {}).get('available'), 0.0)
    return thb_avail, asset_avail


def log_trade(strategy, side, price, amount, cost, label=None, symbol_override=None, ai_reason='', fee=0.0, gross_cost=None, net_cost=None, fee_thb=None, realized_pnl_thb=0.0):
    """Persist a trade record safely; rolls back session on error."""
    try:
        price_f = _safe_float(price, 0.0)
        cost_f = _safe_float(cost, 0.0)
        final_amount = _safe_float(amount, 0.0)
        fee_val = _safe_float(fee_thb if fee_thb is not None else fee, 0.0)
        gross_val = _safe_float(gross_cost if gross_cost is not None else cost_f, 0.0)
        net_val = _safe_float(net_cost if net_cost is not None else max(0.0, gross_val - fee_val), 0.0)

        if side == 'BUY' and final_amount <= 0 and price_f > 0:
            final_amount = cost_f / price_f

        is_paper = bool(_get_attr(strategy, 'paper_mode', False))
        raw_label = label or getattr(strategy, 'strategy_type', 'BOT') or 'BOT'
        if is_paper and not str(raw_label).startswith('[PAPER]'):
            raw_label = f'[PAPER] {raw_label}'

        # Keep within TradeHistory.strategy_label column length (String(64))
        safe_label = str(raw_label)[:64]

        trade_kwargs = dict(
            user_id=strategy.user_id,
            symbol=symbol_override or strategy.symbol,
            side=side,
            price=price_f,
            amount=final_amount,
            cost=cost_f,
            fee=fee_val,
            strategy_label=safe_label,
            timestamp=datetime.utcnow(),
        )
        if hasattr(TradeHistory, 'strategy_id'):
            trade_kwargs['strategy_id'] = getattr(strategy, 'id', None)
        if hasattr(TradeHistory, 'is_paper'):
            trade_kwargs['is_paper'] = is_paper
        if hasattr(TradeHistory, 'ai_reason'):
            trade_kwargs['ai_reason'] = str(ai_reason or '')
        if hasattr(TradeHistory, 'gross_cost'):
            trade_kwargs['gross_cost'] = round(gross_val, 4)
        if hasattr(TradeHistory, 'net_cost'):
            trade_kwargs['net_cost'] = round(net_val, 4)
        if hasattr(TradeHistory, 'fee_thb'):
            trade_kwargs['fee_thb'] = round(fee_val, 4)
        if hasattr(TradeHistory, 'realized_pnl_thb'):
            trade_kwargs['realized_pnl_thb'] = round(_safe_float(realized_pnl_thb, 0.0), 4)

        trade = TradeHistory(**trade_kwargs)
        db.session.add(trade)
        db.session.commit()
        return trade
    except Exception as exc:
        logger.error("Logging trade error: %s", exc)
        try:
            db.session.rollback()
        except Exception:
            pass
        return None


# ==============================================================================
# PAPER SIMULATION WALLET ENGINE
# ==============================================================================

DEFAULT_PAPER_INITIAL_THB = 100000.0


def _load_paper_holdings(user):
    raw = getattr(user, 'paper_holdings_json', '{}') or '{}'
    if isinstance(raw, dict):
        data = raw
    else:
        try:
            data = json.loads(str(raw))
        except (ValueError, TypeError):
            data = {}
    if not isinstance(data, dict):
        return {}
    cleaned = {}
    for k, v in data.items():
        base = extract_base_asset(str(k))
        qty = _safe_float(v, 0.0)
        if base and base != 'THB' and qty > 1e-12:
            cleaned[base] = qty
    return cleaned


def _save_paper_holdings(user, holdings):
    cleaned = {
        extract_base_asset(k): round(float(v), 10)
        for k, v in (holdings or {}).items()
        if extract_base_asset(k) and extract_base_asset(k) != 'THB' and _safe_float(v, 0.0) > 1e-12
    }
    _set_attr_if_exists(user, 'paper_holdings_json', json.dumps(cleaned))


def get_paper_wallet(user, tickers=None):
    """
    Compute full virtual Paper Simulation Wallet valuation against live tickers.
    Returns:
      {thb, holdings: {BASE: {amount, price, value_thb}}, total_value_thb, initial_thb, pnl_thb, pnl_pct}
    """
    thb = _safe_float(_get_attr(user, 'paper_thb', DEFAULT_PAPER_INITIAL_THB), DEFAULT_PAPER_INITIAL_THB)
    raw_holdings = _load_paper_holdings(user)

    if tickers is None and raw_holdings:
        try:
            tickers = BitkubClient('', '').get_ticker()
        except Exception:
            tickers = {}

    holdings_out = {}
    holdings_total = 0.0
    for base, qty in raw_holdings.items():
        price = resolve_current_price(None, f'{base}_THB', tickers=tickers, fallback=0.0)
        val = qty * price
        holdings_total += val
        holdings_out[base] = {
            'amount': qty,
            'price': price,
            'value_thb': round(val, 2),
        }

    total_val = thb + holdings_total
    initial_thb = DEFAULT_PAPER_INITIAL_THB
    pnl_thb = total_val - initial_thb
    pnl_pct = (pnl_thb / initial_thb) * 100.0 if initial_thb > 0 else 0.0

    return {
        'thb': round(thb, 2),
        'holdings': holdings_out,
        'total_value_thb': round(total_val, 2),
        'initial_thb': initial_thb,
        'pnl_thb': round(pnl_thb, 2),
        'pnl_pct': round(pnl_pct, 2),
    }


def execute_paper_trade(
    user,
    symbol,
    side,
    amount,
    price,
    strategy_id=None,
    strategy_label='Manual-Sim',
    ai_reason='',
    commit=True,
):
    """
    Execute a simulated trade against the user's virtual Paper Wallet (User.paper_thb & paper_holdings_json).
    - BUY: `amount` is in THB.
    - SELL: `amount` is in base asset units.
    Validates >= 10 THB minimum and sufficient virtual balance, updates wallet, and logs TradeHistory(is_paper=True).
    Returns dict: {'ok': bool, 'message': str, 'trade': TradeHistory|None, 'price': float, 'amount': float, 'cost': float}.
    """
    if user is None:
        return {'ok': False, 'message': 'User not found', 'trade': None, 'price': 0.0, 'amount': 0.0, 'cost': 0.0}

    side_u = str(side or '').strip().upper()
    price_f = _safe_float(price, 0.0)
    amt_f = _safe_float(amount, 0.0)
    base = extract_base_asset(symbol)
    order_sym = to_order_symbol(symbol)

    if not base or base == 'THB' or price_f <= 0 or amt_f <= 0:
        return {'ok': False, 'message': 'Invalid trade parameters', 'trade': None, 'price': price_f, 'amount': 0.0, 'cost': 0.0}

    paper_thb = _safe_float(_get_attr(user, 'paper_thb', DEFAULT_PAPER_INITIAL_THB), DEFAULT_PAPER_INITIAL_THB)
    holdings = _load_paper_holdings(user)

    if side_u == 'BUY':
        cost_thb = amt_f
        if cost_thb < MIN_ORDER_THB:
            return {'ok': False, 'message': f'Minimum order is {MIN_ORDER_THB:.0f} THB', 'trade': None, 'price': price_f, 'amount': 0.0, 'cost': cost_thb}
        if paper_thb + 1e-6 < cost_thb:
            return {'ok': False, 'message': 'Insufficient virtual THB balance', 'trade': None, 'price': price_f, 'amount': 0.0, 'cost': cost_thb}
        fee_thb = round(cost_thb * PAPER_FEE_RATE, 4)
        coin_qty = (cost_thb - fee_thb) / price_f
        paper_thb = max(0.0, paper_thb - cost_thb)
        holdings[base] = holdings.get(base, 0.0) + coin_qty

    elif side_u == 'SELL':
        coin_qty = amt_f
        held = holdings.get(base, 0.0)
        if held + 1e-10 < coin_qty:
            return {'ok': False, 'message': f'Insufficient virtual {base} balance', 'trade': None, 'price': price_f, 'amount': coin_qty, 'cost': 0.0}
        gross_thb = coin_qty * price_f
        if gross_thb < MIN_ORDER_THB:
            return {'ok': False, 'message': f'Minimum order is {MIN_ORDER_THB:.0f} THB', 'trade': None, 'price': price_f, 'amount': coin_qty, 'cost': gross_thb}
        fee_thb = round(gross_thb * PAPER_FEE_RATE, 4)
        cost_thb = max(0.0, gross_thb - fee_thb)
        new_qty = max(0.0, held - coin_qty)
        if new_qty <= 1e-12:
            holdings.pop(base, None)
        else:
            holdings[base] = new_qty
        paper_thb += cost_thb
    else:
        return {'ok': False, 'message': 'Side must be BUY or SELL', 'trade': None, 'price': price_f, 'amount': 0.0, 'cost': 0.0}

    _set_attr_if_exists(user, 'paper_thb', round(paper_thb, 2))
    _save_paper_holdings(user, holdings)

    raw_label = str(strategy_label or 'Manual-Sim')
    if not raw_label.startswith('[PAPER]'):
        raw_label = f'[PAPER] {raw_label}'

    trade_kwargs = dict(
        user_id=user.id,
        symbol=order_sym,
        side=side_u,
        price=price_f,
        amount=coin_qty,
        cost=cost_thb,
        fee=fee_thb,
        strategy_label=raw_label[:64],
        timestamp=datetime.utcnow(),
    )
    if hasattr(TradeHistory, 'strategy_id'):
        trade_kwargs['strategy_id'] = strategy_id
    if hasattr(TradeHistory, 'is_paper'):
        trade_kwargs['is_paper'] = True
    if hasattr(TradeHistory, 'ai_reason'):
        trade_kwargs['ai_reason'] = str(ai_reason or '')

    try:
        trade = TradeHistory(**trade_kwargs)
        db.session.add(trade)
        if commit:
            db.session.commit()
        return {
            'ok': True,
            'message': f'[PAPER] {side_u} {order_sym} filled @ {price_f:,.2f}',
            'trade': trade,
            'price': price_f,
            'amount': coin_qty,
            'cost': cost_thb,
            'thb': round(paper_thb, 2),
        }
    except Exception as exc:
        logger.error('execute_paper_trade DB error: %s', exc)
        db.session.rollback()
        return {'ok': False, 'message': str(exc), 'trade': None, 'price': price_f, 'amount': coin_qty, 'cost': cost_thb}


def reset_paper_wallet(user, initial_thb=DEFAULT_PAPER_INITIAL_THB):
    """Reset user's virtual Paper Simulation Wallet (including Sim Studio sub-portfolios & orders)."""
    _set_attr_if_exists(user, 'paper_thb', float(initial_thb))
    _set_attr_if_exists(user, 'paper_holdings_json', '{}')
    _set_attr_if_exists(user, 'paper_state_json', '{}')
    try:
        db.session.commit()
    except Exception as exc:
        logger.error('reset_paper_wallet error: %s', exc)
        db.session.rollback()
    return get_paper_wallet(user, tickers={})


def get_ohlc_series(client, symbol, timeframe='1D', limit=100):
    """
    Fetch aligned close and volume series for technical strategies.
    Returns (closes, volumes); both lists are empty on error.
    """
    tf = str(timeframe or '1D')
    seconds_map = {
        '1D': 86400,
        '240': 14400,
        '60': 3600,
        '15': 900,
        '5': 300,
    }
    seconds = seconds_map.get(tf, 86400)
    now = int(time.time())
    start_ts = now - (max(int(limit), 10) * seconds * 2)

    order_sym = to_order_symbol(symbol)
    symbols_to_try = [order_sym]
    if symbol and symbol != order_sym:
        symbols_to_try.append(symbol)

    for sym in symbols_to_try:
        try:
            ohlc = client.get_history_ohlc(sym, tf, start_ts, now)
        except Exception as exc:
            logger.warning("OHLC fetch error for %s (%s): %s", sym, tf, exc)
            continue

        if isinstance(ohlc, dict) and ohlc.get('s') == 'ok':
            raw_closes = ohlc.get('c')
            raw_volumes = ohlc.get('v') if isinstance(ohlc.get('v'), list) else []
            if isinstance(raw_closes, list) and raw_closes:
                closes = []
                volumes = []
                for idx, val in enumerate(raw_closes):
                    fval = _safe_float(val, -1.0)
                    if fval > 0:
                        closes.append(fval)
                        vol = _safe_float(raw_volumes[idx], 0.0) if idx < len(raw_volumes) else 0.0
                        volumes.append(max(0.0, vol))
                if closes:
                    return closes, volumes
    return [], []


def get_ohlc_data(client, symbol, timeframe='1D', limit=100):
    """
    Standardized OHLC closing-price fetcher for technical strategies.
    timeframe: '15', '60', '240', '1D'
    Returns list of float closing prices (empty list on error).
    """
    closes, _volumes = get_ohlc_series(client, symbol, timeframe=timeframe, limit=limit)
    return closes


# ==============================================================================
# COOLDOWN, RISK MANAGEMENT & ORDER EXECUTION
# ==============================================================================

def is_in_cooldown(strategy, now=None):
    """Return True if strategy executed more recently than cooldown_minutes."""
    last_run = getattr(strategy, 'last_run', None)
    if not last_run:
        return False
    cooldown_min = _safe_int(_get_attr(strategy, 'cooldown_minutes', 15), 15)
    if cooldown_min <= 0:
        return False
    ref_now = now or datetime.utcnow()
    return (ref_now - last_run) < timedelta(minutes=cooldown_min)


def check_risk_management(strategy, current_price):
    """
    Evaluate Stop-Loss, Take-Profit, and Trailing Stop against open entry.
    Updates strategy.highest_price_since_entry when current_price makes a new high.
    Returns (trigger_type, reason_str) or (None, None).
    """
    price = _safe_float(current_price, 0.0)
    entry = _safe_float(_get_attr(strategy, 'last_entry_price', 0.0), 0.0)
    if price <= 0 or entry <= 0:
        return None, None

    highest = _safe_float(_get_attr(strategy, 'highest_price_since_entry', 0.0), 0.0)
    if highest <= 0 or price > highest:
        highest = price
        _set_attr_if_exists(strategy, 'highest_price_since_entry', highest)

    stop_loss_pct = _safe_float(_get_attr(strategy, 'stop_loss_pct', 0.0), 0.0)
    take_profit_pct = _safe_float(_get_attr(strategy, 'take_profit_pct', 0.0), 0.0)
    trailing_stop_pct = _safe_float(_get_attr(strategy, 'trailing_stop_pct', 0.0), 0.0)

    # 1. Stop-Loss
    if stop_loss_pct > 0:
        sl_price = entry * (1.0 - stop_loss_pct / 100.0)
        if price <= sl_price:
            return 'STOP_LOSS', f'SL triggered at {price:.2f} <= {sl_price:.2f} (-{stop_loss_pct}%)'

    # 2. Take-Profit
    if take_profit_pct > 0:
        tp_price = entry * (1.0 + take_profit_pct / 100.0)
        if price >= tp_price:
            return 'TAKE_PROFIT', f'TP triggered at {price:.2f} >= {tp_price:.2f} (+{take_profit_pct}%)'

    # 3. Trailing Stop
    if trailing_stop_pct > 0 and highest > 0:
        trail_price = highest * (1.0 - trailing_stop_pct / 100.0)
        if price <= trail_price:
            return 'TRAILING_STOP', f'Trailing stop at {price:.2f} <= {trail_price:.2f} (peak {highest:.2f})'

    return None, None


def check_daily_circuit_breaker(user_id):
    """
    Global Daily Max Loss Circuit Breaker.
    If user.daily_max_loss_pct > 0 and today's realized live trading loss exceeds that %,
    blocks new live BUY orders for the remainder of the UTC day.
    Returns (allowed: bool, reason: str).
    """
    try:
        user = db.session.get(User, user_id) if user_id else None
        max_loss_pct = _safe_float(getattr(user, 'daily_max_loss_pct', 0.0), 0.0) if user else 0.0
        if max_loss_pct <= 0:
            return True, ''

        # Use Asia/Bangkok midnight (UTC+7) converted back to UTC for DB comparison
        now_bkk = datetime.utcnow() + BKK_OFFSET
        day_start = now_bkk.replace(hour=0, minute=0, second=0, microsecond=0) - BKK_OFFSET
        today_trades = (
            TradeHistory.query.filter(
                TradeHistory.user_id == user_id,
                TradeHistory.timestamp >= day_start,
            )
            .order_by(TradeHistory.timestamp.asc())
            .all()
        )
        live_today = [t for t in today_trades if not bool(getattr(t, 'is_paper', False)) and not str(t.strategy_label or '').startswith('[PAPER]')]
        if not live_today:
            return True, ''

        # Track per-symbol cost basis and realized PnL for today
        buy_qty = {}
        buy_cost = {}
        realized_pnl = 0.0
        deployed_basis = 0.0

        for t in live_today:
            sym = to_order_symbol(t.symbol)
            side_t = str(t.side or '').upper()
            qty = _safe_float(t.amount, 0.0)
            cost = _safe_float(t.cost, 0.0)
            if side_t == 'BUY' and qty > 0 and cost > 0:
                buy_qty[sym] = buy_qty.get(sym, 0.0) + qty
                buy_cost[sym] = buy_cost.get(sym, 0.0) + cost
                deployed_basis += cost
            elif side_t == 'SELL' and qty > 0:
                cur_q = buy_qty.get(sym, 0.0)
                cur_c = buy_cost.get(sym, 0.0)
                avg_px = (cur_c / cur_q) if cur_q > 0 else 0.0
                if avg_px > 0:
                    sold_from_today = min(qty, cur_q)
                    buy_qty[sym] = max(0.0, cur_q - sold_from_today)
                    buy_cost[sym] = max(0.0, cur_c - avg_px * sold_from_today)
                else:
                    # Fallback to last prior LIVE BUY for this symbol (handle BTC_THB/THB_BTC & NULL is_paper)
                    from sqlalchemy import or_
                    sym_variants = list({t.symbol, to_order_symbol(t.symbol), to_ticker_symbol(t.symbol)})
                    prev_buy = (
                        TradeHistory.query.filter(
                            TradeHistory.user_id == user_id,
                            TradeHistory.symbol.in_(sym_variants),
                            TradeHistory.side == 'BUY',
                            or_(TradeHistory.is_paper.is_(False), TradeHistory.is_paper.is_(None)),
                            TradeHistory.timestamp < day_start,
                        )
                        .order_by(TradeHistory.timestamp.desc())
                        .first()
                    )
                    if prev_buy and not str(prev_buy.strategy_label or '').startswith('[PAPER]') and _safe_float(prev_buy.price, 0.0) > 0:
                        avg_px = _safe_float(prev_buy.price, 0.0)
                        deployed_basis += avg_px * qty
                if avg_px > 0:
                    realized_pnl += (cost - avg_px * qty)

        if realized_pnl < 0 and deployed_basis > 0:
            loss_pct = abs(realized_pnl) / deployed_basis * 100.0
            if loss_pct >= max_loss_pct:
                return False, f'Daily circuit breaker active: realized loss {loss_pct:.2f}% >= {max_loss_pct:.1f}% limit'
        return True, ''
    except Exception as exc:
        logger.warning("Circuit breaker check failed; blocking BUY: %s", exc)
        return False, 'Daily circuit breaker check failed'


def _get_assigned_wallet(strategy):
    """Return the WalletAccount assigned to strategy if owned by strategy.user_id, else None."""
    wid = getattr(strategy, 'wallet_id', None)
    if not wid:
        return None
    try:
        from app.models import WalletAccount
        w = db.session.get(WalletAccount, wid)
        if w is not None and w.user_id == strategy.user_id:
            return w
    except Exception:
        pass
    return None


def _is_bot_vault(wallet) -> bool:
    return wallet is not None and str(getattr(wallet, 'wallet_type', '') or '').upper() == 'BOT_VAULT'


def _resolve_buy_amount_thb(strategy, default_thb, thb_avail):
    """
    Resolve BUY order size in THB:
    - FULL_WALLET: deploy `wallet_deploy_pct`% of available vault/bot THB.
    - FIXED: use `default_thb`.
    """
    sizing = str(_get_attr(strategy, 'sizing_mode', 'FIXED') or 'FIXED').strip().upper()
    if sizing == 'FULL_WALLET':
        deploy_pct = max(10.0, min(100.0, _safe_float(_get_attr(strategy, 'wallet_deploy_pct', 100.0), 100.0)))
        wallet = _get_assigned_wallet(strategy)
        if wallet is not None and not wallet.is_locked:
            vault_cash = _safe_float(wallet.balance_thb, 0.0)
            target = vault_cash * (deploy_pct / 100.0)
            if not bool(_get_attr(strategy, 'paper_mode', False)):
                target = min(target, _safe_float(thb_avail, 0.0))
            return round(max(0.0, target), 2)
        return round(max(0.0, _safe_float(thb_avail, 0.0) * (deploy_pct / 100.0)), 2)
    return _safe_float(default_thb, 0.0)


def execute_order(client, strategy, side, amount, current_price, label=None, reset_entry_on_sell=True, symbol_override=None, ai_reason=''):
    """
    Unified order execution supporting both Live Bitkub orders and Paper Trading.
    - For BUY: `amount` is in THB.
    - For SELL: `amount` is in base asset units.
    Enforces MIN_ORDER_THB (10 THB), updates entry/peak/last_run state, and logs TradeHistory.
    Returns True if order filled (live or paper), False otherwise.
    """
    side_u = str(side).upper()
    price = _safe_float(current_price, 0.0)
    amt = _safe_float(amount, 0.0)
    if price <= 0 or amt <= 0:
        return False

    paper_mode = bool(_get_attr(strategy, 'paper_mode', False))
    assigned_wallet = _get_assigned_wallet(strategy)
    is_dedicated_vault = _is_bot_vault(assigned_wallet)

    if side_u == 'BUY':
        # Enforce Per-Strategy Hard Budget Cap & Assigned Wallet Lock/Balance for LIVE bots
        if not paper_mode:
            try:
                from app.wallets import check_and_cap_bot_buy
                allowed, capped_thb, block_reason = check_and_cap_bot_buy(strategy, amt)
                if not allowed:
                    _log_guard_block(strategy, block_reason)
                    return False
                amt = capped_thb
            except Exception as exc:
                logger.warning("Wallet/budget cap check failed; blocking LIVE BUY: %s", exc)
                _log_guard_block(strategy, 'Wallet/budget cap check failed')
                return False
        elif is_dedicated_vault:
            if assigned_wallet.is_locked:
                _log_guard_block(strategy, f'Dedicated vault "{assigned_wallet.name}" is locked')
                return False
            v_bal = _safe_float(assigned_wallet.balance_thb, 0.0)
            if v_bal < MIN_ORDER_THB:
                _log_guard_block(strategy, f'Insufficient balance in "{assigned_wallet.name}" (฿{v_bal:,.2f})')
                return False
            amt = min(amt, v_bal)
        cost_thb = amt
        asset_qty = cost_thb / price
    elif side_u == 'SELL':
        asset_qty = amt
        cost_thb = asset_qty * price
    else:
        return False

    target_symbol = symbol_override or strategy.symbol

    if side_u == 'SELL' and is_dedicated_vault:
        from app.wallets import wallet_holding_qty
        held_now = wallet_holding_qty(assigned_wallet, target_symbol)
        if held_now <= 1e-12:
            _log_guard_block(strategy, f'No {target_symbol} holding in dedicated vault')
            return False
        if amt > held_now:
            amt = held_now
            asset_qty = held_now
            cost_thb = asset_qty * price

    if cost_thb < MIN_ORDER_THB:
        logger.info("Order skipped (< %.2f THB min): %s %s %.2f THB", MIN_ORDER_THB, side_u, target_symbol, cost_thb)
        return False

    base_label = label or getattr(strategy, 'strategy_type', 'BOT')

    if not paper_mode and side_u == 'BUY':
        cb_ok, cb_reason = check_daily_circuit_breaker(getattr(strategy, 'user_id', None))
        if not cb_ok:
            logger.warning("LIVE BUY blocked (%s): %s", target_symbol, cb_reason)
            return False

    if paper_mode and is_dedicated_vault:
        # Institutional Net-Fee (0.25%) Dedicated Bot Vault Accounting (isolated per bot)
        from app.wallets import record_vault_buy_fill, record_vault_sell_fill
        realized_pnl = 0.0
        if side_u == 'BUY':
            gross_thb = round(cost_thb, 4)
            fee_thb = round(gross_thb * PAPER_FEE_RATE, 4)
            net_thb = round(max(0.0, gross_thb - fee_thb), 4)
            asset_qty = net_thb / price
            record_vault_buy_fill(assigned_wallet, target_symbol, gross_thb, price, asset_qty, fee_thb)
            from app.wallets import wallet_holding_qty
            old_qty = _safe_float(_get_attr(strategy, 'current_asset_qty', 0.0))
            old_entry = _safe_float(_get_attr(strategy, 'last_entry_price', 0.0))
            new_qty = wallet_holding_qty(assigned_wallet, target_symbol) or (old_qty + asset_qty)
            coin_basis = 0.0
            try:
                from app.wallets import ensure_wallet_holdings, _norm_hold_symbol
                slot = ensure_wallet_holdings(assigned_wallet).get(_norm_hold_symbol(target_symbol) or '', {})
                coin_basis = _safe_float(slot.get('cost_basis'), 0.0)
            except Exception:
                coin_basis = _safe_float(assigned_wallet.cost_basis_thb, 0.0)
            w_avg = (coin_basis / new_qty) if (new_qty > 0 and coin_basis > 0) else price
            _set_attr_if_exists(strategy, 'current_asset_qty', new_qty)
            _set_attr_if_exists(strategy, 'current_cash_qty', _safe_float(assigned_wallet.balance_thb, 0.0))
            _set_attr_if_exists(strategy, 'last_entry_price', w_avg)
            _set_attr_if_exists(strategy, 'highest_price_since_entry', max(price, _safe_float(_get_attr(strategy, 'highest_price_since_entry', 0.0))))
            cost_log = gross_thb
        else:
            from app.wallets import wallet_holding_qty
            held_now = wallet_holding_qty(assigned_wallet, target_symbol)
            sell_qty = min(asset_qty, held_now)
            if sell_qty * price < MIN_ORDER_THB:
                return False
            gross_thb = round(sell_qty * price, 4)
            fee_thb = round(gross_thb * PAPER_FEE_RATE, 4)
            net_thb = round(max(0.0, gross_thb - fee_thb), 4)
            realized_pnl = record_vault_sell_fill(assigned_wallet, target_symbol, sell_qty, price, gross_thb, fee_thb)
            asset_qty = sell_qty
            remaining_qty = wallet_holding_qty(assigned_wallet, target_symbol)
            _set_attr_if_exists(strategy, 'current_asset_qty', remaining_qty)
            _set_attr_if_exists(strategy, 'current_cash_qty', _safe_float(assigned_wallet.balance_thb, 0.0))
            if reset_entry_on_sell and remaining_qty <= 1e-10:
                _set_attr_if_exists(strategy, 'last_entry_price', 0.0)
                _set_attr_if_exists(strategy, 'highest_price_since_entry', 0.0)
                _set_attr_if_exists(strategy, 'safety_orders_filled', 0)
            cost_log = net_thb

        strategy.last_run = datetime.utcnow()
        log_trade(
            strategy,
            side_u,
            price,
            asset_qty,
            cost_log,
            label=f'[PAPER] {base_label}',
            symbol_override=target_symbol,
            ai_reason=ai_reason,
            fee=fee_thb,
            gross_cost=gross_thb,
            net_cost=net_thb,
            fee_thb=fee_thb,
            realized_pnl_thb=realized_pnl,
        )
        logger.info("[PAPER-VAULT] %s %s qty=%.6f gross=%.2f fee=%.2f @ %.2f", side_u, target_symbol, asset_qty, gross_thb, fee_thb, price)
        try:
            from app.line_bot import notify_trade_execution
            notify_trade_execution(strategy.user_id, target_symbol, side_u, price, asset_qty, cost_log, True, base_label)
        except Exception:
            pass
        _notify_in_app_trade(strategy, target_symbol, side_u, price, cost_log, True, base_label)
        return True

    if paper_mode:
        # Update user's virtual Paper Wallet when available; keep strategy state in sync
        user = db.session.get(User, strategy.user_id) if getattr(strategy, 'user_id', None) else None
        logged_via_wallet = False
        if user is not None and hasattr(user, 'paper_thb'):
            res = execute_paper_trade(
                user,
                target_symbol,
                side_u,
                amt,
                price,
                strategy_id=getattr(strategy, 'id', None),
                strategy_label=f'[PAPER] {base_label}',
                ai_reason=ai_reason,
            )
            logged_via_wallet = bool(res.get('ok'))
            if not logged_via_wallet:
                strat_held = _safe_float(_get_attr(strategy, 'current_asset_qty', 0.0))
                if side_u == 'BUY' or (strat_held + 1e-10 < amt):
                    _log_guard_block(strategy, res.get('message', 'Paper wallet trade rejected'))
                    return False
            if logged_via_wallet:
                asset_qty = _safe_float(res.get('amount'), asset_qty)
                cost_thb = _safe_float(res.get('cost'), cost_thb)

        if side_u == 'BUY':
            if not symbol_override:
                old_qty = _safe_float(_get_attr(strategy, 'current_asset_qty', 0.0))
                old_entry = _safe_float(_get_attr(strategy, 'last_entry_price', 0.0))
                new_qty = old_qty + asset_qty
                if old_qty > 0 and old_entry > 0 and new_qty > 0:
                    w_avg = (old_qty * old_entry + asset_qty * price) / new_qty
                else:
                    w_avg = price
                _set_attr_if_exists(strategy, 'current_asset_qty', new_qty)
                _set_attr_if_exists(strategy, 'last_entry_price', w_avg)
                _set_attr_if_exists(strategy, 'highest_price_since_entry', max(price, _safe_float(_get_attr(strategy, 'highest_price_since_entry', 0.0))))
            cash = _safe_float(_get_attr(strategy, 'current_cash_qty', 0.0))
            if cash > 0:
                _set_attr_if_exists(strategy, 'current_cash_qty', max(0.0, cash - cost_thb))
        else:
            remaining_qty = 0.0
            if not symbol_override:
                held = _safe_float(_get_attr(strategy, 'current_asset_qty', 0.0))
                remaining_qty = max(0.0, held - asset_qty)
                _set_attr_if_exists(strategy, 'current_asset_qty', remaining_qty)
            _set_attr_if_exists(strategy, 'current_cash_qty', _safe_float(_get_attr(strategy, 'current_cash_qty', 0.0)) + cost_thb)
            if reset_entry_on_sell and not symbol_override and remaining_qty <= 1e-10:
                _set_attr_if_exists(strategy, 'last_entry_price', 0.0)
                _set_attr_if_exists(strategy, 'highest_price_since_entry', 0.0)
                _set_attr_if_exists(strategy, 'safety_orders_filled', 0)

        strategy.last_run = datetime.utcnow()
        if not logged_via_wallet:
            log_trade(
                strategy,
                side_u,
                price,
                asset_qty,
                cost_thb,
                label=f'[PAPER] {base_label}',
                symbol_override=target_symbol,
                ai_reason=ai_reason,
                fee=round(cost_thb * PAPER_FEE_RATE, 4),
            )
        else:
            try:
                db.session.commit()
            except Exception:
                db.session.rollback()
        logger.info("[PAPER] %s %s qty=%.6f cost=%.2f @ %.2f", side_u, target_symbol, asset_qty, cost_thb, price)
        try:
            from app.line_bot import notify_trade_execution
            notify_trade_execution(strategy.user_id, target_symbol, side_u, price, asset_qty, cost_thb, True, base_label)
        except Exception:
            pass
        _notify_in_app_trade(strategy, target_symbol, side_u, price, cost_thb, True, base_label)
        return True

    # Live Bitkub order
    order_sym = to_order_symbol(target_symbol)
    try:
        if side_u == 'BUY':
            resp = client.place_bid(order_sym, cost_thb, 0, 'market')
        else:
            resp = client.place_ask(order_sym, asset_qty, 0, 'market')
    except Exception as exc:
        logger.error("Bitkub order exception (%s %s): %s", side_u, order_sym, exc)
        return False

    if isinstance(resp, dict) and resp.get('error') == 0:
        # Parse real fill price/qty/fee from Bitkub response when available
        res_obj = resp.get('result') if isinstance(resp.get('result'), dict) else {}
        fill_fee = _safe_float(res_obj.get('fee'), 0.0)
        fill_rat = _safe_float(res_obj.get('rat'), 0.0)
        fill_rec = _safe_float(res_obj.get('rec'), 0.0)
        fill_amt = _safe_float(res_obj.get('amt'), 0.0)

        if side_u == 'BUY':
            if fill_amt > 0:
                cost_thb = fill_amt
            if fill_rat > 0:
                price = fill_rat
            eff_fee = fill_fee if fill_fee > 0 else round(cost_thb * PAPER_FEE_RATE, 4)
            if fill_rec > 0:
                asset_qty = fill_rec
            elif price > 0:
                asset_qty = max(0.0, cost_thb - eff_fee) / price
            elif asset_qty > 0 and cost_thb > 0:
                price = cost_thb / asset_qty
        else:
            if fill_amt > 0:
                asset_qty = fill_amt
            if fill_rat > 0:
                price = fill_rat
            gross_sell = (asset_qty * price) if (asset_qty > 0 and price > 0) else cost_thb
            eff_fee = fill_fee if fill_fee > 0 else round(gross_sell * PAPER_FEE_RATE, 4)
            if fill_rec > 0:
                cost_thb = fill_rec
            elif price > 0:
                cost_thb = max(0.0, gross_sell - eff_fee)
            elif asset_qty > 0 and cost_thb > 0:
                price = cost_thb / asset_qty

        if not symbol_override:
            if side_u == 'BUY':
                old_qty = _safe_float(_get_attr(strategy, 'current_asset_qty', 0.0))
                old_entry = _safe_float(_get_attr(strategy, 'last_entry_price', 0.0))
                new_qty = old_qty + asset_qty
                w_avg = ((old_qty * old_entry + asset_qty * price) / new_qty) if (old_qty > 0 and old_entry > 0 and new_qty > 0) else price
                _set_attr_if_exists(strategy, 'last_entry_price', w_avg)
                _set_attr_if_exists(strategy, 'highest_price_since_entry', max(price, _safe_float(_get_attr(strategy, 'highest_price_since_entry', 0.0))))
            elif reset_entry_on_sell:
                _set_attr_if_exists(strategy, 'last_entry_price', 0.0)
                _set_attr_if_exists(strategy, 'highest_price_since_entry', 0.0)
                _set_attr_if_exists(strategy, 'safety_orders_filled', 0)

        strategy.last_run = datetime.utcnow()
        realized_pnl_live = 0.0
        if side_u == 'BUY':
            gross_live = cost_thb
            net_live = max(0.0, gross_live - eff_fee)
        else:
            gross_live = (asset_qty * price) if (asset_qty > 0 and price > 0) else (cost_thb + eff_fee)
            net_live = cost_thb
        try:
            if is_dedicated_vault:
                from app.wallets import record_vault_buy_fill, record_vault_sell_fill, wallet_holding_qty
                if side_u == 'BUY':
                    record_vault_buy_fill(assigned_wallet, order_sym, gross_live, price, asset_qty, eff_fee)
                else:
                    realized_pnl_live = record_vault_sell_fill(assigned_wallet, order_sym, asset_qty, price, gross_live, eff_fee)
                _set_attr_if_exists(strategy, 'current_asset_qty', wallet_holding_qty(assigned_wallet, order_sym))
                _set_attr_if_exists(strategy, 'current_cash_qty', _safe_float(assigned_wallet.balance_thb, 0.0))
            else:
                from app.wallets import record_bot_wallet_flow
                record_bot_wallet_flow(strategy, side_u, cost_thb)
        except Exception as exc:
            logger.error("Wallet flow recording error (%s %s): %s", side_u, order_sym, exc)
        log_trade(
            strategy,
            side_u,
            price,
            asset_qty,
            cost_thb,
            label=base_label,
            symbol_override=order_sym,
            ai_reason=ai_reason,
            fee=fill_fee,
            gross_cost=gross_live,
            net_cost=net_live,
            fee_thb=eff_fee,
            realized_pnl_thb=realized_pnl_live,
        )
        logger.info("LIVE %s %s qty=%.6f cost=%.2f @ %.2f (fee=%.4f)", side_u, order_sym, asset_qty, cost_thb, price, fill_fee)
        try:
            from app.line_bot import notify_trade_execution
            notify_trade_execution(strategy.user_id, order_sym, side_u, price, asset_qty, cost_thb, False, base_label)
        except Exception:
            pass
        _notify_in_app_trade(strategy, order_sym, side_u, price, cost_thb, False, base_label)
        return True

    logger.warning("Order rejected (%s %s): %s", side_u, order_sym, resp)
    return False


def _notify_in_app_trade(strategy, symbol, side, price, cost_thb, paper, label=''):
    try:
        from app.notify import notify_bot_trade
        notify_bot_trade(
            getattr(strategy, 'user_id', None),
            symbol,
            side,
            price,
            cost_thb,
            paper=paper,
            label=label or getattr(strategy, 'strategy_type', ''),
        )
    except Exception:
        pass


def execute_custom_rules(strategy_id):
    """Member-designed IF/THEN rules using RSI, EMA, price change, and volume."""
    from app.custom_rules import decide_custom_action, sanitize_ruleset

    strategy = db.session.get(TradeSettings, strategy_id)
    if not strategy or not strategy.is_active:
        return False

    paper_mode = bool(_get_attr(strategy, 'paper_mode', False))
    client = get_client(strategy.user_id)
    if not client and not paper_mode:
        return False
    eval_client = client if client is not None else BitkubClient('', '')

    ruleset = sanitize_ruleset(getattr(strategy, 'custom_rules_json', '') or '')
    if not (ruleset.get('buy') or ruleset.get('sell')):
        return False

    closes, volumes = get_ohlc_series(eval_client, strategy.symbol, strategy.timeframe or '60', limit=120)
    if len(closes) < 20:
        return False
    current_price = resolve_current_price(eval_client, strategy.symbol, fallback=closes[-1])
    if current_price <= 0:
        return False

    thb_avail, asset_avail = _get_position_and_funds(client, strategy, current_price)
    if thb_avail is None:
        return False
    if _try_risk_exit(client, strategy, current_price, asset_avail):
        return True
    if is_in_cooldown(strategy):
        return False

    action = decide_custom_action(ruleset, closes, volumes, calculate_rsi, calculate_ema)
    trade_amount = _safe_float(strategy.dca_amount, 500.0) or 500.0
    if action == 'BUY':
        buy_amt = _resolve_buy_amount_thb(strategy, trade_amount, thb_avail)
        if thb_avail >= buy_amt and buy_amt >= MIN_ORDER_THB:
            return execute_order(client, strategy, 'BUY', buy_amt, current_price, label='CUSTOM')
    elif action == 'SELL':
        if _is_bot_vault(_get_assigned_wallet(strategy)):
            sell_amt_asset = asset_avail
        else:
            sell_amt_asset = min(trade_amount / current_price, asset_avail) if current_price else 0.0
        if sell_amt_asset * current_price >= MIN_ORDER_THB:
            return execute_order(client, strategy, 'SELL', sell_amt_asset, current_price, label='CUSTOM')
    return False


def _get_position_and_funds(client, strategy, current_price):
    """
    Returns (thb_avail, asset_avail) respecting Dedicated Bot Vaults (BOT_VAULT) and paper_mode.
    """
    wallet = _get_assigned_wallet(strategy)
    if _is_bot_vault(wallet):
        vault_cash = _safe_float(wallet.balance_thb, 0.0)
        from app.wallets import wallet_holding_qty
        vault_qty = wallet_holding_qty(wallet, strategy.symbol)
        if bool(_get_attr(strategy, 'paper_mode', False)):
            return vault_cash, vault_qty
        thb_avail, real_asset = get_available_balances(client, strategy.symbol)
        if thb_avail is None:
            return None, None
        return min(thb_avail, vault_cash), min(real_asset, vault_qty)

    if bool(_get_attr(strategy, 'paper_mode', False)):
        cash = _safe_float(_get_attr(strategy, 'current_cash_qty', 0.0), 0.0)
        asset = _safe_float(_get_attr(strategy, 'current_asset_qty', 0.0), 0.0)
        # If paper cash wasn't initialized yet, seed from budget or 10x trade amount
        if cash <= 0 and asset <= 0:
            seed = _safe_float(_get_attr(strategy, 'budget', 0.0), 0.0)
            if seed <= 0:
                seed = max(_safe_float(_get_attr(strategy, 'dca_amount', 1000.0), 1000.0) * 10.0, 10000.0)
            cash = seed
            _set_attr_if_exists(strategy, 'current_cash_qty', cash)
        return cash, asset

    return get_available_balances(client, strategy.symbol)


def _try_risk_exit(client, strategy, current_price, asset_avail):
    """
    Check SL/TP/Trailing Stop and immediately sell if triggered.
    Returns True if a risk-management exit was executed.
    """
    trigger, reason = check_risk_management(strategy, current_price)
    if not trigger:
        # Persist updated highest_price_since_entry if changed
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
        return False

    if asset_avail is not None and asset_avail * current_price >= MIN_ORDER_THB:
        label_map = {
            'STOP_LOSS': 'SL',
            'TAKE_PROFIT': 'TP',
            'TRAILING_STOP': 'TRAIL',
        }
        short_lbl = label_map.get(trigger, 'RISK')
        logger.info("Risk exit (%s) for %s: %s", trigger, strategy.symbol, reason)
        return execute_order(
            client,
            strategy,
            'SELL',
            asset_avail,
            current_price,
            label=short_lbl,
            reset_entry_on_sell=True,
        )
    return False


# ==============================================================================
# TECHNICAL INDICATORS
# ==============================================================================

def calculate_sma(prices, period):
    if not prices or period <= 0 or len(prices) < period:
        return None
    sma_values = []
    window_sum = sum(prices[:period])
    sma_values.append(window_sum / period)
    for i in range(period, len(prices)):
        window_sum += prices[i] - prices[i - period]
        sma_values.append(window_sum / period)
    return sma_values


def calculate_ema(prices, period):
    if not prices or period <= 0 or len(prices) < period:
        return None

    alpha = 2.0 / (period + 1.0)
    sma = sum(prices[:period]) / period
    ema_values = [sma]

    for price in prices[period:]:
        ema_today = (price * alpha) + (ema_values[-1] * (1.0 - alpha))
        ema_values.append(ema_today)

    return ema_values


def calculate_rsi(prices, period=14):
    if not prices or period <= 0 or len(prices) < period + 1:
        return []

    deltas = [prices[i] - prices[i - 1] for i in range(1, len(prices))]
    gains = [x if x > 0 else 0.0 for x in deltas]
    losses = [-x if x < 0 else 0.0 for x in deltas]

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    def _rsi_from_avgs(ag, al):
        if al == 0:
            if ag == 0:
                return 50.0
            return 100.0
        rs = ag / al
        return 100.0 - (100.0 / (1.0 + rs))

    rsi_values = [_rsi_from_avgs(avg_gain, avg_loss)]

    for i in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        rsi_values.append(_rsi_from_avgs(avg_gain, avg_loss))

    return rsi_values


def calculate_macd(prices, fast=12, slow=26, signal=9):
    if not prices or fast <= 0 or slow <= 0 or signal <= 0:
        return None, None
    if len(prices) < slow + signal:
        return None, None

    ema_fast = calculate_ema(prices, fast)
    ema_slow = calculate_ema(prices, slow)
    if not ema_fast or not ema_slow:
        return None, None

    diff_len = len(ema_fast) - len(ema_slow)
    if diff_len < 0:
        return None, None
    ema_fast_trimmed = ema_fast[diff_len:]

    macd_line = [f - s for f, s in zip(ema_fast_trimmed, ema_slow)]
    signal_line = calculate_ema(macd_line, signal)
    if not signal_line:
        return None, None

    # Trim macd_line to align 1:1 with signal_line at the tail
    aligned_macd = macd_line[-len(signal_line):]
    return aligned_macd, signal_line


def calculate_bollinger_bands(prices, period=20, num_std=2.0):
    """
    Returns (upper_band, middle_band, lower_band) lists aligned to the last len(prices)-period+1 bars,
    or (None, None, None) if insufficient data.
    """
    if not prices or period <= 1 or len(prices) < period:
        return None, None, None

    upper, middle, lower = [], [], []
    for i in range(period, len(prices) + 1):
        window = prices[i - period:i]
        mean = sum(window) / period
        variance = sum((p - mean) ** 2 for p in window) / period
        std = math.sqrt(variance)
        middle.append(mean)
        upper.append(mean + num_std * std)
        lower.append(mean - num_std * std)

    return upper, middle, lower


# ==============================================================================
# LOW RISK / LONG TERM STRATEGIES
# ==============================================================================

def check_time_trigger(strategy, now=None):
    """
    Check if a DCA strategy's scheduled time has been reached in Asia/Bangkok (UTC+7).
    Using >= dca_time (combined with _is_dca_due) prevents missing the whole day if 1 minute is skipped.
    If dca_time is empty, returns True (interval check handles frequency).
    """
    dca_time = getattr(strategy, 'dca_time', None)
    if not dca_time:
        return True
    raw = str(dca_time).strip()
    if ':' in raw:
        parts = raw.split(':', 1)
        try:
            hh = max(0, min(23, int(parts[0])))
            mm = max(0, min(59, int(parts[1])))
            raw = f'{hh:02d}:{mm:02d}'
        except (TypeError, ValueError):
            pass
    ref_bkk = now if now is not None else (datetime.utcnow() + BKK_OFFSET)
    return ref_bkk.strftime('%H:%M') >= raw


def _is_dca_due(strategy, now_utc=None):
    """Check whether DCA interval has elapsed since last_run (using Asia/Bangkok calendar day for daily)."""
    last_run = getattr(strategy, 'last_run', None)
    if not last_run:
        return True
    ref = now_utc or datetime.utcnow()
    interval = str(getattr(strategy, 'dca_interval', 'daily') or 'daily').lower()

    if interval == 'hourly':
        return (ref - last_run) >= timedelta(hours=1)
    if interval == 'weekly':
        return (ref - last_run) >= timedelta(days=7)
    if interval == 'monthly':
        return (ref - last_run) >= timedelta(days=30)
    # Default: daily (Asia/Bangkok calendar date)
    return (last_run + BKK_OFFSET).date() < (ref + BKK_OFFSET).date()


def execute_dca(strategy_id):
    """
    LOW RISK / LONG TERM: Smart DCA + 3Commas-style Safety Orders (Averaging Down)
    - Regular interval buy (hourly / daily / weekly / monthly).
    - Optional Dip Boost: if RSI(14) < 35, boosts buy size by 1.25x (capped at available THB).
    - Optional Safety Orders: when price drops step_pct * (filled + 1) below last_entry_price,
      buys scaled base_amount * (volume_scale ** filled) and updates weighted-average entry.
    """
    strategy = db.session.get(TradeSettings, strategy_id)
    if not strategy or not strategy.is_active:
        return False

    paper_mode = bool(_get_attr(strategy, 'paper_mode', False))
    client = get_client(strategy.user_id)
    if not client and not paper_mode:
        return False

    eval_client = client if client is not None else BitkubClient('', '')

    base_amount = _safe_float(strategy.dca_amount, 0.0)
    if base_amount < MIN_ORDER_THB:
        return False

    current_price = resolve_current_price(eval_client, strategy.symbol)
    if current_price <= 0:
        return False

    thb_avail, asset_avail = _get_position_and_funds(client, strategy, current_price)
    if thb_avail is None:
        return False

    # Check SL/TP/Trailing exit if configured
    if _try_risk_exit(client, strategy, current_price, asset_avail):
        return True

    # 3Commas-style DCA Safety Orders (averaging down on dip even between scheduled DCA times)
    so_count = _safe_int(_get_attr(strategy, 'safety_order_count', 0), 0)
    so_filled = _safe_int(_get_attr(strategy, 'safety_orders_filled', 0), 0)
    entry_px = _safe_float(_get_attr(strategy, 'last_entry_price', 0.0), 0.0)
    if so_count > 0 and entry_px > 0 and so_filled < so_count and thb_avail >= MIN_ORDER_THB:
        step_pct = max(0.5, min(50.0, _safe_float(_get_attr(strategy, 'safety_order_step_pct', 2.0), 2.0)))
        vol_scale = max(1.0, min(5.0, _safe_float(_get_attr(strategy, 'safety_order_volume_scale', 1.5), 1.5)))
        trigger_px = entry_px * (1.0 - (step_pct * (so_filled + 1)) / 100.0)
        if current_price <= trigger_px:
            so_amount = min(base_amount * (vol_scale ** min(so_filled, 20)), thb_avail)
            if so_amount >= MIN_ORDER_THB:
                ok = execute_order(
                    client,
                    strategy,
                    'BUY',
                    so_amount,
                    current_price,
                    label=f'DCA-SO{so_filled + 1}',
                )
                if ok:
                    _set_attr_if_exists(strategy, 'safety_orders_filled', so_filled + 1)
                    try:
                        db.session.commit()
                    except Exception:
                        db.session.rollback()
                    return True

    if not _is_dca_due(strategy):
        return False

    if thb_avail < MIN_ORDER_THB:
        return False

    # Optional Dip Boost when RSI(14) < 35
    amount_thb = base_amount
    label = 'DCA'
    closes = get_ohlc_data(eval_client, strategy.symbol, strategy.timeframe or '60', limit=40)
    rsi_vals = calculate_rsi(closes, 14) if closes else []
    if rsi_vals and rsi_vals[-1] < 35.0:
        boosted = base_amount * 1.25
        amount_thb = min(boosted, thb_avail)
        label = 'DCA-DIP'

    if thb_avail < amount_thb:
        return False

    return execute_order(client, strategy, 'BUY', amount_thb, current_price, label=label)


def parse_rebalance_basket(raw):
    """
    Safely parse strategy.rebalance_basket (JSON string or list of dicts).
    Returns normalized list: [{'symbol': 'BTC_THB' or 'THB', 'base': 'BTC' or 'THB', 'target_pct': float}, ...]
    Returns [] if empty, invalid JSON, or has no valid crypto legs.
    """
    if not raw:
        return []
    data = raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            logger.warning("Invalid JSON in rebalance_basket; falling back to single-coin rebalance.")
            return []

    if not isinstance(data, list) or not data:
        return []

    parsed = []
    seen_bases = set()
    has_crypto = False

    for item in data:
        if not isinstance(item, dict):
            continue
        sym_raw = str(item.get('symbol') or '').strip().upper()
        pct = _safe_float(item.get('target_pct'), 0.0)
        if not sym_raw or pct <= 0:
            continue

        base = 'THB' if sym_raw in ('THB', 'THB_THB') else extract_base_asset(sym_raw)
        if not base or base in seen_bases:
            continue
        seen_bases.add(base)

        if base == 'THB':
            parsed.append({'symbol': 'THB', 'base': 'THB', 'target_pct': pct})
        else:
            has_crypto = True
            parsed.append({'symbol': f'{base}_THB', 'base': base, 'target_pct': pct})

    return parsed if has_crypto else []


def _execute_basket_rebalance(strategy, basket, client, tickers, real_balances, real_thb_free):
    """
    Multi-Coin Fund Rebalance:
    Evaluates the entire basket as one fund, executes SELL legs for overweight coins FIRST
    (freeing THB), then BUY legs for underweight coins, respecting MIN_ORDER_THB and paper_mode.
    Returns (executed_count, remaining_real_thb_free).
    """
    paper_mode = bool(_get_attr(strategy, 'paper_mode', False))
    threshold = _safe_float(strategy.rebalance_threshold, 5.0)
    if threshold <= 0:
        threshold = 5.0

    # Resolve live prices for every crypto leg; abort basket if any price is missing
    prices = {}
    for leg in basket:
        if leg['base'] == 'THB':
            continue
        p = resolve_current_price(client, leg['symbol'], tickers=tickers)
        if p <= 0:
            logger.warning("Basket rebalance skipped: missing price for %s", leg['symbol'])
            return 0, real_thb_free
        prices[leg['base']] = p

    # Compute current holdings for each coin in the basket
    coin_holdings = {}
    total_coin_value = 0.0
    paper_user = db.session.get(User, strategy.user_id) if (paper_mode and getattr(strategy, 'user_id', None)) else None
    paper_holdings = _load_paper_holdings(paper_user) if paper_user is not None else {}
    assigned_wallet = _get_assigned_wallet(strategy)
    vault_isolated = _is_bot_vault(assigned_wallet)
    if vault_isolated:
        from app.wallets import ensure_wallet_holdings, wallet_holding_qty
        ensure_wallet_holdings(assigned_wallet)

    for leg in basket:
        base = leg['base']
        if base == 'THB':
            continue
        if vault_isolated:
            qty = wallet_holding_qty(assigned_wallet, f'{base}_THB')
            if not paper_mode and isinstance(real_balances, dict):
                qty = min(qty, _safe_float((real_balances.get(base) or {}).get('available'), 0.0))
        elif paper_mode:
            qty = _safe_float(paper_holdings.get(base), 0.0)
        elif isinstance(real_balances, dict):
            qty = _safe_float((real_balances.get(base) or {}).get('available'), 0.0)
        else:
            qty = 0.0
        coin_holdings[base] = qty
        total_coin_value += qty * prices[base]

    # Determine THB cash pool belonging to this basket
    budget = _safe_float(strategy.budget, 0.0)
    if vault_isolated:
        cash_pool = _safe_float(assigned_wallet.balance_thb, 0.0)
        if not paper_mode:
            cash_pool = min(cash_pool, _safe_float(real_thb_free, 0.0))
    elif paper_mode:
        if paper_user is not None and hasattr(paper_user, 'paper_thb'):
            cash_pool = _safe_float(paper_user.paper_thb, 0.0)
            if budget > 0 and cash_pool > budget:
                cash_pool = budget
        else:
            cash_pool = _safe_float(strategy.current_cash_qty, 0.0) or budget
            if cash_pool <= 0:
                cash_pool = 10000.0
            strategy.current_cash_qty = cash_pool
    else:
        cash_pool = real_thb_free
        if budget > 0 and cash_pool > budget:
            cash_pool = budget

    total_basket_value = total_coin_value + cash_pool
    if total_basket_value < 100.0:
        return 0, real_thb_free

    # Normalize target weights if they don't sum to exactly 100%
    total_target_pct = sum(leg['target_pct'] for leg in basket)
    if total_target_pct <= 0:
        return 0, real_thb_free

    sell_legs = []
    buy_legs = []

    for leg in basket:
        base = leg['base']
        if base == 'THB':
            continue  # Cash slot is balanced implicitly by coin sells & buys

        norm_target_pct = (leg['target_pct'] / total_target_pct) * 100.0
        price = prices[base]
        qty = coin_holdings[base]
        cur_val = qty * price
        cur_pct = (cur_val / total_basket_value) * 100.0

        if abs(cur_pct - norm_target_pct) < threshold:
            continue

        target_val = total_basket_value * (norm_target_pct / 100.0)
        diff_thb = cur_val - target_val

        if diff_thb > 0:  # Overweight -> SELL
            sell_qty = min(diff_thb / price, qty)
            if sell_qty * price >= MIN_ORDER_THB:
                sell_legs.append({
                    'symbol': leg['symbol'],
                    'base': base,
                    'qty': sell_qty,
                    'value_thb': sell_qty * price,
                    'price': price,
                })
        elif diff_thb < 0:  # Underweight -> BUY
            buy_thb = abs(diff_thb)
            if buy_thb >= MIN_ORDER_THB:
                buy_legs.append({
                    'symbol': leg['symbol'],
                    'base': base,
                    'amount_thb': buy_thb,
                    'price': price,
                })

    executed = 0
    available_thb = cash_pool

    # Phase 1: Execute ALL SELL legs FIRST to free THB
    for leg in sell_legs:
        ok = execute_order(
            client,
            strategy,
            'SELL',
            leg['qty'],
            leg['price'],
            label='REBALANCE',
            reset_entry_on_sell=False,
            symbol_override=leg['symbol'],
        )
        if ok:
            executed += 1
            if paper_mode:
                available_thb += leg['value_thb'] * (1.0 - PAPER_FEE_RATE)
            else:
                available_thb += leg['value_thb']
                real_thb_free += leg['value_thb']

    # Phase 2: Execute BUY legs using available + newly freed THB
    for leg in buy_legs:
        spend_thb = min(leg['amount_thb'], available_thb)
        if not paper_mode:
            spend_thb = min(spend_thb, real_thb_free)
        if spend_thb < MIN_ORDER_THB:
            continue
        ok = execute_order(
            client,
            strategy,
            'BUY',
            spend_thb,
            leg['price'],
            label='REBALANCE',
            symbol_override=leg['symbol'],
        )
        if ok:
            executed += 1
            available_thb = max(0.0, available_thb - spend_thb)
            if not paper_mode:
                real_thb_free = max(0.0, real_thb_free - spend_thb)

    return executed, real_thb_free


def execute_smart_rebalance(strategies):
    """
    LOW RISK / LONG TERM: Portfolio Rebalancing with threshold band.
    Supports both Multi-Coin Fund Rebalance (when `rebalance_basket` JSON is non-empty)
    and backward-compatible Single-Coin Rebalance (`symbol` + `target_percent`).
    Groups strategies by user to minimize API calls. Supports live & paper mode.
    """
    strategies_by_user = {}
    for s in strategies:
        strategies_by_user.setdefault(s.user_id, []).append(s)

    for user_id, user_strats in strategies_by_user.items():
        client = get_client(user_id)
        try:
            real_balances = None
            real_thb_free = 0.0
            tickers = None

            if client is not None:
                tickers = client.get_ticker()
                bal_resp = client.get_balances()
                if isinstance(bal_resp, dict) and bal_resp.get('error', 0) == 0 and isinstance(bal_resp.get('result'), dict):
                    real_balances = bal_resp['result']
                    real_thb_free = _safe_float((real_balances.get('THB') or {}).get('available'), 0.0)
            else:
                tickers = BitkubClient('', '').get_ticker()

            actions = []

            for strategy in user_strats:
                if not strategy.is_active:
                    continue
                if is_in_cooldown(strategy):
                    continue

                paper_mode = bool(_get_attr(strategy, 'paper_mode', False))
                if not paper_mode and (client is None or real_balances is None):
                    continue

                # Check for Multi-Coin Fund Rebalance basket first
                basket = parse_rebalance_basket(_get_attr(strategy, 'rebalance_basket', ''))
                if basket:
                    _, real_thb_free = _execute_basket_rebalance(
                        strategy, basket, client, tickers, real_balances, real_thb_free
                    )
                    continue

                # Single-Coin Rebalance (backward compatible)
                budget = _safe_float(strategy.budget, 0.0)
                target_pct = _safe_float(strategy.target_percent, 0.0)
                threshold = _safe_float(strategy.rebalance_threshold, 0.0)
                if budget <= 0 or target_pct <= 0 or target_pct >= 100 or threshold <= 0:
                    continue

                current_price = resolve_current_price(client, strategy.symbol, tickers=tickers)
                if current_price <= 0:
                    continue

                assigned_w = _get_assigned_wallet(strategy)
                if _is_bot_vault(assigned_w):
                    from app.wallets import wallet_holding_qty
                    bot_asset_qty = wallet_holding_qty(assigned_w, strategy.symbol)
                    bot_cash_qty = _safe_float(assigned_w.balance_thb, 0.0)
                else:
                    bot_asset_qty = _safe_float(strategy.current_asset_qty, 0.0)
                    bot_cash_qty = _safe_float(strategy.current_cash_qty, 0.0)
                    if bot_asset_qty <= 0 and bot_cash_qty <= 0:
                        bot_cash_qty = budget
                        strategy.current_cash_qty = bot_cash_qty

                bot_asset_value = bot_asset_qty * current_price
                bot_total_value = bot_cash_qty + bot_asset_value
                if bot_total_value < 100.0:
                    continue

                target_asset_value = bot_total_value * (target_pct / 100.0)
                diff_value_thb = bot_asset_value - target_asset_value

                is_trigger = False
                if (strategy.rebalance_mode or 'percent') == 'amount':
                    if abs(diff_value_thb) > threshold:
                        is_trigger = True
                else:
                    current_percent = (bot_asset_value / bot_total_value) * 100.0
                    if abs(current_percent - target_pct) > threshold:
                        is_trigger = True

                if not is_trigger:
                    continue

                base_asset = extract_base_asset(strategy.symbol)

                if diff_value_thb > 0:  # Overweight -> SELL
                    sell_asset = min(diff_value_thb / current_price, bot_asset_qty)
                    if not paper_mode:
                        real_asset_free = _safe_float((real_balances.get(base_asset) or {}).get('available'), 0.0)
                        sell_asset = min(sell_asset, real_asset_free)
                    if sell_asset * current_price >= MIN_ORDER_THB:
                        actions.append({
                            'type': 'SELL',
                            'strategy': strategy,
                            'client': client,
                            'amount_asset': sell_asset,
                            'amount_thb': sell_asset * current_price,
                            'price': current_price,
                        })
                else:  # Underweight -> BUY
                    buy_thb = min(abs(diff_value_thb), bot_cash_qty)
                    if not paper_mode:
                        buy_thb = min(buy_thb, real_thb_free)
                    if buy_thb >= MIN_ORDER_THB:
                        actions.append({
                            'type': 'BUY',
                            'strategy': strategy,
                            'client': client,
                            'amount_thb': buy_thb,
                            'price': current_price,
                        })
                        if not paper_mode:
                            real_thb_free -= buy_thb

            # Execute SELL actions before BUY actions for single-coin strategies too
            actions.sort(key=lambda a: 0 if a['type'] == 'SELL' else 1)

            for action in actions:
                try:
                    strat = action['strategy']
                    paper_mode = bool(_get_attr(strat, 'paper_mode', False))
                    if action['type'] == 'SELL':
                        ok = execute_order(
                            action['client'],
                            strat,
                            'SELL',
                            action['amount_asset'],
                            action['price'],
                            label='REBALANCE',
                            reset_entry_on_sell=False,
                        )
                        if ok and not paper_mode and not _is_bot_vault(_get_assigned_wallet(strat)):
                            net_sell_thb = action['amount_thb'] * (1.0 - PAPER_FEE_RATE)
                            strat.current_asset_qty = max(0.0, _safe_float(strat.current_asset_qty) - action['amount_asset'])
                            strat.current_cash_qty = _safe_float(strat.current_cash_qty) + net_sell_thb
                            db.session.commit()
                    elif action['type'] == 'BUY':
                        ok = execute_order(
                            action['client'],
                            strat,
                            'BUY',
                            action['amount_thb'],
                            action['price'],
                            label='REBALANCE',
                        )
                        if ok and not paper_mode and not _is_bot_vault(_get_assigned_wallet(strat)):
                            est_asset = (action['amount_thb'] * (1.0 - PAPER_FEE_RATE)) / action['price']
                            strat.current_cash_qty = max(0.0, _safe_float(strat.current_cash_qty) - action['amount_thb'])
                            strat.current_asset_qty = _safe_float(strat.current_asset_qty) + est_asset
                            db.session.commit()
                except Exception as exc:
                    logger.error("Rebalance action error for %s: %s", action['strategy'].symbol, exc)
                    db.session.rollback()

        except Exception as exc:
            logger.error("Error executing rebalance for user %s: %s", user_id, exc)
            try:
                db.session.rollback()
            except Exception:
                pass


def execute_value_avg(strategy_id):
    """
    LOW RISK / LONG TERM: Value Averaging / Fear-Dip Accumulator
    - Compares current price to EMA(50) (configurable via period_1).
    - Below EMA50: scales buy amount up proportionally (up to 2.0x base dca_amount).
    - Between EMA50 and EMA50 * (1 + overheat_pct/100): buys base dca_amount.
    - Above overheat threshold or RSI(14) > 70: pauses buying to avoid buying tops.
    """
    strategy = db.session.get(TradeSettings, strategy_id)
    if not strategy or not strategy.is_active:
        return False

    if is_in_cooldown(strategy):
        return False

    paper_mode = bool(_get_attr(strategy, 'paper_mode', False))
    client = get_client(strategy.user_id)
    if not client and not paper_mode:
        return False
    eval_client = client if client is not None else BitkubClient('', '')

    ema_period = _safe_int(strategy.period_1, 50) or 50
    overheat_pct = _safe_float(strategy.buy_threshold, 10.0)
    if overheat_pct <= 0:
        overheat_pct = 10.0

    closes = get_ohlc_data(eval_client, strategy.symbol, strategy.timeframe or '1D', limit=max(ema_period + 30, 80))
    if len(closes) < ema_period:
        return False

    ema_list = calculate_ema(closes, ema_period)
    if not ema_list:
        return False

    ema_val = ema_list[-1]
    current_price = resolve_current_price(eval_client, strategy.symbol, fallback=closes[-1])
    if current_price <= 0 or ema_val <= 0:
        return False

    thb_avail, asset_avail = _get_position_and_funds(client, strategy, current_price)
    if thb_avail is None:
        return False

    # Optional Take-Profit / SL exit if configured
    if _try_risk_exit(client, strategy, current_price, asset_avail):
        return True

    rsi_list = calculate_rsi(closes, 14)
    current_rsi = rsi_list[-1] if rsi_list else 50.0

    deviation_pct = ((current_price - ema_val) / ema_val) * 100.0

    # Overheated -> pause buying
    if deviation_pct > overheat_pct or current_rsi > 70.0:
        return False

    base_amount = _safe_float(strategy.dca_amount, 500.0)
    if base_amount < MIN_ORDER_THB:
        return False

    if deviation_pct < 0:
        # Deeper below EMA50 -> larger buy, capped at 2.0x
        dip_multiplier = min(2.0, 1.0 + abs(deviation_pct) / 20.0)
        buy_amount = base_amount * dip_multiplier
    else:
        buy_amount = base_amount

    buy_amount = _resolve_buy_amount_thb(strategy, buy_amount, thb_avail)
    buy_amount = min(buy_amount, thb_avail)
    if buy_amount < MIN_ORDER_THB:
        return False

    return execute_order(client, strategy, 'BUY', buy_amount, current_price, label='VALUE_AVG')


# ==============================================================================
# MEDIUM RISK / SWING STRATEGIES
# ==============================================================================

def execute_rsi_strategy(strategy_id):
    """
    MEDIUM RISK / SWING: Enhanced RSI Mean Reversion with EMA trend filter & SL/TP/Trailing.
    Also handles legacy 'RSI_SCALP'.
    """
    strategy = db.session.get(TradeSettings, strategy_id)
    if not strategy or not strategy.is_active:
        return False

    paper_mode = bool(_get_attr(strategy, 'paper_mode', False))
    client = get_client(strategy.user_id)
    if not client and not paper_mode:
        return False
    eval_client = client if client is not None else BitkubClient('', '')

    rsi_period = _safe_int(strategy.period_1, 14) or 14
    trend_period = _safe_int(strategy.period_2, 50) or 50
    closes = get_ohlc_data(eval_client, strategy.symbol, strategy.timeframe or '60', limit=max(trend_period + 30, 100))
    if len(closes) < rsi_period + 2:
        return False

    current_price = resolve_current_price(eval_client, strategy.symbol, fallback=closes[-1])
    if current_price <= 0:
        return False

    thb_avail, asset_avail = _get_position_and_funds(client, strategy, current_price)
    if thb_avail is None:
        return False

    # Always check risk exits first (bypass cooldown for safety)
    if _try_risk_exit(client, strategy, current_price, asset_avail):
        return True

    if is_in_cooldown(strategy):
        return False

    rsi_list = calculate_rsi(closes, rsi_period)
    if len(rsi_list) < 2:
        return False

    current_rsi = rsi_list[-1]
    prev_rsi = rsi_list[-2]
    buy_threshold = _safe_float(strategy.buy_threshold, 30.0) or 30.0
    sell_threshold = _safe_float(strategy.sell_threshold, 70.0) or 70.0
    trade_amount = _safe_float(strategy.dca_amount, 500.0) or 500.0

    # Trend filter: allow buy if above 92% of trend EMA OR RSI is bouncing upward
    trend_ok = True
    if len(closes) >= trend_period:
        ema_trend = calculate_ema(closes, trend_period)
        if ema_trend and current_price < ema_trend[-1] * 0.92 and current_rsi <= prev_rsi:
            trend_ok = False

    if current_rsi < buy_threshold and trend_ok:
        buy_amt = _resolve_buy_amount_thb(strategy, trade_amount, thb_avail)
        if thb_avail >= buy_amt and buy_amt >= MIN_ORDER_THB:
            return execute_order(client, strategy, 'BUY', buy_amt, current_price, label='RSI')

    elif current_rsi > sell_threshold:
        if _is_bot_vault(_get_assigned_wallet(strategy)):
            sell_amt_asset = asset_avail
        else:
            sell_amt_asset = min(trade_amount / current_price, asset_avail)
        if sell_amt_asset * current_price >= MIN_ORDER_THB:
            return execute_order(client, strategy, 'SELL', sell_amt_asset, current_price, label='RSI')

    return False


# Backward-compatible alias
execute_rsi_scalp = execute_rsi_strategy


def execute_trend_ema(strategy_id):
    """
    MEDIUM RISK / SWING: EMA 20/50 Crossover + Trailing Take-Profit & Stop-Loss.
    Also handles legacy 'EMA_CROSS'.
    """
    strategy = db.session.get(TradeSettings, strategy_id)
    if not strategy or not strategy.is_active:
        return False

    paper_mode = bool(_get_attr(strategy, 'paper_mode', False))
    client = get_client(strategy.user_id)
    if not client and not paper_mode:
        return False
    eval_client = client if client is not None else BitkubClient('', '')

    p_fast = _safe_int(strategy.period_1, 20) or 20
    p_slow = _safe_int(strategy.period_2, 50) or 50
    if p_fast >= p_slow:
        p_fast, p_slow = 20, 50

    closes = get_ohlc_data(eval_client, strategy.symbol, strategy.timeframe or '240', limit=max(p_slow + 30, 80))
    if len(closes) < p_slow + 2:
        return False

    current_price = resolve_current_price(eval_client, strategy.symbol, fallback=closes[-1])
    if current_price <= 0:
        return False

    thb_avail, asset_avail = _get_position_and_funds(client, strategy, current_price)
    if thb_avail is None:
        return False

    if _try_risk_exit(client, strategy, current_price, asset_avail):
        return True

    if is_in_cooldown(strategy):
        return False

    ema_fast = calculate_ema(closes, p_fast)
    ema_slow = calculate_ema(closes, p_slow)
    if not ema_fast or not ema_slow:
        return False

    min_len = min(len(ema_fast), len(ema_slow))
    if min_len < 2:
        return False

    f = ema_fast[-min_len:]
    s = ema_slow[-min_len:]

    buy_signal = (f[-2] <= s[-2]) and (f[-1] > s[-1])
    sell_signal = (f[-2] >= s[-2]) and (f[-1] < s[-1])
    is_bull_trend = f[-1] > s[-1]
    sizing = str(_get_attr(strategy, 'sizing_mode', 'FIXED') or 'FIXED').upper()
    deploy_topup = bool(_get_attr(strategy, 'deploy_topup_in_trend', True))

    trade_amount = _resolve_buy_amount_thb(strategy, _safe_float(strategy.dca_amount, 1000.0) or 1000.0, thb_avail)

    if (buy_signal or (sizing == 'FULL_WALLET' and deploy_topup and is_bull_trend)) and thb_avail >= trade_amount and trade_amount >= MIN_ORDER_THB:
        return execute_order(client, strategy, 'BUY', trade_amount, current_price, label='TREND_EMA')

    if sell_signal and asset_avail * current_price >= MIN_ORDER_THB:
        return execute_order(client, strategy, 'SELL', asset_avail, current_price, label='TREND_EMA')

    return False


# Backward-compatible alias
execute_ema_cross = execute_trend_ema


def execute_grid(strategy_id):
    """
    MEDIUM RISK / SWING: Automated Grid Trading between grid_lower and grid_upper across grid_levels.
    - Tracks anchor price in last_entry_price (initialized to current_price on first tick).
    - Buys 1 grid slice whenever price drops >= 1 grid step within [grid_lower, grid_upper].
    - Sells 1 grid slice whenever price rises >= 1 grid step above anchor price.
    - Stop-Loss protects against breakdown below grid_lower.
    """
    strategy = db.session.get(TradeSettings, strategy_id)
    if not strategy or not strategy.is_active:
        return False

    grid_lower = _safe_float(_get_attr(strategy, 'grid_lower', 0.0), 0.0)
    grid_upper = _safe_float(_get_attr(strategy, 'grid_upper', 0.0), 0.0)
    grid_levels = _safe_int(_get_attr(strategy, 'grid_levels', 5), 5)

    if grid_lower <= 0 or grid_upper <= grid_lower or grid_levels < 2:
        return False

    paper_mode = bool(_get_attr(strategy, 'paper_mode', False))
    client = get_client(strategy.user_id)
    if not client and not paper_mode:
        return False
    eval_client = client if client is not None else BitkubClient('', '')

    current_price = resolve_current_price(eval_client, strategy.symbol)
    if current_price <= 0:
        return False

    thb_avail, asset_avail = _get_position_and_funds(client, strategy, current_price)
    if thb_avail is None:
        return False

    # Emergency Stop-Loss below grid_lower
    stop_loss_pct = _safe_float(_get_attr(strategy, 'stop_loss_pct', 0.0), 0.0)
    if stop_loss_pct > 0 and current_price <= grid_lower * (1.0 - stop_loss_pct / 100.0):
        if asset_avail * current_price >= MIN_ORDER_THB:
            return execute_order(client, strategy, 'SELL', asset_avail, current_price, label='GRID-SL')
        return False

    if is_in_cooldown(strategy):
        return False

    # Price outside grid bounds -> hold
    if current_price < grid_lower or current_price > grid_upper:
        return False

    grid_step = (grid_upper - grid_lower) / float(grid_levels)
    if grid_step <= 0:
        return False

    slice_thb = _safe_float(strategy.dca_amount, 0.0)
    if slice_thb < MIN_ORDER_THB:
        budget = _safe_float(strategy.budget, 0.0)
        if budget > 0:
            slice_thb = budget / float(grid_levels)
    if slice_thb < MIN_ORDER_THB:
        return False

    anchor_price = _safe_float(_get_attr(strategy, 'last_entry_price', 0.0), 0.0)
    if anchor_price <= 0:
        # First tick: establish grid anchor & buy initial position if cash available
        _set_attr_if_exists(strategy, 'last_entry_price', current_price)
        if thb_avail >= slice_thb:
            return execute_order(client, strategy, 'BUY', slice_thb, current_price, label='GRID')
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
        return False

    # Price dropped by >= 1 grid step -> BUY
    if current_price <= anchor_price - grid_step:
        if thb_avail >= slice_thb:
            ok = execute_order(client, strategy, 'BUY', slice_thb, current_price, label='GRID')
            if ok:
                _set_attr_if_exists(strategy, 'last_entry_price', current_price)
                try:
                    db.session.commit()
                except Exception:
                    db.session.rollback()
            return ok

    # Price rose by >= 1 grid step -> SELL
    elif current_price >= anchor_price + grid_step:
        sell_asset = min(slice_thb / current_price, asset_avail)
        if sell_asset * current_price >= MIN_ORDER_THB:
            ok = execute_order(
                client,
                strategy,
                'SELL',
                sell_asset,
                current_price,
                label='GRID',
                reset_entry_on_sell=False,
            )
            if ok:
                _set_attr_if_exists(strategy, 'last_entry_price', current_price)
                try:
                    db.session.commit()
                except Exception:
                    db.session.rollback()
            return ok

    return False


# ==============================================================================
# HIGH RISK / SHORT TERM STRATEGIES
# ==============================================================================

def execute_breakout(strategy_id):
    """
    HIGH RISK / SHORT TERM: Bollinger Band / Volatility Breakout Scalping.
    - Buys when price breaks above upper Bollinger Band (prev <= upper, curr > upper).
    - Sells when price breaks below middle band OR strict SL/TP/Trailing Stop triggers.
    Also handles legacy 'BB'.
    """
    strategy = db.session.get(TradeSettings, strategy_id)
    if not strategy or not strategy.is_active:
        return False

    paper_mode = bool(_get_attr(strategy, 'paper_mode', False))
    client = get_client(strategy.user_id)
    if not client and not paper_mode:
        return False
    eval_client = client if client is not None else BitkubClient('', '')

    bb_period = _safe_int(strategy.period_1, 20) or 20
    num_std = _safe_float(strategy.buy_threshold, 2.0)
    if num_std <= 0:
        num_std = 2.0

    closes = get_ohlc_data(eval_client, strategy.symbol, strategy.timeframe or '15', limit=max(bb_period + 30, 60))
    if len(closes) < bb_period + 2:
        return False

    current_price = resolve_current_price(eval_client, strategy.symbol, fallback=closes[-1])
    if current_price <= 0:
        return False

    thb_avail, asset_avail = _get_position_and_funds(client, strategy, current_price)
    if thb_avail is None:
        return False

    # Enforce strict SL/TP/Trailing Stop first
    if _try_risk_exit(client, strategy, current_price, asset_avail):
        return True

    if is_in_cooldown(strategy):
        return False

    upper, middle, lower = calculate_bollinger_bands(closes, period=bb_period, num_std=num_std)
    if not upper or len(upper) < 2:
        return False

    prev_close = closes[-2]
    curr_close = closes[-1]
    prev_upper = upper[-2]
    curr_upper = upper[-1]
    curr_mid = middle[-1]

    trade_amount = _resolve_buy_amount_thb(strategy, _safe_float(strategy.dca_amount, 1000.0) or 1000.0, thb_avail)

    # Bullish volatility breakout above upper band
    if prev_close <= prev_upper and curr_close > curr_upper:
        if thb_avail >= trade_amount and trade_amount >= MIN_ORDER_THB:
            return execute_order(client, strategy, 'BUY', trade_amount, current_price, label='BREAKOUT')

    # Mean-reversion breakdown below middle band when holding position
    if curr_close < curr_mid and asset_avail * current_price >= MIN_ORDER_THB:
        return execute_order(client, strategy, 'SELL', asset_avail, current_price, label='BREAKOUT')

    return False


def execute_momentum(strategy_id):
    """
    HIGH RISK / SHORT TERM: Fast RSI + EMA Momentum Scalping with Trailing Stop.
    - Buys when fast EMA(9) > slow EMA(21) and fast RSI(7) rises into bullish zone (55..75).
    - Sells when fast EMA < slow EMA, RSI > 80 (climax), or SL/TP/Trailing Stop triggers.
    """
    strategy = db.session.get(TradeSettings, strategy_id)
    if not strategy or not strategy.is_active:
        return False

    paper_mode = bool(_get_attr(strategy, 'paper_mode', False))
    client = get_client(strategy.user_id)
    if not client and not paper_mode:
        return False
    eval_client = client if client is not None else BitkubClient('', '')

    p_fast = _safe_int(strategy.period_1, 9) or 9
    p_slow = _safe_int(strategy.period_2, 21) or 21
    p_rsi = _safe_int(strategy.period_3, 7) or 7
    if p_fast >= p_slow:
        p_fast, p_slow = 9, 21

    closes = get_ohlc_data(eval_client, strategy.symbol, strategy.timeframe or '15', limit=max(p_slow + 30, 60))
    if len(closes) < p_slow + 2:
        return False

    current_price = resolve_current_price(eval_client, strategy.symbol, fallback=closes[-1])
    if current_price <= 0:
        return False

    thb_avail, asset_avail = _get_position_and_funds(client, strategy, current_price)
    if thb_avail is None:
        return False

    if _try_risk_exit(client, strategy, current_price, asset_avail):
        return True

    if is_in_cooldown(strategy):
        return False

    ema_fast = calculate_ema(closes, p_fast)
    ema_slow = calculate_ema(closes, p_slow)
    rsi_list = calculate_rsi(closes, p_rsi)
    if not ema_fast or not ema_slow or len(rsi_list) < 2:
        return False

    curr_fast = ema_fast[-1]
    curr_slow = ema_slow[-1]
    curr_rsi = rsi_list[-1]
    prev_rsi = rsi_list[-2]

    trade_amount = _resolve_buy_amount_thb(strategy, _safe_float(strategy.dca_amount, 1000.0) or 1000.0, thb_avail)

    # Momentum entry: uptrend + rising RSI in sweet spot
    if curr_fast > curr_slow and 55.0 <= curr_rsi <= 75.0 and curr_rsi > prev_rsi:
        if thb_avail >= trade_amount and trade_amount >= MIN_ORDER_THB:
            return execute_order(client, strategy, 'BUY', trade_amount, current_price, label='MOMENTUM')

    # Momentum exit: trend flip or overbought climax
    if (curr_fast < curr_slow or curr_rsi > 80.0) and asset_avail * current_price >= MIN_ORDER_THB:
        return execute_order(client, strategy, 'SELL', asset_avail, current_price, label='MOMENTUM')

    return False


# ==============================================================================
# LEGACY BACKWARD-COMPATIBLE STRATEGIES
# ==============================================================================

def execute_cdc_action_zone(strategy_id):
    """Legacy CDC Action Zone (EMA 12/26 crossover on confirmed candles) with SL/TP/Paper support."""
    strategy = db.session.get(TradeSettings, strategy_id)
    if not strategy or not strategy.is_active:
        return False

    paper_mode = bool(_get_attr(strategy, 'paper_mode', False))
    client = get_client(strategy.user_id)
    if not client and not paper_mode:
        return False
    eval_client = client if client is not None else BitkubClient('', '')

    closes = get_ohlc_data(eval_client, strategy.symbol, strategy.timeframe or '1D', limit=60)
    if len(closes) < 30:
        return False

    confirmed_closes = closes[:-1]
    current_price = resolve_current_price(eval_client, strategy.symbol, fallback=closes[-1])
    if current_price <= 0:
        return False

    thb_avail, asset_avail = _get_position_and_funds(client, strategy, current_price)
    if thb_avail is None:
        return False

    if _try_risk_exit(client, strategy, current_price, asset_avail):
        return True

    if is_in_cooldown(strategy):
        return False

    ema12_list = calculate_ema(confirmed_closes, 12)
    ema26_list = calculate_ema(confirmed_closes, 26)
    if not ema12_list or not ema26_list or len(ema12_list) < 2 or len(ema26_list) < 2:
        return False

    buy_signal = (ema12_list[-2] <= ema26_list[-2]) and (ema12_list[-1] > ema26_list[-1])
    sell_signal = (ema12_list[-2] >= ema26_list[-2]) and (ema12_list[-1] < ema26_list[-1])
    in_green_zone = ema12_list[-1] > ema26_list[-1]
    in_red_zone = ema12_list[-1] < ema26_list[-1]
    sizing = str(_get_attr(strategy, 'sizing_mode', 'FIXED') or 'FIXED').upper()
    deploy_topup = bool(_get_attr(strategy, 'deploy_topup_in_trend', True))

    if buy_signal or (sizing == 'FULL_WALLET' and deploy_topup and in_green_zone and thb_avail >= MIN_ORDER_THB):
        if sizing == 'FULL_WALLET':
            buy_amount = _resolve_buy_amount_thb(strategy, thb_avail, thb_avail)
        else:
            buy_amount = thb_avail
            if strategy.dca_amount and strategy.dca_amount > 0:
                buy_amount = min(thb_avail, _safe_float(strategy.dca_amount, thb_avail))
        if buy_amount >= MIN_ORDER_THB:
            return execute_order(client, strategy, 'BUY', buy_amount, current_price, label='CDC-Zone')

    elif sell_signal or (sizing == 'FULL_WALLET' and in_red_zone and asset_avail * current_price >= MIN_ORDER_THB):
        if asset_avail * current_price >= MIN_ORDER_THB:
            return execute_order(client, strategy, 'SELL', asset_avail, current_price, label='CDC-Zone')

    return False


def execute_macd_trend(strategy_id):
    """Legacy MACD Trend (12/26/9 crossover) with SL/TP/Cooldown/Paper support."""
    strategy = db.session.get(TradeSettings, strategy_id)
    if not strategy or not strategy.is_active:
        return False

    paper_mode = bool(_get_attr(strategy, 'paper_mode', False))
    client = get_client(strategy.user_id)
    if not client and not paper_mode:
        return False
    eval_client = client if client is not None else BitkubClient('', '')

    fast = _safe_int(strategy.period_1, 12) or 12
    slow = _safe_int(strategy.period_2, 26) or 26
    sig = _safe_int(strategy.period_3, 9) or 9
    if fast <= 0 or slow <= 0 or fast >= slow:
        fast, slow = 12, 26
    if sig <= 0:
        sig = 9

    closes = get_ohlc_data(eval_client, strategy.symbol, strategy.timeframe or '240', limit=max(slow + sig + 20, 60))
    if len(closes) < slow + sig + 2:
        return False

    current_price = resolve_current_price(eval_client, strategy.symbol, fallback=closes[-1])
    if current_price <= 0:
        return False

    thb_avail, asset_avail = _get_position_and_funds(client, strategy, current_price)
    if thb_avail is None:
        return False

    if _try_risk_exit(client, strategy, current_price, asset_avail):
        return True

    if is_in_cooldown(strategy):
        return False

    macd, signal = calculate_macd(closes, fast, slow, sig)
    if not macd or not signal or len(macd) < 2 or len(signal) < 2:
        return False

    buy_signal = (macd[-2] < signal[-2]) and (macd[-1] > signal[-1])
    sell_signal = (macd[-2] > signal[-2]) and (macd[-1] < signal[-1])
    trade_amount = _resolve_buy_amount_thb(strategy, _safe_float(strategy.dca_amount, 1000.0) or 1000.0, thb_avail)

    if buy_signal and thb_avail >= trade_amount and trade_amount >= MIN_ORDER_THB:
        return execute_order(client, strategy, 'BUY', trade_amount, current_price, label='MACD')

    if sell_signal and asset_avail * current_price >= MIN_ORDER_THB:
        return execute_order(client, strategy, 'SELL', asset_avail, current_price, label='MACD')

    return False


# ==============================================================================
# GROQ LLM AI STRATEGY & LIVE ANALYSIS
# ==============================================================================

def run_live_ai_analysis(
    symbol,
    risk_level='MEDIUM',
    model='openai/gpt-oss-120b',
    client=None,
    timeframe='60',
    position_qty=0.0,
    last_entry_price=0.0,
    api_key=None,
):
    """
    Fetch live Bitkub ticker + OHLC + technical indicators and run Groq LLM analysis.
    Used by both `execute_llm_ai_strategy` and `/api/ai-analyze`.
    """
    from app.llm_trader import analyze_market_with_groq

    order_sym = to_order_symbol(symbol)
    pub_client = client if client is not None else BitkubClient('', '')

    ticker_entry = None
    try:
        ticker_entry = pub_client.get_ticker(order_sym)
    except Exception:
        ticker_entry = None

    closes = get_ohlc_data(pub_client, order_sym, timeframe or '60', limit=80)
    fallback_price = closes[-1] if closes else 0.0
    t_dict = ticker_entry if isinstance(ticker_entry, dict) else {}
    price = _safe_float(t_dict.get('last'), 0.0) or fallback_price
    pct_change_24h = _safe_float(t_dict.get('percentChange'), 0.0)

    rsi_list = calculate_rsi(closes, 14) if closes else []
    ema20_list = calculate_ema(closes, 20) if closes else None
    ema50_list = calculate_ema(closes, 50) if closes else None
    bb_u, bb_m, bb_l = calculate_bollinger_bands(closes, 20, 2.0) if closes else (None, None, None)

    snapshot = {
        'symbol': order_sym,
        'price': round(price, 4),
        'pct_change_24h': round(pct_change_24h, 2),
        'rsi_14': round(rsi_list[-1], 2) if rsi_list else None,
        'ema_20': round(ema20_list[-1], 4) if ema20_list else None,
        'ema_50': round(ema50_list[-1], 4) if ema50_list else None,
        'bb_upper': round(bb_u[-1], 4) if bb_u else None,
        'bb_mid': round(bb_m[-1], 4) if bb_m else None,
        'bb_lower': round(bb_l[-1], 4) if bb_l else None,
        'recent_closes': [round(c, 4) for c in closes[-12:]],
        'position_qty': _safe_float(position_qty, 0.0),
        'last_entry_price': _safe_float(last_entry_price, 0.0),
    }

    decision = analyze_market_with_groq(
        order_sym,
        snapshot,
        risk_level=risk_level,
        model=model,
        api_key=api_key,
    )
    decision['symbol'] = order_sym
    decision['snapshot'] = snapshot
    return decision


def execute_llm_ai_strategy(strategy_id):
    """
    GROQ AI STRATEGY: Fetches OHLC + indicators + live ticker, calls Groq LLM,
    saves `strategy.last_ai_reason`, and executes BUY/SELL only when
    confidence >= strategy.ai_confidence_min (default 70%), respecting SL/TP/Trailing/Cooldown/Paper.
    """
    strategy = db.session.get(TradeSettings, strategy_id)
    if not strategy or not strategy.is_active:
        return False

    paper_mode = bool(_get_attr(strategy, 'paper_mode', False))
    client = get_client(strategy.user_id)
    if not client and not paper_mode:
        return False

    eval_client = client if client is not None else BitkubClient('', '')
    current_price = resolve_current_price(eval_client, strategy.symbol)
    if current_price <= 0:
        return False

    thb_avail, asset_avail = _get_position_and_funds(client, strategy, current_price)
    if thb_avail is None:
        return False

    # Always check risk exits first (SL / TP / Trailing Stop)
    if _try_risk_exit(client, strategy, current_price, asset_avail):
        return True

    if is_in_cooldown(strategy):
        return False

    ai_min_conf = _safe_float(_get_attr(strategy, 'ai_confidence_min', 70.0), 70.0)
    ai_model = str(_get_attr(strategy, 'ai_model', 'openai/gpt-oss-120b') or 'openai/gpt-oss-120b')
    risk_level = str(_get_attr(strategy, 'risk_level', 'MEDIUM') or 'MEDIUM')

    decision = run_live_ai_analysis(
        strategy.symbol,
        risk_level=risk_level,
        model=ai_model,
        client=eval_client,
        timeframe=strategy.timeframe or '60',
        position_qty=asset_avail,
        last_entry_price=_safe_float(_get_attr(strategy, 'last_entry_price', 0.0), 0.0),
    )

    action = str(decision.get('action') or 'HOLD').upper()
    confidence = _safe_float(decision.get('confidence'), 0.0)
    reason_text = f"[{action} {confidence:.0f}%] {decision.get('reason_th') or decision.get('reason_en', '')}"
    _set_attr_if_exists(strategy, 'last_ai_reason', reason_text[:500])

    if not decision.get('ok') or confidence < ai_min_conf or action == 'HOLD':
        # Update last_run so cooldown prevents burning Groq quota every minute on HOLD
        strategy.last_run = datetime.utcnow()
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
        return False

    base_amount = _resolve_buy_amount_thb(strategy, _safe_float(strategy.dca_amount, 1000.0) or 1000.0, thb_avail)
    alloc_pct = max(0.0, min(100.0, _safe_float(decision.get('allocation_pct'), 100.0)))
    trade_thb = max(MIN_ORDER_THB, base_amount * (alloc_pct / 100.0))

    if action == 'BUY':
        spend_thb = min(trade_thb, thb_avail)
        if spend_thb >= MIN_ORDER_THB:
            return execute_order(
                client,
                strategy,
                'BUY',
                spend_thb,
                current_price,
                label='LLM_AI',
                ai_reason=reason_text,
            )
    elif action == 'SELL':
        sell_qty = min(trade_thb / current_price, asset_avail) if asset_avail > 0 else 0.0
        if sell_qty * current_price >= MIN_ORDER_THB:
            return execute_order(
                client,
                strategy,
                'SELL',
                sell_qty,
                current_price,
                label='LLM_AI',
                ai_reason=reason_text,
            )

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
    return False


# ==============================================================================
# PER-BOT PNL ANALYTICS & MARKET OPPORTUNITY RADAR
# ==============================================================================

def calculate_bot_pnl_summary(user_id, tickers=None):
    """
    Compute per-bot PnL, win rate, and aggregate portfolio bot totals for a user.
    Returns:
      {
        'per_bot': {strategy_id: {trades_count, buy_count, sell_count, invested_thb, returned_thb,
                                  holding_qty, holding_value_thb, pnl_thb, pnl_pct, win_rate, mode}},
        'totals': {total_invested_thb, total_value_thb, total_pnl_thb, total_pnl_pct,
                   active_bots, profitable_bots, best_bot_name, best_bot_pnl_thb}
      }
    """
    strategies = TradeSettings.query.filter_by(user_id=user_id).all()
    trades = TradeHistory.query.filter_by(user_id=user_id).order_by(TradeHistory.timestamp.asc(), TradeHistory.id.asc()).all()

    if tickers is None and strategies:
        try:
            tickers = BitkubClient('', '').get_ticker()
        except Exception:
            tickers = {}

    # Optional vault creation timestamps so legacy sid=None trades never pollute newer dedicated bots
    vault_created_by_sid = {}
    try:
        from app.models import WalletAccount
        for w in WalletAccount.query.filter_by(user_id=user_id, wallet_type='BOT_VAULT').all():
            if getattr(w, 'strategy_id', None) and getattr(w, 'created_at', None):
                vault_created_by_sid[w.strategy_id] = w.created_at
    except Exception:
        pass

    # Bucket trades by strategy_id
    trades_by_bot = {s.id: [] for s in strategies}
    strategy_by_id = {s.id: s for s in strategies}
    earliest_explicit_ts = {}
    for t in trades:
        sid = getattr(t, 'strategy_id', None)
        if sid in trades_by_bot:
            trades_by_bot[sid].append(t)
            ts = getattr(t, 'timestamp', None)
            if ts is not None and (sid not in earliest_explicit_ts or ts < earliest_explicit_ts[sid]):
                earliest_explicit_ts[sid] = ts

    # Fallback index for legacy trades lacking strategy_id (only when unambiguous, mode-matched, and chronologically plausible)
    unique_by_sym_type_mode = {}
    counts_by_sym_type_mode = {}
    for s in strategies:
        is_p = bool(_get_attr(s, 'paper_mode', False))
        key = (to_order_symbol(s.symbol), str(s.strategy_type or '').upper(), is_p)
        counts_by_sym_type_mode[key] = counts_by_sym_type_mode.get(key, 0) + 1
        unique_by_sym_type_mode[key] = s.id

    for t in trades:
        sid = getattr(t, 'strategy_id', None)
        if sid is None:
            raw_lbl_full = str(getattr(t, 'strategy_label', '') or '').strip()
            t_is_paper = bool(getattr(t, 'is_paper', False)) or raw_lbl_full.upper().startswith('[PAPER]')
            raw_lbl = raw_lbl_full.replace('[PAPER]', '').replace('[paper]', '').strip().upper()
            key = (to_order_symbol(t.symbol), raw_lbl, t_is_paper)
            if counts_by_sym_type_mode.get(key) == 1:
                cand_sid = unique_by_sym_type_mode[key]
                t_ts = getattr(t, 'timestamp', None)
                # Reject ancient orphan trades recorded long before the bot's vault or first explicit trade
                vault_ts = vault_created_by_sid.get(cand_sid)
                if vault_ts is not None and t_ts is not None and t_ts < (vault_ts - timedelta(minutes=10)):
                    continue
                first_ts = earliest_explicit_ts.get(cand_sid)
                if first_ts is not None and t_ts is not None and t_ts < (first_ts - timedelta(hours=24)):
                    continue
                cand_s = strategy_by_id.get(cand_sid)
                if cand_s is not None and bool(_get_attr(cand_s, 'paper_mode', False)) != t_is_paper:
                    continue
                trades_by_bot[cand_sid].append(t)

    per_bot = {}
    total_invested = 0.0
    total_value = 0.0
    active_bots = 0
    profitable_bots = 0
    best_bot_name = None
    best_bot_pnl = None

    for s in strategies:
        if s.is_active:
            active_bots += 1

        bot_trades = sorted(
            trades_by_bot.get(s.id, []),
            key=lambda x: (getattr(x, 'timestamp', None) or datetime.min, getattr(x, 'id', 0) or 0),
        )
        buy_count = 0
        sell_count = 0
        invested_thb = 0.0
        returned_thb = 0.0
        # Running per-symbol position (qty net of unapplied buy fee, cost basis) for accurate PnL & win rate
        pos_qty = {}
        pos_basis = {}
        winning_sells = 0

        for t in bot_trades:
            sym_key = to_order_symbol(t.symbol)
            side_u = str(t.side or '').upper()
            qty = max(0.0, _safe_float(t.amount, 0.0))
            cost = max(0.0, _safe_float(t.cost, 0.0))
            price = max(0.0, _safe_float(t.price, 0.0))
            fee = max(0.0, _safe_float(getattr(t, 'fee_thb', None), 0.0) or _safe_float(getattr(t, 'fee', 0.0), 0.0))
            raw_lbl = str(getattr(t, 'strategy_label', '') or '').strip().upper()
            t_is_paper = bool(getattr(t, 'is_paper', False)) or raw_lbl.startswith('[PAPER]')

            if side_u == 'BUY':
                buy_count += 1
                invested_thb += cost
                eff_qty = qty
                # Legacy live BUYs sometimes stored gross qty (cost / price) before subtracting 0.25% coin fee.
                # Paper trades and net-recorded fills already subtracted the fee from qty — do NOT double-count!
                if (not t_is_paper) and fee > 0 and price > 0 and qty > 0:
                    if abs(qty * price - cost) <= max(0.05, cost * 0.0005):
                        eff_qty = max(0.0, cost - fee) / price
                pos_qty[sym_key] = pos_qty.get(sym_key, 0.0) + eff_qty
                pos_basis[sym_key] = pos_basis.get(sym_key, 0.0) + cost
            elif side_u == 'SELL':
                sell_count += 1
                gross_sell = qty * price if (qty > 0 and price > 0) else cost
                net_proceeds = cost
                # If a live SELL stored gross proceeds (not yet minus fee), subtract the fee once.
                if (not t_is_paper) and fee > 0 and gross_sell > 0:
                    if abs(cost - gross_sell) <= max(0.05, gross_sell * 0.0005):
                        net_proceeds = max(0.0, cost - fee)
                returned_thb += net_proceeds

                held_before = pos_qty.get(sym_key, 0.0)
                basis_before = pos_basis.get(sym_key, 0.0)
                if held_before > 1e-12 and qty > 0:
                    sold_qty = min(qty, held_before)
                    avg_cost_per_unit = basis_before / held_before
                    sold_basis = avg_cost_per_unit * sold_qty
                    if net_proceeds > sold_basis + 1e-6:
                        winning_sells += 1
                    prop = min(1.0, sold_qty / held_before)
                    pos_qty[sym_key] = max(0.0, held_before - sold_qty)
                    pos_basis[sym_key] = max(0.0, basis_before * (1.0 - prop))
                elif price > 0 and net_proceeds > 0:
                    # Orphan sell without prior buy cannot determine cost basis reliably
                    pass

        holding_qty_total = 0.0
        holding_value_thb = 0.0
        for sym_key, rem_qty in pos_qty.items():
            if rem_qty > 1e-12:
                holding_qty_total += rem_qty
                avg_fallback = (pos_basis.get(sym_key, 0.0) / rem_qty) if rem_qty > 1e-12 else 0.0
                cur_p = resolve_current_price(None, sym_key, tickers=tickers, fallback=avg_fallback)
                holding_value_thb += rem_qty * cur_p

        bot_val = returned_thb + holding_value_thb
        pnl_thb = bot_val - invested_thb
        pnl_pct = (pnl_thb / invested_thb) * 100.0 if invested_thb > 0 else 0.0
        win_rate = (winning_sells / sell_count) * 100.0 if sell_count > 0 else 0.0

        per_bot[s.id] = {
            'trades_count': buy_count + sell_count,
            'buy_count': buy_count,
            'sell_count': sell_count,
            'invested_thb': round(invested_thb, 2),
            'returned_thb': round(returned_thb, 2),
            'holding_qty': round(holding_qty_total, 8),
            'holding_value_thb': round(holding_value_thb, 2),
            'pnl_thb': round(pnl_thb, 2),
            'pnl_pct': round(pnl_pct, 2),
            'win_rate': round(win_rate, 1),
            'mode': 'SIM' if bool(_get_attr(s, 'paper_mode', False)) else 'LIVE',
        }

        total_invested += invested_thb
        total_value += bot_val
        if pnl_thb > 0:
            profitable_bots += 1
        if (buy_count + sell_count) > 0 and (best_bot_pnl is None or pnl_thb > best_bot_pnl):
            best_bot_pnl = pnl_thb
            best_bot_name = f'{s.strategy_type} ({s.symbol})'

    total_pnl = total_value - total_invested
    total_pnl_pct = (total_pnl / total_invested) * 100.0 if total_invested > 0 else 0.0

    return {
        'per_bot': per_bot,
        'totals': {
            'total_invested_thb': round(total_invested, 2),
            'total_value_thb': round(total_value, 2),
            'total_pnl_thb': round(total_pnl, 2),
            'total_pnl_pct': round(total_pnl_pct, 2),
            'active_bots': active_bots,
            'profitable_bots': profitable_bots,
            'best_bot_name': best_bot_name or '-',
            'best_bot_pnl_thb': round(best_bot_pnl, 2) if best_bot_pnl is not None else 0.0,
        },
    }


def get_market_opportunities(tickers, limit=6):
    """
    Scan Bitkub live tickers and surface Top Gainers and Dip Watch opportunities.
    Returns {'top_gainers': [...], 'dip_watch': [...]} where each item has:
      {symbol, base, price, pct_change, volume_thb}.
    """
    if not isinstance(tickers, dict) or 'error' in tickers:
        return {'top_gainers': [], 'dip_watch': []}

    stable_bases = {'USDT', 'USDC', 'DAI', 'TUSD', 'BUSD', 'FDUSD'}
    rows = []

    for key, entry in tickers.items():
        if not isinstance(entry, dict):
            continue
        k_up = str(key).upper()
        if not k_up.startswith('THB_'):
            continue
        base = k_up.split('_', 1)[1]
        if not base or base in stable_bases:
            continue
        price = _safe_float(entry.get('last'), 0.0)
        pct = _safe_float(entry.get('percentChange'), 0.0)
        vol = _safe_float(entry.get('quoteVolume'), 0.0)
        if price <= 0:
            continue
        rows.append({
            'symbol': f'{base}_THB',
            'base': base,
            'price': price,
            'pct_change': round(pct, 2),
            'volume_thb': round(vol, 2),
        })

    # Prefer liquid pairs when available
    liquid = [r for r in rows if r['volume_thb'] > 0] or rows
    cap = max(1, int(limit or 6))

    top_gainers = sorted(
        [r for r in liquid if r['pct_change'] > 0],
        key=lambda x: x['pct_change'],
        reverse=True,
    )[:cap]

    dip_watch = sorted(
        [r for r in liquid if r['pct_change'] < 0],
        key=lambda x: x['pct_change'],
    )[:cap]

    return {
        'top_gainers': top_gainers,
        'dip_watch': dip_watch,
    }


# ==============================================================================
# UNIFIED DISPATCHER
# ==============================================================================

STRATEGY_DISPATCH = {
    'DCA': execute_dca,
    'VALUE_AVG': execute_value_avg,
    'RSI': execute_rsi_strategy,
    'RSI_SCALP': execute_rsi_strategy,
    'TREND_EMA': execute_trend_ema,
    'EMA_CROSS': execute_trend_ema,
    'GRID': execute_grid,
    'BREAKOUT': execute_breakout,
    'BB': execute_breakout,
    'MOMENTUM': execute_momentum,
    'LLM_AI': execute_llm_ai_strategy,
    'CUSTOM': execute_custom_rules,
    'CDC_ACTION_ZONE': execute_cdc_action_zone,
    'MACD_TREND': execute_macd_trend,
    'MACD': execute_macd_trend,
}


def dispatch_strategy(strategy):
    """Execute a single non-rebalance strategy with full canonical/legacy alias support."""
    stype = str(getattr(strategy, 'strategy_type', '') or '').strip().upper()
    if stype == 'DCA':
        has_pending_so = (
            _safe_int(_get_attr(strategy, 'safety_order_count', 0), 0) > 0
            and _safe_float(_get_attr(strategy, 'last_entry_price', 0.0), 0.0) > 0
            and _safe_int(_get_attr(strategy, 'safety_orders_filled', 0), 0) < _safe_int(_get_attr(strategy, 'safety_order_count', 0), 0)
        )
        if has_pending_so or check_time_trigger(strategy):
            return execute_dca(strategy.id)
        return False

    executor = STRATEGY_DISPATCH.get(stype)
    if executor:
        return executor(strategy.id)
    logger.warning("Unknown strategy_type '%s' for strategy id=%s", stype, getattr(strategy, 'id', None))
    return False
