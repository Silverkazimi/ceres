import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
// Exercise the real event handler, loadWallet, and loadRewards; isolate HTML rendering.
const source=fs.readFileSync('ceres/static/regional-dec.js','utf8')+'\nrender = () => {}; export { D, loadWallet, loadRewards };';
let listener, drawer, walletGate, rewardResponse; const urls=[];
const element=()=>({addEventListener(){},setAttribute(){},querySelector(){return null;}});
const document={getElementById:id=>id==='regional-dec-button'?element():null,
  createElement:()=>element(),addEventListener(){},body:{append(el){drawer=el;}}};
const values={CURRENT_PLAYER:'sample', BOARD:{player:'sample'}, WALLET_TABS:['DEC','SPS','GRAIN'],
  esc:x=>String(x??''), onBalancesChanged:fn=>{listener=fn;}, ownChangeEnds:()=>false,
  reconcileReads:async({read})=>read()};
const context=vm.createContext({document,window:{addEventListener(){}},console,AbortController,clearTimeout,
  setTimeout:(callback, delay)=>setTimeout(callback, Math.min(delay, 30)),
  fetch:async (url, options)=>{
    urls.push(url);
    if (url.startsWith('/api/wallet?') && walletGate) await walletGate;
    if (url.startsWith('/api/wallet/rewards?') && rewardResponse) return rewardResponse(options);
    return {ok:true,json:async()=>({player:'sample',account:{DEC:42,SPS:7},regions:[]})};
  }});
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
module.namespace.D.player='sample';drawer.open=true;
listener({assets:['SPS'],ids:[]});await new Promise(r=>setTimeout(r,0));
assert.deepEqual(urls.sort(),['/api/wallet?player=sample','/api/wallet/rewards?player=sample'].sort());
assert.equal(module.namespace.D.wallet.account.SPS,7);
urls.length=0; listener({assets:['DEC'],ids:[]});await new Promise(r=>setTimeout(r,0));
assert.deepEqual(urls.sort(),['/api/dec?player=sample','/api/wallet?player=sample'].sort());
urls.length=0;drawer.open=false;listener({assets:['SPS'],ids:[]});await new Promise(r=>setTimeout(r,0));
assert.equal(urls.length,0);

const { D, loadWallet, loadRewards } = module.namespace;
let releaseWallet;
walletGate = new Promise(resolve => { releaseWallet = resolve; });
rewardResponse = async () => ({ ok: false });
const slowWallet = loadWallet();
await loadRewards();
releaseWallet();
await slowWallet;
assert.equal(D.wallet.rewards, null);
assert.equal(D.wallet.rewardsBusy, false, 'a late balance read must not restart a failed rewards spinner');

let aborted = false;
rewardResponse = ({ signal }) => new Promise((_, reject) => {
  signal.addEventListener('abort', () => { aborted = true; reject(signal.reason); }, { once: true });
});
await loadRewards();
assert.equal(aborted, true, 'a stalled rewards request must be aborted');
assert.equal(D.wallet.rewardsBusy, false);
