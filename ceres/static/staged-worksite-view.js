// Read the live Changes store on each render. A Land 1.99 building pick is the
// existing row plan; it has no worksite-build transaction in Changes.
export function stagedWorksitePresentation(row) {
  const build = globalThis.ceresStagedWorksiteBuild?.(row?.deed_uid);
  if (build) {
    const reason = build.blockedReason || build.parkedReason || '';
    return { label: build.targetLabel || build.target, resource: build.target,
      from: row.building?.name || row.worksite_type || 'No worksite',
      // Keep the staged target visible after signing, but leave it static while the game catches up.
      state: build.txId ? 'signed' : reason ? 'blocked' : 'ready', reason };
  }
  const building = row?.planned_building;
  if (building && (!row.building || row.building.name !== building.name || row.building.level !== building.level)) {
    return { label: `${building.name} · level ${building.level}`, building, state: 'ready',
      from: row.building ? `${row.building.name} · level ${row.building.level}` : row.worksite_type || 'No worksite' };
  }
  return null;
}

export function stagedWorksiteArtRow(row, stage = stagedWorksitePresentation(row)) {
  if (!stage) return row;
  return { ...row, resource: stage.resource || null, worksite_type: stage.label,
    building: stage.building || null, planned_building: stage.building || null, pending_change: null };
}

export function stagedWorksiteForecast(row) {
  if (row?.planning_view || typeof document !== 'undefined' && document.body?.dataset?.boardMode === 'planning') return null;
  const build = globalThis.ceresStagedWorksiteBuild?.(row?.deed_uid);
  if (!build || build.txId) return null;
  const resource = String(build.target || '').toLowerCase();
  const moves = globalThis.ceresStagedEntriesForRow?.(row.deed_uid) || [];
  let value = null;
  if (moves.length) {
    const impact = globalThis.ceresStageImpactForRow?.(row.deed_uid);
    if (impact?.status === 'point' && impact.staged_worksite === resource)
      value = impact.staged_worksite_rate?.value ?? null;
  } else {
    const rate = row?.swap_targets?.find((tile) => tile.target === resource)?.rate;
    value = row?.construction_pp != null && row?.boost != null ? rate?.value ?? null : null;
  }
  return { resource, value, blocked: !!(build.blockedReason || build.parkedReason) };
}
