import { resourceGroup } from './resources.js';
import { balancesChanged, onBalancesChanged } from './balances-bus.js';
import { plotBadgeHtml } from './checkout.js';
import { territorySlug, territoryCellHtml } from './icons.js';
import { RESOURCE_ORDER, resourceKeys, harvestResourceColumns, singlePlotHarvestLedger, observeHarvestResourceDividers, syncHarvestResourceDividers } from './harvest-resources.js';
import { netAfterCosts } from './harvest-net.js';
import { initCustomSelect } from './customSelect.js';
import { createHarvestRouting, hasSavedHarvestRouting, mintHarvestRunId, routingClientRunId } from './harvest-routing.js';
import { createRoutingSetup, loadEnabledRoutingKinds } from './routing-setup.js';
import { drawRoutePointers, patchRoutingWindow, schedulePointerRedraw, scrollRouteIndexByPage, scrollRouteIndexToActive, updateRouteScrollCue } from './routing-window.js';
import { harvestSuccessHtml, harvestSuccessHeadingHtml } from './harvest-results.js';
import { batchLedgerRows, batchSlotsHtml, batchRegionPlaqueHtml, batchRegionLedgerHtml, batchTotalHtml } from './harvest-ledger.js';
import { COMMIT_ICON } from './button-icons.js';
import { tipAttrs } from './tooltip.js';
import { walletReady, walletKind, walletControlsHtml, walletSigningStatus } from './wallet.js';
// the one shared harvest modal: single plot, research plot, and the header
// batch (All regions / One region / Selection). Built to the approved modal mockups.
// Broadcasting is behind the server's harvest_signing_enabled flag (OFF): the primary button
// reads "Signing not yet enabled — awaiting first on-chain test" until the maintainer's §10 test.
import { ART_REV } from './art.js';
import { requestSignatureThroughGate, prepareSigningBatch } from './broadcast-gate.js';
import { createLagMonitor } from './chain-lag.js';
import { confirmAction, confirmationState, registerReview, waitThrough } from './shared-confirmer.js';
import { resumeSignedQueue } from './transaction-queue.js';
import { BOARD, CURRENT_PLAYER, playerQueryAppend } from './board.js';
import { esc, formatPlotLabel, humanizeInstant, num, regionLabel } from './format.js';
import { ASSET_BASE } from './state.js';
import {
  advanceProjection, capacityLevel, fmt2, fmtDuration, fmtPct, noteServerNow, plotHarvest, plotTaxes, plotTaxesError, refreshPlotTaxes,
  refreshPlotHarvest, refreshHarvestedPlots, serverNowMs, subscribeTick, tokenIcon, tokenLabel, workOrderIconHtml,
} from './harvest-state.js';
import { BLUEPRINT_SYMBOL, buildingItemLabel } from './building-preview.js';
import { invalidateWorkOrderQueues, workOrderProgress } from './work-order-queue.js';
import { openRepeatWorkOrder, openWorksiteFeedModal } from './worksite.js';
import { stageToast } from './staging.js';
import { openOrderScreen, prepareOrderScreen } from './order-screen.js';
import { openRentSettings } from './rent-settings.js';
import { stepScreenStyles } from './step-screen.js';
import { plaque as regionPlaque } from './wallet-resources.js';
import { resourceSymbolsWhere } from './resources.js';

const SIGNING_OFF_TEXT = 'Signing not yet enabled — awaiting first on-chain test';
const HARVEST_ROUTING_ENABLED = false;
const COST_ORDER = resourceSymbolsWhere('cost_input'); // registry: GRAIN WOOD STONE IRON
const TOKEN_ORDER = RESOURCE_ORDER;
const X_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>';

function affordabilityRow(affordability, symbol) {
  return (affordability?.rows || []).find((row) => row.symbol === symbol) || null;
}

const M = {
  open: false, gen: 0, mode: 'batch', scopeKind: 'all', deedUids: [],
  selectedRegions: new Set(), state: null, preview: null, loading: false, error: null,
  expanded: new Set(), returnFocus: null, unsubscribe: null, run: null, player: null, openId: 0, walletControlId: null,
  selectedTaxes: new Set(), taxInit: false, taxAsked: new Set(), reviewing: null, routing: null, routingRunId: null, routingTerminal: false, harvestPreparing: false,
  v2: null, v2Kinds: [], v2OfferOnly: [], v2Signing: false,
  regionLayout: null, costsOpen: new Set(),
};

function overlay() {
  let el = document.getElementById('harvest-modal-overlay');
  if (el) return el;
  el = document.createElement('div');
  el.id = 'harvest-modal-overlay';
  el.className = 'harvest-overlay';
  el.hidden = true;
  el.innerHTML = '<div class="harvest-panel" role="dialog" aria-modal="true" aria-labelledby="harvest-modal-title"></div>';
  // the per-route pointers follow the list's scroll, late card art and window resizes.
  // one redraw per frame however many scroll or icon-load events arrive (each used to force a whole-page style pass).
  const redrawPointers = (event) => { if (!event || event.target?.closest?.('.r3-window, .r3-setup')) { schedulePointerRedraw(el, { cue: !!event?.target?.classList?.contains('r3-route-index') }); } };
  el.addEventListener('click', (event) => { const more = event.target?.closest?.('[data-r3-more]'); if (more && !more.disabled) scrollRouteIndexByPage(more); });
  el.addEventListener('scroll', redrawPointers, true);
  el.addEventListener('load', redrawPointers, true);
  window.addEventListener('resize', () => { if (!el.hidden) schedulePointerRedraw(el, { cue: true }); });
  onBalancesChanged(({ assets }) => { if (M.open && M.scopeKind !== 'orders' && !M.run?.busy && !M.routing?.busy && assets.some(a => ['DEC', 'SPS', 'GRAIN', 'WOOD', 'STONE', 'IRON', 'TIN', 'COPPER', 'RHODIUM', 'VANADIUM', 'RESEARCH', 'AURA'].includes(a))) { loadState(); loadPreview(); } }, { player: () => M.player });
  el.addEventListener('click', (event) => {
    if (event.target === el && !M.run?.busy && !M.routing?.busy) { closeHarvestModal(); return; }
    const plotJump = event.target.closest('.hm-order-meta [data-checkout-action="go"]');
    if (plotJump) {
      event.stopPropagation();
      const { deedUid } = plotJump.dataset;
      closeHarvestModal().then(async () => {
        const { revealStagedChange } = await import('./stage-navigation.js');
        await revealStagedChange({ deedUid });
      });
      return;
    }
    const v2Action = event.target.closest('[data-r3]');
    if (v2Action && v2Action.dataset.r3 !== 'toggle-member') { M.v2?.action(v2Action.dataset.r3, v2Action); return; }
    const decSource = event.target.closest('[data-hr-dec-source]');
    if (decSource) { M.routing?.change(decSource); return; }
    const routingAction = event.target.closest('[data-hr]');
    if (routingAction) { M.routing?.action(routingAction.dataset.hr, routingAction); return; }
    const action = event.target.closest('[data-hm]');
    if (action) handleAction(action, event);
  });
  el.addEventListener('change', (event) => {
    const target = event.target;
    if (target.matches('[data-r3="toggle-member"]')) { M.v2?.action('toggle-member', target); return; }
    if (target.matches('[data-r3-setting]')) { M.v2?.setting(target.dataset.r3Setting, target.value); return; }
    if (target.matches('[data-r3-field]')) { M.v2?.change(target.dataset.r3Field, Number(target.dataset.r3Index), target.value); return; }
    if (target.matches('[data-hr-field], [data-hr-reserve], [data-hr-member]')) { M.routing?.change(target); return; }
    if (target.matches('[data-hm-region-check]')) {
      const uid = target.value;
      if (target.checked) M.selectedRegions.add(uid); else M.selectedRegions.delete(uid);
      render();
    }
    if (target.matches('[data-hm-tax-check]')) {
      if (target.checked) M.selectedTaxes.add(target.value); else M.selectedTaxes.delete(target.value);
      render();
    }
  });
  // Escape closes from anywhere while the modal is open (focus can sit outside the panel
  // after a re-render); Tab is trapped inside the panel.
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && M.open && !M.run?.busy && !M.routing?.busy) { event.preventDefault(); if (M.v2) { M.v2.detach(); M.v2 = null; render(); } else closeHarvestModal(); }
  });
  // S10 / L4-07: a route chip is a focusable control; Enter and Space activate it like a click (keyboard users could not pick another approval).
  el.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    const chip = event.target?.closest?.('.r3-route-chip[role="button"]');
    if (!chip || chip.tagName === 'BUTTON') return;
    event.preventDefault();
    chip.click();
  });
  el.addEventListener('keydown', (event) => {
    const tab = event.target?.closest?.('.hm-tabs [role="tab"]');
    const tabs = tab && [...tab.parentElement.querySelectorAll('[role="tab"]')];
    if (tabs && ['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) {
      event.preventDefault();
      if (M.reviewing) return;
      const step = event.key === 'ArrowLeft' ? -1 : 1;
      const index = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1
        : (tabs.indexOf(tab) + step + tabs.length) % tabs.length;
      tabs[index].focus({ preventScroll: true });
      tabs[index].click();
      return;
    }
    if (event.key !== 'Tab') return;
    const focusable = [...el.querySelectorAll('button:not([disabled]), select:not([disabled]), input:not([disabled]), a[href], [tabindex="0"]')]
      .filter(node => node.tabIndex >= 0 && node.getClientRects().length);
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });
  document.body.appendChild(el);
  return el;
}

export function initHarvest() {
  document.getElementById('harvest-btn')?.addEventListener('click', () => openHarvestModal({}));
  document.getElementById('mobile-harvest-btn')?.addEventListener('click', () => openHarvestModal({}));
  const orderButtons = document.querySelectorAll('[data-work-orders-shortcut]');
  for (const button of orderButtons) button.addEventListener('click', () => openHarvestModal({ workOrders: true }));
  window.addEventListener('ceres:board-revealed', refreshReadyOrderCount);
  window.addEventListener('ceres:player-changed', () => setReadyOrderCount(null));
  document.addEventListener('visibilitychange', refreshReadyOrderCount);
  setInterval(refreshReadyOrderCount, 60_000);
  // The plot bars' sickle buttons live inside the board; one delegated listener serves them all.
  document.addEventListener('click', (event) => {
    const orders = event.target.closest('[data-harvest-action="claim-orders"]');
    if (orders) { event.stopPropagation(); openHarvestModal({ workOrders: true }); return; }
    const chip = event.target.closest('[data-harvest-action="open-plot"]');
    if (chip) { event.stopPropagation(); openHarvestModal({ deedUid: chip.dataset.deedUid }); return; }
    // a finished build's harvest box -- feed the workers via the existing worksite modal.
    const feed = event.target.closest('[data-harvest-action="feed-workers"]');
    if (feed) { event.stopPropagation(); openWorksiteFeedModal(feed.dataset.deedUid); }
  }, true);
}

let readyOrderRequest = null;
function setReadyOrderCount(count) {
  readyOrderRequest = null;
  for (const button of document.querySelectorAll('[data-work-orders-shortcut]')) {
    const badge = button.querySelector('.work-orders-shortcut-count');
    badge.hidden = !count;
    badge.textContent = count || '';
    button.setAttribute('aria-label', count ? `Work Orders, ${count} ready to claim` : 'Work Orders');
    button.dataset.tipBody = count ? `${count} ready to claim` : 'Review your production queues.';
  }
}

async function refreshReadyOrderCount() {
  if (document.hidden || document.documentElement.dataset.land199 !== 'true' || !BOARD?.player) return;
  const account = CURRENT_PLAYER || BOARD.player;
  if (account !== BOARD.player || readyOrderRequest?.account === account) return;
  const request = { account };
  readyOrderRequest = request;
  try {
    const response = await fetch(playerQueryAppend('/api/work-orders/ready'), { cache: 'no-store', signal: AbortSignal.timeout(15000) });
    const data = await response.json();
    if (readyOrderRequest !== request || account !== (CURRENT_PLAYER || BOARD?.player)) return;
    setReadyOrderCount(response.ok && Array.isArray(data.orders) ? data.orders.length : null);
  } catch {
    if (readyOrderRequest === request) setReadyOrderCount(null);
  }
}

export function openHarvestModal({ deedUid = null, workOrders = false } = {}) {
  const el = overlay();
  M.workOrders?.preparing?.abort();
  M.returnFocus = document.activeElement;
  M.gen += 1;
  M.player = CURRENT_PLAYER || BOARD?.player || null;
  if (!M.workOrders?.pending || M.workOrders.account !== M.player) M.workOrders = null;
  M.state = null; M.preview = null; M.loading = false; M.error = null; M.run = null; M.reviewing = null; M.routing = null; M.routingRunId = null; M.routingTerminal = false; M.harvestPreparing = false; M.expanded = new Set(); M.v2 = null; M.v2Kinds = []; M.v2Signing = false;
  M.tabScroll = new Map();
  M.tabMarkup = null;
  clearTimeout(M.waitingRefreshTimer);
  M.waitingRefreshNextAt = 0;
  M.regionLayout = batchRegionLayout(); M.costsOpen = new Set();
  M.selectedTaxes = new Set(); M.taxInit = false; M.taxAsked = new Set();
  M.lag = createLagMonitor();   // game lag behind Hive for this dialog
  if (!deedUid) refreshGameLag();
  if (deedUid) {
    M.mode = 'plot'; M.scopeKind = 'plot'; M.deedUids = [deedUid];
    M.selectedRegions = new Set();
  } else {
    M.mode = 'batch'; M.scopeKind = workOrders ? 'orders' : 'all'; M.deedUids = []; M.selectedRegions = new Set();
  }
  M.open = true;
  M.openId += 1;
  M.walletControlId = `harvest-${M.openId}`;
  // on the phone Harvest is part of the page (the page scrolls, so the browser bar can hide); the board's
  // scroll position is kept and restored on close.
  const phone = document.documentElement.classList.contains('ceres-lw-le-1279');
  if (phone && el.hidden) M.boardScrollY = window.scrollY;
  el.hidden = false;
  if (phone) window.scrollTo(0, 0);
  render();
  el.querySelector('.harvest-x')?.focus();
  M.unsubscribe?.();
  M.unsubscribe = subscribeTick(onTick);
  if (workOrders) { loadWorkOrders(); return; }
  loadState();
  if (!deedUid) loadRoutingKinds();
  if (deedUid) refreshPlotHarvest(deedUid, { force: !plotHarvest(deedUid) }).then(() => { if (M.open && (!M.run || M.routing)) render(); });
  loadPreview();
}

export async function closeHarvestModal() {
  M.workOrders?.preparing?.abort();
  if (M.routing?.busy && M.run?.phase !== 'pending') return;
  M.v2?.detach();
  M.v2 = null;
  const account = M.player;
  const routing = M.routing;
  const runId = routing?.runId || M.routingRunId;
  const terminal = routing ? routing.terminal : M.routingTerminal;
  const preserveHarvestRun = Boolean(M.routingRunId && (M.run || M.harvestPreparing));
  routing?.clear?.();
  M.routing = null;
  M.routingRunId = null;
  M.routingTerminal = false;
  M.error = null;
  const el = document.getElementById('harvest-modal-overlay');
  const wasOpen = el && !el.hidden;
  if (el) el.hidden = true;
  if (wasOpen && M.boardScrollY != null) { const y = M.boardScrollY; M.boardScrollY = null; requestAnimationFrame(() => window.scrollTo(0, y)); }
  M.open = false;
  clearTimeout(M.waitingRefreshTimer);
  clearTimeout(M.cooldownTimer);
  M.reviewing = null;
  M.gen += 1;
  M.unsubscribe?.();
  M.unsubscribe = null;
  const target = M.returnFocus?.isConnected ? M.returnFocus : document.getElementById('harvest-btn');
  target?.focus?.();
  if (runId && !terminal && !preserveHarvestRun) {
    try {
      const response = await fetch('/api/harvest/routing/stop?player=' + encodeURIComponent(account), {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ run_id: runId }), keepalive: true,
      });
      if (!response.ok) console.error('CERES_ROUTING_STOP_FAILED', runId);
    }
    catch (error) { console.error('CERES_ROUTING_STOP_FAILED', error); }
  }
}

export function harvestModalIsOpen() {
  return M.open;
}

export function harvestModalCanClose() {
  return M.open && !M.run?.busy && !M.routing?.busy;
}

async function loadRoutingKinds() {
  const openId = M.openId;
  const account = M.player;
  try {
    const result = await loadEnabledRoutingKinds(account);
    if (!M.open || M.openId !== openId || M.player !== account) return;
    M.v2Kinds = result.enabled_kinds.filter(kind => ['sale_dec', 'lp_wallet', 'lp_sell_half'].includes(kind));
    M.v2OfferOnly = Array.isArray(result.offer_only_kinds) ? result.offer_only_kinds : [];
    M.v2Signing = result.signing_enabled;
    render();
  } catch (_) {
    if (M.open && M.openId === openId) { M.v2Kinds = []; M.v2Signing = false; }
  }
}

async function loadState() {
  // Its own token: loadPreview() bumps M.gen right after, which must not discard this read.
  const openId = M.openId;
  if (M.stateReading === openId) return;
  M.stateReading = openId;
  const current = () => M.open && openId === M.openId;
  try {
    const resp = await fetch(playerQueryAppend('/api/harvest/state'));
    const data = await resp.json();
    if (!current()) return;
    if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
    noteServerNow(data.server_now);
    M.state = data;
    render();
  } catch (error) {
    if (current()) { M.error = `Harvest data unavailable: ${error.message || error}`; render(); }
  } finally {
    if (M.stateReading === openId) M.stateReading = null;
  }
}

