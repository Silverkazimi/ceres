// Rent settings of many buildings at once, a step of the Rent settings screen: one list of every building, one line of new
// values, one review. A building only changes what the player filled in; an empty field leaves that setting alone.
import { buildingArtPath } from './art.js';
import { playerQueryAppend } from './board.js';
import { boardPlanningActive } from './board-planning.js';
import { requestBroadcastThroughGate } from './broadcast-gate.js';
import { plotBadgeHtml } from './checkout.js';
import { selectValues } from './customSelect.js';
import { esc, num } from './format.js';
import { confirmAction, registerReview } from './shared-confirmer.js';
import { signingRunHtml, transactionLinkHtml } from './signing-run.js';
import { stageToast } from './staging.js';
import { cell, initStepSelects, multiHtml, pagedTable } from './step-screen.js';
import { checkClockHtml, walletAsk, walletClockHtml, walletControlsHtml, walletGateLabelHtml, walletReady } from './wallet.js';
import { checkBuildingTransaction } from './worksite.js';

const BUILDINGS_PER_READ = 50;   // the server's MAX_BUILDINGS_PER_TABLE_READ
const PLOTS_PER_GROUP = 50, GROUPS_PER_APPROVAL = 4;
const MOST_BUILDINGS = 200;
const READ_BACKS = [0, 1500, 3000, 5000];
const TINY_HOURS = [2, 4, 6];
// One piece takes about the same time in every order of these buildings, so a minimum stops short orders and nothing else.
// In the others the items differ up to a hundredfold, and blueprints are ordered one by one.
const TINY_TYPES = ['Mill', 'Blast Furnace', 'Sawmill', 'Foundry'];
const NAMES = { rentable: 'Rent out', fee: 'Rental fee', min_items: 'Smallest order', max_items: 'Largest order', max_hours: 'Longest order' };
const TEXTS = { rentable: value => value ? 'Yes' : 'No', fee: value => `${num(value / 10, 1)}%`, min_items: value => `${num(value, 0)} ${value === 1 ? 'item' : 'items'}`, max_items: value => `${num(value, 0)} items`, max_hours: value => `${num(value, 0)} hours` };
// The names on the wire, as fides_land/ops.py writes them.
const WIRE = { rentable: ['is_rentable', value => value], fee: ['rent_percent', value => (value / 1000).toFixed(3)], min_items: ['min_items_in_work_order', value => value],
  max_items: ['max_items_in_work_order', value => value], max_hours: ['max_work_order_hours', value => value] };

// Rules, without a page

/* * The number of items that keeps a building busy for `hours`, rounded down to a plain number so that many buildings share one. */
export function minimumFor(hours, itemHours) {
  if (!(hours > 0) || !(itemHours > 0)) return null;
  const exact = Math.floor(hours / itemHours + 1e-9);
  if (exact < 1) return 1;
  const power = 10 ** Math.floor(Math.log10(exact));
  const plain = [8, 6, 5, 4, 3, 2, 1.5, 1].map(step => step * power).find(value => value <= exact && Number.isInteger(value));
  return Math.min(100000, plain || exact);
}

/* * Orders of other players that are shorter than `hours`. */
export const tinyOrders = (work, hours) => (work?.orders || []).filter(order => !order.mine && order.hours < hours - 1e-6).length;
const isFull = work => Boolean(work?.slots && work.orders.length >= work.slots);

/* * What the filled-in values make of one building: { wanted, changes, problem }. */
export function newSettings(now, work, form) {
  const wanted = { ...now };
  if (form.rent) wanted.rentable = form.rent === 'on';
  if (form.fee != null) wanted.fee = Math.round(form.fee * 10);
  if (form.max != null) wanted.max_items = form.max;
  if (form.hours != null) wanted.max_hours = form.hours;
  let problem = '';
  if (form.min != null) {
    const least = form.unit === 'hours' ? minimumFor(form.min, work?.item_hours) : form.min;
    if (least == null) problem = 'Speed unknown';
    // A limit in hours protects a building. It never loosens what the maintainer already set.
    else wanted.min_items = form.unit === 'hours' ? Math.max(now.min_items, least) : least;
  }
  if (!problem && wanted.min_items > wanted.max_items && (wanted.min_items !== now.min_items || wanted.max_items !== now.max_items)) problem = 'Above its largest';
  const changes = Object.fromEntries(Object.keys(NAMES).filter(name => wanted[name] !== now[name]).map(name => [name, wanted[name]]));
  return { wanted, changes: problem ? {} : changes, problem };
}

