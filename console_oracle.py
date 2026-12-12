"""Generalized plain-English Console Oracle, Quick-Log Parser, and Morning Briefing."""

from datetime import datetime, timezone
import json
import os
import re
import time
from urllib.error import HTTPError, URLError

import fit_oracle
import jarvis_briefing as jarvis
from gemini_client import GeminiRestClient


def _utc_now():
    return datetime.now(timezone.utc)


def _usd(cents):
    val = int(cents or 0)
    return f"-${abs(val) / 100:.2f}" if val < 0 else f"${val / 100:.2f}"


class ConsoleOracle:
    """In-context plain-English Q&A across every YM // Console view."""

    VALID_SCOPES = ("home", "trading", "lab", "research", "ops", "fit-dash")
    MAX_QUESTION_CHARS = 500
    MAX_SNIPPET_CHARS = 3000
    MAX_ITEMS = 120

    @classmethod
    def analyze(cls, *, scope="home", question="", report=None, console_state=None, selected_rows=None, selection_text="", filter_context=None, timeout=8.0, opener=None):
        t0 = time.monotonic()
        sc = str(scope or "home").strip().lower()
        if sc not in cls.VALID_SCOPES:
            sc = "home"
        if sc == "fit-dash":
            cs = console_state or {}
            return fit_oracle.FitOracle.analyze(
                question=question,
                selected_rows=selected_rows if selected_rows is not None else cs.get("fit_logs", [])[:12],
                all_rows=cs.get("fit_logs", []),
                selection_text=selection_text,
                filter_context=filter_context,
                summary=cs.get("fit_summary") or {},
                goals=cs.get("fit_goals") or {},
                timeout=timeout,
            )

        q = str(question or "").strip()[: cls.MAX_QUESTION_CHARS]
        if not q:
            q = "Give me a simple plain-English summary of what matters right now and what to check next."
        snip = str(selection_text or "").strip()[: cls.MAX_SNIPPET_CHARS]
        rep = report or {}
        cs = console_state or {}
        cards, context, local = cls._build_scope_context(sc, q, rep, cs, selected_rows, snip, filter_context)

        fallback_reason = ""
        result = None
        if GeminiRestClient.is_configured():
            try:
                prompt = cls._build_prompt(sc, q, context, snip, filter_context)
                parsed, model_id, in_tok, out_tok, cost_mc = GeminiRestClient.generate_json(
                    prompt, timeout=timeout, opener=opener
                )
                bullets = [str(b).strip()[:160] for b in (parsed.get("bullets") or []) if str(b).strip()][:5]
                result = {
                    "backend": "gemini",
                    "model": model_id,
                    "cards": cards,
                    "headline": str(parsed.get("headline") or local["headline"]).strip()[:180],
                    "bullets": bullets or local["bullets"],
                    "directive": str(parsed.get("directive") or local["directive"]).strip()[:200],
                    "note": str(parsed.get("note") or f"Checked {sc} live data").strip()[:100],
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "cost_microcents": cost_mc,
                }
            except (HTTPError, URLError, TimeoutError, ValueError, KeyError, IndexError) as exc:
                fallback_reason = type(exc).__name__

        if result is None:
            note = local["note"] + (f" ({fallback_reason})" if fallback_reason else "")
            result = {
                "backend": "local_telemetry",
                "model": "deterministic-v1",
                "cards": cards,
                "headline": local["headline"][:180],
                "bullets": local["bullets"][:5],
                "directive": local["directive"][:220],
                "note": note[:110],
                "input_tokens": 0,
                "output_tokens": 0,
                "cost_microcents": 0,
            }

        return {
            "ok": True,
            "scope": sc,
            **result,
            "question": q,
            "latency_ms": max(1, round((time.monotonic() - t0) * 1000)),
        }

    @classmethod
    def _build_prompt(cls, scope, question, context, snippet, filter_context):
        payload = {
            "scope": scope,
            "question": question,
            "filter_context": filter_context or {},
            "data": context,
        }
        if snippet:
            payload["highlighted_text"] = snippet
        return (
            "You are a helpful, plain-speaking personal assistant reading the user's YM // Console data.\n"
            "Answer ONLY from the verified numbers and rows in the JSON below.\n"
            "Use simple everyday English (no stiff finance or engineering jargon like 'telemetry', 'alpha', 'cohort', or 'unconfirmed_intents').\n"
            "Return strictly JSON with keys:\n"
            "- headline (string <= 150 chars)\n"
            "- bullets (array of 3 to 5 concise bullets <= 150 chars each with real dates/numbers)\n"
            "- directive (string <= 170 chars: practical next step)\n"
            "- note (string <= 90 chars: short note on what was checked)\n\n"
            f"DATA JSON:\n{json.dumps(payload, separators=(',', ':'))}"
        )

    @classmethod
    def _build_scope_context(cls, scope, question, rep, cs, selected_rows, snip, filter_context):
        if scope == "trading":
            return cls._trading_context(rep, selected_rows)
        if scope == "lab":
            return cls._lab_context(rep, selected_rows)
        if scope == "research":
            return cls._research_context(rep, selected_rows)
        if scope == "ops":
            return cls._ops_context(rep, cs, selected_rows, question=question)
        return cls._home_context(rep, cs, question=question)

    @classmethod
    def _trading_context(cls, rep, selected_rows):
        fwd = (rep.get("paper") or {}).get("forward_iex") or {}
        eq = fwd.get("equity") or []
        by_name = {e.get("portfolio"): e for e in eq}
        strat = by_name.get("strategy") or {"equity_cents": 100000, "settled_cents": 100000}
        cash = by_name.get("cash") or {"equity_cents": 100000}
        bh = by_name.get("buy_hold") or {"equity_cents": 100000}
        pending = (rep.get("paper") or {}).get("pending_intents") or []
        strat_intent = next((p for p in pending if p.get("portfolio") == "strategy"), None)
        next_move = ("Buy SPY" if strat_intent.get("target_long") else "Move to cash") if strat_intent else "Hold steady"
        diff = int(strat.get("equity_cents", 100000)) - int(cash.get("equity_cents", 100000))
        fills = fwd.get("recent_fills") or []
        coh = (rep.get("cohort") or {}).get("latest_equity") or []

        cards = [
            {"label": "Bot Account", "value": _usd(strat.get("equity_cents", 100000)), "cls": "up" if diff >= 0 else "dn"},
            {"label": "Safe Cash", "value": _usd(cash.get("equity_cents", 100000)), "cls": "up"},
            {"label": "Just Holding SPY", "value": _usd(bh.get("equity_cents", 100000)), "cls": ""},
            {"label": "Next Market Move", "value": next_move, "cls": "warn"},
        ]
        rows = list(selected_rows)[: cls.MAX_ITEMS] if selected_rows else fills[-cls.MAX_ITEMS:]
        context = {
            "latest_day": fwd.get("data_day"),
            "accounts": eq,
            "next_move": next_move,
            "fills_count": fwd.get("fills_count", 0),
            "rows": rows,
            "four_fund_mix": coh[:20],
        }
        bullets = [
            f"Fake-money bot is at {_usd(strat.get('equity_cents', 100000))} vs {_usd(cash.get('equity_cents', 100000))} untouched cash ({_usd(diff)} difference).",
            f"Simply buying and holding SPY over the same days sits at {_usd(bh.get('equity_cents', 100000))}.",
            f"Completed trades so far: {fwd.get('fills_count', 0)} · Latest market day checked: {fwd.get('data_day') or 'None yet'}.",
            f"4-fund mix test: {len(coh)} active funds tracked." if coh else "4-fund mix test is queued to start its first weekday run.",
        ]
        local = {
            "headline": f"Bot account is {_usd(strat.get('equity_cents', 100000))} ({_usd(diff)} vs cash); next open move is {next_move}.",
            "bullets": bullets,
            "directive": f"Everything is simulated with zero borrowing. Watch the next market open ({next_move}).",
            "note": f"Built-in summary ({len(rows)} trade rows checked)",
        }
        return cards, context, local

    @classmethod
    def _lab_context(cls, rep, selected_rows):
        lab = rep.get("lab") or {}
        trials = list(selected_rows)[: cls.MAX_ITEMS] if selected_rows else (lab.get("top_trials") or [])[: cls.MAX_ITEMS]
        total = int(lab.get("trials") or len(trials) or 0)
        passed = int(lab.get("passed") or 0)
        best = max(trials, key=lambda t: t.get("excess_vs_bh_cents", -10**9)) if trials else None
        worst = min(trials, key=lambda t: t.get("excess_vs_bh_cents", 10**9)) if trials else None
        min_dd = min((t.get("max_drawdown_bps", 0) for t in trials), default=0)

        cards = [
            {"label": "Ideas Tested", "value": str(total), "cls": ""},
            {"label": "Beat Cash & SPY", "value": f"{passed} YES", "cls": "up" if passed else "warn"},
            {"label": "Best Extra Gain", "value": _usd(best.get("excess_vs_bh_cents", 0)) if best else "$0.00", "cls": "up" if best and best.get("excess_vs_bh_cents", 0) >= 0 else "dn"},
            {"label": "Smallest Dip", "value": f"{min_dd / 100:.2f}%", "cls": ""},
        ]
        bullets = [
            f"{passed} out of {total} tested rule ideas beat both untouched cash and just holding SPY after 0.03% fees.",
        ]
        if best:
            bullets.append(f"Top idea '{best.get('trial')}' finished {_usd(best.get('excess_vs_bh_cents', 0))} vs holding with a {best.get('max_drawdown_bps', 0) / 100:.2f}% dip.")
        if worst and worst is not best:
            bullets.append(f"Weakest idea '{worst.get('trial')}' lagged holding by {_usd(worst.get('excess_vs_bh_cents', 0))}.")
        local = {
            "headline": f"{passed} of {total} past strategy tests beat holding SPY after fees.",
            "bullets": bullets,
            "directive": "Only promote rules that beat both cash and buy-and-hold after realistic fees and dips.",
            "note": f"Built-in summary ({len(trials)} test runs checked)",
        }
        return cards, {"summary": {"trials": total, "passed": passed}, "trials": trials}, local

    @classmethod
    def _research_context(cls, rep, selected_rows):
        res = rep.get("research") or {}
        edgar = res.get("sec_edgar") or {}
        filings = edgar.get("recent_filings") or []
        news = res.get("recent_news") or []
        ai_sig = (rep.get("ai_signals") or {}).get("recent") or []
        counts = res.get("item_counts") or {}
        total_items = sum(int(v or 0) for v in counts.values())

        cards = [
            {"label": "SEC Filings", "value": str(edgar.get("filings_count") or len(filings)), "cls": "up"},
            {"label": "Stock News", "value": str(counts.get("Alpaca news") or len(news)), "cls": ""},
            {"label": "AI Takeaways", "value": str((rep.get("ai_signals") or {}).get("count") or len(ai_sig)), "cls": "warn"},
            {"label": "Saved Items", "value": str(total_items), "cls": ""},
        ]
        scoped_rows = list(selected_rows)[: cls.MAX_ITEMS] if selected_rows else (filings[:20] + news[:20] + ai_sig[:20])
        bullets = [
            f"Tracking {edgar.get('tracked_checked', 0)} companies on SEC EDGAR ({edgar.get('filings_count', 0)} filings saved, {edgar.get('errors', 0)} feed errors).",
            f"News wire holds {counts.get('Alpaca news', 0)} stock stories and {counts.get('arXiv quantitative finance', 0)} research papers.",
        ]
        if filings:
            f0 = filings[0]
            bullets.append(f"Latest SEC filing: {f0.get('symbol')} Form {f0.get('form')} ({str(f0.get('acceptance_utc') or f0.get('filing_date') or '')[:10]}).")
        if ai_sig:
            s0 = ai_sig[0]
            bullets.append(f"Latest AI takeaway: {s0.get('symbol')} ({s0.get('direction')}, {s0.get('confidence')}%) — {str(s0.get('fact_summary') or '')[:90]}.")
        local = {
            "headline": f"Research database holds {total_items} items ({edgar.get('filings_count', 0)} SEC filings, {len(ai_sig)} recent AI takeaways).",
            "bullets": bullets,
            "directive": "Filter or highlight specific filings or news rows above to zoom in on one company.",
            "note": f"Built-in summary ({len(scoped_rows)} items checked)",
        }
        return cards, {"counts": counts, "filings": filings[:30], "news": news[:30], "ai_signals": ai_sig[:30], "selected": scoped_rows[:40]}, local

    @staticmethod
    def _device_bullets(devices):
        lines = []
        for d in devices:
            status = "ONLINE" if d.get("online") else f"OFFLINE ({d.get('last_seen_label') or 'away'})"
            gpu = d.get("gpu_name") or "No dedicated GPU"
            procs = ", ".join(p.get("name", "") for p in (d.get("top_processes") or [])[:3] if p.get("name")) or "idle"
            lines.append(
                f"{d.get('role') or d.get('hostname')} ({d.get('hostname')}): {status} · CPU {d.get('cpu_pct', 0)}% · RAM {d.get('ram_used_gb', 0)}/{d.get('ram_total_gb', 0)} GB · {gpu} · Top: {procs}."
            )
        return lines

    @staticmethod
    def _is_device_question(question):
        ql = str(question or "").lower()
        return any(k in ql for k in ("pc", "laptop", "computer", "workstation", "gpu", "ram", "vram", "device", "fleet", "running", "online"))

    @classmethod
    def _ops_context(cls, rep, cs, selected_rows, *, question=""):
        alerts = rep.get("alerts") or []
        latest = (rep.get("paper") or {}).get("latest_run") or {}
        srv = (cs.get("external") or {}).get("server") or {}
        tiles = cs.get("tiles") or []
        devices = cs.get("devices") or []
        mem_txt = f"{srv['mem_used_mb']}/{srv['mem_total_mb']} MB" if srv.get("mem_used_mb") is not None else "Healthy"
        waiting = len((rep.get("paper") or {}).get("unconfirmed_intents") or [])

        cards = [
            {"label": "System Health", "value": str(rep.get("status") or "OK"), "cls": "up" if rep.get("status") == "OK" else "dn"},
            {"label": "Warnings", "value": str(len(alerts)), "cls": "dn" if alerts else "up"},
            {"label": "Server RAM", "value": mem_txt, "cls": "up"},
            {"label": "Waiting Orders", "value": str(waiting), "cls": "dn" if waiting else "up"},
        ]
        bullets = [
            f"Server status is {rep.get('status', 'OK')} with {len(alerts)} active warnings and {waiting} waiting orders.",
            f"Droplet memory: {mem_txt} · 1m CPU load: {srv.get('load_1m', '—')} · Disk free: {srv.get('disk_free_gb', '—')} GB.",
            f"Console has {len(tiles)} registered tiles and {len(cs.get('watchlist') or [])} watched tickers auto-syncing.",
        ]
        dev_lines = cls._device_bullets(devices)
        if dev_lines:
            bullets = dev_lines + bullets
        if alerts:
            bullets.append(f"Top warning: {alerts[0].get('code')} — {str(alerts[0].get('message') or '')[:90]}.")

        if devices and cls._is_device_question(question):
            on_cnt = sum(1 for d in devices if d.get("online"))
            d0 = devices[0]
            headline = f"{d0.get('role') or d0.get('hostname')} is {'ONLINE' if d0.get('online') else 'OFFLINE'} ({on_cnt}/{len(devices)} devices active; CPU {d0.get('cpu_pct', 0)}%, RAM {d0.get('ram_used_gb', 0)}/{d0.get('ram_total_gb', 0)} GB)."
        else:
            headline = f"All systems {rep.get('status', 'OK')} ({len(alerts)} warnings, droplet RAM {mem_txt})."
        local = {
            "headline": headline,
            "bullets": bullets[:5],
            "directive": "Check any warning rows below if status flips from OK, otherwise background timers are running normally.",
            "note": f"Built-in summary ({len(tiles)} tiles, {len(devices)} devices & {len(alerts)} alerts checked)",
        }
        return cards, {"status": rep.get("status"), "alerts": alerts, "server": srv, "devices": devices, "latest_run": latest, "tiles": tiles[:30]}, local

    @classmethod
    def _home_context(cls, rep, cs, *, question=""):
        fs = cs.get("fit_summary") or {}
        fg = cs.get("fit_goals") or {}
        srv = (cs.get("external") or {}).get("server") or {}
        mc = cs.get("macro") or (cs.get("external") or {}).get("macro") or {}
        fwd = (rep.get("paper") or {}).get("forward_iex") or {}
        strat = next((e for e in (fwd.get("equity") or []) if e.get("portfolio") == "strategy"), {"equity_cents": 100000})
        wk_min = fs.get("week_minutes") or 0
        wk_goal = fg.get("weekly_minutes_goal") or 270
        rec = fs.get("latest_recovery_pct")
        alerts = rep.get("alerts") or []
        devices = cs.get("devices") or []

        cards = [
            {"label": "System", "value": f"{rep.get('status', 'OK')} · {len(alerts)} err", "cls": "up" if not alerts else "dn"},
            {"label": "Weekly Fit", "value": f"{wk_min}/{wk_goal}m", "cls": "up" if wk_min >= wk_goal else "warn"},
            {"label": "WHOOP Rec", "value": f"{rec}%" if rec is not None else "—", "cls": "up" if (rec or 0) >= 67 else ("warn" if (rec or 0) >= 34 else "dn")},
            {"label": "Paper Bot", "value": _usd(strat.get("equity_cents", 100000)), "cls": ""},
        ]
        bullets = [
            f"Fitness this week: {wk_min}/{wk_goal} active min, {fs.get('week_strength_workouts', 0)}/{fg.get('weekly_strength_goal', 3)} lifting days, latest weight {fs.get('latest_weight_lbs') or '—'} lb.",
            f"Recovery & sleep: {rec if rec is not None else '—'}% recovered · 7-day avg sleep {fs.get('avg_sleep_7d') or '—'}h · avg bedtime {fs.get('avg_bedtime_7d') or '—'}.",
            f"Trading & markets: NYSE is {mc.get('market_state', '—')} ({mc.get('countdown', '—')}); fake-money bot sits at {_usd(strat.get('equity_cents', 100000))}.",
            f"Server health: {rep.get('status', 'OK')} with {len(alerts)} alerts · RAM {srv.get('mem_used_mb', '—')}/{srv.get('mem_total_mb', '—')} MB.",
        ]
        dev_lines = cls._device_bullets(devices)
        if dev_lines:
            bullets = dev_lines[:2] + bullets
        if devices and cls._is_device_question(question):
            d0 = devices[0]
            headline = f"{d0.get('role') or d0.get('hostname')} is {'ONLINE' if d0.get('online') else 'OFFLINE'} ({d0.get('last_seen_label') or '—'}): CPU {d0.get('cpu_pct', 0)}%, RAM {d0.get('ram_used_gb', 0)}/{d0.get('ram_total_gb', 0)} GB."
        else:
            headline = f"Console is {rep.get('status', 'OK')}: {wk_min}/{wk_goal}m trained this week, {rec if rec is not None else '—'}% recovered, bot at {_usd(strat.get('equity_cents', 100000))}."
        local = {
            "headline": headline,
            "bullets": bullets[:5],
            "directive": "Open Fit Dash (/fit) to log today's session or check Trading Bot for the next market-open move.",
            "note": "Built-in daily overview across all console tiles",
        }
        return cards, {"fit_summary": fs, "fit_goals": fg, "macro": mc, "server": srv, "devices": devices, "paper_strategy": strat, "alerts": alerts}, local


