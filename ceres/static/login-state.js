// The one Ceres login (maintainer, 28 Dec 2026): who is logged in, in this browser. No imports, so every page and module can read it.
// The login itself is an HttpOnly cookie no script can read. This module keeps only what the screens show -- the account, the wallet that logged in and
// when it ends -- in localStorage, so every tab agrees at once. The server decides: any 401 is checked against GET /api/auth/session (`recheckLogin`).
const LOGIN_KEY = 'ceres:login:v1';
let loginInfo = readLogin();
let loginEndedFor = '';
let loginChanges = 0;   // an answer about an older login than the current one is not used

function readLogin() {
  try {
    const saved = JSON.parse(localStorage.getItem(LOGIN_KEY) || 'null');
    if (!saved || typeof saved.account !== 'string' || !saved.account) return null;
    return { account: saved.account, wallet: saved.wallet === 'keychain' || saved.wallet === 'hiveauth' ? saved.wallet : '', expires: Number(saved.expires) || 0, latest: Number(saved.latest) || 0 };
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
export function setLogin(info, { ended = false } = {}) {
  const before = loginInfo;
  ++loginChanges;
  loginInfo = info ? { account: loginName(info.account), wallet: info.wallet || '', expires: Number(info.expires) || 0, latest: Number(info.latest) || 0 } : null;
  if (loginInfo) loginEndedFor = '';
  else if (ended && before) loginEndedFor = before.account;
  else loginEndedFor = '';
  try {
    if (loginInfo) localStorage.setItem(LOGIN_KEY, JSON.stringify(loginInfo));
    else localStorage.removeItem(LOGIN_KEY);
  } catch (_) { /* blocked: this page still knows it */ }
  announceLogin(ended ? before?.account : '');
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
    if (loginInfo) loginEndedFor = '';
    if (before?.account === loginInfo?.account) return;
    announceLogin(before?.account);
    if (loginInfo) announceLogin(loginInfo.account);
  });
}
// Always asked, also when this browser remembers no login: the cookie may still be there, and then "Log out" must be too.
export const loginChecked = typeof fetch === 'function' ? recheckLogin() : Promise.resolve();
