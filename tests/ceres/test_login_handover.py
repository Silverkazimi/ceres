"""A Keychain login goes along when the player moves between Ceres's own pages in one tab, and only then (maintainer, 29 Dec 2026: "a double login is
unnecessary"; and before: "Keychain can never stay longer online, not even for a minute"). The server's side; the pages are in
test_login_handover_browser.py."""
from __future__ import annotations

import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

from ceres import account_home, auth, routes_auth

from .test_single_login_sessions import _history, page, server

SOON = auth.HANDOVER_SECONDS - 1
LATE = auth.HANDOVER_SECONDS + 1


def _login(web, account="alice", wallet="keychain"):
    token = web.post("/api/auth/verify", json={"account": account, "wallet": wallet}).json().get("token")
    return {"Authorization": f"Bearer {token}", "X-Ceres-Account": account}


def _take(web, code, account="alice"):
    return web.post("/api/auth/handover/take", json={"code": code, "account": account})


def test_the_next_page_gets_its_own_key_once(tmp_path, monkeypatch):
    web = page(server(tmp_path, monkeypatch))
    old = _login(web)
    before = web.get("/api/auth/session", headers=old).json()
    code = web.post("/api/auth/handover", headers=old).json()["code"]
    assert web.put("/api/me/probe", headers=old).status_code == 200, "the page is still open"
    web.post("/api/auth/handover/leave", headers=old)
    assert web.put("/api/me/probe", headers=old).json() == {"account": "alice"}, "its last edits, before the next page is there"
    assert web.post("/api/auth/handover", headers=old).status_code == 409, "but it cannot move again"
    taken = _take(web, code)
    got = taken.json()
    new = {"Authorization": f"Bearer {got.pop('token')}", "X-Ceres-Account": "alice"}
    assert new != old and got == before and "set-cookie" not in taken.headers and not web.cookies
    assert web.put("/api/me/probe", headers=new).status_code == 200
    assert web.put("/api/me/probe", headers=old).json() == {"account": "alice"}, "its last edits, after the next page was faster"
    assert web.post("/api/auth/handover", headers=old).status_code == 409
    assert _take(web, code).status_code == 401, "a code works once"
    assert web.put("/api/me/probe", headers=new).status_code == 200
    web.post("/api/auth/handover/leave", headers=old)   # the left page's report arrives after the next page was faster
    assert web.put("/api/me/probe", headers=new).status_code == 200
    text = _history(tmp_path)
    assert text.count("alice logged in") == 1 and "logged out" not in text
    raw = b"".join(part.read_bytes() for part in (tmp_path / "auth").iterdir())
    assert code.encode() not in raw
    later = time.time() + LATE
    monkeypatch.setattr(auth.time, "time", lambda: later)
    assert web.put("/api/me/probe", headers=old).status_code == 401 and web.put("/api/me/probe", headers=new).status_code == 200, "then never again"


@pytest.mark.parametrize("who", ["old", "new"])
def test_a_log_out_right_after_a_move_ends_both_keys(tmp_path, monkeypatch, who):
    web = page(server(tmp_path, monkeypatch))
    keys = {"old": _login(web)}
    code = web.post("/api/auth/handover", headers=keys["old"]).json()["code"]
    keys["new"] = {**keys["old"], "Authorization": f"Bearer {_take(web, code).json()['token']}"}
    web.post("/api/auth/logout", headers=keys[who])
    assert [web.put("/api/me/probe", headers=key).status_code for key in keys.values()] == [401, 401]


def test_a_code_is_refused_late_for_another_account_and_from_another_site(tmp_path, monkeypatch):
    app = server(tmp_path, monkeypatch)
    web = page(app)
    for account, change in (("bob", {}), ("alice", {"X-Ceres-Request": ""}), ("alice", {"Origin": "https://evil.example"})):
        login = _login(web)
        code = web.post("/api/auth/handover", headers=login).json()["code"]
        assert web.post("/api/auth/handover/take", json={"code": code, "account": account}, headers=change).status_code in (401, 403), (account, change)
    assert _take(web, None).status_code == 401 and _take(web, "x" * 43).status_code == 401
    sessions = auth.Sessions()
    now = time.time()
    token = sessions.create("alice", now=now, wallet="keychain")
    assert sessions.take(sessions.offer(token, now), "alice", now + LATE) is None
    assert sessions.get(token, now + LATE), "the page that stayed open keeps its login"
    first, second = sessions.offer(token, now), sessions.offer(token, now)
    assert sessions.take(first, "alice", now) is None and sessions.take(second, "alice", now)


def test_a_move_extends_nothing():
    sessions = auth.Sessions()
    now = time.time()
    token = sessions.create("alice", now=now, wallet="keychain", lasts=3600)
    ends = sessions.get(token, now).expires
    for step in range(1, 6):
        token, item = sessions.take(sessions.offer(token, now + step), "alice", now + step)
        assert item.expires == ends and item.last_used == now
    assert len(sessions._old) == 5 and sessions.get(token, now + LATE + 6) and sessions.take(sessions.offer(token, now + LATE + 6), "alice", now + LATE + 6)
    assert len(sessions._old) == 1, "old keys are forgotten"
    token = sessions.create("alice", now=now, wallet="keychain")
    assert sessions.get(token, now + auth.PAGE_IDLE_SECONDS + 1) is None
    token = sessions.create("alice", now=now, wallet="keychain", lasts=60)
    assert sessions.take(sessions.offer(token, now + 55), "alice", now + 61) is None, "over is over"


