// phase 2 (maintainer-accepted stage planner, staged
// changes are the maintainer's plans -- kept per account on the production server (changes-store.js; maintainer, 28 Dec 2026) until undone or signed, and re-checked against
// the page load's own live capture before they are drawn (: game facts never come from the store).
import { BOARD, CURRENT_PLAYER, adoptLatestCapture, catalogNotice, loadBoard, noticeMessage, playerQueryAppend } from './board.js';
import { buildingLevelLabel, isRuniWorker } from './format.js';
import { changesOf, changesReady, editChanges, canonical, onChanges } from './changes-store.js';
import { batchCheckoutRenders, CERES_WORKSITE_SIGNING, renderCheckoutSurface } from './checkout.js';
import { CERES_BROADCAST_ACTIVE, CERES_PREVIEWS } from './operations.js';
import { EXPANDED_DATA_LOADED, updateMountedRow } from './rows.js';
import { CERES_PORTFOLIO_KEY, CERES_STAGE, CERES_STAGED_WORKSITES, applyRemovalImpactToStage, applyStageToRow, cloneStageAsset, refreshStageImpactForRow, removalImpact, restoreStagedMove, stageForSlot, stageToast } from './staging.js';

import { whileRestoring } from './staging-login.js';
import { deriveChain, migrateChainNumbers, validChainPlan } from './combine-chain.js';

