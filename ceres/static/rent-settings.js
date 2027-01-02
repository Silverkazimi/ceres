// Rent settings of the player's own buildings: choose a building, set the terms, check and sign.
// Everything shown is read from the game, and "saved" is only said after the game shows the new values.
import { buildingArtPath } from './art.js';
import { BOARD, CURRENT_PLAYER, playerQueryAppend } from './board.js';
import { boardPlanningActive } from './board-planning.js';
import { requestBroadcastThroughGate } from './broadcast-gate.js';
import { plotBadgeHtml } from './checkout.js';
import { esc, num } from './format.js';
import { cardColumns } from './order-catalogue.js';
import { bulkActions, bulkChange, bulkPageSize, bulkStep, bulkWalletChanged, closeBulk, openBulk } from './rent-bulk.js';
import { confirmAction, registerReview } from './shared-confirmer.js';
import { stageToast } from './staging.js';
import { buildStepScreen, outcomeHtml, stepScreenStyles } from './step-screen.js';
import { checkClockHtml, walletAsk, walletClockHtml, walletControlsHtml, walletGateLabelHtml, walletReady } from './wallet.js';
import { checkBuildingTransaction, economicOperations } from './worksite.js';

const CARDS_PER_PAGE = 14;
const READ_BACKS = [0, 1500, 3000, 5000]; // the game may show new values a moment after it accepted them
// name, words on the last step, value as text
const SETTINGS = [['rentable', 'Available for rent', value => value ? 'Yes' : 'No'], ['fee', 'Rental fee', value => `${num(value / 10, 1)}%`],
  ['min_items', 'Minimum items', value => num(value, 0)], ['max_items', 'Maximum items', value => num(value, 0)], ['max_hours', 'Longest order', value => `${num(value, 0)} hours`]];

let returnFocus = null;
let serial = 0; // a newer read, building or player makes an older answer worthless
let R = fresh();

function fresh() {
  return { step: 'pick', only: false, player: null, page: 0, settings: new Map(), row: null, now: null, typical: null, form: null, wanted: null,
    preview: null, notice: '', free: false, error: '', signing: null };
}

const account = () => BOARD?.player || CURRENT_PLAYER;
const overlayElement = () => document.getElementById('rent-settings-overlay');
const part = selector => overlayElement()?.querySelector(selector);
const isOpen = () => overlayElement()?.hidden === false;
const same = (a, b) => SETTINGS.every(([name]) => a[name] === b[name]);
const changes = () => SETTINGS.filter(([name]) => R.now[name] !== R.wanted[name]);

function ownBuildings() {
  return (BOARD?.plots || []).filter(row => row.building && !row.is_construction && row.plot_id)
    .sort((a, b) => a.building.name.localeCompare(b.building.name) || String(a.plot).localeCompare(String(b.plot), undefined, { numeric: true }));
}
const badge = row => plotBadgeHtml(row, row.deed_uid, { static: true });
const art = row => `<img class="os-art" src="${esc(buildingArtPath(row.building.name))}" alt="">`;
const picture = () => `<div class="os-item">${art(R.row)}<span>${esc(R.row.building.name)}<span class="os-cost">${badge(R.row)}</span></span></div>`;
function button(action, label, { primary = false, disabled = false } = {}) {
  return `<button type="button" class="ceres-btn ceres-btn--${primary ? 'primary' : 'secondary'}" data-control-density="comfortable" data-os-action="${action}"${disabled ? ' disabled' : ''}>${label}</button>`;
}
const waitHtml = text => `<p class="os-message" role="status"><span class="spinner" aria-hidden="true"></span> ${text}</p>`;
const failedHtml = text => `<div class="os-message" role="alert"><p>${esc(text)}</p>${button('again', 'Try again')}</div>`;

// Step 1: building

