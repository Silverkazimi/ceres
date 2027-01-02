import { BOARD, playerQueryAppend } from './board.js';
import { AWAY_TEXT, canonical, changesOf, changesReady, editChanges, heldText, keepChange, onChanges, signingOf, stagingBlocked } from './changes-store.js';
import { onBalancesChanged } from './balances-bus.js';
import { esc, formatPlotLabel, humanizeInstant, num, regionLabel } from './format.js';
import { BLUEPRINT_SYMBOL, buildingItemLabel } from './building-preview.js';
import { allotStagedOrders } from './staged-order-limits.js';
import { fmtDuration, serverNowMs, subscribeTick, workOrderIconHtml } from './harvest-state.js';
import { territoryCellHtml } from './icons.js';
import { nameTheSigner, signingRunHtml, transactionLinkHtml } from './signing-run.js';
import { stepScreenStyles } from './step-screen.js';
import { tipAttrs } from './tooltip.js';
import { S } from './state.js';
import { mayStage } from './staging-login.js';
import { walletClockHtml, walletControlsHtml, walletKind, walletName } from './wallet.js';
import { plaque, WALLET_TABS } from './wallet-resources.js';
import { workOrderProgress } from './work-order-queue.js';

const EMPTY = () => ({ goals: [], drafts: [], last: {} });
let currentPlan = null;
let changesSigning = null;
let loadingOrderFunding = false;
let lastFundingRefresh = 0;
const FUNDING_REFRESH_MS = 30_000;
const READY_REFRESH_MS = 120_000;   // a possible order is read again too: the stock may have been used elsewhere
const SIGN_CHECK_MS = 3_000;       // Sign trusts a check for this long
let stopOrderPlanTick;
const orderReadiness = new Map();
const goalReadiness = new Map();

function clearMaterialChecks(account) {
  const { goals, drafts } = readOrderPlans(account);
  for (const goal of goals) goalReadiness.delete(`${account}:${goal.id}`);
  for (const draft of drafts) if (!draft.submission) orderReadiness.delete(`${account}:${draft.id}`);   // a sent order is not read again, its costs still count
}

onBalancesChanged(() => {
  const account = BOARD?.player;
  if (!account || !S.CERES_CHECKOUT_OPEN) return;
  clearMaterialChecks(account);
  lastFundingRefresh = 0;
  loadMissingOrderFunding(account);
}, { player: () => BOARD?.player });

// Orders and material plans are saved on the production server (changes-store.js). What belongs to a signature that is under way, and timings that every page works out
// for itself, stay in this page. `last` is only the form's memory of the last order per building.
const lastKey = account => `ceres:order-last:v1:${account}`;
const pageFacts = new Map();   // account:id -> { submission, materialTiming }
const PAGE_ONLY = ['submission', 'materialTiming'];
export function readOrderPlans(account = BOARD?.player) {
  if (!account) return EMPTY();
  const list = kind => changesOf(kind, account).filter(({ key }) => !pageFacts.get(`${account}:${key}`)?.gone).map(({ key, data, hold }) => ({ ...data, ...pageFacts.get(`${account}:${key}`), id: key, ...(hold ? { hold } : {}) }));
  let last = {};
  try { last = JSON.parse(localStorage.getItem(lastKey(account))) || {}; } catch { /* only a convenience */ }
  return { goals: list('g'), drafts: list('o'), last };
}

let blueprintsSeen = '';
onChanges(() => {   // another device staged, changed or removed an order
  const plots = blueprintEntries(readOrderPlans()).map(({ entry }) => `${entry.deedUid} ${entry.body.symbol}`).sort();
  window.dispatchEvent(new CustomEvent('ceres:order-plans-changed'));
  const now = plots.join('\n');
  if (now === blueprintsSeen) return;
  const deeds = [...new Set([...plots, ...blueprintsSeen.split('\n').filter(Boolean)].map(item => item.split(' ')[0]))];
  blueprintsSeen = now;
  window.dispatchEvent(new CustomEvent('ceres:plot-blueprints-changed', { detail: deeds }));
});

function blueprintEntries(saved) {
  return [
    ...saved.goals.filter(entry => entry.kind === 'order').map(entry => ({ entry, group: 'goals' })),
    ...saved.drafts.filter(entry => !entry.submission).map(entry => ({ entry, group: 'drafts' })),
  ].filter(({ entry }) => BLUEPRINT_SYMBOL.test(entry.body?.symbol || ''));
}

const savedPart = ({ id, hold, ...entry }) => Object.fromEntries(Object.entries(entry).filter(([name, value]) => !PAGE_ONLY.includes(name) && value !== undefined));
function updatePlans(account, edit) {
  if (!account) throw new Error('Order plan storage is unavailable.');
  const saved = readOrderPlans(account);
  const before = new Map([['g', saved.goals], ['o', saved.drafts]].flatMap(([kind, list]) => list.map(entry => [`${kind}:${entry.id}`, canonical(savedPart(entry))])));
  const lastBefore = JSON.stringify(saved.last);
  const oldBlueprintPlots = blueprintEntries(saved).map(({ entry }) => entry.deedUid);
  edit(saved);
  const edits = [], after = new Map();
  for (const [kind, list] of [['g', saved.goals], ['o', saved.drafts]]) for (const entry of list) after.set(`${kind}:${entry.id}`, entry);
  for (const [id, entry] of after) if (before.get(id) !== canonical(savedPart(entry))) edits.push({ id, data: savedPart(entry) });
  for (const id of before.keys()) if (!after.has(id)) edits.push({ id, data: null });
  // What this page has signed is taken out by the production server itself when it is proven, so that never fails here. Everything else must be saved now.
  const blocked = edits.some(({ id, data }) => data !== null || !signingOf(id)?.mine) && stagingBlocked(account);
  if (blocked === 'login') mayStage();
  if (blocked) throw new Error(blocked === 'away' ? AWAY_TEXT : 'Log in first.');
  for (const entry of after.values()) {
    const facts = Object.fromEntries(PAGE_ONLY.filter(name => entry[name] !== undefined).map(name => [name, entry[name]]));
    if (Object.keys(facts).length) pageFacts.set(`${account}:${entry.id}`, facts); else pageFacts.delete(`${account}:${entry.id}`);
  }
  for (const { id, data } of edits) if (data === null) pageFacts.set(`${account}:${id.slice(2)}`, { gone: true });
  const done = !edits.length ? Promise.resolve(true) : editChanges(account, edits);
  done.then(ok => {
    if (ok) {
      // Taken off this page as signed, but it was not sent after all: it is still staged.
      const back = edits.filter(({ id, data }) => data === null && changesOf(id[0], account).some(item => item.id === id));
      for (const { id } of back) pageFacts.delete(`${account}:${id.slice(2)}`);
      if (back.length) window.dispatchEvent(new CustomEvent('ceres:order-plans-changed'));
      return;
    }
    for (const { id, data } of edits) if (data === null && !signingOf(id)?.mine) pageFacts.delete(`${account}:${id.slice(2)}`);
    window.dispatchEvent(new CustomEvent('ceres:order-plans-changed'));
  });
  if (JSON.stringify(saved.last) !== lastBefore) { try { localStorage.setItem(lastKey(account), JSON.stringify(saved.last)); } catch { /* only a convenience */ } }
  window.dispatchEvent(new CustomEvent('ceres:order-plans-changed'));
  const plots = [...new Set([...oldBlueprintPlots, ...blueprintEntries(saved).map(({ entry }) => entry.deedUid)])];
  if (plots.length && BOARD?.player === account) {
    window.dispatchEvent(new CustomEvent('ceres:plot-blueprints-changed', { detail: plots }));
  }
  return done;
}

export function stagedBlueprintOrder(row) {
  const match = blueprintEntries(readOrderPlans()).reverse().find(({ entry }) => entry.deedUid === row.deed_uid);
  if (!match) return null;
  const { entry, group } = match;
  const symbol = entry.body.symbol;
  const [, , level] = BLUEPRINT_SYMBOL.exec(symbol);
  const title = buildingItemLabel(symbol);
  const name = title.replace(/ (?:I{1,3}|IV|V)$/, '');
  return { building: { name, level: Number(level) }, label: title, group, id: entry.id };
}

export function saveOrderPlan(group, entry, account = BOARD?.player) {
  const id = crypto.randomUUID();
  const saved = updatePlans(account, plans => { plans[group].push({ ...entry, id }); });
  return { ...entry, id, saved };   // `saved` resolves false when the production server did not take it
}

/* * Puts the changed terms in the place of a staged order. Its own checks start over. */
export function replaceStagedOrder(id, entry, account = BOARD?.player) {
  updatePlans(account, saved => {
    const index = saved.drafts.findIndex(draft => draft.id === id && !draft.submission);
    if (index < 0) throw new Error('This order is no longer staged.');
    const { minNet, materialTiming, ...kept } = saved.drafts[index];
    saved.drafts[index] = { ...kept, ...entry, id };
  });
  orderReadiness.delete(`${account}:${id}`);
}

function belongsToMaterialPlan(draft, goal) {
  if (draft.goalId) return draft.goalId === goal.id;
  try { return JSON.parse(draft.signature)?.[0] === goal.id; } catch (_) { return false; }
}

function matchStagedSteps(steps, staged) {
  const identity = (deed, body) => JSON.stringify([deed, Object.entries(body || {}).sort(([a], [b]) => a.localeCompare(b))]);
  const unmatched = staged.map(draft => ({ draft, key: identity(draft.deedUid, draft.body) }));
  const matched = new Map();
  for (const step of steps) {
    if (step.kind !== 'order') continue;
    const key = identity(step.deed_uid, step.body);
    const index = unmatched.findIndex(item => item.key === key);
    if (index < 0) continue;
    matched.set(step.index, unmatched.splice(index, 1)[0].draft);
  }
  return { matched, hasUnmatched: unmatched.length > 0 };
}

