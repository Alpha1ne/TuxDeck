"""Files and Disk pages: browse, see what uses the space, download, upload, make folders, rename, delete.

This runs inside the bridge, so everything happens as the logged-in user and the operating system's own
permissions apply. It never uses root. Standard library only.

Requests come from the browser as {"fs": {"op": ...}} and answers go back as {"files": {...}}.
"""
import base64
import binascii
import grp
import os
import pwd
import queue
import stat
import threading
import time

CHUNK = 36 * 1024            # raw bytes per message (about 48 KB once encoded)
MAX_DOWNLOAD = 50 * 1024 * 1024
MAX_UPLOAD = 25 * 1024 * 1024
MAX_ENTRIES = 2000
DU_SECONDS = 10              # give up measuring folder sizes after this long and say the result is partial
PART_SUFFIX = ".tuxdeck-part"
STALE_UPLOAD = 120           # forget an upload that has been silent this long (seconds)
MAX_UPLOADS = 3


class FsError(Exception):
    """A problem to show the user. Never holds more than a short sentence."""


def clean_path(text):
    if not isinstance(text, str) or not text or len(text) > 4096 or "\0" in text or not text.startswith("/"):
        raise FsError("That is not a full path.")
    return os.path.normpath(text)


def clean_name(text):
    if (not isinstance(text, str) or not text or text in (".", "..") or "/" in text or "\0" in text
            or len(text.encode("utf-8", "replace")) > 255):
        raise FsError("That is not a usable file name.")
    return text


def explain(error):
    """A short, safe sentence for an OSError."""
    return {13: "Permission denied.", 2: "Not found.", 17: "That name already exists.", 20: "That is not a folder.",
            21: "That is a folder.", 39: "The folder is not empty.", 28: "No space left on the disk.",
            30: "The disk is read only.", 36: "That name is too long."}.get(getattr(error, "errno", 0), "That did not work.")


_names = {}


def owner_name(uid, gid):
    key = (uid, gid)
    if key not in _names:
        try:
            user = pwd.getpwuid(uid).pw_name
        except KeyError:
            user = str(uid)
        try:
            group = grp.getgrgid(gid).gr_name
        except KeyError:
            group = str(gid)
        _names[key] = f"{user}:{group}"
    return _names[key]


def kind_of(mode):
    return "dir" if stat.S_ISDIR(mode) else "link" if stat.S_ISLNK(mode) else "file" if stat.S_ISREG(mode) else "other"


def list_dir(path):
    path = clean_path(path)
    entries, truncated = [], False
    try:
        with os.scandir(path) as scan:
            for entry in scan:
                if len(entries) >= MAX_ENTRIES:
                    truncated = True
                    break
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                kind = kind_of(info.st_mode)
                if kind == "link":
                    try:
                        kind = "dir" if entry.is_dir() else "link"
                    except OSError:
                        pass
                entries.append({"name": entry.name, "type": kind, "size": info.st_size, "time": int(info.st_mtime),
                                "mode": format(stat.S_IMODE(info.st_mode), "04o"), "owner": owner_name(info.st_uid, info.st_gid),
                                "link": stat.S_ISLNK(info.st_mode)})
    except OSError as error:
        raise FsError(explain(error))
    entries.sort(key=lambda e: (e["type"] != "dir", e["name"].lower()))
    return {"op": "list", "path": path, "entries": entries, "truncated": truncated}


def tree_size(path, device, deadline):
    """Disk space (not apparent size) used under `path`, without following links or leaving the disk.
    Returns (bytes, complete)."""
    total, stack = 0, [path]
    while stack:
        if time.monotonic() > deadline:
            return total, False
        try:
            with os.scandir(stack.pop()) as scan:
                for entry in scan:
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    total += info.st_blocks * 512
                    if stat.S_ISDIR(info.st_mode) and info.st_dev == device:
                        stack.append(entry.path)
        except OSError:
            continue
    return total, True


def disk_use(path):
    path = clean_path(path)
    try:
        here = os.lstat(path)
        if not stat.S_ISDIR(here.st_mode):
            raise FsError("That is not a folder.")
        deadline = time.monotonic() + DU_SECONDS
        entries, partial, total = [], False, 0
        with os.scandir(path) as scan:
            children = list(scan)[:MAX_ENTRIES]
        for entry in children:
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            size, complete = info.st_blocks * 512, True
            if stat.S_ISDIR(info.st_mode) and info.st_dev == here.st_dev:
                size, complete = tree_size(entry.path, here.st_dev, deadline)
                size += info.st_blocks * 512
            elif stat.S_ISDIR(info.st_mode):
                entries.append({"name": entry.name, "type": "mount", "size": 0, "partial": False})
                continue
            partial = partial or not complete
            total += size
            entries.append({"name": entry.name, "type": kind_of(info.st_mode), "size": size, "partial": not complete})
        usage = os.statvfs(path)
    except OSError as error:
        raise FsError(explain(error))
    entries.sort(key=lambda e: -e["size"])
    return {"op": "du", "path": path, "entries": entries[:200], "total": total, "partial": partial,
            "disk": {"total": usage.f_blocks * usage.f_frsize, "free": usage.f_bavail * usage.f_frsize}}


