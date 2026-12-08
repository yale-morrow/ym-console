# Antigravity Sync Handoff — `YM // Console` Upgrades (#1, #2, #3, #4, #5, #7)

Use this file to sync your local `C:\Users\yalem\OneDrive\Gemini_Dashboards_Main` workspace and refresh Antigravity cleanly once your limit resets.

## Step 1: Install the New Files Safely (1-Click PowerShell)
Unzip `ym_console_upgrades.zip` on your Windows PC, open PowerShell in the unzipped folder, and run:
```powershell
.\install_upgrades.ps1
```
This copies all new upgrade modules, CI workflows, tests, and guides into `C:\Users\yalem\OneDrive\Gemini_Dashboards_Main` **without overwriting any existing live file** (it prints a warning and skips if a file already exists).

## Step 2: Paste This Patch Block into `AGENTS.md` (Under "Review tracking")
```markdown
| 13 | 2026-12-07 - GitHub Student Pack Upgrades (#1 CI/Codecov/secret_guard, #2 Honeybadger+Azure backup, #3 Camber/Deepnote #lab offload, #4 Zyte #research spider, #5 Deep WHOOP lab, #7 Termius/Doppler mobile ops) | Added tested zero-dependency upgrade modules and CI guardrails |
```

## Step 3: Paste This Block into `CONTEXT.md` (Under "Adopted tooling & off-droplet pipelines")
```markdown
## Adopted Tooling & Off-Droplet Pipelines (Added 2026-12-07)
- **CI & Hygiene (#1):** `.github/workflows/ci.yml` + `scripts/secret_guard.py` automate the 12 core `unittest` modules + 5 upgrade suites, Codecov coverage, and `.env`/`.sqlite`/`whoop_export/` leak blocking on every push.
- **Droplet Reliability (#2):** `ops_watchdog_backup.py` (pure stdlib Python, zero extra daemon RAM) runs SQLite hot backups (`console.sqlite`, `paper.sqlite`), gzip + SHA-256 verification, 14-day local pruning, Azure Blob SAS offsite upload, and Honeybadger dead-man's-switch cron check-ins.
- **Heavy Compute Offload (#3):** `lab_offload_runner.py` runs off-droplet on Camber MCP / Deepnote to execute cash-only walk-forward backtests across `$1k / $5k / $25k / $100k` account tiers and emit `#lab`-ready `lab_offload_result.json`.
- **Offloaded Scraping (#4):** `zyte_research_spider/` runs on Zyte's Free Forever Scrapy Cloud unit; `zyte_connector.py` (stdlib) pulls normalized `#research` catalyst records into `external_connectors.py` with TTL cache and offline fallback.
- **Deep Fit Analytics (#5):** `fit_deep_lab.py` ingests `/console/fit/export` JSON/CSV for bedtime->next-day HRV/recovery correlations, 24h/48h strain deltas, gap-aware 7d weight trends, and `.ipynb` Deepnote export.
- **Mobile Ops & Secrets (#7):** `termius_snippets.json` + `mobile_ops_kit.md` cover 1-tap Termius iPhone 17 Pro droplet controls, 1Password SSH Agent, Doppler secrets sync for `/etc/trading-paper/github.env`, and WorkingCopy iOS Git.
```

## Step 4: Paste This Into Antigravity Once Your Limit Resets
```text
Read AGENTS.md, CONTEXT.md, CONSOLE_HANDOFF.md, and ANTIGRAVITY_SYNC_HANDOFF.md.
Run the full unittest suite including the 5 new upgrade tests (`test_secret_guard`, `test_ops_watchdog_backup`, `test_lab_offload_runner`, `test_zyte_connector`, `test_fit_deep_lab`), then wire `ops_watchdog_backup.py` into our droplet cron schedule and `zyte_connector.py` into `external_connectors.py` without exceeding our 64MB MemoryMax budget or touching co-resident services.
```
