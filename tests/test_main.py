import json

import pytest

from lestrade import __main__ as main_mod


def test_invalid_config_exits_nonzero(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text("holmes:\n  url: ftp://x\nroutes:\n  default:\n    urls: [json://x]\n")
    monkeypatch.setenv("LESTRADE_CONFIG", str(path))
    with pytest.raises(SystemExit) as exc:
        main_mod.main([])
    assert str(exc.value).startswith("configuration error: holmes.url")


def test_check_config(tmp_path, monkeypatch, capsys):
    path = tmp_path / "config.yaml"
    path.write_text(
        f"secrets_dir: {tmp_path}\nholmes:\n  url: http://h\n"
        "routes:\n  default:\n    urls: [discord://id/tok]\n"
    )
    monkeypatch.setenv("LESTRADE_CONFIG", str(path))
    main_mod.main(["check-config"])
    out = json.loads(capsys.readouterr().out)
    assert out["routes"]["default"]["destinations"] == ["discord://…"]


def test_usage():
    with pytest.raises(SystemExit, match="usage"):
        main_mod.main(["serve"])


def test_execs_gunicorn(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text("holmes:\n  url: http://h\nroutes:\n  default:\n    urls: [json://x]\n")
    conf = tmp_path / "gunicorn.conf.py"
    conf.write_text("")
    monkeypatch.setenv("LESTRADE_CONFIG", str(path))
    monkeypatch.setenv("LESTRADE_GUNICORN_CONFIG", str(conf))
    calls = []
    monkeypatch.setattr(main_mod.os, "execv", lambda exe, argv: calls.append(argv))
    main_mod.main([])
    assert calls[0][-3:] == ["--config", str(conf), "lestrade.app:create_wsgi_app()"]
