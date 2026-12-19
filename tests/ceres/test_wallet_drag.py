""": real mouse dragging of the rendered wallet picker, including images."""
import json
import subprocess
from pathlib import Path

from tests.ceres.conftest import spawn_live_ceres

OUT = Path(__file__).resolve().parents[2] / 'ci-captures'


def test_wallet_resource_row_drag_and_click():
    subprocess.run(['node', 'tests/ceres/wallet-drag.mjs'], check=True)


def test_wallet_mouse_drag_browser(monkeypatch):
    monkeypatch.setenv('CERES_LAND199', '1')
    monkeypatch.setenv('CERES_TEST_ISOLATED_SERVER', '1')
    with spawn_live_ceres() as (browser, base):
        page = browser.new_page(viewport={'width': 1536, 'height': 864})
        page.goto(base)
        page.locator('#wallet-edge-tab').click()
        row = page.locator('#wallet-picker .edge-tray')
        page.wait_for_function("document.querySelector('#wallet-picker .edge-tray').scrollWidth > 900")
        page.wait_for_function("document.querySelector('#wallet-picker .edge-tray').clientWidth > 400")
        # The real API has completed and the tray contains the final rendered tiles.
        page.wait_for_function("document.querySelector('.dec-drawer-content .dec-status') === null")
        results = []
        for start in ('image', 'gap', 'button'):
            row.evaluate('el=>el.scrollLeft=0')
            point = row.evaluate("""(el, kind) => {
              const box=el.getBoundingClientRect();
              const buttons=[...el.querySelectorAll('[data-symbol]')];
              for(let i=buttons.length-1;i>=0;i--) {
                const b=buttons[i].getBoundingClientRect();
                if(b.right>box.right-5 || b.left<box.left+320) continue;
                // The unchanged design has contiguous transparent buttons:
                // their 8px padding is the empty visual gap between images.
                const x=kind==='gap' ? b.right-2 : b.x+b.width/2;
                const y=kind==='button' ? b.y+2 : b.y+b.height/2;
                const target=document.elementFromPoint(x,y);
                if(kind==='gap' && target!==buttons[i]) continue;
                if(kind==='image' && target.tagName!=='IMG') continue;
                return {x,y,target:target.tagName};
              }
              throw Error('No visible '+kind+' drag start');
            }""", start)
            before = page.locator('#wallet-picker [data-symbol][aria-selected="true"]').get_attribute('data-symbol')
            page.mouse.move(point['x'], point['y'])
            page.mouse.down()
            page.mouse.move(point['x']-300, point['y'], steps=20)
            page.mouse.up()
            scroll = row.evaluate('el=>el.scrollLeft')
            assert 295 <= scroll <= 305, (start, scroll)
            assert page.locator('#wallet-picker [data-symbol][aria-selected="true"]').get_attribute('data-symbol') == before
            assert row.evaluate("el=>new Set([...el.children].map(c=>c.offsetTop)).size === 1")
            assert not row.evaluate("el=>el.classList.contains('is-dragging')")
            results.append({'start': start, 'target': point['target'], 'scrollLeft': scroll})
        row.evaluate('el=>el.scrollLeft=0')
        page.locator('#wallet-picker [data-symbol="SPS"]').click()
        page.wait_for_function("document.querySelector('#wallet-picker [data-symbol=SPS]').getAttribute('aria-selected')==='true'")
        assert page.locator('#regional-dec-drawer').evaluate('el=>el.open')
        assert 'SPS' in page.locator('#regional-dec-drawer').inner_text()
        OUT.mkdir(parents=True, exist_ok=True)
        results.append({'click': 'SPS selected and wallet open', 'singleLine': True})
        (OUT/'drag-after.json').write_text(json.dumps(results, indent=2))
        page.screenshot(path=str(OUT/'wallet-after.png'))
        page.close()
