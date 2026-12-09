"""External market quote provider and watchlist sync service (standard library)."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import re
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


SYMBOL_RE = re.compile(r"^[A-Z0-9.\-^=]{1,12}$")


def normalize_symbol(raw):
    if not isinstance(raw, str):
        raise ValueError("Invalid ticker symbol")
    sym = raw.strip().upper()
    if not SYMBOL_RE.match(sym):
        raise ValueError("Invalid ticker symbol")
    return sym


@dataclass
class QuoteSnapshot:
    """Normalized point-in-time quote for a watched ticker."""

    symbol: str
    price_cents: int
    prev_close_cents: int
    change_bps: int
    market_state: str
    as_of_utc: str
    source: str = "yahoo"
    error: str = ""


class QuoteProvider:
    """Abstract quote provider interface for watchlist symbols."""

    def fetch_quote(self, symbol):
        raise NotImplementedError


class YahooQuoteProvider(QuoteProvider):
    """Fetches latest daily/regular-market quotes from Yahoo Finance public chart API."""

    URL_TEMPLATE = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=5d&interval=1d"

    def __init__(self, timeout=4.0, opener=None):
        self.timeout = timeout
        self._opener = opener or urlopen

    def fetch_quote(self, symbol):
        sym = normalize_symbol(symbol)
        url = self.URL_TEMPLATE.format(symbol=quote(sym, safe=""))
        req = Request(url, headers={"User-Agent": "Mozilla/5.0 (YM-Console/1.0)"})
        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        try:
            with self._opener(req, timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("Invalid quote response")
            chart = payload.get("chart") or {}
            if not isinstance(chart, dict):
                raise ValueError("Invalid quote chart")
            results = chart.get("result") or []
            if not results:
                return QuoteSnapshot(sym, 0, 0, 0, "UNKNOWN", now_iso, "yahoo", "No data")
            if not isinstance(results, list) or not isinstance(results[0], dict):
                raise ValueError("Invalid quote result")
            meta = results[0].get("meta") or {}
            if not isinstance(meta, dict):
                raise ValueError("Invalid quote metadata")
            price = meta.get("regularMarketPrice")
            prev = meta.get("chartPreviousClose") or meta.get("previousClose") or price
            if price is None:
                return QuoteSnapshot(sym, 0, 0, 0, "UNKNOWN", now_iso, "yahoo", "Missing price")
            price_cents = int(round(float(price) * 100))
            prev_cents = int(round(float(prev) * 100)) if prev else price_cents
            change_bps = int(round(((price_cents - prev_cents) / prev_cents) * 10000)) if prev_cents else 0
            market_ts = meta.get("regularMarketTime")
            as_of = (
                datetime.fromtimestamp(int(market_ts), tz=timezone.utc).isoformat(timespec="seconds")
                if market_ts
                else now_iso
            )
            return QuoteSnapshot(
                symbol=sym,
                price_cents=price_cents,
                prev_close_cents=prev_cents,
                change_bps=change_bps,
                market_state=str(meta.get("marketState") or "REGULAR"),
                as_of_utc=as_of,
                source="yahoo",
                error="",
            )
        except (URLError, TimeoutError, OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
            return QuoteSnapshot(sym, 0, 0, 0, "ERROR", now_iso, "yahoo", str(exc)[:80])


class WatchlistSync:
    """Coordinates cached SQLite watchlist quotes with an external QuoteProvider."""

    def __init__(self, store, provider=None, ttl_seconds=55):
        self.store = store
        self.provider = provider or YahooQuoteProvider()
        self.ttl = timedelta(seconds=ttl_seconds)

    def refresh(self, *, symbols=None, force=False, now=None):
        current_time = now or datetime.now(timezone.utc)
        rows = self.store.list_watchlist()
        target_set = {normalize_symbol(s) for s in symbols} if symbols else None
        to_fetch = []
        for row in rows:
            sym = row["symbol"]
            if target_set is not None and sym not in target_set:
                continue
            if force or self._is_stale(row.get("fetched_utc"), current_time):
                to_fetch.append(sym)
        if to_fetch:
            snapshots = [self.provider.fetch_quote(sym) for sym in to_fetch]
            self.store.save_quotes(snapshots, fetched_utc=current_time.isoformat(timespec="seconds"))
        return self.store.get_state()

    def _is_stale(self, fetched_utc, now):
        if not fetched_utc:
            return True
        try:
            dt = datetime.fromisoformat(fetched_utc)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return (now - dt) >= self.ttl
        except ValueError:
            return True
