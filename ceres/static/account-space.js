// The player's own server space (the routing setup, staged changes) and the calls of the one Ceres login (login-state.js). The wallet signs ONE harmless
// text (not a transaction, nothing is paid or broadcast); the server answers with an HttpOnly cookie.
import { loginAccount, loginHeaders, loginWallet, hasLogin, recheckLogin, setLogin } from './login-state.js';
import { forgetWallet, requestWalletSignChallenge, walletAllowedUntil, walletCanSignLogin } from './wallet.js';

const hex = bytes => [...bytes].map(byte => byte.toString(16).padStart(2, '0')).join('');
async function sha256Hex(text) { return hex(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text)))); }

export const hasSession = account => hasLogin(account);
export const sessionWallet = account => loginWallet(account);
export function spaceAvailable(account) {   // the selected wallet can sign the login text (Keychain, or HiveAuth: it pairs and signs in one step)
  return walletCanSignLogin(account);
}

async function call(method, path, { account, body, headers = {}, signal } = {}) {
  const response = await fetch(path, { method, headers: { ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}), 'X-Ceres-Request': '1', ...(account ? loginHeaders(account) : {}), ...headers },
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}), ...(signal ? { signal } : {}) });
  let data = null;
  try { data = await response.json(); } catch (_) { data = null; }
  if (response.status === 401 && account && hasLogin(account)) await recheckLogin();   // the login ended, or another tab switched the account
  return { status: response.status, data, etag: response.headers?.get?.('ETag') || null, merged: response.headers?.get?.('X-Routing-Merged') || null };
}

// (, ; maintainer ruling 20 Dec 2026): the routing setup has ONE home, the player's space on the production server. Routing copies an older
// version kept in this browser (`ceres:harvest-routing:v1:`, `ceres:space-synced:v1:`, `ceres:routing-v2-members:`, `ceres:routing-v2-excluded:`)
// are never read, shown, compared, uploaded or merged again ("the production server always wins"), and are left in place: nothing is deleted without the player.

// One routing request to the production server, ended after ROUTING_TIMEOUT_MS so the screen says "Not saved" within 5 seconds. Without a login nothing is sent (401).
export const ROUTING_TIMEOUT_MS = 5000;
export async function routingRequest(account, method, { body, headers = {}, timeoutMs = ROUTING_TIMEOUT_MS } = {}) {
  account = String(account).toLowerCase();
  if (!hasLogin(account)) return { status: 401, data: null, etag: null, merged: null };
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  const timer = setTimeout(() => controller?.abort(), timeoutMs);
  try { return await call(method, '/api/me/routing', { account, body, headers, signal: controller?.signal }); }
  catch (_) { return { status: 0, data: null, etag: null, merged: null, reason: controller?.signal?.aborted ? 'timeout' : 'network' }; }
  finally { clearTimeout(timer); }
}
// The login header for a request that must prove the account (the routing preview binds to the stored setup).
export function sessionHeaders(account) { return loginHeaders(account); }

function walletSign(account, message) {   // the selected wallet signs the text; both wallets answer the same way
  return new Promise((resolve, reject) => {
    try {
      requestWalletSignChallenge(account, message, (answer) => {
        const signature = answer?.result;
        if (answer?.success && typeof signature === 'string' && /^[0-9a-f]{130}$/i.test(signature)) resolve(signature);
        else reject(new Error(answer?.reason === 'expired' ? 'no-answer' : answer?.declined || /cancel|reject|declin/i.test(String(answer?.error || '')) ? 'declined' : 'wallet'));
      }, { retryWithQr: true });
    } catch (error) { reject(error); }
  });
}