/* * What is wrong with the filled-in values, or ''. */
export function formProblem({ fee, min, unit, max, hours }) {
  const whole = (value, low, high) => Number.isInteger(value) && value >= low && value <= high;
  if (fee != null && !(fee >= 0 && fee <= 50 && Math.abs(fee * 10 - Math.round(fee * 10)) < 1e-6)) return 'Enter a fee from 0 to 50%, with at most one decimal.';
  if (min != null && unit === 'hours' && !(min > 0 && min <= 720)) return 'Enter up to 720 hours for the smallest order.';
  if (min != null && unit !== 'hours' && !whole(min, 1, 100000)) return 'Enter whole numbers from 1 to 100,000 items.';
  if (max != null && !whole(max, 1, 100000)) return 'Enter whole numbers from 1 to 100,000 items.';
  if (min != null && max != null && unit !== 'hours' && min > max) return 'The smallest order cannot be above the largest.';
  return hours == null || whole(hours, 24, 8760) ? '' : 'Enter 24 to 8,760 hours for the longest order.';
}

/* * Buildings that get the same new values, the largest group first. `list` holds { plotId, changes }. */
export function groupChanges(list) {
  const groups = new Map();
  for (const { plotId, changes } of list) {
    if (!Object.keys(changes).length) continue;
    const key = JSON.stringify(changes);
    if (!groups.has(key)) groups.set(key, { changes, plots: [] });
    groups.get(key).plots.push(plotId);
  }
  return [...groups.values()].sort((a, b) => b.plots.length - a.plots.length).flatMap(({ changes, plots }) => {
    const sorted = plots.toSorted((a, b) => a - b); // the server cuts a large group at the same places
    return Array.from({ length: Math.ceil(sorted.length / PLOTS_PER_GROUP) }, (_, at) => ({ changes, plots: sorted.slice(at * PLOTS_PER_GROUP, (at + 1) * PLOTS_PER_GROUP) }));
  });
}

/* * Whether these operations change the reviewed buildings to the reviewed values and nothing else. Answers the plots, or null. */
export function reviewedPlots(operations, reviewed, player) {
  const plots = [];
  for (const [kind, body] of operations || []) {
    let sent;
    try { sent = JSON.parse(body.json); } catch { return null; }
    const { plot_ids: ids, app, n, ...values } = sent;
    if (kind !== 'custom_json' || body.id !== 'sm_set_building_props' || body.required_posting_auths?.length !== 1 || body.required_posting_auths[0] !== player
      || body.required_auths?.length || !Array.isArray(ids) || !ids.length || typeof app !== 'string' || typeof n !== 'string') return null;
    for (const id of ids) {
      const changes = reviewed.get(id);
      if (!changes || plots.includes(id)) return null;
      const expected = Object.entries(changes).map(([name, value]) => [WIRE[name][0], WIRE[name][1](value)]);
      if (expected.length !== Object.keys(values).length || expected.some(([name, value]) => values[name] !== value)) return null;
      plots.push(id);
    }
  }
  return plots.length ? plots : null;
}

// The list

let B = null;
let serial = 0;
const part = selector => B?.host.overlay.querySelector(selector);
const badge = row => plotBadgeHtml(row, row.deed_uid, { static: true });
const typeOf = row => row.building.name;
const countText = count => `${count} ${count === 1 ? 'building' : 'buildings'}`;
function button(action, label, { primary = false, disabled = false } = {}) {
  return `<button type="button" class="ceres-btn ceres-btn--${primary ? 'primary' : 'secondary'}" data-control-density="comfortable" data-os-action="${action}"${disabled ? ' disabled' : ''}>${label}</button>`;
}

export function openBulk(host, tiny) {
  B = { host, tiny, tinyHours: TINY_HOURS[0], step: 'list', page: 0, types: [], chosen: null,
    order: null, form: { rent: '', fee: null, min: tiny ? TINY_HOURS[0] : null, unit: tiny ? 'hours' : 'items', max: null, hours: null },
    facts: new Map(), loaded: false, error: '', items: [], notice: '', problem: '', preview: null, free: false, run: null };
  loadAll();
}
export function closeBulk() { serial += 1; B = null; }
export function bulkPageSize() { if (B?.loaded && !B.run) showPage(); }
export function bulkWalletChanged() {
  if (!B || (B.step === 'list' && !B.run)) return;
  if (B.run?.asked) B.run.text = walletAsk('the change').text;
  B.host.render();
}

