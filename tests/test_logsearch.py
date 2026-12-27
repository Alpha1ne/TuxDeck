"""Log search: the words, the safe request, and the result limits. Run: python3 -m unittest discover tests"""
import importlib.util
import json
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("logsearch", os.path.join(HERE, "..", "app", "logsearch.py"))
logsearch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(logsearch)


def row(message, priority=4, unit="ssh.service", when=1_700_000_000):
    return json.dumps({"MESSAGE": message, "PRIORITY": str(priority), "_SYSTEMD_UNIT": unit,
                       "__REALTIME_TIMESTAMP": str(when * 1000000)})


class Words(unittest.TestCase):
    def test_all_words_must_appear_in_any_case_and_minus_excludes(self):
        must, no = logsearch.parse_words("Failed PASSWORD -cron")
        self.assertEqual((must, no), (["failed", "password"], ["cron"]))
        self.assertTrue(logsearch.matches("Failed password for root", must, no))
        self.assertFalse(logsearch.matches("Failed password from cron", must, no))
        self.assertFalse(logsearch.matches("Failed login", must, no))

    def test_a_lone_minus_is_a_word_and_the_count_is_capped(self):
        must, no = logsearch.parse_words("- " + " ".join(f"w{i}" for i in range(20)))
        self.assertEqual(len(must) + len(no), logsearch.MAX_WORDS)

    def test_empty_text_matches_everything(self):
        self.assertTrue(logsearch.matches("anything", *logsearch.parse_words("")))


class Requests(unittest.TestCase):
    def test_bad_values_are_refused(self):
        for bad in ({"level": "loud"}, {"since": "1y"}, {"unit": "a b"}, {"unit": "-x"}, {"unit": "x;reboot"}, {"unit": "$(id)"}, "text", None):
            clean, problem = logsearch.clean_request(bad)
            self.assertIsNone(clean, repr(bad))
            self.assertTrue(problem)

    def test_a_good_request_is_cleaned(self):
        clean, problem = logsearch.clean_request({"text": "x", "level": "err", "since": "7d", "unit": "nginx"})
        self.assertEqual(problem, "")
        self.assertEqual(clean["unit"], "nginx.service")

    def test_the_command_has_no_shell_and_the_unit_is_an_argument(self):
        seen = []
        logsearch.search({"unit": "nginx", "level": "err", "since": "1h", "id": 4}, runner=lambda c: seen.append(c) or [])
        command = seen[0]
        self.assertEqual(command[0], "journalctl")
        self.assertIn("nginx.service", command)
        self.assertEqual(command[command.index("-p") + 1], "3")
        self.assertEqual(command[command.index("--since") + 1], "3600 seconds ago")


class Searching(unittest.TestCase):
    def run_search(self, lines, **request):
        return logsearch.search({"id": 9, **request}, runner=lambda c: lines)

    def test_filters_and_keeps_the_request_id(self):
        out = self.run_search([row("Failed password for root"), row("session opened", 6), row("failed password from cron")],
                              text="failed password -cron")
        self.assertEqual(out["id"], 9)
        self.assertEqual([e["m"] for e in out["entries"]], ["Failed password for root"])
        self.assertEqual(out["scanned"], 3)
        self.assertFalse(out["truncated"])
        self.assertEqual(out["entries"][0]["u"], "ssh.service")
        self.assertEqual(out["entries"][0]["p"], 4)

    def test_unreadable_journal_gives_a_clear_error(self):
        out = logsearch.search({"id": 1}, readable=False, runner=lambda c: [row("x")])
        self.assertIn("systemd-journal", out["error"])
        self.assertEqual(out["entries"], [])

    def test_matches_are_capped_and_long_messages_trimmed(self):
        lines = [row("hit " + "x" * 2000) for _ in range(logsearch.SHOW_LIMIT + 50)]
        out = self.run_search(lines, text="hit")
        self.assertEqual(len(out["entries"]), logsearch.SHOW_LIMIT)
        self.assertTrue(out["truncated"])
        self.assertLessEqual(len(out["entries"][0]["m"]), logsearch.MESSAGE_LIMIT)

    def test_bad_lines_and_binary_messages(self):
        binary = json.dumps({"MESSAGE": [104, 105], "PRIORITY": "3", "__REALTIME_TIMESTAMP": "1000000"})
        out = self.run_search(["not json", "{}", binary, json.dumps({"MESSAGE": "m", "PRIORITY": "x"})])
        self.assertEqual([e["m"] for e in out["entries"]], ["hi"])

    def test_a_slow_journal_is_reported(self):
        import subprocess

        def slow(command):
            raise subprocess.TimeoutExpired(command, 1)
        out = logsearch.search({"id": 2}, runner=slow)
        self.assertIn("too long", out["error"])


if __name__ == "__main__":
    unittest.main()


class HostileInput(unittest.TestCase):
    def test_non_text_fields_are_refused_not_crashed_on(self):
        for bad in ({"level": []}, {"level": {}}, {"since": {"a": 1}}, {"since": ["24h"]}, {"unit": "a b"}, {"unit": "-x"}):
            request, error = logsearch.clean_request(bad)
            self.assertTrue(error, bad)
