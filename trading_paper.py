"""Small SQLite paper experiment and loopback dashboard."""

import argparse
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from hashlib import sha256
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
import json
import os
import sqlite3
import sys
import threading
import time
from urllib.parse import parse_qs, urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo
from pathlib import Path

import auth_guard
import console_oracle
import console_store
import eod_report
import external_connectors
import fit_oracle
import hub_ui
import hypothesis_lab
import jarvis_briefing
import ops_report
import paper_cohort
import replay_timeline
import trading_research
import watchlist_service

START = 100_000


def fixture():
    day = date(2026, 8, 3)
    prices = [600] * 19 + [620, 625, 610, 570, 565, 590]
    rows = []
    for price in prices:
        rows.append((day.isoformat(), price, price))
        day += timedelta(days=1)
        while day.weekday() >= 5:
            day += timedelta(days=1)
    return rows


def cents(value):
    return int(value + Fraction(1, 2))


def replay(rows, *, targets=None, actions=()):
    """Replay prevalidated session bars. Prices are in USD."""
    books = {name: [START, 0, 0, 0] for name in ("strategy", "cash", "buy_hold")}
    equity, orders, signals = [], [], []
    dividends = {name: {} for name in books}
    for index in range(20, len(rows)):
        day, opened, closed = rows[index]
        signal_day = rows[index - 1][0]
        long = signal(rows[index - 20:index], actions)
        signals.append((signal_day, day, long))
        for name, book in books.items():
            cash, shares, pending, costs = book
            cash += pending
            pending = 0
            receivables = dividends[name]
            for action in actions:
                action_id, kind, effective, value, payment = action
                if effective == day:
                    if kind == "split":
                        shares *= Fraction(value)
                    else:
                        receivables[action_id] = (payment, cents(shares * Fraction(value) * 100))
            for action_id, (payment, amount) in list(receivables.items()):
                if payment <= day:
                    cash += amount
                    del receivables[action_id]
            target = (name == "buy_hold" or (name == "strategy" and long)) if targets is None else targets.get((day, name))
            reference = Fraction(opened) * 100
            if target and not shares:
                price = reference * Fraction(10003, 10000)
                shares = int(cash // price)
                if shares:
                    debit = cents(shares * price)
                    cost = debit - cents(shares * reference)
                    cash -= debit
                    costs += cost
                    orders.append((day, name, "buy", shares, debit, cost))
            elif target is False and shares:
                pending = cents(shares * reference * Fraction(9997, 10000))
                cost = cents(shares * reference) - pending
                costs += cost
                orders.append((day, name, "sell", shares, pending, cost))
                shares = 0
            book[:] = cash, shares, pending, costs
            equity.append((day, name, cash + pending + cents(shares * Fraction(closed) * 100)
                           + sum(amount for _, amount in receivables.values()),
                           cash, str(shares), pending, costs))
    orders = [(day, name, side, str(shares), amount, cost)
              for day, name, side, shares, amount, cost in orders]
    return {"equity": equity, "fills": orders, "signals": signals}


def signal(rows, actions):
    adjusted = []
    for day, _, close in rows:
        value = Fraction(close)
        for _, kind, effective, amount, _ in actions:
            if day < effective <= rows[-1][0]:
                value = value / Fraction(amount) if kind == "split" else value - Fraction(amount)
        adjusted.append(value)
    return adjusted[-1] * len(adjusted) > sum(adjusted)


def connect(path):
    db = sqlite3.connect(path, timeout=15)
    db.execute("""CREATE TABLE IF NOT EXISTS runs (
        id TEXT PRIMARY KEY, source TEXT NOT NULL, recorded TEXT NOT NULL,
        status TEXT NOT NULL, data_day TEXT, payload TEXT NOT NULL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS forward_confirmations (
        session TEXT NOT NULL, portfolio TEXT NOT NULL, observed_utc TEXT NOT NULL,
        PRIMARY KEY(session, portfolio)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS forward_fills (
        run_id TEXT NOT NULL, portfolio TEXT NOT NULL, payload TEXT NOT NULL,
        PRIMARY KEY(run_id, portfolio)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS forward_intents (
        session TEXT NOT NULL, portfolio TEXT NOT NULL, created_utc TEXT NOT NULL,
        open_utc TEXT NOT NULL, target_long INTEGER NOT NULL CHECK(target_long IN (0, 1)),
        PRIMARY KEY(session, portfolio), CHECK(created_utc < open_utc)
    )""")
    return db


def utc_timestamp(value):
    if value.utcoffset() is None:
        raise ValueError("Expected a timezone-aware timestamp")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def persist_intent(db, *, session, portfolio, market_open, target_long, now=None):
    """Own the write transaction so the clock is sampled after lock acquisition."""
    opens = utc_timestamp(market_open)
    with db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT open_utc, target_long FROM forward_intents WHERE session=? AND portfolio=?",
            (session, portfolio),
        ).fetchone()
        created = utc_timestamp(now() if now else datetime.now(timezone.utc))
        if existing is not None and existing[0] != opens:
            raise ValueError("Conflicting market open for persisted intent")
        if existing is not None and existing[1] != target_long:
            raise ValueError("Conflicting target for persisted intent")
        if created >= opens:
            return False
        if existing is None:
            db.execute("INSERT INTO forward_intents VALUES (?, ?, ?, ?, ?)",
                       (session, portfolio, created, opens, int(target_long)))
    # Confirm the intent was already durable while the open was still in the future.
    observed = utc_timestamp(now() if now else datetime.now(timezone.utc))
    if observed < opens:
        with db:
            db.execute("INSERT OR IGNORE INTO forward_confirmations VALUES (?, ?, ?)",
                       (session, portfolio, observed))
    return existing is None and observed < opens


