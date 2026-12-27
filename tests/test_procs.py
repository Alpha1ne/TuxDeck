"""Process list and the root helper's process actions, against a fake /proc. Run: python3 -m unittest discover tests"""
import errno
import importlib.util
import os
import signal
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "..", "app")


def load(name):
    spec = importlib.util.spec_from_file_location(name + "_procs_test", os.path.join(APP, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


procs, admin = load("procs"), load("admin")


class FakeProc:
    """A small /proc in a temporary folder."""

    def __init__(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = self.dir.name
        with open(f"{self.root}/meminfo", "w") as f:
            f.write(f"MemTotal: {1024 * 1024} kB\n")
        with open(f"{self.root}/stat", "w") as f:
            f.write("cpu 1 2 3\nbtime 1000000\n")

    def add(self, pid, comm="proc", ppid=100, ticks=0, nice=0, start=500, rss=256, state="S", cgroup="0::/user.slice/session-3.scope", threads=(None,)):
        folder = f"{self.root}/{pid}"
        os.makedirs(folder, exist_ok=True)
        fields = ["0"] * 24
        fields[0], fields[1], fields[11], fields[12], fields[16], fields[17], fields[19], fields[21] = state, str(ppid), str(ticks), "0", str(nice), "1", str(start), str(rss)
        with open(f"{folder}/stat", "w") as f:
            f.write(f"{pid} ({comm}) " + " ".join(fields) + "\n")
        with open(f"{folder}/cgroup", "w") as f:
            f.write(cgroup + "\n")
        os.makedirs(f"{folder}/task/{pid}", exist_ok=True)

    def set_ticks(self, pid, ticks):
        path = f"{self.root}/{pid}/stat"
        text = open(path).read()
        head, _, tail = text.rpartition(") ")
        fields = tail.split()
        fields[11] = str(ticks)
        open(path, "w").write(head + ") " + " ".join(fields) + "\n")


class Listing(unittest.TestCase):
    def setUp(self):
        self.fake = FakeProc()
        self.addCleanup(self.fake.dir.cleanup)

    def test_names_with_spaces_and_brackets_and_control_characters(self):
        self.fake.add(10, comm="my (odd) app")
        self.fake.add(11, comm="bad\x1bname")
        by = {r["pid"]: r["name"] for r in procs.Sampler(self.fake.root).sample()}
        self.assertEqual(by[10], "my (odd) app"[:15])
        self.assertNotIn("\x1b", by[11])

    def test_cpu_is_a_rate_between_two_readings(self):
        self.fake.add(10, ticks=100)
        sampler = procs.Sampler(self.fake.root)
        self.assertEqual(sampler.sample(now=0)[0]["cpu"], 0.0)  # nothing to compare with yet
        self.fake.set_ticks(10, 100 + procs.TICKS * 2)           # two CPU seconds...
        self.assertEqual(sampler.sample(now=4)[0]["cpu"], 50.0)  # ...in four seconds: half a core

    def test_a_reused_pid_does_not_inherit_the_old_cpu_history(self):
        self.fake.add(10, ticks=1000, start=500)
        sampler = procs.Sampler(self.fake.root)
        sampler.sample(now=0)
        self.fake.add(10, ticks=5, start=9999)  # a different process with the same number
        self.assertEqual(sampler.sample(now=1)[0]["cpu"], 0.0)

    def test_memory_percent_start_time_and_kernel_threads(self):
        self.fake.add(2, comm="kthreadd", ppid=0)
        self.fake.add(3, comm="worker", ppid=2)
        self.fake.add(10, comm="app", rss=(1024 * 1024 * 1024 // 4) // procs.PAGE)  # a quarter of the 1 GiB in meminfo
        rows = {r["pid"]: r for r in procs.Sampler(self.fake.root).sample()}
        self.assertTrue(rows[2]["kernel"] and rows[3]["kernel"])
        self.assertFalse(rows[10]["kernel"])
        self.assertEqual(rows[10]["mem"], 25.0)
        self.assertEqual(rows[10]["since"], 1000000 + 500 // procs.TICKS)

    def test_it_never_opens_the_command_line(self):
        self.fake.add(10)
        opened = []
        real = open

        def spy(path, *a, **k):
            opened.append(str(path))
            return real(path, *a, **k)
        with mock.patch("builtins.open", spy):
            procs.Sampler(self.fake.root).sample()
        self.assertFalse([p for p in opened if "cmdline" in p or "environ" in p])

    def test_vanished_and_junk_entries_are_skipped(self):
        self.fake.add(10)
        os.makedirs(f"{self.fake.root}/11")      # no stat file
        os.makedirs(f"{self.fake.root}/self")
        open(f"{self.fake.root}/12", "w").close()  # a file, not a folder
        self.assertEqual([r["pid"] for r in procs.Sampler(self.fake.root).sample()], [10])


class Querying(unittest.TestCase):
    def rows(self):
        def row(pid, name, user, cpu, rss, kernel=False):
            return {"pid": pid, "name": name, "user": user, "cpu": cpu, "rss": rss, "mem": 0, "start": pid, "kernel": kernel}
        return [row(1, "systemd", "root", 0.1, 900), row(2, "kworker", "root", 9, 0, True), row(30, "nginx", "www", 5, 500),
                row(31, "nginx", "www", 1, 600), row(40, "python3", "deck", 70, 100)]

    def test_default_sort_is_cpu_and_kernel_threads_are_hidden(self):
        out = procs.query(self.rows(), {})
        self.assertEqual([r["pid"] for r in out["rows"]], [40, 30, 31, 1])
        self.assertEqual((out["total"], out["shown"]), (5, 4))
        self.assertEqual(out["users"], ["deck", "root", "www"])

    def test_filters_by_name_pid_and_user(self):
        self.assertEqual({r["pid"] for r in procs.query(self.rows(), {"q": "NGINX"})["rows"]}, {30, 31})
        self.assertEqual([r["pid"] for r in procs.query(self.rows(), {"q": "40"})["rows"]], [40])
        self.assertEqual([r["pid"] for r in procs.query(self.rows(), {"user": "deck"})["rows"]], [40])
        self.assertEqual(len(procs.query(self.rows(), {"kernel": True})["rows"]), 5)

    def test_sorting_and_limits_and_bad_values(self):
        self.assertEqual([r["pid"] for r in procs.query(self.rows(), {"sort": "mem"})["rows"]][:2], [1, 31])
        self.assertEqual([r["name"] for r in procs.query(self.rows(), {"sort": "name", "desc": False})["rows"]][0], "nginx")
        self.assertEqual(len(procs.query(self.rows(), {"limit": 10**9})["rows"]), 4)
        self.assertEqual(len(procs.query(self.rows(), {"limit": "x", "sort": "bogus"})["rows"]), 4)
        self.assertEqual(procs.query(self.rows(), "junk")["shown"], 4)


class Actions(unittest.TestCase):
    def setUp(self):
        self.fake = FakeProc()
        self.addCleanup(self.fake.dir.cleanup)
        self.fake.add(1, comm="systemd", ppid=0)
        self.fake.add(2, comm="kthreadd", ppid=0)
        self.fake.add(50, comm="admin-helper", ppid=1, cgroup="0::/system.slice/tuxdeck-admin@1.service")
        self.fake.add(200, comm="myjob", ppid=1, start=777)
        self.fake.add(201, comm="nginx", ppid=1, start=800, cgroup="0::/system.slice/nginx.service")
        self.fake.add(202, comm="sshd", ppid=1, start=801, cgroup="0::/system.slice/ssh.service")
        self.fake.add(203, comm="tuxdeck-bridge", ppid=1, start=802, cgroup="0::/system.slice/tuxdeck-session@5.service")
        self.fake.add(204, comm="kworker/0:1", ppid=2, start=803)
        self.kills, self.nices = [], []
        for p in (mock.patch.object(admin, "PROC_ROOT", self.fake.root), mock.patch.object(admin, "is_admin", return_value=True),
                  mock.patch.object(admin.os, "getpid", return_value=50), mock.patch.object(admin.os, "kill", lambda pid, sig: self.kills.append((pid, sig))),
                  mock.patch.object(admin.os, "pidfd_open", side_effect=OSError(errno.ENOSYS, "no pidfd"), create=True),
                  mock.patch.object(admin.os, "setpriority", lambda which, who, nice: self.nices.append((who, nice)))):
            p.start()
            self.addCleanup(p.stop)

    def ask(self, action, pid, start, name, **more):
        return admin.handle({"action": action, "user": "deck", "target": {"pid": pid, "start": start, "name": name, **more}})

    def test_a_signal_reaches_exactly_that_process(self):
        reply = self.ask("proc_signal", 200, 777, "myjob", signal="TERM")
        self.assertEqual(reply["proc"], {"pid": 200, "action": "signal", "signal": "TERM"})
        self.assertEqual(self.kills, [(200, signal.SIGTERM)])
        self.ask("proc_signal", 200, 777, "myjob", signal="KILL")
        self.assertEqual(self.kills[-1], (200, signal.SIGKILL))

    def test_only_five_signals_exist(self):
        for bad in ("USR1", "SEGV", "9", "term", "", None, 15, "TERM; reboot"):
            with self.assertRaises(admin.AdminError, msg=repr(bad)):
                self.ask("proc_signal", 200, 777, "myjob", signal=bad)
        self.assertEqual(self.kills, [])

    def test_a_reused_pid_or_a_changed_name_is_refused(self):
        with self.assertRaisesRegex(admin.AdminError, "changed since"):
            self.ask("proc_signal", 200, 778, "myjob", signal="KILL")
        with self.assertRaisesRegex(admin.AdminError, "changed since"):
            self.ask("proc_signal", 200, 777, "other", signal="KILL")
        with self.assertRaisesRegex(admin.AdminError, "already ended"):
            self.ask("proc_signal", 999, 1, "gone", signal="KILL")
        self.assertEqual(self.kills, [])

    def test_system_kernel_helper_and_protected_services_are_refused(self):
        cases = [(1, 500, "systemd", "System and kernel"), (2, 500, "kthreadd", "System and kernel"), (204, 803, "kworker/0:1", "System and kernel"),
                 (50, 500, "admin-helper", "helper"), (202, 801, "sshd", "protected"), (203, 802, "tuxdeck-bridge", "protected")]
        for pid, start, name, words in cases:
            with self.assertRaisesRegex(admin.AdminError, words, msg=name):
                self.ask("proc_signal", pid, start, name, signal="KILL")
        self.assertEqual(self.kills, [])

    def test_an_ordinary_service_can_be_stopped(self):
        self.ask("proc_signal", 201, 800, "nginx", signal="STOP")
        self.assertEqual(self.kills, [(201, signal.SIGSTOP)])

    def test_bad_targets_are_refused(self):
        for target in (None, "x", {}, {"pid": "200", "start": 777, "name": "myjob"}, {"pid": True, "start": 777, "name": "myjob"},
                       {"pid": 0, "start": 0, "name": "x"}, {"pid": 10**9, "start": 1, "name": "x"}, {"pid": 200, "start": 777, "name": 5}):
            with self.assertRaises(admin.AdminError, msg=repr(target)):
                admin.handle({"action": "proc_signal", "user": "deck", "target": target})
        self.assertEqual(self.kills, [])

    def test_renice_changes_every_thread_and_checks_the_range(self):
        os.makedirs(f"{self.fake.root}/200/task/201x", exist_ok=True)
        os.makedirs(f"{self.fake.root}/200/task/777", exist_ok=True)
        reply = self.ask("proc_nice", 200, 777, "myjob", nice=10)
        self.assertEqual(reply["proc"], {"pid": 200, "action": "nice", "nice": 10})
        self.assertEqual(sorted(t for t, _ in self.nices), [200, 777])
        self.assertTrue(all(n == 10 for _, n in self.nices))
        for bad in (-21, 20, "5", None, True, 1.5):
            with self.assertRaises(admin.AdminError, msg=repr(bad)):
                self.ask("proc_nice", 200, 777, "myjob", nice=bad)

    def test_only_administrators(self):
        with mock.patch.object(admin, "is_admin", return_value=False):
            reply = self.ask("proc_signal", 200, 777, "myjob", signal="KILL")
        self.assertFalse(reply["can"])
        self.assertEqual(self.kills, [])

    def test_the_system_refusing_is_reported_plainly(self):
        with mock.patch.object(admin.os, "kill", side_effect=PermissionError):
            with self.assertRaisesRegex(admin.AdminError, "refused"):
                self.ask("proc_signal", 200, 777, "myjob", signal="TERM")


if __name__ == "__main__":
    unittest.main()


class RealHandle(unittest.TestCase):
    """The pidfd path against a real child process (skipped where the kernel has no pidfd)."""

    @unittest.skipUnless(hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"), "no pidfd here")
    def test_signal_reaches_the_process_only_if_the_start_time_still_matches(self):
        child = subprocess.Popen(["sleep", "30"])
        try:
            real = procs.read_stat(child.pid)
            try:
                os.close(os.pidfd_open(child.pid))
            except OSError:
                self.skipTest("pidfd is not allowed in this sandbox")
            with self.assertRaises(ProcessLookupError):  # a different start time means a different process
                admin.send_signal(child.pid, signal.SIGTERM, real["start"] + 1, procs)
            self.assertIsNone(child.poll())
            admin.send_signal(child.pid, signal.SIGTERM, real["start"], procs)
            self.assertEqual(child.wait(timeout=5), -signal.SIGTERM)
        finally:
            if child.poll() is None:
                child.kill()


class StrictNames(unittest.TestCase):
    def test_trailing_newline_is_not_accepted_in_unit_or_user_names(self):
        self.assertIsNone(admin.UNIT.match("x.service\n"))
        self.assertIsNotNone(admin.UNIT.match("x.service"))
        self.assertIsNone(admin.USER.match("deck\n"))
        self.assertIsNotNone(admin.USER.match("deck"))
