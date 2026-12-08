"""Configuration: one YAML file read at startup, parsed into frozen dataclasses."""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import yaml

from . import secrets
from .log import redact_uris

DEFAULT_PATH = "/etc/lestrade/config.yaml"
RESOLVED_MODES = ("skip", "notify", "verify")
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
ROUTE_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class ConfigError(ValueError):
    """The configuration is invalid; the message says why."""


@dataclass(frozen=True)
class ServerConfig:
    port: int = 8080
    threads: int = 8
    max_body_bytes: int = 1024 * 1024


@dataclass(frozen=True)
class WorkersConfig:
    concurrency: int = 2
    queue_size: int = 50
    shutdown_timeout: int = 60


@dataclass(frozen=True)
class PromptConfig:
    max_alerts: int = 10


@dataclass(frozen=True)
class HolmesConfig:
    url: str
    model: str | None = None
    timeout: int = 600
    additional_context: str = ""
    api_key: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class RouteConfig:
    """A Route with its settings already resolved against the global defaults."""

    name: str
    destinations: tuple[str, ...] = field(repr=False)
    resolved_mode: str
    model: str | None
    additional_context: str = ""


@dataclass(frozen=True)
class Config:
    holmes: HolmesConfig
    routes: Mapping[str, RouteConfig]
    log_level: str = "INFO"
    server: ServerConfig = ServerConfig()
    workers: WorkersConfig = WorkersConfig()
    dedup_ttl_seconds: int = 300
    resolved_mode: str = "skip"
    secrets_dir: str = "/run/secrets/lestrade"
    prompt: PromptConfig = PromptConfig()
    webhook_token: str | None = field(default=None, repr=False)

    def redacted(self) -> dict[str, Any]:
        """A loggable view: secrets shown only as set/unset, Destinations only by scheme."""
        return {
            "log_level": self.log_level,
            "server": vars(self.server),
            "workers": vars(self.workers),
            "dedup_ttl_seconds": self.dedup_ttl_seconds,
            "resolved_mode": self.resolved_mode,
            "secrets_dir": self.secrets_dir,
            "prompt": vars(self.prompt),
            "holmes": {
                "url": self.holmes.url,
                "model": self.holmes.model,
                "timeout": self.holmes.timeout,
                "additional_context": self.holmes.additional_context,
                "api_key": "<set>" if self.holmes.api_key else "<unset>",
            },
            "webhook_token": "<set>" if self.webhook_token else "<unset>",
            "routes": {
                name: {
                    "destinations": [redact_uris(u) for u in r.destinations],
                    "resolved_mode": r.resolved_mode,
                    "model": r.model,
                    "additional_context": r.additional_context,
                }
                for name, r in self.routes.items()
            },
        }


def _section(data: Any, where: str, allowed: set[str]) -> dict[str, Any]:
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"{where} must be a mapping")
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ConfigError(
            f"unknown key {where}.{unknown[0]}" if where else f"unknown key {unknown[0]}"
        )
    return data


def _int(data: dict, key: str, where: str, default: int, *, allow_zero: bool = False) -> int:
    value = data.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ConfigError(f"{where}{key} must be an integer")
    if value < 0 or (value == 0 and not allow_zero):
        raise ConfigError(f"{where}{key} must be positive")
    return value


def _str(data: dict, key: str, where: str, default: str | None, *, nullable: bool = False):
    value = data.get(key, default)
    if value is None and nullable:
        return None
    if not isinstance(value, str):
        raise ConfigError(f"{where}{key} must be a string")
    return value


def _enum(data: dict, key: str, where: str, default, choices, *, nullable: bool = False):
    value = data.get(key, default)
    if value is None and nullable:
        return None
    if value not in choices:
        raise ConfigError(f"{where}{key} must be one of {', '.join(choices)}")
    return value


