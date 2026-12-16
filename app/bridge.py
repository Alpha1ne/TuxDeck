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
        rows.append({
            "ip": address, "attempts": len(times), "users": sorted(s["users"])[:5],
            "last": times[-1], "brute": brute,
            "then_success": brute and any(
                x["ip"] == address and x["time"] >= times[BRUTE_FORCE - 1] for x in successes),
        })
    rows.sort(key=lambda r: (not r["then_success"], -r["attempts"]))
    counts = {}
    for s in sources.values():
        for t in s["times"]:
            counts[t // bucket * bucket] = counts.get(t // bucket * bucket, 0) + 1
    return {"buckets": sorted(counts.items()), "bucket_seconds": bucket,
            "failed": sum(r["attempts"] for r in rows), "source_count": len(rows),
            "brute_count": sum(r["brute"] for r in rows),
            "compromise_count": sum(r["then_success"] for r in rows),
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


def load_inventory():
    """The tools finder lives next to this file. Loaded by path, because isolated mode has no import path."""
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "inventory.py")
    try:
        spec = importlib.util.spec_from_file_location("tuxdeck_inventory", path)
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


def handle_requests(worker, state, timeout):
    """Wait up to `timeout` seconds, handling requests from the browser (one JSON line each).
    Returns False when the browser has gone away."""
    ready, _, _ = select.select([0], [], [], timeout)
    if not ready:
        return True
    chunk = os.read(0, 4096)
    state["buffer"] += chunk
    if not chunk or len(state["buffer"]) > 8192:
        return False
    *lines, state["buffer"] = state["buffer"].split(b"\n")
    for line in lines:
        try:
            worker.ask_for(int(json.loads(line)["range"]))
        except (ValueError, KeyError, TypeError):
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
    finder = InventoryWorker(inventory) if inventory and not once else None
    seen_tools = 0
    if not once:
        worker.start()
        if finder:
            finder.start()
    while True:
        if once:
            time.sleep(1)
        elif not handle_requests(worker, state, 2):
            return
        data, previous = snapshot(previous)
        if count % 2 == 0:  # busiest processes every 4 seconds
            data["processes"] = processes()
        if count % 150 == 0:
            data["system"] = system_info()
        if count % 5 == 0:  # services, ports and logs every 10 seconds
            data["services"] = services()
            data["logs"] = logs()
            data["ports"] = ports()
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
        count += 1
        print(json.dumps(data), flush=True)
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
