"""Browser: rent settings from the building list to the saved result, with simulated game answers and a simulated wallet."""
import json

import pytest
from playwright.async_api import expect

from .test_live_order_screen import FITS, TX, _board
from .test_live_plot_reveal import _browser, _run, _shared_chromium  # noqa: F401 (the last one closes the shared browser)

STORED = {"rentable": False, "fee": 100, "min_items": 1, "max_items": 100000, "max_hours": 720}
ACCEPTED = {"state": "domain-confirmed"}
WALLET = """tx => { let id = 0;
  Object.defineProperty(navigator, 'locks', { value: { request: async (name, options, run) => (run || options)() } });
  crypto.randomUUID ||= () => `e7dbb69a-dd62-4206-8d86-${String(++id).padStart(12, '0')}`;
  window.asked = []; window.hive_keychain = { requestHandshake: done => done?.(),
    requestBroadcast: (account, operations, key, done) => { asked.push([account, operations, key]); done({ success: true, result: { id: tx } }); } };
  window.dispatchEvent(new Event('ceres:wallet-changed')); }"""


async def open_rent_settings(fixture, *, verdict=None, saves=True):
    """The game is a small dict here. `saves=False` accepts the change but never shows it."""
    from fides_land.ops import set_building_props_op

    page = fixture.page
    game = {"now": dict(STORED), "next": None}
    fields = {"rentable": "is_rentable", "fee": "rent_percent", "min_items": "min_items_in_work_order", "max_items": "max_items_in_work_order", "max_hours": "max_work_order_hours"}
    fixture.release("scene", "detail", "portrait", "upgrade")

    async def rent(route):
        url = route.request.url
        if "typical-fee" in url:
            await route.fulfill(json={"fee": 50})
        elif "/preview" in url:
            body = route.request.post_data_json
            if body["seen"] != game["now"]:
                await route.fulfill(json={"changed": game["now"]})
                return
            game["next"] = body["settings"]
            op = set_building_props_op(account=fixture.board["player"], app="ceres/1.0.0", plot_id=body["plot_id"],
                                       changes={fields[name]: value for name, value in body["settings"].items() if value != game["now"][name]})
            await route.fulfill(json={"account": fixture.board["player"], "key_tier": "Posting", "chunks": [{"operations": [["custom_json", {
                "id": op.operation_id, "required_auths": [], "required_posting_auths": op.required_posting_auths, "json": json.dumps(op.json_payload)}]]}]})
        else:
            ids = url.split("plots=")[1].split("&")[0].replace("%2C", ",").split(",")
            await route.fulfill(json={"settings": {plot: game["now"] for plot in ids}})

    async def confirm(route):
        url = route.request.url
        if "op-verify" in url:
            if saves and (verdict or ACCEPTED) == ACCEPTED:
                game["now"] = game["next"]
            await route.fulfill(json=verdict or ACCEPTED)
        else:
            await route.fulfill(json={"action_id": "f" * 32, "revision": 1} if "review" in url else {"begin_token": "b" * 32})

    await page.route("**/api/rent-settings*", rent)
    await page.route("**/api/rent-settings/**", rent)
    for path in ("/api/confirm/review", "/api/confirm/intent", "/api/op-verify"):
        await page.route(f"**{path}*", confirm)
    await page.evaluate(WALLET, TX)
    await page.evaluate("import('/static/rent-settings.js').then(module => module.openRentSettings())")
    return page.locator("#rent-settings-overlay"), game


def _fits(name="rent-settings"):
    return FITS.replace("order-screen-overlay", f"{name}-overlay")