function materialTiming(state, step = null) {
  const dependencies = step ? step.input_steps?.map(index => state.steps[index]).filter(Boolean) : state.steps;
  if (!dependencies?.length) return null;
  const prerequisiteOrders = dependencies.filter(item => item.kind === 'order');
  const arrivals = dependencies.filter(item => item.kind === 'claim').flatMap(item =>
    (item.arrivals || []).map(arrival => ({ ...arrival, symbol: item.symbol, region: item.source })));
  const requirements = (step ? step.requirements : state.data.requirements)?.map(requirement => {
    const balance = !step && state.data.funding?.find(item => item.symbol === requirement.symbol);
    return balance?.available == null ? requirement : { ...requirement, available: balance.available };
  });
  const nextOrderInputs = prerequisiteOrders
    .filter(item => !item.queue_full && !item.input_steps?.some(index => state.steps[index]?.kind === 'order'))
    .map(item => item.ready ? 0 : item.inputs_ready_seconds)
    .filter(seconds => Number.isFinite(seconds) && seconds >= 0);
  return {
    checkedAt: state.estimatedAt,
    inputs: step ? step.inputs_ready_seconds ?? null : state.data.eta_seconds,
    needsProduction: prerequisiteOrders.length > 0,
    nextOrderInputs: nextOrderInputs.length ? Math.min(...nextOrderInputs) : null,
    arrivals,
    region: step?.body?.source_region_uid || state.data.region,
    requirements,
  };
}

function saveMaterialPlan(account, goal, state, selected, { refresh = false } = {}) {
  let added = 0;
  const { steps } = state;
  if (refresh && !readOrderPlans(account).goals.some(item => item.id === goal.id)) return added;
  updatePlans(account, saved => {
    const staged = saved.drafts.filter(draft => belongsToMaterialPlan(draft, goal));
    const { matched, hasUnmatched } = matchStagedSteps(steps, staged);
    const index = saved.goals.findIndex(item => item.id === goal.id);
    if (refresh && (index < 0 || saved.goals[index].strategy !== goal.strategy)) return;
    if (!refresh && staged.length && (hasUnmatched || (saved.goals[index]?.strategy || 'single') !== goal.strategy)) return;
    const tracked = { ...goal, materialTiming: materialTiming(state) };
    if (index < 0) saved.goals.push(tracked);
    else saved.goals[index] = tracked;
    if (refresh) for (const draft of staged) draft.materialTiming = null;
    for (const step of steps) {
      const draft = matched.get(step.index);
      if (draft) draft.materialTiming = materialTiming(state, step);
    }
    for (const step of selected) {
      if (matched.has(step.index)) continue;
      saved.drafts.push({ id: crypto.randomUUID(), goalId: goal.id, deedUid: step.deed_uid, body: step.body,
        label: `${num(step.body.qty, BLUEPRINT_SYMBOL.test(step.body.symbol) ? 3 : 0)} ${buildingItemLabel(step.body.symbol)}`, materialTiming: materialTiming(state, step) });
      added += 1;
    }
  });
  return added;
}

export function removeOrderPlan(group, id, account = BOARD?.player) {
  updatePlans(account, saved => { saved[group] = saved[group].filter(entry => entry.id !== id); });
  (group === 'drafts' ? orderReadiness : goalReadiness).delete(`${account}:${id}`);
}

/* * What this page noted about the signing of a staged order. Known without a login too: the login can end while the wallet is open. */
export const stagedOrderSubmission = (account, id) => pageFacts.get(`${account}:${id}`)?.submission;
export function updateStagedOrderSubmission(account, id, submission) {
  // The list is not here now, or the other device took the order away: the note about the signature is this page's own.
  if (!changesReady(account) || !submission && !readOrderPlans(account).drafts.some(entry => entry.id === id)) {
    const { submission: _old, ...facts } = pageFacts.get(`${account}:${id}`) || {};
    if (submission) facts.submission = submission;
    if (Object.keys(facts).length) pageFacts.set(`${account}:${id}`, facts); else pageFacts.delete(`${account}:${id}`);
    window.dispatchEvent(new CustomEvent('ceres:order-plans-changed'));
    return;
  }
  updatePlans(account, plans => {
    const draft = plans.drafts.find(entry => entry.id === id);
    if (!draft) throw new Error('The staged order was removed.');
    delete draft.unanswered;
    if (submission) draft.submission = submission;
    else delete draft.submission;
  });
}

export function rememberWorkOrder(account, deedUid, body, draftId) {
  updatePlans(account, saved => {
    saved.last[deedUid] = body;
    if (draftId) saved.drafts = saved.drafts.filter(entry => entry.id !== draftId);
  });
  if (draftId) orderReadiness.delete(`${account}:${draftId}`);
}

// Each building keeps what its own order form was set to: { symbol, qty, net, source, dest }. `net` says what `qty` means, so a
// size typed before tax never comes back as the amount after it. Time Crystals are spent once and are never filled in again.
const formKey = account => `ceres:order-form:v1:${account}`;
function readOrderForms(account) {
  try { return JSON.parse(localStorage.getItem(formKey(account))) || {}; } catch { return {}; }
}
export function buildingOrderForm(deedUid, account = BOARD?.player) {
  const form = account && readOrderForms(account)[deedUid];
  return form && typeof form.symbol === 'string' && form.qty > 0 && form.qty <= 100000 ? form : null;
}
export function rememberBuildingOrderForm(deedUid, { symbol, qty, net, source, dest }, account = BOARD?.player) {
  if (!account || !symbol || !(qty > 0 && qty <= 100000)) return;
  try { localStorage.setItem(formKey(account), JSON.stringify({ ...readOrderForms(account), [deedUid]: { symbol, qty, net: Boolean(net), source, dest } })); } catch { /* only a convenience */ }
}

// The last amount of the New work order screen, always as the minimum that arrives. v1 also held sizes before tax.
const orderQuantityKey = account => `ceres.order-quantity.v2:${account}`;

export function lastWorkOrderQuantity(account = BOARD?.player) {
  try {
    const quantity = account && Number(localStorage.getItem(orderQuantityKey(account)));
    return Number.isFinite(quantity) && quantity > 0 && quantity <= 100000 ? quantity : 1;
  } catch {
    return 1;
  }
}

export function rememberWorkOrderQuantity(quantity, account = BOARD?.player) {
  if (!account || !Number.isFinite(quantity) || quantity <= 0 || quantity > 100000) return;
  try { localStorage.setItem(orderQuantityKey(account), String(quantity)); } catch {}
}

function action(name, id, label, { primary = false, disabled = false, density = 'comfortable', destructive = false, accessibleLabel = '', icon = false } = {}) {
  return `<button type="button" class="ceres-btn ceres-btn--${primary ? 'primary' : 'secondary'}"
    data-control-density="${density}"${destructive ? ' data-control-case="destructive"' : ''}${icon ? ' data-control-mode="icon"' : ''}${accessibleLabel ? ` aria-label="${esc(accessibleLabel)}" title="${esc(accessibleLabel)}"` : ''} ${name}="${esc(id)}"${disabled ? ' disabled' : ''}>${esc(label)}</button>`;
}

export function stagedWorkOrderRoute(body, plot) {
  const source = body?.source_region_uid || plot?.region;
  const destination = body?.dest_region_uid || plot?.region;
  if (!source || !destination) return '';
  if (BLUEPRINT_SYMBOL.test(body?.symbol || '')) return `Inputs from ${regionLabel(source)} · Output to blueprint balance`;
  return source === destination ? `Inputs and output in ${regionLabel(source)}`
    : `Inputs from ${regionLabel(source)} · Output to ${regionLabel(destination)}`;
}

async function fetchMaterialPlan(goal, signal) {
  const response = await fetch(playerQueryAppend(`/api/plots/${encodeURIComponent(goal.deedUid)}/work-order-plan`), {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kind: goal.kind, body: goal.body }), signal,
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'The material estimate is unavailable.');
  return data;
}

function orderStatusTip(status, requirements, route, detail) {
  const items = [];
  for (const item of requirements || []) {
    const remaining = item.required - item.covered - item.producing - item.queued - item.claimable;
    const parts = [[item.covered, 'covered'], [item.producing, 'in production'], [item.queued, 'queued'],
      [item.claimable, 'ready to claim'], [item.unknown ? 0 : remaining, 'missing']];
    const effect = [`${num(item.required, 3)} required`];
    if (item.available != null) effect.push(`${num(item.available, 3)} available`);
    for (const [amount, label] of parts) if (amount > 1e-8) effect.push(`${num(amount, 3)} ${label}`);
    if (item.unknown) effect.push('Balance unavailable');
    items.push({ name: buildingItemLabel(item.symbol), effect: effect.join(' · ') });
  }
  if (route) items.push({ name: '', effect: route });
  if (detail) items.push({ name: '', effect: detail });
  return items.length ? ` tabindex="0"${tipAttrs({ title: status, items })}` : '';
}

function planHeading(entry) {
  const symbol = entry.body?.symbol;
  if (entry.kind !== 'order' || !BLUEPRINT_SYMBOL.test(symbol || '')) return { title: entry.label };
  const qty = Number.isFinite(entry.expectedNet) ? num(entry.expectedNet, 3) : /^(\S+) .* on claim$/.exec(entry.label)?.[1];
  return { title: buildingItemLabel(symbol), subtitle: qty ? `${qty} blueprints on claim` : '' };
}

const stagedRegion = draft => draft.body?.source_region_uid || BOARD?.plots.find(plot => plot.deed_uid === draft.deedUid)?.region;

// Every unsigned order that was checked, counted together: which ones have no slot or no resources left?
// `only`: the orders of one signing run. A staged order outside the run takes nothing away from them.
function stagedAllotment(account = BOARD?.player, only = null) {
  const { drafts } = readOrderPlans(account);
  const elsewhere = draft => !draft.submission && Boolean(heldText(`o:${draft.id}`));   // another device or tab may be signing it
  const waiting = drafts.filter(draft => !draft.submission && !draft.hold && !elsewhere(draft) && (!only || only.has(draft.id)));
  const read = draft => ({ draft, check: orderReadiness.get(`${account}:${draft.id}`) });
  // A balance or queue that could not be read says nothing: that order counts as not checked.
  const checked = waiting.map(read).filter(({ check }) => check?.slots && !(check.funding || []).some(item => item.available == null));
  const entry = ({ draft, check }, sent = false) => ({ id: draft.id, deed: draft.deedUid, region: stagedRegion(draft), sent,
    ...(sent ? {} : check.slots), needs: check?.funding || [], checkedAt: check?.fundedAt });
  // An order that was sent and has no answer yet keeps its slot and its resources; so does one that another device may be signing.
  return { waiting, checked, paused: drafts.filter(draft => draft.hold || elsewhere(draft)).length,
    ...allotStagedOrders([...drafts.filter(draft => draft.submission || elsewhere(draft)).map(read).map(item => entry(item, true)), ...checked.map(item => entry(item))]) };
}

