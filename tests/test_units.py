"""Checks on the systemd unit files that unit tests of the Python code cannot see."""
import pathlib
import re
import unittest

UNITS = pathlib.Path(__file__).resolve().parent.parent / "systemd"


class WritablePaths(unittest.TestCase):
    def test_paths_that_may_not_exist_are_marked_optional(self):
        """A path in ReadWritePaths that does not exist stops the service from starting at all
        ("Failed to set up mount namespacing"). ufw creates /var/lib/ufw and /lib/ufw only when it is first
        used, so on a server where ufw was installed but never switched on they are missing."""
        text = (UNITS / "tuxdeck-admin@.service").read_text()
        line = re.search(r"(?m)^ReadWritePaths=(.*)$", text).group(1).split()
        optional = {p for p in line if p.startswith("-")}
        for path in ("/etc/ufw", "/lib/ufw", "/var/lib/ufw"):
            self.assertIn("-" + path, optional, path)

    def test_no_unit_lists_a_writable_path_that_the_installer_does_not_create(self):
        for unit in UNITS.glob("*.service"):
            for line in re.findall(r"(?m)^ReadWritePaths=(.*)$", unit.read_text()):
                for path in line.split():
                    if path.startswith("-"):
                        continue
                    self.assertIn(path, ("/etc/tuxdeck",), f"{unit.name}: {path} must exist or be marked optional with '-'")


if __name__ == "__main__":
    unittest.main()
