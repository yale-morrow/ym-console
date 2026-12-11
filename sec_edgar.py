"""Point-in-time SEC EDGAR submissions collector with anti-leakage receipt timestamps."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
import sqlite3
import time
from urllib.request import Request, urlopen

import research_history

TARGET_FORMS = {"10-K", "10-Q", "8-K", "4", "10-K/A", "10-Q/A", "8-K/A"}
MATERIAL_8K_ITEMS = {
    "1.01": "Material definitive agreement",
    "1.02": "Termination of material agreement",
    "2.02": "Results of operations and financial condition",
    "2.05": "Costs associated with exit or disposal",
    "2.06": "Material impairments",
    "4.02": "Non-reliance on previously issued financial statements",
    "5.02": "Departure/election of directors or principal officers",
    "7.01": "Regulation FD disclosure",
    "8.01": "Other events",
}
# Seeded CIKs for known single-company equities so initial sync needs no ticker-index download.
KNOWN_CIKS = {
    "AMD": "0000002488",
    "APLD": "0001144879",
    "COST": "0000909832",
    "GME": "0001326380",
    "GOOG": "0001652044",
    "LLY": "0000059478",
    "MRVL": "0001835632",
    "MSFT": "0000789019",
    "MU": "0000723125",
    "NVDA": "0001045810",
    "ORCL": "0001341439",
    "PLTR": "0001321655",
    "RKLB": "0001819994",
    "S": "0001583708",
    "VST": "0001692819",
}


def sec_user_agent():
    return os.environ.get("TRADING_SEC_USER_AGENT", "TradingResearch/1.0 (unattended-paper-lab@localhost.invalid)")


def fetch_json(url, *, max_bytes=6_000_000, timeout=20):
    """Fetch and parse a bounded JSON document using an SEC-compliant User-Agent."""
    req = Request(url, headers={"User-Agent": sec_user_agent(), "Accept": "application/json"})
    with urlopen(req, timeout=timeout) as resp:
        raw = resp.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"SEC response exceeded {max_bytes} bytes: {url}")
    return raw, json.loads(raw)


def initialize(db):
    """Create SEC CIK mapping and point-in-time filing tables."""
    research_history.initialize(db)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS sec_ciks_v1 (
            symbol TEXT PRIMARY KEY,
            cik TEXT NOT NULL,
            last_checked TEXT
        );
        CREATE TABLE IF NOT EXISTS sec_filings_v1 (
            accession_number TEXT PRIMARY KEY,
            cik TEXT NOT NULL,
            symbol TEXT NOT NULL,
            form TEXT NOT NULL,
            filing_date TEXT NOT NULL,
            acceptance_utc TEXT NOT NULL,
            first_seen_utc TEXT NOT NULL,
            items TEXT NOT NULL,
            title TEXT NOT NULL,
            url TEXT NOT NULL,
            payload_sha256 TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sec_checks_v1 (
            symbol TEXT PRIMARY KEY,
            checked_utc TEXT NOT NULL,
            last_success_utc TEXT,
            error TEXT,
            payload_sha256 TEXT
        );
    """)


def seed_known_ciks(db, symbols):
    """Ensure known company CIKs are registered without overwriting existing check timestamps."""
    for sym in symbols:
        cik = KNOWN_CIKS.get(sym)
        if cik:
            db.execute("INSERT OR IGNORE INTO sec_ciks_v1 (symbol, cik) VALUES (?, ?)", (sym, cik))


def parse_acceptance_utc(value, fallback_date):
    """Parse SEC acceptanceDateTime into UTC ISO-8601; fall back to end of filingDate if absent."""
    if value:
        cleaned = value.replace("Z", "+00:00")
        stamp = datetime.fromisoformat(cleaned)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp.astimezone(timezone.utc).isoformat(timespec="seconds")
    # Conservative end-of-day UTC if acceptance timestamp is omitted in older/partial rows.
    return f"{fallback_date}T23:59:59+00:00"


def filing_url(cik, accession_number, primary_document):
    acc_nodash = accession_number.replace("-", "")
    cik_int = str(int(cik))
    if primary_document:
        return f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/{primary_document}"
    return f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/index.json"


def extract_recent_filings(symbol, cik, submission, *, cutoff_date, seen_utc, payload_hash):
    """Extract target filings from an SEC submissions JSON payload."""
    if not isinstance(submission, dict):
        raise ValueError("Invalid SEC submissions response")
    filings = submission.get("filings") or {}
    if not isinstance(filings, dict):
        raise ValueError("Invalid SEC filings object")
    recent = filings.get("recent") or {}
    if not isinstance(recent, dict):
        raise ValueError("Invalid SEC recent filings object")
    accessions = recent.get("accessionNumber") or []
    forms = recent.get("form") or []
    filing_dates = recent.get("filingDate") or []
    acceptances = recent.get("acceptanceDateTime") or []
    docs = recent.get("primaryDocument") or []
    items_col = recent.get("items") or []
    descs = recent.get("primaryDocDescription") or []

    rows = []
    for idx, acc in enumerate(accessions):
        form = forms[idx] if idx < len(forms) else ""
        fdate = filing_dates[idx] if idx < len(filing_dates) else ""
        if form not in TARGET_FORMS or not fdate or fdate < cutoff_date:
            continue
        acc_raw = acceptances[idx] if idx < len(acceptances) else None
        acceptance_utc = parse_acceptance_utc(acc_raw, fdate)
        doc = docs[idx] if idx < len(docs) else ""
        raw_items = items_col[idx] if idx < len(items_col) else []
        if isinstance(raw_items, str):
            item_list = [part.strip() for part in raw_items.split(",") if part.strip()]
        else:
            item_list = [str(part).strip() for part in (raw_items or []) if str(part).strip()]
        desc = (descs[idx] if idx < len(descs) else "") or ""
        item_notes = [MATERIAL_8K_ITEMS.get(code, code) for code in item_list]
        detail = "; ".join(item_notes) if item_notes else (desc or form)
        title = f"{symbol} {form}: {detail}"
        url = filing_url(cik, acc, doc)
        rows.append((
            acc, cik, symbol, form, fdate, acceptance_utc, seen_utc,
            json.dumps(item_list), title, url, payload_hash,
        ))
    return rows


