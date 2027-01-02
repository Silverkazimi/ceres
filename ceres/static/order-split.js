// Divides one wanted amount over several buildings. No DOM and no requests: every rule here is tested offline.
// A plan is found for a moment T: every building gets what it can finish by T, the cheapest buildings first. The smallest T
// that still delivers everything is the fastest plan. A later T leaves work to the cheaper buildings only, so the same search
// also finds the cheapest plan and the best one between them.
import { orderYield } from './order-cost.js';

const HOUR = 3.6e6;
const EPS = 1e-9;
const CHEAPEST_SLACK = 1.001;  // buildings that cost the same to a thousandth share the work in the cheapest plan too
export const BEST_SLACK = 1.05;       // the best plan is the fastest one that costs at most 5% more than the cheapest
const WORTH_AN_ORDER = .03;    // in the best plan one order less is better than finishing 3% sooner

const sizeOf = blueprint => blueprint ? .01 : 1;
const grossOf = (steps, size) => Math.round(steps * size * 1000) / 1000;

/* * One building as the search needs it, or null when its terms are incomplete. `row` is a row of the game's building list. */
export function splitCandidate(row, { now, dest, blueprint = false, prices = {}, minHours = 0, own = false }) {
  const start = Date.parse(row.start);
  const costs = (row.unit_costs || []).filter(item => item.qty > 0);
  if (!(row.unit_hours > 0) || !Number.isFinite(start) || !costs.length || row.queued == null || row.queue_size == null
    || [row.min_items, row.max_items, row.max_hours].some(value => value == null)) return null;
  const size = sizeOf(blueprint);
  const rentInt = own ? 0 : row.rent_int;
  const deliverTo = blueprint || dest == null ? null : dest || row.region;
  const transported = deliverTo != null && String(deliverTo) !== String(row.region);
  const sample = orderYield(1000, { blueprint, rentInt, transported });
  if (!sample) return null;
  const known = { ...prices, DEC: 1 };
  const needs = new Map();
  for (const { type, symbol, qty } of costs) { const key = `${type === 'PB' ? 'wallet' : 'region'}|${symbol}`; needs.set(key, (needs.get(key) || 0) + qty); }
  return { id: String(row.plot_id), row, own, rentInt, transported, dest: deliverTo, size, blueprint,
    start: Math.max(now, start), unit: row.unit_hours * HOUR, needs: [...needs], factor: sample.net / 1000,
    price: costs.every(({ symbol }) => known[symbol] > 0) ? costs.reduce((sum, { symbol, qty }) => sum + qty * known[symbol], 0) : null,
    slots: Math.max(0, row.queue_size - row.queued),
    // The maintainer's limits hold for one order. `least` also keeps an order from being tiny, `floor` is the maintainer's limit alone.
    floor: Math.ceil(Math.max(1, row.min_items) / size - EPS), least: Math.ceil(Math.max(1, row.min_items, minHours / row.unit_hours) / size - EPS),
    most: Math.floor(Math.min(100000, row.max_items, row.max_hours / row.unit_hours) / size + EPS) };
}

function stockLedger(stock, wallet) {
  const left = new Map();
  for (const [region, row] of Object.entries(stock || {})) for (const [symbol, held] of Object.entries(row || {})) left.set(`${region}|${symbol}`, Number(held) || 0);
  for (const [symbol, held] of Object.entries(wallet || {})) left.set(`wallet|${symbol}`, Number(held) || 0);
  const key = (need, region) => need.startsWith('wallet|') ? need : `${region}|${need.slice(7)}`;
  return {
    covers: ({ needs, size }, region) => Math.max(0, Math.min(...needs.map(([need, qty]) => Math.floor((left.get(key(need, region)) || 0) / (qty * size) + EPS)))),
    take: ({ needs, size }, region, steps) => { for (const [need, qty] of needs) { const name = key(need, region); left.set(name, (left.get(name) || 0) - qty * size * steps); } },
  };
}

function yieldOf(candidate, steps) {
  return orderYield(grossOf(steps, candidate.size), { blueprint: candidate.blueprint, rentInt: candidate.rentInt, transported: candidate.transported });
}
const amountOf = (candidate, steps, net) => net ? yieldOf(candidate, steps)?.net ?? 0 : grossOf(steps, candidate.size);
// The smallest order of this building that brings `amount`.
function stepsFor(candidate, amount, net) {
  const rate = candidate.size * (net ? candidate.factor : 1);
  let steps = Math.max(1, Math.ceil(amount / rate - 1e-6));
  while (steps * candidate.size < 100000 && amountOf(candidate, steps, net) < amount - 1e-7) steps += 1; // every share is rounded up, so a last one can miss
  return steps;
}

