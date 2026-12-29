"""DEDICATED TEST queue — GOLDEN RULE 6 EXEMPT.

Synchronous Playwright guards for the approved worker-tile phase-one geometry.
This file owns its live Ceres process and is intentionally separate from async
Eos/reveal coverage required by . It is not run by the implementation queue.
"""

from __future__ import annotations

import copy
import json
import re
import urllib.parse

import pytest
from playwright.sync_api import Browser, Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from .conftest import settle, spawn_live_ceres
from .test_candidate_redesign_frontend import _real_detail_row


@pytest.fixture(scope="module")
def live_browser() -> tuple[Browser, str]:
    with spawn_live_ceres() as live:
        yield live


_ABILITIES = [
    ["DD", -0.5],
    ["GRAIN", 0.6],
    ["BLOODLINE", 0.3, "Elf", {"active": True, "companions": ["Elf mate"]}],
    ["STONE", 0.85],
    ["ENERGIZED"],
]
# The paired Toil and Kin has its own tag on the name strip, so four of these five show as icons.
# Up to six icons fit; with a seventh the first five stay and the rest fold into "+N"
# (editor.js renderAbilityRow). The list below has seven besides Toil and Kin.
_OVERFLOW_ABILITIES = [
    ["DD", -0.5],
    ["WOOD", 0.4],
    ["IRON", 0.4],
    ["AURA", 0.4],
    ["GRAIN", 0.6],
    ["BLOODLINE", 0.3, "Elf", {"active": True, "companions": ["Elf mate"]}],
    ["STONE", 0.85],
    ["ENERGIZED"],
]


def _fixture_row(base_url: str, abilities: list | None = None) -> dict:
    row = copy.deepcopy(_real_detail_row(base_url))
    workers = [copy.deepcopy(worker) for worker in row["workers"] if not worker.get("is_runi")][:2]
    assert len(workers) == 2, "tile guard needs two real worker records"
    abilities = copy.deepcopy(abilities or _ABILITIES)
    workers[0].update(name="One Line", asset_ref="tile-redesign-one", land_abilities=abilities)
    workers[1].update(name="Two Line Worker Name", asset_ref="tile-redesign-two", land_abilities=abilities)
    for slot, worker in enumerate(workers, 1):
        worker["slot"] = slot
    row["workers"] = workers
    row["capacity"].update(worker_count=2, open_slots=3, max_workers_allowed=5, card_capacity=5)
    return row


_BAND_PRESENTED = (
    "() => ['ready','degraded'].includes("
    "document.querySelector('.slot-editor .editor-band')?.dataset.plotState)"
)

# Records in-page `fetch` activity for `/api/...` calls, ignoring the `/api/dev/watch`
# long-poll which never goes quiet.
_NET_PROBE = """(() => {
  const s = window.__ceresNet = {inflight: 0, count: 0, last: 0};
  const original = window.fetch;
  window.fetch = function (...args) {
    const url = String(args[0]?.url || args[0] || '');
    const tracked = url.includes('/api/') && !url.includes('/api/dev/watch');
    if (tracked) { s.inflight += 1; s.count += 1; s.last = performance.now(); }
    const result = original.apply(this, args);
    return tracked ? result.finally(() => { s.inflight -= 1; s.last = performance.now(); }) : result;
  };
})();"""

_NET_QUIET = (
    "() => { const s = window.__ceresNet;"
    " return !!s && s.count > 0 && s.inflight === 0 && performance.now() - s.last > 1200; }"
)

# The card's design width: ceres.css states every icon size in 1/107.2 of the card's width.
_TILE_UNIT = 107.2

# The desktop band is scene-scaled (`--plot-scene-unit`, ceres.css). Measured at 1920x1080 on
# 2026-12-24; both sit 46.6 px higher than before, when the round Energized badge needed headroom.
_TILE_TOP_Y = 72.703125
_PP_ROW_Y = 328.296875


