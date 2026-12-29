"""Harvest: the resource boxes have their own row below the region and "Show costs", on both tabs (maintainer, 2026-12-25)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from .conftest import standalone_browser
from .test_harvest_modal_region_grid import _width_classes
from .vm_context import run_in_module_context

pytestmark = pytest.mark.browser
STATIC = Path(__file__).parents[2] / "ceres" / "static"


def _tabs() -> dict:
    result = run_in_module_context(r"""
      const keys = ['GRAIN', 'WOOD', 'STONE', 'IRON', 'RHODIUM', 'VANADIUM', 'RESEARCH', 'AURA', 'SPS'];
      const values = Object.fromEntries(keys.map((key, i) => [key, key === 'RHODIUM' ? {min: 120, max: 1590} : 69518 + i]));
      const costs = {GRAIN: 1000};
      const button = open => `<button type="button" class="hm-batch-costs ceres-btn ceres-btn--secondary" data-control-density="compact" data-hm="show-costs">${open ? 'Hide costs' : 'Show costs'}</button>`;
      const whole = value => Math.floor(value).toLocaleString('en-US'); // whole amounts, as Harvest shows them
      const slots = (v, kind) => batchSlotsHtml(keys, v, keys, kind, false, [], whole);
      const spacer = '<span class="hm-batch-toggle-spacer" aria-hidden="true"></span>';
      const labels = ['Received', '− costs', '= net'];
      const total = open => `<div class="hm-batch-grid hm-batch-preview">${batchTotalHtml('Total · net after tax and costs', '', button(open), open
        ? batchLedgerRows(slots(values, 'received'), slots(costs, 'cost'), slots(values, 'net'), labels)
        : `<div class="hm-batch-ledger-line"><span class="hm-batch-ledger-label" aria-hidden="true"></span>${slots(values, 'net')}${spacer}</div>`)}</div>`;
      const region = (number, uid, open) => `<div class="hm-batch-region is-picking" data-region="${uid}">${batchRegionLedgerHtml({
        leading: `<span class="hm-batch-leading"><label class="hm-rcheck-hit"><input type="checkbox" class="hm-rcheck" checked></label>${batchRegionPlaqueHtml(number, uid)}</span>`,
        received: slots(values, 'received'), costs: slots(costs, 'cost'), net: slots(values, 'net'),
        actions: `<span class="hm-batch-region-actions">${button(open)}</span>`, open, labels})}</div>`;
      const regions = `<section class="hm-batch-regions hm-batch-preview" aria-label="Regions"><p class="hm-scope-hint">Select the regions you want to harvest.</p><div class="hm-batch-region-list">${
        region('41', 'PR-BRL-41', false)}${region('65', 'PR-PNW-65', true)}</div></section>`;
      console.log('__TABS__' + JSON.stringify({all: total(false), allOpen: total(true), regions}));
    """, entry=STATIC / "harvest-ledger.js")
    return json.loads(result.stdout.split("__TABS__", 1)[1].splitlines()[0])


MEASURE = """() => {
  const box = e => { const r = e.getBoundingClientRect(); return {x: r.left, y: r.top, right: r.right, bottom: r.bottom, w: r.width}; };
  const shown = [...document.querySelectorAll('.hm-batch-badge:not(.is-empty)')];
  const first = document.querySelector('.hm-batch-slots');
  const badges = [...first.querySelectorAll('.hm-batch-badge:not(.is-empty)')];
  const top = badges[0].getBoundingClientRect().top;
  const frame = document.querySelector('.hm-batch-region, .hm-batch-total-ledger');
  const head = [...document.querySelectorAll('.hm-batch-costs, .hm-batch-plaque')].slice(0, 2).map(box);
  return {perRow: badges.filter(b => Math.abs(b.getBoundingClientRect().top - top) < 2).length,
    cut: shown.map(b => b.querySelector('.hm-batch-name')).filter(n => n.scrollWidth > n.clientWidth + 1).map(n => n.textContent),
    slots: box(first), frame: box(frame), head, wide: document.querySelector('.hm-body').scrollWidth - document.querySelector('.hm-body').clientWidth};
}"""


@pytest.mark.parametrize("width,height", ((1600, 900), (1366, 768), (390, 844)))
def test_boxes_use_the_whole_row_below_the_region_and_its_button(width, height, tmp_path):
    tabs = _tabs()
    css = "".join((STATIC / name).read_text(encoding="utf-8") for name in ("canonical.css", "buttons.css", "ceres.css", "mobile-plot.css"))
    with standalone_browser() as browser:
        page = browser.new_page(viewport={"width": width, "height": height})
        for name, body in tabs.items():
            page.set_content(f"""<!doctype html><html class="{_width_classes(width)}" data-theme="alchemical" style="--ceres-vw:{width / 100}px;--ceres-vh:{height / 100}px">
              <head><meta charset="utf-8"><style>{css}</style></head><body><div id="harvest-modal-overlay" class="harvest-overlay"><div class="harvest-panel is-batch" role="dialog">
              <header class="hm-headr"><h2>Harvest</h2></header><div class="hm-body">{body}</div></div></div></body></html>""")
            page.screenshot(path=tmp_path / f"harvest-{name}-{width}.png", animations="disabled")
            seen = page.evaluate(MEASURE)
            assert seen["wide"] <= 1, (name, seen)
            assert seen["slots"]["w"] >= seen["frame"]["w"] - 24, (name, "the boxes use the whole width", seen)
            assert all(item["bottom"] <= seen["slots"]["y"] + 1 for item in seen["head"]), (name, "below the region and the button", seen)
            if width >= 1280:
                assert seen["perRow"] == 5 and not seen["cut"], (name, seen)
        page.close()
