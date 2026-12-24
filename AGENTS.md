# Trading project instructions

Read CONTEXT.md at the start of a Trading session. It contains the user's objective, position-loss limit, provisional design choices, sources and open questions. Use the latest user direction when it changes an earlier assumption. Distinguish the user's requirements from experiments and recommendations.

## Research and operating scope

- Prioritize the strongest credible after-cost result on a small budget. Also maintain a lowest-cost comparison. Show how account size changes the economics.
- Screen markets broadly. Keep all candidate positions within the cash-funded instrument rules in CONTEXT.md. Let the strategy stay in cash. Treat position loss, account drawdown and operating expenses as separate quantities.
- Look for both positive and negative results. State the data dates, market, benchmark, trading friction, and whether evidence comes from a backtest, forward simulation or real fills. Prefer original papers, repositories, official pricing and reproducible tests.
- Use social media to discover tools and hypotheses. Trace material claims to primary evidence, keep links when accessible and flag claims that have only a creator's account behind them.
- Keep research and simulation distinct from live deployment. A request for research or a discovered setup supplies no authority to fund accounts, enable borrowing, subscribe to paid services or submit live orders.

## Five-chat context review

Count each distinct user-initiated conversation about this Trading project once, starting with the setup conversation below. A resumed conversation keeps its original entry. Automated research runs and assistant messages do not count. At the end of the first substantive exchange in a new conversation, record a short identifying entry below. Use a conversation ID when available or a date and distinctive topic label. Check for an existing entry first.

On every fifth new conversation, review the project decisions since the previous checkpoint. Add or revise notes in CONTEXT.md only for a lasting requirement, changed constraint, adopted or rejected design decision, reproducible result, or open question that will matter to later work. Correct superseded facts. If there is nothing material, leave CONTEXT.md untouched. Record the completed checkpoint in the tracking section. Update the standing instructions only when the workflow changes.

Also at every fifth-chat checkpoint (or after major deployments if `git status -s` shows uncommitted code), check `git status -s`, verify `.gitignore` and scan staged/untracked files to ensure zero secrets, tokens, emails, `.env`, `.sqlite`, or `whoop_export/` data are present, and remind the user to commit and push to the private `yale-morrow/ym-console` GitHub repository (or push once approved).

## Review tracking

| Trading chat | Conversation | Checkpoint |
| --- | --- | --- |
| 1 | 2026-11-27 · Low-budget agentic trading research and initial project setup | Initial context created |
| 2 | 2026-11-27 - Codex CLI workflow for building the trading simulator | |
| 3 | 2026-11-27 - Project instructions and context refresh | |
| 4 | 2026-11-29 - Corporate-action ledger replay | |
| 5 | 2026-11-29 - Trading workspace ledger implementation and crash verification | Reviewed project context and recorded ledger acceptance result |
| 6 | 2026-11-30 - Ubuntu droplet suitability for trading research and paper simulation | |
| 7 | 2026-11-30 - Read-only SSH access verification | |
| 8 | 2026-12-01 - December 1 paper-trade fill check | |
| 9 | 2026-12-02 - Git inventory and server audit fix preparation | |
| 10 | 2026-12-04 (934f2c33) - Archive handoff, workspace reconciliation, 3ab4d7f & heartbeat deploy | Reviewed project context; recorded Dec 4 droplet deployment and monitoring fix |
| 11 | 2026-12-05 (d51ee2f9) - YM // Console OS Home grid, SQLite tile store, Kindle-style pager | |
| 12 | 2026-12-06 (1e4919f7) - Fit Dashboard (#fit-dash) schema, analytics, UI, and droplet deploy | |
| 13 | 2026-12-08 - Zyte cache and cross-device Focus Mode backend integration | |
| 14 | 2026-12-08 - Azure/Tailscale dashboard polish, Focus Mode visuals, and latest Zyte jobs | |
| 15 | 2026-12-08 - External inbox connector and Scratchpad integration | Reviewed project decisions and worktree hygiene. |
| 16 | 2026-12-11 - Overnight audit progress and recovery review | |
| 17 | 2026-12-11 - Project Astra local engineering and research audit | |
| 18 | 2026-12-11 - Console repository review and five product recommendations | |
| 19 | 2026-12-12 - Astra 6-4 native Console Inbox and Scratchpad triage | |
| 20 | 2026-12-12 - Azure Astra 6-3 and 6-4 deployment | Reviewed chats 16-20 and worktree hygiene. Azure 22e61cc verified, Jarvis cache warmed via /console/briefing. Repo CONTEXT.md absent. |
| 21 | 2026-12-12 - Jarvis active inbox previews and Azure verification | |
| 22 | 2026-12-12 - Astra 6-5 Azure deploy guard, Gemini and droplet retirement audit | |
| 23 | 2026-12-12 - Five immersive YM Console overhaul prototypes and comparison gallery | |
| 24 | 2026-12-12 (99a03299) - Wire Jarvis to Desktop Ollama (qwen2.5:3b) on ym-console-vm | |
| 25 | 2026-12-19 - Desktop and iMac rebuild preparation and research recovery | Reviewed chats 21-25. Verified laptop SSH access to desktop and Azure, separate research backup and repository hygiene. No staged files. |
| 26 | 2026-12-21 - Late 2013 iMac Arch Linux and installer USB assessment | |
| 27 | 2026-12-22 (dc73d355) - Project YM-Sanctum Linux telemetry, systemd, XFCE, and SSH automation | |
| 28 | 2026-12-22 (a380ff0a) - Independent YM infrastructure audit and PowerShell toolkit review | |
| 29 | 2026-12-22 - Sanctum renovation AGY background session preparation | |
| 30 | 2026-12-23 - Atlas downtime and wake summary | Reviewed chats 26-30, ignore rules and staged/untracked scan. Local browser checks passed. |
| 31 | 2026-12-23 (6c5d7dc6) - Dell Latitude E5570 SSH setup and Ethernet triage for YM Sanctum | |
| 32 | 2026-12-23 (2e001222) - Day Replay Flight Recorder timeline view and focus_events log | |
