// The New work order screen. Each step fills the whole window and shows only what that step needs
// item, input region, quantity, building, delivery (refined resources only), then check and sign. Instead of one building the
// quantity can be split across many, and earlier orders can be repeated together: both show one list of orders to sign.
import { buildingArtPath } from './art.js';
import { BOARD, CURRENT_PLAYER, playerQueryAppend } from './board.js';
import { boardPlanningActive } from './board-planning.js';
import { BLUEPRINT_SYMBOL, buildingItemLabel } from './building-preview.js';
import { plotBadgeHtml } from './checkout.js';
import { selectValues } from './customSelect.js';
import { esc, formatPlotLabel, humanizeInstant, num, regionLabel } from './format.js';
import { fmtDuration, serverNowMs, workOrderIconHtml } from './harvest-state.js';
import { splinterIconHtml, territoryCellHtml } from './icons.js';
import { requestBroadcastThroughGate } from './broadcast-gate.js';
import { balancesChanged } from './balances-bus.js';
import { BUILDING_TYPES, ELEMENTS, arrangeChoices, bestRegion, buildingChoices, buildingCosts, cardColumns, filterProducts, itemCards, missingInputs, orderCostRows, rentalChoices, resizedChoice, sourceRegions, toggleOwnerFilter } from './order-catalogue.js';
import { orderYield, minimumNetFor } from './order-cost.js';
import { approvalsFor, newRun, ORDERS_PER_APPROVAL, signRun, unplaced } from './order-batch.js';
import { repeatKey, repeatPlan, splitCandidate, splitPlans } from './order-split.js';
import { signingRunHtml, transactionLinkHtml } from './signing-run.js';
import { lastWorkOrderQuantity, rememberBuildingOrderForm, rememberWorkOrder, rememberWorkOrderQuantity } from './order-plans.js';
import { allConfirmations, confirmAction, registerReview, subscribeAll } from './shared-confirmer.js';
import { checkClockHtml, walletAsk, walletClockHtml, walletControlsHtml, walletGateLabelHtml, walletReady } from './wallet.js';
import { invalidateWorkOrderQueues, refreshWorkOrderQueue } from './work-order-queue.js';
import { stageToast } from './staging.js';
import { PAGER_HEIGHT, buildStepScreen, cell, initStepSelects, multiHtml, outcomeHtml, pagedTable, stepScreenStyles } from './step-screen.js';
import { checkBuildingTransaction, economicOperations, previewStagedWorkOrder, refreshConfirmedPlot } from './worksite.js';

const PREFS_KEY = 'ceres.order-screen.v4';
const MAX_QUEUE_READS = 12;
const LATER_MS = 15 * 60 * 1000; // the same allowance the signed order has
const CARDS_PER_PAGE = 14;
const GROUPS = [['blueprint', 'Blueprints'], ['refined', 'Refined Resources'], ['item', 'Items/Goods']];
const TYPES = [['food', 'Elemental Foods'], ['stone', 'Elemental Stones'], ['metal', 'Metal Bars'], ['misc', 'MISC']];
const SORTS = [['best', 'Best first'], ['soonest', 'Completion time'], ['fee', 'Rental fee'], ['queue', 'Shortest queue']];
const BUILDING_CHECKS = [
  ['mineOnly', 'My buildings only', ''],
  ['excludeRentable', 'Exclude rentable', 'Leaves out every building that is open to renters. This also turns on My buildings only.'],
  ['othersOnly', 'Owned by others only', ''],
  ['unavailable', 'Include invalid', 'Also shows buildings that cannot take this order, with the reason.'],
];
// A split is not cut into pieces smaller than this, in hours of building time. A rented slot is worth more to its maintainer.
const LEAST_HOURS = { own: 1, rented: 4 };
const SPLIT_CHOICES = [['best', 'Best'], ['fast', 'Fastest'], ['cheap', 'Cheapest']];
const NO_BUILDING_FILTERS = { regions: [], elements: [], mineOnly: false, othersOnly: false, excludeRentable: false, unavailable: false };

let products = null;
let returnFocus = null;
let loadSerial = 0;
let O = freshOrder();

function freshOrder() {
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(PREFS_KEY)) || {}; } catch { /* start with the defaults */ }
  const several = (values, options) => (Array.isArray(values) ? values : []).filter(value => options.includes(value));
  return { step: 'item', player: null, card: null, symbol: '', quantity: null, net: true, source: '', dest: '', page: 0, error: '',
    groups: several(saved.groups, GROUPS.map(([key]) => key)), types: several(saved.types, TYPES.map(([key]) => key)), buildings: several(saved.buildings, BUILDING_TYPES),
    ...NO_BUILDING_FILTERS, sort: SORTS.some(([key]) => key === saved.sort) ? saved.sort : SORTS[0][0],
    stock: null, wallet: {}, offers: undefined, rentals: null, listed: null, queues: new Map(), picked: null, gross: null, review: null, notice: '', signing: null, repeats: new Set(), again: null, hint: '',
    many: '', rented: saved.rented !== false, deliverTo: null, plans: null, planned: 0, plan: 'best', earlier: null, rows: null, chosen: null, keep: null, run: null };
}

function savePrefs() {
  try { localStorage.setItem(PREFS_KEY, JSON.stringify({ groups: O.groups, types: O.types, buildings: O.buildings, sort: O.sort, rented: O.rented })); } catch { /* preferences are optional */ }
}

const account = () => CURRENT_PLAYER || BOARD?.player;
const chosenProduct = () => products?.find(product => product.symbol === O.symbol) || null;
const isBlueprint = () => BLUEPRINT_SYMBOL.test(O.symbol);
const deliversToRegion = () => chosenProduct()?.group === 'refined';
const screenPart = selector => document.getElementById('order-screen-overlay')?.querySelector(selector);
const onPhone = () => document.documentElement.classList.contains('ceres-lw-le-1279');
const itemName = () => buildingItemLabel(O.symbol);
const placeOf = choice => choice.row || choice.rental;

// Items and blueprints go to the account, so they have no delivery step.
const steps = () => O.many === 'repeat' ? ['repeat'] : ['item', ...(O.card?.items.length > 1 ? ['level'] : []), 'origin', 'quantity', ...(O.many === 'split' ? ['split'] : ['building', ...(!O.symbol || deliversToRegion() ? ['deliver'] : []), 'review'])];
const stepNumber = step => steps().filter(name => name !== 'level').indexOf(step === 'level' ? 'item' : step) + 1;

// With `O.net` the player types what should at least arrive. Tax, rental fee and transport then raise the order itself, so
// its size depends on the building and the delivery. Before those are chosen, `orderAmount` counts the tax only.
// A repeated order keeps its size, whatever a building charges, until the player types another amount.
const keepsSize = () => Boolean(O.net && O.again && O.symbol === O.again.symbol && O.quantity === O.again.asked);
function orderAmount() {
  if (keepsSize()) return orderYield(O.again.qty, { blueprint: isBlueprint() });
  return O.symbol ? orderYield(O.quantity, { targetNet: O.net, blueprint: isBlueprint() }) : null;
}
function finalAmount(choice, dest = O.dest) {
  const repeated = keepsSize();
  return orderYield(repeated ? O.again.qty : O.quantity, { targetNet: O.net && !repeated, blueprint: isBlueprint(), rentInt: choice.rental?.rent_int || 0,
    transported: deliversToRegion() && String(dest) !== String(placeOf(choice).region) });
}
// The size of an order is fixed when its review starts. A fee that changes afterwards then changes what arrives, as shown
// and never the order that gets signed.
function reviewedAmount() {
  const { picked, gross } = O;
  return gross ? orderYield(gross, { blueprint: isBlueprint(), rentInt: picked.rental?.rent_int || 0,
    transported: deliversToRegion() && String(O.dest) !== String(placeOf(picked).region) }) : finalAmount(picked);
}
// Produced amounts line up on their decimals (standard T-4). Blueprints keep a third one.
const amountText = value => Number(value).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: isBlueprint() ? 3 : 2 });
const quantityText = () => num(orderAmount().gross, 3);
const stockText = held => held >= 100 ? num(Math.floor(held), 0) : num(held, 2);
// Green when the stock covers the cost, red when it does not, and no colour while that is unknown.
const tone = ({ held, short }) => held == null ? '' : short ? ' class="is-missing"' : ' class="is-good"';
const listText = parts => parts.length < 2 ? parts.join('') : `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}`;
const feeText = rentInt => `${num(rentInt / 10, 1)}%`;

function ownRegions() {
  const regions = new Map();
  for (const plot of BOARD?.plots || []) {
    const id = String(plot.region || '');
    if (id && !regions.has(id)) regions.set(id, { id, name: plot.region_name || '', territory: plot.territory });
  }
  return [...regions.values()].sort((a, b) => a.id.localeCompare(b.id, undefined, { numeric: true }));
}
// Where the player can use refined products: the regions with own buildings, or every own region without any building.
function usefulRegions() {
  const plots = BOARD?.plots || [];
  const built = plots.filter(plot => plot.building?.name);
  return new Set((built.length ? built : plots).map(plot => String(plot.region)));
}
const regionNumber = id => /(\d+)\s*$/.exec(String(id))?.[1] || String(id);
const regionBadge = ({ id, territory }) => `<span class="ch-plot-badge ${territoryCellHtml(territory).cls}"><span class="sr-only">Region </span>${esc(regionNumber(id))}</span>`;
const buildingBadge = choice => choice.row ? plotBadgeHtml(choice.row, choice.row.deed_uid, { static: true })
  : `<span class="ch-plot-badge ${territoryCellHtml(choice.rental.territory).cls}">${esc(formatPlotLabel(choice.rental.plot))}</span>`;

function button(action, label, { primary = false, disabled = false } = {}) {
  return `<button type="button" class="ceres-btn ceres-btn--${primary ? 'primary' : 'secondary'}" data-control-density="comfortable" data-os-action="${action}"${disabled ? ' disabled' : ''}>${label}</button>`;
}
const selectButton = (hook, value, label, primary = false) => `<button type="button" class="ceres-btn ceres-btn--${primary ? 'primary' : 'secondary'}" data-control-density="comfortable" data-os-select data-os-${hook}="${esc(value)}" aria-label="Select ${esc(label)}">Select</button>`;
const waitHtml = text => `<p class="os-message" role="status"><span class="spinner" aria-hidden="true"></span> ${text}</p>`;
const failedHtml = text => `<div class="os-message" role="alert"><p>${esc(text)}</p>${button('load-again', 'Try again')}</div>`;

