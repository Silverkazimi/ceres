"""Owner, 2026-12-28: "a refresh must cancel 100% of all transactions hanging and fully ignore them"."""
import json
import re
import subprocess
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "ceres/static"

SCRIPT = """
const data = new Map(Object.entries(JSON.parse(process.argv[1])).map(([k, v]) => [k, JSON.stringify(v)]));
const store = { get length() { return data.size; }, key: n => [...data.keys()][n], getItem: k => data.get(k) ?? null,
  setItem: (k, v) => data.set(k, String(v)), removeItem: k => data.delete(k) };
const { resetHangingTransactions } = await import(process.argv[2]);
const cleared = resetHangingTransactions(store);
console.log(JSON.stringify({ cleared, data: Object.fromEntries([...data].map(([k, v]) => [k, JSON.parse(v)])) }));
"""


def reset(data):
    run = subprocess.run(["node", "--input-type=module", "-e", SCRIPT, "--", json.dumps(data), (STATIC / "refresh-reset.js").as_uri()],
                         capture_output=True, text=True, check=True, timeout=30)
    return json.loads(run.stdout)


def test_every_hanging_transaction_is_gone_after_a_refresh():
    tx = "a" * 40
    gone = ["ceres:confirm:review:x", "ceres:confirm:action-match:x", "ceres:broadcast-claims:v1:me", "ceres:pending-custom-ops:v1:me",
            "ceres:in-flight:v1:me", "ceres:market-buy:v1:me", "ceres:market-buy-watch:v1:me", "ceres:wallet-lp-watch:v1:me:GRAIN",
            "ceres:regional-dec:pending:me"]
    out = reset({**{name: ["old"] for name in gone},
                 "ceres:confirm:v2:1": {"state": "pending"}, "ceres:confirm:v2:2": {"state": "confirmed"},
                 "ceres:wallet-lp-intent:v1:me:GRAIN": {"stage": "settling", "receipt": {"kind": "swap_sell", "tx_id": tx}},
                 "ceres:wallet-lp-intent:v1:me:WOOD": {"stage": "signing", "receipt": {"kind": "swap_buy"}},
                 "ceres:signed-queue:v1:me": [{"txId": tx, "state": "queued", "signedTransaction": {}}, {"txId": tx, "state": "included"}],
                 "ceres:plot-lock-plan:v1:me": [{"deed_uid": "d", "action": "lock", "txId": tx, "operations": []}],
                 "ceres:stage-plan:v1:me": {"plans": {"p": {}}, "worksites": {"d": {"kind": "building", "txId": tx, "pendingOperations": [1]}},
                                            "chains": {"c": {"state": "combine_signed", "combine": {"nonce": "n"}}}}})["data"]
    assert not set(gone) & set(out)
    assert "ceres:confirm:v2:1" not in out and out["ceres:confirm:v2:2"]["state"] == "confirmed"
    assert not [name for name in out if "lp-intent" in name]
    assert out["ceres:wallet-lp-parked:v1:me:GRAIN"][0]["receipt"]["tx_id"] == tx  # the pool may still owe this sale a payment
    assert [row["state"] for row in out["ceres:signed-queue:v1:me"]] == ["cancelled", "included"]
    assert out["ceres:signed-queue:v1:me"][0]["signedTransaction"] is None
    assert out["ceres:plot-lock-plan:v1:me"] == [{"deed_uid": "d", "action": "lock"}]
    staged = out["ceres:stage-plan:v1:me"]
    assert staged["plans"] == {"p": {}} and not {"txId", "pendingOperations"} & set(staged["worksites"]["d"])
    assert staged["chains"]["c"]["state"] == "ready" and staged["chains"]["c"]["cleared_combine_nonce"] == "n"


def test_a_sent_order_leaves_changes_and_an_unanswered_one_can_be_signed_again():
    name = "ceres.order-plans.v1:me"
    out = reset({name: {"goals": [{"id": "g"}], "last": {}, "drafts": [
        {"id": "1", "label": "A", "submission": {"operations": [], "txId": "a" * 40}}, {"id": "2", "label": "B", "submission": {"operations": []}}, {"id": "3"}]}})
    assert out["data"][name] == {"goals": [{"id": "g"}], "last": {}, "drafts": [{"id": "2", "label": "B", "unanswered": True}, {"id": "3"}]}
    assert out["cleared"] == [{"label": "A", "sent": True}, {"label": "B", "sent": False}]


def test_it_runs_before_every_other_module_of_a_page():
    for entry in ("app.js", "card-browser.js"):
        first = re.search(r"^import .*$", (STATIC / entry).read_text(encoding="utf-8"), re.M).group()
        assert "'./refresh-reset.js'" in first, entry


# Browser stores that hold no transaction (settings, plans, caches, drafts that were never sent).
NO_TRANSACTION = {"ceres:signing-pages:v1",   # names of pages that may hold a right to sign: a refresh reports the gone ones to the production server (changes-store.js)
                  "ceres:order-last:v1:",      # the last order form per building
                  "ceres:order-form:v1:",      # the recipe, amount and regions each building's order form was left at
                  "ceres:order-moved:v1:",     # which building took over a repeated order, so the next list does not tick both
                  "ceres:confirm:v2-index", "ceres:confirm-notices:", "ceres:receipts:v1:", "ceres:planned-restake:v1:", "ceres:queue-evidence-synced:",
                  "ceres:wallet-lp-plan:v1:", "ceres:wallet-lp-plan-done:v1:", "ceres:wallet-lp-parked:v1:", "ceres:wallet-claim:pending:",
                  "ceres:hiveauth-session:v1:", "ceres:login:v2", "ceres:login-ended:v1", "ceres:space-", "ceres:staged-synced:v1:", "ceres:board", "ceres:cards:", "ceres:card-badges",
                  "ceres:cap-predictions:", "ceres:lastPlayer", "ceres:picker-view:v1:", "ceres:wallet:", "ceres:theme", "ceres:review-epoch", "ceres:tab-beat:",
                  "ceres:stage-plan-unrestored:v1:", "ceres:picker-filters:v1:", "ceres:region:v1:", "ceres:badge:v1:", "ceres:sort:v1:",
                  "ceres:pending-requests-resolved",  # an event name
                  # routing-run.js deletes the run of an earlier page itself, on the server too ()
                  "ceres:harvest-routing:v1:", "ceres:transaction-run:v1:"}


def test_a_new_browser_store_must_be_sorted_here_first():
    """A store named like a transaction has to be in refresh-reset.js, or be listed above as holding none."""
    reset_source = (STATIC / "refresh-reset.js").read_text(encoding="utf-8")
    known = set(re.findall(r"'(ceres[.:][^']+)'", reset_source)) | NO_TRANSACTION
    unsorted = {}
    for path in STATIC.glob("*.js"):
        for name in re.findall(r"[`'](ceres:[a-z0-9-]+(?::[a-z0-9-]+)*:v\d+(?::|(?=['`]))|ceres:[a-z-]*:?pending[a-z:-]*)", path.read_text(encoding="utf-8")):
            if not any(name.startswith(item) or item.startswith(name) for item in known):
                unsorted.setdefault(name, path.name)
    assert not unsorted, f"Decide in refresh-reset.js what a refresh does with: {unsorted}"
