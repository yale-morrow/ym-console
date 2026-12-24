"""Collect public research feeds into a durable review queue."""
import argparse
import research_history
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from html import escape
import json
import math
import re
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

SOURCES = {
    "arXiv quantitative finance": "https://rss.arxiv.org/rss/q-fin",
    "LEAN releases": "https://github.com/QuantConnect/Lean/releases.atom",
    "TradingAgents releases": "https://github.com/TauricResearch/TradingAgents/releases.atom",
    "SEC press releases": "https://www.sec.gov/news/pressreleases.rss",
    "Federal Reserve releases": "https://www.federalreserve.gov/feeds/press_all.xml",
    "FDA press releases": "https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/press-releases/rss.xml",
}
USASPENDING_RECIPIENTS = {
    "PALANTIR": "PLTR",
    "ROCKET LAB": "RKLB",
    "ORACLE": "ORCL",
    "MICROSOFT": "MSFT",
    "GOOGLE": "GOOG",
    "NVIDIA": "NVDA",
    "ADVANCED MICRO DEVICES": "AMD",
}
WATCHLIST = ("MSFT", "LLY", "GOOG", "MRVL", "AMD", "SOLS", "KORU", "MKOR", "FLKR",
             "EWY", "VST", "PLTR", "S", "GME", "RKLB", "ORCL", "NVDA", "COST", "MU")
PAPER_SYMBOLS = ("SPY",)
HOLDINGS_SNAPSHOT = ("APLD", "S")
RECENT_SALES = {"NVDA": "2026-11-10", "VTI": "2026-10-28"}


def tracked_symbols(db, today):
    db.execute("""CREATE TABLE IF NOT EXISTS tracked_symbols (
        symbol TEXT NOT NULL, reason TEXT NOT NULL, expires TEXT,
        PRIMARY KEY(symbol, reason)
    )""")
    entries = [(symbol, reason, None) for reason, symbols in
               (("watchlist", WATCHLIST), ("paper", PAPER_SYMBOLS),
                ("holdings snapshot", HOLDINGS_SNAPSHOT)) for symbol in symbols]
    entries.extend((symbol, "recent sale",
                    (datetime.fromisoformat(sold).date() + timedelta(days=45)).isoformat())
                   for symbol, sold in RECENT_SALES.items())
    with db:
        db.executemany("INSERT OR REPLACE INTO tracked_symbols VALUES (?, ?, ?)", entries)
    return tuple(row[0] for row in db.execute(
        "SELECT DISTINCT symbol FROM tracked_symbols WHERE expires IS NULL OR expires>=? ORDER BY symbol",
        (today.isoformat(),)))


