// The staged changes of the logged-in player, as the production server has them (maintainer, 28 Dec 2026; library/plans/online-profile-2026-12-28.md).
// Nothing staged is kept in this browser. This module holds the copy the page draws, sends every edit within 5 seconds or says "Not saved", asks every
// 10 seconds what another device changed, and gets the right to sign: only the page that holds it may open the wallet for those changes.
// It imports only the login, so every module can use it.
import { hasLogin, loginAccount, loginChecked, loginHeaders, recheckLogin } from './login-state.js';

export const SAVE_LIMIT_MS = 5000;
export const READ_EVERY_MS = 10000;
const BEAT_MS = 20000;
const LOOK_MS = 60000;
const RETRY_MS = 400;
const LAST_SAVE_BYTES = 30000;
export const AWAY_TEXT = 'Not saved. Atlas cannot be reached.';
export const AWAY_SIGN_TEXT = 'Nothing was sent. Atlas cannot be reached, so Ceres cannot tell whether another device is signing this.';
const REFUSED_TEXT = {
  stale: 'This was changed on your other device. Your change here was not saved.',
  removed: 'This was removed or signed on your other device.',
  signing: 'This is being signed right now. Your change was not saved.',
  paused: 'Your phone may still approve this. Ceres is checking.',
  card_used: 'This card is already staged on another plot or slot.',
  place_taken: 'This resource already has an open pool deposit.',
  needs_choice: 'Choose Keep or Remove for this order first.',
  taken_back: 'Nothing was sent. The time to sign this change ran out. Sign it again.',
};
const SIGN_TEXT = { signing: 'Being signed on another device or in another tab. Nothing was sent.', stale: 'This was changed on your other device. Look at it again before you sign.' };

const changesStore = { account: '', loaded: false, away: false, tag: '', at: [-1, -1], server: new Map(), signing: [], queue: new Map(), flight: null, sending: null, outlives: false, login: 0 };
// Edits that met the end of the login (it ran out, or the player logged out elsewhere). They wait here, in this page's memory only, until the same player logs in
// again; then they are sent with the same step ids, so one that did arrive never counts twice.
const kept = new Map();        // account -> { flight: [entry], queue: [entry] }
let loginGone = null;          // resolves when edits had to wait: a signature that waits for them is given up
const newLoginGone = () => { let end; const promise = new Promise(resolve => { end = resolve; }); loginGone = { promise, end }; };
newLoginGone();
const rights = new Map();      // this page's own rights that are not over yet
const listeners = new Set();
let problemListener = null;
let reading = null;
let readTimer = null;
let lookedAt = 0;

const low = value => String(value || '').toLowerCase();
const randomId = () => (globalThis.crypto?.randomUUID?.() || `${Date.now().toString(16)}-${Math.random().toString(16).slice(2)}-${Math.random().toString(16).slice(2)}`);
const wait = ms => new Promise(resolve => { setTimeout(resolve, ms); });
export function canonical(value) {
  return JSON.stringify(value, (_key, item) => (item && typeof item === 'object' && !Array.isArray(item)
    ? Object.fromEntries(Object.keys(item).sort().map(key => [key, item[key]])) : item));
}

// `fn({ids})`: the page's copy changed. Every listener compares with what it shows; its own saves come back here too.
export function onChanges(fn) { listeners.add(fn); return () => listeners.delete(fn); }
export function onChangesProblem(fn) { problemListener = fn; }   // one short sentence for the player
const announceChanges = () => listeners.forEach(fn => { try { fn(); } catch (error) { console.error(error); } });
const tell = text => { try { problemListener?.(text); } catch (_) { /* no page */ } };

