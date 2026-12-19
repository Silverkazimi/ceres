""": the routing window froze the page for about 11 s after every re-render.

Cause (work/notes/-no-keychain/trace.md): every patch re-created the token icons, each icon's load event ran the
overlay's capture listener, and each run of drawRoutePointers removed the pointer svg, measured, and inserted a new one, so
every measure forced a whole-page style pass. These tests load the real routing-window.js and ceres.css in Chromium on an
invented window (no server, no board) and pin the three fixed seams:
- a patch keeps the icon <img> elements (no new load events),
- a burst of load or scroll events gives one pointer redraw per frame,
- a redraw with nothing moved writes nothing, and a moved pointer is updated in the same svg.
"""
import base64
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.browser
playwright = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "ceres" / "static"
ORIGIN = "http://ceres.test"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=")
PAGE = """<!doctype html><html><head><meta charset="utf-8"><link rel="stylesheet" href="/static/ceres.css"></head><body>
<div id="harvest-modal-overlay" class="harvest-overlay"><div class="harvest-panel is-r3" role="dialog"><div class="hm-body"></div>
<footer class="hm-foot"><span class="hm-btns r3-modal-actions"></span></footer></div></div></body></html>"""

SETUP = """async () => {
  await import('/static/transaction-queue.js');   // the page's own module order: app.js imports it first (wallet.js reads board.js at load)
  const W = await import('/static/routing-window.js');
  const icon = (n) => `<img class="r3-art" src="/static/ir9581-icon-${n}.png" alt="">`;
  const html = ({ status = 'Ready to sign', confirmed = [] } = {}) => {
    const ops = [0, 1, 2, 3];
    const chips = ops.map(i => `<div class="r3-route-chip is-selected${confirmed.includes(i) ? ' is-confirmed' : ''}" data-r3-operation-ref="op${i}" role="button" tabindex="0">`
      + `<span class="r3-route-name">${icon(i)}<span class="r3-from">Route ${i}</span>${icon('dec')}</span></div>`).join('');
    const flows = ops.map(i => `<div class="r3-flowline" data-r3-operation="op${i}" style="block-size:60px">${icon(i)}<span>Sale ${i}</span>${icon('dec')}</div>`).join('');
    return `<section class="r3-window" data-r3-bundle="b1" aria-label="Harvest routing run"><div class="r3-summary"><strong>4 fixed</strong>`
      + `<span class="r3-summary-status" role="status"><span class="r3-status-message">${status}</span></span></div>`
      + `<div class="r3-flow-layout"><div class="r3-route-col"><div class="r3-route-index">${chips}</div></div>`
      + `<div class="r3-flow-stage"><div class="r3-stage-head"><h3>Approval 1 of 1</h3></div><div class="r3-operation-flows">${flows}</div><div class="r3-stage-status"></div></div></div>`
      + `<template class="r3-actions"><button type="button" data-r3="sign">Sign</button></template></section>`;
  };
  const overlay = document.getElementById('harvest-modal-overlay');
  const body = overlay.querySelector('.hm-body');
  body.innerHTML = html();
  const panel = overlay.querySelector('.harvest-panel');
  panel.querySelector('.r3-modal-actions').replaceChildren(...panel.querySelector('.r3-actions').content.cloneNode(true).childNodes);
  await Promise.all([...body.querySelectorAll('img')].map(img => img.complete ? null : new Promise(done => { img.onload = img.onerror = done; })));
  window.__loads = 0;
  // the overlay's own wiring (harvest-modal.js overlay()): scroll and load, captured, through the per-frame scheduler
  const redraw = (event) => { if (event.type === 'load') window.__loads += 1; if (event.target?.closest?.('.r3-window, .r3-setup')) W.schedulePointerRedraw(overlay, { cue: !!event.target?.classList?.contains('r3-route-index') }); };
  overlay.addEventListener('load', redraw, true);
  overlay.addEventListener('scroll', redraw, true);
  W.drawRoutePointers(panel);
  window.__measures = 0;
  const rect = Element.prototype.getBoundingClientRect;
  Element.prototype.getBoundingClientRect = function () { window.__measures += 1; return rect.call(this); };
  window.__mutations = [];
  new MutationObserver(list => window.__mutations.push(...list.map(m => m.type + ':' + (m.target.nodeName || '')))).observe(overlay.querySelector('.r3-flow-layout'), { subtree: true, childList: true, attributes: true });
  window.__W = W; window.__html = html; window.__panel = panel;
  return panel.querySelectorAll('svg.r3-pointers path').length;
}"""

