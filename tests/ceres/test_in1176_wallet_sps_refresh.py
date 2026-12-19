"""IN-1176 / IN-1284: a confirmed SPS claim puts its payout figures (liquid and staked SPS) on screen at once; the
lagging balance list only reconciles quietly afterwards. IN-1177: wallet resource icons at full opacity, others fade on hover.
Pure JS in node with injected sleep (no real timers), plus CSS source guards."""
import re
import subprocess
from pathlib import Path

from .vm_context import run_in_module_context

STATIC = Path(__file__).resolve().parents[2] / "ceres" / "static"


def _node(body: str) -> str:
    script = f"""
import assert from 'node:assert/strict';
import {{ pathToFileURL }} from 'node:url';
globalThis.window = new EventTarget();
globalThis.CustomEvent = class extends Event {{ constructor(t, o = {{}}) {{ super(t); this.detail = o.detail; }} }};
const settle = await import(pathToFileURL(process.argv[1] + '/wallet-settle.js'));
const bus = await import(pathToFileURL(process.argv[1] + '/balances-bus.js'));
{body}
console.log('OK');
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script, str(STATIC)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return result.stdout


PAYOUT = "{ block_num: 111744986, delegated: '51.395', delegates: 3, staked: { before: '444443.509', after: '444597.698', change: '154.189' }, liquid: { before: '0.000', after: '50.983', change: '50.983' } }"


def test_payout_puts_the_claim_figures_on_screen_and_a_lagging_list_cannot_undo_them():
    # IN-1284: the 17 Nov payout (validator block 111744986) is applied as absolute figures; a list read still at the
    # pre-claim figures keeps the payout figures (stale); the list at the payout figures agrees (not stale).
    _node(f"""
const overlay = settle.claimOverlay('player0006', 'bcda', {PAYOUT}, 1000);
assert.deepEqual(overlay.before, {{ SPS: 0, SPSP: 444443.509 }});
assert.deepEqual(overlay.after, {{ SPS: 50.983, SPSP: 444597.698 }});
const logs = []; const log = (...a) => logs.push(a);
const lagging = {{ account: {{ SPS: 0, SPSP: 444443.509 }} }};
assert.equal(settle.applyOverlay(lagging, overlay, {{ log, now: 2000 }}).stale, true);
assert.deepEqual(lagging.account, {{ SPS: 50.983, SPSP: 444597.698 }});
const half = {{ account: {{ SPS: 0, SPSP: 444597.698 }} }};          // staked caught up, liquid not yet
assert.equal(settle.applyOverlay(half, overlay, {{ log, now: 2000 }}).stale, true);
assert.equal(half.account.SPS, 50.983);
const agreed = {{ account: {{ SPS: 50.983, SPSP: 444597.698 }} }};
assert.equal(settle.applyOverlay(agreed, overlay, {{ log, now: 2000 }}).stale, false);
assert.equal(logs.length, 0);
assert.equal(settle.claimOverlay('player0006', 'x', null), null);
""")


def test_a_disagreeing_list_keeps_the_validator_figure_and_only_logs_it():
    # (maintainer ruling): a later balance list that differs from the validator figures by more than rounding (0.002)
    # does not replace them: the validator wins, nothing is shown, the difference is logged on the console only.
    _node(f"""
