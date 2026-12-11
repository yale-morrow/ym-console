"""Tests for multi-arm cash-funded paper_cohort simulator."""

from datetime import datetime, timedelta, timezone
from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import paper_cohort as cohort


class PaperCohortTests(unittest.TestCase):
    def test_whole_share_buys_after_reverse_split(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cohort.sqlite"
            cohort.initialize(path, cohort="sim", arms=("a",))
            args = dict(cohort="sim", arm="a", bps_per_side=0, whole_shares=True)
            cohort.process_session(
                path, session="2026-12-07", open_prices={"SPY": "100"}, close_prices={"SPY": "100"},
                replay_targets={"SPY": "1/10"}, **args,
            )
            cohort.process_session(
                path, session="2026-12-08", open_prices={"SPY": "200"}, close_prices={"SPY": "200"},
                actions_by_symbol={"SPY": [("s", "split", "2026-12-08", "1/2", None)]},
                replay_targets={"SPY": "2/5"}, **args,
            )
            with cohort.connect(path) as db:
                # The old share became 1/2. Only one additional whole share fits.
                self.assertEqual(db.execute("SELECT shares FROM positions").fetchall(), [("3/2",)])

    def test_unfunded_exit_rolls_back_sells_and_preserves_position(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cohort.sqlite"
            cohort.initialize(path, cohort="sim", arms=("a",), starting_cents=1000)
            args = dict(cohort="sim", arm="a", bps_per_side=0)
            cohort.process_session(
                path, session="2026-12-07", open_prices={"SPY": "10"}, close_prices={"SPY": "10"},
                replay_targets={"SPY": "1"}, **args,
            )
            with self.assertRaisesRegex(ValueError, "Insufficient settled cash"):
                cohort.process_session(
                    path, session="2026-12-08", open_prices={"SPY": "0.01"}, close_prices={"SPY": "0.01"},
                    per_share_cents=2, replay_targets={}, **args,
                )
            with cohort.connect(path) as db:
                self.assertEqual(db.execute("SELECT shares FROM positions").fetchall(), [("1",)])
                self.assertEqual(db.execute("SELECT count(*) FROM equity_history").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT count(*) FROM events WHERE event_id LIKE '%/sell/%'").fetchone()[0], 0)

    def test_rounded_entry_and_exit_fees_fit_the_last_cent(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cohort.sqlite"
            cohort.initialize(path, cohort="sim", arms=("a",), starting_cents=5004)
            # Half a share fits before rounding, but both sides round up.
            cohort.process_session(
                path, cohort="sim", arm="a", session="2026-12-07",
                open_prices={"SPY": "100"}, close_prices={"SPY": "100"},
                per_share_cents=1, bps_per_side=3, replay_targets={"SPY": "1"},
            )
            with cohort.connect(path) as db:
                held = Fraction(db.execute("SELECT shares FROM positions").fetchone()[0])
                settled, reserve = db.execute(
                    "SELECT settled_cents, fee_reserve_cents FROM arms"
                ).fetchone()
            self.assertEqual(held, Fraction("0.499999999"))
            self.assertEqual((settled, reserve), (3, 1))

    def test_each_purchase_preserves_exit_reserves_for_other_positions(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cohort.sqlite"
            cohort.initialize(path, cohort="sim", arms=("a",))
            prices = {"SPY": "100", "IWM": "100"}
            args = dict(cohort="sim", arm="a", open_prices=prices, close_prices=prices,
                        min_order_cents=1)
            for day in ("2026-12-07", "2026-12-08"):
                cohort.process_session(
                    path, session=day, replay_targets={"SPY": "1/2", "IWM": "1/2"}, **args,
                )
                with cohort.connect(path) as db:
                    settled, reserve = db.execute(
                        "SELECT settled_cents, fee_reserve_cents FROM arms"
                    ).fetchone()
                    # Two positions of roughly $500 at 3 bps per side.
                    self.assertEqual(reserve, 30)
                    self.assertGreaterEqual(settled, reserve)
            cohort.process_session(path, session="2026-12-09", replay_targets={}, **args)
            with cohort.connect(path) as db:
                self.assertEqual(db.execute("SELECT fee_reserve_cents FROM arms").fetchone()[0], 0)

    def test_sale_commission_above_proceeds_is_charged_to_cash(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cohort.sqlite"
            cohort.initialize(path, cohort="sim", arms=("a",), starting_cents=10_000)
            args = dict(cohort="sim", arm="a", per_share_cents=2, bps_per_side=0)
            # Ten shares at $5, 20 cents commission per side.
            cohort.process_session(
                path, session="2026-12-07", open_prices={"SPY": "5"}, close_prices={"SPY": "5"},
                replay_targets={"SPY": "1/2"}, **args,
            )
            nav = cohort.process_session(
                path, session="2026-12-08", open_prices={"SPY": "0.01"}, close_prices={"SPY": "0.01"},
                replay_targets={}, **args,
            )
            self.assertEqual(nav, 10_000 - 5_000 + 10 - 40)
            with cohort.connect(path) as db:
                self.assertEqual(db.execute(
                    "SELECT costs_cents, unsettled_cents, fee_reserve_cents FROM arms"
                ).fetchone(), (40, 0, 0))

    def test_invalid_execution_inputs_roll_back_session(self):
        for bad in (
            {"replay_targets": {"SPY": "-1/5"}},
            {"replay_targets": {"SPY": "3/4", "IWM": "1/2"}},
            {"open_prices": {"SPY": "0"}},
            {"close_prices": {"SPY": "-1"}},
            {"per_share_cents": -1},
            {"bps_per_side": -1},
            {"bps_per_side": 10_000},
        ):
            with self.subTest(bad=bad), TemporaryDirectory() as tmp:
                path = Path(tmp) / "cohort.sqlite"
                cohort.initialize(path, cohort="sim", arms=("a",))
                prices = {"SPY": "100", "IWM": "100"}
                args = dict(open_prices=prices, close_prices=prices, replay_targets={"SPY": "1/5"})
                with self.assertRaises(ValueError):
                    cohort.process_session(
                        path, cohort="sim", arm="a", session="2026-12-07", **(args | bad),
                    )
                with cohort.connect(path) as db:
                    self.assertEqual(db.execute("SELECT settled_cents FROM arms").fetchone()[0], 100_000)
                    self.assertEqual(db.execute("SELECT count(*) FROM events").fetchone()[0], 0)

    def test_out_of_budget_targets_cannot_be_persisted(self):
        opens = datetime(2026, 12, 7, 14, 30, tzinfo=timezone.utc)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cohort.sqlite"
            cohort.initialize(path, cohort="c", arms=("a",))
            with cohort.connect(path) as db:
                with self.assertRaises(ValueError):
                    cohort.submit_intent(
                        db, cohort="c", arm="a", session="2026-12-07", market_open=opens,
                        targets={"SPY": "2"}, now=lambda: opens - timedelta(minutes=1),
                    )
                self.assertEqual(db.execute("SELECT count(*) FROM intents").fetchone()[0], 0)

    def test_historical_targets_trade_without_creating_forward_intents(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cohort.sqlite"
            cohort.initialize(path, cohort="sim", arms=("a",))
            prices = {"SPY": "100"}
            args = dict(cohort="sim", arm="a", open_prices=prices, close_prices=prices)
            nav = cohort.process_session(
                path, session="2026-12-07", replay_targets={"SPY": "1/5"}, **args,
            )
            self.assertEqual(nav, 99_994)
            self.assertEqual(cohort.process_session(path, session="2026-12-08", **args), nav)
            self.assertEqual(cohort.process_session(
                path, session="2026-12-09", replay_targets={}, **args,
            ), 99_988)
            with cohort.connect(path) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM intents").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT count(*) FROM positions").fetchone()[0], 0)

    def test_historical_targets_cannot_override_forward_execution(self):
        opens = datetime(2026, 12, 7, 14, 30, tzinfo=timezone.utc)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cohort.sqlite"
            cohort.initialize(path, cohort="sim", arms=("a",))
            cohort.initialize(path, cohort="forward", arms=("a",))
            with cohort.connect(path) as db:
                cohort.submit_intent(
                    db, cohort="sim", arm="a", session="2026-12-07", market_open=opens,
                    targets={"SPY": "1/5"}, now=lambda: opens - timedelta(minutes=1),
                )
            for name in ("sim", "forward"):
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, "replay"):
                    cohort.process_session(
                        path, cohort=name, arm="a", session="2026-12-07", open_prices={},
                        close_prices={}, replay_targets={},
                    )
            with cohort.connect(path) as db:
                self.assertEqual(db.execute("SELECT status FROM intents").fetchall(), [("pending",)])
                self.assertEqual(db.execute("SELECT count(*) FROM equity_history").fetchone()[0], 0)

    def test_cannot_backfill_a_missing_session_from_later_balances(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cohort.sqlite"
            cohort.initialize(path, cohort="c", arms=("a",))
            args = dict(cohort="c", arm="a", open_prices={}, close_prices={})
            cohort.process_session(path, session="2026-12-07", **args)
            cohort.process_session(path, session="2026-12-09", **args)
            # Existing history remains replayable even after a subsequent session.
            self.assertEqual(cohort.process_session(path, session="2026-12-07", **args), 100_000)
            with self.assertRaisesRegex(ValueError, "out of order"):
                cohort.process_session(path, session="2026-12-08", **args)
            with cohort.connect(path) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM equity_history").fetchone()[0], 2)

    def test_missing_completed_bar_stops_cohort_before_posting(self):
        days = ("2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10")
        sessions = {
            day: (datetime.fromisoformat(day + "T14:30:00+00:00"),
                  datetime.fromisoformat(day + "T21:00:00+00:00"))
            for day in days
        }
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cohort.sqlite"
            with self.assertRaisesRegex(ValueError, "2026-12-08"):
                cohort.run_cohort(
                    path, now=lambda: sessions[days[2]][1] + timedelta(minutes=20),
                    bars_by_symbol={"SPY": [(d, "100", "100") for d in (days[0], days[2])]},
                    sessions=sessions, actions_by_symbol={}, start=days[0], symbols=("SPY",),
                )
            if path.exists():
                with cohort.connect(path) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM equity_history").fetchone()[0], 0)
                    self.assertEqual(db.execute("SELECT count(*) FROM intents").fetchone()[0], 0)

    def test_momentum_63_tiebreak_and_cash_fallback(self):
        days = [f"2026-01-{i:02d}" for i in range(1, 32)] + [f"2026-02-{i:02d}" for i in range(1, 35)]
        # Build 65 sessions (indices 0..64 so lookback=63 has a full window on index 64).
        bars = {
            "SPY": [(d, "100", "110") for d in days],
            "IWM": [(d, "100", "110") for d in days],
            "EFA": [(d, "100", "105") for d in days],
            "VWO": [(d, "100", "95") for d in days],
        }
        # Set day 0 closes to 100 so SPY and IWM tie at +10%, beating EFA (+5%) and VWO (-5%).
        for sym in bars:
            bars[sym][0] = (days[0], "100", "100")
        # Tie-break between IWM and SPY must pick IWM alphabetically.
        self.assertEqual(cohort.momentum_63_signal(bars, {}, days[63]), {"IWM": "1/5"})

        # If all symbols are non-positive, return cash ({}).
        down_bars = {sym: [(d, "100", "90" if idx else "100") for idx, d in enumerate(days)] for sym in bars}
        self.assertEqual(cohort.momentum_63_signal(down_bars, {}, days[63]), {})

        # A 2:1 split on SPY after day 0 means unadjusted 55 == adjusted 110 (+10% vs day 0's 50).
        actions = {"SPY": [("spy-split", "split", days[10], "2", None)]}
        split_bars = dict(down_bars)
        split_bars["SPY"] = [(d, "55", "55") if idx >= 10 else (d, "100", "100") for idx, d in enumerate(days)]
        self.assertEqual(cohort.momentum_63_signal(split_bars, actions, days[63]), {"SPY": "1/5"})

    def test_intent_deadline_idempotency_and_conflict(self):
        opens = datetime(2026, 12, 7, 14, 30, tzinfo=timezone.utc)
        with TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cohort.sqlite"
            cohort.initialize(db_path, cohort="c1", arms=("momentum", "cash"), starting_cents=50_000)
            with cohort.connect(db_path) as db:
                st1 = cohort.submit_intent(
                    db, cohort="c1", arm="momentum", session="2026-12-07",
                    market_open=opens, targets={"SPY": "1/5"},
                    now=lambda: opens - timedelta(minutes=5),
                )
                self.assertEqual(st1, "pending")
                # Exact retry returns existing status without duplicating.
                st2 = cohort.submit_intent(
                    db, cohort="c1", arm="momentum", session="2026-12-07",
                    market_open=opens, targets={"SPY": "1/5"},
                    now=lambda: opens + timedelta(minutes=15),
                )
                self.assertEqual(st2, "pending")
                # Changed payload on same slot raises ValueError.
                with self.assertRaises(ValueError):
                    cohort.submit_intent(
                        db, cohort="c1", arm="momentum", session="2026-12-07",
                        market_open=opens, targets={"IWM": "1/5"},
                        now=lambda: opens - timedelta(minutes=1),
                    )
                # Late new slot records missed_deadline.
                st3 = cohort.submit_intent(
                    db, cohort="c1", arm="momentum", session="2026-12-08",
                    market_open=opens + timedelta(days=1), targets={"SPY": "1/5"},
                    now=lambda: opens + timedelta(days=1, seconds=1),
                )
                self.assertEqual(st3, "missed_deadline")

    def test_corporate_actions_settlement_and_cash_matched_controls(self):
        opens = datetime(2026, 12, 7, 14, 30, tzinfo=timezone.utc)
        with TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cohort.sqlite"
            cohort.initialize(
                db_path, cohort="c1", arms=("momentum", "matched_SPY", "cash"), starting_cents=100_000
            )
            with cohort.connect(db_path) as db:
                # Both momentum and matched_SPY target 20% in SPY on Dec 7.
                for arm in ("momentum", "matched_SPY"):
                    self.assertEqual(
                        cohort.submit_intent(
                            db, cohort="c1", arm=arm, session="2026-12-07",
                            market_open=opens, targets={"SPY": "1/5"},
                            now=lambda: opens - timedelta(minutes=10),
                        ),
                        "pending",
                    )

            # Session 1 (Dec 7): buy 2 shares of SPY at $100 open (20,000 cents + 3 bps = 20,006 cents).
            nav1 = cohort.process_session(
                db_path, cohort="c1", arm="momentum", session="2026-12-07",
                open_prices={"SPY": "100"}, close_prices={"SPY": "100"},
            )
            self.assertEqual(nav1, 99_994)  # $1,000 - $0.06 entry cost
            # Idempotent replay on same session must return identical NAV without double-buying.
            self.assertEqual(
                cohort.process_session(
                    db_path, cohort="c1", arm="momentum", session="2026-12-07",
                    open_prices={"SPY": "100"}, close_prices={"SPY": "100"},
                ),
                99_994,
            )

            # Session 2 (Dec 8): 2-for-1 split + $2/share dividend (entitled Dec 8, paid Dec 10).
            # 2 shares -> 4 shares at $50 close; dividend receivable = 4 * $2 = 800 cents.
            actions = {
                "SPY": [
                    ("spy-split", "split", "2026-12-08", "2", None),
                    ("spy-div", "dividend", "2026-12-08", "2", "2026-12-10"),
                ]
            }
            nav2 = cohort.process_session(
                db_path, cohort="c1", arm="momentum", session="2026-12-08",
                open_prices={"SPY": "50"}, close_prices={"SPY": "50"},
                actions_by_symbol=actions,
            )
            self.assertEqual(nav2, 99_994 + 800)  # +800 cents dividend receivable

            # Session 3 (Dec 9): exit to cash; proceeds sit in unsettled_cents on Dec 9.
            with cohort.connect(db_path) as db:
                cohort.submit_intent(
                    db, cohort="c1", arm="momentum", session="2026-12-09",
                    market_open=opens + timedelta(days=2), targets={},
                    now=lambda: opens + timedelta(days=1),
                )
            nav3 = cohort.process_session(
                db_path, cohort="c1", arm="momentum", session="2026-12-09",
                open_prices={"SPY": "50"}, close_prices={"SPY": "50"},
                actions_by_symbol=actions,
            )
            with cohort.connect(db_path) as db:
                settled, unsettled, receivable, costs = db.execute(
                    "SELECT settled_cents, unsettled_cents, receivable_cents, costs_cents "
                    "FROM equity_history WHERE cohort='c1' AND arm='momentum' AND session='2026-12-09'"
                ).fetchone()
            self.assertEqual(settled, 100_000 - 20_006)
            self.assertEqual(unsettled, 19_994)
            self.assertEqual(receivable, 800)
            self.assertEqual(costs, 12)
            self.assertEqual(nav3, settled + unsettled + receivable)

            # Session 4 (Dec 10): no intent, yet unsettled proceeds settle AND dividend pays out!
            nav4 = cohort.process_session(
                db_path, cohort="c1", arm="momentum", session="2026-12-10",
                open_prices={"SPY": "50"}, close_prices={"SPY": "50"},
                actions_by_symbol=actions,
            )
            with cohort.connect(db_path) as db:
                settled4, unsettled4, receivable4, pos4 = db.execute(
                    "SELECT settled_cents, unsettled_cents, receivable_cents, positions_json "
                    "FROM equity_history WHERE cohort='c1' AND arm='momentum' AND session='2026-12-10'"
                ).fetchone()
            self.assertEqual(settled4, 100_000 - 20_006 + 19_994 + 800)
            self.assertEqual(unsettled4, 0)
            self.assertEqual(receivable4, 0)
            self.assertEqual(json.loads(pos4), {})
            self.assertEqual(nav4, settled4)


if __name__ == "__main__":
    unittest.main()
