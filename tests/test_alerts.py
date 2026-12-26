"""Tests for the alerts program, with local fake Telegram and email servers.
Run: python3 -m unittest discover tests"""
import importlib.util
import json
import os
import pathlib
import socketserver
import stat
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

APP = pathlib.Path(__file__).resolve().parent.parent / "app"
spec = importlib.util.spec_from_file_location("tuxdeck_alerts", APP / "alerts.py")
alerts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(alerts)

ALL_ON = {kind: True for kind in alerts.KINDS}
NOW = 1_000_000.0


def source(ip, attempts=6, brute=True, then_success=False, users=("root",)):
    return {"ip": ip, "attempts": attempts, "users": list(users), "brute": brute, "then_success": then_success, "last": 1}


def ssh(*sources, successes=()):
    return {"sources": list(sources), "successes": list(successes)}


def port(number, protocol="tcp", scope="network", addresses=("0.0.0.0",)):
    return {"port": number, "protocol": protocol, "scope": scope, "addresses": list(addresses)}


class FindEvents(unittest.TestCase):
    def test_brute_force_alerts_once_then_again_after_the_cooldown(self):
        data = ssh(source("203.0.113.5", 31, users=("admin", "root")))
        events, state = alerts.find_events(NOW, {}, data, None, None, ALL_ON)
        self.assertEqual(len(events), 1)
        self.assertIn("203.0.113.5 failed 31 times", events[0][1])
        self.assertIn("admin, root", events[0][1])
        self.assertEqual(alerts.find_events(NOW + 60, state, data, None, None, ALL_ON)[0], [])
        again, _ = alerts.find_events(NOW + alerts.COOLDOWN + 1, state, data, None, None, ALL_ON)
        self.assertEqual(len(again), 1)

    def test_login_after_failures_is_critical_and_names_the_account(self):
        data = ssh(source("203.0.113.5", 9, then_success=True),
                   successes=[{"ip": "203.0.113.5", "user": "ubuntu", "time": 1, "method": "password"}])
        events, _ = alerts.find_events(NOW, {}, data, None, None, ALL_ON)
        self.assertEqual(events[0][0], "critical")
        self.assertIn("as ubuntu after 9 failed attempts", events[0][1])
        self.assertEqual(len(events), 1)  # not also reported as plain brute force

    def test_switched_off_kinds_stay_quiet(self):
        data = ssh(source("203.0.113.5"))
        off = dict(ALL_ON, brute_force=False)
        self.assertEqual(alerts.find_events(NOW, {}, data, None, None, off)[0], [])

    def test_unreadable_journal_is_reported_once_a_day(self):
        events, state = alerts.find_events(NOW, {}, None, None, None, ALL_ON)
        self.assertIn("cannot read the system journal", events[0][1])
        self.assertEqual(alerts.find_events(NOW + 3600, state, None, None, None, ALL_ON)[0], [])

    def test_first_run_remembers_ports_silently_then_new_ones_alert_once(self):
        events, state = alerts.find_events(NOW, {}, ssh(), [port(22), port(9443)], None, ALL_ON)
        self.assertEqual(events, [])
        events, state = alerts.find_events(NOW + 60, state, ssh(), [port(22), port(9443), port(8081, scope="this server only",
                                                                                          addresses=("127.0.0.1",))], None, ALL_ON)
        self.assertEqual(len(events), 1)
        self.assertIn("8081/tcp on 127.0.0.1 (this server only)", events[0][1])
        # gone and back again is not news: the port was already seen
        self.assertEqual(alerts.find_events(NOW + 120, state, ssh(), [port(22)], None, ALL_ON)[0], [])
        self.assertEqual(alerts.find_events(NOW + 180, state, ssh(), [port(22), port(8081)], None, ALL_ON)[0], [])

    def test_failed_sudo_counts_attempts_and_moves_the_cursor_forward(self):
        events, state = alerts.find_events(NOW, {"sudo_ts": 5}, ssh(), None, (["bob", "bob", "eve"], 99), ALL_ON)
        self.assertEqual(events[0][1], "3 failed sudo attempt(s) by: bob, eve.")
        self.assertEqual(state["sudo_ts"], 99)
        _, state = alerts.find_events(NOW, state, ssh(), None, ([], 50), ALL_ON)
        self.assertEqual(state["sudo_ts"], 99)  # never moves backwards

    def test_names_cannot_inject_lines_or_control_characters(self):
        data = ssh(source("203.0.113.5", users=("root\nCRITICAL: fake alert\x1b[31m",)))
        text = alerts.find_events(NOW, {}, data, None, None, ALL_ON)[0][0][1]
        self.assertNotIn("\n", text)
        self.assertNotIn("\x1b", text)

    def test_names_are_limited_to_safe_characters(self):
        data = ssh(source("203.0.113.5", users=("evil.io/login", "a b", "ok_name-1.x")))
        text = alerts.find_events(NOW, {}, data, None, None, ALL_ON)[0][0][1]
        self.assertIn("evil.io?login, a?b, ok_name-1.x", text)

    def test_an_ssh_flood_cannot_push_other_alerts_out_of_the_message(self):
        flood = [source(f"203.0.113.{i}") for i in range(1, 40)]
        events, _ = alerts.find_events(NOW, {}, ssh(*flood), [port(22)], None, ALL_ON)
        _, state = alerts.find_events(NOW, {}, ssh(), [port(22)], None, ALL_ON)
        events, _ = alerts.find_events(NOW + 60, state, ssh(*flood), [port(22), port(8081)], (["bob"], 9), ALL_ON)
        _, text = alerts.format_message("web1", events)
        lines = text.splitlines()
        self.assertLessEqual(len(lines), alerts.MAX_LINES + 1)
        self.assertTrue(lines[0].startswith("Warning: New listening port 8081/tcp"))
        self.assertTrue(lines[1].startswith("Warning: 1 failed sudo attempt"))
        self.assertIn("SSH brute force from 34 more addresses", text)

    def test_one_message_with_a_line_limit(self):
        events = [("warning", f"event {i}") for i in range(20)] + [("critical", "bad")]
        subject, text = alerts.format_message("web1\nevil", events)
        self.assertEqual(subject, "[TuxDeck] CRITICAL on web1?evil")
        self.assertEqual(len(text.splitlines()), alerts.MAX_LINES + 1)
        self.assertTrue(text.endswith("...and 6 more."))


