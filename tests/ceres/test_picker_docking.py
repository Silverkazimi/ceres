""" browser-free guards for measured docking and separate worker slots."""

from pathlib import Path
import runpy
import pytest

from .vm_context import run_in_module_context
from .probe_ir9840_occupied_equipment import check_occupied_equipment
from .probe_ir9840_fill_completion import check_fill_completion, check_fill_detail_boundaries
from .probe_ir9840_phone_return import check_phone_return

ROOT = Path(__file__).parents[2]
STATIC = ROOT / "ceres" / "static"


@pytest.mark.parametrize("kind,page,sheet_y,reduced,cancel", [
    ("choice", 206, 0, False, False),
    ("choice", 0, 0, True, False),
    ("back", 206, 73, False, False),
    ("back", 0, 0, True, False),
    ("choice", 206, 0, False, True),
])
def test_phone_return_waits_for_closed_native_geometry(kind, page, sheet_y, reduced, cancel):
    check_phone_return(kind, page, sheet_y, reduced, cancel)


@pytest.mark.parametrize("family", ["runi", "totem", "title"])
def test_occupied_equipment_phone_choice_restores_roster_and_trigger(family):
    check_occupied_equipment(family)


@pytest.mark.parametrize("scenario", ["worker", "equipment", "collapse"])
def test_phone_multi_worker_fill_completion_restores_original_roster(scenario):
    check_fill_completion(scenario)


def test_phone_fill_detail_survives_failed_stage_and_unrelated_retarget():
    check_fill_detail_boundaries()


def test_building_goal_docks_the_power_core_above_the_worker_tiles():
    run_in_module_context(r"""
      let tileTop = 500;
      window.scrollY = 250;
      const tile = offset => ({ getBoundingClientRect: () => ({ top: tileTop + offset, height: 40, width: 40 }) });
      const host = { querySelectorAll: () => [tile(0), tile(-12)], querySelector: () => null };
      document.querySelector = selector => selector.startsWith('tr.expand-row') ? host : null;
      const goal = buildingPickerScrollGoal('building');
      if (goal !== 728) throw new Error(`expected measured goal 728, got ${goal}`);
      window.scrollY = goal;
      tileTop = 22;
      if (buildingPickerScrollGoal('building') !== goal) throw new Error('docked tiles are not stable');
      document.querySelector = () => null;
      if (buildingPickerScrollGoal('building') !== null) throw new Error('missing plot must cancel docking');
    """, entry=STATIC / "table.js")


def test_building_scene_uses_matching_official_art_and_terrain_layer():
    run_in_module_context(r"""
      for (const name of ['Foundry', 'Runology Tower']) {
        const layers = editorSceneLayers({deed_uid:'fixture-building', terrain:'Caldera', plot_status:'natural',
          worksite_type:name, building:{name}});
        const slug = name.toLowerCase().replace(/ /g, '_');
        if (!layers.worksite?.endsWith(`/land/land199/buildings/${slug}.webp?r=20260914a`))
          throw new Error(`wrong official art for ${name}: ${layers.worksite}`);
        if (!layers.terrain?.includes('/terrain-backgrounds/caldera_natural_build.webp'))
          throw new Error(`missing built terrain for ${name}: ${layers.terrain}`);
      }
    """, entry=STATIC / "art.js")


def test_open_picker_keeps_the_roster_before_candidates_and_preserves_art_scope():
    rows = (STATIC / "rows.js").read_text(encoding="utf-8")
    editor = (STATIC / "editor.js").read_text(encoding="utf-8")
    css = (STATIC / "ceres.css").read_text(encoding="utf-8")
    phone_css = (STATIC / "mobile-plot.css").read_text(encoding="utf-8")
    assert "anchor.after(region);" in rows
    assert "editor.inert = focused && !buildingPicker;" in rows
    assert "sheet.classList.toggle('is-picker-focused', focused);" in rows
    assert "${buildingDetails}${foremanWarning}${inlinePicker}${notices}" in editor
    assert "managedEditorArt = false;" in editor
    assert "<details class=\"building-detail-disclosure\"" in editor
    assert "const buildingCapacity = !!renderRow.building && !!worker;" in editor
    assert "body.ir9830-building-picker :is(thead.table-head-sticky, tr.plot-row)" in css
    assert ".slot-group-controls > :not(.editor-change-badges)" in css
    assert "body.ir9830-building-picker .slot-editor > :is(.editor-band" not in css
    assert "slot-capacity-summary" not in editor
    assert "slot-batch" not in css
    assert "${renderRow.building ? ' is-building' : ''}" in editor
    assert ".has-building-roster > .mobile-plot-worksite-art" in phone_css


