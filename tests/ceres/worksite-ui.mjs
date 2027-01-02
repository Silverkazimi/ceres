// Execute complete ES modules; mock only their browser/service dependencies.
import vm from 'node:vm';
import fs from 'node:fs';
import assert from 'node:assert/strict';
const base = 'ceres/static/';
const sources = Object.fromEntries(['worksite.js', 'building-preview.js', 'checkout.js'].map(n => [n, fs.readFileSync(base+n, 'utf8')]));
const names = new Map();
for (const source of Object.values(sources)) for (const match of source.matchAll(/(?:import|export)\s*\{([^}]+)\}\s*from\s*['"]\.\/([^'"]+)['"]/g)) {
  const set = names.get(match[2]) || new Set();
  match[1].split(',').forEach(n => set.add(n.trim().split(/\s+as\s+/)[0])); names.set(match[2], set);
}
const elements = new Map();
class Element {
  constructor() { this.dataset={}; this.children=new Map(); this.events={}; this.classList={toggle(){}}; this.innerHTML=''; }
  querySelector(sel) { if (!this.children.has(sel)) this.children.set(sel,new Element()); return this.children.get(sel); }
  querySelectorAll() { return []; }
  addEventListener(type, cb) { (this.events[type] ||= []).push(cb); }
  focus() {} setAttribute() {} scrollIntoView() {}
  replaceChildren() { this.innerHTML = ''; }
}
const document = {addEventListener(){}, getElementById: id => elements.get(id), createElement: () => new Element(), activeElement:null,
  body:{appendChild(el){elements.set(el.id,el);}}};
const target = {name:'Mill', level:1, shorthand:'mill', orders:[], construction:{}, discount:0, boost:1};
const target2 = {...target, name:'Foundry', shorthand:'foundry'};
const row = {deed_uid:'synthetic-deed', plot:'1', terrain:'Plains', building_targets:[target,target2], swap_targets:[], worksite_tc_cost:25};
const stage = [{deed_uid:row.deed_uid, group_id:'worker', action:'unstake', asset_ref:'synthetic-card'}];
const builds = new Map([[row.deed_uid,{target:'sps',timeCrystals:50}]]);
const previews = new Map([[row.deed_uid,{payload:JSON.parse(fs.readFileSync(process.argv[2],'utf8'))}]]);
let signed=0, prepared=0, fetched=[];
const state={};
let planning=false;
const plannedStructures=[];
const values = {
  boardPlanningActive:()=>planning, boardPlanningPlan:()=>({structures:{}}),
  boardPlanningStore:()=>({setStructure:async(deed,structure)=>{plannedStructures.push({deed,structure});}}),
  BOARD:{plots:[row], player:'sample'}, S:state, CURRENT_ROWS:[], esc:x=>String(x??''), num:x=>String(x??'—'),
  territoryCellHtml:()=>({cls:''}), stagedWorksiteBuild:()=>null, stagedEntriesForRow:()=>[],
  walletReady:()=>false, walletControlsHtml:()=>'', decorateResourceMentions:x=>x,
  CERES_STAGE:stage, CERES_STAGED_WORKSITES:builds, CERES_PREVIEWS:previews, STAGED_PLOT_LOCKS:new Map(),
  stageSetAside:()=>null, mintTransactionRunId:()=> 'synthetic-run',
  confirmOperationBroadcast:async()=>{ signed++; stage.length=0; builds.get(row.deed_uid).txId='synthetic-tx'; },
  prepareStagedWorksiteBuild:async()=>{prepared++; throw Error('duplicate worksite preparation');},
  readOrderPlans:()=>({goals:[], drafts:[], last:{}}), buildingOrderForm:()=>null,
  playerQueryAppend:x=>x, buildingArtPath:x=>x, ASSET_BASE:'assets',
};
const context=vm.createContext({document,window:{addEventListener(){}}, console, setTimeout, clearTimeout,
  fetch: async(url, options)=> {fetched.push({url, body:JSON.parse(options.body)}); return {ok:false,json:async()=>({detail:'test preview'})}; }});
