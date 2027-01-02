import { forgetOrderRun, hasOrderRun, loadMissingOrderFunding, orderPlansHtml, orderRunBusy, orderRunView, pausedOrderCount, readOrderPlans, signableStagedOrders, signStagedOrders, stopOrderRun } from './order-plans.js';
import { nameTheSigner, signingRunHtml } from './signing-run.js';
import { stepScreenStyles } from './step-screen.js';
import { buildingItem, CHANGES_WORDS, changesRunItems, changesRunView, combineItem, lockItem, worksiteItem } from './changes-run.js';
import { addChangesItem, beginChangesRun, dropChangesItem, endChangesRun, failWaitingItem, forgetChangesRun, hasChangesRun, showChangesItem, stepChangesItem } from './changes-run-state.js';
import { readyPlanCombines, preparePlanCombineRun, signPlanCombine } from './combine-chain-sign.js';
import { registerReview } from './shared-confirmer.js';
import { chainReturn, chainPlacementReady, chainStageBackSource } from './combine-chain.js';
import { chainPlans } from './stage-plans.js';
import { plannedReturnChip } from './editor.js';
import { upgradePlansHtml } from './combine-chain-ui.js';
import { armReadyTimer, collectReadyItems } from './ready-feed.js';
import { activeChainPlans, leaveChainUnstake } from './stage-plans.js';
import { bindCountdowns, countdownText } from './countdown.js';
import { COMMIT_ICON } from './button-icons.js';
import { walletAsk, walletClockHtml, walletGateLabelHtml, walletSignLabelHtml, walletReady, walletCanSignTransaction, walletControlsHtml, walletKind, walletName } from './wallet.js';
import { BOARD, NOTICE_CATALOG, catalogNotice, loadBoard, noticeMessage, playerQueryAppend, renderNotices } from './board.js';
import { cooldownReasonFragment, signedPp } from './candidates.js';
import { editorGroups, editorOccupant, renderPreviewSatellite, renderPreviewTile } from './editor.js';
import { esc, formatPlotLabel, humanizeInstant, num } from './format.js';
import { territoryCellHtml } from './icons.js';
import { worksiteTileArtPath } from './art.js';
import { workOrderIconHtml } from './harvest-state.js';
import { CERES_BROADCAST_ACTIVE, CERES_PREVIEWS, FINISH_TRANSACTION_FIRST, changesTransactionReceipt, changesTransactionStatusHtml, confirmOperationBroadcast, operationDetailsHtml, operationSignButtonHtml, renderOperationReview, requestOperationPreview, retryChangesTransactionStatus, serverNoticeHtml } from './operations.js';
import { EXPANDED_DATA_LOADED, EXPAND_ERRORS, loadPlotDetail, refreshChangeBadges, updateMountedRow } from './rows.js';
import { applyStageToRow, movesInOneStep, stageForSlot, stageMovePayload } from './staging.js';
import { CERES_PORTFOLIO_KEY, CERES_REMOVAL_PENDING, CERES_STAGE, CERES_STAGED_WORKSITES, applyRemovalImpactToStage, currentRemovalRow, deedHasBothDirectionsStaged, hasStagedWorksiteBuilds, refreshStageImpactForRow, releasePendingStageBroadcasts, removalBoardContext, removalImpact, restoreStagedMove, sameRefSet, setWorksiteBuildBlocked, stageImpactForRow, stageToast, stagedRemovalRefs, unstageWorksiteBuild } from './staging.js';
import { S } from './state.js';
import { holdTooltipsUntilPointerMoves, tipAttrs } from './tooltip.js';
import { clearDroppedPlans, discardPendingStagePlans, dropReasonText, followStoredChanges, mintTransactionRunId, pendingStagePlanCount, persistStagePlans, savedChangeCheckText, stagePlansReady } from './stage-plans.js';
import { boardReadHtml, plannerCounts, plannerDroppedHtml } from './planner.js';
import { buildChangesModel } from './changes-model.js';
import { constructionCardHtml } from './construction-card.js';
import { fetchPickerPage, handleSlotEditorClick } from './picker-actions.js';
import { signStagedWorksiteBuild, prepareStagedWorksiteBuild, readStagedBuildingQuote, signStagedBuilding, buildingBoxCountHtml, currentBuildingBoxCount, refreshBuildingBoxCount } from './worksite.js';
import { alreadyStakedBuildingWorkers, buildingConstructionStarted, buildingPhaseLabel, buildingPrerequisites, buildingStageReady, buildingUnderConstruction, readyBeforeUpgrade, removesBuildingNeed, stagedBuildingPhase, waitsForBuilding } from './building-stage.js';
import { stagedStructureUndoHtml } from './staged-worksite-view.js';
import { buildingCostEntries, buildingDecFundingHtml, buildingDecShortfallMessage, buildingMaterialFundingHtml } from './building-preview.js';
import { constructionModel, constructionRowHtml } from './feed-changes.js';
import { closeConstructionReview, constructionReviewHtml, currentConstructionReview, openConstructionReview, signConstructionStep } from './construction-review.js';
import { prepareSigningBatch } from './broadcast-gate.js';
import { heldText } from './changes-store.js';
import { oldChangesWaiting } from './changes-import.js';
import { loginAccount } from './login-state.js';
import { STAGED_PLOT_LOCKS, clearPlotLockPlans, plotLockSvg, signPlotLockReview, signedPlotLockText } from './plot-lock.js';

// the plot as read fresh, right before deciding whether a staged worksite build
// can be sent -- NEVER the board's own (possibly stale-by-now) row, and never staged data.
// (never draw from cache) applies here too: eligibility for the worksite op is
// decided from this live read, not from what was staged earlier in this same checkout.
async function freshRowForWorksiteSigning(deedUid, { live = false, signal } = {}) {
  try {
    const path = `/api/plots/${encodeURIComponent(deedUid)}${live ? '/expand' : ''}`;
    const resp = await fetch(playerQueryAppend(path), { method: live ? 'POST' : 'GET', cache: 'no-store', signal });
    if (!resp.ok) return null;
    return await resp.json();
  } catch (error) {
    return null;
  }
}

async function freshBuildingRow(deedUid, confirmedPhase, isCurrent) {
  const signal = AbortSignal.timeout(20_000);
  for (const delay of [0, 750, 1500]) {
    if (delay) await new Promise(resolve => setTimeout(resolve, delay));
    if (!isCurrent() || signal.aborted) return null;
    const row = await freshRowForWorksiteSigning(deedUid, { live: true, signal });
    if (!row) continue;
    const evidence = buildingPrerequisites(row, []);
    if (confirmedPhase === 'power' && !evidence.powered) continue;
    if (confirmedPhase === 'foreman' && !evidence.hasForeman) continue;
    return row;
  }
  return null;
}

function reconcileLiveBuildingRow(deedUid, fresh, build) {
  const index = BOARD?.plots.findIndex(plot => plot.deed_uid === deedUid) ?? -1;
  if (index >= 0) BOARD.plots[index] = fresh;
  const moves = CERES_STAGE.filter(move => move.deed_uid === deedUid);
  const applied = alreadyStakedBuildingWorkers(fresh, moves);
  if (applied.length) {
    for (const move of applied) CERES_STAGE.splice(CERES_STAGE.indexOf(move), 1);
    CERES_PREVIEWS.delete(deedUid);
    CERES_PREVIEWS.delete(CERES_PORTFOLIO_KEY);
    build.blockedReason = null;
    build.fundingQuote = null;
    build.fundingChecked = false;
    persistStagePlans();
  }
  const remaining = moves.filter(move => !applied.includes(move));
  const phase = stagedBuildingPhase(fresh, build, remaining);
  applyStageToRow(fresh);
  if (applied.length) updateMountedRow(deedUid);
  return { moves: remaining, phase };
}

export function buildingMoveDeferred(entry, row) {
  const build = CERES_STAGED_WORKSITES.get(entry.deed_uid);
  if (build?.kind !== 'building') return false;
  const plot = row ?? BOARD?.plots.find(item => item.deed_uid === entry.deed_uid);
  return waitsForBuilding(entry, plot, build, CERES_STAGE.filter(move => move.deed_uid === entry.deed_uid));
}

// Signed with the other card changes, not in the building's own steps.
function signedBesideUpgrade(entry) {
  return readyBeforeUpgrade(entry, BOARD?.plots.find(plot => plot.deed_uid === entry.deed_uid), CERES_STAGED_WORKSITES.get(entry.deed_uid),
    CERES_STAGE.filter(move => move.deed_uid === entry.deed_uid));
}

function constructionFundingBlocker(quote) {
  if (quote?.construction_ready !== false) return '';
  const materials = quote.material_funding || [];
  return buildingDecShortfallMessage(quote.dec_funding)
    || (materials.some(item => item.shortfall > 0) ? 'Construction materials are short. See the amounts below.' : '')
    || quote.construction_blockers?.[0] || '';
}

function waitingForForemanQuote(row, moves, quote) {
  if (quote?.requires_foreman !== true || !buildingPrerequisites(row, moves).hasForeman) return false;
  return !buildingDecShortfallMessage(quote.dec_funding)
    && !quote.material_funding?.some(item => item.shortfall > 0)
    && (quote.construction_blockers || []).every(blocker => blocker === 'Stake an eligible Foreman before starting construction.');
}

function buildingPlanState(deedUid, build) {
  const row = BOARD?.plots.find(plot => plot.deed_uid === deedUid);
  const moves = CERES_STAGE.filter(move => move.deed_uid === deedUid);
  const next = stagedBuildingPhase(row, build, moves);
  const checkingPrerequisite = build.awaitingPrerequisite;
  const needsQuote = !build.fundingQuote && !build.fundingError && (next.phase === 'build' || next.phase === 'check');
  const checkingPlot = S.CERES_CHECKOUT_OPEN && !CERES_WORKSITE_SIGNING && (!build.fundingChecked || needsQuote)
    && !build.txId && !build.pendingOperations && !build.confirmed;
  const readyMove = move => {
    const aside = stageSetAside(move);
    return !move.txId && (!aside || aside === 'elsewhere' && !move._unstake_tx);
  };
  return {
    reason: checkingPrerequisite ? 'Waiting for the game to update the plot after the last signature.' : next.reason,
    phase: next.phase,
    move: next.move,
    checkingPlot,
    ready: !checkingPlot && !build.fundingChecking && !checkingPrerequisite && (Boolean(build.pendingOperations && !build.confirmed)
      || next.phase === 'build' && build.fundingChecked && !build.fundingError
        && build.fundingQuote?.construction_ready === true
      || (next.move ? readyMove(next.move) : next.phase === 'staff' && moves.some(readyMove))),
  };
}

let checkingStagedBuildingCosts = false;

async function refreshStagedBuildingCosts(deedUid) {
  const build = CERES_STAGED_WORKSITES.get(deedUid);
  const account = BOARD?.player;
  if (build?.kind !== 'building' || build.fundingChecking || build.txId || build.pendingOperations || build.confirmed) return;
  const isCurrent = () => !CERES_WORKSITE_SIGNING && BOARD?.player === account && CERES_STAGED_WORKSITES.get(deedUid) === build;
  build.fundingChecking = true;
  renderCheckoutSurface();
  try {
    const row = await freshBuildingRow(deedUid, build.awaitingPrerequisite, isCurrent);
    if (!isCurrent()) return;
    if (!row && build.awaitingPrerequisite) return;
    if (!row) throw new Error('Current plot data is unavailable. Reopen Changes to try again.');
    build.awaitingPrerequisite = null;
    build.fundingQuote = null;
    build.fundingError = null;
    build.blockedReason = null;
    const { moves, phase } = reconcileLiveBuildingRow(deedUid, row, build);
    if (phase.phase === 'build' || phase.phase === 'check') {
      const quote = await readStagedBuildingQuote(deedUid, build, {
        retryForeman: buildingPrerequisites(row, moves).hasForeman,
      });
      if (isCurrent()) {
        if (waitingForForemanQuote(row, moves, quote)) build.awaitingPrerequisite = 'foreman';
        else build.fundingQuote = quote;
      }
    }
  } catch (error) {
    if (isCurrent()) build.fundingError = error.message || 'Construction costs are unavailable.';
  } finally {
    build.fundingChecking = false;
    if (isCurrent()) {
      build.fundingChecked = true;
      renderCheckoutSurface();
    }
  }
}

async function checkStagedBuildingCosts() {
  if (checkingStagedBuildingCosts || CERES_WORKSITE_SIGNING) return;
  checkingStagedBuildingCosts = true;
  const account = BOARD?.player;
  try {
    for (const [id, build] of CERES_STAGED_WORKSITES) {
      if (!S.CERES_CHECKOUT_OPEN || BOARD?.player !== account || CERES_WORKSITE_SIGNING) break;
      if (build.kind === 'building' && !build.awaitingPrerequisite && buildingPlanState(id, build).checkingPlot) {
        await refreshStagedBuildingCosts(id);
      }
    }
  } finally {
    checkingStagedBuildingCosts = false;
  }
}

async function advanceStagedBuildings(deedUid, runId) {
  const account = BOARD?.player;
  const failures = [];
  for (const [id, build] of CERES_STAGED_WORKSITES) {
    if (build.kind !== 'building' || (deedUid && id !== deedUid)) continue;
    const label = build.targetLabel || build.target;
    const isCurrent = () => BOARD?.player === account && CERES_STAGED_WORKSITES.get(id) === build;
    let confirmedPhase = build.awaitingPrerequisite;
    let item = null;   // its row on the signing screen
    const itemIndex = [...CERES_STAGED_WORKSITES.keys()].indexOf(id);
    const begin = (phase, moves = []) => { item = addChangesItem(buildingItem(id, build, phase, buildingPhaseLabel(phase, label), moves, itemIndex)); stepChangesItem(item, 'checking'); };
    const show = (phase, message, asked = null) => {
      build.signingPhase = phase;
      build.signingAsked = asked;
      build.signingMessage = message;
      renderCheckoutSurface();
    };
    for (let step = 0; step < 4 && isCurrent(); step += 1) {
      item = null;
      try {
        if (!build.signingMessage) show(null, 'Checking the live plot before signing…');
        const fresh = await freshBuildingRow(id, confirmedPhase, isCurrent);
        if (!isCurrent()) break;
        if (!fresh && confirmedPhase) {
          build.awaitingPrerequisite = confirmedPhase;
          break;
        }
        if (!fresh) throw new Error('Current plot data is unavailable. Reopen Changes to try again.');
        build.awaitingPrerequisite = null;
        confirmedPhase = null;
        if (build.fundingQuote?.requires_foreman === false && !buildingPrerequisites(fresh, []).hasForeman) {
          build.fundingQuote = null;
        }
        const { moves, phase: livePhase } = reconcileLiveBuildingRow(id, fresh, build);
        let phase = livePhase;
        let quote;
        if (phase.phase === 'check') {
          quote = await readStagedBuildingQuote(id, build);
          if (!isCurrent()) break;
          build.fundingQuote = quote;
          build.fundingChecked = true;
          phase = stagedBuildingPhase(fresh, build, moves);
        }
        const nextLabel = buildingPhaseLabel(phase.phase, label);
        build.blockedReason = null;
        if (phase.phase === 'build' || (build.pendingOperations && !build.confirmed)) {
          if (!build.pendingOperations) {
            quote ??= await readStagedBuildingQuote(id, build, { retryForeman: buildingPrerequisites(fresh, moves).hasForeman });
            if (!isCurrent()) break;
            if (waitingForForemanQuote(fresh, moves, quote)) {
              build.awaitingPrerequisite = 'foreman';
              build.fundingQuote = null;
              break;
            }
            // Short of resources: it stays staged with its reason and holds back nothing else.
            if (!deedUid && constructionFundingBlocker(quote)) {
              stepChangesItem(`building:${id}:build`, 'waiting', constructionFundingBlocker(quote));
              build.fundingQuote = quote;
              build.fundingChecked = true;
              break;
            }
          }
          if (quote) build.fundingQuote = quote;
          begin('build');
          show('build', build.pendingOperations ? 'Checking the construction signature with the game…' : `Preparing to build ${label}…`);
          const save = () => { build.attemptUpdatedAt = new Date().toISOString(); persistStagePlans(); };
          const built = await signStagedBuilding(fresh, build, save, runId(), (message, asked) => {
            stepChangesItem(item, asked ? 'wallet' : 'sent', '', { operations: build.pendingOperations || [], ...(build.txId ? { txId: build.txId } : {}) });
            show('build', message, asked);
          }, { quote, retryForeman: buildingPrerequisites(fresh, moves).hasForeman });
          stepChangesItem(item, built === 'confirmed' ? 'confirmed' : 'unknown', built === 'confirmed' ? '' : 'Signed. The game has not confirmed it yet.', build.txId ? { txId: build.txId } : {});
          if (built !== 'confirmed') break;
          show(null, 'Construction confirmed. Checking which worker slots are unlocked…');
          continue;
        }
        if (phase.phase === 'wait') break;
        const eligible = phase.move ? [phase.move] : moves;
        const ready = eligible.filter(move => !move.txId && !stageSetAside(move));
        if (!ready.length) {
          if (phase.phase === 'staff' && !moves.length) {
            CERES_STAGED_WORKSITES.delete(id);
            persistStagePlans();
          }
          break;
        }
        begin(phase.phase, ready);
        show(phase.phase, `Preparing signature · ${nextLabel}`);
        await requestOperationPreview(fresh);
        const review = CERES_PREVIEWS.get(id);
        if (!review?.payload?.chunks?.length) throw new Error(review?.error || `Could not prepare the next signature: ${nextLabel}.`);
        await confirmOperationBroadcast(fresh, { runId: runId(), runKind: 'plan',
          onProgress: state => {
            stepChangesItem(item, state === 'wallet' ? 'wallet' : 'sent', '', { operations: (CERES_PREVIEWS.get(id)?.payload?.chunks || []).flatMap(chunk => chunk.operations || []) });
            if (state === 'wallet') show(phase.phase, `${walletAsk().title} · ${nextLabel}`, Date.now());
            else show(phase.phase, `Waiting for game confirmation · ${nextLabel}`);
          } });
        if (BOARD?.player !== account) break;
        const remaining = ready.filter(move => CERES_STAGE.some(current => current.deed_uid === id
          && current.group_id === move.group_id && current.slot_index === move.slot_index
          && current.asset_ref === move.asset_ref && current.action === move.action));
        if (remaining.length) {
          const refusal = remaining.find(move => move.refused_at);
          if (refusal) throw new Error(refusal.refusal_reason || `The game refused this step: ${nextLabel}.`);
          const pending = remaining.some(move => move.txId) || CERES_PREVIEWS.get(id)?.broadcastPending;
          if (!pending) throw new Error(`The signature for this step did not finish: ${nextLabel}.`);
          stepChangesItem(item, 'unknown', 'Signed. The game has not confirmed it yet.', { txId: remaining.find(move => move.txId)?.txId || null });
          break;
        }
        stepChangesItem(item, 'confirmed');
        if (phase.phase === 'power' || phase.phase === 'foreman') {
          confirmedPhase = phase.phase;
          build.fundingQuote = null;
          build.fundingChecked = false;
        }
        show(phase.phase, `Confirmed · ${nextLabel}. Checking the next step…`);
      } catch (error) {
        build.blockedReason = error.message || String(error);
        // Sent and still open: an error after that says nothing about the transaction.
        if (item) stepChangesItem(item, build.pendingOperations && !build.confirmed ? 'unknown' : 'failed', build.blockedReason);
        else failWaitingItem(`building:${id}:`, build.blockedReason);
        failures.push(build.blockedReason);
        break;
      }
    }
    build.signingPhase = null;
    build.signingMessage = null;
    if (BOARD?.player === account) updateMountedRow(id);
    renderCheckoutSurface();
  }
  return failures;
}