/* * Staged orders that cannot be signed here now: another device or an open phone request holds them, or they wait for Keep or Remove. */
export const pausedOrderCount = () => stagedAllotment().paused;
// The staged orders Sign may ask the wallet for. An order that was not checked yet is checked right before it is signed.
export function signableStagedOrders(account = BOARD?.player) {
  const { waiting, blocked } = stagedAllotment(account);
  return waiting.filter(draft => !blocked.has(draft.id));
}

function stagedTotalsHtml({ waiting, checked, blocked, totals, paused }) {
  if (!checked.length) return '';
  const reasons = [...blocked.values()].map(item => item.reason);
  const slot = reasons.filter(reason => reason === 'slot').length, short = reasons.length - slot;
  const missing = totals.filter(item => item.available != null && item.available < item.required - 1e-8);
  const open = waiting.length - checked.length;
  const orders = number => `${number} ${number === 1 ? 'order' : 'orders'}`;
  const lines = [slot && `${orders(slot)}: no free queue slot.`, short && `${orders(short)}: not enough resources left.`, open && `${orders(open)} not checked yet.`, paused && `${orders(paused)} waiting, see below.`].filter(Boolean);
  return `<div class="ch-order-totals" data-order-totals data-tone="${reasons.length ? 'warn' : open ? 'wait' : 'good'}" role="status">
    <strong>${checked.length - reasons.length} of ${orders(waiting.length)} can be signed now</strong>
    ${lines.length ? `<span>${lines.map(esc).join(' ')}</span>` : ''}
    ${missing.length ? `<ul>${missing.map(item => `<li>All together need ${num(item.required, 3)} ${esc(buildingItemLabel(item.symbol))}${item.region ? ` in ${esc(regionLabel(item.region))}` : ''}. You have ${num(item.available, 3)}.</li>`).join('')}</ul>` : ''}</div>`;
}

export function orderPlansHtml(plotsById, plotBadgeHtml) {
  const { goals, drafts } = readOrderPlans();
  if (!goals.length && !drafts.length) return '';
  if (S.CERES_CHECKOUT_OPEN) watchOrderPlanTimers();
  const signing = changesSigning?.account === BOARD?.player ? changesSigning : null;
  const allotment = stagedAllotment();
  const card = (entry, isPlan) => {
    const plot = plotsById.get(entry.deedUid);
    const symbol = entry.body?.symbol;
    const group = isPlan ? 'goals' : 'drafts';
    const pending = !isPlan && Boolean(entry.submission);
    const held = isPlan ? '' : heldText(`o:${entry.id}`);
    const paused = Boolean(held) && ['paused', 'overdue'].includes(signingOf(`o:${entry.id}`)?.state);   // the player may take it off the list and not wait (maintainer, 28 Dec 2026)
    const active = !isPlan && signing?.busy && signing.activeId === entry.id;
    const readiness = (isPlan ? goalReadiness : orderReadiness).get(`${BOARD?.player}:${entry.id}`);
    const goalReady = isPlan && entry.kind === 'order' && readiness?.waiting === false && !readiness?.busy;
    const review = goalReady ? 'data-order-goal-review' : isPlan ? 'data-order-goal-open' : 'data-order-draft-open';
    // Fine on its own, but the orders before it take the slot or the resources.
    const blocked = !isPlan && !pending && !active && readiness?.waiting === false && !readiness.busy ? allotment.blocked.get(entry.id) : null;
    const timing = readiness?.waiting === false ? null : readiness?.timing ?? entry.materialTiming;
    const waitingGoal = isPlan && Boolean(timing || readiness?.waiting);
    const waiting = isPlan ? waitingGoal : Boolean(blocked) || (readiness?.waiting ?? Boolean(timing));
    const status = isPlan ? (waitingGoal ? 'Waiting for materials' : readiness?.label || 'Material plan')
      : held ? held : entry.hold ? 'Also staged on another device' : active ? 'Signing' : pending ? (entry.submission.txId ? 'Awaiting game confirmation' : 'Checking whether sent')
        : blocked ? (blocked.reason === 'slot' ? 'No free queue slot' : 'Not enough resources left') : readiness?.label || (waiting ? 'Waiting for materials' : 'Readiness not checked');
    const tone = active ? 'signing' : held || entry.hold || pending || waiting || readiness?.busy ? 'waiting' : readiness?.waiting === false ? 'ready' : 'neutral';
    const heading = isPlan ? planHeading(entry) : { title: entry.label };
    const title = isPlan && entry.kind === 'order' && BLUEPRINT_SYMBOL.test(symbol || '')
      ? buildingItemLabel(symbol).replace(/ blueprint$/, '') : heading.title;
    const requirements = readiness?.requirements || timing?.requirements;
    const route = isPlan ? '' : stagedWorkOrderRoute(entry.body, plot);
    const waitingForInputs = !active && !pending && waiting && Boolean(timing) && readiness?.label !== 'Queue full';
    const inputs = waitingForInputs && nextMaterialStep(timing);
    const now = Date.now();
    const readyAt = inputs?.seconds > 0 && Number.isFinite(timing.checkedAt)
      ? timing.checkedAt + inputs.seconds * 1000 : null;
    const materials = blocked?.reason === 'short' ? missingMaterialsHtml(blocked.needs.map(item => ({ symbol: item.symbol, required: item.required, available: item.left })), stagedRegion(entry), 'left')
      : waitingForInputs ? missingMaterialsHtml(requirements, entry.body?.source_region_uid || timing.region || plot?.region) : '';
    const due = readyAt === null ? '' : humanizeInstant(new Date(readyAt), { compactDate: true })?.absolute || '';
    const detail = readiness?.detail || (readiness?.estimateUnavailable ? 'Material timing unavailable.' : '');
    const statusTip = pending ? '' : orderStatusTip(status, requirements, route, detail);
    return `<li class="ch-work-order${active ? ' is-current-order' : pending || waiting ? ' is-pending-order' : ''}"
      data-ch-key="${group}-${esc(entry.id)}"${active ? ' aria-current="true"' : ''}${isPlan ? '' : ` data-order-draft-card="${esc(entry.id)}" tabindex="-1"`}>
      <div class="ch-work-order-heading">${symbol ? workOrderIconHtml(symbol, 'hm-order-icon') : ''}<div>
        <strong class="ch-work-order-title" title="${esc(title)}">${esc(title)}</strong>
        <div class="ch-work-order-summary">
          <span class="ch-work-order-state" data-tone="${tone}"${statusTip}>${esc(status)}</span>
          ${!inputs ? '' : readyAt === null ? `<span class="ch-material-countdown">${esc(inputs.label)}</span>`
            : `<span class="ch-material-countdown" data-material-ready-at="${readyAt}" title="Expected after claim: ${esc(due)}">${esc(materialReadyLabel(readyAt, now))}</span>`}
        </div>
        ${paused ? '<span class="ch-work-order-yield">You can remove it instead of waiting. If your phone approved it, the order is still placed.</span>' : ''}
        ${entry.hold && !held ? '<span class="ch-work-order-yield">Keep it only if you want this order twice.</span>' : ''}
        ${!isPlan && entry.unanswered && !pending ? '<span class="ch-work-order-yield">Signed before, but no answer came. Check the building\'s queue first.</span>' : ''}
        ${blocked?.reason === 'slot' ? `<span class="ch-work-order-yield">${num(blocked.limit)} slots: ${num(blocked.used)} in use, ${num(blocked.before)} for the staged orders before this one.</span>` : ''}
        ${heading.subtitle ? `<span class="ch-work-order-yield">${esc(heading.subtitle)} (est.)</span>` : ''}</div></div>
      ${materials}
      <div class="ch-work-order-footer">
        ${entry.hold && !held ? action('data-order-plan-keep', entry.id, 'Keep', { density: 'compact', accessibleLabel: 'Keep: this is a second order' }) : ''}
        ${pending ? action('data-order-draft-check', entry.id, 'Check status', { density: 'compact', disabled: signing?.busy })
            + action('data-order-draft-forget', entry.id, 'Stop checking', { density: 'compact', disabled: active })
          : action(review, entry.id, goalReady ? 'Review work order' : isPlan ? 'Track plan' : 'Review', { density: 'compact', disabled: active })}
        ${!isPlan && !pending ? action('data-order-draft-readiness', entry.id, 'Check inputs', { density: 'compact', disabled: active || readiness?.busy, accessibleLabel: 'Check materials and free queue slots' }) : ''}
        ${pending || held && !paused ? '' : action(`data-order-plan-remove-${group}`, entry.id, '×', { density: 'compact', destructive: true, disabled: active, accessibleLabel: isPlan ? 'Remove saved plan' : 'Remove unsigned draft', icon: true })}
        ${plot?.plot ? plotBadgeHtml(plot, entry.deedUid) : ''}
      </div></li>`;
  };
  return `<section class="hm-card ch-work-orders" data-ch-key="work-orders"><h3 class="hm-sec-h">Staged work orders and plans</h3>${stagedTotalsHtml(allotment)}
    <ul class="ch-work-order-grid" data-order-plans-list>
    ${drafts.map(entry => card(entry, false)).join('')}${goals.map(entry => card(entry, true)).join('')}</ul></section>`;
}

const shortPlanDuration = seconds => seconds < 60 ? 'under 1 min' : fmtDuration(seconds / 3600);