def test_completed_building_work_orders_live_in_the_shared_harvest_bar():
    run_in_module_context(r"""
      const row = {deed_uid: "tower", building: {name: "Runology Tower", level: 2, pp_per_hour: 42000}};
      const bar = harvestBarHtml(row, {workOrders: true});
      if (!bar.includes('harvest-bar is-quiet is-building') ||
          !bar.includes('data-slot-action="open-building-orders" data-deed-uid="tower"'))
        throw Error('building production or the work orders action is missing');
      const ordersButton = bar.match(/<button[^>]*harvest-bar-orders[^>]*>[\s\S]*?<\/button>/)?.[0];
      if (!ordersButton?.includes('data-control-mode="icon"') || !ordersButton.includes('data-control-density="header"') ||
          !ordersButton.includes('aria-label="Work orders"') || !ordersButton.includes('<svg') || ordersButton.includes('>Work orders<'))
        throw Error('The orders button should match the cog and retain an accessible name');
      if (harvestBarHtml(row).includes('open-building-orders') ||
          harvestBarHtml(row, {workOrders: true, planning: true}).includes('open-building-orders'))
        throw Error('work orders escaped the live plot editor');
    """, entry=STATIC / "harvest-state.js")


def test_staged_upgrade_waits_for_future_worker_slots_without_a_no_power_badge():
    run_in_module_context(r"""
      const row = {deed_uid: 'mill', building: {name: 'Mill', level: 1, slots_total: 10},
        is_power_core_staked: true, capacity: {powered_slots: 10, potential_card_capacity: 10},
        workers: [{slot: 11, asset_ref: 'future', name: 'Future worker', base_pp: 1200}]};
      globalThis.ceresStagedWorksiteBuild = () => ({kind: 'building', building: {name: 'Mill', level: 2, slots_total: 20}});
      const move = {deed_uid: 'mill', group_id: 'worker', slot_index: 10, asset_ref: 'future', action: 'stake'};
      CERES_STAGE.push(move);
      const [workers] = editorGroups(row);
      if (workers.poweredCapacity !== 10 || workers.capacity !== 20) throw Error('A staged upgrade does not change live power');
      const staged = renderEditorTile(row, workers, 10, workers.slots[10]);
      if (!staged.includes('After upgrade') || staged.includes('Not powered')) throw Error('The future slot is waiting for the upgrade');
      CERES_STAGE.length = 0;
      const live = renderEditorTile(row, workers, 10, workers.slots[10]);
      if (!live.includes('Not powered') || live.includes('After upgrade')) throw Error('Keep genuine live power warnings');
    """, entry=STATIC / "editor.js")


def test_worker_content_drag_leaves_native_scrollbar_gestures_alone():
    run_in_module_context(r"""
      const handlers = {};
      document.addEventListener = (name, handler) => { handlers[name] = handler; };
      const row = {scrollWidth: 700, clientWidth: 300, clientHeight: 140, clientTop: 1, scrollLeft: 100,
        getBoundingClientRect: () => ({top: 20, left: 0}), closest: () => row, classList: {add() {}, remove() {}},
        matches: () => false, querySelectorAll: () => [], children: []};
      const down = {target: row, pointerType: 'mouse', isPrimary: true, button: 0, clientX: 100, pointerId: 1};
      const move = {pointerId: 1, clientX: 120, preventDefault() {}};
      bindHorizontalDrag('.slot-grid');
      handlers.pointerdown({...down, clientY: 165});
      handlers.pointermove(move);
      if (row.scrollLeft !== 100) throw Error('Content dragging must leave the scrollbar alone');
      handlers.pointerdown({...down, clientY: 100});
      handlers.pointermove(move);
      if (row.scrollLeft !== 80) throw Error('Mouse dragging on the worker content should still scroll');
    """, entry=STATIC / "horizontal-drag.js")


def test_all_plot_dock_and_work_orders_remain_separate():
    picker = (STATIC / "picker-actions.js").read_text(encoding="utf-8")
    rows = (STATIC / "rows.js").read_text(encoding="utf-8")
    assert "buildingDock = !mobile && Boolean(pickerPlotHost(row.deed_uid)?.querySelector('.slot-editor'))" in picker
    assert "mobileBuildingDock = mobile && Boolean(pickerPlotHost(row.deed_uid)?.querySelector('.slot-editor'))" in picker
    assert "anchor.after(region);" in rows
    assert "if (action.dataset.slotAction === 'open-building-orders') { openBuildingOrdersModal(row); return; }" in picker
    assert "else if (group.actionable && !pending?.txId && group.id !== 'power_core' && group.slots[index]) openPicker(row, group, index" in picker
    assert "const savedScroll = previousPicker?.deedUid === row.deed_uid" in picker
    assert "syncBuildingPickerChrome();" in rows
    assert "else syncBuildingPickerChrome();" in picker
    assert "document.body.classList.contains?.('ir9830-restoring')" in rows
    assert "if (!S.CERES_PICKER) releaseFillRunHeight();" in picker


