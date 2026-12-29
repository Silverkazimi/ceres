"""The single login on the server: stored sessions, the HttpOnly cookie, and what a cookie may not do (maintainer, 28 Dec 2026;  section 6)."""
from __future__ import annotations

import json
import re
import sqlite3
import stat
import time
from types import SimpleNamespace

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from ceres import account_home, auth, login_history, retention, routes_auth

DAY = 24 * 3600
PAGE = {"X-Ceres-Request": "1"}


def test_a_login_survives_a_restart_and_the_file_holds_no_token(tmp_path):
    path = tmp_path / "auth" / "sessions.sqlite3"
    token = auth.Sessions(path).create("alice", now=0.0, wallet="hiveauth")
    again = auth.Sessions(path)
    assert again.get(token, now=60.0) == auth.Session("alice", 0.0, 0.0, "hiveauth")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert token.encode() not in path.read_bytes()


@pytest.mark.parametrize("wallet,every", [("keychain", 600), ("hiveauth", 3600)])
def test_a_login_lasts_one_day_at_most_and_no_visit_extends_it(wallet, every):
    sessions = auth.Sessions()
    token = sessions.create("alice", now=0.0, wallet=wallet)
    for moment in range(0, DAY, every):
        assert sessions.account_for(token, now=float(moment)) == "alice"
    assert sessions.account_for(token, now=DAY + 1) is None


def test_a_keychain_login_whose_page_is_gone_ends_on_the_server_by_itself():
    sessions = auth.Sessions()
    page_login, phone = sessions.create("alice", now=0.0, wallet="keychain"), sessions.create("alice", now=0.0, wallet="hiveauth")
    assert sessions.account_for(page_login, now=auth.PAGE_IDLE_SECONDS + 1.0) is None and sessions.account_for(phone, now=auth.PAGE_IDLE_SECONDS + 1.0) == "alice"


def test_a_login_from_the_thirty_day_version_ends_one_day_after_it_was_made(tmp_path):
    path = tmp_path / "auth" / "sessions.sqlite3"
    token = auth.Sessions(path).create("alice", now=0.0)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE sessions SET last_used = ?", (5.0 * DAY,))   # used daily under the old rule
    assert auth.Sessions(path).account_for(token, now=5.0 * DAY + 60) is None


@pytest.mark.parametrize("allowed,lasts", [(3600, 3600), (DAY, DAY), (30 * DAY, DAY), (1, 60), (-5, 60), (None, DAY), ("3600", DAY), (True, DAY), (float("inf"), DAY), (float("nan"), DAY)])
def test_the_wallet_choice_only_shortens_a_login(allowed, lasts):
    assert auth.login_seconds(allowed) == lasts
    sessions = auth.Sessions()
    token = sessions.create("alice", now=1000.0, lasts=lasts, wallet="hiveauth")
    assert sessions.get(token, now=1000.0).expires == 1000.0 + lasts
    assert sessions.account_for(token, now=1000.0 + lasts + 1) is None


def test_one_hour_in_the_wallet_is_one_hour_in_the_cookie_and_on_the_page(tmp_path, monkeypatch):
    web = page(server(tmp_path, monkeypatch))
    answer = web.post("/api/auth/verify", json={"account": "alice", "wallet": "hiveauth", "allowed_seconds": 3600})
    assert answer.json()["max_seconds"] == 3600 and "Max-Age=3600" in answer.headers["set-cookie"]
    assert abs(web.get("/api/auth/session").json()["expires_at"] - time.time() - 3600) < 30
    assert "Max-Age=86400" in web.post("/api/auth/verify", json={"account": "alice", "wallet": "hiveauth", "allowed_seconds": 9e9}).headers["set-cookie"]


