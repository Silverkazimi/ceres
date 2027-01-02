"""The browser itself offers the second address when the usual one stops answering (a host that drops a visitor's traffic)."""
import json
import re
import socket
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient

from ceres.app import create_app
from ceres.config import CeresConfig
from ceres.route_fallback import register_route_fallback, second_address, with_route_fallback

STATIC = Path(__file__).resolve().parents[2] / "ceres" / "static"
SECOND = "https://[2001:db8::1]"


@pytest.mark.parametrize("value, kept", [
    (SECOND, True), (SECOND + "/", True), ("https://second.example:8443", True), ("http://127.0.0.1:9", True),
    ("", False), ("http://second.example", False), ("javascript:alert(1)", False), ("https://a.example/path", False),
    ("https://user@a.example", False), ('https://a.example"><script>', False), ("https://[broken", False), ("https://a.example:x", False),
])
def test_only_a_plain_address_is_accepted(monkeypatch, value, kept):
    monkeypatch.setenv("CERES_SECOND_ADDRESS", value)
    assert second_address() == (value.rstrip("/") if kept else None)


def test_every_page_registers_the_helper_only_when_a_second_address_is_set(monkeypatch, tmp_path):
    monkeypatch.delenv("CERES_SECOND_ADDRESS", raising=False)
    client = TestClient(create_app(CeresConfig(root=tmp_path)))
    for path in ("/", "/?player=someone", "/cards"):
        monkeypatch.delenv("CERES_SECOND_ADDRESS", raising=False)
        before = client.get(path)
        assert "data-second" not in before.text
        assert "unregister" in client.get("/route-fallback.js").text      # a helper left from earlier removes itself
        monkeypatch.setenv("CERES_SECOND_ADDRESS", SECOND)
        after = client.get(path, headers={"If-None-Match": before.headers["etag"]})
        assert after.status_code == 200 and after.text.count(f'data-second="{SECOND}"') == 1
        worker = client.get("/route-fallback.js")
        assert f"const SECOND = {json.dumps(SECOND)};" in worker.text and "no-cache" in worker.headers["cache-control"]
        assert worker.headers["content-type"].startswith("text/javascript")


def test_the_helper_leaves_everything_but_page_loads_alone(monkeypatch, tmp_path):
    """Logins, signatures and data must never pass through it."""
    monkeypatch.setenv("CERES_SECOND_ADDRESS", SECOND)
    worker = TestClient(create_app(CeresConfig(root=tmp_path))).get("/route-fallback.js").text
    script = """
      const on = {}; let answered = 0;
      globalThis.self = { addEventListener: (name, run) => { on[name] = run; }, location: { origin: 'https://ceres.example' } };
      globalThis.fetch = async () => 'page';
      (0, eval)(%s);
      const ask = (mode, method, url) => { answered = 0; on.fetch({ request: { mode, method, url }, respondWith: () => { answered = 1; } }); return answered; };
      const got = [ask('navigate', 'GET', 'https://ceres.example/?player=a'), ask('cors', 'GET', 'https://ceres.example/api/board'), ask('cors', 'POST', 'https://ceres.example/api/auth/verify'),
        ask('navigate', 'POST', 'https://ceres.example/'), ask('navigate', 'GET', 'https://other.example/')];
      if (got.join() !== '1,0,0,0,0') throw Error(got.join());
    """ % json.dumps(worker)
    subprocess.run(["node", "-e", script], check=True, timeout=20)
    assert not re.search(r"caches|indexedDB|cookie", worker)


@contextmanager
def _served(name, port=0, app=None):
    real, app = app, app or FastAPI()
    if real is None:
        app.mount("/static", StaticFiles(directory=STATIC))
        register_route_fallback(app)

        @app.get("/")
        def page(player: str = ""):
            return HTMLResponse(with_route_fallback(f"<html><body><h1>{name} {player}</h1></body></html>"))

        @app.get("/api/health")
        def health():
            return {"ok": True}

    sock = socket.create_server(("127.0.0.1", port))
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=1))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(10)
        sock.close()


