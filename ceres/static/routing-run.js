import { prepareSigningBatch, requestSignatureThroughGate } from './broadcast-gate.js';
import { signedQueueRows } from './transaction-queue.js';
import { walletCanSignTransaction, walletReady } from './wallet.js';
import { routingApprovalCounts, routingWindowHtml } from './routing-window.js';
import { confirmAction, confirmationState } from './shared-confirmer.js';

const ROOT = '/api/harvest/routing/v2/';
const FINISHED = new Set(['confirmed', 'refused', 'skipped', 'stopped']);
const SEEN_RUNS = new Set();
// a bundle is confirmed by the shared confirmer (shared-confirmer.js) -- its schedule, its own-history finder
// for a missing id () and its one read at Hive expiry. This module hands it one read (`readBundle`) and renders
// the per-operation states it gets back. No own pause, poll count, probe cap, call budget or manual check (IN-0706).

async function request(player, path, body, method = 'POST', token = null) {
  const headers = { ...(token ? { 'X-Run-Token': token } : {}) };   // the run's own token; the server opens nothing without it
  const response = await fetch(`${ROOT}${path}?player=${encodeURIComponent(player)}`, method === 'GET' ? { method, headers } : {
    method, headers: { 'Content-Type': 'application/json', ...headers }, body: JSON.stringify(body),
  });
  const value = await response.json();
  if (!response.ok) throw new Error(value.detail || `Routing request failed (${response.status})`);
  return value;
}

const tokenKey = player => `ceres:routing-v2-token:${player}`;

function queueClaims(player) {
  const claims = new Set();
  for (const row of signedQueueRows(player)) {
    // A request the wallet refused before signing holds no signed copy; it can never reach the chain.
    if (row.state === 'cancelled' && !row.signedTransaction) continue;
    for (const [, body] of row.transaction?.operations || []) {
      try { claims.add(String(JSON.parse(body.json).n)); } catch (_) { throw new Error('Saved routing queue cannot be checked.'); }
    }
  }
  return claims;
}

// the share journal and the excluded shares live in the server run record (hand-off and exclude); nothing of a run's choices is kept in this browser.