def eligible_intent(db, *, session, portfolio, market_open, now=None):
    """Return a previously stored target for an open that has elapsed."""
    opens = utc_timestamp(market_open)
    if opens > utc_timestamp(now() if now else datetime.now(timezone.utc)):
        return None
    row = db.execute(
        """SELECT target_long FROM forward_intents JOIN forward_confirmations USING(session, portfolio)
           WHERE session=? AND portfolio=? AND open_utc=? AND created_utc < ? AND observed_utc < ?""",
        (session, portfolio, opens, opens, opens),
    ).fetchone()
    return bool(row[0]) if row is not None else None


def run(path, mode):
    now = datetime.now(timezone.utc)
    if mode == "fixture":
        rows = fixture()
        digest = sha256(json.dumps(rows).encode()).hexdigest()
        key = "fixture-v1-" + digest
        data = replay(rows)
        data["bars"] = rows
        status, day = "success", rows[-1][0]
    else:
        key = "scheduled-" + now.date().isoformat()
        data = {"error": "Market-data ingestion is unavailable. No prices or simulated fills were posted."}
        status, day = "blocked", None
    with connect(path) as db:
        db.execute("INSERT OR IGNORE INTO runs VALUES (?, ?, ?, ?, ?, ?)",
                   (key, mode, now.isoformat(), status, day, json.dumps(data)))
    print(f"{mode} {status}: {key}")
    return int(status != "success")


def forward(path, now, rows, sessions, source, actions=(), provenance=None, start=None):
    """Publish each completed session once, and persist the next opening decision."""
    safe_now = now()
    with closing(connect(path)) as db:
        completed = set()
        latest_row = None
        for key, day in db.execute(
            "SELECT id, data_day FROM runs WHERE source=? AND status='success' ORDER BY data_day ASC, id ASC",
            (source,),
        ):
            session_day = day or key.rsplit("/", 1)[-1]
            completed.add(session_day)
            latest_row = (session_day, key)
        if latest_row is not None:
            last_day, last_key = latest_row
            payload = db.execute("SELECT payload FROM runs WHERE id=?", (last_key,)).fetchone()[0]
            last_result = json.loads(payload)
            current_bars = [list(row) for row in rows if row[0] <= last_day]
            current_actions = [list(action) for action in actions if action[2] <= last_day]
            if current_bars != last_result["bars"] or current_actions != last_result["actions"]:
                raise ValueError("Market data changed for a committed forward session")
        targets = {}
        skips = []
        by_day = {row[0]: index for index, row in enumerate(rows)}
        eligible_days = [day for day, (opens, closes) in sessions.items()
                         if safe_now >= closes and day in by_day and by_day[day] >= 20
                         and (start is None or day >= start)]
        for day in sorted(eligible_days):
            opens, _ = sessions[day]
            for portfolio in ("strategy", "buy_hold"):
                order = dict(session=source + "/" + day, portfolio=portfolio, market_open=opens)
                target = eligible_intent(db, **order, now=now)
                if target is None:
                    skips.append((day, portfolio, "No intent persisted before the open"))
                targets[day, portfolio] = target
            if day in completed:
                continue
            data = replay(rows[:by_day[day] + 1], targets=targets, actions=actions)
            data["skips"] = list(skips)
            data["provenance"] = provenance
            data["bars"] = rows[:by_day[day] + 1]
            data["actions"] = [action for action in actions if action[2] <= day]
            key = source + "/" + day
            with db:
                inserted = db.execute("INSERT OR IGNORE INTO runs VALUES (?, ?, ?, ?, ?, ?)",
                                      (key, source, utc_timestamp(now()), "success", day, json.dumps(data)))
                if inserted.rowcount:
                    db.executemany("INSERT INTO forward_fills VALUES (?, ?, ?)",
                                   [(key, fill[1], json.dumps(fill)) for fill in data["fills"] if fill[0] == day])
        future = sorted((day, opens) for day, (opens, _) in sessions.items()
                        if safe_now < opens and (start is None or day >= start))
        if future:
            day, opens = future[0]
            history = [row for row in rows if row[0] < day and row[0] in sessions
                       and sessions[row[0]][1] <= safe_now]
            previous = max((prior for prior in sessions if prior < day), default=None)
            if len(history) >= 20 and history[-1][0] == previous:
                for portfolio, target in (("strategy", signal(history[-20:], actions)), ("buy_hold", True)):
                    persist_intent(db, session=source + "/" + day, portfolio=portfolio,
                                   market_open=opens, target_long=target, now=now)
    print(f"{source}: checked {len(eligible_days)} completed sessions")
    return 0


def alpaca_request(host, endpoint, params):
    key = os.environ.get("APCA_API_KEY_ID")
    secret = os.environ.get("APCA_API_SECRET_KEY")
    if not key or not secret:
        raise ValueError("Alpaca market-data credentials are missing")
    request = Request(f"https://{host}.alpaca.markets{endpoint}?{urlencode(params)}",
                      headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})
    with urlopen(request, timeout=25) as response:
        return json.load(response, parse_float=str)


def alpaca_pages(endpoint, **params):
    seen = set()
    while True:
        page = alpaca_request("data", endpoint, params)
        yield page
        token = page.get("next_page_token")
        if not token:
            return
        if token in seen:
            raise ValueError("Repeated Alpaca pagination token")
        seen.add(token)
        params["page_token"] = token


