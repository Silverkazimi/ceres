"""R-138 browser guards. RUN ONLY in a separately authorised dedicated queue.

All endpoints are asynchronous browser routes, and all modules are the checked-in
modules. Chromium capability failure is a failure, never a skip. Deterministic
art identifies presentation and decode ordering; these images do not constitute
the maintainer's acceptance of the real artwork. See work/r138-plot-reveal-guards.md.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import io
import json
import re
import mimetypes
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit
from urllib.parse import parse_qs, unquote, urlparse

import pytest
from playwright.async_api import async_playwright, expect
from PIL import Image

from ceres.board import project_board

from .changes_atlas import ChangesAtlas
from .table_edge import OVERHANG_JS, overhang_problems

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "ceres" / "static"
ORIGIN = "http://ceres-eos.test"
TERMINAL = "ready|degraded"
ART = b'<svg xmlns="http://www.w3.org/2000/svg" width="320" height="240"><rect width="320" height="240" fill="#296d45"/><path d="M0 190L90 45L210 180L320 80V240H0Z" fill="#d79a35"/><circle cx="240" cy="45" r="24" fill="#fff1b0"/></svg>'

PROBE = r"""(() => {
  const p = window.eosProbe = {writes: [], animations: [], reads: [], frames: [],
    decodes: [], pending: [], blockDecode: false, rejectDecode: false, stopped: false,longTasks:[],virtualRenders:[],wholesale:0};
  const replaceChildren=Element.prototype.replaceChildren;
  Element.prototype.replaceChildren=function(...nodes){if(this.id==='plot-tbody')p.wholesale++;return replaceChildren.apply(this,nodes)};
  if(PerformanceObserver.supportedEntryTypes.includes('longtask')) {
    new PerformanceObserver(list=>p.longTasks.push(...list.getEntries().map(e=>({start:e.startTime,duration:e.duration}))))
      .observe({type:'longtask',buffered:true});
  }
  const originalDecode = HTMLImageElement.prototype.decode;
  HTMLImageElement.prototype.decode = async function() {
    const entry = {node:this, src:this.currentSrc || this.src, connected:this.isConnected,
      managed:this.hasAttribute('data-eos-managed'), started:performance.now(), done:null};
    p.decodes.push(entry);
    await originalDecode.call(this);
    if (p.rejectDecode && entry.managed) throw new DOMException('Controlled decode rejection');
    if (p.blockDecode && entry.managed) await new Promise(resolve => p.pending.push(resolve));
    entry.done = performance.now();
  };
  p.releaseDecode = () => {p.blockDecode=false; p.pending.splice(0).forEach(done=>done());};
  const animate = Element.prototype.animate;
  Element.prototype.animate = function(frames, options) {
    const animation = animate.call(this, frames, options);
    p.animations.push({node:this, frames, options, start:performance.now(), animation});
    return animation;
  };
  for (const name of ['scrollTo','scrollBy']) {
    const fn = window[name].bind(window);
    window[name] = (...args) => {
      const stack = new Error().stack;
      p.writes.push({name,args,stack,t:performance.now(),before:scrollY});
      return fn(...args);
    };
  }
  const rect = Element.prototype.getBoundingClientRect;
  Element.prototype.getBoundingClientRect = function() {
    const stack = new Error().stack;
    if (stack.includes('/eos.js')) p.reads.push({kind:'rect',stack,t:performance.now()});
    return rect.call(this);
  };
  const computedStyle = window.getComputedStyle;
  window.getComputedStyle = (...args) => {
    const stack = new Error().stack;
    if (stack.includes('/eos.js')) p.reads.push({kind:'style',stack,t:performance.now()});
    return computedStyle(...args);
  };
  const extent = Object.getOwnPropertyDescriptor(Element.prototype, 'scrollHeight');
  if (extent?.get) Object.defineProperty(Element.prototype, 'scrollHeight', {...extent,
    get() { const stack = new Error().stack;
      if (stack.includes('/eos.js')) p.reads.push({kind:'extent',stack,t:performance.now()});
      return extent.get.call(this);
    }});
  const sample = () => {
    if (p.stopped) return;
    if (p.uid) {
      const row = document.querySelector(`tr.expand-row[data-deed-uid="${CSS.escape(p.uid)}"]`);
      const band = row?.querySelector('.editor-band');
      if (band && row.style.display !== 'none') {
        const b=rect.call(band), td=rect.call(row.firstElementChild);
        const next=row.nextElementSibling, nr=next ? rect.call(next) : null;
        const veil=band.querySelector('.eos-scenic-veil'), cover=band.querySelector('.eos-worker-cover');
        p.frames.push({t:performance.now(),y:scrollY,x:scrollX,state:band.dataset.plotState,
          bandTop:b.top+scrollY,bandHeight:b.height,tdHeight:td.height,
          nextTop:nr ? nr.top+scrollY : null,
          veil:veil ? computedStyle(veil).opacity : '0',
          cover:cover ? computedStyle(cover).opacity : '0',
          mounted:[...document.querySelectorAll('tr.plot-row')].map(r=>r.dataset.deedUid)});
      }
    }
    requestAnimationFrame(sample);
  };
  requestAnimationFrame(sample);
})();"""


# Expected editor-band height, derived from the band's own terms rather than read back
# from its block-size. Phone layout (`html.ceres-lw-le-1279`) keeps the fixed rem band
# from eos.js plotGeometryProfile (22.5125rem below 62rem of width, else 18.5125rem).
# Desktop bands are scene-scaled (ceres.css `--eos-content-height`): facts + controls +
# cards + footer + 21 scene units, where one scene unit is 1/1920 of the `.slot-editor`
# container's inline size. Each term is measured on its own (a zero-width probe sized by
# that single term) and the scene unit comes from the container's measured content
# width, so the sum is an independent check of the band's resolved block-size.
EXPECTED_BAND = r"""band=>{
  const root=parseFloat(getComputedStyle(document.documentElement).fontSize);
  if(document.documentElement.classList.contains('ceres-lw-le-1279')){
    const width=Math.min(band.closest('td').getBoundingClientRect().width,document.querySelector('#plot-table-scroll').clientWidth,1920);
    return (width/root<62?22.5125:18.5125)*root;
  }
  const term=value=>{
    const probe=document.createElement('div');
    probe.style.cssText=`position:absolute;visibility:hidden;inline-size:0;padding:0;border:0;block-size:${value}`;
    band.append(probe);
    const height=probe.getBoundingClientRect().height;
    probe.remove();
    return height;
  };
  const container=band.closest('.slot-editor'), cs=getComputedStyle(container);
  const unit=(container.clientWidth-parseFloat(cs.paddingLeft)-parseFloat(cs.paddingRight))/1920;
  return ['var(--eos-facts)','var(--eos-controls)','var(--eos-cards)','var(--eos-footer)','var(--plot-details-strip, 0px)'].map(term).reduce((a,b)=>a+b,0)+21*unit;
}"""


def _payload(report, details_by_id, *, count=80, capacity=5, no_art=False, long=False):
    board = project_board(report, details_by_id)
    # A plain powered worker plot. The fixture report's worker plots are Runi plots whose
    # slot-0 card is the Runi (card_detail_id 505): every Eos worker cloned from that card
    # would be a Runi to the product (format.js isRuniWorker) and fill the Runi tile, and
    # the template's staked Runi would add a Runi occupant. Clone a non-Runi worker and
    # leave the Runi unstaked; power comes from the Power Core set below.
    def _runi(worker):
        return worker.get("runi_number") not in (None, "") or worker.get("card_detail_id") == 505 or str(worker.get("card_name") or worker.get("name") or "").strip().lower() == "runi"
    template = next(row for row in board["plots"] if any(not _runi(worker) for worker in row["workers"]))
    worker = copy.deepcopy(next(worker for worker in template["workers"] if not _runi(worker)))
    plots = []
    for index in range(count):
        row = copy.deepcopy(template)
        row["deed_uid"] = f"eos-{index:04d}"
        row["plot"] = str(index + 1)
        row["harvest_pp"] = count - index
        row["terrain"] = "Plains"
        row["resource"] = "grain"
        row["plot_status"] = "natural"
        row["assets_loaded"] = True
        row["capacity"].update(potential_card_capacity=capacity, display=f"{capacity}/{capacity}", runi_staked=False, worker_count=capacity)
        row["workers"] = []
        row["bonus"] = {
            "power_core":{"name":"Power Core","asset_ref":f"power-{index}"},
            "totem":{"name":"Common Totem","rarity":"common","asset_ref":f"totem-{index}","boost":0.1},
            "title":{"name":"The Untamed","asset_ref":f"title-{index}","boost":0.1},
        }
        row.setdefault("staking_facts", {})["is_power_core_staked"] = True
        row["staking_facts"]["is_runi_staked"] = False
        for slot in range(capacity):
            item = copy.deepcopy(worker)
            item.update(slot=slot + 1, name=f"Eos Worker {slot + 1}", card_name=f"Eos Worker {slot + 1}",
                        asset_ref=f"eos-card-{index}-{slot}", edition=2, editions="2", skin="eos-skin",sole_holder_for=[],land_abilities=[])
            if no_art:
                item.pop("edition", None)
                item.pop("editions", None)
            row["workers"].append(item)
        if long:
            # Staged-removal notices now feed one warning model (plot-warnings.js): any
            # notice keeps its sentence, and the Bloodline finder action is carried only by
            # a `bloodline_pair_deactivated` notice. So the long messages and the unique
            # actions ride on two notices each.
            row["notices"] = [
                {"code":f"eos_notice_{i}", "severity":"caution", "blocking":"none", "kind":"warning",
                 "message":f"Notice {i}: " + "A long but complete actionable warning. " * 12}
                for i in range(3)
            ] + [
                {"code":"bloodline_pair_deactivated", "severity":"caution", "blocking":"none", "kind":"warning",
                 "context":{"sub_type":f"Eos{i}"},
                 "action":{"id":"open_bloodline_pairs", "label":f"Inspect companion {i}", "sub_type":f"Eos{i}"}}
                for i in range(3)
            ]
        plots.append(row)
    board["plots"] = copy.deepcopy(plots)
    for row in board["plots"]:
        row["workers"] = []
        row["biome"] = {}
        row["notices"] = []
    return board, {row["deed_uid"]: row for row in plots}


class EosBrowser:
    def __init__(self, page, board, details, artifact, *, baseline=False, mutation=None):
        self.page, self.board, self.details, self.artifact = page, board, details, artifact
        self.atlas = ChangesAtlas(board.get("player") or "alice")   # the shared staged changes: the real store code in a folder of this test
        self.gates = {name:asyncio.Event() for name in ("detail", "scene", "portrait", "upgrade")}
        self.requests, self.active, self.peak, self.errors = [], 0, 0, []
        self.fail_detail = False
        self.reserved = None
        self.fail_primary = False
        self.fail_art = False
        self.scene_requests = 0
        self.baseline = baseline
        self.mutation, self.mutation_hits = mutation, 0
        self.artifact.mkdir(parents=True, exist_ok=True)
        self._cdp = None  # lazily created, reused across a filmstrip
        page.on("pageerror", lambda error:self.errors.append(str(error)))

    def release(self, *names):
        for name in names:
            self.gates[name].set()

    async def route(self, route):
        request = route.request
        path = unquote(urlparse(request.url).path)
        self.requests.append({"path":path, "method":request.method, "kind":request.resource_type})
        if path == "/":
            # Served the way the server does it: with the import map filled in, the module preloads and every import
            # (relative or a guard's own `import('/static/x.js')`) name one URL. Without it each preloaded module
            # exists twice, and a guard reads and stages into the copy the page is not using.
            from ceres.app import _stamp_import_map
            from ceres.routes_board import served_version
            source = self.source("index.html").decode().replace("{{CERES_VERSION}}", served_version())
            await route.fulfill(content_type="text/html", body=_stamp_import_map(source))
        elif path == "/api/board":
            await route.fulfill(json=self.board)
        elif path.startswith("/api/plots/") and (path.endswith("/expand") or len(path.strip("/").split("/")) == 3):
            await self.gates["detail"].wait()
            uid = path.split("/")[3]
            await route.fulfill(status=503 if self.fail_detail else 200,
                                json={"detail":"Eos detail temporarily unavailable"} if self.fail_detail else self.details[uid])
        elif path.endswith("/removal-impact"):
            # A staged removal is priced first; the page refuses (and stages nothing) when
            # the answer is not a well-formed impact, so the fixture prices each removed
            # asset as a neutral, still-powered change.
            refs = (request.post_data_json or {}).get("asset_refs") or []
            await route.fulfill(json={
                "deed_uid": path.split("/")[3], "before_powered": True, "after_powered": True,
                "removed": [{"asset_ref": ref, "own_harvest_pp": 0, "own_construction_pp": 0, "own_base_pp": 0} for ref in refs],
                "plot_residual_delta": 0, "plot_ability_delta": 0, "harvest_pp_delta": 0,
                "own_construction_pp_delta": {"status": "point", "value": 0, "low": 0, "high": 0},
                "own_base_pp_delta": {"status": "point", "value": 0, "low": 0, "high": 0},
                "notices": [],
            })
        elif "upgrade" in path:
            await self.gates["upgrade"].wait()
            await route.fulfill(json={"options":[], "candidates":[]})
        elif path.startswith("/api/"):
            payload = {"state":"done"} if "status" in path else {"started":True} if "refresh" in path else {"cards":[], "receipts":[], "candidates":[], "options":[]}
            await route.fulfill(status=404 if path == "/api/dev/watch" else 200, json=payload)
        elif request.resource_type == "image":
            scene = "terrain-backgrounds/" in path or "productionBuildingUniform/" in path
            portrait = "cloudfront" in request.url or "/cards/" in path
            if scene or portrait:
                self.active += 1
                self.peak = max(self.peak, self.active)
                self.scene_requests += int(scene)
                try:
                    await self.gates["scene" if scene else "portrait"].wait()
                    primary = self.fail_primary(path) if callable(self.fail_primary) else (self.fail_primary and "eos-skin" in path)
                    if self.fail_art or primary:
                        await route.fulfill(status=404, body="controlled image failure")
                    else:
                        await route.fulfill(content_type="image/svg+xml", body=ART)
                finally:
                    self.active -= 1
            else:
                await route.fulfill(content_type="image/svg+xml", body=ART)
        elif path.startswith("/static/"):
            source = (STATIC / path.removeprefix("/static/")).resolve()
            assert source.is_relative_to(STATIC.resolve()), path
            if source.is_file():
                await route.fulfill(content_type=mimetypes.guess_type(str(source))[0] or "application/octet-stream", body=self.source(str(source.relative_to(STATIC))))
            else:
                await route.fulfill(status=404, body="fixture asset absent")
        else:
            await route.fulfill(status=404, body="unexpected fixture route")

    def source(self, relative):
        if self.baseline and Path(relative).suffix in (".js", ".css", ".html"):
            return subprocess.check_output(["git", "show", f"HEAD:ceres/static/{relative}"], cwd=ROOT)
        source = (STATIC / relative).read_bytes()
        if self.mutation and relative == self.mutation[0]:
            original, replacement = self.mutation[1:]
            assert source.count(original.encode()) == 1, "Mutation symbol moved or is not unique"
            source = source.replace(original.encode(), replacement.encode(), 1)
            self.mutation_hits += 1
        if relative == "table.js":
            symbol = b"function renderVirtualWindow(force = false, anchor = null) {"
            assert source.count(symbol) == 1, "Resolve moved virtualiser symbol before running its guard"
            # `depth` counts renderVirtualWindow frames on the stack: 2+ is a render nested
            # inside another one (the height-correction re-render).
            source = source.replace(symbol, symbol + b"\nwindow.eosProbe.virtualRenders.push({force,epoch:anchor?.viewportEpoch,t:performance.now(),depth:(new Error().stack.match(/renderVirtualWindow/g)||[]).length});", 1)
            source += b"\nexport { renderVirtualWindow as eosGuardRenderVirtualWindow };\n"
        return source

    async def start(self, *, width=1920, font=16, reduced=False):
        await self.page.set_viewport_size({"width":width, "height":1080})
        await self.page.emulate_media(reduced_motion="reduce" if reduced else "no-preference")
        await self.page.add_init_script(PROBE)
        await self.page.add_init_script(f"document.addEventListener('DOMContentLoaded',()=>document.documentElement.style.setProperty('font-size','{font}px','important'))")
        await self.page.route("**/*", self.route)
        await self.atlas.install_async(self.page)
        # A bare address opens the start page; the board needs its account in the URL.
        await self.page.goto(f"{ORIGIN}/?player={self.board['player']}", wait_until="domcontentloaded")
        # The desktop table's rows, or the phone card view's plot cards (e <= 1279).
        await self.page.wait_for_selector("tr.plot-row, article.plot-card", timeout=15000)
        assert await self.page.evaluate("getComputedStyle(document.documentElement).fontSize") == f"{font}px"

    async def stage(self, *changes):
        """Another device staged or changed these ({id: data}, None removes); this page looks at the production server and shows them."""
        for change_id, data in changes:
            self.atlas.put(self.board["player"], change_id, data)
        await self.module("changes-store", "m => m.readChanges()")

    async def module(self, name, expression, arg=None):
        return await self.page.evaluate("""async ({name, expression, arg}) => {
          const entries=performance.getEntriesByType('resource').map(e=>e.name);
          const loaded=entries.find(url=>new URL(url).pathname===`/static/${name}.js`);
          if (!loaded) throw new Error(`Required actually-loaded module missing: ${name}`);
          const module=await import(loaded);
          return await (new Function('module','arg',`return (${expression})(module,arg)`))(module,arg);
        }""", {"name":name,"expression":expression,"arg":arg})

    async def open(self, uid="eos-0008"):
        selector = f'tr.plot-row[data-deed-uid="{uid}"]'
        await self.page.locator(selector).scroll_into_view_if_needed()
        await self.page.evaluate("uid=>{eosProbe.uid=uid;eosProbe.frames=[];eosProbe.opened=performance.now();eosProbe.focus=document.activeElement;}", uid)
        # blocker 1. This used to click 20px in from the row's left edge, which
        # lands on the FIRST cell — the territory cell, which carries
        # `data-tip-kind="explain"`. The context runs `has_touch=True`, so
        # `matchMedia('(hover: none)')` is true, so tooltip.js's capture-phase document
        # listener called stopPropagation() and rows.js's bubble handler never fired.
        # toggleRow() never ran, the band was never emitted, and all 85 tests died at a
        # SETUP assertion before any guard reached an assertion of its own.
        # The first numeric cell carries no tooltip attribute, so the click
        # reaches the row. Diagnosed and written by the SPL XL session's asclepius queue and
        # reproduced deterministically in both directions there; landed here under
        # which makes harness repair the Dark Factory's rather than the blocked session's.
        await self.page.locator(f'{selector} > td.col-num').first.click()
        snapshot = await self.page.evaluate("""uid=>{
          const band=document.querySelector(`tr.expand-row[data-deed-uid="${uid}"] .editor-band`);
          if(!band) throw new Error('Reservation must exist synchronously after explicit click');
          const rect=band.getBoundingClientRect();
          const height=(EXPECTED_BAND)(band), extent=Math.max(0,document.scrollingElement.scrollHeight-innerHeight);
          // An opening plot's ROW lands directly under the sticky header line (eos.js
          // centreReservedPlot; it no longer centres the band in the window).
          const plotRow=band.closest('tr.expand-row').previousElementSibling;
          const headerLine=Math.max(0,...['header.board-header','#table-head-sticky'].map(s=>document.querySelector(s)?.getBoundingClientRect().bottom||0));
          return {height, actual:rect.height, top:rect.top+scrollY, x:scrollX, headerLine,
            target:Math.max(0,Math.min(extent,scrollY+plotRow.getBoundingClientRect().top-headerLine)),extent,
            focusUnchanged:document.activeElement===eosProbe.focus};
        }""".replace("EXPECTED_BAND", EXPECTED_BAND), uid)
        assert abs(snapshot["actual"] - snapshot["height"]) <= 0.5, snapshot
        assert snapshot["focusUnchanged"]
        self.reserved = snapshot["height"]
        return snapshot

    async def expected_band(self, uid="eos-0008"):
        return await self.band(uid).evaluate(f"band=>({EXPECTED_BAND})(band)")

    def band(self, uid="eos-0008"):
        return self.page.locator(f'tr.expand-row[data-deed-uid="{uid}"] .editor-band')

    async def terminal(self, uid="eos-0008"):
        await self.page.wait_for_function("uid=>/^(ready|degraded)$/.test(document.querySelector(`tr.expand-row[data-deed-uid=\"${uid}\"] .editor-band`)?.dataset.plotState)", arg=uid, timeout=8000)

    async def screenshot(self, name):
        """Capture without waiting on fonts while the art gates are deliberately held.

        . `page.screenshot()` waits for `document.fonts.ready`, and that promise does
        not settle while the document is held at `readyState=interactive` — which is exactly
        the state these guards exist to create. Every guard that screenshots under a held
        gate died at `Timeout 30000ms exceeded — waiting for fonts to load`, so R-138's
        nineteen guards have never executed a single assertion since `68341bb9`.

        This is NOT a control whose input surface is too narrow. It is a control that is
        correct in general and wrong for the one condition the fixture exists to create: a
        wait whose correctness assumes a settled document, deliberately broken by the gates
        under test.

        THE FIX MUST NOT BE TO OPEN THE GATES. That would make nineteen guards pass by
        removing the condition they test — verification theatre by construction.

        Ceres now ships one local web face (badge-face.css, vendored Inter), so
        `document.fonts.size` is no longer 0 and the old "no fonts, skip the wait" check
        sent every capture back to `page.screenshot()` and its 30 s fonts timeout. The
        no-unstyled-text property is kept per face instead: after a forced layout, every
        face the page actually uses has left `unloaded`, and the capture first awaits each
        such face's own `loaded` promise (a face that fails to load fails the guard). That
        settles exactly the fonts on screen and never waits on the held document.
        """
        path = self.artifact / f"{name}.png"
        # Ceres now ships one local web face (badge-face.css, vendored Inter). The
        # no-unstyled-text property is kept per face instead of through
        # `document.fonts.ready`: after a forced layout every face the page actually
        # uses has left `unloaded`, so waiting on each such face's own `loaded`
        # promise settles exactly the fonts on screen and never waits on the held
        # document. A face that fails to load fails the guard.
        await self.page.evaluate("""async () => {
          document.body.getBoundingClientRect();
          const used=[...document.fonts].filter(face=>face.status!=='unloaded');
          await Promise.all(used.map(face=>face.loaded));
        }""")
        if self._cdp is None:
            self._cdp = await self.page.context.new_cdp_session(self.page)
        shot = await self._cdp.send("Page.captureScreenshot", {"format": "png"})
        path.write_bytes(base64.b64decode(shot["data"]))

    async def filmstrip(self, name, duration=0.5):
        deadline = asyncio.get_running_loop().time() + duration
        index = 0
        while asyncio.get_running_loop().time() < deadline:
            await self.screenshot(f"{name}-{index:03d}")
            index += 1
            await asyncio.sleep(0.035)

    async def trace(self):
        return await self.page.evaluate("""() => ({
          opened:eosProbe.opened,writes:eosProbe.writes, reads:eosProbe.reads, frames:eosProbe.frames,longTasks:eosProbe.longTasks,virtualRenders:eosProbe.virtualRenders,wholesale:eosProbe.wholesale,
          animations:eosProbe.animations.map(a=>({start:a.start,frames:a.frames,options:a.options,connected:a.node.isConnected,state:a.animation.playState,cls:a.node.className,group:a.node.dataset.revealGroup})),
          decodes:eosProbe.decodes.map(d=>({src:d.src,connected:d.connected,managed:d.managed,started:d.started,done:d.done}))
        })""")


# Speed review #15 (2026-12-21): one Chromium per module, on one event loop, with a fresh context per test. A
# launch plus Playwright start cost about 0.48 s per test here; a new context costs 40-67 ms.
_SHARED = {"loop": None, "playwright": None, "browsers": {}}  # browsers: one per launch kind (native scrollbars or not)


def _run(coro):
    if _SHARED["loop"] is None:
        _SHARED["loop"] = asyncio.new_event_loop()
    return _SHARED["loop"].run_until_complete(coro)


async def _shared_browser(native_scrollbars=False):
    browser = _SHARED["browsers"].get(native_scrollbars)
    if browser is None or not browser.is_connected():
        if _SHARED["playwright"] is None:
            _SHARED["playwright"] = await async_playwright().start()
        browser = _SHARED["browsers"][native_scrollbars] = await _SHARED["playwright"].chromium.launch(
            ignore_default_args=["--hide-scrollbars"] if native_scrollbars else None)
    return browser


@pytest.fixture(scope="module", autouse=True)
def _shared_chromium():
    yield
    loop = _SHARED["loop"]
    if loop is None:
        return
    try:
        for browser in _SHARED["browsers"].values():
            loop.run_until_complete(browser.close())
        if _SHARED["playwright"] is not None:
            loop.run_until_complete(_SHARED["playwright"].stop())
    finally:
        loop.close()
        _SHARED.update(loop=None, playwright=None, browsers={})


@asynccontextmanager
async def _chromium(native_scrollbars=False):
    """The shared browser on the shared loop; a private one on any other loop.

    A Playwright browser only answers on the loop that started it. Files that import `_browser` and call
    `asyncio.run` get a new loop per test, so a shared browser would hang their second test for good.
    """
    if asyncio.get_running_loop() is _SHARED["loop"]:
        yield await _shared_browser(native_scrollbars)
        return
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(ignore_default_args=["--hide-scrollbars"] if native_scrollbars else None)
        try:
            yield browser
        finally:
            await browser.close()


@asynccontextmanager
async def _browser(board, details, artifact, *, baseline=False, mutation=None, native_scrollbars=False, login=True, **options):
    try:
        async with _chromium(native_scrollbars) as browser:
            context = await browser.new_context(has_touch=not native_scrollbars)
            try:
                if login and board.get("player"):   # signing needs the login (28 Dec 2026); a test about the login itself passes login=False
                    await context.add_init_script("try { if (localStorage.getItem('ceres:login:v2') === null) localStorage.setItem('ceres:login:v2', JSON.stringify({ account: "
                                                  + json.dumps(board["player"]) + ", wallet: '', expires: Date.now() + 864e5, latest: Date.now() + 864e5 })); } catch (_) { /* no storage here */ }")
                page = await context.new_page()
                fixture = EosBrowser(page, copy.deepcopy(board), copy.deepcopy(details), artifact, baseline=baseline, mutation=mutation)
                try:
                    await fixture.start(**options)
                    yield fixture
                finally:
                    try:
                        trace = await fixture.trace()
                        (artifact / "trace.json").write_text(json.dumps(trace, indent=2))
                        (artifact / "requests.json").write_text(json.dumps(fixture.requests, indent=2))
                        (artifact / "page-errors.json").write_text(json.dumps(fixture.errors, indent=2))
                    finally:
                        for gate in fixture.gates.values():
                            gate.set()
            finally:
                await context.close()
    except Exception as error:
        raise AssertionError(f"R-138 browser guard did not complete; capability/setup/guard failure is NOT a skip: {error}") from error


def _stable(trace):
    frames = trace["frames"]
    assert len(frames) > 4, "No multi-frame geometry evidence"
    reference = frames[0]
    for frame in frames:
        for key in ("bandHeight", "tdHeight", "bandTop", "nextTop"):
            if frame[key] is not None and reference[key] is not None:
                assert abs(frame[key] - reference[key]) <= 0.5, (key, reference, frame)


async def _staged_removal(f):
    """A removal is staged only after its impact is priced (an async request), so wait
    for the removed tile's restore control instead of reading the stage at once."""
    await f.band().locator('[data-slot-action="restore"][data-group-id="worker"]').first.wait_for(state="attached")


