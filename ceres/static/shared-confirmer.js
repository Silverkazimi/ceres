// the ONE confirmation module. Every signed action Ceres starts is confirmed here, from the chain and the
// game, never from the wallet answer alone (the ack is only a fast way to learn the transaction id).
// Owns, alone in ceres/static (G1, tests/ceres/test_ir9545_guards.py): every confirmation schedule, poller, wallet
// silence deadline and settlement wait. Flows hand in a one-shot `check` (their domain read: receipt, amounts) and
// render the state they are given: pending (honest wording), confirmed, refused (with the game's error), never-sent.
// Nothing here gives up and there is no manual control: a fast schedule, then spaced reads, then a slow read every five
// minutes for as long as the action is unresolved; an immediate read on page load, visibilitychange (visible) and
// pageshow. Absence is final only on the server's proof (own history covering the attempt's pre-sign begin at expiry
// or Hive reporting the known transaction expired-irreversible, both judged by the server's clock).
// Fix round 1 (, reviews astra-review.md F1-F10 and aletheia-verdict.md)
// an ACTION (account + exact operations) has numbered ATTEMPTS; a retry after "never sent" is a fresh pending attempt
// (F3); transitions are monotonic: a proven transaction id beats an inferred "never sent", a final game verdict is
// never overwritten by pending (F3)
// one storage key per action, merged monotonically, synchronised across tabs (storage event + BroadcastChannel); a
// failed write keeps the row in memory and is retried (F6)
// every request (finder, verdict, inclusion) is bounded and aborted (F4); known-id reads never go dormant (F4/F7)
// the own-history finder follows the SERVER's schedule and budget (/api/confirm/find: a few reads in the ten minutes
// after the wallet answered, then the one expiry read, all on the server's clock, counted per action on the server
// so two tabs share one budget) (F6/F7, )
// per-op verdicts are never manufactured from an aggregate refusal (F5).
// Fix round 2 (astra-review-r2 P0-1, P1-3, P1-4, P1-6; aletheia-verdict-r2 MEDIUM-1, LOW-2)
// wallet SILENCE is never an answer: `markSilent` starts the finder but the request stays OPEN; only a wallet answer
// that ends the request (`closed`) lets the server ever prove absence, and the server times it by its own clock
// late wallet proof is bound to the attempt that asked for it: an old attempt's answer never touches a newer one
// a cached final verdict never suppresses the flow's domain receipt read (reload-before-screen, another tab)
// a failed write falls back to sessionStorage and is flushed on pagehide (quota + close)
// a flow read that timed out is aborted and its late result is ignored.
// Fix round 3 (astra-review-r3 N1-N4, N6; aletheia-verdict-r3 L1, L4)
// the attempt's begin is RECORDED by the server before the wallet is asked: `announceBegin` awaits the server's answer
// (bounded, BEGIN_BOUND_MS) and keeps its begin token; the token is presented with every later report. Without the
// token (no answer in time) the server can never prove this attempt absent: it stays honestly pending
// every proof of absence is the attempt's own on the server (closure, scan, expiry result); a known id is "never
// sent" only on Hive's expired-irreversible status, never on one node's "not found"; once Hive has reported the id
// included, a later "absent" answer is ignored
// the no-id finder reads at the reference swap's offsets (server NORMAL_OFFSETS_S), so it is never slower than swap
// maintainer decision IN-0888 ("End it once the request expires"): an attempt whose wallet provably never answered
// HiveAuth reported its own request expired unsigned, or no wallet answer at all until the transaction's longest
// lifetime passed -- ends never-sent with WALLET_NEVER_ASKED (`neverSentBy: 'wallet-expired'`); its claim is released
// like any never-sent. The finder keeps looking for that attempt (24 h), and a chain hit reopens it. The server
// proves nothing from this: N1-N3 are untouched (routing's `/v2/unsent` still needs the server's own proof)
// maintainer decision IN-0889 ("One warning line"): when a row could only be kept in sessionStorage, subscribers of
// `subscribeStorage` are told (confirm-notices.js shows STORAGE_FULL); nothing is copied to the server.
// Fix round 4 (astra-review-r4 -, ; aletheia-verdict-r4 1-4)
// the IN-0888 lifetime ending is measured by the SERVER's clock (`unanswered_for_s` of /api/confirm/find: since the
// server's first record of the attempt, while it has recorded no wallet answer) and needs only what is persisted
// (`walletAsked`, no answer, no id), so it also ends a row restored after a reload or a closed tab
// HiveAuth's own expiry (also when it arrives after Ceres' watchdog) is applied once this browser's measured lead
// over the server clock has passed as well (`hiveAuthExpiredAt`), so a fast browser clock cannot end it early
// signing again after "never asked" keeps the old attempt as its own watched row (`detachedFrom`), with its own
// finder, begin token and verdict reader; the server never gives one attempt's transaction to another
// an attempt whose claim the SERVER must release (routing, `holdsServerClaim`) is never told "Starting again is
// safe": it stays pending with CLAIM_HELD_NEVER_ASKED until the server's own proof
// the ending text of every flow comes from `walletNeverAskedText`; the Keychain payment flows (SPS pool funding
// market purchase) whose prompt stayed open past the lifetime use PAYMENT_PROMPT_OPEN_ENDING (pending maintainer question).
// HiveAuth check 2026-12-25 (narrows IN-0888)
// no attempt ends "not sent" while Hive could not be read: every IN-0888 ending needs an own-history read that
// succeeded, was asked for after the request had ended (plus HISTORY_SETTLE_MS) and does not show the action
// an error the phone or the relay reported ends the wallet request (`markWalletFailed`): its reason is kept and shown
// and the attempt ends by the same rule. The error itself proves nothing (the phone may fail after it broadcast).
const PREFIX = 'ceres:confirm:v2:';
const INDEX_KEY = 'ceres:confirm:v2-index';
const LEGACY_KEY = 'ceres:confirm:v1';
const ACTION_MATCH_PREFIX = 'ceres:confirm:action-match:';
// Game/by-id reads: the swap schedule (/, the maintainer's reference, IN-0708) for 70 s, then every 10 s to
// 3 min, every 30 s to 10 min, every 60 s to Hive's longest lifetime, then every 5 min for as long as it takes.
export const CONFIRM_FAST_MS = [0, 2000, 4000, 8000, 12000, 18000, 26000, 36000, 50000, 70000];
export const CHECK_BOUND_MS = 30000;          // one read (the harvest verifier's former per-request bound, )
export const BEGIN_BOUND_MS = 2500;           // the wallet opens at the latest this long after Sign while the begin is recorded
export const WALLET_SILENCE_MS = 120000;     // the wallet has not answered at all: start the own-history finder
export const NEVER_SENT_AFTER_MS = 3900 * 1000; // Hive's longest expiry plus grace (display and schedule only; the server decides)
export const SLOW_READ_MS = 5 * 60 * 1000;   // past the lifetime: known-id recovery keeps reading on this slow schedule
const WINDOW_MS = 10 * 60 * 1000;
export const WALLET_NEVER_ASKED = 'Not sent: your wallet never asked you. Starting again is safe.';
// PENDING OWNER QUESTION ( round 4): what a Keychain payment (SPS pool funding, market purchase) says when its
// prompt stayed open for the transaction's whole lifetime. Until he answers it is the IN-0888 text; his answer is a
// one-line change here.
export const PAYMENT_PROMPT_OPEN_ENDING = 'Not sent: your wallet never asked you. Close any open Keychain window before starting again.';
// Aletheia r4 3: an attempt whose claim only the server can release (routing v2) is never told "Starting again is safe".
export const CLAIM_HELD_NEVER_ASKED = 'Your wallet never asked you. This step stays reserved because Ceres cannot prove it was not sent; nothing is sent again.';
const HIVEAUTH_EXPIRY_MARGIN_MS = 5000;   // over the measured browser lead: skew read error and relay-vs-server clock
// Owner 2026-12-27: a request the phone let run out says so at once; "send again" comes only after the history reads.
export const REQUEST_TIMED_OUT = 'The request timed out on your phone. Ceres is checking that nothing was sent. This takes about a minute.';
export const TIMED_OUT_NOT_SENT = 'The request timed out on your phone. Nothing was sent, so you can send it again.';
const HISTORY_SETTLE_MS = 15000;          // a transaction signed at the last moment is in the account's history by then
const HISTORY_AGAIN_MS = 60000;           // one node's history may lag: a second read, at least this long after the end, must agree
function isPayment(operations) {
  const body = operations?.[0]?.[1];
  if (!body || operations.length !== 1) return false;
  if (body.id === 'sm_market_purchase') return true;
  if (body.id !== 'sm_sps') return false;
  try { return JSON.parse(body.json)?.action === 'token_transfer'; } catch (_) { return false; }
}
// The ONE source of the IN-0888 ending text. `cause`: 'hiveauth' (HiveAuth reported its own request expired unsigned)
// or 'lifetime' (no wallet answer for the transaction's whole lifetime, by the server's clock).
export function walletNeverAskedText(operations, cause = 'lifetime') {
  if (cause === 'hiveauth') return TIMED_OUT_NOT_SENT;
  if (cause === 'lifetime' && isPayment(operations)) return PAYMENT_PROMPT_OPEN_ENDING;
  return WALLET_NEVER_ASKED;
}
// What the phone or the relay reported, as one sentence. `state`: 'checking' (history not read yet), 'ended', 'held'.
export function walletFailedText(reason, state = 'ended') {
  const said = `The wallet reported: ${String(reason || 'an error').replace(/[.\s]+$/, '')}.`;
  if (state === 'checking') return `${said} Ceres checks your Hive history before it offers signing again. This takes about a minute.`;
  if (state === 'held') return `${said} This step stays reserved because Ceres cannot prove it was not sent; nothing is sent again.`;
  return `Not sent. ${said} Starting again is safe.`;
}
export const STORAGE_FULL = "This browser's storage is full: keep this tab open until the action is confirmed";
const WALLET_EXPIRED_WATCH_MS = 24 * 3600 * 1000;   // after the ending, the finder keeps looking this long for a late hit
const FINDER_RETRY_MS = 30000;               // the server could not be reached: ask it again (it keeps the budget)
// IN-0705 (manager decision 2026-11-03, Q1 option 1): an action signed WITHOUT a returned id that the
// ten-minute finder did not see gets ONE more read of the account's own operations at the transaction's Hive expiry
// (the server decides when, from its own clock, and pages back over the signer's own history to the signing moment).
export const CONFIRM_EXPIRY_RECHECK = true;
export const STATES = Object.freeze(['never-sent', 'pending', 'confirmed', 'refused']);
const STATE_SET = new Set(STATES);
const FINAL_STATES = new Set(['confirmed', 'refused']);

