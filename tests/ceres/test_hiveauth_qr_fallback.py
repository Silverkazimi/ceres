""": a login over a saved HiveAuth connection must recover to a fresh QR code without a live server. Since 28 Dec 2026 in the one login box."""

import pytest

from tests.ceres.test_single_login_ui import run

SETUP = r"""
rememberWallet('alice', 'hiveauth');
localStorage.setItem('ceres:hiveauth-session:v1:alice', JSON.stringify({
  account: 'alice', username: 'alice', token: 'saved-token', key: 'saved-key', expire: Date.now() + 60000,
}));
const oldWorker = createHiveAuthWorker('alice', Date.now() + 60000);
mountStartLogin(__host, 'alice');
startLogin('hiveauth');
await until(() => oldWorker.messages.some(m => m.action === 'challenge'));
const challenge = oldWorker.messages.find(m => m.action === 'challenge');
check(challenge && !oldWorker.messages.some(m => m.action === 'connect'), 'the saved connection is asked first');
check(__host.innerHTML.includes('Approve in the Keychain app') && !__host.innerHTML.includes('login-qr'), 'no code while the phone is asked');
"""
FRESH = r"""
const newWorker = __workers.at(-1);
const connect = newWorker.messages.find(m => m.action === 'connect');
check(newWorker !== oldWorker && oldWorker.terminated && connect?.message === 'login text' && !connect.credentials, 'a fresh pairing with the same login text');
newWorker.onmessage({ data: { id: connect.id, type: 'auth-wait', link: 'has://new-pairing', svg: '<svg id="fresh"></svg>' } });
check(__host.innerHTML.includes('id="fresh"'), 'the fresh code is shown');
"""


def test_a_silent_phone_offers_a_new_code_that_completes_the_login():
    run(SETUP + r"""
check(__host.innerHTML.includes('Show a QR code instead'), 'a way out while the old pairing is silent');
pairAccountWalletAgain('alice');
check(!localStorage.getItem('ceres:hiveauth-session:v1:alice'), 'the obsolete pairing is gone');
""" + FRESH + r"""
const expire = Date.now() + 60000;
newWorker.onmessage({ data: { id: connect.id, type: 'connected', account: 'alice', expire,
  credentials: { account: 'alice', username: 'alice', token: 'new-token', key: 'new-key', expire }, signature: 'a'.repeat(130) } });
await until(() => hasLogin('alice'));
check(hasLogin('alice') && walletReady('alice'), 'logged in');
""")


@pytest.mark.parametrize("response", ["challenge-failed", "declined", "not-sent"])
def test_a_rejected_request_starts_a_fresh_code_by_itself(response):
    run(SETUP + "oldWorker.onmessage({ data: { id: challenge.id, type: RESPONSE } });".replace("RESPONSE", repr(response)) + FRESH)


PAIR = r"""
const fail = reason => { const w = __workers.at(-1); w.onmessage({ data: { id: w.messages.find(m => m.action === 'connect').id, type: 'connect-failed', reason } }); };
const show = link => { const w = __workers.at(-1); w.onmessage({ data: { id: w.messages.find(m => m.action === 'connect').id, type: 'auth-wait', link, svg: `<svg id="${link}"></svg>` } }); };
mountStartLogin(__host, 'alice');
startLogin('hiveauth');
await connectAsked();
show('first');
"""


def test_a_refused_first_scan_gets_a_new_code_twice_and_then_ends():
    run(PAIR + r"""
check(__host.innerHTML.includes('Unlock the Keychain app before you scan'), 'a hint beside the code');
for (const link of ['second', 'third']) {
  const before = __workers.length;
  fail('refused');
  check(__workers.length === before + 1, 'a refused scan starts a new request');
  check(__workers.at(-1).messages.find(m => m.action === 'connect').message === 'login text', 'the login text is kept');
  show(link);
  check(__host.innerHTML.includes(`id="${link}"`) && __host.innerHTML.includes('Not connected yet'), 'the new code and the reason');
}
const last = __workers.length;
fail('refused'); await wait();
check(__workers.length === last && __host.innerHTML.includes('login-name') && !verified().length, 'it ends at the form, where both wallets can be tried again');
""")


def test_a_proven_refusal_ends_at_once():
    run(PAIR + r"""
const before = __workers.length;
fail('declined'); await wait();
check(__workers.length === before && __host.innerHTML.includes('login-name'), 'a real refusal is not asked again');
""")


def test_a_refusal_keeps_a_stored_session():
    run(r"""
rememberWallet('alice', 'hiveauth');
const key = 'ceres:hiveauth-session:v1:alice';
localStorage.setItem(key, JSON.stringify({ account: 'alice', username: 'alice', token: 't', key: 'k', expire: Date.now() + 60000 }));
connectHiveAuth('alice');
for (let i = 0; i < 3; i += 1) {
  const worker = __workers.at(-1), request = worker.messages.find(m => m.action === 'connect');
  check(request.credentials, 'the stored session is used');
  worker.onmessage({ data: { id: request.id, type: 'connect-failed', reason: 'refused' } });
}
check(localStorage.getItem(key), 'an unproven refusal keeps a valid session');
""")