async def _scroll_at_rest(page):
    """The opening glide (eos.js centreReservedPlot, 300 ms) moves the whole page under the header. Positions compared
    across a handoff are only meaningful once it has ended: 15 frames in a row at the same scroll position."""
    assert await page.evaluate("""() => new Promise(resolve => {
      const started = performance.now(); let last = scrollY, still = 0;
      const step = () => {
        still = scrollY === last ? still + 1 : 0; last = scrollY;
        if (still >= 15) resolve(true); else if (performance.now() - started > 5000) resolve(false); else requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    })"""), "The page never stopped scrolling after the plot opened"


async def _no_new_gesture(fixture, action):
    before = await fixture.trace()
    await action()
    await asyncio.sleep(0.45)
    after = await fixture.trace()
    assert len(after["animations"]) == len(before["animations"]), "Non-opening action replayed entrance"
    opening_writes = lambda trace:[w for w in trace["writes"] if "/eos.js" in w["stack"]]
    assert len(opening_writes(after)) == len(opening_writes(before)), "Non-opening action recentred"


async def _fit(fixture, *, strict=True, baseline=None):
    audit = await fixture.page.evaluate("""() => {
      const width=document.documentElement.clientWidth;
      const bands=[...document.querySelectorAll('tr.expand-row:not([style*="none"]) .editor-band')];
      const overs=[];
      for(const band of bands) for(const node of [band,...band.querySelectorAll('*')]) {
        // The building worker strip scrolls sideways inside its own frame, so its tiles may lie outside the page.
        // The frame itself still has to fit, and has to clip them.
        const strip=node.closest('.uses-building-roster .slot-group[data-group-id="worker"] > .slot-grid');
        if(strip && strip!==node) continue;
        const r=node.getBoundingClientRect(),s=getComputedStyle(node);
        if(!r.width||!r.height||s.display==='none'||s.visibility==='hidden') continue;
        if(r.right>width+.5 || r.left<-.5) overs.push({cls:node.className,right:r.right,left:r.left});
        if(strip && s.overflowX!=='auto') overs.push({cls:node.className,unclipped:s.overflowX});
        if(!strip&&(s.overflowX==='auto'||s.overflowX==='scroll')&&node.scrollWidth>node.clientWidth+.5)
          overs.push({cls:node.className,scroll:node.scrollWidth});
      }
      return {width,scrollWidth:document.documentElement.scrollWidth,overs};
    }""")
    # The table scroller clips on x, so anything wider than it is hidden -- except the
    # desktop table's deliberate 8px right-edge budget (ceres.css: the table is
    # `calc(100% + 8.5px)` wide, and the overhang lies in the last column's end padding
    # tests/ceres/table_edge.py). Before any plot opens at 1920/16px that is the measured
    # 1918.5px table in its 1910px scroller.
    audit["table"] = await fixture.page.evaluate(OVERHANG_JS)
    audit["tableProblems"] = overhang_problems(audit["table"])
    assert not audit["overs"], audit
    if strict:
        assert audit["scrollWidth"] <= audit["width"] and not audit["tableProblems"], audit
    elif baseline:
        assert audit["scrollWidth"] <= baseline["scrollWidth"] + 0.5, (baseline, audit)
    return audit


async def _g1(f):
    await f.open()
    await f.screenshot("reserved")
    f.release("scene")
    await asyncio.sleep(0.45)
    await f.screenshot("scene-without-detail")
    f.release("detail", "portrait", "upgrade")
    await f.terminal()
    await f.filmstrip("ready")
    _stable(await f.trace())
    measurements = await f.band().evaluate("""band=>{
      const r=band.getBoundingClientRect();
      const regions=['.slot-group-controls','.slot-grid','.slot-editor-footer'];
      const container=band.closest('.slot-editor'), cs=getComputedStyle(container);
      return {band:r.height,td:band.closest('td').getBoundingClientRect().height,
        factsInset:band.querySelector('.slot-editor-body').getBoundingClientRect().top-r.top,
        sceneUnit:(container.clientWidth-parseFloat(cs.paddingLeft)-parseFloat(cs.paddingRight))/1920,
        tdBorder:getComputedStyle(band.closest('td')).borderBottomWidth,
        regions:regions.map(selector=>{const n=band.querySelector(selector);return {selector,height:n?.getBoundingClientRect().height??null}}),
        satellites:[...band.querySelectorAll('.power-satellite')].map(n=>{const b=n.getBoundingClientRect();return {top:b.top-r.top,bottom:b.bottom-r.top}})};
    }""")
    measurements["expected"] = await f.expected_band()
    measurements["reserved"] = f.reserved
    # The band settles at the height reserved synchronously on open, and that height is
    # the scene-scaled sum of its own terms (EXPECTED_BAND), not a fixed pixel count.
    assert abs(measurements["band"] - measurements["reserved"]) <= 0.5, measurements
    assert abs(measurements["band"] - measurements["expected"]) <= 0.5, measurements
    # The facts line is gone (editor.js renders `facts = ''`); its term survives as the
    # body's top inset. The band is still fully partitioned: inset + controls + cards +
    # footer + 21 scene units, measured from the rendered regions.
    assert all(region["height"] is not None for region in measurements["regions"]), measurements
    partition = sum(region["height"] for region in measurements["regions"]) + measurements["factsInset"] + 21 * measurements["sceneUnit"]
    assert abs(partition - measurements["band"]) <= 0.5, (partition, measurements)
    assert all(0 <= s["top"] <= s["bottom"] <= measurements["band"] + 0.5 for s in measurements["satellites"]), measurements
    (f.artifact / "measured-band-arithmetic.json").write_text(json.dumps(measurements, indent=2))


async def _page_all_slots(f, capacity):
    seen = set()
    units = set()
    for _ in range(60):
        current = await f.band().locator('[data-group-id="worker"][data-slot-index]').evaluate_all("nodes=>nodes.filter(n=>n.getBoundingClientRect().width>0).map(n=>Number(n.dataset.slotIndex))")
        seen.update(current)
        units.update(await f.band().locator('[data-occupied="1"][data-group-id],.power-satellite[data-group-id]').evaluate_all("nodes=>nodes.filter(n=>n.getBoundingClientRect().width>0).map(n=>n.dataset.groupId)"))
        next_page = f.band().get_by_role("button", name="Next", exact=False)
        if not await next_page.count() or await next_page.first.is_disabled():
            break
        await next_page.first.click()
        await asyncio.sleep(0.08)
        await _fit(f, strict=False)
    # A zero-capacity plot still renders the default five addable worker tiles
    # (editor.js editorGroups: slotFloor = capacity > 0 ? capacity : DEFAULT_WORKER_SLOTS).
    assert seen == set(range(capacity or 5)), (capacity, seen)
    if capacity:
        assert {"worker","power_core","totem","title"} <= units, (capacity,units)


async def _g2(f):
    baseline = await _fit(f, strict=False)
    await f.open()
    await _fit(f, strict=False, baseline=baseline)
    f.release("scene", "detail", "portrait", "upgrade")
    await f.terminal()
    width = await f.page.evaluate("innerWidth")
    font = await f.page.evaluate("getComputedStyle(document.documentElement).fontSize")
    await _fit(f, strict=width == 1920 and font == "16px", baseline=baseline)
    await _page_all_slots(f, f.details["eos-0008"]["capacity"]["potential_card_capacity"])
    await f.screenshot("all-tracks-and-last-page")


async def _g3(f):
    # The boot loading seal (index.html `.harvest-scene`) is a fixed piece of terrain art
    # shown before any plot exists; it is page chrome, not a plot reveal, so its own
    # static sources are read from the page and kept out of the reveal ledger.
    boot = set(await f.page.evaluate("()=>[...document.querySelectorAll('.harvest-scene img')].map(n=>new URL(n.getAttribute('src'),location.href).pathname)"))
    assert boot, "boot seal art moved; re-check which requests are page chrome"
    def reveal_requests():
        return [r for r in f.requests if r["path"] not in boot and ("terrain-backgrounds" in r["path"] or "productionBuildingUniform" in r["path"] or "Eos%20Worker" in r["path"] or "Eos Worker" in r["path"])]
    await asyncio.sleep(0.1)
    assert not reveal_requests(), reveal_requests()
    await f.module("table", "m=>m.render()")
    await asyncio.sleep(0.1)
    assert not reveal_requests(), reveal_requests()
    await f.open()
    await asyncio.sleep(0.1)
    assert [r for r in reveal_requests() if "terrain-backgrounds" in r["path"] or "productionBuildingUniform" in r["path"]], f.requests
    assert len({r["path"] for r in reveal_requests()}) <= 2, reveal_requests()
    assert not [r for r in f.requests if "/api/plots/" in r["path"] and "eos-0008" not in r["path"]]


async def _g4(f):
    await f.open()
    await f.filmstrip("initial-veil", 0.12)
    f.release("scene")
    await asyncio.sleep(0.4)
    # The opaque `.eos-worker-cover` is retired: mountPlotPresentation hides it on every
    # mount (pinned by test_eos_p5_contract). Worker tiles are now permanent frames, and
    # the workers' negative space is the portraits themselves: none exists while the
    # detail is held (inert, empty scaffold tiles), and each managed portrait stays
    # unpainted (opacity 0 / hidden) until its portrait request is released.
    state = await f.band().evaluate("""band=>{
      const scene=band.querySelector('.editor-scene'),veil=band.querySelector('.eos-scenic-veil'),cover=band.querySelector('.eos-worker-cover');
      const s=getComputedStyle(scene),v=veil&&getComputedStyle(veil);
      const cells=[...band.querySelectorAll('.slot-tile-cell')];
      return {background:s.backgroundImage,terrain:s.getPropertyValue('--scene-terrain'),veil:veil?.hidden?'0':v?.opacity??'0',
        coverShown:!!cover&&getComputedStyle(cover).display!=='none',cells:cells.length,
        live:cells.filter(n=>!n.inert||n.querySelector('img')).length};
    }""")
    assert state["veil"] == "0", state
    assert "url(" in state["background"] or "url(" in state["terrain"], state
    assert not state["coverShown"], state
    assert state["cells"] > 0 and state["live"] == 0, state
    await f.screenshot("scene-visible-worker-negative-space")
    f.release("detail")
    portraits = f.band().locator(".slot-tile-cell img.eos-portrait-fill")
    await portraits.first.wait_for(state="attached")
    await asyncio.sleep(0.1)
    painted = await portraits.evaluate_all("nodes=>nodes.filter(n=>{const s=getComputedStyle(n);return s.visibility!=='hidden'&&Number(s.opacity)>0}).length")
    assert painted == 0, "Held portraits are painted before their release"
    portrait = portraits.first
    box = await portrait.evaluate("n=>{const r=n.closest('.slot-tile').getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height}}")
    assert box and box["width"] > 20, box
    clip = {"x":box["x"]+box["width"]*.5-5,"y":box["y"]+box["height"]*.5-5,"width":10,"height":10}
    await portrait.evaluate("n=>n.style.background='rgb(255,0,255)'")
    pink = Image.open(io.BytesIO(await f.page.screenshot(clip=clip))).convert("RGB").tobytes()
    await portrait.evaluate("n=>n.style.background='rgb(0,255,0)'")
    green = Image.open(io.BytesIO(await f.page.screenshot(clip=clip))).convert("RGB").tobytes()
    assert pink == green, "Held portrait leaks changing pixels"
    await portrait.evaluate("n=>n.style.background=''")
    await f.filmstrip("portraits-held", 0.2)


async def _g5(f):
    # A skinned worker's candidates are now only that skin's URLs (editorCardImageHtml
    # filters to the skin; there is no fall back to the unskinned card). The primary
    # candidate (the skin's .jpg) fails; the next candidate (the same skin's .png)
    # must be the one decoded and shown.
    primary = lambda path: "/eos-skin/" in path and urlparse(path).path.endswith(".jpg")
    f.fail_primary = primary
    await f.page.evaluate("eosProbe.blockDecode=true")
    f.release("scene", "portrait", "detail", "upgrade")
    await f.open()
    await f.page.wait_for_function("eosProbe.pending.length > 0")
    decoded = await f.trace()
    assert any(d["managed"] and d["connected"] and d["done"] is None for d in decoded["decodes"])
    # The opaque worker cover is retired (see G4); a portrait whose decode is held is unpainted.
    assert await f.band().locator(".slot-tile-cell img.eos-portrait-fill").evaluate_all(
        "nodes=>nodes.filter(n=>{const s=getComputedStyle(n);return s.visibility!=='hidden'&&Number(s.opacity)>0}).length") == 0
    assert await f.band().locator("img[data-eos-managed]").count() > 0
    assert any(primary(r["path"]) for r in f.requests)
    await f.page.evaluate("eosProbe.releaseDecode()")
    await f.terminal()
    actual = await f.band().locator("img[data-eos-managed]").evaluate_all("nodes=>nodes.map(n=>({src:n.currentSrc,decoded:eosProbe.decodes.some(d=>d.node===n&&d.done!==null&&d.src===n.currentSrc)}))")
    assert actual and all(item["decoded"] and not primary(item["src"]) for item in actual), actual
    assert [item for item in actual if "/eos-skin/" in item["src"]], actual
    await _page_all_slots(f, 5)
    await f.page.wait_for_function("[...document.querySelectorAll('img[data-eos-managed]')].filter(n=>n.closest('.editor-band')).every(n=>n.dataset.eosOutcome==='decoded')")
    await f.screenshot("selected-dom-candidate-decoded")


async def _g6(f):
    f.release("detail", "upgrade")
    await f.open()
    await f.terminal()
    assert "Art unavailable" in await f.band().inner_text()
    assert "Eos Worker 1" in await f.band().inner_text()
    assert "unavailable" in (await f.band().locator('[role="status"]').inner_text()).lower()
    assert await f.band().evaluate("b=>!getComputedStyle(b).getPropertyValue('--scene-terrain').includes('url(')")
    before = await f.band().inner_html()
    data_requests = len([r for r in f.requests if "/api/plots/" in r["path"]])
    # The "Retry art" button is retired (eos.js: "gone at his instruction"; art recovery runs
    # on its own bounded schedule and the status line says when art is unavailable), so the
    # late-asset step is the one non-opening action left: the assets that finally answer
    # must neither change the frozen fallback, replay the entrance, recentre, nor re-read
    # the plot's data.
    assert not await f.band().get_by_role("button", name="Retry art", exact=False).count()
    async def late_assets():
        f.release("scene", "portrait")
        await asyncio.sleep(0.4)
        assert await f.band().inner_html() == before, "Late asset changed frozen fallback"
    await _no_new_gesture(f, late_assets)
    await f.screenshot("frozen-named-fallback")
    assert len([r for r in f.requests if "/api/plots/" in r["path"]]) == data_requests
    _stable(await f.trace())


async def _g7(f):
    f.release("scene", "portrait", "detail", "upgrade")
    await f.open()
    await f.terminal()
    await asyncio.sleep(0.45)
    before = await f.trace()
    await f.page.locator('tr.plot-row[data-deed-uid="eos-0008"]').click()
    await f.open()
    await f.filmstrip("warm-reopen", 0.55)
    await f.terminal()
    trace = await f.trace()
    fresh = trace["animations"][len(before["animations"]):]
    assert fresh, "Explicit reopen was lifetime-banned from entrance"
    assert all(a["start"] - min(x["start"] for x in fresh) < 200 for a in fresh)
    assert not await f.band().locator(".expand-loading,.skeleton,[class*='skeleton']").count()
    assert not [a for a in fresh if a["options"].get("duration", 0) >= 900]
    assert len([a for a in fresh if a["options"].get("duration") == 300]) <= 1


async def _g8(f):
    f.release("scene", "portrait", "detail")
    await f.page.evaluate("eosProbe.blockDecode=true")
    await f.open()
    await f.page.wait_for_function("eosProbe.pending.length>0")
    await f.page.evaluate("eosProbe.oldNodes=[...document.querySelectorAll('img[data-eos-managed]')];eosProbe.oldResolves=eosProbe.pending.splice(0)")
    await f.module("rows", "(m,uid)=>m.updateMountedRow(uid)", "eos-0008")
    await f.page.wait_for_function("eosProbe.pending.length>0")
    # A remount no longer replaces managed nodes: the patch keeps every in-flight portrait
    # node (rows.js morph keeps a picture of the same card), so the old replace-node
    # scenario cannot be built. The guard's property is that a decode started before the
    # remount cannot settle what the remount shows: the kept nodes get a fresh decode (the
    # wait above), and releasing the superseded decodes reveals nothing -- no portrait is
    # settled or painted (the opaque worker cover that used to prove it is retired, see G4).
    kept = await f.page.evaluate("""()=>{const now=[...document.querySelectorAll('img[data-eos-managed]')];
      return {old:eosProbe.oldNodes.length,connected:eosProbe.oldNodes.filter(n=>n.isConnected).length,now:now.length,
        same:now.filter(n=>eosProbe.oldNodes.includes(n)).length}}""")
    assert kept["old"] and kept["connected"] == kept["old"] == kept["now"] == kept["same"], kept
    await f.page.evaluate("eosProbe.oldResolves.forEach(done=>done())")
    await asyncio.sleep(0.05)
    stale = await f.band().evaluate("""b=>{const images=[...b.querySelectorAll('img[data-eos-managed]')];
      return {settled:images.filter(n=>n.dataset.eosOutcome==='decoded').length,
        painted:images.filter(n=>n.matches('.eos-portrait-fill')).filter(n=>{const s=getComputedStyle(n);return s.visibility!=='hidden'&&Number(s.opacity)>0}).length}}""")
    assert stale == {"settled": 0, "painted": 0}, "Superseded decode settled the remounted plot"
    await f.page.evaluate("eosProbe.releaseDecode()")
    await f.page.wait_for_function("eosProbe.animations.some(a=>a.animation.playState==='running')")
    f.release("upgrade")
    remove = f.band().locator('[data-slot-action="remove"][data-group-id="worker"]').first
    assert await remove.count(), "Representative fixture must expose a real stage control"
    await remove.click(force=True)
    await _staged_removal(f)
    staged = await f.module("staging", "m=>m.CERES_STAGE.length")
    assert staged == 1
    await f.terminal()
    async def restore():
        await f.band().locator('[data-slot-action="restore"][data-group-id="worker"]').first.click()
    await _no_new_gesture(f, restore)
    assert await f.module("staging", "m=>m.CERES_STAGE.length") == 0
    assert not await f.band().evaluate("b=>b.getAnimations({subtree:true}).some(a=>a.playState==='running')")


async def _g9(f):
    await f.open()
    await f.page.locator('tr.plot-row[data-deed-uid="eos-0008"]').click()
    await f.open()
    assert len([r for r in f.requests if "/api/plots/eos-0008" in r["path"]]) == 1, "Reopen duplicated in-flight detail"
    old_gate = f.gates["detail"]
    f.gates["detail"] = asyncio.Event()
    # A non-quiet loadBoard now closes every open plot on purpose (board.js: "All plots
    # should load closed"); the same-page board re-read that keeps open plots is the
    # quiet one, which is the generation change this guard is about.
    await f.module("board", "m=>{m.loadBoard({quiet:true});return true}")
    await f.page.wait_for_function("document.querySelector('.editor-band[data-plot-state=preparing]')!==null")
    old_gate.set()
    f.release("scene", "portrait")
    await asyncio.sleep(0.45)
    assert await f.module("rows", "m=>m.LOADING_PLOTS.has('eos-0008')"), "Old cleanup cleared current generation loading"
    assert await f.band().get_attribute("data-plot-state") not in ("ready", "degraded")
    f.release("detail", "upgrade")
    await f.terminal()
    assert "Eos Worker 1" in await f.band().inner_text()


async def _g10(f):
    f.release("scene", "portrait", "detail", "upgrade")
    await f.open()
    await f.terminal()
    await asyncio.sleep(0.45)
    async def remount():
        await f.page.evaluate("window.scrollTo({top:document.scrollingElement.scrollHeight,behavior:'instant'})")
        await f.page.wait_for_function("!document.querySelector('tr.plot-row[data-deed-uid=\"eos-0008\"]')")
        await f.page.evaluate("window.scrollTo({top:0,behavior:'instant'})")
        await f.page.wait_for_selector('tr.plot-row[data-deed-uid="eos-0008"]')
    await _no_new_gesture(f, remount)
    assert "Eos Worker 1" in await f.band().inner_text()
    await _no_new_gesture(f, lambda:f.module("table", "m=>m.render()"))
    await _no_new_gesture(f, lambda:f.module("board", "m=>m.loadBoard({quiet:true})"))  # see G9
    assert "Eos Worker 1" in await f.band().inner_text()
    assert not [r for r in f.requests if "/api/plots/" in r["path"] and "eos-0008" not in r["path"]]


async def _g11(f):
    target = await f.open()
    assert abs(await f.page.evaluate("scrollY") - target["target"]) <= 0.5
    f.release("scene", "detail", "portrait", "upgrade")
    await f.terminal()
    trace = await f.trace()
    assert not trace["animations"], trace["animations"]
    assert all("smooth" not in json.dumps(w["args"]) for w in trace["writes"])
    await f.page.locator('tr.plot-row[data-deed-uid="eos-0008"]').click()
    await f.page.emulate_media(reduced_motion="no-preference")
    target = await f.open()
    await f.page.emulate_media(reduced_motion="reduce")
    await asyncio.sleep(0.05)
    assert abs(await f.page.evaluate("scrollY") - target["target"]) <= 0.5
    assert not await f.band().evaluate("b=>b.getAnimations({subtree:true}).some(a=>a.playState==='running')")


async def _g12(f):
    f.release("scene", "detail", "portrait", "upgrade")
    await f.open()
    await f.terminal()
    capacity = f.details["eos-0008"]["capacity"]["potential_card_capacity"]
    await _page_all_slots(f, capacity)
    assert not [r for r in f.requests if "Eos Worker" in r["path"]], "Text-only or absent-art workers fetched portraits"


async def _g13(f):
    f.release("scene", "detail", "portrait", "upgrade")
    await f.open()
    scene = lambda:f.band().locator(".editor-scene").evaluate("n=>{const s=getComputedStyle(n,'::before');return {size:s.backgroundSize,position:s.backgroundPosition,y:s.getPropertyValue('--scene-y'),height:n.getBoundingClientRect().height}}")
    initial = await scene()
    await f.terminal()
    await asyncio.sleep(0.4)
    assert await scene() == initial
    tile = f.band().locator('[data-slot-action="choose"], [data-slot-action="add"], [data-slot-action="replace"]').first
    assert await tile.count(), "Fixture must expose a picker control"
    await tile.click()
    await asyncio.sleep(0.15)
    assert await scene() == initial, "Picker recropped the worksite"
    assert await f.band().evaluate("n=>getComputedStyle(n).overflowY") == "visible"
    assert await f.band().evaluate("n=>[...n.querySelectorAll('.eos-scenic-veil,.eos-worker-cover')].every(c=>getComputedStyle(c).pointerEvents==='none')")
    await f.screenshot("picker-preserves-worksite-groundline")


async def _g14(f, mutation=None):
    f.release("scene", "detail", "portrait", "upgrade")
    await f.open()
    await f.terminal()
    remove = f.band().locator('[data-slot-action="remove"][data-group-id="worker"]').first
    await remove.click()
    await _staged_removal(f)
    await f.module("staging", """(m,notices)=>{
      if(m.CERES_STAGE.length!==1)throw new Error('Expected one genuinely staged removal');
      const entry=m.CERES_STAGE[0];
      entry._notices=notices;
      // The game only reports a broken pair for a card that was part of it.
      entry._previous_asset={...(entry._previous_asset||entry._asset),land_abilities:[0,1,2].map(i=>['BLOODLINE',1,`Eos${i}`])};
    }""", f.details["eos-0008"]["notices"])
    await f.module("rows", "m=>m.updateMountedRow('eos-0008')")
    if mutation:
        assert await f.page.evaluate(mutation), "G14 named disclosure mutation landed"
    before = await f.band().evaluate("b=>b.getBoundingClientRect().height")
    assert await f.page.locator('[data-eos-details], .eos-details').count() == 0, "G14 unrequested disclosure is absent"
    # The plot-facts line is gone (editor.js renders facts = ''); the plot's staged-change
    # facts are the change badges in the worker controls line, shown exactly once.
    assert await f.page.locator('.slot-editor .editor-change-badges').count() == 1, "G14 plot facts are not duplicated"
    for i in range(3):
        action = f.page.get_by_role("button", name=f"Inspect companion {i}", exact=True)
        assert await action.count() == 1 and await action.is_visible(), "G14 unique notice actions survive without disclosure"
        await action.wait_for(state="visible")
        await action.focus()
        assert await action.evaluate("n=>document.activeElement===n")
    assert await f.band().evaluate("b=>b.getBoundingClientRect().height") == before
    # Warnings about the whole plot sit behind one button that says how many more there are.
    plot_wide = f.page.locator(".editor-plot-warning")
    await expect(plot_wide.locator("> summary")).to_contain_text("Notice 0:")
    await expect(plot_wide.locator("> summary small")).to_have_text("+2")
    assert await plot_wide.evaluate("""warning => {
      const button = warning.querySelector('summary > .ceres-btn').getBoundingClientRect();
      const count = warning.querySelector('summary small').getBoundingClientRect();
      return count.width > 0 && count.left >= button.left && count.right <= button.right;
    }"""), "G14 the number of further warnings is never cut off"
    await plot_wide.locator("> summary").click()
    for i in range(3):
        await expect(plot_wide.locator(".plot-warning-list").get_by_text(f"Notice {i}:", exact=False)).to_be_visible()
    assert await f.band().evaluate("b=>!b.contains(document.querySelector('[data-notice-action]'))")
    await f.screenshot("notice-actions-without-disclosure")


@pytest.mark.parametrize("mutation,script,message", [
    ("restore_details", "()=>{const el=document.createElement('button');el.dataset.eosDetails='';el.textContent='Details';document.querySelector('.slot-editor-footer').append(el);return !!document.querySelector('[data-eos-details]');}", "G14 unrequested disclosure is absent"),
    ("restore_disclosure_panel", "()=>{const el=document.createElement('div');el.className='eos-details';document.querySelector('.slot-editor').append(el);return !!document.querySelector('.eos-details');}", "G14 unrequested disclosure is absent"),
    ("duplicate_plot_facts", "()=>{const el=document.querySelector('.slot-editor .editor-change-badges');el.parentElement.append(el.cloneNode(true));return document.querySelectorAll('.slot-editor .editor-change-badges').length===2;}", "G14 plot facts are not duplicated"),
    ("drop_notice_action", "()=>{const el=[...document.querySelectorAll('[data-notice-action]')].find(n=>n.textContent.includes('Inspect companion 0'));if(!el)return false;el.remove();return ![...document.querySelectorAll('[data-notice-action]')].some(n=>n.textContent.includes('Inspect companion 0'));}", "G14 unique notice actions survive without disclosure"),
])
def test_g14_disclosure_corrections_reject_named_mutations(mutation, script, message, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, long=True)

    async def run():
        async with _browser(board, details, tmp_path / f"G14-{mutation}") as f:
            with pytest.raises(AssertionError, match=message):
                await _g14(f, mutation=script)

    _run(run())


