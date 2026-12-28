""" / : every state of the SPS claim window keeps its text and buttons inside its box, at 1536x864, 390x844 and
360x800: before sign (review), waiting for the wallet, confirming, the result card with the payout split, the late card
('Claim not confirmed') and the rejected card.

Same real-path harness as test_in1268_sps_claim_refresh_browser (real index.html, static modules and create_app routes;
only the game, the validator and window.hive_keychain are replaced). Real seconds, no fake clock. Set IR9585_OUT to a
folder to save one screenshot per state and width plus the measurements.
: no paragraph, note, wallet wait line or operation disclosure in any state except the rejection reason."""
import json
import os
import time
from pathlib import Path

import pytest

from .conftest import log_in

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import sync_playwright  # noqa: E402

from tests.ceres.test_in1268_sps_claim_refresh_browser import TX, server  # noqa: E402,F401 (server is the fixture)

OUT = Path(os.environ["IR9585_OUT"]) if os.environ.get("IR9585_OUT") else None
SIZES = [(1536, 864), (390, 844), (360, 800)]

# The wallet answers after 200 ms, or never while window.__kcHold is set (the "waiting for the wallet" state).
KEYCHAIN = """
window.hive_keychain = {
  requestHandshake(cb) { cb && cb(); },
  requestBroadcast(account, ops, key, cb) {
    if (window.__kcHold) { window.__kcCb = cb; return; }
    setTimeout(() => cb({ success: true, result: { id: '%s' } }), 200);
  },
};
""" % TX

# Overflow = a visible box inside the claim card ends right of / below the card, the card ends outside the drawer panel
# or the card, its flow or the drawer content scrolls sideways.
MEASURE = """() => {
  const d = document.querySelector('dialog[open]');
  const flow = d && d.querySelector('.ww-detail .os-outcome');
  if (!flow) return { missing: true };
  const card = flow;
  const panel = d.querySelector('.dec-drawer-panel') || d;
  const content = d.querySelector('.dec-drawer-content');
  const box = card.getBoundingClientRect(), pbox = panel.getBoundingClientRect();
  const name = e => e.tagName.toLowerCase() + (e.className && typeof e.className === 'string' ? '.' + e.className.trim().split(/\\s+/).join('.') : '')
    + (e.dataset && e.dataset.dec ? `[${e.dataset.dec}]` : '');
  const bad = [];
  for (const e of [flow, ...flow.querySelectorAll('*')]) {
    const r = e.getBoundingClientRect();
    if (e.closest('.os-outcome-foot')) {   // on a phone the buttons sit in the bar at the bottom of the screen
      if (r.width && (r.right > innerWidth + 0.5 || r.left < -0.5 || r.bottom > innerHeight + 0.5)) bad.push({ el: name(e) + ' off screen' });
      continue;
    }
    if (!r.width || !r.height || getComputedStyle(e).visibility === 'hidden') continue;   // the closed wallet menu keeps its box
    if (r.right > box.right + 0.5 || r.bottom > box.bottom + 0.5 || r.left < box.left - 0.5)
      bad.push({ el: name(e), right: Math.round(r.right - box.right), bottom: Math.round(r.bottom - box.bottom), left: Math.round(box.left - r.left), text: (e.textContent || '').trim().slice(0, 60) });
  }
  if (box.right > pbox.right + 0.5 || box.left < pbox.left - 0.5) bad.push({ el: 'card outside panel', right: Math.round(box.right - pbox.right), left: Math.round(pbox.left - box.left) });
  for (const [label, e] of [['flow', flow], ['card', card], ['content', content]])
    if (e && e.scrollWidth > e.clientWidth + 1) bad.push({ el: `${label} scrolls sideways`, scrollWidth: e.scrollWidth, clientWidth: e.clientWidth });
  const extra = [...flow.querySelectorAll('.os-outcome-body > p, .wallet-meta, details')].filter(e => !e.closest('.wallet-controls') && e.getBoundingClientRect().height > 0).map(e => name(e) + ': ' + e.textContent.replace(/\\s+/g, ' ').trim().slice(0, 80));
  return { heading: flow.querySelector('h3')?.textContent.trim(), cls: flow.className, bad, extra };
}"""


