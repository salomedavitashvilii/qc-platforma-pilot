# -*- coding: utf-8 -*-
"""
მოთხოვნის DB მეტრიკები (T-036 A, 2026-11-24): SQL-ის რაოდენობა და ჯამური დრო — `Server-Timing`-სა და ნელი
მოთხოვნის ლოგში (`main.security_headers`).

  • `start()` / `stop(token)` — middleware-ში; მოთხოვნის მეტრიკის ობიექტი contextvar-შია. Starlette-ის
    `BaseHTTPMiddleware` და threadpool (sync endpoint) context-ის **ასლს** იღებენ — ობიექტი იგივეა, ამიტომ
    endpoint-ის / შაბლონის SQL ამ ობიექტში ჯამდება; პარალელური მოთხოვნები — თითო საკუთარ context-ში.
  • SQLAlchemy-ის cursor event-ები **Engine კლასზე** — ყველა engine, მათ შორის block_order-ის დამხმარე
    (`_aux_engine`, ზარმაცად იქმნება) ცალკე რეგისტრაციის გარეშე.
  • 🔐 ინახება მხოლოდ რიცხვები: SQL ტექსტი, პარამეტრები, query string, პირის მონაცემი — არა.
  • მოთხოვნის გარეთ (სკრიპტი, ფონური ნაკადი context-ის გარეშე) — არაფერი იწერება.
"""
import threading
import time
from contextvars import ContextVar

from sqlalchemy import event
from sqlalchemy.engine import Engine


class Metrics:
    __slots__ = ("sql", "db_ns", "_lock")

    def __init__(self):
        self.sql = 0
        self.db_ns = 0
        self._lock = threading.Lock()     # ერთი მოთხოვნა იშვიათად, მაგრამ შეიძლება ორ ნაკადს იყენებდეს

    def add(self, ns):
        with self._lock:
            self.sql += 1
            self.db_ns += ns

    @property
    def db_ms(self) -> float:
        return self.db_ns / 1e6


_current: ContextVar = ContextVar("qcp_request_metrics", default=None)


def start():
    """→ (token, Metrics). `stop(token)` — აუცილებლად finally-ში (შეცდომაზეც)."""
    m = Metrics()
    return _current.set(m), m


def stop(token) -> None:
    _current.reset(token)


def current():
    return _current.get()


_T0 = "_qcp_t0"


@event.listens_for(Engine, "before_cursor_execute")
def _before(conn, cursor, statement, parameters, context, executemany):
    if _current.get() is not None and context is not None:
        setattr(context, _T0, time.perf_counter_ns())


@event.listens_for(Engine, "after_cursor_execute")
def _after(conn, cursor, statement, parameters, context, executemany):
    m = _current.get()
    t0 = getattr(context, _T0, None) if context is not None else None
    if m is not None and t0 is not None:
        m.add(time.perf_counter_ns() - t0)


@event.listens_for(Engine, "handle_error")
def _error(exc_context):
    """შეცდომით დასრულებული SQL-იც ითვლება (დრო — შეცდომამდე)."""
    m = _current.get()
    ctx = exc_context.execution_context
    t0 = getattr(ctx, _T0, None) if ctx is not None else None
    if m is not None and t0 is not None:
        m.add(time.perf_counter_ns() - t0)
        setattr(ctx, _T0, None)
