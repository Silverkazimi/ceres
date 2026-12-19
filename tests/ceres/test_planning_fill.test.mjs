import test from 'node:test';
import assert from 'node:assert/strict';
import { planningFillSettings, planningNextEmptySlot, requestPlanningFill, placePlanningFill } from '../../ceres/static/planning-fill.js';

const plan = () => ({ id: 'setup', revision: 1, structures: { target: { kind: 'building', target: 'Mill', level: 1 } }, placements: [
  { deed_uid: 'other', group_id: 'worker', slot_index: 0, asset_ref: 'used' },
] });
const move = (ref, slot = 0) => ({ deed_uid: 'target', group_id: 'worker', slot_index: slot,
  asset_ref: ref, candidate: { asset_ref: ref, name: ref } });

test('planning Fill sends setup roster, no live stage, and saves through placement API', async () => {
  const selected = plan();
  const calls = [];
  const fetcher = async (_url, options) => {
    const body = JSON.parse(options.body);
    assert.deepEqual(body.planning_placements, selected.placements);
    assert.deepEqual(body.planning_structure, selected.structures.target);
    assert.deepEqual(body.planned_moves, []);
    assert.deepEqual(body.reserved_asset_refs, []);
    return { ok: true, json: async () => ({ moves: [move('staked-live', 0), move('free', 1)] }) };
  };
  const proposal = await requestPlanningFill({ deedUid: 'target', stamp: 'stamp', plan: selected,
    settings: planningFillSettings(), fetcher });
  const store = { setPlacement: async (placement) => {
    calls.push(placement); selected.placements.push(placement); selected.revision++;
  } };
  const count = await placePlanningFill({ moves: proposal.moves, plan: { ...selected, revision: 1 },
    currentPlan: () => selected, store, stamp: 'stamp', currentStamp: () => 'stamp' });
  assert.equal(count, 2);
  assert.deepEqual(calls.map((item) => item.asset_ref), ['staked-live', 'free']);
  assert.equal(selected.placements.find((item) => item.asset_ref === 'used').deed_uid, 'other');
});

test('fill next places exactly one and leaves no-fit state unchanged', async () => {
  const selected = plan();
  let writes = 0;
  const store = { setPlacement: async (placement) => { writes++; selected.placements.push(placement); selected.revision++; } };
  const currentPlan = () => selected;
  const stamp = 'stamp';
  assert.equal(await placePlanningFill({ moves: [], plan: { ...selected }, currentPlan, store, stamp, currentStamp: () => stamp, limit: 1 }), 0);
  assert.equal(writes, 0);
  assert.equal(await placePlanningFill({ moves: [move('best'), move('second', 1)], plan: { ...selected },
    currentPlan, store, stamp, currentStamp: () => stamp, limit: 1 }), 1);
  assert.equal(writes, 1);
  assert.equal(selected.placements.at(-1).asset_ref, 'best');
});

test('stale proposal and setup duplicates refuse placement', async () => {
  const selected = plan();
  const store = { setPlacement: async (placement) => {
    if (selected.placements.some((item) => item.asset_ref === placement.asset_ref)) throw new Error('duplicate');
  } };
  await assert.rejects(placePlanningFill({ moves: [move('free')], plan: { ...selected }, currentPlan: () => selected,
    store, stamp: 'old', currentStamp: () => 'new' }), /changed/);
  await assert.rejects(placePlanningFill({ moves: [move('used')], plan: { ...selected }, currentPlan: () => selected,
    store, stamp: 'new', currentStamp: () => 'new' }), /duplicate/);
});

test('bulk Fill replaces an occupied setup slot through the same placement API', async () => {
  const selected = { id: 'setup', revision: 1, placements: [
    { deed_uid: 'target', group_id: 'worker', slot_index: 0, asset_ref: 'old' },
  ] };
  const store = { setPlacement: async (placement) => {
    selected.placements = selected.placements.filter((item) => !(item.deed_uid === placement.deed_uid && item.group_id === placement.group_id && item.slot_index === placement.slot_index));
    selected.placements.push(placement); selected.revision++;
  } };
  const count = await placePlanningFill({ moves: [{ ...move('new'), action: 'replace', evict_asset_ref: 'old' }],
    plan: { ...selected }, currentPlan: () => selected, store, stamp: 'stamp', currentStamp: () => 'stamp' });
  assert.equal(count, 1);
  assert.deepEqual(selected.placements.map((item) => item.asset_ref), ['new']);
});

test('Fill next chooses the open picker slot first, then the next empty slot', () => {
  const slots = [null, { asset_ref: 'occupied' }, null, null];
  assert.equal(planningNextEmptySlot(slots, 2), 2);
  slots[2] = { asset_ref: 'placed' };
  assert.equal(planningNextEmptySlot(slots, 2), 3);
  slots[3] = { asset_ref: 'placed-again' };
  assert.equal(planningNextEmptySlot(slots, 2), 0);
});
