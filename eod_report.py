"""Editorial, high-readability End-of-Day briefing rendered from ops_report.collect_report()."""

import argparse
from html import escape
from itertools import groupby
from pathlib import Path

import ops_report


def _usd(cents):
    val = int(cents or 0)
    sign = "-$" if val < 0 else "$"
    return f"{sign}{abs(val) / 100:,.2f}"


def _signed_usd(cents):
    val = int(cents or 0)
    sign = "+$" if val > 0 else "-$" if val < 0 else "$"
    return f"{sign}{abs(val) / 100:,.2f}"


def _build_sparkline(history):
    if not history:
        return '<div class="empty">No forward sessions recorded yet.</div>'
    vals = [p[k] for p in history for k in ("strategy", "cash", "buy_hold") if isinstance(p.get(k), (int, float))]
    if not vals:
        return '<div class="empty">No equity values recorded yet.</div>'
    lo = min(vals) - 200
    hi = max(vals) + 200
    span = max(1, hi - lo)
    w, h = 700, 120
    pad_x, pad_y = 14, 14

    def x_at(idx):
        return w / 2 if len(history) == 1 else pad_x + ((w - pad_x * 2) * idx) / (len(history) - 1)

    def y_at(val):
        return (h - pad_y) - ((val - lo) * (h - pad_y * 2)) / span

    def series(key, style):
        segments = []
        for available, group in groupby(enumerate(history), lambda entry: isinstance(entry[1].get(key), (int, float))):
            if available:
                points = " ".join(f"{x_at(i):.1f},{y_at(p[key]):.1f}" for i, p in group)
                segments.append(f'<polyline fill="none" {style} points="{points}"/>')
        return "".join(segments)

    last = history[-1]
    color = "#2bc47d" if (last.get("strategy") or 0) >= (last.get("cash") or 0) else "#eb5757"
    marker = ""
    if isinstance(last.get("strategy"), (int, float)):
        lx, ly = x_at(len(history) - 1), y_at(last["strategy"])
        marker = f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="4" fill="{color}"/>'
    return (
        f'<svg class="chart" viewBox="0 0 {w} {h}" preserveAspectRatio="none">'
        + series("cash", 'stroke="#3c4252" stroke-width="1.4" stroke-dasharray="4 4"')
        + series("buy_hold", 'stroke="#7e8796" stroke-width="1.8"')
        + series("strategy", f'stroke="{color}" stroke-width="2.8"')
        + marker + "</svg>"
    )


