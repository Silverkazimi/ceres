// The choices behind the New work order screen: which items match the filters, which regions hold the inputs, and
// which buildings can take the order. No DOM and no requests, so every rule here is tested offline.
import { buildingItemLabel } from './building-preview.js';
import { orderCosts } from './order-cost.js';

export const BUILDING_TYPES = ['Mill', 'Blast Furnace', 'Sawmill', 'Foundry', 'Aura Lab', 'Runology Tower', 'Artifice Assembly', 'Arcane Dispensary'];

const GROUP_ORDER = ['refined', 'item', 'blueprint'];
const TYPE_ORDER = ['food', 'stone', 'metal', 'misc', null];
const rank = product => GROUP_ORDER.indexOf(product.group) * 10 + TYPE_ORDER.indexOf(product.type);

export function ownBuildings(plots) {
  return (plots || []).filter(row => row.building && !row.is_construction && BUILDING_TYPES.includes(row.building.name));
}

// true, false, or null when the building's saved specializations have not been read yet.
export function makesProduct(row, product) {
  const { building } = row;
  if (building.name !== product.building || !building.order_recipes?.[product.symbol]) return false;
  if (!building.can_specialize) return true;
  return Array.isArray(building.specializations) ? building.specializations.includes(product.symbol) : null;
}

export function filterProducts(products, { groups = [], types = [], buildings = [] } = {}) {
  return products
    .filter(product => (!groups.length || groups.includes(product.group))
      && (!types.length || types.includes(product.type) || (groups.length && product.group !== 'refined'))
      && (!buildings.length || buildings.includes(product.building)))
    .sort((a, b) => rank(a) - rank(b));
}

// One card per item. A blueprint has one card per building; its level is chosen after the click.
export function itemCards(products) {
  const cards = new Map();
  for (const product of products) {
    const label = buildingItemLabel(product.symbol);
    const name = product.group === 'blueprint' ? label.replace(/ (?:I{1,3}|IV|V)$/, '') : label;
    const key = product.group === 'blueprint' ? name : product.symbol;
    if (!cards.has(key)) cards.set(key, { key, name, items: [] });
    cards.get(key).items.push(product);
  }
  for (const card of cards.values()) card.items.sort((a, b) => buildingItemLabel(a.symbol).localeCompare(buildingItemLabel(b.symbol)));
  return [...cards.values()];
}

// Large cards that fill the screen: two rows of seven, and fewer columns when there are fewer cards.
export function cardColumns(count) {
  return count > 14 ? 7 : count > 7 ? Math.ceil(count / 2) : Math.max(3, count);
}

// What one region holds. null means unknown, not zero: a region the game's answer left out is unknown, not empty.
function heldIn(row, symbol) {
  const value = row?.[symbol] ?? (!row || symbol in row ? null : 0);
  return value == null ? null : Number(value);
}
function bySymbol(costs) {
  const totals = new Map();
  for (const { symbol, qty } of costs) totals.set(symbol, (totals.get(symbol) || 0) + qty);
  return totals;
}
// How many items the stock covers: a number, or null when an amount is unknown and nothing known is short.
function coveredItems(costs, row) {
  const counts = [...bySymbol(costs)].map(([symbol, qty]) => { const held = heldIn(row, symbol); return held == null ? null : Math.floor(held / qty + 1e-9); });
  const known = counts.filter(count => count != null);
  return known.length && Math.min(...known) === 0 ? 0 : counts.includes(null) || !counts.length ? null : Math.min(...known);
}

/* *
 * The regions an order can take its inputs from. `ready` is false when a region certainly cannot supply one item.
 * `varying` holds the costs that depend on the building, food above all. `enough` counts with the best stocked of them. */
export function sourceRegions(regions, inputs, stock, varying = []) {
  return regions.map(region => {
    const row = stock?.[region.id];
    const held = inputs.map(input => ({ ...input, held: heldIn(row, input.symbol) }));
    const options = (varying.length ? varying : [[]]).map(costs => coveredItems([...inputs, ...costs], row));
    const supplied = !varying.length || varying.some(costs => costs.every(({ symbol }) => heldIn(row, symbol) !== 0));
    return { ...region, inputs: held, enough: options.includes(null) ? null : Math.max(...options),
      ready: supplied && held.every(item => item.held == null || item.held + 1e-9 >= item.qty) };
  }).sort((a, b) => b.ready - a.ready);
}

