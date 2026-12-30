""" ( lows batch, post-release /682 findings, aletheia-0-9-681-682):

1. regional-dec.js close() must clear the inline top/right/maxHeight positionDesktopPanel()
   wrote, so a desktop->mobile resize before the next open never inherits a stale desktop
   position on the full-height mobile drawer. positionDesktopPanel() itself must also clear
   them when a resize crosses into the mobile tier WHILE the panel stays open (not closed).
2. ceres/board.py's lean `GET /api/board` row drops `input_costs_per_hour` (no frontend read)
   -- executed here via project_board(lean=True/False) against a real fixture plot with a
   resource_recipe, plus a source guard on `_LEAN_DEAD_KEYS`.
3. Stale "15 columns"/"1440" comments in index.html and state.js corrected to
   18/PLOT_TABLE_COLUMN_COUNT and 1680/-1679.
4. harvest.py's duplicate-symbol recipe fix is covered by
   tests/ceres/test_resource_inputs_per_hour.py::test_duplicate_symbol_recipe_entries_keep_their_own_per_entry_value
   (board.py's per-symbol SUM vs. harvest.py's per-entry rows).
5. tests/ceres/test_material_columns.py's zeroPp case fix is covered there directly.
"""
from __future__ import annotations

import re
from pathlib import Path

from ceres.board import project_board
from tests.ceres.conftest import build_details_by_id, build_report

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "ceres" / "static"
REGIONAL_DEC_JS = (STATIC / "regional-dec.js").read_text(encoding="utf-8")
INDEX_HTML = (STATIC / "index.html").read_text(encoding="utf-8")
STATE_JS = (STATIC / "state.js").read_text(encoding="utf-8")
BOARD_PY = (ROOT / "ceres" / "board.py").read_text(encoding="utf-8")


def _close_fn():
    match = re.search(r"async function close\(\) \{.*?\n\}\n", REGIONAL_DEC_JS, re.S)
    assert match, "close() source shape changed -- update this test's slice"
    return match.group(0)


def test_the_wallet_is_placed_by_its_stylesheet_and_redrawn_when_the_tier_changes():
    # The desktop wallet is a centred window, so no inline position can stay behind on a phone-sized screen.
    assert "drawer.style" not in REGIONAL_DEC_JS
    assert re.search(r"addEventListener\('resize', redrawOnTierChange", REGIONAL_DEC_JS)


def test_lean_board_row_drops_input_costs_per_hour_source_guard():
    match = re.search(r'_LEAN_DEAD_KEYS = \(([^)]*)\)', BOARD_PY)
    assert match, "_LEAN_DEAD_KEYS declaration not found"
    assert '"input_costs_per_hour"' in match.group(1)


def test_lean_board_row_omits_input_costs_per_hour_dict_but_keeps_the_flat_keys():
    """Executed, not just a source guard: build a real board row (fixture plot 0 has a
    genuine resource_recipe and total_base_pp_after_cap -- see test_resource_inputs_per_hour.py
    for the underlying formula) and check what `project_board` actually returns for both
    `lean=True` (GET /api/board) and `lean=False` (GET /api/plots/{deed_uid})."""
    report = build_report()
    deed_uid = report["plots"][0]["deed_uid"]
    details = build_details_by_id()

    lean_row = next(r for r in project_board(report, details, lean=True)["plots"] if r["deed_uid"] == deed_uid)
    full_row = next(r for r in project_board(report, details, lean=False)["plots"] if r["deed_uid"] == deed_uid)

    # The fixture plot's own recipe (WOOD/STONE/IRON) makes wood_cost_per_hour a real
    # number, not None/absent -- otherwise this test would pass vacuously.
    assert full_row.get("wood_cost_per_hour") is not None

    assert "input_costs_per_hour" not in lean_row
    assert lean_row.get("wood_cost_per_hour") == full_row.get("wood_cost_per_hour")
    assert lean_row.get("stone_cost_per_hour") == full_row.get("stone_cost_per_hour")
    assert lean_row.get("iron_cost_per_hour") == full_row.get("iron_cost_per_hour")

    assert "input_costs_per_hour" in full_row
    assert full_row["input_costs_per_hour"] == {
        "WOOD": full_row["wood_cost_per_hour"],
        "STONE": full_row["stone_cost_per_hour"],
        "IRON": full_row["iron_cost_per_hour"],
    }


def test_index_html_column_count_comment_matches_the_table():
    # the table comment names the real column count: PLOT_TABLE_COLUMN_COUNT and the <th> cells of the plot table
    count = int(re.search(r"export const PLOT_TABLE_COLUMN_COUNT = (\d+);", STATE_JS).group(1))
    table = INDEX_HTML[INDEX_HTML.index('<table class="plot-table"'):]
    head = re.sub(r"<!--.*?-->", "", table[:table.index("</thead>")], flags=re.S)
    assert len(re.findall(r"<th\b", head)) == count
    stated = re.findall(r"\ball (\d+) columns\b", INDEX_HTML)
    assert stated == [str(count)], stated
    assert "back to 15 columns" not in INDEX_HTML and "back to 17 columns" not in INDEX_HTML


def test_index_html_material_column_breakpoint_comment_says_1900():
    # review fix raised this from 1680 to 1760 (inline sort chevron's extra
    # header width pushed the material-columns overflow point out); the Production column to 1900.
    assert "hide below 1440" not in INDEX_HTML
    assert "hide below 1900" in INDEX_HTML


def test_state_js_column_count_comment_names_the_1899_tier():
    assert "ceres-lw-le-1439" not in STATE_JS
    assert "ceres-lw-le-1899" in STATE_JS
