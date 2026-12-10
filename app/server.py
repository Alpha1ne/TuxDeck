"""Web server: passes the login to the PAM helper, then relays the bridge."""
import asyncio
import json
import logging
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

BASE = Path(__file__).resolve().parent.parent
HELPER = os.environ.get("TUXDECK_SOCKET", "/run/tuxdeck.sock")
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
    # Count the attempt before checking it, so parallel guesses are limited too.
    attempt = time.monotonic()
    failures[address].append(attempt)
    writer = None
    try:
        reader, writer = await asyncio.open_unix_connection(HELPER, limit=4 * 1024 * 1024)
        request = {"user": user, "password": password, "address": address}
        writer.write((json.dumps(request) + "\n").encode())
        await writer.drain()
        answer = json.loads(await asyncio.wait_for(reader.readline(), 40))
    except (OSError, ValueError, asyncio.TimeoutError) as error:
        log.error("Login helper failed: %s", error)
        if writer:
            writer.close()
        return await fail("Login service is not available.")
    del password, login, request
    if "error" in answer:
        writer.close()
        log.warning("Failed login for %r from %s", user, address)
        return await fail(answer["error"])
    if attempt in failures.get(address, []):
        failures[address].remove(attempt)
    log.info("Login by %r from %s", user, address)

    async def relay():
        while line := await reader.readline():
            await ws.send_text(line.decode(errors="replace"))

    async def watch_browser():
        while True:
            await ws.receive_text()

    tasks = [asyncio.create_task(relay()), asyncio.create_task(watch_browser())]
    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    writer.close()  # the bridge exits when its connection closes
