"""Tests for point-in-time AI signal extraction, caching, and ai_momentum lab ablation."""

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from zoneinfo import ZoneInfo

import ai_signals
import hypothesis_lab as lab
import sec_edgar
from test_hypothesis_lab import _build_tape


class AiSignalsTests(unittest.TestCase):
    def test_point_in_time_extraction_and_deduplication(self):
        with TemporaryDirectory() as tmp:
            rdb = Path(tmp) / "research.sqlite"
            with closing(sqlite3.connect(rdb)) as db, db:
                sec_edgar.initialize(db)
                db.execute(
                    """INSERT INTO sec_filings_v1 VALUES
                       ('acc-1', '0001045810', 'NVDA', '8-K', '2026-08-20',
                        '2026-08-20T20:05:00+00:00', '2026-08-20T20:06:00+00:00',
                        '2.02', 'NVDA 8-K: Record revenue beats guidance', 'https://www.sec.gov/1', 'sha1')"""
                )
                db.execute(
                    """INSERT INTO research_items_v1 VALUES
                       ('Alpaca news', 'news-1', 'n1', 'https://example.com/n1', 'Reuters',
                        'AMD cuts guidance amid inventory slowdown', '2026-08-21T12:00:00+00:00',
                        '2026-08-21T12:01:00+00:00', ?)""",
                    (json.dumps(["AMD"]),),
                )

            extracted = datetime(2026, 8, 21, 12, 2, 0, 500000, tzinfo=timezone.utc)
            res1 = ai_signals.extract_pending_signals(rdb, backend="heuristic", limit=20, as_of=extracted)
            self.assertEqual(res1["backend"], "heuristic")
            self.assertEqual(res1["inserted"], 2)
            self.assertEqual(res1["errors"], [])

            # Re-running on unchanged data must be strictly idempotent.
            res2 = ai_signals.extract_pending_signals(rdb, backend="heuristic", limit=20)
            self.assertEqual(res2["inserted"], 0)

            # Anti-leakage: before 2026-08-20T20:05:00Z NVDA signal must not be visible.
            early = ai_signals.eligible_signals(rdb, "NVDA", datetime(2026, 8, 20, 20, 0, tzinfo=timezone.utc))
            self.assertEqual(early, [])

            accepted = datetime(2026, 8, 20, 20, 5, tzinfo=timezone.utc)
            self.assertEqual(ai_signals.eligible_signals(rdb, "NVDA", accepted), [])
            for symbol in ("AMD", "NVDA"):
                self.assertEqual(ai_signals.eligible_signals(rdb, symbol, extracted.replace(microsecond=0)), [])
            after = ai_signals.eligible_signals(rdb, "NVDA", extracted)
            self.assertEqual(len(after), 1)
            self.assertEqual(after[0][1], "2026-08-20T20:06:00+00:00")
            self.assertEqual(after[0][2], "bullish")

            amd_sig = ai_signals.eligible_signals(rdb, "AMD", datetime(2026, 8, 21, 13, 0, tzinfo=timezone.utc))
            self.assertEqual(len(amd_sig), 1)
            self.assertEqual(amd_sig[0][2], "bearish")

            summary = ai_signals.summarize_signals(rdb)
            self.assertEqual(summary["count"], 2)
            self.assertEqual(summary["by_direction"]["bullish"], 1)
            self.assertEqual(summary["by_direction"]["bearish"], 1)

    def test_ai_momentum_ablation_gating(self):
        days, sessions, bars = _build_tape(80)
        with TemporaryDirectory() as tmp:
            rdb = Path(tmp) / "research.sqlite"
            ldb = Path(tmp) / "lab.sqlite"
            eastern = ZoneInfo("America/New_York")
            t0 = datetime.fromisoformat(f"{days[24]}T16:00:00").replace(tzinfo=eastern).astimezone(timezone.utc)
            with closing(sqlite3.connect(rdb)) as db, db:
                sec_edgar.initialize(db)
                db.execute(
                    """INSERT INTO sec_filings_v1 VALUES
                       ('acc-iwm-bad', '0000000001', 'IWM', '8-K', ?, ?, ?, '4.02',
                        'IWM impairment and termination notice', 'https://www.sec.gov/bad', 'shab')""",
                    (days[24], t0.isoformat(timespec="seconds"), t0.isoformat(timespec="seconds")),
                )
            ai_signals.extract_pending_signals(rdb, backend="heuristic", as_of=t0)
            self.assertEqual(ai_signals.eligible_signals(rdb, "IWM", t0)[0][2], "bearish")
            res = lab.run_ai_ablation_campaign(
                ldb, bars_by_symbol=bars, sessions=sessions, actions_by_symbol={},
                data_sha256="tape123", start_day=days[25], end_day=days[55],
                research_db=rdb, symbols=("SPY", "IWM"),
            )
            by_trial = {(kind, lb): m for _, kind, lb, _, m in res}
            # Bearish signal on IWM vetoes ai_momentum entry so it stays in cash ($0.00, 0 orders).
            self.assertEqual(by_trial[("ai_momentum", 20)]["net_pnl_cents"], 0)
            self.assertEqual(by_trial[("ai_momentum", 20)]["turnover_orders"], 0)
            # Price-only 20-day momentum still enters IWM and earns positive net PnL.
            self.assertGreater(by_trial[("momentum", 20)]["net_pnl_cents"], 0)


if __name__ == "__main__":
    unittest.main()
