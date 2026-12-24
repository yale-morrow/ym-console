"""Read-only cross-domain Day Replay ('Flight Recorder') timeline builder.

Normalizes existing YM // Console SQLite state (Fit, Focus, Fleet, Inbox, Paper
runs/intents, and local job receipts) into a single bounded JSON payload for a
1-, 3-, or 7-day window. Zero external dependencies, strictly read-only, and
omits disconnected or empty sources from the active lane summary.
"""

from __future__ import annotations

from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
from typing import Any

VALID_WINDOW_DAYS = (1, 3, 7)
MAX_TZ_OFFSET_MIN = 840  # UTC-14 to UTC+14
MAX_EVENTS = 600
MAX_FLEET_POINTS_PER_DEVICE = 180
ACTIVITY_LOOKBACK_DAYS = 30

LANE_META: tuple[dict[str, str], ...] = (
    {"id": "focus", "label": "Focus", "tab": "home"},
    {"id": "fleet", "label": "Fleet", "tab": "ops"},
    {"id": "fit", "label": "Fit Lab", "tab": "fit-dash"},
    {"id": "inbox", "label": "Inbox", "tab": "inbox"},
    {"id": "trading", "label": "Trading", "tab": "trading"},
)


def _ro_connect(path: Path) -> sqlite3.Connection:
    uri = path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=2.0)
    conn.row_factory = sqlite3.Row
    return conn


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (name,),
    ).fetchone()
    return row is not None


def _table_columns(conn: sqlite3.Connection, name: str) -> set[str]:
    try:
        rows = conn.execute(f"PRAGMA table_info({name})").fetchall()
    except sqlite3.Error:
        return set()
    return {str(r["name"]) for r in rows}


def _parse_iso(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _clip(text: Any, limit: int) -> str:
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(0, limit - 1)].rstrip() + "…"


def _parse_hhmm(raw: Any) -> tuple[int, int] | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if len(text) < 4:
        return None
    parts = text.split(":")
    if len(parts) < 2:
        return None
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return hour, minute
    return None


def _resolve_tz(tz_offset_min: Any) -> timezone:
    if tz_offset_min is None or tz_offset_min == "":
        return timezone.utc
    try:
        offset = int(tz_offset_min)
    except (TypeError, ValueError) as exc:
        raise ValueError("tz_offset_min must be an integer") from exc
    offset = max(-MAX_TZ_OFFSET_MIN, min(MAX_TZ_OFFSET_MIN, offset))
    return timezone(timedelta(minutes=offset))


def _resolve_window(
    *,
    days: int | str = 1,
    end_date: str | None = None,
    tz_offset_min: Any = 0,
    now: datetime | None = None,
) -> tuple[int, date, date, datetime, datetime, timezone]:
    try:
        win_days = int(days)
    except (TypeError, ValueError) as exc:
        raise ValueError("days must be 1, 3, or 7") from exc
    if win_days not in VALID_WINDOW_DAYS:
        raise ValueError("days must be 1, 3, or 7")

    local_tz = _resolve_tz(tz_offset_min)
    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if end_date:
        try:
            end_d = date.fromisoformat(str(end_date).strip())
        except ValueError as exc:
            raise ValueError("date must be YYYY-MM-DD") from exc
    else:
        end_d = ref_now.astimezone(local_tz).date()

    start_d = end_d - timedelta(days=win_days - 1)
    start_local = datetime.combine(start_d, time.min, tzinfo=local_tz)
    end_local = datetime.combine(end_d + timedelta(days=1), time.min, tzinfo=local_tz)
    return win_days, start_d, end_d, start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc), local_tz


def _add_day_hit(day_counts: dict[str, int], dt_utc: datetime, local_tz: timezone, lookback_start: date, lookback_end: date) -> None:
    d_local = dt_utc.astimezone(local_tz).date()
    if lookback_start <= d_local <= lookback_end:
        key = d_local.isoformat()
        day_counts[key] = day_counts.get(key, 0) + 1


def _fit_event_time(row: dict[str, Any], local_tz: timezone) -> datetime | None:
    log_date_raw = str(row.get("log_date") or "").strip()
    created_dt = _parse_iso(row.get("created_utc"))
    if not log_date_raw:
        return created_dt
    try:
        log_d = date.fromisoformat(log_date_raw[:10])
    except ValueError:
        return created_dt
    if created_dt and created_dt.astimezone(local_tz).date() == log_d:
        return created_dt
    # Anchor imported/historical rows to their actual log date (e.g. WHOOP CSV imports).
    wake = _parse_hhmm(row.get("wake_onset"))
    sleep = _parse_hhmm(row.get("sleep_onset"))
    kind = str(row.get("entry_kind") or "workout").lower()
    if wake and kind in ("sleep", "recovery"):
        hh, mm = wake
    elif sleep and kind == "sleep":
        hh, mm = sleep
    elif kind == "recovery":
        hh, mm = 7, 30
    elif kind == "weight":
        hh, mm = 8, 0
    elif kind == "sleep":
        hh, mm = 7, 0
    else:
        hh, mm = 12, 0
    return datetime(log_d.year, log_d.month, log_d.day, hh, mm, tzinfo=local_tz).astimezone(timezone.utc)


