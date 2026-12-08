# Mobile Ops & Secrets Sync Kit — `YM // Console`

A calm, zero-friction setup for running your 1 GB DigitalOcean droplet from Windows and your iPhone 17 Pro—no typing raw SSH commands on a tiny keyboard, and no juggling `.env` files by hand.

## 1. Termius — Your 10-Second iPhone Control Panel
- **Official Docs:** [Termius](https://termius.com/)
- **Setup (5 min):**
  1. Open Termius on Windows (already signed into your Education Pro plan) -> **Hosts -> New Host**.
  2. Label it `YM // Console (SFO2)`, enter your droplet Tailscale IP (`100.71.5.6`) or public IP, username (`root`), and attach your SSH key.
  3. Open **Snippets -> New Snippet** and paste the 8 commands from `termius_snippets.json` (status/RAM, last 50 logs, manual hot backup, SQLite integrity, Tailscale Serve check, disk/RAM pulse, secret hygiene, safe isolated restart).
  4. Open Termius on your iPhone 17 Pro—your host and all 8 snippets sync automatically.

## 2. 1Password SSH Agent — Keyless Deploys on Windows
- **Official Docs:** [1Password SSH Agent](https://developer.1password.com/docs/ssh/)
- **Why:** Keeps your SSH private key encrypted inside 1Password instead of sitting as a raw file in `C:\Users\yalem\.ssh\`.
- **Setup (3 min):**
  1. Open 1Password Desktop on Windows -> **Settings -> Developer -> Use the SSH agent**.
  2. Import (or generate) your droplet SSH key inside 1Password and add the public key to `~/.ssh/authorized_keys` on the droplet.
  3. Git commits to `yale-morrow/ym-console` and SSH deploys now authenticate with Windows Hello.

## 3. Doppler — Clean Secrets Sync for `/etc/trading-paper/github.env`
- **Official Docs:** [Doppler Documentation](https://docs.doppler.com/)
- **Why:** Replaces manual edits to `/etc/trading-paper/github.env` with one encrypted vault synced to `dev` (Windows) and `prod` (droplet).
- **Secrets to store in Doppler (`ym-console` project -> `prod` config):**
  - `CONSOLE_AUTH_TOKEN`
  - `GEMINI_API_KEY`
  - `HONEYBADGER_CHECKIN_URL` ([Honeybadger Check-Ins Guide](https://docs.honeybadger.io/guides/check-ins/))
  - `AZURE_BACKUP_SAS_URL` ([Azure for Students](https://azure.microsoft.com/en-us/free/students/))
  - `ZYTE_API_KEY` (if using Upgrade #4)
- **Zero-RAM Droplet Pattern:** Keep `trading-paper-web.service` running with zero extra daemon RAM—just run `doppler secrets download --no-file --format env > /etc/trading-paper/github.env && chmod 600 /etc/trading-paper/github.env` whenever you rotate a secret.

## 4. WorkingCopy — Git on Your iPhone 17 Pro
- **Official Docs:** [Working Copy for iOS](https://workingcopy.app/)
- **Setup (2 min):**
  1. Claim Working Copy Pro via your GitHub Student Developer Pack and sign in with `yale-morrow`.
  2. Clone `yale-morrow/ym-console` (private repo).
  3. Pair it with Termius + your Tailscale `/fit` & `/hub` bookmarks so you can review diffs, tweak `CONTEXT.md`/`AGENTS.md`, or inspect backtest configs from anywhere.
