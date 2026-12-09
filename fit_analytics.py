"""Standard-library fitness data models, CSV/JSON/Apple Health import, export, and analytics."""

import base64
from collections import defaultdict
import csv
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
import io
import json
import math
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zipfile


VALID_ENTRY_KINDS = ("workout", "metric", "both")
VALID_FIT_CATEGORIES = ("strength", "cardio", "hiit", "mobility", "sport", "metrics", "other")
VALID_FIT_SOURCES = ("manual", "csv", "json", "apple_health", "whoop")

_METRIC_HINT_WORDS = ("weigh", "weight", "body", "sleep", "steps", "check-in", "checkin", "metrics", "whoop")

_CATEGORY_KEYWORDS = (
    ("sport", ("soccer", "golf", "basketball", "jiu jitsu", "american football", "football", "pickleball", "handball", "ultimate frisbee", "frisbee", "ice hockey", "hockey", "lacrosse", "tennis", "boxing", "bjj", "martial", "climb", "ski", "snowboard")),
    ("hiit", ("assault bike", "sprint training", "hiit", "sprint", "interval", "metcon", "circuit", "tabata", "crossfit", "burpee")),
    ("cardio", ("rowing", "erg", "concept2", "run", "jog", "walk", "hike", "hiking", "cycle", "cycling", "bike", "mountain biking", "spin", "swim", "elliptical", "stair", "treadmill", "cardio", "zone 2", "zone-2", "jumping rope", "dance")),
    ("strength", ("weightlifting", "functional fitness", "powerlifting", "strength", "lift", "bench", "squat", "deadlift", "press", "barbell row", "cable row", "dumbbell row", "seated row", "pull-up", "pullup", "curl", "kettlebell", "dumbbell", "barbell", "weight training", "hypertrophy", "core")),
    ("mobility", ("yoga", "stretch", "mobility", "pilates", "foam", "rehab", "recovery", "sauna")),
    ("metrics", ("weigh-in", "weigh in", "body check", "daily check", "daily metrics", "sleep log", "daily steps", "whoop daily", "whoop sleep", "whoop nap")),
)


def _utc_now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_optional_int(value, field_name, *, minimum=0, maximum=1_000_000):
    if value in (None, "", "-", "—", "null", "None"):
        return None
    try:
        parsed = int(round(float(str(value).strip().replace(",", ""))))
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"Invalid integer for {field_name}") from exc
    if parsed < minimum or parsed > maximum:
        raise ValueError(f"{field_name} must be between {minimum} and {maximum}")
    return parsed


def _parse_optional_float(value, field_name, *, minimum=0.0, maximum=100_000.0, decimals=2):
    if value in (None, "", "-", "—", "null", "None"):
        return None
    try:
        parsed = float(str(value).strip().replace(",", ""))
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Invalid number for {field_name}") from exc
    if not math.isfinite(parsed) or parsed < minimum or parsed > maximum:
        raise ValueError(f"{field_name} must be between {minimum} and {maximum}")
    return round(parsed, decimals)


def _parse_optional_clock(value, field_name):
    """Extract normalized 24-hour 'HH:MM' from ISO timestamps or clock strings."""
    if value in (None, "", "-", "—", "null", "None"):
        return ""
    text = str(value).strip()
    m = re.search(r"(?:^|[T\s])(\d{1,2}):(\d{2})(?::\d{2})?", text)
    if not m:
        raise ValueError(f"Invalid time format for {field_name}")
    hh, mm = int(m.group(1)), int(m.group(2))
    if hh < 0 or hh > 23 or mm < 0 or mm > 59:
        raise ValueError(f"Invalid time value for {field_name}")
    return f"{hh:02d}:{mm:02d}"


def _clock_to_minutes(hhmm, *, bedtime_wrap=False):
    """Convert 'HH:MM' into minutes since midnight (or shifted noon-to-noon for bedtimes)."""
    hh_s, mm_s = hhmm.split(":", 1)
    mins = int(hh_s) * 60 + int(mm_s)
    if bedtime_wrap and int(hh_s) < 12:
        mins += 1440
    return mins


def _minutes_to_hhmm(total_minutes):
    """Convert minute count back into 24-hour 'HH:MM'."""
    mins = int(round(total_minutes)) % 1440
    return f"{mins // 60:02d}:{mins % 60:02d}"


