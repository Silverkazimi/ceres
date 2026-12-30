"""/9835: cooling producers, fresh batch keys, and sparse balances."""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from ceres import harvest, routes_harvest
from praetoria.land_analysis import LandClient
from .vm_context import run_in_module_context
from .test_harvest_modal_actions import _source_with_mutable_modal_bindings


NOW = datetime(2026, 12, 17, 13, 44, 46, tzinfo=timezone.utc)
ROOT = Path(__file__).parents[2]


def _plot(deed, plot, token, rate, accrued, next_op):
    return {
        "deed_uid": deed,
        "facts": {"region": "PR-BRL-41", "plot": plot, "worksite_type": "Weyr Pylon" if token == "HELIO" else "Outpost"},
        "staking_facts": {"total_base_pp_after_cap": 6000},
        "worksite_facts": {"token_symbol": token, "is_active": True, "is_harvesting": True,
                           "last_action_time": "2026-12-17T12:44:46Z", "hours_since_last_op": 1,
                           "projected_amount_received": accrued, "rewards_per_hour": rate,
                           "next_op_allowed_date": next_op, "grain_req_per_hour": 0,
                           "grain_required": 0, "resource_recipe": []},
    }


def _report():
    return {"generated_at": "2026-12-17T13:44:45Z", "plots": [
        _plot("magical-deed", "041-01-081", "HELIO", 327, 146.226, "2026-12-17T14:14:57Z"),
        _plot("occupied-deed", "041-01-067", "ESSENCE", 40.698, 18.260, "2026-12-17T14:14:51Z"),
    ]}


def test_mixed_region_waiting_remains_separate_from_ore_quote(monkeypatch):
    monkeypatch.setattr(harvest, "now_utc", lambda: NOW)
    monkeypatch.setattr(routes_harvest, "_summaries", lambda *args: [{"region_uid": "PR-BRL-41", "plots": 3,
                                                                      "harvesting": 3, "cost_per_hour": {}}])
    monkeypatch.setattr(routes_harvest, "_balances", lambda *args, **kwargs: (
        {"PR-BRL-41": {"name": "Pandon Reach", "balances": {"GRAIN": 100000}}}, None))
    monkeypatch.setattr(routes_harvest, "_cached", lambda *args, **kwargs: None)
    quote = {"net_by_token": {"IRON": 100}, "gross_by_token": {"IRON": 111.111}, "cost_now": {"GRAIN": 10}}
    monkeypatch.setattr(harvest, "parse_region_quote", lambda *_: quote)
    scope = {"kind": "regions", "region_uids": ["PR-BRL-41"]}
    row = routes_harvest._region_rows("testplayer", scope, _report(), {}, False)[0][0]
    assert row["status"] == "included"
    assert row["net_by_token"] == {"IRON": 100}
    assert row["cost_now"] == {"GRAIN": 10}
    assert row["affordability"]["status"] == "covered"
    assert {e["token"]: e["next_op_at"] for e in row["waiting_entries"]} == {
        "HELIO": "2026-12-17T14:14:57Z", "ESSENCE": "2026-12-17T14:14:51Z"}
    assert {e["token"]: e["board_read_at"] for e in row["waiting_entries"]} == {
        "HELIO": "2026-12-17T13:44:45Z", "ESSENCE": "2026-12-17T13:44:45Z"}
    assert all(e["estimated_at"] == "2026-12-17T13:44:46Z" for e in row["waiting_entries"])
    assert row["waiting_net_by_token"]["HELIO"] > 0
    assert row["waiting_net_by_token"]["ESSENCE"] > 0
    quote["net_by_token"] = {}
    quote["gross_by_token"] = {}
    quote["cost_now"] = {}
    cooling = routes_harvest._region_rows("testplayer", scope, _report(), {}, False)[0][0]
    assert cooling["status"] == "nothing"
    assert len(cooling["waiting_entries"]) == 2
    monkeypatch.setattr(harvest, "now_utc", lambda: datetime(2026, 12, 17, 14, 15, tzinfo=timezone.utc))
    quote["net_by_token"] = {"IRON": 100, "HELIO": 150, "ESSENCE": 19}
    quote["gross_by_token"] = {"IRON": 111, "HELIO": 167, "ESSENCE": 21}
    eligible = routes_harvest._region_rows("testplayer", scope, _report(), {}, False)[0][0]
    assert eligible["waiting_entries"] == []
    assert eligible["net_by_token"]["HELIO"] == 150
    assert eligible["net_by_token"]["ESSENCE"] == 19


