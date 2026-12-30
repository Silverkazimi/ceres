"""Owner, 29 Dec 2026: "scrolling on the harvest screen on mobile does not work". The list of the Harvest tabs was as tall as its content inside a frame of one
screen, so the rest and the wallet + sign row were cut off. Real stylesheets, real touches."""
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api")
STATIC = Path(__file__).parents[2] / "ceres" / "static"
LOOK = """() => { const list = document.querySelector('.hm-body'), foot = document.querySelector('.hm-foot').getBoundingClientRect();
  return { top: list.scrollTop, page: scrollY, foot: foot.bottom, last: document.querySelector('.hm-body p:last-child').getBoundingClientRect().bottom }; }"""


def _page(tabs):
    index = (STATIC / "index.html").read_text(encoding="utf-8")
    sheets = "".join(f"<style>{(STATIC / name).read_text(encoding='utf-8')}</style>" for name in re.findall(r'<link rel="stylesheet" href="/static/([\w.-]+\.css)', index))
    rows = "".join(f'<p style="margin:0;height:40px">row {n}</p>' for n in range(60))
    return f"""<!doctype html><html class="ceres-lw-le-1919 ceres-lw-le-1279 ceres-lw-le-767"><head><meta name="viewport" content="width=device-width, initial-scale=1">{sheets}</head>
      <body><div id="harvest-modal-overlay" class="harvest-overlay"><div class="harvest-panel is-batch {'has-harvest-tabs' if tabs else ''}">
      <div class="hm-headr"><h2>Harvest</h2></div><div class="hm-body">{rows}</div><div class="hm-foot"><button>Sign</button></div></div></div></body></html>"""


@pytest.mark.parametrize("tabs", [True, False], ids=["all plots", "one plot"])
def test_the_harvest_list_scrolls_to_its_end_and_the_sign_row_stays_on_a_phone(tabs):
    with sync_api.sync_playwright() as play:
        browser = play.chromium.launch()
        context = browser.new_context(viewport={"width": 390, "height": 780}, has_touch=True, is_mobile=True)
        page = context.new_page()
        page.set_content(_page(tabs))
        touch = context.new_cdp_session(page)
        assert page.evaluate(LOOK)["foot"] <= 781, "the sign row is on the screen"
        for _ in range(12):
            touch.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": 195, "y": 600}]})
            for y in range(560, 160, -40):
                touch.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": 195, "y": y}]})
                page.wait_for_timeout(16)
            touch.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
            page.wait_for_timeout(150)
        page.wait_for_function("() => document.querySelector('.hm-body p:last-child').getBoundingClientRect().bottom <= document.querySelector('.hm-foot').getBoundingClientRect().top + 1", timeout=10_000)
        after = page.evaluate(LOOK)
        assert after["foot"] <= 781 and (after["top"] if tabs else after["page"]) > 1000
        browser.close()
