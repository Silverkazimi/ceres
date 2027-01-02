import { mayStage } from './staging-login.js';
import { AWAY_TEXT, onChanges, reviewed, reviewedAs, stagedInReview, stagingBlocked, waitsForLogin } from './changes-store.js';
import { resourceFieldMap } from './resources.js';
import { initCustomSelect, syncCustomSelect } from './customSelect.js';
import { BALANCES_CHANGED, balancesChanged } from './balances-bus.js';
import { COMMIT_ICON, RETURN_ICON } from './button-icons.js';
import { outcomeHtml, stepScreenStyles } from './step-screen.js';
import { checkClockHtml, walletAsk, walletClockHtml, walletGateLabelHtml, walletSignLabelHtml, walletKind, walletReady, walletName, walletControlsHtml } from './wallet.js';
import { retryBackgroundLayers, worksiteTileArtPath, buildingArtPath } from './art.js';
import { prepareSigningBatch, requestBroadcastThroughGate, requestSignatureThroughGate } from './broadcast-gate.js';
import { confirmAction, confirmationState, registerReview } from './shared-confirmer.js';
import { BOARD, BOARD_GENERATION, CURRENT_PLAYER, catalogNotice, noticeMessage, playerQueryAppend, renderNotices } from './board.js';
import { buildingLevelLabel, esc, fmtSpsPerPp, formatPlotLabel, humanizeInstant, num, regionLabel } from './format.js';
import { refreshPlotHarvest, serverNowMs, workOrderIconHtml } from './harvest-state.js';
import { buildingOrderForm, openMaterialsPlan, readOrderPlans, rememberBuildingOrderForm, rememberWorkOrder, removeOrderPlan, replaceStagedOrder, saveOrderPlan, stagedOrderSubmission, stagedWorkOrderRoute, updateStagedOrderSubmission } from './order-plans.js';
import { minimumNetFor, orderCosts, orderYield } from './order-cost.js';
import { forgetWorkOrderQueue, invalidateWorkOrderQueues, refreshWorkOrderQueue, workOrderProgress, workOrderQueue } from './work-order-queue.js';
import { decorateResourceMentions, resourceIconHtml, territoryCellHtml, territorySlug, tooltipIconPath } from './icons.js';
import { operationSignButtonHtml, renderOperationReview, setConfirmationBannerState } from './operations.js';
import { handleSlotEditorClick } from './picker-actions.js';
import { renderCheckoutSurface } from './checkout.js';
import { stepChangesItem, verdictChangesItem } from './changes-run-state.js';
import { plotPoweredAfterStage, stagedWorkersForPlot } from './hazard.js';
import { refreshBoardTotals, updateMountedRow } from './rows.js';
import { applyStageToRow, reconcileCapPrediction, stageToast, stagedWorksiteBuild, stageWorksiteBuild, stagedEntriesForRow, stagePricedRemovals } from './staging.js';
import { editorGroups } from './editor.js';
import { loadSpsRate, spsRateNow } from './sps-rate.js';
import { ASSET_BASE, S } from './state.js';
import { clearBuildingPick, clearPlanningBuildingPreview, previewBuildingPick, previewPlanningBuildingPick, buildingFactsHtml, buildingConstructionHtml, BLUEPRINT_SYMBOL, buildingItemLabel, buildingOrderOptionLabel, buildingOutputSymbols, buildingRecipeSymbol, buildingPreview, planningBuildingPreview, plannedBuilding, buildingMakesHtml, worksiteProducesHtml, worksiteGroupsHtml, specializationHtml, specializationSummaryHtml } from './building-preview.js';
import { buildingDecFundingHtml, buildingDecShortfallMessage, buildingMaterialFundingHtml, foremanFit, strongestBuildingForeman } from './building-preview.js';
import { CURRENT_ROWS } from './table.js';
import { boardPlanningActive, boardPlanningPlan, boardPlanningStore } from './board-planning.js';
import { tipAttrs, tipIcon } from './tooltip.js';

// (v0.9.352): the worksite modal is a house modal -- `.harvest-overlay` > `.harvest-panel`
// (the Changes/Fill pattern): a header with the plot badge, a scrolling body of `.hm-card`s (the
// tiles, then ONE "Signing" card with the compact operation review), and a fixed footer whose note
// carries the state and whose primary button signs. Picking a tile builds the preview at once (one
// step, like the Changes modal). Signing closes the modal the moment Keychain accepts and the
// transaction pill reports from there (/). The keyboard contract is unchanged: Escape
// closes, Tab wraps within the panel, focus returns to the trigger on close. Broadcasts go through
// `requestBroadcastThroughGate` resolves after submission; Keychain signatures are queued separately.
let WORKSITE_MODAL_RETURN_FOCUS = null;
let returnFromPlanQueue = null;
// The currently-selected (non-current) tile's target, or null -- reset on every open.
export let WORKSITE_MODAL_SELECTED = null;
let WORKSITE_MODAL_TC = false; // the "build instantly" opt-in; reset on every open, never sticky
let WORKSITE_PREVIEW_TOKEN = 0; // a preview answer for an older pick, opt-in or session is dropped
let BUILDING_ACTION_REVIEW = null;
let BUILDING_REVIEW_TOKEN = 0;
let worksiteOpenId = 0;
// One title verb per body state (R-23 §3.7).
const WORKSITE_MODAL_TITLE = { choose: 'Change worksite', refused: 'Cannot change worksite', completion: 'Complete worksite' };
const X_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>';

let BUILDING_MODE = 'construct';
let buildingForm = null;

// The plot's building is being built or upgraded: it can be looked at, but not upgraded, replaced or given work.
function buildingInProgress(row) {
  return Boolean(row?.building && row.is_construction && !boardPlanningActive());
}

function availableBuildingTargets(row) {
  if (buildingInProgress(row)) return [];
  const level = row.building ? Number(row.building.level) + 1 : 1;
  return (row.building_targets || []).filter(target =>
    target.level === level && (!row.building || target.name === row.building.name));
}

function selectedBuilding(row) {
  if (WORKSITE_MODAL_SELECTED || (!row.building && document.getElementById('worksite-modal-overlay')?.dataset.structureView === 'switch')) return null;
  const targets = availableBuildingTargets(row);
  const staged = stagedWorksiteBuild(row.deed_uid);
  const picked = boardPlanningActive() ? planningBuildingPreview(row)
    : buildingPreview(row) || (staged?.kind === 'building' && { name: staged.building?.name, level: staged.level })
      || plannedBuilding(row);
  return targets.find(target => target.name === picked?.name && target.level === picked?.level)
    || (row.building && !boardPlanningActive() ? targets[0] : null) || null;
}

// Both kinds of option use the existing worksite tile component and its states.
function optionTileHtml({ classes: extraClasses, attributes, inner }) {
  const classes = ['worksite-tile', 'worksite-tile-option', extraClasses || ''];
  return `<button type="button" class="${classes.join(' ')}" ${attributes}>${inner}</button>`;
}

function buildingTilesHtml(row) {
  const selected = selectedBuilding(row);
  const targets = availableBuildingTargets(row);
  return targets.map(t => optionTileHtml({
    classes: `l199-building-choice${selected?.name === t.name && selected?.level === t.level ? ' is-selected' : ''}`,
    attributes: `data-l199-building="${esc(t.name)}" data-l199-tile-level="${t.level}" aria-pressed="${selected?.name === t.name && selected?.level === t.level}"`,
    inner: `<div class="worksite-tile-check" aria-hidden="true">✓</div><div class="worksite-tile-kind">Building</div><div class="worksite-tile-name">${esc(t.name)}${row.building ? ` · level ${t.level}` : ''}</div>`
      + `<div class="worksite-tile-art ws-building-art"><img src="${buildingArtPath(t.name, t.level)}" alt=""></div>`
      + buildingMakesHtml(t)
      + `<div class="worksite-tile-rate-block"><div class="worksite-tile-rate">${t.slots_total ?? '—'} <span class="worksite-tile-rate-unit">worker slots</span></div><div class="worksite-tile-rate-sub">${t.queue_slots ?? '—'} queue slots · −${num(t.discount * 100, 0)}% order effort</div></div>`,
  })).join('');
}

function currentStructureHtml(row) {
  const current = (row.swap_targets || []).find(tile => tile.is_current);
  if (current) return worksiteTileHtml(current, row.terrain, row);
  return '<div class="worksite-tile is-current ws-empty-plot" data-worksite-section="current"><div class="worksite-tile-name">No worksite or building</div></div>';
}

function structureSwitchButton(label, view) {
  const icon = view === 'switch' && label === 'Switch structure' ? '⇄' : RETURN_ICON;
  return `<button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-structure-view="${view}"><span class="ceres-btn__icon" aria-hidden="true">${icon}</span>${label}</button>`;
}

function catalogBuildingOutputs(target, current) {
  if (current) return currentBuildingOutputsHtml(target);
  const localSymbols = Object.keys(target.order_recipes || {});
  const available = localSymbols.length ? new Set(localSymbols) : null;
  const recipes = (target.orders || []).filter(recipe => recipe.level == null || recipe.level <= target.level);
  const products = new Map(recipes.map(recipe => [buildingRecipeSymbol(recipe), recipe.name]).filter(([symbol]) =>
    symbol && (!available || available.has(symbol))));
  for (const symbol of localSymbols) {
    if (!products.has(symbol)) products.set(symbol, buildingItemLabel(symbol));
  }
  if (!products.size) return '';
  const outputs = [...products].map(([symbol, name]) =>
    `<li>${workOrderIconHtml(symbol)}<span>${esc(name)}</span></li>`).join('');
  return `<div class="ws-catalog-outputs"><h4>${target.can_specialize ? 'Choose one output' : 'Produces'}</h4><ul>${outputs}</ul></div>`;
}

function catalogBuildingCard(target, row, { current = false, compare = true, selection = '' } = {}) {
  const name = esc(target.name);
  const key = `building:${target.name}`;
  const selected = selection === key;
  const art = buildingArtPath(target.name, target.level);
  const actions = current ? '' : compare
    ? catalogPickButton(key, target.name, selected)
    : `<button type="button" class="ceres-btn ceres-btn--choice" data-control-density="comfortable" data-l199-building="${name}" data-l199-tile-level="${target.level}" aria-pressed="${selected}">Select ${name}</button>`;
  return `<article class="hm-card ws-catalog-card${current ? ' is-current' : selected ? ' is-selected' : ''}"${current ? '' : ` data-structure-option="${esc(key)}"`}>
    <div class="ws-catalog-art">${art ? `<img src="${esc(art)}" alt="">` : ''}</div>
    <header class="ws-catalog-card-title"><h3>${name}</h3><span>${current ? 'On this plot · ' : ''}Level ${num(target.level, 0)}</span></header>
    <dl class="ws-manage-stats ws-catalog-stats">
      <div><dt>Worker slots</dt><dd>${num(target.slots_total, 0)}</dd></div>
      <div><dt>Queue slots</dt><dd>${num(target.queue_slots, 0)}</dd></div>
      <div><dt>Base PP limit</dt><dd>${num(target.level_cap ?? target.cap, 0)}</dd></div>
    </dl>
    ${catalogBuildingOutputs(target, current)}
    ${current ? '' : buildingConstructionHtml(target, row.terrain, { compact: true })}
    ${!current && target.box_cost ? `<p class="ws-catalog-box">Or ${num(target.box_cost, 0)} × Building in a Box</p>` : ''}
    ${actions}
  </article>`;
}

function catalogPickButton(key, name, selected) {
  return `<button type="button" class="ceres-btn ceres-btn--choice" data-control-density="comfortable" data-structure-pick="${esc(key)}" aria-label="Select ${esc(name)}" aria-pressed="${selected}">Select</button>`;
}

function replacementCatalogHtml(row, selection) {
  const targets = (row.building_targets || []).filter(target =>
    target.level === 1 && target.name !== row.building.name);
  const worksites = (row.swap_targets || []).filter(target => !target.is_current);
  const option = (kind, key, label) => {
    const value = `${kind}:${key}`;
    return `<option value="${esc(value)}"${value === selection ? ' selected' : ''}>${esc(label)}</option>`;
  };
  return `<div class="ws-replacement">
    <div class="ws-catalog-toolbar">
      <div><h3 class="hm-sec-h">Buildings</h3><p>Compare level-one options for this plot.</p></div>
      <select aria-label="Find a structure" data-structure-replacement hidden tabindex="-1">
        <option value="">Find a structure</option>
        ${targets.length ? `<optgroup label="Buildings">${targets.map(target => option('building', target.name, target.name)).join('')}</optgroup>` : ''}
        ${worksites.length ? `<optgroup label="Worksites">${worksites.map(target => option('worksite', target.target, target.worksite_name)).join('')}</optgroup>` : ''}
      </select>
    </div>
    <div class="ws-catalog-grid">${catalogBuildingCard(row.building, row, { current: true })}${targets.map(target =>
      catalogBuildingCard(target, row, { selection })).join('')}</div>
    ${worksites.length ? `<section class="ws-catalog-worksites"><h3 class="hm-sec-h">Worksites</h3><div class="ws-catalog-grid">${worksites.map(tile => {
      const key = `worksite:${tile.target}`;
      const selected = selection === key;
      const art = worksiteTileArtPath(tile.target, row.terrain);
      return `<article class="hm-card ws-catalog-card${selected ? ' is-selected' : ''}" data-structure-option="${esc(key)}">
        <div class="ws-catalog-art">${art ? `<img src="${esc(art)}" alt="">` : ''}</div>
        <header class="ws-catalog-card-title"><h3>${esc(tile.worksite_name)}</h3></header>
        ${worksiteProducesHtml(tile)}${worksiteRateHtml(tile)}
        ${worksiteTileNeedsRow(tile.needs_inputs, tile, row)}
        ${tile.tc_cost == null ? '' : `<p class="ws-catalog-box">${num(tile.tc_cost, 0)} Time Crystals to finish instantly</p>`}
        ${catalogPickButton(key, tile.worksite_name, selected)}
      </article>`;
    }).join('')}</div></section>` : ''}
  </div>`;
}

function updateReplacementSelection(overlay, row, value, jump = false) {
  if (!row) return;
  const target = (row.swap_targets || []).find(tile => !tile.is_current && value === `worksite:${tile.target}`);
  WORKSITE_MODAL_TC = false;
  WORKSITE_PREVIEW_TOKEN += 1;
  S.WORKSITE_MODAL_PREVIEW = null;
  WORKSITE_MODAL_SELECTED = target?.target ?? null;
  overlay.dataset.replacement = value;
  const select = overlay.querySelector('[data-structure-replacement]');
  if (select && select.value !== value) {
    select.value = value;
    syncCustomSelect(select);
  }
  for (const card of overlay.querySelectorAll('[data-structure-option]')) {
    const selected = card.dataset.structureOption === value;
    card.classList.toggle('is-selected', selected);
    card.querySelector('[data-structure-pick]')?.setAttribute('aria-pressed', String(selected));
    if (selected && jump) {
      card.scrollIntoView({ block: 'nearest' });
      card.querySelector('[data-structure-pick]')?.focus({ preventScroll: true });
    }
  }
  if (target) requestWorksitePreview(row, target.target, 0);
  else renderWorksiteModalBody(row);
  if (jump) overlay.querySelector('.ws-catalog-card.is-selected [data-structure-pick]')?.focus({ preventScroll: true });
}

function replacementActionHtml(row, selection) {
  if (!selection) return '';
  const region = /(?:^|-)0*(\d+)$/.exec(String(row.region))?.[1];
  const gameUrl = region && row.plot_id
    ? `https://splinterlands.com/land/overview/praetoria/${region}/${encodeURIComponent(row.plot_id)}`
    : 'https://splinterlands.com/land/overview/praetoria';
  return `<a class="ceres-btn ceres-btn--primary" data-control-density="comfortable" href="${esc(gameUrl)}" target="_blank" rel="noopener noreferrer">Open Land in Splinterlands</a>`;
}

const WORKSITE_SLOT_LIMIT = 5;

function pendingWorksiteConstruction(row) {
  const pending = row?.pending_change;
  return Boolean(pending?.kind === 'worksite_change' && pending.to);
}

export function worksiteOverflowWorkers(row) {
  if ((!pendingWorksiteConstruction(row) && !row.worksite_completion) || row.asset_fetch?.status === 'failed') return [];
  const group = editorGroups(row).find(item => item.id === 'worker');
  return (group?.slots || []).flatMap((occupant, index) => index >= WORKSITE_SLOT_LIMIT && occupant?.asset_ref
    ? [{ group, index, occupant }] : []);
}

function overflowRemovals(row) {
  const changes = stagedEntriesForRow(row.deed_uid);
  return worksiteOverflowWorkers(row).filter(({index}) =>
    !changes.some(entry => entry.group_id === 'worker' && entry.slot_index === index));
}

function worksiteConversionHtml(row) {
  const pending = row.pending_change;
  const count = overflowRemovals(row).length;
  return `<section class="hm-card"><h3 class="hm-sec-h">${esc(pending.to_label || 'Worksite')} construction</h3>
    ${count || row.building ? '<p>Finish construction to release any DEC staked to the plot. Sign removals from slots 6 and up in Changes before finishing.</p>' : ''}
    ${count ? `<button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-stage-worksite-overflow>Stage ${count} worker removal${count === 1 ? '' : 's'}</button>` : ''}</section>`;
}

