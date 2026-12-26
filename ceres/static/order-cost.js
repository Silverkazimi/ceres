import { BLUEPRINT_SYMBOL } from './building-preview.js';

const MAX_ORDER_QUANTITY = 100000;
const CLAIM_TAX = 10;
const TRANSPORT_FEE = 5;
const PERMILLE = 1000;

// Use hundredths so a target that the game can pay exactly does not round up.
export function orderYield(quantity, { targetNet = false, transported = false, blueprint = false, rentInt = 0 } = {}) {
  if (!Number.isFinite(quantity) || quantity <= 0 || quantity > MAX_ORDER_QUANTITY) return null;
  if (rentInt) return rentedYield(quantity, { targetNet, transported, blueprint, rentInt });
  if (blueprint) {
    const target = blueprintMilliunits(quantity);
    if (!target) return null;
    // The official quantity picker rounds a minimum-net target up to hundredths of gross.
    const gross = targetNet ? Math.max(1000, Math.ceil(target * 10 / (100 - CLAIM_TAX)) * 10) : target;
    if (gross < 1000 || gross > MAX_ORDER_QUANTITY * 1000) return null;
    const tax = Math.ceil(gross * CLAIM_TAX / 100);
    return { gross: gross / 1000, tax: tax / 1000, transport: 0, net: (gross - tax) / 1000 };
  }
  const transportRate = transported ? TRANSPORT_FEE : 0;
  const netRate = 100 - CLAIM_TAX - transportRate;
  const scaled = quantity * 100;
  const hundredths = Math.round(scaled);
  if (targetNet ? Math.abs(scaled - hundredths) > 1e-7 || !hundredths : !Number.isInteger(quantity)) return null;
  const gross = targetNet ? Math.ceil(hundredths / netRate) : quantity;
  if (gross > MAX_ORDER_QUANTITY) return null;
  return { gross, tax: gross * CLAIM_TAX / 100, transport: gross * transportRate / 100, net: gross * netRate / 100 };
}

// The minimum net amount that stands for an order of exactly this size, or null when none does.
export function minimumNetFor(gross, options = {}) {
  const result = orderYield(gross, options);
  if (!result) return null;
  const parts = options.blueprint ? 1000 : 100;
  const net = Math.floor(result.net * parts + 1e-6) / parts;
  return orderYield(net, { ...options, targetNet: true })?.gross === result.gross ? net : null;
}

// In a rented building the maintainer also takes `rentInt` thousandths of the output. Each share is rounded up to thousandths.
function rentedYield(quantity, { targetNet, transported, blueprint, rentInt }) {
  const target = blueprintMilliunits(quantity);
  if (!target || !Number.isSafeInteger(rentInt) || rentInt < 0) return null;
  const transportRate = transported && !blueprint ? TRANSPORT_FEE : 0;
  const split = gross => {
    const tax = Math.ceil(gross * CLAIM_TAX / 100);
    const transport = Math.ceil(gross * transportRate / 100);
    const rent = Math.ceil(gross * rentInt / PERMILLE);
    return { gross, tax, transport, rent, net: gross - tax - transport - rent };
  };
  const step = blueprint ? 10 : PERMILLE;
  let gross = target;
  if (targetNet) {
    const share = PERMILLE - (CLAIM_TAX + transportRate) * 10 - rentInt;
    if (share <= 0) return null;
    gross = Math.max(PERMILLE, Math.ceil(target * PERMILLE / share / step) * step);
    while (split(gross).net < target) gross += step; // rounding can take a last thousandth
  }
  if (gross < PERMILLE || gross > MAX_ORDER_QUANTITY * PERMILLE || (!blueprint && gross % PERMILLE)) return null;
  return Object.fromEntries(Object.entries(split(gross)).map(([key, value]) => [key, value / PERMILLE]));
}

function blueprintMilliunits(quantity) {
  const scaled = quantity * 1000;
  const rounded = Math.round(scaled);
  return rounded > 0 && Math.abs(scaled - rounded) <= 1e-7 ? rounded : null;
}

// Use the building's level and biome table. Food can also appear as a material.
export function orderCosts(building, terrain, symbol, quantity, crystals) {
  const blueprint = BLUEPRINT_SYMBOL.test(symbol);
  const validQuantity = blueprint ? quantity >= 1 && blueprintMilliunits(quantity) !== null : Number.isSafeInteger(quantity) && quantity > 0;
  if (!validQuantity || quantity > MAX_ORDER_QUANTITY || !Number.isSafeInteger(crystals) || crystals < 0) return null;
  const tables = building.recipes_per_biome || [];
  const table = tables.find(t => t.biome.toLowerCase() === String(terrain).toLowerCase())
    || tables.find(t => t.biome === 'Default');
  const recipe = building.order_recipes?.[symbol] ?? table?.recipes.find(r => r.output_symbol === symbol);
  if (!recipe) return null;
  const totals = new Map();
  function add(key, amount) {
    totals.set(key, (totals.get(key) || 0) + amount);
  }
  for (const input of recipe.inputs) add(input.symbol, input.qty * quantity);
  const foodFactor = blueprint ? 1 : Math.max(0, 1 + (building.food_discount ?? 0));
  add(recipe.food_symbol, recipe.food_required * quantity * foodFactor);
  if (crystals) add('TC', crystals);
  return totals;
}
