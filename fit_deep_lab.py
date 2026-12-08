#!/usr/bin/env python3
"""
YM // Console — Deep WHOOP + Strength Correlation Lab (`fit_deep_lab.py`).

Refactored into cohesive OOP classes (`BedtimeParser`, `FitDeepLabAnalyzer`)
composing `ym_common.HttpClient` and `ym_common.utc_now_iso()`. Pure stdlib Python.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import csv
import datetime as dt
import io
import json
import math
from pathlib import Path
import random
import re
import statistics
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ym_common import HttpClient, utc_now_iso

DEFAULT_FIT_GOALS: Dict[str, Any] = {
    "weekly_minutes": 270,
    "weekly_workouts": 5,
    "weekly_strength": 3,
    "sleep_hours": 7.75,
    "bedtime": "00:00",
    "sleep_consistency_pct": 82.0,
}
WEIGHT_GAP_THRESHOLD_DAYS = 14


def _round_opt(val: Optional[float], digits: int = 2) -> Optional[float]:
    return None if val is None else round(val, digits)


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return None if math.isnan(val) or math.isinf(val) else float(val)
    text = str(val).strip()
    if not text or text.lower() in {"none", "null", "na", "n/a", "nan", "-"}:
        return None
    try:
        num = float(text)
        return None if math.isnan(num) or math.isinf(num) else num
    except ValueError:
        return None


def _to_int(val: Any) -> Optional[int]:
    num = _to_float(val)
    return None if num is None else int(round(num))


class BedtimeParser:
    """Handles midnight-wrapping bedtime parsing ('23:30' -> -0.5h, '00:30' -> +0.5h) and formatting."""

    @staticmethod
    def parse_date(val: Any) -> Optional[dt.date]:
        if isinstance(val, dt.datetime):
            return val.date()
        if isinstance(val, dt.date):
            return val
        text = str(val or "").strip()
        if not text:
            return None
        part = text.split("T")[0].split(" ")[0]
        try:
            return dt.date.fromisoformat(part)
        except ValueError:
            for fmt in ("%Y/%m/%d", "%m/%d/%Y"):
                try:
                    return dt.datetime.strptime(part, fmt).date()
                except ValueError:
                    continue
        return None

    @staticmethod
    def to_hours_from_midnight(sleep_onset: Any) -> Optional[float]:
        if sleep_onset is None:
            return None
        if isinstance(sleep_onset, (int, float)) and not isinstance(sleep_onset, bool):
            val = float(sleep_onset)
            if math.isnan(val) or math.isinf(val):
                return None
            return val if -12.0 <= val <= 12.0 else (val - 24.0 if 12.0 < val < 24.0 else None)

        text = str(sleep_onset).strip()
        if not text or text.lower() in {"none", "null", "na", "n/a"}:
            return None
        if "T" in text:
            text = re.sub(r"(Z|[+-]\d{2}:?\d{2})$", "", text.split("T", 1)[1]).strip()
        elif " " in text and not re.search(r"(am|pm)$", text, re.IGNORECASE):
            parts = text.split(" ")
            if len(parts) >= 2 and ":" in parts[1]:
                text = parts[1]

        m12 = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(am|pm)", text, re.IGNORECASE)
        if m12:
            hour, minute, sec, mer = int(m12.group(1)), int(m12.group(2)), int(m12.group(3) or 0), m12.group(4).lower()
            if not (1 <= hour <= 12 and 0 <= minute < 60 and 0 <= sec < 60):
                return None
            hour = (0 if hour == 12 else hour) if mer == "am" else (12 if hour == 12 else hour + 12)
        else:
            m24 = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", text)
            if not m24:
                return None
            hour, minute, sec = int(m24.group(1)), int(m24.group(2)), int(m24.group(3) or 0)
            if not (0 <= hour <= 23 and 0 <= minute < 60 and 0 <= sec < 60):
                return None

        h24 = hour + minute / 60.0 + sec / 3600.0
        return h24 - 24.0 if h24 >= 12.0 else h24

    @staticmethod
    def format_offset(offset_hours: Optional[float]) -> str:
        if offset_hours is None:
            return "--:--"
        total_min = int(round((offset_hours % 24.0) * 60.0)) % (24 * 60)
        hh, mm = divmod(total_min, 60)
        return f"{hh:02d}:{mm:02d}"


def pearson_r(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    denom = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
    return None if denom <= 1e-12 else max(-1.0, min(1.0, cov / denom))


class FitDeepLabAnalyzer:
    """Encapsulates loading, sleep/strain lag correlation, gap-aware weight trends, and Deepnote export."""

    def __init__(self, rows: Sequence[Dict[str, Any]], goals: Optional[Dict[str, Any]] = None) -> None:
        self.rows = list(rows)
        self.goals = goals or DEFAULT_FIT_GOALS
        self._daily = self._extract_daily_biometrics()

    @staticmethod
    def normalize_row(raw: Dict[str, Any]) -> Dict[str, Any]:
        d = BedtimeParser.parse_date(raw.get("log_date"))
        onset = str(raw.get("sleep_onset")).strip() if raw.get("sleep_onset") not in (None, "") else None
        return {
            "log_date": d.isoformat() if d else None,
            "_date": d,
            "entry_kind": (str(raw.get("entry_kind") or "").strip().lower()) or None,
            "category": (str(raw.get("category") or "").strip().lower()) or None,
            "activity": (str(raw.get("activity") or "").strip()) or None,
            "duration_min": _to_float(raw.get("duration_min")),
            "sets": _to_int(raw.get("sets")),
            "reps": _to_int(raw.get("reps")),
            "load_lbs": _to_float(raw.get("load_lbs")),
            "weight_lbs": _to_float(raw.get("weight_lbs")),
            "sleep_hours": _to_float(raw.get("sleep_hours")),
            "recovery_pct": _to_float(raw.get("recovery_pct")),
            "hrv_ms": _to_float(raw.get("hrv_ms")),
            "rhr_bpm": _to_float(raw.get("rhr_bpm")),
            "strain": _to_float(raw.get("strain")),
            "sleep_onset": onset,
            "sleep_onset_offset_h": BedtimeParser.to_hours_from_midnight(onset),
            "sleep_consistency_pct": _to_float(raw.get("sleep_consistency_pct")),
        }

    @classmethod
    def from_source(cls, source: str, fmt: Optional[str] = None, client: HttpClient | None = None) -> "FitDeepLabAnalyzer":
        if source.startswith(("http://", "https://")):
            res = (client or HttpClient("YM-Console-FitDeepLab/1.0")).get(source)
            if not res.ok:
                raise RuntimeError(f"Failed to fetch fit logs: {res.error}")
            raw_text = res.text()
            inferred = fmt or ("csv" if "format=csv" in source.lower() or source.lower().endswith(".csv") else "json")
        else:
            path = Path(source)
            raw_text = path.read_text(encoding="utf-8")
            inferred = fmt or ("csv" if path.suffix.lower() == ".csv" else "json")

        if inferred.lower() == "csv":
            rows = [cls.normalize_row(r) for r in csv.DictReader(io.StringIO(raw_text))]
        else:
            payload = json.loads(raw_text)
            items = payload if isinstance(payload, list) else next((payload[k] for k in ("fit_logs", "logs", "rows", "data", "items") if isinstance(payload, dict) and isinstance(payload.get(k), list)), None)
            if items is None:
                raise ValueError("JSON payload does not contain a recognized list of fit_logs rows.")
            rows = [cls.normalize_row(it) for it in items if isinstance(it, dict)]
        return cls([r for r in rows if r["_date"] is not None])

    def _extract_daily_biometrics(self) -> Dict[dt.date, Dict[str, Any]]:
        buckets: Dict[dt.date, Dict[str, List[float]]] = defaultdict(lambda: defaultdict(list))
        for r in self.rows:
            d = r["_date"]
            if d is None:
                continue
            for f in ("recovery_pct", "hrv_ms", "rhr_bpm", "sleep_hours", "sleep_onset_offset_h", "sleep_consistency_pct"):
                if r.get(f) is not None:
                    buckets[d][f].append(float(r[f]))
            if r.get("strain") is not None and r.get("entry_kind") in {None, "cycle", "whoop_cycle", "daily", "sleep", "metric", "both"}:
                buckets[d]["daily_strain"].append(float(r["strain"]))
        return {
            d: {
                f: (statistics.fmean(m[f]) if m[f] else None)
                for f in ("recovery_pct", "hrv_ms", "rhr_bpm", "sleep_hours", "sleep_onset_offset_h", "sleep_consistency_pct")
            } | {"daily_strain": max(m["daily_strain"]) if m["daily_strain"] else None}
            for d, m in buckets.items()
        }

    @staticmethod
    def _pair_corr(pairs: Sequence[Tuple[float, float]]) -> Dict[str, Any]:
        return {"r": _round_opt(pearson_r([p[0] for p in pairs], [p[1] for p in pairs]), 4), "n": len(pairs)}

    @staticmethod
    def _summarize_buckets(bucket_map: Dict[str, Dict[str, List[float]]]) -> List[Dict[str, Any]]:
        return [
            {
                "bucket": lbl,
                "n": max(len(v["recovery"]), len(v["hrv"])),
                "avg_recovery_pct": round(statistics.fmean(v["recovery"]), 1) if v["recovery"] else None,
                "avg_hrv_ms": round(statistics.fmean(v["hrv"]), 1) if v["hrv"] else None,
            }
            for lbl, v in bucket_map.items()
        ]

    def analyze_sleep(self, lag_days: int = 1) -> Dict[str, Any]:
        b_rec, b_hrv, c_rec, c_hrv = [], [], [], []
        bed_b: Dict[str, Dict[str, List[float]]] = {k: {"recovery": [], "hrv": []} for k in ("Before 23:30", "23:30-00:00", "00:00-00:30", "After 00:30")}
        con_b: Dict[str, Dict[str, List[float]]] = {k: {"recovery": [], "hrv": []} for k in ("<75%", "75-84%", "85%+")}

        for d in sorted(self._daily):
            nxt = self._daily.get(d + dt.timedelta(days=lag_days))
            if not nxt:
                continue
            src, rec, hrv = self._daily[d], nxt.get("recovery_pct"), nxt.get("hrv_ms")
            onset, cons = src.get("sleep_onset_offset_h"), src.get("sleep_consistency_pct")
            if onset is not None:
                bk = "Before 23:30" if onset < -0.5 else ("23:30-00:00" if onset <= 0.0 else ("00:00-00:30" if onset <= 0.5 else "After 00:30"))
                if rec is not None:
                    b_rec.append((onset, rec))
                    bed_b[bk]["recovery"].append(rec)
                if hrv is not None:
                    b_hrv.append((onset, hrv))
                    bed_b[bk]["hrv"].append(hrv)
            if cons is not None:
                ck = "<75%" if cons < 75.0 else ("75-84%" if cons < 85.0 else "85%+")
                if rec is not None:
                    c_rec.append((cons, rec))
                    con_b[ck]["recovery"].append(rec)
                if hrv is not None:
                    c_hrv.append((cons, hrv))
                    con_b[ck]["hrv"].append(hrv)

        return {
            "lag_days": lag_days,
            "correlations": {
                "bedtime_vs_next_day_recovery": self._pair_corr(b_rec),
                "bedtime_vs_next_day_hrv": self._pair_corr(b_hrv),
                "consistency_vs_next_day_recovery": self._pair_corr(c_rec),
                "consistency_vs_next_day_hrv": self._pair_corr(c_hrv),
            },
            "bedtime_dose_response": self._summarize_buckets(bed_b),
            "consistency_dose_response": self._summarize_buckets(con_b),
        }

    @staticmethod
    def _classify_workout(r: Dict[str, Any]) -> Optional[str]:
        kind, cat, act = (r.get("entry_kind") or "").lower(), (r.get("category") or "").lower(), (r.get("activity") or "").lower()
        if not (kind in {"workout", "strength", "cardio", "training", "both"} or cat in {"strength", "soccer", "sport", "cardio", "hiit", "mobility"} or (r.get("duration_min") or 0) > 0):
            return None
        if "soccer" in cat or "soccer" in act or "futsal" in act or cat == "sport":
            return "soccer"
        if "strength" in cat or any(k in act for k in ("lift", "squat", "deadlift", "bench", "press")):
            return "strength"
        return cat or "other"

    def analyze_strain(self, high_strain_threshold: float = 14.0) -> Dict[str, Any]:
        grouped: Dict[Tuple[dt.date, str], Dict[str, Any]] = {}
        for r in self.rows:
            wc = self._classify_workout(r)
            if not wc or r["_date"] is None:
                continue
            entry = grouped.setdefault((r["_date"], wc), {"duration_min": 0.0, "strains": []})
            if r.get("duration_min") is not None:
                entry["duration_min"] += float(r["duration_min"])
            if r.get("strain") is not None:
                entry["strains"].append(float(r["strain"]))

        records: List[Dict[str, Any]] = []
        for (d, wc), info in sorted(grouped.items()):
            base = self._daily.get(d)
            d24 = self._daily.get(d + dt.timedelta(days=1))
            d48 = self._daily.get(d + dt.timedelta(days=2))
            strain = max(info["strains"]) if info["strains"] else (base.get("daily_strain") if base else None)
            brec = base.get("recovery_pct") if base else None
            records.append(
                {
                    "date": d.isoformat(),
                    "category": wc,
                    "strain": _round_opt(strain, 2),
                    "delta_24h_recovery_pct": _round_opt((d24["recovery_pct"] - brec) if (brec is not None and d24 and d24.get("recovery_pct") is not None) else None, 1),
                    "delta_48h_recovery_pct": _round_opt((d48["recovery_pct"] - brec) if (brec is not None and d48 and d48.get("recovery_pct") is not None) else None, 1),
                }
            )

        def _sum(sub: List[Dict[str, Any]]) -> Dict[str, Any]:
            st = [s["strain"] for s in sub if s["strain"] is not None]
            r24 = [s["delta_24h_recovery_pct"] for s in sub if s["delta_24h_recovery_pct"] is not None]
            r48 = [s["delta_48h_recovery_pct"] for s in sub if s["delta_48h_recovery_pct"] is not None]
            return {"count": len(sub), "avg_strain": round(statistics.fmean(st), 2) if st else None, "avg_delta_24h_recovery_pct": round(statistics.fmean(r24), 2) if r24 else None, "avg_delta_48h_recovery_pct": round(statistics.fmean(r48), 2) if r48 else None}

        return {
            "high_strain_threshold": high_strain_threshold,
            "by_group": {
                "all": _sum(records),
                "strength": _sum([s for s in records if s["category"] == "strength"]),
                "soccer": _sum([s for s in records if s["category"] == "soccer"]),
                "high_strain": _sum([s for s in records if s["strain"] is not None and s["strain"] >= high_strain_threshold]),
            },
            "sessions": records,
        }

    def compute_weight_trend(self, gap_threshold_days: int = WEIGHT_GAP_THRESHOLD_DAYS, window_days: int = 7) -> Dict[str, Any]:
        by_day: Dict[dt.date, List[float]] = defaultdict(list)
        for r in self.rows:
            if r.get("weight_lbs") is not None and r.get("_date") is not None:
                by_day[r["_date"]].append(float(r["weight_lbs"]))

        segments: List[List[Dict[str, Any]]] = []
        cur: List[Dict[str, Any]] = []
        prev: Optional[dt.date] = None
        for d in sorted(by_day):
            wt = statistics.fmean(by_day[d])
            gap = (d - prev).days if prev else 0
            if prev and gap >= gap_threshold_days:
                segments.append(cur)
                cur = []
            cutoff = d - dt.timedelta(days=window_days - 1)
            win = [pt["weight_lbs"] for pt in cur if dt.date.fromisoformat(pt["date"]) >= cutoff] + [wt]
            cur.append({"date": d.isoformat(), "weight_lbs": round(wt, 2), "rolling_7d_lbs": round(statistics.fmean(win), 2), "gap_days_from_prev": gap})
            prev = d
        if cur:
            segments.append(cur)
        latest = segments[-1] if segments else []
        rate = None
        if len(latest) >= 2:
            span = max((dt.date.fromisoformat(latest[-1]["date"]) - dt.date.fromisoformat(latest[0]["date"])).days / 7.0, 1e-6)
            rate = round((latest[-1]["rolling_7d_lbs"] - latest[0]["rolling_7d_lbs"]) / span, 2)
        return {
            "gap_threshold_days": gap_threshold_days,
            "segment_count": len(segments),
            "segments": segments,
            "latest_weight_lbs": latest[-1]["weight_lbs"] if latest else None,
            "latest_rolling_7d_lbs": latest[-1]["rolling_7d_lbs"] if latest else None,
            "latest_segment_weekly_rate_lbs": rate,
        }

    def calibrate_goals(self, sleep: Dict[str, Any], strain: Dict[str, Any], weight: Dict[str, Any]) -> List[str]:
        out: List[str] = []
        bed_r = sleep["correlations"]["bedtime_vs_next_day_recovery"]["r"]
        if bed_r is not None and bed_r <= -0.25:
            out.append(f"Earlier bedtimes correlate with higher next-day WHOOP recovery (r={bed_r:+.2f}); keep {self.goals['bedtime']} tight on lift days.")
        cons_r = sleep["correlations"]["consistency_vs_next_day_recovery"]["r"]
        if cons_r is not None and cons_r >= 0.25:
            out.append(f"Sleep consistency lifts next-day recovery (r={cons_r:+.2f}); anchor wake times alongside {self.goals['sleep_hours']}h sleep.")
        hi = strain["by_group"]["high_strain"]
        if hi["avg_delta_24h_recovery_pct"] is not None and hi["avg_delta_24h_recovery_pct"] <= -5.0:
            out.append(f"High-strain days (>={strain['high_strain_threshold']}) average {hi['avg_delta_24h_recovery_pct']:+.1f}% next-day recovery delta.")
        if weight["segment_count"] > 1:
            out.append(f"Detected {weight['segment_count']} weight segments separated by >=14-day gaps; 2x/week weigh-ins keep the 7d trend continuous.")
        return out or ["Current targets align cleanly with recent WHOOP trends."]

    def run(self) -> Dict[str, Any]:
        sleep, strain, weight = self.analyze_sleep(), self.analyze_strain(), self.compute_weight_trend()
        return {
            "schema_version": "1.0",
            "generated_utc": utc_now_iso(),
            "row_count": len(self.rows),
            "sleep_analysis": sleep,
            "strain_analysis": strain,
            "weight_analysis": weight,
            "goal_calibration": self.calibrate_goals(sleep, strain, weight),
        }

    @staticmethod
    def export_notebook(output_ipynb_path: str | Path) -> Path:
        nb = {
            "nbformat": 4,
            "nbformat_minor": 5,
            "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}, "language_info": {"name": "python", "version": "3.12"}},
            "cells": [
                {"cell_type": "markdown", "metadata": {}, "source": ["# YM // Console — Deep WHOOP & Strength Lab\n", "Upload `/console/fit/export?format=json` into [Deepnote](https://deepnote.com/).\n"]},
                {"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [], "source": ["import json, fit_deep_lab as fdl\n", "report = fdl.FitDeepLabAnalyzer(fdl.generate_demo_athlete_logs(45)).run()\n", "print(json.dumps(report['goal_calibration'], indent=2))\n"]},
                {"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [], "source": ["print(json.dumps(report['sleep_analysis']['correlations'], indent=2))\n"]},
            ],
        }
        dest = Path(output_ipynb_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(nb, indent=2), encoding="utf-8")
        return dest


def generate_demo_athlete_logs(num_days: int = 45, seed: int = 2026) -> List[Dict[str, Any]]:
    rng, start, weight, raw = random.Random(seed), dt.date(2026, 10, 24), 156.2, []
    for i in range(num_days):
        d = start + dt.timedelta(days=i)
        onset_h = rng.gauss(0.05, 0.55)
        cons = max(55.0, min(98.0, 84.0 - abs(onset_h) * 12.0 + rng.gauss(0, 4.5)))
        rec = max(25.0, min(98.0, 74.0 - onset_h * 9.5 + (cons - 80.0) * 0.45 + rng.gauss(0, 6.0)))
        hrv = max(45.0, min(145.0, 92.0 - onset_h * 8.0 + (rec - 70.0) * 0.45 + rng.gauss(0, 5.0)))
        wt = None
        if i % 3 == 0 and not (15 <= i <= 31):
            weight += rng.gauss(-0.08, 0.25)
            wt = round(weight, 1)
        raw.append({"log_date": d.isoformat(), "entry_kind": "metric", "category": "metrics", "activity": "WHOOP Daily Cycle", "weight_lbs": wt, "sleep_hours": round(max(5.5, min(9.2, 7.8 - max(0.0, onset_h) * 0.55)), 2), "recovery_pct": round(rec, 1), "hrv_ms": round(hrv, 1), "rhr_bpm": 51.0, "strain": round(max(6.0, min(19.5, 11.5 + rng.gauss(0, 2.8))), 1), "sleep_onset": BedtimeParser.format_offset(onset_h), "sleep_consistency_pct": round(cons, 1)})
        if d.weekday() in (0, 2, 4):
            raw.append({"log_date": d.isoformat(), "entry_kind": "workout", "category": "strength", "activity": "Strength Lift", "duration_min": 55, "sets": 16, "reps": 8, "load_lbs": 185, "strain": round(13.2 + rng.gauss(0, 1.4), 1)})
        elif d.weekday() in (1, 5):
            raw.append({"log_date": d.isoformat(), "entry_kind": "workout", "category": "sport", "activity": "Soccer Training", "duration_min": 75, "strain": round(15.6 + rng.gauss(0, 1.6), 1)})
    return [FitDeepLabAnalyzer.normalize_row(r) for r in raw]


# Backward-compatible module facades
parse_log_date = BedtimeParser.parse_date
parse_bedtime_hours_from_midnight = BedtimeParser.to_hours_from_midnight
format_hours_from_midnight = BedtimeParser.format_offset
normalize_row = FitDeepLabAnalyzer.normalize_row
export_deepnote_notebook = FitDeepLabAnalyzer.export_notebook


def load_fit_logs(source: str, fmt: Optional[str] = None) -> List[Dict[str, Any]]:
    return FitDeepLabAnalyzer.from_source(source, fmt=fmt).rows


def compute_gap_aware_weight_trend(rows: Sequence[Dict[str, Any]], gap_threshold_days: int = WEIGHT_GAP_THRESHOLD_DAYS, window_days: int = 7) -> Dict[str, Any]:
    return FitDeepLabAnalyzer(rows).compute_weight_trend(gap_threshold_days=gap_threshold_days, window_days=window_days)


def run_full_analysis(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    return FitDeepLabAnalyzer(rows).run()


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description="YM // Console Deep WHOOP & Strength Correlation Lab.")
    p.add_argument("--input", default=None)
    p.add_argument("--demo", action="store_true")
    p.add_argument("--out", default="fit_deep_lab_report.json")
    p.add_argument("--export-ipynb", default=None)
    args = p.parse_args(argv)
    analyzer = FitDeepLabAnalyzer.from_source(args.input) if args.input else FitDeepLabAnalyzer(generate_demo_athlete_logs())
    Path(args.out).write_text(json.dumps(analyzer.run(), indent=2), encoding="utf-8")
    if args.export_ipynb:
        FitDeepLabAnalyzer.export_notebook(args.export_ipynb)
    print(f"Wrote {args.out} ({len(analyzer.rows)} rows analyzed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
