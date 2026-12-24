#!/usr/bin/env python3
"""
YM // Console — Cross-Device Focus Mode & Multi-Device Heartbeat Sync (stdlib Python).

Encapsulated in `FleetSyncStore` using `ym_common.utc_now_iso()`.
"""

from __future__ import annotations

from datetime import datetime, timezone
import math
import re
import sqlite3
import time
from typing import Any

from ym_common import utc_now_iso

POLL_STALE_SECONDS = 60  # 15s heartbeat (4x/min) -> stale after 60s
DEFAULT_STALE_SECONDS = 90  # aligns with console_store.DEVICE_ONLINE_SECONDS


def stale_threshold_for_poll_mode(poll_mode: str, base_stale_seconds: int = POLL_STALE_SECONDS) -> int:
    """Return a finite stale threshold in seconds for every polling mode."""
    raw = str(poll_mode or "").strip().lower()
    match = re.fullmatch(r"(\d+)\s*([sm])", raw)
    if match:
        qty = int(match.group(1))
        unit = match.group(2)
        interval = qty * 60 if unit == "m" else qty
        if unit == "s" and interval <= 15:
            return max(15, int(base_stale_seconds))
        if unit == "s" and interval <= 35:
            return max(int(base_stale_seconds), DEFAULT_STALE_SECONDS)
        if unit == "s":
            return min(max(interval * 2 + 15, DEFAULT_STALE_SECONDS), 600)
        return min(max(interval * 2 + 30, DEFAULT_STALE_SECONDS), 1800)
    return max(int(base_stale_seconds), DEFAULT_STALE_SECONDS)


