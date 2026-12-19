import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const confirmerSource = await readFile(new URL('../../ceres/static/shared-confirmer.js', import.meta.url), 'utf8');
const noticeSource = await readFile(process.env.IR9733_NOTICE_SOURCE || new URL('../../ceres/static/confirm-notices.js', import.meta.url), 'utf8');
const stored = new Map();
const listeners = new Map();
globalThis.localStorage = {
  getItem: key => stored.get(key) ?? null,
  setItem: (key, value) => stored.set(key, value),
  removeItem: key => stored.delete(key),
  key: index => [...stored.keys()][index] ?? null,
  get length() { return stored.size; },
};
globalThis.sessionStorage = { getItem: () => null, removeItem: () => {}, get length() { return 0; } };
globalThis.document = undefined;

function hashId(value) {
  let a = 0x811c9dc5, b = 0x9e3779b1;
  for (const char of value) { const c = char.charCodeAt(0); a = Math.imul(a ^ c, 16777619); b = Math.imul(b ^ c, 2246822519); }
  return (a >>> 0).toString(16).padStart(8, '0') + (b >>> 0).toString(16).padStart(8, '0');
}
function seed(id, state = 'pending', changes = {}) {
  const row = { id, account: 'alice', attempt: 1, orphan: true, state,
    operations: [['custom_json', { id: 'sm_stake_change' }]],
    perOp: [{ index: 0, state }], since: new Date().toISOString(), updatedAt: new Date().toISOString(), ...changes };
  stored.set(`ceres:confirm:v2:${hashId(id)}`, JSON.stringify(row));
  return row;
}
function savedRow(id) { return JSON.parse(stored.get(`ceres:confirm:v2:${hashId(id)}`)); }
async function loadPage() {
  const sharedUrl = `data:text/javascript;base64,${Buffer.from(confirmerSource).toString('base64')}#${Math.random()}`;
  const source = noticeSource.replace("'./shared-confirmer.js'", `'${sharedUrl}'`);
  const notices = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}#${Math.random()}`);
  return { notices, shared: await import(sharedUrl) };
}
function reset() {
  stored.clear(); listeners.clear(); globalThis.window = undefined;
  // An existing browser has already run the one-time migration and baseline.
  stored.set('ceres:confirm-notices:baseline', '0');
  stored.set('ceres:confirm-notices:ir9629-cleanup', String(Date.now()));
}

test('pending card-change orphan confirms after reload without success pill or replay', async () => {
  reset();
  const operations = [['custom_json', { id: 'sm_stake_change' }]];
  const id = JSON.stringify(['alice', operations]);
  seed(id, 'pending', { operations });
  const page = await loadPage();
  assert.equal(page.notices.confirmNoticesHtml(), '');
  page.shared.markConfirmation('alice', operations, 'confirmed', { txId: 'abc' });
  assert.equal(page.notices.confirmNoticesHtml(), '');
  assert.equal(savedRow(id).state, 'confirmed');
  assert.equal(savedRow(id).noticeShownKey, `${id}#1`);
  for (let i = 0; i < 2; i++) assert.equal((await loadPage()).notices.confirmNoticesHtml(), '');
});

test('legacy confirmed orphan stays silent across four loads when notice writes cannot persist', async () => {
  reset();
  const id = 'legacy-confirmed';
  seed(id, 'confirmed');
  globalThis.localStorage.setItem = () => { throw Error('QuotaExceededError'); };
  try {
    const displayed = [];
    for (let load = 1; load <= 4; load++) {
      displayed.push((await loadPage()).notices.confirmNoticesHtml());
      assert.equal(savedRow(id).noticeShownKey, undefined);
    }
    assert.deepEqual(displayed, ['', '', '', '']);
  } finally { globalThis.localStorage.setItem = (key, value) => stored.set(key, value); }
  assert.equal(savedRow(id).state, 'confirmed');
});

