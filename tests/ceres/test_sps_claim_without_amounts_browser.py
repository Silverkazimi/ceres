"""The SPS claim while the game hides the amounts: one button, one wallet request, then what was paid. Real page and routes; only the outside world is replaced."""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from .conftest import log_in

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import sync_playwright  # noqa: E402

from .test_in1268_sps_claim_refresh_browser import KEYCHAIN, SAMPLE, server  # noqa: E402,F401

OUT = os.environ.get("SPS_OUT")
SETTINGS = {"active_auth_ops": [], "reward_pools": {"claim_limit": 1, "claim_limit_time": 82_800_000}}
HOLDS = """() => { const d = document.querySelector('dialog[open]');
    return !!d && [d, ...d.querySelectorAll('.ww-detail')].every(e => e.scrollWidth <= e.clientWidth + 1)
        && [...d.querySelectorAll('.dec-drawer-panel')].every(e => { const r = e.getBoundingClientRect(); return r.left >= -1 && r.right <= innerWidth + 1; }); }"""


def hide(monkeypatch, last=None):
    from ceres import claim_history, routes_wallet as rw
    from praetoria.errors import UpstreamError

    def refused(player):
        raise UpstreamError("HTTP 401 from Splinterlands API at /players/unclaimed_balances")

    monkeypatch.setattr(rw, "unclaimed_sps", refused)
    monkeypatch.setattr(rw, "_settings", lambda: SETTINGS)
    monkeypatch.setattr(claim_history, "last_claim", lambda *a, **k: last)


def holds(page):
    """The open window fits its width once it stands still: on a phone it slides in for about a third of a second."""
    page.wait_for_function(HOLDS, timeout=5000)


def shot(page, name):
    if OUT:
        page.screenshot(path=str(Path(OUT) / f"{name}.png"))


def open_sps(page, base):
    page.add_init_script(KEYCHAIN)
    log_in(page)
    page.goto(f"{base}/?player=player0008")
    page.wait_for_function("() => window.__ceresReady && window.__ceresReady.ready === true", timeout=60000)
    page.evaluate("() => import('/static/regional-dec.js').then(m => m.openWalletDrawer('SPS'))")


@pytest.mark.parametrize("width,height,fail", [(1366, 768, False), (390, 844, True)])
def test_one_approval_claims_and_then_shows_the_amount(server, monkeypatch, width, height, fail):  # noqa: F811
    up, base, _ = server(lag=None, fail=fail, indexed_after=2)
    hide(monkeypatch)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": height})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)[:200]))
        open_sps(page, base)
        sign = page.locator('[data-dec="claim:sign"]')
        sign.wait_for(timeout=30000)
        assert page.locator('[data-dec="claim:review"]').count() == 0 and sign.is_enabled()
        assert "unavailable" not in page.locator(".ww-claim").inner_text()
        holds(page)
        sign.scroll_into_view_if_needed()
        shot(page, f"open-{width}")
        sign.click()
        want = "The claim did not work" if fail else "SPS claimed"
        page.wait_for_function("t => [...document.querySelectorAll('dialog[open] .os-outcome h3')].some(h => h.textContent.trim() === t)", arg=want, timeout=40000)
        shot(page, f"after-{width}")
        text = page.evaluate(SAMPLE)["text"]
        assert ("Test reason from the game" if fail else "205.585") in text, text
        assert page.evaluate("() => window.__kc") == 1 and not errors
        holds(page)
        browser.close()


def test_waiting_time_shows_the_timer_and_holds_the_button(server, monkeypatch):  # noqa: F811
    _, base, _ = server(lag=None)
    hide(monkeypatch, datetime.now(timezone.utc) - timedelta(hours=3))
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1366, "height": 768})
        open_sps(page, base)
        page.locator("[data-countdown-until]").first.wait_for(timeout=30000)
        assert page.locator('[data-dec="claim:sign"]').count() == 0 and page.locator('[data-dec="claim:review"]').is_disabled()
        shot(page, "wait-1366")
        browser.close()
