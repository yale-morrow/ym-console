"""Deterministic hypothesis registry, finite trial budget, and point-in-time ablation evaluator."""

from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

import paper_cohort as cohort

EVALUATOR_VERSION = "lab-v2"
ALLOWED_KINDS = ("momentum", "sma_cross", "edgar_momentum", "ai_momentum")


class BudgetExhaustedError(ValueError):
    """Raised when a research campaign has exhausted its finite trial budget."""


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def validate_rule(rule):
    """Validate and normalize a typed, strictly cash-funded rule contract."""
    if not isinstance(rule, dict):
        raise ValueError("Rule must be a dictionary")
    kind = rule.get("kind")
    if kind not in ALLOWED_KINDS:
        raise ValueError(f"Unsupported rule kind: {kind}")

    symbols = tuple(rule.get("symbols") or ())
    if not symbols or len(set(symbols)) != len(symbols) or any(not isinstance(s, str) or not s.strip() for s in symbols):
        raise ValueError("Rule must specify non-empty unique symbols")

    lookback = rule.get("lookback")
    if type(lookback) is not int or not 2 <= lookback <= 252:
        raise ValueError("Lookback must be an integer between 2 and 252")

    weight = Fraction(str(rule.get("weight", "1/5")))
    if not 0 < weight <= 1:
        raise ValueError("Position weight must be in (0, 1] for 100% cash-funded exposure")

    rebalance = rule.get("rebalance", "daily")
    if rebalance not in ("daily", "weekly"):
        raise ValueError("Rebalance cadence must be 'daily' or 'weekly'")

    hypothesis = (rule.get("hypothesis") or "").strip()
    falsifier = (rule.get("falsifier") or "").strip()
    if len(hypothesis) < 10 or len(falsifier) < 10:
        raise ValueError("Rule contract requires non-trivial hypothesis and falsifier statements")

    normalized = {
        "kind": kind,
        "symbols": list(symbols),
        "lookback": lookback,
        "weight": str(weight),
        "rebalance": rebalance,
        "bps_per_side": int(rule.get("bps_per_side", 3)),
        "per_share_cents": int(rule.get("per_share_cents", 0)),
        "edgar_forms": sorted(set(rule.get("edgar_forms") or (["8-K", "10-K", "10-Q"] if kind == "edgar_momentum" else []))),
        "edgar_window_days": int(rule.get("edgar_window_days", 5)),
        "hypothesis": hypothesis,
        "falsifier": falsifier,
    }
    if normalized["bps_per_side"] < 0 or normalized["per_share_cents"] < 0:
        raise ValueError("Execution costs must be non-negative")
    if kind == "ai_momentum":
        ai_conf = int(rule.get("ai_min_confidence", 60))
        ai_win = int(rule.get("ai_window_days", 14))
        if not 0 <= ai_conf <= 100 or ai_win < 1:
            raise ValueError("Invalid ai_momentum confidence or window")
        normalized["ai_min_confidence"] = ai_conf
        normalized["ai_window_days"] = ai_win
    return normalized


