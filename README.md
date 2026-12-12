# TuxDeck

<p align="center">
  <img src="static/logo-full.svg" alt="TuxDeck logo" width="420">
</p>

A lightweight, Cockpit-style web dashboard for Linux servers. Log in with your normal Linux
account and watch the server's health from a browser.

> **Status:** early version (0.9.0). The PAM login helper, the web terminal and the alerts service have not had a security review.

## Screenshots

Shown with sample data.

![Overview with the 3D server rack](docs/overview.png)

![Security panel with hygiene checks, history and the attacker globe](docs/security.png)

![Web terminal](docs/terminal.png)

## Features

- **Security panel:** failed SSH attempts by source address, successful logins and who is logged
  in now, with brute-force flags mapped to MITRE ATT&CK
- **Server hygiene checks:** pending security updates, firewall, fail2ban, SSH root and password login,
  who has admin rights and account safety, each marked fix, review, info or OK
- **History for 24 hours, 7 days or 30 days**, with CSV and JSON export for reports
- **Attacker globe:** a rotating 3D globe marking the countries failed logins come from (offline lookup)
- **Alerts** by Telegram or email for brute force, a login after failures, a new open port and failed `sudo`
- Dark control-room interface with a rotatable 3D server rack and 3D resource towers, driven by
  live data
- Circular live gauges and graphs for CPU (per core), memory, disk, network traffic and load average
- System details, busiest processes (command names only), service health and a "needs attention" list
- Log in with a Linux username and password (checked by PAM, as Cockpit does)
- systemd service list with search, status filters and descriptions; failed services are listed first
- Listening TCP and UDP ports as a port map and table, with a check for whether a port number is free
- Recent warnings and errors from the journal, with search
- **Web terminal:** a login shell as your own Linux user, in the browser (password asked again each time)
- HTTPS with a certificate generated on each install
- No database

## Requirements

- Ubuntu/Debian, or a RHEL-family distro (RHEL, Rocky, Alma)
- Python 3.9 or newer and systemd
- Internet access during installation (Python libraries come from PyPI)

## Installation

Use **one** of these methods.

### Install script (apt or dnf based distros)

```bash
git clone https://github.com/Alpha1ne/TuxDeck.git
cd TuxDeck
sudo bash install.sh
```

### Debian package (Ubuntu/Debian)

```bash
git clone https://github.com/Alpha1ne/TuxDeck.git
cd TuxDeck
bash packaging/build-deb.sh
sudo apt update
sudo apt install ./tuxdeck_0.9.0_all.deb
```

The install script finishes by asking for a dashboard username and password (the typing is
hidden). With the `.deb` package, create a user yourself: `sudo adduser deck`.

## Usage

1. Open `https://<server-ip>:9443` in a browser.
2. Accept the warning for the self-signed certificate.
3. Log in with a normal Linux account. Root login is refused.

If a firewall is active, allow port `9443/tcp` from your own network only.

| Task | Command |
|---|---|
| Check status | `systemctl status tuxdeck` |
| Restart | `sudo systemctl restart tuxdeck` |
| View TuxDeck's logs | `sudo journalctl -u tuxdeck` |

## Architecture

```mermaid
flowchart TD
    B[Browser] -->|HTTPS and WebSocket| W["Web app (FastAPI)<br/>unprivileged tuxdeck user"]
    W -->|"/run/tuxdeck.sock"| H["session.py<br/>root: PAM check, then drops privileges"]
    H -->|runs as the logged-in user| R["bridge.py"]
    R --> P["/proc"]
    R --> S["systemctl, loginctl, ss"]
    R --> J["journalctl"]
```

## Security panel