const overlay = settle.claimOverlay('player0006', 'bcda', {PAYOUT}, 1000);
const logs = []; const log = (...a) => logs.push(a);
const other = {{ account: {{ SPS: 51.5, SPSP: 444597.698 }} }};
assert.equal(settle.applyOverlay(other, overlay, {{ log, now: 2000 }}).stale, true);
assert.equal(other.account.SPS, 50.983);                     // the validator wins
assert.equal(other.account.SPSP, 444597.698);
assert.equal(logs.length, 1);
assert.match(logs[0][0], /\[ceres\] SPS reconciliation/);
assert.deepEqual(logs[0][1], {{ figure: 'SPS', shown: 50.983, list: 51.5, tx: 'bcda' }});
// within rounding (0.002) the list agrees, and from then on it wins
const close = {{ account: {{ SPS: 50.985, SPSP: 444597.697 }} }};
assert.equal(settle.applyOverlay(close, overlay, {{ log, now: 2000 }}).stale, false);
assert.deepEqual(close.account, {{ SPS: 50.985, SPSP: 444597.697 }});
// expired overlay: no change
const late = {{ account: {{ SPS: 0, SPSP: 1 }} }};
const fresh = settle.claimOverlay('player0006', 'bcda', {PAYOUT}, 1000);
assert.equal(settle.applyOverlay(late, fresh, {{ log, now: 1000 + settle.OVERLAY_MS + 1 }}).expired, true);
assert.equal(late.account.SPS, 0);
""")


def test_after_the_list_caught_up_a_figure_equal_to_the_pre_claim_one_is_the_players_own_change():
    # sold all liquid SPS after the list had shown the payout: the list's 0 equals the pre-claim 0 but is no longer lag
    _node(f"""
const overlay = settle.claimOverlay('player0006', 'bcda', {PAYOUT}, 1000);
const logs = []; const log = (...a) => logs.push(a);
assert.equal(settle.applyOverlay({{ account: {{ SPS: 50.983, SPSP: 444597.698 }} }}, overlay, {{ log, now: 2000 }}).stale, false);
const sold = {{ account: {{ SPS: 0, SPSP: 444597.698 }} }};
assert.equal(settle.applyOverlay(sold, overlay, {{ log, now: 3000 }}).stale, false);
assert.equal(sold.account.SPS, 0);                            // the list wins, no stale 50.983
""")


def test_reconciliation_is_a_short_bounded_quiet_schedule():
    _node("""
const d = settle.RECONCILE_DELAYS_MS;
assert.ok(d.length <= 4 && d.reduce((a, b) => a + b, 0) <= 60000, d);
let reads = 0; const sleeps = [];
assert.equal(await settle.reconcileReads({ read: async () => { reads++; }, pending: () => reads < 2, sleep: async ms => { sleeps.push(ms); } }), true);
assert.equal(reads, 2); assert.deepEqual(sleeps, d.slice(0, 2));
reads = 0;
assert.equal(await settle.reconcileReads({ read: async () => { reads++; }, pending: () => true, sleep: async () => {} }), false);
assert.equal(reads, d.length);
reads = 0; let closed = false;
assert.equal(await settle.reconcileReads({ read: async () => { reads++; closed = true; }, pending: () => true, stop: () => closed, sleep: async () => {} }), false);
assert.equal(reads, 1);
assert.equal(settle.spsFigures({ issues: ['x'], account: null }), null);
""")


def test_second_claim_without_a_known_transaction_id_still_notifies():
    # Real wallet-claim.js check(): the shared confirmer answers "confirmed" with txId null for two claims with different
    # nonces; the bus ids differ ("claim:<nonce>", never both "claim:null", which the bus would drop), so the second claim still notifies.
    body = """
const ids = [];  // the bus drops a repeated id, so two delivered events prove two distinct ids
window.dispatchEvent = event => { if (event.type === 'ceres:balances-changed') ids.push(event.detail.assets.join()); return true; };
confirmAction = async () => ({ state: 'confirmed', result: { status: 'confirmed', total: '1.000', claimed: [] }, txId: null });
(async () => {
  for (const nonce of ['a'.repeat(16), 'b'.repeat(16)]) {
    const D = { player: 'player0006', generation: 0, error: '', signing: false, busy: false,
      claim: { busy: false, review: null, pending: { nonce, ops: [['custom_json', {}]], total: '1.000', status: 'pending' }, checking: false } };
    await claimAction(D, 'verify', () => {}, () => D.player, async () => {});
    for (let i = 0; i < 200 && D.claim.pending?.status !== 'confirmed'; i++) await new Promise(r => setTimeout(r, 0));
  }
  if (ids.length !== 2) throw Error('second claim without txId was swallowed by the bus: ' + JSON.stringify(ids));
  console.log('IN1176_NONCE_OK');
})().then(() => process.exit(0), e => { console.error(e); process.exit(1); });
"""
    result = run_in_module_context(body, entry=STATIC / "wallet-claim.js")
    assert "IN1176_NONCE_OK" in result.stdout


def test_late_card_retry_does_not_lose_a_confirmation_that_arrives_afterwards():
    # 30 s without a game answer -> "Claim not confirmed" (late); the player presses "Review claim again"; the game's
    # confirmation arrives at 45 s: the result card, the payout figures and balancesChanged still happen.
    body = """
