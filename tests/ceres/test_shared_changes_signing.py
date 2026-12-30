"""Regressions of the independent review of the shared staged changes: what frees a right to sign, and what may leave this computer. Simulated wallet and chain."""
from __future__ import annotations

import pytest

from tests.ceres.test_round1_flows import OPS, run
from tests.ceres.test_signed_queue import run as run_queue


@pytest.mark.parametrize("cancelled", [True, False])
def test_a_refresh_of_another_tab_never_lets_a_cancelled_transaction_leave(cancelled):
    """The other tab rewrites the saved row while the production server is being asked. A row that says "not sent" must be true."""
    run_queue(f"""
const envelope = (await prepareQueueBatch('alice', [[op('race')]]))[0];
maySend = async () => {{
  if ({str(cancelled).lower()}) localStorage.setItem('ceres:signed-queue:v1:alice', JSON.stringify(signedQueueRows('alice').map(row => ({{ ...row, state: 'cancelled', signedTransaction: null }}))));
  return 'ok';
}};
const job = await signQueuedTransaction({{ ...envelope, right: {{ id: 'right-0000000000001', page: 'page-00000000000001' }} }});
const end = await job.submitted.then(() => 'sent', error => error.broadcasted);
assert(end === ({str(cancelled).lower()} ? false : 'sent'), 'wrong ending: ' + end);
assert(broadcasts === ({str(cancelled).lower()} ? 0 : 1), 'broadcasts: ' + broadcasts);
""")


RIGHT = """
const ended = [];
askRight = async (_account, _staged, _operations, wallet) => ({ id: 'right-0000000000001', page: 'page-00000000000001', wallet, items: [] });
endRight = async (_right, outcome) => { ended.push(outcome); };
"""


@pytest.mark.parametrize("answer, outcome", [
    ("{ success: false, late: true, ambiguousBroadcast: true, stillChecking: true, walletExpired: true, relayConfirmed: true, error: 'expired' }", "left"),
    ("{ success: false, error: 'user_cancel', message: 'Request was canceled by the user.' }", "not_sent"),
])
def test_only_a_clear_no_of_the_phone_frees_the_change(answer, outcome):
    out = run(f"""
{RIGHT}
const ops = {OPS('phone', 1)};
window.hive_keychain.requestBroadcast = (account, operations, key, callback) => {{ setTimeout(() => callback({answer}), 1000); }};
__world.scenario = {{ neverSent: true }};
BroadcastGate.broadcast('alice', ops, undefined, 'Posting', {{ staged: {{ ids: ['o:1'] }} }}).catch(() => {{}});
await __advance(300000);
__mark({{ ended, state: confirmationState('alice', ops)?.state }});
""")
    assert out["state"] == "never-sent" and out["ended"] and set(out["ended"]) == {outcome}, out


def test_a_full_browser_storage_gives_the_right_back():
    out = run(f"""
{RIGHT}
saveCustomOps = () => {{ throw new Error('storage is full'); }};
let said = '';
try {{ await requestBroadcastPromise('alice', {OPS('full', 1)}, () => {{}}, 'Posting', {{ staged: {{ ids: ['o:1'] }} }}); }} catch (error) {{ said = error.message; }}
__mark({{ ended, said, wallet: __world.walletCalls }});
""")
    assert out["ended"] == ["not_sent"] and "storage is full" in out["said"] and out["wallet"] == 0, out


@pytest.mark.parametrize("asked, outcome", [(False, ["not_sent"]), (True, [])])
def test_a_wallet_that_was_never_asked_gives_the_right_back(asked, outcome):
    """An error that says "maybe sent" keeps the change held only when the wallet really had the request."""
    out = run(f"""
{RIGHT}
prepareQueueBatch = async (account, groups, authority) => groups.map(operations => ({{ account, authority, transaction: {{ operations }} }}));
walletCanSignTransaction = () => true;
signQueuedTransaction = async (_envelope, {{ onWalletRequested }}) => {{
  if ({str(asked).lower()}) onWalletRequested();
  throw Object.assign(new Error('unknown'), {{ broadcasted: true, ambiguousBroadcast: true }});
}};
let said = '';
const done = requestSignatureThroughGate('alice', {OPS('asked', 1)}, () => {{}}, 'Posting', null, {{ staged: {{ ids: ['o:1'] }} }}).catch(error => {{ said = error.message; }});
await __advance(5000);
await done;
__mark({{ ended, said }});
""")
    assert out["said"] == "unknown" and out["ended"] == outcome, out
