"""Live numbers on the Servers page: parsing, rates, and above all when the token may be sent."""
import hashlib
import os
import pathlib
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

APP = pathlib.Path(__file__).resolve().parent.parent / "app"
sys.path.insert(0, str(APP))
import bridge  # noqa: E402
import metrics  # noqa: E402

TOKEN = "T" * 8 + "0123456789abcdefghijklmn"


def reading(cpu_idle, cpu_user, rx, tx, available=250):
    return "\n".join([
        '# HELP x y', 'tuxdeck_cpu_seconds_total{mode="user"} %s' % cpu_user, 'tuxdeck_cpu_seconds_total{mode="idle"} %s' % cpu_idle,
        'tuxdeck_cpu_seconds_total{mode="iowait"} 0',
        'tuxdeck_memory_bytes{type="total"} 1000', 'tuxdeck_memory_bytes{type="available"} %s' % available,
        'tuxdeck_disk_bytes{mount="/",fstype="ext4",type="total"} 2000', 'tuxdeck_disk_bytes{mount="/",fstype="ext4",type="used"} 500',
        'tuxdeck_disk_bytes{mount="/data",fstype="ext4",type="total"} 9000', 'tuxdeck_disk_bytes{mount="/data",fstype="ext4",type="used"} 9000',
        'tuxdeck_load1 0.52', 'tuxdeck_uptime_seconds 86400', 'tuxdeck_info{hostname="web-1"} 1',
        'tuxdeck_network_bytes_total{interface="lo",direction="receive"} 999999',
        'tuxdeck_network_bytes_total{interface="eth0",direction="receive"} %s' % rx,
        'tuxdeck_network_bytes_total{interface="eth0",direction="transmit"} %s' % tx, ""])


class Numbers(unittest.TestCase):
    def test_parse_handles_labels_comments_and_junk(self):
        parsed = bridge.parse_metrics('# c\nnot a metric\nx{a="1",b="q\\"z"} 2.5\ny 3\nz{a="1"} nan-ish\n')
        self.assertEqual(parsed["x"], [({"a": "1", "b": 'q\\"z'}, 2.5)])
        self.assertEqual(parsed["y"], [({}, 3.0)])
        self.assertNotIn("z", parsed)

    def test_rates_and_percentages_from_two_readings(self):
        first = bridge.parse_metrics(reading(cpu_idle=100, cpu_user=100, rx=1000, tx=500))
        second = bridge.parse_metrics(reading(cpu_idle=180, cpu_user=120, rx=3000, tx=1500))
        out = bridge.summarise_metrics(first, second, 2.0)
        self.assertEqual(out["cpu"], 20.0)          # 20 busy of 100 more seconds
        self.assertEqual(out["ram"], 75.0)
        self.assertEqual((out["disk"], out["disk_mount"]), (25.0, "/"))   # "/" wins over the bigger /data
        self.assertEqual((out["net_in"], out["net_out"]), (1000, 500))    # loopback ignored
        self.assertEqual((out["load"], out["uptime"], out["hostname"]), (0.52, 86400, "web-1"))

    def test_missing_pieces_are_left_out_not_invented(self):
        out = bridge.summarise_metrics({}, bridge.parse_metrics("tuxdeck_load1 1\n"), 1.0)
        self.assertEqual(out["load"], 1.0)
        for key in ("cpu", "ram", "disk"):
            self.assertNotIn(key, out)

    def test_it_reads_what_the_real_metrics_page_prints(self):
        parsed = bridge.parse_metrics(metrics.render())
        out = bridge.summarise_metrics(parsed, bridge.parse_metrics(metrics.render()), 1.0)
        self.assertIn("ram", out)
        self.assertIn("hostname", out)


