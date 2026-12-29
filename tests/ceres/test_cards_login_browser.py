"""The one login on the Cards page: badge, bar and account panel as on the board, first paint without a jump.
Offline: the page and its files come from the repository, every API answer is made up, nothing is signed."""
import json
import os
import re
from urllib.parse import parse_qs, quote, urlparse

import pytest
from playwright.sync_api import expect, sync_playwright

from .test_cards_no_jump_browser import ORIGIN, PIXEL, _serve
from .test_cards_avatar_browser import AVATAR
from .test_single_login_browser import BADGE

pytestmark = pytest.mark.browser
PLAYER = "sample01"


class Cards:
    def __init__(self, browser, *, width=1600, login=None, session="same", avatar=True, wallet="hiveauth"):
        self.requests, self.fetched, self.errors, self.login = [], [], [], login   # loaded by the page; fetched early into the cache only
        self.page = browser.new_page(viewport={"width": width, "height": 844 if width < 700 else 900})
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        info = {"account": login, "wallet": wallet, "expires": 4e12, "latest": 4e12}
        # once per tab, so a reload keeps what the page itself saved
        self.page.add_init_script(f"if (!sessionStorage.seeded) {{ sessionStorage.seeded = 1; if ({json.dumps(login)}) localStorage.setItem('ceres:login:v1', JSON.stringify({json.dumps(info)})); }}")
        self.page.add_init_script("window.hive_keychain = { requestBroadcast() {}, requestSignBuffer() {} };")
        self.hold, self.held, self.broken = None, [], None   # one file kept back, or refused
        serve = _serve()

        def handle(route):
            url, path = route.request.url, urlparse(route.request.url).path
            early = route.request.resource_type == "fetch" and path.endswith(".js")
            (self.fetched if early else self.requests).append(path)
            if path == "/api/auth/session":
                account = None if session == "ended" else self.login
                return route.fulfill(status=200, content_type="application/json", body=json.dumps(
                    {"account": account, "wallet": wallet, "expires_at": 4e9, "latest_end": 4e9} if account else {"account": None}))
            if avatar and "/players/player_avatar/" in url:
                return route.fulfill(status=200, content_type="application/json", headers={"Access-Control-Allow-Origin": "*"}, body=json.dumps(AVATAR))
            if avatar and "/website/avatars/" in url:
                return route.fulfill(status=200, content_type="image/png", body=PIXEL)
            if early:
                return serve(route)
            if self.hold and path.endswith(self.hold):
                return self.held.append(route)
            if self.broken and path.endswith(self.broken):
                return route.abort()
            return serve(route)
        self.serve = serve
        self.page.route("**/*", handle)

    def open(self, query=f"player={PLAYER}&mode=cards"):
        self.page.goto(f"{ORIGIN}/cards?{query}")
        self.page.wait_for_function("document.getElementById('login-bar').dataset.ready === 'true'")
        return self.page


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--disable-gpu"])
        yield b
        b.close()


def _shot(page, name):
    if os.environ.get("CERES_SHOTS"):
        page.screenshot(path=f"{os.environ['CERES_SHOTS']}/{name}.png", animations="disabled")


def _avatar(page):
    """The badge is ON the avatar, both can be pressed, and the badge covers neither the name field nor the go button."""
    page.wait_for_function("!document.getElementById('player-avatar').hidden")
    assert page.evaluate(BADGE) == {"on": True, "avatar": True, "badge": True}
    assert page.evaluate("""() => { const r = id => document.getElementById(id).getBoundingClientRect(), b = r('account-menu-btn'), a = r('player-avatar');
      return b.left >= a.left - 8 && b.right <= a.right + 8 && b.right <= r('cb-player-go').left; }""")
    rest = page.locator("#account-menu-btn").bounding_box()
    page.hover("#account-menu-btn")
    page.wait_for_timeout(300)
    moved = page.locator("#account-menu-btn").bounding_box()
    assert abs(moved["x"] - rest["x"]) <= 2 and abs(moved["y"] - rest["y"]) <= 3, "it stays under the pointer"
    page.mouse.move(5, 5)