function missingMaterialsHtml(requirements, region, word = 'on hand') {
  const rows = (requirements || []).filter(item => item.unknown || (item.available ?? item.covered ?? 0) < item.required - 1e-8);
  if (!rows.length) return '';
  const regionName = region && (BOARD?.plots.find(plot => plot.region === region && plot.region_name)?.region_name || regionLabel(region));
  const items = rows.map(item => {
    const available = item.available ?? item.covered ?? 0;
    const incoming = (item.producing || 0) + (item.queued || 0);
    const uncovered = item.required - available - incoming - (item.claimable || 0);
    const description = item.unknown ? 'Balance unavailable' : [
      `${num(available, 3)} / ${num(item.required, 3)} ${word}`,
      incoming > 1e-8 ? `${num(incoming, 3)} on order` : '',
      item.claimable > 1e-8 ? `${num(item.claimable, 3)} ready to claim` : '',
      uncovered > 1e-8 ? `${num(uncovered, 3)} missing` : '',
    ].filter(Boolean).join(' · ');
    return `<li>${workOrderIconHtml(item.symbol, 'ch-material-icon')}<div><strong>${esc(buildingItemLabel(item.symbol))}</strong><small>${esc(description)}</small></div></li>`;
  }).join('');
  return `<div class="ch-missing-materials"><small>${regionName ? `Missing inputs · ${esc(regionName)}` : 'Missing inputs'}</small><ul>${items}</ul></div>`;
}

function nextMaterialStep(timing) {
  const active = (timing.arrivals || []).filter(arrival => arrival.status === 2 || arrival.status === 3);
  const latestArrival = Math.max(0, ...active.map(arrival => arrival.eta_seconds)
    .filter(seconds => Number.isFinite(seconds) && seconds > 0));
  const seconds = timing.needsProduction ? timing.nextOrderInputs : Math.max(timing.inputs || 0, latestArrival);
  if (Number.isFinite(seconds) && seconds > 0) return { seconds };
  if (seconds === 0 && timing.needsProduction) return { label: 'Review input order' };
  if (active.length) return { label: 'Waiting for production' };
  if (timing.arrivals?.length && timing.arrivals.every(arrival => arrival.status === 1)) return { label: 'Incoming orders ready to claim' };
  return { label: timing.needsProduction ? 'Review upstream steps' : 'Input timing unavailable' };
}

function materialReadyLabel(readyAt, now) {
  return readyAt > now ? `Inputs in ~${shortPlanDuration((readyAt - now) / 1000)}`
    : 'Checking incoming orders';
}

function arrivalFinishLabel(finish, now) {
  return finish > now ? `Ready in ${shortPlanDuration((finish - now) / 1000)}` : 'Finish due · check order';
}

function watchOrderPlanTimers() {
  if (stopOrderPlanTick) return;
  stopOrderPlanTick = subscribeTick(now => {
    if (S.CERES_CHECKOUT_OPEN) {
      if (Date.now() - lastFundingRefresh >= FUNDING_REFRESH_MS) loadMissingOrderFunding(BOARD?.player);
      for (const label of document.querySelectorAll('#checkout-panel [data-material-ready-at]')) {
        const text = materialReadyLabel(Number(label.dataset.materialReadyAt), Date.now());
        if (label.textContent !== text) label.textContent = text;
      }
    }
    const plan = document.querySelector('#order-plan-overlay:not([hidden])');
    if (!plan) {
      if (!S.CERES_CHECKOUT_OPEN && !currentPlan) {
        stopOrderPlanTick();
        stopOrderPlanTick = null;
      }
      return;
    }
    for (const label of plan.querySelectorAll('[data-arrival-finish]')) {
      const text = arrivalFinishLabel(Number(label.dataset.arrivalFinish), now);
      if (label.textContent !== text) label.textContent = text;
    }
    for (const bar of plan.querySelectorAll('[data-arrival-start]')) {
      const progress = workOrderProgress({ status: 2, start_date: bar.dataset.arrivalStart, end_date: bar.dataset.arrivalEnd }, now);
      if (progress === null) continue;
      bar.style.setProperty('--pct', `${progress}%`);
      bar.setAttribute('aria-valuenow', String(Math.floor(progress)));
    }
  });
}

function plotTag(row, fallback) {
  const label = formatPlotLabel(row?.plot || fallback);
  if (!label) return '';
  const { cls } = territoryCellHtml(row?.territory, row?.deed_uid);
  return row ? `<button type="button" class="ch-plot-badge ceres-region-plaque ${cls}"
    data-control-kind="region-plaque" data-order-plan-plot="${esc(row.deed_uid)}" aria-label="Show plot ${esc(label)}">${esc(label)}</button>`
    : `<span class="ch-plot-badge ${cls}">${esc(label)}</span>`;
}

function regionTag(region, rows) {
  if (!region) return '';
  if (region === 'wallet') return '<span class="order-plan-region">Wallet</span>';
  const row = rows.find(plot => plot.region === region);
  const { cls } = territoryCellHtml(row?.territory);
  return `<span class="ch-plot-badge ceres-region-plaque ${cls} order-plan-region" title="${esc(row?.region_name || regionLabel(region))}">${esc(regionLabel(region))}</span>`;
}

function queueAction(deed, label, orderId = null, wholePlot = true) {
  return deed ? action('data-order-plan-queue', JSON.stringify([deed, orderId, wholePlot]), label, { density: 'compact' }) : '';
}

function finishTime(iso) {
  const time = humanizeInstant(iso, { compactDate: true });
  return time ? `<time datetime="${esc(iso instanceof Date ? iso.toISOString() : iso)}">${esc(time.absolute)}</time>` : '';
}

function stepDetails(step, goalRegion) {
  const symbol = step.symbol || step.body?.symbol;
  const quantity = step.needed == null ? '' : `${num(step.needed, 3)} `;
  const amount = quantity + buildingItemLabel(symbol);
  const source = step.source && step.source !== goalRegion ? (step.source === 'wallet' ? 'Wallet' : regionLabel(step.source)) : '';
  if (step.kind === 'order') {
    const waitReason = { building: 'building queue', inputs: 'inputs', both: 'building queue and inputs' };
    const timing = [
      step.start_wait_seconds > 0 ? [`Starts in ${shortPlanDuration(step.start_wait_seconds)}`, waitReason[step.start_wait_for]].filter(Boolean).join(' · ') : '',
      Number.isFinite(step.production_seconds) ? `Production ${shortPlanDuration(step.production_seconds)}` : '',
    ].filter(Boolean);
    return { title: `Make ${amount} net`, symbol,
      detail: step.building, timing,
      status: step.queue_full ? 'Queue full · signing blocked' : step.ready ? 'Inputs and queue slot available' : 'Missing inputs · signing blocked' };
  }
  if (step.kind === 'claim') return {
    title: `Claim ${amount}`, detail: source, symbol, status: 'Already in the game queue',
  };
  if (step.kind === 'balance') return { title: `Check your ${buildingItemLabel(symbol)} balance`, detail: source, symbol, status: 'Balance unavailable' };
  return { title: `Get ${amount}`, detail: source, symbol, status: 'Missing from inventory' };
}

function fundingHtml(funding) {
  if (!funding?.length) return '';
  return `<details class="hm-card order-plan-funding"><summary>Goal costs and balances</summary>
    <ul class="ws-building-costs">${funding.map(item => {
      const have = item.available == null ? 'Balance unavailable' : `${num(item.available, 3)} available`;
      const shortfall = item.shortfall ? ` · ${num(item.shortfall, 3)} short` : '';
      return `<li${item.shortfall ? ' class="is-short"' : ''}>
        ${workOrderIconHtml(item.symbol)}<span><b>${esc(buildingItemLabel(item.symbol))}</b> · ${num(item.required, 3)} needed
          <small>${esc(have + shortfall)}${item.source === 'wallet' ? ' · Wallet' : ''}</small></span></li>`;
    }).join('')}</ul></details>`;
}

