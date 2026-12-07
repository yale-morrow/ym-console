# YM // Console

A lightweight, self-hosted personal operations, quantitative paper-trading, biometric analytics, and multi-device telemetry console built in **standard-library Python** and **SQLite** with an OLED Swiss-grid UI.

Designed to run 24/7 on a minimal Linux VPS (`< 30 MB` RSS under a strict `64 MB` systemd memory ceiling) with zero external Python web frameworks.

---

## Core Modules

| Module | Purpose |
| --- | --- |
| **OS Home Grid (`#home`)** | Drag-free Swiss-grid tile dashboard with live cross-app metrics, scrolling ticker, and a 60-minute cached **Morning Briefing**. |
| **Paper Trading & Hypothesis Lab (`#trading`, `#lab`)** | Cash-only simulated SPY & 4-fund cohort runner, corporate-action ledger replay, and after-fee strategy backtest gatekeeping. |
| **Research & AI Signals (`#research`)** | Scheduled SEC EDGAR, market news, and arXiv ingestion with structured catalyst extraction (`gemini-3.5-flash-lite` + deterministic offline fallback). |
| **Fit Dash (`#fit-dash` / `/fit`)** | Mobile-first workout, strength, weight-trend, and WHOOP recovery/sleep/HRV analytics with CSV/ZIP/XML import, SVG chart scrubbing, and one-line/photo quick-logging. |
| **Device Fleet Telemetry (`#ops`)** | Silent Windows agent (`device_agent.py`) streaming live CPU, RAM, GPU/VRAM, disk, and dev-port heartbeats over Tailscale with bounded history. |
| **Ask AI (`ConsoleOracle` & `FitOracle`)** | Inline plain-English Q&A across every tab (`POST /console/ask`, `POST /console/fit/ask`) backed by live SQLite state. |

---

## Security & Operations

- **Zero-Trust App Auth (`auth_guard.py`):** Constant-time `CONSOLE_AUTH_TOKEN` verification, HMAC-SHA256 `HttpOnly; SameSite=Strict` session cookies, brute-force IP lockout, same-origin CSRF checks, and per-minute AI rate limiting.
- **HTTP Hardening:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, and strict `Content-Security-Policy`.
- **Network Isolation:** Binds strictly to `127.0.0.1:8817`; remote access runs over Tailscale Serve / SSH loopback tunnels.
- **Automated Backups (`backup_dbs.py`):** Daily online SQLite hot backups (`sqlite3.Connection.backup`) with 14-day retention.

---

## Quick Start

```bash
# Run the full test suite (stdlib unittest)
python -B -m unittest -q test_device_telemetry test_security test_console_store test_desktop_app test_trading_paper test_ops_report test_ai_signals test_paper_ledger test_paper_cohort test_market_data test_sec_edgar test_hypothesis_lab

# Initialize a fixture database and start the local web console
python -B trading_paper.py fixture ./paper.sqlite
python -B trading_paper.py web ./paper.sqlite --port 8817
```

Open `http://127.0.0.1:8817/hub` (or `/fit` for the mobile-first Fit Dash).

### Optional Environment Variables
- `CONSOLE_AUTH_TOKEN` — Enables passphrase/Bearer authentication and signed session cookies.
- `GEMINI_API_KEY` — Upgrades Ask AI, Morning Briefing, Quick Parse/Photo, and AI Signals to `gemini-3.5-flash-lite` (runs cleanly offline without it).
- `YM_DROPLET_TARGET` — SSH target (`user@host`) for `desktop_app.py` and PowerShell tunnel launchers.

---

## License

MIT — see [LICENSE](LICENSE).
