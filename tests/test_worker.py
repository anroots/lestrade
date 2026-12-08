import threading
import time

import responses
from conftest import HOLMES_URL, INVESTIGATION, VERIFICATION, group_fixture, holmes_response
from conftest import make_config as _make_config

from lestrade.holmes import HolmesClient
from lestrade.metrics import Metrics
from lestrade.notify import Notifier
from lestrade.worker import Dispatcher, Job, WorkerPool

CHAT = HOLMES_URL + "/api/chat"


def dispatcher(fake_apprise, metrics=None):
    cfg = _make_config()
    metrics = metrics or Metrics()
    d = Dispatcher(cfg, HolmesClient(HOLMES_URL), Notifier(metrics, fake_apprise), metrics)
    return cfg, d, metrics


@responses.activate
def test_firing_sends_report_to_every_destination(fake_apprise):
    responses.post(CHAT, json=holmes_response(INVESTIGATION))
    cfg, d, metrics = dispatcher(fake_apprise)
    d(Job(cfg.routes["oncall"], group_fixture("firing")))
    assert len(responses.calls) == 1
    assert [m["uri"] for m in fake_apprise.sent] == ["fake://oncall-1", "fake://oncall-2"]
    assert all(m["title"] == "[warning] PodCrashLooping" for m in fake_apprise.sent)
    assert all(m["type"] == "failure" for m in fake_apprise.sent)
    sample = metrics.registry.get_sample_value
    labels = {"route": "oncall", "kind": "investigation", "outcome": "success"}
    assert sample("lestrade_investigations_total", labels) == 1
    assert sample("lestrade_report_verdicts_total", {"route": "oncall", "verdict": "actionable"})


@responses.activate
def test_resolved_notify_does_not_call_holmes(fake_apprise):
    cfg, d, _ = dispatcher(fake_apprise)
    d(Job(cfg.routes["default"], group_fixture("resolved")))
    assert len(responses.calls) == 0
    assert len(fake_apprise.sent) == 1
    assert fake_apprise.sent[0]["title"].startswith("RESOLVED ")
    assert fake_apprise.sent[0]["type"] == "success"


@responses.activate
def test_resolved_verify_runs_verification(fake_apprise):
    import json

    responses.post(CHAT, json=holmes_response(VERIFICATION))
    cfg, d, metrics = dispatcher(fake_apprise)
    d(Job(cfg.routes["oncall"], group_fixture("resolved")))
    body = json.loads(responses.calls[0].request.body)
    assert body["response_format"]["json_schema"]["name"] == "lestrade_verification"
    assert body["ask"].startswith("Verify recovery")
    assert len(fake_apprise.sent) == 2
    assert "**Stabilization**" in fake_apprise.sent[0]["body"]
    labels = {"route": "oncall", "kind": "verification", "outcome": "success"}
    assert metrics.registry.get_sample_value("lestrade_investigations_total", labels) == 1


@responses.activate
def test_mixed_payload_is_an_investigation(fake_apprise):
    import json

    responses.post(CHAT, json=holmes_response(INVESTIGATION))
    cfg, d, _ = dispatcher(fake_apprise)
    d(Job(cfg.routes["default"], group_fixture("mixed")))
    ask = json.loads(responses.calls[0].request.body)["ask"]
    assert "Already resolved, for context" in ask
    assert fake_apprise.sent[0]["title"] == "[critical] KubeNodeNotReady (+1)"


@responses.activate
def test_holmes_failure_sends_fallback_notice(fake_apprise, json_logs):
    responses.post(CHAT, status=500, body="boom")
    cfg, d, metrics = dispatcher(fake_apprise)
    d(Job(cfg.routes["default"], group_fixture("firing")))
    assert len(fake_apprise.sent) == 1
    msg = fake_apprise.sent[0]
    assert msg["title"] == "INVESTIGATION FAILED [warning] PodCrashLooping"
    assert msg["type"] == "warning"
    assert "Investigation failed: Holmes returned HTTP 500: boom" in msg["body"]
    labels = {"route": "default", "kind": "investigation", "outcome": "failure"}
    assert metrics.registry.get_sample_value("lestrade_investigations_total", labels) == 1
    finished = [r for r in json_logs.records if r["msg"] == "investigation finished"]
    assert finished[0]["outcome"] == "failure" and "duration_ms" in finished[0]