def test_real_ordinary_open_and_equipment_continue_same_desktop_dock():
    run_in_module_context(r"""
      const classes = new Set();
      document.body.classList = {
        contains:n=>classes.has(n), add:n=>classes.add(n), remove:n=>classes.delete(n),
        toggle:(n,on)=>on?classes.add(n):classes.delete(n),
      };
      document.body.style = {minHeight:''};
      const chrome = {inert:false, contains:()=>false};
      const editor = {getBoundingClientRect:()=>({bottom:640})};
      const host = {querySelector:s=>s==='.slot-editor'?{}:s==='.editor-band'?editor:null};
      document.querySelectorAll = () => [chrome];
      document.querySelector = s => s.startsWith('tr.expand-row') ? host : null;
      document.getElementById = () => null;
      mobilePickerHost = () => null;
      pickerPlotHost = () => host;
      pickerElementFor = () => null;
      bloodlinePlotSubTypes = () => [];
      loadOccupantUpgrade = () => {};
      demandWorkerUpgradeOptions = () => {};
      updateMountedRow = () => {syncBuildingPickerChrome();};
      updatePickerRegion = () => {};
      fetchPickerPage = () => {};
      scrollRowUnderHeader = (_deed, options) => {options.onDone?.();};
      window.scrollY = 0;
      const row = {deed_uid:'ordinary',terrain:'Plains',worksite_type:'Grain Farm'};
      const worker = {id:'worker',label:'Workers',slots:Array(7).fill(null),actionable:true};
      const title = {id:'title',label:'Title',slots:[null],actionable:true};
      openPicker(row,worker,6,'stake');
      const first = S.CERES_PICKER;
      if (!first?.buildingDock || first.mobileBuildingDock || first.returnFocus.slotIndex!==6 ||
          first.savedScroll!==0 || !chrome.inert || !classes.has('ir9830-building-picker'))
        throw Error('ordinary worker failed to open docked with original slot and zero scroll');
      openPicker(row,title,0,'stake',null,[],{advance:true,chain:true});
      const next = S.CERES_PICKER;
      if (!next?.buildingDock || next.groupId!=='title' || next.returnFocus.slotIndex!==6 ||
          next.returnFocus.groupId!=='worker' || next.savedScroll!==0)
        throw Error('ordinary equipment continuation lost dock or origin');
      S.CERES_PICKER = null;
      syncBuildingPickerChrome();
      if (chrome.inert || classes.has('ir9830-building-picker'))
        throw Error('ordinary equipment close left page chrome inert');
    """, entry=STATIC / "picker-actions.js")


def test_real_ordinary_phone_equipment_continuation_keeps_native_return_state():
    run_in_module_context(r"""
      const classes=new Set();
      document.body.classList={contains:n=>classes.has(n),add:n=>classes.add(n),
        remove:n=>classes.delete(n),toggle:(n,on)=>on?classes.add(n):classes.delete(n)};
      document.body.style={minHeight:''};
      document.querySelectorAll=()=>[];
      const host={scrollTop:0,querySelector:s=>s==='.slot-editor'?{}:null};
      mobilePickerHost=()=>host;pickerPlotHost=()=>host;pickerElementFor=()=>null;
      bloodlinePlotSubTypes=()=>[];loadOccupantUpgrade=()=>{};demandWorkerUpgradeOptions=()=>{};
      updateMountedRow=()=>{syncBuildingPickerChrome();};updatePickerRegion=()=>{};fetchPickerPage=()=>{};
      window.scrollY=0;
      const row={deed_uid:'ordinary',terrain:'Plains'};
      openPicker(row,{id:'worker',label:'Workers',slots:Array(7).fill(null)},6,'stake');
      const first=S.CERES_PICKER;
      if(!first.mobileBuildingDock||first.buildingDock||first.savedScroll!==0||first.savedSheetScroll!==0||
          first.returnFocus.slotIndex!==6||!classes.has('ir9830-building-picker'))
        throw Error('ordinary phone worker did not acquire dock and return state');
      openPicker(row,{id:'totem',label:'Totem',slots:[null]},0,'stake',null,[],{advance:true,chain:true});
      const next=S.CERES_PICKER;
      if(!next.mobileBuildingDock||next.groupId!=='totem'||next.returnFocus.groupId!=='worker'||
          next.returnFocus.slotIndex!==6||next.savedScroll!==0||next.savedSheetScroll!==0)
        throw Error('ordinary phone equipment continuation lost original return state');
    """, entry=STATIC / "picker-actions.js")


def test_building_picker_suppresses_and_restores_page_chrome_on_both_tiers():
    run_in_module_context(r"""
      const classes = new Set();
      document.body.classList = {
        contains: name => classes.has(name),
        toggle: (name, on) => on ? classes.add(name) : classes.delete(name),
      };
      const nodes = [
        { inert: false, contains: child => child === focused },
        { inert: true, contains: () => false },
      ];
      let blurred = false, focusRestored = false;
      const focused = { blur: () => { blurred = true; } };
      document.activeElement = focused;
      document.querySelectorAll = () => nodes;
      document.querySelector = () => ({ focus: () => { focusRestored = true; } });
      const desktop = { buildingDock: true, mobileBuildingDock: false };
      S.CERES_PICKER = desktop;
      syncBuildingPickerChrome();
      if (!classes.has('ir9830-building-picker') || !nodes.every(n => n.inert) || !blurred)
        throw new Error('desktop open left chrome visible, interactive, or focused');
      S.CERES_PICKER = { buildingDock: false, mobileBuildingDock: true };
      syncBuildingPickerChrome();
      if (!classes.has('ir9830-building-picker') || !nodes.every(n => n.inert))
        throw new Error('phone retarget released chrome');
      S.CERES_PICKER = null;
      syncBuildingPickerChrome();
      if (classes.has('ir9830-building-picker') || nodes[0].inert || !nodes[1].inert)
        throw new Error('close did not restore original inert state');
      S.CERES_PICKER = desktop;
      syncBuildingPickerChrome();
      document.body.style = { minHeight: '1000px' };
      render(true);
      if (classes.has('ir9830-building-picker') || nodes[0].inert || document.body.style.minHeight !== '')
        throw new Error('dataset teardown did not restore chrome and page height');
      queueMicrotask(() => {
        if (focusRestored) throw new Error('stale focus callback ran after close');
      });
    """, entry=STATIC / "table.js")