// first clears are included in the stake preview and one Keychain transaction.
// Land 1.99 also includes existing-worksite changes in the preview; legacy
// existing-worksite changes retain 's fresh-read, post-stake signing path below.
// Gates Undo-all / the Sign button for the FULL orchestration below, not just the card-move
// broadcast (CERES_BROADCAST_ACTIVE already covers that half; this covers the worksite-build
// tail that runs after it, when CERES_BROADCAST_ACTIVE has already dropped back to 0).
export let CERES_WORKSITE_SIGNING = false;
export function duplicateUnsignedStakeRef(entries = CERES_STAGE) {
  const seen = new Set();
  for (const entry of entries) {
    if (entry.action === 'unstake' || entry.txId || !entry.asset_ref) continue;
    const ref = String(entry.asset_ref);
    if (seen.has(ref)) return ref;
    seen.add(ref);
  }
  return null;
}
export function mintCheckoutRunId(now = new Date()) { return mintTransactionRunId(now); }

// `deedUid` scopes the whole run to ONE plot (the worksite window's Sign): only that plot's staged moves are
// signed, then only its build. Without it, the checkout's portfolio Sign runs everything, as before.
export async function confirmCheckoutWithWorksites({ deedUid = null, ordersOnly = false } = {}) {
  if (duplicateUnsignedStakeRef()) return { ok: false, reason: 'The same card or item is staged to more than one plot or slot. Move or undo one change before signing.' };
  if (CERES_WORKSITE_SIGNING) return { ok: false, reason: 'Signing is in progress.' };
  let runId = null;
  const checkoutRunId = () => runId || (runId = mintCheckoutRunId());
  const account = BOARD?.player;
  const stagedOrders = !deedUid && S.CERES_CHECKOUT_OPEN ? readOrderPlans(account).drafts : [];
  CERES_WORKSITE_SIGNING = true;
  let ownRun = null;
  try {
    if (ordersOnly) {
      await signStagedOrders(account, stagedOrders);
      return { ok: true, reason: null };
    }
    const combineRun = deedUid ? { choice: 'without', reviews: [] } : await preparePlanCombineRun();
    for (const review of combineRun.reviews) if (review.build?.operation) {
      review.actionId = (await registerReview(review.build.preview?.account || BOARD?.player,
        [review.build.operation], { actionId: review.actionId || null, reviewKey: `plan-combine:${review.id}` })).actionId;
    }
    if (combineRun.choice === 'cancel') return { ok: false, reason: 'Signing cancelled.' };
    const previewKey = deedUid || CERES_PORTFOLIO_KEY;
    ownRun = !deedUid && S.CERES_CHECKOUT_OPEN ? beginChangesRun(account) : null;
    if (ownRun) listStandaloneSignatures(combineRun, CERES_PREVIEWS.get(previewKey)?.payload?.combined_worksite_deeds);
    const plotRow = deedUid ? BOARD?.plots?.find((plot) => plot.deed_uid === deedUid) : null;
    if (deedUid && !plotRow) return { ok: false, reason: 'This plot is no longer on the current board. Reopen it before signing.' };
    // Signing one plot takes its cards and its worksite together, so a card that has to stay elsewhere holds back the whole plot.
    const held = deedUid && CERES_STAGED_WORKSITES.get(deedUid)?.kind !== 'building'
      && CERES_STAGE.find((entry) => entry.deed_uid === deedUid && !entry.txId && stageSetAside(entry) === 'needed');
    if (held) return { ok: false, reason: `${held._asset_name || held._asset?.name || 'A card'} has to stay on plot ${formatPlotLabel(BOARD?.plots.find((plot) => plot.deed_uid === held._source_deed_uid)?.plot || '')} until the building staged there is signed. Sign or undo that building first.` };
    const signable = checkoutSignableEntries();
    const stagedMoveDeeds = new Set(signable.map((entry) => entry.deed_uid));
    const operationTarget = deedUid ? plotRow : { scope: 'portfolio' };
    let combinedWorksiteDeeds = new Set();
    if ((deedUid ? signable.some((entry) => entry.deed_uid === deedUid) : signable.length) || [...CERES_STAGED_WORKSITES.entries()].some(([id, build]) => build.firstClear && (!deedUid || id === deedUid))) {
      if (!CERES_PREVIEWS.get(previewKey)?.payload) await requestOperationPreview(operationTarget);
      const preview = CERES_PREVIEWS.get(previewKey);
      if (!preview?.payload) {
        const reason = preview?.error || 'Could not build the staged transaction.';
        if (deedUid) setWorksiteBuildBlocked(deedUid, reason);
        return { ok: false, reason };
      }
      combinedWorksiteDeeds = new Set(preview.payload.combined_worksite_deeds || []);
      combinedWorksiteDeeds.forEach(combined => dropChangesItem(`worksite:${combined}`));
      if (preview.payload.chunks?.length) await confirmOperationBroadcast(operationTarget, { runId: checkoutRunId(), runKind: 'plan' });
      if (checkoutSignableEntries().some((entry) => !entry.txId && (!deedUid || entry.deed_uid === deedUid)
          && (CERES_STAGED_WORKSITES.get(entry.deed_uid)?.kind !== 'building' || signedBesideUpgrade(entry)))) return { ok: false, reason: 'The staged asset signatures did not finish. Deed locks were left unsigned.' };
      const unsignedCombined = [...combinedWorksiteDeeds].find((combinedDeedUid) => {
        const current = CERES_STAGED_WORKSITES.get(combinedDeedUid);
        return current && !current.txId;
      });
      if (unsignedCombined) {
        const current = CERES_STAGED_WORKSITES.get(unsignedCombined);
        const reason = current?.blockedReason || `${walletName(BOARD?.player)} did not accept the staged transaction.`;
        setWorksiteBuildBlocked(unsignedCombined, reason);
        return { ok: false, reason };
      }
    }
    if (combineRun.choice === 'all') {
      for (const review of combineRun.reviews) {
        stepChangesItem(`combine:${review.id}`, 'checking');
        await signPlanCombine(review);
      }
    }
    const deedUids = deedUid ? [deedUid] : [...CERES_STAGED_WORKSITES.keys()];
    const failures = await advanceStagedBuildings(deedUid, checkoutRunId);
    const worksitePlans = [];
    for (const currentDeedUid of deedUids) {
      if (!CERES_STAGED_WORKSITES.has(currentDeedUid)) continue;
      if (combinedWorksiteDeeds.has(currentDeedUid)) continue;
      const build = CERES_STAGED_WORKSITES.get(currentDeedUid);
      if (build.kind === 'building' || build.txId || build.parkedReason) continue;
      if (build.firstClear && stagedMoveDeeds.has(currentDeedUid)) {
        const reason = CERES_PREVIEWS.get(previewKey)?.error || 'Power Core, workers, and the first worksite must be signed in one transaction.';
        setWorksiteBuildBlocked(currentDeedUid, reason);
        failures.push(reason);
        continue;
      }
      stepChangesItem(`worksite:${currentDeedUid}`, 'checking');
      const fresh = await freshRowForWorksiteSigning(currentDeedUid);
      if (!fresh) {
        const reason = 'Could not read this plot just now -- try signing again.';
        stepChangesItem(`worksite:${currentDeedUid}`, 'failed', reason);
        setWorksiteBuildBlocked(currentDeedUid, reason);
        failures.push(reason);
        continue;
      }
      const idx = BOARD?.plots?.findIndex((plot) => plot.deed_uid === currentDeedUid) ?? -1;
      if (idx !== -1) BOARD.plots[idx] = fresh;
      updateMountedRow(currentDeedUid);
      if (fresh.swap_eligibility && fresh.swap_eligibility.eligible === false) {
        const reason = fresh.swap_eligibility.notice?.message || fresh.swap_eligibility.reason || 'This plot is still not eligible for a worksite change.';
        stepChangesItem(`worksite:${currentDeedUid}`, 'failed', reason);
        setWorksiteBuildBlocked(currentDeedUid, reason);
        failures.push(reason);
        continue;
      }
      try {
        const plan = await prepareStagedWorksiteBuild(fresh, build.target, build.timeCrystals || 0);
        worksitePlans.push({ currentDeedUid, build, fresh, plan });
        stepChangesItem(`worksite:${currentDeedUid}`, 'waiting', '', { operations: plan.chunk.operations });
      } catch (error) {
        setWorksiteBuildBlocked(currentDeedUid, error.message);
        stepChangesItem(`worksite:${currentDeedUid}`, 'failed', error.message);
        failures.push(error.message);
      }
    }
    for (const { currentDeedUid, build, fresh, plan } of worksitePlans) {
      build.pendingAccount = plan.account;
      build.pendingOperations = plan.chunk.operations;
      const result = await signStagedWorksiteBuild(fresh, build.target, build.timeCrystals || 0, plan);
      if (result.ok) {
        await unstageWorksiteBuild(currentDeedUid);
      } else {
        const reason = result.reason || 'Could not sign the worksite build.';
        if (!result.open) {
          stepChangesItem(`worksite:${currentDeedUid}`, 'failed', reason);
          delete build.pendingOperations;   // not signed: it can be edited again, and follows the other device again
          delete build.pendingAccount;
        }
        setWorksiteBuildBlocked(currentDeedUid, reason);
        if (!result.open) followStoredChanges();
        failures.push(reason);
        break;
      }
    }
    if (!failures.length) {
      for (const [lockUid, lock] of STAGED_PLOT_LOCKS) {
        if ((deedUid && lockUid !== deedUid) || lock.txId || lock.blockedReason) continue;
        stepChangesItem(`lock:${lockUid}`, 'checking');
        const fresh = await freshRowForWorksiteSigning(lockUid);
        if (!fresh) { failures.push('The live deed state could not be checked.'); stepChangesItem(`lock:${lockUid}`, 'failed', failures.at(-1)); break; }
        try {
          await signPlotLockReview(fresh);
          updateMountedRow(lockUid);
        } catch (error) {
          failures.push(error instanceof Error ? error.message : String(error));
          stepChangesItem(`lock:${lockUid}`, error?.inclusionUnobserved || error?.ambiguousBroadcast ? 'unknown' : 'failed', failures.at(-1), error?.txId ? { txId: error.txId } : {});
          break;
        }
      }
    }
    if (!failures.length && BOARD?.player === account && S.CERES_CHECKOUT_OPEN && stagedOrders.length) {
      endChangesRun(ownRun);
      await signStagedOrders(account, stagedOrders, { before: changesRunItems });
    }
    return failures.length ? { ok: false, reason: failures.join(' ') } : { ok: true, reason: null };
  } catch (error) {
    const reason = error instanceof Error ? error.message : String(error);
    if (deedUid) setWorksiteBuildBlocked(deedUid, reason);
    return { ok: false, reason };
  } finally {
    CERES_WORKSITE_SIGNING = false;
    endChangesRun(ownRun);
    renderCheckoutSurface();
  }
}

// Everything that is signed beside the card transactions, listed before the first signature.
function listStandaloneSignatures(combineRun, combined = []) {
  if (combineRun.choice === 'all') combineRun.reviews.forEach((review, index) => addChangesItem(combineItem(review, index)));
  [...CERES_STAGED_WORKSITES].forEach(([id, build], index) => {
    if (build.kind === 'building') {
      const { ready, phase, move } = buildingPlanState(id, build);
      if (ready && !(move && signedBesideUpgrade(move))) addChangesItem(buildingItem(id, build, phase, buildingPhaseLabel(phase, build.targetLabel || build.target), move ? [move] : CERES_STAGE.filter(entry => entry.deed_uid === id), index));
    } else if (!build.firstClear && !build.txId && !build.parkedReason && !(combined || []).includes(id)) addChangesItem(worksiteItem(id, build, index));
  });
  [...STAGED_PLOT_LOCKS].forEach(([id, lock], index) => { if (!lock.txId && !lock.blockedReason) addChangesItem(lockItem(id, lock, index)); });
}