def measure_all(pg, state, results):
    for w, h in SIZES:
        pg.set_viewport_size({"width": w, "height": h})
        pg.wait_for_timeout(450)
        pg.evaluate("() => document.querySelector('dialog[open] .ww-detail .os-outcome')?.scrollIntoView({ block: 'start' })")
        pg.wait_for_timeout(150)
        m = pg.evaluate(MEASURE)
        results[f"{state}@{w}"] = m
        if OUT:
            OUT.mkdir(parents=True, exist_ok=True)
            pg.screenshot(path=str(OUT / f"{state}-{w}.png"))
    pg.set_viewport_size({"width": SIZES[0][0], "height": SIZES[0][1]})


def open_claim(pg, base, hold=False):
    pg.add_init_script(KEYCHAIN)
    log_in(pg)
    if hold:
        pg.add_init_script("window.__kcHold = true;")
    pg.goto(f"{base}/?player=player0006")
    pg.wait_for_function("() => window.__ceresReady && window.__ceresReady.ready === true", timeout=60000)
    pg.evaluate("() => import('/static/regional-dec.js').then(m => m.openWalletDrawer('SPS'))")
    pg.wait_for_selector('[data-dec="claim:review"]', timeout=15000)
    pg.click('[data-dec="claim:review"]')
    pg.wait_for_selector('[data-dec="claim:sign"]', timeout=15000)


def heading(pg):
    return pg.evaluate("() => document.querySelector('dialog[open] .ww-detail .os-outcome h3')?.textContent.trim() || null")


def wait_heading(pg, want, seconds):
    end = time.time() + seconds
    while time.time() < end:
        if heading(pg) in want: return heading(pg)
        pg.wait_for_timeout(200)
    raise AssertionError(f"never reached {want}; last {heading(pg)}")


def run(server, cases):
    results = {}
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        for kw, steps in cases:
            _, base, _ = server(**kw)
            pg = b.new_page(viewport={"width": SIZES[0][0], "height": SIZES[0][1]})
            open_claim(pg, base, hold=steps[0] == "asked")
            for state in steps:
                if state == "review":
                    pass
                elif state == "asked":
                    pg.click('[data-dec="claim:sign"]'); wait_heading(pg, ["Approve the claim in your wallet"], 10)
                elif state == "confirming":
                    pg.click('[data-dec="claim:sign"]'); wait_heading(pg, ["Waiting for the game"], 10)
                elif state == "late":
                    wait_heading(pg, ["Not confirmed yet"], 60)
                elif state == "claimed":
                    pg.click('[data-dec="claim:sign"]'); wait_heading(pg, ["SPS claimed"], 30)
                    # the split rows follow when the validator shows the payout (real lag: about 33 s after the claim)
                    pg.wait_for_function("() => /To SPS delegators/.test(document.querySelector('dialog[open] .ww-detail .os-outcome')?.textContent || '')", timeout=60000)
                elif state == "rejected":
                    pg.click('[data-dec="claim:sign"]'); wait_heading(pg, ["The claim did not work"], 30)
                measure_all(pg, state, results)
            pg.close()
        b.close()
    if OUT:
        (OUT / "measurements.json").write_text(json.dumps(results, indent=1))
    return results


def test_every_claim_window_state_fits_its_box(server):
    results = run(server, [
        ({"lag": None}, ["review", "claimed"]),
        ({"lag": None}, ["asked"]),
        ({"lag": None, "indexed_after": 1000}, ["confirming", "late"]),
        ({"lag": None, "fail": True}, ["rejected"]),
    ])
    states = {"review", "asked", "confirming", "late", "claimed", "rejected"}
    assert {k.split("@")[0] for k in results} == states, sorted(results)
    assert not any(m.get("missing") for m in results.values()), results
    broken = {k: m["bad"] for k, m in results.items() if m["bad"]}
    assert not broken, json.dumps(broken, indent=1)
    # wallet window of 2026-12-26: at most one line of text in any state; the rejected box shows the game's reason.
    for k, m in results.items():
        assert len(m["extra"]) <= 1, (k, m["extra"])
    assert "Test reason from the game" in results["rejected@390"]["extra"][0]