def _mount_settled(page: Page, base_url: str, row: dict, candidates: list) -> None:
    """`test_live_r117_terrain_display._mount` with the board-reload race closed.

    `page.goto(base_url)` renders an unscoped board first and then reloads it
    player-scoped (`/api/board?player=...`). Clicking the plot row inside that window
    loses the row's detail permanently: the reload's recovery call (board.js's
    `for (const deedUid of EXPANDED_ROWS) loadPlotDetail(row, generation)`) is deduped
    into the still-in-flight request by rows.js's `existing?.generation === generation`,
    and that request then discards itself on `BOARD.plots[idx] !== row` because the
    board swap replaced the row object. `EXPANDED_DATA_LOADED` is never set, the band
    stays `dataReady:false` -- `data-plot-state="scene-visible"`, `aria-busy="true"`,
    zero `.slot-tile` -- and every guard below times out. Waiting for the player-scoped
    board to land before the click closes the window: measured 25 s stall -> 0.77 s to
    `degraded` on the same machine and the same product tree.
    """
    deed = urllib.parse.quote(row["deed_uid"], safe="")
    # The board opens a plot whose assets the page load's capture dropped through
    # POST /api/plots/<deed>/expand, not GET /api/plots/<deed>; serve the built row on both.
    page.route(re.compile(rf"/api/plots/{re.escape(deed)}(/expand)?(\?|$)"), lambda route:
               route.fulfill(status=200, content_type="application/json", body=json.dumps(row)))
    page.route(f"**/api/plots/{deed}/candidates*", lambda route:
               route.fulfill(status=200, content_type="application/json", body=json.dumps({
                   "candidates": candidates, "total": len(candidates), "source": "test-fixture",
                   "excluded_counts": {}, "notices": [],
               })))
    page.add_init_script(_NET_PROBE)
    page.goto(base_url)
    # Every board reload must have landed BEFORE the row is opened. `#player-input`
    # is not a usable signal: the first, unscoped `/api/board` already answers with
    # the server's default player, so board.js fills the input before the
    # player-scoped reload has even been issued. Quiet network is the real signal.
    page.wait_for_function(_NET_QUIET, timeout=30_000)
    plot_row = page.locator(f"tr.plot-row[data-deed-uid='{row['deed_uid']}']")
    for _attempt in range(4):
        plot_row.click(timeout=30_000)
        page.locator(".slot-editor .editor-band").wait_for(timeout=30_000)
        try:
            page.wait_for_function(_BAND_PRESENTED, timeout=8_000)
            break
        except PlaywrightTimeoutError:
            # Belt and braces for any residual reload race: closing and re-opening the
            # row re-issues the detail fetch and recovers (measured: stalled open ->
            # reopen reaches `degraded` with 8 tiles).
            plot_row.click(timeout=30_000)
            settle(page)
    else:
        raise AssertionError("editor band never reached data-plot-state ready|degraded")
    page.evaluate("() => document.fonts.ready")


_ABILITY_ROW = '.slot-editor .slot-tile[data-group-id="worker"] .slot-foot .slot-ability-row'


def _mount_tile_fixture(page: Page, base_url: str, row: dict) -> None:
    _mount_settled(page, base_url, row, [])
    page.wait_for_function(_BAND_PRESENTED, timeout=30_000)
    page.locator(f"{_ABILITY_ROW} .ability-icon").first.wait_for(timeout=30_000)


def test_four_abilities_share_one_line_inside_the_card(live_browser: tuple[Browser, str]) -> None:
    """MUTATION: a second line, a smaller icon, or a row outside the card fails here.

    Since 2026-12-21 every ability, Energized included, is an icon in one row above the
    name; the round Energized badge and its ring of icons are gone."""
    browser, base_url = live_browser
    page = browser.new_page(viewport={"width": 1920, "height": 1080})
    _mount_tile_fixture(page, base_url, _fixture_row(base_url))
    cards = page.evaluate("""() => {
      const rect = node => { const r = node.getBoundingClientRect(); return {left:r.left, top:r.top, width:r.width, height:r.height, bottom:r.bottom, right:r.right}; };
      return [...document.querySelectorAll('.slot-editor .slot-tile[data-group-id="worker"]:not(.is-empty)')].map(tile => ({
        tile: rect(tile), name: rect(tile.querySelector('.slot-name')),
        rows: tile.querySelectorAll('.slot-ability-row').length,
        lines: [...tile.querySelector('.slot-ability-row').children].map(line => line.children.length),
        tips: [...tile.querySelectorAll('.slot-ability-row .ability-icon')].map(icon => icon.dataset.tip),
        icons: [...tile.querySelectorAll('.slot-ability-row .ability-icon')].map(rect),
      }));
    }""")
    assert len(cards) == 2
    for card in cards:
        unit = card["tile"]["width"] / _TILE_UNIT
        icons = card["icons"]
        assert card["rows"] == 1 and card["lines"] == [4], card
        assert "Energized" in card["tips"] and len(set(card["tips"])) == 4, card
        for icon in icons:
            # ceres.css sizes an icon so that five fit across the card: about 17.6 units.
            assert min(icon["width"], icon["height"]) >= 17 * unit, card
            assert icon["left"] >= card["tile"]["left"] and icon["right"] <= card["tile"]["right"], card
            assert icon["top"] >= card["tile"]["top"] and icon["bottom"] <= card["name"]["top"], card
        assert max(icon["top"] for icon in icons) - min(icon["top"] for icon in icons) <= 0.5, card
        for left, right in zip(icons, icons[1:]):
            assert right["left"] >= left["right"] - 0.5, card  # no two icons overlap
    page.close()


