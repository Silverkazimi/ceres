from __future__ import annotations

import pytest
from playwright.sync_api import Browser, Page

from .conftest import spawn_live_ceres
from .vm_context import run_in_module_context


@pytest.fixture(scope="module")
def live_browser() -> tuple[Browser, str]:
    with spawn_live_ceres() as (browser, base_url):
        yield browser, base_url


def test_pill_is_materially_larger_than_the_toast(live_browser: tuple[Browser, str]) -> None:
    """T15: reverting the pill to the .worksite-banner width/height makes this red."""
    browser, base_url = live_browser
    page: Page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.goto(base_url)
    page.evaluate(
        """
        document.body.insertAdjacentHTML('beforeend', `
          <div id="ceres-confirmation-banner" class="ceres-pill is-confirmed tone-success">
            <div class="ceres-pill-title-row"><strong class="ceres-pill-title">Confirmed in game</strong><button class="ceres-pill-dismiss">✕</button></div>
            <div class="ceres-pill-detail">3 moves applied.</div>
            <div class="ceres-pill-facts"><div class="ceres-pill-fact"><span class="ceres-pill-label">WHERE</span><span class="ceres-pill-value">001-02-013</span></div></div>
            <div class="ceres-pill-transaction"><a href="https://peakd.com/tx/example" target="_blank" rel="noopener noreferrer">View on Hive</a></div>
          </div>
          <div id="ceres-stage-toast" class="stage-toast">Confirmed in game — 3 moves applied.</div>
        `);
        """
    )
    pill_height = page.locator("#ceres-confirmation-banner").bounding_box()["height"]
    toast_height = page.locator("#ceres-stage-toast").bounding_box()["height"]
    assert pill_height >= toast_height * 4
    page.close()


def test_pills_expire_across_states_without_resetting_batch_or_reopening_same_phase() -> None:
    run_in_module_context(r"""
        let now = Date.now();
        Date.now = () => now;
        let id = 0;
        const timers = new Map();
        globalThis.setTimeout = (fn, delay) => { timers.set(++id, { fn, at: now + delay }); return id; };
        globalThis.clearTimeout = key => timers.delete(key);
        const advance = ms => {
          const until = now + ms;
          for (;;) {
            const next = [...timers].filter(([, timer]) => timer.at <= until).sort((a, b) => a[1].at - b[1].at)[0];
            if (!next) break;
            timers.delete(next[0]); now = next[1].at; next[1].fn();
          }
          now = until;
        };
        const elements = new Map();
        document.createElement = () => {
          const attrs = new Map();
          return {addEventListener() {}, setAttribute: (key, value) => attrs.set(key, value),
            getAttribute: key => attrs.get(key), style: {setProperty() {}}, classList: {add() {}}};
        };
        document.getElementById = key => elements.get(key) || null;
        document.body.appendChild = el => elements.set(el.id, el);
        const pill = () => elements.get('ceres-confirmation-banner');
        const assert = (ok, message) => { if (!ok) throw Error(message); };
        const txId = 'test-first';
        CERES_BATCH = {lines: [
          {index: 0, chunk: {txId}, state: 'is-sent', text: 'Submitted'},
          {index: 1, chunk: {txId: 'test-second'}, state: 'is-sent', text: 'Submitted'},
        ]};
        const pending = {txId, phase: 'pending', state: 'is-unresolved', waiting: true};
        setConfirmationBannerState('Awaiting confirmation', 'Pending', 'caution', pending);
        assert(!pill().hidden, 'The pending notification never opened');
        advance(12000);
        setConfirmationBannerState('Awaiting confirmation', 'Still reading', 'caution', {...pending, waiting: false});
        advance(4000);
        assert(pill().hidden, 'A render of the same phase extended the notice');
        assert(CERES_BATCH.lines.length === 2, 'Hiding the notice discarded batch tracking');
        setConfirmationBannerState('Awaiting confirmation', 'Pending again', 'caution', pending);
        assert(pill().hidden, 'The expired phase reopened');
        setConfirmationBannerState('Transaction confirmed', 'Applied', 'success', {txId});
        assert(!pill().hidden, 'The later confirmed outcome did not appear');
        assert(CERES_BATCH.lines[0].state === 'is-confirmed', 'The expired batch stopped accepting results');
        setConfirmationBannerState('Transaction confirmed', 'Applied', 'success', {txId: 'test-second'});
        advance(8000);
        assert(pill().hidden, 'The completed batch did not auto-dismiss');
        CERES_BATCH = null;
        setConfirmationBannerState('Transaction failed', 'Refused', 'danger');
        assert(!pill().hidden, 'A new failure inherited an expired transaction');
        advance(16000);
        assert(pill().hidden, 'The failure did not auto-dismiss');
        const time = new Date(now).toISOString();
        const notice = confirmNoticeFor({id: 'test-recovered-expiry', orphan: true,
          state: 'refused', error: 'Game refusal', since: time, updatedAt: time});
        assert(notice && !elements.get('ceres-confirm-notices').hidden, 'Recovered notice never opened');
        advance(16000);
        assert(elements.get('ceres-confirm-notices').hidden, 'The recovered notice did not expire');
    """)
