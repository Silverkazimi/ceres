"""The Keychain login follows the player from the board to Cards and back, and nowhere else. The real Ceres server and the real pages in a real browser;
only the wallet's proof is made up, every other API answer is refused, and no other host can be reached."""
from __future__ import annotations

import os
import socket
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi import Request
from playwright.sync_api import expect, sync_playwright

pytestmark = pytest.mark.browser
PLAYER = "alice"
STATE = "const src = performance.getEntriesByType('resource').map(r => r.name).find(n => n.includes('/login-state.js')); const s = await import(src);"
LOGIN = "async (player) => {" + STATE + """
  const r = await fetch('/api/auth/verify', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Ceres-Request': '1' }, body: JSON.stringify({ account: player, wallet: 'keychain' }) });
  const a = await r.json(); s.setLogin({ account: a.account, wallet: 'keychain', expires: Date.now() + 864e5, latest: Date.now() + 864e5 }, { token: a.token }); return a.token; }"""
WHO = "async () => {" + STATE + " await s.loginChecked; return [s.loginAccount(), s.pageOnlyLogin()]; }"
# every state the badge and the bar were drawn in, from the first paint on
WATCH = """(() => { window.__seen = []; const look = () => { const b = document.getElementById('login-bar'), k = document.getElementById('account-menu-btn');
  const s = [b && b.getClientRects().length > 0 ? 'bar' : '', k && k.innerText.trim() === 'Log in' ? 'out' : ''].join(''); if (s) window.__seen.push(s); requestAnimationFrame(look); };
  requestAnimationFrame(look); })()"""


@pytest.fixture(scope="module")
def ceres(tmp_path_factory):
    import uvicorn
    from starlette.responses import JSONResponse

    from ceres import auth, routes_auth
    from ceres.app import create_app
    from ceres.config import CeresConfig
    patch = pytest.MonkeyPatch()
    patch.setenv("CERES_DEV_WATCH", "0")
    patch.delenv("CERES_ACCOUNT_HOME", raising=False)
    patch.delenv("CERES_PUBLIC_ORIGIN", raising=False)
    patch.setenv("CERES_CLIENT_LIMITS", "off")

    async def proof(request, body, purpose):
        return SimpleNamespace(account=body["account"])
    patch.setattr(routes_auth, "prove", proof)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = create_app(CeresConfig(root=tmp_path_factory.mktemp("ceres"), host="127.0.0.1", port=port))
    test = SimpleNamespace(app=app, base=f"http://127.0.0.1:{port}", delay={}, refuse=set(), auth=auth, patch=patch, edits=[], answers=[])

    @app.middleware("http")
    async def offline(request, call_next):
        import asyncio
        path = request.url.path
        if path in test.delay:
            await asyncio.sleep(test.delay[path])
        if path in test.refuse or (path.startswith("/api/") and not path.startswith("/api/auth/")):
            return JSONResponse({"detail": "not in this test"}, status_code=404)
        answer = await call_next(request)
        if path.startswith("/api/auth/"):
            test.answers.append((path[9:], answer.status_code, "authorization" in request.headers))
        return answer
    @app.post("/api/auth/last-edit")
    async def last_edit(request: Request):
        test.edits.append(routes_auth.session_account(request))
        return {}
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(200):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    yield test
    server.should_exit = True
    patch.undo()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--disable-gpu", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])
        yield b
        b.close()


class Tab:
    def __init__(self, ceres, browser, width=1600):
        self.ceres, self.errors = ceres, []
        ceres.delay.clear(), ceres.refuse.clear(), ceres.edits.clear(), ceres.answers.clear()
        self.context = browser.new_context(viewport={"width": width, "height": 844 if width < 700 else 900})
        self.context.add_init_script(WATCH)
        self.page = self.context.new_page()
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))

    def open(self, path):
        self.page.goto(self.ceres.base + path)
        self.ready(path.split("?")[0])

    def ready(self, path):
        self.page.wait_for_url(lambda url: url.replace(self.ceres.base, "").split("?")[0] == path, timeout=30000)
        self.page.wait_for_function("performance.getEntriesByType('resource').some(r => r.name.includes('/login-state.js'))", timeout=30000)
        self.page.wait_for_function("(document.getElementById('account-menu-btn')?.dataset.shown || '') !== ''", timeout=30000)

    def login(self):
        self.marks = len(self.events())
        self.token = self.page.evaluate(LOGIN, PLAYER)

    def menu(self, entry):
        self.page.click("#hdr-menu-btn")
        self.page.locator(f"#hdr-menu [data-menu-entry='{entry}']").click()

    def next_cards(self):
        """The arrow beside the player's name opens that player's cards: another page load, and a light one."""
        self.page.evaluate("window.__old = true")
        self.page.click("#cb-player-go")
        self.page.wait_for_function("!window.__old", timeout=30000)
        self.ready("/cards")

    def who(self):
        return self.page.evaluate(WHO)

    def db(self, query):
        store = getattr(self.ceres.app.state, "auth_sessions", None)
        return store._db.execute(query).fetchall() if store else []

    def events(self):
        return [row[0] for row in self.db("SELECT event FROM login_history ORDER BY rowid")]

    def new_events(self):
        return self.events()[self.marks:]

    def until(self, test, seconds=8):
        end = time.time() + seconds
        while not test() and time.time() < end:
            self.page.wait_for_timeout(100)
        assert test(), (self.new_events(), self.db("SELECT account, wallet FROM sessions"), self.ceres.answers)


