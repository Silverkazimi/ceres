"""Browser: split an order, repeat earlier orders, and the amounts a building remembers. Simulated game answers and wallet."""
import json
import re

import pytest
from playwright.async_api import expect

from .test_live_order_screen import COSTS, FITS, HOME, OTHER, TX, _board, _offer, _open, _rental
from .test_live_plot_reveal import _browser, _run, _shared_chromium  # noqa: F401 (the last one closes the shared browser)
from .test_live_rent_settings import WALLET

NOW = "2026-01-01T00:00:00Z"
PAID = [{**cost, "type": "LR"} for cost in COSTS]
TAKES = {"min_items": 1, "max_items": 100000, "max_hours": 720, "unit_hours": .05, "start": NOW, "unit_costs": PAID}


async def _simulate(fixture, own_plot, *, refuse=()):
    """The building list, the earlier orders, the check before each approval, and a wallet that says yes."""
    from fides_land.ops import place_work_order_op

    page, player, checks = fixture.page, fixture.board["player"], []
    own = {**_offer(own_plot), **TAKES, "owner": player, "rent_int": None, "region": HOME, "plot": "41-1-1", "rentable": False}
    rentals = [{**_rental(1000 + n, f"owner{n:02}", 25 + n), **TAKES, "region": HOME} for n in range(6)]
    stock = {HOME: {"WOOD": 5000, "TIN": 50000, "PIE": 50000}, OTHER: {"WOOD": 9}}

    def earlier(plot, qty, offers, **more):
        return {"plot_id": plot, "symbol": "TBAR", "qty": qty, "dest": HOME, "own": plot == own_plot, "owner": player if plot == own_plot else "owner01",
                "rent_int": 0 if plot == own_plot else 26, "open": 0, "offers": offers, **more}
    orders = [earlier(own_plot, 117, [own])] + [earlier(1000 + n, 100 + n, [rentals[n], rentals[0]], owner=f"owner{n:02}", rent_int=25 + n) for n in range(1, 6)]
    orders[2]["offers"][0] = {**rentals[2], "queued": 4}

    async def answer(path, make):
        async def fulfil(route):
            await route.fulfill(json=make(route.request.post_data_json if route.request.method == "POST" else None))
        await page.route(path, fulfil)

    def check(body):
        checks.append(body["orders"])
        problems = [{"index": at, "reason": "Its queue is full now."} for at, item in enumerate(body["orders"]) if item["plot_id"] in refuse]
        if problems:
            return {"problems": problems}
        operations = []
        for item in body["orders"]:
            op = place_work_order_op(account=player, app="ceres/1.0.0", plot_id=item["plot_id"], symbol=item["symbol"], qty=item["qty"], source_region_uid=item["source_region_uid"],
                                     dest_region_uid=item["dest_region_uid"], max_rent_int=item.get("max_rent_int"), max_end_date=item["max_end_date"])
            operations.append(["custom_json", {"id": op.operation_id, "required_auths": op.required_auths, "required_posting_auths": op.required_posting_auths, "json": json.dumps(op.json_payload)}])
        return {"order_ready": True, "key_tier": "Active", "account": player, "work_order_app": "ceres/1.0.0", "chunks": [{"operations": operations}], "order_funding": []}

    await answer("**/api/work-orders/buildings*", lambda _: {"buildings": [own], "rentals": rentals, "stock": stock, "prices": {"WOOD": 1, "TIN": .2, "PIE": .1}, "listed": {"rows": 7, "total": 7}})
    await answer("**/api/work-orders/repeats*", lambda _: {"orders": orders, "stock": stock, "wallet": {}, "prices": {}})
    await answer("**/api/work-orders/batch-preview*", check)
    await answer("**/api/confirm/review*", lambda _: {"action_id": "f" * 32, "revision": 1})
    await answer("**/api/confirm/intent*", lambda _: {"begin_token": "b" * 32})
    await answer("**/api/op-verify*", lambda _: {"state": "domain-confirmed"})
    await page.evaluate(WALLET, TX)
    return checks


async def _asked(page):
    return [[json.loads(body["json"]) for _kind, body in operations] for _account, operations, key in await page.evaluate("asked") if key == "Active"]


