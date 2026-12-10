# TuxDeck

A lightweight, Cockpit-style web dashboard for Linux servers. Log in with your normal Linux
account and watch the server's health from a browser.

> **Status:** early version (0.1.0), read-only. Login and live metrics are tested; the
> installers' systemd service start and the services list still need testing on a full server.

## Features

- Log in with a Linux username and password (checked by SSH on the server itself)
- Live CPU, RAM and disk usage, plus uptime
- systemd service list with a filter; failed services are listed first
- Recent warnings and errors from the journal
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
sudo apt install ./tuxdeck_0.1.0_all.deb
```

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

## How it works

```
Browser
  |  HTTPS + WebSocket
Web app (FastAPI, runs as the unprivileged "tuxdeck" user)
  |  SSH to 127.0.0.1 with your username and password
bridge.py (runs as you)
  |
/proc, systemctl, journalctl
```

## Security

- Passwords are not stored or logged.
- Five failed logins from one address block it for 5 minutes (reset when the service restarts).
- WebSocket connections from other websites are rejected.
- The app only reads system information.
- Use it on a LAN or VPN. **Do not expose port 9443 to the internet.**
- The journal view shows only what your account may read. Members of `adm` or
  `systemd-journal` see more.

## Troubleshooting

**Login fails because SSH password authentication is disabled.** Allow it for local
connections only by adding this to the end of `/etc/ssh/sshd_config`:

```
Match Address 127.0.0.1
    PasswordAuthentication yes
```

Then run `sudo sshd -t` and, if it prints nothing, restart SSH.

**"Cannot reach SSH on this server."** TuxDeck expects SSH on port 22. If yours differs,
change `SSH_PORT` in `/opt/tuxdeck/app/server.py` and restart TuxDeck.

## Uninstall

| Installed with | Command |
|---|---|
| Install script | `sudo bash uninstall.sh` (from the cloned folder) |
| Debian package | `sudo apt purge tuxdeck` |

## Project layout

| Path | Purpose |
|---|---|
| `app/server.py` | Web server and login |
| `app/bridge.py` | Collects system information |
| `static/` | Web page |
| `install.sh`, `uninstall.sh` | Script-based setup and removal |
| `tuxdeck.service` | systemd unit |
| `packaging/build-deb.sh` | Builds the `.deb` package |

## Roadmap

- Security panel: failed SSH logins, open ports, logged-in users
- Start, stop and restart for approved services
- APT repository