// Pages instead of scrolling. A phone shows every row and scrolls.

function pageOf(list, size) {
  const pages = Math.max(1, Math.ceil(list.length / size));
  O.page = Math.min(O.page, pages - 1);
  return { rows: list.slice(O.page * size, (O.page + 1) * size), pages };
}
function pagerHtml(pages, what) {
  if (pages < 2) return '';
  return `<div class="os-line">${O.page ? button('page-back', `Previous ${what}`) : ''}<span role="status">Page ${O.page + 1} of ${pages}</span>${O.page < pages - 1 ? button('page-next', `Next ${what}`) : ''}</div>`;
}
function tableHtml(kind, headings, rows, what, { taken = 0, paged = true } = {}) {
  const table = pagedTable(document.getElementById('order-screen-overlay'), kind, headings, rows, { taken, paged });
  const { rows: shown, pages } = pageOf(rows, table.size);
  return table.html(shown) + pagerHtml(pages, what);
}
const withIcon = (value, symbol) => `<span class="os-amount">${value}${workOrderIconHtml(symbol, 'os-icon')}</span>`;

// Step 1: item, and the level of a blueprint

const ITEM_TEXT = 'Click the item you want.';
const LEVEL_TEXT = 'Click the building you want. You choose the blueprint level (I to V) on the next screen.';
const MIXED_TEXT = 'Click the item you want. The buildings are blueprints: you choose the level (I to V) on the next screen.';
function itemStep() {
  const filters = `<div class="os-line os-filters">${multiHtml('groups', 'Products', 'All Products', GROUPS, O.groups)}${multiHtml('types', 'Type', 'All Types', TYPES, O.types)}${multiHtml('buildings', 'Building', 'All Buildings', BUILDING_TYPES.map(name => [name, name]), O.buildings)}</div>`;
  return { title: 'Select item to produce', text: ITEM_TEXT, body: filters + '<div class="os-results" data-os-results></div>' };
}
// Few players know the buildings by their picture, so a building card also says what it makes.
const BUILDING_MAKES = { 'Arcane Dispensary': 'Makes potions and unbinding scrolls', 'Artifice Assembly': 'Makes Time Crystals and other goods', 'Aura Lab': 'Makes Aura', Sawmill: 'Makes Planks',
  'Blast Furnace': 'Makes elemental stones', 'Runology Tower': 'Makes Research and blueprints', Foundry: 'Makes metal bars', Mill: 'Makes elemental foods' };
const cardHtml = (hook, value, symbol, name, disabled = false, { cost = '', art = workOrderIconHtml(symbol, 'os-art') } = {}) => `<button type="button" class="ceres-btn ceres-btn--choice os-item" data-control-density="comfortable" data-os-pick data-os-${hook}="${esc(value)}"${disabled ? ' disabled' : ''}>${art}<span>${esc(name)}${cost}</span></button>`;
const cardsHtml = cards => `<div class="os-items" style="--columns:${cardColumns(cards.length)}">${cards.join('')}</div>`;

function itemResults() {
  if (!products) return O.error ? failedHtml(O.error) : waitHtml('Loading items…');
  const cards = itemCards(filterProducts(products, O));
  screenPart('[data-os-text]').textContent = ITEM_TEXT;
  if (!cards.length) return `<div class="os-message"><p>No item matches these filters.</p>${button('clear-item-filters', 'Clear filters')}</div>`;
  const { rows, pages } = pageOf(cards, onPhone() ? cards.length : CARDS_PER_PAGE);
  // Said once above the cards, and only while a blueprint is on this page.
  const leveled = rows.filter(card => card.items.length > 1).length;
  screenPart('[data-os-text]').textContent = !leveled ? ITEM_TEXT : leveled === rows.length ? LEVEL_TEXT : MIXED_TEXT;
  // The game's blueprint pictures all carry a level, so a card that still needs one shows the building instead.
  return cardsHtml(rows.map(card => cardHtml('card', card.key, card.items[0].symbol, card.name, !card.items.some(item => item.orderable),
    card.items.length > 1 ? { art: `<img class="os-art" src="${esc(buildingArtPath(card.name))}" alt="">`, cost: `<span class="os-cost">${BUILDING_MAKES[card.name]}</span>` } : {}))) + pagerHtml(pages, 'items');
}
// The price of each level, green when one region holds enough of the material for one blueprint.
function levelCost({ inputs, varying }) {
  const [{ symbol, qty }] = inputs;
  return `<span class="os-cost"><span${tone(bestRegion(ownRegions(), O.stock, symbol, qty))}>${num(qty, 0)} ${esc(buildingItemLabel(symbol))}</span> + ${num(varying[0].at(-1).qty, 0)} food</span>`;
}
function levelStep() {
  const [{ symbol }] = O.card.items[0].inputs;
  const { most: best } = bestRegion(ownRegions(), O.stock, symbol, 0);
  return { title: 'Select level', text: `Which ${esc(O.card.name)}?${best == null ? '' : ` The most ${esc(buildingItemLabel(symbol))} you have in one region is ${stockText(best)}.`}`,
    body: cardsHtml(O.card.items.map(item => cardHtml('level', item.symbol, item.symbol, `${buildingItemLabel(item.symbol)}${item.orderable ? '' : ', not available yet'}`, !item.orderable, { cost: levelCost(item) }))) };
}

// Step 2: input region

function regionInputs() {
  return sourceRegions(ownRegions(), chosenProduct()?.inputs || [], O.stock, chosenProduct()?.varying);
}
// The same kind of number that the next step asks for: what arrives after the tax, or the size of the order.
const enoughLabel = () => O.net ? 'You can receive' : 'Enough for';
function enoughText(items) {
  const size = Math.min(items, 100000);
  return num(O.net ? orderYield(size, { blueprint: isBlueprint() })?.net || 0 : size, 2);
}
// "Each costs 1 Wood, 10 Tin and 5 food." What the account pays shows its balance here, because no region holds it.
function unitCostText({ inputs, varying }) {
  const parts = inputs.map(({ type, symbol, qty }) => `${num(qty, 4)} ${esc(buildingItemLabel(symbol))}${type === 'PB' && O.wallet[symbol] != null
    ? ` (<span${tone({ held: O.wallet[symbol], short: O.wallet[symbol] < qty })}>you have ${stockText(O.wallet[symbol])}</span>)` : ''}`);
  return `Each costs ${listText([...parts, `${num(varying[0].at(-1).qty, 4)} food`])}.${varying[0].length > 1 ? ' A resource of the building’s element comes on top.' : ''}`;
}
function originStep() {
  const head = { title: 'Resource origins', text: 'Choose where the inputs come from.' };
  if (O.error) return { ...head, body: failedHtml(O.error) };
  if (!O.stock) return { ...head, body: waitHtml('Reading your regions…') };
  const regions = regionInputs();
  const inputs = (regions[0]?.inputs || []).filter(item => item.type === 'LR');
  head.text = `${unitCostText(chosenProduct())} ${regions.some(region => region.ready) ? head.text : 'None of your regions has every input.'}`;
  return { ...head, many: inputs.length > 4, body: tableHtml('large', [['Region'], ['Name'], ...inputs.map(({ symbol }) => [esc(buildingItemLabel(symbol)), true]), [enoughLabel(), true], ['<span class="sr-only">Select</span>', true]],
    regions.map(region => `<tr>${cell('Region', regionBadge(region))}${cell('Name', `<strong>${esc(region.name)}</strong>`)}${region.inputs.filter(item => item.type === 'LR').map(({ symbol, held, qty }) =>
      cell(esc(buildingItemLabel(symbol)), withIcon(`<strong${tone({ held, short: held < qty })}>${held == null ? '—' : stockText(held)}</strong>`, symbol), true)).join('')}${cell(enoughLabel(), `<strong${tone({ held: region.enough, short: !region.enough })}>${region.enough == null ? '—' : enoughText(region.enough)}</strong>`, true)}${cell('', region.ready ? selectButton('source', region.id, regionLabel(region.id)) : '<span class="is-missing">Inputs missing</span>', true)}</tr>`), 'regions') };
}

// Step 3: quantity

function quantityStep() {
  return { title: 'Quantity', text: 'Enter how many to produce.', body: `<form class="os-quantity" data-os-quantity-form><div class="os-item is-static">${workOrderIconHtml(O.symbol, 'os-art')}<span>${esc(itemName())}</span></div>
    <div class="os-form"><div class="os-form-head"><label for="os-quantity" data-os-quantity-label></label><label class="hm-check"><input type="checkbox" data-os="net"${O.net ? ' checked' : ''}>Set minimum net amount</label></div>
      <input id="os-quantity" class="ceres-wide-input" data-control-density="comfortable" type="number" inputmode="decimal" data-os="quantity" value="${esc(String(O.quantity ?? ''))}">
      <div data-os-costs></div><dl data-os-yield></dl><p class="is-missing" data-os-shortage role="status"></p><div class="os-pair">${button('split', 'Split across buildings')}<button type="submit" class="ceres-btn ceres-btn--primary" data-control-density="comfortable" data-os-action="quantity">One building</button></div></div></form>` };
}
function quantityProblem() {
  const amount = orderAmount();
  if (!amount) return O.net ? 'Enter an amount from 0.01 to 90,000.' : isBlueprint() ? 'Enter a number from 1 to 100,000.' : 'Enter a whole number from 1 to 100,000.';
  const [short] = missingInputs(regionInputs().find(region => region.id === O.source)?.inputs || [], amount.gross);
  return short ? `Not enough ${buildingItemLabel(short.symbol)}: you have ${stockText(short.held)} and need ${num(short.qty * amount.gross, 2)}.` : '';
}
// What this order costs and what the chosen region holds, before a building is chosen.
function costTableHtml() {
  const gross = orderAmount()?.gross;
  const valid = Boolean(gross);
  const product = chosenProduct();
  const { fixed, own, sets, covered } = orderCostRows(product, { quantity: gross || 1, row: O.stock?.[O.source], plots: BOARD?.plots });
  const line = item => `<tr><td><span class="os-name">${workOrderIconHtml(item.symbol, 'os-icon')}${esc(buildingItemLabel(item.symbol))}</span></td><td class="is-number"><strong>${valid ? num(item.required, 2) : '—'}</strong></td><td class="is-number"><span${valid ? tone(item) : ''}>${item.held == null ? '—' : stockText(item.held)}</span></td></tr>`;
  const several = product.varying[0].length > 1;
  const open = `<tr><td>${several ? 'Food and element resource' : 'Food'}, set by the building</td><td class="is-number"><strong>${valid && !several ? num(product.varying[0][0].qty * gross, 2) : '—'}</strong></td><td class="is-number"><span${valid && O.stock?.[O.source] ? tone({ held: covered, short: !covered }) : ''}>${covered == null ? '—' : `Enough for ${covered} of ${sets} types`}</span></td></tr>`;
  const rows = [...fixed.map(line), ...(own ? own.map(line) : [open])];
  return `<table class="os-costs${rows.length > 5 ? ' is-long' : ''}"><thead><tr><th scope="col">Cost${own ? ` in your ${esc(product.building)}` : ''}</th><th scope="col" class="is-number">Needed${valid && O.net ? ` for ${num(gross, 3)}` : ''}</th><th scope="col" class="is-number">You have</th></tr></thead><tbody>${rows.join('')}</tbody></table>`;
}
// A short own building does not stop the order: another building may need a food that is in stock.
function ownFoodNote() {
  const product = chosenProduct();
  const { own, covered } = orderCostRows(product, { quantity: orderAmount().gross, row: O.stock?.[O.source], plots: BOARD?.plots });
  const short = own?.find(item => item.short);
  return !short ? '' : `Your ${product.building} needs more ${buildingItemLabel(short.symbol)}.${covered ? ' A rented building can use another food.' : ''}`;
}
function showQuantity() {
  const amount = orderAmount();
  const input = screenPart('[data-os="quantity"]');
  Object.assign(input, { min: O.net ? '0.01' : '1', max: '100000', step: isBlueprint() ? '0.001' : O.net ? '0.01' : '1' });
  screenPart('[data-os-quantity-label]').textContent = O.net ? 'Minimum net amount' : 'Order quantity';
  screenPart('[data-os-costs]').innerHTML = costTableHtml();
  const problem = quantityProblem();
  screenPart('[data-os-yield]').innerHTML = `<dt>You receive</dt><dd class="is-good">${amount ? amountText(amount.net) : '—'}</dd><dt>Tax</dt><dd>${amount ? amountText(amount.tax) : '—'}</dd>`;
  screenPart('[data-os-shortage]').textContent = problem || ownFoodNote();
  screenPart('[data-os-action="quantity"]').disabled = Boolean(problem);
  screenPart('[data-os-action="split"]').disabled = !amount;   // a split can also use the stock of other regions
}

