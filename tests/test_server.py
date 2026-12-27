"""Tests for the web server: login limits, input checks, session caps and idle logout.

Needs fastapi and httpx (the installed package has fastapi; `pip install httpx` for the tests).
They are skipped when those are missing. A fake login helper stands in for the root helper.
Run: python3 -m unittest discover tests
"""
import asyncio
import concurrent.futures
import faulthandler
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
try:
    from starlette.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    from app import server
except ImportError:  # fastapi or httpx is not installed here
    server = None

faulthandler.dump_traceback_later(240, exit=True)  # never hang a test run
ORIGIN = {"origin": "http://testserver"}


class FakeHelper:
    """Stands in for the root login helper: password "good" logs in, anything else is refused."""

    def __init__(self, path):
        self.requests, self.from_browser = [], []
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()

        def run():
            asyncio.set_event_loop(self.loop)
            self.server = self.loop.run_until_complete(asyncio.start_unix_server(self.handle, path))
            ready.set()
            self.loop.run_forever()

        threading.Thread(target=run, daemon=True).start()
        ready.wait()

    async def handle(self, reader, writer):
        request = json.loads(await reader.readline())
        self.requests.append(request)
        if request.get("mode") == "2fa" and request["password"] == "good":
            writer.write(json.dumps({"ok": True, "enabled": False, "op": request["op"]}).encode() + b"\n")
            await writer.drain()
            writer.close()
            return
        if request["password"] == "needcode":  # an account with two-factor turned on
            answer = ({"need_code": True} if not request.get("code") else {"ok": True} if request["code"] == "123456"
                      else {"error": "Wrong code. Try again."})
            writer.write(json.dumps(answer).encode() + b"\n" + (b'{"host": "t"}\n' if "ok" in answer else b""))
            await writer.drain()
            if "ok" not in answer:
                writer.close()
                return
            while await reader.readline():
                pass
            writer.close()
            return
        if request["password"] != "good":
            writer.write(b'{"error": "Wrong username or password."}\n')
            await writer.drain()
            writer.close()
            return
        writer.write(b'{"ok": true}\n{"host": "t"}\n')
        await writer.drain()
        while line := await reader.readline():
            self.from_browser.append(line.decode().strip())
        writer.close()

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)


def leave(ws):
    """Close a test socket. The test client may cancel a handler that is still winding down;
    that is its own doing (uvicorn never does it), so it is ignored. What matters is that the
    server released everything, and tearDown checks that."""
    try:
        ws.__exit__(None, None, None)
    except concurrent.futures.CancelledError:
        pass


def login(client, path="/ws", user="deck", password="good", **extra):
    ws = client.websocket_connect(path, headers=ORIGIN)
    session = ws.__enter__()
    session.send_text(json.dumps({"user": user, "password": password, **extra}))
    return ws, session


