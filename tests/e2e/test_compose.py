"""End-to-end test against the docker compose mock profile in deploy/compose.

Brings the stack up (or uses a running one when E2E_EXTERNAL=1), fires alerts through the
Alertmanager v2 API and asserts on what reaches the Apprise sink. The tests run in order.
"""

import os
import subprocess
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import requests

pytestmark = pytest.mark.e2e

COMPOSE_DIR = Path(__file__).resolve().parents[2] / "deploy" / "compose"
LESTRADE = os.environ.get("E2E_LESTRADE_URL", "http://localhost:8080")
ALERTMANAGER = os.environ.get("E2E_ALERTMANAGER_URL", "http://localhost:9093")
SINK = os.environ.get("E2E_SINK_URL", "http://localhost:8000")
TOKEN = os.environ.get("WEBHOOK_TOKEN", "dev-webhook-token")
RUN = uuid.uuid4().hex[:8]
TIMEOUT = 120

# alertname -> severity, fired once per run
ALERTS = {
    "E2EWarning": "warning",
    "E2ECritical": "critical",
    "TestHolmesFails": "warning",
    "TestHolmesGarbage": "warning",
}


def compose(*args: str) -> None:
    subprocess.run(["docker", "compose", "--profile", "mock", *args], cwd=COMPOSE_DIR, check=True)


def wait_for(url: str, timeout: float = TIMEOUT) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if requests.get(url, timeout=2).ok:
                return
        except requests.RequestException:
            pass
        time.sleep(1)
    raise TimeoutError(f"{url} did not become ready")


@pytest.fixture(scope="module", autouse=True)
def stack():
    external = os.environ.get("E2E_EXTERNAL") == "1"
    if not external:
        compose("up", "-d", "--build", "--wait")
    try:
        wait_for(f"{LESTRADE}/-/ready")
        wait_for(f"{ALERTMANAGER}/-/ready")
        wait_for(f"{SINK}/messages")
        requests.delete(f"{SINK}/messages", timeout=5).raise_for_status()
        yield
    finally:
        if not external:
            compose("down", "-v")


def post_alerts(names, *, resolved: bool = False) -> None:
    now = datetime.now(UTC)
    ends = now - timedelta(seconds=1) if resolved else now + timedelta(hours=1)
    alerts = [
        {
            "labels": {"alertname": name, "severity": ALERTS[name], "e2e_run": RUN},
            "annotations": {"summary": f"e2e alert {name}"},
            "startsAt": (now - timedelta(minutes=5)).isoformat(),
            "endsAt": ends.isoformat(),
        }
        for name in names
    ]
    requests.post(f"{ALERTMANAGER}/api/v2/alerts", json=alerts, timeout=5).raise_for_status()


def wait_message(path: str, title_prefix: str, timeout: float = TIMEOUT) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for msg in requests.get(f"{SINK}/messages", timeout=5).json():
            if msg["path"] == path and msg.get("title", "").startswith(title_prefix):
                return msg
        time.sleep(1)
    seen = [(m["path"], m.get("title")) for m in requests.get(f"{SINK}/messages").json()]
    raise AssertionError(f"no message {title_prefix!r} on {path}; seen {seen}")


def test_fire():
    post_alerts(ALERTS)


def test_report_on_default_for_warning_alert():
    msg = wait_message("/default", "[warning] E2EWarning")
    assert "**Summary:** E2EWarning fired" in msg["message"]
    assert "**Verdict:** actionable · **Confidence:** high" in msg["message"]
    assert "3 tool calls" in msg["message"] and "request `fake-" in msg["message"]
    assert msg["type"] == "failure"


def test_report_on_oncall_for_critical_alert():
    msg = wait_message("/oncall", "[critical] E2ECritical")
    assert "**Root cause**" in msg["message"]


def test_fallback_notice_when_holmes_fails():
    msg = wait_message("/default", "INVESTIGATION FAILED [warning] TestHolmesFails")
    assert "Investigation failed: Holmes returned HTTP 500" in msg["message"]
    assert msg["type"] == "warning"


def test_fallback_notice_when_holmes_returns_garbage():
    msg = wait_message("/default", "INVESTIGATION FAILED [warning] TestHolmesGarbage")
    assert "does not match the Report schema" in msg["message"]


def test_duplicate_group_within_ttl():
    active = requests.get(
        f"{ALERTMANAGER}/api/v2/alerts",
        params={"filter": ['alertname="E2EWarning"'], "active": "true"},
        timeout=5,
    ).json()
    assert active, "E2EWarning is not active in Alertmanager"
    payload = {
        "version": "4",
        "status": "firing",
        "groupKey": '{}:{alertname="E2EWarning"}',
        "receiver": "lestrade-default",
        "groupLabels": {"alertname": "E2EWarning"},
        "alerts": [
            {
                "status": "firing",
                "labels": a["labels"],
                "annotations": a["annotations"],
                "startsAt": a["startsAt"],
                "fingerprint": a["fingerprint"],
            }
            for a in active
        ],
    }
    resp = requests.post(
        f"{LESTRADE}/webhook",
        json=payload,
        headers={"Authorization": f"Bearer {TOKEN}"},
        timeout=5,
    )
    assert resp.status_code == 200
    assert resp.json() == {"result": "duplicate"}


def test_request_without_token_is_unauthorized():
    resp = requests.post(f"{LESTRADE}/webhook", json={}, timeout=5)
    assert resp.status_code == 401


def test_resolved_notify_on_default_and_verification_on_oncall():
    post_alerts(ALERTS, resolved=True)
    notify = wait_message("/default", "RESOLVED [warning] E2EWarning")
    assert notify["message"].startswith("**Alerts**")
    assert "Stabilization" not in notify["message"]
    assert notify["type"] == "success"
    verify = wait_message("/oncall", "RESOLVED [critical] E2ECritical")
    assert "**Stabilization**" in verify["message"]
    assert "resolved by itself" in verify["message"]
