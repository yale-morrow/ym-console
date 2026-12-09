import base64
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_helpers import ensure_repo_on_path

ensure_repo_on_path()
from pageclip_connector import PageclipConnector
from trading_paper import _cloud_stack_status
from ym_common import HttpClient, HttpResult


class PageclipTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"PAGECLIP_API_KEY": "fixture"}, clear=True))
        self.client = Mock(spec=HttpClient)
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "cache.json"

    def test_live_shapes_order_count_and_auth(self):
        rows = [{"payload": {field: str(i), "tag": "ideas", "source": "phone"},
                 "createdAt": f"2026-12-0{i+1}T12:00:00Z"}
                for i, field in enumerate(("note", "message", "text", "title", "message", "note"))]
        for envelope in (rows, {"data": rows}):
            self.client.get.return_value = HttpResult(True, 200, json.dumps(envelope).encode(), "")
            feed = PageclipConnector(client=self.client).fetch()
            self.assertEqual(feed["source"], "pageclip_live")
            self.assertEqual(feed["count"], 6)
            self.assertEqual([item["note"] for item in feed["items"]], list("54321"))
            self.assertEqual(feed["items"][0], {"note": "5", "source": "phone", "tag": "ideas",
                             "created_utc": "2026-12-06T12:00:00.000000+00:00", "connector": "pageclip"})
            self.client.get.assert_called_with("https://api.pageclip.co/data/inbox", headers={
                "Accept": "application/json", "Authorization": "Basic " + base64.b64encode(b"fixture:").decode()})

    def test_cache_and_offline_fallback(self):
        def connector(ttl):
            return PageclipConnector(client=self.client, cache_path=self.path, ttl_sec=ttl)
        self.client.get.return_value = HttpResult(True, 200, b'[{"text":"saved"}]', "")
        live = connector(300).fetch()
        self.assertEqual(connector(300).fetch()["source"], "cache")
        self.client.get.assert_called_once()
        self.client.get.return_value = HttpResult(False, 503, b"", "", "fixture")
        stale = connector(-1).fetch()
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["source"], "stale_cache")
        self.assertEqual(stale["items"], live["items"])
        offline = PageclipConnector(client=self.client).fetch()
        self.assertEqual(offline["source"], "offline_fallback")
        self.assertNotIn("fixture", json.dumps(offline))

    def test_live_fetch_survives_cache_write_failure(self):
        self.path.touch()
        self.client.get.return_value = HttpResult(True, 200, b'[{"text":"live"}]', "")
        connector = PageclipConnector(client=self.client, cache_path=self.path / "cache.json")
        with self.assertLogs("ym_common", level="WARNING"):
            feed = connector.fetch()
        self.assertTrue(feed["ok"])
        self.assertEqual(feed["source"], "pageclip_live")
        self.assertEqual(feed["items"][0]["note"], "live")

    def test_unconfigured_and_ops_flag(self):
        self.assertIs(_cloud_stack_status()["pageclip"], True)
        self.assertNotIn("fixture", json.dumps(_cloud_stack_status()))
        os.environ["PAGECLIP_API_KEY"] = ""
        os.environ["PAGECLIP_FORM_NAME"] = "custom"
        self.assertIs(_cloud_stack_status()["pageclip"], False)
        feed = PageclipConnector(client=self.client).fetch()
        self.assertEqual((feed["source"], feed["count"], feed["items"]), ("unconfigured", 0, []))
        self.client.get.assert_not_called()
