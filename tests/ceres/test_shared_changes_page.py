"""The page around the shared staged changes (library/plans/online-profile-2026-12-28.md): who may stage, what a click does after the login, how records
from before the move get to the production server, and that no signing place forgets to say which staged changes it signs. Simulated wallet, nothing reaches a chain."""
import json
import re
from pathlib import Path

from tests.ceres.test_single_login_ui import run as login_run
from tests.ceres.vm_context import run_in_module_context

STATIC = Path(__file__).resolve().parents[2] / "ceres" / "static"
TX = "ab" * 20

# Every place that opens a wallet, and why it signs staged changes or never does. A new place must be added here on purpose.
SIGNS = {
    ("broadcast-gate.js", "requestSignatureThroughGate"): "the gate itself: hands the caller's metadata on",
    ("card-checkout.js", "requestBroadcastThroughGate"): "buys cards; a purchase is never staged",
    ("combine-chain-sign.js", "beginSharedOperation"): "staged",
    ("combine-dialog.js", "beginSharedOperation"): "combines the picked cards at once",
    ("construction-review.js", "requestSignatureThroughGate"): "finishes a running construction",
    ("harvest-modal.js", "requestSignatureThroughGate"): "harvests and work order claims are never staged",
    ("harvest-routing.js", "requestSignatureThroughGate"): "routings have their own begin",
    ("operations.js", "requestBroadcastThroughGate"): "beginSharedOperation: hands `staged` on",
    ("operations.js", "requestSignatureThroughGate"): "staged",
    ("order-batch.js", "requestBroadcastThroughGate"): "signs a split or repeated orders, reviewed on their own screen, at once",
    ("order-screen.js", "requestBroadcastThroughGate"): "signs an order written on its own screen at once",
    ("plot-lock.js", "requestSignatureThroughGate"): "staged",
    ("regional-dec.js", "requestBroadcastThroughGate"): "moves DEC at once",
    ("rent-bulk.js", "requestBroadcastThroughGate"): "changes the rental settings of many buildings at once",
    ("rent-settings.js", "requestBroadcastThroughGate"): "changes a rental setting at once",
    ("wallet-claim.js", "requestBroadcastThroughGate"): "claims rewards at once",
    ("wallet-lp.js", "requestBroadcastThroughGate"): "staged",
    ("worksite.js", "requestSignatureThroughGate"): "staged",
    ("worksite.js", "requestBroadcastThroughGate"): "staged",
}


def test_every_place_that_opens_a_wallet_says_whether_it_signs_staged_changes():
    found, call = {}, re.compile(r"(?<!function )\b(requestSignatureThroughGate|requestBroadcastThroughGate|beginSharedOperation)\(")
    for path in sorted(STATIC.glob("*.js")):
        source = path.read_text(encoding="utf-8")
        for match in call.finditer(source):
            found.setdefault((path.name, match[1]), []).append(source[match.start():match.start() + 900])
    assert set(found) == set(SIGNS), "a wallet place is new or gone: " + str(set(found) ^ set(SIGNS))
    for place, reason in SIGNS.items():
        if reason == "staged":
            assert any("staged" in text or "signingReview" in text or "stagedInReview" in text for text in found[place]), place


def test_the_click_that_opened_the_login_is_carried_out_once_after_it():
    """The click that opens the login box is tested in a browser (test_shared_changes_browser.py); here: when it is repeated."""
    login_run(r"""
CURRENT_PLAYER = 'alice'; BOARD = { player: 'alice', plots: [] };
let staged = 0;
const button = { tagName: 'BUTTON', dataset: { stage: 'x' }, textContent: 'Stage', isConnected: true, getAttribute: () => '', click() { if (mayStage()) staged += 1; } };
waiting = { element: button, what: describe(button), at: Date.now(), player: 'alice', until: Date.now() + 60000 };
announceChanges(); await wait();
check(staged === 0 && waiting, 'still logged out');
setLogin({ account: 'alice', wallet: 'keychain' });
Object.assign(changesStore, { account: 'alice', loaded: false }); announceChanges(); await wait();
check(staged === 0, 'the saved changes are not loaded yet');
adoptChanges({ changes: [], signing: [] }, '"g:1:1"', changesStore.account); announceChanges(); await wait();
check(staged === 1, 'the click was carried out: ' + staged);
announceChanges(); await wait();
check(staged === 1, 'and only once: ' + staged);
waiting = { element: button, what: describe(button), at: Date.now(), player: 'bob', until: Date.now() + 60000 };
announceChanges(); await wait();
check(staged === 1 && !waiting, 'never on another board');
""", entry="staging-login.js", context="context.__realAtlas = true;")


