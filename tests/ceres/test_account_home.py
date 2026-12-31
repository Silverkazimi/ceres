""" (maintainer ruling 20 Dec 2026): a Ceres with CERES_ACCOUNT_HOME set answers the login and account documents from that home (the production server), never from
its own player space, and the routing preview reads the stored setup from the home with the page's own login. The home is a fake in this process:
no network is used, and every account and token here is invented."""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from ceres import account_home, client_limits, player_space, routing_store
from ceres import routes_harvest_routing as harvest_routes
from ceres.app import create_app
from ceres.config import CeresConfig

HOME = "https://home.example.test"
ORIGIN = "http://127.0.0.1:27390"
ACCOUNT = "fixture-one"


@pytest.fixture(autouse=True)
def _limits_off(monkeypatch):
    monkeypatch.setenv(client_limits.ENV_SWITCH, "off")


@pytest.fixture
def fake_home(monkeypatch):
    """Record every forwarded call and answer it like the home would."""
    calls = []
    answers = {}

    def call(origin, method, path, body, headers):
        calls.append({"origin": origin, "method": method, "path": path, "body": body, "headers": dict(headers)})
        status, payload, extra = answers.get((method, path.split("?")[0]), (404, {"detail": "not found"}, {}))
        if isinstance(payload, Exception):
            raise payload
        return status, {"content-type": "application/json", **extra}, json.dumps(payload).encode()

    monkeypatch.setattr(account_home, "_call", call)
    return calls, answers


def client(tmp_path, monkeypatch, home=HOME):
    if home:
        monkeypatch.setenv(account_home.ENV, home)
    else:
        monkeypatch.delenv(account_home.ENV, raising=False)
    return TestClient(create_app(CeresConfig(root=tmp_path, player=ACCOUNT)), base_url=ORIGIN, headers={"Origin": ORIGIN})


def test_only_a_plain_https_origin_is_accepted_as_the_home():
    assert account_home.home("") is None
    assert account_home.home("https://ceres.example.com") == "https://ceres.example.com"
    assert account_home.home("https://ceres.example.com/") == "https://ceres.example.com"
    for bad in ("http://ceres.example.com", "https://user:pw@ceres.example", "https://ceres.example.com/api", "https://ceres.example.com?x=1",
                "ftp://ceres.example.com", "ceres.example.com"):
        with pytest.raises(ValueError):
            account_home.home(bad)


def test_routing_reads_and_saves_go_to_the_home_with_only_the_allowed_headers(tmp_path, monkeypatch, fake_home):
    calls, answers = fake_home
    stored = {"account": ACCOUNT, "kind": "routing", "revision": 6, "generation": "g", "payload": {"rules": []}}
    answers[("GET", "/api/me/routing")] = (200, stored, {"etag": '"g:6"'})
    answers[("PATCH", "/api/me/routing")] = (200, {**stored, "revision": 7}, {"etag": '"g:7"', "x-routing-merged": "0"})
    web = client(tmp_path, monkeypatch)
    got = web.get("/api/me/routing", headers={"Authorization": "Bearer " + "t" * 43, "Cookie": "other=1", "X-Forwarded-For": "1.2.3.4"})
    assert got.status_code == 200 and got.json()["revision"] == 6 and got.headers["etag"] == '"g:6"'
    saved = web.patch("/api/me/routing", headers={"Authorization": "Bearer " + "t" * 43, "If-Match": '"g:6"', "X-Ceres-Request": "1"},
                      json={"ops": [{"type": "floor", "value": "1", "op_id": "a"}]})
    assert saved.status_code == 200 and saved.json()["revision"] == 7 and saved.headers["x-routing-merged"] == "0"
    assert [(call["origin"], call["method"], call["path"]) for call in calls] == [(HOME, "GET", "/api/me/routing"), (HOME, "PATCH", "/api/me/routing")]
    for call in calls:
        assert set(call["headers"]) <= set(account_home.REQUEST_HEADERS)        # no cookie, origin, client address or host leaves
    assert calls[1]["headers"]["if-match"] == '"g:6"' and json.loads(calls[1]["body"])["ops"][0]["op_id"] == "a"
    assert not (tmp_path / "player-space").exists() or not any((tmp_path / "player-space").rglob("routing.json"))   # nothing stored here


