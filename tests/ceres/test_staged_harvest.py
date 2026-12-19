"""Unsigned worksite forecasts follow the final worker roster and never become accrual."""

import json
from pathlib import Path

import pytest

from ceres.candidates import stage_impact
from ceres.worksite_swap import projected_rate
from tests.ceres.test_in0267_board_plan_eval import DETAILS, PLOT_A, _report
from tests.ceres.vm_context import run_in_module_context


STATIC = Path(__file__).parents[2] / "ceres/static"
MOVE = {"deed_uid": PLOT_A, "group_id": "worker", "action": "stake", "asset_ref": "idle", "slot_index": 1}


def test_staged_roster_changes_target_rate_and_zero_is_honest():
    report = _report()
    live = projected_rate("stone", total_construction_pp=1000, total_boost=0,
                          deed_status_token_boost=0, status="occupied")
    staged = stage_impact(report, PLOT_A, [MOVE], details_by_id=DETAILS, staged_worksite_type="stone")
    assert staged["staged_worksite"] == "stone"
    assert staged["staged_worksite_rate"]["value"] > live["value"]
    assert staged["staged_worksite_rate"]["projected_harvest_pp"] == pytest.approx(staged["resulting_harvest"])
    assert stage_impact(report, PLOT_A, [MOVE], details_by_id=DETAILS)["staged_worksite_rate"] is None
    report["plots"][0]["staking_facts"]["is_power_core_staked"] = False
    unpowered = stage_impact(report, PLOT_A, [MOVE], details_by_id=DETAILS, staged_worksite_type="stone")
    assert unpowered["staged_worksite_rate"]["value"] == 0


def test_target_specific_ability_and_sps_unknown():
    report = _report()
    report["cards"][0]["facts"]["card_detail_id"] = 40002
    report["cards"][0]["facts"]["land_base_pp"] = 1500
    details = dict(DETAILS)
    details[40002] = {"id": 40002, "name": "Stone worker", "color": "Red",
                      "stats": {"land_abilities": [[["STONE", 0.2]]]}}
    target = stage_impact(report, PLOT_A, [MOVE], details_by_id=details, staged_worksite_type="stone")
    no_ability = stage_impact(report, PLOT_A, [MOVE], details_by_id={**details, 40002: DETAILS[40001]}, staged_worksite_type="stone")
    assert target["staged_worksite_rate"]["value"] > no_ability["staged_worksite_rate"]["value"]
    pool = stage_impact(report, PLOT_A, [MOVE], details_by_id=DETAILS, staged_worksite_type="sps")
    assert pool["staged_worksite_rate"]["value"] is None


def test_client_stage_target_ore_and_undo():
    body = r'''
      const row = {deed_uid:'d', resource:'WOOD', construction_pp:100, boost:0, swap_targets:[
        {target:'stone',rate:{value:12}}, {target:'iron',rate:{value:5}}]};
      globalThis.ceresStagedWorksiteBuild = () => ({target:'STONE'});
      globalThis.ceresStagedEntriesForRow = () => [];
      let f = stagedWorksiteForecast(row);
      if (f.resource !== 'stone' || f.value !== 12) throw Error(JSON.stringify(f));
      globalThis.ceresStagedWorksiteBuild = () => ({target:'IRON',blockedReason:'wait'});
      f = stagedWorksiteForecast(row);
      if (f.resource !== 'iron' || f.value !== 5 || !f.blocked) throw Error(JSON.stringify(f));
      globalThis.ceresStagedEntriesForRow = () => [{group_id:'worker'}];
      globalThis.ceresStageImpactForRow = () => ({status:'point',staged_worksite:'iron',staged_worksite_rate:{value:9}});
      if (stagedWorksiteForecast(row).value !== 9) throw Error('staged roster ignored');
      globalThis.ceresStageImpactForRow = () => null;
      if (stagedWorksiteForecast(row).value !== null) throw Error('unknown became zero');
      globalThis.ceresStagedEntriesForRow = () => [];
      if (stagedWorksiteForecast({...row,construction_pp:null}).value !== null) throw Error('missing PP became a number');
      globalThis.ceresStagedWorksiteBuild = () => null;
      if (stagedWorksiteForecast(row) !== null) throw Error('undo did not restore live');
      globalThis.ceresStagedWorksiteBuild = () => ({target:'IRON'});
      if (stagedWorksiteForecast({...row,planning_view:true}) !== null) throw Error('planning read stage');
    '''
    run_in_module_context(body, entry=STATIC / "staged-worksite-view.js")


