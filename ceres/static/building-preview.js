// Land 1.99 building calculations (). Every number comes from the whitepaper tables the server
// sends with each target (ceres/land199_buildings.py): level caps, foreman cap, work-order discount
// recipes, food per PP and the per-level construction costs. A foreman is one of the numbered worker slots.
// Choosing a building creates a local plan; construction is reviewed and signed in the worksite window.
import { esc, num } from './format.js';
import { ASSET_BASE } from './state.js';
import { tokenLabel, tokenIcon, workOrderIconHtml } from './harvest-state.js';
import { buildingArtPath } from './art.js';
import { resourceFieldMap } from './resources.js';

const picks = new Map();
const previews = new Map();
const planningPreviews = new Map();

export function foremanSupportedLevel(building, capacity, levels) {
  if (!building || !Number.isFinite(capacity)) return null;
  const targets = (levels || []).filter(target => target.name === building.name && Number.isFinite(target.level_cap));
  if (!targets.length) return null;
  return Math.max(0, ...targets.filter(target => target.level_cap <= capacity).map(target => target.level));
}

export function buildingForemanCapacity(row, worker) {
  if (!worker?.asset_ref || worker.is_owned === false) return 0;
  return worker.foreman_cap
    ?? (worker.asset_ref === row.building?.foreman_asset_ref ? row.building.foreman_cap : 0);
}

export function compareBuildingForemen(row, a, b) {
  const capacityA = buildingForemanCapacity(row, a);
  const capacityB = buildingForemanCapacity(row, b);
  return capacityB - capacityA || (capacityA > 0 ? (b.level ?? 0) - (a.level ?? 0) : 0);
}

export function strongestBuildingForeman(row, workers) {
  const eligible = (workers || []).filter(worker => buildingForemanCapacity(row, worker) > 0);
  const strongest = eligible.sort((a, b) => compareBuildingForemen(row, a, b))[0];
  return strongest ? { ...strongest, foreman_cap: buildingForemanCapacity(row, strongest) } : null;
}

export function foremanFit(building, worker, { seated = false, levels = null } = {}) {
  if (!building || !worker) return null;
  const capacity = seated ? building.foreman_cap : worker.foreman_cap;
  if (!seated && capacity === undefined) return null;
  const maxCopies = worker.bcx_max > 0 ? ` / ${amount(worker.bcx_max)}` : '';
  const copies = worker.bcx == null ? 'CC unavailable' : `${amount(worker.bcx)}${maxCopies} CC`;
  const identity = `Card level ${worker.level ?? '—'} · ${copies}`;
  if (!Number.isFinite(capacity) || !Number.isFinite(building.level_cap)) {
    return { badge: 'Foreman', headline: '—', summary: `${identity} · Capacity unavailable`, detail: `${identity}. Building level ${building.level}. Foreman capacity unavailable.` };
  }
  const gap = Math.max(0, building.level_cap - capacity);
  const supportedLevel = foremanSupportedLevel(building, capacity, levels);
  const supported = supportedLevel === null ? '' : supportedLevel ? ` Full capacity through level ${supportedLevel}.` : ' Below the level 1 cap.';
  const status = gap ? `${num(gap)} Base PP short` : 'Full capacity';
  const productionLoss = seated && Number.isFinite(building.foreman_limited_base_pp)
    ? ` Current workers lose ${num(building.foreman_limited_base_pp)} Base PP to the Foreman cap.` : '';
  return {
    supportedLevel,
    badge: supportedLevel === null ? (gap ? 'Foreman · Limited' : 'Foreman · Full') : `Foreman · ${supportedLevel ? 'L' + supportedLevel : '<L1'}`,
    headline: gap ? 'Limited' : 'Full',
    summary: `${identity} · Building level ${building.level}: ${status}`,
    detail: `${identity}. Foreman cap ${num(capacity)} Base PP. Building level ${building.level} supports ${num(building.level_cap)} Base PP. ${status}.${supported}${productionLoss}`,
  };
}

function decAmount(value) {
  return num(value, Number.isInteger(value) ? 0 : 3);
}

export function buildingDecShortfallMessage(funding) {
  return funding?.shortfall > 0 ? `Need ${decAmount(funding.shortfall)} more DEC in your wallet before signing.` : '';
}

