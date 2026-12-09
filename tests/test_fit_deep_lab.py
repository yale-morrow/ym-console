"""Unit tests for fit_deep_lab.py."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

from test_helpers import ensure_repo_on_path

ensure_repo_on_path()

import fit_deep_lab as fdl


class TestFitDeepLab(unittest.TestCase):
    def test_midnight_wrapping_bedtime_parser(self) -> None:
        self.assertEqual(fdl.parse_bedtime_hours_from_midnight(12), fdl.parse_bedtime_hours_from_midnight("12:00"))
        self.assertAlmostEqual(fdl.parse_bedtime_hours_from_midnight("23:30"), -0.5)
        self.assertAlmostEqual(fdl.parse_bedtime_hours_from_midnight("00:00"), 0.0)
        self.assertAlmostEqual(fdl.parse_bedtime_hours_from_midnight("00:30"), 0.5)
        self.assertAlmostEqual(fdl.parse_bedtime_hours_from_midnight("11:15 PM"), -0.75)
        self.assertAlmostEqual(fdl.parse_bedtime_hours_from_midnight("12:30 AM"), 0.5)
        self.assertEqual(fdl.format_hours_from_midnight(-0.5), "23:30")
        self.assertEqual(fdl.format_hours_from_midnight(0.5), "00:30")

    def test_pearson_r_exact_values(self) -> None:
        self.assertAlmostEqual(fdl.pearson_r([1, 2, 3, 4], [2, 4, 6, 8]), 1.0, places=6)
        self.assertAlmostEqual(fdl.pearson_r([1, 2, 3, 4], [8, 6, 4, 2]), -1.0, places=6)
        self.assertIsNone(fdl.pearson_r([1, 1, 1], [2, 3, 4]))

    def test_gap_aware_weight_trend_splits_on_14_day_gap(self) -> None:
        rows = [
            fdl.normalize_row({"log_date": "2026-10-01", "weight_lbs": 158.0}),
            fdl.normalize_row({"log_date": "2026-10-04", "weight_lbs": 157.0}),
            # 20-day gap -> new segment
            fdl.normalize_row({"log_date": "2026-10-24", "weight_lbs": 154.0}),
            fdl.normalize_row({"log_date": "2026-10-28", "weight_lbs": 153.6}),
        ]
        wt = fdl.compute_gap_aware_weight_trend(rows, gap_threshold_days=14)
        self.assertEqual(wt["segment_count"], 2)
        self.assertEqual(len(wt["segments"][0]), 2)
        self.assertEqual(len(wt["segments"][1]), 2)
        self.assertAlmostEqual(wt["latest_weight_lbs"], 153.6)

    def test_demo_analysis_and_deepnote_ipynb_export(self) -> None:
        rows = fdl.generate_demo_athlete_logs(num_days=45, seed=99)
        report = fdl.run_full_analysis(rows)
        self.assertGreater(report["sleep_analysis"]["correlations"]["bedtime_vs_next_day_recovery"]["n"], 30)
        self.assertGreater(report["strain_analysis"]["by_group"]["strength"]["count"], 10)
        self.assertGreaterEqual(report["weight_analysis"]["segment_count"], 2)
        self.assertGreaterEqual(len(report["goal_calibration"]), 1)

        with tempfile.TemporaryDirectory() as tmp:
            nb_path = Path(tmp) / "fit_deep_lab.ipynb"
            fdl.export_deepnote_notebook(nb_path)
            nb = json.loads(nb_path.read_text(encoding="utf-8"))
            self.assertEqual(nb["nbformat"], 4)
            self.assertGreaterEqual(len(nb["cells"]), 3)


if __name__ == "__main__":
    unittest.main()
