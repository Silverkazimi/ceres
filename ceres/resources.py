"""One server resource registry and source for generated browser metadata.

Legacy entries retain their original order and behavior. The Land 1.99 entries carry the live resource
names, kinds, rates and affinities. Their symbols are the game's resource codes and CDN art basenames
(e.g. SEED, STORM, IBAR). This table is the single adapter place for them; regenerate
`ceres/static/resources.js` after registry changes.
"""

from __future__ import annotations

import json
import math
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable


@dataclass(frozen=True)
class Resource:
    symbol: str                      # upper-case, as the game API spells it
    kind: str                        # natural | special | account (later: ore | magical | refined)
    label: str                       # display name (tokenLabel in the browser)
    icon: str | None                 # asset path under ASSET_BASE, None = no icon
    chain_id: int | None = None      # resource_id in /land/resources/history and worksite rows
    worksite_key: str | None = None  # worksite target key ("grain" ... "aura", "sps")
    worksite_name: str | None = None
    rate_per_pp: float | None = None  # per PP per hour; None = no fixed rate (SPS is a pool share)
    terrains: tuple[str, ...] = ()   # natural terrains whose native worksite produces it
    harvestable: bool = False        # produced by a worksite: a harvest token
    regional: bool = False           # balance kept per land region
    poolable: bool = False           # has a DEC pool in /land/liquidity/pools
    transferable: bool = False       # can be sent to another player: the game's two-pool swap (, proven with Grain; opened for every pooled land resource by the maintainer, 26 Dec 2026)
    soulbound: bool = False          # never leaves its region
    cost_input: bool = False         # a worksite running cost (grain_required/wood_required/...)
    material_input: bool = False     # a `resource_recipe` material input (Grain is priced separately)
    group: str = "Other"              # display group; existing positions remain fixed
    affinity: str | None = None       # Land 1.99 terrain affinity, when specified


