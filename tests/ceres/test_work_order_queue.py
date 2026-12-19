from types import SimpleNamespace

import pytest

from praetoria.land_analysis import LandClient, SchemaError


def test_work_order_queue_reads_each_page_for_the_same_plot(monkeypatch):
    client = LandClient()
    urls = []

    def get_json(url):
        urls.append(url)
        first = url.endswith("offset=0")
        orders = [{"plot_id": 123, "work_order_id": i} for i in (range(50) if first else [50])]
        return SimpleNamespace(data={"status": "success", "data": {"total_count": 51, "orders": orders}})

    monkeypatch.setattr(client.transport, "get_json", get_json)
    assert len(client.building_work_orders("player0006", 123)) == 51
    assert len(urls) == 2
    assert all("player=player0006&plot_id=123&limit=50" in url for url in urls)


def test_work_order_queue_rejects_another_plots_rows(monkeypatch):
    client = LandClient()
    monkeypatch.setattr(client.transport, "get_json", lambda _url: SimpleNamespace(
        data={"status": "success", "data": {"orders": [{"plot_id": 456}]}},
    ))
    with pytest.raises(SchemaError, match="Invalid live work order response"):
        client.building_work_orders("player0006", 123)