@pytest.mark.parametrize("mutation", [None, "hide_narrow_multiplier", "hide_narrow_cost"])
def test_g14_narrow_facts_remain_accessible_without_disclosure(mutation, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, long=True)
    details['eos-0008'].update(multiplier_parts={'totem_boost': .1}, grain_cost_per_hour=42)

    # The narrow band profile (width < 62em, eos.js plotGeometryProfile) and the desktop table
    # (e > 1279px, i.e. > 80em) no longer overlap: a narrow plot is the phone card view's plot
    # sheet, by design. The plot-facts line is gone there too (editor.js renders facts = ''); the
    # sheet carries the same two facts itself -- the production modifiers in its Total PP stat
    # (named by the stat's accessible text) and the food cost in its Resource flow block. They
    # must stay visible and exposed to assistive technology without any disclosure.
    multiplier, cost = ".mobile-plot-sheet .mobile-plot-total-pp", ".mobile-plot-sheet .mobile-plot-resource-flow"

    async def run():
        async with _browser(board, details, tmp_path / f"G14-{mutation or 'narrow-facts'}", width=850) as f:
            f.release("scene", "detail", "portrait", "upgrade")
            assert await f.page.evaluate("document.documentElement.classList.contains('ceres-lw-le-1279')"), "850px is the phone card view"
            card = f.page.locator('article.plot-card[data-deed-uid="eos-0008"]')
            await card.scroll_into_view_if_needed()
            await card.click()
            await f.page.wait_for_function("()=>/^(ready|degraded)$/.test(document.querySelector('.mobile-plot-sheet .editor-band')?.dataset.plotState)", timeout=8000)
            facts = f.page.locator(f"{multiplier}, {cost}")
            assert await facts.count() == 2, "G14 narrow fixture carries multiplier and cost"
            assert "Food/hr" in await f.page.locator(cost).inner_text() and "42" in await f.page.locator(cost).inner_text()
            if mutation:
                selector = multiplier if mutation == 'hide_narrow_multiplier' else cost
                await f.page.locator(selector).evaluate("el=>el.style.display='none'")
                assert await f.page.locator(selector).evaluate("el=>getComputedStyle(el).display==='none'"), f"{mutation} landed"

            async def check():
                assert await facts.evaluate_all("els=>els.every(el=>{for(let n=el;n;n=n.parentElement){const s=getComputedStyle(n);if(s.display==='none'||s.visibility==='hidden'||n.inert||n.getAttribute('aria-hidden')==='true')return false;}return !!el.textContent.trim();})"), "G14 narrow facts stay in accessibility tree"
                client = await f.page.context.new_cdp_session(f.page)
                try:
                    tree = await client.send('Accessibility.getFullAXTree')
                    names = [node.get('name', {}).get('value', '') for node in tree['nodes'] if not node.get('ignored')]
                    assert any('Totem: +' in name and 'Production modifiers total' in name for name in names), "G14 narrow multiplier text is exposed to assistive technology"
                    assert any(name.strip() in ('−42', '-42') for name in names), "G14 narrow cost value is exposed to assistive technology"
                finally:
                    await client.detach()

            if mutation:
                with pytest.raises(AssertionError, match="G14 narrow facts stay in accessibility tree"):
                    await check()
            else:
                await check()

    _run(run())


async def _g15(f):
    async with _browser(f.board, f.details, f.artifact / "same-head-baseline", baseline=True) as baseline:
        await asyncio.sleep(0.35)
        expected = {(r["path"],r["method"]) for r in baseline.requests if r["kind"] in ("fetch","xhr","image")}
        actual = {(r["path"],r["method"]) for r in f.requests if r["kind"] in ("fetch","xhr","image")}
        assert actual <= expected, {"extra_initial_requests":sorted(actual-expected)}
        baseline_trace = await baseline.trace()
        current_trace = await f.trace()
        timings = {"baseline":baseline_trace["longTasks"],"current":current_trace["longTasks"]}
        (f.artifact / "board-task-baseline.json").write_text(json.dumps(timings, indent=2))
        assert not current_trace["animations"] and not current_trace["decodes"]
    await f.open()
    await f.open("eos-0009")
    await f.open("eos-0010")
    await asyncio.sleep(0.1)
    assert 0 < f.peak <= 4, f.peak
    for uid in ("eos-0008", "eos-0009", "eos-0010"):
        await f.page.locator(f'tr.plot-row[data-deed-uid="{uid}"]').click()
    count = len(f.requests)
    f.release("scene", "detail", "portrait", "upgrade")
    await asyncio.sleep(0.5)
    assert not [r for r in f.requests[count:] if r["kind"] == "image"], "Closed queue launched new work"
    trace = await f.trace()
    assert all(a["options"].get("iterations", 1) != "Infinity" for a in trace["animations"])
    assert not await f.page.evaluate("[...document.querySelectorAll('.editor-band *')].some(n=>getComputedStyle(n).willChange!=='auto')")
    assert not [r for r in trace["reads"] if "centre" in r["stack"].lower() and "step" in r["stack"].lower()], trace["reads"]


async def _g16(f):
    target = await f.open()
    for _ in range(20):
        await f.page.keyboard.press("Tab")
        assert not await f.page.evaluate("document.activeElement?.closest('.editor-band [inert]')!==null")
    status = f.band().locator('[role="status"]')
    assert await status.count()
    assert await status.first.get_attribute("aria-live") in ("polite", None)
    close = f.band().get_by_role("button", name="Close", exact=False)
    assert await close.count() and await close.first.is_visible()
    f.fail_detail = True
    f.release("detail")
    await f.page.wait_for_selector('.editor-band[data-plot-state="error"]')
    retry = f.band().get_by_role("button", name="Retry", exact=True)
    if not await retry.count():
        retry = f.band().get_by_role("link", name="Retry", exact=True)
    assert await retry.count()
    await retry.focus()
    f.fail_detail = False
    f.release("scene", "portrait", "upgrade")
    await _no_new_gesture(f, lambda:f.page.keyboard.press("Enter"))
    await f.terminal()
    assert not await f.band().locator('[data-slot-action][inert]').count()
    assert "eos-0008" not in await status.first.inner_text()
    assert target["focusUnchanged"]


async def _g17(f):
    uid = "eos-0000" if len(f.details) == 1 else "eos-0008"
    snapshot = await f.open(uid)
    await f.filmstrip("centre-cold", 0.45)
    assert abs(await f.page.evaluate("scrollY") - snapshot["target"]) <= 0.5, snapshot
    assert await f.page.evaluate("scrollX") == snapshot["x"]
    await asyncio.sleep(0.25)
    assert abs(await f.page.evaluate("scrollY") - snapshot["target"]) <= 0.5
    f.release("scene", "detail", "portrait", "upgrade")
    await f.terminal(uid)
    await asyncio.sleep(0.5)
    assert abs(await f.page.evaluate("scrollY") - snapshot["target"]) <= 0.5
    _stable(await f.trace())
    if snapshot["target"] not in (0, snapshot["extent"]):
        offset = await f.band(uid).evaluate("""b=>{const row=b.closest('tr.expand-row').previousElementSibling;
          const line=Math.max(0,...['header.board-header','#table-head-sticky'].map(s=>document.querySelector(s)?.getBoundingClientRect().bottom||0));
          return row.getBoundingClientRect().top-line}""")
        assert abs(offset) <= 0.5, offset
    (f.artifact / "centre-arithmetic.json").write_text(json.dumps(snapshot, indent=2))


async def _g18(f):
    await f.page.evaluate("""() => {
      const first=document.querySelector('tr.plot-row');
      const height=first.getBoundingClientRect().height,top=first.getBoundingClientRect().top+scrollY;
      window.scrollTo({top:top+height*60,behavior:'instant'});
    }""")
    await asyncio.sleep(0.1)
    uid = await f.page.evaluate("""()=>[...document.querySelectorAll('tr.plot-row')].filter(r=>{
      const b=r.getBoundingClientRect();return b.top>innerHeight*.65 && b.bottom<innerHeight;
    }).at(-1)?.dataset.deedUid""")
    assert uid, "Virtual fixture needs a target near the viewport bottom"
    old = await f.module("table", "m=>m.captureTableAnchor()")
    assert old and "viewportEpoch" in old
    old["uid"] = uid
    old["top"] = (await f.page.locator(f'tr.plot-row[data-deed-uid="{uid}"]').bounding_box())["y"] - 180
    mounted = await f.page.locator("tr.plot-row").evaluate_all("nodes=>nodes.map(n=>n.dataset.deedUid)")
    target = await f.open(uid)
    await f.module("rows", "(m,uid)=>m.EXPANDED_HEIGHTS.set(uid,1)", uid)
    await f.module("table", "(m,anchor)=>m.eosGuardRenderVirtualWindow(true,anchor)", old)
    f.release("scene", "detail", "portrait", "upgrade")
    await f.filmstrip("virtual-window-during-centre", 0.45)
    trace = await f.trace()
    # The forced render above measures the reserved band against the stale cached height
    # and re-renders from inside itself (table.js: `if (rowsChanged || expandedChanged)
    # renderVirtualWindow(false, anchor)`). That nested correction is no longer forced
    # it re-windows only when the window moved -- so it is recognised by its nesting.
    renders = [r for r in trace["virtualRenders"] if r["t"] >= trace["opened"]]
    assert [r for r in renders if r["force"]], "Forced virtual render did not run"
    assert [r for r in renders if r["depth"] >= 2], "Nested height-correction render did not run"
    assert any(frame["mounted"] != mounted for frame in trace["frames"]), "No actual virtual-window boundary crossed: guard is NOT exercised"
    assert abs(await f.page.evaluate("scrollY") - target["target"]) <= 0.5
    before = await f.page.evaluate("scrollY")
    await f.module("table", "(m,arg)=>{m.refreshVirtualLayout(arg.uid,arg.anchor);requestAnimationFrame(()=>m.refreshVirtualLayout(arg.uid,arg.anchor));}", {"uid":uid,"anchor":old})
    await asyncio.sleep(0.1)
    assert abs(await f.page.evaluate("scrollY") - before) <= 0.5, "Queued stale anchor restored after lease release"
    assert not [w for w in (await f.trace())["writes"] if w["name"] == "scrollBy" and "restoreTableAnchor" in w["stack"] and w["t"] >= trace["frames"][0]["t"]], "Virtual anchor fought centre"
    reads = [r for r in trace["reads"] if r["t"] > trace["frames"][0]["t"] + 30 and r["t"] < trace["frames"][0]["t"] + 290]
    # The glide re-reads where the plot is on every frame, because the page still grows while it opens
    # (eos.js centreReservedPlot `goal`), and that growth makes eos.js check the window's size (`geometrySnapshot`).
    # Nothing else in eos.js may measure the page meanwhile.
    assert [r for r in reads if "at goal " in r["stack"]], "The opening glide no longer re-reads its goal"
    assert not [r for r in reads if "at goal " not in r["stack"] and "geometrySnapshot" not in r["stack"]], "Eos performed other geometry reads during the opening glide"
    await f.terminal(uid)
    await f.page.locator(f'tr.plot-row[data-deed-uid="{uid}"]').click()
    await f.open(uid)
    await f.page.mouse.wheel(0, 170)
    await asyncio.sleep(0.08)
    cancellation = await f.trace()
    count = len([w for w in cancellation["writes"] if "/eos.js" in w["stack"]])
    await asyncio.sleep(0.35)
    assert len([w for w in (await f.trace())["writes"] if "/eos.js" in w["stack"]]) == count


WORKSITE_CONTROL = '.slot-editor-footer .harvest-bar-cog[data-slot-action="open-worksite-modal"]'
HOLD_PORTRAIT_REVEAL = ("eos.js", "const CARD_RELEASE_MS = 1800;", "const CARD_RELEASE_MS = 30000;")


@pytest.mark.parametrize("width", (390, 1600))
def test_manage_building_shows_current_outputs_and_only_the_next_upgrade(width, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, count=15, capacity=20)
    uid = "eos-0008"
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    recipes = [
        {"name": name, "symbol": symbol, "inputs": {"Grain": "3"},
         "pp": 400, "effort_pp": 360, "hours": 1, "units_per_hour": 1}
        for name, symbol in (("Dreidak Bites", "DREIDAK"), ("Karn Mix", "KARNMIX"), ("Lathemeal", "LATHEMEAL"))
    ]
    building = {
        "name": "Mill", "level": 2, "pp_per_hour": 12000, "cap": 40000, "level_cap": 40000,
        "queue_slots": 4, "slots_used": 20, "slots_total": 20, "foreman": "Eos Worker 1",
        "dec_stake": 40000, "can_specialize": True, "specializations": ["DREIDAK", "LATHEMEAL"],
    }
    targets = [
        {"name": "Mill", "level": level, "level_cap": 60000, "slots_total": 30, "queue_slots": 6,
         "can_specialize": True, "orders": recipes, "discount": .1,
         "construction": {"construction_pp_required": 2_000_000, "DEC": 1000},
        }
        for level in (3, 4, 5)
    ]
    from ceres.land199_buildings import BUILDINGS, building_projection

    targets += [building_projection(name, 1, "Desert", []) for name in BUILDINGS]
    assert all(target is not None for target in targets)
    for plot in (row, details[uid]):
        plot.update(building=building, building_targets=targets, terrain="Desert", swap_targets=[
            {"target": "stone", "worksite_name": "Quarry", "is_current": False},
        ])

    async def run():
        async with _browser(board, details, tmp_path / "manage-building", width=width) as fixture:
            async def building_art(route):
                relative = urlsplit(route.request.url).path.split("/land/land199/buildings/", 1)[1]
                art = STATIC / "assets/land/land199/buildings" / relative
                if art.is_file():
                    await route.fulfill(path=art)
                else:
                    await route.fallback()

            async def resource_art(route):
                relative = urlsplit(route.request.url).path.split("/resources/", 1)[1]
                art = STATIC / "assets/resources" / relative
                if art.is_file():
                    await route.fulfill(path=art)
                else:
                    await route.fallback()

            await fixture.page.route("**/resources/**", resource_art)
            await fixture.page.route("**/land/land199/buildings/**", building_art)
            async def refuse_worksite_preview(route):
                assert route.request.post_data_json == {"target": "stone", "time_crystals": 0}
                await route.fulfill(status=400, json={"detail": "Fixture preview only"})

            await fixture.page.route(f"**/api/plots/{uid}/worksite-preview*", refuse_worksite_preview)
            fixture.release("scene", "detail", "portrait", "upgrade")
            if width < 1280:
                await fixture.page.locator(f'article.plot-card[data-deed-uid="{uid}"]').click()
                band = fixture.page.locator(".mobile-plot-sheet")
            else:
                await fixture.open(uid)
                band = fixture.band(uid)
            await band.locator('.harvest-bar-cog[data-slot-action="open-worksite-modal"]').click()
            manage = fixture.page.locator("#worksite-modal-overlay")
            await expect(manage.get_by_role("heading", name="Upgrade to level 3")).to_be_visible()
            await expect(manage.locator(".ws-current-outputs")).to_contain_text("Dreidak Bites")
            await expect(manage.locator(".ws-current-outputs")).to_contain_text("Lathemeal")
            await expect(manage.locator(".ws-current-outputs")).not_to_contain_text("Karn Mix")
            await expect(manage.locator("[data-l199-building], [data-worksite-action='select-tile']")).to_have_count(0)
            select = manage.locator("[data-building-specialization]")
            await expect(select.locator("option")).to_have_count(2)
            await expect(select.locator("option[value='KARNMIX']")).to_have_text("Karn Mix")
            await select.evaluate("""input => {
              input.value = 'KARNMIX';
              input.dispatchEvent(new Event('change', { bubbles: true }));
            }""")
            await expect(manage.locator("[data-specialization-summary]")).to_contain_text("Karn Mix")
            geometry = await manage.locator(".hm-body").evaluate("""body => ({
              scroll:body.scrollHeight, height:body.clientHeight,
              parts:[...body.querySelectorAll('.ws-manage-layout > .hm-card')].map(panel => ({
                height:panel.offsetHeight, rows:[...panel.children].map(node => [node.className, node.offsetHeight])
              }))
            })""")
            assert geometry["scroll"] <= geometry["height"] + 1, geometry
            await expect(manage.locator(".l199-building-selector")).not_to_contain_text("Foreman")
            switch = manage.get_by_role("button", name="Switch structure")
            await expect(switch).to_have_attribute("data-control-density", "comfortable")
            await switch.click()
            catalog = manage.locator(".ws-replacement")
            building_cards = catalog.locator('.ws-catalog-card:not([data-structure-option^="worksite:"])')
            assert await building_cards.count() == len(BUILDINGS)
            assert await building_cards.locator(".ws-catalog-art > img").count() == len(BUILDINGS)
            sawmill = catalog.locator('[data-structure-option="building:Sawmill"]')
            await expect(sawmill.locator(".ws-catalog-outputs")).to_contain_text("Planks")
            await expect(sawmill.locator(".ws-catalog-outputs img")).to_have_count(1)
            await expect(sawmill.locator(".ws-construction")).to_contain_text("Construction PP")
            await expect(manage.get_by_role("link", name="Open Land in Splinterlands")).to_have_count(0)
            await fixture.page.wait_for_function(
                "() => [...document.querySelectorAll('.ws-catalog-card:not([data-structure-option^=\"worksite:\"]) .ws-catalog-art > img')].every(img => img.naturalWidth > 0 && img.clientHeight <= img.parentElement.clientHeight + 1)"
            )
            await fixture.page.screenshot(path=tmp_path / f"structure-catalog-{width}.png", animations="disabled")
            dropdown = manage.get_by_role("combobox", name="Find a structure")
            await dropdown.click()
            await manage.locator(".csel-option").get_by_text("Sawmill", exact=True).click()
            await expect(sawmill.get_by_role("button", name="Select Sawmill")).to_have_attribute("aria-pressed", "true")
            await expect(manage.get_by_role("link", name="Open Land in Splinterlands")).to_be_visible()
            await catalog.get_by_role("button", name="Select Foundry").click()
            await expect(sawmill.get_by_role("button", name="Select Sawmill")).to_have_attribute("aria-pressed", "false")
            await expect(manage.locator("[data-building-stage], [data-building-sign]")).to_have_count(0)
            await catalog.get_by_role("button", name="Select Quarry").click()
            await expect(manage.get_by_role("link", name="Open Land in Splinterlands")).to_have_count(0)
            await expect(manage.get_by_role("heading", name="Review worksite replacement")).to_be_visible()
            await expect(manage.locator("[data-worksite-note]")).to_contain_text("Fixture preview only")
            await manage.get_by_role("button", name="Back to building").click()
            await expect(manage.get_by_role("heading", name="Upgrade to level 3")).to_be_visible()
            await expect(manage.locator("[data-specialization-summary]")).to_contain_text("Karn Mix")

    _run(run())


@pytest.mark.parametrize("undeveloped", (False, True))
def test_existing_worksite_uses_compact_building_preview(undeveloped, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id)
    uid = "eos-0008"
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    current = {"target": "grain_farm", "worksite_name": "Grain Farm", "is_current": True}
    alternative = {"target": "wood_mill", "worksite_name": "Wood Mill", "is_current": False}
    building = {"name": "Mill", "level": 1, "slots_total": 10, "queue_slots": 3,
                "discount": 0, "level_cap": 20000, "box_cost": 1,
                "orders": [{"name": "Dreidak Bites", "level": 1, "pp": 400, "effort_pp": 400}],
                "construction": {"construction_pp_required": 100_000}}
    for plot in (row, details[uid]):
        plot.update(building=None, building_targets=[building], swap_targets=[alternative] if undeveloped else [current, alternative])

    async def run():
        async with _browser(board, details, tmp_path / "worksite-switch", width=1600) as fixture:
            fixture.release("scene", "detail", "portrait", "upgrade")
            await fixture.open(uid)
            await fixture.module("worksite",
                "(m,uid) => import('/static/board.js').then(b => m.openWorksiteModal(b.BOARD.plots.find(p => p.deed_uid === uid)))",
                uid)
            modal = fixture.page.locator("#worksite-modal-overlay")
            if not undeveloped:
                await expect(modal.locator(".ws-manage-current")).to_contain_text("Grain Farm")
                await modal.get_by_role("button", name="Switch structure").click()
            await expect(modal.get_by_role("button", name="Wood Mill")).to_be_visible()
            await modal.locator('[data-l199-building="Mill"]').click()
            assert await modal.get_attribute("data-structure-view") == "build"
            await expect(modal.locator(".ws-manage-layout .l199-building-selector h3")).to_have_text("Build Mill · level 1")
            await expect(modal.locator(".ws-manage-art")).to_be_visible()
            await modal.get_by_text("Production and work-order costs", exact=True).click()
            output = modal.locator(".l199-building-table-scroll tbody th").filter(has_text="Dreidak Bites")
            assert (await output.locator("img").get_attribute("src")).endswith("/dreidak_200.webp")
            assert await output.evaluate("cell => parseFloat(getComputedStyle(cell).paddingInlineStart)") >= 16
            await expect(modal.locator("[data-building-stage]")).to_be_visible()
            await modal.get_by_role("button", name="Back to structures").click()
            await expect(modal.locator('[data-l199-building="Mill"]')).to_be_visible()
            await expect(modal.locator("[data-building-stage]")).to_have_count(0)

    _run(run())


def test_building_picker_starts_at_worker_tiles_and_keeps_power_visible(report, details_by_id, tmp_path):
    from ceres.land199_buildings import building_projection

    board, details = _payload(report, details_by_id, count=15, capacity=20)
    uid = "eos-0008"
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    for plot in (row, details[uid]):
        plot.update(building=building_projection("Mill", 2, "Mountain", []), terrain="Mountain")

    async def run():
        async with _browser(board, details, tmp_path / "picker-roster-dock", width=1600, reduced=True) as fixture:
            async def terrain(route):
                asset = STATIC / "assets/web/land/terrain-backgrounds" / urlsplit(route.request.url).path.rsplit("/", 1)[-1]
                if asset.is_file():
                    await route.fulfill(path=asset)
                else:
                    await route.fallback()

            await fixture.page.route("**/terrain-backgrounds/*.webp*", terrain)
            fixture.release("scene", "detail", "portrait", "upgrade")
            await fixture.open(uid)
            band = fixture.band(uid)
            await expect(band).to_have_attribute("data-plot-state", re.compile("^(ready|degraded)$"), timeout=20_000)
            editor = fixture.page.locator(f'tr.expand-row[data-deed-uid="{uid}"] .slot-editor')
            summary = editor.locator(".building-detail-disclosure > summary")
            await expect(summary).to_contain_text("Building production details")
            scene = band.locator(".editor-scene")
            assert "mountain_" in await scene.evaluate("el => getComputedStyle(el, '::before').backgroundImage")
            assert await summary.evaluate("el => getComputedStyle(el).backgroundImage") == "none"
            await expect(summary.locator(".ceres-btn--glass")).to_be_visible()
            scene_rect = await scene.bounding_box()
            summary_rect = await summary.bounding_box()
            assert abs(scene_rect["y"] + scene_rect["height"] - summary_rect["y"] - summary_rect["height"]) <= 1
            glass_rect = await summary.locator(".ceres-btn--glass").bounding_box()
            assert glass_rect["y"] + glass_rect["height"] <= scene_rect["y"] + scene_rect["height"]
            summary_geometry = await summary.evaluate("""summary => {
                const editor = summary.closest('.slot-editor');
                const first = editor.querySelector('.slot-group[data-group-id="worker"] .slot-tile-cell');
                const button = summary.querySelector('.ceres-btn').getBoundingClientRect();
                return { inset: button.left - summary.getBoundingClientRect().left,
                    workerGap: first.getBoundingClientRect().left - button.right };
            }""")
            assert abs(summary_geometry["workerGap"] - summary_geometry["inset"]) <= 3, summary_geometry
            await summary.scroll_into_view_if_needed()
            await fixture.page.screenshot(path=tmp_path / "production-details-collapsed.png", animations="disabled")
            await summary.click()
            await expect(editor.locator(".building-detail-disclosure > .l199-building-facts")).to_be_visible()
            assert abs((await scene.bounding_box())["height"] - scene_rect["height"]) <= 1
            await summary.click()
            await expect(editor.locator(".building-detail-disclosure > .l199-building-facts")).to_be_hidden()

            power = band.locator(".slot-building-power .power-satellite")
            controls = band.locator(".slot-group-controls")
            await expect(power).to_be_visible()
            await expect(controls).to_be_visible()
            gap = await power.evaluate("""core => {
                const controls = core.closest('.slot-group').querySelector('.slot-group-controls');
                return core.getBoundingClientRect().top - Math.max(...[...controls.children]
                  .filter(el => el.getBoundingClientRect().height > 0).map(el => el.getBoundingClientRect().bottom));
            }""")
            assert gap >= 9, gap

            await fixture.module("staging", """async (m, uid) => {
                const {BOARD} = await import('/static/board.js');
                const {updateMountedRow} = await import('/static/rows.js');
                const worker = BOARD.plots.find(plot => plot.deed_uid === uid).workers.at(-1);
                m.CERES_STAGE.push({deed_uid: uid, group_id: 'worker', slot_index: worker.slot - 1,
                  action: 'unstake', asset_ref: worker.asset_ref, _previous_asset: worker});
                updateMountedRow(uid);
            }""", uid)
            tiles = band.locator('.slot-tile-cell > .slot-tile[data-group-id="worker"]')
            grid = band.locator('.slot-group[data-group-id="worker"] > .slot-grid')
            alignment = await grid.evaluate("""roster => {
                const tile = roster.querySelector('.slot-tile-cell > [data-group-id="worker"]');
                const start = roster.getBoundingClientRect().left;
                return {scrollbarStart: start, firstTileStart: tile.getBoundingClientRect().left + roster.scrollLeft};
            }""")
            assert abs(alignment["scrollbarStart"] - alignment["firstTileStart"]) < 1, alignment
            slots = await tiles.evaluate_all("tiles => tiles.map(tile => tile.dataset.slotIndex)")
            target_index = slots[2]
            selected = band.locator(f'.slot-tile-cell > .slot-tile[data-slot-index="{target_index}"]')
            await selected.click()
            await expect(editor.locator('.inline-picker[data-picker="1"]')).to_be_visible()
            picker_close = editor.locator(".picker-close")
            plot_close = band.locator(".eos-close")
            await expect(picker_close).to_be_in_viewport()
            await expect(plot_close).to_be_in_viewport()
            assert await plot_close.evaluate("button => !button.closest('.inline-picker')")
            await expect(plot_close.locator("svg")).to_have_css("animation-name", "none")
            await expect(fixture.page.locator("#table-head-sticky")).to_be_hidden()
            await expect(fixture.page.locator(f'tr.plot-row[data-deed-uid="{uid}"]')).to_be_hidden()
            await expect(controls.locator(":scope > :not(.editor-change-badges)").first).to_be_hidden()
            metrics = band.locator(".editor-picker-change-row .editor-change-badges")
            await expect(metrics).to_be_visible()
            await fixture.page.wait_for_function("""() => {
                const metrics = document.querySelector('.editor-picker-change-row .editor-change-badges');
                const roster = metrics.closest('.slot-group').querySelector('.slot-grid').getBoundingClientRect();
                const first = [...metrics.closest('.slot-group').querySelectorAll('.slot-tile-cell > [data-group-id="worker"]')]
                    .map(tile => tile.getBoundingClientRect())
                    .find(rect => rect.width && rect.left >= roster.left - 1 && rect.right <= roster.right + 1);
                const badge = metrics.getBoundingClientRect();
                return first && badge.top >= roster.bottom && Math.abs(first.left - badge.left) <= 1;
            }""")
            crop = await fixture.module("table", """(m, uid) => {
                const root = document.scrollingElement;
                const core = document.querySelector('.slot-building-power .power-satellite');
                return {y: core.getBoundingClientRect().top, target: m.buildingPickerScrollGoal(uid),
                    scroll: window.scrollY, maxScroll: root.scrollHeight - root.clientHeight,
                    bodyHeight: document.body.style.minHeight};
            }""", uid)
            assert 0 <= crop["y"] <= 22, crop
            await expect(editor.locator(".picker-bar-title [data-picker-results]")).to_be_visible()
            await expect(editor.locator(".picker-footer")).to_have_count(0)
            # The answer to the upgrade read redraws the list, which would drop the rows added below.
            await expect(editor.get_by_text("Checking worker upgrade options…", exact=True)).to_have_count(0)
            await fixture.page.wait_for_load_state("networkidle")
            await _scroll_at_rest(fixture.page)
            assert await fixture.page.evaluate("getComputedStyle(document.documentElement).overflowY") == "hidden"
            picker_list = editor.locator(".candidate-list")
            # Marked as cards, so the worker picker's own wheel code scrolls them, as it does for real worker cards. Bare
            # rows are left to the browser, which on 1.12.34 ignored the first wheel over them (80 of 80) until any later
            # style change on the page (measured on CI, 2026-12-23; the reason is not established).
            await picker_list.evaluate("""list => {
                for (let i = 0; i < 24; i++) {
                    const row = document.createElement('div');
                    row.style.minHeight = '100px';
                    row.dataset.candidateIndex = String(i);
                    list.append(row);
                }
            }""")
            locked_y = await fixture.page.evaluate("scrollY")
            await fixture.page.evaluate("""() => {
                window.wheelLog = [];
                window.addEventListener('wheel', event => { const entry = {at: Math.round(performance.now()), dy: event.deltaY,
                    target: event.target.className || event.target.tagName, list: !!event.target.closest?.('.candidate-list')};
                    window.wheelLog.push(entry); setTimeout(() => { entry.prevented = event.defaultPrevented; }, 0); }, {capture: true, passive: true});
            }""")
            badge_bounds = await metrics.bounding_box()
            await fixture.page.mouse.move(badge_bounds["x"] + 5, badge_bounds["y"] + 5)
            await fixture.page.mouse.wheel(0, -600)
            await asyncio.sleep(0.7)  # two gestures, as a hand makes them: Chromium latches wheel events 500 ms apart to one target
            list_bounds = await picker_list.bounding_box()
            await fixture.page.mouse.move(list_bounds["x"] + 20, list_bounds["y"] + 20)
            await fixture.page.mouse.wheel(0, 460)
            try:
                await fixture.page.wait_for_function("document.querySelector('.candidate-list').scrollTop > 0", timeout=10_000)
            except Exception as error:
                state = await picker_list.evaluate("""list => ({ rows: list.children.length, height: list.clientHeight,
                    content: list.scrollHeight, overflow: getComputedStyle(list).overflowY, box: list.getBoundingClientRect().toJSON(),
                    root: document.documentElement.className, page: scrollY, wheels: window.wheelLog })""")
                await fixture.page.mouse.wheel(0, 460)
                await asyncio.sleep(0.7)
                state["second_try"] = await picker_list.evaluate("list => list.scrollTop")
                raise AssertionError(f"The wheel did not scroll the picker list: {state}") from error
            assert abs(await fixture.page.evaluate("scrollY") - locked_y) <= 1
            await fixture.module("staging", """async (m, {uid, index}) => {
                const {BOARD} = await import('/static/board.js');
                const {editorGroups} = await import('/static/editor.js');
                const {updateMountedRow} = await import('/static/rows.js');
                const row = BOARD.plots.find(plot => plot.deed_uid === uid);
                const group = editorGroups(row).find(group => group.id === 'worker');
                const previous = group.slots[index];
                const worker = {...previous, asset_ref: 'replacement-worker', name: 'Stronger Worker',
                  card_name: 'Stronger Worker', current_harvest_pp: 999999, construction_pp: 999999, base_pp: 999999};
                m.CERES_STAGE.push({deed_uid: uid, group_id: 'worker', slot_index: index, action: 'replace',
                  asset_ref: worker.asset_ref, _asset: worker, _previous_asset: previous, evict_asset_ref: previous.asset_ref});
                m.mutateEditorSlot(row, group, index, worker);
                updateMountedRow(uid);
            }""", {"uid": uid, "index": int(target_index)})
            await fixture.page.keyboard.press("Escape")
            await expect(fixture.page.locator("#table-head-sticky")).to_be_visible()
            assert await fixture.page.evaluate("getComputedStyle(document.documentElement).overflowY") != "hidden"
            assert await tiles.evaluate_all("tiles => tiles.map(tile => tile.dataset.slotIndex)") == slots
            await expect(selected).to_contain_text("Stronger Worker")
            await expect(selected).to_be_in_viewport()

            await band.get_by_role("button", name=re.compile("^Close plot")).click()
            await fixture.open(uid)
            await expect(band).to_have_attribute("data-plot-state", re.compile("^(ready|degraded)$"), timeout=20_000)
            reopened = await tiles.evaluate_all("tiles => tiles.map(tile => tile.dataset.slotIndex)")
            assert reopened.index(target_index) < slots.index(target_index)

            await selected.click()
            await expect(picker_close).to_be_in_viewport()
            await picker_close.click()
            await expect(editor.locator(".inline-picker")).to_be_hidden()
            await expect(band).to_be_visible()

            await selected.click()
            await expect(plot_close).to_be_in_viewport()
            await plot_close.click()
            await expect(editor).to_have_count(0)

    _run(run())