export function buildingDecFundingHtml(funding, { includeConstructionCharge = true } = {}) {
  if (!funding) return '';
  const shortfall = buildingDecShortfallMessage(funding);
  const figures = [['Required stake', funding.minimum], ['Already staked', funding.staked],
    ['To stake', funding.top_up], ['Wallet balance', funding.available]];
  if (includeConstructionCharge && funding.construction_dec) figures.push(['Construction charge', funding.construction_dec]);
  return `<section class="ws-building-funding${funding.ready ? '' : ' is-short'}"${funding.ready ? '' : ' role="alert"'}>`
    + '<h4>DEC plot stake</h4>'
    + `<dl>${figures.map(([label, value]) => `<div><dt>${label}</dt><dd>${decAmount(value)} DEC</dd></div>`).join('')}</dl>`
    + (shortfall ? `<strong>${shortfall}</strong>` : funding.top_up === 0 && !funding.construction_dec ? '<small>No additional DEC required.</small>' : '') + '</section>';
}
export function buildingCostEntries(target, terrain) {
  const biomes = target?.construction?.cost_per_biome || [];
  return (biomes.find(entry => entry.biome.toLowerCase() === String(terrain || '').toLowerCase())
    || biomes.find(entry => entry.biome === 'Default'))?.construction_cost || [];
}

export function buildingMaterialFundingHtml(items, blockers = [], { compact = false } = {}) {
  if (!items?.length && !blockers.length) return '';
  const risks = blockers.map(message => `<li>${esc(message)}</li>`).join('');
  return `<div class="ws-building-material-funding"><ul class="ws-building-costs">${(items || []).map(item => {
    const symbol = item.symbol;
    const label = symbol === 'BIB' ? 'Building in a Box' : symbol === 'TC' ? 'Time Crystals' : buildingItemLabel(symbol);
    const art = workOrderIconHtml(symbol);
    const short = item.shortfall > 0;
    const available = compact && item.shortfall === 0;
    const state = short || (!compact && item.shortfall === null) ? 'is-short' : available ? 'is-available' : '';
    const hideShortfall = compact && short && (symbol === 'BLUEPRINT' || BLUEPRINT_SYMBOL.test(symbol));
    const showSource = item.source && (!compact || item.source !== 'region');
    const warning = item.shortfall === null ? 'Balance unavailable'
      : short ? `Need ${amount(item.shortfall)} more` : '';
    const availability = warning ? ` <strong${hideShortfall ? ' class="sr-only"' : ''}>${esc(warning)}</strong>`
      : available ? ' <span class="sr-only">Available</span>' : '';
    return `<li${state ? ` class="${state}"` : ''}>${art}<span><b>${amount(item.required)} ${esc(label)}</b>${showSource ? ` <small>${item.source === 'region' ? 'Region' : 'Wallet'}</small>` : ''}${availability}</span></li>`;
  }).join('')}${risks ? `</ul><ul class="ws-building-blockers" role="alert">${risks}` : ''}</ul></div>`;
}

export function buildingPick(row) {
  const pick = picks.get(row?.deed_uid);
  if (pick && row.planned_building !== pick) applyPlan(row, pick); // a refreshed row keeps the plan
  return pick || row?.building || null;
}
export function setBuildingPick(row, name, level) {
  const target = row?.building_targets?.find(x => x.name === name && x.level === Number(level));
  if (!target) return false;
  picks.set(row.deed_uid, target);
  previews.set(row.deed_uid, target);
  applyPlan(row, target);
  return true;
}
// The board columns follow the plan: a building has no harvest, eats its food per PP of effort and stakes
// a flat 50,000 DEC (less Dark Discount) in the plot itself.
function applyPlan(row, target) {
  if (!row.__l199Original) row.__l199Original = { dec: row.dec, grain_cost_per_hour: row.grain_cost_per_hour, work_per_hour: row.work_per_hour, capacity: row.capacity };
  if (row.capacity) row.capacity = { ...row.capacity, display: `${target.slots_used}/${target.slots_total}` };
  row.planned_building = target;
  row.dec = { ...(row.dec || {}), committed: target.dec_stake, needed: target.dec_stake, in_use: target.dec_stake, shortfall: 0, source: 'building_plot_stake' };
  row.grain_cost_per_hour = target.food_per_hour;
  row.work_per_hour = null;
}
export function clearBuildingPick(row) {
  picks.delete(row.deed_uid);
  previews.delete(row.deed_uid);
  if (row.__l199Original) Object.assign(row, row.__l199Original);
  delete row.__l199Original;
  delete row.planned_building;
}
export function buildingPreview(row) { return previews.get(row?.deed_uid) || null; }
export function clearBuildingPreview(row) { previews.delete(row?.deed_uid); }
export function planningBuildingPreview(row) { return planningPreviews.get(row?.deed_uid) || null; }
export function clearPlanningBuildingPreview(row) { planningPreviews.delete(row?.deed_uid); }
export function plannedBuilding(row) { return picks.get(row?.deed_uid) || null; }
function previewTarget(row, name, level) {
  const target = row?.building_targets?.find(x => x.name === name && x.level === Number(level));
  return target || null;
}
export function previewBuildingPick(row, name, level) {
  const target = previewTarget(row, name, level);
  if (!target) return false;
  previews.set(row.deed_uid, target);
  return true;
}
export function previewPlanningBuildingPick(row, name, level) {
  const target = previewTarget(row, name, level);
  if (!target) return false;
  planningPreviews.set(row.deed_uid, target);
  return true;
}

