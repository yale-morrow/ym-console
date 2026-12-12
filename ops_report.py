"""Read-only operational health and reporting for trading paper and research databases."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
import sqlite3
import sys

import ai_signals


def _ro_connect(path):
    return closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True))


def _parse_iso(value):
    if not value:
        return None
    stamp = datetime.fromisoformat(value)
    return stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def _age_hours(stamp_str, as_of):
    try:
        stamp = _parse_iso(stamp_str)
    except (ValueError, TypeError, OverflowError):
        return None
    if stamp is None or stamp > as_of:
        return None
    return (as_of - stamp).total_seconds() / 3600.0


def _add_alert(alerts, level, component, code, message):
    alerts.append({
        "level": level,
        "component": component,
        "code": code,
        "message": message,
    })


class _InvalidPayload(ValueError):
    """A stored record cannot safely be shown in the report."""


def _run_payload(raw):
    if not isinstance(raw, str):
        raise _InvalidPayload("Expected JSON text")
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise _InvalidPayload("Expected a run object")
    return payload


def _summarize_run(row, alerts, as_of, max_age):
    run_id, source, recorded, status, data_day, payload_raw = row
    payload = _run_payload(payload_raw)
    age_h = _age_hours(recorded, as_of)
    if status != "success":
        _add_alert(alerts, "FAIL", "paper", "blocked_run",
                   f"Latest run {run_id} ({source}) status={status}: {payload.get('error', 'unknown error')}")
    elif age_h is None:
        _add_alert(alerts, "DEGRADED", "paper", "invalid_run_timestamp",
                   f"Latest run {run_id} has a missing, invalid or future timestamp")
    elif age_h > max_age:
        _add_alert(alerts, "DEGRADED", "paper", "stale_run",
                   f"Latest run {run_id} is {age_h:.1f}h old (limit {max_age}h)")
    return {
        "id": run_id, "source": source, "recorded": recorded, "status": status,
        "data_day": data_day, "age_hours": round(age_h, 2) if age_h is not None else None,
        "error": payload.get("error"),
    }


def _forward_equity(rows, data_day):
    """Compare portfolios only when all three belong to the same session."""
    by_session = {}
    current = []
    for row in rows:
        if (not isinstance(row, list) or len(row) != 7
                or not isinstance(row[0], str) or not isinstance(row[1], str)
                or any(type(row[i]) is not int for i in (2, 3, 5, 6))):
            raise _InvalidPayload("Invalid forward equity record")
        session, name, value, cash, shares, _, cost = row
        portfolios = by_session.setdefault(session, {})
        if name in portfolios or session > data_day:
            raise _InvalidPayload("Duplicate or future forward equity record")
        portfolios[name] = value
        if session == data_day:
            current.append({"portfolio": name, "equity_cents": value, "settled_cents": cash,
                            "shares": shares, "costs_cents": cost})
    required = ("strategy", "cash", "buy_hold")
    history = [
        {"session": session, **{name: values[name] for name in required}}
        for session, values in sorted(by_session.items())
        if all(name in values for name in required)
    ]
    return current, history[-30:], len(by_session) - len(history)


def _inspect_paper(paper_db, alerts, as_of, max_paper_age_hours):
    summary = {"present": False}
    path = Path(paper_db)
    if not path.exists():
        _add_alert(alerts, "FAIL", "paper", "missing_db", f"Paper database missing: {path}")
        return summary

    summary["present"] = True
    with _ro_connect(path) as db:
        runs_table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'runs'"
        ).fetchone()
        if runs_table is None:
            _add_alert(alerts, "FAIL", "paper", "missing_runs_table", "Paper database has no runs table")
            return summary
        latest = db.execute(
            "SELECT id, source, recorded, status, data_day, payload FROM runs ORDER BY recorded DESC LIMIT 1"
        ).fetchone()
        summary["latest_forward_run"] = None
        if latest is None:
            _add_alert(alerts, "DEGRADED", "paper", "no_runs", "No runs recorded in paper database")
            summary["latest_run"] = None
        else:
            summary["latest_run"] = _summarize_run(latest, alerts, as_of, max_paper_age_hours)
            if summary["latest_run"]["source"] == "forward-iex":
                summary["latest_forward_run"] = summary["latest_run"]
            else:
                # A fixture or research replay cannot establish forward job health.
                latest_forward = db.execute(
                    "SELECT id, source, recorded, status, data_day, payload FROM runs "
                    "WHERE source='forward-iex' ORDER BY recorded DESC LIMIT 1"
                ).fetchone()
                if latest_forward:
                    summary["latest_forward_run"] = _summarize_run(
                        latest_forward, alerts, as_of, max_paper_age_hours
                    )

        fwd = db.execute(
            "SELECT id, source, recorded, data_day, payload FROM runs "
            "WHERE status='success' AND source='forward-iex' ORDER BY data_day DESC, recorded DESC LIMIT 1"
        ).fetchone()
        if fwd:
            fwd_id, _, fwd_rec, fwd_day, fwd_raw = fwd
            age_h = _age_hours(fwd_rec, as_of)
            fwd_data = _run_payload(fwd_raw)
            if (not isinstance(fwd_day, str) or not fwd_day
                    or any(not isinstance(fwd_data.get(key, []), list) for key in ("skips", "fills", "equity"))):
                raise _InvalidPayload("Invalid forward result")
            skips = fwd_data.get("skips") or []
            if skips:
                _add_alert(
                    alerts, "DEGRADED", "paper", "skipped_orders",
                    f"{len(skips)} skipped order(s) in {fwd_id}; latest={skips[-1]}",
                )
            day_equity, eq_hist, incomplete = _forward_equity(fwd_data.get("equity", []), fwd_day)
            if not day_equity:
                _add_alert(alerts, "DEGRADED", "paper", "missing_equity",
                           f"No forward equity recorded for {fwd_day}")
            summary["forward_iex"] = {
                "id": fwd_id,
                "recorded": fwd_rec,
                "age_hours": round(age_h, 2) if age_h is not None else None,
                "data_day": fwd_day,
                "fills_count": len(fwd_data.get("fills", [])),
                "recent_fills": (fwd_data.get("fills") or [])[-10:],
                "skips": skips,
                "equity": day_equity,
                "equity_history": eq_hist,
                "incomplete_sessions": incomplete,
            }
        else:
            summary["forward_iex"] = None

        unconfirmed = db.execute(
            """SELECT i.session, i.portfolio, i.created_utc, i.open_utc
               FROM forward_intents i
               LEFT JOIN forward_confirmations c USING(session, portfolio)
               WHERE c.observed_utc IS NULL
               ORDER BY i.session, i.portfolio"""
        ).fetchall()
        if unconfirmed:
            _add_alert(
                alerts, "FAIL", "paper", "unconfirmed_intent",
                f"{len(unconfirmed)} forward intent(s) lack confirmation: {unconfirmed[0][0]}/{unconfirmed[0][1]}",
            )
        summary["unconfirmed_intents"] = [
            {"session": s, "portfolio": p, "created_utc": cr, "open_utc": op}
            for s, p, cr, op in unconfirmed
        ]
        summary["pending_intents"] = [
            {"session": s, "portfolio": p, "open_utc": op, "target_long": bool(tl)}
            for s, p, op, tl in db.execute(
                """SELECT session, portfolio, open_utc, target_long FROM forward_intents
                   WHERE open_utc > ? AND session NOT LIKE 'invalidated/%'
                   ORDER BY open_utc, portfolio""",
                (as_of.isoformat(timespec="microseconds"),),
            ).fetchall()
        ]
    return summary


def _feed_health(alerts, kind, label, checked, last_success, error, as_of, max_age):
    age_h = _age_hours(last_success, as_of)
    if error is not None:
        status = "ERROR"
        _add_alert(alerts, "DEGRADED", "research", f"{kind}_error", f"{label}: {error}")
    elif age_h is None:
        status = "INVALID" if last_success else "NEVER"
        reason = "has an invalid or future success timestamp" if last_success else "has never succeeded"
        _add_alert(alerts, "DEGRADED", "research", f"stale_{kind}", f"{label} {reason}")
    elif age_h > max_age:
        status = "STALE"
        _add_alert(alerts, "DEGRADED", "research", f"stale_{kind}", f"{label} last succeeded {age_h:.1f}h ago")
    else:
        status = "OK"
    return {
        "status": status, "checked": checked, "last_success": last_success,
        "age_hours": round(age_h, 2) if age_h is not None else None, "error": error,
    }


def _inspect_research(research_db, alerts, as_of, max_research_age_hours):
    summary = {"present": False}
    path = Path(research_db)
    if not path.exists():
        _add_alert(alerts, "DEGRADED", "research", "missing_db", f"Research database missing: {path}")
        return summary

    summary["present"] = True
    with _ro_connect(path) as db:
        checks = db.execute(
            "SELECT source, checked, last_success, error, entries FROM checks ORDER BY source"
        ).fetchall()
        sources = [
            {"source": source, "entries": entries,
             **_feed_health(alerts, "feed", source, checked, last_success, error, as_of, max_research_age_hours)}
            for source, checked, last_success, error, entries in checks
        ]
        if not sources:
            _add_alert(alerts, "DEGRADED", "research", "no_feed_checks", "No research feed checks recorded")
        elif all(row["status"] == "ERROR" for row in sources):
            _add_alert(alerts, "FAIL", "research", "all_feeds_failed", "All research RSS/Atom feeds failed")
        summary["sources"] = sources

        has_news = db.execute("SELECT 1 FROM sqlite_master WHERE name='market_news'").fetchone()
        if has_news:
            news = db.execute("SELECT checked, last_success, error FROM market_news WHERE id=1").fetchone()
            if news:
                summary["market_news"] = _feed_health(
                    alerts, "news", "Watchlist news", *news, as_of, max_research_age_hours
                )
            else:
                _add_alert(alerts, "DEGRADED", "research", "no_news_checks", "No watchlist news checks recorded")
        has_items = db.execute("SELECT 1 FROM sqlite_master WHERE name='research_items_v1'").fetchone()
        if has_items:
            summary["item_counts"] = dict(
                db.execute("SELECT delivery, count(*) FROM research_items_v1 GROUP BY delivery").fetchall()
            )
            summary["recent_news"] = [
                {"title": t, "publisher": pub, "published": pdate, "symbols": json.loads(syms)}
                for t, pub, pdate, syms in db.execute(
                    """SELECT title, publisher, published, symbols FROM research_items_v1
                       WHERE delivery='Alpaca news'
                       ORDER BY coalesce(published, first_seen) DESC LIMIT 15"""
                ).fetchall()
            ]
        has_sec = db.execute("SELECT 1 FROM sqlite_master WHERE name='sec_checks_v1'").fetchone()
        if has_sec:
            sec_rows = db.execute(
                "SELECT symbol, checked_utc, last_success_utc, error FROM sec_checks_v1 ORDER BY symbol"
            ).fetchall()
            sec_errors = [row for row in sec_rows if row[3] is not None]
            for sym, _, _, err in sec_errors:
                _add_alert(alerts, "DEGRADED", "research", "sec_edgar_error", f"SEC EDGAR {sym}: {err}")
            # Issuers rotate in bounded batches. Check the poller, not every issuer's age.
            good = [(age, stamp) for _, _, stamp, _ in sec_rows if (age := _age_hours(stamp, as_of)) is not None]
            age_h, last_success = min(good, default=(None, None))
            if sec_rows and (age_h is None or age_h > max_research_age_hours):
                _add_alert(alerts, "DEGRADED", "research", "stale_sec", "No recent valid SEC EDGAR sync")
            summary["sec_edgar"] = {
                "tracked_checked": len(sec_rows),
                "last_success": last_success,
                "age_hours": round(age_h, 2) if age_h is not None else None,
                "errors": len(sec_errors),
                "filings_count": db.execute("SELECT count(*) FROM sec_filings_v1").fetchone()[0],
                "recent_filings": [
                    {"symbol": s, "form": f, "filing_date": fd, "acceptance_utc": ac, "title": ti}
                    for s, f, fd, ac, ti in db.execute(
                        "SELECT symbol, form, filing_date, acceptance_utc, title FROM sec_filings_v1 ORDER BY acceptance_utc DESC LIMIT 15"
                    ).fetchall()
                ],
            }
    return summary


def _inspect_cohort(cohort_db, alerts):
    path = Path(cohort_db)
    if not path.exists():
        return {"present": False}
    with _ro_connect(path) as db:
        missed = db.execute(
            "SELECT cohort, arm, session FROM intents WHERE status='missed_deadline' ORDER BY session"
        ).fetchall()
        if missed:
            _add_alert(
                alerts, "DEGRADED", "cohort", "missed_deadline",
                f"{len(missed)} cohort intent(s) missed deadline (latest: {missed[-1]})",
            )
        latest_eod = db.execute(
            """SELECT cohort, arm, session, nav_cents, settled_cents, unsettled_cents, receivable_cents
               FROM equity_history e
               WHERE session = (SELECT MAX(session) FROM equity_history e2 WHERE e2.cohort=e.cohort AND e2.arm=e.arm)
               ORDER BY cohort, arm"""
        ).fetchall()
        return {
            "present": True,
            "missed_deadlines": [{"cohort": c, "arm": a, "session": s} for c, a, s in missed],
            "latest_equity": [
                {
                    "cohort": c, "arm": a, "session": s, "nav_cents": nav,
                    "settled_cents": st, "unsettled_cents": un, "receivable_cents": rec,
                }
                for c, a, s, nav, st, un, rec in latest_eod
            ],
        }


def _inspect_lab(lab_db):
    path = Path(lab_db)
    if not path.exists():
        return {"present": False}
    with _ro_connect(path) as db:
        has_trials = db.execute("SELECT 1 FROM sqlite_master WHERE name='trials'").fetchone()
        if not has_trials:
            return {"present": True, "trials": 0, "passed": 0}
        candidates = []
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='holdout_receipts'").fetchone():
            candidates = [{"trial": row[0]} for row in db.execute("""
                SELECT substr(t.trial_key,1,10) FROM trials t
                JOIN holdout_receipts h USING(campaign_id, trial_key)
                JOIN campaigns c USING(campaign_id)
                WHERE t.passed_gate=1 AND h.status='scored'
                  AND h.holdout_pnl_cents > 0 AND h.holdout_pnl_cents > h.holdout_bh_pnl_cents
                  AND json_valid(h.holdout_metrics_json)
                  AND json_extract(h.holdout_metrics_json,'$.max_drawdown_bps') <= c.max_drawdown_bps
                ORDER BY h.sealed_utc DESC LIMIT 12
            """)]
        total = db.execute("SELECT COUNT(*) FROM trials").fetchone()[0]
        passed = db.execute("SELECT COUNT(*) FROM trials WHERE passed_gate=1").fetchone()[0]
        top = db.execute(
            """SELECT campaign_id, substr(trial_key, 1, 10), status, net_pnl_cents, excess_vs_bh_cents, max_drawdown_bps, passed_gate
               FROM trials ORDER BY excess_vs_bh_cents DESC LIMIT 12"""
        ).fetchall()
        return {
            "present": True,
            "trials": total, "promotion_candidates": candidates,
            "passed": passed,
            "top_trials": [
                {
                    "campaign_id": c, "trial": t, "status": st,
                    "net_pnl_cents": pnl, "excess_vs_bh_cents": ex,
                    "max_drawdown_bps": dd, "passed_gate": bool(pg),
                }
                for c, t, st, pnl, ex, dd, pg in top
            ],
        }


def _inspect_component(name, alerts, inspect, path, *args):
    """Keep the rest of the health report available when one store is unreadable."""
    try:
        return inspect(path, *args)
    except (OSError, sqlite3.Error) as exc:
        busy = getattr(exc, "sqlite_errorname", None) in ("SQLITE_BUSY", "SQLITE_LOCKED")
        code = "database_busy" if busy else "database_error"
        message = f"Could not read {name} database ({type(exc).__name__})"
    except (_InvalidPayload, json.JSONDecodeError, UnicodeError):
        code = "invalid_payload"
        message = f"Malformed data in {name} database"
    level = "FAIL" if name in ("paper", "research") else "DEGRADED"
    _add_alert(alerts, level, name, code, message)
    return {"present": path.is_file(), "error": code}


def collect_report(paper_db, research_db=None, cohort_db=None, lab_db=None, *, as_of=None,
                   max_research_age_hours=6.0, max_paper_age_hours=96.0):
    """Collect read-only operational health and status across paper, research, cohort, and lab DBs."""
    now = (as_of or datetime.now(timezone.utc)).astimezone(timezone.utc)
    paper_path = Path(paper_db)
    research_path = Path(research_db) if research_db else paper_path.with_name("research.sqlite")
    cohort_path = Path(cohort_db) if cohort_db else paper_path.with_name("cohort.sqlite")
    lab_path = Path(lab_db) if lab_db else paper_path.with_name("lab.sqlite")
    alerts = []

    paper = _inspect_component("paper", alerts, _inspect_paper, paper_path, alerts, now, max_paper_age_hours)
    research = _inspect_component("research", alerts, _inspect_research, research_path, alerts, now, max_research_age_hours)
    cohort = _inspect_component("cohort", alerts, _inspect_cohort, cohort_path, alerts)
    lab = _inspect_component("lab", alerts, _inspect_lab, lab_path)
    if research.get("error") in ("database_error", "database_busy"):
        signals = {"present": research["present"], "error": research["error"]}
    else:
        signals = _inspect_component("ai_signals", alerts, ai_signals.summarize_signals, research_path)

    levels = {alert["level"] for alert in alerts}
    status = "FAIL" if "FAIL" in levels else "DEGRADED" if "DEGRADED" in levels else "OK"
    return {
        "generated_utc": now.isoformat(timespec="seconds"),
        "status": status,
        "alerts": alerts,
        "paper": paper,
        "research": research,
        "cohort": cohort,
        "lab": lab,
        "ai_signals": signals,
    }


def render_html(report):
    """Render a self-contained HTML operations and alert status page."""
    status = report["status"]
    badge_bg = {"OK": "#e3f3e9", "DEGRADED": "#fff4d9", "FAIL": "#f8e9e4"}[status]
    badge_fg = {"OK": "#155339", "DEGRADED": "#7a5300", "FAIL": "#842f27"}[status]
    parts = [
        "<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>",
        "<meta http-equiv=refresh content=30><title>Trading ops status</title>",
        "<style>body{margin:2rem auto;padding:0 1rem;max-width:64rem;font:16px system-ui;background:#f3f6f5;color:#182b25}"
        "table{width:100%;border-collapse:collapse;background:white;margin:.75rem 0}th,td{padding:.65rem;text-align:left;"
        "border-bottom:1px solid #dce5e0;white-space:nowrap}.scroll{overflow:auto}h2{margin-top:1.75rem}"
        f".badge{{display:inline-block;padding:.25rem .75rem;border-radius:1rem;font-weight:700;background:{badge_bg};color:{badge_fg}}}</style>",
        f"<main><nav><a href='/'>SPY paper</a> · <a href='/cohorts'>Cohorts</a> · "
        f"<a href='/lab'>Hypothesis lab</a> · <a href='/research'>Research monitor</a> · "
        f"<a href='/health'>JSON health</a> · <a href='/summary'>Unified API</a></nav>"
        f"<h1>Trading ops status <span class=badge>{escape(status)}</span></h1>"
        f"<p>Generated {escape(report['generated_utc'])}</p>",
    ]
    alerts = report["alerts"]
    parts.append("<h2>Active alerts</h2>")
    if not alerts:
        parts.append("<p>No active alerts.</p>")
    else:
        rows = "".join(
            f"<tr><td>{escape(a['level'])}</td><td>{escape(a['component'])}</td>"
            f"<td><code>{escape(a['code'])}</code></td><td>{escape(a['message'])}</td></tr>"
            for a in alerts
        )
        parts.append(f"<div class=scroll><table><thead><tr><th>Level</th><th>Component</th><th>Code</th><th>Message</th></tr></thead><tbody>{rows}</tbody></table></div>")

    fwd = (report["paper"] or {}).get("forward_iex")
    if fwd:
        parts.append(f"<h2>Forward IEX ({escape(fwd['data_day'])})</h2>")
        if fwd.get("incomplete_sessions"):
            parts.append(f"<p>Comparison history excludes {fwd['incomplete_sessions']} incomplete session(s).</p>")
        rows = "".join(
            f"<tr><td>{escape(r['portfolio'])}</td><td>${r['equity_cents']/100:,.2f}</td>"
            f"<td>${r['settled_cents']/100:,.2f}</td><td>{escape(str(r['shares']))}</td>"
            f"<td>${r['costs_cents']/100:,.2f}</td></tr>"
            for r in fwd["equity"]
        )
        parts.append(f"<div class=scroll><table><thead><tr><th>Portfolio</th><th>Equity</th><th>Settled</th><th>Shares</th><th>Costs</th></tr></thead><tbody>{rows}</tbody></table></div>")

    pending = (report["paper"] or {}).get("pending_intents") or []
    if pending:
        parts.append("<h2>Queued next-open intents</h2>")
        rows = "".join(
            f"<tr><td>{escape(p['session'])}</td><td>{escape(p['portfolio'])}</td>"
            f"<td>{escape(p['open_utc'])}</td><td>{'LONG' if p['target_long'] else 'CASH'}</td></tr>"
            for p in pending
        )
        parts.append(f"<div class=scroll><table><thead><tr><th>Session</th><th>Portfolio</th><th>Open UTC</th><th>Target</th></tr></thead><tbody>{rows}</tbody></table></div>")

    sources = (report["research"] or {}).get("sources") or []
    if sources:
        parts.append("<h2>Research feeds</h2>")
        rows = "".join(
            f"<tr><td>{escape(s['source'])}</td><td>{escape(s['error'] or s.get('status', 'UNKNOWN'))}</td>"
            f"<td>{escape(str(s['age_hours']) + 'h' if s['age_hours'] is not None else 'unknown')}</td>"
            f"<td>{s['entries']}</td></tr>"
            for s in sources
        )
        parts.append(f"<div class=scroll><table><thead><tr><th>Source</th><th>Status</th><th>Last success age</th><th>Entries</th></tr></thead><tbody>{rows}</tbody></table></div>")
    return ("".join(parts) + "</main></html>").encode()


def render_markdown(report):
    """Render a concise Markdown summary suitable for terminal or chat digests."""
    lines = [f"### Trading Ops Status: **{report['status']}** ({report['generated_utc']})"]
    if report["alerts"]:
        lines.append("\n**Alerts:**")
        for a in report["alerts"]:
            lines.append(f"- **[{a['level']}]** `{a['component']}/{a['code']}`: {a['message']}")
    else:
        lines.append("\n- No active alerts.")

    latest = (report["paper"] or {}).get("latest_run")
    if latest:
        lines.append(
            f"\n**Latest Paper Run:** `{latest['id']}` (`{latest['status']}`, "
            f"data_day=`{latest['data_day']}`, age={latest['age_hours']}h)"
        )
    fwd = (report["paper"] or {}).get("forward_iex")
    if fwd:
        eq = ", ".join(f"{r['portfolio']}=${r['equity_cents']/100:,.2f}" for r in fwd["equity"])
        lines.append(f"**Forward Equity ({fwd['data_day']}):** {eq} (fills={fwd['fills_count']})")
    pending = (report["paper"] or {}).get("pending_intents") or []
    if pending:
        queued = ", ".join(f"{p['portfolio']}->{'LONG' if p['target_long'] else 'CASH'}" for p in pending)
        lines.append(f"**Pending Open ({pending[0]['session']}):** {queued}")
    news = (report["research"] or {}).get("market_news")
    if news:
        lines.append(
            f"**Research Watchlist News:** {news['error'] or news.get('status', 'UNKNOWN')}, "
            f"last success={news['last_success'] or 'unknown'}"
        )
    sec = (report["research"] or {}).get("sec_edgar")
    if sec:
        lines.append(f"**SEC EDGAR:** tracked={sec['tracked_checked']}, filings={sec['filings_count']}, errors={sec['errors']}")
    coh = report.get("cohort") or {}
    if coh.get("present") and not coh.get("error"):
        lines.append(
            f"**Multi-ETF Cohort:** arms={len(coh.get('latest_equity', []))}, missed={len(coh.get('missed_deadlines', []))}"
        )
    lab = report.get("lab") or {}
    if lab.get("present") and not lab.get("error"):
        lines.append(f"**Hypothesis Lab:** trials={lab.get('trials', 0)}, passed_gate={lab.get('passed', 0)}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper_db")
    parser.add_argument("--research-db")
    parser.add_argument("--cohort-db")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--markdown", action="store_true")
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args(argv)
    report = collect_report(args.paper_db, args.research_db, args.cohort_db)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(render_markdown(report))
    if args.strict and report["status"] != "OK":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
