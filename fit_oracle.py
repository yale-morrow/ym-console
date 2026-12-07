"""Standard-library Gemini Flash-Lite + cross-referenced telemetry oracle for Fit Dash."""

from collections import Counter
import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from gemini_client import GeminiRestClient


class FitOracle:
    """In-context biometric & training query engine with Gemini REST integration."""

    DEFAULT_MODEL = GeminiRestClient.DEFAULT_MODEL
    MAX_STATS_ROWS = 2500
    MAX_ROWS = 2500
    MAX_LLM_ROWS = 120
    MAX_SNIPPET_CHARS = 3000
    MAX_QUESTION_CHARS = 500

    @classmethod
    def status(cls):
        """Return safe non-secret configuration state for UI display."""
        return {
            "gemini_configured": GeminiRestClient.is_configured(),
            "model": GeminiRestClient.model_id(),
        }

    @staticmethod
    def _compact_row(row):
        fields = (
            ("id", "id"),
            ("date", "log_date"),
            ("kind", "entry_kind"),
            ("cat", "category"),
            ("activity", "activity"),
            ("min", "duration_min"),
            ("cal", "calories"),
            ("sets", "sets"),
            ("reps", "reps"),
            ("load_lbs", "load_lbs"),
            ("dist_mi", "distance_mi"),
            ("wt", "weight_lbs"),
            ("bf_pct", "body_fat_pct"),
            ("sleep_h", "sleep_hours"),
            ("bed", "sleep_onset"),
            ("wake", "wake_onset"),
            ("cons_pct", "sleep_consistency_pct"),
            ("rec_pct", "recovery_pct"),
            ("hrv", "hrv_ms"),
            ("rhr", "rhr_bpm"),
            ("strain", "strain"),
            ("avg_hr", "avg_hr"),
            ("max_hr", "max_hr"),
            ("notes", "notes"),
        )
        out = {}
        for short_k, src_k in fields:
            val = row.get(src_k)
            if val in (None, "", 0) and short_k not in ("id", "date", "activity", "cat", "kind"):
                continue
            if val not in (None, ""):
                out[short_k] = val[:120] if isinstance(val, str) and short_k == "notes" else val
        return out

    @staticmethod
    def _daily_bio_index(all_rows):
        """Map log_date -> combined WHOOP recovery/sleep/HRV/weight on that day."""
        by_day = {}
        ordered = sorted(all_rows or [], key=lambda r: (str(r.get("log_date") or ""), int(r.get("id") or 0)))
        for r in ordered:
            dt = str(r.get("log_date") or "")[:10]
            if not dt:
                continue
            cur = by_day.setdefault(dt, {})
            is_nap = "nap" in str(r.get("activity") or "").lower()
            if r.get("recovery_pct") is not None:
                cur["recovery_pct"] = int(r["recovery_pct"])
            if r.get("hrv_ms") is not None:
                cur["hrv_ms"] = float(r["hrv_ms"])
            if r.get("rhr_bpm") is not None:
                cur["rhr_bpm"] = int(r["rhr_bpm"])
            if r.get("sleep_hours") is not None and not is_nap:
                cur["sleep_hours"] = float(r["sleep_hours"])
            if r.get("sleep_onset") and not is_nap:
                cur["sleep_onset"] = str(r["sleep_onset"])
            if r.get("weight_lbs") is not None:
                cur["weight_lbs"] = float(r["weight_lbs"])
        return by_day

    @staticmethod
    def _agg_bio(bio_list, *, prefix=""):
        if not bio_list:
            return {"days": 0}
        recs = [b["recovery_pct"] for b in bio_list if b.get("recovery_pct") is not None]
        hrvs = [b["hrv_ms"] for b in bio_list if b.get("hrv_ms") is not None]
        rhrs = [b["rhr_bpm"] for b in bio_list if b.get("rhr_bpm") is not None]
        slps = [b["sleep_hours"] for b in bio_list if b.get("sleep_hours") is not None]
        return {
            "days": len(bio_list),
            f"{prefix}rec_pct": round(sum(recs) / len(recs), 1) if recs else None,
            f"{prefix}hrv_ms": round(sum(hrvs) / len(hrvs), 1) if hrvs else None,
            f"{prefix}rhr_bpm": round(sum(rhrs) / len(rhrs), 1) if rhrs else None,
            f"{prefix}sleep_h": round(sum(slps) / len(slps), 2) if slps else None,
        }

    @classmethod
    def _compute_dose_response(cls, seen_days, wk_rows, daily_bio):
        """Compute acute next-day, chronic weekly volume, and sleep-tier correlations."""
        from datetime import date as _d, timedelta as _td

        day_mins = {}
        for r in wk_rows:
            dt = str(r.get("log_date") or "")[:10]
            if dt:
                day_mins[dt] = day_mins.get(dt, 0) + int(r.get("duration_min") or 0)

        rest_next, mod_next, heavy_next = [], [], []
        sleep_hi, sleep_lo = [], []
        week_groups = {}

        for dt in seen_days:
            try:
                cur_d = _d.fromisoformat(dt)
            except ValueError:
                continue
            mins = day_mins.get(dt, 0)
            nxt = (cur_d + _td(days=1)).isoformat()
            nxt_bio = daily_bio.get(nxt)
            if nxt_bio and (nxt_bio.get("recovery_pct") is not None or nxt_bio.get("hrv_ms") is not None):
                if mins == 0:
                    rest_next.append(nxt_bio)
                elif mins < 60:
                    mod_next.append(nxt_bio)
                else:
                    heavy_next.append(nxt_bio)

            cur_bio = daily_bio.get(dt)
            if cur_bio:
                sh = cur_bio.get("sleep_hours")
                if sh is not None and (cur_bio.get("recovery_pct") is not None or cur_bio.get("hrv_ms") is not None):
                    if sh >= 7.5:
                        sleep_hi.append(cur_bio)
                    elif sh < 6.5:
                        sleep_lo.append(cur_bio)
                wk_key = cur_d.isocalendar()[:2]
                wg = week_groups.setdefault(wk_key, {"mins": 0, "bios": []})
                wg["mins"] += mins
                wg["bios"].append(cur_bio)

        wk_tiers = {"low_wk": [], "mod_wk": [], "high_wk": []}
        wk_counts = {"low_wk": 0, "mod_wk": 0, "high_wk": 0}
        for wg in week_groups.values():
            tier = "low_wk" if wg["mins"] < 150 else ("mod_wk" if wg["mins"] < 360 else "high_wk")
            wk_counts[tier] += 1
            wk_tiers[tier].extend(wg["bios"])

        weekly_out = {}
        for tier in ("low_wk", "mod_wk", "high_wk"):
            agg = cls._agg_bio(wk_tiers[tier], prefix="avg_")
            agg["weeks"] = wk_counts[tier]
            weekly_out[tier] = agg

        return {
            "acute_next_day": {
                "rest_0m": cls._agg_bio(rest_next, prefix="next_"),
                "mod_1_59m": cls._agg_bio(mod_next, prefix="next_"),
                "high_60p": cls._agg_bio(heavy_next, prefix="next_"),
            },
            "weekly_volume": weekly_out,
            "sleep_tiers": {
                "sleep_75p": cls._agg_bio(sleep_hi),
                "sleep_lt65": cls._agg_bio(sleep_lo),
            },
        }

    @classmethod
    def _compute_stats(cls, rows, goals, all_rows=None):
        ordered = sorted(rows, key=lambda r: (str(r.get("log_date") or ""), int(r.get("id") or 0)))
        dates = [str(r.get("log_date") or "")[:10] for r in ordered if r.get("log_date")]
        daily_bio = cls._daily_bio_index(all_rows if all_rows is not None else ordered)

        wk_rows = [
            r for r in ordered
            if str(r.get("entry_kind") or "workout").lower() in ("workout", "both")
            and (int(r.get("duration_min") or 0) > 0 or str(r.get("category") or "") != "metrics")
        ]
        durations = [int(r.get("duration_min") or 0) for r in wk_rows]
        calories = [int(r.get("calories") or 0) for r in wk_rows if int(r.get("calories") or 0) > 0]
        strains = [float(r["strain"]) for r in ordered if r.get("strain") is not None]
        hrs = [int(r["avg_hr"]) for r in wk_rows if r.get("avg_hr") is not None]
        max_hrs = [int(r["max_hr"]) for r in wk_rows if r.get("max_hr") is not None]
        loads = [float(r["load_lbs"]) for r in wk_rows if r.get("load_lbs") is not None]
        weights = [(str(r.get("log_date") or "")[:10], float(r["weight_lbs"])) for r in ordered if r.get("weight_lbs") is not None]

        # Pull biometric context both from selected rows AND cross-matched dates in all_rows
        seen_days = sorted(set(dates))
        paired_recs = []
        paired_hrvs = []
        paired_sleeps = []
        paired_beds = []
        paired_weights = []
        high_rec_mins = []
        low_rec_mins = []

        for r in ordered:
            dt = str(r.get("log_date") or "")[:10]
            bio = daily_bio.get(dt, {})
            rec = r.get("recovery_pct") if r.get("recovery_pct") is not None else bio.get("recovery_pct")
            if rec is not None and str(r.get("entry_kind") or "") != "metric":
                if int(rec) >= 67:
                    high_rec_mins.append(int(r.get("duration_min") or 0))
                elif int(rec) <= 45:
                    low_rec_mins.append(int(r.get("duration_min") or 0))

        for dt in seen_days:
            bio = daily_bio.get(dt, {})
            if bio.get("recovery_pct") is not None:
                paired_recs.append(bio["recovery_pct"])
            if bio.get("hrv_ms") is not None:
                paired_hrvs.append(bio["hrv_ms"])
            if bio.get("sleep_hours") is not None:
                paired_sleeps.append(bio["sleep_hours"])
            if bio.get("sleep_onset"):
                paired_beds.append(bio["sleep_onset"])
            if bio.get("weight_lbs") is not None:
                paired_weights.append((dt, bio["weight_lbs"]))

        # Also fall back to row-level biometrics if daily_bio didn't capture all
        recs = paired_recs or [int(r["recovery_pct"]) for r in ordered if r.get("recovery_pct") is not None]
        hrvs = paired_hrvs or [float(r["hrv_ms"]) for r in ordered if r.get("hrv_ms") is not None]
        sleeps = paired_sleeps or [float(r["sleep_hours"]) for r in ordered if r.get("sleep_hours") is not None]
        rhrs = [int(r["rhr_bpm"]) for r in ordered if r.get("rhr_bpm") is not None] or [
            daily_bio[dt]["rhr_bpm"] for dt in seen_days if daily_bio.get(dt, {}).get("rhr_bpm") is not None
        ]
        eff_weights = weights if len(weights) >= 2 else (paired_weights if len(paired_weights) >= len(weights) else weights)

        act_counts = Counter(str(r.get("activity") or "Workout") for r in wk_rows)
        named_acts = [(k, v) for k, v in act_counts.most_common() if k.strip().lower() != "activity"]
        top_acts = [{"activity": k, "sessions": v} for k, v in (named_acts[:4] or act_counts.most_common(4))]
        dose_resp = cls._compute_dose_response(seen_days, wk_rows, daily_bio)
        first_half_avg = None
        second_half_avg = None
        dur_trend_pct = None
        if len(durations) >= 4:
            mid = len(durations) // 2
            first_half_avg = round(sum(durations[:mid]) / max(1, mid), 1)
            second_half_avg = round(sum(durations[mid:]) / max(1, len(durations) - mid), 1)
            if first_half_avg > 0:
                dur_trend_pct = round(((second_half_avg - first_half_avg) / first_half_avg) * 100.0, 1)

        peak_row = max(wk_rows, key=lambda r: (float(r.get("strain") or 0), int(r.get("duration_min") or 0)), default=None)
        low_row = min(wk_rows, key=lambda r: (float(r.get("strain") or 999), int(r.get("duration_min") or 999)), default=None)

        span_days = 0
        if dates:
            try:
                from datetime import date as _d
                span_days = (_d.fromisoformat(dates[-1]) - _d.fromisoformat(dates[0])).days + 1
            except ValueError:
                span_days = 0

        # Build 4 plain-English summary cards for the Ask AI panel
        cards = []
        if wk_rows:
            cards.append({
                "label": "Workouts Checked",
                "value": f"{len(wk_rows)} sessions",
                "sub": f"{round(sum(durations)/len(durations), 1)} min avg · {sum(durations)} min total ({span_days}d)",
                "cls": "warn",
            })
        elif eff_weights:
            w_del = round(eff_weights[-1][1] - eff_weights[0][1], 1)
            cards.append({
                "label": "Weight",
                "value": f"{eff_weights[-1][1]} lbs",
                "sub": f"{'+' if w_del > 0 else ''}{w_del} lbs over {len(eff_weights)} weigh-ins",
                "cls": "warn",
            })
        else:
            cards.append({"label": "Entries Checked", "value": str(len(ordered)), "sub": f"{span_days}-day window", "cls": "warn"})

        if loads:
            cards.append({
                "label": "Heaviest Weight",
                "value": f"{max(loads)} lbs",
                "sub": f"Average: {round(sum(loads)/len(loads), 1)} lbs",
                "cls": "up",
            })
        elif hrs or strains:
            cards.append({
                "label": "Workout Effort",
                "value": f"Strain {round(sum(strains)/len(strains), 1) if strains else '—'}",
                "sub": f"Avg HR {round(sum(hrs)/len(hrs)) if hrs else '—'} · Peak {max(max_hrs) if max_hrs else '—'} bpm",
                "cls": "warn",
            })
        elif calories:
            cards.append({"label": "Calories Burned", "value": f"{sum(calories)} cal", "sub": f"{round(sum(calories)/len(calories))} avg per workout", "cls": ""})
        else:
            cards.append({"label": "Resting Heart Rate", "value": f"{round(sum(rhrs)/len(rhrs)) if rhrs else '—'} bpm", "sub": "Lower = better baseline fitness", "cls": ""})

        avg_rec = round(sum(recs) / len(recs)) if recs else None
        avg_slp = round(sum(sleeps) / len(sleeps), 2) if sleeps else None
        avg_hrv = round(sum(hrvs) / len(hrvs), 1) if hrvs else None
        cards.append({
            "label": "Recovery & Sleep",
            "value": f"{avg_rec}% ready" if avg_rec is not None else (f"{avg_slp}h sleep" if avg_slp else "No cycles"),
            "sub": f"{avg_slp or '—'}h avg sleep · {avg_hrv or '—'} ms HRV",
            "cls": "up" if (avg_rec or 0) >= 67 else ("dn" if avg_rec is not None and avg_rec < 34 else "warn"),
        })

        if dur_trend_pct is not None:
            cards.append({
                "label": "Workout Length Trend",
                "value": f"{'+' if dur_trend_pct >= 0 else ''}{dur_trend_pct}%",
                "sub": f"Earlier {first_half_avg}m -> Recent {second_half_avg}m",
                "cls": "up" if dur_trend_pct >= 0 else "warn",
            })
        elif eff_weights and len(eff_weights) >= 2:
            w_del = round(eff_weights[-1][1] - eff_weights[0][1], 1)
            cards.append({
                "label": "Weight Change",
                "value": f"{'+' if w_del > 0 else ''}{w_del} lbs",
                "sub": f"{eff_weights[0][1]} -> {eff_weights[-1][1]} lbs",
                "cls": "warn",
            })
        else:
            top_a = top_acts[0]["activity"] if top_acts else "Mixed Workouts"
            cards.append({"label": "Top Activity", "value": top_a[:16], "sub": f"Across {len(seen_days)} days", "cls": ""})

        return {
            "count": len(ordered),
            "workout_count": len(wk_rows),
            "date_min": dates[0] if dates else "",
            "date_max": dates[-1] if dates else "",
            "span_days": span_days,
            "total_min": sum(durations),
            "avg_min": round(sum(durations) / len(durations), 1) if durations else None,
            "total_cal": sum(calories),
            "avg_hr": round(sum(hrs) / len(hrs)) if hrs else None,
            "peak_hr": max(max_hrs) if max_hrs else None,
            "avg_strain": round(sum(strains) / len(strains), 1) if strains else None,
            "max_strain": round(max(strains), 1) if strains else None,
            "avg_load_lbs": round(sum(loads) / len(loads), 1) if loads else None,
            "max_load_lbs": round(max(loads), 1) if loads else None,
            "weight_count": len(eff_weights),
            "weight_first": eff_weights[0][1] if eff_weights else None,
            "weight_last": eff_weights[-1][1] if eff_weights else None,
            "weight_delta": round(eff_weights[-1][1] - eff_weights[0][1], 1) if len(eff_weights) >= 2 else None,
            "weight_min": min(w for _, w in eff_weights) if eff_weights else None,
            "weight_max": max(w for _, w in eff_weights) if eff_weights else None,
            "avg_recovery": avg_rec,
            "avg_hrv": avg_hrv,
            "avg_rhr": round(sum(rhrs) / len(rhrs), 1) if rhrs else None,
            "avg_sleep": avg_slp,
            "high_rec_avg_min": round(sum(high_rec_mins) / len(high_rec_mins)) if high_rec_mins else None,
            "low_rec_avg_min": round(sum(low_rec_mins) / len(low_rec_mins)) if low_rec_mins else None,
            "peak_session": (
                {
                    "date": str(peak_row.get("log_date") or "")[:10],
                    "activity": peak_row.get("activity"),
                    "min": peak_row.get("duration_min"),
                    "strain": peak_row.get("strain"),
                    "avg_hr": peak_row.get("avg_hr"),
                }
                if peak_row
                else None
            ),
            "lightest_session": (
                {
                    "date": str(low_row.get("log_date") or "")[:10],
                    "activity": low_row.get("activity"),
                    "min": low_row.get("duration_min"),
                    "strain": low_row.get("strain"),
                }
                if low_row and low_row != peak_row
                else None
            ),
            "first_half_avg_min": first_half_avg,
            "second_half_avg_min": second_half_avg,
            "dur_trend_pct": dur_trend_pct,
            "top_activities": top_acts,
            "dose_response": dose_resp,
            "cards": cards,
        }

    @staticmethod
    def _compute_microcents(in_tok, out_tok):
        return (max(0, int(in_tok)) * 25 + 99) // 100 + (max(0, int(out_tok)) * 150 + 99) // 100

    @classmethod
    def _build_prompt(cls, question, compact_rows, selection_text, filter_context, stats, goals, summary):
        payload = {
            "question": question,
            "filter_context": filter_context or {},
            "verified_selection_stats": {k: v for k, v in stats.items() if k != "cards"},
            "goals": {
                k: (goals or {}).get(k)
                for k in ("weekly_minutes_goal", "weekly_workouts_goal", "weekly_strength_goal", "daily_sleep_goal", "target_bedtime")
            },
            "recent_baseline": {
                k: (summary or {}).get(k)
                for k in ("week_workouts", "week_strength_workouts", "week_minutes", "latest_weight_lbs", "avg_bedtime_7d", "avg_sleep_7d", "latest_recovery_pct", "avg_hrv_7d")
            },
            "selected_rows_note": (
                f"Showing latest {len(compact_rows)} of {stats['count']} scoped rows; verified_selection_stats covers all {stats['count']} rows."
                if stats["count"] > len(compact_rows)
                else f"All {len(compact_rows)} scoped rows included."
            ),
            "selected_rows": compact_rows,
        }
        if selection_text:
            payload["highlighted_text"] = selection_text
        return (
            "You are a friendly, clear fitness & recovery coach reading a user's workout, weight, and WHOOP logs.\n"
            "Answer ONLY from the verified numbers in the JSON below. Write in simple, everyday English — NO technical jargon (avoid words like 'telemetry', 'acute strain', 'RMSSD', 'vectors', or 'n=').\n"
            "Rules: cite real dates and numbers clearly (e.g. '65% recovered', '50 resting HR', '194 nights'); never make up weights; keep advice aligned with their Finals/Winter Break goals (consistency, strength, midnight bedtime).\n"
            "Return strictly JSON with keys:\n"
            "- headline (string <= 150 chars: clear plain-English answer)\n"
            "- bullets (array of 3 to 5 simple bullets <= 150 chars each with real dates/numbers)\n"
            "- directive (string <= 170 chars: practical next step)\n"
            "- note (string <= 90 chars: short note on which dates/rows were checked)\n\n"
            f"DATA JSON:\n{json.dumps(payload, separators=(',', ':'))}"
        )

    @classmethod
    def _call_gemini(cls, api_key, prompt, stats, *, timeout=8.0):
        parsed, model_id, in_tok, out_tok, cost_mc = GeminiRestClient.generate_json(
            prompt, timeout=timeout, opener=urlopen
        )
        bullets = [str(b).strip()[:160] for b in (parsed.get("bullets") or []) if str(b).strip()][:5]
        return {
            "backend": "gemini",
            "model": model_id,
            "cards": stats["cards"],
            "headline": str(parsed.get("headline") or "").strip()[:180],
            "bullets": bullets,
            "directive": str(parsed.get("directive") or "").strip()[:200],
            "note": str(parsed.get("note") or "").strip()[:100],
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cost_microcents": cost_mc,
        }

    @classmethod
    def _dose_response_local_answer(cls, stats, goals, *, span, fallback_reason):
        dr = stats.get("dose_response") or {}
        acute = dr.get("acute_next_day") or {}
        wk = dr.get("weekly_volume") or {}
        slp = dr.get("sleep_tiers") or {}
        rest = acute.get("rest_0m") or {}
        mod = acute.get("mod_1_59m") or {}
        heavy = acute.get("high_60p") or {}
        lo_wk = wk.get("low_wk") or {}
        md_wk = wk.get("mod_wk") or {}
        hi_wk = wk.get("high_wk") or {}
        s75 = slp.get("sleep_75p") or {}
        slt = slp.get("sleep_lt65") or {}

        def _fmt(v, sfx=""):
            if v is None:
                return "—"
            val = round(v) if isinstance(v, float) and sfx == "%" else v
            return f"{val}{sfx}"

        rec_diff = None
        if s75.get("rec_pct") is not None and slt.get("rec_pct") is not None:
            rec_diff = round(s75["rec_pct"] - slt["rec_pct"])

        cards = [
            {
                "label": "After Rest Days",
                "value": f"{_fmt(rest.get('next_rec_pct'), '%')} ready",
                "sub": f"Next morning · RHR {_fmt(rest.get('next_rhr_bpm'))} · HRV {_fmt(rest.get('next_hrv_ms'))} ({rest.get('days', 0)}d)",
                "cls": "up" if (rest.get("next_rec_pct") or 0) >= 60 else "",
            },
            {
                "label": "After Light Days",
                "value": f"{_fmt(mod.get('next_rec_pct'), '%')} ready",
                "sub": f"Under 60m · RHR {_fmt(mod.get('next_rhr_bpm'))} · HRV {_fmt(mod.get('next_hrv_ms'))} ({mod.get('days', 0)}d)",
                "cls": "warn" if mod.get("days") else "",
            },
            {
                "label": "After Hard Days (1h+)",
                "value": f"{_fmt(heavy.get('next_rec_pct'), '%')} ready",
                "sub": f"60m+ workout · RHR {_fmt(heavy.get('next_rhr_bpm'))} · HRV {_fmt(heavy.get('next_hrv_ms'))} ({heavy.get('days', 0)}d)",
                "cls": "warn" if heavy.get("days") else "",
            },
            {
                "label": "7.5h+ vs <6.5h Sleep" if s75.get("days") and slt.get("days") else "Best Week Load",
                "value": (
                    f"{_fmt(s75.get('rec_pct'), '%')} vs {_fmt(slt.get('rec_pct'), '%')}"
                    if s75.get("days") and slt.get("days")
                    else f"{_fmt(hi_wk.get('avg_rec_pct'), '%')} vs {_fmt(lo_wk.get('avg_rec_pct'), '%')}"
                ),
                "sub": (
                    f"+{rec_diff} pts better with 7.5h+ sleep ({s75.get('days')} vs {slt.get('days')} nights)"
                    if rec_diff is not None
                    else f"Resting HR {_fmt(hi_wk.get('avg_rhr_bpm'))} vs {_fmt(lo_wk.get('avg_rhr_bpm'))} bpm"
                ),
                "cls": "up",
            },
        ]

        bullets = []
        if rest.get("days") and heavy.get("days"):
            bullets.append(
                f"Next-morning fatigue is normal: After a rest day ({rest['days']} days) you wake up {_fmt(rest.get('next_rec_pct'), '%')} recovered (RHR {_fmt(rest.get('next_rhr_bpm'))}). After 1h+ workouts ({heavy['days']} days), you wake up {_fmt(heavy.get('next_rec_pct'), '%')} recovered (RHR {_fmt(heavy.get('next_rhr_bpm'))})."
            )
        if mod.get("days"):
            bullets.append(
                f"Shorter workouts (under 60 min, {mod['days']} days): Next-morning recovery averaged {_fmt(mod.get('next_rec_pct'), '%')} with {_fmt(mod.get('next_rhr_bpm'))} resting HR."
            )
        if hi_wk.get("weeks") and (lo_wk.get("weeks") or md_wk.get("weeks")):
            wk_parts = []
            if lo_wk.get("weeks"):
                wk_parts.append(f"Light <2.5h/wk ({lo_wk['weeks']}w): {_fmt(lo_wk.get('avg_rec_pct'), '%')} ready, {lo_wk.get('avg_rhr_bpm')} RHR")
            if md_wk.get("weeks"):
                wk_parts.append(f"Medium 2.5–6h ({md_wk['weeks']}w): {_fmt(md_wk.get('avg_rec_pct'), '%')} ready, {md_wk.get('avg_rhr_bpm')} RHR")
            wk_parts.append(f"Heavy 6h+ ({hi_wk['weeks']}w): {_fmt(hi_wk.get('avg_rec_pct'), '%')} ready, {hi_wk.get('avg_rhr_bpm')} RHR")
            bullets.append("Weekly balance: " + " · ".join(wk_parts) + " (lower resting HR reflects stronger heart fitness).")
        if s75.get("days") and slt.get("days"):
            bullets.append(
                f"Sleep makes the biggest difference: Nights with 7.5+ hrs ({s75['days']} nights) averaged {_fmt(s75.get('rec_pct'), '%')} recovery vs {_fmt(slt.get('rec_pct'), '%')} on nights under 6.5 hrs ({slt['days']} nights) — a +{rec_diff} pt boost."
            )

        if rest.get("next_rec_pct") is not None and heavy.get("next_rec_pct") is not None and heavy["next_rec_pct"] < rest["next_rec_pct"]:
            headline = (
                f"Yes long-term, with a catch: hard 1h+ workouts tire you out next morning ({_fmt(rest['next_rec_pct'], '%')}→{_fmt(heavy['next_rec_pct'], '%')}), so 7.5h+ sleep is what pays it off."
            )
        else:
            headline = f"Across {stats['count']} logs ({span}), consistent training paired with 7.5h+ sleep gives the best recovery."

        bed_t = (goals or {}).get("target_bedtime") or "00:00"
        directive = (
            f"Simple takeaway: Follow tough 1h+ workouts with an easier or rest day, and protect {goals.get('daily_sleep_goal', 7.75)}h sleep before {bed_t} so hard training builds you up instead of wearing you down."
        )
        note = (
            f"Built-in summary ({stats['count']} entries · {fallback_reason})"
            if fallback_reason
            else f"Built-in summary across {stats['count']} entries"
        )
        return {
            "backend": "local_telemetry",
            "model": "deterministic-v1",
            "cards": cards,
            "headline": headline[:180],
            "bullets": bullets[:5],
            "directive": directive[:220],
            "note": note[:110],
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_microcents": 0,
        }

    @classmethod
    def _local_telemetry_response(cls, question, stats, selection_text, goals, summary, *, fallback_reason=""):
        q_low = (question or "").lower()
        cnt = stats["count"]
        span = f"{stats['date_min']} → {stats['date_max']}" if stats["date_min"] else "selected dates"
        is_dose_q = any(
            k in q_low
            for k in ("exercis", "excercis", "physiol", "quality", "lead to", "correlat", "impact", "dose", "effect", "help")
        )
        dr = stats.get("dose_response") or {}
        acute = dr.get("acute_next_day") or {}
        if is_dose_q and ((acute.get("rest_0m") or {}).get("days") or 0) >= 2 and ((acute.get("high_60p") or {}).get("days") or 0) >= 2:
            return cls._dose_response_local_answer(stats, goals, span=span, fallback_reason=fallback_reason)
        bullets = []

        if stats["workout_count"] > 0:
            cadence = round(stats["workout_count"] / max(1.0, stats["span_days"] / 7.0), 1) if stats["span_days"] else stats["workout_count"]
            dur_line = f"How often you trained: {stats['workout_count']} workouts (~{cadence}/week), averaging {stats['avg_min']} min ({stats['total_min']} min total)"
            if stats["dur_trend_pct"] is not None:
                sgn = "+" if stats["dur_trend_pct"] >= 0 else ""
                dur_line += f" · recent sessions {sgn}{stats['dur_trend_pct']}% vs earlier"
            bullets.append(dur_line + ".")

        if stats["peak_session"]:
            pk = stats["peak_session"]
            pk_txt = f"Hardest workout: {pk['date']} {pk['activity']} ({pk['min']} min · Strain {pk.get('strain') or '—'} · Avg HR {pk.get('avg_hr') or '—'})"
            if stats["lightest_session"]:
                lt = stats["lightest_session"]
                pk_txt += f" vs easiest on {lt['date']} ({lt['min']} min)"
            bullets.append(pk_txt + ".")

        if stats["max_load_lbs"] is not None:
            bullets.append(f"Weights lifted: averaged {stats['avg_load_lbs']} lbs, heaviest was {stats['max_load_lbs']} lbs.")

        if stats["avg_recovery"] is not None or stats["avg_sleep"] is not None:
            bio_txt = f"Body check (same days): {stats['avg_recovery'] or '—'}% recovered · {stats['avg_sleep'] or '—'}h sleep · {stats['avg_rhr'] or '—'} resting HR · {stats['avg_hrv'] or '—'} HRV"
            if stats["high_rec_avg_min"] and stats["low_rec_avg_min"]:
                bio_txt += f" (On well-rested green days you trained ~{stats['high_rec_avg_min']}m vs {stats['low_rec_avg_min']}m on tired days)"
            bullets.append(bio_txt + ".")

        if stats["weight_count"] >= 1:
            wt_line = f"Weight range: {stats['weight_last']} lbs latest ({stats['weight_min']}–{stats['weight_max']} lbs range"
            if stats["weight_delta"] is not None:
                sgn = "+" if stats["weight_delta"] > 0 else ""
                wt_line += f", {sgn}{stats['weight_delta']} lb overall"
            wt_line += ")."
            bullets.append(wt_line)

        if selection_text:
            bullets.append(f"Included your highlighted selection ({len(selection_text)} chars) alongside {cnt} matching entries.")

        if ("weight" in q_low or "scale" in q_low) and stats["weight_last"] is not None:
            headline = f"Weight check: {stats['weight_last']} lbs latest ({stats['weight_min']}–{stats['weight_max']} lbs from {span})."
        elif ("recov" in q_low or "sleep" in q_low or "hrv" in q_low) and (stats["avg_recovery"] is not None or stats["avg_sleep"] is not None):
            headline = f"Average recovery was {stats['avg_recovery'] or '—'}% with {stats['avg_sleep'] or '—'}h of sleep ({span})."
        elif stats["workout_count"] > 0:
            top = stats["top_activities"][0]["activity"] if stats["top_activities"] else "Training"
            headline = f"{top}: {stats['workout_count']} workouts ({stats['total_min']} min total) from {span}."
        else:
            headline = f"Checked {cnt} entries ({span})."

        wk_str = (goals or {}).get("weekly_strength_goal") or 3
        wk_done = (summary or {}).get("week_strength_workouts") or 0
        bed_t = (goals or {}).get("target_bedtime") or "00:00"
        if stats["avg_recovery"] is not None and stats["avg_recovery"] < 52:
            directive = f"Your average recovery here is low ({stats['avg_recovery']}%) — aim for {goals.get('daily_sleep_goal', 7.75)}h sleep before {bed_t} and keep workouts focused."
        elif "next" in q_low or "plan" in q_low or "focus" in q_low:
            directive = f"This week so far: {wk_done}/{wk_str} strength · {summary.get('week_minutes', 0)}/{goals.get('weekly_minutes_goal', 270)} min. Focus on a crisp session and getting to bed before {bed_t}."
        else:
            directive = f"Goal pace: {wk_str} lifting days/wk · {goals.get('weekly_minutes_goal', 270)} active min/wk · {bed_t} bedtime."

        note = (
            f"Built-in summary ({fallback_reason})"
            if fallback_reason
            else f"Built-in summary across {cnt} entries"
        )
        return {
            "backend": "local_telemetry",
            "model": "deterministic-v1",
            "cards": stats["cards"],
            "headline": headline[:180],
            "bullets": bullets[:5],
            "directive": directive[:220],
            "note": note[:110],
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_microcents": 0,
        }

    @classmethod
    def analyze(cls, *, question="", selected_rows=None, all_rows=None, selection_text="", filter_context=None, summary=None, goals=None, timeout=8.0):
        t0 = time.monotonic()
        q = str(question or "").strip()[: cls.MAX_QUESTION_CHARS]
        if not q:
            q = "Analyze progression, paired recovery/sleep impact, anomalies, and next focus."
        snip = str(selection_text or "").strip()[: cls.MAX_SNIPPET_CHARS]
        all_scoped = list(selected_rows or [])[: cls.MAX_STATS_ROWS]
        stats = cls._compute_stats(all_scoped, goals or {}, all_rows=all_rows)
        ordered_llm = sorted(all_scoped, key=lambda r: (str(r.get("log_date") or ""), int(r.get("id") or 0)))[-cls.MAX_LLM_ROWS:]
        compact_rows = [cls._compact_row(r) for r in ordered_llm]

        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        fallback_reason = ""
        result = None
        if api_key:
            try:
                prompt = cls._build_prompt(q, compact_rows, snip, filter_context, stats, goals or {}, summary or {})
                result = cls._call_gemini(api_key, prompt, stats, timeout=timeout)
            except (HTTPError, URLError, TimeoutError, ValueError, KeyError, IndexError) as exc:
                fallback_reason = type(exc).__name__

        if result is None:
            result = cls._local_telemetry_response(
                q, stats, snip, goals or {}, summary or {}, fallback_reason=fallback_reason
            )

        elapsed_ms = max(1, round((time.monotonic() - t0) * 1000))
        return {
            "ok": True,
            **result,
            "stats": stats,
            "question": q,
            "latency_ms": elapsed_ms,
        }
