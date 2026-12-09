"""Tests for delayed multi-symbol market_data loader and end-to-end paper_cohort scheduling."""

from datetime import datetime, timedelta, timezone
from http.server import HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.request import urlopen
from zoneinfo import ZoneInfo

import market_data
import paper_cohort as cohort
import trading_paper as paper


class MarketDataTests(unittest.TestCase):
    def test_split_requires_positive_old_and_new_rates(self):
        for old_rate, new_rate in ((0, 2), (-1, -2), (1, 0)):
            with self.subTest(old_rate=old_rate, new_rate=new_rate):
                row = {
                    "id": "s1", "symbol": "SPY", "ex_date": "2026-09-02",
                    "old_rate": old_rate, "new_rate": new_rate,
                }
                pages = [{"corporate_actions": {"forward_splits": [row]}}]
                with self.assertRaisesRegex(ValueError, "Invalid split rates for SPY: s1"):
                    market_data.parse_multi_actions(pages, ["SPY"])

    def test_sip_requires_15_minute_delay(self):
        with self.assertRaisesRegex(ValueError, "15-minute delay"):
            market_data.load_cohort_inputs(
                ("SPY",), start="2026-12-01", end="2026-12-04",
                as_of=datetime(2026, 12, 4, 22, 0, tzinfo=timezone.utc),
                feed="sip", delay_minutes=5, request=lambda *a: [],
            )

    def test_load_cohort_inputs_pagination_and_actions(self):
        eastern = ZoneInfo("America/New_York")
        sessions_dates = [f"2026-09-{d:02d}" for d in range(1, 5)]
        calendar = [{"date": d, "open": "09:30", "close": "16:00"} for d in sessions_dates]
        as_of = datetime(2026, 9, 4, 16, 16, tzinfo=eastern)

        def fake_request(host, endpoint, params):
            if endpoint == "/v2/calendar":
                return calendar
            if endpoint == "/v2/stocks/bars":
                if "page_token" not in params:
                    bars = {}
                    for sym in ("SPY", "IWM"):
                        bars[sym] = [
                            {"t": datetime.fromisoformat(f"{d}T09:30:00-04:00").isoformat(), "o": "100", "c": "101"}
                            for d in sessions_dates[:2]
                        ] + [
                            {"t": datetime.fromisoformat(f"{d}T15:59:00-04:00").isoformat(), "o": "101", "c": "102"}
                            for d in sessions_dates[:2]
                        ]
                    return {"bars": bars, "next_page_token": "p2"}
                bars = {}
                for sym in ("SPY", "IWM"):
                    bars[sym] = [
                        {"t": datetime.fromisoformat(f"{d}T09:30:00-04:00").isoformat(), "o": "102", "c": "103"}
                        for d in sessions_dates[2:]
                    ] + [
                        {"t": datetime.fromisoformat(f"{d}T15:59:00-04:00").isoformat(), "o": "103", "c": "104"}
                        for d in sessions_dates[2:]
                    ]
                return {"bars": bars}
            if endpoint == "/v1/corporate-actions":
                return {
                    "corporate_actions": {
                        "cash_dividends": [
                            {"id": "d1", "symbol": "SPY", "ex_date": "2026-09-03", "payable_date": "2026-09-10", "rate": "1.5", "currency": "USD"},
                            {"id": "d2", "symbol": "OTHER", "ex_date": "2026-09-03", "payable_date": "2026-09-10", "rate": "1.0", "currency": "USD"},
                        ],
                        "forward_splits": [
                            {"id": "s1", "symbol": "IWM", "ex_date": "2026-09-02", "new_rate": 2, "old_rate": 1},
                        ],
                    }
                }
            raise AssertionError(f"Unexpected call: {host} {endpoint}")

        bars_by_sym, sessions, actions_by_sym, prov = market_data.load_cohort_inputs(
            ("SPY", "IWM"), start="2026-09-01", end="2026-09-04", as_of=as_of,
            feed="sip", delay_minutes=16, request=fake_request,
        )
        self.assertEqual(len(bars_by_sym["SPY"]), 4)
        self.assertEqual(len(bars_by_sym["IWM"]), 4)
        self.assertEqual(actions_by_sym["SPY"][0][2:], ("2026-09-03", "3/2", "2026-09-10"))
        self.assertEqual(actions_by_sym["IWM"][0][1:4], ("split", "2026-09-02", "2"))
        self.assertIn("SIP", prov["feed"])

    def test_run_cohort_end_to_end_and_http_route(self):
        eastern = ZoneInfo("America/New_York")
        # 65 weekday-like dates starting 2026-08-03
        all_days = []
        day = datetime(2026, 8, 3, tzinfo=eastern).date()
        while len(all_days) < 66:
            if day.weekday() < 5:
                all_days.append(day.isoformat())
            day += timedelta(days=1)

        sessions = {
            d: (
                datetime.fromisoformat(f"{d}T09:30:00").replace(tzinfo=eastern),
                datetime.fromisoformat(f"{d}T16:00:00").replace(tzinfo=eastern),
            )
            for d in all_days
        }
        # IWM climbs fastest (+20%), SPY +10%, EFA +5%, VWO -5% over the trailing 63 sessions
        bars_by_sym = {
            "IWM": [(d, "100", "120" if i >= 10 else "100") for i, d in enumerate(all_days[:-1])],
            "SPY": [(d, "100", "110" if i >= 10 else "100") for i, d in enumerate(all_days[:-1])],
            "EFA": [(d, "100", "105" if i >= 10 else "100") for i, d in enumerate(all_days[:-1])],
            "VWO": [(d, "100", "95" if i >= 10 else "100") for i, d in enumerate(all_days[:-1])],
        }
        start_day = all_days[-2]
        next_day = all_days[-1]
        now_dt = sessions[start_day][1] + timedelta(minutes=20)

        with TemporaryDirectory() as tmp:
            cohort_db = Path(tmp) / "cohort.sqlite"
            paper_db = Path(tmp) / "paper.sqlite"
            paper.connect(paper_db).close()

            checked = cohort.run_cohort(
                cohort_db, now=lambda: now_dt, bars_by_symbol=bars_by_sym,
                sessions=sessions, actions_by_symbol={}, start=start_day,
            )
            self.assertEqual(checked, 1)
            with cohort.connect(cohort_db) as db:
                intents = dict(
                    db.execute(
                        "SELECT arm, targets_json FROM intents WHERE session=?", (next_day,)
                    ).fetchall()
                )
            self.assertEqual(intents["momentum_63"], '{"IWM": "1/5"}')
            self.assertEqual(intents["matched_VWO"], '{"VWO": "1/5"}')
            self.assertEqual(intents["cash"], "{}")

            server = HTTPServer(("127.0.0.1", 0), paper.make_handler(paper_db))
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with urlopen(f"http://127.0.0.1:{port}/cohorts", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    html = resp.read().decode()
                    self.assertIn("momentum_63", html)
                    self.assertIn("matched_VWO", html)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