async function readFacts(ids) {
  const parts = Array.from({ length: Math.ceil(ids.length / BUILDINGS_PER_READ) }, (_, at) => ids.slice(at * BUILDINGS_PER_READ, (at + 1) * BUILDINGS_PER_READ));
  const answers = await Promise.all(parts.map(async list => {
    const response = await fetch(playerQueryAppend(`/api/rent-settings?work=true&plots=${list.join(',')}`), { cache: 'no-store' });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.settings) throw new Error(typeof data.detail === 'string' ? data.detail : 'The rent settings could not be read.');
    return list.map(id => [id, data.settings[id] ? { now: data.settings[id], work: data.work?.[id] || null } : null]);
  }));
  return new Map(answers.flat());
}
async function loadAll() {
  const run = ++serial, state = B;
  Object.assign(B, { loaded: false, error: '' });
  let facts = null, error = '';
  try { facts = await readFacts(B.host.rows.map(row => row.plot_id)); } catch (failure) { error = failure.message; }
  if (run !== serial || state !== B) return;
  if (facts) {
    Object.assign(B, { facts, loaded: true });
    B.chosen ||= new Set(!B.tiny ? [] : B.host.rows.filter(row => TINY_TYPES.includes(typeOf(row)) && facts.get(row.plot_id)?.now.rentable).map(row => row.plot_id));
    // What the player came for stands first. The order stays while they choose, so that no row moves away.
    const rank = row => B.tiny ? 2 * (tinyOrders(facts.get(row.plot_id)?.work, B.tinyHours) > 0) + B.chosen.has(row.plot_id) : 0;
    B.order ||= new Map(B.host.rows.map(row => [row, rank(row)]));
  } else B.error = error;
  B.host.render();
}

const planOf = row => { const facts = B.facts.get(row.plot_id); return facts ? newSettings(facts.now, facts.work, B.form) : null; };
const matching = () => B.host.rows.filter(row => !B.types.length || B.types.includes(typeOf(row))).sort((a, b) => B.order.get(b) - B.order.get(a));
const chosenRows = () => B.host.rows.filter(row => B.chosen.has(row.plot_id));
const changing = () => formProblem(B.form) ? [] : chosenRows().map(row => ({ plotId: row.plot_id, ...planOf(row) })).filter(item => item.changes && Object.keys(item.changes).length);

