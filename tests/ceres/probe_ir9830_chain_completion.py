"""Read-only VM reproduction of occupied-worker phone completion state."""
import sys
from pathlib import Path

CANDIDATE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(CANDIDATE))
from tests.ceres.vm_context import run_in_module_context

result = run_in_module_context(r"""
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
  const editor = {inert:true, classList:{contains: n => n === 'is-expanded-capacity'}};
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

  (async () => {
  handleUpgradeAction = async () => false;
  refreshStageImpactForRow = () => {};
  renderCheckoutSurface = () => {};
  stageToast = () => {};
  plannedPlacementReason = () => null;
  candidateDelta = () => 10;
  editorOccupant = candidate => ({...candidate});
  const row = {deed_uid:'building',plot:19,workers:[]};
  BOARD = {plots:[row]};
  const group = {id:'worker',label:'Workers',actionable:true,slots:Array(20).fill({asset_ref:'held'})};
  editorGroups = () => [group];
  let planWrites = [];
  boardPlanningStore = () => ({setPlacement:async value=>{planWrites.push(value);}});
  const drain = () => {while(frames.length) frames.shift()();};
  const makeDetail = () => ({deedUid:'building',groupId:'worker',slotIndex:19});
  const makePicker = () => ({deedUid:'building', groupId:'worker',slotIndex:19,mobile:true,mobileBuildingDock:true,
    buildingDock:false,savedScroll:0,savedSheetScroll:0,returnFocus:{groupId:'worker',slotIndex:19},
    viewMode:'grid',mode:'replace',filters:{keep_open:false},currentOccupant:{asset_ref:'old'},
    candidates:[{asset_ref:'replacement',name:'Synthetic worker',level:1}]});

  // All worker slots are occupied; each available equipment family is reached
  // through the real worker choose and fill advancement handlers.
  row.building={name:'Runology Tower'};
  planningBoardActive=()=>false;
  loadOccupantUpgrade=()=>{};fetchPickerPage=()=>{};updatePickerRegion=()=>{};
  const query=body.querySelector;
  body.querySelector=s=>s==='.slot-editor.is-expanded-capacity'?editor:query(s);
  const choice={dataset:{pickerAction:'choose',candidateIndex:'0'}};
  const click=()=>handleSlotEditorClick({target:{closest:s=>s==='[data-picker-action]'?choice:null},preventDefault:()=>{},stopPropagation:()=>{}});
  for (const [family,page,sheetTop] of [['runi',0,0],['totem',350,73],['title',480,27]]) {
    const equipment={id:family,label:family,actionable:true,slots:[null]};
    editorGroups=()=>[group,equipment];
    CERES_STAGE.length=0; row.workers=[];group.slots[19]={asset_ref:'old'};
    focusSucceeded=false;window.scrollY=page+100;body.scrollTop=sheetTop+10;
    const picker=makePicker();picker.filters.keep_open=true;
    picker.savedScroll=page;picker.savedSheetScroll=sheetTop;
    S.CERES_PICKER=picker;S.MOBILE_SLOT_DETAIL=makeDetail();selectionSlice={};
    arrangeMobilePicker(sheet,body,worksite);drain();
    await click();drain();
    if(S.CERES_PICKER?.groupId!==family||!S.CERES_PICKER.mobileBuildingDock||S.MOBILE_SLOT_DETAIL||
       S.CERES_PICKER.returnFocus?.slotIndex!==19||S.CERES_PICKER.savedScroll!==page||
       S.CERES_PICKER.savedSheetScroll!==sheetTop||editor.inert)
      throw Error(family+' transition lost original selection');
    S.CERES_PICKER.candidates=[{asset_ref:family+'-1',name:'Synthetic '+family}];
    selectionSlice=null;
    await click();drain();
    const result={family,pickerClosed:!S.CERES_PICKER,detail:S.MOBILE_SLOT_DETAIL,editorInert:editor.inert,
      rosterDocked:sheetClasses.has('is-picker-docked'),focusSucceeded,page:window.scrollY,sheet:body.scrollTop,
      stages:CERES_STAGE.map(s=>({group:s.group_id,slot:s.slot_index}))};
    console.log('CHAIN COMPLETION: '+JSON.stringify(result));
    if(!result.pickerClosed||result.detail||result.editorInert||result.rosterDocked||!result.focusSucceeded||
      result.page!==page||result.sheet!==sheetTop||result.stages.length!==2||
      result.stages[0].group!=='worker'||result.stages[0].slot!==19||
      result.stages[1].group!==family||result.stages[1].slot!==0)
      throw Error(family+' chain completion did not restore worker origin');
  }
  })().catch(error=>{console.error(error);process.exit(1);});
""", entry=CANDIDATE / 'ceres/static/picker-actions.js', check=False)
print(result.stdout)
if result.returncode:
    print(result.stderr)
    sys.exit(result.returncode)
