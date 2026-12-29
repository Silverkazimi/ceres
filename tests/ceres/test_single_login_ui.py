"""The one Ceres login in the page (maintainer, 28 Dec 2026): one box, two wallets, one approval; submenus hold no wallet choice. Simulated wallets only.
Replaces the tests of the old account menu login (, ) and of the wallet drawer's QR code ()."""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.ceres.vm_context import run_in_module_context

STATIC = Path(__file__).parents[2] / "ceres" / "static"
CONTEXT = r"""
context.__loggedOut = true;
window.location.search = '?player=alice';
window.isSecureContext = true;
context.history = window.history = { replaceState() {}, pushState() {} };
context.crypto = require('node:crypto').webcrypto;
context.TextEncoder = TextEncoder;
context.WebSocket = class {};
context.__workers = [];
context.Worker = class {
  constructor() { this.messages = []; context.__workers.push(this); }
  postMessage(message) { this.messages.push(message); }
  terminate() { this.terminated = true; }
};
window.dispatchEvent = event => { for (const fn of __ceresListeners[event.type] || []) fn(event); return true; };
context.__calls = [];
context.__ceresListeners = __ceresListeners;
context.__session = 401;
context.fetch = async (url, init = {}) => {
  url = String(url);
  context.__calls.push({ url, headers: init.headers || {}, body: init.body ? JSON.parse(init.body) : null });
  const answer = (status, body) => ({ status, ok: status < 400, json: async () => body, headers: { get: () => null } });
  if (url === '/api/auth/challenge') { context.__asked = JSON.parse(init.body).account; return answer(200, { message: 'login text', challenge_id: 'c' }); }
  if (url === '/api/auth/verify') return answer(200, { account: context.__asked, idle_seconds: 86400, max_seconds: 86400, ...(JSON.parse(init.body).wallet === 'hiveauth' ? {} : { token: 'page-token' }) });
  if (url === '/api/auth/session') return answer(context.__session, { account: 'alice', wallet: 'hiveauth', expires_at: 2e9, latest_end: 3e9 });
  if (url.startsWith('/api/auth/logout')) return answer(200, { ok: true });
  throw Error('unexpected fetch: ' + url);
};
context.window.fetch = context.fetch;
context.__host = { innerHTML: '', name: 'alice', addEventListener() {}, contains: () => false,
  querySelector(s) { return s === '.login-name' && this.innerHTML.includes('login-name') ? { value: this.name, focus() {} } : null; }, querySelectorAll: () => [] };
"""
HELPERS = r"""
const wait = (ms = 20) => new Promise(resolve => setTimeout(resolve, ms));
const until = async test => { for (let i = 0; i < 200 && !test(); i += 1) await wait(); };   // a busy computer needs longer than one short pause
const connectAsked = async () => { await until(() => __workers.at(-1)?.messages.some(m => m.action === 'connect')); const w = __workers.at(-1); return [w, w?.messages.find(m => m.action === 'connect')]; };
const verified = () => __calls.filter(c => c.url === '/api/auth/verify');
const check = (ok, text) => { if (!ok) throw Error(text + '\n' + __host.innerHTML + '\n' + JSON.stringify(__calls)); };
"""


def run(body: str, *, entry: str = "login-box.js", context: str = "") -> None:
    result = run_in_module_context(
        "(async () => {\n" + HELPERS + body + "\n})().then(() => process.exit(0), error => { console.error(error && error.stack || error); process.exit(1); });",
        entry=STATIC / entry, extra_context_js=CONTEXT + context, check=False)
    assert result.returncode == 0, result.stderr[-2500:]


KEYCHAIN = "window.hive_keychain = { requestBroadcast() {}, requestSignBuffer(a, m, k, cb) { context.__sign = { a, m, k, cb }; } };"


