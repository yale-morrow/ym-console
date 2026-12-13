# Astra / evidence log

## Baseline

- Intermittent · Windows 10053 on the rejected POST in test_http_auth_headers_lockout_and_bearer under coverage. Passed alone. No assertion changed.
- Coverage gaps · trading_research 11.02%, paper_ledger 41.35%. Python line coverage excludes JS behavior.
- Inventory · 30 root runtime Python modules. No exact duplicate functions over seven lines or reciprocal direct import pairs in the initial AST pass. hub_ui.py embeds most client code. No tracked market CSV or SQLite tape.

## Research / fixed locally

- High · SEC single-pass input checked 0 of 2 issuers. Materialize once. AI exposed a signal before first observation and extraction. Enforce both timestamps, including microseconds.
- High · Lab accepted conflicting campaign settings, unevaluated or unrelated seals and overlapping windows. Freeze definition, require a matching explicit seal, serialize scoring, check dates on replay. Old scored receipts retain original metrics and may lack dates. Caller still owns tape identity.
- High · Daily trims in weekly/passive arms changed a controlled gain from 100,000 to 87,500 cents. Lab v2 uses historical targets without writing intents. Incomplete or unordered tape fails, absent confirmation stays cash. Versioned default campaign IDs preserve v1 trials.
- High · Offload used same-close execution and a 3-day schedule observed indices 2,6 instead of 1,4,7. Prior close now drives next-close fills. Incomplete CSV panels, conflicting prices and invalid configuration fail. Short samples cannot pass the research gate.

## Astra 6-3 · Coverage and constraints

- Live Home uses hub_ui.py. templates/index.html and template-2-tactical-hud.html are standalone previews.
- Recovery uses the Pacific date, low band below 34%, or a 20-point drop against 3–7 prior readings. Bearish signals require 90% confidence. Material forms use a 24-hour acceptance window and the latest 15 rows. These are review heuristics.
- Only scored holdouts beating cash and passive within the campaign drawdown limit qualify. No promotion state exists. Review opens a page and never executes an order. Snooze is per browser tab.
- Pageclip has no read marker. Count only recent or explicitly pending items in the cached preview (up to five). No private note content, device names or raw logs go into the model prompt.
- Watchdog and offload lack a shared persisted job registry. Read optional ops_watchdog_backup.json and lab_offload_result.json beside console.sqlite or cached external records keyed ops_watchdog_backup and lab_offload_runner. Missing receipts imply no claim. Stalls require explicit status. Wire producers separately.
- The pre-existing modified test_trading_paper.py and untracked tests/test_trading_research.py reproduce six pytest failures including subtests on unmodified d8978e4. Preserved separately. No unrelated fixes or assertion changes.

## Astra 6-4 - Native inbox

- At the next authorized deployment remove unused PAGECLIP_* variables from the droplet and retire the old connector file. No remote cleanup or historical import performed.
- Confirm CONSOLE_AUTH_TOKEN is configured before enabling Shortcut capture. The shared guard permits requests when unconfigured. Use HTTPS over Tailscale and protect the bearer token.
- Inbox previews stay out of the model prompt and morning cache. Default list returns up to 50 unresolved rows, prioritizing new and due items. Counts cover all statuses.
- Full working tree reproduced the six existing failures in test_trading_paper.py and tests/test_trading_research.py. Scoped verification excludes only those pre-existing test edits. Root secret_guard flagged only ignored console.sqlite and paper.sqlite. Neither is Git tracked.

## Astra 6-5 · 2026-12-12
- Both web processes have GEMINI_API_KEY. Resolve provider prepaid billing before retesting force=1 with a real pending decision. Empty triage skips inference. A plain GET reads fresh matching cache or renders locally.
- Azure trading-backup.timer last succeeded at 04:30 UTC Dec 12. Watchdog JSON goes to journal. Neither ops_watchdog_backup.json nor lab_offload_result.json exists under /var/lib/trading-paper. No offload timer or cron found. Publish atomic receipts before relying on Jarvis for these jobs.
- Migrate or explicitly retire Life Agent (API running, enabled worker restarting after failure, /var/lib/life-agent queue and state, /opt/life-agent and /opt/life-node) and ClearDNS (running container, /root/cleardns-pro/data, unique .env names ADMIN_TOKEN and DNS_DOMAIN). Preserve /root/trading* archives and /var/lib/trading-paper/backups. No unique trading env names found.
- Droplet trading-paper-web active. Trading backup, cohort, paper and research timers disabled. No user or root crontabs. Last observed UTC mtimes were 2026-12-13 01:50:14 for console.sqlite and 2026-12-08 22:15:02 for paper.sqlite. Live read-only comparison found no droplet-only primary keys in the five trading databases. Reconcile differing versions of 2 inbox rows, focus, a tile, caches, quotes, 7 cohort intents and research records before removal. No unmatched paper or lab rows. Recheck at cutover.
