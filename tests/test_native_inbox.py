import json
import os
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import HTTPServer
from unittest.mock import patch

import console_oracle
from console_store import TileStore
import trading_paper


class NativeInboxTests(TestCase):
    def test_storage_and_briefing(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
        store = TileStore(tmp_path / "console.sqlite")
        service = console_oracle.MorningBriefingService(store)
        now = datetime.now(timezone.utc)

        def triage(at=now):
            return service.get_briefing({}, store.briefing_snapshot(), now=at, read_only=True)["triage"]

        store.initialize()
        assert "Inbox clear" in triage()["handled_summary"]
        store.save_external_cache(service.CACHE_KEY, {"old": True})
        item = store.create_inbox_item(" private ", " title ")
        assert service.CACHE_KEY not in store.get_external_cache()
        store.initialize()
        assert store.list_inbox_items() == [item]
        assert item["body"] == "private" and item["title"] == "title"
        assert triage()["needs_call"][0]["action_id"] == "review_inbox"
        assert "private" not in json.dumps(triage())
        store.save_external_cache(service.CACHE_KEY, {"old": True})
        due = now + timedelta(hours=1)
        store.update_inbox_item_status(item["id"], "snoozed", due.isoformat())
        assert service.CACHE_KEY not in store.get_external_cache()
        assert not triage()["needs_call"]
        assert triage(due)["needs_call"]
        for status in ("read", "done", "archived"):
            row = store.update_inbox_item_status(item["id"], status)
            assert bool(row["resolved_at"]) == (status != "read")
            assert row["snoozed_until"] is None
            assert not triage(due)["needs_call"]
            assert store.get_inbox_jarvis_snapshot()["counts"][status] == 1
        assert not store.list_inbox_items()
        assert store.list_inbox_items(include_archived=True) == [row]
        assert store.list_inbox_items(status="archived") == [row]


    def request_inbox(self, tmp_path):
        self.enterContext(patch.dict(os.environ, {"CONSOLE_AUTH_TOKEN": "fixture"}))
        server = self.enterContext(HTTPServer(
            ("127.0.0.1", 0), trading_paper.make_handler(tmp_path / "paper.sqlite")
        ))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def call(method, path="", data=None, auth=True, expected=200, **headers):
            if auth:
                headers["Authorization"] = "Bearer fixture"
            conn = HTTPConnection(*server.server_address, timeout=5)
            try:
                url = path if path.startswith("/api/") else "/api/inbox" + path
                conn.request(method, url, json.dumps(data) if data else None, headers)
                response = conn.getresponse()
                assert response.status == expected
                return json.load(response)
            finally:
                conn.close()

        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return call


    @patch.dict(os.environ, {"GEMINI_API_KEY": ""})
    def test_custom_db_forced_jarvis_includes_older_new_items(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        call = self.request_inbox(root)
        url = "/api/briefing/jarvis?force=1"
        assert call("GET", url)["inbox"] is None
        note = call("POST", data={"body": "Test 1"}, expected=201)["item"]
        expected = {"id": note["id"], "body": "Test 1"}
        assert (root / "console.sqlite").is_file()
        for count in (1, 2):
            if count == 2:
                call("POST", data={"body": "Later"}, expected=201)
            result = call("GET", url)
            assert expected in result["inbox"]["items"]
            assert len(result["inbox"]["items"]) == count
            assert "Inbox clear" not in result["triage"]["handled_summary"]
            inbox = next(i for i in result["triage"]["needs_call"] if i["action_id"] == "review_inbox")
            assert inbox["items"] == result["inbox"]["items"]
        assert "Test 1" not in json.dumps(TileStore(root / "console.sqlite").get_external_cache())

    def test_routes(self):
        call = self.request_inbox(Path(self.enterContext(TemporaryDirectory())))
        for method, path in (("GET", ""), ("POST", ""), ("PATCH", "/1")):
            call(method, path, auth=False, expected=401)
        call("PATCH", "/1", {"status": "done"}, expected=403, Origin="https://other.invalid")
        for body in ("  ", None, 1):
            call("POST", data={"body": body}, expected=400)
        note = call("POST", data={"body": " Quick note ", "source": "iphone_shortcut"}, expected=201)["item"]
        assert note["body"] == "Quick note" and note["source"] == "iphone_shortcut"
        assert call("GET")["counts"]["new"] == 1
        path = "/" + str(note["id"])
        for data in ({"status": "bad"}, {"status": "snoozed", "snooze_minutes": 0},
                     {"status": "snoozed", "snoozed_until": "tomorrow"}):
            call("PATCH", path, data, expected=400)
        until = call("PATCH", path, {"status": "snoozed"})["item"]["snoozed_until"]
        assert 3590 < (datetime.fromisoformat(until) - datetime.now(timezone.utc)).total_seconds() <= 3600
        custom = call("PATCH", path, {"status": "snoozed", "snooze_minutes": 15})["item"]
        assert 890 < (datetime.fromisoformat(custom["snoozed_until"]) - datetime.now(timezone.utc)).total_seconds() <= 900
        expired = call("PATCH", path, {"status": "snoozed", "snoozed_until": "2020-01-01T01:00:00+01:00"})
        assert expired["item"]["snoozed_until"] == "2020-01-01T00:00:00.000000+00:00"
        call("PATCH", path, {"status": "archived"})
        assert call("GET")["items"] == []
        assert call("GET", "?include_archived=1")["items"] == call("GET", "?status=archived")["items"]
        call("PATCH", "/999", {"status": "done"}, expected=404)
        assert call("POST", data={"body": "minimal"}, expected=201)["item"]["source"] == "console"
