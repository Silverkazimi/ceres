"""Independent R-117 browser contracts and landed fault injections.

Only the dedicated test queue runs these guards. Rendered measurements and
screenshots are evidence of fit; maintainer acceptance remains a separate decision.
"""

from __future__ import annotations

import copy
from contextlib import closing
import json
import subprocess
import urllib.parse
from pathlib import Path


import pytest

from .conftest import LIVE_PLAYER, settle, spawn_live_ceres
from .test_candidate_redesign_frontend import _real_detail_row

ROOT = Path(__file__).parents[2]
BASELINE = "97fca000ff0a3c63792dff1ab927f3a16721f9c7"
MOUNTAIN = {"red": .1, "blue": -.5, "green": -.5, "white": 0, "black": .1, "gold": 0}
MIXED = {**MOUNTAIN, "white": None}
NAMES = ["Fire", "Water", "Earth", "Life", "Death", "Dragon"]
PROFILE = "[data-terrain-affinity]"
BADGE = "[data-splinter][data-affinity-state]"
EDITOR_PROFILE = f'.slot-group-controls {PROFILE}[data-affinity-surface="editor-row"]'
PICKER_PROFILE = f".candidate-worker-affinity {PROFILE}"
PRESENTED_PROFILES = f"{EDITOR_PROFILE}, {PICKER_PROFILE}"
VIEWPORT = ".candidate-worker-affinity .terrain-affinity-viewport"
THEMES = ("alchemical", "dark", "light", "wood")


@pytest.fixture(scope="module")
def live_browser():
    with spawn_live_ceres() as live:
        yield live


@pytest.fixture(scope="module")
def mountain_row(live_browser):
    _, base_url = live_browser
    row = copy.deepcopy(_real_detail_row(base_url))
    row.update(terrain="Mountain", biome=MOUNTAIN.copy())
    workers = [copy.deepcopy(w) for w in row["workers"] if not w.get("is_runi")][:2]
    assert workers, " fixture requires a real worker"
    if len(workers) == 1:
        workers.append(copy.deepcopy(workers[0]))
        workers[-1]["asset_ref"] = "r117-second-staked-worker"
    for slot, worker in enumerate(workers, 2):
        worker["slot"] = slot
    row["workers"] = workers
    row["capacity"].update(worker_count=2, max_workers_allowed=5, card_capacity=5, open_slots=3)
    if not row.get("swap_targets") and not row.get("worksite_completion"):
        row["swap_targets"] = [{"target": "grain_farm"}]
    return row


def _candidates(count=4):
    states = [("Fire", .1), ("Water", -.5), ("Neutral", 0), ("Life", None)]
    return [{
        "name": f"Affinity {splinter} {i:03}", "asset_ref": f"r117-{i}", "splinter": splinter,
        "terrain_boost": terrain, "level": 1, "base_pp": 1000, "rarity": "Common",
        "card_set": "chaos", "edition": 3,
        "construction_pp": {"status": "point", "value": 1000, "low": 1000, "high": 1000, "reason": None},
        "plot_impact": {"status": "point", "value": 100, "low": 100, "high": 100, "reason": None},
        "net_gain": 100, "net_gain_breakdown": {},
    } for i in range(count) for splinter, terrain in [states[i % 4]]]


def _mount(page, base_url, row, candidates=None, *, baseline=False, phone=False):
    if baseline:
        for filename in ("editor.js", "candidates.js", "picker-actions.js", "format.js", "icons.js", "terrainAffinity.js", "eos.js", "ceres.css"):
            content = subprocess.check_output(
                ["git", "show", f"{BASELINE}:ceres/static/{filename}"], cwd=ROOT, text=True)
            mime = "text/css" if filename.endswith(".css") else "text/javascript"
            page.route(f"**/static/{filename}*", lambda route, body=content, kind=mime:
                       route.fulfill(status=200, content_type=kind, body=body))
    deed = urllib.parse.quote(row["deed_uid"], safe="")
    # rows.js::loadPlotDetail() reads the detail with GET /api/plots/{deed} only when the board
    # row is already `assets_loaded`; otherwise it POSTs /api/plots/{deed}/expand. Both return
    # the same detail row, so the fixture answers both or the page draws the live plot instead.
    for pattern in (f"**/api/plots/{deed}?*", f"**/api/plots/{deed}/expand*"):
        page.route(pattern, lambda route:
                   route.fulfill(status=200, content_type="application/json", body=json.dumps(row)))
    rows = _candidates() if candidates is None else candidates
    page.route(f"**/api/plots/{deed}/candidates*", lambda route:
               route.fulfill(status=200, content_type="application/json", body=json.dumps({
                   "candidates": rows, "total": len(rows), "source": "test-fixture",
                   "excluded_counts": {}, "notices": [],
               })))
    page.goto(f"{base_url}/?player={LIVE_PLAYER}")
    if phone:
        page.locator(f"article.plot-card[data-deed-uid='{row['deed_uid']}']").tap(timeout=30_000)
        page.locator("#mobile-plot-sheet .mobile-plot-affinity").wait_for(timeout=30_000)
        return
    page.locator(f"tr.plot-row[data-deed-uid='{row['deed_uid']}']").click(timeout=30_000)
    page.locator(".slot-editor .editor-band").wait_for(timeout=30_000)
    page.evaluate("() => document.fonts.ready")
    _wait_presentation(page)


def _wait_presentation(page):
    page.wait_for_function("() => ['ready','degraded'].includes(document.querySelector('.slot-editor .editor-band')?.dataset.plotState)", timeout=30_000)


def _open(page, *, empty=False):
    page.locator(".slot-group[data-group-id='worker'] .slot-tile[data-slot-action='add']").first.click()
    page.locator(".inline-picker").wait_for(timeout=30_000)
    if not empty:
        page.locator(".candidate-row").first.wait_for(timeout=30_000)


def _geometry(page):
    return page.evaluate("""() => {
      const band=document.querySelector('.editor-band'), origin=band.getBoundingClientRect();
      const rect=el=>{const r=el.getBoundingClientRect();return {x:r.x-origin.x,y:r.y-origin.y,width:r.width,height:r.height};};
      const scene=band.querySelector('.editor-scene'), style=getComputedStyle(scene), art=getComputedStyle(scene,'::before');
      const table=document.querySelector('#plot-table');
      return {band:rect(band),main:rect(band.querySelector('.editor-main')),scene:rect(scene),
        tableWidth:table.getBoundingClientRect().width,
        registration:[style.backgroundSize,style.backgroundPosition,art.backgroundImage,art.backgroundSize,art.backgroundPosition,art.bottom,getComputedStyle(scene,'::after').bottom],
        tiles:[...band.querySelectorAll('.slot-tile')].map(rect),
        facts:[...band.querySelectorAll('.editor-facts, .slot-editor-footer')].map(rect)};
    }""")


def _assert_geometry(actual, expected):
    assert actual["registration"] == expected["registration"], "G6 unchanged art crop"
    assert actual["tableWidth"] == pytest.approx(expected["tableWidth"], abs=.5), "G6 zero added table width"
    for key in ("band", "main", "scene"):
        assert actual[key] == pytest.approx(expected[key], abs=.5), f"G6 zero added {key} geometry"
    for key in ("tiles", "facts"):
        assert len(actual[key]) == len(expected[key]), f"G6 {key} preserved"
        for a, b in zip(actual[key], expected[key]):
            assert a == pytest.approx(b, abs=.5), f"G6 {key} registration"


def _assert_zero_intrinsic_growth(page):
    # The controls can move when the inline group is absent. Removing it must
    # leave the plot artwork and the table's width unchanged.
    before = _geometry(page)
    run = page.locator(".editor-splinter-affinity")
    run.evaluate("el => el.style.setProperty('display', 'none', 'important')")
    after = _geometry(page)
    run.evaluate("el => el.removeAttribute('style')")
    assert after["tableWidth"] == pytest.approx(before["tableWidth"], abs=.5), "G6 zero intrinsic table growth"
    for name in ("band", "main", "scene"):
        assert after[name] == pytest.approx(before[name], abs=.5), f"G6 zero intrinsic growth of {name}"
    assert after["registration"] == before["registration"], "G6 unchanged art crop"


def _assert_placement(page, *, picker=True):
    assert page.locator(EDITOR_PROFILE).count() == 1, "G5 one terrain profile in the plot controls"
    assert page.locator(".slot-editor-footer > .worksite-change-btn").count() <= 1
    assert page.locator(".editor-band > .editor-main").count() == 1, "G5 direct main"
    assert page.locator(".editor-band > .editor-scene").count() == 1, "G5 direct scene"
    assert page.locator(f"tr.plot-row {PROFILE}, .slot-tile {PROFILE}, .candidate-row {PROFILE}, .editor-scene {PROFILE}").count() == 0, "G5 no repeated/decorative run"
    if picker:
        assert page.locator(f".picker-bar {PICKER_PROFILE}").count() == 1, "G5 worker filter bar owns run"
        assert page.locator(PICKER_PROFILE).is_visible(), "G5 worker filter profile visible"
    assert page.locator(PRESENTED_PROFILES).count() == (2 if picker else 1), "G5 constant profile count"


