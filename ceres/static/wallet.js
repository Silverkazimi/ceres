import { BOARD, CURRENT_PLAYER } from './board.js';
import { esc } from './format.js';
import { decorateResourceMentions } from './icons.js';
import { hasLogin, loginWallet } from './login-state.js';

const preferences = new Map();
const HIVEAUTH_SESSION_KEY = 'ceres:hiveauth-session:v1:';
const SIGNING_REJECTED = 'Signing rejected in the Keychain app';
const storedExpiryTimers = new Map();
let session = null;
let pending = null;
const lateBroadcasts = new Map();
let expiryTimer = null;
let requestView = null;
let controlsId = 0;
// The account a login is running for. It may differ from the board on screen (the start page, "Switch account"), and it becomes the page's account only
// after the login succeeded.
let loginTarget = '';
let loginTargetKind = '';
export function setLoginTarget(account, kind = '') {
  loginTarget = String(account || '').toLowerCase();
  loginTargetKind = loginTarget ? kind : '';
  forgetLater.delete(loginTarget);   // a new login keeps the pairing it is about to make
  if (!loginTarget && !openSignature() && session?.account !== walletAccount()) { disposeSession(false); restoreHiveAuth(walletAccount()); }
}
// A transaction still waits in the wallet: asked now, or asked before and not answered yet (at most LATE_ANSWER_MS after Ceres stopped waiting; HiveAuth
// has ended such a request long before that). Nothing may end its connection.
const LATE_ANSWER_MS = 5 * 60000;
let keychainAsked = 0;   // when an open Keychain window was asked for a transaction; its answer clears it
function askKeychain(ask, callback) {
  const asked = keychainAsked = Date.now();
  const answered = () => { if (keychainAsked === asked) keychainAsked = 0; };
  try { ask((...answer) => { answered(); return callback?.(...answer); }); } catch (error) { answered(); throw error; }   // it never opened: nothing waits
}
const openSignature = () => Boolean(pending) || Date.now() - keychainAsked < WALLET_REQUEST_MS.keychain || [...lateBroadcasts.values()].some(request => Date.now() - request.lateSince < LATE_ANSWER_MS);
const expectedAccount = account => account === walletAccount() || (Boolean(loginTarget) && account === loginTarget);