// Step 4: building

function currentChoices() {
  const product = chosenProduct();
  const amount = orderAmount();
  if (!product || !amount) return { own: [], rented: [] };
  return { own: buildingChoices(BOARD?.plots, product, { gross: amount.gross, source: O.source, offers: O.offers || null, queues: O.queues, stock: O.stock }),
    rented: rentalChoices(O.rentals, { asked: amount.gross, source: O.source, stock: O.stock, home: deliversToRegion() ? usefulRegions() : null, amountFor: rental => finalAmount({ rental }, rental.region) }) };
}
function buildingStep() {
  const { own, rented } = currentChoices();
  const places = [...own, ...rented].map(placeOf);
  const regions = [...new Map([...O.regions.map(id => [id, regionLabel(id)]), ...places.map(place => [String(place.region), [regionLabel(place.region), place.region_name || place.territory].filter(Boolean).join(' · ')])])]
    .sort((a, b) => regionLabel(a[0]).localeCompare(regionLabel(b[0]), undefined, { numeric: true }));
  const product = chosenProduct();
  return { title: `Select ${/^[AEIOU]/.test(product.building) ? 'an' : 'a'} ${esc(product.building)}`, text: `${O.hint ? `<strong>${esc(O.hint)}</strong> ` : ''}${O.net ? `To receive ${num(O.quantity, 3)}: ` : ''}${quantityText()} ${esc(itemName())} for ${listText(product.inputs.map(({ symbol, qty }) => `${num(qty * orderAmount().gross, 2)} ${esc(buildingItemLabel(symbol))}`))}, ${product.varying[0].length > 1 ? 'plus what the list shows' : 'plus food'}.${O.net ? ' A rental fee raises both.' : ''}${own.some(choice => !choice.reason) ? ' Your own is on top.' : ''}`,
    body: `<div class="os-line os-filters">${multiHtml('regions', 'Building region', 'All regions', regions, O.regions, 'Region')}${multiHtml('elements', 'Affinity', 'All elements', Object.keys(ELEMENTS).map(name => [name, name]), O.elements, 'Affinity')}
      <select data-os="sort" aria-label="Sort by">${SORTS.map(([key, text]) => `<option value="${key}"${key === O.sort ? ' selected' : ''}>Sort: ${text}</option>`).join('')}</select>
      <div class="os-checks" role="group" aria-label="Which buildings">${BUILDING_CHECKS.map(([name, label, tip]) => `<label class="hm-check"${tip ? ` data-tip="${esc(tip)}"` : ''}><input type="checkbox" data-os="${name}"${O[name] ? ' checked' : ''}>${label}</label>`).join('')}</div></div>
      <div class="os-results" data-os-results></div>` };
}
function buildingRow(choice, soonest) {
  const place = placeOf(choice);
  const { row, rental, finish, queued, slots, saved, reason } = choice;
  // Few buildings save transport or food, so that stands with the maintainer only where it applies and never takes a column.
  const benefits = [choice.home ? 'Your region, no transport fee' : '', saved ? `−${saved}% food` : ''].filter(Boolean).join(', ');
  const costs = buildingCosts(choice, chosenProduct());
  const wait = finish ? esc(fmtDuration(Math.max(0, (finish - serverNowMs()) / 3.6e6))) : '—';
  return `<tr class="${reason ? 'is-unavailable' : ''}">${cell('Plot', buildingBadge(choice))}${cell('Owner', `<span>${row ? '<strong>Yours</strong>' : esc(rental.owner)}${benefits ? ` <span class="is-good">${benefits}</span>` : ''}</span>`)}${cell('Queue', queued == null || slots == null ? '—' : `${queued} of ${slots}`, true)}
    ${cell('Ready in', `<strong${finish && finish === soonest ? ' class="is-good"' : ''}>${wait}</strong>`, true)}${cell('Rental fee', row ? 'No fee' : feeText(rental.rent_int), true)}
    ${cell('Also costs', `<span class="os-amount">${costs.map(item => withIcon(`<strong${tone(item)}>${num(item.required, 2)}</strong>`, item.symbol)).join('')}</span>`, true)}${cell('You have', costs.map(item => item.held == null ? '—' : withIcon(`<span${tone(item)}>${stockText(item.held)}</span>`, item.symbol)).join(''), true)}
    ${cell('', reason ? `<span class="is-missing">${esc(reason)}</span>` : selectButton(row ? 'own' : 'rent', row ? row.deed_uid : rental.plot_id, `plot ${formatPlotLabel(place.plot)}`), true)}</tr>`;
}
function buildingResults() {
  if (O.offers === undefined) return waitHtml('Finding buildings…');
  const { own, rented } = currentChoices();
  const mine = arrangeChoices(own, O);
  const others = arrangeChoices(rented, O);
  // A list with buildings that can take the order needs no unavailable ones, unless they are asked for.
  const ready = [...mine.shown, ...others.shown].some(choice => !choice.reason);
  const shown = [...mine.shown, ...others.shown].filter(choice => O.unavailable || !ready || !choice.reason);
  const failed = O.offers === null ? failedHtml('The game’s building list could not be read. Only your own buildings are shown.') : '';
  if (!shown.length) return failed || (own.length + rented.length
    ? `<div class="os-message"><p>No building matches these filters.</p>${button('clear-building-filters', 'Clear filters')}</div>`
    : `<div class="os-message"><p>No building can take this order now. Try another quantity.</p>${button('load-again', 'Search again')}</div>`);
  const soonest = Math.min(...shown.filter(choice => choice.finish && !choice.reason).map(choice => choice.finish));
  return failed + tableHtml('list', [['Plot'], ['Owner'], ['Queue', true], ['Ready in', true], ['Rental fee', true], [chosenProduct().varying[0].length > 1 ? 'Also costs' : 'Food cost', true], ['You have', true], ['<span class="sr-only">Select</span>', true]], shown.map(choice => buildingRow(choice, soonest)), 'buildings', { taken: failed ? PAGER_HEIGHT : 0 });
}

// Step 5: delivery

function deliverStep() {
  const home = String(placeOf(O.picked).region);
  const useful = usefulRegions();
  const regions = ownRegions().sort((a, b) => (b.id === home) - (a.id === home) || useful.has(b.id) - useful.has(a.id) || (b.id === O.source) - (a.id === O.source));
  const free = regions.some(region => region.id === home);
  return { title: 'Deliver to', text: `Choose where the finished ${esc(itemName())} go. ${free ? `The building is in ${esc(regionLabel(home))}, so delivery there is free.` : 'The building is outside your regions, so each one costs the transport fee.'}`, body: tableHtml('large', [['Region'], ['Name'], ['Transport fee', true], ...(O.net ? [['Order size', true]] : []), ['You receive', true], ['<span class="sr-only">Select</span>', true]],
    regions.map(region => {
      // Transport enlarges the order when the player set what should arrive, so the stock and the limits are checked again.
      const amount = finalAmount(O.picked, region.id);
      const reason = amount ? resizedChoice(O.picked, amount.gross).reason : 'Too large with these fees';
      const saves = region.id === home;
      return `<tr>${cell('Region', regionBadge(region))}${cell('Name', `<strong>${esc(region.name)}</strong>`)}${cell('Transport fee', saves ? '<span class="is-good">No fee, you save 5%</span>' : '5%', true)}${O.net ? cell('Order size', amount ? num(amount.gross, 3) : '—', true) : ''}
      ${cell('You receive', withIcon(`<strong${saves ? ' class="is-good"' : ''}>${amount ? amountText(amount.net) : '—'}</strong>`, O.symbol), true)}${cell('', reason ? `<span class="is-missing">${esc(reason)}</span>` : selectButton('dest', region.id, regionLabel(region.id), saves && useful.has(home)), true)}</tr>`;
    }), 'regions') };
}

// Step 6: check and sign

const CHECK_FIRST = 'Check Harvest, Work Orders before you order again.';

