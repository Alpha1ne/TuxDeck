"""Tests for the tools and services finder (app/inventory.py). Run: python3 -m unittest discover tests"""
import json
import os
import pathlib
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from app import inventory as inv  # noqa: E402

HISTORY = """Start-Date: 2026-12-01  09:00:00
Commandline: apt install -y nginx
Requested-By: ubuntu (1000)
Install: nginx:amd64 (1.24.0-2ubuntu7), nginx-common:amd64 (1.24.0-2ubuntu7, automatic)
End-Date: 2026-12-01  09:00:20

Start-Date: 2026-12-05  10:30:00
Commandline: apt install docker.io jq
Requested-By: athul (1001)
Install: docker.io:amd64 (24.0.7), containerd:amd64 (1.7.12, automatic), jq:amd64 (1.7.1)
End-Date: 2026-12-05  10:31:00

Start-Date: 2026-12-06  08:00:00
Commandline: apt purge jq
Requested-By: athul (1001)
Purge: jq:amd64 (1.7.1)
End-Date: 2026-12-06  08:00:05

Start-Date: 2026-12-07  07:00:00
Commandline: /usr/bin/unattended-upgrade
Install: fail2ban:amd64 (1.0.2)
End-Date: 2026-12-07  07:00:05
"""


def entry(**changes):
    base = inv._t("demo", "Demo", inv.WEB, "A demo tool", ["demo"], units=["demo.service"], pkgs=["demo"], ports=[8080], procs=["demod"])
    base.update(changes)
    return base


def build(tool=None, units=None, packages=None, snaps=None, binary=None, version=None, names=None, java=None, listening=None):
    return inv.build_tool(tool or entry(), units or {}, packages or {}, snaps or {}, binary, version,
                          names or {}, java or [], listening or {})


def unit(active="active", sub="running", load="loaded", **more):
    return {"LoadState": load, "ActiveState": active, "SubState": sub, "UnitFileState": "enabled", **more}