class QuickLogParser:
    """Extracts structured Fit Dash entries from messy text or scale/whiteboard photos."""

    @classmethod
    def parse(cls, *, text="", image_b64="", image_mime="image/jpeg", today_iso=None, timeout=10.0, opener=None):
        raw_text = str(text or "").strip()[:1500]
        has_img = bool(str(image_b64 or "").strip())
        if not raw_text and not has_img:
            raise ValueError("Paste workout/weight text or attach a photo first")
        today = today_iso or _utc_now().date().isoformat()

        if GeminiRestClient.is_configured():
            try:
                prompt = (
                    f"Extract a fitness or weight check-in log from the user's note and/or photo. Today is {today}.\n"
                    "Return strictly JSON with keys:\n"
                    "- log_date (YYYY-MM-DD, default today)\n"
                    "- entry_kind ('workout', 'metric', or 'both')\n"
                    "- category ('strength', 'cardio', 'hiit', 'mobility', 'sport', 'metrics', or 'other')\n"
                    "- activity (short plain name like 'Upper Body Lift', 'Run', 'Weight Check-In')\n"
                    "- duration_min (integer >= 0)\n"
                    "- sets (integer or null)\n"
                    "- reps (integer or null)\n"
                    "- load_lbs (number or null)\n"
                    "- distance_mi (number or null)\n"
                    "- weight_lbs (number or null)\n"
                    "- sleep_hours (number or null)\n"
                    "- notes (short plain summary)\n\n"
                    f"USER NOTE: {raw_text or '(see attached photo)'}"
                )
                parsed, model_id, in_tok, out_tok, cost_mc = GeminiRestClient.generate_json(
                    prompt,
                    image_b64=image_b64 if has_img else None,
                    image_mime=image_mime,
                    timeout=timeout,
                    opener=opener,
                )
                return {
                    "ok": True,
                    "backend": "gemini",
                    "model": model_id,
                    "cost_microcents": cost_mc,
                    "entry": cls._normalize_entry(parsed, today, fallback_notes=raw_text),
                }
            except (HTTPError, URLError, TimeoutError, ValueError, KeyError, IndexError):
                if has_img and not raw_text:
                    raise ValueError("Photo parsing requires GEMINI_API_KEY in /etc/trading-paper/github.env")

        if has_img and not raw_text:
            raise ValueError("Photo parsing requires GEMINI_API_KEY in /etc/trading-paper/github.env")

        entry = cls._offline_parse_text(raw_text, today)
        return {
            "ok": True,
            "backend": "local_parser",
            "model": "deterministic-v1",
            "cost_microcents": 0,
            "entry": entry,
        }

    @staticmethod
    def _normalize_entry(data, today, fallback_notes=""):
        kind = str(data.get("entry_kind") or "workout").lower()
        if kind not in ("workout", "metric", "both"):
            kind = "workout"
        cat = str(data.get("category") or "other").lower()
        if cat not in ("strength", "cardio", "hiit", "mobility", "sport", "metrics", "other"):
            cat = "other"
        return {
            "log_date": str(data.get("log_date") or today)[:10],
            "entry_kind": kind,
            "category": cat,
            "activity": str(data.get("activity") or "Quick Log").strip()[:60],
            "duration_min": max(0, int(data.get("duration_min") or 0)),
            "sets": int(data["sets"]) if data.get("sets") not in (None, "") else None,
            "reps": int(data["reps"]) if data.get("reps") not in (None, "") else None,
            "load_lbs": float(data["load_lbs"]) if data.get("load_lbs") not in (None, "") else None,
            "distance_mi": float(data["distance_mi"]) if data.get("distance_mi") not in (None, "") else None,
            "weight_lbs": float(data["weight_lbs"]) if data.get("weight_lbs") not in (None, "") else None,
            "sleep_hours": float(data["sleep_hours"]) if data.get("sleep_hours") not in (None, "") else None,
            "notes": str(data.get("notes") or fallback_notes).strip()[:160],
        }

    @classmethod
    def _offline_parse_text(cls, text, today):
        low = text.lower()
        date_m = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", text)
        log_date = date_m.group(1) if date_m else today
        dur_m = re.search(r"(\d+)\s*(?:min|mins|minute|minutes|m\b)", low)
        duration = int(dur_m.group(1)) if dur_m else 0

        wt_m = re.search(r"(?:weigh(?:ed|t)?|scale|bw)\s*[:=]?\s*(\d{2,3}(?:\.\d+)?)\s*(?:lb|lbs)?", low)
        if not wt_m:
            wt_m = re.search(r"(\d{2,3}\.\d+)\s*(?:lb|lbs)\b", low)
        weight = float(wt_m.group(1)) if wt_m else None

        sr_m = re.search(r"(\d+)\s*[x×]\s*(\d+)", low)
        sets = int(sr_m.group(1)) if sr_m else None
        reps = int(sr_m.group(2)) if sr_m else None
        load_lbs = None
        if sr_m and sets and sets > 25:
            # Patterns like "185x5" mean 185 lbs x 5 reps
            load_lbs = float(sets)
            sets = None
        else:
            ld_m = re.search(r"(?:@|at|bench|squat|deadlift|press|lift)\s*(\d{2,3}(?:\.\d+)?)\s*(?:lb|lbs)?", low)
            if ld_m and float(ld_m.group(1)) != weight:
                load_lbs = float(ld_m.group(1))

        dist_m = re.search(r"(\d+(?:\.\d+)?)\s*(?:mi|mile|miles)\b", low)
        dist = float(dist_m.group(1)) if dist_m else None

        slp_m = re.search(r"(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hour|hours)\s*sleep", low)
        sleep_h = float(slp_m.group(1)) if slp_m else None

        is_strength = any(k in low for k in ("lift", "bench", "squat", "deadlift", "upper", "lower", "push", "pull", "strength", "weights", "kb", "kettlebell"))
        is_cardio = any(k in low for k in ("run", "ran", "jog", "walk", "bike", "cycle", "swim", "row", "mile"))
        is_hiit = any(k in low for k in ("hiit", "sprint", "circuit", "metcon"))
        is_mob = any(k in low for k in ("stretch", "yoga", "mobility", "foam"))
        is_sport = any(k in low for k in ("soccer", "basketball", "tennis", "pickleball", "hoop"))

        if is_strength:
            cat, act = "strength", "Strength Training"
        elif is_cardio:
            cat, act = "cardio", "Cardio Session"
        elif is_hiit:
            cat, act = "hiit", "HIIT Session"
        elif is_mob:
            cat, act = "mobility", "Mobility"
        elif is_sport:
            cat, act = "sport", "Sport"
        elif weight is not None or sleep_h is not None:
            cat, act = "metrics", "Weight Check-In"
        else:
            cat, act = "other", text.split(",")[0].strip()[:40] or "Quick Workout"

        has_workout = duration > 0 or is_strength or is_cardio or is_hiit or is_mob or is_sport or dist is not None or sets is not None or load_lbs is not None
        has_metric = weight is not None or sleep_h is not None
        if not has_workout and not has_metric:
            raise ValueError("Could not recognize a workout, weight, or sleep metric in text")
        kind = "both" if (has_workout and has_metric) else ("metric" if has_metric else "workout")

        return cls._normalize_entry(
            {
                "log_date": log_date,
                "entry_kind": kind,
                "category": cat,
                "activity": act,
                "duration_min": duration,
                "sets": sets,
                "reps": reps,
                "load_lbs": load_lbs,
                "distance_mi": dist,
                "weight_lbs": weight,
                "sleep_hours": sleep_h,
                "notes": text,
            },
            today,
            fallback_notes=text,
        )