export function walletAccount() { return String(CURRENT_PLAYER || BOARD?.player || '').toLowerCase(); }
export function keychainAvailable() { return typeof window.hive_keychain?.requestBroadcast === 'function'; }
function hiveAuthAvailable() { return window.isSecureContext && typeof Worker === 'function' && typeof WebSocket === 'function'; }
function hiveAuthSessionKey(account) { return `${HIVEAUTH_SESSION_KEY}${encodeURIComponent(String(account || '').toLowerCase())}`; }
function clearStoredSession(account) {
  if (!account) return;
  clearTimeout(storedExpiryTimers.get(account));
  storedExpiryTimers.delete(account);
  try { localStorage.removeItem(hiveAuthSessionKey(account)); } catch (_) {}
}
function scheduleStoredExpiry(account, expire) {
  clearTimeout(storedExpiryTimers.get(account));
  const timer = setTimeout(() => {
    storedExpiryTimers.delete(account);
    let current = null;
    try { current = JSON.parse(localStorage.getItem(hiveAuthSessionKey(account)) || 'null'); } catch (_) {}
    if (!current || !Number.isFinite(current.expire) || current.expire <= Date.now()) clearStoredSession(account);
    else scheduleStoredExpiry(account, current.expire);
  }, Math.min(Math.max(0, expire - Date.now()), 2147483647));
  storedExpiryTimers.set(account, timer);
}
function storedSession(account) {
  try {
    const saved = JSON.parse(localStorage.getItem(hiveAuthSessionKey(account)) || 'null');
    if (!saved || saved.account !== account || saved.username !== account
      || typeof saved.token !== 'string' || !saved.token || typeof saved.key !== 'string' || !saved.key
      || !Number.isFinite(saved.expire) || saved.expire <= Date.now()) {
      clearStoredSession(account);
      return null;
    }
    scheduleStoredExpiry(account, saved.expire);
    return { account, username: account, token: saved.token, key: saved.key, expire: saved.expire };
  } catch (_) {
    clearStoredSession(account);
    return null;
  }
}
function storeSession(account, credentials) {
  if (!credentials || credentials.account !== account || credentials.username !== account
    || typeof credentials.token !== 'string' || !credentials.token
    || typeof credentials.key !== 'string' || !credentials.key
    || !Number.isFinite(credentials.expire) || credentials.expire <= Date.now()) return false;
  try {
    localStorage.setItem(hiveAuthSessionKey(account), JSON.stringify({ account, username: account,
      token: credentials.token, key: credentials.key, expire: credentials.expire }));
    scheduleStoredExpiry(account, credentials.expire);
    return true;
  } catch (_) { return false; }
}
function walletPreference(account) {
  const key = String(account || '').toLowerCase();
  if (preferences.has(key)) return preferences.get(key);
  try {
    const kind = localStorage.getItem(`ceres.wallet-provider:${key}`);
    if (kind === 'keychain' || kind === 'hiveauth') { preferences.set(key, kind); return kind; }
  } catch (_) {}
  return null;
}
function rememberWallet(account, kind) {
  if (kind !== 'keychain' && kind !== 'hiveauth') return;
  const key = String(account || '').toLowerCase();
  preferences.set(key, kind);
  try { localStorage.setItem(`ceres.wallet-provider:${key}`, kind); } catch (_) {}
}
export function walletKind(account = walletAccount()) { return (loginTargetKind && account === loginTarget ? loginTargetKind : '') || loginWallet(account) || walletPreference(account) || (keychainAvailable() ? 'keychain' : 'hiveauth'); }
// the account menu chooses a provider without opening the transaction wallet drawer.
export function accountWalletChoices() { return { keychain: keychainAvailable(), hiveauth: hiveAuthAvailable() }; }
export function selectAccountWallet(account, kind) { if (kind === 'keychain' || kind === 'hiveauth') { rememberWallet(account, kind); notify(); } }
export function accountWalletRequest(account) {
  if (!requestView || requestView.account !== account || !pending || !['connect', 'challenge'].includes(pending.action)) return null;
  return { status: requestView.status, link: requestView.link || '', svg: requestView.svg || '', action: pending.action, again: Boolean(pending.rescans), until: pending.until };
}
// Until when the player allowed this wallet in the Keychain app (1 hour, 1 day, …), in ms; 0 when the wallet sets no time.
export const walletAllowedUntil = (account, kind) => (kind === 'hiveauth' && session?.account === account ? Number(session.expire) || 0 : 0);
// True while a transaction waits in the wallet: a login must not start then.
export const walletBusy = () => openSignature();
export function cancelAccountWalletRequest(account) {
  if (pending?.account !== account || !['connect', 'challenge'].includes(pending.action)) return;
  const asked = pending.action === 'challenge';
  finishPending({ type: 'cancelled' });
  // The worker still waits for the phone's answer to the stopped login and would refuse the next one as busy. A fresh worker takes over the same connection.
  if (asked && session?.account === account && storedSession(account)) { disposeSession(false); restoreHiveAuth(account); }
  closeDialog();
  notify();
}
export function pairAccountWalletAgain(account) {
  if (pending?.account !== account || pending.action !== 'challenge' || !pending.retryWithQr) return;
  const request = pending;
  pending = null;
  clearTimeout(request.timer);
  restartChallengeWithQr(request);
}
export function walletName(account = walletAccount()) { return walletKind(account) === 'keychain' ? 'Keychain' : 'HiveAuth'; }
// ( in tiny letters must say to switch to the Keychain app): a HiveAuth request waits in the
// wallet app, and the player has to go there. The text is shown large and orange (`.is-action`).
const SWITCH_TX = 'Switch to the Hive Keychain app and confirm the transaction.';
const SWITCH_AUTH = 'Switch to the Hive Keychain app and confirm the authentication.';
// the relay answered the sign request with sign_wait, so it reached HiveAuth; the approval in the app is still open.
// The Keychain app that a link opens while it is locked answers before it has loaded its accounts: it says to add an account it
// already holds, and refuses (its unlock() announces the key first and the accounts second). Ceres cannot tell that from a real
// refusal, so it shows a new code, at most RESCANS times. Now the app is unlocked, so the next scan works.
const RESCANS = 2;
const NEW_CODE = 'Not connected yet. Keep the Keychain app unlocked and use this new code.';
export const walletScanHintHtml = () => '<p class="wallet-scan-hint"><b>Unlock the Keychain app before you scan.</b> If it asks you to add an account it already has, close that message and scan the new code.</p>';
const RELAY_CONFIRMED = 'The HiveAuth relay confirmed the request. Switch to the Hive Keychain app and confirm the transaction.';
const RELAY_CONFIRMED_NOTE = 'Relay confirmed: the request reached HiveAuth.';
const UNREACHABLE = 'HiveAuth cannot be reached right now. Nothing was sent. Check your connection and try again.';
const TOO_LARGE = 'This request is too large for HiveAuth. It was not sent. Sign it with Hive Keychain or in smaller parts.';
export function walletSigningStatus(account = walletAccount()) {
  if (requestView?.account === account && requestView.signing) return requestView.status;
  return walletKind(account) === 'hiveauth' ? SWITCH_TX : 'Waiting for wallet approval';
}
// true while this account's HiveAuth transaction request has been confirmed by the relay and waits for the app.
export function walletRelayConfirmed(account = walletAccount()) {
  return Boolean(pending?.action === 'broadcast' && pending.account === account && pending.relayConfirmed);
}
function walletLinked(account) {
  return walletKind(account) === 'keychain' ? keychainAvailable() : Boolean(session?.account === account && session.expire > Date.now());
}
// Ready to sign: logged in as this account, and the wallet of that login is reachable. Everything that signs asks this one question.
export function walletReady(account = walletAccount()) { return hasLogin(account) && walletLinked(account); }
function notify() {
  if (pending?.action === 'connect' && !expectedAccount(pending.account)) { finishPending({ type: 'cancelled' }); return; }
  document.querySelectorAll('.wallet-controls').forEach((el) => {
    const focused = el.contains(document.activeElement);
    const id = el.dataset.walletControlsId;
    el.outerHTML = walletControlsHtml(el.dataset.walletAccount, id, { label: el.dataset.walletLabel });
    if (focused) document.querySelector(`.wallet-controls[data-wallet-controls-id="${id}"] button`)?.focus({ preventScroll: true });
  });
  window.dispatchEvent(new CustomEvent('ceres:wallet-changed'));
}
// Logout forgets the HiveAuth pairing too. A signature that is still open keeps it: an open request must never be dropped.
export function forgetWallet(account) {
  if (pending?.account === account || session?.account === account) { forgetLater.add(account); settleWallet(); return; }
  clearStoredSession(account);
  notify();
}
// The connection belongs to the player on the board, and a logged-out one is forgotten. While a signature is still open both wait for its end.
const forgetLater = new Set();
let settleTimer = null;
function settleWallet() {
  clearTimeout(settleTimer);
  settleTimer = null;
  const account = walletAccount(), kept = session?.account;
  const forget = forgetLater.has(kept);
  if (session && (forget || !expectedAccount(kept))) {
    if (openSignature()) { settleTimer = setTimeout(settleWallet, 5000); notify(); return; }
    forgetLater.delete(kept);
    disposeSession(forget);
  }
  if (!session && !pending) restoreHiveAuth(account);
  notify();
}
function disposeSession(clearStored = true) {
  const account = session?.account;
  session?.worker.terminate();
  session = null;
  lateBroadcasts.clear();
  clearTimeout(expiryTimer);
  expiryTimer = null;
  if (clearStored) clearStoredSession(account);
}
function scheduleExpiry(expire) {
  clearTimeout(expiryTimer);
  expiryTimer = setTimeout(expireSession, Math.min(expire - Date.now(), 2147483647));
}
function expireSession() {
  if (!session) return;
  const remaining = session.expire - Date.now();
  if (remaining > 0) scheduleExpiry(session.expire);
  else if (!pending && lateBroadcasts.size === 0) disposeSession();
  notify();
}
function closeDialog() { requestView = null; }
function showDialog(title, account, signing = false) {
  requestView = { title, account, signing, status: signing ? SWITCH_TX : 'Connecting…' };
}
function connectionFailure(reason) {
  return {
    expired: 'The HiveAuth approval request expired. Connect again for a new QR code.',
    declined: 'The wallet declined the connection request.',
    refused: 'The Keychain app did not connect. Unlock it first, then connect again.',
    'invalid-session': 'The wallet response did not contain a valid session. Connect again.',
    transport: 'The HiveAuth connection was interrupted. Connect again.',
    'wallet-error': 'The wallet could not complete the connection request.',
  }[reason] || 'HiveAuth could not confirm the connection. Connect again.';
}
// An error the phone or the relay sent back ended the request. Its text is theirs: one short plain line, always escaped where shown.
const NO_SESSION = 'the Keychain app no longer has this HiveAuth session. Connect HiveAuth again';
function walletErrorText(message) {
  if (message.reason === 'invalid-session') return NO_SESSION;
  if (message.reason !== 'wallet-error' && message.reason !== 'relay-error') return null;
  const said = String(message.detail || '').replace(/[\u0000-\u001f\u007f]+/g, ' ').trim().slice(0, 160);
  return said || (message.reason === 'relay-error' ? 'HiveAuth refused the request' : 'an error without a reason');
}
// The relay's `error` names no request, so the phone may still show this one: it counts as open for its whole lifetime.
const stillOpen = message => (message.reason === 'relay-error' ? { openForMs: WALLET_REQUEST_MS.hiveauth } : {});
function finishPending(message) {
  const request = pending;
  if (!request) return;
  pending = null;
  clearTimeout(request.timer);
  if (request.action === 'connect' && message.reason === 'refused' && (request.rescans || 0) < RESCANS && expectedAccount(request.account)) {
    disposeSession(false);
    connectHiveAuth(request.account, request.message, request.callback, request.retryWithQr);
    if (pending) { pending.rescans = (request.rescans || 0) + 1; return; }
  }
  // Keep the callback for every ambiguous relay answer, including expiry. A late
  // signed id is still useful after the finder has started or the page resumed.
  const walletError = message.type === 'uncertain' ? walletErrorText(message) : null;
  if (request.action === 'broadcast' && message.type === 'uncertain' && !walletError) {
    request.lateSince = Date.now();
    lateBroadcasts.set(request.id, request);
    session?.worker.postMessage({ id: request.id, action: 'release' });
  }
  if (request.action === 'connect') {
    if (message.type === 'connected' && session && message.account === request.account && expectedAccount(request.account) && Number.isFinite(message.expire) && message.expire > Date.now()) {
      session.expire = message.expire;
      session.credentials = message.credentials;   // kept in memory so a fresh worker can be restored even without localStorage (no request is ever resent, )
      storeSession(request.account, message.credentials);
      scheduleExpiry(message.expire);
      closeDialog();
      // a sign-in that rode on this connection gets its signature from the SAME approval.
      if (request.callback) {
        if (message.signature) request.callback({ success: true, result: message.signature });
        else if (request.message) {   // approved without a signature: ask over the approved session instead of failing a valid sign-in
          try { requestWalletSignChallenge(request.account, request.message, request.callback, { retryWithQr: request.retryWithQr }); } catch (error) { request.callback({ success: false, error: String(error?.message || error) }); }
        } else request.callback({ success: false, error: 'HiveAuth did not return a signature.' });
      }
    } else {
      if (request.callback) request.callback({ success: false, reason: message.reason, declined: message.reason === 'declined' || message.reason === 'refused', error: message.type === 'cancelled' ? 'cancelled' : connectionFailure(message.reason) });
      // cancelling a re-authentication of a stored session keeps that session (nothing proved it invalid).
      const keepStored = (message.type === 'cancelled' || message.reason === 'refused') && request.reauth;
      disposeSession(!keepStored);
      if (keepStored && expectedAccount(request.account)) restoreHiveAuth(request.account);
      closeDialog();
    }
  } else if (request.action === 'challenge') {   // a working saved session signs without reconnecting
    if (request.retryWithQr && (message.type === 'challenge-failed' || message.type === 'declined' || (message.type === 'not-sent' && message.reason !== 'busy'))) {
      restartChallengeWithQr(request);
      return;
    }
    closeDialog();
    if (message.type === 'challenged' && message.signature) request.callback({ success: true, result: message.signature });
    else if (message.type === 'declined') request.callback({ success: false, declined: true, error: 'declined' });
    else request.callback({ success: false, error: message.type === 'not-sent' ? 'HiveAuth session expired before signing.' : 'HiveAuth did not return a signature.' });
  } else {
    closeDialog();
    if (message.type === 'signed') {
      request.callback({ success: true, data: { key: request.authority || 'Posting' }, result: { id: message.txId } });
    } else if (message.type === 'declined') {
      request.callback({ success: false, declined: true, error: SIGNING_REJECTED });
    } else if (message.type === 'not-sent') {
      request.callback({ success: false, notSent: true, error: message.reason === 'busy'
        ? 'The wallet is still handling the earlier request. This request was not sent.'
        : message.reason === 'too-large' ? TOO_LARGE
        : message.reason === 'unreachable' ? UNREACHABLE
        : 'HiveAuth session expired before signing.' });
    } else {
      const stillChecking = message.reason === 'watchdog' || message.reason === 'expired';
      // an uncertain answer keeps the session (the claim still blocks re-signing this request, S3).
      // Only the wallet's own "not connected through HAS" answer proves the session is gone.
      const invalidSession = message.reason === 'invalid-session';
      if (invalidSession) disposeSession();
      // round 3 (maintainer, IN-0888 "End it once the request expires"): `walletExpired` = HiveAuth reported its OWN
      // request expired unsigned; `walletNoAnswer` = nothing came back at all (Ceres' watchdog fired). Neither is a wallet
      // answer that ended a signature: the shared confirmer decides what they mean.
      request.callback({ success: false, ambiguousBroadcast: true, stillChecking,
        relayConfirmed: request.relayConfirmed === true, ...(walletError ? { walletError, ...stillOpen(message) } : {}),
        ...(message.reason === 'expired' ? { walletExpired: true } : {}), ...(message.reason === 'watchdog' ? { walletNoAnswer: true } : {}),
        error: stillChecking ? `Ceres is still checking whether the wallet sent this (${message.reason}${Number.isFinite(message.waited) ? `, ${message.waited} s${message.reached ? '' : ', request never confirmed'}` : ''})`
          : walletError ? `The wallet reported: ${walletError}`
          : 'HiveAuth did not return a verified transaction id. The request may have been broadcast.' });
    }
  }
  if (session?.expire && session.expire <= Date.now() && lateBroadcasts.size === 0) disposeSession();
  if (request.action === 'broadcast' && !hasLogin(request.account)) forgetWallet(request.account);   // logged out while this signature was open
  notify();
}
function restartChallengeWithQr(request) {
  disposeSession();
  connectHiveAuth(request.account, request.message, request.callback, request.retryWithQr);
  if (!pending) request.callback({ success: false, error: 'HiveAuth could not start.' });
}
function startRequest(action, account, operations, callback, authority = 'Posting', credentials = null, retryWithQr = false) {
  if (pending) throw new Error('Finish the current wallet request first.');
  const id = crypto.randomUUID();
  const timer = setTimeout(() => finishPending({ type: action === 'connect' ? 'connect-failed' : action === 'challenge' ? 'challenge-failed' : 'uncertain', reason: action === 'connect' ? 'expired' : 'watchdog' }), 110000);
  pending = { id, action, account, callback, timer, authority, until: Date.now() + 110000, message: action === 'connect' || action === 'challenge' ? operations : undefined, reauth: Boolean(credentials), retryWithQr,
    operations: action === 'broadcast' ? operations : undefined, relayConfirmed: false };
  try { session.worker.postMessage({ id, action, account, operations: action === 'connect' || action === 'challenge' ? undefined : operations, message: action === 'connect' || action === 'challenge' ? operations : undefined, authority, ...(action === 'connect' && credentials ? { credentials } : {}) }); }
  catch (error) {
    clearTimeout(timer);
    pending = null;
    disposeSession();
    throw error;
  }
  notify();
}
// fix round 2 (astra-r2 P1-5, shape 18): the resend on a fresh worker is REMOVED. A missing sign_wait
// does not prove the relay never received the first request (the socket can die after delivering it), HiveAuth has no
// way to cancel a delivered request, and a second request for the same operations could be approved too. A request the
// relay never confirms ends in the watchdog's uncertain answer, and the shared confirmer finds it on Hive or keeps it
// honestly unresolved; nothing is ever sent twice.
function createHiveAuthWorker(account, expire = 0) {
    const workerUrl = new URL('./vendor/hiveauth-worker.js', import.meta.url);
    workerUrl.search = new URL(import.meta.url).search;
    const worker = new Worker(workerUrl);
    session = { account, worker, expire };
    worker.onmessage = ({ data }) => {
      if (session?.worker !== worker) return;
      if (data.type === 'restored') {
        if (data.account !== account || !Number.isFinite(data.expire) || data.expire <= Date.now()) { disposeSession(); notify(); return; }
        session.expire = data.expire;
        scheduleExpiry(data.expire);
        notify();
        return;
      }
      if (data.type === 'restore-failed') { disposeSession(); notify(); return; }
      if (!pending || data.id !== pending.id) {
        const late = lateBroadcasts.get(data.id);
        if (!late) return;
        if (data.type === 'sign-wait') {
          late.relayConfirmed = true;
          return;
        }
        if (data.type === 'signed') {
          lateBroadcasts.delete(data.id);
          late.callback({ success: true, lateSigned: true, data: { key: late.authority || 'Posting' }, result: { id: data.txId } });
        } else if (data.type === 'uncertain' && data.reason === 'expired') {
          // round 4 (astra-review-r4 : HiveAuth's OWN expiry after Ceres' watchdog still reaches the attempt
          // that asked (IN-0888); nothing is resent.
          lateBroadcasts.delete(data.id);
          late.callback({ success: false, late: true, ambiguousBroadcast: true, stillChecking: true, walletExpired: true,
            relayConfirmed: late.relayConfirmed === true,
            error: 'Ceres is still checking whether the wallet sent this (expired)' });
        } else if (data.type === 'uncertain' && walletErrorText(data)) {
          lateBroadcasts.delete(data.id);
          late.callback({ success: false, late: true, ambiguousBroadcast: true, walletError: walletErrorText(data), ...stillOpen(data),
            relayConfirmed: late.relayConfirmed === true, error: `The wallet reported: ${walletErrorText(data)}` });
          if (data.reason === 'invalid-session' && !pending) { disposeSession(); notify(); return; }
        } else if (data.type === 'declined') {
          // A late refusal ends the request: the confirmer may then prove it was not sent (the server times the closure).
          lateBroadcasts.delete(data.id);
          late.callback({ success: false, late: true, declined: true, error: SIGNING_REJECTED });
        } else if (data.type !== 'sign-wait') lateBroadcasts.delete(data.id);
        if (!pending && lateBroadcasts.size === 0 && session?.expire && session.expire <= Date.now()) disposeSession();
        if (settleTimer) settleWallet();   // the last open answer is here
        return;
      }
      if (pending.action === 'connect' && !expectedAccount(account)) { finishPending({ type: 'cancelled' }); closeDialog(); return; }
      if (data.type === 'auth-wait') {
        requestView = { title: 'HiveAuth', account, signing: pending.action === 'broadcast', status: pending.action === 'broadcast' ? SWITCH_TX : pending.rescans ? NEW_CODE : SWITCH_AUTH, link: data.link, svg: data.svg };
        notify();
      } else if (data.type === 'sign-wait') {
        if (pending.action !== 'broadcast') return;
        // the relay holds the request now; say so. (Nothing is ever resent: removed the resend.)
        pending.relayConfirmed = true;
        pending.expire = data.expire;
        walletClockTick();
        if (requestView?.account === pending.account && requestView.signing) requestView.status = RELAY_CONFIRMED;
        notify();
      } else finishPending(data);
    };
    worker.onerror = () => {
      if (session?.worker !== worker) return;
      if (pending) {
        finishPending({ type: pending.action === 'connect' ? 'connect-failed' : pending.action === 'challenge' ? 'challenge-failed' : 'uncertain', reason: 'transport' });
      } else {
        disposeSession();
        closeDialog();
        notify();
      }
    };
    return worker;
}
function restoreHiveAuth(account) {
  const credentials = storedSession(account);
  if (!credentials || !hiveAuthAvailable()) return;
  try {
    const worker = createHiveAuthWorker(account, credentials.expire);
    session.credentials = credentials;
    worker.postMessage({ id: crypto.randomUUID(), action: 'restore', account, credentials });
    scheduleExpiry(credentials.expire);
  } catch (_) { disposeSession(); }
}
function connectHiveAuth(account, message = null, callback = null, retryWithQr = false) {
  if (pending || !account || !expectedAccount(account) || !hiveAuthAvailable()) return;
  // a stored, unexpired session is re-authenticated with its own token and key (Keychain ignores a blank auth_req for an account it already holds).
  const credentials = storedSession(account);
  disposeSession(!credentials && session?.account === account);   // another account's pairing stays stored
  showDialog('Connect HiveAuth', account, false);
  try {
    createHiveAuthWorker(account);
    startRequest('connect', account, message, callback, 'Posting', credentials, retryWithQr);
  } catch (_) {
    disposeSession();
    requestView = { title: 'HiveAuth', account, status: connectionFailure('transport'), failed: true };
    notify();
  }
}