def initialize(path):
    """Initialize SQLite schema for campaigns, trials, and one-use holdout receipts."""
    with cohort.connect(path) as db, db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS campaigns (
                campaign_id TEXT PRIMARY KEY,
                created_utc TEXT NOT NULL,
                max_trials INTEGER NOT NULL CHECK (max_trials > 0),
                alpha_budget TEXT NOT NULL,
                start_day TEXT NOT NULL,
                end_day TEXT NOT NULL,
                starting_cents INTEGER NOT NULL CHECK (starting_cents > 0),
                max_drawdown_bps INTEGER NOT NULL CHECK (max_drawdown_bps > 0)
            ) STRICT;
            CREATE TABLE IF NOT EXISTS trials (
                trial_key TEXT PRIMARY KEY,
                campaign_id TEXT NOT NULL REFERENCES campaigns(campaign_id),
                spec_hash TEXT NOT NULL,
                data_sha256 TEXT NOT NULL,
                evaluator_version TEXT NOT NULL,
                rule_json TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('registered', 'completed', 'rejected')),
                registered_utc TEXT NOT NULL,
                completed_utc TEXT,
                net_pnl_cents INTEGER,
                buy_hold_pnl_cents INTEGER,
                cash_pnl_cents INTEGER,
                excess_vs_bh_cents INTEGER,
                max_drawdown_bps INTEGER,
                costs_cents INTEGER,
                turnover_orders INTEGER,
                passed_gate INTEGER CHECK (passed_gate IN (0, 1)),
                metrics_json TEXT
            ) STRICT;
            CREATE TABLE IF NOT EXISTS holdout_receipts (
                campaign_id TEXT PRIMARY KEY REFERENCES campaigns(campaign_id),
                trial_key TEXT NOT NULL REFERENCES trials(trial_key),
                tape_sha256 TEXT NOT NULL,
                sealed_utc TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('sealed', 'scored')),
                holdout_pnl_cents INTEGER,
                holdout_bh_pnl_cents INTEGER,
                holdout_metrics_json TEXT
            ) STRICT;
        """)


def create_campaign(path, *, campaign_id, max_trials, start_day, end_day,
                    alpha_budget="0.05", starting_cents=100_000, max_drawdown_bps=1500, as_of=None):
    """Create a campaign with a finite testing budget."""
    if date.fromisoformat(start_day) >= date.fromisoformat(end_day):
        raise ValueError("Invalid campaign date range")
    initialize(path)
    now = cohort.utc_timestamp(as_of or datetime.now(timezone.utc))
    with cohort.connect(path) as db, db:
        db.execute("BEGIN IMMEDIATE")
        definition = (max_trials, str(alpha_budget), start_day, end_day, starting_cents, max_drawdown_bps)
        existing = db.execute(
            "SELECT max_trials, alpha_budget, start_day, end_day, starting_cents, max_drawdown_bps "
            "FROM campaigns WHERE campaign_id=?", (campaign_id,),
        ).fetchone()
        if existing is not None:
            if existing != definition:
                raise ValueError("Conflicting campaign definition. Use the frozen parameters or a new campaign ID.")
            return
        db.execute("INSERT INTO campaigns VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (campaign_id, now, *definition))


def register_trial(path, *, campaign_id, rule, data_sha256, as_of=None):
    """Register a normalized rule under a campaign's finite trial budget."""
    normalized = validate_rule(rule)
    spec_hash = sha256(canonical_json(normalized).encode()).hexdigest()
    trial_key = sha256(canonical_json({
        "campaign_id": campaign_id,
        "spec_hash": spec_hash,
        "data_sha256": data_sha256,
        "evaluator_version": EVALUATOR_VERSION,
    }).encode()).hexdigest()
    now = cohort.utc_timestamp(as_of or datetime.now(timezone.utc))

    with cohort.connect(path) as db, db:
        db.execute("BEGIN IMMEDIATE")
        campaign = db.execute("SELECT max_trials FROM campaigns WHERE campaign_id=?", (campaign_id,)).fetchone()
        if campaign is None:
            raise ValueError(f"Unknown campaign: {campaign_id}")
        existing = db.execute("SELECT status FROM trials WHERE trial_key=?", (trial_key,)).fetchone()
        if existing is not None:
            return trial_key, False
        used = db.execute("SELECT COUNT(*) FROM trials WHERE campaign_id=?", (campaign_id,)).fetchone()[0]
        if used >= campaign[0]:
            raise BudgetExhaustedError(f"Campaign {campaign_id} exhausted max_trials={campaign[0]}")
        db.execute(
            """INSERT INTO trials (
                   trial_key, campaign_id, spec_hash, data_sha256, evaluator_version,
                   rule_json, status, registered_utc
               ) VALUES (?, ?, ?, ?, ?, ?, 'registered', ?)""",
            (trial_key, campaign_id, spec_hash, data_sha256, EVALUATOR_VERSION, canonical_json(normalized), now),
        )
    return trial_key, True


