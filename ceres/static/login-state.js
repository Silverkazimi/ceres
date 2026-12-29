// The one Ceres login (maintainer, 28 Dec 2026): who is logged in, in this browser. No imports, so every page and module can read it.
// HiveAuth: the login is an HttpOnly cookie no script can read; what the screens show is kept in localStorage, so every tab agrees at once.
// Keychain: Keychain does not tell a page when it is locked, so this login is never
// stored. It lives in this page's memory (`pageToken`) and ends with a reload, another page, a closed tab, or KEYCHAIN_IDLE_MS without use.
// The server decides: any 401 is checked against GET /api/auth/session (`recheckLogin`).
const LOGIN_KEY = 'ceres:login:v1';
let loginInfo = readLogin();
let pageToken = '';
let lastUse = 0;
export const KEYCHAIN_IDLE_MS = 10 * 60 * 1000;
let loginEndedFor = '';
let loginChanges = 0;   // an answer about an older login than the current one is not used

function readLogin() {
  try {
    const saved = JSON.parse(localStorage.getItem(LOGIN_KEY) || 'null');
    if (saved?.wallet === 'keychain') { localStorage.removeItem(LOGIN_KEY); return null; }   // stored by 1.17.0 or 1.17.1
    if (!saved || typeof saved.account !== 'string' || !saved.account) return null;
    return { account: saved.account, wallet: saved.wallet === 'hiveauth' ? 'hiveauth' : '', expires: Number(saved.expires) || 0, latest: Number(saved.latest) || 0 };
  } catch (_) { return null; }
}
// `other`: an account whose login changed without this page asking (ended, or another tab): open screens read its saved space again.
function announceLogin(other = '') {
  try {
    window.dispatchEvent(new CustomEvent('ceres:login-changed', { detail: { account: loginInfo?.account || null } }));
    if (other) window.dispatchEvent(new CustomEvent('ceres:space-changed', { detail: { account: other } }));
  } catch (_) { /* no window */ }
}
const loginName = account => String(account || '').toLowerCase();

export const loginAccount = () => loginInfo?.account || '';
export const hasLogin = account => Boolean(loginInfo) && loginInfo.account === loginName(account);
export const loginWallet = account => (hasLogin(account) ? loginInfo.wallet : '');
export const loginExpires = account => (hasLogin(account) ? { expires: loginInfo.expires, latest: loginInfo.latest } : null);
export const loginHasEnded = account => Boolean(account) && loginEndedFor === loginName(account);

// `info` = { account, wallet, expires, latest } (times in ms), or null after a logout. `ended`: the server ended it, the player did not ask for it.
// `token`: only for a Keychain login, which this page alone holds.
export function setLogin(info, { ended = false, token = '' } = {}) {
  const before = loginInfo, oldToken = pageToken;
  ++loginChanges;
  loginInfo = info ? { account: loginName(info.account), wallet: info.wallet || '', expires: Number(info.expires) || 0, latest: Number(info.latest) || 0 } : null;
  pageToken = loginInfo ? token : '';
  if (pageToken !== oldToken) lastUse = Date.now();   // the same login seen again is not use
  if (loginInfo && oldToken && oldToken !== pageToken) endOnServer(before?.account, oldToken);   // replaced: this page's earlier Keychain login is over
  if (loginInfo) loginEndedFor = '';
  else if (ended && before) loginEndedFor = before.account;
  else loginEndedFor = '';
  try {
    if (loginInfo?.wallet === 'hiveauth') localStorage.setItem(LOGIN_KEY, JSON.stringify(loginInfo));
    else if (loginInfo || !oldToken) localStorage.removeItem(LOGIN_KEY);   // a Keychain login that ends leaves another tab's HiveAuth login alone
  } catch (_) { /* blocked: this page still knows it */ }
  announceLogin(ended ? before?.account : '');
  watchLoginEnd();
}
// A page left open asks the server when the login runs out, so it never goes on showing an ended login. The server's answer decides.
let loginEndTimer = null;
function watchLoginEnd() {
  clearTimeout(loginEndTimer);
  const left = (loginInfo?.expires || 0) - Date.now();
  if (left <= 0 || left > 2147480000) return;
  loginEndTimer = setTimeout(recheckLogin, left + 1500);
  loginEndTimer?.unref?.();
}

