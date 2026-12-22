"""The firewall helper: who may block, which addresses, exactly which commands, and the saved list."""
import importlib.util
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("admin", os.path.join(HERE, "..", "app", "admin.py"))
admin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(admin)

A, B, C = "8.8.8.8", "1.1.1.1", "9.9.9.9"


def done(code=0, out="", err=""):
    return SimpleNamespace(returncode=code, stdout=out, stderr=err)


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.commands = []
        self.answers = []   # queued replies for run()
        patches = [
            mock.patch.object(admin, "STATE", os.path.join(self.dir.name, "state", "bans.json")),
            mock.patch.object(admin, "NEVER_BAN", os.path.join(self.dir.name, "never")),
            mock.patch.object(admin, "run", self.fake_run),
            mock.patch.object(admin, "is_admin", return_value=True),
            mock.patch.object(admin, "own_addresses", return_value={"10.0.0.5", "203.0.113.77"}),
            mock.patch.object(admin, "backend", return_value="nft"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def fake_run(self, command, input=None):
        self.commands.append((command, input))
        return self.answers.pop(0) if self.answers else done()

    def ask(self, action, ip=None, client="198.51.100.4", user="deck"):
        return admin.handle({"action": action, "ip": ip, "client": client, "user": user}, now=1000)


class Addresses(Base):
    def test_only_public_addresses_are_accepted(self):
        self.assertEqual(admin.clean_ip(" 8.8.8.8 "), "8.8.8.8")
        self.assertEqual(admin.clean_ip("::ffff:8.8.4.4"), "8.8.4.4")
        self.assertEqual(admin.clean_ip("2001:4860:4860:0:0:0:0:8888"), "2001:4860:4860::8888")
        for bad in ("127.0.0.1", "10.1.2.3", "192.168.0.9", "169.254.1.1", "0.0.0.0", "224.0.0.1", "::1", "fe80::1",
                    "fd00::1", "192.0.2.5", "not-an-ip", "", "8.8.8.8; rm -rf /", "8.8.8.8/24", "1.2.3", None, 5, "x" * 60):
            with self.assertRaises(admin.AdminError, msg=repr(bad)):
                admin.clean_ip(bad)

    def test_nothing_runs_for_a_bad_address(self):
        for bad in ("8.8.8.8; reboot", "$(id)", "10.0.0.1"):
            with self.assertRaises(admin.AdminError):
                self.ask("ban", bad)
        self.assertEqual(self.commands, [])

    def test_your_own_address_the_servers_and_the_never_ban_list_are_refused(self):
        with self.assertRaisesRegex(admin.AdminError, "lock you out"):
            self.ask("ban", A, client="8.8.8.8")
        with self.assertRaisesRegex(admin.AdminError, "lock you out"):
            self.ask("ban", A, client="::ffff:8.8.8.8")
        with mock.patch.object(admin, "own_addresses", return_value={A}):
            with self.assertRaisesRegex(admin.AdminError, "own address"):
                self.ask("ban", A)
        with open(admin.NEVER_BAN, "w") as f:
            f.write("# the office\n8.8.8.0/24  # also this\nnonsense\n")
        with self.assertRaisesRegex(admin.AdminError, "never-ban"):
            self.ask("ban", A)
        self.assertEqual(self.ask("ban", B)["bans"][0]["ip"], B)  # another address is fine
        self.assertEqual(len([c for c, _ in self.commands]), 1)


class Permission(Base):
    def test_a_user_who_is_not_an_admin_gets_nothing(self):
        with mock.patch.object(admin, "is_admin", return_value=False):
            for action in ("status", "ban", "unban"):
                reply = self.ask(action, A)
                self.assertTrue(reply["ok"])
                self.assertFalse(reply["can"])
                self.assertNotIn("bans", reply)
        self.assertEqual(self.commands, [])
        self.assertFalse(os.path.exists(admin.STATE))

    def test_is_admin_needs_the_login_group_and_an_admin_group(self):
        groups = {10: "tuxdeck-users", 27: "sudo", 100: "users", 500: "other"}
        users = {"deck": [10, 27, 100], "guest": [10, 100], "boss": [27, 100]}
        def passwd(user):
            if user not in users:
                raise KeyError(user)
            return SimpleNamespace(pw_gid=100)

        # is_admin is patched in setUp, so load a fresh copy of the real function
        fresh = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fresh)
        with mock.patch.object(fresh.pwd, "getpwnam", passwd), \
             mock.patch.object(fresh.os, "getgrouplist", lambda u, g: users[u]), \
             mock.patch.object(fresh.grp, "getgrgid", lambda g: SimpleNamespace(gr_name=groups[g])):
            self.assertTrue(fresh.is_admin("deck"))
            self.assertFalse(fresh.is_admin("guest"))   # may log in but is not an admin
            self.assertFalse(fresh.is_admin("boss"))    # admin but may not log in to TuxDeck
            self.assertFalse(fresh.is_admin("nobody-here"))
            for bad in ("../deck", "Deck", "", "a b", None, "x" * 40):
                self.assertFalse(fresh.is_admin(bad), repr(bad))


class NftBackend(Base):
    def test_ban_rebuilds_our_own_table_in_one_step_and_saves_the_list(self):
        reply = self.ask("ban", A)
        self.assertEqual(reply["bans"], [{"ip": A, "since": 1000, "by": "deck", "backend": "nft"}])
        command, script = self.commands[0]
        self.assertEqual(command, ["nft", "-f", "-"])
        self.assertIn("add table inet tuxdeck", script)
        self.assertIn(f"add element inet tuxdeck banned4 {{ {A} }}", script)
        self.assertIn("priority -10", script)
        self.assertNotIn("banned6 {", script.split("flush set inet tuxdeck banned6")[1])
        self.assertEqual(stat.S_IMODE(os.stat(admin.STATE).st_mode), 0o600)
        self.ask("ban", "2001:4860:4860::8888")
        script = self.commands[1][1]
        self.assertIn(f"banned4 {{ {A} }}", script)
        self.assertIn("banned6 { 2001:4860:4860::8888 }", script)

    def test_the_script_only_ever_contains_validated_addresses(self):
        script = admin.nft_script([A, "2001:4860:4860::8888"])
        allowed = set("0123456789abcdef.:{}; ,-@\n") | set("abcdefghijklmnopqrstuvwxyz_")
        self.assertTrue(set(script) <= allowed | set("ABCDEF"))
        self.assertEqual(sum(l.startswith("add rule") for l in script.splitlines()), 2)

    def test_unban_removes_it_and_rewrites_the_table(self):
        self.ask("ban", A)
        self.ask("ban", B)
        reply = self.ask("unban", A)
        self.assertEqual([b["ip"] for b in reply["bans"]], [B])
        script = self.commands[-1][1]
        self.assertIn(f"banned4 {{ {B} }}", script)
        self.assertNotIn(A, script)

    def test_blocking_twice_and_unblocking_a_stranger_do_nothing(self):
        self.ask("ban", A)
        count = len(self.commands)
        self.assertEqual(self.ask("ban", A)["note"], "Already blocked.")
        self.assertEqual(self.ask("unban", B)["note"], "It was not blocked.")
        self.assertEqual(len(self.commands), count)

    def test_a_failing_command_changes_nothing(self):
        self.answers = [done(1, "", "Error: Operation not permitted")]
        with self.assertRaisesRegex(admin.AdminError, "nftables refused"):
            self.ask("ban", A)
        self.assertEqual(admin.load(), [])

    def test_the_list_has_a_limit(self):
        admin.save([{"ip": f"8.8.{i // 250}.{i % 250 + 1}", "backend": "nft"} for i in range(admin.MAX_BANS)])
        with self.assertRaisesRegex(admin.AdminError, "already blocked"):
            self.ask("ban", A)

    def test_restore_puts_back_only_nftables_blocks(self):
        admin.save([{"ip": A, "backend": "nft"}, {"ip": B, "backend": "ufw"}])
        admin.restore()
        script = self.commands[0][1]
        self.assertIn(A, script)
        self.assertNotIn(B, script)
        self.commands.clear()
        with mock.patch.object(admin, "backend", return_value="ufw"):
            admin.restore()
        self.assertEqual(self.commands, [])  # ufw keeps its own rules


class UfwBackend(Base):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(admin, "backend", return_value="ufw")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_ban_and_unban_use_exact_ufw_commands(self):
        self.ask("ban", A)
        self.assertEqual(self.commands[0][0], ["ufw", "insert", "1", "deny", "from", A, "to", "any", "comment", "tuxdeck-ban"])
        self.ask("unban", A)
        self.assertEqual(self.commands[1][0], ["ufw", "--force", "delete", "deny", "from", A, "to", "any"])
        self.assertEqual(admin.load(), [])

    def test_an_empty_rule_list_falls_back_to_a_plain_deny(self):
        self.answers = [done(1, "", "ERROR: Invalid position '1'")]
        self.ask("ban", A)
        self.assertEqual(self.commands[1][0], ["ufw", "deny", "from", A, "to", "any", "comment", "tuxdeck-ban"])
        self.assertEqual(len(admin.load()), 1)

    def test_a_rule_someone_already_removed_still_unblocks(self):
        self.ask("ban", A)
        self.answers = [done(1, "Could not delete non-existent rule", "")]
        self.assertEqual(self.ask("unban", A)["bans"], [])

    def test_unban_uses_the_firewall_that_blocked_it(self):
        admin.save([{"ip": A, "backend": "nft", "since": 1, "by": "deck"}])
        self.ask("unban", A)  # ufw is active now, but this block lives in nftables
        self.assertEqual(self.commands[0][0], ["nft", "-f", "-"])

    def test_no_firewall_at_all(self):
        with mock.patch.object(admin, "backend", return_value=None):
            with self.assertRaisesRegex(admin.AdminError, "No firewall tool"):
                self.ask("ban", A)
            self.assertEqual(self.ask("status")["backend"], None)


class Protocol(Base):
    def talk(self, text):
        out = io.StringIO()
        with mock.patch.object(admin.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(text))), \
             mock.patch.object(admin.sys, "stdout", out):
            admin.serve()
        return json.loads(out.getvalue())

    def test_status_over_the_socket(self):
        with mock.patch.object(admin, "check_caller"):
            reply = self.talk(b'{"action": "status", "user": "deck"}\n')
        self.assertEqual(reply, {"ok": True, "can": True, "backend": "nft", "bans": []})

    def test_garbage_and_unknown_actions_get_a_plain_error(self):
        with mock.patch.object(admin, "check_caller"):
            self.assertEqual(self.talk(b"nonsense\n")["ok"], False)
            self.assertEqual(self.talk(b'["list"]\n')["ok"], False)
            self.assertEqual(self.talk(b'{"action": "rm -rf", "user": "deck"}\n')["error"], "Unknown request.")
            self.assertEqual(self.talk(b"")["ok"], False)
        self.assertEqual(self.commands, [])

    def test_a_caller_other_than_the_web_service_is_refused(self):
        with mock.patch.object(admin, "check_caller", side_effect=admin.AdminError("Not allowed.")):
            reply = self.talk(b'{"action": "ban", "user": "deck", "ip": "8.8.8.8"}\n')
        self.assertEqual(reply, {"ok": False, "error": "Not allowed."})
        self.assertEqual(self.commands, [])