// two batch tabs, "All regions" and "Regions" (checkbox list). Both read the same fresh
// all-regions quote once; ticking a region only re-derives totals, never refetches or re-lays out.
function currentScope() {
  if (M.mode === 'plot') return { kind: 'deeds', deed_uids: M.deedUids };
  return { kind: 'all' };
}

const chunkIntentKey = chunk => JSON.stringify((chunk?.members || []).map(member =>
  [member.op, member.region_uid, member.deed_uid, member.deed_uids]).sort());

async function loadPreview(expiryRefresh = false) {
  const scope = currentScope();
  M.gen += 1;
  const gen = M.gen;
  const priorPreview = M.preview;
  M.error = null;
  M.loading = !!scope;
  render();
  if (!scope) return;
  try {
    const resp = await fetch(playerQueryAppend('/api/harvest/preview'), {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ scope }),
    });
    const data = await resp.json();
    if (gen !== M.gen) return;
    if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
    noteServerNow(data.server_now);
    data.actionIds = await Promise.all((data.chunks || []).map(async (chunk, index) =>
      (await registerReview(M.player, chunk.operations, { actionId: priorPreview?.actionIds?.[index] || null,
        reviewKey: `harvest:${JSON.stringify(scope)}:${index}` })).actionId));
    if (gen !== M.gen) return;
    M.preview = data;
  } catch (error) {
    if (gen === M.gen) {
      M.error = `Fresh harvest review unavailable: ${error.message || error}`;
      if (expiryRefresh) M.preview = priorPreview;
    }
  } finally {
    if (gen === M.gen) { M.loading = false; render(); }
  }
}

function handleAction(el, event) {
  const action = el.dataset.hm;
  if (action === 'routing-back') { M.v2?.detach(); M.v2 = null; render(); return; }
  if (action === 'routing') { openRouting(); return; }
  // (maintainer: "Closing the routing window closes ALL harvest screens instead of returning to the previous harvest
  // screen"): while routing is open, X (and Escape) go back to the harvest screen it came from, like "Back to harvest".
  if (action === 'close') { if (M.v2) { M.v2.detach(); M.v2 = null; render(); return; } closeHarvestModal(); return; }
  if (action === 'show-costs') {
    const uid = el.dataset.region || 'total';
    if (M.costsOpen.has(uid)) M.costsOpen.delete(uid); else M.costsOpen.add(uid);
    render();
    return;
  }
  if (action === 'claim-orders') { claimReadyWorkOrders(); return; }
  if (action === 'new-order') {
    openInstead(openOrderScreen);
    return;
  }
  if (action === 'repeat-orders') {
    openInstead(() => openOrderScreen(null, { many: true }));
    return;
  }
  if (action === 'rent-settings') {
    openInstead(openRentSettings);
    return;
  }
  if (action === 'repeat-order') {
    repeatHarvestWorkOrder(el.dataset.orderId).catch(error => stageToast(error.message, true));
    return;
  }
  if (action === 'reload-orders') { loadWorkOrders(); return; }
  if (action === 'scope') {
    const kind = el.dataset.kind;
    if (M.reviewing || kind === M.scopeKind || !harvestTabs().some(([tab]) => tab === kind)) return;
    if (M.scopeKind === 'orders') M.workOrders?.preparing?.abort();
    M.scopeKind = kind;
    M.expanded = new Set();
    if (kind === 'orders') { loadWorkOrders(); return; }
    if (!M.state) loadState();
    if (kind !== 'taxes' && !M.preview && !M.loading) { loadPreview(); return; }
    render();
    return;
  }
  if (action === 'tax-kind') {
    // one button per kind -- selects every claimable Keep (Castle), or deselects them when all are ticked.
    const deeds = taxPlots().filter((p) => p.kind === el.dataset.kind && taxHeld(p.deed_uid).length).map((p) => p.deed_uid);
    const all = deeds.length && deeds.every((d) => M.selectedTaxes.has(d));
    deeds.forEach((d) => { if (all) M.selectedTaxes.delete(d); else M.selectedTaxes.add(d); });
    render();
    return;
  }
  if (action === 'toggle-region') {
    const uid = el.dataset.region;
    if (M.expanded.has(uid)) M.expanded.delete(uid); else M.expanded.add(uid);
    render();
    return;
  }
  if (action === 'funded-only') {
    const funded = (M.preview?.regions || []).filter((r) => r.status === 'included').map((r) => r.region_uid);
    M.scopeKind = 'regions'; M.mode = 'batch'; M.deedUids = [];
    M.selectedRegions = new Set(funded);
    render();
    return;
  }
  if (action === 'confirm') { event.preventDefault(); if (el.getAttribute('aria-disabled') !== 'true') confirmHarvest(); return; }
  if (action === 'stop' && M.run) { M.run.stop = true; render(); }
  if (action === 'refresh') { if (M.deedUids[0]) refreshPlotHarvest(M.deedUids[0], { force: true }); loadPreview(); }
}

// rendering

function tok(token, amount, { small = true } = {}) {
  const icon = tokenIcon(token);
  return `<span class="hm-tok">${icon ? `<img src="${icon}" alt="">` : ''}${amount != null ? `<b>${fmt2(amount)}</b>` : ''}${small ? `<small>${esc(tokenLabel(token))}</small>` : ''}</span>`;
}

function sortedTokens(obj) {
  return Object.keys(obj || {}).sort((a, b) => (TOKEN_ORDER.indexOf(a) < 0 ? TOKEN_ORDER.length : TOKEN_ORDER.indexOf(a)) - (TOKEN_ORDER.indexOf(b) < 0 ? TOKEN_ORDER.length : TOKEN_ORDER.indexOf(b)) || a.localeCompare(b));
}

function regionTitle(r) {
  return `Region ${esc(r.region_number || '')}`;
}

function isTaxCollection() {
  return M.scopeKind === 'taxes' || (M.mode === 'plot' && String(BOARD?.plots.find((p) => p.deed_uid === M.deedUids[0])?.resource || '').toUpperCase() === 'TAX');
}

function titleHtml() {
  if (M.v2) return `<h2 id="harvest-modal-title">Harvest routing</h2><p>${esc(M.player)}</p>`;
  if (M.routing) return `<h2 id="harvest-modal-title">Harvest &amp; routing</h2><p>${esc(M.player)}</p>`;
  if (M.run?.phase === 'success') return harvestSuccessHeadingHtml(M.run, { tax: isTaxCollection(), player: M.player });
  if (['confirming', 'pending'].includes(M.run?.phase)) return `<h2 id="harvest-modal-title">Waiting for the game’s results</h2><p>${esc(M.player || '')}</p>`;
  if (M.run?.phase === 'queued') return `<h2 id="harvest-modal-title">Sending transactions</h2><p>${esc(M.player || '')}</p>`;
  const player = esc(M.player || '');
  if (M.mode === 'plot') {
    const row = BOARD?.plots.find((p) => p.deed_uid === M.deedUids[0]);
    const label = row ? formatPlotLabel(row.plot) : M.deedUids[0];
    const sub = [row?.terrain, row?.worksite_type, M.player].filter(Boolean).map(esc).join(' · ');
    const isTax = String((BOARD?.plots.find((p) => p.deed_uid === M.deedUids[0]) || {}).resource || '').toUpperCase() === 'TAX';
    return `<h2 id="harvest-modal-title">${isTax ? 'Collect taxes · plot' : 'Harvest plot'} ${esc(label)}</h2><p>${sub}</p>`;
  }
  return `<div class="hm-account-heading"><h2 id="harvest-modal-title">Harvest</h2>${player ? `<span>${player}</span>` : ''}</div>`;
}

// Owner 2026-12-29: opening the work orders always shows what the game says now. A list read earlier is never shown again, also not while a claim is open.
async function loadWorkOrders(note = '') {
  prepareOrderScreen();
  const state = M.workOrders ||= { account: M.player, orders: null };
  if (state.loading) { render(); return; }
  if (state.busy && !state.pending) { state.reread = true; render(); return; }   // a claim is being prepared from this list: read again right after it
  const claims = state.claims;
  state.loading = true;
  state.failed = false;
  state.orders = null;
  if (!state.pending) state.message = note || 'Loading work orders…';
  const current = () => M.open && M.scopeKind === 'orders' && M.workOrders === state;
  render();
  try {
    const response = await fetch(playerQueryAppend('/api/work-orders'), { cache: 'no-store' });
    const data = await response.json();
    if (!response.ok || !Array.isArray(data.orders)) throw new Error(data.detail || 'Could not load work orders.');
    if (state.claims !== claims) { state.loading = false; loadWorkOrders(state.message); return; }   // claimed while this read was on its way
    state.orders = data.orders;
    if (state.account === (CURRENT_PLAYER || BOARD?.player)) setReadyOrderCount(claimableWorkOrders(state).length);
    if (!state.pending && state.message === 'Loading work orders…') state.message = '';
  } catch (error) {
    if (!state.pending) state.message = error.message;
    state.failed = true;
  }
  state.loading = false;
  if (current()) render();
}

function claimableWorkOrders(state) {
  return state?.orders?.filter(order => order.status === 1) || [];
}

function workOrderPlaceholders(title, ready = false) {
  const card = `<li class="hm-order-card hm-order-loading${ready ? ' is-ready' : ''}">
    <div class="hm-order-meta"><span class="hm-placeholder hm-placeholder-badge"></span></div>
    <div class="hm-order-item"><span class="hm-placeholder hm-order-icon"></span><span class="hm-placeholder hm-placeholder-line"></span></div>
    <div class="hm-order-details"><span class="hm-placeholder hm-placeholder-line"></span>
      ${ready ? '' : '<span class="hm-meter"></span><span class="hm-placeholder hm-placeholder-line"></span>'}</div>
    </li>`;
  return `<section class="hm-order-group" aria-hidden="true"><h3 class="hm-sec-h">${title}</h3>
    <ul class="hm-order-grid">${card.repeat(5)}</ul></section>`;
}

function workOrderSlots(order, plot) {
  const capacity = plot?.building?.queue_slots;
  const used = order.queue_occupied;
  return Number.isSafeInteger(capacity) && capacity > 0 && Number.isSafeInteger(used)
    && used >= order.queue_count && used <= capacity ? { capacity, used, free: capacity - used } : null;
}

function workOrderStartsIn(start, now) {
  const hours = (Date.parse(start) - now) / 3.6e6;
  return hours <= 0 ? 'Starting now' : hours < 1 / 60 ? 'Starts in under 1 min' : `Starts in ${fmtDuration(hours)}`;
}

function workOrderTimeLeft(end, now) {
  const hours = (Date.parse(end) - now) / 3.6e6;
  return hours <= 0 ? 'Finish due' : hours < 1 / 60 ? 'Under 1 min left' : `${fmtDuration(hours)} left`;
}

// The maintainer's share of an order in a rented building, as the game reports it.
function orderRentalText({ rental }, digits) {
  const share = rental.fee_percent != null ? `${num(rental.fee_percent, 1)}%` : rental.fee_quantity != null ? num(rental.fee_quantity, digits) : '';
  // The card has room for the share; the maintainer's name can be long and stands in the tooltip.
  return { short: share ? `Rented, ${share}` : 'Rented', full: share ? `Rented, ${share} to ${rental.owner}` : `Rented from ${rental.owner}` };
}

// Whether someone else's building runs empty is not the player's concern.
function isLastRunningOrder(order) {
  return !order.rental && order.status === 2 && order.queue_position === 1 && order.queue_count === 1;
}

// Why a rented building takes no further order now. Unread facts block nothing: the order screen checks them again.
function rentalBlocked({ rentable, queue_used: used, queue_size: size }) {
  if (rentable === false) return 'The owner no longer rents out this building.';
  return size != null && used >= size ? `The queue is full: ${used} of ${size} slots used.` : '';
}

async function repeatHarvestWorkOrder(orderId) {
  const account = M.player;
  const order = M.workOrders?.orders?.find(item => String(item.work_order_id) === orderId);
  if (!order?.repeat_order || ![1, 2, 3].includes(order.status) || BOARD?.player !== account) return;
  if (order.rental) {
    if (rentalBlocked(order.rental)) return;
    await openInstead(() => openOrderScreen({ ...order.repeat_order, plotId: order.plot_id, rental: order.rental }));
    return;
  }
  const plot = BOARD.plots.find(row => String(row.plot_id) === String(order.plot_id));
  if (!plot?.building || plot.is_construction) throw new Error('The building for this order is unavailable.');
  await closeHarvestModal();
  if (M.open || BOARD?.player !== account || !BOARD.plots.includes(plot)) return;
  await openRepeatWorkOrder(plot, order.repeat_order);
}

function workOrdersHtml() {
  const state = M.workOrders;
  if (!state?.orders) {
    if (state?.failed) return '<p class="hm-dim">Work orders unavailable.</p>';
    return `<div class="hm-orders"><span class="sr-only" role="status">Loading work orders…</span>
      ${workOrderPlaceholders('Ready to claim', true)}
      ${workOrderPlaceholders('In progress')}${workOrderPlaceholders('Queued')}</div>`;
  }
  const orders = [...state.orders].sort((a, b) => (a.status ?? 4) - (b.status ?? 4)
    || (Date.parse(a.end_date) || Infinity) - (Date.parse(b.end_date) || Infinity));
  const plots = new Map((BOARD?.plots || []).map(plot => [String(plot.plot_id), plot]));
  const ownQueues = new Map();
  for (const order of orders) {
    if (!order.plot_id || ![2, 3].includes(order.status)) continue;
    const key = order.plot_id;
    if (!ownQueues.has(key)) ownQueues.set(key, []);
    ownQueues.get(key).push(order);
  }
  const ownPositions = new Map();
  for (const queue of ownQueues.values()) {
    queue.sort((a, b) => a.status - b.status
      || (Date.parse(a.start_date) || 0) - (Date.parse(b.start_date) || 0) || a.work_order_id - b.work_order_id);
    queue.forEach((order, index) => ownPositions.set(order, [index + 1, queue.length]));
  }
  const orderCard = (order, ready) => {
      const name = buildingItemLabel(order.item_symbol || '');
      const progress = ready ? null : workOrderProgress(order, serverNowMs());
      const percent = Math.floor(progress);
      const plot = plots.get(String(order.plot_id));
      const badge = plot?.plot && plot.deed_uid ? plotBadgeHtml(plot, plot.deed_uid)
        : order.rental?.plot ? plotBadgeHtml(order.rental, '', { static: true }) : '';
      const blueprint = BLUEPRINT_SYMBOL.test(order.item_symbol);
      const digits = blueprint ? 3 : 2;
      const primaryAmount = ready ? order.player_quantity ?? order.total_quantity : order.total_quantity;
      const amount = primaryAmount == null ? '' : `<span class="hm-order-quantity">${num(primaryAmount, digits)}</span>`;
      const destinationUid = order.destination_region_uid;
      const destination = blueprint ? 'blueprint balance'
        : destinationUid ? regionLabel(destinationUid).toLowerCase() : '';
      const destinationHtml = destination ? `<small class="hm-order-destination">To ${esc(destination)}</small>` : '';
      const amountDetail = ready
        ? (order.total_quantity != null && primaryAmount !== order.total_quantity ? `${num(order.total_quantity, digits)} produced` : '')
        : (order.player_quantity == null ? '' : `${num(order.player_quantity, digits)} net on claim`);
      const progressHtml = progress == null ? '' : `<div class="hm-order-progress"><span class="hm-meter" role="progressbar" aria-valuenow="${percent}" aria-label="${esc(name)} work order progress" style="--pct:${progress}%"${order.status === 2 ? ` data-order-start="${esc(order.start_date)}" data-order-end="${esc(order.end_date)}"` : ''}><i></i></span><small aria-hidden="true">${percent}%</small></div>`;
      const end = order.status === 2 || order.status === 3 ? humanizeInstant(order.end_date, { compactDate: true }) : null;
      const finish = end ? `<small class="hm-order-finish"><time datetime="${esc(order.end_date)}" title="${esc(end.absolute)}" aria-label="${order.status === 3 ? 'Estimated finish' : 'Finishes'} ${esc(end.absolute)}">${esc(end.local)}</time>${order.status === 2 ? `<span class="hm-order-time-left" data-order-finish="${esc(order.end_date)}">${esc(workOrderTimeLeft(order.end_date, serverNowMs()))}</span>` : Number.isFinite(Date.parse(order.start_date)) ? `<span class="hm-order-time-left" data-order-begin="${esc(order.start_date)}">${esc(workOrderStartsIn(order.start_date, serverNowMs()))}</span>` : ''}</small>`
        : order.status === 3 ? '<small class="hm-order-finish">Finish estimate unavailable</small>' : '';
      const fullQueue = !ready && Number.isSafeInteger(order.queue_position) && Number.isSafeInteger(order.queue_count)
        && order.queue_position >= 1 && order.queue_position <= order.queue_count;
      const position = fullQueue ? [order.queue_position, order.queue_count] : ownPositions.get(order);
      const scope = fullQueue ? 'in the building queue' : 'of your orders on this plot';
      const lastOrder = isLastRunningOrder(order);
      const blocked = order.rental ? rentalBlocked(order.rental) : '';
      const addOrder = order.repeat_order && (order.rental || (plot?.building && !plot.is_construction))
        ? `<button type="button" class="ceres-btn ceres-btn--secondary hm-order-add" data-control-density="compact"
            data-control-mode="icon" aria-label="New order"${blocked ? ' aria-disabled="true"' : ''}${tipAttrs({ title: 'New order', body: blocked || (order.rental ? 'Order the same again in this building. You check it before you sign.' : 'Open a new order with these settings.') })}
            data-hm="repeat-order" data-order-id="${esc(order.work_order_id)}">
            <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>
          </button>` : '';
      const controls = badge || addOrder ? `<div class="hm-order-meta-controls">${badge}${addOrder}</div>` : '';
      const slots = fullQueue ? workOrderSlots(order, plot) : null;
      const occupancy = slots ? `${slots.used} of ${slots.capacity} queue slots used.` : '';
      const queueText = position ? `${fullQueue ? 'Queue' : 'Your orders'} ${position[0]} of ${position[1]}` : '';
      const rented = order.rental && orderRentalText(order, digits);
      const count = rented ? `<span class="hm-order-rental"${tipAttrs({ title: rented.full,
        body: [queueText && `${queueText}.`, occupancy].filter(Boolean).join(' ') })}>${esc(rented.short)}</span>`
        : position ? `<span class="hm-order-position"${tipAttrs({ title: `${position[0]} of ${position[1]} ${scope}`,
        body: [occupancy, lastOrder ? 'Last running order. Start a new order to keep producing.' : ''].filter(Boolean).join(' '), severity: lastOrder ? 'caution' : '' })}>${queueText}</span>` : '';
      return `<li class="hm-order-card${ready ? ' is-ready' : lastOrder ? ' is-queue-low' : ''}${order.rental ? ' is-rented' : ''}">
        ${controls || count ? `<div class="hm-order-meta">${controls}${count}</div>` : ''}
        <div class="hm-order-item"${amountDetail ? tipAttrs({ title: amountDetail }) : ''}>${workOrderIconHtml(order.item_symbol, 'hm-order-icon')}<div>${amount}<strong>${esc(name)}</strong>${destinationHtml}</div></div>
        ${progressHtml}${finish}</li>`;
  };
  const group = (title, items, ready = false) => !items.length ? '' : `<section class="hm-order-group"><h3 class="hm-sec-h">${title} <span>${items.length}</span></h3>
    <ul class="hm-order-grid">${items.map(order => orderCard(order, ready)).join('')}</ul></section>`;
  if (!orders.length) return '<p class="hm-dim">No current work orders.</p>';
  return `<div class="hm-orders">
    ${group('Ready to claim', orders.filter(order => order.status === 1), true)}
    ${group('In progress', orders.filter(order => order.status === 2))}
    ${group('Queued', orders.filter(order => order.status === 3))}
    ${group('Other orders', orders.filter(order => ![1, 2, 3].includes(order.status)))}</div>`;
}