@pytest.mark.parametrize("size", [(1366, 650), (1920, 950)])
def test_renting_out_changing_and_stopping(size, report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=size[0]) as fixture:
            page = fixture.page
            await page.set_viewport_size({"width": size[0], "height": size[1]})
            screen, game = await open_rent_settings(fixture)
            title, box = screen.locator("#rent-settings-title"), screen.locator(".os-outcome")

            async def step(text):
                await expect(title).to_have_text(text)
                assert await page.evaluate(_fits()) == [], text

            await expect(screen.locator("[data-os-building]")).to_contain_text("Not for rent")
            await step("1. Select your building")
            await screen.locator("[data-os-building]").click()

            fee = screen.locator('[data-os="fee"]')
            await expect(fee).to_have_value("5")  # what most others charge, not the stored 10% that was never chosen
            await step("2. Rent settings")
            await expect(screen.locator("[data-rent-share]")).to_have_text("5")
            for wrong in ("51", "-1", "5.55", ""):
                await fee.fill(wrong)
                await expect(screen.locator('[data-os-action="next"]')).to_be_disabled()
            await screen.locator('[data-os="min_items"]').fill("200")
            await screen.locator('[data-os="max_items"]').fill("100")
            await fee.fill("0")
            await expect(screen.locator("[data-rent-problem]")).to_have_text("The minimum cannot be above the maximum.")
            await screen.locator('[data-os="min_items"]').fill("1")
            await screen.locator('[data-os="max_items"]').fill("100000")
            await page.keyboard.press("Enter")

            sign = screen.locator('[data-os-action="sign"]')
            await expect(screen.locator("tbody tr")).to_have_text(["Available for rentNoYes", "Rental fee10%0%"])
            await step("3. Check and sign")
            await expect(sign).to_be_disabled()  # a free building needs a yes of its own
            await screen.locator('[data-os="free"]').check()
            await expect(sign).to_be_enabled()
            await screen.locator('[data-os-action="back"]').click()
            await expect(fee).to_have_value("0")
            await fee.fill("4.5")
            await page.keyboard.press("Enter")
            await expect(screen.locator('[data-os="free"]')).to_have_count(0)
            await expect(sign).to_be_enabled()
            await sign.click()
            await expect(box.get_by_role("heading")).to_have_text("Rent settings saved", timeout=20000)
            assert await box.get_attribute("data-tone") == "good" and await page.evaluate(_fits()) == []
            [[_, [[_, operation]], key]] = await page.evaluate("asked")
            sent = json.loads(operation["json"])
            assert key == "Posting" and {name: sent[name] for name in sent if name not in ("app", "n")} == {
                "plot_ids": [1], "is_rentable": True, "rent_percent": "0.045"}

            await box.get_by_role("button", name="Done").click()
            await expect(screen).to_be_hidden()
            row = "import('/static/board.js').then(({ BOARD }) => window.dispatchEvent(new CustomEvent('ceres:rent-settings', { detail: BOARD.plots.find(plot => plot.building) })))"
            await page.evaluate(row)  # as the building's own window does
            await expect(fee).to_have_value("4.5")
            await step("1. Rent settings")
            await expect(screen.locator('[data-os-action="back"]')).to_have_count(0)
            await expect(screen.locator('[data-os-action="next"]')).to_be_disabled()
            game["now"] = {**game["now"], "fee": 60}  # changed elsewhere meanwhile
            await screen.locator('[data-os-action="stop"]').click()
            await expect(screen.locator("[data-os-text]")).to_contain_text("changed in the game meanwhile")
            await expect(screen.locator("tbody tr")).to_have_text(["Available for rentYesNo"])  # the new fee is not put back
            await page.keyboard.press("Escape")
            await expect(screen).to_be_hidden()
            assert not fixture.errors

    _run(run())


@pytest.mark.parametrize("answer, saves, heading, tone", [
    ({"state": "game-refused", "op_outcomes": [{"outcome": "refused", "error": "Not your plot"}]}, True, "The game refused the change", "bad"),
    (None, False, "The game accepted the change", "warn"),
])
def test_saved_is_only_said_when_the_game_shows_it(answer, saves, heading, tone, report, details_by_id, tmp_path):
    board, details = _board(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path, width=1536) as fixture:
            screen, _game = await open_rent_settings(fixture, verdict=answer, saves=saves)
            await screen.locator("[data-os-building]").click()
            await screen.locator('[data-os-action="next"]').click()
            await screen.locator('[data-os-action="sign"]').click()
            box = screen.locator(".os-outcome")
            await expect(box.get_by_role("heading")).to_have_text(heading, timeout=25000)
            assert await box.get_attribute("data-tone") == tone
            assert not fixture.errors

    _run(run())
