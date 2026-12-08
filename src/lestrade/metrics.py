"""Prometheus metrics, all prefixed lestrade_, on a registry owned by the app."""

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    PlatformCollector,
    ProcessCollector,
    disable_created_metrics,
)

from . import __version__

disable_created_metrics()

DURATION_BUCKETS = (5, 15, 30, 60, 120, 300, 600, 1200)


class Metrics:
    def __init__(self, registry: CollectorRegistry | None = None):
        if registry is None:
            registry = CollectorRegistry()
            ProcessCollector(registry=registry)
            PlatformCollector(registry=registry)
        self.registry = registry
        p = "lestrade_"
        self.webhooks = Counter(
            p + "webhooks_received_total",
            "Webhook requests by Route and outcome.",
            ["route", "outcome"],
            registry=registry,
        )
        self.alerts = Counter(
            p + "alerts_received_total",
            "Alerts in accepted Alert Groups, by Route and Alert status.",
            ["route", "status"],
            registry=registry,
        )
        self.queue_depth = Gauge(
            p + "queue_depth", "Alert Groups waiting in the queue.", registry=registry
        )
        self.investigations = Counter(
            p + "investigations_total",
            "Holmes calls by Route, kind (investigation, verification) and outcome.",
            ["route", "kind", "outcome"],
            registry=registry,
        )
        self.investigation_duration = Histogram(
            p + "investigation_duration_seconds",
            "Duration of Holmes calls.",
            ["route", "kind"],
            buckets=DURATION_BUCKETS,
            registry=registry,
        )
        self.verdicts = Counter(
            p + "report_verdicts_total",
            "Investigation Reports by Route and Verdict.",
            ["route", "verdict"],
            registry=registry,
        )
        self.notifications = Counter(
            p + "notifications_total",
            "Messages sent per Destination, by Route, Apprise scheme and outcome.",
            ["route", "scheme", "outcome"],
            registry=registry,
        )
        self.job_errors = Counter(
            p + "job_errors_total",
            "Unexpected exceptions in worker jobs.",
            registry=registry,
        )
        self.build_info = Gauge(
            p + "build_info", "Build information.", ["version"], registry=registry
        )
        self.build_info.labels(version=__version__).set(1)