// Fills the buildings in the given order with what each can finish by `until`.
function fill(candidates, { amount, net, until, stock, wallet, regions }) {
  const ledger = stockLedger(stock, wallet);
  const orders = [];
  let left = amount;
  for (const candidate of candidates) {
    let free = candidate.start;
    for (let slot = 0; slot < candidate.slots && left > 1e-7; slot += 1) {
      // The first region is the one the player chose. Another one only steps in where it allows a larger order.
      const wanted = stepsFor(candidate, left, net);
      const time = until === Infinity ? Infinity : Math.floor((until - free) / candidate.unit / candidate.size + 1e-6);
      const room = Math.min(candidate.most, time);
      let source = null, cover = 0;
      for (const region of regions) { const covered = ledger.covers(candidate, region); if (covered > cover && (source === null || cover < Math.min(wanted, room))) { source = region; cover = covered; } }
      const top = Math.min(room, cover);
      // An amount that is itself below the smallest size is one order; the maintainer's own minimum always holds.
      const least = Math.max(candidate.floor, Math.min(candidate.least, stepsFor(candidate, amount, net)));
      let steps = Math.min(wanted, top);
      if (steps < least) {
        if (top < least) break;
        steps = least;
        let spare = amountOf(candidate, steps, net) - left;
        // The order grew to the smallest size, so the earlier ones give that much back.
        for (const earlier of orders.toReversed()) {
          const back = Math.min(earlier.steps - earlier.least, Math.floor(spare / (earlier.candidate.size * (net ? earlier.candidate.factor : 1)) + EPS));
          if (back <= 0) continue;
          const before = amountOf(earlier.candidate, earlier.steps, net);
          ledger.take(earlier.candidate, earlier.source, -back);
          earlier.steps -= back;
          const freed = before - amountOf(earlier.candidate, earlier.steps, net);
          spare -= freed; left += freed;
        }
      }
      ledger.take(candidate, source, steps);
      orders.push({ candidate, source, steps, least });
      left -= amountOf(candidate, steps, net);
      free += steps * candidate.size * candidate.unit;
    }
    if (left <= 1e-7) break;
  }
  return { orders, left: Math.max(0, left) };
}

function summary(orders, now, priced) {
  const ends = new Map();
  const rows = orders.map(({ candidate, source, steps }) => {
    const gross = grossOf(steps, candidate.size);
    const begin = ends.get(candidate.id) ?? candidate.start;
    const finish = begin + gross * candidate.unit;
    ends.set(candidate.id, finish);
    return { plotId: candidate.id, own: candidate.own, row: candidate.row, source, dest: candidate.dest, gross, amount: yieldOf(candidate, steps), rentInt: candidate.rentInt, begin, finish,
      cost: priced ? gross * candidate.price : null, needs: candidate.needs.map(([key, qty]) => ({ wallet: key.startsWith('wallet|'), symbol: key.slice(key.indexOf('|') + 1), qty: qty * gross })) };
  });
  const sum = pick => rows.reduce((total, row) => total + pick(row), 0);
  const net = sum(row => row.amount.net), gross = sum(row => row.gross);
  return { orders: rows, net, gross, finish: Math.max(now, ...rows.map(row => row.finish)), cost: priced ? sum(row => row.cost) : null,
    // What one delivered item costs. Without prices only the share lost to fees can be compared.
    each: (priced ? sum(row => row.cost) : gross) / net };
}

/* *
 * `target` is { amount, net }: what should arrive, or (net: false) what should be produced.
 * `regions` are the regions the inputs may come from, the chosen one first. A stock that is unknown counts as empty.
 * Answers { fast, best, cheap, single } with equal plans left as they are, or { missing } when it cannot be done: `most` is then
 * the largest amount that can, and `short` names the inputs that run out. */
