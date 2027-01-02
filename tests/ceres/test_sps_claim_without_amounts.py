"""The game shows the claimable SPS only with its own login. The claim works without it: one approval, the amount afterwards (maintainer, 29 Dec 2026)."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ceres import claim_history, routes_wallet
from ceres.app import create_app
from ceres.config import CeresConfig
from praetoria.errors import UpstreamError

from .vm_context import STATIC, read_entry_source, run_in_module_context

NOW = datetime.now(timezone.utc).replace(microsecond=0, tzinfo=None)
SETTINGS = {"active_auth_ops": ["claim_staking_rewards"], "reward_pools": {"claim_limit": 1, "claim_limit_time": 82_800_000}}
A, B = "a" * 40, "b" * 40


def row(index, hours, tx, op="sm_claim_rewards", player="player0008"):
    return [index, {"timestamp": (NOW - timedelta(hours=hours)).isoformat(), "trx_id": tx,
                    "op": ["custom_json", {"id": op, "required_posting_auths": [player], "required_auths": [], "json": "{}"}]}]


@pytest.fixture(autouse=True)
def _clock_of_the_rows(monkeypatch):
    """`NOW` is read when the file loads. In a long run the "claim of the last minutes" would be older than 10 minutes by its turn."""
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.replace(tzinfo=timezone.utc).astimezone(tz) if tz else NOW

    monkeypatch.setattr(claim_history, "datetime", Clock)


OLD = row(5, 100, "c" * 40, "sm_land_operation")
SINCE = NOW.replace(tzinfo=timezone.utc) - timedelta(hours=23)


@pytest.mark.parametrize("rows,verdicts,hours", [
    ([OLD, row(6, 2, A)], {A: True}, 2),
    ([OLD, row(6, 5, A), row(7, 2, B)], {A: True, B: False}, 5),          # a refused claim does not start the waiting time
    ([OLD, row(6, 30, A)], {A: True}, None),                             # older than the waiting time
    ([OLD, row(6, 2, A, "sm_claim_work_orders")], {}, None),
    ([OLD, row(6, 2, A, player="somebody")], {}, None),
])
def test_last_claim(rows, verdicts, hours):
    found = claim_history.last_claim("player0008", SINCE, lambda tx: {"success": verdicts[tx]}, rows=rows)
    assert found == (None if hours is None else NOW.replace(tzinfo=timezone.utc) - timedelta(hours=hours))


@pytest.mark.parametrize("rows,answer", [([], None), ([row(900, 3, "d" * 40, "sm_x")], None), ([OLD, row(6, 1, A)], None), ([[1, {}]], None)])
def test_unknown_is_said_not_guessed(rows, answer):
    with pytest.raises(claim_history.Unknown):
        claim_history.last_claim("player0008", SINCE, lambda tx: answer, rows=rows)


def test_a_claim_of_the_last_minutes_without_an_answer_is_open():
    with pytest.raises(claim_history.StillOpen):
        claim_history.last_claim("player0008", SINCE, lambda tx: None, rows=[OLD, row(6, 0.05, A)])


def test_a_refusal_inside_the_result_starts_no_waiting_time():
    inside = {"success": True, "result": '{"success": false, "error": "too early"}'}
    assert claim_history.last_claim("player0008", SINCE, lambda tx: inside, rows=[OLD, row(6, 2, A)]) is None


def test_the_history_request_asks_only_for_custom_json_and_refuses_an_error_answer(monkeypatch):
    sent = []

    class Connection:
        answer = b'{"result": [[5, {"timestamp": "x"}]]}'

        def __init__(self, *args, **kwargs):
            pass

        def request(self, method, path, body=None, headers=None):
            sent.append(body)

        def getresponse(self):
            return SimpleNamespace(status=200, read=lambda *a: Connection.answer, getheader=lambda *a: None)

        def close(self):
            pass

    monkeypatch.setattr(claim_history, "HTTPSConnection", Connection)
    assert claim_history.read_rows("player0008") == [[5, {"timestamp": "x"}]]
    assert str(1 << 18) in str(sent[0]) and "player0008" in str(sent[0])
    Connection.answer = b'{"error": {"message": "down"}}'
    with pytest.raises(Exception):
        claim_history.read_rows("player0008")


def client(monkeypatch, tmp_path, *, verdict={"success": True}, settings=SETTINGS, error="HTTP 401 from Splinterlands API at /players/unclaimed_balances", rows=(OLD,)):
    class Game:
        def __init__(self, *args, **kwargs):
            pass

        def get_json(self, url, *, settled=False):
            if "/settings" in url:
                return SimpleNamespace(data=settings)
            if "/transactions/lookup" in url:
                assert settled, "a display read must not empty the short read cache of every player"
                return SimpleNamespace(data={"trx_info": verdict} if verdict else {"error": "Transaction not found"})
            raise UpstreamError(error)

    monkeypatch.setenv("CERES_CLIENT_LIMITS", "off")
    monkeypatch.setattr(routes_wallet, "FixedGetTransport", Game)

    def read(player):
        if rows is None:
            raise claim_history.Unknown("history")
        return list(rows)

    monkeypatch.setattr(claim_history, "read_rows", read)
    return TestClient(create_app(CeresConfig(root=tmp_path, player="player0008", card_art_cache_enabled=False)))


@pytest.mark.parametrize("rows", [(OLD,), None])   # None: Hive does not answer; the game then decides
def test_claim_is_offered_without_amounts(monkeypatch, tmp_path, rows):
    with client(monkeypatch, tmp_path, rows=rows) as web:
        seen = web.get("/api/wallet/rewards").json()
        assert seen["total"] is None and seen["rows"] == [] and seen["next_claim_at"] is None
        preview = web.post("/api/wallet/claim/preview", json={})
    assert preview.status_code == 200 and preview.json()["total"] is None
    name, body = preview.json()["operations"][0]
    assert name == "custom_json" and body["id"] == "sm_claim_rewards" and body["required_posting_auths"] == ["player0008"] and body["required_auths"] == []


def test_waiting_time_is_told_before_signing(monkeypatch, tmp_path):
    with client(monkeypatch, tmp_path, rows=(OLD, row(6, 2, A))) as web:
        assert web.get("/api/wallet/rewards").json()["next_claim_at"].startswith((NOW + timedelta(hours=21)).isoformat())
        preview = web.post("/api/wallet/claim/preview", json={})
    assert preview.status_code == 409 and "next claim" in preview.json()["detail"]


def test_a_claim_still_being_checked_is_not_signed_again(monkeypatch, tmp_path):
    with client(monkeypatch, tmp_path, rows=(OLD, row(6, 0.05, A)), verdict=None) as web:
        assert web.get("/api/wallet/rewards").json()["next_claim_at"] is None
        preview = web.post("/api/wallet/claim/preview", json={})
    assert preview.status_code == 409 and "still being checked" in preview.json()["detail"]


def test_a_slow_history_only_costs_the_timer(monkeypatch, tmp_path):
    import threading
    release = threading.Event()
    with client(monkeypatch, tmp_path) as web:
        monkeypatch.setattr(claim_history, "BUDGET_SECONDS", -1.8)
        monkeypatch.setattr(claim_history, "read_rows", lambda player: release.wait(20) and [])
        try:
            seen = web.get("/api/wallet/rewards")
        finally:
            release.set()
    assert seen.status_code == 200 and seen.json()["total"] is None and seen.json()["next_claim_at"] is None


@pytest.mark.parametrize("pools", [[], "x", None, {"claim_limit": 1, "claim_limit_time": "x"}])
def test_an_unreadable_rule_only_costs_the_timer(monkeypatch, tmp_path, pools):
    with client(monkeypatch, tmp_path, settings={**SETTINGS, "reward_pools": pools}) as web:
        seen = web.get("/api/wallet/rewards")
    assert seen.status_code == 200 and seen.json()["next_claim_at"] is None


def test_an_outage_is_not_taken_for_hidden_amounts(monkeypatch, tmp_path):
    with client(monkeypatch, tmp_path, error="HTTP 403 from Splinterlands API at /players/unclaimed_balances") as web:
        assert web.get("/api/wallet/rewards").status_code == 502
        assert web.post("/api/wallet/claim/preview", json={}).status_code == 502


def test_the_card_signs_with_one_button_and_holds_it_while_waiting():
    body = """