function pickStep() {
  const head = { title: 'Select your building', text: 'Click the building you want to rent out or change.' };
  const rows = ownBuildings();
  if (!rows.length) return { ...head, text: '', body: '<div class="os-message"><p>You have no finished building.</p></div>' };
  const pages = Math.ceil(rows.length / CARDS_PER_PAGE);
  const shown = pageRows();
  const state = row => {
    const settings = R.settings.get(row.plot_id);
    if (settings === undefined) return '…';
    if (!settings) return 'Not readable now';
    return settings.rentable ? `<span class="is-good">For rent at ${num(settings.fee / 10, 1)}%</span>` : 'Not for rent';
  };
  const many = rows.length > 1 ? `<div class="os-line os-filters">${button('many', 'Change many buildings')}${button('tiny', 'Stop tiny orders')}</div>` : '';
  return { ...head, body: `${many}<div class="os-items" style="--columns:${cardColumns(shown.length)}">${shown.map(row => `<button type="button" class="ceres-btn ceres-btn--choice os-item" data-control-density="comfortable" data-os-pick data-os-building="${esc(row.plot_id)}">${art(row)}<span>${esc(row.building.name)}<span class="os-cost os-place">${badge(row)}${state(row)}</span></span></button>`).join('')}</div>${
    pages > 1 ? `<div class="os-line">${R.page ? button('page-back', 'Previous buildings') : ''}<span role="status">Page ${R.page + 1} of ${pages}</span>${R.page < pages - 1 ? button('page-next', 'Next buildings') : ''}</div>` : ''}` };
}
const pageRows = () => ownBuildings().slice(R.page * CARDS_PER_PAGE, (R.page + 1) * CARDS_PER_PAGE);

async function readSettings(ids) {
  const response = await fetch(playerQueryAppend(`/api/rent-settings?plots=${ids.join(',')}`), { cache: 'no-store' });
  const data = await response.json().catch(() => ({}));
  if (!response.ok || !data.settings) throw new Error(typeof data.detail === 'string' ? data.detail : 'The rent settings could not be read.');
  return data.settings;
}
async function loadPage() {
  const run = ++serial;
  const screen = R;
  const ids = pageRows().map(row => row.plot_id);
  render();
  if (!ids.length) return;
  let answer = {};
  try { answer = await readSettings(ids); } catch { /* every card says so */ }
  if (screen !== R) return;
  ids.forEach(id => screen.settings.set(id, answer[id] || null));
  if (run === serial) render();
}

// Step 2: the terms

async function openBuilding(row) {
  const run = ++serial;
  Object.assign(R, { step: 'settings', row, now: null, form: null, typical: null, wanted: null, preview: null, notice: '', free: false, error: '', signing: null });
  showStep();
  const typical = fetch(playerQueryAppend(`/api/rent-settings/typical-fee?building=${encodeURIComponent(row.building.name)}`))
    .then(response => response.ok ? response.json() : null).then(data => Number.isInteger(data?.fee) ? data.fee : null).catch(() => null);
  let now = null;
  try { now = (await readSettings([row.plot_id]))[row.plot_id]; } catch (error) { if (run === serial) R.error = error.message; }
  const fee = await typical;
  if (run !== serial) return;
  if (!now) { R.error ||= 'The rent settings could not be read.'; render(); return; }
  R.settings.set(row.plot_id, now);
  // A building that is not for rent yet starts with what others charge; its stored fee was never chosen for renting.
  Object.assign(R, { now, typical: fee, form: { fee: (now.rentable || fee == null ? now.fee : fee) / 10, min_items: now.min_items, max_items: now.max_items, max_hours: now.max_hours } });
  render();
  const input = part('[data-os="fee"]');
  input.focus(); input.select();
}

