"""IN-1264 round 5 (guard-design.md T4, T5): the routing window around a begin the server refuses.

Real: routing-run.js, routing-window.js, and for T5 the broadcast gate and the shared confirmer (announceBegin), loaded
whole in a node vm (tests/ceres/vm_context.py). Stubbed: the routing run API, /api/confirm/intent (fetch), the wallet
(signQueuedTransaction and window.hive_keychain; it must never be called) and the confirmer clock seam (`sleep` and
`now` together, so a frozen clock is one clock)."""
import json
from pathlib import Path

import pytest

from tests.ceres.vm_context import run_in_module_context

STATIC = Path(__file__).parents[2] / "ceres" / "static"
REFUSAL = "This routing approval is no longer held for signing; Ceres released or finished it. Nothing was signed."
BEGIN_FAILED = "Ceres could not record this signing attempt, so your wallet was not opened."

COMMON = r"""
let fakeNow = Date.parse('2026-11-18T12:00:00Z');
// A sleep yields one macrotask before the frozen clock moves on, so an answer already on its way (resolved promises)
// arrives first, as it would well inside 2.5 s; an answer that never comes is cut off by the bound.
__setConfirmerClock({ sleep: (ms) => new Promise(resolve => setTimeout(() => { fakeNow += Number(ms) || 0; resolve(); }, 0)),
  now: () => fakeNow });
walletReady = () => true;
walletCanSignTransaction = () => true;
navigator.locks = { request: async (_name, options, fn) => (fn || options)() };   // (name, fn) or (name, options, fn)
const OPS = [['custom_json', { id: 'sm_land_operation', required_auths: [], required_posting_auths: ['alice'],
  json: '{"op":"swap_tokens","n":"0123456789abcdef01234567"}' }]];
const bundle = { id: 'bundle-1', wave: 0, approval: 1, operations: [] };
const record = { run_id: 'a'.repeat(32), state: 'ready', manifest: { bundles: [bundle], approval_counts: { harvest: 1 } },
  bundles: { 'bundle-1': { state: 'planned' } }, operations: {}, reservations: {}, call_budget: { stopped: false, total: 0 } };
const calls = [];
let wallet = 0;
signQueuedTransaction = async () => { wallet += 1; throw Error('the wallet must not be asked'); };
window.hive_keychain = { requestSignTx() { wallet += 1; }, requestBroadcast() { wallet += 1; } };
const ticks = async (n) => { for (let i = 0; i < n; i += 1) await new Promise(r => setTimeout(r, 0)); };
"""


def _run(body, marker):
    result = run_in_module_context(COMMON + body, entry=STATIC / "routing-run.js", check=False)
    assert marker in result.stdout, result.stdout[-2000:] + result.stderr[-2000:]
    return json.loads(result.stdout.split(marker, 1)[1].strip().splitlines()[0])


# T4 (Aletheia F4 #3): the parked review re-reads the run before anything is signed

T4 = r"""
const releasedMeanwhile = %s;
let claimed = false, statesAfterClaim = 0;
const api = async (_player, path, body) => {
  calls.push(path);
  if (path === 'state' && claimed && (statesAfterClaim += 1) === 2 && releasedMeanwhile) {
    record.bundles['bundle-1'] = { state: 'stopped' };       // the server freed it while the review was parked
  }
  if (path === 'run' || path === 'state') return record;
  if (path === 'client-report') return {};
  if (path === 'claim') {
    claimed = true;
    record.bundles['bundle-1'] = { state: 'claimed' };
    return { authority: 'Posting', member_nonces: ['m1'], operations: OPS,
      changed_amount_review: [{ operation_id: 'op-1', route_id: 'r1', resource_amount: '1', dec_amount: '1', confirmed_sale_dec: '2' }] };
  }
  if (path === 'handoff') return record;   // the one-time hand-off mark is kept by the server run record
  if (path === 'head') return { head_block_number: 1, head_block_id: '0'.repeat(40), time: '2026-11-18T12:00:00' };
  if (path === 'envelope') return record;
  if (path === 'attach') { record.bundles['bundle-1'] = { state: 'confirmed', tx_id: body.tx_id }; record.state = 'complete'; return record; }
  if (path === 'reconcile') return record;
  throw Error('unexpected endpoint ' + path);
};
let signs = 0;
const run = createRoutingRun({ player: 'alice', api,
  prepare: async (_p, groups) => [{ account: 'alice', authority: 'Posting', transaction: { operations: groups[0] } }],
  sign: async () => { signs += 1; return { txId: 'b'.repeat(40) }; } });
(async () => {
  await run.create({ preview_id: 'preview', preview_digest: 'digest' });
  calls.length = 0;
  await run.action('sign');   // claims, parks the re-priced review, then () approves it in the same flow
  await ticks(50);
  console.log('T4_RESULT ' + JSON.stringify({ calls, signs, wallet, html: run.html() }));
  process.exit(0);
})().catch(error => { console.error(error); process.exit(1); });
"""