const labelled = (label, html) => `<div class="os-field"><span>${label}</span>${html}</div>`;
const field = (name, label, attributes) => `<div class="os-field"><label for="bulk-${name}">${label}</label><input id="bulk-${name}" class="ceres-wide-input" data-control-density="comfortable" data-os="${name}" type="number" inputmode="decimal" placeholder="Keep" ${attributes} value="${B.form[name] ?? ''}"></div>`;
const selectHtml = (name, label, options, value) => `<select data-os="${name}" aria-label="${label}">${options.map(([key, text]) => `<option value="${key}"${String(key) === String(value) ? ' selected' : ''}>${text}</option>`).join('')}</select>`;
function listBody() {
  const names = [...new Set(B.host.rows.map(typeOf))].sort();
  return `<form class="os-filters os-bulk-form" novalidate>${labelled('Show', multiHtml('types', 'Show', 'All buildings', names.map(name => [name, name]), B.types))}${
    B.tiny ? labelled('Smallest order', selectHtml('tinyHours', 'Smallest order', TINY_HOURS.map(hours => [hours, `${hours} hours`]), B.tinyHours))
      : `${labelled('Rent out', selectHtml('rent', 'Rent out', [['', 'Keep'], ['on', 'Yes'], ['off', 'No']], B.form.rent))}${field('fee', 'Rental fee (%)', 'min="0" max="50" step="0.1"')}${field('min', 'Smallest (items)', 'min="1" max="100000" step="1"')}${field('max', 'Largest (items)', 'min="1" max="100000" step="1"')}${field('hours', 'Longest (hours)', 'min="24" max="8760" step="1"')}`}</form>
    <div class="os-results" data-os-results></div>`;
}
// Each list shows only what its own question needs.
const COLUMNS = { rentable: 'Rent out', fee: 'Rental fee', min_items: 'Smallest order', max_items: 'Largest order', max_hours: 'Longest order' };
const shownSettings = () => B.tiny ? ['min_items'] : Object.keys(COLUMNS);
const headings = () => [['<span class="sr-only">Choose</span>'], ['Plot'], ['Building'], ...(B.tiny ? [['Queue', true], ['Tiny orders', true]] : []), ...shownSettings().map(name => [COLUMNS[name], name !== 'rentable'])];
function rowHtml(row) {
  const facts = B.facts.get(row.plot_id);
  const chosen = B.chosen.has(row.plot_id);
  const start = `${cell('Choose', `<input type="checkbox" data-os="chosen" value="${row.plot_id}" aria-label="Choose ${esc(typeOf(row))} ${esc(String(row.plot || ''))}"${chosen ? ' checked' : ''}${facts ? '' : ' disabled'}>`)}${cell('Plot', badge(row))}${cell('Building', `<strong>${esc(typeOf(row))}</strong>`)}`;
  if (!facts) return `<tr class="is-unavailable">${start}<td colspan="5"><span class="is-missing">Not readable now</span></td></tr>`;
  const { now, work } = facts;
  const { changes, problem } = chosen && !formProblem(B.form) ? planOf(row) : { changes: {}, problem: '' };
  const value = name => name === 'min_items' && problem ? `<span class="is-missing">${problem}</span>`
    : name in changes ? `<span class="os-change"><s>${TEXTS[name](now[name]).split(' ')[0]}</s> <strong class="is-good">${TEXTS[name](changes[name])}</strong></span>` : TEXTS[name](now[name]);
  const tiny = tinyOrders(work, B.tinyHours);
  const queue = B.tiny ? `${cell('Queue', work?.slots ? `${work.orders.length} of ${work.slots}` : '—', true)}${cell('Tiny orders', work ? `<span${tiny ? ' class="is-missing"' : ''}>${tiny}</span>` : '—', true)}` : '';
  return `<tr>${start}${queue}${shownSettings().map(name => cell(COLUMNS[name], value(name), name !== 'rentable')).join('')}</tr>`;
}
function pageHtml(columns, rows, what, taken) {
  const table = pagedTable(B.host.overlay, 'dense', columns, rows, { taken });
  const pages = Math.max(1, Math.ceil(rows.length / table.size));
  B.page = Math.min(B.page, pages - 1);
  return table.html(rows.slice(B.page * table.size, (B.page + 1) * table.size).map(make => make()))
    + (pages < 2 ? '' : `<div class="os-line">${B.page ? button('page-back', `Previous ${what}`) : ''}<span role="status">Page ${B.page + 1} of ${pages}</span>${B.page < pages - 1 ? button('page-next', `Next ${what}`) : ''}</div>`);
}
function showList() {
  const target = part('[data-os-results]');
  if (!target) return;
  const rows = matching();
  const readable = rows.filter(row => B.facts.get(row.plot_id));
  const all = readable.length > 0 && readable.every(row => B.chosen.has(row.plot_id));
  const problem = formProblem(B.form), count = changing().length, blocked = problem ? 0 : chosenRows().filter(row => planOf(row)?.problem).length;
  const words = problem || [`${B.chosen.size} chosen, ${count} will change.`, blocked ? `${blocked} cannot take these values.` : '', count > MOST_BUILDINGS ? `Choose at most ${MOST_BUILDINGS} at once.` : ''].filter(Boolean).join(' ');
  target.innerHTML = `${pageHtml(headings(), rows.map(row => () => rowHtml(row)), 'buildings', 60)}
    <div class="os-sum"><p role="status"${problem ? ' class="is-missing"' : ''}>${words}</p><div class="os-sign">${button('toggle-all', all ? 'Select none' : `Select all ${readable.length}`, { disabled: !readable.length })}${button('review', 'Review', { primary: true, disabled: !count || count > MOST_BUILDINGS })}</div></div>`;
}
function tinyText() {
  const rows = B.host.rows.filter(row => tinyOrders(B.facts.get(row.plot_id)?.work, B.tinyHours));
  const orders = rows.reduce((sum, row) => sum + tinyOrders(B.facts.get(row.plot_id).work, B.tinyHours), 0);
  const full = rows.filter(row => isFull(B.facts.get(row.plot_id).work)).length;
  const found = !orders ? `No other player has an order under ${B.tinyHours} hours in your buildings now.`
    : `<strong>${orders} ${orders === 1 ? 'order' : 'orders'} under ${B.tinyHours} hours in ${countText(rows.length)}${full ? `, ${full} with a full queue` : ''}.</strong>`;
  return `${found} The limit may also stop your own short orders.`;
}

