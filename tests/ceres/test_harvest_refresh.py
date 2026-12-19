"""-A: confirmed worksite rows refresh an already mounted harvest footer."""

from .vm_context import run_in_module_context


def test_post_confirmation_read_does_not_join_old_upstream_fetch(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from ceres import routes_harvest

    old_started, release_old, new_started = Event(), Event(), Event()
    calls = []

    def upstream(_deed):
        calls.append(len(calls))
        if len(calls) == 1:
            old_started.set()
            assert release_old.wait(5)
            return {'data': {'project_type': 'harvesting'}}
        new_started.set()
        return {'data': {'project_type': 'construction'}}

    monkeypatch.setattr(routes_harvest, '_paced', lambda fn, *args: fn(*args))
    routes_harvest._cache.clear()
    with ThreadPoolExecutor(max_workers=3) as pool:
        old = pool.submit(routes_harvest._cached, ('active', 'deed-concurrency'), upstream,
                          'deed-concurrency', inflight=True)
        assert old_started.wait(5)
        # Confirmation happens while the older harvesting result is still pending.
        fresh = pool.submit(routes_harvest._cached, ('active', 'deed-concurrency'), upstream,
                            'deed-concurrency', fresh=True, inflight=True)
        assert new_started.wait(5)
        release_old.set()
        assert old.result(timeout=5)['data']['project_type'] == 'harvesting'
        assert fresh.result(timeout=5)['data']['project_type'] == 'construction'
    assert len(calls) == 2
    # Completion of the old request must not repopulate the ordinary display cache.
    assert routes_harvest._cached(('active', 'deed-concurrency'), upstream,
                                  'deed-concurrency')['data']['project_type'] == 'construction'
    assert len(calls) == 3


def test_second_confirmation_does_not_join_pending_fresh_read(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from ceres import routes_harvest

    first_started, release_first, second_started = Event(), Event(), Event()
    calls = []

    def upstream(_deed):
        calls.append(len(calls))
        if len(calls) == 1:
            first_started.set()
            assert release_first.wait(5)
            return {"state": "before-second-confirmation"}
        second_started.set()
        return {"state": "after-second-confirmation"}

    monkeypatch.setattr(routes_harvest, "_paced", lambda fn, *args: fn(*args))
    routes_harvest._cache.clear()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(routes_harvest._cached, ("active", "deed-fresh-race"), upstream,
                            "deed-fresh-race", fresh=True, inflight=True)
        assert first_started.wait(5)
        second = pool.submit(routes_harvest._cached, ("active", "deed-fresh-race"), upstream,
                             "deed-fresh-race", fresh=True, inflight=True)
        try:
            assert second_started.wait(5)
        finally:
            release_first.set()
        assert first.result(timeout=5)["state"] == "before-second-confirmation"
        assert second.result(timeout=5)["state"] == "after-second-confirmation"
    assert len(calls) == 2


def test_equivalent_reads_after_confirmation_share_singleflight(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from ceres import routes_harvest

    started, release = Event(), Event()
    calls = []

    def upstream(_deed):
        calls.append(1)
        started.set()
        assert release.wait(5)
        return {"state": "current"}

    monkeypatch.setattr(routes_harvest, "_paced", lambda fn, *args: fn(*args))
    routes_harvest._cache.clear()
    routes_harvest._cached(("active", "deed-sharing"), lambda _deed: {"state": "confirmed"},
                           "deed-sharing", fresh=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(routes_harvest._cached, ("active", "deed-sharing"), upstream,
                            "deed-sharing", inflight=True)
        assert started.wait(5)
        second = pool.submit(routes_harvest._cached, ("active", "deed-sharing"), upstream,
                             "deed-sharing", inflight=True)
        release.set()
        assert first.result(timeout=5) == second.result(timeout=5) == {"state": "current"}
    assert len(calls) == 1


def test_verification_replaces_mounted_footer_and_rejects_stale_reads():
    run_in_module_context(r"""
const assert = (ok, message) => { if (!ok) throw Error(message); };
const deferred = () => { let resolve; const promise = new Promise(r => resolve = r); return {promise, resolve}; };
const flush = () => new Promise(resolve => setTimeout(resolve, 0));
BOARD_GENERATION = 1; CURRENT_PLAYER = 'player_test';
playerQueryAppend = url => url;
refreshBoardTotals = () => {}; balancesChanged = () => {};
reportWorksiteVerdict = () => {}; syncCloseAll = () => {};
plotRowCellsHtml = () => '<td></td>'; captureTableAnchor = () => null;
refreshVirtualLayout = () => {}; attachMountedPlot = () => {};
const deed = 'deed-a', other = 'deed-b';
const harvest = { state: 'harvesting', token: 'GRAIN', anchor_at: new Date().toISOString(),
  net_at_anchor: 12, gross_per_hour: 1, hours_at_anchor: 1, tax_rate: 0.1 };
const row = uid => ({ deed_uid: uid, worksite_type: 'Grain Farm', resource: 'GRAIN',
  harvest, workers: [], bonus: {}, capacity: {}, staking_facts: {} });
const first = row(deed), untouched = row(other);
const confirmed = { ...row(deed), pending_change: { project_id: 'build-1', to: 'STONE',
  to_label: 'Quarry', started_at: new Date().toISOString(),
  ready_at: new Date(Date.now() + 86400000).toISOString() } };
BOARD = { player: CURRENT_PLAYER, plots: [first, untouched] };
CURRENT_ROWS = [first, untouched];
const k = uid => `${CURRENT_PLAYER}|${uid}`;
PLOTS.set(k(deed), { data: { projection: harvest }, fetchedAt: Date.now() });
PLOTS.set(k(other), { data: { projection: harvest }, fetchedAt: Date.now() });
const footer = { html: harvestBarHtml(first, { cog: true }) };
const otherFooter = harvestBarHtml(untouched, { cog: true });
PLOTS.get(k(deed)).fetchedAt = 0;
const tr = { dataset: {rowIndex: '0'}, innerHTML: '', nextElementSibling: null,
  querySelector() { return null; } };
const td = { innerHTML: footer.html, firstChild: null,
  insertBefore(node) { this.innerHTML = node.html; footer.html = this.innerHTML; } };
const expand = { classList: { contains: name => name === 'expand-row' }, style: {},
  querySelector: name => name === 'td' ? td : null };
tr.nextElementSibling = expand;
const tbody = { querySelector: name => name.includes(deed) ? tr : null };
document.getElementById = name => name === 'plot-tbody' ? tbody : null;
const create = document.createElement;
workerSubtable = row => `<div class="editor-band"><footer class="slot-editor-footer">${harvestBarHtml(row, { cog: true })}</footer></div>`;
// The fixture carries generated markup through updateMountedRow's real replacement call.
document.createElement = name => name === 'template' ? (() => {
  const shell = { content: { querySelector: () => null, childNodes: [] } };
  Object.defineProperty(shell, 'innerHTML', { set(value) { shell.content.childNodes = [{html: value}]; } });
  return shell;
})() : create(name);
assert(footer.html.includes('data-harvest-action="open-plot"'), 'baseline harvest footer absent');
const oldRead = deferred(), forcedRead = deferred();
const calls = [];
fetch = async url => {
  calls.push(url);
  if (url === `/api/plots/${deed}`) return { ok: true, json: async () => confirmed };
  if (url === `/api/plots/${deed}/harvest`) return { ok: true, json: () => oldRead.promise };
  if (url === `/api/plots/${deed}/harvest?fresh=1`) return { ok: true, json: () => forcedRead.promise };
  throw Error(`unexpected request ${url}`);
};
confirmAction = async ({check}) => ({ state: 'confirmed', txId: 'tx-1', result: {
  state: 'domain-confirmed', refreshed_deeds: [deed] } });
(async () => {
  // Start the pre-confirmation read, then let game verification replace the row.
  const inFlight = refreshPlotHarvest(deed);
  await flush();
  assert(calls.length === 1, 'pre-confirmation read absent');
  await verifyWorksiteBroadcast(deed, { operations: [] }, 'tx-1');
  assert(BOARD.plots[0] === confirmed, 'confirmed row was not reconciled');
  assert(footer.html.includes('Under construction — Quarry'), 'mounted footer stayed on old harvest');
  assert(!footer.html.includes('data-harvest-action="open-plot"'), 'old harvest action remained');
  await flush();
  assert(calls.filter(url => url.includes('/harvest')).length === 2, 'post-confirmation read count');
  assert(calls.includes(`/api/plots/${deed}/harvest?fresh=1`), 'first confirmed read did not bypass server cache');
  oldRead.resolve({ projection: harvest });
  await inFlight;
  assert(footer.html.includes('Under construction'), 'late old response repainted footer');
  assert(!PLOTS.get(k(deed))?.data?.projection || PLOTS.get(k(deed)).data.projection.state !== 'harvesting', 'old response became authoritative');
  forcedRead.resolve({ projection: { state: 'construction', construction: confirmed.pending_change } });
  await flush(); await flush();
  assert(footer.html.includes('Under construction'), 'confirmed construction lost after fresh response');
  assert(PLOTS.get(k(other)).data.projection === harvest && BOARD.plots[1] === untouched && otherFooter.includes('data-harvest-action="open-plot"'), 'unrelated plot changed');
  assert(!harvestBarHtml(confirmed, { planning: true }).includes('Under construction'), 'planning inherited live construction');
  console.log(' confirmed footer OK'); process.exit(0);
})().catch(error => { console.error(error.stack); process.exit(1); });
""")


def test_pending_refused_and_cancelled_verdicts_keep_existing_footer():
    run_in_module_context(r"""
const assert = (ok, message) => { if (!ok) throw Error(message); };
CURRENT_PLAYER = 'player_test'; BOARD_GENERATION = 1;
const harvest = { state: 'harvesting', token: 'GRAIN', anchor_at: new Date().toISOString(),
  net_at_anchor: 12, gross_per_hour: 1, hours_at_anchor: 1, tax_rate: 0.1 };
const row = { deed_uid: 'deed-a', worksite_type: 'Grain Farm', resource: 'GRAIN', harvest };
BOARD = { player: CURRENT_PLAYER, plots: [row] }; CURRENT_ROWS = [row];
PLOTS.set(`${CURRENT_PLAYER}|deed-a`, { data: { projection: harvest }, fetchedAt: Date.now() });
const before = harvestBarHtml(row, { cog: true });
let reads = 0;
fetch = async () => { reads++; throw Error('unwanted row or harvest read'); };
reportWorksiteVerdict = () => {};
(async () => {
  let release;
  confirmAction = () => new Promise(resolve => { release = resolve; });
  const pending = verifyWorksiteBroadcast('deed-a', { operations: [] }, 'tx');
  assert(BOARD.plots[0] === row && reads === 0, 'pending verification changed the plot');
  assert(harvestBarHtml(row, { cog: true }).includes('data-harvest-action="open-plot"'), 'pending verdict changed footer');
  release({ state: 'refused', txId: 'tx', result: { state: 'game-refused' } });
  await pending;
  for (const state of ['never-sent', 'refused']) {
    confirmAction = async () => ({ state, txId: 'tx', result: { state: 'game-refused' } });
    await verifyWorksiteBroadcast('deed-a', { operations: [] }, 'tx');
    assert(BOARD.plots[0] === row, `${state} changed board row`);
    const after = harvestBarHtml(row, { cog: true });
    assert(after.includes('data-harvest-action="open-plot"') && !after.includes('Under construction'), `${state} changed footer`);
  }
  // Cancelled wallet signing has no broadcast verification call or row transition.
  assert(reads === 0 && PLOTS.get(`${CURRENT_PLAYER}|deed-a`).data.projection === harvest, 'negative state fetched or invalidated harvest');
  console.log(' negative states OK'); process.exit(0);
})().catch(error => { console.error(error.stack); process.exit(1); });
""")
