""": live worksite presentation reads the stage used by Changes."""
from pathlib import Path
import subprocess

ROOT = Path(__file__).parents[2] / 'ceres' / 'static'


def run_node(source):
    result = subprocess.run(['node', '--input-type=module', '-e', source], cwd=ROOT, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr


def test_stage_target_and_undo_restore_plot_and_cell():
    helper = (ROOT / 'staged-worksite-view.js').read_text().replace('export ', '')
    building_source = (ROOT / 'building-preview.js').read_text()
    building_source = building_source[building_source.index('const picks = new Map()'):building_source.index('const ICON =')].replace('export ', '')
    cell = (ROOT / 'ws-build.js').read_text()
    cell = cell[cell.index('export function worksiteCellHtml'):cell.index('// One timer')].replace('export ', '')
    run_node(f'''
      import assert from 'node:assert/strict';
      const stages = new Map();
      globalThis.ceresStagedWorksiteBuild = uid => stages.get(uid) || null;
      const esc = x => String(x);
      const tipAttrs = () => '';
      const NO_TIP = {{title:''}};
      const ASSET_BASE = '/static/assets';
      const buildingArtPath = name => '/art/' + name;
      const resourceIconHtml = resource => '<img alt="' + resource + '">';
      const buildTip = () => ({{title:'Building'}});
      const TICK_SVG = '<svg></svg>';
      {helper}
      {building_source}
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
      assert.match(worksiteCellHtml(row), /Quarry<[/]strong><small>← Grain Farm/);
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
      const building = {{name:'Sawmill',level:1}};
      row.building_targets = [building];
      assert.equal(setBuildingPick(row, 'Sawmill', 1), true);
      assert.match(worksiteCellHtml(row), /class="ws-staged"/);
      assert.match(worksiteCellHtml(row), /Sawmill/);
      assert.equal(stagedWorksiteArtRow(row).building, building);
      clearBuildingPick(row);
      assert.equal(stagedWorksitePresentation(row), null);
    ''')


def test_editor_and_undo_paths_use_live_stage():
    editor = (ROOT / 'editor.js').read_text()
    picker = (ROOT / 'picker-actions.js').read_text()
    checkout = (ROOT / 'checkout.js').read_text()
    art = (ROOT / 'art.js').read_text()
    assert 'stagedWorksitePresentation(row)' in editor
    assert '${worksiteStageLabel}: ${esc(worksiteStage.label)}' in editor
    assert "worksiteStage.state !== 'signed'" in editor
    assert 'editor-change-badges' in editor
    assert 'worksiteBadge' in editor
    assert 'editor-worksite-mark' in editor
    assert '${worksiteMarkHtml}</div></div>' in editor
    assert 'worksiteStageHtml' not in editor
    assert "editor-worksite-art${worksiteStage ? ' is-stage-ready' : ''}" not in editor
    assert 'worksiteArtGeometry(artRow)' in editor
    assert 'String(staged || row.resource || incoming ||' in art
    assert 'if (undone) updateMountedRow(checkoutAction.dataset.deedUid)' in picker
    assert '...worksiteDeeds' in checkout
    assert 'data-slot-action=\"undo-worksite-stage\"' in editor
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
    assert '.ws-staged-icon:is(.is-stage-ready, .is-stage-blocked)::after' in css
    assert '.plot-tile-art:is(.is-stage-ready, .is-stage-blocked)::before' in css
    assert '@media (prefers-reduced-motion: reduce)' in css[css.index('.editor-worksite-mark'):css.index('.hm-scope')]


def test_worksite_stage_uses_existing_geometry_and_tokens():
    css = (ROOT / 'ceres.css').read_text()
    stage = css[css.index('.editor-band.is-staged-worksite'):css.index('.hm-scope')]
    assert '.editor-worksite-mark' in stage
    assert 'var(--art-fit)' in stage[stage.index('.editor-worksite-mark'):stage.index('.editor-worksite-mark.is-stage-ready')]
    assert 'border: 1px dashed' not in stage
    assert 'var(--ok)' in stage and 'var(--danger)' in stage
    assert '.ws-staged-icon' in stage
    assert 'outline: 2px solid var(--stage-tone)' in stage
    assert 'padding:' not in stage[stage.index('.ws-staged {'):stage.index('.ws-staged-icon {')]
    assert 'stage-tile-outline 1.6s' in stage
    assert '.plot-tile-art:is(.is-stage-ready, .is-stage-blocked)' in stage
    board = (ROOT / 'board.js').read_text()
    assert 'CERES_STAGED_WORKSITES.has(deedUid)' in board
    assert 'CERES_STAGED_WORKSITES.forEach((_, deedUid) => deeds.add(deedUid))' in board
    assert 'stagedWorksitePresentation(row)' in board


def test_staged_filter_counts_worksites_and_cards_once():
    helper = (ROOT / 'staged-worksite-view.js').read_text()
    helper = helper[:helper.index('export function stagedWorksiteArtRow')].replace('export ', '')
    board = (ROOT / 'board.js').read_text()
    board = board[board.index('export function plotHasStagedChange'):board.index('// Descending comparator')].replace('export ', '')
    run_node(f'''
      import assert from 'node:assert/strict';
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
