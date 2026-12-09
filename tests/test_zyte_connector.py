"""Unit tests for zyte_connector.py using shared MockHttpServer."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, call, patch

from test_helpers import MockHttpServer, ensure_repo_on_path

ensure_repo_on_path()
import zyte_connector as zc
from ym_common import HttpResult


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
        self.assertEqual(self.mock_http.requests[0]["path"], "/items/12345/1/1?format=json&count=50")

        res2 = zc.fetch_zyte_catalysts(
            job_key="12345/1/1", api_key="test_zyte_key",
            storage_base_url=self.base_url, cache_path=self.cache_file, ttl_sec=300,
        )
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["source"], "cache")
        self.assertEqual(len(self.mock_http.requests), 1)

    def test_live_fetch_survives_cache_write_failure(self) -> None:
        self.cache_file.touch()
        with self.assertLogs("ym_common", level="WARNING"):
            result = zc.fetch_zyte_catalysts(
                job_key="12345/1/1", api_key="test_zyte_key",
                storage_base_url=self.base_url, cache_path=self.cache_file / "cache.json",
            )
        self.assertTrue(result["ok"])
        self.assertEqual(result["source"], "zyte_live")
        self.assertEqual(len(result["items"]), 1)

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


class TestLatestZyteJob(unittest.TestCase):
    def setUp(self):
        self.client = Mock(spec=zc.HttpClient)
        self.base_url = "https://items.example.test"
        self.list_url = "https://app.zyte.com/api/jobs/list.json?project=888417&state=finished&count=1"
        self.connector = zc.ZyteConnector(storage_base_url=self.base_url, client=self.client)

    def test_latest_aliases_use_basic_auth_for_lookup_and_items(self):
        for selector, id_field in (("888417", "id"), ("888417/latest", "id"), ("888417/1/latest", "key")):
            with self.subTest(selector=selector, id_field=id_field):
                item_url = f"{self.base_url}/888417/1/2?format=json&count=5"
                self.client.reset_mock()
                self.client.get.side_effect = [
                    HttpResult(True, 200, json.dumps({"jobs": [{id_field: "888417/1/2"}]}).encode(), self.list_url),
                    HttpResult(True, 200, b'[{"title":"Catalyst"}]', item_url),
                ]
                with patch.dict("os.environ", {"ZYTE_JOB_KEY": selector, "ZYTE_API_KEY": "test-key"}, clear=True):
                    result = self.connector.fetch(max_items=5)
                self.assertEqual(result["source"], "zyte_live")
                self.assertEqual(result["items"][0]["title"], "Catalyst")
                auth = "Basic " + base64.b64encode(b"test-key:").decode("ascii")
                headers = {"Authorization": auth, "Accept": "application/json"}
                self.assertEqual(self.client.get.call_args_list, [
                    call(self.list_url, headers=headers, timeout=12),
                    call(item_url, headers=headers, timeout=12),
                ])

    def test_failed_lookup_keeps_stale_items_and_skips_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            connector = zc.ZyteConnector(client=self.client, cache_path=Path(tmp) / "zyte.json", ttl_sec=-1)
            cached = [{"title": "Saved catalyst"}]
            connector.cache.write(cached)
            for response in (
                HttpResult(False, 503, b"", self.list_url),
                HttpResult(True, 200, b'{"jobs":[]}', self.list_url),
                HttpResult(True, 200, b'invalid JSON', self.list_url),
                HttpResult(True, 200, b'{"jobs":[{"id":"123/1/2"}]}', self.list_url),
            ):
                with self.subTest(status=response.status, body=response.body):
                    self.client.reset_mock()
                    self.client.get.return_value = response
                    result = connector.fetch("888417/latest", "test-key")
                    self.assertFalse(result["ok"])
                    self.assertEqual(result["source"], "stale_cache")
                    self.assertEqual(result["items"], cached)
                    self.client.get.assert_called_once()


if __name__ == "__main__":
    unittest.main()
