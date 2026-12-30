// The run of signatures started in Changes: which transactions, in which order, and where each one stands. Display state
// only: it lives in this page, no signing step reads it, and a refresh drops it. changes-run.js draws it.
import { BOARD } from './board.js';

let run = null;
const redraw = () => window.dispatchEvent(new CustomEvent('ceres:order-plans-changed'));

export const changesRun = () => (run && run.account === BOARD?.player ? run : null);
export const hasChangesRun = () => Boolean(changesRun()?.items.length);
export const changesRunBusy = () => Boolean(changesRun()?.busy);

// Returns the run to the caller that owns it, or null. The maintainer ends exactly this run, also when another player is shown by then.
export function beginChangesRun(account) {
  if (!account || run?.busy) return null;
  run = { account, busy: true, items: [], activeId: null, shownId: null };
  return run;
}

// `order` is an array of numbers: cards 0, combines 1, buildings 2, worksites 3, deed locks 4. The same id again refreshes its facts.
export function addChangesItem(item) {
  if (!run?.busy) return null;
  const known = run.items.find(entry => entry.id === item.id);
  if (known) Object.assign(known, item);
  else {
    run.items.push({ state: 'waiting', text: '', since: null, ...item });
    const compare = (a, b) => { for (let i = 0; i < Math.max(a.length, b.length); i += 1) { const diff = (a[i] || 0) - (b[i] || 0); if (diff) return diff; } return 0; };
    run.items.sort((a, b) => compare(a.order, b.order));
  }
  redraw();
  return item.id;
}

export function dropChangesItem(id) {
  if (!run?.busy) return;
  run.items = run.items.filter(item => item.id !== id || item.state !== 'waiting');
  redraw();
}

// state: waiting, checking, wallet, sent, confirmed, failed or unknown. A verdict that comes after the run still lands here.
export function stepChangesItem(id, state, text = '', extra = {}) {
  const item = run?.items.find(entry => entry.id === id);
  // A verdict about another transaction (an earlier run on the same plot) is not about this row.
  if (item && extra.txId && (item.txId ? item.txId !== extra.txId : item.state === 'waiting')) return;
  if (!item || ['confirmed', 'failed'].includes(item.state) && ['sent', 'unknown'].includes(state)) return;
  Object.assign(item, { state, text }, state === 'wallet' && item.state !== 'wallet' ? { since: Date.now() } : {}, extra);
  if (run.busy && ['checking', 'wallet', 'sent'].includes(state)) run.activeId = id;
  redraw();
  if (run.busy) requestAnimationFrame(() => document.querySelector('[data-order-run] .sr-list [data-current]')?.scrollIntoView({ block: 'nearest' }));
}

// A verdict that is read later, outside the signing function. It counts only for the transaction this row has sent: an older one on the
// same plot may still be open while the next is being approved.
export function verdictChangesItem(id, state, text, txId) {
  const item = run?.items.find(entry => entry.id === id);
  if (item && (item.txId ? !txId || item.txId === txId : ['sent', 'unknown'].includes(item.state))) stepChangesItem(id, state, text, txId ? { txId } : {});
}

// Nothing was asked for: no result to show, the plan comes back with its reasons.
export function endChangesRun(own) {
  if (!own?.busy) return;
  own.busy = false;
  if (own.items.every(item => ['waiting', 'checking'].includes(item.state))) { if (run === own) run = null; } else for (const item of own.items) if (item.state === 'checking' || item.state === 'wallet') { item.state = 'failed'; item.text ||= 'The signature did not finish.'; }
  redraw();
}

// The first row of a group that is still waiting takes a reason that came up before its signature.
export function failWaitingItem(prefix, text) {
  const item = run?.busy && run.items.find(entry => entry.id.startsWith(prefix) && entry.state === 'waiting');
  if (item) stepChangesItem(item.id, 'failed', text);
}

export function showChangesItem(id) { if (run && !run.busy) { run.shownId = id; redraw(); } }
export function forgetChangesRun() { if (run && !run.busy) run = null; }
