import pytest
from conftest import make_config

from lestrade.config import ConfigError, config_from_dict, load


def test_defaults():
    cfg = make_config()
    assert cfg.server.port == 8080
    assert cfg.server.threads == 8
    assert cfg.server.max_body_bytes == 1048576
    assert (cfg.workers.concurrency, cfg.workers.queue_size, cfg.workers.shutdown_timeout) == (
        2,
        50,
        60,
    )
    assert cfg.dedup_ttl_seconds == 300
    assert cfg.resolved_mode == "skip"
    assert cfg.prompt.max_alerts == 10
    assert cfg.holmes.timeout == 600
    assert cfg.holmes.model is None
    assert cfg.webhook_token is None


def test_route_inherits_global_settings():
    cfg = make_config(
        {"resolved_mode": "verify", "holmes": {"model": "fast"}},
        routes={"default": {"urls": ["json://x"]}, "b": {"urls": ["json://y"], "model": "big"}},
    )
    assert cfg.routes["default"].resolved_mode == "verify"
    assert cfg.routes["default"].model == "fast"
    assert cfg.routes["b"].model == "big"


def test_route_may_be_empty_when_secret_supplies_destinations(tmp_path):
    (tmp_path / "apprise-urls-oncall").write_text("# pager\n\npagerduty://key\n  ntfy://t  \n")
    cfg = make_config(
        secrets_dir=str(tmp_path),
        routes={"default": {"urls": ["json://x"]}, "oncall": None},
    )
    assert cfg.routes["oncall"].destinations == ("pagerduty://key", "ntfy://t")


def test_inline_and_secret_destinations_combine():
    cfg = make_config(
        env={"LESTRADE_APPRISE_URLS_DEFAULT": "discord://a/b"},
        routes={"default": {"urls": ["json://x"]}},
    )
    assert cfg.routes["default"].destinations == ("json://x", "discord://a/b")


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"holmes": {"url": None}}, "holmes.url is required"),
        ({"holmes": {"url": "ftp://holmes"}}, "http(s)"),
        ({"resolved_mode": "maybe"}, "resolved_mode must be one of"),
        ({"log_level": "TRACE"}, "log_level"),
        ({"workers": {"concurrency": 0}}, "workers.concurrency must be positive"),
        ({"workers": {"queue_size": -1}}, "positive"),
        ({"server": {"port": "80"}}, "server.port must be an integer"),
        ({"server": {"threads": True}}, "integer"),
        ({"holmes": {"timeout": 0}}, "holmes.timeout must be positive"),
        ({"dedup_ttl_seconds": -5}, "positive"),
        ({"routes": {"Default": {"urls": ["json://x"]}}}, "must match"),
        ({"routes": {"other": {"urls": ["json://x"]}}}, '"default"'),
        ({"routes": {}}, "routes is required"),
        ({"routes": {"default": {}}}, "no Destination"),
        ({"routes": {"default": {"urls": ["json://x"], "resolved_mode": "x"}}}, "resolved_mode"),
        ({"routes": {"default": {"url": ["json://x"]}}}, "unknown key routes.default.url"),
        ({"workerz": {}}, "unknown key workerz"),
        ({"server": {"prot": 1}}, "unknown key server.prot"),
    ],
)
def test_invalid(override, message):
    with pytest.raises(ConfigError, match=None) as exc:
        make_config(override)
    assert message in str(exc.value)


def test_unknown_key_in_route_is_rejected_even_with_destinations():
    with pytest.raises(ConfigError, match="unknown key"):
        make_config(routes={"default": {"urls": ["json://x"], "modle": "x"}})


def test_dedup_ttl_zero_is_allowed():
    assert make_config(dedup_ttl_seconds=0).dedup_ttl_seconds == 0


def test_document_must_be_mapping():
    with pytest.raises(ConfigError):
        config_from_dict(None)


def test_redacted_hides_secrets_and_uris(tmp_path):
    (tmp_path / "webhook-token").write_text("s3cret")
    (tmp_path / "holmes-api-key").write_text("k3y")
    cfg = make_config(
        secrets_dir=str(tmp_path), routes={"default": {"urls": ["discord://id/token"]}}
    )
    dump = str(cfg.redacted())
    assert (
        "s3cret" not in dump
        and "k3y" not in dump
        and "token" not in dump.replace("webhook_token", "")
    )
    assert "discord://…" in dump
    assert "s3cret" not in repr(cfg)


def test_load_reads_yaml(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        "holmes:\n  url: http://holmes:5050\nroutes:\n  default:\n    urls: [json://sink]\n"
        f"secrets_dir: {tmp_path}\n"
    )
    cfg = load(str(path), env={"LESTRADE_WEBHOOK_TOKEN": "t"})
    assert cfg.holmes.url == "http://holmes:5050"
    assert cfg.webhook_token == "t"


def test_load_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="cannot read"):
        load(str(tmp_path / "nope.yaml"), env={})