def test_nothing_is_staged_on_another_players_board_or_while_atlas_is_away():
    login_run(r"""
const said = []; stageToast = text => said.push(text);
CURRENT_PLAYER = 'bob'; BOARD = { player: 'bob', plots: [] };
setLogin({ account: 'alice', wallet: 'keychain' }); Object.assign(changesStore, { account: 'alice', loaded: true });
check(!mayStage() && said.at(-1).includes('Log in as bob'), said.join());
CURRENT_PLAYER = 'alice'; BOARD.player = 'alice';
check(mayStage(), 'alice may');
changesStore.away = true;
check(!mayStage() && said.at(-1) === AWAY_TEXT, said.join());
check(whileRestoring(mayStage), 'what is already saved may be drawn');
""", entry="staging-login.js", context="context.__realAtlas = true;")


def test_a_switch_of_the_login_in_the_middle_of_a_save_never_writes_into_the_other_account():
    """Security review 28 Dec 2026, H1: the request must keep naming the account it was made for."""
    login_run(r"""
setLogin({ account: 'alice', wallet: 'keychain' });
Object.assign(changesStore, { account: 'alice', loaded: true });
const seen = [], real = fetch;
fetch = async (url, init = {}) => {
  if (!String(url).startsWith('/api/me/')) return real(url, init);
  seen.push([init.method || 'GET', init.headers['X-Ceres-Account']]);
  if (seen.length === 1) { setLogin({ account: 'bob', wallet: 'keychain' }); openChangesAccount(); }
  return { status: 200, ok: true, json: async () => ({ changes: [], signing: [] }), headers: { get: () => '"g:1:1"' } };
};
const saved = await editChanges('alice', [{ id: 'o:1', data: { deedUid: 'd', body: { qty: 1 } } }]);
check(saved === false, 'not reported as saved');
await wait(50);
check(seen.filter(([method]) => method === 'PATCH').every(([, account]) => account === 'alice'), JSON.stringify(seen));
check(hasLogin('bob'), 'bob stays logged in');
""", entry="changes-store.js", context="context.__realAtlas = true;")


def _import(records, answer):
    result = run_in_module_context(r"""
(async () => {
const records = RECORDS, sent = [], said = [];
const data = new Map(Object.entries(records));
globalThis.localStorage = { get length() { return data.size; }, key: n => [...data.keys()][n], getItem: k => data.get(k) ?? null, setItem: (k, v) => { data.set(k, String(v)); }, removeItem: k => { data.delete(k); } };
importRecord = async (account, name, raw, synced) => { sent.push([account, name, raw, synced]); return ANSWER; };
stageToast = text => said.push(text);
await moveOldRecords('alice'); await moveOldRecords('alice');
console.log('RESULT ' + JSON.stringify({ sent, said, waiting: oldChangesWaiting('Alice'), left: Object.fromEntries(data) }));
process.exit(0);
})().catch(error => { console.error(error); process.exit(1); });
""".replace("RECORDS", json.dumps(records)).replace("ANSWER", json.dumps(answer)), entry=STATIC / "changes-import.js")
    return json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))


OLD = {
    "ceres:stage-plan:v1:alice": json.dumps({"plans": {"d|worker|0": {}}}),
    "ceres.order-plans.v1:alice": json.dumps({"goals": [], "drafts": [{"id": "1"}], "last": {"d": {"symbol": "GRAIN"}}}),
    "ceres:plot-lock-plan:v1:alice": "{not json",
    "ceres:wallet-lp-plan:v1:alice:WOOD": json.dumps({"tx_id": TX}),
    "ceres:stage-plan:v1:bob": json.dumps({"plans": {}}),
    "ceres:theme": "dark",
}


