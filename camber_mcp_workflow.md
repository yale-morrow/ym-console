# Hypothesis Lab (`#lab`) Offload Workflow — Camber MCP & Deepnote

Your 1 GB DigitalOcean droplet (`MemoryMax=64M`) is built for lean 24/7 serving, not grinding through multi-year backtests. Run `lab_offload_runner.py` off-droplet in **Camber** or **Deepnote**, then drop the resulting `lab_offload_result.json` straight into `#lab`.

- **Camber Student Plan (40 compute hrs/mo + 50 GB storage):** [Camber Cloud](https://www.cambercloud.com/)
- **Deepnote Team Plan (Free for students):** [Deepnote](https://deepnote.com/)

## 1. Driving Camber Directly from Claude Code (MCP)
Once your Camber MCP server is connected in Claude Code, paste this prompt:

```text
Using the Camber MCP server, run `lab_offload_runner.py` against `historical_prices.csv` (columns: date,ticker,close) across account sizes $1,000, $5,000, $25,000, and $100,000.
Keep cash-only rules (no margin/borrowing), separate position loss from account drawdown and operating expenses, and compare every tier against the lowest-cost equal-weight buy-and-hold benchmark.
Save the output artifact as `lab_offload_result.json` and summarize which account sizes pass the after-cost gatekeeper.
```

## 2. Quick Local / Deepnote Smoke Test
```bash
# Run on built-in synthetic multi-regime data
python3 lab_offload_runner.py --demo --out lab_offload_result.json

# Run on your own historical CSV (date,ticker,close)
python3 lab_offload_runner.py --csv historical_prices.csv --out lab_offload_result.json
```

## 3. Guardrails Enforced Automatically
- `simulation_only: true` — zero live order hooks.
- Strict non-negative cash assertion on every fill and daily mark-to-market step.
- Operating expenses (`annual_operating_expense_usd`) are reported separately from trading return, max drawdown, and single-position loss so you can see exactly where fixed costs kill small-account edge.