def _expected_states(biome):
    result = []
    for key in MOUNTAIN:
        value = biome.get(key)
        result.append("unknown" if type(value) not in (int, float) else
                      "favoured" if value > 0 else "penalised" if value < 0 else "unchanged")
    return result


def _assert_badges(page, biome):
    states = _expected_states(biome)
    order = {state: i for i, state in enumerate(("favoured", "unchanged", "unknown", "penalised"))}
    peers = sorted(zip(NAMES, states), key=lambda peer: order[peer[1]])
    for profile in page.locator(PRESENTED_PROFILES).all():
        is_picker = profile.get_attribute("data-affinity-surface") == "picker"
        expected_peers = peers.copy()
        if is_picker:
            favoured = sum(state == "favoured" for _, state in expected_peers)
            expected_peers.insert(favoured, ("Neutral", "unchanged"))
        expected = [state for _, state in expected_peers]
        badges = profile.locator(BADGE)
        assert badges.count() == len(expected_peers), "G4 only the picker includes the Neutral filter"
        assert badges.evaluate_all("els=>els.map(el=>el.dataset.splinter)") == [name for name, _ in expected_peers], "G4 meaning first and default splinter order within state"
        assert badges.evaluate_all("els=>els.map(el=>el.dataset.affinityState)") == expected, "G4 known zero differs from unavailable"
        for index, badge in enumerate(badges.all()):
            state = expected[index]
            assert badge.evaluate("el => el.tagName") == ("BUTTON" if is_picker else "SPAN")
            if is_picker:
                assert badge.evaluate("el => el.tabIndex") == 0, "G7 picker filters remain keyboard accessible"
                assert badge.get_attribute("aria-pressed") in ("true", "false")
            else:
                assert badge.get_attribute("role") == "img", "G4 static image role"
                assert badge.get_attribute("tabindex") is None
            name = badge.get_attribute("aria-label") or ""
            assert expected_peers[index][0] in name, "G4 factual identity name"
            assert "Mountain" in name, "G4 named terrain"
            word = {"unknown": "not reported", "unchanged": "no change", "favoured": "bonus", "penalised": "penalty"}[state]
            assert word in name, "G4 factual state name"
            assert badge.get_attribute("data-tip") == f"{expected_peers[index][0]} splinter", "G4 tooltip names splinter"
            assert word in (badge.get_attribute("data-tip-body") or ""), "G4 tooltip states terrain effect"
            if state == "unknown":
                assert "zero" not in name and "0%" not in name, "G4 unavailable is never zero"
                assert badge.get_attribute("data-tip-key") is None, "G4 unavailable tooltip never fabricates zero"
            else:
                is_neutral = expected_peers[index][0] == "Neutral"
                expected_key = ("No terrain effect" if is_neutral else
                                {"favoured": "+10%", "penalised": "−50%", "unchanged": "0%"}[state])
                assert expected_key in name, "G4 accessible label carries signed modifier"
                assert expected_key in (badge.get_attribute("data-tip-body") or ""), "G4 tooltip carries signed modifier"
            style = badge.evaluate("el=>{const s=getComputedStyle(el);return {opacity:s.opacity,display:s.display,visibility:s.visibility,width:s.width,height:s.height,border:s.borderTopStyle};}")
            dimmed = is_picker and badge.evaluate("""el => el.parentElement.querySelector('.is-selected') !== null
                && !el.classList.contains('is-selected')""")
            assert style["display"] != "none" and style["visibility"] == "visible", "G4 badges stay visible"
            if not dimmed:
                assert float(style["opacity"]) == pytest.approx(1), "G4 unavailable visibly opaque"
            root = float(badge.evaluate("el=>parseFloat(getComputedStyle(document.documentElement).fontSize)"))
            size = 1.5 if is_picker else 1.875
            assert float(style["width"].replace("px", "")) == pytest.approx(size * root, abs=.5), "G4 fixed circular bubble"
            assert float(style["height"].replace("px", "")) == pytest.approx(size * root, abs=.5), "G4 fixed circular bubble"
            assert badge.evaluate("el=>getComputedStyle(el).borderRadius") in ("50%", f"{size * root / 2:g}px"), "G4 circular bubble"
            assert badge.locator(".splinter-icon[aria-hidden='true']").count() == 1, "G4 decorative official identity"
            assert badge.locator("svg").count() == 0, "G4 no state symbols"
            icon = badge.locator(".splinter-icon")
            assert icon.evaluate("el=>{const r=el.getBoundingClientRect(),root=parseFloat(getComputedStyle(document.documentElement).fontSize);return [r.width/root,r.height/root]}") == pytest.approx([size * 2 / 3] * 2, abs=.05), "G4 original icon canvas"


def _assert_no_visible_copy(page):
    for profile in page.locator(PRESENTED_PROFILES).all():
        assert profile.inner_text().strip() == "", "G4 no visible affinity prose"
        assert profile.locator("text, title, [title], .terrain-affinity-bar").count() == 0, "G4 no surface text/bar/native tooltip"
        profile.hover(force=True)
        assert profile.inner_text().strip() == "", "G4 no hover prose"
        shell = profile.locator("xpath=ancestor::span[contains(@class,'terrain-affinity-scroll')]").first
        assert shell.locator("svg, path, text, .terrain-affinity-edge svg, .terrain-affinity-edge path").count() == 0, "G4 no visible or generated symbols"
        assert shell.evaluate("el=>{const ok=new Set(['none','normal','\"\"',\"''\"]);return [el,...el.querySelectorAll('*')].every(n=>ok.has(getComputedStyle(n,'::before').content)&&ok.has(getComputedStyle(n,'::after').content))}"), "G4 no generated symbol content"


def _ax_nodes(page):
    client = page.context.new_cdp_session(page)
    try:
        return [n for n in client.send("Accessibility.getFullAXTree")["nodes"] if not n.get("ignored")]
    finally:
        client.detach()


def _assert_accessible(page):
    nodes = _ax_nodes(page)
    names = [(n.get("role", {}).get("value"), n.get("name", {}).get("value", "")) for n in nodes]
    for profile in page.locator(PRESENTED_PROFILES).all():
        group_name = profile.get_attribute("aria-label")
        assert group_name and ("group", group_name) in names, "G4 named group in accessibility tree"
        role = "button" if profile.get_attribute("data-affinity-surface") == "picker" else "image"
        for badge in profile.locator(BADGE).all():
            assert (role, badge.get_attribute("aria-label")) in names, "G4 every factual badge exposed"
    facts = [name for role, name in names if role == "image" and name.startswith(tuple(NAMES)) and "terrain" in name]
    assert len(set(facts)) == 6, "G4 six informational images in the plot"
    assert not any(role == "image" and name.startswith("Neutral") and "terrain" in name for role, name in names), "G4 no invisible Neutral affinity entry"


def _assert_fit(page):
    measured = page.locator(EDITOR_PROFILE).evaluate("""group => {
      const rect=el=>{const r=el.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height};};
      const controls=group.closest('.slot-group-controls');
      const picker=document.querySelector('.candidate-visible-slice');
      return {run:rect(group),controls:rect(controls),host:rect(group.closest('.editor-splinter-affinity')),
        size:parseFloat(getComputedStyle(document.documentElement).fontSize)*1.875,
        badges:[...group.querySelectorAll('[data-splinter]')].map(rect),
        neighbours:[...controls.querySelectorAll(':scope > button,:scope > .editor-plot-lock')].map(rect),
        tiles:[...document.querySelectorAll('.editor-band .slot-tile')].map(rect),
        wrap:getComputedStyle(group).flexWrap,
        gated:!!group.closest('[inert],[aria-hidden="true"]'),
        pickerOverflow:picker?picker.scrollWidth-picker.clientWidth:null,
        pageOverflow:document.documentElement.scrollWidth-document.documentElement.clientWidth};
    }""")
    run, host, size = measured["run"], measured["host"], measured["size"]
    assert measured["wrap"] == "nowrap", "G6 no badge wrapping"
    assert run["left"] == pytest.approx(host["left"], abs=.5), "G6 run stays aligned with its control"
    assert run["top"] == pytest.approx(measured["controls"]["top"], abs=.5), "G6 aligns to plot control row"
    for badge in measured["badges"]:
        assert badge["width"] == pytest.approx(size, abs=.5), "G6 bubble width"
        assert badge["height"] == pytest.approx(size, abs=.5), "G6 badge height"
        assert run["left"] - .5 <= badge["left"] < badge["right"] <= run["right"] + .5, "G6 bubbles stay in run"
        assert run["top"] - .5 <= badge["top"] < badge["bottom"] <= run["bottom"] + .5, "G6 bubbles stay in row"
    for target in measured["tiles"] + measured["neighbours"]:
        overlap_x = min(run["right"], target["right"]) - max(run["left"], target["left"])
        overlap_y = min(run["bottom"], target["bottom"]) - max(run["top"], target["top"])
        assert min(overlap_x, overlap_y) <= .5, "G6 bubbles leave other plot controls unobstructed"
    assert not measured["gated"], "G19 affinity remains available in the plot controls"
    assert measured["pageOverflow"] <= 1, "G6 no page overflow"
    assert measured["pickerOverflow"] is None or measured["pickerOverflow"] <= 1, "G6 local overflow cannot widen picker"
    return measured


