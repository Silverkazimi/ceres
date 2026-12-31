// claim SPS rewards from the wallet's SPS tab. One Posting-signed `sm_claim_rewards`, prepared by
// api/wallet/claim/preview, signed by the wallet through the shared broadcast gate, confirmed only by the
// game's own result via /api/wallet/claim/verify. / : the pending intent lives only in this
// page's memory -- never stored -- so an old claim can never resurface; rows saved by earlier versions are
// removed silently. : the known transaction is checked automatically in the original rewards card
// no transaction ID or manual check control is exposed. Confirmation quietly re-reads the SPS wallet total.
import { balancesChanged } from './balances-bus.js';
import { esc } from './format.js';
import { tokenIcon } from './harvest-state.js';
import { walletControlsHtml, walletReady, walletSignLabelHtml } from './wallet.js';
import { requestBroadcastThroughGate } from './broadcast-gate.js';
import { confirmAction, waitThrough } from './shared-confirmer.js';
import { applyOverlay, claimOverlay, pollPayout } from './wallet-settle.js';
import { claimPreviewSignal, walletPayoutSignal } from './wallet-payout-transport.js';

// IN-1284: a Hive transaction is confirmed or failed within seconds. The game's checks run at 0, 2, 4, 8, 12, 18, 26 and 36 s
// after the wallet's answer (shared schedule); the first check at or after 30 s without a game answer ends the wait on screen.
export const CLAIM_CAP_MS = 30000;
// the card shows only the title, the amounts, the new balances, a failure reason and the buttons; no explanatory text.
// After the game confirms: what the payout moved, from its own validator events (server `payout`), when it is known.
function payoutRows(payout) {
  if (!payout?.staked && !payout?.liquid) return '';
  const row = (label, change, figure) => `<li><span class="wallet-reward-label">${label}</span><span class="wallet-region-plots">${change}</span><span class="wallet-figure">${figure}${spsIcon()}</span></li>`;
  const delegated = Number(payout.delegated) || 0;
  return `<ul class="wallet-regions wallet-rewards" data-claim-payout>${payout.staked ? row('Staked SPS', `+${fmt(payout.staked.change)}`, fmt(payout.staked.after)) : ''}${payout.liquid ? row('Liquid SPS', `+${fmt(payout.liquid.change)}`, fmt(payout.liquid.after)) : ''}${delegated > 0 ? row('To SPS delegators', '', fmt(delegated)) : ''}</ul>`;
}
// Reward rows only when there is more than one; a single row would repeat the total.
const rewardRows = rows => (rows.length > 1 ? `<ul class="wallet-regions wallet-rewards">${rows.map(r => `<li><span class="wallet-reward-label">${esc(r.label)}</span><span></span><span class="wallet-figure">${fmt(r.balance)}${spsIcon()}</span></li>`).join('')}</ul>` : '');

const fmt = value => Number(value).toLocaleString(undefined, { maximumFractionDigits: 3 });
const key = player => `ceres:wallet-claim:pending:${player}`;
const button = (action, label, primary = false, disabled = false) => `<button type="button" class="ceres-btn ceres-btn--${primary ? 'primary' : 'secondary'}" data-control-density="touch" data-dec="claim:${action}"${disabled ? ' disabled' : ''}>${label}</button>`;
const spsIcon = () => `<img src="${esc(tokenIcon('SPS'))}" alt="SPS" class="wallet-token-icon">`;

const pendingByPlayer = new Map();

export function loadClaimPending(player) {
  try { localStorage.removeItem(key(player)); } catch (_) { /* storage unavailable: nothing to purge */ }
  return pendingByPlayer.get(player) || null;
}
function savePending(D, value) {
  if (value) pendingByPlayer.set(D.player, value);
  else pendingByPlayer.delete(D.player);
  D.claim.pending = value;
}