if __name__ == "__main__":
    unittest.main()


class ServiceControl(Base):
    def req(self, action, unit, user="deck"):
        return admin.handle({"action": action, "unit": unit, "user": user})

    def test_restart_runs_exactly_one_systemctl(self):
        self.answers.append(done())
        reply = self.req("restart", "nginx.service")
        self.assertTrue(reply["ok"])
        self.assertEqual(self.commands, [(["systemctl", "restart", "--no-ask-password", "--", "nginx.service"], None)])

    def test_protected_and_odd_names_are_refused(self):
        for unit in ("tuxdeck.service", "tuxdeck-session@1.service", "ssh.service", "sshd.service", "dbus.service",
                     "systemd-logind.service", "NetworkManager.service", "user@1000.service", "--now.service",
                     "nginx", "a b.service", "../x.service", "x\\y.service", "", None, 5):
            with self.assertRaises(admin.AdminError, msg=str(unit)):
                self.req("stop", unit)
        self.assertEqual(self.commands, [])

    def test_non_admin_cannot_control_services(self):
        with mock.patch.object(admin, "is_admin", return_value=False):
            reply = self.req("restart", "nginx.service")
        self.assertFalse(reply["can"])
        self.assertEqual(self.commands, [])

    def test_failure_is_reported(self):
        self.answers.append(done(5, err="Unit foo.service not found."))
        with self.assertRaises(admin.AdminError):
            self.req("start", "foo.service")


