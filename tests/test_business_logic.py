"""Тесты ключевой бизнес-логики: FIFO, пересчёт задним числом, защита от неверных данных, идемпотентный импорт."""
import json

import pytest

from app import fifo, reports
from app.db import kop, transaction
from app.importers import import_file, parse_ozon, upsert_sales

ALL = ("2026-01-01", "2026-12-31")


def cogs_by_sale(conn):
    return {r["product"] + "/" + r["marketplace"] + "/" + r["date"]: r["cogs"]
            for r in reports.sales_detail(conn, *ALL)}


def test_fifo_on_task_data(conn):
    """Цифры из тестовых данных задания, посчитанные вручную."""
    assert cogs_by_sale(conn) == {
        "Товар А/Ozon/2026-12-05": 1800,   # 1 x 800 (партия 01.12) + 1 x 1000 (партия 03.12)
        "Товар А/Wildberries/2026-12-06": 1000,  # 1 x 1000
        "Товар Б/Ozon/2026-12-07": 1200,   # 2 x 600
    }
    k = reports.dashboard(conn, *ALL)["kpi"]
    assert (k["revenue"], k["cogs"], k["expenses"], k["profit"]) == (6900, 4000, 1290, 1610)
    assert k["margin_pct"] == 23.3
    st = {p["product"]: (p["qty"], p["value"]) for p in reports.stock(conn, ALL[1])["by_product"]}
    assert st == {"Товар А": (1, 1000), "Товар Б": (3, 1800)}


def test_backdated_receipt_recalculates_fifo(conn):
    """Поступление, внесённое задним числом, меняет себестоимость уже прошедших продаж."""
    with transaction(conn):
        conn.execute("INSERT INTO receipts (date, product_id, qty, unit_cost_kop)"
                     " SELECT '2026-12-02', id, 2, ? FROM products WHERE sku='A-001'", (kop(500),))
        fifo.rebuild(conn)
    c = cogs_by_sale(conn)
    assert c["Товар А/Ozon/2026-12-05"] == 1300        # 800 + 500
    assert c["Товар А/Wildberries/2026-12-06"] == 500  # оставшаяся единица по 500
    st = {p["product"]: (p["qty"], p["value"]) for p in reports.stock(conn, ALL[1])["by_product"]}
    assert st["Товар А"] == (3, 3000)                  # партия 03.12 не тронута


def test_sale_without_stock_is_rejected_and_nothing_changes(conn):
    """Продажа больше остатка не проходит, и прежние показатели остаются как были."""
    before = reports.dashboard(conn, *ALL)["kpi"]
    with pytest.raises(fifo.StockShortage):
        with transaction(conn):
            conn.execute("INSERT INTO sales (date, marketplace_id, product_id, qty, unit_price_kop)"
                         " SELECT '2026-12-08', 1, id, 5, 150000 FROM products WHERE sku='B-001'")
            fifo.rebuild(conn)
    assert reports.dashboard(conn, *ALL)["kpi"] == before


def test_reimport_is_idempotent_and_applies_backdated_changes(conn, tmp_path):
    """Повторная загрузка не плодит дубли; изменение задним числом обновляет запись."""
    n_sales = conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0]
    stats = import_file(conn, "ozon", "data/mock_ozon_api.json")
    assert stats["inserted"] == 0 and stats["unchanged"] == 2
    assert conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == n_sales

    payload = json.load(open("data/mock_ozon_api.json", encoding="utf-8"))
    payload["result"]["operations"][0]["items"][0]["price"] = 1400       # площадка пересчитала цену
    payload["result"]["operations"][0]["services"]["sale_commission"] = 280
    stats = upsert_sales(conn, "ozon", parse_ozon(payload))
    assert stats["updated"] == 1
    k = reports.dashboard(conn, *ALL)["kpi"]
    assert k["revenue"] == 6900 - 200 and k["commission"] == 690 - 20


def test_return_puts_goods_back_at_original_cost(conn):
    """Возврат уменьшает выручку и себестоимость, товар возвращается в остаток по цене списания."""
    sale_id = conn.execute("SELECT id FROM sales WHERE date='2026-12-05'").fetchone()[0]  # А, Ozon, 800+1000
    with transaction(conn):
        conn.execute("INSERT INTO returns (date, sale_id, qty) VALUES ('2026-12-09', ?, 1)", (sale_id,))
        fifo.rebuild(conn)
    k = reports.dashboard(conn, *ALL)["kpi"]
    assert k["revenue"] == 6900 - 1500
    assert k["cogs"] == 4000 - 1000          # вернулась последняя списанная единица (1000)
    st = {p["product"]: (p["qty"], p["value"]) for p in reports.stock(conn, ALL[1])["by_product"]}
    assert st["Товар А"] == (2, 2000)