def test_sparse_nested_balances_keep_valid_region_and_reject_malformed():
    sparse = {"uid": "PR-PNW-1", "resource_balances": [{"symbol": "RESEARCH", "amount": 2.623}]}
    funded = {"uid": "PR-BRL-41", "resource_balances": [
        {"symbol": "GRAIN", "amount": 11582759.336}, {"symbol": "WOOD", "amount": 2759504.514},
        {"symbol": "STONE", "amount": 765577.155}, {"symbol": "IRON", "amount": 474553.161}]}
    parsed = harvest.parse_region_balances({"status": "success", "data": [funded]})
    assert parsed["PR-BRL-41"]["balances"]["GRAIN"] == 11582759.336
    assert harvest.affordability({"GRAIN": 36734.88}, parsed["PR-BRL-41"]["balances"])["status"] == "covered"
    empty = {"uid": "PR-BRL-42", "resource_balances": []}
    partial = harvest.parse_region_balances({"status": "success", "data": [sparse, empty]})
    assert partial["PR-PNW-1"]["balances"]["RESEARCH"] == 2.623
    assert partial["PR-PNW-1"]["balances"]["GRAIN"] is None
    assert partial["PR-BRL-42"]["balances"]["GRAIN"] is None
    for bad in ({"uid": "PR-PNW-1"},
                {"uid": "PR-PNW-1", "grain": "invalid", "resource_balances": []},
                {"uid": "PR-PNW-1", "resource_balances": [{"symbol": "GRAIN", "amount": "NaN"}]},
                {"uid": "PR-PNW-1", "resource_balances": "bad"},
                {"uid": "PR-PNW-1", "resource_balances": [{"symbol": " ", "amount": 10}]},
                {"uid": "PR-PNW-1", "resource_balances": [{"symbol": "GRAIN ", "amount": 10}]}):
        with pytest.raises(ValueError):
            harvest.parse_region_balances({"status": "success", "data": [bad, funded]})
    with pytest.raises(ValueError):
        harvest.parse_region_balances({"status": "failed", "data": [funded]})


def test_empty_nested_explicit_balances_and_other_regions_survive(monkeypatch):
    empty = {"uid": "PR-PNW-1", "resource_balances": [],
             "grain": 0, "wood": 0, "stone": 0, "iron": 0}
    funded = {"uid": "PR-BRL-41", "grain": 100, "wood": 1, "stone": 2, "iron": 3}
    payload = {"status": "success", "data": [empty, funded]}
    assert harvest.parse_region_balances(payload)["PR-PNW-1"]["balances"]["GRAIN"] == 0
    assert harvest.parse_region_balances(payload)["PR-BRL-41"]["balances"]["GRAIN"] == 100
    monkeypatch.setattr(routes_harvest, "_cached", lambda *args, **kwargs: payload)
    balances, issue = routes_harvest._balances("player")
    assert issue is None and balances["PR-BRL-41"]["balances"]["GRAIN"] == 100
    payload["data"][0] = {"uid": "PR-PNW-1", "resource_balances": []}
    balances, issue = routes_harvest._balances("player")
    assert issue is None
    assert balances["PR-BRL-41"]["balances"]["GRAIN"] == 100
    assert balances["PR-PNW-1"]["balances"]["GRAIN"] is None

    # The harvest read must see the upstream shape before LandClient inserts
    # zero defaults into every omitted nested symbol.
    seen = []
    client = SimpleNamespace(transport=SimpleNamespace(get_json=lambda url: (seen.append(url), SimpleNamespace(data=payload))[1]))
    assert routes_harvest._raw_region_balances(client, "player").data is payload
    assert seen[0].endswith("/land/liquidity/region/player")
    sparse_payload = {"status": "success", "data": [{"uid": "PR-PNW-1", "resource_balances":
                      [{"symbol": "RESEARCH", "amount": 2.623}]}]}
    adapter = LandClient(transport=SimpleNamespace(get_json=lambda url: SimpleNamespace(data=deepcopy(sparse_payload))))
    assert adapter.regional_balances("player").data["data"][0]["grain"] == 0
    raw = routes_harvest._raw_region_balances(adapter, "player").data
    assert "grain" not in raw["data"][0]
    assert harvest.parse_region_balances(raw)["PR-PNW-1"]["balances"]["GRAIN"] is None