@pytest.mark.parametrize("width", [1600, 390])
def test_remove_staged_blueprint_from_plot(width, report, details_by_id, tmp_path):
    from ceres.land199_buildings import building_projection

    board, details = _payload(report, details_by_id, count=12)
    uid = "eos-0008"
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    for plot in (row, details[uid]):
        plot.update(building=building_projection("Runology Tower", 2, "Mountain", []), terrain="Mountain")

    async def run():
        async with _browser(board, details, tmp_path / "plot-staged-blueprint", width=width, reduced=True) as fixture:
            fixture.release("scene", "detail", "portrait", "upgrade")
            if width == 390:
                await fixture.page.locator(f'article.plot-card[data-deed-uid="{uid}"]').click()
            else:
                await fixture.open(uid)
            await fixture.module("order-plans", """(m, uid) => {
                if (!crypto.randomUUID) crypto.randomUUID = () => 'fixture-staged-blueprint';
                m.saveOrderPlan('goals', {
                    kind:'order', deedUid:uid, label:'Runology Tower III', body:{symbol:'TOWER.L3',qty:2},
                });
            }""", uid)
            plot = (fixture.page.locator("#mobile-plot-sheet") if width == 390
                    else fixture.page.locator(f'tr.expand-row[data-deed-uid="{uid}"] .slot-editor'))
            scene = plot.locator(".editor-scene")
            staged_outline = scene.locator(".editor-worksite-art > .editor-worksite-mark.is-stage-ready")
            await expect(staged_outline).to_be_visible()
            await expect(staged_outline).to_have_css("outline-style", "solid")
            await expect(staged_outline).to_have_css("outline-width", "2px")
            assert await staged_outline.evaluate("""mark => {
                const style = getComputedStyle(mark);
                const probe = document.createElement('span');
                probe.style.color = 'var(--ok)';
                mark.append(probe);
                const green = getComputedStyle(probe).color;
                probe.remove();
                return style.outlineColor === green;
            }""")
            art_host = scene if width == 390 else plot.locator(".editor-band")
            await expect(art_host).to_have_attribute("style", re.compile(r"scene-worksite:.*tower.*3", re.I))
            if width != 390:
                await plot.locator(".editor-worksite-undo-target").hover()
            remove = plot.get_by_role("button", name="Remove Runology Tower III plan")
            await fixture.page.screenshot(path=tmp_path / "staged-blueprint-overlay.png", animations="disabled")
            await remove.click()
            await expect(scene.locator(".editor-worksite-mark")).to_have_count(0)
            await expect(art_host).to_have_attribute("style", re.compile(r"scene-worksite:.*tower.*2", re.I))
            await expect(plot).to_be_visible()

    _run(run())


def test_phone_building_picker_locks_plot_scroll(report, details_by_id, tmp_path):
    from ceres.land199_buildings import building_projection

    board, details = _payload(report, details_by_id, count=15, capacity=20)
    uid = "eos-0008"
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    for plot in (row, details[uid]):
        plot.update(building=building_projection("Mill", 2, "Mountain", []), terrain="Mountain")

    async def run():
        async with _browser(board, details, tmp_path / "phone-picker-scroll", width=390, reduced=True) as fixture:
            fixture.release("scene", "detail", "portrait", "upgrade")
            await fixture.page.locator(f'article.plot-card[data-deed-uid="{uid}"]').click()
            sheet = fixture.page.locator("#mobile-plot-sheet")
            worker = sheet.locator('.slot-tile-cell > [data-slot-action="mobile-details"][data-group-id="worker"]').first
            await expect(sheet.locator(".building-detail-disclosure > summary")).to_be_visible()
            await worker.click()
            await expect(sheet).to_have_class(re.compile("is-picker-docked"))
            assert await fixture.page.evaluate("getComputedStyle(document.documentElement).overflowY") == "hidden"
            candidates = sheet.locator(".candidate-list")
            assert await candidates.evaluate("el => getComputedStyle(el).overflowY") == "auto"
            picker_close = sheet.get_by_role("button", name="Close picker", exact=True)
            plot_close = sheet.get_by_role("button", name="Close plot", exact=True)
            await expect(plot_close).to_be_in_viewport()
            await expect(picker_close).to_be_in_viewport()
            assert await plot_close.evaluate("button => !button.closest('.inline-picker')")
            await picker_close.click()
            await expect(sheet).to_be_visible()
            await expect(sheet).not_to_have_class(re.compile("is-picker-docked"))
            assert await fixture.page.evaluate("getComputedStyle(document.documentElement).overflowY") != "hidden"

            await worker.click()
            await expect(sheet).to_have_class(re.compile("is-picker-docked"))
            await plot_close.click()
            await expect(sheet).to_be_hidden()

    _run(run())


@pytest.mark.parametrize("width", (1600, 390))
def test_plot_states_share_the_scene_and_worker_metrics(width, report, details_by_id, tmp_path):
    from ceres.land199_buildings import building_projection

    board, details = _payload(report, details_by_id, count=4, capacity=20)
    states = (
        dict(resource=None, building=None, worksite_type="", harvest={"state": "no_project"},
             is_powered=False, is_power_core_staked=False, is_energized=False),
        dict(resource=None, building=None, worksite_type="", is_construction=True, harvest={"state": "construction"},
             pending_change={"kind": "worksite_change", "to": "iron", "to_label": "Ore Mine", "pp_required": 100}),
        dict(resource="grain", building=None, worksite_type="Grain Farm", harvest={"state": "idle"}),
        dict(resource=None, building=building_projection("Mill", 2, "Mountain", []), worksite_type="Mill"),
    )
    for index, state in enumerate(states):
        stub = board["plots"][index]
        for plot in (stub, details[stub["deed_uid"]]):
            plot.update(state, terrain="Mountain")
            if index == 0:
                plot["bonus"]["power_core"] = None
                plot["staking_facts"].update(is_power_core_staked=False, is_energized=False)
                plot["capacity"].update(powered_slots=0)
            if index == 2:
                plot["workers"] = plot["workers"][:5]
                plot["capacity"].update(potential_card_capacity=5, worker_count=5, powered_slots=5,
                                        max_workers_allowed=5, card_capacity=5)

    async def run():
        async with _browser(board, details, tmp_path / f"shared-plot-layout-{width}", width=width, reduced=True) as fixture:
            fixture.release("scene", "detail", "portrait", "upgrade")
            for index in range(len(states)):
                uid = f"eos-{index:04d}"
                if width < 1280:
                    await fixture.page.locator(f'article.plot-card[data-deed-uid="{uid}"]').click()
                    plot = fixture.page.locator("#mobile-plot-sheet")
                else:
                    await fixture.open(uid)
                    plot = fixture.page.locator(f'tr.expand-row[data-deed-uid="{uid}"]')
                await expect(plot.locator(".editor-band")).to_have_attribute("data-plot-state", re.compile("^(ready|degraded)$"))
                await expect(plot.locator(".editor-scene")).to_be_visible()
                await expect(plot.locator(".slot-group-controls")).to_be_attached()
                await expect(plot.locator(".slot-capacity-summary")).to_have_count(0)
                pp = plot.locator('.editor-base-pp-cell.is-filled[data-group-id="worker"]')
                await expect(pp).to_have_count(5 if index == 2 else 20)
                await expect(pp.first).to_be_visible()
                if index == 0:
                    await expect(plot.locator(".editor-plot-warning > summary")).to_be_visible()
                    await expect(plot.locator('.slot-editor > .plot-warning-list')).to_have_count(0)
                    await expect(plot.get_by_text("No worksite yet", exact=False).first).to_be_visible()
                if index == 1:
                    await expect(plot.locator(".harvest-bar")).to_be_visible()
                if index == 2:
                    worksite_tile = plot.locator('.slot-tile-cell > .slot-tile[data-group-id="worker"]').first
                    await worksite_tile.click()
                    await expect(plot.locator(".candidate-list")).to_be_visible()
                    await expect(worksite_tile).to_be_in_viewport()
                    assert await fixture.page.evaluate("getComputedStyle(document.documentElement).overflowY") == "hidden"
                    if width < 1280:
                        await worksite_tile.click()
                        await expect(plot).not_to_have_class(re.compile("is-picker-docked"))
                    else:
                        await fixture.page.keyboard.press("Escape")
                        await expect(plot.locator(".candidate-list")).to_have_count(0)
                    assert await fixture.page.evaluate("getComputedStyle(document.documentElement).overflowY") != "hidden"
                if index == 3:
                    await expect(plot.locator(".building-detail-disclosure > summary")).to_be_visible()
                await pp.first.scroll_into_view_if_needed()
                await fixture.page.screenshot(path=tmp_path / f"plot-{index}-{width}.png", animations="disabled")
                if width < 1280:
                    await plot.locator("#mobile-plot-sheet-close").click()
                else:
                    await plot.get_by_role("button", name=re.compile("^Close plot")).click()

    _run(run())


def test_native_roster_thumb_keeps_left_edge_visible_until_release(report, details_by_id, tmp_path):
    from ceres.land199_buildings import building_projection

    board, details = _payload(report, details_by_id, count=15, capacity=20)
    uid = "eos-0008"
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    row["building"] = details[uid]["building"] = building_projection("Mill", 2, "Mountain", [])

    async def run():
        async with _browser(board, details, tmp_path / "native-thumb", width=1600, reduced=True, native_scrollbars=True) as fixture:
            fixture.release("scene", "detail", "portrait", "upgrade")
            await fixture.open(uid)
            band = fixture.band(uid)
            await expect(band).to_have_attribute("data-plot-state", re.compile("^(ready|degraded)$"), timeout=20_000)
            grid = band.locator('.slot-group[data-group-id="worker"] > .slot-grid')
            await grid.scroll_into_view_if_needed()
            thumb = await grid.evaluate("""grid => {
                const box = grid.getBoundingClientRect();
                return {x: box.left + grid.clientWidth ** 2 / (2 * grid.scrollWidth),
                  y: box.top + (grid.clientHeight + box.height) / 2,
                  thickness: box.height - grid.clientHeight};
            }""")
            assert thumb["thickness"] > 4, thumb
            await fixture.page.mouse.move(thumb["x"], thumb["y"])
            await fixture.page.mouse.down()
            first = grid.locator(".slot-tile-cell").first
            try:
                await fixture.page.mouse.move(thumb["x"] + 36, thumb["y"], steps=4)
                assert await grid.evaluate("el => el.scrollLeft") > 0
                await expect(first).to_have_attribute("data-roster-clipped", "")
                before = float(await first.evaluate("el => getComputedStyle(el).opacity"))
                assert 0 < before < 1
                await fixture.page.wait_for_timeout(240)
                during = float(await first.evaluate("el => getComputedStyle(el).opacity"))
                assert abs(during - before) <= .02
            finally:
                await fixture.page.mouse.up()
            await expect(first).to_have_css("opacity", "0")

    _run(run())


def test_pending_worksite_replacement_stages_only_overflow_workers(report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, count=15, capacity=20)
    uid = "eos-0008"
    pending = {"kind": "worksite_change", "to": "iron", "to_label": "Ore Mine", "project_id": 74,
               "replacing_building": True}
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    for plot in (row, details[uid]):
        plot.update(building=None, pending_change=pending, is_construction=True, swap_targets=[],
                    building_targets=[], terrain="Mountain", resource="Construction")
    expected = [worker["asset_ref"] for worker in details[uid]["workers"] if worker["slot"] > 5]

    async def run():
        async with _browser(board, details, tmp_path / "worksite-overflow", width=390) as fixture:
            async def removal(route):
                refs = route.request.post_data_json["asset_refs"]
                assert refs == expected
                delta = {"status": "point", "value": -1500, "low": -1500, "high": -1500}
                await route.fulfill(json={"deed_uid": uid, "before_powered": True, "after_powered": True,
                    "removed": [{"asset_ref": ref, "own_harvest_pp": 100, "own_construction_pp": 100,
                                 "own_base_pp": 100} for ref in refs],
                    "plot_residual_delta": 0, "plot_ability_delta": 0, "harvest_pp_delta": -1500,
                    "own_construction_pp_delta": delta, "own_base_pp_delta": delta})

            await fixture.page.route(f"**/api/plots/{uid}/removal-impact*", removal)
            await fixture.page.route(f"**/api/plots/{uid}/harvest*", lambda route: route.fulfill(json={
                "projection": {"state": "construction", "source": "fresh", "construction": pending}}))
            fixture.release("scene", "detail", "portrait", "upgrade")
            await fixture.page.locator(f'article.plot-card[data-deed-uid="{uid}"]').click()
            await fixture.page.wait_for_function("async uid => (await import('/static/board.js')).BOARD.plots.find(p => p.deed_uid === uid)?.workers?.length === 20", arg=uid)
            roster = fixture.page.locator("#mobile-plot-sheet .slot-editor.uses-building-roster")
            await expect(roster).to_be_visible()
            await expect(roster.locator("[data-roster-worker]")).to_have_count(20)
            order = await roster.locator('.slot-group[data-group-id="worker"] > .slot-grid > *').evaluate_all("""cells =>
                cells.map(cell => cell.querySelector('.slot-tile')?.dataset).filter(Boolean)
                  .map(tile => tile.groupId === 'worker' ? Number(tile.slotIndex) : tile.groupId)
            """)
            assert sorted(order[:5]) == list(range(5)), order
            assert order[5:7] == ["totem", "title"], order
            assert sorted(order[7:22]) == list(range(5, 20)), order
            await expect(fixture.page.locator("#mobile-plot-sheet [data-worksite-kind='iron']")).to_have_count(1)
            await fixture.module("worksite", "(m,uid) => import('/static/board.js').then(b => "
                "m.openWorksiteModal(b.BOARD.plots.find(p => p.deed_uid === uid)))", uid)
            modal = fixture.page.locator("#worksite-modal-overlay")
            await expect(modal.get_by_role("heading", name="Ore Mine construction")).to_be_visible()
            await modal.get_by_role("button", name="Stage 15 worker removals").click()
            await expect(modal).to_be_hidden(timeout=10_000)
            await expect(fixture.page.locator("#ceres-stage-toast:visible")).to_have_count(0)
            moves = await fixture.module("staging", "m => m.CERES_STAGE.map(e => [e.slot_index, e.action])")
            assert moves == [[slot, "unstake"] for slot in range(5, 20)]

    _run(run())


