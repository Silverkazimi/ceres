"""Staged construction keeps workers deferred until their slots are live."""

from pathlib import Path

from .vm_context import run_in_module_context


ENTRY = Path(__file__).parents[2] / "ceres" / "static" / "building-stage.js"


def test_workers_can_be_staged_first_without_signing_them_first():
    run_in_module_context(r"""
      const plan = {kind: 'building', target: 'sawmill', level: 1};
      const worker = {group_id: 'worker', slot_index: 2, action: 'stake', asset_ref: 'worker'};
      const foreman = {group_id: 'worker', slot_index: 0, action: 'stake', asset_ref: 'foreman',
        _asset: {foreman_cap: 5000}};
      const power = {group_id: 'power_core', action: 'stake'};
      const empty = {workers: [], capacity: {powered_slots: 0}, is_construction: true,
        worksite_type: null, pending_change: null, building: null};
      const moves = [worker, foreman, power];
      if (stagedBuildingPhase(empty, plan, moves).move !== power) throw Error('Power goes first');
      const powered = {...empty, capacity: {powered_slots: 1}, is_power_core_staked: true};
      if (stagedBuildingPhase(powered, plan, moves).move !== foreman) throw Error('Foreman goes next');
      const staffed = {...powered, workers: [{asset_ref: 'foreman', foreman_cap: 5000}]};
      if (stagedBuildingPhase(staffed, plan, moves).move !== foreman) throw Error('A staged Foreman card is not on-chain yet');
      if (buildingPhaseLabel('foreman', 'Sawmill') !== 'Stake Foreman') throw Error('Show the next signature');
      if (stagedBuildingPhase(staffed, plan, [worker]).phase !== 'build') throw Error('Build once staffed');
      const lean = {...powered, workers: [], ability_holders: staffed.workers};
      if (stagedBuildingPhase(lean, plan, [worker]).phase !== 'build') throw Error('Build is ready before opening the full plot');

      const building = {shorthand: 'sawmill', level: 1};
      const constructing = {...staffed, building, is_construction: true};
      const other = {...empty, pending_change: {kind: 'worksite_change', to: 'iron'}};
      if (buildingConstructionStarted(other, plan) || stagedBuildingPhase(other, plan, moves).phase !== 'wait')
        throw Error('A different live project waits without confirming this build');
      const sent = {...plan, confirmed: true};
      if (!waitsForBuilding(worker, constructing, sent, [worker])) throw Error('Wait for construction');
      const completed = {...staffed, building, is_construction: false};
      if (!waitsForBuilding(worker, completed, sent, [worker])) throw Error('Wait for the actual slot');
      const unlocked = {...completed, capacity: {powered_slots: 3}};
      if (waitsForBuilding(worker, unlocked, sent, [worker])) throw Error('Sign once the slot is unlocked');
    """, entry=ENTRY)


def test_upgrade_collapses_single_step_and_lists_funded_costs_together():
    run_in_module_context(r"""
      const id = 'plot';
      const plot = {deed_uid: id, is_power_core_staked: true, capacity: {powered_slots: 1},
        workers: [{asset_ref: 'foreman', slot: 1, foreman_cap: 5000}],
        building: {name: 'Runology Tower', shorthand: 'tower', level: 2}};
      const build = {kind: 'building', target: 'tower', level: 3, fundingChecked: true,
        building: {name: 'Runology Tower', shorthand: 'tower', level: 3}};
      const state = {phase: 'build', ready: true};
      const upgrade = buildingSigningStepsHtml(plot, build, [], state, false);
      if (upgrade) throw Error('A single build step should not render a checklist');
      const firstBuild = buildingSigningStepsHtml({...plot, building: null}, {...build, level: 1}, [], state, false);
      if (!firstBuild.includes('data-ch-key="power"') || !firstBuild.includes('data-ch-key="foreman"'))
        throw Error('Level one still explains staffing and power');

      BOARD = {player: 'alice', plots: [plot]};
      build.fundingQuote = {construction_ready: false, material_funding: [
        {symbol: 'TOWER.L3', required: 1, source: 'wallet', shortfall: 1},
        {symbol: 'GRAIN', required: 2000, source: 'region', shortfall: 0},
        {symbol: 'WOOD', required: 100, source: 'region', shortfall: null},
      ], dec_funding: {top_up: 0, construction_dec: 250, shortfall: 0, ready: true}};
      const card = worksiteBuildHtml(id, build, plot);
      const chips = card.match(/<ul class="ws-building-costs">([\s\S]*?)<\/ul>/)?.[1];
      if (!chips?.includes('250 DEC') || !chips.includes('img_blueprint_lvl-3_250.webp')
          || (chips.match(/class="is-available"/g) || []).length !== 2)
        throw Error('Funded DEC and Grain share the same cost list as the level-three blueprint');
      if (chips.includes('<small>Region</small>') || !chips.includes('<small>Wallet</small>'))
        throw Error('Compact construction costs omit the Region suffix while identifying the wallet');
      if (!chips.includes('class="is-short"') || !chips.includes('class="sr-only">Need 1 more')
          || chips.includes('<strong>Need 1 more') || !chips.includes('Balance unavailable'))
        throw Error('A missing blueprint needs a red chip, and unknown balances stay unverified');
      if (card.includes('DEC plot stake') || card.includes('ch-building-steps'))
        throw Error('An upgrade with no top-up or extra steps omits both panels');

      build.fundingQuote.material_funding[0].shortfall = 0;
      build.fundingQuote.dec_funding = {top_up: 50000, construction_dec: 250, shortfall: 400, ready: false};
      const stakeChange = worksiteBuildHtml(id, build, plot);
      if (!stakeChange.includes('DEC plot stake') || !stakeChange.includes('Need 400 more DEC')
          || (stakeChange.match(/250 DEC/g) || []).length !== 1)
        throw Error('Show a real stake change while listing the DEC charge only once');
    """, entry=ENTRY.with_name("checkout.js"))


