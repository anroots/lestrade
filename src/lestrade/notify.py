"""Message rendering for Reports, resolved messages and Fallback Notices, and Apprise fan-out."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote

import apprise

from .holmes import HolmesResult
from .log import redact_uris
from .metrics import Metrics
from .payload import Alert, AlertGroup
from .prompt import clip, oneline
from .report import InvestigationReport, VerificationReport

log = logging.getLogger("lestrade.notify")

# Labels left out of the per-Alert line: they are already in the title.
TITLE_LABELS = ("alertname", "severity")
MAX_LINE_LABELS = 8
MAX_LINE_VALUE = 100


@dataclass(frozen=True)
class Message:
    title: str
    body: str
    notify_type: str


def redact_uri(uri: str) -> str:
    """``discord://id/token`` -> ``discord://…``."""
    scheme, sep, _ = uri.partition("://")
    return f"{scheme}://…" if sep else "…"


def uri_scheme(uri: str) -> str:
    scheme, sep, _ = uri.partition("://")
    return scheme.lower() if sep else "unknown"


def title(group: AlertGroup, prefix: str = "") -> str:
    """``[<severity>] <alertname> (+N)`` with an optional prefix such as ``RESOLVED ``.

    N counts the additional Alerts the message is about: firing Alerts for a firing Alert
    Group, all Alerts for a resolved one.
    """
    severity = oneline(group.label("severity")) or "unknown"
    alertname = oneline(group.alertname) or "unknown"
    relevant = group.firing if group.status == "firing" else group.alerts
    extra = f" (+{len(relevant) - 1})" if len(relevant) > 1 else ""
    return f"{prefix}[{severity}] {alertname}{extra}"


def silence_link(group: AlertGroup) -> str | None:
    """A link to a new Alertmanager silence matching the group labels, if possible."""
    if not group.external_url or not group.group_labels:
        return None
    matchers = ",".join(f'{k}="{_escape(v)}"' for k, v in sorted(group.group_labels.items()))
    filter_ = quote("{" + matchers + "}", safe="")
    return f"{group.external_url.rstrip('/')}/#/silences/new?filter={filter_}"