// Orders whose outcome is still open, also from before a reload. The same order must not go out twice by accident.
// A row with actionMatch is a cancelled attempt whose later repeat was found on Hive; the repeat has its own row.
function openOrders() {
  return allConfirmations().filter(row => row.state === 'pending' && !row.actionMatch && !O.repeats.has(row.id) && row.account === String(O.player).toLowerCase()
    && row.operations?.some(([, body]) => body?.id === 'sm_place_work_order'));
}
const openOrderIds = () => openOrders().map(row => row.id).join();
let drawnOpenOrders = '';
function openOrderText([row]) {
  let order = {};
  try { order = JSON.parse(row.operations[0][1].json); } catch { /* the sentence works without the name */ }
  return `Your last order${order.symbol ? ` (${num(order.qty, 3)} ${buildingItemLabel(order.symbol)})` : ''} is not confirmed yet. ${CHECK_FIRST}`;
}

function reviewStep() {
  const { picked, review, signing } = O;
  if (!picked) return { title: 'Check and sign', text: '', body: O.error ? failedHtml(O.error) : waitHtml('Preparing the same order again…') };
  const amount = reviewedAmount();
  if (!amount) return { title: 'Check and sign', text: '', body: '<div class="os-message" role="alert"><p>The order is too large with these fees. Go back and enter a smaller amount.</p></div>' };
  const funding = review?.preview.order_funding;
  if (signing?.title) return { title: signing.done ? 'New work order' : 'Check and sign', text: '', body: signingBox(amount) };
  const head = { title: 'Check and sign',
    text: `Inputs from ${esc(regionLabel(O.source))}.${deliversToRegion() ? ` Delivery to ${esc(regionLabel(O.dest))}.` : ''}${picked.warning ? ` ${esc(picked.warning)}, set for renters.` : ''}${O.notice ? ` <strong>${esc(O.notice)}</strong>` : ''}` };
  const facts = [...(O.net ? [['Order size', num(amount.gross, 3)]] : []), ['You receive', `${amountText(amount.net)} ${esc(itemName())}`, true], ['Tax', amountText(amount.tax)], ['Building', buildingBadge(picked)], ['Ready in', picked.finish ? esc(fmtDuration(Math.max(0, (picked.finish - serverNowMs()) / 3.6e6))) : '—'],
    ...(amount.rent ? [[`Rental fee ${feeText(picked.rental.rent_int)}`, amountText(amount.rent)]] : []), ...(amount.transport ? [['Transport fee', amountText(amount.transport)]] : [])];
  const inputs = funding ? tableHtml('large', [['Input'], ['Available', true], ['Per unit', true], ['Required', true]], funding.map(({ symbol, required, available, shortfall }) =>
    `<tr>${cell('Input', `<span class="os-name">${workOrderIconHtml(symbol, 'os-icon')}<strong>${esc(buildingItemLabel(symbol))}</strong></span>`)}${cell('Available', `<span class="${shortfall === 0 ? 'is-good' : 'is-missing'}">${available == null ? '—' : stockText(available)}</span>`, true)}${cell('Per unit', num(required / amount.gross, 4), true)}${cell('Required', `<strong>${num(required, 3)}</strong>`, true)}</tr>`), '', { paged: false })
    : signing?.text && !signing.busy ? '' : waitHtml('Checking the building and your stock…');
  return { ...head, body: `${inputs}<div class="os-sum"><dl>${facts.map(([name, value, good]) => `<div><dt>${name}</dt><dd${good ? ' class="is-good"' : ''}>${value}</dd></div>`).join('')}</dl><div class="os-sign">${reviewActions()}</div></div>` };
}
// From the click on Sign until the result, only this box is on the screen.
function signingBox(amount) {
  const { picked, signing } = O;
  const { busy, sent, done } = signing;
  const ready = done && picked.finish ? humanizeInstant(new Date(picked.finish).toISOString(), { compactDate: true }) : null;
  const rows = [['You receive', `<span class="os-name">${workOrderIconHtml(O.symbol, 'os-icon')}${amountText(amount.net)} ${esc(itemName())}</span>`], ['Building', `<span class="os-name">${picked.rental?.owner ? esc(picked.rental.owner) : esc(picked.row?.building?.name || '')}${buildingBadge(picked)}</span>`],
    ...(ready ? [['Ready', esc(`${ready.local} (${ready.relative})`)]] : []),
    ...(done && deliversToRegion() ? [['Delivery to', esc(regionLabel(O.dest))]] : []), ...(done && amount.rent ? [[`Rental fee ${feeText(picked.rental.rent_int)}`, `${amountText(amount.rent)} ${esc(itemName())}`]] : [])];
  return outcomeHtml({ ...signing, tone: done ? 'good' : signing.stuck ? 'warn' : signing.tone === 'danger' ? 'bad' : 'wait', rows, clock: signing.timedOut ? checkClockHtml(signing.timedOut.until) : walletClockHtml(signing.asked),
    actions: done ? button('close', 'Done', { primary: true }) : busy ? '' : sent ? (signing.stuck ? button('close', 'Close') : '') : button('review-again', 'Check the order again') });
}
function reviewActions() {
  const { review, signing } = O;
  const preview = review?.preview;
  const unread = preview?.order_funding?.some(item => item.shortfall == null);
  const open = signing?.busy || signing?.sent ? [] : openOrders();
  drawnOpenOrders = openOrderIds();
  const problem = signing?.text || (unread ? 'Your stock could not be read.' : preview && !preview.order_ready ? 'You do not have enough of every input.' : preview?.signing_enabled === false ? 'Signing rented orders is switched off in this copy of Ceres.' : boardPlanningActive() ? 'Exit Board Planning to sign.' : open.length ? openOrderText(open) : '');
  const note = problem ? `<p role="status" class="is-missing">${esc(problem)}</p>` : '';
  const wallet = walletControlsHtml(undefined, null, { label: 'Log in to order' });
  if (unread || (!review && signing && !signing.busy)) return note + button('review-again', 'Try again');
  if (open.length && preview?.order_ready) return note + button('order-again', 'Order anyway');
  const ready = Boolean(preview?.order_ready && preview.signing_enabled !== false) && !signing?.busy && !boardPlanningActive() && walletReady();
  return `${note}<span class="wallet-sign-pair">${wallet}<button type="button" class="ceres-btn ceres-btn--primary" data-control-density="comfortable" data-control-case="commit" data-os-action="sign"${ready ? '' : ' disabled'}>${walletGateLabelHtml('Sign work order', !review && !signing)}</button></span>`;
}

function orderBody() {
  return { symbol: O.symbol, qty: O.gross ?? finalAmount(O.picked)?.gross, source_region_uid: O.source, ...(deliversToRegion() ? { dest_region_uid: O.dest } : {}) };
}

async function fetchPreview(limits = {}) {
  const { row, rental } = O.picked;
  if (row) return previewStagedWorkOrder({ deedUid: row.deed_uid, body: orderBody() }); // checks the queue as well
  const response = await fetch(playerQueryAppend('/api/work-orders/rental-preview'), {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ plot_id: rental.plot_id, ...orderBody(), ...limits }) });
  const preview = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof preview.detail === 'string' ? preview.detail : 'The check is unavailable. Try again.');
  return preview;
}

async function reviewOrder() {
  const serial = ++loadSerial;
  const order = O;
  const current = () => serial === loadSerial && order === O && O.step === 'review' && O.player === account();
  Object.assign(O, { review: null, notice: '', signing: null, gross: finalAmount(O.picked)?.gross ?? null });
  if (O.gross) O.picked = resizedChoice(O.picked, O.gross);
  render();
  if (!O.gross) return;
  try {
    const preview = await fetchPreview();
    if (!current()) return;
    // The fee and finish may have moved since the list was read. The screen always shows the terms that will be signed.
    const finish = Date.parse(preview.building?.finish);
    if (O.picked.rental && preview.building.rent_int > O.picked.rental.rent_int) O.notice = `The owner raised the fee from ${feeText(O.picked.rental.rent_int)} to ${feeText(preview.building.rent_int)}.`;
    else if (O.again?.fee != null && O.picked.rental?.plot_id === O.again.plotId && preview.building.rent_int > O.again.fee) O.notice = `The fee is now ${feeText(preview.building.rent_int)}. For your last order it was ${feeText(O.again.fee)}.`;
    else if (O.picked.rental && O.picked.finish && finish > O.picked.finish + LATER_MS) O.notice = 'It finishes later than the list said.';
    if (O.picked.rental) O.picked = { ...O.picked, rental: { ...O.picked.rental, ...preview.building }, finish: finish || O.picked.finish };
    // Another building can take another share. A repeated order keeps its size, so less can arrive. Never without saying so.
    if (O.net && (O.notice || keepsSize()) && reviewedAmount().net < O.quantity) O.notice = `${O.notice} Less than your minimum of ${num(O.quantity, 3)} arrives.`.trim();
    O.review = { preview };
  } catch (error) {
    if (!current()) return;
    O.signing = { tone: 'danger', text: error.message };
  }
  render();
}

