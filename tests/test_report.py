import copy

import pytest
from conftest import INVESTIGATION, VERIFICATION

from lestrade.report import (
    INVESTIGATION_SCHEMA,
    VERIFICATION_SCHEMA,
    InvestigationReport,
    SchemaError,
    VerificationReport,
    parse_report,
    response_format,
)


def test_response_format_is_strict():
    rf = response_format("investigation")
    assert rf["type"] == "json_schema"
    assert rf["json_schema"]["name"] == "lestrade_investigation"
    assert rf["json_schema"]["strict"] is True
    assert response_format("verification")["json_schema"]["name"] == "lestrade_verification"


@pytest.mark.parametrize("schema", [INVESTIGATION_SCHEMA, VERIFICATION_SCHEMA])
def test_schemas_require_every_field(schema):
    assert set(schema["required"]) == set(schema["properties"])
    assert schema["additionalProperties"] is False


def test_parse_investigation():
    r = parse_report("investigation", INVESTIGATION)
    assert isinstance(r, InvestigationReport)
    assert r.verdict == "actionable"
    assert r.evidence == tuple(INVESTIGATION["evidence"])


def test_parse_verification():
    assert isinstance(parse_report("verification", VERIFICATION), VerificationReport)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d.pop("root_cause"), "$.root_cause is required"),
        (lambda d: d.update(extra="x"), "$.extra is not allowed"),
        (lambda d: d.update(verdict="urgent"), "$.verdict must be one of"),
        (lambda d: d.update(confidence="certain"), "$.confidence must be one of"),
        (lambda d: d.update(summary=1), "$.summary must be a string"),
        (lambda d: d.update(evidence="x"), "$.evidence must be an array"),
        (lambda d: d.update(evidence=["a"] * 6), "at most 5"),
        (lambda d: d.update(evidence=[1]), "$.evidence[0] must be a string"),
    ],
)
def test_schema_violations(mutate, message):
    data = copy.deepcopy(INVESTIGATION)
    mutate(data)
    with pytest.raises(SchemaError) as exc:
        parse_report("investigation", data)
    assert message in str(exc.value)


def test_not_an_object():
    with pytest.raises(SchemaError, match="must be an object"):
        parse_report("verification", ["x"])