@pytest.mark.parametrize("size", [(1366, 650), (1920, 950), (412, 915)])
def test_an_order_is_split_reviewed_and_signed(size, report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=size[0]) as fixture:
            page = fixture.page
            await page.set_viewport_size({"width": size[0], "height": size[1]})
            screen, _seen = await _open(fixture, start=False)
            checks = await _simulate(fixture, 1)
            await page.evaluate("import('/static/order-screen.js').then(module => { module.openOrderScreen(); })")

            async def fits(name):
                await page.wait_for_timeout(150)
                await page.screenshot(path=tmp_path / f"split-{name}-{size[0]}.png", animations="disabled")
                if size[0] > 500:
                    assert await page.evaluate(FITS) == [], name
                else:
                    assert await page.evaluate("document.querySelector('#order-screen-overlay .os-main').scrollWidth <= innerWidth"), name
            await screen.locator("[data-os-card]").first.wait_for()
            while not await screen.locator('[data-os-card="TBAR"]').count():
                await screen.locator('[data-os-action="page-next"]').click()
            await screen.locator('[data-os-card="TBAR"]').click()
            await screen.locator("[data-os-source]").first.click()
            await screen.locator('[data-os="quantity"]').fill("1000")
            await fits("quantity")
            await screen.get_by_role("button", name="Split across buildings").click()
            title = screen.locator("#order-screen-title")
            await expect(title).to_have_text("4. Split across buildings")
            sign = screen.locator('[data-os-action="sign-many"]')
            await expect(sign).to_be_enabled()
            await fits("plan")
            plans = screen.locator("[data-os-plan]")
            assert 1 < await plans.count() <= 3
            await screen.locator('[data-os="rented"]').uncheck()
            await expect(screen.locator("tbody tr")).to_have_count(1)
            await screen.locator('[data-os="rented"]').check()
            await plans.first.click()
            count = int(re.search(r"\d+", await sign.inner_text()).group())
            assert count > 1
            await sign.click()
            await expect(title).to_have_text("Split across buildings", timeout=20000)
            await expect(screen.locator(".sr-state h3")).to_have_text(f"All {count} work orders placed", timeout=20000)
            await fits("done")
            sent = [order for approval in await _asked(page) for order in approval]
            assert len(sent) == count and len({order["n"] for order in sent}) == count
            assert all(len(batch) <= 4 for batch in checks)
            assert {order["plot_id"]: order.get("max_rent_int") for order in sent}.get(1, "not used") in (None, "not used")
            kept = sum(order["qty"] * (0.9 - (order.get("max_rent_int") or 0) / 1000) for order in sent)
            assert 1000 - count * .02 <= kept < 1010, kept
            await screen.get_by_role("button", name="Done").click()
            await expect(screen).to_be_hidden()
            assert not fixture.errors

    _run(run())


@pytest.mark.parametrize("size", [(1366, 650), (1920, 950), (412, 915)])
def test_earlier_orders_are_repeated_from_harvest_in_one_go(size, report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=size[0]) as fixture:
            page = fixture.page
            await page.set_viewport_size({"width": size[0], "height": size[1]})
            screen, _seen = await _open(fixture, start=False)
            await _simulate(fixture, 1, refuse=(1004,))
            await page.route(re.compile(r"/api/work-orders(?:\?|$)"), lambda route: route.fulfill(json={"orders": []}))
            await page.route("**/api/work-orders/ready*", lambda route: route.fulfill(json={"orders": []}))
            await page.evaluate("document.documentElement.dataset.land199 = 'true'")
            await page.evaluate("import('/static/harvest-modal.js').then(module => { module.openHarvestModal({ workOrders: true }); })")
            await page.locator('[data-hm="repeat-orders"]').wait_for(state="visible")
            await page.screenshot(path=tmp_path / f"repeat-harvest-{size[0]}.png", animations="disabled")
            await page.locator('[data-hm="repeat-orders"]').click()
            await expect(screen.locator("#order-screen-title")).to_have_text("Repeat orders")
            boxes = screen.locator('[data-os="chosen"]')
            await expect(boxes).to_have_count(6)
            await expect(screen.locator('[data-os="chosen"]:checked')).to_have_count(6)
            await expect(screen.locator("tbody")).to_contain_text("Other building: queue full")
            await page.screenshot(path=tmp_path / f"repeat-list-{size[0]}.png", animations="disabled")
            if size[0] > 500:
                assert await page.evaluate(FITS) == []
            await screen.get_by_role("button", name="Select none").click()
            await expect(screen.locator('[data-os="chosen"]:checked')).to_have_count(0)
            await expect(screen.locator('[data-os-action="sign-many"]')).to_be_disabled()
            await screen.get_by_role("button", name="Select all").click()
            sign = screen.locator('[data-os-action="sign-many"]')
            await expect(sign).to_have_text("Sign 6 orders")
            await sign.click()
            await expect(screen.locator(".sr-state h3")).to_have_text("5 of 6 work orders placed", timeout=20000)
            await expect(screen.get_by_role("button", name="Plan the other order again")).to_be_visible()
            await page.screenshot(path=tmp_path / f"repeat-done-{size[0]}.png", animations="disabled")
            sizes = {order["plot_id"]: order["qty"] for approval in await _asked(page) for order in approval}
            assert sizes == {1: 117, 1001: 101, 1000: 102, 1003: 103, 1005: 105}, "every order has the size it had, whatever it brings"
            assert not fixture.errors

    _run(run())


