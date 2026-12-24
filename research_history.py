"""Durable research provenance and deterministic review ranking."""

import json
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

VERSION = 1
TRUST = {"Primary": 3, "Reported": 2, "Preliminary": 1, "Unverified": 0}
MATERIAL = re.compile(r"\b(earnings|guidance|merger|acquisition|recall|bankruptcy|fraud|dividend|rate decision|results of operations|material definitive agreement|regulation fd|non-reliance|impairments|10-k|10-q)\b", re.I)
TRACKING_KEYS = {"fbclid", "gclid"}


def utc_date(value):
    try:
        try:
            stamp = datetime.fromisoformat(value)
        except ValueError:
            stamp = parsedate_to_datetime(value)
        if stamp.tzinfo is not None:
            return stamp.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def canonical_url(url):
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in TRACKING_KEYS]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path,
                       urlencode(sorted(query)), ""))


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS research_items_v1 (
        delivery TEXT NOT NULL, item_key TEXT NOT NULL, upstream_id TEXT,
        url TEXT NOT NULL, publisher TEXT NOT NULL, title TEXT NOT NULL,
        published TEXT, first_seen TEXT NOT NULL, symbols TEXT NOT NULL,
        PRIMARY KEY(delivery, item_key)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS research_assessments_v1 (
        delivery TEXT NOT NULL, item_key TEXT NOT NULL, rule_version INTEGER NOT NULL,
        assessed_at TEXT NOT NULL, credibility TEXT NOT NULL, category TEXT NOT NULL,
        relevance INTEGER NOT NULL, materiality INTEGER NOT NULL, timeliness INTEGER NOT NULL,
        reason TEXT NOT NULL, independent_confirmation TEXT NOT NULL, conflicts TEXT NOT NULL,
        PRIMARY KEY(delivery, item_key, rule_version)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS research_capture_v1 (
        delivery TEXT PRIMARY KEY, started TEXT NOT NULL
    )""")


def assessment(delivery, publisher, title, url, symbols, published, as_of):
    host = urlsplit(url).hostname or ""
    category = "Market"
    if delivery == "arXiv quantitative finance":
        credibility, category = "Preliminary", "Methodology"
    elif delivery.endswith(" releases"):
        credibility, category = "Primary", "Software"
    elif delivery in ("SEC press releases", "SEC EDGAR filings") and (host == "sec.gov" or host.endswith(".sec.gov")):
        credibility = "Primary"
    elif host in ("www.federalreserve.gov", "www.fda.gov", "www.usaspending.gov", "api.usaspending.gov"):
        credibility = "Primary"
    else:
        credibility = "Reported" if delivery == "Alpaca news" and publisher.strip() else "Unverified"
    relevance = 2 if "SPY" in symbols else int(bool(symbols))
    materiality = 2 if MATERIAL.search(title) else int(category == "Market" and bool(symbols))
    age = (as_of - published).total_seconds() if published else None
    timeliness = 2 if age is not None and 0 <= age <= 86400 else int(
        age is not None and 0 <= age <= 7 * 86400)
    reason = (
        f"{'SPY' if relevance == 2 else 'Tracked symbol' if relevance else 'No linked symbol'}; "
        f"{'material event keyword' if materiality == 2 else 'market coverage' if materiality else 'no material event identified'}; "
        f"{'within 24 hours' if timeliness == 2 else 'within 7 days' if timeliness else 'older or publication time unavailable'}"
    )
    return credibility, category, relevance, materiality, timeliness, reason


def record(db, delivery, url, publisher, title, published, seen, symbols=(), upstream_id=None):
    observed = utc_date(seen)
    if observed is None:
        raise ValueError("Research observation timestamp must include a time zone")
    publication = utc_date(published)
    key = canonical_url(url)
    upstream_id = str(upstream_id) if upstream_id is not None else None
    if upstream_id:
        existing = db.execute(
            "SELECT item_key FROM research_items_v1 WHERE delivery=? AND upstream_id=?",
            (delivery, upstream_id),
        ).fetchone()
        if existing:
            key = existing[0]
    already_present = db.execute(
        "SELECT 1 FROM research_items_v1 WHERE delivery=? AND item_key=?",
        (delivery, key),
    ).fetchone() is not None
    db.execute("""INSERT INTO research_items_v1 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(delivery, item_key) DO UPDATE SET
            upstream_id=coalesce(excluded.upstream_id,research_items_v1.upstream_id),
            first_seen=min(excluded.first_seen,research_items_v1.first_seen)""",
        (delivery, key, upstream_id, url, publisher, title,
         publication.isoformat() if publication else None, observed.isoformat(), json.dumps(sorted(symbols))))
    db.execute("""INSERT OR IGNORE INTO research_assessments_v1
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (delivery, key, VERSION, observed.isoformat(),
         *assessment(delivery, publisher, title, url, symbols, publication, observed),
         "Not assessed", "Not assessed"))
    return not already_present


def migrate(db):
    initialize(db)
    marker = "Legacy research import"
    if db.execute("SELECT 1 FROM research_capture_v1 WHERE delivery=?", (marker,)).fetchone():
        return
    for delivery, url, title, published, seen in db.execute(
        "SELECT source,url,title,published,discovered FROM findings"
    ).fetchall():
        record(db, delivery, url, delivery, title, published, seen)
    tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "market_news" in tables:
        snapshot = db.execute("SELECT last_success,payload FROM market_news WHERE id=1").fetchone()
        if snapshot and all(snapshot):
            seen, payload = snapshot
            for published, publisher, title, url, symbols in json.loads(payload)[0]:
                record(db, "Alpaca news", url, publisher, title, published, seen, symbols)
    db.execute("INSERT INTO research_capture_v1 VALUES (?, ?)",
               (marker, datetime.now(timezone.utc).isoformat()))


def ranked(db, as_of):
    cutoff = as_of.astimezone(timezone.utc).isoformat()
    items = []
    for delivery, url, publisher, title, published, symbols in db.execute("""
        SELECT delivery,url,publisher,title,published,symbols FROM research_items_v1
        WHERE first_seen <= ? AND (published IS NULL OR published <= ?)
        ORDER BY delivery,item_key
    """, (cutoff, cutoff)):
        symbols = json.loads(symbols)
        score = assessment(delivery, publisher, title, url, symbols, utc_date(published), as_of)
        items.append((score, published or "", delivery, publisher, title, url, symbols))
    items.sort(key=lambda row: (sum(row[0][2:5]), TRUST[row[0][0]], row[1]), reverse=True)
    groups = {}
    for item in items:
        score, published, delivery, publisher, title, url, symbols = item
        headline = re.sub(r"\W+", " ", title.casefold()).strip()
        key = (score[1], headline, published[:10]) if published and headline else canonical_url(url)
        groups.setdefault(key, []).append(item)
    return list(groups.values())
