"""Actual occupied phone detail entry and choose action for ."""
import json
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
  body.querySelector = s => s.includes('.slot-tile') ? {focus:({preventScroll}) => { focusSelector=s; focusSucceeded=preventScroll&&!editor.inert; }} : originalQuery(s);
  const row={deed_uid:'building',plot:19,terrain:'Plains',worksite_type:'Grain Farm',workers:[]};
  BOARD={plots:[row]};
  const drain=()=>{while(frames.length)frames.shift()();};
  for(const family of [__FAMILY__]) {
    const group={id:family,label:family,actionable:true,slots:[{asset_ref:'old'}]};
    editorGroups=()=>[group];
    CERES_STAGE.length=0;S.CERES_PICKER=null;S.MOBILE_SLOT_DETAIL=null;
    window.scrollY=320;body.scrollTop=41;selectionSlice={};focusSucceeded=false;
    const action={dataset:{slotAction:'mobile-details',deedUid:'building',groupId:family,slotIndex:'0'}};
    await handleSlotEditorClick({target:{closest:s=>s==='[data-slot-action]'?action:null},preventDefault:()=>{},stopPropagation:()=>{}});
    drain();
    if(!S.CERES_PICKER?.mobileBuildingDock||S.CERES_PICKER.groupId!==family||editor.inert)
      throw Error('failed to open actual occupied '+family);
    S.CERES_PICKER.candidates=[{asset_ref:family+'-replacement',name:'Synthetic '+family,level:1}];
    S.CERES_PICKER.filters.keep_open=false;
    selectionSlice=null;
    const choice={dataset:{pickerAction:'choose',candidateIndex:'0'}};
    await handleSlotEditorClick({target:{closest:s=>s==='[data-picker-action]'?choice:null},preventDefault:()=>{},stopPropagation:()=>{}});
    drain();
    const result={family,pickerClosed:!S.CERES_PICKER,detail:S.MOBILE_SLOT_DETAIL,
      editorInert:editor.inert,rosterDocked:sheetClasses.has('is-picker-docked'),focusSucceeded,focusSelector,
      page:window.scrollY,sheet:body.scrollTop,
      stages:CERES_STAGE.map(s=>({group:s.group_id,slot:s.slot_index,uid:s.asset_ref}))};
    result.pass=result.pickerClosed&&!result.detail&&!result.editorInert&&!result.rosterDocked&&
      result.focusSucceeded&&result.focusSelector.includes('data-group-id=\"'+family+'\"')&&result.focusSelector.includes('data-slot-index=\"0\"')&&result.page===320&&result.sheet===41&&result.stages.length===1&&
      result.stages[0].group===family&&result.stages[0].slot===0&&result.stages[0].uid===family+'-replacement';
    if (!result.pass) throw Error(JSON.stringify(result));
  }
})().catch(error=>{console.error(error);process.exit(1);});"""


def check_occupied_equipment(family, entry=None):
    assert family in {"runi", "totem", "title"}
    js = PREFIX + BODY.replace("__FAMILY__", json.dumps(family))
    return run_in_module_context(js, entry=entry or ROOT / "ceres/static/picker-actions.js")