def normalize_log_date(raw_value):
    """Normalize ISO timestamps, YYYY-MM-DD, or MM/DD/YYYY strings into YYYY-MM-DD."""
    if raw_value in (None, ""):
        return datetime.now(timezone.utc).date().isoformat()
    text = str(raw_value).strip()
    head = text[:10]
    try:
        return date.fromisoformat(head).isoformat()
    except ValueError:
        pass
    for fmt in ("%Y/%m/%d", "%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d %H:%M:%S %z", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    # Try general ISO-8601 (e.g. 2026-12-05T07:30:00Z)
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError as exc:
        raise ValueError(f"Invalid date format: {raw_value}") from exc


def normalize_activity_name(raw_activity):
    """Clean manual or Apple Health activity identifiers (e.g. HKWorkoutActivityTypeRunning)."""
    text = str(raw_activity or "").strip()
    if text.startswith("HKWorkoutActivityType"):
        text = text[len("HKWorkoutActivityType"):]
        text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    elif text.startswith("HKQuantityTypeIdentifier"):
        text = text[len("HKQuantityTypeIdentifier"):]
        text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return text.strip()[:80]


def infer_category(activity, raw_category=""):
    """Normalize or infer workout/metric category from the activity label."""
    cat = str(raw_category or "").strip().lower()
    if cat in VALID_FIT_CATEGORIES:
        return cat
    aliases = {
        "weights": "strength",
        "lifting": "strength",
        "weightlifting": "strength",
        "running": "cardio",
        "walking": "cardio",
        "cycling": "cardio",
        "conditioning": "hiit",
        "stretch": "mobility",
        "recovery": "mobility",
        "sports": "sport",
        "metric": "metrics",
        "body": "metrics",
        "weigh-in": "metrics",
    }
    if cat in aliases:
        return aliases[cat]
    lower = (activity or "").lower()
    for target, keywords in _CATEGORY_KEYWORDS:
        if any(kw in lower for kw in keywords):
            return target
    return "other"


@dataclass
class FitEntry:
    """Normalized workout and/or body-metric log entry."""

    log_date: str
    activity: str
    entry_kind: str = "workout"
    category: str = "other"
    duration_min: int = 0
    calories: int = 0
    sets: int | None = None
    reps: int | None = None
    load_lbs: float | None = None
    distance_mi: float | None = None
    weight_lbs: float | None = None
    body_fat_pct: float | None = None
    sleep_hours: float | None = None
    steps: int | None = None
    recovery_pct: int | None = None
    hrv_ms: float | None = None
    rhr_bpm: int | None = None
    strain: float | None = None
    avg_hr: int | None = None
    max_hr: int | None = None
    sleep_perf_pct: int | None = None
    sleep_onset: str = ""
    wake_onset: str = ""
    sleep_consistency_pct: int | None = None
    notes: str = ""
    source: str = "manual"
    id: int | None = None
    created_utc: str = ""
    updated_utc: str = ""

    @classmethod
    def from_payload(cls, payload, *, default_source="manual"):
        if not isinstance(payload, dict):
            raise ValueError("Fit entry payload must be an object")
        norm = {str(k).strip().lower(): v for k, v in payload.items()}

        def pick(*keys):
            for key in keys:
                if key in norm and norm[key] not in (None, ""):
                    return norm[key]
            return None

        log_date = normalize_log_date(pick("log_date", "date", "day", "startdate", "start_date"))
        raw_activity = pick("activity", "workout", "workoutactivitytype", "name", "exercise", "title")
        activity = normalize_activity_name(raw_activity)

        duration_min = _parse_optional_int(
            pick("duration_min", "duration", "minutes", "active_minutes"),
            "duration_min",
            minimum=0,
            maximum=1440,
        ) or 0
        calories = _parse_optional_int(
            pick("calories", "kcal", "active_calories", "totalenergyburned"),
            "calories",
            minimum=0,
            maximum=25000,
        ) or 0

        sets = _parse_optional_int(pick("sets"), "sets", minimum=0, maximum=200)
        reps = _parse_optional_int(pick("reps"), "reps", minimum=0, maximum=1000)
        load_lbs = _parse_optional_float(pick("load_lbs", "load", "lift_lbs"), "load_lbs", minimum=0.0, maximum=3000.0, decimals=1)

        distance_mi = _parse_optional_float(pick("distance_mi", "distance", "miles", "totaldistance"), "distance_mi", minimum=0.0, maximum=500.0, decimals=2)
        if distance_mi is None:
            dist_km = _parse_optional_float(pick("distance_km", "km"), "distance_km", minimum=0.0, maximum=800.0, decimals=3)
            if dist_km is not None:
                distance_mi = round(dist_km * 0.621371, 2)

        weight_lbs = _parse_optional_float(pick("weight_lbs", "weight", "body_weight", "bodymass"), "weight_lbs", minimum=40.0, maximum=900.0, decimals=1)
        if weight_lbs is None:
            weight_kg = _parse_optional_float(pick("weight_kg", "body_weight_kg"), "weight_kg", minimum=20.0, maximum=400.0, decimals=2)
            if weight_kg is not None:
                weight_lbs = round(weight_kg * 2.20462, 1)

        body_fat_pct = _parse_optional_float(pick("body_fat_pct", "body_fat", "bodyfat", "bodyfatpercentage"), "body_fat_pct", minimum=1.0, maximum=75.0, decimals=1)
        sleep_hours = _parse_optional_float(pick("sleep_hours", "sleep", "sleep_hrs"), "sleep_hours", minimum=0.0, maximum=24.0, decimals=2)
        if sleep_hours is None:
            sleep_min = _parse_optional_float(pick("sleep_min", "sleep_minutes"), "sleep_min", minimum=0.0, maximum=1440.0, decimals=1)
            if sleep_min is not None:
                sleep_hours = round(sleep_min / 60.0, 2)
        steps = _parse_optional_int(pick("steps", "step_count", "stepcount"), "steps", minimum=0, maximum=250_000)
        recovery_pct = _parse_optional_int(pick("recovery_pct", "recovery", "recovery score %"), "recovery_pct", minimum=0, maximum=100)
        hrv_ms = _parse_optional_float(pick("hrv_ms", "hrv", "heart rate variability (ms)"), "hrv_ms", minimum=0.0, maximum=500.0, decimals=1)
        rhr_bpm = _parse_optional_int(pick("rhr_bpm", "rhr", "resting heart rate (bpm)"), "rhr_bpm", minimum=20, maximum=200)
        strain = _parse_optional_float(pick("strain", "day strain", "activity strain"), "strain", minimum=0.0, maximum=25.0, decimals=1)
        avg_hr = _parse_optional_int(pick("avg_hr", "average hr (bpm)"), "avg_hr", minimum=20, maximum=250)
        max_hr = _parse_optional_int(pick("max_hr", "max hr (bpm)"), "max_hr", minimum=20, maximum=260)
        sleep_perf_pct = _parse_optional_int(pick("sleep_perf_pct", "sleep performance %"), "sleep_perf_pct", minimum=0, maximum=100)
        sleep_onset = _parse_optional_clock(pick("sleep_onset", "sleep onset", "bedtime"), "sleep_onset")
        wake_onset = _parse_optional_clock(pick("wake_onset", "wake onset", "waketime"), "wake_onset")
        sleep_consistency_pct = _parse_optional_int(
            pick("sleep_consistency_pct", "sleep consistency %"),
            "sleep_consistency_pct",
            minimum=0,
            maximum=100,
        )

        has_metric_data = any(
            v is not None
            for v in (
                weight_lbs,
                body_fat_pct,
                sleep_hours,
                steps,
                recovery_pct,
                hrv_ms,
                rhr_bpm,
                sleep_perf_pct,
                sleep_consistency_pct,
            )
        )
        has_workout_data = (
            duration_min > 0
            or calories > 0
            or sets is not None
            or reps is not None
            or load_lbs is not None
            or distance_mi is not None
        )

        raw_kind = str(pick("entry_kind", "kind") or "").strip().lower()
        raw_cat = str(pick("category", "type") or "").strip().lower()

        if raw_kind in VALID_ENTRY_KINDS:
            entry_kind = raw_kind
        elif has_workout_data and has_metric_data:
            entry_kind = "both"
        elif has_metric_data and not has_workout_data and (
            not activity or raw_cat in ("metrics", "metric", "body", "weigh-in")
            or any(word in activity.lower() for word in _METRIC_HINT_WORDS)
        ):
            entry_kind = "metric"
        elif has_workout_data or activity:
            entry_kind = "both" if has_metric_data else "workout"
        else:
            entry_kind = "metric"

        if entry_kind == "metric" and not activity:
            activity = "Daily Check-In"
        if not activity:
            raise ValueError("Activity is required")

        category = infer_category(activity, raw_cat if raw_cat else ("metrics" if entry_kind == "metric" else ""))
        notes = str(pick("notes", "note", "comment") or "").strip()[:240]
        source = str(pick("source") or default_source).strip().lower()
        if source not in VALID_FIT_SOURCES:
            source = default_source

        return cls(
            log_date=log_date,
            activity=activity,
            entry_kind=entry_kind,
            category=category,
            duration_min=duration_min,
            calories=calories,
            sets=sets,
            reps=reps,
            load_lbs=load_lbs,
            distance_mi=distance_mi,
            weight_lbs=weight_lbs,
            body_fat_pct=body_fat_pct,
            sleep_hours=sleep_hours,
            steps=steps,
            recovery_pct=recovery_pct,
            hrv_ms=hrv_ms,
            rhr_bpm=rhr_bpm,
            strain=strain,
            avg_hr=avg_hr,
            max_hr=max_hr,
            sleep_perf_pct=sleep_perf_pct,
            sleep_onset=sleep_onset,
            wake_onset=wake_onset,
            sleep_consistency_pct=sleep_consistency_pct,
            notes=notes,
            source=source,
        )

    def is_workout(self):
        return self.entry_kind in ("workout", "both")

    def to_dict(self):
        return asdict(self)


@dataclass
class FitGoals:
    """User targets for weekly training and daily biometric baselines."""

    weekly_minutes_goal: int = 150
    weekly_workouts_goal: int = 4
    weekly_strength_goal: int = 3
    daily_steps_goal: int = 8000
    daily_calories_goal: int = 400
    daily_sleep_goal: float = 7.5
    target_bedtime: str = "00:00"
    target_weight_lbs: float | None = None
    updated_utc: str = ""

    @classmethod
    def from_payload(cls, payload, existing=None):
        if not isinstance(payload, dict):
            raise ValueError("Goals payload must be an object")
        base = existing or cls()
        wk_min = _parse_optional_int(payload.get("weekly_minutes_goal", base.weekly_minutes_goal), "weekly_minutes_goal", minimum=10, maximum=3000)
        wk_cnt = _parse_optional_int(payload.get("weekly_workouts_goal", base.weekly_workouts_goal), "weekly_workouts_goal", minimum=1, maximum=28)
        wk_str = _parse_optional_int(payload.get("weekly_strength_goal", base.weekly_strength_goal), "weekly_strength_goal", minimum=1, maximum=14)
        steps = _parse_optional_int(payload.get("daily_steps_goal", base.daily_steps_goal), "daily_steps_goal", minimum=500, maximum=100_000)
        cal = _parse_optional_int(payload.get("daily_calories_goal", base.daily_calories_goal), "daily_calories_goal", minimum=50, maximum=15_000)
        sleep = _parse_optional_float(payload.get("daily_sleep_goal", base.daily_sleep_goal), "daily_sleep_goal", minimum=1.0, maximum=16.0, decimals=2)
        if "target_bedtime" in payload:
            raw_bed = payload.get("target_bedtime")
            bedtime = _parse_optional_clock(raw_bed, "target_bedtime") or "00:00"
        else:
            bedtime = base.target_bedtime or "00:00"
        if "target_weight_lbs" in payload:
            target_wt = _parse_optional_float(payload.get("target_weight_lbs"), "target_weight_lbs", minimum=50.0, maximum=700.0, decimals=1)
        else:
            target_wt = base.target_weight_lbs
        return cls(
            weekly_minutes_goal=wk_min if wk_min is not None else base.weekly_minutes_goal,
            weekly_workouts_goal=wk_cnt if wk_cnt is not None else base.weekly_workouts_goal,
            weekly_strength_goal=wk_str if wk_str is not None else base.weekly_strength_goal,
            daily_steps_goal=steps if steps is not None else base.daily_steps_goal,
            daily_calories_goal=cal if cal is not None else base.daily_calories_goal,
            daily_sleep_goal=sleep if sleep is not None else base.daily_sleep_goal,
            target_bedtime=bedtime,
            target_weight_lbs=target_wt,
            updated_utc=_utc_now_iso(),
        )

    def to_dict(self):
        return asdict(self)


class FitImporter:
    """Parses CSV, JSON, and Apple Health export payloads into FitEntry objects."""

    @classmethod
    def parse(cls, *, fmt="auto", content="", entries=None):
        if entries is not None:
            if not isinstance(entries, list):
                raise ValueError("entries must be a JSON list")
            return [FitEntry.from_payload(item, default_source="json") for item in entries]

        mode = str(fmt or "auto").strip().lower()
        if mode in ("zip", "whoop_zip"):
            raw_bytes = content if isinstance(content, (bytes, bytearray)) else base64.b64decode(content)
            return cls.parse_whoop_zip(raw_bytes)

        text = str(content or "").lstrip("\ufeff").strip()
        if not text:
            raise ValueError("Import payload is empty")

        if mode == "auto":
            if text.startswith("{") or text.startswith("["):
                mode = "json"
            elif text.startswith("<"):
                mode = "apple_health"
            else:
                mode = "csv"

        if mode == "json":
            return cls._parse_json(text)
        if mode == "apple_health":
            return cls._parse_apple_health(text)
        if mode in ("csv", "whoop"):
            return cls._parse_csv(text)
        raise ValueError(f"Unsupported import format: {fmt}")

    @classmethod
    def parse_whoop_zip(cls, zip_bytes):
        """Parse an official WHOOP export ZIP archive into FitEntry objects."""
        if not zip_bytes:
            raise ValueError("Empty ZIP archive")
        try:
            zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
        except zipfile.BadZipFile as exc:
            raise ValueError("Invalid ZIP file") from exc
        files = {}
        total_uncompressed = 0
        with zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                name = Path(info.filename).name.lower()
                if name not in ("workouts.csv", "physiological_cycles.csv", "sleeps.csv", "journal_entries.csv"):
                    continue
                total_uncompressed += info.file_size
                if total_uncompressed > 16 * 1024 * 1024:
                    raise ValueError("WHOOP archive exceeds 16 MB safety limit")
                files[name] = zf.read(info).decode("utf-8-sig", errors="replace")
        if not files:
            raise ValueError("No WHOOP CSV files (workouts.csv, physiological_cycles.csv, sleeps.csv) found in ZIP")
        return cls.parse_whoop_bundle(files)

    @classmethod
    def parse_whoop_directory(cls, dir_path):
        """Parse an unzipped WHOOP export directory into FitEntry objects."""
        folder = Path(dir_path)
        files = {}
        for name in ("workouts.csv", "physiological_cycles.csv", "sleeps.csv", "journal_entries.csv"):
            fp = folder / name
            if fp.exists():
                files[name] = fp.read_text(encoding="utf-8-sig")
        if not files:
            raise ValueError(f"No WHOOP CSV files found in {folder}")
        return cls.parse_whoop_bundle(files)

    @classmethod
    def parse_whoop_bundle(cls, files):
        """Merge WHOOP workouts, cycles, naps, and journal tags into FitEntry objects."""
        journal_by_cycle = defaultdict(list)
        if "journal_entries.csv" in files:
            for row in csv.DictReader(io.StringIO(files["journal_entries.csv"])):
                if str(row.get("Answered yes") or "").strip().lower() == "true":
                    cyc = (row.get("Cycle start time") or "").strip()
                    q = (row.get("Question text") or "").strip().rstrip("?")
                    if cyc and q:
                        short = q.split("(", 1)[0].strip()
                        if len(short) > 28:
                            short = short[:27].rstrip() + "…"
                        journal_by_cycle[cyc].append(short)

        entries = []
        if "workouts.csv" in files:
            entries.extend(cls._parse_whoop_workout_rows(csv.DictReader(io.StringIO(files["workouts.csv"]))))
        has_cycles = "physiological_cycles.csv" in files
        if has_cycles:
            entries.extend(
                cls._parse_whoop_cycle_rows(
                    csv.DictReader(io.StringIO(files["physiological_cycles.csv"])),
                    journal_by_cycle=journal_by_cycle,
                )
            )
        if "sleeps.csv" in files:
            entries.extend(
                cls._parse_whoop_sleep_rows(
                    csv.DictReader(io.StringIO(files["sleeps.csv"])),
                    naps_only=has_cycles,
                )
            )
        if not entries:
            raise ValueError("No valid WHOOP records found")
        return entries

    @classmethod
    def _parse_whoop_workout_rows(cls, rows):
        entries = []
        for row in rows:
            start_ts = (row.get("Workout start time") or row.get("Cycle start time") or "").strip()
            end_ts = (row.get("Workout end time") or "").strip()
            if not start_ts:
                continue
            activity = row.get("Activity name") or "Workout"
            z4 = _parse_optional_int(row.get("HR Zone 4 %"), "z4", minimum=0, maximum=100) or 0
            z5 = _parse_optional_int(row.get("HR Zone 5 %"), "z5", minimum=0, maximum=100) or 0
            note_parts = []
            if len(start_ts) >= 16 and len(end_ts) >= 16:
                note_parts.append(f"{start_ts[11:16]}-{end_ts[11:16]}")
            if z4 + z5 > 0:
                note_parts.append(f"Z4-5 {z4 + z5}%")
            entries.append(FitEntry.from_payload({
                "log_date": start_ts,
                "entry_kind": "workout",
                "activity": activity,
                "duration_min": row.get("Duration (min)") or 0,
                "calories": row.get("Energy burned (cal)") or 0,
                "strain": row.get("Activity Strain"),
                "avg_hr": row.get("Average HR (bpm)"),
                "max_hr": row.get("Max HR (bpm)"),
                "notes": " · ".join(note_parts),
                "source": "whoop",
            }, default_source="whoop"))
        return entries

    @classmethod
    def _parse_whoop_cycle_rows(cls, rows, *, journal_by_cycle=None):
        entries = []
        for row in rows:
            rec = row.get("Recovery score %")
            hrv = row.get("Heart rate variability (ms)")
            rhr = row.get("Resting heart rate (bpm)")
            strain = row.get("Day Strain")
            asleep_min = row.get("Asleep duration (min)")
            if not any((rec, hrv, rhr, strain, asleep_min)):
                continue
            cycle_start = (row.get("Cycle start time") or "").strip()
            date_src = (row.get("Wake onset") or cycle_start).strip()
            if not date_src:
                continue
            note_parts = []
            if row.get("Energy burned (cal)"):
                note_parts.append(f"Day {row['Energy burned (cal)']} cal")
            if row.get("Blood oxygen %"):
                note_parts.append(f"SpO2 {row['Blood oxygen %']}%")
            if row.get("Skin temp (celsius)"):
                note_parts.append(f"{row['Skin temp (celsius)']}C")
            if row.get("Sleep efficiency %"):
                note_parts.append(f"Eff {row['Sleep efficiency %']}%")
            tags = (journal_by_cycle or {}).get(cycle_start) or []
            if tags:
                note_parts.append("Tags: " + ", ".join(tags[:4]))
            entries.append(FitEntry.from_payload({
                "log_date": date_src,
                "entry_kind": "metric",
                "category": "metrics",
                "activity": "WHOOP Daily Cycle",
                "duration_min": 0,
                "calories": 0,
                "sleep_min": asleep_min,
                "sleep_perf_pct": row.get("Sleep performance %"),
                "sleep_onset": row.get("Sleep onset"),
                "wake_onset": row.get("Wake onset"),
                "sleep_consistency_pct": row.get("Sleep consistency %"),
                "recovery_pct": rec,
                "hrv_ms": hrv,
                "rhr_bpm": rhr,
                "strain": strain,
                "avg_hr": row.get("Average HR (bpm)"),
                "max_hr": row.get("Max HR (bpm)"),
                "notes": " · ".join(note_parts),
                "source": "whoop",
            }, default_source="whoop"))
        return entries

    @classmethod
    def _parse_whoop_sleep_rows(cls, rows, *, naps_only=False):
        entries = []
        for row in rows:
            is_nap = str(row.get("Nap") or "").strip().lower() == "true"
            if naps_only and not is_nap:
                continue
            asleep_min = row.get("Asleep duration (min)")
            if not asleep_min:
                continue
            date_src = (row.get("Wake onset") or row.get("Sleep onset") or row.get("Cycle start time") or "").strip()
            if not date_src:
                continue
            note_parts = []
            if row.get("Sleep efficiency %"):
                note_parts.append(f"Eff {row['Sleep efficiency %']}%")
            if row.get("REM duration (min)") or row.get("Deep (SWS) duration (min)"):
                note_parts.append(
                    f"REM {row.get('REM duration (min)') or 0}m · Deep {row.get('Deep (SWS) duration (min)') or 0}m"
                )
            entries.append(FitEntry.from_payload({
                "log_date": date_src,
                "entry_kind": "metric",
                "category": "metrics",
                "activity": "WHOOP Nap" if is_nap else "WHOOP Sleep",
                "duration_min": 0,
                "calories": 0,
                "sleep_min": asleep_min,
                "sleep_perf_pct": row.get("Sleep performance %"),
                "sleep_onset": "" if is_nap else row.get("Sleep onset"),
                "wake_onset": "" if is_nap else row.get("Wake onset"),
                "sleep_consistency_pct": None if is_nap else row.get("Sleep consistency %"),
                "notes": " · ".join(note_parts),
                "source": "whoop",
            }, default_source="whoop"))
        return entries

    @classmethod
    def _parse_json(cls, text):
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ValueError("Invalid JSON import content") from exc

        if isinstance(data, list):
            return [FitEntry.from_payload(item, default_source="json") for item in data]
        if not isinstance(data, dict):
            raise ValueError("JSON import must be a list or object")

        # Health Auto Export schema: {"data": {"workouts": [...], "metrics": [...]}}
        if isinstance(data.get("data"), dict):
            return cls._parse_health_auto_export(data["data"])

        for key in ("entries", "fit_logs", "logs", "workouts"):
            if isinstance(data.get(key), list):
                src = "apple_health" if key == "workouts" and any("workoutActivityType" in str(x) for x in data[key][:3]) else "json"
                return [FitEntry.from_payload(item, default_source=src) for item in data[key]]
        return [FitEntry.from_payload(data, default_source="json")]

    @classmethod
    def _parse_health_auto_export(cls, data_obj):
        out = []
        for wk in data_obj.get("workouts") or []:
            if not isinstance(wk, dict):
                continue
            dur = wk.get("duration")
            # Health Auto Export often reports duration in seconds or minutes
            if isinstance(dur, (int, float)) and dur > 300:
                dur = round(dur / 60)
            active = wk.get("activeEnergyBurned")
            if isinstance(active, dict):
                active = active.get("qty")
            dist = wk.get("distance")
            if isinstance(dist, dict):
                dist = dist.get("qty")
            out.append(FitEntry.from_payload({
                "log_date": wk.get("start") or wk.get("date") or wk.get("startDate"),
                "activity": wk.get("name") or wk.get("workoutActivityType") or "Workout",
                "duration_min": dur or 0,
                "calories": active or wk.get("calories") or 0,
                "distance_mi": dist,
                "source": "apple_health",
            }, default_source="apple_health"))

        daily_metrics = defaultdict(dict)
        for metric in data_obj.get("metrics") or []:
            if not isinstance(metric, dict):
                continue
            mname = str(metric.get("name") or "").lower()
            for pt in metric.get("data") or []:
                if not isinstance(pt, dict):
                    continue
                day = normalize_log_date(pt.get("date"))
                qty = pt.get("qty") if pt.get("qty") is not None else pt.get("avg")
                if qty is None:
                    continue
                if "step" in mname:
                    daily_metrics[day]["steps"] = qty
                elif "weight" in mname or "body_mass" in mname:
                    daily_metrics[day]["weight_lbs"] = qty
                elif "body_fat" in mname:
                    daily_metrics[day]["body_fat_pct"] = qty
                elif "sleep" in mname:
                    daily_metrics[day]["sleep_hours"] = pt.get("asleep", qty)
        for day, fields in sorted(daily_metrics.items()):
            fields["log_date"] = day
            fields["entry_kind"] = "metric"
            fields["activity"] = "Apple Health Daily"
            fields["source"] = "apple_health"
            out.append(FitEntry.from_payload(fields, default_source="apple_health"))
        if not out:
            raise ValueError("No workouts or metrics found in Health JSON payload")
        return out

    @classmethod
    def _parse_apple_health(cls, text):
        if text.startswith("{") or text.startswith("["):
            return cls._parse_json(text)
        if not text.startswith("<"):
            return cls._parse_csv(text)
        upper_head = text[:2048].upper()
        if "<!DOCTYPE" in upper_head or "<!ENTITY" in upper_head:
            raise ValueError("XML declarations/entities are not permitted")
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            raise ValueError("Invalid Apple Health XML snippet") from exc

        entries = []
        daily_metrics = defaultdict(dict)
        nodes = [root] if root.tag in ("Workout", "Record") else list(root.iter())
        for el in nodes:
            if el.tag == "Workout":
                dur_raw = el.attrib.get("duration") or "0"
                dur_unit = (el.attrib.get("durationUnit") or "min").lower()
                try:
                    dur_val = float(dur_raw)
                    dur_min = round(dur_val / 60.0) if dur_unit.startswith("s") else round(dur_val)
                except ValueError:
                    dur_min = 0
                dist_raw = el.attrib.get("totalDistance")
                dist_unit = (el.attrib.get("totalDistanceUnit") or "mi").lower()
                dist_mi = None
                if dist_raw not in (None, ""):
                    try:
                        d_val = float(dist_raw)
                        dist_mi = round(d_val * 0.621371, 2) if "km" in dist_unit else round(d_val, 2)
                    except ValueError:
                        dist_mi = None
                entries.append(FitEntry.from_payload({
                    "log_date": el.attrib.get("startDate") or el.attrib.get("creationDate"),
                    "activity": el.attrib.get("workoutActivityType") or "Workout",
                    "duration_min": dur_min,
                    "calories": el.attrib.get("totalEnergyBurned") or 0,
                    "distance_mi": dist_mi,
                    "source": "apple_health",
                }, default_source="apple_health"))
            elif el.tag == "Record":
                rtype = el.attrib.get("type", "")
                val = el.attrib.get("value")
                unit = (el.attrib.get("unit") or "").lower()
                day = normalize_log_date(el.attrib.get("startDate") or el.attrib.get("endDate"))
                if rtype == "HKQuantityTypeIdentifierBodyMass" and val:
                    if unit == "kg":
                        daily_metrics[day]["weight_kg"] = val
                    else:
                        daily_metrics[day]["weight_lbs"] = val
                elif rtype == "HKQuantityTypeIdentifierBodyFatPercentage" and val:
                    try:
                        pct = float(val)
                        daily_metrics[day]["body_fat_pct"] = round(pct * 100, 1) if pct <= 1.0 else round(pct, 1)
                    except ValueError:
                        pass
                elif rtype == "HKQuantityTypeIdentifierStepCount" and val:
                    try:
                        prev = int(daily_metrics[day].get("steps") or 0)
                        daily_metrics[day]["steps"] = prev + int(round(float(val)))
                    except ValueError:
                        pass
        for day, fields in sorted(daily_metrics.items()):
            fields["log_date"] = day
            fields["entry_kind"] = "metric"
            fields["activity"] = "Apple Health Daily"
            fields["source"] = "apple_health"
            entries.append(FitEntry.from_payload(fields, default_source="apple_health"))
        if not entries:
            raise ValueError("No Workout or Record elements found in Apple Health XML")
        return entries

    @classmethod
    def _parse_csv(cls, text):
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise ValueError("CSV import requires a header row")
        headers = {h.strip() for h in reader.fieldnames if h}
        if "Activity name" in headers and ("Activity Strain" in headers or "Workout start time" in headers):
            entries = cls._parse_whoop_workout_rows(reader)
        elif "Recovery score %" in headers or "Day Strain" in headers:
            entries = cls._parse_whoop_cycle_rows(reader)
        elif "Sleep onset" in headers and "Nap" in headers:
            entries = cls._parse_whoop_sleep_rows(reader)
        else:
            entries = []
            for idx, row in enumerate(reader, start=2):
                if not any(str(v or "").strip() for v in row.values()):
                    continue
                try:
                    entries.append(FitEntry.from_payload(row, default_source="csv"))
                except ValueError as exc:
                    raise ValueError(f"CSV row {idx}: {exc}") from exc
        if not entries:
            raise ValueError("CSV contained no valid fitness rows")
        return entries


class FitExporter:
    """Serializes fit_logs rows into a re-importable RFC-4180 CSV document."""

    COLUMNS = (
        "log_date",
        "entry_kind",
        "category",
        "activity",
        "sets",
        "reps",
        "load_lbs",
        "distance_mi",
        "duration_min",
        "calories",
        "weight_lbs",
        "body_fat_pct",
        "sleep_hours",
        "steps",
        "recovery_pct",
        "hrv_ms",
        "rhr_bpm",
        "strain",
        "avg_hr",
        "max_hr",
        "sleep_perf_pct",
        "sleep_onset",
        "wake_onset",
        "sleep_consistency_pct",
        "notes",
        "source",
    )

    @classmethod
    def to_csv(cls, rows):
        buf = io.StringIO(newline="")
        writer = csv.writer(buf)
        writer.writerow(cls.COLUMNS)
        for row in rows:
            writer.writerow(["" if row.get(col) is None else row.get(col) for col in cls.COLUMNS])
        return buf.getvalue()


class FitAnalytics:
    """Server-side analytics engine for workouts, streaks, goals, and rolling body metrics."""

    @classmethod
    def compute_summary(cls, rows, goals, *, as_of_date=None):
        today = as_of_date or datetime.now(timezone.utc).date()
        if isinstance(goals, FitGoals):
            goals_obj = goals
        else:
            goals_obj = FitGoals.from_payload(goals or {})

        week_start = today - timedelta(days=today.weekday())
        week_end = week_start + timedelta(days=6)
        d7_start = today - timedelta(days=6)
        d30_start = today - timedelta(days=29)

        workout_rows = []
        daily_weight = {}
        daily_weight_id = {}
        daily_weight_notes = {}
        daily_body_fat = {}
        daily_sleep = {}
        daily_steps = {}
        daily_calories = defaultdict(int)
        daily_recovery = {}
        daily_hrv = {}
        daily_rhr = {}
        daily_strain = {}
        daily_sleep_perf = {}
        daily_sleep_onset = {}
        daily_wake_onset = {}
        daily_sleep_consistency = {}
        workout_dates = set()
        category_minutes_30d = defaultdict(int)
        category_sessions_30d = defaultdict(int)
        activity_stats_30d = {}
        unlabeled_other_sessions = 0
        unlabeled_other_minutes = 0
        d90_start = today - timedelta(days=89)

        # Process oldest -> newest so latest entry per day wins for weight/body_fat/biometrics.
        ordered = sorted(rows, key=lambda r: (str(r.get("log_date") or ""), int(r.get("id") or 0)))
        for r in ordered:
            try:
                d = date.fromisoformat(str(r.get("log_date") or "")[:10])
            except ValueError:
                continue
            kind = str(r.get("entry_kind") or "workout").lower()
            dur = int(r.get("duration_min") or 0)
            cal = int(r.get("calories") or 0)
            dist = r.get("distance_mi")
            sets_v = r.get("sets")
            reps_v = r.get("reps")
            cat = infer_category(r.get("activity") or "", r.get("category") or "")
            is_wk = kind in ("workout", "both") and (
                dur > 0 or cal > 0 or sets_v is not None or reps_v is not None or dist is not None or cat != "metrics"
            )
            if is_wk:
                workout_rows.append((d, r, cat))
                if d <= today:
                    workout_dates.add(d)
                if d30_start <= d <= today:
                    category_minutes_30d[cat] += dur
                    category_sessions_30d[cat] += 1
                    act_name = str(r.get("activity") or "Workout").strip() or "Workout"
                    if act_name.lower() == "activity":
                        unlabeled_other_sessions += 1
                        unlabeled_other_minutes += dur
                    else:
                        akey = (act_name, cat)
                        st_entry = activity_stats_30d.get(akey)
                        if st_entry is None:
                            st_entry = {"activity": act_name, "category": cat, "sessions": 0, "minutes": 0, "calories": 0}
                            activity_stats_30d[akey] = st_entry
                        st_entry["sessions"] += 1
                        st_entry["minutes"] += dur
                        st_entry["calories"] += cal

            is_nap = "nap" in str(r.get("activity") or "").lower()
            if r.get("weight_lbs") is not None:
                daily_weight[d] = float(r["weight_lbs"])
                daily_weight_id[d] = r.get("id")
                daily_weight_notes[d] = str(r.get("notes") or "")
            if r.get("body_fat_pct") is not None:
                daily_body_fat[d] = float(r["body_fat_pct"])
            if r.get("sleep_hours") is not None:
                if is_nap:
                    daily_sleep[d] = round(daily_sleep.get(d, 0.0) + float(r["sleep_hours"]), 2)
                else:
                    daily_sleep[d] = max(daily_sleep.get(d, 0.0), float(r["sleep_hours"]))
            if r.get("steps") is not None:
                daily_steps[d] = max(daily_steps.get(d, 0), int(r["steps"]))
            if cal > 0:
                daily_calories[d] += cal
            if r.get("recovery_pct") is not None:
                daily_recovery[d] = int(r["recovery_pct"])
            if r.get("hrv_ms") is not None:
                daily_hrv[d] = float(r["hrv_ms"])
            if r.get("rhr_bpm") is not None:
                daily_rhr[d] = int(r["rhr_bpm"])
            if r.get("strain") is not None and kind == "metric":
                daily_strain[d] = max(daily_strain.get(d, 0.0), float(r["strain"]))
            if r.get("sleep_perf_pct") is not None:
                daily_sleep_perf[d] = int(r["sleep_perf_pct"])
            if not is_nap:
                if r.get("sleep_onset"):
                    daily_sleep_onset[d] = str(r["sleep_onset"])
                if r.get("wake_onset"):
                    daily_wake_onset[d] = str(r["wake_onset"])
                if r.get("sleep_consistency_pct") is not None:
                    daily_sleep_consistency[d] = int(r["sleep_consistency_pct"])

        def sum_window(start_d, end_d):
            w_cnt = 0
            w_min = 0
            w_cal = 0
            w_dist = 0.0
            for d, r, _ in workout_rows:
                if start_d <= d <= end_d:
                    w_cnt += 1
                    w_min += int(r.get("duration_min") or 0)
                    w_cal += int(r.get("calories") or 0)
                    w_dist += float(r.get("distance_mi") or 0.0)
            return w_cnt, w_min, w_cal, round(w_dist, 2)

        wk_cnt, wk_min, wk_cal, wk_dist = sum_window(week_start, week_end)
        d7_cnt, d7_min, d7_cal, d7_dist = sum_window(d7_start, today)
        d30_cnt, d30_min, d30_cal, d30_dist = sum_window(d30_start, today)
        wk_strength = sum(1 for d, _, cat in workout_rows if week_start <= d <= week_end and cat == "strength")
        d30_strength = sum(1 for d, _, cat in workout_rows if d30_start <= d <= today and cat == "strength")

        # Streaks
        cur_streak = 0
        cursor = today if today in workout_dates else (today - timedelta(days=1))
        while cursor in workout_dates:
            cur_streak += 1
            cursor -= timedelta(days=1)

        longest_streak = 0
        if workout_dates:
            sorted_days = sorted(workout_dates)
            run_len = 0
            prev_day = None
            for d in sorted_days:
                run_len = run_len + 1 if prev_day and (d - prev_day).days == 1 else 1
                longest_streak = max(longest_streak, run_len)
                prev_day = d

        # Weight trend & rolling 7-day average
        weight_days = sorted(daily_weight.items())
        latest_wt = weight_days[-1][1] if weight_days else None
        latest_wt_date = weight_days[-1][0].isoformat() if weight_days else None
        latest_bf = sorted(daily_body_fat.items())[-1][1] if daily_body_fat else None

        def _weight_delta(days_back):
            if len(weight_days) < 2:
                return None
            ref_cutoff = weight_days[-1][0] - timedelta(days=days_back)
            prior = [wt for d, wt in weight_days[:-1] if d <= ref_cutoff]
            if prior:
                return round(weight_days[-1][1] - prior[-1], 1)
            # Fall back to earliest point inside the window if multiple entries exist
            in_win = [wt for d, wt in weight_days[:-1] if d > ref_cutoff]
            if in_win:
                return round(weight_days[-1][1] - in_win[0], 1)
            return None

        weight_delta_7d = _weight_delta(7)
        weight_delta_30d = _weight_delta(30)
        weight_to_goal = (
            round(latest_wt - goals_obj.target_weight_lbs, 1)
            if latest_wt is not None and goals_obj.target_weight_lbs is not None
            else None
        )

        weight_series = []
        for idx, (d, wt) in enumerate(weight_days):
            win_start = d - timedelta(days=6)
            win_vals = [w for wd, w in weight_days[: idx + 1] if wd >= win_start]
            rolling = round(sum(win_vals) / len(win_vals), 1)
            gap_days = (d - weight_days[idx - 1][0]).days if idx > 0 else 0
            weight_series.append({
                "id": daily_weight_id.get(d),
                "date": d.isoformat(),
                "weight_lbs": round(wt, 1),
                "rolling_lbs": rolling,
                "gap_days": gap_days,
                "notes": daily_weight_notes.get(d, ""),
            })

        # Sleep, schedule consistency & steps averages (7d and 30d)
        sleep_7 = [v for d, v in daily_sleep.items() if d7_start <= d <= today]
        sleep_30 = [v for d, v in daily_sleep.items() if d30_start <= d <= today]
        steps_7 = [v for d, v in daily_steps.items() if d7_start <= d <= today]
        steps_30 = [v for d, v in daily_steps.items() if d30_start <= d <= today]
        cons_7 = [v for d, v in daily_sleep_consistency.items() if d7_start <= d <= today]
        cons_30 = [v for d, v in daily_sleep_consistency.items() if d30_start <= d <= today]

        def _avg_clock(clock_map, start_d, end_d, *, bedtime_wrap=False):
            vals = [
                _clock_to_minutes(v, bedtime_wrap=bedtime_wrap)
                for d, v in clock_map.items()
                if start_d <= d <= end_d and v
            ]
            return _minutes_to_hhmm(sum(vals) / len(vals)) if vals else None

        avg_sleep_7d = round(sum(sleep_7) / len(sleep_7), 2) if sleep_7 else None
        avg_sleep_30d = round(sum(sleep_30) / len(sleep_30), 2) if sleep_30 else None
        avg_steps_7d = round(sum(steps_7) / len(steps_7)) if steps_7 else None
        avg_steps_30d = round(sum(steps_30) / len(steps_30)) if steps_30 else None
        avg_sleep_consistency_7d = round(sum(cons_7) / len(cons_7)) if cons_7 else None
        avg_sleep_consistency_30d = round(sum(cons_30) / len(cons_30)) if cons_30 else None
        avg_bedtime_7d = _avg_clock(daily_sleep_onset, d7_start, today, bedtime_wrap=True)
        avg_bedtime_30d = _avg_clock(daily_sleep_onset, d30_start, today, bedtime_wrap=True)
        avg_wake_7d = _avg_clock(daily_wake_onset, d7_start, today, bedtime_wrap=False)
        avg_wake_30d = _avg_clock(daily_wake_onset, d30_start, today, bedtime_wrap=False)
        latest_sleep_onset = daily_sleep_onset[sorted(daily_sleep_onset)[-1]] if daily_sleep_onset else None
        latest_wake_onset = daily_wake_onset[sorted(daily_wake_onset)[-1]] if daily_wake_onset else None
        bedtime_drift_min = (
            _clock_to_minutes(avg_bedtime_7d, bedtime_wrap=True)
            - _clock_to_minutes(goals_obj.target_bedtime or "00:00", bedtime_wrap=True)
            if avg_bedtime_7d
            else None
        )

        # WHOOP Recovery, HRV, RHR, Strain & Sleep Performance analytics
        rec_days = sorted(daily_recovery.items())
        hrv_days = sorted(daily_hrv.items())
        rhr_days = sorted(daily_rhr.items())
        strain_days = sorted(daily_strain.items())
        sp_7 = [v for d, v in daily_sleep_perf.items() if d7_start <= d <= today]
        hrv_7 = [v for d, v in daily_hrv.items() if d7_start <= d <= today]
        hrv_30 = [v for d, v in daily_hrv.items() if d30_start <= d <= today]
        rhr_7 = [v for d, v in daily_rhr.items() if d7_start <= d <= today]
        rhr_30 = [v for d, v in daily_rhr.items() if d30_start <= d <= today]
        strain_7 = [v for d, v in daily_strain.items() if d7_start <= d <= today]
        rec_30_dates = sorted(
            d for d in (set(daily_recovery) | set(daily_strain) | set(daily_hrv))
            if d30_start <= d <= today
        )
        recovery_series = [
            {
                "date": d.isoformat(),
                "recovery_pct": daily_recovery.get(d),
                "hrv_ms": daily_hrv.get(d),
                "rhr_bpm": daily_rhr.get(d),
                "strain": daily_strain.get(d),
                "sleep_hours": daily_sleep.get(d),
                "sleep_onset": daily_sleep_onset.get(d, ""),
                "wake_onset": daily_wake_onset.get(d, ""),
                "sleep_consistency_pct": daily_sleep_consistency.get(d),
            }
            for d in rec_30_dates[-30:]
        ]

        # Last 8 ISO weeks active minutes chart series
        weekly_minutes_series = []
        for offset in range(7, -1, -1):
            ws = week_start - timedelta(weeks=offset)
            we = ws + timedelta(days=6)
            cnt, mins, cals, _ = sum_window(ws, we)
            weekly_minutes_series.append({
                "week_start": ws.isoformat(),
                "label": ws.strftime("%m/%d"),
                "minutes": mins,
                "workouts": cnt,
                "calories": cals,
                "goal_minutes": goals_obj.weekly_minutes_goal,
            })

        wk_goal_pct = round((wk_min / goals_obj.weekly_minutes_goal) * 100, 1) if goals_obj.weekly_minutes_goal else 0.0
        wk_sessions_pct = round((wk_cnt / goals_obj.weekly_workouts_goal) * 100, 1) if goals_obj.weekly_workouts_goal else 0.0
        wk_strength_pct = round((wk_strength / goals_obj.weekly_strength_goal) * 100, 1) if goals_obj.weekly_strength_goal else 0.0
        sleep_goal_pct = round((avg_sleep_7d / goals_obj.daily_sleep_goal) * 100, 1) if (avg_sleep_7d is not None and goals_obj.daily_sleep_goal) else None
        steps_goal_pct = round((avg_steps_7d / goals_obj.daily_steps_goal) * 100, 1) if (avg_steps_7d is not None and goals_obj.daily_steps_goal) else None

        latest_workout_row = workout_rows[-1][1] if workout_rows else None
        latest_workout = None
        if latest_workout_row:
            latest_workout = {
                "id": latest_workout_row.get("id"),
                "log_date": latest_workout_row.get("log_date"),
                "activity": latest_workout_row.get("activity"),
                "category": latest_workout_row.get("category") or "other",
                "duration_min": int(latest_workout_row.get("duration_min") or 0),
                "calories": int(latest_workout_row.get("calories") or 0),
                "sets": latest_workout_row.get("sets"),
                "reps": latest_workout_row.get("reps"),
                "load_lbs": latest_workout_row.get("load_lbs"),
                "distance_mi": latest_workout_row.get("distance_mi"),
            }

        cat_total_30d = sum(category_minutes_30d.values())
        category_breakdown = [
            {
                "category": cat,
                "sessions": category_sessions_30d[cat],
                "minutes": mins,
                "pct": round((mins / cat_total_30d) * 100, 1) if cat_total_30d else 0.0,
            }
            for cat, mins in sorted(category_minutes_30d.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        activity_breakdown = [
            {
                **item,
                "pct": round((item["minutes"] / cat_total_30d) * 100, 1) if cat_total_30d else 0.0,
            }
            for item in sorted(activity_stats_30d.values(), key=lambda it: (-it["minutes"], -it["sessions"], it["activity"]))
        ]
        unlabeled_other = {
            "sessions": unlabeled_other_sessions,
            "minutes": unlabeled_other_minutes,
            "pct": round((unlabeled_other_minutes / cat_total_30d) * 100, 1) if cat_total_30d else 0.0,
        }

        d90_cnt, d90_min, d90_cal, _ = sum_window(d90_start, today)
        sleep_90 = [v for d, v in daily_sleep.items() if d90_start <= d <= today]
        hrv_90 = [v for d, v in daily_hrv.items() if d90_start <= d <= today]
        rhr_90 = [v for d, v in daily_rhr.items() if d90_start <= d <= today]
        strain_90 = [v for d, v in daily_strain.items() if d90_start <= d <= today]
        active_days_90 = max(1, min(90, (today - min((d for d, _, _ in workout_rows), default=today)).days + 1)) if workout_rows else 90
        weeks_90 = max(1.0, active_days_90 / 7.0)
        baseline_90d = {
            "workouts_per_week": round(d90_cnt / weeks_90, 1) if d90_cnt else 0.0,
            "minutes_per_week": round(d90_min / weeks_90) if d90_min else 0,
            "calories_per_day": round(d90_cal / active_days_90) if d90_cal else 0,
            "avg_sleep_hours": round(sum(sleep_90) / len(sleep_90), 2) if sleep_90 else None,
            "avg_hrv_ms": round(sum(hrv_90) / len(hrv_90), 1) if hrv_90 else None,
            "avg_rhr_bpm": round(sum(rhr_90) / len(rhr_90), 1) if rhr_90 else None,
            "avg_strain": round(sum(strain_90) / len(strain_90), 1) if strain_90 else None,
        }

        return {
            "as_of_date": today.isoformat(),
            "week_start": week_start.isoformat(),
            "week_end": week_end.isoformat(),
            "week_workouts": wk_cnt,
            "week_strength_workouts": wk_strength,
            "week_minutes": wk_min,
            "week_calories": wk_cal,
            "week_distance_mi": wk_dist,
            "week_goal_pct": wk_goal_pct,
            "week_sessions_pct": wk_sessions_pct,
            "week_strength_pct": wk_strength_pct,
            "d7_workouts": d7_cnt,
            "d7_minutes": d7_min,
            "d7_calories": d7_cal,
            "d7_distance_mi": d7_dist,
            "d30_workouts": d30_cnt,
            "d30_strength_workouts": d30_strength,
            "d30_minutes": d30_min,
            "d30_calories": d30_cal,
            "d30_distance_mi": d30_dist,
            "total_entries": len(ordered),
            "total_workouts": len(workout_rows),
            "current_streak_days": cur_streak,
            "longest_streak_days": longest_streak,
            "latest_weight_lbs": latest_wt,
            "latest_weight_date": latest_wt_date,
            "latest_body_fat_pct": latest_bf,
            "weight_delta_7d": weight_delta_7d,
            "weight_delta_30d": weight_delta_30d,
            "weight_to_goal_lbs": weight_to_goal,
            "avg_sleep_7d": avg_sleep_7d,
            "avg_sleep_30d": avg_sleep_30d,
            "avg_bedtime_7d": avg_bedtime_7d,
            "avg_bedtime_30d": avg_bedtime_30d,
            "avg_wake_7d": avg_wake_7d,
            "avg_wake_30d": avg_wake_30d,
            "latest_sleep_onset": latest_sleep_onset,
            "latest_wake_onset": latest_wake_onset,
            "avg_sleep_consistency_7d": avg_sleep_consistency_7d,
            "avg_sleep_consistency_30d": avg_sleep_consistency_30d,
            "bedtime_drift_min": bedtime_drift_min,
            "avg_steps_7d": avg_steps_7d,
            "avg_steps_30d": avg_steps_30d,
            "sleep_goal_pct": sleep_goal_pct,
            "steps_goal_pct": steps_goal_pct,
            "today_steps": daily_steps.get(today),
            "today_sleep_hours": daily_sleep.get(today),
            "today_calories": daily_calories.get(today, 0),
            "latest_recovery_pct": rec_days[-1][1] if rec_days else None,
            "latest_recovery_date": rec_days[-1][0].isoformat() if rec_days else None,
            "latest_hrv_ms": hrv_days[-1][1] if hrv_days else None,
            "avg_hrv_7d": round(sum(hrv_7) / len(hrv_7), 1) if hrv_7 else None,
            "avg_hrv_30d": round(sum(hrv_30) / len(hrv_30), 1) if hrv_30 else None,
            "latest_rhr_bpm": rhr_days[-1][1] if rhr_days else None,
            "avg_rhr_7d": round(sum(rhr_7) / len(rhr_7), 1) if rhr_7 else None,
            "avg_rhr_30d": round(sum(rhr_30) / len(rhr_30), 1) if rhr_30 else None,
            "latest_day_strain": strain_days[-1][1] if strain_days else None,
            "avg_strain_7d": round(sum(strain_7) / len(strain_7), 1) if strain_7 else None,
            "avg_sleep_perf_7d": round(sum(sp_7) / len(sp_7)) if sp_7 else None,
            "latest_workout": latest_workout,
            "weight_series": weight_series,
            "weekly_minutes_series": weekly_minutes_series,
            "recovery_series": recovery_series,
            "category_breakdown": category_breakdown,
            "activity_breakdown": activity_breakdown,
            "unlabeled_other": unlabeled_other,
            "baseline_90d": baseline_90d,
        }
