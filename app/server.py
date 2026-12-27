"""Web server: passes the login to the PAM helper, then relays the bridge."""
import asyncio
import contextlib
import hmac
import ipaddress
import json
import logging
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import geo, metrics

BASE = Path(__file__).resolve().parent.parent
HELPER = os.environ.get("TUXDECK_SOCKET", "/run/tuxdeck.sock")
ADMIN_HELPER = os.environ.get("TUXDECK_ADMIN_SOCKET", "/run/tuxdeck-admin.sock")  # blocks addresses, see admin.py
ADMIN_ACTIONS = ("status", "rules", "ban", "unban", "start", "stop", "restart",
                 "alerts", "alerts_set", "alerts_test", "alerts_check", "integrity_scan", "integrity_accept", "proc_signal", "proc_nice")
WINDOW = 300               # seconds that a failed login is remembered
MAX_FAILURES = 5           # failed logins per address (an IPv6 /64 counts as one address)
MAX_NAME_FAILURES = 20     # failed logins for one typed username, from anywhere
MAX_CONNECTIONS = 20       # open sockets per address
MAX_SESSIONS = 48          # logged-in sessions in all (the login socket allows 64)
MAX_USER_SESSIONS = 6      # logged-in sessions for one account
LOGIN_SLOTS = 12           # logins being checked at the same moment
FIRST_MESSAGE_SECONDS = 10
METRICS_TOKEN_FILE = os.environ.get("TUXDECK_METRICS_TOKEN", "/etc/tuxdeck/metrics.token")  # no file: /metrics is off
TWOFACTOR_OPS = ("status", "begin", "confirm", "disable")
PING = '{"ping":1}'        # sent by the page while someone is using it

log = logging.getLogger("uvicorn.error")
metric_failures = {}       # address -> times of recent wrong /metrics tokens
failures = {}              # address -> times of recent failed logins
name_failures = {}         # typed username -> times of recent failed logins
open_sockets = {}          # address -> number of open sockets
sessions = {}              # account -> number of open sessions
_slots = None
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; base-uri 'none'; "
        "form-action 'none'; object-src 'none'; frame-ancestors 'none'")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Cache-Control"] = "no-cache"  # always check for a newer version after an update
    return response


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html")