@pytest.mark.parametrize("width", (390, 1600))
def test_single_building_work_orders_show_recipe_balances_and_persist_inputs(width, report, details_by_id, tmp_path):
    from ceres.land199_buildings import building_projection

    board, details = _payload(report, details_by_id)
    uid = "eos-0008"
    source = "PR-BRL-41"
    destination = "PR-LOP-65"
    building = building_projection("Mill", 2, "Desert", [])
    building["specializations"] = ["DREIDAK", "MILL.L1"]
    building["pp_per_hour"] = 30_000
    building["order_recipes"]["MILL.L1"] = building["order_recipes"]["DREIDAK"]
    building_row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    for plot in (building_row, details[uid]):
        plot.update(building=building, terrain="Desert", region=source, region_name="Broken Lands East",
                    territory="Broken Lands")
    board["plots"][0].update(region=source, region_name="Broken Lands East", territory="Broken Lands")
    board["plots"][1].update(region=destination, region_name="Prosperity Basin", territory="Land of Prosperity")
    quotes = []

    async def open_orders(fixture):
        await fixture.module("worksite",
            "(m,uid) => import('/static/board.js').then(b => m.openBuildingOrdersModal(b.BOARD.plots.find(p => p.deed_uid === uid)))",
            uid)

    async def run():
        async with _browser(board, details, tmp_path / "single-work-orders", width=width) as fixture:
            fixture.release("scene", "detail", "portrait", "upgrade")
            # The intercepted fixture runs on HTTP. Production has randomUUID through HTTPS.
            await fixture.page.evaluate("""() => {
              let id = 0;
              if (!crypto.randomUUID) crypto.randomUUID = () => `e7dbb69a-dd62-4206-8d86-${String(++id).padStart(12, '0')}`;
            }""")

            async def quote(route):
                body = route.request.post_data_json
                quotes.append(body)
                await route.fulfill(json={
                    "source_region_uid": body["source_region_uid"], "order_ready": False,
                    "order_funding": [
                        {"symbol": "GRAIN", "source": "region", "required": 1000, "available": 1234.99, "shortfall": 0},
                        {"symbol": "IBAR", "source": "region", "required": 30, "available": 12.59, "shortfall": 17.41},
                    ],
                })

            async def queue(route):
                await route.fulfill(json={"orders": [
                    {"work_order_id": 41, "status": 1, "item_symbol": "DREIDAK", "total_quantity": 100, "player_quantity": 90},
                    {"work_order_id": 42, "status": 3, "item_symbol": "DREIDAK", "total_quantity": 50,
                     "end_date": "2099-12-01T10:00:00Z"},
                ]})

            async def resource_art(route):
                relative = urlsplit(route.request.url).path.split("/resources/", 1)[1]
                art = STATIC / "assets/resources" / relative
                if art.is_file():
                    await route.fulfill(path=art)
                else:
                    await route.fallback()

            await fixture.page.route(f"**/api/plots/{uid}/building-preview*", quote)
            await fixture.page.route(f"**/api/plots/{uid}/work-orders*", queue)
            await fixture.page.route("**/resources/**", resource_art)
            await open_orders(fixture)
            orders = fixture.page.locator("#worksite-modal-overlay")
            await expect(orders.get_by_role("tab", name="Place order")).to_have_attribute("aria-selected", "true")
            recipe = orders.get_by_role("combobox", name="Recipe")
            await expect(recipe).to_contain_text("Dreidak Bites")
            await expect(recipe.locator(".l199-ing-icon")).to_be_visible()
            await expect(orders.locator(".hm-foot").get_by_role("button", name="Stage order")).to_be_visible()
            await expect(orders.locator(".hm-foot [data-order-sign]")).to_have_count(1)
            await expect(orders.locator("[data-order-target-net]")).to_be_checked()
            await expect(orders.locator("[data-order-tc]")).to_be_hidden()

            for field in ("source", "dest"):
                select = orders.locator(f"[data-order-{field}]")
                assert await select.locator(f'option[value="{source}"]').count() == 1
                assert await select.input_value() == source
                trigger = select.locator("..").locator(".csel-trigger")
                await expect(trigger).to_contain_text("Broken Lands East")
                await expect(trigger).to_have_class(re.compile("region-filled.*territory-broken-lands"))
                await expect(trigger).to_have_css("background-image", re.compile("linear-gradient"))
                assert not await trigger.locator(".ch-plot-badge").count()
            source_control = orders.get_by_role("combobox", name="Source region")
            await source_control.click()
            await orders.locator(".csel-list:not([hidden]) .csel-option").get_by_text("Prosperity Basin", exact=True).click()
            await expect(source_control).to_have_class(re.compile("region-filled.*territory-land-of-prosperity"))
            qty = orders.locator("[data-order-qty]")
            await qty.fill("500")
            await expect(orders.locator("[data-order-funding] .is-funded dd").last).to_have_text("1,234.99", timeout=15_000)
            await expect(orders.locator("[data-order-funding] .is-short dd").last).to_have_text("12.59", timeout=15_000)
            await expect(orders.locator("[data-order-cost]")).to_be_hidden()
            summary = orders.locator(".ws-order-tab-rail")
            await expect(summary.locator("[data-order-queue-summary]")).to_have_text("1 of 4 slots used")
            await expect(summary.locator("[data-order-finish-summary]")).to_contain_text("Estimated finish")
            await expect(orders.locator(".hm-foot [data-worksite-note]")).to_contain_text("Your wallet will ask for Active approval.")
            await expect(orders.locator(".hm-foot [data-order-schedule]")).to_have_count(0)
            if width >= 1280:
                assert await summary.evaluate("""el => {
                    const tabs = el.querySelector('[role=tablist]').getBoundingClientRect();
                    const schedule = el.querySelector('[data-order-schedule]').getBoundingClientRect();
                    const rent = el.querySelector('[data-rent-settings]').getBoundingClientRect();
                    const middle = box => box.top + box.height / 2;
                    return schedule.left > tabs.right && rent.left > schedule.right &&
                        Math.abs(middle(schedule) - middle(tabs)) < 2 && Math.abs(middle(rent) - middle(tabs)) < 2 &&
                        Math.abs(rent.right - el.getBoundingClientRect().right) < 1;
                }""")
            for column in ("first-child", "last-child"):
                right_edges = await orders.locator(f"[data-order-funding] dl > div:{column} :is(dt, dd)").evaluate_all(
                    "cells => cells.map(cell => [cell.getBoundingClientRect().right, getComputedStyle(cell).textAlign])"
                )
                assert len(right_edges) == 4
                assert all(alignment == "end" and abs(right - right_edges[0][0]) < 1
                           for right, alignment in right_edges)
            assert quotes[-1]["source_region_uid"] == destination
            assert quotes[-1]["dest_region_uid"] == source
            assert quotes[-1]["qty"] == 556
            assert quotes[-1]["time_crystals"] == 0
            await expect(orders.locator("[data-order-sign]")).to_be_disabled()
            if width >= 1280:
                content_height, visible_height = await orders.locator(".hm-body").evaluate(
                    "body => [body.scrollHeight, body.clientHeight]"
                )
                assert content_height <= visible_height + 1, (content_height, visible_height)
            await fixture.page.screenshot(path=tmp_path / f"single-work-orders-{width}.png", animations="disabled")

            await orders.get_by_label("Use Time Crystals").check()
            await expect(orders.locator("[data-order-tc]")).to_be_visible()
            await orders.locator("[data-order-tc]").fill("3")
            await fixture.page.wait_for_function(
                "() => document.querySelector('[data-order-funding] .is-funded') !== null"
            )
            assert quotes[-1]["time_crystals"] == 3
            await orders.get_by_label("Use Time Crystals").uncheck()
            await expect(orders.locator("[data-order-tc]")).to_be_hidden()

            rail = orders.locator(".ws-order-tab-rail")
            before = await rail.bounding_box()
            await orders.get_by_role("tab", name="Queue", exact=False).click()
            await expect(orders.locator("[data-order-schedule]")).to_be_hidden()
            await expect(orders.get_by_role("heading", name="Ready to claim")).to_be_visible()
            if width >= 1280:
                after = await rail.bounding_box()
                assert before is not None and after is not None and abs(before["y"] - after["y"]) <= 1
            await expect(orders.get_by_role("heading", name="Queued")).to_be_visible()
            await fixture.page.screenshot(path=tmp_path / f"single-work-order-queue-{width}.png", animations="disabled")
            await orders.get_by_role("tab", name="Queue", exact=False).press("ArrowLeft")
            await expect(qty).to_have_value("500")
            await orders.get_by_role("button", name="Close", exact=True).click()
            await open_orders(fixture)
            await expect(qty).to_have_value("500")
            # each building remembers its own regions (1.19.0), so the source chosen above is still chosen
            await expect(orders.locator("[data-order-source]")).to_have_value(destination)
            await expect(orders.locator("[data-order-dest]")).to_have_value(source)
            await orders.get_by_role("combobox", name="Source region").click()
            await orders.locator(".csel-list:not([hidden]) .csel-option").get_by_text("Broken Lands East", exact=True).click()
            await expect(orders.locator("[data-order-source]")).to_have_value(source)
            await expect(orders.locator("[data-order-tc]")).to_be_hidden()
            recipe = orders.get_by_role("combobox", name="Recipe")
            await recipe.click()
            await orders.locator(".csel-list:not([hidden]) .csel-option").get_by_text("Mill I", exact=True).click()
            await expect(qty).to_have_value("1")
            await expect(orders.locator("[data-order-target-net]")).to_be_checked()
            await expect(orders.locator("[data-order-yield]")).to_contain_text("Produces 1.12 before fees")
            await expect(orders.locator("[data-order-qty-label]")).to_have_text("Minimum net amount")
            await expect(orders.locator("[data-order-yield]")).to_contain_text("Estimated claim · 1.008")
            await expect(orders.locator("[data-order-blueprint-destination]")).to_contain_text("Blueprint balance")
            await fixture.page.route(f"**/api/plots/{uid}/work-order-plan*", lambda route: route.fulfill(json={
                "steps": [], "funded": True, "eta_seconds": 0,
            }))
            await orders.get_by_role("button", name="Preview material plan").click()
            blueprint_plan = fixture.page.locator("#order-plan-overlay")
            await expect(blueprint_plan.locator(".order-plan-goal")).to_contain_text("Mill I")
            await expect(blueprint_plan.locator(".order-plan-goal-subtitle")).to_have_text("1.008 blueprints on claim")
            await blueprint_plan.get_by_role("button", name="Close", exact=True).click()
            await qty.fill("0.5")
            await recipe.click()
            await orders.locator(".csel-list:not([hidden]) .csel-option").get_by_text("Dreidak Bites", exact=True).click()
            await expect(qty).to_have_value("500")
            # the same round trip with the net box off keeps the full order size, and the box stays off
            net = orders.locator("[data-order-target-net]")
            await net.uncheck()
            await expect(qty).to_have_value("556")
            for name, amount in (("Mill I", "1"), ("Dreidak Bites", "556")):
                await recipe.click()
                await orders.locator(".csel-list:not([hidden]) .csel-option").get_by_text(name, exact=True).click()
                await expect(qty).to_have_value(amount)
            await expect(net).not_to_be_checked()
            await net.check()
            await qty.fill("500")
            await expect(orders.get_by_role("button", name="View Changes")).to_be_disabled()
            await fixture.page.route(f"**/api/plots/{uid}/work-order-plan*", lambda route: route.fulfill(json={
                "steps": [{"kind": "claim", "symbol": "IBAR", "needed": 10}],
                "eta_seconds": 3600, "goal_finish_seconds": 5400,
                "requirements": [{"symbol": "IBAR", "required": 30, "covered": 12.59,
                                  "producing": 10, "queued": 0, "claimable": 0}],
            }))
            await orders.get_by_role("button", name="Stage order").click()
            await expect(orders.locator("[data-order-plan-entry-note]")).to_contain_text("1 order is staged for this building")
            await orders.get_by_role("button", name="View Changes").click()
            await expect(orders).to_be_hidden()
            card = fixture.page.locator("#checkout-panel .ch-work-order")
            panel = fixture.page.locator("#checkout-panel")
            await fixture.page.evaluate("""() => {
                document.documentElement.style.setProperty('--ceres-vh', '24px');
                document.documentElement.style.setProperty('--ceres-vw', '35px');
            }""")
            assert await panel.evaluate("""panel => {
                const bounds = panel.getBoundingClientRect();
                return [...panel.querySelectorAll('h2, .hm-headr .harvest-x')].every(node => {
                    const rect = node.getBoundingClientRect();
                    return rect.top >= Math.max(0, bounds.top) && rect.right <= Math.min(innerWidth, bounds.right);
                }) && bounds.top >= 0 && bounds.bottom <= innerHeight;
            }""")
            await fixture.page.evaluate("window.ceresScale.apply()")
            status = card.locator(".ch-work-order-state")
            await expect(status).to_contain_text("Missing inputs")
            await expect(status).to_have_attribute("data-tip-body", re.compile(
                "1,000 covered.*10 in production.*7.41 missing.*Inputs and output in", re.S))
            assert "Material expected" not in (await status.get_attribute("data-tip-body") or "")
            await expect(card.locator("[data-material-ready-at]")).to_contain_text("Inputs in ~")
            await expect(fixture.page.get_by_role("button", name="Sign staged orders")).to_have_count(0)
            sign = fixture.page.locator('#checkout-panel [data-checkout-action="sign-worksites"][data-orders-only="true"]')
            # without a reachable wallet the login button stands in place of the sign button
            await expect(sign).to_have_count(0)
            await expect(fixture.page.locator("#checkout-panel").get_by_role("button", name=re.compile("Keychain not found. Log in again|Connect your phone again"))).to_be_visible()
            await fixture.page.evaluate("""() => {
                window.hive_keychain = { requestBroadcast() { throw Error('A funding failure must never request the wallet'); } };
                window.dispatchEvent(new CustomEvent('ceres:order-plans-changed'));
            }""")
            # since 1.16.3 an order that lacks resources cannot be signed at all, and Changes says why
            await expect(sign).to_have_count(0)
            await expect(fixture.page.locator("#checkout-panel").get_by_role("button", name=re.compile("Not ready to sign"))).to_be_disabled()
            await expect(fixture.page.locator("#checkout-panel .hm-foot")).to_contain_text("No staged order can be signed now")
            await expect(card).to_contain_text("556 Dreidak Bites")
            await expect(card.locator(".hm-order-icon")).to_have_attribute("src", re.compile("dreidak"))
            await expect(card.get_by_role("button", name=re.compile("Show plot"))).to_have_attribute("data-deed-uid", uid)
            review = card.get_by_role("button", name="Review", exact=True)
            await expect(review).to_have_attribute("data-control-density", "compact")
            await card.screenshot(path=tmp_path / f"staged-work-order-{width}.png", animations="disabled")
            await review.click()
            await expect(orders).to_be_visible()
            await orders.get_by_role("button", name="Close", exact=True).click()
            await fixture.module("order-plans", """(m, uid) => {
                m.saveOrderPlan('drafts', { deedUid: uid, label: 'Pending fixture order',
                    body: { symbol: 'DREIDAK', qty: 123 }, submission: { operations: [] } });
            }""", uid)
            await fixture.module("checkout", """async m => {
                const { S } = await import('/static/state.js');
                S.CERES_CHECKOUT_OPEN = true;
                m.renderCheckoutSurface();
            }""")
            unsigned = card.filter(has_text="556 Dreidak Bites")
            pending = card.filter(has_text="Pending fixture order")
            await expect(pending.get_by_role("button", name="Check status")).to_be_enabled()
            await expect(pending.get_by_role("button", name="Remove unsigned draft")).to_have_count(0)
            await unsigned.get_by_role("button", name="Remove").click()
            await expect(unsigned).to_have_count(0)
            await expect(pending).to_be_visible()
            await panel.get_by_role("button", name="Close", exact=True).click()
            await expect(panel).to_be_hidden()

    _run(run())


@pytest.mark.parametrize("width", (1600, 390))
def test_material_plan_compares_estimates_and_stages_only_the_selected_plan(width, report, details_by_id, tmp_path):
    from ceres.land199_buildings import building_projection

    board, details = _payload(report, details_by_id)
    uid = "eos-0008"
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    building = building_projection("Mill", 2, "Desert", [])
    building["specializations"] = ["DREIDAK"]
    for plot in (row, details[uid]):
        plot.update(plot="41-8-61", building=building, terrain="Desert", region="PR-BRL-41",
                    territory="Broken Lands")

    def step(deed, qty):
        return {"kind": "order", "deed_uid": deed, "plot": "41-8-61", "building": "Mill",
                "body": {"symbol": "DREIDAK", "qty": qty, "source_region_uid": "PR-BRL-41",
                         "dest_region_uid": "PR-BRL-41"}, "ready": True, "needed": qty * 0.9}

    async def run():
        async with _browser(board, details, tmp_path / "material-plan-strategies", width=width) as fixture:
            fixture.release("scene", "detail", "portrait", "upgrade")
            queue = {"work_order_id": 41, "item_symbol": "DREIDAK", "total_quantity": 500,
                     "status": 3, "end_date": "2099-12-01T10:00:00Z"}
            complete = {
                "steps": [step(uid, 100)], "eta_seconds": 7200, "region": "PR-BRL-41",
                "parallel": {"steps": [
                    dict(step(uid, 65), production_seconds=3600, eta_seconds=3600),
                    dict(step("eos-0000", 35), ready=False, input_steps=[2], inputs_ready_seconds=1800,
                         requirements=[{"symbol": "GRAIN", "required": 30, "covered": 10, "producing": 15,
                                        "queued": 0, "claimable": 0}],
                         production_seconds=1200, start_wait_seconds=2400, start_wait_for="building", eta_seconds=3600),
                    {"kind": "claim", "symbol": "GRAIN", "needed": 10, "source": "PR-BRL-41",
                     "arrivals": [
                         {"plot": "41-8-61", "deed_uid": uid, "order_id": 41, "quantity": 10, "eta_seconds": 1800, "status": 2,
                          "start_date": "2020-12-01T10:00:00Z", "end_date": "2099-12-01T10:00:00Z"},
                         {"plot": "41-8-61", "deed_uid": uid, "order_id": 42, "quantity": 123.5, "eta_seconds": 0, "status": 1},
                     ]},
                ], "eta_seconds": 3600, "goal_finish_seconds": 5400},
            }
            waiting = {"steps": [
                {"kind": "balance", "symbol": "ESSENCE", "needed": 10, "source": "PR-BRL-41"},
                dict(step(uid, 100), ready=False, queue_full=True, queue_limit=4, input_steps=[0],
                     queue_orders=[{"id": 41, "symbol": "DREIDAK", "quantity": 500, "status": 3,
                                    "end_date": queue["end_date"]}]),
            ], "queue_estimates_incomplete": True, "eta_seconds": None}
            response = waiting
            await fixture.page.route(f"**/api/plots/{uid}/work-order-plan*", lambda route: route.fulfill(json=response))
            await fixture.page.route(f"**/api/plots/{uid}/building-preview*", lambda route: route.fulfill(json={
                "source_region_uid": "PR-BRL-41", "order_ready": False, "order_funding": [],
            }))
            await fixture.page.route(f"**/api/plots/{uid}/work-orders*", lambda route: route.fulfill(json={"orders": [queue]}))
            await fixture.page.evaluate("""() => {
                let id = 0;
                if (!crypto.randomUUID) crypto.randomUUID = () => `fixture-draft-${++id}`;
            }""")
            await fixture.module("worksite",
                "(m,uid) => import('/static/board.js').then(b => m.openBuildingOrdersModal(b.BOARD.plots.find(p => p.deed_uid === uid)))", uid)
            work_orders = fixture.page.locator("#worksite-modal-overlay")
            quantity = work_orders.locator("[data-order-qty]")
            # An earlier order keeps its size, and "Set minimum net amount" is still preselected: 100 made means 90 net.
            minimum = work_orders.locator("[data-order-target-net]")
            await expect(minimum).to_be_checked()
            await minimum.uncheck()
            await fixture.module("worksite",
                "(m,uid) => import('/static/board.js').then(b => m.openRepeatWorkOrder(b.BOARD.plots.find(p => p.deed_uid === uid), {symbol: 'DREIDAK', qty: 100}))", uid)
            await expect(minimum).to_be_checked()
            await expect(quantity).to_have_value("90")
            await expect(work_orders.locator("[data-order-yield]")).to_contain_text("Produces 100")
            await quantity.fill("")
            await work_orders.get_by_role("button", name="Preview material plan").click()
            await expect(quantity).to_be_focused()
            await expect(work_orders.locator("[data-order-plan-entry-note]")).to_contain_text("Enter a quantity")
            await quantity.fill("2")
            await work_orders.get_by_role("button", name="Preview material plan").click()
            plan = fixture.page.locator("#order-plan-overlay")
            await expect(plan.get_by_role("heading", name="Some building queues could not be verified")).to_be_visible()
            await expect(plan.get_by_role("button", name=re.compile("Split across buildings"))).to_be_disabled()
            await expect(plan.get_by_text("All 4 queue slots are occupied.", exact=False)).to_be_visible()
            await expect(plan.locator(".order-plan-step-head .l199-ing-icon").last).to_have_css("width", "44px")
            await expect(plan.locator(".order-plan-tags .territory-broken-lands").first).to_be_visible()
            await fixture.page.screenshot(path=tmp_path / f"material-plan-blocked-{width}.png", animations="disabled")
            await plan.get_by_role("button", name="See queue blocker").click()
            await expect(plan.locator("[data-order-plan-step='1']")).to_be_focused()
            await plan.get_by_role("button", name=re.compile("Check your .* balance")).click()
            await expect(plan.locator("[data-order-plan-step='0']")).to_be_focused()
            await plan.get_by_role("button", name="View blocking order").click()
            await expect(work_orders.get_by_role("tab", name=re.compile("Queue"))).to_have_attribute("aria-selected", "true")
            await expect(work_orders.locator("[data-queue-order-focused]")).to_contain_text("500")
            await expect(work_orders.locator("[data-queue-order-focused]")).to_be_focused()
            await expect(work_orders.get_by_role("button", name="Review claim")).to_have_count(0)
            await work_orders.get_by_role("button", name="Close", exact=True).click()
            await expect(plan.get_by_role("button", name="View blocking order")).to_be_focused()
            response = {key: value for key, value in complete.items() if key != "parallel"}
            await plan.get_by_role("button", name="Retry estimate").click()
            await expect(plan.get_by_role("heading", name="No faster split is available")).to_be_visible()
            response = complete
            await plan.get_by_role("button", name="Refresh progress").click()
            await expect(plan.get_by_role("button", name=re.compile("One building per material"))).to_contain_text("About 2h")
            await expect(plan.get_by_role("button", name=re.compile("Split across buildings"))).to_contain_text("About 1h")
            await expect(plan.get_by_text("Split across buildings saves", exact=False)).to_have_count(0)
            await plan.get_by_role("button", name="Save plan only").click()
            stored = await fixture.module("order-plans", "(m) => m.readOrderPlans()")
            assert len(stored["goals"]) == 1 and not stored["drafts"]
            await plan.get_by_role("button", name=re.compile("Split across buildings")).click()
            await expect(plan.get_by_text("Split across buildings saves about 1h 0m compared with one building per material.")).to_be_visible()
            rows = plan.locator(".order-plan-step")
            await expect(rows).to_have_count(3)
            await expect(plan.get_by_text("Next step", exact=True)).to_have_count(0)
            await expect(plan.get_by_role("button", name="Open Claim Work Orders")).to_be_visible()
            await expect(rows.nth(0)).to_contain_text("Production 1h")
            await expect(rows.nth(1)).to_contain_text("Production 20m")
            await expect(rows.nth(1)).to_contain_text("Starts in 40m · building queue")
            await expect(rows.nth(1)).to_contain_text("Ready in 1h")
            await expect(rows.nth(2)).to_contain_text("041-08-061")
            await expect(rows.nth(2)).to_contain_text("Ready to claim")
            heads = plan.locator(".order-plan-step-head:has(.order-plan-amount)")
            await expect(heads).to_have_count(2)
            for head in await heads.all():
                await expect(head.locator(".l199-ing-icon")).to_be_visible()
                await expect(head.locator(".order-plan-amount")).to_have_css("text-align", "end")
                assert await head.evaluate("""head => {
                    const amount = head.querySelector('.order-plan-amount').getBoundingClientRect();
                    return Math.abs(amount.right - head.getBoundingClientRect().right) < 1;
                }""")
            arrivals = rows.nth(2).locator(".order-plan-arrival")
            arrival = arrivals.first
            await expect(arrival.locator(".order-plan-amount .l199-ing-icon")).to_be_visible()
            await expect(arrival.get_by_role("progressbar")).to_be_visible()
            await expect(arrivals.last.get_by_role("progressbar")).to_have_attribute("aria-valuenow", "100")
            await expect(rows.nth(2).get_by_role("button", name="View incoming order")).to_have_count(2)
            assert await arrivals.evaluate_all("""rows => {
                const right = selector => rows.map(row => row.querySelector(selector).getBoundingClientRect().right);
                return ['.order-plan-amount', '[data-order-plan-queue]'].every(selector => {
                    const [first, second] = right(selector);
                    return Math.abs(first - second) < 1;
                }) && rows.every(row => {
                    const badge = row.querySelector('.ch-plot-badge').getBoundingClientRect();
                    const action = row.querySelector('[data-order-plan-queue]').getBoundingClientRect();
                    return badge.top < action.bottom && action.top < badge.bottom && action.right <= innerWidth;
                });
            }""")
            await expect(arrival.locator(".order-plan-amount")).to_have_text("10")
            await expect(arrival.locator(".order-plan-amount")).to_have_css("text-align", "end")
            await expect(arrival.locator(".order-plan-ready")).to_have_css("text-align", "start")
            await expect(plan.locator(".order-plan-step .order-plan-region")).to_have_count(0)

            await expect(rows.nth(1).locator(".order-plan-ready")).to_have_css("text-align", "start")
            await fixture.page.screenshot(path=tmp_path / f"material-plan-split-{width}.png", animations="disabled")
            await plan.get_by_role("button", name="Stage 2 orders").click()
            stored = await fixture.module("order-plans", "(m) => m.readOrderPlans()")
            assert stored["goals"][0]["strategy"] == "parallel"
            assert [draft["body"]["qty"] for draft in stored["drafts"]] == [65, 35]
            await expect(plan.get_by_role("button", name=re.compile("One building per material"))).to_be_disabled()
            await expect(plan.get_by_role("heading", name="Staged orders lock the split choice")).to_be_visible()
            await plan.get_by_role("button", name="View staged order").last.click()
            checkout = fixture.page.locator("#checkout-panel")
            draft_card = checkout.locator("[data-order-draft-card]").filter(has_text="35 Dreidak Bites")
            await expect(draft_card.locator("details")).to_have_count(0)
            status_tip = await draft_card.locator(".ch-work-order-state").get_attribute("data-tip-body")
            assert "Material expected" not in status_tip
            await expect(draft_card.locator("[data-material-ready-at]")).to_contain_text("Inputs in ~30m")
            await expect(checkout.locator(".is-pending-order").filter(has_text="35 Dreidak Bites")).to_contain_text("Waiting for materials")
            assert "10 covered" in status_tip
            assert "15 in production" in status_tip
            assert "5 missing" in status_tip
            goal_card = checkout.locator(".ch-work-order.is-pending-order").filter(has=fixture.page.get_by_role("button", name="Track plan"))
            await expect(goal_card).to_contain_text("Waiting for materials")
            await expect(goal_card).to_contain_text("Review input order")
            await expect(goal_card.locator("[data-material-ready-at]")).to_have_count(0)
            await checkout.get_by_role("button", name="Track plan").click()
            response = waiting
            await plan.get_by_role("button", name="Refresh progress").click()
            await expect(plan.get_by_role("heading", name="The estimate changed after staging")).to_be_visible()
            response = dict(complete, parallel=dict(complete["parallel"], steps=list(reversed(complete["parallel"]["steps"]))))
            await plan.get_by_role("button", name="Refresh progress").click()
            await expect(plan.get_by_role("heading", name="Staged orders lock the split choice")).to_be_visible()
            await expect(plan.get_by_text("Staged in Changes", exact=True)).to_have_count(2)
            response = dict(complete, parallel=dict(complete["parallel"], steps=[step(uid, 60), step("eos-0000", 40)]))
            await plan.get_by_role("button", name="Refresh progress").click()
            await expect(plan.get_by_role("heading", name="The estimate changed after staging")).to_be_visible()
            await expect(plan.get_by_role("button", name="Stage 2 orders")).to_have_count(0)
            await plan.get_by_role("button", name="View staged order").last.click()
            changes = fixture.page.locator("#checkout-panel")
            card = changes.locator("[data-order-draft-card]").filter(has_text="35 Dreidak Bites")
            await expect(card).to_be_focused()
            await card.get_by_role("button", name="Remove").click()
            await expect(card).to_have_count(0)
            remaining = changes.locator("[data-order-draft-card]")
            await remaining.get_by_role("button", name="Remove").click()
            response = {"steps": [], "funded": True, "eta_seconds": 0}
            await changes.get_by_role("button", name="Track plan").click()
            await expect(plan.get_by_role("button", name="Review goal order")).to_be_visible()
            await expect(plan.get_by_text("Nothing to stage.", exact=False)).to_be_visible()
            await fixture.page.screenshot(path=tmp_path / f"material-plan-{width}.png", animations="disabled")

            # Older saved blueprint goals open without dependency timing stored in the browser.
            await plan.get_by_role("button", name="Close", exact=True).click()
            response = {
                "funded": False, "eta_seconds": 3600, "goal_finish_seconds": 7200,
                "steps": [{"kind": "claim", "symbol": "GRAIN", "needed": 50}],
            }
            await fixture.module("order-plans", """(m, uid) => m.saveOrderPlan('goals', {
                kind: 'order', deedUid: uid, label: '1.8 Runology Tower III on claim', expectedNet: 1.8,
                body: { symbol: 'TOWER.L3', qty: 2, source_region_uid: 'PR-BRL-41' },
            })""", uid)
            blueprint = changes.locator(".ch-work-order.is-pending-order").filter(has_text="Runology Tower III")
            await expect(blueprint).to_contain_text("Waiting for materials")
            await expect(blueprint.get_by_role("button", name="Track plan")).to_be_visible()
            countdown = blueprint.locator("[data-material-ready-at]")
            await expect(countdown).to_contain_text(re.compile("Inputs in ~[1-9]"))
            seconds_left = await countdown.evaluate("node => (Number(node.dataset.materialReadyAt) - Date.now()) / 1000")
            assert 3590 <= seconds_left <= 3600
            await blueprint.screenshot(path=tmp_path / f"waiting-blueprint-goal-{width}.png", animations="disabled")
            await countdown.evaluate("node => { node.dataset.materialReadyAt = String(Date.now() - 1); }")
            await expect(countdown).to_contain_text("Checking incoming orders")

    _run(run())


def test_harvest_work_order_distinguishes_position_from_queue_capacity(report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id)
    uid = "eos-0008"
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    for plot in (row, details[uid]):
        plot.update(plot_id=1234, building={"name": "Runology Tower", "level": 2, "queue_slots": 4})

    async def run():
        async with _browser(board, details, tmp_path / "work-order-capacity", width=1600) as fixture:
            async def account_orders(route):
                await route.fulfill(json={"orders": [{
                    "work_order_id": 41, "plot_id": 1234, "queue_count": 3, "queue_position": 3, "queue_occupied": 3, "queue_running": 1,
                    "status": 3, "item_symbol": "TOWER.L3", "total_quantity": 1.12,
                    "repeat_order": {"symbol": "TOWER.L3", "qty": 1.12, "time_crystals": 0},
                }, {
                    "work_order_id": 40, "plot_id": 1234, "status": 1,
                    "item_symbol": "DREIDAK", "player_quantity": 200,
                }]})

            await fixture.page.route(re.compile(r"/api/work-orders(?:\?|$)"), account_orders)
            await fixture.page.route("**/api/work-orders/ready*", lambda route: route.fulfill(json={"orders": [{"work_order_id": 40}]}))
            fixture.release("scene", "detail", "portrait", "upgrade")
            await fixture.open(uid)
            await fixture.page.evaluate("document.documentElement.dataset.land199 = 'true'")
            await fixture.page.evaluate("window.dispatchEvent(new CustomEvent('ceres:board-revealed'))")
            shortcut = fixture.page.locator(".board-header [data-work-orders-shortcut]")
            await expect(shortcut).to_have_accessible_name("Work Orders, 1 ready to claim")
            assert await shortcut.evaluate("""button => {
                const badge = button.querySelector('.work-orders-shortcut-count').getBoundingClientRect();
                const icon = button.querySelector('.ceres-btn__icon').getBoundingClientRect();
                return badge.width < icon.width && badge.left >= icon.left + icon.width / 2 &&
                    badge.top < icon.top;
            }""")
            async with fixture.page.expect_response(lambda response: urlsplit(response.url).path == "/api/work-orders"):
                await shortcut.click()
            order = fixture.page.locator(".hm-order-card:not(.hm-order-loading, .is-ready)")
            await order.wait_for(state="visible", timeout=15_000)
            assert await order.locator(".hm-order-position").text_content() == "Queue 3 of 3"
            assert "3 of 4 queue slots used" in await order.locator(".hm-order-position").get_attribute("data-tip-body")
            assert await order.locator(".hm-order-meta").evaluate("""meta => {
                const badge = meta.querySelector('.ch-plot-badge').getBoundingClientRect();
                const status = meta.querySelector('.hm-order-position').getBoundingClientRect();
                const add = meta.querySelector('button[aria-label="New order"]').getBoundingClientRect();
                return Math.abs(add.top - badge.top) < 1 && Math.abs(add.height - badge.height) < 1
                    && Math.abs(add.height - add.width) < 1 && add.left >= badge.right
                    && Math.abs((badge.top + badge.height / 2) - (status.top + status.height / 2)) < 1
                    && Math.abs(status.right - meta.getBoundingClientRect().right) < 1;
            }""")
            claimable = fixture.page.locator(".hm-order-card.is-ready")
            await expect(claimable).to_contain_text("200")
            await expect(claimable.locator(".hm-order-position")).to_have_count(0)
            await fixture.page.get_by_role("tab", name="Regions", exact=True).click()
            await expect(fixture.page.get_by_text("Select the regions you want to harvest.", exact=False)).to_be_visible()
            await expect(fixture.page.get_by_text("Selected regions · net after tax and costs")).to_have_count(0)

    _run(run())


