import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import text

from app import create_app, db
from app.models import AuditLog, PortfolioLog, TradeSettings, User, WebhookLog
from app.trading import dispatch_strategy, execute_smart_rebalance

logger = logging.getLogger(__name__)

_job_lock = threading.Lock()
_last_cycle_monotonic = None


def get_scheduler_last_run_sec_ago():
    if _last_cycle_monotonic is None:
        return None
    return round(max(0.0, time.monotonic() - _last_cycle_monotonic), 1)


def prune_old_logs_cycle(app):
    """Retain 90 days of AuditLog/WebhookLog and 365 days of PortfolioLog."""
    with app.app_context():
        try:
            now_utc = datetime.utcnow()
            cut_90 = now_utc - timedelta(days=90)
            cut_365 = now_utc - timedelta(days=365)
            AuditLog.query.filter(AuditLog.created_at < cut_90).delete(synchronize_session=False)
            WebhookLog.query.filter(WebhookLog.timestamp < cut_90).delete(synchronize_session=False)
            PortfolioLog.query.filter(PortfolioLog.timestamp < cut_365).delete(synchronize_session=False)
            db.session.commit()
        except Exception as exc:
            logger.warning("Daily log retention cleanup skipped: %s", exc)
            try:
                db.session.rollback()
            except Exception:
                pass


def _try_mysql_distributed_lock(app, lock_name='bitkub_bot_scheduler'):
    """Acquire non-blocking MySQL GET_LOCK on a dedicated connection.

    Returns (acquired: bool, lock_conn). Keeps lock_conn open until release so
    session commits/rollbacks/removes inside the cycle never run RELEASE_LOCK on
    a different pooled connection.
    """
    db_uri = str(app.config.get('SQLALCHEMY_DATABASE_URI') or '').lower()
    if not db_uri.startswith('mysql'):
        return True, None
    lock_conn = None
    try:
        lock_conn = db.engine.connect()
        res = lock_conn.execute(text('SELECT GET_LOCK(:name, 0)'), {'name': lock_name}).scalar()
        if int(res or 0) == 1:
            return True, lock_conn
        lock_conn.close()
        return False, None
    except Exception as exc:
        logger.warning('MySQL GET_LOCK failed; skipping cycle to avoid duplicate trading: %s', exc)
        if lock_conn is not None:
            try:
                lock_conn.close()
            except Exception:
                pass
        return False, None


def _release_mysql_distributed_lock(lock_conn, lock_name='bitkub_bot_scheduler'):
    if lock_conn is None:
        return
    try:
        lock_conn.execute(text('SELECT RELEASE_LOCK(:name)'), {'name': lock_name})
    except Exception:
        pass
    finally:
        try:
            lock_conn.close()
        except Exception:
            pass


def _run_user_strategy_group(app, user_id, strategy_ids):
    """Execute all active strategies for a single user in its own app_context & DB session."""
    with app.app_context():
        try:
            u_obj = db.session.get(User, user_id)
            can_use = bool(getattr(u_obj, 'can_use_app', False)) if u_obj is not None else False
            has_plan = bool(u_obj.has_active_plan) if u_obj is not None else False
            rebalance_strategies = []

            for sid in strategy_ids:
                strat = db.session.get(TradeSettings, sid)
                if not strat or not strat.is_active:
                    continue
                try:
                    if not can_use:
                        logger.info(
                            "Skipping strategy id=%s (user_id=%s): account not approved or inactive",
                            getattr(strat, 'id', None),
                            user_id,
                        )
                        continue
                    if not bool(getattr(strat, 'paper_mode', False)) and not has_plan:
                        logger.info(
                            "Skipping live strategy id=%s (user_id=%s): plan expired",
                            getattr(strat, 'id', None),
                            user_id,
                        )
                        continue
                    stype = str(getattr(strat, 'strategy_type', '') or '').strip().upper()
                    if stype == 'REBALANCE':
                        rebalance_strategies.append(strat)
                    else:
                        dispatch_strategy(strat)
                except Exception as exc:
                    logger.error(
                        "Error processing strategy id=%s (%s %s): %s",
                        getattr(strat, 'id', None),
                        getattr(strat, 'strategy_type', None),
                        getattr(strat, 'symbol', None),
                        exc,
                    )
                    try:
                        db.session.rollback()
                    except Exception:
                        pass

            if rebalance_strategies:
                try:
                    execute_smart_rebalance(rebalance_strategies)
                except Exception as exc:
                    logger.error("Error executing rebalance group (user_id=%s): %s", user_id, exc)
                    try:
                        db.session.rollback()
                    except Exception:
                        pass
        finally:
            try:
                db.session.remove()
            except Exception:
                pass