@unittest.skipUnless(shutil.which("openssl"), "openssl is not installed")
class TokenSafety(unittest.TestCase):
    """A real local TLS server with a self-signed certificate records what it receives."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        key, crt = os.path.join(cls.dir.name, "k.pem"), os.path.join(cls.dir.name, "c.pem")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", crt, "-days", "2",
                        "-subj", "/CN=localhost"], check=True, capture_output=True)
        cls.crt, cls.key = crt, key
        der = ssl.PEM_cert_to_DER_cert(open(crt).read())
        cls.fingerprint = hashlib.sha256(der).hexdigest()

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def serve(self, status="200 OK", body=None):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.crt, self.key)
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(5)
        self.received = []
        payload = (body if body is not None else reading(1, 1, 1, 1)).encode()

        def run():
            listener.settimeout(8)
            try:
                while True:
                    raw, _ = listener.accept()
                    try:
                        with context.wrap_socket(raw, server_side=True) as tls:
                            tls.settimeout(2)
                            data = tls.recv(4096)
                            self.received.append(data)
                            if data:
                                tls.sendall(f"HTTP/1.1 {status}\r\nContent-Length: {len(payload)}\r\n\r\n".encode() + payload)
                    except (OSError, ssl.SSLError):
                        pass
            except OSError:
                pass
        threading.Thread(target=run, daemon=True).start()
        self.addCleanup(listener.close)
        return listener.getsockname()[1]

    def test_token_goes_only_to_the_pinned_certificate(self):
        port = self.serve()
        parsed, error = bridge.fetch_metrics("127.0.0.1", port, TOKEN, pin=self.fingerprint)
        self.assertEqual(error, "")
        self.assertIn("tuxdeck_load1", parsed)
        self.assertIn(f"Authorization: Bearer {TOKEN}".encode(), self.received[0])

    def test_a_different_certificate_gets_nothing(self):
        port = self.serve()
        parsed, error = bridge.fetch_metrics("127.0.0.1", port, TOKEN, pin="0" * 64)
        self.assertEqual((parsed, error), (None, "certificate"))
        self.assertTrue(all(TOKEN.encode() not in part for part in self.received))
        self.assertTrue(all(part == b"" for part in self.received))  # not even a request line

    def test_without_a_pin_a_self_signed_server_gets_nothing(self):
        port = self.serve()
        item = {"host": "127.0.0.1", "port": port, "token": TOKEN}
        with mock.patch.object(bridge, "probe_one", return_value={"host": "127.0.0.1", "port": port, "up": True, "tuxdeck": True,
                                                                  "trusted": False, "fingerprint": self.fingerprint}):
            result = bridge.probe_servers([item])[0]
        self.assertEqual(result["metrics_error"], "certificate")
        self.assertTrue(all(TOKEN.encode() not in part for part in self.received))

    def test_probe_with_the_right_pin_returns_live_numbers(self):
        port = self.serve(body=reading(1, 1, 1, 1))
        with mock.patch.object(bridge.time, "sleep"):
            item = {"host": "127.0.0.1", "port": port, "token": TOKEN, "pin": self.fingerprint}
            with mock.patch.object(bridge, "probe_one", return_value={"host": "127.0.0.1", "port": port, "up": True, "tuxdeck": True,
                                                                      "trusted": False, "fingerprint": self.fingerprint}):
                result = bridge.probe_servers([item])[0]
        self.assertIn("metrics", result, result)
        self.assertEqual(result["metrics"]["hostname"], "web-1")

    def test_server_answers_are_translated(self):
        for status, expected in (("401 Unauthorized", "token"), ("404 Not Found", "off"), ("429 Too Many Requests", "limited"), ("500 Oops", "failed")):
            port = self.serve(status=status, body="no")
            self.assertEqual(bridge.fetch_metrics("127.0.0.1", port, TOKEN, pin=self.fingerprint), (None, expected), status)

    def test_the_token_is_never_in_the_result(self):
        port = self.serve(status="401 Unauthorized", body="no")
        item = {"host": "127.0.0.1", "port": port, "token": TOKEN, "pin": self.fingerprint}
        with mock.patch.object(bridge, "probe_one", return_value={"host": "127.0.0.1", "port": port, "up": True, "tuxdeck": True,
                                                                  "trusted": False, "fingerprint": self.fingerprint}):
            result = bridge.probe_servers([item])[0]
        self.assertNotIn(TOKEN, repr(result))
        self.assertEqual(result["metrics_error"], "token")


class Inputs(unittest.TestCase):
    def test_a_bad_token_or_pin_is_dropped_before_anything_is_sent(self):
        seen = []
        with mock.patch.object(bridge, "probe_one", return_value={"host": "h", "port": 1, "up": True, "tuxdeck": True, "trusted": True, "fingerprint": "a" * 64}), \
                mock.patch.object(bridge, "live_numbers", side_effect=lambda *a: seen.append(a) or {}):
            bridge.probe_servers([{"host": "h", "port": 1, "token": "short"}, {"host": "h", "port": 1, "token": "bad token with spaces and more than 24"},
                                  {"host": "h", "port": 1, "token": "x\r\nInjected: 1" + "y" * 30}, {"host": "h", "port": 1, "token": 5}])
            self.assertEqual(seen, [])
            bridge.probe_servers([{"host": "h", "port": 1, "token": TOKEN, "pin": "NOTAPIN"}])
        self.assertEqual(seen[0][1:4], (1, TOKEN, ""))  # a junk pin becomes "no pin"

    def test_not_tuxdeck_or_down_servers_never_get_a_token(self):
        with mock.patch.object(bridge, "probe_one", return_value={"host": "h", "port": 1, "up": True, "tuxdeck": False, "trusted": True, "fingerprint": ""}), \
                mock.patch.object(bridge, "live_numbers") as live:
            bridge.probe_servers([{"host": "h", "port": 1, "token": TOKEN}])
        live.assert_not_called()


if __name__ == "__main__":
    unittest.main()
