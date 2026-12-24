"""SQLite-backed OOP registry for YM // Console OS tiles, pages, and scratchpad state."""

from contextlib import closing
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import sqlite3

from fit_analytics import FitAnalytics, FitEntry, FitExporter, FitGoals, FitImporter
from focus_and_fleet_sync import FleetSyncStore
from watchlist_service import normalize_symbol

VALID_CATEGORIES = ("app", "server", "device", "network", "service", "custom")
VALID_STATUSES = ("live", "standby", "pending", "issue", "offline")
VALID_KINDS = ("internal_page", "metric", "note", "external_link")
DEVICE_HISTORY_MAX_ROWS = 180
DEVICE_ONLINE_SECONDS = 90


def _utc_now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _slugify(value):
    cleaned = re.sub(r"[^a-z0-9]+", "-", (value or "").strip().lower()).strip("-")
    return cleaned or "tile"


@dataclass
class ConsoleTile:
    """Represents a single tile on the YM // Console OS Home grid."""

    tile_id: str
    title: str
    subtitle: str = ""
    category: str = "app"
    kind: str = "internal_page"
    target_page: str = ""
    storage_label: str = "Local"
    schedule_label: str = "On Demand"
    status: str = "standby"
    metric_label: str = ""
    metric_value: str = ""
    detail_text: str = ""
    pinned: bool = False
    sort_order: int = 100
    config: dict = field(default_factory=dict)
    updated_utc: str = field(default_factory=_utc_now_iso)

    def validate(self):
        if not self.tile_id or not self.title:
            raise ValueError("tile_id and title are required")
        if self.category not in VALID_CATEGORIES:
            raise ValueError(f"Invalid category: {self.category}")
        if self.status not in VALID_STATUSES:
            raise ValueError(f"Invalid status: {self.status}")
        if self.kind not in VALID_KINDS:
            raise ValueError(f"Invalid kind: {self.kind}")

    def to_dict(self):
        data = asdict(self)
        data["pinned"] = bool(self.pinned)
        return data

    @classmethod
    def from_row(cls, row):
        return cls(
            tile_id=row["tile_id"],
            title=row["title"],
            subtitle=row["subtitle"],
            category=row["category"],
            kind=row["kind"],
            target_page=row["target_page"],
            storage_label=row["storage_label"],
            schedule_label=row["schedule_label"],
            status=row["status"],
            metric_label=row["metric_label"],
            metric_value=row["metric_value"],
            detail_text=row["detail_text"],
            pinned=bool(row["pinned"]),
            sort_order=int(row["sort_order"]),
            config=json.loads(row["config_json"] or "{}"),
            updated_utc=row["updated_utc"],
        )


@dataclass
class ConsolePage:
    """Represents an embedded page in the Kindle-style console pager."""

    page_id: str
    title: str
    nav_label: str
    shortcut_key: str
    template_kind: str
    sort_order: int = 100
    is_enabled: bool = True

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_row(cls, row):
        return cls(
            page_id=row["page_id"],
            title=row["title"],
            nav_label=row["nav_label"],
            shortcut_key=row["shortcut_key"],
            template_kind=row["template_kind"],
            sort_order=int(row["sort_order"]),
            is_enabled=bool(row["is_enabled"]),
        )


DEFAULT_PAGES = (
    ConsolePage("home", "OS Home Grid", "Home", "1", "grid_home", 10),
    ConsolePage("trading", "Paper Trading Bot", "Trading Bot", "2", "trading_bot", 20),
    ConsolePage("lab", "Strategy Tests", "Strategy Tests", "3", "strategy_tests", 30),
    ConsolePage("research", "Filings & News", "Filings & News", "4", "filings_news", 40),
    ConsolePage("ops", "System Health", "System Health", "5", "system_health", 50),
    ConsolePage("fit-dash", "Fit Dashboard", "Fit Dash", "6", "fit_dash", 60),
)

DEFAULT_TILES = (
    ConsoleTile(
        tile_id="trading-bot",
        title="Paper Trading Bot",
        subtitle="SPY & 4-Fund Rotation",
        category="app",
        kind="internal_page",
        target_page="trading",
        storage_label="Cloud SQLite",
        schedule_label="Mon-Fri 5:15 PM ET",
        status="live",
        metric_label="Bot Account",
        metric_value="LIVE",
        detail_text="Simulated cash-only SPY + 4-fund cohort runner. Strategy paused until Monday.",
        pinned=True,
        sort_order=10,
        config={"hydrate": "trading", "span": "2x2"},
    ),
    ConsoleTile(
        tile_id="stock-watchlist",
        title="Stock Watchlist",
        subtitle="External Live Quotes",
        category="app",
        kind="metric",
        target_page="",
        storage_label="Yahoo Finance",
        schedule_label="On Demand",
        status="live",
        metric_label="Tracked",
        metric_value="4 TICKERS",
        detail_text="Custom tickers with external market quotes.",
        pinned=True,
        sort_order=15,
        config={"hydrate": "watchlist", "span": "2x1"},
    ),
    ConsoleTile(
        tile_id="strategy-tests",
        title="Strategy Testing Lab",
        subtitle="Historical Simulations",
        category="app",
        kind="internal_page",
        target_page="lab",
        storage_label="Cloud SQLite",
        schedule_label="Batch Replay",
        status="live",
        metric_label="Passed Gate",
        metric_value="0 / 0",
        detail_text="After-fee backtests comparing rule variants against cash and buy-and-hold.",
        pinned=True,
        sort_order=20,
        config={"hydrate": "lab", "span": "2x1"},
    ),
    ConsoleTile(
        tile_id="filings-news",
        title="Filings, News & AI",
        subtitle="EDGAR, Headlines, Signals",
        category="app",
        kind="internal_page",
        target_page="research",
        storage_label="Cloud SQLite",
        schedule_label="Every 2 Hours",
        status="live",
        metric_label="Saved Items",
        metric_value="0",
        detail_text="SEC EDGAR filings, market news wire, arXiv feed, and parsed AI takeaways.",
        pinned=True,
        sort_order=30,
        config={"hydrate": "research"},
    ),
    ConsoleTile(
        tile_id="system-health",
        title="System Health & Alerts",
        subtitle="Watchdogs & Diagnostics",
        category="service",
        kind="internal_page",
        target_page="ops",
        storage_label="Cloud Server",
        schedule_label="Live Check",
        status="live",
        metric_label="Status",
        metric_value="OK",
        detail_text="Monitors paper runs, research timers, unconfirmed intents, and feed freshness.",
        pinned=True,
        sort_order=40,
        config={"hydrate": "ops"},
    ),
    ConsoleTile(
        tile_id="fit-dashboard",
        title="Fit Dashboard",
        subtitle="Workouts & Weight Log",
        category="app",
        kind="internal_page",
        target_page="fit-dash",
        storage_label="Console SQLite",
        schedule_label="Manual",
        status="live",
        metric_label="Status",
        metric_value="READY",
        detail_text="Workout minutes, calories, and weigh-ins.",
        pinned=True,
        sort_order=50,
        config={"hydrate": "fit", "span": "2x1"},
    ),
    ConsoleTile(
        tile_id="droplet-server",
        title="Azure VM Server",
        subtitle="Canada Central · Arm64 · Ubuntu 24.04",
        category="server",
        kind="internal_page",
        target_page="ops",
        storage_label="Azure Arm64",
        schedule_label="Always On",
        status="live",
        metric_label="Web Port",
        metric_value="127.0.0.1:8817",
        detail_text="Hosts trading-paper-web, daily trading timers, and Life Agent services.",
        pinned=False,
        sort_order=70,
    ),
    ConsoleTile(
        tile_id="life-agent",
        title="Life Agent Services",
        subtitle="API & Background Worker",
        category="service",
        kind="internal_page",
        target_page="ops",
        storage_label="Azure Systemd",
        schedule_label="Always On",
        status="live",
        metric_label="Co-Hosted",
        metric_value="ACTIVE",
        detail_text="Separate systemd services sharing the Azure VM.",
        pinned=False,
        sort_order=80,
    ),
    ConsoleTile(
        tile_id="local-rtx3070",
        title="PC Workstation",
        subtitle="RTX 3070 · Local LLM & Dev",
        category="device",
        kind="metric",
        target_page="",
        storage_label="Windows",
        schedule_label="Heartbeat",
        status="standby",
        metric_label="Role",
        metric_value="LOCAL GPU",
        detail_text="Live PC CPU, GPU, VRAM, RAM, and dev server telemetry when online.",
        pinned=False,
        sort_order=90,
        config={"hydrate": "device", "device_id": "pc-workstation"},
    ),
    ConsoleTile(
        tile_id="laptop-node",
        title="Laptop",
        subtitle="Mobile Dev & Console",
        category="device",
        kind="metric",
        target_page="",
        storage_label="Windows 11",
        schedule_label="Heartbeat",
        status="standby",
        metric_label="Role",
        metric_value="LAPTOP",
        detail_text="Live Laptop CPU, RAM, disk, and dev port status whenever awake.",
        pinned=False,
        sort_order=92,
        config={"hydrate": "device", "device_id": "laptop"},
    ),
    ConsoleTile(
        tile_id="ym-sanctum",
        title="YM-Sanctum",
        subtitle="iMac 27\" · Arch Linux LTS",
        category="device",
        kind="metric",
        target_page="",
        storage_label="Arch Linux",
        schedule_label="Heartbeat",
        status="standby",
        metric_label="Role",
        metric_value="SANCTUM",
        detail_text="Live iMac CPU, RAM, ZRAM, disk, thermal, and service telemetry over Tailscale.",
        pinned=False,
        sort_order=94,
        config={"hydrate": "device", "device_id": "ym-sanctum"},
    ),
    ConsoleTile(
        tile_id="ssh-tunnel-net",
        title="Tailscale HTTPS",
        subtitle="Private Tailnet · Zero Public Ports",
        category="network",
        kind="internal_page",
        target_page="ops",
        storage_label="Tailscale Serve",
        schedule_label="Always On",
        status="live",
        metric_label="Access",
        metric_value="PRIVATE HTTPS",
        detail_text="Tailscale Serve provides HTTPS access to the console within the tailnet.",
        pinned=False,
        sort_order=100,
    ),
    ConsoleTile(
        tile_id="eod-brief",
        title="Evening Brief (/eod)",
        subtitle="Daily Printable Summary",
        category="app",
        kind="external_link",
        target_page="/eod",
        storage_label="Server Route",
        schedule_label="Daily Close",
        status="live",
        metric_label="Route",
        metric_value="/eod",
        detail_text="Clean end-of-day snapshot for bot performance, research, and alerts.",
        pinned=False,
        sort_order=110,
    ),
    ConsoleTile(
        tile_id="os-notes",
        title="Console Scratchpad",
        subtitle="Pinned Operator Notes",
        category="custom",
        kind="note",
        target_page="",
        storage_label="Console SQLite",
        schedule_label="Manual",
        status="live",
        metric_label="Mode",
        metric_value="EDITABLE",
        detail_text="Trading strategy paused until Monday. Main OS shell active on /hub.",
        pinned=False,
        sort_order=120,
    ),
)


