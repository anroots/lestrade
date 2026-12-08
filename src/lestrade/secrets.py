"""Secret resolution: a file in secrets_dir first, then a LESTRADE_* environment variable."""

from collections.abc import Mapping
from pathlib import Path

HOLMES_API_KEY = "holmes-api-key"
WEBHOOK_TOKEN = "webhook-token"


def apprise_urls_secret(route: str) -> str:
    return f"apprise-urls-{route}"


def env_name(name: str) -> str:
    """``holmes-api-key`` -> ``LESTRADE_HOLMES_API_KEY``."""
    return "LESTRADE_" + name.upper().replace("-", "_")


def read_secret(name: str, secrets_dir: str | Path, env: Mapping[str, str]) -> str | None:
    """The secret's value, or None if unset. Empty values count as unset."""
    path = Path(secrets_dir) / name
    if path.is_file():
        value = path.read_text(encoding="utf-8").strip()
        return value or None
    value = env.get(env_name(name), "").strip()
    return value or None


def parse_uri_list(text: str | None) -> list[str]:
    """Newline-separated URIs; blank lines and ``#`` comments are ignored."""
    if not text:
        return []
    uris = []
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            uris.append(line)
    return uris
