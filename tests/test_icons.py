"""The bundled brand logos: every mapped file exists and is plain shapes only."""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BAD = re.compile(r"<script|<foreignObject|<image|<iframe|\son\w+\s*=|javascript:|xlink:href|\shref=|@import", re.I)


def table(name):
    text = (ROOT / "static" / "icons.js").read_text()
    return json.loads(re.search(rf"const {name} = (\{{.*?\}});", text, re.S).group(1))


class IconTests(unittest.TestCase):
    def test_every_mapped_logo_exists_and_is_plain(self):
        files = set(table("TOOL_ICON").values())
        self.assertGreater(len(files), 40)
        for name in files:
            svg = (ROOT / "static" / "icons" / f"{name}.svg").read_text()
            self.assertTrue(svg.lstrip().startswith("<svg"), name)
            self.assertIsNone(BAD.search(svg), name)
            self.assertLess(len(svg), 60000, name)

    def test_service_and_package_names_point_at_tools_with_logos(self):
        tools = table("TOOL_ICON")
        for mapping in ("UNIT_TOOL", "PKG_TOOL"):
            for key, tool in table(mapping).items():
                self.assertIn(tool, tools, f"{mapping}[{key}]")
        self.assertEqual(table("UNIT_TOOL").get("docker"), "docker")
        self.assertEqual(table("PKG_TOOL").get("jenkins"), "jenkins")

    def test_every_logo_file_is_used(self):
        used = set(table("TOOL_ICON").values())
        on_disk = {p.stem for p in (ROOT / "static" / "icons").glob("*.svg")}
        self.assertEqual(used, on_disk)


if __name__ == "__main__":
    unittest.main()