// Clock seam (tests freeze it; production uses the real one). Every timer in this module goes through it.
const clock = {
  now: () => Date.now(),
  // unref: in Node (tests) a waiting confirmation never keeps the process alive; browsers return a number.
  sleep: ms => new Promise(resolve => { const handle = setTimeout(resolve, ms); handle?.unref?.(); }),
};
export function __setConfirmerClock(next) { Object.assign(clock, next); }

// Persistence: one key per action, a memory copy that is authoritative when storage fails (F6).
const mem = new Map();          // id -> row (the newest this page knows)
const actionMatches = new Map();
const dirty = new Set();        // ids whose last write failed; retried
let retryArmed = false;
const live = new Map();         // finder tasks by `${id}#${attempt}`
const waiters = new Map();
const finderWakes = new Map();
const callbackReports = new Map();
let activeCallbackReports = 0;
let serverSkewMs = 0;           // server clock minus this browser's clock, learned from /api/confirm answers
let serverSkewKnown = false;    // at least one server answer measured it
function learnSkew(serverNow) {
  if (!Number.isFinite(serverNow)) return;
  serverSkewMs = serverNow - clock.now();
  serverSkewKnown = true;
}

export function __resetConfirmer() {
  mem.clear(); actionMatches.clear(); dirty.clear(); live.clear(); callbackReports.clear(); activeCallbackReports = 0; finderWakes.forEach(fn => fn()); finderWakes.clear();
  waiters.forEach(w => { w.stopped = true; w.wakeFn?.(); }); waiters.clear();
}

function confirmStorage() { try { return globalThis.localStorage || null; } catch (_) { return null; } }
function fallbackStorage() { try { return globalThis.sessionStorage || null; } catch (_) { return null; } }
function readStored(store, id) {
  try { const raw = store?.getItem(keyFor(id)); const row = raw ? JSON.parse(raw) : null; return row?.id === id ? row : null; } catch (_) { return null; }
}
function hashId(text) {
  let a = 0x811c9dc5, b = 0x9e3779b1;
  for (let i = 0; i < text.length; i += 1) { const c = text.charCodeAt(i); a = Math.imul(a ^ c, 16777619); b = Math.imul(b ^ c, 2246822519); }
  return (a >>> 0).toString(16).padStart(8, '0') + (b >>> 0).toString(16).padStart(8, '0');
}
function keyFor(id) { return PREFIX + hashId(id); }
const REVIEW_PREFIX = 'ceres:confirm:review:';
function reviewTerms(operations) {
  if (!Array.isArray(operations) || !operations.length || operations.length > 5) throw Error('Invalid reviewed operations');
  return operations.map(([kind, body]) => {
    if (kind !== 'custom_json' || !body || typeof body !== 'object') throw Error('Invalid reviewed operation');
    const payload = typeof body.json === 'string' ? JSON.parse(body.json) : JSON.parse(JSON.stringify(body.json));
    if (!payload || typeof payload !== 'object') throw Error('Invalid reviewed payload');
    if (body.id === 'sm_sps' && payload.action === 'token_transfer') delete payload.params.n;
    else delete payload.n;
    return [kind, { ...body, json: JSON.stringify(payload) }];
  });
}
export async function registerReview(account, operations, { actionId = null, repeat = false, reviewKey = null } = {}) {
  let terms;
  try { terms = reviewTerms(operations); } catch (_) { return { actionId: null, revision: null }; }
  if (reviewKey) {   // refresh-reset.js: a review after a refresh is never linked to a transaction from before it
    let epoch = null;
    try { epoch = confirmStorage()?.getItem('ceres:review-epoch'); } catch (_) { /* no storage: the plain key */ }
    if (epoch) reviewKey = `${epoch}:${reviewKey}`;
  }
  const storageKey = REVIEW_PREFIX + hashId(JSON.stringify([String(account).toLowerCase(), reviewKey || terms]));
  if (!actionId && !repeat) {
    try { actionId = JSON.parse(confirmStorage()?.getItem(storageKey) || fallbackStorage()?.getItem(storageKey) || 'null')?.actionId || null; } catch (_) {}
  }
  // A newly reviewed action after a conclusive prior outcome is an explicit repeat to the server.
  if (actionId && !repeat && allRows().some(row => row.account === String(account).toLowerCase()
      && row.actionId === actionId && FINAL_STATES.has(row.state))) {
    actionId = null;
    repeat = true;
  }
  try {
    const response = await boundedJson(`/api/confirm/review?player=${encodeURIComponent(account)}`, {
      operations: terms, ...(actionId ? { action_id: actionId } : {}), ...(repeat ? { repeat: true } : {}),
      ...(reviewKey ? { review_key: hashId(String(reviewKey)) } : {}),
    }, { bound: 5000 });
    const answer = response.ok ? response.body : null;
    if (!/^[a-f0-9]{32}$/.test(answer?.action_id || '') || !Number.isInteger(answer.revision)) throw Error('Review registration unavailable');
    const value = { actionId: answer.action_id, revision: answer.revision };
    try { confirmStorage()?.setItem(storageKey, JSON.stringify(value)); }
    catch (_) { try { fallbackStorage()?.setItem(storageKey, JSON.stringify(value)); } catch (__) {} }
    return value;
  } catch (_) { return { actionId: null, revision: null }; }
}
function matchedAction(row) {
  if (!row?.actionId) return false;
  const key = `${row.account}:${row.actionId}`;
  if (actionMatches.has(key)) return true;
  try {
    const value = confirmStorage()?.getItem(ACTION_MATCH_PREFIX + key);
    if (value) { actionMatches.set(key, value); return true; }
  } catch (_) {}
  return false;
}
function retainActionMatch(row, txId) {
  if (!row?.actionId || !/^[a-f0-9]{40}$/i.test(txId || '')) return;
  const key = `${row.account}:${row.actionId}`;
  actionMatches.set(key, txId.toLowerCase());
  try { confirmStorage()?.setItem(ACTION_MATCH_PREFIX + key, txId.toLowerCase()); } catch (_) {}
  // One action-level write dominates every local ending; views recompute from that fact.
  for (const sibling of allRows()) if (sibling.actionId === row.actionId && sibling.account === row.account) {
    publish(sibling);
    try { channel?.postMessage({ id: sibling.id }); } catch (_) {}
  }
}
function identity(account, operations) { return JSON.stringify([String(account).toLowerCase(), operations]); }
const RANK = { pending: 0, 'never-sent': 1, refused: 2, confirmed: 2 };
function mergePerOp(a, b) {
  if (!Array.isArray(a)) return b; if (!Array.isArray(b)) return a;
  return a.map((op, index) => { const other = b[index]; if (!other) return op; return (RANK[other.state] || 0) > (RANK[op.state] || 0) ? other : op; });
}
// Two copies of one action (two tabs, memory vs storage) merge monotonically: the higher attempt wins outright; within one
// attempt a final verdict beats pending, a proven transaction id beats an inferred "never sent" (F3).
function merge(a, b) {
  if (!a) return b || null; if (!b) return a;
  if ((a.attempt || 1) !== (b.attempt || 1)) return (a.attempt || 1) > (b.attempt || 1) ? a : b;
  const base = (a.rev || 0) >= (b.rev || 0) ? a : b;
  const other = base === a ? b : a;
  const out = { ...other, ...base, rev: Math.max(a.rev || 0, b.rev || 0) };
  out.txId = base.txId || other.txId || null;
  if (out.walletCallbackTxId && (a.walletCallbackAckTxId === out.walletCallbackTxId || b.walletCallbackAckTxId === out.walletCallbackTxId))
    out.walletCallbackAckTxId = out.walletCallbackTxId;
  const states = [a, b].map(row => row.state);
  if (states.some(state => FINAL_STATES.has(state))) out.state = FINAL_STATES.has(base.state) ? base.state : other.state;
  else if (states.includes('never-sent')) {
    const absent = base.state === 'never-sent' ? base : other;
    const reopened = base.state === 'pending' && (base.reopens || 0) > (other.reopens || 0);
    // Only the chain's verdict on this very id may say "never sent" while an id is known; an inference never can.
    const byChain = absent.neverSentBy === 'chain' && absent.txId && absent.txId === out.txId;
    out.state = reopened || (out.txId && !byChain) ? 'pending' : 'never-sent';
  } else out.state = 'pending';
  out.reopens = Math.max(a.reopens || 0, b.reopens || 0);
  out.perOp = mergePerOp(base.perOp, other.perOp);
  if (out.state === 'pending') out.perOp = (out.perOp || []).map(op => op.state === 'never-sent' ? { index: op.index, state: 'pending' } : op);
  out.answeredAt = [a.answeredAt, b.answeredAt].filter(Boolean).sort()[0] || null;
  return out;
}
function loadRow(id) {
  // The durable copy, the sessionStorage fallback (a write that failed for quota, P1-6) and memory merge monotonically.
  const stored = merge(readStored(confirmStorage(), id), readStored(fallbackStorage(), id));
  const row = merge(stored, mem.get(id) || null);
  if (row) mem.set(id, row);
  return row && matchedAction(row) && row.state === 'never-sent'
    ? { ...row, state: 'pending', neverSentBy: null, error: '', message: 'On Hive; Ceres is checking the game result. Nothing is sent again.', actionMatch: true }
    : row;
}
function writeIndex(ids) {
  const store = confirmStorage(); if (!store) return;
  let list = [];
  try { list = JSON.parse(store.getItem(INDEX_KEY) || '[]'); if (!Array.isArray(list)) list = []; } catch (_) { list = []; }
  const next = [...new Set([...list, ...ids])];
  if (next.length !== list.length) store.setItem(INDEX_KEY, JSON.stringify(next));
}
function writeDurable(row) {
  const store = confirmStorage();
  if (!store) throw Error('No durable storage');
  store.setItem(keyFor(row.id), JSON.stringify(row));
  writeIndex([row.id]);
}
// Free space for an unresolved row: finished rows (confirmed, refused, never sent) older than an hour go first.
function pruneFinished() {
  const store = confirmStorage(); if (!store) return;
  for (const row of allRows()) {
    if (row.state === 'pending' || clock.now() - Date.parse(row.updatedAt || row.since || '') < 3600000) continue;
    try { store.removeItem?.(keyFor(row.id)); } catch (_) {}
  }
}
function persist(row) {
  try { writeDurable(row); }
  catch (_) {
    try { pruneFinished(); writeDurable(row); }
    catch (__) {
      // P1-6: quota and then the tab closes. The row also goes to sessionStorage (restored by a reload of this tab) and
      // stays dirty: retried every 5 s, on every later write, on resume and on pagehide.
      try { fallbackStorage()?.setItem(keyFor(row.id), JSON.stringify(row)); } catch (___) {}
      dirty.add(row.id);
      armRetry();
      tellStorage();
      return false;
    }
  }
  dirty.delete(row.id);
  try { fallbackStorage()?.removeItem?.(keyFor(row.id)); } catch (_) {}
  if (!dirty.size) tellStorage();
  return true;
}
// IN-0889: whether some row is kept only in this tab (sessionStorage / memory) because localStorage refused it.
const storageListeners = new Set();
let storageFullShown = false;
function tellStorage() {
  const full = dirty.size > 0;
  if (full === storageFullShown) return;
  storageFullShown = full;
  for (const fn of [...storageListeners]) { try { fn(full); } catch (_) {} }
}
export function storageIsFull() { return storageFullShown; }
export function subscribeStorage(listener) {
  storageListeners.add(listener);
  try { listener(storageFullShown); } catch (_) {}
  return () => storageListeners.delete(listener);
}
function armRetry() {
  if (retryArmed) return;
  retryArmed = true;
  clock.sleep(5000).then(() => { retryArmed = false; flushDirty(); });
}
function flushDirty() { for (const id of [...dirty]) { const row = mem.get(id); if (row) persist(row); else dirty.delete(id); } tellStorage(); }
let channel = null;
try { channel = globalThis.BroadcastChannel ? new globalThis.BroadcastChannel('ceres-confirm') : null; channel?.unref?.(); } catch (_) { channel = null; }   // unref: Node only (tests)
function saveRow(row) {
  const stored = loadRow(row.id);
  // The patch is the newest copy (its rev is above every copy seen), so its fields apply; the merge keeps every proof.
  const next = { ...row, rev: Math.max(row.rev || 0, stored?.rev || 0) + 1, updatedAt: new Date(clock.now()).toISOString() };
  const final = merge(stored, next);
  mem.set(final.id, final);
  persist(final);
  if (dirty.size) flushDirty();
  try { channel?.postMessage({ id: final.id }); } catch (_) {}
  publish(final);
  return final;
}
function allIds() {
  const ids = new Set(mem.keys());
  const store = confirmStorage();
  try { for (const id of JSON.parse(store?.getItem(INDEX_KEY) || '[]')) ids.add(id); } catch (_) {}
  for (const source of [store, fallbackStorage()]) {
    try {
      const count = Number(source?.length || 0);
      for (let index = 0; index < count; index += 1) {
        const key = source.key(index);
        if (key?.startsWith(PREFIX)) { try { const row = JSON.parse(source.getItem(key)); if (row?.id) ids.add(row.id); } catch (_) {} }
      }
    } catch (_) {}
  }
  return ids;
}
function allRows() { return [...allIds()].map(loadRow).filter(Boolean); }
function migrateLegacy() {
  const store = confirmStorage(); if (!store) return;
  try {
    const rows = JSON.parse(store.getItem(LEGACY_KEY) || 'null');
    if (!Array.isArray(rows)) return;
    for (const row of rows) if (row?.id && !loadRow(row.id)) { const next = { attempt: 1, attemptId: randomId(), rev: 0, ...row }; mem.set(next.id, next); persist(next); }
    store.removeItem?.(LEGACY_KEY);
  } catch (_) {}
}
function pruneOld() {
  const store = confirmStorage();
  for (const row of allRows()) {
    if (row.state === 'pending') continue;
    if (clock.now() - Date.parse(row.updatedAt || row.since || '') < 2 * 86400000) continue;
    mem.delete(row.id);
    try { store?.removeItem?.(keyFor(row.id)); } catch (_) {}
  }
}