def test_old_browser_records_move_exactly_as_stored_and_leave_only_after_atlas_has_them():
    out = _import(OLD, {"added": 1, "double": 0, "unreadable": 0})
    assert {name: raw for _account, name, raw, _synced in out["sent"]} == {
        "stage-plan": OLD["ceres:stage-plan:v1:alice"], "order-plans": OLD["ceres.order-plans.v1:alice"],
        "plot-lock": "{not json", "pool:WOOD": OLD["ceres:wallet-lp-plan:v1:alice:WOOD"]}
    assert set(out["left"]) == {"ceres:stage-plan:v1:bob", "ceres:theme", "ceres:order-last:v1:alice"}   # another player's record waits for their login
    assert json.loads(out["left"]["ceres:order-last:v1:alice"]) == {"d": {"symbol": "GRAIN"}}
    assert len(out["sent"]) == 4 and len(out["said"]) == 1 and out["said"][0].startswith("4 staged changes")


def test_an_old_record_stays_in_the_browser_when_atlas_did_not_take_it():
    for answer, asked in ((None, 1), (False, 4)):   # not reached: the others would wait for nothing; refused: the others are still tried
        out = _import(OLD, answer)
        assert out["left"] == OLD and len(out["sent"]) == 2 * asked
        assert out["said"] == ["Some staged changes are still only in this browser. Ceres keeps trying to move them to your account."]   # once, not with every try


def test_an_old_change_that_cannot_be_read_is_named():
    out = _import({"ceres:plot-lock-plan:v1:alice": "{not json"}, {"added": 0, "double": 0, "unreadable": 1})
    assert out["said"] == ["1 staged change from this browser could not be read. Stage it again."]


def test_without_a_login_changes_says_what_still_waits_in_this_browser():
    out = _import(OLD, None)
    assert out["waiting"] == 4   # one move, one order, one lock record that cannot be read, one pool deposit; not what bob has here
    finished = {"plans": {}, "chains": {"a": {"state": "done"}, "b": {"state": "cancelled"}}}   # 1.17.5 keeps finished upgrade plans in its record
    assert _import({"ceres:stage-plan:v1:alice": json.dumps(finished)}, None)["waiting"] == 0
    source = (STATIC / "checkout.js").read_text()
    assert "loginAccount() ? 0 : oldChangesWaiting(BOARD?.player)" in source and "waiting in this browser. Log in to see" in source


def test_a_change_that_another_device_is_signing_is_not_offered_and_never_reaches_the_wallet():
    run_in_module_context(r"""
(async () => {
CURRENT_PLAYER = 'alice'; BOARD = { player: 'alice', plots: [] };
const order = { id: '1', deedUid: 'd', kind: 'order', label: 'Order', body: { symbol: 'GRAIN', qty: 1 } };
__atlas.put('o:1', order);
if (signableStagedOrders().length !== 1) throw Error('fixture');
__atlas.rights.set('other', { items: [{ id: 'o:1', version: __atlas.changes.get('o:1').version }], page: 'phone', final: true, state: 'paused' });
__atlas.put('o:2', { ...order, id: '2' });
if (signableStagedOrders().map(item => item.id).join() !== '2') throw Error('offered while the phone may still approve it');
if (heldText('o:1') !== 'Your phone may still approve this. Ceres is checking.') throw Error(heldText('o:1'));
let wallet = 0; const ask = () => { wallet += 1; };
window.hive_keychain = { requestSignTx: ask, requestBroadcast: ask };
const ops = [['custom_json', { id: 'sm_land_operation', required_auths: [], required_posting_auths: ['alice'], json: JSON.stringify({ op: 'x', n: 'abcdef1234' }) }]];
const refused = await requestSignatureThroughGate('alice', ops, null, 'Posting', null, { staged: { ids: ['o:1'] } }).then(() => null, error => error);
if (!refused || refused.broadcasted !== false || wallet) throw Error('the wallet opened ' + wallet);
if (confirmationState('alice', ops)) throw Error('an attempt was recorded for a refused signature');
})().then(() => process.exit(0), error => { console.error(error); process.exit(1); });
""", entry=STATIC / "order-plans.js")