const ICON = {
  GRAIN: 'grain.png', WOOD: 'wood_200.webp', STONE: 'stone_200.webp', AURA: 'aura_200.webp', ESSENCE: 'essence_200.webp',
  'Planks': 'plank_200.webp', 'Iron Bars': 'ibar_200.webp', 'Tin Bars': 'tbar_200.webp', 'Copper Bars': 'cbar_200.webp',
  'Rhodium Bars': 'rbar_200.webp', 'Vanadium Bars': 'vbar_200.webp', 'Trifoil Shards': 'trifoil_200.webp',
  'Iron Ore': 'iron_200.webp', 'Tin Ore': 'tin_200.webp', 'Copper Ore': 'copper_200.webp', 'Rhodium Ore': 'rhodium_200.webp', 'Vanadium Ore': 'vanadium_200.webp',
};
const SYMBOL_ICON = { LATHEMEAL: 'lathemeal', BREAD: 'bread', FROXMASH: 'froxmash', STEW: 'stew', PIE: 'pie', DREIDAK: 'dreidak', KARNMIX: 'karnmix',
  QUARTZ: 'quartz', LIMESTONE: 'limestone', GRANITE: 'granite', SANDSTONE: 'sandstone', HEMATITE: 'hematite', OBSIDIAN: 'obsidian', BASALT: 'basalt',
  VIRTULIUM: 'virtulium', SEED: 'seed', SPARKSTONE: 'sparkstone', STORM: 'storm', SOUL: 'soul', HELIO: 'helio', ESSENCE: 'essence' };
const MAGICAL_BY_LABEL = { 'Virtulium': 'VIRTULIUM', 'Ulana Seeds': 'SEED', 'Sparkstone': 'SPARKSTONE', 'Bottled Storms': 'STORM',
  'Reclaimed Souls': 'SOUL', 'Heliostones': 'HELIO' };

function icon(file) {
  return file ? `<img class="l199-ing-icon" src="${ASSET_BASE}/resources/${file}" alt="" aria-hidden="true">` : '';
}
function symbolIcon(symbol) { return symbol === 'GRAIN' ? icon('grain.png') : SYMBOL_ICON[symbol] ? icon(`${SYMBOL_ICON[symbol]}_200.webp`) : ''; }
function amount(value) { return num(value, Number(value) % 1 ? 2 : 0); }
function part(value, label, iconHtml = '') { return `<span class="l199-ing">${esc(amount(value))} ${iconHtml}${esc(label)}</span>`; }

