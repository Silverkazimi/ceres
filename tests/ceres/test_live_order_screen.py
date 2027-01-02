"""Browser: a whole work order through the New work order screen, with simulated game answers and a simulated wallet."""
import asyncio
import json
import re

import pytest
from playwright.async_api import expect

from .test_live_plot_reveal import _browser, _payload, _run, _shared_chromium  # noqa: F401 (the last one closes the shared browser)

HOME, OTHER = "PR-BRL-41", "PR-LOP-65"
TX = "a" * 40
INPUTS = [{"type": "LR", "symbol": "WOOD", "qty": 1}, {"type": "LR", "symbol": "TIN", "qty": 10}]
COSTS = [{"symbol": "WOOD", "qty": 1}, {"symbol": "TIN", "qty": 10}, {"symbol": "PIE", "qty": 5}]


def _offer(plot_id, **values):
    return {"plot_id": plot_id, "queued": 0, "queue_size": 4, "hours": 3, "finish": "2099-01-01T10:00:00Z", "food_saved": 0, **values}


def _rental(plot_id, owner, rent_int, **values):
    return _offer(plot_id, owner=owner, plot=f"65-1-{plot_id}", region=OTHER, region_name="Prosperity Basin", territory="Land of Prosperity",
                  terrain="Swamp", level=2, rent_int=rent_int, rentable=True, start="2099-01-01T07:00:00Z", unit_costs=COSTS, **values)


async def _open(fixture, *, own=True, again=None, start=True):
    from ceres.work_order_market import catalogue
    from fides_land.ops import place_work_order_op

    page = fixture.page
    seen = {"previews": [], "wallet": []}
    fixture.release("scene", "detail", "portrait", "upgrade")

    def answer(path, make):
        async def fulfil(route):
            await route.fulfill(json=make(route.request.post_data_json if route.request.method == "POST" else None))
        return page.route(f"**{path}*", fulfil)

    def preview(body):
        seen["previews"].append(body)
        account = fixture.board["player"]
        renting = {"max_rent_int": 25, "max_end_date": "2099-01-01T10:15:00.000Z"} if "action" not in body else {}
        op = place_work_order_op(account=account, app="ceres/1.0.0", plot_id=body.get("plot_id", 1), symbol=body["symbol"], qty=body["qty"],
                                 source_region_uid=body["source_region_uid"], dest_region_uid=body["dest_region_uid"], **renting)
        operation = ["custom_json", {"id": op.operation_id, "required_auths": op.required_auths, "required_posting_auths": op.required_posting_auths,
                                     "json": json.dumps(op.json_payload)}]
        return {"order_ready": True, "key_tier": "Active", "account": account, "work_order_app": "ceres/1.0.0",
                "chunks": [{"operations": [operation]}], "signing_enabled": True, "max_rent_int": 25, "max_end_date": "2099-01-01T10:15:00Z",
                "building": {"finish": "2099-01-01T10:00:00Z", "rent_int": 25},
                "order_funding": [{"symbol": row["symbol"], "source": "region", "required": row["qty"] * body["qty"], "available": 5000, "shortfall": 0} for row in COSTS]}

    offers = [_offer(int(fixture.board["plots"][0]["plot_id"]))] if own else []
    await answer("/api/work-orders/catalogue", lambda _: {"products": catalogue()})
    await answer("/api/work-orders/stock", lambda _: {"stock": {HOME: {"WOOD": 5000, "TIN": 5000, "PIE": 5000}, OTHER: {"WOOD": 9}}})
    await answer("/api/work-orders/buildings", lambda _: {
        "buildings": offers, "rentals": [_rental(1000 + n, f"owner{n:02}", 25 + n) for n in range(29)] + [_rental(1999, "saver", 25, food_saved=20)],
        "stock": {HOME: {"WOOD": 5000, "TIN": 5000, "PIE": 5000}}, "listed": {"rows": 30, "total": 30}})
    await answer("/api/work-orders/rental-preview", preview)
    await answer("/building-preview", preview)
    await answer("/work-orders", lambda _: {"orders": []})
    if start:
        await page.evaluate("again => import('/static/order-screen.js').then(module => { module.openOrderScreen(again); })", again)
    return page.locator("#order-screen-overlay"), seen