function manageBuildingHtml(row) {
  const building = row.building;
  const number = value => value == null ? '—' : num(value, 0);
  const stats = [
    ['Production PP/hour', number(building.pp_per_hour)],
    ['Base PP cap', number(building.cap ?? building.level_cap)],
    ['Workers', `${number(building.slots_used)} / ${number(building.slots_total)}`],
    ['Queue slots', number(building.queue_slots)],
    ['Foreman', building.foreman || 'None assigned'],
    ['DEC staked', number(building.dec_stake)],
  ];
  const overview = `<section class="hm-card ws-manage-current" data-worksite-section="current">
    <header class="ws-manage-heading">
      <img class="ws-manage-art" src="${buildingArtPath(building.name, building.level)}" alt="">
      <div><h3>${esc(building.name)}</h3><span class="ws-manage-level">Level ${esc(String(building.level))}${buildingInProgress(row) ? ' · under construction' : ''}</span></div>
    </header>
    <dl class="ws-manage-stats">${stats.map(([label, value]) => `<div><dt>${esc(label)}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl>
    ${currentBuildingOutputsHtml(building)}
  </section>`;
  const upgrade = buildingSelectorHtml(row) || `<section class="hm-card ws-manage-no-upgrade"><h3>${buildingInProgress(row) && Number(building.level) < 5 ? 'The next upgrade is possible once construction is finished' : availableBuildingTargets(row).length ? 'Choose the next upgrade above' : 'No further upgrade available'}</h3></section>`;
  return `<div class="ws-manage-layout">${overview}${upgrade}</div>`;
}

function regionBadge(plot) {
  const { cls } = territoryCellHtml(plot.territory);
  return `<span class="ch-plot-badge ${cls}">${esc(regionLabel(plot.region))}</span>`;
}

let orderFundingTimer = null;
let orderDraftId = null;       // the staged order that this form holds
let orderDraftEditing = false; // true: the form changes that order; false: it was just staged, and the form may move on
let orderFundingRequest = null;
const recentOrderBalances = new Map();

function orderRegions(row) {
  const regions = new Map();
  for (const plot of [row, ...(BOARD?.plots || [])]) {
    const id = String(plot.region || '');
    if (id && (!regions.has(id) || (!regions.get(id).region_name && plot.region_name))) regions.set(id, plot);
  }
  return regions;
}

function orderCrystals(overlay) {
  return overlay.querySelector('[data-order-use-tc]')?.checked
    ? Number(overlay.querySelector('[data-order-tc]').value || 0) : 0;
}

function orderRequestBody(overlay, result) {
  const value = field => overlay.querySelector(`[data-order-${field}]`)?.value?.trim();
  const symbol = value('symbol');
  return { symbol, qty: result.gross, time_crystals: orderCrystals(overlay),
    source_region_uid: value('source') || undefined,
    ...(!BLUEPRINT_SYMBOL.test(symbol) && value('dest') ? { dest_region_uid: value('dest') } : {}) };
}

// From the click on Sign until the result, one box takes the place of the form and its buttons: the same box as on the
// New work order screen. `step`: 0 check, 1 approve, 2 game, 3 done; null puts the form back.
const ORDER_CHECK_FIRST = 'Check Harvest, Work Orders before you order again.';
const orderSigning = { rows: [], asked: null, checking: false };
function setOrderSigningProgress(overlay, step, title = '', text = '', tone = 'wait', { asked = null, txId = null, stuck = false, timedOut = null } = {}) {
  const panel = overlay?.querySelector('[data-order-signing]');
  if (!panel) return;
  Object.assign(orderSigning, { asked, checking: step === 0 && tone === 'wait' });
  panel.hidden = step === null;
  if (step === null) { panel.innerHTML = ''; return; }
  const button = (action, label, primary) => `<button type="button" class="ceres-btn ceres-btn--${primary ? 'primary' : 'secondary'}" data-control-density="comfortable" data-order-box="${action}">${label}</button>`;
  panel.innerHTML = outcomeHtml({ step, title, text, tone, txId, rows: orderSigning.rows, clock: timedOut ? checkClockHtml(timedOut.until) : walletClockHtml(asked),
    // HiveAuth shows its request, a new QR code and its cancel button in the wallet box.
    actions: tone === 'wait' ? '' : tone === 'good' ? button('close', 'Done', true) : stuck ? button('close', 'Close') : button('back', 'Back to the order') });
  panel.querySelector?.('[data-order-box]')?.focus({ preventScroll: true });
}

function orderSigningRows(overlay, row, result, body) {
  const queue = workOrderQueue(row.deed_uid, { wholePlot: true });
  const finish = queue && estimatedWorkOrderFinish(row, body, queue);
  const ready = finish && humanizeInstant(new Date(finish).toISOString(), { compactDate: true });
  const elsewhere = body.dest_region_uid && body.dest_region_uid !== row.region;
  return [['You receive', `<span class="os-name">${workOrderIconHtml(body.symbol, 'os-icon')}${num(result.net, 3)} ${esc(buildingItemLabel(body.symbol))}</span>`],
    ['Building', `<span class="os-name">${esc(row.building.name)}${worksitePlotBadgeHtml(row)}</span>`],
    ...(ready ? [['Ready', esc(`${ready.local} (${ready.relative})`)]] : []), ...(elsewhere ? [['Delivery to', esc(regionLabel(body.dest_region_uid))]] : [])];
}

function updateOrderSigning(overlay) {
  if (BUILDING_MODE !== 'place' || boardPlanningActive()) return;
  const sign = overlay.querySelector('[data-order-sign]');
  if (!sign) return;
  const { ready, queueFull, checking, queueChecking, short } = overlay.querySelector('[data-order-funding]')?.dataset || {};
  const signing = overlay.dataset.orderSigning === 'true';
  sign.disabled = signing || ready !== 'true' || queueFull === 'true' || !walletReady();
  // A faded button says why. While the order is being signed, the steps beside it do.
  const waits = !signing && (checking === 'true' || queueChecking === 'true');
  const why = signing || waits ? '' : queueFull === 'true' ? (queueChecking === 'failed' ? 'Queue not checked' : 'Queue is full')
    : short === 'true' ? 'Not enough inputs' : ready !== 'true' ? 'Order not ready' : '';
  const label = why || walletGateLabelHtml(walletSignLabelHtml(), waits);
  if (sign.dataset.label === label) return;
  sign.dataset.label = label;
  sign.innerHTML = label;
}

function fundingBalanceKey(account, region, source, symbol) {
  return JSON.stringify([account, source === 'wallet' ? 'wallet' : region, symbol]);
}

function orderFundingCards(items, { checking = false, quantity } = {}) {
  const exact = value => num(value, 8);
  return items.map(({ symbol, source, required, available, shortfall }) => {
    const known = Number.isFinite(available);
    const status = checking || !known ? '' : shortfall > 0 ? 'is-short' : 'is-funded';
    const balance = known ? num(available, 3) : checking ? 'Checking…' : 'Unavailable';
    const unitCost = quantity > 0 && symbol !== 'TC' ? `<div><dt>Per unit</dt><dd>${esc(exact(required / quantity))}</dd></div>` : '';
    return `<li class="ws-order-funding-card ${status}">
      ${workOrderIconHtml(symbol, 'ws-order-resource-icon')}
      <div class="ws-order-funding-name"><strong>${esc(buildingItemLabel(symbol))}</strong><small>${source === 'wallet' ? 'Wallet' : 'Regional inventory'}</small></div>
      <dl>${unitCost}<div><dt>Required</dt><dd>${esc(exact(required))}</dd></div><div><dt>Available</dt><dd>${esc(balance)}</dd></div></dl>
      ${!checking && shortfall > 0 ? `<small class="ws-order-shortfall">${esc(exact(shortfall))} short</small>` : ''}
    </li>`;
  }).join('');
}

const orderFundingProblem = overlay => overlay.querySelector('[data-order-funding]')?.dataset.short === 'true'
  ? 'You do not have enough of every input' : 'Some balances could not be checked';

function showOrderFunding(overlay, payload) {
  const output = overlay.querySelector('[data-order-funding]');
  if (!output) return false;
  const ready = payload.order_ready === true;
  const items = payload.order_funding || [];
  const account = CURRENT_PLAYER || BOARD?.player;
  if (account) {
    for (const { symbol, source, available } of items) {
      recentOrderBalances.set(fundingBalanceKey(account, payload.source_region_uid, source, symbol),
        { available, timestamp: Date.now() });
    }
  }
  output.dataset.ready = String(ready);
  output.dataset.checking = 'false';
  output.dataset.short = String(items.some(item => item.shortfall > 0));
  output.innerHTML = orderFundingCards(items, { quantity: Number(output.dataset.gross) });
  overlay.querySelector('[data-order-cost]').textContent = ready ? (items.length ? 'All inputs available.' : 'No resources needed.')
    : items.some(item => item.available == null) || !items.length ? 'Some balances could not be checked.'
    : '';
  updateOrderSigning(overlay);
  return ready;
}

function scheduleOrderFunding(overlay, row, result, costs) {
  const output = overlay.querySelector('[data-order-funding]');
  if (!output || BUILDING_MODE !== 'place' || boardPlanningActive()) return;
  const status = overlay.querySelector('[data-order-cost]');
  const body = result && orderRequestBody(overlay, result);
  const key = body ? JSON.stringify(body) : '';
  if (output.dataset.quote === key) return;
  const firstRead = output.dataset.quote === undefined;
  output.dataset.quote = key;
  output.dataset.ready = 'false';
  output.dataset.checking = String(Boolean(body));
  output.dataset.short = 'false';
  clearTimeout(orderFundingTimer);
  orderFundingRequest?.abort();
  updateOrderSigning(overlay);
  if (!body) {
    output.replaceChildren();
    status.textContent = 'Choose a recipe and enter a valid quantity.';
    return;
  }
  const account = CURRENT_PLAYER || BOARD?.player;
  const items = [...costs].map(([symbol, required]) => {
    const source = symbol === 'TC' ? 'wallet' : 'regional';
    const cached = recentOrderBalances.get(fundingBalanceKey(account, body.source_region_uid || row.region, source, symbol));
    const available = cached && Date.now() - cached.timestamp < 30000 ? cached.available : null;
    return { symbol, source, required, available };
  });
  output.dataset.gross = String(body.qty);
  output.innerHTML = orderFundingCards(items, { checking: true, quantity: body.qty });
  status.textContent = items.some(item => item.available != null)
    ? 'Refreshing available balances…' : 'Checking available balances…';
  const current = () => output.isConnected && !overlay.hidden && overlay.dataset.deedUid === row.deed_uid
    && account === (CURRENT_PLAYER || BOARD?.player) && output.dataset.quote === key && BUILDING_MODE === 'place';
  orderFundingTimer = setTimeout(async () => {
    if (!current()) return;
    const controller = new AbortController();
    orderFundingRequest = controller;
    try {
      const quote = await fetchBuildingPreview(row, body, 'place', controller.signal);
      if (current() && !controller.signal.aborted) showOrderFunding(overlay, quote);
    } catch (error) {
      if (current() && !controller.signal.aborted) {
        output.innerHTML = orderFundingCards(items.map(item => ({ ...item, available: null })), { quantity: body.qty });
        status.textContent = error.message || 'Could not check balances.';
        output.dataset.checking = 'false';
        updateOrderSigning(overlay);
      }
    }
  }, firstRead ? 0 : 140);
}

// Running and waiting orders take a slot. A finished order that waits for a claim (status 1) does not.
function usedQueueSlots(queue) {
  return queue.filter(order => [2, 3].includes(order.status)).length;
}

function updateOrderSchedule(overlay, row, result = null) {
  const panel = overlay.querySelector('[data-order-schedule]');
  if (!panel) return;
  const queue = workOrderQueue(row.deed_uid, { wholePlot: true });
  const capacity = row.building.queue_slots;
  const occupied = queue && usedQueueSlots(queue);
  panel.querySelector('[data-order-queue-summary]').textContent = Number.isInteger(capacity) && occupied != null
    ? `${occupied} of ${capacity} slots used${occupied >= capacity ? ' · Queue full' : ''}` : 'Queue availability unknown';
  const finishLabel = panel.querySelector('[data-order-finish-summary]');
  const body = result && orderRequestBody(overlay, result);
  const finish = body && queue && occupied < capacity ? estimatedWorkOrderFinish(row, body, queue) : null;
  const end = finish == null ? null : humanizeInstant(new Date(finish), { compactDate: true });
  finishLabel.textContent = end ? `Estimated finish ${end.local}` : '';
}

function estimatedWorkOrderFinish(row, body, queue) {
  const recipe = row.building.order_recipes?.[body.symbol];
  const rate = row.building.pp_per_hour;
  if (!(recipe?.pp_required > 0) || !(rate > 0)) return null;
  const queuedFinishes = queue.filter(order => [2, 3].includes(order.status)).map(order => Date.parse(order.end_date));
  if (queuedFinishes.some(end => !Number.isFinite(end))) return null;
  const start = Math.max(serverNowMs(), ...queuedFinishes);
  // The live work-order queue reports 10,000 PP per Time Crystal.
  const effort = Math.max(0, recipe.pp_required * body.qty * (1 - (row.building.discount || 0)) - body.time_crystals * 10000);
  const finish = start + effort / rate * 3600000;
  return Number.isFinite(finish) && finish < 8.64e15 ? finish : null;
}

const orderIdentity = ({ symbol, qty, time_crystals: crystals, source_region_uid: source, dest_region_uid: dest }) =>
  JSON.stringify([symbol, Number(qty), Number(crystals) || 0, source || '', dest || '']);

// The staged order that signing this form would place. A form that moved on to another order leaves the staged one alone.
function draftBehindForm(body) {
  if (!orderDraftId) return null;
  if (orderDraftEditing) return orderDraftId;
  const draft = readOrderPlans().drafts.find(entry => entry.id === orderDraftId);
  return draft && !draft.submission && orderIdentity(draft.body) === orderIdentity(body) ? draft.id : null;
}

function forgetOrderDraft() {
  orderDraftId = null;
  orderDraftEditing = false;
}

function orderPlanNote(overlay, text, tone = '') {
  const note = overlay.querySelector('[data-order-plan-entry-note]');
  if (!note) return;
  note.textContent = text;
  note.dataset.tone = tone;
  // Every click is answered visibly, also when the next text looks like the last one.
  if (text && !matchMedia('(prefers-reduced-motion: reduce)').matches) note.animate?.([{ opacity: .25 }, { opacity: 1 }], 260);
}

// The login ended before the staged order was saved: the window never says "Staged" meanwhile. After the login the first answer stands again.
let noteBeforeLogin = null;
onChanges(() => {
  const overlay = document.getElementById('worksite-modal-overlay'), note = overlay?.querySelector('[data-order-plan-entry-note]');
  if (!note || overlay.hidden) { noteBeforeLogin = null; return; }
  if (waitsForLogin(BOARD?.player) && stagingBlocked(BOARD?.player) === 'login') {
    if (noteBeforeLogin || !note.textContent) return;
    noteBeforeLogin = { note, text: note.textContent, tone: note.dataset.tone };
    orderPlanNote(overlay, 'Not saved yet. Log in again.', 'warn');
  } else if (noteBeforeLogin && !stagingBlocked(BOARD?.player)) {
    if (noteBeforeLogin.note === note) orderPlanNote(overlay, noteBeforeLogin.text, noteBeforeLogin.tone);
    noteBeforeLogin = null;
  }
});

// What the open order window lists: when another device changes it, the window follows.
let stagedOrdersShown = '';
const stagedOrdersNow = () => JSON.stringify(readOrderPlans().drafts.map(({ id, deedUid, label }) => [id, deedUid, label]));
onChanges(() => queueMicrotask(() => {
  const overlay = document.getElementById('worksite-modal-overlay');
  if (!overlay || overlay.hidden || overlay.dataset.screen !== 'orders' || BUILDING_MODE !== 'place' || stagedOrdersShown === stagedOrdersNow()) return;
  updateOrderCosts(overlay, worksiteModalRow(overlay));
}));

// The orders staged for this building, below the form, and the buttons that depend on them.
function showStagedOrders(overlay, row, result) {
  const panel = overlay.querySelector('[data-order-staged]');
  if (!panel || !row?.building) return;
  const all = readOrderPlans().drafts;
  stagedOrdersShown = stagedOrdersNow();
  const drafts = all.filter(entry => entry.deedUid === row.deed_uid);
  if (orderDraftId && !drafts.some(entry => entry.id === orderDraftId && !entry.submission)) forgetOrderDraft();
  const same = Boolean(result && !orderDraftEditing && draftBehindForm(orderRequestBody(overlay, result)));
  const stage = overlay.querySelector('[data-order-save-draft]');
  if (stage) stage.textContent = orderDraftEditing ? 'Save change' : 'Stage order';
  const cancel = overlay.querySelector('[data-order-edit-cancel]');
  if (cancel) cancel.hidden = !orderDraftEditing;
  const view = overlay.querySelector('[data-order-view-changes]');
  if (view) {
    view.disabled = !all.length;   // always in its place: Stage order must not move between two fast clicks
    view.textContent = `View Changes (${all.length})`;
  }
  const queue = workOrderQueue(row.deed_uid, { wholePlot: true });
  const waiting = drafts.filter(entry => !entry.submission).length;
  const free = queue && Number.isInteger(row.building.queue_slots) ? Math.max(0, row.building.queue_slots - usedQueueSlots(queue)) : null;
  const button = (hook, id, text, label, extra = '') => `<button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="compact"${extra} ${hook}="${esc(id)}" aria-label="${esc(label)}">${text}</button>`;
  const shortages = stagedShortages(row);
  const html = !drafts.length ? '' : `<h3 class="hm-sec-h">Staged for this building · ${drafts.length}</h3>
    <ol class="ws-staged-orders">${drafts.map(entry => {
    const current = entry.id === orderDraftId && (orderDraftEditing || same);
    const state = entry.submission ? 'Being checked' : !current ? '' : orderDraftEditing ? 'You are changing this one' : 'Just staged';
    return `<li${current ? ` class="is-current" data-tone="${orderDraftEditing ? 'edit' : 'new'}"` : ''} data-staged-order="${esc(entry.id)}">
      ${workOrderIconHtml(entry.body?.symbol, 'ws-order-resource-icon')}
      <div><strong>${esc(entry.label)}</strong><small>${esc(stagedWorkOrderRoute(entry.body, row))}</small>${state ? `<small class="ws-staged-state">${state}</small>` : ''}</div>
      ${entry.submission ? '' : `<span class="ws-staged-actions">${current && orderDraftEditing ? '' : button('data-staged-order-edit', entry.id, 'Change', `Change staged order: ${entry.label}`)}${
        button('data-staged-order-remove', entry.id, '×', `Remove staged order: ${entry.label}`, ' data-control-case="destructive" data-control-mode="icon"')}</span>`}
    </li>`;
  }).join('')}</ol>${free != null && waiting > free ? `<p class="ws-staged-limit">${free ? `Only ${free} of these ${free === 1 ? 'fits' : 'fit'} in the queue now.` : 'The queue is full now.'} Sign the rest when a running order is finished.</p>` : ''}${
    shortages.length ? `<p class="ws-staged-limit">Not enough for all staged orders: ${esc(shortages.join('; '))}.</p>` : ''}`;
  if (panel.dataset.drawn !== html) {
    panel.dataset.drawn = html;
    panel.innerHTML = html;
  }
  panel.hidden = !html;
}

// Staging stops at the queue: running, waiting and staged orders together never take more slots than the building has.
function queueRoom(row) {
  const limit = row.building.queue_slots;
  const queue = workOrderQueue(row.deed_uid, { wholePlot: true });
  const used = queue ? usedQueueSlots(queue) : null;
  const staged = readOrderPlans().drafts.filter(draft => draft.deedUid === row.deed_uid).length;
  return { limit, used, staged, free: queue && Number.isInteger(limit) ? limit - used - staged : 0 };
}

// What all orders staged for this building need together, against the last balances read for their source region.
function stagedShortages(row) {
  const account = CURRENT_PLAYER || BOARD?.player;
  const needs = new Map();
  for (const { body, submission } of readOrderPlans().drafts.filter(draft => draft.deedUid === row.deed_uid)) {
    if (submission) continue;
    for (const [symbol, required] of orderCosts(row.building, row.terrain, body.symbol, body.qty, body.time_crystals || 0) || []) {
      const key = fundingBalanceKey(account, body.source_region_uid || row.region, symbol === 'TC' ? 'wallet' : 'regional', symbol);
      const item = needs.get(key) || { symbol, required: 0, available: recentOrderBalances.get(key)?.available ?? null };
      item.required += required;
      needs.set(key, item);
    }
  }
  return [...needs.values()].filter(item => item.available != null && item.available < item.required - 1e-8)
    .map(item => `${num(item.required, 3)} ${buildingItemLabel(item.symbol)} needed, you have ${num(item.available, 3)}`);
}

function updateOrderCosts(overlay, row) {
  const output = overlay.querySelector('[data-order-cost]');
  if (!output || !row?.building) return;
  const value = field => overlay.querySelector(`[data-order-${field}]`).value;
  const symbol = value('symbol');
  const useCrystals = overlay.querySelector('[data-order-use-tc]').checked;
  overlay.querySelector('[data-order-crystal-count]').hidden = !useCrystals;
  overlay.querySelector('[data-order-tc]').disabled = !useCrystals;
  const targetNet = overlay.querySelector('[data-order-target-net]').checked;
  const blueprint = BLUEPRINT_SYMBOL.test(symbol);
  overlay.querySelector('[data-order-destination-field]').hidden = blueprint;
  overlay.querySelector('[data-order-blueprint-destination]').hidden = !blueprint;
  const quantity = overlay.querySelector('[data-order-qty]');
  quantity.dataset.recipe = symbol;
  const precision = blueprint ? 3 : 2;
  quantity.step = blueprint ? '0.001' : targetNet ? '0.01' : '1';
  quantity.min = targetNet ? quantity.step : '1';
  overlay.querySelector('[data-order-qty-label]').textContent = targetNet ? 'Minimum net amount' : 'Order quantity';
  const destination = value('dest') || row.region;
  const requested = quantity.valueAsNumber;
  const result = symbol && orderYield(requested, { targetNet, blueprint, transported: String(destination) !== String(row.region) });
  const roundedUp = result && targetNet && result.net - requested > 1e-8;
  const resultPanel = overlay.querySelector('[data-order-yield]');
  resultPanel.innerHTML = result ? `<strong>${workOrderIconHtml(symbol)} Estimated claim · ${num(result.net, precision)} ${esc(buildingItemLabel(symbol))}</strong>`
    + `<small>Produces ${num(result.gross, precision)} before fees · 10% tax (−${num(result.tax, precision)})${result.transport ? ` · 5% transport (−${num(result.transport, 2)})` : ''}</small>`
    + (blueprint && result.net < 1 ? '<small class="ws-order-net-warning">This order claims less than one usable blueprint.</small>' : '')
    + (roundedUp && !blueprint ? `<small>Orders use whole units, so the estimate rounds up to meet your minimum of ${num(requested, 2)}.</small>` : '')
    : symbol ? '<small>Enter a valid quantity. The limit is 100,000 units per order before deductions.</small>' : '';
  const costs = result && orderCosts(row.building, row.terrain, symbol, result.gross, orderCrystals(overlay));
  scheduleOrderFunding(overlay, row, costs ? result : null, costs);
  updateOrderSchedule(overlay, row, costs ? result : null);
  if (result && !costs) output.textContent = 'Recipe costs are unavailable for this selection.';
  showStagedOrders(overlay, row, costs ? result : null);
  return costs ? result : null;
}

function buildingOrdersHtml(row) {
  if (!row.building || row.is_construction) return '';
  const labels = resourceFieldMap('label');
  const projections = (row.building.orders || []).map(r => ({ ...r, symbol: buildingRecipeSymbol(r) || Object.keys(labels).find(key => labels[key] === r.name)?.toUpperCase() }));
  const unlocked = Object.keys(row.building.order_recipes || {});
  const recipes = unlocked.length ? unlocked.map(symbol => ({
    symbol, name: projections.find(r => r.symbol === symbol)?.name || buildingItemLabel(symbol),
  })) : projections.filter(r => r.symbol);
  const selectable = row.building.can_specialize
    ? recipes.filter(r => (row.building.specializations || []).includes(r.symbol))
    : recipes;
  const options = [...orderRegions(row)].map(([id, plot]) =>
    `<option value="${esc(id)}"${id === String(row.region) ? ' selected' : ''}>${esc(plot.region_name || regionLabel(id))}</option>`).join('');
  const readyCount = workOrderQueue(row.deed_uid)?.filter(order => order.status === 1).length || 0;
  const place = BUILDING_MODE === 'place';
  const tab = (view, label, active) => `<button id="ws-order-tab-${view}" type="button" class="wallet-tab--icon"
    role="tab" data-work-order-view="${view}" aria-controls="ws-order-panel-${view}" aria-selected="${active}" tabindex="${active ? 0 : -1}">${label}</button>`;
  return `<section class="ws-orders" data-worksite-section="orders">
    <div class="hm-tab-rail ws-order-tab-rail"><div class="ceres-tabs wallet-tabs--icons hm-tabs" role="tablist" aria-label="Work order views">
      ${tab('place', 'Place order', place)}
      ${tab('claim', `Queue<span data-ready-order-count>${readyCount ? ` · ${readyCount} ready` : ''}</span>`, !place)}
    </div><p class="ws-order-schedule" data-order-schedule${place ? '' : ' hidden'}><span data-order-queue-summary></span><span data-order-finish-summary></span></p>${boardPlanningActive() ? '' : '<button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="compact" data-rent-settings>Rent settings</button>'}</div>
    <div id="ws-order-panel-place" role="tabpanel" aria-labelledby="ws-order-tab-place" data-work-order-form${place ? '' : ' hidden'}>
      <div class="ws-order-layout">
        <section class="hm-card ws-order-composer" aria-label="Order details">
          <div class="ws-select-field ws-order-select"><select data-order-symbol aria-label="Recipe"${selectable.length ? '' : ' disabled'}>
            ${selectable.length ? selectable.map(r => `<option value="${esc(r.symbol)}">${esc(buildingOrderOptionLabel(r.symbol, r.name))}</option>`).join('') : '<option value="">No eligible recipes available</option>'}
          </select></div>
          <div class="ws-order-quantity-row">
            <label><span data-order-qty-label>Minimum net amount</span><input class="ceres-wide-input" data-control-density="comfortable" type="number" data-order-qty min="0.01" max="100000" step="0.01" value="1"></label>
            <label class="hm-check ws-net-quantity"><input type="checkbox" data-order-target-net checked>Set minimum net amount</label>
          </div>
          <div class="ws-order-regions">
            <div class="ws-select-field"><span>Source region</span><select data-order-source aria-label="Source region">${options}</select></div>
            <div class="ws-select-field" data-order-destination-field><span>Destination region</span><select data-order-dest aria-label="Destination region">${options}</select></div>
            <div class="ws-order-blueprint-destination" data-order-blueprint-destination hidden><strong>Destination</strong><span>Blueprint balance</span></div>
          </div>
          <div class="ws-order-crystals">
            <label class="hm-check"><input type="checkbox" data-order-use-tc>Use Time Crystals</label>
            <label data-order-crystal-count hidden><span class="sr-only">Time Crystal amount</span><input class="ceres-wide-input" data-control-density="compact" type="number" data-order-tc min="0" value="0" disabled></label>
          </div>
          <div class="ws-order-yield" data-order-yield aria-live="polite"></div>
        </section>
        <section class="hm-card ws-order-staged" data-order-staged aria-label="Staged orders" hidden></section>
        <section class="hm-card ws-order-inputs" data-order-summary>
          <div class="ws-order-inputs-heading"><h3 class="hm-sec-h">Inputs and availability</h3>
            <button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="compact" data-order-funding-retry>Refresh balances</button>
          </div>
          <p data-order-cost role="status"></p><ul class="ws-building-costs" data-order-funding></ul>
        </section>
      </div>
    </div>
    <div id="ws-order-panel-claim" role="tabpanel" aria-labelledby="ws-order-tab-claim" data-work-order-queue${place ? ' hidden' : ''}></div>
  </section>`;
}

function renderWorkOrderQueue(overlay, panel, orders) {
  const wholePlot = overlay.dataset.queueScope === 'plot';
  const ready = orders.filter(order => order.status === 1).length;
  const count = overlay.querySelector('[data-ready-order-count]');
  if (count) count.textContent = ready ? ` · ${ready} ready` : '';
  const claim = overlay.querySelector('[data-claim-orders]');
  if (claim) claim.disabled = ready === 0;
  if (!orders.length) {
    panel.innerHTML = '<div class="hm-card ws-order-empty">No work orders on this plot.</div>';
    return;
  }
  const groups = [[1, wholePlot ? 'Awaiting claim' : 'Ready to claim'], [2, 'In progress'], [3, 'Queued']];
  const section = (title, items) => items.length ? `<section class="hm-order-group"><h3 class="hm-sec-h">${title}</h3>
    <ul class="hm-order-grid">${items.map(order => {
      const symbol = order.item_symbol || '';
      const name = buildingItemLabel(symbol);
      const progress = workOrderProgress(order, serverNowMs());
      const finish = order.status !== 1 ? humanizeInstant(order.end_date, { compactDate: true }) : null;
      const amount = order.status === 1 ? order.player_quantity ?? order.total_quantity : order.total_quantity;
      const focused = overlay.dataset.focusOrder !== undefined && String(order.work_order_id) === overlay.dataset.focusOrder;
      return `<li class="hm-order-card${order.status === 1 ? ' is-ready' : ''}"${focused ? ' data-queue-order-focused tabindex="-1"' : ''}>
        <div class="hm-order-item">${workOrderIconHtml(symbol, 'hm-order-icon')}
          <div><span class="hm-order-quantity">${num(amount, BLUEPRINT_SYMBOL.test(symbol) ? 3 : 2)}</span><strong>${esc(name)}</strong></div></div>
        ${order.status === 2 && progress !== null ? `<div class="hm-order-progress"><span class="hm-meter" role="progressbar"
          aria-label="${esc(name)} work order progress" aria-valuenow="${Math.floor(progress)}" style="--pct:${progress}%"><i></i></span>
          <small aria-hidden="true">${Math.floor(progress)}%</small></div>` : ''}
        ${finish ? `<small class="hm-order-finish"><time datetime="${esc(order.end_date)}" aria-label="${order.status === 3 ? 'Estimated finish' : 'Finishes'} ${esc(finish.absolute)}">${esc(finish.absolute)}</time></small>` : ''}
      </li>`;
    }).join('')}</ul></section>` : '';
  panel.innerHTML = groups.map(([status, title]) => section(title, orders.filter(order => order.status === status)
    .sort((a, b) => (Date.parse(a.end_date) || Infinity) - (Date.parse(b.end_date) || Infinity)))).join('')
    + section('Other orders', orders.filter(order => ![1, 2, 3].includes(order.status)));
}

let queueReads = 0;
async function showWorkOrderQueue(overlay, row) {
  const read = ++queueReads;   // a slower answer to an earlier opening never replaces a newer one
  const panel = overlay.querySelector('[data-work-order-queue]');
  const wholePlot = overlay.dataset.queueScope === 'plot';
  // Owner 2026-12-29: always the live queue, never one read earlier.
  panel.innerHTML = '<div class="hm-card ws-order-empty" role="status">Loading work order queue…</div>';
  try {
    const orders = await refreshWorkOrderQueue(row.deed_uid, { force: true, wholePlot });
    if (read !== queueReads || overlay.hidden || panel !== overlay.querySelector('[data-work-order-queue]') || BUILDING_MODE !== 'claim') return;
    renderWorkOrderQueue(overlay, panel, orders);
    if (overlay.dataset.focusOrder !== undefined) {
      const target = panel.querySelector('[data-queue-order-focused]');
      if (target) {
        target.scrollIntoView({ block: 'nearest' });
        target.focus({ preventScroll: true });
      } else {
        panel.insertAdjacentHTML('afterbegin', '<p class="hm-card" role="status">That order is no longer in this queue. Refresh the material plan for the latest estimate.</p>');
      }
    }
  } catch {
    if (read === queueReads && panel === overlay.querySelector('[data-work-order-queue]')) {
      panel.innerHTML = '<div class="hm-card ws-order-empty"><p role="status">Could not load the work order queue.</p><button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-work-order-retry>Retry</button></div>';
    }
  }
}

function currentBuildingOutputsHtml(building) {
  if (building.can_specialize && !Array.isArray(building.specializations)) {
    return '<p class="worksite-tile-makes" data-specialties-status role="status">Checking saved specializations…</p>';
  }
  const symbols = [...new Set(buildingOutputSymbols(building)
    .map(symbol => BLUEPRINT_SYMBOL.test(symbol) ? 'BLUEPRINT' : symbol))];
  if (!symbols.length) return building.can_specialize ? '<p class="worksite-tile-makes">No specializations selected.</p>' : '';
  return '<div class="worksite-tile-makes ws-current-outputs"><strong>Current outputs</strong><ul>' + symbols.map(symbol =>
    `<li>${workOrderIconHtml(symbol)}${esc(symbol === 'BLUEPRINT' ? 'Building blueprints' : buildingItemLabel(symbol))}</li>`
  ).join('') + '</ul></div>';
}

function specializationChoices(target, current) {
  if (!target?.can_specialize || (current?.can_specialize && !Array.isArray(current.specializations))) return [];
  const existing = new Set(current?.specializations || []);
  const labels = resourceFieldMap('label');
  return (target.orders || []).map(recipe => ({
    name: recipe.name,
    symbol: buildingRecipeSymbol(recipe) || Object.keys(labels).find(key => labels[key] === recipe.name)?.toUpperCase(),
  })).filter(recipe => recipe.symbol && !existing.has(recipe.symbol));
}

export function buildingBoxCountHtml(available) {
  return `<small data-building-box-balance>${available == null ? '(balance unavailable)' : `(${num(available, 0)} available)`}</small>`;
}

const boxBalances = new Map();
window.addEventListener(BALANCES_CHANGED, ({ detail }) => {
  recentOrderBalances.clear();
  if (detail?.player && detail.assets?.includes('BIB')) boxBalances.delete(detail.player);
});

export function refreshBuildingBoxCount() {
  const account = CURRENT_PLAYER || BOARD?.player;
  if (!account) return;
  const existing = boxBalances.get(account);
  if (existing?.pending || existing?.expires > Date.now()) return;
  const state = { available: existing?.available, pending: true };
  boxBalances.set(account, state);
  fetch(playerQueryAppend('/api/building-box-balance'), { cache: 'no-store' }).then(async response => {
    if (!response.ok) return;
    const { available } = await response.json();
    if (Number.isFinite(available) && available >= 0) state.available = available;
  }).catch(() => {}).finally(() => {
    state.pending = false;
    state.expires = Date.now() + 30_000;
    if (account !== (CURRENT_PLAYER || BOARD?.player) || state.available == null) return;
    document.querySelectorAll('[data-building-box-balance]').forEach(label => {
      label.textContent = `(${num(state.available, 0)} available)`;
    });
  });
}

export function currentBuildingBoxCount() {
  return boxBalances.get(CURRENT_PLAYER || BOARD?.player)?.available;
}

function buildingTargetLabel(row, target) {
  return `${row.building ? 'Upgrade' : 'Build'} ${esc(target.name)} to level ${target.level}`;
}

function buildingSelectorHtml(row, { showProduction = !row.building } = {}) {
  const selected = selectedBuilding(row);
  if (!selected) return '';
  const nextLevel = row.building ? Number(row.building.level) + 1 : 1;
  const crystalCost = selected.construction?.construction_pp_required != null ? Math.ceil(selected.construction.construction_pp_required / 10000) : null;
  const specialties = specializationChoices(selected, row.building);
  const staged = stagedWorksiteBuild(row.deed_uid);
  const saved = staged?.building?.name === selected.name && staged.level === selected.level ? staged.construction : null;
  const form = buildingForm?.target === selected.name && buildingForm.level === selected.level ? buildingForm : saved;
  const canBox = selected.level === nextLevel && selected.box_cost;
  if (canBox && !boardPlanningActive()) refreshBuildingBoxCount();
  const useBox = Boolean(canBox && form?.bib);
  const useCrystals = Boolean(!useBox && form?.time_crystals);
  const stagedForemen = row.building ? [] : stagedEntriesForRow(row.deed_uid)
    .filter(move => move.group_id === 'worker' && move.action !== 'unstake' && !move.txId && move._asset?.foreman_cap > 0)
    .map(move => move._asset);
  const strongest = row.building ? null : strongestBuildingForeman(row, [...stagedForemen, ...(row.workers || [])]);
  const isStagedForeman = stagedForemen.some(worker => worker.asset_ref === strongest?.asset_ref);
  const fit = strongest ? foremanFit(selected, strongest, { levels: row.building_targets }) : null;
  const supported = fit?.supportedLevel;
  const upgradeStats = `<dl class="ws-manage-stats ws-upgrade-stats">
    <div><dt>Worker slots</dt><dd>${num(selected.slots_total, 0)}</dd></div>
    <div><dt>Queue slots</dt><dd>${num(selected.queue_slots, 0)}</dd></div>
    <div><dt>Base PP limit</dt><dd>${num(selected.level_cap, 0)}</dd></div>
  </dl>`;
  return `<section class="hm-card l199-building-selector" data-worksite-section="details"><h3 class="hm-sec-h">${row.building ? 'Upgrade to level' : `Build ${esc(selected.name)} · level`} ${selected.level}</h3>`
    + upgradeStats + specializationHtml(selected, specialties, form?.specialization)
    + `<div class="ws-fields"><label class="hm-check"><input type="checkbox" data-building-tc${useBox ? ' disabled' : ''}${useCrystals ? ' checked' : ''}>Finish instantly · ${crystalCost == null ? 'Time Crystals' : `${num(crystalCost, 0)} Time Crystals`}</label>`
    + (canBox ? `<label class="hm-check"><input type="checkbox" data-building-box${useBox ? ' checked' : ''}>Use Building in a Box ×${selected.box_cost} ${buildingBoxCountHtml(currentBuildingBoxCount())}</label>` : '') + '</div>'
    + (showProduction ? buildingFactsHtml(selected, { compact: true }) : '')
    + (fit ? `<div class="ws-building-foreman"><strong>${isStagedForeman ? 'Staged Foreman' : 'Foreman'} · ${esc(strongest.name)}</strong><p>${esc(fit.summary)}${supported ? ` · Full capacity through level ${supported}` : ' · Below the level 1 cap'}</p></div>`
      : (useBox || row.building) ? '' : '<p class="l199-note">Stage an owned Land card to see how much of this building it can power.</p>')
    + `<div data-building-materials${useBox ? ' hidden' : ''}>${buildingConstructionHtml(selected, row.terrain, { compact: true })}</div>`
    + `<p class="l199-note" data-building-box-note${useBox ? '' : ' hidden'}>Build instantly with boxes. The plot’s DEC stake still applies.</p>`
    + '<div data-building-dec-funding></div>'
    + (selected.level !== nextLevel ? `<p class="l199-note">Build each level in order. Complete level ${selected.level - 1} before upgrading to level ${selected.level}.</p>` : '')
    + (plannedBuilding(row) ? `<button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-l199-clear>Remove the ${esc(plannedBuilding(row).name)} plan</button>` : '') + '</section>';
}

function buildingActionsHtml(row) {
  const selected = selectedBuilding(row);
  const button = (hook, label, primary = false, disabled = false) => `<button type="button" class="ceres-btn ceres-btn--${primary ? 'primary' : 'secondary'}" data-control-density="comfortable" ${hook}${disabled ? ' disabled' : ''}>${label}</button>`;
  const signOrder = () => `<span class="wallet-sign-pair">${walletControlsHtml()}
    <button type="button" class="hm-btn ceres-btn ceres-btn--primary" data-order-sign data-control-density="comfortable" data-control-case="commit" disabled>${walletSignLabelHtml()}</button></span>`;
  if (buildingInProgress(row)) return '';
  if (BUILDING_MODE === 'place') return `<span class="ws-order-draft-actions">
    ${button('data-order-save-draft', 'Stage order')}${button('data-order-edit-cancel hidden', 'Cancel change')}${button('data-order-view-changes', 'View Changes (0)', false, true)}
    ${button('data-order-plan-materials', 'Preview material plan')}
    ${readOrderPlans().last[row.deed_uid] ? button('data-order-repeat', 'Repeat last order') : ''}
  </span>${signOrder()}`;
  if (BUILDING_MODE === 'claim') return button('data-claim-orders', 'Review claim') + signOrder();
  if (!selected) return '';
  const label = buildingTargetLabel(row, selected);
  const active = stagedWorksiteBuild(row.deed_uid);
  const canStage = !active?.txId && !active?.confirmed && selected.level === (row.building ? Number(row.building.level) + 1 : 1)
    && (!selected.can_specialize || specializationChoices(selected, row.building).length > 0);
  return button('data-building-stage', `Stage ${label}`, true, !canStage)
    + button('data-order-plan-building', 'Preview material plan', false, selected.level !== (row.building ? Number(row.building.level) + 1 : 1))
    + (active?.kind === 'building' ? '' : button('data-building-preview', label, false, !canStage)
      + button(`data-building-sign${row.building && !BUILDING_ACTION_REVIEW ? ' hidden' : ''}`, `Sign: ${label}`, true, !BUILDING_ACTION_REVIEW));
}

function initWorksiteControls(overlay, row) {
  overlay.querySelectorAll('select').forEach(el => {
    const ariaLabel = el.getAttribute('aria-label');
    if (el.matches('[data-order-symbol], [data-building-specialization]')) {
      initCustomSelect(el, { ariaLabel, decorateOption: value => ({ icon: workOrderIconHtml(value) }) });
    } else if (el.matches('[data-order-source], [data-order-dest]')) {
      const regions = orderRegions(row);
      initCustomSelect(el, {
        ariaLabel,
        decorateOption: value => ({ icon: regionBadge(regions.get(value) || row) }),
        decorateTrigger: (value, label) => {
          const slug = territorySlug(regions.get(value)?.territory);
          return { label, className: slug ? `csel-option-territory region-filled territory-${slug}` : '' };
        },
      });
    } else initCustomSelect(el, { ariaLabel });
    if (el.closest('.ws-select-field')) el.hidden = true;
  });
  updateOrderCosts(overlay, row);
  overlay.querySelectorAll('.csel-trigger').forEach(el => { el.dataset.controlDensity = 'comfortable'; });
}

// Every building opens with its own settings: what its form was left at, else its own last order.
function restoreOrderForm(overlay, row) {
  const last = readOrderPlans().last[row.deed_uid];
  const form = buildingOrderForm(row.deed_uid) || (last && { symbol: last.symbol, source: last.source_region_uid, dest: last.dest_region_uid, ...asMinimum(row, last) });
  const recipe = overlay.querySelector('[data-order-symbol]');
  if (!form || ![...recipe.options].some(option => option.value === form.symbol)) return;
  for (const [field, value] of [['symbol', form.symbol], ['source', form.source], ['dest', form.dest]]) {
    const select = overlay.querySelector(`[data-order-${field}]`);
    if (!value || ![...select.options].some(option => option.value === value)) continue;
    select.value = value;
    syncCustomSelect(select);
  }
  overlay.querySelector('[data-order-qty]').value = String(form.qty);
  overlay.querySelector('[data-order-target-net]').checked = form.net;
}
function keepOrderForm(overlay, row) {
  const value = field => overlay.querySelector(`[data-order-${field}]`)?.value;
  if (row && !orderDraftEditing) rememberBuildingOrderForm(   // changing a staged order is no new habit of the building
    row.deed_uid, { symbol: value('symbol'), qty: Number(value('qty')), net: overlay.querySelector('[data-order-target-net]')?.checked, source: value('source'), dest: value('dest') });
}
// An order as the form shows it: the minimum that arrives, or its size where no minimum stands for exactly that size.
function asMinimum(row, body) {
  const blueprint = BLUEPRINT_SYMBOL.test(body.symbol);
  const options = { blueprint, transported: !blueprint && String(body.dest_region_uid || row.region) !== String(row.region) };
  const typed = buildingOrderForm(row.deed_uid);
  // The number the player typed for this same size reads better than the one worked back from it.
  if (typed?.net && typed.symbol === body.symbol && orderYield(typed.qty, { ...options, targetNet: true })?.gross === Number(body.qty)) return { qty: typed.qty, net: true };
  const minimum = minimumNetFor(Number(body.qty), options);
  return { qty: minimum ?? body.qty, net: minimum !== null };
}

function keychainReady() {
  return walletReady();
}

function worksiteModalRow(overlay) {
  return BOARD?.plots?.find((plot) => plot.deed_uid === overlay?.dataset.deedUid) || null;
}
function planningStructureHtml(row) {
  if (!boardPlanningActive()) return '';
  const structure = boardPlanningPlan()?.structures?.[String(row.deed_uid)];
  const buildingChoice = planningBuildingPreview(row) || (structure?.kind === 'building' ? structure : null);
  const buildingOptions = availableBuildingTargets(row).map(target => `<option value="${esc(target.name)}|${target.level}"${buildingChoice && (buildingChoice.name || buildingChoice.target) === target.name && buildingChoice.level === target.level ? ' selected' : ''}>${esc(target.name)} · level ${target.level}</option>`).join('');
  return `<section class="hm-card" role="status">Planned only; nothing is signed${structure ? ` · ${esc(structure.name || structure.target)}${structure.level ? ` level ${structure.level}` : ''}` : ''}.`
    + `${buildingOptions ? `<label>Building and level<select data-plan-building-select><option value="">Choose a building</option>${buildingOptions}</select></label>` : ''}`
    + `${structure ? '<button type="button" class="ceres-btn ceres-btn--secondary" data-plan-structure-remove>Remove planned structure</button>' : ''}</section>`;
}
function worksiteBodyForMode(row) {
  const { screen, structureView, replacement } = document.getElementById('worksite-modal-overlay')?.dataset || {};
  if (screen === 'orders') return buildingOrdersHtml(row);
  if (!boardPlanningActive() && pendingWorksiteConstruction(row)) return worksiteConversionHtml(row) + (row.worksite_completion ? worksiteModalBodyHtml(row) : '');
  if (structureView === 'switch' && row.building) {
    return replacementCatalogHtml(row, replacement) + (WORKSITE_MODAL_SELECTED
      ? `<section class="hm-card"><h3 class="hm-sec-h">Review worksite replacement</h3><p>The building’s plot-staked DEC returns when the worksite is complete. Remove workers from slots 6 and up before finishing.</p>${worksiteTcLineHtml(row)}</section>${worksiteSigningCardHtml(row)}` : '');
  }
  const worksite = !row.building && (row.swap_targets || []).some(target => target.is_current);
  if (!boardPlanningActive() && !row.building && !row.worksite_completion) {
    if (worksite && structureView === 'overview') return `<div class="ws-manage-layout ws-manage-worksite"><section class="hm-card ws-manage-current">${currentStructureHtml(row)}</section></div>`;
    if (structureView === 'build' && selectedBuilding(row)) {
      const target = selectedBuilding(row);
      return `<div class="ws-manage-layout"><section class="hm-card ws-manage-current"><header class="ws-manage-heading">
        <img class="ws-manage-art" src="${buildingArtPath(target.name, target.level)}" alt="">
        <div><h3>${esc(target.name)}</h3><span class="ws-manage-level">Level ${target.level}</span></div>
        </header>${buildingMakesHtml(target)}${buildingFactsHtml(target, { compact: true })}</section>${buildingSelectorHtml(row, { showProduction: false })}</div>`;
    }
  }
  return planningStructureHtml(row) + worksiteModalBodyHtml(boardPlanningActive()
    ? { ...row, swap_eligibility: null, worksite_completion: null } : row);
}
function applyPlanningModalMode(overlay) {
  if (!boardPlanningActive()) return;
  const saved = boardPlanningPlan()?.structures?.[String(overlay.dataset.deedUid)];
  const specialization = overlay.querySelector('[data-building-specialization]');
  if (specialization && saved?.kind === 'building') { specialization.value = saved.specialization || ''; syncCustomSelect(specialization); }
  overlay.querySelectorAll('.ws-signing, .worksite-modal-tc, [data-building-tc], [data-building-preview], [data-building-sign], [data-order-sign], [data-claim-orders], [data-l199-clear], .l199-note').forEach(el => { el.hidden = true; });
}

function ensureWorksiteModalOverlay() {
  if (document.getElementById('worksite-modal-overlay')) return;
  const overlay = document.createElement('div');
  overlay.id = 'worksite-modal-overlay';
  overlay.className = 'harvest-overlay worksite-overlay';
  overlay.hidden = true;
  // The skeleton is persistent; only the body, the title/subtitle and the footer's note and sign
  // button are re-rendered per open. `.worksite-modal-panel`/`.worksite-modal-body` stay as the
  // guard suites' handles.
  overlay.innerHTML = `<link rel="stylesheet" href="/static/worksite.css"><div class="harvest-panel changes-panel worksite-panel worksite-modal-panel" role="dialog" aria-modal="true" aria-labelledby="worksite-modal-title">`
    + `<header class="hm-headr"><div><h2 id="worksite-modal-title">Change worksite</h2><p class="worksite-modal-sub"></p></div><button type="button" class="harvest-x ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-control-mode="icon" data-worksite-action="close" aria-label="Close">${X_ICON}</button></header>`
    + '<div class="hm-body"><div data-order-signing hidden></div><div class="worksite-modal-body"></div></div>'
    + '<footer class="hm-foot"><div class="ws-footer-status"><span class="hm-note" data-worksite-note data-building-preview-note role="status"></span><span class="hm-note" data-order-plan-entry-note role="status"></span></div><span class="hm-btns"><span data-structure-navigation></span><span class="worksite-modal-sign" data-worksite-sign></span></span></footer></div>';
  overlay.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') { event.preventDefault(); closeWorksiteModal(); return; }
    const tab = event.target.closest('[data-work-order-view]');
    if (tab && ['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) {
      event.preventDefault();
      const [place, queue] = overlay.querySelectorAll('[data-work-order-view]');
      const next = event.key === 'Home' ? place : event.key === 'End' ? queue : tab === place ? queue : place;
      next.click();
      next.focus();
      return;
    }
    if (event.key !== 'Tab') return;
    const focusable = [...overlay.querySelectorAll('button:not([disabled]):not([tabindex="-1"]), input:not([disabled]), select:not([disabled]), summary, a[href]')].filter(el => el.getClientRects().length);
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });
  overlay.addEventListener('click', (event) => { if (event.target === overlay) closeWorksiteModal(); });
  // Created lazily (on first open), never eagerly: an eager second permanent `[role=dialog]`
  // node trips the "at most one dialog node" guard. Click delegation is wired here, once.
  overlay.addEventListener('click', handleSlotEditorClick);
  overlay.addEventListener('click', (event) => {
    const box = event.target.closest('[data-order-box]')?.dataset.orderBox;
    if (box === 'close') { closeWorksiteModal(); return; }
    const row = worksiteModalRow(overlay);
    if (!row) { if (box) closeWorksiteModal(); return; }   // the plot left the board meanwhile
    if (box === 'back') {
      setOrderSigningProgress(overlay, null);
      delete overlay.querySelector('[data-order-funding]').dataset.quote;
      updateOrderCosts(overlay, row);
      checkDraftQueue(overlay, row);
      overlay.querySelector('[data-order-qty]')?.focus();
      return;
    }
    const removeOverflow = event.target.closest('[data-stage-worksite-overflow]');
    if (removeOverflow && !boardPlanningActive()) {
      const specs = overflowRemovals(row);
      if (!specs.length) return;
      removeOverflow.disabled = true;
      stagePricedRemovals(row, specs).then(staged => {
        if (staged && worksiteModalStillOpenFor(overlay, row.deed_uid)) {
          closeWorksiteModal();
          S.CERES_CHECKOUT_OPEN = true;
          renderCheckoutSurface();
        }
      }).catch(error => stageToast(String(error), true)).finally(() => { removeOverflow.disabled = false; });
      return;
    }
    const replacement = event.target.closest('[data-structure-pick]');
    if (replacement) {
      updateReplacementSelection(overlay, row, replacement.dataset.structurePick);
      return;
    }
    const structureView = event.target.closest('button[data-structure-view]')?.dataset.structureView;
    if (structureView) {
      overlay.dataset.structureView = structureView;
      delete overlay.dataset.replacement;
      if (row.building) {
        WORKSITE_MODAL_SELECTED = null;
        WORKSITE_PREVIEW_TOKEN += 1;
        S.WORKSITE_MODAL_PREVIEW = null;
      }
      if (row.building) {
        const title = structureView === 'switch' ? 'Switch structure' : 'Manage building';
        overlay.querySelector('#worksite-modal-title').innerHTML = `${title} ${worksitePlotBadgeHtml(row)}`;
      }
      renderWorksiteModalBody(row);
      overlay.querySelector('.hm-body').scrollTop = 0;
      (overlay.querySelector('.ws-catalog-toolbar .csel-trigger, .worksite-tile-option, .ws-catalog-card [data-l199-building]') || overlay.querySelector('[data-structure-view]'))?.focus();
      return;
    }
    if (boardPlanningActive() && event.target.closest('[data-plan-structure-remove]')) {
      clearPlanningBuildingPreview(row);
      WORKSITE_MODAL_SELECTED = null;
      boardPlanningStore().setStructure(row.deed_uid, null).then(() => { renderWorksiteModalBody(row); renderWorksiteFooter(overlay, row); });
      return;
    }
    if (boardPlanningActive() && event.target.closest('[data-plan-structure-save]')) {
      const building = selectedBuilding(row);
      let structure = null;
      if (building) {
        const specialization = overlay.querySelector('[data-building-specialization]')?.value?.trim() || null;
        if (building.can_specialize && !specializationChoices(building, row.building).some(choice => choice.symbol === specialization)) {
          overlay.querySelector('[data-worksite-note]').textContent = 'Choose a specialization first.';
          return;
        }
        structure = { kind: 'building', target: building.name, name: building.name, level: building.level,
          ...(specialization ? { specialization } : {}) };
      } else if (WORKSITE_MODAL_SELECTED) {
        const tile = (row.swap_targets || []).find(item => item.target === WORKSITE_MODAL_SELECTED);
        if (tile) structure = { kind: 'worksite', target: tile.target, name: tile.worksite_name };
      }
      if (structure) boardPlanningStore().setStructure(row.deed_uid, structure).then(() => { closeWorksiteModal(); updateMountedRow(row.deed_uid); });
      return;
    }
    if (boardPlanningActive() && event.target.closest('[data-building-preview], [data-building-sign], [data-order-sign], [data-claim-orders], [data-l199-clear]')) return;
    const pick = event.target.closest('[data-l199-building]');
    if (pick) {
      if (!boardPlanningActive() && !row.building) overlay.dataset.structureView = 'build';
      if (buildingForm?.target !== pick.dataset.l199Building || buildingForm?.level !== Number(pick.dataset.l199TileLevel || 1)) buildingForm = null;
      WORKSITE_MODAL_SELECTED = null;
      BUILDING_REVIEW_TOKEN += 1;
      BUILDING_MODE = 'construct';
      BUILDING_ACTION_REVIEW = null;
      WORKSITE_PREVIEW_TOKEN += 1;
      (boardPlanningActive() ? previewPlanningBuildingPick : previewBuildingPick)(row, pick.dataset.l199Building, pick.dataset.l199TileLevel || 1);
      renderWorksiteModalBody(row);
      return;
    }
    if (event.target.closest('[data-building-preview], [data-building-stage], [data-order-plan-building]')) {
      const target = selectedBuilding(row);
      if (!target || target.level !== (row.building ? Number(row.building.level) + 1 : 1)) return;
      const shorthand = target.shorthand || String(target.name).toLowerCase().replaceAll(' ', '_');
      const bib = overlay.querySelector('[data-building-box]')?.checked ? target.box_cost : undefined;
      const body = { bldg_type: shorthand, target_level: target.level, bib, time_crystals: !bib && overlay.querySelector('[data-building-tc]')?.checked ? 1 : 0 };
      const specialization = overlay.querySelector('[data-building-specialization]')?.value?.trim();
      if (target.can_specialize) {
        if (!specializationChoices(target, row.building).some(choice => choice.symbol === specialization)) {
          overlay.querySelector('[data-building-preview-note]').textContent = 'Choose a specialization before reviewing construction.';
          return;
        }
        body.specialization = specialization;
      }
      if (event.target.closest('[data-order-plan-building]')) {
        openMaterialsPlan({ deedUid: row.deed_uid, kind: 'build', body, label: `${target.name} · level ${target.level}` })
          .catch(error => stageToast(error.message, true));
        return;
      }
      if (event.target.closest('[data-building-stage]')) {
        if (!mayStage()) return;
        const existing = row.building?.specializations;
        const specializations = [...(Array.isArray(existing) ? existing : []), ...(specialization ? [specialization] : [])];
        const output_symbols = buildingOutputSymbols({ ...target, specializations });
        const building = { name: target.name, shorthand, level: target.level, slots_total: target.slots_total,
          level_cap: target.level_cap, output_symbols };
        if (!stageWorksiteBuild(row.deed_uid, { kind: 'building', target: shorthand,
          targetLabel: buildingLevelLabel(target.name, target.level), level: target.level, building, construction: body })) {
          stageToast('This building is awaiting confirmation.', true);
          return;
        }
        closeWorksiteModal();
        updateMountedRow(row.deed_uid);
        return;
      }
      overlay.querySelector(bib ? '[data-building-box-note]' : '[data-building-materials]')?.scrollIntoView({ block: 'nearest' });
      prepareBuildingPreview(row, body, 'construct');
      return;
    }
    if (event.target.closest('[data-rent-settings]')) {
      stepScreenStyles().then(() => { closeWorksiteModal(); window.dispatchEvent(new CustomEvent('ceres:rent-settings', { detail: row })); });
      return;
    }
    const orderView = event.target.closest('[data-work-order-view]');
    if (orderView || event.target.closest('[data-work-order-retry]')) {
      const next = orderView?.dataset.workOrderView || 'claim';
      if (next !== BUILDING_MODE) {
        BUILDING_MODE = next;
        BUILDING_ACTION_REVIEW = null;
        BUILDING_REVIEW_TOKEN += 1;
        overlay.querySelector('[data-work-order-form]').hidden = next !== 'place';
        overlay.querySelector('[data-work-order-queue]').hidden = next !== 'claim';
        overlay.querySelectorAll('[data-work-order-view]').forEach(button => {
          const active = button.dataset.workOrderView === next;
          button.setAttribute('aria-selected', String(active));
          button.tabIndex = active ? 0 : -1;
        });
        renderWorksiteFooter(overlay, row);
        if (next === 'place') {
          delete overlay.querySelector('[data-order-funding]').dataset.quote;
          updateOrderCosts(overlay, row);
        } else {
          clearTimeout(orderFundingTimer);
          orderFundingRequest?.abort();
        }
      }
      if (next === 'claim') showWorkOrderQueue(overlay, row);
      return;
    }
    if (event.target.closest('[data-order-repeat]')) {
      const previous = readOrderPlans().last[row.deed_uid];
      try {
        if (previous) {
          forgetOrderDraft();
          orderPlanNote(overlay, '');
          delete overlay.querySelector('[data-order-funding]').dataset.queueFull;
          fillWorkOrderForm(overlay, row, previous);
        }
      } catch (error) { stageToast(error.message, true); }
      return;
    }
    const stagedOrder = event.target.closest('[data-staged-order-edit], [data-staged-order-remove]');
    if (stagedOrder) {
      const { stagedOrderEdit: editId, stagedOrderRemove: removeId } = stagedOrder.dataset;
      const draft = readOrderPlans().drafts.find(entry => entry.id === (editId || removeId));
      try {
        if (!draft || draft.submission) throw new Error('This order can no longer be changed here. Look in Changes.');
        if (removeId) {
          removeOrderPlan('drafts', draft.id);
          orderPlanNote(overlay, `Removed: ${draft.label}.`);
        } else {
          fillWorkOrderForm(overlay, row, draft.body, draft.minNet ?? null);
          orderDraftId = draft.id;
          orderDraftEditing = true;
          orderPlanNote(overlay, `Changing ${draft.label}. Press Save change when you are done.`);
          checkDraftQueue(overlay, row);
        }
      } catch (error) { orderPlanNote(overlay, error.message, 'bad'); }
      updateOrderCosts(overlay, row);
      // The pressed button is gone from the redrawn list.
      overlay.querySelector(editId ? '[data-order-qty]' : '[data-order-save-draft]')?.focus();
      return;
    }
    if (event.target.closest('[data-order-edit-cancel]')) {
      forgetOrderDraft();
      orderPlanNote(overlay, 'Nothing was changed.');
      updateOrderCosts(overlay, row);
      overlay.querySelector('[data-order-save-draft]')?.focus();
      return;
    }
    if (event.target.closest('[data-order-view-changes]')) {
      closeWorksiteModal();
      S.CERES_CHECKOUT_OPEN = true;
      renderCheckoutSurface();
      return;
    }
    const saveDraft = event.target.closest('[data-order-save-draft]');
    if (saveDraft || event.target.closest('[data-order-plan-materials]')) {
      const result = updateOrderCosts(overlay, row);
      const note = overlay.querySelector('[data-order-plan-entry-note]');
      const refused = saveDraft ? 'Not staged. ' : '';
      if (!result) {
        const recipe = overlay.querySelector('[data-order-symbol]');
        const quantity = overlay.querySelector('[data-order-qty]');
        const yieldPanel = overlay.querySelector('[data-order-yield]');
        if (!recipe?.value) {
          orderPlanNote(overlay, refused + (recipe?.disabled
            ? 'This building has no eligible recipes. Check its available outputs and specializations.'
            : 'Choose the resource you want this building to produce.'), 'bad');
          if (recipe?.disabled) note?.scrollIntoView({ block: 'nearest' });
          else recipe?.focus();
        } else if (yieldPanel?.querySelector('strong')) {
          orderPlanNote(overlay, `${refused}Ceres can’t read the costs for this recipe. Choose another recipe.`, 'bad');
          recipe.focus();
        } else {
          orderPlanNote(overlay, `${refused}Enter a quantity that fits within 100,000 units before fees.`, 'bad');
          quantity?.focus();
        }
        return;
      }
      orderPlanNote(overlay, '');
      const body = orderRequestBody(overlay, result);
      const blueprint = BLUEPRINT_SYMBOL.test(body.symbol);
      const minNet = blueprint && overlay.querySelector('[data-order-target-net]').checked
        ? overlay.querySelector('[data-order-qty]').valueAsNumber : null;
      const entry = { deedUid: row.deed_uid, kind: 'order', body, label: `${num(body.qty, blueprint ? 3 : 0)} ${buildingItemLabel(body.symbol)}`,
        ...(minNet === null ? {} : { minNet }) };
      try {
        if (saveDraft) {
          const changed = orderDraftEditing && orderDraftId;
          const room = queueRoom(row);
          if (!changed && room.used === null) {
            checkDraftQueue(overlay, row);
            throw new Error('Ceres is still reading the queue of this building. Try again in a moment.');
          }
          if (!changed && room.free <= 0) {
            throw new Error(!Number.isInteger(room.limit) ? 'Ceres cannot read how many slots this building has.'
              : `The queue is full: ${room.limit} slots, ${room.used} in use and ${room.staged} already staged.`);
          }
          if (changed) replaceStagedOrder(changed, entry);
          const stagedNow = changed ? null : saveOrderPlan('drafts', entry);
          stagedNow?.saved.then(ok => { if (!ok && overlay.isConnected && !overlay.hidden) orderPlanNote(overlay, stagingBlocked(BOARD?.player) === 'away' ? AWAY_TEXT : 'Not staged. It could not be saved.', 'bad'); });
          orderDraftId = changed || stagedNow.id;
          orderDraftEditing = false;
          const here = readOrderPlans().drafts.filter(draft => draft.deedUid === row.deed_uid);
          const count = here.length;
          const equal = here.filter(draft => !draft.submission && orderIdentity(draft.body) === orderIdentity(body)).length;
          const shortages = stagedShortages(row);
          const short = overlay.querySelector('[data-order-funding]')?.dataset.short === 'true' || shortages.length > 0;
          const left = queueRoom(row).free;
          orderPlanNote(overlay, `${changed ? 'Changed' : 'Staged'}: ${entry.label}${equal > 1 ? ` (${equal} times now)` : ''}${short ? `, but you do not have enough resources${shortages.length ? ` for all of them: ${shortages.join('; ')}` : ''}` : ''}. ${
            count === 1 ? '1 order is' : `${count} orders are`} staged for this building${left > 0 ? `, ${left} more ${left === 1 ? 'fits' : 'fit'}` : ' and the queue is full now'}. Nothing is signed yet.`, short ? 'warn' : 'good');
          updateOrderCosts(overlay, row);
          const stagedId = orderDraftId;   // the list scrolls, the buttons below it stay under the pointer
          requestAnimationFrame(() => overlay.querySelector(`[data-staged-order="${CSS.escape(stagedId)}"]`)?.scrollIntoView({ block: 'nearest' }));
        } else {
          openMaterialsPlan({ ...entry, expectedNet: result.net, label: `${num(result.net, blueprint ? 3 : 2)} ${buildingItemLabel(body.symbol)} on claim` })
            .catch(error => { if (note?.isConnected) orderPlanNote(overlay, error.message, 'bad'); });
        }
      } catch (error) {
        orderPlanNote(overlay, saveDraft ? `Not staged. ${error.message}` : error.message, 'bad');
        updateOrderCosts(overlay, row);
      }
      return;
    }
    if (event.target.closest('[data-order-funding-retry]')) {
      const output = overlay.querySelector('[data-order-funding]');
      if (output) delete output.dataset.quote;
      updateOrderCosts(overlay, row);
      if (orderDraftId) checkDraftQueue(overlay, row);
      return;
    }
    if (BUILDING_MODE === 'place' && event.target.closest('[data-order-sign]')) {
      const button = event.target.closest('[data-order-sign]');
      if (button.disabled) return;
      const quantity = overlay.querySelector('[data-order-qty]');
      if (quantity) keepOrderForm(overlay, row);
      const result = updateOrderCosts(overlay, row);
      if (!result) return;
      overlay.dataset.orderSigning = 'true';
      const body = orderRequestBody(overlay, result);
      orderSigning.rows = orderSigningRows(overlay, row, result, body);
      setOrderSigningProgress(overlay, 0, 'Checking your stock and the queue…', 'Nothing is sent yet.');
      updateOrderSigning(overlay);
      const openId = worksiteOpenId;
      checkDraftQueue(overlay, row).then(async queue => {
        if (overlay.hidden || openId !== worksiteOpenId || BUILDING_MODE !== 'place') return;
        const current = updateOrderCosts(overlay, row);
        if (!current || JSON.stringify(orderRequestBody(overlay, current)) !== JSON.stringify(body)) {
          setOrderSigningProgress(overlay, 0, 'The order changed', 'Nothing was sent. Check the order and sign again.', 'warn');
          return;
        }
        if (!queue || overlay.querySelector('[data-order-funding]').dataset.queueFull === 'true') {
          setOrderSigningProgress(overlay, 0, queue ? 'The queue is full' : 'The queue could not be read', 'Nothing was sent.', 'bad');
          return;
        }
        const finish = BLUEPRINT_SYMBOL.test(body.symbol) ? estimatedWorkOrderFinish(row, body, queue) : null;
        // The official UI allows about fifteen minutes of variance beyond its estimated finish.
        if (finish != null) body.max_end_date = new Date(finish + 15 * 60 * 1000).toISOString();
        const review = await prepareBuildingPreview(row, body, 'place');
        if (review && review === BUILDING_ACTION_REVIEW) await confirmBuildingOperation(row);
      }).finally(() => {
        if (openId !== worksiteOpenId) return;
        delete overlay.dataset.orderSigning;
        // The check stopped without a word because the order or the player changed under it.
        if (orderSigning.checking) setOrderSigningProgress(overlay, 0, 'The order changed', 'Nothing was sent. Check the order and sign again.', 'warn');
        updateOrderSigning(overlay);
      });
      return;
    }
    if (event.target.closest('[data-claim-orders]')) { prepareBuildingPreview(row, { bldg_mode: 'building' }, 'claim'); return; }
    if (event.target.closest('[data-building-sign]') || event.target.closest('[data-order-sign]')) { confirmBuildingOperation(row); return; }
    if (event.target.closest('[data-l199-clear]')) {
      clearBuildingPick(row); closeWorksiteModal(); updateMountedRow(row.deed_uid);
    }
  });
  overlay.addEventListener('change', (event) => {
    if (boardPlanningActive() && event.target.matches('[data-plan-building-select]')) {
      const row = worksiteModalRow(overlay);
      const [name, level] = event.target.value.split('|');
      if (row && name && previewPlanningBuildingPick(row, name, level)) {
        WORKSITE_MODAL_SELECTED = null;
        renderWorksiteModalBody(row);
      }
      return;
    }
    if (event.target.matches('[data-structure-replacement]')) {
      updateReplacementSelection(overlay, worksiteModalRow(overlay), event.target.value, true);
      return;
    }
    if (event.target.matches('[data-building-box]')) {
      const useBox = event.target.checked;
      const crystals = overlay.querySelector('[data-building-tc]');
      if (useBox) crystals.checked = false;
      crystals.disabled = useBox;
      overlay.querySelector('[data-building-materials]').hidden = useBox;
      overlay.querySelector('[data-building-box-note]').hidden = !useBox;
      overlay.querySelector('[data-building-preview-note]').textContent = '';
    }
    if (event.target.matches('[data-building-box], [data-building-tc], [data-building-specialization]')) {
      const row = worksiteModalRow(overlay);
      const target = row && selectedBuilding(row);
      if (target) buildingForm = {
        target: target.name, level: target.level,
        bib: overlay.querySelector('[data-building-box]')?.checked ? target.box_cost : undefined,
        time_crystals: overlay.querySelector('[data-building-tc]')?.checked ? 1 : 0,
        specialization: overlay.querySelector('[data-building-specialization]')?.value || '',
      };
    }
    if (event.target.matches('[data-order-symbol]')) {
      const quantity = overlay.querySelector('[data-order-qty]');
      const net = overlay.querySelector('[data-order-target-net]'), wasBlueprint = BLUEPRINT_SYMBOL.test(quantity.dataset.recipe || '');
      if (BLUEPRINT_SYMBOL.test(event.target.value)) {
        if (!wasBlueprint) Object.assign(quantity.dataset, { resourceQty: quantity.value, resourceNet: net.checked ? '1' : '' });
        quantity.value = '1';
        net.checked = true;
      } else if (wasBlueprint) {   // back from a blueprint: the amount and what it meant, as they were left
        quantity.value = quantity.dataset.resourceQty || '1';
        if (quantity.dataset.resourceQty) net.checked = Boolean(quantity.dataset.resourceNet);
      }
    }
    if (event.target.matches('[data-order-target-net]')) {
      // The box changes what the number means, never the size of the order.
      const row = worksiteModalRow(overlay), quantity = overlay.querySelector('[data-order-qty]'), net = event.target.checked;
      const options = { blueprint: BLUEPRINT_SYMBOL.test(quantity.dataset.recipe || ''), transported: String(overlay.querySelector('[data-order-dest]').value || row?.region) !== String(row?.region) };
      const size = orderYield(quantity.valueAsNumber, { ...options, targetNet: !net })?.gross;
      const minimum = size && net ? minimumNetFor(size, options) : null;
      if (size) { quantity.value = String(minimum ?? size); event.target.checked = minimum !== null; }   // some blueprint sizes have no exact minimum
    }
    if (event.target.matches('[data-building-mode], [data-building-tc], [data-building-box], [data-building-specialization], [data-order-symbol], [data-order-qty], [data-order-target-net], [data-order-use-tc], [data-order-tc], [data-order-source], [data-order-dest]')) {
      BUILDING_ACTION_REVIEW = null;
      BUILDING_REVIEW_TOKEN += 1;
      const funding = overlay.querySelector('[data-building-dec-funding]');
      if (funding) funding.replaceChildren();
      updateOrderCosts(overlay, worksiteModalRow(overlay));
      if (event.target.matches('[data-order-symbol], [data-order-qty], [data-order-target-net], [data-order-source], [data-order-dest]')) keepOrderForm(overlay, worksiteModalRow(overlay));
      if (BUILDING_MODE !== 'place') overlay.querySelectorAll('[data-building-sign], [data-order-sign]').forEach(el => {
        el.disabled = true;
        if (el.matches('[data-building-sign]') && worksiteModalRow(overlay)?.building) el.hidden = true;
      });
    }
    if (event.target.matches('[data-building-mode]')) {
      BUILDING_MODE = event.target.dataset.buildingMode;
      BUILDING_ACTION_REVIEW = null;
      renderWorksiteFooter(overlay);
      return;
    }
    if (event.target.matches('[data-building-specialization]')) {
      const selected = selectedBuilding(worksiteModalRow(overlay));
      const summary = overlay.querySelector('[data-specialization-summary]');
      if (selected && summary) summary.innerHTML = specializationSummaryHtml(selected, event.target.value);
    }

  });
  overlay.addEventListener('input', event => {
    if (!event.target.matches('[data-order-qty], [data-order-tc]')) return;
    if (event.target.matches('[data-order-qty]')) keepOrderForm(overlay, worksiteModalRow(overlay));
    BUILDING_ACTION_REVIEW = null;
    BUILDING_REVIEW_TOKEN += 1;
    updateOrderCosts(overlay, worksiteModalRow(overlay));
  });
  // The Time Crystal opt-in changes the operation itself, so a preview already built is rebuilt.
  overlay.addEventListener('change', (event) => {
    if (!(event.target instanceof HTMLInputElement) || !event.target.closest('.worksite-modal-tc')) return;
    WORKSITE_MODAL_TC = event.target.checked;
    const row = worksiteModalRow(overlay);
    if (row && WORKSITE_MODAL_SELECTED) requestWorksitePreview(row, WORKSITE_MODAL_SELECTED, WORKSITE_MODAL_TC ? worksiteTcCost(row) : 0);
  });
  document.body.appendChild(overlay);
}