// What the page may do and show
export function changesReady(account) { return changesStore.loaded && Boolean(changesStore.account) && changesStore.account === low(account) && hasLogin(account); }
/* * '' = this player's changes can be staged and signed here. Else why not: 'login', 'other' (somebody else's board), 'loading' or 'away'. */
export function stagingBlocked(account) {
  if (!account) return 'loading';
  if (!loginAccount()) return 'login';
  if (!hasLogin(account)) return 'other';
  if (changesStore.away) return 'away';
  return changesReady(account) ? '' : 'loading';
}
function shown(id) {
  const own = changesStore.queue.get(id) || changesStore.flight?.get(id);
  const saved = changesStore.server.get(id);
  if (!own) return saved || null;
  return own.data === null ? null : { ...(saved || { id, version: 0, created_at: own.at }), data: own.data };
}
/* * The staged changes of one kind ('m', 'b', 'l', 'c', 'o', 'g' or 'p'), oldest first: {id, key, version, data, hold}. Copies: editing them changes nothing. */
export function changesOf(kind, account) {
  if (!changesReady(account)) return [];
  const ids = new Set([...changesStore.server.keys(), ...(changesStore.flight?.keys() || []), ...changesStore.queue.keys()]);
  return [...ids].filter(id => id[0] === kind).map(shown).filter(Boolean)
    .sort((a, b) => a.created_at - b.created_at || (a.id < b.id ? -1 : 1))
    .map(item => ({ id: item.id, key: item.id.slice(2), version: item.version, hold: item.hold || null, data: JSON.parse(JSON.stringify(item.data)) }));
}
/* * null, or who is signing this change: {mine, state: 'open' | 'sending' | 'overdue' | 'paused', since (seconds), txId}. */
export function signingOf(id) {
  const version = changesStore.server.get(id)?.version;
  const row = changesStore.signing.find(right => right.items.some(item => item.id === id && item.version === version));
  return row ? { mine: row.page === PAGE && Boolean(ownRightOf(id)), state: row.state, since: row.since, txId: row.tx_id || null } : null;
}
/* * One sentence when somebody else may be signing this change, else ''. A page that was refreshed counts as somebody else. */
export function heldText(id) {
  const held = signingOf(id);
  if (!held || held.mine) return '';
  return held.state === 'paused' ? 'Your phone may still approve this. Ceres is checking.'
    : ['sending', 'overdue'].includes(held.state) ? 'Signed. Ceres is checking the result.' : 'Being signed on another device or in another tab.';
}
// What a change says, without what this page only notes about its own signing (a mark, a step of an upgrade plan).
const NOTES = ['unanswered', 'updated_at', 'problem', 'state', 'combine', 'cleared_combine_nonce'];
const meaning = item => (item ? canonical(Object.fromEntries(Object.entries(item.data).filter(([key]) => !NOTES.includes(key)))) : null);
/* * What these staged changes say right now. Take it in the moment the operations are built from them, and hand it to `askRight`: when another device
 * has changed one since, the wallet stays closed. */
export const reviewed = ids => Object.fromEntries(ids.map(id => [id, meaning(shown(id))]));
/* * The same for one change whose operations are built from a copy that the page kept (`said`: every field that is signed). A copy that no longer says
 * what is saved gives no terms, so `askRight` refuses it. Not set and 0 are the same. */
export function reviewedAs(id, said) {
  const data = shown(id)?.data;
  return data && Object.entries(said).every(([key, value]) => canonical(value || null) === canonical(data[key] || null)) ? reviewed([id]) : {};
}
/* * For something signed outside Changes. `review` is `reviewed([id])` of when the player saw the terms: the staged change of the same place, if there was
 * one, is signed with it. One that disappeared or appeared since then stops the signing: the other device may be at it. */
export function stagedInReview(review) {
  const [[id, terms]] = Object.entries(review);
  if (terms !== null) return { staged: { ids: [id], reviewed: review } };
  if (shown(id)) throw notSent(SIGN_TEXT.stale, { stagedCode: 'stale' });
  return {};
}
const ownRightOf = id => [...rights.values()].find(right => right.items.some(item => item.id === id));

