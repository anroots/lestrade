"""Bounded worker pool, the job that turns an Alert Group into messages, and graceful shutdown."""

import logging
import queue
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .config import Config, RouteConfig
from .holmes import HolmesClient, HolmesError
from .metrics import Metrics
from .notify import (
    Notifier,
    render_fallback,
    render_investigation,
    render_resolved,
    render_verification,
)
from .payload import AlertGroup
from .prompt import build_ask, system_prompt
from .report import INVESTIGATION, VERIFICATION, InvestigationReport

log = logging.getLogger("lestrade.worker")


@dataclass(frozen=True)
class Job:
    route: RouteConfig
    group: AlertGroup
    accepted_at: float = field(default_factory=time.monotonic)


def group_context(route: str, group: AlertGroup) -> dict:
    """The log context fields that describe an Alert Group."""
    return {
        "route": route,
        "group_key": group.group_key,
        "status": group.status,
        "alert_count": len(group.alerts),
        "fingerprints": group.fingerprints,
        "alertname": group.alertname or None,
    }


class Dispatcher:
    """Runs one job: an Investigation, a Verification or a resolved message, then notifies."""

    def __init__(self, config: Config, holmes: HolmesClient, notifier: Notifier, metrics: Metrics):
        self._config = config
        self._holmes = holmes
        self._notifier = notifier
        self._metrics = metrics

    def __call__(self, job: Job) -> None:
        route, group = job.route, job.group
        ctx = group_context(route.name, group)
        max_alerts = self._config.prompt.max_alerts

        if group.status == "resolved" and route.resolved_mode == "notify":
            message = render_resolved(group, max_alerts=max_alerts)
            self._notifier.send(route.name, route.destinations, message, group_key=group.group_key)
            return

        kind = INVESTIGATION if group.status == "firing" else VERIFICATION
        ctx["kind"] = kind
        log.info("investigation started", extra=ctx)
        started = time.monotonic()
        try:
            result = self._holmes.run(
                kind,
                build_ask(group, kind, max_alerts),
                system_prompt(self._config.holmes.additional_context, route.additional_context),
                route.model,
            )
        except HolmesError as e:
            duration = time.monotonic() - started
            log.warning(
                "investigation finished",
                extra={
                    **ctx,
                    "outcome": "failure",
                    "duration_ms": round(duration * 1000),
                    "error": str(e),
                },
            )
            self._record(route.name, kind, "failure", duration)
            message = render_fallback(group, str(e), max_alerts=max_alerts)
        else:
            log.info(
                "investigation finished",
                extra={
                    **ctx,
                    "outcome": "success",
                    "duration_ms": round(result.duration_s * 1000),
                    "holmes_request_id": result.request_id,
                    "tool_calls": result.tool_calls,
                },
            )
            self._record(route.name, kind, "success", result.duration_s)
            if isinstance(result.report, InvestigationReport):
                self._metrics.verdicts.labels(route=route.name, verdict=result.report.verdict).inc()
                message = render_investigation(
                    group, result, model=route.model, max_alerts=max_alerts
                )
            else:
                message = render_verification(
                    group, result, model=route.model, max_alerts=max_alerts
                )
        self._notifier.send(route.name, route.destinations, message, group_key=group.group_key)

    def _record(self, route: str, kind: str, outcome: str, duration: float) -> None:
        self._metrics.investigations.labels(route=route, kind=kind, outcome=outcome).inc()
        self._metrics.investigation_duration.labels(route=route, kind=kind).observe(duration)


class WorkerPool:
    """A bounded queue served by a fixed number of threads.

    submit() never blocks: it fails at once when the queue is full. shutdown() stops intake,
    lets the threads work through the queue until a deadline, and logs what is left as dropped.
    The threads are daemons so that the deadline really bounds how long shutdown takes.
    """

    def __init__(
        self,
        handler: Callable[[Job], None],
        *,
        concurrency: int,
        queue_size: int,
        metrics: Metrics,
        poll_interval: float = 0.2,
    ):
        self._handler = handler
        self._concurrency = concurrency
        self._queue: queue.Queue[Job] = queue.Queue(maxsize=queue_size)
        self._metrics = metrics
        self._poll = poll_interval
        self._threads: list[threading.Thread] = []
        self._running: dict[int, Job] = {}
        self._lock = threading.Lock()
        self._closing = threading.Event()
        self._abandon = threading.Event()
        metrics.queue_depth.set_function(self._queue.qsize)

    def start(self) -> None:
        for i in range(self._concurrency):
            t = threading.Thread(target=self._run, name=f"lestrade-worker-{i}", daemon=True)
            t.start()
            self._threads.append(t)

    @property
    def accepting(self) -> bool:
        return not self._closing.is_set()

    def alive(self) -> bool:
        return (
            self.accepting
            and len(self._threads) == self._concurrency
            and all(t.is_alive() for t in self._threads)
        )

    def qsize(self) -> int:
        return self._queue.qsize()

    def submit(self, job: Job) -> bool:
        """Queue job; False if the queue is full or the pool is shutting down."""
        if self._closing.is_set():
            return False
        try:
            self._queue.put_nowait(job)
        except queue.Full:
            return False
        return True

    def _run(self) -> None:
        ident = threading.get_ident()
        while not self._abandon.is_set():
            try:
                job = self._queue.get(timeout=self._poll)
            except queue.Empty:
                if self._closing.is_set():
                    return
                continue
            with self._lock:
                self._running[ident] = job
            try:
                self._handler(job)
            except Exception:
                self._metrics.job_errors.inc()
                log.exception("job failed", extra=group_context(job.route.name, job.group))
            finally:
                with self._lock:
                    self._running.pop(ident, None)
                self._queue.task_done()

    def shutdown(self, timeout: float) -> dict[str, int]:
        """Drain queued and running jobs for up to timeout seconds. Returns drain stats."""
        if self._closing.is_set():
            return {"drained": 0, "dropped": 0}
        pending_at_start = self._queue.qsize() + len(self._running)
        self._closing.set()
        deadline = time.monotonic() + timeout
        for t in self._threads:
            t.join(max(0.0, deadline - time.monotonic()))
        self._abandon.set()

        dropped = []
        while True:
            try:
                dropped.append(self._queue.get_nowait())
            except queue.Empty:
                break
        with self._lock:
            dropped.extend(self._running.values())
        for job in dropped:
            log.warning(
                "job dropped at shutdown",
                extra={**group_context(job.route.name, job.group), "outcome": "dropped"},
            )
        stats = {"drained": pending_at_start - len(dropped), "dropped": len(dropped)}
        log.info("shutdown", extra=stats)
        return stats