export async function openMaterialsPlan(entry) {
  const account = BOARD?.player;
  if (!account) throw new Error('Open the Board for this account and try again.');
  const goal = entry.id ? entry : { ...entry, id: crypto.randomUUID() };
  const rows = BOARD.plots || [];
  const plots = new Map(rows.map(row => [row.deed_uid, row]));
  const goalPlot = plots.get(goal.deedUid);
  const goalRegion = goal.body.source_region_uid || goalPlot?.region;
  const heading = planHeading(goal);
  let overlay = document.getElementById('order-plan-overlay');
  if (!overlay) {
    overlay = document.createElement('div');
    overlay.id = 'order-plan-overlay';
    overlay.className = 'harvest-overlay order-plan-overlay';
    document.body.append(overlay);
  }
  const previousFocus = document.activeElement;
  const state = { kind: goal.kind, preferredStrategy: goal.strategy === 'parallel' ? 'parallel' : 'single' };
  currentPlan?.request?.abort();
  currentPlan = state;

  function close() {
    state.request?.abort();
    currentPlan = null;
    overlay.hidden = true;
    if (previousFocus?.isConnected) previousFocus.focus();
  }

  overlay.innerHTML = `<section class="harvest-panel" role="dialog" aria-modal="true" aria-labelledby="order-plan-title">
    <header class="hm-headr"><div><h2 id="order-plan-title">Material plan</h2>
      <p class="order-plan-goal">${goal.body.symbol ? workOrderIconHtml(goal.body.symbol) : ''}<span>${esc(heading.title)}
        ${heading.subtitle ? `<small class="order-plan-goal-subtitle">${esc(heading.subtitle)}</small>` : ''}</span></p>
      <div class="order-plan-tags">${plotTag(goalPlot)}${regionTag(goalRegion, rows)}</div></div>
      ${action('data-order-plan-close', '', 'Close')}</header>
    <div class="hm-body" data-order-plan-content></div>
    <footer class="hm-foot">
      <span class="hm-note" data-order-plan-message role="status">Plans are saved in your account. Review and sign staged orders in Changes.</span>
      <div class="order-plan-actions" data-order-plan-actions></div>
    </footer></section>`;
  overlay.hidden = false;
  watchOrderPlanTimers();
  const content = overlay.querySelector('[data-order-plan-content]');
  const message = overlay.querySelector('[data-order-plan-message]');
  const actions = overlay.querySelector('[data-order-plan-actions]');
  const closeButton = overlay.querySelector('[data-order-plan-close]');
  closeButton.focus();

  function savedState() {
    const { goals, drafts } = readOrderPlans(account);
    const savedGoal = goals.find(item => item.id === goal.id);
    const staged = drafts.filter(draft => belongsToMaterialPlan(draft, goal));
    const { matched, hasUnmatched } = matchStagedSteps(state.steps, staged);
    return { saved: Boolean(savedGoal), staged, locked: staged.length > 0, matched,
      changed: staged.length > 0 && (state.strategy !== (savedGoal?.strategy || 'single') || hasUnmatched) };
  }

  function chooseStrategy(strategy) {
    state.strategy = strategy;
    state.data = strategy === 'parallel' && state.preview.parallel ? state.preview.parallel : state.preview;
    state.steps = state.data.steps.map((step, index) => ({ ...step, index }));
  }

  function comparisonHtml(locked) {
    const { preview } = state;
    if (!preview.parallel && !preview.steps.some(step => step.kind === 'order')) return '';
    const option = (strategy, plan, label) => {
      const selected = state.strategy === strategy;
      const count = plan?.steps.filter(step => step.kind === 'order').length;
      const estimate = !plan ? 'Unavailable for this estimate' : locked && !selected ? 'Locked by staged orders'
        : plan.eta_seconds == null ? 'Finish time unavailable'
        : plan.eta_seconds <= 0 ? 'Ready now' : `About ${fmtDuration(plan.eta_seconds / 3600)}`;
      return `<button type="button" class="ceres-btn ceres-btn--secondary order-plan-strategy" data-control-density="comfortable" data-order-plan-strategy="${strategy}" aria-pressed="${selected}"${!plan || locked && !selected ? ' aria-describedby="order-plan-blocker-title" disabled' : ''}>
        <strong>${label}</strong><span>${esc(estimate)}${count ? ` · ${count} order${count === 1 ? '' : 's'}` : ''}</span></button>`;
    };
    const saving = state.strategy === 'parallel' && preview.eta_seconds != null && preview.parallel?.eta_seconds != null && preview.eta_seconds > preview.parallel.eta_seconds
      ? `Split across buildings saves about ${fmtDuration((preview.eta_seconds - preview.parallel.eta_seconds) / 3600)} compared with one building per material.` : '';
    const coverage = preview.parallel && preview.queue_read_limit ? `Only the first ${preview.queue_read_limit} relevant building queues were checked.` : '';
    const failedQueues = preview.parallel && preview.queue_estimates_incomplete ? 'These estimates use the queues Ceres could verify.' : '';
    return `<section class="hm-card order-plan-comparison" aria-label="Refinement options">
      <div class="order-plan-strategies">${option('single', preview, 'One building per material')}${option('parallel', preview.parallel, 'Split across buildings')}</div>
      <p>${esc(saving || 'Estimates include known queues and production time.')}</p>
      ${coverage ? `<p>${esc(coverage)}</p>` : ''}
      ${failedQueues ? `<p>${failedQueues}</p>` : ''}
    </section>`;
  }

  function planBlockerHtml({ staged, locked }, changed, pending, steps) {
    const { preview } = state;
    if (locked) {
      const detail = changed ? 'The refreshed plan no longer matches the staged orders below. Review or remove them in Changes before staging this estimate.'
        : pending.length ? 'You can stage the remaining orders here. To change the split, first review or remove the staged orders below.'
        : 'Every proposed order is already staged. To change the split, first review or remove the orders below.';
      return `<section class="hm-card order-plan-blocker" aria-labelledby="order-plan-blocker-title">
        <h3 id="order-plan-blocker-title">${changed ? 'The estimate changed after staging' : 'Staged orders lock the split choice'}</h3>
        <p>${detail}</p>
        <ul class="order-plan-related">${staged.map(draft => `<li>${workOrderIconHtml(draft.body?.symbol)}
          <strong>${esc(draft.label)}</strong>${plotTag(plots.get(draft.deedUid))}
          ${action('data-order-plan-changes', draft.id, 'View staged order', { density: 'compact' })}</li>`).join('')}</ul>
      </section>`;
    }
    if (preview.parallel || !steps.some(step => step.kind === 'order')) return '';
    const incomplete = preview.queue_estimates_incomplete || preview.queue_read_limit;
    const unknown = preview.eta_seconds == null;
    const orders = steps.filter(step => step.kind === 'order');
    const singleProducer = orders.every(step => step.producer_count === 1);
    const singleTimedProducer = orders.every(step => step.timed_producer_count === 1);
    const heading = incomplete ? 'Some building queues could not be verified' : unknown ? 'Ceres can’t compare finish times yet' : 'No faster split is available';
    const detail = preview.queue_read_limit ? `Ceres checked up to ${preview.queue_read_limit} building queues. This split could not be verified with those results.`
      : incomplete ? 'Retry to check the missing queues. You can still review the available plan.'
      : unknown ? 'Some steps below have missing inputs, capacity, or finish times. Check those steps and refresh the plan.'
      : singleProducer ? 'Each material that needs a new order has only one eligible building.'
      : singleTimedProducer ? 'Only one building per material has a free queue slot and a finish time Ceres can estimate.'
      : 'Using the eligible buildings and known queue times, splitting would not finish sooner.';
    return `<section class="hm-card order-plan-blocker" aria-labelledby="order-plan-blocker-title">
      <h3 id="order-plan-blocker-title">${esc(heading)}</h3><p>${esc(detail)}</p>
      ${incomplete || unknown ? action('data-order-plan-retry', '', 'Retry estimate', { density: 'compact' }) : ''}</section>`;
  }

  function stepBlockers(step, steps) {
    const related = [];
    if (step.queue_full) related.push(step.queue_steps?.length
      ? `<p>The live queue and earlier steps in this plan fill all ${num(step.queue_limit)} slots. Wait for a slot before signing this order.</p>`
      : `<p>All ${num(step.queue_limit)} queue slots are occupied. An order must leave this queue before you can sign a new one.</p>`);
    if (step.queue_orders?.length) related.push(`<ul class="order-plan-related">${step.queue_orders.map(order => `<li>
      ${order.symbol ? workOrderIconHtml(order.symbol) : ''}<strong>${esc(order.symbol ? buildingItemLabel(order.symbol) : 'Work order')}${order.quantity != null ? ` · ${num(order.quantity)}` : ''}</strong>
      <small>${order.status === 1 ? 'Awaiting claim' : order.status === 3 ? 'Queued' : 'In progress'} ${finishTime(order.end_date)}</small>
      ${queueAction(step.deed_uid, order.id == null ? 'Open queue' : 'View blocking order', order.id)}</li>`).join('')}</ul>`);
    else if (step.queue_full || (!Number.isFinite(step.eta_seconds) && step.kind === 'order')) {
      if (!step.queue_full && step.production_rate_known === false) related.push('<p>Ceres has no positive production rate for this building. Check its workers and production points.</p>');
      else if (!step.queue_full && step.queue_known === false) related.push('<p>Ceres could not verify the queue on this plot.</p>');
      related.push(queueAction(step.deed_uid, 'Check plot queue'));
    }
    const stepLinks = indices => `<div class="order-plan-tags">${indices.map(index => {
      const input = steps[index];
      return input ? action('data-order-plan-step-link', index, stepDetails(input, goalRegion).title, { density: 'compact' }) : '';
    }).join('')}</div>`;
    if (step.queue_steps?.length) related.push(`<p>Earlier orders in this plan use this queue</p>${stepLinks(step.queue_steps)}`);
    if (step.input_steps?.length) related.push(`<p>Signing depends on these material steps</p>${stepLinks(step.input_steps)}`);
    if (step.kind === 'claim' && step.arrivals?.length) related.push(`<ul class="order-plan-related order-plan-arrivals" role="list">${step.arrivals.map(arrival => {
      const now = serverNowMs();
      const elapsedEnd = Date.parse(arrival.end_date);
      const end = Number.isFinite(elapsedEnd) ? elapsedEnd
        : Number.isFinite(arrival.eta_seconds) ? now + arrival.eta_seconds * 1000 : null;
      const progress = workOrderProgress(arrival, now);
      const ready = arrival.status === 1 || arrival.eta_seconds === 0;
      const progressAttrs = progress === null ? '' : ` style="--pct:${progress}%" role="progressbar"
        aria-label="${esc(buildingItemLabel(step.symbol))} work order progress" aria-valuenow="${Math.floor(progress)}"${arrival.status === 2
          ? ` data-arrival-start="${esc(arrival.start_date)}" data-arrival-end="${esc(arrival.end_date)}"` : ''}`;
      return `<li class="order-plan-arrival">
        <div class="order-plan-arrival-plot">${plotTag(plots.get(arrival.deed_uid), arrival.plot)}</div>
        <div class="order-plan-arrival-timing">
          <small class="order-plan-ready"${!ready && end !== null ? ` data-arrival-finish="${end}"` : ''}>${ready ? 'Ready to claim'
            : end !== null ? arrivalFinishLabel(end, now) : 'Finish time unavailable'}</small>
          ${progress === null ? '' : `<span class="hm-meter"${progressAttrs}><i></i></span>`}</div>
        <strong class="order-plan-amount" aria-label="${esc(`${num(arrival.quantity, 3)} ${buildingItemLabel(step.symbol)}`)}">${workOrderIconHtml(step.symbol)}${num(arrival.quantity, 3)}</strong>
        ${queueAction(arrival.deed_uid, 'View incoming order', arrival.order_id, false)}</li>`;
    }).join('')}</ul>`);
    if (step.kind === 'balance') related.push(`<p>Ceres could not read this balance. Retry before using this estimate.</p>${action('data-order-plan-retry', '', 'Retry balance check', { density: 'compact' })}`);
    if (step.kind === 'acquire') related.push(`<p>${step.reason === 'no_producer' ? 'None of your eligible buildings can make this material. ' : ''}Get it into the indicated ${step.source === 'wallet' ? 'wallet' : 'region'}, then refresh progress.</p>
      ${WALLET_TABS.includes(step.symbol) ? action('data-order-plan-wallet', step.symbol, 'Open resource wallet', { density: 'compact' })
        : action('data-order-plan-retry', '', 'Refresh progress', { density: 'compact' })}`);
    return related.length ? `<div class="order-plan-step-blockers">${related.join('')}</div>` : '';
  }

  function paintPlan() {
    const savedPlan = savedState();
    const { saved, matched, locked, changed: alternateStaged } = savedPlan;
    const { data, steps } = state;
    const pending = alternateStaged ? [] : steps.filter(step => step.kind === 'order' && !matched.has(step.index));
    const claimAction = steps.some(step => step.kind === 'claim')
      ? action('data-order-plan-harvest', '', 'Open Claim Work Orders', { density: 'compact' })
      : '';
    const goalProgress = !steps.length ? 'Materials available' : data.eta_seconds === 0 && steps.every(step => step.kind === 'claim')
      ? 'Materials ready to claim' : Number.isFinite(data.eta_seconds)
        ? `Materials estimated in ${shortPlanDuration(data.eta_seconds)}` : 'Some materials have no finish estimate yet';
    const firstBlocker = steps.find(step => step.queue_full) || steps.find(step => step.kind === 'acquire' || step.kind === 'balance')
      || steps.find(step => step.kind === 'order' && !step.ready);
    const goalHint = !steps.length ? 'Nothing to stage. Open the final review to check the queue or construction requirements and sign.'
      : steps.every(step => step.kind === 'claim') ? 'Existing orders cover the missing materials. Claim their outputs before reviewing the goal.'
      : firstBlocker?.queue_full ? 'A building queue is full. You can stage the affected order for later and sign after a slot opens.'
      : firstBlocker?.kind === 'balance' ? 'A required balance is unavailable. Recheck it before signing.'
      : firstBlocker?.kind === 'acquire' ? 'A required material is missing. Resolve that step before signing the affected orders.'
      : firstBlocker ? 'Some orders need inputs before you can sign. You can stage them for later.'
      : steps.some(step => step.kind === 'order') ? 'Stage the needed orders for review in Changes. Claim their outputs, then refresh progress.'
      : 'No orders can be staged from this estimate. Resolve the material steps below, then refresh progress.';
    content.innerHTML = `<section class="hm-card order-plan-goal-ready"><div>
      <h3>${esc(goalProgress)}</h3><p class="hm-dim">${esc(goalHint)}</p></div>
      ${!steps.length ? action('data-order-plan-review', '', goal.kind === 'build' ? 'Review building goal' : 'Review goal order', { primary: true })
        : firstBlocker ? action('data-order-plan-step-link', firstBlocker.index, firstBlocker.queue_full ? 'See queue blocker' : 'See material blocker', { density: 'compact' })
        : ''}</section>
      ${planBlockerHtml(savedPlan, alternateStaged, pending, steps)}
      ${comparisonHtml(locked)}
      ${steps.length ? `<section class="order-plan-steps"><header><h3>Plan steps</h3>${claimAction}</header><ul role="list">${steps.map(step => {
        const { detail, symbol, status, title, timing } = stepDetails(step, goalRegion);
        const drafted = matched.has(step.index);
        const row = plots.get(step.deed_uid);
        const order = step.kind === 'order';
        const stepRegion = step.source || step.body?.dest_region_uid;
        const tags = plotTag(row, step.plot) + (stepRegion !== goalRegion && stepRegion !== 'wallet' ? regionTag(stepRegion, rows) : '');
        const end = step.eta_seconds > 0 && finishTime(new Date(state.estimatedAt + step.eta_seconds * 1000));
        return `<li class="order-plan-step" data-order-plan-step="${step.index}" tabindex="-1">
          <div class="order-plan-step-head">${workOrderIconHtml(symbol)}<div><strong>${esc(order ? buildingItemLabel(symbol) : title)}</strong>
          ${detail ? '<small>' + esc(detail) + '</small>' : ''}${tags ? '<div class="order-plan-tags">' + tags + '</div>' : ''}</div>${order ? `<div class="order-plan-amount"><strong>${num(step.needed, 3)} net</strong>
            <small>${num(step.body.qty, BLUEPRINT_SYMBOL.test(step.body.symbol) ? 3 : 0)} before fees</small></div>` : ''}</div>
          ${order ? `<div class="order-plan-step-timing">
            <strong class="order-plan-ready">${Number.isFinite(step.eta_seconds) ? `Ready in ${shortPlanDuration(step.eta_seconds)}` : 'Finish time unavailable'}</strong>
            ${timing.map(label => `<span>${esc(label)}</span>`).join('')}
            ${end ? `<small class="order-plan-finish">Estimated ready ${end}</small>` : ''}</div>` : ''}
          <div class="order-plan-step-foot"><span class="order-plan-step-status ${drafted || step.ready ? 'is-ready' : 'is-waiting'}">${drafted ? 'Staged in Changes' : esc(status)}</span>
          ${step.kind === 'order' && !drafted && !alternateStaged ? action('data-order-plan-draft', step.index, step.ready ? 'Stage order' : 'Stage for later', { density: 'compact' }) : ''}</div>
          ${stepBlockers(step, steps)}</li>`;
      }).join('')}</ul></section>` : ''}
      ${fundingHtml(data.funding)}`;
    actions.innerHTML = action('data-order-plan-retry', '', 'Refresh progress')
      + (saved ? action('data-order-plan-changes', '', 'Open Changes') : action('data-order-plan-save', '', 'Save plan only', { primary: !pending.length }))
      + (pending.length ? action('data-order-plan-all', '', `${saved ? 'Stage' : 'Save plan & stage'} ${pending.length} order${pending.length === 1 ? '' : 's'}`, { primary: true }) : '');
  }

  async function calculate() {
    state.request?.abort();
    const request = new AbortController();
    state.request = request;
    content.innerHTML = '<div class="order-plan-loading" role="status"><span aria-hidden="true"></span><strong>Calculating material needs…</strong><small>Checking supplies, existing orders, and queue slots.</small></div>';
    actions.replaceChildren();
    try {
      const data = await fetchMaterialPlan(goal, request.signal);
      if (currentPlan !== state || request.signal.aborted) return;
      if (BOARD?.player !== account) { close(); return; }
      state.preview = data;
      state.estimatedAt = Date.now();
      chooseStrategy(state.preferredStrategy === 'parallel' && data.parallel ? 'parallel' : 'single');
      try {
        saveMaterialPlan(account, { ...goal, strategy: state.strategy }, state, [], { refresh: true });
      } catch {
        message.textContent = 'The estimate refreshed, but this browser could not save it to Changes.';
      }
      paintPlan();
    } catch (error) {
      if (currentPlan !== state || request.signal.aborted) return;
      content.innerHTML = `<div class="hm-card order-plan-error" role="alert">
        <h3>Couldn’t calculate the plan</h3><p>${esc(error.message || 'Check your connection and try again.')}</p></div>`;
      actions.innerHTML = action('data-order-plan-retry', '', 'Try again', { primary: true });
    }
  }

  overlay.onclick = async event => {
    if (event.target === overlay || event.target.closest('[data-order-plan-close]')) { close(); return; }
    const button = event.target.closest('button');
    if (!button || BOARD?.player !== account) return;
    if (button.hasAttribute('data-order-plan-retry')) { closeButton.focus(); await calculate(); return; }
    if (button.hasAttribute('data-order-plan-step-link')) {
      const target = [...content.querySelectorAll('[data-order-plan-step]')]
        .find(row => row.dataset.orderPlanStep === button.dataset.orderPlanStepLink);
      target?.scrollIntoView({ block: 'center' });
      target?.focus({ preventScroll: true });
      return;
    }
    if (button.hasAttribute('data-order-plan-strategy')) {
      if (savedState().locked || button.disabled) return;
      state.preferredStrategy = button.dataset.orderPlanStrategy;
      chooseStrategy(state.preferredStrategy);
      paintPlan();
      content.querySelector('[data-order-plan-strategy][aria-pressed="true"]')?.focus({ preventScroll: true });
      return;
    }
    try {
      if (button.matches('[data-order-plan-plot], [data-order-plan-queue], [data-order-plan-wallet]')) {
        const { closeWorksiteModal, openBuildingOrdersModal } = await import('./worksite.js');
        if (currentPlan !== state || BOARD?.player !== account) return;
        if (button.hasAttribute('data-order-plan-queue')) {
          const [deed, orderId, wholePlot] = JSON.parse(button.dataset.orderPlanQueue);
          const row = plots.get(deed);
          if (!row?.building || row.is_construction) throw new Error('This building queue is no longer available.');
          overlay.hidden = true;
          closeWorksiteModal();
          await openBuildingOrdersModal(row, { queue: true, orderId, wholePlot, onClose: () => {
            if (currentPlan === state && BOARD?.player === account) {
              overlay.hidden = false;
              button.focus({ preventScroll: true });
            }
          } });
        } else {
          close();
          closeWorksiteModal();
          if (button.hasAttribute('data-order-plan-plot')) {
            const { revealStagedChange } = await import('./stage-navigation.js');
            await revealStagedChange({ deedUid: button.dataset.orderPlanPlot });
          } else {
            const { openWalletDrawer } = await import('./regional-dec.js');
            await openWalletDrawer(button.dataset.orderPlanWallet);
          }
        }
        return;
      }
      if (button.matches('[data-order-plan-review], [data-order-plan-changes], [data-order-plan-harvest]')) {
        const worksite = await import('./worksite.js');
        if (currentPlan !== state || BOARD?.player !== account) return;
        if (button.hasAttribute('data-order-plan-review')) {
          button.disabled = true;
          message.textContent = goal.kind === 'build' ? 'Opening building review…' : 'Opening work order review…';
          try {
            if (goal.kind === 'build') await worksite.reviewBuildingGoal(goal);
            else await worksite.reviewDraftWorkOrder({ ...goal, id: null });
          } finally {
            button.disabled = false;
          }
          if (currentPlan === state) {
            state.request?.abort();
            currentPlan = null;
            overlay.hidden = true;
          }
        } else {
          close();
          worksite.closeWorksiteModal();
          if (button.hasAttribute('data-order-plan-changes')) {
            const { renderCheckoutSurface } = await import('./checkout.js');
            S.CERES_CHECKOUT_OPEN = true;
            renderCheckoutSurface();
            const list = document.querySelector('#changes-overlay [data-order-plans-list]');
            const card = [...(list?.querySelectorAll('[data-order-draft-card]') || [])]
              .find(item => item.dataset.orderDraftCard === button.dataset.orderPlanChanges);
            (card || list)?.scrollIntoView({ block: 'center' });
            card?.focus({ preventScroll: true });
          } else {
            const { openHarvestModal } = await import('./harvest-modal.js');
            S.CERES_CHECKOUT_OPEN = false;
            (await import('./checkout.js')).renderCheckoutSurface();
            openHarvestModal({ workOrders: true });
          }
        }
        return;
      }
      if (!button.matches('[data-order-plan-save], [data-order-plan-draft], [data-order-plan-all]')) return;
      if (savedState().changed) { paintPlan(); return; }
      const selected = state.steps.filter(step => step.kind === 'order'
        && (button.hasAttribute('data-order-plan-all') || step.index === Number(button.dataset.orderPlanDraft)));
      const added = saveMaterialPlan(account, { ...goal, strategy: state.strategy }, state, selected);
      message.textContent = added ? `${added} order${added === 1 ? '' : 's'} staged in Changes for review and signing.`
        : 'Plan saved on this browser under Changes → Work orders. No orders staged.';
      message.classList.remove('is-danger');
      paintPlan();
      actions.querySelector('[data-order-plan-changes]')?.focus();
    } catch (error) {
      if (currentPlan !== state && currentPlan) return;
      overlay.hidden = false;
      currentPlan = state;
      message.textContent = error.message || 'Couldn’t complete that action.';
      message.classList.add('is-danger');
      closeButton.focus();
    }
  };
  overlay.onkeydown = event => {
    if (event.key === 'Escape') {
      event.stopPropagation();
      close();
    } else if (event.key === 'Tab') {
      const buttons = [...overlay.querySelectorAll('button:not([disabled]), summary')];
      const first = buttons[0];
      const last = buttons.at(-1);
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
    }
  };
  await calculate();
}

