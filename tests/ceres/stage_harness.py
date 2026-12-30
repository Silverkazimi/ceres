"""Browser-test helpers for the staged card-change tests (checkout, reload guard, verification, refusal)."""

from __future__ import annotations

import json
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError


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


def changes_result(page, title: str, *, text: str = "", rows: list[str] | None = None, timeout: int = 45_000):
    """Wait until the signing screen in Changes has ended with `title`, `text` in the line below it and `rows` as the
    results in its list (only drawn for several transactions). Returns the screen; its `data-tone` is good, wait or bad.

    Since 1.16.3 this screen shows every result of a signature given from Changes; the pop-up pill never repeats it."""
    run = page.locator("#checkout-panel .sr-run")
    try:
        page.wait_for_function("""([title, text, rows]) => {
            const panel = document.querySelector('#checkout-panel'), run = panel?.querySelector('.sr-run');
            return !!run && run.querySelector('.sr-state h3').innerText.trim() === title && (run.querySelector('.sr-state p')?.innerText || '').includes(text)
              && (!rows || JSON.stringify([...run.querySelectorAll('.sr-row em')].map(el => el.innerText.trim())) === JSON.stringify(rows))
              && !!panel.querySelector('[data-order-run-close]'); }""", arg=[title, text, rows], timeout=timeout)
    except PlaywrightTimeoutError as error:
        shown = page.evaluate("() => [...document.querySelectorAll('#checkout-panel, #ceres-confirmation-banner')].map(el => el.innerText)")
        raise AssertionError(f"Changes never reported {title!r} {text!r} {rows}; it shows {shown}") from error
    assert page.locator("#ceres-confirmation-banner:visible").count() == 0, "the pop-up repeats the result shown in Changes"
    return run
