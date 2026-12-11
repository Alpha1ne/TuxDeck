"""Tests for the SSH log parser. Run: python3 -m unittest discover tests"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "app"))
from bridge import parse_ssh  # noqa: E402


def events(*messages):
    return list(enumerate(messages, start=1))


class ParseSsh(unittest.TestCase):
    def test_brute_force_then_success(self):
        failed = [f"Failed password for root from 203.0.113.5 port {p} ssh2" for p in range(100, 105)]
        result = parse_ssh(events(*failed, "Accepted password for root from 203.0.113.5 port 200 ssh2"))
        self.assertEqual(result["failed"], 5)
        self.assertEqual((result["brute_count"], result["compromise_count"]), (1, 1))

    def test_key_only_server(self):
        result = parse_ssh(events(
            "Invalid user admin from 198.51.100.7 port 4000",
            "Connection closed by invalid user admin 198.51.100.7 port 4000 [preauth]",
            "Connection closed by authenticating user root 198.51.100.7 port 4001 [preauth]"))
        self.assertEqual(result["failed"], 2)  # two connections, not three lines
        self.assertEqual(result["sources"][0]["users"], ["admin", "root"])
        self.assertEqual(result["brute_count"], 0)

    def test_username_cannot_forge_the_address(self):
        result = parse_ssh(events(
            "Failed password for invalid user x from 10.0.0.1 port 1 ssh2 from 203.0.113.9 port 5 ssh2"))
        self.assertEqual(result["sources"][0]["ip"], "203.0.113.9")

    def test_rejected_key_before_good_key_is_not_a_failure(self):
        result = parse_ssh(events(
            "Failed publickey for ubuntu from 192.0.2.4 port 7 ssh2: RSA SHA256:abc",
            "Accepted publickey for ubuntu from 192.0.2.4 port 7 ssh2: ED25519 SHA256:def"))
        self.assertEqual((result["failed"], result["success_count"]), (0, 1))

    def test_unrelated_lines_ignored(self):
        self.assertEqual(parse_ssh(events("Server listening on 0.0.0.0 port 22."))["failed"], 0)


if __name__ == "__main__":
    unittest.main()