def test_suppression_keeps_table_and_native_phone_context():
    css = (STATIC / "ceres.css").read_text(encoding="utf-8")
    rule = css.split("body.ir9830-building-picker :is(", 1)[1].split("}", 1)[0]
    for selector in ("header.board-header", ".controls-row", "#header", "#scroll-top"):
        assert selector in rule
    assert "visibility: hidden !important" in rule
    assert "display: none !important" in rule
    assert "pointer-events: none !important" in rule
    assert "#table-head-sticky" not in rule
    assert ".mobile-plot-sheet" not in rule


def test_mobile_building_back_and_escape_restore_page_and_sheet_scroll():
    # Escape reaches closeMobilePlotPicker() and the shared selection
    # closer. Exercise its real module body at a scrolled and a top-of-page open.
    run_in_module_context(r"""
      const classes = new Set(['ir9830-building-picker']);
      document.body.classList = {
        contains: name => classes.has(name),
        add: name => classes.add(name),
        remove: name => classes.delete(name),
        toggle: (name, on) => on ? classes.add(name) : classes.delete(name),
      };
      document.documentElement.classList.contains = name => name === 'ceres-lw-le-1279';
      const sheet = {hidden:false, dataset:{deedUid:'building'}};
      let focusCount = 0;
      const sheetBody = {scrollTo: ({top}) => { sheetBody.scrollTop = top; }, scrollTop:0,
        querySelector: selector => selector.includes('data-slot-index="19"') ?
          {focus: ({preventScroll}) => { if (!preventScroll) throw new Error('focus moved scroll'); focusCount++; }} : null};
      document.getElementById = id => id === 'mobile-plot-sheet' ? sheet :
        id === 'mobile-plot-sheet-body' ? sheetBody : null;
      document.querySelectorAll = () => [];
      window.matchMedia = () => ({matches:true});
      let frames = [];
      requestAnimationFrame = cb => { frames.push(cb); return frames.length; };
      const drain = () => { while (frames.length) frames.shift()(); };
      for (const saved of [480, 0]) {
        const calls = [];
        S.CERES_PICKER = {deedUid:'building', mobile:true, mobileBuildingDock:true,
          buildingDock:false, savedScroll:saved, savedSheetScroll:73,
          returnFocus:{groupId:'worker',slotIndex:19}};
        S.MOBILE_SLOT_DETAIL = null;
        window.scrollY = saved ? 0 : 240;
        document.body.style = {minHeight:'1400px'};
        window.scrollTo = ({top}) => {
          if (classes.has('ir9830-building-picker')) throw new Error('scrolled before chrome teardown');
          if (!document.body.style.minHeight) throw new Error('height released before scroll restore');
          calls.push(top);
          window.scrollY = top;
        };
        if (!closePlotPickerSelection('building')) throw new Error('selection did not close');
        drain();
        if (S.CERES_PICKER || window.scrollY !== saved || calls.at(-1) !== saved)
          throw new Error(`page scroll did not restore ${saved}`);
        if (sheetBody.scrollTop !== 73 || focusCount !== (saved === 480 ? 1 : 2) || document.body.style.minHeight !== '' ||
            classes.has('ir9830-restoring') || classes.has('ir9830-building-picker'))
          throw new Error('sheet scroll, height, or chrome leaked after close');
      }
    """, entry=STATIC / "picker-actions.js")


def test_mobile_renderless_close_and_nonbuilding_paths_keep_their_scroll_owner():
    run_in_module_context(r"""
      const classes = new Set(['ir9830-building-picker']);
      document.body.classList = {
        contains: name => classes.has(name),
        add: name => classes.add(name),
        remove: name => classes.delete(name),
        toggle: (name, on) => on ? classes.add(name) : classes.delete(name),
      };
      document.querySelectorAll = () => [];
      document.body.style = {minHeight:'1200px'};
      window.scrollY = 0;
      let scrolls = 0;
      window.scrollTo = () => { scrolls++; };
      S.CERES_PICKER = {deedUid:'building', mobile:true, mobileBuildingDock:true, savedScroll:480};
      if (!closePlotPickerSelection('building', {render:false}) || scrolls || S.CERES_PICKER)
        throw new Error('renderless sheet transition took over board scroll');
      S.CERES_PICKER = {deedUid:'desktop', buildingDock:true, mobile:false};
      document.body.style.minHeight = '1000px';
      classes.add('ir9830-building-picker');
      if (!closePlotPickerSelection('desktop', {render:false}) || S.CERES_PICKER ||
          classes.has('ir9830-building-picker') || document.body.style.minHeight)
        throw new Error('desktop plot close left the picker or page chrome active');
      if (classes.has('ir9830-building-picker') || document.body.style.minHeight !== '')
        throw new Error('renderless close left chrome or height held');
      S.CERES_PICKER = {deedUid:'ordinary', mobile:true, mobileBuildingDock:false, savedScroll:500};
      if (!closePlotPickerSelection('ordinary') || scrolls)
        throw new Error('ordinary worksite close changed page scroll');
      S.MOBILE_SLOT_DETAIL = {deedUid:'detail'};
      if (!closePlotPickerSelection('detail') || scrolls || S.MOBILE_SLOT_DETAIL)
        throw new Error('detail-only close changed page scroll');
    """, entry=STATIC / "picker-actions.js")


