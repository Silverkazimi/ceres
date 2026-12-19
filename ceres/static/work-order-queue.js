import { playerQueryAppend } from './board.js';

const queues = new Map();
const TTL_MS = 60_000;

function queueUrl(deedUid) {
  return playerQueryAppend(`/api/plots/${encodeURIComponent(deedUid)}/work-orders`);
}

export function workOrderQueue(deedUid) {
  return queues.get(queueUrl(deedUid))?.orders ?? null;
}

export function refreshWorkOrderQueue(deedUid, { force = false } = {}) {
  const url = queueUrl(deedUid);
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

export function workOrderProgress(order, now) {
  if (order.status === 1) return 100;
  if (order.status === 3) return 0;
  const start = Date.parse(order.start_date);
  const end = Date.parse(order.end_date);
  if (order.status !== 2 || !Number.isFinite(start) || !Number.isFinite(end) || end <= start) return null;
  return Math.min(100, Math.max(0, 100 * (now - start) / (end - start)));
}