def test_one_qr_scan_pairs_the_wallet_and_logs_in():
    run(r"""
mountStartLogin(__host, 'alice');
check(__host.innerHTML.split('data-login=').length === 3 && !__host.innerHTML.includes('Log in</button>'), 'two wallet buttons and nothing else');
startLogin('hiveauth');
const [worker, sent] = await connectAsked();
check(sent?.message === 'login text' && sent.account === 'alice', 'the login text rides on the pairing');
worker.onmessage({ data: { id: sent.id, type: 'auth-wait', link: 'has://auth', svg: '<svg id="qr"></svg>' } });
check(__host.innerHTML.split('id="qr"').length === 2 && __host.innerHTML.includes('Stop waiting') && /Waits for another/.test(__host.innerHTML), 'one QR code with a way out and the time');
worker.onmessage({ data: { id: sent.id, type: 'connected', account: 'alice', expire: Date.now() + 60000, signature: 'a'.repeat(130),
  credentials: { account: 'alice', username: 'alice', token: 't', key: 'k', expire: Date.now() + 60000 } } });
await until(() => hasLogin('alice'));
check(verified()[0].body.allowed_seconds > 0 && verified()[0].body.allowed_seconds <= 60, 'the login is told how long the phone allowed: ' + verified()[0].body.allowed_seconds);
check(verified().length === 1 && verified()[0].body.wallet === 'hiveauth' && verified()[0].headers['X-Ceres-Request'] === '1', 'verified once');
check(hasLogin('alice') && walletReady('alice') && walletKind('alice') === 'hiveauth', 'logged in and ready to sign');
check(!JSON.stringify([...Array(localStorage.length || 0)]).includes('token'), 'no token kept');
check(location.href === '/?player=alice', 'opens the board');
""")


def test_a_locked_keychain_app_that_refuses_gets_a_new_code_by_itself():
    """Owner, 28 Dec 2026: the first camera scan asks to add the account (the app was locked), the second works. library/hiveauth.md, "Refused pairing"."""
    run(r"""
mountStartLogin(__host, 'alice'); startLogin('hiveauth');
const [first, sent] = await connectAsked();
first.onmessage({ data: { id: sent.id, type: 'auth-wait', link: 'has://one', svg: '<svg id="one"></svg>' } });
const html = __host.innerHTML;
check(html.indexOf('Unlock the Keychain app before you scan') >= 0 && html.indexOf('Unlock the Keychain app before you scan') < html.indexOf('id="one"'), 'the unlock step stands above the code');
first.onmessage({ data: { id: sent.id, type: 'connect-failed', reason: 'refused' } });
check(pending?.action === 'connect' && pending.id !== sent.id && pending.message === 'login text', 'a new request for the same login');
session.worker.onmessage({ data: { id: pending.id, type: 'auth-wait', link: 'has://two', svg: '<svg id="two"></svg>' } });
check(__host.innerHTML.includes('id="two"') && !__host.innerHTML.includes('id="one"') && __host.innerHTML.includes('scan this new code'), 'the new code and the reason');
session.worker.onmessage({ data: { id: pending.id, type: 'connected', account: 'alice', expire: Date.now() + 60000, signature: 'a'.repeat(130),
  credentials: { account: 'alice', username: 'alice', token: 't', key: 'k', expire: Date.now() + 60000 } } });
await until(() => hasLogin('alice')); check(hasLogin('alice'), 'logged in with the second scan');
""")


def test_a_phone_that_is_still_connected_only_approves():
    run(r"""
rememberWallet('alice', 'hiveauth');
const worker = new Worker('x'); session = { account: 'alice', worker, expire: Date.now() + 60000 };
mountStartLogin(__host, 'alice');
startLogin('hiveauth'); await until(() => worker.messages.some(m => m.action === 'challenge'));
check(worker.messages.some(m => m.action === 'challenge') && !worker.messages.some(m => m.action === 'connect'), 'asked over the open connection');
check(__host.innerHTML.includes('Approve in the Keychain app') && __host.innerHTML.includes('Show a QR code instead') && !__host.innerHTML.includes('login-qr'), 'says to approve on the phone');
stop();
check(!pending && session?.worker === worker && !worker.terminated, 'stopping keeps the connection');
""")


def test_stop_waiting_ends_the_pairing_and_a_late_approval_logs_nobody_in():
    run(r"""
mountStartLogin(__host, 'alice');
startLogin('hiveauth');
const [worker, sent] = await connectAsked();
stop();
check(worker.terminated && !pending && __host.innerHTML.includes('login-name'), 'back to the form');
worker.onmessage({ data: { id: sent.id, type: 'connected', account: 'alice', expire: Date.now() + 60000, signature: 'a'.repeat(130) } });
await wait();
check(!hasLogin('alice') && !verified().length, 'nobody is logged in');
""")


