"""The marker of a signed change: it blocks a second signature while the page is open, and a page reload drops it.

Owner, 28 Dec 2026: "a refresh must cancel 100% of all transactions hanging and fully ignore them". Until 1.16.1 the marker
survived a reload. It is still restored where the page is not refreshed: in a second tab, and after a visit to another player."""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import Browser, Page

from ceres.notices import NOTICE_REGISTRY
from tests.ceres.conftest import spawn_live_ceres, wait_for_board
from tests.ceres.test_live_checkout import _expand, _stage_worker
from .conftest import settle, wait_ready
from .conftest import hide_running_constructions


@pytest.fixture(scope="module")
def live_browser() -> tuple[Browser, str]:
    with spawn_live_ceres() as value:
        yield value


STUB = """
window.hive_keychain = {requestBroadcast: (account, operations, key, callback) => {
  const count = Number(sessionStorage.getItem('__ir1882BroadcastCount') || '0') + 1;
  sessionStorage.setItem('__ir1882BroadcastCount', String(count));
  callback({success: true, result: {id: 'FAKE-IR1882-TX-' + count}});
}};
"""


def _pending(route) -> None:
    route.fulfill(status=200, content_type="application/json", body='{"state":"domain-pending","notices":[]}')


def _open(live_browser: tuple[Browser, str]) -> Page:
    browser, base_url = live_browser
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.add_init_script(STUB)
    page.route("**/api/op-verify*", _pending)
    hide_running_constructions(page)
    page.goto(f"{base_url}?player=sample01&ir1882-guard=1")
    wait_for_board(page)
    return page


def _stage_first_available(page: Page) -> tuple[int, str, str]:
    for index in range(page.locator("#plot-tbody > tr.plot-row").count()):
        try:
            deed_uid, name, delta = _stage_worker(page, index)
            print("STAGED DEED:", deed_uid)
            assert deed_uid
            return index, name, delta
        except AssertionError:
            continue
    raise AssertionError("no stageable plot")


def _stage_two_slot_plot(page: Page) -> tuple[int, str, str]:
    for index in range(page.locator("#plot-tbody > tr.plot-row").count()):
        try:
            _expand(page, index)
            worker = page.locator("tr.expand-row").nth(index).locator(".slot-group[data-group-id='worker']")
            if worker.locator(".slot-grid > .slot-tile-cell > .slot-tile.is-empty:not(.is-view-only)").count() < 2:
                continue
            deed_uid, name, delta = _stage_worker(page, index)
            print("STAGED DEED:", deed_uid)
            assert deed_uid
            return index, name, delta
        except AssertionError:
            continue
    raise AssertionError("no stageable plot with two worker slots")


def _sign(page: Page) -> None:
    page.locator("#checkout-btn").click()
    panel = page.locator("#checkout-panel")
    panel.locator(".op-preview-review").wait_for(timeout=30_000)
    panel.locator("button[data-op-action='confirm']").click()
    # Signing the last transaction closes Changes; the signed card entry carries its tx id.
    page.wait_for_function("CERES_STAGE.some((entry) => entry.txId)", timeout=30_000)


def _moves(page: Page):
    """The staged card moves listed in Changes (one strip tile each)."""
    return page.locator("#checkout-panel .ch-slot[data-group-id][data-slot-index]")


def _in_flight_moves(page: Page):
    return page.locator("#checkout-panel .ch-slot.is-in-flight[data-group-id][data-slot-index]")


IN_FLIGHT_COPY = "Signed — waiting for the game to confirm."


def _count(page: Page) -> int:
    return int(page.evaluate("sessionStorage.getItem('__ir1882BroadcastCount') || '0'"))


def _test_url(base_url: str) -> str:
    return f"{base_url}?player=sample01&ir1882-guard=1"


def _leave_signing_screen(page: Page) -> None:
    """The signing screen stays up while the game confirms; its Close leads back to the staged changes."""
    close = page.locator("#checkout-panel [data-order-run-close]")
    close.wait_for(timeout=30_000)
    close.click()
    page.wait_for_function("!document.querySelector('#checkout-panel .sr-run')", timeout=30_000)


def _close_changes(page: Page) -> None:
    page.keyboard.press("Escape")
    page.locator("#checkout-panel").wait_for(state="hidden", timeout=30_000)


def _open_changes(page: Page) -> None:
    if not page.locator("#checkout-panel").is_visible():
        page.locator("#checkout-btn").dispatch_event("click")


def _records(page: Page) -> int:
    return page.evaluate("Object.keys(JSON.parse(localStorage.getItem(inFlightStoreKey()) || '{}').records || {}).length")