def test_live_foreman_does_not_get_signed_again():
    run_in_module_context(r"""
      const plan = {kind: 'building', target: 'sawmill', level: 1};
      const foreman = {group_id: 'worker', action: 'stake', slot_index: 0, asset_ref: 'foreman',
        _asset: {foreman_cap: 5000}};
      const companion = {group_id: 'worker', action: 'stake', slot_index: 2, asset_ref: 'companion'};
      const row = {workers: [{asset_ref: 'foreman', slot: 1, foreman_cap: 5000}],
        capacity: {powered_slots: 5}, is_power_core_staked: true};
      const moves = [companion, foreman];
      const applied = alreadyStakedBuildingWorkers(row, moves);
      if (applied.length !== 1 || applied[0] !== foreman) throw Error('Reconcile the exact live assignment');
      if (alreadyStakedBuildingWorkers(row, [{...foreman, slot_index: 1}, {...foreman, txId: 'submitted'}]).length)
        throw Error('Keep moves in another slot or with an outstanding confirmation');
      const remaining = moves.filter(move => !applied.includes(move));
      if (stagedBuildingPhase(row, plan, remaining).phase !== 'build')
        throw Error('The next signature is construction');
      if (!waitsForBuilding(companion, row, plan, remaining)) throw Error('Keep the companion staged');
    """, entry=ENTRY)


def test_building_in_a_box_uses_live_requirements_before_offering_construction():
    run_in_module_context(r"""
      const row = {workers: [], capacity: {powered_slots: 0}};
      const plan = {kind: 'building', target: 'sawmill', level: 1, construction: {bib: 1}};
      const power = {group_id: 'power_core', action: 'stake'};
      if (stagedBuildingPhase(row, plan, [power]).move !== power) throw Error('Staged power goes first');
      if (stagedBuildingPhase(row, plan, []).phase !== 'check') throw Error('Wait for a live quote');
      plan.fundingQuote = {requires_foreman: true};
      if (stagedBuildingPhase(row, plan, []).phase !== 'wait') throw Error('A required Foreman still needs power');
      plan.fundingQuote = {requires_foreman: false, construction_ready: false};
      if (stagedBuildingPhase(row, plan, []).phase !== 'wait') throw Error('A blocked quote does not skip power or Foreman');
      plan.fundingQuote = {requires_foreman: false, construction_ready: true};
      const refusedCore = {...power, refused_at: 'earlier'};
      if (stagedBuildingPhase(row, plan, [refusedCore]).move !== refusedCore)
        throw Error('Show the refused prerequisite instead of offering construction');
      if (stagedBuildingPhase(row, plan, []).phase !== 'build') throw Error('Honor the confirmed boxed-build path');
      const completed = {...row, building: {shorthand: 'sawmill', level: 1}};
      if (stagedBuildingPhase(completed, plan, [power]).move !== power) throw Error('Power still precedes staffing');
    """, entry=ENTRY)