/* *
 * What an order costs before a building is chosen: `fixed` in every building, and what depends on the building.
 * `own` is that second part for the player's own buildings, when they all need the same; otherwise it is null and
 * `covered` says for how many of the possible `varying` sets the region holds enough. */
export function orderCostRows(product, { quantity, row, plots = [] }) {
  const line = (symbol, required, taken = 0) => { const held = heldIn(row, symbol); return { symbol, required, held, short: isShort(held, required + taken) }; };
  const base = bySymbol(product.inputs);
  const fixed = [...base].map(([symbol, qty]) => line(symbol, qty * quantity));
  const extras = totals => [...totals].map(([symbol, total]) => line(symbol, total - (base.get(symbol) || 0) * quantity, (base.get(symbol) || 0) * quantity)).filter(item => item.required > 1e-9);
  const mine = ownBuildings(plots).filter(place => makesProduct(place, product) !== false)
    .map(place => orderCosts(place.building, place.terrain, product.symbol, quantity, 0)).filter(Boolean).map(extras)
    .sort((a, b) => a.at(-1)?.required - b.at(-1)?.required);
  const same = new Set(mine.map(rows => rows.map(item => item.symbol).sort().join())).size === 1;
  const sets = (product.varying || []).map(costs => extras(bySymbol([...product.inputs, ...costs].map(({ symbol, qty }) => ({ symbol, qty: qty * quantity })))));
  return { fixed, own: same ? mine[0] : null, sets: sets.length, covered: coveredSets(sets) };
}
// null when no set is certainly covered and an unread amount could still change that.
function coveredSets(sets) {
  const covered = sets.filter(rows => rows.every(item => item.held != null && !item.short)).length;
  return covered || !sets.some(rows => rows.every(item => !item.short)) ? covered : null;
}

/* * The most of one resource that a region holds, and whether any region has `qty`. An unread region leaves it open. */
export function bestRegion(regions, stock, symbol, qty) {
  const amounts = regions.map(region => heldIn(stock?.[region.id], symbol));
  const known = amounts.filter(amount => amount != null);
  const most = known.length ? Math.max(...known) : null;
  const short = !(most >= qty);
  return { most, short, held: short && amounts.includes(null) ? null : most };
}

/* * The same building with another order size: transport or a new fee can raise the size after the building was chosen. */
export function resizedChoice(choice, gross) {
  const ratio = gross / choice.gross;
  if (ratio === 1) return choice;
  const hours = choice.hours == null ? null : choice.hours * ratio;
  const inputs = (choice.inputs || []).map(item => ({ ...item, required: item.required * ratio, short: isShort(item.held, item.required * ratio) }));
  return { ...choice, gross, hours, inputs, finish: choice.finish && hours != null ? choice.finish + (hours - choice.hours) * 3.6e6 : null,
    reason: (choice.rental && limitWarning({ ...choice.rental, hours }, gross)) || shortage(inputs) };
}

/* * The part of a building's costs that other buildings need not have: food, and for some products a resource of its element. */
export function buildingCosts(choice, product) {
  const base = bySymbol(product.inputs);
  return choice.inputs.map(item => ({ ...item, required: item.required - (base.get(item.symbol) || 0) * choice.gross })).filter(item => item.required > 1e-9);
}

const isShort = (held, required) => held != null && required > Number(held) + 1e-9;
export const missingInputs = (inputs, quantity) => inputs.filter(({ held, qty }) => isShort(held, qty * quantity));