/* * What the screen shows now. `ready` runs once it is on the page. */
export function bulkStep() {
  const title = B.tiny ? 'Stop tiny orders' : 'Change many buildings';
  if (B.run) return { title: B.run.busy ? 'Sign the changes' : 'Rent settings', text: '', back: false, body: runHtml() };
  if (B.error) return { title, text: '', back: true, body: `<div class="os-message" role="alert"><p>${esc(B.error)}</p>${button('load-again', 'Try again')}</div>` };
  if (!B.loaded) return { title, text: '', back: true, body: `<p class="os-message" role="status"><span class="spinner" aria-hidden="true"></span> Reading ${countText(B.host.rows.length)}…</p>` };
  if (B.step === 'review') return { title: 'Check and sign', text: esc(B.notice), back: true, body: '<div class="os-results" data-os-results></div>', ready: showReview };
  return { title, text: B.tiny ? tinyText() : 'Fill in only what should change. Empty fields keep what each building has.', back: true, body: listBody(), ready: () => { initStepSelects(B.host.overlay); showList(); } };
}

// The review

const changeText = changes => Object.entries(changes).map(([name, value]) => `${NAMES[name]}: ${TEXTS[name](value)}`).join(', ');
const becomesFree = () => B.items.some(({ wanted, changes }) => wanted.rentable && wanted.fee === 0 && ('fee' in changes || changes.rentable));
function valuesBefore(group) {
  return Object.keys(group.changes).map(name => {
    const values = [...new Set(group.plots.map(id => B.facts.get(id).now[name]))].sort((a, b) => a - b);
    return values.length === 1 ? TEXTS[name](values[0]) : `${TEXTS[name](values[0])} to ${TEXTS[name](values.at(-1))}`;
  }).join(', ');
}
// A few buildings by their plots, many by their kinds. The list before the review shows every one.
function whichHtml(plots) {
  const rows = B.host.rows.filter(row => plots.includes(row.plot_id));
  if (rows.length <= 3) return `<span class="os-badges">${rows.map(badge).join('')}</span>`;
  const kinds = new Map();
  for (const row of rows) kinds.set(typeOf(row), (kinds.get(typeOf(row)) || 0) + 1);
  return esc([...kinds].sort((a, b) => b[1] - a[1]).map(([name, count]) => `${count} ${name}`).join(', '));
}
function showReview() {
  const merged = new Map();   // what one change does, also where it takes several operations
  for (const { changes, plots } of groupChanges(B.items)) { const key = JSON.stringify(changes); merged.set(key, { changes, plots: [...(merged.get(key)?.plots || []), ...plots] }); }
  const rows = [...merged.values()].map(group => () => `<tr>${cell('Buildings', `<strong>${group.plots.length}</strong>`, true)}${cell('Which', whichHtml(group.plots))}${cell('Now', esc(valuesBefore(group)))}${cell('New', `<strong class="is-good">${esc(changeText(group.changes))}</strong>`)}</tr>`);
  part('[data-os-results]').innerHTML = (rows.length ? pageHtml([['Buildings', true], ['Which'], ['Now'], ['New']], rows, 'changes', 180) : '<div class="os-message"><p>Nothing is left to change.</p></div>') + reviewFoot();
}
function reviewFoot() {
  const groups = groupChanges(B.items);
  const free = becomesFree(), opens = B.items.some(({ changes }) => changes.rentable === true);
  const problem = boardPlanningActive() ? 'Exit Board Planning to sign.' : B.problem;
  const ready = B.preview && groups.length && !problem && walletReady() && (!free || B.free);
  return `${opens ? '<p>While another player’s order is in a queue, you cannot upgrade that building, sell or transfer the plot, or lower its production below what that order was promised.</p>' : ''}
    ${free ? `<label class="hm-check"><input type="checkbox" data-os="free"${B.free ? ' checked' : ''}>Others may use these buildings for free</label>` : ''}
    <div class="os-sum"><dl><div><dt>Approvals</dt><dd>${Math.ceil(groups.length / GROUPS_PER_APPROVAL)}</dd></div></dl><div class="os-sign">${problem ? `<p class="is-missing" role="alert">${esc(problem)}</p>` : !B.preview && groups.length ? '<p role="status"><span class="spinner spinner-sm" aria-hidden="true"></span> Checking every building…</p>' : ''}
      ${B.problem ? button('check-again', 'Try again') : `<span class="wallet-sign-pair">${walletControlsHtml()}<button type="button" class="ceres-btn ceres-btn--primary" data-control-density="comfortable" data-control-case="commit" data-os-action="sign-bulk"${ready ? '' : ' disabled'}>${walletGateLabelHtml('Sign rent settings', !B.preview && groups.length > 0)}</button></span>`}</div></div>`;
}