// One work-order input as shown on the plot: affinity names resolved, never a placeholder column title.
function ingredientHtml(key, value, target, recipe) {
  if (key === 'Elemental Food' || key === 'Food (Grain)') {
    return part(recipe.food_per_unit, `${target.food_label} (food)`, symbolIcon(target.food_symbol));
  }
  if (key === 'Elemental Stone') return part(value.replace(/,/g, ''), target.stone_label, symbolIcon(target.stone_symbol));
  if (key === 'Magical Resource') {
    if (value.includes('each of the 6')) {
      return `<span class="l199-ing">0.1 each: ${Object.values(MAGICAL_BY_LABEL).map(symbolIcon).join('')}</span>`;
    }
    if (value.startsWith('1 (none')) return target.affinity === 'Neutral' ? '' : part(1, target.magical_label, symbolIcon(target.magical_symbol));
    const [qty, ...rest] = value.split(' ');
    const label = rest.join(' ');
    return part(qty, label, symbolIcon(MAGICAL_BY_LABEL[label]));
  }
  if (key === 'Essence') {
    const v = value.includes('neutral affinity') ? (target.affinity === 'Neutral' ? '0.2' : '0.1') : value;
    return part(v, 'Essence', symbolIcon('ESSENCE'));
  }
  if (key === 'Ore') {
    const [qty, ...rest] = value.split(' ');
    const label = rest.join(' ');
    return part(qty, label, icon(ICON[label]));
  }
  const iconFile = ICON[key] || ICON[key.toUpperCase()];
  return part(value.replace(/,/g, ''), tokenLabel(key), icon(iconFile));
}

export function durationText(hours) {
  if (hours == null || !Number.isFinite(hours)) return '—';
  const seconds = hours * 3600;
  if (seconds < 90) return `${num(seconds, seconds < 10 ? 1 : 0)} s`;
  if (seconds < 3600) return `${num(seconds / 60, 1)} min`;
  if (hours < 48) return `${Math.floor(hours)} h ${Math.round((hours % 1) * 60)} min`;
  return `${num(hours / 24, 1)} days`;
}

// Item symbols from the shipped building config; keep wire values out of the window.
const BUILDING_ITEM_NAMES = {
  TC: 'Time Crystal', PASH: 'Phoenix Ash', FLUX: 'Capacity Flux', FT: 'Fortune Ticket',
  AM: 'Auction Mark', CINDER: 'Cinder', WAGONKIT: 'Wagon Kit', MIDNIGHTPOT: 'Midnight Potion',
  LUSTROUS: 'Lustrous Potion', POLYMORPH: 'Polymorph Potion',
  UNBIND_CA_C: 'Unbinding Scroll (C)', UNBIND_CA_R: 'Unbinding Scroll (R)',
  UNBIND_CA_E: 'Unbinding Scroll (E)', UNBIND_CA_L: 'Unbinding Scroll (L)',
  'PERMIT.AL': 'Aura Lab III', // the game shows it as the level 3 Aura Lab blueprint
};
export const BLUEPRINT_SYMBOL = /^(DISPENSARY|ASSEMBLY|AURA|MILL|SAWMILL|FOUNDRY|FURNACE|TOWER)\.L([1-5])$/;
const ROMAN = ['', 'I', 'II', 'III', 'IV', 'V'];
// A blueprint is named after its building and level, for example "Mill II"; its icon shows that it is a blueprint.
export function buildingItemLabel(symbol) {
  if (BUILDING_ITEM_NAMES[symbol]) return BUILDING_ITEM_NAMES[symbol];
  const blueprint = BLUEPRINT_SYMBOL.exec(symbol);
  if (blueprint) return `${{ DISPENSARY: 'Arcane Dispensary', ASSEMBLY: 'Artifice Assembly', AURA: 'Aura Lab', MILL: 'Mill', SAWMILL: 'Sawmill', FOUNDRY: 'Foundry', FURNACE: 'Blast Furnace', TOWER: 'Runology Tower' }[blueprint[1]]} ${ROMAN[blueprint[2]]}`;
  return tokenLabel(symbol);
}
export function buildingOrderOptionLabel(symbol, name) {
  return BLUEPRINT_SYMBOL.test(symbol) ? buildingItemLabel(symbol) : name;
}
export function buildingOutputSymbols(building) {
  const available = Object.keys(building?.order_recipes || {});
  if (building?.can_specialize) {
    const chosen = Array.isArray(building.specializations) ? building.specializations : [];
    return [...new Set(chosen)].filter(symbol => !available.length || available.includes(symbol));
  }
  if (available.length) return available;
  return [...new Set((building?.orders || [])
    .filter(recipe => recipe.level == null || recipe.level <= building.level)
    .map(buildingRecipeSymbol).filter(Boolean))];
}