// Headers of a request that uses the login: the page marker a cross-site request cannot send, and the account this page means. The server refuses the
// request when the login is somebody else's by now, so one account's changes never land in another account's space. ALWAYS sent, above all when this page
// no longer has that login (a switch in the middle of a save): the browser adds the cookie of the new login by itself.
export const pageOnlyLogin = () => Boolean(pageToken);
const pageLogin = () => (pageToken ? { Authorization: `Bearer ${pageToken}` } : {});
export const loginHeaders = account => ({ 'X-Ceres-Request': '1', 'X-Ceres-Account': loginName(account), ...pageLogin() });

// Ask the server who is logged in. Only a clear answer changes anything; a network error or an outage leaves the login as it is.
let loginCheck = null;
export function recheckLogin() {
  loginCheck ??= (async () => {
    const asked = loginChanges;
    try {
      const response = await fetch('/api/auth/session', { headers: { 'X-Ceres-Request': '1', ...pageLogin() } });
      if (response.status !== 200 && response.status !== 401) return;
      const seen = response.status === 200 ? await response.json() : { account: null };   // 401 answers a Keychain token that is over
      if (asked !== loginChanges) return;
      if (seen?.account === null || (seen?.wallet === 'keychain' && !pageToken)) { if (loginInfo) setLogin(null, { ended: true }); return; }
      if (typeof seen?.account !== 'string' || !seen.account) return;
      const next = { account: seen.account, wallet: seen.wallet || loginWallet(seen.account), expires: Number(seen.expires_at) * 1000 || 0, latest: Number(seen.latest_end) * 1000 || 0 };
      if (!loginInfo || ['account', 'wallet', 'expires', 'latest'].some(key => loginInfo[key] !== next[key])) setLogin(next, { token: pageToken });
    } catch (_) { /* not answered: nothing changes */ } finally { loginCheck = null; }
  })();
  return loginCheck;
}

if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
  window.addEventListener('storage', event => {   // another tab logged in, switched account or logged out
    if ((event.key !== LOGIN_KEY && event.key !== null) || pageToken) return;   // this page's own Keychain login belongs to no other tab
    const before = loginInfo;
    ++loginChanges;
    loginInfo = readLogin();
    if (loginInfo) loginEndedFor = '';
    watchLoginEnd();
    if (before?.account === loginInfo?.account) return;
    announceLogin(before?.account);
    if (loginInfo) announceLogin(loginInfo.account);
  });
}
// End the Keychain login of this page, here and on the server. An open signature is finished by the wallet as before.
function endPageLogin() {
  if (!pageToken) return;
  const account = loginInfo?.account, token = pageToken;
  setLogin(null, { ended: true });
  endOnServer(account, token);
}
function endOnServer(account, token) {
  const headers = { 'X-Ceres-Request': '1', 'X-Ceres-Account': loginName(account), Authorization: `Bearer ${token}` };
  try { fetch('/api/auth/logout', { method: 'POST', headers, keepalive: true }).catch?.(() => {}); } catch (_) { /* the server ends an unused one itself */ }
}
const idleTooLong = () => Boolean(pageToken) && Date.now() - lastUse >= KEYCHAIN_IDLE_MS;
function usedNow() { if (idleTooLong()) endPageLogin(); else lastUse = Date.now(); }   // after a sleep the timer is late: the first click must not revive it
if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
  window.addEventListener('pagehide', endPageLogin);   // also for the browser's Back, which could bring this page back as it was
  for (const type of ['pointerdown', 'keydown', 'wheel', 'touchstart', 'focus']) window.addEventListener(type, usedNow, { capture: true, passive: true });
  // The server ends a page login it has not heard from (PAGE_IDLE_SECONDS in auth.py), so a page in use says so.
  let lastSign = Date.now();
  setInterval(() => {
    if (idleTooLong()) endPageLogin();
    else if (pageToken && lastUse > lastSign && Date.now() - lastSign >= 4 * 60 * 1000) { lastSign = Date.now(); recheckLogin(); }
  }, 15000)?.unref?.();
}
watchLoginEnd();
// Always asked, also when this browser remembers no login: the cookie may still be there, and then "Log out" must be too.
export const loginChecked = typeof fetch === 'function' ? recheckLogin() : Promise.resolve();
