// The one Ceres login (maintainer, 28 Dec 2026): who is logged in, in this browser. No imports, so every page and module can read it.
// HiveAuth: the login is an HttpOnly cookie no script can read; what the screens show is kept in localStorage, so every tab agrees at once.
// Keychain: Keychain does not tell a page when it is locked, so this login is never
// stored. It lives in this page's memory (`pageToken`) and ends with a reload, a closed tab, any other page, or KEYCHAIN_IDLE_MS without use.
// Only Ceres's own links between its pages take it along.
// The server decides: any 401 is checked against GET /api/auth/session (`recheckLogin`).
const LOGIN_KEY = 'ceres:login:v1';
const MOVE_KEY = 'ceres:login-move', MOVE_MS = 20000, MOVE_WAIT_MS = 2500, TAKE_WAIT_MS = 6000;   // MOVE_MS as HANDOVER_SECONDS in auth.py; cards.html reads the key too
let arriving = readMove();   // the login this page was opened with, until the server has answered
let loginInfo = arriving ? null : readLogin();
let pageToken = '';
let moving = null;   // the page this one is about to open, with the login: { to, code, at }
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
export const loginArriving = () => arriving?.account || '';   // on its way from the page before: drawn as logged in, but it opens nothing yet
export const loginHasEnded = account => Boolean(account) && loginEndedFor === loginName(account);