@pytest.mark.parametrize("answer,text", [
    ("{ success: false, error: 'user_cancel', message: 'Request was canceled' }", "You refused the login in your wallet."),
    ("{ success: false, error: 'missing key' }", "Your wallet could not approve this login."),
])
def test_keychain_failures_say_what_happened(answer, text):
    run(r"""
attach(__host, 'login', 'alice');
startLogin('keychain'); await wait();
check(__sign.m === 'login text' && __sign.k === 'Posting', 'one text, Posting key');
check(__host.innerHTML.includes('Confirm in the Keychain window'), 'says where to confirm');
__sign.cb(""" + answer + """); await wait();
check(__host.innerHTML.includes('""" + text + """') && __host.innerHTML.includes('login-name') && !hasLogin('alice'), 'the note');
""", context=KEYCHAIN)


def test_what_cannot_work_is_said_before_any_wallet_is_asked():
    run(r"""
attach(__host, 'login', '');
__host.name = ''; await startLogin('keychain'); check(__host.innerHTML.includes('Type your account name first.'), 'name');
__host.name = 'alice'; await startLogin('keychain'); check(__host.innerHTML.includes('extension was not found'), 'no extension');
pending = { action: 'broadcast', account: 'alice' };
await startLogin('hiveauth'); check(__host.innerHTML.includes('Finish the open wallet request first.'), 'an open signature is never disturbed');
check(pending && !__calls.some(c => c.url !== '/api/auth/session') && !__workers.length, 'nothing was asked');
""")


def test_switching_keeps_the_old_login_until_the_new_one_is_approved():
    run(r"""
setLogin({ account: 'alice', wallet: 'keychain' });
attach(__host, 'login', 'bob'); __host.name = 'bob';
startLogin('keychain'); await wait();
check(__sign.a === 'bob' && hasLogin('alice'), 'bob is asked, alice stays');
__sign.cb({ success: false, error: 'user_cancel' }); await wait();
check(hasLogin('alice'), 'a refusal changes nothing');
startLogin('keychain'); await wait();
__sign.cb({ success: true, result: 'b'.repeat(130) }); await wait();
check(hasLogin('bob') && !hasLogin('alice') && !walletReady('alice'), 'bob replaced alice');
""", context=KEYCHAIN)


def test_submenus_show_one_login_button_and_no_wallet_choice():
    run(r"""
const out = walletControlsHtml('alice', 'x', { label: 'Log in to harvest' });
check(!walletReady('alice') && out.includes('>Log in to harvest</button>') && out.split('<button').length === 2 && !/HiveAuth|Keychain/.test(out), out);
let refused = ''; try { requestWalletBroadcast('alice', [], () => {}); } catch (error) { refused = error.message; }
check(refused, 'nothing is signed without a login');
setLogin({ account: 'bob', wallet: 'keychain' });
check(!walletReady('alice') && walletControlsHtml('alice').includes('<button'), 'another account is no login for this board');
setLogin({ account: 'alice', wallet: 'keychain' });
check(walletReady('alice') && walletControlsHtml('alice').includes(' hidden') && !walletControlsHtml('alice').includes('<button'), 'ready: nothing beside the sign button');
""", context=KEYCHAIN)
    for name in STATIC.glob("*.js"):
        text = name.read_text()
        assert "data-wallet-select" not in text and "data-account-wallet" not in text, name.name


def test_only_a_clear_no_from_the_server_ends_a_login():
    run(r"""
setLogin({ account: 'alice', wallet: 'keychain', expires: 1, latest: 1 });
for (__session of [500, 503, 404, 502]) { await recheckLogin(); check(hasLogin('alice'), 'kept on ' + __session); }
__session = 200; await recheckLogin(); check(loginExpires('alice').expires === 2e12, 'the end the server names is shown');
__session = 401; await recheckLogin(); check(!hasLogin('alice') && loginHasEnded('alice') && localStorage.getItem('ceres:login:v1') === null, 'ended');
setLogin({ account: 'alice' }); setLogin(null); check(!loginHasEnded('alice'), 'a logout is no ended login');
""")