function buildingSigningStepsHtml(plot, build, moves, state, checking) {
  const evidence = buildingPrerequisites(plot, moves);
  const completed = buildingStageReady(plot, build);
  const constructionStarted = completed || buildingConstructionStarted(plot, build);
  const pendingWorkers = moves.filter(move => move.group_id === 'worker' && move !== state.move && !signedBesideUpgrade(move));
  const slots = Number(plot?.capacity?.powered_slots ?? plot?.capacity?.max_workers_allowed);
  const workersReady = pendingWorkers.filter(move => move.slot_index < slots && !move.txId && !stageSetAside(move)).length;
  const rows = [
    ['power', 'Power Core', evidence.powered ? 'Power active on plot' : state.phase === 'power' ? 'Stake Power Core' : 'Waiting for power', evidence.powered],
    ['foreman', 'Foreman', evidence.hasForeman ? `${evidence.foreman?.name || 'Foreman'} staked on plot`
      : state.move?.group_id === 'worker' ? `Stake ${state.move._asset?.name || 'Foreman'}` : 'Waiting for an eligible Foreman', evidence.hasForeman],
    ['build', 'Build', completed ? 'Building complete' : constructionStarted ? 'Confirmed · waiting for slots'
      : build.pendingOperations ? 'Checking submitted signature' : checking ? 'Checking live costs' : `Build ${build.targetLabel || build.target}`, constructionStarted],
    ['staff', 'Remaining workers', completed && workersReady ? `Stake ${workersReady} in unlocked slots`
      : `${pendingWorkers.length} staged · waiting for slots`, false],
  ].filter(([phase]) => {
    if (phase === 'power' || phase === 'foreman') return Number(build.level) <= 1;
    return phase !== 'staff' || pendingWorkers.length > 0;
  });
  if (rows.length < 2) return '';
  const constructing = constructionStarted && !completed;
  const confirmingBuild = Boolean(build.pendingOperations && !build.confirmed);
  const submittedMove = state.move?.txId || (state.phase === 'staff' && pendingWorkers.some(move => move.txId));
  const activePhase = build.signingPhase || build.awaitingPrerequisite
    || (confirmingBuild || constructing ? 'build' : submittedMove ? state.phase : null);
  const currentPhase = activePhase || state.phase;
  return `<ol class="ch-building-steps" aria-label="Building signing steps">${rows.map(([phase, label, detail, done], index) => {
    const running = build.signingPhase === phase;
    const active = activePhase === phase;
    const current = currentPhase === phase;
    const next = current && state.ready && !active && !done;
    const blocked = current && !active
      && !checking && Boolean(build.blockedReason || phase === 'build' && (build.fundingError || constructionFundingBlocker(build.fundingQuote)));
    const [style, status] = active ? ['active', constructing && !running ? 'Building' : 'In progress']
      : done ? ['confirmed', 'Confirmed']
      : blocked ? ['blocked', 'Needs attention']
      : current && checking ? ['waiting', 'Checking']
      : next ? ['next', 'Up next']
      : ['waiting', 'Waiting'];
    const stepDetail = running && build.signingMessage ? build.signingMessage
      : active && (submittedMove || build.awaitingPrerequisite === phase) ? 'Waiting for the game to update the plot' : detail;
    return `<li class="is-${style}" data-ch-key="${phase}"${current ? ' aria-current="step"' : ''}>
      <span class="ch-building-step-number">${index + 1}</span><span class="ch-building-step-copy">
        <b>${label}</b><span class="ch-building-step-status">${status}</span><small title="${esc(stepDetail)}">${esc(stepDetail)}</small></span>
      <span class="spinner spinner-sm" aria-hidden="true"${active ? '' : ' style="visibility:hidden"'}></span></li>`;
  }).join('')}</ol>`;
}

function worksiteBuildHtml(deedUid, build, plot, plotBadge = plotBadgeHtml(plot, deedUid)) {
  if (!build) return '';
  const label = esc(build.targetLabel || build.target);
  const state = build.kind === 'building' ? buildingPlanState(deedUid, build) : null;
  const waitingMove = CERES_PREVIEWS.get(deedUid)?.broadcastPending || state?.move?.txId || (state?.phase === 'staff'
    && CERES_STAGE.some(move => move.deed_uid === deedUid && move.txId));
  const waiting = waitingMove ? 'Signature submitted. Waiting for the game to confirm.'
    : state?.phase === 'staff' && !state.ready ? 'Construction complete. Remaining moves are waiting for an unlocked slot or another staffing requirement.'
    : state?.move && !state.ready && !state.reason ? 'The next move is waiting. See its status below.'
    : state?.reason || build.parkedReason;
  const quote = state?.phase === 'build' && !build.fundingChecking ? build.fundingQuote : null;
  const checking = Boolean(state && (build.fundingChecking || state.checkingPlot || state.phase === 'check' && !build.fundingError));
  const blocker = build.blockedReason || build.fundingError || constructionFundingBlocker(quote);
  const status = build.signingMessage
    ? `<span class="checkout-move-status ch-status is-waiting">${esc(nameTheSigner(build.signingMessage, walletName(BOARD?.player)))} ${walletClockHtml(build.signingAsked)}</span>`
    : checking
    ? '<span class="checkout-move-status ch-status is-waiting">Checking signing steps and costs…</span>'
    : blocker
    ? `<span class="checkout-move-status ch-status is-bad">Blocked: ${esc(blocker)}</span>`
    : waiting
    ? `<span class="checkout-move-status ch-status is-waiting">${esc(waiting)}</span>`
    : state && !state.ready
    ? '<span class="checkout-move-status ch-status is-waiting">Waiting for signing requirements to be verified.</span>'
    : state
    ? `<span class="checkout-move-status ch-status is-ok">Next signature · ${esc(buildingPhaseLabel(state.phase, build.targetLabel || build.target))}</span>`
    : build.firstClear
    ? `<span class="checkout-move-status ch-status is-ok">Signing order: Power Core → workers + Runi → Totem + Title → Build ${label}; empty steps are omitted</span>`
    : `<span class="checkout-move-status ch-status is-ok">Signs staged assets first, then Build ${label}</span>`;
  const undo = CERES_WORKSITE_SIGNING || build.txId || build.pendingOperations || build.confirmed ? '' :
    stagedStructureUndoHtml(deedUid, build.targetLabel || build.target, { checkout: true });
  const boxes = build.construction?.bib;
  const showBoxBalance = boxes && !build.confirmed && !build.pendingOperations;
  if (showBoxBalance) refreshBuildingBoxCount();
  const availableBoxes = quote?.material_funding?.find(cost => cost.symbol === 'BIB')?.available;
  const boxCount = showBoxBalance ? buildingBoxCountHtml(availableBoxes ?? currentBuildingBoxCount()) : '';
  const method = !state ? '' : boxes ? `Building in a Box ×${esc(boxes)} ${boxCount}` : 'Standard construction';
  const target = plot?.building_targets?.find(item => item.name === build.building?.name && item.level === build.level);
  const estimate = boxes ? [{ symbol: 'BIB', required: boxes }]
    : buildingCostEntries(target, plot?.terrain).map(item => ({ symbol: item.symbol, required: item.qty }));
  const funding = quote?.dec_funding;
  const items = quote ? [...(quote.material_funding || [])] : estimate;
  if (funding?.construction_dec > 0) {
    items.unshift({
      symbol: 'DEC', source: 'wallet', required: funding.construction_dec,
      shortfall: Math.min(funding.construction_dec, funding.shortfall),
    });
  }
  const materials = buildingMaterialFundingHtml(items, quote?.construction_blockers, { compact: true });
  const stake = funding?.top_up > 0 ? buildingDecFundingHtml(funding, { includeConstructionCharge: false })
    : !funding && Number(build.level) <= 1 && target?.dec_stake != null ? `<small>Estimated plot stake · ${num(target.dec_stake, 0)} DEC</small>` : '';
  const steps = state ? buildingSigningStepsHtml(plot, build, CERES_STAGE.filter(move => move.deed_uid === deedUid), state, checking) : '';
  const costs = state && !build.confirmed && !build.pendingOperations
    ? `<div class="ch-building-cost-review">${materials}${stake}</div>` : '';
  const isUpgrade = state && plot?.building?.name === build.building?.name && Number(plot?.building?.level) < Number(build.level);
  const action = isUpgrade ? 'Upgrade building' : state ? 'Build structure' : plot?.building || plot?.resource ? 'Switch worksite' : 'Build worksite';
  return constructionCardHtml({
    row: plot, label: build.targetLabel || build.target, building: state ? { ...target, ...build.building } : null,
    resource: state ? null : build.target, action, controls: undo, plotBadge, checkoutKey: 'worksite-build',
    status: (method ? `<span class="ch-construction-method">${method}</span>` : '') + status,
    detail: steps + costs,
  });
}

export function checkoutBlockedInFlightEntries() {
  return CERES_STAGE.filter((entry) => entry.txId && (entry.broadcast_at || entry.queued_at))
    .concat([...CERES_STAGED_WORKSITES.values()].filter((entry) => entry.txId && (entry.broadcast_at || entry.queued_at)));
}

// (maintainer: "a red staged change currently blocks signing valid staged changes next to it ... they could remain
// there with the infos we show now but being exempt from the signing and allow signing all valid (green and orange).
// Say so clearly"; orange ruling: "Sign its unstake"). A not-ready move is SET ASIDE, never a veto on the rest
// red (cooldown / Survival) is listed but not signed; orange (staked on another plot) signs only its unstake there.
const moveId = (entry) => `m:${entry?.deed_uid}|${entry?.group_id}|${entry?.slot_index}`;
export function stageSetAside(entry) {
  if (entry?._plan_invalid_reason) return 'invalid';
  if (!entry?.txId && !entry?._synthetic && heldText(moveId(entry))) return 'held';   // another page may be signing it
  if (entry?.refused_at) return 'refused'; // phase 4 (K6): a game refusal is set aside, never a veto
  if (buildingMoveDeferred(entry)) return 'building';
  if (entry?.action === 'unstake') return null;
  if (entry?._asset?.planned || (entry?.chain_id && !chainPlacementReady(chainPlans()[entry.chain_id], BOARD?.generated_at))) return 'blocked'; // verified result and newer capture only.
  if (entry?._source_deed_uid && !entry._unstake_tx && neededByBuildingThere(entry)) return 'needed';
  if (entry?._source_deed_uid && !movesInOneStep(entry.group_id)) return 'elsewhere'; // a worker from another plot: its unstake there first, then its cooldown
  if (entry?._source_deed_uid && entry._unstake_tx) return 'sent'; // Ceres 1.18.0 signed a Runi's removal alone: never a second one while the board still shows it there
  if (entry?.cooldown && entry.cooldown.ready === false) return 'blocked';
  if (entry?.group_id === 'worker' && waitsForPlannedPower(entry)) return 'power';
  return null;
}
// (plan: "Waiting for planned power"): a worker on a plot with no live power source, whose staged Power Core
// or Runi cannot be signed yet, waits with that batch -- staked alone it would produce nothing.
function waitsForPlannedPower(entry) {
  const row = BOARD?.plots.find((plot) => plot.deed_uid === entry.deed_uid);
  if (!row) return false;
  const facts = row.staking_facts || row;
  if (facts.is_energized === true || facts.is_power_core_staked === true || facts.is_runi_staked === true) return false;
  const power = CERES_STAGE.filter((item) => item.deed_uid === entry.deed_uid && !item._synthetic && !item.txId
    && (item.group_id === 'power_core' || item.group_id === 'runi') && item.action !== 'unstake');
  if (!power.length) return false;
  return power.every((item) => item._plan_invalid_reason || item.refused_at || neededByBuildingThere(item) || (item._source_deed_uid && item._unstake_tx) || (item.cooldown && item.cooldown.ready === false));
}

// A card staged from another plot stays there while a building or upgrade staged on that plot still needs it.
function neededByBuildingThere(entry) {
  const build = CERES_STAGED_WORKSITES.get(entry._source_deed_uid);
  const row = BOARD?.plots.find(plot => plot.deed_uid === entry._source_deed_uid);
  if (build?.kind !== 'building' || !row || buildingStageReady(row, build) || buildingConstructionStarted(row, build)) return false;
  return removesBuildingNeed({ group_id: entry.group_id, action: 'unstake', asset_ref: entry.asset_ref, _asset: entry._asset }, row,
    CERES_STAGE.filter(move => move.deed_uid === entry._source_deed_uid));
}

export function checkoutSignableEntries(includeParked = false) {
  const out = [];
  for (const entry of CERES_STAGE) {
    if (!includeParked && entry._worksite_parked_reason) continue;
    const aside = stageSetAside(entry);
    if (!aside && (CERES_STAGED_WORKSITES.get(entry.deed_uid)?.kind !== 'building' || signedBesideUpgrade(entry))) { out.push(entry); continue; }
    if (aside === 'elsewhere' && !entry._unstake_tx) {
      out.push({
        deed_uid: entry._source_deed_uid, group_id: entry.group_id, slot_index: null, action: 'unstake',
        asset_ref: entry.asset_ref, evict_asset_ref: null, delta: null, delta_status: 'not_calculated', delta_reason: 'plot_impact_unknown',
        base: { status: 'not_applicable', value: null, low: null, high: null, reason: 'removal_pricing_pending' },
        _asset_name: entry._asset_name || null, _asset: entry._asset || null, _previous_asset: entry._asset || null, _synthetic: true,
        // Plain data (not a reference): survives the in-flight store, so a confirmation after a reload still records it.
        _restake: { asset_ref: entry.asset_ref, name: entry._asset_name || null, target_deed_uid: entry.deed_uid, group_id: entry.group_id, slot_index: entry.slot_index, source_deed_uid: entry._source_deed_uid },
      });
    }
  }
  return out;
}

// the plot as a badge in its territory colour, like the Plot column.
// shared with the worker picker's "On land" cell; `{ static: true }` renders the
// same badge as a non-navigating span (the picker is a modal, so no board jump from inside it).
export function plotBadgeHtml(row, deedUid, { static: isStatic = false } = {}) {
  const { cls } = territoryCellHtml(row?.territory, deedUid);
  const label = checkoutPlotLabel(row, deedUid);
  if (isStatic) return `<span class="ch-plot-badge ${cls}" style="cursor:default">${esc(label)}</span>`;
  return `<button type="button" class="ch-plot-jump ch-plot-badge ceres-region-plaque ${cls}" data-control-kind="region-plaque" data-checkout-action="go" data-deed-uid="${esc(deedUid)}" aria-label="Show plot ${esc(label)} on the board">${esc(label)}</button>`;
}

function checkoutPlotLabel(row, deedUid) {
  return formatPlotLabel(row?.plot || deedUid);
}

function checkoutEntryName(entry, row) {
  if (entry._asset_name) return entry._asset_name;
  const group = row ? editorGroups(row).find((item) => item.id === entry.group_id) : null;
  return group?.slots[entry.slot_index]?.name || entry.asset_ref || 'Unknown asset';
}

function checkoutEntryAsset(entry, row) {
  if (entry._asset) return entry._asset;
  if (entry.action === 'unstake' && entry._previous_asset) return entry._previous_asset;
  const group = row ? editorGroups(row).find((item) => item.id === entry.group_id) : null;
  return group?.slots[entry.slot_index] || null;
}

// Gate document #121: never show an internal reason code; one plain sentence per code.
const STAGE_REASON_TEXT = {
  'stage impact unavailable': 'The server could not price this staged change yet.',
  'plot impact unavailable': 'The server could not price the effect on this plot yet.',
};

// Total PP green when it rises, red when it falls.
function ppClass(value) { return Number.isFinite(value) ? (value > 0 ? ' is-up' : value < 0 ? ' is-down' : '') : ''; }

function stageDeltaText(value, reason = 'stage impact unavailable') {
  return Number.isFinite(value) ? signedPp(value) : 'not calculated';
}

function stageDeltaTip(value, reason = 'stage impact unavailable') {
  if (Number.isFinite(value)) return '';
  const plain = STAGE_REASON_TEXT[String(reason || '').replaceAll('_', ' ')] || 'The server returned no Total PP for this move, so it is not counted.';
  return tipAttrs({ title: 'Total PP not calculated', body: plain, peer: 'checkout_metrics' });
}

function checkoutGroups(model, plotsById) {
  const groups = new Map();
  const planIds = new Set(activeChainPlans().map(([id]) => id));
  model.groups.forEach((allItems, deedUid) => {
    // an upgrade plan's planned card is shown in the plan card, beside its steps -- not again in its plot's list.
    const items = allItems.filter(({ entry }) => !(entry.action !== 'unstake' && entry._asset?.planned && planIds.has(entry.chain_id)));
    if (!items.length) return;
    const row = plotsById.get(deedUid);
    const impact = stageImpactForRow(deedUid);
    const delta = items.every(({ entry }) => entry.action !== 'unstake' && entry._asset?.planned) ? 0
      : impact?.status === 'point' && Number.isFinite(impact.harvest_pp_delta) ? impact.harvest_pp_delta : null;
    groups.set(deedUid, { row, deedUid, impact, delta, items: items.map((item) => ({ ...item, name: checkoutEntryName(item.entry, row) })), worksiteBuild: null, hasUndone: false });
  });
  for (const [deedUid, build] of CERES_STAGED_WORKSITES) {
    if (!groups.has(deedUid)) groups.set(deedUid, { row: plotsById.get(deedUid), deedUid, impact: null, delta: null, items: [], worksiteBuild: build, hasUndone: false });
    else groups.get(deedUid).worksiteBuild = build;
  }
  for (const item of model.constructions?.items || []) {
    if (!groups.has(item.deedUid)) groups.set(item.deedUid, { row: plotsById.get(item.deedUid), deedUid: item.deedUid, impact: null, delta: null, items: [], worksiteBuild: null, hasUndone: false });
    groups.get(item.deedUid).construction = item;
  }
  for (const [deedUid, lock] of STAGED_PLOT_LOCKS) {
    if (!groups.has(deedUid)) groups.set(deedUid, { row: plotsById.get(deedUid), deedUid, impact: null, delta: null, items: [], worksiteBuild: null, hasUndone: false });
    groups.get(deedUid).plotLock = lock;
  }
  // An undone tile is useful only while another change keeps its plot in the modal.
  for (const [key, undone] of [...CH_UNDONE]) {
    if (CERES_STAGE.some((entry) => undoneKey(entry.deed_uid, entry.group_id, entry.slot_index) === key)) { CH_UNDONE.delete(key); continue; }
    const group = groups.get(undone.deed_uid);
    if (!group) { CH_UNDONE.delete(key); continue; }
    group.hasUndone = true;
  }
  return groups;
}

