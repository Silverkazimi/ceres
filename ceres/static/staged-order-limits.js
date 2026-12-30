// Staged work orders share one queue and one stock. Each order alone may look possible while all of them together are not
// (maintainer, 2026-12-28). This file counts them together, in the order in which they are signed. No imports, no page access.
const needKey = (region, item) => `${item.source === 'wallet' ? 'wallet' : region}|${item.symbol}`;

// `sent`: signed, no answer yet. It takes its slot and resources first and is never blocked.
// orders: [{ id, sent, deed, region, used, limit, needs: [{ symbol, source, required, available }], checkedAt }]
// Answers { blocked: Map(id -> { reason: 'slot'|'short', ... }), totals: [{ region, symbol, source, required, available }] }.
export function allotStagedOrders(orders) {
  const newest = (current, value, at) => (value == null || current && current.at > at ? current : { value, at });
  const stock = new Map(), slots = new Map(), totals = new Map(), taken = new Map();
  for (const order of orders) {
    const at = order.checkedAt || 0;
    if (Number.isInteger(order.limit) && Number.isInteger(order.used)) {
      slots.set(order.deed, newest(slots.get(order.deed), { used: order.used, limit: order.limit }, at));
    }
    for (const item of order.sent ? [] : order.needs || []) {
      const key = needKey(order.region, item);
      stock.set(key, newest(stock.get(key), item.available, at));
      const total = totals.get(key) || { region: item.source === 'wallet' ? null : order.region, symbol: item.symbol, source: item.source, required: 0 };
      total.required += item.required;
      totals.set(key, total);
    }
  }
  const left = new Map([...stock].map(([key, entry]) => [key, entry?.value]));
  const blocked = new Map();
  for (const order of orders) {
    if (order.sent) {
      taken.set(order.deed, (taken.get(order.deed) || 0) + 1);
      for (const item of order.needs || []) {
        const key = needKey(order.region, item);
        if (left.get(key) != null) left.set(key, left.get(key) - item.required);
      }
      continue;
    }
    const slot = slots.get(order.deed)?.value;
    const before = taken.get(order.deed) || 0;
    if (slot && slot.used + before >= slot.limit) {
      blocked.set(order.id, { reason: 'slot', ...slot, before });
      continue;
    }
    const needs = (order.needs || []).map(item => ({ ...item, left: left.get(needKey(order.region, item)) }));
    if (needs.some(item => item.left != null && item.left < item.required - 1e-8)) {
      blocked.set(order.id, { reason: 'short', needs });
      continue;
    }
    taken.set(order.deed, before + 1);
    for (const item of needs) if (item.left != null) left.set(needKey(order.region, item), item.left - item.required);
  }
  return { blocked, totals: [...totals].map(([key, total]) => ({ ...total, available: stock.get(key)?.value ?? null })) };
}
