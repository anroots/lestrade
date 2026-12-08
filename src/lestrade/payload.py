"""The Alertmanager webhook payload (version 4) as an Alert Group, with validation."""

from dataclasses import dataclass, field
from typing import Any

STATUSES = ("firing", "resolved")


class PayloadError(ValueError):
    """The payload is not a valid Alertmanager webhook; the message says why."""


@dataclass(frozen=True)
class Alert:
    status: str
    labels: dict[str, str]
    annotations: dict[str, str]
    starts_at: str
    fingerprint: str
    ends_at: str = ""
    generator_url: str = ""

    @property
    def alertname(self) -> str:
        return self.labels.get("alertname", "")


@dataclass(frozen=True)
class AlertGroup:
    status: str
    alerts: tuple[Alert, ...]
    group_key: str
    group_labels: dict[str, str] = field(default_factory=dict)
    common_labels: dict[str, str] = field(default_factory=dict)
    common_annotations: dict[str, str] = field(default_factory=dict)
    external_url: str = ""
    receiver: str = ""
    truncated_alerts: int = 0

    @property
    def firing(self) -> tuple[Alert, ...]:
        return tuple(a for a in self.alerts if a.status == "firing")

    @property
    def resolved(self) -> tuple[Alert, ...]:
        return tuple(a for a in self.alerts if a.status == "resolved")

    @property
    def fingerprints(self) -> list[str]:
        return sorted(a.fingerprint for a in self.alerts)

    def label(self, name: str) -> str:
        """A label from commonLabels, falling back to the first Alert; empty if absent."""
        return self.common_labels.get(name) or self.alerts[0].labels.get(name, "")

    @property
    def alertname(self) -> str:
        return self.label("alertname")


def _str(obj: dict, key: str, where: str, *, required: bool) -> str:
    if key not in obj or obj[key] is None:
        if required:
            raise PayloadError(f"{where}{key} is required")
        return ""
    value = obj[key]
    if not isinstance(value, str):
        raise PayloadError(f"{where}{key} must be a string")
    if required and not value:
        raise PayloadError(f"{where}{key} must not be empty")
    return value


def _labels(obj: dict, key: str, where: str, *, required: bool) -> dict[str, str]:
    if key not in obj or obj[key] is None:
        if required:
            raise PayloadError(f"{where}{key} is required")
        return {}
    value = obj[key]
    if not isinstance(value, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in value.items()
    ):
        raise PayloadError(f"{where}{key} must be a mapping of strings")
    return dict(value)


def _status(obj: dict, where: str) -> str:
    status = _str(obj, "status", where, required=True)
    if status not in STATUSES:
        raise PayloadError(f"{where}status must be firing or resolved")
    return status


def parse_alert_group(data: Any) -> AlertGroup:
    """Validate a decoded webhook body and return it as an Alert Group."""
    if not isinstance(data, dict):
        raise PayloadError("body must be a JSON object")
    version = data.get("version")
    if version is not None and version != "4":
        raise PayloadError('version must be "4"')
    status = _status(data, "")
    raw_alerts = data.get("alerts")
    if not isinstance(raw_alerts, list) or not raw_alerts:
        raise PayloadError("alerts must be a non-empty list")
    alerts = []
    for i, raw in enumerate(raw_alerts):
        where = f"alerts[{i}]."
        if not isinstance(raw, dict):
            raise PayloadError(f"alerts[{i}] must be an object")
        alerts.append(
            Alert(
                status=_status(raw, where),
                labels=_labels(raw, "labels", where, required=True),
                annotations=_labels(raw, "annotations", where, required=True),
                starts_at=_str(raw, "startsAt", where, required=True),
                fingerprint=_str(raw, "fingerprint", where, required=True),
                ends_at=_str(raw, "endsAt", where, required=False),
                generator_url=_str(raw, "generatorURL", where, required=False),
            )
        )
    truncated = data.get("truncatedAlerts") or 0
    if not isinstance(truncated, int) or isinstance(truncated, bool) or truncated < 0:
        raise PayloadError("truncatedAlerts must be a non-negative integer")
    return AlertGroup(
        status=status,
        alerts=tuple(alerts),
        group_key=_str(data, "groupKey", "", required=True),
        group_labels=_labels(data, "groupLabels", "", required=False),
        common_labels=_labels(data, "commonLabels", "", required=False),
        common_annotations=_labels(data, "commonAnnotations", "", required=False),
        external_url=_str(data, "externalURL", "", required=False),
        receiver=_str(data, "receiver", "", required=False),
        truncated_alerts=truncated,
    )
