from lestrade.secrets import env_name, parse_uri_list, read_secret


def test_env_name():
    assert env_name("holmes-api-key") == "LESTRADE_HOLMES_API_KEY"
    assert env_name("apprise-urls-on-call") == "LESTRADE_APPRISE_URLS_ON_CALL"


def test_file_wins_over_env(tmp_path):
    (tmp_path / "webhook-token").write_text("  from-file\n")
    env = {"LESTRADE_WEBHOOK_TOKEN": "from-env"}
    assert read_secret("webhook-token", tmp_path, env) == "from-file"


def test_env_fallback(tmp_path):
    assert read_secret("webhook-token", tmp_path, {"LESTRADE_WEBHOOK_TOKEN": "e"}) == "e"


def test_unset(tmp_path):
    assert read_secret("webhook-token", tmp_path, {}) is None
    assert read_secret("webhook-token", tmp_path, {"LESTRADE_WEBHOOK_TOKEN": " "}) is None


def test_missing_dir_falls_back_to_env():
    assert read_secret("x", "/does/not/exist", {"LESTRADE_X": "v"}) == "v"


def test_parse_uri_list():
    assert parse_uri_list("a://1\n\n# comment\n  b://2  \n") == ["a://1", "b://2"]
    assert parse_uri_list(None) == []
