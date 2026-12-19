"""Browser-test helpers for the staged card-change tests (checkout, reload guard, verification, refusal)."""

from __future__ import annotations

import hashlib
import json
import time
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page


def _strip_constructions(value):
    if isinstance(value, dict):
        if isinstance(value.get("pending_change"), dict) and value["pending_change"].get("kind") == "worksite_change":
            value["pending_change"] = None
        if value.get("worksite_completion"):
            value["worksite_completion"] = None
        for item in value.values():
            _strip_constructions(item)
    elif isinstance(value, list):
        for item in value:
            _strip_constructions(item)
    return value


def hide_running_constructions(page) -> None:
    """Serve the board and plot reads without the recording's running worksite constructions (its finished
    feed and its building plot). Running constructions join the Changes model by design
    (static/checkout.js, constructionModel), so on the full recording the Changes button never hides and a
    signing run also signs the ready feed. Tests about the staged card changes alone install this before the
    page loads, so their stage counts, button visibility and banners are the card change's own."""

    def handle(route):
        try:
            response = route.fetch()
            content_type = response.headers.get("content-type", "")
            if response.status != 200 or "json" not in content_type:
                route.fulfill(response=response)
                return
            route.fulfill(response=response, body=json.dumps(_strip_constructions(response.json())), content_type="application/json")
        except PlaywrightError:
            if not route.request.frame.page.is_closed():
                raise  # a read the closing page no longer waits for is the only error to drop

    page.route(lambda url: urlsplit(url).path == "/api/board" or urlsplit(url).path.startswith("/api/plots/"), handle)


def expand_worker_plot(page: Page, index: int) -> None:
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


def stage_worker(page: Page, index: int, used_name: str | None = None) -> tuple[str, str, str]:
    """Stage an available worker through the picker and return its plot, name, and delta."""
    expand_worker_plot(page, index)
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
    results = expanded.locator(".inline-picker .candidate-list")
    candidate_row = ".candidate-row[data-candidate-index]"
    # Loading skeletons are also .candidate-row but have neither an index nor a Choose action.
    results.locator(f"{candidate_row}, .picker-error, .picker-empty:not([role='status'])").first.wait_for(timeout=30_000)
    candidates = results.locator(candidate_row).filter(
        has=page.locator("button.candidate-primary[data-picker-action='choose']:enabled")
    )
    candidate = next((row for row in candidates.all() if _candidate_name(row) != used_name), None)
    if candidate is None:
        expanded.get_by_role("button", name="Close picker", exact=True).click()
        raise AssertionError("this plot has no distinct selectable candidate")
    chosen_name = _candidate_name(candidate)
    chosen_delta = candidate.locator(".candidate-delta, .candidate-plot-change").first.inner_text()
    before = int(page.locator("#checkout-count").text_content() or "0")
    candidate.locator("button.candidate-primary[data-picker-action='choose']").click()
    page.locator("#checkout-btn").wait_for(state="visible", timeout=30_000)
    page.wait_for_function(
        f"document.querySelector('#checkout-count')?.textContent === '{before + 1}'", timeout=30_000
    )
    return deed_uid, chosen_name, chosen_delta


def stage_two_distinct_workers(page: Page) -> tuple[str, str]:
    first = None
    for index in range(page.locator("#plot-tbody > tr.plot-row").count()):
        try:
            deed, name, _ = stage_worker(page, index, first[1] if first else None)
        except AssertionError:
            continue
        if first:
            return first[0], deed
        first = (deed, name)
    raise AssertionError("the fixture did not expose two plots with distinct selectable workers")



def mock_signing_intent(page: Page) -> None:
    """Record a simulated intent for tests that supply fake wallet and chain responses."""
    def begin(route):
        body = route.request.post_data_json or {}
        digest = hashlib.sha256(json.dumps(body.get("operations", []), sort_keys=True).encode()).hexdigest()
        route.fulfill(json={
            "begin_token": digest[32:], "action_id": digest[:32],
            "revision": 1, "server_now": int(time.time() * 1000),
        })

    page.route("**/api/confirm/intent*", begin)