def test_the_bar_says_why_nothing_can_be_signed():
    run(r"""
check(loginBarHtml('alice', 0).includes('View only.') && loginBarHtml('alice', 0).includes('>Log in</button>'), 'view only');
setLogin({ account: 'alice' }); check(loginBarHtml('alice', 3) === '', 'nothing while logged in');
check(loginBarHtml('bob', 0).includes('You are logged in as alice.') && loginBarHtml('bob', 0).includes('Open my board'), 'another board');
setLogin(null, { ended: true });
check(loginBarHtml('alice', 3).includes('Your login has ended.') && loginBarHtml('alice', 3).includes('on 3 plots are kept'), 'ended');
""", entry="login-bar.js")


def test_logging_out_never_drops_an_open_signature():
    run(r"""
rememberWallet('alice', 'hiveauth');
const worker = createHiveAuthWorker('alice', Date.now() + 60000);
setLogin({ account: 'alice', wallet: 'hiveauth' });
const answers = []; requestWalletBroadcast('alice', [['x', {}]], a => answers.push(a));
await signOut('alice');
check(!hasLogin('alice') && pending && !worker.terminated, 'the request stays open');
const sent = worker.messages.find(m => m.action === 'broadcast');
worker.onmessage({ data: { id: sent.id, type: 'signed', txId: 'a'.repeat(40) } });
check(answers[0]?.success === true, 'and its answer arrives');
""")


def test_an_open_keychain_transaction_blocks_a_login_until_it_is_answered():
    run(r"""
setLogin({ account: 'alice', wallet: 'keychain' });
const answers = []; requestWalletBroadcast('alice', [['x', {}]], a => answers.push(a));
attach(__host, 'login', 'bob'); __host.name = 'bob'; await startLogin('keychain');
check(__host.innerHTML.includes('Finish the open wallet request first.') && !globalThis.__sign, 'no login over an open transaction');
__tx({ success: true }); check(answers[0]?.success, 'the answer arrives');
startLogin('keychain'); await wait(); check(__sign.a === 'bob', 'then the login starts');
""", context="window.hive_keychain = { requestBroadcast(a, o, k, cb) { context.__tx = cb; }, requestSignBuffer(a, m, k, cb) { context.__sign = { a, m, k, cb }; } };")


def test_every_page_clears_hanging_transactions_before_the_signing_modules_load():
    """Owner ruling 28 Dec 2026 (library/ceres-signing-state.md): the start page loads them too since the login lives there."""
    code = [line for line in (STATIC / "start-login.js").read_text().splitlines() if line and not line.startswith("//")]
    assert code[0].startswith("import './refresh-reset.js';")


def test_logout_without_an_answer_stays_logged_in_and_says_so():
    run(r"""
setLogin({ account: 'alice', wallet: 'keychain' });
const real = fetch; fetch = async () => { throw Error('offline'); };
const lost = await disconnect('alice'); check(!lost.ok && hasLogin('alice'), 'still logged in');
fetch = real; const done = await disconnect('alice', { everywhere: true });
check(done.ok && !hasLogin('alice') && __calls.at(-1).url === '/api/auth/logout-all' && __calls.at(-1).headers['X-Ceres-Account'] === 'alice', 'logged out everywhere');
""")


def test_a_keychain_login_lives_only_in_the_open_page():
    """Incident, 29 Dec 2026: the browser stayed logged in for 30 days although Keychain was locked."""
    run(r"""
attach(__host, 'login', 'alice');
startLogin('keychain'); await wait();
__sign.cb({ success: true, result: 'b'.repeat(130) }); await until(() => hasLogin('alice'));
check(hasLogin('alice') && walletReady('alice'), 'logged in on this page');
check(localStorage.getItem('ceres:login:v1') === null, 'nothing is stored');
check(loginHeaders('alice').Authorization === 'Bearer page-token', 'this page holds the login');
for (const fn of __ceresListeners.pagehide) fn({ type: 'pagehide' });
check(!hasLogin('alice') && !walletReady('alice') && !loginHeaders('alice').Authorization, 'leaving or reloading ends it');
const out = __calls.find(c => c.url === '/api/auth/logout');
check(out?.headers.Authorization === 'Bearer page-token', 'and on the server');
""", context=KEYCHAIN)