def test_schema_violation_sends_fallback_notice(fake_apprise):
    with responses.RequestsMock() as rsps:
        rsps.post(CHAT, json=holmes_response({"summary": "only this"}))
        cfg, d, _ = dispatcher(fake_apprise)
        d(Job(cfg.routes["default"], group_fixture("firing")))
    assert "does not match the Report schema" in fake_apprise.sent[0]["body"]


def _pool(handler, concurrency=2, queue_size=2):
    metrics = Metrics()
    pool = WorkerPool(
        handler, concurrency=concurrency, queue_size=queue_size, metrics=metrics, poll_interval=0.01
    )
    return pool, metrics


def _job(name="firing"):
    cfg = _make_config()
    return Job(cfg.routes["default"], group_fixture(name))


def test_concurrency_is_bounded_and_queue_is_bounded():
    release = threading.Event()
    active, peak, lock = [0], [0], threading.Lock()

    def handler(job):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        release.wait(5)
        with lock:
            active[0] -= 1

    pool, metrics = _pool(handler, concurrency=2, queue_size=2)
    pool.start()
    assert pool.submit(_job()) and pool.submit(_job())
    deadline = time.monotonic() + 2
    while active[0] < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert pool.submit(_job()) and pool.submit(_job())
    assert not pool.submit(_job())  # queue full, fails fast
    assert metrics.registry.get_sample_value("lestrade_queue_depth") == 2
    release.set()
    stats = pool.shutdown(5)
    assert peak[0] == 2
    assert stats == {"drained": 4, "dropped": 0}


def test_worker_survives_exceptions(json_logs):
    done = threading.Event()
    calls = []

    def handler(job):
        calls.append(job)
        if len(calls) == 1:
            raise RuntimeError("kaboom")
        done.set()

    pool, metrics = _pool(handler, concurrency=1)
    pool.start()
    pool.submit(_job())
    pool.submit(_job())
    assert done.wait(2)
    assert pool.alive()
    assert metrics.registry.get_sample_value("lestrade_job_errors_total") == 1
    failed = [r for r in json_logs.records if r["msg"] == "job failed"]
    assert "kaboom" in failed[0]["exc"]
    pool.shutdown(1)


def test_shutdown_drains_then_drops_after_timeout(json_logs):
    started = threading.Event()

    def handler(job):
        started.set()
        time.sleep(0.5 if job.group.status == "firing" else 0)

    pool, _ = _pool(handler, concurrency=1, queue_size=5)
    pool.start()
    pool.submit(_job("firing"))
    assert started.wait(1)
    pool.submit(_job("resolved"))
    pool.submit(_job("firing"))
    stats = pool.shutdown(0.1)
    assert stats["dropped"] >= 2
    assert not pool.accepting and not pool.submit(_job())
    dropped = [r for r in json_logs.records if r["msg"] == "job dropped at shutdown"]
    assert len(dropped) == stats["dropped"]
    assert all(r["group_key"] for r in dropped)
    shutdown = [r for r in json_logs.records if r["msg"] == "shutdown"]
    assert shutdown[0]["dropped"] == stats["dropped"]


def test_shutdown_finishes_queued_work_within_timeout():
    done = []
    pool, _ = _pool(lambda job: done.append(job), concurrency=1, queue_size=5)
    pool.start()
    for _ in range(3):
        pool.submit(_job())
    assert pool.shutdown(5)["dropped"] == 0
    assert len(done) == 3
