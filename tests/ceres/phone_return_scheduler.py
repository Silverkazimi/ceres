"""Batched-frame source model for the native phone picker return."""
from pathlib import Path
import json
from .vm_context import run_in_module_context

ROOT = Path(__file__).parents[2]
JS = r'''

(async()=>{
const cfg=__CFG__;
const classes=new Set();
document.body.classList={contains:n=>classes.has(n),add:n=>classes.add(n),remove:n=>classes.delete(n),toggle:(n,on)=>on?classes.add(n):classes.delete(n)};
document.documentElement.classList.contains=n=>n==='ceres-lw-le-1279';
window.innerHeight=844;
let now=0, frame=0, frames=[], transitionEnd=0, page=0, sheetTop=0, minHeight='', focusCount=0, focusCalls=0, scrollCalls=0;
let editor, tile, worksite, interrupted=false, redraws=0, pendingTimeout=null;
const nativeSetTimeout=setTimeout, nativeClearTimeout=clearTimeout;
setTimeout=(cb,ms)=>ms===30000?(pendingTimeout=cb,30000):nativeSetTimeout(cb,ms);
clearTimeout=(id)=>{if(id===30000)pendingTimeout=null;else nativeClearTimeout(id);};
const focusListeners=new Set();
document.addEventListener=(type,cb)=>{if(type==='focusin')focusListeners.add(cb);};
document.removeEventListener=(type,cb)=>{if(type==='focusin')focusListeners.delete(cb);};
const events=[];
const sheetClasses=new Set(['is-picker-focused']);
const progress=()=>sheetClasses.has('is-picker-focused')?0:cfg.reduced?1:Math.max(0,Math.min(1,1-(transitionEnd-now)/180));
const naturalPageHeight=()=>844+Math.round(206*progress());
const pageMax=()=>Math.max(naturalPageHeight(),parseFloat(minHeight)||0)-844;
const sheetMax=()=>Math.round(100*progress());
const clamp=()=>{page=Math.max(0,Math.min(page,pageMax()));sheetTop=Math.max(0,Math.min(sheetTop,sheetMax()));};
document.body.style={};Object.defineProperty(document.body.style,'minHeight',{get:()=>minHeight,set:v=>{minHeight=v;clamp();}});
Object.defineProperty(document.documentElement,'scrollHeight',{get:()=>Math.max(naturalPageHeight(),parseFloat(minHeight)||0)});
Object.defineProperty(window,'scrollY',{get:()=>page,set:v=>{page=v;clamp();}});
window.scrollTo=(...args)=>{scrollCalls++;page=typeof args[0]==='object'?args[0].top:args[1];clamp();};
performance.now=()=>now;
requestAnimationFrame=cb=>{frames.push(cb);return frames.length;};
const sheet={hidden:false,dataset:{deedUid:'plot'},classList:{contains:n=>sheetClasses.has(n),toggle:(n,on)=>{
 const was=sheetClasses.has(n);if(on)sheetClasses.add(n);else sheetClasses.delete(n);
 if(n==='is-picker-focused'&&was&&!on)transitionEnd=now+(cfg.reduced?0:180);
}},getAnimations:()=>now<transitionEnd?[{transitionProperty:'opacity',playState:'running'}]:[]};
const header={inert:false};
const body={querySelector:s=>{
 if(s==='.slot-editor')return editor;
 if(s==='.candidate-visible-slice')return null;
 if(s.includes('.slot-tile')){
  if(!s.includes('data-group-id="worker"')||!s.includes('data-slot-index="0"'))throw Error('wrong logical origin');
  return tile;
 }return null;
},scrollTo:({top})=>{scrollCalls++;sheetTop=top;clamp();}};
Object.defineProperties(body,{scrollTop:{get:()=>sheetTop,set:v=>{sheetTop=v;clamp();}},scrollHeight:{get:()=>844+sheetMax()}});
document.getElementById=id=>id==='mobile-plot-sheet'?sheet:id==='mobile-plot-sheet-body'?body:null;
document.querySelector=()=>null;document.querySelectorAll=()=>[header];
window.matchMedia=()=>({matches:cfg.reduced});
function rebuild(){
 events.push({event:'redraw',frame,now,activeWasCurrent:document.activeElement===tile});
 if(tile){tile.isConnected=false;if(document.activeElement===tile)document.activeElement=null;}
 if(worksite)worksite.isConnected=false;
 editor={inert:true,getBoundingClientRect:()=>({height:420*progress()})};
 const myEditor=editor;
 const node={isConnected:true,hidden:false,getClientRects:()=>node.hidden||sheet.hidden||sheetClasses.has('is-picker-focused')?[]:[{}],
 closest:()=>myEditor.inert?myEditor:null,
 focus:({preventScroll})=>{focusCalls++;if(node.isConnected&&node.getClientRects().length&&!myEditor.inert){
  if(!preventScroll)throw Error('focus would scroll');document.activeElement=node;focusCount++;events.push({event:'focus',frame,now,connected:node.isConnected});
 }}};
 tile=node;worksite={isConnected:true,after:()=>{}};redraws++;
}
MOBILE_PLOT_UID='plot';rebuild();document.activeElement=null;
updateMountedRow=()=>{if(typeof beforeMobilePickerSheetRender==='function')beforeMobilePickerSheetRender('plot');rebuild();syncBuildingPickerChrome();arrangeMobilePicker(sheet,body,worksite);if(typeof afterMobilePickerSheetRender==='function')afterMobilePickerSheetRender('plot');};
let finishImpact=null;
if(cfg.lateImpact)fetch=()=>new Promise((resolve,reject)=>{finishImpact=()=>cfg.impactReject?reject(Error('aborted')):resolve({ok:!cfg.impactError,json:async()=>({
 deed_uid:'plot',current_harvest:100,resulting_harvest:110,harvest_pp_delta:10,
 per_move:[{asset_ref:'review-worker',attributed_delta:10}]})});});
else refreshStageImpactForRow=()=>{};
handleUpgradeAction=async()=>false;renderCheckoutSurface=()=>{};stageToast=()=>{};
plannedPlacementReason=()=>null;candidateDelta=()=>10;editorOccupant=c=>({...c});planningBoardActive=()=>false;
openBuildingOrdersModal=()=>{throw Error('orders opened');};
const row={deed_uid:'plot',plot:19,terrain:'Plains',worksite_type:'Grain Farm',workers:[]};
BOARD={plots:[row],player:'synthetic_owner'};CERES_STAGE.length=0;
const group={id:'worker',label:'Workers',actionable:true,slots:[null]};editorGroups=()=>[group];
const picker={deedUid:'plot',groupId:'worker',slotIndex:0,mobile:true,mobileBuildingDock:true,
 savedScroll:cfg.page,savedSheetScroll:cfg.sheet,returnFocus:{groupId:'worker',slotIndex:0},
 candidates:[{asset_ref:'review-worker',name:'Review worker',level:1}],filters:{keep_open:false},mode:'stake',viewMode:'grid'};
S.CERES_PICKER=picker;syncBuildingPickerChrome();
if(!header.inert||!classes.has('ir9830-building-picker'))throw Error('open chrome not suppressed');
const original=tile;
if(cfg.kind==='choice'){
 const action={dataset:{pickerAction:'choose',candidateIndex:'0'}};
 await handleSlotEditorClick({target:{closest:s=>s==='[data-picker-action]'?action:null},preventDefault:()=>{},stopPropagation:()=>{}});
 if(CERES_STAGE.length!==1||CERES_STAGE[0].asset_ref!=='review-worker'||CERES_STAGE[0].slot_index!==0)throw Error('real Choose did not stage correct UID');
}else if(!closeMobilePickerSelection('plot'))throw Error('Back did not close');
if(original.isConnected)throw Error('redraw must replace the original node');
let callsAtInterrupt=0,focusAtInterrupt=0;
for(frame=1;frame<=45;frame++){
 now=frame*16;
 if(frame===25&&cfg.lateImpact&&!cfg.neverImpact){
  if(!finishImpact)throw Error('real stage-impact request did not start');
  if(!interrupted&&document.activeElement!==tile)throw Error('not focused before stage-impact completion');
  events.push({event:'impact-response',frame,now,activeIsCurrent:document.activeElement===tile});
  finishImpact();for(let i=0;i<8;i++)await Promise.resolve();
  if(CERES_STAGE_IMPACTS.get('plot')?.status!==((cfg.impactError||cfg.impactReject)?'unknown':'point'))throw Error('stage-impact response was not settled');
 }
 if(frame===5&&cfg.redraw)updateMountedRow('plot');
 if(cfg.midRedraw&&frame===20)updateMountedRow('plot');
 if(cfg.repeatRedraw&&(frame===26||frame===27))updateMountedRow('plot');
 if(frame===(cfg.interruptFrame||2)&&cfg.interrupt){
  interrupted=true;
  if(cfg.interrupt==='wheel')for(const cb of __listeners.wheel||[])cb({});
  else if(cfg.interrupt==='focus'){const other={isConnected:true};document.activeElement=other;for(const cb of focusListeners)cb({target:other});}
  else if(cfg.interrupt==='teardown'){
   closeMobilePickerSelection('plot',{render:false});sheet.hidden=true;tile.isConnected=false;cancelPlotViewportLease();
  }else if(cfg.interrupt==='reopen'){
   PICKER_RESTORE_EPOCH++;cancelPlotViewportLease();S.CERES_PICKER={...picker};syncBuildingPickerChrome();
  }
  callsAtInterrupt=scrollCalls;focusAtInterrupt=focusCalls;
 }
 if(frame===30&&cfg.neverImpact){if(!pendingTimeout)throw Error('missing bounded timeout');pendingTimeout();}
 const batch=frames;frames=[];for(const cb of batch)cb(now);clamp();
}
const result={...cfg,page,sheet:sheetTop,focusCount,focusCalls,scrollCalls,redraws,headerInert:header.inert,framesPending:frames.length,staged:CERES_STAGE.map(s=>s.asset_ref),activeIsCurrent:document.activeElement===tile,activeConnected:document.activeElement?.isConnected===true,impactStatus:CERES_STAGE_IMPACTS.get('plot')?.status,focusListeners:focusListeners.size,timerPending:!!pendingTimeout,events};
if(interrupted){
 if(scrollCalls!==callsAtInterrupt||focusCalls!==focusAtInterrupt)throw Error('late scroll/focus after interruption '+JSON.stringify(result));
 if(cfg.interrupt!=='reopen'&&(classes.has('ir9830-restoring')||minHeight))throw Error('cancel leaked restore state');
}else if(cfg.neverImpact){
 if(classes.has('ir9830-restoring')||minHeight||focusListeners.size||pendingTimeout||frames.length)throw Error('never-settled impact leaked owner '+JSON.stringify(result));
}else{
 if(page!==cfg.page||sheetTop!==cfg.sheet||focusCount!==(cfg.midRedraw?3:cfg.lateImpact?2:1)||document.activeElement!==tile||!tile.isConnected||header.inert||
  sheetClasses.has('is-picker-focused')||editor.inert||classes.has('ir9830-restoring')||minHeight||frames.length||focusListeners.size||pendingTimeout)throw Error('settled return failed '+JSON.stringify(result));
 // A later layout flush preserves exact closed offsets after removing the height reserve.
 clamp();if(page!==cfg.page||sheetTop!==cfg.sheet)throw Error('late clamp after release');
 // Invalid current targets must neither receive focus calls nor report success.
 const previousCalls=focusCalls;
 for(const state of ['disconnected','hidden','inert']){
  tile.isConnected=state!=='disconnected';tile.hidden=state==='hidden';editor.inert=state==='inert';
  if(restorePickerFocus(picker)||focusCalls!==previousCalls)throw Error('invalid focus accepted '+state);
 }
 tile.isConnected=true;tile.hidden=false;editor.inert=false;
}
console.log(JSON.stringify(result));
})().catch(e=>{console.error(e);process.exit(1);});
'''

def check_scheduler(cfg, entry=None):
    result = run_in_module_context(JS.replace("__CFG__", json.dumps(cfg)), entry=entry or ROOT / "ceres/static/picker-actions.js", extra_context_js="context.__listeners=__ceresListeners;", check=False)
    assert result.returncode == 0, (result.stderr or result.stdout)[-5000:]
    return json.loads(result.stdout.strip().splitlines()[-1])