@unittest.skipUnless(server, "fastapi and httpx are needed for the server tests")
class ServerTests(unittest.TestCase):
    def assert_nothing_leaked(self):
        deadline = time.time() + 5
        while time.time() < deadline and (server.sessions or server.open_sockets):
            time.sleep(0.05)
        self.assertEqual((server.sessions, server.open_sockets), ({}, {}))

    def setUp(self):
        self.addCleanup(self.assert_nothing_leaked)  # registered first, so it runs last
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.helper = FakeHelper(os.path.join(self.directory.name, "helper.sock"))
        self.addCleanup(self.helper.close)
        for table in (server.failures, server.name_failures, server.open_sockets, server.sessions):
            table.clear()
        server._slots = None
        patch = mock.patch.object(server, "HELPER", os.path.join(self.directory.name, "helper.sock"))
        patch.start()
        self.addCleanup(patch.stop)
        self.client = TestClient(server.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    # ---- two-factor
    def test_account_with_two_factor_is_asked_for_a_code_and_that_is_not_a_failure(self):
        for _ in range(server.MAX_FAILURES + 2):  # asking for the code must never lock anyone out
            with self.client.websocket_connect("/ws", headers=ORIGIN) as session:
                session.send_text(json.dumps({"user": "deck", "password": "needcode"}))
                self.assertEqual(session.receive_json(), {"need_code": True})
        self.assertEqual(server.recent(server.failures, "testclient"), 0)

    def test_right_code_logs_in_and_the_code_is_passed_to_the_helper(self):
        ws, session = login(self.client, password="needcode", code="123456")
        self.addCleanup(leave, ws)
        self.assertIn("idle_limit", session.receive_json())
        self.assertEqual(self.helper.requests[-1]["code"], "123456")

    def test_wrong_codes_are_counted_like_wrong_passwords(self):
        for _ in range(server.MAX_FAILURES):
            with self.client.websocket_connect("/ws", headers=ORIGIN) as session:
                session.send_text(json.dumps({"user": "deck", "password": "needcode", "code": "000000"}))
                self.assertEqual(session.receive_json(), {"error": "Wrong code. Try again."})
        with self.client.websocket_connect("/ws", headers=ORIGIN) as session:
            session.send_text(json.dumps({"user": "deck", "password": "needcode", "code": "123456"}))
            self.assertIn("Too many", session.receive_json()["error"])

    def test_bad_code_field_is_dropped(self):
        for code in (5, ["1"], "x" * 41):
            self.assertTrue(self.refused(text=json.dumps({"user": "deck", "password": "good", "code": code})))

    def test_settings_socket_answers_once_and_opens_no_session(self):
        with self.client.websocket_connect("/2fa", headers=ORIGIN) as session:
            session.send_text(json.dumps({"user": "deck", "password": "good", "op": "status"}))
            self.assertEqual(session.receive_json(), {"ok": True, "enabled": False, "op": "status"})
        self.assertEqual(server.sessions, {})
        self.assertEqual(self.helper.requests[-1]["mode"], "2fa")

    def test_settings_socket_needs_the_password_and_a_known_operation(self):
        with self.client.websocket_connect("/2fa", headers=ORIGIN) as session:
            session.send_text(json.dumps({"user": "deck", "password": "bad", "op": "begin"}))
            self.assertIn("error", session.receive_json())
        self.assertTrue(self.refused("/2fa", json.dumps({"user": "deck", "password": "good", "op": "format-disk"})))
        self.assertTrue(self.refused("/2fa", json.dumps({"user": "deck", "password": "good"})))

    def refused(self, path="/ws", text=None, headers=ORIGIN):
        """True if the server drops this connection without logging anyone in."""
        try:
            with self.client.websocket_connect(path, headers=headers) as session:
                if text is not None:
                    session.send_text(text)
                session.receive_text()
            return False
        except WebSocketDisconnect:
            return True

    # ---- headers and origin
    def test_security_headers(self):
        response = self.client.get("/")
        csp = response.headers["content-security-policy"]
        for part in ("default-src 'self'", "base-uri 'none'", "form-action 'none'", "object-src 'none'", "frame-ancestors 'none'"):
            self.assertIn(part, csp)
        self.assertEqual(response.headers["cache-control"], "no-cache")
        self.assertEqual(response.headers["referrer-policy"], "no-referrer")
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")

    def test_other_websites_cannot_use_the_socket(self):
        self.assertTrue(self.refused(headers={"origin": "https://evil.example"}))
        self.assertTrue(self.refused(headers={}))
        self.assertEqual(self.helper.requests, [])

    # ---- login
    def test_good_login_gets_the_idle_limit_then_readings(self):
        ws, session = login(self.client)
        self.addCleanup(leave, ws)
        self.assertEqual(session.receive_json(), {"idle_limit": 900.0})
        self.assertEqual(session.receive_json(), {"host": "t"})
        request = self.helper.requests[0]
        self.assertEqual((request["user"], request["address"]), ("deck", "testclient"))
        self.assertNotIn("mode", request)  # only the server decides the mode

    def test_the_browser_cannot_choose_the_mode_or_address(self):
        ws, session = login(self.client, mode="terminal", address="203.0.113.9", cols=5, rows=5)
        self.addCleanup(leave, ws)
        session.receive_json()
        request = self.helper.requests[0]
        self.assertEqual(request["address"], "testclient")
        self.assertNotIn("mode", request)
        self.assertNotIn("cols", request)

    def test_terminal_size_is_clamped_and_sent_with_the_terminal_mode(self):
        ws, session = login(self.client, "/term", cols=100000, rows=-5)
        self.addCleanup(leave, ws)
        self.assertEqual(session.receive_json(), {"ok": True})
        # Wait for a relayed line, so the server is fully running before the test disconnects.
        self.assertEqual(session.receive_json(), {"host": "t"})
        request = self.helper.requests[0]
        self.assertEqual((request["mode"], request["cols"], request["rows"]), ("terminal", 500, 1))

    def test_malformed_first_messages_are_dropped_before_the_helper(self):
        for text in ('{"user":"a","password":"b","cols":Infinity,"rows":24}',   # int(inf) raises OverflowError
                     "[" * 3000,                                                 # RecursionError in json
                     json.dumps({"user": "a", "password": "x" * 5000}),         # too long
                     json.dumps({"user": 5, "password": "b"}),
                     "not json"):
            path = "/term" if "Infinity" in text else "/ws"
            self.assertTrue(self.refused(path, text), text[:30])
        self.assertEqual(self.helper.requests, [])

    def test_wrong_password_and_overlong_names_are_refused_without_a_traceback(self):
        for user, password in (("deck", "bad"), ("u" * 100, "bad")):
            ws, session = login(self.client, user=user, password=password)
            self.assertEqual(session.receive_json(), {"error": "Wrong username or password."})
            leave(ws)
        self.assertEqual(len(self.helper.requests), 1)  # the overlong name never reached the helper

    # ---- throttling
    def test_five_failures_from_one_address_block_the_sixth(self):
        for _ in range(5):
            ws, session = login(self.client, user="deck", password="bad")
            self.assertIn("Wrong", session.receive_json()["error"])
            leave(ws)
        ws, session = login(self.client, user="deck", password="good")  # even the right password
        self.assertIn("Too many failed logins", session.receive_json()["error"])
        leave(ws)
        self.assertEqual(len(self.helper.requests), 5)

    def test_one_username_cannot_be_sprayed_from_many_addresses(self):
        with mock.patch.object(server, "MAX_FAILURES", 1000):
            for _ in range(server.MAX_NAME_FAILURES):
                ws, session = login(self.client, user="Deck", password="bad")
                self.assertIn("Wrong", session.receive_json()["error"])
                leave(ws)
            ws, session = login(self.client, user="deck", password="good")  # same name, other letter case
            self.assertIn("Too many failed logins", session.receive_json()["error"])
            leave(ws)

    def test_success_clears_only_its_own_attempt(self):
        for _ in range(3):
            ws, session = login(self.client, password="bad")
            session.receive_json()
            leave(ws)
        ws, session = login(self.client, password="good")
        self.addCleanup(leave, ws)
        session.receive_json()
        self.assertEqual(len(server.failures["testclient"]), 3)

    def test_ipv6_attackers_share_one_slot_per_64_and_mapped_ipv4_is_ipv4(self):
        self.assertEqual(server.address_key("2001:db8:1:2:aaaa:bbbb:cccc:dddd"), server.address_key("2001:db8:1:2::1"))
        self.assertNotEqual(server.address_key("2001:db8:1:2::1"), server.address_key("2001:db8:1:3::1"))
        self.assertEqual(server.address_key("::ffff:203.0.113.9"), "203.0.113.9")
        self.assertEqual(server.address_key("203.0.113.9"), "203.0.113.9")
        self.assertEqual(server.address_key("testclient"), "testclient")

    def test_old_failures_expire_and_the_table_does_not_grow_forever(self):
        now = time.monotonic()
        with mock.patch.object(server.time, "monotonic", return_value=now):
            for i in range(1500):
                server.failures[f"10.0.{i // 250}.{i % 250}"] = [now]
        self.assertEqual(len(server.failures), 1500)
        with mock.patch.object(server.time, "monotonic", return_value=now + server.WINDOW + 1):
            server.prune(server.failures)
        self.assertEqual(len(server.failures), 0)

    # ---- caps
    def test_one_address_cannot_hold_unlimited_sockets(self):
        with mock.patch.object(server, "MAX_CONNECTIONS", 2):
            first = self.client.websocket_connect("/ws", headers=ORIGIN)
            second = self.client.websocket_connect("/ws", headers=ORIGIN)
            first.__enter__()
            second.__enter__()
            self.assertTrue(self.refused())  # the third socket from the same address
            leave(first)
            leave(second)
            deadline = time.time() + 5
            while time.time() < deadline and server.open_sockets:
                time.sleep(0.05)
            self.assertEqual(server.open_sockets, {})  # places are given back
            third = self.client.websocket_connect("/ws", headers=ORIGIN)
            third.__enter__()
            leave(third)

    def test_sessions_per_account_are_capped_and_freed_when_closed(self):
        with mock.patch.object(server, "MAX_USER_SESSIONS", 2):
            opened = []
            for _ in range(2):
                ws, session = login(self.client)
                session.receive_json()
                opened.append(ws)
            ws, session = login(self.client)
            self.assertIn("Too many open sessions", session.receive_json()["error"])
            leave(ws)
            leave(opened.pop())
            deadline = time.time() + 5
            while time.time() < deadline and server.sessions.get("deck", 0) > 1:
                time.sleep(0.05)
            ws, session = login(self.client)  # a freed place can be used again
            self.assertEqual(session.receive_json(), {"idle_limit": 900.0})
            leave(ws)
            leave(opened.pop())

    # ---- idle logout
    def test_idle_dashboard_is_logged_out_by_the_server(self):
        with mock.patch.dict(os.environ, {"TUXDECK_IDLE_MINUTES": "0.04"}):  # 2.4 seconds
            ws, session = login(self.client)
            self.addCleanup(leave, ws)
            self.assertEqual(session.receive_json(), {"idle_limit": 2.4})
            started = time.time()
            messages = []
            while True:
                message = session.receive_json()
                messages.append(message)
                if message.get("idle"):
                    break
            self.assertTrue(2.0 <= time.time() - started <= 6.0, time.time() - started)
            self.assertIn({"idle": True}, messages)
            deadline = time.time() + 5
            while time.time() < deadline and server.sessions:
                time.sleep(0.05)
            self.assertEqual(server.sessions, {})

    def test_activity_pings_keep_the_session_alive_and_are_not_passed_on(self):
        with mock.patch.dict(os.environ, {"TUXDECK_IDLE_MINUTES": "0.04"}):
            ws, session = login(self.client)
            self.addCleanup(leave, ws)
            session.receive_json()
            session.receive_json()
            for _ in range(8):  # about 6 seconds, longer than the 2.4 second limit
                time.sleep(0.75)
                session.send_text('{"ping":1}')
            session.send_text('{"range": 7}')
            time.sleep(0.4)
            self.assertEqual(self.helper.from_browser, ['{"range": 7}'])
            self.assertEqual(len(server.sessions), 1)  # still logged in

    def test_server_list_may_be_longer_but_other_messages_stay_short(self):
        ws, session = login(self.client)
        self.addCleanup(leave, ws)
        session.receive_json()
        session.receive_json()
        probe = '{"probe":[' + ",".join('{"host":"server%02d.example.com","port":9443}' % i for i in range(20)) + "]}"
        self.assertGreater(len(probe), 200)
        session.send_text(probe)
        session.send_text('{"range":7,"pad":"' + "x" * 300 + '"}')  # too long: dropped
        time.sleep(0.4)
        self.assertEqual(self.helper.from_browser, [probe])

    def test_file_pieces_may_be_large_but_not_other_messages(self):
        ws, session = login(self.client)
        self.addCleanup(leave, ws)
        session.receive_json()
        session.receive_json()
        piece = '{"fs":{"op":"put","id":"u","seq":0,"data":"' + "A" * 60000 + '"}}'
        junk = '{"range":' + "1" * 60000 + "}"
        session.send_text(piece)
        session.send_text(junk)
        session.send_text('{"fs":{"op":"put","data":"' + "A" * 80000 + '"}}')  # over the cap
        time.sleep(0.4)
        self.assertEqual(self.helper.from_browser, [piece])

    def test_idle_logout_can_be_turned_off_and_bad_values_fall_back(self):
        for value, expected in (("0", 0.0), ("junk", 900.0), ("-5", 0.0), ("30", 1800.0)):
            with mock.patch.dict(os.environ, {"TUXDECK_IDLE_MINUTES": value}):
                self.assertEqual(server.idle_seconds(), expected, value)



class FakeAdmin:
    """Stands in for the root firewall helper: records each request and answers with `reply`."""

    def __init__(self, path):
        self.requests, self.reply = [], b'{"ok": true, "can": true, "backend": "nft", "bans": []}\n'
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()

        def run():
            asyncio.set_event_loop(self.loop)
            self.server = self.loop.run_until_complete(asyncio.start_unix_server(self.handle, path))
            ready.set()
            self.loop.run_forever()

        threading.Thread(target=run, daemon=True).start()
        ready.wait()

    async def handle(self, reader, writer):
        self.requests.append(json.loads(await reader.readline()))
        writer.write(self.reply)
        await writer.drain()
        writer.close()

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)