def _max_drawdown_bps(nav_series):
    if not nav_series:
        return 0
    peak = nav_series[0]
    worst = 0
    for nav in nav_series:
        if nav > peak:
            peak = nav
        if peak > 0:
            dd = ((peak - nav) * 10_000) // peak
            if dd > worst:
                worst = dd
    return worst


def _rule_targets(rule, bars_by_symbol, actions_by_symbol, as_of_day, *, eligible_filings_fn=None, eligible_signals_fn=None, decision_dt=None):
    """Compute target weights for a single observation day without look-ahead."""
    kind = rule["kind"]
    symbols = rule["symbols"]
    lookback = rule["lookback"]
    weight = Fraction(rule["weight"])
    sub_bars = {sym: bars_by_symbol[sym] for sym in symbols if sym in bars_by_symbol}

    if kind == "sma_cross":
        sym = symbols[0]
        series = cohort.adjusted_closes(sub_bars[sym], actions_by_symbol.get(sym, ()), as_of_day)
        if len(series) < lookback:
            return {}
        window = [px for _, px in series[-lookback:]]
        return {sym: str(weight)} if window[-1] * len(window) > sum(window) else {}

    targets = cohort.momentum_63_signal(sub_bars, actions_by_symbol, as_of_day, lookback=lookback, weight=weight)
    if kind == "edgar_momentum" and targets:
        if eligible_filings_fn is None or decision_dt is None:
            return {}
        winner = next(iter(targets))
        filings = eligible_filings_fn(winner, decision_dt)
        cutoff_day = (decision_dt.date() - timedelta(days=rule["edgar_window_days"])).isoformat()
        recent_forms = [f for f in filings if f[2] in set(rule["edgar_forms"]) and f[3] >= cutoff_day]
        # Require a recent point-in-time filing confirmation when using the EDGAR ablation arm.
        if not recent_forms:
            return {}
    if kind == "ai_momentum" and targets:
        if eligible_signals_fn is None or decision_dt is None:
            return {}
        winner = next(iter(targets))
        sigs = eligible_signals_fn(
            winner, decision_dt,
            window_days=rule["ai_window_days"],
            min_confidence=rule["ai_min_confidence"],
        )
        has_bullish = any(s[2] == "bullish" for s in sigs)
        has_bearish = any(s[2] == "bearish" for s in sigs)
        if has_bearish or not has_bullish:
            return {}
    return targets