// A tile's hero rate plus its sub-line -- the element the whole modal exists
// to serve (plan §5.2). Takes the whole TILE, not just `tile.rate`: the
// sub-line differs for the current tile (its number is read straight off
// `staking_facts.total_work_per_hour`, so it says "measured now" rather than
// showing a second projected figure).
// SPS's hero is its `projected_harvest_pp` -- the plot's projected MINING PP
// not a hole. That figure is exact, dstb-corrected (an `occupied` plot doubles
// it, same 2x trap as every other tile) and is the ONE quantity that actually
// determines the plot's pool share, so showing it is not a fabricated
// point-estimate the way a made-up SPS/hr number would be; only the true
// unknown (SPS/hr itself) stays an explicit null, carried in the sub-line and
// the `worksite_swap_sps_pool_share` advisory below the tile. This also means
// SPS needs no special-cased layout -- one hero+sub-line shape, one exception
// expressed as a label, never a different tile shape.
// Every non-current, non-SPS tile's sub-line is its own `projected_harvest_pp`
// the stage-two figure the hero rate is derived from. Printing it is what
// makes the tile read as arithmetic instead of an oracle, and it is also what
// makes a dstb-doubled/halved hero number legible next to the bonus-gained
// bonus-lost note worksiteTileHtml() attaches below the tile.
// projected SPS/hr = the tile's projected mining PP x the current pool rate
// (sps-rate.js). Null until a rate is known -- the tile then keeps its pool-share face.
function spsTileHourly(tile) {
  const rate = tile?.rate;
  const spsRate = rate?.kind === 'pool_share' ? spsRateNow() : null;
  const harvestPp = rate?.projected_harvest_pp;
  if (!spsRate || harvestPp === null || harvestPp === undefined || !Number.isFinite(Number(harvestPp))) return null;
  return Number(harvestPp) * spsRate.rate;
}

