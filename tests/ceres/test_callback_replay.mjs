import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const source = await readFile(new URL('../../ceres/static/shared-confirmer.js', import.meta.url), 'utf8');
const saved = new Map();
globalThis.localStorage = {
  getItem: key => saved.get(key) ?? null,
  setItem: (key, value) => saved.set(key, value),
  removeItem: key => saved.delete(key),
  get length() { return saved.size; },
  key: index => [...saved.keys()][index],
};
globalThis.window = { addEventListener() {}, dispatchEvent() {} };
globalThis.document = { visibilityState: 'hidden' };
globalThis.CustomEvent = class { constructor(type, options) { this.type = type; this.detail = options.detail; } };
const confirmer = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`);
const ops = nonce => [["custom_json", { id: 'sm_land_operation', required_posting_auths: ['alice'],
  required_auths: [], json: JSON.stringify({ n: nonce }) }]];
const settle = async () => { for (let i = 0; i < 80; i++) await Promise.resolve(); };

test('resume reports every unacknowledged callback, retains outcomes, and persists ack', async () => {
  const cases = [
    { state: 'confirmed', nonce: 'aaaaaaaaaa' },
    { state: 'refused', nonce: 'bbbbbbbbbb' },
    { state: 'pending', nonce: 'cccccccccc' },
    { state: 'pending', nonce: 'dddddddddd', mixed: true },
    { state: 'never-sent', nonce: '1111111111' },
    { state: 'confirmed', nonce: '2222222222', acked: true },
  ];
  for (const [index, item] of cases.entries()) {
    const row = confirmer.trackSigning('alice', ops(item.nonce));
    const key = [...saved.keys()].find(key => key.startsWith('ceres:confirm:v2:') && JSON.parse(saved.get(key))?.id === row.id);
    saved.set(key, JSON.stringify({ ...row, state: item.state, actionId: String(index + 1).repeat(32),
      attemptId: String(index + 1).repeat(16), beginToken: 'e'.repeat(32),
      walletCallbackTxId: String(index + 1).repeat(40), txId: String(index + 1).repeat(40),
      ...(item.state === 'never-sent' ? { neverSentBy: 'chain' } : {}),
      ...(item.acked ? { walletCallbackAckTxId: String(index + 1).repeat(40) } : {}),
      perOp: item.mixed ? [{ index: 0, state: 'refused', error: 'Game refused' }] : row.perOp }));
  }
  confirmer.__resetConfirmer();
  const intents = [];
  globalThis.fetch = async (url, request) => {
    if (String(url).includes('/api/confirm/intent')) {
      intents.push(JSON.parse(request.body));
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    return { ok: true, status: 200, json: async () => ({ operations: [{ index: 0, state: 'pending' }] }) };
  };
  confirmer.resumeConfirmations();
  await settle();
  assert.equal(intents.length, 5);
  assert.ok(intents.every(item => item.replay_completion === true));
  assert.deepEqual(intents.map(item => item.wallet_tx_id), cases.slice(0, 5).map((_, index) => String(index + 1).repeat(40)));
  assert.equal(confirmer.confirmationState('alice', ops('bbbbbbbbbb')).state, 'refused');
  assert.equal(confirmer.confirmationState('alice', ops('dddddddddd')).perOp[0].state, 'refused');
  assert.equal(confirmer.confirmationState('alice', ops('1111111111')).state, 'never-sent');
  assert.equal(confirmer.confirmationState('alice', ops('aaaaaaaaaa')).walletCallbackAckTxId, '1'.repeat(40));
  confirmer.resumeConfirmations();
  await settle();
  assert.equal(intents.length, 5);
  confirmer.__resetConfirmer();
  confirmer.resumeConfirmations();
  await settle();
  assert.equal(intents.length, 5);
});

test('a failed callback report on a final row is retried on the next resume', async () => {
  const operations = ops('eeeeeeeeee');
  const row = confirmer.trackSigning('alice', operations);
  const key = [...saved.keys()].find(key => key.startsWith('ceres:confirm:v2:') && JSON.parse(saved.get(key))?.id === row.id);
  saved.set(key, JSON.stringify({ ...row, state: 'confirmed', actionId: 'f'.repeat(32),
    attemptId: 'f'.repeat(16), beginToken: 'e'.repeat(32),
    walletCallbackTxId: 'f'.repeat(40), txId: 'f'.repeat(40) }));
  confirmer.__resetConfirmer();
  let reports = 0;
  globalThis.fetch = async (url) => {
    if (String(url).includes('/api/confirm/intent')) {
      reports += 1;
      if (reports === 1) throw Error('network unavailable');
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    return { ok: true, status: 200, json: async () => ({ operations: [{ index: 0, state: 'pending' }] }) };
  };
  confirmer.resumeConfirmations();
  await settle();
  assert.equal(reports, 1);
  assert.equal(confirmer.confirmationState('alice', operations).walletCallbackAckTxId, undefined);
  confirmer.resumeConfirmations();
  await settle();
  assert.equal(reports, 2);
  assert.equal(confirmer.confirmationState('alice', operations).walletCallbackAckTxId, 'f'.repeat(40));
});

test('a late callback B on final transaction A is replayed after a failed report', async () => {
  confirmer.__resetConfirmer();
  const operations = ops('3333333333');
  const row = confirmer.trackSigning('alice', operations);
  const key = [...saved.keys()].find(key => key.startsWith('ceres:confirm:v2:') && JSON.parse(saved.get(key))?.id === row.id);
  const txA = 'a'.repeat(40), txB = 'b'.repeat(40);
  saved.set(key, JSON.stringify({ ...row, state: 'confirmed', actionId: '3'.repeat(32),
    attemptId: '3'.repeat(16), beginToken: 'e'.repeat(32), txId: txA }));
  confirmer.__resetConfirmer();
  const reports = [];
  globalThis.fetch = async (url, request) => {
    if (!String(url).includes('/api/confirm/intent')) throw Error('unexpected outcome poll');
    reports.push(JSON.parse(request.body));
    if (reports.length === 1) throw Error('network unavailable');
    return { ok: true, status: 200, json: async () => ({ ok: true }) };
  };
  confirmer.attachTransaction('alice', operations, txB, { walletCallback: true });
  await settle();
  assert.equal(reports.length, 1);
  assert.equal(reports[0].wallet_tx_id, txB);
  assert.equal(confirmer.confirmationState('alice', operations).txId, txA);
  assert.equal(confirmer.confirmationState('alice', operations).walletCallbackAckTxId, undefined);
  confirmer.__resetConfirmer();
  confirmer.resumeConfirmations();
  await settle();
  assert.equal(reports.length, 2);
  assert.deepEqual({ action_id: reports[1].action_id, attempt: reports[1].attempt,
    wallet_tx_id: reports[1].wallet_tx_id, replay_completion: reports[1].replay_completion },
  { action_id: '3'.repeat(32), attempt: '3'.repeat(16), wallet_tx_id: txB, replay_completion: true });
  assert.equal(confirmer.confirmationState('alice', operations).txId, txA);
  assert.equal(confirmer.confirmationState('alice', operations).walletCallbackAckTxId, txB);
});

test('reload recovers a queued final callback behind four in-flight reports', async () => {
  confirmer.__resetConfirmer();
  const callbacks = [];
  for (let index = 0; index < 5; index += 1) {
    const operations = ops(`4${String(index).repeat(9)}`);
    const row = confirmer.trackSigning('alice', operations);
    const key = [...saved.keys()].find(key => key.startsWith('ceres:confirm:v2:') && JSON.parse(saved.get(key))?.id === row.id);
    const txId = String(index + 1).repeat(40);
    saved.set(key, JSON.stringify({ ...row, state: 'confirmed', actionId: String(index + 1).repeat(32),
      attemptId: String(index + 1).repeat(16), beginToken: 'e'.repeat(32), txId,
      walletCallbackTxId: txId }));
    callbacks.push(txId);
  }
  confirmer.__resetConfirmer();
  const started = [];
  const release = [];
  globalThis.fetch = async (url, request) => {
    if (!String(url).includes('/api/confirm/intent')) throw Error('unexpected outcome poll');
    started.push(JSON.parse(request.body).wallet_tx_id);
    return new Promise(resolve => release.push(() => resolve({ ok: true, status: 200, json: async () => ({ ok: true }) })));
  };
  confirmer.resumeConfirmations();
  await settle();
  assert.deepEqual(started, callbacks.slice(0, 4));
  assert.equal(confirmer.confirmationState('alice', ops('4444444444')).walletCallbackAckTxId, undefined);
  // Simulate a reload while four requests are unresolved and the fifth callback is queued.
  confirmer.__resetConfirmer();
  started.length = 0;
  release.length = 0;
  confirmer.resumeConfirmations();
  await settle();
  assert.deepEqual(started, callbacks.slice(0, 4));
  release.shift()();
  await settle();
  assert.deepEqual(started, callbacks);
  for (const complete of release) complete();
  await settle();
  assert.equal(confirmer.confirmationState('alice', ops('4444444444')).walletCallbackAckTxId, callbacks[4]);
  confirmer.__resetConfirmer();
  confirmer.resumeConfirmations();
  await settle();
  assert.deepEqual(started, callbacks);
});
