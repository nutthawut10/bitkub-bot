import logging
import threading

from apscheduler.schedulers.background import BackgroundScheduler

from app import create_app, db
from app.models import TradeSettings, User
from app.trading import dispatch_strategy, execute_smart_rebalance

logger = logging.getLogger(__name__)

_job_lock = threading.Lock()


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
    scheduler.start()
    return scheduler
