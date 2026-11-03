"""🔐 Canonical-path guard — an early ASGI layer, before CSRF, routing, authentication and any `request.url`.

Why: uvicorn percent-decodes the path into `scope["path"]` (`…/map%0A` → `…/map\\n`). Starlette routes on that value
with regexes ending in `$`, which in Python also match before a final "\\n" — so the route still matched, while
`request.url.path` silently drops the newline (URL parsing strips it). Checks built on `request.url.path` therefore
saw a clean path and let the request through (QA, real uvicorn: PUT `/map%0A` → 201).

Rule: a request whose decoded path (`scope["path"]`) or raw path (`scope["raw_path"]`) carries a control or line-break
character is answered 404 before CSRF, routing and authentication. No legitimate URL of this application contains one.

Headers: the guard sits INSIDE the shared `security_headers` middleware (app/main.py), so its 404 gets the same
X-Content-Type-Options / X-Frame-Options / Referrer-Policy as every other response. That policy chooses Cache-Control
by path (none for most paths), so the guard marks only its own answer `Cache-Control: no-store`."""
from starlette.responses import JSONResponse, PlainTextResponse

# C0 controls, DEL, C1 controls (incl. U+0085 NEL), and the Unicode line/paragraph separators
_FORBIDDEN = frozenset([*range(0x00, 0x20), 0x7F, *range(0x80, 0xA0), 0x2028, 0x2029])


def non_canonical(path: str, raw_path: bytes | None = None) -> bool:
    if any(ord(ch) in _FORBIDDEN for ch in path):
        return True
    return raw_path is not None and any(b < 0x20 or b == 0x7F for b in raw_path)


class CanonicalPathGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and non_canonical(scope.get("path", ""), scope.get("raw_path")):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            api = scope.get("path", "").startswith("/api/")
            headers = {"Cache-Control": "no-store"}
            response = JSONResponse({"error": "Not Found"}, status_code=404, headers=headers) if api \
                else PlainTextResponse("Not Found", status_code=404, headers=headers)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
