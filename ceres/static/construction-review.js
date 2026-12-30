import { BOARD, playerQueryAppend, renderNotices } from './board.js';
import { constructionCardHtml } from './construction-card.js';
import { requestSignatureThroughGate } from './broadcast-gate.js';
import { esc, num } from './format.js';
import { confirmAction, registerReview } from './shared-confirmer.js';
import { CERES_STAGE } from './staging.js';
import { walletAsk, walletClockHtml } from './wallet.js';
import { prepareWorksiteCompletion, refreshConfirmedPlot, worksiteOverflowWorkers } from './worksite.js';

let review = null;

export function currentConstructionReview() {
  return review?.account === BOARD?.player ? review : null;
}

export function closeConstructionReview() {
  if (currentConstructionReview()?.busy || currentConstructionReview()?.pending) return false;
  review = null;
  return true;
}

async function prepareStep(state, freshRow) {
  const { deedUid, account } = state;
  const row = await freshRow(deedUid, { live: true });
  if (!row || BOARD?.player !== account || row.asset_fetch?.status === 'failed'
      || row.asset_fetch?.worker_detail_pending || row.assets_loaded === false) {
    throw new Error('Could not verify the live worker roster. Try again.');
  }
  if (!row.worksite_completion) throw new Error('The game does not currently show this construction as finished.');
  const { project_id: project, to: resource, to_label: title, grain_cost: grain } = row.worksite_completion;
  const workers = worksiteOverflowWorkers(row);
  if (!workers.length) {
    const plan = await prepareWorksiteCompletion(row);
    if (plan.account !== account) throw new Error('The active account changed. Reopen this review.');
    return { kind: 'complete', project, title, resource, workers, grain: plan.grainCost, operations: plan.chunk.operations, actionId: plan.actionId };
  }
  const refs = new Set(workers.map(({occupant}) => occupant.asset_ref));
  if (CERES_STAGE.some(move => refs.has(move.asset_ref)
      || (move.deed_uid === deedUid && move.group_id === 'worker' && Number(move.slot_index) >= 5))) {
    throw new Error('These worker slots already have changes in Changes. Resolve those entries, then reopen this review.');
  }
  const moves = workers.map(({ index, occupant }) => ({
    deed_uid: deedUid, group_id: 'worker', slot_index: index, action: 'unstake', asset_ref: occupant.asset_ref,
  }));
  const response = await fetch(playerQueryAppend('/api/plots/' + encodeURIComponent(deedUid) + '/op-preview'), {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ moves, capture_generated_at: BOARD?.generated_at || null }),
  });
  const result = await response.json().catch(() => ({}));
  const operations = result.chunks?.length === 1 ? result.chunks[0].operations : null;
  if (!response.ok || result.account !== account || result.key_tier !== 'Posting'
      || result.excluded_moves?.length || operations?.length !== 1) {
    throw new Error(result.detail?.message || (typeof result.detail === 'string' ? result.detail : '')
      || 'Could not verify all worker removals. Try again.');
  }
  const body = JSON.parse(operations[0][1].json);
  const operationRefs = body.unstake?.cards?.map(card => card.card_uid);
  if (body.deed_uid !== deedUid || !operationRefs || operationRefs.length !== refs.size
      || new Set(operationRefs).size !== refs.size || !operationRefs.every(ref => refs.has(ref))
      || body.unstake.items?.length || body.stake?.cards?.length || body.stake?.items?.length) {
    throw new Error('The live worker list changed. Review it again before signing.');
  }
  return { kind: 'unstake', project, title, resource, workers, grain, operations, notices: result.notices || [] };
}

function transactionTerms({ operations }) {
  return JSON.stringify(operations.map(([name, operation]) => {
    const fields = JSON.parse(operation.json);
    delete fields.n;
    return [name, { ...operation, json: fields }];
  }));
}

export async function openConstructionReview(item, freshRow, redraw) {
  if (currentConstructionReview()?.busy || currentConstructionReview()?.pending) return;
  const state = review = { account: BOARD?.player, deedUid: item.deedUid, title: item.toLabel, row: item.row,
    busy: true, message: 'Checking the live worksite…' };
  redraw();
  try {
    state.step = await prepareStep(state, freshRow);
    state.title = state.step.title || state.title;
    state.unstakeNeeded = state.step.kind === 'unstake';
    state.message = '';
  } catch (error) {
    state.error = error.message;
  } finally {
    state.busy = false;
    redraw();
  }
}