export function splitPlans(candidates, { target, regions, stock, wallet = {}, now }) {
  const { amount, net } = target;
  const open = candidates.filter(item => item.slots > 0 && item.most >= item.floor && regions.some(region => stockLedger(stock, wallet).covers(item, region) >= item.floor));
  const priced = open.length > 0 && open.every(item => item.price != null);
  const unitPrice = item => (priced ? item.price : 1) / item.factor;
  const speed = item => item.unit / (net ? item.factor : 1);
  const sorted = compare => pool => [...pool].sort((a, b) => compare(a, b) || b.own - a.own || a.id.localeCompare(b.id));
  const byPrice = sorted((a, b) => (Math.abs(unitPrice(a) / unitPrice(b) - 1) < 1e-6 ? 0 : unitPrice(a) - unitPrice(b)) || speed(a) - speed(b));
  // Short materials or a tight moment can need another sequence than the cheapest one.
  const sequences = [byPrice, sorted((a, b) => b.factor - a.factor), sorted((a, b) => speed(a) - speed(b)), sorted((a, b) => a.start - b.start)];
  const plan = (until, pool = open, wanted = amount) => {
    let found = null, least = Infinity;
    for (const sequence of sequences) {
      const result = fill(sequence(pool), { amount: wanted, net, until, stock, wallet, regions });
      if (result.left > 1e-7) { least = Math.min(least, result.left); continue; }
      const total = summary(result.orders, now, priced);
      if (!found || total.each < found.each - EPS) found = total;
    }
    return { found, left: found ? 0 : least };
  };
  // The earliest moment for which `good` holds, given that it holds at `high`.
  const earliest = (low, high, good) => {
    let kept = good(high);   // can miss by a hair: filling up is no exact search, so every caller has a plan to fall back on
    for (let round = 0; round < 45 && high - low > 500; round += 1) {
      const middle = (low + high) / 2, answer = good(middle);
      if (answer) { kept = answer; high = Math.min(middle, answer.finish); } else low = middle;
    }
    return kept;
  };
  const whole = open.length ? plan(Infinity) : { found: null, left: amount };
  if (!whole.found) {
    const most = Math.max(0, amount - (Number.isFinite(whole.left) ? whole.left : amount));
    return { missing: { most: net ? Math.floor(most * 100 + 1e-6) / 100 : Math.floor(most + 1e-6), buildings: open.length, short: shortInputs(candidates, { amount, net, regions, stock, wallet }) } };
  }
  const fastest = pool => { const all = plan(Infinity, pool).found; return all && (earliest(now, all.finish, until => plan(until, pool).found) || all); };
  const fast = fastest(open);
  const within = slack => earliest(Math.min(fast.finish, whole.found.finish) - 1000, whole.found.finish, until => { const { found } = plan(until); return found && found.each <= whole.found.each * slack + EPS ? found : null; }) || whole.found;
  const cheap = within(CHEAPEST_SLACK);
  const best = fewer(within(BEST_SLACK), open, { fastest, now, limit: whole.found.each * BEST_SLACK });
  let single = null;
  for (const item of open) { const one = plan(Infinity, [{ ...item, slots: 1 }]).found; if (one && (!single || one.finish < single.finish)) single = one; }
  return { fast, best, cheap, single, priced };
}

// Leaves out buildings whose order hardly brings the finish forward. Every order is one more approval.
function fewer(start, open, { fastest, now, limit }) {
  const latest = start.finish + (start.finish - now) * WORTH_AN_ORDER;
  let plan = start;
  while (plan.orders.length > 1) {
    const used = new Set(plan.orders.map(order => order.plotId));
    const smallest = plan.orders.reduce((a, b) => (b.amount.net < a.amount.net ? b : a)).plotId;
    const next = fastest(open.filter(item => used.has(item.id) && item.id !== smallest));
    if (!next || next.orders.length >= plan.orders.length || next.finish > latest || next.each > limit + EPS) break;
    plan = next;
  }
  return plan;
}

// The inputs of the whole amount against everything the regions hold. What depends on the building counts when no building's own fits.
function shortInputs(candidates, { amount, net, regions, stock, wallet }) {
  const lists = candidates.map(item => {
    const gross = grossOf(stepsFor(item, amount, net), item.size);
    return item.needs.map(([key, qty]) => {
      const symbol = key.slice(key.indexOf('|') + 1), inWallet = key.startsWith('wallet|');
      const held = inWallet ? Number(wallet[symbol]) || 0 : regions.reduce((sum, region) => sum + (Number(stock?.[region]?.[symbol]) || 0), 0);
      return { symbol, wallet: inWallet, required: qty * gross, held };
    }).filter(item => item.held + 1e-7 < item.required);
  });
  return lists.sort((a, b) => a.length - b.length)[0] || [];
}

/* * What tells one earlier order from another. */
export const repeatKey = order => `${order.plot_id}|${order.symbol}`;

