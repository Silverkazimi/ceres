export function buildingStageReady(row, build) {
  return Boolean(row && !row.is_construction && row.building?.shorthand === build.target
    && Number(row.building.level) >= build.level);
}

// The game itself shows this building under construction on the plot.
export function buildingUnderConstruction(row, build) {
  const change = row?.pending_change;
  return change?.kind === 'building_construction' && change.to === build.target && Number(change.building?.level) >= build.level;
}

export function buildingConstructionStarted(row, build) {
  return Boolean(build.confirmed || buildingUnderConstruction(row, build) || (row?.is_construction && row.building?.shorthand === build.target
    && Number(row.building?.level) >= build.level));
}

export function buildingPrerequisites(row, moves) {
  const flags = row?.staking_facts || {};
  const core = row?.is_power_core_staked ?? flags.is_power_core_staked;
  const energized = row?.is_energized ?? flags.is_energized;
  const runi = row?.capacity?.runi_staked ?? flags.is_runi_staked;
  const powered = core === true || energized === true
    || core == null && energized == null && runi !== true && row?.is_powered === true;
  // Visible rosters can contain unsigned overlays. The checkout first reconciles against a raw live read.
  const stagedIncoming = new Set(moves.filter(move => move.group_id === 'worker'
    && move.action !== 'unstake').map(move => String(move.asset_ref)));
  const slots = Number(row?.capacity?.powered_slots ?? row?.capacity?.max_workers_allowed);
  const liveWorkers = [...(row?.workers || []), ...(row?.ability_holders || [])]
    .filter(worker => worker.asset_ref && !stagedIncoming.has(String(worker.asset_ref))
      && !(Number.isInteger(worker.slot) && worker.slot > slots));
  const foreman = liveWorkers.find(worker => worker.foreman_cap != null ? worker.foreman_cap > 0
    : worker.is_ability_holder && worker.is_owned !== false
      && !worker.rental_type && !worker.rental_direction && !worker.delegated_to && !worker.rented && !worker.delegated
      && (worker.bcx > 0 && worker.bcx_max > 0 || worker.bcx_max === 0 && [3, 4].includes(worker.foil)));
  return { powered: Boolean(powered), foreman, hasForeman: Boolean(foreman || row?.building?.foreman_asset_ref) };
}

export function alreadyStakedBuildingWorkers(freshRow, moves) {
  const bySlot = new Map((freshRow?.workers || []).filter(worker => worker.asset_ref)
    .map(worker => [worker.slot, String(worker.asset_ref)]));
  return moves.filter(move => move.group_id === 'worker' && ['stake', 'replace'].includes(move.action) && !move.txId
    && Number.isInteger(move.slot_index) && move.asset_ref && bySlot.get(move.slot_index + 1) === String(move.asset_ref));
}

export function stagedBuildingPhase(row, build, moves) {
  if (!row) return { phase: 'wait', reason: 'Waiting for the plot state.' };
  const power = moves.find(move => move.group_id === 'power_core' && move.action !== 'unstake');
  const { powered, hasForeman } = buildingPrerequisites(row, moves);
  if (buildingStageReady(row, build)) {
    return !powered && power ? { phase: 'power', move: power } : { phase: 'staff' };
  }
  if (buildingConstructionStarted(row, build)) {
    const waiting = moves.some(move => move.group_id === 'worker' && move.action !== 'unstake');
    return { phase: 'wait', reason: waiting
      ? 'Construction signed. Your staged workers wait until the new slots unlock.' : 'Construction signed.' };
  }
  if (build.txId || build.pendingOperations) {
    return { phase: 'wait', reason: 'Checking the construction signature with the game.' };
  }
  // Uncleared deeds also carry is_construction=true. A real project has
  // separate evidence, and a different project cannot confirm this plan.
  if (row.pending_change || row.worksite_completion
      || (row.is_construction && (row.building || row.harvest?.construction?.started_at || row.harvest?.construction?.to))) {
    return { phase: 'wait', reason: 'Finish the current plot construction before starting this building.' };
  }
  if (!powered) {
    if (power) return { phase: 'power', move: power };
    return buildingWithoutPrerequisite(build, 'Stage a Power Core for the building.');
  }
  if (hasForeman) return { phase: 'build' };
  const slots = Number(row.capacity?.powered_slots ?? row.capacity?.max_workers_allowed);
  const foreman = moves.filter(move => move.group_id === 'worker' && move.action !== 'unstake'
    && Number.isInteger(move.slot_index) && move.slot_index >= 0 && move.slot_index < slots
    && move._asset?.foreman_cap > 0)
    .sort((a, b) => Number(Boolean(a._plan_invalid_reason || a.refused_at)) - Number(Boolean(b._plan_invalid_reason || b.refused_at))
      || b._asset.foreman_cap - a._asset.foreman_cap || a.slot_index - b.slot_index)[0];
  return foreman ? { phase: 'foreman', move: foreman }
    : buildingWithoutPrerequisite(build, 'Stage an owned Foreman in a currently powered worker slot.');
}