// Subscribers are notified directly (no reliance on DOM event plumbing); the window event is for outside observers.
const subscribers = new Set();
function publish(row) {
  for (const fn of [...subscribers]) { try { fn(row); } catch (_) {} }
  try { globalThis.window?.dispatchEvent(new CustomEvent('ceres:confirm-state', { detail: row })); } catch (_) {}
}
function randomId() {
  try { const bytes = new Uint8Array(8); globalThis.crypto.getRandomValues(bytes); return [...bytes].map(b => b.toString(16).padStart(2, '0')).join(''); }
  catch (_) { return (clock.now().toString(16) + Math.random().toString(16).slice(2)).slice(0, 16); }
}
function freshAttempt(account, operations, previous, detail = {}) {
  return { id: identity(account, operations), account: String(account).toLowerCase(), operations,
    attempt: (previous?.attempt || 0) + 1, attemptId: randomId(), rev: previous?.rev || 0,
    since: new Date(clock.now()).toISOString(), state: 'pending', txId: null, answeredAt: null, neverSentBy: null,
    error: '', message: '', actionId: detail.actionId || previous?.actionId || null,
    actionRevision: detail.actionRevision || previous?.actionRevision || null,
    perOp: operations.map((_, index) => ({ index, state: 'pending' })), ...detail };
}

