# -*- coding: utf-8 -*-
"""/api/health აბრუნებს Live commit-ს (Render-ის RENDER_GIT_COMMIT) Live SHA-ს შესამოწმებლად — მხოლოდ hex, 12 სიმბოლო;
სხვა არაფერი. მხოლოდ გამოგონილი მონაცემი."""
from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import make_item


def get(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)
    else:
        monkeypatch.setenv("RENDER_GIT_COMMIT", value)
    return TestClient(app).get("/api/health").json()


def test_health_reports_live_commit(db, people, monkeypatch):
    make_item(db, people)
    full = "6208f8b1c0ffee0123456789abcdef0123456789"
    assert get(monkeypatch, full) == {"status": "ok", "commit": full[:12]}
    assert get(monkeypatch, full.upper())["commit"] == full[:12]


def test_health_commit_absent_or_not_a_sha(db, people, monkeypatch):
    assert get(monkeypatch, None)["commit"] is None                       # ლოკალურად
    for bad in ("", "abc", "not a sha at all", "6208f8b; rm -rf /", "<script>"):
        assert get(monkeypatch, bad)["commit"] is None, bad
    assert set(get(monkeypatch, None)) == {"status", "commit"}            # სხვა ველი არ ჩნდება