def _simulate_window(rule, *, bars_by_symbol, sessions, actions_by_symbol, start_day, end_day,
                     starting_cents, eligible_filings_fn=None, eligible_signals_fn=None, include_paths=False):
    """Replay a rule alongside matched buy_hold and cash arms over [start_day, end_day]."""
    symbols = rule["symbols"]
    eval_days = sorted(day for day in sessions if start_day <= day <= end_day)
    bar_maps = {}
    for sym in symbols:
        rows = bars_by_symbol.get(sym, ())
        by_date = {row[0]: row for row in rows}
        if len(by_date) != len(rows) or list(by_date) != sorted(by_date):
            raise ValueError(f"Duplicate or disordered bars for {sym}")
        missing = next((day for day in eval_days if day not in by_date), None)
        if missing:
            raise ValueError(f"Missing bar for {sym} on {missing}")
        bar_maps[sym] = by_date
    if len(eval_days) < 2:
        raise ValueError("Evaluation window needs at least 2 common trading sessions")

    arms = ("challenger", "buy_hold", "cash")
    with TemporaryDirectory() as tmp:
        sim_db = Path(tmp) / "sim.sqlite"
        cohort.initialize(sim_db, cohort="sim", arms=arms, starting_cents=starting_cents)

        prev_week = None
        navs = {arm: [] for arm in arms}
        for idx, day in enumerate(eval_days):
            # No instruction means hold existing units. An explicit {} sells to cash.
            orders_today = {}
            if idx > 0:
                prev_day = eval_days[idx - 1]
                prev_close = sessions[prev_day][1]
                if prev_close >= sessions[day][0]:
                    raise ValueError("Decision must precede execution")
                if idx == 1:
                    orders_today["buy_hold"] = {symbols[0]: rule["weight"]}
                iso_week = date.fromisoformat(day).isocalendar()[:2]
                if rule["rebalance"] == "daily" or iso_week != prev_week:
                    prev_week = iso_week
                    orders_today["challenger"] = _rule_targets(
                        rule, bars_by_symbol, actions_by_symbol, prev_day,
                        eligible_filings_fn=eligible_filings_fn,
                        eligible_signals_fn=eligible_signals_fn,
                        decision_dt=prev_close,
                    )

            open_prices = {sym: bar_maps[sym][day][1] for sym in symbols}
            close_prices = {sym: bar_maps[sym][day][2] for sym in symbols}
            for arm in arms:
                nav = cohort.process_session(
                    sim_db, cohort="sim", arm=arm, session=day,
                    open_prices=open_prices, close_prices=close_prices,
                    replay_targets=orders_today.get(arm),
                    actions_by_symbol=actions_by_symbol,
                    bps_per_side=rule["bps_per_side"],
                    per_share_cents=rule["per_share_cents"],
                )
                navs[arm].append(nav)

        with cohort.connect(sim_db) as db:
            costs = db.execute(
                "SELECT costs_cents FROM arms WHERE cohort='sim' AND arm='challenger'"
            ).fetchone()[0]
            orders = db.execute(
                "SELECT COUNT(*) FROM events WHERE event_id LIKE 'sim/challenger/buy/%' OR event_id LIKE 'sim/challenger/sell/%'"
            ).fetchone()[0]

    net_pnl = navs["challenger"][-1] - starting_cents
    bh_pnl = navs["buy_hold"][-1] - starting_cents
    cash_pnl = navs["cash"][-1] - starting_cents
    return {
        **({"nav_paths": navs, "dates": eval_days} if include_paths else {}),
        "confirmation_source_missing": (
            (rule["kind"] == "ai_momentum" and eligible_signals_fn is None)
            or (rule["kind"] == "edgar_momentum" and eligible_filings_fn is None)
        ),
        "sessions": len(eval_days),
        "net_pnl_cents": net_pnl,
        "buy_hold_pnl_cents": bh_pnl,
        "cash_pnl_cents": cash_pnl,
        "excess_vs_bh_cents": net_pnl - bh_pnl,
        "excess_vs_cash_cents": net_pnl - cash_pnl,
        "max_drawdown_bps": _max_drawdown_bps(navs["challenger"]),
        "costs_cents": costs,
        "turnover_orders": orders,
    }


def evaluate_trial(path, *, campaign_id, rule, bars_by_symbol, sessions, actions_by_symbol,
                   data_sha256, eligible_filings_fn=None, eligible_signals_fn=None, as_of=None):
    """Register and evaluate a rule on the campaign development window, recording pass/reject."""
    trial_key, _ = register_trial(
        path, campaign_id=campaign_id, rule=rule, data_sha256=data_sha256, as_of=as_of
    )
    with cohort.connect(path) as db:
        row = db.execute(
            "SELECT status, rule_json, metrics_json FROM trials WHERE trial_key=?", (trial_key,)
        ).fetchone()
        if row[0] in ("completed", "rejected") and row[2]:
            return trial_key, json.loads(row[2])
        camp = db.execute(
            "SELECT start_day, end_day, starting_cents, max_drawdown_bps FROM campaigns WHERE campaign_id=?",
            (campaign_id,),
        ).fetchone()
    normalized = json.loads(row[1])
    start_day, end_day, starting_cents, dd_limit = camp
    metrics = _simulate_window(
        normalized, bars_by_symbol=bars_by_symbol, sessions=sessions,
        actions_by_symbol=actions_by_symbol, start_day=start_day, end_day=end_day,
        starting_cents=starting_cents, eligible_filings_fn=eligible_filings_fn,
        eligible_signals_fn=eligible_signals_fn,
    )
    passed = int(
        metrics["net_pnl_cents"] > 0
        and metrics["excess_vs_bh_cents"] > 0
        and metrics["excess_vs_cash_cents"] > 0
        and metrics["max_drawdown_bps"] <= dd_limit
    )
    metrics["passed_gate"] = bool(passed)
    status = "completed" if passed else "rejected"
    completed_utc = cohort.utc_timestamp(as_of or datetime.now(timezone.utc))
    with cohort.connect(path) as db, db:
        db.execute(
            """UPDATE trials SET
                 status=?, completed_utc=?, net_pnl_cents=?, buy_hold_pnl_cents=?,
                 cash_pnl_cents=?, excess_vs_bh_cents=?, max_drawdown_bps=?,
                 costs_cents=?, turnover_orders=?, passed_gate=?, metrics_json=?
               WHERE trial_key=?""",
            (
                status, completed_utc, metrics["net_pnl_cents"], metrics["buy_hold_pnl_cents"],
                metrics["cash_pnl_cents"], metrics["excess_vs_bh_cents"], metrics["max_drawdown_bps"],
                metrics["costs_cents"], metrics["turnover_orders"], passed, canonical_json(metrics),
                trial_key,
            ),
        )
    return trial_key, metrics


