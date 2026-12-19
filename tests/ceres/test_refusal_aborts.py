""" live-browser guards for terminal game refusals."""

from __future__ import annotations

import hashlib
import json

import pytest
from playwright.sync_api import Browser, Page

from .conftest import LIVE_PLAYER, settle, spawn_live_ceres, wait_for_board
from .s7_diagnostics import print_diagnostics_on_failure
from .stage_harness import hide_running_constructions
from .stage_harness import stage_two_distinct_workers as _stage_two_workers
from .stage_harness import stage_worker as _stage_worker


@pytest.fixture(scope="module")
def live_browser() -> tuple[Browser, str]:
    with spawn_live_ceres() as (browser, base_url):
        yield browser, base_url


def _stage_one_worker(page: Page) -> str:
    for index in range(page.locator("#plot-tbody > tr.plot-row").count()):
        try:
            deed_uid, _, _ = _stage_worker(page, index)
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
    page.goto(f"{base_url}/?player={LIVE_PLAYER}")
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
    banner = page.locator("#ceres-confirmation-banner")
    banner.wait_for(state="visible", timeout=30_000)
    page.wait_for_function(
        "document.querySelector('#ceres-confirmation-banner .ceres-pill-title')?.textContent.includes('partially completed')",
        timeout=30_000,
    )
    # Each chunk is verified on its own.
    settle(page)
    assert page.evaluate("window.__hkRefusalBroadcastCount") == 2
    assert "HK-REFUSED-TX-1" in verified and "HK-REFUSED-TX-2" in verified, verified
    # The banner says the batch was partially completed and names the batch the game refused.
    assert "partially completed" in banner.locator(".ceres-pill-title").inner_text()
    detail = banner.locator(".worksite-banner-detail").get_attribute("title")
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
    page.goto(f"{base_url}/?player={LIVE_PLAYER}")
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
    page.wait_for_function(
        "document.querySelector('#ceres-confirmation-banner .worksite-banner-detail')?.title.includes('A later game check refused this operation.')",
        timeout=30_000,
    )
    settle(page)
    assert attempts["count"] == 2
    assert page.evaluate("window.__hkRefusalBroadcastCount") == 1
    assert page_errors == []
    page.close()
