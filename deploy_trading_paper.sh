#!/bin/bash
set -eu
if [ "$(hostname -s)" != ym-console-vm ]; then
  echo "Deployment refused. Connect to ym-console-vm." >&2
  exit 1
fi
free -m
ss -lnt
if ! id trading-paper >/dev/null 2>&1; then useradd --system --home-dir /var/lib/trading-paper --shell /usr/sbin/nologin trading-paper; fi
install -d -m 0755 /opt/trading-paper
install -d -m 0750 -o trading-paper -g trading-paper /var/lib/trading-paper
install -m 0644 trading_paper.py paper_ledger.py paper_cohort.py market_data.py ops_report.py sec_edgar.py hypothesis_lab.py ai_signals.py eod_report.py hub_ui.py auth_guard.py console_store.py console_oracle.py jarvis_briefing.py gemini_client.py fit_analytics.py fit_oracle.py watchlist_service.py external_connectors.py device_agent.py backup_dbs.py test_paper_ledger.py test_trading_paper.py test_paper_cohort.py test_market_data.py test_ops_report.py test_sec_edgar.py test_hypothesis_lab.py test_ai_signals.py test_console_store.py test_security.py test_device_telemetry.py trading_research.py research_history.py /opt/trading-paper/
install -m 0644 focus_and_fleet_sync.py zyte_connector.py ym_common.py /opt/trading-paper/
cd /opt/trading-paper
runuser -u trading-paper -- python3 -B -m unittest -q test_paper_ledger test_trading_paper test_paper_cohort test_market_data test_ops_report test_sec_edgar test_hypothesis_lab test_ai_signals test_console_store
runuser -u trading-paper -- python3 -B trading_paper.py fixture /var/lib/trading-paper/paper.sqlite
runuser -u trading-paper -- python3 -B trading_paper.py fixture /var/lib/trading-paper/paper.sqlite
cat >/etc/systemd/system/trading-paper-web.service <<'EOF'
[Unit]
Description=Private trading paper dashboard
[Service]
User=trading-paper
EnvironmentFile=-/etc/trading-paper/github.env
ExecStart=/usr/bin/python3 -B /opt/trading-paper/trading_paper.py web /var/lib/trading-paper/paper.sqlite
Restart=on-failure
MemoryMax=64M
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=/var/lib/trading-paper
[Install]
WantedBy=multi-user.target
EOF
cat >/etc/systemd/system/trading-paper-job.service <<'EOF'
[Unit]
Description=Trading paper market-data job
[Service]
Type=oneshot
User=trading-paper
Environment=TRADING_FORWARD_START=2026-12-02
EnvironmentFile=-/etc/trading-paper/market-data.env
ExecStart=/usr/bin/python3 -B /opt/trading-paper/trading_paper.py scheduled /var/lib/trading-paper/paper.sqlite
MemoryMax=128M
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=/var/lib/trading-paper
EOF
if [ -f /etc/trading-paper/paper-heartbeat.curl ]; then
  chown root:trading-paper /etc/trading-paper/paper-heartbeat.curl
  chmod 0640 /etc/trading-paper/paper-heartbeat.curl
  install -d -m 0755 /etc/systemd/system/trading-paper-job.service.d
  cat >/etc/systemd/system/trading-paper-job.service.d/heartbeat.conf <<'EOF'
[Service]
BindReadOnlyPaths=/etc/trading-paper/paper-heartbeat.curl
ExecStartPost=-/usr/bin/curl -q --config /etc/trading-paper/paper-heartbeat.curl --proto =https --fail --silent --connect-timeout 5 --max-time 10 --retry 2 --retry-max-time 25 --output /dev/null
EOF
fi
cat >/etc/systemd/system/trading-paper.timer <<'EOF'
[Unit]
Description=Daily trading paper check
[Timer]
Unit=trading-paper-job.service
OnCalendar=*-*-* 17:15:00 America/New_York
Persistent=true
[Install]
WantedBy=timers.target
EOF
cat >/etc/systemd/system/trading-research.service <<'EOF'
[Unit]
Description=Scan public sources for trading research
[Service]
Type=oneshot
User=trading-paper
EnvironmentFile=-/etc/trading-paper/market-data.env
EnvironmentFile=-/etc/trading-paper/github.env
ExecStart=/usr/bin/python3 -B /opt/trading-paper/trading_research.py /var/lib/trading-paper/research.sqlite
TimeoutStartSec=90
MemoryMax=64M
Nice=10
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=/var/lib/trading-paper
EOF
cat >/etc/systemd/system/trading-research.timer <<'EOF'
[Unit]
Description=Check trading research sources every two hours
[Timer]
OnCalendar=*-*-* 00/2:07:00 UTC
Persistent=true
[Install]
WantedBy=timers.target
EOF
cat >/etc/systemd/system/trading-cohort-job.service <<'EOF'
[Unit]
Description=Multi-ETF delayed SIP paper cohort job
[Service]
Type=oneshot
User=trading-paper
Environment=TRADING_COHORT_START=2026-12-07
EnvironmentFile=-/etc/trading-paper/market-data.env
ExecStart=/usr/bin/python3 -B /opt/trading-paper/paper_cohort.py scheduled /var/lib/trading-paper/cohort.sqlite
MemoryMax=128M
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=/var/lib/trading-paper
EOF
cat >/etc/systemd/system/trading-cohort.timer <<'EOF'
[Unit]
Description=Daily multi-ETF paper cohort check
[Timer]
Unit=trading-cohort-job.service
OnCalendar=*-*-* 17:20:00 America/New_York
Persistent=true
[Install]
WantedBy=timers.target
EOF
systemd-analyze verify /etc/systemd/system/trading-paper-{web,job}.service /etc/systemd/system/trading-paper.timer /etc/systemd/system/trading-research.{service,timer} /etc/systemd/system/trading-cohort-job.service /etc/systemd/system/trading-cohort.timer
systemctl daemon-reload
systemctl enable --now trading-paper-web.service trading-paper.timer trading-research.timer trading-cohort.timer
systemctl start trading-research.service
systemctl restart trading-paper-web.service
# Keep the active bearer credential out of command arguments and logs.
python3 - "$(systemctl show trading-paper-web.service -p MainPID --value)" <<'PY'
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

for attempt in range(6):
    try:
        entries = Path(f"/proc/{int(sys.argv[1])}/environ").read_bytes().split(b"\0")
        env = dict(item.split(b"=", 1) for item in entries if b"=" in item)
        token = env[b"CONSOLE_AUTH_TOKEN"].decode().strip()
        if not token:
            raise SystemExit("Missing console authentication")
        request = Request("http://127.0.0.1:8817/fixture", headers={"Authorization": "Bearer " + token})
        with urlopen(request, timeout=5) as response:
            page = response.read().decode()
        break
    except (OSError, KeyError):
        if attempt == 5:
            raise SystemExit("Authenticated fixture check failed")
        time.sleep(1)
if not all(x in page for x in ("fixture", "939.64", "964.81", "Recent simulated fills")):
    raise SystemExit("Unexpected fixture page")
print("Dashboard persisted values verified")
PY
systemctl show trading-paper-web.service -p MemoryCurrent -p MemoryPeak
systemctl list-timers --all trading-paper.timer trading-research.timer
