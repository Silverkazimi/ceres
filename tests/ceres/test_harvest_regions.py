""" source and VM guards for the net-first regional harvest preview."""
from __future__ import annotations

import re
from pathlib import Path

from .vm_context import read_entry_source, run_in_module_context


ROOT = Path(__file__).parents[2]
MODAL = ROOT / "ceres" / "static" / "harvest-modal.js"
CSS = ROOT / "ceres" / "static" / "ceres.css"
BUTTONS_CSS = ROOT / "ceres" / "static" / "buttons.css"
LEDGER = ROOT / "ceres" / "static" / "harvest-ledger.js"


def _modal_source_with_state() -> str:
    source = read_entry_source(MODAL)
    return source.rsplit("}", 1)[0] + "\nObject.defineProperty(globalThis, 'M', {get: () => M});\n}\n"


def test_batch_preview_default_and_cost_disclosure_use_shared_net_math() -> None:
    """Harvest All is one total with the regions named under it; the region picker has a ledger row per region.
    Both keep costs folded at open and show received minus costs, by the shared net math, when unfolded."""
    run_in_module_context(
        r"""
const fail = (ok, message) => { if (!ok) throw Error(message); };
M.mode = 'batch'; M.scopeKind = 'all'; M.selectedRegions = new Set(); M.costsOpen = new Set();
M.regionLayout = {resources: ['GRAIN', 'WOOD'], rows: [
  {region_uid: 'PR-CEF-41', region_number: '041', plots: 2, resources: ['GRAIN', 'WOOD']},
  {region_uid: 'PR-CEF-1', region_number: '001', plots: 1, resources: []},
  {region_uid: 'PR-CEF-8', region_number: '008', plots: 1, resources: []}]};
const included = {region_uid: 'PR-CEF-41', region_number: '041', status: 'included',
  net_by_token: {GRAIN: 100, WOOD: 20}, cost_now: {GRAIN: 15, WOOD: 5}};
const slots = html => (html.match(/class="hm-batch-badge/g) || []).length;
const amounts = html => [...html.matchAll(/class="hm-batch-number">([^<]*)</g)].map(match => match[1]);
const regionRow = html => html.slice(html.indexOf('<div class="hm-batch-region is-picking" data-region="PR-CEF-41"'), html.indexOf('</section>'));

M.preview = null;
const skeleton = batchBodyHtml();
fail(skeleton.includes('Total · net after tax and costs') && !skeleton.includes('Show costs'), 'the skeleton offers no costs yet');
fail(!amounts(skeleton).some(Boolean), 'the skeleton shows an amount');
M.preview = {regions: [included], issues: []};
const loaded = batchBodyHtml();
fail(slots(skeleton) === slots(loaded), 'the total changes its slot count when the amounts land');
fail(amounts(loaded).join() === '+85,+15', 'folded total is not net: ' + amounts(loaded));
fail(loaded.includes('Show costs') && loaded.includes('aria-expanded="false"'), 'costs are not offered folded');
fail(loaded.includes('Included: 041') && loaded.includes('Nothing ready: 001, 008'), 'the covered regions are not named');
fail(loaded.includes('class="hm-batch-name" title="Grain">Grain</span>'), 'resource name has no full-name title');
handleAction({dataset: {hm: 'show-costs'}}, {});
const expanded = batchBodyHtml();
fail(amounts(expanded).join() === '+100,+20,−15,−5,+85,+15', 'received minus costs is not net: ' + amounts(expanded));
for (const label of ['After tax', 'Harvest costs', 'Net after costs']) fail(expanded.includes('>' + label + '</span>'), 'missing ' + label);
fail(expanded.includes('Hide costs') && expanded.includes('is-cost') && expanded.includes('is-net'), 'unfolded costs lack their labels');

M.scopeKind = 'regions'; M.costsOpen = new Set();
let picker = batchBodyHtml();
fail(regionRow(picker).includes('>041</span>') && !picker.includes('Region 041'), 'region plaque missing or repeated in words');
fail(regionRow(picker).includes('aria-label="Show costs for region 041"'), 'region costs button has no label');
fail(amounts(regionRow(picker)).join() === '+85,+15', 'folded region is not net');
M.selectedRegions = new Set(M.regionLayout.rows.map(row => row.region_uid));
picker = batchBodyHtml();
fail((picker.match(/class="hm-batch-no-production"/g) || []).length === 1 && picker.includes('>001</span>') && picker.includes('>008</span>'), 'idle regions are not grouped once');
fail(picker.indexOf('hm-batch-region-list') < picker.indexOf('hm-batch-no-production'), 'idle regions come before the rows');
handleAction({dataset: {hm: 'show-costs', region: 'PR-CEF-41'}}, {});
picker = batchBodyHtml();
fail(regionRow(picker).includes('aria-label="Hide costs for region 041"'), 'unfolded region has no way back');
fail(amounts(regionRow(picker)).join() === '+100,+20,−15,−5,+85,+15', 'unfolded region does not add up');

for (const [status, label] of [['short', 'Needs funding'], ['unknown', 'Balance unavailable'], ['unavailable', 'Quote unavailable']]) {
  M.preview.regions = [{...included, status}];
  fail(regionRow(batchBodyHtml()).includes(label), 'blocking state missing: ' + label);
}
const idle = {...included, status: 'nothing', net_by_token: {GRAIN: 0, WOOD: 0}, cost_now: {GRAIN: 0, WOOD: 0}};
M.preview.regions = [{...idle, cooldown_seconds: 30, next_op_at: new Date(Date.now() + 60_000).toISOString()}];
fail(/hm-batch-idle-status[^>]*>Cooldown · \d/.test(regionRow(batchBodyHtml())), 'a cooling region does not show its cooldown');
M.preview.regions = [idle];
fail(/hm-batch-idle-status[^>]*>Nothing to harvest</.test(regionRow(batchBodyHtml())), 'an idle region does not say so');
fail(!regionRow(batchBodyHtml()).includes('hm-batch-viewport'), 'an idle region renders an empty resource strip');

const unknown = batchBadgeHtml('FUTURE_TOKEN', 12.5, 'net');
fail(unknown.includes('hm-batch-icon-fallback') && unknown.includes('FUTURE_TOKEN'), 'unknown resource has no generic icon or symbol label');
fail(tokenIcon('FUTURE_TOKEN') === '' && tokenLabel('FUTURE_TOKEN') === 'FUTURE_TOKEN', 'unknown token icon/label fallback changed');
fail(resourceKeys({FUTURE_TOKEN: 1, GRAIN: 1}).join() === 'GRAIN,FUTURE_TOKEN', 'unknown resource key is not retained after known keys');
""",
        entry=MODAL,
        source=_modal_source_with_state(),
    )