def test_duplicate_region_balance_is_unknown_in_either_row_order(monkeypatch):
    affected = "PR-BRL-41"
    independent = "PR-BRL-42"
    good = {"uid": affected, "grain": 100, "wood": 0, "stone": 0, "iron": 0}
    malformed = {"uid": affected, "resource_balances": [{"symbol": "GRAIN", "amount": "NaN"}]}
    other = {"uid": independent, "grain": 100, "wood": 0, "stone": 0, "iron": 0}
    payload = {"status": "success", "data": []}
    monkeypatch.setattr(harvest, "now_utc", lambda: NOW)
    monkeypatch.setattr(routes_harvest, "_snapshot", lambda *args: (_report(), None))
    monkeypatch.setattr(routes_harvest, "_summaries", lambda *args: [
        {"region_uid": uid, "plots": 1, "harvesting": 1, "cost_per_hour": {}}
        for uid in (affected, independent)])
    monkeypatch.setattr(routes_harvest, "_cached", lambda key, *args, **kwargs:
                        payload if key[0] == "bal" else None)
    monkeypatch.setattr(harvest, "parse_region_quote", lambda *_: {
        "net_by_token": {"ESSENCE": 1}, "gross_by_token": {"ESSENCE": 1.1},
        "cost_now": {"GRAIN": 10}})
    monkeypatch.setattr(routes_harvest, "_signing_allowed", lambda *args: True)
    monkeypatch.setattr(routes_harvest, "_aura_lab_preview", lambda *args: None)

    for duplicate in (malformed, {**good, "grain": 1}):
        for rows in ([good, duplicate, other], [duplicate, good, other]):
            payload["data"] = rows
            with pytest.raises(ValueError):
                harvest.parse_region_balances(payload)
            balances, issue = routes_harvest._balances("testplayer")
            assert "regional balance row" in issue
            assert affected not in balances
            assert balances[independent]["balances"]["GRAIN"] == 100

            blocked = routes_harvest._build_preview(
                None, "testplayer", {"kind": "regions", "region_uids": [affected]}, False)
            assert blocked["regions"][0]["status"] == "unknown"
            assert blocked["blocked"] and blocked["chunks"] == []

            usable = routes_harvest._build_preview(
                None, "testplayer", {"kind": "regions", "region_uids": [independent]}, False)
            assert usable["regions"][0]["status"] == "included"
            assert not usable["blocked"] and usable["chunks"]


