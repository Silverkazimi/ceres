// ( Fill plot, ): a modal in the
// Harvest / Changes style that asks the server for the best fill of ONE plot from the account's ready assets, shows
// the proposal in full, and stages it only on Accept -- through the ordinary stage (stageForSlot), so Undo, badges
// kept plans and Changes all apply as for any other staged move. Cancel changes nothing.
import { BOARD, adoptLatestCapture, playerQueryAppend } from './board.js';
import { boardPlanningActive, boardPlanningPlan, boardPlanningStore } from './board-planning.js';
import { planningFillSettings, requestPlanningFill, placePlanningFill } from './planning-fill.js';
import { candidateDelta, signedPp } from './candidates.js';
import { renderCheckoutSurface } from './checkout.js';
import { editorGroups, editorOccupant, planningEditorRow, renderPreviewSatellite, renderPreviewTile, stagePreviewState } from './editor.js';
import { EDITION_LABEL, editionDisplayLabel, esc, formatPlotLabel, num } from './format.js';
import { initCustomSelect, selectValues } from './customSelect.js';
import { bindHorizontalDrag } from './horizontal-drag.js';
import { territoryCellHtml } from './icons.js';
import { EXPANDED_DATA_LOADED, loadPlotDetail, updateMountedRow } from './rows.js';
import { stagedStructureInput, stagedWorksitePresentation } from './staged-worksite-view.js';
import { CERES_STAGE, mutateEditorSlot, stageForSlot, stageMovePayload, stageToast } from './staging.js';
import { removeCheckoutStage } from './checkout.js';
import { pendingIncomingRefElsewhere } from './stage-plans.js';
import { holdTooltipsUntilPointerMoves, tipAttrs } from './tooltip.js';
import { applyTerrainSplinterSelection, bindTerrainAffinityOverflow, seedTerrainSplinterSelection, terrainAffinityHtml } from './terrainAffinity.js';

const X_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>';
const SWITCHES = [
  ['land_cards', 'Land cards'], ['workers', 'Workers'], ['runis', 'Runis'], ['totems', 'Totems'], ['titles', 'Titles'], ['power_cores', 'Power Cores'],
];
// the rules of the search on their own line (three aligned lines: Use / Also use / Rules).
const RULES = [
  ['keep_current', 'Keep current cards'],
  ['skip_staged', 'Skip staged cards'], // on by default
  ['one_companion', 'One Bloodline companion'],
];
// the second row -- off by default, each one a real switch.
const ALSO = [
  ['allow_cooling', 'Cooling cards', 'Cards in their land cooldown: staged red, they wait for it.'],
  ['allow_staked', 'Cards on other plots', 'Staged orange: their unstake there signs now, the stake here waits for the cooldown.'],
  ['allow_survival', 'Survival cards', 'Cards dead from Survival: staged red until they are back.'],
]; // no "Rented cards" switch -- Fill never uses rented-in cards
const M = { open: false, deedUid: null, settings: null, proposal: null, loading: false, error: null, pricingError: false, token: 0, returnFocus: null, excluded: new Map(), planning: false, planningPlan: null, planningGroup: null }; // excluded: slot key -> the move the maintainer clicked away ()

function defaults() {
  return { land_cards: true, workers: true, summoners: true, monsters: true, runis: true, totems: true, titles: true, power_cores: true, keep_current: false, skip_staged: true, one_companion: false, neutral_splinter: true, fill_all_workers: false, extra_land_cards: false, min_gain: 0, allow_cooling: false, allow_staked: false, allow_survival: false };
}
const FILL_FILTERS_KEY = 'ceres.fillPlot.filters.v1';
function editionIds() {
  return Object.keys(EDITION_LABEL).map(Number).sort((a, b) => a - b);
}

function readFillFilters() {
  const settings = { ...defaults(), min_pp: null, max_pp: null, editions: [] };
  try {
    const saved = JSON.parse(localStorage.getItem(FILL_FILTERS_KEY));
    for (const [key, fallback] of Object.entries(settings)) {
      const value = saved?.[key];
      if (typeof fallback === 'boolean' ? typeof value === 'boolean' : Number.isFinite(value) && value >= 0) {
        settings[key] = value;
      }
    }
    settings.editions = Array.isArray(saved?.editions) ? editionIds().filter(id => saved.editions.includes(id)) : [];
    if (Array.isArray(saved?.splinter_groups)) settings.splinter_groups = saved.splinter_groups;
  } catch {}
  return settings;
}

function updateFillSplinters(value, row) {
  const selected = (M.settings.splinter || '').split(',').filter(Boolean);
  applyTerrainSplinterSelection(M.settings, row, selected.includes(value)
    ? selected.filter(splinter => splinter !== value) : [...selected, value]);
  M.settings.allow_terrain_penalised = M.settings.include_terrain_penalised;
}

function saveFillFilters() {
  if (M.planning) return;
  try { localStorage.setItem(FILL_FILTERS_KEY, JSON.stringify(M.settings)); } catch {}
}

function hasOpenWorkerRefill() {
  return [...M.excluded.keys()].some(key => key.startsWith('worker|'));
}

function updateProposalFilters() {
  saveFillFilters();
  if (hasOpenWorkerRefill()) { M.refillMessage = null; render(); }
  else requestProposal();
}

function applyWorkerFilterDrafts(form) {
  const min = form.querySelector('[data-fp-pp="min_pp"]');
  const max = form.querySelector('[data-fp-pp="max_pp"]');
  if (!min.reportValidity() || !max.reportValidity()) return false;
  if (min.value !== '' && max.value !== '' && min.valueAsNumber > max.valueAsNumber) {
    max.setCustomValidity('Minimum worker PP cannot exceed maximum worker PP.');
    max.reportValidity();
    return false;
  }
  M.settings.editions = M.editionDraft.length === editionIds().length ? [] : [...M.editionDraft];
  M.editionDraft = [...M.settings.editions];
  M.settings.min_pp = min.value === '' ? null : min.valueAsNumber;
  M.settings.max_pp = max.value === '' ? null : max.valueAsNumber;
  M.ppDraft = { min_pp: min.value, max_pp: max.value };
  M.ppDirty = false;
  return true;
}

