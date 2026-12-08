import json
import threading

import pytest
from conftest import load_fixture
from conftest import make_config as _make_config

from lestrade.app import Runtime, create_app
from lestrade.dedup import Dedup, dedup_key
from lestrade.metrics import Metrics
from lestrade.payload import parse_alert_group
from lestrade.worker import WorkerPool


class Harness:
    def __init__(self, cfg, *, block=False, queue_size=None, concurrency=1):
        self.cfg = cfg
        self.jobs = []
        self.release = threading.Event()
        if not block:
            self.release.set()
        self.metrics = Metrics()

        def handler(job):
            self.release.wait(5)
            self.jobs.append(job)

        self.pool = WorkerPool(
            handler,
            concurrency=concurrency,
            queue_size=queue_size or cfg.workers.queue_size,
            metrics=self.metrics,
            poll_interval=0.01,
        )
        self.pool.start()
        self.dedup = Dedup(cfg.dedup_ttl_seconds)
        self.runtime = Runtime(cfg, self.pool, self.dedup, self.metrics)
        self.client = create_app(self.runtime).test_client()

    def post(self, path="/webhook", body=None, token=None, raw=None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        data = raw if raw is not None else json.dumps(body)
        return self.client.post(path, data=data, headers=headers, content_type="application/json")

    def sample(self, name, labels=None):
        return self.metrics.registry.get_sample_value(name, labels or {})

    def close(self):
        self.release.set()
        self.pool.shutdown(2)


@pytest.fixture
def harness():
    created = []

    def make(cfg=None, **kw):
        h = Harness(cfg or _make_config(), **kw)
        created.append(h)
        return h

    yield make
    for h in created:
        h.close()


def test_accepted(harness, json_logs):
    h = harness()
    resp = h.post("/webhook", load_fixture("firing"))
    assert resp.status_code == 202
    assert resp.get_json() == {"result": "accepted"}
    assert (
        h.sample("lestrade_webhooks_received_total", {"route": "default", "outcome": "accepted"})
        == 1
    )
    assert h.sample("lestrade_alerts_received_total", {"route": "default", "status": "firing"}) == 1
    rec = [r for r in json_logs.records if r["msg"] == "webhook received"][-1]
    assert rec["outcome"] == "accepted" and rec["route"] == "default"
    assert rec["alertname"] == "PodCrashLooping" and rec["alert_count"] == 1
    assert rec["fingerprints"] == ["a1b2c3d4e5f60001"] and rec["group_key"]


def test_named_route(harness):
    h = harness()
    assert h.post("/webhook/oncall", load_fixture("firing")).status_code == 202
    h.pool.shutdown(2)
    assert h.jobs[0].route.name == "oncall"


def test_unknown_route_404(harness):
    resp = harness().post("/webhook/nope", load_fixture("firing"))
    assert resp.status_code == 404
    assert resp.get_json() == {"error": "unknown route"}


def test_auth(harness, tmp_path):
    (tmp_path / "webhook-token").write_text("s3cret\n")
    h = harness(_make_config(secrets_dir=str(tmp_path)))
    assert h.post(body=load_fixture("firing")).status_code == 401
    assert h.post(body=load_fixture("firing"), token="wrong").status_code == 401
    resp = h.client.post(
        "/webhook", json=load_fixture("firing"), headers={"Authorization": "Basic czNjcmV0"}
    )
    assert resp.status_code == 401
    assert (
        h.sample(
            "lestrade_webhooks_received_total", {"route": "default", "outcome": "unauthorized"}
        )
        == 3
    )
    assert h.post(body=load_fixture("firing"), token="s3cret").status_code == 202


def test_no_token_accepts_everything(harness):
    assert harness().post(body=load_fixture("firing"), token="anything").status_code == 202


def test_unknown_route_checked_before_auth(harness, tmp_path):
    (tmp_path / "webhook-token").write_text("s3cret")
    h = harness(_make_config(secrets_dir=str(tmp_path)))
    assert h.post("/webhook/nope", load_fixture("firing")).status_code == 404


@pytest.mark.parametrize(
    ("raw", "error"),
    [
        ("{not json", "body is not JSON"),
        ("[]", "body must be a JSON object"),
        (json.dumps(load_fixture("invalid")), "groupKey is required"),
    ],
)
def test_bad_request(harness, raw, error):
    h = harness()
    resp = h.post(raw=raw)
    assert resp.status_code == 400
    assert resp.get_json() == {"error": error}
    assert (
        h.sample("lestrade_webhooks_received_total", {"route": "default", "outcome": "rejected"})
        == 1
    )


def test_body_too_large(harness):
    h = harness(_make_config(server={"max_body_bytes": 100}))
    resp = h.post(body=load_fixture("firing"))
    assert resp.status_code == 413
    assert resp.get_json() == {"error": "request body too large"}


def test_resolved_skip(harness):
    h = harness()
    resp = h.post("/webhook/quiet", load_fixture("resolved"))
    assert resp.status_code == 200
    assert resp.get_json() == {"result": "skipped"}
    assert h.pool.qsize() == 0 and len(h.dedup) == 0


def test_resolved_skip_inherits_global_default(harness):
    cfg = _make_config(routes={"default": {"urls": ["fake://x"]}})
    assert cfg.routes["default"].resolved_mode == "skip"
    resp = harness(cfg).post(body=load_fixture("resolved"))
    assert resp.get_json() == {"result": "skipped"}


@pytest.mark.parametrize("route", ["default", "oncall"])
def test_resolved_notify_and_verify_are_queued(harness, route):
    h = harness()
    assert h.post(f"/webhook/{route}", load_fixture("resolved")).status_code == 202
    h.pool.shutdown(2)
    assert h.jobs[0].group.status == "resolved"


def test_duplicate(harness):
    h = harness()
    assert h.post(body=load_fixture("firing")).status_code == 202
    resp = h.post(body=load_fixture("firing"))
    assert resp.status_code == 200
    assert resp.get_json() == {"result": "duplicate"}
    # a different Route or status is not a Duplicate
    assert h.post("/webhook/oncall", load_fixture("firing")).status_code == 202
    assert h.post(body=load_fixture("resolved")).status_code == 202


def test_queue_full_503_records_no_dedup_key(harness):
    h = harness(block=True, queue_size=1, concurrency=1)
    mixed = load_fixture("mixed")
    assert h.post(body=load_fixture("firing")).status_code == 202  # taken by the worker
    deadline = 0
    while h.pool.qsize() and deadline < 200:  # wait until the worker holds it
        threading.Event().wait(0.01)
        deadline += 1
    assert h.post(body=load_fixture("truncated")).status_code == 202  # fills the queue
    resp = h.post(body=mixed)
    assert resp.status_code == 503
    assert resp.get_json() == {"error": "queue full"}
    key = dedup_key("default", parse_alert_group(mixed))
    assert key not in h.dedup
    assert (
        h.sample("lestrade_webhooks_received_total", {"route": "default", "outcome": "queue_full"})
        == 1
    )
    h.release.set()
    h.pool.shutdown(2)


def test_health_ready_and_shutdown(harness):
    h = harness()
    assert h.client.get("/-/healthy").status_code == 200
    assert h.client.get("/-/ready").status_code == 200
    h.runtime.shutdown()
    assert h.client.get("/-/ready").status_code == 503
    assert h.client.get("/-/healthy").status_code == 200
    resp = h.post(body=load_fixture("firing"))
    assert resp.status_code == 503


def test_metrics_endpoint_exposes_every_metric(harness):
    h = harness()
    h.post(body=load_fixture("firing"))
    text = h.client.get("/metrics").get_data(as_text=True)
    for name in (
        "lestrade_webhooks_received_total",
        "lestrade_alerts_received_total",
        "lestrade_queue_depth",
        "lestrade_investigations_total",
        "lestrade_investigation_duration_seconds",
        "lestrade_report_verdicts_total",
        "lestrade_notifications_total",
        "lestrade_build_info",
    ):
        assert f"# TYPE {name.removesuffix('_total')}" in text, name
    assert 'lestrade_build_info{version="' in text
    assert "_created" not in text
