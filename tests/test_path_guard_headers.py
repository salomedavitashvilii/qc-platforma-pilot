"""QA P3 (7230711 / 0c209f8): the canonical-path guard's early 404 lacked the security headers.
Real uvicorn + raw HTTP. The guard now sits inside `security_headers`, so its 404 carries the shared headers, and it
still answers before CSRF, routing and authentication. Same file on the Map and the F2 branch. Synthetic data only."""
import pytest
from starlette.middleware.base import BaseHTTPMiddleware

from app import domain as D
from app.main import app
from app.path_guard import CanonicalPathGuard
from live_http import live, raw_response, session_cookie  # noqa: F401
from test_preqc_access import login

VID = "pqv1-4e26d932d1f091f386f0082ab69f73eef090a7cc"
SECURITY = {"x-content-type-options": "nosniff", "x-frame-options": "DENY", "referrer-policy": "same-origin"}
GUARDED = [("PUT", f"/api/v1/preqc/validations/{VID}/map%0A"),
           ("GET", f"/preqc/received/{VID}/map.json%0A"),
           ("GET", "/preqc%0A"),
           ("GET", "/static/css/app.css%0A"),                       # the policy would say no-cache here — not for a 404
           ("GET", "/no-such-page%0D"),
           ("POST", "/preqc%E2%80%A8")]


@pytest.mark.parametrize("method,path", GUARDED, ids=[p for _, p in GUARDED])
def test_guard_404_carries_the_four_security_headers(db, live, method, path):
    status, headers, _ = raw_response(live, method, path)
    assert status == 404
    for name, value in SECURITY.items():
        assert headers.get(name) == value, name
    assert headers.get("cache-control") == "no-store"


def test_guard_still_answers_before_csrf(db, people, live):
    with login(people["admin"], D.ADMIN) as c:
        cookie = session_cookie(c)
    status, headers, _ = raw_response(live, "POST", "/preqc%0A", {"Cookie": cookie})     # no Origin: CSRF would say 403
    assert status == 404 and headers.get("x-frame-options") == "DENY"


def test_guard_still_answers_before_authentication(db, live):
    status, headers, _ = raw_response(live, "GET", "/preqc%0A")                          # anonymous: login would say 303
    assert status == 404 and "location" not in headers


def test_middleware_order():
    """Outermost first: security_headers → CanonicalPathGuard → csrf_guard (then routing / auth)."""
    stack = [(m.cls, m.kwargs.get("dispatch")) for m in app.user_middleware]
    names = [getattr(dispatch, "__name__", cls.__name__) if cls is BaseHTTPMiddleware else cls.__name__
             for cls, dispatch in stack]
    assert names == ["security_headers", "CanonicalPathGuard", "csrf_guard"]
    assert stack[1][0] is CanonicalPathGuard


# ── unchanged behaviour of ordinary responses ─────────────────────────────────
def test_ordinary_responses_keep_their_headers(db, people, live):
    status, headers, _ = raw_response(live, "GET", "/static/css/app.css")
    assert status == 200 and headers.get("cache-control") == "no-cache"
    assert all(headers.get(k) == v for k, v in SECURITY.items())
    with login(people["admin"], D.ADMIN) as c:
        cookie = session_cookie(c)
    status, headers, _ = raw_response(live, "GET", "/preqc", {"Cookie": cookie})
    assert status == 200 and headers.get("cache-control") == "no-store"
    assert all(headers.get(k) == v for k, v in SECURITY.items())
    status, headers, _ = raw_response(live, "GET", "/no-such-page")                    # ordinary 404 / redirect
    assert status in (303, 404) and all(headers.get(k) == v for k, v in SECURITY.items())
