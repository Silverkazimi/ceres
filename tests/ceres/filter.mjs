// Exercise the filter functions directly from board.js with a small DOM and synthetic plot rows.
import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';

const source = fs.readFileSync('ceres/static/board.js', 'utf8');
function functionSource(name) {
  const start = source.indexOf(`function ${name}(`);
  assert.notEqual(start, -1, `${name} exists in board.js`);
  const brace = source.indexOf('{', start);
  let depth = 0;
  for (let i = brace; i < source.length; i++) {
    if (source[i] === '{') depth++;
    if (source[i] === '}' && --depth === 0) return source.slice(start, i + 1);
  }
  throw new Error(`Unclosed ${name}`);
}
const registry = await import('../../ceres/static/resources.js');
const resources = registry.CERES_RESOURCES;
const buildings = ['Arcane Dispensary', 'Artifice Assembly', 'Aura Lab', 'Sawmill', 'Blast Furnace', 'Runology Tower', 'Foundry', 'Mill'];
const plots = [
  { plot: '1-1-1', plot_status: 'occupied', resource: 'VIRTULIUM' },
  { plot: '1-1-2', plot_status: 'occupied', building: { name: 'Mill' } },
];
const selects = new Map();
function el(id) {
  if (!selects.has(id)) selects.set(id, { options: [], dataset: {}, value: '', checked: false,
    appendChild(o) { this.options.push(o); o.remove = () => this.options.splice(this.options.indexOf(o), 1); },
    get selectedOptions() { return this.options.filter(o => o.selected); } });
  return selects.get(id);
}
const document = { documentElement: { dataset: { land199: 'true' } }, getElementById: el,
  createElement: () => ({ value: '', textContent: '', selected: false }) };
const context = vm.createContext({ document, BOARD: { plots }, CERES_RESOURCES: resources, LAND199_BUILDINGS: buildings,
  populateRegionOptions() {}, orderRarityOptions() {}, populateBadgeOptions() {}, restoreBoardFilterChoices() {},
  boardFilterLabel: value => value, boardFilterValues: id => el(id).options.filter(o => o.selected).map(o => o.value),
  boardPlanningViewRow: row => row, stagedWorksitePresentation: () => null, rowHasBadge: () => false, plotRegion: () => '',
  S: { CERES_NAV_INCLUDE: null }, plotHasStagedChange: () => false });
vm.runInContext(`${functionSource('populateFilterOptions')}\n${functionSource('rowBuilding')}\n${functionSource('filterWorksiteName')}\n${functionSource('matchesFilters')}`, context);
context.populateFilterOptions();
const expected = [...resources.filter(r => r.worksite_name && !['RESEARCH', 'AURA'].includes(r.symbol)).map(r => r.worksite_name),
  'Mill', 'Sawmill', 'Foundry', 'Blast Furnace', 'Runology Tower', 'Aura Lab', 'Artifice Assembly', 'Arcane Dispensary'];
assert.deepEqual(el('resource-filter').options.map(o => o.textContent), expected);
assert.equal(el('status-filter').options.some(o => expected.includes(o.textContent)), false);
function selected(value) { for (const o of el('resource-filter').options) o.selected = o.value === value; }
selected('VIRTULIUM');
assert.equal(context.matchesFilters(plots[0]), true);
assert.equal(context.matchesFilters({resource: 'STONE'}), false);
assert.equal(context.matchesFilters({worksite_type: 'Sky Nimbus', resource: 'STONE'}), true);
assert.equal(context.matchesFilters({worksite: 'Sky Nimbus'}), true);
assert.equal(context.matchesFilters({resource: 'VIRTULIUM', building: {name: 'Mill'}}), false);
selected('Mill');
assert.equal(context.matchesFilters(plots[1]), true);
assert.equal(context.matchesFilters({worksite_type: 'Mill', resource: 'GRAIN'}), true);
assert.equal(context.matchesFilters({building: {name: 'Foundry'}}), false);
assert.equal(context.matchesFilters({planned_building: {name: 'Mill'}, resource: 'GRAIN'}), true);
// The row carries its building also while that is being built or upgraded.
const upgrading = { plot: '41-8-61', plot_status: 'natural', is_construction: true, resource: null, building: { name: 'Runology Tower', level: 3 } };
selected('Runology Tower');
assert.equal(context.matchesFilters(upgrading), true);
assert.equal(context.matchesFilters({ ...upgrading, is_construction: false }), true);
assert.equal(context.matchesFilters({ ...upgrading, building: null }), false);
selected('Mill');
assert.equal(context.matchesFilters(upgrading), false);
const planned = { ...upgrading, building: null, planned_structure: 'GRAIN', worksite_type: 'Grain Farm', resource: 'GRAIN' };
selected('GRAIN');
assert.equal(context.matchesFilters(planned), true);
selected('Runology Tower');
assert.equal(context.matchesFilters(planned), false);
selected(null);
for (const o of el('status-filter').options) o.selected = o.value === 'building';
assert.equal(context.matchesFilters(upgrading), true);
for (const o of el('status-filter').options) o.selected = o.value === 'worksite';
assert.equal(context.matchesFilters(upgrading), false);
for (const o of el('status-filter').options) o.selected = false;
selected('GRAIN');
assert.equal(context.matchesFilters({resource: 'GRAIN'}), true);
assert.equal(context.matchesFilters({resource: 'GRAIN', building: {name: 'Mill'}}), false);
selected('Aura Lab');
assert.equal(context.matchesFilters({building: {name: 'Aura Lab'}}), true);
assert.equal(context.matchesFilters({resource: 'AURA'}), false);
context.populateFilterOptions();
assert.deepEqual(el('resource-filter').options.map(o => o.textContent), expected);
selects.clear(); document.documentElement.dataset.land199 = 'false';
context.populateFilterOptions();
assert.deepEqual(el('resource-filter').options.map(o => o.textContent), resources.filter(r => r.worksite_name && r.kind !== 'magical').map(r => r.worksite_name));
console.log('named Worksite options, independent Type, matching and both switch states passed');