function markWorkerFiltersDirty(el) {
  M.ppDirty = true;
  const accept = el.querySelector('[data-fp="accept"]');
  if (accept) {
    accept.disabled = true;
    el.querySelector('.hm-note').textContent = hasOpenWorkerRefill()
      ? 'Choose an empty worker slot to search with these filters.' : 'Apply filters to update the proposal.';
  }
}

function overlay() {
  let el = document.getElementById('fill-plot-overlay');
  if (el) return el;
  el = document.createElement('div');
  el.id = 'fill-plot-overlay';
  el.className = 'harvest-overlay';
  el.hidden = true;
  el.innerHTML = '<div class="harvest-panel changes-panel fill-panel" role="dialog" aria-modal="true" aria-labelledby="fill-plot-title"></div>';
  el.addEventListener('click', (event) => {
    if (event.target === el) { closeFillPlotModal({ returnFocus: false }); return; }
    const slot = event.target.closest('[data-fp-slot]');
    if (slot) { toggleExcluded(slot.dataset.fpSlot); return; }
    const action = event.target.closest('[data-fp]');
    if (!action) return;
    if (action.dataset.fp === 'close') closeFillPlotModal({ returnFocus: false });
    else if (action.dataset.fp === 'splinter') {
      const row = BOARD?.plots.find(plot => plot.deed_uid === M.deedUid);
      if (!row) return;
      updateFillSplinters(action.dataset.splinter.toLowerCase(), row);
      saveFillFilters();
      requestProposal();
    }
    else if (action.dataset.fp === 'accept') acceptProposal().catch((error) => {
      M.error = error?.message || String(error);
      render();
    });
    else if (action.dataset.fp === 'retry') requestProposal();
  });
  el.addEventListener('change', (event) => {
    const editionSelect = event.target.closest('[data-fp-editions]');
    if (editionSelect) {
      M.editionDraft = selectValues(editionSelect).map(Number);
      markWorkerFiltersDirty(el);
      return;
    }
    const number = event.target.closest('[data-fp-number]');
    if (number) { M.settings[number.dataset.fpNumber] = Math.max(0, Number(number.value) || 0); updateProposalFilters(); return; }
    const box = event.target.closest('[data-fp-setting]');
    if (!box) return;
    M.settings[box.dataset.fpSetting] = box.checked;
    updateProposalFilters();
  });
  el.addEventListener('input', (event) => {
    const field = event.target.closest('[data-fp-pp]');
    if (!field) return;
    M.ppDraft[field.dataset.fpPp] = field.value;
    el.querySelector('[data-fp-pp="max_pp"]').setCustomValidity('');
    markWorkerFiltersDirty(el);
  });
  el.addEventListener('submit', (event) => {
    if (!event.target.matches('[data-fp-range]')) return;
    event.preventDefault();
    if (applyWorkerFilterDrafts(event.target)) updateProposalFilters();
  });
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && M.open) { event.preventDefault(); closeFillPlotModal(); } });
  el.addEventListener('keydown', (event) => {
    if (event.key !== 'Tab') return;
    const focusable = [...el.querySelectorAll('button:not([disabled]), input:not([disabled]), .fp-roster')];
    if (!focusable.length) return;
    const first = focusable[0]; const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });
  document.body.appendChild(el);
  bindHorizontalDrag('#fill-plot-overlay .fp-roster');
  return el;
}

export function openFillPlotModal(row, { planningGroup = null } = {}) {
  if (!row) return;
  const el = overlay();
  M.returnFocus = document.activeElement;
  M.planning = boardPlanningActive(); M.planningPlan = M.planning ? boardPlanningPlan() : null; M.planningGroup = planningGroup;
  M.open = true; M.deedUid = row.deed_uid; M.settings = M.planning ? planningFillSettings(planningGroup) : readFillFilters(); M.proposal = null; M.error = null; M.excluded = new Map();
  seedTerrainSplinterSelection(M.settings, row);
  M.settings.allow_terrain_penalised = M.settings.include_terrain_penalised;
  M.editionDraft = [...(M.settings.editions || [])];
  M.ppDraft = { min_pp: String(M.settings.min_pp ?? ''), max_pp: String(M.settings.max_pp ?? '') };
  M.ppDirty = false;
  el.hidden = false;
  render();
  el.querySelector('.harvest-x')?.focus();
  requestProposal();
  // the tiles come from the plot's own detail (workers, items); without it every tile read "Empty".
  if (!EXPANDED_DATA_LOADED.has(row.deed_uid)) {
    const deedUid = row.deed_uid;
    loadPlotDetail(row).then(() => { if (M.open && M.deedUid === deedUid) render(); }).catch(() => {});
  }
}
// focus goes back to the Fill plot button only after Escape (keyboard); after a click it would open the
// button's tooltip and leave it standing.
export function closeFillPlotModal({ returnFocus = true } = {}) {
  const el = document.getElementById('fill-plot-overlay');
  if (el) el.hidden = true;
  M.open = false; M.token += 1; M.proposal = null;
  const target = returnFocus && M.returnFocus?.isConnected ? M.returnFocus : null;
  if (target) target.focus?.(); else document.activeElement?.blur?.();
  holdTooltipsUntilPointerMoves();
}

function plannedMoves() {
  return CERES_STAGE.filter((entry) => entry.deed_uid === M.deedUid && !entry.txId && !entry._synthetic).map(stageMovePayload);
}
// every asset staged as incoming anywhere else in the browser.
function stagedElsewhereRefs() {
  return [...new Set(CERES_STAGE.filter((entry) => entry.deed_uid !== M.deedUid && !entry._synthetic && entry.action !== 'unstake' && entry.asset_ref
    && (M.settings?.skip_staged || ['totem', 'title', 'power_core'].includes(entry.group_id)))
    .map((entry) => String(entry.asset_ref)))];
}