export function confirmationState(account, operations) { return loadRow(identity(account, operations)); }
function detachedId(id, attempt) { return `${id}#a${attempt}`; }
// The gate starts an attempt right before the wallet is asked. A finished action (never sent, confirmed or refused) that
// is signed again gets a fresh attempt with its own id and verdict (the server keeps one read budget per action); an
// unresolved one is the same attempt. The gate then awaits `announceBegin` before it opens the wallet.
// Fix round 4 (astra-review-r4 : an attempt that ended "your wallet never asked you" and is still watched is kept as
// its own row (`detachedFrom`): its finder, begin token and verdict reader go on, so if both attempts reach Hive both
// are followed. `walletAsked` (persisted) is what the IN-0888 lifetime ending needs after a reload (aletheia r4 1).
// `staged`: the right to sign the staged changes in this transaction (changes-store.js); the server refuses a begin without a valid one, and one that says nothing.
export function beginAttempt(account, operations, { expiration = null, holdsServerClaim = false, actionId = null, staged = null } = {}) {
  const current = confirmationState(account, operations);
  if (current && matchedAction(current)) throw Error('This action has a transaction on Hive. Ceres is checking its result; nothing is sent again.');
  if (current && current.state === 'pending') {
    const patch = {};
    if (!current.walletAsked) patch.walletAsked = true;
    if (holdsServerClaim && !current.holdsServerClaim) patch.holdsServerClaim = true;
    if (expiration && !current.expiration) patch.expiration = expiration;
    if (actionId && !current.actionId) patch.actionId = actionId;
    if (staged && !current.staged) patch.staged = staged;
    return Object.keys(patch).length ? saveRow({ ...current, ...patch }) : current;
  }
  let watched = null;
  if (current && current.state === 'never-sent' && current.neverSentBy === 'wallet-expired' && stillLooking(current)) {
    watched = detachedId(current.id, current.attempt || 1);
    if (!loadRow(watched)) saveRow({ ...current, id: watched, detachedFrom: current.id, orphan: true, rev: 0 });
  }
  const next = saveRow(freshAttempt(account, operations, current, { walletAsked: true, ...(actionId ? { actionId } : {}), ...(expiration ? { expiration } : {}), ...(staged ? { staged } : {}),
    ...(holdsServerClaim ? { holdsServerClaim: true } : {}) }));
  if (watched) findRow(watched).catch(() => {});
  return next;
}
// The row an answer for `attempt` belongs to: the current attempt, or a detached watched one (, else null.
function rowForAttempt(row, attempt) {
  if (!row) return null;
  if (attempt == null || (row.attempt || 1) === attempt) return row;
  return loadRow(detachedId(row.id, attempt));
}
// Transaction ids that belong to OTHER attempts of the same action (never found again for this one, .
function otherAttemptTxIds(row) {
  const base = row.detachedFrom || row.id;
  const ids = new Set();
  for (const other of allRows()) {
    if (other.id === row.id || (other.id !== base && other.detachedFrom !== base)) continue;
    if (other.txId) ids.add(other.txId);
  }
  const root = loadRow(base);
  for (const prior of root?.priorAttempts || []) if (prior.txId && prior.attempt !== (row.attempt || 1)) ids.add(prior.txId);
  if (row.txId) ids.delete(row.txId);
  return [...ids];
}
// Make sure a record exists (a flow confirming an action it did not sign in this page); never starts a new attempt.
export function trackSigning(account, operations) {
  return confirmationState(account, operations) || saveRow(freshAttempt(account, operations, null));
}
// Late proof from an OLD attempt (P1-3): kept on that attempt's own record, never attached to the current attempt.
function notePriorAttempt(row, attempt, fact) {
  const prior = Array.isArray(row.priorAttempts) ? row.priorAttempts : [];
  const existing = prior.find(item => item.attempt === attempt) || { attempt };
  const next = { ...existing, ...fact };
  return saveRow({ ...row, priorAttempts: [...prior.filter(item => item.attempt !== attempt), next].slice(-8) });
}
// The gate notes the wallet's ANSWER: the confirm schedule runs from that moment. `closed` = the answer ended the wallet
// request (it can no longer be signed later): only then may the server ever prove absence (P0-1). `attempt` binds the
// answer to the attempt that asked (P1-3). A wallet answer for an attempt that own history had found absent reopens it.
export function markAnswered(account, operations, { attempt = null, closed = false } = {}) {
  const root = confirmationState(account, operations);
  if (!root) return;
  const row = rowForAttempt(root, attempt);
  if (!row) { notePriorAttempt(root, attempt, { answered: true }); return; }
  const now = new Date(clock.now()).toISOString();
  if (row.state === 'never-sent' && (row.neverSentBy === 'history' || row.neverSentBy === 'wallet-expired')) {
    saveRow({ ...row, state: 'pending', neverSentBy: null, error: '', message: '', reanchor: true, reopens: (row.reopens || 0) + 1,
      hiveAuthExpiredAt: null, walletFailedAt: null, walletError: null, cleanReadAt: null, answeredAt: now, closedAt: closed ? now : null,
      perOp: row.operations.map((_, index) => ({ index, state: 'pending' })) });
    findRow(row.id).catch(() => {});   // the finder carries `reanchor` to the server
    return;
  }
  if (!row.answeredAt || (closed && !row.closedAt) || row.hiveAuthExpiredAt)
    saveRow({ ...row, hiveAuthExpiredAt: null, answeredAt: row.answeredAt || now,
      ...(closed && !row.closedAt ? { closedAt: now } : {}) });
  if (closed && !row.closedAt) beacon(row, { event: 'answered', answered: true, closed: true, ...(row.beginToken ? { begin_token: row.beginToken } : {}) });   // the server times the closure
}
// The wallet has said nothing (P0-1): the finder starts, but the request stays OPEN -- it may still be approved later.
// Silence alone never ends it; only the IN-0888 rules below do (HiveAuth's own expiry, or no answer for the whole
// lifetime by the server's clock).
export function markSilent(account, operations, { attempt = null } = {}) {
  const row = rowForAttempt(confirmationState(account, operations), attempt);
  if (!row || row.silentAt) return;
  saveRow({ ...row, silentAt: new Date(clock.now()).toISOString() });
}
// IN-0888, HiveAuth half: HiveAuth reported that ITS OWN request for this attempt expired unsigned (also after Ceres'
// watchdog, astra-review-r4 . The relay's expiry is compared with this browser's clock inside the vendor worker, so
// the ending waits until this browser's measured lead over the server clock (plus a margin) has also passed
// (aletheia-verdict-r4 2). Never over a known id or a final verdict.
export function markWalletNeverAsked(account, operations, { attempt = null } = {}) {
  const row = rowForAttempt(confirmationState(account, operations), attempt);
  if (!row || row.state !== 'pending' || row.txId) return row;
  const next = row.hiveAuthExpiredAt ? row : saveRow({ ...row, hiveAuthExpiredAt: clock.now(), message: REQUEST_TIMED_OUT });
  finderWakes.get(`${next.id}#${next.attempt || 1}`)?.();
  findRow(next.id).catch(() => {});   // the finder applies the ending (and a late chain hit still wins)
  return next;
}
// The phone or the relay reported an error: the request is over (it cannot be approved later) and its reason is known.
// Never over a known id, a final verdict or an ending. `openForMs`: the error may belong to an earlier request (the relay
// names none), so this one may still be approved for that long.
export function markWalletFailed(account, operations, reason, { attempt = null, openForMs = 0 } = {}) {
  const row = rowForAttempt(confirmationState(account, operations), attempt);
  if (!row || row.state !== 'pending' || row.txId || row.walletFailedAt) return row;
  markAnswered(account, operations, { attempt, closed: !openForMs });
  const next = saveRow({ ...loadRow(row.id), walletFailedAt: clock.now() + openForMs, walletError: String(reason || ''),
    message: walletFailedText(reason, 'checking') });
  finderWakes.get(`${next.id}#${next.attempt || 1}`)?.();
  findRow(next.id).catch(() => {});
  return next;
}
// The phone let this request run out and Ceres is still checking that it was not sent: { until } is the earliest moment
// (browser ms) that the check can end, null while the server clock is unknown. Null when nothing timed out.
function timedOutCheck(row) {
  if (row?.state !== 'pending' || row.txId || row.neverAskedAt || row.walletFailedAt || !Number.isFinite(row.hiveAuthExpiredAt)) return null;
  const end = hiveAuthEndsAt(row);
  return { until: end == null ? null : end + HISTORY_AGAIN_MS };
}
export const requestTimeout = (account, operations) => timedOutCheck(confirmationState(account, operations));
// The check above is over and nothing was sent.
export const timedOutUnsent = row => row?.state === 'never-sent' && !row.txId && row.neverAskedCause === 'hiveauth';
// When this attempt's wallet request ended (browser ms). Null: it is still open, or the server clock is not known yet.
function requestEndedAt(row) {
  return Number.isFinite(row?.walletFailedAt) ? row.walletFailedAt : hiveAuthEndsAt(row);
}
// Did the server really read the account's own history back to the signing moment, without finding this action? A "wait"
// an unavailable node or an unfinished scan is no evidence.
function historyWasRead(answer) {
  return answer?.covered === true || (answer?.status === 'unproven' && ['open', 'newest-edge'].includes(answer.reason));
}
// When HiveAuth's reported expiry may be applied (browser ms), or null while the server clock is not known yet.
function hiveAuthEndsAt(row) {
  if (!Number.isFinite(row?.hiveAuthExpiredAt) || !serverSkewKnown) return null;
  return row.hiveAuthExpiredAt + Math.max(0, -serverSkewMs) + HIVEAUTH_EXPIRY_MARGIN_MS;
}
// IN-0888, lifetime half (aletheia-verdict-r4 1 and 2): the gate asked the wallet for this attempt (persisted), no answer
// and no id are known, and the SERVER has recorded no answer for at least the transaction's longest lifetime since its
// first record of the attempt. Works for a row restored after a reload or a closed tab; never uses the browser clock.
function walletNeverAnswered(row, answer) {
  const silentFor = Number(answer?.unanswered_for_s);
  return Boolean(row?.walletAsked || row?.silentAt) && !row.answeredAt && !row.txId && Number.isFinite(silentFor)
    && silentFor * 1000 >= NEVER_SENT_AFTER_MS;
}
// The IN-0888 ending of one row (current or detached attempt). A claim only the server can release is kept reserved.
function endNeverAsked(id, cause) {
  const row = loadRow(id);
  if (!row || row.state !== 'pending' || row.txId) return row;
  if (row.holdsServerClaim) {
    return row.neverAskedAt ? row : saveRow({ ...row, neverAskedAt: new Date(clock.now()).toISOString(),
      message: cause === 'wallet-error' ? walletFailedText(row.walletError, 'held') : CLAIM_HELD_NEVER_ASKED });
  }
  const text = cause === 'wallet-error' ? walletFailedText(row.walletError) : walletNeverAskedText(row.operations, cause);
  return markRow(id, 'never-sent', { by: 'wallet-expired', error: text, message: text, neverAskedCause: cause,
    neverAskedGeneration: (row.neverAskedGeneration || 0) + 1 });
}
function stillLooking(row) {
  return row?.state === 'pending' || (row?.state === 'never-sent' && row.neverSentBy === 'wallet-expired' && !row.txId
    && clock.now() - Date.parse(row.since || '') < NEVER_SENT_AFTER_MS + WALLET_EXPIRED_WATCH_MS);
}