def render_eod_html(report):
    """Render an editorial, calm End-of-Day briefing page on true-black OLED."""
    status = report.get("status", "UNKNOWN")
    alerts = report.get("alerts") or []
    fwd = (report.get("paper") or {}).get("forward_iex") or {}
    eq = {row["portfolio"]: row for row in fwd.get("equity", [])}
    strat = eq.get("strategy", {"equity_cents": 100000, "settled_cents": 100000, "shares": "0"})
    cash = eq.get("cash", {"equity_cents": 100000})
    bh = eq.get("buy_hold", {"equity_cents": 100000, "shares": "0"})

    data_day = fwd.get("data_day") or "Pending"
    strategy_equity = int(strat.get("equity_cents") or 0)
    vs_cash = strategy_equity - int(cash.get("equity_cents") or 0)
    vs_bh = strategy_equity - int(bh.get("equity_cents") or 0)
    pending = (report.get("paper") or {}).get("pending_intents") or []
    strat_intent = next((p for p in pending if p["portfolio"] == "strategy"), None)
    next_session = strat_intent["session"] if strat_intent else (pending[0]["session"] if pending else "None queued")
    next_action = (
        ("Enter / hold LONG SPY" if strat_intent["target_long"] else "Exit to 100% CASH")
        if strat_intent else "Hold current posture"
    )

    coh_eq = (report.get("cohort") or {}).get("latest_equity") or []
    cohort_line = (
        f"{len(coh_eq)} cohort arms active (latest session {coh_eq[0]['session']})."
        if coh_eq else "4-ETF Delayed SIP Cohort (SPY, IWM, EFA, VWO) is armed for 2026-12-07 17:20 ET."
    )

    lab = report.get("lab") or {}
    trials = lab.get("top_trials") or []
    best_trial = trials[0] if trials else None
    lab_sentence = (
        f"{lab.get('trials', 0)} trials evaluated under the finite budget; "
        f"{lab.get('passed', 0)} passed the strict holdout gate."
        + (
            f" Leading trial ({best_trial['campaign_id']} / {best_trial['trial']}) "
            f"posted {_usd(best_trial['net_pnl_cents'])} net ({_signed_usd(best_trial['excess_vs_bh_cents'])} vs. lead B&H)."
            if best_trial else ""
        )
    )

    res = report.get("research") or {}
    edgar = res.get("sec_edgar") or {}
    ai_sig = report.get("ai_signals") or {}
    recent_sigs = [s for s in (ai_sig.get("recent") or []) if s.get("direction") != "neutral"][:5]
    if not recent_sigs:
        recent_sigs = (ai_sig.get("recent") or [])[:5]
    recent_filings = (edgar.get("recent_filings") or [])[:5]

    alert_html = (
        "".join(
            f'<li><span class="bad">{escape(a["level"])}</span> <strong>{escape(a["code"])}</strong> — {escape(a["message"])}</li>'
            for a in alerts
        )
        if alerts
        else '<li class="ok">All databases, timers, intents, and feeds reported nominal with zero alerts.</li>'
    )

    sig_html = (
        "".join(
            f'<li><span class="badge {"up" if s["direction"] == "bullish" else "dn" if s["direction"] == "bearish" else ""}">'
            f'{escape(s["direction"].upper())} {s["confidence"]}%</span> '
            f'<strong>{escape(s["symbol"])}</strong> · {escape(s["fact_summary"])}</li>'
            for s in recent_sigs
        )
        if recent_sigs
        else '<li class="dim">No AI catalyst signals extracted yet.</li>'
    )

    filing_html = (
        "".join(
            f'<li><strong>{escape(f["symbol"])}</strong> <span class="mono">{escape(f["form"])}</span> '
            f'<span class="dim">({escape(f["filing_date"])})</span> — {escape(f["title"])}</li>'
            for f in recent_filings
        )
        if recent_filings
        else '<li class="dim">No recent SEC EDGAR filings recorded.</li>'
    )

    verdict_cls = "up" if status == "OK" else "dn"
    pnl_cls = "up" if vs_cash >= 0 else "dn"

    return (f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>YM // Evening Brief</title>
<style>
  :root{{--bg:#000000;--card:#07080b;--rule:#1c2029;--ink:#f4f5f7;--dim:#8b95a5;--amber:#eba12a;--green:#2bc47d;--red:#eb5757}}
  *{{box-sizing:border-box;scrollbar-width:thin;scrollbar-color:#232834 #000000}}
  body{{margin:0;background:var(--bg);color:var(--ink);font:15.5px/1.65 'Georgia','Iowan Old Style',serif;-webkit-font-smoothing:antialiased}}
  .sans{{font-family:'Helvetica Neue','Inter',system-ui,sans-serif}}
  .mono{{font-family:'JetBrains Mono','Cascadia Mono',Consolas,monospace;font-variant-numeric:tabular-nums}}
  .wrap{{max-width:780px;margin:0 auto;padding:34px 24px 60px}}
  .topbar{{display:flex;justify-content:space-between;align-items:center;border-bottom:2px solid var(--ink);padding-bottom:12px;margin-bottom:26px}}
  .brand{{font-size:13px;font-weight:800;letter-spacing:.1em;text-transform:uppercase}}
  .back{{color:var(--dim);text-decoration:none;border:1px solid var(--rule);padding:5px 11px;font-size:11px;letter-spacing:.08em;text-transform:uppercase}}
  .back:hover{{color:var(--amber);border-color:var(--amber)}}
  .hero{{margin-bottom:28px}}
  .eyebrow{{font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:var(--amber);font-weight:700}}
  h1{{margin:6px 0 10px;font-size:30px;line-height:1.18;font-weight:700}}
  .lead{{color:var(--dim);font-size:16px;margin:0}}
  .stats{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:22px 0 30px}}
  .stat{{background:var(--card);border:1px solid var(--rule);padding:14px 16px}}
  .stat label{{display:block;font-size:10px;letter-spacing:.1em;text-transform:uppercase;color:var(--dim)}}
  .stat b{{display:block;font-size:22px;margin-top:4px}}
  .stat small{{display:block;font-size:12px;color:var(--dim);margin-top:2px}}
  section{{margin-bottom:28px;padding-top:18px;border-top:1px solid var(--rule)}}
  h2{{margin:0 0 10px;font-size:12px;letter-spacing:.1em;text-transform:uppercase;color:var(--amber)}}
  p{{margin:0 0 10px}}
  ul{{margin:8px 0 0;padding-left:18px}}
  li{{margin-bottom:8px}}
  .chart{{width:100%;height:125px;display:block;background:#030406;border:1px solid var(--rule);margin-top:10px}}
  .legend{{display:flex;gap:18px;font-size:11px;color:var(--dim);margin-top:8px}}
  .badge{{display:inline-block;padding:1px 6px;border:1px solid var(--rule);font-size:11px;margin-right:6px}}
  .up,.ok{{color:var(--green)}} .dn,.bad{{color:var(--red)}} .dim{{color:var(--dim)}}
  footer{{margin-top:34px;padding-top:14px;border-top:1px solid var(--rule);font-size:11px;color:var(--dim);display:flex;justify-content:space-between}}
  @media(max-width:640px){{.stats{{grid-template-columns:1fr}}}}
</style>
</head>
<body>
<div class="wrap">
  <div class="topbar sans">
    <span class="brand">YM // Evening Brief</span>
    <a class="back mono" href="/hub">Back to Console</a>
  </div>

  <div class="hero">
    <div class="eyebrow sans">Session {escape(data_day)} · <span class="{verdict_cls}">Ops {escape(status)}</span></div>
    <h1>End-of-Day Summary</h1>
    <p class="lead">Calm recap of paper execution, portfolio standing, AI signal catalysts, and lab progress.</p>
  </div>

  <div class="stats sans">
    <div class="stat">
      <label>Strategy Equity</label>
      <b class="mono {pnl_cls}">{_usd(strat.get("equity_cents"))}</b>
      <small class="mono">{_signed_usd(vs_cash)} vs Cash · {_signed_usd(vs_bh)} vs B&amp;H</small>
    </div>
    <div class="stat">
      <label>Next Open Posture</label>
      <b style="font-size:16px;margin-top:8px">{escape(next_action)}</b>
      <small class="mono">Session {escape(next_session)}</small>
    </div>
    <div class="stat">
      <label>System &amp; Research</label>
      <b class="mono {verdict_cls}">{len(alerts)} Alerts</b>
      <small class="mono">{edgar.get("filings_count", 0)} EDGAR · {ai_sig.get("count", 0)} AI signals</small>
    </div>
  </div>

  <section>
    <h2 class="sans">01 · Portfolio &amp; Next Session</h2>
    <p>Forward SPY ended <strong>{escape(data_day)}</strong> with Strategy at <strong>{_usd(strat.get("equity_cents"))}</strong>
       ({escape(str(strat.get("shares", 0)))} shares), Cash at <strong>{_usd(cash.get("equity_cents"))}</strong>,
       and Buy &amp; Hold at <strong>{_usd(bh.get("equity_cents"))}</strong> across {fwd.get("fills_count", 0)} executed fills.</p>
    <p>{escape(cohort_line)}</p>
    {_build_sparkline(fwd.get("equity_history") or [])}
    <div class="legend sans">
      <span>— Strategy</span><span>— Buy &amp; Hold (Steel)</span><span>-- Cash Baseline</span>
    </div>
  </section>

  <section>
    <h2 class="sans">02 · AI Catalyst &amp; SEC EDGAR Highlights</h2>
    <p class="dim sans" style="font-size:13px">Top non-neutral point-in-time catalyst signals (${(ai_sig.get("total_cost_microcents", 0) / 1000000):.4f} model spend):</p>
    <ul class="sans" style="font-size:13.5px">{sig_html}</ul>
    <p class="dim sans" style="font-size:13px;margin-top:16px">Latest SEC EDGAR primary filings ({edgar.get("tracked_checked", 0)} tracked issuers):</p>
    <ul class="sans" style="font-size:13.5px">{filing_html}</ul>
  </section>

  <section>
    <h2 class="sans">03 · Hypothesis Lab &amp; System Health</h2>
    <p>{escape(lab_sentence)}</p>
    <ul class="sans" style="font-size:13.5px">{alert_html}</ul>
  </section>

  <footer class="mono">
    <span>Paper-only · 100% cash-funded</span>
    <span>Generated {escape(report.get("generated_utc", ""))}</span>
  </footer>
</div>
</body>
</html>
""").encode("utf-8")


def render_eod_markdown(report):
    """Render a compact plain-text/Markdown evening summary for terminal reading."""
    fwd = (report.get("paper") or {}).get("forward_iex") or {}
    eq = {row["portfolio"]: row for row in fwd.get("equity", [])}
    strat = eq.get("strategy", {"equity_cents": 100000})
    cash = eq.get("cash", {"equity_cents": 100000})
    bh = eq.get("buy_hold", {"equity_cents": 100000})
    ai_sig = report.get("ai_signals") or {}
    lab = report.get("lab") or {}
    lines = [
        f"# YM // Evening Brief ({fwd.get('data_day') or 'Pending'})",
        f"Ops: {report.get('status')} ({len(report.get('alerts') or [])} alerts)",
        f"Equity: Strategy {_usd(strat.get('equity_cents'))} | Cash {_usd(cash.get('equity_cents'))} | B&H {_usd(bh.get('equity_cents'))}",
        f"Lab: {lab.get('trials', 0)} trials, {lab.get('passed', 0)} promoted",
        f"AI Signals: {ai_sig.get('count', 0)} cached",
    ]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper_db")
    parser.add_argument("--html-out", default=None)
    args = parser.parse_args(argv)
    report = ops_report.collect_report(args.paper_db)
    if args.html_out:
        Path(args.html_out).write_bytes(render_eod_html(report))
        print(f"Wrote {args.html_out}")
    else:
        print(render_eod_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
