"""Client restore hydrates missing plot evidence before applying a verdict."""
from pathlib import Path
import subprocess

from tests.ceres.vm_context import run_in_module_context

def test_client_hydrates_retries_and_preserves_failures():
    source = (Path(__file__).parents[2] / "ceres/static/stage-plans.js").read_text()
    fn = source[source.index("async function checkPlans(plans) {"):source.index("// phase 4")]
    script = """
const assert = require('node:assert/strict');
let CURRENT_PLAYER='player0006', BOARD={player:'player0006',generated_at:'old'};
let calls=[], mode='ok', checked=0;
function playerQueryAppend(url){return url+'?player='+CURRENT_PLAYER;}
async function adoptLatestCapture(){calls.push('adopt');BOARD.generated_at='new';}
async function fetch(url, options){
 calls.push(url);
 if(url.includes('/expand')){
  if(mode==='switch') CURRENT_PLAYER='other';
  return {ok:mode!=='failed',status:mode==='failed'?503:200};
 }
 checked++;
 if(mode==='collection' && checked===1){
  return {ok:false,status:409,json:async()=>({detail:{code:'collection_incomplete'}})};
 }
 const verdicts=checked===1 || mode==='incomplete'
  ? [{key:'core',verdict:'needs_assets',deed_uid:'deed'}, {key:'other',verdict:'needs_assets',deed_uid:'deed'}]
  : [{key:'core',verdict:'ok'}];
 return {ok:true,status:200,json:async()=>({verdicts})};
}
""" + fn + """
(async()=>{
 let verdict=await checkPlans([]);
 assert.equal(verdict[0].verdict,'ok');
 assert.equal(calls.filter(x=>x.includes('/expand')).length,1);
 assert.equal(checked,2);assert.ok(calls.includes('adopt'));
 mode='collection';checked=0;calls=[];
 verdict=await checkPlans([]);
 assert.equal(verdict[0].verdict,'ok');
 assert.deepEqual(calls,['/api/stage-plans/check?player=player0006','adopt','/api/stage-plans/check?player=player0006']);
 for(const scenario of ['failed','switch','incomplete']){
  mode=scenario;checked=0;calls=[];CURRENT_PLAYER='player0006';
  await assert.rejects(checkPlans([]));
  if(scenario==='failed' || scenario==='switch') assert.equal(checked,1);
  if(scenario==='incomplete') assert.equal(checked,3);
 }
 console.log('5 hydration scenarios passed');
})().catch(e=>{console.error(e);process.exit(1)});
"""
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_early_account_sync_leaves_the_staged_building_until_full_board_restore():
    result = run_in_module_context(r"""
(async () => {
  CURRENT_PLAYER = 'player0006';
  const deedUid = 'furnace-test-deed';
  const build = {deed_uid:deedUid, kind:'building', target:'furnace', targetLabel:'Blast Furnace · level 1',
    level:1, building:{name:'Blast Furnace', slots_total:10},
    construction:{bldg_type:'furnace', target_level:1, bib:1, specialization:'HELIO'},
    created_at:new Date(Date.now() - 1000).toISOString()};
  const core = {deed_uid:deedUid, group_id:'power_core', slot_index:0, action:'stake', asset_ref:'core-test'};
  const key = 'ceres:stage-plan:v1:player0006';
  const encoded = JSON.stringify({account:CURRENT_PLAYER, version:1, revision:1,
    worksites:{[deedUid]:build}, plans:{[planKey(core)]:core}});
  localStorage.setItem(key, encoded);
  globalThis.navigator = {locks: {request: async (name, callback) => callback()}};
  renderCheckoutSurface = () => {};
  updateMountedRow = () => {};
  const warnings = [];
  stageToast = (message, warning) => { if (warning) warnings.push(message); };
  stageForSlot = (deed_uid, group_id, slot_index, action, asset_ref) =>
    CERES_STAGE.push({deed_uid, group_id, slot_index, action, asset_ref});
  let checks = 0;
  checkAllPlans = async request => {
    checks += 1;
    if (!BOARD?.generated_at || BOARD.partial || BOARD.player !== CURRENT_PLAYER) throw Error('Wrong board for verification');
    return request.map(({key}) => ({key, verdict:'ok'}));
  };
  for (const board of [
    null,
    {player:CURRENT_PLAYER, plots:[]},
    {player:CURRENT_PLAYER, generated_at:'capture-1', partial:true, plots:[{deed_uid:'different-deed'}]},
    {player:'player0013', generated_at:'capture-1', plots:[]},
  ]) {
    BOARD = board;
    await restoreStagePlans();
    await persistStagePlans();
    if (checks || warnings.length || localStorage.getItem(key) !== encoded
        || localStorage.getItem('ceres:stage-plan-unrestored:v1:player0006')) {
      throw Error('Early restore checked or removed the saved plan: ' + JSON.stringify(warnings));
    }
  }
  BOARD = {player:CURRENT_PLAYER, generated_at:'capture-1', plots:[{deed_uid:deedUid}]};
  await restoreStagePlans();
  await persistStagePlans();
  const restored = CERES_STAGED_WORKSITES.get(deedUid);
  if (restored?.targetLabel !== 'Blast Furnace I') throw Error('A plan saved with the old wording gets the new name');
  if (restored?.construction?.bib !== 1 || restored.construction.specialization !== 'HELIO'
      || CERES_STAGE[0]?.asset_ref !== core.asset_ref || CERES_STAGE.length !== 1 || checks !== 1 || warnings.length) {
    throw Error('Full restore did not keep the Blast Furnace and the lone Power Core');
  }
})().catch(err => {console.error(err); process.exitCode = 1;});
""", entry=Path(__file__).parents[2] / "ceres/static/stage-plans.js", check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def test_saved_changes_retry_automatically_and_only_restore_verified_moves():
    run_in_module_context(r"""
    (async () => {
      CURRENT_PLAYER = 'player0006';
      const mill = {deed_uid: 'mill', workers: []};
      BOARD = {player: CURRENT_PLAYER, generated_at: 'capture', plots: [mill]};
      const plan = index => ({deed_uid: 'mill', group_id: 'worker', slot_index: index, action: 'stake', asset_ref: 'worker-' + index});
      const plans = [plan(10), plan(11)];
      const stored = 'ceres:stage-plan:v1:player0006';
      localStorage.setItem(stored, JSON.stringify({plans: Object.fromEntries(plans.map(item => [planKey(item), item]))}));
      const timers = new Map();
      let counter = 0;
      globalThis.setTimeout = (fn, delay) => { timers.set(++counter, {fn, delay}); return counter; };
      globalThis.clearTimeout = id => timers.delete(id);
      globalThis.navigator = {locks: {request: async (name, callback) => callback()}};
      renderCheckoutSurface = () => {};
      const paints = [];
      updateMountedRow = deed => paints.push([deed, savedChangeCheckText(deed)]);
      stageToast = () => {};
      stageForSlot = (deed_uid, group_id, slot_index, action, asset_ref) => CERES_STAGE.push({deed_uid, group_id, slot_index, action, asset_ref});
      let calls = 0;
      checkAllPlans = async request => {
        if (++calls === 1) throw Error('temporary transport failure');
        if (calls === 2) return [{key: planKey(plans[0]), verdict:'ok'}, {key: planKey(plans[1]), verdict:'needs_assets'}];
        if (request.length !== 1 || request[0].key !== planKey(plans[1])) throw Error('Already verified changes were checked again');
        return [{key: planKey(plans[1]), verdict:'ok'}];
      };
      const nextCheck = async () => {
        if (timers.size !== 1) throw Error('Expected exactly one automatic retry');
        const [id, timer] = timers.entries().next().value;
        timers.delete(id);
        await timer.fn();
      };
      await restoreStagePlans();
      if (CERES_STAGE.length || pendingStagePlanCount('mill') !== 2 || !savedChangeCheckText('mill').includes('automatically'))
        throw Error('The saved intents should remain safely pending after a failed read');
      await nextCheck();
      if (CERES_STAGE.length !== 1 || CERES_STAGE[0].asset_ref !== plans[0].asset_ref || pendingStagePlanCount('mill') !== 1)
        throw Error('Only the first verified move should return to the plot');
      await nextCheck();
      if (CERES_STAGE.length !== 2 || pendingStagePlanCount() || timers.size || paints.at(-1)[1])
        throw Error('Final verified move should appear and clear the waiting status');
    })().catch(err => {console.error(err); process.exitCode = 1;});
    """, entry=Path(__file__).parents[2] / "ceres/static/stage-plans.js")