def test_batch_preview_keeps_loading_keys_and_adds_fresh_resources_regions_and_waiting():
    body = r"""
M.mode = 'batch'; M.scopeKind = 'all'; M.selectedRegions = new Set(); M.costsOpen = new Set();
M.regionLayout = {resources: ['IRON', 'GRAIN'], rows: [
  {region_uid:'PR-BRL-41',region_number:'041',plots:3,resources:['IRON','GRAIN']},
  {region_uid:'PR-BRL-42',region_number:'042',plots:1,resources:[]},
  {region_uid:'PR-BRL-44',region_number:'044',plots:1,resources:[]}
]};
M.preview = null;
const loading = batchBodyHtml();
if (!loading.includes('data-resource="IRON"') || !loading.includes('data-resource="GRAIN"')) throw Error('loading keys lost');
const future = new Date(Date.now() + 1800000).toISOString();
M.preview = {regions:[
 {region_uid:'PR-BRL-41',region_number:'041',status:'included',net_by_token:{IRON:100,HELIO:8,ESSENCE:3},cost_now:{GRAIN:10}},
 {region_uid:'PR-BRL-42',region_number:'042',status:'nothing',net_by_token:{},cost_now:{},next_op_at:future,
  waiting_entries:[{plot:'042-01-001',token:'HELIO',net:2,next_op_at:future,captured_at:new Date().toISOString()}]},
 {region_uid:'PR-BRL-43',region_number:'043',status:'included',net_by_token:{WOOD:4},cost_now:{}},
 {region_uid:'PR-BRL-44',region_number:'044',status:'included',net_by_token:{AURA:5},cost_now:{}}
], issues:[]};
const loaded = batchBodyHtml();
const total = loaded.slice(loaded.indexOf('<section class="hm-batch-total"'), loaded.indexOf('</section>', loaded.indexOf('<section class="hm-batch-total"')));
const region = (html, uid) => {
  const marker = new RegExp(`<div class="hm-batch-region(?: is-picking)?" data-region="${uid}">`);
  const hit = marker.exec(html);
  if (!hit) throw Error('missing region ' + uid);
  const rest = html.slice(hit.index + hit[0].length);
  const next = rest.search(/<div class="hm-batch-region(?: is-picking)?" data-region=/);
  return next < 0 ? rest : rest.slice(0, next);
};
for (const key of ['IRON','GRAIN','HELIO','ESSENCE','WOOD','AURA']) if (!loaded.includes(`data-resource="${key}"`)) throw Error('lost key ' + key);
for (const key of ['HELIO','ESSENCE']) if (!total.includes(`data-resource="${key}"`)) throw Error('missing total ' + key);
if (!total.includes('>+8</span>') || !total.includes('>+3</span>') || !total.includes('>+4</span>')) throw Error('fresh amounts missing from total');
if (!loaded.includes('Included: 041, 043, 044 · Cooling down: 042') || loaded.includes('hm-region-breakdown')
    || loaded.includes('hm-batch-region-line')) throw Error('All regions must show summary only');
if (!total.includes('>+5</span>')) throw Error('zero PP retained claimable output hidden');
M.scopeKind = 'regions';
const regionSelection = batchBodyHtml();
if (!regionSelection.includes('Select the regions you want to harvest.') || regionSelection.includes('hm-batch-total')) throw Error('regions should only show their selection list');
M.selectedRegions = new Set(['PR-BRL-41']);
const regional = batchBodyHtml();
const region41 = region(regional, 'PR-BRL-41');
for (const [symbol, amount] of [['HELIO','+8'],['ESSENCE','+3']])
  if (!region41.includes(`class="hm-batch-badge is-net" data-resource="${symbol}"`) || !region41.includes(amount)) throw Error('fresh regional badge missing ' + symbol);
if (!region(regional, 'PR-BRL-42').includes('Cooldown')) throw Error('missing region cooldown');
if (regional.includes('Estimated accrued as of') || regional.includes('042-01-001')) throw Error('plot-level details leaked into Regions');
if (total.includes('>+2</span>')) throw Error('waiting amount added to claimable total');
M.preview.regions[0].net_by_token = {IRON:100};
M.preview.regions[0].waiting_entries = [
 {plot:'041-01-081',token:'HELIO',net:8,next_op_at:future,captured_at:new Date().toISOString()},
 {plot:'041-01-067',token:'ESSENCE',net:3,next_op_at:future,captured_at:new Date().toISOString()}];
M.preview.regions[0].waiting_entries[1].next_op_at = new Date(Date.parse(future) + 6000).toISOString();
const mixed = batchBodyHtml();
if (mixed.includes('041-01-081') || mixed.includes('041-01-067')) throw Error('waiting plots appeared beside ready amounts');
M.scopeKind = 'all';
const mixedTotal = batchBodyHtml();
if (mixedTotal.includes('>+8</span>') || mixedTotal.includes('>+3</span>')) throw Error('cooldown inflated claimable total');
M.scopeKind = 'regions';
const mixedPreview = M.preview;
M.regionLayout = {resources:['IRON','GRAIN','HELIO','ESSENCE'], rows:[
 {region_uid:'PR-BRL-41',region_number:'041',plots:3,resources:['IRON','GRAIN','HELIO','ESSENCE']} ]};
M.preview = null;
const specialLoading = batchBodyHtml();
if (!specialLoading.includes('data-resource="HELIO"') || !specialLoading.includes('data-resource="ESSENCE"')) throw Error('loading special keys missing');
M.preview = {regions:[mixedPreview.regions[0]], issues:[]};
const specialLoaded = batchBodyHtml();
if (!region(specialLoaded, 'PR-BRL-41').includes('>+100</span>')) throw Error('missing ready production');
"""
    source = _source_with_mutable_modal_bindings()
    run_in_module_context(body, entry=ROOT / "ceres/static/harvest-modal.js", source=source)


