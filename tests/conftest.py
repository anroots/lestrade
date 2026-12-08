import copy
import json
import logging
from pathlib import Path

import pytest

from lestrade.config import config_from_dict
from lestrade.log import JSONFormatter, RedactThirdPartyFilter
from lestrade.payload import parse_alert_group

FIXTURES = Path(__file__).parent / "fixtures" / "alertmanager"
HOLMES_URL = "http://holmes.test"

BASE_CONFIG = {
    "holmes": {"url": HOLMES_URL},
    "routes": {
        "default": {"urls": ["fake://default"], "resolved_mode": "notify"},
        "oncall": {"urls": ["fake://oncall-1", "fake://oncall-2"], "resolved_mode": "verify"},
        "quiet": {"urls": ["fake://quiet"], "resolved_mode": "skip"},
    },
}


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def group_fixture(name: str):
    return parse_alert_group(load_fixture(name))


def make_config(overrides: dict | None = None, env: dict | None = None, **top):
    data = copy.deepcopy(BASE_CONFIG)
    for key, value in {**(overrides or {}), **top}.items():
        if key != "routes" and isinstance(value, dict) and isinstance(data.get(key), dict):
            data[key] = {**data[key], **value}
        else:
            data[key] = value
    data.setdefault("secrets_dir", "/nonexistent")
    return config_from_dict(data, env)


INVESTIGATION = {
    "summary": "Pod bar crash loops because its config map is missing.",
    "root_cause": "ConfigMap foo/bar-config was deleted.",
    "suggested_fix": "Restore the ConfigMap from Git.",
    "confidence": "medium",
    "verdict": "actionable",
    "evidence": ["Container exits with 'config not found'", "ConfigMap absent"],
}

VERIFICATION = {
    "summary": "PodCrashLooping cleared.",
    "stabilization": "The ConfigMap was restored and the pod restarted.",
    "residual_risk": "Low.",
    "follow_up": "none",
}


def holmes_response(analysis, *, tool_calls: int = 3, request_id: str | None = "req-1") -> dict:
    body = {
        "analysis": analysis if isinstance(analysis, str) else json.dumps(analysis),
        "conversation_history": [],
        "tool_calls": [{"tool_call_id": str(i)} for i in range(tool_calls)],
    }
    if request_id:
        body["metadata"] = {"request_id": request_id}
    return body


class FakeApprise:
    """Stands in for apprise.Apprise. URIs containing 'fail' return False, 'boom' raise,
    'invalid' are rejected by add()."""

    sent: list[dict] = []

    def __init__(self):
        self.uri = None

    def add(self, uri):
        if "invalid" in uri:
            return False
        self.uri = uri
        return True

    def notify(self, title, body, body_format, notify_type):
        if "boom" in self.uri:
            raise RuntimeError(f"cannot reach {self.uri}")
        if "fail" in self.uri:
            return False
        FakeApprise.sent.append(
            {"uri": self.uri, "title": title, "body": body, "type": str(notify_type)}
        )
        return True


@pytest.fixture
def fake_apprise():
    FakeApprise.sent = []
    yield FakeApprise
    FakeApprise.sent = []


class ListHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines: list[str] = []
        self.setFormatter(JSONFormatter())
        self.addFilter(RedactThirdPartyFilter())

    def emit(self, record):
        self.lines.append(self.format(record))

    @property
    def records(self) -> list[dict]:
        return [json.loads(line) for line in self.lines]


@pytest.fixture
def json_logs():
    handler = ListHandler()
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    yield handler
    root.removeHandler(handler)
    root.setLevel(old_level)