def _candidate_structure(page):
    return page.locator(".candidate-row").evaluate_all("""rows=>rows.map(row=>{
      const copy=row.cloneNode(true);
      // Portrait loading is independent of the plot's terrain facts.
      copy.querySelector('.candidate-art')?.remove();
      for (const value of copy.querySelectorAll('.candidate-terrain > strong')) value.removeAttribute('class');
      return copy.outerHTML;
    })""")


@pytest.mark.parametrize("biome", [MOUNTAIN, MIXED, {}, {key: 0 for key in MOUNTAIN}])
def test_inline_truth_and_accessibility(live_browser, mountain_row, biome):
    browser, base_url = live_browser
    with closing(browser.new_page(viewport={"width": 1920, "height": 1080})) as page:
        _mount(page, base_url, {**mountain_row, "biome": biome})
        _assert_placement(page, picker=False)
        _open(page)
        _assert_placement(page)
        _assert_badges(page, biome)
        _assert_accessible(page)
        _assert_no_visible_copy(page)
        page.add_style_tag(content=f"{PROFILE} {{filter:grayscale(1)}}")
        _assert_badges(page, biome)
        _assert_accessible(page)


def _assert_tooltip_hit_targets(page):
    for badge in page.locator(EDITOR_PROFILE).locator(BADGE).all():
        assert badge.evaluate("el=>{const r=el.getBoundingClientRect(),hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);return getComputedStyle(el).pointerEvents==='auto'&&(hit===el||el.contains(hit));}"), "G4 each editor tooltip has a real badge hit target"


@pytest.mark.parametrize("input_kind", ["hover", "keyboard"])
def test_each_semantic_state_uses_shared_tooltip(live_browser, mountain_row, input_kind):
    browser, base_url = live_browser
    with closing(browser.new_page(viewport={"width": 1920, "height": 1080})) as page:
        _mount(page, base_url, {**mountain_row, "biome": MIXED})
        _open(page)
        _assert_tooltip_hit_targets(page)
        before = _geometry(page)
        tooltip = page.locator("#ceres-tooltip")
        assert tooltip.count() == 1, "G4 reuses exactly one product tooltip"
        surfaces = (PICKER_PROFILE,) if input_kind == "keyboard" else (EDITOR_PROFILE, PICKER_PROFILE)
        for surface in surfaces:
            for state, expected in (("favoured", "+10%"), ("unchanged", "0%"), ("penalised", "−50%"), ("unknown", "not reported")):
                badge = page.locator(surface).locator(f'[data-affinity-state="{state}"]:not([data-splinter="Neutral"])').first
                badge.scroll_into_view_if_needed()
                if input_kind == "hover":
                    box = badge.bounding_box()
                    assert box
                    page.mouse.move(max(0, box["x"] - 30), max(0, box["y"] - 30))
                    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=6)
                else:
                    page.keyboard.press("Tab")
                    badge.focus()
                    assert badge.evaluate("el=>el.matches(':focus-visible')"), "G4 keyboard tooltip has visible focus"
                    assert badge.evaluate("el=>parseFloat(getComputedStyle(el).outlineOffset)>=0"), "G4 focus outline leaves original icon pixels intact"
                tooltip.wait_for(state="visible")
                text = tooltip.inner_text()
                assert badge.get_attribute("data-splinter") in text and "Mountain" in text, "G4 visible tooltip identifies splinter and terrain"
                assert expected in text, "G4 visible tooltip carries semantic state value"
                if state == "unknown":
                    assert "0%" not in text, "G4 visible unknown tooltip never fabricates zero"
                assert badge.inner_text() == "", "G4 tooltip adds no surface prose"
                # Leaving the badge dismisses its tooltip without asking the picker to
                # close (Escape belongs to both surfaces).
                if input_kind == "keyboard":
                    badge.blur()
                else:
                    page.mouse.move(0, 0)
                tooltip.wait_for(state="hidden")
        _assert_geometry(_geometry(page), before)


def test_phone_affinity_explains_terrain_on_long_press(live_browser, mountain_row):
    browser, base_url = live_browser
    with closing(browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)) as page:
        _mount(page, base_url, {**mountain_row, "biome": MIXED}, phone=True)
        fire = page.locator("#mobile-plot-sheet .mobile-plot-affinity [data-splinter='Fire']")
        fire.scroll_into_view_if_needed()
        box = fire.bounding_box()
        assert box
        point = {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}
        tooltip = page.locator("#ceres-tooltip")
        client = page.context.new_cdp_session(page)
        try:
            client.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
            tooltip.wait_for(state="visible", timeout=5_000)
            text = " ".join(tooltip.inner_text().split())
            assert "Fire splinter" in text
            assert "Mountain terrain bonus +10%" in text
        finally:
            client.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
            client.detach()


def test_tooltip_hit_guard_rejects_pointer_disabled_mutation(live_browser, mountain_row):
    browser, base_url = live_browser
    with closing(browser.new_page(viewport={"width": 1920, "height": 1080})) as page:
        _mount(page, base_url, {**mountain_row, "biome": MIXED})
        badge = page.locator(EDITOR_PROFILE).locator('[data-affinity-state="favoured"]').first
        badge.evaluate("el=>el.style.pointerEvents='none'")
        assert badge.evaluate("el=>getComputedStyle(el).pointerEvents==='none'"), "disable_bonus_tooltip_pointer mutation landed"
        with pytest.raises(AssertionError, match="G4 each editor tooltip has a real badge hit target"):
            _assert_tooltip_hit_targets(page)




@pytest.mark.parametrize("css", [
    '.editor-band:has(.editor-splinter-affinity:not([style])) {min-block-size:30rem!important}',
    '.editor-main:has(.editor-splinter-affinity:not([style])) {margin-inline-start:4rem!important}',
    '.editor-band:has(.editor-splinter-affinity:not([style])) > .editor-scene {inset-inline-start:4rem!important}',
])
def test_zero_intrinsic_growth_rejects_landed_mutation(live_browser, mountain_row, css):
    browser, base_url = live_browser
    with closing(browser.new_page(viewport={"width": 1920, "height": 1080})) as page:
        _mount(page, base_url, mountain_row)
        _assert_zero_intrinsic_growth(page)
        page.add_style_tag(content=css)
        with pytest.raises(AssertionError, match="G6 zero intrinsic growth"):
            _assert_zero_intrinsic_growth(page)




def test_header_constant_cost_and_nonworker_scope(live_browser, mountain_row):
    browser, base_url = live_browser
    results = []
    for count in (1, 100):
        with closing(browser.new_page(viewport={"width": 1920, "height": 1080})) as page:
            _mount(page, base_url, mountain_row, _candidates(count))
            _open(page)
            assert 0 < page.locator(".candidate-row").count() <= count
            _assert_placement(page)
            profile = page.locator(PICKER_PROFILE)
            results.append((profile.inner_html(), profile.bounding_box()["height"]))
            for group in ("runi", "totem", "title", "power_core"):
                page.evaluate("""async group=>{
                  const {S}=await import('/static/state.js');
                  const {renderInlineCandidatePicker}=await import('/static/candidates.js');
                  S.CERES_PICKER.groupId=group;
                  document.querySelector('.candidate-visible-slice').outerHTML=renderInlineCandidatePicker(S.CERES_PICKER.row);
                }""", group)
                assert page.locator(f".inline-picker {PROFILE}").count() == 0, "G5 worker-only profile"
    assert results[0][0] == results[1][0], "G5 constant profile markup regardless of candidate count"
    assert results[0][1] == pytest.approx(results[1][1], abs=.5), "G5 constant profile height regardless of candidate count"


