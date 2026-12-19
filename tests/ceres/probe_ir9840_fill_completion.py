"""Real phone detail and Choose path for multi-worker Fill completion."""
from pathlib import Path

from .vm_context import run_in_module_context

ROOT = Path(__file__).parents[2]
PREFIX = r"""
  const classes = new Set(['ir9830-building-picker']);
  document.body.classList = {
    contains: n => classes.has(n), add: n => classes.add(n),
    remove: n => classes.delete(n), toggle: (n, on) => on ? classes.add(n) : classes.delete(n),
  };
  document.body.style = {minHeight: '1400px'};
  document.documentElement.classList.contains = n => n === 'ceres-lw-le-1279';
  const sheetClasses = new Set(['is-picker-focused']);
  const sheet = {hidden:false, dataset:{deedUid:'building'}, classList:{
    contains:n => sheetClasses.has(n), toggle:(n,on) => on ? sheetClasses.add(n) : sheetClasses.delete(n)}};
  const editor = {inert:true, classList:{contains: n => false}};
  let detailPanels = 0, focusSucceeded = false, selectionSlice = null;
  const regionOrder = [];
  const body = {scrollTop:0, scrollTo:({top})=>{body.scrollTop=top;}, querySelector:selector => {
    if (selector === '.slot-editor') return editor;
    if (selector === '.candidate-visible-slice') return selectionSlice;
    if (selector.includes('.slot-tile')) return {focus:()=>{focusSucceeded = !editor.inert;}};
    return null;
  }};
  document.getElementById = id => id === 'mobile-plot-sheet' ? sheet : id === 'mobile-plot-sheet-body' ? body : null;
  document.querySelector = () => null;
  document.querySelectorAll = () => [];
  document.createElement = () => ({setAttribute:()=>{}, querySelector:()=>null, querySelectorAll:()=>[],
    appendChild:()=>{regionOrder.push('candidates');}});
  const worksite = {isConnected:true, contains:node=>node===editor, after:()=>{}};
  MOBILE_PLOT_UID = 'building';
  // Detail rendering is irrelevant to its lifetime; retain the real arranger.
  appendMobileSlotDetails = () => { detailPanels++; regionOrder.push('worker-details'); };
  updateMountedRow = () => { syncBuildingPickerChrome(); arrangeMobilePicker(sheet, body, worksite); };
  window.matchMedia = () => ({matches:true});
  window.scrollY = 350;
  window.scrollTo = (...args) => { window.scrollY = typeof args[0] === 'object' ? args[0].top : args[1]; };
  let frames = [];
  requestAnimationFrame = cb => { frames.push(cb); return frames.length; };

"""

