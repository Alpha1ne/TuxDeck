#!/usr/bin/python3
"""TuxDeck alerts: tells you on Telegram and/or email when something needs attention.

    tuxdeck-alerts setup     ask for the details (secrets are typed hidden), then turn alerts on
    tuxdeck-alerts test      send a test message
    tuxdeck-alerts status    show what is set up
    tuxdeck-alerts watch     choose services to watch and a disk-full level (see below)
    tuxdeck-alerts disable   turn alerts off
    tuxdeck-alerts           check once (the systemd timer does this every minute)

It looks for: repeated failed SSH logins, an SSH login that worked after many failures, a
listening port seen for the first time, failed sudo attempts, and (if you ask) a service that
stops or a disk that is getting full:

    sudo tuxdeck-alerts watch add nginx      tell me when nginx stops (and when it is back)
    sudo tuxdeck-alerts watch remove nginx
    sudo tuxdeck-alerts watch disk 90        tell me when the / disk is over 90% full ("off" to stop)
    sudo tuxdeck-alerts watch list
 It runs as its own user, reads
only the system journal, and keeps its settings in /etc/tuxdeck/alerts.conf (readable only by
root and that user). Standard library only.
"""
import configparser
import copy
import getpass
import grp
import importlib.util
import json
import os
import re
import shutil
import smtplib
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from email.message import EmailMessage

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.environ.get("TUXDECK_ALERTS_CONFIG", "/etc/tuxdeck/alerts.conf")
STATE = os.environ.get("TUXDECK_ALERTS_STATE", "/var/lib/tuxdeck-alerts/state.json")
GROUP = "tuxdeck-alerts"
COOLDOWN = 6 * 3600     # remind about a still-active attacker every 6 hours
MAX_LINES = 15          # lines in one message; the rest are counted
KINDS = ("brute_force", "login_after_failures", "new_port", "failed_sudo", "file_changes")
INTEGRITY_REPORT = os.environ.get("TUXDECK_INTEGRITY_REPORT", "/var/lib/tuxdeck-integrity/report.json")
SENSITIVE_FILES = re.compile(r"/(passwd|shadow|gshadow|group|sudoers(\.d/.*)?|authorized_keys|sshd_config(\.d/.*)?|ld\.so\.preload)$")
SERVICE_NAME = re.compile(r"^[A-Za-z0-9:_.@-]{1,80}\Z")
MAX_WATCHED = 30


class AlertError(Exception):
    """A message could not be sent. Never contains a token or password."""


def load_bridge():
    """Reuse the bridge's log reading, by path (this program runs with python -I)."""
    spec = importlib.util.spec_from_file_location("tuxdeck_bridge", os.path.join(HERE, "bridge.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def clean(text, length=40):
    """Addresses and host names: keep only plain printable characters."""
    return re.sub(r"[^\x20-\x7e]", "?", str(text))[:length]


def clean_name(text, length=20):
    """Usernames come from whoever connects. Letters, digits, dot, dash and underscore only, so a
    name can never look like a link, a command or a fake sentence in a message."""
    return re.sub(r"[^A-Za-z0-9._-]", "?", str(text))[:length]


# ---------------------------------------------------------------- settings

def read_config(path=None):
    parser = configparser.RawConfigParser()  # raw: passwords may contain %
    parser.optionxform = str
    if not parser.read(path or CONFIG):
        return None
    return parser


def settings_from(parser):
    section = parser["alerts"] if parser.has_section("alerts") else {}
    return {kind: str(section.get(kind, "yes")).strip().lower() in ("yes", "true", "1", "on") for kind in KINDS}


def clean_service(text):
    """A unit name without the .service ending, or None if it is not a plain name."""
    name = str(text).strip()
    name = name[:-len(".service")] if name.endswith(".service") else name
    return name if SERVICE_NAME.match(name) and not name.startswith("-") else None


def watch_from(parser):
    """The [watch] section: {"services": [names], "disk": percent or 0}."""
    section = parser["watch"] if parser is not None and parser.has_section("watch") else {}
    names = [clean_service(n) for n in str(section.get("services", "")).replace(",", " ").split()]
    try:
        disk = int(str(section.get("disk_percent", "0")).strip() or 0)
    except ValueError:
        disk = 0
    return {"services": [n for n in dict.fromkeys(names) if n][:MAX_WATCHED], "disk": disk if 1 <= disk <= 99 else 0}


def write_config(data, path=None, group=GROUP):
    """Write the settings file so that only root and the alerts user can read it."""
    path = path or CONFIG
    parser = configparser.RawConfigParser()
    parser.optionxform = str
    for section, values in data.items():
        parser[section] = values
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = path + ".new"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o640)  # the secrets are only written after the file is locked down
        with os.fdopen(fd, "w") as handle:
            parser.write(handle)
        try:
            os.chown(temp, 0, grp.getgrnam(group).gr_gid)
        except (KeyError, PermissionError):
            pass
        os.replace(temp, path)
    except BaseException:
        if os.path.exists(temp):
            os.unlink(temp)
        raise


def load_state(path=None):
    try:
        with open(path or STATE) as handle:
            state = json.load(handle)
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state, path=None):
    path = path or STATE
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = path + ".new"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(state, handle)
    os.replace(temp, path)


