import base64
import json
import os
import socket
import subprocess
import sys
import unittest
from pathlib import Path

TERMINAL = Path(__file__).resolve().parent.parent / "app" / "terminal.py"


class TerminalTest(unittest.TestCase):
    def start(self):
        ours, theirs = socket.socketpair()
        process = subprocess.Popen(
            [sys.executable, "-I", str(TERMINAL), "80", "24"], stdin=theirs, stdout=theirs,
            env={"SHELL": "/bin/sh", "HOME": "/tmp", "PATH": "/usr/bin:/bin", "TERM": "xterm"})
        theirs.close()
        ours.settimeout(10)
        self.addCleanup(process.wait)  # runs last, after the kill below
        self.addCleanup(process.kill)
        self.addCleanup(ours.close)
        return ours, process

    def send(self, connection, **message):
        connection.sendall((json.dumps(message) + "\n").encode())

    def read_until(self, connection, wanted):
        seen = b""
        while wanted.encode() not in seen:
            chunk = connection.recv(65536)
            self.assertTrue(chunk, f"connection ended before {wanted!r}; saw {seen!r}")
            for line in chunk.splitlines():
                message = json.loads(line)
                seen += base64.b64decode(message.get("o", ""))
        return seen

    def test_runs_commands_and_ends_with_the_shell(self):
        connection, process = self.start()
        keys = base64.b64encode(b"echo sum-$((20+22))\n").decode()
        self.send(connection, i=keys)
        self.read_until(connection, "sum-42")
        self.send(connection, i=base64.b64encode(b"exit\n").decode())
        self.assertEqual(process.wait(timeout=10), 0)

    def test_resize_reaches_the_shell(self):
        connection, _ = self.start()
        self.send(connection, r=[100, 30])
        self.send(connection, i=base64.b64encode(b"stty size\n").decode())
        self.read_until(connection, "30 100")

    def test_ignores_garbage_and_ends_when_the_browser_leaves(self):
        connection, process = self.start()
        connection.sendall(b"not json\n{}\n{\"i\": 5}\n")
        self.send(connection, i=base64.b64encode(b"echo still-here\n").decode())
        self.read_until(connection, "still-here")
        connection.close()
        self.assertEqual(process.wait(timeout=10), 0)


if __name__ == "__main__":
    unittest.main()
