"""Alert rules from the dashboard (admin helper), file-change alerts, and the integrity actions."""
import importlib.util
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "..", "app")


def load(name):
    spec = importlib.util.spec_from_file_location(name + "_rules_test", os.path.join(APP, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


admin, alerts = load("admin"), load("alerts")
NOW = 1_000_000.0
ALL_ON = {kind: True for kind in alerts.KINDS}


class Rules(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.config = os.path.join(self.dir.name, "alerts.conf")
        env = mock.patch.dict(os.environ, {"TUXDECK_ALERTS_CONFIG": self.config})
        env.start()
        self.addCleanup(env.stop)
        self.commands = []
        for p in (mock.patch.object(admin, "is_admin", return_value=True),
                  mock.patch.object(admin, "run", lambda c, input=None: self.commands.append(c) or SimpleNamespace(returncode=0, stdout="", stderr=""))):
            p.start()
            self.addCleanup(p.stop)

    def ask(self, action, **extra):
        return admin.handle({"action": action, "user": "deck", **extra})

    def configure(self):
        alerts.write_config({"telegram": {"token": "TOPSECRET:token", "chat_id": "42"},
                             "alerts": {"brute_force": "yes", "new_port": "no"},
                             "watch": {"services": "nginx", "disk_percent": "90"}}, path=self.config)

    def test_not_configured_is_reported_not_an_error(self):
        self.assertEqual(self.ask("alerts")["alerts"], {"configured": False})
        with self.assertRaisesRegex(admin.AdminError, "not set up"):
            self.ask("alerts_set", rules={"services": [], "disk": 0, "kinds": {}})

    def test_summary_shows_rules_and_never_the_secrets(self):
        self.configure()
        summary = self.ask("alerts")["alerts"]
        self.assertEqual(summary["watch"], {"services": ["nginx"], "disk": 90})
        self.assertEqual(summary["channels"], ["telegram"])
        self.assertTrue(summary["kinds"]["brute_force"])
        self.assertFalse(summary["kinds"]["new_port"])
        self.assertNotIn("TOPSECRET", str(summary))

    def test_saving_changes_rules_and_keeps_the_channel_secrets(self):
        self.configure()
        reply = self.ask("alerts_set", rules={"services": ["nginx", "docker.service", "nginx"], "disk": 80,
                                              "kinds": {"new_port": True, "file_changes": False}})
        self.assertEqual(reply["alerts"]["watch"], {"services": ["nginx", "docker"], "disk": 80})
        parser = alerts.read_config(self.config)
        self.assertEqual(parser["telegram"]["token"], "TOPSECRET:token")
        self.assertEqual(alerts.settings_from(parser)["new_port"], True)
        self.assertEqual(alerts.settings_from(parser)["file_changes"], False)

    def test_bad_input_is_refused_and_nothing_is_written(self):
        self.configure()
        before = open(self.config).read()
        bad = [{"services": ["a b"], "disk": 0, "kinds": {}}, {"services": ["-x"], "disk": 0, "kinds": {}},
               {"services": ["x;y"], "disk": 0, "kinds": {}}, {"services": [5], "disk": 0, "kinds": {}},
               {"services": "nginx", "disk": 0, "kinds": {}}, {"services": [], "disk": 100, "kinds": {}},
               {"services": [], "disk": -1, "kinds": {}}, {"services": [], "disk": "90", "kinds": {}},
               {"services": [], "disk": True, "kinds": {}}, {"services": [], "disk": 0, "kinds": {"bogus": True}},
               {"services": [], "disk": 0, "kinds": {"new_port": "yes"}},
               {"services": [f"s{i}" for i in range(alerts.MAX_WATCHED + 1)], "disk": 0, "kinds": {}}, "text", None]
        for rules in bad:
            with self.assertRaises(admin.AdminError, msg=repr(rules)[:60]):
                self.ask("alerts_set", rules=rules)
        self.assertEqual(open(self.config).read(), before)

    def test_only_administrators_may_use_it(self):
        self.configure()
        with mock.patch.object(admin, "is_admin", return_value=False):
            for action in ("alerts", "alerts_set", "alerts_test", "alerts_check", "integrity_scan", "integrity_accept"):
                reply = self.ask(action, rules={"services": [], "disk": 0, "kinds": {}})
                self.assertFalse(reply["can"], action)
        self.assertEqual(self.commands, [])

    def test_test_message_reports_each_channel_without_secrets(self):
        self.configure()
        with mock.patch.object(alerts, "notify", return_value={"telegram": None}), \
                mock.patch.object(alerts, "CONFIG", self.config), \
                mock.patch.object(admin, "load_alerts", return_value=alerts):
            reply = self.ask("alerts_test")
        self.assertEqual(reply["results"], {"telegram": "sent"})

    def test_check_now_and_integrity_start_exactly_the_right_units(self):
        self.configure()
        self.ask("alerts_check")
        self.ask("integrity_scan")
        self.ask("integrity_accept")
        units = [c[-1] for c in self.commands]
        self.assertEqual(units, ["tuxdeck-alerts.service", "tuxdeck-integrity@scan.service", "tuxdeck-integrity@accept.service"])
        for c in self.commands:
            self.assertEqual(c[:2], ["systemctl", "start"])
            self.assertIn("--no-block", c)

    def test_a_failed_start_is_reported(self):
        with mock.patch.object(admin, "run", lambda c, input=None: SimpleNamespace(returncode=1, stdout="", stderr="Unit not found")):
            with self.assertRaisesRegex(admin.AdminError, "Could not start"):
                self.ask("integrity_scan")


ONLY_FILES = {kind: kind == "file_changes" for kind in alerts.KINDS}


class FileChangeAlerts(unittest.TestCase):
    def events(self, report, settings=None, state=None, now=NOW):
        return alerts.find_events(now, state or {}, None, None, None, settings or ONLY_FILES, integrity=report)

    def change(self, path, state="changed", what=("contents",), **more):
        return {"path": path, "state": state, "what": list(what), **more}

    def test_a_change_to_a_sensitive_file_is_critical_and_names_the_file(self):
        events, _ = self.events({"changes": [self.change("/etc/passwd")]})
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][0], "critical")
        self.assertIn("/etc/passwd", events[0][1])
        self.assertIn("Accept changes", events[0][1])

    def test_other_files_are_a_warning_and_a_software_update_of_a_program_is_not_critical(self):
        events, _ = self.events({"changes": [self.change("/etc/hosts")]})
        self.assertEqual(events[0][0], "warning")
        events, _ = self.events({"changes": [self.change("/etc/ssh/sshd_config", update=True)]})
        self.assertEqual(events[0][0], "warning")

    def test_same_changes_are_not_repeated_within_a_day_but_new_ones_are(self):
        report = {"changes": [self.change("/etc/hosts")]}
        _, state = self.events(report)
        again, state = self.events(report, state=state, now=NOW + 3600)
        self.assertEqual(again, [])
        newer = {"changes": [self.change("/etc/hosts"), self.change("/etc/crontab")]}
        more, _ = self.events(newer, state=state, now=NOW + 7200)
        self.assertEqual(len(more), 1)

    def test_switched_off_no_report_or_no_changes_say_nothing(self):
        report = {"changes": [self.change("/etc/passwd")]}
        self.assertEqual(self.events(report, {**ONLY_FILES, "file_changes": False})[0], [])
        self.assertEqual(self.events(None)[0], [])
        self.assertEqual(self.events({"changes": []})[0], [])
        self.assertEqual(self.events({"changes": "junk"})[0], [])

    def test_long_lists_are_shortened_and_odd_paths_cleaned(self):
        report = {"changes": [self.change(f"/etc/cron.d/job{i}") for i in range(9)] + [self.change("/etc/x\nBad line")]}
        events, _ = self.events(report)
        self.assertIn("and 5 more", events[0][1])
        self.assertNotIn("\n", events[0][1])

    def test_read_integrity_handles_a_missing_or_broken_file(self):
        self.assertIsNone(alerts.read_integrity("/nonexistent/report.json"))


if __name__ == "__main__":
    unittest.main()