# ---------------------------------------------------------------- sending

def describe(error):
    if isinstance(error, urllib.error.HTTPError):
        try:
            reason = json.loads(error.read()).get("description", "")
        except (ValueError, OSError, AttributeError):
            reason = ""
        return f"HTTP {error.code} {clean(reason, 100)}".strip()
    if isinstance(error, urllib.error.URLError):
        return f"network error ({clean(error.reason, 100)})"
    return type(error).__name__


def telegram_call(token, method, payload, base="https://api.telegram.org"):
    request = urllib.request.Request(f"{base}/bot{token}/{method}", data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as answer:
            return json.loads(answer.read())
    except Exception as error:  # the URL holds the token, so only a short description goes on
        raise AlertError("Telegram: " + describe(error)) from None


def send_telegram(section, text):
    telegram_call(section["token"], "sendMessage", {"chat_id": section["chat_id"], "text": text[:4000]},
                  section.get("api_url", "https://api.telegram.org").rstrip("/"))


def send_email(section, subject, text):
    message = EmailMessage()
    message["Subject"], message["From"], message["To"] = subject, section["sender"], section["to"]
    message.set_content(text)
    security = section.get("security", "starttls").lower()
    if security not in ("starttls", "ssl", "none"):  # never fall back to plain text because of a typo
        raise AlertError("Email: connection security must be starttls, ssl or none.")
    port = int(section.get("port", 465 if security == "ssl" else 587))
    context = ssl.create_default_context()
    try:
        if security == "ssl":
            server = smtplib.SMTP_SSL(section["host"], port, timeout=20, context=context)
        else:
            server = smtplib.SMTP(section["host"], port, timeout=20)
        with server:
            server.ehlo()
            if security == "starttls":
                server.starttls(context=context)
                server.ehlo()
            if section.get("user"):
                server.login(section["user"], section.get("password", ""))
            server.send_message(message)
    except (OSError, smtplib.SMTPException) as error:
        raise AlertError(f"Email: {type(error).__name__} {clean(error, 120)}") from None


def notify(parser, subject, text):
    """Send to every set-up channel. Returns {channel: None or an error message}."""
    results = {}
    for name, send in (("telegram", lambda s: send_telegram(s, f"{subject}\n\n{text}")),
                       ("email", lambda s: send_email(s, subject, text))):
        if parser.has_section(name):
            try:
                send(parser[name])
                results[name] = None
            except AlertError as error:
                results[name] = str(error)
            except (KeyError, ValueError) as error:
                results[name] = f"{name} settings are incomplete ({type(error).__name__})"
    return results


# ---------------------------------------------------------------- what to alert about

def find_events(now, state, ssh, ports, sudo, settings, service_states=None, disks=None, integrity=None):
    """Decide what is new. Pure function: returns (events, new_state), where each event is
    (severity, text). `sudo` is (names of users with failed attempts, newest timestamp) or None.
    `service_states` is {name: (load_state, active_state)} for watched services and `disks` is
    [(path, percent_used, free_text, limit)] for disks over their limit."""
    state = copy.deepcopy(state)
    sent = {key: when for key, when in state.get("sent", {}).items() if now - when < 2 * 86400}
    events = []

    def once(key, cooldown, severity, text):
        if now - sent.get(key, 0) >= cooldown:
            sent[key] = now
            events.append((severity, text))

    watching_ssh = settings["brute_force"] or settings["login_after_failures"]
    if watching_ssh and ssh is None:
        once("journal", 86400, "warning", "TuxDeck cannot read the system journal, so it cannot watch SSH logins. "
             "Add the alerts user to the systemd-journal group.")
    elif watching_ssh:
        for row in ssh.get("sources", []):
            ip, attempts = clean(row["ip"]), row["attempts"]
            users = ", ".join(clean_name(u) for u in row.get("users", [])[:5])
            if row.get("then_success") and settings["login_after_failures"]:
                who = next((clean_name(s["user"]) for s in ssh.get("successes", []) if s["ip"] == row["ip"]), "?")
                once(f"compromise:{ip}", 86400, "critical",
                     f"{ip} logged in over SSH as {who} after {attempts} failed attempts. Possible break-in: "
                     "check this account now.")
            elif row.get("brute") and settings["brute_force"]:
                once(f"brute:{ip}", COOLDOWN, "warning",
                     f"SSH brute force: {ip} failed {attempts} times in 24 hours (names tried: {users}).")

    if settings["new_port"] and ports is not None:
        current = {(p["port"], p["protocol"]): p for p in ports}
        known = state.get("ports")
        if known is None:  # first run: remember what is open, say nothing
            known = [list(key) for key in current]
        else:
            seen = {tuple(key) for key in known}
            for key, p in sorted(current.items()):
                if key not in seen:
                    where = "reachable from the network" if p["scope"] == "network" else "this server only"
                    events.append(("warning", f"New listening port {key[0]}/{key[1]} on "
                                   f"{', '.join(clean(a, 45) for a in p['addresses'])} ({where})."))
                    known.append(list(key))
        state["ports"] = sorted(known)

    if sudo is not None:
        users, newest = sudo
        state["sudo_ts"] = max(newest, state.get("sudo_ts", 0))
        if users and settings["failed_sudo"]:
            names = ", ".join(sorted({clean_name(u) for u in users}))
            events.append(("warning", f"{len(users)} failed sudo attempt(s) by: {names}."))

    for name, (load, active) in sorted((service_states or {}).items()):
        key = f"svc:{name}"
        if active in ("activating", "deactivating", "reloading"):
            continue  # a restart in progress: wait for it to settle
        if load == "not-found":
            once(key, 86400, "warning", f"Watched service {clean(name)} does not exist on this server. "
                 "Check the name, or run: sudo tuxdeck-alerts watch remove " + clean(name))
        elif active == "active":
            if key in sent and sent[key] > 0:
                events.append(("warning", f"Service {clean(name)} is running again."))
            sent.pop(key, None)
            state.setdefault("services_up", [])
            if name not in state["services_up"]:
                state["services_up"].append(name)
        else:
            once(key, COOLDOWN, "critical", f"Service {clean(name)} is {clean(active)}"
                 + (" (it was running before)." if name in state.get("services_up", []) else "."))
    for path, percent, free, limit in (disks or []):
        once(f"disk:{path}", 86400, "warning", f"Disk {clean(path)} is {percent}% full ({clean(free)} free, limit {limit}%).")

    listed = integrity.get("changes") if isinstance(integrity, dict) else None
    changes = [c for c in listed if isinstance(c, dict) and isinstance(c.get("path"), str)] if isinstance(listed, list) else []
    if settings.get("file_changes") and changes:
        digest = "|".join(sorted(f"{c['path']}:{c.get('state')}:{','.join(map(str, c.get('what', [])))}" for c in changes))
        names = ", ".join(f"{clean(c['path'], 70)} ({clean(', '.join(map(str, c.get('what', []))), 40)})" for c in changes[:5])
        more = f" and {len(changes) - 5} more" if len(changes) > 5 else ""
        sensitive = any(SENSITIVE_FILES.search(c["path"]) and not c.get("update") for c in changes)
        once("fim:" + str(hash_text(digest)), 86400, "critical" if sensitive else "warning",
             f"File integrity: {len(changes)} watched file(s) changed: {names}{more}. Review them on the Security page; "
             "if you made the change, press Accept changes there.")

    state["sent"], state["last_run"] = sent, now
    return events, state


def hash_text(text):
    """A short stable number for a string (Python's own hash() changes on every start)."""
    import hashlib
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def read_integrity(path=None):
    """The file integrity report, or None if there is none (the watch has not run yet)."""
    try:
        with open(path or INTEGRITY_REPORT) as handle:
            report = json.load(handle)
        return report if isinstance(report, dict) else None
    except (OSError, ValueError):
        return None


def format_message(host, events):
    """One message for everything found this minute."""
    critical = any(severity == "critical" for severity, _ in events)
    subject = f"[TuxDeck] {'CRITICAL' if critical else 'Alert'} on {clean(host)}"
    # Most important first, and SSH brute force last and squeezed: a flood of attackers must never
    # push a new open port or a failed sudo out of the message (they are marked as reported).
    brute = [e for e in events if e[1].startswith("SSH brute force")]
    urgent = [e for e in events if e[0] == "critical"]
    other = [e for e in events if e not in brute and e not in urgent]
    if len(brute) > 5:
        brute = brute[:5] + [("warning", f"SSH brute force from {len(brute) - 5} more addresses (see the Security page).")]
    lines = [f"{'CRITICAL' if severity == 'critical' else 'Warning'}: {text}" for severity, text in urgent + other + brute]
    if len(lines) > MAX_LINES:
        lines = lines[:MAX_LINES] + [f"...and {len(lines) - MAX_LINES} more."]
    return subject, "\n".join(lines)


def read_sudo_failures(bridge, since_us):
    """Failed sudo attempts logged after `since_us`. Returns (users, newest timestamp) or None."""
    if not bridge.can_read_journal():
        return None
    # _EXE cannot be forged by an ordinary user, unlike a process name.
    lines = bridge.run(["journalctl", "-q", "--no-pager", "-o", "json", "--output-fields=MESSAGE",
                        "--since", f"@{since_us // 1000000}", "_EXE=/usr/bin/sudo"], timeout=30)
    users, newest = [], since_us
    for line in lines:
        try:
            entry = json.loads(line)
            stamp, message = int(entry["__REALTIME_TIMESTAMP"]), entry["MESSAGE"]
        except (ValueError, KeyError, TypeError):
            continue
        if stamp <= since_us or not isinstance(message, str):
            continue
        newest = max(newest, stamp)
        if "authentication failure" in message or "NOT in sudoers" in message:
            match = re.search(r"(?<![a-z])user=(\S+)", message) or re.match(r"(\S+) : ", message)
            users.append(match.group(1) if match else "?")
    return users, newest


def service_state(bridge, name):
    """(LoadState, ActiveState) from systemd. Needs no privileges."""
    values = {}
    for line in bridge.run(["systemctl", "show", f"{name}.service", "-p", "LoadState", "-p", "ActiveState"]):
        key, _, value = line.partition("=")
        values[key] = value.strip()
    return values.get("LoadState", "unknown"), values.get("ActiveState", "unknown")


def full_disks(limit, path="/"):
    """[(path, percent used, free as text, limit)] when the disk is over the limit."""
    if not limit:
        return []
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return []
    percent = round(usage.used * 100 / usage.total) if usage.total else 0
    free = f"{usage.free / 1024 ** 3:.1f} GB"
    return [(path, percent, free, limit)] if percent >= limit else []


def run_once():
    parser = read_config()
    if parser is None:
        print("Alerts are not set up. Run: sudo tuxdeck-alerts setup")
        return 0
    settings = settings_from(parser)
    bridge, state, now = load_bridge(), load_state(), time.time()
    ssh = bridge.ssh_activity(1) if (settings["brute_force"] or settings["login_after_failures"]) else None
    ports = bridge.ports() if settings["new_port"] else None
    sudo = None
    if settings["failed_sudo"]:
        since = state.get("sudo_ts") or int(now * 1000000)  # first run: only look forward
        sudo = read_sudo_failures(bridge, since)
        if sudo is None and not state.get("sudo_ts"):
            sudo = ([], since)
    watch = watch_from(parser)
    states = {name: service_state(bridge, name) for name in watch["services"]}
    events, new_state = find_events(now, state, ssh, ports, sudo, settings, states, full_disks(watch["disk"]),
                                  read_integrity() if settings["file_changes"] else None)
    if events:
        subject, text = format_message(socket.gethostname(), events)
        results = notify(parser, subject, text)
        for channel, error in results.items():
            if error:
                print(f"Could not send by {channel}: {error}", file=sys.stderr)
        if not any(error is None for error in results.values()):
            return 1  # nothing was delivered, so keep the old state and try again next minute
        print(f"Sent {len(events)} alert(s) by {', '.join(c for c, e in results.items() if e is None)}.")
    save_state(new_state)
    return 0


# ---------------------------------------------------------------- command line

def ask(prompt, default=None, secret=False):
    label = f"{prompt} [{default}]: " if default else f"{prompt}: "
    value = (getpass.getpass(label) if secret else input(label)).strip()  # secrets are not shown
    return value or default or ""


def yes(prompt, default=True):
    answer = input(f"{prompt} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
    return default if not answer else answer.startswith("y")


def find_telegram_chat(token, base="https://api.telegram.org"):
    try:
        for update in reversed(telegram_call(token, "getUpdates", {}, base).get("result", [])):
            chat = (update.get("message") or {}).get("chat") or {}
            if "id" in chat:
                return str(chat["id"]), clean(chat.get("first_name") or chat.get("title") or "", 30)
    except AlertError:
        pass
    return None, ""


def setup():
    if os.geteuid() != 0:
        sys.exit("Run with sudo: sudo tuxdeck-alerts setup")
    print("TuxDeck alerts. Nothing you type for a token or password is shown.\n")
    data = {}
    if yes("Send alerts to Telegram?"):
        print("\n1. In Telegram, message @BotFather, send /newbot and follow the steps.\n"
              "2. Copy the token it gives you (paste it below; it stays hidden).\n"
              "3. Open a chat with your new bot and send it any message, for example: hi\n")
        token = ask("Bot token", secret=True)
        chat, name = find_telegram_chat(token)
        if chat and yes(f"Found chat {chat} {('(' + name + ') ') if name else ''}- use it?"):
            data["telegram"] = {"token": token, "chat_id": chat}
        else:
            data["telegram"] = {"token": token, "chat_id": ask("Chat ID")}
    if yes("Send alerts by email?", default=not data):
        security = ""
        while security not in ("starttls", "ssl", "none"):
            security = ask("Connection security (starttls, ssl or none)", "starttls").lower()
        data["email"] = {"host": ask("SMTP server"), "port": ask("Port", "465" if security == "ssl" else "587"),
                         "security": security, "user": ask("SMTP username (blank if none)"),
                         "sender": ask("Send from (address)"), "to": ask("Send to (address)")}
        if data["email"]["user"]:
            data["email"]["password"] = ask("SMTP password", secret=True)
    if not data:
        sys.exit("No channel chosen. Nothing changed.")
    print("\nWhat should it tell you about?")
    data["alerts"] = {kind: "yes" if yes(f"  {label}") else "no" for kind, label in (
        ("brute_force", "Repeated failed SSH logins from one address"),
        ("login_after_failures", "An SSH login that worked after many failures"),
        ("new_port", "A new listening port"),
        ("failed_sudo", "Failed sudo attempts"),
        ("file_changes", "Changes to important files (passwords, sudo, SSH keys, cron)"))}
    old = read_config()
    if old is not None and old.has_section("watch"):
        data["watch"] = dict(old["watch"])  # keep the services and disk limit chosen earlier
    write_config(data)
    print("\nSaved (readable only by root and the alerts service). Sending a test message...")
    if not send_test():
        sys.exit("The test failed, so alerts were not turned on. Fix the details and run setup again.")
    result = subprocess.run(["systemctl", "enable", "--now", "tuxdeck-alerts.timer"], capture_output=True, text=True)
    print("Alerts are on. Checking every minute." if result.returncode == 0
          else "Saved, but the timer could not start: " + clean(result.stderr, 200))


def send_test():
    parser = read_config()
    if parser is None:
        print("Alerts are not set up. Run: sudo tuxdeck-alerts setup")
        return False
    results = notify(parser, f"[TuxDeck] Test on {clean(socket.gethostname())}",
                     "This is a test message. If you can read it, alerts work.")
    for channel, error in results.items():
        print(f"  {channel}: {'sent' if error is None else error}")
    return bool(results) and all(error is None for error in results.values())


def show_status():
    parser = read_config()
    if parser is None:
        print("Not set up. Run: sudo tuxdeck-alerts setup")
        return
    print("Channels:", ", ".join(s for s in ("telegram", "email") if parser.has_section(s)) or "none")
    print("Watching:", ", ".join(k for k, on in settings_from(parser).items() if on) or "nothing")
    watch = watch_from(parser)
    print("Services:", ", ".join(watch["services"]) or "none", "| Disk limit:", f"{watch['disk']}%" if watch["disk"] else "off")
    for command in (["systemctl", "is-active", "tuxdeck-alerts.timer"], ["systemctl", "is-enabled", "tuxdeck-alerts.timer"]):
        print(f"{command[1]}:", subprocess.run(command, capture_output=True, text=True).stdout.strip() or "unknown")
    last = load_state().get("last_run")
    print("Last check:", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(last)) if last else "not yet")


def watch_command(args):
    if os.geteuid() != 0 and args[:1] != ["list"]:
        sys.exit("Run with sudo: sudo tuxdeck-alerts watch " + " ".join(args))
    parser = read_config()
    if parser is None:
        sys.exit("Alerts are not set up. Run: sudo tuxdeck-alerts setup")
    watch = watch_from(parser)
    action = args[0] if args else "list"
    if action == "list":
        print("Services:", ", ".join(watch["services"]) or "none")
        print("Disk limit:", f"{watch['disk']}% (the / disk)" if watch["disk"] else "off")
        return
    if action in ("add", "remove") and len(args) == 2:
        name = clean_service(args[1])
        if not name:
            sys.exit("That is not a service name. Use letters, digits and . _ - @ only.")
        if action == "add":
            if len(watch["services"]) >= MAX_WATCHED:
                sys.exit(f"{MAX_WATCHED} services is the most.")
            watch["services"] = list(dict.fromkeys(watch["services"] + [name]))
        else:
            watch["services"] = [n for n in watch["services"] if n != name]
    elif action == "disk" and len(args) == 2:
        try:
            watch["disk"] = 0 if args[1] == "off" else int(args[1])
        except ValueError:
            sys.exit("Use a number from 1 to 99, or off.")
        if not 0 <= watch["disk"] <= 99:
            sys.exit("Use a number from 1 to 99, or off.")
    else:
        sys.exit("Use: watch list | watch add NAME | watch remove NAME | watch disk PERCENT|off")
    data = {section: dict(parser[section]) for section in parser.sections()}
    data["watch"] = {"services": ", ".join(watch["services"]), "disk_percent": str(watch["disk"])}
    write_config(data)
    print("Saved. Watching services:", ", ".join(watch["services"]) or "none", "| Disk limit:",
          f"{watch['disk']}%" if watch["disk"] else "off")


def main(argv):
    command = argv[0] if argv else ""
    if command == "setup":
        setup()
    elif command == "test":
        sys.exit(0 if send_test() else 1)
    elif command == "status":
        show_status()
    elif command == "watch":
        watch_command(argv[1:])
    elif command == "disable":
        sys.exit(subprocess.run(["systemctl", "disable", "--now", "tuxdeck-alerts.timer"]).returncode)
    elif command in ("", "run"):
        sys.exit(run_once())
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