@pytest.mark.browser
@pytest.mark.parametrize("silent", (False, True), ids=("refused", "silent"))
def test_a_blocked_address_leads_to_the_same_view_on_the_second_one(monkeypatch, tmp_path, silent):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as play, _served("Second") as second:
        monkeypatch.setenv("CERES_SECOND_ADDRESS", second)
        browser = play.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 390, "height": 800})
            with _served("Usual") as usual:
                page.goto(f"{usual}/?player=a%26b")
                page.evaluate("navigator.serviceWorker.ready.then(() => 1)")
                page.reload()
                assert page.locator("h1").inner_text() == "Usual a&b"      # a working address is not touched
            port = int(usual.rsplit(":", 1)[1])
            hole = socket.create_server(("127.0.0.1", port)) if silent else None   # accepts and never answers
            try:
                page.goto(f"{usual}/?player=a%26b", timeout=40_000)
                assert "Ceres is running" in page.locator("h1").inner_text()
                page.screenshot(path=tmp_path / "fallback.png")
                again = page.get_by_role("link", name="Try the usual address again")
                assert again.evaluate("a => a.href") == f"{usual}/?player=a%26b"
                if not silent:      # a crafted path must never turn into a link to another site
                    page.goto(f"{usual}//evil.example/x")
                    assert again.evaluate("a => a.href") == f"{usual}//evil.example/x"
                    assert page.get_by_role("link", name="Open Ceres on the second address").evaluate("a => a.href") == f"{second}//evil.example/x"
                    page.goto(f"{usual}/?player=a%26b")
                page.get_by_role("link", name="Open Ceres on the second address").click()
                page.wait_for_url(f"{second}/?player=a%26b")
                assert page.locator("h1").inner_text() == "Second a&b"
                assert page.evaluate("navigator.serviceWorker.getRegistrations().then(all => all.length)") == 0
            finally:
                if hole:
                    hole.close()
            with _served("Usual", port):
                page.goto(f"{usual}/?player=a")
                assert page.locator("h1").inner_text() == "Usual a"        # back by itself once the address answers
        finally:
            browser.close()


@pytest.mark.browser
def test_without_any_connection_it_says_so(monkeypatch):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as play:
        browser = play.chromium.launch()
        try:
            page = browser.new_page()
            with _served("Second") as second:
                pass
            monkeypatch.setenv("CERES_SECOND_ADDRESS", second)
            with _served("Usual") as usual:
                page.goto(usual)
                page.evaluate("navigator.serviceWorker.ready.then(() => 1)")
            page.goto(usual, timeout=40_000)
            assert page.locator("h1").inner_text() == "Ceres can't be reached"
            assert page.get_by_role("link").count() == 1
        finally:
            browser.close()


@pytest.mark.browser
def test_the_real_pages_keep_working_and_the_helper_can_be_removed(monkeypatch, tmp_path):
    from playwright.sync_api import sync_playwright

    monkeypatch.setenv("CERES_CSP", "enforce")
    count = "navigator.serviceWorker.getRegistrations().then(all => all.length)"
    with sync_playwright() as play, _served("Second") as second:
        monkeypatch.setenv("CERES_SECOND_ADDRESS", second)
        browser = play.chromium.launch()
        try:
            page = browser.new_page()
            with _served("Real", app=create_app(CeresConfig(root=tmp_path, card_art_cache_enabled=False))) as usual:
                page.goto(usual)
                page.evaluate("navigator.serviceWorker.ready.then(() => 1)")
                page.reload()
                assert page.evaluate("!!navigator.serviceWorker.controller")
                page.locator("#start-page").wait_for()
                page.goto(f"{usual}/cards")
                page.go_back()
                page.locator("#start-page").wait_for()
                monkeypatch.delenv("CERES_SECOND_ADDRESS")
                left = []
                for _ in range(3):      # the browser looks for a new helper shortly after a page has settled, so stay on it as a visitor does
                    page.goto(usual)
                    for _ in range(12):
                        page.wait_for_timeout(500)
                        left.append(page.evaluate(count))
                        if not left[-1]:
                            break
                    if not left[-1]:
                        break
                assert left[-1] == 0, left
        finally:
            browser.close()
