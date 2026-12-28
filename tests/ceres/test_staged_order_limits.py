"""Staged work orders are counted together against one queue and one stock."""
import json
import subprocess
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "ceres/static"


def _allot(orders):
    code = ("const { allotStagedOrders } = await import(process.argv[1]); const r = allotStagedOrders(JSON.parse(process.argv[2]));"
            "console.log(JSON.stringify({ blocked: [...r.blocked].map(([id, b]) => [id, b.reason]), totals: r.totals }))")
    out = subprocess.run(["node", "--input-type=module", "-e", code, (STATIC / "staged-order-limits.js").as_uri(), json.dumps(orders)],
                         capture_output=True, text=True, check=True, timeout=20)
    return json.loads(out.stdout)


def _order(n, *, deed="a", region="r1", used=0, limit=4, need=100, have=1000, source="region"):
    return {"id": n, "deed": deed, "region": region, "used": used, "limit": limit, "checkedAt": 1,
            "needs": [{"symbol": "GRAIN", "source": source, "required": need, "available": have}]}


def test_only_free_slots_are_filled():
    assert _allot([_order(n, used=1) for n in range(10)])["blocked"] == [[n, "slot"] for n in range(3, 10)]


def test_resources_are_shared_by_all_orders():
    result = _allot([_order(n, need=400) for n in range(4)])
    assert result["blocked"] == [[2, "short"], [3, "short"]]
    assert result["totals"][0]["required"] == 1600 and result["totals"][0]["available"] == 1000


def test_regions_are_separate_and_the_account_balance_is_not():
    assert _allot([_order(1, need=900), _order(2, deed="b", region="r2", need=900)])["blocked"] == []
    assert _allot([_order(1, need=900, source="wallet"), _order(2, deed="b", region="r2", need=900, source="wallet")])["blocked"] == [[2, "short"]]


def test_a_sent_order_keeps_its_slot_and_resources():
    sent = {**_order(0), "sent": True, "used": None, "limit": None}
    assert _allot([sent, _order(1, used=3)])["blocked"] == [[1, "slot"]]
    assert _allot([{**sent, "needs": _order(0, need=700)["needs"]}, _order(1, need=400)])["blocked"] == [[1, "short"]]
