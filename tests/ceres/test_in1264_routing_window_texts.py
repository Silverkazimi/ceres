"""IN-1264 round 2 (Aletheia 4, 8, 9, 11): the routing window's error and stop texts fit what happened.

Real routing-window.js rendered in node; only the run record is built here."""
from pathlib import Path

from tests.ceres.vm_context import run_in_module_context

STATIC = Path(__file__).resolve().parents[2] / "ceres" / "static"


def test_routing_window_error_and_stop_texts_fit_what_happened():
    run_in_module_context(r"""
const operation = { id: 'op', kind: 'sell', source_region: 'PR-BRL-41', source_symbol: 'WOOD', destination_symbol: 'DEC',
  members: [{ nonce: 'n1', kind: 'sale_dec', route_id: 'r1', source_amount: '10', source_percent: '25', protected_minimum: '1' }] };
const bundle = { id: 'b1', wave: 0, approval: 1, operations: [operation] };
const rec = (runState, state, txId) => ({ run_id: 'x', state: runState, manifest: { bundles: [bundle], approval_counts: { routing: 1 } },
  bundles: { b1: { state, ...(txId ? { tx_id: txId } : {}) } },
  operations: { op: { state: 'outcome_unknown', members: { n1: { state: 'outcome_unknown' } } } }, call_budget: { total: 2 } });
const text = html => html.replace(/<template[\s\S]*?<\/template>/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
const must = (html, part, why) => { if (!text(html).includes(part)) throw Error(why + ': missing "' + part + '" in ' + text(html)); };
const never = (html, part, why) => { if (text(html).includes(part)) throw Error(why + ': found "' + part + '"'); };
const BEGIN = 'Ceres could not record this signing attempt, so your wallet was not opened. Nothing was signed or sent.';

// Finding 4 and 9: a refused begin says "Signing did not start", the pill says "Not signed", never "Awaiting wallet".
const begin = routingWindowHtml(rec('ready', 'claimed'), { player: 'alice', error: BEGIN, errorKind: 'begin', beginFailedBundleId: 'b1' });
must(begin, 'Signing did not start', 'begin heading');
must(begin, 'Not signed', 'begin pill label');
must(begin, 'frees them once it shows a newer action of yours (any signed action)', 'what the server really does (M3)');
must(begin, 'at least 15 minutes later', 'retry wording matches OPEN_RETRY_S (M3)');
never(begin, 'Awaiting wallet', 'finding 4');
never(begin, 'Please try again', 'finding 3');
if (!/class="r3-run-error" role="alert"/.test(begin)) throw Error('the begin failure is not an alert');

// Round 6: a begin the server refused has its own heading and pill, and never says "Nothing was sent".
const refusedHtml = routingWindowHtml(rec('ready', 'claimed'), { player: 'alice', error: 'SERVER REASON', errorKind: 'refused', beginFailedBundleId: 'b1' });
must(refusedHtml, 'Signing refused', 'refused heading');
must(refusedHtml, 'SERVER REASON', 'refused shows the server text');
never(refusedHtml, 'Nothing was sent', 'refused heading is not the generic one');
never(refusedHtml, 'Signing did not start', 'refused is not the could-not-record failure');

// Finding 9: other errors get their own heading.
const generic = routingWindowHtml(rec('ready', 'planned'), { player: 'alice', error: 'Connect your Posting wallet before signing.', errorKind: 'alert' });
must(generic, 'Nothing was sent', 'generic heading');
never(generic, 'Signing did not start', 'generic is not a signing failure');
const stopFail = routingWindowHtml(rec('ready', 'planned'), { player: 'alice', error: 'Network error', errorKind: 'stop' });
must(stopFail, 'The run was not stopped', 'stop failure heading');
never(stopFail, 'Signing did not start', 'stop failure is not a signing failure');
never(stopFail, 'Nothing was signed', 'stop failure pill');

// Finding 8: an error after Stop is still shown, next to the stopped notice.
const afterStop = routingWindowHtml(rec('stopped', 'outcome_unknown'), { player: 'alice', error: 'The transaction has not expired yet', errorKind: 'release', beginFailedBundleId: 'b1' });
must(afterStop, 'This approval is still held', 'release refusal after Stop');
must(afterStop, 'The transaction has not expired yet', 'release refusal text after Stop');
must(afterStop, 'Run stopped. Nothing more will be sent.', 'stopped notice');

// Stopped-notice branches (finding 11 and the text of finding 2).
const unbegun = routingWindowHtml(rec('stopped', 'outcome_unknown'), { player: 'alice', beginFailedBundleId: 'b1' });
must(unbegun, 'Nothing from this approval was signed or sent.', 'stopped after a refused begin (IN-1284)');
must(unbegun, 'until no copy of it can still reach Hive', 'no times known: no invented clock');
never(unbegun, '65 minutes', 'IN-1284: no long wait in the text');
// IN-1284: a verified envelope gives a clock time 2 minutes after its expiry (about 12 minutes after the claim).
const T = Date.UTC(2030, 0, 1, 12, 0, 0) / 1000;
const clockOf = s => new Date(s * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
const enveloped = rec('stopped', 'outcome_unknown');
enveloped.bundles.b1 = { state: 'outcome_unknown', claimed_at: T, verified_envelope_expiry: T + 600 };
if (heldUntil(enveloped.bundles.b1) !== T + 720) throw Error('envelope bound is expiry + 120 s');
if (heldUntil({ claimed_at: T }) !== T + 3900) throw Error('no envelope: claim + 3900 s');
if (heldUntil({ claimed_at: T, verified_envelope_expiry: T + 600, held_until: T + 800 }) !== T + 800) throw Error('server bound wins');
const timed = heldRelease(enveloped.bundles.b1, (T + 120) * 1000);
if (!timed.includes(`held until ${clockOf(T + 720)} (in about 10 minutes), when no copy of it can still reach Hive`)) throw Error('clock time: ' + timed);
const enveHtml = routingWindowHtml(enveloped, { player: 'alice', beginFailedBundleId: 'b1' });
must(enveHtml, `held until ${clockOf(T + 720)}`, 'the window shows the clock time');
must(unbegun, 'frees them once it shows a newer action of yours (any signed action)', 'stopped after a refused begin: release');
// Round 3 (M1): a begun claim with no id after Stop says what the server really does, not "releases it as soon as proven".
const begunHeld = routingWindowHtml(rec('stopped', 'outcome_unknown'), { player: 'alice' });
// Aletheia F3 #3: no checked envelope -> no promised time; a never-answered wallet is said to stay held.
must(begunHeld, 'without a transaction Ceres had checked', 'begun, no envelope');
must(begunHeld, 'If your wallet never answered, Ceres cannot prove that nothing was sent, so it keeps the amounts held', 'F3 #3 honest hold');
never(begunHeld, 'held until 1', 'no clock time without a bound');
const begunEnv = rec('stopped', 'outcome_unknown');
begunEnv.bundles.b1 = { state: 'outcome_unknown', claimed_at: 1893499200, verified_envelope_expiry: 1893499800 };
const begunEnvHtml = routingWindowHtml(begunEnv, { player: 'alice' });
must(begunEnvHtml, 'handed to your wallet but no transaction came back', 'begun with envelope, no id, stopped');
must(begunEnvHtml, 'when no copy of it can still reach Hive', 'begun with envelope: the time');
must(begunEnvHtml, 'checked like any signed approval instead', 'M1 found copy, envelope');
must(begunHeld, 'frees them once it shows a newer action of yours (any signed action) and no copy of this approval', 'M1 release condition');
must(begunHeld, 'it is checked like any signed approval', 'M1 found copy');
never(begunHeld, 'releases it as soon as it is proven', 'M1 old promise');
never(begunHeld, 'Nothing from this approval was signed', 'a begun approval may have been signed');
never(unbegun, 'Signing did not start', 'a Stop clears the old error');
const sent = routingWindowHtml(rec('stopped', 'outcome_unknown', 'a'.repeat(40)), { player: 'alice' });
must(sent, 'held until Hive lets it expire', 'stopped with a transaction id');
never(sent, 'Nothing from this approval was signed', 'an id-carrying approval may have been sent');
const nothingHeld = { ...rec('stopped', 'stopped'), operations: { op: { state: 'stopped', members: { n1: { state: 'stopped' } } } } };
const clean = routingWindowHtml(nothingHeld, { player: 'alice' });
must(clean, 'Run stopped. Nothing more will be sent.', 'clean stop');
must(clean, 'Start a new run whenever you are ready.', 'finding 11: the other stopped branch');
never(clean, 'held', 'nothing is held after a clean stop');
if (/data-r3="stop"/.test(unbegun) || /data-r3="stop"/.test(clean)) throw Error('a stopped run still offers Stop');
""", entry=STATIC / "routing-window.js")