async function signOrder() {
  const order = O;
  const { review, picked } = O;
  const body = orderBody();
  const player = O.player;
  if (!review || O.signing?.busy || O.signing?.sent || player !== account() || boardPlanningActive() || openOrders().length) return;
  const shown = () => order === O && O.step === 'review' && orderScreenIsOpen();
  const say = (text, state = {}) => { order.signing = { text, ...state }; if (shown()) render(); };
  // The outcome still reaches a player who closed the screen meanwhile.
  const finish = (text, state = {}) => { say(text, state); if (!shown()) stageToast(`${state.title}. ${text}`, !state.done); };
  // Closing the screen or changing the account before the wallet opens cancels the order.
  const cancelled = () => !shown() || O.review !== review || player !== account();
  if (!walletReady()) { say('Log in before signing.', { tone: 'danger' }); return; }
  say('Nothing is sent yet.', { busy: true, step: 0, title: 'Checking the building once more…' });
  let asked = false;
  let sent = false;
  try {
    // The reviewed fee and finish go along, so worse terms come back as a reason and never reach the wallet.
    const fresh = await fetchPreview(picked.rental ? { max_rent_int: review.preview.max_rent_int, max_end_date: review.preview.max_end_date } : {});
    const operations = fresh.chunks?.[0]?.operations;
    if (cancelled()) return;
    if (!operations?.length || fresh.key_tier !== 'Active' || fresh.account !== player
        || economicOperations(operations) !== economicOperations(review.preview.chunks[0].operations)) {
      throw new Error('The order terms or your stock changed. Check the order again.');
    }
    const { actionId } = await registerReview(player, operations, { reviewKey: picked.rental ? `rented-work-order:${picked.rental.plot_id}:${review.preview.max_end_date}` : `building:${picked.row.deed_uid}:place` });
    if (!actionId) throw new Error('Could not register the order for signing. Try again.');
    if (cancelled()) return;
    // Another tab may have sent an order meanwhile. This one has no row of its own yet.
    if (openOrders().length) { order.signing = null; render(); return; }
    asked = true;
    const ask = walletAsk('the order', 'Active');
    say(ask.text, { busy: true, step: 1, title: ask.title, asked: Date.now() });
    let txId = null;
    try {
      ({ txId } = await requestBroadcastThroughGate(player, operations, () => {}, 'Active', { actionId, reviewedWorkOrderApp: fresh.work_order_app }));
    } catch (error) {
      if (!error?.ambiguousBroadcast && !error?.inclusionUnobserved) throw error;
      txId = error.txId || null;
    }
    sent = true;
    const waiting = { sent, txId, step: 2, title: txId ? 'Order sent. Waiting for the game…' : 'Checking whether the order was sent…' };
    say(txId ? 'You can close this screen. Ceres tells you the result.' : CHECK_FIRST, waiting);
    const result = await confirmAction({ account: player, operations, txId, check: (id, { signal, operations: carried } = {}) => checkBuildingTransaction(player, carried || operations, id, signal),
      onUpdate: update => { if (update.state === 'pending' && update.timedOut) say(update.message, { ...waiting, step: 1, title: 'The request timed out', timedOut: update.timedOut });
        else if (update.state === 'pending' && update.message) say(`${update.message.replace(/[.…]?$/, '.')} ${CHECK_FIRST}`, waiting); } });
    if (result.state === 'confirmed') {
      invalidateWorkOrderQueues();
      balancesChanged({ player, assets: ['DEC', 'GRAIN', 'WOOD', 'STONE', 'IRON'], id: `building:${result.txId || txId}` });
      if (!BLUEPRINT_SYMBOL.test(order.symbol)) rememberWorkOrderQuantity(order.net ? order.quantity : minimumNetFor(order.quantity), player);
      finish('You find it in Harvest, Work Orders.', { sent, done: true, step: 3, title: 'Work order placed', txId: result.txId || txId });
      if (picked.row) {
        rememberBuildingOrderForm(picked.row.deed_uid, { symbol: order.symbol, qty: order.quantity, net: order.net, source: order.source, dest: order.dest }, player);
        try { rememberWorkOrder(player, picked.row.deed_uid, body); } catch { /* only Repeat last order needs it */ }
        await refreshConfirmedPlot(picked.row.deed_uid).catch(() => {});
      }
    } else if (result.state === 'refused') {
      finish(result.result?.op_outcomes?.find(op => op.outcome === 'refused')?.error || 'It gave no reason.', { tone: 'danger', step: 2, title: 'The game refused the order', txId: result.txId || txId });
    } else if (result.timedOut) finish('Check the order again to send it with the current terms.', { tone: 'danger', step: 1, title: 'Timed out, nothing was sent' });
    else finish(result.walletError ? `The wallet reported: ${result.walletError.replace(/[.\s]+$/, '')}.` : 'Nothing was ordered.', { tone: 'danger', step: 1, title: 'The order was not sent' });
  } catch (error) {
    if (!asked) order.review = null; // new terms need a new review
    if (asked || shown()) finish(sent ? CHECK_FIRST : error.message || 'Nothing was ordered.', { sent, tone: 'danger', step: sent ? 2 : asked ? 1 : 0, title: sent ? 'The order is not confirmed yet' : 'The order was not sent', stuck: sent });
  }
}

// Many orders at once: a split, or earlier orders again

const hoursUntil = moment => esc(fmtDuration(Math.max(0, (moment - serverNowMs()) / 3.6e6)));
const ownRow = order => BOARD?.plots.find(plot => String(plot.plot_id) === String(order.plotId));
const orderBadge = order => buildingBadge(ownRow(order) ? { row: ownRow(order) } : { rental: order.row });
const exact = value => value.toLocaleString('en-US', { maximumFractionDigits: 3 });
// The chosen region pays first; the others help where it runs short.
const payingRegions = first => ownRegions().map(region => region.id).sort((a, b) => (b === first) - (a === first) || usefulRegions().has(b) - usefulRegions().has(a));

function makePlans() {
  const now = serverNowMs();
  const dest = deliversToRegion() ? O.deliverTo ?? O.source : null;
  const offers = [...(O.offers || []).map(row => [row, true]), ...(O.rented ? O.rentals || [] : []).map(row => [row, false])];
  // Without a region of their own in the same place, nothing can be delivered there.
  const own = new Set(ownRegions().map(region => region.id));
  const candidates = offers.filter(([row]) => dest !== '' || own.has(String(row.region)))
    .map(([row, mine]) => splitCandidate(row, { now, dest, blueprint: isBlueprint(), prices: O.prices, own: mine, minHours: mine ? LEAST_HOURS.own : LEAST_HOURS.rented })).filter(Boolean);
  O.plans = splitPlans(candidates, { target: { amount: O.quantity, net: O.net }, regions: payingRegions(O.source), stock: O.stock, wallet: O.wallet, now });
  for (const plan of [O.plans.fast, O.plans.best, O.plans.cheap]) plan?.orders.forEach(order => { order.symbol = O.symbol; });
  O.planned = Date.now();
}
// Two names for the same plan would only be a riddle.
function planChoices() {
  const seen = new Set();
  return SPLIT_CHOICES.filter(([key]) => {
    const { orders, finish, cost } = O.plans[key];
    const same = [orders.length, Math.round(finish / 6e4), Math.round((cost || 0) * 10)].join();
    return !seen.has(same) && seen.add(same);
  });
}
function splitStep() {
  const head = { title: 'Split across buildings', text: `${O.net ? `To receive ${num(O.quantity, 3)}` : num(O.quantity, 3)} ${esc(itemName())}. ${deliversToRegion() ? '' : 'They go to your account.'}` };
  if (O.run) return { title: O.run.busy ? 'Sign the orders' : 'Split across buildings', text: '', body: runHtml() };
  const regions = ownRegions();
  const where = O.deliverTo ?? O.source;
  const delivery = !deliversToRegion() ? '' : `<select data-os="deliverTo" aria-label="Deliver to">${regions.map(region => `<option value="${esc(region.id)}"${region.id === where ? ' selected' : ''}>Deliver to ${esc(regionLabel(region.id))}</option>`).join('')}<option value=""${where === '' ? ' selected' : ''}>Leave in the building’s region, no transport fee</option></select>`;
  return { ...head, body: `<div class="os-line os-filters">${delivery}<label class="hm-check"><input type="checkbox" data-os="rented"${O.rented ? ' checked' : ''}>Use rented buildings</label><div class="os-line" role="group" aria-label="Plan" data-os-plans></div></div><div class="os-results" data-os-results></div>` };
}
// One short row of plans; the figures of the chosen one stand under the list.
function planButtons() {
  const choices = O.plans?.best ? planChoices() : [];
  return choices.length < 2 ? '' : choices.map(([key, name]) => `<button type="button" class="ceres-btn ceres-btn--choice" data-control-density="comfortable" data-os-pick data-os-plan="${key}" aria-pressed="${key === O.plan}">${name}: ${hoursUntil(O.plans[key].finish)}</button>`).join('');
}
function splitResults() {
  if (O.error) return failedHtml(O.error);
  if (!O.plans) return waitHtml('Checking every building and its queue…');
  if (O.plans.missing) return missingHtml(O.plans.missing);
  if (!planChoices().some(([key]) => key === O.plan)) O.plan = 'best';
  const plan = O.plans[O.plan];
  const sources = new Set(plan.orders.map(order => order.source)).size > 1;
  const rows = plan.orders.map(order => `<tr>${cell('Plot', orderBadge(order))}${cell('Owner', order.own ? '<strong>Yours</strong>' : esc(order.row.owner))}${sources ? cell('Inputs from', esc(regionLabel(order.source))) : ''}${cell('Order size', exact(order.gross), true)}${cell('You receive', `<strong>${amountText(order.amount.net)}</strong>`, true)}
    ${cell('Rental fee', order.own ? 'No fee' : feeText(order.rentInt), true)}${cell('Ready in', hoursUntil(order.finish), true)}</tr>`);
  return tableHtml('dense', [['Plot'], ['Owner'], ...(sources ? [['Inputs from']] : []), ['Order size', true], ['You receive', true], ['Rental fee', true], ['Ready in', true]], rows, 'orders', { taken: 100 })
    + manySum([['You receive', `${amountText(plan.net)} ${esc(itemName())}`, true], ['All ready in', hoursUntil(plan.finish)], ...(O.plans.priced ? [['Inputs worth', `${num(plan.cost, 0)} DEC`]] : [])], plan.orders);
}
function missingHtml({ most, buildings, short }) {
  const makeable = short.filter(({ symbol }) => products?.some(product => product.symbol === symbol && product.orderable));
  const reason = short.length ? short.map(({ symbol, required, held }) => `${esc(buildingItemLabel(symbol))}: you need ${num(Math.ceil(required * 100) / 100, 2)} and have ${stockText(held)}`).join('. ')
    : buildings ? 'The free queue slots and the limits of the owners do not leave room for the whole amount' : 'No building can take this order now';
  return `<div class="os-message" role="status"><p>${reason}.</p>${most > 0 ? `<p>You can ${O.net ? 'receive' : 'produce'} ${num(most, 2)} now.</p>` : ''}<div class="os-line">${most > 0 ? button('split-most', `Split ${num(most, 2)} instead`, { primary: true }) : ''}${
    makeable.map(({ symbol }) => `<button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-os-select data-os-make="${esc(symbol)}">Make ${esc(buildingItemLabel(symbol))} first</button>`).join('')}${O.rented ? '' : button('use-rented', 'Use rented buildings')}</div></div>`;
}