export function createRoutingRun({ player, onRender, isCurrent, api = request,
  sign = requestSignatureThroughGate, prepare = prepareSigningBatch } = {}) {
  const S = { record: null, busy: false, error: '', errorKind: 'alert', runId: null, token: null, active: true, pendingReview: null };
  const call = (name, body) => api(player, name, body, 'POST', S.token);   // every call of this run carries the run's own token
  const key = `ceres:routing-v2-run:${player}`;
  // the shares left out live in the server run (other tabs follow it). This page shows a click at once (S.excludedView) and its claim names
  // exactly the shares the player sees unticked, so a slow or failed save can never put a deselected share into the wallet request.
  const excludedSet = () => S.excludedView ? new Set(S.excludedView) : new Set(Array.isArray(S.record?.excluded_route_ids) ? S.record.excluded_route_ids : []);
  // the wallet half of a signing failure happens in the browser; send its reason and size to the Ceres log.
  // Allowlisted fields only (no operation bodies, no signed bytes); never throws and never blocks the screen.
  const report = (stage, error, extra = {}) => {
    try {
      Promise.resolve(api(player, 'client-report', { stage, run_id: S.runId, error_name: error?.name, error: String(error?.message || error || ''),
        declined: Boolean(error?.declined || error?.signingRejected), broadcasted: typeof error?.broadcasted === 'boolean' ? error.broadcasted : undefined,
        retryable: typeof error?.retryable === 'boolean' ? error.retryable : undefined, has_tx_id: Boolean(error?.txId), ...extra })).catch(() => {});
    } catch (_) {}
  };
  const notify = () => { if (isCurrent?.()) onRender?.(); };
  const settled = record => ['complete', 'stopped'].includes(record?.state) && !Object.values(record.bundles || {}).some(status => ['claimed', 'attached', 'checking', 'outcome_unknown'].includes(status.state));
  // the run lives in this page. The server file exists only while the run is open; the pointer below exists only so a LATER page can delete it.
  const store = record => { S.record = record; S.runId = record.run_id; SEEN_RUNS.add(record.run_id); try { if (settled(record)) localStorage.removeItem(key); else localStorage.setItem(key, JSON.stringify({ run_id: record.run_id, token: S.token })); } catch (_) {} return record; }; // a full or blocked storage never stops the screen
  // `store` keeps a record without drawing; the sign path draws once; a confirm read draws once from its own steps (a pending one is drawn once more by the confirmer's update), not after every call.
  const update = record => { store(record); notify(); return record; };
  const bundleStatus = bundle => S.record.bundles[bundle.id];
  const current = () => S.record?.manifest?.bundles.find(bundle => !FINISHED.has(bundleStatus(bundle).state));

  // (maintainer: the one-time run is deleted on done, failed or a page refresh): a run of an earlier page is NEVER resumed; it is deleted on the server (what may
  // have been sent is kept there as a tiny safety record) and forgotten here.
  async function load() {
    let raw = null;
    try { raw = localStorage.getItem(key); } catch (_) { raw = null; }
    if (!raw || S.record) return S.record || null;
    let runId = null, token = null;
    try { const parsed = JSON.parse(raw); runId = parsed?.run_id; token = parsed?.token || null; } catch (_) { runId = raw; }   // a pointer of an older release holds the bare id
    try { localStorage.removeItem(key); } catch (_) {}
    if (typeof runId !== 'string') return null;
    try { await api(player, 'discard', { run_id: runId }, 'POST', token); } catch (_) { /* the server forgets it at its next start or after the idle lease anyway */ }
    return null;
  }

  async function create(preview) {
    if (S.record?.preview_id === preview.preview_id) return S.record;
    // an earlier run never blocks a new one (the server retires it and keeps only what may have been sent); this page just starts over.
    S.record = null; S.runId = null; S.pendingReview = null; S.excludedView = null; try { localStorage.removeItem(key); } catch (_) {}
    // nothing of an earlier routing is kept or checked: its claim journal goes with it (a new run has new nonces).
    try { localStorage.removeItem(tokenKey(player)); } catch (_) {}
    S.token = null;
    const created = await call('run', { preview_id: preview.preview_id, preview_digest: preview.preview_digest });
    S.token = created.run_token || null;   // shown once; kept only by this page (and its pointer, so a later page can delete the run)
    try { if (S.token) localStorage.setItem(tokenKey(player), S.token); } catch (_) {}
    const { run_token: _shownOnce, ...record } = created;
    return update(record);
  }

  // The bundle's state as the shared confirmer's four states, per operation ( design item 4).
  function verdict(bundle) {
    const status = bundleStatus(bundle);
    const perOp = (status.operation_ids || []).map((id, index) => {
      const state = S.record.operations[id]?.state;
      return { index, state: state === 'confirmed' ? 'confirmed' : state === 'refused' ? 'refused'
        : state === 'stopped' ? 'never-sent' : 'pending', ...(S.record.operations[id]?.error ? { error: S.record.operations[id].error } : {}) };
    });
    if (status.state === 'confirmed') return { state: 'confirmed', perOp };
    if (status.state === 'refused') return { state: 'refused', perOp, error: perOp.find(op => op.error)?.error || 'The game refused this routing step.' };
    if (status.state === 'stopped') return { state: 'never-sent', perOp, error: 'Hive has no record of this routing transaction and it has expired. It was not sent.' };
    return { state: 'pending', perOp, message: status.chain === 'included' ? 'On Hive; waiting for the game. Ceres keeps checking; nothing is signed again.'
      : 'Sent; waiting for Hive. Ceres keeps checking; nothing is signed again.' };
  }

  // ONE read for the shared confirmer: attach a newly learned id, then one chain probe until Hive has the transaction
  // then one game verdict per open operation. A paced (429) or failed read throws; the confirmer reads again.
  async function readBundle(bundle, txId) {
    if (!S.active || S.record?.bundles?.[bundle.id] === undefined) return { state: 'pending' };
    let changed = false;
    const keep = record => { changed = true; return store(record); };
    try {
      let status = bundleStatus(bundle);
      if (!status.tx_id && txId) { keep(await call('attach', { run_id: S.runId, bundle_id: bundle.id, tx_id: txId })); status = bundleStatus(bundle); }
      if (FINISHED.has(status.state)) return verdict(bundle);
      if (status.chain !== 'included') {
        keep(await call('reconcile', { run_id: S.runId, bundle_id: bundle.id, mode: 'chain' }));
        status = bundleStatus(bundle);
        if (status.chain !== 'included') return verdict(bundle);
      }
      const ids = status.operation_ids || [];
      for (let index = 0; index < ids.length; index += 1) {
        if (FINISHED.has(S.record.operations[ids[index]]?.state)) continue;
        keep(await call('reconcile', { run_id: S.runId, bundle_id: bundle.id, mode: 'game', operation_index: index }));
      }
      return verdict(bundle);
    } finally { if (changed) notify(); }   // the read's own steps draw once, after its verdict
  }

  // Asks the server to release a claim whose wallet never returned an id. The server answers only on its own expiry proof
  // its refusal is shown to the maintainer as an error.
  async function releaseUnsent(bundle, operations) {
    try {
      update(await call('unsent', { run_id: S.runId, bundle_id: bundle.id, attempt: confirmationState(player, operations)?.attemptId || null }));
      return true;
    } catch (error) {
      S.error = error?.message || String(error); S.errorKind = 'release'; notify();
      return false;
    }
  }

  // Confirms one signed bundle, with or without an id; resolves when the chain or the game has the final word.
  async function confirmBundle(bundle, operations, txId = null) {
    S.confirming = bundle.id; S.confirmMessage = ''; notify();
    try {
      const answer = await confirmAction({ account: player, operations, txId,
        check: id => readBundle(bundle, id),
        onUpdate: next => { if (next.state === 'pending') { S.confirmMessage = next.message || ''; notify(); } } });
      if (answer.state === 'never-sent' && !bundleStatus(bundle).tx_id && answer.by !== 'begin-failed') {
        // Proven absent by the own-history reads at Hive expiry: the server stops the bundle and releases its shares.
        // The server checks its OWN expiry proof for this attempt (fix round 1, MEDIUM-3); the browser only names it.
        // IN-1264: a begin failure is not such a proof (the server still holds the claim until its Hive expiry), so it is
        // not asked before it can succeed; a refusal of the release is shown, never swallowed.
        await releaseUnsent(bundle, operations);
      } else if (answer.state === 'never-sent' && bundleStatus(bundle).tx_id && !FINISHED.has(bundleStatus(bundle).state)) {
        // The confirmer's own Hive check said absent past expiry; the server's chain probe records the same verdict.
        // IN-1264 round 2: only for a bundle with an id (never after a begin failure), and a refusal is shown.
        await readBundle(bundle, bundleStatus(bundle).tx_id)
          .catch(error => { S.error = error?.message || String(error); S.errorKind = 'release'; notify(); });
      }
      return answer;
    } finally { if (S.confirming === bundle.id) { S.confirming = null; S.confirmMessage = ''; } notify(); }
  }

  async function signCurrent() {
    const bundle = current();
    if (!bundle || (bundleStatus(bundle).state !== 'planned' && !(S.pendingReview && bundleStatus(bundle).state === 'claimed')) || S.busy) return;
    S.busy = true; S.error = ''; notify();
    let claimed = null;
    let walletAsked = false;
    let stage = 'start';
    try {
      if (!walletReady(player)) throw new Error('Connect your Posting wallet before signing.');
      if (!navigator.locks?.request) throw new Error('Safe routing coordination requires browser Web Locks.');
      stage = 'claim';
      const handoff = S.pendingReview || await navigator.locks.request(`ceres:routing-v2:${player}`, async () => {
        store(await call('state', { run_id: S.runId }));   // drawn once, after the claim
        if (bundleStatus(bundle).state !== 'planned') throw new Error('This route bundle was already claimed; Ceres is confirming it.');
        const shown = excludedSet();
        const excludedRouteIds = bundle.operations.flatMap(operation => operation.members)
          .filter(member => member.kind === 'sale_dec' && shown.has(member.route_id)).map(member => member.route_id);
        const claim = await call('claim', { run_id: S.runId, bundle_id: bundle.id, excluded_route_ids: excludedRouteIds });
        update(await call('state', { run_id: S.runId }));
        if (claim.skipped) return claim;
        if (claim.authority !== 'Posting') throw new Error('Only Posting harvest routes are released.');
        return claim;
      });
      if (handoff.skipped) return;
      claimed = handoff;
      if (!S.pendingReview && handoff.changed_amount_review?.length) {
        S.pendingReview = handoff;
        notify();
        return;
      }
      if (S.pendingReview) {
        // IN-1264 round 3 (Aletheia F3 #1): a parked review may have been freed by the server meanwhile; re-read first.
        update(await call('state', { run_id: S.runId }));
        const parked = bundleStatus(bundle);
        if (parked.state !== 'claimed' || parked.tx_id) {
          S.pendingReview = null;
          throw new Error('This approval was released by Ceres while it waited for your review. Nothing was signed or sent.');
        }
      }
      await navigator.locks.request(`ceres:routing-v2:${player}`, async () => {
        const queued = queueClaims(player);
        if (handoff.member_nonces.some(nonce => queued.has(nonce))) throw new Error('A route share already has a wallet claim; Ceres is confirming it. No second signature is allowed.');
        await call('handoff', { run_id: S.runId, bundle_id: bundle.id });   // the server refuses a second hand-off of this claim
      });
      S.pendingReview = null;
      if (!S.active || !walletReady(player)) throw new Error('Routing window or wallet changed before handoff. No new signature was requested.');
      let prepared = null;
      stage = 'head';
      if (walletCanSignTransaction(player)) {
        const head = await call('head', { run_id: S.runId, bundle_id: bundle.id });
        stage = 'prepare';
        prepared = (await prepare(player, [handoff.operations], 'Posting', {
          runId: `routing-v2-${S.runId}`, runKind: 'harvest', headProperties: head,
        }))?.[0] || null;
        if (!prepared) throw new Error('The Posting wallet cannot prepare this routing bundle.');
        // The server binds this exact envelope to its own counted head before Keychain opens.
        // A silent sign-only prompt can be released only after this verified expiry and own-history coverage.
        await call('envelope', { run_id: S.runId, bundle_id: bundle.id, transaction: prepared.transaction });
      }
      if (!S.active || !walletReady(player)) throw new Error('Routing window or wallet changed before signing. No new signature was requested.');
      let result = null;
      walletAsked = true;
      stage = 'sign';
      // round 4 (aletheia-verdict-r4 3): the server releases this bundle's claim only on its own proof, so the
      // confirmer never says "Starting again is safe" for it (CLAIM_HELD_NEVER_ASKED instead).
      try { result = await sign(player, handoff.operations, null, 'Posting', prepared, { runId: `routing-v2-${S.runId}`, runKind: 'harvest', holdsServerClaim: true }); }
      catch (error) {
        // broadcasted === false: the wallet refused before anything was sent (a prepared envelope may carry an id that never
        // reached the chain), so the claim is released below.
        if (error.broadcasted === false) throw error;
        // Anything else may have been signed: the shared confirmer takes over (with the id, or finds it; ).
        report('sign', error, { bundle_id: bundle.id, wallet_asked: true, confirming: true });
        result = { txId: error.txId || null };
      }
      stage = 'attach';
      if (result?.txId) store(await call('attach', { run_id: S.runId, bundle_id: bundle.id, tx_id: result.txId }));   // drawn by the notify below
      stage = 'confirm';
      S.busy = false; notify();   // signing is over; the confirmation shows its own automatic line
      await confirmBundle(bundle, handoff.operations, result?.txId || null);
    } catch (error) {
      report(stage, error, { bundle_id: bundle.id, wallet_asked: walletAsked, operations: claimed?.operations?.[0]?.length,
        bytes: claimed ? JSON.stringify(claimed.operations).length : undefined });
      // OR-1092: only an uncertain outcome (the wallet may still send) shows the waiting line. A wallet
      // that answered "nothing was sent" shows its reason, except the user's own cancel, which stays
      // silent (). In every case the claim stays held until the server's proof (spec r6 §4).
      S.errorKind = 'alert';
      if (error?.beginFailed) {
        // IN-1264 round 2: the wallet was never opened, and this claim cannot be signed again before the server frees it
        // so "Please try again" would be wrong here; the window says what really happens.
        if (typeof error.beginRefused === 'string' && error.beginRefused) {
          // IN-1264 round 5 (guard-design.md T5): the server refused this begin (409) and said why; show its words.
          S.error = error.beginRefused; S.errorKind = 'refused';
        } else {
          S.error = 'Ceres could not record this signing attempt, so your wallet was not opened. Nothing was signed or sent.';
          S.errorKind = 'begin'; S.beginFailedBundle = bundle.id;
        }
      } else if (error?.declined || error?.signingRejected) S.error = '';
      else if (claimed && !bundleStatus(bundle).tx_id && walletAsked && error?.broadcasted !== false) {
        S.error = 'Waiting for your Keychain answer; nothing is sent again'; S.errorKind = 'status';
      } else S.error = error.message || String(error);
      if (claimed && !bundleStatus(bundle).tx_id && walletAsked && !error?.beginFailed) {
        // A silent sign-only prompt is still discoverable. The finder observes the
        // server's verified envelope bound; the claim stays held until its proof.
        confirmBundle(bundle, claimed.operations, null).catch(() => {});
      }
    }
    finally { S.busy = false; notify(); }
  }

  // one press signs the current bundle and then every following
  // bundle as soon as the previous one is confirmed -- an LP deposit re-priced after its sale is approved in the same
  // flow. It stops only on a wallet refusal (the button stays to continue), an unknown outcome, or the end of the run.
  async function signAll() {
    for (let guard = 0, limit = Object.keys(S.record?.bundles || {}).length + 8; guard < limit && S.active; guard += 1) { // any number of bundles
      const bundle = current();
      if (!bundle) return;
      const before = bundleStatus(bundle).state;
      if (before !== 'planned' && !(S.pendingReview && before === 'claimed')) return;
      await signCurrent();
      if (S.error) return;
      const after = bundleStatus(bundle).state;
      if (after === 'planned') return;                       // declined in the wallet: nothing sent, the button stays
      if (after === 'claimed' && S.pendingReview) continue;   // re-priced LP amounts: approve them straight away
      if (!FINISHED.has(after)) return;                       // still open (page left): the confirmer carries on
    }
  }

  async function stop() {
    if (!S.runId || S.busy) return;
    S.busy = true; notify();
    try { update(await call('stop', { run_id: S.runId })); S.pendingReview = null; S.error = ''; S.confirmMessage = ''; }   // IN-1267: the stopped run says so; the old error is gone
    catch (error) { S.error = error.message; S.errorKind = 'stop'; }
    finally { S.busy = false; notify(); }
  }

  function discardFinished() {
    if (!S.record || !['complete', 'stopped'].includes(S.record.state)
        || Object.values(S.record.bundles).some(status => ['claimed', 'attached', 'checking', 'outcome_unknown'].includes(status.state))) return false;
    S.record = null; S.runId = null; S.pendingReview = null; S.excludedView = null; try { localStorage.removeItem(key); } catch (_) {} notify();
    return true;
  }

  // leaving the page (refresh, close) deletes the run on the server at once (best effort; the idle lease and the next start catch the rest).
  // never while a bundle is being signed. On a phone, HiveAuth/Keychain means leaving the browser for the wallet app, which
  // fires pagehide; discarding then deleted the run and the return from the wallet failed with "Routing run not found".
  const signing = () => S.busy || Object.values(S.record?.bundles || {}).some(status => ['claimed', 'attached', 'checking', 'outcome_unknown'].includes(status.state));
  const onLeave = (event) => {
    if (!S.runId || settled(S.record) || signing() || event?.persisted) return;
    try { navigator.sendBeacon?.(`${ROOT}discard?player=${encodeURIComponent(player)}`, new Blob([JSON.stringify({ run_id: S.runId, run_token: S.token })], { type: 'application/json' })); } catch (_) { /* best effort */ }
  };
  try { window.addEventListener('pagehide', onLeave); } catch (_) { /* no window in tests */ }

  return { get runId() { return S.runId; }, get busy() { return S.busy; }, get record() { return S.record; },
    get counts() { return routingApprovalCounts(S.record?.manifest); },
    html: () => S.record ? routingWindowHtml(S.record, { player, busy: S.busy, error: S.error, errorKind: S.errorKind, beginFailedBundleId: S.beginFailedBundle || null, excludedRouteIds: excludedSet(), viewBundleId: S.viewBundle,
      confirming: S.confirming, confirmMessage: S.confirmMessage,
      changedAmountReview: S.pendingReview?.changed_amount_review || [] }) : '',
    action: (name, node) => {
      if (name === 'view-bundle') { S.viewBundle = node?.dataset.r3BundleId || null; notify(); return; }
      if (name === 'sign') S.viewBundle = null;
      if (name === 'toggle-member') {
        const routeId = node?.dataset.r3Route;
        if (!routeId || !current() || bundleStatus(current()).state !== 'planned') return;
        const bundleId = current().id;
        const shown = excludedSet();
        if (node.checked) shown.delete(routeId); else shown.add(routeId);
        S.excludedView = [...shown]; S.error = '';
        notify();   // shown at once; the claim sends this exact choice
        Promise.resolve().then(() => call('exclude', { run_id: S.runId, bundle_id: bundleId, route_id: routeId, excluded: !node.checked }))
          // A reply that arrives after Sign started (the claim already carried this choice) changes nothing on screen and shows no error.
          .then(record => { if (!S.busy && current()?.id === bundleId && bundleStatus(current()).state === 'planned') update(record); },
            error => { if (S.busy || current()?.id !== bundleId || bundleStatus(current()).state !== 'planned') return; S.error = String(error?.message || error); notify(); });
        return;
      }
      return ({ sign: signAll, stop })[name]?.();   // no manual check or find control
    },
    load, create, stop, discardFinished, detach: () => { S.active = false; try { window.removeEventListener('pagehide', onLeave); } catch (_) { /* no window */ } },
  };
}
