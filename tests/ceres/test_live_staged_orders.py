"""Browser: several work orders staged one after another in the building's Work orders window."""
import asyncio
from datetime import datetime, timezone
import json

import pytest
from playwright.async_api import expect

from .test_live_plot_reveal import STATIC, _browser, _payload, _run, _shared_chromium  # noqa: F401 (the last one closes the shared browser)

UID, HOME = "eos-0008", "PR-BRL-41"
TX = "a" * 40


def _board(report, details_by_id):
    from ceres.land199_buildings import building_projection

    board, details = _payload(report, details_by_id)
    building = building_projection("Mill", 2, "Desert", [])
    building["specializations"] = ["DREIDAK"]
    building["pp_per_hour"] = 30_000
    for plot in (next(plot for plot in board["plots"] if plot["deed_uid"] == UID), details[UID]):
        plot.update(building=building, terrain="Desert", region=HOME, region_name="Broken Lands East", territory="Broken Lands", plot="41-8-61")
    return board, details


async def _open(fixture, *, short=False, used=2, stock=None):
    from fides_land.ops import place_work_order_op

    page = fixture.page
    account = fixture.board["player"]
    fixture.release("scene", "detail", "portrait", "upgrade")
    # The fixture page runs on HTTP, where browsers leave out Web Locks and randomUUID. Production runs on HTTPS.
    await page.evaluate("""() => { let id = 0;
      Object.defineProperty(navigator, 'locks', { value: { request: async (name, options, run) => (run || options)() } });
      crypto.randomUUID ||= () => `e7dbb69a-dd62-4206-8d86-${String(++id).padStart(12, '0')}`; }""")

    async def preview(route):
        body = route.request.post_data_json
        op = place_work_order_op(account=account, app="ceres/1.0.0", plot_id=9, symbol=body["symbol"], qty=body["qty"],
                                 source_region_uid=body["source_region_uid"], dest_region_uid=body["dest_region_uid"])
        operation = ["custom_json", {"id": op.operation_id, "required_auths": op.required_auths, "required_posting_auths": op.required_posting_auths,
                                     "json": json.dumps(op.json_payload)}]
        if stock and stock.get("hold"):
            stock["reads"] = stock.get("reads", 0) + 1
            await stock["hold"].wait()
        have = stock["have"] if stock else 400 if short else 5000
        need = (stock or {}).get("needs", {}).get(body["qty"], 1000)
        lacks = max(0, need - have)
        await route.fulfill(json={"account": account, "key_tier": "Active", "order_ready": not lacks, "work_order_app": "ceres/1.0.0", "source_region_uid": HOME,
                                  "chunks": [{"operations": [operation]}], "order_funding": [
                                      {"symbol": "GRAIN", "source": "region", "required": need, "available": have, "shortfall": lacks}]})

    async def queue(route):
        await route.fulfill(json={"orders": [{"work_order_id": n, "status": 3, "item_symbol": "DREIDAK", "total_quantity": 50, "end_date": "2099-12-01T10:00:00Z"} for n in range(used)]})

    async def art(route):
        file = STATIC / "assets/resources" / route.request.url.split("/resources/", 1)[1].split("?")[0]
        await (route.fulfill(path=file) if file.is_file() else route.fallback())

    await page.route(f"**/api/plots/{UID}/building-preview*", preview)
    await page.route(f"**/api/plots/{UID}/work-orders*", queue)
    await page.route("**/resources/**", art)
    await fixture.module("worksite", "(m,uid) => import('/static/board.js').then(b => m.openBuildingOrdersModal(b.BOARD.plots.find(p => p.deed_uid === uid)))", UID)
    return page.locator("#worksite-modal-overlay")


def _answer(body):
    async def answer(route):
        await route.fulfill(json=body() if callable(body) else body)
    return answer


