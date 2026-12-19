// Use the building's level and biome table. Food can also appear as a material.
export function orderCosts(building, terrain, symbol, quantity, crystals) {
  if (!Number.isSafeInteger(quantity) || quantity < 1 || !Number.isSafeInteger(crystals) || crystals < 0) return null;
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
  add(recipe.food_symbol, recipe.food_required * quantity * Math.max(0, 1 + (building.food_discount ?? 0)));
  if (crystals) add('TC', crystals);
  return totals;
}