async function api(D, path, body, init = {}) {
  const response = await fetch(`/api/wallet/claim/${path}?player=${encodeURIComponent(D.player)}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}), ...init,
  });
  const result = await response.json();
  if (!response.ok) { const error = new Error(typeof result.detail === 'string' ? result.detail : 'Claim request failed. Please retry.'); error.status = response.status; throw error; }
  return result;
}

// (b): claim buttons must also freeze while the wallet drawer itself is loading (D.busy)
// not only while the claim's own request is in flight (claim.busy). Exported as a pure helper so
// the disabled-flag logic can be slice-tested without loading the wallet/broadcast-gate stack.
export function claimControlsDisabled(D) {
  return !!(D.claim.busy || D.busy);
}

// The game stopped showing the amount while the wallet was open: the one-button card replaces the review.
function amountHidden(D, fresh) {
  D.claim.review = null;
  D.rewards = { ...(D.rewards || {}), rows: [], total: null, last_claim_date: fresh.last_claim_date || null, next_claim_at: null };
  if (D.wallet) D.wallet.rewards = D.rewards;
  return new Error('The game no longer shows the amount. You see it after the claim.');
}
// A preview that never answers must not hold the button for ever.
async function preview(D) {
  try { return await api(D, 'preview', {}, { signal: claimPreviewSignal() }); } catch (error) {
    if (error.name === 'AbortError' || error.name === 'TimeoutError') throw new Error('The claim could not be prepared. Nothing was signed. Please try again.');
    throw error;
  }
}

export function claimHtml(D) {
  const claim = D.claim;
  const rewards = D.rewards;
  const disabled = claimControlsDisabled(D);
  if (claim.pending) {
    const p = claim.pending;
    const confirmed = p.status === 'confirmed', failed = p.status === 'failed', late = !confirmed && !failed && p.phase === 'late';
    const phase = confirmed ? 'done' : failed ? 'failed' : late ? 'late' : D.signing && p.phase !== 'sent' ? 'asked' : p.phase || 'checking';
    const title = confirmed ? 'SPS rewards claimed' : failed ? 'Claim rejected' : late ? 'Claim not confirmed' : phase === 'asked' ? 'Check Keychain for approval' : phase === 'sent' ? 'Claim sent' : 'Confirming claim';
    return `<div class="wallet-claim-flow is-${phase}" role="status" aria-live="polite">
      <h4>${title}</h4>
      ${confirmed ? `<div class="dec-receipt-amount">${spsIcon()}<div><span>Claimed</span><strong>${fmt(p.total)} <small>SPS</small></strong></div></div>${rewardRows(p.claimed || [])}${payoutRows(p.payout)}` : ''}
      ${failed ? `<p>${esc(p.message || 'The game rejected this claim.')}</p>` : ''}
      ${confirmed ? `<div class="dec-receipt-actions">${button('done', 'Done', true, disabled)}</div>` : failed || late ? `<div class="dec-receipt-actions">${button('retry', 'Review claim again', true, disabled)}</div>` : ''}</div>`;
  }
  if (claim.review) {
    const r = claim.review;
    return `<div class="wallet-claim-flow is-review"><h4>Claim SPS rewards</h4>
      <div class="dec-receipt-amount">${spsIcon()}<div><span>Claim total</span><strong>${fmt(r.total)} <small>SPS</small></strong></div></div>
      ${rewardRows(r.rows.filter(x => Number(x.balance) > 0))}
      <div class="dec-region-actions">${button('back', 'Back', false, disabled)}<span class="wallet-sign-pair">${walletControlsHtml(D.player)}${button('sign', walletSignLabelHtml('Claim and sign with'), true, disabled || !r.signing_enabled || !walletReady(D.player))}</span></div>
      ${!r.signing_enabled ? '<p>Signing is disabled on this server.</p>' : ''}</div>`;
  }
  const hidden = !!rewards && rewards.total == null;   // no amount to review: one button signs the claim
  const total = Number(rewards?.total || 0);
  const waiting = rewards?.next_claim_at && Date.parse(rewards.next_claim_at) > Date.now();  // one claim per 23 h
  if (hidden && !waiting) {
    const ready = walletReady(D.player), off = rewards.signing_enabled === false;
    return `<div class="dec-region-actions wallet-claim-actions"><span class="wallet-sign-pair">${ready ? '' : walletControlsHtml(D.player)}${button('sign', walletSignLabelHtml('Claim SPS with', D.player), true, disabled || !ready || off)}</span></div>${off ? '<p>Signing is disabled on this server.</p>' : ''}`;
  }
  return `<div class="dec-region-actions wallet-claim-actions">${button('review', waiting ? 'Claim SPS rewards (on cooldown)' : 'Claim SPS rewards', true, disabled || !rewards || total <= 0 || waiting)}</div>`;
}

// one read for the shared confirmer (/api/wallet/claim/verify by tx id); a missing id is found by the
// confirmer's own-history finder (). The former 2.5 s "reload and drop the intent" for a claim without an id is
// gone: a claim is only ever cleared by the game's answer or the chain.
async function check(D, render) {
  const player = D.player, intent = { ...D.claim.pending };
  // The claim being tracked: on screen (`pending`) or parked after "Review claim again" on the late card (`parked`), so a
  // confirmation that arrives afterwards is still shown. A new claim supersedes it (sign clears `parked`).
  const cur = () => D.claim.pending?.nonce === intent.nonce ? D.claim.pending : D.claim.parked?.nonce === intent.nonce ? D.claim.parked : null;
  const mine = () => player === D.player && !!cur();
  const save = value => {
    if (D.claim.pending?.nonce === intent.nonce) savePending(D, value);
    else { D.claim.parked = value; pendingByPlayer.set(D.player, value); }
  };
  // A claim with a known id but no saved operations is still read by that id (never left unchecked).
  if (D.claim.checking === intent.nonce || (!intent.ops && !intent.tx_id)) return;
  D.claim.checking = intent.nonce;
  if (!intent.tx_id && mine()) save({ ...cur(), phase: 'finding' });
  render();
  let reads = 0;
  try {
    const since = Number(intent.sent_at || intent.asked_at) || Date.now();
    let timedOut = false;
    const onUpdate = update => {
      if (!mine()) return;
      if (Boolean(update?.timedOut) !== timedOut) { timedOut = !timedOut; render(); }
      if (Date.now() - since >= CLAIM_CAP_MS) { if (cur().phase !== 'late') { save({ ...cur(), phase: 'late' }); render(); } }
      else if (++reads === 4) { save({ ...cur(), phase: 'retried' }); render(); }
    };
    const read = async (txId) => {
      if (mine() && cur().tx_id !== txId) { save({ ...cur(), tx_id: txId, phase: cur().phase === 'late' ? 'late' : 'checking' }); render(); }
      const result = await api(D, 'verify', { tx_id: txId, nonce: intent.nonce });
      if (result.status === 'confirmed') return { state: 'confirmed', result };
      if (result.status === 'failed') return { state: 'refused', result };
      if (mine() && cur().game_answer !== result.status) { save({ ...cur(), game_answer: result.status }); if (cur().phase === 'late') render(); }  // what the game said last (kept with the claim)
      return { state: 'pending' };   // `not_found` / `pending`: the game has not answered yet
    };
    const answer = intent.ops
      ? await confirmAction({ account: player, operations: intent.ops, txId: intent.tx_id || null, onUpdate, check: read })
      : { ...(await waitThrough({ key: `claim:${player}:${intent.nonce}`, account: player, txId: intent.tx_id,
        since: new Date(Number(intent.asked_at) || Date.now()).toISOString(), check: () => read(intent.tx_id), onUpdate }).done), txId: intent.tx_id };
    if (!mine()) return;
    if (D.claim.pending?.nonce !== intent.nonce) { D.claim.pending = D.claim.parked; D.claim.parked = null; D.claim.review = null; }  // answered after "Review claim again": shown now
    if (answer.state === 'confirmed' || answer.state === 'refused') {
      savePending(D, { ...D.claim.pending, ...answer.result, tx_id: answer.txId || D.claim.pending.tx_id, phase: answer.state === 'confirmed' ? 'done' : 'failed' });
      if (answer.state === 'confirmed') {
        // IN-1284 / : the claimed total shows now; the split follows silently from the payout (payoutArrived).
        const txId = answer.txId || intent.tx_id;
        if (answer.state === 'confirmed') balancesChanged({ player: D.player, assets: ['SPS'], id: `claim:${txId || intent.nonce}` });
        if (answer.result.payout) payoutArrived(D, render, intent.nonce, txId, answer.result.payout);
        else if (txId && answer.result.block_num) {
          pollPayout({ read: () => api(D, 'payout', { tx_id: txId, block_num: answer.result.block_num, total: answer.result.total }, { signal: walletPayoutSignal() }),
            apply: payout => payoutArrived(D, render, intent.nonce, txId, payout), stop: () => player !== D.player || (!!D.claim.pending && D.claim.pending.nonce !== intent.nonce && D.claim.parked?.nonce !== intent.nonce) }).catch(() => {});
        }
      }
    } else savePending(D, { ...D.claim.pending, status: 'failed', phase: 'failed', ...(answer.timedOut ? { timed_out: true } : {}), message: answer.error || 'The claim was not sent. Nothing changed.' });
    render();
  } finally { if (player === D.player && D.claim.checking === intent.nonce) D.claim.checking = false; }
}

// the payout reached the page (seconds after the confirm). The claim card gets its Staked / Liquid / delegator rows
// the wallet figures change through the overlay, and the balances bus starts the quiet reconciliation reads against it.
function payoutArrived(D, render, nonce, txId, payout) {
  for (const slot of ['pending', 'parked']) {
    const held = D.claim[slot];
    if (held?.nonce === nonce && held.status === 'confirmed') {
      if (slot === 'pending') savePending(D, { ...held, payout });
      else { D.claim.parked = { ...held, payout }; pendingByPlayer.set(D.player, D.claim.parked); }
    }
  }
  const overlay = claimOverlay(D.player, txId, payout);
  if (overlay) { D.spsClaim = overlay; if (D.wallet?.account) applyOverlay(D.wallet, overlay); }
  render();
  balancesChanged({ player: D.player, assets: ['SPS'], id: `claim-payout:${txId}` });
}

// Returns true when the action was a claim action (handled here).
export async function claimAction(D, name, render, account, reload) {
  const claim = D.claim;
  if (claim.busy) return true;
  D.error = '';
  if (name === 'back') { claim.review = null; render(); return true; }
  if (name === 'done') { savePending(D, null); claim.parked = null; claim.review = null; render(); return true; }
  if (name === 'retry' && claim.pending?.status === 'failed') { savePending(D, null); claim.parked = null; claim.review = null; render(); await reload(); return true; }
  // Late card: the claim keeps being tracked (parked); only the card goes away, so a later confirmation still shows.
  if (name === 'retry' && claim.pending?.phase === 'late' && claim.pending.status === 'pending') { claim.parked = claim.pending; claim.pending = null; claim.review = null; render(); await reload(); return true; }
  const generation = D.generation, player = D.player;
  // Closed, reopened or switched while the server prepared the claim: this click is over and must never reach a wallet.
  const over = () => generation !== D.generation || claim !== D.claim || player !== D.player;
  let asked = false;
  claim.busy = true; render();
  try {
    if (name === 'review') { const fresh = await preview(D); if (!over() && account() === player) { if (fresh.total == null) throw amountHidden(D, fresh); claim.review = fresh; } }
    if (name === 'verify') check(D, render);  // internal resume only; no manual control
    if (name === 'sign') {
      const fresh = await preview(D);
      if (over()) return true;
      if (account() !== player || fresh.player !== player) throw new Error('Player changed. Close and reopen the wallet.');
      if (!fresh.signing_enabled) throw new Error('Signing is disabled on this server.');
      if (!walletReady(D.player)) throw new Error('Log in before signing.');
      if (fresh.total == null && claim.review) throw amountHidden(D, fresh);
      if (fresh.total !== (claim.review ? claim.review.total : null)) { claim.review = fresh; throw new Error('The claimable amount changed. Review it before signing.'); }
      claim.parked = null;
      savePending(D, { nonce: fresh.nonce, total: fresh.total, shown: fresh.total != null, status: 'pending', phase: 'asked', asked_at: Date.now(), ops: fresh.operations });
      claim.review = null; asked = true; D.signing = true; render();
      try {
        const result = await requestBroadcastThroughGate(D.player, fresh.operations, response => {
          const tx = response?.result?.id || response?.result?.tx_id || response?.tx_id;
          if (typeof tx === 'string' && /^[a-f0-9]{40}$/i.test(tx)) { savePending(D, { ...D.claim.pending, tx_id: tx, phase: 'sent' }); render(); }
        });
        savePending(D, { ...D.claim.pending, tx_id: result.txId, phase: 'sent', sent_at: Date.now() }); render();
        D.signing = false;
        check(D, render);
      } catch (error) {
        if (typeof error.txId === 'string' && /^[a-f0-9]{40}$/i.test(error.txId) && D.claim.pending) {
          savePending(D, { ...D.claim.pending, tx_id: error.txId, phase: 'checking', sent_at: Date.now() });
          D.signing = false; check(D, render);
        } else if (error.broadcasted === false || (error.retryable && !error.ambiguousBroadcast)) {
          savePending(D, null); claim.review = fresh.total == null ? null : fresh;
        } else if (D.claim.pending) {
          D.signing = false; check(D, render);   // sent, id unknown: the shared confirmer finds it
        }
      }
    }
  } catch (error) { if (generation === D.generation) D.error = error.message; }
  finally { claim.busy = false; if (asked || claim === D.claim) D.signing = false; if (generation === D.generation || (claim === D.claim && player === D.player)) render(); }
  return true;
}
