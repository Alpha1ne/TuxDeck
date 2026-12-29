# Changelog

## 0.22.3
- The installer now asks whether the dashboard user should be an administrator (sudo/wheel group), so the change buttons work right after installing, and separately whether it may see Docker.
  Both default to No; `TUXDECK_ADMIN=yes` and `TUXDECK_DOCKER=yes` answer without a prompt
- README: new dark and light screenshots (sample data); another security pass (static scan, dependency audit, fuzzing of the new parsers); package verification now keeps odd rows instead of risking a crash

## 0.22.2
- Fixed: the firewall, alerts and process-management helper did not start on servers where ufw is installed but has never been switched on
  (`/var/lib/ufw` does not exist, so systemd refused to set up the helper's sandbox). The Firewall, Alerts and Processes "Manage" features showed
  "The firewall helper did not answer". The ufw folders are now optional in the helper's unit file, and a test guards it
- Fixed: the Users page showed "never" for every last login on Ubuntu 26.04, which no longer has `lastlog`. It now falls back to `lastlog2` and to the login history (`last`)
- Changed: the file integrity watch no longer raises "important files changed" after a normal software update. A changed file that exactly matches the checksum its dpkg package records is accepted automatically and counted; a file that differs from its package (edited by hand or tampered with) is still reported. Permission and owner changes are never waved through
- Changed: the "N to check" chip at the top right and each item under "Needs attention" are now clickable and open the page where the problem is (Security for file changes and SSH, Services for failed services, Processes or Disk for high usage)

## 0.22.1
- Security hardening from a fuzzing pass: unit, user, host and token checks no longer accept a trailing newline; downloading a named pipe is refused
  instead of hanging; log search refuses non-text fields
- Repository tidy-up: commands moved to `bin/`, systemd units to `systemd/`, an unused screenshot removed. The installed files and the `.deb` contents are unchanged

## 0.22.0
- New **Processes** page: every process with CPU, memory, priority, threads and age, sortable and filterable (name, number, user, kernel threads), refreshed every 3 seconds.
  Only the short program name is shown, never arguments, because those can contain passwords
- Administrators can **end** (TERM, KILL), **pause/resume** (STOP, CONT) or change the **priority** (nice -20 to 19) of a process. The helper re-checks the process
  number, start time and name first, so a reused number is never hit, and refuses TuxDeck itself, SSH, networking, systemd, dbus, init and kernel threads
- **Light theme**: the *Theme* button cycles Auto (follows your device), Light and Dark and remembers the choice. The server rack, terminal and log consoles stay dark
- **Install as an app**: web manifest, icons and a small service worker. Browsers offer *Install* on a trusted HTTPS address (for example the DuckDNS one from `tuxdeck-https`).
  Offline, only the page shell opens; no live data is ever cached
- The 3D server rack and resource towers now have a light look on the light theme (pale floor, soft shadows)
- Fixed: the "Security, last 24 hours" tiles on Overview were squashed because two styles shared the class name `mini`; the CPU bars now use `cellbar`

## 0.21.0
- **Log search** on the Logs page: words (all must appear, `-word` leaves lines out), level, service and time range (1 hour to 30 days),
  matches highlighted, Download CSV. It searches as the logged-in user, so it shows only what that account may read. The live list stays below
- **File integrity watch**: hashes passwd, shadow, sudoers, SSH config and keys, cron, PAM, systemd units and a few key programs, and shows what
  changed since the saved baseline on the Security page. A root timer scans hourly; **Scan now** and **Accept changes** are on the page (administrators only).
  Add your own paths in `/etc/tuxdeck/integrity.paths`. Alerts can message you about changes. CLI: `sudo tuxdeck-integrity scan|accept|status|list`
- **Alerts page**: see and edit the watched services, the disk limit and which alert types are on, send a test message, or run a check now. Tokens and passwords are never shown or sent to the page
- **Live numbers on the Servers page**: CPU, memory, disk and load of your other TuxDeck servers. Press *Live data* on a row and paste that server's metrics token.
  The token is sent only over a trusted certificate or one you pinned by its fingerprint
- The admin helper can now write `/etc/tuxdeck` (alert rules only) and start the integrity scan; re-run the installer to pick up the new unit files
- The sidebar is tighter on short screens so Log out stays in view

## 0.20.0
- New **two-factor login** (optional, recommended). Turn it on from the Security page: confirm your password, scan a QR code
  with an authenticator app (or type the key), confirm one code, and save 8 one-time backup codes. After that the dashboard
  and the terminal ask for a code as well as the password. A banner recommends it until you turn it on or press "Not now" (asked again after 14 days)
- Wrong codes are counted like wrong passwords, and 5 wrong codes lock that account's second step for 15 minutes
- `sudo tuxdeck-2fa reset USER` turns two-factor off for an account if the phone and backup codes are lost; `sudo tuxdeck-2fa status` lists accounts
- The secret is kept in a root-only file (`/etc/tuxdeck/2fa`); a damaged file blocks login instead of switching two-factor off
- The QR code is drawn in the browser by TuxDeck itself; nothing is loaded from another site

## 0.19.0
- New **Files** page: browse, download (50 MB), upload (25 MB), new folder, rename, delete (files and empty folders), all as
  the logged-in user through the existing session
- New **Disk** page: folder sizes by real disk use, biggest first, click to drill down; stays on one disk and reports a partial result after 10 seconds
- Alerts: `tuxdeck-alerts watch add NAME` tells you when a service stops (and when it is back), and `watch disk 90` warns
  when the disk is nearly full; `setup` keeps these choices
- Prometheus: `/metrics` (off until `sudo tuxdeck-metrics enable`), bearer token, rate limited
- The bridge now writes each line under a lock, so large downloads cannot garble the live readings

## 0.18.0
- New **Firewall** page: ufw rules in order, with TuxDeck blocks marked (read only, through the root helper)
- New **Servers** page: add other TuxDeck servers (saved in your browser) and see online or offline, reply time,
  trusted or self-signed certificate and its fingerprint; each check is made from this server and sends no password
- `tuxdeck-https`: trusted HTTPS certificate from Let's Encrypt using a free DuckDNS name and the DNS challenge, so a
  LAN-only server works. The token is typed hidden and kept root-only
- The browser may now send a longer message for the server list (still capped); other messages keep the 200 character limit

## 0.17.0
- Services: **Start, Stop and Restart** buttons with a confirm dialog, for accounts in the sudo or admin group.
  They run through the existing root helper, which refuses TuxDeck itself, ssh, networking, dbus, systemd and login services
- New **Docker** page (read only): containers with state and ports, and images; says clearly when Docker is missing or
  the account is not in the docker group
- New **Schedule** page: systemd timers and cron jobs (your crontab, /etc/crontab and /etc/cron.d)
- New **Users** page: root and normal accounts, who has admin rights, who can log in, groups and last login

## 0.16.0
- New **History** page with 1 hour, 6 hours, 24 hours, 7 days and 30 days charts of CPU, memory, disk, load and
  network, read from a new background service (`tuxdeck-history`, a reading every 30 seconds, 31 days kept)
- Security: MITRE ATT&CK tags (T1110.001, T1110.003, T1078) on each source address, a "techniques seen" panel with
  advice, and the tags in the CSV and JSON exports
- Security: one-click **Block** with a confirm dialog, a Blocked addresses list with Unblock, through a new
  narrow root helper (`tuxdeck-admin`) using ufw or a private nftables table. Never blocks private, own or
  listed addresses (`/etc/tuxdeck/never-ban.conf`); at most 200 blocks; restored at boot
- Security: printable one-file **HTML report**
- New **Updates** page: waiting apt updates (security first), restart needed, package list age, automatic
  updates on or off and recent package changes
- Installers and the `.deb` set up and remove the new users, units and data folders

## 0.15.0
- Redesigned 3D server rack: graphite cabinet with mounting rails, glass door, roof fans and name plate
- Every unit shows real hardware: per-core CPU load meters with spinning fans, memory modules lit by
  usage, drive bays with a capacity bar, a 64-lamp service matrix, RJ45/SFP ports with traffic lights
  and a colour-coded log console
- Stack light on top shows the worst status; floor reflection, vented tile, rising warm air and cables
- Hover pulls a unit out and shows a detail line; new Expand / Collapse button (Esc closes)
- Softer, rounder look across every page: larger card corners, glowing round badges on the number cards,
  rounded row-style tables, round tool avatars and rounded chart bars
- Real brand logos on the Tools page (62 tools, from Docker and Jenkins to Python and Terraform), in the tool
  detail, on matching rows of the Services page and in the "Software added by people" table. Other rows get
  a neutral placeholder so lists stay lined up. The logos are bundled, so nothing loads from another site
- Faster drawing: unit pictures are cached, live parts redraw at a capped frame rate, and Motion off
  still cuts the CPU use by more than half

## 0.14.0
- Compact layout by default (smaller text, tighter rows and padding) plus a Compact / Comfortable switch that is remembered
- Slim stat strips replace the large circles on Services, Ports, Tools and Security
- Overview re-laid out so the gauges, rack, side panels and charts fit one laptop screen
- Fixed header with the page title, one scrolling area and sticky table headers
- Charts have axes, units and a hover read-out; network charts no longer exaggerate tiny traffic
- Fixed "[object Object]" in the Tools detail "Installed as" line
- Fixed Security and Tools disagreeing about the firewall: ufw switched off is now reported as off,
  and an unreadable ufw state asks you to run `sudo ufw status`

## 0.13.0
- New login page: glass card over a floor grid, show/hide password, Caps Lock warning, busy state
- Services: health ribbon and a status light on every row
- Logs: dark glass screen with colour-coded severity bars

## 0.12.0
- 3D rack: glow that follows status, light sweep, rising warm air, hover tooltips, click to open a page
- Towers: floor light and reflections; cards tilt towards the pointer
- Faster: no more full-page repaint from the live dot, drawing stops off screen, pixel ratio capped
- Motion switch in the header, accessibility fixes (current page, keyboard focus kept)

## 0.11.0
- Tools page: finds about 75 known tools with status, version, services, ports and Docker containers
- "Software added by people" table from the apt history and snaps

## 0.10.0
- Only members of `tuxdeck-users` can log in; uniform login errors; tighter limits and service sandboxing
- Idle auto-logout, `SECURITY.md`, safer installer (prebuilt packages only)

## 0.9.0
- Server hygiene checks, 7 and 30 day history with CSV and JSON export, attacker globe
- Telegram and email alerts

## 0.8.0
- Web terminal as your own Linux user

## 0.7.x
- Redesigned dashboard: gauges, towers, system details, processes, open circular style on every page

## 0.6.0
- Security panel (failed and successful SSH logins, MITRE ATT&CK T1110 and T1078), license, screenshots, tests

## 0.5.x
- Detailed 3D rack, installer creates the login user, new logo

## 0.4.0
- 3D control-room design

## 0.3.0
- Ports page with a port check

## 0.2.0
- PAM login, as Cockpit does

## 0.1.0
- First version: login, live CPU, memory and disk, services and warnings