const base = {player:'player0008',busy:false,signing:false,claim:{busy:false,review:null,pending:null}};
const open = claimHtml({...base,rewards:{total:null,rows:[],next_claim_at:null}});
if (!open.includes('claim:sign') || open.includes('claim:review')) throw Error(open);
const wait = claimHtml({...base,rewards:{total:null,rows:[],next_claim_at:new Date(Date.now()+3600e3).toISOString()}});
if (wait.includes('claim:sign') || !/claim:review"[^>]* disabled/.test(wait)) throw Error(wait);
const known = claimHtml({...base,rewards:{total:'5',rows:[],next_claim_at:null}});
if (!known.includes('claim:review') || known.includes('claim:sign')) throw Error(known);
const none = claimHtml({...base,rewards:null});
if (!/claim:review"[^>]* disabled/.test(none)) throw Error(none);
console.log('ONE_BUTTON_OK');
"""
    result = run_in_module_context(body, entry=STATIC / "wallet-claim.js")
    assert "ONE_BUTTON_OK" in result.stdout, result.stdout + result.stderr


GATE = """
const ops = who => [['custom_json', {id:'sm_claim_rewards', required_posting_auths:[who], required_auths:[], json:'{}'}]];
const wait = () => new Promise(done => setImmediate(done));
const asked = globalThis.__asked, previews = globalThis.__previews;
const answer = (i, total, who) => previews[i]({ok:true, json:async () => ({player:who, total, rows:[], nonce:'n'+i, operations:ops(who), signing_enabled:true})});
const make = (player, total) => ({player, generation:0, error:'', signing:false, busy:false, wallet:{}, rewards:{total, rows:[], next_claim_at:null},
  claim:{busy:false, review:null, pending:null, checking:false}});
const act = (D, name) => claimAction(D, name, () => {}, () => D.player, async () => {});
const reopen = (D, player) => { D.generation += 2; D.player = player; D.claim = {busy:false, review:null, pending:null, checking:false}; };
"""
CASES = {
    "double_click": """const D = make('alice', null); act(D,'sign'); act(D,'sign'); await wait(); answer(0,null,'alice'); await wait(); await wait();
      if (previews.length !== 1 || asked.length !== 1) throw Error(previews.length + '/' + asked.length);""",
    "reopened": """const D = make('alice', null); act(D,'sign'); await wait(); reopen(D,'alice'); act(D,'sign'); await wait();
      answer(0,null,'alice'); await wait(); await wait(); if (asked.length) throw Error('the closed click reached the wallet');
      if (!D.claim.busy) throw Error('the old click freed the new one');
      answer(1,null,'alice'); await wait(); await wait(); if (asked.length !== 1) throw Error(asked.length);""",
    "reloaded": """const D = make('alice', null); let html = ''; const draw = () => { html = claimHtml(D); };
      claimAction(D, 'sign', draw, () => D.player, async () => {}); await wait(); D.generation += 1; draw();
      if (!/claim:sign"[^>]* disabled/.test(html)) throw Error('busy while prepared');
      answer(0,null,'alice'); await wait(); await wait();
      if (asked.length || D.claim.busy || /claim:sign"[^>]* disabled/.test(html)) throw Error(html);""",
    "only_closed": """const D = make('alice', null); act(D,'sign'); await wait(); D.generation += 1; answer(0,null,'alice'); await wait(); await wait();
      if (asked.length || D.claim.pending) throw Error('asked after closing');""",
    "switched": """const D = make('alice', null); act(D,'sign'); await wait(); reopen(D,'bob'); answer(0,null,'alice'); await wait(); await wait();
      if (asked.length || D.claim.pending || D.error) throw Error(JSON.stringify([asked, D.claim, D.error]));""",
    "wrong_owner": """const D = make('bob', null); act(D,'sign'); await wait(); answer(0,null,'alice'); await wait(); await wait();
      if (asked.length || !/Player changed/.test(D.error)) throw Error(D.error);""",
    "hidden_before_review": """const D = make('alice', '5'); act(D,'review'); await wait(); answer(0,null,'alice'); await wait();
      if (D.claim.review || D.rewards.total !== null || !claimHtml(D).includes('claim:sign') || !/no longer shows/.test(D.error)) throw Error(claimHtml(D));""",
    "hidden_during_review": """const D = make('alice', '5'); D.claim.review = {total:'5', rows:[]}; act(D,'sign'); await wait(); answer(0,null,'alice'); await wait(); await wait();
      if (asked.length || D.claim.review || !/no longer shows/.test(D.error)) throw Error(D.error);""",
    "shown_again": """const D = make('alice', null); act(D,'sign'); await wait(); answer(0,'5','alice'); await wait(); await wait();
      if (asked.length || D.claim.review?.total !== '5') throw Error('must be reviewed first');""",
    "refused_in_wallet": """const D = make('alice', null); act(D,'sign'); await wait(); globalThis.__refuse = true; answer(0,null,'alice'); await wait(); await wait(); await wait();
      if (asked.length !== 1 || D.claim.pending || D.claim.review || D.signing || !claimHtml(D).includes('claim:sign')) throw Error(JSON.stringify(D.claim));""",
}


@pytest.mark.parametrize("name", CASES)
def test_one_click_is_at_most_one_wallet_request(name):
    source = read_entry_source(STATIC / "wallet-claim.js")
    login = "if (!walletReady(D.player)) throw new Error('Log in before signing.')"
    call = "await requestBroadcastThroughGate(D.player, fresh.operations,"
    assert source.count(call) == 1 and source.count(login) == 1
    source = source.replace(call, "await globalThis.__gate(D.player, fresh.operations,").replace(login, "").replace("const ready = walletReady(D.player), off", "const ready = true, off")
    context = """
context.__asked = []; context.__previews = []; context.setImmediate = setImmediate;
context.__gate = (player, operations) => { context.__asked.push([player, operations]);
  return context.__refuse ? Promise.reject(Object.assign(new Error('Refused'), {broadcasted:false})) : new Promise(() => {}); };
context.fetch = () => new Promise(done => context.__previews.push(done)); context.window.fetch = context.fetch;
"""
    body = GATE + "(async () => {" + CASES[name] + "})().then(() => { console.log('CASE_OK'); process.exit(0); }, e => { console.error(e); process.exit(1); });"
    result = run_in_module_context(body, entry=STATIC / "wallet-claim.js", source=source, extra_context_js=context)
    assert "CASE_OK" in result.stdout, result.stdout + result.stderr


def test_the_button_is_off_when_the_server_does_not_sign():
    body = """
const D = {player:'player0008',busy:false,signing:false,claim:{busy:false,review:null,pending:null},rewards:{total:null,rows:[],next_claim_at:null,signing_enabled:false}};
if (!claimHtml(D).includes('Signing is disabled on this server.')) throw Error(claimHtml(D));
console.log('OFF_OK');
"""
    assert "OFF_OK" in run_in_module_context(body, entry=STATIC / "wallet-claim.js").stdout
