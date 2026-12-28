#!/usr/bin/env python3
"""Bridge: prints server health as one JSON line every 2 seconds."""
import glob
import grp
import json
import os
import re
import select
import shutil
import socket
import subprocess
import sys
import threading
import time


def cpu_times():
    """Return (idle, total) CPU time since boot: all CPUs together, then each core."""
    readings = []
    with open("/proc/stat") as f:
        for line in f:
            if not line.startswith("cpu"):
                break
            values = [int(v) for v in line.split()[1:9]]
            readings.append((values[3] + values[4], sum(values)))
    return readings


def memory():
    """Return /proc/meminfo values in bytes."""
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            key, value = line.split(":")
            info[key] = int(value.split()[0]) * 1024
    return info


def network_bytes():
    """Total (received, sent) bytes on real interfaces."""
    received = sent = 0
    with open("/proc/net/dev") as f:
        for line in f.readlines()[2:]:
            name, values = line.split(":", 1)
            if name.strip().startswith(("lo", "veth", "docker", "br-", "virbr")):
                continue
            values = values.split()
            received += int(values[0])
            sent += int(values[8])
    return received, sent


def system_info():
    """Facts about the machine that rarely change."""
    os_name, model = "Linux", ""
    try:
        with open("/etc/os-release") as f:
            for line in f:
                if line.startswith("PRETTY_NAME="):
                    os_name = line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    with open("/proc/cpuinfo") as f:
        for line in f:
            if line.startswith("model name"):
                model = line.split(":", 1)[1].strip()
                break
    uname = os.uname()
    address = ""
    parts = " ".join(run(["ip", "-4", "-o", "route", "get", "1.1.1.1"])).split()
    if "src" in parts:  # only asks the routing table; nothing is sent
        address = parts[parts.index("src") + 1]
    return {"os": os_name, "kernel": uname.release, "arch": uname.machine,
            "cpu_model": model, "address": address}


def processes():
    """The busiest processes. Command names only, as arguments can contain secrets."""
    rows = []
    for line in run(["ps", "-eo", "pid=,user:20=,%cpu=,%mem=,comm=", "--sort=-%cpu,-%mem"]):
        parts = line.split(None, 4)
        if len(parts) == 5 and int(parts[0]) not in (os.getpid(),) and parts[4] != "ps":
            rows.append({"pid": int(parts[0]), "user": parts[1], "cpu": float(parts[2]),
                         "mem": float(parts[3]), "name": parts[4]})
        if len(rows) == 8:
            break
    return rows


def percent(used, total):
    return round(100 * used / total, 1) if total else 0.0


def run(command, timeout=10):
    """Run a fixed read-only command and return its output lines."""
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return result.stdout.splitlines()


def services():
    rows = []
    for line in run(["systemctl", "list-units", "--type=service", "--all",
                     "--plain", "--no-legend", "--no-pager"]):
        parts = line.split(None, 4)
        if len(parts) >= 4:
            rows.append({"name": parts[0], "active": parts[2], "state": parts[3],
                         "description": parts[4] if len(parts) > 4 else ""})
    rows.sort(key=lambda r: (r["active"] != "failed", r["active"] != "active", r["name"]))
    return rows


def logs():
    return run(["journalctl", "-p", "warning", "-n", "50", "--no-pager", "-o", "short"])


INTEGRITY_REPORT = os.environ.get("TUXDECK_INTEGRITY_REPORT", "/var/lib/tuxdeck-integrity/report.json")


def integrity_report():
    """The last file integrity report (written by the root scan), trimmed for the page. None until the first scan."""
    try:
        with open(INTEGRITY_REPORT) as handle:
            report = json.load(handle)
        changes = [{"path": str(c["path"])[:200], "state": str(c.get("state", "changed"))[:10], "kind": str(c.get("kind", "config"))[:10],
                    "what": [str(w)[:20] for w in c.get("what", [])][:4], "update": bool(c.get("update"))}
                   for c in report.get("changes", [])[:200] if isinstance(c, dict) and "path" in c]
        return {"time": int(report["time"]), "baseline_time": int(report.get("baseline_time", report["time"])),
                "checked": int(report.get("checked", 0)), "first": bool(report.get("first")),
                "more": int(report.get("more", 0)), "changes": changes}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def ports():
    """Listening TCP and UDP ports, or None if they could not be read."""
    lines = run(["ss", "-H", "-tuln"])
    if not lines:
        return None
    found = {}
    for line in lines:
        parts = line.split()
        if len(parts) < 5:
            continue
        address, _, port = parts[4].rpartition(":")
        if port.isdigit():
            found.setdefault((int(port), parts[0]), set()).add(address)
    rows = []
    for (port, protocol), addresses in sorted(found.items()):
        local = all(a.startswith(("127.", "[::1]", "[::ffff:127.")) for a in addresses)
        rows.append({"port": port, "protocol": protocol,
                     "addresses": sorted(addresses),
                     "scope": "this server only" if local else "network"})
    return rows


# SSH log messages. The user name is chosen by whoever connects, so each pattern is
# anchored at the end: the real source address is always the last one on the line.
FAILED = re.compile(r"^Failed (password|keyboard-interactive/pam|publickey) for (?:invalid user )?(.*) "
                    r"from (\S+) port (\d+) ssh2(?:: .*)?$")
INVALID = re.compile(r"^Invalid user (.*) from (\S+) port (\d+)$")
DROPPED = re.compile(r"^(?:Connection closed by|Connection reset by|Disconnected from) "
                     r"(?:authenticating|invalid) user (.*) (\S+) port (\d+) \[preauth\]$")