def test_notice_catalogue_for_reload_marker() -> None:
    """Mutation evidence: put ``served`` in a new notice; expected red: the copy guard fails."""
    codes = {
        "verification_in_flight_restored",
        "in_flight_record_expired",
        "in_flight_store_unavailable",
    }
    assert codes <= set(NOTICE_REGISTRY)
    assert all(NOTICE_REGISTRY[code]["severity"] in {"neutral", "info", "caution", "danger", "success"} for code in codes)
    assert all(word not in NOTICE_REGISTRY[code]["message"].lower() for code in codes for word in ("served", "raw"))


def test_g1_no_second_signature_and_a_reload_forgets_the_first(live_browser: tuple[Browser, str]) -> None:
    """G1. Mutation evidence: drop ``markBroadcastedChunk``; expected red: the forced attempt signs twice. Take
    'ceres:in-flight:v1:' out of refresh-reset.js; expected red: the reload restores the change and asks about it again."""
    page = _open(live_browser)
    _stage_first_available(page)
    _sign(page)
    page.evaluate("async () => { await requestOperationPreview({scope: 'portfolio'}); await confirmOperationBroadcast({scope: 'portfolio'}); }")
    settle(page)
    assert _count(page) == 1 and _records(page) == 1
    asked = []
    page.on("request", lambda request: asked.append(request.url) if "/api/op-verify" in request.url else None)
    page.on("request", lambda request: asked.clear() if request.is_navigation_request() else None)   # the page before the reload may ask once more
    page.reload()
    wait_for_board(page)
    wait_ready(page)
    settle(page)
    # Since 1.18.0 staged changes live online: the signed one stays listed until the game's answer, and cannot be signed again meanwhile.
    assert page.evaluate("CERES_STAGE.length") == 1 and _records(page) == 0
    assert asked == [] and _count(page) == 1
    page.evaluate("""async () => { await requestOperationPreview({scope: 'portfolio'}).catch(() => {});
      await confirmOperationBroadcast({scope: 'portfolio'}).catch(() => {}); }""")
    settle(page)
    assert _count(page) == 1
    page.close()


def test_g2_marker_is_written_before_verification_io(live_browser: tuple[Browser, str]) -> None:
    """G2. Mutation evidence: move ``writeInFlightRecord`` after ``fetch``; expected red: the synchronous Keychain callback sees no record."""
    browser, base_url = live_browser
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.add_init_script("""
window.__ir1882G2 = {seen: false};
window.hive_keychain = {requestBroadcast: (account, operations, key, callback) => {
  const count = Number(sessionStorage.getItem('__ir1882BroadcastCount') || '0') + 1;
  sessionStorage.setItem('__ir1882BroadcastCount', String(count));
  callback({success: true, result: {id: 'FAKE-IR1882-TX-G2'}});
  const data = JSON.parse(localStorage.getItem(inFlightStoreKey()) || '{}');
  window.__ir1882G2.seen = !!data.records?.['FAKE-IR1882-TX-G2'];
}};
""")
    page.route("**/api/op-verify*", lambda route: None)
    hide_running_constructions(page)
    page.goto(_test_url(base_url))
    wait_for_board(page)
    _stage_first_available(page)
    _sign(page)
    page.wait_for_function("window.__ir1882G2?.seen === true", timeout=30_000)
    assert _count(page) == 1
    page.close()


def test_g2b_a_second_tab_locks_the_signed_change_and_goes_on_checking(live_browser: tuple[Browser, str]) -> None:
    """Mutation evidence: drop ``restoreInFlightRecords`` from loadBoard; expected red: the second tab knows nothing of the signed change."""
    browser, base_url = live_browser
    context = browser.new_context(viewport={"width": 1400, "height": 900})
    context.add_init_script(STUB)
    context.route("**/api/op-verify*", _pending)
    try:
        page = context.new_page()
        hide_running_constructions(page)
        page.goto(_test_url(base_url))
        wait_for_board(page)
        _stage_first_available(page)
        _sign(page)
        second = context.new_page()
        hide_running_constructions(second)
        with second.expect_request("**/api/op-verify*", timeout=60_000):   # its check goes on here too
            second.goto(_test_url(base_url))
        wait_for_board(second)
        assert second.evaluate("CERES_STAGE.map((entry) => entry.txId)") == ["FAKE-IR1882-TX-1"]
        second.evaluate("async () => { await requestOperationPreview({scope: 'portfolio'}); await confirmOperationBroadcast({scope: 'portfolio'}); }")
        settle(second)
        assert _count(second) == 0 and _count(page) == 1
        assert _records(second) == 1
    finally:
        context.close()


