"""Tests for auth_guard, HMAC session cookies, rate limiting, CSRF, and HTTP security headers."""

from http.server import HTTPServer
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import auth_guard
import trading_paper as paper


class SecurityTests(unittest.TestCase):
    def test_rate_limiter_sliding_window_and_lockout(self):
        lim = auth_guard.RateLimiter(max_hits=3, window_seconds=60, lockout_seconds=300)
        for t in (1.0, 2.0, 3.0):
            ok, retry = lim.allow("1.2.3.4", now=t)
            self.assertTrue(ok)
            self.assertEqual(retry, 0)
        ok, retry = lim.allow("1.2.3.4", now=4.0)
        self.assertFalse(ok)
        self.assertEqual(retry, 300)
        ok, _ = lim.allow("1.2.3.4", now=100.0)
        self.assertFalse(ok)
        lim.reset("1.2.3.4")
        ok, _ = lim.allow("1.2.3.4", now=101.0)
        self.assertTrue(ok)

    def test_auth_guard_cookie_signing_and_tamper_rejection(self):
        with mock.patch.dict(os.environ, {"CONSOLE_AUTH_TOKEN": "super-secret-passphrase-123"}):
            cookie = auth_guard.AuthGuard.mint_session_cookie(now=1_700_000_000, secure=True)
            self.assertIn("HttpOnly", cookie)
            self.assertIn("SameSite=Lax", cookie)
            self.assertIn("Max-Age=315360000", cookie)
            self.assertIn("Secure", cookie)
            val = cookie.split("=", 1)[1].split(";", 1)[0]
            self.assertTrue(auth_guard.AuthGuard.verify_cookie_value(val, now=1_700_000_100))
            self.assertFalse(auth_guard.AuthGuard.verify_cookie_value(val + "x", now=1_700_000_100))
            self.assertFalse(auth_guard.AuthGuard.verify_cookie_value(val, now=2_015_360_001))

    def test_http_auth_headers_lockout_and_bearer(self):
        with TemporaryDirectory(ignore_cleanup_errors=True) as tmp, mock.patch.dict(os.environ, {"CONSOLE_AUTH_TOKEN": "my-strong-token"}):
            db = Path(tmp) / "paper.sqlite"
            paper.run(db, "fixture")
            server = HTTPServer(("127.0.0.1", 0), paper.make_handler(db))
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                # 1. Unauthenticated GET /hub -> 401 Unlock HTML + security headers
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(f"http://127.0.0.1:{port}/hub", timeout=5)
                self.assertEqual(ctx.exception.code, 401)
                self.assertEqual(ctx.exception.headers.get("X-Frame-Options"), "DENY")
                self.assertEqual(ctx.exception.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertIn("YM // CONSOLE SECURITY", ctx.exception.read().decode("utf-8"))
                ctx.exception.close()

                # 2. Unauthenticated GET /console/state -> 401 JSON
                with self.assertRaises(HTTPError) as ctx_s:
                    urlopen(f"http://127.0.0.1:{port}/console/state", timeout=5)
                self.assertEqual(ctx_s.exception.code, 401)
                ctx_s.exception.close()

                # 3. Cross-origin POST -> 403
                bad_origin = Request(
                    f"http://127.0.0.1:{port}/auth/login",
                    data=json.dumps({"token": "my-strong-token"}).encode(),
                    headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
                    method="POST",
                )
                with self.assertRaises(HTTPError) as ctx_o:
                    urlopen(bad_origin, timeout=5)
                self.assertEqual(ctx_o.exception.code, 403)
                ctx_o.exception.close()

                # 4. Login with valid token -> 200 + Set-Cookie
                login_req = Request(
                    f"http://127.0.0.1:{port}/auth/login",
                    data=json.dumps({"token": "my-strong-token"}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(login_req, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    cookie_hdr = resp.headers.get("Set-Cookie", "")
                    self.assertIn("ym_console_sess=", cookie_hdr)
                    cookie_pair = cookie_hdr.split(";", 1)[0]

                # 5. Authenticated GET /console/state via Cookie -> 200
                authed_get = Request(
                    f"http://127.0.0.1:{port}/console/state",
                    headers={"Cookie": cookie_pair},
                )
                with urlopen(authed_get, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertTrue(json.load(resp)["auth_enabled"])

                # 6. Authenticated POST via Authorization: Bearer -> 200
                bearer_post = Request(
                    f"http://127.0.0.1:{port}/console/fit",
                    data=json.dumps({"entry_kind": "metric", "activity": "Weight Check-In", "weight_lbs": 154.0}).encode(),
                    headers={"Content-Type": "application/json", "Authorization": "Bearer my-strong-token"},
                    method="POST",
                )
                with urlopen(bearer_post, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertTrue(json.load(resp)["ok"])
            finally:
                server.shutdown()
                server.server_close()
                t.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
