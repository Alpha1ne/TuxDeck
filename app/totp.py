"""Two-factor login (TOTP, RFC 6238) for TuxDeck. Standard library only.

Used by the root login helper (session.py). Each account that turns it on has one small file in
/etc/tuxdeck/2fa/<uid>.json (root only) holding its secret, the hashes of its unused backup codes, the last
code step that was accepted (so a code cannot be used twice) and a counter that locks guessing.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import time
import urllib.parse

DIR = os.environ.get("TUXDECK_2FA_DIR", "/etc/tuxdeck/2fa")
PERIOD, DIGITS = 30, 6
WINDOW = 1                  # accept the code from one step before or after (clock drift)
MAX_WRONG = 5               # wrong codes in a row before the account is locked
LOCK_SECONDS = 15 * 60
PENDING_SECONDS = 15 * 60   # how long a half-finished setup is kept
BACKUP_COUNT = 8
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def hotp(secret, counter, digits=DIGITS):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 15
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10 ** digits).zfill(digits)


def check_code(secret, code, now, last_step=0):
    """The step number the code belongs to, or None. A step already used (or older) is refused."""
    code = "".join(c for c in str(code) if c.isdigit())
    if len(code) != DIGITS:
        return None
    step = int(now // PERIOD)
    found = None
    for candidate in range(step - WINDOW, step + WINDOW + 1):  # always try all, so timing says nothing
        if hmac.compare_digest(hotp(secret, candidate), code) and candidate > last_step:
            found = candidate
    return found


def otpauth_uri(user, host, secret):
    label = urllib.parse.quote(f"TuxDeck:{user}@{host}", safe="@")
    return (f"otpauth://totp/{label}?secret={secret}&issuer=TuxDeck&algorithm=SHA1&digits={DIGITS}&period={PERIOD}")


def new_backup_codes():
    codes = []
    for _ in range(BACKUP_COUNT):
        raw = "".join(secrets.choice(ALPHABET) for _ in range(10))
        codes.append(f"{raw[:5]}-{raw[5:]}")
    return codes


def backup_hash(code):
    cleaned = "".join(c for c in str(code).lower() if c.isalnum())
    return hashlib.sha256(cleaned.encode()).hexdigest()


# ---- storage

def path_for(uid, folder=None):
    return os.path.join(folder or DIR, f"{int(uid)}.json")


def load(uid, folder=None):
    try:
        with open(path_for(uid, folder)) as handle:
            record = json.load(handle)
        return record if isinstance(record, dict) else {"broken": True}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return {"broken": True}  # a file is there but unreadable: never treat that as "two-factor is off"


def save(uid, record, folder=None):
    folder = folder or DIR
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = path_for(uid, folder)
    temp = path + ".new"
    descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        json.dump(record, handle)
    os.replace(temp, path)


def remove(uid, folder=None):
    try:
        os.unlink(path_for(uid, folder))
    except OSError:
        pass


def enabled(uid, folder=None):
    record = load(uid, folder)
    return bool(record.get("secret") or record.get("broken"))


# ---- decisions

def verify_second_factor(record, code, now):
    """Check a code or backup code against an enabled record. Returns (result, new_record) where result is
    "ok", "wrong" or "locked". The caller saves new_record."""
    record = dict(record)
    if record.get("locked_until", 0) > now:
        return "locked", record
    step = check_code(record["secret"], code, now, record.get("last_step", 0))
    if step is not None:
        record.update(last_step=step, wrong=0)
        return "ok", record
    wanted = backup_hash(code)
    left = list(record.get("backup", []))
    for stored in left:
        if hmac.compare_digest(stored, wanted):
            left.remove(stored)
            record.update(backup=left, wrong=0)
            return "ok", record
    record["wrong"] = record.get("wrong", 0) + 1
    if record["wrong"] >= MAX_WRONG:
        record.update(wrong=0, locked_until=now + LOCK_SECONDS)
        return "locked", record
    return "wrong", record


def login_gate(uid, code, now=None, folder=None):
    """What to do at login after the password was right: "ok", "need_code", "wrong" or "locked"."""
    now = time.time() if now is None else now
    record = load(uid, folder)
    if record.get("broken"):
        return "broken"
    if not record.get("secret"):
        return "ok"
    if not code:
        return "locked" if record.get("locked_until", 0) > now else "need_code"
    result, record = verify_second_factor(record, code, now)
    save(uid, record, folder)
    return result


def run_operation(uid, user, host, op, code, now=None, folder=None):
    """The 2FA settings requests (the password has already been checked). Returns a reply dict."""
    now = time.time() if now is None else now
    record = load(uid, folder)
    if record.get("broken"):
        return {"error": "The two-factor settings for this account are damaged. Ask whoever runs the server to run: sudo tuxdeck-2fa reset " + user}
    on = bool(record.get("secret"))
    if op == "status":
        return {"ok": True, "enabled": on}
    if op == "begin":
        if on:
            return {"error": "Two-factor login is already on. Turn it off first to set it up again."}
        secret = new_secret()
        save(uid, {"pending": secret, "pending_at": now}, folder)
        return {"ok": True, "secret": secret, "uri": otpauth_uri(user, host, secret)}
    if op == "confirm":
        pending = record.get("pending")
        if on or not pending or now - record.get("pending_at", 0) > PENDING_SECONDS:
            return {"error": "That setup expired. Start again."}
        if check_code(pending, code, now) is None:
            return {"error": "That code is not right. Check the app and the time on your phone, then try again."}
        codes = new_backup_codes()
        save(uid, {"secret": pending, "backup": [backup_hash(c) for c in codes], "last_step": int(now // PERIOD),
                   "wrong": 0, "created": int(now)}, folder)
        return {"ok": True, "enabled": True, "backup_codes": codes}
    if op == "disable":
        if not on:
            return {"ok": True, "enabled": False}
        result, record = verify_second_factor(record, code, now)
        save(uid, record, folder)
        if result != "ok":
            return {"error": "Too many wrong codes. Wait 15 minutes." if result == "locked" else "That code is not right."}
        remove(uid, folder)
        return {"ok": True, "enabled": False}
    return {"error": "Unknown request."}