const events = [];
window.dispatchEvent = event => { if (event.type === 'ceres:balances-changed') events.push(event.detail.id); return true; };
let t = 1000000; Date.now = () => t;
let release;
confirmAction = async ({ onUpdate }) => {
  t += 30000; onUpdate();                       // the 30 s cap passes with no answer
  await new Promise(r => { release = r; });     // the game answers later
  t += 15000;
  return { state: 'confirmed', result: { status: 'confirmed', total: '205.585', claimed: [],
    payout: { block_num: 1, delegated: '51.395', delegates: 3, staked: { before: '10', after: '164.189', change: '154.189' }, liquid: { before: '0', after: '50.983', change: '50.983' } } }, txId: 'a'.repeat(40) };
};
(async () => {
  const D = { player: 'player0006', generation: 0, error: '', signing: false, busy: false, wallet: { account: { SPS: 0, SPSP: 10 } },
    claim: { busy: false, review: null, pending: { nonce: 'c'.repeat(16), ops: [['custom_json', {}]], total: '205.585', status: 'pending', phase: 'sent', sent_at: t }, checking: false } };
  const render = () => {};
  claimAction(D, 'verify', render, () => D.player, async () => {});
  for (let i = 0; i < 50 && D.claim.pending?.phase !== 'late'; i++) await new Promise(r => setTimeout(r, 0));
  if (D.claim.pending?.phase !== 'late') throw Error('not late');
  const lateCard = claimHtml(D);   // title and button only, no explanatory paragraph
  if (!lateCard.includes('Claim not confirmed') || !lateCard.includes('Review claim again') || lateCard.includes('<p>')) throw Error('late card wrong: ' + lateCard);
  await claimAction(D, 'retry', render, () => D.player, async () => {});   // "Review claim again"
  release();
  for (let i = 0; i < 200 && D.claim.pending?.status !== 'confirmed'; i++) await new Promise(r => setTimeout(r, 0));
  if (D.claim.pending?.status !== 'confirmed') throw Error('late confirmation lost: ' + JSON.stringify(D.claim.pending));
  if (D.wallet.account.SPS !== 50.983 || D.wallet.account.SPSP !== 164.189) throw Error('figures not applied: ' + JSON.stringify(D.wallet.account));
  if (events.length !== 2) throw Error('balancesChanged not fired for the confirm and the payout: ' + JSON.stringify(events));
  if (!claimHtml(D).includes('SPS rewards claimed')) throw Error('result card not shown');
  console.log('IN1268_LATE_RETRY_OK');
})().then(() => process.exit(0), e => { console.error(e); process.exit(1); });
"""
    result = run_in_module_context(body, entry=STATIC / "wallet-claim.js")
    assert "IN1268_LATE_RETRY_OK" in result.stdout


def test_wallet_listener_reconciles_quietly_and_has_no_waiting_state():
    source = (STATIC / "regional-dec.js").read_text(encoding="utf-8")
    assert "import { applyOverlay, ownChangeEnds, reconcileReads, spsFigures } from './wallet-settle.js';" in source
    assert "reconcileReads({ read: () => loadWallet({ quiet: true })" in source
    assert "applyOverlay(D.wallet, D.spsClaim)" in source
    resources = (STATIC / "wallet-resources.js").read_text(encoding="utf-8")
    for gone in ("Updating…", "data-settle-waiting", "data-settle-note", "settleNote"):
        assert gone not in resources and gone not in source, gone
    assert "SETTLE_NOTE" not in (STATIC / "wallet-settle.js").read_text(encoding="utf-8")


def test_wallet_icons_are_fully_visible_and_others_fade_on_hover_focus_and_touch():
    css = (STATIC / "ceres.css").read_text(encoding="utf-8")
    start = css.index(".edge-tray .edge-opt:not(.edge-tray-chevron),")
    block = css[start:css.index("@media (prefers-reduced-motion: reduce) { .edge-opt", start)]
    assert ".edge-tray .edge-opt:not(.edge-tray-chevron)," in block and "{ opacity: 1; }" in block
    assert ".edge-tray:has(.edge-opt:not(.edge-tray-chevron):is(:hover, :focus-visible, :active)) .edge-opt:not(.edge-tray-chevron):not(:is(:hover, :focus-visible, :active))" in block
    # the "Slide in" chevron keeps its old behaviour: every selector of the block that names the tray excludes it
    assert block.count("edge-tray-chevron") >= 3 and ".edge-tray .edge-opt," not in block
    assert ".wallet-tabs--icons:has(" in block and "{ opacity: .55; }" in block
    # opacity only: nothing in the block may change size or position
    rules = re.findall(r"\{([^}]*)\}", re.sub(r"/\*.*?\*/", "", block, flags=re.S))
    assert rules and all(re.fullmatch(r"\s*opacity: [.\d]+;\s*", rule) for rule in rules)
    # the frozen base rules still carry their own declarations
    assert ".edge-opt:hover { opacity: .8; }" in css


_POLL_HARNESS = """
const events = [];
window.dispatchEvent = event => { if (event.type === 'ceres:balances-changed') events.push(event.detail.assets.join()); return true; };
let t = 1000000; Date.now = () => t;
const asks = [];
const realPoll = pollPayout; let polled = null, cardAtConfirm = null, started = null;
// the card as the confirm shows it, taken the moment the poll starts (simulated sleeps run the whole poll at once)
pollPayout = opts => { cardAtConfirm = claimHtml(D); started = t; return (polled = realPoll({ ...opts, now: () => t, sleep: async ms => { t += ms; } })); };
const PAYOUT = { block_num: 50000003, delegated: '30.864', delegates: 3, staked: { before: '1000.000', after: '1092.592', change: '92.592' }, liquid: { before: '7.250', after: '11.375', change: '4.125' } };
confirmAction = async () => ({ state: 'confirmed', result: { status: 'confirmed', total: '123.456', claimed: [], block_num: 50000000 }, txId: 'a'.repeat(40) });
const D = { player: 'sample-claimant', generation: 0, error: '', signing: false, busy: false, wallet: { account: { SPS: 7.25, SPSP: 1000 } },
  claim: { busy: false, review: null, pending: { nonce: 'd'.repeat(16), ops: [['custom_json', {}]], total: '123.456', status: 'pending', phase: 'sent', sent_at: t }, checking: false } };