// Both happen before the next frame, so the board never shows in between.
async function openInstead(open) {
  try {
    await stepScreenStyles();
    const closing = closeHarvestModal();
    if (!M.open) await Promise.all([closing, open()]);
  } catch (error) { stageToast(error.message, true); }
}

async function claimReadyWorkOrders() {
  const state = M.workOrders;
  const account = M.player;
  if (M.scopeKind !== 'orders' || !claimableWorkOrders(state).length || state.busy || state.pending || state.loading || state.failed || !walletReady(account)) return;
  const preparation = new AbortController();
  const current = () => M.open && M.scopeKind === 'orders' && M.workOrders === state && account === (CURRENT_PLAYER || BOARD?.player);
  const deadline = setTimeout(() => {
    preparation.abort(new Error('The wallet was not opened. Try claiming again.'));
    state.message = 'The wallet did not open. Cancelling the claim preparation…';
    if (current()) render();
  }, 20000);
  state.preparing = preparation;
  state.busy = true;
  state.message = 'Checking completed orders…';
  render();
  try {
    const response = await fetch(playerQueryAppend('/api/work-orders/claim-preview'), { method: 'POST', signal: preparation.signal });
    const quote = await response.json();
    if (!current()) return;
    if (!response.ok) {
      if (response.status === 409) state.orders = state.orders.filter(order => order.status !== 1);
      throw new Error(quote.detail || 'Could not review the claim.');
    }
    const operations = quote.chunks?.[0]?.operations;
    if (quote.account !== account || quote.key_tier !== 'Posting' || operations?.length !== 1) throw new Error('The review did not match this wallet.');
    const orderIds = orders => orders.map(order => String(order.work_order_id)).sort().join(',');
    if (orderIds(claimableWorkOrders(state)) !== orderIds(quote.orders)) {
      const readyIds = new Set(quote.orders.map(order => String(order.work_order_id)));
      state.orders = [...quote.orders.map(order => ({ ...order, status: 1 })),
        ...state.orders.filter(order => order.status !== 1 && !readyIds.has(String(order.work_order_id)))];
      state.message = 'The queue changed. Review the updated orders.';
      return;
    }
    state.message = 'Preparing the wallet request…';
    render();
    const review = await registerReview(account, operations, { reviewKey: 'work-orders:claim-all' });
    if (!current()) return;
    preparation.signal.throwIfAborted();
    const sent = await requestSignatureThroughGate(account, operations, () => {}, 'Posting', null, {
      actionId: review.actionId,
      preparationSignal: preparation.signal,
      onWalletRequested: () => {
        if (!current()) throw new Error('The work order review was closed.');
        clearTimeout(deadline);
        state.preparing = null;
        state.pending = true;
        state.message = 'Approve the claim in your wallet. You can close this window while it finishes.';
        if (state.reread) { state.reread = false; loadWorkOrders(); } else render();
      },
    });
    try { await sent.submitted; } catch (error) {
      if (error?.neverSent || error?.broadcasted === false) { state.pending = false; throw error; }
    }
    state.message = 'Checking the claim with the game…';
    if (current()) render();
    const check = async (txId, { signal } = {}) => {
      const result = await fetch(playerQueryAppend('/api/op-verify'), { method: 'POST', signal,
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ tx_id: txId, operations }) });
      const data = await result.json();
      if (!result.ok) throw new Error(data.detail || 'Claim result unavailable.');
      if (data.state === 'domain-confirmed') return { state: 'confirmed', result: data };
      if (['game-refused', 'domain-mismatch'].includes(data.state)) return { state: 'refused', result: data };
      return { state: 'pending', result: data };
    };
    const verdict = await confirmAction({ account, operations, txId: sent.txId, check,
      onUpdate: update => { if (update.timedOut) { state.message = update.message; if (current()) render(); } } });
    if (verdict.state === 'confirmed') {
      state.pending = false;
      state.claims = (state.claims || 0) + 1;
      if (state.orders) state.orders = state.orders.filter(order => order.status !== 1);
      state.message = 'Work orders claimed.';
      invalidateWorkOrderQueues();
      balancesChanged({ player: account, assets: quote.orders.map(order => order.item_symbol) });
    } else if (['never-sent', 'refused'].includes(verdict.state)) {
      state.pending = false;
      state.message = verdict.result?.op_outcomes?.find(op => op.outcome === 'refused')?.error || (verdict.timedOut && verdict.error) || 'The claim did not apply.';
    } else {
      state.message = 'Claim submitted. The game has not confirmed it yet.';
    }
  } catch (error) {
    if (state.preparing || error.broadcasted === false || error.neverSent) state.pending = false;
    state.message = preparation.signal.aborted ? 'The wallet was not opened. Try claiming again.' : error.message;
  } finally {
    clearTimeout(deadline);
    state.preparing = null;
    state.busy = false;
    if (state.orders && account === (CURRENT_PLAYER || BOARD?.player)) setReadyOrderCount(claimableWorkOrders(state).length);
    const reread = state.reread;
    state.reread = false;
    if (current()) { if (reread) loadWorkOrders(state.message); else render(); }
  }
}

function harvestTabs() {
  const tabs = [['all', 'All regions'], ['regions', 'Regions']];
  if (taxPlots().length) tabs.push(['taxes', 'Taxes']);
  if (document.documentElement.dataset.land199 === 'true') tabs.push(['orders', 'Work Orders']);
  return tabs;
}

function capacityCard(a, pending = false) {
  if (!a?.known) return '';
  if (pending) return '<div class="hm-card"><div class="hm-cap" data-level="ok" style="--pct:0%"><div class="hm-cap-top"><span class="hm-lbl">Worksite capacity</span><b><span class="hm-skel is-num" aria-hidden="true"></span></b><span class="hm-dim">· holds 1 week of production</span></div><span class="hm-meter"><i></i></span></div></div>';
  const level = capacityLevel(a.pct);
  const rest = a.full ? '· production paused · holds 1 week of production' : `· full in ${fmtDuration(a.hoursToFull)} · holds 1 week of production`;
  return `<div class="hm-card"><div class="hm-cap" data-level="${level}" data-hl="cap" style="--pct:${a.pct.toFixed(2)}%"><div class="hm-cap-top"><span class="hm-lbl">Worksite capacity</span><b data-hl="cap-pct">${fmt2(a.pct)}% full</b><span class="hm-dim" data-hl="cap-rest">${rest}</span></div><span class="hm-meter"><i></i></span></div></div>`;
}

// a Keep/Castle's claim view -- every resource it holds, the total and its storage fill; no costs.
function taxClaimHtml(deedUid, row) {
  const t = plotTaxes(deedUid);
  if (!t) {
    // a failed or just-tried read resolved at once with no data, re-rendered, re-read ... forever and froze
    // the page. Read once per open; redraw only when the read brought data or an error.
    const error = plotTaxesError(deedUid);
    if (error) return `<div class="hm-card"><p class="hm-dim">Tax read unavailable (${esc(error)}) — close and reopen to try again.</p></div>`;
    if (M.taxReading !== deedUid) {
      M.taxReading = deedUid;
      refreshPlotTaxes(deedUid, { force: true }).then(() => {
        if (M.taxReading === deedUid) M.taxReading = null;
        if (M.deedUids?.[0] === deedUid && (plotTaxes(deedUid) || plotTaxesError(deedUid))) render();
      });
    }
    return '<div class="hm-card"><p class="hm-dim">Reading the collected taxes…</p></div>';
  }
  const held = (t.tokens || []).filter((item) => Number(item.balance) > 0);
  const capacity = Number(t.capacity) || 0;
  const pct = capacity > 0 ? Math.min(100, (Number(t.total) / capacity) * 100) : 0;
  const name = String(row?.worksite_type || '').toUpperCase() === 'KEEP' ? 'keep' : 'castle';
  const list = held.slice().sort((a, b) => resourceKeys({ [a.token]: 1, [b.token]: 1 }).indexOf(a.token) - resourceKeys({ [a.token]: 1, [b.token]: 1 }).indexOf(b.token)).map((item) => `<div class="hm-total">${tokenIcon(item.token) ? `<img src="${tokenIcon(item.token)}" alt="">` : ''}<span><b>${fmt2(item.balance)}</b><small>${esc(tokenLabel(item.token))}</small></span></div>`).join('');
  const body = held.length
    ? `<h3 class="hm-sec-h">You collect · ${held.length} resource${held.length === 1 ? '' : 's'}</h3><div class="hm-totals">${list}</div><p class="hm-hint">Every resource is collected at once. A tax claim has no costs.</p>`
    : `<p>Nothing collected yet — this ${name} holds no taxes right now.</p>`;
  return `<div class="hm-card hm-resource-summary">${body}</div><div class="hm-card"><div class="hm-cap" data-level="ok" style="--pct:${pct.toFixed(2)}%"><div class="hm-cap-top"><span class="hm-lbl">Tax storage</span><b>${fmt2(pct)}% full</b><span class="hm-dim">· ${fmt2(Number(t.total))} of ${fmt2(capacity).replace(/\.00$/, '')}</span></div><span class="hm-meter"><i></i></span></div></div>`;
}

function plotBodyHtml() {
  const data = plotHarvest(M.deedUids[0]);
  const row = BOARD?.plots.find((p) => p.deed_uid === M.deedUids[0]);
  // the snapshot only lays the view out; every number waits for the fresh plot read.
  const p = data?.projection || row?.harvest;
  const pending = !data?.projection;
  if (!p) return `<div class="hm-card"><p class="hm-dim">${M.error ? esc(M.error) : 'Reading this plot’s harvest…'}</p></div>`;
  if (p.state === 'tax_collection') return taxClaimHtml(M.deedUids[0], row);
  if (!['harvesting', 'idle'].includes(p.state)) {
    const msg = { tax_collection: 'Tax collection is separate and not part of harvest.', construction: 'Under construction — nothing to harvest yet.', no_project: 'No worksite on this plot.' }[p.state] || 'Harvest data unavailable.';
    return `<div class="hm-card"><p>${esc(msg)}</p>${p.state === 'unavailable' ? '<button type="button" class="hm-btn ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-hm="refresh">Refresh</button>' : ''}</div>`;
  }
  const a = advanceProjection(p);
  const SK = '<span class="hm-skel is-num" aria-hidden="true"></span>';
  const n2 = (v) => (pending ? SK : fmt2(v));
  const icon = tokenIcon(p.token);
  const token = tokenLabel(p.token);
  const bal = data?.region_balances || null;
  const costRows = [...new Map((p.costs || []).map(c => [c.symbol, c])).values()]
    .sort((x, y) => COST_ORDER.indexOf(x.symbol) - COST_ORDER.indexOf(y.symbol)).map((c) => {
    const now = a.costs[c.symbol];
    const have = bal ? bal[c.symbol] : null;
    const affordability = affordabilityRow(data?.affordability, c.symbol);
    const available = affordability?.available ?? have;
    const after = affordability?.after ?? (available != null && now != null ? available - now : null);
    const short = Number(affordability?.short || 0) > 0;
    const afterCell = after == null ? '<td data-label="After harvest">—</td>' : short ? `<td data-label="After harvest" class="hm-need" data-hl="after-${c.symbol}">Short ${fmt2(affordability.short)} before harvest</td>` : `<td data-label="After harvest" class="hm-okc" data-hl="after-${c.symbol}">${fmt2(after)}</td>`;
    if (pending) return `<tr><td>${tok(c.symbol, null)}</td><td data-label="Region balance">${SK}</td><td data-label="After harvest">${SK}</td></tr>`;
    return `<tr><td>${tok(c.symbol, null)}</td><td data-label="Region balance">${available == null ? 'Unavailable' : fmt2(available)}</td>${afterCell}</tr>`;
  }).join('');
  const discount = Number(p.food_discount || 0);
  const names = (row?.food_discount_cards || []).map((c) => c.name).filter(Boolean);
  const discNote = discount < 0
    ? `Includes <b>−${fmt2(-discount * 100)}%</b> grain cost discount${names.length ? ` (${esc(names.join(', '))})` : ''}. Costs are calculated at harvest.`
    : 'No cost discount on this plot. Costs are calculated at harvest.';
  const f = p.finds || {};
  const frag = f.fragment_eligibility === 'eligible'
    ? `<div class="hm-find"><img src="${ASSET_BASE}/totems/totem-common.png" alt=""><span><b data-hl="frag">${pending ? SK : fmtPct(a.fragment)}</b><small>Totem fragment chance</small></span></div>` : '';
  const ll = f.labors_luck_eligibility === 'eligible'
    ? `<div class="hm-find"><img src="${ASSET_BASE}/abilities/ability_labors-luck.png" alt=""><span><b data-hl="ll">${pending ? SK : fmtPct(a.laborsLuck)}</b><small>Labor's Luck card chance</small></span></div>` : '';
  const finds = frag || ll ? `<div class="hm-card"><h3 class="hm-sec-h">Possible finds</h3><div class="hm-finds">${frag}${ll}</div><p class="hm-hint">Chances, not predictions.</p></div>` : '';
  const nextOp = Date.parse(p.next_op_allowed_date || '');
  const cooldown = Number.isFinite(nextOp) && nextOp > Date.now() ? `<div class="hm-alert is-info">Next harvest allowed in ${fmtDuration((nextOp - Date.now()) / 3.6e6)}.</div>` : '';
  const short = data?.affordability?.status === 'short'
    ? `<div class="hm-alert"><span aria-hidden="true">⚠</span><span><b>Region ${esc(p.region_uid?.split('-').pop().padStart(3, '0'))} is short ${Object.entries(data.affordability.short).map(([s, v]) => `${fmt2(v)} ${tokenLabel(s).toLowerCase()}`).join(', ')}.</b> This harvest cannot be paid from the region's available resources.</span></div>` : '';
  const issues = (data?.issues || []).length ? `<p class="hm-hint">${esc(data.issues.join(' · '))}</p>` : '';
  // the exact operation Keychain will be asked to sign, visible before Confirm.
  const chunk = M.preview?.chunks?.[0];
  const opsHtml = chunk ? `<details class="hm-ops"${M.preview.signing_enabled ? ' open' : ''}><summary>Exact Hive operation · 1 transaction · Posting key · ${esc(M.player || '')}</summary><pre>${esc(JSON.stringify(chunk.operations.map(([name, body]) => [name, { ...body, json: JSON.parse(body.json) }]), null, 2))}</pre></details>` : '';
  return `${short}${cooldown}<div class="hm-card hm-resource-summary"><h3 class="hm-sec-h">${p.ore_split ? 'Expected ores · after tax' : 'You receive · after tax'}</h3>${singlePlotHarvestLedger({ token: p.token, net: a.net, costs: a.costs, ore_ranges: a.ore_ranges }, { pending })}${p.is_sps ? '<p class="hm-hint">SPS is an estimate from the pool share.</p>' : ''}</div><div class="hm-grid2"><div class="hm-card"><details class="hm-balance-details"><summary>Regional balances after harvest</summary><div class="hm-table-wrap"><table class="hm-table hm-plot-costs"><thead><tr><th>Resource</th><th>Available</th><th>After harvest</th></tr></thead><tbody>${costRows || '<tr><td colspan="5">No cost</td></tr>'}</tbody></table></div><p class="hm-disc">${discNote}</p></details></div>${finds}</div>${capacityCard(a, pending)}${opsHtml}${issues}`;
}

// the region list and plot counts come from the board already in the page, so the
// rows exist at first paint; numbers appear only from the fresh (after-tax) game quote.
function boardRegions() {
  const map = new Map();
  (BOARD?.plots || []).forEach((p) => {
    if (!p.region) return;
    const e = map.get(p.region) || { region_uid: p.region, region_number: String(p.region).split('-').pop().padStart(3, '0'), plots: 0, tax_collection: [], active: false };
    e.plots += 1;
    if (Number(p.harvest_pp) > 0) e.active = true; // a region is active when one of its plots produces
    const kind = String(p.worksite_type || '').toLowerCase();
    if (kind === 'keep' || kind === 'castle') e.tax_collection.push({ deed_uid: p.deed_uid, worksite_type: p.worksite_type });
    map.set(p.region, e);
  });
  return [...map.values()].sort((a, b) => a.region_number.localeCompare(b.region_number));
}

