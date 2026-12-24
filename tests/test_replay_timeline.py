"""Unit and HTTP integration tests for replay_timeline.py and GET /api/replay."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from http.server import HTTPServer
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from test_helpers import ensure_repo_on_path

ensure_repo_on_path()

import console_store
import focus_and_fleet_sync as ffs
import hub_ui
import replay_timeline
import trading_paper


class TestReplayTimeline(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = self.enterContext(TemporaryDirectory())
        self.root = Path(self.tmp)
        self.console_db = self.root / "console.sqlite"
        self.paper_db = self.root / "paper.sqlite"
        self.store = console_store.TileStore(self.console_db)
        self.store.initialize()

    def test_empty_sources_are_omitted_and_never_crash(self) -> None:
        missing_console = self.root / "does-not-exist-console.sqlite"
        missing_paper = self.root / "does-not-exist-paper.sqlite"
        payload = replay_timeline.build_replay(
            missing_console,
            missing_paper,
            days=1,
            end_date="2026-12-23",
            tz_offset_min=-480,
            now=datetime(2026, 12, 23, 20, 0, tzinfo=timezone.utc),
        )
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["lanes"], [])
        self.assertEqual(payload["events"], [])
        self.assertEqual(payload["summary"]["highlights"], [])
        self.assertIsNone(payload["latest_active_date"])
        self.assertFalse(missing_console.exists())
        self.assertFalse(missing_paper.exists())

    def test_invalid_parameters_raise_value_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "days"):
            replay_timeline.build_replay(self.console_db, days=5)
        with self.assertRaisesRegex(ValueError, "date"):
            replay_timeline.build_replay(self.console_db, end_date="not-a-date")
        with self.assertRaisesRegex(ValueError, "tz_offset_min"):
            replay_timeline.build_replay(self.console_db, tz_offset_min="pst")

    def test_cross_domain_events_segments_and_zero_recovery(self) -> None:
        now = datetime(2026, 12, 24, 1, 0, tzinfo=timezone.utc)  # Dec 23 17:00 PST
        with closing(sqlite3.connect(self.console_db)) as db, db:
            # Focus session spanning before start of PST day into the morning + afternoon toggle
            ffs.FleetSyncStore(db).set_focus(
                True, scope="deep", updated_by="laptop", recorded_utc="2026-12-23T07:30:00+00:00"
            )
            ffs.FleetSyncStore(db).set_focus(
                False, scope="deep", updated_by="laptop", recorded_utc="2026-12-23T10:00:00+00:00"
            )
            ffs.FleetSyncStore(db).set_focus(
                True, scope="all", updated_by="phone", recorded_utc="2026-12-23T22:00:00+00:00"
            )
            # Fit logs: 0% recovery (edge case for falsy check) + workout on Dec 23 PST + older import anchored to Dec 21
            db.execute(
                """INSERT INTO fit_logs
                   (log_date, entry_kind, category, activity, duration_min, calories, recovery_pct, hrv_ms, wake_onset, created_utc)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                ("2026-12-23", "recovery", "recovery", "Morning Recovery", 0, 0, 0, 38.5, "07:15", "2026-12-23T15:15:00+00:00"),
            )
            db.execute(
                """INSERT INTO fit_logs
                   (log_date, entry_kind, category, activity, duration_min, calories, created_utc)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                ("2026-12-23", "workout", "strength", "Upper body", 45, 410, "2026-12-23T20:00:00+00:00"),
            )
            db.execute(
                """INSERT INTO fit_logs
                   (log_date, entry_kind, category, activity, duration_min, calories, sleep_hours, created_utc)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                ("2026-12-21", "sleep", "sleep", "Imported Sleep", 0, 0, 7.6, "2026-12-23T18:00:00+00:00"),
            )
            # Fleet telemetry with spike + normal point
            db.executemany(
                """INSERT INTO device_history_v1 (device_id, recorded_utc, cpu_pct, ram_used_gb, gpu_util_pct, gpu_temp_c)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                [
                    ("ym-sanctum", "2026-12-23T18:00:00+00:00", 22.0, 6.5, None, 52.0),
                    ("ym-sanctum", "2026-12-23T21:00:00+00:00", 92.4, 10.2, None, 84.0),
                ],
            )
            # Inbox item captured & resolved on Dec 23 PST
            db.execute(
                """INSERT INTO inbox_items (title, body, source, status, created_at, updated_at, resolved_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                ("Rotate keys", "Double-check token rotation checklist", "iphone", "done",
                 "2026-12-23T19:00:00+00:00", "2026-12-23T23:00:00+00:00", "2026-12-23T23:00:00+00:00"),
            )

        with closing(trading_paper.connect(self.paper_db)) as pdb, pdb:
            pdb.execute(
                "INSERT INTO runs (id, source, recorded, status, data_day, payload) VALUES (?, ?, ?, ?, ?, ?)",
                ("forward-iex/2026-12-23", "forward-iex", "2026-12-23T22:20:00+00:00", "success", "2026-12-23",
                 json.dumps({"fills": [["2026-12-23", "strategy", "buy", "1", 60000, 18]], "skips": []})),
            )
            pdb.execute(
                "INSERT INTO forward_intents (session, portfolio, created_utc, open_utc, target_long) VALUES (?, ?, ?, ?, ?)",
                ("2026-12-24", "strategy", "2026-12-23T22:21:00+00:00", "2026-12-24T14:30:00+00:00", 1),
            )

        payload = replay_timeline.build_replay(
            self.console_db,
            self.paper_db,
            days=1,
            end_date="2026-12-23",
            tz_offset_min=-480,
            jobs={"backup_utc": "2026-12-23T12:00:00+00:00", "offload": "Completed", "offload_utc": "2026-12-23T16:30:00+00:00"},
            now=now,
        )
        lane_ids = [lane["id"] for lane in payload["lanes"]]
        self.assertEqual(lane_ids, ["focus", "fleet", "fit", "inbox", "trading"])

        # Focus segments: clipped midnight->02:00 PST (2h) + 14:00->17:00 PST (3h) = 5h
        self.assertEqual(len(payload["focus_segments"]), 2)
        self.assertEqual(payload["focus_segments"][0]["start_ts"], "2026-12-23T08:00:00+00:00")
        self.assertEqual(payload["focus_segments"][0]["end_ts"], "2026-12-23T10:00:00+00:00")
        self.assertTrue(payload["focus_segments"][1]["active"])

        # Zero recovery must render Recovery highlight, not fall through to generic Fit log
        rec_cards = [h for h in payload["summary"]["highlights"] if h["label"] == "Recovery"]
        self.assertEqual(len(rec_cards), 1)
        self.assertEqual(rec_cards[0]["value"], "0%")

        # Imported Dec 21 sleep row must NOT bleed into Dec 23 window
        fit_labels = [e["label"] for e in payload["events"] if e["lane"] == "fit"]
        self.assertEqual(sorted(fit_labels), ["Morning Recovery", "Upper body · 45m"])

        # Fleet spike emitted with thermal severity
        spikes = [e for e in payload["events"] if e["lane"] == "fleet" and e["kind"] == "thermal"]
        self.assertEqual(len(spikes), 1)
        self.assertEqual(spikes[0]["severity"], "warn")

        # 30-day activity strip tracks Dec 21 and Dec 23
        by_day = {d["date"]: d["count"] for d in payload["activity_days"]}
        self.assertGreater(by_day["2026-12-21"], 0)
        self.assertGreater(by_day["2026-12-23"], 0)
        self.assertEqual(payload["latest_active_date"], "2026-12-23")

    def test_http_replay_endpoint_auth_and_hub_markup(self) -> None:
        self.enterContext(patch.dict(os.environ, {"CONSOLE_AUTH_TOKEN": "replay-secret"}))
        self.store.create_inbox_item("Check Day Replay timeline", source="console")
        server = self.enterContext(HTTPServer(("127.0.0.1", 0), trading_paper.make_handler(self.paper_db)))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"

        def get(path: str, headers: dict[str, str] | None = None):
            req = Request(base + path, headers=headers or {})
            try:
                resp = urlopen(req, timeout=5)
            except HTTPError as exc:
                resp = exc
            with resp:
                return resp.code, resp.read()

        # Unauthenticated requests rejected
        code, _ = get("/api/replay")
        self.assertEqual(code, 401)

        bearer = {"Authorization": "Bearer replay-secret"}
        bad_code, bad_body = get("/api/replay?days=9", bearer)
        self.assertEqual(bad_code, 400)
        self.assertFalse(json.loads(bad_body)["ok"])

        bad_date, _ = get("/api/replay?date=2026-99-99", bearer)
        self.assertEqual(bad_date, 400)

        today = datetime.now(timezone.utc).date().isoformat()
        ok_code, ok_body = get(f"/api/replay?days=1&date={today}&tz_offset_min=0", bearer)
        self.assertEqual(ok_code, 200)
        data = json.loads(ok_body)
        self.assertTrue(data["ok"])
        self.assertEqual([l["id"] for l in data["lanes"]], ["inbox"])
        self.assertEqual(data["event_count"], 1)

        html = hub_ui.render_hub_html({}, self.store.get_state()).decode("utf-8")
        self.assertIn('id="view-replay"', html)
        self.assertIn('data-tab="replay"', html)
        self.assertIn('id="replay-svg"', html)


if __name__ == "__main__":
    unittest.main()