let renders = 0; const render = () => { renders++; };
async function claimAndPoll() {
  claimAction(D, 'verify', render, () => D.player, async () => {});
  for (let i = 0; i < 200 && !polled; i++) await new Promise(r => setTimeout(r, 0));
  if (!polled) throw Error('no payout poll started after the confirm');
  const confirmedCard = cardAtConfirm;
  if (!confirmedCard.includes('SPS rewards claimed') || !confirmedCard.includes('123.456') || confirmedCard.includes('data-claim-payout')) throw Error('confirm card wrong: ' + confirmedCard);
  const result = await polled;
  return { result, started, confirmedCard };
}
"""


def test_the_payout_arrives_after_the_confirm_and_changes_the_figures_silently():
    # the total shows at once; about once a second the page asks for the payout; when it arrives (here 30 s
    # after the confirm) the card gets its rows and the wallet its figures, without any waiting text in between.
    body = _POLL_HARNESS + """
fetch = async (url, init) => {
  if (!String(url).startsWith('/api/wallet/claim/payout')) throw Error('unexpected ' + url);
  asks.push([t, JSON.parse(init.body)]); t += 1200;
  return { ok: true, json: async () => ({ payout: t - asks[0][0] >= 30000 ? PAYOUT : null, final: false }) };
};
(async () => {
  const { result, started } = await claimAndPoll();
  if (!result) throw Error('payout never applied');
  if (t - started < 30000 || t - started > 33000) throw Error('arrived at ' + (t - started));
  const gaps = asks.slice(1).map((a, i) => a[0] - asks[i][0]);
  if (gaps.some(g => g < 1000 || g > 2500)) throw Error('not about once a second: ' + gaps);
  if (JSON.stringify(asks[0][1]) !== JSON.stringify({ tx_id: 'a'.repeat(40), block_num: 50000000, total: '123.456' })) throw Error('ask body ' + JSON.stringify(asks[0][1]));
  const card = claimHtml(D);
  for (const want of ['Staked SPS', '+92.592', '1,092.592', 'Liquid SPS', '+4.125', '11.375', 'To SPS delegators', '30.864']) if (!card.includes(want)) throw Error('missing ' + want + ': ' + card);
  if (D.wallet.account.SPS !== 11.375 || D.wallet.account.SPSP !== 1092.592) throw Error('wallet figures ' + JSON.stringify(D.wallet.account));
  if (events.length !== 2) throw Error('bus events ' + JSON.stringify(events));
  console.log('IR9586_ARRIVES_OK');
})().then(() => process.exit(0), e => { console.error(e); process.exit(1); });
"""
    result = run_in_module_context(body, entry=STATIC / "wallet-claim.js")
    assert "IR9586_ARRIVES_OK" in result.stdout, result.stdout + result.stderr


def test_a_validator_that_never_answers_ends_quietly_after_60_s_and_keeps_the_total():
    # (maintainer ruling): no payout within 60 s -> the page stops asking, keeps the claim line, shows nothing else
    body = _POLL_HARNESS + """
