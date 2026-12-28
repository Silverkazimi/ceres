"""The single login on the server: stored sessions, the HttpOnly cookie, and what a cookie may not do (maintainer, 28 Dec 2026;  section 6)."""
from __future__ import annotations

import json
import sqlite3
import stat
from types import SimpleNamespace

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from ceres import account_home, auth, routes_auth

DAY = 24 * 3600
PAGE = {"X-Ceres-Request": "1"}


def test_a_login_survives_a_restart_and_the_file_holds_no_token(tmp_path):
    path = tmp_path / "auth" / "sessions.sqlite3"
    token = auth.Sessions(path).create("alice", now=0.0, wallet="hiveauth")
    again = auth.Sessions(path)
    assert again.get(token, now=60.0) == auth.Session("alice", 0.0, 0.0, "hiveauth")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert token.encode() not in path.read_bytes()


def test_thirty_days_from_last_use_and_ninety_at_most():
    sessions = auth.Sessions()
    token = sessions.create("alice", now=0.0)
    assert sessions.account_for(token, now=29 * DAY) == "alice"
    assert sessions.account_for(token, now=58 * DAY) == "alice"
    assert sessions.account_for(token, now=87 * DAY) == "alice"
    assert sessions.account_for(token, now=90 * DAY + 1) is None
    idle = sessions.create("alice", now=0.0)
    assert sessions.account_for(idle, now=30 * DAY + 1) is None


def test_one_account_keeps_its_newest_logins_and_never_pushes_out_another():
    sessions = auth.Sessions()
    other = sessions.create("bob", now=1.0)
    tokens = [sessions.create("alice", now=float(index)) for index in range(2, 2 + auth.MAX_SESSIONS_PER_ACCOUNT + 3)]
    alive = [sessions.account_for(token, now=100.0) for token in tokens]
    assert alive == [None] * 3 + ["alice"] * auth.MAX_SESSIONS_PER_ACCOUNT and sessions.account_for(other, now=100.0) == "bob"


def server(tmp_path, monkeypatch, origin=""):
    monkeypatch.setenv("CERES_PUBLIC_ORIGIN", origin)
    app = FastAPI()
    app.state.ceres_config = SimpleNamespace(host="127.0.0.1", port=27399, root=tmp_path)

    async def proof(request, body, purpose):
        return SimpleNamespace(account=body["account"])
    monkeypatch.setattr(routes_auth, "prove", proof)
    monkeypatch.setattr(routes_auth.client_limits, "limit", lambda *a, **k: None)
    app.include_router(routes_auth.router)

    @app.get("/api/me/probe")
    @app.put("/api/me/probe")
    def probe(account: str = Depends(routes_auth.session_account)):
        return {"account": account}
    return app


def page(app, base="http://127.0.0.1:27399"):
    client = TestClient(app, base_url=base)
    client.headers.update({**PAGE, "Origin": base})
    return client


def test_the_page_gets_a_cookie_and_never_the_token(tmp_path, monkeypatch):
    app = server(tmp_path, monkeypatch)
    web = page(app)
    answer = web.post("/api/auth/verify", json={"account": "alice", "wallet": "keychain"})
    cookie = answer.headers["set-cookie"]
    assert answer.status_code == 200 and "token" not in answer.json()
    assert cookie.startswith("ceres_session_27399=") and "HttpOnly" in cookie and "samesite=strict" in cookie.lower() and "secure" not in cookie.lower()
    seen = web.get("/api/auth/session").json()
    assert seen["account"] == "alice" and seen["wallet"] == "keychain" and seen["latest_end"] > seen["expires_at"]
    assert web.put("/api/me/probe").json() == {"account": "alice"}
    assert page(server(tmp_path, monkeypatch)).get("/api/me/probe", headers={"Cookie": cookie.split(";")[0]}).json() == {"account": "alice"}   # a restart


def test_https_pins_the_cookie_to_the_host(tmp_path, monkeypatch):
    web = page(server(tmp_path, monkeypatch, "https://ceres.example"), "https://ceres.example")
    cookie = web.post("/api/auth/verify", json={"account": "alice"}).headers["set-cookie"]
    assert cookie.startswith("__Host-ceres_session=") and "Secure" in cookie and "Path=/" in cookie and "domain" not in cookie.lower()
    assert web.get("/api/me/probe").status_code == 200


@pytest.mark.parametrize("change", [{"X-Ceres-Request": ""}, {"Origin": ""}, {"Origin": "https://evil.example"}])
@pytest.mark.parametrize("method,path", [("PUT", "/api/me/probe"), ("POST", "/api/auth/logout"), ("POST", "/api/auth/logout-all")])
def test_a_cookie_alone_changes_nothing(tmp_path, monkeypatch, change, method, path):
    web = page(server(tmp_path, monkeypatch))
    web.post("/api/auth/verify", json={"account": "alice"})
    assert web.request(method, path, headers=change).status_code == 403
    assert web.get("/api/auth/session").status_code == 200


