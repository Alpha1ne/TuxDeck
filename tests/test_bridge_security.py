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

    def test_browser_asks_for_history(self):
        history = mock.Mock(read=mock.Mock(side_effect=lambda hours: {"hours": hours}))
        read, write = os.pipe()
        saved = os.dup(0)
        os.dup2(read, 0)
        try:
            os.write(write, b'{"history": 24}\n{"history": 24, "range": 7}\n["nope"]\n')
            with mock.patch("builtins.print") as shown:
                self.assertTrue(bridge.handle_requests(mock.Mock(), {"buffer": b""}, 1, history))
            self.assertEqual(json.loads(shown.call_args_list[0].args[0]), {"history": {"hours": 24}})
            self.assertEqual(len(shown.call_args_list), 1)  # a request with a range is a login history request
            self.assertEqual(history.read.call_count, 1)
        finally:
            os.dup2(saved, 0)
            os.close(saved)
            os.close(read)
            os.close(write)


class AttackTechniques(unittest.TestCase):
    """MITRE ATT&CK labels come only from what the SSH log shows."""

    def failures(self, address, users, count, start=100):
        return [(start + i, f"Failed password for {users[i % len(users)]} from {address} port {2000 + i} ssh2")
                for i in range(count)]

    def test_many_failures_on_one_account_is_password_guessing(self):
        result = bridge.parse_ssh(self.failures("203.0.113.5", ["root"], 8))
        row = result["sources"][0]
        self.assertEqual(row["techniques"], ["T1110.001"])
        self.assertEqual(result["attack"], [{"id": "T1110.001", "sources": 1, "attempts": 8}])

    def test_many_accounts_is_password_spraying(self):
        users = ["admin", "root", "test", "oracle", "git", "ubuntu"]
        row = bridge.parse_ssh(self.failures("203.0.113.6", users, 12))["sources"][0]
        self.assertEqual(row["techniques"], ["T1110.003"])
        self.assertEqual(row["user_count"], 6)
        self.assertEqual(len(row["users"]), 5)  # the table shows only five names

    def test_a_login_that_works_afterwards_adds_valid_accounts(self):
        events = self.failures("203.0.113.7", ["root"], 6) + [
            (500, "Accepted password for root from 203.0.113.7 port 4000 ssh2")]
        result = bridge.parse_ssh(events)
        self.assertEqual(result["sources"][0]["techniques"], ["T1110.001", "T1078"])
        self.assertEqual([a["id"] for a in result["attack"]], ["T1078", "T1110.001"])

    def test_a_few_failures_are_not_labelled(self):
        row = bridge.parse_ssh(self.failures("203.0.113.8", ["root"], 3))["sources"][0]
        self.assertEqual(row["techniques"], [])
        self.assertEqual(bridge.parse_ssh([])["attack"], [])

    def test_counts_add_up_across_sources(self):
        events = self.failures("203.0.113.5", ["root"], 5) + self.failures("203.0.113.9", ["root"], 7, start=300)
        self.assertEqual(bridge.parse_ssh(events)["attack"], [{"id": "T1110.001", "sources": 2, "attempts": 12}])


class UpdatesParsing(unittest.TestCase):
    def test_upgradable_lines(self):
        rows = bridge.parse_upgradable([
            "Listing...",
            "curl/noble-updates 8.5.0-2 amd64 [upgradable from: 8.4.0-1]",
            "openssl/noble-updates,noble-security 3.0.13 amd64 [upgradable from: 3.0.12]"])
        self.assertEqual([r["name"] for r in rows], ["openssl", "curl"])
        self.assertTrue(rows[0]["security"])
        self.assertEqual(rows[1]["old"], "8.4.0-1")
        self.assertFalse(rows[1]["security"])

    def test_history_runs_newest_first(self):
        text = ("Start-Date: 2026-12-01  06:00:00\nCommandline: apt upgrade\nUpgrade: a:amd64 (1, 2), b:amd64 (3, 4)\nEnd-Date: 2026-12-01  06:01:00\n\n"
                "Start-Date: 2026-12-10  07:30:00\nCommandline: apt install x\nInstall: x:amd64 (1)\nEnd-Date: 2026-12-10  07:31:00\n")
        runs = bridge.parse_apt_history(text)
        self.assertEqual(runs[0]["installed"], 1)
        self.assertEqual(runs[1]["upgraded"], 2)
        self.assertEqual(runs[1]["time"], "2026-12-01 06:00")

    def test_garbage_is_ignored(self):
        self.assertEqual(bridge.parse_apt_history("nonsense\n\nmore"), [])
        self.assertEqual(bridge.parse_upgradable(["x", "a/b c"]), [])