def test_the_start_page_lets_the_board_ask_keychain():
    """A Keychain login lives in one page, so the start page must not make it: the board would open logged out."""
    run(r"""
mountStartLogin(__host, 'alice'); __host.name = 'alice';
startLogin('keychain'); await wait();
check(typeof __sign === 'undefined' && !__calls.some(c => c.url.startsWith('/api/auth/challenge')), 'Keychain is not asked here');
check(location.href === '/?player=alice', 'the board opens');
const next = sessionStorage.getItem('ceres:login-next');
check(JSON.stringify(Object.keys(JSON.parse(next))) === '["account","at"]', 'only the name is handed on');
let opened = 0; openLogin = () => { opened += 1; }; startLogin = () => {};
await continueLogin(); check(opened === 1 && sessionStorage.getItem('ceres:login-next') === null, 'the board asks, once');
await continueLogin(); check(opened === 1, 'a reload does not ask again');
sessionStorage.setItem('ceres:login-next', JSON.stringify({ account: 'alice', at: Date.now() - 60000 })); await continueLogin();
sessionStorage.setItem('ceres:login-next', JSON.stringify({ account: 'bob', at: Date.now() })); await continueLogin();
check(opened === 1, 'an old request or another board asks nothing');
""", context=KEYCHAIN)


def test_ten_minutes_without_use_end_a_keychain_login_and_a_late_click_does_not_revive_it():
    run(r"""
const real = Date.now, start = real();
const use = minutes => { Date.now = () => start + minutes * 60000; for (const fn of __ceresListeners.pointerdown) fn({ type: 'pointerdown' }); };
Date.now = () => start;
setLogin({ account: 'alice', wallet: 'keychain', expires: start + 864e5, latest: 0 }, { token: 'page-token' });
use(9); use(18); check(hasLogin('alice'), 'use keeps it');
Date.now = () => start + 22 * 60000; setLogin({ account: 'alice', wallet: 'keychain', expires: start + 86399e3, latest: 0 }, { token: 'page-token' });   // the server's answer is not use
use(28.1); check(!hasLogin('alice') && loginHasEnded('alice'), 'ten idle minutes end it');
Date.now = real;
""")


def test_last_edits_go_out_before_the_login_ends_but_not_after_ten_idle_minutes():
    run(r"""
const real = Date.now, start = real(), sent = [];
const login = () => setLogin({ account: 'alice', wallet: 'keychain', expires: start + 864e5, latest: 0 }, { token: 'page-token' });
const leave = () => { for (const fn of __ceresListeners.pagehide) fn({ type: 'pagehide' }); };
beforeLeaving(() => { throw Error('one screen fails'); });
const off = beforeLeaving(() => sent.push(loginHeaders('alice').Authorization || 'none'));
login(); leave(); check(sent.join() === 'Bearer page-token' && !hasLogin('alice'), 'sent with the login, which then ends');
login(); Date.now = () => start + 15 * 60000; leave(); Date.now = real;
check(sent.join() === 'Bearer page-token,none' && !hasLogin('alice'), 'after a long sleep the login is over first');
off(); login(); leave(); check(sent.length === 2, 'unregistered');
""")


def test_a_keychain_login_that_ends_leaves_another_tabs_login_alone():
    run(r"""
const later = Date.now() + 864e5, bob = JSON.stringify({ account: 'bob', wallet: 'hiveauth', expires: later, latest: later });
setLogin({ account: 'alice', wallet: 'keychain', expires: later, latest: later }, { token: 'page-token' });
localStorage.setItem('ceres:login:v1', bob);   // another tab logs in with HiveAuth
for (const fn of __ceresListeners.pagehide) fn({ type: 'pagehide' });
check(!hasLogin('alice') && localStorage.getItem('ceres:login:v1') === bob, 'bob stays logged in');
const out = __calls.filter(c => c.url === '/api/auth/logout');
check(out.length === 1 && out[0].headers.Authorization === 'Bearer page-token' && out[0].headers['X-Ceres-Account'] === 'alice', 'only this login ends');
""")