UFW = """Status: active

     To                         Action      From
     --                         ------      ----
[ 1] 22/tcp                     ALLOW IN    Anywhere
[ 2] 9443/tcp                   ALLOW IN    192.168.1.0/24
[ 3] Anywhere                   DENY IN     8.8.8.8                    # tuxdeck-ban
[ 4] 22/tcp (v6)                ALLOW IN    Anywhere (v6)
"""


class FirewallView(Base):
    def test_parse_rules(self):
        out = admin.parse_ufw(UFW)
        self.assertTrue(out["active"])
        self.assertEqual([r["n"] for r in out["rules"]], [1, 2, 3, 4])
        self.assertEqual(out["rules"][1]["from"], "192.168.1.0/24")
        self.assertEqual(out["rules"][2]["note"], "tuxdeck-ban")
        self.assertEqual(out["rules"][3]["to"], "22/tcp (v6)")

    def test_inactive(self):
        out = admin.parse_ufw("Status: inactive\n")
        self.assertFalse(out["active"])
        self.assertEqual(out["rules"], [])

    def test_rules_need_admin_and_run_one_read_only_command(self):
        with mock.patch.object(admin.shutil, "which", return_value="/usr/sbin/ufw"):
            self.answers.append(done(0, UFW))
            reply = admin.handle({"action": "rules", "user": "deck"})
        self.assertEqual(len(reply["firewall"]["rules"]), 4)
        self.assertEqual(self.commands, [(["ufw", "status", "numbered"], None)])
        with mock.patch.object(admin, "is_admin", return_value=False):
            self.assertFalse(admin.handle({"action": "rules", "user": "x"})["can"])