@unittest.skipUnless(server, "fastapi and httpx are needed for the server tests")
class AdminRelayTests(unittest.TestCase):
    """Block and unblock requests go to the firewall helper, never to the bridge, and the browser
    cannot choose who it is or which address counts as its own."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.helper = FakeHelper(os.path.join(self.directory.name, "helper.sock"))
        self.addCleanup(self.helper.close)
        self.admin = FakeAdmin(os.path.join(self.directory.name, "admin.sock"))
        self.addCleanup(self.admin.close)
        for table in (server.failures, server.name_failures, server.open_sockets, server.sessions):
            table.clear()
        server._slots = None
        for name, file in (("HELPER", "helper.sock"), ("ADMIN_HELPER", "admin.sock")):
            patch = mock.patch.object(server, name, os.path.join(self.directory.name, file))
            patch.start()
            self.addCleanup(patch.stop)
        self.client = TestClient(server.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        ws, self.session = login(self.client)
        self.addCleanup(leave, ws)
        self.session.receive_json()
        self.session.receive_json()

    def test_a_request_reaches_the_helper_with_the_real_user_and_address(self):
        self.session.send_text('{"admin": "ban", "ip": "8.8.8.8", "user": "root", "client": "9.9.9.9"}')
        reply = self.session.receive_json()
        self.assertEqual(self.admin.requests, [{"action": "ban", "ip": "8.8.8.8", "user": "deck", "client": "testclient"}])
        self.assertEqual(reply["admin"]["action"], "ban")
        self.assertEqual(reply["admin"]["ip"], "8.8.8.8")
        self.assertTrue(reply["admin"]["ok"])
        self.assertEqual(self.helper.from_browser, [])  # the bridge never sees it

    def test_status_needs_no_address(self):
        self.session.send_text('{"admin": "status"}')
        reply = self.session.receive_json()["admin"]
        self.assertEqual((reply["action"], reply["can"], reply["backend"]), ("status", True, "nft"))
        self.assertEqual(self.admin.requests[0]["ip"], None)

    def test_alert_rules_and_integrity_requests_reach_the_helper_with_the_real_user(self):
        rules = '{"services": ["nginx"], "disk": 90, "kinds": {"new_port": true}}'
        self.session.send_text('{"admin":"alerts_set","user":"root","rules":%s}' % rules)
        reply = self.session.receive_json()["admin"]
        self.assertEqual(reply["action"], "alerts_set")
        self.assertEqual(self.admin.requests[-1]["user"], "deck")
        self.assertEqual(self.admin.requests[-1]["rules"], {"services": ["nginx"], "disk": 90, "kinds": {"new_port": True}})
        self.session.send_text('{"admin": "integrity_scan"}')
        self.assertEqual(self.session.receive_json()["admin"]["action"], "integrity_scan")
        self.assertEqual(self.admin.requests[-1]["action"], "integrity_scan")
        self.assertNotIn("rules", self.admin.requests[-1])
        self.assertEqual(self.helper.from_browser, [])

    def test_rules_must_be_an_object_and_not_too_long(self):
        before = len(self.admin.requests)
        for message in ('{"admin":"alerts_set","rules":"x"}', '{"admin":"alerts_set","rules":[1]}',
                        '{"admin":"alerts_set","rules":{"services":["%s"]}}' % ("a" * 4100)):
            self.session.send_text(message)
        self.session.send_text('{"admin": "status"}')
        self.assertEqual(self.session.receive_json()["admin"]["action"], "status")
        self.assertEqual(len(self.admin.requests), before + 1)

    def test_odd_requests_are_dropped_quietly(self):
        for message in ('{"admin": "reboot"}', '{"admin": "ban", "ip": 5}', '{"admin": "ban", "ip": "%s"}' % ("1" * 60),
                        '{"admin": ["ban"]}', '{"admin" nonsense'):
            self.session.send_text(message)
        self.session.send_text('{"admin": "status"}')  # the first answer is for this one
        self.assertEqual(self.session.receive_json()["admin"]["action"], "status")
        self.assertEqual(len(self.admin.requests), 1)
        self.assertEqual(self.helper.from_browser, [])

    def test_only_known_fields_of_the_answer_reach_the_page(self):
        self.admin.reply = b'{"ok": true, "can": true, "bans": [], "secret": "x", "backend": "ufw"}\n'
        self.session.send_text('{"admin": "status"}')
        reply = self.session.receive_json()["admin"]
        self.assertNotIn("secret", reply)
        self.assertEqual(reply["backend"], "ufw")

    def test_a_helper_that_talks_nonsense_is_an_error_not_a_crash(self):
        for garbage in (b"not json\n", b"[1, 2]\n", b""):
            self.admin.reply = garbage
            self.session.send_text('{"admin": "ban", "ip": "8.8.8.8"}')
            reply = self.session.receive_json()["admin"]
            self.assertFalse(reply["ok"])

    def test_without_the_helper_status_is_quiet_and_ban_fails(self):
        with mock.patch.object(server, "ADMIN_HELPER", os.path.join(self.directory.name, "missing.sock")):
            self.session.send_text('{"admin": "status"}')
            status = self.session.receive_json()["admin"]
            self.session.send_text('{"admin": "ban", "ip": "8.8.8.8"}')
            ban = self.session.receive_json()["admin"]
        self.assertEqual((status["ok"], status["can"]), (True, False))
        self.assertEqual((ban["ok"], ban["can"]), (False, False))
        self.assertIn("not running", ban["error"])

if __name__ == "__main__":
    unittest.main()
