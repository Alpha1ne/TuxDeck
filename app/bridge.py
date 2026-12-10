#!/usr/bin/env python3
"""Bridge: prints server health as one JSON line every 2 seconds."""
import json
import os
import shutil
import socket
import subprocess
import sys
import time


def cpu_times():
    """Return (idle, total) CPU time counted since boot."""
    with open("/proc/stat") as f:
        values = [int(v) for v in f.readline().split()[1:9]]
    return values[3] + values[4], sum(values)


def memory():
    """Return (used, total) RAM in bytes."""
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            key, value = line.split(":")
            info[key] = int(value.split()[0]) * 1024
    return info["MemTotal"] - info["MemAvailable"], info["MemTotal"]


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
            rows.append({"name": parts[0], "active": parts[2], "state": parts[3]})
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


def snapshot(previous):
    """Build one reading. CPU usage is the change since the previous one."""
    idle, total = cpu_times()
    total_diff = total - previous[1]
    busy_diff = total_diff - (idle - previous[0])
    ram_used, ram_total = memory()
    disk = shutil.disk_usage("/")
    with open("/proc/uptime") as f:
        uptime = int(float(f.read().split()[0]))
    data = {
        "host": socket.gethostname(),
        "uptime_seconds": uptime,
        "cpu_percent": percent(busy_diff, total_diff),
        "ram_percent": percent(ram_used, ram_total),
        "disk_percent": percent(disk.used, disk.total),
    }
    return data, (idle, total)


def main():
    once = "--once" in sys.argv
    previous = cpu_times()
    count = 0
    while True:
        time.sleep(1 if once else 2)
        data, previous = snapshot(previous)
        if count % 5 == 0:  # services, ports and logs every 10 seconds
            data["services"] = services()
            data["logs"] = logs()
            data["ports"] = ports()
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