def test_overflow_count_opens_the_card_tooltip_with_every_ability(live_browser: tuple[Browser, str]) -> None:
    """"+N" is a count, not a control: pointing at it opens the card's own tooltip, which lists
    every ability, the folded ones included.
    MUTATION: a "+N" that swallows the pointer, or a card tooltip without abilities, fails here."""
    browser, base_url = live_browser
    page = browser.new_page(viewport={"width": 1920, "height": 1080})
    _mount_tile_fixture(page, base_url, _fixture_row(base_url, _OVERFLOW_ABILITIES))
    row = page.locator(_ABILITY_ROW).first
    count = row.locator(".slot-ability-count")
    count.wait_for(timeout=30_000)
    assert row.locator(".ability-icon").count() == 5
    assert count.inner_text() == "+2"
    box = count.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    tooltip = page.locator("#ceres-tooltip:visible")
    tooltip.wait_for(timeout=5_000)
    text = tooltip.inner_text()
    for name in ("Toil and Kin", "Bountiful Grain", "Bountiful Stone", "Bountiful Wood", "Bountiful Ore",
                 "Bountiful Essence", "Dark Discount", "Energized"):
        assert name in text, text
    page.close()


def test_names_share_the_same_top_anchor_and_base_pp_is_a_pill(live_browser: tuple[Browser, str]) -> None:
    """MUTATION: restoring flex-end caption alignment or the unclamped radius
    makes the name tops/radius measurements diverge.

    The Base PP cell's corner is the cards' 6px shape, `--ceres-pp-radius` (ceres.css), not
    the theme's `--radius`: that is 11px in dark/light/wood and would turn the short cell into
    a pill. So the cell matches the tile's corner where the theme's radius IS the card shape
    (alchemical, 6px) and keeps that shape in every other theme."""
    browser, base_url = live_browser
    page = browser.new_page(viewport={"width": 1920, "height": 1080})
    _mount_tile_fixture(page, base_url, _fixture_row(base_url))
    measure = """() => {
      const tiles = [...document.querySelectorAll('.slot-group[data-group-id="worker"] .slot-tile:not(.is-empty)')].slice(0, 2);
      const names = tiles.map(tile => {
        const node = tile.querySelector('.slot-name'), range = document.createRange();
        range.selectNodeContents(node);
        return {top: node.getBoundingClientRect().top, lines: range.getClientRects().length};
      });
      const tile = tiles[0], cell = document.querySelector('.editor-base-pp-cell.is-filled');
      const tileStyle = getComputedStyle(tile), cellStyle = getComputedStyle(cell);
      const probe = document.createElement('div');
      probe.style.cssText = 'position:absolute;inline-size:0;block-size:var(--ceres-pp-radius)';
      cell.append(probe);
      const token = probe.getBoundingClientRect().height;
      probe.remove();
      return {names, tileRadius:parseFloat(tileStyle.borderTopLeftRadius), cellRadius:parseFloat(cellStyle.borderTopLeftRadius), cellHeight:cell.getBoundingClientRect().height, token};
    }"""
    for theme in ("alchemical", "dark", "light", "wood"):
        page.evaluate("theme => document.documentElement.setAttribute('data-theme', theme)", theme)
        values = page.evaluate(measure)
        assert values["names"][0]["top"] == pytest.approx(values["names"][1]["top"], abs=0.5), theme
        assert values["names"][0]["lines"] == 1 and values["names"][1]["lines"] >= 2, theme
        if theme == "alchemical":
            assert values["cellRadius"] == pytest.approx(values["tileRadius"], abs=0.5), values
        assert values["token"] == pytest.approx(6, abs=0.01), (theme, values)
        assert values["cellRadius"] == pytest.approx(values["token"], abs=0.5), (theme, values)
        assert values["cellRadius"] <= values["cellHeight"] / 2 + 0.5, (theme, values)
    page.close()