function plotLockPlanHtml(group) {
  const entry = group.plotLock;
  if (!entry) return '';
  const label = entry.action === 'lock' ? 'Lock deed' : 'Unlock deed';
  const detail = entry.action === 'lock' ? 'Unlock delay: 3 days' : '';
  const tip = tipAttrs({ title: label, body: [detail, entry.blockedReason || '', entry.txId || '', entry.txId ? '' : 'Click to undo.'].filter(Boolean).join(' ') });
  const stageClass = entry.blockedReason ? 'is-stage-blocked' : 'is-stage-ready'; // same staged outline as the other change tiles
  // a signed change that was never sent is dismissed from its tile; nothing else has a control.
  const signedAction = entry.notFound ? 'lock-dismiss' : '';
  const signedTip = signedAction ? tipAttrs({ title: signedPlotLockText(entry), body: 'Click to dismiss.' }) : tip;
  return `<span class="slot-tile ch-lock-plan ${stageClass}" ${entry.txId ? (signedAction ? `data-checkout-action="${signedAction}" role="button" tabindex="0" data-deed-uid="${esc(group.deedUid)}"` : 'data-lock-in-flight="true"') : `data-checkout-action="lock-undo" role="button" tabindex="0" data-deed-uid="${esc(group.deedUid)}"`}${entry.txId ? signedTip : tip}><span class="ch-lock-art">${plotLockSvg(entry.action === 'lock')}</span><span class="slot-caption"><strong class="slot-name">${esc(label)}</strong>${entry.action === 'lock' ? '<span>Unlock delay: 3 days</span>' : ''}</span></span>`;
}

// a waiting change counts down live to the time it can be signed (Survival included), then names that time.
function waitUntil(cooldown) {
  const until = cooldown?.ready_at;
  return ['cooling', 'survival_locked'].includes(cooldown?.state) && until && Date.parse(until) > Date.now() ? until : null;
}
function waitTimerHtml(cooldown) {
  const until = waitUntil(cooldown);
  if (!until) return '';
  const when = humanizeInstant(until, { compactDate: true })?.absolute;
  return `can be signed in <span data-countdown-until="${esc(until)}" data-countdown-ended="now">${esc(countdownText(until))}</span>${when ? ` · ${esc(when)}` : ''}${cooldown.state === 'survival_locked' ? ' (dead from Survival; sooner at the season reset)' : ''}`;
}

// one plain status per change -- what happens to it when you sign.
function statusHtml(entry, status, plotsById) {
  if (entry.action !== 'unstake' && entry._asset?.planned) return '<span class="checkout-move-status ch-status is-planned">Planned · after the combine</span>';
  if (status === 'working') return `<span class="checkout-move-status ch-status is-dim">${esc(entry.queued_at && !entry.broadcast_at ? 'Signed — queued for broadcast.' : noticeMessage(catalogNotice('verification_in_flight')))}</span>`;
  // (maintainer): no longer valid = red, the reason, and it leaves the queue when the window closes.
  if (status === 'invalid') return `<span class="checkout-move-status ch-status is-bad">No longer valid — ${esc(dropReasonText(entry._plan_invalid_reason, entry._plan_invalid_detail))}. It is removed from Changes when you close this window.</span>`;
  if (status === 'waiting' && heldText(moveId(entry))) return `<span class="checkout-move-status ch-status is-waiting">${esc(heldText(moveId(entry)))}</span>`;
  if (status === 'waiting' && entry._worksite_parked_reason) return `<span class="checkout-move-status ch-status is-waiting">${esc(entry._worksite_parked_reason)}</span>`;
  if (status === 'refused') return `<span class="checkout-move-status ch-status is-bad">Refused by the game: ${esc(entry.refusal_reason || 'no reason given')}. Undo it, or stage it again to retry.</span>`;
  if (status === 'orange') {
    const source = entry._source_deed_uid;
    const link = `plot ${plotBadgeHtml(plotsById.get(source), source).replace('data-checkout-action="go"', `data-checkout-action="go-source" data-asset-ref="${esc(entry.asset_ref)}"`)}`;
    return `<span class="checkout-move-status ch-status is-warn">${entry._unstake_tx ? `Unstake from ${link} sent` : `Signs the unstake from ${link} now`} · the stake here waits for its 72-hour cooldown</span>`;
  }
  // waiting = its own gold label with the time until it can be signed (the pending clock's colour).
  if (status === 'waiting') return `<span class="checkout-move-status ch-status is-waiting">Waiting · ${stageSetAside(entry) === 'building' ? 'building prerequisites or construction' : stageSetAside(entry) === 'sent' ? 'its removal from the other plot is already signed; load the page again to continue. If it stays like this, undo it and stage it again' : stageSetAside(entry) === 'needed' ? 'the building on its present plot needs it until its construction is signed' : stageSetAside(entry) === 'power' ? 'signable once this plot\'s staged Power Core or Runi is signed' : waitTimerHtml(entry.cooldown) || (entry.cooldown?.state === 'cooling' ? `can be signed after ${esc(cooldownReasonFragment(entry.cooldown).replace(/^cooling until /, ''))}` : esc(cooldownReasonFragment(entry.cooldown)))}</span>`;
  if (entry._source_deed_uid && movesInOneStep(entry.group_id)) {
    return `<span class="checkout-move-status ch-status is-ok">Move from ${plotBadgeHtml(plotsById.get(entry._source_deed_uid), entry._source_deed_uid)} · unstake then stake</span>`;
  }
  return '<span class="checkout-move-status ch-status is-ok">Ready to sign</span>';
}

// (maintainer: "we could easily fit all assets of a plot in there ... Move the stake/unstake below the tiles ...
// This would save us tons of room vertically"): one tile strip per plot -- the Fill modal's row (workers, power
// totem, title). A changed tile pulses in its stage colour with the action and its state under it; an unchanged
// tile stays live but dimmed. Clicking a changed tile undoes it; the plot badge jumps to the plot.
const STRIP_STATE = { included: 'ready', working: 'ready', orange: 'elsewhere', waiting: 'elsewhere', invalid: 'invalid', refused: 'blocked' };  // a waiting tile wears the orange outline, a refused one the red
// An undone change stays dimmed while another change keeps that plot in the modal.
// Remembered only while the modal is open -- an undone change is not a plan.
const CH_UNDONE = new Map();
const undoneKey = (deedUid, groupId, slotIndex) => `${deedUid}|${groupId}|${slotIndex}`;
export function rememberUndone(entry) {
  CH_UNDONE.set(undoneKey(entry.deed_uid, entry.group_id, entry.slot_index), { ...entry });
}
export function forgetUndone() { CH_UNDONE.clear(); }
export async function restoreUndoneChange(deedUid, groupId, slotIndex) {
  const key = undoneKey(deedUid, groupId, slotIndex);
  const entry = CH_UNDONE.get(key);
  if (!entry) return;
  // A06: a detached unstake must not be restored as an ordinary move.
  if (entry.chain_id && entry.action === 'unstake') {
    stageToast('Review the upgrade plan to add this copy again. Its linked unstake cannot be restored here.', true);
    return;
  }
  CH_UNDONE.delete(key);
  const row = BOARD?.plots.find((plot) => plot.deed_uid === deedUid);
  if (!row) return;
  stageForSlot(deedUid, groupId, Number(slotIndex), entry.action, entry.asset_ref, entry.delta, entry.evict_asset_ref || null,
    entry._asset_name || null, entry._source_deed_uid || null, entry.base || null, entry.cooldown || null, entry._asset || null);
  const restored = CERES_STAGE.find((item) => item.deed_uid === deedUid && item.group_id === groupId && String(item.slot_index) === String(slotIndex));
  if (restored && entry._previous_asset) restored._previous_asset = entry._previous_asset;
  if (entry.action === 'unstake') {
    try { applyRemovalImpactToStage(deedUid, await removalImpact(row, stagedRemovalRefs(deedUid))); } catch (error) { /* priced on the next change */ }
  }
  applyStageToRow(row, { force: true });
  updateMountedRow(deedUid);
  persistStagePlans();
  renderCheckoutSurface();
}
function stripOccupant(entry, groupId, row) {
  const asset = checkoutEntryAsset(entry, row);
  if (!asset) return null;
  return asset.image ? asset : editorOccupant(asset, groupId); // a kept item without its icon is rebuilt
}
// the planned card of an upgrade plan, drawn like a Changes strip tile with its two-row box, for the plan card.
export function planPlacementTileHtml(id, plan) {
  const entry = CERES_STAGE.find((item) => item.chain_id === id && item.action !== 'unstake');
  const source = entry ? { deed_uid: entry.deed_uid, slot_index: Number(entry.slot_index) } : chainStageBackSource(plan);
  const row = source && BOARD?.plots?.find((plot) => plot.deed_uid === source.deed_uid);
  const group = row ? editorGroups(row).find((item) => item.id === 'worker') : null;
  if (!group) return '';
  const asset = entry ? stripOccupant(entry, 'worker', row)
    : editorOccupant({ ...plan.card, level: plan.expected?.level, base_pp: plan.expected?.base_pp, planned: true, chain_id: id, asset_ref: `planned:${id}` }, 'worker');
  if (!asset) return '';
  const back = chainReturn(plan, source.deed_uid, source.slot_index);
  const where = `plot ${formatPlotLabel(row.plot)}, slot ${source.slot_index + 1}`;
  const tile = renderPreviewTile(group, asset, { highlight: 'planned', returnMarker: plannedReturnChip(asset, source.deed_uid, source.slot_index), tip: false });
  const ids = `data-deed-uid="${esc(source.deed_uid)}" data-group-id="worker" data-slot-index="${esc(source.slot_index)}"`;
  const tileHtml = entry
    ? `<span class="fp-slot ch-slot" data-checkout-action="strip-undo" role="button" tabindex="0" ${ids}${tipAttrs({ title: asset.name, body: `Staged on ${where}; its stake is signed after the combine. Click to undo.` })}>${tile}</span>`
    : `<span class="fp-slot ch-slot is-in-flight"${tipAttrs({ title: asset.name, body: `Staged on ${where} as soon as its unstake is confirmed.` })}>${tile}</span>`;
  // (to this plot\""): the tile alone; the Place text says where it goes.
  return `<div class="chain-place-tile ch-strip-scroll" style="--ch-n: 1"><div class="fp-tiles slot-grid ch-tiles">${tileHtml}</div></div>`;
}
function stripStateLabel(entry, status) {
  // short first row, state second.
  if (entry.action !== 'unstake' && entry._asset?.planned) return `${chainReturn(chainPlans()[entry.chain_id], entry.deed_uid, entry.slot_index)?.short || 'Planned'} · after combine`;
  if (status === 'invalid') return "Can't stage";
  const action = entry.action === 'unstake' ? 'Unstake' : entry.action === 'replace' ? 'Replace' : 'Stake';
  const state = { working: entry.queued_at && !entry.broadcast_at ? 'queued' : 'sent', refused: 'refused', orange: 'moving', waiting: 'waiting' }[status] || 'ready';
  const back = entry.action !== 'unstake' && entry.chain_id && chainReturn(chainPlans()[entry.chain_id], entry.deed_uid, entry.slot_index);
  return `${back?.short || action} · ${state}`;
}
function statusText(entry, status, plotsById) {
  return statusHtml(entry, status, plotsById).replace(/<[^>]+>/g, '').replace(/\s+/g, ' ').trim();
}
const CHECKOUT_DETAIL_REQUESTED = new WeakSet();
function plotStripHtml(group, plotsById) {
  const row = group.row;
  if (row && !EXPANDED_DATA_LOADED.has(row.deed_uid)) {
    if (!CHECKOUT_DETAIL_REQUESTED.has(row)) {
      CHECKOUT_DETAIL_REQUESTED.add(row);
      queueMicrotask(() => loadPlotDetail(row).finally(() => {
        if (S.CERES_CHECKOUT_OPEN) renderCheckoutSurface();
      }));
    }
    const error = EXPAND_ERRORS.get(row.deed_uid);
    return error
      ? `<p role="status">Plot details unavailable. <button class="ceres-btn ceres-btn--secondary" data-slot-action="retry-detail" data-deed-uid="${esc(row.deed_uid)}">Retry</button></p>`
      // the shared spinner, centred in a slot the size of the strip it becomes, so nothing jumps when it arrives.
      : `<div class="ch-strip-scroll ch-strip-loading" style="--ch-n: ${Math.max(1, group.items.length + (group.plotLock ? 1 : 0))}" role="status" aria-label="Loading plot details"><span class="spinner" aria-hidden="true"></span></div>`;
  }
  const groups = row ? editorGroups(row) : [];
  const byKey = new Map(group.items.map((item) => [`${item.entry.group_id}|${item.entry.group_id === 'worker' ? item.entry.slot_index : 0}`, item]));
  const at = (groupId, index) => {
    const g = groups.find((item) => item.id === groupId) || null;
    const item = byKey.get(`${groupId}|${index}`) || null;
    const undone = !item ? CH_UNDONE.get(undoneKey(group.deedUid, groupId, index)) || null : null;
    const occupant = item ? stripOccupant(item.entry, groupId, row) : undone ? stripOccupant(undone, groupId, row) : (g?.slots[index] || null);
    return { g, item, undone, occupant };
  };
  // (2): an undone tile is dashed and dim; a click brings the change back.
  const wrapUndone = (html, undone) => {
    const ids = `data-deed-uid="${esc(undone.deed_uid)}" data-group-id="${esc(undone.group_id)}" data-slot-index="${esc(undone.slot_index)}"`;
    return `<span class="fp-slot ch-slot is-fp-excluded" data-ch-key="${esc(undoneKey(undone.deed_uid, undone.group_id, undone.slot_index))}" data-checkout-action="restore-undone" role="button" tabindex="0" ${ids}${tipAttrs({ title: undone._asset_name || 'Undone', body: 'Undone. Click to bring this change back.' })}>${html}</span>`;
  };
  const wrap = (html, item) => {
    const { entry, status, name } = item;
    const ids = `data-deed-uid="${esc(entry.deed_uid)}" data-group-id="${esc(entry.group_id)}" data-slot-index="${esc(entry.slot_index)}"`;
    const inFlight = status === 'working';
    const tip = tipAttrs({ title: name, body: `${statusText(entry, status, plotsById)}${inFlight ? '' : ' Click to undo.'}` });
    return `<span class="fp-slot ch-slot${inFlight ? ' is-in-flight' : ''}" data-ch-key="${esc(undoneKey(entry.deed_uid, entry.group_id, entry.slot_index))}" ${inFlight ? '' : 'data-checkout-action="strip-undo" role="button" tabindex="0"'} ${ids}${tip}>${html}</span>`;
  };
  const tileOpts = (item) => (item
    ? { highlight: item.entry.action !== 'unstake' && item.entry._asset?.planned ? 'planned' : STRIP_STATE[item.status] || 'ready', returnMarker: plannedReturnChip(item.entry._asset, item.entry.deed_uid, item.entry.slot_index), tip: false, extraClass: item.entry.action === 'unstake' ? 'is-pending-removal' : '' }
    : { tip: false, extraClass: 'is-ch-unchanged' });
  const tile = (groupId, index, emptyLabel) => {
    const { g, item, undone, occupant } = at(groupId, index);
    if (!g) return '';
    const html = renderPreviewTile(g, occupant, { ...(undone ? { tip: false } : tileOpts(item)), emptyLabel });
    return item ? wrap(html, item) : undone ? wrapUndone(html, undone) : html;
  };
  const cell = (item, undone = null) => {
    if (item) {
      const label = stripStateLabel(item.entry, item.status).replace(/ \(it was in slot \d+\)/, '');
      const labelHtml = item.entry.action === 'unstake' || item.entry.chain_id ? esc(label).replace(' · ', '<br>') : esc(label);
      const unstakeClass = item.entry.action === 'unstake' ? ' class="is-unstake"' : '';
      const until = waitUntil(item.entry.cooldown);
      if (item.status === 'waiting' && until) return `<span class="editor-base-pp-cell is-filled ch-state is-waiting ch-wait-timer"${tipAttrs({ title: label, body: statusText(item.entry, item.status, plotsById) })}><span class="spinner spinner-sm" aria-hidden="true"></span><b data-countdown-until="${esc(until)}" data-countdown-compact data-countdown-ended="now">${esc(countdownText(until, Date.now(), { compact: true }))}</b></span>`;
      return `<span class="editor-base-pp-cell is-filled ch-state is-${item.entry.action !== 'unstake' && item.entry._asset?.planned ? 'planned' : esc(item.status)}"${tipAttrs({ title: label, body: statusText(item.entry, item.status, plotsById) })}><b${unstakeClass}>${labelHtml}</b></span>`;
    }
    return undone
      ? `<span class="editor-base-pp-cell is-filled ch-state is-undone"${tipAttrs({ title: 'Undone', body: 'Click the tile to bring this change back.' })}><b>Undone</b></span>`
      : '<span class="editor-base-pp-cell" aria-hidden="true"></span>';
  };
  const stagedSlots = group.items.filter((item) => item.entry.group_id === 'worker').map((item) => Number(item.entry.slot_index) + 1);
  const undoneWorkerSlots = [...CH_UNDONE.values()].filter((entry) => entry.deed_uid === group.deedUid && entry.group_id === 'worker').map((entry) => Number(entry.slot_index) + 1);
  const changedWorkerSlots = [...new Set([...stagedSlots, ...undoneWorkerSlots])].sort((x, y) => x - y);
  const workerTiles = changedWorkerSlots.map((slot) => tile('worker', slot - 1, 'Empty')).join('');
  const workerCells = changedWorkerSlots.map((slot) => { const w = at('worker', slot - 1); return cell(w.item, w.undone); }).join('');
  // The plot view's own rule (): the Runi is the large tile with the Power Core as its satellite; with no Runi
  // the Power Core takes the large tile.
  const runiAt = at('runi', 0);
  const coreAt = at('power_core', 0);
  const runiLarge = Boolean(runiAt.occupant) || !coreAt.occupant;
  const large = runiLarge ? runiAt : coreAt;
  const sat = runiLarge ? coreAt : runiAt;
  const largeHtml = large.g ? renderPreviewTile(large.g, large.occupant, { ...(large.undone ? { tip: false } : tileOpts(large.item)), emptyLabel: runiLarge ? 'Power slot · Runi' : 'Power slot · Power Core' }) : '';
  const satHtml = sat.g && sat.occupant ? renderPreviewSatellite(sat.g, sat.occupant, { highlight: sat.item ? STRIP_STATE[sat.item.status] || 'ready' : false, tip: false, extraClass: sat.item || sat.undone ? '' : 'is-ch-unchanged' }) : '';
  const wrapAny = (html, slot) => (slot.item ? wrap(html, slot.item) : slot.undone ? wrapUndone(html, slot.undone) : html);
  const powerChanged = Boolean(large.item || large.undone || sat.item || sat.undone);
  const powerTile = powerChanged ? `<section class="slot-power" aria-label="Power slot"><div class="slot-power-stage"><div class="slot-power-large">${wrapAny(largeHtml, large)}</div>${wrapAny(satHtml, sat)}</div></section>` : '';
  const powerSlot = large.item || large.undone ? large : sat;
  const powerCell = cell(powerSlot.item, powerSlot.undone);
  const totemAt = at('totem', 0); const titleAt = at('title', 0);
  const itemTiles = `${powerTile}${totemAt.item || totemAt.undone ? tile('totem', 0, 'No totem') : ''}${titleAt.item || titleAt.undone ? tile('title', 0, 'No title') : ''}${plotLockPlanHtml(group)}`;
  const itemCells = `${powerChanged ? powerCell : ''}${totemAt.item || totemAt.undone ? cell(totemAt.item, totemAt.undone) : ''}${titleAt.item || titleAt.undone ? cell(titleAt.item, titleAt.undone) : ''}`;
  const divider = workerTiles && itemTiles ? '<span class="slot-grid-divider" aria-hidden="true"></span>' : '';
  const cellDivider = workerCells && (itemCells || group.plotLock) ? '<span class="editor-base-pp-divider" aria-hidden="true"></span>' : '';
  const lock = group.plotLock;
  const lockState = lock?.txId ? (lock.notFound ? 'Not sent' : lock.accepted ? 'Accepted · waiting' : 'Signed · confirming')
    : lock?.blockedReason ? 'Blocked' : `${lock?.action === 'lock' ? 'Lock' : 'Unlock'} ready`;
  // "Unlock / ready" on two rows, aligned with "Unstake / ready" (same markup as the unstake cell).
  const lockLabelHtml = lock && !lock.txId && !lock.blockedReason ? esc(lockState).replace(' ready', '<br>ready') : esc(lockState);
  const lockCell = lock ? `<span class="editor-base-pp-cell is-filled ch-state ch-lock-state${lock.notFound ? ' is-refused' : lock.txId ? ' is-working' : lock.blockedReason ? ' is-waiting' : ' is-included'}"${tipAttrs({ title: lockState, body: lock.blockedReason || (lock.txId ? signedPlotLockText(lock) : 'Click the deed tile to undo.') })}><b class="is-unstake">${lockLabelHtml}</b></span>` : '';
  return `<div class="ch-strip-scroll"><div class="fp-tiles slot-grid ch-tiles">${workerTiles}${divider}${itemTiles}</div>`
    + `<div class="fp-badge-row editor-base-pp-row ch-cells" aria-label="Staged changes">${workerCells}${cellDivider}${itemCells}${lockCell}</div></div>`;
}