// The limits an maintainer sets for renters. It is not proven that the game applies them to the maintainer's own orders, so they warn.
function limitWarning(offer, gross) {
  if (offer.min_items != null && gross < offer.min_items) return `Below its minimum of ${offer.min_items} items`;
  if (offer.max_items != null && gross > offer.max_items) return `Above its maximum of ${offer.max_items} items`;
  if (offer.max_hours != null && offer.hours != null && offer.hours > offer.max_hours) return `Longer than its limit of ${offer.max_hours} hours`;
  return '';
}

/* * Other players' buildings for one order. `amountFor(rental)` gives the gross amount that building would have to make. */
// `home` holds the regions where the player can use the product: null for products that go to the account.
export function rentalChoices(rentals, { asked, source, stock = null, amountFor, home = null }) {
  return (rentals || []).flatMap(offer => {
    const amount = amountFor(offer);
    if (!amount) return [];
    // Food can also be one of the materials; the stock must cover both together.
    const inputs = [...bySymbol(offer.unit_costs.filter(item => item.qty > 0))].map(([symbol, qty]) => {
      const held = stock?.[source]?.[symbol];
      return { symbol, required: qty * amount.gross, held: held ?? null, short: isShort(held, qty * amount.gross) };
    });
    const start = Date.parse(offer.start);
    const hours = offer.hours == null ? null : offer.hours * amount.gross / asked;
    const finish = Number.isFinite(start) && hours != null ? start + hours * 3.6e6 : null;
    const full = offer.queued != null && offer.queue_size != null && offer.queued >= offer.queue_size;
    return [{ rental: offer, home: Boolean(home?.has(String(offer.region))), away: Boolean(home && !home.has(String(offer.region))), amount, gross: amount.gross, inputs, food: (offer.unit_costs.at(-1)?.qty ?? 0) * amount.gross, saved: offer.food_saved || 0, hours, finish, reason: full ? 'Queue full' : limitWarning({ ...offer, hours }, amount.gross) || shortage(inputs),
      queued: offer.queued, slots: offer.queue_size }];
  });
}

function missingReason(queue, building, made) {
  if (queue === undefined) return 'Checking the queue…';
  if (queue === null) return 'Could not check the queue';
  if (queue >= building.queue_slots) return 'Queue full';
  return made === null ? 'Does not make this product' : 'The game does not offer this building for this order';
}

/* *
 * The player's buildings for one order.
 * `offers` is the game's list, or null when it could not be read: the buildings then stay selectable, because the
 * review checks everything again. The game leaves full buildings out of its list, so `queues` (deed uid -> used slots,
 * null when unreadable) explains the missing ones. */
export function buildingChoices(plots, product, { gross, source = '', offers = null, queues = new Map(), stock = null }) {
  const byPlot = new Map((offers || []).map(offer => [String(offer.plot_id), offer]));
  return ownBuildings(plots).flatMap(row => {
    const made = makesProduct(row, product);
    if (made === false) return [];
    const offer = byPlot.get(String(row.plot_id)) || null;
    const costs = orderCosts(row.building, row.terrain, product.symbol, gross, 0);
    const held = stock?.[source || row.region];
    const inputs = [...(costs || [])].map(([symbol, required]) => ({ symbol, required, held: held?.[symbol] ?? null,
      short: isShort(held?.[symbol], required) })); // no value means unknown, not zero
    const full = offer?.queued != null && offer.queue_size != null && offer.queued >= offer.queue_size;
    const reason = offers === null || (offer && !full) ? shortage(inputs) : full ? 'Queue full' : missingReason(queues.get(row.deed_uid), row.building, made);
    const finish = offer?.finish ? Date.parse(offer.finish) : NaN;
    return [{ row, rentable: Boolean(offer?.rentable), gross, inputs, saved: offer?.food_saved || 0, hours: offer?.hours ?? null, reason, warning: offer ? limitWarning(offer, gross) : '', finish: Number.isFinite(finish) ? finish : null,
      queued: offer?.queued ?? queues.get(row.deed_uid) ?? null, slots: offer?.queue_size ?? row.building.queue_slots ?? null }];
  });
}

function shortage(inputs) {
  const short = inputs.find(item => item.short);
  return short ? `Not enough ${buildingItemLabel(short.symbol)}` : '';
}