def _board(report, details_by_id):
    from ceres.land199_buildings import building_projection

    board, details = _payload(report, details_by_id)
    foundry = building_projection("Foundry", 2, "Swamp", [])
    for index, plot in enumerate(board["plots"]):
        region = HOME if index % 2 == 0 else OTHER
        place = {"region": region, "region_name": "Broken Lands East" if region == HOME else "Prosperity Basin",
                 "territory": "Broken Lands" if region == HOME else "Land of Prosperity"}
        extra = {"building": foundry, "terrain": "Swamp", "is_construction": False} if index == 0 else {"building": None}
        plot.update(**place, **extra, plot_id=index + 1)
        details[plot["deed_uid"]].update(**place, **extra, plot_id=index + 1)
    return board, details


FITS = """() => { const screen = document.getElementById('order-screen-overlay'), main = screen.querySelector('.os-main'); const problems = [];
  const drawer = screen.querySelector('.wallet-drawer'); if (drawer) drawer.style.display = 'none';
  if (screen.getBoundingClientRect().width !== innerWidth || screen.getBoundingClientRect().height !== innerHeight) problems.push('the screen does not cover the window');
  if (main.scrollHeight > main.clientHeight + 1) problems.push(`scrolls ${main.scrollHeight} > ${main.clientHeight}`);
  const table = screen.querySelector('.os-table'), next = table?.nextElementSibling;
  if (next && table.querySelector('table').getBoundingClientRect().bottom > next.getBoundingClientRect().top + 1) problems.push('the list covers what stands below it');
  for (const item of screen.querySelectorAll('*')) { if (item.closest('.sr-only, select, .wallet-drawer')) continue; const box = item.getBoundingClientRect(); if (!box.width) continue;
    if (box.right > innerWidth + 1 || box.bottom > innerHeight + 1) problems.push(`outside: ${item.className || item.tagName}`);
    if (parseFloat(getComputedStyle(item).fontSize) < 16 && [...item.childNodes].some(node => node.nodeType === 3 && node.textContent.trim())) problems.push(`small text: ${item.textContent.trim()}`); }
  if (drawer) drawer.style.display = ''; return problems.slice(0, 5); }"""