// (maintainer: "the mobile changes window has a weird vertical scroll for each plot ... the horizontal scroll is somewhat
// suboptimal ... Much can be simplified"): on the phone each plot lists its changes as rows -- picture, what changes
// its state, and an Undo button -- instead of the desktop tile strip with a state box under every tile.
const CH_SLOT_LABEL = { power_core: 'Power Core', runi: 'Runi', totem: 'Totem', title: 'Title' };
export function changeSlotLabel(entry) {
  if (entry.group_id === 'worker') return `Worker slot ${Number(entry.slot_index) + 1}`;
  return CH_SLOT_LABEL[entry.group_id] || String(entry.group_id || '').replace('_', ' ');
}
export function changeThumbHtml(entry, row) {
  let asset = null;
  try { asset = stripOccupant(entry, entry.group_id, row); } catch (error) { asset = null; }
  return asset?.image ? `<img src="${esc(asset.image)}" alt="" loading="lazy" decoding="async">` : '';
}
// rows follow
// the plot's own order -- worker slots 1-5, Runi, then Power Core, Totem, Title; undone rows keep their place.
const CH_GROUP_RANK = { worker: 0, runi: 10, power_core: 20, totem: 30, title: 40 };
function changeRowRank(entry) {
  const base = CH_GROUP_RANK[entry.group_id] ?? 50;
  return entry.group_id === 'worker' ? base + (Number(entry.slot_index) || 0) : base;
}
const CH_ROW_TONE = { included: 'ok', working: 'dim', orange: 'warn', waiting: 'waiting', invalid: 'bad', refused: 'bad' };
function plotListHtml(group, plotsById) {
  const row = group.row;
  const ids = (entry) => `data-deed-uid="${esc(entry.deed_uid)}" data-group-id="${esc(entry.group_id)}" data-slot-index="${esc(entry.slot_index)}"`;
  const ranked = [];
  group.items.forEach(({ entry, status, name }) => {
    const inFlight = status === 'working';
    const undo = inFlight ? '' : `<button type="button" class="ceres-btn ceres-btn--secondary ch-mrow-undo" data-control-density="compact" data-checkout-action="strip-undo" ${ids(entry)} aria-label="Undo ${esc(name)}">Undo</button>`;
    ranked.push({ rank: changeRowRank(entry), html: `<li class="ch-mrow is-${entry.action !== 'unstake' && entry._asset?.planned ? 'planned' : esc(CH_ROW_TONE[status] || 'ok')}" data-ch-key="${esc(undoneKey(entry.deed_uid, entry.group_id, entry.slot_index))}"><span class="ch-mrow-thumb" aria-hidden="true">${changeThumbHtml(entry, row)}</span>`
      + `<span class="ch-mrow-text"><strong>${esc(name)}</strong><span class="ch-mrow-what">${esc(stripStateLabel(entry, status).split(' · ')[0])} · ${esc(changeSlotLabel(entry))}</span>${statusHtml(entry, status, plotsById)}</span>${undo}</li>` });
  });
  for (const [key, undone] of CH_UNDONE) {
    if (!key.startsWith(`${group.deedUid}|`)) continue;
    ranked.push({ rank: changeRowRank(undone), html: `<li class="ch-mrow is-undone"><span class="ch-mrow-thumb" aria-hidden="true">${changeThumbHtml(undone, row)}</span>`
      + `<span class="ch-mrow-text"><strong>${esc(undone._asset_name || 'Change')}</strong><span class="ch-mrow-what">Undone · ${esc(changeSlotLabel(undone))}</span></span>`
      + `<button type="button" class="ceres-btn ceres-btn--secondary ch-mrow-undo" data-control-density="compact" data-checkout-action="restore-undone" ${ids(undone)}>Restore</button></li>` });
  }
  const rows = ranked.sort((a, b) => a.rank - b.rank).map((item) => item.html);
  const lock = group.plotLock;
  if (lock) {
    const label = lock.action === 'lock' ? 'Lock deed' : 'Unlock deed';
    const state = lock.txId ? signedPlotLockText(lock) : lock.blockedReason || (lock.action === 'lock' ? 'Ready to sign · unlock delay: 3 days' : 'Ready to sign');
    const tone = lock.notFound ? 'bad' : lock.txId ? 'dim' : lock.blockedReason ? 'bad' : 'ok';
    // a signed change that was never sent gets Dismiss; nothing else has a control.
    const signedButton = lock.notFound ? 'lock-dismiss' : '';
    const undo = lock.txId
      ? (signedButton ? `<button type="button" class="ceres-btn ceres-btn--secondary ch-mrow-undo" data-control-density="compact" data-checkout-action="${signedButton}" data-deed-uid="${esc(group.deedUid)}">Dismiss</button>` : '')
      : `<button type="button" class="ceres-btn ceres-btn--secondary ch-mrow-undo" data-control-density="compact" data-checkout-action="lock-undo" data-deed-uid="${esc(group.deedUid)}">Undo</button>`;
    rows.push(`<li class="ch-mrow is-${tone}"><span class="ch-mrow-thumb is-icon" aria-hidden="true">${plotLockSvg(lock.action === 'lock')}</span>`
      + `<span class="ch-mrow-text"><strong>${esc(label)}</strong><span class="ch-status is-${tone}">${esc(state)}</span></span>${undo}</li>`);
  }
  return rows.length ? `<ul class="ch-mlist" aria-label="Staged changes">${rows.join('')}</ul>` : '';
}

function invalidPlanRowsHtml(group, plotsById) {
  return group.items.filter((item) => item.status === 'invalid').map(({ entry, status, name }) => {
    const ids = `data-deed-uid="${esc(entry.deed_uid)}" data-group-id="${esc(entry.group_id)}" data-slot-index="${esc(entry.slot_index)}"`;
    return `<div class="ch-worksite-build-row"><span><strong>${esc(name)}</strong> · ${statusHtml(entry, status, plotsById)}</span>`
      + `<button type="button" class="hm-btn is-ghost ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-checkout-action="strip-undo" ${ids}>Undo</button></div>`;
  }).join('');
}

// phase 2: the Changes button says how many intentions there are, or why it shows without any; null hides it.
function changesButtonState(model, extra) {
  const n = activeChainPlans().length + model.intents.length + (model.orderPlanCount || 0) + CERES_STAGED_WORKSITES.size + STAGED_PLOT_LOCKS.size + pendingStagePlanCount();
  if (n) return { count: n, suffix: '' };
  const building = model.constructions?.waiting.length || 0;
  const toReview = (model.constructions?.items.length || 0) - building;
  if (toReview && !extra.dropped) return { count: 0, suffix: `${toReview} to review` };
  if (building && !extra.dropped) return { count: 0, suffix: `${building} building` };
  if (extra.dropped) return { count: 0, suffix: `${extra.dropped} need${extra.dropped === 1 ? 's' : ''} attention` };
  return null; // nothing staged, nothing dropped -> no button
}
function changesDescription(model, extra) {
  const parts = [`${activeChainPlans().length + model.intents.length + (model.orderPlanCount || 0) + CERES_STAGED_WORKSITES.size + STAGED_PLOT_LOCKS.size} staged`];
  if (model.constructions?.items.length) parts.push(`${model.constructions.items.length} worksite construction${model.constructions.items.length === 1 ? '' : 's'}`);
  if (pendingStagePlanCount()) parts.push(pendingStagePlanCount() + ' awaiting validation');
  if (extra.dropped) parts.push(`${extra.dropped} dropped`);
  return `Changes: ${parts.join(', ')}`;
}

// the Changes panel is a modal built from the
// harvest modal's parts, created once and reused; #checkout-panel keeps its id for operations.js.
function changesOverlay() {
  let el = document.getElementById('changes-overlay');
  if (el) return el;
  el = document.createElement('div');
  el.id = 'changes-overlay';
  el.className = 'harvest-overlay';
  el.hidden = true;
  el.innerHTML = '<div class="harvest-panel changes-panel" id="checkout-panel" role="dialog" aria-modal="true" aria-labelledby="checkout-title"></div>';
  el.addEventListener('click', handleSlotEditorClick);
  el.addEventListener('click', (event) => {
    if (event.target.closest('[data-ch-transaction-retry]')) retryChangesTransactionStatus();
    const completion = event.target.closest('[data-construction-review]');
    const step = event.target.closest('[data-construction-step]');
    if (completion) {
      const item = constructionModel().byDeed.get(completion.dataset.constructionReview);
      if (item?.kind !== 'feed' || CERES_WORKSITE_SIGNING || CERES_BROADCAST_ACTIVE) return;
      openConstructionReview(item, freshRowForWorksiteSigning, renderCheckoutSurface);
      el.querySelector('[data-construction-step="back"]')?.focus();
    } else if (step?.dataset.constructionStep === 'back') {
      const id = currentConstructionReview()?.deedUid;
      if (closeConstructionReview()) {
        renderCheckoutSurface();
        [...el.querySelectorAll('[data-construction-review]')]
          .find(button => button.dataset.constructionReview === id)?.focus();
      }
    } else if (step?.dataset.constructionStep === 'sign' && walletReady()) {
      if (!CERES_WORKSITE_SIGNING && !CERES_BROADCAST_ACTIVE) signConstructionStep(freshRowForWorksiteSigning, renderCheckoutSurface);
    } else if (step?.dataset.constructionStep === 'retry') {
      const state = currentConstructionReview();
      if (state) openConstructionReview({ deedUid: state.deedUid, row: state.row, toLabel: state.title },
        freshRowForWorksiteSigning, renderCheckoutSurface);
    }
  });
  el.addEventListener('keydown', (event) => {
    if ((event.key === 'Enter' || event.key === ' ') && event.target.matches('[role="button"][data-checkout-action]')) {
      event.preventDefault();
      event.target.click();
      return;
    }
    if (event.key !== 'Tab') return;
    const focusable = [...el.querySelectorAll('button:not([disabled]), input:not([disabled]), summary, a[href]')];
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });
  document.body.appendChild(el);
  return el;
}

function checkoutNodeKey(node) {
  return node.nodeType === 1 ? node.getAttribute('data-ch-key') : null;
}

function patchCheckoutChildren(parent, nextParent) {
  const keyed = new Map(Array.from(parent.childNodes, node => [checkoutNodeKey(node), node]).filter(([key]) => key !== null));
  let cursor = parent.firstChild;
  for (const next of [...nextParent.childNodes]) {
    const key = checkoutNodeKey(next);
    const current = key !== null ? keyed.get(key)
      : cursor && checkoutNodeKey(cursor) === null ? cursor : null;
    if (!current || current.nodeName !== next.nodeName) {
      parent.insertBefore(next, cursor);
      continue;
    }
    if (current !== cursor) parent.insertBefore(current, cursor);
    cursor = current.nextSibling;
    if (current.isEqualNode(next)) continue;
    if (current.nodeType !== 1) {
      current.nodeValue = next.nodeValue;
      continue;
    }
    for (const attr of Array.from(current.attributes)) {
      if (attr.name === 'open' && current.closest('.sr-exact')) continue;   // opened by the player
      if (!next.hasAttributeNS(attr.namespaceURI, attr.localName)) current.removeAttributeNS(attr.namespaceURI, attr.localName);
    }
    for (const attr of next.attributes) {
      if (current.getAttributeNS(attr.namespaceURI, attr.localName) !== attr.value) current.setAttributeNS(attr.namespaceURI, attr.name, attr.value);
    }
    patchCheckoutChildren(current, next);
  }
  while (cursor) {
    const following = cursor.nextSibling;
    cursor.remove();
    cursor = following;
  }
}

function replaceCheckoutPanelHtml(panel, html) {
  const template = document.createElement('template');
  template.innerHTML = html;
  patchCheckoutChildren(panel, template.content);
}

