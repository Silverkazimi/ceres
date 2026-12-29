import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
// The real loadPoolRegions of the wallet: asks until done, survives failed reads, keeps known figures, stops with the window.
const source=fs.readFileSync('ceres/static/regional-dec.js','utf8')+'\nlet drawn=0; render = () => { drawn += 1; }; const count=()=>drawn; export { D, loadPoolRegions, count };';
let drawer; const answers=[]; let asked=0;
const element=()=>({addEventListener(){},setAttribute(){},querySelector(){return null;}});
const document={getElementById:id=>id==='regional-dec-button'?element():null,
  createElement:()=>element(),addEventListener(){},body:{append(el){drawer=el;}}};
const values={CURRENT_PLAYER:'sample', BOARD:{player:'sample'}, WALLET_TABS:['DEC','SPS','WOOD'], esc:x=>String(x??''),
  viewsOf:()=>[['swap','Swap'],['pool','Pool']], lpPlan:()=>null};
const context=vm.createContext({document,window:{addEventListener(){}},console,AbortController,clearTimeout,
  setTimeout:callback=>setTimeout(callback,1),
  fetch:async()=>{ asked+=1; const next=answers.shift(); if(next==='down')throw new Error('down'); if(next===502)return {ok:false,json:async()=>({})};
    return {ok:true,json:async()=>({player:'sample',whole:[],...next})}; }});
const names=new Map();
for(const m of source.matchAll(/import\s*\{([^}]+)\}\s*from\s*['"]([^'"]+)['"]/g)){
  const set=names.get(m[2])||new Set();m[1].split(',').forEach(n=>set.add(n.trim().split(/\s+as\s+/)[0]));names.set(m[2],set);
}
const deps=new Map();
const module=new vm.SourceTextModule(source,{context});
await module.link(name=>{
  if(!deps.has(name))deps.set(name,new vm.SyntheticModule([...names.get(name)],function(){
    for(const n of names.get(name))this.setExport(n,n in values?values[n]:()=> '');
  },{context}));return deps.get(name);
});
await module.evaluate();module.namespace.initRegionalDec();
const {D,loadPoolRegions,count}=module.namespace, settle=()=>new Promise(r=>setTimeout(r,120));
const open=()=>{ D.player='sample'; D.tab='WOOD'; D.wallet={pool:{account_symbols:['SPS'],positions:{WOOD:{shares:'1'}}}}; drawer.open=true; };
const wood={WOOD:{A:'1.000000'}};
open(); D.view='pool'; answers.push({done:false,shares:{}},502,'down',{done:false,shares:wood},{done:true,shares:wood,whole:['WOOD']});
loadPoolRegions(); await settle();
assert.equal(asked,5); assert.deepEqual({...D.wallet.poolRegions.shares},wood); assert.equal(D.wallet.poolRegionsBusy,false); assert.ok(count()>0);
assert.deepEqual([...D.wallet.poolRegions.whole],['WOOD']);
// An unanswered new deposit: the known division stays, but no longer as exact.
open(); answers.push({done:false,shares:{}},502,502,502,502); loadPoolRegions(); await settle();
assert.deepEqual({...D.wallet.poolRegions.shares},wood); assert.deepEqual([...D.wallet.poolRegions.whole],[]); answers.length=0;
// The tab changes while the answer is on its way: the new tab is drawn.
D.poolRegions=null; open(); answers.push({done:true,shares:{...wood,IRON:{A:'1.000000'}},whole:['WOOD','IRON']}); loadPoolRegions(); D.tab='IRON'; let drawnBefore=count(); await settle(); assert.ok(count()>drawnBefore);
D.poolRegions={player:'sample',done:true,shares:wood,whole:['WOOD']};
// A newer wallet starts with the known figures; an unfinished answer without them does not take them away, a finished one does.
open(); asked=0; answers.push({done:false,shares:{}}); loadPoolRegions(); assert.deepEqual({...D.wallet.poolRegions.shares},wood);
answers.push({done:true,shares:{}}); await settle(); assert.equal(asked,2); assert.deepEqual({...D.wallet.poolRegions.shares},{});
// Another view is never drawn again for it.
open(); D.view='swap'; let before=count(); answers.push({done:true,shares:wood}); loadPoolRegions(); await settle(); assert.equal(count(),before); assert.deepEqual({...D.wallet.poolRegions.shares},wood);
// It gives up after four failures in a row, and stops when the window closes.
open(); asked=0; answers.push(502,502,502,502,{done:true,shares:wood}); loadPoolRegions(); await settle(); assert.equal(asked,4); assert.equal(D.wallet.poolRegionsBusy,false); answers.length=0;
open(); asked=0; answers.push({done:false,shares:{}},{done:false,shares:{}}); loadPoolRegions(); drawer.open=false; await settle(); assert.equal(asked,1); answers.length=0;
// Nothing in a pool with regions: nothing is asked.
open(); asked=0; D.wallet.pool.positions={SPS:{shares:'5'},WOOD:{shares:'0'}}; loadPoolRegions(); await settle(); assert.equal(asked,0);