async function requestProposal() {
  const token = ++M.token;
  const excludedAssetRefs = [...M.excluded.values()].map(move => String(move.asset_ref));
  const holdSlots = [...M.excluded.keys()].map(key => {
    const [group, index] = key.split('|');
    return { group_id: group, slot_index: Number(index) || 0 };
  });
  M.loading = true; M.error = null; M.proposal = null; M.priced = null; M.pricing = false;
  M.refilling = null; M.refillMessage = null; M.pricingError = false;
  render();
  if (M.planning) {
    try {
      const payload = await requestPlanningFill({ deedUid: M.deedUid, stamp: BOARD?.generated_at,
        plan: M.planningPlan, settings: M.settings, fetcher: fetch, excludedAssetRefs, holdSlots,
        url: playerQueryAppend(`/api/plots/${encodeURIComponent(M.deedUid)}/fill-proposal`) });
      if (token !== M.token) return;
      M.loading = false; M.proposal = payload; render();
    } catch (error) {
      if (token !== M.token) return;
      M.loading = false; M.error = error?.message || String(error); render();
    }
    return;
  }
  for (let attempt = 0; attempt < 3; attempt += 1) {
    let response; let payload;
    try {
      response = await fetch(playerQueryAppend(`/api/plots/${encodeURIComponent(M.deedUid)}/fill-proposal`), {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ capture_generated_at: BOARD?.generated_at || null, settings: M.settings, planned_moves: plannedMoves(), ...stagedStructureInput(M.deedUid),
          excluded_asset_refs: excludedAssetRefs, reserved_asset_refs: stagedElsewhereRefs(), hold_slots: holdSlots }),
      });
      payload = await response.json().catch(() => ({}));
    } catch (error) {
      if (token !== M.token) return;
      M.loading = false; M.error = 'The proposal request did not answer.'; render(); return;
    }
    if (token !== M.token) return;
    if (response.status === 409 && payload?.detail?.code === 'capture_superseded') { await adoptLatestCapture(); continue; } // idiom
    if (!response.ok) {
      const detail = payload?.detail;
      M.loading = false; M.error = typeof detail === 'string' ? detail : detail?.message || `The server refused the request (HTTP ${response.status}).`;
      render(); return;
    }
    M.loading = false; M.proposal = payload; render(); return;
  }
  if (token === M.token) { M.loading = false; M.error = 'The board kept changing; try again.'; render(); }
}