const CHANGES_ICON = COMMIT_ICON;
const X_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>';

function mobileBoardTier() {
  return document.documentElement.classList?.contains('ceres-lw-le-1279') === true;
}

export function mobileKeychainGuidanceHtml() { return walletControlsHtml(); }

// phase 2 (maintainer ruling "Accept as proposed"): ONE Changes button (#checkout-btn) and ONE panel
// (#checkout-panel) -- every change grouped by its plot, then what needs attention, the cards not planned, the signing
// review, and a fixed footer. Hidden only when there is truly nothing to show.
// a synchronous batch of stage edits (the saved-changes restore) renders the Changes surface ONCE when it
// ends, not once per edit. Only for synchronous work: nothing can paint between the edits anyway.
let CHECKOUT_BATCH_DEPTH = 0;
let CHECKOUT_BATCH_DIRTY = false;
export function batchCheckoutRenders(fn) {
  CHECKOUT_BATCH_DEPTH += 1;
  try {
    return fn();
  } finally {
    CHECKOUT_BATCH_DEPTH -= 1;
    if (!CHECKOUT_BATCH_DEPTH && CHECKOUT_BATCH_DIRTY) { CHECKOUT_BATCH_DIRTY = false; renderCheckoutSurface(); }
  }
}

let constructionRefreshTimer = null;
let constructionRefreshDelay = null;
let constructionRefreshing = false;

function watchConstructionSlots() {
  const account = BOARD?.player;
  const waitingPrerequisites = () => [...CERES_STAGED_WORKSITES]
    .filter(([, build]) => build.kind === 'building' && build.awaitingPrerequisite);
  const waitingForSlots = () => [...CERES_STAGED_WORKSITES].some(([id, build]) => build.kind === 'building'
    && build.confirmed && buildingPlanState(id, build).phase === 'wait');
  const waiting = () => S.CERES_CHECKOUT_OPEN && BOARD?.player === account
    && (waitingPrerequisites().length || waitingForSlots());
  if (!waiting()) {
    clearTimeout(constructionRefreshTimer);
    constructionRefreshTimer = null;
    return;
  }
  const delay = waitingPrerequisites().length ? 5_000 : 120_000;
  if (constructionRefreshing || constructionRefreshTimer && constructionRefreshDelay === delay) return;
  clearTimeout(constructionRefreshTimer);
  constructionRefreshDelay = delay;
  constructionRefreshTimer = setTimeout(async () => {
    constructionRefreshTimer = null;
    if (!waiting()) return;
    if (!document.hidden && !CERES_WORKSITE_SIGNING && !CERES_BROADCAST_ACTIVE) {
      constructionRefreshing = true;
      try {
        const prerequisites = waitingPrerequisites();
        if (prerequisites.length) {
          for (const [id] of prerequisites) {
            if (!waiting() || CERES_WORKSITE_SIGNING) break;
            await refreshStagedBuildingCosts(id);
          }
        } else {
          await loadBoard({ quiet: true });
        }
      }
      catch { /* try again while the plan is still waiting */ }
      finally { constructionRefreshing = false; }
    }
    watchConstructionSlots();
  }, delay);
}

export function renderCheckoutSurface() {
  if (!S.CERES_CHECKOUT_OPEN) stopOrderRun();
  if (CHECKOUT_BATCH_DEPTH) { CHECKOUT_BATCH_DIRTY = true; return; }
  // every render replaces or clears the one local readiness deadline.
  armReadyTimer([]);
  Promise.resolve().then(() => bindCountdowns());
  refreshChangeBadges(); // every stage, undo and refusal passes through here
  persistStagePlans(); // phase 2: the kept plans follow the stage
  const button = document.getElementById('checkout-btn');
  const count = document.getElementById('checkout-count');
  if (!button || !count) return;
  watchConstructionSlots();
  const overlay = changesOverlay();
  const panel = overlay.querySelector('#checkout-panel');
  const mobileButton = document.getElementById('mobile-changes-btn');
  const mobileCount = document.getElementById('mobile-changes-count');
  const label = document.getElementById('checkout-label');
  const suffix = document.getElementById('checkout-waiting');
  if (!stagePlansReady()) {
    // with saved changes the button shows
    // "Changes N" from the first frame and answers a click; the window says it is checking until every change is
    // confirmed against the live board, then lists them. Nothing unconfirmed is ever listed or signed.
    const checking = pendingStagePlanCount() + activeChainPlans().length;
    const checkingLabel = checking ? `Checking ${checking} saved change${checking === 1 ? '' : 's'} against the live board` : 'Checking saved changes against the live board';
    button.hidden = false;
    count.hidden = !checking;
    count.textContent = String(checking);
    if (mobileCount) { mobileCount.hidden = !checking; mobileCount.textContent = String(checking); }
    if (label) { label.textContent = 'Changes'; label.hidden = !checking; }
    if (suffix) { suffix.hidden = true; suffix.textContent = ''; }
    button.classList.toggle('is-icon-only', !checking);
    button.classList.toggle('is-checking', !!checking);
    button.setAttribute('aria-label', checkingLabel);
    const open = S.CERES_CHECKOUT_OPEN;  // a click during the check always opens; the window says it is checking
    button.setAttribute('aria-expanded', String(open));
    if (mobileButton) {
      mobileButton.disabled = !checking;
      mobileButton.setAttribute('aria-disabled', String(!checking));
      mobileButton.setAttribute('aria-expanded', String(open));
      mobileButton.setAttribute('aria-label', checkingLabel);
      mobileButton.classList.toggle('is-active', !!checking);
    }
    if (!open) {
      overlay.hidden = true;
      panel.replaceChildren();
      return;
    }
    replaceCheckoutPanelHtml(panel, changesHeaderHtml('') + `<div class="hm-body"><div class="ch-checking" role="status"><span class="spinner" aria-hidden="true"></span><span>${checkingLabel}…</span></div></div>`);
    overlay.hidden = false;
    return;
  }
  button.classList.remove('is-checking'); // the check is done
  if (button.getAttribute('data-tip')?.startsWith('Checking ')) button.removeAttribute('data-tip');
  if (!CERES_WORKSITE_SIGNING && !pendingStagePlanCount()) {
    const completed = [];
    for (const [id, build] of CERES_STAGED_WORKSITES) {
      if (build.kind !== 'building' || !build.confirmed || CERES_STAGE.some(move => move.deed_uid === id)) continue;
      const plot = BOARD?.plots.find(item => item.deed_uid === id);
      if (!buildingStageReady(plot, build) && !buildingUnderConstruction(plot, build)) continue;
      CERES_STAGED_WORKSITES.delete(id);
      completed.push(id);
    }
    if (completed.length) {
      persistStagePlans();
      completed.forEach(id => updateMountedRow(id)); // drawn with the staged building a moment ago
    }
  }
  const model = buildChangesModel(CERES_STAGE, (entry) => stageSetAside(entry) || (entry._worksite_parked_reason ? "blocked" : null));
  model.constructions = constructionModel();
  const workOrders = readOrderPlans();
  model.orderPlanCount = workOrders.drafts.length + workOrders.goals.length;
  model.counts.waiting += model.constructions.waiting.length;
  const extra = plannerCounts();
  const plotLabels = new Map((BOARD?.plots || []).map((row) => [row.deed_uid, formatPlotLabel(row.plot || row.deed_uid)]));
  const ready = collectReadyItems({ stage: CERES_STAGE, constructions: model.constructions.waiting, plans: activeChainPlans().map(([, plan]) => plan), plotLabels });
  ready.items = ready.items.filter(item => item.kind !== 'stake' || !buildingMoveDeferred(item.entry));
  armReadyTimer(ready.future, () => renderCheckoutSurface());
  const state = changesButtonState(model, extra);
  const finishing = (CERES_WORKSITE_SIGNING || CERES_BROADCAST_ACTIVE)
    && S.CERES_CHECKOUT_OPEN && !overlay.hidden;
  const receipt = changesTransactionReceipt();
  const constructionReview = currentConstructionReview();
  const visible = Boolean(state || receipt || constructionReview || hasOrderRun() || hasChangesRun()) || finishing;
  button.hidden = !visible;
  // (Changes\" from the changes button if there are no changes"): the word shows
  // only with staged changes; otherwise the icon alone, plus a short state text when there is one.
  const hasChanges = activeChainPlans().length > 0 || model.intents.length > 0 || model.orderPlanCount > 0 || hasStagedWorksiteBuilds() || STAGED_PLOT_LOCKS.size > 0 || model.constructions.items.length > 0;
  if (label) { label.textContent = 'Changes'; label.hidden = !hasChanges; }
  // The button is square like Harvest and Work Orders and has no state colour: the bubble alone shows that something is staged.
  // It counts staged changes only; a construction or a dropped plan is named in the tooltip.
  count.hidden = !state?.count;
  count.textContent = String(state?.count || 0);
  if (mobileCount) { mobileCount.hidden = !state?.count; mobileCount.textContent = String(state?.count || 0); }
  if (suffix) { suffix.hidden = !state?.suffix; suffix.textContent = state?.suffix || ''; }
  // a shown count (e.g. saved plans still being checked) needs room beside the icon, so the square icon-only shape
  // applies only when nothing but the icon is shown.
  button.classList.toggle('is-icon-only', !hasChanges && !state?.suffix && !state?.count);
  const description = changesDescription(model, extra);
  button.setAttribute('aria-label', `${description}${ready.items.length ? `, ${ready.items.length} ready now` : ''}`);
  button.removeAttribute('data-tip'); button.removeAttribute('data-tip-body'); button.removeAttribute('data-tip-foot');
  if (!ready.items.length && state?.suffix) button.setAttribute('data-tip-body', state.suffix);
  if (!ready.items.length) button.setAttribute('data-tip', 'Changes'); // the header shows the icon only; the tooltip keeps the word
  if (ready.items.length) {
    button.setAttribute('data-tip', `${ready.items.length} ${ready.items.length === 1 ? 'change is' : 'changes are'} ready`);
    button.setAttribute('data-tip-body', ready.items.slice(0, 3).map((item) => item.label).join('\n'));
    button.setAttribute('data-tip-foot', 'Open Changes to sign them.');
  }
  let readyStatus = document.getElementById('checkout-ready-status');
  if (!readyStatus) {
    readyStatus = document.createElement('span'); readyStatus.id = 'checkout-ready-status';
    readyStatus.className = 'sr-only'; readyStatus.setAttribute('role', 'status'); readyStatus.setAttribute('aria-live', 'polite');
    button.insertAdjacentElement('afterend', readyStatus);
  }
  const previousReadyCount = Number(readyStatus.dataset.readyCount || 0);
  if (ready.items.length > previousReadyCount) readyStatus.textContent = `${ready.items.length} ${ready.items.length === 1 ? 'change is' : 'changes are'} ready`;
  readyStatus.dataset.readyCount = String(ready.items.length);
  const open = S.CERES_CHECKOUT_OPEN && visible;
  button.setAttribute('aria-expanded', String(open));
  if (mobileButton) {
    mobileButton.disabled = !visible;
    mobileButton.setAttribute('aria-disabled', String(!visible));
    mobileButton.setAttribute('aria-expanded', String(open));
    mobileButton.setAttribute('aria-label', `${description}${ready.items.length ? `, ${ready.items.length} ready now` : ''}`);
    mobileButton.classList.toggle('is-active', visible);
  }
  if (!open) {
    if (!visible) { S.CERES_CHECKOUT_OPEN = false; forgetUndone(); }
    if (!overlay.hidden) { forgetUndone(); clearDroppedPlans(); queueMicrotask(dropInvalidChanges); } // the dropped list is read once, then gone
    if (!overlay.hidden && panel.contains(document.activeElement)) (mobileBoardTier() ? mobileButton : button)?.focus();
    if (!overlay.hidden) holdTooltipsUntilPointerMoves();
    if (!overlay.hidden) { forgetOrderRun(); forgetChangesRun(); }   // the result was seen
    overlay.hidden = true;
    panel.replaceChildren();
    return;
  }
  if (constructionReview) {
    stepScreenStyles();
    const openingReview = !panel.querySelector('[data-ch-key="construction-review"]');
    replaceCheckoutPanelHtml(panel, focusedConstructionHtml(constructionReview));
    if (openingReview) panel.querySelector('.hm-body').scrollTop = 0;
    overlay.hidden = false;
    return;
  }
  if (!state && finishing && !hasOrderRun() && !hasChangesRun()) return;
  if (overlay.hidden && !CERES_WORKSITE_SIGNING) {
    for (const build of CERES_STAGED_WORKSITES.values()) {
      if (build.kind !== 'building' || build.fundingChecking || build.pendingOperations || build.confirmed) continue;
      build.fundingChecked = false;
      build.fundingQuote = null;
      build.fundingError = null;
    }
  }
  const previousScroller = panel.querySelector('.hm-body');
  const scrollTop = previousScroller?.scrollTop || 0;
  const viewportTop = previousScroller?.getBoundingClientRect().top;
  const anchor = (finishing || scrollTop > 0) && [...(previousScroller?.children || [])]
    .find(node => node.hasAttribute('data-ch-key') && node.getBoundingClientRect().bottom > viewportTop);
  const anchorTop = anchor ? anchor.getBoundingClientRect().top : null;
  const plotsById = new Map((BOARD?.plots || []).map((plot) => [plot.deed_uid, plot]));
  const focusedKey = document.activeElement?.dataset?.checkoutAction === 'toggle' && panel.contains(document.activeElement) ? '.harvest-x' : null;
  const run = orderRunView() || changesRunView(CERES_WORKSITE_SIGNING ? signableStagedOrders(BOARD?.player).length : 0);
  if (run) {
    replaceCheckoutPanelHtml(panel, `${changesHeaderHtml(run.summary)}<div class="hm-body sr-body">${run.body}</div><footer class="hm-foot sr-foot">${run.foot}</footer>`);
  } else if (!activeChainPlans().length && !model.intents.length && !model.orderPlanCount && !hasStagedWorksiteBuilds() && !STAGED_PLOT_LOCKS.size && !pendingStagePlanCount() && !model.constructions.items.length) {
    forgetUndone();
    const body = plannerDroppedHtml(), old = loginAccount() ? 0 : oldChangesWaiting(BOARD?.player);
    replaceCheckoutPanelHtml(panel, changesHeaderHtml(old ? `${old} staged change${old === 1 ? ' is' : 's are'} waiting in this browser. Log in to see ${old === 1 ? 'it' : 'them'}.` : 'Nothing staged.')
      + `<div class="hm-body">${body}${boardReadHtml()}</div><footer class="hm-foot">${changesTransactionStatusHtml()}<span class="hm-note ch-signing-note" role="status" aria-live="polite"></span></footer>`);
  } else {
    replaceCheckoutPanelHtml(panel, stagedPanelHtml(model, plotsById));
    queueMicrotask(() => loadMissingOrderFunding(BOARD?.player));
  }
  if (overlay.hidden) {
    overlay.hidden = false;
    stepScreenStyles();   // the signing screen, before it is needed
    panel.querySelector('.harvest-x')?.focus();

  }
  else if (focusedKey) panel.querySelector(focusedKey)?.focus();
  if (!checkingStagedBuildingCosts) queueMicrotask(checkStagedBuildingCosts);
  const scroller = panel.querySelector('.hm-body');
  if (scroller && anchor && scroller.contains(anchor)) {
    scroller.scrollTop += anchor.getBoundingClientRect().top - anchorTop;
  } else if (scroller && scroller.scrollTop !== scrollTop) scroller.scrollTop = scrollTop;
}

export function checkoutPreparingSigningDetails(review, onlyStandalone) {
  return !!review?.loading && !review?.payload && !onlyStandalone;
}