export function buildingMakesHtml(target) {
  if (!target) return '';
  if (target.can_specialize) return '<div class="worksite-tile-makes">Makes: refined resources it specializes in — choose 1 at level 1, one more each level (5 at level 5)</div>';
  const names = (target.orders || []).filter(recipe => recipe.level == null || recipe.level <= target.level).map(recipe => recipe.name);
  return names.length ? `<div class="worksite-tile-makes">Makes: ${names.slice(0, 4).map(esc).join(', ')}${names.length > 4 ? `, +${names.length - 4} more` : ''}</div>` : '';
}
export function worksiteProducesHtml(tile) {
  if (!tile) return '';
  if (tile.ore_mix) return '<div class="worksite-tile-makes">Produces: five ores, random split each harvest</div>';
  if (tile.rate?.kind === 'pool_share') return '<div class="worksite-tile-makes">Produces: SPS (pool share)</div>';
  const symbol = /^([a-z]+)\/hr$/i.exec(tile.rate?.unit || '')?.[1];
  const path = symbol && tokenIcon(symbol);
  return path ? `<div class="worksite-tile-makes">Produces: <img class="l199-ing-icon" src="${esc(path)}" alt="">${esc(tokenLabel(symbol))}</div>` : '';
}
export function worksiteGroupsHtml(worksites, buildings, current = '') {
  const group = (title, description, tiles) => tiles ? `<div class="ws-option-group"><div class="sr-only"><h4>${title}</h4><p>${description}</p></div>${tiles}</div>` : '';
  return `<div class="worksite-tile-grid">${current}`
    + group('Worksites', 'Harvest one resource every hour into the region.', worksites)
    + group('Buildings', 'Make refined resources or items from work orders you place.', buildings)
    + '</div>';
}
export function specializationHtml(target, choices, selected = '') {
  if (!target) return '';
  if (!target.can_specialize) return '';
  return `<section class="ws-specialization"><h4>Add a production resource</h4><p id="ws-specialization-explanation">Choose one additional output. This choice is permanent.</p>`
    + `<div class="ws-select-field"><select data-building-specialization aria-label="Choose a production resource" aria-describedby="ws-specialization-explanation"${choices.length ? '' : ' disabled'}><option value="">${choices.length ? 'Choose a resource' : 'No resources available'}</option>${choices.map(recipe => `<option value="${esc(recipe.symbol)}"${recipe.symbol === selected ? ' selected' : ''}>${esc(recipe.name)}</option>`).join('')}</select></div>`
    + `<div class="ws-specialization-summary" data-specialization-summary>${specializationSummaryHtml(target, selected)}</div></section>`;
}
const RECIPE_SYMBOL_BY_NAME = new Map([
  ...Object.entries(resourceFieldMap('label')).map(([symbol, name]) => [name, symbol.toUpperCase()]),
  ...Object.entries(BUILDING_ITEM_NAMES).map(([symbol, name]) => [name, symbol]),
]);

export function buildingRecipeSymbol(recipe) {
  return recipe.symbol || recipe.output_symbol || RECIPE_SYMBOL_BY_NAME.get(recipe.name);
}

function constructionHtml(target, clean = false) {
  const build = target.construction || {};
  const parts = [];
  for (const [k, v] of Object.entries(build)) {
    // Static level metadata is not an upgrade ingredient. Rendering it as a
    // number produced "NaN cost_per_biome" when the biome list was absent.
    if (k === 'level' || k === 'Production Points (PP)' || k.includes('_') || typeof v !== 'number' || !Number.isFinite(v) || v === 0) continue;
    if (k === 'Elemental Food') parts.push(part(v, target.construction_food_label, symbolIcon(target.construction_food_symbol)));
    else if (k === 'Elemental Stone') parts.push(part(v, target.stone_label, symbolIcon(target.stone_symbol)));
    else if (k === 'DEC') parts.push(`<span class="l199-ing">${esc(amount(v))} <img class="l199-ing-icon" src="${ASSET_BASE}/land/token-dec.png" alt="" aria-hidden="true">DEC</span>`);
    else parts.push(part(v, clean && k === 'Permit Item (PERMIT.AL)' ? 'Aura Lab Permit' : k, icon(ICON[k])));
  }
  return parts.join('');
}

