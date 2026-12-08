import json

import pytest
import requests
import responses
from conftest import HOLMES_URL, INVESTIGATION, VERIFICATION, holmes_response

from lestrade import __version__
from lestrade.holmes import HolmesClient, HolmesError
from lestrade.report import InvestigationReport, VerificationReport

CHAT = HOLMES_URL + "/api/chat"


def run(client=None, kind="investigation", model=None):
    client = client or HolmesClient(HOLMES_URL, api_key="key", timeout=5)
    return client.run(kind, "the ask", "the system prompt", model)


@responses.activate
def test_request_shape_and_result():
    responses.post(CHAT, json=holmes_response(INVESTIGATION, tool_calls=7, request_id="abc"))
    result = run(model="fast")
    assert isinstance(result.report, InvestigationReport)
    assert result.tool_calls == 7 and result.request_id == "abc"
    req = responses.calls[0].request
    assert req.headers["X-API-Key"] == "key"
    assert req.headers["User-Agent"] == f"lestrade/{__version__}"
    assert req.headers["Content-Type"] == "application/json"
    body = json.loads(req.body)
    assert body["ask"] == "the ask"
    assert body["model"] == "fast"
    assert body["additional_system_prompt"] == "the system prompt"
    js = body["response_format"]["json_schema"]
    assert js["name"] == "lestrade_investigation" and js["strict"] is True


@responses.activate
def test_model_and_api_key_omitted_when_unset():
    responses.post(CHAT, json=holmes_response(VERIFICATION, request_id=None, tool_calls=0))
    result = run(HolmesClient(HOLMES_URL), kind="verification")
    assert isinstance(result.report, VerificationReport)
    assert result.request_id is None
    req = responses.calls[0].request
    assert "X-API-Key" not in req.headers
    assert "model" not in json.loads(req.body)


@responses.activate
def test_no_retries():
    responses.post(CHAT, status=503, body="busy")
    with pytest.raises(HolmesError):
        run()
    assert len(responses.calls) == 1


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"body": requests.ConnectionError("refused")}, "cannot connect to Holmes"),
        ({"body": requests.ReadTimeout("slow")}, "timed out"),
        ({"status": 500, "body": "x" * 300}, "HTTP 500: " + "x" * 200),
        ({"json": {"conversation_history": []}}, "no analysis"),
        ({"body": "<html>"}, "not JSON"),
        ({"json": {"analysis": "Here is my analysis: it is DNS."}}, "not valid JSON"),
        ({"json": {"analysis": json.dumps({"summary": "x"})}}, "does not match the Report"),
    ],
)
@responses.activate
def test_failures(kwargs, reason):
    responses.post(CHAT, **kwargs)
    with pytest.raises(HolmesError) as exc:
        run()
    assert reason in str(exc.value)
    if "HTTP 500" in reason:
        assert str(exc.value).endswith("x" * 200)
        assert "x" * 201 not in str(exc.value)


def test_timeouts_passed_to_requests():
    seen = {}

    class Session(requests.Session):
        def post(self, url, **kw):
            seen.update(kw)
            raise requests.ConnectTimeout()

    with pytest.raises(HolmesError, match="timed out"):
        run(HolmesClient(HOLMES_URL, timeout=42, session=Session()))
    assert seen["timeout"] == (10, 42)
