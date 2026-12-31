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
    assert again.get(token, now=60.0) == auth.Session("alice", 0.0, 0.0, "hiveauth", DAY)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert token.encode() not in path.read_bytes()


@pytest.mark.parametrize("wallet,allowed,days", [("keychain", None, 2), ("hiveauth", 7 * DAY, 7), ("hiveauth", None, 1)])
def test_nothing_but_its_own_time_ends_a_login(tmp_path, wallet, allowed, days):
    """Owner, 30 Dec 2026: "no login can end, unless the wallet forces an end". Unused, over restarts, and no visit extends it."""
    path = tmp_path / "auth" / "sessions.sqlite3"
    token = auth.Sessions(path).create("alice", now=0.0, wallet=wallet, lasts=auth.login_seconds(allowed, wallet))
    auth.Sessions(path).create("bob", now=days * DAY - 5.0)   # clears what is over: not this one
    assert auth.Sessions(path).account_for(token, now=days * DAY - 1.0) == "alice"
    assert auth.Sessions(path).account_for(token, now=days * DAY + 1.0) is None


def test_going_back_to_an_older_version_and_forward_again(tmp_path):
    """An older version writes five values and knows one day only; its logins, and those stored before this version, are never made longer."""
    path = tmp_path / "auth" / "sessions.sqlite3"
    token = auth.Sessions(path).create("alice", now=0.0, wallet="keychain", lasts=2 * DAY)
    with sqlite3.connect(path) as db:
        columns = [row[1] for row in db.execute("PRAGMA table_info(sessions)")]
        db.execute("INSERT INTO sessions VALUES (?, 'bob', 0.0, 0.0, 'hiveauth')", (auth.Sessions._hash("old-token" * 4),))
        db.execute("DELETE FROM sessions WHERE account = 'alice'")   # 1.17.4 drops Keychain logins when it starts
    sessions = auth.Sessions(path)
    assert len(columns) == 5 and sessions.account_for(token, now=60.0) is None
    assert sessions.account_for("old-token" * 4, now=DAY - 60.0) == "bob" and sessions.account_for("old-token" * 4, now=DAY + 60.0) is None
    sessions.create("carol", now=60.0)
    assert sessions._db.execute("SELECT COUNT(*) FROM session_ends").fetchone() == (1,), "an end without its login is cleared"


def test_a_login_from_the_thirty_day_version_ends_one_day_after_it_was_made(tmp_path):
    path = tmp_path / "auth" / "sessions.sqlite3"
    token = auth.Sessions(path).create("alice", now=0.0)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE sessions SET last_used = ?", (5.0 * DAY,))   # used daily under the old rule
    assert auth.Sessions(path).account_for(token, now=5.0 * DAY + 60) is None


@pytest.mark.parametrize("allowed,lasts", [(3600, 3600), (DAY, DAY), (30 * DAY, 30 * DAY), (90 * DAY, 30 * DAY), (1, 60), (-5, 60), (None, DAY), ("3600", DAY), (True, DAY), (float("inf"), 30 * DAY), (float("nan"), DAY)])
def test_a_hiveauth_login_lasts_as_long_as_the_player_allowed(allowed, lasts):
    assert auth.login_seconds(allowed, "hiveauth") == lasts and auth.login_seconds(allowed, "keychain") == 2 * DAY
    sessions = auth.Sessions()
    token = sessions.create("alice", now=1000.0, lasts=lasts, wallet="hiveauth")
    assert sessions.get(token, now=1000.0).expires == 1000.0 + lasts
    assert sessions.account_for(token, now=1000.0 + lasts + 1) is None


def test_one_hour_in_the_wallet_is_one_hour_in_the_cookie_and_on_the_page(tmp_path, monkeypatch):
    web = page(server(tmp_path, monkeypatch))
    answer = web.post("/api/auth/verify", json={"account": "alice", "wallet": "hiveauth", "allowed_seconds": 3600})
    assert answer.json()["max_seconds"] == 3600 and "Max-Age=3600" in answer.headers["set-cookie"]
    assert abs(web.get("/api/auth/session").json()["expires_at"] - time.time() - 3600) < 30
    assert "Max-Age=2592000" in web.post("/api/auth/verify", json={"account": "alice", "wallet": "hiveauth", "allowed_seconds": 9e9}).headers["set-cookie"]


