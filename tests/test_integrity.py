"""File integrity watch: baseline, changes, accepting, and the update hint. Run: python3 -m unittest discover tests"""
import importlib.util
import json
import os
import pathlib
import stat
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("integrity", os.path.join(HERE, "..", "app", "integrity.py"))
integrity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(integrity)


class Watch(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = pathlib.Path(self.dir.name)
        (self.root / "files").mkdir()
        self.state = str(self.root / "state")
        self.patterns = [("config", str(self.root / "files" / "*.conf")), ("program", str(self.root / "files" / "tool"))]
        self.info = self.root / "dpkg"  # a fake /var/lib/dpkg/info, empty unless a test fills it
        patcher = mock.patch.object(integrity, "DPKG_INFO", str(self.info))
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, name, text, mode=0o644):
        path = self.root / "files" / name
        path.write_text(text)
        path.chmod(mode)
        return str(path)

    def scan(self, now=100, accept=False):
        return integrity.scan(self.state, accept=accept, now=now, patterns=self.patterns, extra=[])

    def test_first_scan_saves_a_baseline_and_reports_nothing(self):
        self.write("a.conf", "one")
        report = self.scan()
        self.assertTrue(report["first"])
        self.assertEqual((report["checked"], report["changes"]), (1, []))
        self.assertTrue((self.root / "state" / "baseline.json").exists())

    def test_files_are_protected_the_report_is_readable(self):
        self.write("a.conf", "one")
        self.scan()
        self.assertEqual(stat.S_IMODE(os.stat(self.root / "state" / "baseline.json").st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.root / "state" / "report.json").st_mode), 0o644)

    def test_the_report_never_holds_file_contents_or_hashes(self):
        self.write("a.conf", "s3cr3t-AAA")
        self.scan()
        self.write("a.conf", "s3cr3t-BBB")
        self.scan(200)
        text = (self.root / "state" / "report.json").read_text()
        self.assertNotIn("s3cr3t", text)
        self.assertNotIn("sha", text)

    def test_content_change_new_and_removed_files(self):
        a, b = self.write("a.conf", "one"), self.write("b.conf", "two")
        self.scan()
        self.write("a.conf", "changed")
        os.remove(b)
        c = self.write("c.conf", "new")
        report = self.scan(200)
        seen = {row["path"]: (row["state"], row["what"]) for row in report["changes"]}
        self.assertEqual(seen[a], ("changed", ["contents"]))
        self.assertEqual(seen[b], ("removed", ["deleted"]))
        self.assertEqual(seen[c], ("new", ["new file"]))
        self.assertFalse(report["first"])

    def test_permission_change_is_noticed_on_its_own(self):
        path = self.write("a.conf", "one", 0o644)
        self.scan()
        os.chmod(path, 0o666)
        report = self.scan(200)
        self.assertEqual(report["changes"][0]["what"], ["permissions"])

    def test_unchanged_files_report_nothing_and_a_touch_does_not_count(self):
        path = self.write("a.conf", "one")
        self.scan()
        os.utime(path, (5, 5))
        self.assertEqual(self.scan(200)["changes"], [])

    def test_changes_stay_until_accepted_then_the_baseline_moves(self):
        self.write("a.conf", "one")
        self.scan()
        self.write("a.conf", "two")
        self.assertEqual(len(self.scan(200)["changes"]), 1)
        self.assertEqual(len(self.scan(300)["changes"]), 1)  # still reported: nobody accepted it
        accepted = self.scan(400, accept=True)
        self.assertEqual(accepted["changes"], [])
        self.assertEqual(self.scan(500)["changes"], [])

    def test_a_program_changed_after_the_package_manager_ran_is_marked_as_an_update(self):
        tool = self.write("tool", "v1")
        self.scan(100)
        self.write("tool", "v2")
        db = self.root / "dpkg-status"
        db.write_text("x")
        os.utime(db, (500, 500))
        with mock.patch.object(integrity, "PACKAGE_DBS", (str(db),)):
            report = self.scan(600)
        row = next(r for r in report["changes"] if r["path"] == tool)
        self.assertTrue(row["update"])
        # a config file in the same situation is never excused
        self.write("a.conf", "x")
        self.scan(700, accept=True)
        self.write("a.conf", "y")
        with mock.patch.object(integrity, "PACKAGE_DBS", (str(db),)):
            report = self.scan(800)
        self.assertFalse(any(r.get("update") for r in report["changes"] if r["kind"] == "config"))

    def test_symlink_target_changes_are_noticed(self):
        target1, link = self.root / "files" / "t1", self.root / "files" / "x.conf"
        target1.write_text("1")
        link.symlink_to(target1)
        self.scan()
        link.unlink()
        link.symlink_to(self.root / "files" / "t2")
        report = self.scan(200)
        self.assertEqual(report["changes"][0]["what"], ["link target"])

    def test_extra_paths_file_only_takes_absolute_paths_without_dots(self):
        listing = self.root / "extra"
        listing.write_text("# comment\n/etc/foo  # trailing\nrelative/path\n/etc/../shadow\n\n/srv/app/*.ini\n")
        self.assertEqual(integrity.extra_patterns(str(listing)), [("config", "/etc/foo"), ("config", "/srv/app/*.ini")])
        self.assertEqual(integrity.extra_patterns(str(self.root / "missing")), [])

    def test_read_report_ignores_junk(self):
        bad = self.root / "r.json"
        bad.write_text("not json")
        self.assertIsNone(integrity.read_report(str(bad)))
        bad.write_text(json.dumps({"changes": "no"}))
        self.assertIsNone(integrity.read_report(str(bad)))
        self.assertIsNone(integrity.read_report(str(self.root / "nope")))

    def test_default_list_covers_the_files_an_intruder_changes(self):
        listed = " ".join(p for _, p in integrity.DEFAULT_PATHS)
        for needle in ("/etc/passwd", "/etc/shadow", "/etc/sudoers", "sshd_config", "authorized_keys", "/etc/cron.d", "ld.so.preload"):
            self.assertIn(needle, listed)