def parse_actions(pages):
    events = {}
    for page in pages:
        for group, items in page["corporate_actions"].items():
            for item in items:
                if item.get("symbol") != "SPY" or group not in {
                    "cash_dividends", "forward_splits", "reverse_splits"
                }:
                    raise ValueError("Unsupported SPY corporate action")
                effective = date.fromisoformat(item["ex_date"]).isoformat()
                if group == "cash_dividends":
                    payment = date.fromisoformat(item["payable_date"]).isoformat()
                    kind, amount = "dividend", Fraction(item["rate"])
                    if payment < effective or item.get("currency") not in ("", None, "USD"):
                        raise ValueError("Invalid SPY dividend")
                else:
                    payment = None
                    new_rate, old_rate = Fraction(item["new_rate"]), Fraction(item["old_rate"])
                    if new_rate <= 0 or old_rate <= 0:
                        raise ValueError("Invalid SPY split rates")
                    kind, amount = "split", new_rate / old_rate
                identity = item["id"]
                event = (identity, kind, effective, str(amount), payment)
                if amount <= 0 or events.get(identity, event) != event:
                    raise ValueError("Invalid or conflicting SPY corporate action")
                events[identity] = event
    return sorted(events.values(), key=lambda event: (event[2], event[1] != "split", event[0]))


def regular_bars(pages, sessions):
    grouped = {day: {} for day in sessions}
    for page in pages:
        for bar in page["bars"].get("SPY", []):
            stamp = datetime.fromisoformat(bar["t"])
            day = stamp.astimezone(timezone.utc).date().isoformat()
            if day in sessions and sessions[day][0] <= stamp < sessions[day][1]:
                values = (Fraction(bar["o"]), Fraction(bar["c"]))
                if min(values) <= 0 or grouped[day].get(stamp, values) != values:
                    raise ValueError(f"Invalid or conflicting IEX bar on {day}")
                grouped[day][stamp] = values
    rows = []
    for day, bars in sorted(grouped.items()):
        if not bars:
            raise ValueError(f"Missing regular-session IEX bars on {day}")
        first, last = min(bars), max(bars)
        opens, closes = sessions[day]
        if first - opens > timedelta(minutes=5) or closes - last > timedelta(minutes=5):
            raise ValueError(f"Incomplete opening or closing IEX coverage on {day}")
        rows.append((day, str(bars[first][0]), str(bars[last][1])))
    return rows


def market_inputs(start, end, as_of):
    calendar = alpaca_request("paper-api", "/v2/calendar", {"start": start, "end": end})
    eastern = ZoneInfo("America/New_York")
    sessions = {row["date"]: tuple(
        datetime.fromisoformat(row["date"] + "T" + row[field]).replace(tzinfo=eastern)
        for field in ("open", "close")) for row in calendar}
    ready = {day: times for day, times in sessions.items()
             if times[1] + timedelta(minutes=15) <= as_of}
    if not ready:
        raise ValueError("No completed market sessions in the requested range")
    rows = regular_bars(alpaca_pages("/v2/stocks/bars", symbols="SPY", timeframe="1Min",
                        adjustment="raw", feed="iex", limit=10000,
                        start=min(times[0] for times in ready.values()).isoformat(),
                        end=max(times[1] for times in ready.values()).isoformat()), ready)
    actions = parse_actions(alpaca_pages("/v1/corporate-actions", symbols="SPY",
                            start=(date.fromisoformat(start) - timedelta(days=120)).isoformat(),
                            end=min(end, as_of.date().isoformat())))
    provenance = {"feed": "Alpaca IEX raw regular-session minute bars",
                  "retrieved_utc": utc_timestamp(datetime.now(timezone.utc)),
                  "range": [start, end],
                  "sha256": sha256(json.dumps([rows, actions]).encode()).hexdigest()}
    return rows, sessions, actions, provenance


def scheduled(path, fixture_clock=None):
    if fixture_clock is not None:
        now = lambda: fixture_clock
        rows = fixture()[:21]
        sessions = {
            day: (datetime.fromisoformat(day + "T13:30:00+00:00"),
                  datetime.fromisoformat(day + "T20:00:00+00:00"))
            for day, _, _ in rows
        }
        return forward(path, now, rows, sessions, "forward-fixture",
                       provenance={"feed": "deterministic synthetic fixture"})
    now = lambda: datetime.now(timezone.utc)
    try:
        captured = now()
        start = os.environ.get("TRADING_FORWARD_START")
        if not start:
            raise ValueError("Forward start session is not configured")
        warmup = (date.fromisoformat(start) - timedelta(days=45)).isoformat()
        end = (captured.date() + timedelta(days=10)).isoformat()
        rows, sessions, actions, provenance = market_inputs(warmup, end, captured)
        return forward(path, now, rows, sessions, "forward-iex", actions, provenance, start=start)
    except (ValueError, OSError, KeyError) as error:
        stamp = utc_timestamp(now())
        with connect(path) as db:
            db.execute("INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?)",
                       ("forward-error/" + stamp, "forward-iex", stamp, "blocked", None,
                        json.dumps({"error": str(error)})))
        print(f"forward-iex blocked: {error}", file=sys.stderr)
        return 1


def historical(path):
    rows, _, actions, provenance = market_inputs(
        "2026-07-01", "2026-11-27", datetime.now(timezone.utc))
    first = next(index for index, row in enumerate(rows) if row[0] == "2026-08-03")
    if first < 20 or rows[-1][0] != "2026-11-27":
        raise ValueError("Incomplete historical experiment coverage")
    distribution = [action for action in actions if action[1] == "dividend"
                    and "2026-08-03" <= action[2] <= "2026-11-27"]
    expected = [("2026-09-18", Fraction("1.888834"), "2026-10-30")]
    if [(event[2], Fraction(event[3]), event[4]) for event in distribution] != expected:
        raise ValueError("Alpaca SPY distribution data differs from State Street's historical record")
    rows = rows[first - 20:]
    data = replay(rows, actions=actions)
    data.update(bars=rows, actions=actions, provenance=provenance)
    key = "historical-iex/" + provenance["sha256"]
    with connect(path) as db:
        db.execute("INSERT OR IGNORE INTO runs VALUES (?, ?, ?, ?, ?, ?)",
                   (key, "historical-iex", provenance["retrieved_utc"], "success", rows[-1][0],
                    json.dumps(data)))
    print(key)
    return 0


