""": ordinary plots stay quiet; live and saved buildings show calculations."""

from pathlib import Path
import subprocess

import pytest
from .vm_context import run_in_module_context


ROOT = Path(__file__).parents[2] / "ceres" / "static"


@pytest.mark.parametrize("kind", ["built", "empty", "targets_only", "target"])
def test_plot_building_calculation_visibility(kind):
    source = (ROOT / "building-preview.js").read_text(encoding="utf-8")
    pick = source[source.index("const picks = new Map()"):source.index("// The board columns")].replace("export ", "")
    start = source.index("export function buildingFactsHtml(")
    facts = source[start:source.index("\n}\n", start) + 2].replace("export ", "", 1)
    # Execute the production picker and renderer. The stubs cover formatting and
    # artwork only; the rendered calculation and its null behavior remain real.
    script = f"""
      import assert from 'node:assert/strict';
      const esc = value => String(value ?? '');
      const num = value => String(value ?? 0);
      const buildingArtPath = () => '';
      const symbolIcon = () => '';
      const constructionHtml = () => '';
      function applyPlan(row, target) {{ row.planned_building = target; }}
      {pick}
      {facts}
      const target = {{name:'Foundry', level:2, affinity:'Dragon', pp_per_hour:2000,
        base_pp_used:2000, cap:2000, boost:1, slots_used:1, slots_total:20,
        queue_slots:4, discount:0, food_per_hour:4.44, food_label:'Dreidak Bites',
        food_symbol:'DREIDAK', dec_stake:45000, level_cap:5000, foreman_cap:2000,
        foreman:'Fixture Foreman', food_per_pp:0.00222, orders:[], construction:{{}}}};
      const row = {{deed_uid:'plot-1', building: {'target' if kind == 'built' else 'null'},
        building_targets: {'[target]' if kind in ('target', 'targets_only') else '[]'}}};
      {'assert.equal(setBuildingPick(row, "Foundry", 2), true);' if kind == 'target' else ''}
      const html = buildingFactsHtml(buildingPick(row));
      if ({str(kind in ('empty', 'targets_only')).lower()}) assert.equal(html, '');
      else {{
        assert.match(html, /Foundry · level 2/);
        assert.match(html, /2,000|2000/);
        assert.match(html, /l199-building-facts/);
      }}
      assert.doesNotMatch(html, /Building calculations are unavailable/);
    """
    result = subprocess.run(["node", "--input-type=module", "-e", script], cwd=ROOT, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("kind", ["saved_plan", "saved_plan_live_pick", "targets_only", "empty", "selected", "completed"])
def test_plot_editor_uses_the_visible_building_facts(kind):
    script = r"""
      const target = {name:'Foundry', level:2, affinity:'Dragon', pp_per_hour:2000,
        base_pp_used:2000, cap:2000, boost:1, slots_used:0, slots_total:20,
        queue_slots:4, discount:0, food_per_hour:4.44, food_label:'Dreidak Bites',
        food_symbol:'DREIDAK', dec_stake:45000, level_cap:5000, foreman_cap:2000,
        foreman:'Fixture Foreman', food_per_pp:0.00222, orders:[], construction:{}};
      const row = {deed_uid:'plot-1', plot:'39-10-88', terrain:'Plains',
        worksite_type:'Grain Farm', resource:'GRAIN', building: KIND === 'completed' ? target : null,
        building_targets: KIND === 'targets_only' || KIND === 'selected' || KIND === 'saved_plan_live_pick' ?
          [{...target, name:'Mill'}] : [],
        workers:[], bonus:{}, capacity:{card_capacity:20, worker_count:0},
        staking_facts:{}, notices:[], harvest_pp:0};
      const plan = {structures:{'plot-1':{kind:'building', target:'Foundry', name:'Foundry', level:2}}, placements:[]};
      if (KIND === 'selected' || KIND === 'saved_plan_live_pick') setBuildingPick(row, 'Mill', 2);
      boardPlanningActive = () => KIND.startsWith('saved_plan');
      boardPlanningPlan = () => KIND.startsWith('saved_plan') ? plan : null;
      boardPlanRowPlacements = () => [];
      boardPlanningProjection = () => KIND.startsWith('saved_plan') ? {status:'planned', row:{
        ...row, planned_structure:plan.structures['plot-1'], building:target,
        planned_building:target, capacity:{card_capacity:20}, ability_holders:[]}} : null;
      const html = renderEditorBandContents(row, null, {dataReady:true});
      if (KIND === 'targets_only' || KIND === 'empty') {
        if (html.includes('l199-building-facts') || html.includes('Building calculations are unavailable'))
          throw new Error('unselected candidate plot rendered building facts');
      } else {
        const name = KIND === 'selected' ? 'Mill' : 'Foundry';
        if (!html.includes('l199-building-facts') || !html.includes(name + ' · level 2'))
          throw new Error('visible building is missing its calculations');
        if (KIND === 'saved_plan_live_pick' && html.includes('Mill · level 2'))
          throw new Error('live pick leaked into saved Planning calculations');
      }
    """.replace("KIND", repr(kind))
    run_in_module_context(script, entry=ROOT / "editor.js")
