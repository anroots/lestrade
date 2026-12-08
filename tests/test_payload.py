import pytest
from conftest import group_fixture, load_fixture

from lestrade.payload import PayloadError, parse_alert_group


def test_firing():
    g = group_fixture("firing")
    assert g.status == "firing"
    assert g.alertname == "PodCrashLooping"
    assert g.label("severity") == "warning"
    assert len(g.firing) == 1 and not g.resolved
    assert g.alerts[0].generator_url.startswith("http://prometheus")


def test_mixed():
    g = group_fixture("mixed")
    assert len(g.firing) == 2 and len(g.resolved) == 1
    assert g.fingerprints == sorted(g.fingerprints)


def test_optional_fields_default_to_empty():
    data = {
        "status": "firing",
        "groupKey": "k",
        "alerts": [
            {
                "status": "firing",
                "labels": {},
                "annotations": {},
                "startsAt": "t",
                "fingerprint": "f",
            }
        ],
    }
    g = parse_alert_group(data)
    assert g.group_labels == {} and g.external_url == "" and g.truncated_alerts == 0
    assert g.alerts[0].ends_at == "" and g.alerts[0].generator_url == ""
    assert g.alertname == ""


def test_invalid_fixture():
    with pytest.raises(PayloadError, match="groupKey is required"):
        parse_alert_group(load_fixture("invalid"))


def _base():
    return load_fixture("firing")


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d.pop("status"), "status is required"),
        (lambda d: d.update(status="pending"), "firing or resolved"),
        (lambda d: d.update(alerts=[]), "non-empty list"),
        (lambda d: d.update(alerts="x"), "non-empty list"),
        (lambda d: d.update(version="3"), "version"),
        (lambda d: d["alerts"][0].pop("fingerprint"), "alerts[0].fingerprint is required"),
        (lambda d: d["alerts"][0].pop("labels"), "alerts[0].labels is required"),
        (lambda d: d["alerts"][0].pop("annotations"), "annotations is required"),
        (lambda d: d["alerts"][0].pop("startsAt"), "startsAt is required"),
        (lambda d: d["alerts"][0].update(labels={"a": 1}), "mapping of strings"),
        (lambda d: d.update(truncatedAlerts=-1), "truncatedAlerts"),
        (lambda d: d.update(commonLabels=[]), "commonLabels"),
    ],
)
def test_invalid(mutate, message):
    data = _base()
    mutate(data)
    with pytest.raises(PayloadError) as exc:
        parse_alert_group(data)
    assert message in str(exc.value)


def test_not_an_object():
    with pytest.raises(PayloadError, match="JSON object"):
        parse_alert_group([1])
