// Owner ruling 2026-12-28: "a refresh must cancel 100% of all transactions hanging and fully ignore them".
// This is the FIRST import of every page entry (app.js, card-browser.js), so it runs before any module can read an
// unresolved transaction back from storage. It is the only place that decides what survives a page load. A new store that
// keeps a sent or signing transaction MUST be added here (tests/ceres/test_refresh_reset.py lists the stores).
// What Hive already accepted cannot be called back; Ceres only stops waiting for it. The board and queues show the truth.
const REMOVE = ['ceres:confirm:v1', 'ceres:confirm:review:', 'ceres:confirm:action-match:', 'ceres:broadcast-claims:v1:',
  'ceres:pending-custom-ops:v1:', 'ceres:in-flight:v1:', 'ceres:market-buy:v1:', 'ceres:market-buy-watch:v1:',
  'ceres:wallet-lp-watch:v1:', 'ceres:regional-dec:pending:'];
const QUEUE_DONE = ['included', 'rejected', 'expired', 'cancelled', 'blocked'];
const INTENT = 'ceres:wallet-lp-intent:v1:', PARKED = 'ceres:wallet-lp-parked:v1:';
const BEAT = 'ceres:tab-beat:', BEAT_MS = 5000, BEAT_LIVE_MS = 90000;   // hidden tabs may run timers once a minute

const list = value => (Array.isArray(value) ? value : []);

const REWRITE = {
  // A confirmation still open, or ended without proof and watched, is dropped; finished results stay.
  'ceres:confirm:v2:': row => (row?.state === 'pending' || row?.state === 'never-sent' ? null : row),
  'ceres:signed-queue:v1:': rows => list(rows).map(row => (QUEUE_DONE.includes(row?.state) ? row
    : { ...row, state: 'cancelled', signedTransaction: null, updatedAt: new Date().toISOString(), message: 'Cleared by a page refresh.' })),
  // An order with a transaction id was sent and leaves Changes. One without an id is a normal staged order again.
  'ceres.order-plans.v1:': (saved, { cleared }) => {
    if (!saved || !Array.isArray(saved.drafts)) return saved;
    const drafts = [];
    for (const draft of saved.drafts) {
      if (!draft?.submission) { drafts.push(draft); continue; }
      const { submission, ...rest } = draft;
      cleared.push({ label: draft.label || 'Work order', sent: Boolean(submission.txId) });
      if (!submission.txId) drafts.push({ ...rest, unanswered: true });
    }
    return { ...saved, drafts };
  },
  'ceres:plot-lock-plan:v1:': plans => (Array.isArray(plans) ? plans.map(plan => {
    if (!plan?.txId && !plan?.operations) return plan;
    const { txId, signedAt, actionId, accepted, notFound, operations, ...rest } = plan;
    return rest;
  }) : plans),
  'ceres:stage-plan:v1:': saved => {
    if (!saved || typeof saved !== 'object') return saved;
    const now = new Date().toISOString();
    for (const build of Object.values(saved.worksites || {})) {
      if (!build?.pendingOperations && !build?.txId) continue;
      for (const field of ['txId', 'confirmed', 'pendingAccount', 'pendingOperations']) delete build[field];
      build.attemptUpdatedAt = now;   // newer than the copy another device saved
    }
    for (const plan of Object.values(saved.chains || {})) {
      if (plan?.state !== 'combine_signed') continue;
      Object.assign(plan, { state: 'ready', cleared_combine_nonce: plan.combine?.nonce || null, combine: null, updated_at: now });
      delete plan.problem;
    }
    return saved;
  },
};

function keysOf(store) {
  return Array.from({ length: Number(store.length) || 0 }, (_, index) => store.key(index)).filter(Boolean);
}

export function resetHangingTransactions(store, cleared = []) {
  for (const name of keysOf(store)) {
    try {
      if (REMOVE.some(prefix => name.startsWith(prefix))) { store.removeItem(name); continue; }
      if (name.startsWith(INTENT)) {
        // A pool sale already paid its SPS to the pool: it is kept aside, where it blocks nothing.
        const { receipt } = JSON.parse(store.getItem(name)) || {};
        if (receipt?.tx_id && ['swap_sell', 'remove', 'add'].includes(receipt.kind)) {
          const parkedName = PARKED + name.slice(INTENT.length);
          const parked = list(JSON.parse(store.getItem(parkedName) || '[]')).filter(item => item?.receipt?.tx_id !== receipt.tx_id);
          store.setItem(parkedName, JSON.stringify([...parked, { receipt, at: Date.now() }].slice(-5)));
        }
        store.removeItem(name);
        continue;
      }
      const prefix = Object.keys(REWRITE).find(value => name.startsWith(value));
      if (!prefix || name.includes(':corrupt:')) continue;
      const before = store.getItem(name);
      const next = REWRITE[prefix](JSON.parse(before), { cleared });
      const after = next === null ? null : JSON.stringify(next);
      if (after === null) store.removeItem(name);
      else if (after !== before) store.setItem(name, after);
    } catch (_) { /* an unreadable record belongs to the module that owns it */ }
  }
  return cleared;
}

export const CLEARED_ORDERS = [];

function anotherTabIsOpen(store, now = Date.now()) {
  let open = false;
  for (const name of keysOf(store)) {
    if (!name.startsWith(BEAT)) continue;
    if (now - Number(store.getItem(name)) < BEAT_LIVE_MS) open = true;
    else store.removeItem(name);
  }
  return open;
}

(() => {
  let store;
  try { store = globalThis.localStorage; } catch (_) { return; }
  if (!store || !globalThis.window?.addEventListener) return;
  try {
    // A refresh always clears. Opening a second tab does not disturb one that may be signing right now.
    const refreshed = globalThis.performance?.getEntriesByType?.('navigation')?.[0]?.type === 'reload';
    if (refreshed || !anotherTabIsOpen(store)) {
      resetHangingTransactions(store, CLEARED_ORDERS);
      if (globalThis.sessionStorage) resetHangingTransactions(globalThis.sessionStorage);
      // The server links a repeated review to its earlier transaction by this key; a new epoch starts without that link.
      try { store.setItem('ceres:review-epoch', `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`); } catch (_) { /* storage full */ }
    }
    const beatName = BEAT + Math.random().toString(36).slice(2);
    const beat = () => { try { store.setItem(beatName, String(Date.now())); } catch (_) { /* storage full */ } };
    beat();
    setInterval(beat, BEAT_MS);
    window.addEventListener('pageshow', beat);
    window.addEventListener('pagehide', () => { try { store.removeItem(beatName); } catch (_) { /* gone with the page */ } });
  } catch (_) { /* storage blocked: nothing was kept either */ }
})();