export function buildingConstructionHtml(target, terrain, { compact = false } = {}) {
  const build = target.construction || {};
  const entries = buildingCostEntries(target, terrain);
  const blueprint = entries.find(item => BLUEPRINT_SYMBOL.test(item.symbol));
  const costs = entries.length ? entries.filter(item => !BLUEPRINT_SYMBOL.test(item.symbol)).map(item => {
    const label = buildingItemLabel(item.symbol);
    const path = tokenIcon(item.symbol);
    return part(item.qty, label, path ? `<img class="l199-ing-icon" src="${esc(path)}" alt="">` : '');
  }).join('') : constructionHtml(target, true);
  if (compact) {
    const pp = build.construction_pp_required ?? build['Production Points (PP)'];
    return `<section class="ws-construction is-summary"><h4>Construction materials</h4>
      <div class="l199-inputs">${pp == null ? '' : part(pp, 'Construction PP')}${blueprint ? part(blueprint.qty, buildingItemLabel(blueprint.symbol), workOrderIconHtml(blueprint.symbol)) : ''}${costs}</div></section>`;
  }
  return `<section class="ws-construction"><h4>Construction cost to reach level ${target.level} · ${esc(terrain || 'this biome')}</h4>`
    + `<p>${num(build.construction_pp_required ?? build['Production Points (PP)'], 0)} construction PP required for this level.</p>`
    + (blueprint ? `<div class="ws-blueprint"><b>Blueprint</b><div class="l199-inputs">${part(blueprint.qty, buildingItemLabel(blueprint.symbol), workOrderIconHtml(blueprint.symbol))}</div></div>` : '')
    + `<div class="ws-materials-label">Required materials from this plot’s region</div><div class="l199-inputs">${costs}</div></section>`;
}

export function buildingRecipeInputsHtml(target, recipe) {
  if (!target || !recipe) return '';
  return Object.entries(recipe.inputs || {}).map(([k, v]) => ingredientHtml(k, v, target, recipe)).filter(Boolean).join('');
}
export function specializationSummaryHtml(target, symbol) {
  const recipe = (target.orders || []).find(item => buildingRecipeSymbol(item) === symbol);
  if (!recipe) return '';
  const perHour = recipe.units_per_hour == null ? '—' : num(recipe.units_per_hour, recipe.units_per_hour < 10 ? 2 : 0);
  return `<details class="ws-specialization-recipe"><summary><b>${esc(recipe.name)}</b> recipe</summary>
    <div class="l199-inputs">${buildingRecipeInputsHtml(target, recipe)}</div>
    <span>${num(recipe.effort_pp, 0)} effort PP · ${esc(perHour)} units/hour</span></details>`;
}