function batchRegionLayout() {
  const regions = boardRegions();
  const byUid = new Map(regions.map((region) => [region.region_uid, { ...region, resources: new Set() }]));
  (BOARD?.plots || []).forEach((plot) => {
    const region = byUid.get(plot.region);
    if (!region || Number(plot.harvest_pp ?? plot.base_pp ?? 0) <= 0) return;
    const symbol = String(plot.resource || '').toUpperCase();
    if (!symbol || symbol === 'TAX') return;
    region.resources.add(symbol);
    Object.keys(plot.harvest?.ore_split || {}).forEach(ore => region.resources.add(ore));
    ['GRAIN', 'WOOD', 'STONE', 'IRON'].forEach((input) => region.resources.add(input));
  });
  const rows = [...byUid.values()].map((region) => ({ ...region, resources: [...region.resources] }));
  const resources = resourceKeys(Object.fromEntries(rows.flatMap((region) => region.resources.map((symbol) => [symbol, true]))));
  return { rows, resources };
}

function regionSource() {
  const base = boardRegions();
  if (!M.preview) return { fresh: false, rows: base.map((r) => ({ ...r, status: 'checking' })) };
  const byUid = new Map(M.preview.regions.map((r) => [r.region_uid, r]));
  const rows = base.map((r) => ({ ...r, ...(byUid.get(r.region_uid) || { status: 'nothing' }), plots: r.plots, tax_collection: r.tax_collection }));
  M.preview.regions.forEach((r) => { if (!base.some((b) => b.region_uid === r.region_uid)) rows.push(r); });
  // regions with no production and nothing accrued go last (stable sort).
  rows.sort((a, b) => (a.status === 'nothing' && a.idle ? 1 : 0) - (b.status === 'nothing' && b.idle ? 1 : 0));
  return { fresh: true, rows };
}

// an empty region names its reason; the harvest cooldown with the time left.
function coolLeft(r) {
  const at = r && r.next_op_at ? Date.parse(r.next_op_at) : NaN;
  return Number.isFinite(at) && at > Date.now() ? (at - Date.now()) / 3.6e6 : 0;
}

function nothingText(r) {
  const h = coolLeft(r);
  return h ? `${r.reason || 'Harvest cooldown'} · next harvest in ${fmtDuration(h)}` : (r.reason || 'Nothing to harvest');
}

// a cooling region's resources exist -- show them (warning colour), never as 0.
function waitingHtml(r) {
  const w = r.waiting_net_by_token || {};
  const keys = sortedTokens({ ...w, ...r.waiting_ore_ranges }).filter(t => w[t] > 0 || r.waiting_ore_ranges?.[t]);
  if (!keys.length || !coolLeft(r)) return '';
  return `<span class="hm-wait">${keys.map(t => r.waiting_ore_ranges?.[t] ? `<span class="hm-tok">${esc(tokenLabel(t))} ${fmt2(r.waiting_ore_ranges[t].min)}–${fmt2(r.waiting_ore_ranges[t].max)}</span>` : tok(t, w[t])).join('')}<span class="hm-wait-note">claimable in ${fmtDuration(coolLeft(r))}</span></span>`;
}

// the receipts panel retains its state dot; : the maintainer removed the
// redundant harvest-pill dots because each pill already states its status in glyph/text.
function statusPill(r) {
  if (r.status === 'included') return '<span class="hm-status is-ok">✓ Costs covered</span>';
  if (r.status === 'short') {
    const [sym, amt] = Object.entries(r.affordability?.short || {})[0] || [];
    return `<span class="hm-status is-bad">⚠ Short ${fmt2(amt)} ${esc(tokenLabel(sym).toLowerCase())}</span>`;
  }
  if (r.status === 'unknown') return '<span class="hm-status is-bad">Balance unavailable</span>';
  if (r.status === 'unavailable') return '<span class="hm-status is-bad">Quote unavailable</span>';
  if (r.status === 'nothing') return coolLeft(r) ? `<span class="hm-status is-warn">Cooldown · ${fmtDuration(coolLeft(r))}</span>` : `<span class="hm-status is-muted">${r.idle ? 'No production' : 'Nothing to harvest'}</span>`;
  return '<span class="hm-status is-muted"><span class="hm-skel is-pill" aria-hidden="true"></span><span class="hm-sr">Checking</span></span>';
}

function regionRowHtml(r, sharedKeys = null) {
  const picking = M.scopeKind === 'regions';
  const emptyIdle = r.idle && r.status === 'nothing' && ![...Object.values(r.net_by_token || {}), ...Object.values(r.waiting_net_by_token || {})].some(value => Number(value) > 0);
  const open = !picking && !emptyIdle && M.expanded.has(r.region_uid) && r.status !== 'checking';
  const net = r.net_by_token || {};
  const recs = r.status === 'checking' ? '<span class="hm-skel is-line" aria-hidden="true"></span>' : (Object.values(net).some(value => Number(value) > 0) ? `<span class="hm-resource-summary hm-resource-summary--compact">${harvestResourceColumns({ ...net, ...Object.fromEntries(Object.entries(r.ore_ranges || {}).map(([s, b]) => [s, b.min])) }, r.cost_now, { sharedKeys, oreRanges: r.ore_ranges })}</span>` : waitingHtml(r) || `<span class="hm-dim">${esc(nothingText(r))}</span>`);
  const name = r.name ? `<small>${esc(r.name)}</small>` : '';
  const territories = { PNW: 'Pristine Northwest', BRL: 'Broken Lands', LOP: 'Land of Prosperity', CEF: 'Central Fire', WNE: 'Wild Northeast', GLL: 'Great Lowlands', SHC: 'Shimmering Coasts' };
  const slug = territorySlug(territories[String(r.region_uid).split('-')[1]]);
  let body = '';
  if (open) {
    const costs = sortedTokens(r.cost_now).filter(symbol => Number(r.cost_now[symbol]) > 0);
    const shown = sortedTokens(r.balances).filter(symbol => Number(r.balances[symbol]) > 0 || costs.includes(symbol));
    const balances = shown.map((symbol, index) => {
      const have = r.balances?.[symbol];
      const affordability = affordabilityRow(r.affordability, symbol);
      const available = affordability?.available ?? have;
      const remaining = affordability?.after ?? null;
      const short = Number(affordability?.short || 0) > 0;
      const group = resourceGroup(symbol);
      const heading = index > 0 && resourceGroup(shown[index - 1]) === group || (RESOURCE_ORDER.indexOf(symbol) >= 0 && RESOURCE_ORDER.indexOf(symbol) < 7) ? '' : `<h5 class="hm-resource-group">${esc(group)}</h5>`;
      return `${heading}<div class="hm-balance-item"><strong>${esc(tokenLabel(symbol))}</strong><span>${available == null ? 'Balance unavailable' : `Available ${fmt2(available)}`}</span><b class="${short ? 'hm-need' : 'hm-okc'}">${short ? `Short ${fmt2(affordability.short)} before harvest` : remaining == null ? '—' : `${fmt2(remaining)} after harvest`}</b></div>`;
    }).join('');
    body = `<div class="hm-rbody"><div class="hm-resource-summary">${balances ? `<section class="hm-balance-details"><h4>Regional balances after harvest</h4><div class="hm-balance-grid">${balances}</div></section>` : ''}</div>${r.reason ? `<p class="hm-hint">${esc(r.reason)}</p>` : ''}</div>`;

  }
  return `<div class="hm-region${r.status === 'short' || r.status === 'unknown' || r.status === 'unavailable' ? ' is-short' : ''}${r.status === 'nothing' && coolLeft(r) ? ' is-cool' : ''}${r.status === 'nothing' && r.idle ? ' is-idle' : ''}">${picking ? `<label class="hm-rhead is-pick"><input type="checkbox" class="hm-rcheck" value="${esc(r.region_uid)}" data-hm-region-check${M.selectedRegions.has(r.region_uid) ? ' checked' : ''}${r.status === 'nothing' ? ' disabled' : ''} aria-label="Harvest region ${esc(r.region_number)}">` : `<div class="hm-rhead${emptyIdle ? ' is-static' : ''}"${emptyIdle ? '' : ` data-hm="toggle-region" data-region="${esc(r.region_uid)}" role="button" tabindex="0" aria-expanded="${open}"`}><span${emptyIdle ? '' : ' class="hm-chev ceres-chevron"'} aria-hidden="true"></span>`}<span class="hm-rname"><span class="ch-plot-badge${slug ? ` territory-${slug}` : ''}">${regionTitle(r)}</span>${name}<small>${r.plots ?? '—'} plots</small></span><span class="hm-rrec" aria-label="Received after tax">${recs}</span>${statusPill(r)}${picking ? '</label>' : '</div>'}${body}</div>`;
}

// the Taxes tab -- every Keep and Castle, ticked one by one or per kind, collected in one batch.
const TAX_TERRAINS = new Set(['badlands', 'bog', 'caldera', 'canyon', 'desert', 'forest', 'hills', 'jungle', 'lake', 'mountain', 'plains', 'river', 'swamp', 'tundra']);

function taxPlots() {
  if (BOARD?.player && M.player && BOARD.player.toLowerCase() !== M.player.toLowerCase()) return [];
  return (BOARD?.plots || []).filter((p) => ['keep', 'castle'].includes(String(p.worksite_type || '').toLowerCase()))
    .map((p) => ({ ...p, kind: String(p.worksite_type).toLowerCase() }))
    .sort((a, b) => String(a.region).localeCompare(String(b.region), undefined, { numeric: true }) || String(a.plot).localeCompare(String(b.plot), undefined, { numeric: true }));
}

// (maintainer picked option 2): the Keep/Castle picture of this plot's own terrain stands before its plot badge
// about the badge's height, in place of the "Keep · plot …" words that ran into the first resource icon.
function taxArt(p) {
  const terrain = String(p.terrain || '').toLowerCase();
  return `${ASSET_BASE}/land/worksites/productionBuildingUniform/tax/${p.kind}/${TAX_TERRAINS.has(terrain) ? terrain : 'plains'}_icon.webp?r=${ART_REV}`;
}

function taxHeld(deed) {
  return (plotTaxes(deed)?.tokens || []).filter((item) => Number(item.balance) > 0);
}

function chosenTaxDeeds() {
  return taxPlots().filter((p) => M.selectedTaxes.has(p.deed_uid) && taxHeld(p.deed_uid).length).map((p) => p.deed_uid);
}

function taxReadPending(plot) {
  return !plotTaxes(plot.deed_uid) && !plotTaxesError(plot.deed_uid);
}

// Reads each Keep/Castle's taxes once per open (the board's boxes usually have them already); a read that lands
// redraws, a failed one shows its error -- never a re-read loop ().
function askTaxes(plots) {
  plots.forEach((p) => {
    if (M.taxAsked.has(p.deed_uid) || plotTaxes(p.deed_uid)) return;
    M.taxAsked.add(p.deed_uid);
    const openId = M.openId;
    const redraw = () => { if (M.open && openId === M.openId && M.scopeKind === 'taxes' && !M.run) render(); };
    // A burst of 60 reads can meet a transient game error: one retry after 4 s, then the row keeps its error.
    refreshPlotTaxes(p.deed_uid, { force: true }).then(() => {
      redraw();
      if (plotTaxesError(p.deed_uid)) setTimeout(() => { if (M.open && openId === M.openId) refreshPlotTaxes(p.deed_uid, { force: true }).then(redraw); }, 4000);
    });
  });
}

function taxBodyHtml() {
  const plots = taxPlots();
  if (!plots.length) return '<div class="hm-statusline"><span>You have no Keeps or Castles.</span></div>';
  askTaxes(plots);
  if (!M.taxInit) { M.taxInit = true; plots.forEach((p) => M.selectedTaxes.add(p.deed_uid)); }
  const chosen = new Set(chosenTaxDeeds());
  const totals = {};
  chosen.forEach((d) => taxHeld(d).forEach((item) => { const k = String(item.token).toUpperCase(); totals[k] = (totals[k] || 0) + Number(item.balance); }));
  const reading = plots.filter(taxReadPending).length;
  const line = reading ? `<div class="hm-statusline is-busy" role="status">Reading collected taxes · ${plots.length - reading} of ${plots.length}…</div>`
    : chosen.size ? `<div class="hm-statusline is-ok"><span aria-hidden="true">✓</span><span>${chosen.size} ticked · a tax claim has no costs.</span></div>`
      : '<div class="hm-statusline"><span>Tick one or more Keeps or Castles to collect.</span></div>';
  const keys = sortedTokens(totals);
  const cards = keys.length ? keys.map((t) => { const icon = tokenIcon(t); return `<div class="hm-total">${icon ? `<img src="${icon}" alt="">` : ''}<span><b>${fmt2(totals[t])}</b><small>${esc(tokenLabel(t))}</small></span></div>`; }).join('')
    : reading ? '<div class="hm-total" aria-hidden="true"><span class="hm-placeholder hm-placeholder-amount"></span></div>'.repeat(3)
      : '<p class="hm-dim">Nothing ticked holds taxes yet.</p>';
  // each button carries its building -- the Keep/Castle icon of the player's own first plot of that kind.
  const kindBtn = (kind, label) => {
    const deeds = plots.filter((p) => p.kind === kind && taxHeld(p.deed_uid).length).map((p) => p.deed_uid);
    const all = deeds.length && deeds.every((d) => M.selectedTaxes.has(d));
    const own = plots.find((p) => p.kind === kind && TAX_TERRAINS.has(String(p.terrain || '').toLowerCase()));
    const src = `${ASSET_BASE}/land/worksites/productionBuildingUniform/tax/${kind}/${own ? String(own.terrain).toLowerCase() : 'plains'}_icon.webp?r=${ART_REV}`;
    return `<button type="button" class="hm-btn is-secondary hm-kind-btn ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-hm="tax-kind" data-kind="${kind}"${deeds.length ? '' : ' disabled'}><img src="${src}" alt="" aria-hidden="true">${all ? 'Deselect' : 'Select'} all ${label}</button>`;
  };
  const rows = plots.map((p) => {
    const t = plotTaxes(p.deed_uid);
    const error = plotTaxesError(p.deed_uid);
    const held = taxHeld(p.deed_uid);
    const cap = Number(t?.capacity) || 0;
    const pct = t && cap > 0 ? Math.min(100, (Number(t.total) / cap) * 100) : null;
    const recs = !t ? (error ? '<span class="hm-dim">Tax read unavailable</span>' : '<span class="hm-placeholder hm-placeholder-line" aria-hidden="true"></span>')
      : held.length ? held.map((item) => tok(String(item.token).toUpperCase(), Number(item.balance))).join('') : '<span class="hm-dim">Nothing collected yet</span>';
    const pill = pct == null ? (error ? '<span class="hm-status is-bad">Unavailable</span>' : '<span class="hm-status is-muted"><span class="hm-placeholder hm-placeholder-amount" aria-hidden="true"></span></span>')
      : `<span class="hm-status ${held.length ? 'is-ok' : 'is-muted'}">${fmt2(pct)}% full</span>`;
    const name = p.kind === 'castle' ? 'Castle' : 'Keep';
    const region = String(p.region || '').split('-').pop().padStart(3, '0');
    return `<div class="hm-region is-tax${held.length ? '' : ' is-idle'}"><label class="hm-rhead is-pick"><input type="checkbox" class="hm-rcheck" value="${esc(p.deed_uid)}" data-hm-tax-check${chosen.has(p.deed_uid) ? ' checked' : ''}${held.length ? '' : ' disabled'} aria-label="Collect taxes ${name} plot ${esc(formatPlotLabel(p.plot))}"><span class="hm-rname is-tax-name"><img class="hm-tax-art" src="${esc(taxArt(p))}" alt="${name}"><span class="hm-tax-id"><span class="ch-plot-badge ${territoryCellHtml(p.territory, p.deed_uid).cls}">${esc(formatPlotLabel(p.plot))}</span><small>Region ${esc(region)}${p.terrain ? ` · ${esc(p.terrain)}` : ''}</small></span></span><span class="hm-rrec">${recs}</span>${pill}</label></div>`;
  }).join('');
  return `${line}<div class="hm-resource-summary"><h3 class="hm-sec-h">You collect · ${chosen.size} Keep${chosen.size === 1 ? '' : 's'}/Castle${chosen.size === 1 ? '' : 's'}</h3><div class="hm-totals">${cards}</div><p class="hm-hint">Read fresh from the game. Totals are per resource, never summed across resources.</p></div><div><div class="hm-tax-kinds">${kindBtn('keep', 'Keeps')}${kindBtn('castle', 'Castles')}</div><div class="hm-regions">${rows}</div></div>`;
}


function routingEntryHtml(after = false) {
  if (M.v2Kinds.length) return `<div class="hr-entry"><div><h3>Route harvested resources</h3><p>${M.v2Kinds.includes('lp_wallet') ? 'Sell confirmed harvest for DEC or pair it with reserved wallet DEC in a pool.' : 'Sell a share of confirmed harvest for DEC.'}</p></div><button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-hm="routing">${after ? 'Route proceeds' : 'Set up routes'}</button></div>`;
  if (!HARVEST_ROUTING_ENABLED) return '';
  return `<div class="hr-entry"><div><h3>${after ? 'Route this harvest' : 'Harvest routing'}</h3><p>${after ? 'Move confirmed proceeds, sell a share or add liquidity.' : 'Cover input costs first, then decide where your harvest goes.'}</p></div><button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-hm="routing">${after ? 'Route proceeds' : 'Configure routing'}</button></div>`;
}