ACCEPTED = re.compile(r"^Accepted (\S+) for (.*) from (\S+) port (\d+) ssh2(?:: .*)?$")
BRUTE_FORCE = 5  # failed attempts from one address in 24 hours
SPRAY_USERS = 5  # that many different usernames from one address looks like password spraying


def parse_ssh(events, bucket=3600):
    """Summarise (time, message) pairs from sshd. Times are in seconds, oldest first.

    "buckets" counts failed attempts per `bucket` seconds, for the history chart."""
    connections, successes = {}, []
    for when, message in events:
        method, kind = None, None
        if match := ACCEPTED.match(message):
            method, user, address, port = match.groups()
            kind = "accepted"
        elif match := FAILED.match(message):
            method, user, address, port = match.groups()
            kind = "rejected" if method == "publickey" else "password"
        elif match := (INVALID.match(message) or DROPPED.match(message)):
            user, address, port = match.groups()
            kind = "rejected"
        if not kind:
            continue
        c = connections.setdefault((address, port), {"passwords": [], "rejected": None,
                                                     "accepted": False, "users": set()})
        c["users"].add(user[:32])
        if kind == "accepted":
            c["accepted"] = True
            successes.append({"time": when, "user": user[:32], "ip": address, "method": method})
        elif kind == "password":
            c["passwords"].append(when)
        else:
            c["rejected"] = c["rejected"] or when

    sources = {}
    for (address, _), c in connections.items():
        # One entry per wrong password; otherwise one per rejected connection.
        times = c["passwords"] or ([c["rejected"]] if c["rejected"] and not c["accepted"] else [])
        if times:
            s = sources.setdefault(address, {"times": [], "users": set()})
            s["times"] += times
            s["users"] |= c["users"]

    rows = []
    for address, s in sources.items():
        times = sorted(s["times"])
        brute = len(times) >= BRUTE_FORCE
        then_success = brute and any(
            x["ip"] == address and x["time"] >= times[BRUTE_FORCE - 1] for x in successes)
        # MITRE ATT&CK, from the log lines alone: many failures on few accounts is password guessing
        # (T1110.001), many failures across many accounts is password spraying (T1110.003), and a
        # login that works after that is T1078 Valid Accounts.
        techniques = []
        if brute:
            techniques.append("T1110.003" if len(s["users"]) >= SPRAY_USERS else "T1110.001")
        if then_success:
            techniques.append("T1078")
        rows.append({
            "ip": address, "attempts": len(times), "users": sorted(s["users"])[:5],
            "user_count": len(s["users"]), "last": times[-1], "brute": brute,
            "then_success": then_success, "techniques": techniques,
        })
    rows.sort(key=lambda r: (not r["then_success"], -r["attempts"]))
    attack = {}
    for r in rows:
        for t in r["techniques"]:
            seen = attack.setdefault(t, {"id": t, "sources": 0, "attempts": 0})
            seen["sources"] += 1
            seen["attempts"] += r["attempts"]
    counts = {}
    for s in sources.values():
        for t in s["times"]:
            counts[t // bucket * bucket] = counts.get(t // bucket * bucket, 0) + 1
    return {"buckets": sorted(counts.items()), "bucket_seconds": bucket,
            "failed": sum(r["attempts"] for r in rows), "source_count": len(rows),
            "brute_count": sum(r["brute"] for r in rows),
            "compromise_count": sum(r["then_success"] for r in rows),
            "attack": sorted(attack.values(), key=lambda a: a["id"]),
            "sources": rows[:100], "success_count": len(successes),
            "successes": successes[-200:][::-1]}


def can_read_journal():
    names = {"systemd-journal", "adm", "wheel"}
    for gid in os.getgroups():
        try:
            if grp.getgrgid(gid).gr_name in names:
                return True
        except KeyError:
            pass
    return os.getuid() == 0


# days -> (chart bar width in seconds, most journal messages to read). Longer ranges read
# more, but only keep the SSH lines, so memory stays small.
RANGES = {1: (3600, 20000), 7: (6 * 3600, 100000), 30: (86400, 200000)}
RELEVANT = ("Failed ", "Invalid user", "Connection closed", "Connection reset", "Disconnected from", "Accepted ")


def ssh_activity(days=1):
    """SSH logins over the last `days` days, or None if this user cannot read them."""
    if not can_read_journal():
        return None
    bucket, cap = RANGES.get(days, RANGES[1])
    # _UID=0 stops ordinary users from planting fake sshd messages.
    command = ["journalctl", "-q", "--no-pager", "-o", "json", "--output-fields=MESSAGE",
               "--since", f"{days} days ago", "-n", str(cap),
               "_UID=0", "_COMM=sshd", "_COMM=sshd-session", "_COMM=sshd-auth"]
    events, total = [], 0
    try:
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as process:
            deadline = time.monotonic() + 60
            for line in process.stdout:
                total += 1
                if time.monotonic() > deadline:
                    process.kill()
                    break
                try:
                    entry = json.loads(line)
                    message = entry["MESSAGE"]
                    if isinstance(message, str) and message.startswith(RELEVANT):
                        events.append((int(entry["__REALTIME_TIMESTAMP"]) // 1000000, message))
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:
        return None
    result = parse_ssh(events, bucket)
    result.update(range_days=days, truncated=total >= cap)
    return result


def sessions():
    """Users logged in right now."""
    found = []
    for line in run(["loginctl", "list-sessions", "--no-legend", "--no-pager"])[:30]:
        parts = line.split()
        if not parts:
            continue
        info = dict(item.split("=", 1) for item in run(
            ["loginctl", "show-session", parts[0], "-p", "Name", "-p", "RemoteHost",
             "-p", "Class", "-p", "TTY", "-p", "State"]) if "=" in item)
        if info.get("Class") == "user" and info.get("State") != "closing":
            found.append({"user": info.get("Name", "?"), "from": info.get("RemoteHost") or "local",
                          "tty": info.get("TTY", "")})
    return found


def read_text(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return None


def sshd_setting(name, default, main="/etc/ssh/sshd_config"):
    """The value sshd would use for a setting. Like sshd, the first value wins and Include
    files are read in place. Returns None if the main file cannot be read."""
    seen = {}

    def walk(path):
        text = read_text(path)
        if text is None:
            return path != main
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip().replace("=", " ", 1)
            if not line:
                continue
            key, _, value = line.partition(" ")
            key, value = key.lower(), value.strip()
            if key == "include":
                for pattern in value.split():
                    pattern = pattern if os.path.isabs(pattern) else os.path.join(os.path.dirname(main), pattern)
                    for found in sorted(glob.glob(pattern)):
                        if walk(found):
                            return True
            elif key == "match":
                return True  # what follows only applies to some connections
            else:
                seen.setdefault(key, value)
        return False

    if read_text(main) is None:
        return None
    walk(main)
    return seen.get(name.lower(), default).lower()


def pending_updates():
    """(total, security, days since the package list was refreshed), or None."""
    if shutil.which("apt"):
        lines = run(["apt", "list", "--upgradable"], timeout=30)
        packages = [l for l in lines if "/" in l and "upgradable" in l]
        security = sum("-security" in l.split()[0] for l in packages)
        try:
            age = (time.time() - os.stat("/var/lib/apt/periodic/update-success-stamp").st_mtime) / 86400
        except OSError:
            age = None
        return len(packages), security, age
    if shutil.which("dnf"):
        lines = run(["dnf", "-C", "-q", "check-update"], timeout=30)
        return sum(len(l.split()) == 3 and "." in l.split()[0] for l in lines), None, None
    return None


def hygiene():
    """Read-only security checks that need no special rights. Each check is independent."""
    checks = []

    def add(key, title, status, detail):
        checks.append({"id": key, "title": title, "status": status, "detail": detail})

    def attempt(function):
        try:
            function()
        except Exception as error:  # one broken check must not hide the others
            add(function.__name__, function.__name__.replace("_", " ").capitalize(), "info",
                f"Could not check ({type(error).__name__}).")

    def root_login():
        value = sshd_setting("PermitRootLogin", "prohibit-password")
        if value is None:
            return add("root_login", "SSH root login", "info", "Could not read the SSH settings.")
        bad = value == "yes"
        add("root_login", "SSH root login", "fail" if bad else "pass",
            "Root can log in with a password. Set PermitRootLogin to no." if bad
            else f"Root cannot log in with a password (PermitRootLogin {value}).")

    def password_login():
        value = sshd_setting("PasswordAuthentication", "yes")
        if value is None:
            return add("password_login", "SSH password login", "info", "Could not read the SSH settings.")
        on = value == "yes"
        add("password_login", "SSH password login", "warn" if on else "pass",
            "Passwords are accepted, so bots can guess them. Use keys and set PasswordAuthentication no."
            if on else "Only keys are accepted for SSH.")

    def updates():
        found = pending_updates()
        if found is None:
            return add("updates", "Software updates", "info", "No supported package manager found.")
        total, security, age = found
        note = f" (the package list is {int(age)} days old, so this may be low)" if age and age > 7 else ""
        if security:
            add("updates", "Software updates", "fail", f"{security} security updates waiting, {total} in all{note}.")
        elif total:
            add("updates", "Software updates", "warn", f"{total} updates waiting, none marked security{note}.")
        else:
            add("updates", "Software updates", "pass", f"Everything is up to date{note}.")

    def reboot():
        if os.path.exists("/var/run/reboot-required"):
            add("reboot", "Restart needed", "warn", "Updates were installed that need a restart.")
        else:
            add("reboot", "Restart needed", "pass", "No restart is waiting.")

    def auto_updates():
        names = ["unattended-upgrades", "dnf-automatic.timer", "dnf-automatic-install.timer"]
        on = any(run(["systemctl", "is-enabled", n])[:1] == ["enabled"] for n in names)
        add("auto_updates", "Automatic updates", "pass" if on else "warn",
            "Updates are installed automatically." if on else "Updates are not installed automatically.")

    def firewall():
        """ufw's service is "active" even when the firewall itself is switched off, so read its setting too."""
        if run(["systemctl", "is-active", "firewalld"])[:1] == ["active"]:
            return add("firewall", "Host firewall", "pass", "firewalld is on.")
        unit = run(["systemctl", "is-active", "ufw"])[:1] == ["active"]
        installed = os.path.exists("/usr/sbin/ufw") or bool(shutil.which("ufw"))
        conf = read_text("/etc/ufw/ufw.conf")
        if conf is not None and re.search(r"^\s*ENABLED\s*=\s*yes\b", conf, re.I | re.M) and unit:
            return add("firewall", "Host firewall", "pass", "ufw is on.")
        cloud = " On a cloud server the provider's firewall may be doing this job."
        if conf is not None and re.search(r"^\s*ENABLED\s*=\s*no\b", conf, re.I | re.M):
            return add("firewall", "Host firewall", "warn",
                       "ufw is installed but switched off." + cloud + " To turn it on, allow SSH first "
                       "(sudo ufw allow OpenSSH), then run: sudo ufw enable")
        if conf is None and (unit or installed):
            return add("firewall", "Host firewall", "info",
                       "ufw is installed, but this account cannot read whether it is on. Run: sudo ufw status")
        add("firewall", "Host firewall", "warn", "No ufw or firewalld found." + cloud)

    def fail2ban():
        on = run(["systemctl", "is-active", "fail2ban"])[:1] == ["active"]
        if not on:
            return add("fail2ban", "Automatic bans (fail2ban)", "info", "Not running, so attackers are not blocked automatically.")
        banned = set()
        if can_read_journal():
            for line in run(["journalctl", "-q", "--no-pager", "-o", "cat", "-u", "fail2ban",
                             "--since", "24 hours ago", "-n", "5000"]):
                if match := re.search(r"\] Ban (\S+)$", line):
                    banned.add(match.group(1))
        add("fail2ban", "Automatic bans (fail2ban)", "pass",
            f"Running; {len(banned)} addresses banned in the last 24 hours." if can_read_journal() else "Running.")

    def admins():
        members = set()
        for line in run(["getent", "group", "sudo", "wheel", "admin"]):
            members |= {m for m in line.split(":")[-1].split(",") if m}
        add("admins", "Users with admin rights", "info",
            ", ".join(sorted(members)) if members else "None found in the sudo, wheel or admin groups.")

    def accounts():
        text = read_text("/etc/passwd")
        if text is None:
            return add("accounts", "Account safety", "info", "Could not read the account list.")
        extra, empty = [], []
        for line in text.splitlines():
            parts = line.split(":")
            if len(parts) < 4 or line.startswith("#"):
                continue
            if parts[2] == "0" and parts[0] != "root":
                extra.append(parts[0])
            if parts[1] == "":
                empty.append(parts[0])
        if extra or empty:
            problems = ([f"extra accounts with root rights: {', '.join(extra)}"] if extra else []) + \
                       ([f"accounts without a password: {', '.join(empty)}"] if empty else [])
            add("accounts", "Account safety", "fail", "; ".join(problems).capitalize() + ".")
        else:
            add("accounts", "Account safety", "pass", "Only root has root rights, and no account lacks a password entry.")

    def alerts():
        on = run(["systemctl", "is-active", "tuxdeck-alerts.timer"])[:1] == ["active"]
        add("alerts", "TuxDeck alerts", "pass" if on else "info",
            "Alerts are on." if on else "Alerts are off. Turn them on with: sudo tuxdeck-alerts setup")

    for function in (root_login, password_login, updates, reboot, auto_updates, firewall, fail2ban,
                     admins, accounts, alerts):
        attempt(function)
    return checks


def security_snapshot(days, checks):
    return {"ssh": ssh_activity(days), "sessions": sessions(), "checks": checks, "range_days": days}


class SecurityWorker(threading.Thread):
    """Does the slow log and update checks in the background, so live readings never wait."""

    def __init__(self):
        super().__init__(daemon=True)
        self.days, self.wake, self.version, self.result = 1, threading.Event(), 0, None

    def run(self):
        checks, last_checks = [], 0.0
        while True:
            if time.monotonic() - last_checks > 300 or not checks:
                checks, last_checks = hygiene(), time.monotonic()
            self.result = security_snapshot(self.days, checks)
            self.version += 1
            self.wake.wait(30)
            self.wake.clear()

    def ask_for(self, days):
        if days in RANGES and days != self.days:
            self.days = days
            self.wake.set()


def load_inventory(name="inventory"):
    """The tools finder (and the history reader) live next to this file. Loaded by path, because
    isolated mode has no import path."""
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"{name}.py")
    try:
        spec = importlib.util.spec_from_file_location(f"tuxdeck_{name}", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:
        return None


class InventoryWorker(threading.Thread):
    """Looks for installed tools and their services in the background (it can take a few seconds)."""

    def __init__(self, inventory):
        super().__init__(daemon=True)
        self.inventory, self.version, self.result = inventory, 0, None

    def run(self):
        while True:
            try:
                self.result = self.inventory.scan(ports())
            except Exception:
                self.result = {"scanned_at": int(time.time()), "tools": [], "added": [], "notes": ["The scan failed."], "packages": 0, "manager": ""}
            self.version += 1
            time.sleep(30)


# ---- Updates page (apt). Everything here is read-only.
def parse_upgradable(lines):
    """Packages from `apt list --upgradable`: name/suites version arch [upgradable from: old]."""
    rows = []
    for line in lines:
        parts = line.split()
        if len(parts) < 3 or "/" not in parts[0] or "upgradable" not in line:
            continue
        name, suites = parts[0].split("/", 1)
        old = line.rsplit("upgradable from:", 1)[-1].strip(" ]") if "upgradable from:" in line else ""
        rows.append({"name": name, "new": parts[1], "old": old, "security": "-security" in suites})
    rows.sort(key=lambda r: (not r["security"], r["name"]))
    return rows


def parse_apt_history(text, limit=8):
    """The newest upgrade or install runs from /var/log/apt/history.log, newest first."""
    runs = []
    for block in text.split("\n\n"):
        fields = {}
        for line in block.strip().splitlines():
            key, _, value = line.partition(": ")
            fields[key] = value
        if "Start-Date" not in fields or not ({"Upgrade", "Install"} & set(fields)):
            continue
        done = fields.get("Upgrade", "")
        count = done.count("),") + 1 if done else 0
        installed = fields.get("Install", "")
        runs.append({"time": fields["Start-Date"].split()[0] + " " + fields["Start-Date"].split()[-1][:5]
                     if len(fields["Start-Date"].split()) > 1 else fields["Start-Date"],
                     "command": fields.get("Commandline", "")[:80], "upgraded": count,
                     "installed": installed.count("),") + 1 if installed else 0})
    return runs[::-1][:limit]


def auto_updates_enabled():
    """True or False from the APT periodic settings, or None when the file is not there."""
    try:
        text = open("/etc/apt/apt.conf.d/20auto-upgrades").read()
    except OSError:
        return None
    for line in text.splitlines():
        if "Unattended-Upgrade" in line:
            return '"1"' in line
    return False


def updates_snapshot():
    if not shutil.which("apt"):
        return {"supported": False}
    packages = parse_upgradable(run(["apt", "list", "--upgradable"], timeout=30))
    try:
        age = (time.time() - os.stat("/var/lib/apt/periodic/update-success-stamp").st_mtime) / 86400
    except OSError:
        age = None
    try:
        history_text = open("/var/log/apt/history.log").read()[-200000:]
    except OSError:
        history_text = ""
    reboot = os.path.exists("/var/run/reboot-required")
    try:
        needed = [l.strip() for l in open("/var/run/reboot-required.pkgs") if l.strip()][:20]
    except OSError:
        needed = []
    return {"supported": True, "checked": int(time.time()), "packages": packages[:300],
            "count": len(packages), "security": sum(p["security"] for p in packages),
            "reboot": reboot, "reboot_for": needed, "list_age_days": age,
            "auto": auto_updates_enabled(), "runs": parse_apt_history(history_text)}


class UpdatesWorker(threading.Thread):
    """Checks for pending updates every 10 minutes in the background."""

    def __init__(self):
        super().__init__(daemon=True)
        self.version, self.result = 0, None

    def run(self):
        while True:
            try:
                self.result = updates_snapshot()
            except Exception:
                self.result = {"supported": False}
            self.version += 1
            time.sleep(600)


# ---- Docker, schedule (timers and cron) and accounts pages. All read-only.
def parse_docker(containers, images):
    """Rows from `docker ps -a --format '{{json .}}'` and `docker images --format '{{json .}}'`."""
    def rows(lines):
        out = []
        for line in lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                out.append(item)
        return out
    boxes = [{"name": str(c.get("Names", ""))[:60], "image": str(c.get("Image", ""))[:80], "state": str(c.get("State", "")),
              "status": str(c.get("Status", ""))[:60], "ports": str(c.get("Ports", ""))[:120]} for c in rows(containers)]
    boxes.sort(key=lambda c: (c["state"] != "running", c["name"]))
    pictures = [{"name": f'{i.get("Repository", "")}:{i.get("Tag", "")}'[:80], "size": str(i.get("Size", "")),
                 "created": str(i.get("CreatedSince", ""))[:30]} for i in rows(images)]
    return {"containers": boxes, "images": pictures}


def docker_snapshot():
    if not shutil.which("docker"):
        return {"state": "missing"}
    try:
        probe = subprocess.run(["docker", "ps", "-a", "--format", "{{json .}}"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return {"state": "down"}
    if probe.returncode != 0:
        text = (probe.stderr or "").lower()
        return {"state": "denied" if "permission denied" in text else "down"}
    result = parse_docker(probe.stdout.splitlines(), run(["docker", "images", "--format", "{{json .}}"], timeout=20))
    result["state"] = "ok"
    return result


def parse_timers(lines):
    """`systemctl list-timers --all --no-legend --plain`: NEXT(3 words+) LEFT LAST PASSED UNIT ACTIVATES. Matched from the right."""
    rows = []
    for line in lines:
        parts = line.split()
        if len(parts) < 2 or not parts[-2].endswith(".timer"):
            continue
        rows.append({"timer": parts[-2], "runs": parts[-1], "text": " ".join(parts[:-2])[:120]})
    return rows


def parse_crontab(text, source, system=False):
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" in line.split()[0]:
            continue
        parts = line.split(None, 5)
        if parts[0].startswith("@"):
            parts = line.split(None, 1)
            when, command = parts[0], parts[1] if len(parts) > 1 else ""
        elif len(parts) == 6:
            when, command = " ".join(parts[:5]), parts[5]
        else:
            continue
        if system:
            who, _, command = command.partition(" ")
            command = f"{who}: {command.strip()}"
        rows.append({"source": source, "when": when[:40], "command": command[:160]})
    return rows


def schedule_snapshot():
    timers = parse_timers(run(["systemctl", "list-timers", "--all", "--no-legend", "--plain", "--no-pager"]))
    cron = []
    try:
        mine = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=5)
        if mine.returncode == 0:
            cron += parse_crontab(mine.stdout, "your crontab")
    except (OSError, subprocess.TimeoutExpired):
        pass
    for path in ["/etc/crontab"] + sorted(glob.glob("/etc/cron.d/*"))[:40]:
        try:
            cron += parse_crontab(open(path).read(200000), path, True)
        except OSError:
            continue
    return {"timers": timers[:100], "cron": cron[:200]}


def parse_accounts(passwd_text, group_text, logins):
    """Real accounts (uid 1000 and up, plus root) with their groups and last login, and whether each can use sudo."""
    members = {}
    for line in group_text.splitlines():
        parts = line.split(":")
        if len(parts) >= 4:
            for name in parts[3].split(","):
                if name:
                    members.setdefault(name, []).append(parts[0])
    rows = []
    for line in passwd_text.splitlines():
        parts = line.split(":")
        if len(parts) < 7 or not parts[2].isdigit():
            continue
        uid = int(parts[2])
        if uid != 0 and not 1000 <= uid < 60000:
            continue
        groups = sorted(set(members.get(parts[0], [])))
        rows.append({"user": parts[0], "uid": uid, "home": parts[5], "shell": parts[6],
                     "login": not parts[6].endswith(("nologin", "false")),
                     "admin": uid == 0 or any(g in ("sudo", "wheel", "admin") for g in groups),
                     "groups": groups[:12], "last": logins.get(parts[0], "")})
    rows.sort(key=lambda r: (r["uid"] != 0, not r["admin"], r["user"]))
    return rows


LAST_TIME = re.compile(r"([A-Z][a-z]{2} [A-Z][a-z]{2} +\d{1,2} \d\d:\d\d(?::\d\d)?(?: \d{4})?)")


def parse_lastlog(lines):
    """Output of lastlog or lastlog2: a table with the time in the last columns; 'Never logged in' rows are skipped."""
    logins = {}
    for line in lines:
        parts = line.split(None, 1)
        if len(parts) == 2 and "Never logged in" not in line and not line.startswith("Username"):
            logins[parts[0]] = " ".join(parts[1].split()[-5:])[:40]
    return logins


def parse_last(lines):
    """Output of `last -w -F` (newest first), used where lastlog is gone, as on Ubuntu 26.04. The first line seen for a user wins."""
    logins = {}
    for line in lines:
        user = line.split(None, 1)[0] if line.strip() else ""
        if not user or user in ("reboot", "shutdown", "runlevel", "wtmp", "btmp") or user.startswith("wtmp"):
            continue
        found = LAST_TIME.search(line)
        if found and user not in logins:
            logins[user] = " ".join(found.group(1).split())[:40]
    return logins


def accounts_snapshot():
    # lastlog is missing on newer Ubuntu releases; fall back to lastlog2 and then to the login history
    logins = {}
    for command, parse in ((["lastlog"], parse_lastlog), (["lastlog2"], parse_lastlog), (["last", "-w", "-F", "-n", "300"], parse_last),
                           (["wtmpdb", "last", "-w", "-F", "-n", "300"], parse_last)):
        for user, when in parse(run(command)).items():
            logins.setdefault(user, when)
    try:
        passwd, group = open("/etc/passwd").read(), open("/etc/group").read()
    except OSError:
        return {"users": []}
    return {"users": parse_accounts(passwd, group, logins)}


class SlowWorker(threading.Thread):
    """Runs a collector every `every` seconds in the background and keeps the newest answer."""

    def __init__(self, collect, every, failed):
        super().__init__(daemon=True)
        self.collect, self.every, self.failed, self.version, self.result = collect, every, failed, 0, None

    def run(self):
        while True:
            try:
                self.result = self.collect()
            except Exception:
                self.result = self.failed
            self.version += 1
            time.sleep(self.every)


# ---- Servers page: check other TuxDeck servers (the page keeps the list; this only looks, as the logged-in user).
HOST = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.:-]{0,252}\Z")


def probe_one(host, port, timeout=4):
    """Connect over TLS and report: up, milliseconds, whether the certificate is trusted, its fingerprint and
    whether the page says TuxDeck."""
    import hashlib
    import ssl
    result = {"host": host, "port": port, "up": False, "ms": None, "trusted": False, "fingerprint": "", "tuxdeck": False, "error": ""}
    started = time.monotonic()
    for verify in (True, False):
        context = ssl.create_default_context()
        if not verify:
            context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
        try:
            with socket.create_connection((host, port), timeout) as raw, context.wrap_socket(raw, server_hostname=host) as tls:
                result.update(up=True, ms=int((time.monotonic() - started) * 1000), trusted=verify,
                              fingerprint=hashlib.sha256(tls.getpeercert(True) or b"").hexdigest())
                tls.sendall(f"GET / HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\nUser-Agent: tuxdeck-check\r\n\r\n".encode())
                tls.settimeout(timeout)
                result["tuxdeck"] = b"TuxDeck" in tls.recv(4096)
                result["error"] = ""
                return result
        except ssl.SSLCertVerificationError:
            continue
        except (OSError, ssl.SSLError) as error:
            result["error"] = error.__class__.__name__
            return result
    return result


METRIC_LINE = re.compile(r"^([A-Za-z_:][A-Za-z0-9_:]*)(?:\{(.*)\})?\s+(\S+)\s*$")
METRIC_LABEL = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)="((?:[^"\\]|\\.)*)"')
TOKEN = re.compile(r"^[A-Za-z0-9._~+/=-]{24,200}\Z")
PIN = re.compile(r"^[0-9a-f]{64}\Z")