def run_strategy_cycle(app):
    """
    Execute one full cycle of all active strategies inside app.app_context().
    High-Scale Level A:
      - Process-local non-blocking lock + optional MySQL GET_LOCK('bitkub_bot_scheduler', 0)
      - Shared Bitkub ticker warm-up before fan-out
      - Per-user parallel execution via ThreadPoolExecutor(max_workers=8) with isolated DB sessions
    """
    if not _job_lock.acquire(blocking=False):
        logger.warning("Previous scheduler cycle still running; skipping overlapping run.")
        return False

    lock_conn = None
    try:
        with app.app_context():
            acquired, lock_conn = _try_mysql_distributed_lock(app)
            if not acquired:
                logger.info("Another worker holds MySQL GET_LOCK('bitkub_bot_scheduler'); skipping cycle.")
                return False

            # 0. Run due Auto-Save Wallet DCA rules FIRST so topped-up cash is ready for bots this cycle
            try:
                from app.wallets import run_wallet_dca_rules_cycle
                run_wallet_dca_rules_cycle(app)
            except Exception as exc:
                logger.warning("Wallet DCA rules cycle error: %s", exc)
                try:
                    db.session.rollback()
                except Exception:
                    pass

            # 1. Pre-warm shared ticker cache once for all users
            try:
                from app.bitkub_client import BitkubClient
                if not app.config.get('TESTING', False):
                    BitkubClient('', '').get_ticker()
            except Exception:
                pass

            try:
                strategies = TradeSettings.query.filter_by(is_active=True).all()
            except Exception as exc:
                logger.error("Scheduler failed to load active strategies: %s", exc)
                db.session.rollback()
                return False

            # Group strategy IDs by user_id for thread-safe per-user fan-out
            user_groups = {}
            for strat in strategies:
                user_groups.setdefault(strat.user_id, []).append(strat.id)

            db_uri = str(app.config.get('SQLALCHEMY_DATABASE_URI') or '').lower()
            use_parallel = (
                len(user_groups) > 1
                and ':memory:' not in db_uri
                and not db_uri.startswith('sqlite:///:memory:')
            )

            if use_parallel:
                try:
                    raw_workers = int(os.environ.get('SCHEDULER_WORKERS', '8'))
                except (TypeError, ValueError):
                    raw_workers = 8
                max_workers = max(1, min(raw_workers, len(user_groups)))
                with ThreadPoolExecutor(max_workers=max_workers) as pool:
                    futures = [
                        pool.submit(_run_user_strategy_group, app, uid, sids)
                        for uid, sids in user_groups.items()
                    ]
                    for fut in as_completed(futures):
                        try:
                            fut.result()
                        except Exception as exc:
                            logger.error("Parallel user strategy worker failed: %s", exc)
            else:
                for uid, sids in user_groups.items():
                    _run_user_strategy_group(app, uid, sids)

            if lock_conn is not None:
                _release_mysql_distributed_lock(lock_conn)
                lock_conn = None

            try:
                db.session.remove()
            except Exception:
                pass
        global _last_cycle_monotonic
        _last_cycle_monotonic = time.monotonic()
        return True
    finally:
        if lock_conn is not None:
            _release_mysql_distributed_lock(lock_conn)
        _job_lock.release()


def run_scheduler(app=None):
    """
    Start daemon-safe BackgroundScheduler that runs every 1 minute.
    Accepts an existing Flask `app` to avoid creating duplicate app instances.
    """
    flask_app = app if app is not None else create_app()
    scheduler = BackgroundScheduler(daemon=True)

    scheduler.add_job(
        func=run_strategy_cycle,
        args=[flask_app],
        trigger='interval',
        minutes=1,
        id='bitkub_strategy_cycle',
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )

    from app.line_bot import (
        check_price_alerts_cycle,
        run_evening_pnl_if_due,
        run_morning_briefing_if_due,
    )
    scheduler.add_job(
        func=run_morning_briefing_if_due,
        args=[flask_app],
        trigger='interval',
        minutes=1,
        id='line_morning_briefing',
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    scheduler.add_job(
        func=run_evening_pnl_if_due,
        args=[flask_app],
        trigger='interval',
        minutes=1,
        id='line_evening_pnl',
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    scheduler.add_job(
        func=check_price_alerts_cycle,
        args=[flask_app],
        trigger='interval',
        minutes=1,
        id='line_price_alerts',
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )

    from app.simulation import process_all_open_sim_orders
    scheduler.add_job(
        func=process_all_open_sim_orders,
        args=[flask_app],
        trigger='interval',
        minutes=1,
        id='sim_limit_orders',
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )

    from app.smart_trade import evaluate_smart_trades_cycle
    scheduler.add_job(
        func=evaluate_smart_trades_cycle,
        args=[flask_app],
        trigger='interval',
        minutes=1,
        id='smart_trade_evaluator',
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    scheduler.add_job(
        func=prune_old_logs_cycle,
        args=[flask_app],
        trigger='interval',
        hours=24,
        id='daily_log_retention',
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )

    from app.entitlements import grant_monthly_tier_credits_cycle
    scheduler.add_job(
        func=grant_monthly_tier_credits_cycle,
        args=[flask_app],
        trigger='interval',
        hours=24,
        id='monthly_tier_credits',
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    scheduler.start()
    return scheduler