def config_from_dict(data: Any, env: Mapping[str, str] | None = None) -> Config:
    """Validate a parsed config document and resolve its secrets.

    Secrets come from ``secrets_dir`` first and then from ``env``, which defaults to no
    variables at all so that tests stay independent of the process environment.
    """
    env = {} if env is None else env
    if not isinstance(data, dict):
        raise ConfigError("the document must be a mapping")
    top = _section(
        data,
        "",
        {
            "log_level",
            "server",
            "workers",
            "dedup_ttl_seconds",
            "resolved_mode",
            "secrets_dir",
            "prompt",
            "holmes",
            "routes",
        },
    )

    log_level = top.get("log_level", "INFO")
    if not isinstance(log_level, str) or log_level.upper() not in LOG_LEVELS:
        raise ConfigError(f"log_level must be one of {', '.join(LOG_LEVELS)}")

    s = _section(top.get("server"), "server", {"port", "threads", "max_body_bytes"})
    d = ServerConfig()
    server = ServerConfig(
        port=_int(s, "port", "server.", d.port),
        threads=_int(s, "threads", "server.", d.threads),
        max_body_bytes=_int(s, "max_body_bytes", "server.", d.max_body_bytes),
    )
    if server.port > 65535:
        raise ConfigError("server.port must be at most 65535")

    w = _section(top.get("workers"), "workers", {"concurrency", "queue_size", "shutdown_timeout"})
    dw = WorkersConfig()
    workers = WorkersConfig(
        concurrency=_int(w, "concurrency", "workers.", dw.concurrency),
        queue_size=_int(w, "queue_size", "workers.", dw.queue_size),
        shutdown_timeout=_int(w, "shutdown_timeout", "workers.", dw.shutdown_timeout),
    )

    p = _section(top.get("prompt"), "prompt", {"max_alerts"})
    prompt = PromptConfig(max_alerts=_int(p, "max_alerts", "prompt.", PromptConfig().max_alerts))

    dedup_ttl = _int(top, "dedup_ttl_seconds", "", 300, allow_zero=True)
    resolved_mode = _enum(top, "resolved_mode", "", "skip", RESOLVED_MODES)
    secrets_dir = _str(top, "secrets_dir", "", "/run/secrets/lestrade")

    h = _section(top.get("holmes"), "holmes", {"url", "model", "timeout", "additional_context"})
    url = h.get("url")
    if not url:
        raise ConfigError("holmes.url is required")
    if not isinstance(url, str):
        raise ConfigError("holmes.url must be a string")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ConfigError("holmes.url must be an http(s) URL")
    holmes = HolmesConfig(
        url=url.rstrip("/"),
        model=_str(h, "model", "holmes.", None, nullable=True),
        timeout=_int(h, "timeout", "holmes.", 600),
        additional_context=_str(h, "additional_context", "holmes.", "") or "",
        api_key=secrets.read_secret(secrets.HOLMES_API_KEY, secrets_dir, env),
    )

    raw_routes = top.get("routes")
    if not isinstance(raw_routes, dict) or not raw_routes:
        raise ConfigError("routes is required and must be a mapping")
    for name in raw_routes:
        if not isinstance(name, str) or not ROUTE_NAME.match(name):
            raise ConfigError(f"route name {name!r} must match {ROUTE_NAME.pattern}")
    if "default" not in raw_routes:
        raise ConfigError('routes must contain a route named "default"')
    routes: dict[str, RouteConfig] = {}
    for name, raw in raw_routes.items():
        where = f"routes.{name}."
        r = _section(
            raw, f"routes.{name}", {"urls", "resolved_mode", "model", "additional_context"}
        )
        urls = r.get("urls") or []
        if not isinstance(urls, list) or not all(isinstance(u, str) and u.strip() for u in urls):
            raise ConfigError(f"{where}urls must be a list of Apprise URIs")
        secret = secrets.read_secret(secrets.apprise_urls_secret(name), secrets_dir, env)
        destinations = tuple(u.strip() for u in urls) + tuple(secrets.parse_uri_list(secret))
        if not destinations:
            raise ConfigError(
                f"route {name} has no Destination: set {where}urls or the secret "
                f"{secrets.apprise_urls_secret(name)}"
            )
        routes[name] = RouteConfig(
            name=name,
            destinations=destinations,
            resolved_mode=_enum(r, "resolved_mode", where, None, RESOLVED_MODES, nullable=True)
            or resolved_mode,
            model=_str(r, "model", where, None, nullable=True) or holmes.model,
            additional_context=_str(r, "additional_context", where, "") or "",
        )

    return Config(
        holmes=holmes,
        routes=routes,
        log_level=log_level.upper(),
        server=server,
        workers=workers,
        dedup_ttl_seconds=dedup_ttl,
        resolved_mode=resolved_mode,
        secrets_dir=secrets_dir,
        prompt=prompt,
        webhook_token=secrets.read_secret(secrets.WEBHOOK_TOKEN, secrets_dir, env),
    )


def config_path(env: Mapping[str, str] = os.environ) -> str:
    return env.get("LESTRADE_CONFIG") or DEFAULT_PATH


def load(path: str | None = None, env: Mapping[str, str] = os.environ) -> Config:
    """Read and validate the config file, resolving secrets from files and the environment."""
    path = path or config_path(env)
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except OSError as e:
        raise ConfigError(f"cannot read {path}: {e.strerror}") from None
    except yaml.YAMLError as e:
        raise ConfigError(f"{path} is not valid YAML: {e}") from None
    return config_from_dict(data, env)