fetch = async (url, init) => { asks.push([t]); t += 4000; throw Error('validator did not answer'); };
(async () => {
  const { result, started, confirmedCard } = await claimAndPoll();
  if (result !== null) throw Error('a payout appeared from nowhere');
  if (t - started < 60000 || t - started > 65000) throw Error('stopped at ' + (t - started));
  const n = asks.length; for (let i = 0; i < 20; i++) await new Promise(r => setTimeout(r, 0));
  if (asks.length !== n) throw Error('kept asking after 60 s');
  const card = claimHtml(D);
  if (card !== confirmedCard) throw Error('card changed: ' + card);
  if (/updating|waiting|loading|spinner|<p>/i.test(card)) throw Error('waiting text: ' + card);
  if (D.claim.pending.status !== 'confirmed' || D.wallet.account.SPS !== 7.25 || D.wallet.account.SPSP !== 1000) throw Error('state ' + JSON.stringify([D.claim.pending, D.wallet]));
  if (events.length !== 1) throw Error('bus events ' + JSON.stringify(events));
  console.log('IR9586_NEVER_OK');
})().then(() => process.exit(0), e => { console.error(e); process.exit(1); });
"""
    result = run_in_module_context(body, entry=STATIC / "wallet-claim.js")
    assert "IR9586_NEVER_OK" in result.stdout, result.stdout + result.stderr


def test_the_players_own_later_sps_change_ends_the_claim_overlay():
    # (Aletheia 1): the bus carries the event id; claim ids keep the overlay, any other id (or none) ends it, so a
    # list that differs because of a later swap/harvest is shown instead of the old claim figure.
    _node(f"""
