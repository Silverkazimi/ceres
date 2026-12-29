""": running constructions and "Feed the workers" in the Changes window.

Proves, against the running app with the board and wallet mocked:
- a building plot shows a waiting row with its finish time and nothing to sign; a stalled one is not listed at all (: it has its own Stalled badge on the plot);
- a finished one is reviewed ("Review completion": the live terms with the Grain cost) and signed from Changes;
- its operation is the worksite window's own, field for field (same request body, same account and operations);
- a completion the server refuses says why, offers no signature and does not stop the ready one.
"""
from __future__ import annotations

import copy
import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from playwright.sync_api import Browser, TimeoutError as PlaywrightTimeoutError

from .conftest import spawn_live_ceres


def _iso(delta: timedelta) -> str:
    return (datetime.now(timezone.utc) + delta).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _construction(row: dict, *, ready_in: timedelta | None, stalled: bool = False, completion: bool = False) -> dict:
    out = copy.deepcopy(row)
    out["is_construction"] = True
    out["pending_change"] = {
        "deed_uid": out["deed_uid"], "kind": "worksite_change", "project_id": f"p-{out['deed_uid']}",
        "from": "grain", "to": "wood", "to_label": "Logging Camp", "from_label": "Grain Farm",
        "started_at": _iso(timedelta(hours=-20)), "ready_at": None if stalled else _iso(ready_in),
        "progress_pct": None if stalled else 0.5, "stalled": stalled,
    }
    out["worksite_completion"] = {
        "kind": "worksite_completion", "project_id": f"p-{out['deed_uid']}", "to": "wood",
        "to_label": "Logging Camp", "grain_cost": 120, "ready_at": _iso(ready_in),
    } if completion else None
    return out


@pytest.fixture(scope="module")
def live_browser() -> tuple[Browser, str]:
    with spawn_live_ceres() as value:
        yield value