def test_checkout_pauses_at_construction_and_resumes_staffing_after_unlock():
    run_in_module_context(r"""
      (async () => {
        const id = 'plot';
        const staged = {kind: 'building', target: 'sawmill', targetLabel: 'Sawmill Level 1', level: 1,
          construction: {bib: 1}};
        const core = {deed_uid: id, group_id: 'power_core', action: 'stake', asset_ref: 'core'};
        const foreman = {deed_uid: id, group_id: 'worker', slot_index: 0, action: 'stake',
          asset_ref: 'foreman', _asset: {asset_ref: 'foreman', foreman_cap: 5000}};
        const worker = {deed_uid: id, group_id: 'worker', slot_index: 8, action: 'stake', asset_ref: 'worker'};
        let plot = {deed_uid: id, workers: [], capacity: {powered_slots: 0}, is_construction: true,
          pending_change: null, building: null, worksite_type: null};
        BOARD = {player: 'alice', plots: [plot]};
        let laggedPlot;
        fetch = async path => {
          if (!String(path).startsWith('/api/plots/plot')) throw Error('Unexpected request: ' + path);
          const observed = laggedPlot || plot;
          laggedPlot = null;
          return {ok: true, json: async () => ({...observed})};
        };
        updateMountedRow = () => {};
        CERES_STAGE.push(worker, foreman, core);
        CERES_STAGED_WORKSITES.set(id, staged);
        requestOperationPreview = async () => CERES_PREVIEWS.set(id, {payload: {chunks: [{}]}});
        const prompts = [];
        confirmOperationBroadcast = async (_row, {onProgress}) => {
          const included = CERES_STAGE.filter(move => !stageSetAside(move));
          if (included.length !== 1) throw Error('Exactly one slot should sign at this stage');
          const move = included[0];
          onProgress('wallet');
          if (!/^Approve (in your wallet|on your phone) · /.test(staged.signingMessage)) throw Error('Missing wallet status');
          onProgress('confirmation');
          prompts.push(move.asset_ref);
          if (move === core) plot = {...plot, is_power_core_staked: true, capacity: {powered_slots: 5}};
          if (move === foreman) {
            laggedPlot = plot;
            plot = {...plot, workers: [{asset_ref: 'foreman', foreman_cap: 5000}]};
          }
          CERES_STAGE.splice(CERES_STAGE.indexOf(move), 1);
        };
        signStagedBuilding = async (_row, plan, _save, _runId, showProgress) => {
          if (prompts.join(',') !== 'core,foreman') throw Error('Construction preceded its prerequisites');
          showProgress('Approve the construction in your wallet…');
          prompts.push('construction');
          plot = {...plot, building: {shorthand: 'sawmill', level: 1}, is_construction: true};
          plan.confirmed = true;
          return 'confirmed';
        };
        const errors = await advanceStagedBuildings(id, () => 'run');
        if (errors.length) throw Error(errors.join(','));
        if (prompts.join(',') !== 'core,foreman,construction' || CERES_STAGE[0] !== worker)
          throw Error('Workers must remain staged until construction unlocks their slots');
        if (!worksiteBuildHtml(id, staged, BOARD.plots[0]).includes('Your staged workers wait')) throw Error('Missing construction wait status');
        plot = {...plot, is_construction: false, capacity: {powered_slots: 10}};
        if ((await advanceStagedBuildings(id, () => 'next-run')).length) throw Error('Staffing failed after unlock');
        if (prompts[3] !== 'worker' || CERES_STAGE.length || CERES_STAGED_WORKSITES.has(id))
          throw Error('The remaining worker should sign once its slot is unlocked');
      })().catch(error => { console.error(error); process.exitCode = 1; });
    """, entry=ENTRY.with_name("checkout.js"))


def test_changes_refreshes_the_plot_before_reviewing_building_costs():
    run_in_module_context(r"""
      (async () => {
        const id = 'plot';
        const stale = {deed_uid: id, is_power_core_staked: true, workers: [], capacity: {powered_slots: 1}};
        const live = {...stale, workers: [{asset_ref: 'foreman', slot: 1, foreman_cap: 5000}]};
        const plan = {kind: 'building', target: 'mill', targetLabel: 'Mill', level: 1, construction: {bib: 1}};
        BOARD = {player: 'alice', plots: [stale]};
        S.CERES_CHECKOUT_OPEN = true;
        CERES_STAGED_WORKSITES.set(id, plan);
        if (buildingPlanState(id, plan).ready)
          throw Error('A saved boxed build must wait for the live plot before enabling its signature');
        let expanded = false;
        fetch = async (path, options) => {
          if (path !== '/api/plots/plot/expand' || options.method !== 'POST') throw Error('Expected live refresh');
          expanded = true;
          return {ok: true, json: async () => live};
        };
        readStagedBuildingQuote = async (_id, _plan, {retryForeman}) => {
          if (!expanded || !retryForeman) throw Error('Quote must follow the live Foreman read');
          return {requires_foreman: false, construction_ready: true};
        };
        await checkStagedBuildingCosts();
        if (!buildingPlanState(id, plan).ready || !worksiteBuildHtml(id, plan).includes('Next signature · Build Mill'))
          throw Error('A live Foreman should unlock the reviewed construction automatically');
        if (worksiteBuildHtml(id, plan).includes('Check live plot')) throw Error('No manual plot refresh');
      })().catch(error => { console.error(error); process.exitCode = 1; });
    """, entry=ENTRY.with_name("checkout.js"))


