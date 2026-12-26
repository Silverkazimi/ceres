""" live-browser guards for terminal game refusals."""

from __future__ import annotations

import hashlib
import json

import pytest
from playwright.sync_api import Browser, Page

from .conftest import settle, spawn_live_ceres, wait_for_board
from .s7_diagnostics import print_diagnostics_on_failure
from .stage_harness import changes_result, hide_running_constructions


@pytest.fixture(scope="module")
def live_browser() -> tuple[Browser, str]:
    with spawn_live_ceres() as (browser, base_url):
        yield browser, base_url


def _expand(page: Page, index: int) -> None:
    row = page.locator("#plot-tbody > tr.plot-row").nth(index)
    if row.locator("xpath=following-sibling::tr[1]").evaluate("node => node.style.display") == "none":
        row.click()
    page.locator("tr.expand-row").nth(index).locator(".slot-editor").wait_for(timeout=30_000)
    # The editor first draws a loading skeleton (view-only empty tiles with a spinner)
    # until the plot's details arrive; only then are its empty slots real.
    page.wait_for_function(
        f"!document.querySelectorAll('tr.expand-row')[{index}]?.querySelector('.slot-editor .slot-loading-spinner')",
        timeout=30_000,
    )


def _candidate_name(candidate) -> str:
    return candidate.locator(".candidate-name").evaluate(
        "element => element.firstChild?.textContent?.trim() || element.textContent.trim()"
    )


def _stage_worker(page: Page, index: int, used_name: str | None = None) -> tuple[str, str]:
    _expand(page, index)
    row = page.locator("#plot-tbody > tr.plot-row").nth(index)
    deed_uid = row.get_attribute("data-deed-uid")
    assert deed_uid
    expanded = page.locator("tr.expand-row").nth(index)
    worker = expanded.locator(".slot-group[data-group-id='worker']")
    if int(worker.locator(".slot-group-count").inner_text().split("/")[1]) == 0:
        raise AssertionError("selected plot has no worker capacity")
    empty = worker.locator(".slot-grid > .slot-tile-cell > .slot-tile.is-empty:not(.is-view-only)").first
    assert empty.count() == 1
    with page.expect_request("**/api/plots/*/candidates*"):
        empty.click()
    expanded.locator(".candidate-row:not(.is-ghost)").first.wait_for(timeout=30_000)
    candidates = expanded.locator(".candidate-row").filter(
        has=page.locator("button.candidate-primary[data-picker-action='choose']:enabled")
    )
    candidate = next((row for row in candidates.all() if _candidate_name(row) != used_name), None)
    if candidate is None:
        expanded.get_by_role("button", name="Close picker", exact=True).click()
        raise AssertionError("this plot has no distinct selectable candidate")
    chosen_name = _candidate_name(candidate)
    before = int(page.locator("#checkout-count").text_content() or "0")
    candidate.locator("button.candidate-primary[data-picker-action='choose']").click()
    page.locator("#checkout-btn").wait_for(state="visible", timeout=30_000)
    page.wait_for_function(
        f"document.querySelector('#checkout-count')?.textContent === '{before + 1}'", timeout=30_000,
    )
    return deed_uid, chosen_name


def _stage_two_workers(page: Page) -> tuple[str, str]:
    first_index = None
    first_deed = None
    first_name = None
    for index in range(page.locator("#plot-tbody > tr.plot-row").count()):
        try:
            first_deed, first_name = _stage_worker(page, index)
            first_index = index
            break
        except AssertionError:
            continue
    assert first_index is not None and first_deed and first_name
    for index in range(first_index + 1, page.locator("#plot-tbody > tr.plot-row").count()):
        try:
            second_deed, _ = _stage_worker(page, index, first_name)
            return first_deed, second_deed
        except AssertionError:
            continue
    raise AssertionError("live snapshot did not expose two plots with worker capacity")


def _stage_one_worker(page: Page) -> str:
    for index in range(page.locator("#plot-tbody > tr.plot-row").count()):
        try:
            deed_uid, _ = _stage_worker(page, index)
            return deed_uid
        except AssertionError:
            continue
    raise AssertionError("live snapshot did not expose a plot with worker capacity")


def _two_chunk_preview(deed_a: str, deed_b: str) -> dict:
    def operation(deed_uid: str) -> list:
        return [
            "custom_json",
            {
                "id": "sm_stake_change",
                "json": json.dumps({"deed_uid": deed_uid, "stake": {"cards": [{"card_uid": "CARD-1"}]}, "unstake": {"cards": []}, "n": hashlib.sha256(deed_uid.encode()).hexdigest()[:16]}),
                "required_auths": [],
                "required_posting_auths": ["sample01"],
            },
        ]

    return {
        "account": "sample01",
        "chunks": [{"operations": [operation(deed_a)]}, {"operations": [operation(deed_b)]}],
    }


def _one_chunk_preview(deed_uid: str) -> dict:
    return {
        "account": "sample01",
        "chunks": [{"operations": _two_chunk_preview(deed_uid, deed_uid)["chunks"][0]["operations"]}],
    }


