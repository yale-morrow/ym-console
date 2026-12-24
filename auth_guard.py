"""Stdlib-only authentication, signed session cookies, rate limiting, and security headers."""

from collections import defaultdict, deque
import hashlib
import hmac
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlparse


class RateLimiter:
    """Sliding-window in-memory rate limiter + optional lockout."""

    def __init__(self, max_hits=20, window_seconds=60, lockout_seconds=0):
        self.max_hits = max_hits
        self.window_seconds = window_seconds
        self.lockout_seconds = lockout_seconds
        self._hits = defaultdict(deque)
        self._locked_until = {}

    def allow(self, key, *, now=None, record=True):
        t = time.monotonic() if now is None else float(now)
        until = self._locked_until.get(key, 0.0)
        if until > t:
            return False, max(1, int(until - t))
        dq = self._hits[key]
        cutoff = t - self.window_seconds
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if len(dq) >= self.max_hits:
            if self.lockout_seconds > 0:
                self._locked_until[key] = t + self.lockout_seconds
                return False, int(self.lockout_seconds)
            retry = max(1, int(self.window_seconds - (t - dq[0])))
            return False, retry
        if record:
            dq.append(t)
        return True, 0

    def reset(self, key):
        self._hits.pop(key, None)
        self._locked_until.pop(key, None)