function stagedPanelHtml(model, plotsById) {
  const review = CERES_PREVIEWS.get(CERES_PORTFOLIO_KEY);
  const groups = checkoutGroups(model, plotsById);
  const totalDeltas = [...groups.values()].filter((group) => group.items.length).map((group) => group.delta); // undone-only plots do not count
  const totalDelta = totalDeltas.length && totalDeltas.every(Number.isFinite)
    ? totalDeltas.reduce((sum, delta) => sum + delta, 0) : null;
  // Portfolio-level Base-PP-stage total -- summed separately from `totalDelta` (Total
  // harvest-stage) below; the two are rendered side by side, never combined into one figure.
  const c = model.counts;
  const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
  const portfolioNotices = Array.isArray(review?.payload?.notices) && review.payload.notices.length
    ? review.payload.notices
    : (review?.payload?.hazards || []).map((hazard) => ({
      code: hazard.type || 'unknown_notice', kind: hazard.type === 'workers_staged_without_power' ? 'warning' : 'hazard',
      severity: hazard.type === 'workers_staged_without_power' ? 'caution' : 'danger', blocking: hazard.type === 'workers_staged_without_power' ? 'none' : 'confirm',
      message: hazard.message, reason: hazard.message, context: { deed_uid: hazard.deed_uid },
    }));
  const plotNotices = (group) => portfolioNotices.filter((notice) => notice.context?.deed_uid === group.deedUid).map((notice) => {
    const removals = group.items.filter(({ entry }) => entry.action === 'unstake');
    const runi = removals.find(({ entry }) => entry.group_id === 'runi');
    const core = removals.find(({ entry }) => entry.group_id === 'power_core');
    const energized = removals.find(({ entry }) => entry.group_id === 'worker'
      && (entry._previous_asset?.land_abilities || []).some((ability) => (Array.isArray(ability) ? ability[0] : ability) === 'ENERGIZED'));
    const source = notice.code === 'sole_power_source_removed' ? (runi || core) : notice.code === 'energized_source_removed' ? energized : null;
    const sourceName = runi && source === runi ? `Runi${core ? ' (Power Core)' : ''}`
      : source === core && source?.entry._previous_asset?.name === 'Runi' ? 'Runi (Power Core)' : source?.name;
    const named = sourceName && /^This removes/i.test(String(notice.message || ''))
      ? { ...notice, message: `Unstaking ${sourceName} removes${String(notice.message).replace(/^This removes/i, '')}` }
      : notice;
    return named.reason === named.message || source ? { ...named, reason: null } : named;
  });
  // (maintainer: "compact those infos further ... combine all unpowered worker slots together into one message ... it
  // becomes clear that this all happens only AFTER signing"): per plot, one power line and one line for every worker
  // left without power, each saying it follows from signing; plots are named by their normalized label, never a deed id.
  const compactPlotNotices = (group, notices) => {
    const plotName = formatPlotLabel(group.row?.plot || '') || 'this plot';
    const powerLoss = notices.find((notice) => ['sole_power_source_removed', 'energized_source_removed'].includes(notice.code));
    const unpowered = notices.filter((notice) => notice.code === 'worker_unpowered_inactive');
    const out = [];
    notices.forEach((notice) => {
      if (notice.code === 'worker_unpowered_inactive') return;
      if (notice.code === 'workers_staged_without_power' && powerLoss) return; // the power line already says it
      if (notice === powerLoss) {
        const who = String(notice.message || '').match(/^Unstaking (.+?) removes/)?.[1];
        const lead = who ? `After signing, unstaking ${who}` : 'After signing, this change';
        out.push({ ...notice, reason: null, message: notice.code === 'sole_power_source_removed'
          ? `${lead} leaves ${plotName} without power: every worker stops producing until the plot has a Power Core, Runi or Energized worker again.`
          : `${lead} removes ${plotName}'s Energized power: any slot no longer powered stops producing until a Power Core or another Energized worker is staked.` });
        return;
      }
      if (notice.code === 'workers_staged_without_power') {
        out.push({ ...notice, reason: null, message: `After signing, ${plotName} has workers but no worker-slot power. A Power Core or Energized worker powers all five slots; a Runi powers four.` });
        return;
      }
      out.push(notice);
    });
    if (unpowered.length) {
      const names = unpowered.map((notice) => {
        const label = String(notice.context?.worker || 'A worker').replace(/ to plot \S+/, '').replace(/ (in )?slot \d+$/, '');
        return notice.context?.slot ? `${label} (slot ${notice.context.slot})` : label;
      });
      const several = names.length > 1;
      const list = several ? `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}` : names[0];
      out.push({ ...unpowered[0], reason: null, message: `After signing, ${list} ${several ? 'sit in unpowered slots and produce' : 'sits in an unpowered slot and produces'} nothing until the plot has power again. ${several ? 'They stay' : 'It stays'} staked.` });
    }
    return out;
  };
  const groupHtml = [...groups.values()].map((group) => {
    const plotDelta = stageDeltaText(group.delta, group.impact?.reason);
    const plotDeltaTip = stageDeltaTip(group.delta, group.impact?.reason);
    // no "provisional" word -- a plot with moves in AND out says so in the Total's tooltip instead.
    const bothWays = deedHasBothDirectionsStaged(group.deedUid);
    const plotTotalTip = plotDeltaTip || (bothWays ? tipAttrs({ title: 'Estimate', body: 'Cards move in and out of this plot at once; the exact figure comes when the batch is priced for signing.', peer: 'checkout_metrics' }) : '');
    const changeCount = group.items.length + (group.worksiteBuild ? 1 : 0) + (group.plotLock ? 1 : 0) + (group.construction ? 1 : 0);
    const groupSummary = group.items.length
      ? `${plural(changeCount, 'change')} · Total <span class="ch-pp${ppClass(group.delta)}"${plotTotalTip}>${esc(plotDelta)} PP</span>`
      : plural(changeCount, 'change');
    const notices = compactPlotNotices(group, plotNotices(group));
    const plotBadge = plotBadgeHtml(group.row, group.deedUid);
    // One plot, one heading: with card changes beside a building, the plot is named once on top, the building comes first and
    // its workers follow. A building alone keeps the plot in its own box.
    const hasCards = group.items.length || group.hasUndone || group.plotLock;
    const buildingAlone = (group.worksiteBuild || group.construction) && !hasCards;
    const headerBadge = buildingAlone ? '' : `<span class="ch-plot-name">${plotBadge}</span>`;
    const boxBadge = buildingAlone ? plotBadge : '';
    return `<div class="hm-card ch-plot" data-ch-key="${esc(group.deedUid)}"><div class="ch-plot-head">${headerBadge}<p class="hm-dim ch-plot-summary">${groupSummary}</p></div>`
      + worksiteBuildHtml(group.deedUid, group.worksiteBuild, group.row, boxBadge) + constructionRowHtml(group.construction, boxBadge)
      + (hasCards || notices.length ? `<div class="ch-plot-layout">${hasCards ? (mobileBoardTier() ? plotListHtml(group, plotsById) : plotStripHtml(group, plotsById)) : ''}`
      + `<div class="ch-plot-aside">${serverNoticeHtml(notices)}</div></div>` : '')
      + (mobileBoardTier() ? '' : invalidPlanRowsHtml(group, plotsById)) + '</div>';
  }).join('');
  const portfolioDelta = stageDeltaText(totalDelta);
  const portfolioDeltaTip = stageDeltaTip(totalDelta, 'one or more plot stage impacts are unavailable');
  const inFlightOnly = CERES_STAGE.length > 0 && CERES_STAGE.every((entry) => entry?.txId && (entry?.broadcast_at || entry?.queued_at));
  const inFlightWorksite = [...CERES_STAGED_WORKSITES.values()].some((entry) => entry?.txId && (entry?.broadcast_at || entry?.queued_at));
  const nothingToUndo = !CERES_STAGE.length && !CERES_STAGED_WORKSITES.size && !STAGED_PLOT_LOCKS.size && !pendingStagePlanCount(); // construction rows are not undone
  const undoAllDisabled = CERES_BROADCAST_ACTIVE > 0 || inFlightOnly || inFlightWorksite || CERES_WORKSITE_SIGNING || nothingToUndo;
  const undoAllTip = CERES_BROADCAST_ACTIVE > 0 || CERES_WORKSITE_SIGNING
    ? tipAttrs({ title: FINISH_TRANSACTION_FIRST, peer: 'checkout_blockers' })
    : inFlightOnly || inFlightWorksite ? tipAttrs({ title: noticeMessage(catalogNotice('verification_in_flight_refusal')), peer: 'checkout_blockers' }) : '';
  // on the phone it is a
  // compact button in the header; the footer keeps only the wallet and Sign.
  const phoneChanges = mobileBoardTier();
  const undoAllButton = `<button type="button" class="hm-btn is-ghost checkout-undo-all ceres-btn ceres-btn--secondary" data-control-density="${phoneChanges ? 'compact' : 'comfortable'}" data-checkout-action="undo-all"${undoAllDisabled ? ' disabled' : ''}${undoAllTip}>Undo all</button>`;
  const unplacedNoticesHtml = serverNoticeHtml(portfolioNotices.filter((notice) => !groups.has(notice.context?.deed_uid)).map((notice) => notice.reason === notice.message ? { ...notice, reason: null } : notice));
  const signable = checkoutSignableEntries();
  const parkedCandidates = checkoutSignableEntries(true).length > signable.length;
  const readyLocks = [...STAGED_PLOT_LOCKS.values()].filter(entry => !entry.txId && !entry.blockedReason);
  const inFlightEntries = checkoutBlockedInFlightEntries();
  const inFlightNotice = inFlightEntries.length ? noticeMessage(catalogNotice('verification_in_flight_refusal')) : '';
  // a staged worksite build with no card move alongside it is still signable on its
  // own (the checkout's own signing order decides when its op can actually be sent).
  const stagedBuilds = [...CERES_STAGED_WORKSITES].some(([deedUid, build]) =>
    build.kind !== 'building' || buildingPlanState(deedUid, build).ready);
  const readyCombines = readyPlanCombines().length;
  const stagedOrders = readOrderPlans().drafts;
  const orderCount = signableStagedOrders().length, pausedOrders = pausedOrderCount();
  const nothingSignable = !readyCombines && signable.length === 0 && !stagedBuilds && readyLocks.length === 0 && !orderCount;
  const onlyStandalone = signable.length === 0 && !nothingSignable;
  const ordersOnly = orderCount > 0 && (onlyStandalone && !stagedBuilds && !readyLocks.length && !readyCombines
    || signable.length > 0 && !review?.pendingWalletBlock && (review?.error || review?.payload && !review.payload.chunks?.length));
  const lockWalletMissing = readyLocks.length && !walletCanSignTransaction(BOARD?.player);
  const signedLocks = [...STAGED_PLOT_LOCKS.values()].filter(entry => entry.txId).length;
  const savedCheck = savedChangeCheckText();
  const savedChangesReview = savedCheck ? `<div class="hm-card"><p role="status">${esc(savedCheck)}</p></div>` : '';
  const duplicateRef = duplicateUnsignedStakeRef();
  const prepareDisabled = nothingSignable || inFlightEntries.length > 0 || CERES_WORKSITE_SIGNING || orderRunBusy() || !!duplicateRef
    || CERES_BROADCAST_ACTIVE > 0 || review?.broadcasting || review?.broadcastPending; // K6: a refusal is set aside, not a veto
  const retryWaitingPreview = CERES_STAGE.some((entry) => entry._worksite_parked_reason?.startsWith('Waiting for this plot'))
    || [...CERES_STAGED_WORKSITES.values()].some((build) => build.parkedReason?.startsWith('Waiting for worker details'));
  const checkingBuild = nothingSignable && [...CERES_STAGED_WORKSITES].some(([id, build]) =>
    build.kind === 'building' && (build.fundingChecking || buildingPlanState(id, build).checkingPlot));
  const waitingNote = nothingSignable && !checkingBuild && stagedOrders.some(order => !order.submission) ? 'No staged order can be signed now: no free queue slot or not enough resources.'
    : nothingSignable && stagedOrders.length ? 'These orders were sent. Ceres is checking the result.' : checkingBuild ? 'Checking the live plot before signing.'
    : signedLocks ? 'The deed lock signature is awaiting the live deed state.'
    : 'Nothing can be signed yet: every change is waiting, no longer valid, or was refused.';
  // Gate document #125: one line per blocker, never one joined paragraph.
  const prepareBlockers = [duplicateRef ? 'The same card or item is staged twice. Move or undo one change before signing.' : '', nothingSignable ? waitingNote : '', inFlightNotice, CERES_WORKSITE_SIGNING ? 'Signing is in progress.' : orderRunBusy() ? 'Ceres is checking the work orders.' : ''].filter(Boolean);
  const prepareTip = prepareDisabled ? tipAttrs({ title: 'Not ready to sign', ...(prepareBlockers.length ? { items: prepareBlockers.map((effect) => ({ name: '', effect })) } : { body: prepareBlockers.join(' ') }), peer: 'checkout_blockers' }) : '';
  // the preview is prepared automatically
  // whenever the staged batch differs from the one last previewed; the same server gates still apply.
  const stageSig = JSON.stringify({
    moves: checkoutSignableEntries(true).map(stageMovePayload),
    stagedWorksites: [...CERES_STAGED_WORKSITES.entries()].filter(([, build]) => build.kind !== 'building').map(([deedUid, build]) => ({ deed_uid: deedUid, target: build.target, time_crystals: build.timeCrystals || 0 })),
  });
  if ((!prepareDisabled && !onlyStandalone || (retryWaitingPreview || parkedCandidates) && !inFlightEntries.length && !CERES_WORKSITE_SIGNING && !duplicateRef)
      && CERES_BROADCAST_ACTIVE === 0 && !review?.broadcasting && !review?.freshnessCheck
      && checkoutPreviewNeedsRefresh(review, stageSig)) {
    queueMicrotask(() => { if (S.CERES_CHECKOUT_OPEN && (checkoutSignableEntries(true).length || [...CERES_STAGED_WORKSITES.values()].some((build) => build.firstClear || build.parkedReason?.startsWith('Waiting for worker details')))) requestOperationPreview({ scope: 'portfolio' }); });
  }
  const keychainReady = walletReady();
  const mobileKeychainMissing = mobileBoardTier() && !keychainReady;
  // with no card move staged, there is no batch preview to arm the usual Sign
  // button from -- each staged build gets its own preview later, at the moment the
  // checkout's signing order actually reaches it (confirmCheckoutWithWorksites).
  const signButton = prepareDisabled
    ? `<button type="button" class="hm-btn is-primary ceres-btn ceres-btn--primary" data-control-density="comfortable" disabled${prepareTip}>${CHANGES_ICON} ${walletSignLabelHtml()}</button>`
    : onlyStandalone || ordersOnly
    ? `<button type="button" class="hm-btn is-primary ceres-btn ceres-btn--primary" data-control-density="comfortable" data-control-case="commit" data-checkout-action="sign-worksites"${ordersOnly ? ' data-orders-only="true"' : ''}${!keychainReady || (!ordersOnly && lockWalletMissing && !stagedBuilds) ? ' disabled' : ''}>${CHANGES_ICON} ${walletGateLabelHtml(walletSignLabelHtml())}</button>`
    : operationSignButtonHtml({ scope: 'portfolio' }, review, { surface: 'changes', iconHtml: CHANGES_ICON });
  const worksiteValues = [...CERES_STAGED_WORKSITES.values()];
  const worksiteWaiting = worksiteValues.filter((build) => (build.parkedReason || build.blockedReason) && !(build.txId && (build.broadcast_at || build.queued_at))).length;
  const waiting = c.waiting + worksiteWaiting;
  const notSigned = [waiting ? `${plural(waiting, 'change')} waiting` : '', c.invalid ? `${c.invalid} no longer valid` : '', c.refused ? `${c.refused} refused` : ''].filter(Boolean).join(', ');
  const changeCount = activeChainPlans().length + model.intents.length + worksiteValues.length + STAGED_PLOT_LOCKS.size + pendingStagePlanCount() + (model.constructions?.items.length || 0) + model.orderPlanCount;
  const summary = totalDelta !== null ? `Total <span class="ch-pp${ppClass(totalDelta)}"${portfolioDeltaTip}>${esc(portfolioDelta)} PP</span>` : '';
  const chunks = review?.payload?.chunks || [];
  const worksiteSignatures = [...CERES_STAGED_WORKSITES].filter(([id, build]) => build.kind !== 'building'
    ? !build.firstClear && !build.txId && !build.parkedReason && !build.blockedReason
    : (({ ready, move }) => ready && !(move && signedBesideUpgrade(move)))(buildingPlanState(id, build))).length;
  const postingSignatures = chunks.length + worksiteSignatures + readyCombines;
  const signatureCount = postingSignatures + readyLocks.length + orderCount;
  const signatureParts = [postingSignatures ? `${postingSignatures} Posting (${[readyCombines ? 'combines' : '', chunks.length ? 'card changes' : '', worksiteSignatures ? 'worksite builds' : ''].filter(Boolean).join(', ')})` : '', readyLocks.length ? `${readyLocks.length} Active (deed ${readyLocks.length === 1 ? readyLocks[0].action : 'locks/unlocks'})` : ''].filter(Boolean);
  if (orderCount) signatureParts.push(`${orderCount} Active (work orders)`);
  const onlyUpgradePlans = !orderCount && !readyCombines && activeChainPlans().length > 0 && !model.intents.length && !worksiteValues.length && !STAGED_PLOT_LOCKS.size && !model.constructions?.items.length;
  const signingSummary = onlyUpgradePlans ? `${plural(activeChainPlans().length, 'upgrade plan')} · no unstake to sign` : checkoutPreparingSigningDetails(review, onlyStandalone)
    ? `${plural(changeCount, 'change')} · preparing signing details…`
    : `${plural(changeCount, 'change')}${pausedOrders ? ` (${pausedOrders} waiting)` : ''} · ${plural(signatureCount, 'signature')}${signatureParts.length ? `: ${signatureParts.join(', ')}` : ''}`;
  // (1): the reason a disabled Sign is disabled sits next to it, in the footer note.
  const note = onlyUpgradePlans ? 'The upgrade plan has no unstakes left to sign.'
    : mobileKeychainMissing ? 'Log in to sign.'
    : prepareDisabled ? prepareBlockers[0]
    : ordersOnly ? (!keychainReady ? 'Log in to sign.' : 'Work orders are checked and signed in sequence.')
    : onlyStandalone ? (!keychainReady ? 'Log in to sign.' : lockWalletMissing ? 'Deed locks need Hive Keychain (Active key).' : '')
    : review?.loading || !review ? 'Preparing the transaction…'
    : review.pendingWalletBlock ? review.pendingWalletBlock.message
    : review.error ? `Cannot sign yet: ${review.error}`
    : review.payload?.parked_worksites?.length && !chunks.length ? 'The worksite is parked until its workers and power are ready.'
    : !keychainReady ? 'Log in to sign.'
    : readyLocks.length && !walletCanSignTransaction(BOARD?.player) ? 'Deed locks need Hive Keychain (Active key).'
    : notSigned ? `${notSigned}, not in this signature` : '';
  const reviewHtml = prepareDisabled || onlyStandalone ? '' : renderOperationReview({ scope: 'portfolio' }, review, { compact: true, footerSign: true, checkoutSummary: true });
  const lockSigningHtml = readyLocks.length ? (() => {
    const readyLockActions = new Set(readyLocks.map((entry) => entry.action));
    const lockGuidance = readyLockActions.has('lock') && readyLockActions.has('unlock')
      ? 'Deed lock changes need Hive Keychain (Active key).'
      : readyLockActions.has('unlock') ? 'Unlocking needs Hive Keychain (Active key).' : 'Locking needs Hive Keychain (Active key).';
    return `<p class="hm-dim">${walletCanSignTransaction(BOARD?.player) ? 'Keychain shows the exact operation before approval.' : lockGuidance}</p>`;
  })() : '';
  const signingCard = `<div class="hm-card ch-signing" data-ch-key="signing"><h3 class="hm-sec-h">Signing</h3><div class="ch-signing-status" role="status" aria-live="polite"><p class="ch-signing-summary">${esc(signingSummary)}</p>${unplacedNoticesHtml}${reviewHtml}${lockSigningHtml}</div></div>`;
  const focusedSigning = Boolean(review?.broadcasting || CERES_WORKSITE_SIGNING);
  const constructionOnly = nothingSignable && model.constructions?.items.length
    && !model.intents.length && !worksiteValues.length && !STAGED_PLOT_LOCKS.size && !stagedOrders.length;
  const changes = `${upgradePlansHtml()}${groupHtml}${savedChangesReview}${orderPlansHtml(plotsById, plotBadgeHtml)}${plannerDroppedHtml()}${boardReadHtml()}`;
  return changesHeaderHtml(summary, phoneChanges ? undoAllButton : '')
    + `<div class="hm-body">${changes}${!nothingSignable || focusedSigning ? signingCard : ''}</div>`
    // the wallet chooser (mobileKeychainGuidanceHtml -> walletControlsHtml) moves out of
    // its own row above Signing and into the footer, directly left of the Sign button.
    + (constructionOnly ? '' : `<footer class="hm-foot"><div class="ch-footer-status">${focusedSigning ? '' : changesTransactionStatusHtml()}<span class="hm-note ch-signing-note" role="status" aria-live="polite">${esc(nameTheSigner(note, walletName(BOARD?.player)))}</span></div><span class="hm-btns">${phoneChanges ? '' : undoAllButton}<span class="wallet-sign-pair">${mobileKeychainGuidanceHtml(keychainReady)}${signButton}</span></span></footer>`);
}