async function fetchPreview(state, items) {
  const response = await fetch(playerQueryAppend('/api/rent-settings/bulk-preview'), { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ buildings: items.map(({ plotId, wanted }) => ({ plot_id: plotId, seen: state.facts.get(plotId).now, settings: wanted })) }) });
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof answer.detail === 'string' ? answer.detail : 'The check is unavailable. Try again.');
  return answer;
}

// Buildings that moved since they were read get their new starting point; what cannot change leaves the review. Both are said.
async function check() {
  const run = ++serial, state = B;
  const notes = new Set();
  Object.assign(B, { preview: null, problem: '', notice: '' });
  B.host.render();
  try {
    for (let round = 0; state.items.length; round += 1) {
      const answer = await fetchPreview(state, state.items);
      if (run !== serial || state !== B) return;
      if (answer.chunks?.length) { B.preview = answer; break; }
      if (round > 2) throw new Error('The settings keep changing in the game. Try again.');
      for (const [id, now] of Object.entries(answer.changed || {})) { B.facts.get(Number(id)).now = now; notes.add('Some settings changed in the game meanwhile. This is the new review.'); }
      const gone = new Set([...(answer.unread || []), ...(answer.delegated || [])]);
      if (answer.delegated?.length) notes.add(`${countText(answer.delegated.length)} left out: delegated cards work there, so the game does not let you rent them out.`);
      if (answer.unread?.length) notes.add(`${countText(answer.unread.length)} left out: not readable now.`);
      B.items = B.items.filter(({ plotId }) => !gone.has(plotId)).map(({ plotId }) => { const facts = B.facts.get(plotId); return { plotId, ...newSettings(facts.now, facts.work, B.form) }; }).filter(item => Object.keys(item.changes).length);
    }
  } catch (error) {
    if (run !== serial || state !== B) return;
    B.problem = error.message;
  }
  B.notice = [...notes].join(' ');
  B.host.render();
}

// Signing

function runHtml() {
  const { run } = B;
  const byId = new Map(B.host.rows.map(row => [row.plot_id, row]));
  const art = id => `<img src="${esc(buildingArtPath(typeOf(byId.get(id))))}" alt="">`;
  const items = run.groups.map((group, index) => ({ id: String(index), state: group.state, icon: art(group.plots[0]), name: countText(group.plots.length), place: `<span>${esc(changeText(group.changes))}</span>`,
    label: group.text || changeText(group.changes), words: { confirmed: 'Saved', failed: 'Not saved' } }));
  const rest = run.groups.some(group => ['unsigned', 'failed'].includes(group.state));
  return `<div class="os-run">${signingRunHtml({ items, at: run.at, title: run.title, text: run.text, tone: run.tone, step: run.step, busy: run.busy, listLabel: 'Changes', clock: run.timedOut ? checkClockHtml(run.timedOut.until) : walletClockHtml(run.asked) })}</div>${
    run.busy ? '' : `<div class="os-line">${transactionLinkHtml(run.groups[run.at].txId)}${rest ? button('check-rest', 'Check the rest again') : ''}${button('close', 'Done', { primary: true })}</div>`}`;
}