def eligible_filings(db, as_of, *, symbol=None):
    """Return filings whose publication AND local receipt both occurred at or before as_of."""
    cutoff = as_of.astimezone(timezone.utc).isoformat(timespec="seconds")
    query = (
        "SELECT accession_number, symbol, form, filing_date, acceptance_utc, first_seen_utc, items, title, url "
        "FROM sec_filings_v1 WHERE acceptance_utc <= ? AND first_seen_utc <= ?"
    )
    params = [cutoff, cutoff]
    if symbol is not None:
        query += " AND symbol = ?"
        params.append(symbol)
    query += " ORDER BY acceptance_utc DESC, accession_number DESC"
    return db.execute(query, params).fetchall()


def sync_filings(path, symbols, *, as_of=None, max_issuers=6, lookback_days=30,
                 fetcher=fetch_json, sleep_fn=time.sleep, min_delay_sec=0.2):
    """Poll a bounded rotating batch of tracked company CIKs from SEC EDGAR."""
    # Seeding, SQL placeholders and bindings must see the same issuer list.
    symbols = tuple(dict.fromkeys(symbols))
    now = (as_of or datetime.now(timezone.utc)).astimezone(timezone.utc)
    seen_utc = now.isoformat(timespec="seconds")
    cutoff_date = (now.date() - timedelta(days=lookback_days)).isoformat()

    checked = 0
    new_filings = 0
    failures = 0
    with closing(sqlite3.connect(path, timeout=15)) as db:
        with db:
            initialize(db)
            seed_known_ciks(db, symbols)
        placeholders = ",".join("?" for _ in symbols)
        batch = db.execute(
            f"SELECT symbol, cik FROM sec_ciks_v1 WHERE symbol IN ({placeholders}) "
            "ORDER BY coalesce(last_checked, '') ASC, symbol ASC LIMIT ?",
            (*symbols, max_issuers),
        ).fetchall() if symbols else []

        for idx, (symbol, cik) in enumerate(batch):
            if idx > 0 and min_delay_sec > 0:
                sleep_fn(min_delay_sec)
            url = f"https://data.sec.gov/submissions/CIK{cik}.json"
            try:
                raw, submission = fetcher(url)
                payload_hash = sha256(raw).hexdigest()
                rows = extract_recent_filings(
                    symbol, cik, submission, cutoff_date=cutoff_date,
                    seen_utc=seen_utc, payload_hash=payload_hash,
                )
                with db:
                    before = db.total_changes
                    db.executemany(
                        """INSERT OR IGNORE INTO sec_filings_v1
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        rows,
                    )
                    added = db.total_changes - before
                    new_filings += added
                    for acc, _, sym, form, _, acc_utc, first_utc, _, title, f_url, _ in rows:
                        # Record only material 8-K/10-K/10-Q events into the ranked research queue.
                        research_history.record(
                            db, "SEC EDGAR filings", f_url, "SEC EDGAR", title,
                            acc_utc, first_utc, (sym,), upstream_id=acc,
                        )
                    db.execute(
                        "UPDATE sec_ciks_v1 SET last_checked=? WHERE symbol=?",
                        (seen_utc, symbol),
                    )
                    db.execute(
                        """INSERT INTO sec_checks_v1 VALUES (?, ?, ?, NULL, ?)
                           ON CONFLICT(symbol) DO UPDATE SET
                             checked_utc=excluded.checked_utc,
                             last_success_utc=excluded.last_success_utc,
                             error=NULL, payload_sha256=excluded.payload_sha256""",
                        (symbol, seen_utc, seen_utc, payload_hash),
                    )
                checked += 1
            except (OSError, ValueError, KeyError, TypeError) as error:
                failures += 1
                with db:
                    db.execute(
                        "UPDATE sec_ciks_v1 SET last_checked=? WHERE symbol=?",
                        (seen_utc, symbol),
                    )
                    db.execute(
                        """INSERT INTO sec_checks_v1 VALUES (?, ?, NULL, ?, NULL)
                           ON CONFLICT(symbol) DO UPDATE SET
                             checked_utc=excluded.checked_utc,
                             error=excluded.error""",
                        (symbol, seen_utc, str(error)),
                    )
                print(f"SEC EDGAR {symbol}: {error}", flush=True)
    print(f"SEC EDGAR: checked {checked} issuers, {new_filings} new filings, {failures} errors", flush=True)
    return checked, new_filings, failures