def usd(value):
    return f"${value / 100:,.2f}"


def table(headers, rows):
    def cells(row, tag):
        return "<tr>" + "".join(f"<{tag}>{escape(str(value))}</{tag}>" for value in row) + "</tr>"
    return ("<div class=scroll><table><thead>" + cells(headers, "th") +
            "</thead><tbody>" + "".join(cells(row, "td") for row in rows) + "</tbody></table></div>")


def dashboard(path, result_source=None):
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        latest = db.execute("SELECT source, recorded, status, payload FROM runs ORDER BY recorded DESC LIMIT 1").fetchone()
        sources = db.execute("SELECT DISTINCT source FROM runs WHERE status='success' ORDER BY source").fetchall()
        result = db.execute("""SELECT id, source, data_day, payload FROM runs WHERE status='success'
                               AND (? IS NULL OR source=?) ORDER BY data_day DESC, recorded DESC LIMIT 1""",
                            (result_source, result_source)).fetchone()
    parts = ["<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>",
             "<meta http-equiv=refresh content=30><title>SPY paper trading</title>",
             "<style>body{margin:2rem auto;padding:0 1rem;max-width:64rem;font:16px system-ui;background:#f3f6f5;color:#182b25}table{width:100%;border-collapse:collapse;background:white}th,td{padding:.65rem;text-align:left;border-bottom:1px solid #dce5e0;white-space:nowrap}.scroll{overflow:auto}h2{margin-top:2rem}</style>",
             "<main><a href='/hub'>OLED Hub</a> · <a href='/research'>Research monitor</a> · <a href='/cohorts'>Cohorts</a> · <a href='/lab'>Hypothesis lab</a> · <a href='/ops'>Ops status</a><h1>SPY paper trading</h1>"]
    if sources:
        parts.append("<nav>" + " · ".join(
            f'<a href="/{escape(source)}">{escape(source)}</a>' for source, in sources) + "</nav>")
    if latest:
        source, recorded, status, payload = latest
        parts.append(f"<p>Latest attempt · {escape(source)} · {escape(status)} · {escape(recorded)}</p>")
        parts.append(f"<p>{escape(json.loads(payload).get('error', ''))}</p>")
    if result:
        run_id, source, day, payload = result
        data = json.loads(payload)
        parts.append(f"<p>Last completed · {escape(source)} · {escape(day)}. Starting capital ${START / 100:,.0f} per portfolio.</p>")
        parts.append(f"<p style='overflow-wrap:anywhere'>Run ID <code>{escape(run_id)}</code></p>")
        provenance = data.get("provenance") or {}
        if provenance:
            parts.append(f"<p>Data source · {escape(provenance['feed'])}</p>")
        parts.append(table(("Portfolio", "Equity", "Settled cash", "Shares", "Unsettled cash", "Costs"),
                           [(name, usd(value), usd(cash), shares, usd(pending), usd(cost))
                            for session, name, value, cash, shares, pending, cost in data["equity"] if session == day]))
        parts.append("<h2>Equity history</h2>")
        parts.append(table(("Session", "Strategy", "Cash", "Buy and hold"),
                           [(group[0][0], *(usd(row[2]) for row in group))
                            for group in (data["equity"][i:i+3] for i in range(0, len(data["equity"]), 3))][::-1]))
        parts.append("<h2>Recent simulated fills</h2>")
        parts.append(table(("Session", "Portfolio", "Side", "Shares", "Amount", "Cost"),
                           [(session, name, side, shares, usd(amount), usd(cost))
                            for session, name, side, shares, amount, cost in data["fills"][-10:][::-1]]))
        if data.get("skips"):
            parts.append("<h2>Skipped orders</h2>")
            parts.append(table(("Session", "Portfolio", "Reason"), data["skips"][-10:][::-1]))
    return ("".join(parts) + "</main></html>").encode()


def _cloud_stack_status():
    """Report configuration from environment variable names alone."""
    names = set(os.environ)
    return {
        "azure_blob": "AZURE_BACKUP_SAS_URL" in names,
        "honeybadger": "HONEYBADGER_CHECKIN_URL" in names,
        "doppler": "DOPPLER_TOKEN" in names or {"DOPPLER_PROJECT", "DOPPLER_CONFIG"} <= names,
        "zyte": {"ZYTE_API_KEY", "ZYTE_JOB_KEY"} <= names,
    }


def _dashboard_jobs(data_dir, backup_dir):
    """Expose evidence of local copies and runner results, never paths or raw reports."""
    jobs = {}
    try:
        for archive in sorted(backup_dir.glob("console_*.sqlite.gz"), reverse=True):
            stamp = archive.name.removeprefix("console_").removesuffix(".sqlite.gz")
            try:
                when = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
                if when > datetime.now(timezone.utc):
                    continue
                if all((backup_dir / f"{db}_{stamp}.sqlite.gz{suffix}").stat().st_size > 0
                       for db in ("console", "paper") for suffix in ("", ".sha256")):
                    jobs["backup_utc"] = when.isoformat()
                    break
            except (OSError, ValueError):
                continue
    except OSError:
        pass
    run = jarvis_briefing.read_job_receipts(data_dir).get("offload", {})
    if run.get("status") in ("queued", "running", "stalled", "failed", "completed"):
        jobs["offload"] = run["status"].capitalize()
    elif run.get("overall_gatekeeper_verdict") in ("PASS", "HOLD_RESEARCH"):
        jobs["offload"] = "Report available"
    if "offload" in jobs:
        try:
            stamp = datetime.fromisoformat(run.get("generated_utc", ""))
            if stamp.tzinfo:
                jobs["offload_utc"] = stamp.astimezone(timezone.utc).isoformat()
        except (TypeError, ValueError, OverflowError):
            pass
    return jobs