// The attempt's begin (fix round 3, astra-review-r3 N1): the server must RECORD it before the wallet is asked, so its
// clock gives a guaranteed pre-sign oldest edge for any later proof of absence. The gate awaits this (at most
// BEGIN_BOUND_MS) and only then opens the wallet. The server's answer carries a begin token; it is kept on this attempt
// and presented with every later report. An answer that comes after the bound is ignored (the wallet may already be
// open): without a token the server never proves this attempt absent -- it stays honestly pending, never a guess.
// IN-1264 round 5 (guard-design.md T5): a begin the server refused with a 409 keeps the server's reason for that attempt
// so the page that asked can say why the wallet stayed closed. Only a 409 answer that arrived within the bound counts
// a 500, a network failure or a late answer keeps no reason. announceBegin itself still answers false.
const BEGIN_REFUSALS = new Map();
const BEGIN_REFUSALS_KEPT = 20;
const BEGIN_REFUSAL_CHARS = 300;
function keepBeginRefusal(attemptId, detail) {
  if (typeof attemptId !== 'string' || !attemptId) return;
  BEGIN_REFUSALS.delete(attemptId);
  BEGIN_REFUSALS.set(attemptId, detail);
  while (BEGIN_REFUSALS.size > BEGIN_REFUSALS_KEPT) BEGIN_REFUSALS.delete(BEGIN_REFUSALS.keys().next().value);
}
export function beginRefusal(account, operations) {
  const row = confirmationState(account, operations);
  return (row && BEGIN_REFUSALS.get(row.attemptId)) || null;
}
export async function announceBegin(account, operations) {
  const row = confirmationState(account, operations);
  if (!row || typeof fetch !== 'function') return false;
  const attempt = row.attempt || 1;
  const attemptId = row.attemptId;
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  const from = clock.now();
  const request = fetch(`/api/confirm/intent?player=${encodeURIComponent(row.account)}`, { method: 'POST',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ operations: row.operations, attempt: attemptId, event: 'begin', staged: row.staged || 'none',
      ...(row.actionId ? { action_id: row.actionId } : {}) }),
    ...(controller ? { signal: controller.signal } : {}) })
    .then(response => {
      if (response?.ok) return response.json();
      if (response?.status !== 409) return null;
      return response.json().then(body => (typeof body?.detail === 'string' && body.detail.trim()
        ? { refused: body.detail.trim().slice(0, BEGIN_REFUSAL_CHARS) } : null), () => null);
    }).catch(() => null);
  const bound = clock.sleep(BEGIN_BOUND_MS).then(() => (clock.now() - from >= BEGIN_BOUND_MS - 1 ? 'late'
    : new Promise(() => {})));   // a clock that did not move (instant test timers) never cuts the request off
  const answer = await Promise.race([request, bound]);
  if (answer === 'late') { controller?.abort(); return false; }
  if (typeof answer?.refused === 'string') { keepBeginRefusal(attemptId, answer.refused); return false; }
  const token = typeof answer?.begin_token === 'string' && /^[a-f0-9]{16,64}$/.test(answer.begin_token) ? answer.begin_token : null;
  if (!token) return false;
  learnSkew(answer.server_now);
  const current = confirmationState(account, operations);
  if (!current || (current.attempt || 1) !== attempt || current.attemptId !== attemptId) return false;
  saveRow({ ...current, beginToken: token,
    ...(typeof answer.action_id === 'string' && /^[a-f0-9]{32}$/.test(answer.action_id) ? { actionId: answer.action_id } : {}),
    ...(Number.isInteger(answer.revision) && answer.revision > 0 ? { actionRevision: answer.revision } : {}),
    ...(answer.overflow === true ? { overflow: true, message: answer.status_line || 'Many actions at once: checking every 15 seconds' } : {}),
    ...(Number.isFinite(answer.server_now) ? { beginServerAt: answer.server_now } : {}) });
  return true;
}
// Fix round 4 (aletheia-verdict-r4 6): the gate starts the begin while it still prepares the wallet request and awaits it
// before the wallet opens. Same bound, same token rule.
export function startBegin(account, operations) {
  try { return announceBegin(account, operations).catch(() => false); } catch (_) { return Promise.resolve(false); }
}
function beacon(row, fields) {
  try {
    const send = globalThis.navigator?.sendBeacon;
    if (typeof send !== 'function') return false;
    const body = JSON.stringify({ operations: row.operations, attempt: row.attemptId,
      ...(row.actionId ? { action_id: row.actionId } : {}), ...fields });
    const payload = typeof Blob === 'function' ? new Blob([body], { type: 'application/json' }) : body;
    return send.call(globalThis.navigator, `/api/confirm/intent?player=${encodeURIComponent(row.account)}`, payload) === true;
  } catch (_) { return false; }
}
// The gate records which admission instance belongs to this attempt (: a late reply of an old request must never
// touch a newer instance of the same identity).
export function linkAdmission(account, operations, instanceId) {
  const row = confirmationState(account, operations);
  if (row && row.admissionInstanceId !== instanceId) saveRow({ ...row, admissionInstanceId: instanceId });
}
export function markConfirmation(account, operations, state, detail = {}) {
  return markRow(identity(account, operations), state, detail);
}
function markRow(id, state, detail = {}) {
  if (!STATE_SET.has(state)) throw Error('Invalid confirmation state');
  const row = loadRow(id);
  if (!row) return null;
  if (FINAL_STATES.has(row.state) && state !== row.state) return row;    // a final game verdict is never overwritten
  if (state === 'never-sent' && row.txId && detail.by !== 'chain') return row;   // a proven id beats an inferred "never sent" (F3)
  const perOp = state === 'never-sent' ? row.operations.map((_, index) => ({ index, state, error: detail.error || '' })) : undefined;
  return saveRow({ ...row, state, ...(perOp ? { perOp } : {}), ...(state === 'never-sent' ? { neverSentBy: detail.by || 'wallet' } : {}), ...detail });
}
export function subscribeConfirmation(account, operations, listener) {
  const id = identity(account, operations);
  const handler = row => { if (row?.id === id) listener(row); };
  subscribers.add(handler);
  const row = loadRow(id);
  if (row) listener(row);
  return () => subscribers.delete(handler);
}
// Every row, every change (the UI consumer for results restored after a reload, the gate's admission reconcile).
export function subscribeAll(listener) {
  subscribers.add(listener);
  return () => subscribers.delete(listener);
}
export function allConfirmations() { return allRows(); }
// Persist the presentation acknowledgement with the verdict itself. The separate shown-key list can be
// evicted, unavailable, or left behind by a tab; none of those should replay a completed action.
export function acknowledgeConfirmationNotice(id, attempt, state, key) {
  const row = loadRow(id);
  if (!row || row.state === 'pending' || (row.attempt || 1) !== attempt || row.state !== state || row.noticeShownKey === key) return;
  // One plain write attempt, never persist(): a full storage must not mark the row dirty, retry, or raise the storage-full notice.
  const next = { ...row, noticeShownKey: key, rev: (row.rev || 0) + 1, updatedAt: new Date(clock.now()).toISOString() };
  mem.set(next.id, next);
  try { writeDurable(next); } catch (_) { try { fallbackStorage()?.setItem(keyFor(next.id), JSON.stringify(next)); } catch (__) {} }
  try { channel?.postMessage({ id: next.id }); } catch (_) {}
  publish(next);
}
export function waitForConfirmation(account, operations) {
  const current = confirmationState(account, operations);
  if (current && current.state !== 'pending') return Promise.resolve(current);
  return new Promise(resolve => {
    const unsubscribe = subscribeConfirmation(account, operations, row => {
      if (row?.state && row.state !== 'pending') { unsubscribe(); resolve(row); }
    });
  });
}

// Bounded requests (F4): every fetch is aborted at its bound; a hung request never blocks recovery.
async function boundedJson(url, body, { bound = CHECK_BOUND_MS, signal = null } = {}) {
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  const abort = () => controller?.abort();
  signal?.addEventListener?.('abort', abort);
  const from = clock.now();
  const timeout = clock.sleep(bound).then(() => {
    if (clock.now() - from < bound - 1) return new Promise(() => {});   // a clock that did not move never times out
    abort(); throw Object.assign(Error('Request timed out'), { timedOut: true });
  });
  try {
    const response = await Promise.race([fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body), ...(controller ? { signal: controller.signal } : {}) }), timeout]);
    const json = await Promise.race([response.json().catch(() => null), timeout]);
    learnSkew(json?.server_now);
    return { status: response.status, ok: response.ok, body: json };
  } finally { signal?.removeEventListener?.('abort', abort); }
}
function serverIso(localMs) { return new Date(localMs + serverSkewMs).toISOString(); }

// The one scheduler.
export function nextCheckOffset(previous, schedule = 'game') {
  if (previous == null) return 0;
  if (schedule === 'inclusion' && previous < 65000) return Math.floor(previous / 1000) * 1000 + 1000;
  const fast = CONFIRM_FAST_MS.find(offset => offset > previous);
  if (fast != null) return fast;
  if (previous < 180000) return Math.min(180000, previous + 10000);
  if (previous < WINDOW_MS) return Math.min(WINDOW_MS, previous + 30000);
  if (previous < NEVER_SENT_AFTER_MS) return Math.min(NEVER_SENT_AFTER_MS, previous + 60000);
  return previous + SLOW_READ_MS;   // never dormant: a slow read for as long as the action is unresolved (F4/F7)
}
// Hive inclusion (the signed queue's dependency order): once a second for 65 s, as the queue pump did before .
export const INCLUSION_FAST_MS = Array.from({ length: 66 }, (_, index) => index * 1000);