BODY = r"""(async () => {
  handleUpgradeAction=async()=>false;
  refreshStageImpactForRow=()=>{};renderCheckoutSurface=()=>{};stageToast=()=>{};
  plannedPlacementReason=()=>null;candidateDelta=()=>10;editorOccupant=c=>({...c});
  planningBoardActive=()=>false;loadOccupantUpgrade=()=>{};fetchPickerPage=()=>{};
  updatePickerRegion=()=>{};demandWorkerUpgradeOptions=()=>{};bloodlinePlotSubTypes=()=>[];
  openBuildingOrdersModal=()=>{throw Error('orders opened');};
  let focusSelector = '';
  const originalQuery = body.querySelector;
  body.querySelector = s => s.includes('.slot-tile') ? {focus:({preventScroll}) => {
    focusSelector=s; focusSucceeded=preventScroll&&!editor.inert;
  }} : originalQuery(s);
  const row={deed_uid:'building',plot:19,terrain:'Plains',worksite_type:'Grain Farm',workers:[{asset_ref:'old-a',slot:1}]};
  BOARD={plots:[row],player:'synthetic_owner'};
  // The actual persisted worker preference survives the phone UI hiding its toggle.
  localStorage.setItem('ceres:picker-filters:v1:synthetic_owner',
    JSON.stringify({worker:{filters:{keep_open:true}}}));
  const worker={id:'worker',label:'Workers',actionable:true};
  const workerCount=__SCENARIO__ === 'collapse' ? 3 : 2;
  Object.defineProperty(worker,'slots',{get:()=>Array.from({length:workerCount},(_,i)=>
    row.workers.find(w=>w.slot===i+1)||null)});
  const groups=[worker];
  if (__SCENARIO__ === 'equipment') groups.push({id:'totem',label:'Totem',actionable:true,slots:[null]});
  editorGroups=()=>groups;
  CERES_STAGE.length=0;S.CERES_PICKER=null;S.MOBILE_SLOT_DETAIL=null;
  window.scrollY=320;body.scrollTop=41;selectionSlice={querySelector:()=>null};focusSucceeded=false;
  const drain=()=>{while(frames.length)frames.shift()();};
  const click=async dataset => handleSlotEditorClick({target:{closest:s=>
    s==='[data-slot-action]' ? (dataset.slotAction?{dataset}:null) :
    s==='[data-picker-action]' ? (dataset.pickerAction?{dataset}:null) : null},
    preventDefault:()=>{},stopPropagation:()=>{}});
  const choose=async uid => {
    const picker=S.CERES_PICKER;
    picker.candidates=[{asset_ref:uid,name:uid,level:1}];
    await click({pickerAction:'choose',candidateIndex:'0'});
    drain();
  };
  await click({slotAction:'mobile-details',deedUid:'building',groupId:'worker',slotIndex:'0'});
  drain();
  if(!S.CERES_PICKER?.mobileBuildingDock||S.CERES_PICKER.mode!=='replace'||
     !S.CERES_PICKER.filters.keep_open||editor.inert) throw Error('A did not open with saved Fill preference');
  await choose('worker-a');
  if(__EARLY__ && S.MOBILE_SLOT_DETAIL!==null) throw Error('A detail survived successful A selection');
  if(S.CERES_PICKER?.groupId!=='worker'||S.CERES_PICKER.slotIndex!==1||
     !S.CERES_PICKER.mobileBuildingDock||editor.inert||!sheetClasses.has('is-picker-focused')||
     S.CERES_PICKER.returnFocus.groupId!=='worker'||S.CERES_PICKER.returnFocus.slotIndex!==0||
     S.CERES_PICKER.savedScroll!==320||S.CERES_PICKER.savedSheetScroll!==41)
    throw Error('B advancement lost dock or A origin');
  if(__SCENARIO__ === 'collapse') {
    const card={dataset:{candidateIndex:'0'},style:{},classList:{add:()=>{}},
      querySelectorAll:()=>[],removeAttribute:()=>{},remove:()=>{},offsetHeight:20};
    const slice={querySelector:s=>s.includes('.candidate-card')?card:null,
      querySelectorAll:()=>[],remove:()=>{},replaceWith:()=>{}};
    selectionSlice=slice;
    matchMedia=window.matchMedia;
    await choose('worker-b');
    if(S.CERES_PICKER?.slotIndex!==2||!S.CERES_PICKER.chain||
       !S.CERES_PICKER.mobileBuildingDock||editor.inert) throw Error('in-place B to C collapse failed');
    selectionSlice=null;
    await choose('worker-c');
  } else {
    if(__SCENARIO__ === 'worker') selectionSlice=null;
    await choose('worker-b');
    if(__SCENARIO__ === 'equipment') {
      if(S.CERES_PICKER?.groupId!=='totem'||!S.CERES_PICKER.mobileBuildingDock||
         editor.inert||S.CERES_PICKER.returnFocus.slotIndex!==0)
        throw Error('equipment advance lost dock or A origin');
      selectionSlice=null;
      await choose('totem-0');
    }
  }
  drain();
  const staged=CERES_STAGE.map(s=>[s.group_id,s.slot_index,s.asset_ref]);
  const expected=__SCENARIO__ === 'equipment' ?
    [['worker',0,'worker-a'],['worker',1,'worker-b'],['totem',0,'totem-0']] :
    __SCENARIO__ === 'collapse' ?
    [['worker',0,'worker-a'],['worker',1,'worker-b'],['worker',2,'worker-c']] :
    [['worker',0,'worker-a'],['worker',1,'worker-b']];
  const result={pickerClosed:!S.CERES_PICKER,detail:S.MOBILE_SLOT_DETAIL,
    editorInert:editor.inert,rosterDocked:sheetClasses.has('is-picker-docked'),
    focusSucceeded,focusSelector,page:window.scrollY,sheet:body.scrollTop,staged};
  if(!result.pickerClosed||result.detail||result.editorInert||result.rosterDocked||
     !result.focusSucceeded||!result.focusSelector.includes('data-group-id="worker"')||
     !result.focusSelector.includes('data-slot-index="0"')||result.page!==320||result.sheet!==41||
     JSON.stringify(staged)!==JSON.stringify(expected)) throw Error(JSON.stringify(result));
})().catch(error=>{console.error(error);process.exit(1);});"""


