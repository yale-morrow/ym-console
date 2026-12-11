"""Reporting should keep unknown balances distinct from zero."""

import unittest

from test_helpers import ensure_repo_on_path

ensure_repo_on_path()
import eod_report


class EveningBriefTests(unittest.TestCase):
    def test_empty_report_does_not_assert_balances_or_job_health(self):
        for page in (eod_report.render_eod_html({}).decode(), eod_report.render_eod_markdown({})):
            self.assertNotIn("$1,000.00", page)
            self.assertIn("Unavailable", page)
            self.assertNotIn("2026-12-07", page)
            self.assertNotIn("reported nominal", page)

    def test_partial_comparisons_and_development_label(self):
        report = {"paper": {"forward_iex": {"equity": [
            {"portfolio": "strategy", "equity_cents": 500},
            {"portfolio": "cash", "equity_cents": None},
            {"portfolio": "buy_hold", "equity_cents": 0},
        ]}}, "lab": {"trials": 5, "passed": 1}}
        html = eod_report.render_eod_html(report).decode()
        self.assertIn("Unavailable vs Cash · +$5.00 vs B&amp;H", html)
        self.assertIn("1 passed the development gate", html)
        self.assertNotIn("holdout gate", html)
        self.assertNotIn("promoted", eod_report.render_eod_markdown(report))