@pytest.fixture
def tab(ceres, browser):
    made = Tab(ceres, browser)
    yield made
    made.context.close()
    ceres.app.state.auth_sessions._db.execute("DELETE FROM sessions")


IN = [PLAYER, True]
OUT = ["", False]
BOARD, CARDS = f"/?player={PLAYER}", f"/cards?player={PLAYER}&mode=cards"


def test_board_to_cards_and_back_is_one_login(tab):
    page = tab.page
    tab.open(BOARD)
    tab.login()
    start = tab.db("SELECT account, issued FROM sessions")
    tab.menu("myCards")   # a script opens this one
    tab.ready("/cards")
    assert tab.who() == IN
    assert page.evaluate("window.__seen") == [], "neither the bar nor 'Log in' was shown for a moment"
    page.click("#cb-logo-link")   # and this is a plain link
    tab.ready("/")
    assert tab.who() == IN and page.evaluate("window.__seen.filter(s => s.includes('bar'))") == []
    assert tab.new_events() == ["login"] and tab.db("SELECT account, issued FROM sessions") == start
    assert page.evaluate("sessionStorage.getItem('ceres:login-move')") is None and page.evaluate("localStorage.getItem('ceres:login:v1')") is None
    assert tab.context.cookies() == []
    assert tab.errors == []


def test_the_left_pages_last_edits_arrive_and_the_next_page_hears_of_its_login(tab):
    """What the shared staged changes build on: an edit sent while the page closes is saved, however slow, and `ceres:login-changed` announces the login."""
    page = tab.page
    tab.open(CARDS)
    tab.login()
    tab.ceres.delay["/api/auth/last-edit"] = 1.5   # it reaches the server when the next page has long taken over
    page.evaluate("async () => {" + STATE + """ s.beforeLeaving(() => { throw Error('another screen'); });
      s.beforeLeaving(() => fetch('/api/auth/last-edit', { method: 'POST', keepalive: true, headers: s.loginHeaders('alice') })); }""")
    page.add_init_script("""window.__told = []; window.addEventListener('ceres:login-changed', async () => { %s
      window.__told.push([s.loginAccount(), Boolean(s.loginHeaders('alice').Authorization), s.loginHasEnded('alice')]); });""" % STATE)
    tab.next_cards()
    assert tab.who() == IN
    page.wait_for_function("window.__told.length > 0")
    assert page.evaluate("window.__told") == [[PLAYER, True, False]]
    tab.until(lambda: tab.ceres.edits == [PLAYER])


@pytest.mark.parametrize("way", ["reload", "typed", "back", "closed"])
def test_every_other_way_ends_the_login(tab, way):
    page = tab.page
    tab.open(CARDS)
    tab.login()
    tab.next_cards()
    assert tab.who() == IN
    if way == "closed":
        tab.page = tab.context.new_page()
        page.close()
    else:
        {"reload": page.reload, "typed": lambda: page.goto(tab.ceres.base + CARDS), "back": page.go_back}[way]()
        tab.ready("/cards")
        assert tab.who() == OUT
        expect(page.locator("#account-menu-btn")).to_have_text("Log in")
    tab.until(lambda: tab.new_events() == ["login", "logout"] and not tab.db("SELECT 1 FROM sessions"))


def test_a_new_tab_starts_logged_out_and_leaves_the_first_one_alone(tab):
    tab.open(CARDS)
    tab.login()
    with tab.context.expect_page() as opened:
        tab.page.click("#cb-logo-link", modifiers=["Control"])
    other = opened.value
    other.wait_for_function("(document.getElementById('account-menu-btn')?.dataset.shown || '') !== ''", timeout=30000)
    assert other.evaluate(WHO) == OUT and tab.who() == IN and tab.new_events() == ["login"]


