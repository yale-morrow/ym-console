"""Tests for device_agent, console_store device fleet persistence, /console/device/heartbeat, and ConsoleOracle."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.server import HTTPServer
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import console_oracle
import console_store
import device_agent
import ops_report
import trading_paper as paper


class DeviceTelemetryTests(unittest.TestCase):
    def test_store_device_heartbeat_status_and_bounded_history(self):
        with TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "console.sqlite"
            store = console_store.TileStore(db_path)
            t0 = datetime(2026, 12, 6, 20, 0, tzinfo=timezone.utc)

            # Verify default tiles include PC Workstation and Laptop device tiles
            tiles = {t["tile_id"]: t for t in store.list_tiles("device")}
            self.assertIn("local-rtx3070", tiles)
            self.assertIn("laptop-node", tiles)
            self.assertEqual(tiles["local-rtx3070"]["config"]["hydrate"], "device")
            self.assertEqual(tiles["laptop-node"]["config"]["device_id"], "laptop")

            # Insert heartbeats spanning > 190 intervals; history must cap at DEVICE_HISTORY_MAX_ROWS
            for i in range(195):
                ts = t0 + timedelta(minutes=i * 2)
                store.upsert_device_heartbeat(
                    {
                        "device_id": "pc-workstation",
                        "hostname": "DESKTOP-EEOQ03L",
                        "role": "PC Workstation",
                        "os_name": "Windows 10",
                        "tailscale_ip": "100.74.217.88",
                        "cpu_pct": 12.5 + (i % 10),
                        "ram_used_gb": 8.2,
                        "ram_total_gb": 15.9,
                        "gpu_name": "NVIDIA GeForce RTX 3070",
                        "gpu_util_pct": 45.0,
                        "gpu_temp_c": 56.0,
                        "gpu_vram_used_mb": 4096,
                        "gpu_vram_total_mb": 8192,
                        "disk_free_gb": 190.2,
                        "disk_total_gb": 465.2,
                        "uptime_hours": 10.5,
                        "top_processes": [{"name": "ollama.exe", "pid": 42, "mem_mb": 3400.0, "tag": "LLM"}],
                        "dev_ports": [{"port": 11434, "process": "ollama.exe", "label": "Ollama"}],
                    },
                    now=ts,
                )

            last_ts = t0 + timedelta(minutes=194 * 2)
            live_devs = store.list_devices(now=last_ts + timedelta(seconds=30), history_limit=200)
            self.assertEqual(len(live_devs), 1)
            pc = live_devs[0]
            self.assertTrue(pc["online"])
            self.assertEqual(pc["status"], "online")
            self.assertEqual(pc["last_seen_label"], "Just now")
            self.assertEqual(len(pc["history"]), console_store.DEVICE_HISTORY_MAX_ROWS)
            self.assertEqual(pc["dev_ports"][0]["port"], 11434)

            # Sleeping/offline after > 90s -> calm offline status, zero errors
            stale_devs = store.list_devices(now=last_ts + timedelta(minutes=25))
            self.assertFalse(stale_devs[0]["online"])
            self.assertEqual(stale_devs[0]["status"], "offline")
            self.assertEqual(stale_devs[0]["last_seen_label"], "25m ago")

    def test_existing_db_migration_upgrades_device_tiles_idempotently(self):
        with TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "console.sqlite"
            # Simulate an older pre-device-fleet DB where defaults_seeded=1 already exists
            with closing(sqlite3.connect(db_path)) as db, db:
                db.executescript("""
                    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                    CREATE TABLE pages (page_id TEXT PRIMARY KEY, title TEXT NOT NULL, nav_label TEXT NOT NULL, shortcut_key TEXT NOT NULL DEFAULT '', template_kind TEXT NOT NULL DEFAULT 'app_slot', sort_order INTEGER NOT NULL DEFAULT 100, is_enabled INTEGER NOT NULL DEFAULT 1);
                    CREATE TABLE tiles (tile_id TEXT PRIMARY KEY, title TEXT NOT NULL, subtitle TEXT NOT NULL DEFAULT '', category TEXT NOT NULL DEFAULT 'app', kind TEXT NOT NULL DEFAULT 'internal_page', target_page TEXT NOT NULL DEFAULT '', storage_label TEXT NOT NULL DEFAULT 'Local', schedule_label TEXT NOT NULL DEFAULT 'On Demand', status TEXT NOT NULL DEFAULT 'standby', metric_label TEXT NOT NULL DEFAULT '', metric_value TEXT NOT NULL DEFAULT '', detail_text TEXT NOT NULL DEFAULT '', pinned INTEGER NOT NULL DEFAULT 0, sort_order INTEGER NOT NULL DEFAULT 100, config_json TEXT NOT NULL DEFAULT '{}', updated_utc TEXT NOT NULL);
                    INSERT INTO meta VALUES ('defaults_seeded', '1');
                    INSERT INTO tiles VALUES ('local-rtx3070', 'RTX 3070 Desktop', 'Old', 'device', 'metric', '', 'Windows 11', 'On Demand', 'standby', 'Role', 'LOCAL GPU', '', 0, 90, '{}', '2026-12-01T00:00:00+00:00');
                """)
            store = console_store.TileStore(db_path)
            state = store.get_state()
            tiles = {t["tile_id"]: t for t in state["tiles"]}
            self.assertEqual(tiles["local-rtx3070"]["title"], "PC Workstation")
            self.assertEqual(tiles["local-rtx3070"]["config"]["hydrate"], "device")
            self.assertIn("laptop-node", tiles)
            self.assertEqual(tiles["laptop-node"]["config"]["device_id"], "laptop")

    def test_heartbeat_http_auth_console_oracle_and_zero_false_alarms(self):
        with TemporaryDirectory(ignore_cleanup_errors=True) as tmp, \
             mock.patch.dict(os.environ, {"CONSOLE_AUTH_TOKEN": "device-secret-token"}):
            paper_db = Path(tmp) / "paper.sqlite"
            paper.run(paper_db, "fixture")
            server = HTTPServer(("127.0.0.1", 0), paper.make_handler(paper_db))
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                payload = {
                    "device_id": "pc-workstation",
                    "hostname": "DESKTOP-EEOQ03L",
                    "role": "PC Workstation",
                    "os_name": "Windows 10",
                    "tailscale_ip": "100.74.217.88",
                    "cpu_pct": 18.4,
                    "ram_used_gb": 9.8,
                    "ram_total_gb": 15.9,
                    "gpu_name": "NVIDIA GeForce RTX 3070",
                    "gpu_util_pct": 64.0,
                    "gpu_temp_c": 61.0,
                    "gpu_vram_used_mb": 5120,
                    "gpu_vram_total_mb": 8192,
                    "disk_free_gb": 190.0,
                    "disk_total_gb": 465.0,
                    "uptime_hours": 14.2,
                    "top_processes": [{"name": "ollama.exe", "pid": 900, "mem_mb": 4200.0, "tag": "LLM"}],
                    "dev_ports": [{"port": 11434, "process": "ollama.exe", "label": "Ollama"}],
                }

                # 1. Unauthenticated POST /console/device/heartbeat -> 401
                unauth = Request(
                    f"http://127.0.0.1:{port}/console/device/heartbeat",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(unauth, timeout=5)
                self.assertEqual(ctx.exception.code, 401)
                ctx.exception.close()

                # 2. Authenticated POST via Bearer token -> 200
                authed = Request(
                    f"http://127.0.0.1:{port}/console/device/heartbeat",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": "Bearer device-secret-token",
                    },
                    method="POST",
                )
                with urlopen(authed, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    body = json.load(resp)
                    self.assertTrue(body["ok"])
                    self.assertEqual(body["device"]["device_id"], "pc-workstation")

                # 3. Verify /console/state and /hub include live device telemetry
                with urlopen(
                    Request(f"http://127.0.0.1:{port}/console/state", headers={"Authorization": "Bearer device-secret-token"}),
                    timeout=5,
                ) as resp:
                    state = json.load(resp)
                self.assertEqual(len(state["devices"]), 1)
                self.assertEqual(state["devices"][0]["gpu_name"], "NVIDIA GeForce RTX 3070")

                with urlopen(
                    Request(f"http://127.0.0.1:{port}/hub", headers={"Authorization": "Bearer device-secret-token"}),
                    timeout=5,
                ) as resp:
                    hub_html = resp.read().decode("utf-8")
                self.assertIn("Device Fleet", hub_html)
                self.assertIn("t4-fleet", hub_html)
                self.assertIn("NVIDIA GeForce RTX 3070", hub_html)
                self.assertIn("this.state = consoleState", hub_html)

                # 4. Ask AI deterministic + Gemini payload answers PC GPU/RAM question
                with mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("GEMINI_API_KEY", None)
                    ans = console_oracle.ConsoleOracle.analyze(
                        scope="ops",
                        question="Is my PC on right now, and what's using GPU/RAM?",
                        report={"status": "OK", "alerts": []},
                        console_state=state,
                    )
                self.assertIn("ONLINE", ans["headline"])
                self.assertTrue(any("RTX 3070" in b and "ollama.exe" in b for b in ans["bullets"]))

                # 5. Offline devices must NOT create ops_report alerts
                state_offline = dict(state)
                state_offline["devices"] = [{**state["devices"][0], "online": False, "status": "offline", "last_seen_label": "4h ago"}]
                ans_off = console_oracle.ConsoleOracle.analyze(
                    scope="home",
                    question="Is my PC on right now?",
                    report={"status": "OK", "alerts": []},
                    console_state=state_offline,
                )
                self.assertIn("OFFLINE", ans_off["headline"])
                rep = ops_report.collect_report(paper_db)
                self.assertFalse(any(a.get("component") == "device" for a in rep["alerts"]))
            finally:
                server.shutdown()
                server.server_close()
                t.join(timeout=2)

    def test_gpu_parser_ignores_nonfinite_metrics(self):
        gpu = device_agent.parse_nvidia_smi_csv("GPU, nan, -inf, inf, 8192")
        self.assertIsNone(gpu["gpu_util_pct"])
        self.assertIsNone(gpu["gpu_temp_c"])
        self.assertIsNone(gpu["gpu_vram_used_mb"])
        self.assertEqual(gpu["gpu_vram_total_mb"], 8192)

    def test_device_agent_parsers_config_and_fallback_post(self):
        gpu = device_agent.parse_nvidia_smi_csv("NVIDIA GeForce RTX 3070, 32, 54, 3200, 8192\n")
        self.assertEqual(gpu["gpu_name"], "NVIDIA GeForce RTX 3070")
        self.assertEqual(gpu["gpu_util_pct"], 32.0)
        self.assertEqual(gpu["gpu_temp_c"], 54.0)
        self.assertEqual(gpu["gpu_vram_used_mb"], 3200)
        self.assertEqual(gpu["gpu_vram_total_mb"], 8192)

        task_csv = (
            '"svchost.exe","100","Services","0","250,000 K"\n'
            '"ollama.exe","2040","Console","1","2,048,000 K"\n'
            '"Antigravity.exe","3012","Console","1","512,000 K"\n'
        )
        procs, pids = device_agent.parse_tasklist_csv(task_csv, limit=5)
        self.assertEqual(procs[0]["name"], "ollama.exe")
        self.assertEqual(procs[0]["tag"], "LLM")
        self.assertFalse(any("svchost" in p["name"].lower() for p in procs))

        netstat_out = (
            "  TCP    127.0.0.1:8817         0.0.0.0:0              LISTENING       3012\n"
            "  TCP    0.0.0.0:11434          0.0.0.0:0              LISTENING       2040\n"
            "  TCP    0.0.0.0:59123          0.0.0.0:0              LISTENING       100\n"
        )
        ports = device_agent.parse_netstat_ports(netstat_out, pid_names=pids)
        self.assertEqual([p["port"] for p in ports], [8817, 11434])

        with TemporaryDirectory() as tmp:
            env_p = Path(tmp) / "device_agent.env"
            env_p.write_text(
                "CONSOLE_AUTH_TOKEN='tok-123'\nYM_DEVICE_ROLE=Laptop\nYM_HEARTBEAT_INTERVAL=45\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("CONSOLE_AUTH_TOKEN", None)
                cfg = device_agent.load_agent_config(env_p)
            self.assertEqual(cfg["token"], "tok-123")
            self.assertEqual(cfg["device_id"], "laptop")
            self.assertEqual(cfg["interval_seconds"], 45)

        seen_urls = []

        class _OkResp:
            def __init__(self, body):
                self._b = body.encode("utf-8")
            def read(self):
                return self._b
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        def fake_open(req, timeout=6.0):
            seen_urls.append((req.full_url, req.headers.get("Authorization")))
            if len(seen_urls) == 1:
                raise OSError("MagicDNS unreachable")
            return _OkResp('{"ok": true}')

        res = device_agent.post_heartbeat(
            {"device_id": "pc-workstation"},
            urls=["https://first.invalid/hb", "http://198.51.100.10:8817/console/device/heartbeat"],
            token="tok-123",
            opener=fake_open,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(len(seen_urls), 2)
        self.assertEqual(seen_urls[1][1], "Bearer tok-123")


if __name__ == "__main__":
    unittest.main()