def test_the_login_is_the_homes(tmp_path, monkeypatch, fake_home):
    calls, answers = fake_home
    answers[("POST", "/api/auth/challenge")] = (200, {"challenge_id": "c-1", "message": "Sign in to Ceres at home"}, {})
    answers[("GET", "/api/auth/session")] = (401, {"detail": "sign in required"}, {})
    web = client(tmp_path, monkeypatch)
    assert web.post("/api/auth/challenge", json={"account": ACCOUNT}).json()["challenge_id"] == "c-1"
    assert web.get("/api/auth/session").status_code == 401
    assert [call["path"] for call in calls] == ["/api/auth/challenge", "/api/auth/session"]


def test_a_write_from_another_site_is_refused_before_anything_leaves(tmp_path, monkeypatch, fake_home):
    calls, _ = fake_home
    web = client(tmp_path, monkeypatch)
    refused = web.patch("/api/me/routing", headers={"Origin": "https://evil.example"}, json={"ops": []})
    assert refused.status_code == 403 and calls == []


def test_an_unreachable_home_answers_502_and_never_a_local_copy(tmp_path, monkeypatch, fake_home):
    _, answers = fake_home
    answers[("GET", "/api/me/routing")] = (0, OSError("down"), {})
    player_space.write(tmp_path, ACCOUNT, "routing", {"rules": [{"id": "local"}]}, if_match=None, create_only=True)   # a copy this process has: must not be served
    got = client(tmp_path, monkeypatch).get("/api/me/routing", headers={"Authorization": "Bearer " + "t" * 43})
    assert got.status_code == 502 and "local" not in got.text


def test_without_a_home_nothing_is_forwarded(tmp_path, monkeypatch, fake_home):
    calls, _ = fake_home
    web = client(tmp_path, monkeypatch, home=None)
    assert web.get("/api/me/routing").status_code == 401   # this server's own login check
    assert calls == []


def test_other_paths_are_never_forwarded(tmp_path, monkeypatch, fake_home):
    calls, _ = fake_home
    client(tmp_path, monkeypatch).get("/api/health")
    assert calls == []


def _document(rules, revision=3):
    payload = routing_store._base_payload({"payload": {"rules": rules}}) if hasattr(routing_store, "_base_payload") else {"rules": rules}
    return {"account": ACCOUNT, "kind": "routing", "revision": revision, "generation": "g", "payload": {**payload, "rules": rules, "protected_wallet_dec": "5"}}


def test_the_preview_prices_the_homes_stored_setup_for_the_signed_in_player(monkeypatch):
    rule = {"id": "r-1", "kind": "sell", "source_region": "ZZ-TEST-1", "symbol": "GRAIN", "destination_symbol": "DEC", "quantity": "10", "slippage": "2.5"}
    seen = []

    def read_json(origin, path, token):
        seen.append((origin, path, token))
        if path == "/api/auth/session":
            return (200, {"account": ACCOUNT}, None) if token == "good" else (401, None, None)
        return 200, _document([rule]), '"g:3"'

    monkeypatch.setattr(account_home, "read_json", read_json)
    rules, floor, stored = harvest_routes._home_setup(HOME, "good", ACCOUNT, {"etag": '"g:3"', "rule_ids": ["r-1"]})
    assert [item["id"] for item in rules] == ["r-1"] and floor == "5" and stored["revision"] == 3
    assert seen == [(HOME, "/api/auth/session", "good"), (HOME, "/api/me/routing", "good")]
    with pytest.raises(HTTPException) as other_player:
        harvest_routes._home_setup(HOME, "good", "someone-else", {"etag": '"g:3"', "rule_ids": ["r-1"]})
    assert other_player.value.status_code == 403
    with pytest.raises(HTTPException) as no_login:
        harvest_routes._home_setup(HOME, "bad", ACCOUNT, {"etag": '"g:3"', "rule_ids": ["r-1"]})
    assert no_login.value.status_code == 403
    with pytest.raises(routing_store.StoreRefusal) as stale:
        harvest_routes._home_setup(HOME, "good", ACCOUNT, {"etag": '"g:2"', "rule_ids": ["r-1"]})
    assert stale.value.status == 412


def test_the_preview_prices_nothing_when_the_home_cannot_be_reached(monkeypatch):
    def down(*_args):
        raise OSError("down")
    monkeypatch.setattr(account_home, "read_json", down)
    with pytest.raises(HTTPException) as unreachable:
        harvest_routes._home_setup(HOME, "good", ACCOUNT, {"etag": '"g:3"', "rule_ids": ["r-1"]})
    assert unreachable.value.status_code == 502


