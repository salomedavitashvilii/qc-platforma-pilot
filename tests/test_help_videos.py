"""/help video block: only surveyor, field manager and Admin, only listed files, nothing when the files are absent. Synthetic files in a temp folder."""
import json

import pytest
from fastapi.testclient import TestClient

from app import domain as D
from app.main import app
from app.routes import help as H

BODY = b"0123456789" * 100
VIDEO = dict(key="qc", file="02-qc", title="QC ოქმები", description="აღწერა", duration=114.3, chapters=[dict(title="სია", start=4.0)], cues=[])


@pytest.fixture()
def videos(tmp_path, monkeypatch):
    (tmp_path / "02-qc.mp4").write_bytes(BODY)
    (tmp_path / "02-qc.vtt").write_text("WEBVTT\n", encoding="utf-8")
    (tmp_path / "secret.mp4").write_bytes(BODY)
    (tmp_path / "manifest.json").write_text(json.dumps(dict(full=None, videos=[VIDEO])), encoding="utf-8")
    monkeypatch.setattr(H, "VIDEO_DIR", tmp_path)
    return tmp_path


def client(people, key, role):
    c = TestClient(app)
    assert c.post("/login/demo", data={"user_id": people[key].id, "role": role}, headers={"origin": "http://testserver"}).status_code == 200
    return c


@pytest.mark.parametrize("key,role", [("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("admin", D.ADMIN)])
def test_block_and_files_for_surveyor_manager_and_admin(db, people, videos, key, role):
    with client(people, key, role) as c:
        html = c.get("/help").text
        assert 'id="videos"' in html and "/static/js/help-video.js" in html and 'preload="metadata"' in html and 'kind="subtitles"' in html
        r = c.get("/help/video/02-qc.mp4")
        assert r.status_code == 200 and r.headers["content-type"] == "video/mp4" and r.content == BODY
        assert c.get("/help/video/02-qc.vtt").headers["content-type"].startswith("text/vtt")


def test_seeking_is_served_by_range(db, people, videos):
    with client(people, "sv", D.SURVEYOR) as c:
        r = c.get("/help/video/02-qc.mp4", headers={"Range": "bytes=10-19"})
    assert r.status_code == 206 and r.content == BODY[10:20]


@pytest.mark.parametrize("key,role", [("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER)])
def test_other_roles_get_neither(db, people, videos, key, role):
    with client(people, key, role) as c:
        assert 'id="videos"' not in c.get("/help").text
        assert c.get("/help/video/02-qc.mp4").status_code == 404


def test_anonymous_cannot_fetch(db, videos):
    with TestClient(app) as c:
        assert c.get("/help/video/02-qc.mp4", follow_redirects=False).status_code in (303, 401, 403)


@pytest.mark.parametrize("name", ["secret.mp4", "manifest.json", "..%2F..%2Fmain.py", "02-qc.exe"])
def test_only_listed_files_are_served(db, people, videos, name):
    with client(people, "sv", D.SURVEYOR) as c:
        assert c.get(f"/help/video/{name}").status_code == 404


def test_no_files_no_block_and_the_rest_of_help_stays(db, people, tmp_path, monkeypatch):
    monkeypatch.setattr(H, "VIDEO_DIR", tmp_path / "none")
    with client(people, "sv", D.SURVEYOR) as c:
        html = c.get("/help").text
    assert 'id="videos"' not in html and "guide-search" in html and "/static/js/help-video.js" not in html


def test_search_hides_the_player(db, people, videos):
    with client(people, "sv", D.SURVEYOR) as c:
        assert 'id="videos"' not in c.get("/help?q=კომენტარი").text


def test_a_video_without_subtitles_plays_and_has_no_track(db, people, videos):
    (videos / "02-qc.vtt").unlink()
    with client(people, "sv", D.SURVEYOR) as c:
        html = c.get("/help").text
        assert 'id="videos"' in html and "<track" not in html and "hv-chapter" in html
        assert c.get("/help/video/02-qc.mp4").status_code == 200 and c.get("/help/video/02-qc.vtt").status_code == 404