// A proposed item from the server carries no rarity; a totem's is its name ("Rare Totem"), which the totem art needs.
function candidateAsset(candidate, groupId) {
  const c = { ...(candidate || {}) };
  if (groupId === 'totem' && !c.rarity) c.rarity = String(c.name || '').split(' ')[0].toLowerCase();
  return c;
}
// Base PP with the terrain bonus already added, as a badge under the tile (the plot view's own style).
// the after-cap figure, like the plot view -- a card clipped by the plot's Base PP cap shows its clipped
// figure in red and says so.
function basePpBadge(asset, afterCapByRef = {}) {
  if (!asset) return '<span class="editor-base-pp-cell" aria-hidden="true"></span>';
  const base = Number(asset.base_pp);
  const terrain = Number(asset.terrain_boost) || 0;
  if (!Number.isFinite(base)) return '<span class="editor-base-pp-cell" aria-hidden="true"></span>';
  const afterCap = Number(afterCapByRef[String(asset.asset_ref)] ?? asset.base_pp_after_cap);
  const clipped = Number.isFinite(afterCap) && afterCap < base - 1e-6;
  const counted = clipped ? afterCap : base;
  const value = counted * (1 + terrain);
  const terrainText = terrain ? `${terrain > 0 ? '+' : '−'}${Math.round(Math.abs(terrain) * 100)}% terrain` : 'no terrain bonus';
  const tip = tipAttrs({ title: 'Boostable PP', body: `${num(base)} Base PP · ${terrainText}${clipped ? ` · the plot's cap takes ${num(base - afterCap)}` : ''}. What this plot's boosts multiply.` });
  const cls = clipped ? ' is-cap-clipped' : terrain > 0 ? ' is-terrain-bonus' : terrain < 0 ? ' is-terrain-penalised' : '';
  return `<span class="editor-base-pp-cell is-filled${cls}"${tip}><b>${esc(num(value))}</b></span>`;
}

// Reprice the remaining proposal without searching. A second click on a worker slot starts a search for that slot only.
function toggleExcluded(key) {
  if (M.refilling) return;
  M.refillMessage = null;
  if (key.startsWith('worker|') && M.excluded.has(key)) {
    refillWorkerSlot(key);
    return;
  }
  if (M.excluded.has(key)) M.excluded.delete(key);
  else {
    const move = (M.proposal?.moves || []).find((item) => `${item.group_id}|${item.group_id === 'worker' ? item.slot_index : 0}` === key);
    if (!move) return;
    M.excluded.set(key, move);
  }
  repriceRemaining();
}
function keptMoves() {
  return (M.proposal?.moves || []).filter((move) => !M.excluded.has(`${move.group_id}|${move.group_id === 'worker' ? move.slot_index : 0}`));
}

function proposalContext() {
  return M.planning ? { planning_placements: M.planningPlan.placements,
    planning_structure: M.planningPlan.structures?.[String(M.deedUid)] || null } : stagedStructureInput(M.deedUid);
}

async function refillWorkerSlot(key) {
  if (BOARD?.generated_at !== M.proposal?.generated_at) {
    M.refillMessage = 'The board changed. Reopen Fill Plot to get a current proposal.';
    render();
    return;
  }
  const form = overlay().querySelector('[data-fp-range]');
  if (!applyWorkerFilterDrafts(form)) return;
  saveFillFilters();
  const token = ++M.token;
  const slot = Number(key.split('|')[1]);
  M.refilling = key;
  M.pricing = false;
  render();
  const fixedMoves = keptMoves().map(({ group_id, slot_index, action, asset_ref, evict_asset_ref }) =>
    ({ group_id, slot_index, action, asset_ref, evict_asset_ref }));
  try {
    const response = await fetch(playerQueryAppend(`/api/plots/${encodeURIComponent(M.deedUid)}/fill-proposal`), {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ capture_generated_at: M.proposal.generated_at, settings: M.settings,
        planned_moves: M.planning ? [] : plannedMoves(), ...proposalContext(), refill_slot: slot, fixed_moves: fixedMoves,
        excluded_asset_refs: [...M.excluded.values()].map(move => String(move.asset_ref)), reserved_asset_refs: stagedElsewhereRefs(),
      }),
    });
    const payload = await response.json().catch(() => ({}));
    if (token !== M.token) return;
    if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : 'The slot search could not finish.');
    const move = payload.moves?.find(item => item.group_id === 'worker' && item.slot_index === slot);
    if (move) {
      M.proposal.moves = M.proposal.moves.filter(item => item.group_id !== 'worker' || item.slot_index !== slot).concat(move);
      M.excluded.delete(key);
    }
    M.refillMessage = move ? `Worker slot ${slot + 1} updated.` : `No eligible card found for worker slot ${slot + 1}.`;
  } catch (error) {
    if (token === M.token) M.refillMessage = error.message || 'The slot search could not finish.';
  } finally {
    if (token === M.token) {
      M.refilling = null;
      await repriceRemaining();
    }
  }
}

async function repriceRemaining() {
  const token = ++M.token;
  M.pricing = true; M.pricingError = false; render();
  const moves = keptMoves().map((move) => ({ group_id: move.group_id, slot_index: move.slot_index, action: move.action, asset_ref: move.asset_ref, evict_asset_ref: move.evict_asset_ref || null,
    base_pp: (move.candidate || {}).base_pp ?? null, splinter: (move.candidate || {}).splinter ?? null,
    source_deed_uid: (move.candidate || {}).source_deed_uid ?? null, name: move.name || (move.candidate || {}).name || null }));
  try {
    const response = await fetch(playerQueryAppend(`/api/plots/${encodeURIComponent(M.deedUid)}/fill-proposal`), {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ capture_generated_at: BOARD?.generated_at || null, settings: M.settings, planned_moves: M.planning ? [] : plannedMoves(), price_moves: moves,
        ...proposalContext() }),
    });
    const payload = await response.json().catch(() => ({}));
    if (token !== M.token) return;
    if (response.ok) M.priced = payload;
    else M.pricingError = true;
  } catch {
    if (token === M.token) M.pricingError = true;
  }
  if (token === M.token) { M.pricing = false; render(); }
}

function plotBadge(row) {
  const { cls } = territoryCellHtml(row?.territory, row?.deed_uid);
  return `<span class="ch-plot-badge ${cls}" style="cursor:default">${esc(formatPlotLabel(row?.plot || M.deedUid))}</span>`;
}
function ppClass(value) { return Number.isFinite(value) ? (value > 0 ? ' is-up' : value < 0 ? ' is-down' : '') : ''; }
function whereText(move) {
  const where = String(move.group_id).replace('_', ' ');
  return move.group_id === 'worker' ? `${where} slot ${Number(move.slot_index) + 1}` : where;
}

// the proposal as the plot's own tile row -- workers in a row, the items small at the side; proposed tiles
// pulse green like a staged change, everything else stays as it is on the board.
function movesHtml(row, proposal) {
  const groups = editorGroups(row);
  const byKey = new Map(proposal.moves.map((move) => [`${move.group_id}|${move.group_id === 'worker' ? move.slot_index : 0}`, move]));
  // the highlight is the card's stage state (green / orange / red), from the same server cooldown the board reads.
  const stateOf = (move) => (move ? stagePreviewState((move.candidate || {}).cooldown, (move.candidate || {}).source_deed_uid || null) : false);
  const occupantAt = (group, index) => {
    const key = `${group.id}|${index}`;
    const excluded = M.excluded.get(key) || null;
    const move = byKey.get(key) || null;
    const shown = move || excluded;
    const occupant = excluded && group.id === 'worker' ? null
      : shown ? editorOccupant(candidateAsset(shown.candidate, group.id), group.id) : group.slots[index] || null;
    return { move, excluded, occupant };
  };
  // The slot wrapper handles the click without invoking a plot-editor tile action.
  const clickable = (html, key, excluded) => `<span class="fp-slot${excluded && !key.startsWith('worker|') ? ' is-fp-excluded' : ''}" data-fp-slot="${esc(key)}" role="button" tabindex="0"${tipAttrs(excluded ? key.startsWith('worker|') ? { title: 'Refill worker slot', body: 'Search this slot using the current filters. The other choices stay in place.' } : { title: 'Left out', body: 'Click to put it back into the proposal.' } : { title: 'Proposed', body: 'Click to leave it out.' })}>${html}</span>`;
  const tile = (group, index) => {
    const { move, excluded, occupant } = occupantAt(group, index);
    const html = renderPreviewTile(group, occupant, { highlight: excluded ? false : stateOf(move), tip: !(move || excluded),
      ...(excluded && group.id === 'worker' ? { emptyLabel: M.refilling === `${group.id}|${index}` ? 'Searching…' : 'Find worker' } : {}) });
    if (!move && !excluded) return html;
    const label = excluded ? `Find worker for slot ${index + 1}` : `Leave ${move.name || 'worker'} out of slot ${index + 1}`;
    return `<span class="fp-worker-choice">${html}<button type="button" class="fp-worker-action" data-fp-slot="worker|${index}"
      aria-label="${esc(label)}"${tipAttrs({ title: label })}>${excluded ? '' : '<span aria-hidden="true">×</span>'}</button></span>`;
  };
  const workers = groups.find((group) => group.id === 'worker');
  const capacity = Math.max(workers?.capacity || 0, proposal.worker_capacity || 0);
  const workerTiles = Array.from({ length: capacity }, (_, index) => tile(workers, index)).join('');
  const ppBadges = Array.from({ length: capacity }, (_, index) => { const at = occupantAt(workers, index); return basePpBadge(at.excluded ? null : at.occupant, proposal.after_cap || {}); }).join('');
  // the item tiles are the plot view's own -- size, style, captions, the divider, the Power slot with its
  // satellite -- and their badges say what the plot view's say (a Runi's Base PP, an item's boost).
  const badge = (figure, tip) => figure
    ? `<span class="editor-base-pp-cell is-filled"${tipAttrs(tip)}><b>${esc(figure)}</b></span>`
    : '<span class="editor-base-pp-cell" aria-hidden="true"></span>';
  const pct = (value) => (Number.isFinite(Number(value)) ? `+${num(Number(value) * 100)}%` : '');
  const runi = groups.find((item) => item.id === 'runi');
  const core = groups.find((item) => item.id === 'power_core');
  const runiAt = runi ? occupantAt(runi, 0) : { move: null, occupant: null };
  const coreAt = core ? occupantAt(core, 0) : { move: null, occupant: null };
  // an empty item tile says when the account has none of that asset to stake.
  const avail = proposal.item_available || {};
  const emptyLabelFor = (id, label, fallback) => (avail[id] === 0 ? `${label} unavailable` : fallback);
  // the plot view's own rule -- the Runi is the large tile with the Power Core as its satellite; with no Runi
  // (live or proposed) the Power Core takes the large tile and the Runi slot becomes the satellite.
  const runiLarge = Boolean(runiAt.occupant) || !coreAt.occupant;
  const large = runiLarge ? { group: runi, at: runiAt, key: 'runi|0', label: emptyLabelFor('runi', 'Runi', 'Power slot · Add Runi') } : { group: core, at: coreAt, key: 'power_core|0', label: emptyLabelFor('power_core', 'Power Core', 'Power slot · Add Power Core') };
  const sat = runiLarge ? { group: core, at: coreAt, key: 'power_core|0', unavailable: avail.power_core === 0 } : { group: runi, at: runiAt, key: 'runi|0', unavailable: avail.runi === 0 };
  const largeHtml = renderPreviewTile(large.group, large.at.occupant, { highlight: large.at.excluded ? false : stateOf(large.at.move), emptyLabel: large.label, tip: !(large.at.move || large.at.excluded) });
  const satHtml = !runiLarge && !sat.at.occupant ? '' : renderPreviewSatellite(sat.group, sat.at.occupant, { highlight: sat.at.excluded ? false : stateOf(sat.at.move), unavailable: sat.unavailable, tip: !(sat.at.move || sat.at.excluded) }); // no empty Runi bubble over a Power Core
  const powerTile = `<section class="slot-power" aria-label="Power slot"><div class="slot-power-stage"><div class="slot-power-large">${large.at.move || large.at.excluded ? clickable(largeHtml, large.key, Boolean(large.at.excluded)) : largeHtml}</div>${sat.at.move || sat.at.excluded ? clickable(satHtml, sat.key, Boolean(sat.at.excluded)) : satHtml}</div></section>`;
  const powerBadge = runiAt.occupant && Number.isFinite(Number(runiAt.occupant.base_pp))
    ? badge(num(Number(runiAt.occupant.base_pp)), { title: `Runi Base PP ${num(Number(runiAt.occupant.base_pp))}`, body: 'Counts on top of the plot cap.' })
    : badge('', null);
  const itemTile = (id) => {
    const group = groups.find((item) => item.id === id);
    if (!group) return { tile: '', badge: '' };
    const { move, excluded, occupant } = occupantAt(group, 0);
    const boost = occupant && !excluded ? pct(occupant.boost) : '';
    const scope = id === 'title' ? 'every worker' : 'this plot';
    const html = renderPreviewTile(group, occupant, { highlight: excluded ? false : stateOf(move), emptyLabel: emptyLabelFor(id, group.label, 'Empty'), tip: !(move || excluded) });
    return { tile: move || excluded ? clickable(html, `${id}|0`, Boolean(excluded)) : html,
      badge: badge(boost, occupant ? { title: occupant.name, body: `${boost} production for ${scope}` } : null) };
  };
  const totem = itemTile('totem'); const title = itemTile('title');
  const itemTiles = `${powerTile}${totem.tile}${title.tile}`;
  const itemBadges = `${powerBadge}${totem.badge}${title.badge}`;
  const empty = !proposal.moves.length
    ? `<p class="hm-dim">Nothing to change. ${proposal.empty_slots_left ? 'No ready card would raise this plot\'s Total PP with the current switches.' : 'This plot is already as full as your ready cards allow.'}</p>` : '';
  const worksitePrompt = proposal.worksite_prompt ? `<p class="hm-dim">${esc(proposal.worksite_prompt)}</p>` : '';
  return `<div class="hm-card"><div class="fp-roster" role="region" aria-label="Proposed worker and item slots" tabindex="0"><div class="fp-tiles slot-grid">${workerTiles}<span class="slot-grid-divider" aria-hidden="true"></span>${itemTiles}</div>`
    + `<div class="fp-badge-row editor-base-pp-row" aria-label="Per-card Boostable PP">${ppBadges}<span class="editor-base-pp-divider" aria-hidden="true"></span>${itemBadges}</div></div>${worksitePrompt}${empty}</div>`;
}

function render() {
  const el = document.getElementById('fill-plot-overlay');
  if (!el || !M.open) return;
  const panel = el.querySelector('.fill-panel');
  const liveRow = BOARD?.plots.find((plot) => plot.deed_uid === M.deedUid);
  const row = M.planning && liveRow && M.planningPlan ? planningEditorRow(liveRow, M.planningPlan) : liveRow;
  const stage = M.planning ? null : stagedWorksitePresentation(row);
  const stagedBuilding = !M.planning && stagedStructureInput(M.deedUid).staged_building ? stage?.building : null;
  const building = stagedBuilding || row?.building;
  const sub = [row?.terrain, stage?.label || row?.worksite_type].filter(Boolean).map(esc).join(' · ');
  const active = document.activeElement;
  const focusAttribute = ['data-fp-setting', 'data-fp-number', 'data-fp-pp', 'data-fp-apply', 'data-splinter', 'data-fp-slot'].find((name) => active?.hasAttribute(name));
  // everything on one row -- the switches, then the not-yet-available ones; the explanations are tooltips.
  const tips = { keep_current: { title: 'Keep current cards', body: 'On: fill empty slots only. Off: replace workers outside your filters when a match is available, even if this plot loses PP. Valid Foremen and bloodline pairs stay in place.' },
    one_companion: { title: 'One Bloodline companion', body: 'Use your filters to find one match for an unpaired worker with Toil and Kin. Fill the other slots as usual.' },
    summoners: { title: 'Summoners', body: 'Include summoner cards when proposing workers.' },
    monsters: { title: 'Monsters', body: 'Include monster cards when proposing workers.' },
    fill_all_workers: { title: 'Fill all worker slots', body: 'Keep seated workers and fill every open slot possible. Use low base PP cards to reach the foreman and building cap.' },
    extra_land_cards: { title: 'Allow extra land cards', body: 'Allow more than one land-ability card on this building. Only one card is the foreman.' },
    skip_staged: { title: 'Skip staged cards', body: 'A card already staged for any plot (in Changes) is not proposed.' } };
  if (building) tips.land_cards = { title: 'Foreman', body: 'Allow a land-ability card to fill the foreman role.' };
  const switch_ = ([key, label]) => `<label class="hm-check"${tipAttrs(tips[key] || { title: label, body: 'Off: no card of this kind in the proposal; one already on the plot may be replaced.' })}><input type="checkbox" data-fp-setting="${key}"${M.settings[key] ? ' checked' : ''}> ${esc(label)}</label>`;
  const switches = SWITCHES.map(([key, label]) => switch_([key, building && key === 'land_cards' ? 'Foreman' : label])).join('');
  const rules = RULES.filter(([key]) => !M.planning || !['skip_staged', 'one_companion'].includes(key)).map(switch_).join('');
  const also = ALSO.filter(([key]) => !M.planning || key !== 'allow_staked').map(([key, label, body]) => `<label class="hm-check"${tipAttrs({ title: label, body })}><input type="checkbox" data-fp-setting="${key}"${M.settings[key] ? ' checked' : ''}> ${esc(label)}</label>`).join('');
  // the minimum gain a slot must bring (PP) -- below it the slot is left as it is.
  const minGain = `<label class="hm-check fp-min"${tipAttrs({ title: 'Min gain (PP)', body: 'A slot is only changed when it gains at least this much Total PP.' })}>Min gain <input type="number" min="0" step="1000" data-fp-number="min_gain" value="${esc(String(M.settings.min_gain || 0))}"></label>`;
  const affinity = M.planningGroup && M.planningGroup !== 'worker' ? '' : `<span class="fp-splinters">${terrainAffinityHtml(row, 'fill', M.settings.splinter)}</span>`;
  const settingsRow = (label, controls) => `<span class="hm-lbl">${label}</span><div class="hm-checks fp-row">${controls}</div>`;
  const settingsCard = `<div class="hm-card fp-settings">${settingsRow('Use', switches)}${settingsRow('Also use', also)}${settingsRow('Rules', rules + minGain + affinity)}</div>`;
  const buildingRules = building
    ? switch_(['fill_all_workers', 'Fill all worker slots']) + switch_(['extra_land_cards', 'Allow extra land cards']) : '';
  const ppRange = M.planningGroup && M.planningGroup !== 'worker' ? '' : `<form class="hm-card fp-filter-form" data-fp-range aria-label="Worker filters">
    <span class="hm-lbl">Card type</span>
    <div class="hm-checks">
      ${switch_(['summoners', 'Summoners'])}${switch_(['monsters', 'Monsters'])}
      <select multiple data-fp-editions aria-label="Edition filter">
        <option value="">All editions</option>
        ${editionIds().map(id => `<option value="${id}"${M.editionDraft.includes(id) ? ' selected' : ''}>${esc(editionDisplayLabel(id))}</option>`).join('')}
      </select>
    </div>
    <span class="hm-lbl">Worker base PP</span>
    <div class="hm-checks">
      <label class="hm-check fp-min">Min <input type="number" min="0" step="any" placeholder="Any" data-fp-pp="min_pp" value="${esc(M.ppDraft.min_pp)}"></label>
      <label class="hm-check fp-min">Max <input type="number" min="0" step="any" placeholder="Any" data-fp-pp="max_pp" value="${esc(M.ppDraft.max_pp)}"></label>
      ${buildingRules}
    </div>
    <button type="submit" class="ceres-btn ceres-btn--secondary" data-control-density="compact" data-fp-apply>Apply filters</button>
  </form>`;
  let body;
  let note = '';
  let accept = '';
  if (M.loading) {
    body = '<div class="hm-card" aria-busy="true"><p class="hm-dim"><span class="spinner" aria-hidden="true"></span> Searching your ready cards and items…</p></div>';
    note = 'Searching…';
  } else if (M.error) {
    body = `<div class="hm-card"><p class="hm-dim">${esc(M.error)} <button type="button" class="hm-btn is-ghost ch-btn ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-fp="retry">Try again</button></p></div>`;
    note = 'No proposal.';
  } else if (M.proposal) {
    const p = { ...M.proposal, ...(M.priced || {}) }; // figures of the kept set when something is left out
    // the plot's figures after the proposal -- Base PP, Boostable PP, Total PP -- and the gain.
    const figure = (label, value, tip, cls = '') => `<div${tipAttrs(tip)}><span class="hm-lbl">${esc(label)}</span><b class="${cls}">${esc(Number.isFinite(value) ? num(value) : '—')}</b></div>`;
    // the four figures as one strip at the top of the tiles card; the search note goes to the footer.
    // Base PP is always shown against the plot's cap -- at the cap is the goal, over it is a loss and reads red.
    const cap = Number(p.base_cap) || 100000;
    const over = Number.isFinite(p.base_after) && p.base_after > cap + 1e-6;
    const atCap = !over && Number.isFinite(p.base_after) && Math.abs(p.base_after - cap) < 1e-6;
    const capBody = over ? `Over the cap by ${num(p.base_after - cap)}: that much Base PP counts for nothing.` : atCap ? 'Exactly at the plot\'s Base PP cap — the most that can count.' : `${num(cap - p.base_after)} still fits under the plot\'s Base PP cap.`;
    // what the plots a card is taken from would lose, each priced as one removal by the server, and the net.
    const donors = M.planning ? [] : (p.donors || []).filter((d) => d.names?.length);
    const donorLoss = donors.reduce((sum, d) => sum + (d.known ? Number(d.harvest_pp_delta) || 0 : 0), 0);
    const unknownDonor = donors.some((d) => !d.known);
    const donorBadge = (d) => { const drow = BOARD?.plots.find((plot) => plot.deed_uid === d.deed_uid); const { cls } = territoryCellHtml(drow?.territory, d.deed_uid); return `<span class="ch-plot-badge ${cls}" style="cursor:default">${esc(formatPlotLabel(drow?.plot || d.plot || d.deed_uid))}</span>`; };
    const donorsHtml = donors.length
      ? `<div class="fp-donors"><span class="hm-lbl">Other plots lose</span>${donors.map((d) => `<span class="fp-donor">${donorBadge(d)} <b class="ch-status is-down">${esc(d.known ? signedPp(d.harvest_pp_delta) : '—')} PP</b> <small class="hm-dim">${esc(d.names.join(', '))}</small></span>`).join('')}`
        + `<span class="fp-donor fp-net"><span class="hm-lbl">Net across plots</span><b class="ch-status${ppClass(p.gain + donorLoss)}">${esc(unknownDonor ? '—' : signedPp(p.gain + donorLoss))} PP</b></span></div>` : '';
    const building = p.building_fill;
    const totals = building ? `<div class="fp-totals">`
      + `<div><span class="hm-lbl">Worker slots</span><b>${building.slots_filled}/${building.slots_total}</b></div>`
      + `<div><span class="hm-lbl">Base PP counted</span><b>${esc(num(building.base_pp_used))}</b><small class="hm-dim">of ${esc(num(p.base_cap))} cap</small></div>`
      + `<div><span class="hm-lbl">Roster base PP</span><b>${esc(num(p.base_after))}</b></div>`
      + (building.foreman
        ? `<div><span class="hm-lbl">Foreman</span><b>${esc(building.foreman)}</b></div>`
        : '<div class="building-foreman-required" role="status">Foreman required for production</div>')
      + `</div>${donorsHtml}`
      : `<div class="fp-totals">`
      + `<div${tipAttrs({ title: 'Base PP against the cap', body: capBody })}><span class="hm-lbl">Base PP</span><b class="${over ? 'ch-status is-down' : ''}">${esc(num(p.base_after))}</b><small class="hm-dim">of ${esc(num(cap))} cap</small></div>`
      + figure('Boostable PP', p.boostable_after, { title: 'Boostable PP', body: 'What the boosts multiply: Base PP after the cap, then the terrain bonus. Terrain is applied after the cap, so this can stand above it.' })
      + figure('Total PP', p.proposed_total, { title: 'Total PP', body: `After the proposal · now ${num(p.planned_total)}${p.planned_total !== p.current_total ? ' with your staged changes' : ''}.` })
      + `<div><span class="hm-lbl">Gain</span><b class="ch-status${ppClass(p.gain)}">${esc(signedPp(p.gain))} PP</b></div></div>${donorsHtml}`;
    body = movesHtml(row, p).replace('<div class="hm-card">', `<div class="hm-card fp-result">${totals}`);
    const n = keptMoves().length;
    const left = M.excluded.size ? ` · ${M.excluded.size} left out` : '';
    const emptyReason = building ? ' with the eligible workers available'
      : p.cap_reached ? ' (Base PP cap reached)'
      : M.settings.min_pp != null || M.settings.max_pp != null ? ' with the selected PP range'
      : Number.isFinite(p.cap_room) ? ` (only ${num(p.cap_room)} Base PP left under the cap)` : '';
    const search = `Best found from ${num(p.search.pool_seen)} ready candidates${p.empty_slots_left ? ` · ${p.empty_slots_left} slot${p.empty_slots_left === 1 ? ' stays' : 's stay'} empty${emptyReason}` : ''}.`;
    note = M.refilling ? 'Searching one worker slot…' : M.pricing ? 'Re-pricing…'
      : M.pricingError ? 'Could not update the totals. Refresh the proposal to continue.'
      : M.refillMessage || (hasOpenWorkerRefill() ? 'Choose an empty worker slot to search with these filters.'
        : M.ppDirty ? 'Apply filters to update the proposal.' : n ? `${n} change${n === 1 ? '' : 's'} ${M.planning ? 'saved to this setup on Accept' : 'staged on Accept, not signed'}${left} · ${search}` : `Nothing to accept${left} · ${search}`);
    accept = M.pricingError ? '<button type="button" class="hm-btn ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-fp="retry">Refresh proposal</button>'
      : `<button type="button" class="hm-btn is-primary ceres-btn ceres-btn--primary" data-control-density="comfortable" data-fp="accept"${n && !M.refilling && !M.pricing && !M.ppDirty ? '' : ' disabled'}>Accept ${n ? `${n} change${n === 1 ? '' : 's'}` : ''}</button>`;
  } else body = '';
  const scroll = panel.querySelector('.hm-body')?.scrollTop || 0;
  const rosterScroll = panel.querySelector('.fp-roster')?.scrollLeft || 0;
  const editionWasOpen = panel.querySelector('.csel-wrap:has([data-fp-editions]) > [aria-expanded="true"]') !== null;
  panel.querySelectorAll('.terrain-affinity-viewport').forEach(node => node._terrainAffinityCleanup?.());
  panel.innerHTML = `<header class="hm-headr"><div><h2 id="fill-plot-title">Fill plot ${plotBadge(row)}</h2><p>${sub}</p></div><button type="button" class="harvest-x ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-control-mode="icon" data-fp="close" aria-label="Close">${X_ICON}</button></header>`
    + `<div class="hm-body">${settingsCard}${ppRange}${body}</div>`
    + `<footer class="hm-foot"><span class="hm-note" role="status">${esc(note)}</span><span class="hm-btns"><button type="button" class="hm-btn is-ghost ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-fp="close">Cancel</button>${accept}</span></footer>`;
  if (M.refilling) panel.querySelectorAll('.fp-settings, [data-fp-range]').forEach(control => { control.inert = true; });
  initCustomSelect(panel.querySelector('[data-fp-editions]'), { ariaLabel: 'Edition filter', emptyLabel: 'All editions', pluralNoun: 'editions' });
  bindTerrainAffinityOverflow(panel);
  if (editionWasOpen) panel.querySelector('.csel-wrap:has([data-fp-editions]) > .csel-trigger')?.click();
  const newBody = panel.querySelector('.hm-body');
  if (newBody) newBody.scrollTop = scroll;
  const roster = panel.querySelector('.fp-roster');
  if (roster) roster.scrollLeft = rosterScroll;
  if (focusAttribute) panel.querySelector(`[${focusAttribute}="${active.getAttribute(focusAttribute)}"]`)?.focus();
}

// Accept: stage every proposed move through the ordinary stage, exactly as the picker does for one card.
async function acceptProposal() {
  const proposal = M.proposal;
  const row = BOARD?.plots.find((plot) => plot.deed_uid === M.deedUid);
  const kept = keptMoves();
  if (!proposal || !row || !kept.length || M.ppDirty || M.pricing || M.pricingError || M.refilling) return;
  if (M.planning) {
    try {
      const placed = await placePlanningFill({ moves: kept, plan: M.planningPlan, currentPlan: boardPlanningPlan,
        store: boardPlanningStore(), stamp: proposal.generated_at, currentStamp: () => BOARD?.generated_at });
      closeFillPlotModal({ returnFocus: false });
      updateMountedRow(row.deed_uid);
      stageToast(placed ? `Planned ${placed} card${placed === 1 ? '' : 's'} on plot ${formatPlotLabel(row.plot)}.` : 'No eligible card fits this setup.');
    } catch (error) { M.error = error?.message || String(error); render(); }
    return;
  }
  if (BOARD?.generated_at !== proposal.generated_at) { M.error = 'The board changed since this proposal; it was refreshed.'; requestProposal(); return; }
  // (plan phase 3): a card already staged for another plot is MOVED here -- its old staged entry is undone
  // first (that plot's tile comes back), so the card is never staged twice.
  for (const move of kept) {
    if (['totem', 'title', 'power_core'].includes(move.group_id)
      && (CERES_STAGE.some((entry) => entry.deed_uid !== row.deed_uid && entry.action !== 'unstake' && String(entry.asset_ref) === String(move.asset_ref))
        || pendingIncomingRefElsewhere(move.asset_ref, row.deed_uid, move.group_id, move.slot_index))) {
      // no manual step -- a new proposal picks a free copy of that tier
      M.error = 'An item in this proposal is already staged on another plot. A new proposal with a free copy is on its way.';
      requestProposal(); return;
    }
    const elsewhere = CERES_STAGE.find((entry) => entry.deed_uid !== row.deed_uid && !entry._synthetic && !entry.txId
      && entry.action !== 'unstake' && String(entry.asset_ref) === String(move.asset_ref));
    if (elsewhere) {
      await removeCheckoutStage(elsewhere);
      if (CERES_STAGE.includes(elsewhere)) { M.error = 'A staged card could not be moved from its earlier plot. Try again.'; render(); return; }
    }
  }
  let staged = 0;
  kept.forEach((move) => {
    const group = editorGroups(row).find((item) => item.id === move.group_id);
    if (!group) return;
    const candidate = candidateAsset(move.candidate, group.id);
    const incoming = editorOccupant(candidate, group.id);
    const outgoing = group.slots[move.slot_index] || null;
    const action = outgoing ? 'replace' : 'stake';
    if (stageForSlot(row.deed_uid, group.id, move.slot_index, action, incoming.asset_ref, candidateDelta(candidate, { groupId: group.id, row }), outgoing?.asset_ref || null, incoming.name,
      candidate.source_deed_uid || null, candidate.base_pp_delta, candidate.cooldown, { ...incoming, plot_impact: candidate.plot_impact }) === false) return;
    mutateEditorSlot(row, group, move.slot_index, incoming);
    staged += 1;
  });
  updateMountedRow(row.deed_uid);
  renderCheckoutSurface();
  closeFillPlotModal({ returnFocus: false });
  stageToast(`Staged ${staged} change${staged === 1 ? '' : 's'} on plot ${formatPlotLabel(row.plot)} — review and sign them in Changes.`);
}
