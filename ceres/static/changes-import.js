// Staged changes that this browser still holds from before they moved to the production server (28 Dec 2026). Each old record is sent exactly as it was stored; the production server
// keeps it as an archive first, then adds what is still staged. Only then it leaves this browser. Sent twice, it adds nothing.
import { canonical, changesReady, importRecord, onChanges } from './changes-store.js';
import { stageToast } from './staging.js';

const SYNCED = account => `ceres:staged-synced:v1:${account}`;
// The old sync's own mark: everything in the record had reached the production server. What is missing there now was signed or removed elsewhere since.
export function oldSyncDigest(store) {
  const text = canonical({ plans: store?.plans || {}, worksites: store?.worksites || {}, chains: store?.chains || {}, removed: store?.removed || {} });
  let hash = 0x811c9dc5;
  for (let index = 0; index < text.length; index++) { hash ^= text.charCodeAt(index); hash = Math.imul(hash, 0x01000193) >>> 0; }
  return `${text.length}:${hash.toString(16)}`;
}
export function oldRecords(account, storage = localStorage) {
  const names = Array.from({ length: Number(storage.length) || 0 }, (_, index) => storage.key(index)).filter(Boolean);
  const exact = { [`ceres:stage-plan:v1:${account}`]: 'stage-plan', [`ceres.order-plans.v1:${account}`]: 'order-plans', [`ceres:plot-lock-plan:v1:${account}`]: 'plot-lock',
    [`ceres:planned-restake:v1:${account}`]: 'planned-restake', [`ceres:stage-plan-unrestored:v1:${account}`]: 'archive' };
  const pool = `ceres:wallet-lp-plan:v1:${account}:`;
  return names.map(key => ({ key, name: exact[key] || (key.startsWith(pool) ? `pool:${key.slice(pool.length)}` : '')
    || ([`ceres:stage-plan:v1:${account}:corrupt:`, `ceres:plot-lock-plan:v1:${account}:corrupt:`].some(start => key.startsWith(start)) ? 'archive' : '') })).filter(item => item.name);
}

/* * How many old changes this browser still holds for a player who is not logged in: they can only move after the login. */
export function oldChangesWaiting(account) {
  const size = value => (value && typeof value === 'object' ? Object.keys(value).length : 0);
  try {
    return oldRecords(String(account || '').toLowerCase()).filter(({ name }) => name !== 'archive').reduce((sum, { key, name }) => {
      let store = null;
      try { store = JSON.parse(localStorage.getItem(key)); } catch (_) { return sum + 1; }
      if (name === 'stage-plan') return sum + size(store?.plans) + size(store?.worksites) + Object.values(store?.chains || {}).filter(plan => !['done', 'cancelled'].includes(plan?.state)).length;
      if (name === 'order-plans') return sum + size(store?.goals) + size((Array.isArray(store?.drafts) ? store.drafts : []).filter(item => !item?.submission?.txId));
      return sum + (name.startsWith('pool:') ? 1 : size(store));
    }, 0);
  } catch (_) { return 0; }   // blocked storage
}

const count = (n, one, many) => `${n} staged change${n === 1 ? '' : 's'} from this browser ${n === 1 ? one : many}`;
const RETRY_MS = 60000;
let toldLeft = '';
const running = new Set();
export async function moveOldRecords(account) {
  if (!account || running.has(account) || !changesReady(account)) return null;
  const records = oldRecords(account);
  if (!records.length) return null;
  running.add(account);
  const total = { added: 0, double: 0, unreadable: 0 };
  let left = 0;
  try {
    for (const { key, name } of records) {
      const raw = localStorage.getItem(key);
      if (raw === null) continue;
      let store = null;
      try { store = JSON.parse(raw); } catch (_) { /* archived as it is */ }
      let synced = false;
      try { synced = name === 'stage-plan' && localStorage.getItem(SYNCED(account)) === oldSyncDigest(store); } catch (_) { /* not known: every change is offered */ }
      const report = await importRecord(account, name, raw, synced);
      if (!report) {   // the production server does not have it: it stays here and is tried again
        left += 1;
        if (report === null) break;   // not reached: the others would wait for nothing
        continue;
      }
      for (const field of Object.keys(total)) total[field] += report[field] || 0;
      if (name === 'order-plans' && store?.last && localStorage.getItem(`ceres:order-last:v1:${account}`) === null) localStorage.setItem(`ceres:order-last:v1:${account}`, JSON.stringify(store.last));
      if (localStorage.getItem(key) === raw) localStorage.removeItem(key);
    }
    if (!left) localStorage.removeItem(SYNCED(account));
  } catch (_) { return null; } finally { running.delete(account); }
  const said = [];
  if (total.added) said.push(`${count(total.added, 'is', 'are')} in your account now.${total.double ? ' Some orders were also staged on another device: open Changes and choose.' : ''}`);
  if (total.unreadable) said.push(`${count(total.unreadable, 'could not be read. Stage it again.', 'could not be read. Stage them again.')}`);
  if (left && toldLeft !== account) { toldLeft = account; said.push('Some staged changes are still only in this browser. Ceres keeps trying to move them to your account.'); }
  if (said.length) stageToast(said.join(' '), Boolean(total.unreadable || left));
  return { ...total, left };
}
let done = '';
export function mountOldRecords(account) {
  const move = () => { const name = account(); if (name && name !== done && changesReady(name)) { done = name; moveOldRecords(name).then(result => { if (result?.left) setTimeout(() => { if (done === name) done = ''; move(); }, RETRY_MS); }); } };
  onChanges(move);
  move();
}
