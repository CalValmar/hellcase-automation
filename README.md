<p align="center">
  <img src="assets/logo.webp" alt="hellcase-automation logo" width="160">
</p>

# hellcase-automation

<p align="center">
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.6%2B-3776AB?logo=python&logoColor=white" alt="Python 3.6+"></a>
  <img src="https://img.shields.io/badge/platform-linux%20%7C%20systemd-FCC624?logo=linux&logoColor=black" alt="Linux / systemd">
  <img src="https://img.shields.io/badge/status-unofficial-orange" alt="Unofficial">
  <a href="https://github.com/CalValmar/hellcase-automation/commits/main"><img src="https://img.shields.io/github/last-commit/CalValmar/hellcase-automation" alt="Last commit"></a>
</p>

Unofficial automation for the Hellcase Newbie daily free case.  
Runs locally, claims for multiple accounts, records drops, and sends Discord alerts.

> Automation may violate Hellcase's terms. Use at your own risk; this is not a ban guarantee.

## What it does

- **Multi-account claims**: processes up to 2 due accounts per run (shuffled), with a ~5 min delay between them.
- **Verified claim flow**: `POST /user_level/claim_free_case/newbie` then `GET /open/newbie/state` (the case page is read-only and used for `user.nickname` / case name).
- **Local history**: successful drops are saved to `history.json` (local time, account, weapon, skin, price, rarity, exterior, `open_id`).
- **Discord alerts**: one message per verified drop or real failure (no raw API responses logged).
- **Safe scheduling**: hourly UTC systemd timer with 0–30 min random delay, lockfile to prevent concurrent runs, no service auto-restart.
- **Failure handling**: real claim errors are reported once per UTC day per account; `already_claim` is treated as a normal silent skip (no re-claim). Read-only GETs retry once on network/JSON errors; the claim call is never retried.
- **Status snapshot**: `python3 daily_reward.py --status` shows last drop/cooldown/due estimate without writing state, taking the lock, or calling the API.

## Quick start (user / laptop)

Requirements: Python 3.6+, `requests`, and `sudo` (used once for `loginctl enable-linger`).

```bash
python3 -m pip install requests
git clone https://github.com/CalValmar/hellcase-automation.git
cd hellcase-automation
./setup.sh
# fill ~/.config/hellcase-automation/config.json
./setup.sh
systemctl --user list-timers daily-reward.timer --no-pager
journalctl --user -u daily-reward.service -S today --no-pager
```

On first run, `setup.sh` creates `~/.config/hellcase-automation/config.json` from `config.example.json`.

## Quick start (Proxmox LXC / server)

Run as root from `/opt/hellcase-automation` on Debian/Ubuntu-like systems:

```bash
apt update && apt install -y git python3 python3-venv ca-certificates
git clone https://github.com/CalValmar/hellcase-automation.git /opt/hellcase-automation
cd /opt/hellcase-automation
./setup.sh --system
# fill /var/lib/hellcase/.config/hellcase-automation/config.json
./setup.sh --system
systemctl list-timers daily-reward.timer --no-pager
journalctl -u daily-reward.service -S today --no-pager
```

The system service runs as `hellcase` (`HOME=/var/lib/hellcase`). System mode does not run `git pull`; update with `git -C /opt/hellcase-automation pull` before rerunning the installer.

## Configuration

Config: `~/.config/hellcase-automation/config.json` (or `/var/lib/hellcase/.config/hellcase-automation/config.json` in system mode)

```json
{
  "discord_webhook_url": "",
  "accounts": [
    {
      "username": "",
      "xsrf": "",
      "session": ""
    }
  ]
}
```

- `discord_webhook_url`: optional; empty disables Discord alerts.
- `accounts[].username`: local label only (fallback: API nickname).
- `accounts[].xsrf` / `accounts[].session`: copy `XSRF-TOKEN` and `hellcase_session` cookies from hellcase.com. They expire (~30 days) or on logout.
- Values starting with `REPLACE_` are rejected by `setup.sh`.
- **Keep account order stable.** `state.json` is keyed by account index. Add new accounts at the end only; do not insert/reorder/delete entries (or remove `state.json` and accept reset cooldown/error tracking).

## Local state

State lives outside the checkout:

```text
~/.config/hellcase-automation/config.json
~/.local/state/hellcase-automation/
├── state.json
├── history.json
└── daily-reward.lock
```

- Back up the config/state dirs, not the repo.
- `state.json` tracks last claim / last attempt / last error day per account index.
- A non-empty invalid `history.json` is renamed to `history.json.corrupt` (and alerted once/day). Empty files are ignored.
- `history.json` is written before `state.json` so a crash keeps the drop record.

## Behavior details

- Timer: `OnCalendar=*-*-* *:00:00 UTC`, `RandomizedDelaySec=30m`, `Persistent=true`.
- Cooldown: 24h + 1 min per account.
- Failed/malformed accounts are limited to one attempt per UTC day.
- A malformed account or unexpected JSON shape does not abort the whole run.
- No `Restart=` in systemd units: a blind retry could reopen/duplicate handling.

## Safety notes

- **Do not run `python3 daily_reward.py` or `systemctl start daily-reward.service` as a test.** A due account will really claim its case.
- Never enable both user and system units at once. Remove the other mode’s unit files before switching.
- The config contains live cookies and (optionally) a Discord webhook; back up encrypted and keep permissions private (`600` files / `700` dirs).

## Development

Run tests from the repo root (offline, no Hellcase calls):

```bash
python3 -m unittest discover -s tests -t . -v
```

## Project layout

```text
.
├── assets/
│   └── logo.webp
├── daily_reward.py
├── setup.sh
├── config.example.json
├── systemd/
│   ├── daily-reward.timer
│   ├── user/daily-reward.service
│   └── system/daily-reward.service
└── tests/
```

## License

No license file is currently included in this repository.
