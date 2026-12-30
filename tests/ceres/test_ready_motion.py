"""The Changes button carries no state colour or pulse: its count bubble is enough (maintainer, 2026-12-25)."""
from pathlib import Path

STATIC = Path(__file__).parents[2] / 'ceres/static'


def test_changes_button_has_no_state_colour_and_ready_text_keeps_its_theme_token():
    css = (STATIC / 'ceres.css').read_text()
    for name in ('ceres.css', 'buttons.css', 'checkout.js', 'pulse-sync.js'):
        text = (STATIC / name).read_text()
        for gone in ('is-changes-ready', 'is-changes-waiting', 'changes-ready-pulse', "'is-ready-alert'"):
            assert gone not in text, (name, gone)
    assert '--ready-alert: color-mix(in srgb, var(--ok) 70%, var(--hi))' in css
    assert '[data-theme="light"], [data-theme="wood"] { --ready-alert: var(--ok); }' in css