// waitThrough({ key, check, onUpdate, since, txId }) runs `check({ signal })` on the shared schedule until it answers a
// final state. A thrown, hung or malformed answer is "pending, temporarily unavailable" and never stops later reads
// (history shape 4); a read that exceeds its bound is aborted. With a txId, reads past the fast window also ask Hive
// (bounded) whether the transaction is included; the server answers "absent" only past its lifetime by its own clock.
export function waitThrough({ key, check, onUpdate, since, txId, account, schedule = 'game', startedAt = null, intent = null, beginToken = null } = {}) {
  if (!key || typeof check !== 'function') throw Error('waitThrough needs a key and a check');
  let waiter = waiters.get(key);
  if (waiter) {
    if (check && !check.generic) waiter.check = check;
    if (onUpdate) waiter.listeners.add(onUpdate);
    if (txId) waiter.txId = txId;
    if (intent) waiter.intent = intent;
    if (waiter.last && onUpdate) { try { onUpdate(waiter.last); } catch (_) {} }
    return waiter.handle;
  }
  let resolveDone;
  const done = new Promise(resolve => { resolveDone = resolve; });
  waiter = { key, check, listeners: new Set(onUpdate ? [onUpdate] : []), startedAt: Math.min(clock.now(), startedAt ?? clock.now()),
    since: Date.parse(since || '') || clock.now(), txId, account, schedule, intent, beginToken, stopped: false, wakeFn: null, woken: false,
    last: null, lastChainAt: null, frozen: 0 };
  waiter.handle = { done, wake: () => wakeWaiter(waiter), stop: () => { waiter.stopped = true; waiter.wakeFn?.(); waiters.delete(key); } };
  waiters.set(key, waiter);
  const emit = answer => { waiter.last = answer; waiter.listeners.forEach(fn => { try { fn(answer); } catch (_) {} }); };
  (async () => {
    let offset = null;
    while (!waiter.stopped) {
      offset = nextCheckOffset(offset, waiter.schedule);
      const wait = waiter.startedAt + offset - clock.now();
      // A clock that never moves (a test whose timers fire at once) would spin: after 50 such reads the waiter waits for
      // a wake. A real clock always advances across a sleep, so a browser never reaches this branch.
      if (waiter.frozen > 50 && !waiter.woken) await new Promise(resolve => { waiter.wakeFn = resolve; });
      else if (wait > 0 && !waiter.woken) {
        const woke = await Promise.race([clock.sleep(wait).then(() => false), new Promise(resolve => { waiter.wakeFn = () => resolve(true); })]);
        waiter.frozen = !woke && clock.now() < waiter.startedAt + offset - 1 ? waiter.frozen + 1 : 0;
      }
      waiter.wakeFn = null;
      if (waiter.stopped) return;
      if (waiter.woken) { waiter.woken = false; offset = Math.max(offset, clock.now() - waiter.startedAt); }
      let answer;
      const controller = typeof AbortController === 'function' ? new AbortController() : null;
      const boundFrom = clock.now();
      const bound = clock.sleep(CHECK_BOUND_MS).then(() => (clock.now() - boundFrom >= CHECK_BOUND_MS - 1
        ? { state: 'pending', unavailable: true, message: 'The game did not answer in time. Ceres keeps checking; nothing is sent again.' }
        : new Promise(() => {})));   // a clock that did not move (instant test timers) never times a read out
      try { answer = await Promise.race([waiter.check({ signal: controller?.signal }), bound]); }
      catch (error) { answer = { state: 'pending', unavailable: true, message: 'The game could not be read just now. Ceres keeps checking; nothing is sent again.' }; }
      if (answer?.unavailable) controller?.abort();   // a hung read is abandoned, never awaited again (F4)
      if (!answer || !STATE_SET.has(answer.state)) answer = { ...(answer || {}), state: 'pending' };
      const elapsed = clock.now() - waiter.startedAt;
      if (answer.state === 'pending' && waiter.txId && elapsed >= WINDOW_MS
        && (waiter.lastChainAt == null || clock.now() - waiter.lastChainAt >= SLOW_READ_MS || clock.now() - waiter.since >= NEVER_SENT_AFTER_MS && waiter.chainAnswer !== true)) {
        waiter.lastChainAt = clock.now();
        const chain = await chainInclusion(waiter.account, waiter.txId, waiter.since, waiter.intent, clock.now() - waiter.since, waiter.beginToken?.() || null);
        // An unavailable lookup (null) is retried on the next read; it never ends the wait (F4).
        // Once Hive reported this id included, a later "absent" (another node) never makes it never-sent (N3).
        if (chain === false && waiter.chainAnswer !== true) answer = { ...answer, state: 'never-sent', by: 'chain', error: 'Hive has no record of this transaction and it is past its lifetime. It was not sent.' };
        else if (chain === true) { waiter.chainAnswer = true; answer = { ...answer, onChain: true, message: answer.message || 'On Hive; the game has not answered yet. Ceres keeps checking; nothing is sent again.' }; }
      }
      emit(answer);
      if (answer.state !== 'pending') { waiters.delete(key); resolveDone(answer); return; }
      while (nextCheckOffset(offset, waiter.schedule) <= clock.now() - waiter.startedAt) offset = nextCheckOffset(offset, waiter.schedule);
    }
  })();
  return waiter.handle;
}
function wakeWaiter(waiter) { waiter.woken = true; waiter.frozen = 0; waiter.wakeFn?.(); }
async function chainInclusion(account, txId, sinceMs, intent, answeredMsAgo, beginToken = null) {
  if (!account || !txId) return null;
  try {
    // The server ages a known id by its own ledger (the attempt's closure or its first sight of the id); the browser
    // times sent here are informational and never narrow its proof.
    const answer = await boundedJson(`/api/op-inclusion?player=${encodeURIComponent(account)}`,
      { tx_id: txId, created_at: serverIso(sinceMs), ...(intent ? { intent } : {}), ...(beginToken ? { begin_token: beginToken } : {}),
        answered_ms_ago: Math.max(0, Math.round(answeredMsAgo || 0)) });
    const body = answer.ok ? answer.body : null;
    return body?.included === true ? true : body?.included === false ? false : null;
  } catch (_) { return null; }
}

// Generic per-op game verdict for a known transaction id (`<tx>`, `<tx>-1`, ...), used when no flow check is live
// (for example after a reload).
function genericVerdict(id) {
  const check = async ({ signal } = {}) => {
    const current = loadRow(id);
    if (!current?.txId) return { state: 'pending' };
    if (current.state !== 'pending') return { state: current.state, perOp: current.perOp };
    const answer = await boundedJson(`/api/confirm/verdict?player=${encodeURIComponent(current.account)}`,
      { tx_id: current.txId, operations: current.foundOperations || current.operations, attempt: current.attemptId }, { signal });
    if (!answer.ok) throw Error(`Game lookup ${answer.status}`);
    const body = answer.body;
    if (body?.tx_id !== current.txId || !Array.isArray(body.operations) || body.operations.length !== current.operations.length) throw Error('Incomplete game verdict');
    const perOp = body.operations.map((op, index) => {
      const previous = current.perOp?.[index];
      if (op.index !== index || !['pending', 'confirmed', 'refused'].includes(op.state)) return previous || { index, state: 'pending' };
      return previous?.state === 'confirmed' || previous?.state === 'refused' ? previous : op;
    });
    const drift = body.operations.some(op => op.drift);
    const state = perOp.every(op => op.state === 'confirmed') ? 'confirmed'
      : perOp.every(op => op.state !== 'pending') && perOp.some(op => op.state === 'refused') ? 'refused' : 'pending';
    return { state, perOp, drift, message: state !== 'pending' ? '' : drift
      ? 'The game answered in a shape Ceres does not recognise yet; it keeps checking and nothing is sent again.'
      : 'The game is still processing this transaction; Ceres keeps checking.' };
  };
  check.generic = true;
  return check;
}
// Apply one answer to the stored row of the attempt it belongs to (never to a newer attempt). Per-op states come only
// from per-op evidence: an aggregate refusal is never fanned out over operations that may have succeeded (F5).
function applyAnswer(id, attempt, answer) {
  const row = loadRow(id);
  if (!row || (row.attempt || 1) !== attempt) return null;
  const patch = { state: answer.state, message: answer.message || answer.error || '' };
  if (answer.state === 'never-sent') patch.neverSentBy = answer.by || 'chain';
  if (Array.isArray(answer.perOp) && answer.perOp.length === row.operations.length) patch.perOp = mergePerOp(row.perOp, answer.perOp);
  else if (answer.state === 'confirmed' || answer.state === 'never-sent') patch.perOp = (row.perOp || []).map(op => FINAL_STATES.has(op.state) ? op : { ...op, state: answer.state });
  else if (answer.state === 'refused') patch.perOpUnknown = true;   // which operation was refused is not known here
  if (answer.error) patch.error = answer.error;
  return saveRow({ ...row, ...patch });
}
function rowWaiter(row, check, onUpdate) {
  const attempt = row.attempt || 1;
  // Anchored at the wallet's answer (as the pre-fix swap schedule was), not at the moment an id was found.
  return waitThrough({ key: `${row.id}#${attempt}`, check: check || genericVerdict(row.id), since: row.answeredAt || row.since, txId: row.txId,
    account: row.account, intent: row.attemptId, startedAt: Date.parse(row.answeredAt || '') || null,
    beginToken: () => { const current = loadRow(row.id); return current && (current.attempt || 1) === attempt ? current.beginToken || null : null; },
    onUpdate: answer => { applyAnswer(row.id, attempt, answer); onUpdate?.(answer); } });
}
// A proven transaction id for the CURRENT attempt. Monotonic (F3): a final verdict keeps its id; an attempt inferred
// "never sent" from history is reopened by a proven id; the first id of an attempt is kept.
function pumpCallbackReports() {
  while (activeCallbackReports < 4) {
    let key = null, item = null;
    for (const [candidateKey, candidate] of callbackReports) {
      if (!candidate.started) { key = candidateKey; item = candidate; break; }
    }
    if (!item) return;
    item.started = true;
    activeCallbackReports += 1;
    boundedJson(`/api/confirm/intent?player=${encodeURIComponent(item.row.account)}`, {
      operations: item.row.operations, attempt: item.row.attemptId, action_id: item.row.actionId,
      event: 'answered', begin_token: item.row.beginToken, wallet_tx_id: item.row.walletCallbackTxId,
      ...(item.replay ? { replay_completion: true } : {}),
    }).then(response => {
      if (!response.ok) return;
      const current = loadRow(item.row.id);
      if (current?.attemptId === item.row.attemptId && current.walletCallbackTxId === item.row.walletCallbackTxId)
        saveRow({ ...current, walletCallbackAckTxId: current.walletCallbackTxId });
    }).catch(() => {}).finally(() => {
      callbackReports.delete(key);
      activeCallbackReports -= 1;
      pumpCallbackReports();
    });
  }
}
function reportWalletCallback(row, { replay = false } = {}) {
  if (!row?.walletCallbackTxId || !row.beginToken || !row.actionId) return;
  if (row.walletCallbackAckTxId === row.walletCallbackTxId) return;
  const key = `${row.account}:${row.actionId}:${row.attemptId}:${row.walletCallbackTxId}`;
  if (!callbackReports.has(key)) callbackReports.set(key, { row, replay, started: false });
  pumpCallbackReports();
}
export function attachTransaction(account, operations, txId, { attempt = null, walletCallback = false } = {}) {
  if (!/^[a-f0-9]{40}$/i.test(txId || '')) throw Error('Invalid transaction id');
  const root = trackSigning(account, operations);
  const row = rowForAttempt(root, attempt);
  if (!row) return notePriorAttempt(root, attempt, { txId: txId.toLowerCase() });
  if (walletCallback) reportWalletCallback(saveRow({ ...row, walletCallbackTxId: txId.toLowerCase() }));
  return attachRow(row.id, txId);
}
function attachRow(rowId, txId) {
  const id = txId.toLowerCase();
  const row = loadRow(rowId);
  if (!row) return null;
  let next = row;
  if (FINAL_STATES.has(row.state)) next = row;
  else if (row.state === 'never-sent') {
    if (row.neverSentBy !== 'chain' || row.txId !== id) next = saveRow({ ...row, state: 'pending', txId: row.txId && row.neverSentBy === 'chain' ? id : (row.txId || id),
      neverSentBy: null, error: '', reopens: (row.reopens || 0) + 1, perOp: row.operations.map((_, index) => ({ index, state: 'pending' })) });
  } else if (!row.txId) next = saveRow({ ...row, txId: id });
  waiters.forEach(waiter => wakeWaiter(waiter));   // a flow's own wait (e.g. the swap card) reads at once with the id
  return loadRow(row.id) || next;
}

