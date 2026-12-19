"""Land 1.99 DEC pools are quotable and build the exact game symbol, without widening transfers."""
from decimal import Decimal

import pytest

from ceres import resources, routes_wallet, routes_wallet_lp, wallet_lp_operations
from ceres.harvest_routing import Pool, RoutingError


NEW_POOLS = resources.NEW_LAND199_SYMBOLS


def _pools():
    return {symbol: Pool(index + 100, symbol, Decimal("1000"), Decimal("1000"), Decimal("1000"))
            for index, symbol in enumerate(NEW_POOLS)}


def test_new_pool_symbols_are_offered_only_when_in_the_upstream_pool_list():
    pools = _pools()
    offered = routes_wallet.swap_section(pools, True)["symbols"]
    assert set(offered) == set(NEW_POOLS)
    assert "RESEARCH" not in offered and "AURA" not in offered and "RESEARCHP" not in offered
    pools.pop("DREIDAK")
    assert "DREIDAK" not in routes_wallet.swap_section(pools, True)["symbols"]


@pytest.mark.parametrize("symbol", NEW_POOLS)
def test_every_new_pool_quotes_and_builds_both_directions_with_exact_symbol(symbol):
    pools = _pools()
    for kind in ("swap_sell", "swap_buy"):
        quote = routes_wallet_lp.swap_view(kind, symbol, "1", pools)
        assert quote["resource_symbol"] == symbol and Decimal(quote["output"]) > 0
        if kind == "swap_sell":
            built = wallet_lp_operations.sell("sample01", "PR-CEF-65", symbol, "1", quote["output"], "2.5")
        else:
            built = wallet_lp_operations.buy("sample01", "PR-CEF-65", symbol, "1", quote["output"], "2.5")
        assert built["payload"]["resource_symbol"] == symbol
        assert wallet_lp_operations.validate_operation(built["operations"][0], "sample01") == built["payload"]


def test_no_pool_and_soulbound_symbols_cannot_be_quoted_or_built():
    for symbol in ("RESEARCH", "AURA", "RESEARCHP", "BLUEPRINT"):
        with pytest.raises(RoutingError):
            routes_wallet_lp.swap_view("swap_sell", symbol, "1", _pools())
    with pytest.raises(RoutingError, match="Unsupported"):
        wallet_lp_operations.sell("sample01", "PR-CEF-65", "RESEARCHP", "1", "1", "2.5")
    with pytest.raises(RoutingError, match="Unsupported"):
        wallet_lp_operations.resource_swap("sample01", "PR-CEF-65", "PR-PNW-1", "TIN", "WOOD", "1", "1", "1", "2.5")
    with pytest.raises(RoutingError, match="No supported pool route"):
        routes_wallet_lp.swap_view("swap_sell", "DREIDAK", "1", {})


@pytest.mark.parametrize("symbol", ("DREIDAK", "IBAR", "PLANK", "OBSIDIAN", "TIN"))
def test_fresh_preview_build_uses_nested_regional_balance_and_live_pool(symbol):
    pools = _pools()
    balances = [{"player": "sample01", "token": "DEC", "balance": 100}]
    regional = {"status": "success", "data": [{"uid": "PR-CEF-65", "resource_balances": [
        {"symbol": symbol, "amount": "10"}]}]}
    for kind, field in (("swap_sell", "resource_amount"), ("swap_buy", "dec_amount")):
        built = routes_wallet_lp._build("sample01", {"kind": kind, "region_uid": "PR-CEF-65",
            "resource_symbol": symbol, field: "1"}, pools, balances, regional)
        assert built["payload"]["resource_symbol"] == symbol
        assert built["payload"]["region_uid"] == "PR-CEF-65"