const modules = new Map();
function make(name) {
  if(modules.has(name)) return modules.get(name);
  const mod = sources[name] ? new vm.SourceTextModule(sources[name],{context,identifier:name}) :
    new vm.SyntheticModule([...names.get(name)],function(){for(const key of names.get(name))this.setExport(key, key in values ? values[key] : ()=> '');},{context,identifier:name});
  modules.set(name,mod);
  return mod;
}
// Node links the whole graph itself, imports that lead back to an earlier module included.
async function get(name) {
  const mod=make(name);
  if(mod.status==='unlinked') await mod.link(spec=>make(spec.replace('./','')));
  return mod;
}
const worksite=await get('worksite.js'); await worksite.evaluate();
const building=modules.get('building-preview.js').namespace;
await worksite.namespace.openWorksiteModal(row);
const overlay=elements.get('worksite-modal-overlay');
assert.equal(overlay.hidden,false);
assert.match(overlay.querySelector('.worksite-modal-body').innerHTML,/Mill/);
assert.match(overlay.querySelector('.worksite-modal-body').innerHTML,/25 TC/);
building.previewBuildingPick(row,'Foundry',1);
await worksite.namespace.openWorksiteModal(row);
assert.match(overlay.querySelector('.worksite-modal-body').innerHTML,/Build Foundry · level 1/);
assert.match(overlay.querySelector('[data-worksite-sign]').innerHTML,/Build Foundry to level 1/);
assert.doesNotMatch(overlay.querySelector('[data-worksite-sign]').innerHTML,/data-l199-set/);
building.setBuildingPick(row,'Mill',1);
await worksite.namespace.openWorksiteModal(row);
assert.match(overlay.querySelector('.worksite-modal-body').innerHTML,/Remove the Mill plan/);
const click={target:{closest:selector=>selector.split(',').some(part=>part.trim()==='[data-building-preview]')?{}:null}};
for(const cb of overlay.events.click) cb(click);
await new Promise(r=>setTimeout(r,0));
assert.equal(fetched.at(-1).body.bldg_type,'mill');
building.clearBuildingPick(row);
await worksite.namespace.openWorksiteModal(row);
assert.doesNotMatch(overlay.querySelector('.worksite-modal-body').innerHTML,/Remove the Mill plan/);
const checkout=await get('checkout.js'); await checkout.evaluate();
const result=await checkout.namespace.confirmCheckoutWithWorksites({deedUid:row.deed_uid});
assert.equal(result.ok,true, result.reason);
assert.equal(signed,1); assert.equal(prepared,0);
console.log('worksite render, selection, construction request, and single-sign checkout passed');
// Exercise the actual browser request serializer too, so staged TC cannot disappear
// between the staging map and the Python preview input.
for (const key of Object.keys(sources)) delete sources[key];
sources['operations.js']=fs.readFileSync(base+'operations.js','utf8');
for(const match of sources['operations.js'].matchAll(/(?:import|export)\s*\{([^}]+)\}\s*from\s*['"]\.\/([^'"]+)['"]/g)) {
  const set=names.get(match[2])||new Set();
  match[1].split(',').forEach(n=>set.add(n.trim().split(/\s+as\s+/)[0]));names.set(match[2],set);
}
modules.clear();
const operations=await get('operations.js');await operations.evaluate();
await operations.namespace.requestOperationPreview(row);
assert.equal(fetched.at(-1).body.staged_worksites[0].time_crystals,50);
assert.equal(fetched.at(-1).body.staged_worksites[0].target,'sps');
console.log('browser request retains staged Time Crystals');
assert.match(overlay.querySelector('.worksite-modal-body').innerHTML, /data-worksite-section="current"/);
assert.match(overlay.querySelector('.worksite-modal-body').innerHTML, /data-worksite-section="options"/);
assert.match(overlay.querySelector('.worksite-modal-body').innerHTML, /ws-catalog-card[\s\S]*data-l199-building="Mill"[\s\S]*data-l199-building="Foundry"/);
assert.doesNotMatch(overlay.querySelector('.worksite-modal-body').innerHTML, /Work order symbol|l199-actions|style=/);
planning=true;
await worksite.namespace.openWorksiteModal(row);
assert.match(overlay.querySelector('[data-worksite-sign]').innerHTML,/Save in setup/);
assert.doesNotMatch(overlay.querySelector('[data-worksite-sign]').innerHTML,/Sign with|wallet/);
assert.match(overlay.querySelector('.worksite-modal-body').innerHTML,/Planned only; nothing is signed/);
assert.match(overlay.querySelector('.worksite-modal-body').innerHTML,/Building and level/);
planning=false;
console.log('unified worksite/building layout passed');