// confirmAction: the one call a signing flow makes after the gate returns (or rejects ambiguously).
// check(txId, { signal }) -> { state, perOp?, ...domain result } one read; the flow's receipt/amount endpoint
// onUpdate(answer) every answer, for the automatic state line
// Resolves with the final answer: { state: 'confirmed' | 'refused' | 'never-sent', ...domain result, txId }.
// Without a transaction id it first learns it (late wallet answer or the bounded own-history finder, ).
export function confirmAction({ account, operations, txId = null, check, onUpdate } = {}) {
  let row = trackSigning(account, operations);
  if (txId) row = attachTransaction(account, operations, txId);
  const id = row.id;
  const flowCheck = check ? Object.assign(async (options = {}) => {
    const current = loadRow(id);
    if (!current?.txId) return { state: 'pending', message: 'Waiting for the transaction id from the wallet or your own latest Hive operations.' };
    const answer = await check(current.txId, { ...options, operations: current.foundOperations || current.operations });
    // P1-6: a read the scheduler already abandoned (timed out, aborted) is stale; its late answer decides nothing.
    if (options.signal?.aborted) return { state: 'pending', stale: true };
    return answer;
  }, {}) : null;
  return new Promise(resolve => {
    let started = false;
    const finish = answer => resolve({ ...answer, txId: loadRow(id)?.txId || null });
    const start = current => {
      if (started) return; started = true;
      rowWaiter(current, flowCheck, answer => onUpdate?.({ ...answer, txId: loadRow(id)?.txId || null })).done.then(finish);
    };
    const current = loadRow(id) || row;
    if (FINAL_STATES.has(current.state) && flowCheck && current.txId) {
      // P1-4: the final verdict is already known (another tab, the orphan verifier, before this screen opened), but the
      // flow still needs its DOMAIN receipt (amounts, refreshed deeds, bcx): read it once more; the verdict stays final.
      started = true;
      waitThrough({ key: `${id}#${current.attempt || 1}#receipt`, check: flowCheck, since: current.answeredAt || current.since,
        startedAt: Date.parse(current.answeredAt || '') || null,
        onUpdate: answer => onUpdate?.({ ...answer, state: answer.state === 'pending' ? 'pending' : loadRow(id)?.state || current.state, txId: loadRow(id)?.txId || null }) })
        .done.then(answer => finish({ ...answer, state: loadRow(id)?.state || current.state, perOp: answer.perOp || loadRow(id)?.perOp }));
      return;
    }
    if (FINAL_STATES.has(current.state)) { const answer = { state: current.state, perOp: current.perOp, error: current.error || '' }; onUpdate?.(answer); finish(answer); return; }
    if (current.state === 'never-sent') { const answer = { state: 'never-sent', timedOut: timedOutUnsent(current), error: current.error || '', by: current.neverSentBy || null, walletError: current.walletError || null }; onUpdate?.(answer); finish(answer); return; }
    if (current.txId) { start(current); return; }
    // Only a wallet that answered without an error may have signed; silence and HiveAuth's expiry say nothing of the kind.
    let shownMessage = current.walletFailedAt || timedOutCheck(current) ? current.message : current.answeredAt
      ? 'Signed in the wallet; finding the transaction on Hive. Nothing will be sent again.' : WALLET_SILENT;
    onUpdate?.({ state: 'pending', txId: null, message: shownMessage, timedOut: timedOutCheck(current) });
    const stop = subscribeConfirmation(account, operations, next => {
      if (started) return;
      // The finder's own line (open request, newest edge, CLAIM_HELD_NEVER_ASKED) reaches the flow's pending line.
      if (next?.state === 'pending' && !next.txId && next.message && next.message !== shownMessage) {
        shownMessage = next.message; onUpdate?.({ state: 'pending', txId: null, message: next.message, timedOut: timedOutCheck(next) });
      }
      if (next?.state === 'never-sent' && !next.txId) { stop(); const answer = { state: 'never-sent', timedOut: timedOutUnsent(next), error: next.error || '', by: next.neverSentBy || null, walletError: next.walletError || null }; onUpdate?.(answer); finish(answer); return; }
      if (next?.txId) { stop(); start(next); }
    });
    findSignedTransaction(account, operations).catch(() => {});
  });
}

// A genuine second step (pool settlement, the next routing step) waits through the same scheduler.
export function waitForStep({ key, check, onUpdate }) {
  return waitThrough({ key: `step:${key}`, check, onUpdate }).done;
}

// The wallet has not answered at all: hand the request to the own-history finder (the gate calls this; G1 keeps
// every other deadline out of the flows).
export function afterWalletSilence(callback, ms = WALLET_SILENCE_MS) {
  let cancelled = false;
  clock.sleep(ms).then(() => { if (!cancelled) callback(); });  // unref'd like every confirmer timer
  return () => { cancelled = true; };
}