def test_a_login_nobody_picks_up_ends_on_the_server(tmp_path):
    sessions = auth.Sessions(tmp_path / "auth" / "sessions.sqlite3")
    now = time.time()
    token = sessions.create("alice", now=now, wallet="keychain")
    code = sessions.offer(token, now)
    assert [sessions.leave(token, now + 1) for _again in range(3)] == ["waits", "known", "known"] and sessions.get(token, now + 1) and sessions.get(token, now + LATE) is None
    sessions.end_left(now + SOON)
    assert "alice keychain" in _history(tmp_path)
    sessions.end_left(now + LATE)
    assert "alice logged out with keychain" in _history(tmp_path) and "alice keychain" not in _history(tmp_path)
    assert sessions.take(code, "alice", now + SOON) is None and not sessions._left
    token = sessions.create("alice", now=now, wallet="keychain")
    sessions.offer(token, now)
    assert not sessions.leave(token, now + LATE), "an old code holds nothing back"


def test_a_left_page_starts_one_timer_and_that_timer_ends_the_login(tmp_path, monkeypatch):
    timers = []

    class Loop:
        def call_later(self, delay, call, *args):
            timers.append((delay, call, args))
    monkeypatch.setattr(routes_auth, "asyncio", SimpleNamespace(get_running_loop=Loop))   # only for these routes, not for Python itself
    web = page(server(tmp_path, monkeypatch))
    login = _login(web)
    web.post("/api/auth/handover", headers=login)
    for _again in range(5):
        assert web.post("/api/auth/handover/leave", headers=login).status_code == 200
    assert [delay for delay, _call, _args in timers] == [LATE], "one, however often the page reports it"
    moved = _login(web)
    _take(web, web.post("/api/auth/handover", headers=moved).json()["code"])
    for _again in range(5):
        web.post("/api/auth/handover/leave", headers=moved)
    web.post("/api/auth/handover/leave", headers=_login(web))   # no code: it ends at once
    assert len(timers) == 1, "a login that moved on or ended needs none"
    later = time.time() + LATE
    monkeypatch.setattr(auth.time, "time", lambda: later)
    _delay, call, args = timers[0]
    call(*args)
    left = web.app.state.auth_sessions
    assert not left._left and len(left._db.execute("SELECT 1 FROM sessions").fetchall()) == 1, "only the login that moved on is left"
    assert _history(tmp_path).count("alice logged out") == 2


@pytest.mark.parametrize("path", ["logout", "logout-all"])
def test_a_log_out_beats_a_move(tmp_path, monkeypatch, path):
    web = page(server(tmp_path, monkeypatch))
    login = _login(web)
    code = web.post("/api/auth/handover", headers=login).json()["code"]
    web.post(f"/api/auth/{path}", headers=login)
    assert _take(web, code).status_code == 401


def test_only_an_open_keychain_page_can_ask_for_a_code(tmp_path, monkeypatch):
    web = page(server(tmp_path, monkeypatch))
    login = _login(web)
    assert web.post("/api/auth/handover").status_code == 401
    assert web.post("/api/auth/handover", headers={**login, "X-Ceres-Account": "bob"}).status_code == 401
    assert web.post("/api/auth/handover", headers={**login, "Origin": "https://evil.example"}).status_code == 403
    web.post("/api/auth/verify", json={"account": "bob", "wallet": "hiveauth"})   # another tab: a cookie, which moves by itself
    assert web.post("/api/auth/handover").status_code == 409
    web.post("/api/auth/handover/leave", headers=login)   # without a code the page is simply gone
    assert web.put("/api/me/probe", headers=login).status_code == 401 and web.get("/api/auth/session").json()["account"] == "bob"
    assert "alice logged out" in _history(tmp_path)


def test_a_broken_login_file_moves_nobody(tmp_path, monkeypatch):
    app = server(tmp_path, monkeypatch)
    web = page(app)
    code = web.post("/api/auth/handover", headers=_login(web)).json()["code"]
    app.state.auth_sessions._db.close()
    assert _take(web, code).status_code == 503
    routes_auth._end_left(app.state.auth_sessions)   # the timer's own call raises nothing


def test_the_laptop_passes_the_move_on_and_keeps_nothing(tmp_path, monkeypatch):
    app = server(tmp_path, monkeypatch)
    app.state.account_home = "https://home.example"
    app.middleware("http")(account_home.middleware)
    calls = []

    def home(origin, method, path, body, headers):
        calls.append((path, headers, body))
        return 200, {"content-type": "application/json"}, json.dumps({"account": "alice", "token": "t" * 43}).encode()
    monkeypatch.setattr(account_home, "_call", home)
    web = page(app)
    web.cookies.set("ceres_login_27399", "h" * 43)   # another tab's HiveAuth login
    assert _take(web, "c" * 43).json()["token"] == "t" * 43
    path, headers, body = calls[-1]
    assert path == "/api/auth/handover/take" and "authorization" not in headers and headers["x-ceres-request"] == "1" and json.loads(body)["code"] == "c" * 43
    web.post("/api/auth/handover/leave", headers={"Authorization": f"Bearer {'t' * 43}"})
    assert calls[-1][1]["authorization"] == f"Bearer {'t' * 43}" and web.cookies["ceres_login_27399"] == "h" * 43
    assert not (tmp_path / "auth").exists() or not sqlite3.connect(tmp_path / "auth" / "sessions.sqlite3").execute("SELECT * FROM sessions").fetchall()
