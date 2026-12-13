# YM Console deployment on Azure

Use `ssh -i "$HOME/.ssh/ym-console-vm_key.pem" -o StrictHostKeyChecking=yes azureuser@100.104.117.85` over Tailscale. Confirm `hostname -s` returns `ym-console-vm` before staging. Use sudo on that host. The installer runs locally on the destination and rejects other hostnames. The old DigitalOcean host is for read-only retirement checks only.

## Historical forward-session patch

The existing Ubuntu installer, `deploy_trading_paper.sh`, runs as root from a directory containing the Python sources and tests. It installs those files in `/opt/trading-paper`, runs both test modules as `trading-paper`, runs the fixture twice, installs systemd units, enables the dashboard and timers, and checks the fixture page. The paper job runs at 17:15 New York time. The research timer runs every two hours. State lives under `/var/lib/trading-paper` and the dashboard listens on loopback port 8817.

The audit recorded two December 2 intents created with November 30 bars. Those intents were preserved in an invalidated namespace. This patch tightens the forward decision to require usable data for the immediately preceding exchange session. The regression uses a synthetic row outside the exchange calendar to exercise the guard directly. The regular Alpaca input path already validates regular-session coverage.

## Test and stage

On Windows, from the fix branch, run:

```powershell
python -B -m unittest -v test_paper_ledger test_trading_paper
```

Upload `trading_paper.py`, `test_trading_paper.py`, `paper_ledger.py`, `test_paper_ledger.py`, and `trading_research.py` over SSH to a fresh staging directory on Ubuntu, with strict host-key checking. In that staging directory run:

```bash
python3 -B -m unittest -v test_paper_ledger test_trading_paper
sha256sum trading_paper.py
```

For this update, use the existing units and replace only the changed runtime module. Compare the other staged runtime files with their installed copies. Review any differences before proceeding. The full installer also rewrites the unit configuration and runs the research job.

## Update the existing Ubuntu install

Run as root from the tested staging directory, outside the paper job's scheduled window. If the job is active, wait for it to finish before updating.

```bash
set -eu
if [ "$(hostname -s)" != ym-console-vm ]; then
  echo "Deployment refused. Connect to ym-console-vm." >&2
  exit 1
fi
systemctl list-timers --all trading-paper.timer trading-research.timer
systemctl show trading-paper-job.service -p ActiveState -p Result
test "$(systemctl show trading-paper-job.service -p ActiveState --value)" = inactive
cmp paper_ledger.py /opt/trading-paper/paper_ledger.py
cmp trading_research.py /opt/trading-paper/trading_research.py
backup=$(mktemp /opt/trading-paper/trading_paper.py.backup.XXXXXX)
cp -p /opt/trading-paper/trading_paper.py "$backup"
printf 'Rollback file: %s\n' "$backup"
staged=$(mktemp /opt/trading-paper/trading_paper.py.staged.XXXXXX)
install -m 0644 trading_paper.py "$staged"
mv -fT "$staged" /opt/trading-paper/trading_paper.py
systemctl restart trading-paper-web.service
```

## Verify

```bash
sha256sum /opt/trading-paper/trading_paper.py
systemctl is-active trading-paper-web.service trading-paper.timer trading-research.timer
ss -lnt sport = :8817
curl --retry 3 --retry-connrefused -fsS http://127.0.0.1:8817/fixture -o /dev/null
curl -fsS http://127.0.0.1:8817/forward-iex -o /dev/null
```

Compare the installed hash with the staged hash. Confirm port 8817 is loopback-only. After the next regular paper job, check `journalctl -u trading-paper-job.service -n 30 --no-pager` and review the forward dashboard. HTTP health confirms the page responds. The new forward result and its data date establish whether the scheduled run processed a completed session. An intent or fill depends on the exchange calendar, data coverage, and the pre-open decision.

For rollback, repeat the atomic install and web restart using the printed backup file as the source. Leave SQLite state, credentials, and systemd units in place.