// A finished construction is signed in one or two transactions: the review asks, and from the approval on it is the shared signing screen.
function constructionRunHtml(state) {
  const { step, unstakeNeeded, unstaked, done } = state, app = walletName(state.account);
  const now = done ? 'confirmed' : state.asked ? 'wallet' : 'sent';
  const place = plotBadgeHtml(state.row, state.deedUid, { static: true });
  const items = [];
  if (unstakeNeeded) items.push({ id: 'unstake', state: unstaked || step?.kind !== 'unstake' ? 'confirmed' : now, icon: '', name: 'Unstake workers', label: 'Before the completion', place, words: CHANGES_WORDS,
    parts: (step?.kind === 'unstake' ? step.workers : []).map(({ index, occupant }) => ({ icon: occupant.image ? `<img src="${esc(occupant.image)}" alt="">` : '', name: occupant.name || occupant.asset_ref, what: `Slot ${index + 1}`, place: '' })) });
  const completing = done || step?.kind === 'complete';
  const target = step?.resource ?? state.row?.worksite_completion?.to;
  const art = worksiteTileArtPath(target, state.row?.terrain);
  items.push({ id: 'complete', state: completing ? now : 'waiting', icon: art ? `<img src="${esc(art)}" alt="">` : '', name: state.title, label: 'Complete construction', place, words: CHANGES_WORDS,
    facts: [['Plot', place]], costs: step?.grain != null ? [{ icon: workOrderIconHtml('GRAIN', ''), amount: num(step.grain), name: 'Grain' }] : [] });
  const at = completing ? items.length - 1 : 0;
  if (step?.operations?.length) items[at].exact = operationDetailsHtml(step.operations);
  const title = { confirmed: `${state.title} is complete`, wallet: `Approve in ${app}`, sent: 'Waiting for the game' }[now];
  return signingRunHtml({ items, at, title, tone: done ? 'good' : 'wait', busy: !done, listLabel: 'Transactions', step: { confirmed: 3, wallet: 1, sent: 2 }[now],
    text: now === 'wallet' ? `Compare this with what ${app} shows.` : '', clock: state.asked ? walletClockHtml(state.asked) : '',
    wallet: state.asked && walletKind(state.account) !== 'keychain' ? walletControlsHtml(state.account, 'order-run', { compactRequest: true }) : '' });
}

function focusedConstructionHtml(state) {
  if (state.asked || state.pending || state.done) {
    return `${changesHeaderHtml('Construction')}<div class="hm-body sr-body" data-ch-key="construction-review">${constructionRunHtml(state)}</div>
      <footer class="hm-foot sr-foot"><span class="hm-note">${state.done ? '' : 'Checking goes on if you close this window.'}</span><span class="hm-btns">${state.done
      ? '<button type="button" class="ceres-btn ceres-btn--primary" data-control-density="comfortable" data-construction-step="back">Done</button>' : ''}</span></footer>`;
  }
  const disabled = state.busy || state.pending;
  const badge = plotBadgeHtml(state.row, state.deedUid).replace('data-checkout-action="go"', 'disabled');
  const actions = disabled || state.done ? ''
    : !state.step ? '<button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-construction-step="retry">Check again</button>'
    : `<span class="wallet-sign-pair">${walletControlsHtml()}<button type="button" class="hm-btn ceres-btn ceres-btn--primary" data-control-density="comfortable" data-control-case="commit"
      aria-label="${state.step.kind === 'unstake' ? 'Confirm worker unstake' : 'Confirm completion'}"
      data-construction-step="sign"${walletReady() ? '' : ' disabled'}>${walletSignLabelHtml()}</button></span>`;
  return `<header class="hm-headr"><h2 id="checkout-title">Review construction</h2><button type="button" class="ceres-btn ceres-btn--secondary"
      data-control-density="comfortable" data-construction-step="back"${disabled ? ' aria-disabled="true"' : ''}>Back to Changes</button></header>
    <div class="hm-body" data-ch-key="construction-review">${constructionReviewHtml(state, badge, actions)}</div>`;
}

function changesHeaderHtml(summary, leadingAction = '') {
  const close = `<button type="button" class="harvest-x ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-control-mode="icon" data-checkout-action="toggle" aria-label="Close">${X_ICON}</button>`;
  return `<header class="hm-headr"><div><h2 id="checkout-title">Changes</h2>${summary ? `<p>${summary}</p>` : ''}</div>
    ${leadingAction ? `<div class="ch-head-actions">${leadingAction}${close}</div>` : close}</header>`;
}

export function checkoutPreviewNeedsRefresh(review, stageSignature) {
  return !review || (!review.loading && review.requestedStageSignature !== stageSignature);
}

export async function undoAllCheckoutStage() {
  const worksiteCount = CERES_STAGED_WORKSITES.size + pendingStagePlanCount(); // counted into the confirmation and cleared with the rest
  const unsignedLocks = [...STAGED_PLOT_LOCKS.values()].filter(entry => !entry.txId);
  const inFlightWorksite = [...CERES_STAGED_WORKSITES.values()].some((entry) => entry?.txId && (entry?.broadcast_at || entry?.queued_at));
  if ((!CERES_STAGE.length && !worksiteCount && !unsignedLocks.length) || CERES_BROADCAST_ACTIVE > 0 || CERES_WORKSITE_SIGNING || inFlightWorksite) return false;
  const entries = CERES_STAGE.filter((entry) => !(entry?.txId && (entry?.broadcast_at || entry?.queued_at)));
  if (!entries.length && !worksiteCount && !unsignedLocks.length) {
    stageToast(noticeMessage(catalogNotice('verification_in_flight_refusal')), true);
    return false;
  }
  const count = entries.length + worksiteCount + unsignedLocks.length;
  if (!confirm(`Discard all ${count} staged moves? This will undo every change in this checkout. They are also removed from your saved plan.`)) return false;
  if (!await releasePendingStageBroadcasts()) {
    stageToast('An earlier signature is still being checked. Nothing was undone. Try again after that check finishes.', true);
    return false;
  }
  if (!discardPendingStagePlans()) return false;
  const worksiteDeeds = [...CERES_STAGED_WORKSITES.keys()];
  CERES_STAGED_WORKSITES.clear();
  clearPlotLockPlans();
  // Speed review #12: every Changes-panel redraw the restore asks for while it runs is drawn once, at the end.
  batchCheckoutRenders(() => {
    // LOCAL INVARIANT: every optimistic slot mutation is reversed through the single-entry restore path before stage state is cleared.
    for (let index = entries.length - 1; index >= 0; index -= 1) restoreStagedMove(entries[index]);
    entries.forEach((entry) => {
      leaveChainUnstake(entry);
      const stageIndex = CERES_STAGE.indexOf(entry);
      if (stageIndex !== -1) CERES_STAGE.splice(stageIndex, 1);
    });
    [...new Set(entries.map((entry) => entry.deed_uid))].forEach(refreshStageImpactForRow);
    CERES_PREVIEWS.clear(); // undo-all: no staged plot keeps a preview
    const pickerDeed = S.CERES_PICKER?.deedUid;
    S.CERES_PICKER = null;
    // phase 4: redraw only the plots the undo touched (and an open picker's), never every board plot.
    new Set([...entries.map((entry) => entry.deed_uid), ...entries.map((entry) => entry._source_deed_uid), ...worksiteDeeds, ...unsignedLocks.map((entry) => entry.deed_uid), pickerDeed].filter(Boolean)).forEach((deedUid) => updateMountedRow(deedUid));
    S.CERES_CHECKOUT_OPEN = false; // (Undo all\""): nothing is left to show
    renderCheckoutSurface();
  });
  return true;
}

// (maintainer): "it will be removed automatically from the changes queue when the window is closed". One at a time
// through the normal removal (it refuses anything already signed and re-prices the plot).
async function dropInvalidChanges() {
  // Speed review #12: one Changes-panel redraw and one picker re-read for the whole drop, not one per entry.
  let removed = 0;
  for (const entry of CERES_STAGE.filter((item) => item._plan_invalid_reason && !item.txId)) {
    if (await removeCheckoutStage(entry, { deferRedraw: true })) removed += 1;
  }
  if (!removed) return;
  renderCheckoutSurface();
  if (S.CERES_PICKER) fetchPickerPage(true);
}
export async function removeCheckoutStage(entry, { deferRedraw = false } = {}) {
  if (entry?.txId && (entry?.broadcast_at || entry?.queued_at)) {
    stageToast(noticeMessage(catalogNotice('verification_in_flight_refusal')), true);
    return;
  }
  // An outdated removal goes alone: its placement elsewhere no longer needs it.
  const linked = !entry._plan_invalid_reason && ['unstake', 'replace'].includes(entry.action) && movesInOneStep(entry.group_id)
    ? CERES_STAGE.filter((other) => other !== entry && other.action !== 'unstake' && other.group_id === entry.group_id
      && other.asset_ref === (entry.action === 'replace' ? entry.evict_asset_ref : entry.asset_ref) && other._source_deed_uid === entry.deed_uid) : [];
  if (linked.some((other) => other.txId)) {
    stageToast('This asset move is already signed. Wait for its result.', true); return;
  }
  const deedUid = entry.deed_uid;
  if (CERES_REMOVAL_PENDING.has(deedUid)) {
    stageToast('A removal price update is already in progress for this plot. Try again when it finishes.', true);
    return;
  }
  CERES_REMOVAL_PENDING.add(deedUid);
  try {
    if (CERES_STAGE.indexOf(entry) === -1) return;
    let remainingImpact = null;
    const remainingRefs = stagedRemovalRefs(deedUid, entry);
    const row = BOARD?.plots.find((plot) => plot.deed_uid === deedUid);
    const boardContext = removalBoardContext(row);
    if (entry.action === 'unstake' && remainingRefs.length) {
      try {
        remainingImpact = await removalImpact(row, remainingRefs);
      } catch (error) {
        stageToast(`Could not reprice the remaining removals safely: ${error}`, true);
        return;
      }
    }
    if (remainingImpact && !currentRemovalRow(deedUid, boardContext)) {
      stageToast('The board or player changed while repricing. Nothing was removed; try again.', true);
      return;
    }
    const currentIndex = CERES_STAGE.indexOf(entry);
    if (currentIndex === -1 || !sameRefSet(stagedRemovalRefs(deedUid, entry), remainingRefs)) {
      stageToast('The staged removals changed while repricing. Nothing was removed; try again.', true);
      return;
    }
    for (const other of linked) {
      const linkedIndex = CERES_STAGE.indexOf(other);
      if (linkedIndex === -1) continue;
      restoreStagedMove(other);
      CERES_STAGE.splice(linkedIndex, 1);
      CERES_PREVIEWS.delete(other.deed_uid);
      refreshStageImpactForRow(other.deed_uid);
      updateMountedRow(other.deed_uid);
    }
    leaveChainUnstake(entry);
    restoreStagedMove(entry);
    CERES_STAGE.splice(CERES_STAGE.indexOf(entry), 1);
    if (remainingImpact) applyRemovalImpactToStage(deedUid, remainingImpact);
    else refreshStageImpactForRow(deedUid);
    CERES_PREVIEWS.delete(deedUid);
    CERES_PREVIEWS.delete(CERES_PORTFOLIO_KEY);
    updateMountedRow(deedUid);
    if (entry._source_deed_uid) updateMountedRow(entry._source_deed_uid); // the source tile stops showing the move
    if (deferRedraw) return true;
    renderCheckoutSurface();
    if (S.CERES_PICKER) fetchPickerPage(true);
    return true;
  } finally {
    CERES_REMOVAL_PENDING.delete(deedUid);
  }
}

// Staged incoming moves whose asset the SERVER already marked not-ready
// (candidates.py::cooldown_state -> `ready: false`). A pure unstake carries no
// `cooldown` (see stageForSlot's comment) and is never blocked by this. This is the
// single source the checkout panel and the Prepare-transaction gate both read
// neither re-derives readiness, both just filter on the field the server returned.
export function checkoutBlockedCooldownEntries() {
  return CERES_STAGE.filter((entry) => entry.action !== 'unstake' && entry.cooldown && entry.cooldown.ready === false);
}

window.addEventListener('ceres:wallet-changed', () => { if (S.CERES_CHECKOUT_OPEN) renderCheckoutSurface(); });

window.addEventListener('ceres:order-plans-changed', renderCheckoutSurface);
document.addEventListener('click', event => {
  const row = event.target.closest?.('button[data-order-run-item]');
  if (row) showChangesItem(row.dataset.orderRunItem);
  if (event.target.closest?.('[data-order-run-close]') && hasChangesRun()) { forgetChangesRun(); renderCheckoutSurface(); }
});