function openRouting() {
  if (M.v2Kinds.length) {
    if (M.mode !== 'batch' || M.scopeKind === 'taxes' || M.run?.busy) return;
    const account = M.player;
    const openId = M.openId;
    // (maintainer: routes did not open on a region harvest until a region was ticked): with no region ticked yet
    // routing opens for all regions -- routes are planned per region and apply to whatever is harvested.
    const scope = M.scopeKind === 'regions' && M.selectedRegions.size ? { kind: 'regions', region_uids: [...M.selectedRegions] } : { kind: 'all' };
    // (maintainer: regions that harvest nothing "must be excluded by default"): routes are offered only for regions that
    // produced a resource in this session's harvest; with no result data yet, every region stays offered.
    const produced = new Set((M.run?.members || []).filter((m) => m.region_uid && Object.entries(m.received_by_token || {})
      .some(([symbol, value]) => !['DEC', 'SPS', 'VOUCHER'].includes(symbol) && Number(value) > 0)).map((m) => m.region_uid));
    const producedKeys = new Set((M.run?.members || []).flatMap((m) => Object.entries(m.received_by_token || {})
      .filter(([symbol, value]) => !['DEC', 'SPS', 'VOUCHER'].includes(symbol) && Number(value) > 0).map(([symbol]) => `${m.region_uid}|${String(symbol).toUpperCase()}`)));
    const offered = produced.size ? boardRegions().filter((region) => produced.has(region.region_uid)) : boardRegions();
    const setup = createRoutingSetup({ player: account, scope, regions: offered, produced: producedKeys.size ? producedKeys : null, receipts: M.run?.attemptIds || [],
      enabledKinds: M.v2Kinds, offerOnlyKinds: M.v2OfferOnly, signingEnabled: M.v2Signing, onRender: render,
      isCurrent: () => M.v2 === setup && M.open && M.openId === openId && M.player === account });
    M.v2 = setup;
    render();
    setup.load();
    return;
  }
  if (!HARVEST_ROUTING_ENABLED) return;
  if (M.mode !== 'batch' || M.scopeKind === 'taxes' || M.run?.busy) return;
  const account = M.player;
  const openId = M.openId;
  const scope = M.scopeKind === 'regions' ? { kind: 'regions', region_uids: [...M.selectedRegions] } : { kind: 'all' };
  if (scope.kind === 'regions' && !scope.region_uids.length) { M.error = 'Choose one or more regions first.'; render(); return; }
  let routing;
  routing = createHarvestRouting({ player: account, scope, receipts: M.run?.attemptIds || [], activeRunId: M.routingRunId, onRender: render,
    isCurrent: () => M.routing === routing && M.open && M.openId === openId && M.player === account && (CURRENT_PLAYER || BOARD?.player) === account,
    onDone: closeHarvestModal,
    onBack: () => {
      M.routingRunId = routing.runId || M.routingRunId;
      M.routingTerminal = routing.terminal;
      routing.clear();
      M.routing = null;
      render();
      if (!M.run) loadPreview();
    },
    onHarvest: (run) => {
      const expectedRegions = [...(scope.region_uids || [])].sort().join(',');
      const savedRegions = [...(run.scope.region_uids || [])].sort().join(',');
      if (run.scope.kind !== scope.kind || (scope.kind === 'regions' && savedRegions !== expectedRegions)) {
        M.error = 'Routing failed: the current harvest selection does not match its routing plan.'; render(); return;
      }
      M.run = null; M.routingRunId = run.run_id; M.routingTerminal = false; M.harvestPreparing = true;
      M.scopeKind = run.scope.kind;
      M.selectedRegions = new Set(run.scope.region_uids || []);
      confirmHarvest();
    },
  });
  M.routing = routing;
  render();
  M.routing.load();
}

function batchStatusPill(region) {
  if (region?.status === 'included') return { label: 'Ready', tone: 'is-ok' };
  if (region?.status === 'short') return { label: 'Needs funding', tone: 'is-bad', blocking: true };
  if (region?.status === 'unknown') return { label: 'Balance unavailable', tone: 'is-bad', blocking: true };
  if (region?.status === 'unavailable') return { label: 'Quote unavailable', tone: 'is-bad', blocking: true };
  if (region?.status === 'nothing') return coolLeft(region) ? { label: `Cooldown · ${fmtDuration(coolLeft(region))}`, tone: 'is-warn', blocking: true } : { label: 'Nothing to harvest', tone: 'is-muted' };
  return { label: 'Preview pending', tone: 'is-muted' };
}

const wholeHarvestAmount = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 }).format;

const harvestEstimateLabels = ['After tax', 'Harvest costs', 'Net after costs'];

function batchBodyHtml() {
  const allRegions = M.scopeKind === 'all';
  const baseLayout = M.regionLayout || batchRegionLayout();
  const previewRows = new Map((M.preview?.regions || []).map((region) => [region.region_uid, region]));
  const positiveKeys = (values) => Object.keys(values || {}).filter((key) => RESOURCE_ORDER.includes(key) && Number(values[key]) > 0);
  const previewKeys = (region) => resourceKeys(Object.fromEntries([
    ...positiveKeys(region.net_by_token), ...positiveKeys(region.cost_now),
    ...Object.keys(region.ore_ranges || {}).filter((key) => RESOURCE_ORDER.includes(key) && Number(region.ore_ranges[key]?.max) > 0),
    ...positiveKeys(region.waiting_net_by_token),
    ...Object.keys(region.waiting_ore_ranges || {}).filter((key) => RESOURCE_ORDER.includes(key) && Number(region.waiting_ore_ranges[key]?.max) > 0),
    ...(region.waiting_entries || []).map((entry) => entry.token).filter((key) => RESOURCE_ORDER.includes(key)),
  ].map((key) => [key, true])));
  const layoutRows = baseLayout.rows.map((row) => ({ ...row, resources: [...row.resources] }));
  const byUid = new Map(layoutRows.map((row) => [row.region_uid, row]));
  for (const region of M.preview?.regions || []) {
    if (!byUid.has(region.region_uid)) {
      const row = { ...region, resources: [] };
      layoutRows.push(row);
      byUid.set(region.region_uid, row);
    }
    const row = byUid.get(region.region_uid);
    for (const key of previewKeys(region)) if (!row.resources.includes(key)) row.resources.push(key);
  }
  const layout = { rows: layoutRows, resources: [...baseLayout.resources] };
  for (const key of resourceKeys(Object.fromEntries(layoutRows.flatMap((row) => row.resources.map((symbol) => [symbol, true]))))) {
    if (!layout.resources.includes(key)) layout.resources.push(key);
  }
  const oreSymbols = Object.keys(Object.assign({}, ...(M.preview?.regions || []).map(row => row.ore_ranges || {})));
  const rows = layout.rows.map((known) => ({ ...known, preview: previewRows.get(known.region_uid) }));
  const chosen = M.scopeKind === 'regions' ? rows.filter((row) => M.selectedRegions.has(row.region_uid)) : rows;
  const fresh = !!M.preview;
  const waitingForPreview = !fresh && (M.loading || !M.error);
  const blocked = chosen.filter((row) => ['short', 'unknown', 'unavailable'].includes(row.preview?.status));
  const blockerLabels = { short: 'Needs funding', unknown: 'Balance unavailable', unavailable: 'Quote unavailable' };
  const blockerCounts = blocked.reduce((counts, row) => {
    counts[row.preview.status] = (counts[row.preview.status] || 0) + 1;
    return counts;
  }, {});
  const active = chosen.filter((row) => Object.keys(row.preview?.net_by_token || {}).length);
  const status = !fresh ? (M.error || 'Reading fresh amounts, costs and balances from the game…')
    : blocked.length ? `${Object.entries(blockerCounts).map(([kind, count]) => `${count} ${blockerLabels[kind]}`).join(' · ')}. ${M.scopeKind === 'all' ? 'Harvest all is blocked.' : 'Blocked.'}`
      : active.length ? '' : 'Nothing to harvest right now.';
  const totals = {};
  chosen.forEach((row) => layout.resources.forEach((symbol) => {
    const amount = totals[symbol] || { received: 0, cost: 0 };
    amount.received += Number(row.preview?.net_by_token?.[symbol] || 0);
    amount.cost += Number(row.preview?.cost_now?.[symbol] || 0);
    const range = row.preview?.ore_ranges?.[symbol];
    if (range) {
      amount.range = amount.range || { min: 0, max: 0 };
      amount.range.min += range.min;
      amount.range.max += range.max;
    }
    totals[symbol] = amount;
  }));
  const slots = (values, kind, resources, loading = false, showZero = []) => batchSlotsHtml(layout.resources, values, resources, kind, loading, showZero, wholeHarvestAmount);
  const totalValues = (kind) => Object.fromEntries(layout.resources.map((symbol) => {
    const amount = totals[symbol] || { received: 0, cost: 0 };
    const net = netAfterCosts({ token: symbol, net: amount.received, costs: { [symbol]: amount.cost } })[0].amount;
    return [symbol, amount.range && kind !== 'cost' ? { min: amount.range.min - (kind === 'net' ? amount.cost : 0), max: amount.range.max - (kind === 'net' ? amount.cost : 0) } : kind === 'received' ? amount.received : kind === 'cost' ? amount.cost : net];
  }));
  const totalHasDetails = Object.values(totals).some(({ cost }) => cost > 0);
  const totalOpen = fresh && totalHasDetails && M.costsOpen.has('total');
  const totalToggle = !totalHasDetails ? '' : `<button type="button" class="hm-batch-costs ceres-btn ceres-btn--secondary" data-control-density="compact" data-hm="show-costs" aria-expanded="${totalOpen}"${fresh ? '' : ' disabled aria-hidden="true" tabindex="-1"'}>${totalOpen ? 'Hide costs' : 'Show costs'}</button>`;
  const isNoProduction = (row) => fresh
    ? (!row.preview && !row.resources.length) || (row.preview?.status === 'nothing' && row.preview?.idle && !(row.preview?.waiting_entries || []).length)
    : !row.resources.length;
  const idleRows = chosen.filter(isNoProduction);
  const noProduction = idleRows.length ? `<div class="hm-batch-no-production"><span>No production:</span>${idleRows.map((row) => {
    return batchRegionPlaqueHtml(row.region_number, row.region_uid);
  }).join('')}</div>` : '';
  const totalNetSlots = slots(totalValues('net'), 'net', layout.resources, waitingForPreview,
    layout.resources.filter(symbol => totals[symbol]?.received || totals[symbol]?.cost || totals[symbol]?.range));
  const totalNet = `<div class="hm-batch-ledger-line"><span class="hm-batch-ledger-label" aria-hidden="true"></span>${totalNetSlots}<span class="hm-batch-toggle-spacer" aria-hidden="true"></span></div>`;
  let totalLines = totalNet;
  if (totalOpen) {
    const totalCosts = slots(totalValues('cost'), 'cost', layout.resources);
    totalLines = batchLedgerRows(slots(totalValues('received'), 'received', layout.resources), totalCosts,
      totalNetSlots, harvestEstimateLabels);
  }
  const regionLines = allRegions ? '' : rows.map((row) => {
    const number = String(row.region_number);
    const safeNumber = esc(number);
    const plaque = batchRegionPlaqueHtml(number, row.region_uid);
    const picking = M.scopeKind === 'regions';
    // the label gives the tick box a 44 px tap area on the phone (display: contents on desktop).
    const pick = picking ? `<label class="hm-rcheck-hit"><input type="checkbox" class="hm-rcheck" value="${esc(row.region_uid)}" data-hm-region-check aria-label="Harvest region ${safeNumber}"${M.selectedRegions.has(row.region_uid) ? ' checked' : ''}${row.resources.length ? '' : ' disabled'}></label>` : '';
    if (isNoProduction(row)) return '';
    const idle = fresh && row.preview?.status === 'nothing';
    const received = {}, costs = {}, net = {};
    row.resources.forEach((symbol) => {
      received[symbol] = Number(row.preview?.net_by_token?.[symbol] || 0);
      costs[symbol] = Number(row.preview?.cost_now?.[symbol] || 0);
      net[symbol] = netAfterCosts({ token: symbol, net: received[symbol], costs: { [symbol]: costs[symbol] } })[0].amount;
      const range = row.preview?.ore_ranges?.[symbol];
      if (range) { received[symbol] = range; net[symbol] = { min: range.min - costs[symbol], max: range.max - costs[symbol] }; }
    });
    const hasCosts = fresh && !idle && Object.values(costs).some(cost => cost > 0);
    const open = hasCosts && M.costsOpen.has(row.region_uid);
    const toggle = hasCosts ? `<button type="button" class="hm-batch-costs ceres-btn ceres-btn--secondary" data-control-density="compact" data-hm="show-costs" data-region="${esc(row.region_uid)}" aria-expanded="${open}" aria-label="${open ? 'Hide' : 'Show'} costs for region ${safeNumber}">${open ? 'Hide costs' : 'Show costs'}</button>` : '';
    const state = fresh ? batchStatusPill(row.preview || { status: 'nothing', idle: true }) : { label: 'Preview pending', tone: 'is-muted' };
    const stateColumn = `<span class="hm-batch-region-actions">${state.blocking && !idle ? `<span class="hm-batch-state-label ${state.tone}">${esc(state.label)}</span>` : ''}${toggle}</span>`;
    const rowSlots = (kind, values) => slots(values, kind, row.resources, waitingForPreview, kind === 'net' ? row.resources.filter((symbol) => received[symbol] || costs[symbol]) : []);
    const leading = picking ? `<span class="hm-batch-leading">${pick}${plaque}</span>` : plaque;
    const lines = idle
      ? `<div class="hm-batch-region-line">${leading}<span class="hm-batch-idle-status hm-batch-state-label ${state.tone}">${esc(state.label)}</span>${stateColumn}</div>`
      : batchRegionLedgerHtml({ leading, received: open ? rowSlots('received', received) : '', costs: open ? rowSlots('cost', costs) : '', net: rowSlots('net', net), actions: stateColumn, open, labels: harvestEstimateLabels });
    return `<div class="hm-batch-region${picking ? ' is-picking' : ''}" data-region="${esc(row.region_uid)}">${lines}</div>`;
  }).join('');
  // Owner request 20 Dec 2026: the routing box sits under the harvested resources, not above them.
  const regionList = `<div class="hm-batch-region-list">${regionLines}</div>${noProduction}`;
  const regionNames = group => group.map(row => row.region_number).filter(Boolean)
    .map(String).sort((a, b) => a.localeCompare(b, undefined, { numeric: true })).join(', ');
  const included = regionNames(active);
  const blockedRegions = regionNames(blocked);
  const cooling = rows.filter(row => row.preview?.status === 'nothing' && coolLeft(row.preview) > 0);
  const cooldownRegions = regionNames(cooling);
  const withoutHarvest = regionNames(rows.filter(row => !active.includes(row) && !blocked.includes(row) && !cooling.includes(row)));
  const overview = fresh
    ? [included && `Included: ${included}`, cooldownRegions && `Cooling down: ${cooldownRegions}`, withoutHarvest && `Nothing ready: ${withoutHarvest}`,
      blockedRegions && `Blocked: ${blockedRegions}`].filter(Boolean).join(' · ')
    : '';
  const oreHint = oreSymbols.length ? ' Ore ranges are estimates. The game determines the mix at harvest.' : '';
  const overviewHtml = allRegions
    ? `${oreHint ? `<p class="hm-hint">${oreHint.trim()}</p>` : ''}<div class="hm-batch-grid hm-batch-preview">${batchTotalHtml('Total · net after tax and costs', esc(status), totalToggle, totalLines)}<p class="hm-region-overview">${esc(overview)}</p></div>`
    : `<section class="hm-batch-regions hm-batch-preview" aria-label="Regions"><p class="hm-scope-hint">Select the regions you want to harvest.${oreHint}</p>${M.error ? `<p role="status">${esc(M.error)}</p>` : ''}${regionList}</section>`;
  return `${overviewHtml}${routingEntryHtml()}${(M.preview?.issues || []).length ? `<p class="hm-hint">${esc(M.preview.issues.join(' · '))}</p>` : ''}`;
}

// an empty batch says why instead of "0 Posting signatures".
function batchNothingText(rows) {
  const cool = rows.map(coolLeft).filter((h) => h > 0);
  return cool.length ? `Nothing to sign yet — harvest cooldown, next harvest in ${fmtDuration(Math.min(...cool))}` : 'Nothing to harvest right now';
}


// when the only
// thing stopping the confirm button is a missing wallet, it uses aria-disabled, not `disabled`, so its warning
// tooltip still shows on hover; handleAction ignores the click.
function confirmGateAttrs(blocked) {
  if (blocked) return ' disabled';
  if (walletReady(M.player)) return '';
  return ` aria-disabled="true"${tipAttrs({ title: 'Log in first', body: 'Harvesting needs your login.' }, 'caution')}`;
}