def test_confirmed_foreman_can_wait_for_a_stale_quote_without_a_cost_warning():
    run_in_module_context(r"""
      (async () => {
        const id = 'plot';
        const live = {deed_uid:id, is_power_core_staked:true, capacity:{powered_slots:1},
          workers:[{asset_ref:'foreman', slot:1, foreman_cap:5000}]};
        const build = {kind:'building', target:'mill', targetLabel:'Mill', level:1, construction:{}};
        const stale = {requires_foreman:true, construction_ready:false,
          construction_blockers:['Stake an eligible Foreman before starting construction.'],
          material_funding:[{symbol:'GRAIN', shortfall:0}], dec_funding:{ready:true, shortfall:0}};
        BOARD = {player:'alice', plots:[live]};
        S.CERES_CHECKOUT_OPEN = true;
        CERES_STAGED_WORKSITES.set(id, build);
        fetch = async () => ({ok:true, json:async () => live});
        readStagedBuildingQuote = async () => stale;
        await refreshStagedBuildingCosts(id);
        const waiting = worksiteBuildHtml(id, build, live);
        if (build.awaitingPrerequisite !== 'foreman' || buildingPlanState(id, build).ready ||
            !waiting.includes('Waiting for the game to update the plot') ||
            waiting.includes('Blocked:') || waiting.includes('is-blocked'))
          throw Error('A stale Foreman quote must wait without misreporting a cost blocker');
        readStagedBuildingQuote = async () => ({construction_ready:true, requires_foreman:false});
        await refreshStagedBuildingCosts(id);
        if (!buildingPlanState(id, build).ready)
          throw Error('The confirmed quote should enable the next signature');
        if (waitingForForemanQuote(live, [], {...stale, material_funding:[{symbol:'GRAIN', shortfall:5}]}))
          throw Error('Actual shortages must remain visible');
        if (!constructionFundingBlocker({construction_ready:false, material_funding:[{symbol:'GRAIN', shortfall:5}]}).includes('short'))
          throw Error('A confirmed material shortage must still block signing');
      })().catch(error => { console.error(error); process.exitCode = 1; });
    """, entry=ENTRY.with_name("checkout.js"))


def test_foreman_rank_uses_capacity_then_level_and_preserves_input():
    run_in_module_context(r"""
      const workers = [
        {asset_ref: 'regular', slot: 1, level: 10, foreman_cap: null},
        {asset_ref: 'weaker', slot: 3, level: 10, foreman_cap: 35000},
        {asset_ref: 'rank-two', slot: 4, level: 5, foreman_cap: 40000},
        {asset_ref: 'top', slot: 6, level: 7, foreman_cap: 40000},
        {asset_ref: 'unowned', slot: 8, level: 10, foreman_cap: 100000, is_owned: false},
      ];
      const row = {workers};
      if (strongestBuildingForeman(row, workers).asset_ref !== 'top') throw Error('Best Foreman was not chosen');
      const ranked = [...workers].sort((a, b) => compareBuildingForemen(row, a, b));
      if (ranked.slice(0, 3).map(worker => worker.slot).join(',') !== '6,4,3') throw Error('Foreman ordering is wrong');
      if (workers.map(worker => worker.slot).join(',') !== '1,3,4,6,8') throw Error('Live slots were reordered');
    """, entry=ENTRY.with_name("building-preview.js"))


