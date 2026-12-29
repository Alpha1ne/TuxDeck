#!/usr/bin/python3
"""File integrity watch: remembers a fingerprint of important files and tells you when one changes.

    integrity.py scan      compare now with the saved baseline (the first run just saves the baseline)
    integrity.py accept    save the files as they are now as the new baseline (you checked the changes)
    integrity.py status    print the last report
    integrity.py list      print the paths being watched

Runs as root (systemd unit tuxdeck-integrity, once an hour), because files such as /etc/shadow and
/etc/sudoers are not readable by anyone else. It only reads files and writes two files in
/var/lib/tuxdeck-integrity: baseline.json (root only) and report.json (readable by all: paths and kinds of change,
never contents). Add your own paths, one per line (globs allowed), to /etc/tuxdeck/integrity.paths.
Standard library only.
"""
import glob
import hashlib
import json
import os
import stat
import sys
import time

STATE = os.environ.get("TUXDECK_INTEGRITY_STATE", "/var/lib/tuxdeck-integrity")
EXTRA = os.environ.get("TUXDECK_INTEGRITY_PATHS", "/etc/tuxdeck/integrity.paths")
DPKG_INFO = os.environ.get("TUXDECK_DPKG_INFO", "/var/lib/dpkg/info")
PACKAGE_DBS = ("/var/lib/dpkg/status", "/var/lib/rpm/rpmdb.sqlite", "/var/lib/rpm/Packages", "/var/lib/pacman/local")
MAX_FILES = 3000
MAX_CHANGES = 200
MAX_HASHED = 32 * 1024 * 1024

# (kind, pattern). "config" files should change only when someone changes them; "program" files also change when
# the package manager updates them, so a change next to a recent software update is marked as probably that.
DEFAULT_PATHS = [("config", p) for p in (
    "/etc/passwd", "/etc/group", "/etc/shadow", "/etc/gshadow", "/etc/sudoers", "/etc/sudoers.d/*",
    "/etc/ssh/sshd_config", "/etc/ssh/sshd_config.d/*", "/etc/ssh/ssh_host_*_key.pub",
    "/root/.ssh/authorized_keys", "/home/*/.ssh/authorized_keys",
    "/etc/crontab", "/etc/cron.d/*", "/var/spool/cron/crontabs/*", "/var/spool/cron/*",
    "/etc/hosts", "/etc/ld.so.preload", "/etc/pam.d/*", "/etc/profile", "/etc/profile.d/*", "/etc/environment",
    "/etc/fstab", "/etc/rc.local", "/etc/systemd/system/*.service", "/etc/systemd/system/*.timer",
)] + [("program", p) for p in (
    "/usr/bin/sudo", "/usr/bin/su", "/usr/bin/passwd", "/usr/bin/ssh", "/usr/sbin/sshd", "/usr/bin/login",
    "/usr/bin/crontab", "/usr/bin/bash",
)]


def extra_patterns(path=None):
    """Absolute paths from the user's own list. Comments (#) and blank lines are ignored."""
    found = []
    try:
        lines = open(path or EXTRA).read().splitlines()
    except OSError:
        return found
    for line in lines:
        line = line.split("#", 1)[0].strip()
        if line.startswith("/") and ".." not in line.split("/"):
            found.append(("config", line))
    return found[:200]


def watched(patterns=None, extra=None):
    """{path: kind} for every file that matches a pattern now."""
    paths = {}
    for kind, pattern in (patterns if patterns is not None else DEFAULT_PATHS) + (extra if extra is not None else extra_patterns()):
        for path in sorted(glob.glob(pattern)):
            if path not in paths and len(paths) < MAX_FILES:
                paths[path] = kind
    return paths