function footerHtml() {
  if (M.scopeKind === 'orders') {
    const state = M.workOrders;
    const disabled = !claimableWorkOrders(state).length || state.busy || state.pending || state.loading || state.failed || !walletReady(M.player);
    const claim = `<button type="button" class="hm-btn is-primary ceres-btn ceres-btn--primary" data-control-density="comfortable" data-hm="claim-orders"${disabled ? ' disabled' : ''}>Claim All</button>`;
    const loadingInitialOrders = state?.loading && !state.orders;
    return `<footer class="hm-foot"><span class="hm-note" role="status">${esc(loadingInitialOrders ? '' : state?.message || '')}</span><span class="hm-btns"><span class="wallet-sign-pair">${walletControlsHtml(M.player, M.walletControlId, { label: 'Log in to claim' })}${claim}</span></span></footer>`;
  }
  if (M.reviewing) {
    const label = M.scopeKind === 'taxes' ? 'Reviewing taxes…' : 'Reviewing harvest…';
    return `<footer class="hm-foot"><span class="hm-note" role="status" aria-live="polite"><span class="hm-spin" aria-hidden="true"></span>${label}</span><span class="hm-btns"><button type="button" class="hm-btn is-ghost ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-hm="close">Close</button></span></footer>`;
  }
  const pv = M.preview;
  const signingOn = !!(pv?.signing_enabled ?? M.state?.signing_enabled);
  if (M.mode === 'batch' && M.scopeKind === 'taxes') {
    const n = chosenTaxDeeds().length;
    const sigs = Math.ceil(n / 4);
    const note = n ? `${sigs} Posting signature${sigs === 1 ? '' : 's'} · ${n} tax claim${n === 1 ? '' : 's'} · no costs` : 'Nothing ticked';
    const primary = !signingOn
      ? `<button type="button" class="hm-btn is-primary is-off ceres-btn ceres-btn--primary" data-control-density="comfortable" disabled${pv ? ' aria-describedby="harvest-signing-note"' : ''}>${pv ? 'Signing unavailable' : 'Preparing harvest…'}</button>`
      : `<button type="button" class="hm-btn is-primary ceres-btn ceres-btn--primary" data-control-density="comfortable" data-hm="confirm"${confirmGateAttrs(!n || M.run)} data-control-case="commit">${COMMIT_ICON}Collect taxes</button>`;
    return `<footer class="hm-foot">${pv && !signingOn ? `<span class="hm-note" id="harvest-signing-note">${SIGNING_OFF_TEXT}</span>` : ''}<span class="hm-note">${M.error ? esc(M.error) : note}</span><span class="hm-btns"><button type="button" class="hm-btn is-ghost ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-hm="close">Close</button><span class="wallet-sign-pair">${walletControlsHtml(M.player, M.walletControlId, { label: 'Log in to claim' })}${primary}</span></span></footer>`;
  }
  const sigs = pv ? pv.signatures : null;
  const chosenRows = M.mode === 'batch' && M.scopeKind === 'regions' ? (pv?.regions || []).filter((r) => M.selectedRegions.has(r.region_uid)) : (pv?.regions || []);
  const funded = (pv?.regions || []).filter((r) => r.status === 'included').length;
  const chosenBlocked = chosenRows.some((r) => ['short', 'unknown', 'unavailable'].includes(r.status));
  const secondary = M.mode === 'batch' && M.scopeKind === 'all' && pv?.blocked && funded ? '<button type="button" class="hm-btn is-secondary ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-hm="funded-only">Harvest funded regions only</button>' : '';
  const taxPlot = M.mode === 'plot' && String((BOARD?.plots.find((p) => p.deed_uid === M.deedUids[0]) || {}).resource || '').toUpperCase() === 'TAX';
  let label = M.mode === 'plot' ? (taxPlot ? 'Collect taxes' : 'Confirm harvest') : M.scopeKind === 'all' ? 'Harvest all' : 'Harvest regions';
  if (HARVEST_ROUTING_ENABLED && M.mode === 'batch' && M.scopeKind !== 'taxes' && !M.routingRunId) {
    const scope = M.scopeKind === 'regions' ? { kind: 'regions', region_uids: [...M.selectedRegions] } : { kind: 'all' };
    try { if (hasSavedHarvestRouting(M.player, scope)) label = 'Harvest + routes'; }
    catch (_) { label = 'Review saved routing'; }
  }
  const batchSigs = M.mode === 'batch' && pv ? Math.ceil(chosenRows.filter((r) => Object.keys(r.net_by_token || {}).length).length / 4) : null;
  // A blocked or empty review names why nothing can be signed instead of "0 signatures".
  const reasons = (pv?.regions || []).flatMap((r) => [r.reason, ...(r.deeds || []).map((d) => d.reason)]).filter(Boolean);
  const nothing = M.mode === 'plot' && pv && !pv.chunks?.length && !pv.blocked_regions?.length;
  const nextOp = reasons.find((r) => r.startsWith('Next harvest allowed at '));
  const nextText = nextOp ? `Nothing to sign yet — next harvest allowed in ${fmtDuration((Date.parse(nextOp.slice('Next harvest allowed at '.length)) - Date.now()) / 3.6e6)}` : null;
  const note = M.error ? esc(M.error) : M.loading ? 'Reading fresh costs and balances…'
    : nothing ? esc(nextText || reasons[0] || 'Nothing to harvest right now')
    : batchSigs === 0 && pv ? esc(batchNothingText(chosenRows))
    : batchSigs != null ? `${batchSigs} Posting signature${batchSigs === 1 ? '' : 's'} · costs calculated at harvest`
    : sigs != null ? `${sigs} Posting signature${sigs === 1 ? '' : 's'}${taxPlot ? ' · no costs' : ' · costs calculated at harvest'}` : (M.error ? esc(M.error) : '');
  const lagText = M.mode === 'batch' ? M.lag?.text() : '';
  const noteLine = lagText && note ? `${note} · ${esc(lagText)}` : note;   // one line, existing note style
  const primary = !signingOn
    ? `<button type="button" class="hm-btn is-primary is-off ceres-btn ceres-btn--primary" data-control-density="comfortable" disabled${pv ? ' aria-describedby="harvest-signing-note"' : ''}>${pv ? 'Signing unavailable' : 'Preparing harvest…'}</button>`
    : `<button type="button" class="hm-btn is-primary ceres-btn ceres-btn--primary" data-control-density="comfortable" data-hm="confirm"${confirmGateAttrs(!pv || M.loading || M.error || M.run || (M.mode === 'plot' ? (pv.blocked || !pv.chunks?.length) : (chosenBlocked || !batchSigs)))} data-control-case="commit">${COMMIT_ICON}${label}</button>`;
  return `<footer class="hm-foot">${pv && !signingOn ? `<span class="hm-note" id="harvest-signing-note">${SIGNING_OFF_TEXT}</span>` : ''}<span class="hm-note">${noteLine}</span><span class="hm-btns"><button type="button" class="hm-btn is-ghost ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-hm="close">Close</button>${secondary}<span class="wallet-sign-pair">${walletControlsHtml(M.player, M.walletControlId, { label: 'Log in to harvest' })}${primary}</span></span></footer>`;
}

const OUTCOME_TEXT = { queued: 'Signed — queued', success: 'Harvested', failed: 'Failed', pending: 'Confirmation pending', waiting: 'Waiting', not_sent: 'Not sent' };

function tokenCells(obj) {
  const keys = sortedTokens(obj || {}).filter((t) => obj[t] != null);
  return keys.length ? keys.map((t) => tok(t, obj[t])).join('') : '<span class="hm-dim">—</span>';
}

function harvestRunMetaHtml(run) {
  const txIds = [...new Set([...(run.txIds || []), ...(run.txId ? [run.txId] : [])])];
  const tx = txIds.map((id, index) => `<a class="harvest-receipt-transaction" href="https://hivehub.dev/tx/${esc(id)}" target="_blank" rel="noopener">View transaction${txIds.length > 1 ? ` ${index + 1}` : ''} <span>${esc(id.slice(0, 8))}…${esc(id.slice(-6))}</span></a>`).join('');
  const lagText = M.mode === 'batch' ? M.lag?.text() : '';
  return `${tx ? `<div class="hm-run-transactions">${tx}</div>` : ''}${lagText ? `<p class="hm-hint">${esc(lagText)}</p>` : ''}`;
}

function runBodyHtml() {
  const run = M.run;
  if (run.phase === 'success') {
    return harvestSuccessHtml(run, { tax: isTaxCollection(), costsOpen: M.costsOpen });
  }
  if (run.phase === 'keychain' || run.phase === 'queued' || run.phase === 'confirming' || run.phase === 'pending') {
    const message = {
      keychain: () => walletSigningStatus(M.player),
      queued: () => 'Submitting signed transactions…',
      confirming: () => 'Ceres is checking for the harvest results.',
      pending: () => run.message || 'Ceres keeps checking for the harvest results.',
    }[run.phase]();
    const stop = run.busy && run.chunks > 1 ? '<button type="button" class="hm-btn ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-hm="stop">Stop after this transaction</button>' : '';
    return `<div class="hm-run is-waiting" role="status"><span class="hm-spin" aria-hidden="true"></span><span>${esc(message)}</span></div>${harvestRunMetaHtml(run)}${stop}`;
  }
  const banner = {
    failed: `<div class="hm-run is-bad" role="alert"><span class="hm-run-ic" aria-hidden="true">✕</span><span><b>Harvest failed.</b> ${esc(run.message || '')}</span></div>`,
    never_sent: `<div class="hm-run is-bad" role="alert"><span class="hm-run-ic" aria-hidden="true">✕</span><span><b>Not sent.</b> ${esc(run.message || 'Hive has no record of this harvest. Nothing changed.')}</span></div>`,
  }[run.phase] || '';
  const rows = run.members.map((m) => {
    const where = m.deed_uids?.length ? `Plot ${esc(m.plotLabel || m.deed_uids[0])}` : `Region ${esc(m.region_uid.split('-').pop().padStart(3, '0'))}`;
    const outcome = m.outcome || (run.txId ? 'pending' : 'waiting');
    const finds = (m.finds || []).length ? m.finds.map((f) => esc(f.kind === 'fragment' ? `Totem fragment (${f.type || 'unknown'})` : "Labor's Luck card")).join(', ') : (outcome === 'success' ? 'None' : '—');
    return `<div class="hm-rgrid-row" role="row"><span role="cell" data-label="Scope">${where}</span><span role="cell" data-label="Result" class="hm-out is-${outcome}">${esc(OUTCOME_TEXT[outcome] || outcome)}${m.error ? `: ${esc(m.error)}` : ''}</span><span role="cell" data-label="Received · after tax">${tokenCells(m.received_by_token)}</span><span role="cell" data-label="Resources spent">${tokenCells(m.costs_by_token)}</span><span role="cell" data-label="Found">${finds}</span></div>`;
  }).join('');
  const table = `<div class="hm-rgrid" role="table" aria-label="Harvest result"><div class="hm-rgrid-row is-head" role="row"><span role="columnheader">Scope</span><span role="columnheader">Result</span><span role="columnheader">Received · after tax</span><span role="columnheader">Resources spent</span><span role="columnheader">Found</span></div>${rows}</div>`;
  return `${banner}<div class="hm-card">${table}${harvestRunMetaHtml(run)}</div>`;
}

function resultFooterHtml() {
  if (M.mode !== 'batch' || M.scopeKind === 'taxes') {
    return '<footer class="hm-foot"><span class="hm-note"></span><span class="hm-btns"><button type="button" class="hm-btn is-ghost ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-hm="close">Close</button></span></footer>';
  }
  const routing = M.v2Kinds.length || HARVEST_ROUTING_ENABLED ? '<button type="button" class="hm-btn is-primary ceres-btn ceres-btn--primary" data-control-density="comfortable" data-result-action="routing" data-hm="routing">Routing</button>' : '';
  return `<footer class="hm-foot"><span class="hm-note"></span><span class="hm-btns">${routing}<button type="button" class="hm-btn is-ghost ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-result-action="close" data-hm="close">Close</button></span></footer>`;
}

function modalBodyHtml() {
  if (M.scopeKind === 'orders') return workOrdersHtml();
  if (M.v2) return M.v2.html();
  if (M.routing && !M.harvestPreparing) return M.routing.html();
  if (M.harvestPreparing && !M.run) {
    const status = M.error
      ? `<section class="hm-run is-bad" role="alert"><b>Harvest review failed.</b> ${esc(M.error)}<p>The routing plan remains saved. Refresh the harvest state before trying again.</p></section>`
      : '<section class="hm-run is-busy" role="status" aria-live="polite"><b>Refreshing harvest eligibility…</b></section>';
    return `${status}${M.routing?.html() || ''}`;
  }
  if (M.run) return runBodyHtml() + auraLabChangesHtml(M.run.auraLabChanges) + (!M.run.busy && M.run.phase !== 'success' && M.mode === 'batch' && M.scopeKind !== 'taxes' && (M.routingRunId || M.run.attemptIds?.length) ? routingEntryHtml(true) : '');
  const hint = M.scopeKind === 'taxes' ? 'Tick the Keeps and Castles to collect. Each is one operation, up to 4 per signature.' : '';
  return `${hint ? `<p class="hm-scope-hint">${hint}</p>` : ''}${M.mode === 'plot' ? plotBodyHtml() : M.scopeKind === 'taxes' ? taxBodyHtml() : batchBodyHtml()}${auraLabChangesHtml(M.preview?.aura_lab_changes)}`;
}

// L20-1-7: after the buildings release the server names each Aura Lab plot whose type the game changes at this
// harvest (`aura_lab_changes` on the preview and on the verified receipt). Absent while the Aura Lab is live: no markup.
function auraLabChangesHtml(changes) {
  if (!Array.isArray(changes) || !changes.length) return '';
  const lines = changes.map((c) => `<li><b>${esc(c.plot || '')}</b> ${esc(c.message || '')}</li>`).join('');
  return `<div class="hm-card hm-aura-lab-change" role="note"><ul class="hm-hint">${lines}</ul></div>`;
}

function renderHarvestTabs(panel, header, content, footer) {
  const sameOpen = panel.dataset.harvestScreen === 'tabs' && panel.dataset.harvestOpenId === String(M.openId);
  if (!sameOpen) {
    panel.innerHTML = `${header}<div class="hm-tab-rail"><div class="ceres-tabs wallet-tabs--icons hm-tabs" role="tablist" aria-label="Harvest"></div>
      <button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="compact" data-hm="new-order">New work order</button>
      <button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="compact" data-hm="repeat-orders">Repeat orders</button>
      <button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="compact" data-hm="rent-settings">Rent settings</button>
      <button type="button" class="hm-tab-refresh ceres-btn ceres-btn--secondary" data-control-density="compact" data-hm="reload-orders" hidden>Refresh</button></div>
      <div class="hm-body" id="harvest-tab-panel" role="tabpanel"></div>`;
    M.tabMarkup = null;
    M.tabFooter = null;
  }
  const tabs = panel.querySelector('.hm-tabs');
  const choices = harvestTabs();
  const keys = choices.map(([kind]) => kind).join(',');
  if (tabs.dataset.kinds !== keys) {
    tabs.dataset.kinds = keys;
    tabs.innerHTML = choices.map(([kind, label]) => `<button id="harvest-tab-${kind}" type="button" class="wallet-tab--icon" role="tab" data-hm="scope" data-kind="${kind}" aria-controls="harvest-tab-panel">${label}</button>`).join('');
  }
  tabs.querySelectorAll('[role="tab"]').forEach(tab => {
    const active = tab.dataset.kind === M.scopeKind;
    tab.setAttribute('aria-selected', String(active));
    tab.setAttribute('aria-disabled', String(!!M.reviewing));
    tab.tabIndex = active ? 0 : -1;
  });
  const body = panel.querySelector('#harvest-tab-panel');
  panel.querySelectorAll('[data-hm="new-order"], [data-hm="repeat-orders"], [data-hm="rent-settings"]').forEach(button => { button.hidden = !keys.includes('orders'); });
  const refresh = panel.querySelector('.hm-tab-refresh');
  refresh.hidden = M.scopeKind !== 'orders';
  refresh.disabled = !M.workOrders || !!(M.workOrders.loading || (M.workOrders.busy && !M.workOrders.pending));
  refresh.textContent = M.workOrders?.failed ? 'Retry' : 'Refresh';
  const previous = body.dataset.kind;
  if (previous) M.tabScroll.set(previous, body.scrollTop);
  const waiting = (M.scopeKind === 'orders' && !M.workOrders?.orders && !M.workOrders?.failed)
    || (M.scopeKind === 'taxes' && taxPlots().some(taxReadPending))
    || (['all', 'regions'].includes(M.scopeKind) && !M.preview && (M.loading || !M.error));
  const entered = previous !== M.scopeKind;
  const loaded = body.getAttribute('aria-busy') === 'true' && !waiting;
  body.dataset.kind = M.scopeKind;
  body.setAttribute('aria-labelledby', `harvest-tab-${M.scopeKind}`);
  body.setAttribute('aria-busy', String(waiting));
  if (content !== M.tabMarkup || entered) {
    body.innerHTML = content;
    M.tabMarkup = content;
    body.scrollTop = M.tabScroll.get(M.scopeKind) || 0;
    if ((entered || loaded) && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      body.getAnimations().forEach(animation => animation.cancel());
      body.animate([{ opacity: .6 }, { opacity: 1 }], { duration: 160, easing: 'ease-out' });
    }
  }
  if (footer !== M.tabFooter) {
    panel.querySelector('.hm-foot')?.remove();
    panel.insertAdjacentHTML('beforeend', footer);
    M.tabFooter = footer;
  }
  panel.dataset.harvestScreen = 'tabs';
}