async function sign() {
  if (!B.preview || B.run || !B.host.shown() || boardPlanningActive() || !walletReady() || (becomesFree() && !B.free)) return;
  const state = B, { host } = B;
  const run = B.run = { id: crypto.randomUUID?.() || `${Date.now()}-${Math.random()}`, busy: true, at: 0, title: '', text: '', tone: 'wait', step: 0, asked: null, timedOut: null,
    groups: groupChanges(B.items).map(group => ({ ...group, state: 'waiting', text: '', txId: null })) };
  const shown = () => state === B && host.shown() && !boardPlanningActive();
  const say = (title, text, more = {}) => { Object.assign(run, { title, text, asked: null, timedOut: null }, more); if (state === B) host.render(); };
  const reviewed = new Map(B.items.map(({ plotId, changes }) => [plotId, changes]));
  const wanted = new Map(B.items.map(item => [item.plotId, item.wanted]));
  let left = B.items, reason = '';
  for (let round = 0; left.length && !reason && shown(); round += 1) {
    let sent = false, mine = [], txId = null;
    try {
      say('Checking the buildings once more…', '', { step: 0 });
      const answer = await fetchPreview(state, left);
      const operations = answer.chunks?.[0]?.operations;
      const plots = operations && answer.account === host.player && answer.key_tier === 'Posting' ? reviewedPlots(operations, reviewed, host.player) : null;
      if (!plots?.every(id => left.some(item => item.plotId === id))) throw new Error('Settings changed in the game meanwhile. Nothing more was sent.');
      mine = run.groups.filter(group => group.plots.every(id => plots.includes(id)));
      if (mine.reduce((sum, group) => sum + group.plots.length, 0) !== plots.length) throw new Error('The check did not match the review. Nothing more was sent.');
      const { actionId } = await registerReview(host.player, operations, { reviewKey: `rent-settings-bulk:${run.id}:${round}` });
      if (!actionId) throw new Error('Could not register the change for signing. Try again.');
      if (!shown()) break;
      run.at = run.groups.indexOf(mine[0]);
      mine.forEach(group => { group.state = 'wallet'; });
      const ask = walletAsk('the change');
      say(ask.title, ask.text, { step: 1, asked: Date.now() });
      try { ({ txId } = await requestBroadcastThroughGate(host.player, operations, () => {}, 'Posting', { actionId })); }
      catch (error) {
        if (!error?.ambiguousBroadcast && !error?.inclusionUnobserved) throw error;
        txId = error.txId || null;
      }
      sent = true;
      mine.forEach(group => Object.assign(group, { state: 'sent', txId }));
      const waiting = txId ? 'Change sent. Waiting for the game…' : 'Checking whether the change was sent…';
      say(waiting, 'You can close this screen. Ceres tells you the result.', { step: 2 });
      const result = await confirmAction({ account: host.player, operations, txId, check: (id, { signal, operations: carried } = {}) => checkBuildingTransaction(host.player, carried || operations, id, signal),
        onUpdate: update => { if (update.state === 'pending' && update.timedOut) say('The request timed out', update.message, { step: 1, timedOut: update.timedOut }); } });
      mine.forEach(group => { group.txId = result.txId || txId; });
      if (result.state === 'never-sent') {
        mine.forEach(group => { group.state = 'unsigned'; });
        reason = result.walletError ? `The wallet reported: ${result.walletError.replace(/[.\s]+$/, '')}.` : 'Not every change was approved.';
      } else if (result.state === 'confirmed') {
        say('Accepted. Reading the new settings…', 'Ceres checks that the game shows them.', { step: 2 });
        const missing = await notSaved(plots, wanted, state);
        for (const group of mine) {
          const open = group.plots.filter(id => missing.has(id)).length;
          Object.assign(group, open ? { state: 'unknown', text: `The game accepted this, but ${open} of ${group.plots.length} do not show it yet.` } : { state: 'confirmed' });
        }
      } else {
        operations.forEach((operation, at) => {
          const [first] = JSON.parse(operation[1].json).plot_ids, outcome = result.result?.op_outcomes?.[at];
          Object.assign(mine.find(group => group.plots.includes(first)), outcome?.outcome === 'done' ? { state: 'confirmed' }
            : outcome?.outcome === 'refused' ? { state: 'failed', text: outcome.error || 'The game refused it without a reason.' } : { state: 'unknown', text: 'The game gave no answer for this change.' });
        });
      }
      left = left.filter(item => !plots.includes(item.plotId));
    } catch (error) {
      mine.forEach(group => { group.state = sent ? 'unknown' : 'unsigned'; });
      reason = sent ? 'One change has no result yet. Open Rent settings later to see whether it was saved.' : error.message || 'Nothing more was sent.';
    }
  }
  run.groups.filter(group => ['waiting', 'wallet'].includes(group.state)).forEach(group => { group.state = 'unsigned'; });
  const count = name => run.groups.filter(group => group.state === name).reduce((sum, group) => sum + group.plots.length, 0);
  const saved = count('confirmed'), all = wanted.size;
  run.busy = false;
  say(saved === all ? `Rent settings saved for ${countText(all)}` : saved ? `Saved for ${saved} of ${all} buildings` : count('unknown') ? 'The result is still open' : 'Nothing was changed',
    saved === all ? 'The game shows the new settings.' : reason || 'Some changes were not saved.', { step: saved === all ? 3 : null, tone: saved === all ? 'good' : saved || count('unknown') ? 'wait' : 'bad' });
  if (state !== B) stageToast(`${run.title}. ${run.text}`, run.tone === 'bad');
}
// The buildings whose new settings the game does not show yet.
async function notSaved(plots, wanted, state) {
  const open = new Set(plots);
  for (const pause of READ_BACKS) {
    if (pause) await new Promise(resolve => { setTimeout(resolve, pause); });
    try {
      for (const [id, facts] of await readFacts([...open])) {
        if (!facts || Object.entries(wanted.get(id)).some(([name, value]) => facts.now[name] !== value)) continue;
        state.facts.set(id, facts);
        open.delete(id);
      }
    } catch { /* read again */ }
    if (!open.size) break;
  }
  return open;
}