def test_forwarded_answers_keep_the_security_headers_and_the_body_limit(tmp_path, monkeypatch, fake_home):
    calls, answers = fake_home
    answers[("GET", "/api/me/routing")] = (200, {"revision": 1}, {})
    web = client(tmp_path, monkeypatch)
    got = web.get("/api/me/routing", headers={"Authorization": "Bearer " + "t" * 43})
    assert got.headers.get("x-content-type-options") == "nosniff"
    too_big = web.patch("/api/me/routing", content=b"x" * (5 * 1024 * 1024), headers={"Content-Type": "application/json"})
    assert too_big.status_code == 413 and len(calls) == 1      # refused here; never sent to the home


@pytest.mark.parametrize("path", ["/api/me/..%2F..%2Fapi%2Fboard", "/api/me/%2e%2e/%2e%2e/api/board", "/api/auth/x%3Fy=1%23frag", "/api/me/a%5Cb"])
def test_encoded_paths_that_would_leave_the_account_routes_are_refused(tmp_path, monkeypatch, fake_home, path):
    calls, _ = fake_home
    got = client(tmp_path, monkeypatch).get(path, headers={"Authorization": "Bearer " + "t" * 43})
    assert got.status_code == 400 and calls == []


def test_the_real_transport_refuses_redirects_caps_answers_and_keeps_only_allowed_headers(monkeypatch):
    """The stdlib call itself, against a local plain-HTTP stand-in (the https rule is checked by home(); here only _call runs)."""
    import http.server
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/redirect":
                self.send_response(302); self.send_header("Location", "http://127.0.0.1:1/elsewhere"); self.end_headers(); return
            if self.path == "/big":
                self.send_response(200); self.end_headers(); self.wfile.write(b"x" * (account_home.MAX_ANSWER_BYTES + 10)); return
            self.send_response(200)
            self.send_header("Content-Type", "application/json"); self.send_header("ETag", '"g:1"'); self.send_header("Set-Cookie", "s=1")
            self.end_headers(); self.wfile.write(b'{"ok": true}')

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        status, kept, data = account_home._call(origin, "GET", "/ok", None, {})
        assert status == 200 and json.loads(data) == {"ok": True} and kept == {"content-type": "application/json", "etag": '"g:1"'}
        status, kept, _ = account_home._call(origin, "GET", "/redirect", None, {})
        assert status == 302 and "location" not in kept                       # reported, never followed
        with pytest.raises(OSError):
            account_home._call(origin, "GET", "/big", None, {})
    finally:
        server.shutdown()


def test_a_home_that_cuts_off_its_answer_is_a_502(tmp_path, monkeypatch):
    import http.client as hc

    def broken(*_args):
        raise hc.IncompleteRead(b"partial")
    monkeypatch.setattr(account_home, "_call", broken)
    got = client(tmp_path, monkeypatch).get("/api/me/routing", headers={"Authorization": "Bearer " + "t" * 43})
    assert got.status_code == 502
    monkeypatch.setattr(account_home, "read_json", broken)
    with pytest.raises(HTTPException) as cut:
        harvest_routes._home_setup(HOME, "good", ACCOUNT, {"etag": '"g:3"', "rule_ids": ["r-1"]})
    assert cut.value.status_code == 502


def test_a_keychain_page_that_ends_leaves_the_hiveauth_cookie_and_old_cookies_are_never_used(tmp_path, monkeypatch, fake_home):
    app = client(tmp_path, monkeypatch)
    port = app.app.state.ceres_config.port
    page = {"X-Ceres-Request": "1", "Origin": f"http://127.0.0.1:{port}"}
    calls, answers = fake_home
    answers[("POST", "/api/auth/logout")] = (200, {"ok": True}, {})
    answers[("GET", "/api/auth/session")] = (200, {"account": None}, {})
    app.cookies.set(f"ceres_login_{port}", "b" * 43)
    kept = app.post("/api/auth/logout", headers={**page, "Authorization": "Bearer " + "a" * 43})
    assert "set-cookie" not in kept.headers
    own = app.post("/api/auth/logout", headers=page)
    assert "Max-Age=0" in own.headers.get("set-cookie", "")
    app.cookies.clear()
    app.cookies.set(f"ceres_session_{port}", "c" * 43)   # 1.17.1 could keep a Keychain login here
    seen = app.get("/api/auth/session", headers=page)
    assert f"ceres_session_{port}=" in seen.headers["set-cookie"]
    assert not any("c" * 43 in str(call) for call in calls)
