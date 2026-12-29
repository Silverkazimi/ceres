import vm from 'node:vm';
import fs from 'node:fs';
import assert from 'node:assert/strict';
const base = 'ceres/static/';
const sources = Object.fromEntries(['worksite.js', 'building-preview.js'].map(n => [n, fs.readFileSync(base+n, 'utf8')]));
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
  focus() {} setAttribute() {}
  replaceChildren() { this.innerHTML = ''; }
}
const document = {getElementById: id => elements.get(id), createElement: () => new Element(), activeElement:null,
  body:{appendChild(el){elements.set(el.id,el);}}};
const recipes = Array.from({length:6}, (_, i) => ({name:`Product ${i+1}`, symbol:`P${i+1}`, level:1, inputs:{WOOD:'2'}, effort_pp:100, units_per_hour:3}));
const build = {name:'Mill', level:1, shorthand:'mill', orders:recipes, construction:{cost_per_biome:[{biome:'Default',construction_cost:[{symbol:'MILL.L1',qty:1},{symbol:'WOOD',qty:12}]}]}, discount:0, boost:1};
const worksite = {target:'wood',worksite_name:'Logging Camp',rate:{unit:'WOOD/hr',kind:'point',value:1},is_current:true};
const row = {deed_uid:'synthetic-deed', plot:'1', terrain:'Plains', building_targets:[build], swap_targets:[worksite,{...worksite,target:'stone',worksite_name:'Quarry',rate:{unit:'STONE/hr',kind:'point',value:2},is_current:false}], worksite_tc_cost:25};
const values = {BOARD:{plots:[row],player:'sample'}, S:{}, CURRENT_ROWS:[], esc:x=>String(x??''), num:x=>String(x??'—'), territoryCellHtml:()=>({cls:''}), walletReady:()=>false,
  buildingArtPath:x=>x, worksiteTileArtPath:x=>x, ASSET_BASE:'assets', tokenLabel:x=>x[0]+x.slice(1).toLowerCase(), tokenIcon:x=>`assets/${x}.png`,
  stagedWorksiteBuild:()=>null, stagedEntriesForRow:()=>[], decorateResourceMentions:x=>x, playerQueryAppend:x=>x};
const context=vm.createContext({document,HTMLInputElement:class {},window:{addEventListener(){}},console,setTimeout,clearTimeout});
const modules = new Map();
async function get(name) {
  if(modules.has(name)) return modules.get(name);
  const mod = sources[name] ? new vm.SourceTextModule(sources[name],{context,identifier:name}) :
    new vm.SyntheticModule([...names.get(name)],function(){for(const key of names.get(name))this.setExport(key, key in values ? values[key] : ()=> '');},{context,identifier:name});
  modules.set(name,mod); await mod.link(spec=>get(spec.replace('./',''))); return mod;
}
const ws=await get('worksite.js'); await ws.evaluate();
const bp=modules.get('building-preview.js').namespace;
await ws.namespace.openWorksiteModal(row);
let html=elements.get('worksite-modal-overlay').querySelector('.worksite-modal-body').innerHTML;
assert.equal((html.match(/class="worksite-tile-grid"/g) || []).length, 1);
assert.match(html, /data-worksite-section="options"[\s\S]*class="worksite-tile-grid"[\s\S]*data-worksite-section="current"/);
assert.match(html,/On this plot[\s\S]*worksite-tile-kind">Worksite/);
assert.match(html,/Worksites<\/h4>[\s\S]*Harvest one resource every hour into the region/);
assert.match(html,/Buildings<\/h4>[\s\S]*Make refined resources or items from work orders you place/);
assert.match(html,/worksite-tile-kind">Building/);
assert.match(html,/Produces: [\s\S]*Stone/);
assert.match(html,/Makes: Product 1, Product 2, Product 3, Product 4, \+2 more/);
assert.equal(bp.worksiteProducesHtml({rate:{unit:'unknown'}}),'');
assert.match(bp.worksiteProducesHtml({ore_mix:{iron:{}}}),/five ores, random split each harvest/);
assert.match(bp.worksiteProducesHtml({rate:{kind:'pool_share'}}),/SPS \(pool share\)/);
const special={...build,can_specialize:true};
assert.match(bp.buildingMakesHtml(special),/choose 1 at level 1, one more each level/);
const sh=bp.specializationHtml(special,[{name:'Planks',symbol:'PLANKS'}]);
assert.match(sh,/A Mill can only fill work orders/);
assert.match(sh,/specialty is permanent/);
assert.match(sh,/data-building-specialization aria-label="Add specialty" aria-describedby="ws-specialization-explanation"/);
assert.match(sh,/Choose a resource to see what one unit needs/);
row.building_targets=[special];
bp.previewBuildingPick(row,'Mill',1);
await ws.namespace.openWorksiteModal(row);
html=elements.get('worksite-modal-overlay').querySelector('.worksite-modal-body').innerHTML;
assert.match(html,/ws-specialization[\s\S]*data-building-specialization/);
assert.match(html,/Add specialty/);
const overlay=elements.get('worksite-modal-overlay');
for (const cb of overlay.events.change) cb({target:{matches:sel=>sel.includes('[data-building-specialization]'),value:'P1'}});
assert.match(overlay.querySelector('[data-specialization-summary]').innerHTML,/Product 1[\s\S]*100 effort PP/);
row.building=build; row.building_targets=[];
await ws.namespace.openWorksiteModal(row);
html=elements.get('worksite-modal-overlay').querySelector('.worksite-modal-body').innerHTML;
assert.match(html,/On this plot[\s\S]*Building · level 1/);
assert.doesNotMatch(html,/<h4>Buildings<\/h4>/);
assert.match(bp.specializationSummaryHtml({...special,orders:[{...recipes[0],symbol:'PLANKS'}]},'PLANKS'),/2 [\s\S]*Wood[\s\S]*100 effort PP · 3 units\/hour/);
const construction=bp.buildingConstructionHtml(build,'Plains');
assert.match(construction, /ws-blueprint[\s\S]*<b>Blueprint<\/b>[\s\S]*1 Mill level 1 blueprint/);
assert.match(construction, /Each level is paid separately/);
const materials = construction.split('Materials in this plot' + String.fromCodePoint(8217) + 's region')[1];
assert.match(materials, /12 [\s\S]*Wood/);
assert.doesNotMatch(materials, /blueprint/i);
assert.doesNotMatch(bp.buildingConstructionHtml({...build,construction:{cost_per_biome:[{biome:'Default',construction_cost:[{symbol:'WOOD',qty:2}]}]}},'Plains'),/ws-blueprint/);
console.log('rendered clarity contract passed');