@pytest.mark.parametrize("size", [(1366, 650), (1920, 950)])
def test_every_step_fits_the_window_and_leads_to_the_right_order(size, report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=size[0], login=False) as fixture:
            page = fixture.page
            await page.set_viewport_size({"width": size[0], "height": size[1]})
            screen, seen = await _open(fixture)
            title = screen.locator("#order-screen-title")

            async def step(text):
                await expect(title).to_have_text(text)
                assert await page.evaluate(FITS) == [], text

            await expect(screen.locator("[data-os-card]")).to_have_count(14)
            await step("1. Select item to produce")
            await title.focus()
            await page.keyboard.press("Shift+Tab")
            assert await page.evaluate("document.getElementById('order-screen-overlay').contains(document.activeElement)"), "focus stays in the screen"
            text = screen.locator("[data-os-text]")
            await expect(text).to_have_text("Click the item you want.")
            await screen.locator(".csel-trigger").nth(0).click()
            await screen.locator(".csel-option", has_text="Blueprints").click()
            await page.keyboard.press("Escape")
            await expect(screen.locator("[data-os-card]")).to_have_count(8)
            await expect(text).to_contain_text("You choose the blueprint level (I to V) on the next screen.")
            art = await screen.locator("[data-os-card] img").evaluate_all("images => images.map(image => image.getAttribute('src'))")
            assert len(art) == 8 and all("/buildings/" in src and "lvl" not in src for src in art), "no card shows a level before one is chosen"
            await expect(screen.locator('[data-os-card="Mill"]')).to_contain_text("Makes elemental foods")
            assert "undefined" not in await screen.locator(".os-items").inner_text()
            await step("1. Select item to produce")
            await screen.locator(".csel-trigger").nth(0).click()
            await screen.locator(".csel-option", has_text="Blueprints").click()
            await page.keyboard.press("Escape")
            await expect(text).to_have_text("Click the item you want.")
            await screen.locator(".csel-trigger").nth(1).click()
            await screen.locator(".csel-option", has_text="Metal Bars").click()
            await page.keyboard.press("Escape")
            await expect(screen).to_be_visible()
            await expect(screen.locator("[data-os-card]")).to_have_count(5)
            await screen.locator('[data-os-card="TBAR"]').click()

            await expect(screen.locator("tbody tr")).to_have_count(2)
            await step("2. Resource origins")
            await expect(screen.locator("tbody tr").nth(1)).to_contain_text("Inputs missing")
            await expect(screen.locator("[data-os-text]")).to_contain_text("Each costs 1 Wood, 10 Tin and 5 food.")
            await expect(screen.locator("tbody tr").first.locator("td.is-number .is-good")).to_have_text(["5,000", "5,000", "450"])
            await screen.locator("[data-os-source]").click()

            await screen.locator('[data-os="quantity"]').fill("1000")
            costs = screen.locator(".os-costs tbody tr")
            await expect(costs.nth(1)).to_contain_text("11,120")  # 1,112 bars, so that 1,000 arrive after the tax
            await expect(costs.nth(1).locator(".is-missing")).to_have_text("5,000")
            await expect(costs.nth(0).locator(".is-good")).to_have_text("5,000")
            await expect(costs.nth(2)).to_contain_text("Pie")
            await expect(screen.locator("[data-os-shortage]")).to_contain_text("Not enough Tin")
            await expect(screen.locator('[data-os-action="quantity"]')).to_be_disabled()
            await screen.locator('[data-os="quantity"]').fill("100")
            await expect(screen.locator(".os-costs")).to_contain_text("Needed for 112")
            await expect(screen.locator("[data-os-yield]")).to_contain_text("100.80")
            await step("3. Quantity")
            await screen.locator('[data-os="net"]').uncheck()
            # The box changes what the number means, never the size of the order.
            await expect(screen.locator('[data-os="quantity"]')).to_have_value("112")
            await expect(screen.locator("[data-os-yield]")).to_contain_text("100.80")
            await screen.locator('[data-os="net"]').check()
            await expect(screen.locator('[data-os="quantity"]')).to_have_value("100.8")
            await screen.locator('[data-os="quantity"]').fill("100")
            await screen.locator('[data-os="quantity"]').focus()
            await page.keyboard.press("Enter")

            await expect(screen.locator("tbody tr").first).to_contain_text("Yours")
            await step("4. Select a Foundry")
            await expect(screen.locator("th")).to_have_count(8)
            await expect(screen.locator("tbody tr").first.locator(".is-good", has_text="560")).to_have_count(1)  # the food, with 5,000 in stock
            await expect(screen.locator("tbody tr", has_text="saver")).to_contain_text("−20% food")
            assert await screen.locator("tbody", has_text="food").locator("tr", has_text="food").count() == 1
            await screen.locator('[data-os="othersOnly"]').check()
            await expect(screen.locator("tbody", has_text="Yours")).to_have_count(0)
            await screen.locator('[data-os="othersOnly"]').uncheck()
            await screen.locator("[data-os-own]").click()

            await step("5. Deliver to")
            await expect(screen.locator("tbody tr").first).to_contain_text("No fee, you save 5%")
            await expect(screen.locator("[data-os-dest]").first).to_be_focused()
            await expect(screen.locator("tbody tr").nth(1)).to_contain_text("100.30")  # 118 bars: transport raises the order, not what arrives
            await screen.locator("[data-os-dest]").nth(1).click()

            await expect(screen.locator("tbody tr")).to_have_count(3)
            await step("6. Check and sign")
            assert seen["previews"] == [{"action": "place", "symbol": "TBAR", "qty": 118, "source_region_uid": HOME, "dest_region_uid": OTHER}]
            await expect(screen.locator('[data-os-action="sign"]')).to_be_disabled()  # no wallet is connected

            # Another action that is still being checked must not close the login; an open work order must warn.
            begin = """async ([player, id]) => (await import('/static/shared-confirmer.js')).beginAttempt(player,
              [['custom_json', { id, json: '{"symbol":"TBAR","qty":5}', required_auths: [player], required_posting_auths: [] }]])"""
            await screen.locator("[data-login-open]").click()
            login = page.locator(".login-dialog")
            await expect(login).to_be_visible()
            await page.evaluate(begin, [board["player"], "sm_stake_assets"])
            await expect(login).to_be_visible()
            await login.locator('[data-login="close"]').click()
            await page.evaluate(begin, [board["player"], "sm_place_work_order"])
            await expect(screen.locator(".os-sign")).to_contain_text("Your last order (5 Tin Bars) is not confirmed yet.")
            await expect(screen.locator('[data-os-action="sign"]')).to_have_count(0)
            await step("6. Check and sign")
            await screen.locator('[data-os-action="order-again"]').click()
            await expect(screen.locator('[data-os-action="sign"]')).to_have_count(1)
            await screen.locator('[data-os-action="back"]').click()
            await step("5. Deliver to")
            await page.keyboard.press("Escape")
            await expect(screen).to_be_hidden()
            assert not fixture.errors

    _run(run())