class FakeTelegram:
    def __init__(self, status=200, body=None):
        outer = self
        self.requests, self.status = [], status
        self.body = body if body is not None else {"ok": True, "result": []}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers["Content-Length"])
                outer.requests.append((self.path, json.loads(self.rfile.read(length))))
                data = json.dumps(outer.body).encode()
                self.send_response(outer.status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class FakeSmtp:
    def __init__(self):
        self.mail = []
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                send = lambda text: self.wfile.write(text.encode() + b"\r\n")
                send("220 fake")
                body, reading = [], False
                for raw in self.rfile:
                    line = raw.decode().rstrip("\r\n")
                    if reading:
                        if line == ".":
                            reading = False
                            outer.mail.append("\n".join(body))
                            send("250 queued")
                        else:
                            body.append(line)
                    elif line.upper().startswith("DATA"):
                        reading = True
                        send("354 go")
                    elif line.upper().startswith("QUIT"):
                        send("221 bye")
                        return
                    else:
                        send("250 ok")

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def config(**sections):
    parser = alerts.configparser.RawConfigParser()
    parser.optionxform = str
    for name, values in sections.items():
        parser[name] = values
    return parser


class Sending(unittest.TestCase):
    def test_telegram_success(self):
        fake = FakeTelegram()
        self.addCleanup(fake.close)
        parser = config(telegram={"token": "123:SECRET", "chat_id": "42", "api_url": fake.url})
        self.assertEqual(alerts.notify(parser, "Subject", "Body"), {"telegram": None})
        path, payload = fake.requests[0]
        self.assertEqual(path, "/bot123:SECRET/sendMessage")
        self.assertEqual(payload["chat_id"], "42")
        self.assertIn("Body", payload["text"])

    def test_telegram_failure_never_shows_the_token(self):
        fake = FakeTelegram(401, {"ok": False, "description": "Unauthorized"})
        self.addCleanup(fake.close)
        parser = config(telegram={"token": "123:SECRET", "chat_id": "42", "api_url": fake.url})
        error = alerts.notify(parser, "S", "B")["telegram"]
        self.assertIn("401", error)
        self.assertIn("Unauthorized", error)
        self.assertNotIn("SECRET", error)

    def test_telegram_unreachable_never_shows_the_token(self):
        parser = config(telegram={"token": "123:SECRET", "chat_id": "42", "api_url": "http://127.0.0.1:1"})
        error = alerts.notify(parser, "S", "B")["telegram"]
        self.assertIn("network error", error)
        self.assertNotIn("SECRET", error)

    def test_email(self):
        fake = FakeSmtp()
        self.addCleanup(fake.close)
        parser = config(email={"host": "127.0.0.1", "port": str(fake.port), "security": "none",
                               "sender": "tuxdeck@example.com", "to": "me@example.com"})
        self.assertEqual(alerts.notify(parser, "[TuxDeck] Alert on web1", "Warning: something"), {"email": None})
        message = fake.mail[0]
        self.assertIn("Subject: [TuxDeck] Alert on web1", message)
        self.assertIn("To: me@example.com", message)
        self.assertIn("Warning: something", message)

    def test_email_failure_is_reported_and_other_channels_still_work(self):
        fake = FakeTelegram()
        self.addCleanup(fake.close)
        parser = config(telegram={"token": "t", "chat_id": "1", "api_url": fake.url},
                        email={"host": "127.0.0.1", "port": "1", "security": "none", "sender": "a@b.c", "to": "d@e.f"})
        results = alerts.notify(parser, "S", "B")
        self.assertIsNone(results["telegram"])
        self.assertIn("Email", results["email"])

    def test_a_typo_in_the_email_security_setting_never_sends_in_plain_text(self):
        parser = config(email={"host": "127.0.0.1", "port": "1", "security": "startls", "sender": "a@b.c", "to": "d@e.f"})
        self.assertIn("starttls, ssl or none", alerts.notify(parser, "S", "B")["email"])

    def test_incomplete_settings_are_reported_not_crashed(self):
        results = alerts.notify(config(telegram={"token": "t"}), "S", "B")
        self.assertIn("incomplete", results["telegram"])

    def test_finds_the_chat_after_you_message_the_bot(self):
        fake = FakeTelegram(body={"ok": True, "result": [{"message": {"chat": {"id": 777, "first_name": "Athul"}}}]})
        self.addCleanup(fake.close)
        self.assertEqual(alerts.find_telegram_chat("tok", fake.url), ("777", "Athul"))


class Settings(unittest.TestCase):
    def test_config_file_is_private_and_keeps_special_characters(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "alerts.conf")
            os.umask(0o022)
            alerts.write_config({"email": {"password": "p%ss word#1"}, "alerts": {"new_port": "no"}}, path, group="nonexistent-group")
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o640)
            parser = alerts.read_config(path)
            self.assertEqual(parser["email"]["password"], "p%ss word#1")
            self.assertFalse(alerts.settings_from(parser)["new_port"])
            self.assertTrue(alerts.settings_from(parser)["brute_force"])  # unset means on

    def test_missing_config_means_not_set_up(self):
        self.assertIsNone(alerts.read_config("/nonexistent/alerts.conf"))