function walletLogo(kind) {
  const src = new URL(`./vendor/wallet/${kind}.svg`, import.meta.url).href;
  return `<img class="wallet-logo" src="${esc(src)}" alt="" aria-hidden="true">`;
}
// the wallet whose name and logo a sign-in label shows -- the remembered choice, else Keychain (the default), whatever the browser offers.
export function walletLabelKind(account = walletAccount()) { return walletPreference(account) || 'keychain'; }
export function walletLogoHtml(kind) { return walletLogo(kind); }
export function walletMethodLabelHtml(kind) { return `<span class="wallet-method">${kind === 'keychain' ? 'Keychain' : 'HiveAuth'}${walletLogo(kind)}</span>`; }
export function walletMethodHtml(account = walletAccount()) {
  return `<span class="wallet-method">${esc(walletName(account))}${walletLogo(walletKind(account))}</span>`;
}
// the waiting line
// while a signature is open, with the wallet's own logo and where to approve it.
// `options.since` (ms, when the wallet was asked) adds the time this wallet request
// stays open in Ceres and what happens when it runs out. The lifetimes are Ceres' own waits: broadcast-gate.js
// KEYCHAIN_RESPONSE_TIMEOUT_MS (120 s, Keychain extension) and the HiveAuth watchdog in startRequest below (110 s). Past them the
// outcome is unknown and Ceres asks the game; nothing is signed again. walletClockTick() keeps the clock running.
export const WALLET_REQUEST_MS = Object.freeze({ keychain: 120000, hiveauth: 110000 });
export const WALLET_EXPIRY_TEXT = 'If the time runs out, Ceres asks the game whether it went through. Do not sign it again.';
// HiveAuth says when its own request ends; until then (or when its clock makes no sense) Ceres' own wait counts.
function requestTtl(since, ttl) {
  const own = pending?.action === 'broadcast' ? Number(pending.expire) - Number(since) : NaN;
  return own > 0 && own < ttl ? own : ttl;
}
export function walletClockText(since, ttl, now = Date.now()) {
  const left = Math.max(0, Math.ceil((Number(since) + requestTtl(since, Number(ttl)) - now) / 1000));
  return left > 0 ? `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')} left` : 'Time is up';
}
export function walletWaitHtml(account = walletAccount(), authority = 'Posting', options = {}) {
  const kind = walletKind(account);
  const key = authority === 'Active' ? ' (Active key)' : '';
  const text = kind === 'hiveauth' ? `Check the Keychain app on your phone now and approve the request${key}.` : `Approve the request in the Keychain extension now${key}.`;
  // once the relay confirmed the request, a green line says it reached HiveAuth (the wait box itself stays amber: the approval is open).
  const relay = kind === 'hiveauth' && walletRelayConfirmed(account) ? ` <small class="wallet-relay-confirmed">${esc(RELAY_CONFIRMED_NOTE)}</small>` : '';
  const since = Number(options.since);
  if (!Number.isFinite(since) || since <= 0) return `<p class="wallet-wait is-${kind}" role="status"><span class="spinner" aria-hidden="true"></span>${walletLogo(kind)}<span>${esc(text)}${relay}</span></p>`;
  const ttl = WALLET_REQUEST_MS[kind] || WALLET_REQUEST_MS.keychain;
  return `<div class="wallet-wait is-${kind} has-clock" role="status"><span class="spinner" aria-hidden="true"></span>${walletLogo(kind)}<span class="wallet-wait-text"><span>${esc(text)} </span>${relay}<small>${esc(WALLET_EXPIRY_TEXT)}</small></span><b class="wallet-wait-clock" data-wallet-clock data-since="${since}" data-ttl="${ttl}" aria-live="off">${esc(walletClockText(since, ttl))}</b></div>`;
}
// Updates every running wallet clock under `root` in place (no re-render, so focus and buttons stay put).
export function walletClockTick(root = typeof document !== 'undefined' ? document : null, now = Date.now()) {
  for (const el of root?.querySelectorAll?.('[data-wallet-clock]') || []) el.textContent = el.dataset.until ? checkClockText(el.dataset.until, now) : walletClockText(el.dataset.since, el.dataset.ttl, now);
}
// What a screen says while the wallet is asked to sign `what` ("the order"; empty where the step is already named). HiveAuth asks on the phone, so the screen says so.
export function walletAsk(what = '', authority = 'Posting', account = walletAccount()) {
  const approve = ['Approve', what].filter(Boolean).join(' ');
  return walletKind(account) === 'hiveauth'
    ? { title: `${approve} on your phone`, text: `${walletRelayConfirmed(account) ? 'HiveAuth has the request. ' : ''}Open the Hive Keychain app and approve with your ${authority} key.` }
    : { title: `${approve} in your wallet`, text: `Your wallet asks you to sign with your ${authority} key.` };
}
// The time left to approve on the phone, counting down by itself for as long as it is on the page. Keychain opens its own window: no clock.
let clockTimer = null;
function runClock() {
  clockTimer ??= setInterval(() => {
    if (document.querySelector('[data-wallet-clock]')) walletClockTick();
    else { clearInterval(clockTimer); clockTimer = null; }
  }, 1000);
}
// Counts down to the end of the check that follows a request the phone let run out (`until`: requestTimeout in shared-confirmer.js).
function checkClockText(until, now = Date.now()) {
  const left = Math.ceil((Number(until) - now) / 1000);
  return left > 0 ? `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')} left` : 'Still checking';
}
export function checkClockHtml(until) {
  if (!until) return '';
  runClock();
  return `<b class="wallet-wait-clock" data-wallet-clock data-until="${until}" aria-live="off">${esc(checkClockText(until))}</b>`;
}
export function walletClockHtml(since, account = walletAccount()) {
  if (!since || walletKind(account) !== 'hiveauth') return '';
  runClock();
  return `<b class="wallet-wait-clock" data-wallet-clock data-since="${Number(since)}" data-ttl="${WALLET_REQUEST_MS.hiveauth}" aria-live="off">${esc(walletClockText(since, WALLET_REQUEST_MS.hiveauth))}</b>`;
}
export function walletSignLabelHtml(prefix = 'Sign with', account = walletAccount()) {
  return `<span class="wallet-sign-label">${decorateResourceMentions(esc(prefix))} ${walletMethodHtml(account)}</span>`;
}
// A faded sign button says why: Ceres is still checking, or no wallet is connected.
export function walletGateLabelHtml(label, checking = false, account = walletAccount()) {
  if (checking) return '<span class="wallet-sign-label"><span class="spinner spinner-sm" aria-hidden="true"></span>Checking…</span>';
  return walletReady(account) ? label : 'Log in first';
}
// What stands beside every sign button. Logged in: nothing, the sign button is all there is. Not logged in: ONE login button in place of the sign button
// (wallet.css hides the greyed one next to it). There is no wallet choice here; the login chooses the wallet (maintainer, 28 Dec 2026).
export function walletControlsHtml(account = walletAccount(), controlId = null, options = {}) {
  if (!account) return '';
  const id = controlId || String(++controlsId);
  const label = options.label || 'Log in to sign';
  const attrs = `data-wallet-account="${esc(account)}" data-wallet-controls-id="${esc(id)}" data-wallet-label="${esc(label)}"`;
  if (walletReady(account)) return `<section class="wallet-controls" ${attrs} hidden></section>`;
  const reconnect = hasLogin(account);
  const text = reconnect ? (walletKind(account) === 'keychain' ? 'Keychain not found. Log in again' : 'Connect your phone again') : label;
  return `<section class="wallet-controls is-login" ${attrs}><button type="button" class="hm-btn ceres-btn ceres-btn--primary wallet-login" data-control-density="comfortable" data-login-open>${esc(text)}</button></section>`;
}

