import logging
import threading
import time
from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler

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


def run_strategy_cycle(app):
    """
    Execute one full cycle of all active strategies inside app.app_context().
    Protected by a non-blocking lock so overlapping runs never collide,
    and isolates exceptions per strategy so one failure never stops the loop.
    """
    if not _job_lock.acquire(blocking=False):
        logger.warning("Previous scheduler cycle still running; skipping overlapping run.")
        return False

    try:
        with app.app_context():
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

            try:
                strategies = TradeSettings.query.filter_by(is_active=True).all()
            except Exception as exc:
                logger.error("Scheduler failed to load active strategies: %s", exc)
                db.session.rollback()
                return False

            rebalance_strategies = []
            plan_cache = {}

            for strat in strategies:
                try:
                    # Enforce SaaS plan expiry on LIVE bots (paper_mode=True continues free)
                    if not bool(getattr(strat, 'paper_mode', False)):
                        uid = strat.user_id
                        if uid not in plan_cache:
                            u_obj = db.session.get(User, uid)
                            plan_cache[uid] = bool(u_obj.has_active_plan) if u_obj is not None else False
                        if not plan_cache[uid]:
                            logger.info(
                                "Skipping live strategy id=%s (user_id=%s): plan expired",
                                getattr(strat, 'id', None),
                                uid,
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
                    logger.error("Error executing rebalance group: %s", exc)
                    try:
                        db.session.rollback()
                    except Exception:
                        pass

            try:
                db.session.remove()
            except Exception:
                pass
        global _last_cycle_monotonic
        _last_cycle_monotonic = time.monotonic()
        return True
    finally:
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
    scheduler.start()
    return scheduler
