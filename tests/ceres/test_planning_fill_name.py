"""Planning Fill saves a display name, never a card UID."""
from pathlib import Path
import subprocess


ROOT = Path(__file__).parents[2]


def test_fill_uses_card_name_or_readable_fallback_never_uid():
    script = """
      import assert from 'node:assert/strict';
      import { placePlanningFill } from './ceres/static/planning-fill.js';
      const plan = {id:'setup', revision:1, placements:[]};
      const saved = [];
      const store = {setPlacement: async value => {saved.push(value); plan.revision++;}};
      const moves = [
        {deed_uid:'deed', group_id:'worker', slot_index:0, asset_ref:'UID-1', candidate:{name:'Real card'}},
        {deed_uid:'deed', group_id:'worker', slot_index:1, asset_ref:'UID-2', candidate:{name:'UID-2', card_name:'Named card'}},
        {deed_uid:'deed', group_id:'worker', slot_index:2, asset_ref:'UID-3', candidate:{}},
      ];
      assert.equal(await placePlanningFill({moves, plan:{...plan}, currentPlan:()=>plan, store,
        stamp:'stamp', currentStamp:()=> 'stamp'}), 3);
      assert.deepEqual(saved.map(item => item.name), ['Real card', 'Named card', 'Planned card']);
      assert.deepEqual(saved.map(item => item.asset_ref), ['UID-1', 'UID-2', 'UID-3']);
      assert.ok(saved.every(item => item.name !== item.asset_ref));
    """
    result = subprocess.run(["node", "--input-type=module", "-e", script], cwd=ROOT, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