# Canonical order: the four natural resources, then the pool tokens, then the soulbound worksite
# products, then DEC. Filtering this order by a flag reproduces every old server tuple.
RESOURCES: tuple[Resource, ...] = (
    Resource("GRAIN", "natural", "Grain", "resources/grain.png", chain_id=1, worksite_key="grain",
             worksite_name="Grain Farm", rate_per_pp=0.02, terrains=("plains", "river", "bog", "lake"),
             harvestable=True, regional=True, poolable=True, transferable=True, cost_input=True),
    Resource("WOOD", "natural", "Wood", "resources/wood_200.webp", chain_id=5, worksite_key="wood",
             worksite_name="Logging Camp", rate_per_pp=0.005, terrains=("swamp", "forest", "tundra", "jungle"),
             harvestable=True, regional=True, poolable=True, transferable=True, cost_input=True, material_input=True),
    Resource("STONE", "natural", "Stone", "resources/stone_200.webp", chain_id=6, worksite_key="stone",
             worksite_name="Quarry", rate_per_pp=0.002, terrains=("desert", "canyon", "hills"),
             harvestable=True, regional=True, poolable=True, transferable=True, cost_input=True, material_input=True),
    Resource("IRON", "natural", "Iron", "resources/iron_200.webp", chain_id=7, worksite_key="iron",
             worksite_name="Ore Mine", rate_per_pp=0.0005, terrains=("mountain", "badlands", "caldera"),
             harvestable=True, regional=True, poolable=True, transferable=True, cost_input=True, material_input=True),
    Resource("VOUCHER", "account", "Voucher", "resources/voucher.svg", poolable=True),
    Resource("SPS", "account", "SPS", "resources/sps.png", chain_id=2, worksite_key="sps",
             worksite_name="Shard Mine", harvestable=True, poolable=True),
    Resource("RESEARCH", "special", "Research", "resources/research.png", chain_id=3, worksite_key="research",
             worksite_name="Research Hut", rate_per_pp=0.0001, harvestable=True, regional=True, soulbound=True),
    Resource("AURA", "special", "Aura", "resources/aura_200.webp", chain_id=38, worksite_key="aura",
             worksite_name="Aura Lab", rate_per_pp=0.0005, harvestable=True, regional=True, poolable=True, transferable=True),
    Resource("DEC", "account", "DEC", "land/token-dec.png"),
    # Pool membership and symbols were observed in the post-maintenance pool list. This does not
    # establish a harvest path, or a worksite operation name.
    Resource("TIN", "refined", "Tin", "resources/tin_200.webp", regional=True, poolable=True, transferable=True, group="Ores"),
    Resource("COPPER", "refined", "Copper", "resources/copper_200.webp", regional=True, poolable=True, transferable=True, group="Ores"),
    Resource("RHODIUM", "refined", "Rhodium", "resources/rhodium_200.webp", regional=True, poolable=True, transferable=True, group="Ores"),
    Resource("VANADIUM", "refined", "Vanadium", "resources/vanadium_200.webp", regional=True, poolable=True, transferable=True, group="Ores"),
    Resource("VIRTULIUM", "magical", "Virtulium", "resources/virtulium_200.webp", worksite_key="virtulium", worksite_name="Sky Nimbus", rate_per_pp=0.001, harvestable=True, regional=True, poolable=True, transferable=True, group="Magical", affinity="Life"),
    Resource("SEED", "magical", "Ulana Seeds", "resources/seed_200.webp", worksite_key="seed", worksite_name="Botanical Garden", rate_per_pp=0.001, harvestable=True, regional=True, poolable=True, transferable=True, group="Magical", affinity="Earth"),
    Resource("SPARKSTONE", "magical", "Sparkstone", "resources/sparkstone_200.webp", worksite_key="sparkstone", worksite_name="Ember Forge", rate_per_pp=0.001, harvestable=True, regional=True, poolable=True, transferable=True, group="Magical", affinity="Fire"),
    Resource("STORM", "magical", "Bottled Storms", "resources/storm_200.webp", worksite_key="storm", worksite_name="Storm Voltaic", rate_per_pp=0.001, harvestable=True, regional=True, poolable=True, transferable=True, group="Magical", affinity="Water"),
    Resource("SOUL", "magical", "Reclaimed Souls", "resources/soul_200.webp", worksite_key="soul", worksite_name="Shadow Siphon", rate_per_pp=0.001, harvestable=True, regional=True, poolable=True, transferable=True, group="Magical", affinity="Death"),
    Resource("HELIO", "magical", "Heliostones", "resources/helio_200.webp", worksite_key="helio", worksite_name="Weyr Pylon", rate_per_pp=0.001, harvestable=True, regional=True, poolable=True, transferable=True, group="Magical", affinity="Dragon"),
    Resource("ESSENCE", "magical", "Essence", "resources/essence_200.webp", worksite_key="essence", worksite_name="Outpost", rate_per_pp=0.0001, harvestable=True, regional=True, poolable=True, transferable=True, group="Magical", affinity="Neutral"),
    Resource("IBAR", "refined", "Iron Bars", "resources/ibar_200.webp", regional=True, poolable=True, transferable=True, group="Metal Bars"),
    Resource("TBAR", "refined", "Tin Bars", "resources/tbar_200.webp", regional=True, poolable=True, transferable=True, group="Metal Bars"),
    Resource("CBAR", "refined", "Copper Bars", "resources/cbar_200.webp", regional=True, poolable=True, transferable=True, group="Metal Bars"),
    Resource("RBAR", "refined", "Rhodium Bars", "resources/rbar_200.webp", regional=True, poolable=True, transferable=True, group="Metal Bars"),
    Resource("VBAR", "refined", "Vanadium Bars", "resources/vbar_200.webp", regional=True, poolable=True, transferable=True, group="Metal Bars"),
    Resource("PLANK", "refined", "Planks", "resources/plank_200.webp", regional=True, poolable=True, transferable=True, group="Planks"),
    Resource("LATHEMEAL", "refined", "Lathemeal", "resources/lathemeal_200.webp", regional=True, poolable=True, transferable=True, group="Elemental Foods", affinity="Life"),
    Resource("BREAD", "refined", "Elana Bread", "resources/bread_200.webp", regional=True, poolable=True, transferable=True, group="Elemental Foods", affinity="Earth"),
    Resource("FROXMASH", "refined", "Froxmash", "resources/froxmash_200.webp", regional=True, poolable=True, transferable=True, group="Elemental Foods", affinity="Fire"),
    Resource("STEW", "refined", "Wrul Stew", "resources/stew_200.webp", regional=True, poolable=True, transferable=True, group="Elemental Foods", affinity="Water"),
    Resource("PIE", "refined", "Dekku Pie", "resources/pie_200.webp", regional=True, poolable=True, transferable=True, group="Elemental Foods", affinity="Death"),
    Resource("DREIDAK", "refined", "Dreidak Bites", "resources/dreidak_200.webp", regional=True, poolable=True, transferable=True, group="Elemental Foods", affinity="Dragon"),
    Resource("KARNMIX", "refined", "Karn Mix", "resources/karnmix_200.webp", regional=True, poolable=True, transferable=True, group="Elemental Foods", affinity="Neutral"),
    Resource("QUARTZ", "refined", "Quartz", "resources/quartz_200.webp", regional=True, poolable=True, transferable=True, group="Elemental Stones", affinity="Life"),
    Resource("LIMESTONE", "refined", "Limestone", "resources/limestone_200.webp", regional=True, poolable=True, transferable=True, group="Elemental Stones", affinity="Earth"),
    Resource("GRANITE", "refined", "Granite", "resources/granite_200.webp", regional=True, poolable=True, transferable=True, group="Elemental Stones", affinity="Fire"),
    Resource("SANDSTONE", "refined", "Sandstone", "resources/sandstone_200.webp", regional=True, poolable=True, transferable=True, group="Elemental Stones", affinity="Water"),
    Resource("HEMATITE", "refined", "Hematite", "resources/hematite_200.webp", regional=True, poolable=True, transferable=True, group="Elemental Stones", affinity="Death"),
    Resource("OBSIDIAN", "refined", "Obsidian", "resources/obsidian_200.webp", regional=True, poolable=True, transferable=True, group="Elemental Stones", affinity="Dragon"),
    Resource("BASALT", "refined", "Basalt", "resources/basalt_200.webp", regional=True, poolable=True, transferable=True, group="Elemental Stones", affinity="Neutral"),
    Resource("TRIFOIL", "refined", "Trifoil Shards", "resources/trifoil_200.webp", regional=True, poolable=True, transferable=True, group="Trifoil Shards"),
)

