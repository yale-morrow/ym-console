"""Exercise abrupt process termination through the ledger's JSON service entry point."""

from decimal import Decimal, ROUND_DOWN
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from paper_ledger import initialize, snapshot


SPLIT = dict(event_id="crwd-split", kind="split", symbol="CRWD",
             effective_date="2026-07-02", ratio="4")
ENTITLEMENT = dict(event_id="spy-entitlement", kind="dividend_entitlement", symbol="SPY",
                   effective_date="2026-09-18", rate="1.88883")
PAYMENT = dict(event_id="spy-payment", kind="dividend_payment", symbol="SPY",
               effective_date="2026-10-30", entitlement_id=ENTITLEMENT["event_id"])

WORKER = """import os
import sys
from paper_ledger import main

def cut(stage):
    if stage == sys.argv[2]:
        os._exit(73)

raise SystemExit(main([sys.argv[1]], on_stage=cut))
"""


def deliver(path, event, cut=None):
    args = ["-m", "paper_ledger", str(path)]
    if cut is not None:
        args = ["-c", WORKER, str(path), cut]
    return subprocess.run(
        [sys.executable, "-B", *args], input=json.dumps(event), capture_output=True,
        text=True, cwd=Path(__file__).resolve().parent, timeout=15,
    )


class CorporateActionReplay(unittest.TestCase):
    def test_nine_interruptions(self):
        opening_shares = (Decimal("100") / Decimal("772.74")).quantize(
            Decimal("0.000000001"), rounding=ROUND_DOWN,
        )
        self.assertEqual(opening_shares, Decimal("0.129409633"))
        split_shares = opening_shares * 4
        self.assertEqual((Decimal("0.25") * Decimal("1.88883")).quantize(Decimal("0.01")),
                         Decimal("0.47"))

        def state(positions, *, settled=1000, receivable=0, dividends=None, events=()):
            return dict(settled_cents=settled, fee_reserve_cents=125,
                        spendable_cents=settled - 125, positions=positions,
                        receivable_cents=receivable, dividends=dividends or {}, events=events)

        crwd = {"CRWD": Fraction(opening_shares)}
        spy = {"SPY": Fraction("0.25")}
        entitled = state(spy, receivable=47,
                         dividends={"spy-entitlement": ("SPY", 47, None)},
                         events=("spy-entitlement",))
        cases = (
            (SPLIT, state(crwd), state({"CRWD": Fraction(split_shares)}, events=("crwd-split",)), None),
            (ENTITLEMENT, state(spy), entitled, None),
            (PAYMENT, entitled, state(spy, settled=1047,
                                      dividends={"spy-entitlement": ("SPY", 47, "spy-payment")},
                                      events=("spy-entitlement", "spy-payment")), ENTITLEMENT),
        )
        for event, before, after, prerequisite in cases:
            for cut in ("after_receipt", "before_commit", "after_commit"):
                with self.subTest(event=event["kind"], cut=cut), TemporaryDirectory() as directory:
                    path = Path(directory) / "ledger.sqlite3"
                    initialize(path, settled_cents=1000, fee_reserve_cents=125,
                               positions={symbol: str(shares) for symbol, shares in before["positions"].items()})
                    if prerequisite is not None:
                        self.assert_delivery(path, prerequisite, posted=True)
                    self.assertEqual(snapshot(path), before)

                    result = deliver(path, event, cut=cut)
                    self.assertEqual(result.returncode, 73, result.stderr)
                    committed = cut == "after_commit"
                    self.assertEqual(snapshot(path), after if committed else before)

                    self.assert_delivery(path, event, posted=not committed)
                    self.assertEqual(snapshot(path), after)
                    self.assert_delivery(path, event, posted=False)
                    final = snapshot(path)
                    self.assertEqual(final, after)
                    if event == SPLIT:
                        closing_change = (final["positions"]["CRWD"] * Fraction("193.98")
                                          - crwd["CRWD"] * Fraction("772.74"))
                        self.assertEqual(round(closing_change, 2), Fraction("0.41"))

    def assert_delivery(self, path, event, *, posted):
        result = deliver(path, event)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"posted": posted})
