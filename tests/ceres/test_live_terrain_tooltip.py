"""Browser: every label in the Terrain tooltip stays on one row, whatever the width of its values."""
import pytest

from .test_live_plot_reveal import _browser, _payload, _run, _shared_chromium  # noqa: F401 (the last one closes the shared browser)

pytestmark = pytest.mark.browser

SHOW = """async profile => { const { terrainCellHtml } = await import('/static/icons.js');
  document.getElementById('tip-probe')?.remove();
  document.body.insertAdjacentHTML('beforeend', `<b id="tip-probe" style="position:fixed;left:600px;top:400px;z-index:1299" ${terrainCellHtml('Forest', profile).tip}>Forest</b>`); }"""
LABELS = """() => [...document.querySelectorAll('#ceres-tooltip .tip-item-name')].map(label => { const text = document.createRange(); text.selectNodeContents(label);
  return [label.textContent.trim(), Math.round(text.getBoundingClientRect().height / parseFloat(getComputedStyle(label).lineHeight)),
    text.getBoundingClientRect().right < label.nextElementSibling.getBoundingClientRect().left]; })"""


@pytest.mark.parametrize("outputs", [[("Logging Camp", ["WOOD"]), ("Sky Nimbus", ["VIRTULIUM"])], [("Shard Mine", ["WOOD", "STONE", "IRON", "AURA"])]])
def test_terrain_tooltip_labels_stay_on_one_row(outputs, report, details_by_id, tmp_path):
    board, details = _payload(report, details_by_id)
    profile = {"element": "Earth", "food": "BREAD", "outputs": [{"worksite": name, "resources": resources} for name, resources in outputs]}

    async def run():
        async with _browser(board, details, tmp_path, width=1366) as fixture:
            fixture.release("scene", "detail", "portrait", "upgrade")
            await fixture.page.evaluate(SHOW, profile)
            for x in (300, 610, 620):  # a tooltip opens only after the pointer has really moved
                await fixture.page.mouse.move(x, 408)
            await fixture.page.locator("#ceres-tooltip .tip-item-name").first.wait_for()
            assert await fixture.page.evaluate(LABELS) == [[name, 1, True] for name in ("Elemental affinity", "Elemental food", *(name for name, _ in outputs))]

    _run(run())
