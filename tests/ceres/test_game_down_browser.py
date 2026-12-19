""": real page, real server on the recorded fixture set; game-down message, then the board once it answers."""

NOTICE = 'Splinterlands is not answering right now (the game may be down for repairs). Ceres will keep trying and load your board when it is back.'

import json
import os
from pathlib import Path

import pytest

from tests.ceres import board_basic_recording as _recording

_SET = _recording.SET_DIR


@pytest.mark.browser
@pytest.mark.skipif(not (_SET / "fixture-manifest.json").is_file(), reason="board-basic set not recorded")
def test_browser_game_down_message_then_board_loads_when_it_answers(tmp_path, monkeypatch):
    """Real page, real server on the recorded fixture set; the capture status is forced to the 503 failure marker
    until `down` is lifted, then the real answers pass through and the board draws."""
    playwright = pytest.importorskip("playwright.sync_api")
    browsers = Path.home() / ".cache" / "ms-playwright"
    if browsers.is_dir():
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(browsers))
    from tests.ceres.fixture_live import install_routes, spawn_fixture_ceres

    shots = Path(os.environ.get("IR9566_SHOTS", tmp_path))
    shots.mkdir(parents=True, exist_ok=True)
    down = {"on": True}
    failed = {"state": "failed", "error": "Splinterlands API request failed after 3 attempts: HTTP Error 503: Service Unavailable",
              "outcome": {"code": "game_unavailable"}}

    def status(route):
        if down["on"]:
            route.fulfill(status=200, content_type="application/json", body=json.dumps(failed))
        else:
            route.fallback()

    with spawn_fixture_ceres(_SET) as base, playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            for name, size in (("desktop-1536x864", {"width": 1536, "height": 864}), ("phone-390x844", {"width": 390, "height": 844})):
                down["on"] = True
                page = browser.new_page(viewport=size)
                install_routes(page, _SET)
                page.route("**/api/capture/status*", status)
                page.goto(f"{base}/?player={_recording.PLAYER}", timeout=15_000)
                page.wait_for_function(
                    "document.querySelector('#board-loading .board-loading-text')?.textContent.startsWith('Splinterlands is not answering')",
                    timeout=20_000)
                assert page.locator("#board-loading .board-loading-text").inner_text() == NOTICE
                page.locator("#board-loading").wait_for(state="visible", timeout=10_000)
                page.screenshot(path=str(shots / f"game-down-{name}.png"))
                if name.startswith("desktop"):
                    down["on"] = False
                    page.wait_for_function("document.querySelectorAll('#plot-tbody > tr.plot-row').length > 0", timeout=90_000)
                    page.locator("#board-loading").wait_for(state="hidden", timeout=20_000)
                    assert page.locator("#plot-tbody > tr.plot-row").first.is_visible()
                page.close()
        finally:
            browser.close()