if __name__ == "__main__":
    unittest.main()


class PackageUpdates(Watch):
    """A file that now equals what its package ships is a normal update, not an alarm."""

    def own(self, path, package="demo", shipped="new version"):
        import hashlib
        self.info.mkdir(exist_ok=True)
        with open(self.info / (package + ".list"), "a") as listing:
            listing.write(path + "\n")
        with open(self.info / (package + ".md5sums"), "a") as sums:
            sums.write(hashlib.md5(shipped.encode()).hexdigest() + "  " + path.lstrip("/") + "\n")

    def test_a_changed_file_matching_its_package_is_verified_and_not_reported(self):
        path = self.write("tool", "old version", 0o755)
        self.scan(now=100)
        self.write("tool", "new version", 0o755)
        self.own(path)
        report = self.scan(now=200)
        self.assertEqual(report["changes"], [])
        self.assertEqual(report["verified"], 1)
        self.assertEqual(self.scan(now=300)["changes"], [])  # and the baseline moved, so it stays quiet

    def test_a_changed_file_that_differs_from_its_package_is_still_reported(self):
        path = self.write("tool", "old version", 0o755)
        self.scan(now=100)
        self.write("tool", "tampered", 0o755)
        self.own(path, shipped="new version")
        report = self.scan(now=200)
        self.assertEqual([c["path"] for c in report["changes"]], [path])
        self.assertEqual(report["verified"], 0)
        self.assertEqual([c["path"] for c in self.scan(now=300)["changes"]], [path])  # not forgotten

    def test_a_file_no_package_owns_is_never_verified(self):
        path = self.write("a.conf", "one")
        self.scan(now=100)
        self.write("a.conf", "two")
        self.info.mkdir(exist_ok=True)
        self.assertEqual([c["path"] for c in self.scan(now=200)["changes"]], [path])

    def test_permission_changes_are_not_waved_through(self):
        path = self.write("tool", "old version", 0o755)
        self.scan(now=100)
        self.write("tool", "new version", 0o4755)
        self.own(path)
        self.assertEqual([c["path"] for c in self.scan(now=200)["changes"]], [path])

    def test_no_dpkg_means_nothing_is_verified(self):
        path = self.write("tool", "old version", 0o755)
        self.scan(now=100)
        self.write("tool", "new version", 0o755)
        self.assertEqual([c["path"] for c in self.scan(now=200)["changes"]], [path])


class OddRows(Watch):
    def test_odd_rows_are_kept_not_verified_and_do_not_crash(self):
        rows = [{"path": "/etc/a\0b", "state": "changed", "what": ["contents"], "kind": "config"},
                {"path": "/etc/x", "state": "changed", "what": "junk", "kind": "config"},
                {"path": 5, "state": "changed", "what": ["contents"], "kind": "config"}]
        kept, verified = integrity.split_package_updates(rows, str(self.info))
        self.assertEqual(len(kept), 3)
        self.assertEqual(verified, [])
