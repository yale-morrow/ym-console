"""Point-in-time AI signal extraction and SQLite cache for SEC EDGAR and market news."""

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from urllib.request import Request, urlopen

from gemini_client import GeminiRestClient

PROMPT_VERSION = "sig-v1"
DEFAULT_GEMINI_MODEL = GeminiRestClient.DEFAULT_MODEL
DEFAULT_LOCAL_MODEL = "qwen3-4b-instruct"
VALID_DIRECTIONS = ("bullish", "neutral", "bearish")

# Conservative bullish/bearish keyword patterns for offline heuristic baseline & tests.
_BULLISH_RE = re.compile(
    r"\b(beats?|exceeds?|raises?\s+guidance|record\s+revenue|upgrade[ds]?|contract\s+award|definitive\s+agreement|partnership|growth|outperform)\b",
    re.I,
)
_BEARISH_RE = re.compile(
    r"\b(miss(?:es|ed)?|lowers?\s+guidance|cuts?\s+guidance|impairment|non-reliance|restatement|downgrade[ds]?|layoffs?|offering|dilution|lawsuit|investigation|termination)\b",
    re.I,
)


def _utc_iso(dt):
    if isinstance(dt, str):
        parsed = datetime.fromisoformat(dt.replace("Z", "+00:00"))
    else:
        parsed = dt
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def initialize(db_path):
    """Create the point-in-time AI signals table in the target SQLite database."""
    with closing(sqlite3.connect(db_path)) as db, db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS ai_signals_v1 (
                signal_id TEXT PRIMARY KEY,
                source_table TEXT NOT NULL,
                source_key TEXT NOT NULL,
                symbol TEXT NOT NULL,
                available_utc TEXT NOT NULL,
                extracted_utc TEXT NOT NULL,
                backend TEXT NOT NULL,
                model_id TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                direction TEXT NOT NULL CHECK (direction IN ('bullish', 'neutral', 'bearish')),
                confidence INTEGER NOT NULL CHECK (confidence BETWEEN 0 AND 100),
                catalyst TEXT NOT NULL,
                fact_summary TEXT NOT NULL,
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                cost_microcents INTEGER NOT NULL DEFAULT 0
            ) STRICT;
            CREATE INDEX IF NOT EXISTS idx_ai_signals_sym_avail
                ON ai_signals_v1(symbol, available_utc);
        """)


_compute_gemini_microcents = GeminiRestClient.compute_microcents


def _heuristic_extract(symbol, source_table, title, items=""):
    """Deterministic zero-cost signal extractor for offline baselines and unit tests."""
    text = f"{title} {items}".strip()
    bull = bool(_BULLISH_RE.search(text))
    bear = bool(_BEARISH_RE.search(text))
    if bear and not bull:
        direction, confidence = "bearish", 75
    elif bull and not bear:
        direction, confidence = "bullish", 75
    elif "2.02" in items or "1.01" in items:
        direction, confidence = "bullish", 62
    elif "4.02" in items or "2.06" in items:
        direction, confidence = "bearish", 80
    else:
        direction, confidence = "neutral", 50

    catalyst = "sec_filing" if source_table == "sec_filings_v1" else "news_headline"
    if "2.02" in items or re.search(r"\b(earnings|10-Q|10-K|results)\b", text, re.I):
        catalyst = "earnings"
    elif "guidance" in text.lower():
        catalyst = "guidance"
    elif "1.01" in items or "contract" in text.lower() or "agreement" in text.lower():
        catalyst = "contract"
    elif "4.02" in items or "2.06" in items or "impairment" in text.lower():
        catalyst = "accounting_risk"

    return {
        "direction": direction,
        "confidence": confidence,
        "catalyst": catalyst,
        "fact_summary": title[:160],
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_microcents": 0,
    }


def _prompt_text(symbol, source_table, title, items="", available_utc=""):
    return (
        "Extract a structured trading catalyst from this verified public market event.\n"
        f"Ticker: {symbol}\nSource: {source_table}\nTimestamp: {available_utc}\n"
        f"Event: {title}\n"
        + (f"Filing Items: {items}\n" if items else "")
        + "Return strictly JSON with keys: direction ('bullish'|'neutral'|'bearish'), "
        "confidence (integer 0-100), catalyst (short snake_case label), fact_summary (<=140 chars)."
    )


def _normalize_llm_payload(payload, fallback_title):
    direction = str(payload.get("direction", "neutral")).lower().strip()
    if direction not in VALID_DIRECTIONS:
        direction = "neutral"
    try:
        confidence = max(0, min(100, int(payload.get("confidence", 50))))
    except (TypeError, ValueError):
        confidence = 50
    catalyst = str(payload.get("catalyst", "other")).strip()[:40] or "other"
    fact = str(payload.get("fact_summary", fallback_title)).strip()[:160] or fallback_title[:160]
    return direction, confidence, catalyst, fact


def _gemini_extract(symbol, source_table, title, items="", available_utc="", *, model=None, timeout=20):
    parsed, _, in_tok, out_tok, cost_mc = GeminiRestClient.generate_json(
        _prompt_text(symbol, source_table, title, items, available_utc),
        temperature=0.0,
        timeout=timeout,
        model=model,
        opener=urlopen,
    )
    direction, confidence, catalyst, fact = _normalize_llm_payload(parsed, title)
    return {
        "direction": direction,
        "confidence": confidence,
        "catalyst": catalyst,
        "fact_summary": fact,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cost_microcents": cost_mc,
    }


def _local_llm_extract(symbol, source_table, title, items="", available_utc="", *, model=None, timeout=30):
    endpoint = os.environ.get("LOCAL_LLM_URL", "http://127.0.0.1:8080/v1/chat/completions").strip()
    model_id = model or os.environ.get("LOCAL_LLM_MODEL", DEFAULT_LOCAL_MODEL)
    body = {
        "model": model_id,
        "temperature": 0.0,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": _prompt_text(symbol, source_table, title, items, available_utc)}],
    }
    req = Request(endpoint, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    raw_text = data["choices"][0]["message"]["content"]
    parsed = json.loads(raw_text)
    usage = data.get("usage", {})
    in_tok = int(usage.get("prompt_tokens", 0))
    out_tok = int(usage.get("completion_tokens", 0))
    direction, confidence, catalyst, fact = _normalize_llm_payload(parsed, title)
    return {
        "direction": direction,
        "confidence": confidence,
        "catalyst": catalyst,
        "fact_summary": fact,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cost_microcents": 0,
    }


def resolve_backend(requested=None):
    """Select an AI extractor backend from explicit flag or environment."""
    if requested and requested != "auto":
        return requested
    if os.environ.get("GEMINI_API_KEY", "").strip():
        return "gemini"
    if os.environ.get("LOCAL_LLM_URL", "").strip():
        return "local_llm"
    return "heuristic"


def extract_pending_signals(db_path, *, backend="auto", model=None, limit=50, symbols=None, as_of=None):
    """Extract and cache signals for newly observed SEC filings and Alpaca news items."""
    initialize(db_path)
    chosen = resolve_backend(backend)
    model_id = model or (
        os.environ.get("TRADING_GEMINI_MODEL", DEFAULT_GEMINI_MODEL) if chosen == "gemini"
        else os.environ.get("LOCAL_LLM_MODEL", DEFAULT_LOCAL_MODEL) if chosen == "local_llm"
        else "heuristic-v1"
    )
    now_utc = _utc_iso(as_of or datetime.now(timezone.utc))
    allowed_syms = set(symbols) if symbols else None

    candidates = []
    with closing(sqlite3.connect(db_path)) as db:
        has_sec = db.execute("SELECT 1 FROM sqlite_master WHERE name='sec_filings_v1'").fetchone()
        if has_sec:
            rows = db.execute(
                "SELECT accession_number, symbol, acceptance_utc, first_seen_utc, title, items "
                "FROM sec_filings_v1 ORDER BY acceptance_utc DESC LIMIT ?",
                (limit * 2,),
            ).fetchall()
            for acc, sym, acc_utc, seen, title, items in rows:
                if allowed_syms and sym not in allowed_syms:
                    continue
                avail = max(_utc_iso(acc_utc), _utc_iso(seen))
                candidates.append(("sec_filings_v1", acc, sym, avail, title, items))

        has_news = db.execute("SELECT 1 FROM sqlite_master WHERE name='research_items_v1'").fetchone()
        if has_news:
            rows = db.execute(
                """SELECT item_key, title, published, first_seen, symbols FROM research_items_v1
                   WHERE delivery IN ('Alpaca news', 'USAspending contracts', 'FDA press releases', 'Federal Reserve releases')
                   ORDER BY coalesce(published, first_seen) DESC LIMIT ?""",
                (limit * 2,),
            ).fetchall()
            for item_key, title, pub, seen, syms_raw in rows:
                avail = _utc_iso(max(_utc_iso(pub or seen), _utc_iso(seen)))
                for sym in json.loads(syms_raw or "[]"):
                    if allowed_syms and sym not in allowed_syms:
                        continue
                    candidates.append(("research_items_v1", item_key, sym, avail, title, ""))

        existing = {
            r[0] for r in db.execute("SELECT signal_id FROM ai_signals_v1").fetchall()
        }

    inserted = 0
    total_cost_mc = 0
    errors = []
    with closing(sqlite3.connect(db_path)) as db, db:
        for src_table, src_key, sym, avail_utc, title, items in candidates[:limit]:
            if avail_utc > now_utc:
                continue
            sig_id = sha256(f"{src_table}:{src_key}:{sym}:{model_id}:{PROMPT_VERSION}".encode()).hexdigest()
            if sig_id in existing:
                continue
            try:
                if chosen == "gemini":
                    res = _gemini_extract(sym, src_table, title, items, avail_utc, model=model_id)
                elif chosen == "local_llm":
                    res = _local_llm_extract(sym, src_table, title, items, avail_utc, model=model_id)
                else:
                    res = _heuristic_extract(sym, src_table, title, items)
            except Exception as exc:
                errors.append(f"{sym}/{src_table}: {exc}")
                continue

            db.execute(
                """INSERT OR IGNORE INTO ai_signals_v1 (
                       signal_id, source_table, source_key, symbol, available_utc, extracted_utc,
                       backend, model_id, prompt_version, direction, confidence, catalyst,
                       fact_summary, input_tokens, output_tokens, cost_microcents
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    sig_id, src_table, src_key, sym, avail_utc,
                    _utc_iso(as_of or datetime.now(timezone.utc)),
                    chosen, model_id, PROMPT_VERSION, res["direction"], res["confidence"],
                    res["catalyst"], res["fact_summary"], res["input_tokens"],
                    res["output_tokens"], res["cost_microcents"],
                ),
            )
            existing.add(sig_id)
            inserted += 1
            total_cost_mc += res["cost_microcents"]

    return {
        "backend": chosen,
        "model_id": model_id,
        "inserted": inserted,
        "total_cost_microcents": total_cost_mc,
        "errors": errors,
    }