_BADGES_AND_FOOTER = """band => {
  const bandRect = band.getBoundingClientRect();
  const bottom = selector => band.querySelector(selector).getBoundingClientRect().bottom - bandRect.top;
  return {
    bandHeight: bandRect.height,
    badgesBottom: bottom('.slot-group-controls .editor-splinter-affinity'),
    footerBottom: bottom('.slot-editor-footer'),
  };
}"""


def test_band_contains_rail_and_preserves_tile_and_pp_y_anchors(live_browser: tuple[Browser, str]) -> None:
    """MUTATION: moving the footer back to bottom anchoring or growing the rail
    into the next row changes these band-relative geometry measurements.

    The badge rail (`.editor-badge-rail`) is retired: the plot's terrain badges are the
    terrain-affinity strip at the head of the worker controls row, and the footer is the
    band's last row. Both must stay inside the band."""
    browser, base_url = live_browser
    page = browser.new_page(viewport={"width": 1920, "height": 1080})
    try:
        _mount_tile_fixture(page, base_url, _fixture_row(base_url))
        band = page.locator(".slot-editor .editor-band")
        contained = band.evaluate(_BADGES_AND_FOOTER)
        values = page.evaluate("""() => {
          const band = document.querySelector('.slot-editor .editor-band');
          const rect = node => { const r = node.getBoundingClientRect(); return {
            top: r.top, bottom: r.bottom, height: r.height
          }; };
          // Each tile carries its OWN `data-group-id` (editor.js's slot-tile template). The
          // band renders the Runi tile and the item tiles inside the `worker` SECTION, so
          // scoping by the section alone matched five occupied tiles -- "One Line",
          // "Two Line Worker Name", "Runi", "Epic Totem", "The Mystic" -- not the two workers
          // this fixture builds. The tile-level attribute is the discriminator.
          const tiles = [...band.querySelectorAll('.slot-group[data-group-id="worker"] .slot-tile[data-group-id="worker"]:not(.is-empty)')];
          const pp = band.querySelector('.editor-base-pp-row');
          const bandRect = rect(band);
          return {
            band: bandRect,
            tileTops: tiles.map(tile => rect(tile).top - bandRect.top),
            ppTop: rect(pp).top - bandRect.top,
          };
        }""")
        assert [*values["tileTops"], values["ppTop"]] == pytest.approx([_TILE_TOP_Y, _TILE_TOP_Y, _PP_ROW_Y], abs=0.75)
        assert contained["badgesBottom"] <= contained["bandHeight"] + 0.5
        assert contained["footerBottom"] <= contained["bandHeight"] + 0.5
    finally:
        page.close()


_FOOTER_ANCHOR_MUTATION = ".editor-band .slot-editor-footer { inset: auto .8rem 0 !important; }"
# The retired fixed band height. `--eos-band-height` no longer sizes the desktop band (it is
# the scene-scaled `--eos-content-height`, ceres.css), so the old mutation is applied to the
# term that does.
_OLD_BAND_HEIGHT_MUTATION = ".editor-band { --eos-content-height: 17.5rem !important; }"


def _band_geometry_under(browser: Browser, base_url: str, mutation: str) -> dict:
    """Mount the tile fixture on a fresh page, apply one CSS mutation, measure the band."""
    page = browser.new_page(viewport={"width": 1920, "height": 1080})
    try:
        _mount_tile_fixture(page, base_url, _fixture_row(base_url))
        band = page.locator(".slot-editor .editor-band")
        page.add_style_tag(content=mutation)
        measured = band.evaluate(_BADGES_AND_FOOTER)
        measured["ppTop"] = band.evaluate(
            "band => band.querySelector('.editor-base-pp-row').getBoundingClientRect().top - band.getBoundingClientRect().top"
        )
        return measured
    finally:
        page.close()