def test_shared_model_reaches_both_surfaces(live_browser, mountain_row):
    browser, base_url = live_browser
    source = (ROOT / "ceres/static/format.js").read_text(encoding="utf-8")
    anchor = "Object.freeze(['red', 'Fire']),"
    assert source.count(anchor) == 1, "shared-join mutation anchor must exist exactly once"
    mutated = source.replace(anchor, "Object.freeze(['red', ' model probe']),", 1)
    assert mutated != source
    with closing(browser.new_page(viewport={"width": 1920, "height": 1080})) as page:
        page.route("**/static/format.js*", lambda route: route.fulfill(status=200, content_type="text/javascript", body=mutated))
        _mount(page, base_url, mountain_row)
        _open(page)
        for selector in (EDITOR_PROFILE, PICKER_PROFILE):
            names = page.locator(selector).locator(BADGE).evaluate_all("els=>els.map(el=>el.dataset.splinter)")
            assert " model probe" in names and "Fire" not in names, "model mutation must land in both real renderers"
        with pytest.raises(AssertionError, match="G4 meaning first and default splinter order within state"):
            _assert_badges(page, MOUNTAIN)


def _scroll_state(page):
    return page.locator(VIEWPORT).evaluate("""el=>{
      const rect=node=>{const r=node.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height};};
      const root=parseFloat(getComputedStyle(document.documentElement).fontSize), box=rect(el);
      return {root,box,cell:rect(el.closest('.candidate-worker-affinity')),left:el.scrollLeft,max:el.scrollWidth-el.clientWidth,
        overflow:getComputedStyle(el).overflowX,tab:el.getAttribute('tabindex'),
        focus:{active:el.matches(':focus-visible'),outline:getComputedStyle(el).outlineStyle,width:parseFloat(getComputedStyle(el).outlineWidth),offset:parseFloat(getComputedStyle(el).outlineOffset),shadow:getComputedStyle(el).boxShadow},
        badges:[...el.querySelectorAll('[data-splinter]')].map(b=>({name:b.dataset.splinter,box:rect(b)})),
        edges:[...el.parentElement.querySelectorAll('.terrain-affinity-edge')].map(edge=>({box:rect(edge),shadow:getComputedStyle(edge).boxShadow,outline:getComputedStyle(edge).outlineStyle,outlineWidth:parseFloat(getComputedStyle(edge).outlineWidth),visible:!edge.hidden&&getComputedStyle(edge).display!=='none'&&getComputedStyle(edge).visibility!=='hidden'}))};
    }""")


def _assert_visible_badge(page, name):
    state = _scroll_state(page)
    badge = next(b for b in state["badges"] if b["name"] == name)["box"]
    box = state["box"]
    assert badge["left"] >= box["left"] - 1 and badge["right"] <= box["right"] + 1, f"G7 {name} fully reachable"
    assert badge["top"] >= box["top"] - 1 and badge["bottom"] <= box["bottom"] + 1, "G7 no vertical badge clipping"
    focus=state["focus"]
    assert focus["active"], "G7 endpoint fixture has visible keyboard focus"
    assert focus["shadow"] == "none", f"G7 focus paint must not obscure settled {name}"
    assert focus["outline"] == "none" or focus["width"] == 0 or focus["offset"] >= 0, f"G7 focus paint must not obscure settled {name}"
    for edge in state["edges"]:
        if edge["visible"]:
            assert edge["shadow"] == "none" and (edge["outline"] == "none" or edge["outlineWidth"] == 0), f"G7 shade paint stays inside measured gap beside {name}"
            e = edge["box"]
            overlap = min(e["right"], badge["right"]) - max(e["left"], badge["left"])
            assert overlap <= .5, f"G7 indicator must not cover settled {name}"


def _assert_scroll_contract(page):
    state = _scroll_state(page)
    assert state["max"] > 0, "G7 floor fixture must actually overflow"
    assert state["overflow"] == "auto", "G7 overflow scrolls rather than clips"
    assert state["tab"] == "0", "G7 one overflow-only focus target"
    assert page.locator(f"{PICKER_PROFILE} button{BADGE}:not([tabindex='-1'])").count() == 7, "G7 every filter is keyboard reachable"
    assert state["box"]["height"] == pytest.approx(2.1 * state["root"], abs=1), "G7 scrollbar consumes no row height"
    assert state["box"]["left"] >= state["cell"]["left"] - 1 and state["box"]["right"] <= state["cell"]["right"] + 1, "G7 viewport stays in Worker cell"
    viewport = page.locator(VIEWPORT)
    viewport.focus()
    viewport.press("Home")
    page.wait_for_function("document.querySelector('.candidate-worker-affinity .terrain-affinity-viewport').scrollLeft < 1")
    _assert_visible_badge(page, "Fire")
    reached = {"Fire"}
    for step in range(8):
        viewport.press("ArrowRight")
        settle(page)
        current = _scroll_state(page)
        if step == 0:
            assert current["left"] > 1, "G7 every badge reachable with Right: first key advances the viewport"
        reached.update(b["name"] for b in current["badges"]
                       if b["box"]["left"] >= current["box"]["left"] - 1 and b["box"]["right"] <= current["box"]["right"] + 1)
    assert reached == {*NAMES, "Neutral"}, "G7 every badge reachable with Right"
    viewport.press("End")
    page.wait_for_function("(()=>{const el=document.querySelector('.candidate-worker-affinity .terrain-affinity-viewport');return el.scrollLeft>=el.scrollWidth-el.clientWidth-1})()")
    _assert_visible_badge(page, state["badges"][-1]["name"])
    viewport.press("ArrowLeft")
    page.wait_for_function("(()=>{const el=document.querySelector('.candidate-worker-affinity .terrain-affinity-viewport');return el.scrollLeft<el.scrollWidth-el.clientWidth-1})()")
    viewport.press("Home")
    page.wait_for_function("document.querySelector('.candidate-worker-affinity .terrain-affinity-viewport').scrollLeft < 1")
    _assert_visible_badge(page, "Fire")
    viewport.hover()
    page.mouse.wheel(500, 0)
    page.wait_for_function("(()=>{const el=document.querySelector('.candidate-worker-affinity .terrain-affinity-viewport');return el.scrollLeft>=el.scrollWidth-el.clientWidth-1})()")
    _assert_visible_badge(page, state["badges"][-1]["name"])
    page.mouse.wheel(-500, 0)
    page.wait_for_function("document.querySelector('.candidate-worker-affinity .terrain-affinity-viewport').scrollLeft < 1")
    _assert_visible_badge(page, "Fire")
    _assert_accessible(page)
    _assert_no_visible_copy(page)


@pytest.mark.parametrize("root", [16, 32])
def test_worker_track_floor_scrolls_first_to_last_semantic_peer_and_back(live_browser, mountain_row, root):
    browser, base_url = live_browser
    with closing(browser.new_page(viewport={"width": 120 * root, "height": 1080})) as page:
        _mount(page, base_url, {**mountain_row, "biome": MIXED})
        _open(page)
        page.evaluate("size=>document.documentElement.style.fontSize=`${size}px`", root)
        page.add_style_tag(content=".candidate-worker-affinity {inline-size:8.5rem; max-inline-size:8.5rem !important;}")
        page.wait_for_function("document.querySelector('.candidate-worker-affinity .terrain-affinity-viewport').getAttribute('tabindex')==='0'")
        cell = page.locator(".candidate-worker-affinity").bounding_box()
        assert cell["width"] == pytest.approx(8.5 * root, abs=.5), "G7 measured actual Worker floor"
        _assert_scroll_contract(page)
        page.evaluate("document.querySelector('.candidate-worker-affinity').style.cssText='inline-size:20rem;max-inline-size:20rem!important'")
        page.wait_for_function("document.querySelector('.candidate-worker-affinity .terrain-affinity-viewport').getAttribute('tabindex')===null")
        state = _scroll_state(page)
        assert state["max"] <= 1, "G7 resize removes overflow"
        assert not any(edge["visible"] for edge in state["edges"]), "G7 resize removes overflow indicators"
        page.locator(".picker-close").click()
        _open(page)
        page.wait_for_function("document.querySelector('.candidate-worker-affinity .terrain-affinity-viewport').getAttribute('tabindex')==='0'")
        _assert_scroll_contract(page)


def test_container_boundary_keeps_worker_states_and_metric_registration(live_browser, mountain_row):
    browser, base_url = live_browser
    with closing(browser.new_page(viewport={"width": 1920, "height": 1080})) as page:
        _mount(page, base_url, mountain_row)
        _open(page)
        for width in (865, 863, 865):
            page.locator(".candidate-visible-slice").evaluate("(el,width)=>{el.style.inlineSize=`${width}px`;el.style.maxInlineSize=`${width}px`;}", width)
            profile = page.locator(PICKER_PROFILE)
            assert profile.is_visible(), "G6 breakpoint never hides Worker facts"
            assert profile.locator('[aria-pressed]').count() == 7, "G6 all seven filters remain"
            assert page.locator(".candidate-row").first.locator(".candidate-metric").count() == 5
            assert page.locator(".candidate-visible-slice").evaluate("el=>el.scrollWidth-el.clientWidth") <= 1


