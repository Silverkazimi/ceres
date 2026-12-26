""": saved HiveAuth sign-in must recover to a fresh QR without a live server."""

import pytest

from tests.ceres.test_account_menu import run


SETUP = r"""
selectAccountWallet('alice', 'hiveauth');
const baseFetch = fetch;
fetch = (url, init) => String(url).startsWith('/api/me/')
  ? Promise.resolve({ status: 404, json: async () => ({}), headers: { get() { return null; } } })
  : baseFetch(url, init);
window.fetch = fetch;
localStorage.setItem('ceres:hiveauth-session:v1:alice', JSON.stringify({
  account: 'alice', username: 'alice', token: 'saved-token', key: 'saved-key', expire: Date.now() + 60000,
}));
const oldWorker = createHiveAuthWorker('alice', Date.now() + 60000);
mountAccountMenu();
__button.click({ stopPropagation() {} });
const click = action => __panel.click({
  target: { closest: selector => selector === '[data-account]' ? { dataset: { account: action }, disabled: false } : null },
  stopPropagation() {},
});
click('player0021');
await new Promise(resolve => setTimeout(resolve, 20));
const challenge = oldWorker.messages.find(message => message.action === 'challenge');
if (!challenge || oldWorker.messages.some(message => message.action === 'connect')) throw Error('saved session did not select challenge');
if (!__panel.innerHTML.includes('Confirm in the Hive Keychain app') || __panel.innerHTML.includes('wallet-qr')) throw Error('saved session did not reproduce no-QR wait');
if (!walletControlsHtml('alice').includes('data-wallet-pair-again')) throw Error('shared wallet request has no QR recovery action');
"""


def test_saved_session_wait_offers_pair_again_and_new_qr():
    run(SETUP + r"""
if (!__panel.innerHTML.includes('data-account="pair-again"') || !__panel.innerHTML.includes('Pair again with a QR code')) throw Error('no recovery action while the old phone pairing is silent');
click('pair-again');
const newWorker = __workers.at(-1);
const connect = newWorker?.messages.find(message => message.action === 'connect');
if (newWorker === oldWorker || !oldWorker.terminated || !connect || connect.message !== 'login text' || connect.credentials) throw Error('pair again did not start a fresh login QR request');
if (localStorage.getItem('ceres:hiveauth-session:v1:alice')) throw Error('pair again kept obsolete saved pairing');
newWorker.onmessage({ data: { id: connect.id, type: 'auth-wait', link: 'has://new-pairing', svg: '<svg></svg>' } });
if (!__panel.innerHTML.includes('HiveAuth connection QR code') || !__panel.innerHTML.includes('has://new-pairing')) throw Error('fresh QR missing after pair again');
const expire = Date.now() + 60000;
newWorker.onmessage({ data: { id: connect.id, type: 'connected', account: 'alice', expire,
  credentials: { account: 'alice', username: 'alice', token: 'new-token', key: 'new-key', expire }, signature: 'a'.repeat(130) } });
await new Promise(resolve => setTimeout(resolve, 20));
if (!hasSession('alice') || !__panel.innerHTML.includes('Signed in as alice')) throw Error('fresh QR approval did not complete the original sign-in');
""")


@pytest.mark.parametrize("response", ["challenge-failed", "declined", "not-sent"])
def test_rejected_challenge_automatically_starts_fresh_qr(response):
    run(SETUP + r"""
oldWorker.onmessage({ data: { id: challenge.id, type: RESPONSE } });
const newWorker = __workers.at(-1);
const connect = newWorker?.messages.find(message => message.action === 'connect');
if (newWorker === oldWorker || !oldWorker.terminated || !connect || connect.message !== 'login text' || connect.credentials) throw Error('failed challenge did not restart sign-in with fresh pairing');
newWorker.onmessage({ data: { id: connect.id, type: 'auth-wait', link: 'has://after-error', svg: '<svg></svg>' } });
if (!__panel.innerHTML.includes('HiveAuth connection QR code')) throw Error('automatic fallback QR missing');
click('cancel');
""".replace("RESPONSE", repr(response)))


PAIR = r"""
selectAccountWallet('alice', 'hiveauth');
const answers = [];
const fail = reason => { const worker = __workers.at(-1); worker.onmessage({ data: { id: worker.messages.find(m => m.action === 'connect').id, type: 'connect-failed', reason } }); };
const show = link => { const worker = __workers.at(-1); worker.onmessage({ data: { id: worker.messages.find(m => m.action === 'connect').id, type: 'auth-wait', link, svg: '<svg></svg>' } }); };
requestWalletSignChallenge('alice', 'login text', answer => answers.push(answer), {});
show('has://first');
"""


def test_a_refused_first_scan_gets_a_new_code_twice_and_then_ends():
    run(PAIR + r"""
if (!walletControlsHtml('alice').includes('Unlock the Keychain app before you scan')) throw Error('no hint beside the code');
for (const link of ['has://second', 'has://third']) {
  const before = __workers.length;
  fail('refused');
  if (__workers.length !== before + 1 || answers.length) throw Error('a refused scan did not start a new request');
  if (__workers.at(-1).messages.find(m => m.action === 'connect').message !== 'login text') throw Error('the sign-in text was lost');
  show(link);
  const html = walletControlsHtml('alice');
  if (!html.includes(link) || !html.includes('Not connected yet')) throw Error('new code or reason missing');
}
fail('refused');
if (answers.length !== 1 || !answers[0].declined) throw Error('it never ends: ' + JSON.stringify(answers));
if (!walletControlsHtml('alice').includes('data-wallet-retry')) throw Error('no way to try again');
""")


def test_a_proven_refusal_ends_at_once():
    run(PAIR + r"""
const before = __workers.length;
fail('declined');
if (__workers.length !== before || answers.length !== 1 || !answers[0].declined) throw Error('a real refusal was asked again');
""")


def test_a_refusal_keeps_a_stored_session():
    run(r"""
selectAccountWallet('alice', 'hiveauth');
const key = 'ceres:hiveauth-session:v1:alice';
localStorage.setItem(key, JSON.stringify({ account: 'alice', username: 'alice', token: 't', key: 'k', expire: Date.now() + 60000 }));
connectHiveAuth('alice');
for (let i = 0; i < 3; i += 1) {
  const worker = __workers.at(-1), request = worker.messages.find(m => m.action === 'connect');
  if (!request.credentials) throw Error('the stored session was not used');
  worker.onmessage({ data: { id: request.id, type: 'connect-failed', reason: 'refused' } });
}
if (!localStorage.getItem(key)) throw Error('an unproven refusal removed a valid session');
""")