NEW_LAND199_SYMBOLS = tuple(r.symbol for r in RESOURCES[9:])

BY_SYMBOL: dict[str, Resource] = {r.symbol: r for r in RESOURCES}

# Display orders that are not a flag filter of the canonical order (the browser's own today).
ORDERS: dict[str, tuple[str, ...]] = {
    # wallet-resources.js WALLET_TABS: account tokens first, then the region resources.
    "wallet_tabs": ("DEC", "SPS", "VOUCHER", "GRAIN", "WOOD", "STONE", "IRON", "RESEARCH", "AURA") + NEW_LAND199_SYMBOLS,
    # harvest-resources.js RESOURCE_ORDER, harvest-net.js HARVEST_COST_ORDER, routing-setup.js ROUTE_RESOURCE_ORDER.
    "harvest": ("GRAIN", "WOOD", "STONE", "IRON", "AURA", "SPS", "RESEARCH") + NEW_LAND199_SYMBOLS,
}


def symbols(where: str | None = None, *, kind: str | None = None) -> tuple[str, ...]:
    """Symbols in canonical order, optionally only those whose boolean flag `where` is set."""
    return tuple(r.symbol for r in RESOURCES
                 if (where is None or getattr(r, where)) and (kind is None or r.kind == kind))


def symbols_all(*flags: str) -> tuple[str, ...]:
    """Symbols whose every named flag is set, canonical order."""
    return tuple(r.symbol for r in RESOURCES if all(getattr(r, f) for f in flags))


DISPLAY_GROUPS = ("Natural", "Ores", "Magical", "Metal Bars", "Planks", "Elemental Foods", "Elemental Stones", "Trifoil Shards", "Other")

def group(symbol: Any) -> str:
    entry = BY_SYMBOL.get(str(symbol or "").upper())
    if entry is None:
        return "Other"
    return "Ores" if entry.symbol == "IRON" else (entry.group if entry.symbol in NEW_LAND199_SYMBOLS else "Natural")

def label(symbol: Any) -> str:
    """Display name; an unknown symbol keeps its raw code (never raises)."""
    raw = str(symbol or "")
    entry = BY_SYMBOL.get(raw.upper())
    return entry.label if entry else raw


def resource_id_symbol() -> dict[int, str]:
    return {r.chain_id: r.symbol for r in RESOURCES if r.chain_id is not None}


def symbol_for_chain_id(resource_id: Any) -> str | None:
    """Symbol for a chain resource id; None for an unknown id (callers keep their own fallback)."""
    return resource_id_symbol().get(resource_id)


def worksite_names() -> dict[str, str]:
    return {r.worksite_key: r.worksite_name for r in RESOURCES if r.worksite_key and r.worksite_name}