// Plans the list. Only loading it or a tick does that: the rows on the screen are exactly what "Sign" signs.
function planRepeats(ticked = null) {
  const agreed = new Set((O.chosen && O.rows || []).filter(row => row.raised && O.chosen.has(row.key)).map(row => row.key).concat(ticked || []));
  const list = rows => repeatPlan(O.earlier, { chosen: rows, regions: payingRegions(''), stock: O.stock, wallet: O.wallet, prices: O.prices, account: O.player, now: serverNowMs(), isBlueprint: symbol => BLUEPRINT_SYMBOL.test(symbol) });
  // At first everything is chosen that fits now, costs no higher fee, does not already run or wait, and was not moved elsewhere last time.
  O.chosen ||= new Set(list(null).filter(row => row.order && !row.raised && !row.wanted.open && !movedOn(row) && !justPlaced(row.key)).map(row => row.key));
  O.planned = Date.now();
  O.rows = list(O.chosen);
  // With other orders in the plan, one can fall back to a dearer building: a higher fee is only ever the player's own choice.
  for (let dearer; (dearer = O.rows.filter(row => row.raised && O.chosen.has(row.key) && !agreed.has(row.key))).length; O.rows = list(O.chosen)) dearer.forEach(row => O.chosen.delete(row.key));
}
// Said where the inputs do not come from the region that receives the order.
const otherSource = ({ source, dest }) => source !== dest && payingRegions('').length > 1 ? regionLabel(source) : '';
// The game's list can lag behind its own confirmation. What this page just placed is not ticked again meanwhile.
const placedAt = new Map();
const justPlaced = key => Date.now() - (placedAt.get(`${O.player}|${key}`) || 0) < 10 * 60 * 1000;
// An order that went to another building is in the list twice: where it stood before, and where it went.
const movesKey = player => `ceres:order-moved:v1:${player}`;
function readMoves(player) { try { return JSON.parse(localStorage.getItem(movesKey(player))) || {}; } catch { return {}; } }
function movedOn({ key, wanted }) {
  const later = O.earlier.find(order => repeatKey(order) === readMoves(O.player)[key]);
  return Boolean(later && later.id > wanted.id);
}
function rememberMove(order, player) {
  const to = repeatKey({ plot_id: order.plotId, symbol: order.symbol });
  for (const key of [order.key, to]) if (key) placedAt.set(`${player}|${key}`, Date.now());
  if (!order.key || order.key === to) return;
  try { localStorage.setItem(movesKey(player), JSON.stringify({ ...readMoves(player), [order.key]: to })); } catch { /* the list still shows both */ }
}
const chosenOrders = rows => rows.filter(row => row.order && O.chosen.has(row.key)).map(row => ({ ...row.order, key: row.key, earlier: row.wanted.id }));
function repeatStep() {
  const head = { title: 'Repeat orders', text: `Checked against every queue and your stock. Untick what you do not want.${O.notice ? ` <strong>${esc(O.notice)}</strong>` : ''}` };
  if (O.run) return { title: O.run.busy ? 'Sign the orders' : 'Repeat orders', text: '', body: runHtml() };
  return { ...head, body: '<div class="os-results" data-os-results></div>' };
}
function repeatResults() {
  if (O.error) return failedHtml(O.error);
  if (!O.earlier) return waitHtml('Checking every building and its queue…');
  if (!O.earlier.length) return `<div class="os-message"><p>You have no earlier orders yet.</p>${button('new-order', 'New work order', { primary: true })}</div>`;
  const { rows } = O;
  const reasonText = reason => reason.startsWith('short:') ? `Not enough ${buildingItemLabel(reason.slice(6))}` : reason;
  const shown = [...rows].sort((a, b) => Boolean(b.order) - Boolean(a.order));
  const line = entry => {
    const { key, wanted, order, reason, moved, instead, raised } = entry;
    const name = buildingItemLabel(wanted.symbol);
    const known = wanted.offers?.find(offer => offer.plot_id === wanted.plot_id);
    const original = ownRow({ plotId: wanted.plot_id });
    const badge = order ? orderBadge(order) : original ? buildingBadge({ row: original }) : known ? buildingBadge({ rental: known }) : '—';
    const notes = !order ? reasonText(reason) : [moved ? `Other building: ${reasonText(instead).toLowerCase()}` : '', raised ? `Fee was ${feeText(wanted.rent_int)}` : '', wanted.open ? `${wanted.open} already in a queue` : '', movedOn(entry) ? 'Went to another building last time' : !wanted.open && justPlaced(key) ? 'Just placed' : '', otherSource(order) ? `Inputs from ${otherSource(order)}` : ''].filter(Boolean).join('. ');
    return `<tr class="${order ? '' : 'is-unavailable'}">${cell('Repeat', `<input type="checkbox" data-os="chosen" value="${esc(key)}" aria-label="Repeat ${esc(`${exact(wanted.qty)} ${name}`)}"${order && O.chosen.has(key) ? ' checked' : ''}${order || O.chosen.has(key) ? '' : ' disabled'}>`)}${cell('Order', `<span class="os-name">${workOrderIconHtml(wanted.symbol, 'os-icon')}<strong>${exact(wanted.qty)} ${esc(name)}</strong></span>`)}${cell('Plot', badge)}
      ${cell('Owner', order?.own ?? wanted.own ? '<strong>Yours</strong>' : esc(order?.row.owner || wanted.owner))}${cell('Note', notes ? `<span${order ? '' : ' class="is-missing"'}>${esc(notes)}</span>` : '')}${cell('Rental fee', !order ? '—' : order.own ? 'No fee' : feeText(order.rentInt), true)}${cell('Ready in', order ? hoursUntil(order.finish) : '—', true)}</tr>`;
  };
  const orders = chosenOrders(rows), able = rows.filter(row => row.order);
  const all = able.length > 0 && able.every(row => O.chosen.has(row.key));
  return tableHtml('dense', [['<span class="sr-only">Repeat</span>'], ['Order'], ['Plot'], ['Owner'], ['Note'], ['Rental fee', true], ['Ready in', true]], shown.map(line), 'orders', { taken: 100 })
    + manySum([['All ready in', orders.length ? hoursUntil(Math.max(...orders.map(order => order.finish))) : '—']], orders, button(all ? 'choose-none' : 'choose-all', all ? 'Select none' : 'Select all', { disabled: !able.length }));
}

// The figures under the list, and the signature. The server checks every order again right before each approval.
function manySum(facts, orders, extra = '') {
  const approvals = approvalsFor(orders.length);
  const open = openOrders();
  drawnOpenOrders = openOrderIds();
  const problem = boardPlanningActive() ? 'Exit Board Planning to sign.' : open.length ? openOrderText(open) : '';
  const ready = orders.length && !problem && walletReady();
  const sign = open.length && !boardPlanningActive() ? button('order-again', 'Order anyway')
    : `<span class="wallet-sign-pair">${walletControlsHtml(undefined, null, { label: 'Log in to order' })}<button type="button" class="ceres-btn ceres-btn--primary" data-control-density="comfortable" data-control-case="commit" data-os-action="sign-many"${ready ? '' : ' disabled'}>${walletGateLabelHtml(`Sign ${orders.length} ${orders.length === 1 ? 'order' : 'orders'}`, false)}</button></span>`;
  return `<div class="os-sum"><dl>${[...facts, ['Approvals', approvals]].map(([name, value, good]) => `<div><dt>${name}</dt><dd${good ? ' class="is-good"' : ''}>${value}</dd></div>`).join('')}</dl><div class="os-sign">${problem ? `<p role="status" class="is-missing">${esc(problem)}</p>` : ''}${extra}${sign}</div></div>`;
}

function runHtml() {
  const { run } = O;
  const approval = Math.floor(run.at / ORDERS_PER_APPROVAL);
  const together = run.items.slice(approval * ORDERS_PER_APPROVAL, (approval + 1) * ORDERS_PER_APPROVAL);
  const amount = order => exact(order.gross), name = order => buildingItemLabel(order.symbol);
  const items = run.items.map(({ id, order, state, text, txId }) => ({ id, state, icon: workOrderIconHtml(order.symbol, ''), amount: amount(order), name: name(order), place: orderBadge(order), txId,
    label: !run.busy && text ? text : approvalsFor(run.items.length) > 1 ? `Approval ${Math.floor(id / ORDERS_PER_APPROVAL) + 1} of ${approvalsFor(run.items.length)}` : 'Work order',
    facts: [['You receive', esc(num(order.amount.net, 3))], ['Ready', esc(humanizeInstant(new Date(order.finish).toISOString(), { compactDate: true }).local)], ...(order.own ? [] : [['Rental fee', feeText(order.rentInt)]]), ...(otherSource(order) ? [['Inputs from', esc(otherSource(order))]] : []), ...(order.dest ? [['Delivery to', esc(regionLabel(order.dest))]] : [])],
    parts: run.busy && together.length > 1 ? together.map(item => ({ icon: workOrderIconHtml(item.order.symbol, ''), name: `${amount(item.order)} ${name(item.order)}`, what: item.order.own ? 'Your building' : item.order.row.owner, place: orderBadge(item.order) })) : [] }));
  const rest = unplaced(run).length;
  const link = transactionLinkHtml(run.items[run.at].txId);
  const foot = run.busy ? '' : `<div class="os-line">${link}${rest ? button('plan-rest', `Plan the other ${rest === 1 ? 'order' : `${rest} orders`} again`) : ''}${button('close', 'Done', { primary: true })}</div>`;
  return `<div class="os-run">${signingRunHtml({ items, at: run.at, title: run.title, text: run.text, tone: run.tone, step: run.step, busy: run.busy, clock: run.timedOut ? checkClockHtml(run.timedOut.until) : walletClockHtml(run.asked) })}</div>${foot}`;
}