def eligible_signals(db_path, symbol, as_of_dt, *, window_days=14, min_confidence=60):
    """Return point-in-time AI signals strictly available at or before as_of_dt."""
    cutoff_end = _utc_iso(as_of_dt)
    cutoff_start = _utc_iso(as_of_dt - timedelta(days=window_days))
    with closing(sqlite3.connect(db_path)) as db:
        has_tbl = db.execute("SELECT 1 FROM sqlite_master WHERE name='ai_signals_v1'").fetchone()
        if not has_tbl:
            return []
        return db.execute(
            """SELECT symbol, available_utc, direction, confidence, catalyst, fact_summary, backend
               FROM ai_signals_v1
               WHERE symbol=? AND available_utc <= ? AND extracted_utc <= ?
                 AND available_utc >= ? AND confidence >= ?
               ORDER BY available_utc DESC""",
            (symbol, cutoff_end, cutoff_end, cutoff_start, min_confidence),
        ).fetchall()


def summarize_signals(db_path, limit=15):
    """Return aggregate counts, token cost, and latest signals for /summary and ops."""
    path = Path(db_path)
    if not path.exists():
        return {"present": False, "count": 0, "total_cost_microcents": 0, "by_direction": {}, "recent": []}
    with closing(sqlite3.connect(path)) as db:
        has_tbl = db.execute("SELECT 1 FROM sqlite_master WHERE name='ai_signals_v1'").fetchone()
        if not has_tbl:
            return {"present": True, "count": 0, "total_cost_microcents": 0, "by_direction": {}, "recent": []}
        count, cost_mc = db.execute(
            "SELECT COUNT(*), COALESCE(SUM(cost_microcents), 0) FROM ai_signals_v1"
        ).fetchone()
        by_dir = dict(
            db.execute("SELECT direction, COUNT(*) FROM ai_signals_v1 GROUP BY direction").fetchall()
        )
        recent = [
            {
                "symbol": r[0], "available_utc": r[1], "direction": r[2],
                "confidence": r[3], "catalyst": r[4], "fact_summary": r[5], "backend": r[6],
            }
            for r in db.execute(
                """SELECT symbol, available_utc, direction, confidence, catalyst, fact_summary, backend
                   FROM ai_signals_v1 ORDER BY available_utc DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        ]
    return {
        "present": True,
        "count": count,
        "total_cost_microcents": cost_mc,
        "by_direction": by_dir,
        "recent": recent,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Extract point-in-time AI trading signals")
    parser.add_argument("database", help="Path to research.sqlite")
    parser.add_argument("--backend", default="auto", choices=("auto", "gemini", "local_llm", "heuristic"))
    parser.add_argument("--model", default=None)
    parser.add_argument("--limit", type=int, default=50)
    args = parser.parse_args(argv)
    result = extract_pending_signals(args.database, backend=args.backend, model=args.model, limit=args.limit)
    print(json.dumps(result, indent=2))
    return 1 if result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