def test_a_replaced_keychain_login_ends_on_the_server_too():
    run(r"""
const later = Date.now() + 864e5;
setLogin({ account: 'alice', wallet: 'keychain', expires: later, latest: later }, { token: 'first' });
setLogin({ account: 'bob', wallet: 'keychain', expires: later, latest: later }, { token: 'second' });
const out = __calls.filter(c => c.url === '/api/auth/logout');
check(out.length === 1 && out[0].headers.Authorization === 'Bearer first' && hasLogin('bob'), 'the first one is over');
""")


def test_the_page_never_shows_a_keychain_login_it_does_not_hold():
    run(r"""
__session = 200; const plain = fetch;
fetch = async (url, init) => String(url) === '/api/auth/session'
  ? { status: 200, ok: true, json: async () => ({ account: 'alice', wallet: 'keychain', expires_at: 9e9, latest_end: 9e9 }) } : plain(url, init);
await recheckLogin(); check(!hasLogin('alice'), 'not believed');
""")


def test_log_out_of_keychain_needs_no_answer_from_the_server():
    run(r"""
const later = Date.now() + 864e5;
setLogin({ account: 'alice', wallet: 'keychain', expires: later, latest: later }, { token: 'page-token' });
fetch = async () => { throw Error('offline'); };
check((await signOut('alice', { everywhere: true })).ok === false && hasLogin('alice'), 'the other devices need the server');
check((await signOut('alice')).ok === true && !hasLogin('alice'), 'this page does not');
""")


def test_another_players_cards_open_first_and_then_ask_keychain():
    run(r"""
location.pathname = '/cards'; CURRENT_PLAYER = 'alice'; pageOfPlayer = account => `/cards?player=${account}`;
attach(__host, 'switch', 'carol'); __host.name = 'carol'; startLogin('keychain'); await wait();
check(typeof __sign === 'undefined' && location.href === '/cards?player=carol', 'no approval is thrown away');
check(JSON.parse(sessionStorage.getItem('ceres:login-next')).account === 'carol', 'the next page asks');
""", context=KEYCHAIN)
    cards = (STATIC / "cards-login.js").read_text()
    assert "ceres:login-next" in cards and "continueLogin()" in cards


def test_an_old_stored_keychain_login_is_not_believed():
    run(r"""
localStorage.setItem('ceres:login:v1', JSON.stringify({ account: 'alice', wallet: 'keychain', expires: 9e15, latest: 9e15 }));
check(readLogin() === null && localStorage.getItem('ceres:login:v1') === null, 'ignored and removed');
localStorage.setItem('ceres:login:v1', JSON.stringify({ account: 'alice', wallet: 'hiveauth', expires: 9e15, latest: 9e15 }));
check(readLogin()?.account === 'alice', 'HiveAuth is remembered');
""")


def test_an_open_page_logs_out_by_itself_when_the_login_runs_out():
    run(r"""
__session = 401;
setLogin({ account: 'alice', wallet: 'keychain', expires: Date.now() + 100, latest: Date.now() + 100 });
await wait(50); check(hasLogin('alice'), 'still running');
await until(() => !hasLogin('alice')); check(!hasLogin('alice') && loginHasEnded('alice'), 'ended without a click');
""")


def test_no_text_promises_more_than_one_day():
    for name in ("login-box.js", "start.html", "account-menu.js", "privacy.html"):
        text = (STATIC / name).read_text()
        if name == "privacy.html":   # how long the record of logins is kept is not how long a login lasts
            rows = [line for line in text.splitlines() if "<b>Your login history</b>" in line]
            assert len(rows) == 1
            text = text.replace(rows[0], "")
        assert "30 days" not in text and "90 days" not in text, name
    assert "1 day at most" in (STATIC / "start.html").read_text()


