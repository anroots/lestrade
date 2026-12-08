"""Entry point: validate the config, then exec gunicorn (or ``lestrade check-config``)."""

import json
import os
import sys

from .config import ConfigError, load

USAGE = "usage: lestrade [check-config]"
APP = "lestrade.app:create_wsgi_app()"


def gunicorn_argv(conf: str) -> list[str]:
    return [sys.executable, "-m", "gunicorn", "--config", conf, APP]


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    if args not in ([], ["check-config"]):
        sys.exit(USAGE)
    try:
        cfg = load()
    except ConfigError as e:
        sys.exit(f"configuration error: {e}")
    if args == ["check-config"]:
        print(json.dumps(cfg.redacted(), indent=2))
        return
    conf = os.environ.get("LESTRADE_GUNICORN_CONFIG") or "gunicorn.conf.py"
    if not os.path.isfile(conf):
        sys.exit(f"configuration error: gunicorn config {conf} not found")
    argv_ = gunicorn_argv(conf)
    os.execv(argv_[0], argv_)


if __name__ == "__main__":
    main()