// Sign in: challenge -> wallet signs the exact text -> verify. Returns { ok } or { ok: false, reason }.
export async function signIn(account, { sign = walletSign, shouldContinue = () => true, wallet = '' } = {}) {
  account = String(account).toLowerCase();
  try {
    const verifier = hex(crypto.getRandomValues(new Uint8Array(32)));
    const binding = await sha256Hex(verifier);
    const challenge = await call('POST', '/api/auth/challenge', { body: { account, binding, purpose: 'login' } });
    if (challenge.status !== 200 || typeof challenge.data?.message !== 'string') return { ok: false, reason: challenge.status === 429 ? 'busy' : 'unavailable' };
    if (!shouldContinue()) return { ok: false, reason: 'declined' };   // Cancel before the wallet request starts
    const signature = await sign(account, challenge.data.message);
    if (!shouldContinue()) return { ok: false, reason: 'declined' };
    const allowed = walletAllowedUntil(account, wallet);   // the login never outlasts what the player allowed in the wallet
    const verified = await call('POST', '/api/auth/verify', { body: { challenge_id: challenge.data.challenge_id, verifier, signatures: [signature], wallet,
      ...(allowed ? { allowed_seconds: Math.max(1, Math.floor((allowed - Date.now()) / 1000)) } : {}) } });
    if (verified.status !== 200 || verified.data?.account !== account) {
      return { ok: false, reason: verified.status === 401 ? 'refused' : verified.status === 503 ? 'unavailable' : 'failed' };
    }
    // The cookie is set now, so the player IS logged in, even if Cancel came in the same moment.
    const now = Date.now();
    setLogin({ account, wallet, expires: now + (Number(verified.data.idle_seconds) || 0) * 1000, latest: now + (Number(verified.data.max_seconds) || 0) * 1000 });
    return { ok: true };
  } catch (error) { return { ok: false, reason: ['declined', 'no-answer', 'wallet'].includes(error?.message) ? error.message : 'failed' }; }
}

// Log out here, or on every device. Without a clear answer from the server the login stays, because the cookie does too.
export async function signOut(account, { everywhere = false } = {}) {
  account = String(account).toLowerCase();
  if (!hasLogin(account)) return { ok: true };
  try {
    const reply = await call('POST', everywhere ? '/api/auth/logout-all' : '/api/auth/logout', { account });
    if (reply.status !== 200 && reply.status !== 401) return { ok: false };
    if (everywhere && reply.status === 401) {   // this login was over already, so the server ended none of the others
      const other = loginAccount();
      if (other && other !== account) return { ok: false, reason: 'switched' };   // another tab switched the login: that one stays
      if (other) setLogin(null, { ended: true });
      forgetWallet(account);
      return { ok: false, reason: 'ended' };
    }
  } catch (_) { return { ok: false }; }
  if (hasLogin(account)) setLogin(null);
  forgetWallet(account);
  return { ok: true };
}

// (W3b): delete the saved space or the cached data. The wallet signs a text made for exactly this deletion (the server writes the wording); a login session is
// not enough. Returns { ok, ...report } or { ok: false, reason }.
export async function deleteSaved(account, scope, { sign = walletSign } = {}) {
  account = String(account).toLowerCase();
  try {
    const verifier = hex(crypto.getRandomValues(new Uint8Array(32)));
    const binding = await sha256Hex(verifier);
    const challenge = await call('POST', '/api/auth/challenge', { body: { account, binding, purpose: 'delete-all', scope } });
    if (challenge.status !== 200 || typeof challenge.data?.message !== 'string') return { ok: false, reason: challenge.status === 429 ? 'busy' : 'unavailable' };
    const signature = await sign(account, challenge.data.message);
    const done = await call('POST', '/api/me/delete', { body: { challenge_id: challenge.data.challenge_id, verifier, signatures: [signature], scope } });
    if (done.status !== 200) return { ok: false, reason: done.status === 401 ? 'refused' : 'unavailable' };
    if (scope === 'space') { if (hasLogin(account)) setLogin(null); forgetWallet(account); }   // the server ended its sessions; so does this page
    if (scope === 'space') { try { localStorage.removeItem(`ceres:space-synced:v1:${account}`); localStorage.removeItem(`ceres:staged-synced:v1:${account}`); } catch (_) { /* nothing to forget */ } }
    return { ok: true, ...done.data };
  } catch (error) { return { ok: false, reason: error?.message === 'declined' ? 'declined' : 'failed' }; }
}

// Sign in and announce `ceres:space-changed`, so an open routing screen reads the stored routing from the production server (: nothing local is merged or uploaded).
export async function connect(account, { shouldContinue = () => true, wallet = '', renew = false } = {}) {
  account = String(account).toLowerCase();
  const signed = !renew && hasSession(account) ? { ok: true } : await signIn(account, { shouldContinue, wallet });
  if (!signed.ok) return signed;
  if (!shouldContinue()) return { ok: false, reason: 'declined' };   // nothing more after Cancel
  window.dispatchEvent(new CustomEvent('ceres:space-changed', { detail: { account } }));
  return { ok: true };
}

export async function disconnect(account, options) {
  const done = await signOut(account, options);
  window.dispatchEvent(new CustomEvent('ceres:space-changed', { detail: { account: String(account).toLowerCase() } }));
  return done;
}

