"""Clamped native phone return model against the actual close functions."""

from .vm_context import run_in_module_context
from pathlib import Path

STATIC = Path(__file__).parents[2] / "ceres" / "static"


def check_phone_return(kind, page, sheet_y, reduced=False, cancel=False):
    run_in_module_context(f"""
      const kind={kind!r}, savedPage={page}, savedSheet={sheet_y};
      const reduced={str(reduced).lower()}, cancel={str(cancel).lower()};
      const classes=new Set(['ir9830-building-picker']);
      document.body.classList={{contains:n=>classes.has(n),add:n=>classes.add(n),
        remove:n=>classes.delete(n),toggle:(n,on)=>on?classes.add(n):classes.delete(n)}};
      document.body.style={{minHeight:''}};
      document.documentElement.classList.contains=n=>n==='ceres-lw-le-1279';
      document.documentElement.scrollHeight=844;
      window.innerHeight=844;window.scrollY=0;
      let frames=[], currentFrame=0, focusCount=0, lateScrolls=0;
      requestAnimationFrame=cb=>{{frames.push(cb);return frames.length;}};
      const sheetClasses=new Set(['is-picker-focused']);
      const sheet={{hidden:false,dataset:{{deedUid:'plot'}},classList:{{
        contains:n=>sheetClasses.has(n),toggle:(n,on)=>on?sheetClasses.add(n):sheetClasses.delete(n)}},
        getAnimations:()=>currentFrame<4?[{{transitionProperty:'opacity',playState:'running'}}]:[]}};
      const editor={{inert:true,getBoundingClientRect:()=>({{height:sheetClasses.has('is-picker-focused')?0:420}})}};
      const tile={{isConnected:true,getClientRects:()=>sheetClasses.has('is-picker-focused')?[]:[{{}}],
        focus:({{preventScroll}})=>{{if(preventScroll&&!editor.inert&&!sheetClasses.has('is-picker-focused')){{
          document.activeElement=tile;focusCount++;}}}}}};
      const body={{scrollTop:0,scrollHeight:0,querySelector:s=>s==='.slot-editor'?editor:
        s.includes('.slot-tile')?tile:null,scrollTo:({{top}})=>{{
          body.scrollTop=Math.min(top,sheetClasses.has('is-picker-focused')?0:100);}}}};
      document.getElementById=id=>id==='mobile-plot-sheet'?sheet:id==='mobile-plot-sheet-body'?body:null;
      document.querySelector=()=>null;document.querySelectorAll=()=>[];
      window.matchMedia=()=>({{matches:reduced}});
      window.scrollTo=({{top}})=>{{
        const natural=sheetClasses.has('is-picker-focused')?844:1050;
        const height=Math.max(natural,parseFloat(document.body.style.minHeight)||0);
        window.scrollY=Math.min(Math.max(0,top),height-window.innerHeight);
        if(cancel) lateScrolls++;
      }};
      updateMountedRow=()=>{{
        syncBuildingPickerChrome();editor.inert=false;
        requestAnimationFrame(()=>{{sheetClasses.delete('is-picker-focused');
          document.documentElement.scrollHeight=1050;body.scrollHeight=944;}});
      }};
      const picker={{deedUid:'plot',groupId:'worker',slotIndex:0,mobile:true,
        mobileBuildingDock:true,savedScroll:savedPage,savedSheetScroll:savedSheet,
        returnFocus:{{groupId:'worker',slotIndex:0}}}};
      S.CERES_PICKER=picker;
      if(kind==='choice') closeGridPickerAfterChoice({{deed_uid:'plot'}},picker);
      else if(!closeMobilePickerSelection('plot')) throw Error('Back did not close');
      const drain=()=>{{let safety=0;while(frames.length){{
        if(++safety>40)throw Error('unbounded restoration');
        currentFrame++;frames.shift()(performance.now()+currentFrame*16);
      }}}};
      if(cancel){{
        // The first native callback runs, then a new picker takes the viewport.
        currentFrame++;frames.shift()(performance.now()+16);
        S.CERES_PICKER={{deedUid:'plot',mobile:true,mobileBuildingDock:true}};
        PICKER_RESTORE_EPOCH++;cancelPlotViewportLease();
        drain();
        if(focusCount||window.scrollY||body.scrollTop||lateScrolls)
          throw Error('stale restoration touched a new picker');
      }} else {{
        drain();
        if(window.scrollY!==savedPage||body.scrollTop!==savedSheet||focusCount!==1||
           document.activeElement!==tile||classes.has('ir9830-restoring')||
           classes.has('ir9830-building-picker')||document.body.style.minHeight)
          throw Error(`return failed: page=${{window.scrollY}} sheet=${{body.scrollTop}} focus=${{focusCount}}`);
        // A subsequent browser layout pass must not clamp or jump the restored page.
        if(window.scrollY>document.documentElement.scrollHeight-window.innerHeight)
          throw Error('return relied on a temporary height hold');
      }}
    """, entry=STATIC / "picker-actions.js")
