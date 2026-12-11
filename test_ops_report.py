"""Tests for ops_report monitoring, failure detection, and /health + /ops endpoints."""

from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
from http.server import HTTPServer
import io
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen

import ops_report
import eod_report
import paper_cohort as cohort
import trading_paper as paper


def _seed_research(path, now, *, error=None, age_hours=1):
    stamp = (now - timedelta(hours=age_hours)).isoformat(timespec="seconds")
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE checks (
                source TEXT PRIMARY KEY, checked TEXT NOT NULL, last_success TEXT,
                error TEXT, entries INTEGER NOT NULL
            );
            CREATE TABLE market_news (
                id INTEGER PRIMARY KEY CHECK(id=1), checked TEXT, last_success TEXT,
                error TEXT, payload TEXT
            );
        """)
        db.execute("INSERT INTO checks VALUES (?, ?, ?, ?, ?)",
                   ("arXiv quantitative finance", stamp, None if error else stamp, error, 10))
        db.execute("INSERT INTO market_news VALUES (1, ?, ?, ?, ?)",
                   (stamp, None if error else stamp, error, "[[], {}]"))


def _seed_paper(path, now, *, status="success", skips=(), confirm=True):
    recorded = (now - timedelta(hours=1)).isoformat(timespec="microseconds")
    payload = {
        "equity": [["2026-12-04", "strategy", 98999, 26183, "1", 0, 22]],
        "fills": [["2026-12-02", "strategy", "buy", "1", 73817, 22]],
        "skips": list(skips),
    }
    if status != "success":
        payload = {"error": "Alpaca market-data credentials are missing"}
    with closing(paper.connect(path)) as db, db:
        db.execute(
            "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?)",
            ("forward-iex/2026-12-04" if status == "success" else "forward-error/1",
             "forward-iex", recorded, status, "2026-12-04" if status == "success" else None,
             json.dumps(payload)),
        )
        opens = (now + timedelta(days=2)).isoformat(timespec="microseconds")
        created = (now - timedelta(hours=1)).isoformat(timespec="microseconds")
        db.execute(
            "INSERT INTO forward_intents VALUES (?, ?, ?, ?, ?)",
            ("forward-iex/2026-12-07", "strategy", created, opens, 0),
        )
        if confirm:
            db.execute(
                "INSERT INTO forward_confirmations VALUES (?, ?, ?)",
                ("forward-iex/2026-12-07", "strategy", created),
            )


class OpsReportTests(unittest.TestCase):
    def test_equity_history_never_combines_different_sessions(self):
        now = datetime(2026, 12, 4, 22, tzinfo=timezone.utc)
        with TemporaryDirectory() as tmp:
            p, r = Path(tmp) / "paper.sqlite", Path(tmp) / "research.sqlite"
            _seed_paper(p, now)
            _seed_research(r, now)
            rows = [
                ["2026-12-03", "strategy", 25, 25, "0", 0, 0],
                ["2026-12-04", "buy_hold", 35, 35, "0", 0, 0],
                ["2026-12-03", "cash", 50, 50, "0", 0, 0],
                ["2026-12-04", "cash", 50, 50, "0", 0, 0],
                ["2026-12-04", "strategy", 0, 0, "0", 0, 0],
            ]
            with closing(paper.connect(p)) as db, db:
                db.execute("UPDATE runs SET payload=?", (json.dumps({"equity": rows}),))
            report = ops_report.collect_report(p, as_of=now)
            forward = report["paper"]["forward_iex"]
            self.assertEqual(forward["equity_history"], [
                {"session": "2026-12-04", "strategy": 0, "cash": 50, "buy_hold": 35}
            ])
            self.assertEqual(forward["incomplete_sessions"], 1)
            self.assertIn(b"incomplete", ops_report.render_html(report))
            with closing(paper.connect(p)) as db, db:
                db.execute("UPDATE runs SET payload=?", (json.dumps({"equity": rows + [rows[-1]]}),))
            report = ops_report.collect_report(p, as_of=now)
            self.assertEqual([a["code"] for a in report["alerts"]], ["invalid_payload"])

    def test_busy_database_recovers_after_writer_releases_lock(self):
        now = datetime(2026, 12, 11, 20, tzinfo=timezone.utc)
        with TemporaryDirectory() as tmp:
            p, r = Path(tmp) / "paper.sqlite", Path(tmp) / "research.sqlite"
            _seed_paper(p, now)
            _seed_research(r, now)
            with closing(sqlite3.connect(r)) as writer:
                writer.execute("BEGIN EXCLUSIVE")
                with patch.object(ops_report, "_ro_connect",
                                  side_effect=lambda path: closing(sqlite3.connect(path, timeout=0))):
                    report = ops_report.collect_report(p, as_of=now)
                self.assertEqual(report["status"], "FAIL")
                self.assertEqual([a["code"] for a in report["alerts"]], ["database_busy"])
                writer.rollback()
            self.assertEqual(ops_report.collect_report(p, as_of=now)["status"], "OK")

    def test_unreadable_component_does_not_hide_other_database_health(self):
        now = datetime(2026, 12, 11, 20, tzinfo=timezone.utc)
        for name in ["paper", "research", "cohort", "lab"]:
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                p, r = Path(tmp) / "paper.sqlite", Path(tmp) / "research.sqlite"
                _seed_paper(p, now)
                _seed_research(r, now)
                broken = Path(tmp) / f"{name}.sqlite"
                broken.write_bytes(b"invalid synthetic fixture")
                report = ops_report.collect_report(p, as_of=now)
                self.assertEqual(report["status"], "FAIL" if name in {"paper", "research"} else "DEGRADED")
                self.assertEqual(report["alerts"][0]["component"], name)
                self.assertEqual(report["alerts"][0]["code"], "database_error")
                self.assertNotIn("invalid synthetic fixture", json.dumps(report))
                self.assertIn(b"database_error", ops_report.render_html(report))
                if name != "paper":
                    self.assertEqual(report["paper"]["latest_forward_run"]["status"], "success")
                if name != "research":
                    self.assertEqual(report["research"]["sources"][0]["status"], "OK")
                self.assertEqual(broken.read_bytes(), b"invalid synthetic fixture")

    def test_bad_run_payload_returns_a_visible_failure_without_echoing_content(self):
        now = datetime(2026, 12, 11, 20, tzinfo=timezone.utc)
        with TemporaryDirectory() as tmp:
            p, r = Path(tmp) / "paper.sqlite", Path(tmp) / "research.sqlite"
            _seed_paper(p, now)
            _seed_research(r, now)
            for payload in ['{"bad fixture', "null", '[]', '{"equity":[[1]]}', '{"skips":{}}',
                            '{"equity":[["2026-12-04","strategy",null,0,"0",0,0]]}']:
                with self.subTest(payload=payload):
                    with closing(paper.connect(p)) as db, db:
                        db.execute("UPDATE runs SET payload=?", (payload,))
                    report = ops_report.collect_report(p, as_of=now)
                    self.assertEqual(report["status"], "FAIL")
                    self.assertEqual(report["alerts"][0]["code"], "invalid_payload")
                    self.assertNotIn("bad fixture", ops_report.render_markdown(report))
                    self.assertIn(b"invalid_payload", ops_report.render_html(report))
                    self.assertEqual(report["research"]["sources"][0]["status"], "OK")

    def test_stale_invalid_and_empty_research_are_visible(self):
        now = datetime(2026, 12, 11, 20, tzinfo=timezone.utc)
        with TemporaryDirectory() as tmp:
            p, r = Path(tmp) / "paper.sqlite", Path(tmp) / "research.sqlite"
            _seed_paper(p, now)
            _seed_research(r, now, age_hours=8)
            report = ops_report.collect_report(p, as_of=now)
            self.assertEqual(report["research"]["sources"][0]["status"], "STALE")
            self.assertIn(b"<td>STALE</td>", ops_report.render_html(report))
            with closing(sqlite3.connect(r)) as db, db:
                db.execute("UPDATE checks SET last_success='invalid'")
                db.execute("UPDATE market_news SET last_success=?", ((now + timedelta(hours=2)).isoformat(),))
            report = ops_report.collect_report(p, as_of=now)
            self.assertEqual(report["status"], "DEGRADED")
            self.assertEqual(report["research"]["sources"][0]["status"], "INVALID")
            self.assertEqual(report["research"]["market_news"]["status"], "INVALID")
            self.assertIsNone(report["research"]["market_news"]["age_hours"])
            with closing(sqlite3.connect(r)) as db, db:
                db.execute("DELETE FROM checks")
                db.execute("DELETE FROM market_news")
            report = ops_report.collect_report(p, as_of=now)
            self.assertEqual(report["status"], "DEGRADED")
            self.assertEqual({a["code"] for a in report["alerts"]}, {"no_feed_checks", "no_news_checks"})

    def test_edgar_freshness_uses_last_success_across_rotating_batch(self):
        now = datetime(2026, 12, 11, 20, tzinfo=timezone.utc)
        with TemporaryDirectory() as tmp:
            p, r = Path(tmp) / "paper.sqlite", Path(tmp) / "research.sqlite"
            _seed_paper(p, now)
            _seed_research(r, now)
            with closing(sqlite3.connect(r)) as db, db:
                db.execute("CREATE TABLE sec_checks_v1 (symbol, checked_utc, last_success_utc, error)")
                db.execute("CREATE TABLE sec_filings_v1 (symbol, form, filing_date, acceptance_utc, title)")
                stale = (now - timedelta(hours=8)).isoformat()
                db.execute("INSERT INTO sec_checks_v1 VALUES ('AAA', ?, ?, NULL)", (stale, stale))
            report = ops_report.collect_report(p, as_of=now)
            self.assertEqual(report["status"], "DEGRADED")
            self.assertEqual([a["code"] for a in report["alerts"]], ["stale_sec"])
            with closing(sqlite3.connect(r)) as db, db:
                fresh = (now - timedelta(hours=1)).astimezone(timezone(timedelta(hours=-8))).isoformat()
                db.execute("INSERT INTO sec_checks_v1 VALUES ('BBB', ?, ?, NULL)", (fresh, fresh))
            report = ops_report.collect_report(p, as_of=now)
            self.assertEqual(report["status"], "OK")
            self.assertEqual(report["research"]["sec_edgar"]["age_hours"], 1.0)

    def test_fixture_does_not_mask_stale_or_blocked_forward_job(self):
        now = datetime(2026, 12, 11, 20, tzinfo=timezone.utc)
        for status, code, level in [("success", "stale_run", "DEGRADED"), ("blocked", "blocked_run", "FAIL")]:
            with self.subTest(status=status), TemporaryDirectory() as tmp:
                paper_db = Path(tmp) / "paper.sqlite"
                _seed_paper(paper_db, now - timedelta(days=5), status=status)
                _seed_research(Path(tmp) / "research.sqlite", now)
                with closing(paper.connect(paper_db)) as db, db:
                    db.execute("INSERT INTO runs VALUES ('fixture/1', 'fixture', ?, 'success', NULL, '{}')",
                               (now.isoformat(),))
                report = ops_report.collect_report(paper_db, as_of=now)
                self.assertEqual(report["status"], level)
                self.assertEqual([a["code"] for a in report["alerts"]], [code])
                self.assertEqual(report["paper"]["latest_run"]["source"], "fixture")
                self.assertEqual(report["paper"]["latest_forward_run"]["status"], status)
                self.assertEqual(report["paper"]["latest_forward_run"]["age_hours"], 121.0)

    def test_invalid_paper_clock_cannot_appear_fresh(self):
        now = datetime(2026, 12, 11, 20, tzinfo=timezone.utc)
        for stamp in ["bad-date", "", (now + timedelta(hours=1)).isoformat()]:
            with self.subTest(stamp=stamp), TemporaryDirectory() as tmp:
                paper_db = Path(tmp) / "paper.sqlite"
                _seed_paper(paper_db, now)
                _seed_research(Path(tmp) / "research.sqlite", now)
                with closing(paper.connect(paper_db)) as db, db:
                    db.execute("UPDATE runs SET recorded=?", (stamp,))
                report = ops_report.collect_report(paper_db, as_of=now)
                self.assertEqual(report["status"], "DEGRADED")
                self.assertIsNone(report["paper"]["latest_run"]["age_hours"])
                self.assertIsNone(report["paper"]["forward_iex"]["age_hours"])
                self.assertEqual([a["code"] for a in report["alerts"]], ["invalid_run_timestamp"])

    def test_eod_comparisons_preserve_zero_equity(self):
        report = {"paper": {"forward_iex": {"equity": [
            {"portfolio": "strategy", "equity_cents": 0},
            {"portfolio": "cash", "equity_cents": 100000},
            {"portfolio": "buy_hold", "equity_cents": 0},
        ]}}}
        html = eod_report.render_eod_html(report).decode("utf-8")
        self.assertIn("-$1,000.00 vs Cash · $0.00 vs B&amp;H", html)

    def test_eod_chart_handles_gaps_in_benchmark_history(self):
        history = [
            {"strategy": 100000, "cash": 100000, "buy_hold": 100000},
            {"strategy": 100100, "cash": 100000, "buy_hold": None},
            {"strategy": 100200, "cash": 100000, "buy_hold": 100300},
        ]
        chart = eod_report._build_sparkline(history)
        self.assertIn('<svg class="chart"', chart)
        self.assertEqual(chart.count('stroke="#7e8796"'), 2)
        self.assertEqual(chart.count("<circle"), 1)
        self.assertIn("No equity values", eod_report._build_sparkline([{"strategy": None}]))

    def test_report_flags_uninitialized_paper_database(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "paper.sqlite"
            path.touch()
            report = ops_report.collect_report(path)
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(any(
            alert["component"] == "paper" and alert["code"] == "missing_runs_table"
            for alert in report["alerts"]
        ))

    def test_healthy_report_and_strict_exit_zero(self):
        now = datetime.now(timezone.utc)
        with TemporaryDirectory() as tmp:
            paper_db = Path(tmp) / "paper.sqlite"
            research_db = Path(tmp) / "research.sqlite"
            _seed_paper(paper_db, now)
            _seed_research(research_db, now)
            report = ops_report.collect_report(paper_db, research_db, as_of=now)
            self.assertEqual(report["status"], "OK")
            self.assertEqual(report["alerts"], [])
            self.assertIn("Trading Ops Status: **OK**", ops_report.render_markdown(report))
            with redirect_stdout(io.StringIO()):
                self.assertEqual(ops_report.main([str(paper_db), "--strict", "--json"]), 0)

    def test_failure_modes_blocked_unconfirmed_skips_and_feed_errors(self):
        now = datetime(2026, 12, 5, 1, 0, tzinfo=timezone.utc)
        with TemporaryDirectory() as tmp:
            # 1. Blocked run + unconfirmed intent + all feeds failed -> FAIL + strict exit 1
            paper_db = Path(tmp) / "paper.sqlite"
            research_db = Path(tmp) / "research.sqlite"
            _seed_paper(paper_db, now, status="blocked", confirm=False)
            _seed_research(research_db, now, error="HTTP 502", age_hours=10)
            report = ops_report.collect_report(paper_db, research_db, as_of=now)
            codes = {a["code"] for a in report["alerts"]}
            self.assertEqual(report["status"], "FAIL")
            self.assertTrue({"blocked_run", "unconfirmed_intent", "feed_error", "all_feeds_failed", "news_error"}.issubset(codes))
            with redirect_stdout(io.StringIO()):
                self.assertEqual(ops_report.main([str(paper_db), "--strict"]), 1)

            # 2. Skipped order + missed cohort deadline -> DEGRADED
            paper_ok = Path(tmp) / "paper_degraded.sqlite"
            research_ok = Path(tmp) / "research_ok.sqlite"
            cohort_db = Path(tmp) / "cohort.sqlite"
            _seed_paper(paper_ok, now, skips=[["2026-12-04", "strategy", "No intent persisted before the open"]])
            _seed_research(research_ok, now)
            cohort.initialize(cohort_db, cohort="c1", arms=("momentum",))
            with cohort.connect(cohort_db) as db:
                cohort.submit_intent(
                    db, cohort="c1", arm="momentum", session="2026-12-04",
                    market_open=now - timedelta(hours=5), targets={"SPY": "1/5"}, now=lambda: now,
                )
            degraded = ops_report.collect_report(paper_ok, research_ok, cohort_db, as_of=now)
            self.assertEqual(degraded["status"], "DEGRADED")
            self.assertEqual({a["code"] for a in degraded["alerts"]}, {"skipped_orders", "missed_deadline"})

    def test_http_health_and_ops_endpoints(self):
        now = datetime.now(timezone.utc)
        with TemporaryDirectory() as tmp:
            paper_db = Path(tmp) / "paper.sqlite"
            research_db = Path(tmp) / "research.sqlite"
            _seed_paper(paper_db, now)
            _seed_research(research_db, now)

            server = HTTPServer(("127.0.0.1", 0), paper.make_handler(paper_db))
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(json.load(resp)["status"], "OK")
                with urlopen(f"http://127.0.0.1:{port}/ops", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    html = resp.read().decode()
                    self.assertIn("Trading ops status", html)
                    self.assertIn("No active alerts.", html)
                with urlopen(f"http://127.0.0.1:{port}/hub", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    hub_html = resp.read().decode()
                    self.assertIn("YM // Console", hub_html)
                    self.assertIn("os-tabs", hub_html)
                    self.assertIn("01 / Paper Trading Bot", hub_html)
                with urlopen(f"http://127.0.0.1:{port}/eod", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    eod_html = resp.read().decode()
                    self.assertIn("End-of-Day Summary", eod_html)
                with urlopen(f"http://127.0.0.1:{port}/summary", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    summary = json.load(resp)
                    self.assertEqual(len(summary["paper"]["forward_iex"]["equity_history"]), 0)  # seeded minimal row has 1 item not triplet

                # Inject a blocked run and confirm /health immediately flips to HTTP 503.
                with closing(paper.connect(paper_db)) as db, db:
                    db.execute(
                        "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?)",
                        ("forward-error/now", "forward-iex",
                         (now + timedelta(seconds=5)).isoformat(timespec="microseconds"),
                         "blocked", None, json.dumps({"error": "injected failure"})),
                    )
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(f"http://127.0.0.1:{port}/health", timeout=5)
                try:
                    self.assertEqual(ctx.exception.code, 503)
                    body = json.loads(ctx.exception.read().decode())
                finally:
                    ctx.exception.close()
                self.assertEqual(body["status"], "FAIL")
                self.assertEqual(body["alerts"][0]["code"], "blocked_run")
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
