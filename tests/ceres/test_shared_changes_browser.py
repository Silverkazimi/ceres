"""Browser: one the production server state for the staged changes of two devices. Real pages and the real store code; the wallet is simulated and nothing leaves the machine."""
import asyncio
import re
from contextlib import asynccontextmanager

import pytest
from playwright.async_api import expect

from ceres import signing_rights
from .test_live_plot_reveal import _browser, _run, _shared_chromium  # noqa: F401 (the last one closes the shared browser)
from .test_live_staged_orders import HOME, UID, WALLET, _answer, _board, _changes, _open, _order  # noqa: F401

SHOW = "async (m, open) => { const { S } = await import('/static/state.js'); S.CERES_CHECKOUT_OPEN = open; m.renderCheckoutSurface(); }"
SIGN = '[data-checkout-action="sign-worksites"]'


@asynccontextmanager
async def _two_devices(board, details, folder):
    """Two separate browser storages on one account."""
    async with _browser(board, details, folder / "desk", width=1600) as desk, _browser(board, details, folder / "phone", width=1600) as other:
        other.atlas.root = desk.atlas.root
        yield desk, other


async def _picture(page, folder, name):
    await page.screenshot(path=folder / f"{name}.png", animations="disabled")


async def _look(fixture):
    await fixture.module("changes-store", "m => m.readChanges()")


