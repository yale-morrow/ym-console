"""Unit tests for zyte_connector.py using shared MockHttpServer."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import tempfile
import unittest

from test_helpers import MockHttpServer, ensure_repo_on_path

ensure_repo_on_path()
import zyte_connector as zc


class TestZyteConnector(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cache_file = Path(self._tmp.name) / "zyte_cache.json"
        self.fail_requests = False
        self.mock_http = MockHttpServer(responder=self._respond)
        self.base_url = f"{self.mock_http.start()}/items"

    def _respond(self, method: str, path: str, headers: dict[str, str], body: bytes):
        if self.fail_requests:
            return (503, {}, b"")
        payload = [
            {
                "title": "13F-HR — Renaissance Technologies LLC",
                "category": "sec_edgar_13f",
                "source_url": "https://www.sec.gov/Archives/edgar/data/1037389/example",
                "primary_evidence_flag": True,
                "summary": "Quarterly institutional holdings update.",
            }
        ]
        return (200, {"Content-Type": "application/json"}, json.dumps(payload).encode("utf-8"))

    def tearDown(self) -> None:
        self.mock_http.stop()
        self._tmp.cleanup()

    def test_live_fetch_basic_auth_and_ttl_cache_hit(self) -> None:
        res1 = zc.fetch_zyte_catalysts(
            job_key="12345/1/1", api_key="test_zyte_key",
            storage_base_url=self.base_url, cache_path=self.cache_file, ttl_sec=300,
        )
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["source"], "zyte_live")
        expected_auth = "Basic " + base64.b64encode(b"test_zyte_key:").decode("ascii")
        self.assertEqual(self.mock_http.requests[0]["headers"].get("authorization"), expected_auth)

        res2 = zc.fetch_zyte_catalysts(
            job_key="12345/1/1", api_key="test_zyte_key",
            storage_base_url=self.base_url, cache_path=self.cache_file, ttl_sec=300,
        )
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["source"], "cache")
        self.assertEqual(len(self.mock_http.requests), 1)

    def test_offline_fallback_returns_stale_cache(self) -> None:
        zc.fetch_zyte_catalysts(
            job_key="12345/1/1", api_key="test_zyte_key",
            storage_base_url=self.base_url, cache_path=self.cache_file, ttl_sec=300,
        )
        self.fail_requests = True
        res = zc.fetch_zyte_catalysts(
            job_key="12345/1/1", api_key="test_zyte_key",
            storage_base_url=self.base_url, cache_path=self.cache_file, ttl_sec=-1,
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["source"], "stale_cache")
        self.assertEqual(len(res["items"]), 1)


if __name__ == "__main__":
    unittest.main()
