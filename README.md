# TuxDeck

<p align="center">
  <img src="static/logo-full.svg" alt="TuxDeck logo" width="420">
</p>

A lightweight, Cockpit-style web dashboard for Linux servers. Log in with your normal Linux
account, then monitor the server, check its security, see which tools and services run on it, and
open a terminal, all from a browser. See the [changelog](CHANGELOG.md) for what changed in each version.

> **Status:** version 0.19.0. Checked with automated tests and an independent code review, but **not professionally audited**.
> Read [SECURITY.md](SECURITY.md) before you put it on a real server, and keep it off the open internet.

## Screenshots

Shown with sample data.

![Login page](docs/login.png)

![Overview with the 3D server rack](docs/overview.png)

The same page in the **light theme** (the Theme button cycles Auto, Light and Dark):

![Overview in the light theme](docs/overview-light.png)

![Services with a health ribbon](docs/services.png)

![Services in the light theme](docs/services-light.png)

![Processes page](docs/processes.png)

![Processes in the light theme](docs/processes-light.png)

![Ports page](docs/ports.png)

![Security panel with file integrity, hygiene checks, history and the attacker globe](docs/security.png)

![Security in the light theme](docs/security-light.png)

![History page](docs/history.png)

![ATT&CK techniques and blocked addresses](docs/security-attack.png)

![Updates page](docs/updates.png)

![Docker page](docs/docker.png)

![Schedule page](docs/schedule.png)

![Users page](docs/users.png)

![Files page](docs/files.png)

![Disk page](docs/disk.png)

![Firewall page](docs/firewall.png)

![Servers page](docs/servers.png)

![Tools and services page with Docker details](docs/tools.png)

![Web terminal](docs/terminal.png)

## Features

**Monitor**
- Compact live gauges with sparklines for CPU (per core), memory, disk, network traffic and load average.
  Charts have axes and units, and a hover read-out shows the exact value at any moment
- A detailed, rotatable 3D server rack and 3D resource towers driven by live data: per-core CPU meters
  and spinning fans, memory modules, drive bays, a 64-lamp service matrix, network ports with traffic
  lights, a log console, a stack light showing the worst status, a glass door and a floor reflection.
  The **Expand** button shows it full width (Esc closes). Hover a rack unit for its
  figures, click Services, Network or Logs to open that page. The rack glows amber or red when
  something needs attention
- System details, busiest processes (command names only), service health and a "needs attention" list
- systemd services with a health ribbon, a status light on every row, search and status filters;
  failed services come first
- Listening TCP and UDP ports as a port map and table, with a check for whether a port number is free
- Recent warnings and errors from the journal on a dark glass screen, colour-coded by severity, with search

**Tools and services**
- Finds about 75 well-known tools (Docker, Jenkins, Ansible, Terraform, nginx, databases, monitoring and
  security tools, languages and more) and shows each one's status, version, service details, the ports it
  uses and how TuxDeck knows it is there. Docker containers are listed when your account may see them
- Shows the real logo of each tool (62 of them) on the cards, the detail view, matching Services rows and the
  added-software table. The logos are bundled with TuxDeck, so no page loads anything from another site
- A second table lists software that people installed on purpose (apt history and snaps)

**Files and disk**
- **Files** page: browse, download (up to 50 MB), upload (up to 25 MB), make folders, rename and delete (files and empty
  folders). Everything happens as the account you logged in with, never as root
- **Disk** page: what is using the space, biggest first, with bars you can click into. It stays on one disk and
  gives up after 10 seconds on huge folders, saying so

**Server management**
- **Firewall** page: your ufw rules in order, with TuxDeck's own blocks marked (read only; sudo or admin accounts)
- **Servers** page: a list of your other TuxDeck servers (kept in your browser) with online or offline, reply time,
  certificate type and fingerprint, plus an Open button. It checks from the server, and sends no passwords
- **Services**: start, stop or restart a service with a confirm step (sudo or admin accounts; TuxDeck, ssh,
  networking and other lock-out services are protected)
- **Docker**, **Schedule** (systemd timers and cron) and **Users** pages, all read only

**History and updates**
- **History** page: CPU, memory, disk, load and network for 1 hour up to 30 days, kept by a small background
  service (a reading every 30 seconds, 31 days kept), with gaps shown honestly and the busiest moments dashed
- **Updates** page (apt systems): waiting updates with security ones first, whether a restart is needed, when the
  package list was refreshed, whether automatic security updates are on, and recent package changes. It only
  shows; it never installs anything

**Security**
- Failed SSH attempts by source address, successful logins and who is logged in now, with brute-force
  flags mapped to MITRE ATT&CK
