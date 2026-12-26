""": held upstream resource symbols must be reachable in the wallet row."""
import json

from ceres import resources
from ceres.routes_wallet import regions_section
from .vm_context import STATIC, run_in_module_context


def test_wallet_tabs_include_registered_zero_tiles_and_every_held_real_shape_symbol():
    # Synthetic region ids; this mirrors Land 1.99's regional resource_balances shape.
    payload = {"status": "success", "data": [
        {"uid": "PR-SYN-901", "plots_owned": 0,
         "resource_balances": [{"symbol": "SEED", "amount": "0"},
                               {"symbol": "TIN", "amount": "2.5"},
                               {"symbol": "MYSTERY99", "amount": "0"}]},
        {"uid": "PR-SYN-902", "plots_owned": 0,
         "resource_balances": [{"symbol": "RESEARCHP", "amount": 4}, {"symbol": "MYSTERY100", "amount": 4}]},
    ]}
    wallet = {"regions": regions_section(payload)}
    body = f"syncWalletTabs({json.dumps(wallet)}); process.stdout.write(JSON.stringify(WALLET_TABS));"
    result = run_in_module_context(body, entry=STATIC / "wallet-resources.js",
        extra_context_js="context.document.documentElement.dataset = { land199: 'true' };")
    tabs = json.loads(result.stdout)

    assert tabs[:9] == list(resources.ORDERS["wallet_tabs"][:9])
    assert set(resources.NEW_LAND199_SYMBOLS) <= set(tabs)  # retain zero-balance tiles
    assert "RESEARCHP" not in tabs  # maintainer, 26 Dec 2026: research points are no balance
    assert {"TIN", "MYSTERY100"} <= set(tabs)  # held across any region, even before registry metadata exists
    assert "MYSTERY99" not in tabs  # unknown zero balances do not create tabs