// What the player does

const showPage = () => (B.step === 'review' ? showReview : showList)();
const ACTIONS = {
  back: () => { serial += 1; if (B.step === 'review') { Object.assign(B, { step: 'list', notice: '', page: 0 }); B.host.render(); } else B.host.leave(); },
  'load-again': () => { loadAll(); B.host.render(); },
  'page-back': () => { B.page -= 1; showPage(); },
  'page-next': () => { B.page += 1; showPage(); },
  'toggle-all': () => {
    const ids = matching().map(row => row.plot_id).filter(id => B.facts.get(id));
    const all = ids.every(id => B.chosen.has(id));
    ids.forEach(id => B.chosen[all ? 'delete' : 'add'](id));
    showList();
    part('[data-os-action="toggle-all"]')?.focus();
  },
  review: () => { Object.assign(B, { step: 'review', page: 0, items: changing(), free: false }); check(); },
  'check-again': () => check(),
  'sign-bulk': () => { sign().catch(error => stageToast(error.message, true)); },
  // Reads everything again: a change without an answer may have been saved, and then it is no change any more.
  'check-rest': () => {
    const rest = B.run.groups.filter(group => ['unsigned', 'failed'].includes(group.state)).flatMap(group => group.plots);
    Object.assign(B, { run: null, step: 'list', chosen: new Set(rest) });
    loadAll();
    B.host.render();
  },
};
export function bulkActions(data) {
  if (data.orderRunItem) { B.run.at = Number(data.orderRunItem); B.host.render(); } else ACTIONS[data.osAction]?.();
}
export function bulkChange(event) {
  const { target } = event, name = target.dataset.os;
  if (name && name !== 'rent' && name in B.form) {
    if (event.type !== 'input') return;   // leaving the field must not redraw the button that is being clicked
    B.form[name] = target.value === '' && !target.validity.badInput ? null : target.valueAsNumber;
    showList();
    return;
  }
  if (event.type !== 'change') return;
  if (name === 'chosen') {
    B.chosen[target.checked ? 'add' : 'delete'](Number(target.value));
    showList();
    part(`[data-os="chosen"][value="${target.value}"]`)?.focus();
  } else if (name === 'free') { B.free = target.checked; B.host.render(); part('[data-os="free"]')?.focus(); }
  else if (name === 'types') { B.types = selectValues(target); B.page = 0; showList(); }
  else if (name === 'rent') { B.form.rent = target.value; showList(); }
  else if (name === 'tinyHours') {
    B.tinyHours = B.form.min = Number(target.value);
    B.host.render();
  }
}
