import { balancesChanged, onBalancesChanged } from './balances-bus.js';
import { CURRENT_PLAYER, BOARD } from './board.js';
import { esc } from './format.js';
import { tokenIcon } from './harvest-state.js';
import { harvestSuccessHtml } from './harvest-results.js';
import { observeHarvestResourceDividers, syncHarvestResourceDividers } from './harvest-resources.js';
import { walletReady } from './wallet.js';
import { requestBroadcastThroughGate } from './broadcast-gate.js';
import { CONFIRM_EXPIRY_RECHECK, confirmAction, confirmationState, subscribeConfirmation, waitThrough } from './shared-confirmer.js';
import { WALLET_TABS, syncWalletTabs } from './wallet-resources.js';
import { applyOverlay, ownChangeEnds, reconcileReads, spsFigures } from './wallet-settle.js';
import { claimAction, loadClaimPending } from './wallet-claim.js';
import { isMobileBoardTier } from './table.js';
import { bindCountdowns } from './countdown.js';
import { lpPlan, onIntentChange, resumeSwapChecks, swapAction, swapInput, swapReceive, swapRegion, swapLocked, enhanceSwap, poolInput, poolRegion, transferInput, transferSelect, lpPickRegion, lpRegions, lpSelectView, lpViewOf } from './wallet-lp.js';
import { defaultStakeRegion, filterRegions, forgetPoolOrder, groupOf, isGroup, viewsOf, walletWindowHtml } from './wallet-window.js';
import { stepScreenStyles } from './step-screen.js';

const D = { player: '', generation: 0, data: null, wallet: null, rewards: null, rewardsRequest: null, walletBusy: false, tab: 'DEC', review: null, pending: null, busy: false, signing: false, checking: false, closing: false, error: '', message: '', focus: null, costsOpen: new Set(), group: '', view: '', step: 'list', listTop: 0, regionsOpen: false, regionQuery: '', claim: { review: null, pending: null, busy: false, checking: false } };
// (a): pure predicate for the tab-switch guard, extracted so it can be tested in isolation.
// (a): a pending DEC receipt or pending claim alone no longer locks the DEC/SPS tabs against
// each other — only D.review/D.claim.review (an open confirmation) or D.busy still block every tab.
export function tabSwitchAllowed(D, tab) {
  if (!WALLET_TABS.includes(tab) || D.review || D.claim.review || D.busy) return false;
  if (((D.pending && !decUnprovable(D.pending)) || D.claim.pending) && !['DEC', 'SPS'].includes(tab)) return false;  // an unprovable DEC entry blocks nothing
  return true;
}
const fmt = value => Number(value).toLocaleString(undefined, { maximumFractionDigits: 3 });
// a signed DEC change ends confirmed, rejected (the game's error) or not sent -- decided by the shared
// confirmer from the game and the chain. The former 25-second "not found" end (a lagging game read as "never broadcast")
// is gone; an older saved "not_found" entry is confirmed again on open.
// A change signed without a returned id that the ten-minute finder () did not see is read once more at its Hive
// expiry (CONFIRM_EXPIRY_RECHECK): found -> confirmed by the game read, absent -> not sent. Only when even that read
// cannot reach back (or the flag is off, or an entry saved before carries neither id nor operations) is the
// change unprovable: its receipt keeps an honest line, has no button and blocks nothing -- the next change replaces it.
// There is no Dismiss (IN-0706: no manual control).
export const DEC_UNPROVEN_AFTER_MS = 10 * 60 * 1000;
const REQUEST_LIFE_MS = 70 * 60 * 1000;
export function decUnprovable(pending, now = Date.now()) {
  if (!pending || !['pending', 'not_found'].includes(pending.status)) return false;
  // Owner 2026-12-27: past the longest life of a request no change holds the wallet any more, whatever could not be read.
  if (now - (Number(pending.signed_at || pending.asked_at) || now) >= REQUEST_LIFE_MS) return true;
  if (pending.tx_id) return false;
  if (!pending.ops) return true;
  const shared = confirmationState(pending.account || D.player, pending.ops);
  if (shared?.txId) return false;
  if (shared?.unprovable) return shared.state === 'pending';   // the server's expiry read could not reach the signing moment
  const asked = Number(pending.signed_at || pending.asked_at) || 0;
  return !CONFIRM_EXPIRY_RECHECK && asked > 0 && now - asked >= DEC_UNPROVEN_AFTER_MS;
}
const blockingPending = () => !!D.pending && !decUnprovable(D.pending);
function confirmationNote(pending) {
  const shared = pending.ops ? confirmationState(pending.account || D.player, pending.ops) : null;
  const what = `${pending.action === 'stake' ? 'Stake' : 'Unstake'} of ${fmt(pending.amount)} DEC`;
  return `${what}: ${shared?.message || 'Ceres cannot prove whether this change was sent.'} Nothing will be sent again; the Staked figures below are read from the game.`;
}
const account = () => String(CURRENT_PLAYER || BOARD?.player || '').toLowerCase();
const key = () => `ceres:regional-dec:pending:${D.player}`;
let drawer;
let trigger;
let previewTimer = null;
let previewPacingTimer = null;
let previewInFlight = false;
let previewQueued = null;
let previewLastStartedAt = 0;
const PREVIEW_DEBOUNCE_MS = 300;
const PREVIEW_MIN_INTERVAL_MS = 2000;
// The balance last looked at is remembered per viewer; a private window or blocked site data can throw.
const WALLET_SELECTION_KEY = 'ceres:wallet:resource';
function getWalletSelection() {
  let stored = null;
  try { stored = localStorage.getItem(WALLET_SELECTION_KEY); } catch (_) { stored = null; }
  return WALLET_TABS.includes(stored) ? stored : 'DEC';
}
export function setWalletSelection(symbol) {
  if (!WALLET_TABS.includes(symbol)) return;
  try { localStorage.setItem(WALLET_SELECTION_KEY, symbol); } catch (_) { /* ignore */ }
}
// The kind of resource last listed on the left (Basic, Ores, …), remembered the same way.
const WALLET_GROUP_KEY = 'ceres:wallet:group';
function getWalletGroup() {
  try { const stored = localStorage.getItem(WALLET_GROUP_KEY); return isGroup(stored) ? stored : ''; } catch (_) { return ''; }
}
function setWalletGroup(group) {
  try { localStorage.setItem(WALLET_GROUP_KEY, group); } catch (_) { /* ignore */ }
}
// Computer screens show the list and the chosen balance side by side, phones one after the other over the full screen.
function isDesktopPanel() { return !isMobileBoardTier(); }
// A size change across the two draws the other one.
let drawnAsWindow = null;
function redrawOnTierChange() {
  if (drawer?.open && drawnAsWindow !== isDesktopPanel()) render();
}
// Every control that opens the wallet carries aria-controls="regional-dec-drawer" and follows its open state.
function setWalletTriggersExpanded(open) {
  document.querySelectorAll('[aria-controls="regional-dec-drawer"]').forEach((el) => el.setAttribute('aria-expanded', open ? 'true' : 'false'));
}