def fingerprint(path):
    """What we remember about one file, or None if it is not a plain file or a link."""
    try:
        info = os.lstat(path)
    except OSError:
        return None
    mode = stat.S_IMODE(info.st_mode)
    base = {"mode": mode, "uid": info.st_uid, "gid": info.st_gid, "size": info.st_size, "link": "", "sha": ""}
    if stat.S_ISLNK(info.st_mode):
        try:
            base["link"] = os.readlink(path)
        except OSError:
            return {**base, "error": "unreadable"}
        return base
    if not stat.S_ISREG(info.st_mode):
        return None
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            digest.update(handle.read(MAX_HASHED))
    except OSError:
        return {**base, "error": "unreadable"}
    base["sha"] = digest.hexdigest()
    return base


def collect(paths):
    """{path: fingerprint} for the watched paths that exist."""
    result = {}
    for path in paths:
        fp = fingerprint(path)
        if fp is not None:
            result[path] = fp
    return result


def what_changed(before, after):
    parts = []
    if before.get("sha") != after.get("sha") or before.get("link") != after.get("link"):
        parts.append("link target" if after.get("link") or before.get("link") else "contents")
    if before.get("mode") != after.get("mode"):
        parts.append("permissions")
    if (before.get("uid"), before.get("gid")) != (after.get("uid"), after.get("gid")):
        parts.append("owner")
    return parts


def compare(baseline, current, kinds, updated=False):
    """The list of differences between two {path: fingerprint} maps."""
    changes = []
    for path in sorted(set(baseline) | set(current)):
        before, after = baseline.get(path), current.get(path)
        kind = kinds.get(path, "config")
        row = {"path": path, "kind": kind}
        if before is None:
            row.update(state="new", what=["new file"], size=after.get("size", 0))
        elif after is None:
            row.update(state="removed", what=["deleted"], size=before.get("size", 0))
        elif before.get("error") or after.get("error"):
            continue  # cannot read it either now or then: nothing to compare
        else:
            parts = what_changed(before, after)
            if not parts:
                continue
            row.update(state="changed", what=parts, size=after.get("size", 0), size_before=before.get("size", 0))
        if kind == "program" and updated:
            row["update"] = True  # the package manager ran since the baseline: probably an update
        changes.append(row)
    return changes[:MAX_CHANGES], max(0, len(changes) - MAX_CHANGES)


def package_manager_ran_since(moment):
    for path in PACKAGE_DBS:
        try:
            if os.stat(path).st_mtime > moment:
                return True
        except OSError:
            continue
    return False


def dpkg_index(info=None):
    """{path: package} for every file dpkg installed. Built only when something changed."""
    info = info or DPKG_INFO
    index = {}
    for listing in glob.glob(os.path.join(info, "*.list")):
        package = os.path.basename(listing)[:-5]
        try:
            with open(listing, errors="replace") as handle:
                for line in handle:
                    index[line.rstrip("\n")] = package
        except OSError:
            continue
    return index


def package_checksums(package, info=None):
    """{path: md5} from the package's own md5sums file (paths start with '/')."""
    info = info or DPKG_INFO
    sums = {}
    for name in (package + ".md5sums", package.split(":")[0] + ".md5sums"):
        try:
            with open(os.path.join(info, name), errors="replace") as handle:
                for line in handle:
                    digest, _, rel = line.rstrip("\n").partition("  ")
                    if len(digest) == 32 and rel:
                        sums["/" + rel] = digest
            break
        except OSError:
            continue
    return sums


def md5_of(path):
    digest = hashlib.md5(usedforsecurity=False)
    try:
        with open(path, "rb") as handle:
            digest.update(handle.read(MAX_HASHED))
    except OSError:
        return None
    return digest.hexdigest()