function spsRateTipBody(spsRate) {
  const where = spsRate.source === 'own' ? `your ${spsRate.plots === 1 ? 'SPS plot' : `${spsRate.plots} SPS plots`}` : "another player's SPS plots";
  return `Estimate for this plot at today's shared-pool rate: ${fmtSpsPerPp(spsRate.rate)} SPS per PP per hour, measured on ${where}. The rate changes during the day as players start, stop or change SPS plots.`;
}

// a never-cleared plot's tiles start its FIRST clear (PP-scaled, no 24 h, no Time Crystal shortcut).
function isFirstClear(row) {
  return Array.isArray(row?.swap_targets) && row.swap_targets.some((tile) => tile.first_clear);
}

export function keptStagedWorksiteTarget(row) {
  const target = stagedWorksiteBuild(row?.deed_uid)?.target || null;
  return target && (row?.swap_targets || []).some((tile) => tile.target === target && !tile.is_current) ? target : null;
}

// (his ruling: "we can stage ANYTHING so we can stage a worksite without a power
// core, we simply cannot sign it ... we can offer a simple power staging but we dont have
// to force an instant signing"): whether this plot WOULD pass `swap_eligibility` once its
// staged assets apply. H1 requires power plus a worker for existing-worksite changes; a
// first clear requires power and permits zero workers with a warning. Never a claim that it is eligible NOW. `row.swap_eligibility.eligible === false`
// is the live refusal; this only decides whether the modal offers "Stage this build"
// instead of that refusal. The server re-derives the first-clear transaction from live facts
// plus the submitted staged overlay at checkout (checkout.js `confirmCheckoutWithWorksites`).
export function worksiteEligibleAfterStage(row) {
  if (!row) return false;
  if (!plotPoweredAfterStage(row)) return false;
  if (isFirstClear(row)) return true; // a first clear needs power only; it progresses once workers are seated
  const liveWorkers = Number(row.capacity?.worker_count) > 0;
  return liveWorkers || stagedWorkersForPlot(row);
}

// What the plot still lacks, live or staged, before a staged build can be signed ().
export function worksiteMissingForSigning(row) {
  const missing = [];
  if (!plotPoweredAfterStage(row)) missing.push('power');
  if (!isFirstClear(row) && !(Number(row?.capacity?.worker_count) > 0 || stagedWorkersForPlot(row))) missing.push('a worker');
  return missing;
}

// True while the plot is not yet live-eligible (H1). (maintainer: "it still does not work!!! The power core is
// added. And the button of worksites still doesnt let me select a worksite and stage it."; his ruling : "We
// can stage ANYTHING"): staging the build is always allowed then. The preview
// combines staged power/workers for Land 1.99 worksite changes; the legacy
// signing path waits for the fresh live eligibility read after asset moves.
export function worksiteStageOnly(row) {
  if (isFirstClear(row) && stagedEntriesForRow(row.deed_uid).length) return true;
  return !!(row?.swap_eligibility && row.swap_eligibility.eligible === false);
}

function clearDurationText(hours) {
  return hours < 48 ? `${Math.ceil(hours)} h` : `${num(hours / 24, 1)} days`;
}

function firstClearSubText(tile) {
  const req = Number(tile.clear_pp_required);
  const need = Number.isFinite(req) && req > 0 ? `${num(req / 1e6, 2)}M PP to clear` : 'first clear';
  const hours = Number(tile.time_hours);
  return Number.isFinite(hours) && hours > 0 ? `${need} · about ${clearDurationText(hours)}` : `${need} · no workers, no progress`;
}

function firstClearNoteHtml(row) {
  const refusal = row.swap_eligibility && row.swap_eligibility.eligible === false ? renderNotices([row.swap_eligibility.notice], 'op-state-notice') : '';
  return `<p class="ws-first-clear-note">First clear: the plot is cleared with the workers' base PP before the worksite produces.</p>${refusal}`;
}

function worksiteRateHtml(tile) {
  const rate = tile?.rate;
  if (!rate) return '';
  const harvestPp = rate.projected_harvest_pp;
  const isSps = rate.kind === 'pool_share';
  // with a measured pool rate the SPS tile shows SPS/hr like every other tile.
  const spsHourly = spsTileHourly(tile);
  const hero = spsHourly !== null
    ? num(spsHourly, Math.abs(spsHourly) < 1 ? 4 : 2)
    : isSps
    ? (harvestPp === null || harvestPp === undefined ? '—' : num(harvestPp, 0))
    : (rate.value === null || rate.value === undefined ? '—' : num(rate.value, Math.abs(rate.value) < 1 ? 4 : 2));
  const unit = spsHourly !== null ? 'SPS/hr' : isSps ? 'PP mining SPS' : (rate.unit || '');
  let sub = '';
  if (tile.is_current) sub = 'measured now';
  else if (spsHourly !== null) sub = `${num(harvestPp, 0)} Total PP · estimate`;
  else if (isSps) sub = 'pool share — no fixed rate';
  else if (harvestPp !== null && harvestPp !== undefined) sub = `${num(harvestPp, 0)} Total PP`;
  if (tile.first_clear) sub = firstClearSubText(tile);
  return `<div class="worksite-tile-rate">${hero} <span class="worksite-tile-rate-unit">${esc(unit)}</span></div>${sub ? `<div class="worksite-tile-rate-sub">${esc(sub)}</div>` : ''}`;
}

function worksiteTileArtHtml(target, terrain, overlay = '', fit = false) {
  const path = worksiteTileArtPath(target, terrain);
  if (!path) return `<div class="worksite-tile-art is-missing">${overlay}</div>`;
  if (fit) return `<div class="worksite-tile-art ws-building-art"><img src="${esc(path)}" alt="">${overlay}</div>`;
  return `<div class="worksite-tile-art${path.includes('/land/land199/') ? ' ws-art-square' : ''}"><img class="ws-option-art" src="${esc(path)}" alt="">${overlay}</div>`;
}

// the +100% land-type bonus pill, on the art of every tile that gets it here
// (`tile.land_bonus` is the plot's status, set server-side by the game's own rule).
function worksiteLandBonusHtml(tile) {
  const pills = [landBonusPill(tile), abilityBonusPill(tile)].filter(Boolean);
  return pills.length ? `<span class="worksite-tile-pills">${pills.join('')}</span>` : '';
}

// a worker's resource-match ability (e.g. Undying Miner's Bountiful Aura) that
// this worksite would switch on, or keeps on, for the whole plot.
function abilityBonusPill(tile) {
  const bonus = tile.ability_bonus;
  if (!bonus || !(bonus.rate > 0)) return '';
  const pct = `+${Math.round(bonus.rate * 100)}%`;
  const tip = {
    title: 'Worker ability bonus',
    body: `${bonus.holder} on this plot ${tile.is_current ? 'boosts' : 'would boost'} ${tile.worksite_name} production by ${pct} for every worker. Already counted in the rate below.`,
  };
  return `<span class="worksite-tile-land-bonus is-ability"${tipAttrs(tip)}>${pct} ${esc(bonus.holder)}</span>`;
}

function landBonusPill(tile) {
  if (!tile.land_bonus) return '';
  const status = tile.land_bonus.charAt(0).toUpperCase() + tile.land_bonus.slice(1);
  const tip = {
    title: 'Land-type bonus',
    body: `${status} plot: ${tile.worksite_name} ${tile.is_current ? 'gets' : 'would get'} +100% production here. Already counted in the rate below.`,
  };
  // the game's own deed-overview boost icon (hammer.svg) marks the land-type bonus.
  return `<span class="worksite-tile-land-bonus"${tipAttrs(tip)}><img class="worksite-tile-pill-icon" src="${ASSET_BASE}/land/hammer.svg" alt="" aria-hidden="true">+100% ${esc(status)}</span>`;
}

// The server computes Land 1.99 costs from required PP and the deed's TC value.
export const TC_SWAP_COST = 50; // Legacy rows without a server-computed cost.
export function worksiteTcCost(row) {
  return row && Object.hasOwn(row, 'worksite_tc_cost') ? row.worksite_tc_cost : TC_SWAP_COST;
}

// Factual flavour copy naming what each worksite actually does -- not
// fabricated game lore (this repo is bound for public release and lifting a
// third party's marketing prose would be a needless licensing question for a
// line of decoration), just the internal rules's own primary-sourced facts about each
// resource, written out rather than a claim about numbers -- the numbers stay
// in the rate block, which is the actual decision input.
// Lives in the tile's HOVER TOOLTIP (worksiteTileTooltipText() below), not
// on the tile face -- the modal must fit an entire plot's worksite grid on
// one FullHD screen with no scrolling, and a 3-4 sentence paragraph per tile
// was the largest single contributor to needing one.
// Gate document #109-#115 (): each tile says only what its own face does not
// the rate, the one fact that sets it apart, and where it is native -- with the icon of
// every resource and terrain it names (). Lines are built lazily so the icon paths
// resolve at render time.
const resIcon = (resource) => tipIcon(tooltipIconPath('resource', resource));
const terrainList = (terrains) => `Native: ${terrains.map((terrain) => `${tipIcon(tooltipIconPath('terrain', terrain))}${terrain}`).join(' · ')}`;
const WORKSITE_FLAVOUR = {
  grain: { lines: () => [`Rate 1 ${resIcon('grain')}Grain/hour per 50 PP`, 'Every worker eats Grain — run out and harvesting stalls.', terrainList(['Plains', 'River', 'Bog', 'Lake'])] },
  wood: { lines: () => [`Rate 1 ${resIcon('wood')}Wood/hour per 200 PP`, terrainList(['Swamp', 'Forest', 'Tundra', 'Jungle'])] },
  stone: { lines: () => [`Rate 1 ${resIcon('stone')}Stone/hour per 500 PP`, terrainList(['Desert', 'Canyon', 'Hills'])] },
  iron: { lines: () => [`Rate 1 ${resIcon('ore')}Ore/hour per 2,000 PP`, terrainList(['Mountain', 'Badlands', 'Caldera'])] },
  research: { lines: () => [`The only worksite that finds Totem Fragments`, 'Any terrain · eats all four base resources'] },
  sps: { lines: () => [`A share of the monthly ${resIcon('sps')}SPS pool, split by network mining PP — not a fixed rate`, 'Any terrain'] },
  aura: { lines: () => [`${resIcon('aura')}Aura for Artisan crafting`, 'Any terrain'] },
};

