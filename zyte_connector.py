#!/usr/bin/env python3
"""
YM // Console — Upgrade #4: Zyte Scrapy Cloud Connector (stdlib drop-in).

Refactored as `ZyteConnector` composing `ym_common.HttpClient` and `ym_common.JsonTtlCache`.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any

from ym_common import HttpClient, JsonTtlCache, utc_now_iso

DEFAULT_ZYTE_STORAGE_BASE = "https://storage.scrapinghub.com/items"
DEFAULT_CACHE_TTL_SEC = 900
USER_AGENT = "ym-console-zyte-connector/1.0"


class ZyteConnector:
    """Fetches, normalizes, and caches #research catalyst records from Zyte Scrapy Cloud."""

    def __init__(
        self,
        *,
        storage_base_url: str = DEFAULT_ZYTE_STORAGE_BASE,
        cache_path: str | Path | None = None,
        ttl_sec: int = DEFAULT_CACHE_TTL_SEC,
        timeout: int = 12,
        client: HttpClient | None = None,
    ) -> None:
        self.storage_base_url = storage_base_url.rstrip("/")
        self.cache = JsonTtlCache(cache_path, ttl_sec=ttl_sec) if cache_path else None
        self.timeout = timeout
        self.client = client or HttpClient(
            user_agent=USER_AGENT, default_timeout=timeout, max_response_bytes=512 * 1024,
        )

    @staticmethod
    def normalize_item(raw: dict[str, Any]) -> dict[str, Any]:
        now_iso = utc_now_iso()
        return {
            "title": str(raw.get("title") or "Untitled catalyst").strip(),
            "category": str(raw.get("category") or "general").strip().lower(),
            "source_url": str(raw.get("source_url") or raw.get("url") or "").strip(),
            "published_utc": str(raw.get("published_utc") or raw.get("fetched_utc") or now_iso),
            "fetched_utc": str(raw.get("fetched_utc") or now_iso),
            "primary_evidence_flag": bool(raw.get("primary_evidence_flag", False)),
            "summary": str(raw.get("summary") or "").strip()[:500],
            "connector": "zyte_scrapy_cloud",
        }

    def _stale_fallback(self, max_items: int, error: str, empty_source: str) -> dict[str, Any]:
        stale = self.cache.read(allow_stale=True) if self.cache else None
        return {
            "ok": False,
            "source": "stale_cache" if stale is not None else empty_source,
            "items": (stale or [])[:max_items],
            "error": error,
        }

    def fetch(self, job_key: str | None = None, api_key: str | None = None, *, max_items: int = 50) -> dict[str, Any]:
        resolved_job = (job_key or os.environ.get("ZYTE_JOB_KEY", "")).strip()
        resolved_key = (api_key or os.environ.get("ZYTE_API_KEY", "")).strip()

        if self.cache:
            fresh = self.cache.read(allow_stale=False)
            if fresh is not None:
                return {"ok": True, "source": "cache", "items": fresh[:max_items], "error": None}

        if not resolved_job or not resolved_key:
            return self._stale_fallback(max_items, "ZYTE_JOB_KEY or ZYTE_API_KEY is not configured", "unconfigured")

        url = f"{self.storage_base_url}/{resolved_job}?format=json&count={max_items}"
        token = base64.b64encode(f"{resolved_key}:".encode("utf-8")).decode("ascii")
        res = self.client.get(
            url,
            headers={"Authorization": f"Basic {token}", "Accept": "application/json"},
            timeout=self.timeout,
        )
        if not res.ok:
            return self._stale_fallback(max_items, f"Zyte fetch error: {res.error}", "offline_fallback")

        try:
            raw_items = json.loads(res.text())
            if not isinstance(raw_items, list):
                raise ValueError("Expected JSON list from Zyte Storage API")
            normalized = [self.normalize_item(it) for it in raw_items if isinstance(it, dict)][:max_items]
        except ValueError as exc:
            return self._stale_fallback(max_items, f"Zyte parse error: {exc}", "offline_fallback")

        if self.cache:
            self.cache.write(normalized)
        return {"ok": True, "source": "zyte_live", "items": normalized, "error": None}


# Backward-compatible module facades
def normalize_zyte_item(raw: dict[str, Any]) -> dict[str, Any]:
    return ZyteConnector.normalize_item(raw)


def fetch_zyte_catalysts(
    job_key: str | None = None,
    api_key: str | None = None,
    *,
    storage_base_url: str = DEFAULT_ZYTE_STORAGE_BASE,
    cache_path: str | Path | None = None,
    ttl_sec: int = DEFAULT_CACHE_TTL_SEC,
    timeout: int = 12,
    max_items: int = 50,
) -> dict[str, Any]:
    connector = ZyteConnector(
        storage_base_url=storage_base_url,
        cache_path=cache_path,
        ttl_sec=ttl_sec,
        timeout=timeout,
    )
    return connector.fetch(job_key=job_key, api_key=api_key, max_items=max_items)
