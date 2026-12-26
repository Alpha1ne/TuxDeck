import base64
import json
import os
import stat
import tempfile
import unittest

from app import totp

RFC_SECRET = base64.b32encode(b"12345678901234567890").decode().rstrip("=")
NOW = 1_800_000_000


class Codes(unittest.TestCase):
    def test_rfc6238_vectors(self):
        # RFC 6238 appendix B (SHA-1), shortened to 6 digits: 94287082 -> 287082 at T=59
        self.assertEqual(totp.hotp(RFC_SECRET, 59 // 30), "287082")
        self.assertEqual(totp.hotp(RFC_SECRET, 1111111109 // 30), "081804")
        self.assertEqual(totp.hotp(RFC_SECRET, 2000000000 // 30), "279037")

    def test_accepts_neighbouring_steps_only(self):
        step = NOW // 30
        for offset, ok in ((-2, False), (-1, True), (0, True), (1, True), (2, False)):
            code = totp.hotp(RFC_SECRET, step + offset)
            self.assertEqual(totp.check_code(RFC_SECRET, code, NOW) is not None, ok, offset)

    def test_a_code_cannot_be_used_twice(self):
        code = totp.hotp(RFC_SECRET, NOW // 30)
        step = totp.check_code(RFC_SECRET, code, NOW)
        self.assertIsNotNone(step)
        self.assertIsNone(totp.check_code(RFC_SECRET, code, NOW, last_step=step))

    def test_junk_codes(self):
        for bad in ("", "12345", "1234567", "abcdef", None, "000000 0"):
            self.assertIsNone(totp.check_code(RFC_SECRET, bad, NOW), repr(bad))
        code = totp.hotp(RFC_SECRET, NOW // 30)
        self.assertIsNotNone(totp.check_code(RFC_SECRET, f"{code[:3]} {code[3:]}", NOW))  # apps show a space

    def test_secret_and_uri(self):
        secret = totp.new_secret()
        self.assertEqual(len(secret), 32)
        self.assertNotEqual(secret, totp.new_secret())
        uri = totp.otpauth_uri("deck", "my server", secret)
        self.assertTrue(uri.startswith("otpauth://totp/TuxDeck%3Adeck@my%20server?secret="))
        self.assertIn("issuer=TuxDeck", uri)

    def test_backup_codes_are_distinct_and_match_loosely(self):
        codes = totp.new_backup_codes()
        self.assertEqual(len(set(codes)), totp.BACKUP_COUNT)
        self.assertEqual(totp.backup_hash(codes[0]), totp.backup_hash(codes[0].upper().replace("-", " ")))


class Flow(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def run_op(self, op, code="", now=NOW):
        return totp.run_operation(1001, "deck", "box", op, code, now, self.dir)

    def turn_on(self):
        secret = self.run_op("begin")["secret"]
        result = self.run_op("confirm", totp.hotp(secret, NOW // 30))
        return secret, result["backup_codes"]

    def test_off_by_default_so_login_just_works(self):
        self.assertEqual(totp.login_gate(1001, "", NOW, self.dir), "ok")
        self.assertEqual(self.run_op("status"), {"ok": True, "enabled": False})

    def test_setup_needs_a_right_code_and_files_are_private(self):
        reply = self.run_op("begin")
        self.assertIn("uri", reply)
        self.assertIn("error", self.run_op("confirm", "000000"))
        self.assertFalse(totp.enabled(1001, self.dir))
        done = self.run_op("confirm", totp.hotp(reply["secret"], NOW // 30))
        self.assertEqual(len(done["backup_codes"]), totp.BACKUP_COUNT)
        self.assertTrue(totp.enabled(1001, self.dir))
        mode = stat.S_IMODE(os.stat(totp.path_for(1001, self.dir)).st_mode)
        self.assertEqual(mode, 0o600)
        stored = open(totp.path_for(1001, self.dir)).read()
        self.assertNotIn(done["backup_codes"][0], stored)  # only hashes are kept

    def test_stale_setup_is_refused(self):
        reply = self.run_op("begin")
        late = NOW + totp.PENDING_SECONDS + 60
        self.assertIn("expired", self.run_op("confirm", totp.hotp(reply["secret"], late // 30), now=late)["error"])

    def test_login_needs_code_once_on(self):
        secret, _ = self.turn_on()
        self.assertEqual(totp.login_gate(1001, "", NOW + 60, self.dir), "need_code")
        self.assertEqual(totp.login_gate(1001, "123456", NOW + 60, self.dir), "wrong")
        good = totp.hotp(secret, (NOW + 60) // 30)
        self.assertEqual(totp.login_gate(1001, good, NOW + 60, self.dir), "ok")
        self.assertEqual(totp.login_gate(1001, good, NOW + 61, self.dir), "wrong")  # same code, used already

    def test_backup_code_works_once(self):
        _, codes = self.turn_on()
        self.assertEqual(totp.login_gate(1001, codes[0], NOW + 5, self.dir), "ok")
        self.assertEqual(totp.login_gate(1001, codes[0], NOW + 6, self.dir), "wrong")
        self.assertEqual(totp.login_gate(1001, codes[1].upper(), NOW + 7, self.dir), "ok")

    def test_guessing_locks_the_account(self):
        secret, _ = self.turn_on()
        results = [totp.login_gate(1001, "111111", NOW + 100 + i, self.dir) for i in range(totp.MAX_WRONG)]
        self.assertEqual(results[-1], "locked")
        good = totp.hotp(secret, (NOW + 200) // 30)
        self.assertEqual(totp.login_gate(1001, good, NOW + 200, self.dir), "locked")  # even the right one waits
        self.assertEqual(totp.login_gate(1001, "", NOW + 200, self.dir), "locked")
        after = NOW + 100 + totp.LOCK_SECONDS + 60
        self.assertEqual(totp.login_gate(1001, totp.hotp(secret, after // 30), after, self.dir), "ok")

    def test_disable_needs_a_code(self):
        secret, _ = self.turn_on()
        self.assertIn("error", self.run_op("disable", "000000", now=NOW + 40))
        self.assertTrue(totp.enabled(1001, self.dir))
        self.assertEqual(self.run_op("disable", totp.hotp(secret, (NOW + 80) // 30), now=NOW + 80)["enabled"], False)
        self.assertFalse(totp.enabled(1001, self.dir))
        self.assertEqual(totp.login_gate(1001, "", NOW + 90, self.dir), "ok")

    def test_cannot_begin_twice_while_on(self):
        self.turn_on()
        self.assertIn("already on", self.run_op("begin")["error"])

    def test_accounts_are_separate(self):
        self.turn_on()
        self.assertEqual(totp.login_gate(1002, "", NOW, self.dir), "ok")

    def test_damaged_file_blocks_login_instead_of_turning_two_factor_off(self):
        open(totp.path_for(1001, self.dir), "w").write("{not json")
        self.assertEqual(totp.login_gate(1001, "", NOW, self.dir), "broken")
        self.assertEqual(totp.login_gate(1001, "123456", NOW, self.dir), "broken")
        self.assertTrue(totp.enabled(1001, self.dir))
        self.assertIn("tuxdeck-2fa reset", self.run_op("begin")["error"])


if __name__ == "__main__":
    unittest.main()