async function verifyConstructionStep(state, operations, txId) {
  let verificationAttempt = 0;
  return confirmAction({ account: state.account, operations, txId, check: async (id, { signal } = {}) => {
    if (BOARD?.player !== state.account) return { state: 'pending' };
    const response = await fetch(playerQueryAppend('/api/op-verify'), {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, signal,
      body: JSON.stringify({ tx_id: id, operations, verification_attempt: ++verificationAttempt }),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error('The game result is temporarily unavailable.');
    if (result.state === 'domain-confirmed') return { state: 'confirmed', result };
    if (['game-refused', 'domain-mismatch', 'domain-not-applied'].includes(result.state)) return { state: 'refused', result };
    return { state: 'pending', result };
  } });
}

export async function signConstructionStep(freshRow, redraw) {
  const state = currentConstructionReview();
  if (!state?.step || state.busy || state.pending || state.done) return;
  state.busy = true;
  state.error = '';
  state.asked = null;
  state.message = 'Checking the latest terms…';
  redraw();
  try {
    const step = await prepareStep(state, freshRow);
    if (review !== state || BOARD?.player !== state.account) return;
    if (step.kind !== state.step.kind || step.project !== state.step.project || step.grain !== state.step.grain
        || transactionTerms(step) !== transactionTerms(state.step)) {
      state.step = step;
      state.title = step.title || state.title;
      state.unstakeNeeded ||= step.kind === 'unstake';
      if (step.kind === 'unstake') state.unstaked = false;
      state.error = 'The live worksite changed. Review the updated step before signing.';
      return;
    }
    const { operations } = step;
    const actionId = step.actionId || (await registerReview(state.account, operations,
      { reviewKey: 'worksite:' + state.deedUid + ':overflow' })).actionId;
    if (review !== state || BOARD?.player !== state.account) return;
    state.message = `${walletAsk().title}…`;
    state.asked = Date.now();
    redraw();
    let txId;
    try {
      const sent = await requestSignatureThroughGate(state.account, operations, () => {}, 'Posting', null, { actionId });
      txId = sent.txId;
      state.pending = true;
      state.asked = null;
      state.message = 'Wallet approved. Waiting for the transaction to reach the game…';
      redraw();
      await sent.submitted;
    } catch (error) {
      if (!error.inclusionUnobserved && !error.ambiguousBroadcast && (!txId || error.broadcasted === false)) {
        state.pending = false;
        const reason = error.message || 'The wallet request could not be completed.';
        state.error = /did not approve|reject|declin|cancel/i.test(reason)
          ? 'Wallet approval declined. Nothing was sent. You can try again.' : reason;
        return;
      }
      txId = error.txId || txId;
    }
    state.pending = true;
    state.asked = null;
    state.message = 'Waiting for game confirmation…';
    redraw();
    const result = await verifyConstructionStep(state, operations, txId);
    state.pending = false;
    if (result.state !== 'confirmed') {
      state.error = result.state === 'refused' ? 'The game did not apply this step. Review the live worksite before trying again.'
        : result.error || 'Nothing was sent. You can try again.';
      return;
    }
    if (BOARD?.player !== state.account) return;
    await refreshConfirmedPlot(state.deedUid);
    if (step.kind === 'complete') {
      state.done = true;
      state.message = state.title + ' is complete.';
    } else {
      state.unstaked = true;
      state.step = null;
      state.message = 'Workers unstaked. Checking the completion cost…';
      redraw();
      state.step = await prepareStep(state, freshRow);
      state.title = state.step.title || state.title;
      state.unstaked = state.step.kind === 'complete';
      state.message = state.unstaked ? 'Worker unstake confirmed. Review the completion payment.' : 'Review the workers still on this plot.';
    }
  } catch (error) {
    state.error = error.message || 'Could not prepare this step.';
  } finally {
    state.busy = false;
    state.asked = null;   // the question is over, whatever the answer: a decline goes back to the review with its reason
    if (!state.pending && !state.done && state.error) state.message = '';
    redraw();
  }
}

export function constructionReviewHtml(state, plotBadge, actions = '') {
  const { step, unstakeNeeded, unstaked, done } = state;
  const roster = step?.kind === 'unstake' && !done
    ? '<ul class="ch-construction-workers">' + step.workers.map(({index, occupant}) =>
      '<li><span>Slot ' + (index + 1) + '</span><strong>' + esc(occupant.name || occupant.asset_ref) + '</strong></li>').join('') + '</ul>' : '';
  const grain = step?.grain != null ? 'Pay ' + num(step.grain) + ' Grain' : 'Review the Grain payment';
  const steps = [];
  if (unstakeNeeded) steps.push({
    title: 'Unstake workers',
    detail: unstaked ? 'Confirmed' : roster,
    status: unstaked ? 'is-confirmed' : state.error ? 'is-blocked' : 'is-next',
  });
  steps.push({
    title: 'Complete construction',
    detail: done ? 'Confirmed' : step?.kind === 'complete' ? esc(grain)
      : step?.kind === 'unstake' ? esc(grain) + ' after the worker unstake confirms' : 'Checking the live terms',
    status: done ? 'is-confirmed' : step?.kind !== 'complete' ? '' : state.error ? 'is-blocked' : 'is-next',
  });
  const resource = step?.resource ?? state.row?.worksite_completion?.to ?? state.row?.pending_change?.to;
  const overview = constructionCardHtml({ row: state.row, label: state.title, resource, plotBadge });
  return '<section class="hm-card ch-completion-review" aria-label="Construction signing review">' + overview
    + '<ol class="ch-building-steps">' + steps.map(({title, detail, status}, index) =>
      '<li class="' + status + '"><span class="ch-building-step-number" aria-hidden="true">' + (index + 1)
      + '</span><div class="ch-building-step-copy"><strong>' + title + '</strong><div>' + detail + '</div></div></li>').join('') + '</ol>'
    + (step?.notices?.length ? renderNotices(step.notices, 'op-state-notice') : '')
    + (state.error || state.message ? '<p class="hm-note" role="status">' + esc(state.error || state.message) + (state.error ? '' : ' ' + walletClockHtml(state.asked)) + '</p>' : '')
    + (actions ? '<div class="ch-construction-controls">' + actions + '</div>' : '') + '</section>';
}