def _contrast_samples(page):
    return page.locator(PRESENTED_PROFILES).locator(BADGE).evaluate_all("""badges=>{
      const canvas=document.createElement('canvas');canvas.width=canvas.height=1;
      const ctx=canvas.getContext('2d',{willReadFrequently:true});
      const rgba=color=>{ctx.clearRect(0,0,1,1);ctx.fillStyle=color;ctx.fillRect(0,0,1,1);return [...ctx.getImageData(0,0,1,1).data];};
      const luminance=color=>rgba(color).slice(0,3).map(v=>v/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4).reduce((sum,v,i)=>sum+v*[.2126,.7152,.0722][i],0);
      const ratio=(a,b)=>{const x=luminance(a),y=luminance(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05);};
      return badges.map(badge=>{
        const s=getComputedStyle(badge),icon=badge.querySelector('.splinter-icon'),is=getComputedStyle(icon);
         return {name:badge.dataset.splinter,state:badge.dataset.affinityState,opacity:s.opacity,alpha:rgba(s.backgroundColor)[3],
           dimmed: badge.matches('button:not(.is-selected)') && !!badge.parentElement.querySelector('.is-selected'),
           image:icon.hasAttribute('src')?icon.currentSrc:'',iconAlpha:rgba(is.backgroundColor)[3],iconOpacity:is.opacity,
           frame:ratio(s.color,s.backgroundColor)};
      });
    }""")


def _assert_contrast(page):
    samples = _contrast_samples(page)
    assert len(samples) == 13, "G9 nonempty contrast sample for both surfaces"
    for sample in samples:
        assert sample["alpha"] == 255, "G9 opaque backing and state"
        if not sample["dimmed"]:
            assert sample["opacity"] == "1", "G9 opaque backing and state"
        assert "/static/assets/splinter/" in sample["image"], "G9 original official image remains visible"
        assert sample["iconOpacity"] == "1", "G9 opaque original icon"
        assert sample["frame"] >= 4.5, "G9 ring ink contrast at least 4.5"


def _sign_style_snapshot(page):
    return page.locator(".candidate-row").evaluate_all("""rows=>rows.map(row=>{
      const cell=row.querySelector('.candidate-terrain'),label=cell.querySelector('small'),icon=row.querySelector('.candidate-identity .splinter-icon');
      const style=el=>{const s=getComputedStyle(el);return {color:s.color,background:s.backgroundColor,border:s.borderColor,filter:s.filter};};
      return {row:style(row),cell:style(cell),label:style(label),icon:style(icon),tooltip:cell.getAttribute('data-tip-body')};
    })""")




def test_profiles_update_from_plot_without_candidate_selection(live_browser, mountain_row):
    browser, base_url = live_browser
    with closing(browser.new_page(viewport={"width": 1920, "height": 1080})) as page:
        requests = []
        page.on("request", lambda request: requests.append(request.url) if "/api/" in request.url else None)
        _mount(page, base_url, mountain_row)
        _open(page)
        first = page.locator(PICKER_PROFILE).inner_html()
        candidate_before = _candidate_structure(page)
        before_requests = len(requests)
        page.evaluate("""async row=>{
          const {S}=await import('/static/state.js');
          const {BOARD}=await import('/static/board.js');
           const {renderSlotEditor}=await import('/static/editor.js');
          const {beforePlotContentReplace,mountPlotPresentation}=await import('/static/eos.js');
          const {initPickerFilterDropdowns}=await import('/static/picker-actions.js');
          Object.assign(BOARD.plots.find(plot=>plot.deed_uid===row.deed_uid),row);
          S.CERES_PICKER.row=row;
          beforePlotContentReplace(row.deed_uid);
          document.querySelector('.slot-editor').outerHTML=renderSlotEditor(row);
          mountPlotPresentation(row, document.querySelector('.editor-band'), {dataReady:true});
          initPickerFilterDropdowns(document);
        }""", {**mountain_row, "biome": MIXED})
        _wait_presentation(page)
        assert page.locator(PICKER_PROFILE).inner_html() != first, "G8 plot change must refresh header"
        _assert_badges(page, MIXED)
        _assert_accessible(page)
        assert _candidate_structure(page) == candidate_before, "G8 independent plot facts leave candidates intact"
        assert len(requests) == before_requests, "G8 affinity introduces no API requests"
        page.locator("[data-picker-action='sort'][data-sort='name']").click()
        page.wait_for_function("document.querySelector('[data-sort=\"name\"]').classList.contains('is-active')")
        _assert_badges(page, MIXED)
        _assert_placement(page)


@pytest.mark.parametrize("status", ["loading", "empty", "error"])
def test_header_fact_survives_candidate_response_states(live_browser, mountain_row, status):
    browser, base_url = live_browser
    with closing(browser.new_page(viewport={"width": 1920, "height": 1080})) as page:
        _mount(page, base_url, {**mountain_row, "biome": MIXED}, [])
        _open(page, empty=True)
        page.evaluate("""async status=>{
          const {S}=await import('/static/state.js');
          const {renderInlineCandidatePicker}=await import('/static/candidates.js');
          S.CERES_PICKER.loading=status==='loading';
          S.CERES_PICKER.error=status==='error'?' injected candidate error':null;
          S.CERES_PICKER.candidates=[];
          document.querySelector('.candidate-visible-slice').outerHTML=renderInlineCandidatePicker(S.CERES_PICKER.row);
        }""", status)
        _assert_placement(page)
        _assert_badges(page, MIXED)
        _assert_accessible(page)


def _render_plaque_case(page, row, status):
    page.evaluate("""async ({row,status})=>{
      const {CERES_STAGE}=await import('/static/staging.js');
      const {renderSlotEditor}=await import('/static/editor.js');
      const {beforePlotContentReplace,mountPlotPresentation}=await import('/static/eos.js');
      CERES_STAGE.splice(0);
      if(status==='range' || status==='unknown') delete row.base_pp;
      if(status==='overcap') row.workers[0].base_pp = row.base_pp_cap + 1000000;
      if(status!=='unstaged') CERES_STAGE.push({deed_uid:row.deed_uid,group_id:'worker',slot_index:0,action:'stake',
        _asset:row.workers[0],base:{status:status==='overcap'?'point':status,value:['range','unknown'].includes(status)?null:1000000,
          low:status==='range'?500000:null,high:status==='range'?1000000:null,reason:status==='unknown'?'Base PP unavailable':null}});
      beforePlotContentReplace(row.deed_uid);
      document.querySelector('.slot-editor').outerHTML=renderSlotEditor(row);
      mountPlotPresentation(row, document.querySelector('.editor-band'), {dataReady:true});
    }""", {"row": row, "status": status})
    _wait_presentation(page)


def _assert_plaque(page, *, present, cap=False):
    _assert_placement(page, picker=False)
    plaque = page.locator(".editor-change-badges .editor-change-badge").filter(has_text="Total Base")
    assert plaque.count() == int(present), "G9 staged Total Base badge conditions"
    if not present:
        return
    measure = plaque.evaluate("""el=>{
      const rect=node=>{const r=node.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height};};
      const anchor=el.parentElement,run=document.querySelector('.editor-splinter-affinity [data-terrain-affinity]');
      const content=[...el.querySelectorAll('strong,.change-badge-cap')];
      return {root:parseFloat(getComputedStyle(document.documentElement).fontSize),box:rect(el),anchor:rect(anchor),run:rect(run),
        content:content.map(node=>{const s=getComputedStyle(node),range=document.createRange();range.selectNodeContents(node);return {box:rect(node),text:node.textContent,visible:s.display!=='none'&&s.visibility==='visible'&&s.opacity==='1',
          font:parseFloat(s.fontSize),overflow:node.scrollWidth-node.clientWidth,heightClipped:['hidden','clip'].includes(s.overflowY)&&node.scrollHeight>node.clientHeight+1,lines:[...range.getClientRects()].map(r=>({left:r.left,right:r.right,top:r.top,bottom:r.bottom}))};})};
    }""")
    box, run, root = measure["box"], measure["run"], measure["root"]
    # The figure and cap warning share one line within the plot controls.
    assert box["height"] <= 1.875 * root + .5, "G9 Total Base badge fits the control row"
    overlap_x = min(box["right"], run["right"]) - max(box["left"], run["left"])
    overlap_y = min(box["bottom"], run["bottom"]) - max(box["top"], run["top"])
    assert min(overlap_x, overlap_y) <= .5, "G9 Total Base badge does not cover terrain affinity"
    for child in measure["content"]:
        assert child["visible"] and child["text"].strip(), "G9 meaningful Total Base badge content visible"
        assert child["overflow"] <= 1, "G9 no ellipsis or horizontal clipping"
        assert not child["heightClipped"], "G9 complete Total Base badge text fits height"
        for line in child["lines"]:
            assert line["left"] >= box["left"] - .5 and line["right"] <= box["right"] + .5, "G9 complete plaque text fits width"
            assert line["top"] >= box["top"] - .5 and line["bottom"] <= box["bottom"] + .5, "G9 complete Total Base badge text fits height"
    assert plaque.locator(":scope > strong").evaluate("el=>parseFloat(getComputedStyle(el).fontSize)") >= .9 * root - .5, "G9 figure remains readable"
    if cap:
        warning = plaque.locator(".change-badge-cap")
        assert warning.count() == 1 and "cap" in warning.inner_text() and "−" in warning.inner_text(), "G9 over-cap warning remains complete"
        assert warning.evaluate("el=>parseFloat(getComputedStyle(el).fontSize)") >= .9 * root - .5, "G9 cap warning not shrunk"