const LISTENERS = new Set();
export function mintTransactionRunId(now = new Date()) {
  const minute = now.toISOString().slice(0, 16);
  const hash = (globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`).replace(/-/g, '').slice(0, 8);
  return `run-${minute}-${hash}`;
}
export function onPlansChanged(fn) { LISTENERS.add(fn); }
export function dropReasonText(reason, detail = null) {
  // the live check names the one cause (listed, rented, delegated, locked); show that, not all three.
  // (audit #8, ): the server's detail is never shown as text -- it is read as a code with a validated parameter
  // and every sentence is Ceres's own; anything unrecognised gets the local generic sentence.
  if (reason === 'card_unavailable' && typeof detail === 'string') {
    if (/^listed\b/.test(detail)) return 'this card is listed on the market now';
    if (/^rented\b/.test(detail)) return 'this card is rented out now';
    const delegated = /^delegated to ([a-z][a-z0-9.-]{2,15})$/.exec(detail);
    if (delegated) return `this card is delegated to ${delegated[1]} now`;
    if (/^delegated\b/.test(detail)) return 'this card is delegated now';
    const locked = /^locked until (\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:?\d{2})?)?)$/.exec(detail);
    if (locked) return `this card is locked until ${locked[1]}`;
    if (/^locked\b/.test(detail)) return 'this card is locked now';
  }
  return DROP_TEXT[reason] || 'this change cannot be applied to the live board now';
}
export function clearDroppedPlans() { if (PLANS.dropped.length) { PLANS.dropped = []; } } // closing the modal clears the list
export function dismissDroppedPlan(index) { if (index >= 0 && index < PLANS.dropped.length) { PLANS.dropped.splice(index, 1); persistStagePlans(); } }

const PLANS = { open: false, ready: false, account: null, restoreId: null, pending: new Map(), pendingWorksites: new Map(), chains: {}, dropped: [], known: new Map() };
const DROP_TEXT = {
  card_gone: 'this card or item is no longer in your collection and is not on this plot',
  card_unavailable: 'this card cannot be used now (listed, delegated, rented, or locked)',
  plot_gone: 'this plot is no longer yours',
  slot_taken: 'a different card is in this slot now',
  evict_gone: 'the card this plan would replace is no longer in this slot',
  card_moved: 'this card is staked on a different plot now',
  duplicate_staged: 'this card or item was staged on another plot or slot too',
  invalid_plan: 'the saved plan could not be read',
  worksite_unavailable: 'this worksite build is not available on the live plot now',
};

const WORKSITE_RETRY_DELAYS_MS = [250, 750];
const SAVED_CHECK_DELAYS_MS = [1500, 4000, 10000, 30000];
let savedCheckTimer = null;
let savedCheckAttempts = 0;
let savedCheckRunning = false;
let savedCheckNeedsCollection = false;
let savedCheckRefreshedCollection = false;

function currentPlanAccount() { return String(CURRENT_PLAYER || BOARD?.player || '').toLowerCase(); }

function hasValidationBoard(account) {
  return account && BOARD?.generated_at && !BOARD.partial && Array.isArray(BOARD.plots)
    && String(BOARD.player || '').toLowerCase() === account;
}

function clearSavedCheckTimer() {
  clearTimeout(savedCheckTimer);
  savedCheckTimer = null;
}

function scheduleSavedCheck(immediate = false) {
  const account = PLANS.account;
  const id = PLANS.restoreId;
  const isCurrent = () => id === restoreSerial && account === currentPlanAccount();
  if (!PLANS.ready || !isCurrent() || !hasValidationBoard(account) || !pendingStagePlanCount() || savedCheckRunning || document.hidden) return;
  if (savedCheckTimer !== null && !immediate) return;
  clearSavedCheckTimer();
  const delay = immediate ? 0 : SAVED_CHECK_DELAYS_MS[Math.min(savedCheckAttempts, SAVED_CHECK_DELAYS_MS.length - 1)];
  savedCheckTimer = setTimeout(() => {
    savedCheckTimer = null;
    if (!isCurrent() || !hasValidationBoard(account) || !pendingStagePlanCount() || document.hidden) return;
    if (CERES_WORKSITE_SIGNING || CERES_BROADCAST_ACTIVE) { scheduleSavedCheck(); return; }
    savedCheckAttempts += 1;
    return verifyPendingStagePlans(isCurrent);
  }, delay);
}

window.addEventListener('ceres:board-revealed', () => scheduleSavedCheck(true));
window.addEventListener('ceres:board-capture-settled', () => scheduleSavedCheck(true));
window.addEventListener('online', () => scheduleSavedCheck(true));
document.addEventListener('visibilitychange', () => { if (!document.hidden) scheduleSavedCheck(true); });

export function planKey(entry) { return `${entry.deed_uid}|${entry.group_id}|${entry.slot_index}`; }

// What the player meant by a saved change, without the figures that every page works out for itself (estimates, card pictures, notes). Two devices that
// show the same intent never write to each other because of those.
function intentOf(id, data) {
  if (id[0] === 'm') {
    return canonical([data.action, data.asset_ref || null, data.evict_asset_ref || null, data.chain_id || null, data.chain_input_uid || null,
      data.refused_at || null, data.unstake_tx || null, data.combine_verified_at || null]);
  }
  if (id[0] === 'b') return canonical([data.kind || null, data.target, data.level ?? null, Number(data.timeCrystals) || 0, data.firstClear === true, data.construction || null]);
  const { updated_at, problem, ...plan } = data;
  return canonical(plan);
}
const STORE_KINDS = ['m', 'b', 'c'];
function storedChanges(account) {
  return new Map(STORE_KINDS.flatMap(kind => changesOf(kind, account)).map(item => [item.id, item.data]));
}

// Guard 1 (plan §F.1): closed from the start of a board load or player switch until the new account's plans are
// loaded, so the load's own stage wipe is never written over the kept plans.
let restoreSerial = 0;
export function closePlanStore() {
  restoreSerial += 1;
  clearSavedCheckTimer();
  savedCheckRunning = false;
  savedCheckAttempts = 0;
  savedCheckNeedsCollection = false;
  savedCheckRefreshedCollection = false;
  PLANS.open = false;
  PLANS.ready = false;
}
export function stagePlansReady() { return PLANS.ready; }
export function pendingWorksitePlanCount(deedUid = null) { return deedUid ? Number(PLANS.pendingWorksites.has(deedUid)) : PLANS.pendingWorksites.size; }
export function pendingStagePlanCount(deedUid = null) {
  if (deedUid == null) return PLANS.pending.size + PLANS.pendingWorksites.size;
  if (PLANS.account !== currentPlanAccount()) return 0;
  return Number(PLANS.pendingWorksites.has(deedUid)) + [...PLANS.pending.values()].filter(plan => plan.deed_uid === deedUid).length;
}

export function savedChangeCheckText(deedUid = null) {
  const count = pendingStagePlanCount(deedUid);
  if (!count) return '';
  const label = `${count} saved change${count === 1 ? '' : 's'}`;
  return savedCheckRunning || !PLANS.ready ? `Checking ${label} against the live board…`
    : `${label} waiting for live data. Ceres will check again automatically.`;
}
export function pendingIncomingRefElsewhere(ref, deedUid, groupId, slotIndex) {
  if (!ref) return false;
  return [...PLANS.pending.values()].some((plan) => plan.action !== 'unstake' && String(plan.asset_ref) === String(ref)
    && (plan.deed_uid !== deedUid || plan.group_id !== groupId || String(plan.slot_index) !== String(slotIndex)));
}
export function discardPendingStagePlans() {
  const account = String(CURRENT_PLAYER || BOARD?.player || '').toLowerCase();
  if (!account || PLANS.account !== account || PLANS.restoreId !== restoreSerial) return false;
  restoreSerial += 1;
  PLANS.restoreId = restoreSerial;
  clearSavedCheckTimer();
  savedCheckRunning = false;
  savedCheckAttempts = 0;
  PLANS.pending.clear();
  PLANS.pendingWorksites.clear();
  PLANS.open = true;
  PLANS.ready = true;
  return true;
}

function planFromEntry(entry) {
  if (!entry._plan_created_at) entry._plan_created_at = new Date().toISOString();
  return {
    deed_uid: entry.deed_uid, group_id: entry.group_id, slot_index: entry.slot_index, action: entry.action,
    asset_ref: entry.asset_ref || null, evict_asset_ref: entry.evict_asset_ref || null,
    source_deed_uid: entry._source_deed_uid || null, name: entry._asset_name || null,
    asset: cloneStageAsset(entry._asset), previous_asset: cloneStageAsset(entry._previous_asset),
    origin: entry._plan_origin || 'staged', unstake_tx: entry._unstake_tx || null, created_at: entry._plan_created_at,
    chain_id: entry.chain_id || null, chain_input_uid: entry.chain_input_uid || null,
    combine_verified_at: entry.combine_verified_at || null,
    base: entry.base || null, // the Base PP estimate survives a reload
    // phase 3: a refusal survives reload -- it can only set a move aside, never authorize one.
    refused_at: entry.refused_at || null, refusal_reason: entry.refusal_reason || null,
  };
}

// One snapshot write at the choke point every stage, undo and refusal passes through (renderCheckoutSurface).
// B03: every ordinary writer joins the reservation lock. Capture the account
// before waiting; the locked writer has no await and cannot re-enter this coordinator.
// Only what this page itself changed is sent. A signed change stays saved until its transaction is proven; then the production server takes it out itself.
export function persistStagePlans() {
  LISTENERS.forEach((fn) => { try { fn(); } catch (error) { /* a listener never blocks a write */ } }); // phase 5: the Planner follows
  const account = PLANS.account;
  if (!PLANS.open || !account || account !== currentPlanAccount() || !changesReady(account)) return Promise.resolve(false);
  const wanted = new Map(), untouched = new Set();
  PLANS.pending.forEach((plan, planId) => wanted.set(`m:${planId}`, plan));
  CERES_STAGE.forEach((entry) => {
    if (entry._synthetic || !entry.deed_uid) return;
    if (entry.txId) untouched.add(`m:${planKey(entry)}`); else wanted.set(`m:${planKey(entry)}`, planFromEntry(entry));
  });
  PLANS.pendingWorksites.forEach((plan, deedUid) => wanted.set(`b:${deedUid}`, plan));
  CERES_STAGED_WORKSITES.forEach((entry, deedUid) => {
    const id = `b:${deedUid}`;
    wanted.delete(id);
    // A build that is being signed, or is on Hive already, is never saved again: another device would offer to sign it once more.
    if (!entry?.target || entry.txId || entry.confirmed || entry.pendingOperations) { untouched.add(id); return; }
    const created_at = entry.created_at || new Date(entry.stagedAt || Date.now()).toISOString();
    if (entry.kind === 'building') {
      const { target, targetLabel, level, building, construction } = entry;
      wanted.set(id, { deed_uid: deedUid, kind: 'building', target, targetLabel, level, building, construction, created_at });
    } else {
      wanted.set(id, { deed_uid: deedUid, target: entry.target, targetLabel: entry.targetLabel || entry.target,
        timeCrystals: entry.timeCrystals === 50 ? 50 : 0, firstClear: entry.firstClear === true, created_at });
    }
  });
  for (const [id, plan] of Object.entries(PLANS.chains)) {
    if (['done', 'cancelled'].includes(plan.state) && !plan.inputs?.some(input => input.left_out_choice === 'put_back' && !input.return_staged_at)) continue;
    // The combine that is being signed belongs to this page and its right to sign; on the production server the plan is still ready to combine.
    wanted.set(`c:${id}`, plan.state === 'combine_signed' ? { ...plan, state: 'ready', combine: null, problem: null } : plan);
  }
  const edits = [];
  for (const [id, data] of wanted) {
    const intent = intentOf(id, data);
    if (PLANS.known.get(id) === intent) continue;
    PLANS.known.set(id, intent);
    edits.push({ id, data });
  }
  for (const id of [...PLANS.known.keys()]) {
    if (wanted.has(id) || untouched.has(id)) continue;
    PLANS.known.delete(id);
    edits.push({ id, data: null });
  }
  return edits.length ? editChanges(account, edits) : Promise.resolve(true);
}

// Another device changed something, or the production server did not take an edit of this page: the page follows what is saved.
function takeOff(id) {
  const key = id.slice(2);
  if (id[0] === 'c') { delete PLANS.chains[key]; return null; }
  if (id[0] === 'b') { PLANS.pendingWorksites.delete(key); CERES_STAGED_WORKSITES.delete(key); return key; }
  PLANS.pending.delete(key);
  const entry = CERES_STAGE.find((item) => planKey(item) === key && !item.txId);
  if (!entry) return key.split('|')[0];
  restoreStagedMove(entry);
  CERES_STAGE.splice(CERES_STAGE.indexOf(entry), 1);
  return entry.deed_uid;
}
const isSigning = id => (id[0] === 'm' ? CERES_STAGE.some((entry) => entry.txId && planKey(entry) === id.slice(2))
  : id[0] === 'b' ? Boolean(CERES_STAGED_WORKSITES.get(id.slice(2))?.pendingOperations || CERES_STAGED_WORKSITES.get(id.slice(2))?.txId || CERES_STAGED_WORKSITES.get(id.slice(2))?.confirmed)
    : PLANS.chains[id.slice(2)]?.state === 'combine_signed');
export function followStoredChanges() {
  const account = currentPlanAccount();
  if (!account) return;
  if (!changesReady(account)) {
    if (PLANS.account !== account || !PLANS.restored) return;
    clearStagedHere();   // logged out: nothing staged is shown without the login
    return;
  }
  if (PLANS.account !== account || !PLANS.restored) { if (hasValidationBoard(account)) restoreStagePlans(); return; }
  if (!PLANS.open) return;   // the running check compares again at its end
  const stored = storedChanges(account);
  const changed = [];
  for (const id of new Set([...PLANS.known.keys(), ...stored.keys()])) {
    const data = stored.get(id), intent = data === undefined ? undefined : intentOf(id, data);
    if (PLANS.known.get(id) === intent) continue;
    if (isSigning(id)) { if (data === undefined) PLANS.known.delete(id); continue; }
    changed.push([id, data, intent]);
  }
  if (!changed.length) return;
  const deeds = new Set();
  batchCheckoutRenders(() => {
    for (const [id] of changed) { const deed = takeOff(id); if (deed) deeds.add(deed); }
    for (const [id, data, intent] of changed) {
      if (data === undefined) { PLANS.known.delete(id); continue; }
      PLANS.known.set(id, intent);
      const key = id.slice(2);
      if (id[0] === 'c') { migrateChainNumbers(data); if (validChainPlan(data)) PLANS.chains[key] = data; }
      else if (id[0] === 'b') PLANS.pendingWorksites.set(key, data);
      else PLANS.pending.set(key, data);
    }
    for (const deedUid of deeds) {
      CERES_PREVIEWS.delete(deedUid);
      refreshStageImpactForRow(deedUid);
      const row = BOARD?.plots?.find((plot) => plot.deed_uid === deedUid);
      if (row && EXPANDED_DATA_LOADED.has(deedUid)) applyStageToRow(row, { force: true });
      updateMountedRow(deedUid);
    }
    CERES_PREVIEWS.delete(CERES_PORTFOLIO_KEY);
  });
  const id = restoreSerial;
  if (pendingStagePlanCount()) verifyPendingStagePlans(() => id === restoreSerial && account === currentPlanAccount());
  else renderCheckoutSurface();
}
function clearStagedHere() {
  restoreSerial += 1;
  clearSavedCheckTimer();
  const deeds = new Set();
  batchCheckoutRenders(() => {
    for (const id of [...PLANS.known.keys()]) { const deed = isSigning(id) ? null : takeOff(id); if (deed) deeds.add(deed); }
    deeds.forEach((deedUid) => { CERES_PREVIEWS.delete(deedUid); refreshStageImpactForRow(deedUid); updateMountedRow(deedUid); });
    CERES_PREVIEWS.delete(CERES_PORTFOLIO_KEY);
  });
  Object.assign(PLANS, { open: false, ready: true, restored: false, known: new Map(), pending: new Map(), pendingWorksites: new Map(), chains: {}, restoreId: restoreSerial });
  renderCheckoutSurface();
}
onChanges(() => followStoredChanges());

export function droppedStagePlans() { return PLANS.dropped.slice(); }

function keptPlanIsFulfilled(plan, verdict) {
  if (verdict?.verdict === 'done') return true;
  if (!['stake', 'replace'].includes(plan?.action)) return false;
  const row = BOARD?.plots?.find((plot) => String(plot.deed_uid) === String(plan.deed_uid));
  if (!row) return false;
  let occupant = null;
  if (plan.group_id === 'worker') {
    const liveSlot = Number(plan.slot_index) + 1;
    occupant = Array.isArray(row.workers) ? row.workers.find((worker) => Number(worker.slot) === liveSlot) : null;
  } else if (plan.group_id === 'runi') {
    occupant = Array.isArray(row.workers) ? row.workers.find((worker) => isRuniWorker(worker)) : null;
  } else {
    occupant = row.bonus?.[plan.group_id] || null;
  }
  const liveRef = occupant?.asset_ref || occupant?.uid || occupant?.card_uid || occupant?.item_uid;
  return liveRef != null && String(liveRef) === String(plan.asset_ref);
}

function keptPlanVerdict(plan, verdict) {
  const liveSource = verdict?.verdict === 'ok' ? verdict.location?.deed_uid : null;
  if (liveSource && String(liveSource) !== String(plan.source_deed_uid || '')) {
    return { ...verdict, verdict: 'drop', reason: 'card_moved' };
  }
  return verdict;
}

function stageFromPlan(plan, verdict) {
  if (keptPlanIsFulfilled(plan, verdict)) return null;
  const cooldown = plan.action === 'unstake' ? null : (verdict.cooldown || null);
  const fallbackName = verdict.live?.name || plan.name || plan.asset_ref;
  const asset = plan.asset
    ? { ...plan.asset, cooldown }
    : plan.action === 'unstake' ? null : { asset_ref: plan.asset_ref, uid: plan.asset_ref, name: fallbackName, cooldown };
  if (asset && verdict.live && Object.hasOwn(verdict.live, 'foreman_cap')) {
    const { level, bcx, bcx_max, foreman_cap } = verdict.live;
    Object.assign(asset, { level, bcx, bcx_max, foreman_cap });
  }
  const liveSource = verdict.location?.deed_uid && verdict.location.deed_uid !== plan.deed_uid ? verdict.location.deed_uid : null;
  if (whileRestoring(() => stageForSlot(plan.deed_uid, plan.group_id, plan.slot_index, plan.action, plan.asset_ref, null, plan.evict_asset_ref || null,
    fallbackName, liveSource, plan.base || null, cooldown, asset)) === false) return null; // base restored
  const entry = CERES_STAGE.find((item) => planKey(item) === planKey(plan) && !item.txId);
  if (!entry) return;
  entry.chain_id = plan.chain_id || null;
  entry.chain_input_uid = plan.chain_input_uid || null;
  entry.combine_verified_at = plan.combine_verified_at || null;
  entry._plan_origin = plan.origin || 'staged';
  entry._plan_created_at = plan.created_at || entry._plan_created_at;
  if (plan.unstake_tx) entry._unstake_tx = plan.unstake_tx;
  if (plan.refused_at) { entry.refused_at = plan.refused_at; entry.refusal_reason = plan.refusal_reason || null; }
  if (verdict.verdict === 'drop') {
    entry._plan_invalid_reason = verdict.reason || 'invalid_plan';
    entry._plan_invalid_detail = verdict.detail || null;
  }
  if (!entry._previous_asset) entry._previous_asset = cloneStageAsset(plan.action === 'unstake' ? (plan.previous_asset || plan.asset) : plan.previous_asset);
  return entry;
}

async function checkPlans(plans) {
  const account = CURRENT_PLAYER || BOARD?.player;
  const current = () => account === (CURRENT_PLAYER || BOARD?.player);
  let latestVerdicts = [];
  let lastTransientCode = null;
  for (let attempt = 0; attempt < 3; attempt += 1) {
    if (!current()) throw new Error('the account changed');
    const response = await fetch(playerQueryAppend('/api/stage-plans/check'), {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(20000),
      body: JSON.stringify({ plans, capture_generated_at: BOARD?.generated_at || null }),
    });
    const payload = await response.json().catch(() => ({}));
    if (!current()) throw new Error('the account changed');
    // The first board can paint while the capture is still filling in the collection.
    if (response.status === 409 && ['capture_superseded', 'capture_unknown', 'collection_incomplete'].includes(payload?.detail?.code)) {
      lastTransientCode = payload.detail.code;
      await adoptLatestCapture();
      continue;
    }
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    lastTransientCode = null;
    const verdicts = payload.verdicts || [];
    latestVerdicts = verdicts;
    const missingDeeds = [...new Set(verdicts.filter((v) => v.verdict === 'needs_assets').map((v) => v.deed_uid))];
    if (!missingDeeds.length) return verdicts;
    // plots missing details are read three at a time instead of one after another.
    for (let index = 0; index < missingDeeds.length; index += 3) {
      if (!current()) throw new Error('the account changed');
      const reads = await Promise.allSettled(missingDeeds.slice(index, index + 3).map((deedUid) =>
        fetch(playerQueryAppend(`/api/plots/${encodeURIComponent(deedUid)}/expand`), { method: 'POST', signal: AbortSignal.timeout(20000) })));
      if (!current()) throw new Error('the account changed');
      if (reads.every(read => read.status === 'rejected' || !read.value.ok)) {
        if (verdicts.some(verdict => verdict.verdict !== 'needs_assets')) return verdicts;
        throw new Error('Plot details remain unavailable');
      }
    }
    if (!current()) throw new Error('the account changed');
    await adoptLatestCapture();
  }
  if (latestVerdicts.some(verdict => verdict.verdict !== 'needs_assets')) return latestVerdicts;
  throw Object.assign(new Error('the board kept changing or plot details remain unavailable'), { code: lastTransientCode });
}

// phase 4: the route checks at most 200 plans per request; larger sets go in serial chunks, and the verdicts
// are used only when every chunk was checked against the same capture (else the whole pass is repeated).
async function checkAllPlans(request) {
  for (let pass = 0; pass < 3; pass += 1) {
    const stamp = BOARD?.generated_at;
    const verdicts = [];
    for (let index = 0; index < request.length; index += 200) {
      try { verdicts.push(...await checkPlans(request.slice(index, index + 200))); }
      catch (error) {
        if (BOARD?.generated_at !== stamp) break;
        if (verdicts.length) return verdicts;
        throw error;
      }
    }
    if (BOARD?.generated_at === stamp) return verdicts;
  }
  throw new Error('the board kept changing');
}

async function fetchWorksiteDetailWithRetry(deedUid, isCurrent) {
  for (let attempt = 0; attempt <= WORKSITE_RETRY_DELAYS_MS.length; attempt += 1) {
    if (!isCurrent()) return null;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      const response = await fetch(playerQueryAppend('/api/plots/' + encodeURIComponent(deedUid)), { cache: 'no-store', signal: controller.signal });
      if (response.ok) return await response.json().catch(() => null);
      if (![409, 503].includes(response.status)) return null;
    } catch (error) {
      // Network failures and the per-read timeout are transient during board finishing.
    } finally {
      clearTimeout(timeout);
    }
    if (attempt < WORKSITE_RETRY_DELAYS_MS.length) {
      await new Promise((resolve) => setTimeout(resolve, WORKSITE_RETRY_DELAYS_MS[attempt]));
    }
  }
  return null;
}

// (audit A11): a worksite build that cannot be restored is told once, but its plan is kept (newest 50) so nothing the player staged is destroyed silently.
function archiveWorksitePlan(deedUid, plan, reason) {
  try {
    const key = `ceres:stage-plan-unrestored:v1:${PLANS.account}`;
    const kept = JSON.parse(localStorage.getItem(key) || '[]');
    const list = Array.isArray(kept) ? kept : [];
    list.push({ deed_uid: deedUid, reason, at: new Date().toISOString(), plan: plan ?? null });
    localStorage.setItem(key, JSON.stringify(list.slice(-50)));
  } catch (error) { /* the notice still tells the player */ }
}

async function restoreWorksitePlans(stored, isCurrent) {
  let restored = 0;
  let fulfilled = 0;
  for (const [deedUid, plan] of Object.entries(stored || {})) {
    if (!isCurrent()) return null;
    if (PLANS.pendingWorksites.get(deedUid) !== plan) continue;   // removed or changed on another device meanwhile
    if (CERES_STAGED_WORKSITES.has(deedUid)) { PLANS.pendingWorksites.delete(deedUid); continue; }
    const row = BOARD?.plots?.find((plot) => String(plot.deed_uid) === String(deedUid));
    if (!plan || typeof plan.target !== 'string') {
      PLANS.pendingWorksites.delete(deedUid);
      archiveWorksitePlan(deedUid, plan, 'invalid_plan');
      PLANS.dropped.push({ deed_uid: deedUid, name: 'Worksite build', reason: 'invalid_plan' });
      continue;
    }
    if (!row) {
      PLANS.pendingWorksites.delete(deedUid);
      archiveWorksitePlan(deedUid, plan, 'plot_gone');
      PLANS.dropped.push({ ...plan, deed_uid: deedUid, name: plan.targetLabel || plan.target, reason: 'plot_gone' });
      continue;
    }
    if (plan.kind === 'building') {
      if (!plan.building || !plan.construction || !Number.isInteger(plan.level) || plan.level < 1 || plan.level > 5
          || !Number.isInteger(plan.building.slots_total) || plan.building.slots_total < 1 || plan.building.slots_total > 50
          || plan.construction.bldg_type !== plan.target || plan.construction.target_level !== plan.level) {
        PLANS.pendingWorksites.delete(deedUid);
        archiveWorksitePlan(deedUid, plan, 'invalid_plan');
        PLANS.dropped.push({ ...plan, deed_uid: deedUid, name: plan.targetLabel || plan.target, reason: 'invalid_plan' });
        continue;
      }
      CERES_STAGED_WORKSITES.set(deedUid, { ...plan, targetLabel: buildingLevelLabel(plan.building.name || plan.target, plan.level), stagedAt: Date.parse(plan.created_at) || Date.now() });
      PLANS.pendingWorksites.delete(deedUid);
      restored += 1;
      continue;
    }
    // Lean board rows omit swap targets; only a successful full read can invalidate a saved build.
    const detail = await fetchWorksiteDetailWithRetry(deedUid, isCurrent);
    if (!isCurrent()) return null;
    if (PLANS.pendingWorksites.get(deedUid) !== plan) continue;
    if (CERES_STAGED_WORKSITES.has(deedUid)) { PLANS.pendingWorksites.delete(deedUid); continue; }
    if (!detail || String(detail.deed_uid) !== String(deedUid)) continue;
    const projectType = String(detail.worksite_facts?.project_type || '');
    const expectedConstruction = 'worksite_' + plan.target + '_construction';
    const pendingTarget = String(detail.pending_change?.to || detail.pending_change?.target || '').toLowerCase();
    if (projectType === expectedConstruction || pendingTarget === String(plan.target).toLowerCase()) {
      PLANS.pendingWorksites.delete(deedUid);
      fulfilled += 1;
      continue;
    }
    if (detail.pending_change?.building) { // a building started meanwhile: this worksite can no longer be built
      PLANS.pendingWorksites.delete(deedUid);
      archiveWorksitePlan(deedUid, plan, 'worksite_unavailable');
      PLANS.dropped.push({ ...plan, deed_uid: deedUid, name: plan.targetLabel || plan.target, reason: 'worksite_unavailable' });
      continue;
    }
    if (!Array.isArray(detail.swap_targets)) continue;
    const tile = detail.swap_targets.find((candidate) => candidate.target === plan.target);
    PLANS.pendingWorksites.delete(deedUid);
    if (tile?.is_current) { fulfilled += 1; continue; }
    if (!tile || projectType.endsWith('_construction') || (!!plan.firstClear !== !!tile.first_clear)) {
      archiveWorksitePlan(deedUid, plan, 'worksite_unavailable');
      PLANS.dropped.push({ ...plan, deed_uid: deedUid, name: plan.targetLabel || plan.target, reason: 'worksite_unavailable' });
      continue;
    }
    CERES_STAGED_WORKSITES.set(deedUid, {
      target: plan.target,
      targetLabel: tile.worksite_name || plan.targetLabel || plan.target,
      timeCrystals: tile.first_clear ? 0 : (plan.timeCrystals === 50 ? 50 : 0),
      firstClear: !!tile.first_clear,
      blockedReason: null,
      stagedAt: Date.parse(plan.created_at) || Date.now(),
      created_at: plan.created_at || new Date().toISOString(),
    });
    restored += 1;
  }
  return { restored, fulfilled };
}

// Plan §F.3: runs after the table is revealed, so it never delays first paint.
export async function restoreStagePlans() {
  const account = currentPlanAccount();
  // Account sync can finish before the board loads. Only a complete capture can prove a plot is gone.
  if (!hasValidationBoard(account)) return;
  closePlanStore();
  const restoreId = restoreSerial;
  // Quiet board refreshes preserve this account's plan session; explicit reload/switch closes it.
  const isCurrent = () => restoreId === restoreSerial && currentPlanAccount() === account;
  Object.assign(PLANS, { account, restoreId, dropped: [], known: new Map(), pending: new Map(), pendingWorksites: new Map(), chains: {}, restored: false });
  // Without the login, or before the production server has answered, there is nothing to show: `followStoredChanges` calls again when there is.
  if (!changesReady(account)) { PLANS.ready = true; renderCheckoutSurface(); return; }
  PLANS.restored = true;
  const stored = storedChanges(account);
  const inStage = new Set(CERES_STAGE.map(planKey)); // the in-flight store wins (restoreInFlightRecords ran first)
  for (const [id, data] of stored) {
    PLANS.known.set(id, intentOf(id, data));
    const key = id.slice(2);
    if (id[0] === 'c') PLANS.chains[key] = migrateChainNumbers(data);
    else if (id[0] === 'b') PLANS.pendingWorksites.set(key, data);
    else if (!inStage.has(key)) PLANS.pending.set(key, data);
  }
  // A03: never render malformed records, or overwrite their unresolved evidence.
  if (Object.values(PLANS.chains).some((plan) => !validChainPlan(plan))) {
    PLANS.chains = Object.fromEntries(Object.entries(PLANS.chains).filter(([, plan]) => validChainPlan(plan)));
    PLANS.open = false; PLANS.ready = false; stageToast('A saved upgrade plan is malformed. Signing is held until it can be recovered.', true); return;
  }
  await verifyPendingStagePlans(isCurrent);
}

async function verifyPendingStagePlans(isCurrent) {
  if (!isCurrent() || savedCheckRunning) return;
  const pendingDeeds = new Set([...PLANS.pendingWorksites.keys(), ...[...PLANS.pending.values()].map(plan => plan.deed_uid)]);
  const wasReady = PLANS.ready;
  const pendingBefore = pendingStagePlanCount();
  savedCheckRunning = true;
  try {
    renderCheckoutSurface();
    pendingDeeds.forEach(deedUid => updateMountedRow(deedUid));
    if (savedCheckNeedsCollection && !savedCheckRefreshedCollection && savedCheckAttempts >= 2) {
      savedCheckRefreshedCollection = true;
      try { await loadBoard({ quiet: true }); } catch (error) { /* the next check still keeps the saved intent */ }
    }
    if (isCurrent() && hasValidationBoard(PLANS.account)) await applyPendingStageChecks(isCurrent, wasReady);
  } finally {
    if (isCurrent()) {
      savedCheckRunning = false;
      if (pendingStagePlanCount() < pendingBefore) savedCheckAttempts = 0;
      scheduleSavedCheck();
      pendingDeeds.forEach(deedUid => updateMountedRow(deedUid));
      renderCheckoutSurface();
      queueMicrotask(followStoredChanges);
    }
  }
}

async function applyPendingStageChecks(isCurrent, wasReady) {
  const worksiteResult = await restoreWorksitePlans(Object.fromEntries(PLANS.pendingWorksites), isCurrent);
  if (!worksiteResult || !isCurrent()) return;
  const restoredWorksites = worksiteResult.restored;
  let fulfilled = worksiteResult.fulfilled;
  if (restoredWorksites) [...CERES_STAGED_WORKSITES.keys()].forEach((deedUid) => updateMountedRow(deedUid));
  PLANS.open = true; // the next write equals the store plus anything staged since, so nothing is lost
  if (!PLANS.pending.size) {
    PLANS.ready = true;
    if (!wasReady || restoredWorksites) window.dispatchEvent(new CustomEvent('ceres:chain-plans-restored'));
    persistStagePlans();
    renderCheckoutSurface();
    if (PLANS.dropped.length) stageToast(PLANS.dropped.map((item) => noticeMessage(catalogNotice('stage_plan_dropped', { name: item.name || 'A plan', reason: dropReasonText(item.reason) }))).join(' '), true);
    else if (fulfilled) stageToast(`${fulfilled} staged change${fulfilled === 1 ? ' was' : 's were'} already done — removed`);
    return;
  }
  // the expected card does not exist in the collection yet. Restore its kept
  // placement locally with the same blocked cooldown; never ask the card-existence check.
  // staged in one batch; each touched plot is then refreshed once.
  const plannedDeeds = new Set();
  batchCheckoutRenders(() => {
    for (const [key, plan] of PLANS.pending) {
      if (plan.action === 'unstake' || !plan.asset?.planned || !plan.chain_id) continue;
      const chain = PLANS.chains[plan.chain_id];
      if (!chain || chain.state === 'cancelled') { PLANS.pending.delete(key); continue; }
      stageFromPlan(plan, { verdict: 'ok', cooldown: { ready: false, state: 'planned', ready_at: null, reason: 'after the combine' } });
      PLANS.pending.delete(key);
      plannedDeeds.add(plan.deed_uid);
    }
  });
  if (plannedDeeds.size) {
    const plotsByDeed = new Map((BOARD?.plots || []).map((row) => [row.deed_uid, row]));
    for (const deedUid of plannedDeeds) {
      const row = plotsByDeed.get(deedUid);
      if (row) { applyStageToRow(row, { force: true }); updateMountedRow(deedUid); }
    }
  }
  const asked = new Map(PLANS.pending);
  const request = [...PLANS.pending.entries()].map(([planId, plan]) => ({
    key: planId, deed_uid: plan.deed_uid, group_id: plan.group_id, slot_index: plan.slot_index,
    action: plan.action, asset_ref: plan.asset_ref, evict_asset_ref: plan.evict_asset_ref || null,
  }));
  let verdicts;
  try {
    verdicts = await checkAllPlans(request);
    if (isCurrent()) savedCheckNeedsCollection = false;
  } catch (error) {
    if (isCurrent()) savedCheckNeedsCollection = error.code === 'collection_incomplete';
    verdicts = []; // The saved intents stay in the store and the background check retries them.
  }
  if (!isCurrent() || !PLANS.open) return; // the player changed meanwhile
  let restored = restoredWorksites;
  const invalid = [];
  const touched = new Set();
  // every verdict is applied first, in one batch; the Changes surface renders once afterwards (below).
  batchCheckoutRenders(() => verdicts.forEach((liveVerdict) => {
    const plan = PLANS.pending.get(liveVerdict.key);
    if (!plan || plan !== asked.get(liveVerdict.key)) return;   // removed or changed on another device meanwhile
    const verdict = keptPlanVerdict(plan, liveVerdict);
    if (!['ok', 'done', 'drop'].includes(verdict.verdict)) return;
    if (CERES_STAGE.some(entry => planKey(entry) === liveVerdict.key)) {
      PLANS.pending.delete(liveVerdict.key);
      return;
    }
    if (keptPlanIsFulfilled(plan, verdict)) { PLANS.pending.delete(liveVerdict.key); fulfilled += 1; return; }
    if (verdict.verdict === 'ok') {
      if (verdict.action === 'stake' && plan.action === 'replace') { plan.action = 'stake'; plan.evict_asset_ref = null; } // healed
    }
    if (!stageFromPlan(plan, verdict)) return;
    PLANS.pending.delete(liveVerdict.key);
    if (verdict.verdict === 'drop') invalid.push(plan);
    restored += 1;
    touched.add(plan.deed_uid);
  }));
  PLANS.ready = true;
  if (!wasReady || restored) window.dispatchEvent(new CustomEvent('ceres:chain-plans-restored'));
  persistStagePlans();
  renderCheckoutSurface();
  if (invalid.length) {
    stageToast(`${invalid.length} kept plan ${invalid.length === 1 ? 'is' : 'are'} no longer valid. Open Changes to review and Undo ${invalid.length === 1 ? 'it' : 'them'}.`, true);
  } else if (fulfilled) {
    stageToast(`${fulfilled} staged change${fulfilled === 1 ? ' was' : 's were'} already done — removed`);
  }
  // the changes are ready and listed first
  // each removal's live price fills in afterwards, so the button never drops its count while prices load.
  // each touched plot is refreshed once. The Changes surface re-renders when a price lands (prices fill in
  // one by one), and plot refreshes without a price share ONE render at the end, not one per plot. Stage and board
  // are re-read per plot: the maintainer may stage or undo, and a newer capture may arrive, while a price is awaited.
  let unrendered = false;
  for (const deedUid of touched) {
    if (!isCurrent()) return;
    const entries = CERES_STAGE.filter((entry) => entry.deed_uid === deedUid && !entry.txId && !entry._plan_invalid_reason);
    const row = BOARD?.plots.find((plot) => plot.deed_uid === deedUid);
    let priced = false;
    if (row && entries.length && entries.every((entry) => entry.action === 'unstake')) {
      try { applyRemovalImpactToStage(deedUid, await removalImpact(row, entries.map((entry) => String(entry.asset_ref)))); priced = true; } catch (error) { /* priced on the next change */ }
    }
    if (!isCurrent()) return;
    if (row && EXPANDED_DATA_LOADED.has(deedUid)) { applyStageToRow(row, { force: true }); updateMountedRow(deedUid); unrendered = true; }
    if (priced) { renderCheckoutSurface(); unrendered = false; }
  }
  if (unrendered) renderCheckoutSurface();
  persistStagePlans();
}

// the kept-plan document is the only maintainer of upgrade plans.
export function chainPlans() { return PLANS.chains; }
export function activeChainPlans() {
  if (PLANS.account !== String(CURRENT_PLAYER || BOARD?.player || '').toLowerCase()) return [];
  return Object.entries(PLANS.chains).filter(([, plan]) => !['cancelled', 'done'].includes(plan.state) || plan.inputs.some((input) => input.left_out_choice === 'put_back' && !input.return_staged_at));
}
// A16: wallet evidence belongs to the captured account and nonce, not the UI.
export async function completeChainAttempt(account, id, nonce, txId) {
  const plan = PLANS.account === account && PLANS.chains[id];
  if (txId && plan?.combine?.nonce === nonce) plan.combine = { ...plan.combine, tx_id: txId };
}

export function saveChain(id, plan, { refresh = false } = {}) {
  if (!PLANS.open || !PLANS.ready || PLANS.account !== currentPlanAccount()) throw new Error('Wait for the saved plans to finish loading.');
  if (!PLANS.chains[id] && activeChainPlans().length >= 50) throw new Error('Keep at most 50 active upgrade plans.');
  PLANS.chains[id] = { ...plan, ...deriveChain(plan), updated_at: refresh ? plan.updated_at : new Date().toISOString() };
  return persistStagePlans();
}
export function recordChainUnstake(entry, phase, txId, at = new Date().toISOString()) {
  const plan = PLANS.chains[entry.chain_id];
  if (plan?.state === 'combined' && entry.action !== 'unstake' && phase === 'confirmed' && entry.asset_ref === plan.result?.uid) {
    saveChain(entry.chain_id, { ...plan, state: 'done' });
    return;
  }
  const input = plan?.inputs.find((item) => item.uid === entry.chain_input_uid);
  if (!input) return;
  if (phase === 'refused') {
    input.problem = { code: 'unstake_refused', at, detail: entry.refusal_reason || null };
    input.refused_unstake_tx_id = txId;
    if (input.left_out_choice === 'put_back') input.return_staged_at = at;
    input.unstake = null;
    input.ready_at = null;
  } else {
    input.unstake = { ...input.unstake, tx_id: txId, signed_at: (input.unstake?.tx_id === txId ? input.unstake.signed_at : null) || entry.broadcast_at || at,
      confirmed_at: phase === 'confirmed' ? at : input.unstake?.tx_id === txId ? input.unstake.confirmed_at || null : null };
    input.problem = null;
  }
  input.updated_at = at;
  Object.assign(plan, deriveChain(plan), { updated_at: at });
  persistStagePlans();
}
export function leaveChainUnstake(entry) {
  const plan = PLANS.chains[entry.chain_id];
  const input = plan?.inputs.find((item) => item.uid === entry.chain_input_uid);
  if (!input || input.unstake?.tx_id) return;
  input.status = 'left_out';
  input.updated_at = new Date().toISOString();
  Object.assign(plan, deriveChain(plan), { updated_at: input.updated_at });
  window.dispatchEvent(new CustomEvent('ceres:chain-input-left-out', { detail: { id: entry.chain_id } }));
}