def test_phone_grid_choice_restores_both_scrolls_and_last_real_slot_focus():
    run_in_module_context(r"""
      const classes = new Set(['ir9830-building-picker']);
      document.body.classList = {
        contains: name => classes.has(name),
        add: name => classes.add(name),
        remove: name => classes.delete(name),
        toggle: (name, on) => on ? classes.add(name) : classes.delete(name),
      };
      document.body.style = {minHeight:'1400px'};
      document.documentElement.classList.contains = name => name === 'ceres-lw-le-1279';
      const sheet = {hidden:false, dataset:{deedUid:'building'}};
      let sheetTop = -1, focused = false;
      const body = {scrollTo: ({top}) => { sheetTop = top; }, querySelector: selector => {
        if (selector === '.slot-editor') return {inert:false};
        if (!selector.includes('data-group-id="worker"') || !selector.includes('data-slot-index="19"'))
          throw new Error('choice returned to the wrong real slot');
        return {focus: ({preventScroll}) => { focused = preventScroll; }};
      }};
      document.getElementById = id => id === 'mobile-plot-sheet' ? sheet :
        id === 'mobile-plot-sheet-body' ? body : null;
      document.querySelector = () => null;
      window.matchMedia = () => ({matches:true});
      window.scrollY = 350;
      let pageTop = -1;
      window.scrollTo = ({top}) => { pageTop = top; window.scrollY = top; };
      let frames = [];
      requestAnimationFrame = cb => { frames.push(cb); return frames.length; };
      updateMountedRow = () => {};
      const picker = {deedUid:'building', mobile:true, mobileBuildingDock:true,
        buildingDock:false, savedScroll:0, savedSheetScroll:0,
        returnFocus:{groupId:'worker',slotIndex:19}};
      S.CERES_PICKER = picker;
      closeGridPickerAfterChoice({deed_uid:'building'}, picker);
      if (S.CERES_PICKER || frames.length !== 1)
        throw new Error('choice did not schedule closed-layout restoration');
      while (frames.length) frames.shift()();
      if (pageTop !== 0 || sheetTop !== 0) throw new Error('choice did not restore saved zero scrolls');
      if (!focused || classes.has('ir9830-restoring') || document.body.style.minHeight !== '')
        throw new Error('choice did not restore slot focus or release layout hold');
    """, entry=STATIC / "picker-actions.js")


