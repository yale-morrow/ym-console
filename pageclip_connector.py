"""Read-only Pageclip inbox feed for the Console Scratchpad."""

import base64
from datetime import datetime, timezone
from http.client import HTTPException
import json
import os
from urllib.parse import quote

from ym_common import HttpClient, JsonTtlCache


DEFAULT_TTL_SEC = 300


def _field(payload, *names):
    for name in names:
        value = payload.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _normalize(row):
    if not isinstance(row, dict):
        return None
    payload = row.get("payload", row)
    if not isinstance(payload, dict):
        return None
    note = _field(payload, "note", "message", "text", "title")
    if not note:
        return None
    stamp = _field(row, "createdAt", "created_utc")
    try:
        dt = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        stamp = dt.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except (ValueError, OverflowError):
        stamp = ""
    return {"note": note, "tag": _field(payload, "tag"), "source": _field(payload, "source"),
            "created_utc": stamp, "connector": "pageclip"}


class PageclipConnector:
    def __init__(self, *, cache_path=None, ttl_sec=DEFAULT_TTL_SEC, timeout=4, client=None):
        self.cache = JsonTtlCache(cache_path, ttl_sec=ttl_sec) if cache_path else None
        self.client = client or HttpClient(default_timeout=timeout, max_response_bytes=512 * 1024)

    def fetch(self):
        def snapshot(items, source, error=None):
            return {"ok": error is None, "source": source, "count": len(items),
                    "items": items[:5], "error": error}

        def fallback(source, error):
            saved = self.cache.read(allow_stale=True) if self.cache else None
            return snapshot(saved or [], "stale_cache" if saved is not None else source, error)

        fresh = self.cache.read() if self.cache else None
        if fresh is not None:
            return snapshot(fresh, "cache")
        key = os.environ.get("PAGECLIP_API_KEY", "").strip()
        if not key:
            return fallback("unconfigured", "Pageclip is not configured")
        form = os.environ.get("PAGECLIP_FORM_NAME", "").strip() or "inbox"
        url = "https://api.pageclip.co/data/" + quote(form, safe="")
        token = base64.b64encode((key + ":").encode()).decode("ascii")
        try:
            response = self.client.get(url, headers={"Authorization": "Basic " + token,
                                                     "Accept": "application/json"})
            if not response.ok:
                return fallback("offline_fallback", "Pageclip is unavailable")
            rows = json.loads(response.body)
            if isinstance(rows, dict):
                rows = rows.get("data")
            if not isinstance(rows, list):
                raise ValueError
            items = [item for row in rows if (item := _normalize(row)) is not None]
        except (ValueError, OSError, HTTPException, RecursionError):
            return fallback("offline_fallback", "Could not read Pageclip inbox")
        items.sort(key=lambda item: item["created_utc"], reverse=True)
        if self.cache:
            self.cache.write(items)
        return snapshot(items, "pageclip_live")