const statusIcon = (status) => tipIcon(tooltipIconPath('type', String(status || '').toLowerCase()));
const WORKSITE_EXTRA_LINES = {
  bonusGained: ({ status }) => `+100% ${statusIcon(status)}${status} land bonus, already in the rate`,
  bonusLost: ({ status, current_worksite }) => `Leaving ${current_worksite} loses its +100% ${statusIcon(status)}${status} land bonus`,
  permitUnknown: 'Needs an Aura Lab Permit — your balance is unknown',
  permitZero: (value) => `Needs an Aura Lab Permit — you hold ${value}`,
  permitHeld: (value) => `Needs an Aura Lab Permit — you hold ${value}`,
};

// The "Needs" row specifically: the resource ICONS `resourceIconHtml()` draws
// for the board's compact Worksite column, not the plain lowercase text join
// this used to be -- a name join reads as a wall of text once a tile needs
// all four base resources (Research/Shard Mine/Aura Lab), and this is
// exactly the row the maintainer flagged as needing real icons. Each icon still
// carries its own tooltip (from resourceIconHtml) so the row stays legible
// even without colour, and the surrounding <b> keeps right-alignment.
// each input icon explains what it costs -- the published rate and what that
// comes to on THIS plot. Wood/Stone/Iron: 0.005/0.002/0.0005 per PP per hour (Research
// Shard Mine; Aura Lab has the same inputs by the Aura Lab FAQ's own grouping). Grain
// the workers' food, 1 per 100 Base PP per hour, boosts excluded -- the same for every
// worksite, so the plot's own food cost is the figure.
const INPUT_RATE_PER_PP = { wood: 0.005, stone: 0.002, iron: 0.0005 };
function needsCostTip(resource, tile, row) {
  const label = resource.charAt(0).toUpperCase() + resource.slice(1);
  const icon = tooltipIconPath('resource', resource);
  if (resource === 'grain') {
    const food = Number(row?.grain_cost_per_hour);
    const onPlot = Number.isFinite(food) ? ` · ${num(food, food < 10 ? 2 : 0)} Grain/hr on this plot` : '';
    return { title: 'Grain cost', icon, body: `Workers eat 1 ${tipIcon(icon)}Grain per 100 Base PP per hour (boosts don't count)${onPlot}. Paid at each harvest.` };
  }
  const rate = INPUT_RATE_PER_PP[resource];
  if (!rate) return { title: `${label} cost`, icon, body: `Consumed every hour while this worksite harvests.` };
  const pp = Number(tile.is_current ? row?.harvest_pp : tile.rate?.projected_harvest_pp);
  const onPlot = Number.isFinite(pp) && pp > 0 ? ` · ${num(pp * rate, pp * rate < 10 ? 2 : 0)} ${label}/hr on this plot (${num(pp, 0)} Total PP)` : '';
  return { title: `${label} cost`, icon, body: `${rate} ${tipIcon(icon)}${label} per Total PP per hour${onPlot}. Paid at each harvest.` };
}

function worksiteTileNeedsRow(needsInputs, tile, row) {
  const icons = (needsInputs || []).map((r) => resourceIconHtml(r, null, needsCostTip(String(r).toLowerCase(), tile, row))).join('');
  return `<div class="worksite-tile-data-row"${tipAttrs({ title: 'Needs', body: 'Resources this worksite eats every hour to keep harvesting.', peer: 'worksite_needs' })}><span>Needs</span><b class="worksite-tile-needs-icons">${icons}</b></div>`;
}

// Everything that used to sit ON the tile face as its own block -- flavour
// paragraph, the SPS pool-share advisory, the deed_status_token_boost delta
// note, and the Aura permit note -- folded into ONE hover tooltip (point 5/7
// worksite-modal rework). Kept compact and non-duplicative with the confirm
// step (worksiteReviewHtml()): the auto-harvest warning and the 24h build
// duration live there, only once a target is actually picked, never here.
function worksiteTileTooltipText(tile) {
  const flavour = WORKSITE_FLAVOUR[tile.target];
  const parts = flavour ? [...flavour.lines()] : [];
  if (tile.ore_mix) parts.push(`Five ores, random at harvest: ${Object.entries(tile.ore_mix).map(([name, range]) => `${name} ${num(range.min, 2)}–${num(range.max, 2)}%`).join(' · ')}`);
  // Server-formatted, per-tile: whether swapping here gains or costs the
  // plot's own deed_status_token_boost land-type bonus (board.py attaches this
  // only when `dstb_delta` is non-zero, so it's the exception, not a line on
  // every tile) -- explains a hero number that jumped or dropped for a reason
  // other than the resource's own conversion rate.
  if (tile.dstb_notice?.code === 'worksite_swap_bonus_gained') {
    parts.push(WORKSITE_EXTRA_LINES.bonusGained(tile.dstb_notice.context || {}));
  } else if (tile.dstb_notice?.code === 'worksite_swap_bonus_lost') {
    parts.push(WORKSITE_EXTRA_LINES.bonusLost(tile.dstb_notice.context || {}));
  } else if (tile.dstb_notice) {
    parts.push(noticeMessage(tile.dstb_notice));
  }
  // Current tile: no permit line even for Aura -- it's already staffed, so
  // the permit question is moot (§3.2/§3.6).
  if (!tile.is_current && tile.requires_permit) parts.push(worksitePermitLineText(BOARD?.permit_balance));
  return { title: tile.worksite_name, items: parts.filter(Boolean).map((effect) => ({ name: '', effect })), peer: 'worksite_details' };
}

// L20-1-4: while the game-rules record says the Aura Lab worksite is live, the server puts the
// one announced line on the Aura Lab tile (`tile.aura_notice`); no notice, no markup at all.
function worksiteAuraNoticeHtml(tile) {
  if (!tile.aura_notice) return '';
  return `<div class="worksite-tile-note" role="note">${esc(noticeMessage(tile.aura_notice))}</div>`;
}

function worksiteTileHtml(tile, terrain, row = null) {
  const classes = ['worksite-tile'];
  if (tile.is_current) classes.push('is-current');
  const rows = [worksiteTileNeedsRow(tile.needs_inputs, tile, row)];
  if (tile.food_per_hour != null) rows.push(`<div class="worksite-tile-data-row"><span>Food</span><b>${num(tile.food_per_hour, 2)} Grain/hr</b></div>`);
  // the official five-ore ranges (whitepaper Mining Ores) at this plot's base PP; the split is random per harvest.
  if (tile.ore_mix) rows.push(`<div class="worksite-tile-data-row worksite-tile-ores"><span>Ores</span><b>${Object.entries(tile.ore_mix).map(([name, range]) => `${esc(name.charAt(0) + name.slice(1).toLowerCase())} ${num(range.min, 1)}–${num(range.max, 1)}%`).join(' · ')}</b></div>`);
  const rateTip = tile.is_current
    ? { title: 'Production rate', body: 'Measured from the game right now, on this plot.', peer: 'worksite_rate' }
    : spsTileHourly(tile) !== null
    ? { title: 'Production if built here', body: spsRateTipBody(spsRateNow()), peer: 'worksite_rate' }
    : { title: 'Production if built here', body: 'Projected for this plot · land bonus included when it applies.', peer: 'worksite_rate' };
  const tileTip = worksiteTileTooltipText(tile);
  const inner = `${tile.is_current ? '<div class="worksite-tile-badge">On this plot</div>' : '<div class="worksite-tile-check" aria-hidden="true">✓</div>'}
    <div class="worksite-tile-kind">Worksite</div><div class="worksite-tile-name">${esc(tile.worksite_name)}</div>
    ${worksiteTileArtHtml(tile.target, terrain, worksiteLandBonusHtml(tile), true)}
    ${worksiteProducesHtml(tile)}
    <div class="worksite-tile-rate-block"${tipAttrs(rateTip)}>${worksiteRateHtml(tile)}</div>
    <div class="worksite-tile-data">${rows.join('')}</div>${worksiteAuraNoticeHtml(tile)}`;
  // The current tile is the BASELINE, not an option -- rendered as a
  // non-interactive div (`aria-disabled`, no click handler), never a disabled
  // <button>, per the plan's §5.9 distinction between "not an option" and
  // "unavailable option". Every OTHER tile is a real, keyboard-reachable
  // <button> ( worksite-modal follow-up, maintainer: "Selecting another
  // worksite is not possible, zero clickability") -- clicking or
  // Enter/Space-ing it selects that target and enables Confirm; it never
  // broadcasts anything itself (Phase 4 owns the actual op). The tooltip
  // attributes go on this same outer element (never a wrapping div) so
  // hover/focus and click/select share one target, and so `[data-tip]`'s
  // closest()-based delegation still resolves the RATE block's own, more
  // specific tooltip first for anyone hovering that inner area.
  if (tile.is_current) {
    return `<div class="${classes.join(' ')}" data-worksite-target="${esc(tile.target)}" data-worksite-section="current" aria-disabled="true"${tipAttrs(tileTip)}>${inner}</div>`;
  }
  classes.push('worksite-tile-option');
  return optionTileHtml({ attributes: `data-worksite-action="select-tile" data-worksite-target="${esc(tile.target)}" aria-pressed="false"${tipAttrs(tileTip)}`, inner });
}

function worksiteModalState(row) {
  if (boardPlanningActive()) return 'choose';
  if (row.worksite_completion) return 'completion';
  // a plot that would pass H1 once its own staged power/worker moves confirm stays
  // "choose" -- tiles are clickable and the footer offers to stage the build, never the
  // dead-end refusal (the old "redundant pathway": tiles you could click but no sign button).
  if (row.swap_eligibility && row.swap_eligibility.eligible === false && !worksiteStageOnly(row)) return 'refused';
  return 'choose';
}

function worksitePlotBadgeHtml(row) {
  const { cls } = territoryCellHtml(row.territory, row.deed_uid);
  return `<span class="ch-plot-badge ${cls}">${esc(formatPlotLabel(row.plot))}</span>`;
}

function worksiteSubtitleText(row) {
  if (row.building) return [row.terrain, `${row.building.name} · level ${row.building.level}`].filter(Boolean).join(' · ');
  const worksite = String(row.worksite_type || '').trim();
  return [row.terrain, worksite || 'No worksite'].filter(Boolean).join(' · ');
}

function worksiteModalBodyHtml(row) {
  const completion = row.worksite_completion;
  if (completion) {
    const notice = catalogNotice('worksite_completion_ready', { worksite: completion.to_label, grain_cost: completion.grain_cost });
    return `<div class="hm-card"><section class="worksite-completion"><div class="worksite-completion-art">${worksiteTileArtHtml(completion.to, row.terrain)}</div><p class="worksite-completion-lead">${decorateResourceMentions(esc(noticeMessage(notice)))}</p></section></div>${worksiteSigningCardHtml(row)}`;
  }
  if (row.building) return manageBuildingHtml(row);
  const eligibility = row.swap_eligibility;
  const stageOnly = worksiteStageOnly(row);
  const refused = eligibility && eligibility.eligible === false && !isFirstClear(row) && !stageOnly;
  const tiles = refused ? '' : (row.swap_targets || []).filter(tile => !tile.is_current)
    .map(tile => worksiteTileHtml(tile, row.terrain, row)).join('');
  const showCatalog = !boardPlanningActive();
  const buildings = showCatalog ? availableBuildingTargets(row) : [];
  const options = `<section class="hm-card ws-tiles" data-worksite-section="options"><h3 class="hm-sec-h">Worksites and buildings</h3>`
    + worksiteGroupsHtml(tiles, showCatalog ? '' : buildingTilesHtml(row), currentStructureHtml(row))
    + (buildings.length ? `<section class="ws-catalog-worksites"><h3 class="hm-sec-h">Buildings</h3><div class="ws-catalog-grid">${buildings.map(target =>
      catalogBuildingCard(target, row, { compare: false })).join('')}</div></section>` : '')
    + (refused ? `<div class="worksite-modal-refusal">${renderNotices([eligibility.notice], 'op-state-notice')}</div>` : '') + '</section>';
  if (refused) return options + buildingSelectorHtml(row);
  const tail = stageOnly ? '' : isFirstClear(row)
    ? firstClearNoteHtml(row) + (row.worksite_tc_cost != null ? worksiteTcLineHtml(row) : '')
    : worksiteTcLineHtml(row);
  const signingHtml = !WORKSITE_MODAL_SELECTED ? ''
    : stageOnly ? worksiteStageNoticeHtml(row)
    : worksiteSigningCardHtml(row);
  // while staging is possible the red "no power ... then try again" refusal is not shown -- the staging card
  // (worksiteStageNoticeHtml) explains the Power Core way instead.
  return options + (selectedBuilding(row) ? buildingSelectorHtml(row) : `<section class="hm-card" data-worksite-section="details"><h3 class="hm-sec-h">${esc((row.swap_targets || []).find(t => t.target === WORKSITE_MODAL_SELECTED)?.worksite_name || 'Worksite details')}</h3>${tail}${signingHtml}</section>`);
}

// The "build instantly" opt-in, under the tiles. Disabled ONLY when the balance is known and
// insufficient -- an unknown balance stays enabled with a "balance: unknown" note.
function worksiteTcLineHtml(row) {
  const cost = worksiteTcCost(row);
  const balance = BOARD?.tc_balance;
  if (row.building && (row.workers || []).some(worker => Number(worker.slot) > WORKSITE_SLOT_LIMIT)) {
    return '<p>Remove workers from slots 6 and up before an instant build.</p>';
  }
  const short = cost == null || !!(balance && balance.value !== null && balance.value !== undefined && balance.value < cost);
  return `<label class="hm-check worksite-modal-tc${short ? ' is-off' : ''}"${tipAttrs({ title: 'Build instantly', body: 'Skips construction time using Time Crystals, spent only if you sign.', peer: 'worksite_controls' })}><input type="checkbox" aria-label="Build instantly with Time Crystals"${WORKSITE_MODAL_TC ? ' checked' : ''}${short ? ' disabled' : ''}><span class="worksite-modal-tc-text">${esc(worksiteTcLineText(balance, cost))}</span></label>`;
}

// ONE "Signing" card, like the Changes modal's -- the compact operation review without a
// button of its own (the footer signs), the server's notices (the auto-harvest warning, the Aura
// permit) as notice lines inside it, and the exact Hive operations behind a closed disclosure.
function worksiteSigningCardHtml(row) {
  const review = S.WORKSITE_MODAL_PREVIEW;
  const reviewHtml = renderOperationReview({ deed_uid: row.deed_uid }, review, { compact: true, footerSign: true, worksiteCompletion: Boolean(row.worksite_completion) });
  const noticeList = Array.isArray(review?.payload?.notices)
    ? review.payload.notices.filter((notice) => !row.worksite_completion || notice?.code !== 'worksite_completion_ready') : [];
  const notices = Array.isArray(noticeList) && noticeList.length ? `<div class="ws-notices">${renderNotices(noticeList, 'ws-notice')}</div>` : '';
  const marker = '<details class="op-c-details">';
  const body = notices && reviewHtml.includes(marker) ? reviewHtml.replace(marker, `${notices}${marker}`) : `${reviewHtml}${notices}`;
  return `<div class="hm-card ws-signing"><h3 class="hm-sec-h">Signing</h3>${body}</div>`;
}

// Existing-worksite changes still wait for live power/workers. first clears instead
// preview their staged Power Core/workers together with construction as one transaction.
function worksiteStageNoticeHtml(row) {
  const target = (row.swap_targets || []).find((tile) => tile.target === WORKSITE_MODAL_SELECTED);
  const name = target?.worksite_name || 'This worksite';
  // the card says
  // what the plot still needs and what each footer button does now (/).
  const missing = worksiteMissingForSigning(row);
  let lines;
  if (isFirstClear(row)) {
    lines = missing.length
      ? [`This plot has no ${missing.join(' and ')} yet.`,
        'Stage a Power Core first — use the Power Core button in the plot’s harvest box.',
        `You can already stage ${name} now; Changes keeps it until the Power Core can sign with it.`]
      : [`${name} is ready to sign with this plot’s staged changes.`,
        'Stage change adds it to Changes; the Power Core, workers, and first worksite will be one transaction.',
        'Signing sends one request for that one transaction.'];
    if (!(Number(row?.capacity?.worker_count) > 0 || stagedWorkersForPlot(row))) {
      lines.push('The build will not progress until workers are staked.');
    }
  } else {
    lines = missing.length
      ? [`This plot has no ${missing.join(' and ')} yet.`,
        missing.includes('power') ? 'Stage a Power Core first — use the Power Core button in the plot’s harvest box.' : 'Stage a worker on the plot first.',
        `You can already stage ${name} now: it waits in Changes and signs after the Power Core.`]
      : [`${name} can be built once your staged Power Core is on chain.`,
        'Stage change adds it to Changes — it signs later with your other staged changes: the Power Core first, then this build.',
        'Signing applies the Power Core first, then this build once the chain has confirmed it.'];
  }
  return `<div class="hm-card ws-signing"><h3 class="hm-sec-h">How this build signs</h3><p class="ws-stage-note">${lines.map((line) => esc(line)).join(' ')}</p></div>`;
}

function worksiteCostText(row, payload) {
  if (payload.kind === 'worksite_completion') {
    const grain = Number(row.worksite_completion?.grain_cost);
    return Number.isFinite(grain) ? `pays ${num(grain, grain < 10 ? 2 : 0)} Grain` : 'pays the Grain cost';
  }
  if (payload.first_clear && !payload.time_crystals) return 'no cost, first clear (time depends on base PP)';
  return payload.time_crystals ? `${payload.time_crystals} Time Crystals, starts immediately` : 'no cost, 24-hour build';
}

// The footer note: one line for the state the modal is in.
function worksiteFooterNote(row, review) {
  const state = worksiteModalState(row);
  if (state === 'refused') return 'This worksite cannot be changed right now';
  if (state === 'choose' && !WORKSITE_MODAL_SELECTED) return 'Select a worksite';
  if (worksiteStageOnly(row)) {
    return worksiteEligibleAfterStage(row)
      ? isFirstClear(row)
        ? 'Stage it for later, or sign now: Power Core, workers, and first worksite use one transaction.'
        : 'Stage it for later, or sign now: the staged Power Core first, then this build.'
      : `Stage it for later -- it can be signed once this plot has ${worksiteMissingForSigning(row).join(' and ') || 'power'}.`;
  }
  if (!review || review.loading) return 'Preparing the transaction…';
  if (review.error) return review.error;
  if (!keychainReady()) return 'Log in to sign.';
  const chunks = review.payload?.chunks || [];
  const ops = chunks.reduce((sum, chunk) => sum + (Array.isArray(chunk.operations) ? chunk.operations.length : 0), 0);
  return `${ops} operation${ops === 1 ? '' : 's'} in ${chunks.length} transaction${chunks.length === 1 ? '' : 's'} · ${worksiteCostText(row, review.payload)}`;
}

// The footer's sign button is operationSignButtonHtml() in the modal's global button style
// with the worksite click contract: 'broadcast'
// signs, a failed preview's "Try again" rebuilds it ('confirm' / 'complete').
// a stage-only pick gets its own plain button (`data-worksite-action="stage"`)
// there is no preview to arm it from, and it never touches Keychain.
// (maintainer: "there is only a close button. We need a stage change and sign with keychain button. Sign does it
// immediately, stage puts it up with all other staged changes for later."): a worksite choice always shows BOTH
// buttons -- "Stage change" (queued in Changes, signed later with everything else) and "Sign with Keychain" (now).
// Both wait for a picked worksite; Sign stays off while the plot cannot sign yet (no power or worker on chain).
function worksiteStageButtonHtml(picked, firstClear = false) {
  // a switched-off
  // button uses aria-disabled, not `disabled`, so its tooltip still shows on hover; the click handler ignores it.
  const body = firstClear
    ? 'Adds this build to Changes. Its Power Core, workers, and construction will sign in one transaction.'
    : 'Adds this build to Changes. It signs later together with your other staged changes, after any staged power and workers are confirmed.';
  return `<button type="button" class="hm-btn is-secondary worksite-modal-stage ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-worksite-action="stage"${picked ? '' : ' aria-disabled="true"'}${tipAttrs({ title: 'Stage change', body: picked ? body : 'First click one of the worksites above, then stage it.', peer: 'worksite_controls' })}>Stage change</button>`;
}

function worksiteSignButtonHtml(row, review) {
  const state = worksiteModalState(row);
  if (state === 'refused') return '';
  const picked = !!WORKSITE_MODAL_SELECTED;
  const signPair = sign => `<span class="wallet-sign-pair">${walletControlsHtml()}${sign}</span>`;
  if (worksiteStageOnly(row)) {
    // First clears combine staged Power Core/workers and construction. Existing changes
    // retain their live-state, sequential signing path.
    if (worksiteEligibleAfterStage(row)) {
      return `${worksiteStageButtonHtml(picked, isFirstClear(row))}${signPair(`<button type="button" class="hm-btn is-primary worksite-modal-confirm ceres-btn ceres-btn--primary" data-control-density="comfortable" data-worksite-action="stage-and-sign"${picked && walletReady() ? '' : ' aria-disabled="true"'}${tipAttrs({ title: `Sign with ${walletName()}`, body: picked ? 'Signs this first clear now: Power Core, workers, and worksite construction in one transaction.' : 'First click one of the worksites above, then sign it.', peer: 'worksite_controls' })} data-control-case="commit">${COMMIT_ICON}${walletSignLabelHtml()}</button>`)}`;
    }
    const missing = worksiteMissingForSigning(row);
    const why = `This plot cannot sign a build yet -- it has no power or no worker on chain${missing.length ? ` (still needs ${missing.join(' and ')})` : ''}. Stage it instead; it signs after them.`;
    return `${worksiteStageButtonHtml(picked, isFirstClear(row))}${signPair(`<button type="button" class="hm-btn is-primary worksite-modal-confirm ceres-btn ceres-btn--primary" data-control-density="comfortable" aria-disabled="true"${tipAttrs({ title: `Sign with ${walletName()}`, body: why, peer: 'worksite_controls' })}>${walletSignLabelHtml()}</button>`)}`;
  }
  if (state === 'choose') {
    // Live-eligible plot: both ways are open once a worksite is picked.
    const signHtml = operationSignButtonHtml({ deed_uid: row.deed_uid }, picked ? review : null, { surface: 'worksite' });
    return `${worksiteStageButtonHtml(picked, isFirstClear(row))}${signPair(signHtml)}`;
  }
  const armed = state === 'completion' || !!WORKSITE_MODAL_SELECTED;
  return signPair(operationSignButtonHtml({ deed_uid: row.deed_uid }, armed ? review : null, { surface: state === 'completion' ? 'worksite-completion' : 'worksite' }));
}

// signs a staged worksite build headlessly (no modal open) once the checkout's own
// signing step has decided it is ready -- built and verified through the SAME preview
// allowlist/Keychain gate the modal itself uses (`requestWorksitePreview`
// `requestBroadcastThroughGate`, `verifyWorksiteBroadcast`); never a client-built op.
// Returns `{ok:true}` once the signature is durably queued (the transaction pill reports
// confirmation from there on, exactly like the modal's own path -- `verifyWorksiteBroadcast`
// is fired the same way), or `{ok:false, reason}` when it could not even be sent, so the
// caller (checkout.js) leaves the build staged with that reason -- nothing is lost.
export async function prepareStagedWorksiteBuild(row, target, timeCrystals = 0) {
  await requestWorksitePreview(row, target, timeCrystals);
  const preview = S.WORKSITE_MODAL_PREVIEW;
  if (!preview?.payload) throw new Error(preview?.error || 'Could not build the worksite transaction.');
  const chunk = preview.payload.chunks[0];
  chunk.whatText = worksiteWhatText(row, preview.payload);
  return { row, account: preview.payload.account, chunk, actionId: preview.actionId || null };
}

function worksiteEconomicVector(operations) {
  return JSON.stringify(operations.map(([kind, body]) => {
    const payload = JSON.parse(body.json);
    delete payload.n;
    return [kind, { ...body, json: payload }];
  }));
}

