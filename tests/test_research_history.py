"""Regression tests for research history cutoffs."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import sqlite3
import unittest

from test_helpers import ensure_repo_on_path

ensure_repo_on_path()
import research_history


class ResearchHistoryTests(unittest.TestCase):
    def test_equivalent_cutoffs_return_same_observed_items(self):
        cutoff = datetime(2026, 12, 8, 23, tzinfo=timezone.utc)
        pacific = timezone(timedelta(hours=-8))
        with closing(sqlite3.connect(":memory:")) as db:
            research_history.initialize(db)
            research_history.record(
                db, "fixture", "https://example.test/first", "Publisher", "First",
                "2026-12-08T22:00:00+00:00", "2026-12-08T22:30:00+00:00",
            )
            research_history.record(
                db, "fixture", "https://example.test/second", "Publisher", "Second",
                "2026-12-08T22:00:00+00:00", "2026-12-08T23:30:00+00:00",
            )
            for as_of in (cutoff, cutoff.astimezone(pacific), cutoff.astimezone(timezone(timedelta(hours=2)))):
                with self.subTest(as_of=as_of):
                    groups = research_history.ranked(db, as_of)
                    self.assertEqual([item[4] for group in groups for item in group], ["First"])
