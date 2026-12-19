// IN-1284 (replaces the IN-1176/IN-1268 re-read schedule): a confirmed SPS claim shows its claimed total at once (the game's
// tx result). : the Staked / Liquid split comes from the payout the server reads out of the claim's own validator
// transactions, which the validator shows only 27-39 s after the claim (it lags the Hive head 18-30 s; payout at claim + 3).
// The page asks /api/wallet/claim/payout about once a second for up to 60 s (pollPayout) and changes the figures silently
// when it arrives; after 60 s with no payout it stops quietly. Never a guessed split, no waiting state, no text.
// The game's balance list trails the payout, so it is read afterwards only as a silent background reconciliation. Per
// figure: list within 0.002 of the payout = agreed (from then on the list wins: a later change is the player's own); any
// other list figure before that = the validator wins and the shown figure stays (logged on the console, never on screen).
export const PAYOUT_POLL_MS = 60000;                       // ask for the payout for up to 60 s after the confirm
export const PAYOUT_STEP_MS = 1000;                        // about once a second
export const ROUNDING = 0.002;                             // list vs validator, more than this = the validator wins
export const RECONCILE_DELAYS_MS = [5000, 15000, 40000];   // quiet reads about 5 s, 20 s and 60 s after the payout
export const OVERLAY_MS = 10 * 60 * 1000;                   // a lagging list cannot undo the shown payout for 10 minutes
const TOKENS = { SPS: 'liquid', SPSP: 'staked' };

// the claim's own bus events (`claim:` / `claim-payout:`) keep the overlay; any other event naming SPS (a swap, a
// harvest, a routing step: the player's own later change) or an event without an id ends it. A missing id is not a claim.
export const isClaimEventId = id => /^claim(-payout)?:/.test(String(id || ''));
export const ownChangeEnds = ids => (ids || []).some(id => !isClaimEventId(id));

// null when the wallet on screen is an error read (no account).
export const spsFigures = wallet => (wallet?.account ? `${wallet.account.SPS ?? ''}|${wallet.account.SPSP ?? ''}` : null);
const num = value => (value != null && Number.isFinite(Number(value)) ? Number(value) : null);

// payout -> { player, tx, before: {SPS, SPSP}, after: {SPS, SPSP}, until }, or null when it carries no figure.
export function claimOverlay(player, txId, payout, now = Date.now()) {
  if (!payout) return null;
  const before = {}, after = {};
  for (const [token, key] of Object.entries(TOKENS)) {
    const f = payout[key];
    if (f && num(f.after) != null) { after[token] = num(f.after); before[token] = num(f.before); }
  }
  return Object.keys(after).length ? { player, tx: txId, before, after, until: now + OVERLAY_MS } : null;
}

// Puts the payout figures on a wallet read. Returns { stale } (true while the list has not yet agreed with a figure).
export function applyOverlay(wallet, overlay, { log = (...a) => console.warn(...a), now = Date.now() } = {}) {
  if (!overlay || !wallet?.account || now > overlay.until) return { stale: false, expired: true };
  let stale = false;
  for (const token of Object.keys(overlay.after)) {
    if (overlay.agreed?.[token]) continue;                                    // the list caught up: from now on it wins
    const list = num(wallet.account[token]), shown = overlay.after[token];
    if (list !== null && Math.abs(list - shown) <= ROUNDING + 1e-9) { (overlay.agreed ||= {})[token] = true; continue; }
    if (list !== null && list !== overlay.before[token] && !overlay.logged?.[token]) {
      (overlay.logged ||= {})[token] = true;                                  // once per figure, not on every quiet read
      log('[ceres] SPS reconciliation: the balance list disagrees with the claim payout; the payout figure stays',
        { figure: token, shown, list, tx: overlay.tx });
    }
    wallet.account[token] = shown; stale = true;                              // lagging or disagreeing list: the validator wins
  }
  return { stale };
}

// asks `read()` (one bounded server look) about once a second until it returns a payout, says the window holds
// none (`final`), `stop()` is true, or PAYOUT_POLL_MS have passed. Calls `apply(payout)` once. Errors are "not yet".
export async function pollPayout({ read, apply, stop = () => false, windowMs = PAYOUT_POLL_MS, stepMs = PAYOUT_STEP_MS,
  now = () => Date.now(), sleep = ms => new Promise(resolve => setTimeout(resolve, ms)) }) {
  const end = now() + windowMs;
  while (now() < end) {
    if (stop()) return null;
    let answer = null;
    try { answer = await read(); } catch (_) { answer = null; }
    if (stop()) return null;
    if (answer?.payout) { apply(answer.payout); return answer.payout; }
    if (answer?.final) return null;
    const left = end - now();
    if (left <= 0) break;
    await sleep(Math.min(stepMs, left));
  }
  return null;
}

// Quiet reads on the bounded schedule until `pending()` is false or the view moved on. Resolves true when reconciled.
export async function reconcileReads({ read, pending, stop = () => false, delays = RECONCILE_DELAYS_MS, sleep = ms => new Promise(resolve => setTimeout(resolve, ms)) }) {
  for (const delay of delays) {
    if (delay) await sleep(delay);
    if (stop()) return false;
    await read();
    if (stop()) return false;
    if (!pending()) return true;
  }
  return false;
}