export async function signStagedWorksiteBuild(row, target, timeCrystals = 0, prepared = null, envelope = null) {
  if (!keychainReady()) return { ok: false, reason: 'Log in to sign.' };
  // `target` is the caller's copy; the other device may have chosen another building meanwhile.
  const terms = reviewedAs(`b:${row.deed_uid}`, { kind: null, target, timeCrystals: timeCrystals === 50 ? 50 : 0 });
  try {
    // Caller plans and envelopes may have survived another handoff or a restored preview.
    // Build the operation and its envelope together for this wallet invocation.
    const plan = target == null ? await prepareWorksiteCompletion(row)
      : await prepareStagedWorksiteBuild(row, target, timeCrystals);
    const { chunk } = plan;
    chunk.worksiteCompletion = plan.payload?.kind === 'worksite_completion';
    if (prepared && worksiteEconomicVector(prepared.chunk.operations) !== worksiteEconomicVector(chunk.operations)) {
      return { ok: false, reason: 'The worksite terms changed. Review the fresh build before signing.' };
    }
    const freshEnvelope = (await prepareSigningBatch(plan.account, [chunk.operations], 'Posting', {
      runId: `worksite-${row.deed_uid}-${Date.now()}`, runKind: 'plan',
    }))?.[0] || null;
    const actionId = plan.actionId || prepared?.actionId || (prepared?.chunk?.operations
      ? confirmationState(plan.account, prepared.chunk.operations)?.actionId || null : null);
    stepChangesItem(`worksite:${row.deed_uid}`, 'wallet', '', { operations: chunk.operations });
    const broadcast = await requestSignatureThroughGate(plan.account, chunk.operations, () => {}, 'Posting', freshEnvelope,
      { actionId, ...(target == null ? {} : { staged: { ids: [`b:${row.deed_uid}`], reviewed: terms } }) });
    stepChangesItem(`worksite:${row.deed_uid}`, 'sent', '', { txId: broadcast.txId });
    broadcast.submitted.then(result => {
      chunk.inclusionBlock = result.blockNum;
      return verifyWorksiteBroadcast(row.deed_uid, chunk, result.txId);
    }).catch(error => {
      if (error.broadcasted !== false) return verifyWorksiteBroadcast(row.deed_uid, chunk, broadcast.txId);  // the chain decides
      return reportWorksiteVerdict(row.deed_uid, chunk, broadcast.txId, {
        tone: 'danger', title: 'Worksite transaction not sent', detail: error.message, phase: 'refused', state: 'is-failed',
      });
    });
    return { ok: true, txId: broadcast.txId, queued: broadcast.queued };
  } catch (error) {
    if (error?.inclusionUnobserved || error?.ambiguousBroadcast) {
      stepChangesItem(`worksite:${row.deed_uid}`, 'unknown', error.message, error.txId ? { txId: error.txId } : {});
      return { ok: false, open: true, reason: error.message || 'Broadcast inclusion was not observed -- check the transaction pill before retrying.' };
    }
    return { ok: false, reason: error?.message || String(error) };
  }
}

// writes the pick into CERES_STAGED_WORKSITES and closes the modal -- no server
// call, no Keychain. The real op is built and signed later, at the checkout's own signing
// step, against live facts (checkout.js `confirmCheckoutWithWorksites`).
export function stageThisWorksiteBuild(row, target) {
  if (!mayStage()) return false;
  const overlay = document.getElementById('worksite-modal-overlay');
  const tile = (row.swap_targets || []).find((item) => item.target === target);
  const tcChecked = !!overlay?.querySelector('.worksite-modal-tc input')?.checked;
  const staged = stageWorksiteBuild(row.deed_uid, {
    target,
    targetLabel: tile?.worksite_name || target,
    timeCrystals: tcChecked ? worksiteTcCost(row) : 0,
    firstClear: isFirstClear(row),
  });
  if (!staged) {
    stageToast('This worksite build is already in flight. Wait for confirmation before changing it.', true);
    return false;
  }
  closeWorksiteModal();
  updateMountedRow(row.deed_uid);
  return true;
}

function renderWorksiteFooter(overlay, row = worksiteModalRow(overlay)) {
  if (!overlay || !row) return;
  const navigation = overlay.querySelector('[data-structure-navigation]');
  const viewName = overlay.dataset.structureView;
  const schedule = overlay.querySelector('[data-order-schedule]');
  if (schedule) schedule.hidden = BUILDING_MODE !== 'place';
  navigation.innerHTML = overlay.dataset.screen === 'orders' || boardPlanningActive() || row.worksite_completion ? ''
    : buildingInProgress(row) ? ''
    : row.building && viewName === 'overview' ? structureSwitchButton('Switch structure', 'switch')
    : !row.building && viewName === 'build' ? structureSwitchButton('Back to structures', 'switch')
    : !row.building && viewName === 'switch' && (row.swap_targets || []).some(target => target.is_current)
      ? structureSwitchButton('Back to worksite', 'overview') : '';
  if (overlay.dataset.screen === 'orders') {
    const draftNote = overlay.querySelector('[data-order-plan-entry-note]');
    if (BUILDING_MODE !== 'place' && draftNote) orderPlanNote(overlay, '');
    const note = overlay.querySelector('[data-worksite-note]');
    const summary = overlay.querySelector('[data-order-summary]');
    if (summary) summary.hidden = BUILDING_MODE === 'claim';
    const wholeQueue = BUILDING_MODE === 'claim' && overlay.dataset.queueScope === 'plot';
    if (note && !(BUILDING_MODE === 'place' && overlay.dataset.orderSigning === 'true')) note.textContent = wholeQueue ? 'Showing all orders on this plot. Claim your own completed orders from Harvest.'
      : BUILDING_MODE === 'claim' ? 'Claiming collects completed orders across your buildings.' : 'Check the total cost. Your wallet will ask for Active approval.';
    const sign = overlay.querySelector('[data-worksite-sign]');
    if (sign) sign.innerHTML = wholeQueue ? '' : buildingActionsHtml(row);
    updateOrderSigning(overlay);
    if (BUILDING_MODE === 'place') updateOrderCosts(overlay, row); // the new buttons take their state from the staged orders
    return;
  }
  const view = overlay.dataset.structureView;
  if (!boardPlanningActive() && pendingWorksiteConstruction(row)) {
    const review = S.WORKSITE_MODAL_PREVIEW;
    const stagedOverflow = stagedEntriesForRow(row.deed_uid).some(entry => entry.group_id === 'worker' && entry.slot_index >= WORKSITE_SLOT_LIMIT);
    const hasOverflow = overflowRemovals(row).length > 0 || stagedOverflow;
    overlay.querySelector('[data-worksite-note]').textContent = row.worksite_completion
      ? hasOverflow ? 'Sign the worker removals in Changes first.' : worksiteFooterNote(row, review) : '';
    overlay.querySelector('[data-worksite-sign]').innerHTML = row.worksite_completion && !hasOverflow ? worksiteSignButtonHtml(row, review) : '';
    return;
  }
  const hasWorksite = !row.building && (row.swap_targets || []).some(target => target.is_current);
  const switchable = !row.worksite_completion && !boardPlanningActive() && (row.building || hasWorksite);
  if (switchable && (view === 'overview' && hasWorksite || view === 'switch' && row.building)) {
    const replacement = view === 'switch' ? overlay.dataset.replacement : '';
    const review = S.WORKSITE_MODAL_PREVIEW;
    overlay.querySelector('[data-worksite-note]').textContent = WORKSITE_MODAL_SELECTED
      ? review?.error || (review?.loading ? 'Preparing the replacement…' : '')
      : replacement ? 'Use Repurpose on the plot in Splinterlands.' : '';
    overlay.querySelector('[data-worksite-sign]').innerHTML = view === 'switch'
      ? structureSwitchButton('Back to building', 'overview') + (WORKSITE_MODAL_SELECTED
        ? `<span class="wallet-sign-pair">${walletControlsHtml()}${operationSignButtonHtml({ deed_uid: row.deed_uid }, review, { surface: 'worksite' })}</span>`
        : replacementActionHtml(row, replacement))
      : structureSwitchButton('Switch structure', 'switch');
    return;
  }
  if (boardPlanningActive()) {
    const note = overlay.querySelector('[data-worksite-note]');
    if (note) note.textContent = 'Planned only; nothing is signed';
    const sign = overlay.querySelector('[data-worksite-sign]');
    if (sign) sign.innerHTML = '<button type="button" class="ceres-btn ceres-btn--primary" data-plan-structure-save>Save in setup</button>';
    return;
  }
  const review = S.WORKSITE_MODAL_PREVIEW;
  const note = overlay.querySelector('[data-worksite-note]');
  if (note) {
    note.innerHTML = selectedBuilding(row) ? 'Review costs before signing.' : row.building ? '' : decorateResourceMentions(esc(worksiteFooterNote(row, review)));  // icon after the resource name
    note.className = `hm-note${review?.error ? ' is-danger' : ''}`;
  }
  const sign = overlay.querySelector('[data-worksite-sign]');
  if (sign) sign.innerHTML = (selectedBuilding(row) || row.building) ? buildingActionsHtml(row) : worksiteSignButtonHtml(row, review);
}

// The Time Crystal footer line -- "zero time crystals" (maintainer's report) was never
// a display bug in the number itself, it was that no balance was ever wired up at
// all: the checkbox's label was a hardcoded "(read-only preview)" string with no
// balance anywhere in it. `tcBalance` is `BOARD.tc_balance` (`{value, ...}` or
// null, fetched server-side during capture -- see `ceres/capture.py`), NEVER
// `row.time_crystal_value`, which is a per-deed valuation field, not the player's
// wallet balance. An honest "unknown" beats a silent zero when the fetch hasn't
// run yet or failed (same rule as everywhere else in this modal).
function worksiteTcLineText(tcBalance, cost = TC_SWAP_COST) {
  if (cost == null) return "Instant-build Time Crystal cost unavailable. Close and reopen this plot.";
  if (!tcBalance || tcBalance.value === null || tcBalance.value === undefined) {
    return `Build instantly with Time Crystals — ${cost} TC. Balance: unknown.`;
  }
  const value = num(tcBalance.value, 2);
  if (tcBalance.value < cost) {
    return `Build instantly with Time Crystals — ${cost} TC. Balance: ${value} — not enough for ${cost} TC.`;
  }
  return `Build instantly with Time Crystals — ${cost} TC. Balance: ${value}.`;
}

// The Aura Lab tile's Permit note -- `permitBalance` is `BOARD.permit_balance`
// (`{value, ...}` or null, fetched server-side during capture alongside
// `tc_balance` -- see `ceres/capture.py::_permit_balance`). `PERMIT.AL` is
// account-bound and required to build or change into an Aura Lab; an honest
// "unknown" beats a silent zero when the fetch hasn't run yet or failed (same
// rule as `worksiteTcLineText` above).
function worksitePermitLineText(permitBalance) {
  // L20-1-7: after the buildings release the permit is gone by design -- no line, no error, no zero.
  if (permitBalance?.status === 'ended') return '';
  if (!permitBalance || permitBalance.value === null || permitBalance.value === undefined) {
    return WORKSITE_EXTRA_LINES.permitUnknown;
  }
  const value = num(permitBalance.value, 0);
  if (permitBalance.value < 1) {
    return WORKSITE_EXTRA_LINES.permitZero(value);
  }
  return WORKSITE_EXTRA_LINES.permitHeld(value);
}

// Visually select a tile (button element, not the current-worksite div) and re-render the
// footer for it. Re-run on every click so re-selecting a different tile moves the selected
// state rather than accumulating it.
export function selectWorksiteTile(overlay, target) {
  if (target && target !== WORKSITE_MODAL_SELECTED) { BUILDING_ACTION_REVIEW = null; BUILDING_REVIEW_TOKEN += 1; }
  WORKSITE_MODAL_SELECTED = target;
  overlay.querySelectorAll('.worksite-tile-option').forEach((el) => {
    const selected = el.dataset.l199Building ? !target && selectedBuilding(worksiteModalRow(overlay))?.name === el.dataset.l199Building && selectedBuilding(worksiteModalRow(overlay))?.level === Number(el.dataset.l199TileLevel) : el.dataset.worksiteTarget === target;
    el.classList.toggle('is-selected', selected);
    el.setAttribute('aria-pressed', selected ? 'true' : 'false');
  });
  renderWorksiteFooter(overlay);
}

// the harvest box's Feed-workers button (a finished build) -- it must not silently no-op
// when the board's own captured `worksite_completion` is absent, which happens whenever the
// countdown reached zero while THIS page was already open. A live per-plot read (: never a
// cached/stale fact) decides whether the game is actually ready before the modal opens.
export async function openWorksiteFeedModal(deedUid) {
  const row = BOARD?.plots?.find((plot) => plot.deed_uid === deedUid);
  if (row) return openWorksiteModal(row);
}

export async function openBuildingOrdersModal(row, { queue = false, orderId, wholePlot = false, onClose = null } = {}) {
  if (!row?.building || row.is_construction || boardPlanningActive()) return;
  await openWorksiteModal(row, { screen: 'orders' });
  const ordersOverlay = document.getElementById('worksite-modal-overlay');
  if (ordersOverlay?.hidden || ordersOverlay?.dataset.deedUid !== row.deed_uid) return;
  if (queue) {
    returnFromPlanQueue = onClose;
    if (wholePlot) ordersOverlay.dataset.queueScope = 'plot';
    if (orderId != null) ordersOverlay.dataset.focusOrder = String(orderId);
    ordersOverlay.querySelector('[data-work-order-view="claim"]')?.click();
    return;
  }
  checkDraftQueue(ordersOverlay, row);
}

function readReadyOrderCount(overlay, row) {
  refreshWorkOrderQueue(row.deed_uid, { force: true }).then(orders => {
    if (overlay.hidden || overlay.dataset.deedUid !== row.deed_uid) return;
    const count = overlay.querySelector('[data-ready-order-count]');
    const ready = orders.filter(order => order.status === 1).length;
    if (count) count.textContent = ready ? ` · ${ready} ready` : '';
  }).catch(() => {});
}

async function refreshSavedSpecialties(row, overlay, openId) {
  const building = row.building;
  if (!building?.can_specialize || Array.isArray(building.specializations) || boardPlanningActive()) return;
  const current = () => openId === worksiteOpenId && !overlay.hidden
    && worksiteModalRow(overlay)?.building === building;
  const formState = () => [...overlay.querySelectorAll('[data-order-symbol], [data-order-qty], [data-order-target-net], [data-order-source], [data-order-dest]')].map(el => `${el.value}|${el.checked}`).join();
  const opened = formState();
  const note = overlay.querySelector('[data-building-preview-note]');
  if (overlay.dataset.screen === 'orders' && note) note.textContent = 'Checking saved specializations…';
  try {
    const response = await fetch(playerQueryAppend(`/api/plots/${encodeURIComponent(row.deed_uid)}/expand`), { method: 'POST' });
    if (!response.ok) throw new Error('Could not load building specializations.');
    const { building: refreshed } = await response.json();
    if (!current()) return;
    if (refreshed?.name !== building.name || refreshed.level !== building.level
        || !Array.isArray(refreshed.specializations)) throw new Error('Saved specializations are unavailable.');
    building.specializations = refreshed.specializations;
    if (note?.textContent === 'Checking saved specializations…') note.textContent = '';
    const untouched = formState() === opened;
    renderWorksiteModalBody(row);
    // Only now are the recipes known, so only now can the building get its remembered order back.
    if (untouched && !orderDraftId && overlay.querySelector('[data-order-qty]')) { restoreOrderForm(overlay, row); updateOrderCosts(overlay, row); }
  } catch {
    if (!current()) return;
    const status = overlay.querySelector('[data-specialties-status]') || note;
    if (status) status.textContent = 'Could not load saved specializations. Reopen this screen to retry.';
  }
}

export async function openWorksiteModal(row, { screen = 'structure' } = {}) {
  if (!row) return;
  if (screen === 'orders' && (!row.building || row.is_construction || boardPlanningActive())) return;
  if (row.pending_change?.building && !boardPlanningActive()) return; // a building in progress: nothing can change until it is built
  const isConstruction = row.is_construction || row.harvest?.state === 'construction' || row.pending_change?.kind === 'worksite_change';
  if (!boardPlanningActive() && !row.worksite_completion && isConstruction) {
    try {
      const data = await refreshPlotHarvest(row.deed_uid, { force: true });
      const completion = data?.projection?.worksite_completion;
      if (data?.projection?.source === 'fresh' && completion) row.worksite_completion = completion;
    } catch (_) {
      return;
    }
  }
  if (screen !== 'orders' && !row.building && !pendingWorksiteConstruction(row)
      && !row.swap_targets?.length && !row.worksite_completion && !row.building_targets?.length) return;
  ensureWorksiteModalOverlay();
  const overlay = document.getElementById('worksite-modal-overlay');
  forgetOrderDraft();
  returnFromPlanQueue = null;
  overlay.dataset.screen = screen;
  if (screen === 'orders') {
    stepScreenStyles();   // the signing box
    forgetWorkOrderQueue(row.deed_uid);
    readReadyOrderCount(overlay, row);
  }
  delete overlay.dataset.queueScope;
  delete overlay.dataset.focusOrder;
  overlay.dataset.structureView = 'overview';
  delete overlay.dataset.replacement;
  const openId = ++worksiteOpenId;
  WORKSITE_MODAL_RETURN_FOCUS = document.activeElement;
  overlay.dataset.deedUid = row.deed_uid;
  delete overlay.dataset.orderSigning;
  overlay.querySelector('[data-order-plan-entry-note]').textContent = '';
  setOrderSigningProgress(overlay, null);
  buildingForm = null;
  // Nothing is inherited from a previous modal session; the kept staged choice is account plan state.
  S.WORKSITE_MODAL_PREVIEW = null;
  S.WORKSITE_MODAL_LAST_VERIFY = null;
  WORKSITE_MODAL_SELECTED = keptStagedWorksiteTarget(row);
  if (boardPlanningActive()) WORKSITE_MODAL_SELECTED = boardPlanningPlan()?.structures?.[String(row.deed_uid)]?.kind === 'worksite'
    ? boardPlanningPlan().structures[String(row.deed_uid)].target : null;
  if (boardPlanningActive()) {
    clearPlanningBuildingPreview(row);
    const saved = boardPlanningPlan()?.structures?.[String(row.deed_uid)];
    if (saved?.kind === 'building') previewPlanningBuildingPick(row, saved.target, saved.level);
  }
  WORKSITE_MODAL_TC = false;
  BUILDING_ACTION_REVIEW = null;
  BUILDING_REVIEW_TOKEN += 1;
  BUILDING_MODE = screen === 'orders' ? 'place' : 'construct';
  WORKSITE_PREVIEW_TOKEN += 1;
  const state = worksiteModalState(row);
  const panel = overlay.querySelector('.worksite-modal-panel');
  if (panel) panel.dataset.worksiteState = state;
  const title = screen === 'orders' ? 'Work orders' : pendingWorksiteConstruction(row) && state !== 'completion'
    ? 'Manage worksite construction' : state === 'completion' ? WORKSITE_MODAL_TITLE[state]
      : row.building ? 'Manage building' : isFirstClear(row) ? 'Choose worksite' : WORKSITE_MODAL_TITLE[state];
  overlay.querySelector('#worksite-modal-title').innerHTML = `${esc(title)} ${worksitePlotBadgeHtml(row)}`;
  overlay.querySelector('.worksite-modal-sub').textContent = screen !== 'orders' && row.building ? (row.terrain || '') : worksiteSubtitleText(row);
  overlay.querySelector('.worksite-modal-body').innerHTML = worksiteBodyForMode(row);
  initWorksiteControls(overlay, row);
  if (overlay.querySelector('[data-order-qty]')) { restoreOrderForm(overlay, row); updateOrderCosts(overlay, row); }
  applyPlanningModalMode(overlay);
  retryBackgroundLayers(overlay);
  // the SPS tile fills in its SPS/hr once the pool rate arrives; never blocks the open.
  const spsTile = (row.swap_targets || []).find((tile) => tile.rate?.kind === 'pool_share');
  if (screen !== 'orders' && !row.building && spsTile && !boardPlanningActive()) {
    const shown = spsTileHourly(spsTile);
    loadSpsRate().then(() => { if (openId === worksiteOpenId && spsTileHourly(spsTile) !== shown) renderWorksiteModalBody(row); });
  }
  selectWorksiteTile(overlay, WORKSITE_MODAL_SELECTED);
  overlay.hidden = false;
  // One step: a ready worksite's Grain payment is prepared at once; the footer button pays and signs.
  if (state === 'completion' && !boardPlanningActive()) requestWorksiteCompletionPreview(row);
  // A built plot opens on its current building with no tiles yet, so focus falls back to Close.
  const focusTarget = (state === 'choose' && overlay.querySelector('.worksite-tile-option')) || overlay.querySelector('.harvest-x');
  focusTarget?.focus();
  await refreshSavedSpecialties(row, overlay, openId);
}

// "Set minimum net amount" is always preselected: an earlier order shows what it brings, and its size stays the same.
function fillWorkOrderForm(overlay, row, body, savedMinimum = null) {
  const { qty, net } = savedMinimum === null ? asMinimum(row, body) : { qty: savedMinimum, net: true };
  for (const [field, value] of Object.entries({ symbol: body.symbol, qty, tc: body.time_crystals || 0,
    source: body.source_region_uid || row.region, dest: BLUEPRINT_SYMBOL.test(body.symbol) ? row.region : body.dest_region_uid || row.region })) {
    const input = overlay.querySelector(`[data-order-${field}]`);
    if (!input) continue;
    if (input.options && value && ![...input.options].some(option => option.value === value)) {
      throw new Error('This order uses a recipe or region that is no longer available.');
    }
    input.value = value ?? '';
    if (input.options) syncCustomSelect(input);
  }
  overlay.querySelector('[data-order-target-net]').checked = net;
  overlay.querySelector('[data-order-use-tc]').checked = Number(body.time_crystals) > 0;
  updateOrderCosts(overlay, row);
}

async function checkDraftQueue(overlay, row) {
  const funding = overlay.querySelector('[data-order-funding]');
  const note = overlay.querySelector('[data-worksite-note]');
  if (!funding) return;
  funding.dataset.queueFull = 'true';
  funding.dataset.queueChecking = 'true';
  updateOrderSigning(overlay);
  try {
    const queue = await refreshWorkOrderQueue(row.deed_uid, { force: true, wholePlot: true });
    if (overlay.hidden || overlay.dataset.deedUid !== row.deed_uid || !funding.isConnected) return;
    const limit = row.building.queue_slots;
    if (!Number.isInteger(limit)) throw new Error('Queue limit unavailable.');
    const used = usedQueueSlots(queue);
    funding.dataset.queueFull = String(used >= limit);
    funding.dataset.queueChecking = 'false';
    updateOrderCosts(overlay, row);
    updateOrderSigning(overlay);
    return queue;
  } catch (error) {
    if (funding.isConnected && note) note.textContent = error.message || 'Could not check the queue.';
    if (funding.isConnected) {
      funding.dataset.queueChecking = 'failed';
      updateOrderSigning(overlay);
    }
  }
}

export async function reviewBuildingGoal(goal) {
  const account = BOARD?.player;
  const row = BOARD?.plots.find(plot => plot.deed_uid === goal.deedUid);
  if (!row) throw new Error('This building goal’s plot is unavailable.');
  if (!row.building_targets?.length) {
    const response = await fetch(playerQueryAppend(`/api/plots/${encodeURIComponent(goal.deedUid)}`), { cache: 'no-store' });
    if (!response.ok) throw new Error('Couldn’t load the building details. Try reviewing the goal again.');
    const { building_targets } = await response.json();
    if (BOARD?.player !== account || !BOARD.plots.includes(row)) throw new Error('The Board changed. Reopen this plan to continue.');
    row.building_targets = building_targets;
  }
  const target = row?.building_targets?.find(item => item.level === goal.body.target_level
    && (item.shorthand || String(item.name).toLowerCase().replaceAll(' ', '_')) === goal.body.bldg_type);
  if (!target || row.is_construction || target.level !== (row.building ? Number(row.building.level) + 1 : 1)) {
    throw new Error('This upgrade is no longer available. Open Manage Building to choose the current level.');
  }
  S.CERES_CHECKOUT_OPEN = false;
  renderCheckoutSurface();
  await openWorksiteModal(row);
  WORKSITE_MODAL_SELECTED = null;
  previewBuildingPick(row, target.name, target.level);
  buildingForm = { ...goal.body, target: target.name, level: target.level };
  const overlay = document.getElementById('worksite-modal-overlay');
  renderWorksiteModalBody(row);
  renderWorksiteFooter(overlay, row);
  overlay.querySelector('[data-building-preview]')?.focus();
}

export async function openRepeatWorkOrder(row, body) {
  if (boardPlanningActive()) throw new Error('Exit Board Planning to repeat a live work order.');
  const account = BOARD?.player;
  const expectedOpenId = worksiteOpenId + 1;
  await openWorksiteModal(row, { screen: 'orders' });
  const overlay = document.getElementById('worksite-modal-overlay');
  if (BOARD?.player !== account || worksiteOpenId !== expectedOpenId || !overlay || overlay.hidden
      || overlay.dataset.deedUid !== row.deed_uid || overlay.dataset.screen !== 'orders'
      || BUILDING_MODE !== 'place' || !overlay.querySelector('[data-order-symbol]')) return;
  fillWorkOrderForm(overlay, row, body);
  await checkDraftQueue(overlay, row);
}

export async function reviewDraftWorkOrder(draft) {
  if (draft.submission) throw new Error('Resume this order from Changes to check its pending transaction.');
  const row = BOARD?.plots.find(plot => plot.deed_uid === draft.deedUid);
  if (!row?.building || row.is_construction) {
    throw new Error('This work order’s building is unavailable.');
  }
  S.CERES_CHECKOUT_OPEN = false;
  renderCheckoutSurface();
  await openWorksiteModal(row, { screen: 'orders' });
  const overlay = document.getElementById('worksite-modal-overlay');
  fillWorkOrderForm(overlay, row, draft.body, draft.minNet ?? null);
  orderDraftId = draft.id;
  orderDraftEditing = Boolean(draft.id);
  updateOrderCosts(overlay, row);
  await checkDraftQueue(overlay, row);
}

