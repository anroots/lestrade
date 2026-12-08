import json
import logging

from lestrade.log import JSONFormatter, QuietPathsFilter, logconfig_dict, redact_uris


def _record(name="lestrade.test", msg="hello", args=None, **extra):
    rec = logging.LogRecord(name, logging.INFO, __file__, 1, msg, args, None)
    for k, v in extra.items():
        setattr(rec, k, v)
    return rec


def test_base_and_context_fields():
    out = json.loads(JSONFormatter().format(_record(route="default", outcome="accepted")))
    assert set(out) == {"ts", "level", "logger", "msg", "route", "outcome"}
    assert out["ts"].endswith("Z") and "T" in out["ts"]
    assert out["level"] == "INFO" and out["logger"] == "lestrade.test"


def test_exception_field():
    try:
        raise ValueError("x")
    except ValueError:
        import sys

        rec = _record()
        rec.exc_info = sys.exc_info()
    out = json.loads(JSONFormatter().format(rec))
    assert "ValueError: x" in out["exc"]


def test_gunicorn_access_record():
    atoms = {"m": "POST", "U": "/webhook", "s": "202", "M": "3"}
    rec = _record("gunicorn.access", "%(m)s %(U)s %(s)s", (atoms,))
    out = json.loads(JSONFormatter().format(rec))
    assert out["msg"] == "POST /webhook 202"
    assert out["status_code"] == 202 and out["path"] == "/webhook"


def test_quiet_paths_filter():
    f = QuietPathsFilter()
    for path, keep in (("/-/healthy", False), ("/metrics", False), ("/webhook", True)):
        assert f.filter(_record("gunicorn.access", "x", ({"U": path},))) is keep


def test_redact_uris():
    assert redact_uris("bad url tgram://bot/chat and json://h:1/p") == (
        "bad url tgram://… and json://…"
    )


def test_logconfig_dict_is_valid():
    import logging.config

    logging.config.dictConfig(logconfig_dict("INFO"))
    try:
        assert isinstance(logging.getLogger().handlers[0].formatter, JSONFormatter)
    finally:
        logging.getLogger().handlers.clear()