def test_t4_a_parked_review_released_meanwhile_never_reaches_head_envelope_or_sign():
    out = _run(T4 % "true", "T4_RESULT")
    assert out["calls"][:4] == ["state", "claim", "state", "state"], out["calls"]   # parked, then read again first
    assert not {"handoff", "head", "envelope", "attach"} & set(out["calls"]), out["calls"]   # no hand-off either
    assert out["signs"] == 0 and out["wallet"] == 0
    assert "This approval was released by Ceres while it waited for your review. Nothing was signed or sent." in out["html"]


def test_t4_control_a_parked_review_still_claimed_is_signed_once():
    out = _run(T4 % "false", "T4_RESULT")
    assert out["calls"][:7] == ["state", "claim", "state", "state", "handoff", "head", "envelope"], out["calls"]   # hand-off
    assert out["signs"] == 1
    assert "released by Ceres while it waited" not in out["html"]


# T5 (Aletheia F4 #4): the server's 409 reason reaches the window; nothing else does

T5 = r"""
const mode = %s;
const broadcastOnly = %s;
if (broadcastOnly) walletCanSignTransaction = () => false;   // a broadcast-only wallet: the other begin path of the gate
const intents = [];
fetch = async (url, init) => {
  if (String(url).startsWith('/api/confirm/intent')) {
    intents.push(JSON.parse(init.body).event);
    if (mode === '409') return { ok: false, status: 409, json: async () => ({ detail: %s }) };
    if (mode === '500') return { ok: false, status: 500, json: async () => ({ detail: 'SERVER_500_DETAIL' }) };
    if (mode === 'network') throw TypeError('Failed to fetch');
    if (mode === 'timeout') return new Promise(() => {});
  }
  return { ok: false, status: 404, json: async () => ({}) };
};
const api = async (_player, path, body) => {
  calls.push(path);
  if (path === 'run' || path === 'state') return record;
  if (path === 'client-report') return {};
  if (path === 'claim') { record.bundles['bundle-1'] = { state: 'claimed' }; return { authority: 'Posting', member_nonces: ['m1'], operations: OPS }; }
  if (path === 'handoff') return record;   // the one-time hand-off mark is kept by the server run record
  if (path === 'head') return { head_block_number: 1, head_block_id: '0'.repeat(40), time: '2026-11-18T12:00:00' };
  if (path === 'envelope') return record;
  throw Error('unexpected endpoint ' + path);
};
const run = createRoutingRun({ player: 'alice', api,
  prepare: async (_p, groups) => [{ account: 'alice', authority: 'Posting',
    transaction: { operations: groups[0], expiration: '2026-11-18T12:10:00' } }] });   // the real gate signs
(async () => {
  await run.create({ preview_id: 'preview', preview_digest: 'digest' });
  const done = run.action('sign');   // a broadcast-only request may stay pending; the window is what is read
  if (!broadcastOnly) await done;
  await ticks(50);
  console.log('T5_RESULT ' + JSON.stringify({ calls, intents, wallet, html: run.html() }));
  process.exit(0);
})().catch(error => { console.error(error); process.exit(1); });
"""


def test_t5_a_refused_begin_shows_the_servers_reason_and_never_opens_the_wallet():
    out = _run(T5 % ("'409'", "false", json.dumps(REFUSAL)), "T5_RESULT")
    assert out["intents"] == ["begin"]
    assert out["wallet"] == 0
    assert REFUSAL in out["html"]
    assert BEGIN_FAILED not in out["html"]
    assert "Signing refused" in out["html"] and "Nothing was sent" not in out["html"]


def test_t5_the_nonce_refusal_text_reaches_the_window_under_its_own_heading():
    nonce = ("Another signing of this approval is already open. Ceres keeps the amounts held until that signing "
             "is settled.")
    out = _run(T5 % ("'409'", "false", json.dumps(nonce)), "T5_RESULT")
    assert out["wallet"] == 0
    assert nonce in out["html"] and "Signing refused" in out["html"]
    assert "Signed nonce" not in out["html"] and "Nothing was sent" not in out["html"]


@pytest.mark.parametrize("mode", ["500", "timeout", "network"])
def test_t5_a_begin_that_failed_otherwise_keeps_the_could_not_record_text(mode):
    out = _run(T5 % (json.dumps(mode), "false", json.dumps(REFUSAL)), "T5_RESULT")
    assert out["intents"] == ["begin"]
    assert out["wallet"] == 0
    assert BEGIN_FAILED in out["html"]
    assert REFUSAL not in out["html"] and "SERVER_500_DETAIL" not in out["html"]


def test_t5_a_broadcast_only_wallet_shows_the_servers_reason_for_a_refused_begin_too():
    out = _run(T5 % ("'409'", "true", json.dumps(REFUSAL)), "T5_RESULT")
    assert out["intents"] == ["begin"]
    assert out["wallet"] == 0
    assert REFUSAL in out["html"] and "Signing refused" in out["html"]
    assert BEGIN_FAILED not in out["html"]
