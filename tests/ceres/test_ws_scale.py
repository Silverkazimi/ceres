from pathlib import Path
import re


ROOT = Path(__file__).parents[2]
CSS = (ROOT / "ceres" / "static" / "ceres.css").read_text(encoding="utf-8")


def desktop_art_rules() -> str:
    selector = "html:not(.ceres-lw-le-1279) .editor-band .editor-worksite-art {"
    assert selector in CSS, f"missing desktop worksite-art rule: {selector}"
    return CSS.split(selector, 1)[1].split("\n}", 1)[0]


def test_worksite_scale_defaults_to_one_and_only_targets_wide_low_families() -> None:
    assert "--ws-scale: 1;" in CSS
    rules = re.findall(
        r'html:not\(\.ceres-lw-le-1279\) \.editor-worksite-art\[data-worksite-kind="([^"]+)"\] \{ --ws-scale: ([0-9.]+); \}',
        CSS,
    )
    # Every kind now fits its own column at one size, so no kind is scaled up on its own.
    assert rules == []


def test_desktop_right_fit_uses_card_column_boundary() -> None:
    desktop = desktop_art_rules()
    # The width limit is the card column's own start; the art may reach a little behind the first card.
    assert "calc(var(--eos-card-column-start) * 1.18 / ((var(--art-r) - var(--art-l)) * var(--art-ratio)))" in desktop


def test_desktop_left_and_vertical_fit_limits_match_master() -> None:
    desktop = desktop_art_rules()
    # Height is limited by the controls above the art, never less than one control's height plus a gap.
    assert "--art-control-clearance: calc(var(--eos-facts) + max(var(--eos-controls), var(--ceres-control-min-block, 1.875rem)) + .6rem);" in desktop
    assert "calc((var(--abox-top) - var(--art-control-clearance)) / (var(--art-base) - var(--art-t)))" in desktop