@pytest.mark.parametrize("width", (390, 1600))
def test_logged_out_cards_say_view_only_and_open_the_login_box_on_demand(browser, width):
    cards = Cards(browser, width=width)
    page = cards.open()
    _avatar(page)
    bar, badge = page.locator("#login-bar"), page.locator("#account-menu-btn")
    expect(bar).to_contain_text("View only.")
    expect(badge).to_have_text("Log in")
    assert not any(path.endswith(("/board.js", "/wallet.js")) for path in cards.requests), "the board's modules wait for a press"
    _shot(page, f"cards-out-{width}")
    for opener in (bar.get_by_role("button", name="Log in"), badge):
        opener.click()
        box = page.locator("dialog.login-dialog")
        expect(box).to_be_visible(timeout=15000)
        assert box.locator(".login-name").input_value() == PLAYER
        assert box.evaluate("d => d.scrollWidth <= d.clientWidth"), "the box fits its frame"
        _shot(page, f"cards-box-{width}")
        page.keyboard.press("Escape")
        expect(box).to_have_count(0)
    assert page.locator("#login-bar").count() == 1
    assert cards.errors == []
    page.close()


@pytest.mark.parametrize("width", (390, 1600))
def test_logged_in_cards_have_the_badge_and_the_account_panel(browser, width):
    cards = Cards(browser, width=width, login=PLAYER)
    page = cards.open()
    _avatar(page)
    expect(page.locator("#login-bar")).to_be_hidden()
    assert page.evaluate("document.querySelector('.player-switch').dataset.login") == "own"
    page.click("#account-menu-btn")
    menu = page.locator("#account-menu")
    expect(menu.get_by_role("button", name="Switch account")).to_be_visible(timeout=15000)
    expect(menu.get_by_role("button", name="Open my cards")).to_have_count(0)
    page.wait_for_timeout(500)
    expect(page.locator("[role=tooltip]").locator("visible=true")).to_have_count(0)   # no hint over the open panel
    box = menu.bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= width
    _shot(page, f"cards-in-{width}")
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    # logged out in another part of the page: badge and bar follow at once
    page.evaluate("async () => { const src = performance.getEntriesByType('resource').map(r => r.name).find(n => n.includes('/login-state.js')); (await import(src)).setLogin(null); }")
    expect(page.locator("#login-bar")).to_contain_text("View only.")
    expect(page.locator("#account-menu-btn")).to_have_text("Log in")
    assert cards.errors == []
    page.close()


@pytest.mark.parametrize("way", ("bar", "menu"))
def test_other_players_cards_lead_back_to_my_own_in_the_same_view(browser, way):
    cards = Cards(browser, login="player0013")
    page = cards.open(f"player={PLAYER}&mode=cards")
    expect(page.locator("#login-bar")).to_contain_text(f"These are the cards of {PLAYER}. You are logged in as player0013.")
    page.evaluate("document.getElementById('cb-mode-purchases').click()")   # the view button does not write the address
    page.wait_for_function("document.body.dataset.cbMode === 'purchases'")
    if way == "menu":
        page.click("#account-menu-btn")
        page.locator("#account-menu").get_by_role("button", name="Open my cards").click(timeout=15000)
    else:
        page.locator("#login-bar").get_by_role("button", name="Open my cards").click()
    page.wait_for_url("**/cards?player=player0013*")
    assert parse_qs(urlparse(page.url).query) == {"player": ["player0013"], "mode": ["purchases"]}
    page.wait_for_function("document.getElementById('login-bar').dataset.ready === 'true'")
    expect(page.locator("#login-bar")).to_be_hidden()
    assert cards.errors == []
    page.close()