function field(name, label, note, limits) {
  return `<div class="os-field"><div class="os-form-head"><label for="rent-${name}">${label}</label>${note}</div><input id="rent-${name}" class="ceres-wide-input" data-control-density="comfortable" data-os="${name}" type="number" inputmode="decimal" ${limits} value="${R.form[name]}"></div>`;
}
function settingsStep() {
  const head = { title: 'Rent settings', text: '' };
  if (R.error) return { ...head, body: failedHtml(R.error) };
  if (!R.form) return { ...head, body: waitHtml('Reading the settings…') };
  head.text = R.now.rentable ? 'Other players can order here now.' : 'Set what other players pay and how much they may order.';
  const typical = R.typical == null ? '' : `<span>Most others charge about ${num(R.typical / 10, 1)}%</span>`;
  return { ...head, body: `<div class="os-quantity">${picture()}<form class="os-form" novalidate>${field('fee', 'Rental fee (%)', typical, 'min="0" max="50" step="0.1"')}
    <dl><dt>You receive from an order of 100</dt><dd class="is-good" data-rent-share></dd></dl>
    <div class="os-pair">${field('min_items', 'Minimum items', '', 'min="1" max="100000" step="1"')}${field('max_items', 'Maximum items', '', 'min="1" max="100000" step="1"')}</div>
    ${field('max_hours', 'Longest order (hours)', '<span data-rent-days></span>', 'min="24" max="8760" step="1"')}
    <p class="is-missing" role="status" data-rent-problem></p>
    <button type="submit" class="ceres-btn ceres-btn--primary" data-control-density="comfortable" data-os-action="next">Next</button>${R.now.rentable ? button('stop', 'Stop renting out') : ''}</form></div>` };
}
function typedSettings() {
  return { rentable: true, fee: Math.round(R.form.fee * 10), min_items: R.form.min_items, max_items: R.form.max_items, max_hours: R.form.max_hours };
}
function formProblem() {
  const { fee, min_items: min, max_items: max, max_hours: hours } = R.form;
  const whole = (value, low, high) => Number.isInteger(value) && value >= low && value <= high;
  if (!(fee >= 0 && fee <= 50)) return 'Enter a fee from 0 to 50%.';
  // A stored fee may be finer than the one decimal that can be typed.
  if (Math.abs(fee * 10 - Math.round(fee * 10)) > 1e-6) return 'Enter a fee with at most one decimal.';
  if (!whole(min, 1, 100000) || !whole(max, 1, 100000)) return 'Enter whole numbers from 1 to 100,000 items.';
  if (min > max) return 'The minimum cannot be above the maximum.';
  return whole(hours, 24, 8760) ? '' : 'Enter 24 to 8,760 hours.';
}
function showForm() {
  const problem = formProblem();
  part('[data-rent-problem]').textContent = problem;
  part('[data-rent-share]').textContent = R.form.fee >= 0 && R.form.fee <= 50 ? num(R.form.fee, 1) : '—';
  part('[data-rent-days]').textContent = R.form.max_hours >= 24 ? `${num(R.form.max_hours / 24, 1)} days` : '';
  part('[data-os-action="next"]').disabled = Boolean(problem) || same(typedSettings(), R.now);
}

// Step 3: check and sign

const becomesFree = () => R.wanted.rentable && R.wanted.fee === 0 && (R.now.fee !== 0 || !R.now.rentable);

function signStep() {
  const { signing, preview } = R;
  if (signing) return { title: 'Check and sign', text: '', body: signingBox() };
  const rows = changes();
  const head = { title: 'Check and sign', text: `${R.notice ? `<strong>${esc(R.notice)}</strong> ` : ''}${rows.length ? 'These settings change.' : 'The building already has these settings.'}` };
  const ready = rows.length && preview && !boardPlanningActive() && walletReady() && (!becomesFree() || R.free);
  const wallet = walletControlsHtml();
  const problem = R.error || (boardPlanningActive() ? 'Exit Board Planning to sign.' : '');
  return { ...head, body: `<div class="os-quantity">${picture()}<div class="os-form">${rows.length ? `<table class="os-costs"><thead><tr><th scope="col">Setting</th><th scope="col" class="is-number">Now</th><th scope="col" class="is-number">New</th></tr></thead><tbody>${
    rows.map(([name, label, text]) => `<tr><td>${label}</td><td class="is-number">${text(R.now[name])}</td><td class="is-number"><strong>${text(R.wanted[name])}</strong></td></tr>`).join('')}</tbody></table>` : ''}
    ${R.wanted.rentable ? '<p>While another player’s order is in the queue, you cannot upgrade this building, sell or transfer the plot, or lower its production below what that order was promised.</p>'
      : '<p>Orders that other players already placed here still run, with the fee they were placed for.</p>'}
    ${becomesFree() ? `<label class="hm-check"><input type="checkbox" data-os="free"${R.free ? ' checked' : ''}>Others may use this building for free</label>` : ''}
    ${problem ? `<p class="is-missing" role="alert">${esc(problem)}</p>` : rows.length && !preview ? '<p role="status"><span class="spinner spinner-sm" aria-hidden="true"></span> Checking the building…</p>' : ''}
    <div class="os-sign">${R.error ? button('check-again', 'Try again') : rows.length ? `<span class="wallet-sign-pair">${wallet}<button type="button" class="ceres-btn ceres-btn--primary" data-control-density="comfortable" data-control-case="commit" data-os-action="sign"${ready ? '' : ' disabled'}>${walletGateLabelHtml('Sign rent settings', !preview)}</button></span>` : ''}</div></div></div>` };
}