def test_a_rented_order_is_checked_again_signed_once_and_confirmed(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1536) as fixture:
            page = fixture.page
            screen, seen = await _open(fixture, own=False)
            # The fixture page runs on HTTP, where browsers leave out Web Locks and randomUUID. Production runs on HTTPS.
            await page.evaluate("""() => { let id = 0;
              Object.defineProperty(navigator, 'locks', { value: { request: async (name, options, run) => (run || options)() } });
              crypto.randomUUID ||= () => `e7dbb69a-dd62-4206-8d86-${String(++id).padStart(12, '0')}`; }""")
            await page.evaluate("""tx => { window.asked = []; window.hive_keychain = { requestHandshake: done => done?.(),
              requestBroadcast: (account, operations, key, done) => { asked.push([account, operations, key]); done({ success: true, result: { id: tx } }); } };
              window.dispatchEvent(new Event('ceres:wallet-changed')); }""", TX)
            confirmation = {"/api/confirm/review": {"action_id": "f" * 32, "revision": 1}, "/api/confirm/intent": {"begin_token": "b" * 32},
                            "/api/op-verify": {"state": "domain-confirmed"}}

            async def confirm(route):
                await route.fulfill(json=next(body for path, body in confirmation.items() if path in route.request.url))
            for path in confirmation:
                await page.route(f"**{path}*", confirm)
            await screen.locator('[data-os-action="page-next"]').click()
            await screen.locator('[data-os-card="TBAR"]').click()
            await screen.locator("[data-os-source]").click()
            await screen.locator('[data-os="quantity"]').fill("100")
            await page.keyboard.press("Enter")
            await screen.locator('[data-os-action="page-next"]').click()
            chosen = int(await screen.locator("[data-os-rent]").nth(1).get_attribute("data-os-rent"))
            assert chosen not in (1000, 1999), "not simply the first offer"
            await screen.locator("[data-os-rent]").nth(1).click()
            await screen.locator("[data-os-dest]").first.click()
            await expect(screen.locator(".os-sum")).to_contain_text("Rental fee 2.5%")
            sign = screen.locator('[data-os-action="sign"]')
            await expect(sign).to_be_enabled()
            await sign.click()
            box = screen.locator(".os-outcome")
            await expect(box.get_by_role("heading")).to_have_text("Work order placed", timeout=20000)
            await expect(box).to_have_attribute("data-tone", "good")
            await expect(box).to_contain_text("102.38 Tin Bars")
            await expect(box.get_by_role("link", name="View transaction")).to_have_attribute("href", f"https://hivehub.dev/tx/{TX}")
            await expect(screen.locator(".os-table, .os-sum")).to_have_count(0)  # nothing else competes with the result
            await expect(box.locator(".os-steps .is-done")).to_have_count(3)
            assert await page.evaluate(FITS) == []
            asked = await page.evaluate("asked")
            assert len(asked) == 1 and asked[0][2] == "Active" and asked[0][1][0][1]["id"] == "sm_place_work_order"
            order = json.loads(asked[0][1][0][1]["json"])
            assert {key: order[key] for key in ("plot_id", "symbol", "qty", "source_region_uid", "dest_region_uid", "max_rent_int", "max_end_date")} == {
                "plot_id": chosen, "symbol": "TBAR", "qty": 117, "source_region_uid": HOME, "dest_region_uid": OTHER,
                "max_rent_int": 25, "max_end_date": "2099-01-01T10:15:00.000Z"}
            assert "max_rent_int" not in seen["previews"][0] and seen["previews"][1]["max_rent_int"] == 25
            await box.get_by_role("button", name="Done").click()
            await expect(screen).to_be_hidden()
            assert not fixture.errors

    _run(run())


