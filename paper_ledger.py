"""Persistent USD paper ledger. Apply a JSON event with python -m paper_ledger DATABASE."""

import argparse
from contextlib import closing, contextmanager
from datetime import date
from fractions import Fraction
import json
import sqlite3
import sys


@contextmanager
def _connect(path):
    with closing(sqlite3.connect(path, timeout=30)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA synchronous = FULL")
        yield connection


def _quantity(value):
    if type(value) not in (str, int):
        raise ValueError("Use a decimal or rational string for exact quantities")
    quantity = Fraction(value)
    if quantity <= 0:
        raise ValueError("Quantity must be positive")
    return quantity


def _name(value):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("Expected a nonempty identifier without surrounding whitespace")
    return value


def initialize(path, *, settled_cents, fee_reserve_cents=0, positions=None):
    """Create a ledger once with an opening paper-account snapshot."""
    if (
        type(settled_cents) is not int
        or type(fee_reserve_cents) is not int
        or not 0 <= fee_reserve_cents <= settled_cents
    ):
        raise ValueError("Expected integer cents with 0 <= reserve <= settled cash")
    opening = [(_name(symbol), str(_quantity(shares)))
               for symbol, shares in (positions or {}).items()]
    with _connect(path) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("""CREATE TABLE cash (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            settled_cents INTEGER NOT NULL CHECK (settled_cents >= 0),
            fee_reserve_cents INTEGER NOT NULL
                CHECK (fee_reserve_cents BETWEEN 0 AND settled_cents)
        ) STRICT""")
        connection.execute("""CREATE TABLE positions (
            symbol TEXT PRIMARY KEY, shares TEXT NOT NULL
        ) STRICT""")
        connection.execute("""CREATE TABLE events (
            event_id TEXT PRIMARY KEY, payload TEXT NOT NULL
        ) STRICT""")
        connection.execute("""CREATE TABLE dividends (
            entitlement_id TEXT PRIMARY KEY REFERENCES events(event_id),
            symbol TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
            entitlement_date TEXT NOT NULL,
            payment_id TEXT UNIQUE REFERENCES events(event_id)
        ) STRICT""")
        connection.execute("INSERT INTO cash VALUES (1, ?, ?)", (settled_cents, fee_reserve_cents))
        connection.executemany("INSERT INTO positions VALUES (?, ?)", opening)


def _normalize(event):
    if not isinstance(event, dict):
        raise ValueError("Expected a JSON object")
    kind = event.get("kind")
    fields = {
        "split": "ratio",
        "dividend_entitlement": "rate",
        "dividend_payment": "entitlement_id",
    }
    if not isinstance(kind, str) or kind not in fields:
        raise ValueError("Unsupported corporate action")
    field = fields[kind]
    if set(event) != {"event_id", "kind", "symbol", "effective_date", field}:
        raise ValueError("Incorrect fields for " + kind)
    value = _name(event[field]) if field == "entitlement_id" else str(_quantity(event[field]))
    return {
        "event_id": _name(event["event_id"]),
        "kind": kind,
        "symbol": _name(event["symbol"]),
        "effective_date": date.fromisoformat(_name(event["effective_date"])).isoformat(),
        field: value,
    }


def _post(connection, event):
    event_id, symbol, effective = (event[key] for key in ("event_id", "symbol", "effective_date"))
    if event["kind"] == "dividend_payment":
        entitlement = connection.execute(
            """SELECT symbol, amount_cents, entitlement_date, payment_id FROM dividends
               WHERE entitlement_id = ?""", (event["entitlement_id"],)
        ).fetchone()
        if entitlement is None:
            raise ValueError("Dividend payment has no matching entitlement")
        entitled_symbol, cents, entitlement_date, payment_id = entitlement
        if symbol != entitled_symbol or effective < entitlement_date or payment_id is not None:
            raise ValueError("Dividend entitlement is incompatible or already paid")
        connection.execute("UPDATE dividends SET payment_id = ? WHERE entitlement_id = ?",
                           (event_id, event["entitlement_id"]))
        connection.execute("UPDATE cash SET settled_cents = settled_cents + ? WHERE id = 1",
                           (cents,))
        return

    position = connection.execute("SELECT shares FROM positions WHERE symbol = ?", (symbol,)).fetchone()
    shares = Fraction(position[0]) if position is not None else Fraction(0)
    if event["kind"] == "split":
        connection.execute("UPDATE positions SET shares = ? WHERE symbol = ?",
                           (str(shares * Fraction(event["ratio"])), symbol))
    else:
        # Round a positive entitlement once at the account level, half up to USD cents.
        cents = int(shares * Fraction(event["rate"]) * 100 + Fraction(1, 2))
        connection.execute("INSERT INTO dividends VALUES (?, ?, ?, ?, NULL)",
                           (event_id, symbol, cents, effective))


def apply_event(path, event, *, on_stage=None):
    """Apply an event in replay order and return True for a new posting.

    Retried identities must carry the same payload. on_stage is a fault-injection
    hook for testing process interruption at the transaction boundaries.
    """
    event = _normalize(event)
    if on_stage is not None:
        on_stage("after_receipt")
    payload = json.dumps(event, sort_keys=True)
    with _connect(path) as connection:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            previous = connection.execute("SELECT payload FROM events WHERE event_id = ?",
                                          (event["event_id"],)).fetchone()
            if previous is not None:
                if previous[0] != payload:
                    raise ValueError("Event identity was reused with a different payload")
                return False
            connection.execute("INSERT INTO events VALUES (?, ?)", (event["event_id"], payload))
            _post(connection, event)
            if on_stage is not None:
                on_stage("before_commit")
        if on_stage is not None:
            on_stage("after_commit")
    return True


def snapshot(path):
    """Read cash, positions, dividend history and event identities consistently."""
    with _connect(path) as connection, connection:
        connection.execute("BEGIN")
        settled, reserve = connection.execute(
            "SELECT settled_cents, fee_reserve_cents FROM cash WHERE id = 1"
        ).fetchone()
        dividends = {
            entitlement_id: (symbol, cents, payment_id)
            for entitlement_id, symbol, cents, payment_id in connection.execute(
                "SELECT entitlement_id, symbol, amount_cents, payment_id FROM dividends"
            )
        }
        return {
            "settled_cents": settled,
            "fee_reserve_cents": reserve,
            "spendable_cents": settled - reserve,
            "positions": {symbol: Fraction(shares) for symbol, shares in
                          connection.execute("SELECT symbol, shares FROM positions")},
            "dividends": dividends,
            "receivable_cents": sum(cents for _, cents, payment_id in dividends.values()
                                    if payment_id is None),
            "events": tuple(row[0] for row in connection.execute(
                "SELECT event_id FROM events ORDER BY event_id")),
        }


def main(argv=None, *, on_stage=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database")
    args = parser.parse_args(argv)
    try:
        posted = apply_event(args.database, json.load(sys.stdin), on_stage=on_stage)
    except (ValueError, ArithmeticError, sqlite3.Error) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps({"posted": posted}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