def parse_metrics(text):
    """Prometheus text -> {name: [(labels dict, float)]}. Lines that do not parse are skipped."""
    found = {}
    for raw in text.splitlines():
        if raw.startswith("#"):
            continue
        match = METRIC_LINE.match(raw)
        if not match:
            continue
        try:
            value = float(match.group(3))
        except ValueError:
            continue
        labels = dict(METRIC_LABEL.findall(match.group(2) or ""))
        found.setdefault(match.group(1), []).append((labels, value))
    return found


def metric_values(parsed, name):
    return parsed.get(name, [])


def summarise_metrics(first, second, seconds):
    """Numbers for the Servers page from two /metrics readings taken `seconds` apart (CPU and traffic are counters)."""
    def cpu(parsed):
        modes = {labels.get("mode"): value for labels, value in metric_values(parsed, "tuxdeck_cpu_seconds_total")}
        total = sum(modes.values())
        return total - modes.get("idle", 0) - modes.get("iowait", 0), total

    def traffic(parsed, direction):
        return sum(v for labels, v in metric_values(parsed, "tuxdeck_network_bytes_total")
                   if labels.get("direction") == direction and labels.get("interface") != "lo")

    out = {}
    busy1, total1 = cpu(first)
    busy2, total2 = cpu(second)
    if total2 > total1:
        out["cpu"] = round(max(0.0, min(100.0, (busy2 - busy1) * 100 / (total2 - total1))), 1)
    memory = {labels.get("type"): value for labels, value in metric_values(second, "tuxdeck_memory_bytes")}
    if memory.get("total") and "available" in memory:
        out["mem_total"], out["mem_used"] = int(memory["total"]), int(memory["total"] - memory["available"])
        out["ram"] = round((memory["total"] - memory["available"]) * 100 / memory["total"], 1)
    disks = {}
    for labels, value in metric_values(second, "tuxdeck_disk_bytes"):
        disks.setdefault(labels.get("mount", "?"), {})[labels.get("type")] = value
    if disks:
        mount = "/" if "/" in disks else max(disks, key=lambda m: disks[m].get("total", 0))
        disk = disks[mount]
        if disk.get("total"):
            out["disk"] = round(disk.get("used", 0) * 100 / disk["total"], 1)
            out["disk_mount"] = mount[:40]
    load = metric_values(second, "tuxdeck_load1")
    if load:
        out["load"] = round(load[0][1], 2)
    uptime = metric_values(second, "tuxdeck_uptime_seconds")
    if uptime:
        out["uptime"] = int(uptime[0][1])
    info = metric_values(second, "tuxdeck_info")
    if info:
        out["hostname"] = re.sub(r"[^\x20-\x7e]", "?", info[0][0].get("hostname", ""))[:60]
    if seconds > 0:
        for key, direction in (("net_in", "receive"), ("net_out", "transmit")):
            out[key] = max(0, round((traffic(second, direction) - traffic(first, direction)) / seconds))
    return out