def test_band_and_footer_anchor_mutations_are_red(live_browser: tuple[Browser, str]) -> None:
    """Red mutation: the old band height and the bottom-anchored footer must each fail.

    The two are applied SEPARATELY because together they can cancel on the PP row (measured
    on the retired fixed band: the bottom-anchored footer alone moved it +21px, the 17.5rem
    band alone left it in place, both together landed 0.016px from healthy). On the
    scene-scaled band the bottom-anchored footer moves the PP row off its anchor (+21px at
    1920) while the footer itself still ends on the band's bottom edge, so that mutation is
    red on the anchor half only; the shrunken band leaves the PP row where it is and is red on
    the containment half -- the footer is pushed out of the band. Neither pretends otherwise.
    """
    browser, base_url = live_browser

    footer = _band_geometry_under(browser, base_url, _FOOTER_ANCHOR_MUTATION)
    assert footer["ppTop"] != pytest.approx(_PP_ROW_Y, abs=0.75)

    shrunk = _band_geometry_under(browser, base_url, _OLD_BAND_HEIGHT_MUTATION)
    assert shrunk["footerBottom"] > shrunk["bandHeight"] + 0.5


def test_ability_hover_keeps_icon_size_and_has_no_long_task_over_100ms(live_browser: tuple[Browser, str]) -> None:
    """MUTATION: restoring the removed ability-icon zoom must change the icon box size."""
    browser, base_url = live_browser
    page = browser.new_page(viewport={"width": 1920, "height": 1080})
    try:
        # the overflow fixture, so the "+2" count is hovered as well as the icons
        _mount_tile_fixture(page, base_url, _fixture_row(base_url, _OVERFLOW_ABILITIES))
        supported = page.evaluate("""() => {
          if (typeof PerformanceObserver !== 'function') return false;
          try {
            window.__ceresLongTasks = [];
            window.__ceresLongTaskObserver = new PerformanceObserver(list => {
              window.__ceresLongTasks.push(...list.getEntries().map(entry => entry.duration));
            });
            window.__ceresLongTaskObserver.observe({type: 'longtask', buffered: false});
            return true;
          } catch (_) { return false; }
        }""")
        assert supported, "browser lacks the longtask PerformanceObserver required by this guard"
        icons = page.locator(f'{_ABILITY_ROW} .ability-icon')
        assert icons.count() > 0
        page.mouse.move(0, 0)
        initial_sizes = icons.evaluate_all("""icons => icons.map(icon => {
          const rect = icon.getBoundingClientRect();
          return {width: rect.width, height: rect.height};
        })""")
        for index in range(icons.count()):
            icon = icons.nth(index)
            icon.hover()
            settle(page)
            hovered = icon.bounding_box()
            assert hovered is not None
            assert abs(hovered["width"] - initial_sizes[index]["width"]) <= 1
            assert abs(hovered["height"] - initial_sizes[index]["height"]) <= 1
        counts = page.locator(f'{_ABILITY_ROW} .slot-ability-count')
        assert counts.count() == 2
        for index in range(2):
            box = counts.nth(index).bounding_box()  # the count lets the pointer through to its card
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            settle(page)
        durations = page.evaluate("""() => {
          window.__ceresLongTaskObserver?.disconnect();
          return window.__ceresLongTasks || [];
        }""")
        assert all(duration <= 100 for duration in durations), durations
    finally:
        page.close()


def test_picker_ring_stays_one_svg_inside_tile(live_browser: tuple[Browser, str]) -> None:
    """Explicit scope guard: the redesign must not alter the existing picker ring;
    the ring remains a single SVG child inside the focused `.slot-tile`."""
    browser, base_url = live_browser
    page = browser.new_page(viewport={"width": 1920, "height": 1080})
    _mount_tile_fixture(page, base_url, _fixture_row(base_url))
    empty = page.locator('.slot-group[data-group-id="worker"] .slot-tile[data-slot-action="add"]').first
    focused = page.locator('.slot-tile.is-picker-focus').first
    for _attempt in range(4):
        empty.click()
        try:
            focused.wait_for(timeout=5_000)
            break
        except Exception:
            continue
    focused.wait_for(timeout=15_000)
    assert focused.locator(":scope > .picker-focus-ring").count() == 1
    assert page.locator('.slot-tile .picker-focus-ring').count() == 1
    page.close()
