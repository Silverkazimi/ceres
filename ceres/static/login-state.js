// The one Ceres login (maintainer, 28 Dec 2026): who is logged in, in this browser. No imports, so every page and module can read it.
// The login itself is an HttpOnly cookie no script can read. This module keeps only what the screens show -- the account, the wallet that logged in and
// when it ends -- in localStorage, so every tab agrees at once and a reload, another page or a closed browser ends nothing (maintainer, 30 Dec 2026: "no login
// can end, unless the wallet forces an end").
// The server decides: any 401 is checked against GET /api/auth/session (`recheckLogin`).
const LOGIN_KEY = 'ceres:login:v2';   // not v1: a page of 1.17.4 or older that is still open deletes a Keychain login there, and this page would follow it
const ENDED_KEY = 'ceres:login-ended:v1';   // { account, over }: which login ended by itself and why, for every page until the next login or a log out
let loginInfo = readLogin();
let loginEnded = readEnded();
let loginChanges = 0;   // an answer about an older login than the current one is not used

function readLogin() {
  try {
    const saved = JSON.parse(localStorage.getItem(LOGIN_KEY) || 'null');
    if (!saved || typeof saved.account !== 'string' || !saved.account) return null;
    return { account: saved.account, wallet: saved.wallet === 'keychain' || saved.wallet === 'hiveauth' ? saved.wallet : '', expires: Number(saved.expires) || 0, latest: Number(saved.latest) || 0 };
  } catch (_) { return null; }
}
function readEnded() {
  try {
    const saved = JSON.parse(localStorage.getItem(ENDED_KEY) || 'null');
    return typeof saved?.account === 'string' ? { account: saved.account, over: saved.over === true } : null;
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
export const loginHasEnded = account => Boolean(account) && loginEnded?.account === loginName(account);
export const loginEndedOnTime = account => loginHasEnded(account) && loginEnded.over;   // false: ended early, by "Log out on all devices" for example

// `info` = { account, wallet, expires, latest } (times in ms), or null after a logout. `ended`: the server ended it, the player did not ask for it.
export function setLogin(info, { ended = false } = {}) {
  const before = loginInfo;
  ++loginChanges;
  loginInfo = info ? { account: loginName(info.account), wallet: info.wallet || '', expires: Number(info.expires) || 0, latest: Number(info.latest) || 0 } : null;
  loginEnded = !loginInfo && ended && before ? { account: before.account, over: before.expires > 0 && Date.now() >= before.expires - 1000 } : null;
  try {   // the reason first: another tab reads it when it hears that the login is gone
    if (loginEnded) localStorage.setItem(ENDED_KEY, JSON.stringify(loginEnded));
    else localStorage.removeItem(ENDED_KEY);
  } catch (_) { /* full or blocked: only the reason is missing elsewhere */ }
  try {
    if (loginInfo) localStorage.setItem(LOGIN_KEY, JSON.stringify(loginInfo));
    else localStorage.removeItem(LOGIN_KEY);
  } catch (_) { /* blocked: this page still knows it */ }
  announceLogin(ended ? before?.account : '');
  watchLoginEnd();
}
// A page left open asks the server when the login runs out, and then every minute until it is clear (no network after a sleep, a clock that is ahead).
// So it never goes on showing an ended login. The server's answer decides.
let loginEndTimer = null;
function watchLoginEnd() {
  clearTimeout(loginEndTimer);
  if (!loginInfo?.expires) return;
  const left = loginInfo.expires - Date.now();
  const step = 2147480000;   // the longest timer a browser can hold (24 days); a login may last 30
  loginEndTimer = left > step ? setTimeout(watchLoginEnd, step) : setTimeout(() => recheckLogin().then(watchLoginEnd), left > 0 ? Math.min(left + 1500, step) : 60000);
  loginEndTimer?.unref?.();
}

// Headers of a request that uses the login: the page marker a cross-site request cannot send, and the account this page means. The server refuses the
// request when the login is somebody else's by now, so one account's changes never land in another account's space. ALWAYS sent, above all when this page
// no longer has that login (a switch in the middle of a save): the browser adds the cookie of the new login by itself.
export const loginHeaders = account => ({ 'X-Ceres-Request': '1', 'X-Ceres-Account': loginName(account) });

// Ask the server who is logged in. Only a clear answer changes anything; a network error or an outage leaves the login as it is.
let loginCheck = null;
export function recheckLogin() {
  loginCheck ??= (async () => {
    const asked = loginChanges;
    try {
      const response = await fetch('/api/auth/session', { headers: { 'X-Ceres-Request': '1' } });
      if (response.status !== 200 && response.status !== 401) return;
      const seen = response.status === 200 ? await response.json() : { account: null };
      if (asked !== loginChanges) return;
      if (seen?.account === null) { if (loginInfo) setLogin(null, { ended: true }); return; }
      if (typeof seen?.account !== 'string' || !seen.account) return;
      const next = { account: seen.account, wallet: seen.wallet || loginWallet(seen.account), expires: Number(seen.expires_at) * 1000 || 0, latest: Number(seen.latest_end) * 1000 || 0 };
      if (!loginInfo || ['account', 'wallet', 'expires', 'latest'].some(key => loginInfo[key] !== next[key])) setLogin(next);
    } catch (_) { /* not answered: nothing changes */ } finally { loginCheck = null; }
  })();
  return loginCheck;
}

if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
  window.addEventListener('storage', event => {   // another tab logged in, switched account or logged out
    if (event.key !== LOGIN_KEY && event.key !== null) return;
    const before = loginInfo;
    ++loginChanges;
    loginInfo = readLogin();
    loginEnded = readEnded();
    watchLoginEnd();
    if (before?.account === loginInfo?.account) return;
    announceLogin(before?.account);
    if (loginInfo) announceLogin(loginInfo.account);
  });
}
watchLoginEnd();
// Always asked, also when this browser remembers no login: the cookie may still be there, and then "Log out" must be too.
export const loginChecked = typeof fetch === 'function' ? recheckLogin() : Promise.resolve();
