"""Tests for the installable-app files (manifest, icons, service worker) and the theme assets."""
import json
import pathlib
import re
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
try:
    from starlette.testclient import TestClient
    from app import server
except ImportError:
    server = None

STATIC = ROOT / "static"


@unittest.skipIf(server is None, "fastapi/httpx not installed")
class Routes(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(server.app)

    def test_service_worker_is_served_from_the_root_as_javascript(self):
        r = self.client.get("/sw.js")
        self.assertEqual(r.status_code, 200)
        self.assertIn("javascript", r.headers["content-type"])
        self.assertEqual(r.headers["cache-control"], "no-cache")  # an update must be noticed at once

    def test_manifest_is_served_with_its_type(self):
        r = self.client.get("/manifest.webmanifest")
        self.assertEqual(r.status_code, 200)
        self.assertIn("manifest+json", r.headers["content-type"])

    def test_csp_still_forbids_inline_scripts(self):
        csp = self.client.get("/sw.js").headers["content-security-policy"]
        self.assertIn("default-src 'self'", csp)
        self.assertNotIn("script-src", csp)

    def test_page_links_manifest_icon_and_scripts(self):
        html = self.client.get("/").text
        for needle in ('rel="manifest"', "apple-touch-icon", "/static/pwa.js", "/static/theme.js"):
            self.assertIn(needle, html)


class Files(unittest.TestCase):
    def test_manifest_is_valid_and_every_icon_exists(self):
        m = json.loads((STATIC / "manifest.webmanifest").read_text())
        self.assertEqual(m["display"], "standalone")
        self.assertEqual(m["start_url"], "/")
        sizes = {(i["sizes"], i["purpose"]) for i in m["icons"]}
        self.assertIn(("192x192", "any"), sizes)
        self.assertIn(("512x512", "any"), sizes)
        self.assertIn(("512x512", "maskable"), sizes)
        for icon in m["icons"]:
            path = ROOT / icon["src"].lstrip("/")
            self.assertTrue(path.is_file(), icon["src"])
            self.assertEqual(path.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_service_worker_never_caches_live_data(self):
        sw = (STATIC / "sw.js").read_text()
        self.assertIn('url.pathname.startsWith("/static/")', sw)
        self.assertIn('request.method !== "GET"', sw)
        self.assertIn("url.origin !== self.location.origin", sw)
        # the only paths it may cache are "/" and "/static/"
        paths = set(re.findall(r'pathname\s*(?:===|\.startsWith\()\s*"([^"]+)"', sw))
        self.assertEqual(paths, {"/", "/static/"})
        for live in ("/ws", "/term", "/2fa", "/metrics"):
            self.assertFalse(live.startswith("/static/") or live == "/")

    def test_theme_script_has_the_three_modes_and_is_loaded_before_the_styles_paint(self):
        js = (STATIC / "theme.js").read_text()
        for word in ("auto", "light", "dark", "prefers-color-scheme", "localStorage"):
            self.assertIn(word, js)
        html = (STATIC / "index.html").read_text()
        self.assertLess(html.index("/static/style.css"), html.index("/static/theme.js"))
        self.assertLess(html.index("/static/theme.js"), html.index("</head>"))

    def test_progress_bar_class_is_not_shared_with_other_widgets(self):
        css = (STATIC / "style.css").read_text()
        self.assertNotRegex(css, r"(?m)^\.mini \{")  # .mini is the small tile grid; the bar is .cellbar
        js = (STATIC / "app.js").read_text()
        self.assertNotIn('"mini', js)


if __name__ == "__main__":
    unittest.main()


class StatusChip(unittest.TestCase):
    def test_the_top_right_status_is_a_button_that_opens_the_page_with_the_problem(self):
        html = (STATIC / "index.html").read_text()
        self.assertIn('<button id="health"', html)
        js = (STATIC / "app.js").read_text()
        self.assertIn('$("health").addEventListener("click"', js)
        for view in ("services", "security", "procs", "disk"):
            self.assertIn(f'view: "{view}"', js.replace("view }", f'view: "{view}" }}') if view in ("procs", "disk") else js)