def test_the_same_rented_order_opens_on_the_last_step(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)
    order = {"symbol": "TBAR", "qty": 117, "dest_region_uid": OTHER, "rental": {"owner": "player0017", "plot": "65-1-1005", "fee_percent": 2}}

    async def run():
        async with _browser(board, details, tmp_path, width=1366) as fixture:
            page = fixture.page
            await page.set_viewport_size({"width": 1366, "height": 650})
            screen, seen = await _open(fixture, own=False, again={**order, "plotId": 1005})
            title = screen.locator("#order-screen-title")
            await expect(screen.locator(".os-sum")).to_contain_text("Rental fee 2.5%", timeout=20000)
            await expect(title).to_have_text("6. Check and sign")
            await expect(screen.locator("[data-os-text]")).to_contain_text("The fee is now 2.5%. For your last order it was 2%.")
            assert [{key: body[key] for key in ("plot_id", "symbol", "qty", "source_region_uid", "dest_region_uid")} for body in seen["previews"]] == [
                {"plot_id": 1005, "symbol": "TBAR", "qty": 117, "source_region_uid": HOME, "dest_region_uid": OTHER}], "the same size and delivery"
            assert await page.evaluate(FITS) == []
            await screen.locator('[data-os-action="back"]').click()
            await expect(title).to_have_text("5. Deliver to")
            await screen.locator('[data-os-action="back"]').click()
            await expect(title).to_have_text("4. Select a Foundry")
            await screen.locator('[data-os-action="back"]').click()
            # "Set minimum net amount" is preselected here too: 117 minus 10% tax and 2.5% rental fee.
            await expect(title).to_have_text("3. Quantity")
            await expect(screen.locator('[data-os="net"]')).to_be_checked()
            assert float(await screen.locator('[data-os="quantity"]').input_value()) == pytest.approx(102.37)
            await page.screenshot(path=tmp_path / "repeat-quantity.png", animations="disabled")
            # Leaving the box empty counts for this order only; the next one starts with it again.
            await screen.locator('[data-os="net"]').uncheck()
            await page.keyboard.press("Escape")
            await page.evaluate("localStorage.setItem('ceres.order-screen.v4', JSON.stringify({net: false}))")

            # A building that is gone leads to the list with the reason; nothing else is chosen for the player.
            await page.evaluate("again => import('/static/order-screen.js').then(module => { module.openOrderScreen(again); })", {**order, "plotId": 4711})
            await expect(title).to_have_text("4. Select a Foundry")
            await expect(screen.locator("[data-os-text]")).to_contain_text("cannot take this order now.")
            await expect(screen.locator("[data-os-rent]").first).to_be_visible()
            assert len(seen["previews"]) == 1 and await page.evaluate(FITS) == []

            # While nothing is chosen yet there is no step to go back to, also after a failed read.
            await page.keyboard.press("Escape")
            await page.route("**/api/work-orders/buildings*", lambda route: route.fulfill(status=502, json={}))
            await page.evaluate("again => import('/static/order-screen.js').then(module => { module.openOrderScreen(again); })", {**order, "plotId": 1005})
            await expect(screen.locator('[data-os-action="load-again"]')).to_be_visible()
            assert await screen.locator('[data-os-action="back"]').count() == 0
            assert not fixture.errors

    _run(run())


def test_harvest_changes_to_the_order_screen_without_showing_the_board(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1366) as fixture:
            page = fixture.page
            await _open(fixture, start=False)
            await page.route(re.compile(r"/api/work-orders(?:\?|$)"), lambda route: route.fulfill(json={"orders": []}))
            await page.route("**/api/work-orders/ready*", lambda route: route.fulfill(json={"orders": []}))
            await page.evaluate("document.documentElement.dataset.land199 = 'true'")
            await page.evaluate("import('/static/harvest-modal.js').then(module => { module.openHarvestModal({ workOrders: true }); })")
            await page.locator('[data-hm="new-order"]').wait_for(state="visible")
            await page.wait_for_load_state("networkidle")
            frames = await page.evaluate("""() => new Promise(done => {
                const seen = [];
                const look = () => {
                    const order = document.getElementById('order-screen-overlay'), harvest = document.getElementById('harvest-modal-overlay');
                    seen.push(!order.hidden ? (order.querySelector('.os-item') && getComputedStyle(order.querySelector('.os-head')).display === 'grid' ? 'items' : 'unfinished') : !harvest.hidden ? 'harvest' : 'board');
                    if (seen.length < 30) requestAnimationFrame(look); else done(seen);
                };
                requestAnimationFrame(look);
                document.querySelector('[data-hm="new-order"]').click();
            })""")
            assert set(frames) <= {"harvest", "items"} and frames[-1] == "items", frames
            assert not fixture.errors

    _run(run())