def split_package_updates(changes, info=None):
    """Separate changes that exactly match what the distribution package ships (a normal update) from the rest.

    A changed file whose contents equal the checksum its package records is the package's own file, so it is no
    cause for alarm. A file that differs from its package (edited by hand, or tampered with) stays in the list.
    Returns (still_changed, verified_paths). Only content changes of files dpkg owns are considered."""
    if not changes or not os.path.isdir(info or DPKG_INFO):
        return changes, []
    index, sums, kept, verified = dpkg_index(info), {}, [], []
    for row in changes:
        path = row["path"]
        if not isinstance(path, str) or "\0" in path or not isinstance(row.get("what"), list):
            kept.append(row)  # never verify anything odd
            continue
        real = os.path.realpath(path)
        owner = next((index[c] for c in dict.fromkeys((path, real, real.replace("/usr/", "/", 1), "/usr" + real)) if c in index), None)
        if owner is None or row["state"] == "removed" or (row["state"] != "new" and row["what"] != ["contents"]):
            kept.append(row)
            continue
        if owner not in sums:
            sums[owner] = package_checksums(owner, info)
        expected = next((sums[owner][c] for c in dict.fromkeys((path, real, real.replace("/usr/", "/", 1), "/usr" + real)) if c in sums[owner]), None)
        if expected is not None and md5_of(real) == expected:
            verified.append(path)
        else:
            kept.append(row)
    return kept, verified


def read_json(path):
    try:
        with open(path) as handle:
            value = json.load(handle)
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def write_json(path, value, mode):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = path + ".new"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(value, handle)
    os.chmod(temp, mode)
    os.replace(temp, path)


def scan(state=None, accept=False, now=None, patterns=None, extra=None):
    """Compare (or re-save) and write the report. Returns the report."""
    state = state or STATE
    now = int(now if now is not None else time.time())
    kinds = watched(patterns, extra)
    current = collect(kinds)
    baseline_file = os.path.join(state, "baseline.json")
    baseline = read_json(baseline_file)
    report = {"version": 1, "time": now, "checked": len(current), "changes": [], "more": 0, "first": False, "baseline_time": now}
    if baseline is None or accept:
        write_json(baseline_file, {"time": now, "files": current}, 0o600)
        report["first"] = baseline is None
    else:
        report["baseline_time"] = int(baseline.get("time", now))
        old = baseline.get("files") if isinstance(baseline.get("files"), dict) else {}
        changes, report["more"] = compare(old, current, kinds, package_manager_ran_since(report["baseline_time"]))
        report["changes"], verified = split_package_updates(changes)
        report["verified"] = len(verified)
        if verified:  # these now match their package: roll the baseline forward for just those files
            old.update({path: current[path] for path in verified if path in current})
            write_json(baseline_file, {"time": baseline.get("time", now), "files": old}, 0o600)
    write_json(os.path.join(state, "report.json"), report, 0o644)
    return report


def read_report(path=None):
    """The last report, for the dashboard and the alert check. None if there is none yet."""
    report = read_json(path or os.path.join(STATE, "report.json"))
    if report is None or not isinstance(report.get("changes"), list):
        return None
    return report


def main(argv):
    action = argv[1] if len(argv) > 1 else "status"
    if action in ("scan", "accept"):
        if os.geteuid() != 0:
            sys.exit("Run with sudo: it reads files only root can open.")
        report = scan(accept=action == "accept")
        if report["first"]:
            print(f"Baseline saved: {report['checked']} files. Later scans will tell you what changed.")
        elif action == "accept":
            print(f"Accepted. The baseline now matches the {report['checked']} files as they are.")
        else:
            print(f"Checked {report['checked']} files: {len(report['changes'])} changed." if report["changes"]
                  else f"Checked {report['checked']} files: nothing changed.")
        for row in report["changes"]:
            print(f"  {row['state']:<8} {row['path']}  ({', '.join(row['what'])})")
    elif action == "status":
        report = read_report()
        if report is None:
            sys.exit("No scan yet. Run: sudo tuxdeck-integrity scan")
        print(time.strftime("Last scan: %Y-%m-%d %H:%M", time.localtime(report["time"])), f"| {report['checked']} files |",
              f"{len(report['changes'])} changed" if report["changes"] else "nothing changed")
        for row in report["changes"]:
            print(f"  {row['state']:<8} {row['path']}  ({', '.join(row['what'])})")
    elif action == "list":
        for path, kind in watched().items():
            print(f"{kind:<8} {path}")
    else:
        sys.exit("Use: scan | accept | status | list")


if __name__ == "__main__":
    main(sys.argv)
