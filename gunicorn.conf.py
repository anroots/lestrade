"""gunicorn settings: one gthread worker process, JSON logs, and a SIGTERM that drains the pool."""

import signal
import threading

from lestrade.config import load
from lestrade.log import logconfig_dict as _logconfig_dict

_cfg = load()

bind = f"0.0.0.0:{_cfg.server.port}"
# One process: the queue, dedup memory and metrics live in it (ADR-0002).
workers = 1
worker_class = "gthread"
threads = _cfg.server.threads
# Leave room for the pool to drain (workers.shutdown_timeout) before gunicorn kills the worker.
graceful_timeout = _cfg.workers.shutdown_timeout + 15
keepalive = 5
# Heartbeat files in tmpfs, so a read-only root filesystem works.
worker_tmp_dir = "/dev/shm"
# The control socket would be created under $HOME, which is read-only in the image.
control_socket_disable = True
accesslog = "-"
access_log_format = "%(m)s %(U)s %(s)s"
logconfig_dict = _logconfig_dict(_cfg.log_level)
preload_app = False


def post_worker_init(worker):
    """In the worker process: on SIGTERM, go unready, drain the pool, then let gunicorn exit.

    HTTP keeps being served while the pool drains, so /-/ready answers 503 and new webhooks get
    503 instead of a refused connection.
    """
    runtime = worker.wsgi.extensions["lestrade"]

    def drain():
        runtime.shutdown()
        worker.alive = False

    def on_sigterm(_signum, _frame):
        if runtime.shutting_down:
            return
        runtime.shutting_down = True
        threading.Thread(target=drain, name="lestrade-shutdown", daemon=True).start()

    signal.signal(signal.SIGTERM, on_sigterm)
