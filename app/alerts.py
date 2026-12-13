#!/usr/bin/python3
"""TuxDeck alerts: tells you on Telegram and/or email when something needs attention.

    tuxdeck-alerts setup     ask for the details (secrets are typed hidden), then turn alerts on
    tuxdeck-alerts test      send a test message
    tuxdeck-alerts status    show what is set up
    tuxdeck-alerts disable   turn alerts off
    tuxdeck-alerts           check once (the systemd timer does this every minute)

It looks for: repeated failed SSH logins, an SSH login that worked after many failures, a
listening port seen for the first time, and failed sudo attempts. It runs as its own user, reads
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
KINDS = ("brute_force", "login_after_failures", "new_port", "failed_sudo")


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

def find_events(now, state, ssh, ports, sudo, settings):
    """Decide what is new. Pure function: returns (events, new_state), where each event is
    (severity, text). `sudo` is (names of users with failed attempts, newest timestamp) or None."""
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

    state["sent"], state["last_run"] = sent, now
    return events, state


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
    events, new_state = find_events(now, state, ssh, ports, sudo, settings)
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
        ("failed_sudo", "Failed sudo attempts"))}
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
    for command in (["systemctl", "is-active", "tuxdeck-alerts.timer"], ["systemctl", "is-enabled", "tuxdeck-alerts.timer"]):
        print(f"{command[1]}:", subprocess.run(command, capture_output=True, text=True).stdout.strip() or "unknown")
    last = load_state().get("last_run")
    print("Last check:", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(last)) if last else "not yet")


def main(argv):
    command = argv[0] if argv else ""
    if command == "setup":
        setup()
    elif command == "test":
        sys.exit(0 if send_test() else 1)
    elif command == "status":
        show_status()
    elif command == "disable":
        sys.exit(subprocess.run(["systemctl", "disable", "--now", "tuxdeck-alerts.timer"]).returncode)
    elif command in ("", "run"):
        sys.exit(run_once())
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