def test_boxed_upgrade_reaches_hiveauth_and_preserves_a_real_dec_shortfall():
    run_in_module_context(r"""
      (async () => {
        BOARD = {player: 'alice', plots: []};
        const plot = {deed_uid: 'mill'};
        const build = {construction: {bldg_type: 'mill', target_level: 2, bib: 3}};
        const ops = [['custom_json', {id: 'sm_construct_building'}]];
        const ready = {construction_ready: true, account: 'alice', key_tier: 'Posting',
          chunks: [{operations: ops}], dec_funding: {minimum: 45000, staked: 45000,
            top_up: 0, available: 21883.101, shortfall: 0, ready: true}};
        const shortfall = {construction_ready: false, construction_blockers: [], chunks: [],
          dec_funding: {...ready.dec_funding, staked: 0, top_up: 45000, available: 44875.5,
            shortfall: 124.5, ready: false}};
        let quote = shortfall;
        let walletCalls = 0;
        readStagedBuildingQuote = async () => quote;
        registerReview = async () => ({actionId: 'review'});
        requestSignatureThroughGate = async (account, operations, _onResponse, authority, envelope, metadata) => {
          walletCalls += 1;
          if (account !== 'alice' || operations !== ops || authority !== 'Posting'
            || envelope != null || metadata.actionId !== 'review') throw Error('Wrong HiveAuth handoff');
          return {txId: 'confirmed-upgrade', submitted: Promise.resolve()};
        };
        confirmAction = async ({txId}) => ({state: txId === 'confirmed-upgrade' ? 'confirmed' : 'pending'});
        refreshConfirmedPlot = async () => {};
        let confirmationShown = false;
        setConfirmationBannerState = (_title, _detail, _tone, options) => {
          confirmationShown = options.phase === 'confirmed' && options.txId === 'confirmed-upgrade';
        };
        try {
          await signStagedBuilding(plot, build, () => {}, 'run');
          throw Error('An underfunded build must stop before signing');
        } catch (error) {
          if (error.message !== 'Need 124.5 more DEC in your wallet before signing.') throw error;
        }
        if (walletCalls || build.pendingOperations) throw Error('Underfunded build reached signing');
        if (buildingDecShortfallMessage(shortfall.dec_funding) !== 'Need 124.5 more DEC in your wallet before signing.')
          throw Error('Changes should display the exact DEC blocker before signing');
        quote = ready;
        const state = await signStagedBuilding(plot, build, () => {}, 'run');
        if (state !== 'confirmed' || !build.confirmed || walletCalls !== 1 || !confirmationShown)
          throw Error('The confirmed boxed upgrade should advance after one wallet request');
      })().catch(error => { console.error(error); process.exitCode = 1; });
    """, entry=ENTRY.with_name("worksite.js"))


def test_construction_quote_retries_a_foreman_blocker_after_live_stake():
    run_in_module_context(r"""
      (async () => {
        const build = {construction: {bib: 1}};
        let requests = 0;
        fetch = async () => ({ok: true, json: async () => ({requires_foreman: ++requests === 1})});
        if ((await readStagedBuildingQuote('mill', build, {retryForeman: true})).requires_foreman || requests !== 2)
          throw Error('Retry the contradictory quote after the game catches up');
        requests = 0;
        if (!(await readStagedBuildingQuote('mill', build)).requires_foreman || requests !== 1)
          throw Error('Keep a genuine missing-Foreman blocker');
      })().catch(error => { console.error(error); process.exitCode = 1; });
    """, entry=ENTRY.with_name("worksite.js"))


def test_checkout_keeps_a_submitted_move_visible_without_a_pp_estimate():
    run_in_module_context(r"""
      const entry = {deed_uid: 'plot', group_id: 'worker', slot_index: 0,
        asset_ref: 'worker', action: 'stake', txId: 'submitted', broadcast_at: '2026-12-19',
        _asset_name: 'Worker'};
      const model = buildChangesModel([entry], () => null);
      const groups = checkoutGroups(model, new Map());
      const [move] = groups.get('plot').items;
      if (move.status !== 'working' || move.entry !== entry)
        throw Error('A missing estimate cannot hide a submitted worker move');
    """, entry=ENTRY.with_name("checkout.js"))


def test_work_order_refusal_stays_visible_after_wallet_submission():
    run_in_module_context(r"""
      (async () => {
        const note = {textContent: ''};
        const overlay = {hidden: false, dataset: {deedUid: 'foundry'},
          querySelector: selector => selector === '[data-building-preview-note]' ? note : null};
        document.getElementById = () => overlay;
        const row = {deed_uid: 'foundry', plot: '41-7-15'};
        const operations = [['custom_json', {id: 'sm_place_work_order', json: '{}'}]];
        const quote = {key_tier: 'Active', account: 'alice', order_ready: true, chunks: [{operations}]};
        BUILDING_ACTION_REVIEW = {row, body: {action: 'place'}, payload: quote, actionId: 'review'};
        fetchBuildingPreview = async () => quote;
        showOrderFunding = () => true;
        requestBroadcastThroughGate = async () => ({txId: 'signed-order'});
        const progress = [];
        setOrderSigningProgress = (_overlay, step, title, detail, tone) => { progress.push({step, title, detail, tone}); };
        confirmAction = async () => ({
          state: 'refused', result: {op_outcomes: [{outcome: 'refused', error: 'Rejected by the game'}]},
        });
        let globalBanner = false;
        setConfirmationBannerState = () => { globalBanner = true; };
        updateOrderCosts = () => {};
        await confirmBuildingOperation(row);
        if (!progress.some(step => step.title.includes('Order sent')) || overlay.hidden || globalBanner
            || progress.at(-1)?.detail !== 'Rejected by the game' || progress.at(-1).tone !== 'bad')
          throw Error('A refused work order should remain visible in the order form');
      })().catch(error => { console.error(error); process.exitCode = 1; });
    """, entry=ENTRY.with_name("worksite.js"))