function buildingWithoutPrerequisite(build, reason) {
  if (build.construction?.bib || build.construction?.time_crystals) {
    if (!build.fundingQuote) return { phase: 'check', reason: 'Checking construction requirements…' };
    if (build.fundingQuote.requires_foreman === false && build.fundingQuote.construction_ready === true) return { phase: 'build' };
  }
  return { phase: 'wait', reason };
}

const isEnergized = asset => (asset?.land_abilities || []).some(ability => (Array.isArray(ability) ? ability[0] : ability) === 'ENERGIZED');

// Whether this change takes away the Foreman or the power that a staged building or upgrade on this plot needs.
export function removesBuildingNeed(entry, row, moves = []) {
  const removed = entry.action === 'unstake' ? entry.asset_ref : entry.evict_asset_ref;
  if (entry.group_id === 'power_core') return entry.action !== 'stake';
  if (entry.group_id !== 'worker' || removed == null) return false;
  const same = asset => asset?.asset_ref != null && String(asset.asset_ref) === String(removed);
  const foreman = buildingPrerequisites(row, moves).foreman?.asset_ref ?? row?.building?.foreman_asset_ref;
  if (foreman != null && String(foreman) === String(removed)) return true;
  const facts = row?.staking_facts || {};
  if ((facts.is_power_core_staked ?? row?.is_power_core_staked) === true || (facts.is_energized ?? row?.is_energized) === false) return false;
  // Without a staked Power Core an Energized worker powers the building. The screen may already draw the plot without it.
  // A worker may go only when another one is known to be the source: a card whose level the game left out shows no abilities.
  const incoming = new Set(moves.filter(move => move.action !== 'unstake').map(move => String(move.asset_ref)));
  const live = [entry._previous_asset, entry.action === 'unstake' ? entry._asset : null, ...moves.map(move => move._previous_asset),
    ...[...(row?.workers || []), ...(row?.ability_holders || [])].filter(worker => !incoming.has(String(worker.asset_ref)))];
  const sources = live.filter(isEnergized);
  return !sources.length || sources.some(same);
}

// An upgrade changes nothing for the slots the building already has, so a staged upgrade (short of resources, say) does not
// hold back their changes. Only what the upgrade itself needs stays: the power and the Foreman.
export function readyBeforeUpgrade(entry, row, build, moves) {
  if (build?.kind !== 'building' || !row || row.is_construction || row.building?.shorthand !== build.target
      || !(Number(row.building.level) < build.level) || build.confirmed || build.txId || build.pendingOperations) return false;
  if (entry.group_id === 'runi' || removesBuildingNeed(entry, row, moves)) return false; // construction does not start beside a Runi
  if (entry.group_id === 'power_core') return buildingPrerequisites(row, moves).powered;
  // A Power Core or Foreman the upgrade still lacks is signed as its own step, which then waits for the game to show it.
  if (stagedBuildingPhase({ ...row, is_power_core_staked: true }, build, moves).move === entry) return false;
  if (entry.group_id !== 'worker') return true;
  return entry.action === 'unstake' || entry.slot_index < Number(row.capacity?.powered_slots ?? row.capacity?.max_workers_allowed);
}

export function waitsForBuilding(entry, row, build, moves) {
  if (build?.kind !== 'building' || readyBeforeUpgrade(entry, row, build, moves)) return false;
  const next = stagedBuildingPhase(row, build, moves);
  if (next.phase === 'staff') {
    const slots = Number(row.capacity?.powered_slots ?? row.capacity?.max_workers_allowed);
    return entry.action !== 'unstake' && entry.group_id === 'worker' && !(entry.slot_index < slots);
  }
  return next.move !== entry;
}

export function buildingPhaseLabel(phase, buildingLabel) {
  switch (phase) {
    case 'power': return 'Stake Power Core';
    case 'foreman': return 'Stake Foreman';
    case 'build': return `Build ${buildingLabel}`;
    case 'staff': return 'Stake workers in unlocked slots';
    default: return '';
  }
}