class MorningBriefingService:
    """Cache Jarvis decisions alongside the legacy headline, bullets and directive."""

    CACHE_KEY = "morning_briefing"
    TTL_SECONDS = 3600

    def __init__(self, store, ttl_seconds=3600):
        self.store = store
        self.ttl_seconds = ttl_seconds

    def get_briefing(self, report, console_state, *, force=False, now=None, opener=None, read_only=False, inbox=None):
        cur = now or _utc_now()
        jobs = jarvis.read_job_receipts(self.store.db_path.parent)
        snapshot = inbox or self.store.get_inbox_jarvis_snapshot(cur)
        console_state = {**(console_state or {}), "inbox": snapshot}
        items = jarvis.collect_attention_items(report, console_state, now=cur, jobs=jobs)
        triage = jarvis.apply_jarvis_triage(items)
        cache = (console_state or {}).get("external") or {}
        cached = cache.get(self.CACHE_KEY) or {}
        if (not force and self._is_fresh(cached, cur) and cached.get("triage") == triage
                and all(cached.get(k) for k in ("headline", "text", "footer", "backend"))):
            return cached

        brief = jarvis.generate_jarvis_briefing(triage, use_llm=not read_only, opener=opener)
        payload = {
            **brief, "triage": triage,
            "bullets": [i["summary"] for i in triage["needs_call"]] or [brief["footer"]],
            "directive": brief["footer"],
            "as_of_utc": cur.isoformat(timespec="seconds"),
        }
        if not read_only:
            self.store.save_external_cache(self.CACHE_KEY, payload)
        return payload

    def refresh_if_stale(self, report_fn, state_fn, *, now=None, opener=None):
        """Check cache freshness first; only collect full report/state when stale."""
        cur = now or _utc_now()
        cached = (self.store.get_external_cache() or {}).get(self.CACHE_KEY) or {}
        if self._is_fresh(cached, cur):
            return cached
        return self.get_briefing(report_fn(), state_fn(), force=True, now=cur, opener=opener)

    def _is_fresh(self, entry, now):
        stamp = (entry or {}).get("_fetched_utc") or (entry or {}).get("as_of_utc") or ""
        if not isinstance(stamp, str) or not stamp or not entry.get("bullets"):
            return False
        try:
            dt = datetime.fromisoformat(stamp)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return 0 <= (now - dt).total_seconds() < self.ttl_seconds
        except ValueError:
            return False