export function closeWorksiteModal() {
  clearTimeout(orderFundingTimer);
  orderFundingRequest?.abort();
  worksiteOpenId += 1;
  const overlay = document.getElementById('worksite-modal-overlay');
  const row = overlay ? worksiteModalRow(overlay) : null;
  if (row) clearPlanningBuildingPreview(row);
  if (overlay) overlay.hidden = true;
  WORKSITE_MODAL_SELECTED = null;
  BUILDING_ACTION_REVIEW = null;
  BUILDING_REVIEW_TOKEN += 1;
  WORKSITE_MODAL_TC = false;
  BUILDING_MODE = row?.building && Number(row.building.level) >= 5 ? 'place' : 'construct';
  WORKSITE_PREVIEW_TOKEN += 1; // a preview still in flight for this session is dropped on arrival
  S.WORKSITE_MODAL_PREVIEW = null;
  if (WORKSITE_MODAL_RETURN_FOCUS && typeof WORKSITE_MODAL_RETURN_FOCUS.focus === 'function') WORKSITE_MODAL_RETURN_FOCUS.focus();
  WORKSITE_MODAL_RETURN_FOCUS = null;
  const returnToPlan = returnFromPlanQueue;
  returnFromPlanQueue = null;
  returnToPlan?.();
}

export function worksiteModalIsOpen() {
  const overlay = document.getElementById('worksite-modal-overlay');
  return !!overlay && !overlay.hidden;
}

// Re-renders the modal body from the CURRENT WORKSITE_MODAL_PREVIEW state and re-applies the
// tile selection (which a raw `.innerHTML =` replacement would otherwise wipe) plus the footer.
// No-op if the modal isn't open for this plot (a stale async response after Close/Escape).
export function renderWorksiteModalBody(row) {
  const overlay = document.getElementById('worksite-modal-overlay');
  if (!overlay || overlay.hidden || overlay.dataset.deedUid !== row.deed_uid) return;
  if (overlay.querySelector('.worksite-modal-panel')?.dataset.worksiteState === 'cancel') {
    renderWorksiteCancelBody(row);
    return;
  }
  const scroller = overlay.querySelector('.hm-body');
  const scrollTop = scroller?.scrollTop || 0;
  const orderFields = overlay.dataset.screen === 'orders'
    ? ['symbol', 'qty', 'target-net', 'use-tc', 'tc', 'source', 'dest'].map(field => {
      const selector = `[data-order-${field}]`;
      const input = overlay.querySelector(selector);
      return [selector, input?.value, input?.checked];
    }) : [];
  overlay.querySelector('.worksite-modal-body').innerHTML = worksiteBodyForMode(row);
  for (const [selector, value, checked] of orderFields) {
    const input = overlay.querySelector(selector);
    if (!input || value === undefined) continue;
    if (input.type === 'checkbox') input.checked = checked;
    else if (!input.options || [...input.options].some(option => option.value === value)) input.value = value;
  }
  initWorksiteControls(overlay, row);
  applyPlanningModalMode(overlay);
  retryBackgroundLayers(overlay);
  if (orderDraftId && overlay.dataset.screen === 'orders' && BUILDING_MODE === 'place') checkDraftQueue(overlay, row);
  if (overlay.dataset.screen === 'orders' && BUILDING_MODE === 'claim') showWorkOrderQueue(overlay, row);
  if (scroller) scroller.scrollTop = scrollTop;
  selectWorksiteTile(overlay, WORKSITE_MODAL_SELECTED);
}

// Builds the real op preview ( Phase 4) -- POSTs the selected target (and TC opt-in) to
// the backend, which re-derives eligibility/legality server-side and either returns the exact
// Hive operation or refuses with a reason. Never builds the op client-side.
export async function requestWorksitePreview(row, target, timeCrystals, action = null) {
  const token = ++WORKSITE_PREVIEW_TOKEN;
  const prior = S.WORKSITE_MODAL_PREVIEW;
  const actionId = prior?.payload && prior.payload.account === CURRENT_PLAYER
    && prior.payload.target === target && (prior.payload.time_crystals || 0) === (timeCrystals || 0)
    ? prior.actionId || confirmationState(prior.payload.account, prior.payload.chunks?.[0]?.operations)?.actionId || null
    : null;
  S.WORKSITE_MODAL_PREVIEW = { loading: true, error: null, payload: null };
  const terms = reviewed([`b:${row.deed_uid}`]);
  renderWorksiteModalBody(row);
  let next;
  try {
    next = { loading: false, error: null, payload: await fetchWorksitePreview(row.deed_uid, action ? { action } : { target, time_crystals: timeCrystals }), actionId, terms };
    if (next.payload?.chunks?.[0]?.operations) next.actionId = (await registerReview(next.payload.account,
      next.payload.chunks[0].operations, { actionId, reviewKey: `worksite:${row.deed_uid}:${action || target}` })).actionId;
  } catch (error) {
    next = { loading: false, error: String(error), payload: null };
  }
  if (token !== WORKSITE_PREVIEW_TOKEN) return; // a newer pick, opt-in change or close superseded this answer
  S.WORKSITE_MODAL_PREVIEW = next;
  renderWorksiteModalBody(row);
}

// The one request both the worksite window and the Changes window send; the server builds the op.
async function fetchWorksitePreview(deedUid, body) {
  const response = await fetch(playerQueryAppend(`/api/plots/${encodeURIComponent(deedUid)}/worksite-preview`), {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = payload.detail;
    throw new Error(typeof detail === 'string' ? detail : detail?.message || `HTTP ${response.status}`);
  }
  return payload;
}

async function fetchBuildingPreview(row, body, action, signal) {
  const response = await fetch(playerQueryAppend(`/api/plots/${encodeURIComponent(row.deed_uid)}/building-preview`), {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...body, action }), signal,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : `HTTP ${response.status}`);
  return payload;
}