def test_occupied_building_phone_choice_clears_detail_before_roster_redraw():
    # The occupied tile opens a detail and a picker together. Exercise the real
    # mobile arranger during completion to check the roster stays interactive.
    run_in_module_context(r"""
      const classes = new Set(['ir9830-building-picker']);
      document.body.classList = {
        contains: n => classes.has(n), add: n => classes.add(n),
        remove: n => classes.delete(n), toggle: (n, on) => on ? classes.add(n) : classes.delete(n),
      };
      document.body.style = {minHeight:'1400px'};
      document.documentElement.classList.contains = n => n === 'ceres-lw-le-1279';
      const sheetClasses = new Set(['is-picker-focused']);
      const sheet = {hidden:false, dataset:{deedUid:'building'}, classList:{
        contains:n => sheetClasses.has(n), toggle:(n,on) => on ? sheetClasses.add(n) : sheetClasses.delete(n)}};
      const editor = {inert:true, classList:{contains:n => n === 'is-expanded-capacity'}};
      let slice = {}, details = 0, focused = false, focusSlot = -1;
      const order = [];
      const body = {scrollTop:0, scrollTo:({top})=>{body.scrollTop=top;}, querySelector:s=>{
        if (s === '.slot-editor') return editor;
        if (s === '.candidate-visible-slice') return slice;
        if (s.includes('.slot-tile')) {
          focusSlot = Number(s.match(/data-slot-index="(\d+)"/)[1]);
          return {focus:({preventScroll})=>{focused = preventScroll && !editor.inert;}};
        }
        return null;
      }};
      document.getElementById = id => id === 'mobile-plot-sheet' ? sheet : id === 'mobile-plot-sheet-body' ? body : null;
      document.querySelector = () => null;
      document.createElement = () => ({setAttribute:()=>{}, querySelector:()=>null, querySelectorAll:()=>[],
        appendChild:()=>{order.push('picker');}});
      const worksite = {isConnected:true, contains:node=>node===editor, after:()=>{}};
      MOBILE_PLOT_UID = 'building';
      appendMobileSlotDetails = () => { details++; order.push('details'); };
      updateMountedRow = () => { syncBuildingPickerChrome(); arrangeMobilePicker(sheet, body, worksite); };
      window.matchMedia = () => ({matches:true});
      let frames = [];
      requestAnimationFrame = cb => { frames.push(cb); return frames.length; };
      const drain = () => { while (frames.length) frames.shift()(); };
      window.scrollTo = (...args) => { window.scrollY = typeof args[0] === 'object' ? args[0].top : args[1]; };
      const row = {deed_uid:'building'};
      for (const [kind, page, sheetTop] of [['normal', 0, 0], ['planned', 350, 73], ['fill', 480, 27]]) {
        order.length = 0; details = 0; focused = false; slice = {};
        window.scrollY = page + 100; body.scrollTop = sheetTop + 10;
        const picker = {deedUid:'building', groupId:'worker', slotIndex:19, mobile:true, mobileBuildingDock:true,
          buildingDock:false, savedScroll:page, savedSheetScroll:sheetTop,
          returnFocus:{groupId:'worker',slotIndex:19}};
        S.CERES_PICKER = picker;
        S.MOBILE_SLOT_DETAIL = {deedUid:'building',groupId:'worker',slotIndex:19};
        arrangeMobilePicker(sheet, body, worksite); drain();
        if (order.join(',') !== 'picker' || details || editor.inert || !sheetClasses.has('is-picker-docked'))
          throw new Error(kind+' occupied entry hid the roster or inserted details');
        slice = null;
        if (kind === 'fill') closePickerAfterFill(row);
        else closeGridPickerAfterChoice(row, picker);
        drain();
        if (S.CERES_PICKER || S.MOBILE_SLOT_DETAIL || editor.inert || sheetClasses.has('is-picker-focused') ||
            window.scrollY !== page || body.scrollTop !== sheetTop || !focused || focusSlot !== 19)
          throw new Error(kind+' did not restore roster, scroll and source-slot focus');
      }
      // Detail-only browsing keeps its full panel; an unrelated detail is never cleared.
      S.MOBILE_SLOT_DETAIL = {deedUid:'building',groupId:'worker',slotIndex:19};
      slice = null; order.length = 0; details = 0;
      arrangeMobilePicker(sheet, body, worksite); drain();
      if (details !== 1 || order.join(',') !== 'details') throw new Error('detail-only browsing regressed');
      S.MOBILE_SLOT_DETAIL = {deedUid:'other',groupId:'worker',slotIndex:19};
      clearCompletedPickerDetail(row, {mobileBuildingDock:true,groupId:'worker',slotIndex:19});
      if (!S.MOBILE_SLOT_DETAIL) throw new Error('unrelated detail was cleared');
      S.MOBILE_SLOT_DETAIL = {deedUid:'building',groupId:'totem',slotIndex:0};
      clearCompletedPickerDetail(row, {mobileBuildingDock:true,groupId:'worker',slotIndex:19});
      if (S.MOBILE_SLOT_DETAIL?.groupId !== 'totem') throw new Error('other group detail was cleared');
      S.MOBILE_SLOT_DETAIL = {deedUid:'building',groupId:'worker',slotIndex:18};
      clearCompletedPickerDetail(row, {mobileBuildingDock:true,groupId:'worker',slotIndex:19});
      if (S.MOBILE_SLOT_DETAIL?.slotIndex !== 18) throw new Error('other slot detail was cleared');
    """, entry=STATIC / "picker-actions.js")


def test_ordinary_phone_arranger_and_choice_restore_native_sheet():
    run_in_module_context(r"""
      const classes = new Set(['ir9830-building-picker']);
      document.body.classList = {contains:n=>classes.has(n), add:n=>classes.add(n),
        remove:n=>classes.delete(n), toggle:(n,on)=>on?classes.add(n):classes.delete(n)};
      document.body.style = {minHeight:'1400px'};
      document.documentElement.classList.contains = n => n==='ceres-lw-le-1279';
      const sheetClasses = new Set(['is-picker-focused']);
      const sheet = {hidden:false,dataset:{deedUid:'ordinary'},classList:{
        contains:n=>sheetClasses.has(n),toggle:(n,on)=>on?sheetClasses.add(n):sheetClasses.delete(n)}};
      const editor={inert:true,classList:{contains:()=>false},after:()=>{}};
      let slice={}, details=0, focus=false;
      const body={scrollTop:0,scrollTo:({top})=>{body.scrollTop=top;},querySelector:s=>
        s==='.slot-editor'?editor:s==='.candidate-visible-slice'?slice:
        s.includes('.slot-tile')?{focus:({preventScroll})=>{focus=preventScroll&&!editor.inert;}}:null};
      document.getElementById=id=>id==='mobile-plot-sheet'?sheet:id==='mobile-plot-sheet-body'?body:null;
      document.querySelector=()=>null;
      document.createElement=()=>({setAttribute:()=>{},querySelector:()=>null,querySelectorAll:()=>[],appendChild:()=>{}});
      const worksite={isConnected:true,after:()=>{}};
      MOBILE_PLOT_UID='ordinary';
      appendMobileSlotDetails=()=>{details++;};
      updateMountedRow=()=>{syncBuildingPickerChrome();arrangeMobilePicker(sheet,body,worksite);};
      window.matchMedia=()=>({matches:true});
      let frames=[];requestAnimationFrame=cb=>{frames.push(cb);return frames.length;};
      window.scrollTo=({top})=>{window.scrollY=top;};
      const row={deed_uid:'ordinary'};
      for(const [page,sheetTop] of [[0,0],[320,41]]) {
        frames=[];slice={};details=0;focus=false;window.scrollY=99;body.scrollTop=88;
        const picker={deedUid:'ordinary',groupId:'worker',slotIndex:6,mobile:true,mobileBuildingDock:true,
          buildingDock:false,savedScroll:page,savedSheetScroll:sheetTop,
          returnFocus:{groupId:'worker',slotIndex:6}};
        S.CERES_PICKER=picker;
        S.MOBILE_SLOT_DETAIL={deedUid:'ordinary',groupId:'worker',slotIndex:6};
        arrangeMobilePicker(sheet,body,worksite);
        while(frames.length) frames.shift()();
        if(details||editor.inert) throw Error('ordinary phone hid the roster or inserted details');
        slice=null;closeGridPickerAfterChoice(row,picker);
        while(frames.length) frames.shift()();
        if(S.CERES_PICKER||S.MOBILE_SLOT_DETAIL||editor.inert||!focus||window.scrollY!==page||body.scrollTop!==sheetTop)
          throw Error('ordinary phone did not restore native sheet, scroll and slot focus');
      }
    """, entry=STATIC / "picker-actions.js")