def test_nonpositive_net_and_region_cost_disclosure():
    run_in_module_context(r"""
M.open = true; M.mode = 'batch'; M.scopeKind = 'all'; M.selectedRegions = new Set(['PR-BRL-41']);
M.regionLayout = {resources:['GRAIN'],rows:[{region_uid:'PR-BRL-41',region_number:'041',plots:1,resources:['GRAIN']}]};
M.costsOpen = new Set(['total', 'PR-BRL-41']);
for (const cost of [0, 10, 15]) for (const scope of ['all', 'regions']) {
  M.scopeKind = scope;
  M.preview = {regions:[{region_uid:'PR-BRL-41',region_number:'041',status:'included',net_by_token:{GRAIN:10},cost_now:{GRAIN:cost}}],issues:[]};
  const html = batchBodyHtml();
  const region = scope === 'all' ? html : html.slice(html.indexOf('<div class="hm-batch-region is-picking'));
  if (!cost) {
    if (region.includes('data-hm="show-costs"')) throw Error('zero cost should have no disclosure');
    continue;
  }
  if (!region.includes('aria-expanded="true"')) throw Error('cost toggle collapsed');
  const expected = [['cost',`−${cost}`],['net',cost === 10 ? '+0' : '−5'],['received','+10']];
  for (const [kind, value] of expected) {
    if (!region.includes(`class="hm-batch-badge is-${kind}`) || !region.includes(`>${value}</span>`)) throw Error(`missing ${kind} ${value}`);
  }
  for (const label of ['After tax', 'Harvest costs', 'Net after costs'])
    if (!region.includes(`>${label}</span>`)) throw Error('missing row label ' + label);
  if (scope === 'regions' && (!region.includes('Hide costs</button>') || region.includes('hm-batch-row-toggle')))
    throw Error('region should use the named disclosure');
}
M.scopeKind = 'all';
M.costsOpen = new Set(['total', 'PR-BRL-41']);
M.preview.regions[0].net_by_token = {};
const alreadyVisible = batchBodyHtml();
if (!alreadyVisible.includes('data-hm="show-costs"') || !alreadyVisible.includes('>−15</span>')) {
  throw Error('a cost-only input must be visible in the disclosure and net');
}
""", entry=ROOT / "ceres/static/harvest-modal.js", source=_source_with_mutable_modal_bindings())
    run_in_module_context(
        "if (!batchBadgeHtml('TIN', {min:8,max:10}, 'net').includes('+8.00 to +10.00')) throw Error('ore ranges must say to');",
        entry=ROOT / "ceres/static/harvest-ledger.js",
    )


def test_server_clock_refresh_coalesces_retries_and_stops_outside_preview():
    run_in_module_context(r"""
(async () => {
const server = Date.parse('2026-12-17T13:44:46Z');
let client = server + 120000, serial = 0, calls = 0;
Date.now = () => client;
const timers = new Map();
setTimeout = (fn, delay) => {const id = ++serial; timers.set(id,{fn,delay}); return id;};
clearTimeout = id => timers.delete(id);
const only = () => {if (timers.size !== 1) throw Error('expected one timer: ' + timers.size); return [...timers.entries()][0];};
const fire = async (delta) => {const [id, timer] = only(); timers.delete(id); client += delta; timer.fn(); await Promise.resolve();};
const first = new Date(server + 1000).toISOString(), second = new Date(server + 2000).toISOString();
const stale = {regions:[{waiting_entries:[{next_op_at:first},{next_op_at:second}]}]};
Object.assign(M,{open:true,mode:'batch',loading:false,run:null,reviewing:null,routing:null,v2:null,
  harvestPreparing:false,preview:stale,waitingRefreshNextAt:0});
noteServerNow(new Date(server).toISOString());
render = () => scheduleWaitingRefresh();
loadPreview = async () => {calls++; if (calls === 2) M.preview = {regions:[]}; scheduleWaitingRefresh();};
scheduleWaitingRefresh();
if (only()[1].delay !== 1000) throw Error('browser clock caused early expiry');
await fire(500);
if (calls || only()[1].delay !== 500) throw Error('early timer consumed expiry');
await fire(500);
if (calls !== 1 || only()[1].delay !== 15000) throw Error('clustered expiries burst');
await fire(15000);
if (calls !== 2 || timers.size) throw Error('stale expiry did not retry cleanly');
// A slow browser clock must also follow the server's deadline.
const laterServer = server + 100000;
client = laterServer - 120000;
noteServerNow(new Date(laterServer).toISOString());
M.waitingRefreshNextAt = 0;
M.preview = {regions:[{waiting_entries:[{next_op_at:new Date(laterServer + 5000).toISOString()}]}]};
scheduleWaitingRefresh();
if (only()[1].delay !== 5000) throw Error('slow browser clock delayed expiry');
M.preview = stale;
for (const change of [{run:{phase:'success',busy:false}},{reviewing:{}},{routing:{}},{v2:{}},{harvestPreparing:true}]) {
  Object.assign(M,change); scheduleWaitingRefresh();
  if (timers.size) throw Error('refresh scheduled outside active preview');
  for (const key of Object.keys(change)) M[key] = key === 'harvestPreparing' ? false : null;
}
M.waitingRefreshNextAt = 0; scheduleWaitingRefresh();
if (!timers.size) throw Error('reopened preview lost expiry');
await closeHarvestModal();
if (timers.size || M.open) throw Error('close left expiry timer active');
})().then(() => process.exit(0), error => {console.error(error);process.exit(1);});
""", entry=ROOT / "ceres/static/harvest-modal.js", source=_source_with_mutable_modal_bindings())