export function walletCanSignTransaction(account) {
  return walletKind(account) === 'keychain' && typeof window.hive_keychain?.requestSignTx === 'function';
}

export function requestWalletSignature(account, transaction, authority, callback) {
  if (walletAccount() !== account) throw new Error('The selected player changed. Nothing was sent.');
  if (!walletCanSignTransaction(account) || !walletReady(account)) throw new Error('This wallet does not support separate transaction signing.');
  if (!['Posting', 'Active'].includes(authority)) throw new Error('Unsupported signing authority.');
  askKeychain(answer => window.hive_keychain.requestSignTx(account, transaction, authority, answer), callback);
}

export function requestWalletBroadcast(account, operations, callback, authority = 'Posting') {
  if (!['Posting', 'Active'].includes(authority)) throw new Error('Unsupported signing authority.');
  if (pending) throw new Error('Finish the current wallet request first.');
  if (!walletReady(account)) throw new Error(`${walletName(account)} is not connected for this account.`);
  if (walletKind(account) === 'keychain') {
    askKeychain(answer => window.hive_keychain.requestBroadcast(account, operations, authority, answer), callback);
    return;
  }
  // the SPS sale's pool transfer needs the Active key; HiveAuth carries `key_type` active to the Keychain app (library/hiveauth.md Q4).
  showDialog('HiveAuth', account, true);
  startRequest('broadcast', account, operations, callback, authority);
}

