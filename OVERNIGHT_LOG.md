# Overnight audit

- 2026-12-08 Pacific · Preflight · Created `overnight-audit` from `2da9737`. The worktree was clean, so no checkpoint commit was needed.
- 2026-12-08 Pacific · Baseline · Default Python could not import Pillow or load IANA time zone data. Python 3.12 with the existing test dependencies passed both suites (42 and 36 tests). The repository-wide secret scan flagged two local SQLite databases.
- 2026-12-08 22:43 Pacific · Shared JSON cache · Non-object JSON raised AttributeError. Treat it as a cache miss and cover arrays, nulls, strings, and numbers. Both suites passed (78 tests). Commit `5094abd`.

- 2026-12-08 22:48 Pacific · SQLite backup retention · Preserve unrelated directories and invalid dates by pruning only canonical ISO-dated backup directories past the cutoff. Both Python 3.12 suites passed on rerun (79 tests). The first run hit a Windows loopback abort in the heartbeat test. Commit `b703112`.

- 2026-12-08 22:52 Pacific · Legacy inbox and Zyte · A cache write error discarded successful live fetches. The shared cache now logs filesystem write failures and both connectors return live data. Both Python 3.12 suites passed (81 tests). Commit `c5f420e`.

- 2026-12-08 22:53 Pacific · Focus and fleet sync · Read methods replaced the caller's SQLite row factory. Configure each read cursor locally. Both Python 3.12 suites passed (82 tests). Commit `86eacb1`.

- 2026-12-08 22:54 Pacific · Lab offload CSV · A missing trailing field crashed the loader. Short rows now follow the existing empty-field behavior. Both Python 3.12 suites passed (83 tests). Commit `c277102`.

- 2026-12-08 22:55 Pacific · Watchdog backup · A literal hash in the SQLite source path could produce an empty backup and create a second source file. Encode the resolved path and verify restored rows. Both Python 3.12 suites passed (84 tests). Commit `cdf2f33`.

- 2026-12-08 22:56 Pacific · Console Store · Read-only connections could open a different database when the path contained a literal hash. Encode the path and exercise the public Focus Mode read. Both Python 3.12 suites passed (85 tests). Commit `5667118`.

- 2026-12-08 22:58 Pacific · Device telemetry · Treat non-finite GPU readings as unavailable and retain valid readings. Both Python 3.12 suites passed on rerun (86 tests). The first run failed in an existing paper-ledger interruption test. Commit `b3ab572`.

- 2026-12-08 22:59 Pacific · Ops Report · An existing paper database without the runs table raised an exception. Report a failure alert and continue collecting status. Both Python 3.12 suites passed (87 tests). Commit `41657f5`.

- 2026-12-08 23:01 Pacific · Market data · Zero split denominators crashed parsing and two negative rates passed validation. Reject nonpositive rates before division. Both Python 3.12 suites passed (88 tests). Commit `3692894`.

- 2026-12-08 23:02 Pacific · Research History · Comparing cutoff timestamps as text let timezone offsets hide eligible items or include later observations. Normalize the SQL cutoff to UTC. Both Python 3.12 suites passed (89 tests). Commit `c2402c5`.

- 2026-12-08 23:03 Pacific · Fitness input · More consistently reject non-finite integer and floating-point metrics with field-specific validation errors. Both Python 3.12 suites passed (90 tests). Commit `9b23280`.

- 2026-12-08 23:04 Pacific · End-of-day chart · Missing portfolio values crashed SVG rendering. Break series at missing values and show an empty state when all values are missing. Both Python 3.12 suites passed (91 tests). Commit `dfc7759`.

- 2026-12-08 23:16 Pacific · End-of-day comparisons · Preserve actual zero balances when calculating benchmark differences. Both Python 3.12 suites passed (92 tests). Commit `d53c8bd`.

- 2026-12-08 23:17 Pacific · Lab CSV chronology · Normalize parsed dates before alignment so mixed ISO formats sort by trading day. Both Python 3.12 suites passed (93 tests). Commit `dd09eb4`.

- 2026-12-08 23:19 Pacific · Fitness lab · Numeric noon and text noon mapped to opposite ends of the bedtime offset range. Normalize them to the same offset. Both Python 3.12 suites passed on rerun (93 tests) after a Windows loopback abort in the existing auth test. Commit `45eccb3`.

- 2026-12-08 23:20 Pacific · Watchlist · Reject non-string tickers through the existing validation error path for add and remove operations. Both Python 3.12 suites passed (94 tests). Commit `fed7967`.

- 2026-12-08 23:21 Pacific · Quote provider · Invalid response shapes and unrepresentable numeric values now use the existing error snapshot. Both Python 3.12 suites passed (95 tests). Commit `fe8255c`.

- 2026-12-08 23:24 Pacific · Shared HTTP client · Return a structured error for interrupted reads and for bounded reads that end short of Content-Length. Both Python 3.12 suites passed on the final run (97 tests) after an earlier Windows heartbeat loopback abort. Commit `eb252b3`.

## Needs Human Review

- Decide whether the secret scanner should offer a Git-tracked-files mode for developer worktrees. The current CI scan runs against a fresh checkout.