def test_shared_formatter_prefers_unsigned_stage_over_signed_forecast():
    row = {"resource": "WOOD", "work_per_hour": 4,
           "future_work_per_hour": {"resource": "research", "value": 6},
           "staged_work_per_hour": {"resource": "iron", "value": 0}}
    result = run_in_module_context(
        'console.log("RESULT=" + fmtWorkPerHour(' + json.dumps(row) + '));',
        entry=STATIC / "format.js",
    ).stdout
    assert "Expected " in result and ">0.00</span>" in result and "iron" in result.lower()
    assert "Future " not in result
    row["staged_work_per_hour"]["value"] = 12.5
    decimal = run_in_module_context(
        'console.log("RESULT=" + fmtWorkPerHour(' + json.dumps(row) + '));',
        entry=STATIC / "format.js",
    ).stdout
    assert ">12.50</span>" in decimal
    row["staged_work_per_hour"]["value"] = None
    unknown = run_in_module_context(
        'console.log("RESULT=" + fmtWorkPerHour(' + json.dumps(row) + '));',
        entry=STATIC / "format.js",
    ).stdout
    assert "Expected —" in unknown and "iron" in unknown.lower()
    row.pop("staged_work_per_hour")
    signed = run_in_module_context(
        'console.log("RESULT=" + fmtWorkPerHour(' + json.dumps(row) + '));',
        entry=STATIC / "format.js",
    ).stdout
    assert "Future " in signed and "research" in signed.lower()
    row["planning_view"] = True
    planning = run_in_module_context(
        'console.log("RESULT=" + fmtWorkPerHour(' + json.dumps(row) + '));',
        entry=STATIC / "format.js",
    ).stdout
    assert "Future " not in planning and "WOOD" in planning.upper()


def test_stage_impact_serializes_latest_target_and_undo():
    body = r'''
      (async () => {
        const deed = 'd';
        const row = {deed_uid:deed, resource:'WOOD', construction_pp:100, boost:0,
          swap_targets:[{target:'stone',rate:{value:12}},{target:'iron',rate:{value:5}}]};
        BOARD = {plots:[row]};
        CERES_STAGE.push({deed_uid:deed, group_id:'worker', action:'stake',
          asset_ref:'worker1', slot_index:1});
        const requests = [];
        fetch = (_url, options) => new Promise(resolve => requests.push({
          target:JSON.parse(options.body).staged_worksite, resolve,
        }));
        const tick = async () => { await new Promise(resolve => setTimeout(resolve, 0)); };
        const complete = async (index, target, value) => {
          requests[index].resolve({ok:true,json:async () => ({deed_uid:deed,
            current_harvest:100,resulting_harvest:110,harvest_pp_delta:10,
            per_move:[{asset_ref:'worker1',attributed_delta:10}],
            staged_worksite:target,staged_worksite_rate:{value}})});
          await tick();
        };
        stageWorksiteBuild(deed, {target:'stone'});
        await tick();
        if (requests.length !== 1 || requests[0].target !== 'stone') throw Error('A missing');
        stageWorksiteBuild(deed, {target:'iron'});
        stageWorksiteBuild(deed, {target:'stone'});
        stageWorksiteBuild(deed, {target:'iron'});
        await tick();
        if (requests.length !== 1) throw Error('overlapping requests');
        await complete(0, 'stone', 12);
        if (requests.length !== 2 || requests[1].target !== 'iron') throw Error('latest target not requested once');
        if (stageImpactForRow(deed)) throw Error('stale result shown');
        await complete(1, 'iron', 9);
        if (requests.length !== 2 || stageImpactForRow(deed)?.staged_worksite_rate?.value !== 9)
          throw Error('latest rate missing or request loop');
        if (stagedWorksiteForecast(row).value !== 9) throw Error('latest rate not displayed');
        stageWorksiteBuild(deed, {target:'stone'});
        await tick();
        if (requests.length !== 3) throw Error('undo setup missing');
        await unstageWorksiteBuild(deed);
        await tick();
        if (requests.length !== 3) throw Error('undo overlapped');
        await complete(2, 'stone', 12);
        if (requests.length !== 4 || requests[3].target !== null) throw Error('undo target missing');
        await complete(3, null, null);
        if (requests.length !== 4 || stagedWorksiteForecast(row) !== null)
          throw Error('undo did not converge to live view');
      })().catch(error => { console.error(error); process.exitCode = 1; });
    '''
    run_in_module_context(body, entry=STATIC / "staging.js")