test('foreign-tab confirmed storage event stays silent; refusal still appears', async () => {
  reset();
  globalThis.window = { addEventListener: (name, fn) => {
    if (!listeners.has(name)) listeners.set(name, []);
    listeners.get(name).push(fn);
  }, dispatchEvent: () => {} };
  const page = await loadPage();
  const confirmed = seed('foreign-confirmed', 'confirmed');
  for (const fn of listeners.get('storage') || []) fn({ key: `ceres:confirm:v2:${hashId(confirmed.id)}`, newValue: JSON.stringify(confirmed) });
  assert.equal(page.notices.confirmNoticesHtml(), '');
  const refused = seed('foreign-refused', 'refused', { perOp: [{ index: 0, state: 'refused', error: 'Game rejected' }] });
  for (const fn of listeners.get('storage') || []) fn({ key: `ceres:confirm:v2:${hashId(refused.id)}`, newValue: JSON.stringify(refused) });
  assert.match(page.notices.confirmNoticesHtml(), /Game rejected/);
});

test('same-page confirmation after never-asked still has its result', async () => {
  reset();
  const operations = [['custom_json', { id: 'sm_stake_change' }]];
  const id = JSON.stringify(['alice', operations]);
  seed(id, 'pending', { operations, orphan: false });
  const page = await loadPage();
  page.shared.markConfirmation('alice', operations, 'never-sent', { by: 'wallet-expired', error: 'The wallet was never asked.' });
  assert.match(page.notices.confirmNoticesHtml(), /never asked/);
  page.shared.markConfirmation('alice', operations, 'confirmed', { txId: 'abc' });
  assert.match(page.notices.confirmNoticesHtml(), /reached Hive after all and is confirmed/);
  assert.doesNotMatch(page.notices.confirmNoticesHtml(), /never asked/);
});

test('mixed refusal retains the game reason after reload', async () => {
  reset();
  seed('mixed-result', 'refused', {
    operations: [['custom_json', { id: 'sm_stake_change' }], ['custom_json', { id: 'sm_stake_change' }]],
    perOp: [{ index: 0, state: 'confirmed' }, { index: 1, state: 'refused', error: 'Second change failed' }],
  });
  const page = await loadPage();
  assert.match(page.notices.confirmNoticesHtml(), /1 confirmed by the game, 1 refused: Second change failed/);
  assert.equal((await loadPage()).notices.confirmNoticesHtml(), '');
});

test('same-page detached retry and duplicate confirmation retain their result notices', async () => {
  reset();
  globalThis.window = { addEventListener: (name, fn) => {
    if (!listeners.has(name)) listeners.set(name, []);
    listeners.get(name).push(fn);
  }, dispatchEvent: () => {} };
  const page = await loadPage();
  const operations = [['custom_json', { id: 'sm_stake_change' }]];
  const first = page.shared.beginAttempt('alice', operations);
  page.shared.markConfirmation('alice', operations, 'never-sent', { by: 'wallet-expired', error: 'The wallet was never asked.' });
  assert.match(page.notices.confirmNoticesHtml(), /never asked/);
  page.shared.beginAttempt('alice', operations);
  const detached = savedRow(`${first.id}#a1`);
  assert.equal(detached.orphan, true);
  const confirmed = { ...detached, state: 'confirmed', rev: detached.rev + 1, updatedAt: new Date().toISOString() };
  const key = `ceres:confirm:v2:${hashId(confirmed.id)}`;
  stored.set(key, JSON.stringify(confirmed));
  for (const fn of listeners.get('storage') || []) fn({ key, newValue: JSON.stringify(confirmed) });
  assert.match(page.notices.confirmNoticesHtml(), /reached Hive after all and is confirmed/);

  const duplicate = { ...page.shared.confirmationState('alice', operations), id: `${first.id}#tx:${'a'.repeat(40)}`,
    orphan: true, state: 'confirmed', txId: 'a'.repeat(40), noticeShownKey: null, rev: 1 };
  const duplicateKey = `ceres:confirm:v2:${hashId(duplicate.id)}`;
  stored.set(duplicateKey, JSON.stringify(duplicate));
  for (const fn of listeners.get('storage') || []) fn({ key: duplicateKey, newValue: JSON.stringify(duplicate) });
  assert.match(page.notices.confirmNoticesHtml(), /signed before the page reloaded is confirmed/);
});