def test_real_handler_worker_to_equipment_chain_restores_origin():
    # The source-state probe drives both real choose handlers and real mobile
    # arrangement across Runi, Totem and Title completion at zero/nonzero scroll.
    runpy.run_path(str(ROOT / "tests/ceres/probe_ir9830_chain_completion.py"))


def test_desktop_fill_chain_keeps_original_building_dock():
    run_in_module_context(r"""
      document.body.style = {minHeight:'1400px'};
      document.body.classList = {contains:()=>false};
      window.scrollY = 620;
      const host = {querySelector:()=>null};
      document.querySelector = s => s.startsWith('tr.expand-row') ? host : null;
      mobilePickerHost = () => null;
      pickerPlotHost = () => host;
      pickerElementFor = () => null;
      bloodlinePlotSubTypes = () => [];
      loadOccupantUpgrade = () => {};
      updateMountedRow = () => {};
      updatePickerRegion = () => {};
      fetchPickerPage = () => {};
      scrollRowUnderHeader = () => {};
      const row = {deed_uid:'building',building:{name:'Runology Tower'},terrain:'Caldera'};
      const source = {deedUid:'building',groupId:'worker',buildingDock:true,mobileBuildingDock:false,
        returnFocus:{groupId:'worker',slotIndex:19},savedScroll:0};
      S.CERES_PICKER = source;
      openPicker(row,{id:'totem',label:'Totem',slots:[null]},0,'stake',null,[],{advance:true,chain:true});
      const next = S.CERES_PICKER;
      if(next.groupId!=='totem'||!next.buildingDock||next.mobileBuildingDock||
        next.returnFocus.groupId!=='worker'||next.returnFocus.slotIndex!==19||next.savedScroll!==0)
        throw Error('desktop chain lost original dock or return state');
    """, entry=STATIC / "picker-actions.js")


def test_fill_next_fast_paths_keep_building_tiles_docked():
    run_in_module_context(r"""
      (async () => {
      document.body.style = {minHeight:'1400px'};
      const head = {getBoundingClientRect:()=>({height:44,bottom:44})};
      const selectedRow = {getBoundingClientRect:()=>({top:544-window.scrollY})};
      const header = {getBoundingClientRect:()=>({bottom:81})};
      const card = {dataset:{candidateIndex:'0'},querySelectorAll:()=>[],removeAttribute:()=>{},remove:()=>{}};
      const context = {};
      const slice = {remove:()=>{},querySelector:s=>s==='.picker-context'?context:card,querySelectorAll:()=>[]};
      const drawn = {replaceWith:()=>{}};
      let missing = false, redraws = 0, refreshed = 0;
      const host = {querySelector:s=>s==='.candidate-visible-slice' ? (redraws && missing ? null : redraws ? drawn : slice) : null,
        querySelectorAll: () => [{ getBoundingClientRect: () => ({top:510-window.scrollY, height:40, width:40}) }]};
      document.querySelector = s => s.startsWith('tr.expand-row') ? host : s.startsWith('tr.plot-row') ? selectedRow :
        s==='header.board-header'?header:s==='#table-head-sticky'?head:null;
      document.getElementById = id => id==='table-head-sticky'?head:null;
      window.matchMedia = () => ({matches:true});
      matchMedia = window.matchMedia;
      const dockCalls = [];
      scrollRowUnderHeader = (...args) => { dockCalls.push(args); };
      updateMountedRow = () => { redraws++; };
      updatePickerRegion = () => { refreshed++; };
      const row = {deed_uid:'building',terrain:'Caldera',worksite_type:'Runology Tower'};
      for (missing of [false, true]) {
        redraws = 0; refreshed = 0; dockCalls.length = 0; window.scrollY = 500;
        const group = {id:'worker',label:'Workers',actionable:true,slots:Array(20).fill({asset_ref:'held'})};
        group.slots[19] = null;
        editorGroups = () => [group];
        const picker = {deedUid:'building',groupId:'worker',buildingDock:true,mobile:false,
          candidates:[{asset_ref:'chosen'},{asset_ref:'remaining'}],total:2};
        S.CERES_PICKER = picker;
        // The chosen worker has already been locally staged into slot zero.
        if (!await advanceFillChain(row, 'worker', 0, {chosenIndex:0, wasStake:true}))
          throw new Error('fill-next did not retarget');
        if (picker.slotIndex !== 19 || picker.candidates.length !== 1 || picker.candidates[0].asset_ref !== 'remaining' ||
            dockCalls.length !== 1 || dockCalls[0][0] !== 'building' || dockCalls[0][1]?.buildingPicker !== true)
          throw new Error('fast-path docking/slot/candidate regression: '+JSON.stringify(dockCalls));
        const goal = buildingPickerScrollGoal('building');
        if (goal !== 500 || 510-goal !== 10)
          throw new Error('worker roster no longer docks below its top padding');
        if (missing && refreshed !== 1) throw new Error('missing-slice fallback skipped refresh');
      }
      })().catch(error => { console.error(error); process.exit(1); });
    """, entry=STATIC / "picker-actions.js")