class Parsers(unittest.TestCase):
    def test_versions_are_found_in_common_outputs(self):
        for text, expected in (("Docker version 26.1.3, build b72abbb", "26.1.3"), ("nginx version: nginx/1.24.0 (Ubuntu)", "1.24.0"),
                               ('openjdk version "17.0.9" 2023-10-17', "17.0.9"), ("Terraform v1.7.0\non linux_amd64", "1.7.0"),
                               ("ansible [core 2.16.3]\n  config file = None", "2.16.3"), ("aws-cli/2.15.0 Python/3.11.6", "2.15.0"),
                               ("Client Version: v1.29.1", "1.29.1"), ("no numbers here", None), ("", None)):
            self.assertEqual(inv.extract_version(text), expected, text)

    def test_package_versions_lose_epoch_and_distro_suffix(self):
        self.assertEqual(inv.package_version("5:26.1.0-1~ubuntu.24.04~noble"), "26.1.0")
        self.assertEqual(inv.package_version("1:10.11.6-0ubuntu0.24.04.1"), "10.11.6")
        self.assertEqual(inv.package_version("2.426.2"), "2.426.2")
        self.assertEqual(inv.package_version("20240101"), "20240101")

    def test_search_path_drops_relative_entries_and_expands_home(self):
        path = inv.search_path({"PATH": "/opt/x/bin::.:bin:/usr/bin", "HOME": "/home/ann"}, ("~/.local/bin", "/snap/bin"))
        self.assertEqual(path.split(":"), ["/opt/x/bin", "/usr/bin", "/home/ann/.local/bin", "/snap/bin"])

    def test_text_from_files_is_made_printable(self):
        self.assertEqual(inv.clean("a\nb\x1b[31mc\x00"), "a b [31mc")
        self.assertEqual(len(inv.clean("x" * 500)), 200)

    def test_systemctl_show_blocks(self):
        text = "Id=docker.service\nActiveState=active\nSubState=running\n\nId=jenkins.service\nLoadState=not-found\n"
        blocks = inv.parse_show(text)
        self.assertEqual([b["Id"] for b in blocks], ["docker.service", "jenkins.service"])
        self.assertEqual(blocks[0]["SubState"], "running")

    def test_dpkg_lists_only_fully_installed_packages(self):
        text = "nginx\t1.24.0-2\tii \nold\t1.0\trc \nlibc6:amd64\t2.39\tii \nbroken\t1\tiU \n"
        self.assertEqual(inv.parse_dpkg(text), {"nginx": "1.24.0-2", "libc6": "2.39"})

    def test_package_names_can_use_wildcards_and_keep_their_order(self):
        installed = {"postgresql-16": "16.2", "postgresql": "16+257", "openjdk-17-jre-headless": "17.0.9"}
        self.assertEqual(inv.match_package(["postgresql", "postgresql-[0-9]*"], installed), ("postgresql", "16+257"))
        self.assertEqual(inv.match_package(["postgresql-[0-9]*"], installed), ("postgresql-16", "16.2"))
        self.assertEqual(inv.match_package(["openjdk-*-jre-headless"], installed)[0], "openjdk-17-jre-headless")
        self.assertIsNone(inv.match_package(["nginx"], installed))

    def test_snap_list_skips_base_snaps(self):
        text = ("Name Version Rev Tracking Publisher Notes\n"
                "core22 20240111 1122 latest/stable canonical** base\n"
                "snapd 2.61 21184 latest/stable canonical** snapd\n"
                "amazon-ssm-agent 3.3.0 9881 latest/stable aws✓ classic\n"
                "gnome-42-2204 0+git 176 latest/stable canonical** -\n")
        rows = inv.parse_snap(text)
        self.assertEqual([r["name"] for r in rows], ["amazon-ssm-agent"])
        self.assertEqual(rows[0]["publisher"], "aws✓")

    def test_docker_lines_skip_garbage_and_clean_names(self):
        text = (json.dumps({"Names": "web\nevil", "Image": "nginx:1.25", "State": "running", "Status": "Up 2 hours", "Ports": "0.0.0.0:80->80/tcp"})
                + "\nnot json\n[1,2]\n" + json.dumps({"Names": "db", "Image": "postgres", "State": "exited", "Status": "Exited (0)", "Ports": ""}))
        rows = inv.parse_docker(text)
        self.assertEqual([r["name"] for r in rows], ["web evil", "db"])
        self.assertEqual(rows[0]["ports"], "0.0.0.0:80->80/tcp")

    def test_memory_is_only_reported_when_systemd_counts_it(self):
        self.assertEqual(inv.memory_mb("104857600"), 100.0)
        for value in ("[not set]", "", "18446744073709551615"):
            self.assertIsNone(inv.memory_mb(value))


