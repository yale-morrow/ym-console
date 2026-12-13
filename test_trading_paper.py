from contextlib import closing
from datetime import datetime, timedelta, timezone
from tempfile import TemporaryDirectory
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
from unittest import TestCase
from unittest.mock import patch

import trading_paper as paper


class RequestBodyTests(TestCase):
    def test_truncated_json_is_rejected_before_processing(self):
        client, server = socket.socketpair()
        with TemporaryDirectory() as folder, client, server:
            handler = paper.make_handler(Path(folder) / "paper.sqlite")
            client.settimeout(2)
            client.sendall(
                b"POST /auth/login HTTP/1.0\r\nHost: localhost\r\nContent-Length: 5\r\n\r\n{}"
            )
            client.shutdown(socket.SHUT_WR)
            with patch.object(paper.auth_guard.AuthGuard, "verify_token", return_value=False) as verify:
                handler(server, ("127.0.0.1", 0), None)
                self.assertIn(b" 400 ", client.recv(256))
                verify.assert_not_called()

    def test_cross_origin_post_rejected_without_leaving_unread_input(self):
        client, server = socket.socketpair()
        remaining = []
        with TemporaryDirectory() as folder, client, server:
            class Handler(paper.make_handler(Path(folder) / "paper.sqlite")):
                def do_POST(self):
                    super().do_POST()
                    remaining.append(self.rfile.read())

            client.settimeout(2)
            client.sendall(
                b"POST /auth/login HTTP/1.0\r\nHost: localhost\r\nOrigin: https://foreign.invalid\r\n"
                b"Content-Length: 2\r\n\r\n{}"
            )
            client.shutdown(socket.SHUT_WR)
            Handler(server, ("127.0.0.1", 0), None)
            self.assertIn(b" 403 ", client.recv(256))
            self.assertEqual(remaining, [b""])


class ForwardTimingTests(TestCase):
    def test_conflicting_retry_cannot_confirm_an_interrupted_intent(self):
        opens = datetime(2026, 11, 30, 14, 30, tzinfo=timezone.utc)
        order = dict(session="2026-11-30", portfolio="strategy", market_open=opens)
        before = opens - timedelta(minutes=1)
        with TemporaryDirectory() as folder, closing(paper.connect(Path(folder) / "paper.sqlite")) as db:
            # Recovery after the intent committed but before confirmation.
            with db:
                db.execute("INSERT INTO forward_intents VALUES (?, ?, ?, ?, 1)", (
                    order["session"], order["portfolio"], paper.utc_timestamp(before),
                    paper.utc_timestamp(opens),
                ))
            with self.assertRaisesRegex(ValueError, "Conflicting"):
                paper.persist_intent(db, **order, target_long=False, now=lambda: before)
            self.assertEqual(db.execute("SELECT count(*) FROM forward_confirmations").fetchone()[0], 0)
            self.assertFalse(paper.persist_intent(db, **order, target_long=True, now=lambda: before))
            self.assertTrue(paper.eligible_intent(db, **order, now=lambda: opens))

    def test_missed_open_and_reconciliation(self):
        opens = datetime(2026, 11, 30, 14, 30, tzinfo=timezone.utc)
        order = dict(session="2026-11-30", portfolio="strategy", market_open=opens)
        with TemporaryDirectory() as folder, patch.object(paper, "datetime") as clock:
            path = Path(folder) / "paper.sqlite"
            db = paper.connect(path)
            try:
                created = opens - timedelta(seconds=30)
                clock.now.return_value = created
                self.assertTrue(paper.persist_intent(db, **order, target_long=True))
                self.assertIsNone(paper.eligible_intent(db, **order))
            finally:
                db.close()
            db = paper.connect(path)
            try:
                clock.now.return_value = opens
                missed = dict(order, portfolio="buy_hold")
                self.assertFalse(paper.persist_intent(db, **missed, target_long=True))
                self.assertIsNone(paper.eligible_intent(db, **missed))
                self.assertFalse(paper.persist_intent(db, **order, target_long=True))
                self.assertTrue(paper.eligible_intent(db, **order))
                self.assertEqual(db.execute("SELECT created_utc FROM forward_intents").fetchall(),
                                 [(paper.utc_timestamp(created),)])
            finally:
                db.close()


