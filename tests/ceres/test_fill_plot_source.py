from pathlib import Path

from .vm_context import run_in_module_context

ROOT = Path(__file__).parents[2]
FILL_JS = (ROOT / "ceres/static/fill-plot.js").read_text(encoding="utf-8")


def test_fill_proposal_carries_staged_worksite_and_plain_first_clear_prompt() -> None:
    assert FILL_JS.count("stagedStructureInput(M.deedUid)") >= 2
    assert "const buildingRules = building" in FILL_JS
    assert "Choose a worksite to start the build" in (ROOT / "ceres/fill_plot.py").read_text(encoding="utf-8")


def test_removing_proposed_worker_keeps_slot_empty_when_repricing_fails():
    run_in_module_context(r"""
      (async () => {
        BOARD = {generated_at: 'board-rev'};
        const removed = {group_id: 'worker', slot_index: 1, action: 'stake', asset_ref: 'removed'};
        Object.assign(M, {deedUid: 'mill', proposal: {moves: [removed]}, settings: defaults(), excluded: new Map()});
        render = () => {};
        fetch = async (_url, {body}) => {
          if (JSON.parse(body).price_moves.length) throw Error('The removed worker must not be repriced');
          return {ok: false, json: async () => ({})};
        };
        toggleExcluded('worker|1');
        await new Promise(resolve => setTimeout(resolve, 0));
        if (keptMoves().length || M.excluded.get('worker|1') !== removed || !M.pricingError || M.error)
          throw Error('A price failure must leave the empty slot and proposal visible');
      })().catch(error => { console.error(error); process.exitCode = 1; });
    """, entry=ROOT / "ceres/static/fill-plot.js")


def test_refill_passes_current_filters_and_keeps_other_proposal_slots():
    run_in_module_context(r"""
      (async () => {
        BOARD = {generated_at: 'board-rev'};
        const fixed = {group_id: 'worker', slot_index: 0, action: 'stake', asset_ref: 'fixed'};
        const removed = {group_id: 'worker', slot_index: 1, action: 'stake', asset_ref: 'removed'};
        const replacement = {...removed, asset_ref: 'replacement'};
        Object.assign(M, {deedUid: 'mill', proposal: {generated_at: 'board-rev', moves: [fixed, removed]},
          settings: {...defaults(), one_companion: true}, editionDraft: [12], excluded: new Map()});
        let prices = 0;
        repriceRemaining = async () => { prices++; };
        render = () => {};
        const number = value => ({value, valueAsNumber: Number(value), reportValidity: () => true});
        const form = {querySelector: selector => selector.includes('min_pp') ? number('200') : number('500')};
        overlay = () => ({querySelector: () => form});
        fetch = async (_url, {body}) => {
          const request = JSON.parse(body);
          if (request.refill_slot !== 1 || request.fixed_moves.length !== 1 || request.fixed_moves[0].asset_ref !== 'fixed' ||
              request.excluded_asset_refs[0] !== 'removed' || !request.settings.one_companion ||
              request.settings.min_pp !== 200 || request.settings.max_pp !== 500 || request.settings.editions[0] !== 12)
            throw Error('Refill must send the chosen slot, removed card, fixed moves, and active filters');
          return {ok: true, json: async () => ({moves: [replacement]})};
        };
        toggleExcluded('worker|1');
        if (keptMoves().length !== 1) throw Error('The removed worker should leave its slot empty');
        await refillWorkerSlot('worker|1');
        if (M.proposal.moves[0] !== fixed || M.proposal.moves[1] !== replacement || M.excluded.size || prices !== 2)
          throw Error('Refilling changed a fixed slot or failed to price the new proposal');
      })().catch(error => { console.error(error); process.exitCode = 1; });
    """, entry=ROOT / "ceres/static/fill-plot.js")