async function api(path, body, options = {}) {
  const response = await fetch(`/api/dec${path}?player=${encodeURIComponent(options.player || D.player)}`, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: options.signal } : { signal: options.signal });
  const result = await response.json();
  if (!response.ok) { const error = new Error(typeof result.detail === 'string' ? result.detail : 'DEC request failed. Please retry.'); error.status = response.status; throw error; }
  return result;
}
const validStakeAmount = amount => /^[0-9]{1,12}(?:\.[0-9]{1,3})?$/.test(amount) && Number(amount) > 0;
function cancelStakePreview() {
  if (previewTimer != null) clearTimeout(previewTimer);
  previewTimer = null;
  if (D.review && previewQueued?.review === D.review) previewQueued = null;
  if (D.review) {
    D.review.previewRequest = (D.review.previewRequest || 0) + 1;
    D.review.previewing = false;
    D.review.preview = null;
    D.review.previewAmount = null;
    D.review.lastPreviewedAmount = null;
    D.review.requestedPreviewAmount = null;
    D.review.shortfallConfirmed = false;
  }
}
function pumpStakePreview() {
  if (previewInFlight || !previewQueued) return;
  const wait = PREVIEW_MIN_INTERVAL_MS - (Date.now() - previewLastStartedAt);
  if (wait > 0) {
    if (previewPacingTimer == null) previewPacingTimer = setTimeout(() => {
      previewPacingTimer = null;
      pumpStakePreview();
    }, wait);
    return;
  }
  const job = previewQueued;
  previewQueued = null;
  previewInFlight = true;
  previewLastStartedAt = Date.now();
  api('/preview', { region_uid: job.review.region_uid, action: job.review.action, amount: job.amount })
    .then(preview => job.onSuccess(preview))
    .catch(error => job.onError(error))
    .finally(() => {
      previewInFlight = false;
      pumpStakePreview();
    });
}
function enqueueStakePreview(job) {
  if (previewQueued?.resolve) previewQueued.resolve(null);
  previewQueued = job;
  pumpStakePreview();
}
function requestFreshStakePreview(review, amount) {
  return new Promise((resolve, reject) => enqueueStakePreview({
    review, amount, resolve,
    onSuccess: resolve,
    onError: reject,
  }));
}
function queueStakePreview() {
  if (previewTimer != null) clearTimeout(previewTimer);
  previewTimer = null;
  const review = D.review;
  if (!review) return;
  const amount = String(review.amount || '').trim();
  if (validStakeAmount(amount) && review.preview && review.lastPreviewedAmount === amount && review.previewAmount === amount) return;
  if (validStakeAmount(amount) && review.previewing && review.requestedPreviewAmount === amount) return;
  if (previewQueued?.review === review) previewQueued = null;
  review.preview = null;
  review.previewAmount = null;
  review.lastPreviewedAmount = null;
  review.requestedPreviewAmount = null;
  review.shortfallConfirmed = false;
  review.previewRequest = (review.previewRequest || 0) + 1;
  const request = review.previewRequest;
  if (!validStakeAmount(amount)) {
    review.previewing = false;
    if (previewQueued?.review === review) previewQueued = null;
    return;
  }
  review.previewing = true;
  review.requestedPreviewAmount = amount;
  previewTimer = setTimeout(() => {
    previewTimer = null;
    if (D.review !== review || review.previewRequest !== request) return;
    if (review.amount.trim() !== amount || account() !== D.player) {
      review.previewing = false;
      render();
      return;
    }
    const finish = () => {
      if (D.review === review && review.previewRequest === request) {
        review.previewing = false;
        review.requestedPreviewAmount = null;
        render();
      }
    };
    enqueueStakePreview({
      review, amount,
      onSuccess: preview => {
        if (D.review === review && review.previewRequest === request && review.amount.trim() === amount && account() === D.player) {
          review.preview = preview;
          review.previewAmount = amount;
          review.lastPreviewedAmount = amount;
        }
        finish();
      },
      onError: error => {
        if (D.review === review && review.previewRequest === request && review.amount.trim() === amount) D.error = error.message;
        finish();
      },
    });
  }, PREVIEW_DEBOUNCE_MS);
}
async function withDecLock(work) {
  const locks = globalThis.navigator?.locks;
  if (locks?.request) return locks.request(`ceres:regional-dec:${String(D.player).toLowerCase()}`, async () => work());
  return work();
}
// Replaces the entry this tab knows, unless another tab has written a newer or changed one: then that one is taken over.
function replacePending(last, value) {
  return withDecLock(() => {
    let stored = null;
    try { stored = JSON.parse(localStorage.getItem(key()) || 'null'); } catch (_) { /* unreadable */ }
    if (stored && last && (stored.nonce !== last.nonce || stored.status !== last.status)) { D.pending = stored; return false; }
    savePending(value); return true;
  });
}
function savePending(value) {
  D.costsOpen = new Set();  // a new or cleared receipt starts with its costs closed
  if (value) localStorage.setItem(key(), JSON.stringify(value));
  else localStorage.removeItem(key());
  D.pending = value;
}
function harvestReceiptHtml(harvest) {
  const efficiency = [harvest?.pre_op_efficiency, harvest?.post_op_efficiency];
  const efficiencyHtml = efficiency.every(value => typeof value === 'number' && Number.isFinite(value))
    ? `<p>Regional efficiency: <strong>${fmt(efficiency[0] * 100)}% → ${fmt(efficiency[1] * 100)}%</strong></p>` : '';
  const state = harvest?.state;
  const content = state === 'not_triggered' ? '<h3>No harvest triggered</h3><p>The game did not harvest this region with this DEC change. Its uncollected production remains available.</p>'
    // the forced harvest is the Harvest all receipt
    // the ledger wrapper gives it that receipt's ledger styling (ceres.css :is(#harvest-modal-overlay, .harvest-receipt-ledger)).
    : state === 'recorded' ? `<div class="harvest-receipt-ledger">${harvestSuccessHtml({ members: harvest.members }, { costsOpen: D.costsOpen })}</div>`
    : state === 'empty' ? '<h3>No plots harvested</h3><p>The game completed the harvest check without returning any plot collections.</p>'
    : state === 'failed' ? `<h3>Harvest not completed</h3><p>${esc(harvest.message)}</p>`
    : '<h3>Harvest details unavailable</h3><p>The DEC change is confirmed, but its harvest outcome is not available in this receipt.</p>';
  return `<section class="dec-harvest-receipt">${efficiencyHtml}${content}${harvest?.details ? `<details><summary>Game harvest details</summary><pre>${esc(JSON.stringify(harvest.details, null, 2))}</pre></details>` : ''}</section>`;
}
function render(force = false) {
  if (!drawer || (!drawer.open && !force)) return;
  drawnAsWindow = isDesktopPanel();
  syncWindowState();
  // An unprovable entry (decUnprovable) is a note above the form, never a receipt that hides it.
  const unprovableNote = D.pending && !blockingPending()
    ? `<p class="dec-status dec-unprovable" role="status">${esc(confirmationNote(D.pending))}</p>` : '';
  // a transaction id being typed survives the re-render (wallet/rewards reads finish while the user pastes).
  const typed = Object.fromEntries(['claim-transaction'].map(id => [id, drawer.querySelector('#' + id)?.value ?? null]));
  // a swap amount being typed keeps its focus and caret across a re-render (its value lives in page memory).
  const focusAttr = ['data-lp-receive', 'data-lp-amount', 'data-lp-pool-amount', 'data-lp-pool-pct', 'data-lp-pool-dec', 'data-lp-transfer-to', 'data-lp-transfer-amount'].find(attr => document.activeElement?.hasAttribute?.(attr));
  const swapFocus = focusAttr && drawer.contains(document.activeElement)
    ? { selector: `[${focusAttr}="${document.activeElement.getAttribute(focusAttr)}"]`,
        caret: [document.activeElement.selectionStart, document.activeElement.selectionEnd] } : null;
  const kept = keepWindowPlace();
  const panel = drawer.querySelector('.dec-drawer-panel');
  panel.innerHTML = windowHtml(unprovableNote);
  syncHarvestResourceDividers(panel);
  observeHarvestResourceDividers(panel);
  enhanceSwap(panel);
  if (D.player && !D.busy) Promise.resolve().then(() => resumeSwapChecks(swapContext()));
  bindCountdowns();  // the claim timer ticks while the drawer is open // : an open swap confirmation runs by itself, also after a reload
  for (const [id, value] of Object.entries(typed)) { const input = value != null && drawer.querySelector('#' + id); if (input && !input.value) input.value = value; }
  const swapInputEl = swapFocus && drawer.querySelector(swapFocus.selector);
  kept();
  if (swapInputEl) { swapInputEl.focus({ preventScroll: true }); try { swapInputEl.setSelectionRange(...swapFocus.caret); } catch (_) { /* no caret */ } }
}
// The window always has one view of the chosen balance open; a request that is running decides which.
function currentView() {
  if (D.tab === 'DEC') return D.review?.action || 'stake';
  const running = lpViewOf(D.tab, D.player);
  if (running) return running;
  if (D.tab === 'SPS' && (D.claim.pending || D.claim.review)) return 'claim';
  const views = viewsOf(D.tab, D.wallet).map(([name]) => name);
  if (!D.view && views.includes('pool') && lpPlan(D.tab, D.player)) return 'pool';   // the second step of a pool add is waiting
  return views.includes(D.view) ? D.view : views[0] || '';
}
function syncWindowState() {
  if (!D.group) D.group = D.tab === 'DEC' || D.tab === 'SPS' || D.tab === 'VOUCHER' ? 'basic' : groupOf(D.tab);
  if (D.tab !== 'DEC' || !D.data || blockingPending() || D.busy) return;
  if (D.review && D.data.regions.some(row => row.region_uid === D.review.region_uid)) return;
  const region = defaultStakeRegion(D);
  D.review = region ? { region_uid: region, action: 'stake', amount: '' } : null;
}
// Another balance may be opened unless a wallet is being asked; an amount that was only typed is dropped.
const windowTabOpen = tab => !D.signing && !D.claim.busy && !swapLocked(D.player) && tabSwitchAllowed({ ...D, review: null, busy: false, claim: { ...D.claim, review: null } }, tab);
function windowHtml(unprovableNote) {
  const shared = D.pending?.ops ? confirmationState(D.player, D.pending.ops) : null;
  return walletWindowHtml(D, { group: D.group, view: currentView(), regionsOpen: D.regionsOpen, query: D.regionQuery, blocked: blockingPending(), open: windowTabOpen, phone: !isDesktopPanel(), step: D.step,
    harvestHtml: harvestReceiptHtml, sharedNote: shared?.message || '', unprovableNote });
}
// A redraw keeps the scrolled places and the pressed button's focus.
function keepWindowPlace() {
  const places = ['.ww-list', '.ww-detail', '.ww-region-all'].map(selector => [selector, drawer.querySelector(selector)?.scrollTop || 0]);
  const active = drawer.contains(document.activeElement) ? document.activeElement : null;
  const focus = active?.hasAttribute('data-region-search') ? '[data-region-search]' : active?.dataset.dec ? `[data-dec="${CSS.escape(active.dataset.dec)}"]` : '';
  const tab = drawer.querySelector('.ww-detail')?.dataset.tab;
  return () => {
    const detail = drawer.querySelector('.ww-detail');
    if (detail) detail.dataset.tab = D.tab;
    for (const [selector, top] of places) { const element = drawer.querySelector(selector); if (element && (selector === '.ww-list' || tab === D.tab)) element.scrollTop = top; }
    if (D.regionQuery) filterRegions(drawer, D.regionQuery);
    if (focus) drawer.querySelector(focus)?.focus({ preventScroll: true });
  };
}
// Presses that exist only in the window. Returns true when the press was one of them.
function windowAct(action, target) {
  const [kind, value = ''] = [action.slice(0, action.indexOf(':')), action.slice(action.indexOf(':') + 1)];
  if (kind === 'step') {   // a phone goes back to the list, at the place it was left
    Object.assign(D, { step: value, regionsOpen: false, regionQuery: '' });
    render();
    const list = drawer.querySelector('.ww-list');
    if (list) list.scrollTop = D.listTop;
    drawer.querySelector(`[data-dec="tab:${CSS.escape(D.tab)}"]`)?.focus({ preventScroll: true });
    return true;
  }
  if (kind === 'group') { D.group = value; setWalletGroup(value); render(); return true; }
  if (kind === 'regions') { D.regionsOpen = value === 'open'; D.regionQuery = ''; render(); drawer.querySelector(D.regionsOpen ? '[data-region-search]' : '.ww-region-more')?.focus({ preventScroll: true }); return true; }
  if (kind === 'tab') {
    if (!windowTabOpen(value)) return true;
    cancelStakePreview();
    D.listTop = drawer.querySelector('.ww-list')?.scrollTop || 0;
    Object.assign(D, { tab: value, review: null, view: '', step: 'detail', regionsOpen: false, regionQuery: '' });
    D.claim.review = null;
    setWalletSelection(value); render(); return true;
  }
  if (kind === 'view') {
    D.regionsOpen = false;
    if (D.tab === 'DEC') { if (D.review) { cancelStakePreview(); D.review = { region_uid: D.review.region_uid, action: value, amount: '' }; } }
    else {
      // The region picked in one view stays picked in the next, so nothing leaves from another region unnoticed.
      const picked = lpRegions(D.tab, D.wallet, D.player, currentView())?.chosen;
      D.view = value;
      forgetPoolOrder();
      lpSelectView(D.tab, D.player, value);
      if (picked) lpPickRegion(swapContext(), D.tab, value, picked);
    }
    render(); return true;
  }
  if (kind === 'region') {
    const view = currentView();
    Object.assign(D, { regionsOpen: false, regionQuery: '' });
    if (D.tab === 'DEC') { if (D.review) { cancelStakePreview(); D.review = { region_uid: value, action: D.review.action, amount: '' }; } }
    else lpPickRegion(swapContext(), D.tab, view, value);
    render(); return true;
  }
  // Add and Withdraw choose; pressing the open one again must not close the form here.
  return /^lp:pool-(add|remove)$/.test(action) && target?.getAttribute('aria-pressed') === 'true';
}
// what the swap card (wallet-lp.js) may use of this drawer. A full re-render keeps the content's
// scroll position and brings the swap card into view, so Review/receipt never land off-screen.
onIntentChange((player) => {  // a swap changed in another tab: draw the drawer again so no stale button stays on screen
  if (drawer?.open && D.player && String(D.player).toLowerCase() === String(player).toLowerCase() && !D.busy) swapContext().render();
});
function swapContext() {
  return {
    player: D.player, account, drawer: () => drawer, wallet: () => D.wallet,
    render: () => render(),
    // an outcome's balance re-read is quiet -- the receipt box stays where it is while the new figures load
    // (a busy re-read dropped the swap card and its receipt for a frame or more: the empty jump the maintainer saw).
    reload: () => loadWallet({ quiet: true }),
    setSigning: value => { D.signing = value; },
  };
}
async function loadWallet({ quiet = false } = {}) {
  const generation = D.generation;
  // quiet (an outcome's refresh with figures already shown) keeps the content; only a first read shows the spinner.
  if (!(quiet && D.wallet)) { D.walletBusy = true; render(); }
  try {
    const response = await fetch(`/api/wallet?player=${encodeURIComponent(D.player)}`);
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Wallet request failed. Please retry.');
    if (generation === D.generation && result.player === D.player && account() === D.player) D.wallet = result;
    // IN-1284: a claim payout already on screen is not undone by a balance list that still lags it (silent; logs a disagreement).
    if (D.wallet && D.spsClaim && D.spsClaim.player === D.player && !applyOverlay(D.wallet, D.spsClaim).stale) D.spsClaim = null;
    if (D.wallet) { syncWalletTabs(D.wallet); D.wallet.rewards = D.rewards; D.wallet.rewardsBusy = Boolean(D.rewardsRequest); }
    if (D.wallet && generation === D.generation) loadPoolRegions();
  } catch (error) { if (generation === D.generation) D.wallet = { issues: [error.message], account: null, regions: null, swap: null, soulbound: ['RESEARCH'], resources: ['GRAIN', 'WOOD', 'STONE', 'IRON', 'RESEARCH', 'AURA'] }; }
  finally { if (generation === D.generation) { D.walletBusy = false; render(); } }
}
// Each region's part of the pool positions. The first look back through an account's history takes several short reads, so the server is
// asked again until it says it is done; the last answer stays on screen while a newer one loads.
async function loadPoolRegions(turn = 0, failed = 0) {
  const generation = D.generation, player = D.player, wallet = D.wallet;
  const last = D.poolRegions?.player === player ? D.poolRegions : null;
  if (last) wallet.poolRegions = { ...last, whole: turn ? last.whole : [] };   // known before, but not confirmed for this balance yet
  const inPool = Object.entries(wallet.pool?.positions || {}).some(([symbol, row]) => Number(row.shares) > 0 && !wallet.pool.account_symbols?.includes(symbol));
  if (!inPool) return;
  const current = () => generation === D.generation && D.wallet === wallet && drawer?.open;
  const shown = () => JSON.stringify([wallet.poolRegions?.shares?.[D.tab], wallet.poolRegions?.whole?.includes(D.tab), wallet.poolRegionsBusy]);
  if (!wallet.poolRegionsBusy) { wallet.poolRegionsBusy = true; if (currentView() === 'pool' && !turn) render(); }
  let result = null;
  try {
    const response = await fetch(`/api/wallet/pool-regions?player=${encodeURIComponent(player)}`);
    const answer = response.ok ? await response.json() : null;
    if (answer?.player === player) result = answer;
  } catch (_) { /* asked again below; the cards keep what they show */ }
  if (!current()) return;
  const before = shown();
  if (result) {
    // Until the answer is final, a resource it leaves out keeps the division known before, as about right (≈).
    const kept = result.done || !last ? {} : last.shares;
    D.poolRegions = wallet.poolRegions = { ...result, shares: { ...kept, ...result.shares }, whole: result.whole || [] };
  }
  const misses = result ? 0 : failed + 1, again = !result?.done && misses < 4 && turn < 60;
  wallet.poolRegionsBusy = again;
  // Only the Pool view shows these figures; drawing anything else again would take the focus out of a field.
  if (currentView() === 'pool' && shown() !== before) render();
  if (again) setTimeout(() => { if (current()) loadPoolRegions(turn + 1, misses); }, 4000 * (misses + 1));
}
// when the claim cooldown ends, the rewards are read again so the Claim button opens by itself.
window.addEventListener('ceres:wallet-countdown-ended', () => { if (drawer?.open && D.player && !D.busy) loadRewards().then(() => render()).catch(() => {}); });
async function loadRewards() {
  // A balance response may arrive after a failed rewards response. Only the
  // current request can mark rewards as loading or replace the result.
  const generation = D.generation;
  const player = D.player;
  D.rewardsRequest?.abort();
  const request = new AbortController();
  D.rewardsRequest = request;
  const current = () => D.rewardsRequest === request && generation === D.generation;
  const timeout = setTimeout(() => request.abort(), 25000);
  if (D.wallet) D.wallet.rewardsBusy = true;
  try {
    const response = await fetch(`/api/wallet/rewards?player=${encodeURIComponent(player)}`, { signal: request.signal });
    if (!response.ok) throw new Error('Reward request failed.');
    const result = await response.json();
    if (current() && result.player === player && account() === player) D.rewards = result;
  } catch (_) {
    if (current()) D.rewards = null;
  } finally {
    clearTimeout(timeout);
    if (current()) {
      D.rewardsRequest = null;
      if (D.wallet) {
        syncWalletTabs(D.wallet);
        D.wallet.rewards = D.rewards;
        D.wallet.rewardsBusy = false;
      }
      render();
    }
  }
}
async function load() {
  const generation = ++D.generation;
  D.busy = true; D.error = ''; render();
  loadWallet(); loadRewards();
  try {
    const data = await api('');
    if (generation === D.generation && data.player === D.player && account() === D.player) D.data = data;
  } catch (error) { if (generation === D.generation) D.error = error.message; }
  finally { if (generation === D.generation) { D.busy = false; render(); } }
}
async function close() {
  if (D.signing || D.closing || !drawer.open) return;
  D.closing = true;
  cancelStakePreview();
  ++D.generation; D.busy = false; D.checking = false;
  D.rewardsRequest?.abort();
  D.rewardsRequest = null;
  if (isDesktopPanel()) drawer.close();
  else if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    const animation = drawer.querySelector('.dec-drawer-panel').animate([{ transform: 'translateX(0)' }, { transform: 'translateX(100%)' }], { duration: 240, easing: 'cubic-bezier(.4, 0, .2, 1)', fill: 'forwards' });
    try { await animation.finished; } catch (_) { /* Closing still completes if animation is interrupted. */ }
    drawer.close(); animation.cancel();
  } else drawer.close();
  D.closing = false; D.focus?.focus();
  setWalletTriggersExpanded(false);
  // a surface the wallet sat over (the Cards checkout) re-reads its balances once the wallet is closed.
  window.dispatchEvent(new CustomEvent('ceres:wallet-closed', { detail: { player: D.player } }));
}
// one read for the shared confirmer (/api/dec verify by tx id); the wait, its bounds and every resume are the
// confirmer's. Runs whether or not the drawer is open; the drawer only renders what it is given.
async function check() {
  if (!D.pending || D.checking) return;
  const player = D.player;
  const intent = { ...D.pending };
  if (!['pending', 'not_found'].includes(intent.status) && !(intent.status === 'confirmed' && !intent.harvest)) return;
  const mine = () => player === D.player && D.pending?.nonce === intent.nonce;
  const draw = () => { if (drawer?.open && mine()) render(); };
  if (intent.status === 'not_found') savePending({ ...intent, status: 'pending' });
  D.checking = true; D.message = ''; draw();
  let stopWatch = null;
  const read = async (txId) => {
    if (txId && mine() && D.pending.tx_id !== txId) savePending({ ...D.pending, tx_id: txId, signed_at: D.pending.signed_at || Date.now() });
    const result = await api('/verify', { ...intent, status: 'pending', tx_id: txId }, { player });
    if (result.status === 'confirmed') return { state: 'confirmed', result };
    if (result.status === 'failed') return { state: 'refused', result };
    return { state: 'pending' };
  };
  try {
    const onUpdate = () => draw();
    // The confirmer's own row changes (the expiry read, an unprovable end) redraw the receipt too.
    stopWatch = intent.ops ? subscribeConfirmation(player, intent.ops, () => draw()) : null;
    const answer = intent.ops
      ? await confirmAction({ account: player, operations: intent.ops, txId: intent.tx_id || null, check: read, onUpdate })
      : intent.tx_id
        ? await waitThrough({ key: `dec:${player}:${intent.nonce}`, account: player, txId: intent.tx_id,
          since: new Date(Number(intent.signed_at) || Date.now()).toISOString(), check: () => read(intent.tx_id), onUpdate }).done
        : null;  // an entry saved before without id or operations: nothing can be read (unprovable, blocks nothing)
    if (!answer || !mine()) return;
    if (answer.state === 'confirmed' || answer.state === 'refused') {
      savePending({ ...D.pending, status: answer.state === 'confirmed' ? 'confirmed' : 'failed', message: answer.result?.message || '', harvest: answer.result?.harvest || null });
      if (answer.state === 'confirmed') balancesChanged({ player, assets: ['DEC', 'GRAIN', 'WOOD', 'STONE', 'IRON'], regions: [intent.region_uid], id: `regional-dec:${D.pending.tx_id}` });
    } else if (answer.state === 'never-sent') savePending({ ...D.pending, status: 'not_sent', message: answer.error || '', ...(answer.timedOut ? { timed_out: true } : {}) });
    if (D.pending?.status === 'not_sent') watchNotSent();
  } finally { stopWatch?.(); if (mine() || player === D.player) D.checking = false; draw(); }
}
// A phone could still have sent it after all, and Ceres keeps looking for a day. If it turns up, it is confirmed like any other
// change instead of being offered again.
let stopNotSent = null;
function watchNotSent() {
  stopNotSent?.(); stopNotSent = null;
  const player = D.player, intent = D.pending;
  if (!intent?.timed_out || intent.status !== 'not_sent' || intent.tx_id || !intent.ops) return;   // with a known id the chain has already answered
  let found = false;
  const stop = subscribeConfirmation(player, intent.ops, async row => {
    if (found || !row?.txId || player !== D.player || D.signing || (D.pending && (D.pending.nonce !== intent.nonce || D.pending.status !== 'not_sent'))) return;
    found = true; stopNotSent?.(); stopNotSent = null;
    const { timed_out, message, ...rest } = intent;
    await replacePending(intent, { ...rest, status: 'pending', tx_id: row.txId, signed_at: rest.signed_at || rest.asked_at || Date.now() });
    if (player !== D.player) return;
    D.review = null;
    if (drawer?.open) render();
    check();
  });
  if (found) stop(); else stopNotSent = stop;   // the listener may be called at once
}
async function act(action, target) {
  if (action === 'close') { close(); return; }
  if (D.closing) return;
  // Another balance, view or region may be opened while figures are still being read; only a request in progress holds the window.
  if (!D.signing && account() === D.player && windowAct(action, target)) return;
  if (D.busy || D.closing) return;
  if (account() !== D.player) { close(); return; }
  if (action.startsWith('claim:')) { await claimAction(D, action.slice(6), render, account, () => Promise.all([loadWallet({ quiet: true }), loadRewards()])); return; }
  if (action.startsWith('lp:')) { await swapAction(swapContext(), action.slice(3), target); return; }
  D.error = ''; D.message = '';
  if (action === 'close') { close(); return; }
  // (a): a pending DEC receipt or pending claim alone no longer locks the DEC/SPS tabs against
  // each other — only D.review/D.claim.review (an open confirmation) or D.busy still block every tab.
  if (action === 'refresh') { if (!D.claim?.busy) await load(); return; }   // a claim being prepared would be dropped without a word
  if (action === 'done') { await replacePending(D.pending, null); D.review = null; await load(); if (D.pending) check(); return; }
  if (action === 'again') {   // timed out and proven unsent: the same amount again, with fresh figures to look at first
    const last = D.pending;
    if (last?.status !== 'not_sent') return;
    // Another tab may hold a newer request, and this one may have been found on Hive meanwhile: neither is cleared.
    const cleared = await replacePending(last, null);
    D.review = null;
    if (!cleared) { render(); check(); return; }
    await load();
    if (D.pending || account() !== D.player || !D.data?.regions?.some(row => row.region_uid === last.region_uid)) return;
    D.review = { region_uid: last.region_uid, action: last.action, amount: String(last.amount) };
    queueStakePreview(); render(); return;
  }
  if (action === 'needed' || action === 'maximum') {
    const row = D.data.regions.find(r => r.region_uid === D.review.region_uid);
    D.review.amount = String(action === 'needed' ? (D.review.action === 'stake' ? Math.min(row.shortfall, D.data.balance) : row.surplus) : (D.review.action === 'stake' ? D.data.balance : row.staked));
    D.error = ''; queueStakePreview(); render(); drawer.querySelector('#dec-amount')?.focus(); return;
  }
  if (action === 'confirm-shortfall' || action === 'sign') {
    const amount = drawer.querySelector('#dec-amount')?.value.trim() || '';
    if (!validStakeAmount(amount)) {
      D.error = 'Enter a positive DEC amount with at most three decimal places.'; render(); return;
    }
    if (amount !== D.review.previewAmount || !D.review.preview || D.review.previewing) {
      D.review.amount = amount;
      D.error = 'Wait for the live preview of this amount before continuing.';
      queueStakePreview(); render(); return;
    }
    if (action === 'confirm-shortfall') {
      if (!D.review.preview.shortfall_after) return;
      D.review.shortfallConfirmed = true; D.error = ''; render(); return;
    }
    if (D.review.preview.shortfall_after && !D.review.shortfallConfirmed) {
      D.error = 'Confirm the worker production shortfall before signing.'; render(); return;
    }
    D.review.amount = amount;
  }
  const generation = D.generation;
  D.busy = true; D.signing = action === 'sign'; render();
  try {
    if (action === 'sign') {
      const previous = D.review.preview;
      const fresh = await requestFreshStakePreview(D.review, D.review.amount);
      if (account() !== D.player) throw new Error('Player changed. Close and reopen DEC.');
      if (!fresh.signing_enabled || !walletReady(D.player)) throw new Error('Log in before signing.');
      if (fresh.balance !== previous.balance || fresh.region.staked !== previous.region.staked || fresh.region.required !== previous.region.required) {
        D.review.preview = fresh;
        D.review.previewAmount = D.review.amount;
        D.review.shortfallConfirmed = false;
        throw new Error('DEC figures changed. Review the updated amounts before signing.');
      }
      const intent = { region_uid: D.review.region_uid, action: D.review.action, amount: D.review.amount, nonce: fresh.nonce, status: 'pending', ops: fresh.operations, asked_at: Date.now() };
      // S10 / A-04: read-and-reserve the account's pending DEC change in one locked step, so a second open tab never reaches the wallet
      // while the first one's outcome is unresolved.
      const reserved = await withDecLock(() => {
        let stored = null;
        try { stored = JSON.parse(localStorage.getItem(key()) || 'null'); } catch (_) { /* unreadable */ }
        if (stored && !decUnprovable(stored)) return false;   // an unprovable entry blocks nothing: the new change replaces it
        savePending(intent); return true;
      });
      if (!reserved) {
        try { D.pending = JSON.parse(localStorage.getItem(key()) || 'null'); } catch (_) { /* ignored */ }
        throw new Error('A DEC change from another tab is still being confirmed. Ceres finishes it by itself; sign the next one after that.');
      }
      D.signing = true;
      render();
      try {
        const result = await requestBroadcastThroughGate(D.player, fresh.operations, response => {
          const tx = response?.result?.id || response?.result?.tx_id || response?.tx_id;
          if (typeof tx === 'string' && /^[a-f0-9]{40}$/i.test(tx)) savePending({ ...D.pending, tx_id: tx, signed_at: D.pending?.signed_at || Date.now() });
        });
        savePending({ ...D.pending, tx_id: result.txId, signed_at: D.pending?.signed_at || Date.now() });
        D.signing = false;
      } catch (error) {
        if (error.broadcasted === false || (error.retryable && !error.ambiguousBroadcast)) { savePending(null); throw error; }
        // Sent, id unknown or answer ambiguous: the shared confirmer finds and confirms it ().
        savePending({ ...D.pending, signed_at: D.pending?.signed_at || Date.now() });
        D.signing = false;
      }
      check();  // not awaited: the drawer stays usable while the shared confirmer reads
    }
  } catch (error) { if (generation === D.generation) D.error = error.message; }
  finally { if (generation === D.generation) { D.busy = false; D.signing = false; render(); } }
}
// `symbol`, when it is a wallet balance, opens the wallet on it; without one it opens on the balance last looked at.
// A pending receipt or claim wins over both.
export async function openWalletDrawer(symbol) {
  if (!account() || D.closing) return;
  forgetPoolOrder();
  D.player = account(); D.focus = document.activeElement; D.review = null; D.data = null; D.wallet = null; D.rewards = null; D.message = ''; D.error = '';
  try { D.pending = JSON.parse(localStorage.getItem(key()) || 'null'); } catch (_) { D.pending = null; }
  D.claim = { review: null, pending: loadClaimPending(D.player), busy: false, checking: false };
  D.tab = WALLET_TABS.includes(symbol) ? symbol : getWalletSelection();
  // a pending DEC receipt (possibly written by another tab) must be reachable — open on the DEC tab; a pending claim on SPS.
  if (D.pending) D.tab = 'DEC'; else if (D.claim.pending) D.tab = 'SPS';
  else if (swapLocked(D.player)) D.tab = swapLocked(D.player);  // a swap awaiting its wallet/game answer keeps its tab
  Object.assign(D, { group: symbol ? '' : getWalletGroup(), view: '', regionsOpen: false, regionQuery: '' });
  D.step = WALLET_TABS.includes(symbol) || D.pending || D.claim.pending || swapLocked(D.player) ? 'detail' : 'list';
  await stepScreenStyles();
  D.busy = true; render(true);
  if (!drawer.open) drawer.showModal();
  drawer.querySelector('[data-dec="close"]')?.focus({ preventScroll: true });
  setWalletTriggersExpanded(true);
  if (!isDesktopPanel() && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    drawer.querySelector('.dec-drawer-panel').animate([{ transform: 'translateX(100%)' }, { transform: 'translateX(0)' }], { duration: 240, easing: 'cubic-bezier(.4, 0, .2, 1)' });
  }
  await load();
  watchNotSent();
  if (D.pending) check();  // an open entry is confirmed by itself, never by a manual press
  if (drawer.open && D.claim.pending?.status === 'pending') await act('claim:verify', trigger);
}

