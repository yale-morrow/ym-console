"""Unit tests for focus_and_fleet_sync.py."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import sys
import time
import unittest

from test_helpers import ensure_repo_on_path

ensure_repo_on_path()

import focus_and_fleet_sync as ffs


class TestFocusAndFleetSync(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        ffs.init_fleet_tables(self.conn)

    def tearDown(self) -> None:
        self.conn.close()

    def test_fleet_reads_preserve_connection_row_factory(self) -> None:
        def tuple_factory(cursor, row):
            return tuple(row)

        self.conn.row_factory = tuple_factory
        store = ffs.FleetSyncStore(self.conn)
        for read in (store.get_focus, store.get_snapshot, store.list_focus_events):
            with self.subTest(read=read.__name__):
                self.conn.row_factory = tuple_factory
                read()
                self.assertIs(self.conn.row_factory, tuple_factory)

    def test_focus_toggle_and_heartbeat_sync(self) -> None:
        st = ffs.set_focus_state(self.conn, True, scope="all", updated_by="iphone-17-pro")
        self.assertTrue(st["enabled"])
        self.assertEqual(st["updated_by"], "iphone-17-pro")

        ack = ffs.record_device_heartbeat(
            self.conn,
            {
                "device_id": "windows-laptop",
                "label": "Windows Laptop",
                "conn_type": "tailscale",
                "poll_mode": "15s",
                "cpu_pct": 14.2,
                "ram_pct": 46.0,
                "battery_pct": 82.0,
                "charging": False,
            },
        )
        self.assertTrue(ack["ok"])
        self.assertTrue(ack["focus"]["enabled"])

        snap = ffs.get_fleet_snapshot(self.conn)
        self.assertEqual(len(snap), 1)
        self.assertEqual(snap[0]["status"], "LIVE")
        self.assertEqual(snap[0]["battery_pct"], 82.0)

        # Verify staleness after 90 seconds with no check-in
        stale_snap = ffs.get_fleet_snapshot(self.conn, now_epoch=time.time() + 90)
        self.assertEqual(stale_snap[0]["status"], "STALE")

    def test_stale_detection_across_poll_modes(self) -> None:
        from datetime import datetime, timezone
        t0 = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
        store = ffs.FleetSyncStore(self.conn)
        for dev_id, mode in (("win-15s", "15s"), ("ym-sanctum", "35s"), ("custom-60s", "60s"), ("unknown-mode", "event")):
            store.record_heartbeat({"device_id": dev_id, "poll_mode": mode, "cpu_pct": 5.0}, now=t0)

        def statuses(offset_sec: int) -> dict[str, str]:
            return {row["device_id"]: row["status"] for row in store.get_snapshot(now_epoch=t0.timestamp() + offset_sec)}

        # Within normal cadence
        self.assertEqual(statuses(36), {"win-15s": "LIVE", "ym-sanctum": "LIVE", "custom-60s": "LIVE", "unknown-mode": "LIVE"})
        # Audit regression: 35s iMac must become STALE at 91s, 1h, and 24h (never stuck LIVE)
        self.assertEqual(statuses(91), {"win-15s": "STALE", "ym-sanctum": "STALE", "custom-60s": "LIVE", "unknown-mode": "STALE"})
        self.assertEqual(statuses(3600), {"win-15s": "STALE", "ym-sanctum": "STALE", "custom-60s": "STALE", "unknown-mode": "STALE"})
        self.assertEqual(statuses(86400), {"win-15s": "STALE", "ym-sanctum": "STALE", "custom-60s": "STALE", "unknown-mode": "STALE"})

    def test_focus_events_are_recorded_and_filterable(self) -> None:
        store = ffs.FleetSyncStore(self.conn)
        store.set_focus(True, scope="deep", updated_by="laptop", recorded_utc="2026-12-23T16:00:00+00:00")
        store.set_focus(False, scope="deep", updated_by="laptop", recorded_utc="2026-12-23T17:30:00+00:00")
        store.set_focus(True, scope="all", updated_by="phone", recorded_utc="2026-12-23T19:00:00+00:00")

        all_events = ffs.list_focus_events(self.conn)
        self.assertEqual(len(all_events), 3)
        self.assertEqual([e["enabled"] for e in all_events], [True, False, True])
        self.assertEqual([e["updated_by"] for e in all_events], ["laptop", "laptop", "phone"])

        windowed = ffs.list_focus_events(
            self.conn,
            start_utc="2026-12-23T17:00:00+00:00",
            end_utc="2026-12-23T18:00:00+00:00",
        )
        self.assertEqual(len(windowed), 1)
        self.assertFalse(windowed[0]["enabled"])
        self.assertEqual(windowed[0]["scope"], "deep")


if __name__ == "__main__":
    unittest.main()