DEFAULT_WATCHLIST = (
    ("SPY", "S&P 500 ETF", 10),
    ("AAPL", "Apple", 20),
    ("NVDA", "Nvidia", 30),
    ("MSFT", "Microsoft", 40),
)


class TileStore:
    """Manages persistent storage of YM // Console tiles and pages in SQLite."""

    def __init__(self, db_path):
        self.db_path = Path(db_path)
        self._inbox_ready = False

    def _connect(self, readonly=False):
        if readonly:
            uri = self.db_path.resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        else:
            conn = sqlite3.connect(self.db_path, timeout=2.0)
        conn.row_factory = sqlite3.Row
        return conn

    def initialize(self):
        """Create schema if needed and seed default OS pages and tiles idempotently."""
        self._initialize_schema()
        self._inbox_ready = True

    def _initialize_schema(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pages (
                    page_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    nav_label TEXT NOT NULL,
                    shortcut_key TEXT NOT NULL DEFAULT '',
                    template_kind TEXT NOT NULL DEFAULT 'app_slot',
                    sort_order INTEGER NOT NULL DEFAULT 100,
                    is_enabled INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS tiles (
                    tile_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    subtitle TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT 'app',
                    kind TEXT NOT NULL DEFAULT 'internal_page',
                    target_page TEXT NOT NULL DEFAULT '',
                    storage_label TEXT NOT NULL DEFAULT 'Local',
                    schedule_label TEXT NOT NULL DEFAULT 'On Demand',
                    status TEXT NOT NULL DEFAULT 'standby',
                    metric_label TEXT NOT NULL DEFAULT '',
                    metric_value TEXT NOT NULL DEFAULT '',
                    detail_text TEXT NOT NULL DEFAULT '',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    sort_order INTEGER NOT NULL DEFAULT 100,
                    config_json TEXT NOT NULL DEFAULT '{}',
                    updated_utc TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS watchlist (
                    symbol TEXT PRIMARY KEY,
                    label TEXT NOT NULL DEFAULT '',
                    sort_order INTEGER NOT NULL DEFAULT 100,
                    added_utc TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS watchlist_quotes (
                    symbol TEXT PRIMARY KEY,
                    price_cents INTEGER NOT NULL DEFAULT 0,
                    prev_close_cents INTEGER NOT NULL DEFAULT 0,
                    change_bps INTEGER NOT NULL DEFAULT 0,
                    market_state TEXT NOT NULL DEFAULT 'UNKNOWN',
                    as_of_utc TEXT NOT NULL DEFAULT '',
                    fetched_utc TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'yahoo',
                    error TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS inbox_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL DEFAULT '',
                    body TEXT NOT NULL CHECK(length(trim(body)) > 0),
                    source TEXT NOT NULL DEFAULT 'console',
                    status TEXT NOT NULL DEFAULT 'new'
                        CHECK(status IN ('new','read','snoozed','done','archived')),
                    snoozed_until TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    resolved_at TEXT
                );
                CREATE TABLE IF NOT EXISTS external_cache (
                    source_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    fetched_utc TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS fit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    log_date TEXT NOT NULL,
                    entry_kind TEXT NOT NULL DEFAULT 'workout',
                    category TEXT NOT NULL DEFAULT 'other',
                    activity TEXT NOT NULL,
                    duration_min INTEGER NOT NULL DEFAULT 0,
                    calories INTEGER NOT NULL DEFAULT 0,
                    sets INTEGER,
                    reps INTEGER,
                    load_lbs REAL,
                    distance_mi REAL,
                    weight_lbs REAL,
                    body_fat_pct REAL,
                    sleep_hours REAL,
                    steps INTEGER,
                    recovery_pct INTEGER,
                    hrv_ms REAL,
                    rhr_bpm INTEGER,
                    strain REAL,
                    avg_hr INTEGER,
                    max_hr INTEGER,
                    sleep_perf_pct INTEGER,
                    sleep_onset TEXT NOT NULL DEFAULT '',
                    wake_onset TEXT NOT NULL DEFAULT '',
                    sleep_consistency_pct INTEGER,
                    notes TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'manual',
                    created_utc TEXT NOT NULL,
                    updated_utc TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS fit_goals (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    weekly_minutes_goal INTEGER NOT NULL DEFAULT 150,
                    weekly_workouts_goal INTEGER NOT NULL DEFAULT 4,
                    weekly_strength_goal INTEGER NOT NULL DEFAULT 3,
                    daily_steps_goal INTEGER NOT NULL DEFAULT 8000,
                    daily_calories_goal INTEGER NOT NULL DEFAULT 400,
                    daily_sleep_goal REAL NOT NULL DEFAULT 7.5,
                    target_bedtime TEXT NOT NULL DEFAULT '00:00',
                    target_weight_lbs REAL,
                    updated_utc TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS devices_v1 (
                    device_id TEXT PRIMARY KEY,
                    hostname TEXT NOT NULL DEFAULT '',
                    role TEXT NOT NULL DEFAULT '',
                    os_name TEXT NOT NULL DEFAULT '',
                    tailscale_ip TEXT NOT NULL DEFAULT '',
                    cpu_pct REAL NOT NULL DEFAULT 0.0,
                    ram_used_gb REAL NOT NULL DEFAULT 0.0,
                    ram_total_gb REAL NOT NULL DEFAULT 0.0,
                    gpu_name TEXT NOT NULL DEFAULT '',
                    gpu_util_pct REAL,
                    gpu_temp_c REAL,
                    gpu_vram_used_mb INTEGER,
                    gpu_vram_total_mb INTEGER,
                    disk_free_gb REAL NOT NULL DEFAULT 0.0,
                    disk_total_gb REAL NOT NULL DEFAULT 0.0,
                    uptime_hours REAL NOT NULL DEFAULT 0.0,
                    top_processes_json TEXT NOT NULL DEFAULT '[]',
                    dev_ports_json TEXT NOT NULL DEFAULT '[]',
                    last_seen_utc TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS device_history_v1 (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device_id TEXT NOT NULL,
                    recorded_utc TEXT NOT NULL,
                    cpu_pct REAL NOT NULL DEFAULT 0.0,
                    ram_used_gb REAL NOT NULL DEFAULT 0.0,
                    gpu_util_pct REAL,
                    gpu_temp_c REAL
                );
                CREATE INDEX IF NOT EXISTS idx_device_history_dev_id
                    ON device_history_v1(device_id, id DESC);
            """)
            FleetSyncStore(db).init_tables()
            self._migrate_fit_schema(db)
            self._migrate_device_tiles(db)
            self._migrate_device_extended_schema(db)
            self._migrate_cloud_tiles(db)
            if not db.execute("SELECT value FROM meta WHERE key = 'watchlist_seeded'").fetchone():
                now_iso = _utc_now_iso()
                for sym, lbl, order in DEFAULT_WATCHLIST:
                    db.execute(
                        "INSERT OR IGNORE INTO watchlist (symbol, label, sort_order, added_utc) VALUES (?, ?, ?, ?)",
                        (sym, lbl, order, now_iso),
                    )
                db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('watchlist_seeded', '1')")
            seeded = db.execute(
                "SELECT value FROM meta WHERE key = 'defaults_seeded'"
            ).fetchone()
            if seeded:
                return
            for page in DEFAULT_PAGES:
                db.execute(
                    """INSERT OR IGNORE INTO pages
                       (page_id, title, nav_label, shortcut_key, template_kind, sort_order, is_enabled)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        page.page_id,
                        page.title,
                        page.nav_label,
                        page.shortcut_key,
                        page.template_kind,
                        page.sort_order,
                        1 if page.is_enabled else 0,
                    ),
                )
            for tile in DEFAULT_TILES:
                db.execute(
                    """INSERT OR IGNORE INTO tiles
                       (tile_id, title, subtitle, category, kind, target_page, storage_label,
                        schedule_label, status, metric_label, metric_value, detail_text,
                        pinned, sort_order, config_json, updated_utc)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        tile.tile_id,
                        tile.title,
                        tile.subtitle,
                        tile.category,
                        tile.kind,
                        tile.target_page,
                        tile.storage_label,
                        tile.schedule_label,
                        tile.status,
                        tile.metric_label,
                        tile.metric_value,
                        tile.detail_text,
                        1 if tile.pinned else 0,
                        tile.sort_order,
                        json.dumps(tile.config),
                        tile.updated_utc,
                    ),
                )
            db.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('defaults_seeded', '1')"
            )

    def _read_watchlist_rows(self, db):
        rows = db.execute(
            """SELECT w.symbol, w.label, w.sort_order, w.added_utc,
                      q.price_cents, q.prev_close_cents, q.change_bps,
                      q.market_state, q.as_of_utc, q.fetched_utc, q.source, q.error
               FROM watchlist w
               LEFT JOIN watchlist_quotes q ON q.symbol = w.symbol
               ORDER BY w.sort_order ASC, w.symbol ASC"""
        ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _read_external_rows(db):
        rows = db.execute("SELECT source_id, payload_json, fetched_utc, error FROM external_cache").fetchall()
        out = {}
        for r in rows:
            try:
                data = json.loads(r["payload_json"] or "{}")
            except ValueError:
                data = {}
            data["_fetched_utc"] = r["fetched_utc"]
            if r["error"]:
                data["error"] = r["error"]
            out[r["source_id"]] = data
        return out

    _FIT_COLUMNS = (
        "id", "log_date", "entry_kind", "category", "activity",
        "duration_min", "calories", "sets", "reps", "load_lbs", "distance_mi",
        "weight_lbs", "body_fat_pct", "sleep_hours", "steps",
        "recovery_pct", "hrv_ms", "rhr_bpm", "strain", "avg_hr", "max_hr",
        "sleep_perf_pct", "sleep_onset", "wake_onset", "sleep_consistency_pct",
        "notes", "source", "created_utc", "updated_utc",
    )

    _FIT_MIGRATIONS = (
        ("entry_kind", "TEXT NOT NULL DEFAULT 'workout'"),
        ("category", "TEXT NOT NULL DEFAULT 'other'"),
        ("sets", "INTEGER"),
        ("reps", "INTEGER"),
        ("load_lbs", "REAL"),
        ("distance_mi", "REAL"),
        ("body_fat_pct", "REAL"),
        ("sleep_hours", "REAL"),
        ("steps", "INTEGER"),
        ("recovery_pct", "INTEGER"),
        ("hrv_ms", "REAL"),
        ("rhr_bpm", "INTEGER"),
        ("strain", "REAL"),
        ("avg_hr", "INTEGER"),
        ("max_hr", "INTEGER"),
        ("sleep_perf_pct", "INTEGER"),
        ("sleep_onset", "TEXT NOT NULL DEFAULT ''"),
        ("wake_onset", "TEXT NOT NULL DEFAULT ''"),
        ("sleep_consistency_pct", "INTEGER"),
        ("source", "TEXT NOT NULL DEFAULT 'manual'"),
        ("updated_utc", "TEXT NOT NULL DEFAULT ''"),
    )

    _FIT_GOALS_MIGRATIONS = (
        ("weekly_strength_goal", "INTEGER NOT NULL DEFAULT 3"),
        ("target_bedtime", "TEXT NOT NULL DEFAULT '00:00'"),
    )

    @classmethod
    def _migrate_fit_schema(cls, db):
        """Idempotently add new fit_logs and fit_goals columns and seed default fit_goals."""
        existing = {row["name"] for row in db.execute("PRAGMA table_info(fit_logs)").fetchall()}
        for col_name, col_def in cls._FIT_MIGRATIONS:
            if col_name not in existing:
                db.execute(f"ALTER TABLE fit_logs ADD COLUMN {col_name} {col_def}")
        goal_cols = {row["name"] for row in db.execute("PRAGMA table_info(fit_goals)").fetchall()}
        for col_name, col_def in cls._FIT_GOALS_MIGRATIONS:
            if col_name not in goal_cols:
                db.execute(f"ALTER TABLE fit_goals ADD COLUMN {col_name} {col_def}")
        db.execute("CREATE INDEX IF NOT EXISTS idx_fit_logs_date ON fit_logs(log_date DESC, id DESC)")
        defaults = FitGoals()
        db.execute(
            """INSERT OR IGNORE INTO fit_goals
               (id, weekly_minutes_goal, weekly_workouts_goal, weekly_strength_goal,
                daily_steps_goal, daily_calories_goal, daily_sleep_goal,
                target_bedtime, target_weight_lbs, updated_utc)
               VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                defaults.weekly_minutes_goal,
                defaults.weekly_workouts_goal,
                defaults.weekly_strength_goal,
                defaults.daily_steps_goal,
                defaults.daily_calories_goal,
                defaults.daily_sleep_goal,
                defaults.target_bedtime,
                defaults.target_weight_lbs,
                _utc_now_iso(),
            ),
        )

    @classmethod
    def _read_fit_rows(cls, db, limit=1000):
        cols = ", ".join(cls._FIT_COLUMNS)
        sql = f"SELECT {cols} FROM fit_logs ORDER BY log_date DESC, id DESC"
        if limit is not None:
            rows = db.execute(sql + " LIMIT ?", (int(limit),)).fetchall()
        else:
            rows = db.execute(sql).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _read_fit_goals(db):
        row = db.execute(
            """SELECT weekly_minutes_goal, weekly_workouts_goal, weekly_strength_goal,
                      daily_steps_goal, daily_calories_goal, daily_sleep_goal,
                      target_bedtime, target_weight_lbs, updated_utc
               FROM fit_goals WHERE id = 1"""
        ).fetchone()
        if not row:
            return FitGoals().to_dict()
        return FitGoals(
            weekly_minutes_goal=int(row["weekly_minutes_goal"]),
            weekly_workouts_goal=int(row["weekly_workouts_goal"]),
            weekly_strength_goal=int(row["weekly_strength_goal"]),
            daily_steps_goal=int(row["daily_steps_goal"]),
            daily_calories_goal=int(row["daily_calories_goal"]),
            daily_sleep_goal=float(row["daily_sleep_goal"]),
            target_bedtime=row["target_bedtime"] or "00:00",
            target_weight_lbs=float(row["target_weight_lbs"]) if row["target_weight_lbs"] is not None else None,
            updated_utc=row["updated_utc"] or "",
        ).to_dict()

    @staticmethod
    def _migrate_device_tiles(db):
        """Idempotently upgrade PC Workstation tile and seed Laptop tile on existing DBs."""
        row = db.execute("SELECT title, config_json FROM tiles WHERE tile_id = 'local-rtx3070'").fetchone()
        if row:
            try:
                cfg = json.loads(row["config_json"] or "{}")
            except ValueError:
                cfg = {}
            if row["title"] == "RTX 3070 Desktop" or cfg.get("hydrate") != "device":
                cfg["hydrate"] = "device"
                cfg.setdefault("device_id", "pc-workstation")
                db.execute(
                    """UPDATE tiles SET title = 'PC Workstation', schedule_label = 'Heartbeat',
                       config_json = ?, updated_utc = ? WHERE tile_id = 'local-rtx3070'""",
                    (json.dumps(cfg), _utc_now_iso()),
                )
        for tile in DEFAULT_TILES:
            if tile.tile_id in ("local-rtx3070", "laptop-node", "ym-sanctum"):
                db.execute(
                    """INSERT OR IGNORE INTO tiles
                       (tile_id, title, subtitle, category, kind, target_page, storage_label,
                        schedule_label, status, metric_label, metric_value, detail_text,
                        pinned, sort_order, config_json, updated_utc)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        tile.tile_id, tile.title, tile.subtitle, tile.category, tile.kind,
                        tile.target_page, tile.storage_label, tile.schedule_label, tile.status,
                        tile.metric_label, tile.metric_value, tile.detail_text,
                        1 if tile.pinned else 0, tile.sort_order, json.dumps(tile.config),
                        tile.updated_utc,
                    ),
                )

    @staticmethod
    def _migrate_cloud_tiles(db):
        """Replace legacy default copy on existing tiles while preserving custom fields."""
        if db.execute("SELECT 1 FROM meta WHERE key = 'cloud_tiles_rebranded'").fetchone():
            return
        previous = {
            "droplet-server": {
                "title": "DO Droplet Server",
                "subtitle": "Private VPS · Ubuntu 24.04",
                "storage_label": "1 vCPU · 961 MiB",
            },
            "life-agent": {
                "storage_label": "Droplet Systemd",
                "detail_text": "Separate systemd services sharing the DigitalOcean droplet.",
            },
            "ssh-tunnel-net": {
                "title": "Private SSH Tunnel",
                "subtitle": "Loopback Bridge 8817",
                "storage_label": "OpenSSH",
                "schedule_label": "Watchdog",
                "metric_label": "Endpoint",
                "metric_value": "PORT 8817",
                "detail_text": "Encrypted local port forward from Windows desktop to droplet loopback.",
            },
        }
        for tile in DEFAULT_TILES:
            for field, old_value in previous.get(tile.tile_id, {}).items():
                db.execute(
                    f"UPDATE tiles SET {field} = ? WHERE tile_id = ? AND {field} = ?",
                    (getattr(tile, field), tile.tile_id, old_value),
                )
        db.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('cloud_tiles_rebranded', '1')")

    @staticmethod
    def _format_last_seen(age_seconds):
        if age_seconds <= DEVICE_ONLINE_SECONDS:
            return "Just now"
        mins = int(age_seconds // 60)
        if mins < 60:
            return f"{mins}m ago"
        hrs = mins // 60
        if hrs < 24:
            return f"{hrs}h ago"
        return f"{hrs // 24}d ago"

    @staticmethod
    def _migrate_device_extended_schema(db):
        """Idempotently add extended Linux telemetry columns to existing devices_v1 tables."""
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='devices_v1'").fetchone():
            return
        existing = {row[1] for row in db.execute("PRAGMA table_info(devices_v1)").fetchall()}
        additions = (
            ("kernel_version", "TEXT NOT NULL DEFAULT ''"),
            ("cpu_temp_c", "REAL"),
            ("swap_used_gb", "REAL"),
            ("swap_total_gb", "REAL"),
            ("zram_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("home_disk_free_gb", "REAL"),
            ("home_disk_total_gb", "REAL"),
            ("disk_health", "TEXT NOT NULL DEFAULT ''"),
            ("disk_temp_c", "REAL"),
            ("services_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("gpu_accelerated", "INTEGER"),
            ("opengl_version", "TEXT NOT NULL DEFAULT ''"),
            ("poll_mode", "TEXT NOT NULL DEFAULT ''"),
        )
        for col, ddl in additions:
            if col not in existing:
                db.execute(f"ALTER TABLE devices_v1 ADD COLUMN {col} {ddl}")

    @classmethod
    def _read_devices(cls, db, *, now=None, history_limit=40, device_id=None):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='devices_v1'").fetchone():
            return []
        cur_dt = now or datetime.now(timezone.utc)
        if cur_dt.tzinfo is None:
            cur_dt = cur_dt.replace(tzinfo=timezone.utc)
        if device_id is None:
            rows = db.execute("SELECT * FROM devices_v1 ORDER BY device_id ASC").fetchall()
        else:
            rows = db.execute("SELECT * FROM devices_v1 WHERE device_id = ?", (device_id,)).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            try:
                seen_dt = datetime.fromisoformat(str(item.get("last_seen_utc") or "").replace("Z", "+00:00"))
                if seen_dt.tzinfo is None:
                    seen_dt = seen_dt.replace(tzinfo=timezone.utc)
                age_sec = max(0.0, (cur_dt - seen_dt).total_seconds())
            except ValueError:
                age_sec = 10**9
            online = age_sec <= DEVICE_ONLINE_SECONDS
            item["online"] = online
            item["status"] = "online" if online else "offline"
            item["age_seconds"] = round(age_sec, 1)
            item["last_seen_label"] = cls._format_last_seen(age_sec)
            try:
                item["top_processes"] = json.loads(item.pop("top_processes_json", "[]") or "[]")
            except ValueError:
                item["top_processes"] = []
            try:
                item["dev_ports"] = json.loads(item.pop("dev_ports_json", "[]") or "[]")
            except ValueError:
                item["dev_ports"] = []
            try:
                parsed_zram = json.loads(item.pop("zram_json", "{}") or "{}")
                item["zram"] = parsed_zram if isinstance(parsed_zram, dict) else {}
            except ValueError:
                item["zram"] = {}
            try:
                parsed_services = json.loads(item.pop("services_json", "{}") or "{}")
                item["services"] = parsed_services if isinstance(parsed_services, dict) else {}
            except ValueError:
                item["services"] = {}
            if item.get("gpu_accelerated") is not None:
                item["gpu_accelerated"] = bool(item["gpu_accelerated"])
            hist_rows = db.execute(
                """SELECT recorded_utc, cpu_pct, ram_used_gb, gpu_util_pct, gpu_temp_c
                   FROM device_history_v1 WHERE device_id = ?
                   ORDER BY id DESC LIMIT ?""",
                (item["device_id"], int(history_limit)),
            ).fetchall()
            item["history"] = [dict(h) for h in reversed(hist_rows)]
            out.append(item)
        return out

    def list_devices(self, now=None, history_limit=40):
        self.initialize()
        with closing(self._connect(readonly=True)) as db:
            return self._read_devices(db, now=now, history_limit=history_limit)

    def get_focus(self):
        self.initialize()
        with closing(self._connect(readonly=True)) as db:
            return FleetSyncStore(db).get_focus()

    def list_focus_events(self, *, start_utc=None, end_utc=None, limit=500):
        self.initialize()
        with closing(self._connect(readonly=True)) as db:
            return FleetSyncStore(db).list_focus_events(start_utc=start_utc, end_utc=end_utc, limit=limit)

    def set_focus(self, payload):
        if not isinstance(payload, dict) or not isinstance(payload.get("enabled"), bool):
            raise ValueError("enabled must be a boolean")
        scope = payload.get("scope", "all")
        updated_by = payload.get("updated_by", "web")
        if not all(isinstance(value, str) and value.strip() for value in (scope, updated_by)):
            raise ValueError("scope and updated_by must be nonempty strings")
        self.initialize()
        with closing(self._connect()) as db:
            return FleetSyncStore(db).set_focus(payload["enabled"], scope=scope.strip(), updated_by=updated_by.strip())

    def upsert_device_heartbeat(self, payload, now=None):
        """Persist a heartbeat and return the legacy device record."""
        return self.sync_device_heartbeat(payload, now=now)["device"]

    def sync_device_heartbeat(self, payload, now=None):
        """Persist both heartbeat formats and return the shared focus state."""
        self.initialize()
        p = payload if isinstance(payload, dict) else {}
        dev_id = _slugify(str(p.get("device_id") or p.get("hostname") or "device"))[:40]
        cur_dt = now or datetime.now(timezone.utc)
        if cur_dt.tzinfo is None:
            cur_dt = cur_dt.replace(tzinfo=timezone.utc)
        stamp = cur_dt.isoformat(timespec="seconds")
        procs = p.get("top_processes") if isinstance(p.get("top_processes"), list) else []
        ports = p.get("dev_ports") if isinstance(p.get("dev_ports"), list) else []
        cpu_pct = round(float(p.get("cpu_pct") or 0.0), 1)
        ram_used = round(float(p.get("ram_used_gb") or 0.0), 2)
        ram_tot = round(float(p.get("ram_total_gb") or 0.0), 2)
        gpu_util = float(p["gpu_util_pct"]) if p.get("gpu_util_pct") is not None else None
        gpu_temp = float(p["gpu_temp_c"]) if p.get("gpu_temp_c") is not None else None
        vram_used = int(p["gpu_vram_used_mb"]) if p.get("gpu_vram_used_mb") is not None else None
        vram_tot = int(p["gpu_vram_total_mb"]) if p.get("gpu_vram_total_mb") is not None else None
        disk_free = round(float(p.get("disk_free_gb") or 0.0), 1)
        disk_total = round(float(p.get("disk_total_gb") or 0.0), 1)

        def opt_float(name):
            val = p.get(name)
            if val is None or val == "":
                return None
            num = float(val)
            if not math.isfinite(num):
                raise ValueError(f"{name} must be a finite number")
            return round(num, 2)

        cpu_temp = opt_float("cpu_temp_c")
        swap_used = opt_float("swap_used_gb")
        swap_total = opt_float("swap_total_gb")
        home_free = opt_float("home_disk_free_gb")
        home_total = opt_float("home_disk_total_gb")
        disk_temp = opt_float("disk_temp_c")
        zram = p.get("zram") if isinstance(p.get("zram"), dict) else {}
        services = p.get("services") if isinstance(p.get("services"), dict) else {}
        clean_services = {str(k)[:60]: str(v)[:24] for k, v in list(services.items())[:24]}
        gpu_accel = None if p.get("gpu_accelerated") is None else int(bool(p.get("gpu_accelerated")))
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT INTO devices_v1
                   (device_id, hostname, role, os_name, tailscale_ip, cpu_pct, ram_used_gb,
                    ram_total_gb, gpu_name, gpu_util_pct, gpu_temp_c, gpu_vram_used_mb,
                    gpu_vram_total_mb, disk_free_gb, disk_total_gb, uptime_hours,
                    top_processes_json, dev_ports_json, last_seen_utc,
                    kernel_version, cpu_temp_c, swap_used_gb, swap_total_gb, zram_json,
                    home_disk_free_gb, home_disk_total_gb, disk_health, disk_temp_c,
                    services_json, gpu_accelerated, opengl_version, poll_mode)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                           ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(device_id) DO UPDATE SET
                     hostname = excluded.hostname,
                     role = excluded.role,
                     os_name = excluded.os_name,
                     tailscale_ip = excluded.tailscale_ip,
                     cpu_pct = excluded.cpu_pct,
                     ram_used_gb = excluded.ram_used_gb,
                     ram_total_gb = excluded.ram_total_gb,
                     gpu_name = excluded.gpu_name,
                     gpu_util_pct = excluded.gpu_util_pct,
                     gpu_temp_c = excluded.gpu_temp_c,
                     gpu_vram_used_mb = excluded.gpu_vram_used_mb,
                     gpu_vram_total_mb = excluded.gpu_vram_total_mb,
                     disk_free_gb = excluded.disk_free_gb,
                     disk_total_gb = excluded.disk_total_gb,
                     uptime_hours = excluded.uptime_hours,
                     top_processes_json = excluded.top_processes_json,
                     dev_ports_json = excluded.dev_ports_json,
                     last_seen_utc = excluded.last_seen_utc,
                     kernel_version = excluded.kernel_version,
                     cpu_temp_c = excluded.cpu_temp_c,
                     swap_used_gb = excluded.swap_used_gb,
                     swap_total_gb = excluded.swap_total_gb,
                     zram_json = excluded.zram_json,
                     home_disk_free_gb = excluded.home_disk_free_gb,
                     home_disk_total_gb = excluded.home_disk_total_gb,
                     disk_health = excluded.disk_health,
                     disk_temp_c = excluded.disk_temp_c,
                     services_json = excluded.services_json,
                     gpu_accelerated = excluded.gpu_accelerated,
                     opengl_version = excluded.opengl_version,
                     poll_mode = excluded.poll_mode""",
                (
                    dev_id,
                    str(p.get("hostname") or dev_id)[:60],
                    str(p.get("role") or "Device")[:40],
                    str(p.get("os_name") or "")[:40],
                    str(p.get("tailscale_ip") or "")[:45],
                    cpu_pct,
                    ram_used,
                    ram_tot,
                    str(p.get("gpu_name") or "")[:80],
                    gpu_util,
                    gpu_temp,
                    vram_used,
                    vram_tot,
                    disk_free,
                    disk_total,
                    round(float(p.get("uptime_hours") or 0.0), 1),
                    json.dumps(procs[:12]),
                    json.dumps(ports[:16]),
                    stamp,
                    str(p.get("kernel_version") or "")[:40],
                    cpu_temp,
                    swap_used,
                    swap_total,
                    json.dumps(zram),
                    home_free,
                    home_total,
                    str(p.get("disk_health") or "")[:24],
                    disk_temp,
                    json.dumps(clean_services),
                    gpu_accel,
                    str(p.get("opengl_version") or "")[:40],
                    str(p.get("poll_mode") or "")[:16],
                ),
            )
            db.execute(
                """INSERT INTO device_history_v1
                   (device_id, recorded_utc, cpu_pct, ram_used_gb, gpu_util_pct, gpu_temp_c)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (dev_id, stamp, cpu_pct, ram_used, gpu_util, gpu_temp),
            )
            db.execute(
                """DELETE FROM device_history_v1
                   WHERE device_id = ? AND id NOT IN (
                     SELECT id FROM device_history_v1 WHERE device_id = ?
                     ORDER BY id DESC LIMIT ?
                   )""",
                (dev_id, dev_id, DEVICE_HISTORY_MAX_ROWS),
            )
            ack = FleetSyncStore(db).record_heartbeat({
                **p,
                "device_id": dev_id,
                "label": p.get("label") or p.get("role") or p.get("hostname"),
                "ram_pct": p.get("ram_pct", 100 * ram_used / ram_tot if ram_tot else None),
                "disk_pct": p.get("disk_pct", 100 * (disk_total - disk_free) / disk_total if disk_total else None),
                "vram_used_gb": p.get("vram_used_gb", vram_used / 1024 if vram_used is not None else None),
                "vram_total_gb": p.get("vram_total_gb", vram_tot / 1024 if vram_tot is not None else None),
            }, now=cur_dt, commit=False)
            device = self._read_devices(db, now=cur_dt, device_id=dev_id)[0]
            return {**ack, "device": device}

    def _safe_read_state(self):
        if not self.db_path.exists():
            try:
                self.initialize()
            except (sqlite3.Error, OSError):
                return self._fallback_state(writable=False)
        for attempt in range(2):
            try:
                with closing(self._connect(readonly=True)) as db:
                    pages = [
                        ConsolePage.from_row(r).to_dict()
                        for r in db.execute(
                            "SELECT * FROM pages WHERE is_enabled = 1 ORDER BY sort_order, page_id"
                        ).fetchall()
                    ]
                    tiles = [
                        ConsoleTile.from_row(r).to_dict()
                        for r in db.execute(
                            "SELECT * FROM tiles ORDER BY pinned DESC, sort_order ASC, title ASC"
                        ).fetchall()
                    ]
                    watchlist = self._read_watchlist_rows(db)
                    external = self._read_external_rows(db)
                    fit_all = self._read_fit_rows(db, limit=None)
                    fit_goals = self._read_fit_goals(db)
                    fit_summary = FitAnalytics.compute_summary(fit_all, fit_goals)
                    devices = self._read_devices(db)
                    fleet = FleetSyncStore(db)
                    focus = fleet.get_focus()
                    fleet_snapshot = fleet.get_snapshot()
                return {
                    "pages": pages or [p.to_dict() for p in DEFAULT_PAGES],
                    "tiles": tiles or [t.to_dict() for t in DEFAULT_TILES],
                    "watchlist": watchlist,
                    "external": external,
                    "devices": devices,
                    "focus": focus,
                    "fleet": fleet_snapshot,
                    "fit_logs": fit_all[:2500],
                    "fit_goals": fit_goals,
                    "fit_summary": fit_summary,
                    "categories": list(VALID_CATEGORIES),
                    "statuses": list(VALID_STATUSES),
                    "writable": self._is_writable(),
                }
            except sqlite3.OperationalError:
                if attempt == 0:
                    try:
                        self.initialize()
                        continue
                    except (sqlite3.Error, OSError):
                        break
                return self._fallback_state(writable=False)
            except sqlite3.Error:
                return self._fallback_state(writable=False)
        return self._fallback_state(writable=False)

    def _fallback_state(self, writable=False):
        return {
            "pages": [p.to_dict() for p in DEFAULT_PAGES],
            "tiles": [t.to_dict() for t in DEFAULT_TILES],
            "watchlist": [
                {"symbol": s, "label": l, "sort_order": o, "price_cents": 0, "change_bps": 0, "market_state": "PENDING"}
                for s, l, o in DEFAULT_WATCHLIST
            ],
            "external": {},
            "devices": [],
            "focus": {"enabled": False, "scope": "all", "updated_by": "", "updated_utc": ""},
            "fleet": [],
            "fit_logs": [],
            "fit_goals": FitGoals().to_dict(),
            "fit_summary": FitAnalytics.compute_summary([], FitGoals()),
            "categories": list(VALID_CATEGORIES),
            "statuses": list(VALID_STATUSES),
            "writable": writable,
        }

    def _is_writable(self):
        try:
            with closing(self._connect()) as db:
                db.execute("BEGIN IMMEDIATE")
                db.rollback()
            return True
        except (sqlite3.Error, OSError):
            return False

    def get_state(self):
        """Return full OS console state (pages, tiles, metadata)."""
        return self._safe_read_state()

    def list_tiles(self, category=None):
        state = self._safe_read_state()
        tiles = state["tiles"]
        if category and category != "all":
            return [t for t in tiles if t["category"] == category]
        return tiles

    def upsert_tile(self, payload):
        """Create or update a ConsoleTile from a dict payload and return saved dict."""
        self.initialize()
        raw_id = payload.get("tile_id") or _slugify(payload.get("title", ""))
        tile_id = _slugify(raw_id)
        tile = ConsoleTile(
            tile_id=tile_id,
            title=str(payload.get("title", "")).strip(),
            subtitle=str(payload.get("subtitle", "")).strip(),
            category=str(payload.get("category", "app")).strip().lower(),
            kind=str(payload.get("kind", "metric")).strip().lower(),
            target_page=str(payload.get("target_page", "")).strip(),
            storage_label=str(payload.get("storage_label", "Local")).strip() or "Local",
            schedule_label=str(payload.get("schedule_label", "On Demand")).strip() or "On Demand",
            status=str(payload.get("status", "standby")).strip().lower(),
            metric_label=str(payload.get("metric_label", "")).strip(),
            metric_value=str(payload.get("metric_value", "")).strip(),
            detail_text=str(payload.get("detail_text", "")).strip(),
            pinned=bool(payload.get("pinned", False)),
            sort_order=int(payload.get("sort_order", 150) or 150),
            config=payload.get("config") if isinstance(payload.get("config"), dict) else {},
            updated_utc=_utc_now_iso(),
        )
        tile.validate()
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT INTO tiles
                   (tile_id, title, subtitle, category, kind, target_page, storage_label,
                    schedule_label, status, metric_label, metric_value, detail_text,
                    pinned, sort_order, config_json, updated_utc)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(tile_id) DO UPDATE SET
                     title = excluded.title,
                     subtitle = excluded.subtitle,
                     category = excluded.category,
                     kind = excluded.kind,
                     target_page = excluded.target_page,
                     storage_label = excluded.storage_label,
                     schedule_label = excluded.schedule_label,
                     status = excluded.status,
                     metric_label = excluded.metric_label,
                     metric_value = excluded.metric_value,
                     detail_text = excluded.detail_text,
                     pinned = excluded.pinned,
                     sort_order = excluded.sort_order,
                     config_json = excluded.config_json,
                     updated_utc = excluded.updated_utc""",
                (
                    tile.tile_id,
                    tile.title,
                    tile.subtitle,
                    tile.category,
                    tile.kind,
                    tile.target_page,
                    tile.storage_label,
                    tile.schedule_label,
                    tile.status,
                    tile.metric_label,
                    tile.metric_value,
                    tile.detail_text,
                    1 if tile.pinned else 0,
                    tile.sort_order,
                    json.dumps(tile.config),
                    tile.updated_utc,
                ),
            )
        return tile.to_dict()

    def delete_tile(self, tile_id):
        """Remove a tile by ID; returns True if a row was deleted."""
        self.initialize()
        with closing(self._connect()) as db, db:
            cur = db.execute("DELETE FROM tiles WHERE tile_id = ?", (str(tile_id).strip(),))
            return cur.rowcount > 0

    def list_watchlist(self):
        return self._safe_read_state().get("watchlist", [])

    def add_watchlist_symbol(self, symbol, label="", sort_order=100):
        """Add or update a ticker in the user's watchlist."""
        self.initialize()
        sym = normalize_symbol(symbol)
        lbl = str(label or "").strip()[:40]
        now_iso = _utc_now_iso()
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT INTO watchlist (symbol, label, sort_order, added_utc)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(symbol) DO UPDATE SET
                     label = CASE WHEN excluded.label != '' THEN excluded.label ELSE watchlist.label END""",
                (sym, lbl, int(sort_order), now_iso),
            )
        return sym

    def remove_watchlist_symbol(self, symbol):
        """Remove a ticker and its cached quote from the watchlist."""
        self.initialize()
        sym = normalize_symbol(symbol)
        with closing(self._connect()) as db, db:
            cur = db.execute("DELETE FROM watchlist WHERE symbol = ?", (sym,))
            db.execute("DELETE FROM watchlist_quotes WHERE symbol = ?", (sym,))
            return cur.rowcount > 0

    def save_quotes(self, snapshots, fetched_utc=None):
        """Persist QuoteSnapshot objects into watchlist_quotes."""
        self.initialize()
        stamp = fetched_utc or _utc_now_iso()
        with closing(self._connect()) as db, db:
            for snap in snapshots:
                db.execute(
                    """INSERT INTO watchlist_quotes
                       (symbol, price_cents, prev_close_cents, change_bps,
                        market_state, as_of_utc, fetched_utc, source, error)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(symbol) DO UPDATE SET
                         price_cents = excluded.price_cents,
                         prev_close_cents = excluded.prev_close_cents,
                         change_bps = excluded.change_bps,
                         market_state = excluded.market_state,
                         as_of_utc = excluded.as_of_utc,
                         fetched_utc = excluded.fetched_utc,
                         source = excluded.source,
                         error = excluded.error""",
                    (
                        snap.symbol,
                        snap.price_cents,
                        snap.prev_close_cents,
                        snap.change_bps,
                        snap.market_state,
                        snap.as_of_utc,
                        stamp,
                        snap.source,
                        snap.error,
                    ),
                )

    def briefing_snapshot(self):
        """Read only the local inputs used by the briefing, without initialization."""
        state = {}
        try:
            with closing(self._connect(readonly=True)) as db:
                for key, read in (
                    ("devices", lambda: self._read_devices(db, history_limit=0)),
                    ("fleet", lambda: FleetSyncStore(db).get_snapshot()),
                    ("external", lambda: self._read_external_rows(db)),
                    ("fit_summary", lambda: FitAnalytics.compute_summary(
                        self._read_fit_rows(db, limit=None), self._read_fit_goals(db))),
                ):
                    try:
                        state[key] = read()
                    except (sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, OverflowError):
                        continue
        except (sqlite3.Error, OSError):
            return {}
        return state

    INBOX_STATUSES = ("new", "read", "snoozed", "done", "archived")

    @staticmethod
    def _inbox_result(db, item_id):
        row = db.execute("SELECT * FROM inbox_items WHERE id=?", (item_id,)).fetchone()
        if not row:
            raise LookupError("Inbox item not found")
        db.execute("DELETE FROM external_cache WHERE source_id='morning_briefing'")
        return dict(row)

    def create_inbox_item(self, body, title="", source="console"):
        if not all(isinstance(v, str) for v in (body, title, source)) or not body.strip():
            raise ValueError("A nonempty body and text fields are required")
        if not self._inbox_ready:
            self.initialize()
        stamp = _utc_now_iso()
        with closing(self._connect()) as db, db:
            cursor = db.execute("""
                INSERT INTO inbox_items(body,title,source,created_at,updated_at) VALUES(?,?,?,?,?)
            """, (body.strip(), title.strip(), source.strip() or "console", stamp, stamp))
            return self._inbox_result(db, cursor.lastrowid)

    def list_inbox_items(self, status=None, include_archived=False, limit=50):
        if status is not None and status not in self.INBOX_STATUSES:
            raise ValueError("Invalid inbox status")
        if not self._inbox_ready:
            self.initialize()
        with closing(self._connect(readonly=True)) as db:
            rows = db.execute("""
                SELECT * FROM inbox_items
                WHERE status=? OR (? IS NULL AND (? OR status NOT IN ('archived','done')))
                ORDER BY (status='new' OR (status='snoozed' AND snoozed_until<=?)) DESC,
                         id DESC LIMIT ?
            """, (status, status, include_archived, datetime.now(timezone.utc).isoformat(timespec="microseconds"),
                  max(0, int(limit))))
            return [dict(row) for row in rows]

    def update_inbox_item_status(self, item_id, status, snoozed_until=None):
        if status not in self.INBOX_STATUSES:
            raise ValueError("Invalid inbox status")
        until = None
        if status == "snoozed":
            if snoozed_until is None:
                deadline = datetime.now(timezone.utc) + timedelta(hours=1)
            else:
                deadline = datetime.fromisoformat(str(snoozed_until))
                if deadline.tzinfo is None:
                    raise ValueError("Snooze requires a timezone")
            until = deadline.astimezone(timezone.utc).isoformat(timespec="microseconds")
        if not self._inbox_ready:
            self.initialize()
        stamp = _utc_now_iso()
        resolved = stamp if status in ("done", "archived") else None
        with closing(self._connect()) as db, db:
            db.execute("""
                UPDATE inbox_items SET status=?, snoozed_until=?, updated_at=?, resolved_at=? WHERE id=?
            """, (status, until, stamp, resolved, item_id))
            return self._inbox_result(db, item_id)

    def get_inbox_jarvis_snapshot(self, now=None):
        if not self._inbox_ready:
            self.initialize()
        stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec="microseconds")
        with closing(self._connect(readonly=True)) as db, db:
            db.execute("BEGIN")
            counts = dict.fromkeys(self.INBOX_STATUSES, 0)
            counts.update(db.execute("SELECT status,count(*) FROM inbox_items GROUP BY status"))
            items = db.execute("""
                SELECT * FROM inbox_items WHERE status='new' OR
                    (status='snoozed' AND snoozed_until<=?) ORDER BY id DESC
            """, (stamp,))
            return {"counts": counts, "items": [dict(row) for row in items]}

    def get_external_cache(self):
        try:
            with closing(self._connect(readonly=True)) as db:
                return self._read_external_rows(db)
        except sqlite3.Error:
            return {}

    def save_external_cache(self, source_id, payload, error=""):
        self.initialize()
        stamp = _utc_now_iso()
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT INTO external_cache (source_id, payload_json, fetched_utc, error)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(source_id) DO UPDATE SET
                     payload_json = excluded.payload_json,
                     fetched_utc = excluded.fetched_utc,
                     error = excluded.error""",
                (str(source_id).strip(), json.dumps(payload or {}), stamp, str(error or "")),
            )

    def list_fit_logs(self, limit=200):
        return self._safe_read_state().get("fit_logs", [])[:limit]

    def get_fit_goals(self):
        return self._safe_read_state().get("fit_goals", FitGoals().to_dict())

    def get_fit_summary(self, as_of_date=None):
        self.initialize()
        with closing(self._connect(readonly=True)) as db:
            rows = self._read_fit_rows(db, limit=None)
            goals = self._read_fit_goals(db)
        return FitAnalytics.compute_summary(rows, goals, as_of_date=as_of_date)

    def save_fit_goals(self, payload):
        if not isinstance(payload, dict) or not payload:
            raise ValueError("At least one goal field is required")
        for k, v in payload.items():
            if k in ("target_bedtime", "updated_utc") or v is None or v == "":
                continue
            try:
                if float(v) < 0:
                    raise ValueError(f"Goal value for {k} cannot be negative")
            except (TypeError, ValueError) as exc:
                if "cannot be negative" in str(exc):
                    raise
        self.initialize()
        current = FitGoals(**{k: v for k, v in self.get_fit_goals().items() if k in FitGoals.__dataclass_fields__})
        goals = FitGoals.from_payload(payload, existing=current)
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT INTO fit_goals
                   (id, weekly_minutes_goal, weekly_workouts_goal, weekly_strength_goal,
                    daily_steps_goal, daily_calories_goal, daily_sleep_goal,
                    target_bedtime, target_weight_lbs, updated_utc)
                   VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                     weekly_minutes_goal = excluded.weekly_minutes_goal,
                     weekly_workouts_goal = excluded.weekly_workouts_goal,
                     weekly_strength_goal = excluded.weekly_strength_goal,
                     daily_steps_goal = excluded.daily_steps_goal,
                     daily_calories_goal = excluded.daily_calories_goal,
                     daily_sleep_goal = excluded.daily_sleep_goal,
                     target_bedtime = excluded.target_bedtime,
                     target_weight_lbs = excluded.target_weight_lbs,
                     updated_utc = excluded.updated_utc""",
                (
                    goals.weekly_minutes_goal,
                    goals.weekly_workouts_goal,
                    goals.weekly_strength_goal,
                    goals.daily_steps_goal,
                    goals.daily_calories_goal,
                    goals.daily_sleep_goal,
                    goals.target_bedtime,
                    goals.target_weight_lbs,
                    goals.updated_utc,
                ),
            )
        return goals.to_dict()

    @staticmethod
    def _fit_insert_params(entry, created_utc, updated_utc):
        return (
            entry.log_date,
            entry.entry_kind,
            entry.category,
            entry.activity,
            entry.duration_min,
            entry.calories,
            entry.sets,
            entry.reps,
            entry.load_lbs,
            entry.distance_mi,
            entry.weight_lbs,
            entry.body_fat_pct,
            entry.sleep_hours,
            entry.steps,
            entry.recovery_pct,
            entry.hrv_ms,
            entry.rhr_bpm,
            entry.strain,
            entry.avg_hr,
            entry.max_hr,
            entry.sleep_perf_pct,
            entry.sleep_onset,
            entry.wake_onset,
            entry.sleep_consistency_pct,
            entry.notes,
            entry.source,
            created_utc,
            updated_utc,
        )

    @staticmethod
    def _fit_dedupe_key(row):
        return (
            str(row.get("log_date") or ""),
            str(row.get("entry_kind") or "workout"),
            str(row.get("category") or "other"),
            str(row.get("activity") or "").strip().lower(),
            int(row.get("duration_min") or 0),
            int(row.get("calories") or 0),
            row.get("sets"),
            row.get("reps"),
            row.get("load_lbs"),
            row.get("distance_mi"),
            row.get("weight_lbs"),
            row.get("body_fat_pct"),
            row.get("sleep_hours"),
            row.get("steps"),
            row.get("recovery_pct"),
            row.get("hrv_ms"),
            row.get("rhr_bpm"),
            row.get("strain"),
        )

    def add_fit_log(self, payload):
        if not isinstance(payload, dict) or not payload:
            raise ValueError("Fit log payload cannot be empty")
        self.initialize()
        entry = FitEntry.from_payload(payload)
        has_data = any(
            getattr(entry, f, None) not in (None, "", 0, 0.0)
            for f in (
                "activity", "duration_min", "calories", "sets", "reps", "load_lbs",
                "distance_mi", "weight_lbs", "body_fat_pct", "sleep_hours", "steps",
                "recovery_pct", "hrv_ms", "rhr_bpm", "strain", "avg_hr", "max_hr", "notes",
            )
        )
        if not has_data:
            raise ValueError("At least one workout or metric field is required")
        now_iso = _utc_now_iso()
        with closing(self._connect()) as db, db:
            cur = db.execute(
                """INSERT INTO fit_logs
                   (log_date, entry_kind, category, activity, duration_min, calories,
                    sets, reps, load_lbs, distance_mi, weight_lbs, body_fat_pct,
                    sleep_hours, steps, recovery_pct, hrv_ms, rhr_bpm, strain,
                    avg_hr, max_hr, sleep_perf_pct, sleep_onset, wake_onset, sleep_consistency_pct,
                    notes, source, created_utc, updated_utc)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                self._fit_insert_params(entry, now_iso, now_iso),
            )
            return cur.lastrowid

    def update_fit_log(self, log_id, payload):
        self.initialize()
        if log_id in (None, ""):
            raise ValueError("Fit entry id is required")
        try:
            row_id = int(log_id)
        except (ValueError, TypeError) as exc:
            raise ValueError("Invalid fit entry id") from exc
        with closing(self._connect()) as db, db:
            existing = db.execute(
                f"SELECT {', '.join(self._FIT_COLUMNS)} FROM fit_logs WHERE id = ?",
                (row_id,),
            ).fetchone()
            if not existing:
                raise ValueError("Fit entry not found")
            merged = dict(existing)
            merged.update(payload or {})
            if "entry_kind" not in (payload or {}):
                merged.pop("entry_kind", None)
            entry = FitEntry.from_payload(merged, default_source=existing["source"] or "manual")
            now_iso = _utc_now_iso()
            db.execute(
                """UPDATE fit_logs SET
                     log_date = ?, entry_kind = ?, category = ?, activity = ?,
                     duration_min = ?, calories = ?, sets = ?, reps = ?,
                     load_lbs = ?, distance_mi = ?, weight_lbs = ?, body_fat_pct = ?,
                     sleep_hours = ?, steps = ?, recovery_pct = ?, hrv_ms = ?,
                     rhr_bpm = ?, strain = ?, avg_hr = ?, max_hr = ?, sleep_perf_pct = ?,
                     sleep_onset = ?, wake_onset = ?, sleep_consistency_pct = ?,
                     notes = ?, source = ?, updated_utc = ?
                   WHERE id = ?""",
                (
                    entry.log_date,
                    entry.entry_kind,
                    entry.category,
                    entry.activity,
                    entry.duration_min,
                    entry.calories,
                    entry.sets,
                    entry.reps,
                    entry.load_lbs,
                    entry.distance_mi,
                    entry.weight_lbs,
                    entry.body_fat_pct,
                    entry.sleep_hours,
                    entry.steps,
                    entry.recovery_pct,
                    entry.hrv_ms,
                    entry.rhr_bpm,
                    entry.strain,
                    entry.avg_hr,
                    entry.max_hr,
                    entry.sleep_perf_pct,
                    entry.sleep_onset,
                    entry.wake_onset,
                    entry.sleep_consistency_pct,
                    entry.notes,
                    entry.source,
                    now_iso,
                    row_id,
                ),
            )
            updated = db.execute(
                f"SELECT {', '.join(self._FIT_COLUMNS)} FROM fit_logs WHERE id = ?",
                (row_id,),
            ).fetchone()
            return dict(updated)

    def delete_fit_log(self, log_id):
        self.initialize()
        if log_id in (None, ""):
            raise ValueError("Fit entry id is required")
        with closing(self._connect()) as db, db:
            cur = db.execute("DELETE FROM fit_logs WHERE id = ?", (int(log_id),))
            return cur.rowcount > 0

    def _save_imported_entries(self, parsed):
        now_iso = _utc_now_iso()
        imported = 0
        skipped = 0
        with closing(self._connect()) as db, db:
            existing_rows = self._read_fit_rows(db, limit=None)
            seen = {self._fit_dedupe_key(r) for r in existing_rows}
            for entry in parsed:
                key = self._fit_dedupe_key(entry.to_dict())
                if key in seen:
                    skipped += 1
                    continue
                seen.add(key)
                db.execute(
                    """INSERT INTO fit_logs
                       (log_date, entry_kind, category, activity, duration_min, calories,
                        sets, reps, load_lbs, distance_mi, weight_lbs, body_fat_pct,
                        sleep_hours, steps, recovery_pct, hrv_ms, rhr_bpm, strain,
                        avg_hr, max_hr, sleep_perf_pct, sleep_onset, wake_onset, sleep_consistency_pct,
                        notes, source, created_utc, updated_utc)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    self._fit_insert_params(entry, now_iso, now_iso),
                )
                imported += 1
        return {"imported": imported, "skipped": skipped, "total": len(parsed)}

    def import_fit_entries(self, *, fmt="auto", content="", entries=None):
        self.initialize()
        parsed = FitImporter.parse(fmt=fmt, content=content, entries=entries)
        return self._save_imported_entries(parsed)

    def import_whoop_directory(self, dir_path):
        self.initialize()
        parsed = FitImporter.parse_whoop_directory(dir_path)
        return self._save_imported_entries(parsed)

    def export_fit_csv(self):
        self.initialize()
        with closing(self._connect(readonly=True)) as db:
            rows = self._read_fit_rows(db, limit=None)
        return FitExporter.to_csv(rows)