@pytest.mark.parametrize("root", [16, 32])
@pytest.mark.parametrize("status", ["unstaged", "point", "range", "unknown", "overcap"])
def test_plaque_and_badges_coexist_in_existing_art_rectangle(live_browser, mountain_row, root, status):
    browser, base_url = live_browser
    row = copy.deepcopy(mountain_row)
    row.update(base_pp=9999999, base_pp_after_cap=1000000, base_pp_cap=1000000 if status == "overcap" else 99999999)
    with closing(browser.new_page(viewport={"width": 1920, "height": 1080})) as page:
        _mount(page, base_url, row)
        page.evaluate("size=>document.documentElement.style.fontSize=`${size}px`", root)
        _render_plaque_case(page, row, status)
        _assert_plaque(page, present=status in ("point", "overcap"), cap=status == "overcap")
        _assert_badges(page, MOUNTAIN)
        _assert_tooltip_hit_targets(page)
        page.locator(".slot-group[data-group-id='worker'] .slot-tile[data-actionable='1']").first.click(trial=True)


def test_empty_plot_missing_biome_and_missing_scene_still_show_badges(live_browser, mountain_row):
    browser, base_url = live_browser
    row = copy.deepcopy(mountain_row)
    row.update(workers=[], terrain=None, biome={}, worksite_type=None)
    row["capacity"].update(worker_count=0, open_slots=5)
    with closing(browser.new_page(viewport={"width": 1920, "height": 1080})) as page:
        _mount(page, base_url, row)
        _assert_placement(page, picker=False)
        assert page.locator(EDITOR_PROFILE).locator(BADGE).count() == 6
        assert page.locator(f"{EDITOR_PROFILE} [data-affinity-state='unknown']").count() == 6, "G9 no plaque/scene condition may hide unknown facts"
        page.locator(".editor-scene").evaluate("el=>el.remove()")
        assert page.locator(EDITOR_PROFILE).is_visible(), "G9 facts independent of decorative art"


@pytest.mark.parametrize("mutated", [False, True])
def test_affinity_aligns_when_worksite_button_is_absent(live_browser, mountain_row, mutated):
    browser,base_url=live_browser
    row={**mountain_row,"swap_targets":[],"worksite_completion":None}
    with closing(browser.new_page(viewport={"width":1920,"height":1080})) as page:
        _mount(page,base_url,row)
        result=page.evaluate("""async row=>{
          const {worksiteChangeButtonHtml}=await import('/static/worksite.js');
          return worksiteChangeButtonHtml(row);
        }""",row)
        assert result == "" and page.locator('.slot-editor-footer > .worksite-change-btn').count()==0, "G5 real no-button fixture exercises worksite helper"
        _assert_placement(page,picker=False)
        _assert_fit(page)
        if mutated:
            assert page.locator(EDITOR_PROFILE).evaluate("n=>{n.style.left='20px';return getComputedStyle(n).left==='20px'}"), "G6 missing-button offset mutation landed"
            with pytest.raises(AssertionError,match="G6 run stays aligned with its control"):
                _assert_fit(page)


def test_identity_and_state_geometry_are_separate(live_browser, mountain_row):
    browser, base_url = live_browser
    with closing(browser.new_page(viewport={"width": 1920, "height": 1080})) as page:
        _mount(page, base_url, {**mountain_row, "biome": MIXED})
        _open(page)
        for profile in page.locator(PRESENTED_PROFILES).all():
            editor = profile.get_attribute("data-affinity-surface") == "editor-row"
            samples = profile.locator(BADGE).evaluate_all("""els=>els.map(el=>{
              const i=el.querySelector('.splinter-icon').getBoundingClientRect(),b=el.getBoundingClientRect();
              return {icon:[i.width,i.height],bubble:[b.width,b.height],svg:el.querySelectorAll('svg').length};
            })""")
            assert len(samples) == (6 if editor else 7)
            for sample in samples:
                assert sample["icon"] == pytest.approx([20 if editor else 16] * 2, abs=.5), "G6 official silhouette retains its intrinsic ratio"
                assert sample["bubble"] == pytest.approx([30 if editor else 24] * 2, abs=.5), "G6 ring stays inside fixed bubble"
                assert sample["svg"] == 0, "G6 no state symbol overlays identity"


@pytest.mark.parametrize(("value", "expected"), [(.000001, None),
                                                    (-.000001, None),
                                                    (1.7976931348623157e308, "+1.7976931348623157e+310%")])
def test_accessible_names_preserve_exact_magnitude(live_browser, mountain_row, value, expected):
    browser, base_url = live_browser
    with closing(browser.new_page(viewport={"width": 1920, "height": 1080})) as page:
        _mount(page, base_url, {**mountain_row, "biome": {**MOUNTAIN, "red": value}})
        _open(page)
        if expected is None:
            expected = page.evaluate("value=>`${value>0?'+':'−'}${Math.abs(value*100)}%`", value)
        for profile in page.locator(PRESENTED_PROFILES).all():
            fire = profile.locator("[data-splinter='Fire']")
            assert expected in fire.get_attribute("aria-label"), "G4 exact accessible finite magnitude"
            assert fire.get_attribute("data-affinity-value") is not None
        _assert_no_visible_copy(page)


def test_overflow_binding_cleanup_on_rerender_close_and_rebind(live_browser, mountain_row):
    browser, base_url = live_browser
    with closing(browser.new_page(viewport={"width": 1920, "height": 1080})) as page:
        _mount(page, base_url, mountain_row)
        _open(page)
        page.add_style_tag(content=".candidate-worker-affinity {max-inline-size:8.5rem !important}")
        page.wait_for_function("document.querySelector('.candidate-worker-affinity .terrain-affinity-viewport').hasAttribute('tabindex')")
        page.evaluate("window.__r117OldViewport=document.querySelector('.candidate-worker-affinity .terrain-affinity-viewport')")
        page.locator("[data-picker-action='sort'][data-sort='name']").click()
        page.wait_for_function("window.__r117OldViewport!==document.querySelector('.candidate-worker-affinity .terrain-affinity-viewport')")
        page.wait_for_function("window.__r117OldViewport._terrainAffinityCleanup===undefined")
        page.evaluate("window.__r117OldViewport=document.querySelector('.candidate-worker-affinity .terrain-affinity-viewport')")
        page.locator(".picker-close").click()
        page.wait_for_function("window.__r117OldViewport._terrainAffinityCleanup===undefined")
        _open(page)
        page.wait_for_function("document.querySelector('.candidate-worker-affinity .terrain-affinity-viewport').hasAttribute('tabindex')")
        result = page.evaluate("""async()=>{
          const {bindTerrainAffinityOverflow}=await import('/static/terrainAffinity.js');
          const host=document.querySelector('.candidate-worker-affinity'),viewport=host.querySelector('.terrain-affinity-viewport');
          bindTerrainAffinityOverflow(host);const cleanup=bindTerrainAffinityOverflow(host);cleanup();
          viewport.scrollLeft=0;const event=new KeyboardEvent('keydown',{key:'End',bubbles:true,cancelable:true});viewport.dispatchEvent(event);
          return {prevented:event.defaultPrevented,scroll:viewport.scrollLeft,cleared:viewport._terrainAffinityCleanup===undefined};
        }""")
        assert result == {"prevented": False, "scroll": 0, "cleared": True}, "G7 cleanup removes old navigation handlers"