# Stands in for the HiveAuth worker, so no test ever contacts the relay.
FAKE_WORKER = """() => { Object.defineProperty(window, 'isSecureContext', { value: true }); crypto.randomUUID ||= () => String(Math.random()); if (!crypto.subtle) Object.defineProperty(crypto, 'subtle', { value: { digest: async () => new ArrayBuffer(32) } }); window.asked = []; window.Worker = class { constructor() { window.phone = this; } terminate() {}
  postMessage(message) { window.asked.push(message); if (message.action !== 'connect') return;
    const svg = '<svg viewBox="0 0 21 21"><rect width="21" height="21" fill="#fff"/><path d="M2 2h7v7h-7zM12 2h7v7h-7zM2 12h7v7h-7zM12 12h3v3h-3zM16 16h3v3h-3z"/></svg>';
    setTimeout(() => this.onmessage({ data: { id: message.id, type: 'auth-wait', link: 'has://auth_req/code' + window.asked.length, svg } }), 20); }
  say(data) { this.onmessage({ data: { id: window.asked.at(-1).id, ...data } }); } }; }"""


async def _login_by_phone(page, screen):
    """The one login over the open window, up to its QR code. The server and the phone are simulated."""
    account = (await page.evaluate("import('/static/wallet.js').then(module => module.walletAccount())"))
    await page.route("**/api/auth/challenge*", lambda route: route.fulfill(json={"challenge_id": "c" * 32, "message": "login text", "expires_in": 300}))
    await page.route("**/api/auth/verify*", lambda route: route.fulfill(json={"account": account, "idle_seconds": 3600, "max_seconds": 7200}))
    await screen.locator("[data-login-open]").first.click()
    await page.locator('.login-box [data-login="hiveauth"]').click()
    await expect(page.locator(".login-box .login-qr svg")).to_be_visible()


OPENS = 20_000   # ms: opening and logging in take several simulated reads in a row, over 5 seconds on a busy computer
CONNECTED = """() => { const expire = Date.now() + 3600000, account = window.asked.at(-1).account;
  window.phone.say({ type: 'connected', account, expire, signature: 'a'.repeat(130), credentials: { account, username: account, token: 't', key: 'k', expire } }); }"""


@pytest.mark.parametrize("size", [(1366, 650), (412, 915)])
def test_the_sign_button_says_why_it_waits_and_a_failed_scan_gets_a_new_code(size, report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)
    order = {"symbol": "TBAR", "qty": 117, "dest_region_uid": OTHER, "rental": {"owner": "player0017", "plot": "65-1-1005", "fee_percent": 2}}

    async def run():
        async with _browser(board, details, tmp_path, width=size[0], login=False) as fixture:
            page = fixture.page
            await page.set_viewport_size({"width": size[0], "height": size[1]})
            await page.evaluate(FAKE_WORKER)
            screen, _ = await _open(fixture, own=False, start=False)
            checked = asyncio.Event()

            async def slowly(route):
                await checked.wait()
                await route.fallback()
            await page.route("**/api/work-orders/rental-preview*", slowly)
            await page.evaluate("again => import('/static/order-screen.js').then(module => { module.openOrderScreen(again); })", {**order, "plotId": 1005})
            sign = screen.locator('[data-os-action="sign"]')
            await expect(sign).to_have_text("Checking…", timeout=OPENS)
            await expect(sign).to_be_disabled()
            await page.screenshot(path=tmp_path / f"sign-checking-{size[0]}.png", animations="disabled")
            checked.set()
            await expect(sign).to_have_text("Log in first")
            await page.screenshot(path=tmp_path / f"sign-no-wallet-{size[0]}.png", animations="disabled")

            await _login_by_phone(page, screen)
            hint, code = page.locator(".login-box .wallet-scan-hint"), page.locator(".login-box .login-qr")
            await expect(hint).to_contain_text("Unlock the Keychain app before you scan.")
            await expect(code).to_be_visible()
            await page.wait_for_timeout(400)
            await page.screenshot(path=tmp_path / f"scan-first-{size[0]}.png", animations="disabled")
            await page.evaluate("window.phone.say({ type: 'connect-failed', reason: 'refused' })")
            await expect(page.locator(".login-box .login-note")).to_contain_text("Not connected yet")
            assert await page.evaluate("window.asked.filter(message => message.action === 'connect').length") == 2
            await page.wait_for_timeout(400)
            await page.screenshot(path=tmp_path / f"scan-again-{size[0]}.png", animations="disabled")
            outside = await page.evaluate("""() => [...document.querySelectorAll('.login-dialog, .login-note, .login-qr')].map(item => item.getBoundingClientRect())
              .filter(box => box.width && (box.left < 0 || box.right > innerWidth || box.top < 0 || box.bottom > innerHeight)).length""")
            assert outside == 0, "the code or its text is outside the window"

            await page.evaluate(CONNECTED)
            await expect(sign).to_have_text("Sign work order")
            await expect(sign).to_be_enabled()
            await page.screenshot(path=tmp_path / f"sign-ready-{size[0]}.png", animations="disabled")
            assert not fixture.errors

    _run(run())


