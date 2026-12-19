import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const source = fs.readFileSync('ceres/static/wallet-lp.js', 'utf8');
const context = vm.createContext({ console, localStorage: { getItem: () => null }, window: {} });
const imports = new Map();
for (const match of source.matchAll(/import\s*\{([^}]+)\}\s*from\s*['"]([^'"]+)['"]/g)) {
  const names = imports.get(match[2]) || new Set();
  match[1].split(',').forEach(name => names.add(name.trim().split(/\s+as\s+/)[0]));
  imports.set(match[2], names);
}
const values = {
  esc: value => String(value), tokenLabel: value => value,
  tokenIcon: () => null, regionLabel: value => value,
  resourceSymbolsWhere: flag => flag === 'soulbound' ? ['RESEARCH', 'AURA'] : ['GRAIN', 'WOOD', 'STONE', 'IRON'],
  walletReady: () => false, walletControlsHtml: () => '',
};
const module = new vm.SourceTextModule(source, { context });
const deps = new Map();
await module.link(name => {
  if (!deps.has(name)) deps.set(name, new vm.SyntheticModule([...imports.get(name)], function () {
    for (const key of imports.get(name)) this.setExport(key, values[key] || (() => ''));
  }, { context }));
  return deps.get(name);
});
await module.evaluate();
const { swapHtml } = module.namespace;
const wallet = {
  account: { DEC: 100 },
  swap: { symbols: ['DREIDAK', 'IBAR'], directions: ['swap_sell', 'swap_buy'], signing_enabled: false },
  regions: [{ region_uid: 'PR-CEF-65', balances: { DREIDAK: 10, IBAR: 1, RESEARCHP: 5, BLUEPRINT: 2 } }],
  resources: ['DREIDAK', 'IBAR', 'RESEARCHP', 'BLUEPRINT', 'RESEARCH'],
};
for (const symbol of ['DREIDAK', 'IBAR']) {
  const html = swapHtml(symbol, wallet, 'sample01');
  assert.match(html, /data-lp-direction="sell"/);
  assert.match(html, /data-dec="lp:swap"/);
}
for (const symbol of ['RESEARCHP', 'BLUEPRINT']) {
  const html = swapHtml(symbol, wallet, 'sample01');
  assert.match(html, /No DEC liquidity pool is available/);
  assert.doesNotMatch(html, /data-dec="lp:swap"/);
}
assert.equal(swapHtml('RESEARCH', wallet, 'sample01'), '');
