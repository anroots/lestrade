import dataclasses
import logging
from urllib.parse import unquote

from conftest import INVESTIGATION, VERIFICATION, group_fixture

from lestrade.holmes import HolmesResult
from lestrade.metrics import Metrics
from lestrade.notify import (
    Notifier,
    redact_uri,
    render_fallback,
    render_investigation,
    render_resolved,
    render_verification,
    silence_link,
    title,
)
from lestrade.report import parse_report


def result(kind="investigation", data=None, **kw):
    data = data or (INVESTIGATION if kind == "investigation" else VERIFICATION)
    defaults = {"tool_calls": 7, "request_id": "abc", "duration_s": 84.2}
    return HolmesResult(report=parse_report(kind, data), **{**defaults, **kw})


def test_redact_uri():
    assert redact_uri("discord://webhook_id/webhook_token") == "discord://…"
    assert redact_uri("not a uri") == "…"


def test_title():
    assert title(group_fixture("firing")) == "[warning] PodCrashLooping"
    assert title(group_fixture("mixed")) == "[critical] KubeNodeNotReady (+1)"
    assert title(group_fixture("resolved"), "RESOLVED ") == "RESOLVED [warning] PodCrashLooping"
    assert title(group_fixture("truncated")) == "[warning] HighLatency (+11)"


def test_title_falls_back_to_first_alert_then_unknown():
    g = group_fixture("firing")
    g = dataclasses.replace(g, common_labels={})
    assert title(g) == "[warning] PodCrashLooping"
    a = dataclasses.replace(g.alerts[0], labels={})
    assert title(dataclasses.replace(g, alerts=(a,))) == "[unknown] unknown"


def test_silence_link():
    link = silence_link(group_fixture("firing"))
    base, _, filter_ = link.partition("?filter=")
    assert base == "http://alertmanager.example:9093/#/silences/new"
    assert unquote(filter_) == '{alertname="PodCrashLooping",namespace="foo"}'
    assert "{" not in filter_ and '"' not in filter_


def test_silence_link_omitted_without_external_url():
    g = dataclasses.replace(group_fixture("firing"), external_url="")
    assert silence_link(g) is None


def test_silence_link_escapes_quotes():
    g = dataclasses.replace(group_fixture("firing"), group_labels={"job": 'a"b'})
    assert unquote(silence_link(g).partition("?filter=")[2]) == '{job="a\\"b"}'


def test_investigation_body():
    msg = render_investigation(group_fixture("firing"), result(), model="x", max_alerts=10)
    assert msg.title == "[warning] PodCrashLooping"
    assert msg.notify_type == "failure"
    lines = msg.body.splitlines()
    assert lines[0] == f"**Summary:** {INVESTIGATION['summary']}"
    assert lines[1] == "**Verdict:** actionable · **Confidence:** medium"
    assert "**Root cause**\nConfigMap foo/bar-config was deleted." in msg.body
    assert "**Suggested fix**\nRestore the ConfigMap from Git." in msg.body
    assert "**Evidence**\n- Container exits with 'config not found'\n- ConfigMap absent" in msg.body
    assert (
        "**Alerts**\n- PodCrashLooping, namespace=foo pod=bar, since 2026-12-08T10:00:00Z "
        "([source](http://prometheus.example:9090/graph?g0.expr=up))"
    ) in msg.body
    footer = lines[-1]
    assert footer.startswith("[Silence](http://alertmanager.example:9093/#/silences/new?filter=")
    assert footer.endswith(" · model `x` · 7 tool calls · 84s · request `abc`")


def test_non_actionable_verdict_is_warning():
    data = {**INVESTIGATION, "verdict": "transient"}
    msg = render_investigation(group_fixture("firing"), result(data=data), model=None, max_alerts=5)
    assert msg.notify_type == "warning"
    assert "model `" not in msg.body


