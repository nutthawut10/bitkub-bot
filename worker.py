"""
Standalone High-Scale Level A Worker for Bitkub Bot.
Run this process separately when scaling Web servers with ENABLE_SCHEDULER=0.
"""
import os
import signal
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import create_app
from app.scheduler import run_scheduler


def main():
    app = create_app()
    scheduler = run_scheduler(app)
    print('[worker] Bitkub Bot Scheduler Worker started (Ctrl+C to stop)', flush=True)

    stop_flag = {'stop': False}

    def _handle_signal(signum, _frame):
        print(f'[worker] Received signal {signum}, shutting down gracefully...', flush=True)
        stop_flag['stop'] = True

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, 'SIGTERM'):
        signal.signal(signal.SIGTERM, _handle_signal)

    try:
        while not stop_flag['stop']:
            time.sleep(1.0)
    finally:
        try:
            scheduler.shutdown(wait=False)
        except Exception:
            pass
        print('[worker] Shutdown complete.', flush=True)


if __name__ == '__main__':
    main()
