"""Tests for console_store SQLite OOP persistence and YM // Console HTTP endpoints."""

import base64
from contextlib import closing
from datetime import date, datetime, timezone
from http.server import HTTPServer
import io
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zipfile

import console_oracle
import console_store
import external_connectors
import fit_analytics
import fit_oracle
import trading_paper as paper
import watchlist_service


class ConsoleStoreTests(unittest.TestCase):
    def test_quote_provider_reports_malformed_quote_as_error(self):
        payloads = [
            [],
            {"chart": {"result": [42]}},
            {"chart": {"result": [{"meta": {"regularMarketPrice": "Infinity"}}]}},
        ]
        for payload in payloads:
            with self.subTest(payload=payload):
                opener = mock.Mock(return_value=io.BytesIO(json.dumps(payload).encode()))
                quote = watchlist_service.YahooQuoteProvider(opener=opener).fetch_quote("SPY")
                self.assertEqual(quote.market_state, "ERROR")
                self.assertTrue(quote.error)

    def test_watchlist_rejects_nonstring_tickers(self):
        with TemporaryDirectory() as tmp:
            store = console_store.TileStore(Path(tmp) / "console.sqlite")
            for operation in (store.add_watchlist_symbol, store.remove_watchlist_symbol):
                with self.subTest(operation=operation.__name__):
                    with self.assertRaisesRegex(ValueError, "Invalid ticker symbol"):
                        operation(42)

    def test_fit_entry_rejects_nonfinite_metrics(self):
        for field in ("duration_min", "weight_lbs"):
            for value in ("nan", "inf", "-inf"):
                with self.subTest(field=field, value=value):
                    payload = {"log_date": "2026-12-08", "activity": "run", field: value}
                    with self.assertRaisesRegex(ValueError, field):
                        fit_analytics.FitEntry.from_payload(payload)

    def test_readonly_connection_preserves_literal_database_path(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "console#archive.sqlite"
            store = console_store.TileStore(path)
            store.set_focus({"enabled": True})
            self.assertTrue(store.get_focus()["enabled"])
            self.assertFalse(path.with_name("console").exists())

    def test_seed_upsert_filter_and_delete(self):
        with TemporaryDirectory() as tmp:
            store = console_store.TileStore(Path(tmp) / "console.sqlite")
            state = store.get_state()
            self.assertGreaterEqual(len(state["tiles"]), 10)
            self.assertEqual(state["pages"][0]["page_id"], "home")
            self.assertTrue(state["writable"])

            # Filter by category
            servers = store.list_tiles("server")
            self.assertTrue(any(t["tile_id"] == "droplet-server" for t in servers))

            # Upsert new custom device tile
            saved = store.upsert_tile({
                "title": "Home NAS",
                "subtitle": "192.168.1.50",
                "category": "device",
                "status": "live",
                "storage_label": "TrueNAS",
                "metric_label": "Free",
                "metric_value": "4.2 TB",
                "pinned": True,
            })
            self.assertEqual(saved["tile_id"], "home-nas")
            self.assertTrue(saved["pinned"])

            # Validation rejects unknown category
            with self.assertRaises(ValueError):
                store.upsert_tile({"title": "Bad", "category": "invalid_cat"})

            # Delete removes tile
            self.assertTrue(store.delete_tile("home-nas"))
            self.assertFalse(any(t["tile_id"] == "home-nas" for t in store.list_tiles()))

            # Deleting multiple default tiles must not resurrect earlier deletions
            self.assertTrue(store.delete_tile("eod-brief"))
            self.assertTrue(store.delete_tile("os-notes"))
            remaining_ids = {t["tile_id"] for t in store.list_tiles()}
            self.assertNotIn("eod-brief", remaining_ids)
            self.assertNotIn("os-notes", remaining_ids)

    def test_watchlist_crud_and_offline_sync(self):
        class _FakeResp:
            def __init__(self, body):
                self._body = body.encode("utf-8")
            def read(self):
                return self._body
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        def fake_opener(req, timeout=4.0):
            payload = {
                "chart": {
                    "result": [{
                        "meta": {
                            "regularMarketPrice": 245.50,
                            "chartPreviousClose": 240.00,
                            "regularMarketTime": 1796418001,
                            "marketState": "CLOSED",
                        }
                    }]
                }
            }
            return _FakeResp(json.dumps(payload))

        with TemporaryDirectory() as tmp:
            store = console_store.TileStore(Path(tmp) / "console.sqlite")
            sync = watchlist_service.WatchlistSync(
                store, provider=watchlist_service.YahooQuoteProvider(opener=fake_opener)
            )
            store.add_watchlist_symbol("tsla", "Tesla")
            state = sync.refresh(symbols=["TSLA"], force=True)
            tsla = next(w for w in state["watchlist"] if w["symbol"] == "TSLA")
            self.assertEqual(tsla["price_cents"], 24550)
            self.assertEqual(tsla["change_bps"], 229)
            self.assertTrue(store.remove_watchlist_symbol("TSLA"))
            self.assertFalse(any(w["symbol"] == "TSLA" for w in store.list_watchlist()))

    def test_external_providers_and_fit_logs(self):
        with TemporaryDirectory() as tmp:
            store = console_store.TileStore(Path(tmp) / "console.sqlite")
            hub = external_connectors.ConnectorHub(store)
            snap = hub.collect_live_snapshot()
            self.assertIn("server", snap)
            self.assertIn("macro", snap)
            self.assertIn(snap["macro"]["market_state"], ("OPEN", "CLOSED"))

            log_id = store.add_fit_log({
                "log_date": "2026-12-05",
                "activity": "Kettlebell",
                "duration_min": 40,
                "calories": 320,
                "weight_lbs": 175.5,
            })
            logs = store.list_fit_logs()
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0]["activity"], "Kettlebell")
            self.assertTrue(store.delete_fit_log(log_id))
            self.assertEqual(store.list_fit_logs(), [])

    def test_http_console_endpoints_and_hub_os_shell(self):
        with TemporaryDirectory() as tmp:
            paper_db = Path(tmp) / "paper.sqlite"
            with closing(paper.connect(paper_db)):
                pass
            server = HTTPServer(("127.0.0.1", 0), paper.make_handler(paper_db))
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with urlopen(f"http://127.0.0.1:{port}/hub", timeout=5) as resp:
                    html = resp.read().decode("utf-8")
                    self.assertIn("YM // Console", html)
                    self.assertIn("view-home", html)
                    self.assertIn("page-indicator", html)
                    self.assertIn("01 / Paper Trading Bot", html)

                with urlopen(f"http://127.0.0.1:{port}/console/state", timeout=5) as resp:
                    state = json.load(resp)
                    self.assertGreaterEqual(len(state["tiles"]), 10)

                req = Request(
                    f"http://127.0.0.1:{port}/console/tiles",
                    data=json.dumps({"title": "Lab Pi", "category": "device", "status": "live"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(req, timeout=5) as resp:
                    created = json.load(resp)
                    self.assertTrue(created["ok"])
                    self.assertEqual(created["tile"]["tile_id"], "lab-pi")

                del_req = Request(
                    f"http://127.0.0.1:{port}/console/tiles/delete",
                    data=json.dumps({"tile_id": "lab-pi"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(del_req, timeout=5) as resp:
                    deleted = json.load(resp)
                    self.assertTrue(deleted["ok"])

                bad_req = Request(
                    f"http://127.0.0.1:{port}/console/tiles",
                    data=json.dumps({"title": ""}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(bad_req, timeout=5)
                self.assertEqual(ctx.exception.code, 400)
                ctx.exception.close()

                # Fit Dashboard HTTP endpoints end-to-end
                today_iso = datetime.now(timezone.utc).date().isoformat()
                fit_create = Request(
                    f"http://127.0.0.1:{port}/console/fit",
                    data=json.dumps({
                        "log_date": today_iso,
                        "entry_kind": "both",
                        "category": "strength",
                        "activity": "Incline DB Press",
                        "duration_min": 50,
                        "calories": 380,
                        "sets": 4,
                        "reps": 8,
                        "load_lbs": 75,
                        "weight_lbs": 174.2,
                        "sleep_hours": 7.6,
                        "steps": 9200,
                        "notes": "2 RIR top set",
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(fit_create, timeout=5) as resp:
                    created_fit = json.load(resp)
                    self.assertTrue(created_fit["ok"])
                    fit_id = created_fit["id"]
                    self.assertEqual(created_fit["state"]["fit_summary"]["latest_weight_lbs"], 174.2)
                    self.assertEqual(created_fit["state"]["fit_summary"]["week_minutes"], 50)

                fit_update = Request(
                    f"http://127.0.0.1:{port}/console/fit/update",
                    data=json.dumps({
                        "id": fit_id,
                        "duration_min": 60,
                        "notes": "Added drop set",
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(fit_update, timeout=5) as resp:
                    updated_fit = json.load(resp)
                    self.assertTrue(updated_fit["ok"])
                    self.assertEqual(updated_fit["entry"]["duration_min"], 60)
                    self.assertEqual(updated_fit["state"]["fit_summary"]["week_minutes"], 60)

                fit_goals = Request(
                    f"http://127.0.0.1:{port}/console/fit/goals",
                    data=json.dumps({
                        "weekly_minutes_goal": 180,
                        "weekly_workouts_goal": 5,
                        "weekly_strength_goal": 3,
                        "daily_steps_goal": 10000,
                        "daily_calories_goal": 500,
                        "daily_sleep_goal": 8.0,
                        "target_bedtime": "23:45",
                        "target_weight_lbs": 170.0,
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(fit_goals, timeout=5) as resp:
                    saved_goals = json.load(resp)
                    self.assertTrue(saved_goals["ok"])
                    self.assertEqual(saved_goals["goals"]["weekly_minutes_goal"], 180)
                    self.assertEqual(saved_goals["goals"]["weekly_strength_goal"], 3)
                    self.assertEqual(saved_goals["goals"]["target_bedtime"], "23:45")
                    self.assertEqual(saved_goals["state"]["fit_goals"]["target_weight_lbs"], 170.0)

                csv_payload = (
                    "log_date,activity,category,duration_min,calories,weight_lbs,sleep_hours,steps\n"
                    "2026-12-05,5K Tempo Run,cardio,28,310,174.8,7.4,11200\n"
                )
                fit_import = Request(
                    f"http://127.0.0.1:{port}/console/fit/import",
                    data=json.dumps({"format": "csv", "content": csv_payload}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(fit_import, timeout=5) as resp:
                    imp_res = json.load(resp)
                    self.assertTrue(imp_res["ok"])
                    self.assertEqual(imp_res["imported"], 1)
                    self.assertEqual(imp_res["skipped"], 0)

                # Re-importing identical CSV skips duplicate row
                fit_import_dup = Request(
                    f"http://127.0.0.1:{port}/console/fit/import",
                    data=csv_payload.encode("utf-8"),
                    headers={"Content-Type": "text/csv"},
                    method="POST",
                )
                with urlopen(fit_import_dup, timeout=5) as resp:
                    dup_res = json.load(resp)
                    self.assertEqual(dup_res["imported"], 0)
                    self.assertEqual(dup_res["skipped"], 1)

                with urlopen(f"http://127.0.0.1:{port}/console/fit/summary", timeout=5) as resp:
                    fit_sum = json.load(resp)
                    self.assertTrue(fit_sum["ok"])
                    self.assertEqual(fit_sum["goals"]["weekly_minutes_goal"], 180)
                    self.assertEqual(fit_sum["summary"]["total_workouts"], 2)

                with urlopen(f"http://127.0.0.1:{port}/console/fit/export", timeout=5) as resp:
                    self.assertIn("text/csv", resp.headers.get("Content-Type", ""))
                    csv_out = resp.read().decode("utf-8")
                    self.assertIn("Incline DB Press", csv_out)
                    self.assertIn("5K Tempo Run", csv_out)

                with urlopen(f"http://127.0.0.1:{port}/console/fit/export?format=json", timeout=5) as resp:
                    json_out = json.load(resp)
                    self.assertEqual(len(json_out["fit_logs"]), 2)

                with urlopen(f"http://127.0.0.1:{port}/hub", timeout=5) as resp:
                    fit_html = resp.read().decode("utf-8")
                    self.assertIn("05 / Fit Dashboard", fit_html)
                    self.assertIn("t5-weight-svg", fit_html)
                    self.assertIn("t5-minutes-svg", fit_html)
                    self.assertIn("fit-goals-form", fit_html)
                    self.assertIn("fit-import-modal-backdrop", fit_html)
                    self.assertIn("FitDashboardController", fit_html)
                    self.assertIn("apple-mobile-web-app-capable", fit_html)
                    self.assertNotIn("PASTE WEIGHTS", fit_html)
                    self.assertNotIn("fit-weights-paste-form", fit_html)

                with urlopen(f"http://127.0.0.1:{port}/fit", timeout=5) as resp:
                    direct_fit_html = resp.read().decode("utf-8")
                    self.assertEqual(resp.status, 200)
                    self.assertIn('DEFAULT_PAGE = "fit-dash"', direct_fit_html)
                    self.assertIn("05 / Fit Dashboard", direct_fit_html)
                    for marker in (
                        "fit-date-presets", "fit-rec-metric-seg", "fit-cat-sort-seg",
                        "fit-act-sort-seg", "fit-act-search", "fit-export-view-btn",
                        "fit-oracle-hud", "fit-oracle-scope-seg", "oracle-cards",
                        "FitOracleHud", "FitClientAnalytics", "renderSortable", "bindInteractive",
                    ):
                        self.assertIn(marker, direct_fit_html)
                    self.assertNotIn("fit-sel-float", direct_fit_html)

                ask_req = Request(
                    f"http://127.0.0.1:{port}/console/fit/ask",
                    data=json.dumps({
                        "question": "Analyze progression on this lock",
                        "selected_ids": [fit_id],
                        "selection_text": "Incline DB Press 60 min",
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(ask_req, timeout=5) as resp:
                    ask_res = json.load(resp)
                    self.assertTrue(ask_res["ok"])
                    self.assertEqual(ask_res["stats"]["count"], 1)
                    self.assertTrue(bool(ask_res["headline"]))

                ask_all_req = Request(
                    f"http://127.0.0.1:{port}/console/fit/ask",
                    data=json.dumps({
                        "question": "Summarize all stored telemetry",
                        "selected_ids": [],
                        "filter_context": {"scope_mode": "all"},
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(ask_all_req, timeout=5) as resp:
                    ask_all = json.load(resp)
                    self.assertTrue(ask_all["ok"])
                    self.assertGreaterEqual(ask_all["stats"]["count"], 1)

                fit_del = Request(
                    f"http://127.0.0.1:{port}/console/fit/delete",
                    data=json.dumps({"id": fit_id}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(fit_del, timeout=5) as resp:
                    self.assertTrue(json.load(resp)["ok"])

                bad_fit = Request(
                    f"http://127.0.0.1:{port}/console/fit/update",
                    data=json.dumps({"id": 999999, "activity": "Missing"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(HTTPError) as fit_ctx:
                    urlopen(bad_fit, timeout=5)
                self.assertEqual(fit_ctx.exception.code, 400)
                fit_ctx.exception.close()
            finally:
                server.shutdown()
                server.server_close()

    def test_fit_legacy_schema_migration_is_idempotent(self):
        with TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "console.sqlite"
            # Build exact pre-upgrade console.sqlite schema with defaults_seeded=1 and legacy row
            with closing(sqlite3.connect(db_path)) as db, db:
                db.executescript("""
                    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                    CREATE TABLE pages (
                        page_id TEXT PRIMARY KEY, title TEXT NOT NULL, nav_label TEXT NOT NULL,
                        shortcut_key TEXT NOT NULL DEFAULT '', template_kind TEXT NOT NULL DEFAULT 'app_slot',
                        sort_order INTEGER NOT NULL DEFAULT 100, is_enabled INTEGER NOT NULL DEFAULT 1
                    );
                    CREATE TABLE tiles (
                        tile_id TEXT PRIMARY KEY, title TEXT NOT NULL, subtitle TEXT NOT NULL DEFAULT '',
                        category TEXT NOT NULL DEFAULT 'app', kind TEXT NOT NULL DEFAULT 'internal_page',
                        target_page TEXT NOT NULL DEFAULT '', storage_label TEXT NOT NULL DEFAULT 'Local',
                        schedule_label TEXT NOT NULL DEFAULT 'On Demand', status TEXT NOT NULL DEFAULT 'standby',
                        metric_label TEXT NOT NULL DEFAULT '', metric_value TEXT NOT NULL DEFAULT '',
                        detail_text TEXT NOT NULL DEFAULT '', pinned INTEGER NOT NULL DEFAULT 0,
                        sort_order INTEGER NOT NULL DEFAULT 100, config_json TEXT NOT NULL DEFAULT '{}',
                        updated_utc TEXT NOT NULL
                    );
                    CREATE TABLE watchlist (
                        symbol TEXT PRIMARY KEY, label TEXT NOT NULL DEFAULT '',
                        sort_order INTEGER NOT NULL DEFAULT 100, added_utc TEXT NOT NULL
                    );
                    CREATE TABLE watchlist_quotes (
                        symbol TEXT PRIMARY KEY, price_cents INTEGER NOT NULL DEFAULT 0,
                        prev_close_cents INTEGER NOT NULL DEFAULT 0, change_bps INTEGER NOT NULL DEFAULT 0,
                        market_state TEXT NOT NULL DEFAULT 'UNKNOWN', as_of_utc TEXT NOT NULL DEFAULT '',
                        fetched_utc TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT 'yahoo',
                        error TEXT NOT NULL DEFAULT ''
                    );
                    CREATE TABLE external_cache (
                        source_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL DEFAULT '{}',
                        fetched_utc TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT ''
                    );
                    CREATE TABLE fit_logs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT, log_date TEXT NOT NULL,
                        activity TEXT NOT NULL, duration_min INTEGER NOT NULL DEFAULT 0,
                        calories INTEGER NOT NULL DEFAULT 0, weight_lbs REAL,
                        notes TEXT NOT NULL DEFAULT '', created_utc TEXT NOT NULL
                    );
                    INSERT INTO meta VALUES ('defaults_seeded', '1');
                    INSERT INTO fit_logs (log_date, activity, duration_min, calories, weight_lbs, notes, created_utc)
                    VALUES ('2026-12-01', 'Legacy Run', 35, 310, 176.4, 'Pre-migration row', '2026-12-01T12:00:00+00:00');
                """)

            store = console_store.TileStore(db_path)
            # get_state triggers automatic idempotent migration on legacy schema
            state = store.get_state()
            self.assertEqual(len(state["fit_logs"]), 1)
            self.assertEqual(state["fit_logs"][0]["activity"], "Legacy Run")
            self.assertEqual(state["fit_logs"][0]["weight_lbs"], 176.4)
            self.assertEqual(state["fit_goals"]["weekly_minutes_goal"], 150)
            self.assertEqual(state["fit_goals"]["weekly_strength_goal"], 3)
            self.assertEqual(state["fit_goals"]["target_bedtime"], "00:00")

            # Second initialize() call stays idempotent and keeps legacy data
            store.initialize()
            self.assertEqual(len(store.list_fit_logs()), 1)

    def test_fit_analytics_streaks_goals_and_imports(self):
        with TemporaryDirectory() as tmp:
            store = console_store.TileStore(Path(tmp) / "console.sqlite")
            store.save_fit_goals({
                "weekly_minutes_goal": 120,
                "weekly_workouts_goal": 3,
                "daily_steps_goal": 8000,
                "daily_calories_goal": 350,
                "daily_sleep_goal": 7.5,
                "target_weight_lbs": 170.0,
            })

            # Seed multi-week workouts + metric-only check-in (plus an entry >30d ago)
            store.add_fit_log({
                "log_date": "2026-10-28",
                "activity": "October Lift",
                "category": "strength",
                "duration_min": 45,
                "calories": 320,
            })
            store.add_fit_log({
                "log_date": "2026-11-10",
                "activity": "Base Run",
                "category": "cardio",
                "duration_min": 40,
                "calories": 350,
                "distance_mi": 4.0,
                "weight_lbs": 178.0,
            })
            store.add_fit_log({
                "log_date": "2026-11-29",
                "activity": "Kettlebell",
                "duration_min": 30,
                "calories": 280,
                "sets": 5,
                "reps": 10,
                "load_lbs": 53,
                "weight_lbs": 176.0,
            })
            store.add_fit_log({
                "log_date": "2026-12-04",
                "activity": "Upper Push",
                "duration_min": 45,
                "calories": 310,
                "weight_lbs": 175.0,
                "sleep_hours": 7.0,
                "steps": 8400,
            })
            store.add_fit_log({
                "log_date": "2026-12-05",
                "activity": "Zone-2 Walk",
                "duration_min": 35,
                "calories": 190,
                "distance_mi": 2.2,
                "sleep_hours": 8.0,
                "steps": 9600,
            })
            store.add_fit_log({
                "log_date": "2026-12-06",
                "entry_kind": "metric",
                "weight_lbs": 174.4,
                "body_fat_pct": 14.8,
                "sleep_hours": 7.5,
                "steps": 9000,
            })
            # Pure metric row must NOT break or extend workout streak when checking Dec 6:
            # Dec 4 + Dec 5 = 2d active streak (Dec 6 has no workout yet so streak counts from yesterday!)
            summary_before = store.get_fit_summary(as_of_date=date(2026, 12, 6))
            self.assertEqual(summary_before["current_streak_days"], 2)
            self.assertEqual(summary_before["week_workouts"], 2)
            self.assertEqual(summary_before["week_minutes"], 80)
            self.assertEqual(summary_before["latest_weight_lbs"], 174.4)
            self.assertEqual(summary_before["weight_delta_7d"], -1.6)
            self.assertEqual(summary_before["weight_delta_30d"], -3.6)
            self.assertEqual(summary_before["weight_to_goal_lbs"], 4.4)
            self.assertEqual(summary_before["avg_sleep_7d"], 7.5)
            self.assertEqual(summary_before["avg_steps_7d"], 9000)
            self.assertEqual(len(summary_before["weekly_minutes_series"]), 8)

            # Log workout on Dec 6 -> streak advances to 3 and weekly goal (120m) is exceeded
            wk_id = store.add_fit_log({
                "log_date": "2026-12-06",
                "activity": "Lower / Hinge",
                "duration_min": 50,
                "calories": 400,
            })
            summary_after = store.get_fit_summary(as_of_date=date(2026, 12, 6))
            self.assertEqual(summary_after["current_streak_days"], 3)
            self.assertEqual(summary_after["longest_streak_days"], 3)
            self.assertEqual(summary_after["week_minutes"], 130)
            self.assertGreater(summary_after["week_goal_pct"], 100.0)
            self.assertEqual(summary_after["d30_workouts"], 5)
            self.assertEqual(summary_after["total_workouts"], 6)

            # Update entry & verify validation
            updated = store.update_fit_log(wk_id, {"duration_min": 40, "notes": "Updated"})
            self.assertEqual(updated["duration_min"], 40)
            self.assertEqual(updated["notes"], "Updated")
            with self.assertRaises(ValueError):
                store.add_fit_log({"activity": "", "entry_kind": "workout"})
            with self.assertRaises(ValueError):
                store.save_fit_goals({"weekly_minutes_goal": 0})

            # Health Auto Export JSON + Apple Health XML + CSV round-trip
            hae_json = json.dumps({
                "data": {
                    "workouts": [{
                        "name": "HKWorkoutActivityTypeRunning",
                        "start": "2026-12-03T07:15:00Z",
                        "duration": 1800,
                        "activeEnergyBurned": {"qty": 320},
                        "distance": {"qty": 3.1},
                    }],
                    "metrics": [{
                        "name": "step_count",
                        "data": [{"date": "2026-12-03", "qty": 10500}],
                    }],
                }
            })
            res_json = store.import_fit_entries(fmt="json", content=hae_json)
            self.assertEqual(res_json["imported"], 2)

            ah_xml = (
                '<HealthData>'
                '<Workout workoutActivityType="HKWorkoutActivityTypeCycling" duration="45" '
                'durationUnit="min" totalEnergyBurned="410" totalDistance="16.0934" totalDistanceUnit="km" '
                'startDate="2026-12-02 08:00:00 -0500" />'
                '<Record type="HKQuantityTypeIdentifierBodyMass" unit="kg" value="80.0" '
                'startDate="2026-12-02 07:00:00 -0500" />'
                '</HealthData>'
            )
            res_xml = store.import_fit_entries(fmt="apple_health", content=ah_xml)
            self.assertEqual(res_xml["imported"], 2)

            # Reject XML DTD / entity expansion attempts
            with self.assertRaises(ValueError):
                fit_analytics.FitImporter.parse(
                    fmt="apple_health",
                    content='<!DOCTYPE foo [<!ENTITY xxe "bad">]><HealthData/>',
                )

            exported_csv = store.export_fit_csv()
            reparsed = fit_analytics.FitImporter.parse(fmt="csv", content=exported_csv)
            self.assertEqual(len(reparsed), len(store.list_fit_logs(limit=100)))

    def test_whoop_csv_zip_import_and_recovery_analytics(self):
        workouts_csv = (
            "Cycle start time,Cycle end time,Cycle timezone,Workout start time,Workout end time,"
            "Duration (min),Activity name,Activity Strain,Energy burned (cal),Max HR (bpm),Average HR (bpm),"
            "HR Zone 1 %,HR Zone 2 %,HR Zone 3 %,HR Zone 4 %,HR Zone 5 %,GPS enabled\n"
            "2026-12-06 00:25:15,,UTC-08:00,2026-12-06 11:52:00,2026-12-06 13:03:59,71,Soccer,14.2,640,178,149,10,20,30,30,10,true\n"
            "2026-12-05 01:00:00,2026-12-06 00:25:15,UTC-08:00,2026-12-05 16:00:00,2026-12-05 16:50:00,50,Weightlifting,9.4,310,145,112,45,35,15,5,0,false\n"
        )
        cycles_csv = (
            "Cycle start time,Cycle end time,Cycle timezone,Recovery score %,Resting heart rate (bpm),"
            "Heart rate variability (ms),Skin temp (celsius),Blood oxygen %,Day Strain,Energy burned (cal),"
            "Max HR (bpm),Average HR (bpm),Sleep onset,Wake onset,Sleep performance %,Respiratory rate (rpm),"
            "Asleep duration (min),In bed duration (min),Light sleep duration (min),Deep (SWS) duration (min),"
            "REM duration (min),Awake duration (min),Sleep need (min),Sleep debt (min),Sleep efficiency %,Sleep consistency %\n"
            "2026-12-06 00:25:15,,UTC-08:00,73,56,85,33.6,97,15.8,2480,178,72,2026-12-06 00:25:15,2026-12-06 09:40:16,75,15.1,440,510,210,110,120,70,500,60,86,80\n"
            "2026-12-05 01:00:00,2026-12-06 00:25:15,UTC-08:00,61,58,72,33.5,98,11.2,2210,145,68,2026-12-05 01:00:00,2026-12-05 08:20:00,82,15.0,420,440,200,100,120,20,490,40,95,84\n"
        )
        sleeps_csv = (
            "Cycle start time,Cycle end time,Cycle timezone,Sleep onset,Wake onset,Sleep performance %,"
            "Respiratory rate (rpm),Asleep duration (min),In bed duration (min),Light sleep duration (min),"
            "Deep (SWS) duration (min),REM duration (min),Awake duration (min),Sleep need (min),"
            "Sleep debt (min),Sleep efficiency %,Sleep consistency %,Nap\n"
            "2026-12-06 00:25:15,,UTC-08:00,2026-12-06 00:25:15,2026-12-06 09:40:16,75,15.1,440,510,210,110,120,70,500,60,86,80,false\n"
            "2026-12-05 01:00:00,2026-12-06 00:25:15,UTC-08:00,2026-12-05 14:00:00,2026-12-05 14:30:00,,14.8,30,30,30,0,0,0,,,,100,true\n"
        )
        journal_csv = (
            "Cycle start time,Cycle end time,Cycle timezone,Question text,Answered yes,Notes\n"
            "2026-12-06 00:25:15,,UTC-08:00,Hydrated sufficiently?,true,\n"
        )

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("workouts.csv", workouts_csv)
            zf.writestr("physiological_cycles.csv", cycles_csv)
            zf.writestr("sleeps.csv", sleeps_csv)
            zf.writestr("journal_entries.csv", journal_csv)
        zip_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        with TemporaryDirectory() as tmp:
            store = console_store.TileStore(Path(tmp) / "console.sqlite")
            res = store.import_fit_entries(fmt="whoop_zip", content=zip_b64)
            # 2 workouts + 2 cycles + 1 nap (main sleep in sleeps.csv is NOT double-counted)
            self.assertEqual(res["imported"], 5)
            self.assertEqual(res["skipped"], 0)

            # Re-importing same ZIP skips all 5 cleanly
            res_dup = store.import_fit_entries(fmt="whoop_zip", content=zip_b64)
            self.assertEqual(res_dup["imported"], 0)
            self.assertEqual(res_dup["skipped"], 5)

            # Standalone WHOOP workouts CSV auto-detection also works
            parsed_wk = fit_analytics.FitImporter.parse(fmt="auto", content=workouts_csv)
            self.assertEqual(len(parsed_wk), 2)
            self.assertEqual(parsed_wk[0].category, "sport")
            self.assertEqual(parsed_wk[1].category, "strength")

            summary = store.get_fit_summary(as_of_date=date(2026, 12, 6))
            self.assertEqual(summary["total_workouts"], 2)
            self.assertEqual(summary["week_calories"], 950)
            self.assertEqual(summary["latest_recovery_pct"], 73)
            self.assertEqual(summary["latest_hrv_ms"], 85.0)
            self.assertEqual(summary["latest_rhr_bpm"], 56)
            self.assertEqual(summary["latest_day_strain"], 15.8)
            self.assertEqual(summary["avg_sleep_7d"], 7.42)
            self.assertEqual(len(summary["recovery_series"]), 2)
            self.assertEqual(summary["category_breakdown"][0]["sessions"], 1)
            self.assertEqual(summary["activity_breakdown"][0]["activity"], "Soccer")
            self.assertEqual(summary["activity_breakdown"][0]["sessions"], 1)
            self.assertEqual(summary["activity_breakdown"][0]["minutes"], 71)
            self.assertEqual(summary["week_strength_workouts"], 1)
            self.assertEqual(summary["avg_bedtime_7d"], "00:42")
            self.assertEqual(summary["avg_wake_7d"], "09:00")
            self.assertEqual(summary["avg_sleep_consistency_7d"], 82)
            self.assertEqual(summary["bedtime_drift_min"], 42)
            self.assertGreater(summary["baseline_90d"]["minutes_per_week"], 0)

            # Midnight-wrapping bedtime average & generic WHOOP 'Activity' exclusion
            store.add_fit_log({
                "log_date": "2026-12-03",
                "entry_kind": "metric",
                "category": "metrics",
                "activity": "WHOOP Daily Cycle",
                "sleep_hours": 8.0,
                "sleep_onset": "2026-12-02 23:30:00",
                "wake_onset": "2026-12-03 07:30:00",
                "sleep_consistency_pct": 90,
            })
            store.add_fit_log({
                "log_date": "2026-12-04",
                "entry_kind": "workout",
                "activity": "Activity",
                "duration_min": 40,
            })
            sum_mix = store.get_fit_summary(as_of_date=date(2026, 12, 6))
            self.assertEqual(sum_mix["avg_bedtime_7d"], "00:18")
            other_cat = next(c for c in sum_mix["category_breakdown"] if c["category"] == "other")
            self.assertEqual(other_cat["minutes"], 40)
            self.assertEqual(sum_mix["unlabeled_other"]["sessions"], 1)
            self.assertEqual(sum_mix["unlabeled_other"]["minutes"], 40)
            self.assertFalse(any(a["activity"] == "Activity" for a in sum_mix["activity_breakdown"]))

            # Un-sliced weight_series (> 30 points) with proportional gap_days tracking
            for day_num in range(1, 32):
                store.add_fit_log({
                    "log_date": f"2026-03-{day_num:02d}",
                    "entry_kind": "metric",
                    "activity": "Weight Check-In",
                    "weight_lbs": round(155.0 - day_num * 0.1, 1),
                })
            store.add_fit_log({
                "log_date": "2026-09-09",
                "entry_kind": "metric",
                "activity": "Weight Check-In",
                "weight_lbs": 142.5,
            })
            wt_sum = store.get_fit_summary(as_of_date=date(2026, 12, 6))
            self.assertEqual(len(wt_sum["weight_series"]), 32)
            self.assertEqual(wt_sum["latest_weight_lbs"], 142.5)
            self.assertGreater(wt_sum["weight_series"][-1]["gap_days"], 150)
            self.assertEqual(sum_mix["recovery_series"][0]["sleep_onset"], "01:00")
            self.assertIn("notes", wt_sum["weight_series"][-1])

    def test_fit_oracle_local_and_mocked_gemini(self):
        rows = [
            {
                "id": i,
                "log_date": f"2026-11-{10 + i:02d}",
                "entry_kind": "workout",
                "category": "strength",
                "activity": "Bench Press",
                "duration_min": 40 + i,
                "load_lbs": 175.0 + i * 2.5,
                "sets": 4,
                "reps": 8,
            }
            for i in range(1, 13)
        ]
        # Paired cycle metrics from the same dates should cross-correlate automatically
        paired_cycles = [
            {
                "id": 99,
                "log_date": "2026-11-22",
                "entry_kind": "metric",
                "category": "metrics",
                "activity": "WHOOP Daily Cycle",
                "recovery_pct": 81,
                "hrv_ms": 92.0,
                "rhr_bpm": 54,
                "sleep_hours": 8.1,
            }
        ]
        # Deterministic offline path when GEMINI_API_KEY is unset
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            offline = fit_oracle.FitOracle.analyze(
                question="Analyze my last 12 benching sessions",
                selected_rows=rows,
                all_rows=rows + paired_cycles,
                goals={"weekly_strength_goal": 3, "weekly_minutes_goal": 270, "target_bedtime": "00:00"},
            )
            self.assertEqual(offline["backend"], "local_telemetry")
            self.assertEqual(offline["stats"]["count"], 12)
            self.assertEqual(offline["stats"]["max_load_lbs"], 205.0)
            self.assertEqual(offline["stats"]["avg_recovery"], 81)
            self.assertEqual(len(offline["cards"]), 4)
            self.assertGreaterEqual(len(offline["bullets"]), 3)

        # Gemini Flash-Lite REST path with mocked HTTP response
        fake_gemini = {
            "candidates": [{
                "content": {
                    "parts": [{
                        "text": json.dumps({
                            "headline": "Bench top load progressed from 177.5 to 205.0 lbs over 12 sessions.",
                            "bullets": ["Peak load hit 205.0 lbs on 2026-11-22", "Duration rose +15% in second half"],
                            "directive": "Hold 205 lbs for 4x8 clean reps next upper day.",
                            "note": "12 bench rows analyzed",
                        })
                    }]
                }
            }],
            "usageMetadata": {"promptTokenCount": 420, "candidatesTokenCount": 68},
        }
        fake_resp = mock.MagicMock()
        fake_resp.read.return_value = json.dumps(fake_gemini).encode("utf-8")
        fake_ctx = mock.MagicMock()
        fake_ctx.__enter__.return_value = fake_resp
        fake_ctx.__exit__.return_value = False
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
             mock.patch("fit_oracle.urlopen", return_value=fake_ctx) as mock_open:
            live = fit_oracle.FitOracle.analyze(
                question="How is my bench progressing?",
                selected_rows=rows,
            )
            self.assertEqual(live["backend"], "gemini")
            self.assertEqual(live["model"], "gemini-3.5-flash-lite")
            self.assertIn("205.0", live["headline"])
            self.assertGreater(live["cost_microcents"], 0)
            req_obj = mock_open.call_args[0][0]
            self.assertIn("gemini-3.5-flash-lite:generateContent", req_obj.full_url)

    def test_fit_oracle_full_history_dose_response(self):
        from datetime import timedelta

        start_d = date(2026, 8, 1)
        rows = []
        rid = 1
        # Build 70 continuous days (160+ total rows > old 120 cap) with rest/heavy + sleep variation
        for d_idx in range(70):
            cur = start_d + timedelta(days=d_idx)
            prev_heavy = (d_idx - 1) % 3 == 1
            prev_mod = (d_idx - 1) % 3 == 2
            good_sleep = d_idx % 2 == 0
            rec = 54 if prev_heavy else (64 if prev_mod else 76)
            hrv = 86.0 if prev_heavy else (96.0 if prev_mod else 108.0)
            rhr = 55 if prev_heavy else (52 if prev_mod else 49)
            rows.append({
                "id": rid,
                "log_date": cur.isoformat(),
                "entry_kind": "metric",
                "category": "metrics",
                "activity": "WHOOP Daily Cycle",
                "recovery_pct": rec + (4 if good_sleep else -4),
                "hrv_ms": hrv + (6.0 if good_sleep else -6.0),
                "rhr_bpm": rhr,
                "sleep_hours": 8.0 if good_sleep else 5.8,
            })
            rid += 1
            if d_idx % 3 == 1:
                rows.append({
                    "id": rid,
                    "log_date": cur.isoformat(),
                    "entry_kind": "workout",
                    "category": "strength",
                    "activity": "Bench Press",
                    "duration_min": 75,
                    "strain": 13.5,
                })
                rid += 1
            elif d_idx % 3 == 2:
                rows.append({
                    "id": rid,
                    "log_date": cur.isoformat(),
                    "entry_kind": "workout",
                    "category": "other",
                    "activity": "Activity",
                    "duration_min": 35,
                    "strain": 7.2,
                })
                rid += 1
            if d_idx % 2 == 0:
                # Extra cardio/stretch log so total row count clearly exceeds old 120 ceiling
                rows.append({
                    "id": rid,
                    "log_date": cur.isoformat(),
                    "entry_kind": "workout",
                    "category": "cardio",
                    "activity": "Walking",
                    "duration_min": 20,
                    "strain": 4.1,
                })
                rid += 1

        self.assertGreater(len(rows), 140)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            res = fit_oracle.FitOracle.analyze(
                question="based on all of this info, does more excercise lead to better physiological stats and likely better physical quality of life?",
                selected_rows=rows,
                all_rows=rows,
                goals={"daily_sleep_goal": 7.75, "target_bedtime": "00:00"},
            )
        self.assertEqual(res["stats"]["count"], len(rows))
        self.assertFalse(any(a["activity"] == "Activity" for a in res["stats"]["top_activities"]))
        dr = res["stats"]["dose_response"]
        self.assertGreaterEqual(dr["acute_next_day"]["rest_0m"]["days"], 10)
        self.assertGreaterEqual(dr["acute_next_day"]["high_60p"]["days"], 10)
        self.assertGreater(dr["sleep_tiers"]["sleep_75p"]["rec_pct"], dr["sleep_tiers"]["sleep_lt65"]["rec_pct"])
        self.assertEqual(len(res["cards"]), 4)
        self.assertEqual(res["cards"][0]["label"], "After Rest Days")
        self.assertIn("1h+ workouts", res["headline"])
        self.assertTrue(any(b.startswith("Next-morning fatigue is normal:") for b in res["bullets"]))
        self.assertTrue(any(b.startswith("Sleep makes the biggest difference:") for b in res["bullets"]))

        # Ensure Gemini prompt compresses compact rows to MAX_LLM_ROWS while keeping full stats
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
             mock.patch("fit_oracle.FitOracle._call_gemini", return_value={
                 "backend": "gemini", "model": "gemini-3.5-flash-lite", "cards": [],
                 "headline": "Ok", "bullets": [], "directive": "Ok", "note": "Ok",
                 "input_tokens": 10, "output_tokens": 5, "cost_microcents": 5,
             }) as mock_gemini:
            fit_oracle.FitOracle.analyze(question="check sample cap", selected_rows=rows, all_rows=rows)
            prompt_sent = mock_gemini.call_args[0][1]
            payload_json = json.loads(prompt_sent.split("DATA JSON:\n", 1)[1])
            self.assertEqual(len(payload_json["selected_rows"]), fit_oracle.FitOracle.MAX_LLM_ROWS)
            self.assertEqual(payload_json["verified_selection_stats"]["count"], len(rows))

    def test_console_oracle_all_scopes_quick_parse_and_briefing_http(self):
        with TemporaryDirectory() as tmp:
            paper_db = Path(tmp) / "paper.sqlite"
            with closing(paper.connect(paper_db)):
                pass
            store = console_store.TileStore(Path(tmp) / "console.sqlite")
            store.add_fit_log({
                "log_date": "2026-12-06",
                "entry_kind": "both",
                "category": "strength",
                "activity": "Upper Body",
                "duration_min": 45,
                "weight_lbs": 153.2,
                "recovery_pct": 74,
                "sleep_hours": 7.8,
            })

            # 1. Offline ConsoleOracle across all 6 scopes
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("GEMINI_API_KEY", None)
                state = store.get_state()
                sample_rep = {
                    "status": "OK",
                    "alerts": [],
                    "paper": {"forward_iex": {"data_day": "2026-12-04", "equity": [{"portfolio": "strategy", "equity_cents": 98999, "settled_cents": 26183}, {"portfolio": "cash", "equity_cents": 100000}], "recent_fills": [], "fills_count": 1}},
                    "lab": {"trials": 9, "passed": 0, "top_trials": [{"trial": "t1", "campaign_id": "c1", "net_pnl_cents": -100, "excess_vs_bh_cents": -50, "max_drawdown_bps": 200, "passed_gate": False}]},
                    "research": {"sec_edgar": {"filings_count": 12, "tracked_checked": 5, "errors": 0, "recent_filings": []}, "item_counts": {"Alpaca news": 10}, "recent_news": []},
                    "ai_signals": {"count": 2, "recent": []},
                }
                for scope in ("home", "trading", "lab", "research", "ops", "fit-dash"):
                    res = console_oracle.ConsoleOracle.analyze(scope=scope, question="summary", report=sample_rep, console_state=state)
                    self.assertTrue(res["ok"])
                    self.assertEqual(res["backend"], "local_telemetry")
                    self.assertEqual(len(res["cards"]), 4)
                    self.assertTrue(res["headline"])

                # 2. Offline QuickLogParser messy text
                parsed = console_oracle.QuickLogParser.parse(text="45 min upper body, bench 185x5, weighed 153.4")
                self.assertTrue(parsed["ok"])
                self.assertEqual(parsed["entry"]["entry_kind"], "both")
                self.assertEqual(parsed["entry"]["category"], "strength")
                self.assertEqual(parsed["entry"]["duration_min"], 45)
                self.assertEqual(parsed["entry"]["load_lbs"], 185.0)
                self.assertEqual(parsed["entry"]["reps"], 5)
                self.assertEqual(parsed["entry"]["weight_lbs"], 153.4)

            # 3. Mocked Gemini QuickLogParser photo extraction
            with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
                 mock.patch("console_oracle.GeminiRestClient.generate_json", return_value=(
                     {"log_date": "2026-12-06", "entry_kind": "metric", "category": "metrics", "activity": "Weight Check-In", "weight_lbs": 152.9, "notes": "Scale photo"},
                     "gemini-3.5-flash-lite", 120, 40, 9,
                 )):
                photo_res = console_oracle.QuickLogParser.parse(image_b64="ZmFrZQ==", image_mime="image/jpeg")
                self.assertEqual(photo_res["backend"], "gemini")
                self.assertEqual(photo_res["entry"]["weight_lbs"], 152.9)

            # 4. Live HTTP endpoints: /hub, /console/briefing, /console/ask, /console/fit/parse
            server = HTTPServer(("127.0.0.1", 0), paper.make_handler(paper_db))
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with urlopen(f"http://127.0.0.1:{port}/hub", timeout=5) as resp:
                    hub_html = resp.read().decode("utf-8")
                    for marker in ("co-hud-home", "co-hud-trading", "co-hud-lab", "co-hud-research", "co-hud-ops", "fit-parse-modal-backdrop"):
                        self.assertIn(marker, hub_html)

                with urlopen(f"http://127.0.0.1:{port}/console/briefing", timeout=5) as resp:
                    brief = json.load(resp)
                    self.assertTrue(brief["ok"])
                    self.assertGreaterEqual(len(brief["briefing"]["bullets"]), 1)

                ask_req = Request(
                    f"http://127.0.0.1:{port}/console/ask",
                    data=json.dumps({"scope": "trading", "question": "how is the bot doing?"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(ask_req, timeout=5) as resp:
                    ask_data = json.load(resp)
                    self.assertTrue(ask_data["ok"])
                    self.assertEqual(ask_data["scope"], "trading")

                parse_req = Request(
                    f"http://127.0.0.1:{port}/console/fit/parse",
                    data=json.dumps({"text": "ran 3.2 miles in 28 min"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(parse_req, timeout=5) as resp:
                    parse_data = json.load(resp)
                    self.assertTrue(parse_data["ok"])
                    self.assertEqual(parse_data["entry"]["category"], "cardio")
                    self.assertEqual(parse_data["entry"]["distance_mi"], 3.2)
            finally:
                server.shutdown()
                server.server_close()

    def test_morning_briefing_refresh_if_stale_and_shared_gemini_client(self):
        import gemini_client
        self.assertEqual(gemini_client.GeminiRestClient.compute_microcents(1000, 1000), 1750)
        with TemporaryDirectory() as tmp:
            store = console_store.TileStore(Path(tmp) / "console.sqlite")
            svc = console_oracle.MorningBriefingService(store, ttl_seconds=3600)
            calls = []
            def _rep():
                calls.append("rep")
                return {"status": "OK", "paper": {}, "lab": {}, "research": {}, "alerts": []}
            def _st():
                calls.append("st")
                return store.get_state()

            first = svc.refresh_if_stale(_rep, _st)
            self.assertTrue(first.get("bullets"))
            self.assertEqual(len(calls), 2)

            second = svc.refresh_if_stale(_rep, _st)
            self.assertEqual(second["headline"], first["headline"])
            self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
