import { buildingLevelLabel, esc } from './format.js';
import { tipAttrs } from './tooltip.js';

// Read the live Changes store on each render. A Land 1.99 building pick is the
// existing row plan; it has no worksite-build transaction in Changes.
export function stagedStructureInput(deedUid) {
  const stage = globalThis.ceresStagedWorksiteBuild?.(deedUid);
  if (stage?.kind === 'building') return { staged_building: `${stage.target}:${stage.level}` };
  return stage?.target ? { staged_worksite: stage.target } : {};
}

export function stagedWorksitePresentation(row, blueprint = null) {
  const build = globalThis.ceresStagedWorksiteBuild?.(row?.deed_uid);
  if (build) {
    const reason = build.blockedReason || build.parkedReason || '';
    return { label: build.targetLabel || build.target, resource: build.kind === 'building' ? null : build.target, building: build.building,
      from: row.building?.name || row.worksite_type || 'No worksite',
      // Keep the staged target visible after signing, but leave it static while the game catches up.
      state: build.txId || build.pendingOperations || build.confirmed ? 'signed' : reason ? 'blocked' : 'ready',
      canUndo: !build.signingMessage && !build.txId && !build.pendingOperations && !build.confirmed, reason };
  }
  const building = row?.planned_building;
  if (building && (!row.building || row.building.name !== building.name || row.building.level !== building.level)) {
    return { label: buildingLevelLabel(building.name, building.level), building, state: 'ready', canUndo: true,
      from: row.building ? `${row.building.name} · level ${row.building.level}` : row.worksite_type || 'No worksite' };
  }
  if (blueprint) return {
    ...blueprint, blueprint: true, state: 'ready', canUndo: true,
    from: row.building ? `${row.building.name} · level ${row.building.level}` : row.worksite_type || 'No worksite',
  };
  return null;
}

export function stagedStructureUndoHtml(deedUid, label, { checkout = false, blueprint = null } = {}) {
  const action = checkout ? 'data-checkout-action="undo-worksite"' : 'data-slot-action="undo-worksite-stage"';
  const removeAction = blueprint ? `data-order-plan-remove-${blueprint.group}="${esc(blueprint.id)}"` : action;
  const undoLabel = blueprint ? `Remove ${label} ${blueprint.group === 'goals' ? 'plan' : 'draft'}` : `Undo staged ${label}`;
  const structure = globalThis.ceresStagedWorksiteBuild?.(deedUid);
  const kind = structure?.kind === 'building' || !structure && !checkout ? 'building' : 'worksite';
  const undoTip = tipAttrs({ title: blueprint ? undoLabel : `Undo staged ${kind}`, body: blueprint ? '' : label, peer: 'tile_actions' });
  return `<button type="button" class="slot-remove ceres-btn ceres-btn--secondary" data-control-density="dense" data-control-mode="icon" ${removeAction} data-deed-uid="${esc(deedUid)}" aria-label="${esc(undoLabel)}"${undoTip}><svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M5 5L19 19M19 5L5 19"/></svg></button>`;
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