def test_a_failed_load_is_said_and_a_reload_helps(browser):
    cards = Cards(browser)
    page = cards.open()
    cards.broken = "/wallet.js"
    page.click("#account-menu-btn")
    expect(page.locator("#login-bar")).to_contain_text("The login could not be loaded.")
    cards.broken = None
    page.locator("#login-bar").get_by_role("button", name="Open again").click()
    expect(page.locator("#login-bar")).to_contain_text("View only.")
    page.wait_for_function("document.getElementById('login-bar').dataset.ready === 'true'")
    page.click("#account-menu-btn")
    expect(page.locator("dialog.login-dialog")).to_be_visible(timeout=15000)
    page.close()


def test_pressing_twice_while_it_loads_opens_one_box(browser):
    cards = Cards(browser)
    page = cards.open()
    cards.hold = "/account-menu.js"
    page.evaluate("for (const id of ['account-menu-btn', 'account-menu-btn']) document.getElementById(id).click(); document.querySelector('#login-bar button').click();")
    page.wait_for_timeout(300)
    page.wait_for_function("document.getElementById('account-menu-btn').hasAttribute('aria-busy')")
    for _ in range(100):
        if cards.held:
            break
        page.wait_for_timeout(100)
    cards.serve(cards.held[0])
    expect(page.locator("dialog.login-dialog")).to_have_count(1, timeout=15000)
    page.wait_for_timeout(300)
    assert page.locator("dialog.login-dialog").count() == 1 and cards.errors == []
    page.close()


def test_a_press_needs_no_file_that_was_not_fetched_early(browser):
    """Everything the login loads is in the cache before the press; nothing of it runs before the press."""
    cards = Cards(browser)
    page = cards.open()
    page.wait_for_function("document.body.dataset.viewReady === 'true'")
    want = page.evaluate("async () => (await import('/static/cards-login-files.js')).LOGIN_FILES.map(name => `/static/${name}`)")
    for _ in range(150):
        if len(cards.fetched) >= len(want):
            break
        page.wait_for_timeout(100)
    assert sorted(cards.fetched) == sorted(want), "each file once"
    before = set(cards.requests)
    assert not {"/static/wallet.js", "/static/board.js"} & before
    page.click("#account-menu-btn")
    expect(page.locator("dialog.login-dialog")).to_be_visible(timeout=15000)
    late = {path for path in cards.requests if path.endswith(".js")} - before
    assert "/static/wallet.js" in late and late <= set(cards.fetched), late - set(cards.fetched)
    assert cards.errors == []
    page.close()


def test_a_saving_connection_waits_for_the_pointer(browser):
    cards = Cards(browser)
    cards.page.add_init_script("Object.defineProperty(navigator, 'connection', { value: { saveData: true } })")
    page = cards.open()
    page.wait_for_function("document.body.dataset.viewReady === 'true'")
    page.wait_for_timeout(3500)
    assert cards.fetched == []
    page.hover("#account-menu-btn")
    page.wait_for_timeout(500)
    assert "/static/wallet.js" in cards.fetched
    page.close()


@pytest.mark.parametrize("width", (390, 1600))
@pytest.mark.parametrize("which,login", (("#account-menu-btn", None), ("#account-menu-btn", PLAYER), ("#login-bar button", None)))
def test_a_slow_press_shows_a_spinner_and_moves_nothing(browser, width, which, login):
    cards = Cards(browser, width=width, login=login)
    page = cards.open()
    page.wait_for_function("!document.getElementById('player-avatar').hidden")
    button = page.locator(which)
    rest, words = button.bounding_box(), button.inner_html()
    cards.hold = "/account-menu.js"
    button.evaluate("b => { b.focus(); b.click(); }")
    page.wait_for_function("s => getComputedStyle(document.querySelector(s), '::before').opacity === '1'", arg=which)
    now = button.bounding_box()
    assert all(abs(now[key] - rest[key]) <= 1 for key in rest), (rest, now)
    spinner = button.evaluate("b => { const s = getComputedStyle(b, '::before'); return [s.backgroundImage.includes('loading-spinner'), parseFloat(s.width) <= b.offsetWidth, parseFloat(s.height) <= b.offsetHeight]; }")
    assert spinner == [True, True, True]
    _shot(page, f"cards-opening-{width}-{'in' if login else 'out'}-{which[1:4]}")
    for _ in range(150):
        if cards.held:
            break
        page.wait_for_timeout(100)
    cards.serve(cards.held[0])
    opened = page.locator("#account-menu") if login else page.locator("dialog.login-dialog")
    expect(opened).to_be_visible(timeout=15000)
    assert button.inner_html() == words and button.get_attribute("aria-busy") is None
    page.keyboard.press("Escape")
    if login:
        expect(opened).to_be_hidden()
    else:
        expect(opened).to_have_count(0)
        assert button.evaluate("b => b === document.activeElement"), "the focus comes back to the pressed button"
    assert cards.errors == []
    page.close()


