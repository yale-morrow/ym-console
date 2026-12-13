"""Offline fixtures for the public research queue."""

from contextlib import closing, redirect_stdout
from datetime import datetime, timezone
from io import BytesIO, StringIO
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from test_helpers import ensure_repo_on_path

ensure_repo_on_path()
import trading_research as tr


class FeedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "research #1.sqlite"

    def test_news_rejects_unusable_snapshots_and_keeps_last_success(self):
        story = dict(id=5, source="Source", headline="Test <results>", url="https://example.org/a",
                     symbols=["SPY"], created_at="2025-01-06T14:00:00Z")
        valid = {"SPY": {"dailyBar": {"c": 102, "t": "2025-01-06T20:00:00Z"},
                         "prevDailyBar": {"c": 100, "t": "2025-01-03T20:00:00Z"}}}
        def run(snapshot, row=story):
            tr.sync_news(self.path, lambda _, route, params: {"news": [row]} if "news" in route else snapshot)
            with closing(sqlite3.connect(self.path)) as db:
                return db.execute("SELECT last_success,payload,error FROM market_news").fetchone()
        last, payload, error = run(valid)
        self.assertIsNone(error)
        self.assertAlmostEqual(json.loads(payload)[1]["SPY"][0], 2)
        for snapshot, row in (([], story), ({"SPY": {"dailyBar": {"c": "NaN", "t": "2025-01-07T20:00:00Z"},
                                                   "prevDailyBar": valid["SPY"]["dailyBar"]}}, story),
                              (valid, dict(story, created_at="2025-01-06T14:00:00"))):
            with self.subTest(snapshot=snapshot):
                success, body, error = run(snapshot, row)
                self.assertTrue(error)
                self.assertEqual((success, body), (last, payload))
        page = tr.page(self.path).decode()
        self.assertIn("Update failed", page)
        self.assertIn("Test &lt;results&gt;", page)

    def test_failed_feed_preserves_history_and_healthy_peer(self):
        sources = {"Federal Reserve releases": "fed", "LEAN releases": "lean"}
        def read(key):
            return [("https://example.org/" + key, key, "2025-02-05T00:00:00Z")]
        tr.check(self.path, sources, read)
        def partial(key):
            if key == "fed":
                raise TimeoutError("offline")
            return read(key)
        tr.check(self.path, sources, partial)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM research_items_v1").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM checks WHERE last_success IS NOT NULL").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM checks WHERE error IS NOT NULL").fetchone()[0], 1)

    def test_awards_distinguish_insert_from_retry_and_reject_partial_batches(self):
        now = datetime(2026, 1, 8, tzinfo=timezone.utc)
        award = {"Award ID": "A", "Recipient Name": "MICROSOFT", "Award Amount": 0}
        def sync(payload):
            out = StringIO()
            with patch.object(tr, "urlopen", return_value=BytesIO(json.dumps(payload).encode())), redirect_stdout(out):
                result = tr.sync_usaspending(self.path, now)
            return result, out.getvalue()
        self.assertIn("1 new", sync({"results": [award]})[1])
        self.assertIn("0 new", sync({"results": [award]})[1])
        for invalid in ([], {}, {"results": [dict(award, **{"Award ID": "B"}), None]},
                        {"results": [dict(award, **{"Award Amount": "nan"})]}):
            self.assertEqual(sync(invalid)[0], 1)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM research_items_v1").fetchone()[0], 1)
            self.assertTrue(db.execute("SELECT error FROM checks").fetchone()[0])
            self.assertIsNone(db.execute("SELECT published FROM research_items_v1").fetchone()[0])