RENDER_MUTATIONS = [
    ("stale_plot_profile", "const el=document.querySelector('.candidate-worker-affinity [data-splinter=Life]');el.dataset.affinityState='unchanged';el.setAttribute('aria-label','Life, Mountain terrain modifier, zero percent, no change');return el.dataset.affinityState==='unchanged';", "badges", "G4 known zero differs from unavailable"),
    ("candidate_as_plot_source", "const el=document.querySelector('.candidate-worker-affinity [data-splinter=Fire]');el.dataset.affinityState='penalised';return el.dataset.affinityState==='penalised';", "badges", "G4 known zero differs from unavailable"),
    ("wide_tracks", "const el=document.querySelector('.inline-picker');el.style.minInlineSize='3000px';return el.getBoundingClientRect().width>=3000;", "fit", "G6 (no page overflow|local overflow cannot widen picker)"),
    ("wrap_bubbles", "const el=document.querySelector('[data-terrain-affinity]');el.style.minInlineSize='3.5rem';el.style.inlineSize='3.5rem';el.style.flexWrap='wrap';return getComputedStyle(el).flexWrap==='wrap';", "fit", "G6 no badge wrapping"),
    ("hide_responsive_worker", "const el=document.querySelector('.candidate-worker-affinity');el.style.display='none';return getComputedStyle(el).display==='none';", "visibility", "G6 breakpoint never hides Worker facts"),
    ("low_contrast_unknown", "const el=document.querySelector('[data-affinity-state=unknown]');el.style.color=getComputedStyle(el).backgroundColor;return getComputedStyle(el).color===getComputedStyle(el).backgroundColor;", "contrast", "G9 ring ink contrast at least 4.5"),
    ("candidate_row_color_leak", "const el=document.querySelector('.candidate-row');el.style.color='#123456';return getComputedStyle(el).color==='rgb(18, 52, 86)';", "sign_scope", "G9 sign color confined to candidate figure"),
    ("candidate_zero_lost", "const el=document.querySelectorAll('.candidate-terrain > strong')[2];el.textContent='—';return el.textContent==='—';", "candidate_values", "G8 genuine candidate zero preserved"),
    ("unknown_hidden", "const el=document.querySelector('.editor-splinter-affinity [data-affinity-state=unknown]');el.style.display='none';return getComputedStyle(el).display==='none';", "badges", "G4 badges stay visible"),
    ("unknown_dimmed", "const el=document.querySelector('[data-affinity-state=unknown]');el.style.opacity='.4';return getComputedStyle(el).opacity==='0.4';", "badges", "G4 unavailable visibly opaque"),
    ("zero_unknown", "const el=document.querySelector('[data-splinter=Dragon]');el.dataset.affinityState='unknown';return el.dataset.affinityState==='unknown';", "badges", "G4 known zero differs from unavailable"),
    ("swap_bonus_default_order", "const group=document.querySelector('[data-terrain-affinity]');group.prepend(group.querySelector('[data-splinter=Death]'));return group.firstElementChild.dataset.splinter==='Death';", "badges", "G4 meaning first and default splinter order within state"),
    ("penalty_before_bonus", "const group=document.querySelector('[data-terrain-affinity]');group.prepend(group.querySelector('[data-affinity-state=penalised]'));return group.firstElementChild.dataset.affinityState==='penalised';", "badges", "G4 meaning first and default splinter order within state"),
    ("restore_neutral_bubble", "const group=document.querySelector('[data-terrain-affinity]'),el=group.firstElementChild.cloneNode(true);el.dataset.splinter='Neutral';group.append(el);return group.children.length===7;", "badges", "G4 only the picker includes the Neutral filter"),
    ("unknown_zero_name", "const el=document.querySelector('[data-affinity-state=unknown]');el.setAttribute('aria-label','Life, Mountain terrain modifier, zero percent');return el.getAttribute('aria-label').endsWith('zero percent');", "badges", "G4 factual state name"),
    ("missing_name", "const el=document.querySelector('[data-splinter=Fire]');el.removeAttribute('aria-label');return !el.hasAttribute('aria-label');", "badges", "G4 factual identity name"),
    ("remove_tooltip_tabstop", "const el=document.querySelector('.candidate-worker-affinity [data-affinity-state=favoured]');el.tabIndex=-1;return el.tabIndex===-1;", "badges", "G7 picker filters remain keyboard accessible"),
    ("hidden_header", "const el=document.querySelector('.candidate-worker-affinity');el.setAttribute('aria-hidden','true');return el.getAttribute('aria-hidden')==='true';", "accessible", "G4 named group in accessibility tree"),
    ("visible_percent", "const el=document.querySelector('[data-terrain-affinity]');el.append('Fire +10%');return el.textContent.includes('Fire +10%');", "copy", "G4 no visible affinity prose"),
    ("missing_tooltip", "const el=document.querySelector('[data-affinity-state=favoured]');el.removeAttribute('data-tip');return !el.hasAttribute('data-tip');", "badges", "G4 tooltip names splinter"),
    ("unknown_tooltip_zero", "const el=document.querySelector('[data-affinity-state=unknown]');el.setAttribute('data-tip-key','0%');return el.dataset.tipKey==='0%';", "badges", "G4 unavailable tooltip never fabricates zero"),
    ("bonus_tooltip_zero", "const el=document.querySelector('.editor-splinter-affinity [data-affinity-state=favoured]');el.setAttribute('data-tip-body','Mountain terrain bonus 0%');return el.dataset.tipBody.endsWith('0%');", "badges", "G4 tooltip carries signed modifier"),
    ("native_tooltip", "const el=document.querySelector('[data-affinity-state=favoured]');el.setAttribute('title','Fire');return el.title==='Fire';", "copy", "G4 no surface text/bar/native tooltip"),
    ("generated_symbol", "const s=document.createElement('style');s.textContent='.terrain-affinity-badge::after{content:\"?\"}';document.head.append(s);return getComputedStyle(document.querySelector('[data-splinter=Fire]'),'::after').content==='\"?\"';", "copy", "G4 no generated symbol content"),
    ("edge_symbol", "const s=document.createElement('style');s.textContent='.terrain-affinity-edge::after{content:\"→\"}';document.head.append(s);return getComputedStyle(document.querySelector('.terrain-affinity-edge'),'::after').content==='\"→\"';", "copy", "G4 no generated symbol content"),
    ("candidate_profile", "const el=document.querySelector('[data-terrain-affinity]').cloneNode(true);document.querySelector('.candidate-row').append(el);return !!el.closest('.candidate-row');", "placement", "G5 no repeated/decorative run"),
    ("collapsed_profile", "const el=document.querySelector('[data-terrain-affinity]').cloneNode(true);document.querySelector('tr.plot-row td').append(el);return !!el.closest('tr.plot-row');", "placement", "G5 no repeated/decorative run"),
    ("outside_worker_filters", "const el=document.querySelector('.candidate-worker-affinity [data-terrain-affinity]');document.querySelector('.picker-bar-title').append(el);return !!el.closest('.picker-bar-title');", "placement", "G5 worker filter bar owns run"),
    ("conditional_footer", "const el=document.querySelector('.editor-splinter-affinity [data-terrain-affinity]');el.remove();return !document.querySelector('.editor-splinter-affinity [data-terrain-affinity]');", "placement", "G5 one terrain profile in the plot controls"),
    ("shift_center", "const el=document.querySelector('.editor-splinter-affinity [data-terrain-affinity]');el.style.transform='translateX(20px)';return getComputedStyle(el).transform==='matrix(1, 0, 0, 1, 20, 0)';", "fit", "G6 run stays aligned with its control"),
    ("lock_under_run", "const el=document.querySelector('.editor-plot-lock'),run=document.querySelector('.editor-splinter-affinity [data-terrain-affinity]').getBoundingClientRect();const box=el.getBoundingClientRect();el.style.transform=`translateX(${run.left-box.left}px)`;return Math.abs(el.getBoundingClientRect().left-run.left)<.5;", "fit", "G6 bubbles leave other plot controls unobstructed"),
    ("tile_under_run", "const el=document.querySelector('.editor-band .slot-tile'),run=document.querySelector('.editor-splinter-affinity [data-terrain-affinity]').getBoundingClientRect();const box=el.getBoundingClientRect();el.style.transform=`translate(${run.left-box.left}px,${run.top-box.top}px)`;return Math.abs(el.getBoundingClientRect().left-run.left)<.5;", "fit", "G6 bubbles leave other plot controls unobstructed"),
    ("inherited_controls_gate", "const controls=document.querySelector('.editor-splinter-affinity').closest('.slot-group-controls');controls.inert=true;return controls.inert;", "fit", "G19 affinity remains available in the plot controls"),
    ("extra_band_height", "const el=document.querySelector('.editor-band'),h=el.getBoundingClientRect().height;el.style.minHeight=`${h+68}px`;return el.getBoundingClientRect().height>=h+67;", "geometry", "G6 zero added"),
    ("wide_badge", "const el=document.querySelector('[data-splinter=Fire]');el.style.minWidth='600px';return el.getBoundingClientRect().width>=600;", "fit", "G6 bubble width"),
    ("transparent_backing", "const el=document.querySelector('[data-splinter=Fire]');el.style.background='transparent';return getComputedStyle(el).backgroundColor==='rgba(0, 0, 0, 0)';", "contrast", "G9 opaque backing and state"),
    ("missing_identity", "const el=document.querySelector('[data-splinter=Fire] .splinter-icon');el.removeAttribute('src');return !el.hasAttribute('src');", "contrast", "G9 original official image remains visible"),
    ("same_ink", "const el=document.querySelector('[data-splinter=Fire]');el.style.color=getComputedStyle(el).backgroundColor;return getComputedStyle(el).color===getComputedStyle(el).backgroundColor;", "contrast", "G9 ring ink contrast at least 4.5"),
    ("overlay_intercepts", "const group=document.querySelector('.editor-splinter-affinity [data-terrain-affinity]');const block=document.createElement('span');block.style.cssText='position:absolute;inset:0;z-index:20;pointer-events:auto';group.append(block);return block.isConnected;", "hit", "G4 each editor tooltip has a real badge hit target"),
]