class AddedSoftware(unittest.TestCase):
    def test_apt_history_shows_what_people_asked_for(self):
        events = inv.parse_apt_history(HISTORY)
        self.assertEqual(len(events), 4)
        installed = {"nginx": "1.24.0-2ubuntu7", "nginx-common": "1.24.0", "docker.io": "24.0.7", "containerd": "1.7.12", "fail2ban": "1.0.2"}
        rows = inv.user_installed(events, installed)
        self.assertEqual([r["name"] for r in rows], ["fail2ban", "docker.io", "nginx"])  # newest first; jq purged; dependencies left out
        by_name = {r["name"]: r for r in rows}
        self.assertEqual(by_name["docker.io"]["by"], "athul")
        self.assertEqual(by_name["nginx"]["by"], "ubuntu")
        self.assertEqual(by_name["fail2ban"]["by"], "root")  # no Requested-By line
        self.assertEqual(by_name["docker.io"]["command"], "apt install docker.io jq")

    def test_packages_that_are_gone_are_not_listed(self):
        rows = inv.user_installed(inv.parse_apt_history(HISTORY), {"nginx": "1.24.0"})
        self.assertEqual([r["name"] for r in rows], ["nginx"])

    def test_history_files_are_read_oldest_first(self):
        import gzip
        with tempfile.TemporaryDirectory() as folder:
            def write(name, text):
                path = os.path.join(folder, name)
                with (gzip.open(path, "wt") if name.endswith(".gz") else open(path, "w")) as handle:
                    handle.write(text)
            write("history.log.2.gz", "Start-Date: 2026-10-01  10:00:00\nCommandline: apt install a\nInstall: a:amd64 (1)\n")
            write("history.log.1.gz", "Start-Date: 2026-11-01  10:00:00\nCommandline: apt purge a\nPurge: a:amd64 (1)\n")
            write("history.log", "Start-Date: 2026-12-01  10:00:00\nCommandline: apt install b\nInstall: b:amd64 (2)\n")
            events = inv.parse_apt_history(inv.read_history(folder))
            self.assertEqual([e["date"] for e in events], ["2026-10-01 10:00:00", "2026-11-01 10:00:00", "2026-12-01 10:00:00"])
            rows = inv.user_installed(events, {"a": "1", "b": "2"})
            self.assertEqual([r["name"] for r in rows], ["b"])  # a was purged later

    def test_missing_history_is_not_an_error(self):
        self.assertEqual(inv.read_history("/nonexistent-folder").strip(), "")


class Status(unittest.TestCase):
    def test_not_installed_gives_nothing(self):
        self.assertIsNone(build())
        self.assertIsNone(build(units={"demo.service": unit(load="not-found")}))

    def test_running_service_with_package_and_port(self):
        tool = build(units={"demo.service": unit(MainPID="812", MemoryCurrent="52428800", NRestarts="2",
                                                 ActiveEnterTimestamp="Thu 2026-12-10 11:57:23 UTC")},
                     packages={"demo": "5:2.4.1-1~ubuntu"}, binary=("demo", "/usr/bin/demo"),
                     listening={8080: {"protocols": ["tcp"], "scope": "network"}, 9999: {"protocols": ["tcp"], "scope": "network"}})
        self.assertEqual((tool["status"], tool["version"], tool["managed"]), ("running", "2.4.1", True))
        self.assertEqual(tool["ports"], [{"port": 8080, "protocol": "TCP", "scope": "network"}])  # 9999 is not this tool's port
        self.assertEqual(tool["units"][0]["pid"], 812)
        self.assertEqual(tool["units"][0]["memory_mb"], 50.0)
        self.assertEqual(tool["units"][0]["restarts"], 2)
        self.assertEqual(tool["enabled"], "enabled")
        self.assertTrue(any(line.startswith("package demo") for line in tool["evidence"]))

    def test_ports_are_not_claimed_while_the_service_is_stopped(self):
        tool = build(units={"demo.service": unit(active="inactive", sub="dead")}, packages={"demo": "1.0"},
                     listening={8080: {"protocols": ["tcp"], "scope": "network"}})
        self.assertEqual((tool["status"], tool["ports"]), ("stopped", []))

    def test_failed_beats_stopped(self):
        tool = build(units={"demo.service": unit(active="failed", sub="failed")}, packages={"demo": "1.0"})
        self.assertEqual(tool["status"], "failed")

    def test_program_without_a_service_is_just_installed(self):
        tool = build(binary=("demo", "/usr/local/bin/demo"), version="3.1.4")
        self.assertEqual((tool["status"], tool["version"], tool["path"], tool["units"]), ("installed", "3.1.4", "/usr/local/bin/demo", []))

    def test_a_running_process_counts_even_without_a_service(self):
        tool = build(names={"demod": [4242]})
        self.assertEqual((tool["status"], tool["managed"]), ("running", False))
        self.assertIn("process demod (pid 4242)", tool["evidence"])

    def test_java_programs_are_found_by_their_command_line(self):
        jenkins = inv._t("jenkins", "Jenkins", inv.CICD, "CI", [], version=None, units=["jenkins.service"], pkgs=["jenkins"], ports=[8080], cmd=["jenkins.war"])
        tool = build(jenkins, java=["java -jar /opt/jenkins.war --httpPort=8080"], listening={8080: {"protocols": ["tcp"], "scope": "network"}})
        self.assertEqual(tool["status"], "running")
        self.assertEqual(tool["ports"][0]["port"], 8080)
        self.assertIsNone(build(jenkins, java=["java -jar other.jar"]))

    def test_snap_versions_are_used(self):
        tool = build(entry(snaps=["demo"], pkgs=[]), snaps={"demo": "4.5.6"})
        self.assertEqual((tool["version"], tool["snap"]), ("4.5.6", "demo"))

    def test_catalog_is_consistent(self):
        ids = [e["id"] for e in inv.CATALOG]
        self.assertEqual(len(ids), len(set(ids)), "duplicate ids")
        for e in inv.CATALOG:
            self.assertTrue(e["bins"] or e["units"] or e["pkgs"] or e["procs"] or e["cmd"] or e["snaps"], e["id"])
            self.assertTrue(all(isinstance(p, int) and 0 < p < 65536 for p in e["ports"]), e["id"])
            self.assertTrue(all(u.endswith((".service", ".socket")) for u in e["units"]), e["id"])
            self.assertTrue(all(b == os.path.basename(b) for b in e["bins"]), e["id"])  # names only, never paths
            self.assertTrue(e["version"] is None or all(isinstance(a, str) for a in e["version"]), e["id"])


