"""
YM // Console — Upgrade #4: Zyte Scrapy Cloud Research & Watchlist Spider.

Respectful Scrapy spider designed for Zyte's Free Forever Scrapy Cloud unit
(https://www.zyte.com/). Offloads external SEC EDGAR Atom/RSS catalyst feeds
and personal watchlists (e.g., Bang & Olufsen #16, Student Discounts #6) so
crawling never burns droplet RAM or risks droplet IP reputation.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterator
import xml.etree.ElementTree as ET
import scrapy


class ResearchCatalystSpider(scrapy.Spider):
    name = "ym_research_catalysts"
    custom_settings = {
        "ROBOTSTXT_OBEY": True,
        "DOWNLOAD_DELAY": 1.5,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 2,
        "USER_AGENT": "YM-Console-Research-Bot/1.0 (contact: noreply@example.com)",
    }

    DEFAULT_FEEDS = [
        (
            "sec_edgar_13f",
            "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=13F-HR&company=&dateb=&owner=include&start=0&count=20&output=atom",
            True,
        ),
        (
            "sec_edgar_8k",
            "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&company=&dateb=&owner=include&start=0&count=20&output=atom",
            True,
        ),
    ]

    def start_requests(self) -> Iterator[Any]:
        for category, url, is_primary in self.DEFAULT_FEEDS:
            yield scrapy.Request(
                url=url,
                callback=self.parse_sec_atom,
                cb_kwargs={"category": category, "primary_evidence": is_primary},
            )

    def parse_sec_atom(self, response: Any, category: str, primary_evidence: bool) -> Iterator[dict[str, Any]]:
        fetched_utc = datetime.now(timezone.utc).isoformat()
        try:
            root = ET.fromstring(response.text)
        except ET.ParseError:
            return

        ns = {"atom": "http://www.w3.org/2005/Atom"}
        for entry in root.findall("atom:entry", ns):
            title = (entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
            link_el = entry.find("atom:link", ns)
            source_url = link_el.attrib.get("href", response.url) if link_el is not None else response.url
            updated = (entry.findtext("atom:updated", default="", namespaces=ns) or "").strip()
            summary = (entry.findtext("atom:summary", default="", namespaces=ns) or "").strip()

            yield {
                "title": title,
                "category": category,
                "source_url": source_url,
                "published_utc": updated or fetched_utc,
                "fetched_utc": fetched_utc,
                "primary_evidence_flag": primary_evidence,
                "summary": summary[:400],
                "connector": "zyte_scrapy_cloud",
            }