def test_what_one_device_stages_the_other_shows_signs_and_removes(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _two_devices(board, details, tmp_path) as (desk, other):
            window = await _open(desk, used=0)
            await window.locator("[data-order-qty]").fill("90")
            await window.locator("[data-order-save-draft]").click()
            await expect(window.locator("[data-order-plan-entry-note]")).to_contain_text("Staged: 100 Dreidak Bites")
            await desk.page.wait_for_function("async () => !(await import('/static/changes-store.js')).changesOf('o', '%s').some(o => !o.version)" % board["player"].lower())
            assert [key[:2] for key in desk.atlas.ids(board["player"])] == ["o:"]

            panel = await _changes(other, [], "approve", {"state": "domain-confirmed"})
            await _look(other)
            await expect(panel.locator("[data-order-totals]")).to_contain_text("can be signed now", timeout=30_000)
            await other.page.locator("#checkout-panel").locator(SIGN).click()
            await expect(panel.locator("[data-order-run]")).to_contain_text("placed", timeout=60_000)
            assert await other.page.evaluate("asked") == [100]
            assert desk.atlas.ids(board["player"]) == []
            await _look(desk)
            await expect(window.locator("[data-staged-order]")).to_have_count(0)
            assert not desk.errors and not other.errors

    _run(run())


def test_while_one_device_signs_the_other_cannot_and_its_wallet_stays_closed(report, details_by_id, tmp_path):
    """A placed work order cannot be cancelled, so the same staged order must never reach two wallets."""
    board, details = _board(report, details_by_id)

    async def run():
        async with _two_devices(board, details, tmp_path) as (desk, other):
            first = await _changes(desk, [100], "hold", {"state": "domain-confirmed"})
            second = await _changes(other, [], "hold", {"state": "domain-confirmed"})
            await _look(other)
            await expect(second.locator(SIGN)).to_be_enabled(timeout=30_000)
            # A hidden page does not look at the production server by itself. Without this a slow computer can look before the click, and the button is rightly gone.
            await other.page.evaluate("Object.defineProperty(document, 'hidden', { configurable: true, get: () => true })")
            await first.locator(SIGN).click()
            await desk.page.wait_for_function("Boolean(window.approve)")
            await second.locator(SIGN).click(timeout=5_000)        # this page has not looked at the production server since
            await expect(second).to_contain_text("Being signed on another device or in another tab", timeout=15_000)
            await other.page.evaluate("delete document.hidden")
            await _picture(other.page, tmp_path, "signing-elsewhere")
            assert await other.page.evaluate("window.asked") == []
            await desk.page.evaluate("window.approve()")
            await expect(first.locator("[data-order-run]")).to_contain_text("placed", timeout=60_000)
            await _look(other)
            await expect(second).not_to_contain_text("100 Dreidak Bites", timeout=15_000)
            assert await other.page.evaluate("window.asked") == []

    _run(run())


def test_an_open_request_on_the_phone_pauses_only_that_order_after_a_refresh(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            panel = await _changes(fixture, [100, 200], "approve", {"state": "domain-confirmed"})
            version = fixture.atlas.saved(board["player"])["o:d0"]["version"]
            signing_rights.act(fixture.atlas.root, board["player"].lower(), {
                "action": "ask", "right": "right-before-refresh-1", "page": "page-before-refresh-1", "wallet": "sends", "items": [{"id": "o:d0", "version": version}],
                "operations": [["custom_json", {"id": "sm_place_work_order", "required_auths": [board["player"].lower()], "required_posting_auths": [],
                                                "json": '{"plot_id":9,"symbol":"DREIDAK","qty":100,"n":"A1b2C3d4E5"}'}]]})
            signing_rights.act(fixture.atlas.root, board["player"].lower(), {"action": "gone", "right": "right-before-refresh-1", "page": "page-before-refresh-1"})
            await _look(fixture)
            await expect(panel).to_contain_text("Your phone may still approve this. Ceres is checking.", timeout=15_000)
            await expect(panel.locator("[data-order-totals]")).to_contain_text("1 of 1 order can be signed now", timeout=30_000)
            await expect(panel).to_contain_text("2 changes (1 waiting) · 1 signature", timeout=15_000)
            await _picture(fixture.page, tmp_path, "paused")
            await panel.locator(SIGN).click()
            await expect(panel.locator("[data-order-run]")).to_contain_text("placed", timeout=60_000)
            assert await fixture.page.evaluate("asked") == [200]
            await fixture.module("checkout", SHOW, False)
            await fixture.module("checkout", SHOW, True)
            await panel.locator('[data-order-plan-remove-drafts="d0"]').click()      # the player does not want to wait
            await expect(panel).not_to_contain_text("100 Dreidak Bites", timeout=10_000)
            await fixture.page.wait_for_function("async () => !(await import('/static/changes-store.js')).changesOf('o', '%s').length" % board["player"].lower())
            assert fixture.atlas.ids(board["player"]) == []

    _run(run())


def test_without_a_login_a_staging_click_opens_the_login_and_follows_after_it(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1600, login=False) as fixture:
            page = fixture.page
            window = await _open(fixture, used=0)
            await window.locator("[data-order-qty]").fill("90")
            await window.locator("[data-order-save-draft]").click()
            await expect(page.locator(".login-name:visible")).to_be_visible(timeout=10_000)
            await _picture(page, tmp_path, "login-first")
            assert fixture.atlas.ids(board["player"]) == []
            await fixture.module("login-state", "(m, account) => m.setLogin({ account, wallet: 'keychain', expires: Date.now() + 864e5, latest: Date.now() + 864e5 })", board["player"].lower())
            await expect(window.locator("[data-staged-order]")).to_have_count(1, timeout=15_000)
            await _picture(page, tmp_path, "after-login")
            await page.wait_for_timeout(500)
            assert len(fixture.atlas.ids(board["player"])) == 1

    _run(run())


def test_a_change_that_meets_the_end_of_the_login_waits_and_is_saved_after_the_next_one(report, details_by_id, tmp_path):
    """A login can run out, or be ended by "Log out on all devices", while a page is open: then a save comes too late."""
    board, details = _board(report, details_by_id)
    login = "(m, account) => m.setLogin({ account, wallet: 'keychain', expires: Date.now() + 864e5, latest: Date.now() + 864e5 })"

    async def run():
        async with _browser(board, details, tmp_path, width=1600, login=False) as fixture:
            page, player = fixture.page, board["player"].lower()

            async def session(route):
                await route.fulfill(json={"account": None if fixture.atlas.ended else player, "wallet": "keychain"})
            await page.route("**/api/auth/session", session)
            window = await _open(fixture, used=0)
            await fixture.module("login-state", login, player)
            await _look(fixture)
            await window.locator("[data-order-qty]").fill("90")
            fixture.atlas.ended = True
            await window.locator("[data-order-save-draft]").click()
            await expect(page.get_by_text("Your last change is not saved yet. Log in again and Ceres saves it.")).to_be_visible(timeout=30_000)
            note = window.locator("[data-order-plan-entry-note]")
            await expect(note).to_have_text("Not saved yet. Log in again.")
            await _picture(page, tmp_path, "login-ended")
            assert fixture.atlas.ids(player) == []
            fixture.atlas.ended = False
            await fixture.module("login-state", login, player)
            await expect(window.locator("[data-staged-order]")).to_have_count(1, timeout=15_000)
            await expect(note).to_contain_text("Staged: 100 Dreidak Bites")
            assert len(fixture.atlas.ids(player)) == 1

    _run(run())


def test_the_browser_asks_before_leaving_only_while_a_change_is_not_saved(report, details_by_id, tmp_path):
    """Owner, 29 Dec 2026: "Yes, warn me". Nothing staged is kept in the browser, so a reload in that moment could lose it."""
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            page, asked, hold = fixture.page, [], asyncio.Event()

            async def stay(dialog):
                asked.append(dialog.type)
                await dialog.dismiss()
            page.on("dialog", lambda dialog: asyncio.ensure_future(stay(dialog)))
            unsaved = "m => m.somethingUnsaved()"

            async def slow(route):
                if route.request.method == "PATCH":
                    await hold.wait()
                await route.fallback()
            window = await _open(fixture, used=0)
            await page.route("**/api/me/changes", slow)
            await window.locator("[data-order-qty]").fill("90")
            assert await fixture.module("changes-store", unsaved) is False
            await window.locator("[data-order-save-draft]").click()
            assert await fixture.module("changes-store", unsaved) is True
            await page.evaluate("() => { window.stillHere = true; const a = document.createElement('a'); a.id = 'app-link'; a.href = 'has://x'; a.textContent = 'app'; a.style.cssText = 'position:fixed;top:0;left:0;z-index:99999'; document.body.append(a); a.click(); }")
            await page.wait_for_timeout(1100)
            assert asked == [], "opening the wallet app is not leaving"
            await page.evaluate("() => { location.reload(); }")
            await page.wait_for_timeout(500)
            assert asked == ["beforeunload"] and await page.evaluate("window.stillHere")
            hold.set()
            await expect(window.locator("[data-staged-order]")).to_have_count(1, timeout=15_000)
            await page.wait_for_function("async () => !(await import('/static/changes-store.js')).somethingUnsaved()")
            assert len(fixture.atlas.ids(board["player"])) == 1
            await page.evaluate("() => { location.reload(); }")
            await page.wait_for_function("() => !window.stillHere", timeout=15_000)
            assert asked == ["beforeunload"], "saved: no question"

    _run(run())


@pytest.mark.parametrize("size,sent", [(200, ["m:d|worker|0", "g:1", "g:2", "g:3", "m:d|worker|9"]), (12000, ["g:1", "g:2"]), (40000, [])])
def test_what_still_waits_is_sent_as_the_page_goes(size, sent, report, details_by_id, tmp_path):
    """One save is on its way and more edits wait behind it. The last request must be small, or the browser refuses all of it (64 KB for everything together).
    If not everything fits, a saved card keeps its place: the step that empties it must not leave without the one that gives the new place."""
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            page, player = fixture.page, board["player"].lower()
            page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.accept()))
            await _look(fixture)
            await fixture.module('changes-store', "(m, player) => m.editChanges(player, [{ id: 'm:d|worker|9', data: { deed_uid: 'd', group_id: 'worker', slot_index: 9, action: 'stake', asset_ref: 'c1' } }])", player)
            await page.evaluate("""async ([player, size]) => {
                const store = await import('/static/changes-store.js');
                window.fetch = (url, init = {}) => {
                    if (init.method === 'PATCH') sessionStorage.setItem('sent', JSON.stringify([...JSON.parse(sessionStorage.getItem('sent') || '[]'),
                        { url, keepalive: init.keepalive === true, bytes: new TextEncoder().encode(init.body).length, account: init.headers['X-Ceres-Account'],
                          ids: JSON.parse(init.body).ops.map(op => op.id) }]));
                    return new Promise(() => {});
                };
                const card = slot => ({ deed_uid: 'd', group_id: 'worker', slot_index: slot, action: 'stake', asset_ref: 'c1', name: 'x'.repeat(size) });
                const edit = n => { store.editChanges(player, [{ id: `g:${n}`, data: { text: 'x'.repeat(size) } }]); };
                store.editChanges(player, [{ id: 'm:d|worker|0', data: card(0) }]);
                await new Promise(done => setTimeout(done, 50));
                [1, 2, 3].forEach(edit);
                store.editChanges(player, [{ id: 'm:d|worker|9', data: null }]);
                await new Promise(done => setTimeout(done, 50));
            }""", [player, size])
            assert [item["ids"] for item in await page.evaluate("JSON.parse(sessionStorage.getItem('sent'))")] == [["m:d|worker|0"]]
            await page.goto(page.url.split("/?")[0] + "/privacy")
            first, *rest = await page.evaluate("JSON.parse(sessionStorage.getItem('sent'))")
            assert [item["ids"] for item in rest] == ([sent] if sent else [])
            if not sent:
                return
            last = rest[0]
            assert last["keepalive"] and last["account"] == player and first["bytes"] + last["bytes"] < 60_000

    _run(run())


