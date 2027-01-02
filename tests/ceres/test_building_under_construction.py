"""A building being built: the game's own progress reaches the board, and the signed order leaves Changes."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from .vm_context import run_in_module_context

STATIC = Path(__file__).parents[2] / "ceres" / "static"
PROJECT = "building_tower_construction_3"
# The game's answer for a Runology Tower going from level 2 to 3 with 43,750 construction PP per hour.
RECORD = {"building_type": "tower", "project_type": PROJECT, "pp_required": 8000000, "pp_spent": 0, "pp_staked": 43750,
          "projected_end": "2027-01-09T22:52:43.200Z", "last_updated_date": "2027-01-02T08:01:18.000Z", "specialization": None}


@pytest.fixture
def tower(monkeypatch, report):
    monkeypatch.setenv("CERES_LAND199", "1")
    report = copy.deepcopy(report)
    plot = report["plots"][0]
    plot["facts"].update(building_type="tower", structure_type="Construction", project_type=PROJECT, building_level=2, worksite_type=None,
                         terrain="Canyon", status="natural", is_construction=True, building_construction=dict(RECORD))
    plot["worksite_facts"] = None
    plot["diagnostics"] = [{"type": "construction_incomplete"}, {"type": "no_worksite"}]
    return report, plot


def rows(report, uid):
    from ceres.board import project_board, project_single_plot
    return next(row for row in project_board(report, lean=True)["plots"] if row["deed_uid"] == uid), project_single_plot(report, uid)


def test_board_shows_what_is_built_and_when_it_is_ready(tower):
    report, plot = tower
    for row in rows(report, plot["deed_uid"]):
        change = row["pending_change"]
        assert (change["kind"], change["to"], change["to_label"]) == ("building_construction", "tower", "Runology Tower III")
        assert (change["building"]["name"], change["building"]["level"]) == ("Runology Tower", 3)
        assert change["ready_at"] == RECORD["projected_end"] and change["started_at"].startswith("2027-01-02T08:01:17")
        assert change["pp_required"] == 8_000_000 and change["stalled"] is False
        assert row["building"] == change["building"] and row["is_construction"] is True  # never "no building"
        assert row["work_per_hour"] is None and row["grain_cost_per_hour"] is None and not row.get("swap_targets")
        assert row["dec"]["source"] == "building_plot_stake"
        assert not {"no_worksite", "worksite_incomplete"} & set(row["badges"])


@pytest.mark.parametrize("name", ["mill", "sawmill", "foundry", "furnace", "tower", "aura", "assembly", "dispensary"])
@pytest.mark.parametrize("state", ["finished", "first build", "upgrade", "unreadable progress", "unnamed project"])
def test_a_building_is_a_building_in_every_state(tower, name, state):
    """Owner, 2027-01-02: Ceres never treats a building as anything else, under any circumstances."""
    from ceres.land199_buildings import BUILDING_SHORTHANDS
    report, plot = tower
    assert name in BUILDING_SHORTHANDS
    finished, level = state == "finished", 1 if state == "first build" else 3
    project = {"finished": f"building_{name}_3", "unnamed project": None}.get(state, f"building_{name}_construction_{level}")
    plot["facts"].update(building_type=name, is_construction=not finished, project_type=project,
                         building_level={"first build": None, "finished": 3, "unnamed project": 3}.get(state, 2),
                         building_construction={**RECORD, "building_type": name, "project_type": project}
                         if state in ("first build", "upgrade") else None)
    for row in rows(report, plot["deed_uid"]):
        assert (row["building"]["name"], row["building"]["level"]) == (BUILDING_SHORTHANDS[name], level)
        assert row["work_per_hour"] is None and not {"no_worksite", "worksite_incomplete"} & set(row["badges"])


@pytest.mark.parametrize("building", [True, False])
def test_a_building_without_a_known_level_is_still_a_building(tower, building):
    report, plot = tower
    plot["facts"].update(project_type=None, building_level=None, is_construction=building, building_construction=None)
    for row in rows(report, plot["deed_uid"]):
        assert (row["building"]["name"], row["building"]["shorthand"], row["building"]["level"]) == ("Runology Tower", "tower", "?")
        assert row["work_per_hour"] is None and not {"no_worksite", "worksite_incomplete"} & set(row["badges"])
        assert not (building and row.get("swap_targets"))


@pytest.mark.parametrize("where", ["facts", "worksite_facts"])
def test_a_building_that_becomes_a_worksite_is_no_building(tower, where):
    report, plot = tower
    plot["facts"].update(project_type="building_tower_2", building_construction=None)
    plot["worksite_facts"] = {}
    plot[where]["project_type"] = "worksite_grain_construction"
    for row in rows(report, plot["deed_uid"]):
        assert row["building"] is None


def test_no_page_decides_for_itself_whether_a_plot_has_a_building():
    """The row's `building` is the only answer. A page that looks for one in the construction record hides a server fault."""
    import re
    own = [f"{path.name}: {line.strip()[:120]}" for path in STATIC.glob("*.js") for line in path.read_text().splitlines()
           if re.search(r"\.building\b[^;]{0,60}\|\|[^;]{0,80}pending_change\??\.building", line)]
    assert own == []