function renderInner() {
  const el = document.getElementById('harvest-modal-overlay');
  if (!el || !M.open) return;
  const panel = el.querySelector('.harvest-panel');
  panel.classList.toggle('is-batch', M.mode === 'batch' && !M.run && !M.v2);
  panel.classList.toggle('is-r3', !!M.v2);
  const tabbed = M.mode === 'batch' && !M.run && !M.v2 && !M.routing && !M.harvestPreparing;
  panel.classList.toggle('has-harvest-tabs', tabbed);
  if (tabbed && !harvestTabs().some(([kind]) => kind === M.scopeKind)) M.scopeKind = 'all';
  const body = modalBodyHtml();
  if (M.v2?.record && patchRoutingWindow(panel.querySelector('.r3-window'), body)) { scrollRouteIndexToActive(panel); updateRouteScrollCue(panel); drawRoutePointers(panel); return; }
  const focusedKey = panel.contains(document.activeElement) && document.activeElement?.dataset?.hm && document.activeElement.dataset.hm !== 'scope'
    ? `[data-hm="${document.activeElement.dataset.hm}"]` : null;
  const focusedRegion = document.activeElement?.dataset?.hm === 'show-costs' ? document.activeElement.dataset.region : null;
  const focusedCheck = panel.contains(document.activeElement) && document.activeElement.matches('[data-hm-region-check], [data-hm-tax-check]')
    ? document.activeElement : null;
  const oldBreakdown = panel.dataset.harvestOpenId === String(M.openId) ? panel.querySelector('.hm-region-breakdown') : null;
  const breakdownFocus = oldBreakdown?.firstElementChild === document.activeElement;
  const breakdownScroll = oldBreakdown?.querySelector('.hm-batch-region-list')?.scrollTop || 0;
  const scroll = panel.querySelector('.hm-body')?.scrollTop || 0;
  const routeListScroll = panel.querySelector('.r3-setup .r3-route-index')?.scrollTop || 0;
  // the wallet chooser no longer sits in its own row above the body -- footerHtml()
  // places it directly left of the Sign button, and the routing bundle action (harvest-routing.js)
  // places it left of its own Sign button while M.routing is active.
  const runFooter = M.run?.busy
    ? M.run.phase === 'keychain' ? `<footer class="hm-foot"><span class="hm-btns"><span class="wallet-sign-pair">${walletControlsHtml(M.player, M.walletControlId, { compactRequest: true })}</span></span></footer>` : ''
    : M.run?.phase === 'success' ? resultFooterHtml() : '<footer class="hm-foot"><span class="hm-note"></span><span class="hm-btns"><button type="button" class="hm-btn is-ghost ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-hm="close">Close</button></span></footer>';
  const v2Footer = '<footer class="hm-foot"><button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-hm="routing-back">Back to harvest</button><span class="hm-btns r3-modal-actions"></span></footer>';
  const header = `<header class="hm-headr"><div>${titleHtml()}</div><button type="button" class="harvest-x ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-control-mode="icon" data-hm="close" aria-label="Close">${X_ICON}</button></header>`;
  if (tabbed) renderHarvestTabs(panel, header, body, footerHtml());
  else {
    panel.innerHTML = `${header}<div class="hm-body">${body}</div>${M.v2 ? v2Footer : M.routing ? M.routing.footerHtml() : M.run ? runFooter : footerHtml()}`;
    panel.dataset.harvestScreen = 'dialog';
  }
  panel.dataset.harvestOpenId = String(M.openId);
  const breakdown = panel.querySelector('.hm-region-breakdown');
  if (breakdown && breakdown.dataset.hmRegionBreakdown === oldBreakdown?.dataset.hmRegionBreakdown) {
    breakdown.open = oldBreakdown.open;
    const list = breakdown.querySelector('.hm-batch-region-list');
    if (list) list.scrollTop = breakdownScroll;
    if (breakdownFocus) breakdown.firstElementChild.focus({ preventScroll: true });
  }
  const v2Actions = panel.querySelector('.r3-actions');
  if (M.v2 && v2Actions) panel.querySelector('.r3-modal-actions')?.replaceChildren(...v2Actions.content.cloneNode(true).childNodes);
  syncHarvestResourceDividers(panel);
  observeHarvestResourceDividers(panel);
  panel.querySelectorAll('.harvest-routing select, .r3-setup select').forEach(select => {
    const field = select.dataset.hrField || select.dataset.hrReserve || select.dataset.r3Field;
    initCustomSelect(select, {
      ariaLabel: select.closest('label')?.querySelector('span')?.textContent || 'Routing option',
      decorateOption: ['symbol', 'destination_symbol'].includes(field)
        ? value => tokenIcon(value) ? { icon: `<img class="hr-resource-icon" src="${esc(tokenIcon(value))}" alt="">` } : null
        // the wallet's region plaque.
        : field === 'source_region' ? (value) => ({ icon: regionPlaque(value) }) : undefined,
    });
    if (select.closest('.r3-setup')) select._csel?.trigger.setAttribute('data-control-density', 'comfortable');
  });
  const newBody = panel.querySelector('.hm-body');
  if (!tabbed && newBody) newBody.scrollTop = scroll;
  // only the route list scrolls, and the selected route
  // stays in view so its pointer reaches the edit panel.
  const routeList = panel.querySelector('.r3-setup .r3-route-index');
  if (routeList) {
    routeList.scrollTop = routeListScroll;
    const chip = routeList.querySelector('.r3-route-chip.is-selected');
    if (chip) {
      const pad = parseFloat(getComputedStyle(routeList).paddingBlockStart) || 0;
      if (chip.offsetTop - pad < routeList.scrollTop) routeList.scrollTop = chip.offsetTop - pad;
      else if (chip.offsetTop + chip.offsetHeight + pad > routeList.scrollTop + routeList.clientHeight) routeList.scrollTop = chip.offsetTop + chip.offsetHeight + pad - routeList.clientHeight;
    }
  }
  if ((focusedKey || focusedCheck) && !panel.contains(document.activeElement)) {
    const target = focusedCheck ? [...panel.querySelectorAll('[data-hm-region-check], [data-hm-tax-check]')].find(node => node.value === focusedCheck.value)
      : focusedRegion ? [...panel.querySelectorAll('[data-hm="show-costs"]')].find(button => button.dataset.region === focusedRegion) : panel.querySelector(focusedKey);
    target?.focus?.({ preventScroll: true });
  }
  scrollRouteIndexToActive(panel);
  updateRouteScrollCue(panel);
  drawRoutePointers(panel);
  // a shown cooldown counts down -- one redraw a minute, only while a cooldown is on screen and nothing runs.
  clearTimeout(M.cooldownTimer);
  if (panel.querySelector('.hm-batch-state-label.is-warn, .hm-status.is-warn')) {
    M.cooldownTimer = setTimeout(() => { if (M.open && !M.run?.busy && !M.v2) render(); }, 60000);
  }
  scheduleWaitingRefresh();
}

function scheduleWaitingRefresh() {
  // The server-adjusted clock schedules quote reads; elapsed time never makes a
  // projection claimable. One in-flight refresh and a 15s floor coalesce nearby
  // deadlines and bound stale/failed response retries.
  clearTimeout(M.waitingRefreshTimer);
  const previewActive = M.open && M.mode === 'batch' && !M.loading && !M.run &&
    !M.reviewing && !M.routing && !M.v2 && !M.harvestPreparing;
  if (previewActive) {
    const expiries = (M.preview?.regions || []).flatMap((region) => region.waiting_entries || [])
      .map((entry) => Date.parse(entry.next_op_at)).filter(Number.isFinite);
    if (expiries.length) {
      const target = Math.max(Math.min(...expiries), M.waitingRefreshNextAt || 0);
      M.waitingRefreshTimer = setTimeout(() => {
        if (!M.open || M.mode !== 'batch' || M.loading || M.run || M.reviewing || M.routing || M.v2 || M.harvestPreparing) return;
        if (serverNowMs() < target) { render(); return; }
        M.waitingRefreshNextAt = serverNowMs() + 15000;
        loadPreview(true);
      }, Math.max(0, target - serverNowMs()));
    }
  }
}

function render() {
  try { renderInner(); }
  catch (error) {
    if (!M.run || !M.open) throw error;
    const run = M.run;
    run.renderFailed = true;
    run.busy = false;   // closable; the shared confirmer keeps reading
    run.message = 'The receipt could not be displayed here. Ceres keeps confirming it; nothing will be sent again.';
    const panel = document.getElementById('harvest-modal-overlay')?.querySelector('.harvest-panel');
    if (!panel) return;
    const tx = run.txId ? `<a href="https://hivehub.dev/tx/${encodeURIComponent(run.txId)}" target="_blank" rel="noopener noreferrer">View transaction</a>` : '';
    panel.innerHTML = `<header class="hm-headr"><h2 id="harvest-modal-title">Harvest sent</h2><button type="button" class="harvest-x ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-control-mode="icon" data-hm="close" aria-label="Close">${X_ICON}</button></header><div class="hm-body"><p role="status">${esc(run.message)}</p>${tx}</div><footer class="hm-foot"><span class="hm-btns"><button type="button" class="hm-btn ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-hm="close">Close</button></span></footer>`;
  }
}

function onTick(now) {
  if (M.open && M.scopeKind === 'orders') {
    const orders = document.getElementById('harvest-modal-overlay');
    orders?.querySelectorAll('[data-order-finish]').forEach(label => {
      const text = workOrderTimeLeft(label.dataset.orderFinish, now);
      if (label.textContent !== text) label.textContent = text;
    });
    orders?.querySelectorAll('[data-order-begin]').forEach(label => {
      const text = workOrderStartsIn(label.dataset.orderBegin, now);
      if (label.textContent !== text) label.textContent = text;
    });
    orders?.querySelectorAll('[data-order-start]').forEach(bar => {
      const progress = workOrderProgress({ status: 2, start_date: bar.dataset.orderStart, end_date: bar.dataset.orderEnd }, now);
      if (progress == null) return;
      bar.style.setProperty('--pct', `${progress}%`);
      bar.setAttribute('aria-valuenow', String(Math.floor(progress)));
      const label = bar.nextElementSibling;
      const text = `${Math.floor(progress)}%`;
      if (label && label.textContent !== text) label.textContent = text;
    });
    return;
  }
  if (!M.open || M.mode !== 'plot' || M.run) return;
  const data = plotHarvest(M.deedUids[0]);
  const p = data?.projection;
  if (!p) return; // nothing ticks until the fresh read has painted
  const a = advanceProjection(p, now);
  if (!a.known) return;
  const el = document.getElementById('harvest-modal-overlay');
  const set = (k, v) => { el.querySelectorAll(`[data-hl="${k}"]`).forEach(n => { if (n.textContent !== v) n.textContent = v; }); };
  const netRow = netAfterCosts({ token: p.token, net: a.net, costs: a.costs, ore_ranges: a.ore_ranges })[0];
  netAfterCosts({ token: p.token, ...a }).filter(row => row.range).forEach(row => set(`ore-${row.symbol}`, `${fmt2(row.range.min)}–${fmt2(row.range.max)}`));
  set('net', netRow?.amount == null ? '—' : `${netRow.amount < 0 ? '−' : '+'}${fmt2(Math.abs(netRow.amount))}`); set('net2', fmt2(a.net)); set('gross', fmt2(a.gross)); set('tax', `−${fmt2(a.tax)}`);
  el.querySelector('.hm-plot-ledger-row.is-gain')?.classList.toggle('is-loss', netRow?.amount < 0);
  if (a.fragment != null) set('frag', fmtPct(a.fragment));
  if (a.laborsLuck != null) set('ll', fmtPct(a.laborsLuck));
  const bal = data?.region_balances;
  Object.entries(a.costs).forEach(([s, v]) => {
    set(`cost-${s}`, fmt2(v));
    const cell = el.querySelector(`[data-hl="after-${s}"]`);
    if (cell && bal && bal[s] != null && v != null) {
      const perHour = (p.costs || []).filter(item => item.symbol === s).reduce((sum, item) => sum + Number(item.per_hour || 0), 0);
      const available = bal[s] + (!p.is_sps ? (a.ore_ranges?.[s]?.min ?? (s === p.token ? a.net : 0)) : 0);
      const need = v + perHour * Number(data?.affordability?.margin_hours || 0);
      const short = Math.max(0, need - available);
      const text = short > 0 ? `Short ${fmt2(short)} before harvest` : fmt2(available - need);
      if (cell.textContent !== text) { cell.textContent = text; cell.className = short ? 'hm-need' : 'hm-okc'; }
    }
  });
  const cap = el.querySelector('[data-hl="cap"]');
  if (cap) {
    cap.style.setProperty('--pct', `${a.pct.toFixed(2)}%`);
    cap.dataset.level = capacityLevel(a.pct);
    set('cap-pct', `${fmt2(a.pct)}% full`);
    set('cap-rest', a.full ? '· production paused · holds 1 week of production' : `· full in ${fmtDuration(a.hoursToFull)} · holds 1 week of production`);
  }
}

// signing (reachable only when the server's harvest_signing_enabled is on)

async function postJson(url, body, { signal = null } = {}) {
  const resp = await fetch(playerQueryAppend(url), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), ...(signal ? { signal } : {}) });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) { const error = new Error(data.detail || `HTTP ${resp.status}`); error.status = resp.status; throw error; }
  return data;
}

function saveHarvestAttempt(attemptId, fields = {}, { signal = null } = {}) {
  return postJson('/api/harvest/attempt', { attempt_id: attemptId, run_id: M.run?.runId || null, ...fields }, { signal });
}

// the wait itself lives in shared-confirmer.js (one schedule for every flow, no give-up, resume on
// load/visible/pageshow). This modal supplies one read (/api/harvest/verify: per-op game result and amounts) and the
// wording of its automatic state line.
const VERIFY_PENDING_TEXT = 'The game has not supplied a complete receipt yet. Ceres keeps checking; nothing will be sent again.';
const VERIFY_AMOUNTS_TEXT = 'The game accepted this harvest; its received amounts are not readable yet. Ceres keeps checking; nothing will be sent again.';
const VERIFY_STALLED_TEXT = 'The game has not read a new Hive block for 3 min, so its receipt is not ready. Ceres keeps checking; nothing will be sent again.';

// two single reads (game last block, Hive head), throttled in chain-lag.js; never blocks signing.
function refreshGameLag(force = false) {
  const lag = M.lag;
  if (!lag) return Promise.resolve(null);
  return lag.refresh(force).then((value) => { if (M.lag === lag && M.open) render(); return value; }).catch(() => null);
}

// a queued transaction Hive reports as expired is shown as a status only; nothing is resent.
window.addEventListener('ceres:queue-status', (event) => {
  const detail = event?.detail || {};
  const run = M.run;
  if (!run || !M.open || detail.chainStatus !== 'dropped' || detail.account !== M.player) return;
  if (![...(run.txIds || []), run.txId].includes(detail.txId)) return;
  run.droppedNotice = detail.message;
  if (!run.busy || run.phase === 'pending') { run.message = detail.message; render(); }
});

// The game's verdict is final per member (): accepted with evidence, or refused.
function harvestMemberConfirmed(member) {
  return member.outcome === 'success' && member.game_state === 'accepted' && member.evidence?.length;
}

function harvestMembersTerminal(members) {
  return members?.length && members.every((member) => harvestMemberConfirmed(member) || (member.outcome === 'failed' && member.game_state === 'refused'));
}

function harvestAmountsUnreconcilable(members) {
  return members?.some((member) => member.game_state === 'accepted' && member.receipt?.gaps?.includes('game_amounts_unavailable'));
}

function notifyHarvestChanges(members, attemptId) {
  const confirmed = members.filter(harvestMemberConfirmed);
  balancesChanged({ player: M.player,
    assets: [...new Set(['DEC', 'SPS', 'GRAIN', 'WOOD', 'STONE', 'IRON', 'TIN', 'COPPER', 'RHODIUM', 'VANADIUM', 'RESEARCH', 'AURA',
      ...confirmed.flatMap(member => [...Object.keys(member.received_by_token || {}), ...Object.keys(member.costs_by_token || {})])])],
    regions: [...new Set(confirmed.map(member => member.region_uid).filter(Boolean))], id: `harvest:${attemptId}` });
  refreshHarvestedPlots(confirmed, BOARD?.plots || []);
}

function applyHarvestVerification(run, result, attemptId) {
  if (!Array.isArray(result?.members)) return;
  if (Array.isArray(result.aura_lab_changes) && result.aura_lab_changes.length) {
    const seen = new Map((run.auraLabChanges || []).map((c) => [c.deed_uid, c]));
    result.aura_lab_changes.forEach((c) => seen.set(c.deed_uid, c));
    run.auraLabChanges = [...seen.values()];
  }
  result.members.forEach((member) => {
    const target = run.members.find((row) => row.nonce === member.nonce);
    if (target) Object.assign(target, member);
  });
  if (result.members.some(harvestMemberConfirmed) && !run.attemptIds.includes(attemptId)) { run.attemptIds.push(attemptId); notifyHarvestChanges(result.members, attemptId); }
}

