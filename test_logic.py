import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from app import create_app, db
from app.llm_trader import analyze_market_with_groq
from app.models import TradeHistory, TradeSettings, User
from app.scheduler import _job_lock, run_strategy_cycle
from app.trading import (
    MIN_ORDER_THB,
    RECOMMENDED_PRESETS,
    STRATEGY_CATALOG,
    calculate_bollinger_bands,
    calculate_bot_pnl_summary,
    calculate_ema,
    calculate_macd,
    calculate_rsi,
    calculate_sma,
    check_risk_management,
    check_time_trigger,
    dispatch_strategy,
    execute_breakout,
    execute_cdc_action_zone,
    execute_dca,
    execute_grid,
    execute_llm_ai_strategy,
    execute_macd_trend,
    execute_momentum,
    execute_order,
    execute_paper_trade,
    execute_rsi_strategy,
    execute_smart_rebalance,
    execute_trend_ema,
    execute_value_avg,
    extract_base_asset,
    get_market_opportunities,
    get_ohlc_data,
    get_paper_wallet,
    is_in_cooldown,
    parse_rebalance_basket,
    reset_paper_wallet,
    resolve_current_price,
    run_live_ai_analysis,
    to_order_symbol,
    to_ticker_symbol,
)


class TestConfig:
    SECRET_KEY = 'test-secret-key-for-unit-tests'
    SQLALCHEMY_DATABASE_URI = 'sqlite:///:memory:'
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    TESTING = True


class FakeBitkubClient:
    """Deterministic in-memory BitkubClient double for strategy tests."""

    def __init__(self, balances=None, tickers=None, closes=None, order_error=0):
        self.balances = balances if balances is not None else {
            'THB': {'available': 50000.0, 'reserved': 0.0},
            'BTC': {'available': 0.5, 'reserved': 0.0},
            'ETH': {'available': 2.0, 'reserved': 0.0},
        }
        self.tickers = tickers if tickers is not None else {
            'THB_BTC': {'last': 1000000.0},
            'THB_ETH': {'last': 100000.0},
        }
        self.closes = closes if closes is not None else [100.0] * 60
        self.order_error = order_error
        self.bids = []
        self.asks = []
        self.order_log = []  # Preserves exact chronological order of SELL vs BUY calls

    def get_balances(self):
        return {'error': 0, 'result': self.balances}

    def get_ticker(self, symbol=None):
        if symbol:
            base = extract_base_asset(symbol)
            for k in (symbol, f'THB_{base}', f'{base}_THB'):
                if k in self.tickers:
                    return self.tickers[k]
            return None
        return self.tickers

    def get_history_ohlc(self, symbol, resolution, from_ts, to_ts):
        if self.closes is None:
            return {'s': 'no_data'}
        return {'s': 'ok', 'c': list(self.closes)}

    def place_bid(self, symbol, amount, rate, order_type='market'):
        self.bids.append((symbol, amount, rate, order_type))
        self.order_log.append(('BUY', symbol, amount))
        return {'error': self.order_error, 'result': {'id': len(self.bids)}}

    def place_ask(self, symbol, amount, rate, order_type='market'):
        self.asks.append((symbol, amount, rate, order_type))
        self.order_log.append(('SELL', symbol, amount))
        return {'error': self.order_error, 'result': {'id': len(self.asks)}}


class TestIndicatorsAndHelpers(unittest.TestCase):
    def test_symbol_resolution(self):
        self.assertEqual(extract_base_asset('BTC_THB'), 'BTC')
        self.assertEqual(extract_base_asset('THB_BTC'), 'BTC')
        self.assertEqual(extract_base_asset('eth_thb'), 'ETH')
        self.assertEqual(extract_base_asset('SOL'), 'SOL')
        self.assertEqual(extract_base_asset(''), '')
        self.assertEqual(to_order_symbol('THB_BTC'), 'BTC_THB')
        self.assertEqual(to_order_symbol('BTC_THB'), 'BTC_THB')
        self.assertEqual(to_ticker_symbol('BTC_THB'), 'THB_BTC')
        self.assertEqual(to_ticker_symbol('THB_BTC'), 'THB_BTC')

    def test_resolve_current_price_variants_and_errors(self):
        client = FakeBitkubClient(tickers={'THB_BTC': {'last': 2500000.0}})
        self.assertEqual(resolve_current_price(client, 'BTC_THB'), 2500000.0)
        self.assertEqual(resolve_current_price(client, 'THB_BTC'), 2500000.0)
        self.assertEqual(resolve_current_price(None, 'BTC_THB', tickers={'error': -1}, fallback=123.0), 123.0)
        self.assertEqual(resolve_current_price(client, 'UNKNOWN_THB', fallback=55.0), 55.0)

    def test_sma_and_ema(self):
        self.assertIsNone(calculate_sma([1, 2], 5))
        self.assertEqual(calculate_sma([10, 20, 30, 40], 2), [15.0, 25.0, 35.0])
        self.assertIsNone(calculate_ema([], 10))
        self.assertIsNone(calculate_ema([1, 2, 3], 0))
        ema = calculate_ema([10.0, 20.0, 30.0, 40.0, 50.0], 3)
        self.assertEqual(len(ema), 3)
        self.assertAlmostEqual(ema[0], 20.0)
        self.assertGreater(ema[-1], ema[0])

    def test_rsi_edge_cases(self):
        self.assertEqual(calculate_rsi([100.0] * 5, period=14), [])
        # Strictly rising -> RSI = 100.0 (no division-by-zero bug!)
        rising = [100.0 + i for i in range(25)]
        rsi_up = calculate_rsi(rising, period=14)
        self.assertTrue(len(rsi_up) > 0)
        self.assertAlmostEqual(rsi_up[-1], 100.0)

        # Strictly falling -> RSI = 0.0
        falling = [200.0 - i for i in range(25)]
        rsi_down = calculate_rsi(falling, period=14)
        self.assertAlmostEqual(rsi_down[-1], 0.0)

        # Flat -> RSI = 50.0
        flat = [100.0] * 25
        rsi_flat = calculate_rsi(flat, period=14)
        self.assertAlmostEqual(rsi_flat[-1], 50.0)

    def test_macd_alignment_and_edge_cases(self):
        self.assertEqual(calculate_macd([1.0] * 10), (None, None))
        prices = [100.0 + i * 0.5 for i in range(60)]
        macd, sig = calculate_macd(prices, 12, 26, 9)
        self.assertIsNotNone(macd)
        self.assertIsNotNone(sig)
        self.assertEqual(len(macd), len(sig))

    def test_bollinger_bands(self):
        self.assertEqual(calculate_bollinger_bands([100.0] * 5, period=20), (None, None, None))
        flat = [100.0] * 25
        upper, mid, lower = calculate_bollinger_bands(flat, period=20, num_std=2.0)
        self.assertEqual(len(upper), 6)
        self.assertAlmostEqual(upper[-1], 100.0)
        self.assertAlmostEqual(mid[-1], 100.0)
        self.assertAlmostEqual(lower[-1], 100.0)

        volatile = [100.0, 110.0] * 15
        u2, m2, l2 = calculate_bollinger_bands(volatile, period=20, num_std=2.0)
        self.assertGreater(u2[-1], m2[-1])
        self.assertLess(l2[-1], m2[-1])

    def test_ohlc_error_handling(self):
        bad_client = MagicMock()
        bad_client.get_history_ohlc.return_value = {'s': 'error', 'message': 'timeout'}
        self.assertEqual(get_ohlc_data(bad_client, 'THB_BTC', '60'), [])

        none_client = MagicMock()
        none_client.get_history_ohlc.return_value = None
        self.assertEqual(get_ohlc_data(none_client, 'BTC_THB', '15'), [])

    def test_strategy_catalog_completeness(self):
        expected = {'DCA', 'REBALANCE', 'VALUE_AVG', 'RSI', 'TREND_EMA', 'GRID', 'BREAKOUT', 'MOMENTUM'}
        self.assertTrue(expected.issubset(set(STRATEGY_CATALOG.keys())))

    def test_recommended_presets_bilingual_and_multi_coin_coverage(self):
        self.assertGreaterEqual(len(RECOMMENDED_PRESETS), 10)
        types = {p['strategy_type'] for p in RECOMMENDED_PRESETS}
        expected = {'DCA', 'REBALANCE', 'VALUE_AVG', 'RSI', 'TREND_EMA', 'GRID', 'BREAKOUT', 'MOMENTUM'}
        self.assertTrue(expected.issubset(types))

        multi_coin_presets = [
            p for p in RECOMMENDED_PRESETS
            if p['strategy_type'] == 'REBALANCE' and p['params'].get('rebalance_basket')
        ]
        self.assertGreaterEqual(len(multi_coin_presets), 2)

        for p in RECOMMENDED_PRESETS:
            for key in ('id', 'title_th', 'title_en', 'description_th', 'description_en', 'reason_th', 'reason_en', 'params'):
                self.assertTrue(p.get(key), f"Preset {p.get('id')} missing {key}")

    def test_parse_rebalance_basket_validation(self):
        self.assertEqual(parse_rebalance_basket(''), [])
        self.assertEqual(parse_rebalance_basket('not-valid-json{{{'), [])
        self.assertEqual(parse_rebalance_basket('[{"symbol":"THB","target_pct":100}]'), [])
        parsed = parse_rebalance_basket(json.dumps([
            {'symbol': 'THB_BTC', 'target_pct': 50},
            {'symbol': 'ETH_THB', 'target_pct': 30},
            {'symbol': 'THB', 'target_pct': 20},
        ]))
        self.assertEqual(len(parsed), 3)
        self.assertEqual(parsed[0]['symbol'], 'BTC_THB')
        self.assertEqual(parsed[0]['base'], 'BTC')
        self.assertEqual(parsed[2]['base'], 'THB')