def check_fill_completion(scenario, entry=None, *, check_early=True):
    assert scenario in {"worker", "equipment", "collapse"}
    return run_in_module_context(
        PREFIX + BODY.replace("__SCENARIO__", repr(scenario)).replace("__EARLY__", "true" if check_early else "false"),
        entry=entry or ROOT / "ceres/static/picker-actions.js",
    )

CONTROL = r"""(async () => {
  handleUpgradeAction=async()=>false;
  refreshStageImpactForRow=()=>{};renderCheckoutSurface=()=>{};stageToast=()=>{};
  plannedPlacementReason=()=>null;candidateDelta=()=>10;editorOccupant=c=>({...c});
  planningBoardActive=()=>false;loadOccupantUpgrade=()=>{};fetchPickerPage=()=>{};
  updatePickerRegion=()=>{};demandWorkerUpgradeOptions=()=>{};bloodlinePlotSubTypes=()=>[];
  const row={deed_uid:'building',plot:19,terrain:'Plains',worksite_type:'Grain Farm',
    workers:[{asset_ref:'old-a',slot:1}]};
  BOARD={plots:[row]};
  const worker={id:'worker',label:'Workers',actionable:true};
  Object.defineProperty(worker,'slots',{get:()=>[1,2].map(slot=>row.workers.find(w=>w.slot===slot)||null)});
  editorGroups=()=>[worker];
  CERES_STAGE.length=0;S.CERES_PICKER=null;S.MOBILE_SLOT_DETAIL=null;
  selectionSlice={querySelector:()=>null};
  const drain=()=>{while(frames.length)frames.shift()();};
  const click=async dataset => handleSlotEditorClick({target:{closest:s=>
    s==='[data-slot-action]' ? (dataset.slotAction?{dataset}:null) :
    s==='[data-picker-action]' ? (dataset.pickerAction?{dataset}:null) : null},
    preventDefault:()=>{},stopPropagation:()=>{}});
  await click({slotAction:'mobile-details',deedUid:'building',groupId:'worker',slotIndex:'0'});
  drain();
  const owned=S.MOBILE_SLOT_DETAIL;
  if(!owned||S.CERES_PICKER?.mode!=='replace') throw Error('A detail did not open');
  const realStageForSlot=stageForSlot;
  stageForSlot=()=>false;
  S.CERES_PICKER.candidates=[{asset_ref:'worker-a',name:'Worker A',level:1}];
  await click({pickerAction:'choose',candidateIndex:'0'});
  if(S.MOBILE_SLOT_DETAIL!==owned||S.CERES_PICKER?.slotIndex!==0||
     row.workers[0].asset_ref!=='old-a'||CERES_STAGE.length)
    throw Error('failed stage consumed A detail');
  stageForSlot=realStageForSlot;
  planningBoardActive=()=>true;
  boardPlanningStore=()=>({setPlacement:async()=>{throw Error('plan unavailable');}});
  await click({pickerAction:'choose',candidateIndex:'0'});
  if(S.MOBILE_SLOT_DETAIL!==owned||S.CERES_PICKER?.slotIndex!==0)
    throw Error('failed plan consumed A detail');
  planningBoardActive=()=>false;
  openPicker(row,worker,1,'stake');
  drain();
  if(S.MOBILE_SLOT_DETAIL!==owned) throw Error('retarget consumed A detail');
  S.CERES_PICKER.candidates=[{asset_ref:'worker-b',name:'Worker B',level:1}];
  await click({pickerAction:'choose',candidateIndex:'0'});
  drain();
  if(S.MOBILE_SLOT_DETAIL!==owned||CERES_STAGE.length!==1||
     CERES_STAGE[0].slot_index!==1||CERES_STAGE[0].asset_ref!=='worker-b')
    throw Error('unrelated A detail was consumed by B');
})().catch(error=>{console.error(error);process.exit(1);});"""


def check_fill_detail_boundaries():
    return run_in_module_context(PREFIX + CONTROL, entry=ROOT / "ceres/static/picker-actions.js")
