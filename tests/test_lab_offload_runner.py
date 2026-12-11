"""Unit tests for lab_offload_runner.py."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_helpers import ensure_repo_on_path

ensure_repo_on_path()

import lab_offload_runner as lor


class TestLabOffloadRunner(unittest.TestCase):
    def test_rebalance_uses_prior_close_and_exact_cadence(self):
        market = lor.generate_synthetic_market(10)
        config = lor.BacktestConfig(rebalance_days=3)
        with patch.object(market, "select_top_targets", return_value=[]) as select:
            lor.CashPortfolioSimulator(market, 100, config).run(2, 9, {})
        self.assertEqual([call.args[0] for call in select.call_args_list], [1, 4, 7])

    def test_stop_observed_at_close_exits_next_close_with_both_fees(self):
        market = lor.MarketData(["2026-01-05", "2026-01-06", "2026-01-07"], ["A"],
                                {"A": [100, 90, 70]}, "fixture")
        sim = lor.CashPortfolioSimulator(market, 102, lor.BacktestConfig(slippage_bps=0))
        sim.buy("A", 0, 102)
        self.assertAlmostEqual(sim.cash, 1)  # reserve the exit commission
        with patch.object(market, "select_top_targets", return_value=["A"]):
            result = sim.run(1, 2, {})
        self.assertEqual(result["stop_loss_triggers"], 1)
        self.assertEqual(result["ending_trading_equity_usd"], 70)
        self.assertEqual(result["total_realized_position_losses_usd"], 32)
        self.assertEqual(result["trade_count"], 2)

    def test_exit_reserve_survives_multiple_buys_and_near_total_loss(self):
        market = lor.MarketData(["2026-01-05", "2026-01-06"], ["A", "B"],
                                {"A": [100, 0.01], "B": [100, 0.01]}, "fixture")
        sim = lor.CashPortfolioSimulator(market, 104, lor.BacktestConfig(slippage_bps=0))
        sim.buy("A", 0, 52)
        sim.buy("B", 0, 104)
        self.assertAlmostEqual(sim.cash, 2)
        sim.sell("A", 1)
        sim.sell("B", 1)
        self.assertAlmostEqual(sim.cash, 0.01)
        self.assertEqual(sim.total_commission_usd, 4)
        self.assertAlmostEqual(sim.total_realized_position_losses_usd, 103.99)
        self.assertLessEqual(sim.max_single_position_loss_pct, 100)

    def test_invalid_config_rejected_before_schedule_construction(self):
        for args in (dict(test_window_days=0), dict(account_sizes=(float("nan"),)),
                     dict(slippage_bps=-1), dict(commission_per_trade_usd=-1),
                     dict(rebalance_days=0), dict(candidate_lookbacks=())):
            with self.subTest(args=args), self.assertRaises(ValueError):
                lor.BacktestConfig(**args)

    def test_missing_and_conflicting_prices_never_become_fills(self):
        dates = lor.generate_synthetic_market(31).dates
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.csv"
            lines = ["date,ticker,close"] + [f"{day},A,1" for day in dates]
            for extra in ([f"{dates[1]},A,2"], [f"{dates[0]},B,3"]):
                path.write_text("\n".join(lines + extra), encoding="utf-8")
                with self.subTest(extra=extra), self.assertRaises(ValueError):
                    lor.load_market_csv(path)

    def test_demo_sweep_enforces_invariants_and_schema(self) -> None:
        market = lor.generate_synthetic_market(num_days=420, seed=7)
        result = lor.run_backtest_suite(market)

        self.assertTrue(result["simulation_only"])
        self.assertTrue(result["friction_and_rules"]["cash_funded_only"])

        sweep = result["account_size_sweep"]
        self.assertEqual([r["account_size_usd"] for r in sweep], [1000.0, 5000.0, 25000.0, 100000.0])

        for row in sweep:
            self.assertTrue(row["cash_only_invariant_passed"])
            self.assertGreaterEqual(row["operating_expenses_usd"], 0.0)
            self.assertIn(row["gatekeeper_verdict"], {"PASS", "HOLD"})
            # Operating expense drag must strictly shrink as account size grows.
        self.assertGreater(sweep[0]["operating_expense_drag_pct"], sweep[-1]["operating_expense_drag_pct"])
        self.assertGreater(len(result["reference_equity_curve"]), 50)

    def test_csv_loader_and_cli_roundtrip(self) -> None:
        market = lor.generate_synthetic_market(num_days=90, seed=11)
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "prices.csv"
            out_path = Path(tmp) / "out.json"
            lines = ["date,ticker,close"]
            for i, d in enumerate(market.dates):
                for t in market.tickers:
                    lines.append(f"{d},{t},{market.prices[t][i]}")
            csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

            rc = lor.main(["--csv", str(csv_path), "--out", str(out_path)])
            self.assertEqual(rc, 0)
            payload = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["market_source"], "prices.csv")
            self.assertEqual(payload["evidence_type"], "short_sample_fixed_rule")
            self.assertEqual(payload["overall_gatekeeper_verdict"], "HOLD_RESEARCH")
            self.assertEqual(len(payload["account_size_sweep"]), 4)

    def test_csv_loader_orders_mixed_iso_date_formats_chronologically(self) -> None:
        dates = lor.generate_synthetic_market(num_days=30).dates
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "prices.csv"
            lines = ["date,ticker,close", f"{dates[0].replace('-', '')},AAA,90"]
            lines.extend(f"{day},AAA,100" for day in dates[1:])
            csv_path.write_text("\n".join(lines), encoding="utf-8")
            result = lor.load_market_csv(csv_path)
        self.assertEqual(result.dates, dates)
        self.assertEqual(result.prices["AAA"][0], 90)

    def test_csv_loader_skips_short_rows_like_empty_fields(self) -> None:
        market = lor.generate_synthetic_market(num_days=30)
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "prices.csv"
            lines = ["date,ticker,close", "2024-01-01,INCOMPLETE"]
            lines.extend(f"{day},AAA,100" for day in market.dates)
            csv_path.write_text("\n".join(lines), encoding="utf-8")
            result = lor.load_market_csv(csv_path)
        self.assertEqual(result.dates, market.dates)
        self.assertEqual(result.tickers, ["AAA"])

    def test_position_stop_loss_and_separate_expense_tracking(self) -> None:
        # Build a controlled market where an asset trends up then crashes 25%.
        dates = [f"2025-01-{d:02d}" for d in range(1, 32)] + [f"2025-02-{d:02d}" for d in range(1, 29)]
        prices_a = [100.0 + i * 0.8 for i in range(45)] + [135.0, 110.0, 95.0] + [95.0] * (len(dates) - 48)
        prices_b = [100.0] * len(dates)
        market = lor.MarketData(dates=dates, tickers=["AAA", "BBB"], prices={"AAA": prices_a, "BBB": prices_b}, source="unit_crash")

        cfg = lor.BacktestConfig(
            account_sizes=(5000.0,),
            candidate_lookbacks=(10,),
            trend_sma_days=10,
            train_window_days=10,
            test_window_days=10,
            rebalance_days=5,
            max_position_loss_pct=8.0,
            annual_operating_expense_usd=120.0,
            reference_capital_usd=5000.0,
        )
        res = lor.run_backtest_suite(market, cfg)
        row = res["account_size_sweep"][0]
        self.assertTrue(row["cash_only_invariant_passed"])
        self.assertGreater(row["operating_expenses_usd"], 0.0)
        # Trading return and net return after opex must be distinct quantities.
        self.assertNotEqual(row["trading_return_pct"], row["net_return_after_opex_pct"])


if __name__ == "__main__":
    unittest.main()