class FakeBridge:
    def __init__(self, ssh_data, ports, journal=()):
        self.ssh_data, self.port_list, self.journal = ssh_data, ports, list(journal)

    def can_read_journal(self):
        return True

    def ssh_activity(self, days):
        return self.ssh_data

    def ports(self):
        return self.port_list

    def run(self, command, timeout=10):
        self.last_command = command
        return self.journal


class RunOnce(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.telegram = FakeTelegram()
        self.addCleanup(self.telegram.close)
        root = pathlib.Path(self.directory.name)
        alerts.write_config({"telegram": {"token": "t", "chat_id": "1", "api_url": self.telegram.url}},
                            str(root / "alerts.conf"), group="nonexistent-group")
        for name, value in (("CONFIG", str(root / "alerts.conf")), ("STATE", str(root / "state.json"))):
            patcher = mock.patch.object(alerts, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_with(self, bridge):
        with mock.patch.object(alerts, "load_bridge", return_value=bridge), mock.patch.object(alerts.time, "time", return_value=NOW):
            return alerts.run_once()

    def test_quiet_first_run_then_alert_then_retry_after_a_failed_send(self):
        self.assertEqual(self.run_with(FakeBridge(ssh(), [port(22)])), 0)
        self.assertEqual(self.telegram.requests, [])
        self.assertEqual(alerts.load_state()["ports"], [[22, "tcp"]])

        self.assertEqual(self.run_with(FakeBridge(ssh(source("203.0.113.5")), [port(22), port(8081)])), 0)
        self.assertEqual(len(self.telegram.requests), 1)  # brute force and the new port in one message
        text = self.telegram.requests[0][1]["text"]
        self.assertIn("203.0.113.5", text)
        self.assertIn("8081/tcp", text)

        # now a new port while Telegram is down: nothing is recorded, so the next run tries again
        self.telegram.status = 500
        before = alerts.load_state()
        self.assertEqual(self.run_with(FakeBridge(ssh(), [port(22), port(8081), port(9999)])), 1)
        self.assertEqual(alerts.load_state(), before)
        self.telegram.status = 200
        self.assertEqual(self.run_with(FakeBridge(ssh(), [port(22), port(8081), port(9999)])), 0)
        self.assertIn("9999/tcp", self.telegram.requests[-1][1]["text"])

    def test_failed_sudo_is_read_from_the_journal_after_the_cursor(self):
        self.run_with(FakeBridge(ssh(), []))
        cursor = alerts.load_state()["sudo_ts"]
        lines = [json.dumps({"__REALTIME_TIMESTAMP": str(cursor + 1000), "MESSAGE": "pam_unix(sudo:auth): authentication failure; logname=bob uid=1000 euid=0 tty=/dev/pts/0 ruser=bob rhost=  user=bob"}),
                 json.dumps({"__REALTIME_TIMESTAMP": str(cursor - 5), "MESSAGE": "pam_unix(sudo:auth): authentication failure; user=old"}),
                 json.dumps({"__REALTIME_TIMESTAMP": str(cursor + 2000), "MESSAGE": "eve : user NOT in sudoers ; TTY=pts/1 ; COMMAND=/bin/ls"}),
                 json.dumps({"__REALTIME_TIMESTAMP": str(cursor + 3000), "MESSAGE": "bob : 3 incorrect password attempts ; COMMAND=/bin/ls"})]
        bridge = FakeBridge(ssh(), [], lines)
        self.run_with(bridge)
        self.assertIn("_EXE=/usr/bin/sudo", bridge.last_command)
        self.assertEqual(self.telegram.requests[-1][1]["text"].splitlines()[-1], "Warning: 2 failed sudo attempt(s) by: bob, eve.")
        self.assertEqual(alerts.load_state()["sudo_ts"], cursor + 3000)

    def test_not_set_up_does_nothing(self):
        with mock.patch.object(alerts, "CONFIG", "/nonexistent/alerts.conf"):
            self.assertEqual(alerts.run_once(), 0)


if __name__ == "__main__":
    unittest.main()


class WatchRules(unittest.TestCase):
    def events(self, state, states, disks=None, now=NOW):
        return alerts.find_events(now, state, None, None, None, {k: False for k in alerts.KINDS}, states, disks)

    def test_service_that_stops_is_reported_once_then_reminded(self):
        events, state = self.events({}, {"nginx": ("loaded", "failed")})
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][0], "critical")
        self.assertIn("nginx is failed", events[0][1])
        self.assertEqual(self.events(state, {"nginx": ("loaded", "failed")}, now=NOW + 60)[0], [])
        again, _ = self.events(state, {"nginx": ("loaded", "inactive")}, now=NOW + alerts.COOLDOWN + 1)
        self.assertEqual(len(again), 1)

    def test_running_again_is_announced_once(self):
        _, down = self.events({}, {"db": ("loaded", "failed")})
        events, up = self.events(down, {"db": ("loaded", "active")}, now=NOW + 120)
        self.assertEqual([e[1] for e in events], ["Service db is running again."])
        self.assertEqual(self.events(up, {"db": ("loaded", "active")}, now=NOW + 240)[0], [])

    def test_restart_in_progress_and_healthy_services_are_quiet(self):
        self.assertEqual(self.events({}, {"a": ("loaded", "activating"), "b": ("loaded", "active")})[0], [])

    def test_wrong_name_is_flagged_once_a_day(self):
        events, state = self.events({}, {"ngnix": ("not-found", "inactive")})
        self.assertIn("does not exist", events[0][1])
        self.assertEqual(self.events(state, {"ngnix": ("not-found", "inactive")}, now=NOW + 3600)[0], [])

    def test_full_disk(self):
        events, state = self.events({}, None, [("/", 93, "2.0 GB", 90)])
        self.assertIn("93% full", events[0][1])
        self.assertEqual(self.events(state, None, [("/", 94, "1.9 GB", 90)], now=NOW + 3600)[0], [])

    def test_watch_section_is_read_safely(self):
        parser = config(watch={"services": "nginx, bad;name, postgresql.service,nginx", "disk_percent": "150"})
        self.assertEqual(alerts.watch_from(parser), {"services": ["nginx", "postgresql"], "disk": 0})
        self.assertEqual(alerts.watch_from(None), {"services": [], "disk": 0})
        self.assertIsNone(alerts.clean_service("../x"))
        self.assertIsNone(alerts.clean_service("--now"))

    def test_disk_check_only_when_over_the_limit(self):
        self.assertEqual(alerts.full_disks(0), [])
        self.assertEqual(alerts.full_disks(99, "/nonexistent-xyz"), [])