def test_quick_clicks_open_the_page_logged_in(tab):
    page = tab.page
    tab.open(CARDS)
    tab.login()
    tab.ceres.delay.update({"/api/auth/handover": 0.4, "/cards": 0.8})
    # twice before the code is there, and once more when it is there but the next page is not
    page.evaluate("""() => { window.__old = true; const go = document.getElementById('cb-player-go'); go.click(); go.click();
      const wait = setInterval(() => { if (sessionStorage.getItem('ceres:login-move')) { clearInterval(wait); go.click(); } }, 20); }""")
    page.wait_for_function("!window.__old", timeout=30000)
    tab.ready("/cards")
    assert tab.who() == IN and tab.new_events() == ["login"] and tab.errors == []


@pytest.mark.parametrize("broken", ["/api/auth/handover", "/api/auth/handover/take", "too late"])
def test_a_failed_move_shows_the_normal_login(tab, broken):
    page = tab.page
    tab.open(CARDS)
    tab.login()
    tab.ceres.refuse.add(broken)
    tab.ceres.patch.setattr(tab.ceres.auth, "HANDOVER_SECONDS", 1 if broken == "too late" else 3)
    if broken == "too late":
        tab.ceres.delay["/cards"] = 2
    try:
        tab.next_cards()
        assert tab.who() == OUT
        expect(page.locator("#login-bar")).to_contain_text("View only.")
        expect(page.locator("#account-menu-btn")).to_have_text("Log in")
        tab.until(lambda: tab.new_events() == ["login", "logout"] and not tab.db("SELECT 1 FROM sessions"))
    finally:
        tab.ceres.patch.setattr(tab.ceres.auth, "HANDOVER_SECONDS", 20)


def test_a_slow_server_holds_up_no_click_and_a_late_login_is_ended(tab):
    page = tab.page
    tab.open(CARDS)
    tab.login()
    tab.ceres.delay["/api/auth/handover/take"] = 8
    tab.next_cards()
    page.evaluate("window.__old = true")
    clicked = time.time()
    page.click("#cb-player-go")
    page.wait_for_function("!window.__old", timeout=30000)
    assert time.time() - clicked < 7, "the click waits a moment, never for the answer"
    tab.ceres.delay.clear()
    tab.ready("/cards")
    assert tab.who() == OUT


def test_the_start_page_knows_the_login_and_takes_it_along(tab):
    page = tab.page
    tab.open(CARDS)
    tab.login()
    page.evaluate("() => { const a = document.createElement('a'); a.href = '/'; a.id = 'to-start'; a.textContent = 'start'; document.body.prepend(a); a.click(); }")   # the board's logo is such a link
    go = page.get_by_role("link", name=f"Open the board of {PLAYER}")
    expect(go).to_be_visible(timeout=30000)
    page.fill(".login-name", "bob")
    page.get_by_role("button", name="View only, without a login").click()
    page.wait_for_url("**/?player=bob", timeout=30000)
    tab.ready("/")
    assert tab.who() == IN and tab.new_events() == ["login"]
    expect(page.locator("#login-bar")).to_contain_text(f"You are logged in as {PLAYER}.")


def test_the_login_of_another_tab_stays_as_it_is(tab):
    page = tab.page
    tab.open(CARDS)
    tab.login()
    bob = '{"account":"bob","wallet":"hiveauth","expires":4e12,"latest":4e12}'
    page.evaluate("bob => localStorage.setItem('ceres:login:v1', bob)", bob)   # another tab logged in with HiveAuth
    tab.next_cards()
    assert tab.who() == IN and page.evaluate("localStorage.getItem('ceres:login:v1')") == bob


def test_the_phone_icons_keep_the_login_too(ceres, browser):
    tab = Tab(ceres, browser, width=390)
    tab.open(CARDS)
    tab.login()
    tab.page.click("#page-switch-plots")
    tab.ready("/")
    assert tab.who() == IN
    tab.page.click("#page-switch-cards")
    tab.ready("/cards")
    assert tab.who() == IN and tab.page.evaluate("window.__seen") == []
    if os.environ.get("CERES_SHOTS"):
        tab.page.screenshot(path=f"{os.environ['CERES_SHOTS']}/handover-390.png")
    tab.context.close()
    ceres.app.state.auth_sessions._db.execute("DELETE FROM sessions")