export async function checkBuildingTransaction(account, operations, txId, signal) {
  const response = await fetch(`/api/op-verify?player=${encodeURIComponent(account)}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ tx_id: txId, operations }), signal,
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.detail || 'Transaction result unavailable');
  if (result.state === 'domain-confirmed') return { state: 'confirmed', result };
  if (['game-refused', 'domain-mismatch'].includes(result.state)) return { state: 'refused', result };
  return { state: 'pending', result };
}

export async function previewStagedWorkOrder(draft, { inspectFunding = false } = {}) {
  const row = BOARD?.plots.find(plot => plot.deed_uid === draft.deedUid);
  const limit = row?.building?.queue_slots;
  if (!Number.isSafeInteger(limit)) throw new Error('Building queue capacity is unavailable.');
  const queue = await refreshWorkOrderQueue(draft.deedUid, { force: true, wholePlot: true });
  const queueUsed = usedQueueSlots(queue);
  const queueFull = queueUsed >= limit;
  if (queueFull && !inspectFunding) throw new Error('The building queue is full.');
  if (inspectFunding) return { ...await fetchBuildingPreview(row, draft.body, 'place'), queueFull, queueUsed, queueLimit: limit };
  return fetchBuildingPreview(row, draft.body, 'place');
}

const ORDER_PREPARE_MS = 30_000;
const ORDER_RESULT_MS = 45_000;
const notSent = reason => (/not sent|nothing was sent/i.test(reason || '') ? reason : `Not sent. ${reason || ''}`.trim());
const STILL_CHECKING = Symbol('still checking');
function within(promise, ms, late) {
  let timer;
  return Promise.race([promise, new Promise((resolve, reject) => {
    timer = setTimeout(() => (late instanceof Error ? reject(late) : resolve(late)), ms);
  })]).finally(() => clearTimeout(timer));
}

// Signs staged orders one after another. No step waits without a limit, and an order without a result never holds up the
// next one: its result is written when it arrives. `step(id, state, text, extra)` draws every change; `mayAsk` is read
// right before the wallet opens. Orders sent earlier are left out unless `checkOnly` asks for them.
export async function signOrdersFromChanges(account, drafts, { step, mayAsk, checkOnly = false }) {
  for (const { id } of drafts) {
    const draft = readOrderPlans(account).drafts.find(entry => entry.id === id);
    if (!draft) { step(id, 'skipped', 'This order is no longer staged.'); continue; }
    if (Boolean(draft.submission) !== checkOnly) continue;
    let submission = draft.submission;
    let sending = null;
    if (!submission) {
      if (!mayAsk()) return;
      step(id, 'checking', 'Checking costs and the queue…', { draft });
      let operations, workOrderApp, actionId, costs = [];
      const terms = reviewed([`o:${id}`]);   // what this order says while its operation is built
      try {
        if (!keychainReady()) throw new Error('Connect Keychain or HiveAuth before signing orders.');
        const late = new Error('Ceres could not check this order in time. Nothing was sent.');
        const preview = await within(previewStagedWorkOrder(draft), ORDER_PREPARE_MS, late);
        // This order was signed before without an answer. If the building already works on the same item, it may be that
        // one: stop once, so a second equal order is only placed when the player presses Sign again.
        if (draft.unanswered) {
          const item = order => order.item_symbol || order.symbol;
          const same = (workOrderQueue(draft.deedUid, { wholePlot: true }) || [])
            .some(order => !item(order) || item(order) === draft.body.symbol);
          if (same) {
            updateStagedOrderSubmission(account, id, null);   // clears the mark
            throw new Error('This building already has an order for this item. It may be the one you signed before. Remove this order, or press Sign again to place a second one.');
          }
        }
        operations = preview.chunks?.[0]?.operations;
        workOrderApp = preview.work_order_app;
        costs = (preview.order_funding || []).filter(item => item.required > 0);
        if (!preview.order_ready || preview.account !== account || preview.key_tier !== 'Active' || operations?.length !== 1) {
          const short = costs.filter(item => item.shortfall > 0);
          throw new Error(short.length ? `Not enough in stock: ${short.map(item => `${num(item.required, 3)} ${buildingItemLabel(item.symbol)} needed, ${num(item.available, 3)} left`).join('; ')}. The order stays staged.`
            : costs.some(item => item.available == null) ? 'Your stock could not be read. Try again in a moment.' : 'The game preview could not confirm the inputs and order details.');
        }
        // Every signing is its own review: two equal orders are two orders.
        ({ actionId } = await within(registerReview(account, operations, { reviewKey: `staged-work-order:${id}:${operations[0][1].json}` }), ORDER_PREPARE_MS, late));
        if (!actionId) throw new Error('Could not register the signing review.');
      } catch (error) {
        step(id, 'failed', notSent(error.message));
        continue;   // for example a full queue: the other orders can still be signed
      }
      if (!mayAsk()) { step(id, 'waiting', ''); return; }
      submission = { operations };
      try {
        updateStagedOrderSubmission(account, id, submission);
        const ask = walletAsk('', 'Active');
        step(id, 'wallet', `${ask.title}. ${ask.text}`, { draft, since: Date.now(), costs });
        // Resolves when it is signed. Sending has its own limit below: it may be retried for minutes while Hive is busy.
        const signed = await requestSignatureThroughGate(account, operations, () => {}, 'Active', null,
          { actionId, reviewedWorkOrderApp: workOrderApp, staged: { ids: [`o:${id}`], reviewed: terms } });
        sending = signed.submitted;
        submission = { operations, txId: signed.txId };
        updateStagedOrderSubmission(account, id, submission);
      } catch (error) {
        if (error?.broadcasted === false || error?.neverSent) {
          updateStagedOrderSubmission(account, id, null);
          step(id, 'failed', notSent(error.message));
          return;   // declined or no wallet: do not ask for the next one
        }
        submission = { operations, txId: error?.txId || null };
        if (!error?.ambiguousBroadcast) { step(id, 'unknown', error.message); return; }
      }
    }
    const { operations, txId } = submission;
    step(id, 'sent', txId ? 'Signed. Waiting for Hive and the game…' : 'Looking for the transaction on Hive…', { txId, since: null });
    // An answer that arrives late may only touch the signing it belongs to, not a newer one of the same order.
    const newerSigning = () => {
      const saved = stagedOrderSubmission(account, id);
      return Boolean(saved) && JSON.stringify(saved.operations) !== JSON.stringify(operations);
    };
    const release = () => {
      if (stagedOrderSubmission(account, id) && !newerSigning()) updateStagedOrderSubmission(account, id, null);
    };
    const result = Promise.resolve(sending).catch(error => {
      if (error?.broadcasted === false) throw error;   // it never left this browser; anything else is looked up on Hive
    }).then(() => confirmAction({ account, operations, txId,
      check: (tx, { signal, operations: carried } = {}) => checkBuildingTransaction(account, carried || operations, tx, signal),
      onUpdate: answer => { if (answer.state === 'pending' && answer.txId) step(id, null, null, { txId: answer.txId }); },
    })).then(answer => {
      if (answer.state === 'confirmed') {
        rememberWorkOrder(account, draft.deedUid, draft.body, newerSigning() ? null : id);
        invalidateWorkOrderQueues();
        balancesChanged({ player: account, assets: ['DEC', 'GRAIN', 'WOOD', 'STONE', 'IRON'], id: `building:${answer.txId || txId}` });
        step(id, 'confirmed', 'Placed. The game accepted it.', { txId: answer.txId || txId });
        return;
      }
      release();
      const reason = answer.result?.op_outcomes?.find(op => op.outcome === 'refused')?.error || answer.error;
      step(id, 'failed', answer.state === 'refused' ? `The game refused it. ${reason || ''}`.trim() : notSent(reason), { txId: answer.txId });
    }).catch(error => {
      if (error?.broadcasted !== false) { step(id, 'unknown', error.message); return; }
      release();
      step(id, 'failed', notSent(error.message));
    });
    if (await within(result, ORDER_RESULT_MS, STILL_CHECKING) === STILL_CHECKING) {
      step(id, 'unknown', 'Signed, but no result yet. Ceres keeps checking and the next order goes on.');
    }
  }
}

async function prepareBuildingPreview(row, body, action) {
  const token = ++BUILDING_REVIEW_TOKEN;
  BUILDING_ACTION_REVIEW = null;
  const overlay = document.getElementById('worksite-modal-overlay');
  const note = overlay?.querySelector('[data-building-preview-note]');
  const sign = overlay?.querySelector(action === 'construct' ? '[data-building-sign]' : '[data-order-sign]');
  if (note) note.innerHTML = '<span class="spinner" aria-hidden="true"></span> Reviewing costs…';
  if (sign) sign.disabled = true;
  const draftId = action === 'place' ? draftBehindForm(body) : null;
  const terms = reviewed([draftId ? `o:${draftId}` : `b:${row.deed_uid}`]);
  try {
    const payload = await fetchBuildingPreview(row, body, action);
    if (token !== BUILDING_REVIEW_TOKEN || overlay.hidden || overlay.dataset.deedUid !== row.deed_uid) return;
    if (action === 'construct' && !showBuildingFunding(overlay, payload)) {
      BUILDING_ACTION_REVIEW = null;
      if (note) note.textContent = 'Review the construction costs and warnings before signing.';
      return;
    }
    if (action === 'place' && !showOrderFunding(overlay, payload)) {
      setOrderSigningProgress(overlay, 0, orderFundingProblem(overlay), 'Nothing was sent.', 'bad');
      return;
    }
    const chunk = payload.chunks?.[0];
    if (!chunk?.operations?.length) throw new Error('The server returned no operation to review.');
    const reviewKey = draftId ? `staged-work-order:${draftId}` : `building:${row.deed_uid}:${action}`;
    const review = await registerReview(payload.account, chunk.operations, { reviewKey });
    if (token !== BUILDING_REVIEW_TOKEN) return;
    if (action === 'place' && !review.actionId) throw new Error('Could not register the work order for signing. Please try again.');
    BUILDING_ACTION_REVIEW = { row, body: { ...body, action }, payload, actionId: review.actionId, draftId, terms };
    if (note) {
      const costs = payload.box_cost ? `${payload.box_cost} Building in a Box` : '';
      const tc = action === 'construct' && Number(payload.construction_time_crystals) > 0 ? ` · ${payload.construction_time_crystals} Time Crystals` : '';
      note.textContent = `${action === 'construct' ? `Level ${payload.target_level} construction` : action === 'claim' ? 'Claim completed work orders' : 'Work order'} reviewed${costs ? ` · ${costs}` : ''}${tc}. Ready for your wallet.`;
    }
    if (action === 'place') return BUILDING_ACTION_REVIEW;
    if (sign) {
      sign.disabled = false;
      sign.hidden = false;
    }
  } catch (error) {
    if (token !== BUILDING_REVIEW_TOKEN) return;
    BUILDING_ACTION_REVIEW = null;
    if (action === 'place') setOrderSigningProgress(overlay, 0, 'The order could not be checked', `Nothing was sent. ${error.message}`, 'bad');
    else if (note) note.textContent = String(error);
  }
}

function showBuildingFunding(overlay, quote) {
  const funding = quote.dec_funding;
  const output = overlay?.querySelector('[data-building-dec-funding]');
  if (output) {
    output.innerHTML = buildingDecFundingHtml(funding)
      + buildingMaterialFundingHtml(quote.material_funding, quote.construction_blockers);
    if (!quote.construction_ready) output.scrollIntoView({ block: 'nearest' });
  }
  return quote.construction_ready === true;
}

export function economicOperations(operations) {
  return JSON.stringify(operations.map(([kind, body]) => {
    const parsed = JSON.parse(body.json); delete parsed.n;
    return [kind, { ...body, json: parsed }];
  }));
}

const QUOTE_TERMS = new WeakMap();   // quote -> what the staged build said when it was asked for
export async function readStagedBuildingQuote(deedUid, build, { retryForeman = false } = {}) {
  const url = playerQueryAppend(`/api/plots/${encodeURIComponent(deedUid)}/building-preview`);
  const body = JSON.stringify(build.construction);
  const signal = AbortSignal.timeout(20_000);
  const terms = reviewedAs(`b:${deedUid}`, { kind: 'building', target: build.target, construction: build.construction });
  let quote = await fetchStagedBuildingQuote(url, body, signal);
  // The construction and staking reads can briefly disagree after a confirmed stake.
  for (const delay of [750, 1500]) {
    if (!retryForeman || !quote.requires_foreman) break;
    await new Promise(resolve => setTimeout(resolve, delay));
    quote = await fetchStagedBuildingQuote(url, body, signal);
  }
  if (quote && typeof quote === 'object') QUOTE_TERMS.set(quote, terms);
  return quote;
}

async function fetchStagedBuildingQuote(url, body, signal) {
  const response = await fetch(url, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body, signal,
  });
  const quote = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(quote.detail || 'Building preview unavailable.');
  return quote;
}

export async function signStagedBuilding(row, build, save, runId, showProgress = () => {}, { quote, retryForeman } = {}) {
  if (!build.pendingOperations) {
    quote ??= await readStagedBuildingQuote(row.deed_uid, build, { retryForeman });
    build.fundingQuote = quote;
    build.fundingChecked = true;
    build.fundingError = null;
    if (!quote.construction_ready) {
      throw new Error(buildingDecShortfallMessage(quote.dec_funding) || quote.construction_blockers?.[0] || 'Resolve the construction costs shown here before signing.');
    }
    const operations = quote.chunks?.[0]?.operations;
    if (quote.key_tier !== 'Posting' || quote.account !== (CURRENT_PLAYER || BOARD?.player) || !operations?.length) {
      throw new Error('The building preview did not match this wallet.');
    }
    const review = await registerReview(quote.account, operations, { reviewKey: `staged-building:${row.deed_uid}:${build.stagedAt}` });
    const envelope = (await prepareSigningBatch(quote.account, [operations], 'Posting', { runId, runKind: 'plan' }))?.[0] ?? null;
    build.pendingOperations = operations;
    build.pendingAccount = quote.account;
    save();
    try {
      showProgress(`${walletAsk('the construction').title}…`, Date.now());
      const request = await requestSignatureThroughGate(quote.account, operations, () => {}, 'Posting', envelope, { actionId: review.actionId, staged: { ids: [`b:${row.deed_uid}`], reviewed: QUOTE_TERMS.get(quote) } });
      build.txId = request.txId;
      save();
      await request.submitted;
    } catch (error) {
      if (error?.broadcasted === false || error?.neverSent) {
        delete build.txId;
        delete build.pendingOperations;
        delete build.pendingAccount;
        save();
        throw error;
      }
      if (error?.txId) { build.txId = error.txId; save(); }
    }
  }
  if (build.pendingAccount !== (CURRENT_PLAYER || BOARD?.player)) throw new Error('The staged building belongs to a different wallet.');
  const check = async (txId, { signal } = {}) => {
    const response = await fetch(playerQueryAppend('/api/op-verify'), { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tx_id: txId, operations: build.pendingOperations }), signal });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.detail || 'Building result unavailable.');
    if (result.state === 'domain-confirmed') return { state: 'confirmed', result };
    if (result.state === 'game-refused' || result.state === 'domain-mismatch') return { state: 'refused', result };
    return { state: 'pending', result };
  };
  showProgress(build.txId ? 'Construction signature submitted. Checking with the game…' : 'Checking the wallet and the game for the construction signature…');
  const result = await confirmAction({ account: build.pendingAccount, operations: build.pendingOperations, txId: build.txId, check,
    onUpdate: update => {
      if (update.state === 'pending' && update.message) showProgress(update.message);
    } });
  if (result.state === 'confirmed') {
    build.confirmed = true;
    save();
    if (build.construction.bib) {
      balancesChanged({ player: build.pendingAccount, assets: ['BIB', 'DEC'], id: `building:${result.txId || build.txId}` });
    }
    setConfirmationBannerState('Construction confirmed', 'The game accepted the building change.', 'success', {
      state: 'is-confirmed', phase: 'confirmed', family: 'building',
      inChanges: true, account: build.pendingAccount,
      txId: result.txId || build.txId, deedUids: [row.deed_uid], where: `Plot ${formatPlotLabel(row.plot)}`,
      what: build.targetLabel || build.target || 'Construction',
    });
    await refreshConfirmedPlot(row.deed_uid);
  } else if (['refused', 'never-sent'].includes(result.state)) {
    delete build.txId;
    delete build.pendingOperations;
    delete build.pendingAccount;
    save();
    throw new Error(result.result?.op_outcomes?.find(op => op.outcome === 'refused')?.error || result.error || 'The building transaction did not apply.');
  }
  return result.state;
}

async function confirmBuildingOperation(row) {
  const review = BUILDING_ACTION_REVIEW;
  const overlay = document.getElementById('worksite-modal-overlay');
  const note = overlay?.querySelector('[data-building-preview-note]');
  if (!review || review.row.deed_uid !== row.deed_uid) { if (note) note.textContent = 'Review the operation again before signing.'; return; }
  const placingOrder = review.body.action === 'place';
  try {
    const fresh = await fetchBuildingPreview(row, review.body, review.body.action);
    if (review !== BUILDING_ACTION_REVIEW || overlay.hidden || overlay.dataset.deedUid !== row.deed_uid) return;
    if (review.body.action === 'construct' && !showBuildingFunding(overlay, fresh)) {
      BUILDING_ACTION_REVIEW = null;
      const sign = overlay.querySelector('[data-building-sign]');
      if (sign) sign.disabled = true;
      if (note) note.textContent = 'Review the construction costs and warnings before signing.';
      return;
    }
    if (placingOrder && !showOrderFunding(overlay, fresh)) {
      BUILDING_ACTION_REVIEW = null;
      setOrderSigningProgress(overlay, 0, orderFundingProblem(overlay), 'Nothing was sent.', 'bad');
      return;
    }
    const authority = review.body.action === 'place' ? 'Active' : 'Posting';
    if (fresh.key_tier !== authority || review.payload.key_tier !== authority || fresh.account !== review.payload.account
        || economicOperations(review.payload.chunks[0].operations) !== economicOperations(fresh.chunks[0].operations)) {
      BUILDING_ACTION_REVIEW = null;
      if (placingOrder) setOrderSigningProgress(overlay, 0, 'The order terms changed', 'Nothing was sent. Check the order and sign again.', 'warn');
      else if (note) note.textContent = 'The operation changed. Review the new terms before signing.';
      return;
    }
    const chunk = fresh.chunks[0];
    const title = review.body.action === 'construct' ? 'Building construction' : review.body.action === 'claim' ? 'Work orders claimed' : 'Work order placed';
    if (placingOrder) setOrderSigningProgress(overlay, 1, walletAsk('the order').title, walletAsk('the order', 'Active').text, 'wait', { asked: Date.now() });
    else if (note) note.innerHTML = `${esc(walletAsk('', authority).title)}. ${walletClockHtml(Date.now())}`;
    const sameForm = () => overlay && !overlay.hidden && overlay.dataset.deedUid === row.deed_uid
      && review === BUILDING_ACTION_REVIEW;
    // The result also reaches a player who closed the window meanwhile.
    const orderResult = (step, title, text, tone, options) => {
      if (sameForm()) setOrderSigningProgress(overlay, step, title, text, tone, options);
      else stageToast(`${title}. ${text}`, tone !== 'good');
    };
    let submitted = false, placed = false;
    const report = (title, phase, tone, txId = null, detail = '') => {
      setConfirmationBannerState(title, detail, tone, {
        txId, phase, state: phase === 'accepted' ? 'is-sent' : phase === 'confirmed' ? 'is-confirmed' : phase === 'refused' ? 'is-failed' : 'is-pending',
        family: 'building', deedUids: [row.deed_uid], items: [],
        where: `Plot ${formatPlotLabel(row.plot)}`, what: title, action: null,
      });
    };
    const signingReview = { actionId: review.actionId, ...(placingOrder ? review.draftId ? { staged: { ids: [`o:${review.draftId}`], reviewed: review.terms } } : {}
      : review.body.action === 'construct' ? stagedInReview(review.terms) : {}) };
    if (placingOrder) signingReview.reviewedWorkOrderApp = review.payload.work_order_app;
    return requestBroadcastThroughGate(fresh.account, chunk.operations, () => {}, authority, signingReview)
      .catch(error => {
        if (placingOrder && (error?.ambiguousBroadcast || error?.inclusionUnobserved)) {
          return { txId: error.txId || null };
        }
        throw error;
      }).then(async ({ txId }) => {
      submitted = true;
      const waiting = { txId };
      if (placingOrder) {
        if (sameForm()) setOrderSigningProgress(overlay, 2, txId ? 'Order sent. Waiting for the game…' : 'Checking whether the order was sent…',
          txId ? 'You can close this window. Ceres tells you the result.' : ORDER_CHECK_FIRST, 'wait', waiting);
      } else {
        if (sameForm()) closeWorksiteModal();
        report('Awaiting confirmation', 'accepted', 'info', txId, 'Waiting for the game transaction result.');
      }
      const check = (id, { signal, operations: carried } = {}) => checkBuildingTransaction(fresh.account, carried || chunk.operations, id, signal);
      const result = await confirmAction({ account: fresh.account, operations: chunk.operations, txId, check,
        ...(placingOrder ? { onUpdate: update => {
          if (update.state === 'pending' && update.timedOut && sameForm()) setOrderSigningProgress(overlay, 1, 'The request timed out', update.message, 'wait', { timedOut: update.timedOut });
          else if (update.state === 'pending' && update.message && sameForm()) {
            setOrderSigningProgress(overlay, 2, txId ? 'Order sent. Waiting for the game…' : 'Checking whether the order was sent…',
              `${update.message.replace(/[.…]?$/, '.')} ${ORDER_CHECK_FIRST}`, 'wait', waiting);
          }
        } } : {}) });
      if (result.state === 'confirmed') {
        if (review.body.action === 'construct') clearBuildingPick(row);
        else {
          invalidateWorkOrderQueues();
          refreshWorkOrderQueue(row.deed_uid, { force: true }).catch(() => {});
        }
        if (placingOrder) {
          placed = true;
          orderResult(3, 'Work order placed', 'You find it in Harvest, Work Orders.', 'good', { txId: result.txId || txId });
          try {
            const { action, ...order } = review.body;
            rememberWorkOrder(fresh.account, row.deed_uid, order, review.draftId);
          } catch (error) { stageToast(error.message, true); }
          await refreshConfirmedPlot(row.deed_uid).catch(() => {});   // the order is placed, whatever this read says
        } else {
          await refreshConfirmedPlot(row.deed_uid);
          report('Transaction confirmed', 'confirmed', 'success', result.txId || txId, `${title} was accepted by the game.`);
        }
        balancesChanged({ player: CURRENT_PLAYER || BOARD?.player, assets: ['DEC', 'GRAIN', 'WOOD', 'STONE', 'IRON', ...(review.body.bib ? ['BIB'] : [])], id: `building:${txId}` });
      } else if (result.state === 'refused') {
        const reason = result.result?.op_outcomes?.find(op => op.outcome === 'refused')?.error;
        if (placingOrder) orderResult(2, 'The game refused the order', reason || 'It gave no reason.', 'bad', { txId: result.txId || txId });
        else report('Game refused', 'refused', 'danger', result.txId || txId, reason || 'The game did not give a reason.');
      } else if (placingOrder) {
        if (result.timedOut) orderResult(1, 'Timed out, nothing was sent', 'Go back to the order to send it again.', 'bad');
        else if (result.state === 'never-sent') orderResult(1, 'The order was not sent',
          result.walletError ? `The wallet reported: ${result.walletError.replace(/[.\s]+$/, '')}.` : 'Nothing was ordered.', 'bad');
        else orderResult(2, 'The order is not confirmed yet', ORDER_CHECK_FIRST, 'warn', { txId: result.txId || txId, stuck: true });
      }
    }).catch((error) => {
      if (placed) return;
      if (placingOrder && submitted) orderResult(2, 'The order is not confirmed yet', ORDER_CHECK_FIRST, 'warn', { stuck: true });
      else if (placingOrder) orderResult(1, 'The order was not sent', error.message || 'Nothing was ordered.', 'bad');
      else if (!placingOrder && note) note.textContent = error.message || 'The wallet request could not be completed.';
    });
  } catch (error) {
    // A late failure of an earlier check never writes over the order that is being signed now.
    if (placingOrder && !overlay?.hidden && overlay?.dataset.deedUid === row.deed_uid && review === BUILDING_ACTION_REVIEW) {
      setOrderSigningProgress(overlay, 0, 'The order could not be checked', `Nothing was sent. ${error.message}`, 'bad');
    } else if (!placingOrder && note) note.textContent = `Fresh preview unavailable: ${String(error)}`;
  }
}

const WORKSITE_COMPLETION_BODY = Object.freeze({ action: 'complete' });

export async function requestWorksiteCompletionPreview(row) {
  return requestWorksitePreview(row, null, 0, WORKSITE_COMPLETION_BODY.action);
}

// "Feed the workers" from the Changes window -- the SAME request and server builder as
// the worksite window's completion preview above, without touching that window's state. Returns
// the plan shape the Changes signer already uses for staged builds (`prepareStagedWorksiteBuild`).
export async function prepareWorksiteCompletion(row) {
  const payload = await fetchWorksitePreview(row.deed_uid, { ...WORKSITE_COMPLETION_BODY });
  const chunk = payload?.chunks?.[0];
  if (!chunk?.operations?.length) throw new Error('Could not build the Feed the workers transaction.');
  chunk.whatText = worksiteWhatText(row, payload);
  const actionId = (await registerReview(payload.account, chunk.operations,
    { reviewKey: `worksite:${row.deed_uid}:complete` })).actionId;
  return { row, account: payload.account, chunk, grainCost: payload.grain_cost ?? null, payload, actionId };
}

function renderWorksiteCancelBody(row) {
  const overlay = document.getElementById('worksite-modal-overlay');
  if (!overlay || overlay.hidden || overlay.dataset.deedUid !== row.deed_uid) return;
  const preview = S.WORKSITE_MODAL_PREVIEW;
  const payload = preview?.payload;
  const detail = preview?.error ? `<p class="hm-note is-danger">${esc(preview.error)}</p>`
    : payload ? `<details class="hm-ops" open><summary>Exact Hive operation · Posting key</summary><pre>${esc(JSON.stringify(payload.operations.map(([name, body]) => [name, { ...body, json: JSON.parse(body.json) }]), null, 2))}</pre></details>`
      : '<p class="hm-note">Checking the running construction…</p>';
  overlay.querySelector('.worksite-modal-body').innerHTML = `<div class="hm-card"><h3 class="hm-sec-h">Cancel construction</h3><p>This stops the running construction on plot ${esc(formatPlotLabel(row.plot))}. Confirm to ask your Posting wallet to sign.</p>${detail}</div>`;
  overlay.querySelector('[data-worksite-sign]').innerHTML = `<span class="wallet-sign-pair">${walletControlsHtml()}<button type="button" class="hm-btn ceres-btn ceres-btn--primary" data-control-density="comfortable" data-worksite-action="cancel-broadcast"${payload && keychainReady() ? '' : ' disabled'}>Confirm cancel construction</button></span>`;
}

export function openWorksiteCancelDialog(row) {
  if (!row) return;
  ensureWorksiteModalOverlay();
  const overlay = document.getElementById('worksite-modal-overlay');
  WORKSITE_MODAL_RETURN_FOCUS = document.activeElement;
  overlay.dataset.deedUid = row.deed_uid;
  overlay.querySelector('.worksite-modal-panel').dataset.worksiteState = 'cancel';
  overlay.querySelector('#worksite-modal-title').innerHTML = `Cancel construction ${worksitePlotBadgeHtml(row)}`;
  overlay.querySelector('.worksite-modal-sub').textContent = 'Review the operation before signing';
  S.WORKSITE_MODAL_PREVIEW = null;
  S.WORKSITE_MODAL_LAST_VERIFY = null;
  const note = overlay.querySelector('[data-worksite-note]');
  if (note) { note.textContent = ''; note.className = 'hm-note'; }
  WORKSITE_PREVIEW_TOKEN += 1;
  overlay.hidden = false;
  renderWorksiteCancelBody(row);
  requestWorksitePreview(row, null, 0, 'cancel');
  overlay.querySelector('.harvest-x')?.focus();
}

// A verdict while the modal is still open (waiting for Keychain, a broadcast that never
// started, a plot gone from the board) is the footer note; `null` restores the state text.
// `{tone: 'info'|'success'|'danger'|'caution', title, detail}`.
export function renderWorksiteVerdict(overlay, verdict) {
  if (!overlay) return;
  if (!verdict) { renderWorksiteFooter(overlay); return; }
  const note = overlay.querySelector('[data-worksite-note]');
  if (!note) return;
  const tone = ['info', 'success', 'danger', 'caution'].includes(verdict.tone) ? verdict.tone : 'caution';
  note.className = `hm-note is-${tone}`;
  note.textContent = verdict.detail ? `${verdict.title} — ${verdict.detail}` : verdict.title;
}

// once a broadcast exists the modal is closed and every verdict is the transaction
// pill's (the Changes modal's rule, /). : the pill has no manual action; the shared confirmer reads on.
function reportWorksiteVerdict(deedUid, chunk, txId, verdict) {
  if (!chunk?.cancelConstruction) verdictChangesItem(`worksite:${deedUid}`, verdict.state?.startsWith('is-confirmed') ? 'confirmed' : verdict.state === 'is-failed' ? 'failed' : 'sent', verdict.detail || '', txId);
  const row = BOARD?.plots?.find((plot) => plot.deed_uid === deedUid);
  const title = chunk?.cancelConstruction && verdict.tone === 'info'
    ? (txId ? 'Awaiting confirmation' : 'Transaction sent') : verdict.title;
  setConfirmationBannerState(title, chunk?.cancelConstruction && verdict.tone === 'info' ? '' : verdict.detail || '', verdict.tone, {
    txId: txId || null,
    phase: verdict.phase,
    state: verdict.state,
    family: 'worksite',
    deedUids: [deedUid],
    items: [],
    where: row ? `Plot ${formatPlotLabel(row.plot)}` : null,
    what: chunk?.whatText || null,
    action: null,
  });
}

// Maps an /api/op-verify result's `state` to the verdict the player actually
// needs to see. Only `domain-mismatch` is a genuine failure (danger) -- every
// other non-confirmed state (`chain_verified`, a lookup failure, or any state
// this client doesn't recognise yet) means "not observable yet", not "it
// failed", so all of those fall through to the same neutral in-progress
// treatment, read again by the shared confirmer (). A worksite change verified moments
// after broadcast may legitimately not show in game state yet; that is
// expected, not an error.
// `freshRow` is only meaningful for `domain-confirmed` -- the board row as
// refreshed by `refreshWorksitePlot()` moments earlier, carrying the fresh
// `pending_change` the copy below is built from. Every other state ignores it.
// BINDING COPY RULE ( Phase 0, plan §4.3): "confirmed" means the game
// accepted the change and started the 24-hour build -- it does NOT mean the
// worksite is running. Forbidden: "Worksite changed", "Quarry active", any
// bare "Success"/"Done" (guarded by test_worksite_confirmation_copy.py).
function worksiteGameRefusalReason(result) {
  const notice = result?.notices?.find((item) => item?.code === 'verification_game_refused');
  return notice?.reason || result?.game?.evidence?.reason || result?.game?.evidence?.error || 'The game refused this operation.';
}

function worksiteVerdictForState(state, freshRow, refusalReason = null) {
  if (state === 'domain-confirmed') {
    return { tone: 'success', title: 'Transaction confirmed', detail: worksiteConfirmedDetailText(freshRow), phase: 'confirmed', state: 'is-confirmed', terminal: true };
  }
  if (state === 'domain-mismatch') {
    return { tone: 'danger', title: 'Game state mismatch', detail: 'The game does not reflect this change.', phase: 'mismatch', state: 'is-failed', terminal: true };
  }
  if (state === 'game-refused') {
    return { tone: 'danger', title: 'Game refused', detail: refusalReason || 'The game refused this operation.', phase: 'refused', state: 'is-failed', terminal: true };
  }
  return { tone: 'info', title: 'Awaiting confirmation', detail: 'The game has not shown this change yet.', phase: 'pending', state: 'is-pending', terminal: false };
}

function worksiteConfirmedDetailText(freshRow) {
  const change = freshRow?.pending_change;
  if (!change) return 'The game accepted this change; finish time unavailable.';
  if (change.stalled) return 'The 24-hour build is paused because this plot has no PP.';
  return 'The 24-hour build has started.';
}

export async function refreshConfirmedPlot(deedUid) {
  const generation = BOARD_GENERATION;
  const player = CURRENT_PLAYER;
  const currentRow = BOARD?.plots?.find((p) => p.deed_uid === deedUid);
  // A confirmed change can move cards on or off the idle list even when this read fails or its row was replaced
  // meanwhile. Marked again below: a draw during this read may have used the mark on the older list.
  S.IDLE_CARDS_STALE = true;
  try {
    const resp = await fetch(playerQueryAppend(`/api/plots/${encodeURIComponent(deedUid)}`), { cache: 'no-store' });
    if (!resp.ok) return;
    const updated = await resp.json();
    const idx = BOARD?.plots?.findIndex((p) => p.deed_uid === deedUid) ?? -1;
    if (generation === BOARD_GENERATION && player === CURRENT_PLAYER) S.IDLE_CARDS_STALE = true;
    // The response is fire-and-forget; abandon it if a newer board load or row
    // replacement has made this request's view obsolete.
    if (generation !== BOARD_GENERATION || player !== CURRENT_PLAYER || idx === -1 || BOARD.plots[idx] !== currentRow) return;
    reconcileCapPrediction(deedUid, updated);
    BOARD.plots[idx] = updated;
    // (maintainer: "bug: staged workers with cooldown must remain in their tiles. they are only n the changes menu after
    // something was signed"): the fresh server row carries no staged moves; write the still-staged ones (e.g. a waiting stake
    // set aside from the signed batch) back onto it, as rows.js loadPlotDetail does, so their tiles keep them.
    applyStageToRow(updated);
    const cidx = CURRENT_ROWS.findIndex((p) => p.deed_uid === deedUid);
    if (cidx !== -1) CURRENT_ROWS[cidx] = updated;
    updateMountedRow(deedUid);
    renderCheckoutSurface();
    // Item 9 (worker-table rebuild): the row itself is now current, but the
    // portfolio-wide totals strip (Base PP/Harvest PP/DEC needed) is not derived
    // from any single row -- it needs its own refresh, never left stale.
    refreshBoardTotals(generation, player);
  } catch (error) { /* the confirmed state remains authoritative if the row read fails */ }
}

// A stale callback (a Keychain response or a client-side timeout firing after the modal has
// since been closed and reopened for a DIFFERENT plot) must never touch a newer modal session.
function worksiteModalStillOpenFor(overlay, deedUid) {
  return !!overlay && !overlay.hidden && overlay.dataset.deedUid === deedUid;
}

export { KEYCHAIN_RESPONSE_TIMEOUT_MS } from './broadcast-gate.js';

function worksiteWhatText(row, payload) {
  if (payload.kind === 'worksite_cancel') return `Cancel construction on ${formatPlotLabel(row.plot)}`;
  if (payload.kind === 'worksite_completion') return `Complete ${row.worksite_completion?.to_label || row.pending_change?.to_label || 'the worksite'}`;
  const tile = (row.swap_targets || []).find((item) => item.target === payload.target);
  return tile ? `Change to ${tile.worksite_name}` : 'Change worksite';
}

// The actual broadcast -- one op, one Keychain click, `requestBroadcast` only (never the
// sign-only Keychain call). The modal closes the moment Keychain accepts; the pill reports
// from there. Once a transaction id exists, retries only verify that transaction.
export async function confirmWorksiteBroadcast(row, broadcastBtn) {
  let preview = S.WORKSITE_MODAL_PREVIEW;
  const overlay = document.getElementById('worksite-modal-overlay');
  const deedUid = row.deed_uid;
  if (!preview?.payload || !keychainReady()) {
    stageToast('Log in before signing.', true);
    return;
  }
  if (broadcastBtn) broadcastBtn.disabled = true;
  try {
    const body = preview.payload.kind === 'worksite_completion' ? { action: 'complete' }
      : preview.payload.kind === 'worksite_cancel' ? { action: 'cancel' }
        : { target: preview.payload.target, time_crystals: preview.payload.time_crystals || 0 };
    const terms = reviewed([`b:${deedUid}`]);
    const freshPayload = await fetchWorksitePreview(deedUid, body);
    if (!worksiteModalStillOpenFor(overlay, deedUid) || S.WORKSITE_MODAL_PREVIEW !== preview) return;
    if (worksiteEconomicVector(preview.payload.chunks[0].operations) !== worksiteEconomicVector(freshPayload.chunks[0].operations)) {
      const actionId = preview.actionId || confirmationState(preview.payload.account,
        preview.payload.chunks[0].operations)?.actionId || null;
      const revised = await registerReview(freshPayload.account, freshPayload.chunks[0].operations,
        { actionId, reviewKey: `worksite:${deedUid}:${body.action || body.target}` });
      S.WORKSITE_MODAL_PREVIEW = { loading: false, error: null, payload: freshPayload, actionId: revised.actionId, terms };
      renderWorksiteModalBody(row);
      renderWorksiteVerdict(overlay, { tone: 'info', title: 'Review changed worksite terms', detail: 'The live worksite terms changed. Review them and sign again.' });
      return;
    }
    S.WORKSITE_MODAL_PREVIEW = { loading: false, error: null, payload: freshPayload, terms: preview.terms,
      actionId: preview.actionId || confirmationState(preview.payload.account,
        preview.payload.chunks[0].operations)?.actionId || null };
    preview = S.WORKSITE_MODAL_PREVIEW;
  } catch (error) {
    if (worksiteModalStillOpenFor(overlay, deedUid)) {
      renderWorksiteVerdict(overlay, { tone: 'danger', title: 'Fresh review unavailable', detail: String(error) });
      if (broadcastBtn) broadcastBtn.disabled = false;
    }
    return;
  }
  const chunk = preview.payload.chunks[0];
  chunk.cancelConstruction = preview.payload.kind === 'worksite_cancel';
  chunk.worksiteCompletion = preview.payload.kind === 'worksite_completion';
  chunk.whatText = worksiteWhatText(row, preview.payload);
  let staged;
  try { staged = chunk.worksiteCompletion || chunk.cancelConstruction ? {} : stagedInReview(preview.terms); }
  catch (error) {
    renderWorksiteVerdict(overlay, { tone: 'danger', title: 'Not signed', detail: error.message });
    if (broadcastBtn) broadcastBtn.disabled = false;
    return;
  }
  renderWorksiteVerdict(overlay, { tone: 'info', title: 'Waiting for wallet approval…', detail: '' });
  const closeIfOpen = () => { if (worksiteModalStillOpenFor(overlay, deedUid)) closeWorksiteModal(); };
  requestBroadcastThroughGate(preview.payload.account, chunk.operations, (response) => {
    const txId = response?.result?.id || response?.result?.tx_id || response?.tx_id;
    if (response?.success && txId) {
      closeIfOpen();
      reportWorksiteVerdict(deedUid, chunk, txId, { tone: 'info', title: 'Transaction sent', detail: 'Waiting for confirmation.', phase: 'accepted', state: 'is-sent' });
    }
  }, 'Posting', { actionId: preview.actionId || null, ...staged }).then(({ txId }) => {
    closeIfOpen();
    verifyWorksiteBroadcast(deedUid, chunk, txId);
  }).catch((error) => {
    if (error?.inclusionUnobserved || error?.ambiguousBroadcast) {
      closeIfOpen();
      // with or without an id the shared confirmer finds and confirms it; never a dead end.
      verifyWorksiteBroadcast(deedUid, chunk, error.txId || null);
      return;
    }
    // The broadcast never started (rejected or failed in Keychain): the modal stays and its footer says why.
    if (worksiteModalStillOpenFor(overlay, deedUid)) renderWorksiteVerdict(overlay, { tone: 'danger', title: 'Broadcast did not start', detail: String(error) });
    if (error?.retryable && broadcastBtn) broadcastBtn.disabled = false;
  });
}

// Domain-verifies the broadcast (never trusts the tx id alone) and refreshes the affected row only after domain
// confirmation. : one /api/op-verify read per call of the shared confirmer; its schedule, bounds and resume
// replace the former 6 x 2 s attempts and the pill's manual Check again. A missing id is found by its finder.
export async function verifyWorksiteBroadcast(deedUid, chunk, txId) {
  S.WORKSITE_MODAL_LAST_VERIFY = { deedUid, chunk, txId };
  const account = CURRENT_PLAYER || BOARD?.player;
  if (!txId) reportWorksiteVerdict(deedUid, chunk, null, { tone: 'info', title: 'Awaiting confirmation', detail: 'Signed — Ceres is finding the transaction on Hive; nothing is sent again.', phase: 'pending', state: 'is-pending' });
  const check = async (id, { signal } = {}) => {
    chunk.verificationAttempt = (chunk.verificationAttempt || 0) + 1;
    // fix round 2 (P1-6): an abandoned read is aborted; its late answer changes nothing.
    const response = await fetch(playerQueryAppend('/api/op-verify'), {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tx_id: id, operations: chunk.operations, verification_attempt: chunk.verificationAttempt }),
      ...(signal ? { signal } : {}),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.detail || `verification HTTP ${response.status}`);
    if (result.state === 'domain-confirmed') return { state: 'confirmed', result };
    if (result.state === 'game-refused' || result.state === 'domain-mismatch') return { state: 'refused', result };
    return { state: 'pending', result };
  };
  const answer = await confirmAction({ account, operations: chunk.operations, txId, check,
    onUpdate: (update) => {
      if (update.state !== 'pending') return;
      reportWorksiteVerdict(deedUid, chunk, update.txId || txId, update.unavailable
        ? { tone: 'caution', title: 'Awaiting confirmation', detail: 'The game result could not be read just now; Ceres keeps checking.', phase: 'pending', state: 'is-pending' }
        : worksiteVerdictForState(update.result?.state, null));
    } });
  const id = answer.txId || txId;
  const result = answer.result || {};
  if (answer.state === 'never-sent') {
    reportWorksiteVerdict(deedUid, chunk, id, { tone: 'danger', title: 'Worksite transaction not sent', detail: answer.error || 'Hive has no record of it. Nothing changed.', phase: 'refused', state: 'is-failed' });
    return;
  }
  if (answer.state === 'refused') {
    reportWorksiteVerdict(deedUid, chunk, id, worksiteVerdictForState(result.state, null, worksiteGameRefusalReason(result)));
    return;
  }
  balancesChanged({ player: CURRENT_PLAYER || BOARD?.player, assets: ['DEC', 'GRAIN', 'WOOD', 'STONE', 'IRON', 'AURA', 'RESEARCH'], id: `worksite:${id}` });
  // Phase 0 -- the approved copy (plan §4.3) names the plot and the exact ready
  // time, both of which only exist on the FRESH row, so the refresh is awaited first.
  for (const refreshedDeed of result.refreshed_deeds || []) await refreshConfirmedPlot(refreshedDeed);
  const freshRow = BOARD.plots.find((p) => p.deed_uid === deedUid);
  const verdict = (result.refresh_errors || []).length
    ? { tone: 'caution', title: 'Transaction confirmed', detail: noticeMessage(catalogNotice('verification_refresh_failed')), phase: 'confirmed-partial', state: 'is-confirmed-partial', terminal: true }
    : worksiteVerdictForState(result.state, freshRow);
  const completed = chunk.worksiteCompletion === true;
  if (completed || chunk.cancelConstruction) await refreshPlotHarvest(deedUid, { force: true });
  if (completed && !(result.refresh_errors || []).length) {
    verdict.title = 'Workers fed — worksite complete';
    verdict.detail = `${freshRow?.worksite_type || 'The worksite'} is now active${freshRow ? ` on ${formatPlotLabel(freshRow.plot)}` : ''}.`;
  }
  if (chunk.cancelConstruction && !(result.refresh_errors || []).length) {
    verdict.title = 'Transaction confirmed';
    verdict.detail = '';
  }
  reportWorksiteVerdict(deedUid, chunk, id, verdict);
}

export function worksiteChangeButtonHtml(row) {
  if (!row.building && (!Array.isArray(row.swap_targets) || row.swap_targets.length === 0) && !row.worksite_completion && !row.building_targets?.length) return '';
  // name the plot's actual worksite ("Change Grain Farm"); a plot with no worksite
  // name keeps the catalogue wording.
  const worksiteName = String(row.worksite_type || '').trim();
  const label = row.building ? 'Manage building' : row.planned_building ? `Preview: ${row.planned_building.name} L${row.planned_building.level}` : worksiteName ? `Change ${worksiteName}` : isFirstClear(row) ? 'Choose structure' : noticeMessage(catalogNotice('worksite_swap_open'));
  // No tipAttrs() here -- the hover tooltip would just restate the button's
  // own visible label. aria-label stays for the non-hover accessibility path.
  return `<button type="button" class="worksite-change-btn ceres-btn ceres-btn--secondary" data-control-density="compact" data-slot-action="open-worksite-modal" data-deed-uid="${esc(row.deed_uid)}" aria-label="${esc(label)}">${esc(label)}</button>`;
}

window.addEventListener('ceres:wallet-changed', () => {
  const el = document.getElementById('worksite-modal-overlay');
  if (!el || el.hidden) return;
  // Only the text changes ("HiveAuth has the request"): the wallet box beside it keeps its open code.
  if (orderSigning.asked) el.querySelector('[data-order-signing] .os-outcome-body > p').textContent = walletAsk('the order', 'Active').text;
  if (el.querySelector('.worksite-modal-panel')?.dataset.worksiteState === 'cancel') {
    const row = worksiteModalRow(el);
    if (row) renderWorksiteCancelBody(row);
  } else renderWorksiteFooter(el);
});