def test_batch_source_keeps_fixed_slots_legible_and_uses_existing_endpoints() -> None:
    modal = MODAL.read_text(encoding="utf-8")
    ledger = LEDGER.read_text(encoding="utf-8")
    css = CSS.read_text(encoding="utf-8")
    buttons_css = BUTTONS_CSS.read_text(encoding="utf-8")
    assert "netAfterCosts({ token: symbol" in modal
    assert "M.regionLayout = batchRegionLayout()" in modal
    assert "data-hm-batch-scroll" not in modal
    assert 'class="hm-batch-grid hm-batch-preview"' in modal
    assert 'class="hm-batch-grid-scroll"' not in modal
    assert 'class="hm-batch-slots">' in ledger
    # The batch slots never scroll-sync. The modal's single scroll listener belongs to the routing
    # window's pointer lines and acts only on scrolls inside the routing surfaces.
    assert "addEventListener('scroll'" not in ledger
    assert modal.count("addEventListener('scroll'") == 1
    assert "el.addEventListener('scroll', redrawPointers, true);" in modal
    assert "const redrawPointers = (event) => { if (!event || event.target?.closest?.('.r3-window, .r3-setup')) {" in modal
    assert "regionScroll" not in modal and "slot.scrollLeft" not in modal
    assert "recordWidth" not in modal and "numberChars" not in modal
    assert "${esc(row.name)}" not in modal[modal.index("function batchBodyHtml()"):modal.index("function batchNothingText")]
    assert 'class="hm-batch-name" title="${esc(name)}"' in ledger
    batch_font_size_rules = [
        (match.group(1), match.group(2))
        for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css)
        if re.search(r"font-size\s*:", match.group(2))
        and re.search(r"\.hm-batch-(?:name|number)(?![\w-])", match.group(1))
    ]
    # the preview shows its amounts at full size; everything else shares one rule.
    preview_rules = [rule for rule in batch_font_size_rules if ".hm-batch-preview" in rule[0]]
    assert len(preview_rules) == 2 and re.search(r"font-size\s*:\s*1rem", preview_rules[0][1])
    # An ore range is longer than one amount: a little smaller, so the ore's name still fits beside it.
    assert ".is-range .hm-batch-number" in preview_rules[1][0] and re.search(r"font-size\s*:\s*\.8rem", preview_rules[1][1])
    batch_font_size_rules = [rule for rule in batch_font_size_rules if rule not in preview_rules]
    assert len(batch_font_size_rules) == 1
    assert re.search(r":is\(#harvest-modal-overlay, \.harvest-receipt-ledger\) \.hm-batch-name,\s*:is\(#harvest-modal-overlay, \.harvest-receipt-ledger\) \.hm-batch-number", batch_font_size_rules[0][0])
    assert re.search(r"font-size\s*:\s*\.9rem\s*(?:;|$)", batch_font_size_rules[0][1])
    assert re.search(r"(?m)^:is\(#harvest-modal-overlay, \.harvest-receipt-ledger\) \.hm-batch-number \{[^}]*text-align:right", css)
    assert "grid-template-columns:1.1rem minmax(0,1fr) max-content" in css
    assert "hm-batch-head-status" in ledger and "hm-batch-status" not in modal and "hm-batch-status" not in ledger
    assert "hm-batch-region-actions" in modal
    assert "[aria-expanded=\"true\"] > .ceres-chevron" in buttons_css
    assert "transition: transform .18s ease" in buttons_css
    assert "@media (prefers-reduced-motion: reduce)" in buttons_css
    assert ".ceres-chevron, details > summary::before { transition: none; }" in buttons_css
    assert "hm-batch-idle-status hm-batch-state-label" in modal
    assert "const idle = fresh && row.preview?.status === 'nothing'" in modal
    assert 'class="hm-batch-region-actions">${state.blocking && !idle ?' in modal
    assert "${open ? plaque : ''}" not in modal
    assert "@keyframes hm-batch-shimmer" in css and "background-size:200% 100%" in css
    assert "@media (prefers-reduced-motion: reduce) { :is(#harvest-modal-overlay, .harvest-receipt-ledger) .hm-batch-badge.is-skeleton { animation:none; } }" in css
    assert "hm-batch-no-production" in modal and "hm-batch-region is-idle" not in modal
    grid = "grid-template-columns:5.75rem minmax(0,1fr) 2.6rem"
    region_grid = re.search(r":is\(#harvest-modal-overlay, \.harvest-receipt-ledger\) \.hm-batch-region-line,\s*:is\(#harvest-modal-overlay, \.harvest-receipt-ledger\) \.hm-batch-ledger-line,\s*:is\(#harvest-modal-overlay, \.harvest-receipt-ledger\) \.hm-batch-scrollbar-row\s*\{([^}]*)\}", css)
    assert region_grid and grid in region_grid.group(1)
    assert len(re.findall(r"grid-template-columns:5\.75rem minmax\(0,1fr\) 2\.6rem", css)) == 1
    assert len(grid.split()) == 3
    # the base badge rule (scoped overrides such as the wallet drawer's receipt come earlier in the file)
    badge = re.search(r"(?m)^:is\(#harvest-modal-overlay, \.harvest-receipt-ledger\) \.hm-batch-badge\s*\{([^}]*)\}", css)
    assert badge and "padding-inline:10px" in badge.group(1)
    assert "inline-size:auto" in badge.group(1) and "flex:none" in badge.group(1)
    number = re.search(r"(?m)^:is\(#harvest-modal-overlay, \.harvest-receipt-ledger\) \.hm-batch-number \{([^}]*)\}", css)
    assert number and "justify-self:end" in number.group(1) and "overflow:visible" in number.group(1)
    assert not re.search(r"overflow\s*:\s*hidden|text-overflow\s*:\s*ellipsis", number.group(1))
    name = re.search(r"\.hm-batch-name\s*\{([^}]*)\}", css)
    assert name and "overflow:hidden" in name.group(1) and "text-overflow:ellipsis" in name.group(1)
    slot_rule = re.search(r"(?m)^:is\(#harvest-modal-overlay, \.harvest-receipt-ledger\) \.hm-batch-slots\s*\{([^}]*)\}", css)
    assert slot_rule and "display:grid" in slot_rule.group(1)
    assert "grid-template-columns:repeat(6,minmax(0,1fr))" in slot_rule.group(1)
    assert "inline-size:100%" in slot_rule.group(1) and "overflow:visible" in slot_rule.group(1)
    assert not re.search(r"overflow-x\s*:", slot_rule.group(1))
    grid_rule = re.search(r"\.hm-batch-grid\s*\{([^}]*)\}", css)
    assert grid_rule and "inline-size:100%" in grid_rule.group(1) and "overflow-x" not in grid_rule.group(1)
    assert ".hm-batch-viewport.is-overflowing::after { display:none; }" in css
    assert ":is(#harvest-modal-overlay, .harvest-receipt-ledger) .hm-batch-scrollbar-row { display:none; }" in css
    assert "justify-content:flex-start" in re.search(r"\.hm-batch-region-actions\s*\{([^}]*)\}", css).group(1)
    assert ".harvest-panel.is-batch:has(.hm-batch-grid) { inline-size:min(96rem" in css
    assert "scrollbar-gutter:stable" in css
    assert "${spacer}" in ledger[ledger.index("export function batchLedgerRows"):ledger.index("export function batchSlotsHtml")]
    idle_status = re.search(r"\.hm-batch-idle-status\s*\{([^}]*)\}", css)
    assert idle_status and "min-block-size:1.75rem" in idle_status.group(1)
    assert "max-inline-size:none" in idle_status.group(1) and "overflow:visible" in idle_status.group(1)
    assert "text-overflow:clip" in idle_status.group(1)
    assert not re.search(r"max-inline-size\s*:\s*(?!none\b)|overflow\s*:\s*hidden|text-overflow\s*:\s*ellipsis", idle_status.group(1))
    assert ".hm-batch-leading.is-expanded" not in css
    assert "batchRegionLedgerHtml({ leading, received: open ? rowSlots('received', received) : ''" in modal
    assert "if (!open) return line(leading, net, actions);" in ledger
    assert "return line(expandedLeading, received, actions)" in ledger
    assert "line('<span aria-hidden=\"true\"></span>', costs)" in ledger
    assert "line('<span aria-hidden=\"true\"></span>', net)" in ledger
    assert "M.v2?.action" in modal and "M.v2?.change" in modal and "M.v2?.record" in modal
    batch_css = css[css.index("/* known resource slots"):css.index("/* reserve balances")]
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", batch_css)
    endpoints = set(re.findall(r"['\"](/api/[^'\"?]+)", modal))
    assert endpoints == {
        "/api/harvest/routing/stop", "/api/harvest/state", "/api/harvest/preview",
        "/api/harvest/attempt", "/api/harvest/verify",
        # the paste-a-transaction-id recovery (/api/harvest/routing/harvest-transaction) is gone.
        "/api/harvest/routing/harvest-plan",
        "/api/harvest/preflight", "/api/harvest/prepare",
        # 1a28d84b6: finished work orders are claimed from their own Harvest tab.
        "/api/work-orders", "/api/work-orders/ready", "/api/work-orders/claim-preview", "/api/op-verify",
    }


def test_routing_box_sits_under_the_harvested_resources() -> None:
    """Owner request 20 Dec 2026: in the batch harvest view the routing box follows the resource grid (totals and regions), never precedes it."""
    modal = MODAL.read_text(encoding="utf-8")
    body = modal[modal.index("const overviewHtml = allRegions"):]
    body = body[:body.index("\n}\n")]
    assert "routingEntryHtml" not in body[:body.index("return `")]
    assert "return `${overviewHtml}${routingEntryHtml()}" in body