def test_finished_building_is_not_called_uncleared(tower):
    report, plot = tower
    plot["facts"].update(is_construction=False, project_type="building_tower_2", building_construction=None)
    for row in rows(report, plot["deed_uid"]):
        assert row["building"]["level"] == 2
        assert "no_worksite" not in row["badges"]


@pytest.mark.parametrize("record,stalled", [(None, False), ({**RECORD, "pp_staked": 0}, True),
                                            ({**RECORD, "project_type": "building_mill_construction_1"}, False)])
def test_unknown_or_stalled_progress_never_invents_a_time(tower, record, stalled):
    report, plot = tower
    plot["facts"]["building_construction"] = record
    change = rows(report, plot["deed_uid"])[1]["pending_change"]
    assert change["ready_at"] is None and change["started_at"] is None and change["stalled"] is stalled


def test_an_uncleared_plot_is_not_a_building(tower):
    from ceres.land199_buildings import building_construction
    for project in (None, "", "building_tower_2", "worksite_grain_construction", "building_unknown_construction_2", "building_tower_construction_6"):
        assert building_construction({"is_construction": True, "project_type": project}) is None
    assert building_construction({"is_construction": False, "project_type": PROJECT}) is None


def test_harvest_and_staged_checks_know_the_construction(tower):
    from ceres.harvest import project_harvest_plot
    from ceres.land199_buildings import project_staged_building
    report, plot = tower
    projection = project_harvest_plot(plot)
    assert projection["state"] == "construction" and projection["construction"]["to_label"] == "Runology Tower III"
    staged = project_staged_building(report, plot["deed_uid"], "tower:3")  # refused when the level was lost
    assert staged["plots"][0]["facts"]["building_level"] == 3


def test_nothing_else_can_be_built_meanwhile(tower):
    from ceres.building_broadcast import build_building_preview
    from ceres.worksite_broadcast import build_worksite_preview
    from fides_land.ops import LandOpError
    report, plot = tower
    with pytest.raises(LandOpError, match="already under construction"):
        build_building_preview(report, plot["deed_uid"], account="player0007", bldg_type="tower", target_level=3)
    with pytest.raises(LandOpError, match="already under construction"):
        build_worksite_preview(report, plot["deed_uid"], "stone", account="player0007")


class Transport:
    """Answers like the game; `down` makes every read fail, `hang` makes it wait."""

    def __init__(self, down=False, hang=None):
        self.urls, self.down, self.hang = [], down, hang

    def get_json(self, url, *_, **__):
        from praetoria.transport import ResponseData, TransportError
        self.urls.append(url)
        if self.hang:
            self.hang.wait(5)
        if self.down:
            raise TransportError("down")
        return ResponseData({"status": "success", "data": {"construction": dict(RECORD), "current_building": {"building_level": 2}}},
                            "2027-01-02T08:10:00Z", 1)