@pytest.mark.parametrize("width", (1600, 390))
def test_changes_signs_power_first_for_uncleared_building(width, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id)
    uid = "eos-0008"
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    for plot in (row, details[uid]):
        plot.update(plot="41-8-61", is_construction=True, is_power_core_staked=False, is_energized=False,
                    is_powered=False, resource=None, worksite_type=None, building=None, pending_change=None,
                    workers=[], ability_holders=[], capacity={"powered_slots": 0, "max_workers_allowed": 0})

    async def run():
        async with _browser(board, details, tmp_path / "first-build-signing", width=width) as fixture:
            fixture.release("scene", "detail", "portrait", "upgrade")
            allow_refresh = asyncio.Event()

            async def refresh(route):
                await allow_refresh.wait()
                await route.fulfill(json=details[uid])

            await fixture.page.route(f"**/api/plots/{uid}/expand*", refresh)
            await fixture.module("staging", """(m, uid) => {
                window.hive_keychain = { requestBroadcast() { throw Error('A UI check must never open the wallet'); } };
                m.CERES_STAGE.push(
                  {deed_uid: uid, group_id: 'power_core', action: 'stake', slot_index: 0,
                    asset_ref: 'staged-core', cooldown: {ready: true}},
                  {deed_uid: uid, group_id: 'worker', action: 'stake', slot_index: 0, asset_ref: 'staged-foreman',
                    cooldown: {ready: true}, _asset: {foreman_cap: 5000}},
                  {deed_uid: uid, group_id: 'worker', action: 'stake', slot_index: 2,
                    asset_ref: 'staged-worker', cooldown: {ready: true}}
                );
                m.stageWorksiteBuild(uid, {kind: 'building', target: 'tower', targetLabel: 'Runology Tower · level 1',
                  level: 1, building: {name: 'Runology Tower', level: 1}, construction: {bib: 1}});
            }""", uid)
            await fixture.page.locator("#checkout-btn" if width >= 1280 else "#mobile-changes-btn").click()
            panel = fixture.page.locator("#checkout-panel")
            first = panel.locator(".ch-building-steps li").first
            try:
                await expect(first).to_have_attribute("aria-current", "step")
                await expect(first).to_contain_text("Power Core")
                await expect(panel.locator(".hm-foot button").filter(has_text="Sign with")).to_be_disabled()
                await expect(panel.locator(".ch-signing-note")).to_have_text("Checking the live plot before signing.")
            finally:
                allow_refresh.set()
            await expect(first).to_contain_text("Up next")
            await expect(panel.locator(".ch-building-steps li[aria-current=step]")).to_contain_text("Power Core")
            await expect(panel.locator('[data-checkout-action="sign-worksites"]')).to_be_enabled()
            await expect(panel.get_by_text("3 changes ready now")).to_have_count(0)
            await fixture.module("rows", "(m, uid) => { m.EXPANDED_DATA_LOADED.add(uid); }", uid)
            await fixture.module("checkout", "(m) => m.renderCheckoutSurface()")
            worker_selector = '[data-ch-key$="|worker|0"] .slot-tile' if width >= 1280 else '.ch-mrow[data-ch-key$="|worker|0"]'
            await expect(panel.locator(worker_selector)).to_be_visible()
            await fixture.page.evaluate("""() => {
                const panel = document.querySelector('#checkout-panel');
                window.signingLayout = {
                    stepHeight: panel.querySelector('.ch-building-steps').getBoundingClientRect().height,
                    panelHeight: panel.getBoundingClientRect().height,
                };
            }""")
            await panel.locator(worker_selector).evaluate("(worker) => { window.signingLayout.worker = worker; }")
            for phase, state, title in (
                ("pending", "is-sent", "Awaiting confirmation"),
                ("confirmed", "is-confirmed", "Transaction confirmed"),
            ):
                await fixture.module("operations", """(m, [phase, state, title]) =>
                    m.setConfirmationBannerState(title, 'Power Core', 'info',
                        {phase, state, txId: 'fixture-confirmation', inChanges: true})""", [phase, state, title])
                await fixture.module("staging", """(m, [uid, phase]) => {
                    const build = m.CERES_STAGED_WORKSITES.get(uid);
                    build.signingPhase = 'power';
                    build.signingMessage = phase === 'pending'
                        ? 'Signature submitted. Waiting for the game to confirm the Power Core before the Foreman can be signed.'
                        : 'Power Core confirmed.';
                }""", [uid, phase])
                await fixture.module("checkout", "(m) => m.renderCheckoutSurface()")
                await expect(panel.locator("[data-checkout-transaction-status]")).to_contain_text(title)
                await expect(fixture.page.locator("#ceres-confirmation-banner")).to_be_hidden()
                assert await fixture.page.evaluate("""() => {
                    const panel = document.querySelector('#checkout-panel');
                    const {worker, stepHeight, panelHeight} = window.signingLayout;
                    return worker && panel.contains(worker) &&
                        panel.querySelector('.ch-building-steps').getBoundingClientRect().height === stepHeight &&
                        panel.getBoundingClientRect().height === panelHeight;
                }""")
            await fixture.page.screenshot(path=tmp_path / f"first-build-signing-{width}.png", animations="disabled")

    _run(run())


@pytest.mark.parametrize("width", (1600, 390))
def test_changes_signs_workers_beside_an_upgrade_that_lacks_resources(width, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id)
    uid = "eos-0008"
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    for plot in (row, details[uid]):
        plot.update(plot="41-8-61", is_construction=False, is_power_core_staked=True, pending_change=None,
                    building={"name": "Runology Tower", "shorthand": "tower", "level": 2, "foreman_asset_ref": "foreman"})
        plot["capacity"].update(powered_slots=10, max_workers_allowed=10)
    quote = {"construction_ready": False, "requires_foreman": False, "construction_blockers": [], "chunks": [],
             "dec_funding": {"ready": True, "shortfall": 0, "top_up": 0, "construction_dec": 250},
             "material_funding": [{"symbol": "WOOD", "required": 5000, "source": "region", "shortfall": 900},
                                  {"symbol": "GRAIN", "required": 2000, "source": "region", "shortfall": 0}]}

    async def run():
        async with _browser(board, details, tmp_path / "workers-beside-upgrade", width=width) as fixture:
            async def local_art(route):
                art = STATIC / urlsplit(route.request.url).path.split("/static/", 1)[-1]
                await (route.fulfill(path=art) if art.is_file() else route.fallback())

            await fixture.page.route(re.compile(r"/assets/(?:land/(?:land199|worksites)/|resources/)"), local_art)
            fixture.release("scene", "detail", "portrait", "upgrade")
            await fixture.page.route(f"**/api/plots/{uid}/expand*", lambda route: route.fulfill(json=details[uid]))
            await fixture.page.route(f"**/api/plots/{uid}/building-preview*", lambda route: route.fulfill(json=quote))
            sent = []

            async def preview(route):
                sent.append(route.request.post_data_json)
                operation = ["custom_json", {"id": "sm_land_operation", "json": "{}"}]
                await route.fulfill(json={"account": "player0008", "key_tier": "Posting", "chunks": [{"operations": [operation]}]})

            await fixture.page.route("**/api/op-preview*", preview)
            await fixture.module("staging", """(m, uid) => {
                window.hive_keychain = { requestBroadcast() { throw Error('A UI check must never open the wallet'); } };
                for (const slot of [6, 7, 12]) m.CERES_STAGE.push({deed_uid: uid, group_id: 'worker', action: 'stake', slot_index: slot,
                    asset_ref: `staged-${slot}`, _asset_name: `Worker ${slot}`, cooldown: {ready: true}});
                m.stageWorksiteBuild(uid, {kind: 'building', target: 'tower', targetLabel: 'Runology Tower III', level: 3,
                  building: {name: 'Runology Tower', shorthand: 'tower', level: 3}, construction: {}});
            }""", uid)
            await fixture.page.evaluate("document.documentElement.dataset.land199 = 'true'")
            await fixture.module("rows", "(m, uid) => { m.EXPANDED_DATA_LOADED.add(uid); }", uid)
            await fixture.page.locator("#checkout-btn" if width >= 1280 else "#mobile-changes-btn").click()
            if width >= 1280:
                # The three header buttons are one family: same square, same line, same paint; only the bubble says more.
                looks = await fixture.page.evaluate('''() => ['#checkout-btn', '#harvest-btn', 'header [data-work-orders-shortcut]'].map(s => {
                    const b = document.querySelector(s), r = b.getBoundingClientRect(), c = getComputedStyle(b);
                    const i = b.querySelector('.hdr-ic, .ceres-btn__icon').getBoundingClientRect();
                    return {w: r.width, h: r.height, y: r.y, iconW: i.width, dx: Math.round(i.x - r.x), dy: Math.round(i.y - r.y),
                        border: b.matches(':hover') ? null : c.borderColor, paint: b.matches(':hover') ? null : c.backgroundImage}; })''')
                await fixture.page.mouse.move(700, 900)
                assert looks[0]["w"] == looks[0]["h"], looks
                for key in ("w", "h", "y", "iconW", "dx", "dy"):
                    assert looks[0][key] == looks[1][key] == looks[2][key], (key, looks)
                assert looks[1]["paint"] == looks[2]["paint"], looks
                assert looks[0]["paint"] in (None, looks[1]["paint"]), looks
                await expect(fixture.page.locator("#checkout-count")).to_have_text("4")
            panel = fixture.page.locator("#checkout-panel")
            plot = panel.locator(f'.ch-plot[data-ch-key="{uid}"]')
            await expect(plot).to_contain_text("Construction materials are short")
            try:
                await expect(panel.locator(".ch-signing-summary")).to_contain_text("1 signature")
            finally:
                await fixture.page.screenshot(path=tmp_path / f"workers-beside-upgrade-{width}.png", animations="disabled")
            assert [move["asset_ref"] for move in sent[-1]["moves"]] == ["staged-6", "staged-7"], "only open slots are signed"
            # The plot is named once, on top; the upgrade comes first and its workers follow in the same box.
            await expect(plot.locator('[data-checkout-action="go"]')).to_have_count(1)
            await expect(plot.locator('.ch-plot-head [data-checkout-action="go"]')).to_be_visible()
            tops = [(await plot.locator(selector).first.bounding_box())["y"] for selector in
                    (".ch-plot-head", ".ch-worksite-build-row", ".ch-tiles" if width >= 1280 else ".ch-mlist")]
            assert tops == sorted(tops)
            wide = await plot.evaluate("plot => plot.scrollWidth - plot.clientWidth")
            assert wide <= 1, f"the plot box is {wide}px too wide"

            # The plot view names the staged upgrade only: the level before it is implied.
            await plot.locator('[data-checkout-action="go"]').click()
            if width >= 1280:
                badge = fixture.page.locator(".slot-editor .editor-change-badge").filter(has_text="Runology")
                await expect(badge).to_have_text("Staged: Runology Tower III")
                await badge.scroll_into_view_if_needed()
            else:
                subtitle = fixture.page.locator("#mobile-plot-sheet-subtitle")
                await expect(subtitle).to_contain_text("Runology Tower III")
                await expect(subtitle).not_to_contain_text("from")
            await fixture.page.screenshot(path=tmp_path / f"plot-badge-{width}.png", animations="disabled")

    _run(run())


@pytest.mark.parametrize("width", (1600, 390))
def test_changes_show_construction_art_outputs_and_short_dates(width, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id)
    uid = "eos-0008"
    worksite = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    building = next(plot for plot in board["plots"] if plot["deed_uid"] != uid)
    finish = "2099-12-24T11:00:00Z"
    worksite.update(terrain="Mountain", pending_change={"kind": "worksite_change", "to": "iron", "to_label": "Ore Mine", "ready_at": finish})

    async def run():
        async with _browser(board, details, tmp_path / "construction-cards", width=width) as fixture:
            async def local_art(route):
                path = urlsplit(route.request.url).path.split("/static/", 1)[-1]
                art = STATIC / path
                if art.is_file():
                    await route.fulfill(path=art)
                else:
                    await route.fallback()

            await fixture.page.route(re.compile(r"/assets/(?:land/(?:land199|worksites)/|resources/)"), local_art)
            fixture.release("scene", "detail", "portrait", "upgrade")
            await fixture.module("staging", """(m, uid) => m.stageWorksiteBuild(uid, {
              kind: 'building', target: 'mill', level: 2, targetLabel: 'Mill · level 2',
              building: {name: 'Mill', level: 2, output_symbols: ['DREIDAK']}, construction: {bib: 1}
            })""", building["deed_uid"])
            await fixture.page.evaluate("document.documentElement.dataset.land199 = 'true'")
            await fixture.page.locator("#checkout-btn" if width >= 1280 else "#mobile-changes-btn").click()
            panel = fixture.page.locator("#checkout-panel")
            mine = panel.locator('[data-construction-kind="building"]')
            await expect(mine).to_contain_text("Ore Mine")
            await expect(mine.locator(".ch-construction-artwork")).to_have_attribute("src", re.compile("iron"))
            await expect(mine.locator(".ch-construction-outputs li")).to_have_count(5)
            await expect(mine.locator("time")).to_have_text(re.compile(r"24\.12\.99"))
            mill = panel.locator(".ch-worksite-build-row").filter(has_text="Mill · level 2")
            await expect(mill.locator(".ch-construction-artwork")).to_have_attribute("src", re.compile("mill.*lvl_2"))
            await expect(mill.locator(".ch-construction-outputs")).to_contain_text("Dreidak Bites")
            # An upgrade needs no Power Core or Foreman, and a single build step is not shown as a checklist.
            await expect(mill.locator(".ch-building-steps")).to_have_count(0)
            for card, deed_uid in ((mine, uid), (mill, building["deed_uid"])):
                badge = card.locator('.ch-construction-overview [data-checkout-action="go"]')
                await expect(badge).to_be_visible()
                await expect(badge).to_have_attribute("data-deed-uid", deed_uid)
                group = panel.locator(f'.ch-plot[data-ch-key="{deed_uid}"]')
                await expect(group.locator(".ch-plot-summary")).to_contain_text("change")
                await expect(group.locator('.ch-plot-head [data-checkout-action="go"]')).to_have_count(0)
            for artwork in (mine.locator(".ch-construction-artwork"), mill.locator(".ch-construction-artwork")):
                await artwork.evaluate("image => image.decode()")
            assert await panel.evaluate("panel => panel.scrollWidth <= panel.clientWidth + 1")
            await fixture.page.screenshot(path=tmp_path / f"changes-construction-{width}.png", animations="disabled")

            completed = {**worksite, "assets_loaded": True, "workers": [],
                         "asset_fetch": {"status": "retrieved"},
                         "worksite_completion": {"to": "iron", "to_label": "Ore Mine", "grain_cost": 25}}
            await fixture.page.route(f"**/api/plots/{uid}/expand*", lambda route: route.fulfill(json=completed))
            operation = ["custom_json", {"id": "sm_land_feed_worker", "json": '{"deed_uid":"eos-0008"}'}]
            await fixture.page.route(f"**/api/plots/{uid}/worksite-preview*", lambda route: route.fulfill(json={
                "kind": "worksite_completion", "account": "player0008", "grain_cost": 25,
                "chunks": [{"operations": [operation]}],
            }))
            await fixture.page.route("**/api/confirm/review*", lambda route: route.fulfill(json={
                "action_id": "a" * 32, "revision": 1,
            }))
            await fixture.module("board", """(m, completed) =>
                Object.assign(m.BOARD.plots.find(plot => plot.deed_uid === completed.deed_uid), completed)""", completed)
            await fixture.module("checkout", "(m) => m.renderCheckoutSurface()")
            await expect(panel.get_by_text("1 change ready now", exact=True)).to_have_count(0)
            await fixture.page.evaluate("window.hive_keychain = { requestBroadcast() { throw Error('nothing is signed here'); } }")
            await panel.get_by_role("button", name="Review completion").click()
            await expect(panel.get_by_role("heading", name="Review construction")).to_be_visible()
            await expect(panel.get_by_text("Pay 25 Grain")).to_be_visible(timeout=15_000)
            art = panel.locator(".ch-completion-review .ch-construction-artwork")
            await expect(art).to_have_attribute("src", re.compile("iron"))
            await art.evaluate("image => image.decode()")
            await expect(panel.get_by_role("list", name="Produces").locator("li")).to_have_count(5)
            confirm = panel.get_by_role("button", name="Confirm completion")
            await expect(confirm).to_be_visible()
            assert await confirm.evaluate("""button => {
                const payment = button.closest('.ch-completion-review').querySelector('.ch-building-steps');
                return button.getBoundingClientRect().top - payment.getBoundingClientRect().bottom < 100;
            }""")
            await expect(panel.locator("[data-checkout-transaction-status]")).to_have_count(0)
            await expect(mill).to_have_count(0)
            await fixture.page.screenshot(path=tmp_path / f"construction-review-{width}.png", animations="disabled")
            await panel.get_by_role("button", name="Back to Changes").click()
            await expect(mill).to_be_visible()

    _run(run())


@pytest.mark.parametrize("width", (1600, 390))
def test_fill_plot_filter_layout(width, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id)
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == "eos-0008")
    row["terrain"] = "Mountain"
    row["biome"] = {"red": .1, "blue": -.1, "green": 0, "white": 0, "black": 0, "gold": .05}

    async def run():
        async with _browser(board, details, tmp_path / "fill-plot-filters", width=width) as fixture:
            fixture.release("scene", "detail", "portrait", "upgrade")
            await expect(fixture.page.locator("#player-go-btn")).to_have_count(0)
            assert await fixture.page.locator(".board-header #player-input").evaluate(
                "input => input.nextElementSibling.id === 'player-avatar'"
            )
            requested = []

            async def proposal(route):
                requested.append(route.request.post_data_json["settings"]["splinter"])
                await route.fulfill(status=503, json={"detail": "Fixture"})

            await fixture.page.route("**/fill-proposal*", proposal)
            await fixture.module("rows", "(m, uid) => { m.EXPANDED_DATA_LOADED.add(uid); }", row["deed_uid"])
            await fixture.module("fill-plot", "(m, row) => m.openFillPlotModal(row)", row)
            panel = fixture.page.locator("#fill-plot-overlay")
            await expect(panel.get_by_role("button", name="Apply filters")).to_be_visible()
            plot_badges = await fixture.module("terrainAffinity", """(m, row) => {
                const fragment = document.createElement('span');
                fragment.innerHTML = m.terrainAffinityHtml(row, 'editor-row');
                return [...fragment.querySelectorAll('[data-splinter]')].map(badge => badge.dataset.splinter);
            }""", row)
            fill_badges = panel.locator(".fp-splinters [data-splinter]")
            assert await fill_badges.evaluate_all("badges => badges.map(badge => badge.dataset.splinter)") == [*plot_badges, "Neutral"]
            badge = panel.locator(".fp-splinters .terrain-affinity-badge").first
            await expect(badge).to_have_attribute("data-affinity-state", "favoured")
            await expect(badge).to_have_attribute("aria-pressed", "true")
            assert await badge.evaluate("""badge => {
                const style = getComputedStyle(badge, '::before');
                return style.borderStyle === 'solid' && parseFloat(style.borderWidth) >= 3 &&
                    style.borderColor === getComputedStyle(badge).color;
            }""")
            await badge.hover()
            assert await badge.evaluate("""badge => {
                const scroller = badge.closest('.terrain-affinity-viewport');
                const viewport = scroller.getBoundingClientRect();
                const settings = scroller.closest('.fp-settings').getBoundingClientRect();
                const rect = badge.getBoundingClientRect();
                return rect.top - viewport.top >= 4 &&
                    viewport.bottom - rect.bottom >= 4 &&
                    viewport.right <= settings.right &&
                    viewport.left >= settings.left;
            }""")
            assert await panel.locator(".fp-settings").evaluate("""settings => {
                const rows = [...settings.querySelectorAll('.fp-row')];
                const center = node => { const rect = node.getBoundingClientRect(); return rect.y + rect.height / 2; };
                return rows.every(row => Math.abs(center(row) - center(row.previousElementSibling)) < 1 &&
                    Math.abs(row.getBoundingClientRect().left - rows[0].getBoundingClientRect().left) < 1);
            }""")
            assert await panel.locator("[data-fp-range]").evaluate("""form => {
                const [cardType, cardControls, pp, ppControls, apply] = form.children;
                const rect = node => node.getBoundingClientRect();
                const center = node => rect(node).top + rect(node).height / 2;
                const right = rect(form).right - parseFloat(getComputedStyle(form).paddingRight) - form.clientLeft;
                return Math.abs(rect(cardType).left - rect(pp).left) < 1 &&
                    Math.abs(rect(cardControls).left - rect(ppControls).left) < 1 &&
                    Math.abs(center(cardType) - center(cardControls)) < 1 &&
                    Math.abs(center(pp) - center(ppControls)) < 1 &&
                    Math.abs(rect(apply).right - right) < 1;
            }""")
            await badge.click()
            await expect(badge).to_have_attribute("aria-pressed", "false")
            await expect(panel.get_by_role("button", name="Try again")).to_be_visible()
            assert "fire" not in requested[-1].split(",")
            await fixture.page.screenshot(path=tmp_path / f"fill-plot-filters-{width}.png", animations="disabled")

    _run(run())


@pytest.mark.parametrize("width", (1600, 390))
def test_worker_picker_pages_rows_and_loads_next_page(width, report, details_by_id, tmp_path):
    from ceres.land199_buildings import building_projection

    board, details = _payload(report, details_by_id, count=15, capacity=20)
    uid = "eos-0008"
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    for plot in (row, details[uid]):
        plot.update(building=building_projection("Mill", 2, "Mountain", []), terrain="Mountain")

    async def run():
        async with _browser(board, details, tmp_path / "worker-picker-pages", width=width, reduced=True) as fixture:
            page = fixture.page
            requests = []

            async def candidates(route):
                offset = int(parse_qs(urlsplit(route.request.url).query)["offset"][0])
                requests.append(offset)
                await route.fulfill(json={"total": 30, "candidates": [
                    {"asset_ref": f"worker-{index}", "name": f"Candidate {index}", "level": 1,
                     "base_pp": 1000, "construction_pp": 1000, "selectable": True}
                    for index in range(offset, min(offset + 25, 30))
                ]})

            await page.route(f"**/api/plots/{uid}/candidates?*", candidates)
            fixture.release("scene", "detail", "portrait", "upgrade")
            if width >= 1280:
                await fixture.module("picker-actions", "m => m.savePickerViewPreference('grid')")
                await page.set_viewport_size({"width": width, "height": 900})
                await fixture.open(uid)
                await expect(fixture.band(uid)).to_have_attribute("data-plot-state", re.compile("^(ready|degraded)$"), timeout=20_000)
            else:
                await page.locator(f'article.plot-card[data-deed-uid="{uid}"]').click()
            host = fixture.band(uid) if width >= 1280 else page.locator("#mobile-plot-sheet")
            tile = host.locator('.slot-tile-cell > .slot-tile[data-group-id="worker"][data-actionable="1"]').first
            await tile.click()
            grid = page.locator('.inline-picker[data-picker-group="worker"] > .candidate-list')
            await expect(grid.locator(".candidate-grid-card[data-candidate-index]")).to_have_count(25, timeout=15_000)
            assert await grid.locator(".candidate-grid-icon-level").evaluate_all("""rows =>
                rows.length > 0 && rows.every(row => {
                    const icons = row.firstElementChild.getBoundingClientRect();
                    const level = row.lastElementChild.getBoundingClientRect();
                    return level.top >= icons.bottom;
                })
            """)
            await expect(page.get_by_role("button", name="Load 25 more")).to_have_count(0)
            await page.wait_for_function("""() => {
              const picker = document.querySelector('.inline-picker[data-picker-group="worker"]');
              return Math.abs(picker.getBoundingClientRect().bottom - innerHeight) <= 3;
            }""")
            await grid.hover()
            await page.mouse.wheel(0, 240)
            await page.wait_for_function("""() => {
              const grid = document.querySelector('.inline-picker[data-picker-group="worker"] .candidate-list');
              const max = grid.scrollHeight - grid.clientHeight;
              return max > 0 && grid.scrollTop >= Math.min(max - 1, 100);
            }""")
            await grid.evaluate("grid => { grid.scrollTop = grid.scrollHeight; }")
            await expect(grid.locator(".candidate-grid-card[data-candidate-index]")).to_have_count(30)
            assert requests == [0, 25], requests

    _run(run())


def test_mobile_building_harvest_bar_renders_before_plot_detail(report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id)
    uid = "eos-0008"
    building = {"name": "Mill", "level": 1, "pp_per_hour": 1234}
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    row["building"] = details[uid]["building"] = building

    async def run():
        async with _browser(board, details, tmp_path / "mobile-harvest-bar", width=850) as fixture:
            fixture.release("scene", "portrait", "upgrade")
            await fixture.page.locator(f'article.plot-card[data-deed-uid="{uid}"]').click()
            bar = fixture.page.locator(".mobile-plot-sheet .mobile-plot-harvest-band .harvest-bar")
            await bar.wait_for(state="visible")
            assert not fixture.gates["detail"].is_set()
            assert "Mill · L1" in await bar.inner_text()
            assert "PP/hr" in await bar.inner_text()
            await expect(bar.locator("button:visible:disabled")).to_have_count(2)

            fixture.release("detail")
            await expect(bar.locator("button:visible:enabled")).to_have_count(2)
            assert "PP/hr" in await bar.inner_text()

    _run(run())


@pytest.mark.parametrize("width", (390, 1600))
def test_plot_harvest_bar_uses_cached_board_order_on_first_paint(width, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, count=15)
    uid = "eos-0008"
    building = {"name": "Mill", "level": 1, "pp_per_hour": 1234}
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    row["building"] = details[uid]["building"] = building
    active = {"work_order_id": 1, "item_symbol": "OBSIDIAN", "status": 2, "total_quantity": 500,
              "start_date": "2020-12-01T10:00:00Z", "end_date": "2099-12-01T10:00:00Z"}
    other_ready = {"work_order_id": 2, "item_symbol": "OBSIDIAN", "status": 1, "total_quantity": 100}

    async def run():
        async with _browser(board, details, tmp_path / "cached-order", width=width) as fixture:
            fixture.release("scene", "upgrade")

            async def order_queue(route):
                orders = [other_ready, active] if "whole_plot=true" in route.request.url else []
                await route.fulfill(json={"orders": orders})

            await fixture.page.route(f"**/api/plots/{uid}/work-orders*", order_queue)
            await fixture.module("work-order-queue",
                                 "(m,uid) => m.refreshWorkOrderQueue(uid, {wholePlot:true, force:true})", uid)
            if width < 1280:
                await fixture.page.locator(f'article.plot-card[data-deed-uid="{uid}"]').click()
                bar = fixture.page.locator(".mobile-plot-sheet .mobile-plot-harvest-band .harvest-bar")
            else:
                await fixture.open(uid)
                bar = fixture.band(uid).locator(".harvest-bar")
            await bar.wait_for(state="visible")
            assert not fixture.gates["detail"].is_set()
            assert await bar.locator(".harvest-bar-amt").inner_text() == "500"
            assert await bar.locator(".harvest-bar-lbl").inner_text() == "Obsidian"
            await expect(bar.locator("button:visible:disabled")).to_have_count(2)
            assert await bar.locator(".harvest-bar-edge").is_visible()
            assert await bar.evaluate("""bar => {
              const label = bar.querySelector('.harvest-bar-lbl');
              const amount = bar.querySelector('.harvest-bar-amt');
              const icon = bar.querySelector('[data-work-order-icon]');
              const settings = bar.querySelector('.harvest-bar-cog').getBoundingClientRect();
              const orders = bar.querySelector('.harvest-bar-orders').getBoundingClientRect();
              const content = bar.querySelector('.harvest-bar-resource-content').getBoundingClientRect();
              const [name, number, art] = [label, amount, icon].map(el => el.getBoundingClientRect());
              return Math.abs(number.left - name.left) < 1 && number.bottom <= name.top
                && art.right <= number.left && parseFloat(getComputedStyle(amount).fontSize)
                > parseFloat(getComputedStyle(label).fontSize)
                && Math.abs(art.height - parseFloat(getComputedStyle(document.documentElement).fontSize) * 1.98) < .5
                && content.left - settings.right >= 10 && orders.left - content.right >= 10;
            }""")

            fixture.release("detail")
            await expect(bar.locator("button:visible:enabled")).to_have_count(2)
            assert not fixture.gates["portrait"].is_set()
            button = bar.locator(".harvest-bar-orders")
            assert await button.get_attribute("data-harvest-action") is None
            assert await bar.locator(".harvest-bar-amt").inner_text() == "500"
            fixture.release("portrait")

    _run(run())


