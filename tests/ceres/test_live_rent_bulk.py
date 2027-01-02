"""Browser: the rent settings of a hundred buildings in one list, and the protection against tiny orders. Simulated game and wallet."""
import json

import pytest
from playwright.async_api import expect

from .test_live_order_screen import HOME, TX, _board
from .test_live_plot_reveal import _browser, _run, _shared_chromium  # noqa: F401 (the last one closes the shared browser)
from .test_live_rent_settings import STORED, WALLET, _fits

TYPES = ["Mill", "Foundry", "Tower", "Sawmill"]
MANY = """([count, types, region]) => import('/static/board.js').then(({ BOARD }) => { const base = BOARD.plots[0];
  BOARD.plots.splice(0, BOARD.plots.length, ...Array.from({ length: count }, (_, at) => ({ ...base, deed_uid: `d${at + 1}`, plot_id: at + 1, plot: `41-${1 + Math.floor(at / 10)}-${1 + at % 100}`, region, is_construction: false,
    building: { ...base.building, name: types[at % types.length] } }))); })"""
WIRE = {"is_rentable": ("rentable", lambda value: value), "rent_percent": ("fee", lambda value: round(float(value) * 1000)), "min_items_in_work_order": ("min_items", int),
        "max_items_in_work_order": ("max_items", int), "max_work_order_hours": ("max_hours", int)}


