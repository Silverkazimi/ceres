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
  focus() {} setAttribute() {} scrollIntoView() {} replaceChildren() { this.innerHTML=''; }
}
const document = {getElementById: id => elements.get(id), createElement: () => new Element(), activeElement:null, addEventListener(){},
  body:{appendChild(el){elements.set(el.id,el);}}};
const target = {name:'Mill', level:1, shorthand:'mill', orders:[], construction:{}, discount:0, boost:1};
const target2 = {...target, name:'Foundry', shorthand:'foundry'};
const row = {deed_uid:'synthetic-deed', plot:'1', terrain:'Plains', building_targets:[target,target2], swap_targets:[], worksite_tc_cost:25};
const stage = [{deed_uid:row.deed_uid, group_id:'worker', action:'unstake', asset_ref:'synthetic-card'}];
const builds = new Map([[row.deed_uid,{target:'sps',timeCrystals:50}]]);
const previews = new Map([[row.deed_uid,{payload:JSON.parse(fs.readFileSync(process.argv[2],'utf8'))}]]);
let signed=0, prepared=0, fetched=[];
const state={};
const values = {
  BOARD:{plots:[row], player:'sample'}, S:state, CURRENT_ROWS:[], esc:x=>String(x??''), num:x=>String(x??'—'),
  territoryCellHtml:()=>({cls:''}), stagedWorksiteBuild:()=>null, stagedEntriesForRow:()=>[],
  walletReady:()=>false, walletControlsHtml:()=>'', decorateResourceMentions:x=>x,
  CERES_STAGE:stage, CERES_STAGED_WORKSITES:builds, CERES_PREVIEWS:previews, STAGED_PLOT_LOCKS:new Map(),
  stageSetAside:()=>null, mintTransactionRunId:()=> 'synthetic-run',
  confirmOperationBroadcast:async()=>{ signed++; stage.length=0; builds.get(row.deed_uid).txId='synthetic-tx'; },
  prepareStagedWorksiteBuild:async()=>{prepared++; throw Error('duplicate worksite preparation');},
  playerQueryAppend:x=>x, buildingArtPath:x=>x, ASSET_BASE:'assets',
  resourceFieldMap:()=>({}), workOrderQueue:()=>[], readOrderPlans:()=>({last:{}, plans:[], drafts:[]}), refreshWorkOrderQueue:async()=>[],
};
const context=vm.createContext({document,window:{addEventListener(){}}, console, setTimeout, clearTimeout,
  fetch: async(url, options)=> {fetched.push({url, body:JSON.parse(options.body)}); return {ok:false,json:async()=>({detail:'test preview'})}; }});
const modules = new Map();
async function get(name) {
  if(modules.has(name)) return modules.get(name);
  const mod = sources[name] ? new vm.SourceTextModule(sources[name],{context,identifier:name}) :
    new vm.SyntheticModule([...names.get(name)],function(){for(const key of names.get(name))this.setExport(key, key in values ? values[key] : ()=> '');},{context,identifier:name});
  modules.set(name,mod);
  return mod;
}
// Link once from the entry: Node links the whole graph itself, cycles included.
async function load(name) { const mod=await get(name); if(mod.status==='unlinked') await mod.link(spec=>get(spec.replace('./',''))); await mod.evaluate(); return mod; }
const worksite=await load('worksite.js');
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
const click={target:{closest:s=>s.split(', ').includes('[data-building-preview]')?{}:null}};
for(const cb of overlay.events.click) cb(click);
await new Promise(r=>setTimeout(r,0));
assert.equal(fetched.at(-1).body.bldg_type,'mill');
building.clearBuildingPick(row);
await worksite.namespace.openWorksiteModal(row);
assert.doesNotMatch(overlay.querySelector('.worksite-modal-body').innerHTML,/Remove the Mill plan/);
row.building={...target, slots_used:0, slots_total:10, pp_per_hour:0};
row.work_orders=[];
await worksite.namespace.openWorksiteModal(row);
assert.equal(overlay.dataset.screen,'structure');
assert.doesNotMatch(overlay.querySelector('.worksite-modal-body').innerHTML,/data-order-qty|data-order-preview|data-claim-orders/);
await worksite.namespace.openBuildingOrdersModal(row);
assert.equal(overlay.dataset.screen,'orders');
assert.match(overlay.querySelector('.worksite-modal-body').innerHTML,/data-order-qty/);
assert.doesNotMatch(overlay.querySelector('.worksite-modal-body').innerHTML,/data-l199-building|data-building-preview/);
assert.match(overlay.querySelector('#worksite-modal-title').innerHTML,/Work orders/);
delete row.building;
const checkout=await load('checkout.js');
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
const operations=await load('operations.js');
await operations.namespace.requestOperationPreview(row);
assert.equal(fetched.at(-1).body.staged_worksites[0].time_crystals,50);
assert.equal(fetched.at(-1).body.staged_worksites[0].target,'sps');
console.log('browser request retains staged Time Crystals');
