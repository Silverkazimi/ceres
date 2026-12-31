"""A worksite or a building is signed with what is saved now, never with a copy this page kept while the other device chose something else.
The real page modules on a pretend the production server; the wallet only writes down what it is asked for."""
from __future__ import annotations

import json

import pytest

from tests.ceres.vm_context import run_in_module_context

SETUP = r"""
const signedOps = [];
CURRENT_PLAYER = 'alice';
const operation = (uid, target) => ['custom_json', { id: 'sm_land_operation', required_auths: [], required_posting_auths: ['alice'],
  json: JSON.stringify({ op: 'worksite_' + target + '_construction', deed_uids: [uid], n: String(Math.random()) }) }];
BOARD = { player: 'alice', generated_at: '2026-12-28T00:00:00Z', plots: ['deedOne', 'deedTwo'].map(uid => ({ deed_uid: uid, plot: 1, region_uid: 'R' })) };
keychainReady = walletReady = () => true;
stageToast = updateMountedRow = refreshStageImpactForRow = applyStageToRow = renderWorksiteModalBody = reportWorksiteVerdict = () => {};
renderCheckoutSurface = () => { persistStagePlans(); };
worksiteWhatText = () => '';
verifyWorksiteBroadcast = verifyPendingStagePlans = async () => {};
registerReview = async () => ({ actionId: 'a'.repeat(32) });
prepareSigningBatch = async () => null;
const site = (uid, target) => ({ deed_uid: uid, target, targetLabel: target, timeCrystals: 0, firstClear: false, created_at: new Date().toISOString() });
const building = options => ({ deed_uid: 'deedOne', kind: 'building', target: 'furnace', targetLabel: 'F', level: 1, building: { name: 'F', slots_total: 5 },
  construction: { bldg_type: 'furnace', target_level: 1, time_crystals: 0, ...options }, created_at: new Date().toISOString() });
function open(...entries) {
  for (const data of entries) __atlas.put('b:' + data.deed_uid, data);
  Object.assign(PLANS, { account: 'alice', open: true, ready: true, restored: true, restoreId: restoreSerial, pending: new Map(), pendingWorksites: new Map(), chains: {},
    known: new Map(entries.map(data => ['b:' + data.deed_uid, intentOf('b:' + data.deed_uid, data)])) });
  for (const data of entries) CERES_STAGED_WORKSITES.set(data.deed_uid, { ...data, stagedAt: Date.now() });
}
const saved = () => Object.fromEntries([...__atlas.changes.values()].map(item => [item.id, item.data.target]));
preparePlanCombineRun = async () => ({ choice: 'without', reviews: [] });
fetch = async (url, options) => {
  const uid = url.match(/plots\/([^/?]+)/)[1], body = options?.body && JSON.parse(options.body);
  return { ok: true, status: 200, json: async () => (url.includes('worksite-preview')
    ? { account: 'alice', kind: 'worksite', target: body.target, time_crystals: body.time_crystals, chunks: [{ operations: [operation(uid, body.target)] }] }
    : { deed_uid: uid, plot: 1, region_uid: 'R' }) };
};
let wallet = () => 'placed';
requestSignatureThroughGate = async (account, operations, _show, _key, _envelope, meta) => {
  const right = await askRight(account, meta.staged, operations, 'signs');
  const outcome = wallet(operations);
  await endRight(right, outcome, 'ab'.repeat(20));
  if (outcome !== 'placed') throw Object.assign(new Error('declined'), { broadcasted: false });
  const body = JSON.parse(operations[0][1].json);
  signedOps.push(body.op.split('_')[1] + ' ' + body.deed_uids);
  return { txId: 'ab'.repeat(20), queued: true, submitted: Promise.resolve({ txId: 'ab'.repeat(20) }) };
};
"""


def page(body: str) -> dict:
    result = run_in_module_context(f"{SETUP}\n(async () => {{ const out = {{}};\n{body}\nconsole.log('OUT' + JSON.stringify(out)); process.exit(0); }})()"
                                   ".catch(error => { console.log(error.stack); process.exit(1); });")
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
    return json.loads(result.stdout.split("OUT")[-1])


def test_the_second_worksite_of_a_run_is_not_signed_when_the_other_device_changed_it():
    out = page("""
open(site('deedOne', 'stone'), site('deedTwo', 'stone'));
wallet = () => { __atlas.put('b:deedTwo', site('deedTwo', 'grain')); return 'placed'; };   // the other device, while the first wallet window is open
out.result = await confirmCheckoutWithWorksites();
await __saved();
Object.assign(out, { signedOps, saved: saved() });
""")
    assert out["signedOps"] == ["stone deedOne"] and out["saved"] == {"b:deedTwo": "grain"}, out
    assert out["result"] == {"ok": False, "reason": "This was changed on your other device. Look at it again before you sign."}


def test_a_declined_worksite_follows_the_other_device_again():
    out = page("""
open(site('deedOne', 'stone'));
wallet = () => 'not_sent';
out.first = (await confirmCheckoutWithWorksites()).ok;
await __saved();
const kept = CERES_STAGED_WORKSITES.get('deedOne');
out.kept = [kept.target, Boolean(kept.pendingOperations)];
__atlas.put('b:deedOne', site('deedOne', 'grain'));
wallet = () => 'placed';
await confirmCheckoutWithWorksites();
await __saved();
Object.assign(out, { signedOps, here: CERES_STAGED_WORKSITES.get('deedOne')?.target || PLANS.pendingWorksites.get('deedOne')?.target || null });
""")
    assert out["first"] is False and out["kept"] == ["stone", False], out
    assert "stone deedOne" not in out["signedOps"] and out["here"] != "stone", out


