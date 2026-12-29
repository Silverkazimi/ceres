import { playerQueryAppend } from './board.js';

const queues = new Map();
const TTL_MS = 60_000;

function queueUrl(deedUid, wholePlot) {
  const suffix = wholePlot ? '?whole_plot=true' : '';
  return playerQueryAppend(`/api/plots/${encodeURIComponent(deedUid)}/work-orders${suffix}`);
}

export function workOrderQueue(deedUid, { wholePlot = false } = {}) {
  return queues.get(queueUrl(deedUid, wholePlot))?.orders ?? null;
}

export function workOrderQueueNeedsRead(deedUid, { wholePlot = false } = {}) {
  const entry = queues.get(queueUrl(deedUid, wholePlot));
  return !entry?.pending && !(entry?.expires > Date.now());
}

export function refreshWorkOrderQueue(deedUid, { force = false, wholePlot = false } = {}) {
  const url = queueUrl(deedUid, wholePlot);
  const previous = queues.get(url);
  if (previous?.pending && !force) return previous.pending;
  if (!force && previous?.expires > Date.now()) return Promise.resolve(previous.orders);
  const entry = { orders: previous?.orders ?? null };
  queues.set(url, entry);
  entry.pending = fetch(url, { cache: 'no-store' }).then(async response => {
    if (!response.ok) throw new Error('Work order queue unavailable');
    const data = await response.json();
    if (!Array.isArray(data.orders)) throw new Error('Work order queue unavailable');
    entry.orders = data.orders;
    return entry.orders;
  }).finally(() => {
    entry.pending = null;
    entry.expires = Date.now() + TTL_MS;
  });
  return entry.pending;
}

// Opening a building's orders starts empty: a queue read earlier is never shown there.
export function forgetWorkOrderQueue(deedUid) {
  for (const wholePlot of [true, false]) queues.delete(queueUrl(deedUid, wholePlot));
}

export function invalidateWorkOrderQueues() {
  queues.clear();
  document.querySelectorAll('[data-work-order-bar]').forEach(bar => delete bar.dataset.nextQueueRead);
}

export function workOrderProgress(order, now) {
  if (order.status === 1) return 100;
  if (order.status === 3) return 0;
  const start = Date.parse(order.start_date);
  const end = Date.parse(order.end_date);
  if (order.status !== 2 || !Number.isFinite(start) || !Number.isFinite(end) || end <= start) return null;
  return Math.min(100, Math.max(0, 100 * (now - start) / (end - start)));
}
