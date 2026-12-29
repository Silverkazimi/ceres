from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ceres.app import create_app
from ceres.config import CeresConfig
from ceres.security_headers import inline_script_hashes


@pytest.mark.parametrize("url", ["/", "/?player=", "/?player=%20%20", "/?player=&player=other"])
def test_account_entry_does_not_boot_board(url: str, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CERES_CSP", "enforce")
    client = TestClient(create_app(CeresConfig(root=tmp_path, player="someaccount")))
    response = client.get(url)
    assert response.status_code == 200
    html = response.text
    assert 'id="start-page"' in html
    assert 'action="/" method="get"' in html
    assert 'name="player"' in html
    assert "someaccount" not in html
    assert "region-filter" not in html
    assert "board-header" not in html
    assert "board-loading" not in html
    assert "modulepreload" not in html
    assert "/static/app.js" not in html

    policy = response.headers["Content-Security-Policy"]
    script_src = next(part for part in policy.split(";") if part.strip().startswith("script-src "))
    assert set(inline_script_hashes(html)) <= set(script_src.split()[1:])


def test_submitted_account_serves_board_with_prepaint_loader(tmp_path: Path) -> None:
    client = TestClient(create_app(CeresConfig(root=tmp_path)))
    landing = client.get("/")
    board = client.get("/?player=Someaccount", headers={"If-None-Match": landing.headers["etag"]})
    assert board.status_code == 200
    assert board.headers["etag"] != landing.headers["etag"]
    assert 'id="start-page"' not in board.text
    assert 'id="region-filter"' in board.text
    assert 'id="board-loading"' in board.text
    assert "/static/app.js?v=" in board.text
    assert "html.board-booting body > :not(#board-main)" in board.text