function signingBox() {
  const { signing } = R;
  const { busy, sent, done } = signing;
  const rows = [['Building', `<span class="os-name">${esc(R.row.building.name)}${badge(R.row)}</span>`], ...changes().map(([name, label, text]) => [label, esc(text(R.wanted[name]))])];
  const actions = done ? `${R.only || ownBuildings().length < 2 ? '' : button('another', 'Change another building')}${button('close', 'Done', { primary: true })}`
    : busy ? '' : sent ? (signing.stuck ? button('close', 'Close') : '') : button('check-again', 'Check the settings again');
  return outcomeHtml({ ...signing, tone: done ? 'good' : signing.stuck ? 'warn' : signing.tone === 'danger' ? 'bad' : 'wait', rows, clock: signing.timedOut ? checkClockHtml(signing.timedOut.until) : walletClockHtml(signing.asked), actions });
}

async function fetchPreview() {
  const response = await fetch(playerQueryAppend('/api/rent-settings/preview'), { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ plot_id: R.row.plot_id, seen: R.now, settings: R.wanted }) });
  const preview = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof preview.detail === 'string' ? preview.detail : 'The check is unavailable. Try again.');
  return preview;
}

async function check() {
  const run = ++serial;
  Object.assign(R, { preview: null, error: '', signing: null });
  render();
  try {
    let preview = changes().length ? await fetchPreview() : null;
    if (run !== serial) return;
    if (preview?.changed) {
      // Someone or something changed the building since it was read. The new starting point is shown before anything is signed.
      // Only what the player changed stays a change, so nothing that moved elsewhere is put back.
      const wanted = { ...preview.changed, ...Object.fromEntries(changes().map(([name]) => [name, R.wanted[name]])) };
      Object.assign(R, { now: preview.changed, wanted, notice: 'The settings changed in the game meanwhile.' });
      R.settings.set(R.row.plot_id, preview.changed);
      preview = changes().length ? await fetchPreview() : null;
      if (run !== serial) return;
      if (preview?.changed) throw new Error('The settings keep changing in the game. Try again.');
    }
    R.preview = preview;
  } catch (error) {
    if (run !== serial) return;
    R.error = error.message;
  }
  render();
}

function reviewSettings(wanted) {
  Object.assign(R, { step: 'sign', wanted, notice: '', free: false });
  showStep();
  check();
}

