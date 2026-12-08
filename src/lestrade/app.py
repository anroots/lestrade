"""Flask app: the Alertmanager webhook, health, readiness and metrics endpoints."""

import hmac
import json
import logging
import time
from dataclasses import dataclass

from flask import Flask, Response, jsonify, request
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from werkzeug.exceptions import RequestEntityTooLarge

from . import config as config_mod
from .config import Config
from .dedup import ACCEPTED, DUPLICATE, Dedup, dedup_key
from .holmes import HolmesClient
from .log import setup_logging
from .metrics import Metrics
from .notify import Notifier
from .payload import PayloadError, parse_alert_group
from .worker import Dispatcher, Job, WorkerPool, group_context

log = logging.getLogger("lestrade.app")

# Metric label for requests to a Route that does not exist; never a valid Route name.
UNKNOWN_ROUTE = "_unknown"


@dataclass
class Runtime:
    """Everything the app needs at request time, and the shutdown switch."""

    config: Config
    pool: WorkerPool
    dedup: Dedup
    metrics: Metrics
    shutting_down: bool = False

    def shutdown(self) -> dict[str, int]:
        """Stop accepting webhooks, then drain the pool for up to shutdown_timeout."""
        self.shutting_down = True
        return self.pool.shutdown(self.config.workers.shutdown_timeout)


def create_app(runtime: Runtime) -> Flask:
    app = Flask("lestrade")
    app.config["MAX_CONTENT_LENGTH"] = runtime.config.server.max_body_bytes
    app.extensions["lestrade"] = runtime
    cfg, metrics = runtime.config, runtime.metrics

    def respond(route: str, outcome: str, code: int, body: dict, started: float, **ctx):
        metric_outcome = "rejected" if outcome in ("not_found", "too_large") else outcome
        metrics.webhooks.labels(route=route, outcome=metric_outcome).inc()
        extra = {"route": route, **ctx, "outcome": outcome}
        extra["duration_ms"] = round((time.monotonic() - started) * 1000)
        if "error" in body:
            extra["error"] = body["error"]
        level = logging.INFO if code < 400 else logging.WARNING
        log.log(level, "webhook received", extra=extra)
        return jsonify(body), code

    def handle(route_name: str):
        started = time.monotonic()
        route = cfg.routes.get(route_name)
        if route is None:
            return respond(UNKNOWN_ROUTE, "not_found", 404, {"error": "unknown route"}, started)

        if cfg.webhook_token is not None:
            header = request.headers.get("Authorization", "")
            scheme, _, token = header.partition(" ")
            if scheme.lower() != "bearer" or not hmac.compare_digest(
                token.strip().encode(), cfg.webhook_token.encode()
            ):
                return respond(route.name, "unauthorized", 401, {"error": "unauthorized"}, started)

        if runtime.shutting_down or not runtime.pool.accepting:
            return respond(route.name, "rejected", 503, {"error": "shutting down"}, started)

        try:
            raw = request.get_data(cache=False)
        except RequestEntityTooLarge:
            return respond(
                route.name, "too_large", 413, {"error": "request body too large"}, started
            )
        try:
            data = json.loads(raw)
        except ValueError:
            return respond(route.name, "rejected", 400, {"error": "body is not JSON"}, started)
        try:
            group = parse_alert_group(data)
        except PayloadError as e:
            return respond(route.name, "rejected", 400, {"error": str(e)}, started)

        ctx = group_context(route.name, group)
        del ctx["route"]
        if group.status == "resolved" and route.resolved_mode == "skip":
            return respond(route.name, "skipped", 200, {"result": "skipped"}, started, **ctx)

        outcome = runtime.dedup.admit(
            dedup_key(route.name, group), lambda: runtime.pool.submit(Job(route, group))
        )
        if outcome == DUPLICATE:
            return respond(route.name, "duplicate", 200, {"result": "duplicate"}, started, **ctx)
        if outcome != ACCEPTED:
            return respond(route.name, "queue_full", 503, {"error": "queue full"}, started, **ctx)
        for alert in group.alerts:
            metrics.alerts.labels(route=route.name, status=alert.status).inc()
        return respond(route.name, "accepted", 202, {"result": "accepted"}, started, **ctx)

    @app.post("/webhook")
    def webhook_default():
        return handle("default")

    @app.post("/webhook/<route>")
    def webhook_route(route: str):
        return handle(route)

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(_e):
        return jsonify({"error": "request body too large"}), 413

    @app.get("/metrics")
    def metrics_endpoint():
        return Response(generate_latest(metrics.registry), mimetype=CONTENT_TYPE_LATEST)

    @app.get("/-/healthy")
    def healthy():
        return "OK\n"

    @app.get("/-/ready")
    def ready():
        if runtime.shutting_down or not runtime.pool.alive():
            return "Not ready\n", 503
        return "Ready\n"

    return app


def build_runtime(cfg: Config, metrics: Metrics | None = None) -> Runtime:
    """Wire the real Holmes client, notifier and pool for cfg, and start the pool."""
    metrics = metrics or Metrics()
    holmes = HolmesClient(cfg.holmes.url, api_key=cfg.holmes.api_key, timeout=cfg.holmes.timeout)
    dispatcher = Dispatcher(cfg, holmes, Notifier(metrics), metrics)
    pool = WorkerPool(
        dispatcher,
        concurrency=cfg.workers.concurrency,
        queue_size=cfg.workers.queue_size,
        metrics=metrics,
    )
    pool.start()
    return Runtime(config=cfg, pool=pool, dedup=Dedup(cfg.dedup_ttl_seconds), metrics=metrics)


def create_wsgi_app() -> Flask:
    """gunicorn entry point (``lestrade.app:create_wsgi_app()``), called in the worker process."""
    cfg = config_mod.load()
    if not logging.getLogger().handlers:
        setup_logging(cfg.log_level)
    log.debug("configuration: %s", json.dumps(cfg.redacted()))
    return create_app(build_runtime(cfg))
