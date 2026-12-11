"""Tests for hypothesis_lab contract validation, finite budgets, ablations, and holdout seals."""

from datetime import datetime, timedelta, timezone
from http.server import HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.request import urlopen
from zoneinfo import ZoneInfo

import hypothesis_lab as lab
import paper_cohort as cohort
import trading_paper as paper


def _build_tape(num_days=40):
    eastern = ZoneInfo("America/New_York")
    days = []
    d = datetime(2026, 8, 3, tzinfo=eastern).date()
    while len(days) < num_days:
        if d.weekday() < 5:
            days.append(d.isoformat())
        d += timedelta(days=1)
    sessions = {
        day: (
            datetime.fromisoformat(f"{day}T09:30:00").replace(tzinfo=eastern),
            datetime.fromisoformat(f"{day}T16:00:00").replace(tzinfo=eastern),
        )
        for day in days
    }
    # SPY drifts down then rebounds; IWM climbs steadily so momentum picks IWM after drop.
    spy = []
    iwm = []
    for i, day in enumerate(days):
        spy_px = str(100 - i) if i < 20 else str(61 + i)
        iwm_px = str(100 + i)
        spy.append((day, spy_px, spy_px))
        iwm.append((day, iwm_px, iwm_px))
    return days, sessions, {"SPY": spy, "IWM": iwm}