@pytest.mark.parametrize("other", [{"specialization": "AURA"}, {"specialization": "HELIO", "bib": 3}, {"specialization": "HELIO", "time_crystals": 1}])
def test_a_building_with_other_options_is_another_change(other):
    out = page(f"""
const other = {json.dumps(other)};
open(building({{ specialization: 'HELIO' }}));
const copy = CERES_STAGED_WORKSITES.get('deedOne');   // what a run that already started holds
__atlas.put('b:deedOne', building(other));
fetchStagedBuildingQuote = async () => ({{ account: 'alice', key_tier: 'Posting', construction_ready: true, chunks: [{{ operations: [operation('deedOne', 'x')] }}] }});
await signStagedBuilding({{ deed_uid: 'deedOne', plot: 1 }}, copy, () => {{}}, 'run').catch(error => {{ out.said = error.message; }});
Object.assign(out, {{ signedOps, left: saved(), follows: PLANS.pendingWorksites.get('deedOne')?.construction }});
// The same page chooses again: the new choice is saved.
open(building({{ specialization: 'HELIO' }}));
CERES_STAGED_WORKSITES.set('deedOne', {{ ...building(other), stagedAt: Date.now() }});
await persistStagePlans();
await __saved();
out.saved = __atlas.changes.get('b:deedOne').data.construction;
""")
    want = {"bldg_type": "furnace", "target_level": 1, "time_crystals": 0, **other}
    assert out["signedOps"] == [] and "changed on your other device" in out["said"] and out["left"] == {"b:deedOne": "furnace"}, out
    assert out["follows"] == want and out["saved"] == want, out


def test_an_unchanged_building_is_signed():
    out = page("""
open(building({ specialization: 'HELIO' }));
fetchStagedBuildingQuote = async () => ({ account: 'alice', key_tier: 'Posting', construction_ready: true, chunks: [{ operations: [operation('deedOne', 'x_y')] }] });
confirmAction = async () => ({ state: 'pending' });
await signStagedBuilding({ deed_uid: 'deedOne', plot: 1 }, CERES_STAGED_WORKSITES.get('deedOne'), () => {}, 'run').catch(error => { out.said = error.message; });
Object.assign(out, { signedOps, left: saved() });
""")
    assert out["signedOps"] == ["x deedOne"] and out["left"] == {}, out


@pytest.mark.parametrize("outcome, listed", [("not_sent", ["one"]), ("placed", [])])
def test_an_order_taken_off_as_signed_comes_back_when_it_was_not_sent(outcome, listed):
    out = page(f"""
const order = {{ deedUid: 'deedOne', body: {{ symbol: 'TBAR', qty: 1 }} }};
__atlas.put('o:one', order);
const right = await askRight('alice', {{ ids: ['o:one'], reviewed: reviewed(['o:one']) }}, [operation('deedOne', 'stone')], 'signs');
removeOrderPlan('drafts', 'one', 'alice');
out.during = readOrderPlans('alice').drafts.map(entry => entry.id);
await endRight(right, '{outcome}', 'ab'.repeat(20));
await __saved();
await new Promise(resolve => setTimeout(resolve, 50));
out.after = readOrderPlans('alice').drafts.map(entry => entry.id);
""")
    assert out == {"during": [], "after": listed}, out


def test_a_worksite_saved_without_a_time_crystal_choice_can_be_signed():
    """Not set means none; it must not look like a change made on the other device."""
    out = page("""
const old = site('deedOne', 'stone');
delete old.timeCrystals;
open(old);
out.result = await confirmCheckoutWithWorksites();
out.signedOps = signedOps;
""")
    assert out["signedOps"] == ["stone deedOne"], out


def test_the_login_may_end_while_the_wallet_is_open_for_a_staged_order():
    """Review 29 Dec 2026: without a login the list is empty, and the page called the order removed or never let go of it."""
    out = page("""
const draft = { deedUid: 'deedOne', kind: 'order', body: { symbol: 'WOOD', qty: 5 }, label: '5 Wood' };
__atlas.put('o:x1', draft);
updateStagedOrderSubmission('alice', 'x1', { operations: [1] });
changesReady = () => false; stagingBlocked = () => 'login';
out.listed = readOrderPlans('alice').drafts.length;
updateStagedOrderSubmission('alice', 'x1', { operations: [1], txId: 'ab'.repeat(20) });
out.signed = stagedOrderSubmission('alice', 'x1').txId;
updateStagedOrderSubmission('alice', 'x1', null);
changesReady = () => true; stagingBlocked = () => '';
const back = readOrderPlans('alice').drafts;
out.back = [back.length, back[0].submission ?? null];
updateStagedOrderSubmission('alice', 'x1', { operations: [1] });
__atlas.put('o:x1', null);                                     // the other device took it away; then it turns out it was never sent
updateStagedOrderSubmission('alice', 'x1', null);
out.cleared = stagedOrderSubmission('alice', 'x1') ?? null;
try { updateStagedOrderSubmission('alice', 'x1', { operations: [1] }); out.gone = 'accepted'; } catch (error) { out.gone = error.message; }
""")
    assert out == {"listed": 0, "signed": "ab" * 20, "back": [1, None], "cleared": None, "gone": "The staged order was removed."}, out