@pytest.mark.parametrize("width", (390, 1600))
@pytest.mark.parametrize("ore_mine", (False, True))
def test_worksite_harvest_matches_building_summary(ore_mine, width, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, count=15)
    uid = "eos-0008"
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    token = "IRON" if ore_mine else "GRAIN"
    projection = {"token": token, "state": "harvesting", "anchor_at": "2099-01-01T00:00:00Z",
                  "net_at_anchor": 250, "gross_per_hour": 30000}
    if ore_mine:
        projection["ore_split"] = {name: {"min": 15, "max": 25}
                                   for name in ("IRON", "TIN", "COPPER", "RHODIUM", "VANADIUM")}
    for data in (row, details[uid]):
        data.update(building=None, resource=token, harvest=projection)

    async def run():
        async with _browser(board, details, tmp_path / "worksite-harvest", width=width) as fixture:
            fixture.release("scene", "detail", "portrait", "upgrade")
            if width < 1280:
                await fixture.page.locator(f'article.plot-card[data-deed-uid="{uid}"]').click()
                bar = fixture.page.locator(".mobile-plot-sheet .harvest-bar.is-resource-summary")
            else:
                await fixture.open(uid)
                bar = fixture.band(uid).locator(".harvest-bar.is-resource-summary")
            await expect(bar.locator(".harvest-bar-amt")).to_have_text("250.00")
            await expect(bar.locator(".harvest-bar-lbl")).to_have_text("Ores" if ore_mine else "Grain")
            await expect(bar.locator(".harvest-bar-resource-icon .harvest-bar-res")).to_have_count(1)
            assert await bar.evaluate("""bar => {
              const bounds = node => node.getBoundingClientRect();
              const [amount, label] = [...bar.querySelector('.harvest-bar-stack').children].map(bounds);
              const resource = bounds(bar.querySelector('.harvest-bar-resource-icon'));
              const harvest = bounds(bar.querySelector('.harvest-bar-go'));
              return amount.bottom <= label.top && Math.abs(amount.left - label.left) < 1
                && resource.right <= amount.left && harvest.right <= bounds(bar).right
                && harvest.left - amount.right >= 0 && harvest.left - amount.right < 15;
            }""")
            # The icon correction must be rendered in the markup, before any image load event.
            fits = await fixture.module("harvest-state", """(m, row) => {
              const template = document.createElement('template');
              template.innerHTML = m.harvestBarHtml(row);
              return [...template.content.querySelectorAll('.harvest-bar-resource-icon img')]
                .map(image => image.style.transform);
            }""", row)
            assert len(fits) == 1 and all(fits)
            if ore_mine:
                assert "/resources/ore_200.webp" in await bar.locator(".harvest-bar-res").get_attribute("src"), "one icon for all five"
                tip = await bar.locator(".harvest-bar-resource-content").get_attribute("data-tip")
                assert "Expected ore ranges" in tip and "Vanadium" in tip

    _run(run())


@pytest.mark.parametrize("width", (390, 1600))
def test_worksite_orders_pairs_before_other_workers_without_reassigning_slots(width, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, count=15)
    uid = "eos-0008"
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    cards = [
        ("strong", 9000, "Human", []),
        ("companion", 100, "Elf", []),
        ("middle", 4000, "Human", []),
        ("holder", 1000, "Human", [["BLOODLINE", 0.3, "Elf", {"active": True, "companions": ["Eos Worker 2"]}]]),
        ("last", 500, "Human", []),
    ]
    for plot in (row, details[uid]):
        plot["building"] = None
        for worker, (ref, power, subtype, abilities) in zip(plot["workers"], cards):
            worker.update(asset_ref=ref, harvest_pp=power, sub_type=subtype, land_abilities=abilities)

    async def run():
        async with _browser(board, details, tmp_path / "worksite-worker-order", width=width) as fixture:
            fixture.release("scene", "detail", "portrait", "upgrade")
            if width < 1280:
                await fixture.page.locator(f'article.plot-card[data-deed-uid="{uid}"]').click()
                band = fixture.page.locator(".mobile-plot-sheet .editor-band")
            else:
                await fixture.open(uid)
                band = fixture.band(uid)
            cells = band.locator('.slot-group[data-group-id="worker"] .slot-tile-cell[data-roster-worker]')
            await expect(cells).to_have_count(5)
            assert await cells.evaluate_all("""cells => cells.map(cell => [
              cell.dataset.rosterWorker, Number(cell.querySelector('.slot-tile').dataset.slotIndex)
            ])""") == [["holder", 3], ["companion", 1], ["strong", 0], ["middle", 2], ["last", 4]]

    _run(run())


def test_worker_strip_slides_during_drag_and_eases_to_snap_point(report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, count=15)

    async def run():
        async with _browser(board, details, tmp_path / "roster-drag", width=1600) as fixture:
            await fixture.module("horizontal-drag", """() => {
              const editor = document.createElement('div');
              editor.className = 'slot-editor is-expanded-capacity';
              editor.style = 'position:fixed;top:100px;left:100px;z-index:10000';
              editor.innerHTML = `<div class="editor-band"><div class="slot-group" data-group-id="worker">
                <div id="test-worker-strip" class="slot-grid"
                     style="--slot-w:100px;padding:0;width:300px;height:110px;gap:0;visibility:visible">
                     ${'<div class="slot-tile-cell" style="height:80px"></div>'.repeat(6)}
                </div></div></div>`;
              document.body.prepend(editor);
            }""")
            strip = fixture.page.locator("#test-worker-strip")
            assert await strip.evaluate("node => getComputedStyle(node).scrollSnapType") == "inline"
            bounds = await strip.bounding_box()
            assert bounds
            mouse = fixture.page.mouse
            x, y = bounds["x"] + 185, bounds["y"] + 35
            await mouse.move(x, y)
            await mouse.down()
            initial, target = await strip.evaluate("""node => {
              const padding = parseFloat(getComputedStyle(node).scrollPaddingInlineStart) || 0;
              const edge = node.getBoundingClientRect().left + node.clientLeft + padding;
              return [node.scrollLeft, Math.round(
                node.scrollLeft + node.children[1].getBoundingClientRect().left - edge
              )];
            }""")
            for distance in (33, 71):
                await mouse.move(x - distance, y)
                assert await strip.evaluate("node => getComputedStyle(node).scrollSnapType") == "none"
                assert await strip.evaluate("node => node.scrollLeft") == pytest.approx(initial + distance, abs=1)

            await strip.evaluate("""node => {
              window.workerStripFrames = [];
              const record = () => {
                window.workerStripFrames.push(node.scrollLeft);
                if (window.workerStripFrames.length < 45) requestAnimationFrame(record);
              };
              requestAnimationFrame(record);
            }""")
            await mouse.up()
            await fixture.page.wait_for_function(
                "target => Math.abs(document.querySelector('#test-worker-strip').scrollLeft - target) <= 1",
                arg=target,
            )
            frames = await fixture.page.evaluate("window.workerStripFrames")
            assert len({position for position in frames if initial + 71 < position < target}) >= 3

    _run(run())


def test_building_roster_right_edge_fades_before_the_release_snap(report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, count=15)

    async def run():
        async with _browser(board, details, tmp_path / "roster-release-opacity", width=1600) as fixture:
            await fixture.module("horizontal-drag", """m => {
              const editor = document.createElement('div');
              editor.className = 'slot-editor uses-building-roster';
              editor.style = 'position:fixed;top:100px;left:100px;z-index:10000;--slot-w:100px';
              editor.innerHTML = `<div class="slot-group" data-group-id="worker">
                <div id="release-roster" class="slot-grid"
                     style="width:270px;height:110px;gap:0;visibility:visible;pointer-events:auto;padding:0;scroll-padding:0">
                  ${'<div class="slot-tile-cell" style="flex:0 0 100px;height:80px;scroll-snap-align:start"></div>'.repeat(7)}
                </div></div>`;
              document.body.prepend(editor);
              m.refreshBuildingRosters(editor);
            }""")
            strip = fixture.page.locator("#release-roster")
            await strip.evaluate("grid => { grid.scrollLeft = 100; }")
            bounds = await strip.bounding_box()
            assert bounds
            mouse = fixture.page.mouse
            x, y = bounds["x"] + 185, bounds["y"] + 35
            await mouse.move(x, y)
            await mouse.down()
            await mouse.move(x - 35, y)
            await expect(strip).to_have_class(re.compile("is-dragging"))
            right_tile = strip.locator(".slot-tile-cell").nth(4)
            await expect(right_tile).to_have_css("opacity", "0.05")

            await strip.evaluate("""grid => {
              window.releaseFrames = [];
              const tile = grid.children[4];
              const record = () => {
                window.releaseFrames.push([grid.scrollLeft, +getComputedStyle(tile).opacity]);
                if (window.releaseFrames.length < 45) requestAnimationFrame(record);
              };
              requestAnimationFrame(record);
            }""")
            await mouse.up()
            await fixture.page.wait_for_function("() => window.releaseFrames.length === 45")
            frames = await fixture.page.evaluate("window.releaseFrames")
            assert max(opacity for _, opacity in frames) <= .06, frames
            assert len({opacity for _, opacity in frames if 0 < opacity < .05}) >= 3, frames
            assert frames[-1] == [100, 0], frames

    _run(run())


def test_building_roster_fades_partial_slots_and_hides_chains_without_visible_foreman(report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, count=15)

    async def run():
        async with _browser(board, details, tmp_path / "roster-clipping", width=1600) as fixture:
            await fixture.module("horizontal-drag", """m => {
              const editor = document.createElement('div');
              editor.className = 'slot-editor uses-building-roster';
              editor.innerHTML = `<div class="slot-group" data-group-id="worker" style="position:relative">
                <div id="test-roster" class="slot-grid"
                     style="display:flex;gap:10px;width:270px;overflow-x:auto;scroll-snap-type:none">
                  ${['foreman', 'first', 'second', 'spare'].map((ref, i) =>
                    `<div class="slot-tile-cell" data-roster-worker="${ref}" style="flex:0 0 100px;height:80px">
                      <div class="slot-tile" style="width:100%;height:64px"></div>
                      ${i === 1 || i === 2 ? '<span class="slot-kin-chain" data-kin-foreman="foreman">Pair</span>' : ''}
                    </div>`).join('')}
                  <div class="asset-slot" id="fixture-totem" style="flex:0 0 100px;height:80px">Totem</div>
                  <div class="asset-slot" id="fixture-title" style="flex:0 0 100px;height:80px">Title</div>
                </div>
                <div class="slot-roster-nav">
                  <button class="slot-roster-arrow" data-roster-scroll="left">Left</button>
                  <button class="slot-roster-arrow" data-roster-scroll="right">Right</button>
                </div></div>`;
              document.body.append(editor);
              m.refreshBuildingRosters(editor);
            }""")
            grid = fixture.page.locator("#test-roster")
            holder = grid.locator('[data-roster-worker="foreman"]')
            first = grid.locator('[data-roster-worker="first"]')
            second = grid.locator('[data-roster-worker="second"]')
            await expect(second).to_have_attribute("data-roster-preview", "")
            assert await second.evaluate("cell => cell.inert")
            await expect(first.locator(".slot-kin-chain")).to_be_visible()

            await grid.evaluate("grid => { grid.classList.add('is-dragging'); grid.scrollLeft = 45; }")
            await expect(holder).to_have_css("opacity", "0.55")
            await expect(second).to_have_css("opacity", "0.95")
            assert await holder.evaluate("cell => cell.inert")
            await expect(first.locator(".slot-kin-chain")).to_be_hidden()

            await grid.evaluate("""async grid => {
              grid.classList.remove('is-dragging');
              window.dispatchEvent(new Event('resize'));
              await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            }""")
            await expect(holder).to_have_css("opacity", "0")
            await expect(second).to_have_css("opacity", "0.95")
            gaps = await grid.evaluate("""grid => {
              const tile = grid.querySelector('[data-roster-worker="first"]').getBoundingClientRect();
              const left = grid.nextElementSibling.querySelector('[data-roster-scroll="left"]').getBoundingClientRect();
              const right = grid.nextElementSibling.querySelector('[data-roster-scroll="right"]').getBoundingClientRect();
              return [tile.left - left.right, right.left - tile.right];
            }""")
            assert min(gaps) >= 4, gaps

            await grid.evaluate("grid => { grid.classList.add('is-dragging'); grid.scrollLeft = 25; }")
            await expect(holder).to_have_css("opacity", "0.75")
            await expect(second).to_have_css("opacity", "0.75")

            await grid.evaluate("grid => { grid.classList.remove('is-dragging'); grid.scrollLeft = 110; }")
            await expect(second).to_have_css("opacity", "1")
            assert not await second.evaluate("cell => cell.inert")
            await expect(second.locator(".slot-kin-chain")).to_be_hidden()

            await grid.evaluate("grid => { grid.scrollLeft = 0; }")
            await expect(holder).to_have_css("opacity", "1")
            await expect(first.locator(".slot-kin-chain")).to_be_visible()

            # An instant scroll starts and ends at once, so the marker is recorded instead of awaited.
            await grid.evaluate("""grid => {
              window.__rosterMarks = [];
              new MutationObserver(records => window.__rosterMarks.push(...records.map(record => record.oldValue)))
                .observe(grid, { attributes: true, attributeFilter: ['data-roster-scrolling'], attributeOldValue: true });
              grid.scrollLeft = 130;
            }""")
            await fixture.page.wait_for_function("window.__rosterMarks.includes(null)")
            await expect(grid).not_to_have_attribute("data-roster-scrolling", "")
            arrows = fixture.page.locator("#test-roster + .slot-roster-nav > button")
            position = """async buttons => {
              await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
              return buttons.map(button => button.getBoundingClientRect().left);
            }"""
            before = await arrows.evaluate_all(position)
            await grid.evaluate("grid => { grid.classList.add('is-dragging'); grid.scrollLeft = 155; }")
            await expect(grid).not_to_have_attribute("data-roster-scrolling", "")
            assert await arrows.evaluate_all(position) == before

            await grid.evaluate("grid => { grid.classList.remove('is-dragging'); grid.scrollLeft = 235; }")
            totem = grid.locator("#fixture-totem")
            await expect(totem).to_have_css("opacity", "0")
            assert await totem.evaluate("tile => tile.inert")
            fade = await grid.evaluate("""async grid => {
              grid.classList.add('is-dragging');
              grid.scrollLeft = 290;
              await new Promise(resolve => setTimeout(resolve, 180));
              const title = grid.querySelector('#fixture-title');
              const before = +getComputedStyle(title).opacity;
              grid.classList.remove('is-dragging');
              const animation = title.getAnimations().find(animation => animation.transitionProperty === 'opacity');
              return [before, Boolean(animation)];
            }""")
            assert 0 < fade[0] < 1 and fade[1], fade
            await expect(totem).to_have_css("opacity", "1")
            await expect(grid.locator("#fixture-title")).to_have_css("opacity", "0")
            await grid.evaluate("grid => { grid.scrollLeft = grid.scrollWidth; }")
            await expect(grid.locator("#fixture-title")).to_have_css("opacity", "1")

    _run(run())


def test_building_roster_arrows_keep_position_during_hover_and_press():
    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            try:
                page = await browser.new_page()
                await page.set_content("""<div class="slot-editor uses-building-roster">
                  <div class="slot-roster-nav" style="left:200px;top:200px;width:400px">
                    <button class="ceres-btn ceres-btn--glass slot-roster-arrow" data-roster-scroll="left" data-control-mode="icon">Left</button>
                    <button class="ceres-btn ceres-btn--glass slot-roster-arrow" data-roster-scroll="right" data-control-mode="icon">Right</button>
                  </div>
                </div>""")
                for stylesheet in ("buttons.css", "ceres.css"):
                    await page.add_style_tag(path=STATIC / stylesheet)
                for label in ("Left", "Right"):
                    arrow = page.get_by_role("button", name=label)
                    resting = await arrow.bounding_box()
                    assert resting is not None
                    await arrow.hover()
                    await page.evaluate("() => new Promise(resolve => setTimeout(resolve, 150))")
                    hovered = await arrow.bounding_box()
                    assert hovered is not None and abs(hovered["y"] - resting["y"]) <= .5, (resting, hovered)
                    await page.mouse.down()
                    try:
                        await page.evaluate("() => new Promise(resolve => setTimeout(resolve, 150))")
                        pressed = await arrow.bounding_box()
                        assert pressed is not None and abs(pressed["y"] - resting["y"]) <= .5, (resting, pressed)
                    finally:
                        await page.mouse.up()
                        await page.mouse.move(0, 0)
            finally:
                await browser.close()

    _run(run())


@pytest.mark.parametrize("width", (390, 1600))
def test_building_roster_arrows_scroll_and_hide_at_the_edges(width, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, count=15, capacity=20)
    uid = "eos-0008"
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    row["building"] = details[uid]["building"] = {"name": "Mill", "level": 2, "pp_per_hour": 1234}

    async def run():
        async with _browser(board, details, tmp_path / f"roster-arrows-{width}", width=width) as fixture:
            fixture.release("scene", "detail", "portrait", "upgrade")
            if width < 1280:
                await fixture.page.locator(f'article.plot-card[data-deed-uid="{uid}"]').click()
                band = fixture.page.locator(".mobile-plot-sheet .editor-band")
            else:
                await fixture.open(uid)
                band = fixture.band(uid)
            grid = band.locator('.slot-group[data-group-id="worker"] > .slot-grid')
            left = band.get_by_role("button", name="Show worker slots to the left", include_hidden=True)
            right = band.get_by_role("button", name="Show worker slots to the right", include_hidden=True)
            await expect(band).to_have_attribute("data-plot-state", re.compile("^(ready|degraded)$"), timeout=20_000)
            await expect(right).to_be_visible(timeout=8000)
            await expect(left).to_be_hidden()
            assert await right.evaluate("""button => {
              const tile = button.closest('.slot-group').querySelector('.slot-tile-cell > .slot-tile');
              const box = tile.getBoundingClientRect();
              const arrow = button.getBoundingClientRect();
              return Math.abs(box.top + box.height / 2 - arrow.top - arrow.height / 2) < 1;
            }""")

            await right.click()
            await expect(left).to_be_visible()
            assert await grid.evaluate("grid => grid.scrollLeft") > 0
            # Let the arrow's glide end first. Only a script can jump the strip in mid-glide, and Chromium then
            # reports the end of the scroll before the scroll itself.
            await expect(grid).not_to_have_attribute("data-roster-scrolling", "")
            await grid.evaluate("grid => grid.scrollLeft = grid.scrollWidth")
            await expect(right).to_be_hidden()
            await expect(left).to_be_visible()
            await expect(grid).not_to_have_attribute("data-roster-scrolling", "")
            end_arrow = await left.bounding_box()
            assert end_arrow

            end = await grid.evaluate("grid => grid.scrollLeft")
            await left.click()
            await fixture.page.wait_for_function(
                "(end) => document.querySelector('.uses-building-roster .slot-grid').scrollLeft < end - 20", arg=end,
            )
            await expect(grid).not_to_have_attribute("data-roster-scrolling", "")
            # Some plots have equipment beyond the last worker. Check a position with workers on both sides.
            await grid.evaluate("grid => grid.scrollLeft = (grid.scrollWidth - grid.clientWidth) / 2")
            await expect(left).to_be_visible()
            await expect(right).to_be_visible()
            await expect(grid).not_to_have_attribute("data-roster-scrolling", "")
            read_gaps = """grid => {
              const tiles = [...grid.querySelectorAll(':scope > .slot-tile-cell:not([data-roster-clipped])')];
              const left = grid.nextElementSibling.querySelector('[data-roster-scroll="left"]').getBoundingClientRect();
              const right = grid.nextElementSibling.querySelector('[data-roster-scroll="right"]').getBoundingClientRect();
              return [tiles[0].getBoundingClientRect().left - left.right,
                right.left - tiles.at(-1).getBoundingClientRect().right];
            }"""
            # The strip marks its cut-off workers on the next scroll event, so a slow machine may need a moment.
            for _ in range(100):
                gaps = await grid.evaluate(read_gaps)
                if min(gaps) >= 4:
                    break
                await asyncio.sleep(.05)
            assert min(gaps) >= 4, gaps
            middle_arrow = await left.bounding_box()
            assert middle_arrow and abs(end_arrow["x"] - middle_arrow["x"]) <= 1

            await grid.evaluate("grid => {\n"
                                "  Array.from(grid.children).slice(1).forEach(cell => cell.remove());\n"
                                "  window.dispatchEvent(new Event('resize'));\n"
                                "}")
            await expect(left).to_be_hidden()
            await expect(right).to_be_hidden()

    _run(run())


@pytest.mark.parametrize("width", (390, 1600))
def test_worker_abilities_fit_above_names_without_increasing_plot_height(width, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, count=15)
    uid = "eos-0008"
    row = next(plot for plot in board["plots"] if plot["deed_uid"] == uid)
    codes = ["GRAIN", "WOOD", "STONE", "IRON", "DD", "LL"]
    for plot in (row, details[uid]):
        for worker, abilities in zip(plot["workers"], (codes[:4], codes[:5], codes, ["ENERGIZED"] + codes[:4])):
            worker["land_abilities"] = [[ability, 10] for ability in abilities]

    async def run():
        async with _browser(board, details, tmp_path / f"worker-abilities-{width}", width=width) as fixture:
            fixture.release("scene", "detail", "portrait", "upgrade")
            if width < 1280:
                await fixture.page.locator(f'article.plot-card[data-deed-uid="{uid}"]').click()
                band = fixture.page.locator(".mobile-plot-sheet .editor-band")
            else:
                await fixture.open(uid)
                band = fixture.band(uid)
            await expect(band.locator(".slot-foot")).to_have_count(4)
            assert await band.evaluate("""band => {
              const tiles = [...band.querySelectorAll('.slot-tile[data-group-id="worker"]')];
              return tiles.slice(0, 4).map(tile =>
                [...tile.querySelector('.slot-foot .slot-ability-row.is-centred').children].map(line => line.children.length)
              );
            }""") == [[4], [3, 2], [3, 3], [3, 2]]
            await expect(band.locator('.slot-foot img[src*="energized"]')).to_have_count(1)
            assert await band.evaluate("""band => {
              const rows = [...band.querySelectorAll('.slot-foot .slot-ability-row.is-stacked')];
              const icon = (row, queue, index) => row.children[queue].children[index].getBoundingClientRect();
              const spacing = row => [icon(row, 0, 1).left - icon(row, 0, 0).left,
                                      icon(row, 1, 0).top - icon(row, 0, 0).top];
              const energized = spacing(rows[2]);
              return rows.slice(0, 2).every(row => spacing(row).every((gap, i) => gap < energized[i]));
            }""")
            assert await band.evaluate("""band => {
              const feet = [...band.querySelectorAll('.slot-foot')];
              const inside = feet.every(foot => {
                const tile = foot.closest('.slot-tile');
                const box = tile.getBoundingClientRect();
                const nameTop = tile.querySelector('.slot-name').getBoundingClientRect().top;
                return [...foot.querySelectorAll('.slot-ability-item')].every(icon => {
                  const visible = icon.getBoundingClientRect();
                  return visible.width > 0 && visible.left >= box.left && visible.right <= box.right
                    && visible.top >= box.top && visible.bottom <= nameTop;
                });
              });
              const originalHeight = band.getBoundingClientRect().height;
              feet.forEach(foot => foot.remove());
              return inside && Math.abs(originalHeight - band.getBoundingClientRect().height) < .5;
            }""")

    _run(run())


def test_desktop_harvest_summary_precedes_worker_art(report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, count=15)
    details["eos-0008"]["swap_targets"] = [{"target": "grain_farm"}]

    async def run():
        async with _browser(board, details, tmp_path / "desktop-harvest-bar",
                            mutation=HOLD_PORTRAIT_REVEAL) as fixture:
            await fixture.open()
            fixture.release("detail", "scene")
            bar = fixture.band().locator(".harvest-bar")
            await bar.wait_for(state="visible", timeout=2500)
            assert not fixture.gates["portrait"].is_set()
            assert await bar.evaluate("bar => !bar.closest('[inert], [aria-hidden=true]')")
            await expect(bar.locator(".harvest-bar-cog")).to_be_enabled()

            fixture.release("portrait", "upgrade")
            await fixture.terminal()
            assert not await bar.locator(".harvest-bar-cog").evaluate("button => button.inert")

    _run(run())