// Reading
// `account`: whose changes these are. An answer that arrives after another player logged in here is not shown to them.
function adoptChanges(view, tag, account) {
  if (account !== changesStore.account) return;
  const [generation, revision, rightsRevision] = String(tag || '').replace(/"/g, '').split(':');
  const at = [Number(revision) || 0, Number(rightsRevision) || 0];
  // Two answers can cross: an older one never replaces a newer one.
  if (changesStore.loaded && generation === changesStore.generation && (at[0] < changesStore.at[0] || at[1] < changesStore.at[1])) return;
  Object.assign(changesStore, { generation, at, tag, loaded: true, away: false, signing: Array.isArray(view.signing) ? view.signing : [],
    server: new Map((view.changes || []).map(item => [item.id, item])) });
}
async function atlasRequest(account, path, method, body, limit, keepalive = false) {
  const response = await fetch(path, { method, cache: 'no-store', ...(keepalive ? { keepalive } : {}), signal: AbortSignal.timeout(Math.max(1, limit)),
    headers: { ...loginHeaders(account), ...(body ? { 'Content-Type': 'application/json' } : changesStore.tag && method === 'GET' ? { 'If-None-Match': changesStore.tag } : {}) },
    ...(body ? { body: JSON.stringify(body) } : {}) });
  if (response.status >= 500 || response.status === 429) throw new Error(`Atlas answered ${response.status}`);
  return { status: response.status, tag: response.headers.get('ETag') || '', body: response.status === 304 ? null : await response.json() };
}
// The same request again until it is answered or the time is over. Every step carries its own id, so a repeat never counts twice.
async function answered(account, path, method, body, limit = SAVE_LIMIT_MS) {
  const end = Date.now() + limit;
  // A save outlives the page that sent it. Browsers allow that for small requests only, so a repeat goes without it.
  let keepalive = method === 'PATCH' && JSON.stringify(body).length < 30000;
  for (;;) {
    if (method === 'PATCH') changesStore.outlives = keepalive;
    try { return await atlasRequest(account, path, method, body, end - Date.now(), keepalive); }
    catch (error) {
      keepalive = false;
      if (Date.now() + RETRY_MS >= end) throw Object.assign(new Error(AWAY_TEXT), { away: true, cause: error });
      await wait(RETRY_MS);
    }
    if (low(account) !== changesStore.account) throw Object.assign(new Error('The login changed.'), { away: true });
  }
}
function openChangesAccount() {
  const name = loginAccount();
  if (changesStore.account === name) return;
  keepUnsaved([...(changesStore.flight?.values() || [])]);
  Object.assign(changesStore, { account: name, loaded: false, away: false, tag: '', generation: '', at: [-1, -1], server: new Map(), signing: [], queue: new Map(), flight: null, sending: null, login: changesStore.login + 1 });
  announceChanges();
}
/* * Does this page still hold edits of this player that wait for the next login? */
export const waitsForLogin = account => kept.has(low(account));
function keepUnsaved(flight) {
  const queue = [...changesStore.queue.values()];
  if (!changesStore.account || !flight.length && !queue.length) return;
  const before = kept.get(changesStore.account);
  kept.set(changesStore.account, { flight: [...(before?.flight || []), ...flight], queue: [...(before?.queue || []), ...queue] });
  changesStore.queue = new Map();
  changesStore.flight = null;
  const gone = loginGone;
  newLoginGone();
  gone.end(false);
}
// The player is logged in again and the saved changes are here: what waited goes out now, first what had been on its way, then what was edited after it.
function sendKept() {
  const mine = kept.get(changesStore.account);
  if (!mine || !changesReady(changesStore.account) || changesStore.sending) return;
  kept.delete(changesStore.account);
  for (const entry of mine.flight) {
    const older = changesStore.queue.get(entry.id);
    if (older) entry.saved.then(older.settle);
    changesStore.queue.set(entry.id, entry);
  }
  if (mine.flight.length) flush();
  for (const entry of mine.queue) {
    const { id } = entry, other = changesStore.queue.get(id);
    if (other) { entry.base = other.base; entry.saved.then(other.settle); }
    if (entry.base === 'now') entry.base = changesStore.flight?.has(id) || ownRightOf(id) ? 'after' : changesStore.server.get(id)?.version || 0;
    if (entry.data === null && entry.base === 0) { changesStore.queue.delete(id); entry.settle(true); continue; }
    changesStore.queue.set(id, entry);
    if (entry.base !== 'after' || changesStore.flight?.has(id) || ownRightOf(id)) continue;
    // The signature it waited for is over and its outcome was not seen here: never guess, what the production server has stands.
    if (entry.data === null && !changesStore.server.has(id)) { changesStore.queue.delete(id); entry.settle(true); continue; }
    drop([entry]);
    tell(REFUSED_TEXT.stale);
  }
  queueMicrotask(flush);
}
/* * Is anything edited here that the production server does not have yet: waiting, on its way, or waiting for the next login? */
export const somethingUnsaved = () => changesStore.queue.size > 0 || changesStore.flight !== null || kept.size > 0;
// Nothing staged is kept in this browser, so leaving with an unsaved change can lose it: the browser asks first (maintainer, 29 Dec 2026). Not for a link that
// opens the wallet app: the page stays, and that login is what saves the change.
let appLinkAt = -1e9;
function warnBeforeLeaving() {
  window.addEventListener('click', event => {
    const link = event.target?.closest?.('a[href]');
    if (link && !/^https?:$/.test(link.protocol)) appLinkAt = performance.now();
  }, { capture: true });
  window.addEventListener('beforeunload', event => {
    if (!somethingUnsaved() || performance.now() - appLinkAt < 1000) return;
    event.preventDefault();
    event.returnValue = '';   // older browsers
  });
}
/* * Resolves when this player is logged in here and the saved changes are loaded. */
function loadedAgain(account) {
  if (changesReady(account)) return Promise.resolve();
  return new Promise(resolve => { const stop = onChanges(() => { if (changesReady(account)) { stop(); resolve(); } }); });
}
export function readChanges() {
  openChangesAccount();
  const account = changesStore.account;
  if (!account) return Promise.resolve(false);
  reading ??= (async () => {
    try {
      const answer = await answered(account, '/api/me/changes', 'GET', null);
      if (changesStore.account !== account) return false;
      if (answer.status === 401) { changesStore.loaded = false; recheckLogin(); announceChanges(); return false; }
      if (answer.status === 304) { if (changesStore.away) { changesStore.away = false; announceChanges(); } sendKept(); lookIfUnclear(account); return true; }
      if (answer.status !== 200) throw new Error(`HTTP ${answer.status}`);
      adoptChanges(answer.body, answer.tag, account);
      sendKept();
      announceChanges();
      lookIfUnclear(account);
      return true;
    } catch (_) {
      if (changesStore.account === account && !changesStore.away) { changesStore.away = true; announceChanges(); }
      return false;
    } finally { reading = null; }
  })().then(done => (changesStore.account === account ? done : readChanges()));
  return reading;
}
// A change whose page disappeared while it was being sent, or whose phone request may still be open: the production server looks on Hive, at most once a minute.
function lookIfUnclear(account) {
  if (Date.now() - lookedAt < LOOK_MS || !changesStore.signing.some(row => row.state !== 'open' && !row.items.some(item => ownRightOf(item.id)))) return;
  lookedAt = Date.now();
  atlasRequest(account, '/api/me/signing', 'POST', { action: 'look' }, 60000)
    .then(answer => { if (answer.status === 200 && changesStore.account === account) { adoptChanges(answer.body, answer.tag, account); announceChanges(); } }).catch(() => {});
}

// Saving
/* * Save changes: [{id, data}], `data: null` removes. Shown at once, sent at once. Resolves true when the production server has them, false when they were not saved.
 * Edits that meet the end of the login wait for the next one. `keep`: also when the login was over before; only for the result of something that was signed
 * already, never for a new click. */
export function editChanges(account, edits, { keep = false } = {}) {
  const blocked = stagingBlocked(account);
  const waits = () => kept.get(low(account))?.queue.some(entry => edits.some(({ id }) => id === entry.id));
  // While the production server is away only the end of something waits (or it would be offered again), and what follows an edit that waits already.
  if (keep && (['login', 'other', 'loading'].includes(blocked) || blocked === 'away' && (waits() || edits.every(({ data }) => data === null)))) {
    const name = low(account), waiting = kept.get(name) || { flight: [], queue: [] };
    const saved = edits.map(({ id, data, why }) => {
      const entry = newEntry(id, data, why, 'now');
      waiting.queue.push(entry);
      return entry.saved;
    });
    kept.set(name, waiting);
    queueMicrotask(announceChanges);
    if (blocked === 'loading') readChanges();
    return Promise.all(saved).then(results => results.every(Boolean));
  }
  if (blocked) { if (blocked === 'away') tell(AWAY_TEXT); return Promise.resolve(false); }
  const entries = [];
  for (const { id, data, why } of edits) {
    if (data === null && !shown(id)) continue;
    const waiting = changesStore.queue.get(id);
    // `after`: this page is already saving or signing this change; the version is the one that comes out of that.
    const base = waiting ? waiting.base : changesStore.flight?.has(id) || ownRightOf(id) ? 'after' : changesStore.server.get(id)?.version || 0;
    if (data === null && base === 0) { changesStore.queue.delete(id); waiting?.settle(true); continue; }
    const entry = newEntry(id, data, why, base, waiting);
    entry.early = data === null && base === 'after' && ownRightOf(id)?.outcome === undefined && Boolean(ownRightOf(id));
    changesStore.queue.set(id, entry);
    entries.push(entry);
  }
  if (entries.length) queueMicrotask(flush);
  return Promise.all(entries.map(entry => entry.saved)).then(results => results.every(Boolean));
}
function newEntry(id, data, why, base, waiting = null) {
  let settle;
  const saved = new Promise(resolve => { settle = resolve; });
  return { id, data: data === null ? null : JSON.parse(JSON.stringify(data)), why, base, early: false, op: randomId(), at: Date.now() / 1000, saved,
    settle: value => { settle(value); waiting?.settle(value); } };
}
/* * The player's answer to "Also staged on another device": this one is meant too. */
export async function keepChange(account, id) {
  const entry = changesStore.server.get(id);
  if (!entry || stagingBlocked(account)) return false;
  try {
    const answer = await answered(low(account), '/api/me/changes', 'PATCH', { ops: [{ op_id: randomId(), type: 'keep', id, version: entry.version }] });
    if (low(account) !== changesStore.account) return false;
    if (answer.status === 200) { adoptChanges(answer.body, answer.tag, low(account)); announceChanges(); return true; }
    if (answer.body?.current) { adoptChanges(answer.body.current, answer.tag, low(account)); announceChanges(); }
    refused(answer);
  } catch (_) { if (low(account) === changesStore.account) lost(); }
  return false;
}
/* * One record from before the move to the production server, exactly as this browser stored it. Resolves its report, false when the production server refused it, or null when it was not reached. */
export async function importRecord(account, name, raw, synced = false) {
  try {
    const answer = await answered(low(account), '/api/me/changes/import', 'POST', { name, raw, synced }, 20000);
    if (answer.status !== 200) return answer.status === 401 ? null : false;
    adoptChanges(answer.body, answer.tag, low(account));
    announceChanges();
    return answer.body.report;
  } catch (_) { return null; }
}
function refused(answer) {
  const body = answer.body || {};
  if (answer.status === 401) { recheckLogin(); tell('Not saved. Log in again.'); return; }
  tell(REFUSED_TEXT[body.code] || `Not saved. ${body.detail || 'Atlas refused it.'}`);
}
function lost() { changesStore.away = true; tell(AWAY_TEXT); announceChanges(); }
function drop(entries) { for (const entry of entries) { if (changesStore.queue.get(entry.id) === entry) changesStore.queue.delete(entry.id); entry.settle(false); } }

const stepOf = ({ op, id, data, base, why }) => ({ op_id: op, id, version: base, ...(data === null ? { type: 'remove', why: why || 'undone' } : { type: 'set', data }) });
async function flush() {
  if (changesStore.sending) return;
  const { account, login } = changesStore;
  for (;;) {
    const batch = [...changesStore.queue.values()].filter(entry => entry.base !== 'after').slice(0, 500);
    if (!batch.length || changesStore.login !== login) return;
    batch.forEach(entry => changesStore.queue.delete(entry.id));
    changesStore.flight = new Map(batch.map(entry => [entry.id, entry]));
    const sending = changesStore.sending = answered(account, '/api/me/changes', 'PATCH', { ops: batch.map(stepOf) });
    let answer = null;
    try { answer = await sending; } catch (_) { /* below */ } finally { if (changesStore.sending === sending) changesStore.sending = null; }
    if (changesStore.login !== login) return;   // the login ended or changed meanwhile: these edits wait for this player's next login
    if (answer?.status === 401) {
      // Refused before anything was read, so nothing of it arrived. The edits wait for the login. If the login still stands they are tried once more.
      const again = batch.some(entry => entry.triedIn === login);
      batch.forEach(entry => { entry.triedIn = login; });
      if (again) { changesStore.flight = null; drop([...batch, ...changesStore.queue.values()]); refused(answer); announceChanges(); return; }
      keepUnsaved(batch);
      announceChanges();
      await recheckLogin();
      if (changesStore.login === login) readChanges();
      return;
    }
    changesStore.flight = null;
    if (!answer) {
      // Whether this arrived is not known: the next read shows what the production server really has. Edits made meanwhile stand on it, so they go too.
      drop([...batch, ...changesStore.queue.values()]);
      lost();
      announceChanges();
      readChanges();
      return;
    }
    if (answer.status === 200) {
      adoptChanges(answer.body, answer.tag, account);
      batch.forEach(entry => { follow(entry.id, entry.data); entry.settle(true); });
    } else {
      // Only the refused change is dropped. The others were not saved with it, so they are sent again.
      if (answer.body?.current) adoptChanges(answer.body.current, answer.tag, account);
      const failed = batch.filter(entry => entry.id === answer.body?.change_id);
      const gone = failed.length ? failed : batch;
      drop([...gone, ...gone.map(entry => changesStore.queue.get(entry.id)).filter(Boolean)]);
      for (const entry of batch) {
        if (gone.includes(entry)) continue;
        const newer = changesStore.queue.get(entry.id);
        if (newer) { newer.base = entry.base; entry.settle(true); } else changesStore.queue.set(entry.id, entry);
      }
      refused(answer);
    }
    announceChanges();
  }
}
// The version an edit waited for is known now. If something else is there than what this page put there, the other device was first.
function follow(id, data) {
  const entry = changesStore.queue.get(id);
  if (entry?.base !== 'after' || ownRightOf(id)) return;
  const saved = changesStore.server.get(id);
  if (!saved && entry.data === null) { changesStore.queue.delete(id); entry.settle(true); return; }
  if (!saved && data === null) { entry.base = 0; return; }   // signed and done; this is a new change in its place
  if (saved && data !== null && canonical(saved.data) === canonical(data)) { entry.base = saved.version; return; }
  drop([entry]);
  tell(saved ? REFUSED_TEXT.stale : REFUSED_TEXT.removed);
}
/* * Everything this page staged so far is on the production server (false: something could not be saved). */
async function savedNow(ids) {
  const own = id => changesStore.queue.get(id) || changesStore.flight?.get(id);
  for (let entry = ids.map(own).find(Boolean); entry; entry = ids.map(own).find(Boolean)) if (!await Promise.race([entry.saved, loginGone.promise])) return false;
  return true;
}

// The right to sign
// This page's name. Its Web Lock lives exactly as long as the page: when another page can take it, this one is gone.
const PAGE = randomId();
const PAGES_KEY = 'ceres:signing-pages:v1';
const pageLock = id => `ceres:page:${id}`;
try { globalThis.navigator?.locks?.request?.(pageLock(PAGE), () => new Promise(() => {}))?.catch?.(() => {}); } catch (_) { /* no Web Locks: signing is refused elsewhere */ }
function signingPages() {
  try { const list = JSON.parse(localStorage.getItem(PAGES_KEY) || '[]'); return Array.isArray(list) ? list.filter(item => typeof item?.id === 'string') : []; }
  catch (_) { return []; }
}
function writeSigningPages(list) { try { localStorage.setItem(PAGES_KEY, JSON.stringify(list.slice(-50))); } catch (_) { /* its rights run out by time instead */ } }
// A refresh ends what this browser had open: the pages that no longer exist are reported, so their unsent changes are free at once.
async function reportGonePages() {
  const account = changesStore.account;
  for (const page of signingPages()) {
    if (page.id === PAGE || page.account !== account || !globalThis.navigator?.locks?.request) continue;
    await navigator.locks.request(pageLock(page.id), { ifAvailable: true }, async lock => {
      if (!lock) return;
      const answer = await answered(account, '/api/me/signing', 'POST', { action: 'gone', page: page.id });
      if (answer.status !== 200) return;
      adoptChanges(answer.body, answer.tag, account);
      writeSigningPages(signingPages().filter(item => item.id !== page.id));
      announceChanges();
    }).catch(() => {});
  }
}
function notSent(text, more = {}) { return Object.assign(new Error(text), { broadcasted: false, retryable: true, stagedRefused: true, ...more }); }

/* * The right to put these staged changes into ONE transaction. Throws when anybody else may be signing one of them: then the wallet stays closed.
 * `reviewed`: what the changes said when `operations` were built from them (see `reviewed`).
 * `final: false`: the changes stay staged after this transaction (an upgrade plan goes on after its combine). `stays`: only these do; this transaction
 * is the first step of a card move, and the next step may be asked for before this one is proven. */
export async function askRight(account, { ids, stays = [], final = true, reviewed: review }, operations, wallet) {
  const name = low(account), wanted = [...new Set([...(ids || []), ...stays])], firstStep = id => stays.includes(id) && !ids?.includes(id);
  if (!wanted.length) throw notSent('These staged changes could not be found. Open Changes again. Nothing was sent.');
  const blocked = stagingBlocked(name);
  if (blocked) throw notSent(blocked === 'away' ? AWAY_SIGN_TEXT : blocked === 'loading' ? 'Your staged changes are still loading. Nothing was sent.' : 'Log in to sign. Nothing was sent.');
  if (wanted.some(id => [...rights.values()].some(right => right.items.some(item => item.id === id && !item.stays)))) throw notSent('Ceres is still checking the last signature of this change. Nothing was sent.', { stagedCode: 'signing' });
  if (!await savedNow(wanted)) throw notSent('Nothing was sent. This change is not saved on Atlas yet.');
  const items = wanted.map(id => ({ id, version: changesStore.server.get(id)?.version, ...(firstStep(id) ? { stays: true } : {}) }));
  if (items.some(item => !item.version)) throw notSent(`${REFUSED_TEXT.removed} Nothing was sent.`);
  if (wanted.some(id => !review?.[id] || review[id] !== meaning(changesStore.server.get(id)))) throw notSent(SIGN_TEXT.stale, { stagedCode: 'stale' });
  const right = { id: randomId(), account: name, items, page: PAGE, wallet, operations: canonical(operations) };
  writeSigningPages([...signingPages().filter(item => item.id !== PAGE), { id: PAGE, account: name }]);
  let answer;
  try { answer = await answered(name, '/api/me/signing', 'POST', { action: 'ask', right: right.id, page: PAGE, wallet, items, final, operations }); }
  catch (_) {
    endRight(right, 'not_sent');   // it may have been given; the answer was lost
    if (changesStore.account !== name) throw notSent('Log in to sign. Nothing was sent.');
    changesStore.away = true; announceChanges();
    throw notSent(AWAY_SIGN_TEXT);
  }
  if (answer.status !== 200) {
    if (answer.body?.current) { adoptChanges(answer.body.current, answer.tag, name); announceChanges(); }
    if (answer.status === 401) { endRight(right, 'not_sent'); recheckLogin(); throw notSent('Log in to sign. Nothing was sent.'); }
    const code = answer.body?.code;
    throw notSent(SIGN_TEXT[code] || REFUSED_TEXT[code] || `Nothing was sent. ${answer.body?.detail || 'Atlas refused it.'}`, { stagedCode: code || null });
  }
  if (changesStore.account !== name) { endRight(right, 'not_sent'); throw notSent('Log in to sign. Nothing was sent.'); }   // the login ended or changed while the production server answered
  adoptChanges(answer.body, answer.tag, name);
  rights.set(right.id, right);
  right.beat = setInterval(() => {
    if (!hasLogin(name)) return;
    atlasRequest(name, '/api/me/signing', 'POST', { action: 'beat', right: right.id, page: PAGE }, 10000).catch(() => {});
  }, BEAT_MS);
  announceChanges();
  return right;
}
/* * The outcome is proven: 'placed' (on Hive and accepted), 'refused' (on Hive, the game said no) or 'not_sent'. Told until the production server has heard it.
 * 'left' is no outcome: the phone may still approve, and the production server finds out on Hive. the production server also keeps a `not_sent` that was already allowed to leave. */
export async function endRight(right, outcome, txId = null) {
  if (right.outcome === 'placed' || right.outcome === outcome) return;
  right.outcome = outcome;
  const body = { action: outcome === 'left' ? 'leave' : 'finish', right: right.id, page: right.page, outcome, ...(/^[0-9a-f]{40}$/.test(txId || '') ? { tx_id: txId } : {}) };
  const delays = [0, 1000, 3000, 10000, 30000, 60000, 60000, 60000];
  while (delays.length) {
    const delay = delays.shift();
    if (delay) await wait(delay);
    if (right.outcome !== outcome) return;   // a later proof won
    try {
      const answer = await atlasRequest(right.account, '/api/me/signing', 'POST', body, 10000);
      if (answer.status === 401) {   // the login ended while the wallet was open: the production server hears the outcome after the next one
        await recheckLogin();
        if (hasLogin(right.account)) { continue; }
        await loadedAgain(right.account);
        delays.unshift(0);
        continue;
      }
      if (answer.status === 200) adoptChanges(answer.body, answer.tag, right.account);
      break;
    } catch (_) { /* again */ }
  }
  clearInterval(right.beat);
  rights.delete(right.id);
  lookIfUnclear(right.account);
  for (const { id, version } of right.items) {
    const saved = changesStore.server.get(id), entry = changesStore.queue.get(id);
    // Taken off the page because it was signed. It was not sent after all, so it stays staged.
    if (entry?.early && outcome !== 'placed') { changesStore.queue.delete(id); entry.settle(true); continue; }
    if (entry?.base === 'after' && !changesStore.flight?.has(id)) follow(id, saved?.version === version ? saved.data : null);
  }
  announceChanges();
  flush();
}
/* * For a flow that reads the game's answer itself, outside the shared confirmer (card moves, an upgrade plan's combine). Call it BEFORE the change is taken off
 * the page, so that an accepted part of a refused transaction is removed on the production server too. */
export function settleRight(operations, outcome, txId = null) {
  const said = canonical(operations), right = [...rights.values()].find(item => item.operations === said);
  if (right) endRight(right, outcome, txId);
}
/* * Right before a signed transaction leaves for Hive. 'ok': send it. 'refused': it must never be sent. 'away': ask again later. */
export async function maySend(account, right, txId, expires) {
  try {
    const answer = await answered(low(account), '/api/me/signing', 'POST', { action: 'send', right: right.id, page: right.page, tx_id: txId, expires });
    if (answer.status === 200) return 'ok';
    return answer.status === 409 || answer.status === 422 ? 'refused' : 'away';
  } catch (_) { return 'away'; }
}

// Keeping up
export function startChanges() {
  if (readTimer) return;
  // What still waits for its turn is sent as the page goes. A browser lets a request outlive its page only while all of them together stay small (64 KB)
  // and a save already on its way may use up to 30,000 characters of that. It goes once more (the same step ids)
  // a larger one ends with the page, and nobody would send the rest again if one step of it is refused.
  window.addEventListener('pagehide', () => {
    const stepsOf = map => [...(map?.values() || [])].filter(entry => typeof entry.base === 'number').map(stepOf);
    const onItsWay = stepsOf(changesStore.flight), waiting = stepsOf(changesStore.queue);
    const pick = list => {
      let size = 0;
      return list.filter((step, index) => {
        const length = new TextEncoder().encode(JSON.stringify(step)).length;
        if (index >= 500 || size + length > LAST_SAVE_BYTES) return false;
        size += length;
        return true;
      });
    };
    let all = [...onItsWay, ...waiting], steps = pick(all);
    if (steps.length < all.length && changesStore.outlives) { all = waiting; steps = pick(all); }
    // Not everything can go (too large, or an edit that still waits for the save before it): a saved card or deposit keeps its place, or it could lose
    // that without getting the new one.
    const heldBack = [...changesStore.queue.values()].some(entry => typeof entry.base !== 'number' && ['m', 'p'].includes(entry.id[0]));
    if (heldBack || steps.length < all.length) steps = pick(all.filter(step => !(['m', 'p'].includes(step.id[0]) && step.version > 0)));
    if (steps.length && hasLogin(changesStore.account)) atlasRequest(changesStore.account, '/api/me/changes', 'PATCH', { ops: steps, leaving: true }, SAVE_LIMIT_MS, true).catch(() => {});
  });
  warnBeforeLeaving();
  const read = () => readChanges();
  readTimer = setInterval(() => { if (!document.hidden && changesStore.account) read(); }, READ_EVERY_MS);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) read(); });
  window.addEventListener('focus', read);
  window.addEventListener('online', read);
  window.addEventListener('ceres:login-changed', () => { openChangesAccount(); read().then(reportGonePages); });
  loginChecked.then(read).then(reportGonePages);
}
