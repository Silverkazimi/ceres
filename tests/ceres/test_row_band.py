"""Land-ability rows stay inside the worker tile without extra plot height."""
from pathlib import Path

CSS = Path(__file__).resolve().parents[2] / "ceres" / "static" / "ceres.css"
ROW_ROOM = ".editor-band:has(.slot-ability-row) { --eos-card-top"
FOOT = ".slot-foot { position: absolute; left: 0; right: 0; bottom: calc(52px + 3px);"
BAND_FOOT = ".editor-band .slot-foot { bottom: calc(48.5cqi + 3 * var(--ability-unit));"
ROW_STATIC = ".slot-ability-row { position: static;"


def test_ability_row_sits_inside_the_tile_bottom() -> None:
    css = CSS.read_text(encoding="utf-8")
    assert css.count(FOOT) == 1
    assert css.count(BAND_FOOT) == 1
    assert css.count(ROW_STATIC) == 1
    assert "bottom: calc(100% + 4" not in css  # the old above-the-tile placement is gone
    assert ROW_ROOM not in css


def test_stacked_abilities_do_not_reserve_extra_plot_height() -> None:
    css = CSS.read_text(encoding="utf-8")
    mobile = CSS.with_name("mobile-plot.css").read_text(encoding="utf-8")
    assert ".slot-foot .slot-ability-row.is-stacked" in css
    for stylesheet in (css, mobile):
        assert ".slot-ability-arc" not in stylesheet
        assert "--eos-ability-room" not in stylesheet