def test_failed_expiry_refresh_keeps_preview_and_schedules_bounded_retry():
    run_in_module_context(r"""
(async () => {
const server = Date.parse('2026-12-17T13:44:46Z');
Date.now = () => server;
const timers = new Map(); let serial = 0;
setTimeout = (fn,delay) => {const id=++serial;timers.set(id,{fn,delay});return id;};
clearTimeout = id => timers.delete(id);
const preview = {regions:[{waiting_entries:[{next_op_at:new Date(server-1000).toISOString()}]}],chunks:[]};
Object.assign(M,{open:true,mode:'batch',player:'testplayer',preview,loading:false,run:null,reviewing:null,
  routing:null,v2:null,harvestPreparing:false,waitingRefreshNextAt:server+15000});
noteServerNow(new Date(server).toISOString());
render = () => scheduleWaitingRefresh();
fetch = async () => {throw Error('offline');};
await loadPreview(true);
if (M.preview !== preview || !M.error?.includes('offline')) throw Error('failed refresh lost stale preview');
if (timers.size !== 1 || [...timers.values()][0].delay !== 15000) throw Error('failed refresh not bounded');
})().then(() => process.exit(0), error => {console.error(error);process.exit(1);});
""", entry=ROOT / "ceres/static/harvest-modal.js", source=_source_with_mutable_modal_bindings())


def test_waiting_grain_never_funds_or_creates_signable_chunks(monkeypatch):
    report = _report()
    report["plots"] = [_plot("grain-deed", "041-01-050", "GRAIN", 1000000, 1000000,
                             "2026-12-17T14:14:57Z")]
    monkeypatch.setattr(harvest, "now_utc", lambda: NOW)
    monkeypatch.setattr(routes_harvest, "_snapshot", lambda *args: (report, None))
    monkeypatch.setattr(routes_harvest, "_summaries", lambda *args: [
        {"region_uid": "PR-BRL-41", "plots": 1, "harvesting": 1, "cost_per_hour": {}}])
    monkeypatch.setattr(routes_harvest, "_balances", lambda *args, **kwargs: (
        {"PR-BRL-41": {"name": "Synthetic", "balances": {"GRAIN": 0}}}, None))
    monkeypatch.setattr(routes_harvest, "_cached", lambda *args, **kwargs: None)
    monkeypatch.setattr(routes_harvest, "_signing_allowed", lambda *args: False)
    monkeypatch.setattr(routes_harvest, "_aura_lab_preview", lambda *args: None)
    quote = {"net_by_token": {"ESSENCE": 1}, "gross_by_token": {"ESSENCE": 1.1},
             "cost_now": {"GRAIN": 10}}
    monkeypatch.setattr(harvest, "parse_region_quote", lambda *_: quote)
    scope = {"kind": "regions", "region_uids": ["PR-BRL-41"]}
    preview = routes_harvest._build_preview(None, "testplayer", scope, False)
    row = preview["regions"][0]
    assert row["waiting_net_by_token"]["GRAIN"] > 1000
    assert row["affordability"]["status"] == "short"
    assert row["affordability"]["rows"][0]["credit"] == 0
    assert preview["blocked"] and preview["chunks"] == []
    quote.update(net_by_token={}, gross_by_token={}, cost_now={})
    empty = routes_harvest._build_preview(None, "testplayer", scope, False)
    assert empty["regions"][0]["waiting_net_by_token"]["GRAIN"] > 1000
    assert empty["regions"][0]["status"] == "nothing"
    assert empty["op_count"] == 0 and empty["blocked"] and empty["chunks"] == []