_UPGRADE = r"""
        const id = 'plot';
        let plot = {deed_uid: id, plot: '41-7-15', is_power_core_staked: true, is_construction: false,
          capacity: {powered_slots: 10}, workers: [{asset_ref: 'foreman', slot: 1, foreman_cap: 40000}],
          building: {name: 'Runology Tower', shorthand: 'tower', level: 2}};
        const build = {kind: 'building', target: 'tower', targetLabel: 'Runology Tower III', level: 3, construction: {},
          building: {name: 'Runology Tower', shorthand: 'tower', level: 3}};
        const move = (slot, extra = {}) => ({deed_uid: id, group_id: 'worker', slot_index: slot, action: 'stake',
          asset_ref: `worker-${slot}`, ...extra});
        const short = {construction_ready: false, material_funding: [{symbol: 'WOOD', required: 5000, shortfall: 900}], dec_funding: {ready: true, shortfall: 0}};
"""


def test_an_upgrade_does_not_hold_back_workers_for_slots_that_are_already_open():
    run_in_module_context(_UPGRADE + r"""
      const open = move(3), locked = move(12);
      const waits = (entry, row = plot, plan = build) => waitsForBuilding(entry, row, plan, [entry]);
      if (waits(open)) throw Error('The tower stands: an open slot can be used now');
      if (!waits(locked)) throw Error('A slot of the new level waits for the upgrade');
      if (waits({...open, group_id: 'totem', slot_index: 0})) throw Error('A Totem needs no upgrade either');
      if (!waits(open, {...plot, is_construction: true})) throw Error('Wait while the plot is being built on');
      if (!waits(open, plot, {...build, pendingOperations: []})) throw Error('Wait while the upgrade signature is checked');
      if (!waits(open, {...plot, building: null})) throw Error('A new building still comes first');
      if (!waits(open, {...plot, building: {...plot.building, shorthand: 'mill'}})) throw Error('So does a different building');
      // What the upgrade itself needs stays until it is signed.
      if (!waits({...open, slot_index: 0, action: 'unstake', asset_ref: 'foreman'})) throw Error('Keep the Foreman');
      if (!waits({...open, slot_index: 0, action: 'replace', evict_asset_ref: 'foreman'})) throw Error('Do not replace the Foreman');
      if (!waits({...open, group_id: 'power_core', action: 'unstake'})) throw Error('Keep the power');
      if (stagedBuildingPhase(plot, build, [open]).phase !== 'build') throw Error('The upgrade remains its own next step');
      // Without a Power Core an Energized worker powers the building.
      const energized = {asset_ref: 'energy', slot: 2, land_abilities: [['ENERGIZED', 1]]}, plain = {asset_ref: 'plain', slot: 3, land_abilities: []};
      const lit = {...plot, is_power_core_staked: false, is_energized: true, workers: [...plot.workers, energized, plain]};
      const out = (ref, asset) => ({...open, slot_index: 1, action: 'unstake', asset_ref: ref, _previous_asset: asset});
      if (!waits(out('energy'), lit)) throw Error('Keep the Energized worker');
      if (!waits(out('energy', energized), {...lit, workers: plot.workers})) throw Error('Also when the screen already draws it as removed');
      if (!waits({...open, slot_index: 1, action: 'replace', evict_asset_ref: 'energy'}, lit)) throw Error('Do not replace it');
      const blank = {asset_ref: 'energy', slot: 2, land_abilities: []};
      if (!waits(out('energy', blank), {...lit, workers: [...plot.workers, blank]})) throw Error('Keep a worker when no source of the power is known');
      if (waits(out('plain', plain), lit)) throw Error('Another worker may go');
      if (waits(out('energy', energized), {...lit, is_power_core_staked: true})) throw Error('With a Power Core it may go');
      if (!waits({...open, group_id: 'runi', slot_index: 0})) throw Error('Construction does not start beside a Runi');
      // What the upgrade still lacks is its own step, so the game is read again before the next one.
      const chief = {...open, slot_index: 4, asset_ref: 'chief', _asset: {foreman_cap: 9000}}, core = {...open, group_id: 'power_core', slot_index: 0, asset_ref: 'core'};
      const own = (entry, row, moves) => !readyBeforeUpgrade(entry, row, build, moves) && !waitsForBuilding(entry, row, build, moves);
      const bare = {...plot, workers: [plain]};
      if (!own(chief, bare, [open, chief]) || !readyBeforeUpgrade(open, bare, build, [open, chief])) throw Error('A missing Foreman is its own step');
      if (!own(core, {...plot, is_power_core_staked: false, is_energized: false}, [core])) throw Error('So is missing power');
    """, entry=ENTRY)