async function signMany() {
  const order = O;
  const player = O.player;
  const orders = O.many === 'split' ? O.plans?.[O.plan]?.orders : chosenOrders(O.rows || []);
  if (!orders?.length || O.run || player !== account() || boardPlanningActive() || !walletReady() || openOrders().length) return;
  const run = newRun(orders, { player, plannedAt: O.planned });
  O.run = run;
  const shown = () => order === O && orderScreenIsOpen() && O.run === run;
  render();
  const touched = new Set();
  let over = false;   // results can still arrive after that
  const nonceOf = operation => { try { return JSON.parse(operation[1].json).n; } catch { return null; } };
  await signRun(run, {
    otherOrder: nonces => { const other = openOrders().filter(row => !row.operations.some(operation => nonces.has(nonceOf(operation)))); return other.length ? openOrderText(other) : ''; },
    itemName: buildingItemLabel,
    stillOpen: () => shown() && player === account() && !boardPlanningActive(),
    draw: () => { if (shown()) render(); else if (over) stageToast(`${run.title}. ${run.text}`, run.tone === 'bad'); },
    placed: ({ order: placed, txId }) => {
      rememberMove(placed, player);
      invalidateWorkOrderQueues();
      balancesChanged({ player, assets: ['DEC', 'GRAIN', 'WOOD', 'STONE', 'IRON'], id: `building:${txId}` });
      const row = placed.own && ownRow(placed);
      if (!row) return;
      if (over) refreshConfirmedPlot(row.deed_uid).catch(() => {}); else touched.add(row.deed_uid);
      try { rememberWorkOrder(player, row.deed_uid, { symbol: placed.symbol, qty: placed.gross, source_region_uid: placed.source, ...(placed.dest ? { dest_region_uid: placed.dest } : {}) }); } catch { /* only Repeat last order needs it */ }
    } });
  over = true;
  // The outcome still reaches a player who closed the screen meanwhile.
  if (!shown()) stageToast(`${run.title}. ${run.text}`, run.tone === 'bad');
  for (const deed of touched) await refreshConfirmedPlot(deed).catch(() => {});
}
// What was sent counts as ordered, also while its result is open.
function planRest() {
  const { run } = O;
  const missing = unplaced(run);
  O.run = null;
  if (O.many === 'repeat') { Object.assign(O, { earlier: null, keep: new Set(missing.map(item => item.order.earlier)) }); loadRepeats(); return; }
  const left = missing.reduce((sum, { order }) => sum + (O.net ? order.amount.net : order.gross), 0);
  O.quantity = Math.min(O.quantity, O.net ? Math.ceil(left * 100 - 1e-6) / 100 : Math.round(left * 1000) / 1000);
  redraw();
  loadSplit();
}
// Opens the same screen for an input that is missing.
function makeInput(symbol) {
  const wanted = O.plans.missing.short.find(item => item.symbol === symbol);
  const card = itemCards(products).find(item => item.items.some(product => product.symbol === symbol));
  const amount = Math.ceil((wanted.required - wanted.held) * 100) / 100;
  Object.assign(O, { step: card.items.length > 1 ? 'level' : 'item', many: '', card, plans: null, deliverTo: null });
  chooseItem(symbol);
  Object.assign(O, { quantity: BLUEPRINT_SYMBOL.test(symbol) ? Math.max(1, amount) : amount, net: true });
}

// Loading

async function loadProducts() {
  if (products) return;
  const response = await fetch('/api/work-orders/catalogue');
  const data = await response.json().catch(() => ({}));
  if (!response.ok || !Array.isArray(data.products)) throw new Error('Could not load the items.');
  products = data.products;
}

// Runs one read for the current step. A newer step, order or player makes its answer worthless.
async function load(step, read) {
  const serial = ++loadSerial;
  const order = O;
  O.error = '';
  render();
  try { await read(() => serial === loadSerial && order === O && O.step === step && O.player === account()); }
  catch (error) { if (serial !== loadSerial || order !== O) return; O.error = error.message || 'The game could not be read.'; }
  if (serial === loadSerial && order === O && O.step === step) render();
}
const loadItems = () => load('item', loadProducts);
// Inputs that the account holds count in every region the game listed.
const withWallet = stock => stock && Object.fromEntries(Object.entries(stock).map(([id, row]) => [id, { ...row, ...O.wallet }]));
const loadStock = step => load(step, async current => {
  if (step === 'origin') { O.stock = null; render(); }
  const response = await fetch(playerQueryAppend(`/api/work-orders/stock${step === 'origin' ? `?${new URLSearchParams({ symbol: O.symbol })}` : ''}`), { cache: 'no-store' });
  const data = await response.json().catch(() => ({}));
  if (!response.ok || !data.stock) throw new Error('Your regional stock could not be read.');
  if (!current()) return;
  O.wallet = data.wallet || {};
  O.stock = withWallet(data.stock);
});
const loadSplit = () => load('split', async current => {
  Object.assign(O, { plans: null, offers: undefined, rentals: null });
  const query = new URLSearchParams({ symbol: O.symbol, qty: String(orderAmount().gross) });
  const response = await fetch(playerQueryAppend(`/api/work-orders/buildings?${query}`), { cache: 'no-store' });
  const data = await response.json().catch(() => ({}));
  if (!response.ok || !data.buildings) throw new Error('The game’s building list could not be read.');
  if (!current()) return;
  Object.assign(O, { offers: data.buildings, rentals: data.rentals, prices: data.prices, stock: withWallet(data.stock) || O.stock });
  makePlans();
});
// `O.keep` names the earlier orders to list and tick again, by their ids: another order of the same building is not the same order.
// It stays until the screen is opened again, so "Try again" after a failed read asks for the same ones.
const loadRepeats = () => load('repeat', async current => {
  const { keep } = O;
  Object.assign(O, { earlier: null, rows: null, chosen: null, notice: '' });
  const [response] = await Promise.all([fetch(playerQueryAppend(`/api/work-orders/repeats${keep?.size ? `?keep=${[...keep].join()}` : ''}`), { cache: 'no-store' }), loadProducts()]);
  const data = await response.json().catch(() => ({}));
  if (!response.ok || !Array.isArray(data.orders)) throw new Error(typeof data.detail === 'string' ? data.detail : 'Your earlier orders could not be read.');
  if (!data.stock) throw new Error('Your regional stock could not be read.');
  if (!current()) return;
  Object.assign(O, { earlier: data.orders, wallet: data.wallet || {}, prices: data.prices });
  O.stock = withWallet(data.stock);
  if (keep) {
    O.chosen = new Set(O.earlier.filter(order => keep.has(order.id)).map(repeatKey));
    const lost = keep.size - O.chosen.size;
    if (lost) O.notice = `${lost} ${lost === 1 ? 'order is' : 'orders are'} no longer in the list.`;
  }
  planRepeats();
});
const loadBuildings = () => load('building', async current => {
  const order = O;
  Object.assign(O, { offers: undefined, rentals: null, listed: null, queues: new Map() });
  render();
  const query = new URLSearchParams({ symbol: O.symbol, qty: String(orderAmount().gross) });
  const data = await fetch(playerQueryAppend(`/api/work-orders/buildings?${query}`), { cache: 'no-store' })
    .then(response => response.ok ? response.json() : null).catch(() => null);
  if (!current()) return;
  O.offers = data?.buildings || null; // null: the own buildings stay selectable, and the last step checks everything again
  O.rentals = data?.rentals || null;
  O.prices = data?.prices;
  O.stock = withWallet(data?.stock) || O.stock;
  redraw(); // the region filter now knows every offered region
  if (!O.offers) return;
  // The game leaves full buildings out of its list; their own queue tells why they are missing.
  const missing = currentChoices().own.filter(choice => choice.reason === 'Checking the queue…');
  missing.slice(MAX_QUEUE_READS).forEach(({ row }) => order.queues.set(row.deed_uid, null));
  await Promise.all(missing.slice(0, MAX_QUEUE_READS).map(async ({ row }) => {
    let used = null;
    try { used = (await refreshWorkOrderQueue(row.deed_uid, { force: true, wholePlot: true })).filter(item => [2, 3].includes(item.status)).length; } catch { /* shown as unreadable */ }
    order.queues.set(row.deed_uid, used);
  }));
});

// The same order in the same rented building, straight to its last step. The game does not tell which region paid for the
// inputs, so the first own region that has enough does: where the product goes, then where the player has buildings.
const loadAgain = () => load('review', async current => {
  const { symbol, qty, dest_region_uid: dest, plotId, rental } = O.again;
  await loadProducts();
  const query = new URLSearchParams({ symbol, qty: String(qty) });
  const [stock, list] = await Promise.all([`stock?${new URLSearchParams({ symbol })}`, `buildings?${query}`].map(async path => {
    const response = await fetch(playerQueryAppend(`/api/work-orders/${path}`), { cache: 'no-store' });
    if (!response.ok) throw new Error('The game’s building list or your stock could not be read.');
    return response.json();
  }));
  if (!current()) return;
  const card = itemCards(products).find(item => item.items.some(product => product.symbol === symbol));
  Object.assign(O, { card, symbol, quantity: qty, net: false, wallet: stock.wallet || {}, offers: list.buildings, rentals: list.rentals, prices: list.prices });
  O.stock = withWallet(stock.stock);
  const useful = usefulRegions();
  const regions = ownRegions().sort((a, b) => (b.id === dest) - (a.id === dest) || useful.has(b.id) - useful.has(a.id));
  const choiceFrom = region => { O.source = region.id; return currentChoices().rented.find(choice => choice.rental.plot_id === plotId); };
  const paying = regions.find(region => choiceFrom(region)?.reason === '') || regions[0];
  const choice = paying && choiceFrom(paying);
  if (choice?.reason === '') {
    O.picked = choice;
    O.dest = regions.some(region => region.id === dest) ? dest : '';
    go(deliversToRegion() && !O.dest ? 'deliver' : 'review');
    return;
  }
  go('building');
  O.hint = `${rental.plot ? `Plot ${formatPlotLabel(rental.plot)}` : `The building of ${rental.owner}`} cannot take this order now${choice?.reason ? `: ${choice.reason}` : ''}.`;
  redraw();
});

// Showing a step

const STEPS = { item: itemStep, level: levelStep, origin: originStep, quantity: quantityStep, building: buildingStep, deliver: deliverStep, review: reviewStep, split: splitStep, repeat: repeatStep };
// Steps whose filters stay while only the list below them changes.
const RESULTS = { item: itemResults, building: buildingResults, split: splitResults, repeat: repeatResults };

function render() {
  if (!orderScreenIsOpen()) return;
  const { title, text, body, many = false } = STEPS[O.step]();
  const locked = Boolean(O.signing?.busy || O.signing?.sent || O.run);
  screenPart('#order-screen-title').textContent = `${O.signing?.done || O.many === 'repeat' || O.run ? '' : `${stepNumber(O.step)}. `}${title}`;
  screenPart('[data-os-text]').innerHTML = text;
  screenPart('[data-os-back]').innerHTML = O.step === 'item' || O.step === 'repeat' || O.signing?.done || (O.run && !O.run.busy) || (O.step === 'review' && !O.picked) ? '' : button('back', 'Back', { disabled: locked });
  const main = screenPart('.os-main');
  // An open filter list or the typed number must survive an answer that arrives meanwhile.
  if (main.dataset.step === O.step && screenPart('[data-os-results]') && !O.run) { showResults(); return; }
  main.dataset.step = O.step;
  main.classList.toggle('has-many', many);
  main.innerHTML = body;
  if (screenPart('[data-os-results]')) { initSelects(); showResults(); }
  if (O.step === 'quantity') showQuantity();
  keepFocus();
}
function showResults() {
  screenPart('[data-os-results]').innerHTML = RESULTS[O.step]();
  if (O.step === 'split') screenPart('[data-os-plans]').innerHTML = planButtons();
  keepFocus();
}

function initSelects() {
  initStepSelects(document.getElementById('order-screen-overlay'), select => select.dataset.os === 'elements'
    ? { decorateOption: value => value && { icon: splinterIconHtml(value, false, { decorativeImage: true }) } } : {});
}

