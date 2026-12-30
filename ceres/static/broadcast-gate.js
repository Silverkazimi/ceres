import { requestWalletBroadcast, walletCanSignTransaction } from './wallet.js';
import { prepareQueueBatch, signQueuedTransaction, withQueueSigningLock, hasSignedQueueClaim, reviewedActiveLockOperation, isActiveWorkOrder, SIGNED_QUEUE_EXPIRY_MS } from './transaction-queue.js';
import { afterWalletSilence, allConfirmations, attachTransaction, beginAttempt, beginRefusal, confirmationState, findSignedTransaction, linkAdmission, markAnswered, markConfirmation, markSilent, markWalletFailed, markWalletNeverAsked, startBegin, subscribeAll, subscribeConfirmation, WALLET_SILENCE_MS } from './shared-confirmer.js';
import { askRight, endRight } from './changes-store.js';

export const KEYCHAIN_RESPONSE_TIMEOUT_MS = WALLET_SILENCE_MS;  // the deadline itself lives in shared-confirmer.js

const BROADCAST_CLAIMS_KEY = 'ceres:broadcast-claims:v1:';
const BROADCAST_CLAIMS = new Set();

function lockName(account) {
  return `ceres:broadcast:${String(account || '').toLowerCase()}`;
}

function withAccountLock(account, callback, signal) {
  const name = lockName(account);
  if (globalThis.navigator?.locks?.request) {
    return globalThis.navigator.locks.request(name, { mode: 'exclusive', ...(signal ? { signal } : {}) }, callback);
  }
  const error = new Error('This browser cannot safely coordinate account broadcasts across tabs. Use a browser with Web Locks support.');
  error.gateUnavailable = true;
  error.retryable = true;
  return Promise.reject(error);
}

function broadcastRequestIdentities(account, operations) {
  const player = String(account || '').toLowerCase();
  const identities = [...new Set((operations || []).map((operation) => {
    const [type, body] = Array.isArray(operation) ? operation : [];
    let nonce;
    try { nonce = JSON.parse(body?.json)?.n; } catch (_) { /* exact operation is the fallback identity */ }
    return nonce === undefined || nonce === null
      ? JSON.stringify([player, operation])
      : JSON.stringify([player, type, body?.id || '', String(nonce)]);
  }))];
  return identities.length ? identities : [JSON.stringify([player, operations])];
}

function broadcastClaimsKey(account) {
  return `${BROADCAST_CLAIMS_KEY}${encodeURIComponent(String(account || '').toLowerCase())}`;
}

function storedBroadcastClaims(account) {
  try {
    if (!globalThis.localStorage) return null;
    const stored = JSON.parse(globalThis.localStorage.getItem(broadcastClaimsKey(account)) || '[]');
    return Array.isArray(stored) && stored.every((item) => typeof item === 'string') ? stored : null;
  } catch (_) {
    return null;
  }
}

function writeBroadcastClaims(account, claims) {
  try {
    globalThis.localStorage.setItem(broadcastClaimsKey(account), JSON.stringify(claims));
    return true;
  } catch (_) {
    return false;
  }
}

function claimStorageError() {
  const error = new Error('Safe broadcast tracking is unavailable in this browser. Enable site storage, then restage before signing.');
  error.gateUnavailable = true;
  error.broadcasted = false;
  error.retryable = false;
  return error;
}

function duplicateBroadcastError() {
  const error = new Error('Never a second broadcast — this exact signed request was already handed to a wallet. Restage to create a new request and nonce.');
  error.duplicateBroadcast = true;
  error.ambiguousBroadcast = true;
  error.broadcasted = true;
  error.retryable = false;
  return error;
}

function claimBroadcastRequest(account, operations) {
  const identities = broadcastRequestIdentities(account, operations);
  const stored = storedBroadcastClaims(account);
  if (!stored) throw claimStorageError();
  if (identities.some((identity) => BROADCAST_CLAIMS.has(identity) || stored.includes(identity))) throw duplicateBroadcastError();
  identities.forEach((identity) => BROADCAST_CLAIMS.add(identity));
  if (!writeBroadcastClaims(account, stored.concat(identities))) {
    identities.forEach((identity) => BROADCAST_CLAIMS.delete(identity));
    throw claimStorageError();
  }
  return identities;
}

function releaseBroadcastRequest(account, identities) {
  identities.forEach((identity) => BROADCAST_CLAIMS.delete(identity));
  const released = new Set(identities);
  const stored = storedBroadcastClaims(account);
  if (stored && !writeBroadcastClaims(account, stored.filter((item) => !released.has(item)))) throw claimStorageError();
  dispatchBroadcastRequestReleased(account, released);
}

function dispatchBroadcastRequestReleased(account, identities) {
  try {
    window.dispatchEvent(new CustomEvent('ceres:broadcast-request-released', {
      detail: { account: String(account || '').toLowerCase(), identities: [...identities] },
    }));
  } catch (_) { /* no window in tests */ }
}

const ADMISSION_KEY = 'ceres:pending-custom-ops:v1:';
const CUSTOM_OP_LIMIT = 5;
let admissionSequence = 0;