// One read for the shared confirmer. A transaction id never reads as "not sent" here; only the chain can say that.
function verifyUntilFinal(attemptId, { operations = null, txId = null, chunkNonces = null } = {}) {
  const run = M.run;
  const account = M.player;
  run.verifyIds ||= new Set();
  run.verifyIds.add(attemptId);
  let reads = 0;
  run.attachedIds ||= new Set();
  // F5: each signed operation's own verdict, from the member with that operation's nonce. If any operation cannot be
  // mapped, no per-op answer is given (the confirmer then never fans an aggregate refusal over all operations).
  const perOpFor = (members) => {
    if (!Array.isArray(operations) || !Array.isArray(members)) return undefined;
    const rows = operations.map((op, index) => {
      let nonce = null;
      try { nonce = JSON.parse(op?.[1]?.json || '{}').n ?? null; } catch (_) { nonce = null; }
      const member = members.find((item) => item.nonce === nonce);
      if (!member) return null;
      if (harvestMemberConfirmed(member)) return { index, state: 'confirmed', result: { received_by_token: member.received_by_token || null } };
      if (member.outcome === 'failed' && member.game_state === 'refused') return { index, state: 'refused', error: member.error || 'The game refused this operation' };
      return { index, state: 'pending' };
    });
    return rows.every(Boolean) ? rows : undefined;
  };
  const check = async (id, { signal } = {}) => {
    if (id && !(run.txIds || []).includes(id)) {
      run.txId = id; (run.txIds ||= []).push(id);
      if (run.phase === 'queued' || run.phase === 'keychain') run.phase = 'confirming';
    }
    // F9: the server learns the id until it acknowledges it; one failed save is retried on every later read.
    if (id && !run.attachedIds.has(id)) {
      // Fix round 3 (astra-review-r3 N4): the attach read carries the scheduler's signal too.
      try { await saveHarvestAttempt(attemptId, { tx_id: id, state: 'submitted' }, { signal }); if (!signal?.aborted) run.attachedIds.add(id); }
      catch (_) { return { state: 'pending', message: VERIFY_PENDING_TEXT }; }
    }
    M.lag?.refresh().catch(() => {});   // throttled; never delays a check
    // fix round 2 (astra-r2 P1-6): the read carries the scheduler's signal; an abandoned (timed-out) read is
    // aborted, and a late answer that still arrives is ignored instead of rewriting the receipt.
    const result = await postJson('/api/harvest/verify', { attempt_id: attemptId }, { signal });
    if (signal?.aborted) return { state: 'pending', stale: true };
    if (M.run === run) applyHarvestVerification(run, result, attemptId);
    const perOp = perOpFor(result?.members);
    if (harvestMembersTerminal(result?.members)) return { state: result.members.every(harvestMemberConfirmed) ? 'confirmed' : 'refused', result, perOp };
    if (!M.routingRunId && result?.outcome === 'success') return { state: 'confirmed', result, perOp };
    if (!M.routingRunId && result?.outcome === 'failed') return { state: 'refused', result, perOp };
    return { state: 'pending', perOp, message: harvestAmountsUnreconcilable(result?.members) ? VERIFY_AMOUNTS_TEXT
      : M.lag?.stalled ? VERIFY_STALLED_TEXT : VERIFY_PENDING_TEXT };
  };
  const onUpdate = (answer) => {
    if (M.run !== run || !M.open) return;
    reads += 1;
    if (answer.state === 'pending') {
      if (answer.txId && !(run.txIds || []).includes(answer.txId)) { run.txId = answer.txId; (run.txIds ||= []).push(answer.txId); }
      if (reads >= 3 || !run.txId) { run.phase = 'pending'; run.message = run.droppedNotice || answer.message || VERIFY_PENDING_TEXT; }
    }
    render();
  };
  const final = operations
    ? confirmAction({ account, operations, txId, check, onUpdate })
    : waitThrough({ key: `harvest:${attemptId}`, account, txId, check: (options) => check(txId, options), onUpdate }).done;
  return final.then((answer) => {
    if (answer.state === 'never-sent') {
      run.members.forEach((member) => { if (!chunkNonces || chunkNonces.has(member.nonce)) member.outcome = 'not_sent'; });
      run.message = answer.error || 'Hive has no record of this harvest. Nothing changed.';
      saveHarvestAttempt(attemptId, { state: 'failed' }).catch(() => {});
      return 'never_sent';
    }
    return answer.state === 'confirmed' ? 'success' : 'failed';
  });
}

async function confirmHarvest() {
  if (!M.open || M.run || M.reviewing) return;
  const account = M.player;
  const wallet = walletKind(account);
  const openId = M.openId;
  const gen = M.gen;
  const mode = M.mode;
  const scopeKind = M.scopeKind;
  const selection = () => JSON.stringify(scopeKind === 'taxes' ? chosenTaxDeeds().sort() : [...M.selectedRegions].sort());
  const selectionKey = selection();
  const reviewScopeKey = JSON.stringify(currentScope());
  const taxDeeds = mode === 'batch' && scopeKind === 'taxes' ? chosenTaxDeeds() : [];
  const current = () => M.open && M.openId === openId && M.player === account && (CURRENT_PLAYER || BOARD?.player || null) === account;
  const token = {};
  let pv = M.preview;
  const priorActionIds = pv?.actionIds || [];
  const actionByIntent = new Map((pv?.chunks || []).map((chunk, index) => [chunkIntentKey(chunk),
    pv?.actionIds?.[index] || confirmationState(account, chunk.operations)?.actionId || null]));
  let savedHarvestAttempts = [];
  M.reviewing = token;
  M.error = null;
  M.lag ||= createLagMonitor();
  refreshGameLag();   // before the run; never awaited, so signing is never delayed by it
  render();
  try {
    if (!walletReady(account)) { M.error = 'Your wallet is not connected. Log in again.'; return; }
    if (M.routingRunId) {
      const saved = await postJson('/api/harvest/routing/harvest-plan', { run_id: M.routingRunId });
      pv = saved.preview; savedHarvestAttempts = saved.attempts;
    } else if (mode === 'plot' && M.deedUids?.length) {
      pv = await postJson('/api/harvest/preview', { scope: { kind: 'deeds', deed_uids: [...M.deedUids] } });
    } else if (mode === 'batch' && scopeKind === 'regions') {
      pv = await postJson('/api/harvest/preview', { scope: { kind: 'regions', region_uids: [...M.selectedRegions] } });
    } else if (mode === 'batch' && scopeKind === 'taxes') {
      if (!taxDeeds.length) { M.error = 'No selected Keeps or Castles have taxes to collect.'; return; }
      pv = await postJson('/api/harvest/preview', { scope: { kind: 'taxes', deed_uids: taxDeeds } });
    }
    if (!current()) return;
    if (M.gen !== gen || M.mode !== mode || M.scopeKind !== scopeKind || selection() !== selectionKey) {
      M.error = 'The selection changed during review. Confirm the current selection again.';
      return;
    }
    if (!pv) { M.error = 'Harvest review unavailable. Refresh the review.'; return; }
    M.preview = pv;
    pv.actionIds = await Promise.all((pv.chunks || []).map(async (chunk, index) => {
      const key = chunkIntentKey(chunk);
      const registered = await registerReview(account, chunk.operations, { actionId: actionByIntent.get(key) || priorActionIds[index] || null,
        reviewKey: `harvest:${reviewScopeKey}:${index}` });
      actionByIntent.set(key, registered.actionId);
      return registered.actionId;
    }));
    if (!pv.signing_enabled) { M.error = SIGNING_OFF_TEXT; return; }
    if (pv.blocked) { M.error = (pv.issues || []).join(' · ') || 'The fresh review is blocked. Resolve the listed issues before signing.'; return; }
    if (!pv.chunks?.length) { M.error = (pv.issues || []).join(' · ') || (scopeKind === 'taxes' ? 'Nothing to collect right now.' : 'Nothing to harvest right now.'); return; }
    if (walletKind(account) !== wallet) { M.error = 'The selected wallet changed during review. Confirm again with the current wallet.'; return; }
    if (!walletReady(account)) { M.error = 'Your login ended during the review. Log in again.'; return; }
  } catch (error) {
    if (current()) M.error = `Fresh ${scopeKind === 'taxes' ? 'tax' : 'harvest'} review unavailable: ${error.message || error}`;
    return;
  } finally {
    if (M.reviewing === token) {
      M.reviewing = null;
      if (M.open && M.openId === openId) {
        if (current()) render(); else closeHarvestModal();
      }
    }
  }
  if (!current() || M.run) return;
  if (M.harvestPreparing) {
    M.routing?.clear?.();
    M.routing = null;
    M.harvestPreparing = false;
  }
  const plotLabel = (deed) => { const row = BOARD?.plots.find((p) => p.deed_uid === deed); return row ? formatPlotLabel(row.plot) : deed; };
  M.run = { busy: true, stop: false, phase: 'keychain', txId: null, message: '', chunks: pv.chunks.length,
    runId: M.routingRunId ? routingClientRunId(account, M.routingRunId) : mintHarvestRunId(),
    attemptIds: [], members: pv.chunks.flatMap((c) => c.members.map((m) => ({ ...m, plotLabel: m.deed_uids?.[0] ? plotLabel(m.deed_uids[0]) : null, outcome: null }))) };
  render();
  let finalOutcome = 'success';
  const prepared = new Map();
  const submitted = [];
  const handedOff = new Set();
  try {
    for (let index = 0; index < pv.chunks.length; index += 1) {
      const saved = savedHarvestAttempts.find((item) => item.chunk_index === index);
      if (saved && saved.evidence?.state !== 'rejected_before_send') continue;
      const attemptId = saved?.attempt_id || crypto.randomUUID().replace(/-/g, '').slice(0, 24);
      const flight = await postJson('/api/harvest/preflight', { preview_id: pv.preview_id, preview_digest: pv.preview_digest, chunk_index: index });
      if (flight.outcome !== 'PERMIT') throw new Error(flight.reason || 'Harvest is unavailable');
      prepared.set(index, { attemptId, flight });
    }
    const signingEnvelopes = await prepareSigningBatch(account, [...prepared.values()].map(item => item.flight.chunk.operations), 'Posting', { runId: M.run.runId, runKind: 'harvest' });
    [...prepared.values()].forEach((item, index) => { item.envelope = signingEnvelopes?.[index]; if (item.envelope) item.envelope.context = { harvestAttemptId: item.attemptId }; });
    if (prepared.size) {
      await postJson('/api/harvest/prepare', { preview_id: pv.preview_id, preview_digest: pv.preview_digest,
        attempts: [...prepared].map(([chunk_index, item]) => ({ chunk_index, attempt_id: item.attemptId })) });
    }
    if (!current() || walletKind(account) !== wallet || !walletReady(account)) throw new Error('The player or wallet changed before signing');
    for (let index = 0; index < pv.chunks.length; index += 1) {
      if (M.run.stop) { finalOutcome = 'pending'; break; }
      const savedAttempt = savedHarvestAttempts.find((item) => item.chunk_index === index);
      const attemptId = savedAttempt?.attempt_id || prepared.get(index).attemptId;
      if (savedAttempt && savedAttempt.evidence?.state !== 'rejected_before_send') {
        const evidence = savedAttempt.evidence;
        // a saved step without a transaction id is confirmed like any other: the id comes from this
        // browser's confirmer record or the bounded own-history finder (). No paste field, no manual step.
        const savedOps = pv.chunks[index]?.operations;
        const known = evidence?.tx_id || (savedOps?.length ? confirmationState(account, savedOps)?.txId : null) || null;
        if (known) { M.run.txId = known; (M.run.txIds ||= []).push(known); }
        (evidence?.members || []).forEach((member) => { const target = M.run.members.find((row) => row.nonce === member.nonce); if (target) Object.assign(target, member); });
        if (!known && !savedOps?.length) {
          M.run.phase = 'pending';
          M.run.message = 'An earlier harvest step was signed without a transaction id and this browser holds no record of it. Ceres will not send it again.';
          finalOutcome = 'pending';
          break;
        }
        M.run.phase = 'confirming'; render();
        const outcome = harvestMembersTerminal(evidence?.members)
          ? (evidence.members.every(harvestMemberConfirmed) ? 'success' : 'failed')
          : await verifyUntilFinal(attemptId, { operations: known ? null : savedOps, txId: known });
        const members = M.run.members.filter((member) => pv.chunks[index].members.some((expected) => expected.nonce === member.nonce));
        if (outcome === 'never_sent') { finalOutcome = 'failed'; M.run.phase = 'never_sent'; break; }
        if (harvestMembersTerminal(members)) {
          if (members.some(harvestMemberConfirmed) && !M.run.attemptIds.includes(attemptId)) { M.run.attemptIds.push(attemptId); notifyHarvestChanges(members, attemptId); }
          if (outcome !== 'success') finalOutcome = 'failed';
          continue;
        }
        finalOutcome = outcome; M.run.phase = outcome; break;
      }
      const { flight, envelope } = prepared.get(index);
      let submission = null;
      M.run.phase = 'keychain';
      render();
      let txId = null;
      const chunkNonces = new Set(flight.chunk.members.map((m) => m.nonce));
      try {
        handedOff.add(attemptId);
        const result = await requestSignatureThroughGate(account, flight.chunk.operations, (response) => {
          const id = response?.result?.id || response?.result?.tx_id || response?.tx_id;
          if (response?.success && id) {
            txId = id;
            if (!(M.run.txIds || []).includes(id)) { M.run.txId = id; (M.run.txIds ||= []).push(id); }
            // F3: a late or repeated answer never moves a finished run back to "confirming".
            if (['keychain', 'queued', 'pending'].includes(M.run.phase)) M.run.phase = 'confirming';
            render();
            saveHarvestAttempt(attemptId, { tx_id: id, state: 'submitted' }).then(() => { (M.run.attachedIds ||= new Set()).add(id); }, () => {});
          }
        }, 'Posting', envelope, { actionId: actionByIntent.get(chunkIntentKey(flight.chunk)) || null });
        txId = result.txId;
        submission = result.submitted;
        if (result.queued) {
          M.run.members.forEach(m => { if (chunkNonces.has(m.nonce)) m.outcome = 'queued'; });
          saveHarvestAttempt(attemptId, { tx_id: txId, state: 'signed_queued' }).catch(() => {});
        }
      } catch (error) {
        txId = txId || error.txId || null;
        if (error.broadcasted === false) {
          M.run.phase = 'failed';
          M.run.message = error.message || 'The wallet request failed. This batch was not accepted.';
          M.run.members.forEach((m) => { if (chunkNonces.has(m.nonce)) m.outcome = 'not_sent'; });
          await saveHarvestAttempt(attemptId, { state: 'rejected_before_send' }).catch(() => {});
          finalOutcome = 'failed';
          break;
        }
        // Sent, answer ambiguous or id missing: the shared confirmer finds the id and the result (). The
        // remaining chunks are not signed while this one is unproven.
        submitted.push({ attemptId, txId, submission: null, operations: flight.chunk.operations, chunkNonces });
        M.run.phase = 'pending';
        M.run.message = 'Signed — Ceres is finding the transaction on Hive. Nothing will be sent again; remaining transactions were not sent.';
        break;
      }
      if (M.run.phase === 'keychain') M.run.phase = 'queued';
      render();
      submitted.push({ attemptId, txId, submission, operations: flight.chunk.operations, chunkNonces });
    }
  } catch (error) {
    finalOutcome = M.run.txId ? 'pending' : 'failed';
    M.run.phase = finalOutcome;
    M.run.message = M.run.txId ? `Could not read the result yet (${error.message || error}). Nothing will be sent again.` : `${error.message || error} — nothing was sent.`;
  }
  for (const { attemptId, flight } of prepared.values()) {
    if (!handedOff.has(attemptId)) {
      const nonces = new Set(flight.chunk.members.map((member) => member.nonce));
      M.run.members.forEach((member) => { if (nonces.has(member.nonce)) member.outcome = 'not_sent'; });
      await saveHarvestAttempt(attemptId, { state: 'rejected_before_send' }).catch(() => {});
    }
  }
  try {
    if (submitted.length) {
      if (M.run.phase !== 'pending') { M.run.phase = 'queued'; render(); }
      // Signing is over: the modal can be closed while the shared confirmer keeps reading.
      M.run.busy = false;
      const outcomes = await Promise.all(submitted.map(async ({ attemptId, txId, submission, operations, chunkNonces }) => {
        try { if (submission) await submission; }
        catch (error) {
          if (error.broadcasted === false) {
            M.run.message = error.message;
            M.run.members.forEach((m) => { if (chunkNonces?.has(m.nonce)) m.outcome = 'not_sent'; });
            await saveHarvestAttempt(attemptId, { state: 'failed' }).catch(() => {});
            return 'failed';
          }
        }
        if (txId) {
          if (!(M.run.txIds || []).includes(txId)) { M.run.txId = txId; (M.run.txIds ||= []).push(txId); }
          if (M.run.phase !== 'pending') M.run.phase = 'confirming';
          render();
          await saveHarvestAttempt(attemptId, { tx_id: txId, state: 'submitted' }).catch(() => {});
        }
        return verifyUntilFinal(attemptId, { operations, txId, chunkNonces });
      }));
      if (outcomes.includes('failed') || outcomes.includes('never_sent')) finalOutcome = 'failed';
      else if (finalOutcome !== 'failed' && outcomes.every((outcome) => outcome === 'success') && finalOutcome === 'pending') finalOutcome = 'success';
      if (outcomes.length && outcomes.every((outcome) => outcome === 'never_sent') && M.run.members.every((member) => member.outcome === 'not_sent')) { M.run.phase = 'never_sent'; M.run.busy = false; render(); return; }
    }
    // F5: a run is a success only when every member was signed and confirmed; members that were never signed (the run
    // stopped at an unproven chunk) make it a partial result that says so.
    const unsent = M.run.members.filter((member) => member.outcome === 'not_sent');
    if (finalOutcome === 'success' && unsent.length) {
      finalOutcome = 'failed';
      M.run.message = `${unsent.length} of ${M.run.members.length} were not sent. Nothing was sent twice; harvest them again when you are ready.`;
    }
    M.run.phase = finalOutcome;
    M.run.busy = false;
    if (finalOutcome === 'failed') {
      M.run.phase = 'failed';
      const refusals = M.run.members.filter(member => member.outcome === 'failed' && member.error).map(member => member.error);
      M.run.message = M.run.message || (refusals.length ? refusals.join(' · ') : 'The game refused this harvest. The routing plan remains saved; refresh the harvest state before trying again.');
      if (!M.run.message.includes('routing plan')) M.run.message += ' The routing plan remains saved.';
    }
    if (finalOutcome === 'success') {
      M.costsOpen = new Set();
      M.run.phase = 'success';
      const recv = M.run.members.flatMap((m) => sortedTokens(m.received_by_token || {}).map((t) => `${fmt2(m.received_by_token[t])} ${tokenLabel(t).toLowerCase()}`));
      M.run.message = recv.length ? `You received ${recv.join(', ')}.` : 'Confirmed by the game.';
      taxDeeds.forEach((deed) => refreshPlotTaxes(deed, { force: true }));
    }
    render();
  } catch (error) {
    if (M.run && M.open) {
      M.run.phase = 'pending';
      M.run.busy = false;
      M.run.message = 'The receipt could not be completed here. Ceres keeps confirming it; nothing will be sent again.';
      render();
    }
  }
}

window.addEventListener('ceres:wallet-changed', () => { if (M.open) render(); });
