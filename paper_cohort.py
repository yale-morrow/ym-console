"""Multi-arm, cash-funded paper cohort simulator with corporate actions and durable intents."""

from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from html import escape
import json
import os
from pathlib import Path
import sqlite3
import sys

SHARE_SCALE = 10**9  # 1e-9 fractional share precision
DEFAULT_SYMBOLS = ("SPY", "IWM", "EFA", "VWO")
DEFAULT_ARMS = ("momentum_63", "buy_hold_spy", "cash", "matched_SPY", "matched_IWM", "matched_EFA", "matched_VWO")


def utc_timestamp(value):
    """Format a timezone-aware datetime as a UTC ISO-8601 string."""
    if value.utcoffset() is None:
        raise ValueError("Expected a timezone-aware timestamp")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def round_half_up(value):
    """Round a non-negative Fraction to the nearest integer."""
    return int(value + Fraction(1, 2))


def floor_shares(value, *, whole_shares=False):
    """Round a non-negative Fraction down to whole shares or 1e-9 precision."""
    if value <= 0:
        return Fraction(0)
    if whole_shares:
        return Fraction(int(value))
    return Fraction(int(value * SHARE_SCALE), SHARE_SCALE)


@contextmanager
def connect(path):
    """Open a SQLite connection with foreign keys and full durability enabled."""
    with closing(sqlite3.connect(path, timeout=30)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA synchronous = FULL")
        yield db


def initialize(path, *, cohort, arms, starting_cents=100_000):
    """Create the cohort schema and opening cash balances once."""
    if type(starting_cents) is not int or starting_cents <= 0:
        raise ValueError("Starting cash must be a positive integer in cents")
    with connect(path) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS arms (
                cohort TEXT NOT NULL,
                arm TEXT NOT NULL,
                settled_cents INTEGER NOT NULL CHECK (settled_cents >= 0),
                unsettled_cents INTEGER NOT NULL CHECK (unsettled_cents >= 0),
                fee_reserve_cents INTEGER NOT NULL
                    CHECK (fee_reserve_cents BETWEEN 0 AND settled_cents),
                costs_cents INTEGER NOT NULL CHECK (costs_cents >= 0),
                PRIMARY KEY (cohort, arm)
            ) STRICT;
            CREATE TABLE IF NOT EXISTS positions (
                cohort TEXT NOT NULL,
                arm TEXT NOT NULL,
                symbol TEXT NOT NULL,
                shares TEXT NOT NULL,
                PRIMARY KEY (cohort, arm, symbol),
                FOREIGN KEY (cohort, arm) REFERENCES arms(cohort, arm)
            ) STRICT;
            CREATE TABLE IF NOT EXISTS dividends (
                cohort TEXT NOT NULL,
                arm TEXT NOT NULL,
                entitlement_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
                entitlement_date TEXT NOT NULL,
                payment_date TEXT NOT NULL,
                paid INTEGER NOT NULL CHECK (paid IN (0, 1)),
                PRIMARY KEY (cohort, arm, entitlement_id),
                FOREIGN KEY (cohort, arm) REFERENCES arms(cohort, arm)
            ) STRICT;
            CREATE TABLE IF NOT EXISTS intents (
                cohort TEXT NOT NULL,
                arm TEXT NOT NULL,
                session TEXT NOT NULL,
                created_utc TEXT NOT NULL,
                open_utc TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('pending', 'filled', 'missed_deadline', 'skipped')),
                targets_json TEXT NOT NULL,
                PRIMARY KEY (cohort, arm, session)
            ) STRICT;
            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL
            ) STRICT;
            CREATE TABLE IF NOT EXISTS equity_history (
                cohort TEXT NOT NULL,
                arm TEXT NOT NULL,
                session TEXT NOT NULL,
                nav_cents INTEGER NOT NULL,
                settled_cents INTEGER NOT NULL,
                unsettled_cents INTEGER NOT NULL,
                receivable_cents INTEGER NOT NULL,
                costs_cents INTEGER NOT NULL,
                positions_json TEXT NOT NULL,
                PRIMARY KEY (cohort, arm, session)
            ) STRICT;
        """)
        for arm in arms:
            db.execute(
                "INSERT INTO arms VALUES (?, ?, ?, 0, 0, 0)",
                (cohort, arm, starting_cents),
            )


def adjusted_closes(bars, actions, as_of_day):
    """Compute backward split- and dividend-adjusted close series up to as_of_day."""
    series = []
    for day, _, close in bars:
        if day > as_of_day:
            break
        val = Fraction(close)
        for _, kind, effective, amount, _ in actions:
            if day < effective <= as_of_day:
                val = val / Fraction(amount) if kind == "split" else val - Fraction(amount)
        series.append((day, val))
    return series


def momentum_63_signal(bars_by_symbol, actions_by_symbol, as_of_day, *, lookback=63, weight=Fraction(1, 5)):
    """Rank symbols by trailing total return; target weight on positive leader or cash."""
    ranked = []
    for symbol in sorted(bars_by_symbol):
        series = adjusted_closes(bars_by_symbol[symbol], actions_by_symbol.get(symbol, ()), as_of_day)
        if len(series) <= lookback:
            continue
        start_px = series[-(lookback + 1)][1]
        end_px = series[-1][1]
        if start_px > 0 and end_px > start_px:
            ret = (end_px - start_px) / start_px
            ranked.append((ret, symbol))
    if not ranked:
        return {}
    # Highest return first, alphabetical tie-break on equal return.
    ranked.sort(key=lambda item: (-item[0], item[1]))
    winner = ranked[0][1]
    return {winner: str(weight)}


def record_event(db, event_id, payload):
    """Idempotently record an event; raise if the same ID is reused with a different payload."""
    encoded = json.dumps(payload, sort_keys=True)
    inserted = db.execute(
        "INSERT OR IGNORE INTO events VALUES (?, ?)", (event_id, encoded)
    ).rowcount
    if not inserted:
        existing = db.execute(
            "SELECT payload FROM events WHERE event_id = ?", (event_id,)
        ).fetchone()[0]
        if existing != encoded:
            raise ValueError(f"Event ID {event_id} reused with conflicting payload")
    return bool(inserted)


def _amount(value):
    if isinstance(value, bool):
        raise ValueError("Expected a numeric amount")
    try:
        return Fraction(value)
    except (TypeError, ZeroDivisionError, OverflowError) as exc:
        raise ValueError("Invalid numeric amount") from exc


def _target_weights(targets):
    if not isinstance(targets, dict):
        raise ValueError("Expected a mapping of symbols to target weights")
    weights = {sym: _amount(w) for sym, w in targets.items()}
    if any(w < 0 for w in weights.values()) or sum(weights.values()) > 1:
        raise ValueError("Target weights must be long-only and sum to at most one")
    return weights


def submit_intent(db, *, cohort, arm, session, market_open, targets, now):
    """Persist an opening target intent before open_utc, or mark missed_deadline."""
    _target_weights(targets)
    opens = utc_timestamp(market_open)
    encoded = json.dumps(targets, sort_keys=True)
    with db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT open_utc, status, targets_json FROM intents WHERE cohort=? AND arm=? AND session=?",
            (cohort, arm, session),
        ).fetchone()
        if existing is not None:
            if existing[0] != opens or existing[2] != encoded:
                raise ValueError("Conflicting retry for existing intent slot")
            return existing[1]
        created = utc_timestamp(now())
        status = "pending" if created < opens else "missed_deadline"
        db.execute(
            "INSERT INTO intents VALUES (?, ?, ?, ?, ?, ?, ?)",
            (cohort, arm, session, created, opens, status, encoded),
        )
        return status


def _apply_corporate_actions(db, *, cohort, arm, session, actions_by_symbol):
    """Apply splits and dividend entitlements/payments for the given session."""
    for symbol, actions in sorted(actions_by_symbol.items()):
        for action_id, kind, effective, value, payment in actions:
            if effective != session:
                continue
            event_id = f"{cohort}/{arm}/ca/{action_id}"
            if not record_event(db, event_id, {"symbol": symbol, "kind": kind, "effective": effective, "value": str(value)}):
                continue
            row = db.execute(
                "SELECT shares FROM positions WHERE cohort=? AND arm=? AND symbol=?",
                (cohort, arm, symbol),
            ).fetchone()
            shares = Fraction(row[0]) if row else Fraction(0)
            if kind == "split" and shares > 0:
                db.execute(
                    "UPDATE positions SET shares=? WHERE cohort=? AND arm=? AND symbol=?",
                    (str(shares * Fraction(value)), cohort, arm, symbol),
                )
            elif kind == "dividend" and shares > 0:
                cents = round_half_up(shares * Fraction(value) * 100)
                db.execute(
                    "INSERT INTO dividends VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
                    (cohort, arm, action_id, symbol, cents, effective, payment),
                )

    due_rows = db.execute(
        "SELECT entitlement_id, amount_cents FROM dividends WHERE cohort=? AND arm=? AND paid=0 AND payment_date<=?",
        (cohort, arm, session),
    ).fetchall()
    for ent_id, amount_cents in due_rows:
        pay_event = f"{cohort}/{arm}/divpay/{ent_id}"
        if record_event(db, pay_event, {"entitlement_id": ent_id, "amount_cents": amount_cents, "session": session}):
            db.execute(
                "UPDATE dividends SET paid=1 WHERE cohort=? AND arm=? AND entitlement_id=?",
                (cohort, arm, ent_id),
            )
            db.execute(
                "UPDATE arms SET settled_cents=settled_cents+? WHERE cohort=? AND arm=?",
                (amount_cents, cohort, arm),
            )


def _nav_cents(db, *, cohort, arm, opens_or_closes_by_symbol):
    """Compute current total NAV in cents (cash + unsettled + receivables + mark-to-market)."""
    settled, unsettled, _, _ = db.execute(
        "SELECT settled_cents, unsettled_cents, fee_reserve_cents, costs_cents FROM arms WHERE cohort=? AND arm=?",
        (cohort, arm),
    ).fetchone()
    receivable = db.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) FROM dividends WHERE cohort=? AND arm=? AND paid=0",
        (cohort, arm),
    ).fetchone()[0]
    pos_value = 0
    for symbol, shares_str in db.execute(
        "SELECT symbol, shares FROM positions WHERE cohort=? AND arm=?", (cohort, arm)
    ).fetchall():
        shares = Fraction(shares_str)
        if shares > 0:
            price = _amount(opens_or_closes_by_symbol[symbol])
            if price < 0:
                raise ValueError(f"Negative mark for {symbol}")
            pos_value += round_half_up(shares * price * 100)
    return settled + unsettled + receivable + pos_value


def _exit_reserve(shares, spread_cents, per_share_cents):
    return round_half_up(shares * spread_cents) + round_half_up(shares * per_share_cents)


def _funded_buy(desired, held, available, price_cents, spread_cents, per_share_cents, whole_shares):
    """Cap quantity by both unrounded economics and the actual rounded cash postings."""
    unit_cost = price_cents + 2 * (spread_cents + per_share_cents)
    # A split can leave an odd fraction even when the target itself is whole.
    quantity = floor_shares(min(desired, available / unit_cost), whole_shares=whole_shares)
    old_reserve = _exit_reserve(held, spread_cents, per_share_cents)

    def postings(qty):
        debit = round_half_up(qty * (price_cents + spread_cents)) + round_half_up(qty * per_share_cents)
        added = _exit_reserve(held + qty, spread_cents, per_share_cents) - old_reserve
        return debit, added

    debit, added = postings(quantity)
    if debit + added > available:
        # Independently rounded fees can push an otherwise affordable order
        # over budget. Search the integral share ticks only on that boundary.
        scale = 1 if whole_shares else SHARE_SCALE
        lo, hi = 0, int(quantity * scale)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if sum(postings(Fraction(mid, scale))) <= available:
                lo = mid
            else:
                hi = mid - 1
        quantity = Fraction(lo, scale)
        debit, added = postings(quantity)
    return quantity, debit, added


def _execute_rebalance(db, *, cohort, arm, session, targets, open_prices, bps_per_side=3,
                       per_share_cents=0, whole_shares=False, min_order_cents=500):
    """Execute sells then buys at session open within settled cash and owned units."""
    bps_per_side = _amount(bps_per_side)
    per_share_cents = _amount(per_share_cents)
    min_order_cents = _amount(min_order_cents)
    if not 0 <= bps_per_side < 10_000 or per_share_cents < 0 or min_order_cents < 0:
        raise ValueError("Invalid trading cost or minimum order")
    nav = _nav_cents(db, cohort=cohort, arm=arm, opens_or_closes_by_symbol=open_prices)
    current = {
        sym: Fraction(sh)
        for sym, sh in db.execute(
            "SELECT symbol, shares FROM positions WHERE cohort=? AND arm=?", (cohort, arm)
        ).fetchall()
    }
    target_weights = _target_weights(targets)
    tradable = current.keys() | {sym for sym, weight in target_weights.items() if weight > 0}
    prices = {sym: _amount(open_prices[sym]) for sym in tradable}
    if any(px <= 0 for px in prices.values()):
        raise ValueError("Execution prices must be positive")

    # Sales settle tomorrow. Commissions exceeding the proceeds must be
    # covered by settled cash today, never silently waived.
    sale_shortfall = 0
    for symbol in sorted(set(current) | set(target_weights)):
        held = current.get(symbol, Fraction(0))
        if held <= 0:
            continue
        open_px = prices[symbol]
        desired_cents = nav * target_weights.get(symbol, Fraction(0))
        desired_shares = floor_shares(desired_cents / (open_px * 100), whole_shares=whole_shares)
        if desired_shares >= held:
            continue
        sell_shares = held - desired_shares
        gross_cents = sell_shares * open_px * 100
        if gross_cents < min_order_cents and desired_shares > 0:
            continue
        exec_px = open_px * Fraction(10_000 - bps_per_side, 10_000)
        net_proceeds = round_half_up(sell_shares * exec_px * 100) - round_half_up(sell_shares * per_share_cents)
        cost = round_half_up(gross_cents) - net_proceeds
        shortfall = max(0, -net_proceeds)
        net_proceeds = max(0, net_proceeds)
        event_id = f"{cohort}/{arm}/sell/{session}/{symbol}"
        if record_event(db, event_id, {"shares": str(sell_shares), "proceeds": net_proceeds, "cost": cost}):
            sale_shortfall += shortfall
            new_shares = held - sell_shares
            current[symbol] = new_shares
            if new_shares == 0:
                db.execute("DELETE FROM positions WHERE cohort=? AND arm=? AND symbol=?", (cohort, arm, symbol))
            else:
                db.execute("UPDATE positions SET shares=? WHERE cohort=? AND arm=? AND symbol=?",
                           (str(new_shares), cohort, arm, symbol))
            db.execute(
                "UPDATE arms SET unsettled_cents=unsettled_cents+?, costs_cents=costs_cents+? WHERE cohort=? AND arm=?",
                (net_proceeds, max(0, cost), cohort, arm),
            )

    # Re-estimate reserves at the current open, including legacy positions.
    # Spread is deducted from future sale proceeds, so a price rise can use
    # all available cash for the estimate, but never trigger borrowing.
    settled = db.execute(
        "SELECT settled_cents FROM arms WHERE cohort=? AND arm=?", (cohort, arm)
    ).fetchone()[0] - sale_shortfall
    if settled < 0:
        raise ValueError("Insufficient settled cash for sale commission")
    if sum(round_half_up(q * per_share_cents) for q in current.values()) > settled:
        raise ValueError("Insufficient settled cash to reserve exit commissions")
    spread = {sym: px * 100 * bps_per_side / 10_000 for sym, px in prices.items()}
    reserve = min(settled, sum(
        _exit_reserve(shares, spread[sym], per_share_cents) for sym, shares in current.items()
    ))
    db.execute(
        "UPDATE arms SET settled_cents=?, fee_reserve_cents=? WHERE cohort=? AND arm=?",
        (settled, reserve, cohort, arm),
    )

    for symbol in sorted(target_weights):
        weight = target_weights[symbol]
        if weight <= 0:
            continue
        held = current.get(symbol, Fraction(0))
        open_px = prices[symbol]
        desired_cents = nav * weight
        desired_shares = floor_shares(desired_cents / (open_px * 100), whole_shares=whole_shares)
        if desired_shares <= held:
            continue
        buy_shares, debit, added = _funded_buy(
            desired_shares - held, held, settled - reserve, open_px * 100,
            spread[symbol], per_share_cents, whole_shares,
        )
        if debit <= 0 or debit < min_order_cents:
            continue
        cost = debit - round_half_up(buy_shares * open_px * 100)
        event_id = f"{cohort}/{arm}/buy/{session}/{symbol}"
        if record_event(db, event_id, {"shares": str(buy_shares), "debit": debit, "cost": cost}):
            new_shares = held + buy_shares
            db.execute(
                """INSERT INTO positions VALUES (?, ?, ?, ?)
                   ON CONFLICT(cohort, arm, symbol) DO UPDATE SET shares=excluded.shares""",
                (cohort, arm, symbol, str(new_shares)),
            )
            settled -= debit
            reserve += added
            db.execute(
                "UPDATE arms SET settled_cents=?, fee_reserve_cents=?, costs_cents=costs_cents+? "
                "WHERE cohort=? AND arm=?",
                (settled, reserve, max(0, cost), cohort, arm),
            )


def process_session(path, *, cohort, arm, session, open_prices, close_prices,
                    actions_by_symbol=None, bps_per_side=3, per_share_cents=0,
                    whole_shares=False, min_order_cents=500, replay_targets=None):
    """Settle, execute and snapshot a session.

    The isolated sim cohort can replay historical targets without creating
    forward intents. None leaves holdings alone, while {} requests cash.
    """
    if replay_targets is not None and cohort != "sim":
        raise ValueError("Historical replay targets require the sim cohort")
    actions_by_symbol = actions_by_symbol or {}
    with connect(path) as db, db:
        db.execute("BEGIN IMMEDIATE")
        intent = db.execute(
            "SELECT status, targets_json FROM intents WHERE cohort=? AND arm=? AND session=?",
            (cohort, arm, session),
        ).fetchone()
        if replay_targets is not None and intent is not None:
            raise ValueError("Cannot mix replay targets and persisted intents")
        snap_event = f"{cohort}/{arm}/eod/{session}"
        existing_eod = db.execute(
            "SELECT nav_cents FROM equity_history WHERE cohort=? AND arm=? AND session=?",
            (cohort, arm, session),
        ).fetchone()
        if existing_eod is not None:
            return existing_eod[0]
        if db.execute(
            "SELECT 1 FROM equity_history WHERE cohort=? AND arm=? AND session>? LIMIT 1",
            (cohort, arm, session),
        ).fetchone():
            raise ValueError(f"Cannot post session {session} out of order against later balances")

        _apply_corporate_actions(
            db, cohort=cohort, arm=arm, session=session, actions_by_symbol=actions_by_symbol
        )
        # Settle prior session's T+1 sale proceeds unconditionally at session start.
        unsettled = db.execute(
            "SELECT unsettled_cents FROM arms WHERE cohort=? AND arm=?", (cohort, arm)
        ).fetchone()[0]
        if unsettled > 0 and record_event(db, f"{cohort}/{arm}/settle/{session}", {"amount": unsettled}):
            db.execute(
                "UPDATE arms SET settled_cents=settled_cents+?, unsettled_cents=0 WHERE cohort=? AND arm=?",
                (unsettled, cohort, arm),
            )
        pending = intent is not None and intent[0] == "pending"
        if pending or replay_targets is not None:
            targets = json.loads(intent[1]) if pending else replay_targets
            _execute_rebalance(
                db, cohort=cohort, arm=arm, session=session, targets=targets,
                open_prices=open_prices, bps_per_side=bps_per_side,
                per_share_cents=per_share_cents, whole_shares=whole_shares,
                min_order_cents=min_order_cents,
            )
        if pending:
            db.execute(
                "UPDATE intents SET status='filled' WHERE cohort=? AND arm=? AND session=?",
                (cohort, arm, session),
            )

        nav = _nav_cents(db, cohort=cohort, arm=arm, opens_or_closes_by_symbol=close_prices)
        settled, unsettled, _, costs = db.execute(
            "SELECT settled_cents, unsettled_cents, fee_reserve_cents, costs_cents FROM arms WHERE cohort=? AND arm=?",
            (cohort, arm),
        ).fetchone()
        receivable = db.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) FROM dividends WHERE cohort=? AND arm=? AND paid=0",
            (cohort, arm),
        ).fetchone()[0]
        pos = {
            sym: sh for sym, sh in db.execute(
                "SELECT symbol, shares FROM positions WHERE cohort=? AND arm=? ORDER BY symbol",
                (cohort, arm),
            ).fetchall()
        }
        if record_event(db, snap_event, {"nav": nav, "settled": settled, "unsettled": unsettled}):
            db.execute(
                "INSERT INTO equity_history VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (cohort, arm, session, nav, settled, unsettled, receivable, costs, json.dumps(pos)),
            )
        return nav


def run_cohort(path, *, now, bars_by_symbol, sessions, actions_by_symbol, start,
               cohort="etf-momentum-v1", symbols=DEFAULT_SYMBOLS, starting_cents=100_000,
               weight=Fraction(1, 5), delay_minutes=16):
    """Process completed sessions and queue the next open across active and control arms."""
    arms = ("momentum_63", "buy_hold_spy", "cash", *(f"matched_{sym}" for sym in symbols))
    with connect(path) as db:
        has_arms = db.execute("SELECT 1 FROM sqlite_master WHERE name='arms'").fetchone()
        existing = db.execute("SELECT COUNT(*) FROM arms WHERE cohort=?", (cohort,)).fetchone()[0] if has_arms else 0
    if not existing:
        initialize(path, cohort=cohort, arms=arms, starting_cents=starting_cents)

    safe_now = now()
    cutoff = safe_now - timedelta(minutes=delay_minutes)
    bar_maps = {sym: {row[0]: row for row in rows} for sym, rows in bars_by_symbol.items()}
    eligible_days = sorted(
        day for day, (_, closes) in sessions.items()
        if closes <= cutoff and day >= start
    )
    # A gap could skip a split, settlement or pending order. Check the entire
    # batch before any arm advances beyond the missing session.
    for day in eligible_days:
        for sym in symbols:
            if day not in bar_maps.get(sym, {}):
                raise ValueError(f"Missing completed bar for {sym} on {day}")
    for day in eligible_days:
        open_prices = {sym: bar_maps[sym][day][1] for sym in symbols}
        close_prices = {sym: bar_maps[sym][day][2] for sym in symbols}
        for arm in arms:
            process_session(
                path, cohort=cohort, arm=arm, session=day,
                open_prices=open_prices, close_prices=close_prices,
                actions_by_symbol=actions_by_symbol,
            )

    future = sorted((day, opens) for day, (opens, _) in sessions.items() if safe_now < opens and day >= start)
    if future:
        next_day, opens = future[0]
        previous = max((prior for prior in sessions if prior < next_day), default=None)
        if previous and all(previous in bar_maps[sym] and sessions[previous][1] <= cutoff for sym in symbols):
            active_targets = momentum_63_signal(bars_by_symbol, actions_by_symbol, previous, weight=weight)
            total_weight = sum(Fraction(w) for w in active_targets.values())
            arm_targets = {
                "momentum_63": active_targets,
                "buy_hold_spy": {"SPY": str(weight)},
                "cash": {},
            }
            for sym in symbols:
                arm_targets[f"matched_{sym}"] = {sym: str(total_weight)} if total_weight > 0 else {}
            with connect(path) as db:
                for arm, targets in arm_targets.items():
                    submit_intent(
                        db, cohort=cohort, arm=arm, session=next_day,
                        market_open=opens, targets=targets, now=now,
                    )
    return len(eligible_days)


def scheduled(path, *, feed="sip", delay_minutes=16, start=None, symbols=DEFAULT_SYMBOLS):
    """Fetch delayed market data for the 4-ETF cohort and advance cohort state."""
    import market_data

    now = lambda: datetime.now(timezone.utc)
    try:
        captured = now()
        cohort_start = start or os.environ.get("TRADING_COHORT_START") or captured.date().isoformat()
        warmup = (date.fromisoformat(cohort_start) - timedelta(days=140)).isoformat()
        end = (captured.date() + timedelta(days=10)).isoformat()
        bars_by_symbol, sessions, actions_by_symbol, _ = market_data.load_cohort_inputs(
            symbols, start=warmup, end=end, as_of=captured, feed=feed, delay_minutes=delay_minutes
        )
        checked = run_cohort(
            path, now=now, bars_by_symbol=bars_by_symbol, sessions=sessions,
            actions_by_symbol=actions_by_symbol, start=cohort_start,
            symbols=symbols, delay_minutes=delay_minutes,
        )
        print(f"cohort-{feed}: checked {checked} completed sessions")
        return 0
    except (ValueError, OSError, KeyError) as error:
        print(f"cohort-{feed} blocked: {error}", file=sys.stderr)
        return 1


def render_cohort_html(path):
    """Render a read-only HTML summary page for cohort.sqlite."""
    db_path = Path(path)
    parts = [
        "<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>",
        "<meta http-equiv=refresh content=30><title>Multi-ETF paper cohorts</title>",
        "<style>body{margin:2rem auto;padding:0 1rem;max-width:64rem;font:16px system-ui;background:#f3f6f5;color:#182b25}"
        "table{width:100%;border-collapse:collapse;background:white;margin:.75rem 0}th,td{padding:.65rem;text-align:left;"
        "border-bottom:1px solid #dce5e0;white-space:nowrap}.scroll{overflow:auto}h2{margin-top:1.75rem}</style>",
        "<main><nav><a href='/'>SPY paper</a> · <a href='/lab'>Hypothesis lab</a> · <a href='/research'>Research monitor</a> · <a href='/ops'>Ops status</a></nav>"
        "<h1>Multi-ETF paper cohorts</h1>",
    ]
    if not db_path.exists():
        parts.append("<p>No multi-ETF cohort database has been initialized yet.</p></main></html>")
        return "".join(parts).encode()

    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(
            """SELECT cohort, arm, session, nav_cents, settled_cents, unsettled_cents, receivable_cents, costs_cents, positions_json
               FROM equity_history e
               WHERE session = (SELECT MAX(session) FROM equity_history e2 WHERE e2.cohort=e.cohort AND e2.arm=e.arm)
               ORDER BY cohort, nav_cents DESC, arm"""
        ).fetchall()
        intents = db.execute(
            "SELECT cohort, arm, session, status, targets_json FROM intents ORDER BY session DESC, arm LIMIT 20"
        ).fetchall()
    if rows:
        body_rows = "".join(
            f"<tr><td>{escape(c)}</td><td>{escape(a)}</td><td>{escape(s)}</td>"
            f"<td>${nav/100:,.2f}</td><td>${st/100:,.2f}</td><td>${un/100:,.2f}</td>"
            f"<td>${rec/100:,.2f}</td><td>${cost/100:,.2f}</td><td><code>{escape(pos)}</code></td></tr>"
            for c, a, s, nav, st, un, rec, cost, pos in rows
        )
        parts.append(
            "<div class=scroll><table><thead><tr><th>Cohort</th><th>Arm</th><th>Session</th><th>NAV</th>"
            "<th>Settled</th><th>Unsettled</th><th>Receivable</th><th>Costs</th><th>Positions</th></tr></thead>"
            f"<tbody>{body_rows}</tbody></table></div>"
        )
    else:
        parts.append("<p>No completed cohort sessions yet.</p>")
    if intents:
        i_rows = "".join(
            f"<tr><td>{escape(c)}</td><td>{escape(a)}</td><td>{escape(s)}</td>"
            f"<td>{escape(st)}</td><td><code>{escape(tgt)}</code></td></tr>"
            for c, a, s, st, tgt in intents
        )
        parts.append(
            "<h2>Recent cohort intents</h2><div class=scroll><table><thead><tr>"
            "<th>Cohort</th><th>Arm</th><th>Session</th><th>Status</th><th>Targets</th></tr></thead>"
            f"<tbody>{i_rows}</tbody></table></div>"
        )
    return ("".join(parts) + "</main></html>").encode()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("scheduled",))
    parser.add_argument("database")
    parser.add_argument("--feed", default="sip")
    parser.add_argument("--start")
    args = parser.parse_args()
    raise SystemExit(scheduled(args.database, feed=args.feed, start=args.start))