- Server hygiene checks: pending security updates, firewall, fail2ban, SSH root and password login, who has
  admin rights and account safety, each marked fix, review, info or OK
- Each technique TuxDeck recognises (T1110.001 Password Guessing, T1110.003 Password Spraying, T1078 Valid
  Accounts) is tagged on the source address and explained with what to do about it
- **Block an address** with one click and a confirm step (needs a `sudo` or `admin` account). It uses `ufw`
  when that is on, otherwise its own `nftables` table. Public addresses only; never your own address or the
  server's. Every block is listed and can be undone, and survives a reboot
- History for 24 hours, 7 days or 30 days, with CSV, JSON and a printable **HTML report** for reports
- A rotating 3D globe marking the countries failed logins come from (offline lookup)
- Alerts by Telegram or email for brute force, a login after failures, a new open port, failed `sudo` and changed important files, edited on the **Alerts** page
- **File integrity watch** for passwd, shadow, sudoers, SSH keys, cron and more, with Scan now and Accept changes
- **Processes** page with end, pause and priority change (administrators only), a **light theme**, and install as an app
- **Log search** across the whole journal by words, level, service and time, with CSV download
- Optional **two-factor login** with any authenticator app (recommended)

**Access and safety**
- Log in with a Linux username and password (checked by PAM, as Cockpit does); only members of the group
  `tuxdeck-users` are allowed, and root is refused. The login page has a show/hide button, a Caps Lock
  warning and a busy state
- Automatic logout after 15 idle minutes (changeable), with a warning before it happens
- **Web terminal:** a login shell as your own Linux user, in the browser (password asked again each time)
- HTTPS with a certificate generated on each install, and no database

**Interface**
- Dark control-room design that fits a laptop screen without scrolling: a fixed header with the page title
  and one scrolling area, slim stat strips on the list pages and sticky table headers
- **Compact / Comfortable switch** in the header (compact is the default) changes the text and spacing size
  and is remembered in your browser