def test_board_sorts_structure_and_live_work_order_counts(report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, count=15)
    buildings = {
        "eos-0000": ("Mill", 2, 3),
        "eos-0001": ("Mine", 1, 0),
        "eos-0002": ("Mill", 1, 2),
        "eos-0014": ("Diner", 1, 1),
    }
    for row in board["plots"]:
        uid = row["deed_uid"]
        row.pop("pending_change", None)
        if uid in buildings:
            name, level, _ = buildings[uid]
            row["building"] = details[uid]["building"] = {"name": name, "level": level}
    building_row = board["plots"][0]
    building_row["base_pp"] = building_row["base_pp_after_cap"] = 100
    building_row["capacity"]["worker_count"] = 20
    building_row["pp_tooltip"]["workers"] = ["Worker name to omit", "Another worker name"]
    terrains = {
        "eos-0000": ("Canyon", "Neutral", "KARNMIX", "Ore Mine", ["IRON", "TIN"]),
        "eos-0001": ("Hills", "Life", "LATHEMEAL", "Quarry", ["STONE"]),
        "eos-0002": ("Mountain", "Fire", "FROXMASH", "Ore Mine", ["IRON", "TIN"]),
        "eos-0003": ("Lake", "Water", "STEW", "Grain Farm", ["GRAIN"]),
    }
    for row in board["plots"]:
        if row["deed_uid"] in terrains:
            name, element, food, worksite, symbols = terrains[row["deed_uid"]]
            row.update(terrain=name, terrain_food={"element": element, "food": food,
                       "outputs": [{"worksite": worksite, "resources": symbols}]})

    async def run():
        async with _browser(board, details, tmp_path / "sort-buildings", width=1600) as fixture:
            known = {"eos-0000", "eos-0001", "eos-0002"}
            late = asyncio.Event()

            async def order_queue(route):
                uid = urlparse(route.request.url).path.split("/")[-2]
                if uid not in known:
                    await late.wait()
                count = buildings[uid][2]
                orders = [{"work_order_id": i, "item_symbol": "OBSIDIAN", "status": 3} for i in range(count)]
                await route.fulfill(json={"orders": orders})

            await fixture.page.route("**/api/plots/*/work-orders*", order_queue)
            await fixture.page.evaluate("document.documentElement.dataset.land199 = 'true'")
            await fixture.module("table", "m => m.render()")

            async def visible_building_order():
                return await fixture.module("table", "(m,ids) => m.CURRENT_ROWS.map(r=>r.deed_uid).filter(id=>ids.includes(id))",
                                            list(buildings))

            structure = fixture.page.locator('th[data-key="structure"]')
            await structure.click()
            assert await visible_building_order() == ["eos-0014", "eos-0000", "eos-0002", "eos-0001"]
            assert await structure.get_attribute("aria-sort") == "ascending"

            for uid in known:
                await fixture.module("work-order-queue",
                                     "(m,uid) => m.refreshWorkOrderQueue(uid, {wholePlot:true, force:true})", uid)
            orders = fixture.page.locator('th[data-key="production"]')
            assert await orders.inner_text() == "Production"
            assert await orders.evaluate("el => el.previousElementSibling.dataset.key") == "structure"
            assert await fixture.page.locator('th[data-key="construction_pp"]').get_attribute("aria-label") == "Boosted"
            for uid in ("eos-0000", "eos-0003"):
                production = fixture.page.locator(f'tr.plot-row[data-deed-uid="{uid}"] td.col-w-production')
                assert await production.count() == 1
                assert await production.evaluate("cell => getComputedStyle(cell).textAlign") == "right"
            building = fixture.page.locator('tr.plot-row[data-deed-uid="eos-0000"]')
            icon_group = building.locator(".board-order-icons")
            await expect(icon_group.locator(".board-order-icon")).to_have_count(3)
            assert await icon_group.evaluate("""group => {
              const last = group.lastElementChild.getBoundingClientRect();
              return Math.abs(last.right - group.getBoundingClientRect().right) < 1;
            }""")
            for title, count_text in (("Base PP", "20 workers"), ("Boosted PP", "Workers: 20"), ("Total PP", "Workers: 20")):
                body = await building.locator(f'[data-tip="{title}"]').get_attribute("data-tip-body")
                assert count_text in body
                assert "Worker name to omit" not in body and "Another worker name" not in body
            await orders.click()
            assert await orders.get_attribute("aria-sort") == "ascending"
            assert await visible_building_order() == ["eos-0001", "eos-0002", "eos-0000", "eos-0014"]
            late.set()
            await fixture.page.wait_for_function("""(expected) => {
              const ids = [...document.querySelectorAll('tr.plot-row')].map(row => row.dataset.deedUid)
                .filter(id => expected.includes(id));
              return ids.join() === expected.join();
            }""", arg=["eos-0001", "eos-0014", "eos-0002", "eos-0000"])
            assert await visible_building_order() == ["eos-0001", "eos-0014", "eos-0002", "eos-0000"]
            await orders.click()
            assert await orders.get_attribute("aria-sort") == "descending"
            assert await visible_building_order() == ["eos-0000", "eos-0002", "eos-0014", "eos-0001"]
            terrain = fixture.page.locator('th[data-key="terrain"]')
            await terrain.click()
            assert await fixture.module("table", "(m,ids) => m.CURRENT_ROWS.filter(r => ids.includes(r.deed_uid)).map(r => r.terrain)",
                                        list(terrains)) == ["Mountain", "Lake", "Hills", "Canyon"]
            cells = fixture.page.locator("td.has-terrain-food")
            assert await cells.evaluate_all("""cells => cells.every(cell => {
                const left = cell.querySelector('.terrain-emblem').getBoundingClientRect();
                const right = cell.querySelector('.terrain-food-icon').getBoundingClientRect();
                const edge = cell.getBoundingClientRect();
                return Math.abs((left.left - edge.left) - (edge.right - right.right)) < 1;
            })""")
            mountain = cells.filter(has_text="Mountain").first
            await expect(mountain.locator(".terrain-food-icon")).to_have_attribute("alt", "Froxmash")
            assert "Ore Mine: Iron, Tin" in await mountain.get_attribute("data-tip-body")
            terrain_filter = fixture.page.locator("#terrain-filter").locator("..").locator(".csel-trigger")
            await terrain_filter.click()
            menu = terrain_filter.locator("..")
            assert await menu.locator(".csel-group-header").all_text_contents() == [
                "Fire · Froxmash", "Water · Wrul Stew", "Life · Lathemeal", "Neutral · Karn Mix",
            ]
            assert await menu.locator(".csel-option-trailing img").count() == 4
            assert await menu.locator(".csel-option-trailing img").evaluate_all(
                "icons => Math.max(...icons.map(icon => icon.getBoundingClientRect().right)) - Math.min(...icons.map(icon => icon.getBoundingClientRect().right)) < 1"
            )

    _run(run())


async def _g19(f, expect_cover_mutation=False, after_scene_mutation=None):
    f.details['eos-0008']['swap_targets']=[{'target':'grain_farm'}]
    await f.open()
    if expect_cover_mutation:
        assert await f.band().locator('.eos-worker-cover').evaluate("n=>['top','bottom','left','right'].every(k=>getComputedStyle(n)[k]==='0px')"), "G19 cover red mutation did not land after plot setup"
    # retired the vertical `data-terrain-affinity="editor"` column on
    # desktop (`presentation` is always truthy here, so `renderEditorBandContents` no
    # longer emits it) -- the desktop splinter run is now the horizontal
    # `.editor-splinter-affinity [data-terrain-affinity="editor-row"]` row inside
    # `.slot-group-controls`, before Fill plot. Same invariant (visibility/gating through
    # every ancestor), new surface. The row is drawn with the plot's detail: the scaffold
    # shown while the detail is held keeps an empty, inert controls row (R-161 permanent
    # geometry), so the run is checked once the detail is in, with the scene still held.
    assert not await f.band().locator('.editor-splinter-affinity').count()
    f.release("detail")
    # The Harvest cog is available independently of the worker controls.
    await f.band().locator(WORKSITE_CONTROL).wait_for(state="attached")
    assert await f.band().locator('.editor-splinter-affinity [data-terrain-affinity="editor-row"] [data-affinity-state]').count() == 6
    early = await f.band().evaluate("""band=>{
      const run=band.querySelector('.editor-splinter-affinity [data-terrain-affinity="editor-row"]'),veil=band.querySelector('.eos-scenic-veil'),cover=band.querySelector('.eos-worker-cover');
      if(!run||!veil||!cover) throw new Error('Missing footer affinity run, scenic veil, or worker cover');
      const r=run.getBoundingClientRect(), main=run.closest('.editor-main'),cr=cover.getBoundingClientRect();
      const overlap=Math.min(cr.right,r.right)-Math.max(cr.left,r.left), vertical=Math.min(cr.bottom,r.bottom)-Math.max(cr.top,r.top);
      return {veilParent:veil.parentElement===band,veilZ:Number(getComputedStyle(veil).zIndex),
        mainZ:Number(getComputedStyle(main).zIndex),height:band.getBoundingClientRect().height,
        hiddenByAria:!!run.closest('.editor-splinter-affinity').parentElement.closest('[aria-hidden="true"]'),controlsGated:!!band.querySelector('.slot-group-controls .slot-bulk')?.closest('[inert]'),coverOverlap:overlap>0&&vertical>0,
        runTop:r.top,runBottom:r.bottom,coverTop:cr.top,coverBottom:cr.bottom};
    }""")
    # A red cover must reach its own geometry guard even if a separate exposure
    # invariant also fails while the scene is held.
    assert not early["coverOverlap"], "G19 worker cover excludes the full footer affinity run"
    assert early["veilParent"] and early["veilZ"] > early["mainZ"], "G19 scenic veil remains above the affinity stacking context"
    assert abs(early["height"] - f.reserved) <= 0.5 and not early["hiddenByAria"], (early, f.reserved)
    assert early["controlsGated"], "G19 worker controls remain gated during scenic release"
    await f.screenshot("badges-beneath-initial-veil")
    f.release("scene")
    await f.page.wait_for_function("() => {const n=document.querySelector('.editor-band .eos-scenic-veil');return n&&(n.hidden||getComputedStyle(n).opacity==='0')}",timeout=1200)
    assert await f.band().locator(".eos-scenic-veil").evaluate("n=>n.hidden?'0':getComputedStyle(n).opacity") == "0"
    # The opaque worker cover is retired (see G4): the workers stay unrevealed because their
    # held portraits are unpainted.
    assert await f.band().locator(".slot-tile-cell img.eos-portrait-fill").evaluate_all(
        "nodes=>nodes.filter(n=>{const s=getComputedStyle(n);return s.visibility!=='hidden'&&Number(s.opacity)>0}).length") == 0
    run = f.band().locator('.editor-splinter-affinity [data-terrain-affinity="editor-row"]')
    for _ in range(40):  # the scene's release starts the portrait reads; they reach the fixture a moment later
        if f.active > 0:
            break
        await asyncio.sleep(0.05)
    assert not f.gates['portrait'].is_set() and f.active>0, "G19 fixture holds actual portrait requests after scenic release"
    assert any('/cards/' in r['path'] or 'eos-skin' in r['path'] for r in f.requests), "G19 fixture requested worker portraits"
    if after_scene_mutation:
        assert await f.band().evaluate(after_scene_mutation), "G19 inherited footer gate mutation actually landed after scene release"
    assert await run.evaluate("""n=>{
      for(let node=n;node;node=node.parentElement){const s=getComputedStyle(node);
        if(node.inert||node.getAttribute('aria-hidden')==='true'||s.visibility!=='visible'||s.display==='none'||Number(s.opacity)<1)return false;
      }return true;
    }"""), "G19 scene-released badges are exposed before delayed portraits through every footer ancestor"
    await expect(f.band().locator(WORKSITE_CONTROL)).to_be_enabled()
    assert await f.band().locator(".slot-group-controls .slot-bulk").evaluate_all("nodes=>nodes.length>0&&nodes.every(n=>!!n.closest('[inert]'))"), "G19 worker controls remain gated after scenic release"
    labels = await run.locator('[aria-label]').evaluate_all("nodes=>nodes.map(n=>n.getAttribute('aria-label'))")
    # the editor's row shows the plot's six splinter facts, each with its own accessible label
    # only the interactive picker surface adds a seventh, Neutral (terrainAffinity.js, since 1.0.0).
    assert len(labels) >= 6 and all(labels), labels
    await f.screenshot("building-and-badges-before-workers")
    f.release("portrait", "upgrade")
    await f.terminal()
    _stable(await f.trace())


# Art that never arrives (or never decodes) is no longer frozen at the first 10 s budget
# eos.js retries it on the art.js schedule (1, 2, 4, 8, 15 s, each with a 10 s budget)
# and freezes it to the named fallback only after the last attempt, about a minute in.
# The guards that need that frozen fallback run the same schedule and budgets scaled 1/50.
# Read from the file: the public copy drops the request ids from its comments, so the text differs between the two.
_ART_TIMING = re.search(r"const CARD_SERVICE_BUDGET_MS = 10000;\nconst SCENE_SERVICE_BUDGET_MS = 10000;\n.*?const RECOVERY_DELAYS_MS = IMAGE_RETRY_DELAYS_MS;",
                        (STATIC / "eos.js").read_text(encoding="utf-8"), re.S).group(0)
FAST_ART_RECOVERY = ("eos.js", _ART_TIMING, _ART_TIMING
                     .replace("CARD_SERVICE_BUDGET_MS = 10000;", "CARD_SERVICE_BUDGET_MS = 200;")
                     .replace("SCENE_SERVICE_BUDGET_MS = 10000;", "SCENE_SERVICE_BUDGET_MS = 200;")
                     .replace("RECOVERY_DELAYS_MS = IMAGE_RETRY_DELAYS_MS;", "RECOVERY_DELAYS_MS = IMAGE_RETRY_DELAYS_MS.map((delay) => delay / 50);"))


SCENARIOS = {f"G{i}":globals()[f"_g{i}"] for i in range(1, 20)}


@pytest.mark.parametrize("guard", SCENARIOS)
def test_plot_reveal_guards(guard, report, details_by_id, tmp_path):
    capacity = 50 if guard == "G12" else 5
    count = 460 if guard in ("G10", "G18") else 80
    board, details = _payload(report, details_by_id, count=count, capacity=capacity, long=guard == "G14")

    async def run():
        mutation = {"G6": FAST_ART_RECOVERY, "G19": HOLD_PORTRAIT_REVEAL}.get(guard)
        async with _browser(board, details, tmp_path / guard, reduced=guard == "G11",
                            mutation=mutation) as fixture:
            await SCENARIOS[guard](fixture)
            assert not fixture.errors, fixture.errors

    _run(run())


# The board's layout tiers are in em of the root font (index.html: a larger browser text
# size narrows the EFFECTIVE width, `e = (innerWidth - scrollbar) * 16 / rem`, the same way
# browser zoom does), and at e <= 1279 the board is the phone card view by design -- no
# table, no desktop band. So a text-zoom case runs at the viewport that keeps the width
# under test in em at that root font (width * font / 16): the same em geometry the width x
# zoom grid means, on the desktop table, and the 16px cases at their own widths. The 1280
# column is the tier boundary itself: the board's 10px scrollbar puts a 1280 * font / 16
# viewport at e = 1270, the card view, so it runs just inside the desktop tier (16px past
# the boundary: measured, a viewport exactly one scrollbar past it can keep the card view
# it was first drawn in).
_SCROLLBAR_PX = 16


def _zoomed_viewport(width, font):
    if width > 1280:
        return width * font // 16
    return 1280 * font // 16 + _SCROLLBAR_PX


@pytest.mark.parametrize("width", (1920, 1745, 1536, 1280))
@pytest.mark.parametrize("font", (16, 20, 32))
def test_g2_effective_width_and_text_zoom(width, font, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, capacity=20)

    async def run():
        async with _browser(board, details, tmp_path / f"G2-{width}-{font}", width=_zoomed_viewport(width, font), font=font) as fixture:
            layout = await fixture.page.evaluate("""() => ({phone: document.documentElement.classList.contains('ceres-lw-le-1279'),
              effective: window.ceresScale.design * 16 / parseFloat(getComputedStyle(document.documentElement).fontSize)})""")
            assert not layout["phone"] and layout["effective"] >= min(width, 1280) - 16, (width, font, layout)
            await _g2(fixture)

    _run(run())


@pytest.mark.parametrize("capacity,no_art", ((0, True), (1, True), (50, False)))
def test_g1_g12_capacity_branches(capacity, no_art, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, capacity=capacity, no_art=no_art)

    async def run():
        async with _browser(board, details, tmp_path / f"G12-capacity-{capacity}") as fixture:
            await _g12(fixture)
            await asyncio.sleep(0.15)
            _stable(await fixture.trace())

    _run(run())


@pytest.mark.parametrize("reduced", (False, True))
@pytest.mark.parametrize("count", (1, 9, 80))
def test_g17_clamped_extent_and_reduced_motion(count, reduced, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, count=count)

    async def run():
        async with _browser(board, details, tmp_path / f"G17-{count}-{reduced}", reduced=reduced) as fixture:
            await _g17(fixture)

    _run(run())


@pytest.mark.parametrize("intent", ("wheel", "key", "touch", "scrollbar", "close", "sort", "filter", "refresh", "unmount", "resize", "stage", "open-b"))
@pytest.mark.parametrize("count", (80, 460))
def test_g18_pending_write_cancellation_matrix(intent, count, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id, count=count)

    async def run():
        async with _browser(board, details, tmp_path / f"G18-{intent}-{count}") as f:
            f.release("scene", "portrait", "upgrade")
            if intent != "stage":
                f.release("detail")
            await f.open()
            if intent == "stage":
                # R-161 ruling: pending permanent frames stay inert
                # staging begins only after the detail-ready replacement is mounted.
                await f.page.wait_for_function("document.querySelector('.editor-band[data-eos-detail-scaffold]')?.dataset.plotState==='preparing'")

                # and the R-161 plan (ceres-r161-plot-open-loading-animation-2026-09-06.md)
                # require the scene, final tile frames, and controls row to survive the handoff.
                async def permanent_geometry():
                    return await f.band().evaluate("""band => {
                      const permanent = [...band.querySelectorAll('[data-eos-permanent-frame]')];
                      const workers = permanent.filter(node => node.matches('.slot-tile-cell'));
                      const power = permanent.find(node => node.querySelector('.slot-power'));
                      const assets = permanent.filter(node => node.matches('.asset-slot'));
                      const workerNames = new Map(workers.map((node, index) => [node, `worker[${index + 1}]`]));
                      const assetNames = new Map(assets.map((node, index) => [node, index === 0 ? 'totem' : index === 1 ? 'title' : `asset[${index}]`]));
                      const named = permanent.map((node, index) => [
                        workerNames.get(node) || (node === power ? 'power' : assetNames.get(node) || `permanent[${index}]`),
                        node,
                      ]);
                      const controls = band.querySelector('.slot-group-controls');
                      if (controls) named.push(['controls', controls]);
                      const boxes = named.map(([name, node]) => {
                        const rect = node.getBoundingClientRect();
                        return {name, x: rect.x, y: rect.y, width: rect.width, height: rect.height};
                      });
                      return {permanentCount: permanent.length, boxes};
                    }""")

                await _scroll_at_rest(f.page)
                before = await permanent_geometry()
                required = {"power", "totem", "title", "controls"}
                names = {box["name"] for box in before["boxes"]}
                assert required <= names, f"R-161 missing permanent geometry frame(s): {sorted(required - names)}"
                await f.band().locator('.eos-permanent-frame .slot-tile').first.click(force=True)
                assert await f.module("staging", "m=>m.CERES_STAGE.length") == 0
                f.release("detail")
                await f.page.wait_for_function("!document.querySelector('.editor-band[data-eos-detail-scaffold]')")
                after = await permanent_geometry()
                names = {box["name"] for box in after["boxes"]}
                assert required <= names, f"R-161 missing permanent geometry frame(s): {sorted(required - names)}"
                assert after["permanentCount"] == before["permanentCount"], (
                    "R-161 permanent frame count changed: " f"before={before['permanentCount']} after={after['permanentCount']}"
                )
                assert [box["name"] for box in after["boxes"]] == [box["name"] for box in before["boxes"]], (
                    "R-161 permanent frame set changed: " f"before={[box['name'] for box in before['boxes']]} " f"after={[box['name'] for box in after['boxes']]}"
                )
                for old, new in zip(before["boxes"], after["boxes"]):
                    for dimension in ("x", "y", "width", "height"):
                        delta = new[dimension] - old[dimension]
                        assert abs(delta) <= 1, (
                            f"R-161 frame {old['name']} {dimension} delta={delta:.3f}px " f"(before={old[dimension]:.3f}px after={new[dimension]:.3f}px)"
                        )
                remove = f.band().locator('[data-slot-action="remove"][data-group-id="worker"]').first
                await remove.click(force=True)
                await _staged_removal(f)
                assert await f.module("staging", "m=>m.CERES_STAGE.length") == 1
            elif intent == "wheel":
                await f.page.mouse.wheel(0, 120)
            elif intent == "key":
                await f.page.keyboard.press("PageDown")
            elif intent == "touch":
                await f.page.touchscreen.tap(1800, 600)
            elif intent == "scrollbar":
                await f.page.mouse.click(1918, 400)
            elif intent == "close":
                await f.band().get_by_role("button", name="Close plot", exact=False).click()
            elif intent == "sort":
                await f.page.locator('th[data-key="plot"]').click()
            elif intent == "filter":
                await f.page.locator("#text-filter").fill("no matching plot")
            elif intent == "refresh":
                await f.module("board", "m=>{m.loadBoard();return true}")
            elif intent == "unmount":
                if count > 400:
                    # A script scroll cannot unmount the opening plot: the reveal's viewport
                    # lease keeps writing the plot's own position until it lands (eos.js
                    # centreReservedPlot), so the row stays in the window. The reader's way
                    # out -- End -- ends the lease and the virtual window drops the row.
                    await f.page.keyboard.press("End")
                    await f.page.wait_for_function("!document.querySelector('tr.plot-row[data-deed-uid=\"eos-0008\"]')")
                else:
                    await f.page.evaluate("window.scrollTo({top:document.scrollingElement.scrollHeight,behavior:'instant'})")
                    await f.module("table", "m=>m.render(true)")
            elif intent == "resize":
                await f.page.set_viewport_size({"width":1745,"height":1080})
            elif intent == "open-b":
                await f.open("eos-0009")
                await asyncio.sleep(0.35)
            await asyncio.sleep(0.05)
            trace = await f.trace()
            writes = len([w for w in trace["writes"] if "/eos.js" in w["stack"]])
            await asyncio.sleep(0.4)
            after = await f.trace()
            assert len([w for w in after["writes"] if "/eos.js" in w["stack"]]) == writes, (intent,after["writes"])
    _run(run())


async def _stale_anchor_observation(f):
    old = await f.module("table", "m=>m.captureTableAnchor()")
    assert old and "viewportEpoch" in old
    old["uid"], old["top"] = "eos-0008", -180
    target = await f.open()
    await asyncio.sleep(0.4)
    assert abs(await f.page.evaluate("scrollY") - target["target"]) <= 0.5
    await f.module("table", "(m,arg)=>requestAnimationFrame(()=>m.refreshVirtualLayout('eos-0008',arg))", old)
    await asyncio.sleep(0.08)
    assert abs(await f.page.evaluate("scrollY") - target["target"]) <= 0.5, "Queued stale anchor restored after lease release"


@pytest.mark.parametrize("mutated", (False, True))
def test_g18_stale_anchor_guard_rejects_its_red_mutation(mutated, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id)
    mutation = ("table.js", " || anchor.viewportEpoch !== viewportEpoch", "") if mutated else None

    async def run():
        async with _browser(board, details, tmp_path / f"G18-stale-mutation-{mutated}", mutation=mutation) as f:
            if mutated:
                assert f.mutation_hits == 1, "Changed the loaded table module exactly once"
                with pytest.raises(AssertionError, match="Queued stale anchor restored after lease release"):
                    await _stale_anchor_observation(f)
            else:
                await _stale_anchor_observation(f)

    _run(run())


@pytest.mark.parametrize("guard,css", (
    ("G1", ".editor-band {block-size:auto!important;min-block-size:0!important}"),
    ("G2", ".editor-band {inline-size:100vw!important;max-inline-size:none!important}"),
    # the worker cover is retired (see _g4); the red mutation paints the held portraits.
    ("G4", ".slot-tile-cell img.eos-portrait-fill {opacity:1!important;visibility:visible!important}"),
    ("G19", ".editor-main {z-index:5!important}"),
    # the cover is retired (mounted `hidden`); the red mutation also shows it again.
    ("G19-cover", ".eos-worker-cover {display:block!important;top:0!important;bottom:0!important;left:0!important;right:0!important}"),
))
def test_visual_guards_reject_their_red_mutations(guard, css, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path / f"{guard}-mutation") as fixture:
            await fixture.page.add_style_tag(content=css)
            message={"G19":"G19 scenic veil remains above the affinity stacking context", "G19-cover":"G19 worker cover excludes the full footer affinity run"}.get(guard)
            with pytest.raises(AssertionError,match=message):
                if guard == "G19-cover":
                    await _g19(fixture, expect_cover_mutation=True)
                else:
                    await SCENARIOS[guard](fixture)

    _run(run())


@pytest.mark.parametrize("gate", ["inert", "aria", "visibility", "opacity"])
def test_g19_inherited_footer_gate_rejected_after_scene_before_portraits(gate, report, details_by_id, tmp_path):
    board,details=_payload(report,details_by_id)
    mutations={
        "inert":"footer.inert=true;return footer.inert",
        "aria":"footer.setAttribute('aria-hidden','true');return footer.getAttribute('aria-hidden')==='true'",
        "visibility":"footer.style.visibility='hidden';return getComputedStyle(footer).visibility==='hidden'",
        "opacity":"footer.style.opacity='0';return getComputedStyle(footer).opacity==='0'",
    }

    async def run():
        async with _browser(board,details,tmp_path/f"G19-footer-{gate}") as fixture:
            # The badges' inherited gate is their own row now: the worker controls row they
            # lead (the footer that held the retired column no longer contains them).
            mutation="band=>{const footer=band.querySelector('.slot-group-controls');"+mutations[gate]+";}"
            with pytest.raises(AssertionError,match="G19 scene-released badges are exposed before delayed portraits through every footer ancestor"):
                await _g19(fixture,after_scene_mutation=mutation)

    _run(run())


@pytest.mark.parametrize("reduced", (False, True))
def test_g5_rejected_actual_node_decode_becomes_named_fallback(reduced, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path / f"G5-rejected-{reduced}", reduced=reduced, mutation=FAST_ART_RECOVERY) as f:
            await f.page.evaluate("eosProbe.rejectDecode=true")
            f.release("scene", "detail", "portrait", "upgrade")
            await f.open()
            await f.terminal()
            assert await f.band().locator(".eos-art-fallback").count() > 0
            assert "Eos Worker 1" in await f.band().inner_text()
            assert not await f.band().locator('img[data-eos-managed][data-eos-outcome="decoded"]').count()
            if reduced:
                assert not (await f.trace())["animations"]

    _run(run())


@pytest.mark.parametrize("reduced", (False, True))
def test_g19_scene_timeout_releases_unknown_badges_with_frozen_field(reduced, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path / f"G19-timeout-{reduced}", reduced=reduced) as f:
            await f.open()
            await asyncio.sleep(1.65)
            assert await f.band().evaluate("b=>!getComputedStyle(b).getPropertyValue('--scene-terrain').includes('url(')")
            # The field around the timed-out scene stays frozen; only the scene's own layers may
            # still change: a scene that decodes after its soft release is applied on purpose
            # (test_live_art_continuity: the soft release preserves a late decode).
            field = """b=>Object.fromEntries([...b.style].filter(name=>!/^--scene-(terrain|worksite)$/.test(name))
              .map(name=>[name,b.style.getPropertyValue(name).trim()]))"""
            before = await f.band().evaluate(field)
            geometry = await f.band().evaluate("b=>b.getBoundingClientRect().height")
            f.release("scene")
            await asyncio.sleep(0.25)
            assert await f.band().evaluate(field) == before
            assert await f.band().evaluate("b=>b.getBoundingClientRect().height") == geometry
            # The splinter run is drawn with the plot's detail: the held-detail scaffold keeps an
            # empty, inert controls row (R-161 permanent geometry). When the detail lands after
            # the scene's timed-out release, the badges show at once, before the portraits.
            assert not await f.band().locator('.editor-splinter-affinity').count()
            f.release("detail")
            # desktop splinter run is the horizontal row, not the retired column.
            badges = f.band().locator('.editor-splinter-affinity [data-terrain-affinity="editor-row"]')
            await badges.wait_for(state="attached")
            assert await badges.is_visible()
            assert await badges.get_attribute("aria-hidden") != "true"
            assert await badges.locator('[data-affinity-state]').count() == 6
            await f.screenshot("badges-over-final-unavailable-scene")
            f.release("portrait", "upgrade")
            await f.terminal()
            assert not [a for a in (await f.trace())["animations"] if "terrain-affinity" in a["cls"]]
            _stable(await f.trace())

    _run(run())


@pytest.mark.parametrize("mode", ("slow", "error", "art-timeout"))
def test_g11_reduced_slow_error_and_art_retry(mode, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id)

    async def run():
        async with _browser(board, details, tmp_path / f"G11-{mode}", reduced=True,
                            mutation=FAST_ART_RECOVERY if mode == "art-timeout" else None) as f:
            if mode == "art-timeout":
                await _g6(f)
            elif mode == "error":
                await _g16(f)
            else:
                snapshot = await f.open()
                f.release("scene")
                await f.band().get_by_text("Loading workers…", exact=True).wait_for(timeout=2500)
                await f.band().get_by_text("Still loading workers…", exact=True).wait_for(timeout=9000)
                assert await f.band().get_by_role("button", name="Close plot", exact=False).is_visible()
                assert abs(await f.page.evaluate("scrollY") - snapshot["target"]) <= 0.5
                f.release("detail", "portrait", "upgrade")
                await f.terminal()
            assert not (await f.trace())["animations"]

    _run(run())
