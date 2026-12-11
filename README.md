# TuxDeck

<p align="center">
  <img src="static/logo-full.svg" alt="TuxDeck logo" width="420">
</p>

A lightweight, Cockpit-style web dashboard for Linux servers. Log in with your normal Linux
account and watch the server's health from a browser.

> **Status:** early version (0.7.0), read-only. The PAM login has not had a security review.

## Screenshots

Shown with sample data.

![Overview with the 3D server rack](docs/overview.png)

![Security panel with SSH login activity](docs/security.png)

## Features

- **Security panel:** failed SSH attempts by source address, successful logins and who is logged
  in now, with brute-force flags mapped to MITRE ATT&CK
- Dark control-room interface with a rotatable 3D server rack and 3D resource towers, driven by
  live data
- Live cards and graphs for CPU (per core), memory, disk, network traffic and load average
- System details, busiest processes (command names only), service health and a "needs attention" list
- Log in with a Linux username and password (checked by PAM, as Cockpit does)
- systemd service list with search, status filters and descriptions; failed services are listed first
- Listening TCP and UDP ports as a port map and table, with a check for whether a port number is free
- Recent warnings and errors from the journal, with search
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
sudo apt install ./tuxdeck_0.7.0_all.deb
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

| Indicator | Rule (last 24 hours) | MITRE ATT&CK |
|---|---|---|
| Brute force | 5 or more failed attempts from one address | [T1110](https://attack.mitre.org/techniques/T1110/) |
| Login after failures | A successful login from that address after the 5th failure | [T1078](https://attack.mitre.org/techniques/T1078/) |

- Reads only `sshd` messages logged as root, so ordinary users cannot plant fake entries.
- A username containing a fake address does not change the reported source.
- Needs the `systemd-journal`, `adm` or `wheel` group.
- Indicators are prompts to investigate, not proof of an attack. Very busy servers are limited
  to the newest 20,000 messages.

## Security

- Passwords are not stored or logged.
- Only the `tuxdeck` group can connect to the login socket.
- The root helper uses the Python standard library only.
- Root and `nologin` accounts are refused.
- Five failed logins from one address block it for 5 minutes (reset when the service restarts).
- WebSocket connections from other websites are rejected.
- Use it on a LAN, VPN or firewall rule limited to your IP. **Do not open port 9443 to everyone.**
- The journal view shows only what your account may read. Members of `adm` or
  `systemd-journal` see more.

## Troubleshooting

| Problem | Check |
|---|---|
| "Login service is not available." | `systemctl status tuxdeck-session.socket` |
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
| `static/` | Web page (`rack.js` draws the rack, `viz.js` the charts and towers) |
| `install.sh`, `uninstall.sh` | Script-based setup and removal |
| `tuxdeck*.service`, `tuxdeck-session.socket` | systemd units |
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

## License

[MIT](LICENSE)
