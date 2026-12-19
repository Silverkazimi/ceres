const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const source = fs.readFileSync('ci-captures/image-readiness-eval.js', 'utf8')
  .replace('__FRAME_JSON__', '"probe-open"').replace('__ROOT_JSON__', '"#root"').replace('__MODE_JSON__', '"open"');

function fixture({absent=false, zero=false, rejected=false, lateBlank=false, replaced=false}={}) {
  let t = 0, frames = 0, replacementDone = false;
  function box() { return {left:0,top:0,right:100,bottom:100,width:100,height:100}; }
  function image(width=100, fail=false) {
    return {isConnected:true,complete:true,naturalWidth:width,naturalHeight:100,src:'/card.png',currentSrc:'/card.png',
      getBoundingClientRect:box,decode:()=>fail?Promise.reject(Error('decode')):Promise.resolve(),closest:()=>null};
  }
  function card(img) {
    return {isConnected:true,getBoundingClientRect:box,dataset:{},querySelectorAll:()=>img?[img]:[],querySelector:()=>img};
  }
  const first=card(absent?null:image(zero?0:100,rejected));
  const second=card(image(lateBlank?0:100));
  const root={hidden:false,isConnected:true,getBoundingClientRect:box,cards:[first,second],
    querySelectorAll(selector) {return selector==='.candidate-card'?this.cards:[];}};
  const document={documentElement:{isConnected:true,getBoundingClientRect:box},body:{isConnected:true,getBoundingClientRect:box},
    querySelector:()=>root,querySelectorAll:selector=>selector==='img'?root.cards.flatMap(c=>c.querySelectorAll()):[]};
  const ctx={document,innerWidth:1000,innerHeight:800,performance:{now:()=>t+=5000},Image:function(){},
    getComputedStyle:()=>({display:'block',visibility:'visible',opacity:'1',backgroundImage:'none'}),
    requestAnimationFrame:cb=>{frames++;if(replaced&&!replacementDone&&frames===1){root.cards=[card(image()),card(image())];replacementDone=true;}cb();},
    setTimeout,Error,Promise};
  return {ctx,root};
}

async function check(name, options, shouldPass) {
  const {ctx}=fixture(options);
  try {
    const result=await vm.runInNewContext('('+source+')',ctx)();
    assert(shouldPass,name+' unexpectedly passed');
    assert(result.decoded && result.settled && result.expected===2 && result.images===2);
  } catch(e) {
    if(shouldPass) throw e;
    assert.match(e.message,/image readiness failed/);
  }
  console.log(name+': PASS');
}

(async()=>{
  await check('positive',{},true);
  await check('absent image',{absent:true},false);
  await check('zero width',{zero:true},false);
  await check('decode rejection',{rejected:true},false);
  await check('visible later candidate blank',{lateBlank:true},false);
  await check('replaced node requery',{replaced:true},true);
})().catch(e=>{console.error(e);process.exitCode=1;});