def test_a_saved_card_keeps_its_place_when_its_new_one_is_still_being_saved(report, details_by_id, tmp_path):
    """Recheck of 1.18.0: card c1 is saved on slot 0, c2 is on its way to slot 1, then c1 is put there instead. That edit cannot leave yet, so slot 0 stays."""
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            page, player = fixture.page, board["player"].lower()
            page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.accept()))
            await _look(fixture)
            sent = await page.evaluate("""async player => {
                const store = await import('/static/changes-store.js'), sent = [];
                const card = (slot, ref) => ({ id: `m:d|worker|${slot}`, data: { deed_uid: 'd', group_id: 'worker', slot_index: slot, action: 'stake', asset_ref: ref } });
                await store.editChanges(player, [card(0, 'c1')]);
                window.fetch = (_url, init = {}) => { if (init.method === 'PATCH') sent.push(JSON.parse(init.body).ops.map(op => [op.type, op.id])); return new Promise(() => {}); };
                store.editChanges(player, [card(1, 'c2')]);
                await new Promise(done => setTimeout(done, 50));
                store.editChanges(player, [card(1, 'c1'), { id: 'm:d|worker|0', data: null }]);
                window.dispatchEvent(new Event('pagehide'));
                return sent;
            }""", player)
            assert sent == [[["set", "m:d|worker|1"]], [["set", "m:d|worker|1"]]]

    _run(run())


