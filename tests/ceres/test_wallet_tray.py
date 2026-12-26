""" (maintainer, verbatim): "Make the top of the wallet mirror exactly the icon
only slide-out of Iris. Use each resource icon and a click open the connected modal
and slide it in after click with the selected icon." The single-glyph #wallet-edge-tab
becomes #wallet-picker: an icon-only tray of every WALLET_TABS resource (mirroring the
Iris theme picker's own tray/toggle shape under new class names, never redefining
Iris's own `.theme-*` classes) whose toggle shows the currently selected resource and
whose tray options each open the wallet drawer directly on that resource. The drawer's
own tab row (wallet-resources.js walletTabsHtml) becomes icon-only too. See
library/ceres-edge-tabs.md §v5 and library/ceres-wallet.md.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "ceres" / "static"
INDEX_HTML = STATIC / "index.html"
CERES_CSS = STATIC / "ceres.css"
REGIONAL_DEC_JS = STATIC / "regional-dec.js"
WALLET_RESOURCES_JS = STATIC / "wallet-resources.js"


def test_css_never_redefines_the_iris_theme_classes():
    css = CERES_CSS.read_text(encoding="utf-8")
    for selector in (".theme-picker", ".theme-tray", ".theme-opt", ".theme-toggle"):
        assert f"{selector} {{" not in css, f"{selector} must not be redefined in ceres.css (Iris consumer protocol)"


def test_edge_w_is_measured_at_runtime_not_hardcoded():
    # the Iris picker's
    # closed width is measured at runtime and published as --edge-w so .badge-bar and
    # the wallet toggle always match its real rendered width.
    # (maintainer, verbatim, superseding the old toggleWidth+4 guess: "But all
    # icons and borders in the slider are unaligned"): --edge-w is now the PILL's
    # own real closed rect width (toggle width plus the pill's own live padding
    # and borders) -- along with a full set of sibling geometry vars (--edge-chip
    # edge-pad-left, --edge-pad-right, --edge-radius-outer, --edge-radius-inner
    # edge-chip-shadow), all read straight from Iris's live rect/computed style.
    # (): gating on the `is-open` class published mid-animation
    # widths, so the gate is now a settled-width comparison instead -- the
    # measured closed width only gets published once it matches the picker's
    # own current layout width within half a pixel; otherwise the previous good
    # values are left alone.
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    fn_match = re.search(r"function centerThemePicker\(\) \{.*?\n\}\n", app, re.S)
    assert fn_match, "centerThemePicker source shape changed -- update this test's slice"
    body = fn_match.group(0)
    assert "const toggle = document.querySelector('.theme-picker .theme-toggle');" in body
    assert "const toggleRect = toggle?.getBoundingClientRect();" in body
    assert "if (toggleRect && toggleRect.width > 0) {" in body
    assert "const pickerCs = getComputedStyle(picker);" in body
    assert "const toggleCs = getComputedStyle(toggle);" in body
    assert "if (Math.abs(pickerLayout.width - closedPickerWidth) <= 0.5) {" in body
    assert "root.setProperty('--edge-w', `${Math.round(closedPickerWidth)}px`);" in body
    assert "root.setProperty('--edge-chip-w', `${Math.round(toggleRect.width)}px`);" in body
    assert "root.setProperty('--edge-chip-h', `${Math.round(toggleRect.height)}px`);" in body
    assert "root.setProperty('--edge-pad-left', pickerCs.paddingLeft);" in body
    assert "root.setProperty('--edge-pad-right', `${Math.max(0, Math.round(pickerLayout.right - toggleRect.right))}px`);" in body
    assert "root.setProperty('--edge-radius-outer', pickerCs.borderRadius);" in body
    assert "root.setProperty('--edge-radius-inner', toggleCs.borderRadius);" in body
    assert "root.setProperty('--edge-glow'" not in body
    assert "root.setProperty('--edge-chip-shadow', toggleCs.boxShadow);" in body
    # The old toggleWidth+4 formula must not be what gets published any more.
    assert "Math.round(toggleWidth) + 4" not in body


def test_badge_bar_resting_state_has_no_ambient_box_shadow():
    # the
    # ambient box-shadow read as a long dark stripe on the full-table-height bar (see
    # ceres.css's own comment on this). No border-left/border-inline-start was ever set
    # on .badge-bar or .badge-bar-head ( reinstated the head, see
    # test_edge_stack.py for its own geometry/style guard).
    css = CERES_CSS.read_text(encoding="utf-8")
    resting_match = re.search(r"(?:^|\n)\.badge-bar \{\n  border: 0;.*?\n\}\n", css, re.S)
    assert resting_match, "badge-bar resting-state chrome rule not found in its expected shape"
    assert "box-shadow" not in resting_match.group(0)
    geometry_match = re.search(r"(?:^|\n)\.badge-bar \{\n  position: absolute;.*?\n\}\n", css, re.S)
    assert geometry_match, "badge-bar geometry rule not found in its expected shape"
    head_match = re.search(r"(?:^|\n)\.badge-bar-head \{.*?\n\}\n", css, re.S)
    assert head_match, "badge-bar-head rule not found in its expected shape"
    for block in (resting_match.group(0), geometry_match.group(0), head_match.group(0)):
        assert "border-left" not in block
        assert "border-inline-start" not in block
    css_rules = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    assert not re.search(r"\.badge-bar-head:hover\s*\{", css_rules)
    assert ".badge-bar-head:focus-visible { outline: 2px solid var(--accent);" in css


def test_wallet_tabs_icons_css_values():
    css = CERES_CSS.read_text(encoding="utf-8")
    assert ".wallet-tabs--icons {" in css
    row_rule = css.split(".wallet-tabs--icons {", 1)[1].split("}", 1)[0]
    assert "border-bottom: 0;" in row_rule
    assert "color-mix(in srgb, var(--shadow) 40%, transparent)" in row_rule
    assert ".wallet-tab--icon {" in css
    tab_rule = css.split(".wallet-tab--icon {", 1)[1].split("}", 1)[0]
    assert "opacity: .4;" in tab_rule
    assert ".wallet-tab--icon:hover { opacity: .8; }" in css
    # The active DRAWER tab must stay visible (still reachable to switch) and now also
    # carries the Iris chip, same as .edge-opt--active.
    assert '.wallet-tab--icon[aria-selected="true"] {' in css
    active_tab_rule = css.split('.wallet-tab--icon[aria-selected="true"] {', 1)[1].split("}", 1)[0]
    assert "opacity: 1;" in active_tab_rule
    assert "background: color-mix(in srgb, var(--primary) 22%, transparent);" in active_tab_rule
    # Pre-landing review fix: symmetric 5px (this tab sits mid-row), not .edge-toggle's 5px 0 0 5px.
    assert "border-radius: 5px;" in active_tab_rule
    assert "border-radius: 5px 0 0 5px;" not in active_tab_rule
    assert "box-shadow: 0 8px 22px color-mix(in srgb, var(--shadow) 35%, transparent), inset 0 1px 0 color-mix(in srgb, var(--hi) 6%, transparent);" in active_tab_rule
    assert '.wallet-tab--icon[disabled] { opacity: .2; cursor: default; }' in css
    assert ".wallet-tab--icon img { inline-size: 22px; block-size: 22px; object-fit: contain; }" in css


def test_walletTabsHtml_is_icon_only_with_ceres_tooltips():
    js = WALLET_RESOURCES_JS.read_text(encoding="utf-8")
    assert "class=\"ceres-tabs wallet-tabs wallet-tabs--icons\" role=\"tablist\"" in js
    assert "class=\"wallet-tab wallet-tab--icon\" role=\"tab\"" in js
    assert "ceres-btn ceres-btn--secondary wallet-tab" not in js
    assert "data-tip=\"${esc(tokenLabel(symbol))}\"" in js
    assert "aria-label=\"${esc(tokenLabel(symbol))}\"" in js
    # No text label span any more -- just the icon.
    assert "<span>${esc(tokenLabel(symbol))}</span>" not in js


def test_open_wallet_drawer_has_a_symbol_parameter_before_pending_overrides():
    js = REGIONAL_DEC_JS.read_text(encoding="utf-8")
    fn_match = re.search(r"export async function openWalletDrawer\(symbol\) \{.*?\n\}\n", js, re.S)
    assert fn_match, "openWalletDrawer source shape changed -- update this test's slice"
    body = fn_match.group(0)
    tab_line_idx = body.index("D.tab = WALLET_TABS.includes(symbol) ? symbol : getWalletSelection();")
    pending_override_idx = body.index("if (D.pending) D.tab = 'DEC'; else if (D.claim.pending) D.tab = 'SPS';")
    assert tab_line_idx < pending_override_idx, "the symbol argument must be set BEFORE the pending-receipt/claim overrides"


def test_toggle_expanded_state_is_scoped_to_the_tray_not_the_drawer():
    # Pre-landing review fix: the toggle's own aria-expanded tracks the TRAY only
    # (toggleWalletPicker/closeWalletPicker set it directly); setWalletTriggersExpanded
    # the drawer's own open/closed sync -- must not also touch it, since the toggle
    # no longer carries aria-controls="regional-dec-drawer".
    js = REGIONAL_DEC_JS.read_text(encoding="utf-8")
    fn_match = re.search(r"function setWalletTriggersExpanded\(open\) \{.*?\n\}\n", js, re.S)
    assert fn_match, "setWalletTriggersExpanded source shape changed -- update this test's slice"
    assert "aria-controls=\"regional-dec-drawer\"" in fn_match.group(0)
    assert "wallet-edge-tab" not in fn_match.group(0)


def test_act_tab_handler_persists_the_selection_too():
    js = REGIONAL_DEC_JS.read_text(encoding="utf-8")
    pick = js.split("Object.assign(D, { tab: value, review: null", 1)[1][:400]
    assert "setWalletSelection(value)" in pick


def test_node_check_touched_js_files():
    for path in (REGIONAL_DEC_JS, WALLET_RESOURCES_JS):
        result = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
        assert result.returncode == 0, f"{path}: {result.stderr}"


def test_body_carries_the_absolute_positioning_containing_block():
    css = CERES_CSS.read_text(encoding="utf-8")
    body_rule = css.split("body {", 1)[1].split("}", 1)[0]
    assert "position: relative;" in body_rule


def test_edge_tabs_recomputed_on_resize_and_after_first_board_render():
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "window.addEventListener('resize', scheduleCenterThemePicker);" in app
    # Pre-landing review fix: #edge-tabs's own top now depends on .controls-row's real
    # content (filter option counts, the Clear-all button's visibility, etc.), which
    # only settles once the board's first render actually lands -- init() awaits
    # loadBoard() internally, so chaining off its own promise recomputes once more
    # right after that first paint.
    assert "const initDone = init();" in app
    assert "initDone.then(scheduleCenterThemePicker);" in app


def test_edge_tabs_recomputed_on_layout_shifts_above_the_controls_row():
    """Pre-landing review fix, round 3: notices/totals above the filter row change
    height on every render() (a new notice line, the totals strip filling in) without
    firing `resize`, which shifted `.controls-row`'s own position and left
    `#edge-tabs`'s `top` stale. The existing ResizeObserver that watches
    `.controls-row` (for `syncControlsDividers()`) is reused to also recompute
    `#edge-tabs`, and now also watches `#board-notices`/`.totals-strip`; table.js's
    render() dispatches `ceres:table-layout`, caught here as a third trigger."""
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "const onControlsAreaResize = () => { syncControlsDividers(); scheduleCenterThemePicker(); };" in app
    assert "const controlsAreaObserver = new ResizeObserver(onControlsAreaResize);" in app
    assert "if (row) controlsAreaObserver.observe(row);" in app
    assert "controlsAreaObserver.observe(document.getElementById('board-notices'));" in app
    assert "controlsAreaObserver.observe(document.querySelector('.totals-strip'));" in app
    assert "window.addEventListener('ceres:table-layout', scheduleCenterThemePicker);" in app
    table_js = (STATIC / "table.js").read_text(encoding="utf-8")
    render_match = re.search(r"export function render\(isNewDataset\) \{.*?\n\}\n", table_js, re.S)
    assert render_match, "render() source shape changed -- update this test's slice"
    assert "no second `ceres:table-layout` here" in render_match.group(0)  # review fix: render() relies on renderVirtualWindow(true)'s own notify


def _rule_block(css: str, selector_open: str) -> str:
    return css.split(selector_open, 1)[1].split("\n}\n", 1)[0]


def test_the_wallet_opens_from_a_square_dec_button_in_the_header_of_both_pages():
    """Owner, 26 Dec 2026: the slide-out at the page edge is gone; the wallet is a header button with the DEC icon."""
    static = Path(__file__).resolve().parents[2] / "ceres" / "static"
    for page in ("index.html", "cards.html"):
        html = (static / page).read_text(encoding="utf-8")
        button = re.search(r'<button[^>]*id="regional-dec-button"[^>]*>.*?</button>', html, re.S)
        assert button and html.index("<header") < button.start() < html.index("</header>"), page
        assert 'data-control-mode="icon"' in button[0] and "token-dec.png" in button[0] and 'aria-label="Wallet"' in button[0], page
    for file in ("index.html", "cards.html", "regional-dec.js", "cards-wallet.js", "app.js", "wallet.css"):
        assert not re.search(r"wallet-picker|wallet-edge-tab|edge-tray", (static / file).read_text(encoding="utf-8")), file