def test_constructions_wait_and_feed_signs_from_changes(live_browser: tuple[Browser, str]) -> None:
    browser, base_url = live_browser
    page = browser.new_page(viewport={"width": 1536, "height": 900})
    page.add_init_script(
        "try { const login = localStorage.getItem('ceres:login:v1'); localStorage.clear(); if (login) localStorage.setItem('ceres:login:v1', login); } catch (_) {}"
        "window.__s16649Calls = []; window.hive_keychain = {requestBroadcast(account, ops, key, callback) "
        "{ window.__s16649Calls.push({account, ops, key}); callback({success: true, result: {id: 'd'.repeat(40)}, data: {key}}); }};"
    )
    uids: dict[str, str] = {}
    live_rows: dict[str, dict] = {}
    preview_bodies: list[tuple[str, dict]] = []

    def board_route(route) -> None:
        payload = route.fetch().json()
        plots = [plot for plot in payload.get("plots", []) if plot.get("deed_uid")]
        assert len(plots) >= 4, "the local board fixture must provide four plots"
        # The counts below are this test's four shaped constructions only. The recording's own
        # constructions were started at recording time, so with wall-clock time they finish and
        # become ready feeds of their own; served here as plain plots.
        for plot in plots:
            plot.update(is_construction=False, pending_change=None, worksite_completion=None)
        shapes = {
            "building": _construction(plots[0], ready_in=timedelta(days=1, hours=2, minutes=30)),
            "feed": _construction(plots[1], ready_in=timedelta(hours=-1), completion=True),
            "refused": _construction(plots[2], ready_in=timedelta(hours=-1), completion=True),
            "stalled": _construction(plots[3], ready_in=None, stalled=True),
        }
        for name, shaped in shapes.items():
            uids[name] = shaped["deed_uid"]
            live_rows[shaped["deed_uid"]] = shaped
            payload["plots"][payload["plots"].index(next(p for p in payload["plots"] if p.get("deed_uid") == shaped["deed_uid"]))] = shaped
        route.fulfill(status=200, content_type="application/json", body=json.dumps(payload))

    def preview_route(route) -> None:
        uid = route.request.url.split("/api/plots/")[1].split("/")[0]
        preview_bodies.append((uid, json.loads(route.request.post_data or "{}")))
        if uid == uids.get("refused"):
            route.fulfill(status=400, content_type="application/json",
                          body=json.dumps({"detail": f"operation construction refused: worksite completion is not ready on '{uid}'"}))
            return
        operation = ["custom_json", {
            "id": "sm_land_operation", "required_auths": [], "required_posting_auths": ["sample01"],
            "json": json.dumps({"op": "update_worksite", "deed_uid": uid, "project_id": f"p-{uid}", "n": "0123456789abcdef"}),
        }]
        route.fulfill(status=200, content_type="application/json", body=json.dumps({
            "kind": "worksite_completion", "account": "sample01", "key_tier": "Posting", "deed_uid": uid,
            "grain_cost": 120, "chunks": [{"index": 0, "operations": [operation], "op_count": 1}], "operations": [operation],
        }))

    page.route("**/api/board*", board_route)
    # the review reads the plot live before it shows any terms
    page.route("**/api/plots/*/expand*", lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps({
            **live_rows[route.request.url.split("/api/plots/")[1].split("/")[0]], "assets_loaded": True, "asset_fetch": {"status": "ok"}})))
    page.route("**/worksite-preview*", preview_route)
    # the review registration (POST /api/confirm/review) is part of every sign path now; served here like the begin below.
    page.route("**/api/confirm/review*", lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps({"action_id": "a" * 32, "revision": 1})))
    page.route("**/api/confirm/intent*", lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps({
            "begin_token": "c" * 32, "action_id": "a" * 32, "revision": 1,
            "server_now": int(datetime.now(timezone.utc).timestamp() * 1000)})))
    page.route("**/api/op-inclusion*", lambda route: route.fulfill(status=200, content_type="application/json", body='{"included":true,"block_num":123}'))
    page.route("**/api/op-verify*", lambda route: route.fulfill(status=200, content_type="application/json", body='{"state":"pending"}'))
    page_log: list[str] = []   # what the page said, shown if the wallet is never called
    page.on("console", lambda message: page_log.append(f"console.{message.type}: {message.text}"[:300]))
    page.on("pageerror", lambda error: page_log.append(f"pageerror: {error}"[:300]))
    page.on("requestfailed", lambda request: page_log.append(f"requestfailed: {request.url}"[:300]))
    page.goto(f"{base_url}/?player=sample01", timeout=8_000)
    try:
        page.wait_for_function("document.querySelector('#plot-tbody > tr.plot-row') !== null", timeout=15_000)
    except PlaywrightTimeoutError:
        pytest.fail("live Ceres board did not render a plot row within 15 seconds", pytrace=False)

    # Field for field: the worksite window's own completion preview vs the Changes window's feed plan.
    proof = page.evaluate("""async (uid) => {
      const ws = await import('/static/worksite.js');
      const { S } = await import('/static/state.js');
      const { BOARD } = await import('/static/board.js');
      const row = BOARD.plots.find((plot) => plot.deed_uid === uid);
      await ws.requestWorksiteCompletionPreview(row);
      const modal = S.WORKSITE_MODAL_PREVIEW.payload;
      const plan = await ws.prepareWorksiteCompletion(row);
      return { modal: { account: modal.account, operations: modal.chunks[0].operations, grain: modal.grain_cost },
               changes: { account: plan.account, operations: plan.chunk.operations, grain: plan.grainCost } };
    }""", uids["feed"])
    assert proof["changes"] == proof["modal"], proof
    feed_bodies = [body for uid, body in preview_bodies if uid == uids["feed"]]
    assert feed_bodies == [{"action": "complete"}, {"action": "complete"}], feed_bodies

    # Finished constructions are not staged changes: the button says how many wait for a review.
    count = page.locator("#checkout-waiting")
    try:
        page.wait_for_function("document.querySelector('#checkout-waiting')?.textContent === '2 to review'", timeout=8_000)
    except PlaywrightTimeoutError:
        pytest.fail("Changes never counted both finished feeds; the button shows " + repr(page.locator("#checkout-btn").evaluate("b => b.outerHTML")), pytrace=False)
    assert count.inner_text() == "2 to review", "both finished feeds count before their check; building and stalled rows never do"
    page.locator("#checkout-btn").click()
    panel = page.locator("#checkout-panel")
    building = panel.locator('[data-construction-kind="building"]')
    building.wait_for(timeout=8_000)
    assert building.count() == 1 and "Logging Camp" in building.inner_text() and "Under construction" in building.inner_text()
    assert "Finishes" in building.inner_text() and "in 1d 2h" in building.inner_text()
    assert building.locator(".ch-status.is-waiting").count() == 1
    assert building.locator("button[data-construction-review]").count() == 0, "a running construction offers nothing to sign"
    assert panel.locator('[data-construction-kind="stalled"]').count() == 0, "a stalled build is a plot state with its own badge, never a Changes row"
    feeds = panel.locator('[data-construction-kind="feed"]')
    assert feeds.count() == 2 and all("Finish construction" in text for text in feeds.all_inner_texts()), feeds.all_inner_texts()
    assert page.evaluate("window.__s16649Calls") == [], "opening Changes signs nothing"

    # A completion the server refuses says why and never offers a signature; the other one stays available.
    panel.locator(f'[data-construction-review="{uids["refused"]}"]').click()
    review = panel.locator(".ch-completion-review")
    review.get_by_text("worksite completion is not ready").wait_for(timeout=8_000)
    assert panel.locator('[data-construction-step="sign"]').count() == 0
    panel.locator('[data-construction-step="back"]').click()

    panel.locator(f'[data-construction-review="{uids["feed"]}"]').click()
    review.get_by_text("Pay 120 Grain").wait_for(timeout=8_000)
    assert page.evaluate("window.__s16649Calls") == [], "reviewing signs nothing"
    panel.locator('[data-construction-step="sign"]:not([disabled])').click(timeout=8_000)
    try:
        page.wait_for_function("window.__s16649Calls.length === 1", timeout=8_000)
    except PlaywrightTimeoutError:
        pytest.fail("the Keychain stub was never called after Sign; page said: " + " | ".join(page_log[-12:])
                    + " | panel: " + panel.inner_text()[:600], pytrace=False)
    try:
        panel.get_by_role("heading", name="Waiting for the game").wait_for(timeout=8_000)
    except PlaywrightTimeoutError:
        pytest.fail("no waiting state after the wallet approved; the window shows: " + panel.inner_text()[:600] + " | " + " | ".join(page_log[-8:]), pytrace=False)
    assert panel.locator('[data-construction-step="sign"]').count() == 0, "a sent completion cannot be signed twice"
    calls = page.evaluate("window.__s16649Calls")
    assert len(calls) == 1, "only the reviewed completion is signed; the others never reach the wallet"
    assert calls[0]["account"] == "sample01" and calls[0]["key"] == "Posting"
    assert calls[0]["ops"] == proof["modal"]["operations"], "the signed completion differs from the worksite window's operation"
    page.close()
