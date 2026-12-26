""" (maintainer, verbatim): "redesign the wallet to basically fit under der slide
out and serve is icon picker or a disconnected modal below it with the selected
wallet. add a slide in chevron to the left. Open the selected resource when slided
in and clicked again."

Superseded 26 Dec 2026 (maintainer): the slide-out is gone. The wallet is a window opened from the header button; what stays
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


def test_wallet_switcher_state_is_per_surface_and_connection_pending_keeps_keychain_escape():
    js = WALLET_JS.read_text(encoding="utf-8")
    css = WALLET_CSS.read_text(encoding="utf-8")
    assert "const controlStates = new Map();" in js
    assert "walletControlsHtml(el.dataset.walletAccount, el.dataset.walletControlsId)" in js
    assert "state = controlState(controls.dataset.walletControlsId)" in js
    assert "const expandedControlIds = new Set(" in js
    assert "expandedControlIds.has(el.dataset.walletControlsId)" in js
    assert "connectHiveAuth(walletAccount(), controls.dataset.walletControlsId)" in js
    assert "pending?.action === 'broadcast'" in js
    assert "if (pending?.action === 'connect' && kind === 'keychain') finishPending({ type: 'cancelled' });" in js
    assert "document.querySelectorAll('.wallet-controls').forEach(layoutDrawer);" in js
    assert "max-block-size: var(--wallet-drawer-max-block-size, calc(100dvh - 1rem));" in css


def _install_wallet_test_controls(page, *, clipped: bool = False):
    page.evaluate(
        """(clipped) => {
          document.querySelectorAll('.wallet-controls, [data-wallet-test-panel]').forEach((el) => el.remove());
          // Same markup as walletControlsHtml() (wallet.js): the module finds the drawer and its
          // content by their data-wallet-drawer* attributes.
          const control = id => `<span class="wallet-sign-pair" data-wallet-test="${id}"><section class="wallet-controls" data-wallet-account="sample01" data-wallet-controls-id="fixture-${id}">
            <button type="button" class="hm-btn ceres-btn ceres-btn--secondary wallet-toggle" data-wallet-toggle aria-expanded="false" aria-controls="fixture-panel-${id}">Wallet</button>
            <div class="wallet-drawer" data-wallet-drawer data-wallet-drawer-anchor data-wallet-drawer-arrow id="fixture-panel-${id}" inert><div class="wallet-drawer-body" data-wallet-drawer-content><div class="wallet-providers">
              <button type="button" class="hm-btn ceres-btn ceres-btn--choice" data-wallet-select="keychain" aria-pressed="false">Hive Keychain</button>
              <button type="button" class="hm-btn ceres-btn ceres-btn--choice" data-wallet-select="hiveauth" aria-pressed="false">Connect HiveAuth</button>
            </div></div></div></section></span>`;
          // at this 1200px viewport the board's fixed bottom action bar (<=1279px) covers the
          // lowest ~4rem, so the clipping panel sits above it
          if (clipped) {
            document.body.insertAdjacentHTML('beforeend', `<div data-wallet-test-panel class="harvest-panel" style="position:fixed;left:40px;bottom:96px;width:420px;height:220px;min-width:0;max-width:none;max-height:none;overflow:hidden;"><div style="position:absolute;left:150px;bottom:8px;">${control('clip')}</div></div>`);
          } else {
            document.body.insertAdjacentHTML('beforeend', `<div data-wallet-test-panel style="position:fixed;left:40px;top:calc(var(--ceres-header-height, 80px) + 20px);display:flex;align-items:flex-start;gap:24rem;">${control('a')}${control('b')}</div>`);
          }
        }""",
        clipped,
    )


def test_wallet_switcher_live_surfaces_and_hiveauth_escape():
    with spawn_live_ceres() as (browser, base_url):
        page = browser.new_page(viewport={"width": 1200, "height": 730})
        page.add_init_script(
            """(() => {
              window.hive_keychain = { requestBroadcast() {} };
              window.Worker = class {
                postMessage(message) {
                  if (message.action === 'connect') setTimeout(() => this.onmessage?.({ data: {
                    id: message.id, type: 'auth-wait', link: '#hiveauth',
                    svg: '<svg xmlns="http://www.w3.org/2000/svg" width="180" height="180"></svg>'
                  } }), 0);
                }
                terminate() {}
              };
            })()"""
        )
        page.goto(f"{base_url}/?player=sample01", wait_until="domcontentloaded")
        _install_wallet_test_controls(page)
        fixture_hit = page.evaluate(
            """() => {
              const button = document.querySelector('[data-wallet-test="a"] [data-wallet-toggle]');
              const rect = button.getBoundingClientRect();
              const top = document.elementFromPoint((rect.left + rect.right) / 2, (rect.top + rect.bottom) / 2);
              const header = document.querySelector('header.board-header')?.getBoundingClientRect();
              return {
                buttonTop: rect.top,
                headerBottom: header?.bottom,
                targetOrDescendant: top === button || button.contains(top),
              };
            }"""
        )
        assert fixture_hit["buttonTop"] > fixture_hit["headerBottom"] and fixture_hit["targetOrDescendant"], fixture_hit
        page.locator('[data-wallet-test="a"] [data-wallet-toggle]').click()
        before = page.evaluate(
            """() => [...document.querySelectorAll('[data-wallet-test]')].map((el) => ({
              id: el.dataset.walletTest,
              expanded: el.querySelector('[data-wallet-toggle]')?.getAttribute('aria-expanded'),
            }))"""
        )
        page.locator('[data-wallet-test="a"] [data-wallet-select="hiveauth"]').click()
        page.locator('[data-wallet-test="a"] .wallet-qr').wait_for(timeout=5000)
        # While the connect request is shown the drawer is about that request only: no Keychain
        # choice, and the request's close button is the escape (it cancels the request).
        pending = page.evaluate(
            """() => ({
              keychainOffered: Boolean(document.querySelector('[data-wallet-test="a"] [data-wallet-select="keychain"]')),
              escapeEnabled: document.querySelector('[data-wallet-test="a"] [data-wallet-close]')?.disabled === false,
              requestVisible: Boolean(document.querySelector('[data-wallet-test="a"] .wallet-request')),
            })"""
        )
        assert before == [{"id": "a", "expanded": "true"}, {"id": "b", "expanded": "false"}], before
        assert pending == {"keychainOffered": False, "escapeEnabled": True, "requestVisible": True}, pending
        page.locator('[data-wallet-test="a"] [data-wallet-close]').click()
        page.locator('[data-wallet-test="a"] .wallet-request').wait_for(state="detached", timeout=5000)
        page.locator('[data-wallet-test="a"] [data-wallet-select="keychain"]').click()
        after = page.evaluate(
            """() => ({
              provider: localStorage.getItem('ceres.wallet-provider:sample01'),
              requestVisible: Boolean(document.querySelector('[data-wallet-test="a"] .wallet-request')),
              expanded: [...document.querySelectorAll('[data-wallet-test]')].map((el) =>
                el.querySelector('[data-wallet-toggle]')?.getAttribute('aria-expanded')),
            })"""
        )
        assert after == {"provider": "keychain", "requestVisible": False, "expanded": ["true", "false"]}, after
        page.locator('[data-wallet-test="b"] [data-wallet-toggle]').click()
        both_open = page.evaluate(
            """() => [...document.querySelectorAll('[data-wallet-test]')].map((el) =>
              el.querySelector('[data-wallet-toggle]')?.getAttribute('aria-expanded'))"""
        )
        assert both_open == ["true", "true"], both_open
        page.mouse.click(5, 5)
        page.wait_for_function(
            """() => [...document.querySelectorAll('[data-wallet-test]')].every((el) =>
              el.querySelector('[data-wallet-toggle]')?.getAttribute('aria-expanded') === 'false')"""
        )
        page.close()


def test_wallet_hiveauth_drawer_stays_inside_clipping_surface_live():
    with spawn_live_ceres() as (browser, base_url):
        page = browser.new_page(viewport={"width": 1200, "height": 730})
        page.add_init_script(
            """(() => {
              window.hive_keychain = { requestBroadcast() {} };
              window.Worker = class {
                postMessage(message) {
                  if (message.action === 'connect') setTimeout(() => this.onmessage?.({ data: {
                    id: message.id, type: 'auth-wait', link: '#hiveauth',
                    svg: '<svg xmlns="http://www.w3.org/2000/svg" width="220" height="220"></svg>'
                  } }), 0);
                }
                terminate() {}
              };
            })()"""
        )
        page.goto(f"{base_url}/?player=sample01", wait_until="domcontentloaded")
        _install_wallet_test_controls(page, clipped=True)
        page.locator('[data-wallet-test="clip"] [data-wallet-toggle]').click()
        page.locator('[data-wallet-test="clip"] [data-wallet-select="hiveauth"]').click()
        page.locator('[data-wallet-test="clip"] .wallet-qr').wait_for(timeout=5000)
        geometry = page.evaluate(
            """() => {
              const panel = document.querySelector('[data-wallet-test-panel]');
              const drawer = document.querySelector('[data-wallet-test="clip"] .wallet-drawer');
              const p = panel.getBoundingClientRect();
              const d = drawer.getBoundingClientRect();
              return {
                upward: document.querySelector('[data-wallet-test="clip"] .wallet-controls').classList.contains('is-upward'),
                inside: d.top >= p.top && d.bottom <= p.bottom && d.left >= p.left && d.right <= p.right,
                panel: { top: p.top, bottom: p.bottom, left: p.left, right: p.right },
                drawer: { top: d.top, bottom: d.bottom, left: d.left, right: d.right },
              };
            }"""
        )
        assert geometry["upward"] is True, geometry
        assert geometry["inside"] is True, geometry
        page.mouse.click(5, 5)
        page.wait_for_function(
            "document.querySelector('[data-wallet-test=clip] [data-wallet-toggle]')?.getAttribute('aria-expanded') === 'false'"
        )
        page.close()


def test_real_harvest_wallet_drawer_survives_hiveauth_rerender_live():
    with spawn_live_ceres() as (browser, base_url):
        page = browser.new_page(viewport={"width": 1536, "height": 900})
        page.add_init_script(
            """(() => {
              window.hive_keychain = { requestBroadcast() {} };
              window.Worker = class {
                postMessage(message) {
                  if (message.action === 'connect') setTimeout(() => this.onmessage?.({ data: {
                    id: message.id, type: 'auth-wait', link: '#hiveauth',
                    svg: '<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"180\" height=\"180\"></svg>'
                  } }), 0);
                }
                terminate() {}
              };
            })()"""
        )
        page.goto(f"{base_url}/?player=sample01", wait_until="domcontentloaded")
        page.wait_for_function("document.querySelectorAll('[data-deed-uid]').length > 0", timeout=30000)
        page.locator('#harvest-btn').click()
        panel = page.locator('#harvest-modal-overlay .harvest-panel')
        panel.wait_for(timeout=10000)
        toggle = panel.locator('[data-wallet-toggle]')
        toggle.click()
        panel.locator('.wallet-drawer.is-open').wait_for(timeout=5000)
        settle(page)
        before = page.evaluate(
            """() => {
              const button = document.querySelector('#harvest-modal-overlay [data-wallet-select="keychain"]');
              const r = button.getBoundingClientRect();
              const x = (r.left + r.right) / 2;
              const y = (r.top + r.bottom) / 2;
              const raw = document.elementFromPoint(x, y);
              return {x, y, raw: raw?.tagName || null, closest: raw?.closest('[data-wallet-select="keychain"]') === button, drawerOpen: document.querySelector('#harvest-modal-overlay .wallet-drawer')?.classList.contains('is-open')};
            }"""
        )
        assert before["drawerOpen"] is True and before["closest"] is True, before
        panel.locator('[data-wallet-select="hiveauth"]').click()
        panel.locator('.wallet-qr').wait_for(state="attached", timeout=5000)
        settle(page)
        # While the HiveAuth connect request is shown the drawer is about that request only
        # (no Keychain choice, wallet.js walletControlsHtml); its escape is the request's own
        # close (cancel) button, which must still be the hit target at its centre.
        after = page.evaluate(
            """() => {
              const button = document.querySelector('#harvest-modal-overlay [data-wallet-close]');
              const r = button.getBoundingClientRect();
              const x = (r.left + r.right) / 2;
              const y = (r.top + r.bottom) / 2;
              const raw = document.elementFromPoint(x, y);
              return {x, y, raw: raw?.tagName || null, closest: raw?.closest('[data-wallet-close]') === button, drawerOpen: document.querySelector('#harvest-modal-overlay .wallet-drawer')?.classList.contains('is-open')};
            }"""
        )
        assert after["drawerOpen"] is True and after["closest"] is True, after
        page.close()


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
