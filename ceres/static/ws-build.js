// (maintainer: "Worksite changes must be reflected on the board... a red clock changing to a green tick when
// finished"; counter-proposal approved): while a plot's worksite is being built or changed, the Worksite column
// shows the NEW worksite's output icons dimmed with a red clock in its corner and a live countdown in the tooltip; once
// the time is up the corner mark is a green tick ("finished -- feed the workers"); after the next board read
// (the new worksite live, `pending_change` gone) the cell is the normal icon again. Reads `row.pending_change`
// exactly as `badges.js::pendingChangeChip` does (`to`, `to_label`, `ready_at`, `stalled`) -- nothing recomputed.
import { formatCountdown } from './countdown.js';
import { BLUEPRINT_ICON_SRC } from './button-icons.js';
import { esc, humanizeInstant } from './format.js';
import { buildingItemLabel, buildingOutputSymbols } from './building-preview.js';
import { ORE_SYMBOLS } from './harvest-net.js';
import { workOrderIconHtml } from './harvest-state.js';
import { tipAttrs } from './tooltip.js';
import { tooltipIconPath } from './icons.js';
import { stagedWorksitePresentation } from './staged-worksite-view.js';

const CLOCK_SVG = '<svg viewBox="0 0 16 16" width="10" height="10" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="8" cy="8" r="6"/><path d="M8 4.5V8l2.5 1.5"/></svg>';
const TICK_SVG = '<svg viewBox="0 0 16 16" width="10" height="10" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 8.5l3 3 6-7"/></svg>';
let TIMER = null;

function buildTip(label, readyAt, now, building = false) {
  const until = readyAt ? Date.parse(readyAt) : NaN;
  if (!Number.isFinite(until)) return { title: `${label} building`, body: readyAt === null ? 'stalled -- the plot produces no PP' : 'ready time unknown', peer: 'plot_pending' };
  if (until <= now) return { title: building ? `${label} finished` : `${label} finished — feed the workers`, peer: 'plot_pending' };
  const when = humanizeInstant(readyAt);
  return { title: `${label} building`, body: `ready in ${formatCountdown(until - now)}${when?.absolute ? ` (${when.absolute})` : ''}`, peer: 'plot_pending' };
}

export function worksiteOutputs(resource) {
  const symbol = String(resource || '').toUpperCase();
  const land199 = globalThis.document?.documentElement?.dataset?.land199 === 'true';
  if (land199 && (symbol === 'IRON' || symbol === 'ORE')) return ORE_SYMBOLS;
  return symbol ? [symbol] : [];
}

function outputIcons(symbols, max = 5) {
  if (!symbols.length) return '<span class="ws-output-empty">—</span>';
  return `<span class="ws-output-icons">${symbols.slice(0, max).map(symbol => {
    const icon = workOrderIconHtml(symbol, 'resource-icon');
    const label = symbol === 'TAX' ? 'Tax collection' : symbol === 'BLUEPRINT' ? 'Building blueprints' : buildingItemLabel(symbol);
    return `<span class="ws-output-icon" role="img" aria-label="${esc(label)}">${icon || `<span class="ws-output-token">${esc(symbol)}</span>`}</span>`;
  }).join('')}</span>`;
}

export function buildingOutputs(row, building) {
  if (building.name === 'Runology Tower') return ['RESEARCH', 'BLUEPRINT'];
  if (Array.isArray(building.output_symbols)) return building.output_symbols;
  const live = row.building?.name === building.name ? row.building : null;
  const target = row.building_targets?.find(option => option.name === building.name && option.level === building.level);
  const planned = globalThis.ceresStagedWorksiteBuild?.(row.deed_uid)?.construction?.specialization;
  const facts = { ...live, ...target, ...building };
  if (planned) {
    const saved = Array.isArray(facts.specializations) ? facts.specializations : [];
    facts.specializations = [...saved, planned];
    facts.can_specialize = true;
  }
  return buildingOutputSymbols(facts);
}

function outputDescription(symbols) {
  if (symbols.includes('BLUEPRINT')) return 'Produces Research and building blueprints.';
  if (symbols[0] === 'TAX') return 'Collects taxes from nearby plots.';
  return symbols.length ? `Produces ${symbols.map(buildingItemLabel).join(', ')}` : 'Production outputs unavailable.';
}

function outputTooltipItems(symbols) {
  return symbols.filter(symbol => symbol !== 'TAX').map(symbol => ({
    icon: symbol === 'BLUEPRINT' ? BLUEPRINT_ICON_SRC : tooltipIconPath('resource', String(symbol).toLowerCase()),
    effect: symbol === 'BLUEPRINT' ? 'Building blueprints' : buildingItemLabel(symbol),
  }));
}

function buildingOutputLimit(building) {
  if (building.name === 'Runology Tower') return 2;
  return Math.min(5, Math.max(1, Number(building.level) || 1));
}