def fetch_metrics(host, port, token, pin="", trusted=False, timeout=5):
    """One GET /metrics with the bearer token. The token is sent only after the certificate is checked: either it
    is trusted by the system, or its fingerprint equals the one the person pinned. Returns (parsed or None, error)."""
    import hashlib
    import ssl
    context = ssl.create_default_context()
    if not trusted:
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    try:
        with socket.create_connection((host, port), timeout) as raw, context.wrap_socket(raw, server_hostname=host) as tls:
            if not trusted and hashlib.sha256(tls.getpeercert(True) or b"").hexdigest() != pin:
                return None, "certificate"  # not the certificate the person pinned: send nothing
            tls.settimeout(timeout)
            tls.sendall(f"GET /metrics HTTP/1.1\r\nHost: {host}\r\nAuthorization: Bearer {token}\r\n"
                        "Connection: close\r\nUser-Agent: tuxdeck-check\r\n\r\n".encode())
            body = b""
            while len(body) < 400000:
                chunk = tls.recv(65536)
                if not chunk:
                    break
                body += chunk
    except (OSError, ssl.SSLError):
        return None, "failed"
    head, _, payload = body.partition(b"\r\n\r\n")
    status = head.split(b" ", 2)[1:2]
    code = int(status[0]) if status and status[0].isdigit() else 0
    if code == 200:
        return parse_metrics(payload.decode("utf-8", "replace")), ""
    return None, {401: "token", 404: "off", 429: "limited"}.get(code, "failed")