// One signing run of staged orders, drawn at the top of Changes from the first click until the player closes it.
const orderRun = () => (changesSigning?.account === BOARD?.player ? changesSigning : null);
const redrawOrders = () => window.dispatchEvent(new CustomEvent('ceres:order-plans-changed'));
export const hasOrderRun = () => Boolean(orderRun());
export const orderRunBusy = () => Boolean(orderRun()?.busy);
// Closing Changes ends the run after the order that is being signed. Opening it again does not take it up again.
export function stopOrderRun() { if (changesSigning?.busy) changesSigning.closed = true; }
export function forgetOrderRun() { if (changesSigning && !changesSigning.busy) changesSigning = null; }

function orderRunSummary(run) {
  const count = state => run.orders.filter(order => order.state === state).length;
  return [[count('confirmed'), 'placed'], [count('failed'), 'not placed'], [count('unknown') + count('sent'), 'still being checked'], [count('waiting') + count('skipped'), 'not signed']]
    .filter(([number]) => number).map(([number, word]) => `${number} ${word}`).join(' · ');
}

// { body, foot } of the Changes window while a run is on: it takes the whole window, like the wallet.
export function orderRunView() {
  const run = orderRun();
  if (!run) return null;
  const { orders, busy, before } = run;
  const earlier = before(), changesFailed = earlier.some(item => item.state === 'failed');
  const seen = busy ? -1 : earlier.findIndex(item => item.id === run.shownId);   // a row above the orders was opened
  const wrong = orders.findIndex(order => ['failed', 'skipped', 'unknown'].includes(order.state));
  const chosen = orders.findIndex(order => order.id === (busy ? run.activeId : run.shownId));
  const at = chosen >= 0 ? chosen : Math.max(wrong, 0);
  const order = orders[at];
  const total = orders.length;
  const placed = orders.filter(item => item.state === 'confirmed').length;
  const open = orders.some(item => ['unknown', 'sent'].includes(item.state));
  const tone = busy ? 'wait' : changesFailed ? 'bad' : placed === total ? 'good' : orders.some(item => ['failed', 'waiting', 'skipped'].includes(item.state)) ? 'bad' : 'wait';
  const doing = { checking: 'Checking the order', wallet: `Approve in ${walletName(run.account)}`, sent: 'Waiting for the game' }[order.state] || 'Starting';
  const title = busy ? run.checkOnly ? 'Checking the result' : doing
    : changesFailed ? `${placed} of ${total} work orders placed, a change was not applied` : placed === total ? total === 1 ? 'Work order placed' : `All ${total} work orders placed`
      : total > 1 ? `${placed} of ${total} work orders placed` : open ? 'Still checking the result' : 'Not placed';
  const text = seen >= 0 ? nameTheSigner(earlier[seen].text, walletName(run.account)) : busy ? order.state === 'wallet' ? `Compare the order below with what ${walletName(run.account)} shows.` : nameTheSigner(order.text, walletName(run.account))
    : [order.state === 'confirmed' ? '' : nameTheSigner(order.text, walletName(run.account)), run.message && `${run.message}.`].filter(Boolean).join(' ');
  const items = orders.map(item => ({ ...item, state: !busy && item.state === 'waiting' ? 'unsigned' : item.state,
    label: item.state === 'wallet' ? 'You sign now' : ['sent', 'confirmed', 'unknown'].includes(item.state) ? 'You ordered' : 'Work order',
    icon: workOrderIconHtml(item.symbol, ''), costs: item.costs.map(cost => ({ icon: workOrderIconHtml(cost.symbol, ''),
      amount: num(cost.required, 3), name: cost.symbol === 'TC' ? 'Time Crystals' : buildingItemLabel(cost.symbol) })) }));
  return {
    summary: total === 1 ? 'One work order' : busy ? `Order ${at + 1} of ${total}` : `${total} work orders`,
    body: `<div data-ch-key="order-run" data-order-run>${signingRunHtml({ items: [...earlier, ...items], at: seen >= 0 ? seen : earlier.length + at, title, tone, busy, text,
      step: seen >= 0 ? { confirmed: 3, sent: 2 }[earlier[seen].state] ?? null : busy ? { checking: 0, wallet: 1, sent: 2 }[order.state] ?? 0 : order.state === 'confirmed' ? 3 : null,
      clock: busy && order.state === 'wallet' ? walletClockHtml(order.since) : '',
      // HiveAuth shows its request in the wallet box; Keychain opens its own window.
      wallet: busy && order.state === 'wallet' && walletKind(run.account) !== 'keychain' ? walletControlsHtml(run.account, 'order-run', { compactRequest: true }) : '' })}</div>`,
    foot: `${busy ? `<span class="hm-note">Placed orders are final.${total > 1 ? ' Closing this window stops after this order.' : ''}</span>` : transactionLinkHtml((earlier[seen] || order).txId)}<span class="hm-btns">${busy ? '' : action('data-order-run-close', '1', placed === total ? 'Done' : 'Close', { density: 'comfortable', primary: true })}</span>`,
  };
}