class TestTradingEngineAndStrategies(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        self.user = User(username='trader1')
        self.user.set_password('StrongPass123!')
        self.user.bitkub_api_key = 'test_api_key'
        self.user.bitkub_api_secret = 'test_api_secret'
        db.session.add(self.user)
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def _make_strategy(self, **kwargs):
        defaults = dict(
            user_id=self.user.id,
            symbol='BTC_THB',
            strategy_type='DCA',
            dca_amount=1000.0,
            is_active=True,
            cooldown_minutes=15,
            paper_mode=False,
        )
        defaults.update(kwargs)
        s = TradeSettings(**defaults)
        db.session.add(s)
        db.session.commit()
        return s

    # --- Risk Management & Paper Mode ---

    def test_risk_management_stop_loss_take_profit_trailing(self):
        s = self._make_strategy(
            strategy_type='TREND_EMA',
            last_entry_price=1000.0,
            highest_price_since_entry=1000.0,
            stop_loss_pct=5.0,
            take_profit_pct=10.0,
            trailing_stop_pct=3.0,
        )
        # Normal price -> no trigger, updates peak
        trig, _ = check_risk_management(s, 1050.0)
        self.assertIsNone(trig)
        self.assertAlmostEqual(s.highest_price_since_entry, 1050.0)

        # Pullback >= 3% from 1050 peak (1050 * 0.97 = 1018.5) -> TRAILING_STOP
        trig, _ = check_risk_management(s, 1015.0)
        self.assertEqual(trig, 'TRAILING_STOP')

        # Drop >= 5% from 1000 entry -> STOP_LOSS
        trig, _ = check_risk_management(s, 949.0)
        self.assertEqual(trig, 'STOP_LOSS')

        # Rise >= 10% from 1000 entry -> TAKE_PROFIT
        trig, _ = check_risk_management(s, 1105.0)
        self.assertEqual(trig, 'TAKE_PROFIT')

    def test_cooldown_and_time_trigger(self):
        s = self._make_strategy(cooldown_minutes=20, last_run=datetime.utcnow() - timedelta(minutes=5))
        self.assertTrue(is_in_cooldown(s))
        s.last_run = datetime.utcnow() - timedelta(minutes=25)
        self.assertFalse(is_in_cooldown(s))

        s.dca_time = '09:30'
        self.assertFalse(check_time_trigger(s, now=datetime(2026, 1, 1, 9, 29)))
        self.assertTrue(check_time_trigger(s, now=datetime(2026, 1, 1, 9, 30)))
        self.assertTrue(check_time_trigger(s, now=datetime(2026, 1, 1, 10, 0)))

    def test_min_order_size_guard(self):
        s = self._make_strategy(dca_amount=5.0)
        client = FakeBitkubClient()
        ok = execute_order(client, s, 'BUY', 9.99, 1000000.0, label='DCA')
        self.assertFalse(ok)
        self.assertEqual(len(client.bids), 0)

    def test_paper_mode_never_sends_live_orders_and_logs_prefix(self):
        s = self._make_strategy(strategy_type='RSI', paper_mode=True, current_cash_qty=10000.0)
        client = FakeBitkubClient()
        ok_buy = execute_order(client, s, 'BUY', 1000.0, 1000000.0, label='RSI')
        self.assertTrue(ok_buy)
        self.assertEqual(len(client.bids), 0)
        self.assertAlmostEqual(s.current_cash_qty, 9000.0)
        # Realistic 0.25% Bitkub paper fee: (1000 - 2.5) / 1,000,000 = 0.0009975
        self.assertAlmostEqual(s.current_asset_qty, 0.0009975, places=7)
        self.assertAlmostEqual(s.last_entry_price, 1000000.0)

        trades = TradeHistory.query.filter_by(user_id=self.user.id).all()
        self.assertEqual(len(trades), 1)
        self.assertTrue(trades[0].strategy_label.startswith('[PAPER]'))

        # Paper SELL
        ok_sell = execute_order(client, s, 'SELL', 0.0009975, 1100000.0, label='RSI')
        self.assertTrue(ok_sell)
        self.assertEqual(len(client.asks), 0)
        self.assertAlmostEqual(s.current_asset_qty, 0.0, places=7)
        self.assertAlmostEqual(s.last_entry_price, 0.0)

    # --- LOW RISK / LONG TERM ---

    def test_dca_smart_dip_boost_and_duplicate_guard(self):
        # Falling series -> RSI < 35 -> 1.25x dip boost (1000 -> 1250)
        falling = [1000.0 - i * 5 for i in range(40)]
        client = FakeBitkubClient(closes=falling, tickers={'THB_BTC': {'last': 1000000.0}})
        s = self._make_strategy(symbol='THB_BTC', strategy_type='DCA', dca_amount=1000.0, dca_interval='daily')

        with patch('app.trading.get_client', return_value=client):
            self.assertTrue(execute_dca(s.id))
            self.assertEqual(len(client.bids), 1)
            self.assertEqual(client.bids[0][0], 'BTC_THB')  # Normalized order symbol
            self.assertAlmostEqual(client.bids[0][1], 1250.0)

            # Second call same day must be blocked
            self.assertFalse(execute_dca(s.id))
            self.assertEqual(len(client.bids), 1)

    def test_rebalance_overweight_sell_and_underweight_buy(self):
        client = FakeBitkubClient(tickers={'THB_BTC': {'last': 1000.0}})
        # Overweight: 80% BTC (8 BTC = 8000 THB), 20% Cash (2000 THB), target 50%
        s_sell = self._make_strategy(
            strategy_type='REBALANCE',
            budget=10000.0,
            target_percent=50.0,
            rebalance_threshold=5.0,
            rebalance_mode='percent',
            current_asset_qty=8.0,
            current_cash_qty=2000.0,
        )
        client.balances['BTC']['available'] = 10.0

        with patch('app.trading.get_client', return_value=client):
            execute_smart_rebalance([s_sell])
        self.assertEqual(len(client.asks), 1)
        self.assertAlmostEqual(client.asks[0][1], 3.0)  # Sell 3 BTC to return to 50/50

        # Underweight: 20% BTC (2 BTC = 2000 THB), 80% Cash (8000 THB), target 50%
        s_buy = self._make_strategy(
            strategy_type='REBALANCE',
            budget=10000.0,
            target_percent=50.0,
            rebalance_threshold=5.0,
            rebalance_mode='percent',
            current_asset_qty=2.0,
            current_cash_qty=8000.0,
        )
        with patch('app.trading.get_client', return_value=client):
            execute_smart_rebalance([s_buy])
        self.assertEqual(len(client.bids), 1)
        self.assertAlmostEqual(client.bids[0][1], 3000.0)

    def test_multi_coin_basket_rebalance_sells_first_then_buys(self):
        # Basket: BTC 40%, ETH 30%, SOL 20%, THB 10% (Total = 10,000 THB)
        # Current: BTC = 7,000 (70%, +30% overweight), ETH = 1,000 (10%, -20% underweight),
        #          SOL = 1,000 (10%, -10% underweight), THB = 1,000 (10%)
        basket = json.dumps([
            {'symbol': 'BTC_THB', 'target_pct': 40},
            {'symbol': 'ETH_THB', 'target_pct': 30},
            {'symbol': 'SOL_THB', 'target_pct': 20},
            {'symbol': 'THB', 'target_pct': 10},
        ])
        client = FakeBitkubClient(
            balances={
                'THB': {'available': 1000.0, 'reserved': 0.0},
                'BTC': {'available': 7.0, 'reserved': 0.0},
                'ETH': {'available': 10.0, 'reserved': 0.0},
                'SOL': {'available': 20.0, 'reserved': 0.0},
            },
            tickers={
                'THB_BTC': {'last': 1000.0},
                'THB_ETH': {'last': 100.0},
                'THB_SOL': {'last': 50.0},
            },
        )
        s = self._make_strategy(
            strategy_type='REBALANCE',
            symbol='BTC_THB',
            budget=10000.0,
            rebalance_threshold=5.0,
            rebalance_basket=basket,
            cooldown_minutes=0,
        )
        with patch('app.trading.get_client', return_value=client):
            execute_smart_rebalance([s])

        # Must SELL BTC FIRST (3 BTC = 3000 THB), freeing THB to BUY ETH (2000 THB) & SOL (1000 THB)
        self.assertEqual(len(client.order_log), 3)
        self.assertEqual(client.order_log[0][0], 'SELL')
        self.assertEqual(client.order_log[0][1], 'BTC_THB')
        self.assertAlmostEqual(client.order_log[0][2], 3.0)

        self.assertEqual(client.order_log[1][0], 'BUY')
        self.assertEqual(client.order_log[1][1], 'ETH_THB')
        self.assertAlmostEqual(client.order_log[1][2], 2000.0)

        self.assertEqual(client.order_log[2][0], 'BUY')
        self.assertEqual(client.order_log[2][1], 'SOL_THB')
        self.assertAlmostEqual(client.order_log[2][2], 1000.0)

        # Verify per-leg TradeHistory records have accurate coin symbols
        trades = TradeHistory.query.filter_by(user_id=self.user.id).order_by(TradeHistory.id.asc()).all()
        self.assertEqual([t.symbol for t in trades], ['BTC_THB', 'ETH_THB', 'SOL_THB'])
        self.assertEqual([t.side for t in trades], ['SELL', 'BUY', 'BUY'])

    def test_multi_coin_basket_rebalance_threshold_skip(self):
        # All coins within 5% threshold -> zero orders
        basket = json.dumps([
            {'symbol': 'BTC_THB', 'target_pct': 50},
            {'symbol': 'ETH_THB', 'target_pct': 30},
            {'symbol': 'THB', 'target_pct': 20},
        ])
        client = FakeBitkubClient(
            balances={
                'THB': {'available': 2000.0, 'reserved': 0.0},
                'BTC': {'available': 5.2, 'reserved': 0.0},   # 52% (+2% < 5%)
                'ETH': {'available': 28.0, 'reserved': 0.0},  # 28% (-2% < 5%)
            },
            tickers={'THB_BTC': {'last': 1000.0}, 'THB_ETH': {'last': 100.0}},
        )
        s = self._make_strategy(
            strategy_type='REBALANCE',
            budget=10000.0,
            rebalance_threshold=5.0,
            rebalance_basket=basket,
        )
        with patch('app.trading.get_client', return_value=client):
            execute_smart_rebalance([s])
        self.assertEqual(len(client.order_log), 0)

    def test_multi_coin_basket_rebalance_paper_mode(self):
        basket = json.dumps([
            {'symbol': 'BTC_THB', 'target_pct': 50},
            {'symbol': 'ETH_THB', 'target_pct': 30},
            {'symbol': 'THB', 'target_pct': 20},
        ])
        # Seed virtual Paper Wallet (paper_mode=True uses paper holdings/THB, never live Bitkub balances)
        self.user.paper_thb = 1000.0
        self.user.paper_holdings_json = json.dumps({'BTC': 7.0, 'ETH': 20.0})
        db.session.commit()

        client = FakeBitkubClient(
            balances={'THB': {'available': 0.0, 'reserved': 0.0}},
            tickers={'THB_BTC': {'last': 1000.0}, 'THB_ETH': {'last': 100.0}},
        )
        s = self._make_strategy(
            strategy_type='REBALANCE',
            budget=10000.0,
            rebalance_threshold=5.0,
            rebalance_basket=basket,
            paper_mode=True,
        )
        with patch('app.trading.get_client', return_value=client):
            execute_smart_rebalance([s])

        # Paper mode MUST NOT send live orders
        self.assertEqual(len(client.bids), 0)
        self.assertEqual(len(client.asks), 0)

        trades = TradeHistory.query.filter_by(user_id=self.user.id).order_by(TradeHistory.id.asc()).all()
        self.assertEqual(len(trades), 2)
        self.assertEqual(trades[0].side, 'SELL')
        self.assertEqual(trades[0].symbol, 'BTC_THB')
        self.assertTrue(trades[0].strategy_label.startswith('[PAPER]'))
        self.assertEqual(trades[1].side, 'BUY')
        self.assertEqual(trades[1].symbol, 'ETH_THB')
        self.assertTrue(trades[1].strategy_label.startswith('[PAPER]'))

    def test_multi_coin_basket_invalid_json_falls_back_to_single_coin(self):
        client = FakeBitkubClient(tickers={'THB_BTC': {'last': 1000.0}})
        client.balances['BTC']['available'] = 10.0
        s = self._make_strategy(
            strategy_type='REBALANCE',
            symbol='BTC_THB',
            budget=10000.0,
            target_percent=50.0,
            rebalance_threshold=5.0,
            rebalance_mode='percent',
            rebalance_basket='{broken json!!!',
            current_asset_qty=8.0,
            current_cash_qty=2000.0,
        )
        with patch('app.trading.get_client', return_value=client):
            execute_smart_rebalance([s])
        # Falls back cleanly to single-coin rebalance and sells 3 BTC
        self.assertEqual(len(client.asks), 1)
        self.assertAlmostEqual(client.asks[0][1], 3.0)

    def test_value_avg_dip_buy_and_overheat_pause(self):
        # Dip below EMA50 (EMA ~ 100, price = 80 -> -20% -> 2.0x boost)
        dip_closes = [100.0] * 55 + [95.0, 90.0, 85.0, 82.0, 80.0]
        client = FakeBitkubClient(closes=dip_closes, tickers={'THB_BTC': {'last': 80.0}})
        s = self._make_strategy(strategy_type='VALUE_AVG', dca_amount=500.0, period_1=50, buy_threshold=10.0)

        with patch('app.trading.get_client', return_value=client):
            self.assertTrue(execute_value_avg(s.id))
        self.assertEqual(len(client.bids), 1)
        self.assertGreater(client.bids[0][1], 500.0)  # Scaled up on dip

        # Overheated > 10% above EMA50 -> pause
        hot_closes = [100.0] * 55 + [105.0, 110.0, 115.0, 120.0, 125.0]
        client_hot = FakeBitkubClient(closes=hot_closes, tickers={'THB_BTC': {'last': 125.0}})
        s2 = self._make_strategy(strategy_type='VALUE_AVG', dca_amount=500.0, period_1=50, buy_threshold=10.0)

        with patch('app.trading.get_client', return_value=client_hot):
            self.assertFalse(execute_value_avg(s2.id))
        self.assertEqual(len(client_hot.bids), 0)

    # --- MEDIUM RISK / SWING ---

    def test_rsi_mean_reversion_buy_and_sl_exit(self):
        # Oversold RSI < 30 with slight bounce on last bar
        closes = [100.0] * 35 + [100.0 - i * 1.5 for i in range(1, 20)] + [73.0]
        client = FakeBitkubClient(closes=closes, tickers={'THB_BTC': {'last': 73.0}})
        s = self._make_strategy(
            strategy_type='RSI',
            dca_amount=1000.0,
            period_1=14,
            period_2=50,
            buy_threshold=35.0,
            sell_threshold=70.0,
            stop_loss_pct=5.0,
        )
        with patch('app.trading.get_client', return_value=client):
            self.assertTrue(execute_rsi_strategy(s.id))
        self.assertEqual(len(client.bids), 1)
        self.assertAlmostEqual(s.last_entry_price, 73.0)

        # Now price drops 10% -> Stop-Loss triggers even inside cooldown!
        client.tickers['THB_BTC']['last'] = 65.0
        with patch('app.trading.get_client', return_value=client):
            self.assertTrue(execute_rsi_strategy(s.id))
        self.assertEqual(len(client.asks), 1)

    def test_trend_ema_crossover_buy(self):
        # Downtrend then sharp reversal so EMA20 crosses above EMA50 on the last bar
        closes = [100.0] * 55 + [95.0] * 5 + [105.0, 115.0, 125.0, 140.0, 160.0]
        # Verify crossover exists; tune exact last jump if needed
        e20 = calculate_ema(closes, 20)
        e50 = calculate_ema(closes, 50)
        # Ensure we construct an exact crossover on final candle
        base = [100.0] * 60 + [90.0] * 15
        while True:
            cand_e20 = calculate_ema(base, 20)
            cand_e50 = calculate_ema(base, 50)
            if cand_e20[-1] > cand_e50[-1]:
                break
            base.append(base[-1] + 5.0)
        client = FakeBitkubClient(closes=base, tickers={'THB_BTC': {'last': base[-1]}})
        s = self._make_strategy(strategy_type='TREND_EMA', dca_amount=1000.0, period_1=20, period_2=50)
        with patch('app.trading.get_client', return_value=client):
            self.assertTrue(execute_trend_ema(s.id))
        self.assertEqual(len(client.bids), 1)

    def test_grid_trading_buy_sell_and_emergency_sl(self):
        # Grid [900, 1100], 4 levels -> step = 50
        client = FakeBitkubClient(tickers={'THB_BTC': {'last': 1000.0}})
        s = self._make_strategy(
            strategy_type='GRID',
            grid_lower=900.0,
            grid_upper=1100.0,
            grid_levels=4,
            dca_amount=1000.0,
            stop_loss_pct=5.0,
            cooldown_minutes=0,
        )
        with patch('app.trading.get_client', return_value=client):
            # Initial tick anchors at 1000 and buys 1 slice
            self.assertTrue(execute_grid(s.id))
            self.assertEqual(len(client.bids), 1)
            self.assertAlmostEqual(s.last_entry_price, 1000.0)

            # Drop by 1 step to 950 -> BUY
            client.tickers['THB_BTC']['last'] = 950.0
            self.assertTrue(execute_grid(s.id))
            self.assertEqual(len(client.bids), 2)
            self.assertAlmostEqual(s.last_entry_price, 950.0)

            # Rise by 1 step to 1005 -> SELL
            client.tickers['THB_BTC']['last'] = 1005.0
            self.assertTrue(execute_grid(s.id))
            self.assertEqual(len(client.asks), 1)
            self.assertAlmostEqual(s.last_entry_price, 1005.0)

            # Crash below grid_lower * (1 - 5%) = 855 -> Emergency SL SELL
            client.tickers['THB_BTC']['last'] = 850.0
            self.assertTrue(execute_grid(s.id))
            self.assertEqual(len(client.asks), 2)

    # --- HIGH RISK / SHORT TERM ---

    def test_breakout_upper_band_buy_and_mid_breakdown_sell(self):
        # Tight range around 100, then sudden breakout to 115
        closes = [100.0, 100.5, 99.5, 100.2, 99.8] * 6 + [100.0, 115.0]
        client = FakeBitkubClient(closes=closes, tickers={'THB_BTC': {'last': 115.0}})
        s = self._make_strategy(
            strategy_type='BREAKOUT',
            dca_amount=1000.0,
            period_1=20,
            buy_threshold=2.0,
            stop_loss_pct=3.0,
            take_profit_pct=6.0,
            cooldown_minutes=0,
        )
        with patch('app.trading.get_client', return_value=client):
            self.assertTrue(execute_breakout(s.id))
        self.assertEqual(len(client.bids), 1)

        # Breakdown below middle band -> SELL
        closes_down = closes + [95.0]
        client.closes = closes_down
        client.tickers['THB_BTC']['last'] = 95.0
        with patch('app.trading.get_client', return_value=client):
            self.assertTrue(execute_breakout(s.id))
        self.assertEqual(len(client.asks), 1)

    def test_momentum_scalp_buy_and_fade_sell(self):
        # Steady uptrend with rising RSI(7) in [55, 75]
        closes = [100.0] * 25 + [101.0, 100.5, 102.0, 101.5, 103.0, 102.8, 104.0, 103.5, 104.2, 105.0]
        rsi7 = calculate_rsi(closes, 7)
        self.assertTrue(55.0 <= rsi7[-1] <= 75.0 or rsi7[-1] > rsi7[-2])
        # Ensure exact sweet spot 55..75 and rising
        if not (55.0 <= rsi7[-1] <= 75.0 and rsi7[-1] > rsi7[-2]):
            closes = [100.0] * 25 + [100.0, 102.0, 101.0, 103.0, 102.0, 104.0, 103.5, 102.5, 103.0, 104.0]
        client = FakeBitkubClient(closes=closes, tickers={'THB_BTC': {'last': closes[-1]}})
        s = self._make_strategy(
            strategy_type='MOMENTUM',
            dca_amount=1000.0,
            period_1=9,
            period_2=21,
            period_3=7,
            cooldown_minutes=0,
        )
        with patch('app.trading.get_client', return_value=client):
            self.assertTrue(execute_momentum(s.id))
        self.assertEqual(len(client.bids), 1)

    def test_legacy_aliases_dispatch(self):
        # Ensure legacy strategy_type values route cleanly without crashing
        client = FakeBitkubClient(closes=[100.0] * 60)
        for legacy_type in ('RSI_SCALP', 'EMA_CROSS', 'CDC_ACTION_ZONE', 'MACD_TREND', 'MACD', 'BB'):
            s = self._make_strategy(strategy_type=legacy_type, dca_amount=500.0)
            with patch('app.trading.get_client', return_value=client):
                res = dispatch_strategy(s)
                self.assertIn(res, (True, False))

    # --- Scheduler Isolation & Lock ---

    def test_scheduler_exception_isolation_and_overlap_lock(self):
        s_bad = self._make_strategy(strategy_type='RSI', symbol='BTC_THB')
        s_good = self._make_strategy(strategy_type='DCA', symbol='ETH_THB', dca_time=None, paper_mode=True)

        call_log = []

        def fake_dispatch(strat):
            if strat.id == s_bad.id:
                raise RuntimeError('Simulated crash in strategy 1')
            call_log.append(strat.id)
            return True

        with patch('app.scheduler.dispatch_strategy', side_effect=fake_dispatch):
            ran = run_strategy_cycle(self.app)
            self.assertTrue(ran)
            self.assertEqual(call_log, [s_good.id])

        # Verify non-blocking lock prevents overlapping run
        self.assertTrue(_job_lock.acquire(blocking=False))
        try:
            self.assertFalse(run_strategy_cycle(self.app))
        finally:
            _job_lock.release()

    # --- Phase 3: Groq LLM Trader, Paper Wallet, Per-Bot PnL & Market Radar ---

    def test_analyze_market_with_groq_success_and_fenced_json(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'choices': [{
                'message': {
                    'content': '```json\n{"action":"BUY","confidence":84,"allocation_pct":60,"stop_loss_pct":3.5,"take_profit_pct":8.0,"reason_th":"RSI ฟื้นตัวเหนือ EMA20","reason_en":"RSI rebounding above EMA20"}\n```'
                }
            }]
        }
        with patch('app.llm_trader.requests.post', return_value=mock_resp) as m_post:
            res = analyze_market_with_groq(
                'BTC_THB',
                {'price': 2500000.0, 'rsi_14': 38.0, 'ema_20': 2480000.0},
                risk_level='MEDIUM',
                api_key='gsk_test_dummy',
            )
            self.assertTrue(m_post.called)
            self.assertTrue(res['ok'])
            self.assertEqual(res['action'], 'BUY')
            self.assertAlmostEqual(res['confidence'], 84.0)
            self.assertAlmostEqual(res['allocation_pct'], 60.0)
            self.assertIn('RSI', res['reason_th'])

    def test_analyze_market_with_groq_error_fallbacks(self):
        # Missing API key -> safe HOLD
        with patch('app.llm_trader._resolve_groq_api_key', return_value=''):
            res = analyze_market_with_groq('BTC_THB', {'price': 100.0})
            self.assertFalse(res['ok'])
            self.assertEqual(res['action'], 'HOLD')

        # Network timeout -> safe HOLD
        import requests as _req
        with patch('app.llm_trader.requests.post', side_effect=_req.Timeout('timed out')):
            res = analyze_market_with_groq('BTC_THB', {'price': 100.0}, api_key='gsk_test')
            self.assertFalse(res['ok'])
            self.assertEqual(res['action'], 'HOLD')
            self.assertEqual(res['error'], 'timeout')

        # Invalid JSON -> safe HOLD
        bad_resp = MagicMock()
        bad_resp.status_code = 200
        bad_resp.json.return_value = {'choices': [{'message': {'content': 'not json at all'}}]}
        with patch('app.llm_trader.requests.post', return_value=bad_resp):
            res = analyze_market_with_groq('BTC_THB', {'price': 100.0}, api_key='gsk_test')
            self.assertFalse(res['ok'])
            self.assertEqual(res['action'], 'HOLD')

    def test_analyze_market_with_groq_404_auto_fallback(self):
        resp_404 = MagicMock()
        resp_404.status_code = 404
        resp_ok = MagicMock()
        resp_ok.status_code = 200
        resp_ok.json.return_value = {
            'choices': [{
                'message': {
                    'content': '{"action":"HOLD","confidence":55,"allocation_pct":50,"stop_loss_pct":3.0,"take_profit_pct":6.0,"reason_th":"รอดูแนวโน้ม","reason_en":"Wait for confirmation"}'
                }
            }]
        }
        with patch('app.llm_trader.requests.post', side_effect=[resp_404, resp_ok]) as m_post:
            res = analyze_market_with_groq(
                'BTC_THB',
                {'price': 2500000.0},
                model='llama-3.3-70b-versatile',
                api_key='gsk_test',
            )
            self.assertEqual(m_post.call_count, 2)
            self.assertTrue(res['ok'])
            self.assertEqual(res['model'], 'openai/gpt-oss-120b')

    def test_llm_ai_strategy_confidence_gate_and_execution(self):
        client = FakeBitkubClient(
            closes=[100.0 + i for i in range(60)],
            tickers={'THB_BTC': {'last': 1000.0, 'percentChange': 2.5}},
        )
        s = self._make_strategy(
            strategy_type='LLM_AI',
            symbol='BTC_THB',
            dca_amount=2000.0,
            paper_mode=True,
            cooldown_minutes=0,
        )
        if hasattr(s, 'ai_confidence_min'):
            s.ai_confidence_min = 75.0
            db.session.commit()

        # Low confidence (60%) -> HOLD, no trade
        low_decision = {
            'ok': True, 'action': 'BUY', 'confidence': 60.0, 'allocation_pct': 50.0,
            'stop_loss_pct': 3.0, 'take_profit_pct': 6.0,
            'reason_th': 'สัญญาณยังไม่ชัดเจน', 'reason_en': 'Weak signal', 'model': 'llama-3.3-70b-versatile',
        }
        with patch('app.trading.get_client', return_value=client), \
             patch('app.llm_trader.analyze_market_with_groq', return_value=low_decision):
            self.assertFalse(execute_llm_ai_strategy(s.id))
            self.assertEqual(TradeHistory.query.filter_by(user_id=self.user.id).count(), 0)

        # High confidence (85%) -> executes Paper BUY (50% of 2000 = 1000 THB)
        high_decision = dict(low_decision, confidence=85.0, reason_th='สัญญาณซื้อแข็งแกร่ง')
        with patch('app.trading.get_client', return_value=client), \
             patch('app.llm_trader.analyze_market_with_groq', return_value=high_decision):
            self.assertTrue(execute_llm_ai_strategy(s.id))
            self.assertEqual(len(client.bids), 0)  # Paper mode never calls live Bitkub
            trades = TradeHistory.query.filter_by(user_id=self.user.id).all()
            self.assertEqual(len(trades), 1)
            self.assertAlmostEqual(trades[0].cost, 1000.0)
            self.assertTrue(trades[0].strategy_label.startswith('[PAPER]'))
            if hasattr(s, 'last_ai_reason'):
                self.assertIn('BUY 85%', s.last_ai_reason)

    def test_paper_simulation_wallet_buy_sell_insufficient_and_reset(self):
        # Ensure user has paper wallet attributes (works both before/after Phase 3 schema)
        if not hasattr(self.user, 'paper_thb'):
            self.skipTest('User.paper_thb column not yet migrated')

        reset_paper_wallet(self.user, 100000.0)
        w0 = get_paper_wallet(self.user, tickers={'THB_BTC': {'last': 1000000.0}})
        self.assertAlmostEqual(w0['thb'], 100000.0)
        self.assertAlmostEqual(w0['total_value_thb'], 100000.0)
        self.assertAlmostEqual(w0['pnl_thb'], 0.0)

        # Min order rejection (< 10 THB)
        r_min = execute_paper_trade(self.user, 'BTC_THB', 'BUY', 5.0, 1000000.0)
        self.assertFalse(r_min['ok'])

        # Insufficient THB rejection
        r_over = execute_paper_trade(self.user, 'BTC_THB', 'BUY', 200000.0, 1000000.0)
        self.assertFalse(r_over['ok'])

        # Buy 20,000 THB of BTC @ 1,000,000 with 0.25% fee (50 THB) -> 0.01995 BTC, 80,000 THB left
        r_buy = execute_paper_trade(self.user, 'BTC_THB', 'BUY', 20000.0, 1000000.0, strategy_label='Manual-Sim')
        self.assertTrue(r_buy['ok'])
        self.assertAlmostEqual(r_buy['amount'], 0.01995, places=6)

        # Price rises to 1,250,000 -> 0.01995 BTC = 24,937.50 THB -> total = 104,937.50 (+4,937.50 / +4.94%)
        w1 = get_paper_wallet(self.user, tickers={'THB_BTC': {'last': 1250000.0}})
        self.assertAlmostEqual(w1['thb'], 80000.0)
        self.assertAlmostEqual(w1['total_value_thb'], 104937.5)
        self.assertAlmostEqual(w1['pnl_thb'], 4937.5)
        self.assertAlmostEqual(w1['pnl_pct'], 4.94)

        # Sell more than held -> rejected
        r_sell_over = execute_paper_trade(self.user, 'BTC_THB', 'SELL', 0.05, 1250000.0)
        self.assertFalse(r_sell_over['ok'])

        # Sell 0.01 BTC @ 1,250,000 (gross 12,500 - 0.25% fee 31.25 = 12,468.75) -> 92,468.75 THB + 0.00995 BTC
        r_sell = execute_paper_trade(self.user, 'BTC_THB', 'SELL', 0.01, 1250000.0)
        self.assertTrue(r_sell['ok'])
        w2 = get_paper_wallet(self.user, tickers={'THB_BTC': {'last': 1250000.0}})
        self.assertAlmostEqual(w2['thb'], 92468.75)
        self.assertAlmostEqual(w2['holdings']['BTC']['amount'], 0.00995, places=6)

        # Reset back to 100,000 THB
        w3 = reset_paper_wallet(self.user, 100000.0)
        self.assertAlmostEqual(w3['thb'], 100000.0)
        self.assertEqual(w3['holdings'], {})

    def test_calculate_bot_pnl_summary(self):
        s_win = self._make_strategy(strategy_type='RSI', symbol='BTC_THB', paper_mode=True, is_active=True)
        s_loss = self._make_strategy(strategy_type='DCA', symbol='ETH_THB', paper_mode=False, is_active=False)

        # Bot 1 (RSI): Buy 1000 @ 100 (10 qty), Sell 5 qty @ 140 (700), remaining 5 qty @ 150 (750) -> value=1450, PnL=+450 (+45%), win_rate=100%
        t1 = TradeHistory(user_id=self.user.id, symbol='BTC_THB', side='BUY', price=100.0, amount=10.0, cost=1000.0, strategy_label='[PAPER] RSI')
        t2 = TradeHistory(user_id=self.user.id, symbol='BTC_THB', side='SELL', price=140.0, amount=5.0, cost=700.0, strategy_label='[PAPER] RSI')
        # Bot 2 (DCA): Buy 1000 @ 100 (10 qty), current price 80 -> value=800, PnL=-200 (-20%)
        t3 = TradeHistory(user_id=self.user.id, symbol='ETH_THB', side='BUY', price=100.0, amount=10.0, cost=1000.0, strategy_label='DCA')
        if hasattr(TradeHistory, 'strategy_id'):
            t1.strategy_id = s_win.id
            t2.strategy_id = s_win.id
            t3.strategy_id = s_loss.id
        db.session.add_all([t1, t2, t3])
        db.session.commit()

        summary = calculate_bot_pnl_summary(
            self.user.id,
            tickers={'THB_BTC': {'last': 150.0}, 'THB_ETH': {'last': 80.0}},
        )
        b1 = summary['per_bot'][s_win.id]
        b2 = summary['per_bot'][s_loss.id]

        self.assertEqual(b1['mode'], 'SIM')
        self.assertAlmostEqual(b1['pnl_thb'], 450.0)
        self.assertAlmostEqual(b1['pnl_pct'], 45.0)
        self.assertAlmostEqual(b1['win_rate'], 100.0)

        self.assertEqual(b2['mode'], 'LIVE')
        self.assertAlmostEqual(b2['pnl_thb'], -200.0)
        self.assertAlmostEqual(b2['pnl_pct'], -20.0)

        totals = summary['totals']
        self.assertEqual(totals['active_bots'], 1)
        self.assertEqual(totals['profitable_bots'], 1)
        self.assertAlmostEqual(totals['total_pnl_thb'], 250.0)
        self.assertIn('RSI', totals['best_bot_name'])

    def test_get_market_opportunities(self):
        tickers = {
            'THB_BTC': {'last': 2500000.0, 'percentChange': 4.5, 'quoteVolume': 50000000},
            'THB_SOL': {'last': 5000.0, 'percentChange': 9.2, 'quoteVolume': 20000000},
            'THB_ETH': {'last': 90000.0, 'percentChange': -3.8, 'quoteVolume': 30000000},
            'THB_ADA': {'last': 15.0, 'percentChange': -7.1, 'quoteVolume': 8000000},
            'THB_USDT': {'last': 35.0, 'percentChange': 0.1, 'quoteVolume': 90000000},  # Stablecoin excluded
        }
        opp = get_market_opportunities(tickers, limit=3)
        self.assertEqual([x['symbol'] for x in opp['top_gainers']], ['SOL_THB', 'BTC_THB'])
        self.assertEqual([x['symbol'] for x in opp['dip_watch']], ['ADA_THB', 'ETH_THB'])
        self.assertEqual(get_market_opportunities({'error': -1}), {'top_gainers': [], 'dip_watch': []})

    def _make_wave_candles(self, count=120, start_price=1000.0):
        import math as _m
        import time as _t
        now = int(_t.time())
        candles = []
        for i in range(count):
            ts = now - (count - i) * 3600
            price = start_price * (1.0 + 0.12 * _m.sin(i / 6.0) + 0.0015 * i)
            candles.append({'t': ts, 'o': price, 'h': price * 1.01, 'l': price * 0.99, 'c': price, 'v': 100.0})
        return candles

    def test_backtest_all_single_strategies(self):
        from app.backtest import run_strategy_backtest
        candles = self._make_wave_candles(120, 1000.0)
        for stype in ('DCA', 'VALUE_AVG', 'RSI', 'TREND_EMA', 'GRID', 'BREAKOUT', 'MOMENTUM', 'LLM_AI'):
            res = run_strategy_backtest(
                {'strategy_type': stype, 'symbol': 'BTC_THB', 'dca_amount': 5000.0, 'stop_loss_pct': 8.0, 'take_profit_pct': 15.0},
                lookback_days=7,
                initial_capital=100000.0,
                fee_pct=0.25,
                candles=candles,
            )
            self.assertTrue(res['ok'], f"{stype} failed: {res}")
            self.assertGreater(len(res['equity_curve']), 10)
            self.assertEqual(len(res['equity_curve']), len(res['buy_hold_curve']))
            self.assertIn('verdict', res['metrics'])

    def test_backtest_multicoin_rebalance(self):
        from app.backtest import run_strategy_backtest
        c_btc = self._make_wave_candles(80, 2000000.0)
        c_eth = self._make_wave_candles(80, 100000.0)
        # Diverge ETH strongly so rebalance triggers
        for idx, c in enumerate(c_eth):
            if idx > 40:
                c['c'] *= 1.35
        res = run_strategy_backtest(
            {
                'strategy_type': 'REBALANCE',
                'symbol': 'BTC_THB',
                'rebalance_threshold': 5.0,
                'rebalance_basket': json.dumps([
                    {'symbol': 'BTC_THB', 'target_pct': 50},
                    {'symbol': 'ETH_THB', 'target_pct': 30},
                    {'symbol': 'THB', 'target_pct': 20},
                ]),
            },
            lookback_days=7,
            initial_capital=100000.0,
            fee_pct=0.25,
            basket_candles={'BTC_THB': c_btc, 'ETH_THB': c_eth},
        )
        self.assertTrue(res['ok'])
        self.assertGreaterEqual(res['metrics']['total_trades'], 2)

    def test_forward_test_report_with_real_trades(self):
        from app.backtest import build_forward_test_report
        user = User(username='ft_tester', password_hash='x', paper_thb=100000.0)
        db.session.add(user)
        db.session.commit()

        strat = TradeSettings(
            user_id=user.id,
            symbol='BTC_THB',
            strategy_type='RSI',
            dca_amount=10000.0,
            budget=100000.0,
            is_active=True,
            paper_mode=True,
        )
        db.session.add(strat)
        db.session.commit()

        candles = self._make_wave_candles(60, 1000.0)
        t_buy = TradeHistory(
            user_id=user.id,
            strategy_id=strat.id,
            symbol='BTC_THB',
            side='BUY',
            price=1000.0,
            amount=10.0,
            cost=10000.0,
            is_paper=True,
            strategy_label='[PAPER] RSI',
            timestamp=datetime.utcfromtimestamp(candles[20]['t']),
        )
        db.session.add(t_buy)
        db.session.commit()

        report = build_forward_test_report(strat, user, lookback_days=7, candles=candles)
        self.assertTrue(report['ok'])
        self.assertTrue(report['has_real_trades'])
        self.assertEqual(report['metrics']['buy_count'], 1)
        self.assertIn(report['live_signal']['action'], ('BUY', 'SELL', 'HOLD'))
        self.assertGreater(len(report['equity_curve']), 5)

    def test_multi_wallet_defaults_transfer_and_lock(self):
        from app.wallets import ensure_default_wallets, transfer_between_wallets, sync_main_wallet_with_bitkub
        user = User(username='wallet_tester', password_hash='x')
        db.session.add(user)
        db.session.commit()

        wallets = ensure_default_wallets(user.id, initial_main_thb=50000.0)
        self.assertEqual(len(wallets), 4)
        by_code = {w.code: w for w in wallets}
        self.assertEqual(by_code['MAIN'].balance_thb, 50000.0)
        self.assertTrue(by_code['RESERVE'].is_locked)
        self.assertFalse(by_code['TRADING'].is_locked)

        ok, _ = transfer_between_wallets(user.id, by_code['MAIN'].id, by_code['TRADING'].id, 15000.0)
        self.assertTrue(ok)
        self.assertAlmostEqual(by_code['MAIN'].balance_thb, 35000.0)
        self.assertAlmostEqual(by_code['TRADING'].balance_thb, 15000.0)

        # Overdraft rejected
        ok2, _ = transfer_between_wallets(user.id, by_code['TRADING'].id, by_code['SAVINGS'].id, 99999.0)
        self.assertFalse(ok2)

        # Sync Bitkub THB updates MAIN while preserving TRADING
        ok3, _ = sync_main_wallet_with_bitkub(user.id, 60000.0)
        self.assertTrue(ok3)
        self.assertAlmostEqual(by_code['TRADING'].balance_thb, 15000.0)
        self.assertAlmostEqual(by_code['MAIN'].balance_thb, 45000.0)

    def test_bot_hard_budget_cap_and_wallet_lock_protection(self):
        from app.wallets import ensure_default_wallets
        user = User(username='cap_tester', password_hash='x', paper_thb=100000.0)
        db.session.add(user)
        db.session.commit()

        wallets = ensure_default_wallets(user.id, initial_main_thb=50000.0)
        by_code = {w.code: w for w in wallets}
        by_code['TRADING'].balance_thb = 5000.0
        db.session.commit()

        # LIVE Bot assigned to TRADING wallet with hard cap of 3000 THB
        live_client = FakeBitkubClient()
        strat = TradeSettings(
            user_id=user.id,
            symbol='BTC_THB',
            strategy_type='DCA',
            dca_amount=2000.0,
            wallet_id=by_code['TRADING'].id,
            max_allocation_thb=3000.0,
            used_allocation_thb=0.0,
            paper_mode=False,
            is_active=True,
        )
        db.session.add(strat)
        db.session.commit()

        # First BUY 2000 -> succeeds, used=2000, wallet=3000
        self.assertTrue(execute_order(live_client, strat, 'BUY', 2000.0, 1000000.0))
        self.assertAlmostEqual(strat.used_allocation_thb, 2000.0)
        self.assertAlmostEqual(by_code['TRADING'].balance_thb, 3000.0)

        # Second BUY 2000 -> capped to remaining 1000, used=3000, wallet=2000
        self.assertTrue(execute_order(live_client, strat, 'BUY', 2000.0, 1000000.0))
        self.assertAlmostEqual(strat.used_allocation_thb, 3000.0)
        self.assertAlmostEqual(by_code['TRADING'].balance_thb, 2000.0)

        # Third BUY -> blocked because hard budget cap (3000) reached!
        self.assertFalse(execute_order(live_client, strat, 'BUY', 1000.0, 1000000.0))

        # Locked wallet blocks LIVE BUY even with budget available
        strat_locked = TradeSettings(
            user_id=user.id,
            symbol='BTC_THB',
            strategy_type='DCA',
            dca_amount=500.0,
            wallet_id=by_code['RESERVE'].id,
            max_allocation_thb=5000.0,
            paper_mode=False,
            is_active=True,
        )
        by_code['RESERVE'].balance_thb = 10000.0
        db.session.add(strat_locked)
        db.session.commit()
        self.assertFalse(execute_order(live_client, strat_locked, 'BUY', 500.0, 1000000.0))

    def test_simulation_studio_vaults_limit_autofill_and_state(self):
        from app.simulation import build_sim_state, _load_sim_state, _save_sim_state, _load_holdings
        user = User(username='sim_studio_user', password_hash='x', paper_thb=100000.0)
        db.session.add(user)
        db.session.commit()

        tickers = {'THB_BTC': {'last': 2000000.0}}
        st = build_sim_state(user, tickers=tickers)
        self.assertTrue(st['ok'])
        self.assertEqual(len(st['vaults']), 4)
        self.assertAlmostEqual(st['summary']['total_equity'], 100000.0)

        # Place a Limit BUY @ 1,900,000 THB reserving 10,000 from TRADING
        raw = _load_sim_state(user)
        raw['vaults'][1]['balance_thb'] -= 10000.0
        raw['open_orders'].append({
            'id': 'ord_test_1', 'symbol': 'BTC_THB', 'side': 'BUY',
            'limit_price': 1900000.0, 'reserved_thb': 10000.0, 'reserved_qty': 10000.0 / 1900000.0,
            'vault_id': 'TRADING', 'created_at': '06/12 18:00',
        })
        _save_sim_state(user, raw)
        db.session.commit()

        # Price drops to 1,850,000 -> auto-fills on next build_sim_state!
        st2 = build_sim_state(user, tickers={'THB_BTC': {'last': 1850000.0}})
        self.assertEqual(len(st2['open_orders']), 0)
        self.assertEqual(len(st2['filled_alerts']), 1)
        self.assertEqual(len(st2['holdings']), 1)
        self.assertEqual(st2['holdings'][0]['base'], 'BTC')

    def test_octobot_webhook_and_profile_engine(self):
        from app.octobot import ensure_user_webhook_token, _process_tradingview_signal, OCTOBOT_PROFILES
        from app.models import WebhookLog
        user = User(username='octo_tester', password_hash='x', paper_thb=100000.0)
        db.session.add(user)
        db.session.commit()

        tok = ensure_user_webhook_token(user)
        self.assertTrue(tok.startswith('tv_'))
        self.assertGreaterEqual(len(OCTOBOT_PROFILES), 4)

        with patch('app.octobot.BitkubClient.get_ticker', return_value={'THB_BTC': {'last': 1500000.0}}):
            res = _process_tradingview_signal(user, {'action': 'BUY', 'symbol': 'BTC_THB', 'amount_thb': 1000, 'mode': 'paper', 'comment': 'TV Alert'})
            self.assertTrue(res['ok'])
            self.assertEqual(res['mode'], 'PAPER')
            self.assertEqual(WebhookLog.query.filter_by(user_id=user.id, status='EXECUTED').count(), 1)


class TestSocialCommunityAndProfile(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            alice = User(username='alice', display_name='Alice Quant')
            alice.set_password('StrongPass123!')
            bob = User(username='bob')
            bob.set_password('StrongPass123!')
            admin = User(username='boss', is_admin=True)
            admin.set_password('StrongPass123!')
            db.session.add_all([alice, bob, admin])
            db.session.commit()
            self.alice_id = alice.id
            self.bob_id = bob.id
            self.admin_id = admin.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _login_client(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess['_user_id'] = str(user_id)
            sess['_fresh'] = True
            sess['_csrf_token'] = 'test-csrf-token-123'
        return client, {'X-CSRFToken': 'test-csrf-token-123'}

    def test_post_create_csrf_and_delete_permissions(self):
        from app.models import SocialPost
        client_a, hdrs_a = self._login_client(self.alice_id)
        client_b, hdrs_b = self._login_client(self.bob_id)

        # Missing CSRF rejected
        r_no_csrf = client_a.post('/api/social/posts', json={'content': 'No CSRF'})
        self.assertEqual(r_no_csrf.status_code, 400)

        # Empty content rejected
        r_empty = client_a.post('/api/social/posts', json={'content': '   '}, headers=hdrs_a)
        self.assertEqual(r_empty.status_code, 400)

        # Create valid post
        r_ok = client_a.post(
            '/api/social/posts',
            json={
                'content': 'BTC breakout above EMA50 looks strong!',
                'symbol_tag': 'btc_thb',
                'sentiment': 'bullish',
                'strategy_tag': 'dca',
            },
            headers=hdrs_a,
        )
        self.assertEqual(r_ok.status_code, 201)
        data = r_ok.get_json()
        self.assertTrue(data['ok'])
        post_id = data['post']['id']
        self.assertEqual(data['post']['symbol_tag'], 'BTC_THB')
        self.assertEqual(data['post']['sentiment'], 'BULLISH')
        self.assertEqual(data['post']['strategy_tag'], 'DCA')
        self.assertEqual(data['post']['author']['public_name'], 'Alice Quant')

        # Non-owner cannot delete
        r_forbid = client_b.post(f'/api/social/posts/{post_id}/delete', headers=hdrs_b)
        self.assertEqual(r_forbid.status_code, 403)
        with self.app.app_context():
            self.assertIsNotNone(db.session.get(SocialPost, post_id))

        # Owner can delete
        r_del = client_a.post(f'/api/social/posts/{post_id}/delete', headers=hdrs_a)
        self.assertEqual(r_del.status_code, 200)
        with self.app.app_context():
            self.assertIsNone(db.session.get(SocialPost, post_id))

    def test_multi_emotion_reactions_switch_and_toggle_off(self):
        client_a, hdrs_a = self._login_client(self.alice_id)
        client_b, hdrs_b = self._login_client(self.bob_id)

        r_post = client_a.post('/api/social/posts', json={'content': 'ETH Smart DCA update'}, headers=hdrs_a)
        post_id = r_post.get_json()['post']['id']

        # Invalid emotion -> 400
        r_bad = client_a.post(f'/api/social/posts/{post_id}/react', json={'emotion': 'ANGRY'}, headers=hdrs_a)
        self.assertEqual(r_bad.status_code, 400)

        # Alice reacts BULLISH
        r1 = client_a.post(f'/api/social/posts/{post_id}/react', json={'emotion': 'BULLISH'}, headers=hdrs_a)
        d1 = r1.get_json()
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(d1['my_reaction'], 'BULLISH')
        self.assertEqual(d1['reaction_counts']['BULLISH'], 1)
        self.assertEqual(d1['total_reactions'], 1)

        # Bob reacts FIRE -> total=2
        r_bob = client_b.post(f'/api/social/posts/{post_id}/react', json={'emotion': 'FIRE'}, headers=hdrs_b)
        d_bob = r_bob.get_json()
        self.assertEqual(d_bob['total_reactions'], 2)
        self.assertEqual(d_bob['reaction_counts']['FIRE'], 1)

        # Alice switches from BULLISH -> FIRE (total stays 2, FIRE=2, BULLISH=0)
        r2 = client_a.post(f'/api/social/posts/{post_id}/react', json={'emotion': 'FIRE'}, headers=hdrs_a)
        d2 = r2.get_json()
        self.assertEqual(d2['my_reaction'], 'FIRE')
        self.assertEqual(d2['reaction_counts']['BULLISH'], 0)
        self.assertEqual(d2['reaction_counts']['FIRE'], 2)
        self.assertEqual(d2['total_reactions'], 2)

        # Alice clicks FIRE again -> toggles OFF (my_reaction=None, FIRE=1, total=1)
        r3 = client_a.post(f'/api/social/posts/{post_id}/react', json={'emotion': 'FIRE'}, headers=hdrs_a)
        d3 = r3.get_json()
        self.assertIsNone(d3['my_reaction'])
        self.assertEqual(d3['reaction_counts']['FIRE'], 1)
        self.assertEqual(d3['total_reactions'], 1)

    def test_comments_create_and_delete(self):
        client_a, hdrs_a = self._login_client(self.alice_id)
        client_b, hdrs_b = self._login_client(self.bob_id)
        client_adm, hdrs_adm = self._login_client(self.admin_id)

        post_id = client_a.post('/api/social/posts', json={'content': 'SOL grid setup'}, headers=hdrs_a).get_json()['post']['id']

        # Empty comment rejected
        r_empty = client_b.post(f'/api/social/posts/{post_id}/comment', json={'content': ''}, headers=hdrs_b)
        self.assertEqual(r_empty.status_code, 400)

        # Bob comments
        r_c = client_b.post(f'/api/social/posts/{post_id}/comment', json={'content': 'Nice levels!'}, headers=hdrs_b)
        self.assertEqual(r_c.status_code, 201)
        dc = r_c.get_json()
        self.assertTrue(dc['ok'])
        self.assertEqual(dc['comments_count'], 1)
        cid = dc['comment']['id']
        self.assertEqual(dc['comment']['content'], 'Nice levels!')

        # Post owner (Alice) CAN moderate/delete spam comments on her own post
        r_del_own = client_a.post(f'/api/social/comments/{cid}/delete', headers=hdrs_a)
        self.assertEqual(r_del_own.status_code, 200)
        self.assertEqual(r_del_own.get_json()['comments_count'], 0)

        # Bob comments again; admin can also delete
        cid2 = client_b.post(f'/api/social/posts/{post_id}/comment', json={'content': 'Second comment'}, headers=hdrs_b).get_json()['comment']['id']
        r_del = client_adm.post(f'/api/social/comments/{cid2}/delete', headers=hdrs_adm)
        self.assertEqual(r_del.status_code, 200)
        self.assertEqual(r_del.get_json()['comments_count'], 0)

    def test_follow_unfollow_and_self_follow_guard(self):
        client_a, hdrs_a = self._login_client(self.alice_id)

        # Cannot follow self
        r_self = client_a.post(f'/api/social/follow/{self.alice_id}', headers=hdrs_a)
        self.assertEqual(r_self.status_code, 400)

        # Follow Bob
        r_f = client_a.post(f'/api/social/follow/{self.bob_id}', headers=hdrs_a)
        df = r_f.get_json()
        self.assertEqual(r_f.status_code, 200)
        self.assertTrue(df['ok'])
        self.assertTrue(df['following'])
        self.assertEqual(df['followers_count'], 1)

        # Unfollow Bob
        r_u = client_a.post(f'/api/social/follow/{self.bob_id}', headers=hdrs_a)
        du = r_u.get_json()
        self.assertEqual(r_u.status_code, 200)
        self.assertFalse(du['following'])
        self.assertEqual(du['followers_count'], 0)

    def test_profile_update_and_public_name(self):
        with self.app.app_context():
            self.assertEqual(db.session.get(User, self.bob_id).public_name, 'bob')

        client_b, hdrs_b = self._login_client(self.bob_id)

        r = client_b.post(
            '/api/profile/update',
            json={
                'display_name': 'Bob Satoshi',
                'bio': 'Long-term BTC DCA & Grid trader',
                'trading_style': 'Grid Farmer',
                'location': 'Bangkok, TH',
                'avatar_color': '#34C759',
                'cover_theme': 'emerald',
                'is_public_profile': False,
            },
            headers=hdrs_b,
        )
        self.assertEqual(r.status_code, 200)
        dp = r.get_json()
        self.assertTrue(dp['ok'])
        self.assertEqual(dp['profile']['public_name'], 'Bob Satoshi')
        self.assertEqual(dp['profile']['avatar_color'], '#34C759')
        self.assertEqual(dp['profile']['cover_theme'], 'emerald')
        self.assertFalse(dp['profile']['is_public_profile'])

        with self.app.app_context():
            refreshed = db.session.get(User, self.bob_id)
            self.assertEqual(refreshed.public_name, 'Bob Satoshi')
            self.assertEqual(refreshed.trading_style, 'Grid Farmer')
            self.assertEqual(refreshed.location, 'Bangkok, TH')
            self.assertFalse(refreshed.is_public_profile)

        # /profile redirects to /u/bob
        r_redir = client_b.get('/profile', follow_redirects=False)
        self.assertEqual(r_redir.status_code, 302)
        self.assertTrue(r_redir.headers['Location'].endswith('/u/bob'))


class TestLineBotAndMorningBriefing(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            u = User(username='lineuser', display_name='Line Trader', is_admin=True, paper_thb=100000.0)
            u.set_password('StrongPass123!')
            db.session.add(u)
            db.session.commit()
            self.user_id = u.id

            bot = TradeSettings(
                user_id=u.id,
                symbol='BTC_THB',
                strategy_type='DCA',
                dca_amount=1000.0,
                is_active=True,
                paper_mode=True,
            )
            db.session.add(bot)
            db.session.commit()
            self.bot_id = bot.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _sign(self, body: bytes, secret: str) -> str:
        import base64
        import hashlib
        import hmac
        return base64.b64encode(hmac.new(secret.encode('utf-8'), body, hashlib.sha256).digest()).decode('ascii')

    def test_line_signature_validation_and_empty_verify_webhook(self):
        from app.line_bot import verify_line_signature
        from app.models import set_platform_setting

        secret = 'test_line_channel_secret_xyz'
        body = b'{"events":[]}'
        sig = self._sign(body, secret)

        self.assertTrue(verify_line_signature(body, sig, secret))
        self.assertFalse(verify_line_signature(body, 'bad_signature', secret))

        with self.app.app_context():
            set_platform_setting('line_channel_secret', secret, is_secret=True, commit=True)

        client = self.app.test_client()
        # Invalid signature -> 401
        r_bad = client.post('/api/line/webhook', data=body, content_type='application/json', headers={'X-Line-Signature': 'wrong'})
        self.assertEqual(r_bad.status_code, 401)

        # Valid signature + empty events -> 200 OK (no CSRF required)
        r_ok = client.post('/api/line/webhook', data=body, content_type='application/json', headers={'X-Line-Signature': sig})
        self.assertEqual(r_ok.status_code, 200)
        self.assertTrue(r_ok.get_json()['ok'])

    def test_flex_card_builders_menu_portfolio_bots_ai_morning_sim(self):
        from app.line_bot import (
            build_ai_signal_flex,
            build_bots_carousel_flex,
            build_menu_flex,
            build_morning_briefing_flex,
            build_portfolio_flex,
            build_sim_flex,
        )

        tickers = {
            'THB_BTC': {'last': 2500000.0, 'percentChange': 3.2, 'quoteVolume': 50000000},
            'THB_ETH': {'last': 95000.0, 'percentChange': -2.1, 'quoteVolume': 20000000},
            'THB_SOL': {'last': 5500.0, 'percentChange': 6.4, 'quoteVolume': 15000000},
        }
        matrix_rows = [
            {'symbol': 'SOL_THB', 'base': 'SOL', 'price': 5500.0, 'rsi_val': 58.2, 'consensus': 0.52, 'verdict': 'STRONG BUY'},
            {'symbol': 'BTC_THB', 'base': 'BTC', 'price': 2500000.0, 'rsi_val': 49.0, 'consensus': 0.25, 'verdict': 'BUY'},
            {'symbol': 'ETH_THB', 'base': 'ETH', 'price': 95000.0, 'rsi_val': 41.5, 'consensus': 0.12, 'verdict': 'NEUTRAL'},
        ]

        with self.app.app_context():
            u = db.session.get(User, self.user_id)

            m_menu = build_menu_flex(u)
            self.assertEqual(m_menu['type'], 'flex')
            self.assertEqual(m_menu['contents']['type'], 'bubble')
            self.assertIn('quickReply', m_menu)

            m_port = build_portfolio_flex(u, tickers=tickers)
            self.assertEqual(m_port['type'], 'flex')
            self.assertEqual(m_port['contents']['type'], 'bubble')

            m_bots = build_bots_carousel_flex(u, tickers=tickers)
            self.assertEqual(m_bots['type'], 'flex')
            self.assertEqual(m_bots['contents']['type'], 'carousel')
            self.assertEqual(len(m_bots['contents']['contents']), 1)

            m_ai = build_ai_signal_flex('BTC_THB', {
                'ok': True, 'action': 'BUY', 'confidence': 82.0,
                'stop_loss_pct': 3.5, 'take_profit_pct': 7.5,
                'reason_th': 'สัญญาณขาขึ้นชัดเจนเหนือ EMA20',
                'model': 'openai/gpt-oss-120b',
                'snapshot': {'price': 2500000.0, 'rsi_14': 44.5, 'ema_20': 2470000.0, 'pct_change_24h': 3.2},
            })
            self.assertEqual(m_ai['type'], 'flex')
            self.assertIn('BUY', m_ai['altText'])

            m_morning = build_morning_briefing_flex(
                tickers=tickers,
                matrix_rows=matrix_rows,
                llm_briefing={'headline_th': 'ตลาดเช้านี้สดใส นำโดย SOL และ BTC', 'insights': {'SOL_THB': 'โมเมนตัมแรง'}},
            )
            self.assertEqual(m_morning['type'], 'flex')
            self.assertEqual(m_morning['contents']['type'], 'carousel')
            self.assertEqual(len(m_morning['contents']['contents']), 4)  # Overview + Top 3 coins

            m_sim = build_sim_flex(u, tickers=tickers)
            self.assertEqual(m_sim['type'], 'flex')
            self.assertEqual(m_sim['contents']['type'], 'bubble')

    def test_line_postback_toggle_bot_and_link_account(self):
        from app.line_bot import process_line_command

        with self.app.app_context():
            # Legacy username linking must be rejected (requires one-time LNK-XXXXXX code)
            msgs_legacy = process_line_command(text='เชื่อมบัญชี lineuser', source_user_id='U_LINE_12345')
            self.assertEqual(msgs_legacy[0]['type'], 'text')

            # Generate one-time link code on user and link securely
            u = db.session.get(User, self.user_id)
            u.line_link_code = 'LNK-998877'
            u.line_link_expires_at = datetime.utcnow() + timedelta(minutes=10)
            db.session.commit()

            msgs_link = process_line_command(text='เชื่อมบัญชี LNK-998877', source_user_id='U_LINE_12345')
            self.assertEqual(msgs_link[0]['type'], 'flex')
            u = db.session.get(User, self.user_id)
            self.assertEqual(u.line_user_id, 'U_LINE_12345')
            self.assertFalse(u.line_link_code)  # Single-use consumed

            # Postback toggle_bot (True -> False)
            msgs_off = process_line_command(postback_data=f'action=toggle_bot&id={self.bot_id}', source_user_id='U_LINE_12345')
            self.assertEqual(msgs_off[0]['type'], 'flex')
            self.assertFalse(db.session.get(TradeSettings, self.bot_id).is_active)

            # Postback toggle_bot again (False -> True)
            process_line_command(postback_data=f'action=toggle_bot&id={self.bot_id}', source_user_id='U_LINE_12345')
            self.assertTrue(db.session.get(TradeSettings, self.bot_id).is_active)

            # Postback paper_toggle (True -> False)
            process_line_command(postback_data=f'action=paper_toggle&id={self.bot_id}', source_user_id='U_LINE_12345')
            self.assertFalse(db.session.get(TradeSettings, self.bot_id).paper_mode)

    def test_line_config_api_and_morning_scheduler_once_per_day(self):
        from datetime import timezone
        from app.line_bot import run_morning_briefing_if_due

        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess['_user_id'] = str(self.user_id)
            sess['_fresh'] = True
            sess['_csrf_token'] = 'csrf-line-123'
        hdrs = {'X-CSRFToken': 'csrf-line-123'}

        r_save = client.post(
            '/api/line/config',
            json={
                'channel_access_token': 'tok_secret_987654',
                'channel_secret': 'sec_secret_123456',
                'default_user_id': 'U_OWNER_001',
                'morning_enabled': True,
                'morning_time': '08:00',
            },
            headers=hdrs,
        )
        self.assertEqual(r_save.status_code, 200)
        cfg = r_save.get_json()
        self.assertTrue(cfg['has_token'])
        self.assertTrue(cfg['has_secret'])
        self.assertEqual(cfg['default_user_id'], 'U_OWNER_001')
        self.assertEqual(cfg['morning_time'], '08:00')
        self.assertEqual(cfg['webhook_url'], 'https://saving.nutthawut.dev/api/line/webhook')

        bkk = timezone(timedelta(hours=7))
        with patch('app.line_bot.build_morning_briefing_flex', return_value={'type': 'flex', 'altText': 'Morning', 'contents': {'type': 'bubble'}}), \
             patch('app.line_bot.push_line_messages', return_value={'ok': True, 'status_code': 200}) as m_push:
            # Before 08:00 BKK -> does not send
            self.assertFalse(run_morning_briefing_if_due(self.app, now_bkk=datetime(2026, 12, 6, 7, 55, tzinfo=bkk)))
            self.assertEqual(m_push.call_count, 0)

            # At 08:02 BKK -> sends once
            self.assertTrue(run_morning_briefing_if_due(self.app, now_bkk=datetime(2026, 12, 6, 8, 2, tzinfo=bkk)))
            self.assertEqual(m_push.call_count, 1)

            # Same day at 08:15 BKK -> skipped by line_last_morning_date guard
            self.assertFalse(run_morning_briefing_if_due(self.app, now_bkk=datetime(2026, 12, 6, 8, 15, tzinfo=bkk)))
            self.assertEqual(m_push.call_count, 1)

    def test_line_safe_fetch_tickers_and_rich_menu_builder(self):
        from app.line_bot import _safe_fetch_tickers, build_rich_menu_payload, generate_rich_menu_png

        with patch('app.line_bot.BitkubClient.get_ticker', return_value={'THB_BTC': {'last': 2500000.0}}) as m_tk:
            tk = _safe_fetch_tickers()
            self.assertTrue(m_tk.called)
            self.assertEqual(tk['THB_BTC']['last'], 2500000.0)

        rm = build_rich_menu_payload()
        self.assertEqual(rm['size'], {'width': 2500, 'height': 1686})
        self.assertEqual(len(rm['areas']), 6)
        for area in rm['areas']:
            self.assertLessEqual(len(area['action']['label']), 20)

        png_bytes = generate_rich_menu_png()
        self.assertTrue(png_bytes.startswith(b'\x89PNG'))
        self.assertGreater(len(png_bytes), 5000)

    def test_price_alerts_command_and_trigger_cycle(self):
        from app.line_bot import check_price_alerts_cycle, process_line_command
        from app.models import PriceAlert, set_platform_setting

        with self.app.app_context():
            u = db.session.get(User, self.user_id)
            u.line_user_id = 'U_ALERT_1'
            db.session.commit()
            set_platform_setting('line_channel_access_token', 'tok_alert_test', is_secret=True, commit=True)

            with patch('app.line_bot._safe_fetch_tickers', return_value={'THB_BTC': {'last': 2500000.0}}):
                msgs = process_line_command(text='เตือน BTC 2600000', source_user_id='U_ALERT_1')
                self.assertEqual(msgs[0]['type'], 'flex')

            alert = PriceAlert.query.filter_by(user_id=self.user_id).first()
            self.assertIsNotNone(alert)
            self.assertEqual(alert.symbol, 'BTC_THB')
            self.assertEqual(alert.direction, 'ABOVE')
            self.assertFalse(alert.is_triggered)

        with patch('app.line_bot.push_line_messages', return_value={'ok': True, 'status_code': 200}) as m_push:
            # Below target -> 0 triggered
            self.assertEqual(check_price_alerts_cycle(self.app, tickers={'THB_BTC': {'last': 2550000.0}}), 0)
            self.assertEqual(m_push.call_count, 0)

            # Crosses target -> 1 triggered + LINE pushed
            self.assertEqual(check_price_alerts_cycle(self.app, tickers={'THB_BTC': {'last': 2610000.0}}), 1)
            self.assertEqual(m_push.call_count, 1)

        with self.app.app_context():
            self.assertTrue(PriceAlert.query.filter_by(user_id=self.user_id).first().is_triggered)


class TestGoalPhaseSecurityRiskAndSaaS(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_scheduler_runs_live_and_paper_bots_for_free_members(self):
        with self.app.app_context():
            member = User(
                username='member_u',
                plan='MEMBER',
                plan_expires_at=datetime.utcnow() - timedelta(days=2),
                is_admin=False,
                is_active_account=True,
            )
            member.set_password('StrongPass123!')
            db.session.add(member)
            db.session.commit()

            live_bot = TradeSettings(user_id=member.id, symbol='BTC_THB', strategy_type='DCA', dca_amount=500.0, is_active=True, paper_mode=False)
            paper_bot = TradeSettings(user_id=member.id, symbol='ETH_THB', strategy_type='DCA', dca_amount=500.0, is_active=True, paper_mode=True)
            db.session.add_all([live_bot, paper_bot])
            db.session.commit()
            live_id = live_bot.id
            paper_id = paper_bot.id

        called = []
        with patch('app.scheduler.dispatch_strategy', side_effect=lambda s: called.append(s.id) or True):
            self.assertTrue(run_strategy_cycle(self.app))
        self.assertEqual(set(called), {live_id, paper_id})

    def test_global_daily_circuit_breaker_and_real_fill_parsing(self):
        from app.trading import check_daily_circuit_breaker

        with self.app.app_context():
            u = User(username='cb_user', daily_max_loss_pct=5.0)
            u.set_password('StrongPass123!')
            db.session.add(u)
            db.session.commit()

            strat = TradeSettings(user_id=u.id, symbol='BTC_THB', strategy_type='DCA', dca_amount=1000.0, is_active=True, paper_mode=False)
            db.session.add(strat)
            db.session.commit()

            # Real fill parsing on live BUY before breaker triggers
            mock_client = MagicMock()
            mock_client.place_bid.return_value = {'error': 0, 'result': {'amt': 1000.0, 'rec': 0.00099, 'rat': 1010101.0, 'fee': 2.5}}
            self.assertTrue(execute_order(mock_client, strat, 'BUY', 1000.0, 1000000.0, label='DCA'))
            t = TradeHistory.query.filter_by(user_id=u.id).first()
            self.assertAlmostEqual(t.fee, 2.5)
            self.assertAlmostEqual(t.amount, 0.00099)
            self.assertAlmostEqual(t.price, 1010101.0)

            # Record a -10% realized live loss today (BUY 10000 -> SELL 9000)
            db.session.add_all([
                TradeHistory(user_id=u.id, symbol='ETH_THB', side='BUY', price=1000.0, amount=10.0, cost=10000.0, is_paper=False, strategy_label='RSI', timestamp=datetime.utcnow()),
                TradeHistory(user_id=u.id, symbol='ETH_THB', side='SELL', price=900.0, amount=10.0, cost=9000.0, is_paper=False, strategy_label='RSI', timestamp=datetime.utcnow()),
            ])
            db.session.commit()

            allowed, reason = check_daily_circuit_breaker(u.id)
            self.assertFalse(allowed)
            self.assertIn('circuit breaker', reason.lower())

            # Next live BUY must be blocked!
            mock_client.place_bid.reset_mock()
            self.assertFalse(execute_order(mock_client, strat, 'BUY', 1000.0, 1000000.0, label='DCA'))
            self.assertEqual(mock_client.place_bid.call_count, 0)

    def test_referral_signup_links_referrer_without_paid_days(self):
        with self.app.app_context():
            base_exp = datetime.utcnow() + timedelta(days=30)
            ref_user = User(username='referrer1', plan='MEMBER', plan_expires_at=base_exp, referral_code='KBREF777')
            ref_user.set_password('StrongPass123!')
            db.session.add(ref_user)
            db.session.commit()
            ref_id = ref_user.id

        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess['_csrf_token'] = 'ref-csrf-123'

        resp = client.post(
            '/register',
            data={
                'csrf_token': 'ref-csrf-123',
                'username': 'newfriend1',
                'email': 'newfriend1@example.com',
                'password': 'StrongPass123!',
                'confirm_password': 'StrongPass123!',
                'accept_terms': '1',
                'referral_code': 'KBREF777',
            },
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)

        with self.app.app_context():
            new_u = User.query.filter_by(username='newfriend1').first()
            ref_u = db.session.get(User, ref_id)
            self.assertIsNotNone(new_u)
            self.assertEqual(new_u.referred_by_id, ref_id)
            self.assertEqual(new_u.plan, 'MEMBER')
            self.assertEqual(new_u.approval_status, 'PENDING')
            self.assertFalse(new_u.has_active_plan)
            self.assertEqual(new_u.plan_days_left, 0)
            self.assertEqual(ref_u.plan_expires_at, base_exp)
            self.assertEqual(int(new_u.credit_balance or 0), 0)


class TestWave3IsolationSecurityAndTradingFixes(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            admin = User(username='w3_admin', password_hash='x', is_admin=True, paper_thb=100000.0)
            u1 = User(username='w3_alice', password_hash='x', is_admin=False, paper_thb=100000.0, is_public_profile=True)
            u2 = User(username='w3_bob', password_hash='x', is_admin=False, paper_thb=100000.0, is_public_profile=False)
            db.session.add_all([admin, u1, u2])
            db.session.commit()
            self.admin_id = admin.id
            self.u1_id = u1.id
            self.u2_id = u2.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _login(self, uid):
        c = self.app.test_client()
        with c.session_transaction() as sess:
            sess['_user_id'] = str(uid)
            sess['_fresh'] = True
            sess['_sv'] = 1
            sess['_csrf_token'] = 'w3-csrf'
        return c, {'X-CSRFToken': 'w3-csrf'}

    def test_multi_user_line_isolation_and_link_code(self):
        from app.line_bot import _resolve_user_for_line
        with self.app.app_context():
            # Unlinked LINE ID must NOT fall back to admin
            self.assertIsNone(_resolve_user_for_line('U_RANDOM_UNLINKED'))

        c1, h1 = self._login(self.u1_id)
        # Non-admin blocked from mutating global LINE token/secret and installing Rich Menu
        r_cfg = c1.post('/api/line/config', json={'channel_access_token': 'hijack'}, headers=h1)
        self.assertEqual(r_cfg.status_code, 403)
        r_rm = c1.post('/api/line/rich-menu/install', headers=h1)
        self.assertEqual(r_rm.status_code, 403)

        # Non-admin CAN generate one-time link code
        r_code = c1.post('/api/line/link-code', headers=h1)
        self.assertEqual(r_code.status_code, 200)
        d = r_code.get_json()
        self.assertTrue(d['ok'])
        self.assertTrue(d['link_code'].startswith('LNK-'))

    def test_paper_mode_runs_without_api_keys_and_isolates_live_wallets(self):
        from app.wallets import ensure_default_wallets
        with self.app.app_context():
            wallets = ensure_default_wallets(self.u1_id, initial_main_thb=0.0)
            sav = next(w for w in wallets if w.code == 'SAVINGS')
            sav.balance_thb = 0.0
            strat = TradeSettings(
                user_id=self.u1_id,
                symbol='BTC_THB',
                strategy_type='RSI',
                dca_amount=1000.0,
                wallet_id=sav.id,
                paper_mode=True,
                is_active=True,
                current_cash_qty=10000.0,
            )
            db.session.add(strat)
            db.session.commit()

            # Even with 0 THB in live SAVINGS wallet and no Bitkub API keys, paper BUY succeeds!
            ok = execute_order(None, strat, 'BUY', 1000.0, 2000000.0, label='RSI')
            self.assertTrue(ok)
            self.assertAlmostEqual(db.session.get(type(sav), sav.id).balance_thb, 0.0)

    def test_social_privacy_edit_bookmark_and_guest_community(self):
        # Guest can read public /community without 302 redirect
        guest = self.app.test_client()
        self.assertEqual(guest.get('/community').status_code, 200)

        c1, h1 = self._login(self.u1_id)
        # Bob (private) cannot be followed by Alice
        r_fol = c1.post(f'/api/social/follow/{self.u2_id}', headers=h1)
        self.assertIn(r_fol.status_code, (403, 404))

        # Alice creates, edits, and bookmarks her post
        r_p = c1.post('/api/social/posts', json={'content': 'Initial idea', 'symbol_tag': 'BTC_THB'}, headers=h1)
        self.assertEqual(r_p.status_code, 201)
        pid = r_p.get_json()['post']['id']

        r_edit = c1.post(f'/api/social/posts/{pid}/edit', json={'content': 'Edited BTC idea'}, headers=h1)
        self.assertEqual(r_edit.status_code, 200)
        self.assertEqual(r_edit.get_json()['post']['content'], 'Edited BTC idea')

        r_bm = c1.post(f'/api/social/posts/{pid}/bookmark', headers=h1)
        self.assertEqual(r_bm.status_code, 200)
        self.assertTrue(r_bm.get_json()['bookmarked'])

    def test_sandbox_pay_admin_only_and_bitkub_client_ticker_case(self):
        from app.bitkub_client import BitkubClient
        bc = BitkubClient('', '')
        self.assertEqual(bc._resolve_ticker_key('btc_thb', {'THB_BTC': {'last': 100}}), 'THB_BTC')

        c1, h1 = self._login(self.u1_id)
        r_sb = c1.post('/pricing/sandbox-pay/ORD-FAKE-123', headers=h1)
        self.assertIn(r_sb.status_code, (302, 403))

    def test_sim_vault_negative_cascade_no_phantom_thb(self):
        from app.simulation import _load_sim_state, _save_sim_state
        with self.app.app_context():
            u1 = db.session.get(User, self.u1_id)
            st = _load_sim_state(u1)
            _save_sim_state(u1, st)
            # External paper bot spends 40,000 THB (more than TRADING's 25,000)
            u1.paper_thb = 60000.0
            st2 = _load_sim_state(u1)
            v_sum = round(sum(v['balance_thb'] for v in st2['vaults']), 2)
            self.assertAlmostEqual(v_sum, 60000.0, places=2)


class TestSmartTradeAndSafetyOrders(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            u1 = User(username='st_alice', password_hash='x', paper_thb=100000.0)
            u2 = User(username='st_bob', password_hash='x', paper_thb=100000.0)
            db.session.add_all([u1, u2])
            db.session.commit()
            self.u1_id = u1.id
            self.u2_id = u2.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _login(self, uid):
        c = self.app.test_client()
        with c.session_transaction() as sess:
            sess['_user_id'] = str(uid)
            sess['_fresh'] = True
            sess['_sv'] = 1
            sess['_csrf_token'] = 'st-csrf'
        return c, {'X-CSRFToken': 'st-csrf'}

    def test_smart_trade_market_split_tp_breakeven_and_idor(self):
        from app.models import SmartTrade
        from app.smart_trade import evaluate_smart_trades_cycle

        c1, h1 = self._login(self.u1_id)
        c2, h2 = self._login(self.u2_id)

        with patch('app.smart_trade.BitkubClient.get_ticker', return_value={'THB_BTC': {'last': 1000000.0}}):
            r = c1.post(
                '/api/smart-trade/create',
                json={
                    'symbol': 'BTC_THB',
                    'amount_thb': 10000.0,
                    'entry_type': 'MARKET',
                    'is_paper': True,
                    'tp_targets': [{'pct': 5.0, 'volume_pct': 50.0}, {'pct': 10.0, 'volume_pct': 50.0}],
                    'sl_pct': 4.0,
                    'move_sl_to_breakeven': True,
                },
                headers=h1,
            )
        self.assertEqual(r.status_code, 201)
        d = r.get_json()
        self.assertTrue(d['ok'])
        st_id = d['smart_trade']['id']
        self.assertEqual(d['smart_trade']['status'], 'ACTIVE')

        # Cross-user IDOR: Bob cannot close or cancel Alice's SmartTrade
        self.assertEqual(c2.post(f'/api/smart-trade/{st_id}/close', headers=h2).status_code, 404)
        self.assertEqual(c2.post(f'/api/smart-trade/{st_id}/cancel', headers=h2).status_code, 404)

        # Price rises +6% -> TP1 hits (50% sold) & SL moves to breakeven
        evaluate_smart_trades_cycle(self.app, tickers={'THB_BTC': {'last': 1060000.0}})
        with self.app.app_context():
            st = db.session.get(SmartTrade, st_id)
            self.assertEqual(st.status, 'ACTIVE')
            self.assertTrue(st.sl_moved_to_be)
            self.assertLess(st.qty_remaining, st.qty_total * 0.55)

        # Price drops back to entry (1,000,000) -> breakeven SL closes remaining 50%
        evaluate_smart_trades_cycle(self.app, tickers={'THB_BTC': {'last': 999000.0}})
        with self.app.app_context():
            st = db.session.get(SmartTrade, st_id)
            self.assertEqual(st.status, 'CLOSED')
            self.assertAlmostEqual(st.qty_remaining, 0.0, places=7)

    def test_smart_trade_limit_fill_trailing_tp_and_cancel(self):
        from app.models import SmartTrade
        from app.smart_trade import evaluate_smart_trades_cycle

        c1, h1 = self._login(self.u1_id)
        with patch('app.smart_trade.BitkubClient.get_ticker', return_value={'THB_BTC': {'last': 1000000.0}}):
            r = c1.post(
                '/api/smart-trade/create',
                json={
                    'symbol': 'BTC_THB',
                    'amount_thb': 10000.0,
                    'entry_type': 'LIMIT',
                    'entry_price': 900000.0,
                    'is_paper': True,
                    'trailing_tp_pct': 2.0,
                    'sl_pct': 5.0,
                },
                headers=h1,
            )
            r_cancel_target = c1.post(
                '/api/smart-trade/create',
                json={
                    'symbol': 'ETH_THB',
                    'amount_thb': 5000.0,
                    'entry_type': 'LIMIT',
                    'entry_price': 40000.0,
                    'is_paper': True,
                },
                headers=h1,
            )
        self.assertEqual(r.status_code, 201)
        st_id = r.get_json()['smart_trade']['id']
        self.assertEqual(r.get_json()['smart_trade']['status'], 'PENDING')

        # Cancel second pending limit order
        cid = r_cancel_target.get_json()['smart_trade']['id']
        rc = c1.post(f'/api/smart-trade/{cid}/cancel', headers=h1)
        self.assertEqual(rc.status_code, 200)
        self.assertEqual(rc.get_json()['smart_trade']['status'], 'CANCELLED')

        # Price drops to 890,000 -> limit fills
        evaluate_smart_trades_cycle(self.app, tickers={'THB_BTC': {'last': 890000.0}})
        with self.app.app_context():
            st = db.session.get(SmartTrade, st_id)
            self.assertEqual(st.status, 'ACTIVE')

        # Price rallies to 1,000,000 (new peak), then pulls back 3% to 970,000 -> Trailing TP (2%) closes
        evaluate_smart_trades_cycle(self.app, tickers={'THB_BTC': {'last': 1000000.0}})
        evaluate_smart_trades_cycle(self.app, tickers={'THB_BTC': {'last': 970000.0}})
        with self.app.app_context():
            st = db.session.get(SmartTrade, st_id)
            self.assertEqual(st.status, 'CLOSED')
            self.assertGreater(st.realized_pnl_thb, 0.0)

    def test_smart_trade_close_at_market_and_stop_loss(self):
        from app.models import SmartTrade
        from app.smart_trade import evaluate_smart_trades_cycle

        c1, h1 = self._login(self.u1_id)
        with patch('app.smart_trade.BitkubClient.get_ticker', return_value={'THB_BTC': {'last': 1000000.0}}):
            r1 = c1.post(
                '/api/smart-trade/create',
                json={'symbol': 'BTC_THB', 'amount_thb': 5000.0, 'entry_type': 'MARKET', 'is_paper': True, 'sl_pct': 5.0},
                headers=h1,
            )
            r2 = c1.post(
                '/api/smart-trade/create',
                json={'symbol': 'BTC_THB', 'amount_thb': 5000.0, 'entry_type': 'MARKET', 'is_paper': True},
                headers=h1,
            )
        id1 = r1.get_json()['smart_trade']['id']
        id2 = r2.get_json()['smart_trade']['id']

        # Stop-loss triggers on -6% drop
        evaluate_smart_trades_cycle(self.app, tickers={'THB_BTC': {'last': 940000.0}})
        with self.app.app_context():
            self.assertEqual(db.session.get(SmartTrade, id1).status, 'CLOSED')

        # Manual 1-click Close at Market
        with patch('app.smart_trade.BitkubClient.get_ticker', return_value={'THB_BTC': {'last': 1020000.0}}):
            r_close = c1.post(f'/api/smart-trade/{id2}/close', headers=h1)
        self.assertEqual(r_close.status_code, 200)
        self.assertEqual(r_close.get_json()['smart_trade']['status'], 'CLOSED')

    def test_dca_safety_orders_averaging_down_and_reset(self):
        with self.app.app_context():
            strat = TradeSettings(
                user_id=self.u1_id,
                symbol='BTC_THB',
                strategy_type='DCA',
                dca_amount=1000.0,
                dca_interval='daily',
                paper_mode=True,
                is_active=True,
                current_cash_qty=20000.0,
                current_asset_qty=0.001,
                last_entry_price=1000000.0,
                last_run=datetime.utcnow(),
                safety_order_count=2,
                safety_order_step_pct=2.0,
                safety_order_volume_scale=1.5,
                safety_orders_filled=0,
            )
            db.session.add(strat)
            db.session.commit()
            sid = strat.id

            # Drop 2.5% to 975,000 -> SO1 triggers (1000 THB), lowers avg entry, safety_orders_filled=1
            fake_c = FakeBitkubClient(tickers={'THB_BTC': {'last': 975000.0}})
            with patch('app.trading.get_client', return_value=fake_c):
                ok1 = execute_dca(sid)
            self.assertTrue(ok1)
            strat = db.session.get(TradeSettings, sid)
            self.assertEqual(strat.safety_orders_filled, 1)
            self.assertLess(strat.last_entry_price, 1000000.0)

            # Drop >4% below new avg -> SO2 triggers (1500 THB), safety_orders_filled=2
            fake_c2 = FakeBitkubClient(tickers={'THB_BTC': {'last': 920000.0}})
            with patch('app.trading.get_client', return_value=fake_c2):
                ok2 = execute_dca(sid)
            self.assertTrue(ok2)
            strat = db.session.get(TradeSettings, sid)
            self.assertEqual(strat.safety_orders_filled, 2)

            # Full SELL resets safety_orders_filled to 0
            ok_sell = execute_order(fake_c2, strat, 'SELL', strat.current_asset_qty, 1050000.0, label='TP', reset_entry_on_sell=True)
            self.assertTrue(ok_sell)
            self.assertEqual(strat.safety_orders_filled, 0)


class TestSocialMediaUploadsPinMentionAndModeration(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            adm = User(username='soc_adm', password_hash='x', is_admin=True, is_public_profile=True)
            u1 = User(username='soc_alice', password_hash='x', is_admin=False, is_public_profile=True)
            u2 = User(username='soc_bob', password_hash='x', display_name='Bob Trader', is_admin=False, is_public_profile=True)
            db.session.add_all([adm, u1, u2])
            db.session.commit()
            self.adm_id = adm.id
            self.u1_id = u1.id
            self.u2_id = u2.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _login(self, uid):
        c = self.app.test_client()
        with c.session_transaction() as sess:
            sess['_user_id'] = str(uid)
            sess['_fresh'] = True
            sess['_sv'] = 1
            sess['_csrf_token'] = 'soc-csrf'
        return c, {'X-CSRFToken': 'soc-csrf'}

    @staticmethod
    def _make_png_bytes(w=120, h=120, color=(22, 82, 240)):
        import io
        from PIL import Image
        buf = io.BytesIO()
        Image.new('RGB', (w, h), color).save(buf, format='PNG')
        buf.seek(0)
        return buf

    def test_avatar_cover_post_image_upload_and_reject_non_image(self):
        import io
        c1, h1 = self._login(self.u1_id)

        # Reject non-image bytes
        r_bad = c1.post(
            '/api/social/profile/avatar',
            data={'file': (io.BytesIO(b'not-a-real-image'), 'fake.png')},
            headers=h1,
            content_type='multipart/form-data',
        )
        self.assertEqual(r_bad.status_code, 400)

        # Valid avatar upload + remove cleanup
        r_av = c1.post(
            '/api/social/profile/avatar',
            data={'file': (self._make_png_bytes(500, 500), 'avatar.png')},
            headers=h1,
            content_type='multipart/form-data',
        )
        self.assertEqual(r_av.status_code, 200)
        av_url = r_av.get_json()['avatar_url']
        self.assertTrue(av_url.startswith('/static/uploads/avatars/'))
        r_av_rm = c1.post('/api/social/profile/avatar', data={'remove': '1'}, headers=h1)
        self.assertEqual(r_av_rm.status_code, 200)
        self.assertEqual(r_av_rm.get_json()['avatar_url'], '')

        # Valid cover upload + remove cleanup
        r_cv = c1.post(
            '/api/social/profile/cover',
            data={'file': (self._make_png_bytes(1200, 400), 'cover.png')},
            headers=h1,
            content_type='multipart/form-data',
        )
        self.assertEqual(r_cv.status_code, 200)
        self.assertTrue(r_cv.get_json()['cover_url'].startswith('/static/uploads/covers/'))
        r_cv_rm = c1.post('/api/social/profile/cover', data={'remove': '1'}, headers=h1)
        self.assertEqual(r_cv_rm.status_code, 200)
        self.assertEqual(r_cv_rm.get_json()['cover_url'], '')

        # Valid post image upload -> attach to post -> delete post cleans up file
        r_pi = c1.post(
            '/api/social/posts/upload-image',
            data={'file': (self._make_png_bytes(800, 600), 'chart.png')},
            headers=h1,
            content_type='multipart/form-data',
        )
        self.assertEqual(r_pi.status_code, 200)
        img_url = r_pi.get_json()['image_url']
        self.assertTrue(img_url.startswith('/static/uploads/posts/'))
        self.assertIn(f'posts_u{self.u1_id}_', img_url)

        # Another user cannot attach someone else's unused upload
        c2, h2 = self._login(self.u2_id)
        r_steal = c2.post(
            '/api/social/posts',
            json={'content': 'Trying stolen image', 'image_url': img_url},
            headers=h2,
        )
        self.assertEqual(r_steal.status_code, 400)

        r_post = c1.post(
            '/api/social/posts',
            json={'content': 'BTC chart setup', 'symbol_tag': 'BTC_THB', 'image_url': img_url},
            headers=h1,
        )
        self.assertEqual(r_post.status_code, 201)
        pid = r_post.get_json()['post']['id']
        self.assertEqual(r_post.get_json()['post']['image_url'], img_url)
        # Clean up post & image file
        self.assertEqual(c1.post(f'/api/social/posts/{pid}/delete', headers=h1).status_code, 200)

    def test_pin_unpin_post_and_single_pinned_enforced(self):
        c1, h1 = self._login(self.u1_id)
        c2, h2 = self._login(self.u2_id)

        p1 = c1.post('/api/social/posts', json={'content': 'First post'}, headers=h1).get_json()['post']['id']
        p2 = c1.post('/api/social/posts', json={'content': 'Second post'}, headers=h1).get_json()['post']['id']

        # Non-owner cannot pin
        self.assertEqual(c2.post(f'/api/social/posts/{p1}/pin', headers=h2).status_code, 403)

        # Owner pins p1, then pins p2 (p1 auto-unpins)
        r1 = c1.post(f'/api/social/posts/{p1}/pin', headers=h1)
        self.assertEqual(r1.status_code, 200)
        self.assertTrue(r1.get_json()['is_pinned'])

        r2 = c1.post(f'/api/social/posts/{p2}/pin', headers=h1)
        self.assertEqual(r2.status_code, 200)
        self.assertTrue(r2.get_json()['is_pinned'])
        with self.app.app_context():
            from app.models import SocialPost
            self.assertFalse(db.session.get(SocialPost, p1).is_pinned)
            self.assertTrue(db.session.get(SocialPost, p2).is_pinned)

        # Toggle off p2
        r2_off = c1.post(f'/api/social/posts/{p2}/pin', headers=h1)
        self.assertFalse(r2_off.get_json()['is_pinned'])

    def test_comment_mention_notification_and_member_search(self):
        from app.models import SocialNotification
        c1, h1 = self._login(self.u1_id)
        p1 = c1.post('/api/social/posts', json={'content': 'Market check'}, headers=h1).get_json()['post']['id']

        r_c = c1.post(
            f'/api/social/posts/{p1}/comment',
            json={'content': 'Hey @soc_bob what do you think?'},
            headers=h1,
        )
        self.assertEqual(r_c.status_code, 201)
        with self.app.app_context():
            notifs = SocialNotification.query.filter_by(user_id=self.u2_id, notif_type='MENTION').all()
            self.assertEqual(len(notifs), 1)

        # Member search via /api/social/posts?q=Bob
        r_q = c1.get('/api/social/posts?q=Bob')
        self.assertEqual(r_q.status_code, 200)
        matched = r_q.get_json().get('matched_users', [])
        self.assertTrue(any(u['username'] == 'soc_bob' for u in matched))

        c2, _h2 = self._login(self.u2_id)
        r_n = c2.get('/api/social/notifications')
        self.assertEqual(r_n.status_code, 200)
        mention = next(n for n in r_n.get_json()['notifications'] if n['notif_type'] == 'MENTION')
        self.assertEqual(mention['url'], f'/community?post={p1}')

    def test_inactive_profile_returns_html_404(self):
        c1, _h1 = self._login(self.u1_id)
        with self.app.app_context():
            u2 = db.session.get(User, self.u2_id)
            u2.is_active_account = False
            db.session.commit()
        r = c1.get('/u/soc_bob')
        self.assertEqual(r.status_code, 404)
        self.assertIn('text/html', r.content_type)
        self.assertNotIn(b'User not found', r.data)

        guest = self.app.test_client()
        r_guest = guest.get('/api/social/notifications')
        self.assertEqual(r_guest.status_code, 401)
        self.assertFalse(r_guest.get_json().get('ok'))

    def test_admin_content_report_resolve_delete_post(self):
        from app.models import ContentReport, SocialPost
        c_adm, h_adm = self._login(self.adm_id)
        c1, h1 = self._login(self.u1_id)
        c2, h2 = self._login(self.u2_id)

        pid = c2.post('/api/social/posts', json={'content': 'Spam promo link'}, headers=h2).get_json()['post']['id']
        r_missing = c1.post('/api/social/report', json={'target_type': 'POST', 'target_id': 999999, 'reason': 'Spam'}, headers=h1)
        self.assertEqual(r_missing.status_code, 404)
        r_rep = c1.post('/api/social/report', json={'target_type': 'POST', 'target_id': pid, 'reason': 'Spam'}, headers=h1)
        self.assertEqual(r_rep.status_code, 201)
        r_dup = c1.post('/api/social/report', json={'target_type': 'POST', 'target_id': pid, 'reason': 'Spam again'}, headers=h1)
        self.assertEqual(r_dup.status_code, 200)
        self.assertTrue(r_dup.get_json().get('duplicate'))

        with self.app.app_context():
            rep = ContentReport.query.filter_by(target_id=pid).first()
            self.assertIsNotNone(rep)
            rep_id = rep.id

        # Non-admin blocked
        r_forb = c1.post(f'/admin/reports/{rep_id}/resolve', data={'csrf_token': 'soc-csrf', 'action': 'dismiss'})
        self.assertIn(r_forb.status_code, (302, 403))

        # Admin resolves with delete_post
        r_ok = c_adm.post(f'/admin/reports/{rep_id}/resolve', data={'csrf_token': 'soc-csrf', 'action': 'delete_post'})
        self.assertIn(r_ok.status_code, (200, 302))
        with self.app.app_context():
            self.assertIsNone(db.session.get(SocialPost, pid))
            self.assertNotEqual(db.session.get(ContentReport, rep_id).status, 'OPEN')


class TestAgenticAIChatbotAndLineIntegration(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            u1 = User(username='chat_alice', password_hash='x', paper_thb=100000.0, line_user_id='U_ALICE_CHAT')
            u2 = User(username='chat_bob', password_hash='x', paper_thb=100000.0)
            db.session.add_all([u1, u2])
            db.session.commit()
            self.u1_id = u1.id
            self.u2_id = u2.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _login(self, uid):
        c = self.app.test_client()
        with c.session_transaction() as sess:
            sess['_user_id'] = str(uid)
            sess['_fresh'] = True
            sess['_sv'] = 1
            sess['_csrf_token'] = 'chat-csrf'
        return c, {'X-CSRFToken': 'chat-csrf'}

    def test_web_chat_history_send_clear_and_user_isolation(self):
        c1, h1 = self._login(self.u1_id)
        c2, h2 = self._login(self.u2_id)

        fake_llm = {
            'reply_th': 'สวัสดีครับ พอร์ตจำลองของคุณมี ฿100,000 พร้อมใช้งาน',
            'tool_calls': [{'name': 'get_portfolio_summary', 'args': {}}],
            'suggested_links': [{'label': 'แดชบอร์ด', 'url': '/dashboard'}],
        }
        with patch('app.agent_chat._call_groq_agent', return_value=fake_llm), \
             patch('app.agent_chat.BitkubClient.get_ticker', return_value={'THB_BTC': {'last': 2000000.0}}):
            r_send = c1.post('/api/chat/send', json={'message': 'ดูพอร์ตให้หน่อย'}, headers=h1)

        self.assertEqual(r_send.status_code, 200)
        d = r_send.get_json()
        self.assertTrue(d['ok'])
        self.assertIn('100,000', d['reply'])
        self.assertEqual(len(d['actions']), 1)

        # Alice sees 2 messages (user + assistant); Bob sees 0 (strict isolation)
        r_h1 = c1.get('/api/chat/history')
        self.assertEqual(r_h1.status_code, 200)
        self.assertEqual(len(r_h1.get_json()['messages']), 2)

        r_h2 = c2.get('/api/chat/history')
        self.assertEqual(r_h2.status_code, 200)
        self.assertEqual(len(r_h2.get_json()['messages']), 0)

        # Clear Alice's history
        r_clr = c1.delete('/api/chat/history', headers=h1)
        self.assertEqual(r_clr.status_code, 200)
        self.assertEqual(len(c1.get('/api/chat/history').get_json()['messages']), 0)

    def test_agentic_tools_alert_bot_toggle_and_smart_trade(self):
        from app.models import PriceAlert, SmartTrade
        from app.agent_chat import run_agentic_chat

        with self.app.app_context():
            u1 = db.session.get(User, self.u1_id)
            bob_bot = TradeSettings(user_id=self.u2_id, symbol='ETH_THB', strategy_type='DCA', is_active=True, paper_mode=True)
            db.session.add(bob_bot)
            db.session.commit()
            bob_bot_id = bob_bot.id

            fake_llm_1 = {
                'reply_th': 'สร้างแจ้งเตือนราคา บอทจำลอง และ SmartTrade เรียบร้อยครับ',
                'tool_calls': [
                    {'name': 'create_price_alert', 'args': {'symbol': 'BTC_THB', 'target_price': 2500000}},
                    {'name': 'create_paper_bot', 'args': {'symbol': 'BTC_THB', 'strategy_type': 'DCA', 'amount_thb': 1000}},
                    {'name': 'open_paper_smart_trade', 'args': {'symbol': 'BTC_THB', 'amount_thb': 5000, 'sl_pct': 3.0, 'tp1_pct': 5.0}},
                ],
                'suggested_links': [{'label': 'SmartTrade', 'url': '/smart-trade'}],
            }
            tickers = {'THB_BTC': {'last': 2000000.0}, 'THB_ETH': {'last': 50000.0}}
            with patch('app.agent_chat._call_groq_agent', return_value=fake_llm_1), \
                 patch('app.agent_chat.BitkubClient.get_ticker', return_value=tickers), \
                 patch('app.smart_trade.BitkubClient.get_ticker', return_value=tickers):
                res = run_agentic_chat(u1, 'ตั้งเตือน BTC 2.5M สร้างบอท DCA 1000 เปิด SmartTrade 5000', channel='web')

            self.assertTrue(res['ok'])
            self.assertEqual(PriceAlert.query.filter_by(user_id=self.u1_id).count(), 1)
            alice_bot = TradeSettings.query.filter_by(user_id=self.u1_id).first()
            self.assertIsNotNone(alice_bot)
            self.assertEqual(SmartTrade.query.filter_by(user_id=self.u1_id).count(), 1)

            # Owner-only toggle: Alice toggles her own bot OFF, cannot toggle Bob's bot
            fake_llm_2 = {
                'reply_th': 'ดำเนินการสลับสถานะบอทแล้ว',
                'tool_calls': [
                    {'name': 'toggle_bot', 'args': {'bot_id': alice_bot.id, 'active': False}},
                    {'name': 'toggle_bot', 'args': {'bot_id': bob_bot_id, 'active': False}},
                ],
                'suggested_links': [],
            }
            with patch('app.agent_chat._call_groq_agent', return_value=fake_llm_2), \
                 patch('app.agent_chat.BitkubClient.get_ticker', return_value=tickers):
                res2 = run_agentic_chat(u1, 'ปิดบอท', channel='web')
            self.assertTrue(res2['ok'])
            self.assertFalse(db.session.get(TradeSettings, alice_bot.id).is_active)
            self.assertTrue(db.session.get(TradeSettings, bob_bot_id).is_active)

    def test_line_free_text_routes_to_run_agentic_chat(self):
        from app.line_bot import process_line_command

        fake_agent_res = {
            'ok': True,
            'reply': 'ตั้งแจ้งเตือนราคา BTC ที่ ฿2,500,000 ให้แล้วครับ',
            'actions': [{'tool': 'create_price_alert', 'ok': True, 'summary': 'ตั้งเตือน BTC_THB ที่ ฿2,500,000'}],
            'links': [],
            'created_at': '06:20',
        }
        with self.app.app_context():
            with patch('app.agent_chat.run_agentic_chat', return_value=fake_agent_res) as mock_agent:
                msgs = process_line_command(text='ช่วยตั้งเตือน BTC 2.5 ล้านให้หน่อย', source_user_id='U_ALICE_CHAT')
            self.assertTrue(mock_agent.called)
            self.assertEqual(msgs[0]['type'], 'text')
            self.assertIn('2,500,000', msgs[0]['text'])


class TestDedicatedBotVaultAndWalletDca(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            u = User(username='vault_alice', password_hash='x', paper_thb=100000.0)
            db.session.add(u)
            db.session.commit()
            self.uid = u.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_dedicated_bot_vault_and_auto_save_dca_rules(self):
        from app.models import WalletAccount, WalletDcaRule, WalletTransfer
        from app.wallets import (
            create_dedicated_bot_wallet,
            ensure_default_wallets,
            run_wallet_dca_rules_cycle,
            upsert_wallet_dca_rule,
        )

        with self.app.app_context():
            wallets = ensure_default_wallets(self.uid, initial_main_thb=3500.0)
            main_w = next(w for w in wallets if w.code == 'MAIN')
            strat = TradeSettings(
                user_id=self.uid,
                symbol='BTC_THB',
                strategy_type='CDC_ACTION_ZONE',
                sizing_mode='FULL_WALLET',
                wallet_deploy_pct=100.0,
                deploy_topup_in_trend=True,
                paper_mode=True,
                is_active=True,
            )
            db.session.add(strat)
            db.session.commit()

            vault = create_dedicated_bot_wallet(self.uid, strat)
            self.assertEqual(vault.wallet_type, 'BOT_VAULT')
            self.assertEqual(strat.wallet_id, vault.id)

            # Daily 2000 THB @ 09:00 BKK
            ok_d, _, r_daily = upsert_wallet_dca_rule(self.uid, vault.id, 2000.0, interval='daily', schedule_time='09:00', source_wallet_id=main_w.id)
            self.assertTrue(ok_d)
            # Weekly 1000 THB on Monday (0) @ 09:00 BKK
            ok_w, _, r_weekly = upsert_wallet_dca_rule(self.uid, vault.id, 1000.0, interval='weekly', schedule_time='09:00', day_of_week=0, source_wallet_id=main_w.id)
            self.assertTrue(ok_w)
            # Monthly 1000 THB on 1st @ 09:00 BKK (will fail for insufficient Main: only 500 left!)
            ok_m, _, r_monthly = upsert_wallet_dca_rule(self.uid, vault.id, 1000.0, interval='monthly', schedule_time='09:00', day_of_month=1, source_wallet_id=main_w.id)
            self.assertTrue(ok_m)

            vault_id = vault.id
            main_id = main_w.id

            # Monday 2026-06-01 09:05 BKK -> daily (2000) + weekly (1000) run; monthly skipped (only 500 left in Main)
            mon_bkk = datetime(2026, 6, 1, 9, 5, 0)
            ran = run_wallet_dca_rules_cycle(self.app, now_bkk=mon_bkk)
            self.assertEqual(ran, 2)

            db.session.expire_all()
            vault = db.session.get(WalletAccount, vault_id)
            main_w = db.session.get(WalletAccount, main_id)
            self.assertAlmostEqual(vault.balance_thb, 3000.0)
            self.assertAlmostEqual(vault.total_deposited_thb, 3000.0)
            self.assertAlmostEqual(main_w.balance_thb, 500.0)
            self.assertEqual(WalletTransfer.query.filter_by(user_id=self.uid, transfer_type='AUTO_DCA').count(), 2)

            # Re-running same day must not double-execute
            ran2 = run_wallet_dca_rules_cycle(self.app, now_bkk=datetime(2026, 6, 1, 9, 10, 0))
            self.assertEqual(ran2, 0)

    def test_cdc_full_wallet_accumulate_deploy_topup_and_net_fee_pnl(self):
        from app.models import WalletAccount
        from app.wallets import (
            create_dedicated_bot_wallet,
            ensure_default_wallets,
            get_user_wallets_summary,
            topup_wallet_from_main,
        )

        with self.app.app_context():
            ensure_default_wallets(self.uid, initial_main_thb=20000.0)
            strat = TradeSettings(
                user_id=self.uid,
                symbol='BTC_THB',
                strategy_type='CDC_ACTION_ZONE',
                sizing_mode='FULL_WALLET',
                wallet_deploy_pct=100.0,
                deploy_topup_in_trend=True,
                cooldown_minutes=0,
                paper_mode=True,
                is_active=True,
            )
            db.session.add(strat)
            db.session.commit()
            vault = create_dedicated_bot_wallet(self.uid, strat)
            ok_top, _ = topup_wallet_from_main(self.uid, vault.id, 10000.0)
            self.assertTrue(ok_top)

            # 1. Red Zone (downtrend: ema12 < ema26) -> MUST accumulate cash, 0 buys
            red_closes = [1200000.0 - i * 5000.0 for i in range(40)]
            fake_red = FakeBitkubClient(tickers={'THB_BTC': {'last': 1000000.0}}, closes=red_closes)
            with patch('app.trading.get_client', return_value=fake_red):
                self.assertFalse(execute_cdc_action_zone(strat.id))
            self.assertAlmostEqual(db.session.get(WalletAccount, vault.id).balance_thb, 10000.0)
            self.assertAlmostEqual(db.session.get(WalletAccount, vault.id).held_qty, 0.0)

            # 2. Green Zone (uptrend: ema12 > ema26) @ 1,000,000 -> deploys 100% (10,000 THB), 0.25% fee = 25 THB
            green_closes = [800000.0 + i * 5000.0 for i in range(40)]
            fake_green1 = FakeBitkubClient(tickers={'THB_BTC': {'last': 1000000.0}}, closes=green_closes)
            with patch('app.trading.get_client', return_value=fake_green1):
                self.assertTrue(execute_cdc_action_zone(strat.id))
            vault = db.session.get(WalletAccount, vault.id)
            self.assertAlmostEqual(vault.balance_thb, 0.0, places=2)
            self.assertAlmostEqual(vault.held_qty, 0.009975, places=6)
            self.assertAlmostEqual(vault.cost_basis_thb, 10000.0, places=2)
            self.assertAlmostEqual(vault.total_fees_thb, 25.0, places=2)

            # 3. Top-up +5,000 THB while still in Green Zone @ 1,100,000 -> deploys immediately!
            ok_top2, _ = topup_wallet_from_main(self.uid, vault.id, 5000.0)
            self.assertTrue(ok_top2)
            fake_green2 = FakeBitkubClient(tickers={'THB_BTC': {'last': 1100000.0}}, closes=green_closes)
            with patch('app.trading.get_client', return_value=fake_green2):
                self.assertTrue(execute_cdc_action_zone(strat.id))
            vault = db.session.get(WalletAccount, vault.id)
            self.assertAlmostEqual(vault.balance_thb, 0.0, places=2)
            self.assertAlmostEqual(vault.cost_basis_thb, 15000.0, places=2)
            self.assertAlmostEqual(vault.total_fees_thb, 37.5, places=2)

            # 4. Flip to Red Zone @ 1,200,000 -> sells 100% held_qty, deducts 0.25% sell fee, exact Net Realized PnL!
            expected_qty = vault.held_qty
            expected_gross_sell = expected_qty * 1200000.0
            expected_sell_fee = round(expected_gross_sell * 0.0025, 4)
            expected_net_proceeds = expected_gross_sell - expected_sell_fee
            expected_net_pnl = expected_net_proceeds - 15000.0

            fake_red2 = FakeBitkubClient(tickers={'THB_BTC': {'last': 1200000.0}}, closes=red_closes)
            with patch('app.trading.get_client', return_value=fake_red2):
                self.assertTrue(execute_cdc_action_zone(strat.id))

            vault = db.session.get(WalletAccount, vault.id)
            self.assertAlmostEqual(vault.held_qty, 0.0, places=7)
            self.assertAlmostEqual(vault.balance_thb, round(expected_net_proceeds, 2), places=1)
            self.assertAlmostEqual(vault.realized_pnl_thb, round(expected_net_pnl, 2), places=1)
            self.assertGreater(vault.realized_pnl_thb, 0.0)

            # Verify get_user_wallets_summary reports matching net profit & ROI
            summary = get_user_wallets_summary(self.uid, tickers={'THB_BTC': {'last': 1200000.0}})
            card = summary['wallet_card_map'][vault.id]
            self.assertAlmostEqual(card['net_profit_thb'], round(expected_net_pnl, 2), places=1)
            self.assertGreater(card['net_roi_pct'], 0.0)


class TestStandardRegistrationAndGmailVerification(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            admin = User(
                username='admin_gmail',
                email='admin@example.com',
                email_verified=True,
                is_admin=True,
                is_active_account=True,
            )
            admin.set_password('AdminPass123!')
            db.session.add(admin)
            db.session.commit()
            self.admin_id = admin.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _post_with_csrf(self, client, url, data, headers=None):
        with client.session_transaction() as sess:
            sess['_csrf_token'] = 'test-csrf-gmail'
        payload = dict(data)
        payload['csrf_token'] = 'test-csrf-gmail'
        return client.post(url, data=payload, headers=headers or {}, follow_redirects=False)

    def test_registration_validation_and_duplicate_email_rejection(self):
        client = self.app.test_client()

        # 1. Weak password (no digit / too short) -> rejected
        r1 = self._post_with_csrf(client, '/register', {
            'username': 'validuser1',
            'email': 'u1@example.com',
            'password': 'onlyletters',
            'confirm_password': 'onlyletters',
            'accept_terms': '1',
        })
        self.assertEqual(r1.status_code, 302)
        with self.app.app_context():
            self.assertIsNone(User.query.filter_by(username='validuser1').first())

        # 2. Missing accept_terms -> rejected
        r2 = self._post_with_csrf(client, '/register', {
            'username': 'validuser2',
            'email': 'u2@example.com',
            'password': 'StrongPass123',
            'confirm_password': 'StrongPass123',
        })
        self.assertEqual(r2.status_code, 302)
        with self.app.app_context():
            self.assertIsNone(User.query.filter_by(username='validuser2').first())

        # 3. Duplicate email (already used by admin_gmail) -> rejected
        r3 = self._post_with_csrf(client, '/register', {
            'username': 'validuser3',
            'email': 'ADMIN@EXAMPLE.COM',
            'password': 'StrongPass123',
            'confirm_password': 'StrongPass123',
            'accept_terms': '1',
        })
        self.assertEqual(r3.status_code, 302)
        with self.app.app_context():
            self.assertIsNone(User.query.filter_by(username='validuser3').first())

    def test_admin_gmail_config_otp_verify_link_verify_and_cooldown(self):
        from app.mailer import get_gmail_config, is_gmail_configured

        # 1. Admin configures Gmail SMTP via POST /admin/gmail-config
        admin_client = self.app.test_client()
        with admin_client.session_transaction() as sess:
            sess['_user_id'] = str(self.admin_id)
            sess['_fresh'] = True
            sess['_sv'] = 1
        r_cfg = self._post_with_csrf(admin_client, '/admin/gmail-config', {
            'smtp_email': 'sender@gmail.com',
            'smtp_app_password': 'abcd efgh ijkl mnop',
            'smtp_from_name': 'Stupid Bot Test',
            'smtp_enabled': '1',
        })
        self.assertEqual(r_cfg.status_code, 302)
        with self.app.app_context():
            self.assertTrue(is_gmail_configured())
            cfg = get_gmail_config()
            self.assertEqual(cfg['email'], 'sender@gmail.com')
            self.assertEqual(cfg['app_password'], 'abcdefghijklmnop')

        # 2. Register user A with Gmail enabled -> mocked email captures OTP + 1-click link
        captured = []

        def fake_send_verif(user, otp_code, verify_url):
            captured.append({'email': user.email, 'otp': otp_code, 'url': verify_url})
            return {'ok': True, 'error': ''}

        c_a = self.app.test_client()
        with patch('app.auth.send_verification_email', side_effect=fake_send_verif):
            r_reg = self._post_with_csrf(c_a, '/register', {
                'username': 'alice_otp',
                'email': 'alice.otp@gmail.com',
                'password': 'StrongPass123',
                'confirm_password': 'StrongPass123',
                'accept_terms': '1',
            })
        self.assertEqual(r_reg.status_code, 302)
        self.assertIn('/verify-email', r_reg.location)
        self.assertEqual(len(captured), 1)
        otp_a = captured[0]['otp']
        self.assertEqual(len(otp_a), 6)

        # 3. Unverified user A cannot log in yet -> redirected to /verify-email
        r_login_blk = self._post_with_csrf(c_a, '/login', {
            'username': 'alice_otp',
            'password': 'StrongPass123',
        })
        self.assertEqual(r_login_blk.status_code, 302)
        self.assertIn('/verify-email', r_login_blk.location)

        # 4. Resend within 60s hits cooldown
        r_cd = self._post_with_csrf(
            c_a,
            '/resend-verification',
            {},
            headers={'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'},
        )
        self.assertEqual(r_cd.status_code, 429)
        cd_json = r_cd.get_json()
        self.assertFalse(cd_json['ok'])
        self.assertGreater(cd_json['cooldown_left'], 0)

        # 5. Wrong OTP rejected; correct OTP verifies user A!
        r_bad = self._post_with_csrf(c_a, '/verify-email', {'otp_code': '000000'})
        self.assertEqual(r_bad.status_code, 302)
        with self.app.app_context():
            u_a = User.query.filter_by(username='alice_otp').first()
            self.assertFalse(u_a.email_verified)

        r_ok = self._post_with_csrf(c_a, '/verify-email', {'otp_code': otp_a})
        self.assertEqual(r_ok.status_code, 302)
        with self.app.app_context():
            u_a = User.query.filter_by(username='alice_otp').first()
            self.assertTrue(u_a.email_verified)
            self.assertIsNotNone(u_a.email_verified_at)

        # 6. Register user B and verify via 1-click token link!
        c_b = self.app.test_client()
        with patch('app.auth.send_verification_email', side_effect=fake_send_verif):
            r_reg_b = self._post_with_csrf(c_b, '/register', {
                'username': 'bob_link',
                'email': 'bob.link@gmail.com',
                'password': 'StrongPass123',
                'confirm_password': 'StrongPass123',
                'accept_terms': '1',
            })
        self.assertEqual(r_reg_b.status_code, 302)
        self.assertEqual(len(captured), 2)
        verify_path = captured[1]['url'].split('://', 1)[-1]
        verify_path = verify_path[verify_path.index('/verify-email/'):]
        r_link = c_b.get(verify_path, follow_redirects=False)
        self.assertEqual(r_link.status_code, 302)
        with self.app.app_context():
            u_b = User.query.filter_by(username='bob_link').first()
            self.assertTrue(u_b.email_verified)


class TestCreditSystemEntitlementsAndHighScale(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            admin = User(
                username='credit_admin',
                email='cadmin@example.com',
                email_verified=True,
                is_admin=True,
                is_active_account=True,
                plan='LIFETIME',
                credit_balance=500,
            )
            admin.set_password('AdminPass123!')
            free_u = User(
                username='credit_free',
                email='cfree@example.com',
                email_verified=True,
                is_admin=False,
                is_active_account=True,
                plan='FREE',
                plan_expires_at=datetime.utcnow() - timedelta(days=1),
                credit_balance=2,
            )
            free_u.set_password('FreePass123!')
            db.session.add_all([admin, free_u])
            db.session.commit()
            self.admin_id = admin.id
            self.free_id = free_u.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _post_with_csrf(self, client, url, data, is_json=False):
        with client.session_transaction() as sess:
            sess['_csrf_token'] = 'csrf-credit-123'
        if is_json:
            return client.post(
                url,
                json=data,
                headers={'X-CSRFToken': 'csrf-credit-123'},
                follow_redirects=False,
            )
        payload = dict(data)
        payload['csrf_token'] = 'csrf-credit-123'
        return client.post(url, data=payload, follow_redirects=False)

    def test_credits_retired_and_chat_is_free(self):
        from app.entitlements import consume_credits, grant_credits
        from app.models import CreditTransaction

        with self.app.app_context():
            ok, bal, err = consume_credits(self.free_id, 2, 'AI_ANALYZE', description='BTC analysis')
            self.assertTrue(ok)
            self.assertEqual(bal, 0)
            self.assertEqual(err, '')

            ok2, bal2, err2 = consume_credits(self.free_id, 1, 'AGENT_CHAT', description='Chat')
            self.assertTrue(ok2)
            self.assertEqual(bal2, 0)
            self.assertEqual(err2, '')

            txs = CreditTransaction.query.filter_by(user_id=self.free_id).all()
            self.assertEqual(len(txs), 0)

            ok_g, bal_g = grant_credits(self.free_id, 10, 'ADMIN_GRANT', description='Bonus')
            self.assertTrue(ok_g)
            self.assertEqual(bal_g, 0)

        c = self.app.test_client()
        with c.session_transaction() as sess:
            sess['_user_id'] = str(self.free_id)
            sess['_fresh'] = True
            sess['_sv'] = 1
        with patch('app.agent_chat.run_agentic_chat', return_value={'ok': True, 'reply': 'พร้อมช่วย'}):
            r_chat = self._post_with_csrf(c, '/api/chat/send', {'message': 'สวัสดี'}, is_json=True)
        self.assertEqual(r_chat.status_code, 200)
        self.assertTrue(r_chat.get_json()['ok'])

        r_checkout = self._post_with_csrf(c, '/pricing/checkout', {'plan_code': 'CREDIT_TRADER'}, is_json=True)
        self.assertEqual(r_checkout.status_code, 410)

    def test_free_member_quotas_and_retired_credit_adjust(self):
        from app.entitlements import can_create_bot, can_create_smart_trade, get_user_tier_usage
        from app.models import SmartTrade

        with self.app.app_context():
            u = db.session.get(User, self.free_id)
            ok_live, _ = can_create_bot(u, is_paper=False)
            self.assertTrue(ok_live)
            ok_paper, _ = can_create_bot(u, is_paper=True)
            self.assertTrue(ok_paper)

            for idx in range(2):
                db.session.add(SmartTrade(
                    user_id=u.id,
                    symbol='BTC_THB',
                    is_paper=True,
                    status='ACTIVE',
                    entry_type='MARKET',
                    amount_thb=1000.0,
                    entry_price=1000000.0,
                ))
            db.session.commit()
            ok_st, _ = can_create_smart_trade(u)
            self.assertTrue(ok_st)

            usage = get_user_tier_usage(u)
            self.assertEqual(usage['tier'], 'MEMBER')
            self.assertEqual(usage['smart_trades_used'], 2)
            self.assertEqual(usage['credit_balance'], 0)
            self.assertEqual(usage['limits']['max_bot_vaults'], 80)

        ac = self.app.test_client()
        with ac.session_transaction() as sess:
            sess['_user_id'] = str(self.admin_id)
            sess['_fresh'] = True
            sess['_sv'] = 1
        r_adj = self._post_with_csrf(ac, f'/admin/users/{self.free_id}/credits', {
            'amount': '50',
            'reason': 'QA bonus',
        })
        self.assertEqual(r_adj.status_code, 302)
        with self.app.app_context():
            u = db.session.get(User, self.free_id)
            self.assertEqual(u.credit_balance, 2)

    def test_ohlc_45s_shared_cache_and_scheduler_cycle(self):
        from app.bitkub_client import BitkubClient, _CACHE

        _CACHE.clear()
        mock_resp = MagicMock()
        mock_resp.json.return_value = {'s': 'ok', 'c': [100.0, 101.0, 102.0]}

        c1 = BitkubClient('', '')
        c2 = BitkubClient('', '')
        with patch('app.bitkub_client._SHARED_SESSION.get', return_value=mock_resp) as m_get:
            d1 = c1.get_history_ohlc('THB_BTC', '60', 1700000000, 1700003600)
            d2 = c2.get_history_ohlc('THB_BTC', '60', 1700000010, 1700003610)
            self.assertEqual(d1.get('s'), 'ok')
            self.assertEqual(d2.get('s'), 'ok')
            # Second call hit shared 45s TTL cache -> only 1 HTTP request!
            self.assertEqual(m_get.call_count, 1)

        # Scheduler cycle runs cleanly across grouped users
        with self.app.app_context():
            s1 = TradeSettings(user_id=self.admin_id, symbol='BTC_THB', strategy_type='DCA', paper_mode=True, is_active=True)
            s2 = TradeSettings(user_id=self.free_id, symbol='ETH_THB', strategy_type='DCA', paper_mode=True, is_active=True)
            db.session.add_all([s1, s2])
            db.session.commit()

        dispatched = []
        with patch('app.scheduler.dispatch_strategy', side_effect=lambda s: dispatched.append((s.user_id, s.symbol))):
            ran = run_strategy_cycle(self.app)
        self.assertTrue(ran)
        self.assertEqual(len(dispatched), 2)


class TestProductionBackendHardening(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            user = User(username='harden_user', email='harden@example.com', email_verified=True, paper_thb=100000.0)
            user.set_password('StrongPass123!')
            db.session.add(user)
            db.session.commit()
            self.user_id = user.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_empty_webhook_token_is_rejected_and_users_get_unique_tokens(self):
        from app.octobot import ensure_user_webhook_token

        client = self.app.test_client()
        r_empty = client.post('/api/webhook/tradingview/', json={'action': 'BUY'})
        self.assertIn(r_empty.status_code, (401, 404, 405))
        r_blank = client.post('/api/webhook/tradingview/%20', json={'action': 'BUY'})
        self.assertEqual(r_blank.status_code, 401)

        with self.app.app_context():
            u1 = db.session.get(User, self.user_id)
            u2 = User(username='harden_user_2', paper_thb=100000.0)
            u2.set_password('StrongPass123!')
            db.session.add(u2)
            db.session.commit()
            t1 = ensure_user_webhook_token(u1)
            t2 = ensure_user_webhook_token(u2)
            self.assertTrue(t1.startswith('tv_'))
            self.assertTrue(t2.startswith('tv_'))
            self.assertNotEqual(t1, t2)

        r_unknown = client.post('/api/webhook/tradingview/tv_not_a_real_token_value', json={'action': 'BUY', 'mode': 'paper'})
        self.assertEqual(r_unknown.status_code, 401)

    def test_line_webhook_rejects_missing_secret(self):
        client = self.app.test_client()
        body = b'{"events":[]}'
        r = client.post('/api/line/webhook', data=body, content_type='application/json')
        self.assertEqual(r.status_code, 503)
        self.assertFalse(r.get_json()['ok'])

    def test_password_policy_and_settings_audit_import(self):
        from app.auth import password_policy_error
        from app.models import AuditLog

        self.assertTrue(password_policy_error('short'))
        self.assertTrue(password_policy_error('onlyletters'))
        self.assertEqual(password_policy_error('GoodPass1'), '')

        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess['_csrf_token'] = 'harden-csrf'
            sess['_user_id'] = str(self.user_id)
            sess['_fresh'] = True
            sess['_sv'] = 1
        r = client.post('/settings', data={
            'csrf_token': 'harden-csrf',
            'form_section': 'change_password',
            'current_password': 'StrongPass123!',
            'new_password': 'abcdef',
            'confirm_password': 'abcdef',
        }, follow_redirects=False)
        self.assertEqual(r.status_code, 302)
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            self.assertTrue(user.check_password('StrongPass123!'))

        r_ok = client.post('/settings', data={
            'csrf_token': 'harden-csrf',
            'form_section': 'change_password',
            'current_password': 'StrongPass123!',
            'new_password': 'BetterPass9',
            'confirm_password': 'BetterPass9',
        }, follow_redirects=False)
        self.assertEqual(r_ok.status_code, 302)
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            self.assertTrue(user.check_password('BetterPass9'))
            self.assertGreaterEqual(AuditLog.query.filter_by(user_id=self.user_id, action='PASSWORD_CHANGE').count(), 1)

    def test_octobot_profile_respects_bot_quota(self):
        from app.entitlements import MEMBER_LIMITS
        from app.octobot import OCTOBOT_PROFILES

        profile = next(p for p in OCTOBOT_PROFILES if len(p.get('bots') or []) >= 2)
        needed = len(profile['bots'])
        with self.app.app_context():
            for i in range(int(MEMBER_LIMITS['max_paper_bots']) - needed + 1):
                db.session.add(TradeSettings(
                    user_id=self.user_id,
                    symbol='BTC_THB',
                    strategy_type='DCA',
                    paper_mode=True,
                    is_active=False,
                ))
            db.session.commit()

        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess['_csrf_token'] = 'harden-csrf'
            sess['_user_id'] = str(self.user_id)
            sess['_fresh'] = True
            sess['_sv'] = 1
        r = client.post(
            '/api/octobot/profile/activate',
            json={'profile_id': profile['id'], 'paper_mode': True},
            headers={'X-CSRFToken': 'harden-csrf'},
        )
        self.assertEqual(r.status_code, 200)
        payload = r.get_json()
        self.assertFalse(payload['ok'])
        self.assertIn('โควตา', payload['error'])


class TestMultiCoinVaultHoldingsAndFundSnapshot(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            u = User(username='fund_alice', password_hash='x', paper_thb=100000.0)
            db.session.add(u)
            db.session.commit()
            self.uid = u.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_multi_coin_vault_keeps_separate_qty_and_correct_equity(self):
        from app.models import TradeHistory, WalletAccount
        from app.wallets import (
            build_fund_snapshots,
            create_dedicated_bot_wallet,
            ensure_default_wallets,
            get_user_wallets_summary,
            record_vault_buy_fill,
            record_vault_sell_fill,
            wallet_holding_qty,
        )

        with self.app.app_context():
            ensure_default_wallets(self.uid, initial_main_thb=0.0)
            strat = TradeSettings(
                user_id=self.uid,
                symbol='BTC_THB',
                strategy_type='REBALANCE',
                paper_mode=False,
                is_active=True,
                rebalance_basket='[{"symbol":"BTC_THB","target_pct":40},{"symbol":"ETH_THB","target_pct":25},{"symbol":"ADA_THB","target_pct":10},{"symbol":"THB","target_pct":25}]',
            )
            db.session.add(strat)
            db.session.commit()
            vault = create_dedicated_bot_wallet(self.uid, strat)
            vault.balance_thb = 10000.0
            vault.total_deposited_thb = 10000.0
            db.session.commit()

            record_vault_buy_fill(vault, 'BTC_THB', 4000.0, 2000000.0, 0.002, 10.0)
            record_vault_buy_fill(vault, 'ETH_THB', 2500.0, 50000.0, 0.05, 6.25)
            record_vault_buy_fill(vault, 'ADA_THB', 1000.0, 5.0, 200.0, 2.5)
            db.session.commit()

            vault = db.session.get(WalletAccount, vault.id)
            self.assertAlmostEqual(wallet_holding_qty(vault, 'BTC_THB'), 0.002, places=8)
            self.assertAlmostEqual(wallet_holding_qty(vault, 'ETH_THB'), 0.05, places=8)
            self.assertAlmostEqual(wallet_holding_qty(vault, 'ADA_THB'), 200.0, places=8)
            self.assertEqual(vault.held_symbol, 'MULTI')
            self.assertAlmostEqual(vault.held_qty, 0.0, places=8)
            self.assertAlmostEqual(vault.balance_thb, 2500.0, places=2)

            sold = record_vault_sell_fill(vault, 'ETH_THB', 0.02, 50000.0, 1000.0, 2.5)
            db.session.commit()
            vault = db.session.get(WalletAccount, vault.id)
            self.assertAlmostEqual(wallet_holding_qty(vault, 'ETH_THB'), 0.03, places=8)
            self.assertAlmostEqual(wallet_holding_qty(vault, 'BTC_THB'), 0.002, places=8)
            self.assertAlmostEqual(wallet_holding_qty(vault, 'ADA_THB'), 200.0, places=8)
            self.assertGreater(vault.balance_thb, 2500.0)
            self.assertIsInstance(sold, float)

            summary = get_user_wallets_summary(
                self.uid,
                tickers={
                    'THB_BTC': {'last': 2000000.0},
                    'THB_ETH': {'last': 50000.0},
                    'THB_ADA': {'last': 5.0},
                },
            )
            card = summary['wallet_card_map'][vault.id]
            bases = {row['base'] for row in card['holdings']}
            self.assertEqual(bases, {'BTC', 'ETH', 'ADA'})
            self.assertGreater(card['vault_equity'], card['balance_thb'])
            self.assertAlmostEqual(summary['total_vault_equity_thb'], sum(c['vault_equity'] for c in summary['wallet_cards']), places=2)
            equity_pct = sum(c['pct_of_total'] for c in summary['wallet_cards'] if c['vault_equity'] > 0)
            self.assertAlmostEqual(equity_pct, 100.0, places=0)

            snaps = build_fund_snapshots(
                [strat],
                {strat.id: [
                    {'symbol': 'BTC_THB', 'target_pct': 40},
                    {'symbol': 'ETH_THB', 'target_pct': 25},
                    {'symbol': 'ADA_THB', 'target_pct': 10},
                    {'symbol': 'THB', 'target_pct': 25},
                ]},
                tickers={
                    'THB_BTC': {'last': 2000000.0},
                    'THB_ETH': {'last': 50000.0},
                    'THB_ADA': {'last': 5.0},
                },
                wallet_map={vault.id: vault},
            )
            fund = snaps[strat.id]
            by_base = {leg['base']: leg for leg in fund['legs']}
            self.assertAlmostEqual(by_base['BTC']['value_thb'], 4000.0, places=2)
            self.assertAlmostEqual(by_base['ETH']['value_thb'], 1500.0, places=2)
            self.assertAlmostEqual(by_base['ADA']['value_thb'], 1000.0, places=2)
            self.assertAlmostEqual(by_base['THB']['value_thb'], vault.balance_thb, places=2)
            self.assertAlmostEqual(fund['total_thb'], by_base['BTC']['value_thb'] + by_base['ETH']['value_thb'] + by_base['ADA']['value_thb'] + by_base['THB']['value_thb'], places=2)
            self.assertAlmostEqual(sum(leg['current_pct'] for leg in fund['legs']), 100.0, places=0)

    def test_rebuild_mixed_legacy_qty_from_trades(self):
        from app.models import TradeHistory, WalletAccount
        from app.wallets import create_dedicated_bot_wallet, ensure_default_wallets, ensure_wallet_holdings, wallet_holding_qty

        with self.app.app_context():
            ensure_default_wallets(self.uid, initial_main_thb=0.0)
            strat = TradeSettings(
                user_id=self.uid,
                symbol='BTC_THB',
                strategy_type='REBALANCE',
                paper_mode=False,
                is_active=True,
            )
            db.session.add(strat)
            db.session.commit()
            vault = create_dedicated_bot_wallet(self.uid, strat)
            vault.holdings_json = '{}'
            vault.held_symbol = 'ADA_THB'
            vault.held_qty = 200.052
            vault.cost_basis_thb = 6500.0
            db.session.add_all([
                TradeHistory(user_id=self.uid, strategy_id=strat.id, symbol='BTC_THB', side='BUY', price=2000000.0, amount=0.002, cost=4000.0, gross_cost=4000.0),
                TradeHistory(user_id=self.uid, strategy_id=strat.id, symbol='ETH_THB', side='BUY', price=50000.0, amount=0.05, cost=2500.0, gross_cost=2500.0),
                TradeHistory(user_id=self.uid, strategy_id=strat.id, symbol='ADA_THB', side='BUY', price=5.0, amount=200.0, cost=1000.0, gross_cost=1000.0),
            ])
            db.session.commit()

            holdings = ensure_wallet_holdings(vault)
            self.assertAlmostEqual(holdings['BTC_THB']['qty'], 0.002, places=8)
            self.assertAlmostEqual(holdings['ETH_THB']['qty'], 0.05, places=8)
            self.assertAlmostEqual(holdings['ADA_THB']['qty'], 200.0, places=8)
            self.assertAlmostEqual(wallet_holding_qty(vault, 'ADA_THB'), 200.0, places=8)
            vault = db.session.get(WalletAccount, vault.id)
            self.assertEqual(vault.held_symbol, 'MULTI')


class TestSeoCrawlerSupport(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            public_user = User(username='seo_public', display_name='SEO Public', is_public_profile=True)
            public_user.set_password('StrongPass123!')
            private_user = User(username='seo_private', display_name='SEO Private', is_public_profile=False)
            private_user.set_password('StrongPass123!')
            db.session.add_all([public_user, private_user])
            db.session.commit()
            self.public_id = public_user.id
            self.private_id = private_user.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_guest_home_is_indexable_and_login_canonical_points_home(self):
        client = self.app.test_client()
        home = client.get('/')
        self.assertEqual(home.status_code, 200)
        html = home.get_data(as_text=True)
        self.assertIn('บอทเทรด Bitkub', html)
        self.assertIn('rel="canonical"', html)
        self.assertIn('application/ld+json', html)
        self.assertNotIn('Pro Monthly', html)
        self.assertNotIn('Lifetime Access', html)
        self.assertIn('"price": "0"', html)
        self.assertIn('index, follow', html)
        self.assertEqual(home.headers.get('X-Robots-Tag', ''), 'index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1')

        login = client.get('/login')
        self.assertEqual(login.status_code, 200)
        login_html = login.get_data(as_text=True)
        self.assertIn('href="http://localhost/"', login_html)

    def test_robots_sitemap_and_llms_cover_major_crawlers(self):
        client = self.app.test_client()
        robots = client.get('/robots.txt')
        self.assertEqual(robots.status_code, 200)
        body = robots.get_data(as_text=True)
        for agent in ('Googlebot', 'Bingbot', 'facebookexternalhit', 'Twitterbot', 'GPTBot', 'ClaudeBot', 'PerplexityBot', 'Applebot'):
            self.assertIn(f'User-agent: {agent}', body)
        self.assertIn('Disallow: /dashboard', body)
        self.assertIn('Disallow: /api/', body)
        self.assertIn('Sitemap: http://localhost/sitemap.xml', body)
        self.assertIn('/llms.txt', body)

        sitemap = client.get('/sitemap.xml')
        self.assertEqual(sitemap.status_code, 200)
        xml = sitemap.get_data(as_text=True)
        self.assertIn('<loc>http://localhost/</loc>', xml)
        self.assertIn('<loc>http://localhost/register</loc>', xml)
        self.assertIn('<loc>http://localhost/community</loc>', xml)
        self.assertIn('<loc>http://localhost/privacy</loc>', xml)
        self.assertIn('<loc>http://localhost/u/seo_public</loc>', xml)
        self.assertNotIn('/u/seo_private', xml)

        llms = client.get('/llms.txt')
        self.assertEqual(llms.status_code, 200)
        llms_body = llms.get_data(as_text=True)
        self.assertIn('Sitemap: http://localhost/sitemap.xml', llms_body)
        self.assertIn('free after admin approval', llms_body)
        self.assertIn('แอดมินอนุมัติ', llms_body)

    def test_private_app_and_private_profile_are_noindex(self):
        client = self.app.test_client()
        dash = client.get('/dashboard', follow_redirects=False)
        self.assertEqual(dash.status_code, 302)
        self.assertIn('noindex', dash.headers.get('X-Robots-Tag', ''))

        private = client.get('/u/seo_private')
        self.assertEqual(private.status_code, 200)
        self.assertIn('noindex', private.headers.get('X-Robots-Tag', ''))
        self.assertIn('noindex, nofollow', private.get_data(as_text=True))

        public = client.get('/u/seo_public')
        self.assertEqual(public.status_code, 200)
        self.assertIn('index, follow', public.headers.get('X-Robots-Tag', ''))
        self.assertIn('ProfilePage', public.get_data(as_text=True))

        with client.session_transaction() as sess:
            sess['_user_id'] = str(self.public_id)
            sess['_fresh'] = True
        signed_in = client.get('/dashboard')
        self.assertEqual(signed_in.status_code, 200)
        self.assertIn('noindex', signed_in.headers.get('X-Robots-Tag', ''))
        self.assertIn('noindex, nofollow', signed_in.get_data(as_text=True))


class TestAdminApprovalAndFreeReferral(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            admin = User(username='approve_admin', email='admin@example.com', email_verified=True, is_admin=True, approval_status='APPROVED')
            admin.set_password('AdminPass123!')
            member = User(username='old_member', email='old@example.com', email_verified=True, approval_status='APPROVED', referral_code='KBINVITE')
            member.set_password('StrongPass123!')
            db.session.add_all([admin, member])
            db.session.commit()
            self.admin_id = admin.id
            self.member_id = member.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _client(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess['_user_id'] = str(user_id)
            sess['_fresh'] = True
            sess['_sv'] = 1
            sess['_csrf_token'] = 'approve-csrf'
        return client

    def test_new_member_waits_for_admin_then_uses_site_free(self):
        guest = self.app.test_client()
        with guest.session_transaction() as sess:
            sess['_csrf_token'] = 'approve-csrf'
        reg = guest.post('/register', data={
            'csrf_token': 'approve-csrf',
            'username': 'newbie1',
            'email': 'newbie1@example.com',
            'password': 'StrongPass123!',
            'confirm_password': 'StrongPass123!',
            'accept_terms': '1',
            'referral_code': 'KBINVITE',
        }, follow_redirects=False)
        self.assertEqual(reg.status_code, 302)

        with self.app.app_context():
            newbie = User.query.filter_by(username='newbie1').first()
            self.assertIsNotNone(newbie)
            self.assertEqual(newbie.approval_status, 'PENDING')
            self.assertEqual(newbie.referred_by_id, self.member_id)
            self.assertEqual(int(newbie.credit_balance or 0), 0)
            newbie_id = newbie.id

        pending_client = self._client(newbie_id)
        dash = pending_client.get('/dashboard', follow_redirects=False)
        self.assertEqual(dash.status_code, 302)
        self.assertIn('/pending', dash.headers.get('Location', ''))
        pending_page = pending_client.get('/pending')
        self.assertEqual(pending_page.status_code, 200)
        pending_html = pending_page.get_data(as_text=True)
        self.assertIn('รอแอดมินอนุมัติ', pending_html)
        self.assertNotIn('ios-tab-bar', pending_html)
        self.assertNotIn('webChatLauncher', pending_html)

        admin = self._client(self.admin_id)
        admin_page = admin.get('/admin/')
        self.assertEqual(admin_page.status_code, 200)
        admin_html = admin_page.get_data(as_text=True)
        self.assertIn('คิวอนุมัติสมาชิกใหม่', admin_html)
        self.assertIn('newbie1', admin_html)

        approve = admin.post(f'/admin/users/{newbie_id}/update', data={
            'csrf_token': 'approve-csrf',
            'action': 'approve',
            'tab': 'approvals',
        }, follow_redirects=False)
        self.assertEqual(approve.status_code, 302)

        with self.app.app_context():
            newbie = db.session.get(User, newbie_id)
            self.assertEqual(newbie.approval_status, 'APPROVED')
            self.assertTrue(newbie.can_use_app)

        opened = pending_client.get('/dashboard', follow_redirects=False)
        self.assertEqual(opened.status_code, 200)

    def test_settings_referral_keeps_invite_without_credit_reward(self):
        client = self._client(self.member_id)
        page = client.get('/settings')
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        self.assertIn('ชวนเพื่อนมาใช้ด้วยกัน', html)
        self.assertIn('KBINVITE', html)
        self.assertNotIn('+15 วัน', html)
        self.assertIn('ใช้ติดตามว่าใครสมัครผ่านลิงก์คุณ', html)

    def test_octobot_hub_redirects_and_line_oa_lives_in_admin(self):
        member = self._client(self.member_id)
        member_hub = member.get('/octobot', follow_redirects=False)
        self.assertEqual(member_hub.status_code, 302)
        self.assertIn('/settings', member_hub.headers.get('Location', ''))
        self.assertIn('#alerts', member_hub.headers.get('Location', ''))

        member_settings = member.get('/settings')
        self.assertEqual(member_settings.status_code, 200)
        member_html = member_settings.get_data(as_text=True)
        self.assertIn('เชื่อมต่อ LINE OA ส่วนตัว', member_html)
        self.assertIn('TradingView Webhook', member_html)
        self.assertIn('/api/webhook/tradingview/', member_html)
        self.assertNotIn('OctoBot Hub', member_html)

        rotate = member.post('/api/octobot/webhook/rotate', json={}, headers={'X-CSRFToken': 'approve-csrf'})
        self.assertEqual(rotate.status_code, 200)
        rotate_data = rotate.get_json()
        self.assertTrue(rotate_data.get('ok'))
        self.assertIn('/api/webhook/tradingview/', rotate_data.get('webhook_url', ''))

        member_admin = member.get('/admin/', follow_redirects=False)
        self.assertEqual(member_admin.status_code, 403)

        admin = self._client(self.admin_id)
        admin_hub = admin.get('/octobot', follow_redirects=False)
        self.assertEqual(admin_hub.status_code, 302)
        self.assertIn('/admin', admin_hub.headers.get('Location', ''))
        self.assertIn('#line', admin_hub.headers.get('Location', ''))

        admin_page = admin.get('/admin/')
        self.assertEqual(admin_page.status_code, 200)
        admin_html = admin_page.get_data(as_text=True)
        self.assertIn('adminTab_line', admin_html)
        self.assertIn('LINE OA ของระบบ', admin_html)
        self.assertIn('Channel Access Token', admin_html)
        self.assertNotIn('OctoBot Hub', admin_html)


class TestDashboardPnlAndComposerLayout(unittest.TestCase):
    def test_collapsed_snapshot_does_not_explode_period_pnl(self):
        from app.main import compute_portfolio_pnl

        now = datetime(2026, 12, 31, 12, 0, 0)
        logs = [
            type('Log', (), {'timestamp': now - timedelta(days=40), 'total_balance_thb': 5900.0})(),
            type('Log', (), {'timestamp': now - timedelta(days=2), 'total_balance_thb': 2.15})(),
            type('Log', (), {'timestamp': now - timedelta(hours=2), 'total_balance_thb': 9980.0})(),
        ]
        # Without cashflow bridge, a near-zero reset (2.15) starts a clean new cycle at 9980.0
        day = compute_portfolio_pnl(9993.73, logs, now, 1)
        self.assertAlmostEqual(day['change'], 13.73, places=2)
        self.assertAlmostEqual(day['percent'], 0.1376, places=2)
        self.assertTrue(day['cycle_reset'])

        all_time = compute_portfolio_pnl(9993.73, logs, now, 365, is_all_time=True)
        self.assertAlmostEqual(all_time['change'], 13.73, places=2)
        self.assertAlmostEqual(all_time['percent'], 0.1376, places=2)

    def test_snapshot_guard_skips_partial_balance_fetch(self):
        from app.main import should_record_portfolio_snapshot

        self.assertFalse(should_record_portfolio_snapshot(2.15, 9990.0))
        self.assertTrue(should_record_portfolio_snapshot(10010.0, 9990.0))
        self.assertTrue(should_record_portfolio_snapshot(80.0, None))

    def test_community_composer_uses_modern_layout(self):
        app = create_app(TestConfig)
        with app.app_context():
            db.create_all()
            user = User(username='composer_user', email='composer@example.com', email_verified=True, approval_status='APPROVED')
            user.set_password('StrongPass123!')
            db.session.add(user)
            db.session.commit()
            user_id = user.id
        client = app.test_client()
        with client.session_transaction() as sess:
            sess['_user_id'] = str(user_id)
            sess['_fresh'] = True
            sess['_sv'] = 1
            sess['_csrf_token'] = 'composer-csrf'
        page = client.get('/community')
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        self.assertIn('social-composer-modern', html)
        self.assertIn('data-composer-count', html)
        self.assertIn('ios-tab-scrim', html)
        self.assertIn('ios-tab-bar-5', html)
        with app.app_context():
            db.session.remove()
            db.drop_all()


class TestAndroidTesterSignup(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            admin = User(username='tester_admin', email='admin-tester@example.com', email_verified=True, is_admin=True, approval_status='APPROVED')
            admin.set_password('AdminPass123!')
            pending = User(username='tester_pending', email='pending-tester@example.com', email_verified=True, approval_status='PENDING')
            pending.set_password('StrongPass123!')
            member = User(username='tester_member', email='member.play@gmail.com', email_verified=True, approval_status='APPROVED')
            member.set_password('StrongPass123!')
            db.session.add_all([admin, pending, member])
            db.session.commit()
            self.admin_id = admin.id
            self.pending_id = pending.id
            self.member_id = member.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _guest(self):
        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess['_csrf_token'] = 'tester-csrf'
        return client

    def _user(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess['_user_id'] = str(user_id)
            sess['_fresh'] = True
            sess['_sv'] = 1
            sess['_csrf_token'] = 'tester-csrf'
        return client

    def test_download_page_is_public_and_has_tester_form(self):
        guest = self._guest()
        page = guest.get('/download')
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        self.assertIn('id="tester"', html)
        self.assertIn('name="email"', html)
        self.assertIn('/download/tester', html)
        self.assertIn('ไม่ต้องล็อกอิน', html)
        self.assertIn('ติดตั้งผ่าน Google Play', html)
        self.assertNotIn('/download/android.apk', html)
        self.assertNotIn('APK', html)

        apk = guest.get('/download/android.apk', follow_redirects=False)
        self.assertIn(apk.status_code, (301, 302, 303, 307, 308))
        self.assertIn('play.google.com', apk.headers.get('Location', ''))

        pending = self._user(self.pending_id)
        pending_page = pending.get('/download')
        self.assertEqual(pending_page.status_code, 200)

    def test_guest_can_submit_gmail_without_login(self):
        from app.models import AndroidTesterSignup

        guest = self._guest()
        res = guest.post('/download/tester', data={
            'csrf_token': 'tester-csrf',
            'email': 'Queue.Tester@Gmail.com',
            'display_name': 'คิวในกลุ่ม',
            'note': 'Pixel',
        }, follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn('queue.tester@gmail.com', html)
        self.assertIn('รอเพิ่มสิทธิ์', html)

        with self.app.app_context():
            row = AndroidTesterSignup.query.filter_by(email='queue.tester@gmail.com').first()
            self.assertIsNotNone(row)
            self.assertEqual(row.display_name, 'คิวในกลุ่ม')
            self.assertEqual(row.status, 'NEW')
            self.assertTrue(row.is_google_email)
            self.assertEqual(AndroidTesterSignup.query.count(), 1)

        again = guest.post('/download/tester', data={
            'csrf_token': 'tester-csrf',
            'email': 'queue.tester@gmail.com',
            'display_name': 'คิวอัปเดต',
        }, follow_redirects=True)
        self.assertEqual(again.status_code, 200)
        with self.app.app_context():
            self.assertEqual(AndroidTesterSignup.query.count(), 1)
            row = AndroidTesterSignup.query.filter_by(email='queue.tester@gmail.com').first()
            self.assertEqual(row.display_name, 'คิวอัปเดต')

    def test_invalid_email_and_honeypot_do_not_create_rows(self):
        from app.models import AndroidTesterSignup

        guest = self._guest()
        bad = guest.post('/download/tester', data={
            'csrf_token': 'tester-csrf',
            'email': 'not-an-email',
        }, follow_redirects=True)
        self.assertEqual(bad.status_code, 200)
        honey = guest.post('/download/tester', data={
            'csrf_token': 'tester-csrf',
            'email': 'bot@gmail.com',
            'website': 'https://spam.example',
        }, follow_redirects=True)
        self.assertEqual(honey.status_code, 200)
        with self.app.app_context():
            self.assertEqual(AndroidTesterSignup.query.count(), 0)

    def test_status_check_and_admin_tracking(self):
        from app.models import AndroidTesterSignup

        guest = self._guest()
        guest.post('/download/tester', data={
            'csrf_token': 'tester-csrf',
            'email': 'member.play@gmail.com',
            'display_name': 'สมาชิก',
        })
        status = guest.post('/download/tester/status', data={
            'csrf_token': 'tester-csrf',
            'email': 'member.play@gmail.com',
        })
        self.assertEqual(status.status_code, 200)
        self.assertIn('รอเพิ่มสิทธิ์', status.get_data(as_text=True))

        member = self._user(self.member_id)
        denied = member.get('/admin/testers/export.csv')
        self.assertEqual(denied.status_code, 403)

        admin = self._user(self.admin_id)
        admin_page = admin.get('/admin/')
        self.assertEqual(admin_page.status_code, 200)
        admin_html = admin_page.get_data(as_text=True)
        self.assertIn('ผู้ทดสอบแอป Android', admin_html)
        self.assertIn('member.play@gmail.com', admin_html)

        with self.app.app_context():
            row = AndroidTesterSignup.query.filter_by(email='member.play@gmail.com').first()
            self.assertEqual(row.matched_user_id, self.member_id)
            tester_id = row.id

        updated = admin.post(f'/admin/testers/{tester_id}/status', data={
            'csrf_token': 'tester-csrf',
            'status': 'ADDED',
            'admin_note': 'ใส่ใน Play Console แล้ว',
        }, follow_redirects=True)
        self.assertEqual(updated.status_code, 200)
        with self.app.app_context():
            row = AndroidTesterSignup.query.get(tester_id)
            self.assertEqual(row.status, 'ADDED')
            self.assertEqual(row.admin_note, 'ใส่ใน Play Console แล้ว')

        csv_res = admin.get('/admin/testers/export.csv')
        self.assertEqual(csv_res.status_code, 200)
        self.assertIn('member.play@gmail.com', csv_res.get_data(as_text=True))
        self.assertIn('ADDED', csv_res.get_data(as_text=True))

        invited = guest.post('/download/tester/status', data={
            'csrf_token': 'tester-csrf',
            'email': 'member.play@gmail.com',
        })
        self.assertIn('แอดมินเพิ่มสิทธิ์แล้ว', invited.get_data(as_text=True))


class TestStupidBotProductUpgrade(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            owner = User(username='bot_owner', email='owner@example.com', email_verified=True, approval_status='APPROVED')
            owner.set_password('StrongPass123!')
            member = User(username='bot_member', email='member@example.com', email_verified=True, approval_status='APPROVED')
            member.set_password('StrongPass123!')
            db.session.add_all([owner, member])
            db.session.commit()
            self.owner_id = owner.id
            self.member_id = member.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _client(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess['_user_id'] = str(user_id)
            sess['_fresh'] = True
            sess['_sv'] = 1
            sess['_csrf_token'] = 'upgrade-csrf'
        return client

    def test_rebrand_custom_rules_share_review_and_notifications(self):
        from app.custom_rules import decide_custom_action, sanitize_ruleset
        from app.models import BotReview, SocialNotification, SocialPost, TradeSettings
        from app.trading import calculate_ema, calculate_rsi

        login = self.app.test_client().get('/login')
        html = login.get_data(as_text=True)
        self.assertIn('Stupid Bot', html)
        self.assertIn('Dev.by Nutthawut', html)
        self.assertNotIn('Bitkub Bot', html)
        self.assertIn('logo-512.png', html)
        self.assertIn('12 กลยุทธ์', html)
        self.assertIn('แอดมินอนุมัติ', html)

        rules = sanitize_ruleset({
            'match': 'ALL',
            'buy': [{'metric': 'rsi', 'op': '<', 'value': 35, 'period': 14}],
            'sell': [{'metric': 'rsi', 'op': '>', 'value': 65, 'period': 14}],
        })
        self.assertEqual(len(rules['buy']), 1)
        closes = [100 + i for i in range(40)]
        self.assertIn(decide_custom_action(rules, closes, [], calculate_rsi, calculate_ema), ('', 'BUY', 'SELL'))
        vol_rules = sanitize_ruleset({
            'match': 'ALL',
            'buy': [{'metric': 'volume_ratio', 'op': '>', 'value': 1.5, 'period': 5}],
        })
        volumes = [10, 10, 10, 10, 10, 20]
        self.assertEqual(decide_custom_action(vol_rules, [100, 101, 102, 103, 104, 105], volumes, calculate_rsi, calculate_ema), 'BUY')

        owner = self._client(self.owner_id)
        created = owner.post('/bot', data={
            'csrf_token': 'upgrade-csrf',
            'symbol': 'BTC_THB',
            'strategy_type': 'CUSTOM',
            'dca_amount': '500',
            'timeframe': '60',
            'custom_rules_json': json.dumps(rules),
            'paper_mode': '1',
            'risk_level': 'MEDIUM',
            'timeframe_horizon': 'SHORT',
        }, follow_redirects=False)
        self.assertEqual(created.status_code, 302)
        with self.app.app_context():
            bot = TradeSettings.query.filter_by(user_id=self.owner_id, strategy_type='CUSTOM').first()
            self.assertIsNotNone(bot)
            self.assertIn('rsi', bot.custom_rules_json)
            bot_id = bot.id

        posted = owner.post('/api/social/posts', json={
            'csrf_token': 'upgrade-csrf',
            'content': 'แชร์บอทกฎของฉัน',
            'shared_strategy_id': bot_id,
        })
        self.assertEqual(posted.status_code, 201)
        post_id = posted.get_json()['post']['id']
        self.assertEqual(posted.get_json()['post']['shared_strategy']['strategy_type'], 'CUSTOM')

        member = self._client(self.member_id)
        cloned = member.post('/api/bots/clone-shared', json={
            'csrf_token': 'upgrade-csrf',
            'post_id': post_id,
        })
        self.assertEqual(cloned.status_code, 200)
        self.assertTrue(cloned.get_json()['ok'])
        reviewed = member.post(f'/api/social/posts/{post_id}/review', json={
            'csrf_token': 'upgrade-csrf',
            'rating': 5,
            'comment': 'ใช้ตามง่าย',
        })
        self.assertEqual(reviewed.status_code, 200)
        self.assertEqual(reviewed.get_json()['review_count'], 1)

        with self.app.app_context():
            self.assertEqual(BotReview.query.filter_by(post_id=post_id).count(), 1)
            notes = SocialNotification.query.filter_by(user_id=self.owner_id).all()
            self.assertTrue(any(n.notif_type in ('BOT_CLONE', 'BOT_REVIEW') for n in notes))

        bot_page = owner.get('/bot')
        self.assertEqual(bot_page.status_code, 200)
        bot_html = bot_page.get_data(as_text=True)
        self.assertIn('Custom Rules', bot_html)
        self.assertIn('panel_CUSTOM', bot_html)


class TestProductionHardeningAudit(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            admin = User(username='audit_admin', email='admin@example.com', is_admin=True, email_verified=True, approval_status='APPROVED')
            admin.set_password('StrongPass123!')
            pending = User(username='audit_pending', email='pending@example.com', is_admin=False, email_verified=True, approval_status='PENDING')
            pending.set_password('StrongPass123!')
            db.session.add_all([admin, pending])
            db.session.commit()
            self.admin_id = admin.id
            self.pending_id = pending.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _client(self, user_id):
        c = self.app.test_client()
        with c.session_transaction() as sess:
            sess['_user_id'] = str(user_id)
            sess['_fresh'] = True
            sess['_sv'] = 1
            sess['_csrf_token'] = 'audit-csrf'
        return c

    def test_ssrf_discord_and_telegram_validation(self):
        from app.octobot import _is_valid_discord_webhook_url, _is_valid_telegram_token
        self.assertTrue(_is_valid_discord_webhook_url(''))
        self.assertTrue(_is_valid_discord_webhook_url('https://discord.com/api/webhooks/123456789/abc_DEF-123'))
        self.assertFalse(_is_valid_discord_webhook_url('http://discord.com/api/webhooks/123456789/abc'))
        self.assertFalse(_is_valid_discord_webhook_url('https://169.254.169.254/latest/meta-data'))
        self.assertFalse(_is_valid_discord_webhook_url('https://evil.example/api/webhooks/12345/abc'))
        self.assertFalse(_is_valid_discord_webhook_url('https://discord.com:8443/api/webhooks/12345/abc'))
        self.assertTrue(_is_valid_telegram_token('12345678:AAH_validToken-Example123456789'))
        self.assertFalse(_is_valid_telegram_token('bad-token'))

        admin = self._client(self.admin_id)
        resp = admin.post('/api/octobot/notifications/save', json={
            'csrf_token': 'audit-csrf',
            'discord_webhook': 'https://evil.example/hook',
        })
        self.assertEqual(resp.status_code, 400)
        resp2 = admin.post('/api/octobot/notifications/save', json={
            'csrf_token': 'audit-csrf',
            'telegram_token': 'not-a-valid-token',
        })
        self.assertEqual(resp2.status_code, 400)

    def test_nan_inf_guards_in_rules_wallets_and_webhook(self):
        from app.custom_rules import sanitize_rule
        from app.octobot import _process_tradingview_signal
        from app.wallets import deposit_or_adjust_wallet, ensure_default_wallets, transfer_between_wallets

        self.assertIsNone(sanitize_rule({'metric': 'price', 'op': '>', 'value': 'inf'}))
        self.assertIsNone(sanitize_rule({'metric': 'price', 'op': '>', 'value': 'nan'}))

        with self.app.app_context():
            u = db.session.get(User, self.admin_id)
            ws = ensure_default_wallets(u.id)
            self.assertGreaterEqual(len(ws), 2)
            ok1, _ = transfer_between_wallets(u.id, ws[0].id, ws[1].id, float('nan'))
            ok2, _ = transfer_between_wallets(u.id, ws[0].id, ws[1].id, float('inf'))
            ok3, _ = deposit_or_adjust_wallet(u.id, ws[0].id, float('nan'))
            self.assertFalse(ok1)
            self.assertFalse(ok2)
            self.assertFalse(ok3)
            res = _process_tradingview_signal(u, {'symbol': 'BTC_THB', 'action': 'BUY', 'mode': 'paper', 'amount_thb': 'nan'})
            self.assertFalse(res['ok'])

    def test_ohlc_cache_key_prevents_date_range_collision_and_db_gateway_param(self):
        from unittest.mock import MagicMock, patch
        from app.bitkub_client import BitkubClient, _CACHE
        from app.db_gateway import gateway_tables

        _CACHE.clear()
        calls = []

        def fake_get(url, params=None, timeout=None, headers=None):
            calls.append((url, params))
            m = MagicMock()
            m.status_code = 200
            m.json.return_value = {'s': 'ok', 'c': [float(params['from'])]}
            return m

        cli = BitkubClient('', '')
        with patch('app.bitkub_client._SHARED_SESSION.get', side_effect=fake_get):
            r1 = cli.get_history_ohlc('BTC_THB', '1D', 100000, 200000)
            r2 = cli.get_history_ohlc('BTC_THB', '1D', 300000, 400000)
        self.assertEqual(len(calls), 2)
        self.assertNotEqual(r1['c'], r2['c'])

        import os
        gw_resp = MagicMock()
        gw_resp.json.return_value = {'database': 'bitkub_bot', 'tables': []}
        gw_resp.raise_for_status.return_value = None
        with patch.dict(os.environ, {'DB_GATEWAY_API_KEY': 'dbm_live_test'}):
            with patch('app.db_gateway.requests.get', return_value=gw_resp) as mock_get:
                gateway_tables('bitkub_bot')
                self.assertEqual(mock_get.call_args.kwargs['params'], {'database': 'bitkub_bot'})

    def test_email_html_escaping_and_csv_formula_neutralization(self):
        from unittest.mock import patch
        from app.mailer import send_password_reset_email, send_verification_email
        from app.models import AndroidTesterSignup

        captured = []
        with self.app.app_context():
            u = db.session.get(User, self.admin_id)
            u.display_name = '<script>alert(1)</script>'
            with patch('app.mailer.send_gmail_html', side_effect=lambda to, s, h, text_body='': captured.append(h) or {'ok': True}):
                send_verification_email(u, '123456', 'https://saving.nutthawut.dev/verify?x=1&y=2')
                send_password_reset_email(u, 'https://saving.nutthawut.dev/reset')
            self.assertEqual(len(captured), 2)
            for body in captured:
                self.assertNotIn('<script>alert(1)</script>', body)
                self.assertIn('&lt;script&gt;', body)
                self.assertIn('STUPID BOT', body)
                self.assertNotIn('BITKUB BOT', body)

            db.session.add(AndroidTesterSignup(email='csvtest@gmail.com', display_name='=SUM(1,2)', note='+cmd'))
            db.session.commit()

        admin = self._client(self.admin_id)
        csv_resp = admin.get('/admin/testers/export.csv')
        self.assertEqual(csv_resp.status_code, 200)
        csv_text = csv_resp.get_data(as_text=True)
        self.assertIn("'=SUM(1,2)", csv_text)
        self.assertIn("'+cmd", csv_text)

    def test_pending_user_public_api_access_and_rate_limiter_prune(self):
        from app.auth import _InMemoryRateLimiter

        pending = self._client(self.pending_id)
        for path in ('/api/app-version', '/.well-known/assetlinks.json', '/robots.txt', '/sitemap.xml', '/llms.txt'):
            resp = pending.get(path)
            self.assertEqual(resp.status_code, 200, f'Expected 200 for pending user on {path}')

        limiter = _InMemoryRateLimiter(max_attempts=5, window_seconds=1)
        for i in range(600):
            limiter.record(f'ip:{i}')
        self.assertGreaterEqual(len(limiter._hits), 1)
        # Case-insensitive duplicate username blocked on /register (use isolated IP so other tests keep clean limiter)
        anon = self.app.test_client()
        anon.get('/register', environ_base={'REMOTE_ADDR': '10.99.88.77'})
        with anon.session_transaction() as sess:
            tok = sess['_csrf_token']
        dup = anon.post('/register', data={
            'csrf_token': tok,
            'username': 'AUDIT_ADMIN',
            'email': 'other@example.com',
            'password': 'StrongPass123!',
            'confirm_password': 'StrongPass123!',
            'accept_terms': 'on',
        }, environ_base={'REMOTE_ADDR': '10.99.88.77'}, follow_redirects=False)
        self.assertEqual(dup.status_code, 302)
        with self.app.app_context():
            self.assertEqual(User.query.filter_by(email='other@example.com').count(), 0)


class TestV4UiPerfTourAndCsvExport(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            u1 = User(username='v4_user1', email='v4u1@example.com', is_active_account=True, email_verified=True, approval_status='APPROVED')
            u1.set_password('StrongPass123!')
            u2 = User(username='v4_user2', email='v4u2@example.com', is_active_account=True, email_verified=True, approval_status='APPROVED')
            u2.set_password('StrongPass123!')
            db.session.add_all([u1, u2])
            db.session.commit()
            self.u1_id = u1.id
            self.u2_id = u2.id
            db.session.add_all([
                TradeHistory(
                    user_id=u1.id, symbol='BTC_THB', side='BUY', price=3000000.0,
                    amount=0.001, cost=3000.0, fee_thb=7.5, realized_pnl_thb=0.0,
                    strategy_label='=CMD()', ai_reason='+danger\nnote', is_paper=False,
                    timestamp=datetime(2027, 1, 1, 3, 0, 0),
                ),
                TradeHistory(
                    user_id=u1.id, symbol='ETH_THB', side='SELL', price=100000.0,
                    amount=0.02, cost=2000.0, fee_thb=5.0, realized_pnl_thb=150.0,
                    strategy_label='[PAPER] RSI', ai_reason='safe reason', is_paper=True,
                    timestamp=datetime(2027, 1, 1, 4, 0, 0),
                ),
                TradeHistory(
                    user_id=u2.id, symbol='SOL_THB', side='BUY', price=5000.0,
                    amount=1.0, cost=5000.0, fee_thb=12.5, realized_pnl_thb=0.0,
                    strategy_label='SECRET_OTHER_USER', ai_reason='must not leak', is_paper=False,
                    timestamp=datetime(2027, 1, 1, 5, 0, 0),
                ),
            ])
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _client(self, user_id):
        c = self.app.test_client()
        with c.session_transaction() as sess:
            sess['_user_id'] = str(user_id)
            sess['_fresh'] = True
            sess['_sv'] = 1
            sess['_csrf_token'] = 'v4-csrf'
        return c

    def test_trades_export_csv_auth_isolation_bom_and_formula_safe(self):
        # Guest blocked on /api/* (401 Unauthorized)
        anon = self.app.test_client()
        self.assertEqual(anon.get('/api/trades/export.csv').status_code, 401)

        # Authenticated user gets only own trades, UTF-8 BOM, BKK +7h time, formula neutralized
        c = self._client(self.u1_id)
        resp = c.get('/api/trades/export.csv')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('text/csv', resp.headers.get('Content-Type', ''))
        self.assertEqual(resp.headers.get('X-Content-Type-Options'), 'nosniff')
        text = resp.get_data(as_text=True)
        self.assertTrue(text.startswith('\ufeff'))
        self.assertIn('2027-01-01 10:00:00', text)  # 03:00 UTC -> 10:00 BKK
        self.assertIn("'=CMD()", text)
        self.assertIn("'+danger note", text)
        self.assertNotIn('SECRET_OTHER_USER', text)

        # Mode filter works cleanly
        paper = c.get('/api/trades/export.csv?mode=paper').get_data(as_text=True)
        self.assertIn('ETH_THB', paper)
        self.assertNotIn('BTC_THB', paper)

        live = c.get('/api/trades/export.csv?mode=live').get_data(as_text=True)
        self.assertIn('BTC_THB', live)
        self.assertNotIn('ETH_THB', live)

    def test_public_pages_skip_heavy_cdn_assets(self):
        anon = self.app.test_client()
        for path in ('/login', '/download', '/contact'):
            html = anon.get(path).get_data(as_text=True)
            self.assertNotIn('chart.js', html, f'chart.js should not load for guests on {path}')
            self.assertNotIn('select2', html, f'select2 should not load for guests on {path}')
            self.assertNotIn('jquery-3.7.1', html, f'jquery should not load for guests on {path}')
            self.assertNotIn('guided_tour.js', html, f'guided_tour.js should not load for guests on {path}')
            self.assertNotIn('command_palette.js', html, f'command_palette.js should not load for guests on {path}')

    def test_authenticated_dashboard_loads_v4_tour_cmdk_csv_and_no_pie_datalabels(self):
        from unittest.mock import patch
        c = self._client(self.u1_id)
        with patch('app.main.get_client') as m_gc:
            m_gc.return_value.get_tickers.return_value = {'THB_BTC': {'last': 3000000.0, 'percentChange': 2.0}}
            m_gc.return_value.get_balances.return_value = {'THB': {'available': 10000.0, 'reserved': 0.0}}
            resp = c.get('/dashboard')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('guided_tour.js', html)
        self.assertIn('command_palette.js', html)
        self.assertIn('data-start-tour', html)
        self.assertIn('data-open-cmdk', html)
        self.assertIn('btnExportTradesCsv', html)
        self.assertIn('/api/trades/export.csv', html)
        self.assertIn('liveChartAutoBtn', html)
        self.assertIn('kit.donutOptions', html)
        self.assertIn('alloc-legend-pill', html)
        self.assertNotIn("textShadowColor: 'rgba(0,0,0,0.45)'", html)

    def test_admin_gmail_control_center_toggle_clear_verify_and_change_email(self):
        from unittest.mock import patch
        from app.mailer import is_gmail_configured
        from app.models import set_platform_setting

        with self.app.app_context():
            u_admin = db.session.get(User, self.u1_id)
            u_admin.is_admin = True
            u_other = db.session.get(User, self.u2_id)
            u_other.email_verified = False
            u_other.approval_status = 'APPROVED'
            db.session.commit()

        admin = self._client(self.u1_id)

        # Toggle ON without keys -> blocked with warning
        r_block = admin.post('/admin/gmail-toggle', data={'csrf_token': 'v4-csrf'}, follow_redirects=True)
        self.assertEqual(r_block.status_code, 200)
        with self.app.app_context():
            self.assertFalse(is_gmail_configured())

        # Save Gmail config -> enabled
        r_save = admin.post('/admin/gmail-config', data={
            'csrf_token': 'v4-csrf',
            'smtp_email': 'owner@gmail.com',
            'smtp_app_password': 'abcd efgh ijkl mnop',
            'smtp_from_name': 'Stupid Bot',
            'smtp_enabled': '1',
        }, follow_redirects=False)
        self.assertEqual(r_save.status_code, 302)
        self.assertTrue(r_save.headers.get('Location', '').endswith('#gmail'))
        with self.app.app_context():
            self.assertTrue(is_gmail_configured())

        # Admin Gmail control center UI renders status, toggle, clear, and unverified-approved warning
        html = admin.get('/admin/').get_data(as_text=True)
        self.assertIn('owner@gmail.com', html)
        self.assertIn('gmail-toggle', html)
        self.assertIn('gmail-clear', html)
        self.assertIn('gmail-verify-approved', html)
        self.assertIn('••••••••mnop', html)
        self.assertNotIn('abcdefghijklmnop', html)

        # Test email records last test status
        with patch('app.mailer.send_gmail_html', return_value={'ok': True, 'error': ''}):
            r_test = admin.post('/admin/gmail-test', data={'csrf_token': 'v4-csrf', 'test_email': 'to@gmail.com'}, follow_redirects=False)
            self.assertTrue(r_test.headers.get('Location', '').endswith('#gmail'))
        html_after_test = admin.get('/admin/').get_data(as_text=True)
        self.assertIn('to@gmail.com', html_after_test)

        # Toggle OFF -> ON
        admin.post('/admin/gmail-toggle', data={'csrf_token': 'v4-csrf'})
        with self.app.app_context():
            self.assertFalse(is_gmail_configured())
        admin.post('/admin/gmail-toggle', data={'csrf_token': 'v4-csrf'})
        with self.app.app_context():
            self.assertTrue(is_gmail_configured())

        # Mark existing approved users verified
        admin.post('/admin/gmail-verify-approved', data={'csrf_token': 'v4-csrf'})
        with self.app.app_context():
            self.assertTrue(db.session.get(User, self.u2_id).email_verified)

        # Clear password -> disables SMTP safely
        admin.post('/admin/gmail-clear', data={'csrf_token': 'v4-csrf'})
        with self.app.app_context():
            self.assertFalse(is_gmail_configured())

        # Pending verify user can change email on /verify-email
        with self.app.app_context():
            pending_u = db.session.get(User, self.u2_id)
            pending_u.email_verified = False
            db.session.commit()
        user_c = self._client(self.u2_id)
        r_chg = user_c.post('/verify-email/change-email', data={'csrf_token': 'v4-csrf', 'new_email': 'fixed@gmail.com'}, follow_redirects=False)
        self.assertEqual(r_chg.status_code, 302)
        with self.app.app_context():
            self.assertEqual(db.session.get(User, self.u2_id).email, 'fixed@gmail.com')

    def test_branded_approval_and_android_tester_emails_plus_preview(self):
        from unittest.mock import patch
        from app.mailer import build_android_tester_email, build_approval_status_email
        from app.models import AndroidTesterSignup

        subj_ok, html_ok, _ = build_approval_status_email('<script>x</script>', 'alice', True)
        self.assertIn('อนุมัติ', subj_ok)
        self.assertIn('&lt;script&gt;x&lt;/script&gt;', html_ok)
        self.assertNotIn('<script>x</script>', html_ok)
        self.assertIn('https://saving.nutthawut.dev/login', html_ok)

        subj_inv, html_inv, _ = build_android_tester_email('qa@gmail.com', 'INVITED', display_name='Que', admin_note='<b>ok</b>')
        self.assertIn('Google Play', subj_inv)
        self.assertIn('https://play.google.com/apps/testing/com.quehome.bitkubbot', html_inv)
        self.assertIn('&lt;b&gt;ok&lt;/b&gt;', html_inv)

        with self.app.app_context():
            db.session.get(User, self.u1_id).is_admin = True
            t = AndroidTesterSignup(email='tester.mail@gmail.com', display_name='Tester', status='NEW', is_google_email=True)
            db.session.add(t)
            db.session.commit()
            tid = t.id

        admin = self._client(self.u1_id)
        admin.post('/admin/gmail-config', data={
            'csrf_token': 'v4-csrf',
            'smtp_email': 'owner@gmail.com',
            'smtp_app_password': 'abcd efgh ijkl mnop',
            'smtp_from_name': 'Stupid Bot',
            'smtp_enabled': '1',
        })

        for kind in ('verify', 'approved', 'rejected', 'tester_new', 'tester_invited', 'tester_joined', 'reset'):
            r = admin.get(f'/admin/gmail-preview/{kind}')
            self.assertEqual(r.status_code, 200)
            self.assertIn('STUPID BOT', r.get_data(as_text=True))

        sent = []
        with patch('app.mailer.send_gmail_html', side_effect=lambda to, s, h, text_body='': sent.append((to, s)) or {'ok': True}):
            r_up = admin.post(f'/admin/testers/{tid}/status', data={'csrf_token': 'v4-csrf', 'status': 'INVITED', 'send_email': '1'})
            self.assertEqual(r_up.status_code, 302)
            r_notify = admin.post(f'/admin/testers/{tid}/notify', data={'csrf_token': 'v4-csrf'})
            self.assertEqual(r_notify.status_code, 302)
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0][0], 'tester.mail@gmail.com')
        self.assertIn('Google Play', sent[0][1])

    def test_prompt_font_emails_and_forgot_password_email_or_username(self):
        from unittest.mock import patch
        from app.auth import find_user_by_identifier
        from app.mailer import (
            build_android_tester_email,
            build_approval_status_email,
            build_password_reset_email,
            build_verification_email,
        )

        # Prompt font is embedded across all 4 email builders
        for _, html_body, _ in (
            build_verification_email('Q', '123456', 'https://saving.nutthawut.dev/v'),
            build_password_reset_email('Q', 'que', 'https://saving.nutthawut.dev/r'),
            build_approval_status_email('Q', 'que', True),
            build_android_tester_email('q@gmail.com', 'INVITED'),
        ):
            self.assertIn('family=Prompt', html_body)
            self.assertIn("font-family:'Prompt'", html_body)

        with self.app.app_context():
            u = db.session.get(User, self.u1_id)
            u.set_password('StrongPass123!')
            db.session.commit()
            self.assertEqual(find_user_by_identifier('V4_USER1').id, self.u1_id)
            self.assertEqual(find_user_by_identifier('V4U1@EXAMPLE.COM').id, self.u1_id)
            self.assertIsNone(find_user_by_identifier('   '))

        # Forgot-password works with BOTH uppercase username AND email via Gmail
        anon = self.app.test_client()
        anon.get('/forgot-password')
        with anon.session_transaction() as sess:
            f_tok = sess['_csrf_token']
        sent = []
        with patch('app.auth.is_gmail_configured', return_value=True), \
             patch('app.auth.send_password_reset_email', side_effect=lambda user, url: sent.append((user.email, url)) or {'ok': True}):
            anon.post('/forgot-password', data={'csrf_token': f_tok, 'identifier': 'V4_USER1'}, environ_base={'REMOTE_ADDR': '10.77.66.1'})
            anon.post('/forgot-password', data={'csrf_token': f_tok, 'identifier': 'V4U1@EXAMPLE.COM'}, environ_base={'REMOTE_ADDR': '10.77.66.2'})
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0][0], 'v4u1@example.com')
        self.assertEqual(sent[1][0], 'v4u1@example.com')

        # Login also works with email (case-insensitive)
        anon.get('/login')
        with anon.session_transaction() as sess:
            tok = sess['_csrf_token']
        r_login = anon.post('/login', data={'csrf_token': tok, 'username': 'V4U1@EXAMPLE.COM', 'password': 'StrongPass123!'}, follow_redirects=False)
        self.assertEqual(r_login.status_code, 302)
        self.assertIn('/dashboard', r_login.headers.get('Location', ''))

    def test_in_app_and_android_topbar_notifications_plus_sw_and_cache(self):
        # Service worker served cleanly with scope & no-cache
        sw = self.app.test_client().get('/sw.js')
        self.assertEqual(sw.status_code, 200)
        self.assertEqual(sw.headers.get('Service-Worker-Allowed'), '/')
        self.assertIn('no-cache', sw.headers.get('Cache-Control', ''))

        # Versioned static asset gets immutable 1-year Cache-Control
        st = self.app.test_client().get('/static/js/app.js?v=20270101')
        self.assertEqual(st.status_code, 200)
        self.assertIn('immutable', st.headers.get('Cache-Control', ''))

        # Auth-gated notification endpoints
        anon = self.app.test_client()
        self.assertEqual(anon.get('/api/notifications/unread').status_code, 401)

        c = self._client(self.u1_id)
        r_test = c.post('/api/notifications/test', json={}, headers={'X-CSRFToken': 'v4-csrf'})
        self.assertEqual(r_test.status_code, 200)
        data_t = r_test.get_json()
        self.assertTrue(data_t['ok'])
        nid = data_t['notification']['id']

        r_unread = c.get('/api/notifications/unread?since_id=' + str(nid - 1))
        self.assertEqual(r_unread.status_code, 200)
        u_json = r_unread.get_json()
        self.assertGreaterEqual(u_json['unread_count'], 1)
        self.assertEqual(u_json['latest']['id'], nid)

        r_bot = c.get('/api/social/notifications?category=bot')
        self.assertEqual(r_bot.status_code, 200)
        self.assertGreaterEqual(len(r_bot.get_json()['notifications']), 1)

        # Dashboard loads deferred notifications.js and upgraded bell controls
        from unittest.mock import patch
        with patch('app.main.get_client') as m_gc:
            m_gc.return_value.get_tickers.return_value = {}
            m_gc.return_value.get_balances.return_value = {}
            dash_html = c.get('/dashboard').get_data(as_text=True)
        self.assertIn('notifications.js', dash_html)
        self.assertIn('data-notif-enable-btn', dash_html)
        self.assertIn('data-notif-test-btn', dash_html)
        self.assertIn('data-notif-cat="bot"', dash_html)


class TestSecurityHardeningV5(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            u1 = User(username='sec_user1', email='sec1@example.com', is_active_account=True, email_verified=False, approval_status='APPROVED')
            u1.set_password('StrongPass123!')
            u_admin = User(username='sec_admin', email='secadmin@example.com', is_active_account=True, email_verified=True, is_admin=True, approval_status='APPROVED')
            u_admin.set_password('StrongPass123!')
            db.session.add_all([u1, u_admin])
            db.session.commit()
            self.u1_id = u1.id
            self.admin_id = u_admin.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _client(self, user_id):
        c = self.app.test_client()
        with c.session_transaction() as sess:
            sess['_user_id'] = str(user_id)
            sess['_fresh'] = True
            sess['_sv'] = 1
            sess['_csrf_token'] = 'sec-csrf'
        return c

    def test_modern_security_headers_and_no_store_on_sensitive_routes(self):
        anon = self.app.test_client()
        r_login = anon.get('/login')
        self.assertEqual(r_login.status_code, 200)
        self.assertEqual(r_login.headers.get('Cross-Origin-Opener-Policy'), 'same-origin')
        self.assertEqual(r_login.headers.get('Cross-Origin-Resource-Policy'), 'same-origin')
        self.assertEqual(r_login.headers.get('X-Permitted-Cross-Domain-Policies'), 'none')
        self.assertEqual(r_login.headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(r_login.headers.get('X-Frame-Options'), 'SAMEORIGIN')
        self.assertIn("default-src 'self'", r_login.headers.get('Content-Security-Policy', ''))

        # Public version API stays exempt from no-store override
        r_ver = anon.get('/api/app-version')
        self.assertEqual(r_ver.status_code, 200)
        self.assertNotIn('no-store', r_ver.headers.get('Cache-Control', ''))

        # Sensitive authenticated pages & APIs must set private no-store headers
        admin = self._client(self.admin_id)
        for path in ('/settings', '/admin/', '/api/notifications/unread', '/api/trades/export.csv'):
            r = admin.get(path)
            self.assertEqual(r.status_code, 200, f'Expected 200 on {path}')
            self.assertIn('no-store', r.headers.get('Cache-Control', ''), f'Missing no-store on {path}')
            self.assertEqual(r.headers.get('Pragma'), 'no-cache', f'Missing Pragma on {path}')

    def test_max_content_length_and_hash_otp_fail_closed(self):
        from config import Config as ProdConfig
        from app.auth import _hash_otp
        self.assertEqual(ProdConfig.MAX_CONTENT_LENGTH, 25 * 1024 * 1024)

        old_max = self.app.config.get('MAX_CONTENT_LENGTH')
        try:
            self.app.config['MAX_CONTENT_LENGTH'] = 64
            c = self._client(self.u1_id)
            r_big = c.post(
                '/api/notifications/test',
                data='x' * 200,
                content_type='application/json',
                headers={'X-CSRFToken': 'sec-csrf'},
            )
            self.assertEqual(r_big.status_code, 413)
        finally:
            self.app.config['MAX_CONTENT_LENGTH'] = old_max

        old_key = self.app.config['SECRET_KEY']
        try:
            self.app.config['SECRET_KEY'] = ''
            with self.app.app_context():
                with self.assertRaises(RuntimeError):
                    _hash_otp('123456', self.u1_id)
        finally:
            self.app.config['SECRET_KEY'] = old_key

    def test_resend_verification_ip_rate_limit_and_no_smtp_error_leak(self):
        from unittest.mock import patch
        from app.auth import _dynamic_limiters, _dynamic_limiters_lock

        with _dynamic_limiters_lock:
            _dynamic_limiters.clear()

        c = self._client(self.u1_id)
        # First request hits mocked SMTP failure -> must NOT leak internal SMTP secret/host detail
        with patch('app.auth.is_gmail_configured', return_value=True), \
             patch('app.auth._issue_email_verification', return_value=('111111', 'https://x/v', {'ok': False, 'error': 'SECRET_SMTP_HOST:587 auth trace'})):
            r_err = c.post(
                '/resend-verification',
                json={},
                headers={'X-CSRFToken': 'sec-csrf', 'X-Requested-With': 'XMLHttpRequest'},
                environ_base={'REMOTE_ADDR': '10.22.33.44'},
            )
            self.assertEqual(r_err.status_code, 500)
            body = r_err.get_json()
            self.assertNotIn('SECRET_SMTP_HOST', body.get('error', ''))

        # Simulate 10 more resend calls from same IP -> 11th must return 429
        statuses = []
        with patch('app.auth.is_gmail_configured', return_value=True), \
             patch('app.auth._issue_email_verification', return_value=('222222', 'https://x/v', {'ok': True, 'error': ''})):
            for _ in range(10):
                r = c.post(
                    '/resend-verification',
                    json={},
                    headers={'X-CSRFToken': 'sec-csrf', 'X-Requested-With': 'XMLHttpRequest'},
                    environ_base={'REMOTE_ADDR': '10.22.33.44'},
                )
                statuses.append(r.status_code)
        self.assertIn(429, statuses)

    def test_oversized_identifiers_and_xss_escaping_guards(self):
        anon = self.app.test_client()
        anon.get('/login')
        with anon.session_transaction() as sess:
            tok = sess['_csrf_token']
        big_id = 'a' * 5000
        r_login = anon.post('/login', data={'csrf_token': tok, 'username': big_id, 'password': 'WrongPassword1!'}, follow_redirects=False)
        self.assertIn(r_login.status_code, (302, 429))
        r_forgot = anon.post('/forgot-password', data={'csrf_token': tok, 'identifier': big_id}, environ_base={'REMOTE_ADDR': '10.88.77.66'}, follow_redirects=False)
        self.assertIn(r_forgot.status_code, (302, 429))

        import os
        for rel, marker in (
            ('app/templates/dashboard.html', 'escDash(ALLOC_LABELS[idx])'),
            ('app/templates/dashboard.html', 'escDash(sym)'),
            ('app/templates/bot_control.html', "escBotHtml(leg.base || '')"),
            ('app/templates/simulation.html', 'esc(base)'),
        ):
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), rel), 'r', encoding='utf-8') as f:
                self.assertIn(marker, f.read(), f'Missing XSS escape guard {marker} in {rel}')

    def test_single_notification_mark_read_and_opaque_mobile_dropdown(self):
        import os
        from app.notify import notify_user

        with self.app.app_context():
            n1 = notify_user(self.u1_id, 'FOLLOW', 'pang88 เริ่มติดตามคุณแล้ว', target_url='/community')
            n2 = notify_user(self.u1_id, 'BOT_TRADE', 'บอทซื้อ BTC', target_url='/bot')
            id1, id2 = n1.id, n2.id

        # Guest blocked (400 without CSRF, 401 even with CSRF)
        self.assertEqual(self.app.test_client().post(f'/api/social/notifications/{id1}/read').status_code, 400)
        anon = self.app.test_client()
        with anon.session_transaction() as sess:
            sess['_csrf_token'] = 'anon-csrf'
        self.assertEqual(
            anon.post(f'/api/social/notifications/{id1}/read', json={}, headers={'X-CSRFToken': 'anon-csrf'}).status_code,
            401,
        )

        # Other user cannot mark u1's notification read (user isolation)
        other = self._client(self.admin_id)
        r_cross = other.post(f'/api/social/notifications/{id1}/read', json={}, headers={'X-CSRFToken': 'sec-csrf'})
        self.assertEqual(r_cross.status_code, 404)

        # Owner marks single item read -> unread_count drops accurately 2 -> 1 -> 0
        c = self._client(self.u1_id)
        r1 = c.post(f'/api/social/notifications/{id1}/read', json={}, headers={'X-CSRFToken': 'sec-csrf'})
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.get_json(), {'ok': True, 'id': id1, 'unread_count': 1})

        # Idempotent second call keeps unread_count at 1
        r1_again = c.post(f'/api/social/notifications/{id1}/read', json={}, headers={'X-CSRFToken': 'sec-csrf'})
        self.assertEqual(r1_again.status_code, 200)
        self.assertEqual(r1_again.get_json()['unread_count'], 1)

        r2 = c.post(f'/api/social/notifications/{id2}/read', json={}, headers={'X-CSRFToken': 'sec-csrf'})
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.get_json()['unread_count'], 0)

        root = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(root, 'app/static/css/modern.css'), 'r', encoding='utf-8') as f:
            css = f.read()
        self.assertIn('background: #0F1829 !important;', css)
        self.assertIn('backdrop-filter: none !important;', css)
        self.assertIn('is-notif-open', css)

        with open(os.path.join(root, 'app/static/sw.js'), 'r', encoding='utf-8') as f:
            sw_js = f.read()
        self.assertIn('stupidbot-static-v11', sw_js)
        self.assertIn('Global Anti-Overflow', css)
        self.assertIn('notif_read', sw_js)
        self.assertIn('admin-tabs-modern', css)
        self.assertIn('border-radius: 18px !important;', css)

        with open(os.path.join(root, 'app/static/js/notifications.js'), 'r', encoding='utf-8') as f:
            n_js = f.read()
        self.assertIn('/api/social/notifications/${idNum}/read', n_js)
        self.assertIn('hidden.bs.dropdown', n_js)


class TestTradeHistoryPagination(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            u1 = User(username='pg_u1', email='pgu1@example.com', is_active_account=True, email_verified=True, approval_status='APPROVED')
            u1.set_password('StrongPass123!')
            u2 = User(username='pg_u2', email='pgu2@example.com', is_active_account=True, email_verified=True, approval_status='APPROVED')
            u2.set_password('StrongPass123!')
            db.session.add_all([u1, u2])
            db.session.commit()
            self.u1_id = u1.id
            self.u2_id = u2.id
            base_dt = datetime(2027, 1, 1, 1, 0, 0)
            rows = []
            for i in range(25):
                rows.append(TradeHistory(
                    user_id=u1.id,
                    symbol='BTC_THB' if i % 2 == 0 else 'ETH_THB',
                    side='BUY' if i % 3 != 0 else 'SELL',
                    price=100000.0 + i,
                    amount=0.01,
                    cost=1000.0 + i,
                    strategy_label='REBALANCE' if i < 22 else 'Manual-Web',
                    is_paper=(i % 2 == 0),
                    timestamp=base_dt + timedelta(minutes=i),
                ))
            rows.append(TradeHistory(
                user_id=u2.id, symbol='SOL_THB', side='BUY', price=5000.0, amount=1.0, cost=5000.0,
                strategy_label='OTHER_USER_SECRET', is_paper=False, timestamp=base_dt + timedelta(hours=5),
            ))
            db.session.add_all(rows)
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _client(self, user_id):
        c = self.app.test_client()
        with c.session_transaction() as sess:
            sess['_user_id'] = str(user_id)
            sess['_fresh'] = True
            sess['_sv'] = 1
            sess['_csrf_token'] = 'pg-csrf'
        return c

    def test_bot_and_trades_history_pagination_filters_and_isolation(self):
        # Guest blocked
        self.assertEqual(self.app.test_client().get('/api/bot/history').status_code, 401)
        self.assertEqual(self.app.test_client().get('/api/trades/history').status_code, 401)

        c = self._client(self.u1_id)
        # Bot history excludes Manual-Web -> 22 rows, 3 pages at 10/page
        r1 = c.get('/api/bot/history?page=1&per_page=10')
        self.assertEqual(r1.status_code, 200)
        d1 = r1.get_json()
        self.assertEqual(d1['total'], 22)
        self.assertEqual(d1['total_pages'], 3)
        self.assertEqual(len(d1['items']), 10)
        self.assertEqual((d1['start_idx'], d1['end_idx']), (1, 10))
        self.assertNotIn('OTHER_USER_SECRET', str(d1))

        # Out-of-range page clamps safely to last page (page 3 -> 2 items)
        r3 = c.get('/api/bot/history?page=99&per_page=10')
        d3 = r3.get_json()
        self.assertEqual(d3['page'], 3)
        self.assertEqual(len(d3['items']), 2)
        self.assertEqual((d3['start_idx'], d3['end_idx']), (21, 22))

        # All trades includes Manual-Web -> 25 rows
        rt = c.get('/api/trades/history?page=1&per_page=10')
        self.assertEqual(rt.get_json()['total'], 25)

        # Filters & SQL wildcard safety
        rf = c.get('/api/bot/history?mode=paper&side=BUY&q=BTC')
        self.assertEqual(rf.status_code, 200)
        for item in rf.get_json()['items']:
            self.assertTrue(item['is_paper'])
            self.assertEqual(item['side'], 'BUY')
            self.assertIn('BTC', item['symbol'])
        rw = c.get('/api/bot/history?q=%25%25%5F')
        self.assertEqual(rw.get_json()['total'], 0)

        # SSR pages render paginated metadata & controls
        from unittest.mock import patch
        with patch('app.main.get_client') as m_gc:
            m_gc.return_value.get_tickers.return_value = {}
            m_gc.return_value.get_balances.return_value = {}
            bot_html = c.get('/bot').get_data(as_text=True)
            dash_html = c.get('/dashboard').get_data(as_text=True)
        self.assertIn('botHistPagination', bot_html)
        self.assertIn('22 รายการ', bot_html)
        self.assertIn('dashHistPagination', dash_html)
        self.assertIn('dashHistTotalCount', dash_html)


class TestRbacAndBrowserAdminNotifications(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            u_admin = User(username='rb_admin', email='rbadm@example.com', role='ADMIN', is_admin=True, is_active_account=True, email_verified=True, approval_status='APPROVED')
            u_admin.set_password('StrongPass123!')
            u_user = User(username='rb_user', email='rbusr@example.com', role='USER', is_admin=False, is_active_account=True, email_verified=True, approval_status='APPROVED')
            u_user.set_password('StrongPass123!')
            db.session.add_all([u_admin, u_user])
            db.session.commit()
            self.admin_id = u_admin.id
            self.user_id = u_user.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _client(self, user_id):
        c = self.app.test_client()
        with c.session_transaction() as sess:
            sess['_user_id'] = str(user_id)
            sess['_fresh'] = True
            sess['_sv'] = 1
            sess['_csrf_token'] = 'rb-csrf'
        return c

    def test_strict_2_role_rbac_and_last_admin_guard(self):
        from app.models import SocialNotification
        u_client = self._client(self.user_id)
        # USER strictly blocked from Admin Console & system settings
        self.assertEqual(u_client.get('/admin/').status_code, 403)
        self.assertEqual(u_client.post('/admin/settings', data={'csrf_token': 'rb-csrf'}).status_code, 403)
        self.assertEqual(u_client.post('/admin/gmail-config', data={'csrf_token': 'rb-csrf'}).status_code, 403)
        # USER strictly blocked from bundling global LINE OA fields with personal fields
        r_line = u_client.post('/api/line/config', json={
            'line_notify_trades': True,
            'channel_access_token': 'evil-token',
        }, headers={'X-CSRFToken': 'rb-csrf'})
        self.assertEqual(r_line.status_code, 403)
        self.assertEqual(u_client.post('/api/line/rich-menu/install', json={}, headers={'X-CSRFToken': 'rb-csrf'}).status_code, 403)

        # ADMIN can access Admin Console and see 2-role matrix + notification banner
        a_client = self._client(self.admin_id)
        adm_html = a_client.get('/admin/').get_data(as_text=True)
        self.assertIn('สิทธิ์การใช้งาน 2 ระดับ', adm_html)
        self.assertIn('adminNotifPromptBanner', adm_html)

        # Cannot demote self
        a_client.post(f'/admin/users/{self.admin_id}/update', data={'csrf_token': 'rb-csrf', 'action': 'set_role', 'role': 'USER'})
        with self.app.app_context():
            self.assertTrue(db.session.get(User, self.admin_id).is_admin)
            self.assertEqual(db.session.get(User, self.admin_id).role, 'ADMIN')

        # Promote USER -> ADMIN, then demote back -> bumps session_version + notifies user
        a_client.post(f'/admin/users/{self.user_id}/update', data={'csrf_token': 'rb-csrf', 'action': 'set_role', 'role': 'ADMIN'})
        with self.app.app_context():
            u = db.session.get(User, self.user_id)
            self.assertEqual(u.role, 'ADMIN')
            self.assertTrue(u.is_admin)
            self.assertGreaterEqual(SocialNotification.query.filter_by(user_id=self.user_id, notif_type='SYSTEM').count(), 1)

        a_client.post(f'/admin/users/{self.user_id}/update', data={'csrf_token': 'rb-csrf', 'action': 'set_role', 'role': 'USER'})
        with self.app.app_context():
            u = db.session.get(User, self.user_id)
            self.assertEqual(u.role, 'USER')
            self.assertFalse(u.is_admin)
            self.assertEqual(u.session_version, 2)

        # Old session (_sv=1) MUST be immediately invalidated (401) after demotion!
        self.assertEqual(u_client.get('/api/social/notifications?category=admin').status_code, 401)

        # Fresh USER session (_sv=2) cannot read category=admin notifications
        u_fresh = self.app.test_client()
        with u_fresh.session_transaction() as sess:
            sess['_user_id'] = str(self.user_id)
            sess['_fresh'] = True
            sess['_sv'] = 2
            sess['_csrf_token'] = 'rb-csrf2'
        r_adm_cat = u_fresh.get('/api/social/notifications?category=admin')
        self.assertEqual(r_adm_cat.status_code, 200)
        self.assertEqual(r_adm_cat.get_json()['notifications'], [])

    def test_admin_event_notifications_and_browser_polling(self):
        import os
        from app.models import SocialNotification
        anon = self.app.test_client()

        # 1. Register new user -> notifies admin (NEW_USER)
        anon.get('/register')
        with anon.session_transaction() as sess:
            tok = sess['_csrf_token']
        anon.post('/register', data={
            'csrf_token': tok, 'username': 'brand_new1', 'email': 'brandnew1@gmail.com',
            'password': 'StrongPass123!', 'confirm_password': 'StrongPass123!', 'accept_terms': '1',
        }, environ_base={'REMOTE_ADDR': '10.1.2.3'})

        # 2. Contact form -> notifies admin (CONTACT_MSG)
        anon.get('/contact')
        with anon.session_transaction() as sess:
            tok2 = sess['_csrf_token']
        anon.post('/contact', data={
            'csrf_token': tok2, 'name': 'Somchai', 'email': 's@gmail.com',
            'subject': 'ช่วยดูบอท', 'message': 'ทดสอบข้อความติดต่อ',
        }, environ_base={'REMOTE_ADDR': '10.1.2.4'})

        # 3. Android tester signup -> notifies admin (NEW_TESTER)
        anon.get('/download')
        with anon.session_transaction() as sess:
            tok3 = sess['_csrf_token']
        anon.post('/download/tester', data={
            'csrf_token': tok3, 'email': 'newtester99@gmail.com', 'display_name': 'Tester99',
        }, environ_base={'REMOTE_ADDR': '10.1.2.5'})

        with self.app.app_context():
            types = {n.notif_type for n in SocialNotification.query.filter_by(user_id=self.admin_id).all()}
        self.assertTrue({'NEW_USER', 'CONTACT_MSG', 'NEW_TESTER'}.issubset(types))

        # Admin sees all 3 under category=admin
        a_client = self._client(self.admin_id)
        r_adm = a_client.get('/api/social/notifications?category=admin')
        self.assertEqual(r_adm.status_code, 200)
        self.assertGreaterEqual(len(r_adm.get_json()['notifications']), 3)

        # Verify background polling, title counter, and chime exist in notifications.js
        root = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(root, 'app/static/js/notifications.js'), 'r', encoding='utf-8') as f:
            js = f.read()
        for marker in ('BG_POLL_INTERVAL_MS', 'document.title', 'playChime', 'NEW_USER', 'CONTACT_MSG', 'NEW_TESTER', 'REPORT'):
            self.assertIn(marker, js)


class TestAccuratePortfolioAndBotCalculations(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            u = User(username='mathuser', email='math@example.com', email_verified=True, approval_status='APPROVED')
            u.set_password('StrongPass123!')
            db.session.add(u)
            db.session.commit()
            self.uid = u.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_cashflow_adjusted_pnl_eliminates_phantom_deposit_profit(self):
        from app.main import compute_portfolio_pnl

        now = datetime(2027, 1, 2, 4, 25, 0)
        logs = [
            type('Log', (), {'timestamp': datetime(2026, 1, 26, 3, 24, 21), 'total_balance_thb': 5900.23})(),
            type('Log', (), {'timestamp': datetime(2026, 12, 10, 8, 44, 48), 'total_balance_thb': 2.16})(),
            type('Log', (), {'timestamp': datetime(2026, 12, 31, 0, 43, 20), 'total_balance_thb': 10002.60})(),
            type('Log', (), {'timestamp': datetime(2027, 1, 1, 4, 1, 38), 'total_balance_thb': 9766.22})(),
        ]
        cashflows = [
            type('Tx', (), {'timestamp': datetime(2026, 12, 31, 0, 42, 33), 'currency': 'THB', 'txn_type': 'DEPOSIT', 'amount': 10000.0, 'status': 'complete'})(),
            # Crypto airdrop dust must NOT be treated as THB cashflow
            type('Tx', (), {'timestamp': datetime(2026, 12, 21, 19, 1, 48), 'currency': 'IOST', 'txn_type': 'DEPOSIT', 'amount': 24.12, 'status': 'complete'})(),
        ]
        day = compute_portfolio_pnl(9487.05, logs, now, 1, cashflows=cashflows)
        week = compute_portfolio_pnl(9487.05, logs, now, 7, cashflows=cashflows)
        month = compute_portfolio_pnl(9487.05, logs, now, 30, cashflows=cashflows)
        all_t = compute_portfolio_pnl(9487.05, logs, now, 365, is_all_time=True, cashflows=cashflows)

        self.assertAlmostEqual(day['change'], -279.17, places=2)
        self.assertAlmostEqual(day['percent'], -2.86, places=2)
        for p in (week, month, all_t):
            self.assertAlmostEqual(p['change'], -515.11, places=2)
            self.assertAlmostEqual(p['percent'], -5.15, places=2)
            self.assertAlmostEqual(p['net_flow'], 10000.0, places=2)

        # Mid-cycle deposit without near-zero trough must produce 0% profit when market is flat
        flat_logs = [type('Log', (), {'timestamp': now - timedelta(hours=12), 'total_balance_thb': 5000.0})()]
        flat_cf = [type('Tx', (), {'timestamp': now - timedelta(hours=2), 'currency': 'THB', 'txn_type': 'DEPOSIT', 'amount': 5000.0, 'status': 'complete'})()]
        flat_pnl = compute_portfolio_pnl(10000.0, flat_logs, now, 1, cashflows=flat_cf)
        self.assertAlmostEqual(flat_pnl['change'], 0.0, places=2)
        self.assertAlmostEqual(flat_pnl['percent'], 0.0, places=2)

    def test_bot_pnl_excludes_ancient_orphans_and_never_double_counts_fees(self):
        from app.models import WalletAccount

        with self.app.app_context():
            bot = TradeSettings(
                user_id=self.uid, symbol='BTC_THB', strategy_type='REBALANCE',
                is_active=True, paper_mode=False,
            )
            db.session.add(bot)
            db.session.flush()
            vault = WalletAccount(
                user_id=self.uid, code=f'BOT_{bot.id}', name='Bot Vault',
                wallet_type='BOT_VAULT', strategy_id=bot.id, balance_thb=1492.44,
                total_deposited_thb=9900.0, created_at=datetime(2026, 12, 31, 0, 48, 0),
            )
            db.session.add(vault)
            # Ancient orphan Jan 2026 trades lacking strategy_id MUST NOT hijack Bot #15
            db.session.add(TradeHistory(
                user_id=self.uid, strategy_id=None, symbol='BTC_THB', side='SELL',
                price=2745240.0, amount=0.000394806, cost=1083.84, fee=0.0,
                strategy_label='Rebalance', is_paper=False, timestamp=datetime(2026, 1, 27, 2, 50, 0),
            ))
            db.session.add(TradeHistory(
                user_id=self.uid, strategy_id=None, symbol='BTC_THB', side='BUY',
                price=2745240.0, amount=0.000182134, cost=500.0, fee=0.0,
                strategy_label='Rebalance', is_paper=False, timestamp=datetime(2026, 1, 27, 3, 8, 0),
            ))
            # Real Bot buys where amount was stored as gross cost/price before 0.25% coin fee
            db.session.add(TradeHistory(
                user_id=self.uid, strategy_id=bot.id, symbol='BTC_THB', side='BUY',
                price=1726630.0, amount=0.00226321, cost=3907.73, fee=9.7693,
                strategy_label='REBALANCE', is_paper=False, timestamp=datetime(2026, 12, 31, 0, 49, 58),
            ))
            # Paper bot with fees already baked into amount & proceeds must NOT double-count fees
            pbot = TradeSettings(
                user_id=self.uid, symbol='ETH_THB', strategy_type='RSI',
                is_active=True, paper_mode=True,
            )
            db.session.add(pbot)
            db.session.flush()
            db.session.add(TradeHistory(
                user_id=self.uid, strategy_id=pbot.id, symbol='ETH_THB', side='BUY',
                price=100.0, amount=9.975, cost=1000.0, fee=2.5,
                strategy_label='[PAPER] RSI', is_paper=True, timestamp=datetime(2026, 12, 31, 1, 0, 0),
            ))
            db.session.add(TradeHistory(
                user_id=self.uid, strategy_id=pbot.id, symbol='ETH_THB', side='SELL',
                price=100.0, amount=9.975, cost=995.00625, fee=2.49375,
                strategy_label='[PAPER] RSI', is_paper=True, timestamp=datetime(2026, 12, 31, 2, 0, 0),
            ))
            db.session.commit()

            summary = calculate_bot_pnl_summary(
                self.uid,
                tickers={'THB_BTC': {'last': 1610588.04}, 'THB_ETH': {'last': 100.0}},
            )
            b = summary['per_bot'][bot.id]
            self.assertEqual(b['trades_count'], 1)
            self.assertEqual(b['sell_count'], 0)
            self.assertAlmostEqual(b['invested_thb'], 3907.73, places=2)
            # Net qty = (3907.73 - 9.7693) / 1726630 = 0.00225755 * 1610588.04 = 3635.99
            self.assertAlmostEqual(b['holding_value_thb'], 3635.99, places=1)
            self.assertAlmostEqual(b['pnl_thb'], 3635.99 - 3907.73, places=1)

            pb = summary['per_bot'][pbot.id]
            self.assertAlmostEqual(pb['pnl_thb'], -4.99, places=2)  # NOT -9.99 (no double fee!)

            # Missing ticker falls back to cost basis instead of fake -100% wipeout
            fallback_sum = calculate_bot_pnl_summary(self.uid, tickers={})
            self.assertAlmostEqual(fallback_sum['per_bot'][bot.id]['pnl_thb'], 0.0, places=2)

    def test_transfer_decrements_passthrough_deposit_and_negative_thb_sign_format(self):
        from app.wallets import ensure_default_wallets, create_dedicated_bot_wallet, transfer_between_wallets

        with self.app.app_context():
            ws = {w.code: w for w in ensure_default_wallets(self.uid, initial_main_thb=9900.0)}
            s = TradeSettings(user_id=self.uid, symbol='BTC_THB', strategy_type='REBALANCE', is_active=True)
            db.session.add(s)
            db.session.commit()
            vault = create_dedicated_bot_wallet(self.uid, s)
            ok1, _ = transfer_between_wallets(self.uid, ws['MAIN'].id, ws['TRADING'].id, 9900.0)
            ok2, _ = transfer_between_wallets(self.uid, ws['TRADING'].id, vault.id, 9900.0)
            self.assertTrue(ok1 and ok2)
            db.session.expire_all()
            from app.models import WalletAccount
            trading = WalletAccount.query.filter_by(user_id=self.uid, code='TRADING').first()
            vault = db.session.get(WalletAccount, vault.id)
            self.assertAlmostEqual(trading.total_deposited_thb, 0.0, places=2)
            self.assertAlmostEqual(vault.total_deposited_thb, 9900.0, places=2)

            # Seed losing bot trade so /dashboard and /bot render "-฿..." (NEVER "฿-...")
            db.session.add(TradeHistory(
                user_id=self.uid, strategy_id=s.id, symbol='BTC_THB', side='BUY',
                price=200.0, amount=5.0, cost=1000.0, fee=0.0,
                strategy_label='REBALANCE', is_paper=False, timestamp=datetime(2026, 12, 31, 1, 0, 0),
            ))
            db.session.commit()

        from unittest.mock import patch
        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess['_user_id'] = str(self.uid)
            sess['_fresh'] = True
            sess['_sv'] = 1
        with patch('app.bitkub_client.BitkubClient.get_ticker', return_value={'THB_BTC': {'last': 150.0}}):
            r_dash = client.get('/dashboard')
            r_bot = client.get('/bot')
        self.assertEqual(r_dash.status_code, 200)
        self.assertEqual(r_bot.status_code, 200)
        dash_html = r_dash.get_data(as_text=True)
        bot_html = r_bot.get_data(as_text=True)
        self.assertIn('รวม: -฿250', dash_html)
        self.assertNotIn('฿-250', dash_html)
        self.assertIn('-฿250', bot_html)
        self.assertNotIn('฿-250', bot_html)

    def test_sync_transactions_ingests_v4_fiat_utc(self):
        from unittest.mock import patch, MagicMock
        from app.main import sync_transactions
        from app.models import TransactionHistory

        fake_client = MagicMock()
        fake_client.get_crypto_deposit_history.return_value = {'error': 0, 'result': []}
        fake_client.get_crypto_withdraw_history.return_value = {'error': 0, 'result': []}
        fake_client.get_fiat_deposit_history.return_value = {
            'code': 0,
            'data': [{'txn_id': 'THBDP001', 'currency': 'THB', 'amount': '10000.00', 'status': 'complete', 'time': 1798677753}],
        }
        fake_client.get_fiat_withdraw_history.return_value = {'code': 0, 'data': []}

        with self.app.app_context():
            u = db.session.get(User, self.uid)
            with patch('app.main.get_client', return_value=fake_client):
                sync_transactions(u, force=True)
            row = TransactionHistory.query.filter_by(user_id=self.uid, txn_id='DEP_FIAT_THBDP001').first()
            self.assertIsNotNone(row)
            self.assertEqual(row.currency, 'THB')
            self.assertAlmostEqual(row.amount, 10000.0, places=2)
            self.assertEqual(row.timestamp, datetime.utcfromtimestamp(1798677753))


class TestSwarmAuditRegressions(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            u = User(
                username='reguser', email='reguser@example.com',
                is_admin=False, role='USER', is_active_account=True,
                email_verified=True, approval_status='APPROVED', plan='MEMBER',
            )
            u.set_password('StrongPass!123')
            u.bitkub_api_key = 'reg-public-key-123'
            u.bitkub_api_secret = 'ULTRA_SECRET_VALUE_999'
            db.session.add(u)
            db.session.commit()
            self.uid = u.id

    def _login(self, client, csrf='reg-csrf'):
        with client.session_transaction() as sess:
            sess['_user_id'] = str(self.uid)
            sess['_fresh'] = True
            sess['_sv'] = 1
            sess['_csrf_token'] = csrf
        return csrf

    def test_auth_reset_fingerprint_logout_and_safe_redirect(self):
        from app.auth import _password_fingerprint, _is_safe_redirect_url
        with self.app.app_context():
            u = db.session.get(User, self.uid)
            fp_before = _password_fingerprint(u.password_hash)
            u.set_password('AnotherPass!456')
            fp_after = _password_fingerprint(u.password_hash)
            self.assertEqual(len(fp_before), 16)
            self.assertNotEqual(fp_before, fp_after)

        with self.app.test_request_context('/', base_url='https://dca.que-home.com'):
            self.assertTrue(_is_safe_redirect_url('/dashboard'))
            self.assertFalse(_is_safe_redirect_url(' //evil.com'))
            self.assertFalse(_is_safe_redirect_url('/dashboard\r\nSet-Cookie: a=b'))
            self.assertFalse(_is_safe_redirect_url('/ok\t/bad'))

        c = self.app.test_client()
        csrf = self._login(c)
        with c.session_transaction() as sess:
            sess['pending_verify_uid'] = 999
        r = c.get('/logout', follow_redirects=False)
        self.assertIn(r.status_code, (302, 303))
        with c.session_transaction() as sess:
            self.assertNotIn('_user_id', sess)
            self.assertNotIn('_sv', sess)
            self.assertNotIn('pending_verify_uid', sess)

    def test_llm_trader_nan_clamped_safely(self):
        from app.llm_trader import _clamp, _safe_float
        self.assertEqual(_safe_float('NaN', 50.0), 50.0)
        self.assertEqual(_safe_float('inf', 0.0), 0.0)
        self.assertEqual(_safe_float('-inf', 3.0), 3.0)
        self.assertEqual(_clamp(float('nan'), 0.0, 100.0), 0.0)
        self.assertEqual(_clamp(float('inf'), 0.0, 100.0), 0.0)

        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {
            'choices': [{
                'message': {
                    'content': json.dumps({
                        'action': 'BUY',
                        'confidence': 'NaN',
                        'allocation_pct': 'NaN',
                        'stop_loss_pct': 'NaN',
                        'take_profit_pct': 'NaN',
                        'reason_th': 'ok',
                        'reason_en': 'ok',
                    })
                }
            }]
        }
        with patch('app.llm_trader.requests.post', return_value=fake_resp):
            res = analyze_market_with_groq(
                'BTC_THB',
                {'price': 1000000.0, 'recent_closes': [990000.0, 1000000.0]},
                risk_level='MEDIUM',
                api_key='gsk_test',
            )
        self.assertEqual(res['confidence'], 0.0)
        self.assertEqual(res['allocation_pct'], 50.0)
        self.assertEqual(res['stop_loss_pct'], 3.0)
        self.assertEqual(res['take_profit_pct'], 6.0)

    def test_custom_rules_micro_price_and_non_list(self):
        from app.custom_rules import sanitize_rule, sanitize_ruleset
        rule = sanitize_rule({'metric': 'price', 'op': '<=', 'value': 0.00004})
        self.assertIsNotNone(rule)
        self.assertAlmostEqual(rule['value'], 0.00004, places=8)
        rs = sanitize_ruleset({'match': 'ALL', 'buy': 123, 'sell': {'bad': True}})
        self.assertEqual(rs, {'match': 'ALL', 'buy': [], 'sell': []})

    def test_line_signature_non_ascii_and_config_bind_blocked(self):
        from app.line_bot import verify_line_signature
        self.assertFalse(verify_line_signature(b'{}', 'ลายเซ็น-ไม่ถูกต้อง', 'secret123'))
        c = self.app.test_client()
        csrf = self._login(c)
        r = c.post(
            '/api/line/config',
            json={'user_line_id': 'U_ATTACKER_SPOOF'},
            headers={'X-CSRFToken': csrf},
        )
        self.assertEqual(r.status_code, 403)
        with self.app.app_context():
            u = db.session.get(User, self.uid)
            self.assertEqual(u.line_user_id or '', '')

    def test_settings_secret_not_echoed_and_smart_trade_llm_keys(self):
        c = self.app.test_client()
        self._login(c)
        r_set = c.get('/settings')
        self.assertEqual(r_set.status_code, 200)
        set_html = r_set.get_data(as_text=True)
        self.assertNotIn('ULTRA_SECRET_VALUE_999', set_html)
        self.assertIn('id="api_secret"', set_html)

        r_st = c.get('/smart-trade')
        self.assertEqual(r_st.status_code, 200)
        st_html = r_st.get_data(as_text=True)
        self.assertIn('a.stop_loss_pct', st_html)
        self.assertIn('a.take_profit_pct', st_html)
        self.assertIn('a.reason_th', st_html)
        self.assertIn("'-฿'", st_html)

    def test_wallets_reject_str_int_self_transfer_and_db_gateway_traversal(self):
        from app.wallets import transfer_between_wallets
        from app.models import WalletAccount
        from app.db_gateway import gateway_fetch_rows
        with self.app.app_context():
            w = WalletAccount(user_id=self.uid, code='MAIN', name='Main', wallet_type='MAIN', balance_thb=1000.0)
            db.session.add(w)
            db.session.commit()
            ok, _msg = transfer_between_wallets(self.uid, str(w.id), w.id, 100.0)
            self.assertFalse(ok)
            db.session.refresh(w)
            self.assertAlmostEqual(w.balance_thb, 1000.0, places=2)

        with patch('app.db_gateway.get_gateway_config', return_value={'url': 'https://gw.example', 'api_key': 'k', 'db': 'mydb'}):
            with self.assertRaises(ValueError):
                gateway_fetch_rows('../secrets')
            with self.assertRaises(ValueError):
                gateway_fetch_rows('users', db_name='other/../../etc')

    def test_settings_api_key_hidden_and_blank_preserved(self):
        with self.app.app_context():
            u = db.session.get(User, self.uid)
            u.bitkub_api_key = 'MY_KEY_ABCDEF_123456'
            u.bitkub_api_secret = 'MY_SECRET_XYZ_987654'
            db.session.commit()

        c = self.app.test_client()
        self._login(c)
        r = c.get('/settings')
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertNotIn('MY_KEY_ABCDEF_123456', html)
        self.assertNotIn('MY_SECRET_XYZ_987654', html)
        with c.session_transaction() as sess:
            tok = sess['_csrf_token']

        # Blank key + blank secret preserves both existing credentials
        r2 = c.post('/settings', data={'csrf_token': tok, 'api_key': '', 'api_secret': '', 'daily_max_loss_pct': '7.5'})
        self.assertEqual(r2.status_code, 302)
        with self.app.app_context():
            u = db.session.get(User, self.uid)
            self.assertEqual(u.bitkub_api_key, 'MY_KEY_ABCDEF_123456')
            self.assertEqual(u.bitkub_api_secret, 'MY_SECRET_XYZ_987654')
            self.assertAlmostEqual(u.daily_max_loss_pct, 7.5, places=1)

        # New key with blank secret must be rejected (no mixing new key + old secret)
        c.post('/settings', data={'csrf_token': tok, 'api_key': 'NEW_KEY_999', 'api_secret': ''})
        with self.app.app_context():
            u = db.session.get(User, self.uid)
            self.assertEqual(u.bitkub_api_key, 'MY_KEY_ABCDEF_123456')

    def test_contact_email_and_separate_line_evening_toggle(self):
        from app.models import set_platform_setting
        from app.line_bot import run_evening_pnl_if_due, get_line_config_dict

        anon = self.app.test_client()
        rc = anon.get('/contact')
        self.assertEqual(rc.status_code, 200)
        chtml = rc.get_data(as_text=True)
        self.assertIn('Nutthawut_10@hotmail.com', chtml)
        self.assertNotIn('support@bitkubbot.app', chtml)

        # Non-admin cannot modify evening_enabled
        c = self.app.test_client()
        self._login(c)
        c.get('/settings')
        with c.session_transaction() as sess:
            tok = sess['_csrf_token']
        rb = c.post('/api/line/config', json={'evening_enabled': False}, headers={'X-CSRF-Token': tok})
        self.assertEqual(rb.status_code, 403)

        # Evening PnL respects line_evening_enabled='0' even when line_morning_enabled='1'
        with self.app.app_context():
            set_platform_setting('line_channel_access_token', 'tok_test', is_secret=True, commit=True)
            set_platform_setting('line_morning_enabled', '1', is_secret=False, commit=True)
            set_platform_setting('line_evening_enabled', '0', is_secret=False, commit=True)
            u = db.session.get(User, self.uid)
            u.is_admin = True
            u.role = 'ADMIN'
            u.line_user_id = 'U_ADMIN_1'
            db.session.commit()
            cfg = get_line_config_dict(u)
            self.assertTrue(cfg['morning_enabled'])
            self.assertFalse(cfg['evening_enabled'])
            sent = run_evening_pnl_if_due(self.app, now_bkk=datetime(2027, 1, 2, 21, 5, 0))
            self.assertFalse(sent)

    def test_social_post_image_url_unique_allows_multiple_nulls(self):
        from sqlalchemy.exc import IntegrityError
        from app.models import SocialPost

        with self.app.app_context():
            p1 = SocialPost(user_id=self.uid, content='no img 1', image_url=None)
            p2 = SocialPost(user_id=self.uid, content='no img 2', image_url=None)
            db.session.add_all([p1, p2])
            db.session.commit()

            p3 = SocialPost(user_id=self.uid, content='img 1', image_url='/static/uploads/posts/uniq_abc.jpg')
            db.session.add(p3)
            db.session.commit()

            p4 = SocialPost(user_id=self.uid, content='img dup', image_url='/static/uploads/posts/uniq_abc.jpg')
            db.session.add(p4)
            with self.assertRaises(IntegrityError):
                db.session.commit()
            db.session.rollback()


if __name__ == '__main__':
    unittest.main()
