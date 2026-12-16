"""Tests for the history ranges, hygiene checks and browser requests. Run: python3 -m unittest discover tests"""
import json
import os
import pathlib
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "app"))
import bridge  # noqa: E402


class SshdSettings(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = pathlib.Path(self.dir.name)
        (self.root / "sshd_config.d").mkdir()

    def write(self, relative, text):
        (self.root / relative).write_text(text)

    def value(self, name, default="x"):
        return bridge.sshd_setting(name, default, main=str(self.root / "sshd_config"))

    def test_first_value_wins_and_includes_are_read_in_place(self):
        self.write("sshd_config", "Include sshd_config.d/*.conf\nPasswordAuthentication yes\n")
        self.write("sshd_config.d/50-cloud.conf", "PasswordAuthentication no\n")
        self.assertEqual(self.value("PasswordAuthentication"), "no")  # the drop-in comes first

    def test_comments_equals_signs_and_default(self):
        self.write("sshd_config", "# PermitRootLogin yes\nPermitRootLogin=No # comment\n")
        self.assertEqual(self.value("PermitRootLogin"), "no")
        self.assertEqual(self.value("Missing", "Default"), "default")

    def test_match_blocks_do_not_count(self):
        self.write("sshd_config", "Match User backup\n    PasswordAuthentication yes\n")
        self.assertEqual(self.value("PasswordAuthentication", "no"), "no")

    def test_unreadable_main_file(self):
        self.assertIsNone(self.value("PermitRootLogin"))


class Hygiene(unittest.TestCase):
    def checks(self, passwd, **patches):
        files = {"/etc/passwd": passwd}
        with mock.patch.object(bridge, "read_text", side_effect=lambda p: files.get(p)), \
                mock.patch.object(bridge, "run", return_value=[]), \
                mock.patch.object(bridge, "pending_updates", return_value=(0, 0, 0)), \
                mock.patch.object(bridge, "sshd_setting", side_effect=lambda n, d, **k: d):
            return {c["id"]: c for c in bridge.hygiene()}

    def test_extra_root_and_empty_password_accounts_fail(self):
        result = self.checks("root:x:0:0::/root:/bin/bash\ntoor:x:0:0::/:/bin/sh\nbob::1000:1000::/home/bob:/bin/bash\n")
        self.assertEqual(result["accounts"]["status"], "fail")
        self.assertIn("toor", result["accounts"]["detail"])
        self.assertIn("bob", result["accounts"]["detail"])

    def test_clean_accounts_pass(self):
        result = self.checks("root:x:0:0::/root:/bin/bash\nbob:x:1000:1000::/home/bob:/bin/bash\n")
        self.assertEqual(result["accounts"]["status"], "pass")

    def test_defaults_flag_password_login_and_allow_key_only_root(self):
        result = self.checks("root:x:0:0::/root:/bin/bash\n")
        self.assertEqual(result["password_login"]["status"], "warn")  # default is yes
        self.assertEqual(result["root_login"]["status"], "pass")      # default is prohibit-password

    def test_security_updates_fail_and_plain_updates_warn(self):
        files = {"/etc/passwd": ""}
        for found, status in (((5, 2, 1), "fail"), ((5, 0, 1), "warn"), ((0, 0, 1), "pass")):
            with mock.patch.object(bridge, "read_text", side_effect=lambda p: files.get(p)), \
                    mock.patch.object(bridge, "run", return_value=[]), \
                    mock.patch.object(bridge, "pending_updates", return_value=found), \
                    mock.patch.object(bridge, "sshd_setting", side_effect=lambda n, d, **k: d):
                self.assertEqual({c["id"]: c for c in bridge.hygiene()}["updates"]["status"], status)

    def test_a_broken_check_does_not_hide_the_others(self):
        with mock.patch.object(bridge, "read_text", side_effect=lambda p: None), \
                mock.patch.object(bridge, "run", return_value=[]), \
                mock.patch.object(bridge, "pending_updates", side_effect=RuntimeError("boom")), \
                mock.patch.object(bridge, "sshd_setting", side_effect=lambda n, d, **k: d):
            found = {c["id"]: c for c in bridge.hygiene()}
        self.assertEqual(found["updates"]["status"], "info")
        self.assertIn("reboot", found)


class Firewall(unittest.TestCase):
    """ufw's service is "active" even when the firewall is off, so the check must read ufw.conf."""
    def firewall(self, conf, active=(), installed=True):
        def fake_run(command, timeout=10):
            return ["active"] if command[:2] == ["systemctl", "is-active"] and command[2] in active else []
        files = {"/etc/passwd": "", "/etc/ufw/ufw.conf": conf}
        with mock.patch.object(bridge, "read_text", side_effect=lambda p: files.get(p)), \
                mock.patch.object(bridge, "run", side_effect=fake_run), \
                mock.patch.object(bridge, "pending_updates", return_value=(0, 0, 0)), \
                mock.patch.object(bridge, "sshd_setting", side_effect=lambda n, d, **k: d), \
                mock.patch("os.path.exists", side_effect=lambda p: installed and p == "/usr/sbin/ufw"), \
                mock.patch("shutil.which", return_value=None):
            return {c["id"]: c for c in bridge.hygiene()}["firewall"]

    def test_ufw_on(self):
        self.assertEqual(self.firewall("ENABLED=yes\n", active=("ufw",))["status"], "pass")

    def test_service_active_but_firewall_off_is_not_reported_as_missing(self):
        found = self.firewall("ENABLED=no\n", active=("ufw",))
        self.assertEqual(found["status"], "warn")
        self.assertIn("installed but switched off", found["detail"])
        self.assertNotIn("No ufw", found["detail"])

    def test_unreadable_config_is_an_honest_unknown(self):
        found = self.firewall(None, active=("ufw",))
        self.assertEqual(found["status"], "info")
        self.assertIn("sudo ufw status", found["detail"])

    def test_firewalld_on(self):
        self.assertEqual(self.firewall(None, active=("firewalld",), installed=False)["status"], "pass")

    def test_nothing_installed(self):
        found = self.firewall(None, installed=False)
        self.assertEqual(found["status"], "warn")
        self.assertIn("No ufw or firewalld found", found["detail"])


class History(unittest.TestCase):
    def fake_journal(self, lines):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        script = pathlib.Path(directory.name) / "journalctl"
        data = pathlib.Path(directory.name) / "data"
        data.write_text("\n".join(json.dumps(l) for l in lines) + "\n")
        script.write_text(f"#!/bin/sh\necho \"$@\" > {directory.name}/args\ncat {data}\n")
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
        patcher = mock.patch.dict(os.environ, {"PATH": directory.name + os.pathsep + os.environ["PATH"]})
        patcher.start()
        self.addCleanup(patcher.stop)
        mock.patch.object(bridge, "can_read_journal", return_value=True).start()
        self.addCleanup(mock.patch.stopall)
        return pathlib.Path(directory.name) / "args"

    def entry(self, seconds, message):
        return {"MESSAGE": message, "__REALTIME_TIMESTAMP": str(seconds * 1000000)}

    def test_ranges_set_the_window_and_the_bar_width(self):
        args = self.fake_journal([self.entry(86400 * 3 + 100, "Failed password for root from 203.0.113.5 port 1 ssh2"),
                                  self.entry(86400 * 3 + 200, "Server listening on 0.0.0.0 port 22."),
                                  {"MESSAGE": [104, 105], "__REALTIME_TIMESTAMP": "1"}])
        result = bridge.ssh_activity(7)
        self.assertIn("7 days ago", args.read_text())
        self.assertEqual((result["range_days"], result["bucket_seconds"], result["failed"]), (7, 21600, 1))
        self.assertFalse(result["truncated"])

    def test_hitting_the_message_limit_is_reported(self):
        lines = [self.entry(1000 + i, f"Failed password for root from 203.0.113.5 port {i} ssh2") for i in range(20000)]
        self.fake_journal(lines)
        result = bridge.ssh_activity(1)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["failed"], 20000)

    def test_unknown_range_falls_back_to_one_day(self):
        args = self.fake_journal([])
        self.assertEqual(bridge.ssh_activity(999)["bucket_seconds"], 3600)
        self.assertIn("999 days ago", args.read_text())  # asked as given, but sized like one day

    def test_buckets_count_attempts_per_period(self):
        failed = [(t, f"Failed password for root from 203.0.113.5 port {t} ssh2") for t in (10, 20, 3700)]
        self.assertEqual(bridge.parse_ssh(failed, 3600)["buckets"], [(0, 2), (3600, 1)])


class Requests(unittest.TestCase):
    def test_browser_asks_for_a_range(self):
        asked = []
        worker = mock.Mock(ask_for=asked.append)
        read, write = os.pipe()
        saved = os.dup(0)
        os.dup2(read, 0)
        try:
            state = {"buffer": b""}
            os.write(write, b'{"range": 7}\nnot json\n{"range": "x"}\n{"range": 3')
            self.assertTrue(bridge.handle_requests(worker, state, 1))
            self.assertEqual(asked, [7])
            self.assertEqual(state["buffer"], b'{"range": 3')  # half a message waits for the rest
            os.close(write)
            self.assertFalse(bridge.handle_requests(worker, state, 1))  # browser left
        finally:
            os.dup2(saved, 0)
            os.close(saved)
            os.close(read)

    def test_worker_ignores_unknown_ranges(self):
        worker = bridge.SecurityWorker()
        worker.ask_for(5)
        self.assertEqual(worker.days, 1)
        worker.ask_for(30)
        self.assertEqual(worker.days, 30)


if __name__ == "__main__":
    unittest.main()