def _format_duration(seconds: float) -> str:
    mins = max(0, int(round(seconds / 60.0)))
    if mins < 60:
        return f"{mins}m"
    hours, rem = divmod(mins, 60)
    return f"{hours}h {rem}m" if rem else f"{hours}h"


def _collect_fit(
    conn: sqlite3.Connection,
    start_utc: datetime,
    end_utc: datetime,
    local_tz: timezone,
    day_counts: dict[str, int],
    lookback_start: date,
    lookback_end: date,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not _table_exists(conn, "fit_logs"):
        return [], {"connected": False, "count": 0}
    cols = _table_columns(conn, "fit_logs")
    wanted = [
        "id", "log_date", "entry_kind", "category", "activity", "duration_min", "calories",
        "weight_lbs", "sleep_hours", "steps", "recovery_pct", "hrv_ms", "rhr_bpm", "strain",
        "sleep_onset", "wake_onset", "notes", "created_utc",
    ]
    select_cols = [c for c in wanted if c in cols]
    if "id" not in select_cols:
        return [], {"connected": False, "count": 0}
    rows = conn.execute(f"SELECT {', '.join(select_cols)} FROM fit_logs ORDER BY id DESC LIMIT 2000").fetchall()
    events: list[dict[str, Any]] = []
    stats = {
        "workouts": 0,
        "minutes": 0,
        "calories": 0,
        "best_recovery": None,
        "low_recovery": None,
        "sleep_hours": [],
        "hrv_values": [],
        "latest_weight": None,
    }
    for raw in rows:
        row = dict(raw)
        ts = _fit_event_time(row, local_tz)
        if ts is None:
            continue
        _add_day_hit(day_counts, ts, local_tz, lookback_start, lookback_end)
        if not (start_utc <= ts < end_utc):
            continue
        kind = str(row.get("entry_kind") or "workout").lower()
        activity = _clip(row.get("activity") or kind.title(), 52)
        dur = int(row.get("duration_min") or 0)
        cal = int(row.get("calories") or 0)
        rec = row.get("recovery_pct")
        hrv = row.get("hrv_ms")
        sleep_h = row.get("sleep_hours")
        strain = row.get("strain")
        weight = row.get("weight_lbs")
        steps = row.get("steps")
        parts: list[str] = []
        severity = "ok"
        label = activity
        value: float | int | None = None
        unit = ""

        if rec is not None:
            rec_i = int(rec)
            parts.append(f"Recovery {rec_i}%")
            value, unit = rec_i, "%"
            if stats["low_recovery"] is None or rec_i < stats["low_recovery"]:
                stats["low_recovery"] = rec_i
            if stats["best_recovery"] is None or rec_i > stats["best_recovery"]:
                stats["best_recovery"] = rec_i
            if rec_i < 34:
                severity = "alert"
            elif rec_i < 67:
                severity = "warn"
        if hrv is not None:
            hrv_f = round(float(hrv), 1)
            parts.append(f"HRV {hrv_f} ms")
            stats["hrv_values"].append(hrv_f)
        if sleep_h is not None:
            slp_f = round(float(sleep_h), 1)
            parts.append(f"Sleep {slp_f}h")
            stats["sleep_hours"].append(slp_f)
            if value is None:
                value, unit = slp_f, "h"
            if slp_f < 5.5:
                severity = "alert"
            elif slp_f < 6.5 and severity == "ok":
                severity = "warn"
        if kind == "workout":
            stats["workouts"] += 1
            stats["minutes"] += max(0, dur)
            stats["calories"] += max(0, cal)
            if dur:
                label = f"{activity} · {dur}m"
                if value is None:
                    value, unit = dur, "min"
            if cal:
                parts.append(f"{cal} kcal")
        if strain is not None:
            parts.append(f"Strain {round(float(strain), 1)}")
        if weight is not None:
            wt = round(float(weight), 1)
            parts.append(f"{wt} lb")
            if stats["latest_weight"] is None:
                stats["latest_weight"] = wt
            if value is None:
                value, unit = wt, "lb"
        if steps:
            parts.append(f"{int(steps):,} steps")
        note = _clip(row.get("notes") or "", 64)
        if note:
            parts.append(note)

        events.append({
            "id": f"fit:{row['id']}",
            "ts": ts.isoformat(),
            "epoch": round(ts.timestamp(), 2),
            "lane": "fit",
            "kind": kind,
            "label": label,
            "detail": " · ".join(parts) or kind.title(),
            "value": value,
            "unit": unit,
            "severity": severity,
            "ref": {"tab": "fit-dash", "id": str(row["id"])},
        })
    return events, {"connected": bool(rows), "count": len(events), "stats": stats}


def _collect_focus(
    conn: sqlite3.Connection,
    start_utc: datetime,
    end_utc: datetime,
    local_tz: timezone,
    day_counts: dict[str, int],
    lookback_start: date,
    lookback_end: date,
    ref_now: datetime,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    events: list[dict[str, Any]] = []
    segments: list[dict[str, Any]] = []
    has_events = _table_exists(conn, "focus_events")
    rows: list[dict[str, Any]] = []
    if has_events:
        raw_rows = conn.execute(
            "SELECT id, enabled, scope, updated_by, recorded_utc FROM focus_events "
            "ORDER BY recorded_utc ASC, id ASC"
        ).fetchall()
        rows = [dict(r) for r in raw_rows]

    parsed: list[tuple[datetime, dict[str, Any]]] = []
    for r in rows:
        ts = _parse_iso(r.get("recorded_utc"))
        if ts is None:
            continue
        parsed.append((ts, r))
        _add_day_hit(day_counts, ts, local_tz, lookback_start, lookback_end)

    # Fallback: if focus_events has no history yet, surface an active focus_state change inside window.
    if not parsed and _table_exists(conn, "focus_state"):
        st = conn.execute("SELECT enabled, scope, updated_by, updated_utc FROM focus_state WHERE id = 1").fetchone()
        if st and st["updated_by"] != "init":
            ts = _parse_iso(st["updated_utc"])
            if ts:
                parsed.append((ts, {
                    "id": 0,
                    "enabled": int(st["enabled"]),
                    "scope": st["scope"],
                    "updated_by": st["updated_by"],
                    "recorded_utc": st["updated_utc"],
                }))
                _add_day_hit(day_counts, ts, local_tz, lookback_start, lookback_end)

    active_since: datetime | None = None
    active_meta: dict[str, Any] = {}
    clip_end = min(end_utc, ref_now)

    for ts, r in parsed:
        enabled = bool(r["enabled"])
        if ts < start_utc:
            if enabled:
                active_since = start_utc
                active_meta = r
            else:
                active_since = None
                active_meta = {}
            continue
        if ts >= end_utc:
            break
        label = "Focus ON" if enabled else "Focus OFF"
        actor = _clip(r.get("updated_by") or "web", 28)
        scope = _clip(r.get("scope") or "all", 24)
        events.append({
            "id": f"focus:{r['id']}",
            "ts": ts.isoformat(),
            "epoch": round(ts.timestamp(), 2),
            "lane": "focus",
            "kind": "focus_on" if enabled else "focus_off",
            "label": label,
            "detail": f"Scope {scope} · via {actor}",
            "value": 1 if enabled else 0,
            "unit": "",
            "severity": "ok",
            "ref": {"tab": "home", "id": str(r["id"])},
        })
        if enabled:
            if active_since is None:
                active_since = ts
                active_meta = r
        else:
            if active_since is not None and ts > active_since:
                segments.append({
                    "start_ts": active_since.isoformat(),
                    "end_ts": ts.isoformat(),
                    "start_epoch": round(active_since.timestamp(), 2),
                    "end_epoch": round(ts.timestamp(), 2),
                    "scope": _clip(active_meta.get("scope") or "all", 24),
                    "updated_by": _clip(active_meta.get("updated_by") or "web", 28),
                    "active": False,
                })
            active_since = None
            active_meta = {}

    if active_since is not None and clip_end > active_since:
        segments.append({
            "start_ts": active_since.isoformat(),
            "end_ts": clip_end.isoformat(),
            "start_epoch": round(active_since.timestamp(), 2),
            "end_epoch": round(clip_end.timestamp(), 2),
            "scope": _clip(active_meta.get("scope") or "all", 24),
            "updated_by": _clip(active_meta.get("updated_by") or "web", 28),
            "active": ref_now <= end_utc,
        })

    total_focus_sec = sum(max(0.0, s["end_epoch"] - s["start_epoch"]) for s in segments)
    connected = bool(parsed)
    return events, segments, {
        "connected": connected,
        "count": len(events),
        "segments": len(segments),
        "total_seconds": round(total_focus_sec, 1),
    }


def _downsample(points: list[list[Any]], max_points: int) -> list[list[Any]]:
    if len(points) <= max_points:
        return points
    step = (len(points) - 1) / float(max_points - 1)
    sampled = [points[int(round(i * step))] for i in range(max_points)]
    return sampled


def _collect_fleet(
    conn: sqlite3.Connection,
    start_utc: datetime,
    end_utc: datetime,
    local_tz: timezone,
    day_counts: dict[str, int],
    lookback_start: date,
    lookback_end: date,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    series_map: dict[str, list[list[Any]]] = {}
    events: list[dict[str, Any]] = []
    any_data = False
    peak_cpu: tuple[float, str] | None = None
    peak_temp: tuple[float, str] | None = None

    if _table_exists(conn, "device_history_v1"):
        rows = conn.execute(
            "SELECT id, device_id, recorded_utc, cpu_pct, ram_used_gb, gpu_util_pct, gpu_temp_c "
            "FROM device_history_v1 ORDER BY recorded_utc ASC, id ASC"
        ).fetchall()
        last_spike: dict[str, float] = {}
        first_seen: set[str] = set()
        for r in rows:
            ts = _parse_iso(r["recorded_utc"])
            if ts is None:
                continue
            any_data = True
            _add_day_hit(day_counts, ts, local_tz, lookback_start, lookback_end)
            if not (start_utc <= ts < end_utc):
                continue
            dev = _clip(r["device_id"], 32)
            cpu_raw = r["cpu_pct"]
            cpu = round(float(cpu_raw), 1) if cpu_raw is not None and math.isfinite(float(cpu_raw)) else 0.0
            ram_raw = r["ram_used_gb"]
            ram = round(float(ram_raw), 2) if ram_raw is not None and math.isfinite(float(ram_raw)) else 0.0
            gpu_raw = r["gpu_temp_c"]
            gpu_t = round(float(gpu_raw), 1) if gpu_raw is not None and math.isfinite(float(gpu_raw)) else None
            series_map.setdefault(dev, []).append([round(ts.timestamp(), 2), cpu, ram, gpu_t])
            if peak_cpu is None or cpu > peak_cpu[0]:
                peak_cpu = (cpu, dev)
            if gpu_t is not None and (peak_temp is None or gpu_t > peak_temp[0]):
                peak_temp = (gpu_t, dev)

            if dev not in first_seen:
                first_seen.add(dev)
                events.append({
                    "id": f"fleet:seen:{r['id']}",
                    "ts": ts.isoformat(),
                    "epoch": round(ts.timestamp(), 2),
                    "lane": "fleet",
                    "kind": "checkin",
                    "label": f"{dev} online",
                    "detail": f"CPU {cpu}% · RAM {ram} GB" + (f" · GPU {gpu_t}°C" if gpu_t is not None else ""),
                    "value": cpu,
                    "unit": "%",
                    "severity": "ok",
                    "ref": {"tab": "ops", "id": dev},
                })
            # Emit discrete spike markers (rate-limited to 1 per 20 min per device).
            if (cpu >= 85.0 or (gpu_t is not None and gpu_t >= 80.0)):
                ep = ts.timestamp()
                if ep - last_spike.get(dev, -1e9) >= 1200:
                    last_spike[dev] = ep
                    high_temp = gpu_t is not None and gpu_t >= 80.0
                    events.append({
                        "id": f"fleet:spike:{r['id']}",
                        "ts": ts.isoformat(),
                        "epoch": round(ep, 2),
                        "lane": "fleet",
                        "kind": "thermal" if high_temp else "load",
                        "label": f"{dev} {'thermal' if high_temp else 'load'} spike",
                        "detail": f"CPU {cpu}%" + (f" · GPU {gpu_t}°C" if gpu_t is not None else ""),
                        "value": gpu_t if high_temp else cpu,
                        "unit": "°C" if high_temp else "%",
                        "severity": "warn" if cpu < 95 and (gpu_t is None or gpu_t < 88) else "alert",
                        "ref": {"tab": "ops", "id": dev},
                    })

    if _table_exists(conn, "device_heartbeats"):
        hb_rows = conn.execute(
            "SELECT device_id, label, cpu_pct, ram_pct, gpu_temp_c, battery_pct, updated_utc "
            "FROM device_heartbeats ORDER BY device_id ASC"
        ).fetchall()
        for r in hb_rows:
            ts = _parse_iso(r["updated_utc"])
            if ts is None:
                continue
            any_data = True
            _add_day_hit(day_counts, ts, local_tz, lookback_start, lookback_end)
            if not (start_utc <= ts < end_utc):
                continue
            dev = _clip(r["device_id"], 32)
            label = _clip(r["label"] or dev, 32)
            cpu = round(float(r["cpu_pct"]), 1) if r["cpu_pct"] is not None else None
            ram_pct = round(float(r["ram_pct"]), 1) if r["ram_pct"] is not None else None
            gpu_t = round(float(r["gpu_temp_c"]), 1) if r["gpu_temp_c"] is not None else None
            bat = round(float(r["battery_pct"]), 1) if r["battery_pct"] is not None else None
            if cpu is not None and dev not in series_map:
                series_map[dev] = [[round(ts.timestamp(), 2), cpu, ram_pct or 0.0, gpu_t]]
            if cpu is not None and (peak_cpu is None or cpu > peak_cpu[0]):
                peak_cpu = (cpu, dev)
            detail_parts = []
            if cpu is not None:
                detail_parts.append(f"CPU {cpu}%")
            if ram_pct is not None:
                detail_parts.append(f"RAM {ram_pct}%")
            if gpu_t is not None:
                detail_parts.append(f"GPU {gpu_t}°C")
            if bat is not None:
                detail_parts.append(f"Battery {bat}%")
            if not any(e["lane"] == "fleet" and e["ref"]["id"] == dev and abs(e["epoch"] - ts.timestamp()) < 60 for e in events):
                events.append({
                    "id": f"fleet:hb:{dev}",
                    "ts": ts.isoformat(),
                    "epoch": round(ts.timestamp(), 2),
                    "lane": "fleet",
                    "kind": "heartbeat",
                    "label": f"{label} heartbeat",
                    "detail": " · ".join(detail_parts) or "Online",
                    "value": cpu,
                    "unit": "%" if cpu is not None else "",
                    "severity": "ok",
                    "ref": {"tab": "ops", "id": dev},
                })

    fleet_series = [
        {"device_id": dev, "points": _downsample(pts, MAX_FLEET_POINTS_PER_DEVICE)}
        for dev, pts in sorted(series_map.items())
    ]
    return events, fleet_series, {
        "connected": any_data,
        "count": len(events),
        "devices": len(fleet_series),
        "peak_cpu": peak_cpu,
        "peak_temp": peak_temp,
    }


def _collect_inbox(
    conn: sqlite3.Connection,
    start_utc: datetime,
    end_utc: datetime,
    local_tz: timezone,
    day_counts: dict[str, int],
    lookback_start: date,
    lookback_end: date,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not _table_exists(conn, "inbox_items"):
        return [], {"connected": False, "count": 0}
    rows = conn.execute(
        "SELECT id, title, body, source, status, created_at, resolved_at "
        "FROM inbox_items ORDER BY id DESC LIMIT 1000"
    ).fetchall()
    events: list[dict[str, Any]] = []
    captured = 0
    resolved = 0
    for r in rows:
        created = _parse_iso(r["created_at"])
        title = _clip(r["title"] or "", 56)
        snippet = _clip(r["body"] or "", 72)
        display = title or snippet or "Inbox note"
        source = _clip(r["source"] or "console", 24)
        if created:
            _add_day_hit(day_counts, created, local_tz, lookback_start, lookback_end)
            if start_utc <= created < end_utc:
                captured += 1
                events.append({
                    "id": f"inbox:in:{r['id']}",
                    "ts": created.isoformat(),
                    "epoch": round(created.timestamp(), 2),
                    "lane": "inbox",
                    "kind": "captured",
                    "label": display,
                    "detail": f"Captured via {source}" + (f" · {snippet}" if title and snippet else ""),
                    "value": None,
                    "unit": "",
                    "severity": "ok",
                    "ref": {"tab": "inbox", "id": str(r["id"])},
                })
        res_dt = _parse_iso(r["resolved_at"])
        if res_dt:
            _add_day_hit(day_counts, res_dt, local_tz, lookback_start, lookback_end)
            if start_utc <= res_dt < end_utc:
                resolved += 1
                events.append({
                    "id": f"inbox:done:{r['id']}",
                    "ts": res_dt.isoformat(),
                    "epoch": round(res_dt.timestamp(), 2),
                    "lane": "inbox",
                    "kind": "resolved",
                    "label": f"{str(r['status']).title()}: {_clip(display, 42)}",
                    "detail": f"From {source}",
                    "value": None,
                    "unit": "",
                    "severity": "ok",
                    "ref": {"tab": "inbox", "id": str(r["id"])},
                })
    return events, {
        "connected": bool(rows),
        "count": len(events),
        "captured": captured,
        "resolved": resolved,
    }


def _collect_trading(
    paper_db: Path | None,
    start_utc: datetime,
    end_utc: datetime,
    local_tz: timezone,
    day_counts: dict[str, int],
    lookback_start: date,
    lookback_end: date,
    jobs: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    events: list[dict[str, Any]] = []
    connected = False
    runs_ok = 0
    runs_failed = 0
    intents = 0

    if paper_db and paper_db.exists():
        try:
            with closing(_ro_connect(paper_db)) as pdb:
                if _table_exists(pdb, "runs"):
                    rows = pdb.execute(
                        "SELECT id, source, recorded, status, data_day, payload "
                        "FROM runs ORDER BY recorded DESC LIMIT 500"
                    ).fetchall()
                    for r in rows:
                        ts = _parse_iso(r["recorded"])
                        if ts is None:
                            continue
                        connected = True
                        _add_day_hit(day_counts, ts, local_tz, lookback_start, lookback_end)
                        if not (start_utc <= ts < end_utc):
                            continue
                        status = str(r["status"] or "unknown")
                        src = _clip(r["source"] or "paper", 28)
                        day = _clip(r["data_day"] or "", 16)
                        detail = f"{src}" + (f" · day {day}" if day else "")
                        try:
                            payload = json.loads(r["payload"] or "{}")
                        except ValueError:
                            payload = {}
                        if isinstance(payload, dict):
                            fills_n = len(payload["fills"]) if isinstance(payload.get("fills"), list) else None
                            skips_n = len(payload["skips"]) if isinstance(payload.get("skips"), list) else 0
                            if fills_n is not None:
                                detail += f" · {fills_n} fills"
                            if skips_n:
                                detail += f" · {skips_n} skipped"
                            if payload.get("error"):
                                detail += f" · {_clip(payload['error'], 60)}"
                        if status == "success":
                            runs_ok += 1
                            sev = "ok"
                        else:
                            runs_failed += 1
                            sev = "alert"
                        events.append({
                            "id": f"trade:run:{r['id']}",
                            "ts": ts.isoformat(),
                            "epoch": round(ts.timestamp(), 2),
                            "lane": "trading",
                            "kind": "run",
                            "label": f"Paper run {status}",
                            "detail": detail,
                            "value": 1 if status == "success" else 0,
                            "unit": "",
                            "severity": sev,
                            "ref": {"tab": "trading", "id": str(r["id"])},
                        })
                if _table_exists(pdb, "forward_intents"):
                    i_rows = pdb.execute(
                        "SELECT session, portfolio, created_utc, open_utc, target_long "
                        "FROM forward_intents ORDER BY created_utc DESC LIMIT 500"
                    ).fetchall()
                    for r in i_rows:
                        ts = _parse_iso(r["created_utc"])
                        if ts is None:
                            continue
                        connected = True
                        _add_day_hit(day_counts, ts, local_tz, lookback_start, lookback_end)
                        if not (start_utc <= ts < end_utc):
                            continue
                        intents += 1
                        side = "LONG" if int(r["target_long"]) == 1 else "CASH"
                        port = _clip(r["portfolio"], 24)
                        sess = _clip(r["session"], 20)
                        events.append({
                            "id": f"trade:intent:{sess}:{port}",
                            "ts": ts.isoformat(),
                            "epoch": round(ts.timestamp(), 2),
                            "lane": "trading",
                            "kind": "intent",
                            "label": f"{port} → {side}",
                            "detail": f"Forward intent for {sess}",
                            "value": int(r["target_long"]),
                            "unit": "",
                            "severity": "ok",
                            "ref": {"tab": "trading", "id": f"{sess}:{port}"},
                        })
        except sqlite3.Error:
            pass

    if isinstance(jobs, dict):
        backup_ts = _parse_iso(jobs.get("backup_utc"))
        if backup_ts:
            connected = True
            _add_day_hit(day_counts, backup_ts, local_tz, lookback_start, lookback_end)
            if start_utc <= backup_ts < end_utc:
                events.append({
                    "id": "trade:backup",
                    "ts": backup_ts.isoformat(),
                    "epoch": round(backup_ts.timestamp(), 2),
                    "lane": "trading",
                    "kind": "backup",
                    "label": "SQLite backup verified",
                    "detail": "Console & paper archives present",
                    "value": None,
                    "unit": "",
                    "severity": "ok",
                    "ref": {"tab": "ops", "id": "backup"},
                })
        offload_ts = _parse_iso(jobs.get("offload_utc"))
        offload_state = _clip(jobs.get("offload") or "", 32)
        if offload_ts and offload_state:
            connected = True
            _add_day_hit(day_counts, offload_ts, local_tz, lookback_start, lookback_end)
            if start_utc <= offload_ts < end_utc:
                sev = "alert" if offload_state.lower() in ("failed", "stalled") else "ok"
                events.append({
                    "id": "trade:offload",
                    "ts": offload_ts.isoformat(),
                    "epoch": round(offload_ts.timestamp(), 2),
                    "lane": "trading",
                    "kind": "offload",
                    "label": f"Lab offload · {offload_state}",
                    "detail": "Background research runner receipt",
                    "value": None,
                    "unit": "",
                    "severity": sev,
                    "ref": {"tab": "lab", "id": "offload"},
                })

    return events, {
        "connected": connected,
        "count": len(events),
        "runs_ok": runs_ok,
        "runs_failed": runs_failed,
        "intents": intents,
    }


def _build_summary(
    fit_meta: dict[str, Any],
    focus_meta: dict[str, Any],
    fleet_meta: dict[str, Any],
    inbox_meta: dict[str, Any],
    trade_meta: dict[str, Any],
) -> tuple[str, list[dict[str, str]]]:
    highlights: list[dict[str, str]] = []
    headline_parts: list[str] = []

    if fit_meta["count"]:
        st = fit_meta.get("stats", {})
        if st.get("low_recovery") is not None:
            highlights.append({
                "lane": "fit",
                "label": "Recovery",
                "value": f"{st['low_recovery']}%",
                "detail": (
                    f"HRV avg {round(sum(st['hrv_values'])/len(st['hrv_values']), 1)} ms"
                    if st.get("hrv_values") else "From Fit Lab logs"
                ),
            })
        elif st.get("sleep_hours"):
            avg_slp = round(sum(st["sleep_hours"]) / len(st["sleep_hours"]), 1)
            highlights.append({
                "lane": "fit",
                "label": "Sleep",
                "value": f"{avg_slp}h",
                "detail": f"{len(st['sleep_hours'])} sleep entr{'y' if len(st['sleep_hours']) == 1 else 'ies'}",
            })
        if st.get("workouts"):
            w = st["workouts"]
            mins = st["minutes"]
            headline_parts.append(f"{w} workout{'s' if w != 1 else ''}")
            highlights.append({
                "lane": "fit",
                "label": "Training",
                "value": f"{w} · {mins}m" if mins else f"{w} logged",
                "detail": f"{st['calories']} kcal recorded" if st.get("calories") else "Fit Lab session",
            })
        elif st.get("low_recovery") is None and not st.get("sleep_hours"):
            headline_parts.append(f"{fit_meta['count']} Fit log{'s' if fit_meta['count'] != 1 else ''}")
            highlights.append({
                "lane": "fit",
                "label": "Fit Lab",
                "value": f"{fit_meta['count']} log{'s' if fit_meta['count'] != 1 else ''}",
                "detail": f"Latest weight {st['latest_weight']} lb" if st.get("latest_weight") else "Recorded entries",
            })

    if focus_meta["segments"] > 0 or focus_meta["count"] > 0:
        dur = _format_duration(focus_meta["total_seconds"])
        if focus_meta["total_seconds"] >= 60:
            headline_parts.append(f"{dur} Focus")
        highlights.append({
            "lane": "focus",
            "label": "Focus Mode",
            "value": dur if focus_meta["total_seconds"] >= 60 else f"{focus_meta['count']} toggle{'s' if focus_meta['count'] != 1 else ''}",
            "detail": f"{focus_meta['segments']} block{'s' if focus_meta['segments'] != 1 else ''} · {focus_meta['count']} event{'s' if focus_meta['count'] != 1 else ''}",
        })

    if fleet_meta["count"] > 0 or fleet_meta["devices"] > 0:
        peak = fleet_meta.get("peak_cpu")
        peak_t = fleet_meta.get("peak_temp")
        val = f"{peak[0]:.0f}% peak" if peak else f"{fleet_meta['devices']} online"
        det = f"{fleet_meta['devices']} device{'s' if fleet_meta['devices'] != 1 else ''}"
        if peak:
            det += f" · {peak[1]}"
        if peak_t:
            det += f" · {peak_t[0]:.0f}°C max"
        highlights.append({"lane": "fleet", "label": "Fleet", "value": val, "detail": det})
        headline_parts.append(f"{fleet_meta['devices']} device{'s' if fleet_meta['devices'] != 1 else ''} active")

    if inbox_meta["count"] > 0:
        cap = inbox_meta["captured"]
        res = inbox_meta["resolved"]
        val = f"{cap} in / {res} done" if (cap or res) else f"{inbox_meta['count']} events"
        highlights.append({
            "lane": "inbox",
            "label": "Inbox",
            "value": val,
            "detail": "Captured & triaged notes",
        })
        if cap:
            headline_parts.append(f"{cap} note{'s' if cap != 1 else ''}")

    if trade_meta["count"] > 0:
        ok_n = trade_meta["runs_ok"]
        fail_n = trade_meta["runs_failed"]
        if fail_n:
            val = f"{fail_n} issue{'s' if fail_n != 1 else ''}"
            headline_parts.append(f"{fail_n} paper issue{'s' if fail_n != 1 else ''}")
        elif ok_n:
            val = f"{ok_n} run{'s' if ok_n != 1 else ''} OK"
            headline_parts.append(f"{ok_n} paper run{'s' if ok_n != 1 else ''}")
        elif trade_meta["intents"]:
            val = f"{trade_meta['intents']} intent{'s' if trade_meta['intents'] != 1 else ''}"
        else:
            val = f"{trade_meta['count']} receipt{'s' if trade_meta['count'] != 1 else ''}"
        det_parts = []
        if trade_meta["intents"]:
            det_parts.append(f"{trade_meta['intents']} forward intent{'s' if trade_meta['intents'] != 1 else ''}")
        if not det_parts:
            det_parts.append("Runs, intents & backups")
        highlights.append({"lane": "trading", "label": "Trading & Jobs", "value": val, "detail": " · ".join(det_parts)})

    headline = " · ".join(headline_parts) if headline_parts else "No recorded activity in this window."
    return headline, highlights[:5]


def build_replay(
    console_db: Path | str,
    paper_db: Path | str | None = None,
    *,
    days: int | str = 1,
    end_date: str | None = None,
    tz_offset_min: Any = 0,
    jobs: dict[str, Any] | None = None,
    now: datetime | None = None,
    limit: int = MAX_EVENTS,
) -> dict[str, Any]:
    """Assemble a normalized, read-only cross-domain replay payload."""
    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    win_days, start_d, end_d, start_utc, end_utc, local_tz = _resolve_window(
        days=days, end_date=end_date, tz_offset_min=tz_offset_min, now=ref_now
    )
    safe_limit = max(1, min(int(limit), MAX_EVENTS))
    lookback_end = max(end_d, ref_now.astimezone(local_tz).date())
    lookback_start = lookback_end - timedelta(days=ACTIVITY_LOOKBACK_DAYS - 1)
    day_counts: dict[str, int] = {}

    console_path = Path(console_db)
    paper_path = Path(paper_db) if paper_db is not None else None

    fit_events: list[dict[str, Any]] = []
    fit_meta: dict[str, Any] = {"connected": False, "count": 0}
    focus_events: list[dict[str, Any]] = []
    focus_segments: list[dict[str, Any]] = []
    focus_meta: dict[str, Any] = {"connected": False, "count": 0, "segments": 0, "total_seconds": 0.0}
    fleet_events: list[dict[str, Any]] = []
    fleet_series: list[dict[str, Any]] = []
    fleet_meta: dict[str, Any] = {"connected": False, "count": 0, "devices": 0}
    inbox_events: list[dict[str, Any]] = []
    inbox_meta: dict[str, Any] = {"connected": False, "count": 0, "captured": 0, "resolved": 0}

    if console_path.exists():
        try:
            with closing(_ro_connect(console_path)) as cdb:
                fit_events, fit_meta = _collect_fit(
                    cdb, start_utc, end_utc, local_tz, day_counts, lookback_start, lookback_end
                )
                focus_events, focus_segments, focus_meta = _collect_focus(
                    cdb, start_utc, end_utc, local_tz, day_counts, lookback_start, lookback_end, ref_now
                )
                fleet_events, fleet_series, fleet_meta = _collect_fleet(
                    cdb, start_utc, end_utc, local_tz, day_counts, lookback_start, lookback_end
                )
                inbox_events, inbox_meta = _collect_inbox(
                    cdb, start_utc, end_utc, local_tz, day_counts, lookback_start, lookback_end
                )
        except sqlite3.Error:
            pass

    trade_events, trade_meta = _collect_trading(
        paper_path, start_utc, end_utc, local_tz, day_counts, lookback_start, lookback_end, jobs
    )

    lane_meta_map = {
        "focus": focus_meta,
        "fleet": fleet_meta,
        "fit": fit_meta,
        "inbox": inbox_meta,
        "trading": trade_meta,
    }
    lanes: list[dict[str, Any]] = []
    for spec in LANE_META:
        meta = lane_meta_map[spec["id"]]
        if meta["count"] > 0 or (spec["id"] == "focus" and meta.get("segments", 0) > 0) or (
            spec["id"] == "fleet" and meta.get("devices", 0) > 0
        ):
            lanes.append({
                "id": spec["id"],
                "label": spec["label"],
                "tab": spec["tab"],
                "count": meta["count"],
            })

    all_events = fit_events + focus_events + fleet_events + inbox_events + trade_events
    all_events.sort(key=lambda e: (e["epoch"], e["lane"], e["id"]))
    truncated = len(all_events) > safe_limit
    if truncated:
        all_events = all_events[-safe_limit:]

    headline, highlights = _build_summary(fit_meta, focus_meta, fleet_meta, inbox_meta, trade_meta)
    activity_days = [
        {"date": (lookback_start + timedelta(days=i)).isoformat(),
         "count": day_counts.get((lookback_start + timedelta(days=i)).isoformat(), 0)}
        for i in range(ACTIVITY_LOOKBACK_DAYS)
    ]
    active_dates = [d["date"] for d in activity_days if d["count"] > 0]
    latest_active = active_dates[-1] if active_dates else None

    offset_minutes = int(round(local_tz.utcoffset(ref_now).total_seconds() / 60.0))
    return {
        "ok": True,
        "window": {
            "days": win_days,
            "start_date": start_d.isoformat(),
            "end_date": end_d.isoformat(),
            "start_utc": start_utc.isoformat(),
            "end_utc": end_utc.isoformat(),
            "start_epoch": round(start_utc.timestamp(), 2),
            "end_epoch": round(end_utc.timestamp(), 2),
            "now_epoch": round(ref_now.timestamp(), 2),
            "tz_offset_min": offset_minutes,
        },
        "lanes": lanes,
        "events": all_events,
        "event_count": len(all_events),
        "truncated": truncated,
        "focus_segments": focus_segments,
        "fleet_series": fleet_series,
        "summary": {
            "headline": headline,
            "highlights": highlights,
        },
        "activity_days": activity_days,
        "latest_active_date": latest_active,
    }
