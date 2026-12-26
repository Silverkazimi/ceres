""": live worksite presentation reads the stage used by Changes."""
from pathlib import Path
import subprocess

ROOT = Path(__file__).parents[2] / 'ceres' / 'static'


def run_node(source):
    result = subprocess.run(['node', '--input-type=module', '-e', source], cwd=ROOT, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr


def test_stage_target_and_undo_restore_plot_and_cell():
    helper = (ROOT / 'staged-worksite-view.js').read_text().split('// Read the live Changes store', 1)[1]
    helper = helper[helper.index('export function'):].replace('export ', '')
    building_source = (ROOT / 'building-preview.js').read_text()
    building_source = building_source[building_source.index('const picks = new Map()'):building_source.index('const ICON =')].replace('export ', '')
    cell = (ROOT / 'ws-build.js').read_text()
    cell = cell[cell.index('function worksiteOutputs'):cell.index('// One timer')].replace('export ', '')
    recipes = (ROOT / 'building-preview.js').read_text()
    recipes = recipes[recipes.index('export function buildingOutputSymbols'):recipes.index('export function buildingMakesHtml')].replace('export ', '')
    run_node(f'''
      import assert from 'node:assert/strict';
      const stages = new Map();
      globalThis.ceresStagedWorksiteBuild = uid => stages.get(uid) || null;
      const esc = x => String(x);
      const buildingLevelLabel = (name, level) => name + ' ' + ['', 'I', 'II', 'III'][level];
      const tipAttrs = model => model.items ? ' data-tip-items=' + JSON.stringify(model.items) : '';
      const tooltipIconPath = (_kind, name) => 'resources/' + name + '.svg';
      const BLUEPRINT_ICON_SRC = 'data:image/svg+xml,blueprint';
      const ORE_SYMBOLS = ['IRON','TIN','COPPER','RHODIUM','VANADIUM'];
      const buildingItemLabel = symbol => symbol;
      const buildingRecipeSymbol = recipe => recipe.symbol;
      const workOrderIconHtml = symbol => '<img alt="' + symbol + '">';
      const buildTip = () => ({{title:'Building'}});
      const TICK_SVG = '<svg></svg>';
      {helper}
      {building_source}
      {recipes}
      {cell}
      const row = {{deed_uid:'d',resource:'GRAIN',worksite_type:'Grain Farm',terrain:'Plains',pending_change:null}};
      assert.equal(stagedWorksitePresentation(row), null);
      assert.ok(!worksiteCellHtml(row).includes('ws-staged'));
      stages.set('d', {{target:'stone',targetLabel:'Quarry'}});
      const view = stagedWorksitePresentation(row);
      assert.deepEqual([view.label,view.from], ['Quarry','Grain Farm']);
      assert.equal(view.state, 'ready');
      assert.equal(stagedWorksiteArtRow(row).resource, 'stone');
      assert.match(worksiteCellHtml(row), /class="ws-staged"/);
      assert.match(worksiteCellHtml(row), /class="ws-staged-icon is-stage-ready"/);
      assert.doesNotMatch(worksiteCellHtml(row), /ws-staged-copy|<strong>/);
      assert.match(worksiteCellHtml(row), /aria-label="Staged Worksite Quarry from Grain Farm"/);
      assert.match(worksiteCellHtml(row), /Quarry/);
      stages.get('d').blockedReason = 'Waiting for power';
      assert.equal(stagedWorksitePresentation(row).state, 'blocked');
      assert.match(worksiteCellHtml(row), /class="ws-staged-icon is-stage-blocked"/);
      stages.get('d').txId = 'signed-tx';
      assert.equal(stagedWorksitePresentation(row).state, 'signed');
      assert.match(worksiteCellHtml(row), /class="ws-staged-icon is-stage-signed"/);
      assert.doesNotMatch(worksiteCellHtml(row), /is-stage-(ready|blocked)/);
      assert.match(worksiteCellHtml(row), /aria-label="Under construction Worksite/);
      row.pending_change = {{to:'stone',to_label:'Quarry',ready_at:'2000-01-01T00:00:00Z',stalled:false}};
      assert.match(worksiteCellHtml(row), /class="ws-build is-done"/);
      row.pending_change = null;
      stages.delete('d');
      assert.equal(stagedWorksitePresentation(row), null);
      assert.ok(!worksiteCellHtml(row).includes('ws-staged'));
      const building = {{name:'Sawmill',level:1,order_recipes:{{PLANK:{{}}}}}};
      row.building_targets = [building];
      assert.equal(setBuildingPick(row, 'Sawmill', 1), true);
      assert.match(worksiteCellHtml(row), /class="ws-staged"/);
      assert.match(worksiteCellHtml(row), /Sawmill/);
      assert.match(worksiteCellHtml(row), /aria-label="PLANK"/);
      assert.equal(stagedWorksiteArtRow(row).building, building);
      clearBuildingPick(row);
      assert.equal(stagedWorksitePresentation(row), null);
      globalThis.document = {{documentElement:{{dataset:{{land199:'true'}}}}}};
      assert.equal((worksiteCellHtml({{resource:'IRON'}}).match(/class="ws-output-icon"/g) || []).length, 5);
      const mill = {{name:'Mill',level:2,can_specialize:true,specializations:['KARNMIX','DREIDAK'],
        order_recipes:{{KARNMIX:{{}},DREIDAK:{{}},BREAD:{{}}}}}};
      const millCell = worksiteCellHtml({{building:mill}});
      assert.match(millCell, /aria-label="KARNMIX"/);
      assert.match(millCell, /aria-label="DREIDAK"/);
      assert.doesNotMatch(millCell, /BREAD/);
      const tower = worksiteCellHtml({{building: {{name:'Runology Tower',level:1,order_recipes:{{RESEARCH:{{}},'TOWER.L1':{{}}}}}}}});
      assert.match(tower, /aria-label="RESEARCH".*aria-label="Building blueprints"/);
      assert.ok(tower.includes(BLUEPRINT_ICON_SRC));
      assert.equal((tower.match(/class="ws-output-icon"/g) || []).length, 2);

    ''')


def test_editor_and_undo_paths_use_live_stage():
    editor = (ROOT / 'editor.js').read_text()
    picker = (ROOT / 'picker-actions.js').read_text()
    checkout = (ROOT / 'checkout.js').read_text()
    art = (ROOT / 'art.js').read_text()
    assert 'stagedWorksitePresentation(row)' in editor
    assert '${worksiteStageLabel}: ${esc(worksiteStage.label)}' in editor
    assert "worksiteStage?.canUndo" in editor
    assert 'editor-change-badges' in editor
    assert 'worksiteBadge' in editor
    assert 'editor-worksite-mark' in editor
    assert '${worksiteMarkHtml}</div></div>' in editor
    assert 'worksiteStageHtml' not in editor
    assert "editor-worksite-art${worksiteStage ? ' is-stage-ready' : ''}" not in editor
    assert 'worksiteArtGeometry(artRow)' in editor
    assert 'String(staged || incoming || row.resource ||' in art
    assert 'if (undone) updateMountedRow(checkoutAction.dataset.deedUid)' in picker
    assert '...worksiteDeeds' in checkout
    assert 'stagedStructureUndoHtml(row.deed_uid, worksiteStage.label, {' in editor
    assert "action.dataset.slotAction === 'undo-worksite-stage'" in picker
    assert "if (review.body.action === 'construct') clearBuildingPick(row)" in (ROOT / 'worksite.js').read_text()
    rows = (ROOT / 'rows.js').read_text()
    css = (ROOT / 'ceres.css').read_text()
    assert "plot-tile-art${worksiteStage ? ` is-stage-${worksiteStage.state}` : ''}" in rows
    assert 'stagedWorksiteArtRow(row, worksiteStage)' in rows
    assert 'plot-tile-worksite-stage' not in rows
    assert '.editor-worksite-mark' in css
    assert '.ws-staged-icon' in css
    assert '.editor-worksite-art.is-stage-ready::after' not in css
    assert '.ws-staged-icon.is-stage-blocked::after' in css
    assert '.ws-staged-icon.is-stage-ready' not in css
    assert '.plot-tile-art.is-stage-blocked::before' in css
    assert '@media (prefers-reduced-motion: reduce)' in css[css.index('.editor-worksite-mark'):css.index('.hm-scope')]


def test_worksite_stage_uses_existing_geometry_and_tokens():
    css = (ROOT / 'ceres.css').read_text()
    stage = css[css.index('.editor-band.is-staged-worksite'):css.index('.hm-scope')]
    assert '.editor-worksite-mark' in stage
    assert 'var(--art-fit)' in stage[stage.index('.editor-worksite-mark'):stage.index('.editor-worksite-mark.is-stage-blocked')]
    assert 'border: 1px dashed' not in stage
    # Ready is green, like a staged worker tile; only the mark itself sets that tone.
    assert stage.count('var(--ok)') == 1 and '.editor-worksite-mark.is-stage-ready { --stage-tone: var(--ok); }' in stage
    assert 'var(--danger)' in stage
    assert '.ws-staged-icon' in stage
    assert 'outline: 2px solid var(--stage-tone)' in stage
    assert 'padding:' not in stage[stage.index('.ws-staged {'):stage.index('.ws-staged-icon {')]
    assert 'stage-tile-outline 1.6s' in stage
    assert '.plot-tile-art.is-stage-blocked' in stage
    board = (ROOT / 'board.js').read_text()
    assert 'CERES_STAGED_WORKSITES.has(deedUid)' in board
    assert 'CERES_STAGED_WORKSITES.forEach((_, deedUid) => deeds.add(deedUid))' in board
    assert 'stagedWorksitePresentation(row)' in board


def test_staged_filter_counts_worksites_and_cards_once():
    helper = (ROOT / 'staged-worksite-view.js').read_text()
    helper = helper[helper.index('export function stagedStructureInput'):helper.index('export function stagedStructureUndoHtml')].replace('export ', '')
    board = (ROOT / 'board.js').read_text()
    board = board[board.index('export function plotHasStagedChange'):board.index('// Descending comparator')].replace('export ', '')
    run_node(f'''
      import assert from 'node:assert/strict';
      const buildingLevelLabel = (name, level) => name + ' ' + level;
      const CERES_STAGE = [];
      const CERES_STAGED_WORKSITES = new Map();
      const BOARD = {{plots: [
        {{deed_uid: 'worksite', worksite_type: 'Logging Camp'}},
        {{deed_uid: 'card'}},
        {{deed_uid: 'building', planned_building: {{name: 'Sawmill', level: 1}}}},
      ]}};
      globalThis.ceresStagedWorksiteBuild = uid => CERES_STAGED_WORKSITES.get(uid) || null;
      {helper}
      {board}
      assert.equal(stagedPlotCount(), 1);
      CERES_STAGED_WORKSITES.set('worksite', {{target: 'STONE', targetLabel: 'Quarry'}});
      assert.equal(stagedPlotCount(), 2);
      assert.equal(plotHasStagedChange('worksite'), true);
      CERES_STAGE.push({{deed_uid: 'worksite'}}, {{deed_uid: 'card'}});
      assert.equal(stagedPlotCount(), 3);
      assert.equal(plotHasStagedChange('card'), true);
      CERES_STAGED_WORKSITES.set('off-board', {{target: 'WOOD'}});
      assert.equal(stagedPlotCount(), 3);
    ''')