const got = [];
const off = bus.onBalancesChanged(r => got.push(r), {{ player: 'player0006', delay: 0 }});
bus.balancesChanged({{ player: 'player0006', assets: ['SPS'], id: 'claim:abc' }});
bus.balancesChanged({{ player: 'player0006', assets: ['SPS'], id: 'wallet-game:x' }});
bus.balancesChanged({{ player: 'player0006', assets: ['SPS'] }});
await new Promise(r => setTimeout(r, 20)); off();
assert.deepEqual(got[0].ids, ['claim:abc', 'wallet-game:x', null]);
assert.equal(settle.ownChangeEnds(['claim:abc', 'claim-payout:abc']), false);
assert.equal(settle.ownChangeEnds(['claim:abc', 'wallet-game:x']), true);
assert.equal(settle.ownChangeEnds([null]), true);
const overlay = settle.claimOverlay('player0006', 'bcda', {PAYOUT}, 1000);
let D = {{ spsClaim: overlay }};
if (settle.ownChangeEnds(['claim:abc'])) D.spsClaim = null;
assert.ok(D.spsClaim);
if (settle.ownChangeEnds(['wallet-game:x'])) D.spsClaim = null;
const list = {{ account: {{ SPS: 40, SPSP: 444597.698 }} }};
if (D.spsClaim) settle.applyOverlay(list, D.spsClaim, {{ now: 2000 }});
assert.equal(list.account.SPS, 40);
""")
    source = (STATIC / "regional-dec.js").read_text(encoding="utf-8")
    assert "onBalancesChanged(({ assets, ids })" in source
    assert "if (assets.includes('SPS') && ownChangeEnds(ids)) D.spsClaim = null;" in source


def test_a_newer_claim_stops_the_old_payout_poll_and_the_payout_ask_has_a_timeout():
    # (Aletheia 4, 5): claim B started while A's poll runs -> A's payout is never applied; the ask is abortable.
    body = _POLL_HARNESS + """
let signal = null;
fetch = async (url, init) => {
  signal = init.signal;
  if (asks.length === 1) D.claim.pending = { nonce: 'e'.repeat(16), status: 'pending', phase: 'sent' };
  const n = asks.length; asks.push([t]); t += 1200;
  return { ok: true, json: async () => ({ payout: n >= 1 ? PAYOUT : null, final: false }) };
};
(async () => {
  const { result } = await claimAndPoll();
  if (result !== null) throw Error('the old claim applied its payout after a newer claim started');
  if (D.spsClaim) throw Error('overlay set by the old claim');
  if (!signal || typeof signal.aborted !== 'boolean') throw Error('payout ask has no abort signal');
  console.log('IR9586_NEWER_OK');
})().then(() => process.exit(0), e => { console.error(e); process.exit(1); });
"""
    result = run_in_module_context(body, entry=STATIC / "wallet-claim.js")
    assert "IR9586_NEWER_OK" in result.stdout, result.stdout + result.stderr


def test_staked_and_liquid_rows_render_separately():
    # (Aletheia 6): no auto-claimed rewards -> liquid is null, the Staked row still shows.
    body = _POLL_HARNESS + """
(async () => {
  await claimAndPoll().catch(() => null);
  D.claim.pending = { ...D.claim.pending, status: 'confirmed', phase: 'done', total: '123.456', payout: { staked: PAYOUT.staked, liquid: null, delegated: '0' } };
  const card = claimHtml(D);
  if (!card.includes('Staked SPS') || card.includes('Liquid SPS')) throw Error(card);
  D.claim.pending.payout = { staked: null, liquid: PAYOUT.liquid, delegated: '0' };
  const card2 = claimHtml(D);
  if (card2.includes('Staked SPS') || !card2.includes('Liquid SPS')) throw Error(card2);
  console.log('IR9586_ROWS_OK');
})().then(() => process.exit(0), e => { console.error(e); process.exit(1); });
"""
    result = run_in_module_context(body, entry=STATIC / "wallet-claim.js")
    assert "IR9586_ROWS_OK" in result.stdout, result.stdout + result.stderr