def test_workers_are_signed_while_the_upgrade_lacks_resources():
    run_in_module_context(r"""
      (async () => {
""" + _UPGRADE + r"""
        BOARD = {player: 'alice', plots: [plot]};
        S.CERES_CHECKOUT_OPEN = true;
        fetch = async path => {
          if (!String(path).startsWith('/api/plots/plot')) throw Error('Unexpected request: ' + path);
          return {ok: true, json: async () => ({...plot})};
        };
        const freshRow = freshRowForWorksiteSigning;
        updateMountedRow = renderCheckoutSurface = persistStagePlans = () => {};
        preparePlanCombineRun = async () => ({choice: 'without', reviews: []});
        readStagedBuildingQuote = async () => short;
        signStagedBuilding = async () => { throw Error('The upgrade must not reach the wallet'); };
        const open = move(3), locked = move(12);
        CERES_STAGE.push(open, locked);
        CERES_STAGED_WORKSITES.set(id, build);
        if (checkoutSignableEntries().map(entry => entry.asset_ref).join() !== 'worker-3') throw Error('Only the open slot can be signed');
        requestOperationPreview = async () => CERES_PREVIEWS.set(CERES_PORTFOLIO_KEY, {payload: {chunks: [{}]}});
        let prompts = 0;
        confirmOperationBroadcast = async target => {
          if (target.scope !== 'portfolio') throw Error('The workers belong to the common signature');
          prompts += 1;
          CERES_STAGE.splice(CERES_STAGE.indexOf(open), 1);
        };
        const lock = {action: 'lock'};
        STAGED_PLOT_LOCKS.set('other', lock);
        freshRowForWorksiteSigning = async (uid, options) => uid === 'other' ? {deed_uid: uid} : freshRow(uid, options);
        let locks = 0;
        signPlotLockReview = async () => { locks += 1; };
        const result = await confirmCheckoutWithWorksites();
        if (!result.ok) throw Error('A short upgrade is not a failed signature: ' + result.reason);
        if (prompts !== 1 || CERES_STAGE.length !== 1 || CERES_STAGE[0] !== locked) throw Error('Sign the open slot once and keep the rest');
        if (locks !== 1) throw Error('A short upgrade must not hold back changes on other plots');
        if (!CERES_STAGED_WORKSITES.has(id) || build.fundingQuote !== short) throw Error('The upgrade stays staged with its reason');
        const card = worksiteBuildHtml(id, build, plot);
        if (!card.includes('Construction materials are short')) throw Error('Say why the upgrade waits');
      })().catch(error => { console.error(error); process.exitCode = 1; });
    """, entry=ENTRY.with_name("checkout.js"))


def test_a_funded_upgrade_is_signed_after_the_workers_and_before_the_foreman_leaves():
    run_in_module_context(r"""
      (async () => {
""" + _UPGRADE + r"""
        const energized = {asset_ref: 'energy', slot: 2, land_abilities: [['ENERGIZED', 1]]};
        plot = {...plot, is_power_core_staked: false, is_energized: true, workers: [...plot.workers, energized]};
        const other = {deed_uid: 'other', plot: '41-7-16', capacity: {powered_slots: 5}, workers: []};
        BOARD = {player: 'alice', plots: [plot, other]};
        S.CERES_CHECKOUT_OPEN = true;
        fetch = async () => ({ok: true, json: async () => ({...plot})});
        updateMountedRow = renderCheckoutSurface = persistStagePlans = () => {};
        preparePlanCombineRun = async () => ({choice: 'without', reviews: []});
        readStagedBuildingQuote = async () => ({construction_ready: true, material_funding: [], dec_funding: {ready: true, shortfall: 0}});
        const steps = [];
        signStagedBuilding = async (row, plan) => { steps.push('upgrade'); plan.confirmed = true; plan.txId = 'tx'; return 'confirmed'; };
        const open = move(3);
        const energyOut = move(1, {action: 'unstake', asset_ref: 'energy', _previous_asset: energized});
        // The Foreman is staged to another plot: it leaves this one only after the upgrade.
        const chiefAway = {...move(0), deed_uid: 'other', asset_ref: 'foreman', _source_deed_uid: id, _asset: {foreman_cap: 40000}};
        CERES_STAGE.push(open, energyOut, chiefAway);
        CERES_STAGED_WORKSITES.set(id, build);
        const signable = () => checkoutSignableEntries().map(entry => `${entry.action} ${entry.asset_ref}`).join();
        if (signable() !== 'stake worker-3') throw Error('Only the open slot goes first: ' + signable());
        if (stageSetAside(chiefAway) !== 'needed') throw Error('Say that the building there needs it');
        requestOperationPreview = async () => CERES_PREVIEWS.set(CERES_PORTFOLIO_KEY, {payload: {chunks: [{}]}});
        confirmOperationBroadcast = async () => { steps.push(signable()); CERES_STAGE.splice(CERES_STAGE.indexOf(open), 1); };
        const result = await confirmCheckoutWithWorksites();
        if (!result.ok || steps.join(' > ') !== 'stake worker-3 > upgrade') throw Error(`${result.reason} ${steps.join(' > ')}`);
        if (stageSetAside(chiefAway) !== 'elsewhere') throw Error('Once the upgrade is signed the Foreman may leave');
      })().catch(error => { console.error(error); process.exitCode = 1; });
    """, entry=ENTRY.with_name("checkout.js"))