def test_the_menus_account_entry_opens_the_panel_here(browser):
    cards = Cards(browser, login=PLAYER)
    page = cards.open()
    page.click("#hdr-menu-btn")
    page.locator("#hdr-menu").get_by_text("Account", exact=True).click()
    expect(page.locator("#account-menu").get_by_role("button", name="Log out", exact=True)).to_be_visible(timeout=15000)
    assert urlparse(page.url).path == "/cards"
    page.close()


def test_a_login_in_another_tab_reaches_cards(browser):
    cards = Cards(browser)
    page = cards.open()
    page.evaluate(f"""() => {{ const v = JSON.stringify({{ account: '{PLAYER}', wallet: 'hiveauth', expires: 4e12, latest: 4e12 }});
      localStorage.setItem('ceres:login:v1', v); window.dispatchEvent(new StorageEvent('storage', {{ key: 'ceres:login:v1', newValue: v }})); }}""")
    expect(page.locator("#login-bar")).to_be_hidden()
    expect(page.locator("#account-menu-btn")).to_have_class(re.compile("is-signed-in"))
    page.close()


def test_a_player_name_from_the_address_is_only_text(browser):
    cards = Cards(browser, login="player0013")
    page = cards.open("mode=cards&player=" + quote('<img src=x onerror="window.hit=1">'))
    expect(page.locator("#login-bar")).to_contain_text("<img src=x")
    assert page.locator("#login-bar img").count() == 0 and page.evaluate("window.hit") is None
    page.close()


@pytest.mark.parametrize("saved", ("{broken", "5", '{"account":5}', "null"))
def test_a_damaged_remembered_login_counts_as_logged_out(browser, saved):
    cards = Cards(browser)
    cards.page.add_init_script(f"localStorage.setItem('ceres:login:v1', {json.dumps(saved)})")
    page = cards.open()
    assert page.evaluate("document.documentElement.dataset.cbLogin") == "none"
    expect(page.locator("#login-bar")).to_contain_text("View only.")
    assert cards.errors == []
    page.close()


def test_a_guests_cart_moves_to_the_account_that_logged_in(browser):
    item = lambda key: {"lkey": key * 8, "pid": "1-2-0", "name": "Card", "status": "ok", "price_usd": 1, "price_dec": 1000, "seen_usd": 1}
    keys = "ks => ks.map(k => { const t = localStorage.getItem('ceres:cards:cart:' + k); return t && JSON.parse(t).items.map(i => i.lkey[0]).join(''); })"
    for login, want in ((None, ["ab", "bc"]), (PLAYER, [None, "bca"])):
        cards = Cards(browser, login=login)
        cards.page.add_init_script(f"""if (!sessionStorage.cart) {{ sessionStorage.cart = 1;
          localStorage.setItem('ceres:cards:cart:_', JSON.stringify({{ v: 1, items: {json.dumps([item('a'), item('b')])} }}));
          localStorage.setItem('ceres:cards:cart:{PLAYER}', JSON.stringify({{ v: 1, items: {json.dumps([item('b'), item('c')])} }})); }}""")
        page = cards.open()
        page.wait_for_function("document.body.dataset.viewReady === 'true'")
        assert page.evaluate(keys, ["_", PLAYER]) == want
        page.close()