def test_a_keychain_login_is_never_stored_by_the_browser(tmp_path, monkeypatch):
    """Incident, 29 Dec 2026: "Keychain can never stay longer online, not even for a minute"."""
    app = server(tmp_path, monkeypatch)
    web = page(app)
    web.post("/api/auth/verify", json={"account": "alice", "wallet": "hiveauth"})
    old = dict(web.cookies)
    answer = web.post("/api/auth/verify", json={"account": "alice", "wallet": "keychain"})
    assert "Max-Age=0" in answer.headers["set-cookie"] and not web.cookies        # no cookie, and the HiveAuth one before it is gone
    assert page(app).get("/api/me/probe", cookies=old).status_code == 401
    token = {"Authorization": f"Bearer {answer.json()['token']}"}
    assert web.put("/api/me/probe", headers=token).json() == {"account": "alice"}   # the page that asked Keychain
    assert web.get("/api/auth/session").json() == {"account": None}                # a reload or another tab: nobody
    assert web.post("/api/auth/logout", headers=token).status_code == 200
    assert web.get("/api/me/probe", headers=token).status_code == 401


@pytest.mark.parametrize("wallet", ["keychain", "", "somethingelse"])
def test_only_hiveauth_is_remembered(tmp_path, monkeypatch, wallet):
    web = page(server(tmp_path, monkeypatch))
    web.post("/api/auth/verify", json={"account": "alice", "wallet": wallet})
    assert not web.cookies and web.get("/api/me/probe").status_code == 401


def test_a_keychain_token_in_a_cookie_opens_nothing(tmp_path, monkeypatch):
    """An older copy of Ceres put Keychain logins in a cookie. Whichever server is updated first, such a login must not come back."""
    app = server(tmp_path, monkeypatch)
    web = page(app)
    for name in ("ceres_login_27399", "ceres_session_27399"):
        token = web.post("/api/auth/verify", json={"account": "alice", "wallet": "keychain"}).json()["token"]
        other = page(app)
        other.cookies.set(name, token)
        assert other.get("/api/me/probe").status_code == 401, name
        assert other.get("/api/auth/session").json() == {"account": None}, name
    phone = page(app)
    phone.post("/api/auth/verify", json={"account": "alice", "wallet": "hiveauth"})
    late = page(app)
    late.cookies.set("ceres_session_27399", phone.cookies["ceres_login_27399"])   # any login of the old versions
    seen = late.get("/api/auth/session")
    assert seen.json() == {"account": None} and "ceres_session_27399=" in seen.headers["set-cookie"] and "Max-Age=0" in seen.headers["set-cookie"]


