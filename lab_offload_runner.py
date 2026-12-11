#!/usr/bin/env python3
"""
YM // Console — Heavy-Compute Hypothesis Lab Offload Runner (`lab_offload_runner.py`).

Refactored into cohesive OOP classes (`CashPortfolioSimulator`, `WalkForwardBacktester`)
using `ym_common.utc_now_iso()`. Pure stdlib Python; strictly research/simulation only.
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import datetime as dt
import json
import math
import pathlib
import random
import statistics
from typing import Dict, List, Optional, Sequence, Tuple

from ym_common import utc_now_iso

SIMULATION_ONLY: bool = True
DEFAULT_ACCOUNT_SIZES: Tuple[float, ...] = (1000.0, 5000.0, 25000.0, 100000.0)
TRADING_DAYS_PER_YEAR: float = 252.0


@dataclasses.dataclass(frozen=True)
class BacktestConfig:
    account_sizes: Tuple[float, ...] = DEFAULT_ACCOUNT_SIZES
    commission_per_trade_usd: float = 1.00
    slippage_bps: float = 10.0
    annual_operating_expense_usd: float = 72.0
    max_position_loss_pct: float = 8.0
    max_allowed_drawdown_pct: float = 20.0
    rebalance_days: int = 21
    top_k: int = 2
    candidate_lookbacks: Tuple[int, ...] = (20, 40, 60)
    trend_sma_days: int = 50
    train_window_days: int = 126
    test_window_days: int = 63
    cash_annual_yield_pct: float = 0.0
    benchmark_commission_per_trade_usd: float = 0.0
    benchmark_slippage_bps: float = 2.0
    reference_capital_usd: float = 25000.0

    def __post_init__(self) -> None:
        periods = (self.rebalance_days, self.top_k, self.trend_sma_days, self.train_window_days,
                   self.test_window_days, *self.candidate_lookbacks)
        if not self.candidate_lookbacks or any(type(n) is not int or n <= 0 for n in periods):
            raise ValueError("Windows, lookbacks and portfolio count must be positive integers")
        if not self.account_sizes or any(not math.isfinite(x) or x <= 0
                                         for x in (*self.account_sizes, self.reference_capital_usd)):
            raise ValueError("Capital must be finite and positive")
        costs = (self.commission_per_trade_usd, self.benchmark_commission_per_trade_usd,
                 self.annual_operating_expense_usd, self.cash_annual_yield_pct)
        if any(not math.isfinite(x) or x < 0 for x in costs):
            raise ValueError("Costs and cash yield must be finite and non-negative")
        if any(not 0 <= bps < 10000 for bps in (self.slippage_bps, self.benchmark_slippage_bps)):
            raise ValueError("Invalid execution friction")
        if not 0 < self.max_position_loss_pct <= 100 or not 0 <= self.max_allowed_drawdown_pct <= 100:
            raise ValueError("Invalid position stop or drawdown limit")


@dataclasses.dataclass
class Position:
    ticker: str
    shares: float
    entry_price: float
    entry_date: str
    entry_fee: float = 0.0


@dataclasses.dataclass
class MarketData:
    dates: List[str]
    tickers: List[str]
    prices: Dict[str, List[float]]
    source: str

    def sma(self, ticker: str, idx: int, window: int) -> Optional[float]:
        series = self.prices[ticker]
        if idx + 1 < window or window <= 0:
            return None
        return sum(series[idx + 1 - window : idx + 1]) / window

    def momentum(self, ticker: str, idx: int, lookback: int) -> Optional[float]:
        series = self.prices[ticker]
        if idx < lookback or lookback <= 0 or series[idx - lookback] <= 0:
            return None
        return (series[idx] / series[idx - lookback]) - 1.0

    def select_top_targets(self, day_idx: int, lookback: int, trend_sma_days: int, top_k: int) -> List[str]:
        scored: List[Tuple[float, str]] = []
        for ticker in self.tickers:
            mom = self.momentum(ticker, day_idx, lookback)
            sma = self.sma(ticker, day_idx, trend_sma_days)
            if mom is not None and sma is not None and mom > 0.0 and self.prices[ticker][day_idx] > sma:
                scored.append((mom, ticker))
        scored.sort(key=lambda pair: (-pair[0], pair[1]))
        return [ticker for _, ticker in scored[:top_k]]


class CashPortfolioSimulator:
    """Encapsulates strictly cash-funded simulation state, fills, stop-losses, and drawdown math."""

    def __init__(self, market: MarketData, starting_capital: float, config: BacktestConfig) -> None:
        if not math.isfinite(starting_capital) or starting_capital <= 0:
            raise ValueError("starting_capital must be positive.")
        self.market = market
        self.starting_capital = float(starting_capital)
        self.config = config
        self.cash = float(starting_capital)
        self.positions: Dict[str, Position] = {}
        self.slip_rate = config.slippage_bps / 10000.0
        self.daily_cash_rate = (1.0 + config.cash_annual_yield_pct / 100.0) ** (1.0 / TRADING_DAYS_PER_YEAR) - 1.0

        self.total_commission_usd = 0.0
        self.total_slippage_usd = 0.0
        self.trade_count = 0
        self.stop_loss_triggers = 0
        self.days_in_cash = 0
        self.total_realized_position_losses_usd = 0.0
        self.max_single_position_loss_pct = 0.0
        self.max_single_position_loss_usd = 0.0
        self.min_cash_observed = self.cash
        self.peak_equity = self.starting_capital
        self.max_drawdown_pct = 0.0
        self.max_drawdown_usd = 0.0
        self.prev_equity = self.starting_capital
        self.daily_returns: List[float] = []
        self.equity_curve: List[Dict[str, object]] = []

    def _assert_cash_non_negative(self) -> None:
        if not math.isfinite(self.cash) or self.cash < -1e-6:
            raise RuntimeError(f"Cash-only invariant violated: cash={self.cash:.6f}")
        self.cash = max(0.0, self.cash)
        self.min_cash_observed = min(self.min_cash_observed, self.cash)

    def sell(self, ticker: str, day_idx: int, *, is_stop_loss: bool = False) -> None:
        pos = self.positions.pop(ticker)
        mid = self.market.prices[ticker][day_idx]
        exec_price = mid * (1.0 - self.slip_rate)
        gross = pos.shares * exec_price
        fee = self.config.commission_per_trade_usd
        net = gross - fee

        self.cash += net
        self.total_commission_usd += fee
        self.total_slippage_usd += pos.shares * mid * self.slip_rate
        self.trade_count += 1
        if is_stop_loss:
            self.stop_loss_triggers += 1

        entry_cost = pos.shares * pos.entry_price + pos.entry_fee
        pnl = net - entry_cost
        if pnl < 0:
            loss_usd = abs(pnl)
            loss_pct = (loss_usd / (entry_cost + fee)) * 100.0
            self.total_realized_position_losses_usd += loss_usd
            self.max_single_position_loss_pct = max(self.max_single_position_loss_pct, loss_pct)
            self.max_single_position_loss_usd = max(self.max_single_position_loss_usd, loss_usd)
        self._assert_cash_non_negative()

    def buy(self, ticker: str, day_idx: int, budget_usd: float) -> None:
        comm = self.config.commission_per_trade_usd
        if ticker in self.positions:
            raise ValueError("Duplicate position")
        # Keep one exit fee per open position in cash even if its value goes to zero.
        available = min(budget_usd, self.cash - len(self.positions) * comm)
        if available <= 2 * comm + 1e-6:
            return
        mid = self.market.prices[ticker][day_idx]
        exec_price = mid * (1.0 + self.slip_rate)
        investable = available - 2 * comm
        if investable <= 0 or exec_price <= 0:
            return

        shares = investable / exec_price
        cost = shares * exec_price + comm
        if shares <= 0 or cost + comm > available + 1e-9:
            return
        self.cash -= cost
        self.total_commission_usd += comm
        self.total_slippage_usd += shares * mid * self.slip_rate
        self.trade_count += 1
        self.positions[ticker] = Position(ticker, shares, exec_price, self.market.dates[day_idx], comm)
        self._assert_cash_non_negative()

    def apply_stop_losses(self, day_idx: int) -> set[str]:
        # With close-only input, yesterday's trigger can first fill at today's close.
        stopped = set()
        if day_idx == 0:
            return stopped
        for ticker, pos in list(self.positions.items()):
            prior = self.market.prices[ticker][day_idx - 1]
            if (pos.entry_price - prior) * 100 >= self.config.max_position_loss_pct * pos.entry_price:
                self.sell(ticker, day_idx, is_stop_loss=True)
                stopped.add(ticker)
        return stopped

    def rebalance(self, day_idx: int, lookback: int, stopped: Optional[set[str]] = None) -> None:
        if day_idx == 0:
            return
        targets = self.market.select_top_targets(day_idx - 1, lookback, self.config.trend_sma_days, self.config.top_k)
        if stopped:
            targets = [t for t in targets if t not in stopped]
        for ticker in [t for t in list(self.positions) if t not in targets]:
            self.sell(ticker, day_idx, is_stop_loss=False)
        if not targets:
            return
        total_eq = self.cash + sum(p.shares * self.market.prices[t][day_idx] for t, p in self.positions.items())
        slot_usd = total_eq / len(targets)
        new_targets = [t for t in targets if t not in self.positions]
        for i, ticker in enumerate(new_targets):
            free = self.cash - len(self.positions) * self.config.commission_per_trade_usd
            self.buy(ticker, day_idx, min(slot_usd, free / (len(new_targets) - i)))

    def mark_to_market(self, day_idx: int, record_curve: bool) -> None:
        holdings = sum(p.shares * self.market.prices[t][day_idx] for t, p in self.positions.items())
        for ticker, pos in self.positions.items():
            basis = pos.shares * pos.entry_price + pos.entry_fee
            loss = basis - pos.shares * self.market.prices[ticker][day_idx]
            allocated = basis + self.config.commission_per_trade_usd
            self.max_single_position_loss_pct = max(self.max_single_position_loss_pct, loss / allocated * 100)
            self.max_single_position_loss_usd = max(self.max_single_position_loss_usd, loss)
        equity = self.cash + holdings
        if not self.positions:
            self.days_in_cash += 1
        self.peak_equity = max(self.peak_equity, equity)
        dd_usd = self.peak_equity - equity
        dd_pct = (dd_usd / self.peak_equity) * 100.0 if self.peak_equity > 0 else 0.0
        self.max_drawdown_pct = max(self.max_drawdown_pct, dd_pct)
        self.max_drawdown_usd = max(self.max_drawdown_usd, dd_usd)
        if self.prev_equity > 0:
            self.daily_returns.append((equity / self.prev_equity) - 1.0)
        self.prev_equity = equity
        if record_curve:
            self.equity_curve.append(
                {"date": self.market.dates[day_idx], "equity_usd": round(equity, 2), "cash_usd": round(self.cash, 2), "holdings_count": len(self.positions)}
            )
        self._assert_cash_non_negative()

    def run(self, start_idx: int, end_idx: int, lookback_schedule: Dict[int, int], *, record_curve: bool = True) -> Dict[str, object]:
        for day_idx in range(start_idx, end_idx + 1):
            if self.daily_cash_rate > 0.0 and self.cash > 0.0:
                self.cash *= 1.0 + self.daily_cash_rate
            stopped = self.apply_stop_losses(day_idx)
            if (day_idx - start_idx) % self.config.rebalance_days == 0:
                self.rebalance(day_idx, lookback_schedule.get(day_idx, self.config.candidate_lookbacks[0]), stopped)
            self.mark_to_market(day_idx, record_curve)

        num_days = (end_idx - start_idx) + 1
        trading_ret = ((self.prev_equity / self.starting_capital) - 1.0) * 100.0
        sharpe = 0.0
        if len(self.daily_returns) >= 2:
            stdev = statistics.stdev(self.daily_returns)
            if stdev > 1e-12:
                sharpe = (statistics.mean(self.daily_returns) / stdev) * math.sqrt(TRADING_DAYS_PER_YEAR)

        friction = self.total_commission_usd + self.total_slippage_usd
        return {
            "starting_capital_usd": round(self.starting_capital, 2),
            "ending_trading_equity_usd": round(self.prev_equity, 2),
            "trading_return_pct": round(trading_ret, 4),
            "sharpe_ratio": round(sharpe, 4),
            "total_commission_usd": round(self.total_commission_usd, 2),
            "total_slippage_usd": round(self.total_slippage_usd, 2),
            "total_trading_friction_usd": round(friction, 2),
            "trading_friction_drag_pct": round((friction / self.starting_capital) * 100.0, 4),
            "max_drawdown_pct": round(self.max_drawdown_pct, 4),
            "max_drawdown_usd": round(self.max_drawdown_usd, 2),
            "max_single_position_loss_pct": round(self.max_single_position_loss_pct, 4),
            "max_single_position_loss_usd": round(self.max_single_position_loss_usd, 2),
            "total_realized_position_losses_usd": round(self.total_realized_position_losses_usd, 2),
            "stop_loss_triggers": self.stop_loss_triggers,
            "trade_count": self.trade_count,
            "pct_days_in_cash": round((self.days_in_cash / num_days) * 100.0, 2),
            "min_cash_observed_usd": round(self.min_cash_observed, 4),
            "cash_only_invariant_passed": self.min_cash_observed >= 0.0,
            "equity_curve": self.equity_curve if record_curve else [],
        }


class WalkForwardBacktester:
    """Runs walk-forward parameter selection and multi-account-size economics sweeps."""

    def __init__(self, market: MarketData, config: Optional[BacktestConfig] = None) -> None:
        self.market = market
        self.config = config or BacktestConfig()
        if (len(market.dates) < 2 or market.dates != sorted(set(market.dates))
                or not market.tickers or len(set(market.tickers)) != len(market.tickers)):
            raise ValueError("Need unique tickers and ordered, distinct dates")
        for ticker in market.tickers:
            prices = market.prices.get(ticker, [])
            if len(prices) != len(market.dates) or any(not math.isfinite(p) or p <= 0 for p in prices):
                raise ValueError(f"Incomplete or invalid price series for {ticker}")

    def _simulate_benchmark(self, start_idx: int, end_idx: int, capital: float, record_curve: bool) -> Dict[str, object]:
        cash = float(capital)
        slip = self.config.benchmark_slippage_bps / 10000.0
        comm = self.config.benchmark_commission_per_trade_usd
        slot = cash / len(self.market.tickers)
        shares: Dict[str, float] = {}
        friction = 0.0
        for t in self.market.tickers:
            mid = self.market.prices[t][start_idx]
            exec_p = mid * (1.0 + slip)
            investable = max(0.0, min(slot, cash) - comm)
            qty = investable / exec_p if exec_p > 0 else 0.0
            cash = max(0.0, cash - (qty * exec_p + (comm if qty > 0 else 0.0)))
            shares[t] = qty
            friction += (qty * mid * slip) + (comm if qty > 0 else 0.0)

        peak, max_dd_pct, max_dd_usd, equity = capital, 0.0, 0.0, capital
        curve: List[Dict[str, object]] = []
        for day_idx in range(start_idx, end_idx + 1):
            equity = cash + sum(shares[t] * self.market.prices[t][day_idx] for t in self.market.tickers)
            peak = max(peak, equity)
            dd_usd = peak - equity
            max_dd_usd = max(max_dd_usd, dd_usd)
            max_dd_pct = max(max_dd_pct, (dd_usd / peak) * 100.0 if peak > 0 else 0.0)
            if record_curve:
                curve.append({"date": self.market.dates[day_idx], "equity_usd": round(equity, 2)})

        return {
            "benchmark_name": "lowest_cost_equal_weight_buy_and_hold",
            "starting_capital_usd": round(capital, 2),
            "ending_equity_usd": round(equity, 2),
            "return_pct": round(((equity / capital) - 1.0) * 100.0, 4),
            "max_drawdown_pct": round(max_dd_pct, 4),
            "max_drawdown_usd": round(max_dd_usd, 2),
            "trading_friction_usd": round(friction, 2),
            "operating_expenses_usd": 0.0,
            "equity_curve": curve if record_curve else [],
        }

    def _build_schedule(self) -> Tuple[int, int, Dict[int, int], List[Dict[str, object]]]:
        cfg = self.config
        warmup = max(max(cfg.candidate_lookbacks), cfg.trend_sma_days)
        total_days = len(self.market.dates)
        if total_days < warmup + cfg.train_window_days + 10:
            oos_start = min(warmup, max(1, total_days // 3))
            oos_end = total_days - 1
            sched = {d: cfg.candidate_lookbacks[0] for d in range(oos_start, oos_end + 1)}
            folds = [{"fold": 1, "train_start": self.market.dates[0], "train_end": self.market.dates[max(0, oos_start - 1)], "test_start": self.market.dates[oos_start], "test_end": self.market.dates[oos_end], "selected_lookback_days": cfg.candidate_lookbacks[0], "train_sharpe": None}]
            return oos_start, oos_end, sched, folds

        oos_start, oos_end = warmup + cfg.train_window_days, total_days - 1
        sched: Dict[int, int] = {}
        folds: List[Dict[str, object]] = []
        cursor, fold_num = oos_start, 1
        while cursor <= oos_end:
            t_start, t_end = max(warmup, cursor - cfg.train_window_days), cursor - 1
            test_end = min(oos_end, cursor + cfg.test_window_days - 1)
            best_lb, best_score, best_sharpe = cfg.candidate_lookbacks[0], (-1e9, -1e9), 0.0
            for lb in cfg.candidate_lookbacks:
                res = CashPortfolioSimulator(self.market, cfg.reference_capital_usd, cfg).run(
                    t_start, t_end, {d: lb for d in range(t_start, t_end + 1)}, record_curve=False
                )
                score = (float(res["sharpe_ratio"]), float(res["trading_return_pct"]))
                if score > best_score:
                    best_score, best_lb, best_sharpe = score, lb, float(res["sharpe_ratio"])
            for d in range(cursor, test_end + 1):
                sched[d] = best_lb
            folds.append({"fold": fold_num, "train_start": self.market.dates[t_start], "train_end": self.market.dates[t_end], "test_start": self.market.dates[cursor], "test_end": self.market.dates[test_end], "selected_lookback_days": best_lb, "train_sharpe": round(best_sharpe, 4)})
            fold_num += 1
            cursor = test_end + 1
        return oos_start, oos_end, sched, folds

    def _evaluate_account_tier(
        self, capital: float, oos_start: int, oos_end: int, sched: Dict[int, int], period_opex: float, record: bool
    ) -> Tuple[Dict[str, object], List[Dict[str, object]], List[Dict[str, object]]]:
        cfg = self.config
        strat = CashPortfolioSimulator(self.market, capital, cfg).run(oos_start, oos_end, sched, record_curve=record)
        bench = self._simulate_benchmark(oos_start, oos_end, capital, record_curve=record)
        net_end = round(float(strat["ending_trading_equity_usd"]) - period_opex, 2)
        net_ret = round(((net_end / capital) - 1.0) * 100.0, 4)
        excess = round(net_ret - float(bench["return_pct"]), 4)
        checks = {
            "cash_only_ok": bool(strat["cash_only_invariant_passed"]),
            "drawdown_within_limit": float(strat["max_drawdown_pct"]) <= cfg.max_allowed_drawdown_pct,
            "beats_lowest_cost_after_opex": excess > 0.0,
        }
        row = {
            "account_size_usd": round(capital, 2), "trading_return_pct": strat["trading_return_pct"],
            "operating_expenses_usd": period_opex, "operating_expense_drag_pct": round((period_opex / capital) * 100.0, 4),
            "net_return_after_opex_pct": net_ret, "benchmark_return_pct": bench["return_pct"],
            "excess_return_after_opex_pct": excess, "max_drawdown_pct": strat["max_drawdown_pct"],
            "max_drawdown_usd": strat["max_drawdown_usd"], "max_single_position_loss_pct": strat["max_single_position_loss_pct"],
            "max_single_position_loss_usd": strat["max_single_position_loss_usd"],
            "total_realized_position_losses_usd": strat["total_realized_position_losses_usd"],
            "total_trading_friction_usd": strat["total_trading_friction_usd"], "trading_friction_drag_pct": strat["trading_friction_drag_pct"],
            "sharpe_ratio": strat["sharpe_ratio"], "pct_days_in_cash": strat["pct_days_in_cash"],
            "trade_count": strat["trade_count"], "stop_loss_triggers": strat["stop_loss_triggers"],
            "cash_only_invariant_passed": strat["cash_only_invariant_passed"], "gate_checks": checks,
            "gatekeeper_verdict": "PASS" if all(checks.values()) else "HOLD",
        }
        return row, list(strat["equity_curve"]), list(bench["equity_curve"])  # type: ignore[arg-type]

    def run_suite(self) -> Dict[str, object]:
        cfg = self.config
        oos_start, oos_end, sched, folds = self._build_schedule()
        trained = folds[0]["train_sharpe"] is not None
        evidence = "out_of_sample_walk_forward_backtest" if trained else "short_sample_fixed_rule"
        if self.market.source.startswith("synthetic_seed_"):
            evidence = "synthetic_" + evidence
        cal_days = max(1, (dt.date.fromisoformat(self.market.dates[oos_end]) - dt.date.fromisoformat(self.market.dates[oos_start])).days)
        period_opex = round(cfg.annual_operating_expense_usd * (cal_days / 365.25), 2)
        ref_cap = cfg.reference_capital_usd if cfg.reference_capital_usd in cfg.account_sizes else cfg.account_sizes[-1]
        account_rows, ref_curve, ref_bench_curve = [], [], []
        for capital in cfg.account_sizes:
            rec = math.isclose(capital, ref_cap, rel_tol=1e-9)
            row, sc, bc = self._evaluate_account_tier(capital, oos_start, oos_end, sched, period_opex, rec)
            if not trained:
                row["gate_checks"]["adequate_training_history"] = False
                row["gatekeeper_verdict"] = "HOLD"
            account_rows.append(row)
            if rec:
                ref_curve, ref_bench_curve = sc, bc
        return {
            "schema_version": "1.0", "generated_utc": utc_now_iso(), "simulation_only": SIMULATION_ONLY,
            "evidence_type": evidence, "execution": "prior close signal, next close fill", "market_source": self.market.source,
            "tickers": self.market.tickers,
            "oos_date_range": {"start": self.market.dates[oos_start], "end": self.market.dates[oos_end], "trading_days": (oos_end - oos_start) + 1, "calendar_days": cal_days},
            "friction_and_rules": {"cash_funded_only": True, "commission_per_trade_usd": cfg.commission_per_trade_usd, "slippage_bps": cfg.slippage_bps, "annual_operating_expense_usd": cfg.annual_operating_expense_usd, "max_position_loss_pct": cfg.max_position_loss_pct, "max_allowed_drawdown_pct": cfg.max_allowed_drawdown_pct},
            "walk_forward_folds": folds, "account_size_sweep": account_rows, "reference_capital_usd": ref_cap,
            "reference_equity_curve": ref_curve, "reference_benchmark_curve": ref_bench_curve,
            "overall_gatekeeper_verdict": "PASS_AT_SCALE" if any(r["gatekeeper_verdict"] == "PASS" for r in account_rows) else "HOLD_RESEARCH",
        }


def generate_synthetic_market(num_days: int = 504, seed: int = 42, start_date: str = "2024-01-02") -> MarketData:
    rng = random.Random(seed)
    cur = dt.date.fromisoformat(start_date)
    dates: List[str] = []
    while len(dates) < num_days:
        if cur.weekday() < 5:
            dates.append(cur.isoformat())
        cur += dt.timedelta(days=1)

    specs = {"VTI_SIM": (240.0, 0.00038, 0.0095), "QQQ_SIM": (410.0, 0.00050, 0.0135), "TLT_SIM": (95.0, 0.00010, 0.0085), "GLD_SIM": (190.0, 0.00028, 0.0075)}
    prices: Dict[str, List[float]] = {t: [v[0]] for t, v in specs.items()}
    for d in range(1, num_days):
        if 160 <= d < 240:
            shift = {"VTI_SIM": -0.0022, "QQQ_SIM": -0.0031, "TLT_SIM": 0.0012, "GLD_SIM": 0.0010}
        elif 240 <= d < 360:
            shift = {"VTI_SIM": 0.0007, "QQQ_SIM": 0.0013, "TLT_SIM": -0.0004, "GLD_SIM": 0.0003}
        else:
            shift = {"VTI_SIM": 0.0002, "QQQ_SIM": 0.0004, "TLT_SIM": 0.0, "GLD_SIM": 0.0001}
        shock = rng.gauss(0.0, 0.004)
        for t, (_, mu, vol) in specs.items():
            beta = 1.0 if t in ("VTI_SIM", "QQQ_SIM") else -0.25
            ret = max(-0.18, min(0.18, mu + shift[t] + beta * shock + rng.gauss(0.0, vol)))
            prices[t].append(round(max(1.0, prices[t][-1] * (1.0 + ret)), 4))
    return MarketData(dates=dates, tickers=sorted(specs), prices=prices, source=f"synthetic_seed_{seed}")


def load_market_csv(csv_path: str | pathlib.Path) -> MarketData:
    path = pathlib.Path(csv_path)
    if not path.is_file():
        raise FileNotFoundError(f"CSV file not found: {path}")
    raw: Dict[str, Dict[str, float]] = {}
    tickers_set: set[str] = set()
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or not {"date", "ticker", "close"}.issubset({f.strip().lower() for f in reader.fieldnames}):
            raise ValueError("CSV must contain header columns: date,ticker,close")
        fmap = {f.strip().lower(): f for f in reader.fieldnames}
        for row_num, row in enumerate(reader, start=2):
            d_s = (row[fmap["date"]] or "").strip()
            t_s = (row[fmap["ticker"]] or "").strip().upper()
            c_s = (row[fmap["close"]] or "").strip()
            if not (d_s and t_s and c_s):
                continue
            day = dt.date.fromisoformat(d_s).isoformat()
            val = float(c_s)
            if val <= 0 or math.isnan(val) or math.isinf(val):
                raise ValueError(f"Invalid close price on row {row_num}: {c_s}")
            if raw.setdefault(day, {}).get(t_s, val) != val:
                raise ValueError(f"Conflicting close for {t_s} on {day}")
            raw[day][t_s] = val
            tickers_set.add(t_s)
    tickers = sorted(tickers_set)
    aligned_dates, aligned_prices = sorted(raw), {t: [] for t in tickers}
    for d in aligned_dates:
        for t in tickers:
            if t not in raw[d]:
                raise ValueError(f"Missing close for {t} on {d}. Supply an aligned, fixed universe.")
            aligned_prices[t].append(raw[d][t])
    if len(aligned_dates) < 30:
        raise ValueError(f"Need at least 30 aligned trading dates; got {len(aligned_dates)}.")
    return MarketData(dates=aligned_dates, tickers=tickers, prices=aligned_prices, source=str(path.name))


def run_backtest_suite(market: MarketData, config: Optional[BacktestConfig] = None) -> Dict[str, object]:
    return WalkForwardBacktester(market, config).run_suite()


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description="YM // Console #lab Heavy-Compute Backtest Offload Runner.")
    p.add_argument("--csv", default=None)
    p.add_argument("--demo", action="store_true")
    p.add_argument("--out", default="lab_offload_result.json")
    args = p.parse_args(argv)
    market = load_market_csv(args.csv) if args.csv else generate_synthetic_market()
    result = WalkForwardBacktester(market).run_suite()
    pathlib.Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Wrote {args.out} ({result['overall_gatekeeper_verdict']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
