"""A canned HolmesGPT server: POST /api/chat answers with schema-valid Reports by alertname."""

import json
import os
import re
import uuid

from flask import Flask, jsonify, request

app = Flask(__name__)
API_KEY = os.environ.get("HOLMES_API_KEY", "")
SCHEMAS = ("lestrade_investigation", "lestrade_verification")
ALERTNAME = re.compile(r"alertname=([^,\s]+)")


def investigation(alertname: str) -> dict:
    return {
        "summary": f"{alertname} fired in the test environment.",
        "root_cause": f"fake-holmes says {alertname} is caused by a test rule.",
        "suggested_fix": "Nothing to fix: it is a test alert.",
        "confidence": "high",
        "verdict": "noise" if alertname.startswith("TestAlwaysFiring") else "actionable",
        "evidence": [f"alertname is {alertname}", "the expression is constant"],
    }


def verification(alertname: str) -> dict:
    return {
        "summary": f"{alertname} resolved.",
        "stabilization": f"fake-holmes says {alertname} resolved by itself.",
        "residual_risk": "Low.",
        "follow_up": "none",
    }


@app.post("/api/chat")
def chat():
    if API_KEY and request.headers.get("X-API-Key") != API_KEY:
        return jsonify({"detail": "Invalid or missing API key"}), 401
    body = request.get_json(silent=True) or {}
    ask = body.get("ask")
    rf = body.get("response_format") or {}
    schema = rf.get("json_schema") or {}
    if not isinstance(ask, str) or not ask:
        return jsonify({"detail": "ask is required"}), 400
    if rf.get("type") != "json_schema" or schema.get("name") not in SCHEMAS:
        return jsonify({"detail": "unexpected response_format"}), 400
    if schema.get("strict") is not True:
        return jsonify({"detail": "response_format must be strict"}), 400

    match = ALERTNAME.search(ask)
    alertname = match.group(1) if match else "unknown"
    if alertname == "TestHolmesFails":
        return jsonify({"detail": "fake-holmes was told to fail"}), 500
    if alertname == "TestHolmesGarbage":
        analysis = json.dumps({"answer": "It's always DNS."})
    elif schema["name"] == "lestrade_investigation":
        analysis = json.dumps(investigation(alertname))
    else:
        analysis = json.dumps(verification(alertname))
    return jsonify(
        {
            "analysis": analysis,
            "conversation_history": [],
            "tool_calls": [{"tool_call_id": str(i), "tool_name": "fake"} for i in range(3)],
            "metadata": {"request_id": f"fake-{uuid.uuid4().hex[:8]}"},
        }
    )


@app.get("/healthz")
def healthz():
    return "ok"


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5050, threaded=True)
