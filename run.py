import os
import sys
import socket
import subprocess
import webbrowser
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import create_app
from app.scheduler import run_scheduler

app = create_app()
APP_MARKER = 'Stupid Bot'
DEFAULT_PORT = 4500
URL_FILE = os.path.join(ROOT, '.server-url')


def is_our_app_running(port):
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=2) as resp:
            body = resp.read(256).decode('utf-8', errors='ignore')
            return resp.status == 200 and APP_MARKER in body
    except Exception:
        return False


def kill_port(port):
    """Stop any process listening on the given port (Windows)."""
    try:
        result = subprocess.run(
            ['netstat', '-ano'],
            capture_output=True, text=True, timeout=10, check=False
        )
        pids = set()
        needle = f':{port}'
        for line in result.stdout.splitlines():
            if 'LISTENING' in line and needle in line:
                parts = line.split()
                if parts and parts[-1].isdigit():
                    pids.add(parts[-1])
        for pid in pids:
            subprocess.run(
                ['taskkill', '/F', '/PID', pid],
                capture_output=True, timeout=5, check=False
            )
    except Exception as e:
        print(f'  Warning: could not free port {port}: {e}')


def save_url(url):
    try:
        with open(URL_FILE, 'w', encoding='utf-8') as f:
            f.write(url + '\n')
    except OSError:
        pass


def print_banner(url):
    print('\n========================================', flush=True)
    print('  Stupid Bot is running', flush=True)
    print(f'  >>> {url}/login <<<', flush=True)
    print('  (use 127.0.0.1, NOT localhost, if browser fails)', flush=True)
    print('========================================\n', flush=True)


def run_server(port):
    url = f'http://127.0.0.1:{port}'
    save_url(url)
    print_banner(url)

    if os.environ.get('OPEN_BROWSER', '1') != '0':
        webbrowser.open(f'{url}/login')

    if os.environ.get('ENABLE_SCHEDULER', '1') != '0':
        run_scheduler(app)
    else:
        print('  Scheduler: DISABLED (ENABLE_SCHEDULER=0; run worker.py separately)', flush=True)

    # Prefer waitress (stable, no reloader bugs). Fallback to Flask dev server.
    try:
        from waitress import serve
        threads = int(os.environ.get('WAITRESS_THREADS', '16'))
        print(f'  Server: Waitress on 0.0.0.0:{port} (threads={threads})\n')
        serve(
            app,
            host='0.0.0.0',
            port=port,
            threads=threads,
            channel_timeout=60,
            connection_limit=400,
            # Nginx terminates TLS on localhost; trust its forwarded proto/host.
            trusted_proxy='127.0.0.1',
            trusted_proxy_headers={'x-forwarded-for', 'x-forwarded-proto', 'x-forwarded-host'},
        )
    except ImportError:
        print(f'  Server: Flask dev on 0.0.0.0:{port}\n')
        app.run(host='0.0.0.0', port=port, debug=False, use_reloader=False, threaded=True)


if __name__ == '__main__':
    port = int(os.environ.get('PORT', os.environ.get('FLASK_PORT', DEFAULT_PORT)))
    restart = '--restart' in sys.argv or os.environ.get('RESTART', '0') == '1'

    if restart:
        print(f'  Restarting: freeing port {port}...')
        kill_port(port)
        import time
        time.sleep(1)

    if is_our_app_running(port) and not restart:
        url = f'http://127.0.0.1:{port}'
        save_url(url)
        print('\n========================================')
        print('  Stupid Bot is ALREADY RUNNING')
        print(f'  >>> {url}/login <<<')
        print('  Run start.bat to restart the server')
        print('========================================\n')
        if os.environ.get('OPEN_BROWSER', '1') != '0':
            webbrowser.open(f'{url}/login')
        sys.exit(0)

    # If port still occupied by another app, try to free it once
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(('0.0.0.0', port))
        except OSError:
            print(f'  Port {port} is busy, trying to free it...')
            kill_port(port)
            import time
            time.sleep(1)

    run_server(port)