class ScheduledIntegrationTests(TestCase):
    def test_forward_reads_only_latest_cumulative_payload_and_checks_history(self):
        rows = paper.fixture()[:22]
        sessions = {
            day: (datetime.fromisoformat(day + "T13:30:00+00:00"),
                  datetime.fromisoformat(day + "T20:00:00+00:00"))
            for day, _, _ in rows
        }
        now = lambda: sessions[rows[-1][0]][1] + timedelta(minutes=5)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "paper.sqlite"
            paper.forward(path, now, rows, sessions, "forward-fixture")
            with patch.object(paper.json, "loads", wraps=paper.json.loads) as loads:
                paper.forward(path, now, rows, sessions, "forward-fixture")
                self.assertEqual(loads.call_count, 1)
            revised = [(rows[0][0], 101, 101), *rows[1:]]
            with self.assertRaisesRegex(ValueError, "Market data changed"):
                paper.forward(path, now, revised, sessions, "forward-fixture")

    def test_split_rates_must_be_individually_positive(self):
        for new, old in ((-2, -1), (2, 0), (0, 1)):
            with self.subTest(new=new, old=old), self.assertRaisesRegex(ValueError, "split"):
                paper.parse_actions([{"corporate_actions": {"reverse_splits": [{
                    "id": "bad", "ex_date": "2026-09-01", "symbol": "SPY",
                    "new_rate": new, "old_rate": old,
                }]}}])

    def invoke(self, path, stamp):
        subprocess.run([sys.executable, "-B", paper.__file__, "scheduled", str(path),
                        "--fixture-clock", stamp], check=True, capture_output=True)

    def test_forward_job_with_retries_and_recovery(self):
        for prior, recovery in [(True, "2026-08-31"), (False, "2026-08-31"),
                                (True, "2026-09-02")]:
            with self.subTest(prior=prior, recovery=recovery), TemporaryDirectory() as folder:
                path = Path(folder) / "paper.sqlite"
                if prior:
                    self.invoke(path, "2026-08-28T21:15:00+00:00")
                for _ in range(2):
                    self.invoke(path, recovery + "T21:15:00+00:00")
                db = sqlite3.connect(path)
                try:
                    self.assertEqual(db.execute("SELECT count(*) FROM runs").fetchone()[0], 1)
                    self.assertEqual(db.execute(
                        "SELECT count(*) FROM forward_fills WHERE portfolio='strategy'"
                    ).fetchone()[0], int(prior))
                    self.assertEqual(db.execute("SELECT count(*) FROM forward_fills").fetchone()[0],
                                     2 if prior else 0)
                finally:
                    db.close()
                html = paper.dashboard(path).decode()
                self.assertIn("forward-fixture/2026-08-31", html)
                self.assertEqual("No intent persisted before the open" in html, not prior)
                self.assertEqual("<td>buy</td>" in html, prior)

    def test_next_open_requires_bar_for_previous_exchange_session(self):
        rows = paper.fixture()[:21]
        previous = "2026-09-01"
        next_day = "2026-09-03"
        sessions = {
            day: (datetime.fromisoformat(day + "T13:30:00+00:00"),
                  datetime.fromisoformat(day + "T20:00:00+00:00"))
            for day in [*(row[0] for row in rows), previous, next_day]
        }
        now = lambda: datetime.fromisoformat("2026-09-02T21:15:00+00:00")
        out_of_calendar = ("2026-09-02", "625", "625")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "paper.sqlite"
            paper.forward(path, now, [*rows, out_of_calendar], sessions,
                          "forward-fixture", start=next_day)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM forward_intents").fetchone()[0], 0)
            paper.forward(path, now, [*rows, (previous, "625", "625"), out_of_calendar],
                          sessions, "forward-fixture", start=next_day)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT session FROM forward_intents").fetchall(),
                                 [("forward-fixture/" + next_day,)] * 2)

    def test_iex_and_actions(self):
        opens = datetime.fromisoformat("2026-08-31T13:30:00+00:00")
        closes = opens + timedelta(hours=6, minutes=30)
        pages = [{"bars": {"SPY": [
            {"t": opens.isoformat(), "o": "625", "c": "625"},
            {"t": (closes - timedelta(minutes=1)).isoformat(), "o": "626", "c": "627"},
            {"t": closes.isoformat(), "o": "999", "c": "999"},
        ]}}]
        sessions = {"2026-08-31": (opens, closes)}
        self.assertEqual(paper.regular_bars(pages, sessions), [("2026-08-31", "625", "627")])
        with self.assertRaisesRegex(ValueError, "Missing"):
            paper.regular_bars([], sessions)
        actions = paper.parse_actions([{"corporate_actions": {
            "forward_splits": [{"symbol": "SPY", "id": "s", "ex_date": "2026-09-01",
                                "new_rate": 2, "old_rate": 1}],
            "cash_dividends": [{"symbol": "SPY", "id": "d", "ex_date": "2026-09-01",
                                "payable_date": "2026-09-02", "rate": "1", "currency": "USD"}],
        }}])
        rows = paper.fixture()[:21] + [("2026-09-01", "312", "312"), ("2026-09-02", "312", "312")]
        result = [row for row in paper.replay(rows, actions=actions)["equity"] if row[1] == "buy_hold"]
        self.assertEqual(result[1][2:5], (100081, 37481, "2"))
        self.assertEqual(result[2][2:5], (100081, 37681, "2"))