OPEN = """([uid, body]) => Promise.all([import('/static/board.js'), import('/static/worksite.js')]).then(([{ BOARD }, m]) => {
  const row = BOARD.plots.find(plot => plot.deed_uid === uid); return body ? m.openRepeatWorkOrder(row, body) : m.openBuildingOrdersModal(row); })"""


def test_a_building_remembers_its_own_amount_and_a_repeat_keeps_the_size(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)
    recipe = {"inputs": [{"type": "LR", "symbol": "TIN", "qty": 10}], "food_symbol": "PIE", "food_required": 5, "pp_required": 10}
    first, second = board["plots"][0], board["plots"][2]
    for plot in (first, second):
        plot.update(building={**first["building"], "order_recipes": {"TBAR": recipe, "CBAR": recipe}}, terrain="Swamp", is_construction=False)
        details[plot["deed_uid"]].update(building=plot["building"], terrain="Swamp", is_construction=False)

    async def run():
        async with _browser(board, details, tmp_path, width=1366) as fixture:
            page = fixture.page
            await _open(fixture, start=False)
            await page.evaluate(WALLET, TX)
            screen = page.locator("#worksite-modal-overlay")
            quantity, net = screen.locator("[data-order-qty]"), screen.locator("[data-order-target-net]")
            output = screen.locator("[data-order-yield]")

            async def show(plot, body=None):
                if await screen.count() and await screen.is_visible():
                    await screen.locator(".harvest-x").click()
                await page.evaluate(OPEN, [plot["deed_uid"], body])
                await expect(quantity).to_be_visible()

            # The reported fault: a size typed before tax came back as the amount after it, and the order grew.
            await show(first)
            await net.uncheck()
            await quantity.fill("500")
            await expect(output).to_contain_text("Produces 500")
            await show(first)
            await expect(net).not_to_be_checked()
            await expect(quantity).to_have_value("500")

            # The other building knows nothing about it and keeps an amount of its own.
            await show(second)
            await expect(quantity).to_have_value("1")
            await net.check()
            await quantity.fill("40")
            await show(first)
            await expect(quantity).to_have_value("500")
            await show(second)
            await expect(quantity).to_have_value("40")
            await expect(net).to_be_checked()

            # The box changes what the number means, never the size. Repeating never changes the size either.
            await show(first)
            await net.check()
            await expect(quantity).to_have_value("450")
            await expect(output).to_contain_text("Produces 500")
            await net.uncheck()
            await expect(quantity).to_have_value("500")
            for size in (500, 117, 1):
                await show(first, {"symbol": "TBAR", "qty": size, "source_region_uid": HOME, "dest_region_uid": HOME})
                await expect(output).to_contain_text(f"Produces {size}")
            assert not fixture.errors

    _run(run())


