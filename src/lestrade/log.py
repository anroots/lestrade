"""JSON-lines logging for lestrade and gunicorn; named log.py to avoid shadowing stdlib logging."""

import json
import logging
import re
import sys
from datetime import UTC, datetime

# Context fields that callers pass with extra=, copied into the JSON object when present.
CONTEXT_FIELDS = (
    "route",
    "group_key",
    "status",
    "alert_count",
    "fingerprints",
    "alertname",
    "kind",
    "outcome",
    "duration_ms",
    "holmes_request_id",
    "tool_calls",
    "destination_scheme",
    "error",
    "dropped",
    "drained",
    "http_method",
    "path",
    "status_code",
)

# Access logs for these paths are noise: probes and scrapes.
QUIET_PATHS = frozenset({"/-/healthy", "/-/ready", "/metrics"})

_URI = re.compile(r"\b([a-zA-Z][a-zA-Z0-9+.-]*)://[^\s'\"<>]+")


def redact_uris(text: str) -> str:
    """Reduce every URI in text to its scheme, e.g. ``discord://…``."""
    return _URI.sub(lambda m: f"{m.group(1)}://…", text)


class JSONFormatter(logging.Formatter):
    """Formats a record as one JSON object: ts, level, logger, msg, context fields, exc."""

    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": datetime.fromtimestamp(record.created, UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.name == "gunicorn.access" and isinstance(record.args, dict):
            atoms = record.args
            out["http_method"] = atoms.get("m")
            out["path"] = atoms.get("U")
            out["status_code"] = _int_or_none(atoms.get("s"))
            out["duration_ms"] = _int_or_none(atoms.get("M"))
        for field in CONTEXT_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                out[field] = value
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        elif record.exc_text:
            out["exc"] = record.exc_text
        return json.dumps(out, default=str, ensure_ascii=False)


def _int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class QuietPathsFilter(logging.Filter):
    """Drops gunicorn access-log records for health, readiness and metrics requests."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        return not (isinstance(args, dict) and args.get("U") in QUIET_PATHS)


class RedactThirdPartyFilter(logging.Filter):
    """Redacts URIs in records from Apprise, whose messages may carry Destination credentials."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == "apprise" or record.name.startswith("apprise."):
            record.msg = redact_uris(record.getMessage())
            record.args = None
        return True


def logconfig_dict(level: str) -> dict:
    """A logging.config.dictConfig dict for gunicorn and the app, all JSON on stdout."""
    handler = {
        "class": "logging.StreamHandler",
        "formatter": "json",
        "filters": ["redact"],
        "stream": "ext://sys.stdout",
    }
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"json": {"()": "lestrade.log.JSONFormatter"}},
        "filters": {
            "redact": {"()": "lestrade.log.RedactThirdPartyFilter"},
            "quiet": {"()": "lestrade.log.QuietPathsFilter"},
        },
        "handlers": {
            "stdout": handler,
            "access": {**handler, "filters": ["redact", "quiet"]},
        },
        "root": {"level": level, "handlers": ["stdout"]},
        "loggers": {
            "gunicorn.error": {"level": level, "handlers": ["stdout"], "propagate": False},
            "gunicorn.access": {"level": "INFO", "handlers": ["access"], "propagate": False},
            # Apprise is chatty at INFO and DEBUG may include payloads.
            "apprise": {"level": "WARNING"},
        },
    }


def setup_logging(level: str) -> None:
    """Configure JSON logging outside gunicorn (check-config, tests)."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JSONFormatter())
    handler.addFilter(RedactThirdPartyFilter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    logging.getLogger("apprise").setLevel(logging.WARNING)