function newAdmissionInstanceId() {
  const uuid = globalThis.crypto?.randomUUID?.();
  if (uuid) return uuid;
  if (globalThis.crypto?.getRandomValues) {
    const words = new Uint32Array(4);
    globalThis.crypto.getRandomValues(words);
    return [...words].map((word) => word.toString(16).padStart(8, '0')).join('');
  }
  admissionSequence += 1;
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}-${admissionSequence.toString(36)}`;
}

function admissionKey(account) { return ADMISSION_KEY + encodeURIComponent(String(account).toLowerCase()); }
function pendingCustomOps(account) {
  try {
    let rows = JSON.parse(globalThis.localStorage.getItem(admissionKey(account)) || '[]');
    if (!Array.isArray(rows) || rows.some((row) => !row || typeof row.id !== 'string'
      || !Number.isInteger(row.count) || row.count < 1 || row.count > CUSTOM_OP_LIMIT
      || (row.txId !== null && typeof row.txId !== 'string')
      || (row.claimIds !== undefined && (!Array.isArray(row.claimIds) || !row.claimIds.length
        || row.claimIds.some((identity) => typeof identity !== 'string') || !row.claimIds.includes(row.id)))
      || (row.instanceId !== undefined && (typeof row.instanceId !== 'string' || !row.instanceId))
      || (row.budgetActive !== undefined && typeof row.budgetActive !== 'boolean')
      || (row.createdAt !== undefined && (typeof row.createdAt !== 'string' || !Number.isFinite(Date.parse(row.createdAt)))))) throw new Error();
    const now = Date.now();
    let changed = false;
    const storedClaims = rows.some((row) => row.claimIds === undefined) ? storedBroadcastClaims(account) : null;
    rows = rows.map((row) => {
      const migrated = { ...row };
      if (migrated.createdAt === undefined) {
        const legacyTimestamp = [migrated.timestamp, migrated.created_at].find((value) => typeof value === 'string' && Number.isFinite(Date.parse(value)));
        migrated.createdAt = legacyTimestamp || new Date(now - SIGNED_QUEUE_EXPIRY_MS).toISOString();
        changed = true;
      }
      if (migrated.claimIds === undefined) {
        const claimIndex = storedClaims?.indexOf(row.id) ?? -1;
        migrated.claimIds = claimIndex >= 0 ? storedClaims.slice(claimIndex, claimIndex + row.count) : [row.id];
        changed = true;
      }
      if (migrated.instanceId === undefined) {
        migrated.instanceId = newAdmissionInstanceId();
        changed = true;
      }
      if (migrated.budgetActive === undefined) {
        migrated.budgetActive = true;
        changed = true;
      }
      return migrated;
    });
    if (changed) saveCustomOps(account, rows);
    return rows;
  } catch (_) { throw claimStorageError(); }
}
function activeAdmissions(account) {
  return pendingCustomOps(account).filter((row) => row.budgetActive);
}
function saveCustomOps(account, rows) {
  try {
    globalThis.localStorage.setItem(admissionKey(account), JSON.stringify(rows));
  }
  catch (_) { throw claimStorageError(); }
}
function recoverStoredAdmissions() {
  try {
    const keys = [];
    for (let index = 0; index < Number(globalThis.localStorage?.length || 0); index += 1) {
      const key = globalThis.localStorage.key(index);
      if (key?.startsWith(ADMISSION_KEY)) keys.push(key);
    }
    keys.forEach((key) => {
      try { pendingCustomOps(decodeURIComponent(key.slice(ADMISSION_KEY.length))); } catch (_) { /* Account access will surface storage errors. */ }
    });
  } catch (_) { /* Storage availability is checked before signing. */ }
}
recoverStoredAdmissions();
// fix round 1 (F2): an admission row knows its confirmer action (`confirmId`, `attempt`). Whoever learns the proof
// the wallet, the own-history finder, another tab, a reload -- the admission follows it: a proven id is attached (its
// inclusion probe can then free the budget), a final game verdict frees the budget, a proven "never sent" frees the
// budget AND releases the claim. Nothing depends on which code path attached the id first.
function reconcileAdmissionsWith(row) {
  if (!row?.account || !row.id) return;
  let rows;
  try { rows = pendingCustomOps(row.account); } catch (_) { return; }
  for (const admission of rows) {
    if (admission.confirmId !== row.id || (admission.attempt && row.attempt && admission.attempt !== row.attempt)
      || admission.instanceId !== row.admissionInstanceId) continue;   // only the instance this attempt created
    try {
      if (row.state === 'never-sent' && (!row.txId || row.neverSentBy === 'chain')) {
        if (admission.budgetActive || storedBroadcastClaims(row.account)?.some(id => admission.claimIds.includes(id))) {
          resolveAdmission(row.account, admission, false, { releaseClaim: true });
          if (admission.txId) releaseBroadcastRequest(row.account, admission.claimIds);
        }
      } else if (row.state === 'confirmed' || row.state === 'refused') {
        if (admission.budgetActive || admission.txId === null) resolveAdmission(row.account, admission, true);
      } else if (row.txId && admission.txId === null) {
        const current = pendingCustomOps(row.account);
        saveCustomOps(row.account, current.map(item => item.id === admission.id && item.instanceId === admission.instanceId && item.txId === null ? { ...item, txId: row.txId } : item));
        dispatchBroadcastRequestReleased(row.account, admission.claimIds);
      }
    } catch (_) { /* storage unavailable: the conservative budget stays */ }
  }
}
subscribeAll(reconcileAdmissionsWith);
try { allConfirmations().forEach(reconcileAdmissionsWith); } catch (_) { /* reload rehydration is best effort; events follow */ }
function customOpCount(operations) {
  return operations.filter(([type]) => ['custom_json', 'custom', 'custom_binary'].includes(type)).length;
}
function pendingWalletRequestsStopped(rows, requiredCount) {
  const count = rows.length;
  const error = new Error(`${count === 1 ? 'An earlier wallet request is' : `${count} earlier wallet requests are`} still being checked with Hive. This transaction was not sent. Ceres keeps checking and this clears itself.`);
  error.broadcasted = false;
  error.retryable = true;
  error.pendingWalletRequests = count;
  error.pendingWalletOperations = rows.reduce((sum, row) => sum + row.count, 0);
  error.requiredCustomOperations = requiredCount;
  error.recoveryAction = 'check-pending-wallet-requests';
  return error;
}
async function probeAdmission(account, row) {
  // A10: no-id recovery cannot discover transactions through history.
  if (!row.txId) return { included: null, block_num: null };
  // Fix round 3 (N3): the server proves a known id absent only for a named attempt whose pre-sign begin it recorded.
  let attempt = null;
  try { attempt = row.confirmId ? allConfirmations().find(item => item.id === row.confirmId && (!row.attempt || (item.attempt || 1) === row.attempt)) : null; } catch (_) { attempt = null; }
  let timer;
  try {
    return await Promise.race([
      fetch(`/api/op-inclusion?player=${encodeURIComponent(String(account).toLowerCase())}`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ tx_id: row.txId, claim_ids: row.claimIds, created_at: row.createdAt,
          ...(attempt?.attemptId ? { intent: attempt.attemptId } : {}), ...(attempt?.beginToken ? { begin_token: attempt.beginToken } : {}) }),
      }).then((response) => response.ok ? response.json() : null),
      new Promise((resolve) => { timer = setTimeout(() => resolve(null), 5000); }),
    ]);
  } catch (_) {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

function resolveAdmission(account, row, included, { releaseClaim = false } = {}) {
  const rows = pendingCustomOps(account);
  const current = rows.find((candidate) => candidate.id === row.id && candidate.instanceId === row.instanceId);
  if (!current || current.txId !== row.txId || current.budgetActive !== row.budgetActive) return false;
  if (included === false && current.txId === null) {
    // the chain has said this request never arrived, so its identity must be
    // released, not merely announced. Marking the row inactive and firing the event
    // alone left the identity claimed forever, so the next press of Sign was refused in
    // the browser as a duplicate and the wallet was never called. The Changes path is
    // the only one that crosses this budget, which is why harvest kept working.
    saveCustomOps(account, rows.map((candidate) => candidate.id === row.id && candidate.instanceId === row.instanceId
      ? { ...candidate, budgetActive: false } : candidate));
    if (releaseClaim) releaseBroadcastRequest(account, current.claimIds);
    else dispatchBroadcastRequestReleased(account, current.claimIds);
    return true;
  }
  saveCustomOps(account, rows.filter((candidate) => candidate.id !== row.id || candidate.instanceId !== row.instanceId));
  if (included === false) releaseBroadcastRequest(account, current.claimIds);
  return true;
}

async function releaseProvenAdmissions(account) {
  const rows = activeAdmissions(account);
  if (!rows.length) return;
  const inclusions = await Promise.all(rows.map((row) => probeAdmission(account, row)));
  rows.forEach((row, index) => {
    const inclusion = inclusions[index];
    if (inclusion?.included === false) resolveAdmission(account, row, false, { releaseClaim: true });
    else if (inclusion?.included === true) resolveAdmission(account, row, true);
  });
}

function releaseAdmission(account, row) {
  return resolveAdmission(account, row, false);
}

export async function recoverPendingBroadcastRequests(account, requiredCount = 1) {
  const rows = activeAdmissions(account);
  let released = 0;
  let included = 0;
  let pending = 0;
  const inclusions = await Promise.all(rows.map((row) => probeAdmission(account, row)));
  rows.forEach((row, index) => {
    const inclusion = inclusions[index];
    if (inclusion?.included === false && resolveAdmission(account, row, false, { releaseClaim: true })) released += 1;
    else if (inclusion?.included === true && resolveAdmission(account, row, true)) included += 1;
    else pending += 1;
  });
  const remainingRows = activeAdmissions(account);
  const remainingOperations = remainingRows.reduce((sum, row) => sum + row.count, 0);
  // carry the server's own "ask again in N seconds" back to the surface, so it
  // can show a real wait instead of an open-ended promise that it clears itself.
  const waits = inclusions.map((inclusion) => Number(inclusion?.retry_after)).filter((value) => Number.isFinite(value) && value > 0);
  return {
    released, included, pending, remaining: remainingRows.length, remainingOperations,
    retryAfter: waits.length ? Math.min(...waits) : null,
    blocked: remainingOperations + requiredCount > CUSTOM_OP_LIMIT,
  };
}

// Ceres resolves pending wallet requests itself. The maintainer never inspects the
// chain and never presses a recovery control: his only action is to sign. This runs the
// same bounded inclusion probe automatically -- on load, when a signing surface opens
// and on a slow repeat while anything is still unresolved. It fails closed: only a
// definitive not-included verdict releases a request, so a slow or unreachable node can
// never be mistaken for "never sent".
const AUTO_RESOLVE_INTERVAL_MS = 45000;
let autoResolveTimer = null;
let autoResolveAccount = null;
let autoResolveRunning = false;

function dispatchPendingRequestsResolved(account, result) {
  try {
    window.dispatchEvent(new CustomEvent('ceres:pending-requests-resolved', {
      detail: { account: String(account || '').toLowerCase(), ...result },
    }));
  } catch (_) { /* no window in tests */ }
}

export async function resolvePendingBroadcastRequestsNow(account, requiredCount = 1) {
  if (!account || autoResolveRunning) return null;
  if (!activeAdmissions(account).length) return null;
  autoResolveRunning = true;
  try {
    const result = await recoverPendingBroadcastRequests(account, requiredCount);
    if (result && (result.released || result.included)) dispatchPendingRequestsResolved(account, result);
    return result;
  } catch (_) {
    return null;
  } finally {
    autoResolveRunning = false;
  }
}

export function stopPendingBroadcastAutoResolve() {
  if (autoResolveTimer) clearInterval(autoResolveTimer);
  autoResolveTimer = null;
  autoResolveAccount = null;
}

export function startPendingBroadcastAutoResolve(account) {
  const name = String(account || '').toLowerCase();
  if (!name) return;
  if (autoResolveTimer && autoResolveAccount === name) {
    resolvePendingBroadcastRequestsNow(name).catch(() => {});
    return;
  }
  stopPendingBroadcastAutoResolve();
  autoResolveAccount = name;
  resolvePendingBroadcastRequestsNow(name).catch(() => {});
  try {
    autoResolveTimer = setInterval(() => {
      if (!activeAdmissions(name).length) { stopPendingBroadcastAutoResolve(); return; }
      resolvePendingBroadcastRequestsNow(name).catch(() => {});
    }, AUTO_RESOLVE_INTERVAL_MS);
  } catch (_) { /* no timers in tests */ }
}

export async function releasePendingBroadcastRequests(account, operationGroups) {
  const groups = (operationGroups || []).filter((operations) => Array.isArray(operations) && operations.length);
  const requestedIds = new Set(groups.flatMap((operations) => broadcastRequestIdentities(account, operations)));
  const rows = activeAdmissions(account).filter((row) => requestedIds.has(row.id));
  let releasedAll = true;
  for (const row of rows) {
    const inclusion = await probeAdmission(account, row);
    if (inclusion?.included === false) releasedAll = releaseAdmission(account, row) && releasedAll;
    else if (inclusion?.included === true) releasedAll = resolveAdmission(account, row, true) && releasedAll;
    else releasedAll = false;
  }
  return releasedAll;
}

// a request the chain can never judge must not hold the account hostage.
// Some requests cannot be looked up at all -- an operation whose payload carries no
// nonce has no checkable identity -- so the probe answers "unknown" forever and every
// later signing attempt was refused before the wallet was called. Once a request is
// older than the window in which Hive would certainly have included it, it stops
// counting against the per-block budget. Its claim is KEPT, so that exact signed
// envelope can still never be sent twice; each new preview mints a fresh nonce, so the
// maintainer's staged changes are untouched and he never has to undo or restage anything.
const BUDGET_RETIREMENT_MS = 10 * 60 * 1000; // same window as the signed-queue expiry

function retireFromBudget(account, row) {
  const age = Date.now() - Date.parse(row.createdAt || 0);
  if (!Number.isFinite(age) || age < BUDGET_RETIREMENT_MS) return false;
  const rows = pendingCustomOps(account);
  const current = rows.find((candidate) => candidate.id === row.id && candidate.instanceId === row.instanceId);
  if (!current || !current.budgetActive) return false;
  saveCustomOps(account, rows.map((candidate) => candidate.id === row.id && candidate.instanceId === row.instanceId
    ? { ...candidate, budgetActive: false } : candidate));
  return true;
}

// the next
// chunk of a batch waits for the previous one to be proven on chain -- one check a second for up to 30 s (a Hive block is
// 3 s, plus indexing), for requests with or without a transaction ID. Only a definitive verdict frees the budget, so a
// slow node still never counts as "never sent" and nothing is ever broadcast twice.
const BUDGET_WAIT_ATTEMPTS = 30;
const BUDGET_WAIT_STEP_MS = 1000;
async function waitForCustomOpBudget(account, count, preparationSignal) {
  for (let attempt = 0; attempt < BUDGET_WAIT_ATTEMPTS; attempt += 1) {
    preparationSignal?.throwIfAborted();
    const rows = activeAdmissions(account);
    if (rows.reduce((sum, row) => sum + row.count, count) <= CUSTOM_OP_LIMIT) return;
    const first = rows[0];
    const inclusion = await probeAdmission(account, first);
    if (inclusion?.included === false) {
      if (first.txId) resolveAdmission(account, first, false, { releaseClaim: true });
      else releaseAdmission(account, first);
      continue;
    }
    if (inclusion?.included === true && (!first.txId || (Number.isInteger(inclusion.block_num) && inclusion.block_num > 0))) {
      // Re-read: a late wallet callback may have updated an outstanding record.
      resolveAdmission(account, first, true);
      continue;
    }
    if (retireFromBudget(account, first)) continue; // unjudgeable and long past its window
    if (attempt < BUDGET_WAIT_ATTEMPTS - 1) await new Promise((resolve) => setTimeout(resolve, BUDGET_WAIT_STEP_MS));
  }
  const rows = activeAdmissions(account);
  if (rows.reduce((sum, row) => sum + row.count, count) > CUSTOM_OP_LIMIT) throw pendingWalletRequestsStopped(rows, count);
}

function walletFailure(response) {
  if (response?.signingRejected || response?.declined) {
    const error = new Error('Signing rejected in the Keychain app');
    error.signingRejected = true;
    error.declined = true;
    error.retryable = true;
    error.broadcasted = false;
    error.ambiguousBroadcast = false;
    return error;
  }
  if (response?.stillChecking) {
    const error = new Error('Ceres is still checking whether the wallet sent this');
    error.retryable = false;
    error.broadcasted = true;
    error.ambiguousBroadcast = true;
    error.stillChecking = true;
    return error;
  }
  if (response?.walletError) {   // the phone or the relay reported an error; the confirmer reads Hive before it says "not sent"
    const error = new Error(`The wallet reported: ${response.walletError}`);
    Object.assign(error, { walletError: response.walletError, retryable: false, broadcasted: true, ambiguousBroadcast: true });
    return error;
  }
  if (response?.notSent) {
    const error = new Error(response.error || 'The wallet did not receive this request.');
    error.retryable = true;
    error.broadcasted = false;
    error.ambiguousBroadcast = false;
    return error;
  }
  const raw = JSON.stringify(response?.error || response || {});
  const blockLimit = /HIVE_CUSTOM_OP_BLOCK_LIMIT|limit_custom_op_count|already submitted .*custom json operation/i.test(raw);
  const rejected = blockLimit || /assert_exception|Assert Exception/.test(raw);
  const cancelled = /cancel|denied|reject.*user|user.*reject/i.test(raw);
  const error = new Error(blockLimit
    ? 'Hive rejected this signed transaction because the account reached its per-block operation limit. This batch was not accepted; earlier batches may already have completed. Refresh the harvest before signing the remaining plots.'
    : rejected ? 'Hive rejected the signed transaction. This batch was not accepted; check the wallet for the rejection reason.'
      : cancelled ? 'The wallet request was cancelled. This transaction was not sent.'
        : 'The wallet did not say whether it sent this request. Ceres will not offer it again until it has been checked.');
  // S10 / L2-01: only an OUTCOME the wallet or Hive stated (a refusal, a cancel, a chain rejection, an explicit "not sent") counts as
  // not sent. A null answer or an unclassified failure is unknown: the claim stays, the request is not offered for signing again.
  // A duplicate-transaction assertion means an identical request may already be on chain: that is the opposite of "not sent".
  const duplicate = /duplicate|already (?:been )?(?:applied|included|processed)/i.test(raw);
  const known = (blockLimit || rejected || cancelled) && !duplicate;
  const ambiguous = Boolean(response?.ambiguousBroadcast) || !known;
  error.broadcastRejected = rejected;
  error.retryable = !ambiguous;
  error.broadcasted = ambiguous;
  error.ambiguousBroadcast = ambiguous;
  return error;
}

// fix round 2 (astra-r2 P0-1): did this wallet answer END the request, so it can no longer be signed later? Any
// Keychain callback does (the extension calls back once, when its prompt is finished). A HiveAuth answer does unless it is
// the relay's uncertain one (watchdog, expiry of the relay wait, transport): then the app may still show and sign it.
function walletClosed(response) {
  return Boolean(response) && !response.ambiguousBroadcast && !response.stillChecking;
}

function announceSigned(account, txId) {
  try { window.dispatchEvent(new CustomEvent('ceres:tx-signed', { detail: { txId, account } })); } catch (_) { /* no window in tests */ }
}

function pendingAttemptRefusal() {
  const error = new Error('This action is already waiting for your wallet. Nothing was sent again.');
  error.broadcasted = false;
  error.retryable = false;
  error.attemptStillPending = true;
  return error;
}

// Staged changes are signed by one page of one device (changes-store.js): the right comes before the attempt, and the proven outcome ends it.
// `metadata.staged` = { ids, stays, final } names them. Without it this transaction belongs to no staged change, and its attempt starts at once: a screen
// that begins to follow it in the same moment must find this attempt, not the one before.
function followStagedRight(right, account, operations, attempt) {
  const stop = subscribeConfirmation(account, operations, row => {
    if (!row || (row.attempt || 1) !== attempt || row.state === 'pending') return;
    // "Never sent" can still turn out to be on Hive later; then the change is taken out after all.
    if (row.state === 'confirmed') { stopSoon(); endRight(right, 'placed', row.txId); }
    else if (row.state === 'refused') endRight(right, 'refused', row.txId);
    // A phone that never answered is not a phone that said no: its request can still be approved. Only Hive ends that one.
    else endRight(right, right.wallet === 'sends' && row.neverSentBy === 'wallet-expired' ? 'left' : 'not_sent');
  });
  const stopSoon = () => queueMicrotask(() => stop());
}

async function requestBroadcastPromise(account, operations, onResponse, authority, metadata = {}) {
  metadata.preparationSignal?.throwIfAborted();
  const requestIdentities = claimBroadcastRequest(account, operations);
  const count = customOpCount(operations);
  const admissionId = requestIdentities[0];
  const admissionInstanceId = newAdmissionInstanceId();
  let attemptRow;
  // (F1): never re-begin an attempt that is still pending (its begin token was issued once); leave its row alone.
  if (confirmationState(account, operations)?.state === 'pending') { releaseBroadcastRequest(account, requestIdentities); throw pendingAttemptRefusal(); }
  // Round 4 (aletheia-verdict-r4 3): routing's claim is released only by the server's own proof (`holdsServerClaim`).
  let right = null;
  try {
    if (metadata?.staged) right = await askRight(account, metadata.staged, operations, 'sends');
    attemptRow = beginAttempt(account, operations, { holdsServerClaim: metadata?.holdsServerClaim === true,
      actionId: metadata?.actionId || null, staged: right?.id || null });
    if (right) followStagedRight(right, account, operations, attemptRow.attempt);
  } catch (error) { if (right) endRight(right, 'not_sent'); releaseBroadcastRequest(account, requestIdentities); throw error; }
  // Round 4 (aletheia-verdict-r4 6): the begin starts now, while the admission is written; it is awaited below, before
  // the wallet opens.
  const begun = startBegin(account, operations);
  if (count) {
    try { saveCustomOps(account, [...pendingCustomOps(account), {
      id: admissionId, instanceId: admissionInstanceId, claimIds: requestIdentities,
      count, txId: null, budgetActive: true, createdAt: new Date().toISOString(),
      confirmId: attemptRow.id, attempt: attemptRow.attempt,
    }]); }
    catch (error) {
      releaseBroadcastRequest(account, requestIdentities);
      if (right) endRight(right, 'not_sent');   // the wallet was never asked
      throw error;
    }
    try { linkAdmission(account, operations, admissionInstanceId); } catch (_) { /* the conservative budget stays */ }
  }
  const updateAdmission = (txId, remove = false) => {
    if (!count) return false;
    const rows = pendingCustomOps(account);
    const found = rows.some((row) => row.id === admissionId && row.instanceId === admissionInstanceId && row.txId === null);
    if (!found) return false;
    saveCustomOps(account, remove
      ? rows.filter((row) => row.id !== admissionId || row.instanceId !== admissionInstanceId)
      : rows.map((row) => row.id === admissionId && row.instanceId === admissionInstanceId && row.txId === null ? { ...row, txId } : row));
    return found;
  };
  const requestError = (error) => {
    error.broadcastRequestId = admissionId;
    error.broadcastRequestIds = requestIdentities;
    return error;
  };
  // fix round 3 (astra-review-r3 N1): the server records this attempt's begin BEFORE the wallet is asked (bounded
  // by BEGIN_BOUND_MS); its begin token is the pre-sign oldest edge of any later proof that it was never sent. Without
  // without the token the wallet stays closed and this attempt ends before signing.
  if (!(await begun)) {
    const refused = beginRefusal(account, operations);   // IN-1264 round 5: the server's 409 reason, when it gave one
    releaseBroadcastRequest(account, requestIdentities);
    markConfirmation(account, operations, 'never-sent', { by: 'begin-failed', error: 'Could not record the signing attempt. Nothing was sent.' });
    const error = new Error('Could not record the signing attempt. Nothing was sent. Please try again.');
    error.broadcasted = false;
    error.beginFailed = true;   // IN-1264: a flow that cannot retry (routing holds its claim) shows its own text
    if (refused) error.beginRefused = refused;
    throw error;
  }
  if (metadata.preparationSignal?.aborted) {
    updateAdmission(null, true);
    releaseBroadcastRequest(account, requestIdentities);
    const error = new Error('The claim check was cancelled before opening the wallet.');
    markConfirmation(account, operations, 'never-sent', { by: 'preparation-cancelled', error: error.message });
    throw requestError(Object.assign(error, { broadcasted: false }));
  }
  return new Promise((resolve, reject) => {
    let timedOut = false;
    let finished = false;
    let recoveryStarted = false;
    let walletIdSeen = false;
    let resolvePendingBroadcast;
    let rejectPendingBroadcast;
    const pendingBroadcast = new Promise((pendingResolve, pendingReject) => {
      resolvePendingBroadcast = pendingResolve;
      rejectPendingBroadcast = pendingReject;
    });
    pendingBroadcast.catch(() => {});
    let deliveredId = null;     // the id already handed to onResponse (finder or wallet): never rendered twice (F3)
    const acceptId = (txId, late = false, fromWallet = false) => {
      if (finished) {
        // After the hand-off (ambiguous answer): the proof is attached and the admission follows it whoever found it
        // first -- the finder, a late wallet answer or another tab (F2: idempotent, never skipped).
        let updated = false;
        try { updated = updateAdmission(txId); } catch (_) { /* Keep the conservative budget. */ }
        const known = confirmationState(account, operations);
        if (fromWallet || !known?.txId || (known.attempt || 1) !== attemptRow.attempt) {
          try { attachTransaction(account, operations, txId, { attempt: attemptRow.attempt, walletCallback: fromWallet }); } catch (_) { /* an id the confirmer cannot read */ }
        }
        announceSigned(account, txId);
        if (updated) dispatchBroadcastRequestReleased(account, requestIdentities);
        resolvePendingBroadcast({ txId, blockNum: null });
        return;
      }
      finished = true;
      let admissionUpdated = false;
      try { admissionUpdated = updateAdmission(txId); } catch (_) { /* Preserve the receipt if storage is unavailable. */ }
      try { attachTransaction(account, operations, txId, { attempt: attemptRow.attempt, walletCallback: fromWallet }); } catch (_) { /* never undo a wallet broadcast over storage */ }
      announceSigned(account, txId);
      if (admissionUpdated && late) dispatchBroadcastRequestReleased(account, requestIdentities);
      if (timedOut) resolvePendingBroadcast({ txId, blockNum: null });
      resolve(txId);
    };
    // an ambiguous or missing answer is handed to the shared confirmer at once (own-history finder, )
    // and the caller learns "sent, id unknown" without delay; its confirmAction shows the automatic state line and
    // picks up the id when the finder or a late wallet answer supplies it. Nothing here waits or gives up.
    const recover = (detail = {}) => {
      if (recoveryStarted || finished) return;
      recoveryStarted = true;
      // The hand-off is subscribed to the confirmer's proof (HIGH-1, F2): a found id resolves `pendingBroadcast`, a
      // proven "never sent" rejects it as retryable (the screen re-enables its Sign) and releases the admission and claim.
      const attempt = attemptRow.attempt;
      const stop = subscribeConfirmation(account, operations, row => {
        if (!row || (row.attempt || 1) !== attempt) return;
        if (row.txId && !walletIdSeen && deliveredId !== row.txId) {
          deliveredId = row.txId;
          try { onResponse?.({ success: true, result: { id: row.txId }, lateSigned: true }, { recovered: true }); } catch (_) {}
          acceptId(row.txId, true);
        }
        if (row.state === 'never-sent' && !row.txId) {
          stop();
          const error = new Error(row.error || 'Hive has no record of this transaction. It was not sent.');
          error.broadcasted = false; error.retryable = true; error.neverSent = true; error.ambiguousBroadcast = false;
          rejectPendingBroadcast(requestError(error));
        } else if (row.state !== 'pending') stop();
      });
      findSignedTransaction(account, operations).catch(() => {});
      const error = new Error('Signed — the wallet did not return the transaction id. Ceres is finding it on Hive; nothing will be sent again.');
      for (const [name, value] of Object.entries(detail)) if (value !== undefined) error[name] = value;
      error.ambiguousBroadcast = true; error.broadcasted = true; error.retryable = false; error.confirmPending = true;
      error.pendingBroadcast = pendingBroadcast;
      finished = true;
      // pendingBroadcast stays open: a late wallet answer or the finder still resolves it with the id.
      reject(requestError(error));
    };
    const cancelSilence = afterWalletSilence(() => {
      timedOut = true;
      // P0-1: silence is not an answer. The finder starts; the request stays open (it may still be approved).
      try { markSilent(account, operations, { attempt: attemptRow.attempt }); } catch (_) {}
      recover({ keychainTimedOut: true });
    });
    try {
      metadata.onWalletRequested?.();
      requestWalletBroadcast(account, operations, (response) => {
        cancelSilence();
        // IN-0888: Ceres' own watchdog firing is not a wallet answer (the request stays silent); HiveAuth's report that its
        // own request expired unsigned ends this attempt as "never asked" (the confirmer; a later chain hit still wins).
        if (response?.walletNoAnswer || response?.walletExpired) { try { markSilent(account, operations, { attempt: attemptRow.attempt }); } catch (_) {} }
        else if (response?.walletError) { try { markWalletFailed(account, operations, response.walletError, { attempt: attemptRow.attempt, openForMs: response.openForMs || 0 }); } catch (_) {} }
        else { try { markAnswered(account, operations, { attempt: attemptRow.attempt, closed: walletClosed(response) }); } catch (_) {} }
        const answeredId = response?.success ? (response.result?.id || response.result?.tx_id || response.tx_id || null) : null;
        // After the hand-off a repeated id (the finder's) or a late failure is not rendered again (F3: no regression).
        if (!recoveryStarted || (answeredId && answeredId !== deliveredId)) {
          if (answeredId) deliveredId = answeredId;
          try { onResponse?.(response, { timedOut }); } catch (_) { /* Receipt rendering must not undo a wallet broadcast. */ }
        }
        if (!response || !response.success) {
          const error = walletFailure(response);
          // LOW-7: once the own-history proof is running, a late wallet failure decides nothing: the claim and the budget
          // stay until the confirmer proves the outcome (the subscription above releases them on "never sent").
          if (recoveryStarted) {
            if (response?.walletExpired && response?.relayConfirmed === true) { try { markWalletNeverAsked(account, operations, { attempt: attemptRow.attempt }); } catch (_) {} }
            return;
          }
          if (!error.ambiguousBroadcast) {
            try { updateAdmission(null, true); } catch (_) { /* Retain conservative budget on storage failure. */ }
          }
          if (error.ambiguousBroadcast) {
            recover({ message: error.message, walletError: error.walletError, stillChecking: error.stillChecking, keychainTimedOut: error.keychainTimedOut });
            if (response?.walletExpired && response?.relayConfirmed === true) { try { markWalletNeverAsked(account, operations, { attempt: attemptRow.attempt }); } catch (_) {} }
            return;
          }
          if (metadata?.holdsServerClaim) markSilent(account, operations);
          else markConfirmation(account, operations, 'never-sent', { error: error.message });
          releaseBroadcastRequest(account, requestIdentities);
          finished = true;
          reject(requestError(error));
          return;
        }
        const signedKey = response.data?.key;
        if (signedKey && String(signedKey).toLowerCase() !== authority.toLowerCase()) {
          recover({ tierMismatch: true, keyTier: signedKey, message: `Wallet signed with ${signedKey}, not ${authority} — refused.` });
          return;
        }
        const txId = response.result?.id || response.result?.tx_id || response.tx_id;
        if (!txId) {
          recover();
          return;
        }
        walletIdSeen = true;
        acceptId(txId, response.lateSigned === true, true);
      }, authority);
    } catch (error) {
      cancelSilence();
      const failure = error instanceof Error ? error : new Error(String(error));
      failure.retryable = true;
      failure.broadcasted = false;
      if (metadata?.holdsServerClaim) markSilent(account, operations);
      else markConfirmation(account, operations, 'never-sent', { error: failure.message });
      releaseBroadcastRequest(account, requestIdentities);
      try { updateAdmission(null, true); } catch (_) { /* Keep conservative budget. */ }
      reject(requestError(failure));
    }
  });
}

// ( -- Ceres signs the market purchase with Keychain / HiveAuth, Active key): the one other
// reviewed Active operation. Exactly one sm_market_purchase built by the checkout (ceres/market_purchase.py): the official
// field order plus Ceres' app and nonce, DEC or CREDITS, 1-150 distinct listing ids, a positive price, this account only.
export function reviewedMarketPurchase(account, operations) {
  if (!Array.isArray(operations) || operations.length !== 1) return false;
  const [type, body] = operations[0] || [];
  if (type !== 'custom_json' || body?.id !== 'sm_market_purchase' || body.required_auths?.length !== 1
    || body.required_auths[0] !== account || body.required_posting_auths?.length !== 0) return false;
  let payload;
  try { payload = JSON.parse(body.json); } catch (_) { return false; }
  const items = payload?.items;
  return JSON.stringify(Object.keys(payload || {})) === '["currency","items","price","app","n"]'
    && (payload.currency === 'DEC' || payload.currency === 'CREDITS')
    && Array.isArray(items) && items.length >= 1 && items.length <= 150 && new Set(items).size === items.length
    && items.every((id) => typeof id === 'string' && /^[0-9a-f]{40}-[0-9]{1,4}$/.test(id))
    && typeof payload.price === 'number' && Number.isFinite(payload.price) && payload.price > 0
    && typeof payload.app === 'string' && payload.app.startsWith('ceres/') && /^[a-f0-9]{16}$/.test(payload.n || '');
}

function missingWorkOrderReview(operations, authority, metadata) {
  return authority === 'Active' && operations?.some(([, body]) => body?.id === 'sm_place_work_order')
    && !/^[a-f0-9]{32}$/.test(metadata?.actionId || '');
}

export const BroadcastGate = {
  broadcast(account, operations, onResponse, authority = 'Posting', metadata = {}) {
    if (!['Posting', 'Active'].includes(authority)) return Promise.reject(new Error('Unsupported signing authority.'));
    if (missingWorkOrderReview(operations, authority, metadata)) {
      return Promise.reject(new Error('Review registration is required to sign this work order.'));
    }
    if (authority === 'Active') {
      const valid = reviewedActiveLockOperation(account, operations, metadata?.reviewedActiveLock) || reviewedMarketPurchase(account, operations) || isActiveWorkOrder(account, operations, metadata?.reviewedWorkOrderApp) || (operations?.length === 1 && operations.every(([type, body]) => {
        let payload;
        try { payload = JSON.parse(body.json); } catch (_) { return false; }
        return type === 'custom_json' && body.id === 'sm_sps' && payload.action === 'token_transfer'
          && payload.params?.token === 'SPS' && /^(lpsid|lpdid):[1-9][0-9]*$/.test(payload.params.memo || '')
          && Number.isFinite(payload.params.qty) && payload.params.qty > 0
          && typeof payload.params.to === 'string' && typeof payload.params.n === 'string'
          && body.required_auths?.length === 1
          && body.required_auths[0] === account && body.required_posting_auths?.length === 0;
      }));
      if (!valid) return Promise.reject(new Error('Active authority is unavailable for this operation.'));
    }
    const signal = metadata.preparationSignal;
    return withQueueSigningLock(account, () => withAccountLock(account, async () => {
      signal?.throwIfAborted();
      // the inclusion check runs only when it can change the outcome -- an unresolved earlier request holds
      // one of THESE operations' identities, or this request would exceed the custom-op budget ( recovery).
      // Otherwise the next wallet opens at once, with no validation read in between ().
      const identities = new Set(broadcastRequestIdentities(account, operations));
      const pending = activeAdmissions(account);
      if (pending.some((row) => (row.claimIds || [row.id]).some((id) => identities.has(id)))
        || pending.reduce((sum, row) => sum + row.count, customOpCount(operations)) > CUSTOM_OP_LIMIT) await releaseProvenAdmissions(account);
      if (hasSignedQueueClaim(account, operations)) throw duplicateBroadcastError();
      const count = customOpCount(operations);
      if (count > CUSTOM_OP_LIMIT) {
        const error = new Error('This transaction exceeds Hive’s five custom-operation limit. Nothing was sent.');
        error.broadcasted = false;
        throw error;
      }
      if (count && activeAdmissions(account).reduce((sum, row) => sum + row.count, count) > CUSTOM_OP_LIMIT) {
        await waitForCustomOpBudget(account, count, signal);
      }
      const txId = await requestBroadcastPromise(account, operations, onResponse, authority, metadata);
      return { txId, blockNum: null };
    }, signal), signal);
  },
};

export async function prepareSigningBatch(account, operationGroups, authority = 'Posting', metadata = {}) {
  return prepareQueueBatch(account, operationGroups, authority, metadata);
}

export async function requestSignatureThroughGate(account, operations, onResponse, authority = 'Posting', prepared = null, metadata = {}) {
  const signal = metadata.preparationSignal;
  signal?.throwIfAborted();
  if (missingWorkOrderReview(operations, authority, metadata)) {
    throw new Error('Review registration is required to sign this work order.');
  }
  // `direct` asks the wallet to sign AND send in one request (Keychain requestBroadcast), as the game does for
  // the Active SPS transfer of a pool sale; Keychain showed no prompt for a sign-only Active request there.
  if (!walletCanSignTransaction(account) || metadata?.direct === true) {
    const broadcast = await BroadcastGate.broadcast(account, operations, onResponse, authority, metadata);
    return { ...broadcast, queued: false, submitted: Promise.resolve(broadcast) };
  }
  const holdsServerClaim = metadata?.holdsServerClaim === true;
  let startedAttempt = false;
  let right = null, followed = null, asked = false;
  const follow = row => { if (right && followed !== row.attempt) { followed = row.attempt; followStagedRight(right, account, operations, row.attempt); } };
  try {
    // Round 4 (aletheia-verdict-r4 6): without a prepared envelope the attempt and its begin start BEFORE the envelope
    // is built (head read), so the begin round trip overlaps it; it is still awaited before the wallet is asked.
    // (aletheia round 6 F1): the server issues a begin token only on an attempt's FIRST contact, so signing again
    // while the earlier attempt is still pending would fail its begin and then wrongly mark that attempt never-sent. A
    // pending attempt is refused here, before any begin, mark or wallet request; its row is left exactly as it is.
    if (confirmationState(account, operations)?.state === 'pending') throw pendingAttemptRefusal();
    if (metadata?.staged) right = await askRight(account, metadata.staged, operations, 'signs');
    const staged = right?.id || null;
    let begun = null;
    if (!prepared) {
      follow(beginAttempt(account, operations, { holdsServerClaim, actionId: metadata?.actionId || null, staged }));
      startedAttempt = true;
      begun = startBegin(account, operations);
    }
    const envelope = prepared || (await prepareQueueBatch(account, [operations], authority, metadata))[0];
    signal?.throwIfAborted();
    if (envelope.account !== String(account).toLowerCase() || envelope.authority !== authority
      || JSON.stringify(envelope.transaction.operations) !== JSON.stringify(operations)) throw new Error('Prepared transaction does not match this review.');
    // A fresh attempt (F3), anchored to the signed envelope's own expiration (F7) when it is known.
    follow(beginAttempt(account, operations, { holdsServerClaim, actionId: metadata?.actionId || null, staged,
      expiration: envelope.transaction?.expiration ? `${String(envelope.transaction.expiration).replace(/Z?$/, 'Z')}` : null }));
    startedAttempt = true;
    // Fix round 3 (N1): the server records the begin before the wallet signs (bounded; see requestBroadcastPromise).
    if (!(await (begun || startBegin(account, operations)))) {
      const refused = beginRefusal(account, operations);   // IN-1264 round 5: the server's 409 reason, when it gave one
      markConfirmation(account, operations, 'never-sent', { by: 'begin-failed', error: 'Could not record the signing attempt. Nothing was sent.' });
      // IN-1264: the wallet was never asked, so nothing was signed (broadcasted false); routing shows its own text.
      throw Object.assign(new Error('Could not record the signing attempt. Nothing was sent. Please try again.'),
        { broadcasted: false, beginFailed: true, ...(refused ? { beginRefused: refused } : {}) });
    }
    const queued = await signQueuedTransaction(right ? { ...envelope, right: { id: right.id, page: right.page } } : envelope,
      { preparationSignal: signal, onWalletRequested: () => { asked = true; metadata.onWalletRequested?.(); } });
    try { markAnswered(account, operations, { closed: true }); } catch (_) {}   // signed: the request is over
    try { attachTransaction(account, operations, queued.txId, { walletCallback: true }); } catch (_) { /* the queue row keeps the id */ }
    queued.submitted.then(result => {
      try { onResponse?.({ success: true, result: { id: result.txId }, data: { key: authority } }); } catch (_) {}
      announceSigned(account, result.txId);
    }).catch(error => { if (right && error?.broadcasted === false) endRight(right, 'not_sent'); });   // it never left this computer
    return queued;
  } catch (error) {
    if (right && (!asked || error.broadcasted !== true)) endRight(right, 'not_sent');
    if (error.broadcasted === undefined) { error.broadcasted = false; error.retryable = false; }
    if (error.broadcasted === false && !error.attemptStillPending && (startedAttempt || !signal?.aborted)) {
      if (holdsServerClaim) markSilent(account, operations);
      else markConfirmation(account, operations, 'never-sent', { error: error.message });
    }
    throw error;
  }
}

export async function requestBroadcastThroughGate(account, operations, onResponse, authority = 'Posting', metadata = {}) {
  const queued = await requestSignatureThroughGate(account, operations, onResponse, authority, null, metadata);
  return queued.submitted;
}