// Why this building cannot take this size now, in the words of the list. '' when it can.
function refusal(candidate, gross, used) {
  if (!candidate) return 'Not offered now';
  if (candidate.slots - used <= 0) return 'Queue full';
  const { min_items: least, max_items: most, max_hours: hours, unit_hours: unit } = candidate.row;
  if (gross < least) return `Below its minimum of ${least} items`;
  if (gross > most) return `Above its maximum of ${most} items`;
  return gross * unit > hours ? `Longer than its limit of ${hours} hours` : '';
}

/* *
 * Places earlier orders again, all out of one stock and into queues that fill up while it goes. `orders` is the server's list,
 * `chosen` the keys the player wants; those are served first, the others show what would be left for them.
 * A building that cannot take its order is replaced when `replace` allows it: by an own one, then by a rental at no higher fee,
 * and never by one that adds a transport fee. The size and the delivery stay as they were, or the order is left out.
 * Answers one row per earlier order: { key, wanted, order, reason, moved, raised }, where `order` is null when it does not fit. */
export function repeatPlan(orders, { chosen = null, replace = true, regions, stock, wallet = {}, prices = {}, account, now, isBlueprint = () => false }) {
  const ledger = stockLedger(stock, wallet);
  const used = new Map(), ends = new Map();
  const place = wanted => {
    const blueprint = isBlueprint(wanted.symbol);
    const row = { key: repeatKey(wanted), wanted, order: null, reason: '', moved: false, raised: false };
    if (!wanted.offers) return { ...row, reason: 'Could not be checked' };
    const dest = wanted.dest ?? regions[0];
    if (wanted.to_region && wanted.dest == null) return { ...row, reason: 'Its delivery is unknown' };
    if (wanted.dest != null && !regions.includes(wanted.dest)) return { ...row, reason: 'You have no land where it was delivered' };
    const candidates = wanted.offers.map(offer => {
      const own = offer.owner === account;
      const candidate = !own && offer.rent_int == null ? null : splitCandidate(offer, { now, dest: blueprint || wanted.dest == null ? null : dest, blueprint, prices, own });
      return candidate && { ...candidate, size: blueprint ? .001 : 1 };   // the exact size again: the game takes blueprints in thousandths
    }).filter(Boolean);
    const finish = item => Math.max(item.start, ends.get(item.id) || 0) + wanted.qty * item.unit;
    const first = candidates.find(item => item.id === String(wanted.plot_id));
    const others = replace ? candidates.filter(item => item !== first && (item.own || item.rentInt <= wanted.rent_int) && (!item.transported || first?.transported))
      .sort((a, b) => b.own - a.own || finish(a) - finish(b)) : [];
    let reason = refusal(first, wanted.qty, used.get(first?.id) || 0);
    for (const item of [first, ...others]) {
      if (!item || refusal(item, wanted.qty, used.get(item.id) || 0)) continue;
      const steps = Math.round(wanted.qty / item.size);
      const source = [dest, ...regions].find(region => ledger.covers(item, region) >= steps);
      if (!source) { reason ||= shortText(item, wanted.qty, regions, stock, wallet); continue; }
      if (grossOf(steps, item.size) !== wanted.qty) return { ...row, reason: 'Its size cannot be repeated' };
      ledger.take(item, source, steps);
      used.set(item.id, (used.get(item.id) || 0) + 1);
      const begin = Math.max(item.start, ends.get(item.id) || 0);
      ends.set(item.id, finish(item));
      const [order] = summary([{ candidate: { ...item, start: begin }, source, steps }], now, item.price != null).orders;
      return { ...row, order: { ...order, symbol: wanted.symbol }, moved: item !== first, instead: item !== first ? reason : '', raised: !item.own && item.rentInt > wanted.rent_int };
    }
    return { ...row, reason };
  };
  const wants = order => !chosen || chosen.has(repeatKey(order));
  const placed = new Map([...orders.filter(wants), ...orders.filter(order => !wants(order))].map(order => [order, place(order)]));
  return orders.map(order => placed.get(order));
}
// The input that stands in the way in the best stocked region.
function shortText(item, gross, regions, stock, wallet) {
  const lacking = regions.map(region => item.needs.filter(([key, qty]) => {
    const symbol = key.slice(key.indexOf('|') + 1);
    return (Number((key.startsWith('wallet|') ? wallet : stock?.[region])?.[symbol]) || 0) + 1e-7 < qty * gross;
  }).map(([key]) => key.slice(key.indexOf('|') + 1))).sort((a, b) => a.length - b.length)[0];
  return lacking?.length ? `short:${lacking[0]}` : 'Stock used by the orders above';
}
