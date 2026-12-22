"""Сквозная проверка через HTTP: добавление операций сразу пересчитывает показатели."""
from fastapi.testclient import TestClient


def test_add_receipt_and_sale_via_api(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPIM_DB", str(tmp_path / "api.db"))
    from app.main import app
    with TestClient(app) as client:
        k0 = client.get("/api/dashboard").json()["kpi"]
        assert k0["profit"] == 1610 and k0["stock_value"] == 2800

        meta = client.get("/api/meta").json()
        b = next(p["id"] for p in meta["products"] if p["sku"] == "B-001")
        wb = next(m["id"] for m in meta["marketplaces"] if m["code"] == "wb")

        # продать 4 шт. Б нельзя: на складе 3
        r = client.post("/api/sales", json={"date": "2026-12-10", "marketplace_id": wb, "product_id": b,
                                            "qty": 4, "unit_price": 1300})
        assert r.status_code == 409 and "Не хватает" in r.json()["detail"]

        # докупили 2 шт. по 700 - теперь можно
        assert client.post("/api/receipts", json={"date": "2026-12-09", "product_id": b, "qty": 2,
                                                  "unit_cost": 700}).status_code == 201
        r = client.post("/api/sales", json={"date": "2026-12-10", "marketplace_id": wb, "product_id": b,
                                            "qty": 4, "unit_price": 1300, "commission": 200, "logistics": 100})
        assert r.status_code == 201

        k = client.get("/api/dashboard").json()["kpi"]
        assert k["revenue"] == 6900 + 5200
        assert k["cogs"] == 4000 + 3 * 600 + 700     # FIFO: сначала остаток по 600, потом новая партия
        assert k["profit"] == 1610 + 5200 - 2500 - 300
        assert k["stock_value"] == 1000 + 700
