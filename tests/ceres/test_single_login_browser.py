"""The one login beside a real sign button (maintainer, 28 Dec 2026). Simulated wallet and server only."""
import pytest
from playwright.async_api import expect

from .test_live_plot_reveal import _browser, _run, _shared_chromium  # noqa: F401 (the last one closes the shared browser)
from .test_live_staged_orders import _board, _open

pytestmark = pytest.mark.browser
LOGIN = "(m, account) => m.setLogin(account && { account, wallet: 'keychain', expires: Date.now() + 864e5, latest: Date.now() + 864e5 })"
BOX = "sel => { const r = document.querySelector(sel).getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(Math.round); }"


@pytest.mark.parametrize("width", (390, 1600))
def test_the_stage_order_button_stays_in_place_while_the_login_changes(width, report, details_by_id, tmp_path):
    """The player clicks "Stage order" several times in a row, so nothing beside it may move it."""
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=width) as fixture:
            page, player = fixture.page, board["player"]
            if width < 700:
                await page.set_viewport_size({"width": width, "height": 844})
            await page.evaluate("window.hive_keychain = { requestBroadcast() {}, requestSignBuffer() {} }")
            window = await _open(fixture)
            login, sign = window.locator("[data-login-open]"), window.locator("[data-order-sign]")
            places = []
            for account in (player, None, player):
                await fixture.module("login-state", LOGIN, account)
                if account:
                    await expect(login).to_have_count(0)
                    await expect(sign).to_be_visible()
                else:
                    await expect(login).to_be_visible()
                    await expect(sign).to_be_hidden()
                assert await window.locator("[data-wallet-select], [data-wallet-toggle]").count() == 0   # no wallet choice in a submenu
                await page.screenshot(path=tmp_path / f"orders-{width}-{'in' if account else 'out'}.png", animations="disabled")
                places.append(await page.evaluate(BOX, "[data-order-save-draft]"))
            assert places[0] == places[1] == places[2], places

    _run(run())


BADGE = r"""() => { const r = id => document.getElementById(id).getBoundingClientRect(), a = r('player-avatar'), b = r('account-menu-btn');
  const mid = document.elementFromPoint(a.left + a.width * .4, a.top + a.height * .4), hit = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
  return { on: b.left < a.right && b.top < a.bottom && b.right <= innerWidth, avatar: !!mid?.closest('#player-avatar'), badge: !!hit?.closest('#account-menu-btn') }; }"""


@pytest.mark.parametrize("width", (390, 1600))
def test_the_login_is_a_badge_on_the_avatar_and_opens_the_account_menu(width, report, details_by_id, tmp_path):
    """Owner, 28 Dec 2026: the login sits on the player's avatar. The avatar keeps refreshing the board; the badge has its own click."""
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=width) as fixture:
            page, player = fixture.page, board["player"]
            if width < 700:
                await page.set_viewport_size({"width": width, "height": 844})
            await page.evaluate("(a => { a.innerHTML = '<img alt=\"\">'; a.hidden = false; })(document.getElementById('player-avatar'))")   # a drawn picture: the offline avatar read cannot hide it again
            ring = "document.querySelector('.player-switch').dataset.login"
            for account, state in ((None, "none"), ("somebody.else", "other"), (player, "own")):
                await fixture.module("login-state", LOGIN, account)
                assert await page.evaluate(ring) == state
                assert await page.evaluate(BADGE) == {"on": True, "avatar": True, "badge": True}, state
            menu = page.locator("#account-menu")
            await page.click("#account-menu-btn")
            await expect(menu.get_by_role("button", name="Switch account")).to_be_visible()
            await expect(menu.get_by_role("button", name="Log out on all devices")).to_have_count(0)
            await menu.get_by_role("button", name="More options").click()
            await expect(menu.get_by_role("button", name="Log out on all devices")).to_be_visible()
            assert await page.evaluate("document.activeElement.dataset.account") == "manage"   # the keyboard keeps its place
            before = await page.evaluate("document.getElementById('account-menu').offsetHeight")
            await menu.get_by_role("button", name="Delete saved data").click()
            await expect(menu.get_by_role("button", name="Delete now")).to_be_visible()
            assert await page.evaluate("document.getElementById('account-menu').offsetHeight") >= before   # the board does not get under the pointer
            await menu.get_by_role("button", name="Cancel").click()
            await page.keyboard.press("Escape")
            await expect(menu).to_be_hidden()

    _run(run())