FRAMES = "() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(done, 50))))"


@pytest.fixture()
def page(monkeypatch):
    home = Path.home() / ".cache" / "ms-playwright"
    if home.is_dir():
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(home))

    def serve(route):
        path = route.request.url[len(ORIGIN):].split("?", 1)[0]
        if path == "/":
            return route.fulfill(status=200, content_type="text/html", body=PAGE)
        if re.fullmatch(r"/static/ir9581-icon-[a-z0-9]+\.png", path):
            return route.fulfill(status=200, content_type="image/png", body=PNG, headers={"cache-control": "no-store"})
        file = STATIC / path[len("/static/"):] if path.startswith("/static/") else None
        if file and file.is_file() and STATIC in file.resolve().parents:
            kind = "text/javascript" if file.suffix == ".js" else "text/css" if file.suffix == ".css" else "application/octet-stream"
            return route.fulfill(status=200, content_type=kind, body=file.read_bytes())
        return route.fulfill(status=404, body="")

    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        pg = context.new_page()
        pg.route(f"{ORIGIN}/**", serve)
        pg.goto(f"{ORIGIN}/")
        assert pg.evaluate(SETUP) == 4   # four pointers drawn on the invented window
        yield pg
        browser.close()


def test_patch_keeps_the_icons_and_fires_no_load_events(page):
    result = page.evaluate("""async () => {
      const before = [...document.querySelectorAll('.r3-window img')];
      const ok = __W.patchRoutingWindow(document.querySelector('.r3-window'), __html({ status: 'Checking Hive and the game' }));
      const after = [...document.querySelectorAll('.r3-window img')];
      await (""" + FRAMES + """)();
      return { ok, same: before.length === after.length && before.every((img, i) => img === after[i]), count: after.length,
               loads: __loads, status: document.querySelector('.r3-status-message').textContent };
    }""")
    assert result["ok"] is True
    assert result["count"] == 16 and result["same"] is True, result   # no icon re-created
    assert result["loads"] == 0, result                                # so no load event, no redraw chain
    assert result["status"] == "Checking Hive and the game"


def test_a_burst_of_load_events_gives_one_redraw_and_writes_nothing_when_nothing_moved(page):
    result = page.evaluate("""async () => {
      __measures = 0; __W.drawRoutePointers(__panel); const perDraw = __measures;
      const svg = document.querySelector('svg.r3-pointers');
      __measures = 0; __mutations.length = 0;
      const img = document.querySelector('.r3-window img');
      for (let i = 0; i < 16; i += 1) img.dispatchEvent(new Event('load'));   // capture listener sees each one
      await (""" + FRAMES + """)();
      return { perDraw, measures: __measures, loads: __loads, mutations: __mutations.slice(), same: svg === document.querySelector('svg.r3-pointers') };
    }""")
    assert result["loads"] == 16
    assert result["perDraw"] > 0 and result["measures"] == result["perDraw"], result   # 16 events -> one redraw
    assert result["mutations"] == [] and result["same"] is True, result                # nothing moved -> nothing written


def test_a_moved_or_confirmed_pointer_is_updated_in_the_same_svg(page):
    result = page.evaluate("""async () => {
      const svg = document.querySelector('svg.r3-pointers');
      __W.patchRoutingWindow(document.querySelector('.r3-window'), __html({ confirmed: [1] }));
      __W.drawRoutePointers(__panel);
      const now = document.querySelector('svg.r3-pointers');
      return { same: svg === now, svgs: document.querySelectorAll('svg.r3-pointers').length,
               classes: [...now.querySelectorAll('path')].map(path => path.getAttribute('class')),
               chip: document.querySelectorAll('.r3-route-chip.is-confirmed').length };
    }""")
    assert result["same"] is True and result["svgs"] == 1, result
    assert result["chip"] == 1 and result["classes"] == ["", "is-confirmed", "", ""], result