def test_mixed_alert_list_marks_resolved_and_hides_common_labels():
    msg = render_investigation(group_fixture("mixed"), result(), model=None, max_alerts=10)
    assert "- KubeNodeNotReady, node=node-1, since 2026-12-08T10:00:00Z" in msg.body
    assert "node=node-3, since 2026-12-08T09:00:00Z (resolved)" in msg.body
    assert "job=" not in msg.body


def test_alert_list_truncation():
    msg = render_investigation(group_fixture("truncated"), result(), model=None, max_alerts=10)
    # 2 beyond max_alerts plus 5 truncated by Alertmanager
    assert "- … and 7 more" in msg.body


def test_verification_body():
    msg = render_verification(
        group_fixture("resolved"), result("verification"), model=None, max_alerts=10
    )
    assert msg.title == "RESOLVED [warning] PodCrashLooping"
    assert msg.notify_type == "success"
    for heading in ("**Summary:**", "**Stabilization**", "**Residual risk**", "**Follow-up**"):
        assert heading in msg.body
    assert "from 2026-12-08T10:00:00Z to 2026-12-08T10:20:00Z" in msg.body
    assert "request `abc`" in msg.body


def test_resolved_body():
    msg = render_resolved(group_fixture("resolved"), max_alerts=10)
    assert msg.title == "RESOLVED [warning] PodCrashLooping"
    assert msg.notify_type == "success"
    assert msg.body.startswith("**Alerts**\n- PodCrashLooping")
    assert "to 2026-12-08T10:20:00Z" in msg.body
    assert "[Silence](" in msg.body
    assert "tool call" not in msg.body


def test_fallback_body():
    msg = render_fallback(group_fixture("firing"), "Holmes returned HTTP 500: x", max_alerts=10)
    assert msg.title == "INVESTIGATION FAILED [warning] PodCrashLooping"
    assert msg.notify_type == "warning"
    assert msg.body.startswith("Investigation failed: Holmes returned HTTP 500: x")
    assert "**Summary:** Pod foo/bar is crash looping" in msg.body
    assert "**Description:** Pod foo/bar restarted" in msg.body
    assert "**Alerts**" in msg.body and "[Silence](" in msg.body


def test_one_failing_destination_does_not_block_others(fake_apprise, json_logs):
    metrics = Metrics()
    notifier = Notifier(metrics, fake_apprise)
    msg = render_resolved(group_fixture("resolved"), max_alerts=10)
    dests = (
        "discord://fail-id/secret-token",
        "slack://boom/secret-token",
        "json://invalid/secret-token",
        "json://ok/secret-token",
    )
    failures = notifier.send("default", dests, msg, group_key="gk")
    assert failures == 3
    assert [m["uri"] for m in fake_apprise.sent] == ["json://ok/secret-token"]
    assert fake_apprise.sent[0]["type"] == "success"

    records = json_logs.records
    assert all("secret-token" not in line for line in json_logs.lines)
    failed = [r for r in records if r["msg"] == "notification failed"]
    assert [r["destination_scheme"] for r in failed] == ["discord://…", "slack://…", "json://…"]
    assert all(r["route"] == "default" and r["group_key"] == "gk" for r in failed)
    sent = [r for r in records if r["msg"] == "notification sent"]
    assert len(sent) == 1

    sample = metrics.registry.get_sample_value
    labels = {"route": "default", "outcome": "failure"}
    assert sample("lestrade_notifications_total", {**labels, "scheme": "discord"}) == 1
    assert sample("lestrade_notifications_total", {**labels, "scheme": "json"}) == 1
    ok = {"route": "default", "scheme": "json", "outcome": "success"}
    assert sample("lestrade_notifications_total", ok) == 1


def test_apprise_log_records_are_redacted(json_logs):
    logging.getLogger("apprise").warning("Failed to send to discord://id/secret-token: 500")
    assert "secret-token" not in json_logs.lines[-1]
    assert "discord://…" in json_logs.lines[-1]
