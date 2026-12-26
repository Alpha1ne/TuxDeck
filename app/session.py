#!/usr/bin/python3
"""Login helper, started by systemd (as root) for each connection.

Reads one login request, checks it with PAM, drops to that user and
replaces itself with bridge.py. Standard library only.
"""
import ctypes
import ctypes.util
import json
import os
import pwd
import random
import re
import signal
import socket
import sys
import time
from ctypes import CFUNCTYPE, POINTER, byref, c_char_p, c_int, c_void_p

HERE = os.path.dirname(os.path.abspath(__file__))


def load_totp():
    """Two-factor code lives next to this file; loaded by path because isolated mode has no import path."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("tuxdeck_totp", os.path.join(HERE, "totp.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

BRIDGE = os.path.join(HERE, "bridge.py")
TERMINAL = os.path.join(HERE, "terminal.py")
TERMINAL_OFF = "/etc/tuxdeck/terminal.off"  # create this file to turn the terminal off
PAM_SERVICE = b"tuxdeck"
PAM_RHOST, PAM_PROMPT_ECHO_OFF, PAM_DISALLOW_NULL_AUTHTOK = 4, 1, 1
PAM_CONV_ERR = 19


class Message(ctypes.Structure):
    _fields_ = [("style", c_int), ("text", c_char_p)]


class Response(ctypes.Structure):
    _fields_ = [("resp", c_void_p), ("retcode", c_int)]


CONVERSE = CFUNCTYPE(c_int, c_int, POINTER(POINTER(Message)),
                     POINTER(POINTER(Response)), c_void_p)


class Conversation(ctypes.Structure):
    _fields_ = [("conv", CONVERSE), ("appdata", c_void_p)]


def pam_check(user, password, address):
    """True if PAM accepts the password and the account may log in."""
    libc = ctypes.CDLL(None)
    libc.calloc.restype = libc.strdup.restype = c_void_p
    libc.calloc.argtypes = [ctypes.c_size_t, ctypes.c_size_t]
    libc.strdup.argtypes = [c_char_p]
    pam = ctypes.CDLL(ctypes.util.find_library("pam") or "libpam.so.0")
    pam.pam_start.argtypes = [c_char_p, c_char_p, POINTER(Conversation), POINTER(c_void_p)]
    pam.pam_set_item.argtypes = [c_void_p, c_int, c_char_p]
    for name in ("pam_authenticate", "pam_acct_mgmt", "pam_end"):
        getattr(pam, name).argtypes = [c_void_p, c_int]

    @CONVERSE
    def converse(count, messages, responses, _data):
        memory = libc.calloc(count, ctypes.sizeof(Response))
        if not memory:
            return PAM_CONV_ERR
        responses[0] = ctypes.cast(memory, POINTER(Response))
        for i in range(count):
            if messages[i].contents.style == PAM_PROMPT_ECHO_OFF:
                responses[0][i].resp = libc.strdup(password.encode())
        return 0

    conversation = Conversation(converse, None)
    handle = c_void_p()
    if pam.pam_start(PAM_SERVICE, user.encode(), byref(conversation), byref(handle)):
        return False
    pam.pam_set_item(handle, PAM_RHOST, address.encode())
    result = pam.pam_authenticate(handle, PAM_DISALLOW_NULL_AUTHTOK)
    if result == 0:
        result = pam.pam_acct_mgmt(handle, PAM_DISALLOW_NULL_AUTHTOK)
    pam.pam_end(handle, result)
    return result == 0


def reply(data):
    os.write(1, (json.dumps(data) + "\n").encode())


def log(message):
    """One line for the system journal (this unit's stderr). Never put a password in here."""
    print(f"tuxdeck-session: {message}", file=sys.stderr, flush=True)


def safe(text, length=64):
    """Names come from whoever connects: keep log lines to plain visible characters."""
    return re.sub(r"[^\x21-\x7e]", "?", str(text))[:length]


def set_loginuid(uid):
    """Record who logged in for the audit system, as sshd does, so commands can be traced to this login."""
    try:
        with open("/proc/self/loginuid", "w") as handle:
            handle.write(str(uid))
    except OSError:
        pass  # no audit support here


def main():
    signal.alarm(30)  # give up if no complete request or PAM hangs
    account = None
    try:
        request = json.loads(sys.stdin.buffer.readline(8192))
        user, password = str(request["user"]), str(request["password"])
        address = str(request.get("address", ""))
        terminal = request.get("mode") == "terminal"
        settings_mode = request.get("mode") == "2fa"
        code = str(request.get("code") or "")[:40]
        operation = str(request.get("op") or "")
        columns = min(max(int(request.get("cols", 80)), 1), 500)
        rows = min(max(int(request.get("rows", 24)), 1), 200)
        if "\0" in user + password + address:
            raise ValueError
        try:
            account = pwd.getpwnam(user)
        except KeyError:
            pass
        if account and (account.pw_uid == 0 or os.path.basename(account.pw_shell) in ("nologin", "false")):
            # Never even check the password of root or a service account: a correct guess
            # must not be confirmed by anything, including how long the answer takes.
            log(f"refused {safe(account.pw_name)}: root and accounts without a login shell cannot log in")
            account = None
            accepted = False
            time.sleep(random.uniform(1.5, 2.5))
        else:
            # Ask PAM even when the name does not exist, so every wrong login takes the same
            # time and nobody can tell which usernames are real.
            accepted = pam_check(account.pw_name if account else user, password, address)
            accepted = accepted and account is not None
    except (ValueError, KeyError, TypeError, OverflowError):
        accepted = False
    if not accepted:
        return reply({"error": "Wrong username or password."})

    totp = load_totp()
    if settings_mode:
        log(f"two-factor {safe(operation, 12)} for {safe(account.pw_name)}")
        return reply(totp.run_operation(account.pw_uid, account.pw_name, socket.gethostname(), operation, code))
    gate = totp.login_gate(account.pw_uid, code)
    if gate != "ok":
        if gate != "need_code":
            log(f"two-factor {gate} for {safe(account.pw_name)} from {safe(address)}")
        messages = {"locked": "Too many wrong codes. Wait 15 minutes.", "wrong": "Wrong code. Try again.",
                    "broken": f"Two-factor settings for this account are damaged. Ask the server admin to run: sudo tuxdeck-2fa reset {account.pw_name}"}
        return reply({"need_code": True} if gate == "need_code" else {"error": messages.get(gate, "Wrong code. Try again.")})

    if terminal and os.path.exists(TERMINAL_OFF):
        return reply({"error": "The terminal is turned off on this server."})

    two_factor = totp.enabled(account.pw_uid)  # read now, while still root
    log(f"accepted {'terminal' if terminal else 'dashboard'} login for {safe(account.pw_name)} from {safe(address)}")
    set_loginuid(account.pw_uid)
    # Drop root for good before running anything else.
    os.initgroups(account.pw_name, account.pw_gid)
    os.setgid(account.pw_gid)
    os.setuid(account.pw_uid)
    environment = {"HOME": account.pw_dir, "USER": account.pw_name, "LANG": "C.UTF-8",
                   "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                   "TUXDECK_2FA": "1" if two_factor else "0"}
    command = ["/usr/bin/python3", "-I", BRIDGE]  # full path: Python finds its libraries from argv[0]
    if terminal:
        try:
            os.chdir(account.pw_dir)
        except OSError:
            os.chdir("/")
        environment.update({"LOGNAME": account.pw_name, "SHELL": account.pw_shell, "TERM": "xterm-256color",
                            "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"})
        command = ["/usr/bin/python3", "-I", TERMINAL, str(columns), str(rows)]
    else:
        os.chdir("/")
    reply({"ok": True})
    signal.alarm(0)
    os.execve("/usr/bin/python3", command, environment)


if __name__ == "__main__":
    main()