// Own-history finder (: own account, that exact action; the SERVER keeps the schedule and the budget).
// api/confirm/find answers one of: found (tx_id) | wait (next_in_s: the next read the server allows) | absent (the
// expiry read proved it, covering the signing moment and fresh to the expiry) | unproven (next_in_s: try again later)
// | unmatchable (the operations carry no nonce: never matched in history). The server counts the reads per action, so
// two tabs or a reload never add reads; this loop only sleeps for as long as the server says.
const UNPROVEN = 'Your latest Hive operations do not show this action yet. Nothing will be sent again; Ceres reads them once more when the transaction expires (about an hour after signing) and then tells you if it was sent.';
const UNCOVERED = 'Ceres could not yet read back to the moment you signed, so it cannot prove whether this action was sent. Nothing will be sent again; Ceres keeps reading.';
const OPEN_REQUEST = 'The wallet never answered this request, so it may still be approved there. Ceres keeps looking in your own Hive operations and tells you when it appears; nothing will be sent again.';
const NEWEST_EDGE = 'Ceres can prove this was not sent once your account shows a newer Hive operation. Nothing will be sent again; Ceres keeps checking.';
const WALLET_SILENT = 'Your wallet did not say whether it signed. Ceres checks your Hive history; nothing will be sent again.';
const UNMATCHABLE = 'This action carries no reference Ceres can find in your Hive history. Nothing will be sent again.';
async function finderSleep(key, ms) {
  await Promise.race([clock.sleep(Math.max(0, ms)), new Promise(resolve => finderWakes.set(key, resolve))]);
  finderWakes.delete(key);
}
function retainDuplicateVerdicts(row, transactions) {
  for (const item of Array.isArray(transactions) ? transactions : []) {
    const txId = typeof item === 'string' ? item : item?.tx_id;
    if (!/^[a-f0-9]{40}$/i.test(txId) || txId.toLowerCase() === row.txId) continue;
    const operations = Array.isArray(item?.operations) && item.operations.length >= 1 && item.operations.length <= 5
      ? item.operations : null;
    if (!operations) continue; // The game's verdict must use this transaction's actual signed nonce vector.
    const id = `${row.id}#tx:${txId.toLowerCase()}`;
    if (loadRow(id)) continue;
    const duplicate = saveRow({ ...row, id, operations, txId: txId.toLowerCase(), state: 'pending',
      orphan: true, watchDuplicates: false, message: '', error: '', rev: 0,
      perOp: operations.map((_, index) => ({ index, state: 'pending' })) });
    rowWaiter(duplicate);
  }
}
function watchActionDuplicates(rowId) {
  const initial = loadRow(rowId);
  if (!initial?.watchDuplicates || !initial.actionId) return;
  const key = `${rowId}#duplicates`;
  if (live.has(key)) return;
  const task = (async () => {
    for (;;) {
      const row = loadRow(rowId);
      if (!row?.watchDuplicates || !row.actionId) return;
      let answer = null;
      try {
        const response = await boundedJson(`/api/confirm/find?player=${encodeURIComponent(row.account)}`, {
          operations: row.operations, attempt: row.attemptId, action_id: row.actionId,
          since: serverIso(Date.parse(row.since)), answered: Boolean(row.answeredAt),
          closed: Boolean(row.closedAt), ...(row.beginToken ? { begin_token: row.beginToken } : {}),
        });
        answer = response.ok ? response.body : null;
      } catch (_) {}
      const current = loadRow(rowId);
      if (!current?.watchDuplicates) return;
      if (answer?.status === 'found') {
        retainDuplicateVerdicts(current, answer.matched_transactions || []);
        if (answer.watch_duplicates !== true) {
          saveRow({ ...current, watchDuplicates: false });
          return;
        }
      }
      const seconds = Number(answer?.next_in_s);
      await finderSleep(key, Number.isFinite(seconds) && seconds > 0 ? Math.max(1000, seconds * 1000) : 15000);
    }
  })().finally(() => live.delete(key));
  live.set(key, task);
}
export async function findSignedTransaction(account, operations) {
  return findRow(trackSigning(account, operations).id);
}
// The finder of ONE row: the current attempt, or a detached attempt that is still watched (.
async function findRow(rowId) {
  const row = loadRow(rowId);
  if (!row) return null;
  if (row.txId) return row.txId;
  if (!stillLooking(row)) return null;
  const attempt = row.attempt || 1;
  const key = `${row.id}#${attempt}`;
  if (live.has(key)) return live.get(key);
  const task = (async () => {
    for (;;) {
      const current = loadRow(row.id);
      if (!current || (current.attempt || 1) !== attempt || !stillLooking(current)) return current?.txId || null;
      if (current.txId) return current.txId;
      let answer = null;
      const askedAt = clock.now(), clockKnown = serverSkewKnown;   // `covered` is judged from the signing time this request names
      try {
        const exclude = otherAttemptTxIds(current);
        const response = await boundedJson(`/api/confirm/find?player=${encodeURIComponent(current.account)}`, {
          operations: current.operations, attempt: current.attemptId, since: serverIso(Date.parse(current.since)),
          ...(current.actionId ? { action_id: current.actionId } : {}),
          answered: Boolean(current.answeredAt), closed: Boolean(current.closedAt),
          ...(current.beginToken ? { begin_token: current.beginToken } : {}),
          ...(current.reanchor ? { reanchor: true } : {}),
          ...(exclude.length ? { exclude_tx_ids: exclude } : {}),
        });
        answer = response.status === 422 ? { status: 'unmatchable' } : response.ok ? response.body : null;
      } catch (_) { answer = null; }
      let now = loadRow(row.id);
      if (!now || (now.attempt || 1) !== attempt || !stillLooking(now)) return now?.txId || null;
      if (typeof answer?.action_id === 'string' && /^[a-f0-9]{32}$/.test(answer.action_id) && now.actionId !== answer.action_id)
        now = saveRow({ ...now, actionId: answer.action_id });
      if (answer?.overflow === true && !timedOutCheck(now) && now.message !== 'Many actions at once: checking every 15 seconds')
        now = saveRow({ ...now, overflow: true, message: 'Many actions at once: checking every 15 seconds' });
      // Whether the own-history read itself failed (: screens say so; a failed read is never evidence).
      if (Boolean(now.findUnavailable) !== !answer || (now.reanchor && answer)) now = saveRow({ ...now, findUnavailable: !answer, ...(answer ? { reanchor: false } : {}) });
      if (answer?.status === 'found' && /^[a-f0-9]{40}$/i.test(answer.tx_id || '')) {
        retainActionMatch(now, answer.tx_id);
        // The same reviewed action can be found under another nonce (it was signed twice). That transaction is judged by
        // the operations it really carries; judged by ours it stayed "a shape Ceres does not recognise" for ever.
        const carried = answer.matched_transactions?.find(item => item?.tx_id?.toLowerCase() === answer.tx_id.toLowerCase())?.operations;
        if (Array.isArray(carried) && carried.length === now.operations.length && JSON.stringify(carried) !== JSON.stringify(now.operations))
          now = saveRow({ ...now, foundOperations: carried });
        const attached = attachRow(now.id, answer.tx_id);
        retainDuplicateVerdicts(attached, answer.matched_transactions || []);
        if (answer.watch_duplicates === true) {
          saveRow({ ...attached, watchDuplicates: true });
          watchActionDuplicates(attached.id);
        }
        // F9: an orphan (left by a previous page) has no flow to read it: its verifier starts at once. An in-page flow
        // reads with its own check (confirmAction subscribed and started it when the id was attached).
        // IN-0888: so does an attempt reopened after "never asked" (its screen already finished with that ending).
        const reopened = now.state === 'never-sent' && now.neverSentBy === 'wallet-expired';
        if ((attached.orphan || reopened) && !waiters.has(`${attached.id}#${attempt}`) && attached.state === 'pending') rowWaiter(attached);
        return answer.tx_id.toLowerCase();
      }
      if (answer?.status === 'absent' && now.state === 'pending') {
        markRow(now.id, 'never-sent', { by: 'history',
          error: 'Your own Hive operations show no such action, and its transaction has expired. It was not sent.' });
        return null;
      }
      if (answer?.status === 'unmatchable') { if (now.state === 'pending') saveRow({ ...now, message: UNMATCHABLE }); return null; }
      // IN-0888: the request is over (HiveAuth's own expiry, an error the wallet reported, or no answer at all for the
      // transaction's whole lifetime by the server's clock) AND own-history reads asked for after that end succeeded
      // without showing the action: two of them after an expiry or an error, because one node may lag behind another.
      // A failed read never ends an attempt: signing again could then order twice.
      const failed = Boolean(now.walletFailedAt);
      const endedAt = now.state === 'pending' && (failed || !now.answeredAt) && !now.neverAskedAt ? requestEndedAt(now) : null;
      const clean = clockKnown && historyWasRead(answer);
      const agreed = endedAt != null && clean && now.cleanReadAt >= endedAt + HISTORY_SETTLE_MS && askedAt >= endedAt + HISTORY_AGAIN_MS;
      if (endedAt != null && clean && !now.cleanReadAt && askedAt >= endedAt + HISTORY_SETTLE_MS) now = saveRow({ ...now, cleanReadAt: askedAt });
      const decidesAt = endedAt == null ? null : endedAt + (now.cleanReadAt ? HISTORY_AGAIN_MS : HISTORY_SETTLE_MS);
      if (now.state === 'pending' && (failed || !now.answeredAt) && !now.neverAskedAt
          && (agreed || (walletNeverAnswered(now, answer) && historyWasRead(answer)))) {
        endNeverAsked(now.id, failed ? 'wallet-error' : walletNeverAnswered(now, answer) ? 'lifetime' : 'hiveauth');
        now = loadRow(now.id) || now;     // a held claim stays pending: never write an older copy over its line
        if (now.state !== 'pending') continue;
      }
      const delayS = Number(answer?.next_in_s);
      // The line changes only when the wait is long (the expiry read) or the proof could not be completed yet.
      const message = answer?.status === 'unproven' ? (answer.reason === 'open' ? OPEN_REQUEST : answer.reason === 'newest-edge' ? NEWEST_EDGE : UNCOVERED)
        : answer?.status === 'wait' && delayS > WINDOW_MS / 1000 ? UNPROVEN : null;
      if (message && !now.overflow && now.state === 'pending' && !now.neverAskedAt && !now.walletFailedAt && !timedOutCheck(now) && now.message !== message) saveRow({ ...now, message });
      let sleepMs = Number.isFinite(delayS) && delayS >= 0 ? delayS * 1000 : FINDER_RETRY_MS;
      // A held routing claim can return an already-due read forever. Its browser watcher must yield to
      // the server's next scheduled opportunity rather than spin at zero delay.
      // (Without any server answer yet the skew is unknown: the next answer measures it; no faster retry.)
      // Ask as soon as a read may decide; after that moment the server's own schedule sets the pace (never a zero delay).
      if (decidesAt != null && now.state === 'pending' && decidesAt > clock.now()) sleepMs = Math.min(sleepMs, decidesAt - clock.now());
      if (now.holdsServerClaim && now.neverAskedAt && sleepMs < 15000) sleepMs = 15000;
      await finderSleep(key, sleepMs);
    }
  })().finally(() => { live.delete(key); });
  live.set(key, task);
  return task;
}

// Page load, visibilitychange (visible), pageshow and a write in another tab: read at once; hidden-tab timer throttling
// cannot delay a result. Rows a previous page left behind are orphans: their verifier starts here, and the UI consumer
// (confirm-notices.js) shows their result.
export function resumeConfirmations({ before = Infinity } = {}) {
  flushDirty();
  waiters.forEach(waiter => wakeWaiter(waiter));
  finderWakes.forEach(wake => wake());
  for (const row of allRows()) {
    if (row.walletCallbackTxId) reportWalletCallback(row, { replay: true });
    if (row.watchDuplicates) watchActionDuplicates(row.id);
    if (!stillLooking(row) || !(Date.parse(row.since) < before)) continue;
    const key = `${row.id}#${row.attempt || 1}`;
    if (before !== Infinity && !row.orphan && row.state === 'pending') saveRow({ ...row, orphan: true });
    if (row.txId) { if (!waiters.has(key)) rowWaiter(row); continue; }
    if (!live.has(key)) findRow(row.id).catch(() => {});
  }
}
function onForeignChange(id) {
  const row = loadRow(id);
  if (!row) return;
  publish(row);
  const waiter = waiters.get(`${row.id}#${row.attempt || 1}`);
  if (waiter) wakeWaiter(waiter);
  finderWakes.get(`${row.id}#${row.attempt || 1}`)?.();
}
if (globalThis.window?.addEventListener) {
  window.addEventListener('visibilitychange', () => { if (globalThis.document?.visibilityState === 'visible') resumeConfirmations(); });
  window.addEventListener('pageshow', () => resumeConfirmations());
  window.addEventListener('pagehide', () => flushDirty());   // P1-6: last chance to make a dirty row durable
  // Another tab wrote a row (F6): merge it, tell subscribers, wake its reader.
  window.addEventListener('storage', event => {
    if (!event?.key?.startsWith?.(PREFIX) || !event.newValue) return;
    try { const row = JSON.parse(event.newValue); if (row?.id) { mem.set(row.id, merge(mem.get(row.id) || null, row)); onForeignChange(row.id); } } catch (_) {}
  });
  if (channel) channel.onmessage = event => { if (event?.data?.id) onForeignChange(event.data.id); };
  migrateLegacy();
  pruneOld();
  // Page load: only rows a previous page left behind (a request signing in this page is not an orphan).
  const loadedAt = clock.now();
  queueMicrotask(() => resumeConfirmations({ before: loadedAt }));
}
