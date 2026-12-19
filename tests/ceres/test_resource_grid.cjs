const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.resolve(__dirname, '..', '..');
const staticDir = path.join(root, 'ceres', 'static');
// RESOURCE_ORDER now comes from the generated resource registry (resources.js), loaded first.
const strip = name => fs.readFileSync(path.join(staticDir, name), 'utf8')
  .replace(/^import .*;$/gm, '')
  .replace(/^export /gm, '');
const source = `${strip('resources.js')}\n${strip('harvest-resources.js')}`;
const context = {
  module: { exports: {} },
  Number,
  Object,
  Set,
  String,
  esc: value => String(value),
  fmt2: value => Number(value).toFixed(2),
  tokenIcon: () => '',
  tokenLabel: key => ({ GRAIN: 'Grain', WOOD: 'Wood', STONE: 'Stone', IRON: 'Iron' }[key] || key),
};
vm.runInNewContext(`${source}\nmodule.exports = { harvestResourceColumns, resourcePairStartsVisualRow };`, context);
const { harvestResourceColumns, resourcePairStartsVisualRow } = context.module.exports;

function check(id, fn) {
  fn();
  process.stdout.write(`PASS ${id}\n`);
}

function pair(html, key, nextKey = null) {
  const start = html.indexOf(`data-resource="${key}"`);
  assert.notEqual(start, -1, `${key} pair missing`);
  const end = nextKey ? html.indexOf(`data-resource="${nextKey}"`, start) : html.length;
  return html.slice(start, end);
}

check('IR8030-shared-keys-do-not-materialize-impossible-grain', () => {
  const html = harvestResourceColumns({ IRON: 5, GRAIN: 0 }, {}, { sharedKeys: ['GRAIN', 'IRON'] });
  assert.match(html, /data-resource="IRON"/);
  assert.doesNotMatch(html, /data-resource="GRAIN"/);
  assert.doesNotMatch(html, /Grain/);
});

check('S15990-cost-only-resource-has-debit-without-received-zero', () => {
  const html = harvestResourceColumns({ IRON: 5, GRAIN: 0 }, { GRAIN: 3, WOOD: 0 }, { sharedKeys: ['GRAIN', 'WOOD', 'IRON'] });
  const grain = pair(html, 'GRAIN', 'IRON');
  assert.match(grain, /hm-resource-debit/);
  assert.doesNotMatch(grain, /hm-resource-credit/);
  assert.doesNotMatch(html, /data-resource="WOOD"/);
});

check('IR8030-pending-known-zero-keeps-skeleton-semantics', () => {
  const html = harvestResourceColumns({ GRAIN: 0 }, { GRAIN: 0 }, { pending: true });
  assert.match(html, /data-resource="GRAIN"/);
  assert.match(html, /hm-resource-credit/);
  assert.match(html, /hm-resource-debit/);
  assert.equal((html.match(/hm-skel is-num/g) || []).length, 2);
});

check('S15960-wrapped-row-start-is-geometry-based', () => {
  assert.equal(resourcePairStartsVisualRow(null, 20), true);
  assert.equal(resourcePairStartsVisualRow(20, 20), false);
  assert.equal(resourcePairStartsVisualRow(20, 20.9), false);
  assert.equal(resourcePairStartsVisualRow(20, 21.1), true);
});

check('S15960-shared-helper-is-mounted-and-reflow-synced-at-every-render-site', () => {
  const css = fs.readFileSync(path.join(staticDir, 'ceres.css'), 'utf8');
  const modal = fs.readFileSync(path.join(staticDir, 'harvest-modal.js'), 'utf8');
  const dec = fs.readFileSync(path.join(staticDir, 'regional-dec.js'), 'utf8');
  const receipt = fs.readFileSync(path.join(staticDir, 'harvest-results.js'), 'utf8');
  assert.match(css, /hm-resource-pair\.is-row-start \{ border-inline-start:0; \}/);
  for (const renderedSurface of [modal, dec]) {
    assert.match(renderedSurface, /syncHarvestResourceDividers\(panel\);/);
    assert.match(renderedSurface, /observeHarvestResourceDividers\(panel\);/);
  }
  assert.match(receipt, /harvestResourceColumns\(member\.received_by_token, member\.costs_by_token, \{ receipt: true \}\)/);
});