def _counting_keychain() -> str:
    return """
        window.__hkRefusalBroadcastCount = 0;
        window.hive_keychain = {requestBroadcast: (account, operations, key, callback) => {
          window.__hkRefusalBroadcastCount += 1;
          callback({success: true, result: {id: `HK-REFUSED-TX-${window.__hkRefusalBroadcastCount}`}});
        }};
    """


@print_diagnostics_on_failure
def test_game_refusal_of_first_chunk_still_sends_and_verifies_later_chunks(live_browser: tuple[Browser, str]) -> None:
    """Owner ruling : the game refusing chunk 1 does NOT stop chunk 2 (: the next wallet
    prompt opens at once, before any game verdict; this replaces the older rule that a game refusal stops
    the next chunk). Chunk 2 is sent, verified on its own, and the result says the batch was partially
    completed and names the batch the game refused. A wallet cancel still stops later chunks (covered in
    test_live_checkout)."""
    browser, base_url = live_browser
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.add_init_script(_counting_keychain())
    hide_running_constructions(page)
    page.goto(base_url)
    wait_for_board(page)
    deed_a, deed_b = _stage_two_workers(page)
    page.route(
        "**/api/op-preview*",
        lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(_two_chunk_preview(deed_a, deed_b))),
    )
    refusal_reason = "The plot no longer has room for this worker."
    verified: list[str] = []

    def verify(route) -> None:
        tx_id = route.request.post_data_json.get("tx_id")
        verified.append(tx_id)
        if tx_id == "HK-REFUSED-TX-1":
            body = {
                "state": "game-refused",
                "game": {"evidence": {"reason": refusal_reason}},
                "notices": [{
                    "code": "verification_game_refused", "kind": "verification",
                    "severity": "danger", "blocking": "repeat", "reason": refusal_reason,
                    "message": f"The game refused this operation: {refusal_reason}", "aria": "assertive",
                }],
            }
        else:
            body = {"state": "domain-pending", "notices": []}
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    page.route("**/api/op-verify*", verify)
    page.locator("#checkout-btn").click()
    panel = page.locator("#checkout-panel")
    panel.locator(".op-preview-review").wait_for(timeout=30_000)
    panel.locator("button[data-op-action='confirm']").click()
    # Chunk 2 is still sent although the game refused chunk 1.
    page.wait_for_function("window.__hkRefusalBroadcastCount === 2", timeout=30_000)
    status = changes_result(page, "Batch partially completed")
    # Each chunk is verified on its own.
    settle(page)
    assert page.evaluate("window.__hkRefusalBroadcastCount") == 2
    assert "HK-REFUSED-TX-1" in verified and "HK-REFUSED-TX-2" in verified, verified
    # The banner says the batch was partially completed and names the batch the game refused.
    assert "tone-danger" in status.get_attribute("class")
    detail = status.locator("small").get_attribute("title")
    assert "Transaction 1 of 2" in detail and "refused" in detail, detail
    assert "Transaction 2 of 2" not in detail, detail
    page.close()


@print_diagnostics_on_failure
def test_polled_game_refusal_is_handled_without_an_unhandled_rejection(
    live_browser: tuple[Browser, str],
) -> None:
    """The scheduled re-check consumes the terminal refusal after the maintainer sees it."""
    browser, base_url = live_browser
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.add_init_script("window.__ceresOperationPollSchedule = [10];")
    page.add_init_script(_counting_keychain())
    page_errors: list[str] = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    hide_running_constructions(page)
    page.goto(base_url)
    wait_for_board(page)
    deed_a = _stage_one_worker(page)
    page.route(
        "**/api/op-preview*",
        lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(_one_chunk_preview(deed_a))),
    )
    attempts = {"count": 0}
    refusal_reason = "A later game check refused this operation."

    def verify(route) -> None:
        attempts["count"] += 1
        if attempts["count"] == 1:
            body = {"state": "domain-pending", "notices": [{
                "code": "verification_pending", "kind": "verification", "severity": "caution",
                "blocking": "repeat", "message": "Still waiting for the game.",
            }]}
        else:
            body = {"state": "game-refused", "game": {"evidence": {"reason": refusal_reason}}, "notices": [{
                "code": "verification_game_refused", "kind": "verification", "severity": "danger",
                "blocking": "repeat", "reason": refusal_reason,
                "message": f"The game refused this operation: {refusal_reason}", "aria": "assertive",
            }]}
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    page.route("**/api/op-verify*", verify)
    page.locator("#checkout-btn").click()
    panel = page.locator("#checkout-panel")
    panel.locator(".op-preview-review").wait_for(timeout=30_000)
    panel.locator("button[data-op-action='confirm']").click()
    page.wait_for_function("window.__hkRefusalBroadcastCount === 1", timeout=30_000)
    # The banner shortens its visible detail line; the full refusal text is the line's tooltip.
    status = changes_result(page, "The game refused this operation")
    assert refusal_reason in status.locator("small").get_attribute("title")
    settle(page)
    assert attempts["count"] == 2
    assert page.evaluate("window.__hkRefusalBroadcastCount") == 1
    assert page_errors == []
    page.close()