def seal_holdout(path, *, campaign_id, trial_key, tape_sha256, as_of=None):
    """Commit a single holdout receipt once; refuse conflicting rule or tape on retry."""
    now = cohort.utc_timestamp(as_of or datetime.now(timezone.utc))
    with cohort.connect(path) as db, db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT trial_key, tape_sha256, status FROM holdout_receipts WHERE campaign_id=?",
            (campaign_id,),
        ).fetchone()
        if existing is not None:
            if existing[0] != trial_key or existing[1] != tape_sha256:
                raise ValueError("Holdout already sealed with a different trial or tape")
            return existing[2]
        trial = db.execute(
            "SELECT status, evaluator_version FROM trials WHERE campaign_id=? AND trial_key=?",
            (campaign_id, trial_key),
        ).fetchone()
        if not trial or trial[0] == "registered" or trial[1] != EVALUATOR_VERSION or not tape_sha256:
            raise ValueError("Seal requires a tape and an evaluated trial from this campaign and evaluator")
        db.execute(
            "INSERT INTO holdout_receipts (campaign_id, trial_key, tape_sha256, sealed_utc, status) VALUES (?, ?, ?, ?, 'sealed')",
            (campaign_id, trial_key, tape_sha256, now),
        )
    return "sealed"


def score_holdout(path, *, campaign_id, trial_key, tape_sha256, bars_by_symbol, sessions,
                  actions_by_symbol, holdout_start, holdout_end, eligible_filings_fn=None,
                  eligible_signals_fn=None, as_of=None):
    """Score a previously sealed one-use holdout once and preserve results on replay."""
    # Serialize the read, computation and write. A failed simulation rolls back
    # to the sealed receipt, and a concurrent scorer can only read the winner.
    with cohort.connect(path) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """SELECT h.status, h.holdout_metrics_json, t.rule_json, t.evaluator_version,
                      c.starting_cents, c.end_day
               FROM holdout_receipts h JOIN campaigns c USING (campaign_id)
               JOIN trials t ON t.campaign_id=h.campaign_id AND t.trial_key=h.trial_key
               WHERE h.campaign_id=? AND h.trial_key=? AND h.tape_sha256=?""",
            (campaign_id, trial_key, tape_sha256),
        ).fetchone()
        if row is None:
            raise ValueError("A matching sealed trial and tape are required before scoring")
        status, cached, rule_json, version, starting_cents, dev_end = row
        if not date.fromisoformat(dev_end) < date.fromisoformat(holdout_start) < date.fromisoformat(holdout_end):
            raise ValueError("Holdout window must follow development and contain at least two days")
        window = [holdout_start, holdout_end]
        if status == "scored":
            metrics = json.loads(cached)
            # Older receipts did not store dates. Preserve them without recomputing.
            if metrics.get("holdout_window", window) != window:
                raise ValueError("Receipt already scored for a different window")
            return metrics
        if version != EVALUATOR_VERSION:
            raise ValueError("Sealed trial requires its original evaluator")
        metrics = _simulate_window(
            json.loads(rule_json), bars_by_symbol=bars_by_symbol, sessions=sessions,
            actions_by_symbol=actions_by_symbol, start_day=holdout_start, end_day=holdout_end,
            starting_cents=starting_cents, eligible_filings_fn=eligible_filings_fn,
            eligible_signals_fn=eligible_signals_fn,
        )
        metrics["holdout_window"] = window
        db.execute(
            """UPDATE holdout_receipts SET
                 status='scored', holdout_pnl_cents=?, holdout_bh_pnl_cents=?, holdout_metrics_json=?
               WHERE campaign_id=? AND status='sealed'""",
            (metrics["net_pnl_cents"], metrics["buy_hold_pnl_cents"], canonical_json(metrics), campaign_id),
        )
    return metrics