function runFacts(body, plot) {
  const source = body.source_region_uid || plot?.region, destination = body.dest_region_uid || plot?.region;
  return [plot && ['Plot', `<span class="ch-plot-badge ${territoryCellHtml(plot.territory, plot.deed_uid).cls}">${esc(formatPlotLabel(plot.plot || plot.deed_uid))}</span>`],
    source && ['Inputs from', plaque(source)], BLUEPRINT_SYMBOL.test(body.symbol || '') ? ['Output to', 'Blueprint balance'] : destination && ['Output to', plaque(destination)]].filter(Boolean);
}

// What the run shows of an order. Taken again from the very draft that is signed, so the screen and the request never differ.
function runTerms(account, draft) {
  const plot = BOARD?.plots.find(row => row.deed_uid === draft.deedUid);
  return { symbol: draft.body.symbol, amount: num(draft.body.qty, 3), name: buildingItemLabel(draft.body.symbol),
    place: plot ? `<span class="ch-plot-badge ${territoryCellHtml(plot.territory, draft.deedUid).cls}">${esc(formatPlotLabel(plot.plot || draft.deedUid))}</span>` : '',
    facts: runFacts(draft.body, plot), costs: (orderReadiness.get(`${account}:${draft.id}`)?.funding || []).filter(cost => cost.required > 0) };
}

// Orders that share a resource are only counted right with fresh numbers for every one of them. Reads what is missing or old
// a few at a time. An order that cannot be read in time is checked right before it is signed.
async function readBeforeSigning(account, only, mayAsk) {
  const old = readOrderPlans(account).drafts.filter(draft => !draft.submission && only.has(draft.id)
    && !(Date.now() - (orderReadiness.get(`${account}:${draft.id}`)?.fundedAt || 0) < SIGN_CHECK_MS));
  const read = async () => { for (let draft = old.shift(); draft && mayAsk(); draft = old.shift()) await checkOrderReadiness(account, draft, { plan: false }); };
  let timer;
  await Promise.race([Promise.all([read(), read(), read()]), new Promise(resolve => { timer = setTimeout(resolve, 20_000); })]);
  clearTimeout(timer);
  old.length = 0;
}

function blockedText({ reason, needs = [], limit, before }) {
  if (reason === 'slot') return !before ? 'Not signed. The building queue is full. The order stays staged.' : `Not signed. The orders before this one take the last free slot of the queue (${num(limit)} slots).`;
  const short = needs.filter(item => item.left != null && item.left < item.required - 1e-8);
  const alone = short.some(item => item.available < item.required - 1e-8);
  return `Not signed. ${alone ? 'Not enough in stock' : 'The orders before this one use up the stock'}: ${short.map(item =>
    `${num(item.required, 3)} ${buildingItemLabel(item.symbol)} needed, ${num(Math.max(0, item.left), 3)} left`).join('; ')}. The order stays staged.`;
}

