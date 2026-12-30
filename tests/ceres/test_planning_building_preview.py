"""Planning building choices must leave Live's per-deed preview untouched."""
from pathlib import Path
import subprocess


ROOT = Path(__file__).parents[2] / "ceres" / "static"


def test_planning_preview_is_independent_of_live_preview():
    source = (ROOT / "building-preview.js").read_text()
    stores = source[source.index("const picks = new Map()"):source.index("const ICON =")].replace("export ", "")
    script = f"""
      import assert from 'node:assert/strict';
      {stores}
      const live = {{name:'Mill', level:1}};
      const planning = {{name:'Foundry', level:1}};
      const row = {{deed_uid:'deed-1', building_targets:[live, planning]}};
      assert.equal(previewBuildingPick(row, 'Mill', 1), true);
      assert.equal(previewPlanningBuildingPick(row, 'Foundry', 1), true);
      assert.equal(buildingPreview(row), live);
      assert.equal(planningBuildingPreview(row), planning);
      clearPlanningBuildingPreview(row);
      assert.equal(planningBuildingPreview(row), null);
      assert.equal(buildingPreview(row), live);
      assert.equal(previewPlanningBuildingPick(row, 'Missing', 1), false);
      assert.equal(buildingPreview(row), live);
    """
    result = subprocess.run(["node", "--input-type=module", "-e", script], cwd=ROOT, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr


def test_worksite_planning_paths_use_planning_store():
    source = (ROOT / "worksite.js").read_text()
    assert "const picked = boardPlanningActive() ? planningBuildingPreview(row)" in source
    assert "const buildingChoice = planningBuildingPreview(row) ||" in source
    assert "(boardPlanningActive() ? previewPlanningBuildingPick : previewBuildingPick)(row," in source
    assert "if (row && name && previewPlanningBuildingPick(row, name, level))" in source
    open_planning = source[source.index("  if (boardPlanningActive()) {\n    clearPlanningBuildingPreview(row);", source.index("export async function openWorksiteModal")):]
    assert "if (saved?.kind === 'building') previewPlanningBuildingPick(row, saved.target, saved.level);" in open_planning
    close = source[source.index("export function closeWorksiteModal()"):]
    assert "if (row) clearPlanningBuildingPreview(row);" in close