// Redrawing can remove the control that was just used; the keyboard then continues inside the screen.
function keepFocus() {
  const overlay = document.getElementById('order-screen-overlay');
  if (overlay && !overlay.hidden && !overlay.contains(document.activeElement)) screenPart('#order-screen-title').focus();
}

function go(step) {
  loadSerial += 1;
  Object.assign(O, { step, page: 0, error: '', gross: null, hint: '', ...(step === 'split' ? { plan: 'best' } : step === 'quantity' ? { many: '' } : {}) });
  if (step === 'quantity' && O.again && !O.again.amountShown) {
    // A repeated order has a fixed size. Its amount opens as the minimum it brings, so the box is preselected here too.
    // Without a building it is what the last order brought, with the fee and transport of that building.
    O.again.amountShown = true;
    const { fee, plotId, dest_region_uid: lastDest } = O.again;
    const region = O.picked ? placeOf(O.picked).region : O.rentals?.find(rental => rental.plot_id === plotId)?.region;
    const dest = O.picked ? O.dest : lastDest;
    const minimum = minimumNetFor(O.quantity, { blueprint: isBlueprint(), rentInt: O.picked ? O.picked.rental?.rent_int || 0 : fee || 0,
      transported: Boolean(region && dest) && deliversToRegion() && String(dest) !== String(region) });
    if (minimum !== null) {
      O.again.asked = minimum;
      Object.assign(O, { quantity: minimum, net: true });
    }
  }
  if (step === 'origin' || step === 'level') loadStock(step);
  else if (step === 'building') loadBuildings();
  else if (step === 'split') loadSplit();
  else if (step === 'review') reviewOrder();
  else render();
  screenPart('.os-main').scrollTop = 0;
  if (step === 'quantity') { const input = screenPart('[data-os="quantity"]'); input.focus(); input.select(); }
  // The region that saves the transport fee is preselected: Enter takes it.
  else (step === 'deliver' && screenPart('[data-os-dest].ceres-btn--primary') || screenPart('#order-screen-title')).focus();
}
const goOn = () => go(steps()[steps().indexOf(O.step) + 1]);

function onChange(event) {
  const field = event.target.dataset.os;
  if (!field) return;
  if (field === 'net') {
    // The box changes what the number means, never the size of the order.
    if (event.type === 'input') return;
    const size = orderAmount()?.gross;
    O.net = event.target.checked;
    const minimum = !size || !O.net ? null : size === O.again?.qty && O.symbol === O.again.symbol && O.again.asked ? O.again.asked : minimumNetFor(size, { blueprint: isBlueprint() });
    if (size) Object.assign(O, minimum == null ? { net: false, quantity: size } : { quantity: minimum });   // some blueprint sizes have no exact minimum
    event.target.checked = O.net;
    screenPart('[data-os="quantity"]').value = String(O.quantity ?? '');
    showQuantity();
    return;
  }
  if (field === 'quantity') { O.quantity = event.target.valueAsNumber; showQuantity(); return; }
  if (event.type === 'input') return;
  if (field === 'chosen') {
    O.chosen[event.target.checked ? 'add' : 'delete'](event.target.value);
    planRepeats(event.target.checked ? event.target.value : null);
    showResults();
    screenPart(`[data-os="chosen"][value="${CSS.escape(event.target.value)}"]`)?.focus();
    return;
  }
  if (field in toggleOwnerFilter({}, '', false)) {
    Object.assign(O, toggleOwnerFilter(O, field, event.target.checked));
    for (const [name] of BUILDING_CHECKS) screenPart(`[data-os="${name}"]`).checked = O[name];
  } else O[field] = event.target.multiple ? selectValues(event.target) : event.target.type === 'checkbox' ? event.target.checked : event.target.value;
  O.page = 0;
  savePrefs();
  if (O.step === 'split' && O.offers) makePlans();
  showResults();
}

function chooseItem(symbol) {
  const wasBlueprint = isBlueprint();
  if (symbol !== O.symbol) Object.assign(O, { symbol, source: '', dest: '', picked: null });
  // One blueprint is the usual order; the amount of the last order only suits resources.
  if (isBlueprint() && !wasBlueprint) Object.assign(O, { quantity: 1, net: true });
  else if (!isBlueprint() && wasBlueprint) Object.assign(O, { quantity: lastWorkOrderQuantity(), net: true });
  goOn();
}

const ACTIONS = {
  close: closeOrderScreen,
  back: () => go(steps()[steps().indexOf(O.step) - 1]),
  sign: () => signOrder(),
  'review-again': () => reviewOrder(),
  'order-again': () => { openOrders().forEach(row => O.repeats.add(row.id)); render(); },
  split: () => { O.many = 'split'; go('split'); },
  'split-most': () => { O.quantity = O.plans.missing.most; redraw(); loadSplit(); },
  'use-rented': () => { O.rented = true; savePrefs(); makePlans(); redraw(); },
  'choose-all': () => { O.rows.forEach(row => { if (row.order) O.chosen.add(row.key); }); planRepeats(); showResults(); },
  'choose-none': () => { O.chosen.clear(); planRepeats(); showResults(); },
  'sign-many': () => { signMany().catch(error => stageToast(error.message, true)); },
  'plan-rest': planRest,
  'new-order': () => { openOrderScreen().catch(error => stageToast(error.message, true)); },
  'load-again': () => ({ item: loadItems, origin: () => loadStock('origin'), building: loadBuildings, split: loadSplit, repeat: loadRepeats, review: loadAgain })[O.step](),
  'page-back': () => { O.page -= 1; render(); },
  'page-next': () => { O.page += 1; render(); },
  'clear-item-filters': () => { Object.assign(O, { groups: [], types: [], buildings: [], page: 0 }); savePrefs(); redraw(); },
  'clear-building-filters': () => { Object.assign(O, NO_BUILDING_FILTERS, { page: 0 }); redraw(); },
};
function redraw() {
  delete screenPart('.os-main').dataset.step;
  render();
}

function onClick(event) {
  const chosen = event.target.closest('button:not(:disabled)')?.dataset;
  if (!chosen) return;
  if (chosen.osCard) {
    O.card = itemCards(products).find(card => card.key === chosen.osCard);
    if (O.card.items.length > 1) go('level'); else chooseItem(O.card.items[0].symbol);
  } else if (chosen.osPlan) { Object.assign(O, { plan: chosen.osPlan, page: 0 }); showResults(); screenPart(`[data-os-plan="${O.plan}"]`)?.focus(); }
  else if (chosen.osMake) makeInput(chosen.osMake);
  else if (chosen.orderRunItem) { O.run.at = Number(chosen.orderRunItem); render(); }
  else if (chosen.osLevel) chooseItem(chosen.osLevel);
  else if (chosen.osSource) { O.source = chosen.osSource; goOn(); }
  else if (chosen.osDest) { O.dest = chosen.osDest; goOn(); }
  else if (chosen.osOwn || chosen.osRent) {
    const { own, rented } = currentChoices();
    O.picked = chosen.osOwn ? own.find(choice => choice.row.deed_uid === chosen.osOwn) : rented.find(choice => String(choice.rental.plot_id) === chosen.osRent);
    O.dest = '';
    if (O.picked) goOn();
  } else if (chosen.osAction && chosen.osAction !== 'quantity') ACTIONS[chosen.osAction]();
}
function onSubmit(event) {
  event.preventDefault();
  if (O.step === 'quantity' && !quantityProblem()) goOn();
}

function ensureOverlay() {
  let overlay = document.getElementById('order-screen-overlay');
  if (overlay) return overlay;
  overlay = buildStepScreen('order-screen', { onClose: closeOrderScreen, onClick, onSubmit, onChange });
  let frame = 0;
  // Only paged lists depend on the window's size.
  window.addEventListener('resize', () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(() => { if (O.step !== 'quantity') render(); }); });
  // Other actions update these rows too. Redrawing for them would close an open wallet box.
  subscribeAll(() => { if (orderScreenIsOpen() && ['review', 'split', 'repeat'].includes(O.step) && !O.run && !O.signing?.busy && !O.signing?.sent && openOrderIds() !== drawnOpenOrders) render(); });
  window.addEventListener('ceres:wallet-changed', () => {
    if (O.run) { if (O.run.asked) { O.run.text = [O.run.text.match(/^Approval \d+ of \d+/)?.[0], walletAsk('', 'Active').text].filter(Boolean).join('. '); render(); } return; }
    if (O.step === 'split' || O.step === 'repeat') { render(); return; }
    if (O.step !== 'review') return;
    if (!O.signing?.busy) { render(); return; }
    // Only the text changes ("HiveAuth has the request"): the wallet box beside it keeps its open code.
    const text = O.signing.asked && overlay?.querySelector('.os-outcome-body > p');
    if (text) text.textContent = O.signing.text = walletAsk('the order', 'Active').text;
  });
  return overlay;
}

export function orderScreenIsOpen() {
  return document.getElementById('order-screen-overlay')?.hidden === false;
}

export function closeOrderScreen() {
  loadSerial += 1;
  const overlay = document.getElementById('order-screen-overlay');
  if (overlay) overlay.hidden = true;
  document.documentElement.classList.remove('ceres-order-screen-open');
  if (returnFocus?.isConnected) returnFocus.focus();
  returnFocus = null;
}

/* * Reads what the first step needs before it is asked for, so that it opens complete. */
export function prepareOrderScreen() {
  return Promise.all([stepScreenStyles(), loadProducts().catch(() => {})]);
}

/* * Opens on the first step, with `again` (an earlier order in a rented building) on the last one, or with `many` on the list of all earlier orders. */
export async function openOrderScreen(again = null, { many = false } = {}) {
  if (boardPlanningActive()) throw new Error('Exit Board Planning to place a live work order.');
  if (!BOARD?.plots) throw new Error('Open your board first.');
  await stepScreenStyles();
  returnFocus = document.activeElement;
  O = freshOrder();
  O.player = account();
  O.quantity = lastWorkOrderQuantity();
  if (again) Object.assign(O, { step: 'review', again: { ...again, fee: again.rental.fee_percent == null ? null : Math.round(again.rental.fee_percent * 10) } });
  if (many) Object.assign(O, { step: 'repeat', many: 'repeat' });
  ensureOverlay().hidden = false;
  document.documentElement.classList.add('ceres-order-screen-open');
  delete screenPart('.os-main').dataset.step;
  await (many ? loadRepeats() : again ? loadAgain() : loadItems());
}

window.addEventListener('ceres:player-changed', closeOrderScreen);