async def _bulk(fixture, count=100):
    from ceres.building_broadcast import build_bulk_rent_settings_preview
    from ceres.routes_rent_settings import FIELDS, settings_groups

    page, player = fixture.page, fixture.board["player"]
    fixture.release("scene", "detail", "portrait", "upgrade")
    game = {plot: {**STORED, "rentable": plot % 2 == 1, "fee": 50} for plot in range(1, count + 1)}
    tiny = {plot: [{"mine": False, "hours": .2}] * 3 + [{"mine": True, "hours": 9}] for plot in (1, 2, 5)}

    async def rent(route):
        url = route.request.url
        if "bulk-preview" in url:
            body = route.request.post_data_json["buildings"]
            changed = {item["plot_id"]: game[item["plot_id"]] for item in body if item["seen"] != game[item["plot_id"]]}
            if changed:
                await route.fulfill(json={"changed": changed, "unread": [], "delegated": []})
                return
            groups = settings_groups({item["plot_id"]: {name: value for name, value in item["settings"].items() if value != game[item["plot_id"]][name]} for item in body})
            preview = build_bulk_rent_settings_preview(player, [(plots, {FIELDS[name]: value for name, value in change.items()}) for plots, change in groups[:4]])
            await route.fulfill(json={**preview, "plots": [plot for plots, _ in groups[:4] for plot in plots], "approvals": -(-len(groups) // 4)})
            return
        ids = [int(plot) for plot in url.split("plots=")[1].split("&")[0].replace("%2C", ",").split(",")]
        await route.fulfill(json={"settings": {plot: game[plot] for plot in ids}, "work": {plot: {"item_hours": .01 * (1 + plot % 3), "slots": 4, "orders": tiny.get(plot, [])} for plot in ids}})

    async def confirm(route):
        url = route.request.url
        if "op-verify" in url:
            for _account, operations, _key in await page.evaluate("asked"):
                for _kind, body in operations:
                    values = json.loads(body["json"])
                    for plot in values["plot_ids"]:
                        game[plot].update({WIRE[name][0]: WIRE[name][1](value) for name, value in values.items() if name in WIRE})
            await route.fulfill(json={"state": "domain-confirmed"})
        else:
            await route.fulfill(json={"action_id": "f" * 32, "revision": 1} if "review" in url else {"begin_token": "b" * 32})

    await page.route("**/api/rent-settings*", rent)
    await page.route("**/api/rent-settings/**", rent)
    for path in ("/api/confirm/review", "/api/confirm/intent", "/api/op-verify"):
        await page.route(f"**{path}*", confirm)
    await page.evaluate(WALLET, TX)
    await page.evaluate(MANY, [count, TYPES, HOME])
    await page.evaluate("import('/static/rent-settings.js').then(module => module.openRentSettings())")
    return page.locator("#rent-settings-overlay"), game


async def _look(page, tmp_path, name, size):
    await page.wait_for_timeout(200)
    await page.screenshot(path=tmp_path / f"bulk-{name}-{size[0]}.png", animations="disabled")
    if size[0] > 500:
        found = await page.evaluate(_fits())
        assert found == [], (name, found)
    else:
        assert await page.evaluate("document.querySelector('#rent-settings-overlay .os-main').scrollWidth <= innerWidth"), name


@pytest.mark.parametrize("size", [(1366, 650), (1920, 950), (412, 915)])
def test_a_hundred_buildings_change_with_one_approval(size, report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=size[0]) as fixture:
            page = fixture.page
            await page.set_viewport_size({"width": size[0], "height": size[1]})
            screen, game = await _bulk(fixture)
            await _look(page, tmp_path, "pick", size)
            await screen.get_by_role("button", name="Change many buildings").click()
            review = screen.get_by_role("button", name="Review")
            await expect(review).to_be_disabled()
            await screen.get_by_role("button", name="Select all 100").click()
            await screen.locator('[data-os="fee"]').fill("7.5")
            await screen.locator('[data-os="max"]').fill("5000")
            await expect(screen.locator(".os-sum")).to_contain_text("100 chosen, 100 will change.")
            await expect(screen.locator('[data-os="max"]')).to_be_focused()
            await _look(page, tmp_path, "list", size)
            await review.click()
            await expect(screen.locator("tbody tr")).to_have_count(1)
            await expect(screen.locator("tbody")).to_contain_text("Rental fee: 7.5%, Largest order: 5,000 items")
            await expect(screen.locator("tbody")).to_contain_text("25 Mill")
            sign = screen.locator('[data-os-action="sign-bulk"]')
            await expect(sign).to_be_enabled()
            await _look(page, tmp_path, "review", size)
            await sign.click()
            await expect(screen.locator(".sr-state h3")).to_have_text("Rent settings saved for 100 buildings", timeout=20000)
            await _look(page, tmp_path, "done", size)
            asked = await page.evaluate("asked")
            assert len(asked) == 1 and asked[0][2] == "Posting"
            assert all(now == {**STORED, "rentable": plot % 2 == 1, "fee": 75, "max_items": 5000} for plot, now in game.items()), "each building keeps what was left empty"
            assert not fixture.errors

    _run(run())


@pytest.mark.parametrize("size", [(1366, 650), (412, 915)])
def test_tiny_orders_are_found_and_stopped(size, report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=size[0]) as fixture:
            page = fixture.page
            await page.set_viewport_size({"width": size[0], "height": size[1]})
            screen, game = await _bulk(fixture, count=24)
            await screen.get_by_role("button", name="Stop tiny orders").click()
            await expect(screen.locator("[data-os-text]")).to_contain_text("9 orders under 2 hours in 3 buildings, 3 with a full queue.")
            await expect(screen.locator(".os-bulk-form .csel-trigger").last).to_contain_text("2 hours")
            await _look(page, tmp_path, "tiny", size)
            # Mills are rented here, the Foundries and Sawmills are not. A Tower is never chosen by itself.
            await expect(screen.locator(".os-sum")).to_contain_text("6 chosen, 6 will change.")
            await screen.get_by_role("button", name="Review").click()
            await screen.locator('[data-os-action="sign-bulk"]').click()
            await expect(screen.locator(".sr-state h3")).to_have_text("Rent settings saved for 6 buildings", timeout=20000)
            changed = {plot: now["min_items"] for plot, now in game.items() if now["min_items"] != 1}
            assert changed == {1: 100, 5: 60, 9: 200, 13: 100, 17: 60, 21: 200}, "two hours at the speed of each building"
            assert not fixture.errors

    _run(run())