def test_the_account_panel():
    run(r"""
check(accountMenuHtml('') === '', 'nothing while logged out');
setLogin({ account: 'alice', wallet: 'hiveauth', expires: Date.UTC(2027, 0, 27, 12), latest: 0 });
const html = accountMenuHtml();
for (const text of ['alice', 'Logged in with HiveAuth', 'Until ', new Date(Date.UTC(2027, 0, 27, 12)).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' }), 'Visits do not extend it', 'Switch account', 'Log out', 'More options']) check(html.includes(text), text);
check(!html.includes('Log out on all devices') && !html.includes('Open my board'), 'the rare rows are folded away');
CURRENT_PLAYER = 'bob'; check(accountMenuHtml().includes('Open my board'), 'the way back from another board'); CURRENT_PLAYER = 'alice';
check(!html.includes('delete-space'), 'deleting is folded away');
state.manage = true; check(['delete-space', 'signout-all', 'privacy.html'].every(text => accountMenuHtml().includes(text)), 'folded out');
state.confirm = 'space'; check(accountMenuHtml().includes('delete-confirm') && accountMenuHtml().includes('permanently deletes') && !accountMenuHtml().includes('Switch account'), 'asks first, with nothing else beside it');
""", entry="account-menu.js")


def test_a_switch_in_the_middle_of_a_save_never_writes_into_the_other_account():
    """Security review 28 Dec 2026, H1: the request must keep naming the account it was made for."""
    run(r"""
setLogin({ account: 'alice', wallet: 'keychain' });
const real = fetch, seen = [];
fetch = async (url, init = {}) => {
  if (!String(url).startsWith('/api/me/')) return real(url, init);
  seen.push([init.method, init.headers['X-Ceres-Account']]);
  if (seen.length === 1) setLogin({ account: 'bob', wallet: 'keychain' });   // another tab, or this one, while alice's read is under way
  const mine = init.headers['X-Ceres-Account'] === loginAccount() || seen.length === 1;
  return { status: mine ? 200 : 401, json: async () => ({ exists: false }), headers: { get: () => null } };
};
let written = 0;
await syncStaged('alice', { read: () => ({ plans: { p: { created_at: '2026-12-28T00:00:00Z' } } }), write: () => { written += 1; } });
check(seen.length >= 1 && seen.every(([, account]) => account === 'alice'), JSON.stringify(seen));
check(hasLogin('bob'), 'bob stays logged in');
""")


def test_a_signature_ceres_stopped_waiting_for_still_blocks_a_login_and_keeps_its_connection():
    run(r"""
rememberWallet('alice', 'hiveauth');
const worker = createHiveAuthWorker('alice', Date.now() + 60000);
setLogin({ account: 'alice', wallet: 'hiveauth' });
const answers = []; requestWalletBroadcast('alice', [['x', {}]], a => answers.push(a));
const sent = worker.messages.find(m => m.action === 'broadcast');
finishPending({ type: 'uncertain', reason: 'watchdog' });
check(!pending && walletBusy(), 'still open');
mountStartLogin(__host, 'bob'); __host.name = 'bob'; await startLogin('hiveauth');
check(__host.innerHTML.includes('Finish the open wallet request first.'), 'no other login starts');
setLoginTarget('bob', 'hiveauth'); setLoginTarget('');
for (const fn of __ceresListeners.storage || []) fn({ key: hiveAuthSessionKey('alice'), newValue: null });
check(!worker.terminated, 'a logout in another tab keeps the connection');
worker.onmessage({ data: { id: sent.id, type: 'signed', txId: 'a'.repeat(40) } });
check(answers.at(-1).lateSigned === true, 'the late answer arrives');
check(!walletBusy(), 'and then a login is possible');
""")


LATE = r"""
rememberWallet('alice', 'hiveauth');
const worker = createHiveAuthWorker('alice', Date.now() + 60000);
localStorage.setItem(hiveAuthSessionKey('alice'), JSON.stringify({ account: 'alice', username: 'alice', token: 't', key: 'k', expire: Date.now() + 60000 }));
setLogin({ account: 'alice', wallet: 'hiveauth' });
const answers = []; requestWalletBroadcast('alice', [['x', {}]], a => answers.push(a));
const sent = worker.messages.find(m => m.action === 'broadcast');
finishPending({ type: 'uncertain', reason: 'watchdog' });
const lateAnswer = () => worker.onmessage({ data: { id: sent.id, type: 'signed', txId: 'a'.repeat(40) } });
"""


