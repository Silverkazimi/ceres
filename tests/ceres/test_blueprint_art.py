from pathlib import Path

from .vm_context import run_in_module_context


def test_blueprint_art_uses_official_image_for_each_level():
    static = Path(__file__).resolve().parents[2] / "ceres/static"
    run_in_module_context(r"""
      const source = level => `https://d36mxiodymuqjm.cloudfront.net/website/icons/img_blueprint_lvl-${level}_250.webp`;
      const buildings = ['DISPENSARY', 'ASSEMBLY', 'AURA', 'MILL', 'SAWMILL', 'FOUNDRY', 'FURNACE', 'TOWER'];
      for (let level = 1; level <= 5; level++) {
        for (const building of buildings) {
          const icon = workOrderIconHtml(`${building}.L${level}`, 'recipe-image');
          if (!icon.includes(`src="${source(level)}"`) || !icon.includes('class="recipe-image"')) {
            throw Error(`Wrong blueprint image for ${building} level ${level}: ${icon}`);
          }
        }
      }
      const target = { level: 3, construction: { construction_pp_required: 1000000, cost_per_biome: [
        { biome: 'Default', construction_cost: [{ qty: 1, symbol: 'TOWER.L3' }] },
      ] } };
      for (const compact of [false, true]) {
        if (!buildingConstructionHtml(target, 'Plains', { compact }).includes(source(3))) {
          throw Error('Construction materials must show the exact blueprint image');
        }
      }
      if (!workOrderIconHtml('BLUEPRINT').includes(source(1)) || BLUEPRINT_ICON_SRC !== source(1)) {
        throw Error('Generic blueprint groups must use official artwork');
      }
    """, entry=static / "building-preview.js")
