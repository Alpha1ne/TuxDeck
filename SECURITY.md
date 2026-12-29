# Security

TuxDeck is a web page that can show a server's state and, through the terminal, run commands on it.
Treat it like SSH: anyone who can log in has a shell as that user. This page explains how it protects
the server, what it cannot protect against, and what you should do when you run it.

## Status

TuxDeck has been checked with automated tests, a full test on the installed package, and an independent
code review (AI-assisted) whose findings were fixed or are listed under [Known limitations](#known-limitations).
**It has not had a professional security audit.** Do not put it on the open internet.

## Reporting a vulnerability

Please do not open a public issue with details. Use **Security > Report a vulnerability** on the
GitHub repository (a private advisory). If that is not available, open an issue that says only that you
have a security report, and ask for a private way to send it. Include the version (shown in the page footer),
what you did and what happened.

## What it protects, and what it does not

| It is built to resist | It cannot protect against |
|---|---|
| Password guessing through the web page (delays, limits, lockouts) | Someone who has a valid password: they get a shell as that user, exactly as with SSH |
| Finding out which usernames exist from the login page | A compromised server or a root account |
| A bug in the web app giving the attacker root | Someone who can read your network traffic and whom you let ignore the certificate warning (see [HTTPS](#https-and-the-certificate)) |
| Other websites using your open browser session | Denial of service from many machines (caps help, but this is not a hardened public service) |
| Users changing TuxDeck's own program files | Mistakes you make in the terminal |

## How the parts are separated

| Part | Runs as | What it can do |
|---|---|---|
| Web app (`app/server.py`) | The `tuxdeck` system user, with almost no rights (list below) | Serve pages; talk to the login socket. It never sees the system password file |
| Login helper (`app/session.py`) | `root`, started per connection by systemd | Check the password with PAM, drop to that user, then start the dashboard reader or the terminal. Standard library only, about 160 lines |
| Dashboard reader (`app/bridge.py`, with `app/inventory.py`) and terminal (`app/terminal.py`) | The user who logged in | Only what that user could do over SSH |
| History service (`app/history.py`) | The `tuxdeck-history` user in a sandboxed service | Take a reading every 30 seconds into a SQLite file that members of `tuxdeck-users` can read, not write |
| Firewall helper (`app/admin.py`) | `root`, started per connection by systemd on `/run/tuxdeck-admin.sock` (mode 0600, owner `tuxdeck`) | Block or unblock one public address with `ufw` or its own `nftables` table. Nothing else |
| Alerts (`app/alerts.py`) | The `tuxdeck-alerts` user in a sandboxed service | Read the journal and open ports, send Telegram or email |

The web app and the login helper only talk over `/run/tuxdeck.sock` (mode 0660, group `tuxdeck`).
If someone finds a flaw in the web app, they can use that socket to try passwords, at about two seconds
each, against accounts in `tuxdeck-users`. They cannot get root from it.

**Why the login helper has no sandbox:** the terminal's shell runs under that service as the logged-in user.
Sandbox options are inherited by the shell, and would break things such as `sudo`. The helper is kept
small, and the web app, which is the exposed part, is the one that is sandboxed.

## Login

- **Allowed accounts:** only members of the group `tuxdeck-users` can log in (a PAM rule, so it fails closed:
  if the group does not exist, nobody can log in). Add someone with `sudo usermod -aG tuxdeck-users <name>`.
- **Refused accounts:** root, and accounts without a login shell (`nologin`, `false`), are never accepted.
- **Uniform failures:** a wrong password, an unknown user, a user outside the group and a refused account all
  give the same message after about the same delay (around two seconds), so the page does not reveal which
  usernames exist.
- **Limits:** 5 failures from one address in 5 minutes block that address (IPv6 is counted per /64).
  20 failures against one username from any addresses block that username on the dashboard for 5 minutes;
  SSH is not affected. A successful login does not clear earlier failures. Counters reset when the service restarts.
- **Caps:** 20 open connections per address, 12 password checks at once, 48 sessions in total, 6 per user.
- **Passwords:** sent over HTTPS to the helper, checked by PAM and discarded. They are never stored or logged.
  The terminal asks for the password again each time you open it.
- **Audit:** every accepted or refused login is logged with the address (`sudo journalctl -u tuxdeck -u 'tuxdeck-session@*'`).
  The helper also sets the Linux audit login UID when the kernel allows it, so `auditd` records can name the user.

## Two-factor login (optional)

- **Off by default, recommended.** Each account turns it on for itself from the Security page. It uses standard
  time-based codes (TOTP, RFC 6238: 6 digits, 30 seconds, one step of clock drift allowed), so any authenticator app works.
- **Where the secret lives:** `/etc/tuxdeck/2fa/<uid>.json`, readable only by root and handled only by the root login helper.
  The web service never sees it after setup. Backup codes are stored as SHA-256 hashes and each works once.
- **Replay:** a code that was accepted cannot be used again.
- **Lockout:** 5 wrong codes lock that account's second step for 15 minutes, and even a correct code is refused meanwhile.
  Wrong codes also count toward the address limits above. Someone who knows the password can therefore lock the real user out for 15 minutes.
- **Fails closed:** if the account's file is damaged, login is refused with a message naming the recovery command.
- **Recovery:** `sudo tuxdeck-2fa reset <user>` (needs root on the server).
- **Terminal:** opening the terminal asks for the code too.
- **What it reveals:** the code step appears only after the password was right, so it tells someone with a guessed password that the password is correct.
- **What it does not cover:** SSH, `sudo`, or anything else on the server. It protects only the dashboard and its terminal.
- **Clock:** codes depend on the server's clock being right. Keep time sync on (`timedatectl`).

## Log search

- Runs as the logged-in account (inside the bridge), so it can read only what that account may read from the journal. Without the `systemd-journal` group it says so.
- The words are matched in Python; the only things passed to `journalctl` are a level number, a time range from a fixed list, and a unit name checked against `[A-Za-z0-9:_.@-]`. No shell is used.
- Log lines can be written by local users (`logger`), so TuxDeck shows them as plain text, never as HTML. Downloaded CSV cells that start with `= + - @` get a leading quote so spreadsheets do not run them as formulas.
- One search at a time, at most 20000 entries read and 300 shown, 15 second limit.

## File integrity watch

- A root systemd unit (`tuxdeck-integrity@scan.service`, hourly timer) reads a fixed list of files plus your own (`/etc/tuxdeck/integrity.paths`) and compares SHA-256, permissions, owner and link target with a saved baseline.
  It has no network, can write only its own folder, and keeps the one capability needed to read any file.
- `/var/lib/tuxdeck-integrity/baseline.json` is root-only. `report.json` is readable by every local user: it lists paths and the kind of change, never contents or hashes.
- **Accept changes** (administrators only: sudo group and allowed to log in) makes the current files the new baseline. If an attacker is logged in as an administrator they can accept their own change, so check before accepting.
- It detects changes, it does not prevent them. A change made and undone between two scans is missed, and an attacker with root can edit the baseline too. If the server was already tampered with when the first baseline was saved, the baseline is tampered too.
- Program files (sudo, su, ssh and so on) change in normal updates. A change on a program is marked "probably a software update" only when the package database changed after the baseline; config files are never excused.

## Alert rules from the dashboard

- Only administrators (sudo group and allowed to log in) can read or change them, through the same root helper as firewall blocks.
- The helper can change only the watched services, the disk limit and which alert types are on in `/etc/tuxdeck/alerts.conf`; everything else in that file is kept as it was. Tokens and passwords are never sent to the page.
- Service names are checked (`[A-Za-z0-9:_.@-]`, at most 30) and the disk limit must be 0 to 99. The helper unit can now write to `/etc/tuxdeck`, and nowhere else outside the firewall folders.
- "Send a test message" and "Check now" use the saved settings; they cannot send anything else anywhere.

## Live numbers from other servers

- Needs `sudo tuxdeck-metrics enable` on the other server. Its token only allows reading CPU, memory, disk and traffic numbers.
- The token is kept in this browser (local storage), next to the server list. Anyone who can use this browser profile can read it; remove it with *Live data > Remove token*.
- The check runs from this server, not from your browser. The token is sent **only** after the certificate is trusted by the system or equals the fingerprint you pinned. If the fingerprint differs, nothing is sent, not even a request.
- A wrong token counts against the other server's `/metrics` limit (5 wrong tries block this address for a while), so the page stops sending a refused token until you change it.

## Processes page (0.22)

- The list is read from `/proc` as the logged-in user and shows only the short command name, never arguments (they can hold passwords).
- Ending, pausing or renicing goes to the root helper and only for administrators (sudo/admin/wheel and a TuxDeck user).
- Signals are sent through a kernel process handle (pidfd) after the start time is checked again, so a recycled number cannot be hit even in the tiny gap between check and signal. Priority changes have no such handle; that gap is microseconds and the process was just verified.
- Only five signals are accepted: TERM, KILL, STOP, CONT, HUP. Priority must be a whole number from -20 to 19.
- Before acting, the helper checks that the process number, start time and name still match the live process (no PID reuse), and refuses PID 1 and 2, kernel threads,
  its own ancestry and any process in a protected unit (TuxDeck, ssh, dbus, systemd, networking).

## Installable app and service worker (0.22)

- `/sw.js` caches only plain GET requests for `/` and `/static/...` on this origin, so only public files. WebSockets, `/metrics` and everything else are never touched.
- The content security policy is unchanged (`default-src 'self'`); the worker is a file, not inline code.
- Browsers allow service workers only on trusted HTTPS, so with a self-signed certificate it silently stays off.

## Sessions

- **Idle logout:** the dashboard logs you out after **15 minutes** without use. It warns you in the last minute;
  press any key to stay. The server enforces this, not only the page. Change it with `TUXDECK_IDLE_MINUTES`
  (see [Settings](#settings)); `0` turns it off.
- **Terminal:** closes after 30 minutes without typing. Everything started in it stops when it closes
  (systemd cleans up the whole session).
- **Turn the terminal off:** `sudo touch /etc/tuxdeck/terminal.off` (immediate; delete the file to turn it back on).

## HTTPS and the certificate

TuxDeck creates a self-signed certificate on install, with the host name and IP addresses in it.
Browsers warn about it. That warning is the only thing standing between you and someone in the middle of the
network, so **check the fingerprint once**: the installer prints a SHA-256 fingerprint, and your browser shows
one when you click the certificate warning. If they match, it is your server.
You can print it again with `openssl x509 -in /etc/tuxdeck/cert.pem -noout -fingerprint -sha256`.

A certificate from a real authority (needs a domain name) would remove the warning. It is not built in yet.
Behind a reverse proxy, you can use your own certificate there.

The page sends a strict content policy (scripts only from TuxDeck itself, no framing, no forms), and refuses
WebSocket connections that come from another website.

## Web service restrictions

The web app runs with these systemd restrictions: no new privileges, read-only system, no access to home
folders, private `/tmp` and devices, no kernel or clock changes, no namespaces, only the network and Unix
socket families, no capabilities, and `UMask=0077`. See `tuxdeck.service`.

## Supply chain

- The Python libraries are installed in a private environment owned by root. The `tuxdeck` user can read
  the program but not change it.
- Installation uses prebuilt packages only (`--only-binary`), so no downloaded code runs as root while building.
- The country lookup library is source-only. It is built as the unprivileged `nobody` user and the finished
  package is installed as root. If that fails, TuxDeck still works without countries.
- The versions of FastAPI and uvicorn are not pinned, so they follow the newest release that supports your
  Python. That helps you get fixes, and means you trust those projects and PyPI.
- The terminal library (xterm.js) is included in `static/vendor` with its license.

## Settings

Create `/etc/tuxdeck/tuxdeck.env` (one `NAME=value` per line), then run `sudo systemctl restart tuxdeck`.

| Setting | Default | Purpose |
|---|---|---|
| `TUXDECK_HOST` | `0.0.0.0` | Address to listen on. Use `127.0.0.1` to allow only the server itself, for example with an SSH tunnel |
| `TUXDECK_PORT` | `9443` | Port (ports below 1024 are not possible because the service has no capabilities) |
| `TUXDECK_IDLE_MINUTES` | `15` | Idle logout for the dashboard. `0` turns it off |

## Checklist for running it

1. **Limit port 9443** to your own address: in the AWS security group use **My IP**; elsewhere use a firewall
   rule or a VPN such as Tailscale. Never `0.0.0.0/0`.
2. **Check what else listens.** Run `sudo ss -tulpn` and look at every port that listens on `0.0.0.0` or `[::]`.
   For example, `sudo ss -tulpn | grep :8080` shows which program uses port 8080. If you do not need it from the
   network, stop the program or bind it to `127.0.0.1`, then also remove its rule from the AWS security group
   (**EC2 > Security Groups > Inbound rules**) or run `sudo ufw deny 8080/tcp`.
3. Add only the people who need it to `tuxdeck-users`, and give them strong, unique passwords.
4. Keep SSH on keys only, and keep the server updated. The Security page lists pending updates.
5. If you do not need the terminal, turn it off (see above).
6. Check the certificate fingerprint the first time.

## Upgrading from 0.9.x

Versions before 0.10.0 let any normal account log in. Now only members of `tuxdeck-users` can.
After you upgrade, add your existing login users, or nobody can log in:

```bash
sudo usermod -aG tuxdeck-users <username>
```

The installer offers to do this for the user you name.

## Tools and services scan

`app/inventory.py` runs inside the dashboard reader, as the logged-in user, and is read-only.

- It starts a detected tool's program only with fixed arguments (such as `--version`), a 5 second limit, no input,
  and a minimal environment (no tokens or passwords from the login). Only absolute `PATH` entries are searched,
  so a relative or empty entry cannot make it run a program from the current folder.
- A tool found in a folder the user can write to (such as `~/.local/bin`) is run as that same user, so it gains
  nothing. Programs are never run as root.
- Docker output is only read, never changed. TuxDeck never adds users to the `docker` group.
- Port attribution is a guess from usual port numbers. Do not use it to prove which program owns a port.
- Text from package history, container names and files is stripped of control characters and shown as plain text.

## Blocking addresses

The web app asks the helper, and adds the logged-in user and the browser's address itself. The helper only
accepts the `tuxdeck` user or root, requires that user to be in `tuxdeck-users` plus `sudo`, `admin` or `wheel`,
and refuses private, local, multicast and reserved addresses, the server's own addresses, the address of the
browser asking and anything in `/etc/tuxdeck/never-ban.conf`. It keeps at most 200 blocks.

**Worst case:** if someone takes over the web app, they can ask for up to 200 blocks of public addresses (for
example a DNS server) as long as a qualifying account is logged in. They cannot open ports, run commands or get
root from the helper. Remove a block from the Security page, or delete the `inet tuxdeck` nftables table or the
`ufw` rules commented `tuxdeck-ban`. The `ufw` path has only been tested with a simulated `ufw`, so try it on
a harmless address first.

## Controlling services

The same helper also runs `systemctl start|stop|restart` for one `.service` name, for the same kind of account
(in `tuxdeck-users` plus `sudo`, `admin` or `wheel`). Names are checked against a strict pattern, and TuxDeck,
ssh, networking, dbus, systemd, login and cloud-init services are refused. **Worst case:** a taken-over web app
could stop other services (for example a database or web server) while such an account is logged in. It cannot run
other commands or change unit files. Each change is written to the journal.

## Servers page and trusted HTTPS

- The Servers page asks the dashboard reader (running as **you**) to open a TLS connection to each saved address and read
  the first page. That is no more than you could do from the terminal, but it means a logged-in user can make this
  server connect to any address and port, up to 20 per check. Limit who may log in.
- The server list lives in the browser's local storage on the machine you use, not on the server.
- `tuxdeck-https` stores the DuckDNS token in `/etc/tuxdeck/duckdns.conf` (root, mode 0600). Anyone with root, or a backup
  of that file, can change your DuckDNS records. certbot's certificate and key are kept in `/etc/letsencrypt` and
  copied to `/etc/tuxdeck`. This script has not been run against the live Let's Encrypt and DuckDNS services by me.

## Files, Disk and metrics

- The Files and Disk pages run inside your own login session, so they can do exactly what your account can do on the
  server, and no more. A person logged in as you can read, upload, rename and delete anything you could. Uploads never replace
  an existing file unless the page asks to, and downloads and uploads are capped. Treat a dashboard login like an SSH login.
- `/metrics` is off without `/etc/tuxdeck/metrics.token` (root:tuxdeck, mode 0640, at least 24 characters). Anyone who has the
  token can read CPU, memory, disk and network numbers and the hostname, nothing else. Wrong tokens are counted per address
  and refused after 5 in 5 minutes.
- Watched-service alerts use `systemctl show`, which needs no privileges; they only read state.

## Checks done for 0.22.1

- Static scan (bandit) and a dependency audit (pip-audit): nothing serious.
- The admin helper was fuzzed with 60,000 hostile requests (odd types, option-like text, newlines, huge strings): no command injection,
  no crash other than clean refusals. Name checks now reject a trailing newline.
- File downloads refuse named pipes without waiting on them. Log search refuses non-text fields.
- Static file paths (`..`, encoded, backslash) were tried against the web server: all 404.
- **Not done:** an independent audit, a penetration test of a live install, and a run of the root helpers under the real systemd sandbox on several distros.
  Treat TuxDeck as beta software and keep it behind a firewall or VPN with two-factor on.

## Checks done for 0.22.3

A second pass on top of the 0.22.1 checks, after the helper, last-login, package-verification and installer changes:

- Static scan (bandit) and dependency audit (pip-audit) again: nothing new (the one medium note is the fixed `https://api.telegram.org` address).
- The new parsers (login history, package checksums) were fuzzed with about 35,000 random inputs. One odd case (a path containing a NUL byte) could raise an error; such rows are now kept and never verified.
- The installer's questions were tested with stand-in commands: administrator and Docker rights are only granted on an explicit yes (or `TUXDECK_ADMIN=yes` / `TUXDECK_DOCKER=yes`), the default is no, and an already-admin account is not asked again.
- Still not done: an independent audit, a penetration test of a live install, and a run of the root helpers on several distributions.

## File integrity and software updates (0.22.2)

- When a watched file changes and dpkg owns it, TuxDeck compares its MD5 with the checksum in the package's own `md5sums` file. A match means the file is exactly what the distribution shipped, so it is accepted and counted ("verified"). A mismatch stays reported.
- This trusts the package database already on the server: an attacker who can rewrite both a binary and `/var/lib/dpkg/info/*.md5sums` as root can hide a change, but that attacker already controls the machine and the baseline file.
- Only content changes are verified. A change of permissions or owner is always reported. Systems without dpkg keep the old behaviour (flagged, marked "probably a software update").

## Known limitations

- ATT&CK tags are heuristics from SSH log lines. They point at things to look at; they are not proof.
- History is kept for 31 days. Anyone in `tuxdeck-users` can read it, including other users' load patterns.
- A dashboard user in the `systemd-journal` or `adm` group can read the whole system journal, including
  other users' messages. Only add people you trust to those groups.
- File integrity checks once an hour and only the listed files; it is an alarm for changes, not tamper-proof against root.
- Live numbers for other servers use a token stored in this browser.
- Two-factor is per account and optional; it cannot yet be required for everyone.
- Someone who knows a username can lock that name out of the dashboard for 5 minutes by failing 20 logins.
  SSH is not affected.
- Counters and sessions live in memory and reset when the web service restarts.
- Behind a reverse proxy every visitor appears to come from the proxy's address, because forwarded-address
  headers are not trusted. Limit access at the proxy as well.
- The certificate is self-signed unless you run `sudo tuxdeck-https setup` (DuckDNS) or put TuxDeck behind your own proxy.
- The terminal is not recorded. Without `auditd`, commands are not audited.
- The country lookup data is from June 2024 and covers IPv4 only.
- Telegram or email alerts cannot reach you if the server is down or offline.
- Detected tools and "software added by people" depend on the package history. Tools installed by hand or built from source show up only if their program is in `PATH`.
- The login helper has not been checked by a professional.