def render_lab_html(path):
    """Render a read-only HTML summary of hypothesis campaigns, trials, and holdout seals."""
    db_path = Path(path)
    parts = [
        "<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>",
        "<meta http-equiv=refresh content=30><title>Hypothesis lab</title>",
        "<style>body{margin:2rem auto;padding:0 1rem;max-width:64rem;font:16px system-ui;background:#f3f6f5;color:#182b25}"
        "table{width:100%;border-collapse:collapse;background:white;margin:.75rem 0}th,td{padding:.65rem;text-align:left;"
        "border-bottom:1px solid #dce5e0;white-space:nowrap}.scroll{overflow:auto}h2{margin-top:1.75rem}</style>",
        "<main><nav><a href='/'>SPY paper</a> · <a href='/cohorts'>Cohorts</a> · "
        "<a href='/research'>Research monitor</a> · <a href='/ops'>Ops status</a></nav>"
        "<h1>Hypothesis lab &amp; selection-bias registry</h1>",
    ]
    if not db_path.exists():
        parts.append("<p>No hypothesis lab database has been created yet.</p></main></html>")
        return "".join(parts).encode()

    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        trials = db.execute(
            """SELECT campaign_id, substr(trial_key, 1, 10), status, net_pnl_cents,
                      buy_hold_pnl_cents, excess_vs_bh_cents, max_drawdown_bps, costs_cents, passed_gate
               FROM trials ORDER BY registered_utc DESC LIMIT 30"""
        ).fetchall()
    if not trials:
        parts.append("<p>No trials recorded yet.</p>")
    else:
        rows = "".join(
            f"<tr><td>{escape(c)}</td><td><code>{escape(tk)}</code></td><td>{escape(st)}</td>"
            f"<td>${(pnl or 0)/100:,.2f}</td><td>${(bh or 0)/100:,.2f}</td><td>${(ex or 0)/100:,.2f}</td>"
            f"<td>{(dd or 0)/100:.2f}%</td><td>${(cost or 0)/100:,.2f}</td><td>{'PASS' if gate else 'NO'}</td></tr>"
            for c, tk, st, pnl, bh, ex, dd, cost, gate in trials
        )
        parts.append(
            "<div class=scroll><table><thead><tr><th>Campaign</th><th>Trial</th><th>Status</th>"
            "<th>Net PnL</th><th>Buy &amp; Hold</th><th>Excess</th><th>Max DD</th><th>Costs</th><th>Gate</th></tr></thead>"
            f"<tbody>{rows}</tbody></table></div>"
        )
    return ("".join(parts) + "</main></html>").encode()