def test_logout_ends_this_browser_and_logout_all_ends_every_device(tmp_path, monkeypatch):
    app = server(tmp_path, monkeypatch)
    one, two, three = page(app), page(app), page(app)
    for web, name in ((one, "alice"), (two, "alice"), (three, "bob")):
        web.post("/api/auth/verify", json={"account": name})
    copied = dict(one.cookies)
    assert one.post("/api/auth/logout").status_code == 200
    assert page(app).get("/api/me/probe", cookies=copied).status_code == 401
    one.post("/api/auth/verify", json={"account": "alice"})
    assert two.post("/api/auth/logout-all").json() == {"ok": True, "ended": 2}
    assert [web.get("/api/auth/session").json()["account"] for web in (one, two, three)] == [None, None, "bob"]
    assert one.get("/api/auth/session", headers={"X-Ceres-Request": ""}).status_code == 401


def test_switching_account_ends_the_old_login_of_this_browser(tmp_path, monkeypatch):
    app = server(tmp_path, monkeypatch)
    web = page(app)
    web.post("/api/auth/verify", json={"account": "alice"})
    old = dict(web.cookies)
    web.post("/api/auth/verify", json={"account": "bob"})
    assert web.get("/api/auth/session").json()["account"] == "bob"
    assert page(app).get("/api/me/probe", cookies=old).status_code == 401
    assert web.put("/api/me/probe", headers={"X-Ceres-Account": "alice"}).status_code == 401   # a page that still shows alice writes nothing for bob
    assert web.put("/api/me/probe", headers={"X-Ceres-Account": "bob"}).status_code == 200


def test_the_laptop_keeps_the_home_token_in_its_own_cookie(tmp_path, monkeypatch):
    app = server(tmp_path, monkeypatch)
    app.state.account_home = "https://home.example"
    app.middleware("http")(account_home.middleware)
    calls, token = [], "t" * 43

    def home(origin, method, path, body, headers):
        calls.append((method, path, headers))
        answer = {"account": "alice", "token": token} if path.endswith("verify") else {"account": "alice"}
        return 200, {"content-type": "application/json"}, json.dumps(answer).encode()
    monkeypatch.setattr(account_home, "_call", home)
    web = page(app)
    login = web.post("/api/auth/verify", json={"account": "alice"})
    assert login.json() == {"account": "alice"} and "x-ceres-request" not in calls[0][2] and "HttpOnly" in login.headers["set-cookie"]
    web.get("/api/me/routing")
    assert calls[1][2]["authorization"] == f"Bearer {token}" and "cookie" not in calls[1][2]
    web.post("/api/auth/verify", json={"account": "alice"})
    assert calls[-1][1] == "/api/auth/logout" and calls[-1][2] == {"authorization": f"Bearer {token}"}   # the replaced login ends at the home too
    count = len(calls)
    assert web.put("/api/me/staged", json={}, headers={"X-Ceres-Request": ""}).status_code == 403 and len(calls) == count
    web.post("/api/auth/logout")
    assert not web.cookies
    web.get("/api/me/routing")
    assert "authorization" not in calls[-1][2]


def test_a_broken_login_file_is_reported_and_left_alone(tmp_path, monkeypatch):
    (tmp_path / "auth").mkdir()
    file = tmp_path / "auth" / "sessions.sqlite3"
    file.write_bytes(b"not a database" * 100)
    before = file.read_bytes()
    web = page(server(tmp_path, monkeypatch))
    assert web.get("/api/auth/session").status_code == 503 and web.get("/api/me/probe").status_code == 503
    assert file.read_bytes() == before


def test_a_full_disk_does_not_log_anybody_out():
    sessions = auth.Sessions()
    token = sessions.create("alice", now=0.0)
    sessions._db.execute("PRAGMA query_only = ON")
    assert sessions.account_for(token, now=DAY) == "alice"


def test_an_old_tab_cannot_log_out_the_next_account(tmp_path, monkeypatch):
    web = page(server(tmp_path, monkeypatch))
    web.post("/api/auth/verify", json={"account": "bob"})
    assert web.post("/api/auth/logout", headers={"X-Ceres-Account": "alice"}).status_code == 401
    assert web.get("/api/auth/session").json()["account"] == "bob"
    assert web.post("/api/auth/logout", headers={"X-Ceres-Account": "bob"}).status_code == 200


def test_a_login_file_that_breaks_later_answers_503_and_lets_nobody_in(tmp_path, monkeypatch):
    app = server(tmp_path, monkeypatch)
    web = page(app)
    web.post("/api/auth/verify", json={"account": "alice"})
    app.state.auth_sessions._db.execute("DROP TABLE sessions")
    assert [web.get("/api/auth/session").status_code, web.get("/api/me/probe").status_code,
            web.post("/api/auth/verify", json={"account": "alice"}).status_code, web.post("/api/auth/logout").status_code] == [503] * 4