// the optional sign-in asks the wallet to sign ONE text (Posting key, no transaction). Same answer shape for both wallets: { success, result: signature } or
// { success: false, declined }. HiveAuth does it in ONE step: the text rides on the connection request, so one QR scan and one confirmation both pair the wallet and sign.
export function walletCanSignLogin(account = walletAccount()) {
  return walletKind(account) === 'keychain' ? keychainAvailable() && typeof window.hive_keychain?.requestSignBuffer === 'function' : hiveAuthAvailable();
}
export function requestWalletSignChallenge(account, message, callback, { retryWithQr = false } = {}) {
  if (pending) throw new Error('Finish the current wallet request first.');
  if (walletKind(account) === 'keychain') {
    if (!keychainAvailable()) throw new Error('Keychain is not available.');
    window.hive_keychain.requestSignBuffer(account, message, 'Posting', callback);
    return;
  }
  if (session?.account === account && session.expire > Date.now()) {   // already approved: never reconnect (a new QR would drop this valid session)
    showDialog('HiveAuth', account, true);
    requestView.status = SWITCH_AUTH;
    try { startRequest('challenge', account, message, callback, 'Posting', null, retryWithQr); } catch (error) { closeDialog(); throw error; }
    return;
  }
  connectHiveAuth(account, message, callback, retryWithQr);
  if (!pending) callback({ success: false, error: 'HiveAuth could not start.' });   // connectHiveAuth refused (not the selected account, or no secure context)
}

document.addEventListener('click', (event) => {
  const button = event.target.closest?.('[data-login-open]');
  if (!button) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  import('./login-box.js').then(({ openLogin }) => openLogin({ account: button.closest('.wallet-controls')?.dataset.walletAccount || walletAccount() }));
}, true);

window.addEventListener('ceres:login-changed', notify);
window.addEventListener('focus', notify);
document.addEventListener('visibilitychange', () => { if (!document.hidden) notify(); });
window.addEventListener('storage', (event) => {
  if (session?.account && event.key === hiveAuthSessionKey(session.account)) {
    if (event.newValue === null) { forgetLater.add(session.account); settleWallet(); }   // logged out in another tab
    else forgetLater.delete(session.account);   // logged in again there: the new pairing stays
  }
});
window.addEventListener('ceres:player-changed', settleWallet);

restoreHiveAuth(walletAccount());
