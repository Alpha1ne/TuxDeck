#!/usr/bin/python3
"""Firewall helper: blocks and unblocks IP addresses for the dashboard.

systemd starts this as root for each connection to /run/tuxdeck-admin.sock. Only the TuxDeck web service
(user `tuxdeck`) can open that socket. It reads ONE JSON line and answers with ONE JSON line:

    {"action": "status" | "rules" | "ban" | "unban" | "start" | "stop" | "restart", "unit": "name.service", "user": "<logged-in user>", "ip": "<address>", "client": "<browser address>"}

start, stop and restart act on one systemd service, never on TuxDeck itself or on services whose loss would lock
the server (ssh, networking, dbus, systemd, login). It does nothing else. It cannot run a command, read a file or open a shell for the caller. Every address is
parsed with the `ipaddress` module before any command is built, commands are run without a shell, and the
user must be an administrator (group sudo, admin or wheel) who is also allowed to log in to TuxDeck.
`admin.py restore` re-applies saved blocks after a reboot. Standard library only.
"""
import ipaddress
import json
import os
import pwd
import grp
import re
import shutil
import socket
import struct
import subprocess
import sys
import time

STATE = os.environ.get("TUXDECK_ADMIN_STATE", "/var/lib/tuxdeck-admin/bans.json")
NEVER_BAN = os.environ.get("TUXDECK_NEVER_BAN", "/etc/tuxdeck/never-ban.conf")
WEB_USER = "tuxdeck"
LOGIN_GROUP = "tuxdeck-users"
ADMIN_GROUPS = ("sudo", "admin", "wheel")
MAX_BANS = 200
USER = re.compile(r"^[a-z_][a-z0-9_.-]{0,31}$")
COMMENT = "tuxdeck-ban"
UNIT = re.compile(r"^[A-Za-z0-9:_.@-]{1,80}\.service$")
SERVICE_ACTIONS = ("start", "stop", "restart")
RULE = re.compile(r"^\[\s*(\d+)\]\s+(.*)$")
# Services the dashboard will not touch: its own, remote access, networking and the parts of systemd.
PROTECTED = re.compile(r"^(tuxdeck.*|ssh|sshd|openssh.*|dbus.*|systemd-.*|user@.*|user-runtime-dir@.*|getty.*|serial-getty.*|"
                       r"networking|network|networkd-dispatcher|NetworkManager.*|wpa_supplicant.*|polkit|rsyslog|cloud-init.*)"
                       r"(@.*)?$")


class AdminError(Exception):
    """A problem to show to the person using the dashboard."""


def log(text):
    print(text, file=sys.stderr, flush=True)  # goes to the journal


def run(command, input=None):
    """Run a fixed command with no shell. Returns the finished process."""
    try:
        return subprocess.run(command, input=input, capture_output=True, text=True, timeout=25)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise AdminError(f"Could not run {command[0]}: {error.__class__.__name__}") from None


def first_line(process):
    text = (process.stderr or process.stdout or "").strip().splitlines()
    return re.sub(r"[^\x20-\x7e]", "?", text[0])[:160] if text else "no details"


# ---- who may do this
def is_admin(user):
    """True for a real account that may log in to TuxDeck and is an administrator."""
    if not isinstance(user, str) or not USER.match(user):
        return False
    try:
        gids = os.getgrouplist(user, pwd.getpwnam(user).pw_gid)
    except (KeyError, OSError):
        return False
    names = set()
    for gid in gids:
        try:
            names.add(grp.getgrgid(gid).gr_name)
        except KeyError:
            continue
    return LOGIN_GROUP in names and any(g in names for g in ADMIN_GROUPS)


# ---- which addresses may be blocked
def clean_ip(text):
    """The canonical form of a public address, or an AdminError."""
    if not isinstance(text, str) or len(text) > 45:
        raise AdminError("That is not an IP address.")
    try:
        address = ipaddress.ip_address(text.strip())
    except ValueError:
        raise AdminError("That is not an IP address.") from None
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    if not address.is_global or address.is_multicast or address.is_reserved or address.is_unspecified:
        raise AdminError("Only public addresses can be blocked, not private, local or reserved ones.")
    return str(address)


def own_addresses():
    """The addresses of this server itself."""
    process = run(["ip", "-o", "addr", "show"])
    found = set()
    for line in process.stdout.splitlines():
        parts = line.split()
        for i, word in enumerate(parts[:-1]):
            if word in ("inet", "inet6"):
                try:
                    found.add(str(ipaddress.ip_address(parts[i + 1].split("/")[0].split("%")[0])))
                except ValueError:
                    continue
    return found