const bySoonest = (a, b) => (a.finish ?? Infinity) - (b.finish ?? Infinity) || 0;
const foodOf = choice => choice.food ?? choice.inputs.at(-1)?.required ?? Infinity;
const levelOf = choice => choice.row?.building.level ?? choice.rental?.level ?? 0;

// Best first: the lowest cost for each item received, then the highest level. The cost is everything the order uses at the
// game's current resource prices, so a saving on cheap food cannot outweigh a higher fee on the whole order. Without all
// prices only the fees count. A building outside the player's regions also costs the transport to them. Costs within the same whole percent are equal; the exact cost then decides after the level.
const TRANSPORT_RATE = .05;
function bestFirst(choices, known = {}) {
  const prices = { ...known, DEC: 1 };   // the prices are in DEC
  const priced = choices.every(({ inputs }) => inputs.length && inputs.every(item => prices[item.symbol] > 0));
  const cost = choice => (priced ? choice.inputs.reduce((sum, item) => sum + item.required * prices[item.symbol], 0) : choice.gross)
    / ((choice.amount?.net ?? choice.gross * .9) - (choice.away ? choice.gross * TRANSPORT_RATE : 0));
  const least = Math.min(...choices.map(cost).filter(value => value > 0));
  const percent = choice => { const value = Math.round(cost(choice) / least * 100); return Number.isFinite(value) ? value : 100; };
  return (a, b) => percent(a) - percent(b) || levelOf(b) - levelOf(a) || cost(a) - cost(b) || foodOf(a) - foodOf(b) || bySoonest(a, b);
}
const SORTS = {
  soonest: bySoonest,
  fee: (a, b) => (a.rental?.rent_int ?? 0) - (b.rental?.rent_int ?? 0) || bySoonest(a, b),
  queue: (a, b) => (a.queued ?? Infinity) - (b.queued ?? Infinity) || bySoonest(a, b),
};

// The two terrains of each element. Same table as land199_buildings.py AFFINITY.
export const ELEMENTS = {
  Life: ['Plains', 'Hills'],
  Earth: ['Forest', 'Jungle'],
  Fire: ['Mountain', 'Badlands'],
  Water: ['River', 'Lake'],
  Death: ['Swamp', 'Bog'],
  Dragon: ['Desert', 'Caldera'],
  Neutral: ['Tundra', 'Canyon'],
};
export const elementOf = terrain => Object.keys(ELEMENTS).find(name => ELEMENTS[name].some(item => item.toLowerCase() === String(terrain).toLowerCase())) || '';

// The three maintainer boxes depend on each other the way they do on the game's own page.
export function toggleOwnerFilter({ mineOnly = false, othersOnly = false, excludeRentable = false }, name, on) {
  const next = { mineOnly, othersOnly, excludeRentable };
  if (name) next[name] = on;
  if (name === 'mineOnly') { if (on) next.othersOnly = false; else next.excludeRentable = false; }
  if (name === 'othersOnly' && on) next.mineOnly = next.excludeRentable = false;
  if (name === 'excludeRentable' && on) { next.mineOnly = true; next.othersOnly = false; }
  return next;
}

// Buildings that can take the order always come first. The others show on request, or when nothing else is left.
export function arrangeChoices(choices, { regions = [], elements = [], mineOnly = false, othersOnly = false, excludeRentable = false, sort = 'best', unavailable = false, prices } = {}) {
  const matching = choices.filter(({ row, rental, rentable }) => (!regions.length || regions.includes(String((row || rental).region)))
    && (!elements.length || elements.includes(elementOf((row || rental).terrain)))
    && !(mineOnly && rental) && !(othersOnly && row) && !(excludeRentable && (rental || rentable)));
  const ready = matching.filter(choice => !choice.reason);
  const compare = SORTS[sort] || bestFirst(ready, prices);
  ready.sort((a, b) => compare(a, b) || 0);
  const blocked = matching.filter(choice => choice.reason);
  return { shown: unavailable || !ready.length ? [...ready, ...blocked] : ready, hidden: unavailable || !ready.length ? 0 : blocked.length };
}
