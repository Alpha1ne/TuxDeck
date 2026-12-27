"""Search the system journal for the Logs page. Runs inside the bridge, as the logged-in user, so it can
only find what that account may read. Standard library only.

A request is {"text": "failed password -cron", "level": "warning", "unit": "ssh.service", "since": "24h", "id": 3}:
  text   words that must all appear (any case); a word starting with "-" must not appear. Up to 8 words.
  level  the least serious level to show: emerg alert crit err warning notice info debug (default warning)
  unit   one systemd unit (letters, digits and : _ . @ - only), or empty for all
  since  1h 6h 24h 7d 30d
"""
import json
import re
import subprocess
import time

LEVELS = ["emerg", "alert", "crit", "err", "warning", "notice", "info", "debug"]
RANGES = {"1h": 3600, "6h": 6 * 3600, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}
UNIT = re.compile(r"^[A-Za-z0-9:_.@-]{1,80}\Z")
SCAN_LIMIT = 20000       # most journal entries read for one search
SHOW_LIMIT = 300         # most matches sent back
MESSAGE_LIMIT = 600      # characters kept per message
TIMEOUT = 15
MAX_WORDS = 8


def parse_words(text):
    """(must, must_not): lower-case words. Quotes are not supported; words are split on spaces."""
    must, must_not = [], []
    for word in str(text or "").lower().split()[:MAX_WORDS]:
        if word.startswith("-") and len(word) > 1:
            must_not.append(word[1:][:60])
        else:
            must.append(word[:60])
    return must, must_not


def matches(message, must, must_not):
    low = message.lower()
    return all(w in low for w in must) and not any(w in low for w in must_not)


def clean_request(request):
    """The safe form of a request, or an error text."""
    if not isinstance(request, dict):
        return None, "Bad request."
    level = request.get("level", "warning")
    if not isinstance(level, str) or level not in LEVELS:
        return None, "Unknown level."
    since = request.get("since", "24h")
    if not isinstance(since, str) or since not in RANGES:
        return None, "Unknown time range."
    unit = str(request.get("unit") or "").strip()
    if unit and not UNIT.match(unit):
        return None, "That is not a unit name."
    if unit.startswith("-"):
        return None, "That is not a unit name."
    if unit and "." not in unit:
        unit += ".service"
    return {"text": str(request.get("text") or "")[:200], "level": level, "since": since, "unit": unit}, ""


def entry(raw):
    """One compact row from a journal JSON line, or None."""
    try:
        row = json.loads(raw)
    except ValueError:
        return None
    message = row.get("MESSAGE")
    if isinstance(message, list):  # binary messages arrive as byte lists
        message = bytes(b & 255 for b in message).decode(errors="replace")
    if not isinstance(message, str):
        return None
    try:
        when = int(row.get("__REALTIME_TIMESTAMP", "0")) // 1000000
        level = int(row.get("PRIORITY", "6"))
    except (TypeError, ValueError):
        return None
    unit = row.get("_SYSTEMD_UNIT") or row.get("SYSLOG_IDENTIFIER") or ""
    return {"t": when, "p": min(max(level, 0), 7), "u": str(unit)[:80], "m": message[:MESSAGE_LIMIT]}


def search(request, readable=True, runner=None, now=None):
    """Run one search. `runner(command)` returns the journal's text lines (tests replace it)."""
    clean, problem = clean_request(request)
    result = {"id": request.get("id") if isinstance(request, dict) else None, "entries": [], "scanned": 0,
              "truncated": False, "error": problem}
    if problem:
        return result
    if not readable:
        result["error"] = "This account cannot read the system journal. Add it to the systemd-journal group, then log in again."
        return result
    command = ["journalctl", "-q", "--no-pager", "-o", "json", "-r", "-n", str(SCAN_LIMIT),
               "--output-fields=MESSAGE,PRIORITY,SYSLOG_IDENTIFIER,_SYSTEMD_UNIT",
               "-p", str(LEVELS.index(clean["level"])), "--since", f"{RANGES[clean['since']]} seconds ago"]
    if clean["unit"]:
        command += ["-u", clean["unit"]]
    must, must_not = parse_words(clean["text"])
    try:
        lines = (runner or run_journal)(command)
    except (OSError, subprocess.TimeoutExpired):
        result["error"] = "The journal took too long. Try a shorter time range or a unit."
        return result
    for raw in lines:
        row = entry(raw)
        if row is None:
            continue
        result["scanned"] += 1
        if matches(row["m"], must, must_not):
            if len(result["entries"]) >= SHOW_LIMIT:
                result["truncated"] = True
                break
            result["entries"].append(row)
    if result["scanned"] >= SCAN_LIMIT:
        result["truncated"] = True
    return result


def run_journal(command):
    done = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=TIMEOUT)
    return done.stdout.splitlines()