class AuthGuard:
    """Constant-time Bearer + HMAC-signed HttpOnly session cookie guard."""

    COOKIE_NAME = "ym_console_sess"
    SESSION_TTL_SECONDS = 315360000  # 10 years

    @staticmethod
    def configured_token():
        return os.environ.get("CONSOLE_AUTH_TOKEN", "").strip()

    @classmethod
    def is_enabled(cls):
        return bool(cls.configured_token())

    @staticmethod
    def _sign(payload_str, secret):
        return hmac.new(secret.encode("utf-8"), payload_str.encode("utf-8"), hashlib.sha256).hexdigest()

    @classmethod
    def mint_session_cookie(cls, *, now=None, secure=False):
        secret = cls.configured_token()
        if not secret:
            return ""
        exp = int(time.time() if now is None else now) + cls.SESSION_TTL_SECONDS
        payload = f"v1.{exp}"
        sig = cls._sign(payload, secret)
        parts = [
            f"{cls.COOKIE_NAME}={payload}.{sig}",
            "Path=/",
            f"Max-Age={cls.SESSION_TTL_SECONDS}",
            "HttpOnly",
            "SameSite=Lax",
        ]
        if secure:
            parts.append("Secure")
        return "; ".join(parts)

    @classmethod
    def clear_session_cookie(cls):
        return f"{cls.COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"

    @classmethod
    def verify_token(cls, candidate):
        secret = cls.configured_token()
        if not secret:
            return True
        cand = str(candidate or "").strip()
        if not cand:
            return False
        return hmac.compare_digest(cand.encode("utf-8"), secret.encode("utf-8"))

    @classmethod
    def verify_cookie_value(cls, raw_value, *, now=None):
        secret = cls.configured_token()
        if not secret:
            return True
        val = str(raw_value or "").strip()
        parts = val.split(".")
        if len(parts) != 3 or parts[0] != "v1":
            return False
        payload = f"{parts[0]}.{parts[1]}"
        expected_sig = cls._sign(payload, secret)
        if not hmac.compare_digest(parts[2].encode("utf-8"), expected_sig.encode("utf-8")):
            return False
        try:
            exp = int(parts[1])
        except ValueError:
            return False
        cur = int(time.time() if now is None else now)
        return exp >= cur

    @staticmethod
    def _slugify_device_id(value):
        cleaned = re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower()).strip("-")
        return (cleaned or "device")[:40]

    @staticmethod
    def bearer_token(headers):
        auth_hdr = str(headers.get("Authorization") or "").strip()
        if auth_hdr.lower().startswith("bearer "):
            return auth_hdr[7:].strip()
        return ""

    @classmethod
    def load_device_token_hashes(cls):
        """Return {device_id: sha256_hex} from YM_DEVICE_TOKENS_JSON or YM_DEVICE_TOKENS_FILE."""
        raw = os.environ.get("YM_DEVICE_TOKENS_JSON", "").strip()
        if not raw:
            file_path = os.environ.get("YM_DEVICE_TOKENS_FILE", "").strip()
            if file_path:
                try:
                    raw = Path(file_path).read_text(encoding="utf-8").strip()
                except OSError:
                    return {}
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            return {}
        if not isinstance(data, dict):
            return {}
        out = {}
        for dev_id, digest in data.items():
            slug = cls._slugify_device_id(dev_id)
            hex_val = str(digest or "").strip().lower()
            if slug and re.fullmatch(r"[0-9a-f]{64}", hex_val):
                out[slug] = hex_val
        return out

    @classmethod
    def match_device_token(cls, candidate):
        """Return the matching device_id if candidate matches a scoped device token hash."""
        cand = str(candidate or "").strip()
        if not cand:
            return ""
        hashes = cls.load_device_token_hashes()
        if not hashes:
            return ""
        actual_hex = hashlib.sha256(cand.encode("utf-8")).hexdigest()
        matched = ""
        for dev_id, expected_hex in hashes.items():
            if hmac.compare_digest(actual_hex, expected_hex):
                matched = dev_id
        return matched

    @classmethod
    def is_request_authenticated(cls, headers, *, now=None):
        if not cls.is_enabled():
            return True
        tok = cls.bearer_token(headers)
        if tok and cls.verify_token(tok):
            return True
        raw_cookie = str(headers.get("Cookie") or "")
        if raw_cookie:
            jar = SimpleCookie()
            try:
                jar.load(raw_cookie)
            except Exception:
                return False
            morsel = jar.get(cls.COOKIE_NAME)
            if morsel and cls.verify_cookie_value(morsel.value, now=now):
                return True
        return False

    @staticmethod
    def is_same_origin(headers):
        """Verify Origin/Referer (if sent by browser) matches Host."""
        host = str(headers.get("X-Forwarded-Host") or headers.get("Host") or "").split(",")[0].strip().lower()
        for hdr in ("Origin", "Referer"):
            val = str(headers.get(hdr) or "").strip()
            if not val:
                continue
            try:
                origin = urlparse(val)
            except ValueError:
                return False
            if origin.scheme not in ("http", "https") or not host or origin.netloc.lower() != host:
                return False
        return True

    @staticmethod
    def security_headers():
        return {
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
            "Permissions-Policy": "camera=(self), microphone=(), geolocation=()",
            "Content-Security-Policy": (
                "default-src 'self'; "
                "script-src 'self' 'unsafe-inline'; "
                "style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: blob:; "
                "connect-src 'self'; "
                "frame-ancestors 'none'; "
                "base-uri 'self'; "
                "form-action 'self'"
            ),
        }

    @staticmethod
    def render_login_html(next_path="/hub", error_msg=""):
        import html
        safe_next = html.escape(next_path if str(next_path).startswith("/") else "/hub", quote=True)
        safe_err = html.escape(error_msg or "")
        return (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1,viewport-fit=cover'>"
            "<meta name='apple-mobile-web-app-capable' content='yes'>"
            "<title>YM // Console Unlock</title>"
            "<style>"
            ":root{color-scheme:dark}"
            "*{box-sizing:border-box}"
            "body{margin:0;min-height:100vh;background:#000;color:#e8ecf2;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;display:grid;place-items:center;padding:20px}"
            ".box{width:100%;max-width:380px;background:#07080b;border:1px solid #2e3442;padding:22px}"
            ".tag{color:#eba12a;font-size:11px;letter-spacing:.14em;text-transform:uppercase;margin-bottom:8px}"
            "h1{margin:0 0 8px;font-size:18px;letter-spacing:.04em}"
            "p{margin:0 0 16px;color:#8e98ab;font-size:12px;line-height:1.45}"
            "input{width:100%;background:#000;color:#fff;border:1px solid #2e3442;padding:11px 12px;font:inherit;font-size:16px;outline:none}"
            "input:focus{border-color:#eba12a}"
            ".pw-wrap{position:relative;display:flex;align-items:center}"
            ".pw-wrap input{padding-right:58px}"
            ".pw-toggle{position:absolute;right:2px;top:50%;transform:translateY(-50%);background:transparent;color:#8e98ab;border:0;min-height:40px;min-width:44px;padding:0 8px;margin:0;width:auto;font:inherit;font-size:11px;letter-spacing:.04em;text-transform:uppercase;cursor:pointer}"
            ".pw-toggle:hover{color:#eba12a}"
            "button[type=submit]{margin-top:12px;width:100%;min-height:44px;background:#eba12a;color:#000;border:0;padding:11px 14px;font:inherit;font-weight:700;letter-spacing:.08em;text-transform:uppercase;cursor:pointer}"
            "button[type=submit]:disabled{opacity:.6;cursor:wait}"
            ".err{margin-top:10px;color:#ff5d5d;font-size:12px;min-height:16px}"
            "</style></head><body><form class='box' id='unlock-form'>"
            "<div class='tag'>YM // CONSOLE SECURITY</div>"
            "<h1>Unlock Console</h1>"
            "<p>Enter your access passphrase to view your Fit, WHOOP, and Trading data.</p>"
            "<div class='pw-wrap'><input id='tok' type='password' autocomplete='current-password' placeholder='Access passphrase' required autofocus>"
            "<button type='button' class='pw-toggle' id='pw-toggle' aria-label='Show passphrase'>Show</button></div>"
            "<button type='submit' id='unlock-btn'>Unlock</button>"
            f"<div class='err' id='err' aria-live='polite'>{safe_err}</div>"
            "</form><script>"
            "const tok=document.getElementById('tok'),tog=document.getElementById('pw-toggle'),btn=document.getElementById('unlock-btn'),err=document.getElementById('err');"
            "tog.addEventListener('click',()=>{const s=tok.type==='password';tok.type=s?'text':'password';tog.textContent=s?'Hide':'Show';tog.setAttribute('aria-label',s?'Hide passphrase':'Show passphrase');});"
            "document.getElementById('unlock-form').addEventListener('submit',async e=>{"
            "e.preventDefault();"
            "err.textContent='';btn.disabled=true;btn.textContent='Unlocking...';"
            "try{"
            "const r=await fetch('/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:tok.value})});"
            "const d=await r.json().catch(()=>({}));"
            f"if(r.ok&&d.ok){{location.replace('{safe_next}');return;}}"
            "err.textContent=d.error||'Invalid passphrase';"
            "}catch(_){err.textContent='Network error';}"
            "btn.disabled=false;btn.textContent='Unlock';"
            "});</script></body></html>"
        ).encode("utf-8")