class Refine(unittest.TestCase):
    def tool(self, conf):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        if conf is not None:
            os.makedirs(os.path.join(directory.name, "ufw"))
            with open(os.path.join(directory.name, "ufw", "ufw.conf"), "w") as handle:
                handle.write(conf)
        return inv.refine({"id": "ufw", "status": "running", "note": ""}, etc=directory.name)

    def test_loaded_service_with_the_firewall_off_is_stopped(self):
        found = self.tool("# comment\nENABLED=no\nLOGLEVEL=low\n")
        self.assertEqual(found["status"], "stopped")
        self.assertIn("switched off", found["note"])

    def test_firewall_on_stays_running(self):
        found = self.tool("ENABLED=yes\n")
        self.assertEqual(found["status"], "running")
        self.assertEqual(found["note"], "")

    def test_unreadable_config_keeps_the_status_and_explains(self):
        found = self.tool(None)
        self.assertEqual(found["status"], "running")
        self.assertIn("sudo ufw status", found["note"])

    def test_other_tools_are_untouched(self):
        item = {"id": "git", "status": "installed", "note": ""}
        self.assertEqual(inv.refine(dict(item)), item)


class FakeServer(unittest.TestCase):
    """A scan against fake programs and a fake /proc."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.bin = os.path.join(self.directory.name, "bin")
        self.proc = os.path.join(self.directory.name, "proc")
        os.makedirs(self.bin)
        os.makedirs(self.proc)

    def program(self, name, body):
        path = os.path.join(self.bin, name)
        with open(path, "w") as handle:
            handle.write("#!/bin/sh\n" + body)
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        return path

    def process(self, pid, name):
        os.makedirs(os.path.join(self.proc, str(pid)))
        with open(os.path.join(self.proc, str(pid), "comm"), "w") as handle:
            handle.write(name + "\n")

    def scan(self, ports=None):
        return inv.scan(ports, {"PATH": self.bin, "HOME": self.directory.name}, extra_dirs=(),
                        history_dir=os.path.join(self.directory.name, "none"), proc_root=self.proc)

    def test_empty_server(self):
        result = self.scan()
        self.assertEqual((result["tools"], result["added"]), ([], []))
        self.assertTrue(result["notes"])  # no package manager, no systemd

    def test_docker_with_containers(self):
        rows = [{"Names": "web", "Image": "nginx", "State": "running", "Status": "Up 1 hour", "Ports": "80/tcp"}]
        self.program("docker", 'case "$1" in --version) echo "Docker version 26.1.3, build abc";; '
                               'ps) echo \'' + json.dumps(rows[0]) + "';; esac\n")
        tool = self.scan()["tools"][0]
        self.assertEqual((tool["id"], tool["status"], tool["version"]), ("docker", "installed", "26.1.3"))
        self.assertEqual(tool["containers"][0]["name"], "web")
        self.assertEqual(tool["note"], "")

    def test_docker_engine_process_and_port(self):
        self.program("docker", 'echo "Docker version 25.0.0"\n')
        self.process(77, "dockerd")
        ports = [{"port": 2375, "protocol": "tcp", "addresses": ["0.0.0.0"], "scope": "network"}]
        tool = self.scan(ports)["tools"][0]
        self.assertEqual(tool["status"], "running")
        self.assertEqual(tool["ports"], [{"port": 2375, "protocol": "TCP", "scope": "network"}])

    def test_docker_permission_problem_is_explained(self):
        self.program("docker", 'case "$1" in ps) echo "permission denied while trying to connect to the docker API" >&2; exit 1;; '
                               '*) echo "Docker version 26.1.3";; esac\n')
        tool = self.scan()["tools"][0]
        self.assertIsNone(tool["containers"])
        self.assertIn("not allowed to talk to Docker", tool["note"])

    def test_docker_engine_not_running(self):
        self.program("docker", 'case "$1" in ps) echo "Cannot connect to the Docker daemon. Is the docker daemon running?" >&2; exit 1;; '
                               '*) echo "Docker version 26.1.3";; esac\n')
        self.assertIn("not running", self.scan()["tools"][0]["note"])

    def test_versions_are_remembered_until_the_program_changes(self):
        counter = os.path.join(self.directory.name, "count")
        path = self.program("ansible", f'echo run >> {counter}\necho "ansible [core 2.16.3]"\n')
        def asked():
            with open(counter) as handle:
                return len(handle.read().split())
        self.assertEqual(self.scan()["tools"][0]["version"], "2.16.3")
        self.scan()
        self.assertEqual(asked(), 1)  # asked once, then remembered
        with open(path, "a") as handle:
            handle.write("# changed\n")
        self.scan()
        self.assertEqual(asked(), 2)

    def test_a_hanging_program_does_not_stall_the_scan(self):
        self.program("terraform", "/bin/sleep 30\n")
        started = __import__("time").monotonic()
        result = inv.scan(None, {"PATH": self.bin, "HOME": self.directory.name}, extra_dirs=(), history_dir="/none", proc_root=self.proc, budget=20)
        self.assertLess(__import__("time").monotonic() - started, 15)
        self.assertEqual((result["tools"][0]["id"], result["tools"][0]["version"]), ("terraform", None))

    def test_result_can_be_sent_as_json(self):
        self.program("git", 'echo "git version 2.43.0"\n')
        self.process(5, "nginx")
        text = json.dumps(self.scan())
        self.assertIn("2.43.0", text)
        self.assertIn('"nginx"', text)

    def test_programs_are_started_with_a_small_environment(self):
        out = os.path.join(self.directory.name, "env")
        self.program("kind", f'/usr/bin/env > {out}\necho "kind v0.20.0"\n')
        with unittest.mock.patch.dict(os.environ, {"AWS_SECRET_ACCESS_KEY": "hunter2", "TOKEN": "x"}):
            result = inv.scan(None, {"PATH": self.bin, "HOME": self.directory.name, "AWS_SECRET_ACCESS_KEY": "hunter2"},
                              extra_dirs=(), history_dir="/none", proc_root=self.proc)
        self.assertEqual(result["tools"][0]["version"], "0.20.0")
        with open(out) as handle:
            seen = handle.read()
        self.assertNotIn("hunter2", seen)
        self.assertIn("CHECKPOINT_DISABLE=1", seen)


import unittest.mock  # noqa: E402

if __name__ == "__main__":
    unittest.main()