// Every Board row shows products. Staged and construction marks still describe the structure change.
export function boardStructureName(row, planning = false) {
  const staged = planning ? null : stagedWorksitePresentation(row);
  if (staged && !(staged.state === 'signed' && row.pending_change)) {
    return staged.building?.name || staged.label;
  }
  if (row.pending_change) return row.pending_change.to_label || row.pending_change.to || 'New worksite';
  const building = row.planned_building || row.building;
  const output = worksiteOutputs(row.resource)[0];
  return building?.name || (output ? row.worksite_type || buildingItemLabel(output) : '');
}

export function worksiteCellHtml(row) {
  const planning = globalThis.document?.body?.dataset?.boardMode === 'planning';
  const staged = planning ? null : stagedWorksitePresentation(row);
  if (staged && !(staged.state === 'signed' && row.pending_change)) {
    const stageLabel = staged.state === 'signed' ? 'Under construction' : 'Staged';
    const symbols = staged.building ? buildingOutputs(row, staged.building) : worksiteOutputs(staged.resource);
    const icons = outputIcons(symbols, staged.building ? buildingOutputLimit(staged.building) : 5);
    return `<span class="ws-staged" aria-label="${stageLabel} ${staged.building ? 'Building' : 'Worksite'} ${esc(staged.label)} from ${esc(staged.from)}"${tipAttrs({title: `${stageLabel}: ${staged.label}`,
      items: outputTooltipItems(symbols), foot: `Was ${staged.from}${staged.reason ? ` · ${staged.reason}` : ''}`, peer: 'plot_pending'})}><span class="ws-staged-icon is-stage-${staged.state}">${icons}</span></span>`;
  }
  const building = row.planned_building || row.building;
  const change = row.pending_change;
  if (!change) {
    const symbols = building ? buildingOutputs(row, building) : worksiteOutputs(row.resource);
    if (!building && !symbols.length) return '—';
    const title = building ? `${building.name} · level ${building.level}` : row.worksite_type || buildingItemLabel(symbols[0]);
    return `<span class="ws-output"${tipAttrs({ title, items: outputTooltipItems(symbols), body: outputDescription(symbols), peer: 'resource_identity' })}>${outputIcons(symbols, building ? buildingOutputLimit(building) : 5)}</span>`;
  }
  const label = change.to_label || change.to || 'New worksite';
  const readyAt = change.stalled ? null : (change.ready_at || undefined);
  const now = Date.now();
  const until = readyAt ? Date.parse(readyAt) : NaN;
  const done = Number.isFinite(until) && until <= now;
  const icons = change.building ? outputIcons(buildingOutputs(row, change.building), buildingOutputLimit(change.building))
    : outputIcons(worksiteOutputs(change.to));
  const eta = Number.isFinite(until) && !done ? `<span class="ws-build-eta" data-countdown-until="${esc(readyAt)}">${formatCountdown(until - now)}</span>` : '';
  if (!done) ensureWsBuildTicker();
  return `<span class="ws-build ${done ? 'is-done' : 'is-building'}" data-ws-build-label="${esc(label)}" data-ws-build-until="${esc(readyAt || '')}"${change.building ? ' data-ws-building' : ''}${tipAttrs(buildTip(label, readyAt, now, !!change.building))}>${icons}<span class="ws-build-mark" aria-hidden="true">${done ? TICK_SVG : CLOCK_SVG}</span>${eta}</span>`;
}

// One timer for every build mark on the board: the tooltip's countdown ticks, and at zero the red clock
// becomes the green tick without a page reload. Stops itself once no building mark is on the page.
function tick() {
  const nodes = document.querySelectorAll('.ws-build.is-building[data-ws-build-until]');
  if (!nodes.length) { clearInterval(TIMER); TIMER = null; return; }
  const now = Date.now();
  nodes.forEach((node) => {
    const readyAt = node.dataset.wsBuildUntil;
    const until = Date.parse(readyAt);
    if (!Number.isFinite(until)) return;
    const label = node.dataset.wsBuildLabel || 'New worksite';
    const tip = buildTip(label, readyAt, now, 'wsBuilding' in node.dataset);
    node.setAttribute('data-tip', tip.title);
    if (tip.body) node.setAttribute('data-tip-body', tip.body); else node.removeAttribute('data-tip-body');
    node.setAttribute('aria-label', tip.body ? `${tip.title}. ${tip.body}` : tip.title);
    const eta = node.querySelector('.ws-build-eta');
    if (until <= now) {
      node.classList.remove('is-building'); node.classList.add('is-done');
      const mark = node.querySelector('.ws-build-mark'); if (mark) mark.innerHTML = TICK_SVG;
      if (eta) eta.remove();
      return;
    }
    const text = formatCountdown(until - now);
    if (eta && eta.textContent !== text) eta.textContent = text;
  });
}

export function ensureWsBuildTicker() {
  if (TIMER !== null || typeof document === 'undefined') return;
  TIMER = setInterval(tick, 1000);
}
