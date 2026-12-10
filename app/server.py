"""Web server: checks the login over SSH to localhost, then relays the bridge."""
import asyncio
import glob
import json
import logging
import time
from pathlib import Path
from urllib.parse import urlsplit

import asyncssh
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

BASE = Path(__file__).resolve().parent.parent
BRIDGE = f"python3 {BASE / 'app' / 'bridge.py'}"
SSH_PORT = 22
MAX_FAILURES, WINDOW = 5, 300  # 5 failed logins per 5 minutes per address

log = logging.getLogger("uvicorn.error")
failures = {}
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html")


def known_hosts():
    """Trust only this machine's own SSH host keys."""
    lines = []
    for path in glob.glob("/etc/ssh/ssh_host_*_key.pub"):
        key = " ".join(Path(path).read_text().split()[:2])
        host = "127.0.0.1" if SSH_PORT == 22 else f"[127.0.0.1]:{SSH_PORT}"
        lines.append(f"{host} {key}")
    return asyncssh.import_known_hosts("\n".join(lines) + "\n")


def recent_failures(address):
    now = time.monotonic()
    failures[address] = [t for t in failures.get(address, []) if now - t < WINDOW]
    return len(failures[address])


@app.websocket("/ws")
async def session(ws: WebSocket):
    # Reject pages from other sites trying to use this socket.
    if urlsplit(ws.headers.get("origin", "")).netloc != ws.headers.get("host"):
        await ws.close(code=1008)
        return
    await ws.accept()
    address = ws.client.host
    try:
        login = json.loads(await asyncio.wait_for(ws.receive_text(), 30))
        user, password = str(login["user"]), str(login["password"])
    except (WebSocketDisconnect, asyncio.TimeoutError, ValueError, KeyError, TypeError):
        return

    async def fail(message):
        await ws.send_json({"error": message})
        await ws.close()

    if recent_failures(address) >= MAX_FAILURES:
        return await fail("Too many failed logins. Wait 5 minutes.")
    if user == "root":
        return await fail("Root login is not allowed. Use a normal account.")
    # Count the attempt before checking it, so parallel guesses are limited too.
    attempt = time.monotonic()
    failures[address].append(attempt)
    try:
        conn = await asyncssh.connect(
            "127.0.0.1", SSH_PORT, username=user, password=password,
            known_hosts=known_hosts(), client_keys=None, agent_path=None,
            config=None, login_timeout=15)
    except asyncssh.PermissionDenied:
        log.warning("Failed login for %r from %s", user, address)
        return await fail("Wrong username or password.")
    except (OSError, asyncssh.Error) as error:
        log.error("SSH to localhost failed: %s", error)
        return await fail("Cannot reach SSH on this server.")
    del password, login
    if attempt in failures.get(address, []):
        failures[address].remove(attempt)
    log.info("Login by %r from %s", user, address)

    async def relay():
        async with conn.create_process(BRIDGE) as process:
            async for line in process.stdout:
                await ws.send_text(line)

    async def watch_browser():
        while True:
            await ws.receive_text()

    async with conn:
        tasks = [asyncio.create_task(relay()), asyncio.create_task(watch_browser())]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
