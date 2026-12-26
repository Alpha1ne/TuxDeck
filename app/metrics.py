"""Numbers for Prometheus (the /metrics page). Reads /proc only, as the web service's own unprivileged user.

The page is off until a token file exists (see tuxdeck-metrics). Standard library only.
"""
import os
import socket
import time

PROC = os.environ.get("TUXDECK_PROC", "/proc")
USER_HZ = 100
REAL_FILESYSTEMS = {"ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "vfat", "exfat", "ntfs", "ntfs3", "f2fs", "reiserfs", "jfs"}
CPU_MODES = ("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal")


def label(value):
    """A Prometheus label value: backslash, quote and newline escaped."""
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def line(name, value, **labels):
    tag = "{" + ",".join(f'{k}="{label(v)}"' for k, v in labels.items()) + "}" if labels else ""
    return f"{name}{tag} {value}"


def head(name, kind, text):
    return [f"# HELP {name} {text}", f"# TYPE {name} {kind}"]


def read(path):
    with open(os.path.join(PROC, path)) as handle:
        return handle.read()


def cpu_lines():
    out = head("tuxdeck_cpu_seconds_total", "counter", "CPU time by mode, all cores together.")
    for row in read("stat").splitlines():
        if row.startswith("cpu "):
            for mode, value in zip(CPU_MODES, row.split()[1:9]):
                out.append(line("tuxdeck_cpu_seconds_total", f"{int(value) / USER_HZ:g}", mode=mode))
            break
    return out


def memory_lines():
    info = {}
    for row in read("meminfo").splitlines():
        key, _, rest = row.partition(":")
        if rest.split():
            info[key] = int(rest.split()[0]) * 1024
    out = head("tuxdeck_memory_bytes", "gauge", "Memory and swap.")
    for kind, key in (("total", "MemTotal"), ("available", "MemAvailable"), ("free", "MemFree"),
                      ("swap_total", "SwapTotal"), ("swap_free", "SwapFree")):
        if key in info:
            out.append(line("tuxdeck_memory_bytes", info[key], type=kind))
    return out


def load_lines():
    one, five, fifteen = read("loadavg").split()[:3]
    out = []
    for name, value in (("tuxdeck_load1", one), ("tuxdeck_load5", five), ("tuxdeck_load15", fifteen)):
        out += head(name, "gauge", "Load average.") + [line(name, float(value))]
    return out


def uptime_lines():
    seconds = float(read("uptime").split()[0])
    return (head("tuxdeck_uptime_seconds", "gauge", "Seconds since boot.") + [line("tuxdeck_uptime_seconds", f"{seconds:.0f}")]
            + head("tuxdeck_boot_time_seconds", "gauge", "Boot time as a Unix timestamp.")
            + [line("tuxdeck_boot_time_seconds", f"{time.time() - seconds:.0f}")])


def network_lines():
    out = head("tuxdeck_network_bytes_total", "counter", "Bytes received and sent per interface.")
    for row in read("net/dev").splitlines()[2:]:
        name, _, values = row.partition(":")
        name, values = name.strip(), values.split()
        if name and name != "lo" and len(values) >= 9:
            out.append(line("tuxdeck_network_bytes_total", int(values[0]), interface=name, direction="receive"))
            out.append(line("tuxdeck_network_bytes_total", int(values[8]), interface=name, direction="transmit"))
    return out


def mounts():
    """(mount point, filesystem type) for real disks, each device once."""
    seen, found = set(), []
    try:
        rows = read("mounts").splitlines()
    except OSError:
        return found
    for row in rows:
        parts = row.split()
        if len(parts) >= 3 and parts[2] in REAL_FILESYSTEMS and parts[0] not in seen:
            seen.add(parts[0])
            found.append((parts[1].replace("\\040", " "), parts[2]))
    return found[:20]


def disk_lines():
    out = head("tuxdeck_disk_bytes", "gauge", "Disk space per mounted disk.")
    for mount, kind in mounts():
        try:
            usage = os.statvfs(mount)
        except OSError:
            continue
        total, free = usage.f_blocks * usage.f_frsize, usage.f_bavail * usage.f_frsize
        for what, value in (("total", total), ("free", free), ("used", total - usage.f_bfree * usage.f_frsize)):
            out.append(line("tuxdeck_disk_bytes", value, mount=mount, fstype=kind, type=what))
    return out


def render(extra=None):
    """The whole page as text. `extra` is {name: (help, value)} for things only the server knows."""
    out = head("tuxdeck_up", "gauge", "1 when this page works.") + [line("tuxdeck_up", 1)]
    out += head("tuxdeck_info", "gauge", "Which server this is.") + [line("tuxdeck_info", 1, hostname=socket.gethostname())]
    for part in (cpu_lines, memory_lines, load_lines, uptime_lines, network_lines, disk_lines):
        try:
            out += part()
        except (OSError, ValueError, IndexError):
            continue  # one unreadable file never breaks the page
    for name, (text, value) in (extra or {}).items():
        out += head(name, "gauge", text) + [line(name, value)]
    return "\n".join(out) + "\n"


def read_token(path):
    """The token from its file, or None when the feature is off (no file, empty, or too short to be safe)."""
    try:
        token = open(path).read().strip()
    except OSError:
        return None
    return token if len(token) >= 24 else None