def _escape(value: str) -> str:
    """Escape a label value for an Alertmanager matcher in double quotes."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _md_text(value: str, limit: int = MAX_LINE_VALUE) -> str:
    """One-line text with the characters that would break Markdown links removed."""
    return clip(value, limit).replace("[", "(").replace("]", ")")


def alert_line(alert: Alert, group: AlertGroup, *, with_end: bool) -> str:
    name = _md_text(alert.alertname or "unknown")
    hide = set(TITLE_LABELS)
    if len(group.alerts) > 1:
        hide |= set(group.common_labels)
    labels = [(k, v) for k, v in sorted(alert.labels.items()) if k not in hide]
    parts = [name]
    if labels:
        shown = " ".join(f"{_md_text(k)}={_md_text(v)}" for k, v in labels[:MAX_LINE_LABELS])
        if len(labels) > MAX_LINE_LABELS:
            shown += " …"
        parts.append(shown)
    when = f"since {oneline(alert.starts_at)}"
    if with_end and alert.ends_at:
        when = f"from {oneline(alert.starts_at)} to {oneline(alert.ends_at)}"
    if alert.status == "resolved" and group.status == "firing":
        when += " (resolved)"
    parts.append(when)
    line = "- " + ", ".join(parts)
    if alert.generator_url.startswith(("http://", "https://")):
        line += f" ([source]({alert.generator_url.replace(')', '%29').replace(' ', '%20')}))"
    return line


def alerts_section(group: AlertGroup, max_alerts: int, *, with_end: bool = False) -> str:
    alerts = group.firing + group.resolved if group.status == "firing" else group.alerts
    lines = ["**Alerts**"]
    lines += [alert_line(a, group, with_end=with_end) for a in alerts[:max_alerts]]
    more = len(alerts) - max_alerts + group.truncated_alerts
    if more > 0:
        lines.append(f"- … and {more} more")
    return "\n".join(lines)


def footer(
    group: AlertGroup, *, model: str | None = None, result: HolmesResult | None = None
) -> str:
    parts = []
    link = silence_link(group)
    if link:
        parts.append(f"[Silence]({link})")
    if result is not None:
        if model:
            parts.append(f"model `{model}`")
        parts.append(f"{result.tool_calls} tool call{'' if result.tool_calls == 1 else 's'}")
        parts.append(f"{round(result.duration_s)}s")
        if result.request_id:
            parts.append(f"request `{oneline(result.request_id)}`")
    return " · ".join(parts)


def _join(*blocks: str) -> str:
    return "\n\n".join(b for b in blocks if b)


def render_investigation(
    group: AlertGroup, result: HolmesResult, *, model: str | None, max_alerts: int
) -> Message:
    r = result.report
    assert isinstance(r, InvestigationReport)
    evidence = "\n".join(f"- {oneline(e)}" for e in r.evidence) or "- (none)"
    body = _join(
        f"**Summary:** {r.summary.strip()}\n"
        f"**Verdict:** {r.verdict} · **Confidence:** {r.confidence}",
        f"**Root cause**\n{r.root_cause.strip()}",
        f"**Suggested fix**\n{r.suggested_fix.strip()}",
        f"**Evidence**\n{evidence}",
        alerts_section(group, max_alerts),
        footer(group, model=model, result=result),
    )
    notify_type = "failure" if r.verdict == "actionable" else "warning"
    return Message(title(group), body, notify_type)


def render_verification(
    group: AlertGroup, result: HolmesResult, *, model: str | None, max_alerts: int
) -> Message:
    r = result.report
    assert isinstance(r, VerificationReport)
    body = _join(
        f"**Summary:** {r.summary.strip()}",
        f"**Stabilization**\n{r.stabilization.strip()}",
        f"**Residual risk**\n{r.residual_risk.strip()}",
        f"**Follow-up**\n{r.follow_up.strip()}",
        alerts_section(group, max_alerts, with_end=True),
        footer(group, model=model, result=result),
    )
    return Message(title(group, "RESOLVED "), body, "success")


def render_resolved(group: AlertGroup, *, max_alerts: int) -> Message:
    body = _join(alerts_section(group, max_alerts, with_end=True), footer(group))
    return Message(title(group, "RESOLVED "), body, "success")


def render_fallback(group: AlertGroup, reason: str, *, max_alerts: int) -> Message:
    ann = group.common_annotations
    details = "\n".join(
        f"**{name.capitalize()}:** {oneline(ann[name])}"
        for name in ("summary", "description")
        if ann.get(name)
    )
    body = _join(
        f"Investigation failed: {oneline(reason)}",
        details,
        alerts_section(group, max_alerts, with_end=group.status == "resolved"),
        footer(group),
    )
    return Message(title(group, "INVESTIGATION FAILED "), body, "warning")


class Notifier:
    """Sends a message to each Destination separately; one failure never affects another."""

    def __init__(self, metrics: Metrics, apprise_factory: Callable[[], apprise.Apprise] = None):
        self._metrics = metrics
        self._factory = apprise_factory or apprise.Apprise

    def send(self, route: str, destinations: tuple[str, ...], message: Message, **ctx) -> int:
        """Deliver message to every Destination; returns the number of failures."""
        failures = 0
        for uri in destinations:
            scheme = uri_scheme(uri)
            extra = {**ctx, "route": route, "destination_scheme": redact_uri(uri)}
            try:
                ap = self._factory()
                if not ap.add(uri):
                    ok, error = False, "invalid Apprise URI"
                else:
                    ok = ap.notify(
                        title=message.title,
                        body=message.body,
                        body_format=apprise.NotifyFormat.MARKDOWN,
                        notify_type=message.notify_type,
                    )
                    error = None if ok else "Apprise notify returned False"
            except Exception as e:  # noqa: BLE001 - any plugin error is a Destination failure
                ok, error = False, redact_uris(f"{type(e).__name__}: {e}")
            if ok:
                log.info("notification sent", extra={**extra, "outcome": "success"})
            else:
                failures += 1
                log.warning(
                    "notification failed", extra={**extra, "outcome": "failure", "error": error}
                )
            self._metrics.notifications.labels(
                route=route, scheme=scheme, outcome="success" if ok else "failure"
            ).inc()
        return failures
