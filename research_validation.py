"""Offline, paired sensitivity analysis for unsealed development data only."""

import argparse
from dataclasses import asdict, replace
from datetime import date
from hashlib import sha256
import json
import math
import random

from lab_offload_runner import (
    BacktestConfig, WalkForwardBacktester, generate_synthetic_market, load_market_csv,
)


def drawdown_episode(equity):
    """Worst peak-to-trough loss and first full recovery, in observation indices."""
    if not equity or equity[0] <= 0 or any(not math.isfinite(x) or x < 0 for x in equity):
        raise ValueError("Need nonnegative, finite equity with positive initial capital")
    peak = trough = high = 0
    worst = 0.0
    for i, value in enumerate(equity):
        if value >= equity[high]:
            high = i
        loss = 1 - value / equity[high]
        if loss > worst:
            worst, peak, trough = loss, high, i
    recovered = next((i for i in range(trough, len(equity)) if equity[i] >= equity[peak]), None)
    return {"loss_pct": round(worst * 100, 4), "peak": peak, "trough": trough,
            "recovered": recovered, "sessions_underwater": (recovered or len(equity) - 1) - peak if worst else 0}


def paired_bootstrap(strategy, benchmark, *, expense=0, seed=42, samples=500, block=10):
    """Circular blocks of matched daily growth factors. Conditional on the fitted schedule."""
    if (len(strategy) != len(benchmark) or not 1 <= block < len(strategy)
            or samples < 1 or not math.isfinite(expense) or expense < 0):
        raise ValueError("Invalid paired resampling inputs")
    if any(not math.isfinite(v) or v <= 0 for path in (strategy, benchmark) for v in path):
        raise ValueError("Resampling requires positive marks")
    def factors(path):
        return [b / a for a, b in zip(path, path[1:])]
    a, b = factors(strategy), factors(benchmark)
    rng = random.Random(seed)
    n = len(a)
    excess = []
    for _ in range(samples):
        left = right = 1.0
        for offset in range(0, n, block):
            start = rng.randrange(n)
            for j in range(min(block, n - offset)):
                i = (start + j) % n
                left *= a[i]
                right *= b[i]
        excess.append(100 * (left - right - expense / strategy[0]))
    excess.sort()
    return {f"p{p:02d}_pp": round(excess[round((samples - 1) * p / 100)], 4) for p in (5, 50, 95)}


def signal_contribution(results, *, inference_microcents, operating_cents=0):
    """Compare the matched 20-session lab arms, charging the full incremental AI bill."""
    if any(type(v) is not int or v < 0 for v in (inference_microcents, operating_cents)):
        raise ValueError("Expenses must be nonnegative integers")
    matched = {kind: m for _, kind, lb, cadence, m in results if lb == 20 and cadence == "weekly"}
    price = matched["momentum"]
    rows = {}
    for kind in ("momentum", "edgar_momentum", "ai_momentum"):
        m = matched[kind]
        if any(m[key] != price[key] for key in ("sessions", "buy_hold_pnl_cents", "cash_pnl_cents")):
            raise ValueError("Mismatched controls")
        inference = inference_microcents if kind == "ai_momentum" else 0
        net = (m["net_pnl_cents"] - operating_cents) * 1_000_000 - inference
        rows[kind] = {
            "after_expenses_microcents": net,
            "increment_vs_price_microcents": net - (price["net_pnl_cents"] - operating_cents) * 1_000_000,
            "trading_cost_cents": m["costs_cents"], "inference_microcents": inference,
            "operating_cents": operating_cents, "orders": m["turnover_orders"],
            "missing_source": m.get("confirmation_source_missing", False),
        }
    return rows


def validate(market, *, config=None, friction=((0, 0), (3, 0), (10, 1)), seed=42, samples=500, block=10):
    """Freeze training once, vary per-side bps and dollar fees without re-selecting."""
    cfg = config or BacktestConfig(account_sizes=(100, 500, 1000, 5000))
    start, end, schedule, folds = WalkForwardBacktester(market, cfg)._build_schedule()
    if folds[0]["train_sharpe"] is None:
        raise ValueError("Insufficient history for walk-forward validation")
    dates = market.dates[start:end + 1]
    days = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days
    expense = round(cfg.annual_operating_expense_usd * days / 365.25, 2)
    rows = []
    for bps, fee in friction:
        case = replace(cfg, commission_per_trade_usd=fee, slippage_bps=bps,
                       benchmark_commission_per_trade_usd=fee, benchmark_slippage_bps=bps)
        runner = WalkForwardBacktester(market, case)
        for capital in case.account_sizes:
            row, strategy, passive = runner._evaluate_account_tier(capital, start, end, schedule, expense, True)
            left = [capital] + [r["equity_usd"] for r in strategy]
            right = [capital] + [r["equity_usd"] for r in passive]
            by_fold = []
            for fold in folds:
                i = dates.index(fold["test_start"])
                j = dates.index(fold["test_end"]) + 1
                # Additive dollar attribution, with no reset of holdings between folds.
                active_delta = left[j] - left[i]
                passive_delta = right[j] - right[i]
                by_fold.append({"fold": fold["fold"], "benchmark_change": round(passive_delta, 2),
                                "excess_before_opex": round(active_delta - passive_delta, 2)})
            cash_pct = 100 * ((1 + cfg.cash_annual_yield_pct / 100) ** (len(dates) / 252) - 1)
            # A zero mark is a valid loss, but cannot be a return denominator.
            bootstrap = None
            if min(left) > 0 and min(right) > 0:
                bootstrap = paired_bootstrap(left, right, expense=expense, seed=seed, samples=samples, block=block)
            rows.append({
                "capital": capital, "bps": bps, "commission": fee, "cash_pct": round(cash_pct, 4),
                "net_pct": row["net_return_after_opex_pct"], "passive_pct": row["benchmark_return_pct"],
                "excess_pp": row["excess_return_after_opex_pct"], "opex": expense, "inference": 0,
                "friction": row["total_trading_friction_usd"], "orders": row["trade_count"],
                "worst_position_pct": row["max_single_position_loss_pct"],
                "drawdown": drawdown_episode(left), "paired_excess": bootstrap, "folds": by_fold,
            })
    tape = json.dumps([market.dates, market.tickers, market.prices], sort_keys=True, allow_nan=False)
    return {"source": market.source, "tape_sha256": sha256(tape.encode()).hexdigest(),
            "evidence": "synthetic" if market.source.startswith("synthetic_seed_") else "user-supplied close replay",
            "training_config": asdict(cfg), "folds": folds, "rows": rows, "seed": seed,
            "samples": samples, "block": block, "sessions": len(dates), "first": dates[0], "last": dates[-1]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--demo", action="store_true", help="504 synthetic weekday marks, seed 42")
    source.add_argument("--csv", help="unsealed, aligned closes for a pre-screened cash-only universe")
    args = parser.parse_args()
    market = generate_synthetic_market() if args.demo else load_market_csv(args.csv)
    print(json.dumps(validate(market), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