def test_the_plot_window_signs_the_open_slot_beside_the_upgrade():
    run_in_module_context(r"""
      (async () => {
""" + _UPGRADE + r"""
        BOARD = {player: 'alice', plots: [plot]};
        fetch = async () => ({ok: true, json: async () => ({...plot})});
        updateMountedRow = renderCheckoutSurface = persistStagePlans = () => {};
        preparePlanCombineRun = async () => ({choice: 'without', reviews: []});
        readStagedBuildingQuote = async () => short;
        signStagedBuilding = async () => { throw Error('Materials are short'); };
        const open = move(3);
        CERES_STAGE.push(open);
        CERES_STAGED_WORKSITES.set(id, build);
        requestOperationPreview = async () => CERES_PREVIEWS.set(id, {payload: {chunks: [{}]}});
        let prompts = 0;
        confirmOperationBroadcast = async () => { prompts += 1; CERES_STAGE.splice(0, 1); };
        await confirmCheckoutWithWorksites({deedUid: id});
        if (prompts !== 1 || CERES_STAGE.length || !CERES_STAGED_WORKSITES.has(id)) throw Error('Sign the worker once and keep the upgrade');
      })().catch(error => { console.error(error); process.exitCode = 1; });
    """, entry=ENTRY.with_name("checkout.js"))


def test_a_card_the_upgrade_needs_is_not_signed_away_from_the_other_plot():
    run_in_module_context(r"""
      (async () => {
""" + _UPGRADE + r"""
        const other = {deed_uid: 'other', plot: '41-7-16', capacity: {powered_slots: 0}, workers: [], staking_facts: {}};
        BOARD = {player: 'alice', plots: [plot, other]};
        updateMountedRow = renderCheckoutSurface = persistStagePlans = () => {};
        preparePlanCombineRun = async () => ({choice: 'without', reviews: []});
        const core = {deed_uid: 'other', group_id: 'power_core', slot_index: 0, action: 'stake', asset_ref: 'core',
          _asset_name: 'Power Core', _source_deed_uid: id, _asset: {name: 'Power Core'}};
        const worker = {...move(1), deed_uid: 'other'};
        CERES_STAGE.push(core, worker);
        CERES_STAGED_WORKSITES.set(id, build);
        if (stageSetAside(core) !== 'needed' || stageSetAside(worker) !== 'power' || checkoutSignableEntries().length)
          throw Error('The Power Core stays, and the worker waits for it');
        let asked = 0;
        requestOperationPreview = async () => { asked += 1; };
        confirmOperationBroadcast = async () => { throw Error('Nothing may reach the wallet'); };
        const result = await confirmCheckoutWithWorksites({deedUid: 'other'});
        if (result.ok || asked || !result.reason.includes('Power Core has to stay on plot 041-07-015')) throw Error('Say why this plot waits: ' + result.reason);
        // Finished elsewhere, but still staged here: nothing is needed any more.
        plot.building.level = 3;
        if (stageSetAside(core) === 'needed') throw Error('The upgrade is finished');
        plot.building.level = 2;
        CERES_STAGED_WORKSITES.delete(id);
        if (stageSetAside(core) || stageSetAside(worker)) throw Error('Without the upgrade both can be signed');
        // A new building on the source plot needs its power just the same.
        CERES_STAGED_WORKSITES.set(id, {...build, level: 1});
        plot.building = null;
        if (stageSetAside(core) !== 'needed') throw Error('A new building needs it too');
      })().catch(error => { console.error(error); process.exitCode = 1; });
    """, entry=ENTRY.with_name("checkout.js"))


def test_the_plot_preview_leaves_out_a_card_another_plot_needs():
    source = (ENTRY.with_name("operations.js")).read_text(encoding="utf-8")
    assert "!entry._plan_invalid_reason && !['needed', 'sent'].includes(stageSetAside(entry))" in source
