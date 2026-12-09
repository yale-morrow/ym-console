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
        for read in (store.get_focus, store.get_snapshot):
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


if __name__ == "__main__":
    unittest.main()
