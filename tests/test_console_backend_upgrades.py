"""Offline integration tests for the Zyte cache and the focus and fleet API."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.server import HTTPServer
import json
import os
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from test_helpers import ensure_repo_on_path

ensure_repo_on_path()

from auth_guard import AuthGuard
from console_store import TileStore
from external_connectors import ConnectorHub
from hub_ui import render_hub_html
from trading_paper import _cloud_stack_status, make_handler
from ym_common import HttpResult


class ConsoleBackendUpgradeTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.store = TileStore(Path(tmp) / "console.sqlite")

    def test_cloud_stack_reports_boolean_presence_from_names_only(self):
        for names, configured in (
            ([], set()),
            (["DOPPLER_PROJECT", "ZYTE_JOB_KEY"], set()),
            (["DOPPLER_PROJECT", "DOPPLER_CONFIG"], {"doppler"}),
            (["AZURE_BACKUP_SAS_URL", "HONEYBADGER_CHECKIN_URL", "DOPPLER_TOKEN", "ZYTE_API_KEY", "ZYTE_JOB_KEY"],
             {"azure_blob", "honeybadger", "doppler", "zyte"}),
        ):
            with self.subTest(names=names), patch("trading_paper.os.environ", new=iter(names)):
                # The mock supports iteration over names and has no value access.
                self.assertEqual(_cloud_stack_status(), {
                    key: key in configured for key in ("azure_blob", "honeybadger", "doppler", "zyte", "pageclip")
                })

    def test_default_tiles_without_navigation_have_only_the_edit_button(self):
        state = self.store.get_state()
        tiles = {tile["tile_id"]: tile for tile in state["tiles"]}
        for tile_id in ("stock-watchlist", "local-rtx3070", "laptop-node"):
            with self.subTest(tile_id=tile_id):
                self.assertFalse(tiles[tile_id]["target_page"])

        # The rendered hub ships the tile template to the browser. The footer gets
        # one edit button and a navigation hint only when there is a destination.
        html = render_hub_html({}, state).decode()
        footer = re.search(r'<div class="tile-foot mono">[\s\S]+?</article>', html).group()
        self.assertEqual(footer.count("data-edit-tile="), 1)
        self.assertEqual(footer.count("EDIT"), 1)
        hint = re.search(r"const navHint = ([^\n]+)", html).group(1)
        self.assertTrue(hint.startswith("t.target_page && "))
        self.assertNotIn("EDIT", hint)

    def test_rebrand_updates_legacy_defaults_and_preserves_custom_fields(self):
        self.store.initialize()
        with closing(sqlite3.connect(self.store.db_path)) as db, db:
            db.execute("DELETE FROM meta WHERE key = 'cloud_tiles_rebranded'")
            db.execute("UPDATE tiles SET title = ?, subtitle = ?, pinned = 1 WHERE tile_id = ?",
                       ("DO Droplet Server", "Custom location", "droplet-server"))
            db.execute("UPDATE tiles SET title = ?, subtitle = ? WHERE tile_id = ?",
                       ("Private SSH Tunnel", "Loopback Bridge 8817", "ssh-tunnel-net"))
        reopened = TileStore(self.store.db_path)
        reopened.initialize()
        tiles = {tile["tile_id"]: tile for tile in reopened.get_state()["tiles"]}
        server = tiles["droplet-server"]
        self.assertEqual(server["title"], "Azure VM Server")
        self.assertEqual(server["subtitle"], "Custom location")
        self.assertTrue(server["pinned"])
        network = tiles["ssh-tunnel-net"]
        self.assertEqual(network["title"], "Tailscale HTTPS")
        self.assertEqual(network["subtitle"], "Private Tailnet · Zero Public Ports")

    def test_zyte_without_credentials_never_requests_network(self):
        with patch.dict(os.environ, {"ZYTE_JOB_KEY": "123/1/1"}), \
             patch("ym_common.HttpClient.get") as get:
            os.environ.pop("ZYTE_API_KEY", None)
            hub = ConnectorHub(self.store)
            first = hub.refresh_source("zyte")
            self.assertEqual(hub.refresh_source("zyte"), first)
            get.assert_not_called()
        self.assertFalse(first["ok"])
        self.assertEqual(first["source"], "unconfigured")
        self.assertEqual(first["items"], [])
        self.assertEqual(hub.collect_live_snapshot()["zyte"]["source"], "unconfigured")

    def test_zyte_sqlite_ttl_and_stale_fallback(self):
        self.store.save_external_cache("github", {})
        self.store.save_external_cache("sports", {})
        hub = ConnectorHub(self.store, ttl_minutes=1)
        with patch.dict(os.environ, {"ZYTE_API_KEY": "test-key", "ZYTE_JOB_KEY": "123/1/1"}), \
             patch("external_connectors._http_get_json", side_effect=AssertionError("Unexpected network fetch")), \
             patch("ym_common.HttpClient.get") as get:
            get.return_value = HttpResult(True, 200, b'[{"title":"Earnings filing"}]', "")
            hub.refresh_stale()
            entry = hub.collect_live_snapshot()["zyte"]
            self.assertEqual(entry["source"], "zyte_live")
            self.assertEqual(entry["items"][0]["title"], "Earnings filing")
            fetched = datetime.fromisoformat(entry["_fetched_utc"])
            # A new hub uses the persisted cache until the TTL elapses.
            hub = ConnectorHub(self.store, ttl_minutes=1)
            hub.refresh_stale(now=fetched + timedelta(seconds=30))
            get.assert_called_once()
            with patch.object(hub.providers["sports"], "fetch", return_value={}):
                get.return_value = HttpResult(False, 503, b"", "", "Service unavailable")
                hub.refresh_stale(now=fetched + timedelta(seconds=60))
            self.assertEqual(get.call_count, 2)
        failed = hub.collect_live_snapshot()["zyte"]
        self.assertEqual(failed["source"], "stale_cache")
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["items"], entry["items"])

    def test_zyte_response_read_is_bounded(self):
        with patch.dict(os.environ, {"ZYTE_API_KEY": "test-key", "ZYTE_JOB_KEY": "123/1/1"}), \
             patch("urllib.request.urlopen") as open_url:
            response = open_url.return_value.__enter__.return_value
            response.status = 200
            response.read.side_effect = lambda size: b" " * size
            outcome = ConnectorHub(self.store).refresh_source("zyte")
        response.read.assert_called_once_with(512 * 1024 + 1)
        self.assertEqual(outcome["source"], "offline_fallback")
        self.assertEqual(outcome["items"], [])

    def test_heartbeat_keeps_v1_and_v2_writes_atomic(self):
        then = datetime.now(timezone.utc) - timedelta(seconds=75)
        self.store.upsert_device_heartbeat({"hostname": "Old Laptop", "cpu_pct": 8}, now=then)
        with self.assertRaisesRegex(ValueError, "battery_pct"):
            self.store.upsert_device_heartbeat({"hostname": "Old Laptop", "cpu_pct": 90, "battery_pct": []})
        state = self.store.get_state()
        legacy, = state["devices"]
        fleet, = state["fleet"]
        self.assertEqual(legacy["device_id"], fleet["device_id"])
        self.assertEqual((legacy["cpu_pct"], fleet["cpu_pct"]), (8, 8))
        self.assertEqual(len(legacy["history"]), 1)
        self.assertEqual(fleet["status"], "STALE")

    def test_focus_and_multi_device_heartbeat_use_auth_and_csrf(self):
        self.enterContext(patch.dict(os.environ, {"CONSOLE_AUTH_TOKEN": "focus-test"}))
        server = self.enterContext(HTTPServer(("127.0.0.1", 0), make_handler(self.store.db_path.with_name("paper.sqlite"))))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(server.shutdown)
        base_url = f"http://127.0.0.1:{server.server_port}"
        bearer = {"Authorization": "Bearer focus-test"}
        cookie = {"Cookie": AuthGuard.mint_session_cookie().split(";", 1)[0]}

        def call(path, payload=None, headers=None, *, method=None):
            req = Request(base_url + path, headers={"Content-Type": "application/json", **(headers or {})},
                          data=json.dumps(payload).encode() if payload is not None else None, method=method)
            try:
                response = urlopen(req, timeout=5)
            except HTTPError as exc:
                response = exc
            with response:
                return response.code, json.load(response)

        focus_path = "/console/focus"
        heartbeat_path = "/console/device/heartbeat"
        self.assertEqual(call(focus_path)[0], 401)
        # Auth and origin checks reject these requests before reading a body.
        self.assertEqual(call(focus_path, method="POST")[0], 401)
        self.assertEqual(call(heartbeat_path, method="POST")[0], 401)
        self.assertEqual(call(focus_path, headers={**cookie, "Origin": "null"}, method="POST")[0], 403)
        self.assertEqual(call(heartbeat_path, headers={**cookie, "Origin": "https://other.example"}, method="POST")[0], 403)
        self.assertEqual(call(focus_path, {"enabled": "false"}, bearer)[0], 400)
        self.assertFalse(call(focus_path, headers=bearer)[1]["focus"]["enabled"])

        phone = {"device_id": "phone", "battery_pct": 73, "charging": False}
        self.assertFalse(call(heartbeat_path, phone, bearer)[1]["focus"]["enabled"])
        status, response = call(focus_path, {"enabled": True, "updated_by": "phone"}, {**cookie, "Origin": base_url})
        self.assertEqual(status, 200)
        focus = response["focus"]
        self.assertTrue(focus["enabled"])
        self.assertEqual(focus["updated_by"], "phone")
        self.assertEqual(call(focus_path, headers=bearer), (200, {"ok": True, "focus": focus}))
        for device in ({"device_id": "laptop", "ram_used_gb": 4, "ram_total_gb": 8}, phone):
            status, ack = call(heartbeat_path, device, bearer)
            self.assertEqual(status, 200)
            self.assertEqual(ack["device"]["device_id"], device["device_id"])
            self.assertEqual(ack["focus"], focus)
        status, state = call("/console/state", headers=bearer)
        self.assertEqual(status, 200)
        self.assertEqual(state["focus"], focus)
        self.assertEqual(set(state["cloud_stack"]), {"azure_blob", "honeybadger", "doppler", "zyte", "pageclip"})
        self.assertTrue(all(type(flag) is bool for flag in state["cloud_stack"].values()))
        laptop, mobile = state["fleet"]
        self.assertEqual((laptop["device_id"], laptop["ram_pct"]), ("laptop", 50))
        self.assertEqual((mobile["device_id"], mobile["battery_pct"], mobile["charging"]), ("phone", 73, False))