export function buildingFactsHtml(target, { compact = false, liveBuilding = target } = {}) {
  if (!target || target.level === '?') return ''; // level unknown: no figures to state
  const pp = target.pp_per_hour;
  const art = compact ? null : buildingArtPath(target.name, target.level);
  const available = new Set(compact ? [] : buildingOutputSymbols(liveBuilding));
  const recipes = (target.orders || []).map(recipe => {
    const symbol = buildingRecipeSymbol(recipe);
    return { recipe, symbol, availableHere: available.has(symbol) };
  }).sort((a, b) => Number(b.availableHere) - Number(a.availableHere));
  const orders = recipes.map(({ recipe, symbol, availableHere }) => {
    const inputs = buildingRecipeInputsHtml(target, recipe);
    const perHour = recipe.units_per_hour == null ? '—' : num(recipe.units_per_hour, recipe.units_per_hour < 10 ? 2 : 0);
    const icon = workOrderIconHtml(symbol || '', 'l199-output-icon');
    return `<tr${availableHere ? ' class="is-available-output"' : ''}><th scope="row"><span class="l199-output-name">${icon}<span>${esc(recipe.name)}${recipe.level > 1 ? ` <small>L${recipe.level}</small>` : ''}${availableHere ? '<small class="l199-output-available">Available here</small>' : ''}</span></span></th><td>${num(recipe.pp, 0)} → <b>${num(recipe.effort_pp, 0)}</b> PP</td><td>${esc(durationText(recipe.hours))}</td><td><b>${esc(perHour)}</b></td><td><div class="l199-inputs">${inputs}</div></td></tr>`;
  }).join('');
  const discountPct = num(target.discount * 100, 0);
  const foodPerEffort = target.food_per_effort_pp;
  const ppLine = pp == null ? 'not loaded yet'
    : `${num(target.base_pp_used, 0)} Base PP (capped at ${num(target.cap, 0)})${target.boost !== 1 ? ` × ${num(target.boost, 2)} boosts` : ''}${target.pp_source === 'workers' ? ' with each worker\'s terrain modifier' : ''} = <b>${num(pp, 0)} PP/hour</b>`;
  if (compact) return `<div class="l199-building-metrics">
    <span><b>${num(pp, 0)}</b> PP/hour</span><span><b>${target.slots_used ?? '—'}/${target.slots_total ?? '—'}</b> worker slots</span>
    <span><b>${target.queue_slots ?? '—'}</b> queue slots</span><span><b>${esc(target.foreman || 'None')}</b> foreman</span>
    <span><b>${num(target.cap, 0)}</b> Base PP cap</span><span><b>−${discountPct}%</b> work-order PP</span>
    <span><b>${num(target.food_per_hour, 2)}</b> ${esc(target.food_label || 'Food')}/hour</span></div>`
    + `<details class="ws-building-calculation"><summary>Production and work-order costs</summary><p>${ppLine}.</p><div class="l199-building-table-scroll"><table><thead><tr><th>Work order (1 unit)</th><th>Table → effort</th><th>Time</th><th>Units/hour</th><th>Paid upfront per unit</th></tr></thead><tbody>${orders}</tbody></table></div></details>`;
  return `<section class="l199-building-facts" aria-label="${esc(target.name)} level ${target.level} calculation">`
    + `<header class="l199-building-head">${art ? `<img class="l199-building-art" src="${art}" alt="">` : ''}<div><h3>${esc(target.name)} · level ${target.level} <small>${esc(target.affinity)} affinity</small></h3>`
    + `<div class="l199-building-metrics">`
    + `<span><b>${target.slots_used}/${target.slots_total}</b> worker slots</span>`
    + `<span><b>${num(target.cap, 0)}</b> Base PP cap</span>`
    + `<span><b>${pp == null ? '—' : num(pp, 0)}</b> PP/hour</span>`
    + `<span><b>${target.foreman ? esc(target.foreman) : 'None'}</b> foreman</span>`
    + `<span><b>${target.queue_slots}</b> queue slots</span>`
    + `<span><b>−${discountPct}%</b> work-order PP</span>`
    + `<span><b>${target.food_per_hour == null ? '—' : num(target.food_per_hour, 2)}</b> ${symbolIcon(target.food_symbol)}${esc(target.food_label)}/hour</span>`
    + `<span><b>${num(target.dec_stake, 0)}</b> DEC plot stake</span>`
    + `</div></div></header>`
    + `<div class="l199-building-table-scroll"><table><thead><tr><th>Work order (1 unit)</th><th>Table → effort</th><th>Time</th><th>Units/hour</th><th>Paid upfront per unit</th></tr></thead><tbody>${orders}</tbody></table></div>`
    + `<ul class="l199-building-math">`
    + `<li>Base PP cap = min(level ${target.level} cap ${num(target.level_cap, 0)}, foreman cap ${num(target.foreman_cap, 0)}) = ${num(target.cap, 0)}.${target.foreman ? '' : ' No owned foreman: 0 PP.'}</li>`
    + `<li>Production: ${ppLine}. Plot rarity gives no boost to a building; Runi cannot work here.</li>`
    + `<li>Food: ${target.food_per_pp} ${esc(target.food_label)} per table PP${target.discount ? `; the −${discountPct}% discount cuts effort, not food, so ${num(foodPerEffort, 5)} per PP of effort` : ''}${target.food_discount ? ` (Rationing ${num(target.food_discount * 100, 0)}%)` : ''} → ${target.food_per_hour == null ? '—' : num(target.food_per_hour, 2)} ${esc(target.food_label)}/hour while orders run. Paid upfront with each order.</li>`
    + `<li>DEC: 50,000 staked into this plot${target.dec_discount ? ` less ${num(target.dec_discount * 100, 0)}% Dark Discount` : ''} = ${num(target.dec_stake, 0)} DEC (same at every level, returned when the building goes).</li>`
    + `</ul>`
    + `</section>`;
}