def test_when_atlas_is_away_nothing_is_staged_and_the_player_is_told(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            window = await _open(fixture, used=0)
            fixture.atlas.down = True
            await window.locator("[data-order-qty]").fill("90")
            await window.locator("[data-order-save-draft]").click()
            await expect(window).to_contain_text(re.compile("Not saved\\. .{3,30} cannot be reached\\."), timeout=12_000)
            await expect(window.locator("[data-staged-order]")).to_have_count(0)
            await _picture(fixture.page, tmp_path, "atlas-away")
            fixture.atlas.down = False
            await _look(fixture)
            await window.locator("[data-order-save-draft]").click()
            await expect(window.locator("[data-staged-order]")).to_have_count(1)
            assert len(fixture.atlas.ids(board["player"])) <= 1

    _run(run())


def test_the_same_order_from_two_old_browsers_needs_a_choice_before_it_is_signed(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            import json
            from ceres import changes_store
            record = lambda key: json.dumps({"goals": [], "last": {}, "drafts": [{"id": key, **_order(100)}]})  # noqa: E731
            for key in ("aa", "bb"):
                changes_store.import_record(fixture.atlas.root, board["player"].lower(), "order-plans", record(key), synced=False)
            panel = await _changes(fixture, [], "approve", {"state": "domain-confirmed"})
            await _look(fixture)
            await expect(panel).to_contain_text("Also staged on another device", timeout=15_000)
            await expect(panel).to_contain_text("2 changes (1 waiting) · 1 signature", timeout=15_000)
            await _picture(fixture.page, tmp_path, "double")
            keep = panel.locator("[data-order-plan-keep]")
            await expect(keep).to_have_count(1)
            await keep.click()
            await expect(keep).to_have_count(0, timeout=10_000)
            assert not any(item.get("hold") for item in fixture.atlas.saved(board["player"]).values())

    _run(run())