DRAFTS = "player => JSON.parse(localStorage.getItem(`ceres.order-plans.v1:${player}`) || '{\"drafts\":[]}').drafts.map(d => d.body.qty)"


@pytest.mark.parametrize("width", (390, 1600))
def test_orders_staged_in_a_row_are_counted_listed_changed_and_removed(width, report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=width) as fixture:
            page, player = fixture.page, board["player"]
            if width < 700:
                await page.set_viewport_size({"width": width, "height": 844})
            window = await _open(fixture, used=1)  # 3 of 4 slots are free
            qty, note, listed = window.locator("[data-order-qty]"), window.locator("[data-order-plan-entry-note]"), window.locator("[data-staged-order]")
            stage, view = window.locator("[data-order-save-draft]"), window.locator("[data-order-view-changes]")
            await expect(window.locator("[data-order-staged]")).to_be_hidden()
            await expect(view).to_be_disabled()

            async def picture(name):
                await page.screenshot(path=tmp_path / f"{name}-{width}.png", animations="disabled")

            await qty.fill("0")
            await stage.click()
            await expect(note).to_have_text("Not staged. Enter a quantity that fits within 100,000 units before fees.")
            await expect(note).to_have_attribute("data-tone", "bad")
            await picture("0-not-staged")

            await qty.fill("90")
            spot = await stage.bounding_box()
            await stage.click(click_count=3, delay=20)  # fast clicks: every click is one order (maintainer, 2026-12-28)
            await expect(note).to_have_text("Staged: 100 Dreidak Bites (3 times now). 3 orders are staged for this building and the queue is full now. Nothing is signed yet.")
            await stage.click()  # one more than the queue takes (maintainer, 2026-12-28)
            await expect(note).to_have_text("Not staged. The queue is full: 4 slots, 1 in use and 3 already staged.")
            await expect(listed).to_have_count(3)
            assert await stage.bounding_box() == spot  # the button never moves away from under the pointer
            for _ in range(2):
                await window.get_by_role("button", name="Remove staged order: 100 Dreidak Bites").first.click()
            await expect(listed).to_have_count(1)
            await window.get_by_role("button", name="Remove staged order: 100 Dreidak Bites").first.click()
            await stage.click()
            await expect(listed.first).to_contain_text("Just staged")
            await expect(listed.first).to_be_in_viewport()
            await expect(stage).to_have_text("Stage order")
            await expect(view).to_have_text("View Changes (1)")
            await picture("1-staged")

            await qty.fill("180")
            await expect(stage).to_have_text("Stage order")
            await expect(listed.first).not_to_contain_text("Just staged")
            await stage.click()
            await expect(note).to_contain_text("Staged: 200 Dreidak Bites. 2 orders are staged")
            await stage.click()
            await expect(note).to_contain_text("3 orders are staged")
            await expect(listed).to_have_count(3)
            assert await page.evaluate(DRAFTS, player) == [100, 200, 200]
            await picture("2-three-staged")

            await window.get_by_role("button", name="Change staged order: 100 Dreidak Bites").click()
            await expect(qty).to_have_value("90")
            await expect(qty).to_be_focused()
            await expect(stage).to_have_text("Save change")
            await expect(listed.first).to_contain_text("You are changing this one")
            await window.get_by_role("button", name="Cancel change").click()
            await expect(stage).to_have_text("Stage order")
            await window.get_by_role("button", name="Change staged order: 100 Dreidak Bites").click()
            await qty.fill("45")
            await picture("3-changing")
            await stage.click()
            await expect(note).to_contain_text("Changed: 50 Dreidak Bites. 3 orders are staged")
            assert await page.evaluate(DRAFTS, player) == [50, 200, 200]

            await window.get_by_role("button", name="Remove staged order: 200 Dreidak Bites").first.click()
            await expect(note).to_have_text("Removed: 200 Dreidak Bites.")
            await expect(listed).to_have_count(2)
            assert await page.evaluate(DRAFTS, player) == [50, 200]
            assert await page.evaluate("document.querySelector('#worksite-modal-overlay').contains(document.activeElement)")
            panel = await window.locator(".worksite-modal-panel").evaluate("el => [el.scrollWidth, el.clientWidth]")
            assert panel[0] <= panel[1] + 1

            await window.get_by_role("tab", name="Queue", exact=False).click()
            await window.get_by_role("tab", name="Place order").click()
            await expect(view).to_have_text("View Changes (2)")
            await view.click()
            cards = page.locator("#checkout-panel .ch-work-order")
            await expect(cards).to_have_count(2)
            await cards.first.get_by_role("button", name="Review", exact=True).click()
            await expect(stage).to_have_text("Save change")  # an order opened from Changes is changed, never copied
            await qty.fill("63")
            await stage.click()
            assert await page.evaluate(DRAFTS, player) == [70, 200]
            assert not fixture.errors

    _run(run())