def sync_news(path, request):
    now = datetime.now(timezone.utc)
    stories, moves, story_ids = {}, {}, {}
    with closing(sqlite3.connect(path, timeout=15)) as db:
        research_history.initialize(db)
        tracked = tracked_symbols(db, now.date())
        params = {"symbols": ",".join(tracked), "limit": 50, "sort": "desc",
                  "start": (now - timedelta(days=7)).isoformat(), "end": now.isoformat()}
        db.execute("""CREATE TABLE IF NOT EXISTS market_news (
            id INTEGER PRIMARY KEY CHECK(id=1), checked TEXT, last_success TEXT,
            error TEXT, payload TEXT
        )""")
        try:
            for _ in range(5):
                result = request("data", "/v1beta1/news", params)
                if not isinstance(result, dict) or not isinstance(result.get("news"), list):
                    raise ValueError("Invalid news response")
                for story in result["news"]:
                    if not isinstance(story, dict):
                        raise ValueError("Invalid news story entry")
                    symbols = [symbol for symbol in tracked if symbol in story["symbols"]]
                    url = story["url"]
                    if symbols and urlsplit(url).scheme == "https" and urlsplit(url).hostname:
                        created_dt = datetime.fromisoformat(story["created_at"])
                        if created_dt.tzinfo is None:
                            raise ValueError("News timestamp must include a time zone")
                        published = created_dt.astimezone(timezone.utc)
                        story_ids[url] = story.get("id")
                        stories[url] = (published.isoformat(), story["source"], story["headline"], url, symbols)
                token = result.get("next_page_token")
                if not token or token == params.get("page_token"):
                    break
                params["page_token"] = token
            snapshots = request("data", "/v2/stocks/snapshots",
                                {"symbols": ",".join(tracked), "feed": "iex"})
            if not isinstance(snapshots, dict):
                raise ValueError("Invalid snapshots response")
            for symbol in tracked:
                snapshot = snapshots.get(symbol)
                if snapshot is None:
                    continue
                if not isinstance(snapshot, dict):
                    raise ValueError(f"Invalid snapshot for {symbol}")
                current = snapshot.get("dailyBar") or {}
                previous = snapshot.get("prevDailyBar") or {}
                if not isinstance(current, dict) or not isinstance(previous, dict):
                    raise ValueError(f"Invalid bar payload for {symbol}")
                cur_raw = current.get("c")
                prev_raw = previous.get("c")
                if cur_raw is not None and prev_raw is not None:
                    cur_c = float(cur_raw)
                    prev_c = float(prev_raw)
                    if not (math.isfinite(cur_c) and math.isfinite(prev_c) and cur_c > 0 and prev_c > 0):
                        raise ValueError(f"Invalid bar close price for {symbol}")
                    cur_t = str(current.get("t") or "")
                    prev_t = str(previous.get("t") or "")
                    if cur_t and prev_t and cur_t > prev_t:
                        moves[symbol] = (100 * (cur_c / prev_c - 1), cur_t[:10])
            latest = sorted(stories.values(), reverse=True)[:50]
            stamp = now.isoformat()
            with db:
                db.execute("INSERT OR IGNORE INTO research_capture_v1 VALUES (?, ?)",
                           ("Alpaca news", stamp))
                for published, publisher, title, url, symbols in stories.values():
                    research_history.record(db, "Alpaca news", url, publisher, title,
                                            published, stamp, symbols, story_ids[url])
                db.execute("INSERT OR REPLACE INTO market_news VALUES (1, ?, ?, NULL, ?)",
                           (stamp, stamp, json.dumps([latest, moves])))
            print(f"Watchlist news: {len(latest)} articles, {len(moves)} IEX moves", flush=True)
        except (OSError, ValueError, KeyError, TypeError) as error:
            with db:
                db.execute("""INSERT INTO market_news VALUES (1, ?, NULL, ?, NULL)
                    ON CONFLICT(id) DO UPDATE SET checked=excluded.checked,error=excluded.error""",
                           (now.isoformat(), str(error)))
            print(f"Watchlist news: {error}", flush=True)


def fetch(url):
    request = Request(url, headers={"User-Agent": "TradingResearch/1.0 (public feed monitor)"})
    with urlopen(request, timeout=15) as response:
        body = response.read(2_000_001)
    if len(body) > 2_000_000:
        raise ValueError("Feed exceeds the response size limit")
    root = ElementTree.fromstring(body)
    entries = root.findall("./channel/item") + root.findall("./{*}entry")
    if root.tag not in {"rss", "{http://www.w3.org/2005/Atom}feed"}:
        raise ValueError("Unrecognized feed format")
    findings = []
    for entry in entries:
        link = entry.find("{*}link")
        if link is None:
            continue
        url = (link.get("href") or link.text or "").strip()
        if url.startswith("http://www.fda.gov/"):
            url = "https://" + url.removeprefix("http://")
        title = (entry.findtext("{*}title") or "").strip()
        published = entry.findtext("{*}published") or entry.findtext("pubDate") or ""
        if title and urlsplit(url).scheme == "https" and urlsplit(url).hostname:
            findings.append((url, title, published))
    if entries and not findings:
        raise ValueError("Feed entries have no usable links and titles")
    return findings


