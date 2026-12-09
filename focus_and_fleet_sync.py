#!/usr/bin/env python3
"""
YM // Console — Cross-Device Focus Mode & Multi-Device Heartbeat Sync (stdlib Python).

Encapsulated in `FleetSyncStore` using `ym_common.utc_now_iso()`.
"""

from __future__ import annotations

from datetime import datetime, timezone
import math
import sqlite3
import time
from typing import Any

from ym_common import utc_now_iso

POLL_STALE_SECONDS = 60  # 15s heartbeat (4x/min) -> stale after 60s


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
            is_polling = r["poll_mode"] == "15s"
            status = "LIVE" if (not is_polling or age_sec <= self.stale_seconds) else "STALE"
            out.append(
                {
                    "device_id": r["device_id"],
                    "label": r["label"],
                    "conn_type": r["conn_type"],
                    "poll_mode": r["poll_mode"],
                    "status": status,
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

    def set_focus(self, enabled: bool, *, scope: str = "all", updated_by: str = "web") -> dict[str, Any]:
        with self.conn:
            self.conn.execute(
                "UPDATE focus_state SET enabled=?, scope=?, updated_by=?, updated_utc=? WHERE id=1",
                (int(bool(enabled)), scope, updated_by, utc_now_iso()),
            )
            return self.get_focus()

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


def set_focus_state(conn: sqlite3.Connection, enabled: bool, *, scope: str = "all", updated_by: str = "web") -> dict[str, Any]:
    return FleetSyncStore(conn).set_focus(enabled, scope=scope, updated_by=updated_by)


def get_focus_state(conn: sqlite3.Connection) -> dict[str, Any]:
    return FleetSyncStore(conn).get_focus()