class FleetSyncStore:
    """Encapsulates SQLite storage for live multi-device heartbeats and cross-device Focus Mode."""

    def __init__(self, conn: sqlite3.Connection, stale_seconds: int = POLL_STALE_SECONDS) -> None:
        self.conn = conn
        self.stale_seconds = stale_seconds

    def init_tables(self) -> None:
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS device_heartbeats (
                device_id TEXT PRIMARY KEY,
                label TEXT NOT NULL,
                conn_type TEXT NOT NULL,
                poll_mode TEXT NOT NULL,
                cpu_pct REAL,
                ram_pct REAL,
                gpu_temp_c REAL,
                vram_used_gb REAL,
                vram_total_gb REAL,
                battery_pct REAL,
                charging INTEGER,
                disk_pct REAL,
                updated_epoch REAL NOT NULL,
                updated_utc TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS focus_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                enabled INTEGER NOT NULL DEFAULT 0,
                scope TEXT NOT NULL DEFAULT 'all',
                updated_by TEXT NOT NULL DEFAULT 'manual',
                updated_utc TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS focus_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
                scope TEXT NOT NULL DEFAULT 'all',
                updated_by TEXT NOT NULL DEFAULT 'manual',
                recorded_utc TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_focus_events_recorded ON focus_events(recorded_utc DESC, id DESC)"
        )
        self.conn.execute(
            "INSERT OR IGNORE INTO focus_state (id, enabled, scope, updated_by, updated_utc) VALUES (1, 0, 'all', 'init', ?)",
            (utc_now_iso(),),
        )
        self.conn.commit()

    def record_heartbeat(
        self, payload: dict[str, Any], *, now: datetime | None = None, commit: bool = True,
    ) -> dict[str, Any]:
        device_id = str(payload.get("device_id") or "").strip()
        if not device_id:
            raise ValueError("device_id is required")
        stamp = now or datetime.now(timezone.utc)

        def metric(name):
            value = payload.get(name)
            if value is None:
                return None
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"{name} must be a finite number") from exc
            if not math.isfinite(number):
                raise ValueError(f"{name} must be a finite number")
            return number

        self.conn.execute(
            """
            INSERT INTO device_heartbeats (
                device_id, label, conn_type, poll_mode,
                cpu_pct, ram_pct, gpu_temp_c, vram_used_gb, vram_total_gb,
                battery_pct, charging, disk_pct, updated_epoch, updated_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(device_id) DO UPDATE SET
                label=excluded.label, conn_type=excluded.conn_type, poll_mode=excluded.poll_mode,
                cpu_pct=excluded.cpu_pct, ram_pct=excluded.ram_pct, gpu_temp_c=excluded.gpu_temp_c,
                vram_used_gb=excluded.vram_used_gb, vram_total_gb=excluded.vram_total_gb,
                battery_pct=excluded.battery_pct, charging=excluded.charging, disk_pct=excluded.disk_pct,
                updated_epoch=excluded.updated_epoch, updated_utc=excluded.updated_utc
            """,
            (
                device_id,
                str(payload.get("label") or device_id),
                str(payload.get("conn_type") or "tailscale"),
                str(payload.get("poll_mode") or "15s"),
                metric("cpu_pct"),
                metric("ram_pct"),
                metric("gpu_temp_c"),
                metric("vram_used_gb"),
                metric("vram_total_gb"),
                metric("battery_pct"),
                None if payload.get("charging") is None else int(bool(payload.get("charging"))),
                metric("disk_pct"),
                stamp.timestamp(),
                stamp.isoformat(),
            ),
        )
        if commit:
            self.conn.commit()
        return {"ok": True, "device_id": device_id, "focus": self.get_focus()}

    def get_snapshot(self, *, now_epoch: float | None = None) -> list[dict[str, Any]]:
        now = now_epoch if now_epoch is not None else time.time()
        cursor = self.conn.cursor()
        cursor.row_factory = sqlite3.Row
        rows = cursor.execute("SELECT * FROM device_heartbeats ORDER BY device_id").fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            age_sec = max(0.0, now - float(r["updated_epoch"]))
            threshold = stale_threshold_for_poll_mode(r["poll_mode"], self.stale_seconds)
            status = "LIVE" if age_sec <= threshold else "STALE"
            out.append(
                {
                    "device_id": r["device_id"],
                    "label": r["label"],
                    "conn_type": r["conn_type"],
                    "poll_mode": r["poll_mode"],
                    "status": status,
                    "stale_threshold_sec": threshold,
                    "age_sec": round(age_sec, 1),
                    "cpu_pct": r["cpu_pct"],
                    "ram_pct": r["ram_pct"],
                    "gpu_temp_c": r["gpu_temp_c"],
                    "vram_used_gb": r["vram_used_gb"],
                    "vram_total_gb": r["vram_total_gb"],
                    "battery_pct": r["battery_pct"],
                    "charging": None if r["charging"] is None else bool(r["charging"]),
                    "disk_pct": r["disk_pct"],
                    "updated_utc": r["updated_utc"],
                }
            )
        return out

    def set_focus(
        self, enabled: bool, *, scope: str = "all", updated_by: str = "web", recorded_utc: str | None = None
    ) -> dict[str, Any]:
        flag = int(bool(enabled))
        stamp = recorded_utc or utc_now_iso()
        with self.conn:
            self.conn.execute(
                "UPDATE focus_state SET enabled=?, scope=?, updated_by=?, updated_utc=? WHERE id=1",
                (flag, scope, updated_by, stamp),
            )
            self.conn.execute(
                "INSERT INTO focus_events (enabled, scope, updated_by, recorded_utc) VALUES (?, ?, ?, ?)",
                (flag, scope, updated_by, stamp),
            )
            self.conn.execute(
                """DELETE FROM focus_events
                   WHERE id NOT IN (SELECT id FROM focus_events ORDER BY id DESC LIMIT 5000)"""
            )
            return self.get_focus()

    def list_focus_events(
        self, *, start_utc: str | None = None, end_utc: str | None = None, limit: int = 500
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 5000))
        clauses: list[str] = []
        params: list[Any] = []
        if start_utc:
            clauses.append("recorded_utc >= ?")
            params.append(start_utc)
        if end_utc:
            clauses.append("recorded_utc <= ?")
            params.append(end_utc)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        cursor = self.conn.cursor()
        cursor.row_factory = sqlite3.Row
        rows = cursor.execute(
            f"SELECT id, enabled, scope, updated_by, recorded_utc FROM focus_events {where} "
            "ORDER BY recorded_utc ASC, id ASC LIMIT ?",
            (*params, safe_limit),
        ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "enabled": bool(r["enabled"]),
                "scope": r["scope"],
                "updated_by": r["updated_by"],
                "recorded_utc": r["recorded_utc"],
            }
            for r in rows
        ]

    def get_focus(self) -> dict[str, Any]:
        cursor = self.conn.cursor()
        cursor.row_factory = sqlite3.Row
        r = cursor.execute("SELECT enabled, scope, updated_by, updated_utc FROM focus_state WHERE id=1").fetchone()
        return {
            "enabled": bool(r["enabled"]),
            "scope": r["scope"],
            "updated_by": r["updated_by"],
            "updated_utc": r["updated_utc"],
        }


# Backward-compatible module facades
def init_fleet_tables(conn: sqlite3.Connection) -> None:
    FleetSyncStore(conn).init_tables()


def record_device_heartbeat(conn: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    return FleetSyncStore(conn).record_heartbeat(payload)


def get_fleet_snapshot(conn: sqlite3.Connection, *, now_epoch: float | None = None) -> list[dict[str, Any]]:
    return FleetSyncStore(conn).get_snapshot(now_epoch=now_epoch)


def set_focus_state(
    conn: sqlite3.Connection, enabled: bool, *, scope: str = "all", updated_by: str = "web", recorded_utc: str | None = None
) -> dict[str, Any]:
    return FleetSyncStore(conn).set_focus(enabled, scope=scope, updated_by=updated_by, recorded_utc=recorded_utc)


def list_focus_events(
    conn: sqlite3.Connection, *, start_utc: str | None = None, end_utc: str | None = None, limit: int = 500
) -> list[dict[str, Any]]:
    return FleetSyncStore(conn).list_focus_events(start_utc=start_utc, end_utc=end_utc, limit=limit)


def get_focus_state(conn: sqlite3.Connection) -> dict[str, Any]:
    return FleetSyncStore(conn).get_focus()