@pytest.mark.parametrize("path", ["logout", "logout-all"])
def test_a_keychain_page_that_ends_leaves_the_hiveauth_login_of_another_tab(tmp_path, monkeypatch, path):
    web = page(server(tmp_path, monkeypatch))
    token = web.post("/api/auth/verify", json={"account": "alice", "wallet": "keychain"}).json()["token"]
    web.post("/api/auth/verify", json={"account": "bob", "wallet": "hiveauth"})          # another tab of the same browser
    answer = web.post(f"/api/auth/{path}", headers={"Authorization": f"Bearer {token}", "X-Ceres-Account": "alice"})
    assert answer.status_code == 200 and "set-cookie" not in answer.headers
    assert web.get("/api/auth/session").json()["account"] == "bob"
    assert web.get("/api/me/probe", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    web.post("/api/auth/logout")
    assert not web.cookies


def test_the_update_ends_the_keychain_logins_stored_before(tmp_path):
    path = tmp_path / "auth" / "sessions.sqlite3"
    before = auth.Sessions(path)
    keychain, phone = before.create("alice", wallet="keychain"), before.create("alice", wallet="hiveauth")
    after = auth.Sessions(path)
    assert after.account_for(keychain) is None and after.account_for(phone) == "alice"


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
    answer = web.post("/api/auth/verify", json={"account": "alice", "wallet": "hiveauth"})
    cookie = answer.headers["set-cookie"]
    assert answer.status_code == 200 and "token" not in answer.json()
    assert cookie.startswith("ceres_login_27399=") and "HttpOnly" in cookie and "samesite=strict" in cookie.lower() and "secure" not in cookie.lower()
    seen = web.get("/api/auth/session").json()
    assert seen["account"] == "alice" and seen["wallet"] == "hiveauth" and seen["latest_end"] == seen["expires_at"]
    assert web.put("/api/me/probe").json() == {"account": "alice"}
    assert page(server(tmp_path, monkeypatch)).get("/api/me/probe", headers={"Cookie": cookie.split(";")[0]}).json() == {"account": "alice"}   # a restart


def test_https_pins_the_cookie_to_the_host(tmp_path, monkeypatch):
    web = page(server(tmp_path, monkeypatch, "https://ceres.example"), "https://ceres.example")
    cookie = web.post("/api/auth/verify", json={"account": "alice", "wallet": "hiveauth"}).headers["set-cookie"]
    assert cookie.startswith("__Host-ceres_login=") and "Secure" in cookie and "Path=/" in cookie and "domain" not in cookie.lower()
    assert web.get("/api/me/probe").status_code == 200


@pytest.mark.parametrize("change", [{"X-Ceres-Request": ""}, {"Origin": ""}, {"Origin": "https://evil.example"}])
@pytest.mark.parametrize("method,path", [("PUT", "/api/me/probe"), ("POST", "/api/auth/logout"), ("POST", "/api/auth/logout-all")])
def test_a_cookie_alone_changes_nothing(tmp_path, monkeypatch, change, method, path):
    web = page(server(tmp_path, monkeypatch))
    web.post("/api/auth/verify", json={"account": "alice", "wallet": "hiveauth"})
    assert web.request(method, path, headers=change).status_code == 403
    assert web.get("/api/auth/session").status_code == 200


def test_logout_ends_this_browser_and_logout_all_ends_every_device(tmp_path, monkeypatch):
    app = server(tmp_path, monkeypatch)
    one, two, three = page(app), page(app), page(app)
    for web, name in ((one, "alice"), (two, "alice"), (three, "bob")):
        web.post("/api/auth/verify", json={"account": name, "wallet": "hiveauth"})
    copied = dict(one.cookies)
    assert one.post("/api/auth/logout").status_code == 200
    assert page(app).get("/api/me/probe", cookies=copied).status_code == 401
    one.post("/api/auth/verify", json={"account": "alice", "wallet": "hiveauth"})
    assert two.post("/api/auth/logout-all").json() == {"ok": True, "ended": 2}
    assert [web.get("/api/auth/session").json()["account"] for web in (one, two, three)] == [None, None, "bob"]
    assert one.get("/api/auth/session", headers={"X-Ceres-Request": ""}).status_code == 401


def test_switching_account_ends_the_old_login_of_this_browser(tmp_path, monkeypatch):
    app = server(tmp_path, monkeypatch)
    web = page(app)
    web.post("/api/auth/verify", json={"account": "alice", "wallet": "hiveauth"})
    old = dict(web.cookies)
    web.post("/api/auth/verify", json={"account": "bob", "wallet": "hiveauth"})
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
    login = web.post("/api/auth/verify", json={"account": "alice", "wallet": "hiveauth"})
    assert login.json() == {"account": "alice"} and "x-ceres-request" not in calls[0][2] and "HttpOnly" in login.headers["set-cookie"]
    web.get("/api/me/routing")
    assert calls[1][2]["authorization"] == f"Bearer {token}" and "cookie" not in calls[1][2]
    web.post("/api/auth/verify", json={"account": "alice", "wallet": "hiveauth"})
    assert calls[-1][1] == "/api/auth/logout" and calls[-1][2] == {"authorization": f"Bearer {token}", "x-ceres-replaced": "1"}   # the replaced login ends at the home too
    count = len(calls)
    assert web.put("/api/me/staged", json={}, headers={"X-Ceres-Request": ""}).status_code == 403 and len(calls) == count
    web.post("/api/auth/logout")
    assert not web.cookies
    web.get("/api/me/routing")
    assert "authorization" not in calls[-1][2]


def test_the_laptop_keeps_no_keychain_login_either(tmp_path, monkeypatch):
    app = server(tmp_path, monkeypatch)
    app.state.account_home = "https://home.example"
    app.middleware("http")(account_home.middleware)
    calls, token = [], "t" * 43

    def home(origin, method, path, body, headers):
        calls.append((path, headers))
        return 200, {"content-type": "application/json"}, json.dumps({"account": "alice", "token": token}).encode()
    monkeypatch.setattr(account_home, "_call", home)
    web = page(app)
    assert web.post("/api/auth/verify", json={"account": "alice", "wallet": "keychain"}).json()["token"] == token and not web.cookies
    web.get("/api/me/routing", headers={"Authorization": f"Bearer {token}"})
    assert calls[-1][1]["authorization"] == f"Bearer {token}"
    web.get("/api/me/routing")
    assert "authorization" not in calls[-1][1]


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
    token = sessions.create("alice", now=0.0, wallet="hiveauth")
    sessions._db.execute("PRAGMA query_only = ON")
    assert sessions.account_for(token, now=DAY) == "alice"


def test_an_old_tab_cannot_log_out_the_next_account(tmp_path, monkeypatch):
    web = page(server(tmp_path, monkeypatch))
    web.post("/api/auth/verify", json={"account": "bob", "wallet": "hiveauth"})
    assert web.post("/api/auth/logout", headers={"X-Ceres-Account": "alice"}).status_code == 401
    assert web.get("/api/auth/session").json()["account"] == "bob"
    assert web.post("/api/auth/logout", headers={"X-Ceres-Account": "bob"}).status_code == 200


def test_a_login_file_that_breaks_later_answers_503_and_lets_nobody_in(tmp_path, monkeypatch):
    app = server(tmp_path, monkeypatch)
    web = page(app)
    web.post("/api/auth/verify", json={"account": "alice", "wallet": "hiveauth"})
    app.state.auth_sessions._db.execute("DROP TABLE sessions")
    assert [web.get("/api/auth/session").status_code, web.get("/api/me/probe").status_code,
            web.post("/api/auth/verify", json={"account": "alice", "wallet": "hiveauth"}).status_code, web.post("/api/auth/logout").status_code] == [503] * 4


def _history(tmp_path, **options):
    return login_history.report(tmp_path / "auth" / "sessions.sqlite3", **options)


def test_the_login_history_says_who_logged_in_and_out(tmp_path, monkeypatch):
    web = page(server(tmp_path, monkeypatch))
    web.post("/api/auth/verify", json={"account": "alice", "wallet": "hiveauth"})
    bob = web.post("/api/auth/verify", json={"account": "bob", "wallet": "keychain"}).json()["token"]   # the same browser switches
    assert "bob keychain" in _history(tmp_path) and "ends when its page is closed" in _history(tmp_path)
    for _twice in range(2):   # the second time nobody is logged in: nothing to remember
        web.post("/api/auth/logout", headers={"Authorization": f"Bearer {bob}"})
    web.post("/api/auth/verify", json={"account": "alice", "wallet": "made-up"}, headers={"X-Ceres-Request": "0"})
    rows = sqlite3.connect(tmp_path / "auth" / "sessions.sqlite3").execute("SELECT event, account, wallet FROM login_history ORDER BY rowid").fetchall()
    assert rows == [("start", "", ""), ("login", "alice", "hiveauth"), ("login", "bob", "keychain"), ("replaced", "alice", "hiveauth"),
                    ("logout", "bob", ""), ("login", "alice", "")]
    text = _history(tmp_path)
    assert "alice logged in with hiveauth" in text and "bob logged out" in text
    logins, still_open = text.split("Open logins")
    assert "alice unknown wallet" in still_open and "bob" not in still_open
    assert "alice" not in _history(tmp_path, account="bob") and "bob logged in" in _history(tmp_path, account="bob")


def test_the_reader_shows_no_closed_keychain_page_and_no_ended_login_as_open(tmp_path):
    sessions = auth.Sessions(tmp_path / "auth" / "sessions.sqlite3")
    now = time.time()
    sessions.create("page-only", now=now, wallet="keychain")
    sessions.create("one-day", now=now, wallet="hiveauth")
    sessions.create("one-hour", now=now, wallet="hiveauth", lasts=3600)
    still_open = lambda later: re.findall(r"^  (\S+) (?:keychain|hiveauth)", _history(tmp_path, now=now + later).split("Open logins")[1], re.M)
    assert sorted(still_open(60)) == ["one-day", "one-hour", "page-only"]
    assert sorted(still_open(auth.PAGE_IDLE_SECONDS + 1)) == ["one-day", "one-hour"]
    assert still_open(3601) == ["one-day"] and still_open(DAY + 1) == []


def test_the_history_ends_after_ninety_days_and_never_stops_a_login(tmp_path, caplog):
    sessions = auth.Sessions(tmp_path / "auth" / "sessions.sqlite3")
    now = time.time()
    sessions.note("login", "old", now=now - 91 * DAY)
    sessions.note("login", "alice", now=now)
    assert " old " not in _history(tmp_path) and "alice" in _history(tmp_path)
    sessions._db.execute("DROP TABLE login_history")
    assert _history(tmp_path).startswith("Logins and logouts\n  none")   # as in a file from before 1.17.3
    sessions.note("login", "carol")   # it starts again by itself
    assert "carol logged in" in _history(tmp_path) and not caplog.text


def test_the_history_names_stay_out_of_the_server_log(tmp_path, monkeypatch, caplog):
    caplog.set_level("DEBUG")
    web = page(server(tmp_path, monkeypatch))
    web.post("/api/auth/verify", json={"account": "player0002", "wallet": "keychain"})
    web.post("/api/auth/logout")
    assert "player0002" not in "\n".join(record.getMessage() for record in caplog.records if record.name.startswith("ceres"))


def test_the_reader_opens_the_file_without_changing_it(tmp_path, capsys):
    path = tmp_path / "auth" / "sessions.sqlite3"
    auth.Sessions(path).note("login", "alice", "keychain")
    before = path.read_bytes()
    assert login_history.main(["--file", str(path), "--since", "1h", "--account", "Alice"]) == 0
    assert "alice logged in with keychain" in capsys.readouterr().out and path.read_bytes() == before
    assert login_history.main(["--file", str(tmp_path / "missing")]) == 1


def test_a_login_works_when_its_history_cannot_be_created(tmp_path, monkeypatch, caplog):
    """An old login file on a full disk: the login file itself opens as before."""
    path = tmp_path / "auth" / "sessions.sqlite3"
    token = auth.Sessions(path).create("alice", wallet="hiveauth")
    with sqlite3.connect(path) as db:
        db.execute("DROP TABLE login_history")
    real = sqlite3.connect

    class Full(sqlite3.Connection):
        def execute(self, sql, *args):
            if "login_history" in sql and "sqlite_master" not in sql:
                raise sqlite3.OperationalError("database or disk is full")
            return super().execute(sql, *args)
    monkeypatch.setattr(auth.sqlite3, "connect", lambda *a, **k: real(*a, **{**k, "factory": Full}))
    sessions = auth.Sessions(path)
    assert sessions.account_for(token) == "alice" and sessions.create("bob")
    sessions.forget("alice")   # no history to forget: the logins still go
    assert sessions.account_for(token) is None and "the login history was not written" in caplog.text and "bob" not in caplog.text


def test_deleting_everything_removes_logins_and_history_or_neither(tmp_path):
    sessions = auth.Sessions(tmp_path / "auth" / "sessions.sqlite3")
    token = sessions.create("alice", wallet="hiveauth")
    sessions.note("login", "alice", "hiveauth")
    sessions._db.execute("CREATE TRIGGER broken BEFORE DELETE ON login_history BEGIN SELECT RAISE(ABORT, 'no'); END")
    with pytest.raises(sqlite3.Error):
        sessions.forget("alice")
    assert sessions.account_for(token) == "alice"
    sessions._db.execute("DROP TRIGGER broken")
    sessions.forget("alice")
    assert sessions.account_for(token) is None and "alice" not in _history(tmp_path)


def test_the_daily_sweep_ends_the_history_after_ninety_days(tmp_path):
    assert retention.purge_login_history(tmp_path) == 0   # no login file
    sessions = auth.Sessions(tmp_path / "auth" / "sessions.sqlite3")
    now = time.time()
    sessions.note("login", "alice", now=now)
    assert "alice" not in _history(tmp_path, now=now + 91 * DAY), "the reader keeps to it too"
    assert retention.purge_login_history(tmp_path, now=now + 89 * DAY) == 0
    assert retention.purge_login_history(tmp_path, now=now + 91 * DAY) == 2   # the start and the login