async function sign() {
  const screen = R;
  const { player, row, preview, wanted } = R;
  if (!preview || R.signing || player !== account() || boardPlanningActive() || !walletReady() || (becomesFree() && !R.free)) return;
  const shown = () => screen === R && R.step === 'sign' && isOpen();
  const say = (title, text, state = {}) => { screen.signing = { title, text, ...state }; if (shown()) render(); };
  const finish = (title, text, state = {}) => { say(title, text, state); if (!shown()) stageToast(`${title}. ${text}`, !state.done); };
  const cancelled = () => !shown() || R.preview !== preview || player !== account();
  let sent = false;
  let asked = false;
  let txId = null;
  say('Checking the building once more…', 'Nothing is sent yet.', { busy: true });
  try {
    const latest = await fetchPreview();
    if (cancelled()) return;
    const operations = latest.chunks?.[0]?.operations;
    if (!operations?.length || latest.key_tier !== 'Posting' || latest.account !== player
        || economicOperations(operations) !== economicOperations(preview.chunks[0].operations)) throw new Error('The settings changed in the game meanwhile. Check them again.');
    const { actionId } = await registerReview(player, operations, { reviewKey: `rent-settings:${row.plot_id}` });
    if (!actionId) throw new Error('Could not register the change for signing. Try again.');
    if (cancelled()) return;
    asked = true;
    const ask = walletAsk('the change');
    say(ask.title, ask.text, { busy: true, asked: Date.now() });
    try { ({ txId } = await requestBroadcastThroughGate(player, operations, () => {}, 'Posting', { actionId })); }
    catch (error) {
      if (!error?.ambiguousBroadcast && !error?.inclusionUnobserved) throw error;
      txId = error.txId || null;
    }
    sent = true;
    const title = txId ? 'Change sent. Waiting for the game…' : 'Checking whether the change was sent…';
    say(title, 'You can close this screen. Ceres tells you the result.', { sent, txId });
    const result = await confirmAction({ account: player, operations, txId, check: (id, { signal, operations: carried } = {}) => checkBuildingTransaction(player, carried || operations, id, signal),
      onUpdate: update => { if (update.state === 'pending' && update.message) say(update.timedOut ? 'The request timed out' : title, update.message, { sent, txId, timedOut: update.timedOut }); } });
    txId = result.txId || txId;
    if (result.state === 'confirmed') {
      say('Accepted. Reading the new settings…', 'Ceres checks that the game shows them.', { sent, txId });
      if (await savedInGame(row.plot_id, wanted)) {
        screen.settings.set(row.plot_id, wanted);
        finish('Rent settings saved', wanted.rentable ? 'Other players can order here now.' : 'Other players can no longer order here.', { sent, done: true, txId });
      } else finish('The game accepted the change', 'It does not show the new settings yet. Open Rent settings later to check them.', { sent, stuck: true, txId, tone: 'danger' });
    } else if (result.state === 'refused') {
      finish('The game refused the change', result.result?.op_outcomes?.find(op => op.outcome === 'refused')?.error || 'It gave no reason.', { tone: 'danger', txId });
    } else if (result.timedOut) finish('Timed out, nothing was sent', 'You can send the change again.', { tone: 'danger' });
    else finish('The change was not sent', result.walletError ? `The wallet reported: ${result.walletError.replace(/[.\s]+$/, '')}.` : 'Nothing changed.', { tone: 'danger' });
  } catch (error) {
    if (asked || shown()) {
      finish(sent ? 'The change is not confirmed yet' : 'The change was not sent', sent ? 'Open Rent settings later to see whether it was saved.' : error.message || 'Nothing changed.',
        { sent, tone: 'danger', stuck: sent, txId });
    }
  }
}

async function savedInGame(plotId, wanted) {
  for (const pause of READ_BACKS) {
    if (pause) await new Promise(resolve => setTimeout(resolve, pause));
    try {
      const now = (await readSettings([plotId]))[plotId];
      if (now && same(now, wanted)) return true;
    } catch { /* read again */ }
  }
  return false;
}

// Showing a step

const STEPS = { pick: pickStep, settings: settingsStep, sign: signStep };
// The list of all buildings is a step of this screen too; rent-bulk.js draws it.
function toMany(tiny) {
  serial += 1;
  Object.assign(R, { step: 'many', row: null, signing: null, error: '' });
  openBulk({ overlay: overlayElement(), player: R.player, rows: ownBuildings(), render, shown: () => R.step === 'many' && isOpen() && R.player === account(), leave: toPick }, tiny);
  showStep();
}

function render() {
  if (!isOpen()) return;
  if (R.step === 'many') {
    const view = bulkStep();
    part('#rent-settings-title').textContent = view.title;
    part('[data-os-text]').innerHTML = view.text;
    part('[data-os-back]').innerHTML = view.back ? button('back', 'Back') : '';
    part('.os-main').innerHTML = view.body;
    view.ready?.();
    if (!overlayElement().contains(document.activeElement)) part('#rent-settings-title').focus();
    return;
  }
  const { title, text, body } = STEPS[R.step]();
  const number = Object.keys(STEPS).indexOf(R.step) + (R.only ? 0 : 1);
  const locked = Boolean(R.signing?.busy || R.signing?.sent);
  part('#rent-settings-title').textContent = R.signing?.done ? 'Rent settings' : `${number}. ${title}`;
  part('[data-os-text]').innerHTML = text;
  part('[data-os-back]').innerHTML = R.step === (R.only ? 'settings' : 'pick') || R.signing?.done ? '' : button('back', 'Back', { disabled: locked });
  part('.os-main').innerHTML = body;
  if (R.step === 'settings' && R.form && !R.error) showForm();
  if (!overlayElement().contains(document.activeElement)) part('#rent-settings-title').focus();
}
function showStep() {
  render();
  part('.os-main').scrollTop = 0;
  part('#rent-settings-title').focus();
}
function toPick() {
  Object.assign(R, { step: 'pick', row: null, signing: null, error: '' });
  showStep();
  loadPage();
}