def run_baseline_campaign(lab_db, *, bars_by_symbol, sessions, actions_by_symbol, data_sha256,
                          start_day, end_day, research_db=None, campaign_id="sip-baseline-2026q4-v2"):
    """Run a reproducible multi-rule baseline & ablation campaign on delayed bars."""
    create_campaign(
        lab_db, campaign_id=campaign_id, max_trials=6,
        start_day=start_day, end_day=end_day,
    )
    eligible_fn = None
    if research_db and Path(research_db).exists():
        def eligible_fn(sym, dt):
            import sec_edgar
            with closing(sqlite3.connect(Path(research_db).resolve().as_uri() + "?mode=ro", uri=True)) as rdb:
                has_tbl = rdb.execute("SELECT 1 FROM sqlite_master WHERE name='sec_filings_v1'").fetchone()
                if not has_tbl:
                    return []
                return sec_edgar.eligible_filings(rdb, dt, symbol=sym)

    candidates = [
        {
            "kind": "sma_cross", "symbols": ["SPY"], "lookback": 20, "weight": "1",
            "rebalance": "daily", "bps_per_side": 3,
            "hypothesis": "SPY close above trailing 20-session SMA reduces drawdowns vs buy-and-hold",
            "falsifier": "Trails SPY buy-and-hold or cash after 3 bps/side costs",
        },
        {
            "kind": "sma_cross", "symbols": ["SPY"], "lookback": 20, "weight": "1/5",
            "rebalance": "daily", "bps_per_side": 3,
            "hypothesis": "20% sleeve SPY SMA20 limits capital at risk while preserving positive excess",
            "falsifier": "Trails 20% SPY buy-and-hold or cash net of costs",
        },
        {
            "kind": "momentum", "symbols": ["SPY", "IWM", "EFA", "VWO"], "lookback": 20, "weight": "1/5",
            "rebalance": "weekly", "bps_per_side": 3,
            "hypothesis": "Weekly 20-session 4-ETF momentum leader beats single-ETF buy-and-hold",
            "falsifier": "Underperforms SPY buy-and-hold or cash after costs",
        },
        {
            "kind": "momentum", "symbols": ["SPY", "IWM", "EFA", "VWO"], "lookback": 63, "weight": "1/5",
            "rebalance": "weekly", "bps_per_side": 3,
            "hypothesis": "Weekly 63-session 4-ETF momentum leader improves risk-adjusted return",
            "falsifier": "Underperforms SPY buy-and-hold or cash after costs",
        },
        {
            "kind": "edgar_momentum", "symbols": ["SPY", "IWM", "EFA", "VWO"], "lookback": 20, "weight": "1/5",
            "rebalance": "weekly", "bps_per_side": 3, "edgar_forms": ["8-K", "10-K", "10-Q"], "edgar_window_days": 14,
            "hypothesis": "Point-in-time SEC EDGAR gating filters weak momentum entries",
            "falsifier": "Underperforms price-only 20-session momentum on identical dates",
        },
    ]
    results = []
    for rule in candidates:
        key, metrics = evaluate_trial(
            lab_db, campaign_id=campaign_id, rule=rule,
            bars_by_symbol=bars_by_symbol, sessions=sessions,
            actions_by_symbol=actions_by_symbol, data_sha256=data_sha256,
            eligible_filings_fn=eligible_fn,
        )
        results.append((key, rule["kind"], rule["lookback"], rule["rebalance"], metrics))
    return results


def _research_callbacks(research_db):
    if not research_db or not Path(research_db).exists():
        return None, None
    import ai_signals
    import sec_edgar

    def eligible_filings_fn(sym, dt):
        with closing(sqlite3.connect(Path(research_db).resolve().as_uri() + "?mode=ro", uri=True)) as rdb:
            if not rdb.execute("SELECT 1 FROM sqlite_master WHERE name='sec_filings_v1'").fetchone():
                return []
            return sec_edgar.eligible_filings(rdb, dt, symbol=sym)

    def eligible_signals_fn(sym, dt, *, window_days=14, min_confidence=60):
        return ai_signals.eligible_signals(research_db, sym, dt, window_days=window_days, min_confidence=min_confidence)

    return eligible_filings_fn, eligible_signals_fn