- Tilting cards and glowing status lights
- **Motion switch** in the header (it also follows your system's reduce-motion setting): turns every
  animation off and cuts the rack to a few redraws a second, for slow machines, remote desktops or
  battery. Drawing also stops while the rack is off screen or the tab is hidden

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
sudo apt install ./tuxdeck_0.19.0_all.deb
```

The install script finishes by asking for a dashboard username and password (the typing is
hidden), and allows that user to log in. With the `.deb` package, create a user yourself:

```bash
sudo adduser deck
sudo usermod -aG tuxdeck-users,systemd-journal deck
```

`tuxdeck-users` is the group allowed to log in to the dashboard, and `systemd-journal` lets the account read system logs.

**Who may change things?** Anyone in `tuxdeck-users` can look. Only **administrators** (the `sudo` group, or `wheel` on Red Hat family systems) can use the change buttons:
start/stop services, block addresses, alert settings, accept file changes, end or renice processes. The installer asks about this when it creates or updates your dashboard user:

| Question | Default | What it does |
|---|---|---|
| Make the user an administrator? | No | adds the user to `sudo` (or `wheel`); this also lets them run `sudo` on the server |
| Let the user see Docker? | No | adds the user to `docker`, which is effectively root, so it is asked on its own |

To answer without being asked (for scripts): `sudo TUXDECK_ADMIN=yes TUXDECK_DOCKER=no bash install.sh`. Later, by hand: `sudo usermod -aG sudo <username>`, then log in again.
The installer prints the certificate fingerprint; see [SECURITY.md](SECURITY.md#https-and-the-certificate).

### Upgrading

Run `git pull` and `sudo bash install.sh` again (or install the newer `.deb`). The installer also adds the hourly file integrity timer. **From 0.9.x:** only members of
`tuxdeck-users` can log in now, so add your existing login users: `sudo usermod -aG tuxdeck-users <username>`.

## Usage

1. Open `https://<server-ip>:9443` in a browser.
2. Accept the warning for the self-signed certificate.
3. Log in with a Linux account that is in the group `tuxdeck-users`. Root login is refused.

If a firewall is active, allow port `9443/tcp` from your own network only.

| Task | Command |
|---|---|
| Check status | `systemctl status tuxdeck` |
| Restart | `sudo systemctl restart tuxdeck` |
| View TuxDeck's logs | `sudo journalctl -u tuxdeck` |
| Allow another user | `sudo usermod -aG tuxdeck-users <username>` |
| Let a user change things (administrator) | `sudo usermod -aG sudo <username>`, then log in again |

Tips: the **Compact** button in the header switches to larger text, the **Tools** page lists what is installed and running, the **Security** page shows login attempts,
and the **Motion on** button in the header turns animations off if the Overview feels heavy.

Settings (listen address, port, idle logout) go in `/etc/tuxdeck/tuxdeck.env`; see [SECURITY.md](SECURITY.md#settings).

## Architecture

```mermaid
flowchart TD
    B[Browser] -->|HTTPS and WebSocket| W["Web app (FastAPI)<br/>unprivileged tuxdeck user"]
    W -->|"/run/tuxdeck.sock"| H["session.py<br/>root: PAM check, then drops privileges"]
    H -->|runs as the logged-in user| R["bridge.py"]
    R --> P["/proc"]
    R --> S["systemctl, loginctl, ss"]
    R --> J["journalctl"]
    R --> T["inventory.py<br/>tools and services finder"]
    R -->|read only| D[("history.db<br/>tuxdeck-history service")]
    W -->|"/run/tuxdeck-admin.sock"| A["admin.py<br/>root: block or unblock one address"]
```

The history service and the firewall helper are separate small services, so the web app itself still has no
rights. The helper only accepts `status`, `ban` and `unban` for one address, from the web app, for a logged-in
account in `sudo`, `admin` or `wheel`. Addresses that must never be blocked can be listed in
`/etc/tuxdeck/never-ban.conf`, one per line.

## Tools and services page

The scan runs in the background every 30 seconds as the user who is logged in, and never changes anything.

| What it shows | Where it comes from |
|---|---|
| Whether a tool is installed | Its program in `PATH`, an apt, dnf or snap package, a systemd service or a running process |
| Status: running, stopped, failed or installed | `systemctl show` for the tool's services, then running processes |
| Version | The package version, else the program's own `--version` (remembered until the program changes) |
| Ports | Open ports that match the tool's usual port numbers, **only while the tool is running** |
| Docker containers | `docker ps -a`, only if your account may talk to Docker |
| Software added by people | `/var/log/apt/history.log` (explicit installs, with who and when) and installed snaps |

Limits: a normal user cannot see which process owns a port, so ports are matched by the tool's usual numbers
and another program on the same port would look the same. Tools that are not in the built-in list
(`app/inventory.py`, `CATALOG`) only appear under "Software added by people". TuxDeck does not add anyone
to the `docker` group, because that group is as powerful as root.

## Log search

![Log search](docs/log-search.png)

**Logs > Search the journal** looks through the whole journal, not just the last 50 lines. Type words (all must appear, any case; put `-` before a word to leave
out lines with it), pick a level, a service and a time range from 1 hour to 30 days, and press Search. Matches are highlighted and **Download CSV** saves them.
You see only what your own account may read; add it to the `systemd-journal` group to see everything.

## File integrity watch

![File integrity](docs/file-integrity.png)

On the Security page, **File integrity** tells you when an important file changes: `/etc/passwd`, `/etc/shadow`, sudoers, SSH settings and
`authorized_keys`, cron, PAM, your systemd units and a few key programs. The first scan (a few minutes after install) saves a baseline; a root timer then compares every hour.
Each change shows as Changed, New or Removed. If you made the change, press **Accept changes**; if not, find out who did. **Scan now** checks at once.

| Command (on the server) | What it does |
|---|---|
| `sudo tuxdeck-integrity status` | Shows the last result |
| `sudo tuxdeck-integrity scan` | Checks now |
| `sudo tuxdeck-integrity accept` | Makes the files as they are now the new baseline |
| `tuxdeck-integrity list` | Lists the paths being watched |

Add your own paths (one per line, `*` allowed) to `/etc/tuxdeck/integrity.paths`. With alerts set up you also get a Telegram or email message about changes.

## Alerts page

![Alerts page](docs/alerts.png)

**Alerts** shows where alerts go and lets you choose what they cover: SSH brute force, a login after many failures, new ports, failed sudo, changed files, the services to watch
and the disk limit. **Send a test message** and **Check now** are there too. Setting up Telegram or email (which needs tokens) stays on the server: `sudo tuxdeck-alerts setup`.
You need an account in the `sudo` group to change anything.

## Live numbers for your other servers

![Servers with live numbers](docs/servers-live.png)

On the **Servers** page, a row with a TuxDeck server has **Add live data**. On that other server run `sudo tuxdeck-metrics enable` once, then `sudo tuxdeck-metrics show`, and paste the token.
CPU, memory, disk and load then update every 10 seconds. The token only reads those numbers, is kept in this browser, and is sent only when the other server's certificate is trusted
(for example a DuckDNS one) or you have pinned its fingerprint.

## Processes page

A sortable, filterable list of running processes (CPU like `top`, memory, priority, threads, age), refreshed every 3 seconds. Anyone who can log in can look; only
administrators (the `sudo` group) can end, pause/resume or renice a process. TuxDeck itself, SSH, networking, systemd, dbus and kernel threads are protected, and
the process number, start time and name are re-checked before anything is sent, so a recycled number can never hit the wrong program.

## Light theme and installing as an app

The **Theme** button in the top bar cycles Auto, Light and Dark. To install TuxDeck as an app on a phone or laptop, open it over a **trusted** HTTPS address
(see the DuckDNS section; browsers refuse service workers on a self-signed certificate) and use the browser's *Install* / *Add to Home screen*.
Offline you only get the page shell; live data always comes from the server.

## Two-factor login (optional, recommended)

![Two-factor card on the Security page](docs/two-factor-card.png)

A stolen password alone then no longer gets anyone in. It works with any authenticator app (Google Authenticator, Aegis,
Microsoft Authenticator, 1Password and others).

1. Log in, open **Security**, press **Turn on** in the *Two-factor login* card (or **Set it up** on the banner).
2. Type your password, scan the QR code with the app (or type the setup key), and type the 6-digit code the app shows.
3. Save the 8 backup codes somewhere safe. Each works once if you lose your phone, and they are shown only once.

From then on, logging in to the dashboard or the terminal asks for a code after the password. To turn it off, use the same card
(password and a code needed). If you lose the phone and the backup codes, someone with root on the server runs
`sudo tuxdeck-2fa reset <user>`. The server's clock must be correct, or codes will not match.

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

## Prometheus and Grafana

TuxDeck can publish its numbers for Prometheus at `https://your-server:9443/metrics`: CPU time by mode, memory, load,
uptime, disk space per disk, network bytes per interface and the number of dashboard sessions. It does not exist (404)
until you turn it on, and then it needs a secret token.

| Command | Purpose |
|---|---|
| `sudo tuxdeck-metrics enable` | Make a secret token (kept in `/etc/tuxdeck/metrics.token`) and turn the page on; run again to replace the token |
| `sudo tuxdeck-metrics show` | Print the lines to add to `prometheus.yml` (it never prints the token) |
| `sudo tuxdeck-metrics disable` | Turn it off and delete the token |

Wrong tokens are rate limited, so guessing does not work.

## Trusted HTTPS with a free DuckDNS name (no browser warning)

1. Make a free name and note your token at [duckdns.org](https://www.duckdns.org), and point the name at your
   server's address. A private address such as `192.168.1.20` works, because the certificate is proved by a DNS record,
   not by visiting your server.
2. Run `sudo tuxdeck-https setup` (a terminal on the server). It asks for the name and the token (typed hidden),
   installs `certbot` from your distro, gets a Let's Encrypt certificate and switches TuxDeck to it.
3. Open `https://yourname.duckdns.org:9443`. certbot renews it by itself.

| Command | Purpose |
|---|---|
| `sudo tuxdeck-https setup` | Get the certificate and switch TuxDeck to it |
| `sudo tuxdeck-https status` | Show the name and when the certificate ends |
| `sudo tuxdeck-https remove` | Go back to the self-signed certificate |

The token is kept in `/etc/tuxdeck/duckdns.conf` (root only) and never appears on a command line. A token can change
your DuckDNS records, so regenerate it on duckdns.org if you stop using this.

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
| `sudo tuxdeck-alerts watch add nginx` | Tell me when the nginx service stops, and when it is back (also `watch remove NAME`, `watch list`) |
| `sudo tuxdeck-alerts watch disk 90` | Tell me when the `/` disk is over 90% full (`off` to stop) |

- Runs as its own `tuxdeck-alerts` user in a sandboxed systemd service, not as root and not inside the web app.
- The settings file `/etc/tuxdeck/alerts.conf` (token and password) is readable only by root and that user (mode 0640).
- A message is recorded as sent only after delivery succeeds, so a failed send is retried on the next run.
- Error messages never contain the token. Names from logs are cleaned of control characters.
- If the server is down or loses internet, it cannot alert you. It is a convenience, not a monitoring service.

## Security

The full explanation is in [SECURITY.md](SECURITY.md). In short:

- **Status: beta.** Version 0.22.3 had a static scan, a dependency audit and fuzzing of the root helper and the parsers (100,000+ hostile inputs, no command injection).
  It has **not** had an independent audit or a penetration test. Run it behind a firewall or VPN, turn on two-factor, and read the limits in SECURITY.md first.

- Only members of `tuxdeck-users` can log in. Root and `nologin` accounts are refused, and every kind of
  failure gives the same message after about the same delay.
- Passwords are checked by PAM and are never stored or logged.
- Optional two-factor login (recommended), see above. It protects the dashboard and terminal, not SSH.
- 5 failed logins from one address block it for 5 minutes; there are also per-username limits and caps on
  connections and sessions.
- The web app runs as an unprivileged user with a strict systemd sandbox. Only a small helper runs as root,
  and only to check the password and drop to the user.
- Idle dashboards log out after 15 minutes. WebSocket connections from other websites are rejected.
- Use it on a LAN, VPN or a firewall rule limited to your IP. **Do not open port 9443 to everyone.**
- **Terminal:** it runs as the account you log in with, never as root, so it can do only what that
  account can do over SSH. A stolen password gives a shell, so keep port 9443 on a VPN or limited to your IP.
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
| "Wrong username or password" but the password is right | The account must be in `tuxdeck-users`: `id <user>`, then `sudo usermod -aG tuxdeck-users <user>`. Root and `nologin` accounts never work |
| "Login service is not available." | `systemctl status tuxdeck-session.socket` |
| Logged out unexpectedly | Idle logout (15 minutes by default); see `TUXDECK_IDLE_MINUTES` in [SECURITY.md](SECURITY.md#settings) |
| Page does not load | `systemctl status tuxdeck`; check that the firewall or cloud security group allows your address on port 9443 |
| Security page says logs cannot be read | `sudo usermod -aG systemd-journal <user>`, then log in again |
| 7 or 30 days shows little | The journal is shorter than that: `journalctl --disk-usage` |
| Countries missing | `/opt/tuxdeck/venv/bin/pip show geoip2fast` (the installer prints a note if it could not be built); IPv6 and private addresses have no country |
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
| `tests/` | Tests: `python3 -m unittest discover tests` (the web server tests need `pip install fastapi httpx` and are skipped without them) |
| `app/bridge.py` | Collects system information |
| `app/terminal.py` | Runs the shell for the web terminal |
| `app/logsearch.py` | Journal search for the Logs page |
| `app/integrity.py` | File integrity watch (`tuxdeck-integrity` command, hourly timer) |
| `app/totp.py` | Two-factor codes and their storage (`tuxdeck-2fa` is the recovery command) |
| `app/alerts.py` | Telegram and email alerts (`tuxdeck-alerts` command) |
| `app/geo.py` | Offline country lookup |
| `app/inventory.py` | Finds installed tools and services (the list of known tools is `CATALOG`) |
| `static/` | Web page (`calm.js` the motion switch, `rack.js` draws the rack scene, `rack-art.js` paints the unit faces, `viz.js` the charts and towers, `globe.js` the attacker globe, `terminal.js` the terminal) |
| `static/geo.js` | Generated map data for the globe (`tools/make_map_data.py`) |
| `static/vendor/` | xterm.js terminal library (MIT) |
| `static/icons/`, `static/icons.js` | Brand logos and the lists that match tools, services and packages to them (rebuild with `packaging/build-icons.sh`; see `static/icons/NOTICE.txt`) |
| `install.sh`, `uninstall.sh` | Script-based setup and removal |
| `packaging/install-deps.sh` | Builds the private Python environment (used by both install methods) |
| `requirements.txt`, `requirements-geo.txt` | Python libraries; the second one (country lookup) is optional |
| `SECURITY.md` | Threat model, controls, settings, hardening checklist, known limits |
| `CHANGELOG.md` | What changed in each version |
| `systemd/` | systemd units (services, sockets and timers) |
| `bin/` | The `tuxdeck-2fa`, `tuxdeck-alerts`, `tuxdeck-https`, `tuxdeck-integrity` and `tuxdeck-metrics` commands |
| `docs/` | Screenshots used in this README |
| `tools/` | Maintainer script that regenerates the globe map data |
| `.github/workflows/` | The APT repository publishing workflow (parked) |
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
sudo adduser deck                                       # login user for the dashboard
sudo usermod -aG tuxdeck-users,systemd-journal deck     # allowed to log in; can read system logs
```

Update later with `sudo apt update && sudo apt upgrade`.

## Roadmap

- Publish the APT repository
- A "required two-factor" switch for every account
- Live numbers for other servers without pasting tokens
- Offline IPv6 country lookup

## License

[MIT](LICENSE)

The brand logos in `static/icons/` come from [Simple Icons](https://simpleicons.org) (CC0) and
[dashboard-icons](https://github.com/homarr-labs/dashboard-icons) (Apache 2.0). Each logo is a trademark of its owner;
TuxDeck is not affiliated with or endorsed by them and shows a logo only to help you recognise software on your own server.