def test_a_keychain_login_is_kept_like_any_other(tmp_path, monkeypatch):
    """Owner, 30 Dec 2026: it survives a reload, another page, a closed browser and a restart of the server, for 2 days."""
    web = page(server(tmp_path, monkeypatch))
    answer = web.post("/api/auth/verify", json={"account": "alice", "wallet": "keychain"})
    assert "token" not in answer.json() and answer.json()["max_seconds"] == 2 * DAY
    assert "Max-Age=172800" in answer.headers["set-cookie"] and "HttpOnly" in answer.headers["set-cookie"]
    later = page(server(tmp_path, monkeypatch))
    seen = later.get("/api/auth/session", cookies=dict(web.cookies)).json()
    assert seen["wallet"] == "keychain" and abs(seen["expires_at"] - time.time() - 2 * DAY) < 30


def test_a_cookie_of_the_thirty_day_versions_is_only_deleted(tmp_path, monkeypatch):
    app = server(tmp_path, monkeypatch)
    phone, late = page(app), page(app)
    phone.post("/api/auth/verify", json={"account": "alice", "wallet": "hiveauth"})
    late.cookies.set("ceres_session_27399", phone.cookies["ceres_login_27399"])
    seen = late.get("/api/auth/session")
    assert seen.json() == {"account": None} and "ceres_session_27399=" in seen.headers["set-cookie"] and "Max-Age=0" in seen.headers["set-cookie"]


def test_an_open_page_of_1_17_4_ends_only_its_own_login(tmp_path, monkeypatch):
    """That version kept a Keychain login in the page and sent it as a header."""
    app = server(tmp_path, monkeypatch)
    web = page(app)
    web.post("/api/auth/verify", json={"account": "bob", "wallet": "hiveauth"})
    token = {"Authorization": f"Bearer {app.state.auth_sessions.create('alice', wallet='keychain')}"}
    assert web.get("/api/me/probe", headers=token).json() == {"account": "alice"}
    answer = web.post("/api/auth/logout", headers=token)
    assert answer.status_code == 200 and "set-cookie" not in answer.headers and web.get("/api/auth/session").json()["account"] == "bob"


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
    assert web.patch("/api/me/changes", json={}, headers={"X-Ceres-Request": ""}).status_code == 403 and len(calls) == count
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
    web.post("/api/auth/verify", json={"account": "bob", "wallet": "keychain"})   # the same browser switches
    assert "bob keychain" in _history(tmp_path)
    for _twice in range(2):   # the second time nobody is logged in: nothing to remember
        web.post("/api/auth/logout")
    web.post("/api/auth/verify", json={"account": "alice", "wallet": "made-up"}, headers={"X-Ceres-Request": "0"})
    rows = sqlite3.connect(tmp_path / "auth" / "sessions.sqlite3").execute("SELECT event, account, wallet FROM login_history ORDER BY rowid").fetchall()
    assert rows == [("start", "", ""), ("login", "alice", "hiveauth"), ("login", "bob", "keychain"), ("replaced", "alice", "hiveauth"),
                    ("logout", "bob", ""), ("login", "alice", "")]
    text = _history(tmp_path)
    assert "alice logged in with hiveauth" in text and "bob logged out" in text
    logins, still_open = text.split("Open logins")
    assert "alice unknown wallet" in still_open and "bob" not in still_open
    assert "alice" not in _history(tmp_path, account="bob") and "bob logged in" in _history(tmp_path, account="bob")


def test_the_reader_shows_no_ended_login_as_open(tmp_path):
    sessions = auth.Sessions(tmp_path / "auth" / "sessions.sqlite3")
    now = time.time()
    sessions.create("two-days", now=now, wallet="keychain", lasts=2 * DAY)
    sessions.create("one-day", now=now, wallet="hiveauth")
    sessions.create("one-hour", now=now, wallet="hiveauth", lasts=3600)
    still_open = lambda later: re.findall(r"^  (\S+) (?:keychain|hiveauth)", _history(tmp_path, now=now + later).split("Open logins")[1], re.M)
    assert sorted(still_open(60)) == ["one-day", "one-hour", "two-days"]
    assert sorted(still_open(3601)) == ["one-day", "two-days"] and still_open(DAY + 1) == ["two-days"] and still_open(2 * DAY + 1) == []
    sessions._db.execute("DROP TABLE session_ends")   # a file from before 1.17.5
    assert sorted(still_open(60)) == ["one-day", "one-hour", "two-days"] and still_open(DAY + 1) == []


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