def make_handler(path):
    store = console_store.TileStore(Path(path).with_name("console.sqlite"))
    try:
        store.initialize()
    except (sqlite3.Error, OSError):
        pass
    watchlist_sync = watchlist_service.WatchlistSync(store)
    connector_hub = external_connectors.ConnectorHub(store)
    briefing_svc = console_oracle.MorningBriefingService(store)
    login_limiter = auth_guard.RateLimiter(max_hits=5, window_seconds=300, lockout_seconds=900)
    ai_limiter = auth_guard.RateLimiter(max_hits=20, window_seconds=60)

    def _full_console_state():
        state = store.get_state()
        state["jobs"] = _dashboard_jobs(store.db_path.parent, Path(os.environ.get(
            "YM_CONSOLE_BACKUP_DIR", "/var/backups/trading-paper")))
        state["external"] = connector_hub.collect_live_snapshot()
        state["cloud_stack"] = _cloud_stack_status()
        state["fit_oracle"] = fit_oracle.FitOracle.status()
        state["auth_enabled"] = auth_guard.AuthGuard.is_enabled()
        return state

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(10.0)
            super().setup()

        def _client_ip(self):
            fwd = str(self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
            return fwd or (self.client_address[0] if self.client_address else "127.0.0.1")

        def _is_https(self):
            proto = str(self.headers.get("X-Forwarded-Proto") or "").strip().lower()
            return proto == "https" or bool(self.headers.get("Tailscale-User-Login"))

        def _send_bytes(self, status_code, content_type, body, extra_headers=None):
            self.send_response(status_code)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            for k, v in auth_guard.AuthGuard.security_headers().items():
                self.send_header(k, v)
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status_code, payload, extra_headers=None):
            self._send_bytes(status_code, "application/json; charset=utf-8", json.dumps(payload).encode(), extra_headers=extra_headers)

        def _require_auth(self, *, is_json=True):
            if auth_guard.AuthGuard.is_request_authenticated(self.headers):
                return True
            if is_json:
                self._send_json(401, {"ok": False, "error": "Authentication required"})
            else:
                next_p = self.path.split("?", 1)[0] or "/hub"
                self._send_bytes(401, "text/html; charset=utf-8", auth_guard.AuthGuard.render_login_html(next_path=next_p))
            return False

        def _read_raw_bytes(self, max_bytes=65536):
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                raise ValueError("Empty request body")
            if length > max_bytes:
                raise ValueError("Invalid request body size")
            self._body_read = True
            data = self.rfile.read(length)
            if len(data) != length:
                raise ValueError("Incomplete request body")
            return data

        def _read_raw_body(self, max_bytes=65536):
            return self._read_raw_bytes(max_bytes=max_bytes).decode("utf-8")

        def _read_json_body(self, max_bytes=65536):
            raw = self._read_raw_body(max_bytes=max_bytes)
            try:
                data = json.loads(raw)
            except ValueError as exc:
                raise ValueError("Invalid JSON request body") from exc
            if not isinstance(data, dict):
                raise ValueError("Expected JSON object")
            return data

        def do_GET(self):
            parts = self.path.split("?", 1)
            source = parts[0].removeprefix("/")
            query = parse_qs(parts[1]) if len(parts) > 1 else {}
            allowed = (
                "", "hub", "fit", "eod", "fixture", "forward-fixture", "historical-iex",
                "forward-iex", "research", "cohorts", "lab", "ops", "health",
                "summary", "console/state", "console/briefing", "console/fit/export", "console/fit/summary",
                "console/focus", "api/briefing/jarvis", "api/inbox", "api/replay",
            )
            asset = hub_ui.SANCTUM_ASSETS.get(source)
            if asset is not None:
                if not self._require_auth():
                    return
                filename, mime = asset
                try:
                    content = filename.read_bytes()
                except OSError:
                    return self.send_error(404)
                return self._send_bytes(200, mime, content)
            if source not in allowed:
                self.send_error(404)
                return
            json_gets = ("api/inbox", "api/briefing/jarvis", "api/replay", "console/state", "console/briefing", "console/fit/summary", "console/fit/export", "console/focus", "health", "summary")
            if not self._require_auth(is_json=(source in json_gets)):
                return
            content_type = "text/html; charset=utf-8"
            status_code = 200
            try:
                if source == "api/inbox":
                    try:
                        items = store.list_inbox_items(query.get("status", [None])[0],
                                                       query.get("include_archived") == ["1"])
                    except ValueError as exc:
                        return self._send_json(400, {"ok": False, "error": str(exc)})
                    counts = store.get_inbox_jarvis_snapshot()["counts"]
                    return self._send_json(200, {"ok": True, "items": items, "counts": counts})
                if source == "api/replay":
                    try:
                        days_arg = query.get("days", ["1"])[0]
                        date_arg = (query.get("date", [""])[0] or "").strip() or None
                        tz_arg = query.get("tz_offset_min", ["0"])[0]
                        jobs = _dashboard_jobs(
                            store.db_path.parent,
                            Path(os.environ.get("YM_CONSOLE_BACKUP_DIR", "/var/backups/trading-paper")),
                        )
                        payload = replay_timeline.build_replay(
                            store.db_path,
                            Path(path),
                            days=days_arg,
                            end_date=date_arg,
                            tz_offset_min=tz_arg,
                            jobs=jobs,
                        )
                    except ValueError as exc:
                        return self._send_json(400, {"ok": False, "error": str(exc)})
                    return self._send_json(200, payload)
                if source in ("hub", "fit"):
                    body = hub_ui.render_hub_html(
                        ops_report.collect_report(path),
                        console_state=_full_console_state(),
                        default_page="fit-dash" if source == "fit" else "home",
                    )
                elif source == "console/state":
                    self._send_json(200, _full_console_state())
                    return
                elif source == "console/focus":
                    self._send_json(200, {"ok": True, "focus": store.get_focus()})
                    return
                elif source in ("console/briefing", "api/briefing/jarvis"):
                    force = (query.get("force", ["0"])[0] or "0") in ("1", "true", "yes")
                    if force:
                        allowed_ai, retry = ai_limiter.allow(self._client_ip())
                        if not allowed_ai:
                            self._send_json(429, {"ok": False, "error": f"AI rate limit reached; retry in {retry}s"})
                            return
                    snapshot = store.get_inbox_jarvis_snapshot()
                    brief = briefing_svc.get_briefing(
                        ops_report.collect_report(path),
                        store.briefing_snapshot(),
                        inbox=snapshot, force=force, read_only=source == "api/briefing/jarvis" and not force,
                    )
                    if source == "api/briefing/jarvis":
                        # Attach private previews only after generation and cache writes.
                        active = [{"id": row["id"], "body": row["body"][:100]} for row in snapshot["items"]]
                        preview = {**active[0], "items": active} if active else None
                        triage = dict(brief["triage"])
                        triage["needs_call"] = [
                            {**call, "items": active} if call.get("action_id") == "review_inbox" else call
                            for call in triage["needs_call"]
                        ]
                        self._send_json(200, {"ok": True, "triage": triage, "inbox": preview, "briefing": brief["text"],
                                              "backend": brief["backend"], "headline": brief["headline"],
                                              "contexts": brief.get("contexts", {}),
                                              "footer": brief["footer"], "as_of_utc": brief["as_of_utc"]})
                    else:
                        self._send_json(200, {"ok": True, "briefing": brief})
                    return
                elif source == "console/fit/summary":
                    self._send_json(200, {
                        "ok": True,
                        "goals": store.get_fit_goals(),
                        "summary": store.get_fit_summary(),
                    })
                    return
                elif source == "console/fit/export":
                    fmt = (query.get("format", ["csv"])[0] or "csv").lower()
                    if fmt == "json":
                        self._send_json(200, {
                            "ok": True,
                            "fit_logs": store.list_fit_logs(limit=5000),
                            "fit_goals": store.get_fit_goals(),
                            "fit_summary": store.get_fit_summary(),
                        })
                        return
                    csv_bytes = store.export_fit_csv().encode("utf-8")
                    self._send_bytes(
                        200,
                        "text/csv; charset=utf-8",
                        csv_bytes,
                        extra_headers={"Content-Disposition": 'attachment; filename="ym-fit-logs.csv"'},
                    )
                    return
                elif source == "eod":
                    body = eod_report.render_eod_html(ops_report.collect_report(path))
                elif source == "research":
                    body = trading_research.page(Path(path).with_name("research.sqlite"))
                elif source == "cohorts":
                    body = paper_cohort.render_cohort_html(Path(path).with_name("cohort.sqlite"))
                elif source == "lab":
                    body = hypothesis_lab.render_lab_html(Path(path).with_name("lab.sqlite"))
                elif source == "ops":
                    body = ops_report.render_html(ops_report.collect_report(path))
                elif source == "health":
                    report = ops_report.collect_report(path)
                    status_code = 200 if report["status"] == "OK" else 503
                    self._send_json(status_code, report)
                    return
                elif source == "summary":
                    self._send_json(200, ops_report.collect_report(path))
                    return
                else:
                    body = dashboard(path, source or None)
            except sqlite3.Error:
                self.send_error(503, "Paper database unavailable")
                return
            self._send_bytes(status_code, content_type, body)

        def do_PATCH(self):
            self._body_read = False
            path = self.path.split("?", 1)[0]
            key = path.removeprefix("/api/inbox/")
            if key == path or not key.isascii() or not key.isdecimal() or len(key) > 19:
                self.send_error(404)
            else:
                self._write_inbox(int(key))
            if self.close_connection and not self._body_read:
                self._discard_small_body()

        def _write_inbox(self, item_id=None):
            if not self._require_auth():
                return
            if not auth_guard.AuthGuard.is_same_origin(self.headers):
                return self._send_json(403, {"ok": False, "error": "Cross-origin request blocked"})
            try:
                data = self._read_json_body()
                if item_id is None:
                    item = store.create_inbox_item(data.get("body"), data.get("title", ""),
                                                   data.get("source", "console"))
                else:
                    status = data.get("status")
                    until = data.get("snoozed_until")
                    if status == "snoozed" and until is None:
                        minutes = data.get("snooze_minutes", 60)
                        if type(minutes) is not int or minutes <= 0:
                            raise ValueError("Invalid snooze duration")
                        until = (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()
                    item = store.update_inbox_item_status(item_id, status, until)
                self._send_json(201 if item_id is None else 200, {"ok": True, "item": item})
            except (ValueError, OverflowError):
                self._send_json(400, {"ok": False, "error": "Invalid inbox fields"})
            except LookupError:
                self._send_json(404, {"ok": False, "error": "Inbox item not found"})
            except sqlite3.Error:
                self._send_json(503, {"ok": False, "error": "Inbox unavailable"})

        def do_POST(self):
            self._body_read = False
            self._handle_post()
            if self.close_connection and not self._body_read:
                self._discard_small_body()

        def _discard_small_body(self):
            # Closing a socket with pending input can reset it on Windows and
            # erase a valid 401/403 response. Never parse rejected input or
            # wait for a large upload. The reply has already been sent.
            try:
                remaining = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return
            if not 0 < remaining <= 65536:
                return
            deadline = time.monotonic() + 0.25
            try:
                while remaining:
                    timeout = deadline - time.monotonic()
                    if timeout <= 0:
                        break
                    self.connection.settimeout(timeout)
                    chunk = self.rfile.read1(remaining)
                    if not chunk:
                        break
                    remaining -= len(chunk)
            except OSError:
                # Timeout or peer disconnect after the response.
                return

        def _handle_post(self):
            source = self.path.split("?", 1)[0].removeprefix("/")
            if source == "api/inbox":
                return self._write_inbox()
            allowed_posts = (
                "auth/login", "auth/logout",
                "console/tiles", "console/tiles/delete",
                "console/watchlist", "console/watchlist/delete", "console/watchlist/refresh",
                "console/external/refresh", "console/ask", "console/device/heartbeat",
                "console/focus",
                "console/fit", "console/fit/update", "console/fit/delete",
                "console/fit/goals", "console/fit/import", "console/fit/ask", "console/fit/parse",
            )
            if source not in allowed_posts:
                self.send_error(404)
                return
            if not auth_guard.AuthGuard.is_same_origin(self.headers):
                self._send_json(403, {"ok": False, "error": "Cross-origin POST blocked"})
                return
            if source == "auth/login":
                ip = self._client_ip()
                ok_rate, retry = login_limiter.allow(ip, record=False)
                if not ok_rate:
                    self._send_json(429, {"ok": False, "error": f"Too many login attempts; retry in {retry}s"})
                    return
                try:
                    payload = self._read_json_body(max_bytes=4096)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                if auth_guard.AuthGuard.verify_token(payload.get("token", "")):
                    login_limiter.reset(ip)
                    cookie = auth_guard.AuthGuard.mint_session_cookie(secure=self._is_https())
                    hdrs = {"Set-Cookie": cookie} if cookie else None
                    self._send_json(200, {"ok": True}, extra_headers=hdrs)
                else:
                    login_limiter.allow(ip, record=True)
                    self._send_json(401, {"ok": False, "error": "Invalid passphrase"})
                return
            if source == "auth/logout":
                self._send_json(200, {"ok": True}, extra_headers={"Set-Cookie": auth_guard.AuthGuard.clear_session_cookie()})
                return
            if source == "console/device/heartbeat":
                scoped_device_id = ""
                if not auth_guard.AuthGuard.is_request_authenticated(self.headers):
                    scoped_device_id = auth_guard.AuthGuard.match_device_token(
                        auth_guard.AuthGuard.bearer_token(self.headers)
                    )
                    if not scoped_device_id:
                        self._send_json(401, {"ok": False, "error": "Authentication required"})
                        return
                try:
                    payload = self._read_json_body()
                    if scoped_device_id:
                        req_dev_id = console_store._slugify(
                            str(payload.get("device_id") or payload.get("hostname") or "device")
                        )[:40]
                        if req_dev_id != scoped_device_id:
                            self._send_json(403, {"ok": False, "error": "Device token does not match device_id"})
                            return
                    self._send_json(200, store.sync_device_heartbeat(payload))
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except (sqlite3.Error, OSError) as exc:
                    self._send_json(503, {"ok": False, "error": str(exc)})
                return
            if not self._require_auth(is_json=True):
                return
            if source in ("console/ask", "console/fit/ask", "console/fit/parse"):
                ok_ai, retry = ai_limiter.allow(self._client_ip())
                if not ok_ai:
                    self._send_json(429, {"ok": False, "error": f"AI rate limit reached; retry in {retry}s"})
                    return
            try:
                if source == "console/watchlist/refresh":
                    payload = {}
                elif source == "console/fit/import":
                    ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                    if ctype in ("application/zip", "application/x-zip-compressed", "application/octet-stream"):
                        payload = {"format": "whoop_zip", "content": self._read_raw_bytes(max_bytes=4194304)}
                    elif ctype in ("text/csv", "text/plain", "application/xml", "text/xml"):
                        payload = {"format": "auto", "content": self._read_raw_body(max_bytes=4194304)}
                    else:
                        payload = self._read_json_body(max_bytes=4194304)
                elif source in ("console/fit/ask", "console/ask"):
                    payload = self._read_json_body(max_bytes=524288)
                elif source == "console/fit/parse":
                    payload = self._read_json_body(max_bytes=1572864)
                else:
                    payload = self._read_json_body()
                if source == "console/tiles":
                    saved = store.upsert_tile(payload)
                    self._send_json(200, {"ok": True, "tile": saved, "state": _full_console_state()})
                elif source == "console/tiles/delete":
                    tid = str(payload.get("tile_id") or payload.get("id") or "").strip()
                    if not tid:
                        raise ValueError("tile_id is required")
                    deleted = store.delete_tile(tid)
                    if not deleted:
                        raise ValueError("Tile not found")
                    self._send_json(200, {"ok": True, "state": _full_console_state()})
                elif source == "console/watchlist":
                    sym = store.add_watchlist_symbol(payload.get("symbol", ""), payload.get("label", ""))
                    watchlist_sync.refresh(symbols=[sym], force=True)
                    self._send_json(200, {"ok": True, "symbol": sym, "state": _full_console_state()})
                elif source == "console/watchlist/delete":
                    deleted = store.remove_watchlist_symbol(payload.get("symbol", ""))
                    self._send_json(200, {"ok": deleted, "state": _full_console_state()})
                elif source == "console/watchlist/refresh":
                    watchlist_sync.refresh(force=True)
                    self._send_json(200, {"ok": True, "state": _full_console_state()})
                elif source == "console/external/refresh":
                    src = payload.get("source", "")
                    if src == "all":
                        connector_hub.refresh_source("github", target=payload.get("github_target", "yale-morrow"))
                        connector_hub.refresh_source("sports", league=payload.get("league", "nba"))
                        connector_hub.refresh_source("zyte")
                    elif src == "zyte":
                        connector_hub.refresh_source(src)
                    else:
                        connector_hub.refresh_source(
                            src,
                            target=payload.get("target", "yale-morrow"),
                            league=payload.get("league", "nba"),
                        )
                    self._send_json(200, {"ok": True, "state": _full_console_state()})
                elif source == "console/focus":
                    self._send_json(200, {"ok": True, "focus": store.set_focus(payload)})
                elif source == "console/device/heartbeat":
                    self._send_json(200, store.sync_device_heartbeat(payload))
                elif source == "console/fit":
                    log_id = store.add_fit_log(payload)
                    self._send_json(200, {"ok": True, "id": log_id, "state": _full_console_state()})
                elif source == "console/fit/update":
                    entry = store.update_fit_log(payload.get("id"), payload)
                    self._send_json(200, {"ok": True, "entry": entry, "state": _full_console_state()})
                elif source == "console/fit/goals":
                    goals = store.save_fit_goals(payload)
                    self._send_json(200, {"ok": True, "goals": goals, "state": _full_console_state()})
                elif source == "console/fit/import":
                    result = store.import_fit_entries(
                        fmt=payload.get("format", "auto"),
                        content=payload.get("content", ""),
                        entries=payload.get("entries"),
                    )
                    self._send_json(200, {"ok": True, **result, "state": _full_console_state()})
                elif source == "console/fit/ask":
                    raw_ids = payload.get("selected_ids") or []
                    if not isinstance(raw_ids, list):
                        raise ValueError("selected_ids must be a list")
                    filter_ctx = payload.get("filter_context") or {}
                    scope_mode = str(filter_ctx.get("scope_mode") or "").lower()
                    id_set = set()
                    for x in raw_ids[:fit_oracle.FitOracle.MAX_STATS_ROWS]:
                        try:
                            id_set.add(int(x))
                        except (TypeError, ValueError):
                            continue
                    all_rows = store.list_fit_logs(limit=2500)
                    if id_set:
                        sel_rows = [r for r in all_rows if r.get("id") in id_set]
                    elif scope_mode == "all":
                        sel_rows = all_rows
                    else:
                        sel_rows = []
                    res = fit_oracle.FitOracle.analyze(
                        question=payload.get("question", ""),
                        selected_rows=sel_rows,
                        all_rows=all_rows,
                        selection_text=payload.get("selection_text", ""),
                        filter_context=filter_ctx,
                        summary=store.get_fit_summary(),
                        goals=store.get_fit_goals(),
                    )
                    self._send_json(200, res)
                elif source == "console/ask":
                    raw_rows = payload.get("selected_rows")
                    if raw_rows is not None and not isinstance(raw_rows, list):
                        raise ValueError("selected_rows must be a list")
                    res = console_oracle.ConsoleOracle.analyze(
                        scope=payload.get("scope", "home"),
                        question=payload.get("question", ""),
                        report=ops_report.collect_report(path),
                        console_state=_full_console_state(),
                        selected_rows=raw_rows,
                        selection_text=payload.get("selection_text", ""),
                        filter_context=payload.get("filter_context") or {},
                    )
                    self._send_json(200, res)
                elif source == "console/fit/parse":
                    res = console_oracle.QuickLogParser.parse(
                        text=payload.get("text", ""),
                        image_b64=payload.get("image_b64", ""),
                        image_mime=payload.get("image_mime", "image/jpeg"),
                    )
                    self._send_json(200, res)
                else:
                    deleted = store.delete_fit_log(payload.get("id"))
                    self._send_json(200, {"ok": deleted, "state": _full_console_state()})
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except (sqlite3.Error, OSError) as exc:
                self._send_json(503, {"ok": False, "error": str(exc)})

    return Handler


def _start_auto_sync(path, interval_seconds=55):
    store = console_store.TileStore(Path(path).with_name("console.sqlite"))
    watchlist_sync = watchlist_service.WatchlistSync(store)
    connector_hub = external_connectors.ConnectorHub(store)
    briefing_svc = console_oracle.MorningBriefingService(store)

    def _loop():
        while True:
            try:
                watchlist_sync.refresh()
                connector_hub.refresh_stale()
                briefing_svc.refresh_if_stale(
                    lambda: ops_report.collect_report(path),
                    store.briefing_snapshot,
                )
            except Exception:
                pass
            time.sleep(interval_seconds)

    thread = threading.Thread(target=_loop, name="ym-console-autosync", daemon=True)
    thread.start()
    return thread


class DashboardServer(ThreadingHTTPServer):
    # Each open dashboard can request several same-origin assets and APIs together.
    request_queue_size = 32


def serve(path, port):
    _start_auto_sync(path)
    DashboardServer(("127.0.0.1", port), make_handler(path)).serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("fixture", "historical", "scheduled", "web"))
    parser.add_argument("database")
    parser.add_argument("--port", type=int, default=8817)
    parser.add_argument("--fixture-clock", type=datetime.fromisoformat)
    args = parser.parse_args()
    if args.mode == "web":
        serve(args.database, args.port)
    elif args.mode == "scheduled":
        sys.exit(scheduled(args.database, args.fixture_clock))
    elif args.mode == "historical":
        sys.exit(historical(args.database))
    else:
        sys.exit(run(args.database, args.mode))