LOCKS = """() => { let id = 0; Object.defineProperty(navigator, 'locks', { value: { request: async (name, options, run) => (run || options)() } });
  crypto.randomUUID ||= () => `e7dbb69a-dd62-4206-8d86-${String(++id).padStart(12, '0')}`; }"""
WALLET = """() => { window.hive_keychain = { requestHandshake: done => done?.(), requestBroadcast: (account, operations, key, done) => { window.answer = done; } };
  window.dispatchEvent(new Event('ceres:wallet-changed')); }"""


@pytest.mark.parametrize("size", [(1366, 650), (412, 915)])
def test_the_buildings_own_order_screen_follows_an_order_from_the_click_to_the_result(size, report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)
    plot = board["plots"][0]
    plot["building"]["order_recipes"] = {"TBAR": {"inputs": INPUTS, "food_symbol": "PIE", "food_required": 5, "pp_required": 10}}
    details[plot["deed_uid"]]["building"] = plot["building"]

    async def run():
        async with _browser(board, details, tmp_path, width=size[0]) as fixture:
            page = fixture.page
            await page.set_viewport_size({"width": size[0], "height": size[1]})
            await _open(fixture, start=False)
            await page.evaluate(LOCKS)
            await page.evaluate(WALLET)
            queue_read, game = asyncio.Event(), {"state": "pending"}

            async def queue(route):
                await queue_read.wait()
                await route.fulfill(json={"orders": []})

            async def confirm(route):
                url = route.request.url
                await route.fulfill(json={"action_id": "f" * 32, "revision": 1} if "/review" in url else {"begin_token": "b" * 32} if "/intent" in url else game)
            await page.route(f"**/api/plots/{plot['deed_uid']}/work-orders*", queue)
            for path in ("/api/confirm/review", "/api/confirm/intent", "/api/op-verify"):
                await page.route(f"**{path}*", confirm)
            again = {"symbol": "TBAR", "qty": 100, "source_region_uid": HOME, "dest_region_uid": HOME}
            await page.evaluate("""([uid, body]) => { Promise.all([import('/static/board.js'), import('/static/worksite.js')])
              .then(([{ BOARD }, { openRepeatWorkOrder }]) => openRepeatWorkOrder(BOARD.plots.find(plot => plot.deed_uid === uid), body)); }""", [plot["deed_uid"], again])
            screen = page.locator("#worksite-modal-overlay")
            sign, box = screen.locator("[data-order-sign]"), screen.locator(".os-outcome")
            title, now = box.get_by_role("heading"), box.locator('.os-steps [aria-current="step"]')

            async def picture(name):
                await page.wait_for_timeout(250)
                await page.screenshot(path=tmp_path / f"own-{name}-{size[0]}.png", animations="disabled")
                assert await box.count() == 0 or await box.evaluate("box => { const r = box.getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth && box.scrollWidth <= box.clientWidth + 1; }")

            await expect(sign).to_have_text("Checking…")
            await expect(sign).to_be_disabled()
            await picture("checking")
            queue_read.set()
            await expect(sign).to_be_enabled()
            await expect(sign).to_contain_text("Sign with")

            # The wallet says no: red at "Approve", and the way back leads to the filled-in order.
            await sign.click()
            await expect(title).to_have_text("Approve the order in your wallet")
            await expect(now).to_contain_text("Approve")
            await expect(box).to_have_attribute("data-tone", "wait")
            await expect(screen.locator(".hm-foot")).to_be_hidden()
            await picture("approve")
            await page.wait_for_function("Boolean(window.answer)")
            await page.evaluate("window.answer({ success: false, error: 'user_cancel', message: 'Request was canceled by the user.' })")
            await expect(title).to_have_text("The order was not sent")
            await expect(box).to_have_attribute("data-tone", "bad")
            await expect(now).to_contain_text("Approve")
            await picture("declined")
            await box.get_by_role("button", name="Back to the order").click()
            await expect(box).to_have_count(0)
            await expect(sign).to_be_enabled()

            # The wallet says yes, the game answers later: amber at "Game confirms", then green all the way.
            await page.evaluate("window.answer = null")
            await sign.click()
            await expect(title).to_have_text("Approve the order in your wallet")
            await page.wait_for_function("Boolean(window.answer)")
            await page.evaluate("tx => window.answer({ success: true, result: { id: tx } })", TX)
            await expect(title).to_have_text("Order sent. Waiting for the game…")
            await expect(now).to_contain_text("Game confirms")
            await picture("game")
            game["state"] = "domain-confirmed"
            await expect(title).to_have_text("Work order placed", timeout=20000)
            await expect(box).to_have_attribute("data-tone", "good")
            await expect(box.locator(".os-steps .is-done")).to_have_count(3)
            await expect(box.get_by_role("link", name="View transaction")).to_be_visible()
            await picture("placed")
            await box.get_by_role("button", name="Done").click()
            await expect(screen).to_be_hidden()
            assert not fixture.errors

    _run(run())