export function initRegionalDec() {
  trigger = document.getElementById('regional-dec-button');
  if (!trigger) return;
  drawer = document.createElement('dialog'); drawer.id = 'regional-dec-drawer'; drawer.className = 'dec-drawer wallet-window';
  drawer.setAttribute('aria-labelledby', 'dec-title');
  drawer.innerHTML = '<div class="dec-drawer-backdrop" aria-hidden="true"></div><div class="dec-drawer-panel"></div>';
  document.body.append(drawer);
  drawer.addEventListener('cancel', event => {   // Escape, or the phone's own back gesture: first out of the region list, then to the list, then out
    event.preventDefault();
    if (!isDesktopPanel() && D.step === 'detail' && !D.signing) windowAct(D.regionsOpen ? 'regions:close' : 'step:list'); else close();
  });
  let backdropPointer = false;
  drawer.addEventListener('pointerdown', event => { backdropPointer = event.target.classList?.contains('dec-drawer-backdrop'); });
  drawer.addEventListener('click', event => {
    if (backdropPointer && event.target.classList?.contains('dec-drawer-backdrop')) { backdropPointer = false; close(); return; }
    backdropPointer = false;
    // the receipt's Show costs button is the harvest modal's own (data-hm="show-costs", same costsOpen set)
    // render() keeps the receipt on screen where it was ().
    const costs = event.target.closest('[data-hm="show-costs"]');
    if (costs && !costs.disabled && drawer.contains(costs)) {
      const uid = costs.dataset.region || 'total';
      if (D.costsOpen.has(uid)) D.costsOpen.delete(uid); else D.costsOpen.add(uid);
      render();
      const again = [...drawer.querySelectorAll('[data-hm="show-costs"]')].find((b) => (b.dataset.region || 'total') === uid);
      again?.focus({ preventScroll: true });
      return;
    }
    const target = event.target.closest('[data-dec]');
    if (target && !target.disabled) act(target.dataset.dec, target);
  });
  drawer.addEventListener('input', event => {
    if (event.target.matches?.('[data-region-search]')) { D.regionQuery = event.target.value; filterRegions(drawer, D.regionQuery); return; }
    if (event.target.matches?.('[data-lp-amount]')) { swapInput(swapContext(), event.target); return; }
    if (event.target.matches?.('[data-lp-receive]')) { swapReceive(swapContext(), event.target); return; }
    if (event.target.matches?.('[data-lp-pool-amount], [data-lp-pool-pct], [data-lp-pool-dec]')) { poolInput(swapContext(), event.target); return; }
    if (event.target.matches?.('[data-lp-transfer-to], [data-lp-transfer-amount]')) { transferInput(swapContext(), event.target); return; }
    if (event.target.id !== 'dec-amount' || !D.review || D.busy) return;
    const position = event.target.selectionStart;
    D.review.amount = event.target.value;
    D.error = '';
    queueStakePreview();
    render();
    const input = drawer.querySelector('#dec-amount');
    input?.focus();
    if (position != null) input?.setSelectionRange(position, position);
  });
  drawer.addEventListener('change', event => {
    if (event.target.matches?.('select[data-lp-region]')) swapRegion(swapContext(), event.target);
    if (event.target.matches?.('select[data-lp-pool-region]')) poolRegion(swapContext(), event.target);
    if (event.target.matches?.('select[data-lp-transfer-from], select[data-lp-transfer-region]')) transferSelect(swapContext(), event.target);
  });
  window.addEventListener('resize', redrawOnTierChange);
  // Pre-landing review fix: a bare `openWalletDrawer` handler receives the click
  // Event as its first argument -- harmless today (WALLET_TABS.includes(event) is
  // false, so it falls through to the persisted selection) but not the intended call.
  trigger.addEventListener('click', () => openWalletDrawer());
  const barWallet = document.getElementById('mobile-wallet-btn'); // the phone's bottom-bar wallet
  if (barWallet) {
    const art = barWallet.querySelector('.mobile-action-dec');
    if (art) art.src = tokenIcon('DEC');
    barWallet.addEventListener('click', () => openWalletDrawer());
  }
  window.addEventListener('ceres:wallet-changed', () => { if (drawer.open && !D.busy) render(); });
  onBalancesChanged(({ assets, ids }) => {
    if (!drawer.open || !D.player || account() !== D.player) return;
    if (!assets.some(asset => WALLET_TABS.includes(asset))) return;
    // IN-1284: a claim's figures are already on screen from its payout (wallet-claim.js); the balance list is read only as a
    // silent background reconciliation (no spinner, no text). Without a payout the quiet reads pick up the list's figures.
    if (assets.includes('SPS') && ownChangeEnds(ids)) D.spsClaim = null;   // the player's own later SPS change ends the claim overlay
    if (assets.includes('SPS')) { const owner = D.player, generation = D.generation, stop = () => !drawer.open || D.player !== owner || D.generation !== generation; const before = spsFigures(D.wallet), overlay = D.spsClaim; reconcileReads({ read: () => loadWallet({ quiet: true }), pending: () => (overlay ? D.spsClaim === overlay : spsFigures(D.wallet) === before), stop, delays: overlay ? undefined : [0, 5000, 15000, 40000] }).catch(() => {}); }
    else loadWallet({ quiet: true });
    if (assets.includes('DEC')) api('').then(data => { if (drawer.open && data.player === D.player) { D.data = data; render(); } }).catch(() => {});
    if (assets.includes('SPS')) loadRewards();
  }, { player: () => D.player });
}
