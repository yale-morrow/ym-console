"""Deterministic validation and account economics, without network or holdout data."""

from dataclasses import replace
import unittest

from test_helpers import ensure_repo_on_path

ensure_repo_on_path()

import research_validation as rv
from gemini_client import GeminiRestClient


class ValidationTests(unittest.TestCase):
    def test_recovery_and_unfinished_loss_include_initial_capital(self):
        self.assertEqual(rv.drawdown_episode([100, 120, 60, 90, 120, 119]),
                         dict(loss_pct=50, peak=1, trough=2, recovered=4, sessions_underwater=3))
        self.assertIsNone(rv.drawdown_episode([100, 0])["recovered"])
        self.assertEqual(rv.drawdown_episode([100, 100])["sessions_underwater"], 0)
        with self.assertRaises(ValueError):
            rv.drawdown_episode([100, float("nan")])

    def test_paired_paths_keep_covariance_and_charge_once(self):
        path = [100, 150, 101, 130, 95]
        out = rv.paired_bootstrap(path, path, expense=2, block=2)
        self.assertEqual(set(out.values()), {-2})
        self.assertEqual(rv.paired_bootstrap(path, [100] * 5, block=2),
                         rv.paired_bootstrap(path, [100] * 5, block=2))
        with self.assertRaises(ValueError):
            rv.paired_bootstrap(path, path[:-1], block=2)

    def test_unseen_prices_cannot_change_first_selection(self):
        market = rv.generate_synthetic_market(260)
        cfg = rv.BacktestConfig(account_sizes=(100, 500, 1000, 5000))
        base = rv.validate(market, config=cfg, samples=20)
        self.assertEqual(len(base["rows"]), 12)
        self.assertEqual(base["evidence"], "synthetic")
        for row in base["rows"]:
            self.assertLessEqual(abs(row["net_pct"] - row["passive_pct"] - row["excess_pp"]), 0.00011)
            self.assertGreaterEqual(row["friction"], 0)
        first = base["folds"][0]
        self.assertLess(first["train_end"], first["test_start"])
        idx = market.dates.index(first["test_start"])
        changed = replace(market, prices={t: p[:idx] + [1] * (len(p) - idx) for t, p in market.prices.items()})
        new = rv.validate(changed, config=cfg, samples=10, friction=((3, 0),))
        self.assertEqual(new["folds"][0], first)
        self.assertNotEqual(new["tape_sha256"], base["tape_sha256"])
        with self.assertRaises(ValueError):
            rv.validate(rv.generate_synthetic_market(90))

    def test_ai_contribution_uses_microusd_and_matched_controls(self):
        common = dict(sessions=20, buy_hold_pnl_cents=0, cash_pnl_cents=0, turnover_orders=1, costs_cents=2)
        rows = [(str(i), kind, 20, "weekly", dict(common, net_pnl_cents=i)) for i, kind in
                enumerate(("momentum", "edgar_momentum", "ai_momentum"))]
        out = rv.signal_contribution(rows, inference_microusd=20_001, operating_cents=1)
        self.assertEqual(out["ai_momentum"]["increment_vs_price_microusd"], -1)
        self.assertEqual(out["ai_momentum"]["after_expenses_microusd"], -10_001)
        # The existing API field is named microcents but actually stores millionths of a dollar.
        cost = GeminiRestClient.compute_microcents(1000, 1000)
        out = rv.signal_contribution(rows, inference_microusd=cost)
        self.assertEqual(out["ai_momentum"]["after_expenses_microusd"], 18_250)
        rows[-1][-1]["sessions"] = 99
        with self.assertRaises(ValueError):
            rv.signal_contribution(rows, inference_microusd=0)