def never_ban():
    """Addresses and networks listed in /etc/tuxdeck/never-ban.conf (one per line, # for comments)."""
    networks = []
    try:
        with open(NEVER_BAN) as handle:
            for line in handle:
                line = line.split("#")[0].strip()
                if line:
                    try:
                        networks.append(ipaddress.ip_network(line, strict=False))
                    except ValueError:
                        continue
    except OSError:
        pass
    return networks


def check_allowed(address, client):
    if client and address == clean_client(client):
        raise AdminError("That is the address you are using right now. Blocking it would lock you out.")
    if address in own_addresses():
        raise AdminError("That is this server's own address.")
    ip = ipaddress.ip_address(address)
    if any(ip in network for network in never_ban() if network.version == ip.version):
        raise AdminError("That address is on the never-ban list (/etc/tuxdeck/never-ban.conf).")


def clean_client(text):
    try:
        address = ipaddress.ip_address(str(text).strip())
    except ValueError:
        return ""
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    return str(address)


# ---- what is blocked
def load():
    try:
        with open(STATE) as handle:
            data = json.load(handle)
        return [b for b in data if isinstance(b, dict) and isinstance(b.get("ip"), str)][:MAX_BANS]
    except (OSError, ValueError, TypeError):
        return []


def save(bans):
    os.makedirs(os.path.dirname(STATE), mode=0o700, exist_ok=True)
    temporary = STATE + ".tmp"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        json.dump(bans, handle)
    os.replace(temporary, STATE)


def backend():
    """"ufw" when it is switched on, otherwise "nft" (a table of our own), otherwise None."""
    if shutil.which("ufw") and "Status: active" in run(["ufw", "status"]).stdout:
        return "ufw"
    if shutil.which("nft"):
        return "nft"
    return None


def nft_script(addresses):
    """Our own nftables table, rebuilt in one step. It never touches anyone else's rules."""
    v4 = [a for a in addresses if ":" not in a]
    v6 = [a for a in addresses if ":" in a]
    lines = [
        "add table inet tuxdeck",
        "add set inet tuxdeck banned4 { type ipv4_addr; }",
        "add set inet tuxdeck banned6 { type ipv6_addr; }",
        "add chain inet tuxdeck input { type filter hook input priority -10; policy accept; }",
        "flush chain inet tuxdeck input",
        "add rule inet tuxdeck input ip saddr @banned4 drop",
        "add rule inet tuxdeck input ip6 saddr @banned6 drop",
        "flush set inet tuxdeck banned4",
        "flush set inet tuxdeck banned6",
    ]
    if v4:
        lines.append("add element inet tuxdeck banned4 { " + ", ".join(v4) + " }")
    if v6:
        lines.append("add element inet tuxdeck banned6 { " + ", ".join(v6) + " }")
    return "\n".join(lines) + "\n"


def apply_nft(addresses):
    process = run(["nft", "-f", "-"], input=nft_script(addresses))
    if process.returncode:
        raise AdminError(f"nftables refused the change: {first_line(process)}")


def apply(kind, action, address, bans):
    """Block or unblock one address with the given firewall. `bans` is the list after the change."""
    if kind == "ufw":
        if action == "ban":
            command = ["ufw", "insert", "1", "deny", "from", address, "to", "any", "comment", COMMENT]
            process = run(command)
            if process.returncode and "position" in (process.stdout + process.stderr).lower():
                process = run(["ufw", "deny", "from", address, "to", "any", "comment", COMMENT])  # no rules yet
        else:
            process = run(["ufw", "--force", "delete", "deny", "from", address, "to", "any"])
        gone = action == "unban" and "non-existent" in (process.stdout + process.stderr).lower()
        if process.returncode and not gone:
            raise AdminError(f"ufw refused the change: {first_line(process)}")
    elif kind == "nft":
        apply_nft([b["ip"] for b in bans if b.get("backend") == "nft"])
    else:
        raise AdminError("No firewall tool was found (ufw or nft).")


def public(bans):
    return [{"ip": b["ip"], "since": b.get("since"), "by": b.get("by", ""), "backend": b.get("backend", "")}
            for b in bans]


# ---- requests
def parse_ufw(text):
    """`ufw status numbered` -> {"active": bool, "rules": [{n, to, action, from, note}]}."""
    lines = text.splitlines()
    active = any(l.strip().lower() == "status: active" for l in lines)
    rules = []
    for line in lines:
        m = RULE.match(line.strip())
        if not m:
            continue
        body, _, note = m.group(2).partition(" # ")
        parts = re.split(r"\s{2,}", body.strip())
        if len(parts) < 3:
            continue
        rules.append({"n": int(m.group(1)), "to": parts[0][:60], "action": parts[1][:20], "from": " ".join(parts[2:])[:60],
                      "note": note.strip()[:60]})
    return {"active": active, "rules": rules[:500]}


