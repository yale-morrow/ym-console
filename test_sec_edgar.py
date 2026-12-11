"""Tests for point-in-time SEC EDGAR submissions collector and anti-leakage filters."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

import ops_report
import research_history
import sec_edgar


class SecEdgarTests(unittest.TestCase):
    def test_single_pass_symbols_seed_and_rotate(self):
        def fetch(_url):
            return b"{}", {"filings": {"recent": {}}}

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "research.sqlite"
            for symbols, expected in ((iter(["AMD", "NVDA", "AMD"]), 2), (iter([]), 0)):
                counts = sec_edgar.sync_filings(path, symbols, fetcher=fetch, min_delay_sec=0)
                self.assertEqual(counts, (expected, 0, 0))

    def test_malformed_submission_does_not_abort_issuer_batch(self):
        def fake_fetcher(url):
            payload = [] if "0000002488" in url else {"filings": {"recent": {}}}
            return json.dumps(payload).encode(), payload

        with TemporaryDirectory() as tmp:
            counts = sec_edgar.sync_filings(
                Path(tmp) / "research.sqlite", ["AMD", "NVDA"],
                fetcher=fake_fetcher, min_delay_sec=0,
            )
        self.assertEqual(counts, (1, 0, 1))

    def test_point_in_time_leakage_gate_and_rotation(self):
        # Filing published at 09:20 ET (14:20 UTC) but received locally at 10:05 ET (15:05 UTC)
        # must NOT be eligible at 09:45 ET (14:45 UTC).
        seen_at = datetime(2026, 12, 4, 15, 5, 0, tzinfo=timezone.utc)
        published_at = "2026-12-04T14:20:00.000Z"
        submission = {
            "filings": {
                "recent": {
                    "accessionNumber": ["0001045810-26-000101", "0001045810-26-000099", "0001045810-26-000088"],
                    "filingDate": ["2026-12-04", "2026-12-01", "2026-12-01"],
                    "acceptanceDateTime": [published_at, "2026-12-01T21:10:00.000Z", "2026-12-01T20:00:00.000Z"],
                    "form": ["8-K", "4", "S-8"],  # 8-K + Form 4 captured; S-8 ignored
                    "primaryDocument": ["nvda_8k.htm", "form4.xml", "s8.htm"],
                    "items": [["2.02", "9.01"], [], []],
                    "primaryDocDescription": ["Current report", "Insider", "Registration"],
                }
            }
        }
        payload_bytes = json.dumps(submission).encode()

        def fake_fetcher(url):
            if "0001045810" in url:
                return payload_bytes, submission
            return b'{"filings":{"recent":{}}}', {"filings": {"recent": {}}}

        with TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "research.sqlite"
            # Rotate batch of 2 over 3 tickers: first call checks AMD, GOOG (alphabetical, unchecked)
            checked, new_cnt, errs = sec_edgar.sync_filings(
                db_path, ("NVDA", "AMD", "GOOG"), as_of=seen_at,
                max_issuers=2, fetcher=fake_fetcher, min_delay_sec=0,
            )
            self.assertEqual((checked, new_cnt, errs), (2, 0, 0))
            # Second call with max_issuers=2 picks unchecked NVDA plus oldest checked AMD
            checked2, new_cnt2, errs2 = sec_edgar.sync_filings(
                db_path, ("NVDA", "AMD", "GOOG"), as_of=seen_at,
                max_issuers=2, fetcher=fake_fetcher, min_delay_sec=0,
            )
            self.assertEqual((checked2, new_cnt2, errs2), (2, 2, 0))

            with closing(sqlite3.connect(db_path)) as db:
                # 09:45 ET (14:45 UTC): published at 14:20, but first_seen is 15:05 -> hidden!
                early = sec_edgar.eligible_filings(
                    db, datetime(2026, 12, 4, 14, 45, 0, tzinfo=timezone.utc)
                )
                self.assertEqual(early, [])
                # 15:05 UTC: both acceptance and local receipt have occurred -> visible!
                on_time = sec_edgar.eligible_filings(db, seen_at)
                self.assertEqual(len(on_time), 2)
                self.assertIn("Results of operations and financial condition", on_time[0][7])

                # Check research_history credibility & materiality scoring
                groups = research_history.ranked(db, seen_at)
                self.assertEqual(len(groups), 2)
                score = groups[0][0][0]
                self.assertEqual(score[0], "Primary")
                self.assertEqual(score[1], "Market")
                self.assertEqual(score[2:5], (1, 2, 2))  # relevance=1 (NVDA), materiality=2, timeliness=2

                # Check research_history also hides it before seen_at
                self.assertEqual(
                    research_history.ranked(db, seen_at - timedelta(minutes=1)), []
                )

    def test_sec_fetch_error_surfaces_in_ops_report(self):
        now = datetime(2026, 12, 5, 1, 0, tzinfo=timezone.utc)
        with TemporaryDirectory() as tmp:
            paper_db = Path(tmp) / "paper.sqlite"
            research_db = Path(tmp) / "research.sqlite"
            with closing(sqlite3.connect(paper_db)) as db, db:
                db.executescript("""
                    CREATE TABLE runs (id TEXT PRIMARY KEY, source TEXT, recorded TEXT, status TEXT, data_day TEXT, payload TEXT);
                    CREATE TABLE forward_intents (session TEXT, portfolio TEXT, created_utc TEXT, open_utc TEXT, target_long INTEGER);
                    CREATE TABLE forward_confirmations (session TEXT, portfolio TEXT, observed_utc TEXT);
                """)
                db.execute("INSERT INTO runs VALUES ('r1', 'forward-iex', ?, 'success', '2026-12-04', '{}')", (now.isoformat(),))

            def failing_fetcher(_url):
                raise OSError("HTTP 429 rate limited")

            checked, _, errs = sec_edgar.sync_filings(
                research_db, ("NVDA",), as_of=now, max_issuers=1,
                fetcher=failing_fetcher, min_delay_sec=0,
            )
            self.assertEqual((checked, errs), (0, 1))
            with closing(sqlite3.connect(research_db)) as db, db:
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS checks (source TEXT PRIMARY KEY, checked TEXT, last_success TEXT, error TEXT, entries INTEGER);
                """)
            report = ops_report.collect_report(paper_db, research_db, as_of=now)
            self.assertEqual(report["status"], "DEGRADED")
            self.assertTrue(any(a["code"] == "sec_edgar_error" for a in report["alerts"]))


if __name__ == "__main__":
    unittest.main()
