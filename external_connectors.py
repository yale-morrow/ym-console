"""Standard-library external data providers for YM // Console."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from pageclip_connector import DEFAULT_TTL_SEC, PageclipConnector
from zyte_connector import ZyteConnector


NY_TZ = ZoneInfo("America/New_York")

UPCOMING_MACRO_EVENTS = (
    ("2026-12-10", "CPI Inflation (Nov)"),
    ("2026-12-16", "FOMC Rate Decision"),
    ("2026-12-18", "Triple Witching / PCE"),
    ("2027-01-08", "US Jobs Report (Dec)"),
    ("2027-01-27", "FOMC Rate Decision"),
)


def _utc_now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _http_get_json(url, *, headers=None, timeout=4.0, opener=None):
    req_headers = {"User-Agent": "YM-Console/1.0"}
    if headers:
        req_headers.update(headers)
    req = Request(url, headers=req_headers)
    fn = opener or urlopen
    with fn(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class ExternalProvider:
    """Base interface for external console data sources."""

    source_id = ""

    def fetch(self, **kwargs):
        raise NotImplementedError


class ServerTelemetryProvider(ExternalProvider):
    """Reads live host CPU load, RAM, disk, and uptime (cross-platform fallback)."""

    source_id = "server"

    def fetch(self, **kwargs):
        disk = shutil.disk_usage("/")
        disk_free_gb = round(disk.free / (1024 ** 3), 1)
        disk_used_pct = round((disk.used / disk.total) * 100, 1) if disk.total else 0.0

        mem_used_mb, mem_total_mb = self._read_mem_mb()
        load_1m = self._read_load_1m()
        uptime_hours = self._read_uptime_hours()

        return {
            "disk_free_gb": disk_free_gb,
            "disk_used_pct": disk_used_pct,
            "mem_used_mb": mem_used_mb,
            "mem_total_mb": mem_total_mb,
            "load_1m": load_1m,
            "uptime_hours": uptime_hours,
            "as_of_utc": _utc_now_iso(),
        }

    @staticmethod
    def _read_mem_mb():
        meminfo = Path("/proc/meminfo")
        if not meminfo.exists():
            return None, None
        vals = {}
        for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split(":")
            if len(parts) == 2:
                num = parts[1].strip().split()[0]
                if num.isdigit():
                    vals[parts[0]] = int(num)
        total_kb = vals.get("MemTotal")
        avail_kb = vals.get("MemAvailable")
        if total_kb and avail_kb is not None:
            return round((total_kb - avail_kb) / 1024), round(total_kb / 1024)
        return None, None

    @staticmethod
    def _read_load_1m():
        try:
            return round(os.getloadavg()[0], 2)
        except (OSError, AttributeError):
            return None

    @staticmethod
    def _read_uptime_hours():
        up = Path("/proc/uptime")
        if not up.exists():
            return None
        try:
            secs = float(up.read_text(encoding="utf-8").split()[0])
            return round(secs / 3600, 2)
        except (ValueError, IndexError, OSError):
            return None


class MacroCalendarProvider(ExternalProvider):
    """Computes NYSE market session countdown and upcoming macro catalysts."""

    source_id = "macro"

    def fetch(self, now=None, **kwargs):
        cur_utc = now or datetime.now(timezone.utc)
        ny_now = cur_utc.astimezone(NY_TZ)
        is_weekday = ny_now.weekday() < 5
        open_dt = ny_now.replace(hour=9, minute=30, second=0, microsecond=0)
        close_dt = ny_now.replace(hour=16, minute=0, second=0, microsecond=0)

        if is_weekday and open_dt <= ny_now < close_dt:
            market_state = "OPEN"
            mins_left = int((close_dt - ny_now).total_seconds() // 60)
            countdown = f"CLOSES IN {mins_left // 60}h {mins_left % 60}m"
        else:
            market_state = "CLOSED"
            next_open = open_dt
            if not is_weekday or ny_now >= close_dt:
                next_open += timedelta(days=1)
                while next_open.weekday() >= 5:
                    next_open += timedelta(days=1)
            mins_left = max(0, int((next_open - ny_now).total_seconds() // 60))
            countdown = f"OPENS IN {mins_left // 60}h {mins_left % 60}m"

        today_iso = ny_now.date().isoformat()
        upcoming = [
            {"date": d, "event": ev}
            for d, ev in UPCOMING_MACRO_EVENTS
            if d >= today_iso
        ][:3]

        return {
            "ny_time": ny_now.strftime("%a %I:%M %p ET"),
            "market_state": market_state,
            "countdown": countdown,
            "upcoming": upcoming,
            "as_of_utc": cur_utc.isoformat(timespec="seconds"),
        }


class GitHubProvider(ExternalProvider):
    """Fetches recent activity or recently pushed repos for a GitHub user."""

    source_id = "github"

    def __init__(self, timeout=4.0, opener=None):
        self.timeout = timeout
        self.opener = opener

    def fetch(self, target="yale-morrow", **kwargs):
        user = (target or "yale-morrow").strip().lstrip("@")
        headers = {"Accept": "application/vnd.github+json"}
        token = os.environ.get("GITHUB_TOKEN", "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        endpoint = "events" if token else "events/public"
        url = f"https://api.github.com/users/{quote(user, safe='')}/{endpoint}?per_page=5"
        try:
            events = _http_get_json(url, headers=headers, timeout=self.timeout, opener=self.opener)
            items = []
            for ev in (events or [])[:4]:
                repo = (ev.get("repo") or {}).get("name", "")
                etype = str(ev.get("type", "")).replace("Event", "")
                created = str(ev.get("created_at", ""))
                items.append({"repo": repo, "type": etype, "created_utc": created})
            if not items:
                repos_url = (
                    "https://api.github.com/user/repos?sort=pushed&per_page=4"
                    if token
                    else f"https://api.github.com/users/{quote(user, safe='')}/repos?sort=pushed&per_page=4"
                )
                repos = _http_get_json(repos_url, headers=headers, timeout=self.timeout, opener=self.opener)
                for rp in (repos or [])[:4]:
                    items.append({
                        "repo": rp.get("full_name", rp.get("name", "")),
                        "type": "Private" if rp.get("private") else "Public",
                        "created_utc": str(rp.get("pushed_at", "")),
                    })
            return {"target": user, "events": items, "as_of_utc": _utc_now_iso(), "error": ""}
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            return {"target": user, "events": [], "as_of_utc": _utc_now_iso(), "error": str(exc)[:80]}


class SportsScoreboardProvider(ExternalProvider):
    """Fetches live/upcoming games and odds from ESPN public scoreboard JSON."""

    source_id = "sports"
    LEAGUES = {
        "nba": "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard",
        "nfl": "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard",
    }

    def __init__(self, timeout=4.0, opener=None):
        self.timeout = timeout
        self.opener = opener

    def fetch(self, league="nba", **kwargs):
        lg = (league or "nba").strip().lower()
        url = self.LEAGUES.get(lg, self.LEAGUES["nba"])
        try:
            data = _http_get_json(url, timeout=self.timeout, opener=self.opener)
            games = []
            for ev in (data.get("events") or [])[:8]:
                comp = (ev.get("competitions") or [{}])[0]
                competitors = comp.get("competitors") or []
                away = next((c for c in competitors if c.get("homeAway") == "away"), {})
                home = next((c for c in competitors if c.get("homeAway") == "home"), {})
                status_obj = (comp.get("status") or {}).get("type") or {}
                odds_list = comp.get("odds") or []
                odds_str = odds_list[0].get("details", "") if odds_list else ""
                games.append({
                    "id": ev.get("id", ""),
                    "away": (away.get("team") or {}).get("abbreviation", "AWY"),
                    "away_score": str(away.get("score", "")),
                    "home": (home.get("team") or {}).get("abbreviation", "HME"),
                    "home_score": str(home.get("score", "")),
                    "state": status_obj.get("state", "pre"),
                    "detail": status_obj.get("shortDetail", ""),
                    "odds": odds_str,
                })
            return {"league": lg.upper(), "games": games, "as_of_utc": _utc_now_iso(), "error": ""}
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            return {"league": lg.upper(), "games": [], "as_of_utc": _utc_now_iso(), "error": str(exc)[:80]}


class ConnectorHub:
    """Coordinates external providers and caches results in TileStore."""

    def __init__(self, store, providers=None, ttl_minutes=10):
        self.store = store
        self.ttl = timedelta(minutes=ttl_minutes)
        self.providers = providers or {
            "server": ServerTelemetryProvider(),
            "macro": MacroCalendarProvider(),
            "github": GitHubProvider(),
            "sports": SportsScoreboardProvider(),
            "pageclip": PageclipConnector(),
            "zyte": ZyteConnector(timeout=4),
        }

    def refresh_source(self, source_id, **kwargs):
        provider = self.providers.get(source_id)
        if not provider:
            raise ValueError(f"Unknown source: {source_id}")
        payload = provider.fetch(**kwargs)
        if source_id in ("zyte", "pageclip") and not payload["ok"]:
            cached = self.store.get_external_cache().get(source_id, {})
            if source_id == "pageclip" and cached.get("source") in ("pageclip_live", "cache", "stale_cache"):
                payload.update(source="stale_cache", items=cached["items"], count=cached["count"])
            elif source_id == "zyte" and cached.get("items"):
                payload = {**payload, "source": "stale_cache", "items": cached["items"]}
        self.store.save_external_cache(source_id, payload, error=payload.get("error", ""))
        return payload

    def collect_live_snapshot(self):
        """Return live server + macro telemetry immediately and cached network feeds."""
        cache = self.store.get_external_cache()
        cache["server"] = self.providers["server"].fetch()
        cache["macro"] = self.providers["macro"].fetch()
        return cache

    @staticmethod
    def _is_stale(entry, ttl_seconds, now):
        stamp = (entry or {}).get("_fetched_utc") or ""
        if not stamp:
            return True
        try:
            dt = datetime.fromisoformat(stamp)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return (now - dt).total_seconds() >= ttl_seconds
        except ValueError:
            return True

    def refresh_stale(self, *, github_default="yale-morrow", sports_default="nba", now=None):
        """Refresh cached external feeds whose TTL has expired."""
        cur = now or datetime.now(timezone.utc)
        cache = self.store.get_external_cache()
        sp = cache.get("sports") or {}
        if self._is_stale(sp, 55, cur):
            league = str(sp.get("league") or sports_default).lower()
            self.refresh_source("sports", league=league)
        gh = cache.get("github") or {}
        if self._is_stale(gh, 300, cur):
            target = str(gh.get("target") or github_default)
            self.refresh_source("github", target=target)
        if "pageclip" in self.providers and self._is_stale(cache.get("pageclip"), DEFAULT_TTL_SEC, cur):
            self.refresh_source("pageclip")
        if "zyte" in self.providers and self._is_stale(cache.get("zyte"), self.ttl.total_seconds(), cur):
            self.refresh_source("zyte")