def capture_with(transport, tmp_path):
    from praetoria.cache import JsonCache
    from praetoria.land_analysis import LandCapture, LandClient
    return LandCapture(LandClient(transport=transport), JsonCache(tmp_path), min_delay=0)


def deed(uid, plot_id, **kw):
    return {"deed_uid": uid, "plot_id": plot_id, "is_construction": True, "project_type": PROJECT, **kw}


def test_only_plots_with_a_building_project_are_read(tmp_path):
    deeds = [deed("a", 1), deed("b", 2, project_type=None), deed("c", 3, project_type="worksite_grain_construction"),
             deed("d", 4, is_construction=False, project_type="building_tower_3")]
    bundle = {"status": "success", "data": {"deeds": deeds}}
    transport = Transport()
    capture = capture_with(transport, tmp_path)
    out = capture._with_building_construction(bundle)["data"]["deeds"]
    assert [url.split("splinterlands.com")[1] for url in transport.urls] == ["/land/buildings/plot/1?construction=1"]
    assert out[1:] == deeds[1:] and "building_construction" not in deeds[0]
    assert out[0] == {**deeds[0], "building_construction": RECORD, "building_level": 2}
    assert capture._with_building_construction(bundle, offline=True) is bundle and len(transport.urls) == 1


def test_a_failing_read_neither_changes_nor_slows_the_board(tmp_path):
    bundle = {"status": "success", "data": {"deeds": [deed(str(n), n) for n in range(1, 41)]}}
    transport = Transport(down=True)
    capture = capture_with(transport, tmp_path)
    assert capture._with_building_construction(bundle) == bundle
    assert len(transport.urls) <= 4 and capture._consecutive_failures == 0 and capture._throttle_until == 0


def test_a_hanging_read_is_given_up(tmp_path, monkeypatch):
    import threading
    import time
    from praetoria import land_analysis
    monkeypatch.setattr(land_analysis, "BUILDING_READ_SECONDS", 0.2)
    release = threading.Event()
    bundle = {"status": "success", "data": {"deeds": [deed("a", 1)]}}
    started = time.monotonic()
    try:
        assert capture_with(Transport(hang=release), tmp_path)._with_building_construction(bundle) == bundle
        assert time.monotonic() - started < 2
    finally:
        release.set()


def test_signed_build_leaves_changes_once_the_game_shows_it():
    run_in_module_context(r"""
      const build = {kind: 'building', target: 'tower', level: 3, confirmed: true};
      const change = {kind: 'building_construction', to: 'tower', building: {level: 3}};
      if (!buildingUnderConstruction({is_construction: true, building: null, pending_change: change}, build)) throw Error('The game shows it');
      for (const row of [null, {building: null}, {pending_change: {...change, to: 'mill'}}, {pending_change: {...change, building: {level: 2}}},
        {pending_change: {kind: 'worksite_change', to: 'tower'}}]) if (buildingUnderConstruction(row, build)) throw Error('Not this build');
      const live = {is_construction: true, building: null, pending_change: change, workers: []};
      if (stagedBuildingPhase(live, build, []).reason !== 'Construction signed.') throw Error('No workers staged, none mentioned');
      if (!stagedBuildingPhase(live, build, [{group_id: 'worker', action: 'stake', asset_ref: 'x'}]).reason.includes('staged workers wait')) throw Error('Staged workers wait');
      const other = {pending_change: {...change, to: 'mill'}, is_construction: true, workers: []};
      if (stagedBuildingPhase(other, {...build, confirmed: false}, []).phase !== 'wait') throw Error('One project at a time');
    """, entry=STATIC / "building-stage.js")