def rates_per_pp() -> dict[str, float]:
    return {r.worksite_key: r.rate_per_pp for r in RESOURCES if r.worksite_key and r.rate_per_pp is not None}


def natural_terrain_resource() -> dict[str, str]:
    return {terrain: r.worksite_key for r in RESOURCES if r.worksite_key for terrain in r.terrains}


def icon_paths() -> dict[str, str]:
    """{lower-case symbol: asset path}, as icons.js RESOURCE_ICON keys them."""
    return {r.symbol.lower(): r.icon for r in RESOURCES if r.icon}


# Column names on /land/liquidity/region/{player} rows that are not resources.
REGION_ROW_META = frozenset({"player", "name", "uid", "plots_owned", "region_number", "region_name", "region_uid"})


def unknown_resource_columns(row: dict[str, Any], known: Iterable[str]) -> dict[str, float]:
    """: numeric columns on a region-balance row that are neither a known resource nor row metadata.
    Kept (upper-cased) so a new Land 2.0 balance column is carried instead of silently dropped."""
    known_lower = {s.lower() for s in known}
    out: dict[str, float] = {}
    for key, value in row.items():
        if not isinstance(key, str) or key in REGION_ROW_META or key.lower() in known_lower:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(number):
            out[key.upper()] = number
    return out


# browser module

JS_PATH = Path(__file__).resolve().parent / "static" / "resources.js"
_JS_FIELDS = ("symbol", "kind", "label", "icon", "chain_id", "worksite_key", "worksite_name", "rate_per_pp",
              "harvestable", "regional", "poolable", "transferable", "soulbound", "cost_input", "material_input", "group", "affinity")


def _js_value(value: Any) -> str:
    if isinstance(value, str):
        return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"
    return json.dumps(value)


def render_js() -> str:
    """The exact text of ceres/static/resources.js."""
    lines = [
        # No ticket ids in this header: the public export rewrites ids in comments, and this text must stay
        # byte-identical in both repositories for the parity test.
        "// GENERATED from ceres/resources.py by `python3 -m ceres.resources --write` -- do not hand-edit.",
        "// The one resource registry for the browser; tests/ceres/test_resource_registry.py checks this file",
        "// byte-for-byte against the Python table, so server and browser lists can never drift.",
        "export const CERES_RESOURCES = Object.freeze([",
    ]
    for r in RESOURCES:
        data = asdict(r)
        body = ", ".join(f"{name}: {_js_value(data[name])}" for name in _JS_FIELDS)
        lines.append(f"  Object.freeze({{ {body} }}),")
    lines.append("]);")
    lines.append("const CERES_RESOURCE_ORDERS = Object.freeze({")
    for name, order in ORDERS.items():
        lines.append(f"  {name}: Object.freeze([{', '.join(_js_value(s) for s in order)}]),")
    lines.append("});")
    lines += [
        "export const RESOURCE_GROUPS = Object.freeze(['Natural', 'Ores', 'Magical', 'Metal Bars', 'Planks', 'Elemental Foods', 'Elemental Stones', 'Trifoil Shards', 'Other']);",
        "export function resourceGroup(symbol) { const entry = CERES_RESOURCES.find(r => r.symbol === String(symbol || '').toUpperCase()); return entry ? (entry.symbol === 'IRON' ? 'Ores' : entry.group === 'Other' ? 'Natural' : entry.group) : 'Other'; }",
        "// A fresh array each call, so a caller may treat its list as its own (as the old literals were).",
        "export function resourceOrder(name) { return [...(CERES_RESOURCE_ORDERS[name] || [])]; }",
        "// Symbols in canonical order whose every named flag is true.",
        "export function resourceSymbolsWhere(...flags) { return CERES_RESOURCES.filter(r => flags.every(f => r[f])).map(r => r.symbol); }",
        "// {lower-case symbol: value of `fieldName`} for the entries where it is set.",
        "export function resourceFieldMap(fieldName) { return Object.fromEntries(CERES_RESOURCES.filter(r => r[fieldName] != null).map(r => [r.symbol.toLowerCase(), r[fieldName]])); }",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    text = render_js()
    if "--write" in argv:
        JS_PATH.write_text(text, encoding="utf-8")
        print(f"wrote {JS_PATH}")
        return 0
    if "--check" in argv:
        ok = JS_PATH.exists() and JS_PATH.read_text(encoding="utf-8") == text
        print("resources.js up to date" if ok else "resources.js is stale: run python3 -m ceres.resources --write")
        return 0 if ok else 1
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
