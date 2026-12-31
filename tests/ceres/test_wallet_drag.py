""": real mouse dragging of the rendered wallet picker, including images."""
import json
import subprocess
from pathlib import Path

from tests.ceres.conftest import spawn_live_ceres

OUT = Path(__file__).resolve().parents[2] / 'ci-captures'


def test_wallet_resource_row_drag_and_click():
    subprocess.run(['node', 'tests/ceres/wallet-drag.mjs'], check=True)


def test_every_wallet_balance_is_reachable_without_scrolling_sideways(monkeypatch):
    """1.15.0 replaced the scrolling icon row, which needed the mouse drag, by six group buttons and a list."""
    monkeypatch.setenv('CERES_LAND199', '1')
    monkeypatch.setenv('CERES_TEST_ISOLATED_SERVER', '1')
    with spawn_live_ceres() as (browser, base):
        for width, height in ((1200, 800), (390, 844)):
            page = browser.new_page(viewport={'width': width, 'height': height})
            page.goto(base)
            page.locator('#mobile-wallet-btn').click()
            page.wait_for_selector('#regional-dec-drawer .ww-rows .ww-row')
            assert page.locator('#regional-dec-drawer .wallet-tabs--icons').count() == 0
            groups = page.locator('#regional-dec-drawer .ww-groups button')
            assert groups.count() == 6
            for index in range(6):
                groups.nth(index).click()
                assert page.locator('#regional-dec-drawer .ww-rows .ww-row').count() > 0
                too_wide = page.evaluate("""() => [...document.querySelectorAll('#regional-dec-drawer .ww-list, #regional-dec-drawer .ww-rows, #regional-dec-drawer .ww-groups')]
                    .filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.className)""")
                assert too_wide == [], (width, index, too_wide)
            page.close()
