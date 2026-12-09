#!/usr/bin/env python3
"""
YM // Console — Shared Zero-Dependency Foundation Utilities (`ym_common.py`).

Centralizes cross-cutting primitives (UTC timestamps, URL query redaction,
stdlib HTTP client with structured results, and JSON TTL disk caching) so
every upgrade module stays DRY and dependency-free.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from http.client import HTTPResponse, IncompleteRead
import json
import logging
from pathlib import Path
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def redact_url_query(url: str) -> str:
    """Mask query string values so SAS tokens or API keys never appear in logs."""
    parts = urllib.parse.urlsplit(url)
    if not parts.query:
        return url
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, "REDACTED", ""))


@dataclass(frozen=True)
class HttpResult:
    ok: bool
    status: int | None
    body: bytes
    url: str
    error: str | None = None

    def text(self, encoding: str = "utf-8") -> str:
        return self.body.decode(encoding, errors="replace")


class HttpClient:
    """Thin stdlib urllib wrapper providing uniform headers, timeouts, and error handling."""

    def __init__(
        self, user_agent: str = "ym-console/1.0", default_timeout: int = 15,
        *, max_response_bytes: int | None = None,
    ) -> None:
        self.user_agent = user_agent
        self.default_timeout = default_timeout
        self.max_response_bytes = max_response_bytes

    def request(
        self,
        method: str,
        url: str,
        *,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
        timeout: int | None = None,
        ok_statuses: set[int] | None = None,
    ) -> HttpResult:
        merged_headers = {"User-Agent": self.user_agent}
        if headers:
            merged_headers.update(headers)
        req = urllib.request.Request(url, data=data, method=method, headers=merged_headers)
        # urllib copies normal headers on redirect. Credentials belong to the original request.
        if req.has_header("Authorization"):
            authorization = req.get_header("Authorization")
            req.remove_header("Authorization")
            req.add_unredirected_header("Authorization", authorization)
        safe_url = redact_url_query(url)
        eff_timeout = timeout if timeout is not None else self.default_timeout
        status = None

        try:
            with urllib.request.urlopen(req, timeout=eff_timeout) as resp:
                status = int(getattr(resp, "status", resp.getcode()))
                if self.max_response_bytes is None:
                    body = resp.read()
                else:
                    body = resp.read(self.max_response_bytes + 1)
                    if len(body) > self.max_response_bytes:
                        return HttpResult(False, status, b"", safe_url, "Response exceeds size limit")
                    if isinstance(resp, HTTPResponse) and resp.length:
                        return HttpResult(False, status, b"", safe_url, "Incomplete HTTP response")
                is_ok = (status in ok_statuses) if ok_statuses else (200 <= status < 300)
                return HttpResult(
                    ok=is_ok,
                    status=status,
                    body=body,
                    url=safe_url,
                    error=None if is_ok else f"Unexpected HTTP status {status}",
                )
        except urllib.error.HTTPError as exc:
            return HttpResult(
                ok=False,
                status=int(exc.code),
                body=b"",
                url=safe_url,
                error=f"HTTP {exc.code}: {exc.reason}",
            )
        except IncompleteRead:
            return HttpResult(False, status, b"", safe_url, "Incomplete HTTP response")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return HttpResult(
                ok=False,
                status=None,
                body=b"",
                url=safe_url,
                error=f"Network error: {exc}",
            )

    def get(self, url: str, *, headers: dict[str, str] | None = None, timeout: int | None = None) -> HttpResult:
        return self.request("GET", url, headers=headers, timeout=timeout)

    def put(
        self,
        url: str,
        data: bytes,
        *,
        headers: dict[str, str] | None = None,
        timeout: int | None = None,
        ok_statuses: set[int] | None = None,
    ) -> HttpResult:
        return self.request("PUT", url, data=data, headers=headers, timeout=timeout, ok_statuses=ok_statuses)


class JsonTtlCache:
    """Lightweight JSON list cache on disk with TTL expiration and stale fallback."""

    def __init__(self, path: str | Path, ttl_sec: int = 900) -> None:
        self.path = Path(path)
        self.ttl_sec = ttl_sec

    def read(self, *, allow_stale: bool = False) -> list[dict[str, Any]] | None:
        if not self.path.is_file():
            return None
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                return None
            saved_ts = float(payload.get("saved_epoch", 0))
            if not allow_stale and (time.time() - saved_ts) > self.ttl_sec:
                return None
            items = payload.get("items")
            return items if isinstance(items, list) else None
        except (OSError, ValueError, TypeError):
            return None

    def write(self, items: list[dict[str, Any]]) -> None:
        payload = {
            "saved_epoch": time.time(),
            "saved_utc": utc_now_iso(),
            "items": items,
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except OSError as exc:
            logging.getLogger(__name__).warning("Could not write JSON cache %s: %s", self.path, exc)
