#!/usr/bin/env python3
"""Bridge: prints server health as one JSON line every 2 seconds."""
import grp
import json
import os
import re
import shutil
import socket
import subprocess
import sys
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


def run(command):
    """Run a fixed read-only command and return its output lines."""
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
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


def parse_ssh(events):
    """Summarise (time, message) pairs from sshd. Times are in seconds, oldest first."""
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
    hours = {}
    for s in sources.values():
        for t in s["times"]:
            hours[t // 3600] = hours.get(t // 3600, 0) + 1
    return {"hours": sorted(hours.items()),
            "failed": sum(r["attempts"] for r in rows), "source_count": len(rows),
            "brute_count": sum(r["brute"] for r in rows),
            "compromise_count": sum(r["then_success"] for r in rows),
            "sources": rows[:20], "success_count": len(successes),
            "successes": successes[-10:][::-1]}


def can_read_journal():
    names = {"systemd-journal", "adm", "wheel"}
    for gid in os.getgroups():
        try:
            if grp.getgrgid(gid).gr_name in names:
                return True
        except KeyError:
            pass
    return os.getuid() == 0


def ssh_activity():
    """Last 24 hours of SSH logins, or None if this user cannot read them."""
    if not can_read_journal():
        return None
    # _UID=0 stops ordinary users from planting fake sshd messages.
    lines = run(["journalctl", "-q", "--no-pager", "-o", "json", "--since", "24 hours ago",
                 "-n", "20000", "_UID=0", "_COMM=sshd", "_COMM=sshd-session", "_COMM=sshd-auth"])
    events = []
    for line in lines:
        try:
            entry = json.loads(line)
            if isinstance(entry["MESSAGE"], str):
                events.append((int(entry["__REALTIME_TIMESTAMP"]) // 1000000, entry["MESSAGE"]))
        except (ValueError, KeyError, TypeError):
            continue
    return parse_ssh(events)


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
    count = 0
    while True:
        time.sleep(1 if once else 2)
        data, previous = snapshot(previous)
        if count % 2 == 0:  # busiest processes every 4 seconds
            data["processes"] = processes()
        if count % 150 == 0:
            data["system"] = system_info()
        if count % 5 == 0:  # services, ports and logs every 10 seconds
            data["services"] = services()
            data["logs"] = logs()
            data["ports"] = ports()
        if count % 15 == 0:  # login activity every 30 seconds
            data["security"] = {"ssh": ssh_activity(), "sessions": sessions()}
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
