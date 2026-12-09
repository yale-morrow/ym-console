"""Delayed consolidated (SIP) and IEX market-data loader for multi-asset paper cohorts."""

from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from hashlib import sha256
import json
from zoneinfo import ZoneInfo

import trading_paper as tp


def fetch_calendar(start, end, *, request=tp.alpaca_request):
    """Fetch NYSE session open/close timestamps in America/New_York."""
    calendar = request("paper-api", "/v2/calendar", {"start": start, "end": end})
    eastern = ZoneInfo("America/New_York")
    return {
        row["date"]: tuple(
            datetime.fromisoformat(row["date"] + "T" + row[field]).replace(tzinfo=eastern)
            for field in ("open", "close")
        )
        for row in calendar
    }


def parse_multi_actions(pages, symbols):
    """Parse splits and cash dividends per symbol from Alpaca corporate-actions pages."""
    allowed = set(symbols)
    by_symbol = {sym: {} for sym in allowed}
    for page in pages:
        for group, items in (page.get("corporate_actions") or {}).items():
            if group not in {"cash_dividends", "forward_splits", "reverse_splits"}:
                continue
            for item in items:
                sym = item.get("symbol")
                if sym not in allowed:
                    continue
                effective = date.fromisoformat(item["ex_date"]).isoformat()
                identity = item["id"]
                if group == "cash_dividends":
                    payment = date.fromisoformat(item["payable_date"]).isoformat()
                    kind, amount = "dividend", Fraction(item["rate"])
                    if payment < effective or item.get("currency") not in ("", None, "USD"):
                        raise ValueError(f"Invalid dividend for {sym}: {item}")
                else:
                    payment = None
                    kind = "split"
                    old_rate = Fraction(item["old_rate"])
                    new_rate = Fraction(item["new_rate"])
                    if old_rate <= 0 or new_rate <= 0:
                        raise ValueError(f"Invalid split rates for {sym}: {identity}")
                    amount = new_rate / old_rate
                event = (identity, kind, effective, str(amount), payment)
                if amount <= 0 or by_symbol[sym].get(identity, event) != event:
                    raise ValueError(f"Invalid or conflicting corporate action for {sym}: {identity}")
                by_symbol[sym][identity] = event
    return {
        sym: sorted(events.values(), key=lambda ev: (ev[2], ev[1] != "split", ev[0]))
        for sym, events in by_symbol.items()
    }


def parse_multi_bars(pages, sessions, symbols, *, max_gap_minutes=5):
    """Aggregate raw regular-session 1-minute bars into (day, open, close) rows per symbol."""
    allowed = list(symbols)
    grouped = {sym: {day: {} for day in sessions} for sym in allowed}
    for page in pages:
        bars_map = page.get("bars") or {}
        for sym in allowed:
            for bar in bars_map.get(sym, []):
                stamp = datetime.fromisoformat(bar["t"])
                day = stamp.astimezone(ZoneInfo("America/New_York")).date().isoformat()
                if day in sessions and sessions[day][0] <= stamp < sessions[day][1]:
                    values = (Fraction(bar["o"]), Fraction(bar["c"]))
                    if min(values) <= 0 or grouped[sym][day].get(stamp, values) != values:
                        raise ValueError(f"Invalid or conflicting bar for {sym} on {day}")
                    grouped[sym][day][stamp] = values

    rows_by_symbol = {sym: [] for sym in allowed}
    for sym in allowed:
        for day, bars in sorted(grouped[sym].items()):
            if not bars:
                raise ValueError(f"Missing regular-session bars for {sym} on {day}")
            first, last = min(bars), max(bars)
            opens, closes = sessions[day]
            if first - opens > timedelta(minutes=max_gap_minutes) or closes - last > timedelta(minutes=max_gap_minutes):
                raise ValueError(f"Incomplete opening or closing coverage for {sym} on {day}")
            rows_by_symbol[sym].append((day, str(bars[first][0]), str(bars[last][1])))
    return rows_by_symbol


def load_cohort_inputs(symbols, *, start, end, as_of, feed="sip", delay_minutes=16,
                       request=tp.alpaca_request, pages_fn=None):
    """Load delayed regular-session bars and corporate actions for a multi-symbol cohort."""
    if delay_minutes < 15 and feed == "sip":
        raise ValueError("Free consolidated SIP queries require at least a 15-minute delay")
    sessions = fetch_calendar(start, end, request=request)
    cutoff = as_of - timedelta(minutes=delay_minutes)
    ready = {day: times for day, times in sessions.items() if times[1] <= cutoff}
    if not ready:
        raise ValueError("No completed market sessions past the delay cutoff in range")

    if pages_fn is None:
        def pages_fn(endpoint, **params):
            seen = set()
            while True:
                page = request("data", endpoint, params)
                yield page
                token = page.get("next_page_token")
                if not token:
                    return
                if token in seen:
                    raise ValueError("Repeated Alpaca pagination token")
                seen.add(token)
                params["page_token"] = token

    sym_list = list(symbols)
    joined = ",".join(sym_list)
    bar_pages = pages_fn(
        "/v2/stocks/bars",
        symbols=joined,
        timeframe="1Min",
        adjustment="raw",
        feed=feed,
        limit=10000,
        start=min(times[0] for times in ready.values()).isoformat(),
        end=max(times[1] for times in ready.values()).isoformat(),
    )
    bars_by_symbol = parse_multi_bars(bar_pages, ready, sym_list)
    action_pages = pages_fn(
        "/v1/corporate-actions",
        symbols=joined,
        start=(date.fromisoformat(start) - timedelta(days=120)).isoformat(),
        end=min(end, as_of.date().isoformat()),
    )
    actions_by_symbol = parse_multi_actions(action_pages, sym_list)
    provenance = {
        "feed": f"Alpaca {feed.upper()} raw regular-session minute bars (delayed >= {delay_minutes}m)",
        "retrieved_utc": tp.utc_timestamp(as_of),
        "range": [start, end],
        "symbols": sym_list,
        "sha256": sha256(json.dumps([bars_by_symbol, actions_by_symbol], sort_keys=True).encode()).hexdigest(),
    }
    return bars_by_symbol, sessions, actions_by_symbol, provenance
