"""Real HTTP for raw-path tests: the application under uvicorn on 127.0.0.1 (random port), requests sent through a
plain socket so the request line reaches the server exactly as written (TestClient normalises `%0A` away).
Synthetic data only; the server shares the temporary test database."""
import socket
import threading
import time

import pytest
import uvicorn

from app.config import SESSION_COOKIE
from app.main import app


@pytest.fixture(scope="module")
def live():
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("uvicorn did not start")
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"127.0.0.1:{port}"
    server.should_exit = True
    thread.join(10)


def raw(hostport, method, path, headers=None, body=b""):
    """→ (status, body text). `path` is put on the request line verbatim (percent-escapes included)."""
    host, port = hostport.split(":")
    head = [f"{method} {path} HTTP/1.1", f"Host: {hostport}", f"Content-Length: {len(body)}", "Connection: close"]
    head += [f"{k}: {v}" for k, v in (headers or {}).items()]
    with socket.create_connection((host, int(port)), timeout=20) as s:
        s.sendall(("\r\n".join(head) + "\r\n\r\n").encode("latin-1") + body)
        data = b""
        while chunk := s.recv(65536):
            data += chunk
    status_line, _, rest = data.partition(b"\r\n")
    return int(status_line.split()[1]), rest.partition(b"\r\n\r\n")[2].decode("utf-8", "replace")


def session_cookie(client) -> str:
    """The signed session cookie of a TestClient that has logged in (valid for the live server too)."""
    return f"{SESSION_COOKIE}={client.cookies.get(SESSION_COOKIE)}"


# Non-canonical path suffixes: LF (both cases), CR, CRLF, TAB, NUL, DEL, NEL (C1) and U+2028 (UTF-8 escaped)
BAD_SUFFIXES = ["%0A", "%0a", "%0D", "%0D%0A", "%09", "%00", "%7F", "%C2%85", "%E2%80%A8"]
