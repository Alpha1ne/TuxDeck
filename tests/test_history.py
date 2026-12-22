"""History store: saving readings, averaging them into chart points, gaps, and bad input."""
import importlib.util
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("history", os.path.join(HERE, "..", "app", "history.py"))
history = importlib.util.module_from_spec(spec)
spec.loader.exec_module(history)

NOW = 1_800_000_000


def sample(cpu=10, ram=40, disk=50, load=0.5, net_in=100, net_out=50):
    return {"cpu_percent": cpu, "ram_percent": ram, "disk_percent": disk, "load": [load, 0, 0],
            "net_in": net_in, "net_out": net_out}


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "history.db")

    def tearDown(self):
        self.dir.cleanup()

    def fill(self, minutes, **kw):
        for i in range(minutes * 2):
            history.store(sample(**kw), self.path, now=NOW - (minutes * 60) + i * 30)

    def test_missing_file_and_bad_ranges(self):
        self.assertEqual(history.read(24, self.path, NOW), {"error": "missing"})
        self.fill(5)
        for bad in (0, 2, "x", None, -1, 10**9):
            self.assertEqual(history.read(bad, self.path, NOW), {"error": "unreadable"})

    def test_one_hour_keeps_every_reading_and_averages(self):
        self.fill(60, cpu=20)
        result = history.read(1, self.path, NOW)
        self.assertEqual(result["bucket"], 30)
        self.assertGreaterEqual(len(result["points"]), 118)
        self.assertEqual(result["points"][0][1], 20.0)
        self.assertEqual(result["summary"]["cpu"], {"avg": 20.0, "max": 20.0})
        self.assertEqual(result["first"], NOW - 3600)

    def test_a_long_range_is_averaged_into_few_points(self):
        for day in range(7):
            for i in range(0, 24 * 120, 20):
                history.store(sample(cpu=10 + day), self.path, now=NOW - 7 * 86400 + day * 86400 + i * 30)
        result = history.read(168, self.path, NOW)
        self.assertLessEqual(len(result["points"]), history.POINTS + 5)
        self.assertEqual(result["bucket"], 2520)
        self.assertAlmostEqual(result["summary"]["cpu"]["avg"], 13, delta=0.5)
        self.assertEqual(result["summary"]["cpu"]["max"], 16)

    def test_peaks_are_kept_when_averaging(self):
        self.fill(60, cpu=10, net_in=100)
        history.store(sample(cpu=95, net_in=9000), self.path, now=NOW - 1800 + 7)
        result = history.read(6, self.path, NOW)
        self.assertEqual(result["summary"]["cpu"]["max"], 95)
        self.assertEqual(result["summary"]["net_in"]["max"], 9000)
        self.assertLess(result["summary"]["cpu"]["avg"], 20)

    def test_a_gap_becomes_none_so_the_chart_breaks_the_line(self):
        for t in (NOW - 3000, NOW - 2970, NOW - 2940, NOW - 300, NOW - 270):
            history.store(sample(), self.path, now=t)
        points = history.read(1, self.path, NOW)["points"]
        self.assertIn(None, points)
        self.assertEqual(points.index(None), 3)

    def test_old_readings_are_deleted_once_an_hour(self):
        old = NOW - (history.KEEP_DAYS + 1) * 86400
        history.store(sample(), self.path, now=old)
        hour = NOW - NOW % 3600  # the first reading of an hour does the clean-up
        history.store(sample(), self.path, now=hour)
        import sqlite3
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM samples WHERE ts < ?", (old + 1,)).fetchone()[0], 0)

    def test_a_corrupt_file_is_reported_not_raised(self):
        with open(self.path, "wb") as f:
            f.write(b"this is not a database" * 50)
        self.assertEqual(history.read(1, self.path, NOW), {"error": "unreadable"})

    def test_reading_while_the_file_is_read_only_works(self):
        self.fill(10)
        os.chmod(self.path, 0o444)
        self.assertIn("points", history.read(1, self.path, NOW))


if __name__ == "__main__":
    unittest.main()