def test_an_ended_login_is_said_on_cards(browser):
    cards = Cards(browser, login=PLAYER, session="ended")
    page = cards.open()
    expect(page.locator("#login-bar")).to_contain_text("Your login has ended.")
    page.close()


def test_the_market_without_a_player_offers_the_login_but_no_bar(browser):
    cards = Cards(browser)
    page = cards.open("mode=market")
    expect(page.locator("#login-bar")).to_be_hidden()
    expect(page.locator("#account-menu-btn")).to_have_text("Log in")
    page.click("#account-menu-btn")
    expect(page.locator("dialog.login-dialog")).to_be_visible(timeout=15000)
    assert cards.errors == []
    page.close()


def test_the_open_page_follows_the_cart_after_a_login_and_from_another_tab(browser):
    cart = lambda *keys: json.dumps({"v": 1, "items": [{"lkey": k * 8, "pid": "1-2-0", "name": "Card", "status": "ok", "price_usd": 1, "price_dec": 1000} for k in keys]})
    cards = Cards(browser)
    page = cards.open()
    count = page.locator("#cm-cart-count")
    page.evaluate("v => localStorage.setItem('ceres:cards:cart:_', v)", cart("a", "b"))
    login = json.dumps({"account": PLAYER, "wallet": "hiveauth", "expires": 4e12, "latest": 4e12})
    fire = "([k, v]) => { localStorage.setItem(k, v); window.dispatchEvent(new StorageEvent('storage', { key: k, newValue: v })); }"
    page.evaluate(fire, ["ceres:login:v1", login])
    expect(count).to_have_text("2")
    page.evaluate(fire, [f"ceres:cards:cart:{PLAYER}", cart("a", "b", "c")])
    expect(count).to_have_text("3")
    assert cards.errors == []
    page.close()


@pytest.mark.parametrize("width", (390, 1600))
@pytest.mark.parametrize("login,wallet", ((None, "hiveauth"), (PLAYER, "hiveauth"), ("player0013", "hiveauth")))
def test_the_login_is_there_from_the_first_paint(browser, width, login, wallet):
    """The remembered login decides the first paint: places, words and logo stay the same when cards-login.js arrives."""
    cards = Cards(browser, width=width, login=login, wallet=wallet, avatar=False)
    cards.hold = "/cards-login.js"
    page = cards.page
    page.goto(f"{ORIGIN}/cards?player={PLAYER}&mode=cards", wait_until="commit")
    look = """() => ({ places: ['#login-bar', '#login-bar button', '#account-menu-btn', '#player-input', '#cb-controls'].map(s => { const r = document.querySelector(s)?.getBoundingClientRect(); return r ? [r.x, r.y, r.width, r.height].map(Math.round) : [0, 0, 0, 0]; }),
      bar: document.getElementById('login-bar').hidden && !document.getElementById('login-bar').offsetHeight ? '' : document.getElementById('login-bar').innerText, badge: document.getElementById('account-menu-btn').innerText.trim(),
      logo: [...document.querySelectorAll('#account-menu-btn img')].filter(i => i.getBoundingClientRect().width).map(i => i.getAttribute('src')) })"""
    page.wait_for_function("document.getElementById('cb-main') && document.fonts.status === 'loaded'")
    for _ in range(100):
        if cards.held:
            break
        page.wait_for_timeout(100)
    page.wait_for_timeout(500)
    assert page.evaluate("document.getElementById('login-bar').dataset.ready") is None
    before = page.evaluate(look)
    cards.serve(cards.held[0])
    page.wait_for_function("document.getElementById('login-bar').dataset.ready === 'true'")
    page.wait_for_timeout(300)
    assert page.evaluate(look) == before
    assert (before["places"][0][3] > 0) == (login != PLAYER)
    page.close()
