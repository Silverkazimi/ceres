"""Land 1.99 tentative resource metadata and offline demo coverage."""
from __future__ import annotations

import json
from pathlib import Path

from ceres import fixture_upstream, resources
from ceres.routes_wallet import regions_section
from .vm_context import STATIC, run_in_module_context

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "tests/fixtures/upstream/land199-demo"
ASSETS = ROOT / "ceres/static/assets"
OLD = ("GRAIN", "WOOD", "STONE", "IRON", "VOUCHER", "SPS", "RESEARCH", "AURA", "DEC")


def test_tentative_registry_icons_groups_and_legacy_order():
    assert tuple(r.symbol for r in resources.RESOURCES[:9]) == OLD
    assert len(resources.NEW_LAND199_SYMBOLS) == 32
    assert len(set(resources.NEW_LAND199_SYMBOLS)) == 32
    assert tuple(resources.ORDERS["wallet_tabs"][:9]) == ("DEC", "SPS", "VOUCHER", "GRAIN", "WOOD", "STONE", "IRON", "RESEARCH", "AURA")
    assert tuple(resources.ORDERS["harvest"][:7]) == ("GRAIN", "WOOD", "STONE", "IRON", "AURA", "SPS", "RESEARCH")
    assert [r.label for r in resources.RESOURCES[:9]] == ["Grain", "Wood", "Stone", "Iron", "Voucher", "SPS", "Research", "Aura", "DEC"]
    for r in resources.RESOURCES[9:]:
        assert r.icon == f"resources/{r.symbol.lower()}_200.webp"
        assert resources.group(r.symbol) in resources.DISPLAY_GROUPS[:-1]
    assert resources.group("FUTURE_DUST") == "Other"
    assert resources.label("FUTURE_DUST") == "FUTURE_DUST"
    assert resources.group("IRON") == "Ores"
    assert resources.BY_SYMBOL["SEED"].label == "Ulana Seeds"
    assert resources.BY_SYMBOL["SEED"].affinity == "Earth"






def test_wallet_lists_registered_land199_tabs_and_unknown_holdings():
    payload = {"status": "success", "data": [{
        "uid": "PR-TEST-1", "name": "Example region", "plots_owned": 1,
        **{symbol.lower(): 5 for symbol in resources.NEW_LAND199_SYMBOLS},
        "mystery99": 7, "future_dust": 0,
    }]}
    wallet = {"regions": regions_section(payload)}
    body = f"syncWalletTabs({json.dumps(wallet)}); process.stdout.write(JSON.stringify({{tabs: WALLET_TABS, html: walletTabsHtml('SEED', false)}}));"
    result = run_in_module_context(body, entry=STATIC / "wallet-resources.js",
        extra_context_js="context.document.documentElement.dataset = { land199: 'true' };")
    view = json.loads(result.stdout)
    assert view["tabs"][:9] == list(resources.ORDERS["wallet_tabs"][:9])
    assert view["tabs"][9:41] == list(resources.NEW_LAND199_SYMBOLS)
    assert view["tabs"][41:] == ["MYSTERY99"]
    # Owner (): the wallet keeps master's single horizontal icon row -- no group headings in the row.
    assert "wallet-resource-group" not in view["html"]
    assert view["html"].count('<nav ') == 1
    assert "Ulana Seeds" in view["html"]




def test_harvest_amounts_render_new_icons_and_unknown_group():
    body = "process.stdout.write(harvestResourceColumns({ SEED: 2, MYSTERY99: 1, GRAIN: 3 }, {}));"
    result = run_in_module_context(body, entry=STATIC / "harvest-resources.js")
    html = result.stdout
    assert html.index('data-resource="GRAIN"') < html.index('data-resource="SEED"') < html.index('data-resource="MYSTERY99"')
    assert "Ulana Seeds" in html and "resources/seed_200.webp" in html
    assert "Magical" in html and "Other" in html and "MYSTERY99" in html
