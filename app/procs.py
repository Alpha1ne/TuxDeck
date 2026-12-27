"""Process list for the Processes page. Reads /proc as the logged-in user, so it shows what that account can see.

Only the short command name is read, never the arguments: arguments can hold passwords and tokens.
Shared with the root helper (admin.py), which uses read_stat() to check that a process is still the one that was
shown before it signals or renices it. Standard library only.
"""
import os
import pwd
import re
import time

PROC = "/proc"
TICKS = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
PAGE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
SORTS = ("cpu", "mem", "pid", "name", "user", "start")
MAX_LIMIT = 300
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def clean(text, length=40):
    return CONTROL.sub("?", str(text))[:length]


def read_stat(pid, proc=None):
    """Facts from /proc/PID/stat, or None if the process is gone or unreadable."""
    try:
        with open(f"{proc or PROC}/{int(pid)}/stat", "rb") as handle:
            raw = handle.read().decode("utf-8", "replace")
    except (OSError, ValueError):
        return None
    left, right = raw.find("("), raw.rfind(")")
    if left < 0 or right < left:
        return None
    fields = raw[right + 2:].split()
    try:
        return {"pid": int(raw[:left]), "comm": clean(raw[left + 1:right], 15), "state": fields[0], "ppid": int(fields[1]),
                "ticks": int(fields[11]) + int(fields[12]), "nice": int(fields[16]), "threads": int(fields[17]),
                "start": int(fields[19]), "rss": int(fields[21]) * PAGE}
    except (IndexError, ValueError):
        return None


def total_memory(proc=None):
    try:
        with open(f"{proc or PROC}/meminfo") as handle:
            for line in handle:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def boot_time(proc=None):
    try:
        with open(f"{proc or PROC}/stat") as handle:
            for line in handle:
                if line.startswith("btime "):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return int(time.time())


class Sampler:
    """Remembers the last reading so CPU use can be worked out as a rate (like top: 100 = one full core)."""

    def __init__(self, proc=None):
        self.proc = proc or PROC
        self.before, self.when = {}, None
        self.names = {}
        self.boot = boot_time(self.proc)

    def user(self, uid):
        if uid not in self.names:
            try:
                self.names[uid] = clean(pwd.getpwuid(uid).pw_name, 32)
            except KeyError:
                self.names[uid] = str(uid)
        return self.names[uid]

    def sample(self, now=None):
        """Every readable process as a list of dicts. CPU is 0 on the very first reading."""
        now = time.monotonic() if now is None else now
        seconds = (now - self.when) if self.when is not None else 0
        memory = total_memory(self.proc)
        rows, ticks = [], {}
        try:
            entries = os.listdir(self.proc)
        except OSError:
            return rows
        for entry in entries:
            if not entry.isdigit():
                continue
            info = read_stat(entry, self.proc)
            if info is None:
                continue
            try:
                uid = os.stat(f"{self.proc}/{entry}").st_uid
            except OSError:
                continue
            key = (info["pid"], info["start"])  # a reused pid is a different process
            ticks[key] = info["ticks"]
            cpu = 0.0
            if seconds > 0 and key in self.before:
                cpu = max(0.0, (info["ticks"] - self.before[key]) / TICKS / seconds * 100)
            rows.append({"pid": info["pid"], "ppid": info["ppid"], "user": self.user(uid), "name": info["comm"], "state": info["state"],
                         "cpu": round(cpu, 1), "mem": round(info["rss"] * 100 / memory, 1) if memory else 0.0, "rss": info["rss"],
                         "nice": info["nice"], "threads": info["threads"], "start": info["start"],
                         "since": int(self.boot + info["start"] / TICKS), "kernel": info["ppid"] == 2 or info["pid"] == 2})
        self.before, self.when = ticks, now
        return rows


def query(rows, request):
    """Filter, sort and trim for one page of the table. Returns {"rows", "total", "shown"}."""
    request = request if isinstance(request, dict) else {}
    sort = request.get("sort") if request.get("sort") in SORTS else "cpu"
    text = clean(request.get("q") or "", 60).lower()
    user = clean(request.get("user") or "", 32)
    kernel = request.get("kernel") is True
    try:
        limit = min(max(int(request.get("limit", 100)), 10), MAX_LIMIT)
    except (TypeError, ValueError):
        limit = 100
    chosen = [r for r in rows if (kernel or not r["kernel"]) and (not user or r["user"] == user)
              and (not text or text in r["name"].lower() or text == str(r["pid"]))]
    reverse = sort in ("cpu", "mem")
    keys = {"cpu": lambda r: (r["cpu"], r["rss"]), "mem": lambda r: (r["rss"], r["cpu"]), "pid": lambda r: r["pid"],
            "name": lambda r: r["name"].lower(), "user": lambda r: (r["user"], r["pid"]), "start": lambda r: r["start"]}
    chosen.sort(key=keys[sort], reverse=reverse if request.get("desc") is None else bool(request.get("desc")))
    return {"rows": chosen[:limit], "total": len(rows), "shown": len(chosen), "users": sorted({r["user"] for r in rows})[:60]}