def test_an_order_without_enough_inputs_says_so_when_it_is_staged(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            window = await _open(fixture, short=True, used=3)
            await expect(window.locator("[data-order-funding] .is-short")).to_have_count(1)
            await window.locator("[data-order-save-draft]").click()
            note = window.locator("[data-order-plan-entry-note]")
            await expect(note).to_contain_text("but you do not have enough resources")
            await expect(note).to_have_attribute("data-tone", "warn")
            await window.locator("[data-order-save-draft]").click()
            await expect(note).to_contain_text("Not staged. The queue is full")

    _run(run())


@pytest.mark.parametrize("other", (True, False))
def test_signing_the_form_only_uses_up_the_staged_order_it_shows(other, report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            page = fixture.page
            window = await _open(fixture)
            await page.evaluate("""tx => { window.asked = []; window.hive_keychain = { requestHandshake: done => done?.(),
              requestBroadcast: (account, operations, key, done) => { asked.push(operations); done({ success: true, result: { id: tx } }); } };
              window.dispatchEvent(new Event('ceres:wallet-changed')); }""", TX)
            answers = {"/api/confirm/review": {"action_id": "f" * 32, "revision": 1}, "/api/confirm/intent": {"begin_token": "b" * 32}, "/api/op-verify": {"state": "domain-confirmed"}}
            for path, body in answers.items():
                await page.route(f"**{path}*", _answer(body))
            await window.locator("[data-order-qty]").fill("90")
            await window.locator("[data-order-save-draft]").click()
            if other:
                await window.locator("[data-order-qty]").fill("180")
            sign = window.locator("[data-order-sign]")
            await expect(sign).to_be_enabled()
            await sign.click()
            await expect(window.locator("[data-order-signing]")).to_contain_text("Work order placed", timeout=20_000)
            asked = await page.evaluate("asked")
            assert len(asked) == 1 and json.loads(asked[0][0][1]["json"])["qty"] == (200 if other else 100)
            assert await page.evaluate(DRAFTS, board["player"]) == ([100] if other else [])

    _run(run())


WALLET = """mode => { window.asked = []; window.hive_keychain = { requestHandshake: done => done?.(),
  requestBroadcast: (account, operations, key, done) => { asked.push(JSON.parse(operations[0][1].json).qty);
    if (mode === 'decline') { done({ success: false, error: 'user_cancel', message: 'Request was canceled by the user.' }); return; }
    if (mode === 'silent') return;
    window.approve = () => done({ success: true, result: { id: String(asked.length).repeat(40) } });
    if (mode === 'approve') setTimeout(window.approve, 50); } };
  window.dispatchEvent(new Event('ceres:wallet-changed')); }"""
STAGE = """([player, uid, home, quantities]) => localStorage.setItem(`ceres.order-plans.v1:${player}`, JSON.stringify({ goals: [], last: {},
  drafts: quantities.map((qty, n) => ({ id: `d${n}`, deedUid: uid, kind: 'order', label: `${qty} Dreidak Bites`,
    body: { symbol: 'DREIDAK', qty, time_crystals: 0, source_region_uid: home, dest_region_uid: home } })) }))"""


async def _changes(fixture, quantities, wallet, verdict, stock=None):
    """Stage orders, open Changes and connect a simulated wallet."""
    page = fixture.page
    window = await _open(fixture, used=0, stock=stock)
    if stock and stock.pop("unread", False):
        stock["hold"] = asyncio.Event()  # Changes opens, and no stock has been read yet
    await page.evaluate(STAGE, [fixture.board["player"], UID, HOME, quantities])
    await page.evaluate(WALLET, wallet)
    answers = {"/api/confirm/review": {"action_id": "f" * 32, "revision": 1}, "/api/confirm/intent": {"begin_token": "b" * 32},
               "/api/confirm/find": {"status": "wait", "next_in_s": 5, "server_now": 1}, "/api/op-verify": verdict}
    for path, body in answers.items():
        await page.route(f"**{path}*", _answer(body))
    await page.keyboard.press("Escape")
    await fixture.module("checkout", "async m => { const { S } = await import('/static/state.js'); S.CERES_CHECKOUT_OPEN = true; m.renderCheckoutSurface(); }")
    return page.locator("#checkout-panel")


@pytest.mark.parametrize("width", (390, 1600))
def test_signing_staged_orders_shows_each_step_and_the_result(width, report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=width) as fixture:
            page = fixture.page
            if width < 700:
                await page.set_viewport_size({"width": width, "height": 844})
            panel = await _changes(fixture, [100, 200], "hold", {"state": "domain-confirmed"})
            box = panel.locator("[data-order-run]")
            await panel.locator('[data-checkout-action="sign-worksites"]').click()
            await expect(box).to_contain_text("Approve in Keychain")
            await expect(panel.locator(".hm-headr")).to_contain_text("Order 1 of 2")
            await expect(panel).not_to_contain_text("wallet", ignore_case=True)
            fits = await panel.evaluate("el => [el.getBoundingClientRect().bottom, innerHeight, el.querySelector('.sr-detail').scrollHeight - el.querySelector('.sr-detail').clientHeight]")
            assert fits[0] <= fits[1] and fits[2] <= 1  # nothing drops below the screen
            await expect(box.locator("[data-order-run-now]")).to_contain_text("100Dreidak Bites")
            await expect(box.locator(".sr-costs")).to_contain_text("1,000Grain")
            await expect(box).to_be_in_viewport()
            await page.wait_for_function("Boolean(window.approve)")
            await page.screenshot(path=tmp_path / f"sign-1-{width}.png", animations="disabled")
            # "Waiting for the game" is gone as soon as the game answers: collect what the screen showed instead of trying to catch it
            await panel.evaluate("""el => { window.shown = []; new MutationObserver(() => window.shown.push(el.textContent)).observe(el, { childList: true, subtree: true, characterData: true }); }""")
            await page.evaluate("() => { const go = window.approve; window.approve = null; go(); }")
            await expect(panel.locator(".hm-headr")).to_contain_text("Order 2 of 2")
            await page.wait_for_function("Boolean(window.approve)")
            await page.evaluate("window.approve()")
            await expect(box).to_contain_text("All 2 work orders placed")
            await expect(panel.get_by_role("link", name="View transaction")).to_have_count(1)  # of the order that is open
            await expect(panel).to_be_visible()  # the last order no longer closes the panel over its own result
            await page.screenshot(path=tmp_path / f"sign-2-{width}.png", animations="disabled")
            assert await page.evaluate("window.shown.some(text => text.includes('Waiting for the game'))")
            assert await page.evaluate("asked") == [100, 200]
            assert await page.evaluate(DRAFTS, board["player"]) == []
            await panel.get_by_role("button", name="Done").click()
            await expect(box).to_have_count(0)
            assert not fixture.errors

    _run(run())


def test_an_order_without_a_result_does_not_hold_up_the_next_one(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)
    calls = []

    def verdict():
        calls.append(1)
        return {"state": "domain-pending"}

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            page = fixture.page
            panel = await _changes(fixture, [100, 200], "approve", verdict)
            box, sign = panel.locator("[data-order-run]"), panel.locator('[data-checkout-action="sign-worksites"]')
            await sign.click()
            await expect(box).to_contain_text("0 of 2 work orders placed", timeout=110_000)
            await expect(box.locator(".sr-row em")).to_have_text(["Result open", "Result open"])
            assert await page.evaluate("asked") == [100, 200] and calls
            await page.screenshot(path=tmp_path / "no-result.png", animations="disabled")
            await panel.get_by_role("button", name="Close", exact=True).last.click()
            await panel.get_by_role("button", name="Stop checking").first.click()
            assert await page.evaluate(DRAFTS, board["player"]) == [200]

    _run(run())


def test_a_declined_order_says_so_and_the_rest_stays_staged(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            page = fixture.page
            panel = await _changes(fixture, [100, 200], "decline", {"state": "domain-confirmed"})
            box, sign = panel.locator("[data-order-run]"), panel.locator('[data-checkout-action="sign-worksites"]')
            await sign.click()
            await expect(box).to_contain_text("0 of 2 work orders placed")
            await expect(box.locator(".sr-row em")).to_have_text(["Not placed", "Not signed"])
            await panel.get_by_role("button", name="Close", exact=True).last.click()
            await expect(sign).to_be_enabled()
            await page.screenshot(path=tmp_path / "declined.png", animations="disabled")
            assert await page.evaluate("asked") == [100]
            assert await page.evaluate(DRAFTS, board["player"]) == [100, 200]

    _run(run())


# The test page is plain http, where a browser has no crypto.subtle: a stand-in that gives every input its own digest.
QUEUE_WALLET = """() => { if (!crypto.subtle) Object.defineProperty(crypto, 'subtle', { value: { digest: async (_, data) => {
    const out = new Uint8Array(32); new Uint8Array(data.buffer || data).forEach((byte, at) => { out[at % 32] = (out[at % 32] * 31 + byte + at) & 255; }); return out.buffer; } } });
  window.asked = 0; window.hive_keychain = { requestHandshake: done => done?.(), requestBroadcast: () => { throw new Error('Ceres sends itself here'); },
  requestSignTx: (account, transaction, key, done) => { asked += 1;
    setTimeout(() => done({ success: true, result: { ...transaction, signatures: ['1f'.repeat(65)] } }), 30); } };
  window.dispatchEvent(new Event('ceres:wallet-changed')); }"""


def test_a_signed_order_that_hive_does_not_take_yet_does_not_hold_up_the_next_one(report, details_by_id, tmp_path):
    """Keychain on a computer signs only; Ceres sends. Hive answering with errors used to look like an open wallet request."""
    board, details = _board(report, details_by_id)

    async def hive(route):
        if "get_dynamic_global_properties" in (route.request.post_data or ""):
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
            await route.fulfill(json={"jsonrpc": "2.0", "id": 1, "result": {"head_block_number": 100, "head_block_id": "0" * 40, "time": now}})
        else:
            await route.fulfill(status=503, body="busy")

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            page = fixture.page
            panel = await _changes(fixture, [100, 200], "approve", {"state": "domain-pending"})
            await page.route("https://api.*/**", hive)
            await page.evaluate(QUEUE_WALLET)
            box = panel.locator("[data-order-run]")
            await panel.locator('[data-checkout-action="sign-worksites"]').click()
            await expect(panel.locator(".hm-headr")).to_contain_text("Order 2 of 2", timeout=75_000)
            await expect(box.locator(".sr-row em")).to_have_text(["Result open", "Result open"], timeout=75_000)
            assert await page.evaluate("asked") == 2

    _run(run())


def test_a_late_answer_leaves_a_newer_signing_of_the_same_order_alone(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)
    answers = {"state": "domain-pending"}

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            page = fixture.page
            panel = await _changes(fixture, [100], "approve", lambda: answers)
            await panel.locator('[data-checkout-action="sign-worksites"]').click()
            await expect(panel.locator("[data-order-run]")).to_contain_text("Still checking the result", timeout=75_000)
            await page.evaluate("""player => { const name = `ceres.order-plans.v1:${player}`, plans = JSON.parse(localStorage.getItem(name));
                plans.drafts[0].submission = { operations: [['custom_json', { id: 'newer' }]], txId: 'b'.repeat(40) };
                localStorage.setItem(name, JSON.stringify(plans)); }""", board["player"])
            answers["state"] = "domain-confirmed"
            await expect(panel.locator("[data-order-run]")).to_contain_text("placed", timeout=60_000)
            saved = await page.evaluate("player => JSON.parse(localStorage.getItem(`ceres.order-plans.v1:${player}`)).drafts", board["player"])
            assert [draft["submission"]["txId"] for draft in saved] == ["b" * 40]

    _run(run())


def test_orders_that_do_not_fit_are_not_signed(report, details_by_id, tmp_path):
    """Ten equal orders were all called possible although the queue has four slots (maintainer, 2026-12-28)."""
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            panel = await _changes(fixture, [100] * 10, "approve", {"state": "domain-confirmed"})
            await expect(panel.locator("[data-order-totals]")).to_contain_text("4 of 10 orders can be signed now", timeout=30_000)
            await expect(panel.locator("[data-order-totals]")).to_contain_text("6 orders: no free queue slot.")
            await expect(panel.locator("[data-order-totals]")).to_contain_text("All together need 10,000 Grain")

    _run(run())


def test_closing_changes_ends_the_run_and_no_other_amount_is_signed(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)
    change = """player => { const key = `ceres.order-plans.v1:${player}`, saved = JSON.parse(localStorage.getItem(key));
      saved.drafts.find(d => d.id === 'd1').body.qty = 500; localStorage.setItem(key, JSON.stringify(saved)); }"""
    show = "async (m, open) => { const { S } = await import('/static/state.js'); S.CERES_CHECKOUT_OPEN = open; m.renderCheckoutSurface(); }"

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            page = fixture.page
            panel = await _changes(fixture, [100, 200], "hold", {"state": "domain-confirmed"})
            await panel.locator('[data-checkout-action="sign-worksites"]').click()
            await page.wait_for_function("Boolean(window.approve)")
            await fixture.module("checkout", show, False)
            await page.evaluate(change, board["player"])
            await fixture.module("checkout", show, True)
            await page.evaluate("window.approve()")
            await expect(panel.locator("[data-order-run] h3").first).to_have_text("1 of 2 work orders placed")
            assert await page.evaluate("asked") == [100]

    _run(run())


@pytest.mark.parametrize("checked", (False, True))
def test_orders_that_share_a_resource_are_counted_together_right_before_signing(checked, report, details_by_id, tmp_path):
    """Two orders needed the same input and both looked possible; the second one failed after the first was signed (maintainer, 2026-12-28)."""
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            page, stock = fixture.page, {"have": 2500, "unread": not checked}
            panel = await _changes(fixture, [100, 200], "approve", {"state": "domain-confirmed"}, stock)
            if checked:  # both are possible, then the stock is used elsewhere
                await expect(panel.locator("[data-order-totals]")).to_contain_text("2 of 2 orders can be signed now", timeout=30_000)
                await page.wait_for_timeout(3_100)
            stock["have"] = 1500
            await panel.locator('[data-checkout-action="sign-worksites"]').click()
            if not checked:
                stock["hold"].set()  # only now: with the stock read before the click, Ceres rightly offers one order
            box = panel.locator("[data-order-run]")
            await expect(box).to_contain_text("1 of 2 work orders placed", timeout=20_000)
            await expect(box).to_contain_text("The orders before this one use up the stock: 1,000 Grain needed, 500 left. The order stays staged.")
            assert await page.evaluate("asked") == [100]
            assert await page.evaluate(DRAFTS, board["player"]) == [200]
            await page.screenshot(path=tmp_path / "shared-stock.png", animations="disabled")
            assert not fixture.errors

    _run(run())


def test_changes_shows_which_orders_do_not_fit_the_shared_stock(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            panel = await _changes(fixture, [100, 200], "approve", {"state": "domain-confirmed"}, {"have": 1500})
            totals = panel.locator("[data-order-totals]")
            await expect(totals).to_contain_text("1 of 2 orders can be signed now", timeout=30_000)
            await expect(totals).to_contain_text("All together need 2,000 Grain")
            await expect(panel).to_contain_text("Not enough resources left")

    _run(run())


def test_an_order_that_runs_short_during_the_run_names_the_missing_input(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            stock = {"have": 2500}
            panel = await _changes(fixture, [100, 200], "hold", {"state": "domain-confirmed"}, stock)
            await panel.locator('[data-checkout-action="sign-worksites"]').click()
            await fixture.page.wait_for_function("Boolean(window.approve)", timeout=20_000)
            stock["have"] = 500
            await fixture.page.evaluate("window.approve()")
            await expect(panel.locator("[data-order-run]")).to_contain_text("Not enough in stock: 1,000 Grain needed, 500 left. The order stays staged.", timeout=20_000)
            assert await fixture.page.evaluate("asked") == [100]

    _run(run())


def test_a_staged_order_outside_the_run_does_not_block_one_that_fits(report, details_by_id, tmp_path):
    """Sign was offered for the small order only. More stock arrives before the click: the small one must still be signed."""
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            page, stock = fixture.page, {"have": 600, "needs": {200: 500}}
            panel = await _changes(fixture, [100, 200], "approve", {"state": "domain-confirmed"}, stock)
            await expect(panel.locator("[data-order-totals]")).to_contain_text("1 of 2 orders can be signed now", timeout=30_000)
            await page.wait_for_timeout(3_100)
            stock["have"] = 1200
            await panel.locator('[data-checkout-action="sign-worksites"]').click()
            await expect(panel.locator("[data-order-run]")).to_contain_text("Work order placed", timeout=20_000)
            assert await page.evaluate("asked") == [200]
            assert await page.evaluate(DRAFTS, board["player"]) == [100]

    _run(run())


def test_closing_changes_during_the_joint_check_signs_nothing(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1600) as fixture:
            page, stock = fixture.page, {"have": 5000}
            panel = await _changes(fixture, [100, 200, 300, 400, 500], "approve", {"state": "domain-confirmed"}, stock)
            await expect(panel.locator("[data-order-totals]")).to_contain_text("of 5 orders can be signed now", timeout=30_000)
            await expect(panel.locator("[data-order-totals]")).not_to_contain_text("not checked yet", timeout=30_000)
            await page.wait_for_timeout(3_100)
            stock["hold"] = asyncio.Event()
            await panel.locator('[data-checkout-action="sign-worksites"]').click()
            await expect(panel.locator("[data-order-run]")).to_contain_text("Checking the order")
            await page.wait_for_timeout(500)
            await fixture.module("order-plans", "m => m.stopOrderRun()")
            stock["hold"].set()
            await expect(page.get_by_text("Stopped because Changes was closed")).not_to_have_count(0, timeout=10_000)
            await expect(page.get_by_text("4 not signed")).not_to_have_count(0)
            assert stock["reads"] <= 3  # no further order is read after closing
            assert await page.evaluate("asked") == []

    _run(run())
