// proposal transport and placement for a named setup. No staging imports.
export function planningFillSettings(groupId = null) {
  const groups = { worker: 'workers', runi: 'runis', power_core: 'power_cores', totem: 'totems', title: 'titles' };
  const settings = { land_cards: true, workers: true, summoners: true, monsters: true, runis: true, power_cores: true, totems: true, titles: true,
    keep_current: false, skip_staged: true, terrain_bonus_only: false, min_gain: 0,
    allow_cooling: false, allow_staked: false, allow_survival: false };
  if (groupId) {
    for (const key of Object.values(groups)) settings[key] = false;
    settings.land_cards = false;
    if (groups[groupId]) settings[groups[groupId]] = true;
    if (groupId === 'worker') settings.land_cards = true;
  }
  return settings;
}

export function planningNextEmptySlot(slots, openSlot) {
  const empty = (slots || []).map((occupant, index) => !occupant ? index : null).filter((index) => index !== null);
  return empty.includes(openSlot) ? openSlot : empty.find((index) => index > openSlot) ?? empty[0];
}

export async function requestPlanningFill({ deedUid, stamp, plan, settings, fetcher, url, excludedAssetRefs = [], holdSlots = [] }) {
  const response = await fetcher(url || `/api/plots/${encodeURIComponent(deedUid)}/fill-proposal`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ capture_generated_at: stamp, settings,
      planning_placements: plan.placements, planning_structure: plan.structures?.[String(deedUid)] || null,
      planned_moves: [], reserved_asset_refs: [], excluded_asset_refs: excludedAssetRefs, hold_slots: holdSlots }),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload?.detail?.message || payload?.detail || `Fill failed (HTTP ${response.status}).`);
  return payload;
}

export async function placePlanningFill({ moves, plan, currentPlan, store, stamp, currentStamp, limit = Infinity, groupId = null }) {
  if (currentPlan()?.id !== plan.id || currentPlan()?.revision !== plan.revision || currentStamp() !== stamp)
    throw new Error('The setup or board changed. Request Fill again.');
  let placed = 0;
  for (const move of moves || []) {
    if (placed >= limit) break;
    if (groupId && move.group_id !== groupId) continue;
    const latest = currentPlan();
    if (latest?.id !== plan.id || currentStamp() !== stamp) throw new Error('The setup or board changed. Request Fill again.');
    const occupant = latest.placements.find((p) => String(p.deed_uid) === String(move.deed_uid) && p.group_id === move.group_id && p.slot_index === move.slot_index);
    if (occupant && move.action !== 'replace') continue;
    const candidate = move.candidate || {};
    const assetRef = String(move.asset_ref);
    const name = [candidate.name, candidate.card_name, move.name, move.card_name]
      .find(value => typeof value === 'string' && value.trim() && value.trim() !== assetRef)?.trim() || 'Planned card';
    await store.setPlacement({ deed_uid: move.deed_uid, group_id: move.group_id, slot_index: move.slot_index,
      asset_ref: assetRef, name,
      asset: { ...candidate, asset_ref: assetRef } });
    placed += 1;
  }
  return placed;
}
