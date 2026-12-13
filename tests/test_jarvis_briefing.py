"""Local-only triage and authenticated dashboard contract tests."""

from datetime import datetime, timedelta, timezone
from http.server import HTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from test_helpers import ensure_repo_on_path

ensure_repo_on_path()
import console_oracle
import console_store
import hub_ui
import hypothesis_lab
import ops_report
import jarvis_briefing as j
import trading_paper

NOW = datetime(2026, 12, 12, 18, tzinfo=timezone.utc)


def calls(n):
    return [j.AttentionItem("Fleet Ops", "needs_call", i, f"Device {i} stopped.",
                            "device_agent", "Your call: Inspect it?", f"device_{i}") for i in range(1, n + 1)]


class _FakeHttpResponse:
    def __init__(self, body):
        raw = json.dumps(body) if isinstance(body, dict) else str(body)
        self._raw = raw.encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class JarvisTests(unittest.TestCase):
    def test_empty_and_clean(self):
        result = j.generate_jarvis_briefing(j.apply_jarvis_triage([]), False)
        self.assertTrue(result["text"].startswith("0 things need you today."))
        self.assertIn("no confirmed updates", result["footer"])
        items = j.collect_attention_items({"status": "OK", "paper": {"forward_iex": {"data_day": "today"}}},
                                          {"devices": [{"online": True}]})
        self.assertEqual(j.apply_jarvis_triage(items)["handled_summary"], ["Paper checks clear", "Fleet online"])

    def test_cap_and_demotion(self):
        items = calls(9)
        self.assertEqual(j.apply_jarvis_triage(items)["headline_count"], 4)
        payload = j.apply_jarvis_triage(items, 20)
        self.assertEqual([i["priority"] for i in payload["needs_call"]], [9, 8, 7, 6, 5])
        self.assertEqual(len(payload["watch"]), 4)
        self.assertTrue(all(i["urgency"] == "watch" and i["decision"] is None for i in payload["watch"]))
        self.assertEqual(items[0].urgency, "needs_call")
        self.assertEqual(json.loads(json.dumps(payload)), payload)
        for priority in (0, 101, True):
            with self.assertRaises(ValueError):
                j.AttentionItem("Fleet Ops", "handled", priority, "OK", "test")
        with self.assertRaises(ValueError):
            j.AttentionItem("Fleet Ops", "needs_call", 2, "Offline.", "test")

    def test_freshness_validation_and_privacy(self):
        stamp = NOW.isoformat()
        state = {"devices": [{"status": "offline"}],
                 "fit_summary": {"latest_recovery_date": "2026-12-12", "latest_recovery_pct": 0},
                 "inbox": {"items": [{"body": "private"}]}}
        report = {"alerts": [{"code": "unconfirmed_intent", "message": "private"}],
                  "cohort": {"missed_deadlines": [1]},
                  "lab": {"top_trials": [{"passed_gate": True}], "promotion_candidates": [{"trial": "abc123"}]},
                  "research": {"sec_edgar": {"recent_filings": [{"form": "8-K", "acceptance_utc": stamp}]}},
                  "ai_signals": {"recent": [{"direction": "bearish", "confidence": 90, "available_utc": stamp}]}}
        jobs = {"backup": {"timestamp_utc": stamp, "ok": False}, "offload": {"status": "stalled"}}
        items = j.collect_attention_items(report, state, now=NOW, jobs=jobs)
        self.assertEqual({i.source for i in items if i.urgency == "needs_call"},
                         {"trading_paper", "paper_cohort", "hypothesis_lab", "sec_edgar", "ai_signals",
                          "device_agent", "fit_analytics", "inbox", "ops_watchdog_backup",
                          "lab_offload_runner"})
        self.assertNotIn("private", json.dumps(j.apply_jarvis_triage(items)))
        report["lab"].pop("promotion_candidates")
        state["inbox"]["items"] = []
        old = j.collect_attention_items(report, state, now=NOW + timedelta(days=2), jobs=jobs)
        self.assertEqual({i.source for i in old if i.urgency == "needs_call"},
                         {"trading_paper", "paper_cohort", "device_agent", "lab_offload_runner"})

    def test_fleet_dedup_and_recovery_trend(self):
        state = {"fleet": [{"device_id": "x", "status": "STALE"}],
                 "devices": [{"device_id": "x", "online": False}],
                 "fit_summary": {"latest_recovery_date": "2026-12-12", "latest_recovery_pct": 48,
                                 "recovery_series": [{"date": f"2026-12-{d}", "recovery_pct": 80}
                                                     for d in ("09", "10", "11")]}}
        items = j.collect_attention_items({}, state, now=NOW)
        self.assertEqual(len(items), 2)
        self.assertIn("One device", next(i.summary for i in items if i.who == "Fleet Ops"))
        self.assertTrue(any(i.source == "fit_oracle" and "Maintain" in i.decision for i in items))

    def test_only_scored_holdout_within_drawdown_limit_is_a_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lab.sqlite"
            hypothesis_lab.create_campaign(path, campaign_id="a", max_trials=1, start_day="2026-01-02",
                                           end_day="2026-01-05", max_drawdown_bps=100)
            rule = dict(kind="momentum", symbols=["SPY"], lookback=2,
                        hypothesis="Positive trend", falsifier="Trails cash")
            key, _ = hypothesis_lab.register_trial(path, campaign_id="a", rule=rule, data_sha256="dev")
            with hypothesis_lab.cohort.connect(path) as db, db:
                db.execute("UPDATE trials SET status='completed',passed_gate=1")
            hypothesis_lab.seal_holdout(path, campaign_id="a", trial_key=key, tape_sha256="hold")
            self.assertFalse(ops_report._inspect_lab(path)["promotion_candidates"])
            for dd in (101, 100):
                with hypothesis_lab.cohort.connect(path) as db, db:
                    db.execute("""UPDATE holdout_receipts SET status='scored', holdout_pnl_cents=20,
                                  holdout_bh_pnl_cents=10, holdout_metrics_json=?""",
                               (json.dumps({"max_drawdown_bps": dd}),))
                candidates = ops_report._inspect_lab(path)["promotion_candidates"]
                self.assertEqual(bool(candidates), dd == 100)

    def test_missing_stores_and_optional_job_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(console_store.TileStore(root / "missing.sqlite").briefing_snapshot(), {})
            self.assertEqual(list(root.iterdir()), [])
            (root / "ops_watchdog_backup.json").write_text("bad")
            (root / "lab_offload_result.json").write_text(json.dumps(
                dict(generated_utc=NOW.isoformat(), overall_gatekeeper_verdict="HOLD_RESEARCH")))
            items = j.collect_attention_items(now=NOW, jobs=j.read_job_receipts(root))
            self.assertEqual([i.action_id for i in items], ["review_offload"])

    @patch.dict(os.environ, {"JARVIS_LOCAL_LLM_URL": ""})
    @patch.object(j.GeminiRestClient, "generate_json")
    @patch.object(j.GeminiRestClient, "is_configured", return_value=True)
    def test_narrative_grouping_length_and_provider_failure(self, configured, generate):
        payload = j.apply_jarvis_triage(calls(9), 5)
        payload["handled_summary"] = ["Checks clear"] * 100
        fallback = j.generate_jarvis_briefing(payload, False)
        generate.assert_not_called()
        generate.side_effect = TimeoutError()
        self.assertEqual(j.generate_jarvis_briefing(payload), fallback)
        generate.side_effect = None
        generate.return_value = ({"summaries": ["invalid"]}, "mock", 0, 0, 0)
        self.assertEqual(j.generate_jarvis_briefing(payload), fallback)
        generate.return_value = ({"summaries": ["Heartbeat stopped."] * 5}, "mock", 0, 0, 0)
        result = j.generate_jarvis_briefing(payload)
        self.assertEqual(result["backend"], "gemini")
        self.assertNotIn("device_1", generate.call_args.args[0])
        for brief in (result, fallback):
            self.assertLess(len(brief["text"].split()), 180)
            self.assertEqual(brief["text"].count("Fleet Ops"), 1)
            self.assertEqual(brief["text"].count("Your call:"), 5)
            self.assertTrue(brief["text"].endswith(brief["footer"]))

    def test_cached_morning_brief_never_masks_new_decisions(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(j.GeminiRestClient, "is_configured", return_value=False):
            store = console_store.TileStore(Path(tmp) / "console.sqlite")
            service = console_oracle.MorningBriefingService(store)
            first = service.get_briefing({}, {}, now=NOW)
            self.assertTrue(first["bullets"])
            second = service.get_briefing({"alerts": [{"code": "blocked_run"}]},
                                          store.briefing_snapshot(), now=NOW, read_only=True)
            self.assertEqual(second["triage"]["headline_count"], 1)
            self.assertEqual(store.get_external_cache()[service.CACHE_KEY]["triage"]["headline_count"], 0)

    def test_authenticated_route_and_home(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"CONSOLE_AUTH_TOKEN": "fixture"}), \
                patch.object(j.GeminiRestClient, "generate_json") as generate:
            handler = trading_paper.make_handler(Path(tmp) / "paper.sqlite")
            with HTTPServer(("127.0.0.1", 0), handler) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    url = f"http://127.0.0.1:{server.server_port}/api/briefing/jarvis"
                    with self.assertRaises(HTTPError) as denied:
                        urlopen(url, timeout=5)
                    self.assertEqual(denied.exception.code, 401)
                    denied.exception.close()
                    with urlopen(Request(url, headers={"Authorization": "Bearer fixture"}), timeout=5) as resp:
                        data = json.load(resp)
                    self.assertEqual(set(data["triage"]), {"headline_count", "needs_call", "watch", "handled_summary"})
                    self.assertIn(data["headline"], data["briefing"])
                    self.assertTrue(data["briefing"].endswith(data["footer"]))
                    generate.assert_not_called()
                finally:
                    server.shutdown()
                    thread.join()
        home = hub_ui.render_hub_html({}).decode()
        for token in ("WHO NEEDS ME", "/api/briefing/jarvis", "Snooze 1h", "aria-expanded"):
            self.assertIn(token, home)

    def test_local_ollama_success_and_caching(self):
        payload = j.apply_jarvis_triage(calls(2))
        seen = []

        def fake_opener(req, timeout=None):
            seen.append((req, timeout))
            req_body = json.loads(req.data.decode("utf-8"))
            req_calls = json.loads(req_body["messages"][1]["content"])["needs_call"]
            summaries = ["Paper ledger needs reconciliation."] if len(req_calls) == 1 else [
                "Device 2 stopped reporting.", "Device 1 stopped reporting."
            ]
            return _FakeHttpResponse({
                "model": "qwen2.5:3b",
                "choices": [{"message": {"content": json.dumps({"summaries": summaries})}}],
            })

        env = {
            "JARVIS_LOCAL_LLM_URL": "http://100.74.217.88:11434/v1/",
            "JARVIS_LOCAL_LLM_MODEL": "qwen2.5:3b",
            "JARVIS_LOCAL_LLM_TIMEOUT": "5.5",
        }
        with patch.dict(os.environ, env), \
                patch.object(j.GeminiRestClient, "is_configured", return_value=True), \
                patch.object(j.GeminiRestClient, "generate_json") as gemini_gen:
            result = j.generate_jarvis_briefing(payload, opener=fake_opener)
            gemini_gen.assert_not_called()
        self.assertEqual(result["backend"], "ollama")
        self.assertEqual(result["model"], "qwen2.5:3b")
        self.assertEqual(result["summaries"], ["Device 2 stopped reporting.", "Device 1 stopped reporting."])
        self.assertLess(len(result["text"].split()), 180)
        self.assertEqual(result["text"].count("Your call:"), 2)
        self.assertTrue(result["text"].endswith(result["footer"]))
        self.assertEqual(len(seen), 1)
        req, timeout = seen[0]
        self.assertEqual(req.full_url, "http://100.74.217.88:11434/v1/chat/completions")
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(timeout, 5.5)
        body = json.loads(req.data.decode("utf-8"))
        self.assertEqual(body["model"], "qwen2.5:3b")
        self.assertEqual(body["messages"][0]["role"], "system")
        self.assertIn("chief of staff", body["messages"][0]["content"])
        self.assertIn("needs_call", body["messages"][1]["content"])

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env):
            store = console_store.TileStore(Path(tmp) / "console.sqlite")
            service = console_oracle.MorningBriefingService(store)
            first = service.get_briefing({"alerts": [{"code": "blocked_run"}]},
                                         store.briefing_snapshot(), force=True, opener=fake_opener)
            self.assertEqual(first["backend"], "ollama")
            self.assertEqual(len(seen), 2)
            second = service.get_briefing({"alerts": [{"code": "blocked_run"}]},
                                          store.briefing_snapshot(), read_only=True, opener=fake_opener)
            self.assertEqual(second["headline"], first["headline"])
            self.assertEqual(second["backend"], "ollama")
            self.assertEqual(second["text"], first["text"])
            self.assertEqual(second["as_of_utc"], first["as_of_utc"])
            self.assertEqual(len(seen), 2)

    def test_local_ollama_errors_fall_back_to_gemini_then_offline(self):
        payload = j.apply_jarvis_triage(calls(2))
        fallback = j.generate_jarvis_briefing(payload, False)
        env = {
            "JARVIS_LOCAL_LLM_URL": "http://100.74.217.88:11434/v1",
            "JARVIS_LOCAL_LLM_TIMEOUT": "invalid",
        }
        seen_timeouts = []

        def timeout_opener(req, timeout=None):
            seen_timeouts.append(timeout)
            raise TimeoutError("timed out")

        def conn_opener(req, timeout=None):
            raise URLError(ConnectionRefusedError("offline"))

        def bad_summaries_opener(req, timeout=None):
            return _FakeHttpResponse({
                "choices": [{"message": {"content": json.dumps({"summaries": ["Colon: disallowed.", "Ok."]})}}]
            })

        def bad_json_opener(req, timeout=None):
            return _FakeHttpResponse("not-json")

        with patch.dict(os.environ, env), \
                patch.object(j.GeminiRestClient, "is_configured", return_value=True), \
                patch.object(j.GeminiRestClient, "generate_json",
                             return_value=({"summaries": ["Node two offline.", "Node one offline."]}, "gemini-mock", 0, 0, 0)):
            res_timeout = j.generate_jarvis_briefing(payload, opener=timeout_opener)
            res_conn = j.generate_jarvis_briefing(payload, opener=conn_opener)
            res_bad = j.generate_jarvis_briefing(payload, opener=bad_summaries_opener)
        self.assertEqual(seen_timeouts, [8.0])
        self.assertEqual(res_timeout["backend"], "gemini")
        self.assertEqual(res_conn["backend"], "gemini")
        self.assertEqual(res_bad["backend"], "gemini")

        with patch.dict(os.environ, env), \
                patch.object(j.GeminiRestClient, "is_configured", return_value=False):
            self.assertEqual(j.generate_jarvis_briefing(payload, opener=timeout_opener), fallback)
            self.assertEqual(j.generate_jarvis_briefing(payload, opener=conn_opener), fallback)
            self.assertEqual(j.generate_jarvis_briefing(payload, opener=bad_json_opener), fallback)

        with patch.dict(os.environ, {"JARVIS_LOCAL_LLM_URL": "file:///etc/passwd"}), \
                patch.object(j.GeminiRestClient, "is_configured", return_value=False):
            self.assertEqual(j.generate_jarvis_briefing(payload), fallback)

        with patch.dict(os.environ, env), \
                patch.object(j.GeminiRestClient, "is_configured", return_value=True), \
                patch.object(j.GeminiRestClient, "generate_json", side_effect=HTTPError("https://x", 402, "Payment", {}, None)):
            self.assertEqual(j.generate_jarvis_briefing(payload, opener=conn_opener), fallback)