class Files(threading.Thread):
    """One background thread does all file work, so a slow folder never stalls the live readings."""

    def __init__(self, emit):
        super().__init__(daemon=True)
        self.emit, self.jobs, self.uploads = emit, queue.Queue(maxsize=200), {}
        self.home = os.path.expanduser("~")

    def submit(self, request):
        """Called from the bridge's main loop; never blocks."""
        if isinstance(request, dict):
            try:
                self.jobs.put_nowait(request)
            except queue.Full:
                self.emit({"files": {"op": request.get("op"), "error": "Too many requests at once."}})

    def run(self):
        while True:
            request = self.jobs.get()
            op = request.get("op")
            try:
                answer = self.handle(op, request)
            except FsError as error:
                answer = {"op": op, "error": str(error), "id": request.get("id")}
            except OSError as error:
                answer = {"op": op, "error": explain(error), "id": request.get("id")}
            except Exception:
                answer = {"op": op, "error": "That did not work.", "id": request.get("id")}
            if answer:
                try:
                    self.emit({"files": answer})
                except OSError:
                    return  # the browser has gone

    def handle(self, op, request):
        if op == "list":
            return list_dir(request.get("path") or self.home)
        if op == "du":
            return disk_use(request.get("path") or "/")
        if op == "mkdir":
            parent, name = clean_path(request.get("path")), clean_name(request.get("name"))
            os.mkdir(os.path.join(parent, name), 0o755)
            return {"op": "changed", "path": parent}
        if op == "rename":
            old = clean_path(request.get("path"))
            new = os.path.join(os.path.dirname(old), clean_name(request.get("name")))
            self.not_special(old)
            if os.path.lexists(new):
                raise FsError("That name already exists.")
            os.rename(old, new)
            return {"op": "changed", "path": os.path.dirname(old)}
        if op == "delete":
            path = clean_path(request.get("path"))
            self.not_special(path)
            if stat.S_ISDIR(os.lstat(path).st_mode):
                os.rmdir(path)  # only empty folders; anything bigger is a job for the terminal
            else:
                os.unlink(path)
            return {"op": "changed", "path": os.path.dirname(path)}
        if op == "get":
            return self.download(request)
        if op == "put":
            return self.upload(request)
        if op == "cancel":
            self.drop(request.get("id"))
            return None
        raise FsError("Unknown request.")

    def not_special(self, path):
        if path == "/" or path == os.path.normpath(self.home):
            raise FsError("That folder is protected here.")

    def download(self, request):
        path = clean_path(request.get("path"))
        ident = str(request.get("id", ""))[:40]
        # O_NONBLOCK so that a named pipe cannot make open() wait forever; only normal files are read
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(descriptor, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise FsError("Only normal files can be downloaded.")
            if info.st_size > MAX_DOWNLOAD:
                raise FsError(f"Files over {MAX_DOWNLOAD // 1024 // 1024} MB cannot be downloaded here.")
            seq, sent = 0, 0
            while True:
                block = handle.read(CHUNK)
                sent += len(block)
                last = not block or sent >= info.st_size
                self.emit({"files": {"op": "chunk", "id": ident, "seq": seq, "last": last, "name": os.path.basename(path),
                                     "size": info.st_size, "data": base64.b64encode(block).decode()}})
                seq += 1
                if last:
                    return None

    def drop(self, ident):
        job = self.uploads.pop(ident, None)
        if job:
            try:
                job["handle"].close()
                os.unlink(job["tmp"])
            except OSError:
                pass

    def upload(self, request):
        ident = str(request.get("id", ""))[:40]
        if not ident:
            raise FsError("Missing upload id.")
        now = time.monotonic()
        for old, job in list(self.uploads.items()):
            if now - job["seen"] > STALE_UPLOAD:
                self.drop(old)
        try:
            seq = int(request.get("seq"))
            block = base64.b64decode(str(request.get("data", "")), validate=True)
        except (TypeError, ValueError, binascii.Error):
            self.drop(ident)
            raise FsError("Bad upload data.")
        job = self.uploads.get(ident)
        try:
            if seq == 0 and job is None:
                if len(self.uploads) >= MAX_UPLOADS:
                    raise FsError("Too many uploads at once.")
                folder, name = clean_path(request.get("dir")), clean_name(request.get("name"))
                final = os.path.join(folder, name)
                if os.path.lexists(final) and not request.get("overwrite"):
                    raise FsError("A file with that name is already there.")
                tmp = os.path.join(folder, "." + name[:200] + "." + ident[:8] + PART_SUFFIX)
                descriptor = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o666)
                job = self.uploads[ident] = {"handle": os.fdopen(descriptor, "wb"), "tmp": tmp, "final": final,
                                             "size": 0, "next": 0, "seen": now, "overwrite": bool(request.get("overwrite"))}
            if job is None or seq != job["next"]:
                raise FsError("The upload got out of order. Try again.")
            job["size"] += len(block)
            if job["size"] > MAX_UPLOAD:
                raise FsError(f"Files over {MAX_UPLOAD // 1024 // 1024} MB cannot be uploaded here.")
            job["handle"].write(block)
            job["next"], job["seen"] = seq + 1, now
            done = bool(request.get("last"))
            if done:
                job["handle"].close()
                if job["overwrite"]:
                    os.replace(job["tmp"], job["final"])
                else:
                    os.link(job["tmp"], job["final"])  # fails rather than replace a file that appeared meanwhile
                    os.unlink(job["tmp"])
                del self.uploads[ident]
            return {"op": "put", "id": ident, "seq": seq, "ok": True, "done": done, "path": os.path.dirname(job["final"])}
        except (FsError, OSError):
            self.drop(ident)
            raise