def run_ai_ablation_campaign(lab_db, *, bars_by_symbol, sessions, actions_by_symbol, data_sha256,
                             start_day, end_day, research_db, symbols,
                             campaign_id="ai-edgar-ablation-2026q4-v2"):
    """Compare price-only, EDGAR-gated, and AI-signal-gated momentum on identical single-stock dates."""
    create_campaign(
        lab_db, campaign_id=campaign_id, max_trials=6,
        start_day=start_day, end_day=end_day,
    )
    eligible_filings_fn, eligible_signals_fn = _research_callbacks(research_db)
    syms = list(symbols)
    candidates = [
        {
            "kind": "momentum", "symbols": syms, "lookback": 20, "weight": "1/5",
            "rebalance": "weekly", "bps_per_side": 3,
            "hypothesis": "20-session single-stock momentum leader beats cash and lead-stock B&H",
            "falsifier": "Underperforms lead-stock buy-and-hold or cash after 3 bps/side costs",
        },
        {
            "kind": "momentum", "symbols": syms, "lookback": 63, "weight": "1/5",
            "rebalance": "weekly", "bps_per_side": 3,
            "hypothesis": "63-session single-stock momentum leader beats cash and lead-stock B&H",
            "falsifier": "Underperforms lead-stock buy-and-hold or cash after 3 bps/side costs",
        },
        {
            "kind": "edgar_momentum", "symbols": syms, "lookback": 20, "weight": "1/5",
            "rebalance": "weekly", "bps_per_side": 3, "edgar_forms": ["8-K", "10-K", "10-Q"], "edgar_window_days": 14,
            "hypothesis": "Point-in-time SEC filing confirmation improves 20-session single-stock momentum",
            "falsifier": "Trails price-only 20-session momentum on identical single-stock dates",
        },
        {
            "kind": "ai_momentum", "symbols": syms, "lookback": 20, "weight": "1/5",
            "rebalance": "weekly", "bps_per_side": 3, "ai_min_confidence": 60, "ai_window_days": 14,
            "hypothesis": "Point-in-time AI catalyst gating improves 20-session single-stock momentum",
            "falsifier": "Trails price-only or EDGAR-only momentum after signal and trading costs",
        },
    ]
    results = []
    for rule in candidates:
        key, metrics = evaluate_trial(
            lab_db, campaign_id=campaign_id, rule=rule,
            bars_by_symbol=bars_by_symbol, sessions=sessions,
            actions_by_symbol=actions_by_symbol, data_sha256=data_sha256,
            eligible_filings_fn=eligible_filings_fn,
            eligible_signals_fn=eligible_signals_fn,
        )
        results.append((key, rule["kind"], rule["lookback"], rule["rebalance"], metrics))
    return results


if __name__ == "__main__":
    import argparse
    import market_data
    import sec_edgar

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab_db")
    parser.add_argument("--research-db")
    parser.add_argument("--mode", default="baseline", choices=("baseline", "ai-ablation"))
    parser.add_argument("--start", default="2026-08-03")
    parser.add_argument("--warmup-start", default="2026-04-15")
    parser.add_argument("--feed", default="sip")
    args = parser.parse_args()

    now = datetime.now(timezone.utc)
    end_day = now.date().isoformat()
    syms = cohort.DEFAULT_SYMBOLS if args.mode == "baseline" else tuple(sorted(sec_edgar.KNOWN_CIKS))
    bars, sessions, actions, prov = market_data.load_cohort_inputs(
        syms, start=args.warmup_start, end=end_day,
        as_of=now, feed=args.feed, delay_minutes=16,
    )
    common_end = min(rows[-1][0] for rows in bars.values())
    if args.mode == "ai-ablation":
        res = run_ai_ablation_campaign(
            args.lab_db, bars_by_symbol=bars, sessions=sessions,
            actions_by_symbol=actions, data_sha256=prov["sha256"],
            start_day=args.start, end_day=common_end,
            research_db=args.research_db, symbols=syms,
        )
    else:
        res = run_baseline_campaign(
            args.lab_db, bars_by_symbol=bars, sessions=sessions,
            actions_by_symbol=actions, data_sha256=prov["sha256"],
            start_day=args.start, end_day=common_end, research_db=args.research_db,
        )
    for key, kind, lb, reb, m in res:
        print(f"{key[:10]} {kind} lb={lb} {reb}: net=${m['net_pnl_cents']/100:.2f} "
              f"bh=${m['buy_hold_pnl_cents']/100:.2f} excess=${m['excess_vs_bh_cents']/100:.2f} pass={m['passed_gate']}")