def test_harvest_box_counts_the_work_done():
    run_in_module_context(r"""
      const change = {kind: 'building_construction', to_label: 'Runology Tower III', stalled: false, pp_required: 8000000,
        started_at: '2027-01-02T08:01:17.485Z', ready_at: '2027-01-09T22:52:43.200Z'};
      const at = Date.parse('2027-01-02T08:09:36.600Z');
      const done = buildingProgress(change.started_at, change.ready_at, change.pp_required, at);
      if (done.text !== '6,065 / 8,000,000 PP' || done.done) throw Error(done.text);
      const html = harvestBarHtml({deed_uid: 'a', pending_change: change, building: null, is_construction: true}, {cog: true});
      for (const text of ['Constructing Runology Tower III', 'data-countdown-until', '<i></i>']) if (!html.includes(text)) throw Error(text);
      for (const text of ['<button', 'Build one now', 'feed']) if (html.includes(text)) throw Error('Nothing to do: ' + text);
      if (buildingProgress(null, null, 0, at) !== null) throw Error('No invented progress');
      if (!harvestBarHtml({deed_uid: 'b', pending_change: {...change, stalled: true, ready_at: null}}).includes('Stalled')) throw Error('Stalled');
    """, entry=STATIC / "harvest-state.js")


def test_workers_keep_their_pictures_on_a_plot_with_thirty_slots():
    # Above 20 slots a plot without a finished building draws names only. That hid all 20 workers of a signed level 3 building.
    run_in_module_context(r"""
      const group = {id: 'worker', label: 'Worker', capacity: 30, slots: [], actionable: false};
      const card = {name: 'Soul Strangler', image: 'https://example.test/a.png', asset_ref: 'x', land_abilities: []};
      const draw = row => renderEditorTile({deed_uid: 'a', workers: [], badges: [], ...row}, group, 0, card);
      if (!draw({building: null, pending_change: {kind: 'building_construction', to: 'tower'}}).includes('slot-art-worker')) throw Error('Under construction');
      globalThis.ceresStagedWorksiteBuild = () => ({kind: 'building', target: 'tower', level: 3, confirmed: true, building: {name: 'Runology Tower', level: 3}});
      if (!draw({building: null}).includes('slot-art-worker')) throw Error('Signed, not yet shown by the game');
      globalThis.ceresStagedWorksiteBuild = () => null;
      if (draw({building: null}).includes('slot-art-worker')) throw Error('Large plots without a building stay names only');
    """, entry=STATIC / "editor.js")


def test_only_the_signed_build_leaves_changes():
    # An unsigned order is never removed here: the production server may still hold it for signing and would refuse, over and over.
    run_in_module_context(r"""
      const el = {classList: {remove() {}, toggle() {}, add() {}}, getAttribute: () => null, setAttribute() {}, removeAttribute() {}, querySelector: () => el, querySelectorAll: () => [], replaceChildren() {}, dataset: {}};
      document.getElementById = () => el; document.querySelector = () => el;
      const level = (shorthand, n) => ({kind: 'building_construction', to: shorthand, building: {shorthand, level: n}});
      const plot = (id, change) => ({deed_uid: id, is_construction: true, building: null, pending_change: change, workers: [], capacity: {}});
      const stage = id => CERES_STAGED_WORKSITES.set(id, {kind: 'building', confirmed: id !== 'unsigned', target: 'tower', targetLabel: 'Runology Tower III', level: 3, building: {name: 'Runology Tower', level: 3}});
      BOARD = {player: 'alice', plots: [plot('same', level('tower', 3)), plot('lower', level('tower', 2)), plot('other', level('mill', 3)), plot('moves', level('tower', 3)), plot('unsigned', level('tower', 3))]};
      ['same', 'lower', 'other', 'moves', 'unsigned'].forEach(stage);
      CERES_STAGE.push({deed_uid: 'moves', group_id: 'worker', slot_index: 21, action: 'stake', asset_ref: 'x'});
      let saved = 0; const redrawn = [];
      persistStagePlans = () => { saved += 1; }; updateMountedRow = id => redrawn.push(id);
      stagePlansReady = () => true; pendingStagePlanCount = () => 0; buildChangesModel = () => { throw Error('cleaned'); };
      try { renderCheckoutSurface(); } catch (error) { if (error.message !== 'cleaned') throw error; }
      const left = [...CERES_STAGED_WORKSITES.keys()].join();
      if (left !== 'lower,other,moves,unsigned' || saved !== 2 || redrawn.join() !== 'same') throw Error(left + ' ' + saved + ' ' + redrawn);
    """, entry=STATIC / "checkout.js")


