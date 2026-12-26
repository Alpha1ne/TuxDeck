import os
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from app import metrics, server

PROC = {
    "stat": "cpu  100 5 50 1000 20 1 2 3 0 0\ncpu0 50 2 25 500 10 0 1 1 0 0\n",
    "meminfo": "MemTotal:       8000000 kB\nMemFree:        1000000 kB\nMemAvailable:   4000000 kB\nSwapTotal: 100 kB\nSwapFree: 50 kB\n",
    "loadavg": "0.50 0.40 0.30 1/200 1234\n",
    "uptime": "86400.50 170000.00\n",
    "net/dev": "Inter-|   Receive\n face |bytes\n  lo: 5 0 0 0 0 0 0 0 5 0 0 0 0 0 0 0\n eth0: 1000 1 0 0 0 0 0 0 2000 1 0 0 0 0 0 0\n",
    "mounts": "/dev/sda1 / ext4 rw 0 0\ntmpfs /run tmpfs rw 0 0\n/dev/sda1 /mnt/again ext4 rw 0 0\n",
}


def fake_proc(files=PROC):
    folder = tempfile.mkdtemp()
    for name, text in files.items():
        path = os.path.join(folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").write(text)
    return folder


class Render(unittest.TestCase):
    def setUp(self):
        self.patch = mock.patch.object(metrics, "PROC", fake_proc())
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_the_numbers(self):
        text = metrics.render()
        self.assertIn('tuxdeck_cpu_seconds_total{mode="user"} 1', text)
        self.assertIn('tuxdeck_cpu_seconds_total{mode="idle"} 10', text)
        self.assertIn('tuxdeck_memory_bytes{type="available"} 4096000000', text)
        self.assertIn("tuxdeck_load1 0.5", text)
        self.assertIn("tuxdeck_uptime_seconds 86400", text)
        self.assertIn('tuxdeck_network_bytes_total{interface="eth0",direction="transmit"} 2000', text)
        self.assertNotIn('interface="lo"', text)
        self.assertIn("tuxdeck_up 1", text)

    def test_only_real_disks_once(self):
        self.assertEqual(metrics.mounts(), [("/", "ext4")])

    def test_one_broken_file_does_not_break_the_page(self):
        os.remove(os.path.join(metrics.PROC, "loadavg"))
        text = metrics.render()
        self.assertIn("tuxdeck_up 1", text)
        self.assertNotIn("tuxdeck_load1 ", text)

    def test_labels_are_escaped(self):
        self.assertEqual(metrics.line("m", 1, a='x"y\\z\n'), 'm{a="x\\"y\\\\z\\n"} 1')

    def test_every_sample_has_help_and_type(self):
        names = {l.split("{")[0].split(" ")[0] for l in metrics.render().splitlines() if l and not l.startswith("#")}
        for name in names:
            self.assertIn(f"# TYPE {name} ", metrics.render(), name)

    def test_token_rules(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "t")
        self.assertIsNone(metrics.read_token(path))
        open(path, "w").write("short\n")
        self.assertIsNone(metrics.read_token(path))
        open(path, "w").write("a" * 30 + "\n")
        self.assertEqual(metrics.read_token(path), "a" * 30)


class Route(unittest.TestCase):
    def setUp(self):
        self.proc = mock.patch.object(metrics, "PROC", fake_proc())
        self.proc.start()
        self.addCleanup(self.proc.stop)
        self.folder = tempfile.mkdtemp()
        self.path = os.path.join(self.folder, "token")
        patch = mock.patch.object(server, "METRICS_TOKEN_FILE", self.path)
        patch.start()
        self.addCleanup(patch.stop)
        server.metric_failures.clear()
        self.client = TestClient(server.app)

    def test_off_without_a_token(self):
        self.assertEqual(self.client.get("/metrics").status_code, 404)

    def test_needs_the_right_token(self):
        open(self.path, "w").write("s3cret-" * 6)
        self.assertEqual(self.client.get("/metrics").status_code, 401)
        self.assertEqual(self.client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code, 401)
        self.assertEqual(self.client.get("/metrics", headers={"Authorization": "Basic " + "s3cret-" * 6}).status_code, 401)
        ok = self.client.get("/metrics", headers={"Authorization": "Bearer " + "s3cret-" * 6})
        self.assertEqual(ok.status_code, 200)
        self.assertIn("tuxdeck_cpu_seconds_total", ok.text)
        self.assertIn("tuxdeck_dashboard_sessions", ok.text)

    def test_wrong_tokens_are_rate_limited(self):
        open(self.path, "w").write("s3cret-" * 6)
        codes = [self.client.get("/metrics", headers={"Authorization": "Bearer nope"}).status_code for _ in range(server.MAX_FAILURES + 2)]
        self.assertEqual(codes[-1], 429)
        # even the right token waits, so guessing cannot be tried in a loop
        self.assertEqual(self.client.get("/metrics", headers={"Authorization": "Bearer " + "s3cret-" * 6}).status_code, 429)


if __name__ == "__main__":
    unittest.main()
