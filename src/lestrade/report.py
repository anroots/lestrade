"""Report JSON schemas for Holmes's structured output, their validation and the Report types."""

from dataclasses import dataclass
from typing import Any

INVESTIGATION = "investigation"
VERIFICATION = "verification"
VERDICTS = ("actionable", "transient", "noise")
CONFIDENCES = ("low", "medium", "high")

INVESTIGATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "One or two sentences: what is happening."},
        "root_cause": {
            "type": "string",
            "description": "The most likely root cause, or the best hypothesis.",
        },
        "suggested_fix": {"type": "string", "description": "Concrete next step(s) for a human."},
        "confidence": {
            "type": "string",
            "enum": list(CONFIDENCES),
            "description": "Confidence in root_cause.",
        },
        "verdict": {
            "type": "string",
            "enum": list(VERDICTS),
            "description": "actionable: a human should act. transient: a self-resolving blip. "
            "noise: the alert itself needs tuning.",
        },
        "evidence": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 5,
            "description": "Short facts the conclusion rests on.",
        },
    },
    "required": ["summary", "root_cause", "suggested_fix", "confidence", "verdict", "evidence"],
    "additionalProperties": False,
}

VERIFICATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "What the alert was, and that it cleared."},
        "stabilization": {
            "type": "string",
            "description": "What changed so the system recovered "
            "(restart, scale, traffic drop, self-heal, ...).",
        },
        "residual_risk": {
            "type": "string",
            "description": "Likelihood of recurrence, and anything still degraded.",
        },
        "follow_up": {"type": "string", "description": 'Suggested follow-up, or "none".'},
    },
    "required": ["summary", "stabilization", "residual_risk", "follow_up"],
    "additionalProperties": False,
}

SCHEMAS = {
    INVESTIGATION: ("lestrade_investigation", INVESTIGATION_SCHEMA),
    VERIFICATION: ("lestrade_verification", VERIFICATION_SCHEMA),
}


class SchemaError(ValueError):
    """A Report does not match its schema; the message names the first violation."""


@dataclass(frozen=True)
class InvestigationReport:
    summary: str
    root_cause: str
    suggested_fix: str
    confidence: str
    verdict: str
    evidence: tuple[str, ...]


@dataclass(frozen=True)
class VerificationReport:
    summary: str
    stabilization: str
    residual_risk: str
    follow_up: str


Report = InvestigationReport | VerificationReport


def response_format(kind: str) -> dict[str, Any]:
    """The ``response_format`` for Holmes's /api/chat, strict JSON schema."""
    name, schema = SCHEMAS[kind]
    return {
        "type": "json_schema",
        "json_schema": {"name": name, "strict": True, "schema": schema},
    }


def validate(value: Any, schema: dict[str, Any], path: str = "$") -> None:
    """Check value against the subset of JSON Schema the Report schemas use."""
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            raise SchemaError(f"{path} must be an object")
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                raise SchemaError(f"{path}.{key} is required")
        if schema.get("additionalProperties") is False:
            extra = sorted(set(value) - set(props))
            if extra:
                raise SchemaError(f"{path}.{extra[0]} is not allowed")
        for key, sub in props.items():
            if key in value:
                validate(value[key], sub, f"{path}.{key}")
    elif kind == "array":
        if not isinstance(value, list):
            raise SchemaError(f"{path} must be an array")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            raise SchemaError(f"{path} must have at most {schema['maxItems']} items")
        for i, item in enumerate(value):
            validate(item, schema.get("items", {}), f"{path}[{i}]")
    elif kind == "string" and not isinstance(value, str):
        raise SchemaError(f"{path} must be a string")
    if "enum" in schema and value not in schema["enum"]:
        raise SchemaError(f"{path} must be one of {', '.join(schema['enum'])}")


def parse_report(kind: str, data: Any) -> Report:
    """Validate decoded Holmes output against the kind's schema and build the Report."""
    validate(data, SCHEMAS[kind][1])
    if kind == INVESTIGATION:
        return InvestigationReport(
            summary=data["summary"],
            root_cause=data["root_cause"],
            suggested_fix=data["suggested_fix"],
            confidence=data["confidence"],
            verdict=data["verdict"],
            evidence=tuple(data["evidence"]),
        )
    return VerificationReport(**data)
