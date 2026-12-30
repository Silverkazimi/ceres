""" (maintainer, verbatim): "redesign the wallet to basically fit under der slide
out and serve is icon picker or a disconnected modal below it with the selected
wallet. add a slide in chevron to the left. Open the selected resource when slided
in and clicked again."

Superseded 26 Dec 2026 (maintainer): the slide-out is gone. Superseded 28 Dec 2026 (maintainer): so is the wallet choice beside the sign buttons (one login). The wallet is a window opened from the header button; what stays
here is the shared wallet connection and the parts of the phone layout.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from .conftest import settle, spawn_live_ceres
from .vm_context import read_entry_source, run_in_module_context

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "ceres" / "static"
APP_JS = STATIC / "app.js"
CERES_CSS = STATIC / "ceres.css"
REGIONAL_DEC_JS = STATIC / "regional-dec.js"
WALLET_JS = STATIC / "wallet.js"
WALLET_CSS = STATIC / "wallet.css"


def test_isDesktopPanel_uses_the_shared_board_tier_helper():
    js = REGIONAL_DEC_JS.read_text(encoding="utf-8")
    assert "import { isMobileBoardTier } from './table.js';" in js
    assert "function isDesktopPanel() { return !isMobileBoardTier(); }" in js


def test_every_screen_size_draws_the_wallet_window():
    js = REGIONAL_DEC_JS.read_text(encoding="utf-8")
    render_match = re.search(r"function render\(force = false\) \{.*?\n\}\n", js, re.S)
    assert render_match, "render() source shape changed -- update this test's slice"
    body = render_match.group(0)
    assert "panel.innerHTML = windowHtml(unprovableNote);" in body   # one wallet window for every screen size
    assert "phone: !isDesktopPanel(), step: D.step" in js


def test_wallet_content_uses_the_shared_themed_scrollbar_contract():
    # () replaced the per-selector :is(...) list with one global scrollbar rule; the
    # wallet content is covered by it as long as it scrolls and does not override it.
    css = CERES_CSS.read_text(encoding="utf-8")
    shared = ":where(*), html"
    global_rule = css.split(f"{shared} {{", 1)[1].split("}", 1)[0]
    assert "scrollbar-width: thin;" in global_rule
    assert "scrollbar-color: var(--border-bright) transparent;" in global_rule
    assert ":where(*)::-webkit-scrollbar, html::-webkit-scrollbar { width: 0.5rem; height: 0.5rem; }" in css
    assert ":where(*)::-webkit-scrollbar-track, html::-webkit-scrollbar-track { background: transparent; }" in css
    assert ":where(*)::-webkit-scrollbar-thumb, html::-webkit-scrollbar-thumb {" in css
    wallet_rule = css.split(".dec-drawer-content {", 1)[1].split("}", 1)[0]
    assert "overflow-y: auto;" in wallet_rule
    assert ".dec-drawer-content::-webkit-scrollbar" not in css
    assert not re.search(r"\.dec-drawer-content[^{]*\{[^}]*scrollbar-(?:width|color)", css)


def test_node_check_touched_js_files():
    for path in (REGIONAL_DEC_JS, APP_JS, WALLET_JS):
        result = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
        assert result.returncode == 0, f"{path}: {result.stderr}"


def test_desktop_wallet_drawer_stays_open_after_stake_click():
    """: a button inside the desktop drawer must not trigger picker close."""
    dec_payload = {
        "player": "sample01",
        "regions": [{
            "region_uid": "PR-PNW-1",
            "staked": 100,
            "required": 50,
            "in_use": 0,
            "surplus": 50,
            "shortfall": 0,
        }],
        "balance": 1000,
        "signing_enabled": False,
    }
    wallet_payload = {
        "player": "sample01",
        "account": None,
        "positions": [],
        "regions": [],
        "liquidity": [],
        "staked_dec": {"overall": "100", "by_region": []},
        "issues": [],
        "resources": [],
    }
    with spawn_live_ceres() as (browser, base_url):
        page = browser.new_page(viewport={"width": 1536, "height": 730})
        page.route("**/api/dec?*", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(dec_payload)
        ))
        page.route("**/api/wallet?*", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(wallet_payload)
        ))
        page.route("**/api/wallet/rewards?*", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps({"player": "sample01"})
        ))
        page.goto(f"{base_url}/?player=sample01", wait_until="domcontentloaded")
        page.locator("#regional-dec-button").click()
        page.wait_for_function("document.querySelector('#regional-dec-drawer')?.open === true", timeout=15_000)
        page.wait_for_function("document.querySelector('.dec-drawer-content .dec-status') === null", timeout=15_000)
        assert "EVP" not in page.locator("#regional-dec-drawer .dec-drawer-content").inner_text()
        before = page.evaluate(
            """() => {
              const drawer = document.querySelector('#regional-dec-drawer');
              return {
                open: drawer?.open,
              };
            }"""
        )
        page.locator('#regional-dec-drawer .ww-views button:not([disabled])').last.click()
        settle(page)
        after = page.evaluate(
            """() => {
              const drawer = document.querySelector('#regional-dec-drawer');
              return {
                open: drawer?.open,
              };
            }"""
        )
        assert before["open"] is True and after["open"] is True, {"before": before, "after": after}
        page.close()
