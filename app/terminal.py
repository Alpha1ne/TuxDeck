#!/usr/bin/python3
"""Terminal for one browser tab. Started by session.py as the logged-in user.

Talks to the web app over the connection on stdin/stdout, one JSON line per message:
  from the browser: {"i": "<base64 keystrokes>"}   {"r": [columns, rows]}
  to the browser:   {"o": "<base64 output>"}       {"exit": <status>}
It runs the user's own login shell on a pseudo-terminal, with that user's rights only.
Standard library only.
"""
import base64
import fcntl
import json
import os
import pty
import select
import signal
import struct
import sys
import termios
import time

IDLE_SECONDS = 30 * 60  # close after this long without a keystroke
MAX_LINE = 1024 * 1024


def set_size(fd, columns, rows):
    columns, rows = max(1, min(int(columns), 500)), max(1, min(int(rows), 200))
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))


def send(data):
    payload = (json.dumps(data) + "\n").encode()
    while payload:
        payload = payload[os.write(1, payload):]


def stop(pid):
    for number in (signal.SIGHUP, signal.SIGKILL):
        try:
            os.killpg(pid, number)
        except ProcessLookupError:
            return
        for _ in range(20):
            if os.waitpid(pid, os.WNOHANG)[0]:
                return
            time.sleep(0.1)


def main():
    columns, rows = int(sys.argv[1]), int(sys.argv[2])
    shell = os.environ.get("SHELL") or "/bin/sh"
    # Size the terminal before the shell exists, so a resize can never be overwritten.
    master, slave = pty.openpty()
    set_size(master, columns, rows)
    pid = os.fork()
    if pid == 0:  # the shell: argv[0] starting with "-" makes it a login shell
        try:
            os.setsid()
            # Python ignores these; a shell and its programs should get the normal behaviour back.
            for number in (signal.SIGPIPE, signal.SIGXFSZ):
                signal.signal(number, signal.SIG_DFL)
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)
            for number in (0, 1, 2):
                os.dup2(slave, number)
            os.close(master)
            if slave > 2:
                os.close(slave)
            os.execv(shell, ["-" + os.path.basename(shell)])
        finally:
            os._exit(127)
    os.close(slave)
    buffer, last_input, status = b"", time.monotonic(), 0
    try:
        while True:
            ready, _, _ = select.select([0, master], [], [], 5)
            if time.monotonic() - last_input > IDLE_SECONDS:
                send({"o": base64.b64encode(b"\r\n[TuxDeck] Closed after 30 minutes without input.\r\n").decode()})
                break
            if master in ready:
                try:
                    chunk = os.read(master, 32768)
                except OSError:
                    chunk = b""
                if not chunk:  # the shell has ended
                    break
                send({"o": base64.b64encode(chunk).decode()})
            if 0 in ready:
                chunk = os.read(0, 65536)
                if not chunk:  # the browser went away
                    break
                buffer += chunk
                if len(buffer) > 2 * MAX_LINE:
                    break
                *lines, buffer = buffer.split(b"\n")
                for line in lines:
                    try:
                        message = json.loads(line)
                        if "i" in message:
                            last_input = time.monotonic()
                            os.write(master, base64.b64decode(message["i"]))
                        elif "r" in message:
                            set_size(master, *message["r"][:2])
                    except (ValueError, TypeError, KeyError, IndexError):
                        pass  # ignore malformed messages
    except (BrokenPipeError, ConnectionError):
        pass
    finally:
        stop(pid)
    try:
        send({"exit": status})
    except OSError:
        pass


if __name__ == "__main__":
    main()