def test_a_specialized_building_gets_its_remembered_order_once_its_recipes_are_known(report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)
    recipe = {"inputs": [{"type": "LR", "symbol": "TIN", "qty": 10}], "food_symbol": "PIE", "food_required": 5, "pp_required": 10}
    first = board["plots"][0]
    full = {**first["building"], "order_recipes": {"TBAR": recipe, "CBAR": recipe}, "can_specialize": True, "specializations": ["TBAR", "CBAR"]}
    first.update(building={key: value for key, value in full.items() if key != "specializations"}, terrain="Swamp", is_construction=False)
    details[first["deed_uid"]].update(building=full, terrain="Swamp", is_construction=False)

    async def run():
        async with _browser(board, details, tmp_path, width=1366) as fixture:
            page = fixture.page
            await _open(fixture, start=False)
            await page.evaluate("([player, deed, region]) => localStorage.setItem('ceres:order-form:v1:' + player, JSON.stringify({ [deed]: { symbol: 'CBAR', qty: 500, net: false, source: region, dest: region } }))",
                                [board["player"], first["deed_uid"], HOME])
            await page.evaluate(OPEN, [first["deed_uid"], None])
            screen = page.locator("#worksite-modal-overlay")
            await expect(screen.locator("[data-order-symbol]")).to_have_value("CBAR")
            await expect(screen.locator("[data-order-qty]")).to_have_value("500")
            await expect(screen.locator("[data-order-target-net]")).not_to_be_checked()

    _run(run())


def test_planning_again_ticks_only_the_order_that_is_missing_also_after_a_failed_read(report, details_by_id, tmp_path):
    """Six orders: one unticked, four placed, one refused. Only the refused one may come back ticked."""
    board, details = _board(report, details_by_id)
    rentals = [{**_rental(1000 + n, f"owner{n:02}", 25), **TAKES, "region": HOME} for n in range(6)]
    orders = [{"id": 100 + n, "plot_id": 1000 + n, "symbol": "TBAR", "qty": 100 + n, "dest": HOME, "to_region": True, "own": False, "owner": f"owner{n:02}",
               "rent_int": 25, "open": 0, "offers": [rentals[n]]} for n in range(6)]
    asked, answers = [], [200, 502, 200, 200]

    async def run():
        async with _browser(board, details, tmp_path, width=1366) as fixture:
            page = fixture.page
            screen, _seen = await _open(fixture, start=False)
            await _simulate(fixture, 1, refuse=(1004,))

            async def repeats(route):
                asked.append(route.request.url)
                if answers.pop(0) == 502:
                    await route.fulfill(status=502, json={"detail": "Your earlier orders could not be read. Try again."})
                else:   # the game still shows nothing of the orders it just confirmed
                    await route.fulfill(json={"orders": orders, "stock": {HOME: {"WOOD": 50000, "TIN": 500000, "PIE": 500000}}, "wallet": {}, "prices": {}})
            await page.route("**/api/work-orders/repeats*", repeats)
            await page.evaluate("import('/static/order-screen.js').then(module => { module.openOrderScreen(null, { many: true }); })")
            boxes, ticked = screen.locator('[data-os="chosen"]'), screen.locator('[data-os="chosen"]:checked')
            await expect(ticked).to_have_count(6, timeout=20000)
            await screen.locator('[data-os="chosen"][value="1005|TBAR"]').uncheck()
            await screen.locator('[data-os-action="sign-many"]').click()
            await expect(screen.locator(".sr-state h3")).to_have_text("4 of 5 work orders placed", timeout=30000)
            await screen.get_by_role("button", name="Plan the other order again").click()
            await screen.locator('[data-os-action="load-again"]').click()
            await expect(boxes).to_have_count(6)
            assert await ticked.evaluate_all("found => found.map(box => box.value)") == ["1004|TBAR"]
            await expect(screen.locator('[data-os-action="sign-many"]')).to_have_text("Sign 1 order")
            assert ["keep=104" in url for url in asked] == [False, True, True]
            await screen.locator("[data-os-close], [data-os-action='close']").first.click()
            await page.evaluate("import('/static/order-screen.js').then(module => { module.openOrderScreen(null, { many: true }); })")
            await expect(boxes).to_have_count(6)
            assert sorted(await ticked.evaluate_all("found => found.map(box => box.value)")) == ["1004|TBAR", "1005|TBAR"], "what was just placed is not ticked"

    _run(run())