def test_g3_marker_uses_operation_identity(live_browser: tuple[Browser, str]) -> None:
    """G3. Mutation evidence: key records by ``deed_uid`` only; expected red: another slot is stamped by the first record."""
    page = _open(live_browser)
    first_index, first_name, _ = _stage_two_slot_plot(page)
    _sign(page)
    identity = page.evaluate("""() => {
      const entry = CERES_STAGE[0];
      return {
        record: inFlightRecordForEntry(entry)?.txId || null,
        otherSlot: inFlightRecordForEntry({...entry, slot_index: entry.slot_index + 1})?.txId || null,
        otherAsset: inFlightRecordForEntry({...entry, asset_ref: String(entry.asset_ref) + '-other'})?.txId || null,
      };
    }""")
    assert identity == {"record": "FAKE-IR1882-TX-1", "otherSlot": None, "otherAsset": None}
    _leave_signing_screen(page)
    _close_changes(page)
    _stage_worker(page, first_index, first_name)
    _open_changes(page)
    _moves(page).first.wait_for()
    assert _moves(page).count() == 2
    assert _in_flight_moves(page).count() == 1
    assert _records(page) == 1
    page.close()


def test_g5_marker_is_visible_on_checkout_and_tile(live_browser: tuple[Browser, str]) -> None:
    """G5. Mutation evidence: drop ``markBroadcastedChunk``; expected red: the checkout and locked tile disappear."""
    page = _open(live_browser)
    first_index, _, _ = _stage_first_available(page)
    _sign(page)
    slot = page.evaluate("String(CERES_STAGE.find((entry) => entry.txId).slot_index)")
    _leave_signing_screen(page)
    _open_changes(page)
    signed = _in_flight_moves(page)
    signed.wait_for(timeout=30_000)
    assert signed.get_attribute("data-slot-index") == slot
    assert signed.get_attribute("data-tip-body") == IN_FLIGHT_COPY
    tile = page.locator("tr.expand-row").nth(first_index).locator(".slot-group[data-group-id='worker'] .slot-tile.is-staged.is-view-only")
    assert tile.count() == 1
    # A click on the locked tile neither undoes nor replaces the signed change.
    tile.dispatch_event("click")
    settle(page)
    assert page.evaluate("CERES_STAGE.filter((entry) => entry.txId).length") == 1
    assert tile.get_attribute("data-slot-index") == slot
    page.close()


@pytest.mark.parametrize("verdict, staged", [("domain-confirmed", 0), ("domain-mismatch", 1)])
def test_g7_confirmed_and_mismatched_verdicts_clear_store(live_browser: tuple[Browser, str], verdict: str, staged: int) -> None:
    """G7. Mutation evidence: drop either ``forgetInFlightRecord`` clear call; expected red: the corresponding record remains in localStorage."""
    state = {"value": "domain-pending"}
    page = _open(live_browser)
    page.route("**/api/op-verify*", lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps({"state": state["value"], "notices": []})))
    _stage_first_available(page)
    _sign(page)
    assert _records(page) == 1
    state["value"] = verdict
    page.wait_for_function("staged => CERES_STAGE.length === staged && !CERES_STAGE.some(entry => entry.txId)", arg=staged, timeout=45_000)
    assert _records(page) == 0
    page.close()


def test_g8_undo_all_preserves_the_signed_entry(live_browser: tuple[Browser, str]) -> None:
    """G8. Mutation evidence: remove the tx-id filter in ``undoAllCheckoutStage``; expected red: Undo all discards the signed entry."""
    page = _open(live_browser)
    _stage_first_available(page)
    _sign(page)
    _leave_signing_screen(page)
    _open_changes(page)
    undo = page.locator("button[data-checkout-action='undo-all']")
    undo.wait_for(timeout=30_000)
    assert undo.is_disabled()
    _close_changes(page)
    _stage_first_available(page)
    _open_changes(page)
    assert undo.is_enabled()
    page.once("dialog", lambda dialog: dialog.accept())
    undo.click()
    assert page.evaluate("CERES_STAGE.length") == 1
    assert page.evaluate("CERES_STAGE[0].txId") == "FAKE-IR1882-TX-1"
    page.close()


def test_g9_store_failure_does_not_break_signing(live_browser: tuple[Browser, str]) -> None:
    """G9. Mutation evidence: remove the ``writeInFlightRecord`` try/catch; expected red: the synchronous stub rejects signing instead of degrading."""
    browser, base_url = live_browser
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.add_init_script("""
const ir1882SetItem = Storage.prototype.setItem;
Storage.prototype.setItem = function(key, value) {
  if (this === window.localStorage && String(key).startsWith('ceres:in-flight:v1:')) throw new Error('storage disabled');
  return ir1882SetItem.call(this, key, value);
};
""")
    page.add_init_script(STUB)
    page.route("**/api/op-verify*", _pending)
    hide_running_constructions(page)
    page.goto(_test_url(base_url))
    wait_for_board(page)
    _stage_first_available(page)
    _sign(page)
    page.locator("#ceres-stage-toast").wait_for()
    assert "could not save the signed-change marker" in page.locator("#ceres-stage-toast").inner_text()
    page.evaluate("async () => { await requestOperationPreview({scope: 'portfolio'}); await confirmOperationBroadcast({scope: 'portfolio'}); }")
    wait_ready(page)
    settle(page)
    assert _count(page) == 1
    page.close()