// `info` = { account, wallet, expires, latest } (times in ms), or null after a logout. `ended`: the server ended it, the player did not ask for it.
// `token`: only for a Keychain login, which this page alone holds.
// `moved`: it came along from the page before, so what other tabs remember stays as it is.
export function setLogin(info, { ended = false, token = '', moved = false } = {}) {
  const before = loginInfo, oldToken = pageToken;
  ++loginChanges;
  loginInfo = info ? { account: loginName(info.account), wallet: info.wallet || '', expires: Number(info.expires) || 0, latest: Number(info.latest) || 0 } : null;
  pageToken = loginInfo ? token : '';
  if (pageToken !== oldToken) dropMove();
  if (pageToken !== oldToken) lastUse = Date.now();   // the same login seen again is not use
  if (loginInfo && oldToken && oldToken !== pageToken) endOnServer(before?.account, oldToken);   // replaced: this page's earlier Keychain login is over
  if (loginInfo) loginEndedFor = '';
  else if (ended && before) loginEndedFor = before.account;
  else loginEndedFor = '';
  try {
    if (moved) { /* nothing new for this browser */ } else if (loginInfo?.wallet === 'hiveauth') localStorage.setItem(LOGIN_KEY, JSON.stringify(loginInfo));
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
  if (arriving) return loginChecked;   // the login of the page before is on its way, and its answer comes first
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

// From one Ceres page to the next (board, Cards, start page) in the same tab. The page asks the server for a code that works once and for MOVE_MS, and the
// next page trades it for a login of its own. Only the code passes through sessionStorage, never the login, and only for the address that was clicked.
// A reload, a typed address, a new tab and the browser's Back carry nothing. Whatever fails, the next page simply shows its Log in button.
function readMove() {
  try {
    const move = JSON.parse(sessionStorage.getItem(MOVE_KEY) || 'null');
    if (!move) return null;
    sessionStorage.removeItem(MOVE_KEY);
    const age = Date.now() - move.at, how = globalThis.performance?.getEntriesByType?.('navigation')?.[0]?.type || 'navigate';
    return how === 'navigate' && move.to === location.href && age >= 0 && age < MOVE_MS && move.code && move.account ? move : null;
  } catch (_) { return null; }
}
function dropMove() {
  if (!moving) return;
  clearTimeout(moving.timer);
  if (moving.code) try { sessionStorage.removeItem(MOVE_KEY); } catch (_) { /* it runs out */ }
  moving = null;
}
const isCeresPage = url => url.origin === location.origin && (url.pathname === '/' || url.pathname === '/cards');
function openMoved() {
  sessionStorage.setItem(MOVE_KEY, JSON.stringify({ account: loginInfo.account, code: moving.code, to: moving.to, at: moving.at }));
  location.href = moving.to;
}
// Every script that opens another Ceres page goes through here; plain links do too (the click listener below).
export async function goTo(address) {
  if (!pageToken && !arriving) { location.href = address; return; }   // nothing to take along: as a plain link
  const to = new URL(address, location.href);
  if (arriving) await loginSettled();
  if (idleTooLong()) endPageLogin();
  if (!pageToken || !isCeresPage(to)) { location.href = to.href; return; }
  if (moving) { moving.to = to.href; if (moving.code) openMoved(); return; }   // a second click: the same code, the last address
  const move = moving = { to: to.href, code: '', at: Date.now(), timer: null };
  const stop = new AbortController(), late = setTimeout(() => stop.abort(), MOVE_WAIT_MS);
  try {
    const response = await fetch('/api/auth/handover', { method: 'POST', headers: loginHeaders(loginInfo.account), signal: stop.signal });
    const code = response.ok ? (await response.json()).code : '';
    if (moving === move && code) {
      move.code = code;
      move.timer = setTimeout(dropMove, MOVE_MS - (Date.now() - move.at));   // still here: the page was not left after all
      openMoved();
      return;
    }
  } catch (_) { /* no code: the next page asks for a login */ } finally { clearTimeout(late); }
  if (moving === move) moving = null;
  location.href = move.to;
}
const after = ms => new Promise(resolve => { setTimeout(resolve, ms)?.unref?.(); });
// Whoever waits for an arriving login waits this long at most: a slow server never holds up a click.
export const loginSettled = () => Promise.race([loginChecked, after(MOVE_WAIT_MS)]);
async function takeMove() {
  const move = arriving;
  const answer = (async () => {
    try {
      const response = await fetch('/api/auth/handover/take', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Ceres-Request': '1' },
        body: JSON.stringify({ code: move.code, account: move.account }) });
      return response.ok ? await response.json() : null;
    } catch (_) { return null; }   // a normal login
  })();
  const seen = await Promise.race([answer, after(TAKE_WAIT_MS).then(() => 'late')]);
  arriving = null;
  if (seen === 'late') answer.then(got => { if (got?.token) endOnServer(got.account, got.token); });   // nobody waits for it any more
  if (seen?.token && seen.account === move.account && !loginInfo) {
    setLogin({ account: seen.account, wallet: seen.wallet, expires: Number(seen.expires_at) * 1000, latest: Number(seen.latest_end) * 1000 }, { token: seen.token, moved: true });
    lastUse = move.at;   // the click that left the page before: the idle time goes on from there
    return;
  }
  if (seen?.token) endOnServer(seen.account, seen.token);   // logged in here in the meantime: that newer login stays
  if (!loginInfo) { loginInfo = readLogin(); announceLogin(); watchLoginEnd(); }
  await recheckLogin();
}
function followLink(event) {
  if ((!pageToken && !arriving) || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const link = event.target?.closest?.('a[href]');
  if (!link || (link.target && link.target !== '_self') || link.hasAttribute('download')) return;
  const to = new URL(link.href, location.href);
  if (!isCeresPage(to) || (to.hash && to.href.split('#')[0] === location.href.split('#')[0])) return;
  event.preventDefault();
  goTo(to.href);
}

if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
  window.addEventListener('click', followLink);   // last, so a click that a screen handles itself stays its own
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
function endOnServer(account, token, path = '/api/auth/logout') {
  const headers = { 'X-Ceres-Request': '1', 'X-Ceres-Account': loginName(account), Authorization: `Bearer ${token}` };
  try { fetch(path, { method: 'POST', headers, keepalive: true }).catch?.(() => {}); } catch (_) { /* the server ends an unused one itself */ }
}
// A screen that saves its last edits while the page closes registers here, never with a `pagehide` listener of its own: the browser runs those in the order
// they were added, capture or not (measured in Chromium 148), so the login would already be gone. `save` must send at once: fetch with keepalive, no await before it.
const lastSaves = new Set();
export function beforeLeaving(save) { lastSaves.add(save); return () => lastSaves.delete(save); }
function leavePage() {
  if (idleTooLong()) endPageLogin();   // over before it was left (the computer slept): the saves below no longer have it
  for (const save of lastSaves) try { save(); } catch (_) { /* one screen's error neither stops the others nor keeps the login */ }
  if (!moving?.code || Date.now() - moving.at >= MOVE_MS) { endPageLogin(); return; }
  const account = loginInfo?.account, token = pageToken;
  clearTimeout(moving.timer);
  moving = null;   // the code stays for the next page
  setLogin(null);   // it went along, it did not end
  endOnServer(account, token, '/api/auth/handover/leave');
}
const idleTooLong = () => Boolean(pageToken) && Date.now() - lastUse >= KEYCHAIN_IDLE_MS;
function usedNow() { if (idleTooLong()) endPageLogin(); else lastUse = Date.now(); }   // after a sleep the timer is late: the first click must not revive it
if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
  window.addEventListener('pagehide', leavePage);   // also for the browser's Back, which could bring this page back as it was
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
export const loginChecked = typeof fetch === 'function' ? (arriving ? takeMove() : recheckLogin()) : Promise.resolve();