def test_opening_another_board_keeps_the_connection_until_the_late_answer():
    """Second security review 28 Dec 2026, M1."""
    run(LATE + r"""
CURRENT_PLAYER = 'bob'; window.dispatchEvent({ type: 'ceres:player-changed' });
check(!worker.terminated && walletBusy(), 'the open request keeps its connection');
lateAnswer();
check(answers.at(-1).lateSigned === true, 'the late answer arrives');
check(worker.terminated && localStorage.getItem(hiveAuthSessionKey('alice')), 'then the connection ends; the pairing of the login stays');
""")


def test_a_logout_during_a_late_request_forgets_the_phone_afterwards():
    run(LATE + r"""
await signOut('alice');
check(!worker.terminated && localStorage.getItem(hiveAuthSessionKey('alice')), 'not while it is open');
lateAnswer();
check(worker.terminated && !localStorage.getItem(hiveAuthSessionKey('alice')), 'forgotten after the answer');
""")


def test_a_keychain_that_does_not_open_blocks_nothing():
    run(r"""
setLogin({ account: 'alice', wallet: 'keychain' });
let failed = false; try { requestWalletBroadcast('alice', [['x', {}]], () => {}); } catch (_) { failed = true; }
check(failed && !walletBusy(), 'nothing waits');
""", context="window.hive_keychain = { requestBroadcast() { throw Error('no'); }, requestSignBuffer() {} };")


def test_logging_out_everywhere_with_an_ended_login_does_not_claim_success():
    run(r"""
setLogin({ account: 'alice', wallet: 'keychain' });
const real = fetch; fetch = async (url, init) => (String(url).endsWith('logout-all') ? { status: 401, json: async () => ({}), headers: { get: () => null } } : real(url, init));
const done = await disconnect('alice', { everywhere: true });
check(!done.ok && done.reason === 'ended' && !hasLogin('alice') && loginHasEnded('alice'), 'says that the login was over');
""")


def test_a_remembered_login_reads_the_staged_changes_of_other_devices():
    """Second security review 28 Dec 2026, M2: at page load, and again when the board of the login is opened."""
    run(r"""
CURRENT_PLAYER = 'alice';
const real = fetch; let reads = 0;
fetch = async (url, init = {}) => {
  if (!String(url).startsWith('/api/me/staged')) return real(url, init);
  if (!init.method || init.method === 'GET') reads += 1;
  return { status: 200, json: async () => ({ exists: false }), headers: { get: () => null } };
};
mountStagedSync();
await until(() => reads > 0); check(reads > 0, 'read at page load');
await until(() => !running);
const before = reads; window.dispatchEvent({ type: 'ceres:player-changed' });
await until(() => reads > before); check(reads > before, 'read when the board is opened');
""", entry="staged-sync.js", context="context.__loggedOut = false; context.CURRENT_PLAYER = 'alice'; context.__session = 200;")


def test_a_logout_in_another_tab_is_settled_after_the_late_answer():
    """Second review 28 Dec 2026, L2."""
    run(LATE + r"""
setLogin(null); localStorage.removeItem(hiveAuthSessionKey('alice'));
for (const fn of __ceresListeners.storage || []) fn({ key: hiveAuthSessionKey('alice'), newValue: null });
check(!worker.terminated, 'not while it is open');
lateAnswer(); check(answers.at(-1).lateSigned === true && worker.terminated, 'answered, then ended');
""")


def test_an_old_tab_says_who_is_logged_in_now_and_an_ended_login_forgets_the_phone():
    run(r"""
rememberWallet('alice', 'hiveauth'); localStorage.setItem(hiveAuthSessionKey('alice'), '{"token":"t"}');
setLogin({ account: 'alice', wallet: 'hiveauth' });
const real = fetch; let now = 'bob';
fetch = async (url, init) => { if (!String(url).endsWith('logout-all')) return real(url, init); if (now) setLogin({ account: now, wallet: 'keychain' }); return { status: 401, json: async () => ({}), headers: { get: () => null } }; };
let done = await disconnect('alice', { everywhere: true });
check(done.reason === 'switched' && hasLogin('bob'), 'bob stays logged in');
now = ''; setLogin({ account: 'alice', wallet: 'hiveauth' });
done = await disconnect('alice', { everywhere: true });
check(done.reason === 'ended' && !localStorage.getItem(hiveAuthSessionKey('alice')), 'the pairing is forgotten');
""")
