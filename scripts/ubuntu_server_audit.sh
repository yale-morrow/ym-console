#!/usr/bin/env bash
# YM // Console — Safe Ubuntu Server Operations & Update Audit
# Target: DigitalOcean Ubuntu Droplet (ubuntu-s-1vcpu-1gb-sfo2)
# Safety: Strictly READ-ONLY by default. Never restarts or modifies
#         co-resident services (life-agent-api, life-agent-worker, cleardns-pro-caddy-1)
#         and never auto-reboots.

set -uo pipefail

HR="========================================================================"
section() {
  printf "\n%s\n%s\n%s\n" "$HR" "$1" "$HR"
}

section "1. OS, KERNEL, UPTIME & REBOOT STATUS"
if [ -f /etc/os-release ]; then
  . /etc/os-release
  echo "OS:       ${PRETTY_NAME:-unknown}"
fi
echo "Kernel:   $(uname -r)"
echo "Uptime:   $(uptime -p 2>/dev/null || uptime)"
if [ -f /var/run/reboot-required ]; then
  echo "REBOOT:   REQUIRED (/var/run/reboot-required exists)"
  [ -f /var/run/reboot-required.pkgs ] && echo "Packages: $(tr '\n' ' ' < /var/run/reboot-required.pkgs)"
else
  echo "REBOOT:   Not required"
fi

section "2. APT PACKAGE & SECURITY UPDATE SCAN (READ-ONLY)"
if command -v apt-get >/dev/null 2>&1; then
  echo "Refreshing package index (requires sudo if non-root; skipping if read-only)..."
  if [ "${EUID:-$(id -u)}" -eq 0 ]; then
    apt-get -qq update || true
  fi
  UPG_COUNT=$(apt list --upgradable 2>/dev/null | grep -c '/' || true)
  SEC_COUNT=$(apt list --upgradable 2>/dev/null | grep -iE 'security|esm' | wc -l || true)
  echo "Upgradable packages: ${UPG_COUNT}"
  echo "Security updates:    ${SEC_COUNT}"
  apt list --upgradable 2>/dev/null | grep '/' | head -n 25 || true
  if systemctl is-active --quiet unattended-upgrades 2>/dev/null; then
    echo "unattended-upgrades: ACTIVE"
  else
    echo "unattended-upgrades: INACTIVE (recommend enabling for security patches)"
  fi
else
  echo "apt-get not found on this host."
fi

section "3. MEMORY, SWAP & DISK HEADROOM (1 GB DROPLET)"
free -m
echo ""
df -h / /var/lib/trading-paper /var/backups/trading-paper 2>/dev/null || df -h /
echo ""
echo "Inode usage (/):"
df -ih / | tail -n 1

section "4. YM // CONSOLE SERVICE & 64 MB RAM CAP"
if systemctl list-unit-files | grep -q '^trading-paper-web.service'; then
  STATE=$(systemctl is-active trading-paper-web.service 2>/dev/null || true)
  MAIN_PID=$(systemctl show -p MainPID --value trading-paper-web.service 2>/dev/null || echo "0")
  MEM_CUR=$(systemctl show -p MemoryCurrent --value trading-paper-web.service 2>/dev/null || echo "0")
  MEM_MAX=$(systemctl show -p MemoryMax --value trading-paper-web.service 2>/dev/null || echo "unknown")
  echo "trading-paper-web.service: ${STATE} (PID=${MAIN_PID})"
  if [ "$MAIN_PID" != "0" ] && [ -n "$MAIN_PID" ]; then
    ps -o pid,rss,vsz,pcpu,pmem,etime,comm -p "$MAIN_PID" || true
  fi
  echo "systemd MemoryCurrent: ${MEM_CUR} bytes | MemoryMax: ${MEM_MAX}"
  if curl -fsS --max-time 3 http://127.0.0.1:8817/console/fit/summary >/dev/null 2>&1; then
    echo "Local health check (127.0.0.1:8817/console/fit/summary): HTTP 200 OK"
  else
    echo "Local health check (127.0.0.1:8817/console/fit/summary): UNREACHABLE"
  fi
else
  echo "trading-paper-web.service not installed on this host."
fi

section "5. CO-RESIDENT SERVICES (READ-ONLY OBSERVATION — DO NOT TOUCH)"
for svc in life-agent-api.service life-agent-worker.service; do
  if systemctl list-unit-files | grep -q "^${svc}"; then
    printf "  %-28s %s\n" "$svc" "$(systemctl is-active "$svc" 2>/dev/null || true)"
  fi
done
if command -v docker >/dev/null 2>&1; then
  docker ps --filter "name=cleardns-pro-caddy-1" --format "  docker {{.Names}}: {{.Status}} ({{.Ports}})" 2>/dev/null || true
fi

section "6. FAILED SYSTEMD UNITS & RECENT ERRORS"
systemctl --failed --no-pager 2>/dev/null || true

section "7. SQLITE INTEGRITY & BACKUP FRESHNESS"
for db in /var/lib/trading-paper/console.sqlite /var/lib/trading-paper/paper.sqlite; do
  if [ -f "$db" ]; then
    SIZE=$(du -h "$db" | awk '{print $1}')
    CHK=$(sqlite3 "$db" 'PRAGMA integrity_check;' 2>/dev/null || echo "sqlite3 error")
    echo "  $db (${SIZE}): ${CHK}"
  else
    echo "  $db: not found"
  fi
done
if [ -d /var/backups/trading-paper ]; then
  echo "Latest backups:"
  ls -lht /var/backups/trading-paper | head -n 6
fi

section "8. TAILSCALE, NETWORK EXPOSURE & FIREWALL"
if command -v tailscale >/dev/null 2>&1; then
  tailscale status --peers=false 2>/dev/null || tailscale status 2>/dev/null | head -n 5 || true
  echo ""
  echo "Tailscale Serve config (verify Funnel is OFF):"
  tailscale serve status 2>/dev/null || true
fi
if command -v ufw >/dev/null 2>&1; then
  echo ""
  ufw status 2>/dev/null || echo "Run with sudo to inspect UFW status."
fi

section "9. SAFE NEXT-STEP UPDATE COMMANDS (MANUAL EXECUTION)"
cat <<'CMDS'
# Step A — Safe OS & security updates (does NOT auto-reboot):
  sudo apt-get update && sudo apt-get upgrade -y && sudo apt-get autoremove -y

# Step B — Run fresh offsite Azure SQLite backup + Honeybadger ping BEFORE any reboot:
  set -a && source /etc/trading-paper/github.env && set +a && python3 /opt/trading-paper/ops_watchdog_backup.py

# Step C — Only if Section 1 says REBOOT REQUIRED, reboot during a quiet window:
  sudo reboot
CMDS