@pytest.mark.parametrize(("mutation", "script", "guard", "message"), RENDER_MUTATIONS, ids=[m[0] for m in RENDER_MUTATIONS])
def test_inline_guard_rejects_landed_render_mutation(live_browser, mountain_row, mutation, script, guard, message):
    browser, base_url = live_browser
    with closing(browser.new_page(viewport={"width": 1920, "height": 1080})) as page:
        _mount(page, base_url, {**mountain_row, "biome": MIXED})
        _open(page)
        before = _geometry(page)
        before_signs = _sign_style_snapshot(page)
        guards = {"badges": lambda: _assert_badges(page, MIXED), "accessible": lambda: _assert_accessible(page),
                  "copy": lambda: _assert_no_visible_copy(page), "placement": lambda: _assert_placement(page),
                  "geometry": lambda: _assert_geometry(_geometry(page), before), "fit": lambda: _assert_fit(page),
                  "contrast": lambda: _assert_contrast(page),
                  "visibility": lambda: _assert_worker_visible(page),
                  "hit": lambda: _assert_tooltip_hit_targets(page),
                  "sign_scope": lambda: _assert_sign_scope(page, before_signs),
                  "candidate_values": lambda: _assert_candidate_values(page)}
        guards[guard]()
        assert page.evaluate(f"() => {{{script}}}") is True, f"{mutation}: fault must actually land"
        with pytest.raises(AssertionError, match=message):
            guards[guard]()


@pytest.mark.parametrize(("mutation", "script", "message"), [
    ("clip", "el.style.overflowX='hidden';return getComputedStyle(el).overflowX==='hidden';", "G7 overflow scrolls rather than clips"),
    ("remove_focus", "el.removeAttribute('tabindex');return !el.hasAttribute('tabindex');", "G7 one overflow-only focus target"),
    ("disable_keys", "el.addEventListener('keydown',event=>{if(event.key==='ArrowRight'){event.preventDefault();event.stopImmediatePropagation()}},true);el.dataset.r117Fault='keys';return el.dataset.r117Fault==='keys';", "G7 every badge reachable with Right"),
    ("grow_scrollbar", "el.style.setProperty('block-size','40px','important');return el.getBoundingClientRect().height>=39.5;", "G7 scrollbar consumes no row height"),
    ("cover_endpoint", "const edge=el.parentElement.querySelector('.terrain-affinity-edge.is-end'),first=el.querySelector('[data-splinter=Fire]'); const left=first.getBoundingClientRect().left-el.parentElement.getBoundingClientRect().left+el.scrollLeft; const style=document.createElement('style');style.textContent=`.candidate-worker-affinity .terrain-affinity-edge.is-end{left:${left}px!important;width:${first.offsetWidth}px!important}`;document.head.append(style);return Math.abs(parseFloat(getComputedStyle(edge).left)-left)<.5;", "G7 indicator must not cover settled Fire"),
    ("focus_over_ring", "el.style.outline='2px solid white';el.style.outlineOffset='-2px';return getComputedStyle(el).outlineOffset==='-2px';", "G7 focus paint must not obscure settled Fire"),
    ("focus_inset_shadow", "el.style.boxShadow='inset 0 0 0 2px white';return getComputedStyle(el).boxShadow!=='none';", "G7 focus paint must not obscure settled Fire"),
    ("shade_shadow", "const edge=el.parentElement.querySelector('.terrain-affinity-edge.is-end');edge.style.boxShadow='0 0 0 8px white';return getComputedStyle(edge).boxShadow!=='none';", "G7 shade paint stays inside measured gap beside Fire"),
])
def test_scroll_guard_rejects_landed_mutation(live_browser, mountain_row, mutation, script, message):
    browser, base_url = live_browser
    with closing(browser.new_page(viewport={"width": 1920, "height": 1080})) as page:
        _mount(page, base_url, {**mountain_row, "biome": MIXED})
        _open(page)
        page.add_style_tag(content=".candidate-worker-affinity {max-inline-size:8.5rem !important}")
        page.wait_for_function("document.querySelector('.candidate-worker-affinity .terrain-affinity-viewport').getAttribute('tabindex')==='0'")
        _assert_scroll_contract(page)
        assert page.locator(VIEWPORT).evaluate(f"el=>{{{script}}}") is True, f"{mutation}: fault must actually land"
        with pytest.raises(AssertionError, match=message):
            _assert_scroll_contract(page)


@pytest.mark.parametrize(("mutation", "script", "message"), [
    ("move_plaque_over_run", "const run=document.querySelector('.editor-splinter-affinity [data-terrain-affinity]').getBoundingClientRect();const box=el.getBoundingClientRect();el.style.transform=`translate(${run.left-box.left}px,${run.top-box.top}px)`;return Math.abs(el.getBoundingClientRect().left-run.left)<.5;", "G9 Total Base badge does not cover terrain affinity"),
    ("clip_cap", "const cap=el.querySelector('.change-badge-cap');cap.style.cssText='display:inline-block;height:1px;overflow:hidden';return cap.clientHeight===1&&cap.scrollHeight>cap.clientHeight;", "G9 complete Total Base badge text fits height"),
    ("hide_cap", "const cap=el.querySelector('.change-badge-cap');cap.style.display='none';return getComputedStyle(cap).display==='none';", "G9 meaningful Total Base badge content visible"),
])
def test_plaque_guard_rejects_landed_mutation(live_browser, mountain_row, mutation, script, message):
    browser, base_url = live_browser
    row = {**mountain_row, "base_pp": 9999999, "base_pp_after_cap": 1000000, "base_pp_cap": 1000000}
    with closing(browser.new_page(viewport={"width": 1920, "height": 1080})) as page:
        _mount(page, base_url, row)
        _render_plaque_case(page, row, "overcap")
        _assert_plaque(page, present=True, cap=True)
        assert page.locator('.editor-change-badges .editor-change-badge').filter(has_text="Total Base").evaluate(f"el=>{{{script}}}") is True, f"{mutation}: fault must actually land"
        with pytest.raises(AssertionError, match=message):
            _assert_plaque(page, present=True, cap=True)


def _assert_candidate_figure_contrast(page):
    samples = page.locator(".candidate-terrain > strong").evaluate_all("""els=>{
      const canvas=document.createElement('canvas');canvas.width=canvas.height=1;const ctx=canvas.getContext('2d',{willReadFrequently:true});
      const lum=color=>{ctx.clearRect(0,0,1,1);ctx.fillStyle=color;ctx.fillRect(0,0,1,1);return [...ctx.getImageData(0,0,1,1).data].slice(0,3).map(v=>v/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4).reduce((sum,v,i)=>sum+v*[.2126,.7152,.0722][i],0);};
      const ratio=(a,b)=>{const x=lum(a),y=lum(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05);};
      return els.filter(el=>el.className.includes('is-r117-')).map(el=>{
        const row=el.closest('.candidate-row'),s=getComputedStyle(row),color=getComputedStyle(el).color;
        const probe=document.createElement('span');row.append(probe);probe.style.color='var(--bg3)';const bg3=getComputedStyle(probe).color;probe.style.color='var(--bg)';const bg=getComputedStyle(probe).color;probe.remove();
        return {color,ratios:[s.backgroundColor,bg,bg3].map(back=>ratio(color,back))};
      });
    }""")
    assert len(samples) == 2 and samples[0]["color"] != samples[1]["color"], "G9 two scoped signed figure samples"
    assert all(ratio >= 4.5 for sample in samples for ratio in sample["ratios"]), "G9 signed figures meet 4.5 against normal/top/hover backing"


def _assert_worker_visible(page):
    assert page.locator(PICKER_PROFILE).is_visible(), "G6 breakpoint never hides Worker facts"


def _assert_sign_scope(page, expected):
    assert _sign_style_snapshot(page) == expected, "G9 sign color confined to candidate figure"


def _assert_candidate_values(page):
    assert page.locator('.candidate-terrain > strong').all_text_contents() == ['+10%', '−50%', '0%', '—'], "G8 genuine candidate zero preserved"
