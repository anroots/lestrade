"""HolmesGPT HTTP client: one POST /api/chat per Investigation or Verification, no retries."""

import json
import time
from dataclasses import dataclass
from typing import Any

import requests

from . import __version__
from .report import Report, SchemaError, parse_report, response_format

CONNECT_TIMEOUT = 10


class HolmesError(Exception):
    """Holmes did not produce a valid Report; str(error) is the reason for the Fallback Notice."""


@dataclass(frozen=True)
class HolmesResult:
    report: Report
    tool_calls: int
    request_id: str | None
    duration_s: float


class HolmesClient:
    def __init__(
        self,
        url: str,
        *,
        api_key: str | None = None,
        timeout: float = 600,
        session: requests.Session | None = None,
    ):
        self._endpoint = url.rstrip("/") + "/api/chat"
        self._timeout = (CONNECT_TIMEOUT, timeout)
        self._session = session or requests.Session()
        self._session.headers["User-Agent"] = f"lestrade/{__version__}"
        if api_key:
            self._session.headers["X-API-Key"] = api_key

    def close(self) -> None:
        self._session.close()

    def request_body(
        self, kind: str, ask: str, system_prompt: str, model: str | None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"ask": ask}
        if model:
            body["model"] = model
        body["additional_system_prompt"] = system_prompt
        body["response_format"] = response_format(kind)
        return body

    def run(self, kind: str, ask: str, system_prompt: str, model: str | None) -> HolmesResult:
        """Ask Holmes for a Report of the given kind. Raises HolmesError on any failure."""
        started = time.monotonic()
        try:
            resp = self._session.post(
                self._endpoint,
                json=self.request_body(kind, ask, system_prompt, model),
                timeout=self._timeout,
            )
        except requests.Timeout:
            raise HolmesError(f"Holmes timed out after {self._timeout[1]}s") from None
        except requests.ConnectionError as e:
            raise HolmesError(f"cannot connect to Holmes: {type(e).__name__}") from None
        except requests.RequestException as e:
            raise HolmesError(f"request to Holmes failed: {type(e).__name__}") from None

        if not 200 <= resp.status_code < 300:
            excerpt = resp.text[:200].strip()
            raise HolmesError(f"Holmes returned HTTP {resp.status_code}: {excerpt}")
        try:
            data = resp.json()
        except ValueError:
            raise HolmesError("Holmes returned a response that is not JSON") from None
        analysis = data.get("analysis") if isinstance(data, dict) else None
        if analysis is None or analysis == "":
            raise HolmesError("Holmes response has no analysis")
        if isinstance(analysis, str):
            try:
                analysis = json.loads(analysis)
            except ValueError:
                raise HolmesError("Holmes analysis is not valid JSON") from None
        try:
            report = parse_report(kind, analysis)
        except SchemaError as e:
            raise HolmesError(f"Holmes analysis does not match the Report schema: {e}") from None

        tool_calls = data.get("tool_calls")
        metadata = data.get("metadata")
        request_id = metadata.get("request_id") if isinstance(metadata, dict) else None
        return HolmesResult(
            report=report,
            tool_calls=len(tool_calls) if isinstance(tool_calls, list) else 0,
            request_id=str(request_id) if request_id else None,
            duration_s=time.monotonic() - started,
        )