def test_animated_restore_finishes_and_cancelled_lease_cannot_scroll_again():
    run_in_module_context(r"""
      const classes = new Set(['ir9830-building-picker']);
      document.body.classList = {
        contains: name => classes.has(name),
        add: name => classes.add(name),
        remove: name => classes.delete(name),
        toggle: (name, on) => on ? classes.add(name) : classes.delete(name),
      };
      document.querySelectorAll = () => [];
      window.matchMedia = () => ({matches:false});
      let frames = [];
      requestAnimationFrame = cb => { frames.push(cb); return frames.length; };
      const scrolls = [];
      window.scrollTo = ({top}) => { scrolls.push(top); window.scrollY = top; };
      for (const cancel of [false, true]) {
        frames = [];
        window.scrollY = 0;
        document.body.style = {minHeight:'1400px'};
        S.CERES_PICKER = {deedUid:'building', mobile:true, mobileBuildingDock:true,
          buildingDock:false, savedScroll:480};
        classes.add('ir9830-building-picker');
        if (!closePlotPickerSelection('building') || frames.length !== 1)
          throw new Error('nonreduced close did not lease animation');
        if (!classes.has('ir9830-restoring') || !document.body.style.minHeight)
          throw new Error('geometry hold ended before animation');
        const firstFrame = frames.shift();
        if (cancel) {
          S.CERES_PICKER = {deedUid:'reopened', mobile:true, mobileBuildingDock:true};
          cancelPlotViewportLease();
          const count = scrolls.length;
          firstFrame(performance.now() + 400);
          if (scrolls.length !== count || !document.body.style.minHeight)
            throw new Error('cancelled restore scrolled or released reopened picker room');
          S.CERES_PICKER = null;
          document.body.style.minHeight = '';
        } else {
          firstFrame(performance.now() + 400);
          if (window.scrollY !== 480 || document.body.style.minHeight !== '' ||
              classes.has('ir9830-restoring'))
            throw new Error('animated restore did not finish and release geometry');
        }
      }
    """, entry=STATIC / "picker-actions.js")
    picker = (STATIC / "picker-actions.js").read_text(encoding="utf-8")
    rows = (STATIC / "rows.js").read_text(encoding="utf-8")
    assert "if (document.body.classList.contains?.('ir9830-restoring')) {" in picker
    assert "cancelPlotViewportLease();" in picker
    assert "cancelPlotViewportLease(); // a selection restore must not outlive" in rows


def test_fill_next_only_opens_runi_for_available_cards():
    run_in_module_context(r"""
      (async () => {
        const row = {deed_uid: 'plot'};
        S.CERES_PICKER = {deedUid: row.deed_uid, generation: 1};
        editorGroups = () => [
          {id: 'worker', actionable: true, slots: [{asset_ref: 'worker'}]},
          {id: 'runi', actionable: true, slots: [null]},
          {id: 'totem', actionable: true, slots: [null]},
        ];
        unbindCountdowns = () => {};
        const opened = [];
        openPicker = (_row, group, _index, _mode, filters) => { opened.push({id: group.id, filters}); };
        const staked = {asset_ref: 'staked', source_deed_uid: 'another-plot', cooldown: {ready: true}};
        const cooling = {asset_ref: 'cooling', cooldown: {ready: false}};
        const ready = {asset_ref: 'ready', cooldown: {ready: true}};
        for (const [cards, expected] of [[[], 'totem'], [[staked, cooling], 'totem'], [[ready], 'runi']]) {
          fetch = async url => {
            if (!url.includes('bucket=idle') || url.includes('include_on_land=true') || url.includes('include_cooling=true'))
              throw Error('Availability must query ready idle Runis');
            return {ok: true, json: async () => ({candidates: cards})};
          };
          if (!await advanceFillChain(row, 'worker', 0) || opened.at(-1)?.id !== expected)
            throw Error('Fill Next picked the wrong next slot');
          if (expected === 'runi' && !opened.at(-1).filters.ready_now)
            throw Error('The Runi picker must show only available candidates');
        }
      })().catch(error => { console.error(error); process.exitCode = 1; });
    """, entry=STATIC / "picker-actions.js")