// `before`: the transactions of the same run that were signed ahead of the orders. Their rows stay above.
export async function signStagedOrders(account, drafts, { checkOnly = false, before = () => [] } = {}) {
  const signable = new Set(checkOnly ? [] : signableStagedOrders(account).map(draft => draft.id));
  const chosen = drafts.filter(draft => (checkOnly ? draft.submission : signable.has(draft.id)));
  if (!account || !chosen.length || changesSigning?.busy) return null;
  const run = changesSigning = { account, before, busy: true, checkOnly, message: '', activeId: chosen[0].id, orders: chosen.map(draft => {
    return { id: draft.id, state: 'waiting', text: '', txId: draft.submission?.txId || null, since: null, ...runTerms(account, draft) };
  }) };
  const showCurrent = () => document.querySelector('[data-order-run] .sr-list [data-current]')?.scrollIntoView({ block: 'nearest' });
  const step = (id, state, text, { draft = null, ...extra } = {}) => {
    const order = run.orders.find(item => item.id === id);
    if (!order) return;
    Object.assign(order, draft ? runTerms(account, draft) : {}, state ? { state, text } : {}, extra);
    if (run.busy && ['checking', 'wallet', 'sent'].includes(state)) run.activeId = id;
    redrawOrders();
    requestAnimationFrame(showCurrent);
  };
  const mayAsk = () => {
    if (BOARD?.player && BOARD.player !== account) run.message = 'Stopped because the account changed';
    else if (run.closed || !S.CERES_CHECKOUT_OPEN) run.message = 'Stopped because Changes was closed';
    return !run.message;
  };
  await stepScreenStyles();
  redrawOrders();
  requestAnimationFrame(() => showCurrent());
  try {
    const { signOrdersFromChanges } = await import('./worksite.js');
    let signing = chosen;
    if (!checkOnly) {
      step(chosen[0].id, 'checking', 'Checking all orders together…');
      const ids = new Set(chosen.map(draft => draft.id));
      await readBeforeSigning(account, ids, mayAsk);
      step(chosen[0].id, 'waiting', '');
      const { blocked } = stagedAllotment(account, ids);
      signing = chosen.filter(draft => !blocked.has(draft.id));
      for (const draft of chosen) if (blocked.has(draft.id)) step(draft.id, 'skipped', blockedText(blocked.get(draft.id)), { draft });
      if (signing.length) run.activeId = signing[0].id;
    }
    await signOrdersFromChanges(account, signing, { step, mayAsk, checkOnly });
  } catch (error) {
    run.message = error.message || 'Could not complete the staged orders';
  } finally {
    run.busy = false;
    redrawOrders();
  }
  if (!run.closed && S.CERES_CHECKOUT_OPEN) return run;   // Changes shows the result itself
  const { stageToast } = await import('./staging.js');
  const good = run.orders.every(order => order.state === 'confirmed');
  stageToast(`Work orders: ${orderRunSummary(run)}.${run.message ? ` ${run.message}.` : ''}`, !good);
  return run;
}

// The way out of a wait without a refresh: the same rule as refresh-reset.js for one order.
function stopCheckingOrder(account, draft) {
  if (draft.submission.txId) removeOrderPlan('drafts', draft.id, account);
  else updatePlans(account, plans => {
    const saved = plans.drafts.find(entry => entry.id === draft.id);
    if (saved) { delete saved.submission; saved.unanswered = true; }
  });
  forgetOrderRun();
  redrawOrders();
}

export async function loadMissingOrderFunding(account) {
  if (!account || loadingOrderFunding) return;
  loadingOrderFunding = true;
  lastFundingRefresh = Date.now();
  try {
    const { goals, drafts } = readOrderPlans(account);
    for (const goal of goals) {
      if (!S.CERES_CHECKOUT_OPEN || BOARD?.player !== account) break;
      const key = `${account}:${goal.id}`;
      const previous = goalReadiness.get(key);
      if (!['order', 'build'].includes(goal.kind) || previous?.busy
          || previous && (previous.waiting === false || Date.now() - previous.checkedAt < FUNDING_REFRESH_MS)) continue;
      const check = { ...previous, label: previous?.label || 'Checking materials…', busy: true, checkedAt: Date.now() };
      goalReadiness.set(key, check);
      window.dispatchEvent(new CustomEvent('ceres:order-plans-changed'));
      try {
        const preview = await fetchMaterialPlan(goal, AbortSignal.timeout(15000));
        const data = goal.strategy === 'parallel' && preview.parallel ? preview.parallel : preview;
        check.timing = materialTiming({ data, steps: data.steps, estimatedAt: Date.now() });
        check.waiting = data.funded === false || Boolean(check.timing);
        check.label = data.funded ? 'Materials available' : 'Material plan';
      } catch {
        check.label = 'Estimate unavailable';
      } finally {
        check.busy = false;
        if (S.CERES_CHECKOUT_OPEN && BOARD?.player === account) window.dispatchEvent(new CustomEvent('ceres:order-plans-changed'));
      }
    }
    const { blocked } = stagedAllotment(account);
    for (const draft of drafts) {
      if (!S.CERES_CHECKOUT_OPEN || BOARD?.player !== account) break;
      const previous = orderReadiness.get(`${account}:${draft.id}`);
      if (!draft.submission && !previous?.busy && (!previous || Date.now() - previous.checkedAt >= (previous.waiting || blocked.has(draft.id) ? FUNDING_REFRESH_MS : READY_REFRESH_MS))) {
        await checkOrderReadiness(account, draft);
      }
    }
  } finally {
    loadingOrderFunding = false;
  }
}

async function checkOrderReadiness(account, draft, { plan = true } = {}) {
  const key = `${account}:${draft.id}`;
  const check = { ...orderReadiness.get(key), label: 'Checking…', detail: '', busy: true, checkedAt: Date.now() };
  orderReadiness.set(key, check);
  const redraw = () => window.dispatchEvent(new CustomEvent('ceres:order-plans-changed'));
  redraw();
  try {
    const { previewStagedWorkOrder } = await import('./worksite.js');
    const preview = await previewStagedWorkOrder(draft, { inspectFunding: true });
    if (Number.isInteger(preview.queueLimit)) check.slots = { used: preview.queueUsed, limit: preview.queueLimit };
    check.funding = preview.order_funding || [];
    check.fundedAt = Date.now();
    const applyFunding = () => {
      if (!preview.order_funding?.length) return;
      const snapshot = draft.materialTiming || check.timing;
      check.requirements = preview.order_funding.map(item => {
        const covered = Math.max(0, Math.min(item.required, item.available ?? 0));
        let remaining = item.required - covered;
        const planned = snapshot?.requirements?.find(requirement =>
          requirement.symbol === item.symbol && (!requirement.source || requirement.source === item.source));
        const claimable = Math.min(remaining, planned?.claimable || 0);
        remaining -= claimable;
        const producing = Math.min(remaining, planned?.producing || 0);
        remaining -= producing;
        const queued = Math.min(remaining, planned?.queued || 0);
        return { ...item, covered, producing, queued, claimable, unknown: item.available == null };
      });
    };
    applyFunding();
    const missing = (preview.order_funding || []).filter(item => item.shortfall > 0);
    check.waiting = preview.queueFull || !preview.order_ready;
    check.label = preview.queueFull ? 'Queue full' : preview.order_ready ? 'Materials and slot available'
      : missing.length ? 'Missing inputs' : 'Balances unverified';
    if (plan && missing.length && BOARD?.player === account && S.CERES_CHECKOUT_OPEN) {
      redraw();
      try {
        const data = await fetchMaterialPlan({ ...draft, kind: 'order' }, AbortSignal.timeout(15000));
        check.timing = materialTiming({ data, kind: 'order', steps: data.steps, estimatedAt: Date.now() });
        check.estimateUnavailable = !check.timing;
        applyFunding();
      } catch {
        check.estimateUnavailable = !check.timing;
      }
    }
  } catch (error) {
    check.waiting = true;
    check.slots = null;   // an earlier answer no longer counts
    check.label = 'Readiness check failed';
    check.detail = error.message;
  } finally {
    check.busy = false;
    if (orderReadiness.get(key) === check && BOARD?.player === account) redraw();
  }
}

document.addEventListener('click', event => {
  const control = event.target.closest?.('[data-order-goal-review], [data-order-goal-open], [data-order-draft-open], [data-order-draft-check], [data-order-draft-readiness], [data-order-draft-forget], [data-order-run-close], button[data-order-run-item], [data-order-plan-remove-goals], [data-order-plan-keep], [data-order-plan-remove-drafts]');
  if (!control) return;
  try {
    const { goals, drafts } = readOrderPlans();
    const goal = goals.find(item => item.id === control.dataset.orderGoalOpen);
    const readyGoal = goals.find(item => item.kind === 'order' && item.id === control.dataset.orderGoalReview);
    const draft = drafts.find(item => item.id === control.dataset.orderDraftOpen);
    const pending = drafts.find(item => item.id === control.dataset.orderDraftCheck && item.submission);
    const unchecked = drafts.find(item => item.id === control.dataset.orderDraftReadiness && !item.submission);
    if (goal) openMaterialsPlan(goal).catch(error => { control.replaceWith(document.createTextNode(error.message)); });
    if (readyGoal) import('./worksite.js').then(module => module.reviewDraftWorkOrder({ ...readyGoal, id: null }))
      .catch(error => { control.replaceWith(document.createTextNode(error.message)); });
    if (control.dataset.orderRunItem && changesSigning && !changesSigning.busy) { changesSigning.shownId = control.dataset.orderRunItem; redrawOrders(); }
    if (control.dataset.orderRunClose) { forgetOrderRun(); redrawOrders(); }
    const stopped = drafts.find(item => item.id === control.dataset.orderDraftForget && item.submission);
    if (stopped) stopCheckingOrder(BOARD?.player, stopped);
    if (draft) import('./worksite.js').then(module => module.reviewDraftWorkOrder(draft))
      .catch(error => { control.replaceWith(document.createTextNode(error.message)); });
    if (pending) signStagedOrders(BOARD?.player, [pending], { checkOnly: true }).catch(() => {});
    if (unchecked) checkOrderReadiness(BOARD?.player, unchecked);
    if (control.dataset.orderPlanKeep) keepChange(BOARD?.player, `o:${control.dataset.orderPlanKeep}`);
    if (control.dataset.orderPlanRemoveGoals) removeOrderPlan('goals', control.dataset.orderPlanRemoveGoals);
    if (drafts.some(entry => entry.id === control.dataset.orderPlanRemoveDrafts && !entry.submission)) {
      removeOrderPlan('drafts', control.dataset.orderPlanRemoveDrafts);
    }
  } catch (error) {
    control.replaceWith(document.createTextNode(error.message));
  }
});