def firewall_rules():
    if not shutil.which("ufw"):
        return {"tool": "", "active": False, "rules": []}
    process = run(["ufw", "status", "numbered"])
    if process.returncode != 0:
        raise AdminError(f"ufw status failed: {first_line(process)}")
    return {"tool": "ufw", **parse_ufw(process.stdout)}


def clean_unit(text):
    """A service name that may be controlled, or an AdminError."""
    if not isinstance(text, str) or not UNIT.match(text) or text.startswith("-"):
        raise AdminError("That is not a service name.")
    if PROTECTED.match(text[:-len(".service")]):
        raise AdminError(f"{text} is protected. Use the terminal if you really need to change it.")
    return text


def control_service(action, unit, user):
    process = run(["systemctl", action, "--no-ask-password", "--", unit])
    if process.returncode != 0:
        raise AdminError(f"systemctl {action} failed: {first_line(process)}")
    log(f"{action} {unit} for {user}")
    return {"ok": True, "can": True, "service": unit, "action": action}


def handle(request, now=None):
    action, user = request.get("action"), request.get("user")
    if action not in ("status", "ban", "unban", "rules") + SERVICE_ACTIONS:
        raise AdminError("Unknown request.")
    if not is_admin(user):
        return {"ok": True, "can": False,
                "error": "Blocking addresses and controlling services need an account in the sudo group that may log in to TuxDeck."}
    if action == "rules":
        return {"ok": True, "can": True, "firewall": firewall_rules()}
    if action in SERVICE_ACTIONS:
        return control_service(action, clean_unit(request.get("unit")), user)
    bans = load()
    kind = backend()
    if action == "status":
        return {"ok": True, "can": True, "backend": kind, "bans": public(bans)}
    address = clean_ip(request.get("ip"))
    if action == "ban":
        check_allowed(address, request.get("client"))
        if any(b["ip"] == address for b in bans):
            return {"ok": True, "can": True, "backend": kind, "bans": public(bans), "note": "Already blocked."}
        if len(bans) >= MAX_BANS:
            raise AdminError(f"{MAX_BANS} addresses are already blocked. Unblock some first.")
        if not kind:
            raise AdminError("No firewall tool was found (ufw or nft).")
        added = bans + [{"ip": address, "since": int(now if now is not None else time.time()), "by": user, "backend": kind}]
        apply(kind, "ban", address, added)
        save(added)
        log(f"blocked {address} for {user} (browser {clean_client(request.get('client')) or 'unknown'}) with {kind}")
        bans = added
    else:
        entry = next((b for b in bans if b["ip"] == address), None)
        if not entry:
            return {"ok": True, "can": True, "backend": kind, "bans": public(bans), "note": "It was not blocked."}
        remaining = [b for b in bans if b["ip"] != address]
        apply(entry.get("backend") or kind, "unban", address, remaining)
        save(remaining)
        log(f"unblocked {address} for {user} with {entry.get('backend') or kind}")
        bans = remaining
    return {"ok": True, "can": True, "backend": kind, "bans": public(bans)}


def check_caller():
    """Only the web service (or root, for tests and `restore`) may talk to this helper."""
    peer = socket.socket(fileno=os.dup(0))
    try:
        uid = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))[1]
    finally:
        peer.close()
    try:
        allowed = {0, pwd.getpwnam(WEB_USER).pw_uid}
    except KeyError:
        allowed = {0}
    if uid not in allowed:
        raise AdminError("Not allowed.")


def serve():
    try:
        check_caller()
        line = sys.stdin.buffer.readline(2048)
        reply = handle(json.loads(line))
    except AdminError as error:
        reply = {"ok": False, "error": str(error)}
    except (ValueError, TypeError, AttributeError):
        reply = {"ok": False, "error": "Unreadable request."}
    except Exception as error:  # never leave the dashboard waiting
        log(f"unexpected {error.__class__.__name__}: {error}")
        reply = {"ok": False, "error": "The helper failed. See the journal: journalctl -u 'tuxdeck-admin@*'."}
    sys.stdout.write(json.dumps(reply) + "\n")
    sys.stdout.flush()


def restore():
    """After a reboot: put our nftables blocks back (ufw keeps its own rules)."""
    saved = [b["ip"] for b in load() if b.get("backend") == "nft"]
    if saved and backend() == "nft":
        apply_nft(saved)
        log(f"restored {len(saved)} blocked addresses")


if __name__ == "__main__":
    if sys.argv[1:] == ["restore"]:
        try:
            restore()
        except AdminError as error:
            log(str(error))
            sys.exit(1)
    elif len(sys.argv) == 1:
        serve()
    else:
        print("usage: admin.py [restore]", file=sys.stderr)
        sys.exit(2)