@pytest.mark.parametrize("size", [(1366, 650), (412, 915)])
@pytest.mark.parametrize("window", ["full", "own"])
def test_an_order_signed_on_the_phone_says_what_happens_and_shows_the_wallet_box(window, size, report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)
    plot = board["plots"][0]
    plot["building"]["order_recipes"] = {"TBAR": {"inputs": INPUTS, "food_symbol": "PIE", "food_required": 5, "pp_required": 10}}
    details[plot["deed_uid"]]["building"] = plot["building"]

    async def run():
        async with _browser(board, details, tmp_path, width=size[0], login=False) as fixture:
            page = fixture.page
            await page.set_viewport_size({"width": size[0], "height": size[1]})
            await page.evaluate(LOCKS)
            await page.evaluate(FAKE_WORKER)
            await _open(fixture, own=window == "own", start=False)

            async def queue(route):
                await route.fulfill(json={"orders": []})

            async def confirm(route):
                await route.fulfill(json={"action_id": "f" * 32, "revision": 1} if "/review" in route.request.url else {"begin_token": "b" * 32})
            await page.route(f"**/api/plots/{plot['deed_uid']}/work-orders*", queue)
            for path in ("/api/confirm/review", "/api/confirm/intent"):
                await page.route(f"**{path}*", confirm)
            if window == "own":
                await page.evaluate("""([uid, body]) => { Promise.all([import('/static/board.js'), import('/static/worksite.js')])
                  .then(([{ BOARD }, { openRepeatWorkOrder }]) => openRepeatWorkOrder(BOARD.plots.find(plot => plot.deed_uid === uid), body)); }""",
                  [plot["deed_uid"], {"symbol": "TBAR", "qty": 100, "source_region_uid": HOME, "dest_region_uid": HOME}])
                screen = page.locator("#worksite-modal-overlay")
                sign = screen.locator("[data-order-sign]")
            else:
                await page.evaluate("again => import('/static/order-screen.js').then(module => { module.openOrderScreen(again); })",
                    {"symbol": "TBAR", "qty": 117, "dest_region_uid": OTHER, "rental": {"owner": "player0017", "plot": "65-1-1005", "fee_percent": 2}, "plotId": 1005})
                screen = page.locator("#order-screen-overlay")
                sign = screen.locator('[data-os-action="sign"]')
            await expect(sign).to_have_text("Log in first", timeout=OPENS)
            await _login_by_phone(page, screen)
            await page.evaluate(CONNECTED)
            await expect(sign).to_be_enabled(timeout=OPENS)
            await sign.click()
            box = screen.locator(".os-outcome")
            await expect(box.get_by_role("heading")).to_have_text("Approve the order on your phone")
            await expect(box.locator("[data-wallet-clock]")).to_be_visible()
            await expect(box).not_to_contain_text("HiveAuth has the request")
            await page.wait_for_function("window.asked.at(-1).action !== 'connect'")
            await page.evaluate("window.phone.say({ type: 'sign-wait', expire: Date.now() + 60000 })")
            await expect(box).to_contain_text("HiveAuth has the request. Open the Hive Keychain app")
            await page.wait_for_timeout(300)
            await page.screenshot(path=tmp_path / f"phone-{window}-{size[0]}.png", animations="disabled")
            await page.evaluate("window.phone.say({ type: 'declined' })")
            await expect(box.get_by_role("heading")).to_have_text("The order was not sent")
            await expect(box).to_have_attribute("data-tone", "bad")
            await expect(box.locator('.os-steps [aria-current="step"]')).to_contain_text("Approve")
            assert not fixture.errors

    _run(run())