class HypothesisLabTests(unittest.TestCase):
    def test_weekly_and_passive_sleeves_do_not_trade_daily(self):
        days, sessions, bars = _build_tape(5)
        bars["SPY"] = [(d, str(price), str(price)) for d, price in zip(days, (50, 60, 100, 200, 300))]
        rule = lab.validate_rule(dict(kind="sma_cross", symbols=["SPY"], lookback=2,
                                      hypothesis="Price above average", falsifier="Trails cash",
                                      weight="1/2", rebalance="weekly", bps_per_side=0))
        metrics = lab._simulate_window(
            rule, bars_by_symbol=bars, sessions=sessions, actions_by_symbol={},
            start_day=days[1], end_day=days[-1], starting_cents=100_000,
        )
        # Five shares purchased at $100 and held to $300. No interim trims.
        self.assertEqual(metrics["net_pnl_cents"], 100_000)
        self.assertEqual(metrics["buy_hold_pnl_cents"], 100_000)
        self.assertEqual(metrics["turnover_orders"], 1)

    def test_no_unconfirmed_entries(self):
        days, sessions, bars = _build_tape(5)
        for kind in ("ai_momentum", "edgar_momentum"):
            rule = lab.validate_rule(dict(kind=kind, symbols=["IWM"], lookback=2,
                                          hypothesis="Positive trend", falsifier="Trails cash"))
            with self.subTest(kind=kind):
                self.assertEqual(lab._rule_targets(rule, bars, {}, days[-1],
                                                   decision_dt=sessions[days[-1]][1]), {})

    def test_incomplete_or_disordered_tape_is_rejected(self):
        days, sessions, bars = _build_tape(5)
        rule = lab.validate_rule(dict(kind="momentum", symbols=["SPY"], lookback=2,
                                      hypothesis="Positive trend", falsifier="Trails cash"))
        rows = bars["SPY"]
        for bad in (rows[:2] + rows[3:], rows + rows[-1:], rows[::-1]):
            with self.subTest(length=len(bad)), self.assertRaises(ValueError):
                lab._simulate_window(
                    rule, bars_by_symbol={"SPY": bad}, sessions=sessions, actions_by_symbol={},
                    start_day=days[0], end_day=days[-1], starting_cents=100_000,
                )

    def test_campaign_definition_is_immutable(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "lab.sqlite"
            args = dict(campaign_id="frozen", max_trials=3, start_day="2026-08-03", end_day="2026-08-06")
            lab.create_campaign(path, **args)
            for change in (dict(max_trials=5), dict(end_day="2026-08-10"), dict(starting_cents=500)):
                with self.subTest(change=change), self.assertRaisesRegex(ValueError, "campaign"):
                    lab.create_campaign(path, **(args | change))

    def test_seal_requires_matching_evaluated_trial(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "lab.sqlite"
            for name in ("alpha", "beta"):
                lab.create_campaign(path, campaign_id=name, max_trials=1,
                                    start_day="2026-08-03", end_day="2026-08-06")
            rule = dict(kind="momentum", symbols=["SPY"], lookback=2,
                        hypothesis="Positive trend", falsifier="Trails cash")
            key, _ = lab.register_trial(path, campaign_id="alpha", rule=rule, data_sha256="dev")
            for name in ("alpha", "beta"):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    lab.seal_holdout(path, campaign_id=name, trial_key=key, tape_sha256="hold")

    def test_rule_validation_rejects_leverage_and_missing_falsifier(self):
        with self.assertRaises(ValueError):
            lab.validate_rule({
                "kind": "momentum", "symbols": ["SPY"], "lookback": 10,
                "weight": "1.5", "hypothesis": "Long SPY momentum", "falsifier": "Loses to cash",
            })
        with self.assertRaises(ValueError):
            lab.validate_rule({
                "kind": "momentum", "symbols": ["SPY"], "lookback": 10,
                "weight": "1/5", "hypothesis": "Long SPY", "falsifier": "",
            })

    def test_finite_budget_ablation_and_holdout_seal(self):
        days, sessions, bars = _build_tape(40)
        dev_start, dev_end = days[15], days[29]
        hold_start, hold_end = days[30], days[-1]

        rule_price = {
            "kind": "momentum", "symbols": ["SPY", "IWM"], "lookback": 5, "weight": "1",
            "rebalance": "daily", "bps_per_side": 3,
            "hypothesis": "Trailing 5-day positive momentum outperforms cash and SPY",
            "falsifier": "Underperforms SPY buy-and-hold or loses money after 3 bps/side",
        }
        rule_edgar = {
            "kind": "edgar_momentum", "symbols": ["SPY", "IWM"], "lookback": 5, "weight": "1",
            "rebalance": "daily", "bps_per_side": 3, "edgar_forms": ["8-K"], "edgar_window_days": 5,
            "hypothesis": "Requiring a point-in-time 8-K improves momentum selection",
            "falsifier": "Underperforms the price-only momentum rule on identical dates",
        }
        rule_sma = {
            "kind": "sma_cross", "symbols": ["SPY"], "lookback": 10, "weight": "1/5",
            "rebalance": "weekly", "bps_per_side": 3,
            "hypothesis": "Weekly SPY 10-day SMA avoids drawdowns",
            "falsifier": "Trails SPY buy-and-hold net of costs",
        }

        def no_filings(_sym, _dt):
            return []

        with TemporaryDirectory() as tmp:
            lab_db = Path(tmp) / "lab.sqlite"
            paper_db = Path(tmp) / "paper.sqlite"
            paper.connect(paper_db).close()

            lab.create_campaign(
                lab_db, campaign_id="camp-1", max_trials=2,
                start_day=dev_start, end_day=dev_end,
            )

            # 1. Price-only momentum beats falling/rebounding SPY -> PASS
            k1, m1 = lab.evaluate_trial(
                lab_db, campaign_id="camp-1", rule=rule_price,
                bars_by_symbol=bars, sessions=sessions, actions_by_symbol={}, data_sha256="dev-v1",
            )
            self.assertTrue(m1["passed_gate"])
            self.assertGreater(m1["excess_vs_bh_cents"], 0)

            # Idempotent re-evaluation of the exact same (rule, data, evaluator) consumes NO extra budget.
            k1_dup, _ = lab.evaluate_trial(
                lab_db, campaign_id="camp-1", rule=rule_price,
                bars_by_symbol=bars, sessions=sessions, actions_by_symbol={}, data_sha256="dev-v1",
            )
            self.assertEqual(k1, k1_dup)

            # 2. EDGAR ablation with zero eligible filings stays in cash (0 PnL) -> rejected, still logged!
            k2, m2 = lab.evaluate_trial(
                lab_db, campaign_id="camp-1", rule=rule_edgar,
                bars_by_symbol=bars, sessions=sessions, actions_by_symbol={}, data_sha256="dev-v1",
                eligible_filings_fn=no_filings,
            )
            self.assertFalse(m2["passed_gate"])
            self.assertEqual(m2["net_pnl_cents"], 0)

            # 3. Third distinct trial hits max_trials=2 budget ceiling!
            with self.assertRaises(lab.BudgetExhaustedError):
                lab.evaluate_trial(
                    lab_db, campaign_id="camp-1", rule=rule_sma,
                    bars_by_symbol=bars, sessions=sessions, actions_by_symbol={}, data_sha256="dev-v1",
                )

            # 4. One-use holdout seal: crash/retry recovers identical result; altered tape/trial fails.
            self.assertEqual(
                lab.seal_holdout(lab_db, campaign_id="camp-1", trial_key=k1, tape_sha256="tape-1"),
                "sealed",
            )
            with self.assertRaises(ValueError):
                lab.seal_holdout(lab_db, campaign_id="camp-1", trial_key=k2, tape_sha256="tape-1")
            with self.assertRaises(ValueError):
                lab.seal_holdout(lab_db, campaign_id="camp-1", trial_key=k1, tape_sha256="tape-tampered")

            for start, end in ((dev_end, hold_end), (hold_end, hold_start)):
                with self.assertRaisesRegex(ValueError, "window"):
                    lab.score_holdout(
                        lab_db, campaign_id="camp-1", trial_key=k1, tape_sha256="tape-1",
                        bars_by_symbol=bars, sessions=sessions, actions_by_symbol={},
                        holdout_start=start, holdout_end=end,
                    )
            hold_metrics = lab.score_holdout(
                lab_db, campaign_id="camp-1", trial_key=k1, tape_sha256="tape-1",
                bars_by_symbol=bars, sessions=sessions, actions_by_symbol={},
                holdout_start=hold_start, holdout_end=hold_end,
            )
            # Replay returns identical cached holdout evaluation.
            hold_replay = lab.score_holdout(
                lab_db, campaign_id="camp-1", trial_key=k1, tape_sha256="tape-1",
                bars_by_symbol=bars, sessions=sessions, actions_by_symbol={},
                holdout_start=hold_start, holdout_end=hold_end,
            )
            self.assertEqual(hold_metrics, hold_replay)
            with self.assertRaisesRegex(ValueError, "window"):
                lab.score_holdout(
                    lab_db, campaign_id="camp-1", trial_key=k1, tape_sha256="tape-1",
                    bars_by_symbol=bars, sessions=sessions, actions_by_symbol={},
                    holdout_start=days[31], holdout_end=hold_end,
                )

            # 5. /lab and /summary routes serve HTML & unified JSON summary
            server = HTTPServer(("127.0.0.1", 0), paper.make_handler(paper_db))
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with urlopen(f"http://127.0.0.1:{port}/lab", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    html = resp.read().decode()
                    self.assertIn("camp-1", html)
                    self.assertIn("PASS", html)
                with urlopen(f"http://127.0.0.1:{port}/summary", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    summary = resp.read().decode()
                    self.assertIn('"lab"', summary)
                    self.assertIn('"paper"', summary)
            finally:
                server.shutdown()
                server.server_close()

    def test_baseline_campaign_runner(self):
        days, sessions, bars = _build_tape(70)
        bars["EFA"] = bars["SPY"]
        bars["VWO"] = bars["SPY"]
        with TemporaryDirectory() as tmp:
            lab_db = Path(tmp) / "lab.sqlite"
            res = lab.run_baseline_campaign(
                lab_db, bars_by_symbol=bars, sessions=sessions, actions_by_symbol={},
                data_sha256="test-sha", start_day=days[25], end_day=days[-1],
            )
            self.assertEqual(len(res), 5)
            # Re-running the same campaign reuses exact trials idempotently within max_trials=6.
            res2 = lab.run_baseline_campaign(
                lab_db, bars_by_symbol=bars, sessions=sessions, actions_by_symbol={},
                data_sha256="test-sha", start_day=days[25], end_day=days[-1],
            )
            self.assertEqual(res, res2)


if __name__ == "__main__":
    unittest.main()