def test_the_wiring_uses_the_scheduler_and_draws_once_per_confirm_read():
    modal = (STATIC / "harvest-modal.js").read_text(encoding="utf-8")
    listener = next(line for line in modal.splitlines() if "const redrawPointers = " in line)
    assert "schedulePointerRedraw(el" in listener and "drawRoutePointers" not in listener
    assert "el.addEventListener('load', redrawPointers, true);" in modal
    assert "window.addEventListener('resize', () => { if (!el.hidden) schedulePointerRedraw(el, { cue: true }); });" in modal
    run = (STATIC / "routing-run.js").read_text(encoding="utf-8")
    read = run[run.index("async function readBundle("):run.index("async function releaseUnsent(")]
    assert "update(" not in read and read.count("keep(await call(") == 3
    assert "finally { if (changed) notify(); }" in read
    claim = run[run.index("const handoff = S.pendingReview ||"):run.index("if (handoff.skipped) return;")]
    assert claim.count("update(await call('state'") == 1 and claim.count("store(await call('state'") == 1


def test_a_changed_tag_is_replaced_a_checkbox_takes_the_new_state_and_unchanged_actions_are_kept(page):
    result = page.evaluate("""() => {
      const make = (html) => { const t = document.createElement('template'); t.innerHTML = html; return t.content.firstElementChild; };
      const target = make('<div><span class="a">x</span><input type="checkbox" class="c" checked><button class="b">Sign</button></div>');
      document.body.append(target);
      const span = target.querySelector('.a'), button = target.querySelector('.b');
      __W.morphChildren(target, make('<div><em class="a">x</em><input type="checkbox" class="c"><button class="b">Sign</button></div>'));
      const out = { tagChanged: target.firstElementChild.tagName, spanGone: !span.isConnected,
                    checked: target.querySelector('.c').checked };
      // footer actions: patch the real window twice with the same markup, the action node must be the same
      const win = document.querySelector('.r3-window'); const before = document.querySelector('.r3-modal-actions button');
      __W.patchRoutingWindow(win, __html({ status: 'again' }));
      out.footerSame = document.querySelector('.r3-modal-actions button') === before;
      target.remove();
      return out;
    }""")
    assert result["tagChanged"] == "EM" and result["spanGone"] is True, result
    assert result["checked"] is False, result
    assert result["footerSame"] is True, result


def test_the_icon_after_a_replaced_input_is_kept_with_no_new_load_event(page):
    result = page.evaluate("""async () => {
      const make = (html) => { const t = document.createElement('template'); t.innerHTML = html; return t.content.firstElementChild; };
      const markup = (value) => `<div class="r3-flow-sources"><input class="r3-flow-select" value="${value}"><div class="r3-flow-source"><img class="r3-art" src="/static/ir9581-icon-0.png" alt=""></div></div>`;
      const target = make(markup('a'));
      document.body.append(target);
      await new Promise(done => { const img = target.querySelector('img'); img.complete ? done() : (img.onload = img.onerror = done); });
      const img = target.querySelector('img'); const input = target.querySelector('input');
      let loads = 0; target.addEventListener('load', () => { loads += 1; }, true);
      __W.morphChildren(target, make(markup('b')));
      await (""" + FRAMES + """)();
      const out = { sameIcon: target.querySelector('img') === img, inputReplaced: target.querySelector('input') !== input,
                    value: target.querySelector('input').getAttribute('value'), loads, count: target.querySelectorAll('input,img').length };
      target.remove();
      return out;
    }""")
    assert result["sameIcon"] is True and result["loads"] == 0, result
    assert result["inputReplaced"] is True and result["value"] == "b" and result["count"] == 2, result


def test_a_resize_updates_the_scroll_cue_before_the_pointers(page):
    # Review low 3: the cue can wrap and change the row height, so it must be updated before the pointers are measured.
    order = page.evaluate("""async () => {
      const calls = [];
      const win = document.querySelector('.r3-window');
      const list = win.querySelector('.r3-route-index'), layout = win.querySelector('.r3-flow-layout');
      const cue = document.createElement('div'); cue.className = 'r3-scroll-cue'; win.append(cue);
      const toggle = list.classList.toggle.bind(list.classList);
      list.classList.toggle = (...args) => { calls.push('cue'); return toggle(...args); };
      const rect = layout.getBoundingClientRect.bind(layout);
      layout.getBoundingClientRect = () => { calls.push('pointers'); return rect(); };
      __W.schedulePointerRedraw(document.getElementById('harvest-modal-overlay'), { cue: true });
      await (""" + FRAMES + """)();
      delete list.classList.toggle; delete layout.getBoundingClientRect; cue.remove();
      return calls;
    }""")
    assert "cue" in order and "pointers" in order, order
    assert order.index("cue") < order.index("pointers"), order