@app.get("/sw.js")
def service_worker():
    # must be served from the root so it may control the whole app
    return FileResponse(BASE / "static" / "sw.js", media_type="text/javascript")


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(BASE / "static" / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/metrics")
def prometheus(request: Request):
    """Numbers for Prometheus. Off (404) until a token exists; then only with `Authorization: Bearer <token>`."""
    token = metrics.read_token(METRICS_TOKEN_FILE)
    if token is None:
        return PlainTextResponse("Not found", status_code=404)
    key = address_key(request.client.host if request.client else "?")
    if recent(metric_failures, key) >= MAX_FAILURES:
        return PlainTextResponse("Too many wrong tokens. Try again later.", status_code=429)
    given = request.headers.get("authorization", "")
    if not (given.startswith("Bearer ") and hmac.compare_digest(given[7:].strip().encode(), token.encode())):
        metric_failures.setdefault(key, []).append(time.monotonic())
        prune(metric_failures)
        return PlainTextResponse("Unauthorized", status_code=401, headers={"WWW-Authenticate": "Bearer"})
    return PlainTextResponse(metrics.render({"tuxdeck_dashboard_sessions": ("Logged-in dashboard sessions.", sum(sessions.values()))}),
                             media_type="text/plain; version=0.0.4")


def idle_seconds():
    """How long a dashboard may sit untouched. TUXDECK_IDLE_MINUTES changes it; 0 turns it off."""
    try:
        minutes = float(os.environ.get("TUXDECK_IDLE_MINUTES", "15"))
    except ValueError:
        minutes = 15.0
    return max(0.0, minutes) * 60


def address_key(address):
    """Who counts as one client. An IPv6 attacker owns a whole /64, so the /64 is the address."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if ip.version == 6:
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


def recent(table, key):
    """Number of failures still remembered for this key."""
    now = time.monotonic()
    times = [t for t in table.get(key, ()) if now - t < WINDOW]
    if times:
        table[key] = times
    else:
        table.pop(key, None)
    return len(times)


def prune(table):
    """Forget keys whose failures have all expired, so a spray from many addresses cannot fill memory."""
    if len(table) > 1000:
        for key in list(table):
            recent(table, key)


def forget(attempt, *keys):
    for table, key in keys:
        if attempt in table.get(key, ()):
            table[key].remove(attempt)


def admit(address):
    """Count an open socket; None when this address already has too many."""
    key = address_key(address)
    if open_sockets.get(key, 0) >= MAX_CONNECTIONS:
        return None
    open_sockets[key] = open_sockets.get(key, 0) + 1
    return key


def release(key):
    open_sockets[key] -= 1
    if open_sockets[key] <= 0:
        del open_sockets[key]


def open_session(user):
    if sum(sessions.values()) >= MAX_SESSIONS or sessions.get(user, 0) >= MAX_USER_SESSIONS:
        return False
    sessions[user] = sessions.get(user, 0) + 1
    return True


def close_session(user):
    sessions[user] -= 1
    if sessions[user] <= 0:
        del sessions[user]


def slots():
    global _slots
    if _slots is None:  # made on first use, inside the running event loop
        _slots = asyncio.Semaphore(LOGIN_SLOTS)
    return _slots


async def authenticate(ws, mode):
    """Check the login on a new WebSocket. Returns (reader, writer) for the helper, or None."""
    # Reject pages from other sites trying to use this socket.
    if urlsplit(ws.headers.get("origin", "")).netloc != ws.headers.get("host"):
        await ws.close(code=1008)
        return None
    await ws.accept()
    address = ws.client.host if ws.client else ""
    key = address_key(address)
    try:
        raw = await asyncio.wait_for(ws.receive_text(), FIRST_MESSAGE_SECONDS)
        if len(raw) > 4096:
            raise ValueError
        login = json.loads(raw)
        user, password = login["user"], login["password"]
        if not isinstance(user, str) or not isinstance(password, str):
            raise ValueError
        code = login.get("code") or ""
        if not isinstance(code, str) or len(code) > 40:
            raise ValueError
        size = {"code": code}
        if mode == "2fa":
            if login.get("op") not in TWOFACTOR_OPS:
                raise ValueError
            size.update({"mode": "2fa", "op": login["op"]})
        if mode == "terminal":
            size.update({"mode": "terminal", "cols": min(max(int(login["cols"]), 1), 500),
                         "rows": min(max(int(login["rows"]), 1), 200)})
    except (WebSocketDisconnect, asyncio.TimeoutError, ValueError, KeyError, TypeError,
            OverflowError, RecursionError):
        # Not a login message from our page. Close it ourselves instead of relying on the server.
        with contextlib.suppress(RuntimeError, OSError):
            await ws.close(code=1008)
        return None

    async def fail(message):
        await ws.send_json({"error": message})
        await ws.close()
        return None

    name = user.lower()[:64]
    prune(failures)
    prune(name_failures)
    if recent(failures, key) >= MAX_FAILURES or recent(name_failures, name) >= MAX_NAME_FAILURES:
        return await fail("Too many failed logins. Wait 5 minutes.")
    # Count the attempt before checking it, so parallel guesses are limited too.
    attempt = time.monotonic()
    failures.setdefault(key, []).append(attempt)
    name_failures.setdefault(name, []).append(attempt)
    counted = ((failures, key), (name_failures, name))
    if not user or len(user) > 64 or len(password) > 1024:
        log.warning("Failed login for %r from %s", user[:64], address)
        return await fail("Wrong username or password.")

    try:
        await asyncio.wait_for(slots().acquire(), 10)
    except asyncio.TimeoutError:
        forget(attempt, *counted)
        return await fail("The server is busy. Try again in a moment.")
    writer = None
    try:
        reader, writer = await asyncio.open_unix_connection(HELPER, limit=4 * 1024 * 1024)
        request = {"user": user, "password": password, "address": address, **size}
        writer.write((json.dumps(request) + "\n").encode())
        await writer.drain()
        answer = json.loads(await asyncio.wait_for(reader.readline(), 40))
    except (OSError, ValueError, asyncio.TimeoutError) as error:
        log.error("Login helper failed: %s", error)
        forget(attempt, *counted)
        if writer:
            writer.close()
        return await fail("Login service is not available.")
    finally:
        slots().release()
    del password, login, request
    if answer.get("need_code"):  # the password was right: ask for the code. That step is not a guess, so it is not counted
        writer.close()
        forget(attempt, *counted)
        await ws.send_json({"need_code": True})
        await ws.close()
        return None
    if "error" in answer:
        writer.close()
        log.warning("Failed login for %r from %s", user[:64], address)
        return await fail(answer["error"])
    forget(attempt, *counted)
    if mode == "2fa":  # a settings request: answer it and finish, no session
        writer.close()
        log.info("Two-factor %s by %r from %s", size.get("op"), user, address)
        await ws.send_json(answer)
        await ws.close()
        return None
    if not open_session(user):
        writer.close()
        return await fail("Too many open sessions. Close one and try again.")
    log.info("%s by %r from %s", "Terminal opened" if mode == "terminal" else "Login", user, address)
    ws.state.user = user
    return reader, writer


async def run_until_first_ends(*coroutines):
    tasks = [asyncio.create_task(c) for c in coroutines]
    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def ask_admin(action, ip, user, client, unit=None, rules=None, target=None):
    """Pass one request to the firewall helper (a separate program with the rights this server lacks)."""
    gone = {"ok": action in ("status", "rules"), "can": False,
            "error": "The firewall helper is not running (systemctl status tuxdeck-admin.socket)."}
    body = {"action": action, "ip": ip, "user": user, "client": client}
    if unit is not None:
        body["unit"] = unit
    if rules is not None:
        body["rules"] = rules
    if target is not None:
        body["target"] = target
    request = json.dumps(body).encode() + b"\n"
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(ADMIN_HELPER), 5)
    except (OSError, asyncio.TimeoutError):
        return gone
    try:
        writer.write(request)
        await writer.drain()
        reply = json.loads(await asyncio.wait_for(reader.readline(), 30))
    except (OSError, asyncio.TimeoutError, ValueError, asyncio.LimitOverrunError):
        return {"ok": False, "error": "The firewall helper did not answer."}
    finally:
        writer.close()
    if not isinstance(reply, dict):
        return {"ok": False, "error": "The firewall helper did not answer."}
    return {k: reply[k] for k in ("ok", "can", "error", "backend", "bans", "note", "service", "action", "firewall", "alerts", "results", "started", "proc") if k in reply}


async def relay_admin(ws, message):
    """The page asked for {"admin": "status" | "ban" | "unban", "ip": "..."}; answer it here, not in the bridge."""
    try:
        request = json.loads(message)
        action, ip, unit, rules, target = request.get("admin"), request.get("ip"), request.get("unit"), request.get("rules"), request.get("target")
    except (ValueError, AttributeError):
        return
    if action not in ADMIN_ACTIONS or not (ip is None or isinstance(ip, str) and len(ip) <= 45) \
            or not (unit is None or isinstance(unit, str) and len(unit) <= 90) \
            or not (rules is None or isinstance(rules, dict)) or not (target is None or isinstance(target, dict)):
        return
    reply = await ask_admin(action, ip, ws.state.user, ws.client.host, unit, rules, target)
    if action not in ("status", "alerts"):
        log.info("%s %r by %r from %s: %s", action, ip or unit, ws.state.user, ws.client.host, "done" if reply.get("ok") else reply.get("error"))
    await ws.send_text(json.dumps({"admin": {**reply, "action": action, "ip": ip, "unit": unit}}))


async def serve_dashboard(ws):
    connection = await authenticate(ws, "dashboard")
    if not connection:
        return
    reader, writer = connection
    limit = idle_seconds()
    last_active = time.monotonic()

    async def relay():
        while line := await reader.readline():
            if b'"security"' in line:  # add countries to login activity
                try:
                    reading = json.loads(line)
                    geo.annotate(reading.get("security"))
                    line = json.dumps(reading).encode()
                except ValueError:
                    pass
            await ws.send_text(line.decode(errors="replace"))

    async def watch_browser():
        nonlocal last_active
        while True:
            message = await ws.receive_text()  # e.g. {"range": 7}; the bridge checks it
            last_active = time.monotonic()  # the page only sends messages while someone is using it
            # Most requests are tiny. The server list is longer, file requests carry paths, and an upload piece is about 48 KB.
            limit_here = (70000 if message.startswith('{"fs":{"op":"put"') else 9000 if message.startswith('{"fs"')
                          else 12000 if message.startswith('{"probe"') else 500 if message.startswith('{"logq"')
                          else 4000 if message.startswith('{"admin":"alerts_set"') else 200)
            if message != PING and len(message) <= limit_here and "\n" not in message:
                if message.startswith('{"admin"'):
                    await relay_admin(ws, message)
                else:
                    writer.write(message.encode() + b"\n")
                    await writer.drain()

    async def watch_idle():
        if not limit:
            await asyncio.Event().wait()
        while True:
            await asyncio.sleep(max(0.5, min(5, limit / 4)))
            if time.monotonic() - last_active > limit:
                log.info("Logged out %r from %s after %d minutes without use", ws.state.user, ws.client.host, limit // 60)
                await ws.send_json({"idle": True})
                await ws.close()
                return

    try:
        await ws.send_json({"idle_limit": limit})
        await run_until_first_ends(relay(), watch_browser(), watch_idle())
    finally:
        writer.close()  # the bridge exits when its connection closes
        close_session(ws.state.user)


async def authenticate_only(ws):
    """Two-factor settings: authenticate() answers the request itself, so there is nothing left to serve."""
    await authenticate(ws, "2fa")


async def serve_terminal(ws):
    """A shell for the logged-in user. The password is asked for again every time."""
    connection = await authenticate(ws, "terminal")
    if not connection:
        return
    reader, writer = connection

    async def to_browser():
        while line := await reader.readline():
            await ws.send_text(line.decode(errors="replace"))

    async def to_shell():
        while True:
            message = await ws.receive_text()
            if len(message) > 64 * 1024 or "\n" in message:
                return  # not something our page sends
            writer.write(message.encode() + b"\n")
            await writer.drain()

    try:
        await ws.send_json({"ok": True})
        await run_until_first_ends(to_browser(), to_shell())
    finally:
        writer.close()  # ends the shell
        close_session(ws.state.user)
        log.info("Terminal closed by %r from %s", ws.state.user, ws.client.host)


async def guarded(ws, serve):
    """Limit the sockets one address can hold open, and keep dropped connections quiet."""
    key = admit(ws.client.host if ws.client else "")
    if key is None:
        await ws.close(code=1013)
        return
    try:
        await serve(ws)
    except (WebSocketDisconnect, RuntimeError, OSError):
        pass
    finally:
        release(key)


@app.websocket("/ws")
async def dashboard(ws: WebSocket):
    await guarded(ws, serve_dashboard)


@app.websocket("/2fa")
async def twofactor(ws: WebSocket):
    await guarded(ws, authenticate_only)


@app.websocket("/term")
async def terminal(ws: WebSocket):
    await guarded(ws, serve_terminal)