| Indicator | Rule (selected period) | MITRE ATT&CK |
|---|---|---|
| Brute force | 5 or more failed attempts from one address | [T1110](https://attack.mitre.org/techniques/T1110/) |
| Login after failures | A successful login from that address after the 5th failure | [T1078](https://attack.mitre.org/techniques/T1078/) |

- Choose **24 hours**, **7 days** or **30 days**. History only goes back as far as your journal does
  (`journalctl --disk-usage`; many servers keep a few weeks). Very busy servers are limited to the newest
  20,000 (24 hours), 100,000 (7 days) or 200,000 (30 days) SSH messages, and the page says so.
- **Export:** *Sources CSV*, *Logins CSV* and *Report JSON* download what is on screen. Usernames come from
  attackers, so a CSV cell starting with `=`, `+`, `-` or `@` gets a leading `'` to stop spreadsheets running it.
- Reads only `sshd` messages logged as root, so ordinary users cannot plant fake entries.
- A username containing a fake address does not change the reported source.
- Needs the `systemd-journal`, `adm` or `wheel` group.
- Indicators are prompts to investigate, not proof of an attack.

### Server hygiene checks

All read-only, run as the account you log in with, and refreshed every 5 minutes.

| Check | What it looks at |
|---|---|
| SSH root login, SSH password login | `sshd_config` (first value wins, `Include` files and `Match` blocks handled) |
| Software updates, restart needed | `apt` or `dnf` package lists (as fresh as the last `apt update`), `/var/run/reboot-required` |
| Automatic updates | `unattended-upgrades` or `dnf-automatic` |
| Host firewall | `ufw` or `firewalld` (a cloud security group may still protect you without one) |
| fail2ban | Whether it runs, and bans in the last 24 hours |
| Admin rights | Members of `sudo`, `wheel` or `admin` |
| Account safety | Extra accounts with UID 0, accounts with an empty password field |
| TuxDeck alerts | Whether the alerts timer is on |

### Attacker globe

The country comes from an offline database ([GeoIP2Fast](https://github.com/rabuchaim/geoip2fast), MIT, with
bundled MaxMind GeoLite2 data from June 2024). Nothing is sent over the network. Each marker is the centre of a
country, not the attacker's position, and VPNs and proxies hide the real origin. The bundled data covers
IPv4 only, so IPv6 and private addresses are listed as "no country". Drag the globe or use the arrow keys.

This product includes GeoLite2 data created by MaxMind, available from <https://www.maxmind.com>.
Map shapes: [Natural Earth](https://www.naturalearthdata.com) via world-atlas (ISC). Country positions:
[mledoze/countries](https://github.com/mledoze/countries) (ODbL).

## Alerts (Telegram or email)

Run once on the server:

```bash
sudo tuxdeck-alerts setup
```

It asks for a Telegram bot token (from [@BotFather](https://t.me/BotFather)) or SMTP details, with the token and
password typed at a hidden prompt, sends a test message and only then turns on the timer. Checks run every minute.

| Alert | When |
|---|---|
| Brute force (T1110) | 5 or more failures from one address (again after 6 hours if it continues) |
| Login after failures (T1078) | **Critical**: a successful login from an address that was brute forcing |
| New open port | A port that was not listening before (the first run only records what is open) |
| Failed `sudo` | Wrong password or "not in sudoers" |

| Command | Purpose |
|---|---|
| `sudo tuxdeck-alerts setup` | Set up or change the channels and which alerts you want |
| `sudo tuxdeck-alerts test` | Send a test message |
| `sudo tuxdeck-alerts status` | Show what is on, without showing secrets |
| `sudo tuxdeck-alerts disable` | Stop the timer |

- Runs as its own `tuxdeck-alerts` user in a sandboxed systemd service, not as root and not inside the web app.
- The settings file `/etc/tuxdeck/alerts.conf` (token and password) is readable only by root and that user (mode 0640).
- A message is recorded as sent only after delivery succeeds, so a failed send is retried on the next run.
- Error messages never contain the token. Names from logs are cleaned of control characters.
- If the server is down or loses internet, it cannot alert you. It is a convenience, not a monitoring service.

## Security

- Passwords are not stored or logged.
- Only the `tuxdeck` group can connect to the login socket.
- The root helper uses the Python standard library only.
- Root and `nologin` accounts are refused.
- Five failed logins from one address block it for 5 minutes (reset when the service restarts).
- WebSocket connections from other websites are rejected.
- Use it on a LAN, VPN or firewall rule limited to your IP. **Do not open port 9443 to everyone.**
- **Terminal:** it runs as the account you log in with, never as root, so it can do only what that
  account can do over SSH. A stolen password now gives a shell, so keep port 9443 on a VPN or limited to your IP.
  Opening and closing are logged (`sudo journalctl -u tuxdeck | grep Terminal`). It closes after 30 minutes
  without typing, and everything started in it stops when it closes. It does not appear in `who` or wtmp, and
  commands are not audited unless you set up `auditd`.
- **Turn the terminal off:** `sudo touch /etc/tuxdeck/terminal.off` (takes effect at once; delete the file to turn it back on).
- The page may use inline styles, which the terminal library needs; scripts still load only from TuxDeck itself.
  The terminal uses [xterm.js](https://xtermjs.org) (MIT), included in `static/vendor`.
- The journal view shows only what your account may read. Members of `adm` or
  `systemd-journal` see more.

## Troubleshooting

| Problem | Check |
|---|---|
| "Login service is not available." | `systemctl status tuxdeck-session.socket` |
| Security page says logs cannot be read | `sudo usermod -aG systemd-journal <user>`, then log in again |
| 7 or 30 days shows little | The journal is shorter than that: `journalctl --disk-usage` |
| Countries missing | `/opt/tuxdeck/venv/bin/pip show geoip2fast`; IPv6 and private addresses have no country |
| No alerts arrive | `sudo tuxdeck-alerts test`, then `systemctl status tuxdeck-alerts.timer` and `sudo journalctl -u tuxdeck-alerts -n 20` |
| Terminal says "turned off" | Delete `/etc/tuxdeck/terminal.off` |
| Password refused | `sudo journalctl -u 'tuxdeck-session@*' -n 20` |

## Uninstall

| Installed with | Command |
|---|---|
| Install script | `sudo bash uninstall.sh` (from the cloned folder) |
| Debian package | `sudo apt purge tuxdeck` |

## Project layout

| Path | Purpose |
|---|---|
| `app/server.py` | Web server |
| `app/session.py` | PAM login helper |
| `pam/` | PAM settings for Debian and RHEL |
| `tests/` | Parser tests: `python3 -m unittest discover tests` |
| `app/bridge.py` | Collects system information |
| `app/terminal.py` | Runs the shell for the web terminal |
| `app/alerts.py` | Telegram and email alerts (`tuxdeck-alerts` command) |
| `app/geo.py` | Offline country lookup |
| `static/` | Web page (`rack.js` draws the rack, `viz.js` the charts and towers, `globe.js` the attacker globe, `terminal.js` the terminal) |
| `static/geo.js` | Generated map data for the globe (`tools/make_map_data.py`) |
| `static/vendor/` | xterm.js terminal library (MIT) |
| `install.sh`, `uninstall.sh` | Script-based setup and removal |
| `tuxdeck*.service`, `tuxdeck-session.socket`, `tuxdeck-alerts.timer` | systemd units |
| `packaging/build-deb.sh` | Builds the `.deb` package |

## Publishing an APT repository (maintainer, not live yet)

The `apt-repo` workflow builds, signs and publishes the repository to GitHub Pages. It is
run by hand from the Actions tab and needs:

1. **Settings > Pages > Source:** GitHub Actions
2. **Settings > Secrets and variables > Actions:** a secret named `APT_GPG_KEY` holding an
   ASCII-armored private signing key without a passphrase

Raise `VERSION` in `packaging/build-deb.sh` for every release, or `apt` will not see an update.

Once published, users install with:

```bash
curl -fsSL https://alpha1ne.github.io/TuxDeck/tuxdeck.gpg | sudo tee /usr/share/keyrings/tuxdeck.gpg >/dev/null
echo "deb [signed-by=/usr/share/keyrings/tuxdeck.gpg] https://alpha1ne.github.io/TuxDeck stable main" | sudo tee /etc/apt/sources.list.d/tuxdeck.list
sudo apt update
sudo apt install tuxdeck
sudo adduser deck                          # login user for the dashboard
sudo usermod -aG systemd-journal deck      # lets it read system logs
```

Update later with `sudo apt update && sudo apt upgrade`.

## Roadmap

- Publish the APT repository
- Start, stop and restart for approved services
- Offline IPv6 country lookup

## License

[MIT](LICENSE)