def live_numbers(host, port, token, pin, trusted, gap=1.5):
    """{"metrics": {...}} or {"metrics_error": "..."} for one server (two readings, so CPU and traffic are rates)."""
    first, error = fetch_metrics(host, port, token, pin, trusted)
    if first is None:
        return {"metrics_error": error}
    started = time.monotonic()
    time.sleep(gap)
    second, error = fetch_metrics(host, port, token, pin, trusted)
    if second is None:
        return {"metrics_error": error}
    return {"metrics": summarise_metrics(first, second, time.monotonic() - started)}


def probe_servers(items):
    """Check up to 20 {host, port} entries in parallel. Bad entries are skipped. An entry with a `token` (and, for a
    self-signed server, the `pin` fingerprint the person accepted) also gets live numbers from its /metrics page."""
    wanted = []
    for item in items[:20] if isinstance(items, list) else []:
        try:
            host, port = item["host"], int(item["port"])
        except (KeyError, TypeError, ValueError):
            continue
        if isinstance(host, str) and HOST.match(host) and 1 <= port <= 65535:
            token, pin = item.get("token"), str(item.get("pin") or "").lower()
            wanted.append((host, port, token if isinstance(token, str) and TOKEN.match(token) else "", pin if PIN.match(pin) else ""))
    results = [None] * len(wanted)

    def work(i, host, port, token, pin):
        try:
            result = probe_one(host, port)
            if token and result["up"] and result["tuxdeck"]:
                if result["trusted"] or (pin and pin == result["fingerprint"]):
                    result.update(live_numbers(host, port, token, pin, result["trusted"]))
                else:
                    result["metrics_error"] = "certificate"
            results[i] = result
        except Exception:
            results[i] = {"host": host, "port": port, "up": False, "error": "failed"}

    threads = [threading.Thread(target=work, args=(i, *w), daemon=True) for i, w in enumerate(wanted)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(16)
    return [r for r in results if r]


EMIT = threading.Lock()


def emit(message):
    """Print one JSON line. A lock keeps lines from two threads from mixing."""
    line = json.dumps(message) + "\n"
    with EMIT:
        sys.stdout.write(line)
        sys.stdout.flush()


LOG_SEARCH = threading.Lock()


def start_log_search(module, request):
    """Search the journal in a thread so the live readings keep flowing. One search at a time."""
    if not module:
        return
    if not LOG_SEARCH.acquire(blocking=False):
        emit({"logq": {"id": request.get("id") if isinstance(request, dict) else None, "entries": [], "scanned": 0,
                       "truncated": False, "error": "Another search is still running. Try again in a moment."}})
        return

    def work():
        try:
            emit({"logq": module.search(request, can_read_journal())})
        except Exception:
            emit({"logq": {"id": None, "entries": [], "scanned": 0, "truncated": False, "error": "The search failed."}})
        finally:
            LOG_SEARCH.release()

    threading.Thread(target=work, daemon=True).start()


def handle_requests(worker, state, timeout, history=None, files=None, logsearch=None, procs=None):
    """Wait up to `timeout` seconds, handling requests from the browser (one JSON line each):
    {"range": 7} for login history, {"history": 24} for the History page. Returns False when the
    browser has gone away."""
    ready, _, _ = select.select([0], [], [], timeout)
    if not ready:
        return True
    chunk = os.read(0, 65536)
    state["buffer"] += chunk
    if not chunk or len(state["buffer"]) > 200000:  # an upload piece is up to about 70 KB
        return False
    *lines, state["buffer"] = state["buffer"].split(b"\n")
    for line in lines:
        try:
            request = json.loads(line)
            if "range" in request:
                worker.ask_for(int(request["range"]))
            elif "probe" in request:
                emit({"probe": probe_servers(request["probe"])})
            elif "fs" in request and files:
                files.submit(request["fs"])
            elif "history" in request and history:
                emit({"history": history.read(request["history"])})
            elif "logq" in request:
                start_log_search(logsearch, request["logq"])
            elif "procs" in request and procs:
                emit({"proclist": procs(request["procs"])})
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
    return True


def busy_percent(now, before):
    total = now[1] - before[1]
    return percent(total - (now[0] - before[0]), total)


def snapshot(previous):
    """Build one reading. Rates are the change since the previous one."""
    cpu, net, then = cpu_times(), network_bytes(), time.monotonic()
    seconds = max(then - previous[2], 0.1)
    mem = memory()
    ram_used = mem["MemTotal"] - mem["MemAvailable"]
    swap_used = mem.get("SwapTotal", 0) - mem.get("SwapFree", 0)
    disk = shutil.disk_usage("/")
    with open("/proc/uptime") as f:
        uptime = int(float(f.read().split()[0]))
    data = {
        "host": socket.gethostname(),
        "uptime_seconds": uptime,
        "cpu_percent": busy_percent(cpu[0], previous[0][0]),
        "cores": [busy_percent(n, b) for n, b in zip(cpu[1:], previous[0][1:])][:64],
        "load": [round(v, 2) for v in os.getloadavg()],
        "ram_percent": percent(ram_used, mem["MemTotal"]),
        "ram_used": ram_used, "ram_total": mem["MemTotal"],
        "swap_used": swap_used, "swap_total": mem.get("SwapTotal", 0),
        "disk_percent": percent(disk.used, disk.total),
        "disk_used": disk.used, "disk_total": disk.total,
        "net_in": max(0, round((net[0] - previous[1][0]) / seconds)),
        "net_out": max(0, round((net[1] - previous[1][1]) / seconds)),
    }
    return data, (cpu, net, then)


def main():
    once = "--once" in sys.argv
    previous = (cpu_times(), network_bytes(), time.monotonic())
    count, shown = 0, 0
    worker, state = SecurityWorker(), {"buffer": b""}
    inventory = load_inventory()
    history = load_inventory("history")
    logsearch = load_inventory("logsearch")
    procs_module = load_inventory("procs")
    sampler = procs_module.Sampler() if procs_module and not once else None

    def procs(request):
        """One page of the process table. The very first call takes two readings so CPU is not all zero."""
        if sampler.when is None:
            sampler.sample()
            time.sleep(0.4)
        return {**procs_module.query(sampler.sample(), request), "id": request.get("id") if isinstance(request, dict) else None,
                "time": int(time.time())}
    files_module = load_inventory("files")
    files = files_module.Files(emit) if files_module and not once else None
    finder = InventoryWorker(inventory) if inventory and not once else None
    seen_tools = 0
    updater, seen_updates = (UpdatesWorker() if not once else None), 0
    extras = [] if once else [("docker", SlowWorker(docker_snapshot, 15, {"state": "down"}), [0]),
                              ("schedule", SlowWorker(schedule_snapshot, 120, {"timers": [], "cron": []}), [0]),
                              ("accounts", SlowWorker(accounts_snapshot, 120, {"users": []}), [0])]
    if not once:
        for _, thread, _ in extras:
            thread.start()
        updater.start()
        worker.start()
        if files:
            files.start()
        if finder:
            finder.start()
    while True:
        if once:
            time.sleep(1)
        elif not handle_requests(worker, state, 2, history, files, logsearch, procs if sampler else None):
            return
        data, previous = snapshot(previous)
        data["two_factor"] = os.environ.get("TUXDECK_2FA") == "1"  # set by the login helper
        if count % 2 == 0:  # busiest processes every 4 seconds
            data["processes"] = processes()
        if count % 150 == 0:
            data["system"] = system_info()
        if count % 5 == 0:  # services, ports and logs every 10 seconds
            data["services"] = services()
            data["logs"] = logs()
            data["ports"] = ports()
            data["integrity"] = integrity_report()
        if once:
            data["security"] = security_snapshot(1, hygiene())
        elif worker.version != shown:  # new login history or checks are ready
            shown = worker.version
            data["security"] = worker.result
        if once and inventory:
            data["tools"] = inventory.scan(ports())
        elif finder and finder.version != seen_tools:  # a new scan is ready
            seen_tools = finder.version
            data["tools"] = finder.result
        if updater and updater.version != seen_updates:
            seen_updates = updater.version
            data["updates"] = updater.result
        for key, thread, seen in extras:
            if thread.version != seen[0]:
                seen[0] = thread.version
                data[key] = thread.result
        count += 1
        emit(data)
        if once:
            break


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except ConnectionError:
        # The browser went away; discard unsent output so Python exits quietly.
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