class PageParsers(unittest.TestCase):
    def test_docker_rows(self):
        out = bridge.parse_docker(
            ['{"Names":"web","Image":"nginx:1","State":"exited","Status":"Exited (0) 2h ago","Ports":""}',
             '{"Names":"db","Image":"postgres","State":"running","Status":"Up 3 days","Ports":"5432/tcp"}', "junk"],
            ['{"Repository":"nginx","Tag":"1","Size":"187MB","CreatedSince":"2 weeks ago"}'])
        self.assertEqual([c["name"] for c in out["containers"]], ["db", "web"])
        self.assertEqual(out["images"][0]["name"], "nginx:1")

    def test_timers(self):
        rows = bridge.parse_timers(["Mon 2026-12-21 22:00:00 UTC 14min Mon 2026-12-21 21:00:01 UTC 45min ago apt-daily.timer apt-daily.service",
                                    "garbage"])
        self.assertEqual(rows[0]["timer"], "apt-daily.timer")
        self.assertEqual(rows[0]["runs"], "apt-daily.service")
        self.assertEqual(len(rows), 1)

    def test_crontab(self):
        user = bridge.parse_crontab("# note\nMAILTO=me\n*/5 * * * * /usr/bin/backup --fast\n@reboot /bin/start\n", "x")
        self.assertEqual([r["when"] for r in user], ["*/5 * * * *", "@reboot"])
        system = bridge.parse_crontab("17 * * * * root cd / && run-parts /etc/cron.hourly\n", "/etc/crontab", True)
        self.assertEqual(system[0]["command"].split(":")[0], "root")

    def test_accounts(self):
        rows = bridge.parse_accounts(
            "root:x:0:0::/root:/bin/bash\ndaemon:x:1:1::/usr/sbin:/usr/sbin/nologin\ndeck:x:1001:1001::/home/deck:/bin/bash\nweb:x:1002:1002::/srv:/usr/sbin/nologin\n",
            "sudo:x:27:deck\nwww:x:33:web,deck\n", {"deck": "Mon Dec 21 21:00"})
        self.assertEqual([r["user"] for r in rows], ["root", "deck", "web"])
        deck = rows[1]
        self.assertTrue(deck["admin"] and deck["login"])
        self.assertFalse(rows[2]["login"])
        self.assertEqual(deck["groups"], ["sudo", "www"])


class ServerProbe(unittest.TestCase):
    def test_bad_entries_are_skipped_and_down_hosts_report_down(self):
        with mock.patch.object(bridge, "probe_one", side_effect=lambda h, p: {"host": h, "port": p, "up": False}) as one:
            out = bridge.probe_servers([{"host": "ok.example.com", "port": 9443}, {"host": "bad host;rm", "port": 1},
                                        {"host": "x", "port": 70000}, {"host": 5, "port": 1}, "junk", {"host": "a", "port": "z"}])
        self.assertEqual([r["host"] for r in out], ["ok.example.com"])
        self.assertEqual(one.call_count, 1)

    def test_at_most_twenty(self):
        with mock.patch.object(bridge, "probe_one", side_effect=lambda h, p: {"host": h, "port": p, "up": True}):
            out = bridge.probe_servers([{"host": f"h{i}", "port": 1} for i in range(50)])
        self.assertEqual(len(out), 20)

    def test_unreachable_port_returns_quickly(self):
        out = bridge.probe_one("127.0.0.1", 1, timeout=1)
        self.assertFalse(out["up"])
        self.assertTrue(out["error"])


class LastLoginSources(unittest.TestCase):
    def test_lastlog_table_skips_never_and_header(self):
        rows = ["Username         Port     From             Latest",
                "root                                       **Never logged in**",
                "ubuntu           pts/0    103.177.27.55    Mon Dec 28 11:26:01 +0530 2026"]
        self.assertEqual(bridge.parse_lastlog(rows)["ubuntu"], "Dec 28 11:26:01 +0530 2026")
        self.assertEqual(list(bridge.parse_lastlog(rows)), ["ubuntu"])

    def test_last_output_gives_the_newest_time_per_user(self):
        rows = ["ubuntu   pts/1        103.177.27.55    Mon Dec 28 11:26:40 2026   still logged in",
                "ubuntu   pts/0        103.177.27.55    Mon Dec 28 11:26:01 2026   still logged in",
                "deck     pts/0        10.0.0.9         Sun Dec 14 16:27:58 2026 - Sun Dec 14 16:40:00 2026  (00:12)",
                "reboot   system boot  7.0.0-1021-aws   Mon Dec 28 11:25:00 2026   still running",
                "",
                "wtmp begins Thu Oct 16 05:24:00 2026"]
        got = bridge.parse_last(rows)
        self.assertEqual(got["ubuntu"], "Mon Dec 28 11:26:40 2026")
        self.assertEqual(got["deck"], "Sun Dec 14 16:27:58 2026")
        self.assertNotIn("reboot", got)
        self.assertNotIn("wtmp", got)

    def test_nothing_to_parse_gives_nothing(self):
        self.assertEqual(bridge.parse_last([]), {})
        self.assertEqual(bridge.parse_lastlog(["", "garbage"]), {})