const ACTIONS = {
  close: closeRentSettings,
  many: () => toMany(false),
  tiny: () => toMany(true),
  back: () => {
    if (R.step === 'settings') { toPick(); return; }
    serial += 1;
    // Back to the typed values, unless the game's own values moved meanwhile.
    if (R.notice || R.signing) openBuilding(R.row);
    else { Object.assign(R, { step: 'settings', error: '' }); showStep(); }
  },
  stop: () => reviewSettings({ ...R.now, rentable: false }),
  sign: () => sign(),
  again: () => openBuilding(R.row),
  'check-again': () => check(),
  another: toPick,
  'page-back': () => { R.page -= 1; loadPage(); },
  'page-next': () => { R.page += 1; loadPage(); },
};

function onClick(event) {
  const chosen = event.target.closest('button:not(:disabled)')?.dataset;
  if (!chosen) return;
  if (R.step === 'many' && chosen.osAction !== 'close') { bulkActions(chosen); return; }
  if (chosen.osBuilding) openBuilding(ownBuildings().find(row => String(row.plot_id) === chosen.osBuilding));
  else if (chosen.osAction && chosen.osAction !== 'next') ACTIONS[chosen.osAction]();
}
function onSubmit(event) {
  event.preventDefault();
  if (R.step === 'settings' && R.form && !formProblem() && !same(typedSettings(), R.now)) reviewSettings(typedSettings());
}
function onChange(event) {
  const name = event.target.dataset.os;
  if (R.step === 'many') { bulkChange(event); return; }
  if (name === 'free') { if (event.type === 'change') { R.free = event.target.checked; render(); part('[data-os="free"]')?.focus(); } return; }
  if (!R.form || !(name in R.form)) return;
  R.form[name] = event.target.valueAsNumber;
  showForm();
}

export const rentSettingsAreOpen = () => isOpen();

export function closeRentSettings() {
  serial += 1;
  const overlay = overlayElement();
  if (!overlay || overlay.hidden) return;
  overlay.hidden = true;
  closeBulk();
  document.documentElement.classList.remove('ceres-order-screen-open');
  if (returnFocus?.isConnected) returnFocus.focus();
  returnFocus = null;
}

// Without a building the list of all own buildings opens first.
export async function openRentSettings(row = null) {
  if (boardPlanningActive()) throw new Error('Exit Board Planning to change rent settings.');
  if (!BOARD?.plots) throw new Error('Open your board first.');
  await stepScreenStyles();
  returnFocus = document.activeElement;
  R = fresh();
  Object.assign(R, { player: account(), only: Boolean(row) });
  if (!overlayElement()) {
    buildStepScreen('rent-settings', { onClose: closeRentSettings, onClick, onSubmit, onChange });
    window.addEventListener('ceres:wallet-changed', () => { if (R.step === 'many') bulkWalletChanged(); else if (R.step === 'sign' && !R.signing) render(); });
    window.addEventListener('resize', () => { if (R.step === 'many' && isOpen()) bulkPageSize(); });
  }
  overlayElement().hidden = false;
  document.documentElement.classList.add('ceres-order-screen-open');
  if (row) await openBuilding(row);
  else { showStep(); await loadPage(); }
}

window.addEventListener('ceres:player-changed', closeRentSettings);
// The building's own window asks for its settings this way, because this module already depends on that window's.
window.addEventListener('ceres:rent-settings', event => { openRentSettings(event.detail).catch(error => stageToast(error.message, true)); });
