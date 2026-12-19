import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const confirmerSource = await readFile(new URL('../../ceres/static/shared-confirmer.js', import.meta.url), 'utf8');
const noticeSource = await readFile(new URL('../../ceres/static/confirm-notices.js', import.meta.url), 'utf8');
const stored = new Map();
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
function seed(id, state = 'confirmed', changes = {}) {
  const row = { id, attempt: 1, orphan: true, state, operations: [['custom_json', { id: 'sm_stake_change' }]],
    perOp: [{ index: 0, state }], since: new Date().toISOString(), updatedAt: new Date().toISOString(), ...changes };
  stored.set(`ceres:confirm:v2:${hashId(id)}`, JSON.stringify(row));
  return row;
}
async function loadPage() {
  const sharedUrl = `data:text/javascript;base64,${Buffer.from(confirmerSource).toString('base64')}#${Math.random()}`;
  const source = noticeSource.replace("'./shared-confirmer.js'", `'${sharedUrl}'`);
  const notices = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}#${Math.random()}`);
  return { notices, shared: await import(sharedUrl) };
}
function savedRow(id) { return JSON.parse(stored.get(`ceres:confirm:v2:${hashId(id)}`)); }

test('refused and never-sent orphans show once across reloads', async () => {
  for (const state of ['refused', 'never-sent']) {
    stored.clear();
    const operations = [['custom_json', { id: 'sm_stake_change' }]];
    const id = JSON.stringify(['alice', operations]);
    seed(id, 'pending', { operations, perOp: [{ index: 0, state: 'pending' }] });
    const first = await loadPage();
    assert.equal(first.notices.confirmNoticesHtml(), '');
    first.shared.markConfirmation('alice', operations, state, state === 'never-sent' ? { by: 'history' } : {});
    assert.match(first.notices.confirmNoticesHtml(), /card change/);
    assert.equal(savedRow(id).noticeShownKey, `${id}#1`);
    const second = await loadPage();
    assert.equal(second.notices.confirmNoticesHtml(), '');
  }
});

test('previously shown saved result is acknowledged without replay', async () => {
  stored.clear();
  stored.set('ceres:confirm-notices:baseline', '0');
  const id = 'old-result';
  seed(id);
  stored.set('ceres:confirm-notices:shown', JSON.stringify([{ k: `${id}#1`, t: Date.now() }]));
  const page = await loadPage();
  assert.equal(page.notices.confirmNoticesHtml(), '');
  assert.equal(savedRow(id).noticeShownKey, `${id}#1`);
  stored.delete('ceres:confirm-notices:shown');
  assert.equal((await loadPage()).notices.confirmNoticesHtml(), '');
});

test('pre-fix finished orphan older than this load is cleared once', async () => {
  stored.clear();
  stored.set('ceres:confirm-notices:baseline', '0');
  const id = 'stale-result';
  seed(id, 'confirmed', { updatedAt: new Date(Date.now() - 60000).toISOString() });
  const page = await loadPage();
  assert.equal(page.notices.confirmNoticesHtml(), '');
  assert.equal(savedRow(id).noticeShownKey, `${id}#1`);
});

test('odd or throwing row does not hide another notice', async () => {
  stored.clear();
  stored.set('ceres:confirm-notices:baseline', '0');
  stored.set('ceres:confirm-notices:ir9629-cleanup', String(Date.now()));
  seed('odd', 'refused', { perOp: [null, { state: 'refused', error: 'bad' }] });
  seed('good', 'refused', { perOp: [{ index: 0, state: 'refused', error: 'Healthy row distinct reason' }] });
  const page = await loadPage();
  assert.match(page.notices.confirmNoticesHtml(), /Healthy row distinct reason/);
  assert.doesNotThrow(() => page.notices.confirmNoticeFor({ get id() { throw Error('bad row'); } }));
  assert.equal(savedRow('good').noticeShownKey, 'good#1');
});

test('acknowledging with full storage neither retries nor raises the storage-full notice', async () => {
  stored.clear();
  const operations = [['custom_json', { id: 'sm_stake_change' }]];
  const id = JSON.stringify(['alice', operations]);
  const realSet = globalThis.localStorage.setItem;
  seed(id, 'confirmed', { operations });
  const second = await loadPage();
  globalThis.localStorage.setItem = () => { throw Error('QuotaExceededError'); };
  try {
    second.shared.acknowledgeConfirmationNotice(id, 1, 'confirmed', `${id}#1`);
    assert.equal(second.shared.storageIsFull(), false);
    assert.equal(second.notices.confirmStorageNotice(), null);
    await new Promise(resolve => setTimeout(resolve, 5200));
    assert.equal(second.shared.storageIsFull(), false);
  } finally { globalThis.localStorage.setItem = realSet; }
});

test('wallet-never-asked notice shows once, a later reopen shows the real result', async () => {
  stored.clear();
  const operations = [['custom_json', { id: 'sm_stake_change' }]];
  const id = JSON.stringify(['alice', operations]);
  seed(id, 'pending', { operations, perOp: [{ index: 0, state: 'pending' }] });
  const first = await loadPage();
  first.shared.markConfirmation('alice', operations, 'never-sent', { by: 'wallet-expired', error: 'The wallet was never asked.', neverAskedGeneration: 1 });
  assert.match(first.notices.confirmNoticesHtml(), /never asked/);
  const second = await loadPage();
  assert.equal(second.notices.confirmNoticesHtml(), '');
  // The attempt reopens and confirms after reload: withdraw the warning without a success pill.
  second.shared.markConfirmation('alice', operations, 'confirmed', { txId: 'abc' });
  assert.equal(second.notices.confirmNoticesHtml(), '');
  assert.doesNotMatch(second.notices.confirmNoticesHtml(), /never asked/);
  assert.equal((await loadPage()).notices.confirmNoticesHtml(), '');
});