def check(path, sources=SOURCES, reader=fetch):
    def inspect(item):
        name, url = item
        try:
            return name, reader(url), None
        except (OSError, ValueError, ElementTree.ParseError) as error:
            return name, [], str(error)

    failures = 0
    with closing(sqlite3.connect(path, timeout=15)) as db, ThreadPoolExecutor(max_workers=2) as workers:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS checks (
                source TEXT PRIMARY KEY, checked TEXT NOT NULL, last_success TEXT,
                error TEXT, entries INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS findings (
                url TEXT PRIMARY KEY, source TEXT NOT NULL, title TEXT NOT NULL,
                published TEXT NOT NULL, discovered TEXT NOT NULL
            );
        """)
        with db:
            research_history.migrate(db)
        for source, findings, error in workers.map(inspect, sources.items()):
            stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            with db:
                previous = db.total_changes
                db.executemany("INSERT OR IGNORE INTO findings VALUES (?, ?, ?, ?, ?)",
                               [(url, source, title, published, stamp) for url, title, published in findings])
                added = db.total_changes - previous
                for url, title, published in findings:
                    research_history.record(db, source, url, source, title, published, stamp)
                db.execute("""INSERT INTO checks VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(source) DO UPDATE SET checked=excluded.checked,
                    last_success=coalesce(excluded.last_success,checks.last_success),
                    error=excluded.error, entries=excluded.entries""",
                           (source, stamp, stamp if error is None else None, error, len(findings)))
            failures += int(error is not None)
            print(f"{source}: {error if error else f'{len(findings)} seen, {added} new'}", flush=True)
    return int(failures == len(sources))


def sync_usaspending(path, now=None):
    """Fetch recent federal contract awards from USAspending.gov for tracked issuers."""
    now = now or datetime.now(timezone.utc)
    start_day = (now.date() - timedelta(days=30)).isoformat()
    end_day = now.date().isoformat()
    payload = {
        "fields": ["Award ID", "Recipient Name", "Award Amount", "Start Date", "Description"],
        "filters": {
            "award_type_codes": ["A", "B", "C", "D"],
            "recipient_search_text": list(USASPENDING_RECIPIENTS.keys()),
            "time_period": [{"start_date": start_day, "end_date": end_day}],
        },
        "limit": 25,
        "page": 1,
    }
    stamp = now.isoformat(timespec="seconds")
    added = 0
    error = None
    validated_rows = []
    try:
        req = Request(
            "https://api.usaspending.gov/api/v2/search/spending_by_award/",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "User-Agent": "TradingResearch/1.0"},
        )
        with urlopen(req, timeout=15) as resp:
            decoded = json.loads(resp.read(1_000_000).decode("utf-8"))
        if not isinstance(decoded, dict) or not isinstance(decoded.get("results"), list):
            raise ValueError("Invalid USAspending payload")
        raw_results = decoded["results"]
        for row in raw_results:
            if not isinstance(row, dict):
                raise ValueError("Invalid USAspending award row")
            raw_amt = row.get("Award Amount")
            amt = float(0 if raw_amt is None else raw_amt)
            if not math.isfinite(amt):
                raise ValueError("Non-finite USAspending Award Amount")
            recip = str(row.get("Recipient Name") or "").upper()
            syms = [sym for key, sym in USASPENDING_RECIPIENTS.items() if key in recip]
            award_id = str(row.get("Award ID") or "").strip()
            if not syms or not award_id:
                continue
            desc = str(row.get("Description") or "Federal contract award").strip()[:120]
            title = f"{syms[0]} federal award ${amt:,.0f}: {desc}"
            url = f"https://www.usaspending.gov/search/?hash={award_id}"
            raw_start = str(row.get("Start Date") or "").strip()
            pub = f"{raw_start}T12:00:00+00:00" if raw_start else None
            validated_rows.append((url, title, pub, syms, award_id))
    except (OSError, ValueError, TypeError) as exc:
        error = str(exc)
        validated_rows = []
        raw_results = []

    with closing(sqlite3.connect(path, timeout=15)) as db, db:
        research_history.initialize(db)
        db.execute("""CREATE TABLE IF NOT EXISTS checks (
            source TEXT PRIMARY KEY, checked TEXT NOT NULL, last_success TEXT,
            error TEXT, entries INTEGER NOT NULL
        )""")
        if error is None:
            for url, title, pub, syms, award_id in validated_rows:
                if research_history.record(db, "USAspending contracts", url, "USAspending.gov", title, pub, stamp, syms, award_id):
                    added += 1
        db.execute(
            """INSERT INTO checks VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(source) DO UPDATE SET checked=excluded.checked,
               last_success=coalesce(excluded.last_success, checks.last_success),
               error=excluded.error, entries=excluded.entries""",
            ("USAspending contracts", stamp, stamp if error is None else None, error, len(raw_results)),
        )
    print(f"USAspending contracts: {error if error else f'{len(raw_results)} seen, {added} new'}", flush=True)
    return 1 if error else 0


def watchlist_highlights(groups, tracker):
    tracked = dict(tracker)
    highlights = []
    for group in groups:
        matches = set()
        for _, _, _, _, title, _, symbols in group:
            cashtags = re.findall(r"(?<![\w$])\$([A-Z][A-Z0-9]*(?:[.-][A-Z0-9]+)?)\b", title)
            matches.update(tracked.keys() & (set(symbols) | set(cashtags)))
        if matches:
            highlights.append((group[0], [(symbol, tracked[symbol]) for symbol in sorted(matches)]))
    return highlights


def page(path):
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        has_history = db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='research_items_v1'"
        ).fetchone()
        groups = research_history.ranked(db, datetime.now(timezone.utc)) if has_history else []
        capture = db.execute(
            "SELECT started FROM research_capture_v1 WHERE delivery='Alpaca news'"
        ).fetchone() if has_history else None
        has_checks = db.execute("SELECT 1 FROM sqlite_master WHERE name='checks'").fetchone()
        checks = db.execute("SELECT * FROM checks ORDER BY source").fetchall() if has_checks else []
        has_news = db.execute("SELECT 1 FROM sqlite_master WHERE name='market_news'").fetchone()
        news = db.execute("SELECT last_success,error,payload FROM market_news").fetchone() if has_news else None
        has_tracker = db.execute("SELECT 1 FROM sqlite_master WHERE name='tracked_symbols'").fetchone()
        tracker = db.execute("""SELECT symbol,group_concat(reason, ', ') FROM tracked_symbols
            WHERE expires IS NULL OR expires>=? GROUP BY symbol ORDER BY symbol""",
            (datetime.now(timezone.utc).date().isoformat(),)).fetchall() if has_tracker else []
    parts = ["<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>",
             "<title>Trading research</title><style>body{font:16px system-ui;max-width:52rem;margin:2rem auto;padding:0 1rem;color:#192e39;background:#f5f6ef}a{color:#174f72}article{padding:1rem 1.25rem;margin:.75rem 0;background:#fff;border-left:3px solid #88a3b2;border-radius:.4rem}article h2{font-size:1.15rem;margin:.35rem 0 .6rem}small{display:block;color:#465b67}span{display:inline-block;border-radius:1rem;padding:.25rem .65rem;margin:.15rem;background:#eef0f3}span.up{background:#e3f3e9;color:#155339}span.down{background:#f8e9e4;color:#842f27}summary{cursor:pointer}</style>",
             "<main><nav><a href='/'>SPY paper</a> · <a href='/cohorts'>Cohorts</a> · <a href='/lab'>Hypothesis lab</a> · <a href='/ops'>Ops status</a></nav><h1>Trading research</h1>",
             "<p>Moves compare the latest IEX daily bar with the previous bar.</p>"]
    last_success, error, payload = news or (None, None, None)
    if error:
        parts.append(f"<p>Update failed · {escape(error)}</p>")
    if last_success:
        parts.append(f"<small>Last updated {escape(last_success[:16].replace('T', ' '))} UTC</small>")
    if capture:
        parts.append(f"<small>Durable news capture started {escape(capture[0])}</small>")
    stories, moves = json.loads(payload) if payload else ([], {})
    if not stories:
        parts.append("<p>No watchlist articles available.</p>")
    if not groups:
        groups_for_highlights = [
            [(None, published, "Alpaca news", publisher, title, url, symbols)]
            for published, publisher, title, url, symbols in stories
        ]
    else:
        groups_for_highlights = groups
    parts.append("<section><h2>Watchlist highlights</h2>")
    highlights = watchlist_highlights(groups_for_highlights, tracker)
    if not highlights:
        parts.append("<p>No research matches your current tracked symbols.</p>")
    for (_, _, _, publisher, title, url, _), matches in highlights[:10]:
        parts.append(f'<article><h2><a href="{escape(url)}">{escape(title)}</a></h2>'
                     f'<small>{escape(publisher or "Unknown publisher")}</small>')
        for symbol, reason in matches:
            parts.append(f"<span>{escape(symbol)} · {escape(reason)}</span>")
        parts.append("</article>")
    parts.append("</section>")
    for label, select in (
        ("Ranked market research", lambda score: score[1] == "Market" and score[0] != "Unverified"),
        ("Methodology and software", lambda score: score[1] != "Market" and score[0] != "Unverified"),
        ("Unverified items", lambda score: score[0] == "Unverified"),
    ):
        if not groups:
            break
        parts.append(f"<h2>{label}</h2>")
        selected = [group for group in groups if select(group[0][0])]
        if not selected:
            parts.append("<p>No items.</p>")
        for group in selected[:20]:
            score, published, delivery, publisher, title, url, symbols = group[0]
            credibility, _, relevance, materiality, timeliness, reason = score
            parts.append(f'<article><h2><a href="{escape(url)}">{escape(title)}</a></h2>'
                         f'<small>{escape(publisher or "Unknown publisher")} · {escape(delivery)} · '
                         f'{escape(published or "Publication time unknown")}</small>'
                         f'<p>{credibility} · Importance {relevance + materiality + timeliness}/6 · '
                         f'Relevance {relevance}/2 · Materiality {materiality}/2 · Timeliness {timeliness}/2</p>'
                         f'<small>{escape(reason)} · Independent confirmation and conflicts not assessed.</small>')
            for _, _, _, other_publisher, other_title, other_url, _ in group[1:]:
                parts.append(f'<small>Related copy from {escape(other_publisher)} · '
                             f'<a href="{escape(other_url)}">{escape(other_title)}</a></small>')
            for symbol in symbols:
                move = moves.get(symbol)
                label = f"{move[0]:+.2f}% · {move[1]}" if move else "Move unavailable"
                parts.append(f"<span>{escape(symbol)} {escape(label)}</span>")
            parts.append("</article>")
    for published, source, title, url, symbols in stories if not groups else ():
        parts.append(f'<article><small>{escape(source)} · {escape(published[:16].replace("T", " "))} UTC</small>'
                     f'<h2><a href="{escape(url)}">{escape(title)}</a></h2>')
        for symbol in symbols:
            move = moves.get(symbol)
            direction = ("up" if move[0] > 0 else "down" if move[0] < 0 else "") if move else ""
            label = f"{move[0]:+.2f}% · {move[1]}" if move else "Move unavailable"
            parts.append(f'<span class="{direction}">{escape(symbol)} {escape(label)}</span>')
        parts.append("</article>")
    parts.append("<details><summary>Source coverage</summary><ul>")
    for source, checked, success, error, entries in checks:
        status = error or f"{entries} feed entries"
        parts.append(f"<li>{escape(source)} · {escape(status)}<small>Checked {escape(checked)}. Last success {escape(success or 'pending')}.</small></li>")
    parts.append("</ul></details><details><summary>Tracked symbols</summary><ul>")
    for symbol, reasons in tracker:
        parts.append(f"<li>{escape(symbol)} · {escape(reasons)}</li>")
    return ("".join(parts) + "</ul></details></main></html>").encode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database")
    database = parser.parse_args().database
    from trading_paper import alpaca_request
    import ai_signals
    import sec_edgar
    status = check(database)
    sync_news(database, alpaca_request)
    sync_usaspending(database)
    with closing(sqlite3.connect(database, timeout=15)) as db:
        tracked = tracked_symbols(db, datetime.now(timezone.utc).date())
    sec_edgar.sync_filings(database, tracked)
    sig_res = ai_signals.extract_pending_signals(database, limit=100)
    print(f"AI signals ({sig_res['backend']}): {sig_res['inserted']} new", flush=True)
    raise SystemExit(status)