def test_the_foreman_keeps_the_level_badge_during_an_upgrade():
    run_in_module_context(r"""
      const target = level => ({name: 'Runology Tower', level, level_cap: level * 20000});
      const building = {...target(3), shorthand: 'tower', foreman_cap: 40000, foreman_asset_ref: 'f', slots_total: 30};
      const row = {deed_uid: 'a', badges: [], workers: [], is_construction: true, building,
        building_targets: [1, 2, 3, 4, 5].map(target), pending_change: {kind: 'building_construction', to: 'tower', building}};
      const worker = {name: 'Hamford Sparkwright', image: 'https://example.test/a.png', asset_ref: 'f', level: 7, land_abilities: []};
      const group = {id: 'worker', label: 'Worker', capacity: 20, slots: [worker], actionable: false};
      const foreman = strongestBuildingForeman(row, group.slots);
      const html = renderEditorTile(row, group, 0, worker, {foremanFit: foremanFit(row.building, foreman, {levels: row.building_targets})});
      for (const text of ['building-foreman-badge', 'L2', 'Building level 3 supports 60,000 Base PP']) if (!html.includes(text)) throw Error(text);
    """, entry=STATIC / "editor.js")


def test_an_unfinished_building_can_be_viewed_but_not_upgraded():
    run_in_module_context(r"""
      const building = {name: 'Runology Tower', shorthand: 'tower', level: 3, orders: []};
      const next = {...building, level: 4};
      const row = {deed_uid: 'a', building, is_construction: true, workers: [], building_targets: [building, next]};
      if (availableBuildingTargets(row).length || selectedBuilding(row) || buildingActionsHtml(row)) throw Error('No next level yet');
      if (manageBuildingHtml({...row, building: {...building, level: 5}}).includes('next upgrade is')) throw Error('Level 5 is the last');
      const html = manageBuildingHtml(row);
      for (const text of ['Level 3 · under construction', 'once construction is finished']) if (!html.includes(text)) throw Error(text);
      if (availableBuildingTargets({...row, is_construction: false})[0].level !== 4) throw Error('Finished: the next level is offered');
      if (!availableBuildingTargets({...row, building: null, building_targets: [{name: 'Mill', level: 1}]}).length) throw Error('An uncleared plot can still be built on');
    """, entry=STATIC / "worksite.js")


def test_an_unfinished_building_eats_nothing_and_an_unknown_level_is_drawn():
    run_in_module_context(r"""
      const building = {name: 'Mill', level: 2, food_per_hour: 120, food_symbol: 'GRAIN', food_label: 'Grain', food_per_pp: 1, pp_per_hour: 5, discount: 0};
      if (foodPerHourCell({building, is_construction: true}).html !== '—') throw Error('No order runs yet');
      if (!foodPerHourCell({building, is_construction: false}).html.startsWith('120')) throw Error('Finished');
    """, entry=STATIC / "badges.js")
    run_in_module_context(r"""
      const building = {name: 'Runology Tower', shorthand: 'tower', level: '?'};
      for (const is_construction of [true, false]) {
        const row = {deed_uid: 'a', building, is_construction, workers: [], building_targets: [1, 2, 3].map(level => ({name: 'Runology Tower', level}))};
        const html = manageBuildingHtml(row);
        if (!html.includes('Level ?') || /undefined|NaN|null/.test(html)) throw Error(html);
        if (availableBuildingTargets(row).length || buildingActionsHtml(row)) throw Error('Nothing is offered without a level');
        if (buildingFactsHtml(building)) throw Error('No invented figures');
      }
    """, entry=STATIC / "worksite.js")
    run_in_module_context(r"""
      const html = worksiteCellHtml({deed_uid: 'a', building: {name: 'Mill', shorthand: 'mill', level: '?'}, badges: []});
      if (!html.includes('Mill · level ?') || /undefined|NaN/.test(html)) throw Error(html);
    """, entry=STATIC / "ws-build.js")
