"""Загрузка данных маркетплейсов.

Каждая площадка отдаёт данные в своём формате и со своими идентификаторами товара.
Адаптер переводит ответ API в единый вид, а запись идёт идемпотентно:
ключ (площадка, внешний id операции) уникален, поэтому повторная загрузка того же
периода ничего не дублирует, а изменённые задним числом строки обновляются.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from . import fifo
from .db import kop, transaction


@dataclass
class SaleRow:
    external_id: str
    date: str
    product_ext_id: str
    qty: int
    unit_price: float
    expenses: dict[str, float] = field(default_factory=dict)   # type -> сумма


# ---------- адаптеры форматов ----------

def parse_ozon(payload: dict) -> list[SaleRow]:
    rows = []
    for op in payload["result"]["operations"]:
        s = op["services"]
        for i, item in enumerate(op["items"]):
            # Расходы Ozon отдаёт на отправление; в отправлении один товар - относим целиком.
            share = 1.0 if len(op["items"]) == 1 else item["price"] * item["quantity"] / sum(
                x["price"] * x["quantity"] for x in op["items"])
            rows.append(SaleRow(
                external_id=op["posting_number"] + (f"#{i}" if len(op["items"]) > 1 else ""),
                date=op["operation_date"],
                product_ext_id=str(item["sku"]),
                qty=item["quantity"],
                unit_price=item["price"],
                expenses={
                    "commission": s.get("sale_commission", 0) * share,
                    "logistics": s.get("logistics", 0) * share,
                    "ads": s.get("marketing", 0) * share,
                },
            ))
    return rows


def parse_wb(payload: dict) -> list[SaleRow]:
    rows = []
    for r in payload["data"]:
        if r.get("doc_type_name") != "Продажа":
            continue  # возвраты WB в этом прототипе загружаются отдельно
        rows.append(SaleRow(
            external_id=r["srid"],
            date=r["sale_dt"],
            product_ext_id=str(r["nm_id"]),
            qty=r["quantity"],
            unit_price=r["retail_price_withdisc_rub"],
            expenses={
                "commission": r.get("commission_rub", 0),
                "logistics": r.get("delivery_rub", 0),
                "ads": r.get("ads_rub", 0),
            },
        ))
    return rows


PARSERS = {"ozon": parse_ozon, "wb": parse_wb}


# ---------- запись ----------

class UnknownProduct(Exception):
    pass


def upsert_sales(conn: sqlite3.Connection, marketplace: str, rows: list[SaleRow]) -> dict:
    """Идемпотентная запись продаж и расходов + пересчёт FIFO в одной транзакции."""
    stats = {"received": len(rows), "inserted": 0, "updated": 0, "unchanged": 0}
    with transaction(conn):
        mp_id = conn.execute("SELECT id FROM marketplaces WHERE code = ?", (marketplace,)).fetchone()["id"]
        for row in rows:
            m = conn.execute(
                "SELECT product_id FROM product_marketplace_ids WHERE marketplace_id = ? AND external_id = ?",
                (mp_id, row.product_ext_id),
            ).fetchone()
            if not m:
                raise UnknownProduct(f"{marketplace}: товар с id {row.product_ext_id} не сопоставлен с каталогом")
            values = (row.date, m["product_id"], row.qty, kop(row.unit_price))
            old = conn.execute(
                "SELECT id, date, product_id, qty, unit_price_kop FROM sales WHERE marketplace_id = ? AND external_id = ?",
                (mp_id, row.external_id),
            ).fetchone()
            if old is None:
                sale_id = conn.execute(
                    "INSERT INTO sales (date, marketplace_id, product_id, qty, unit_price_kop, external_id, source)"
                    " VALUES (?,?,?,?,?,?, 'api')",
                    (row.date, mp_id, m["product_id"], row.qty, kop(row.unit_price), row.external_id),
                ).lastrowid
                stats["inserted"] += 1
            else:
                sale_id = old["id"]
                if tuple(old)[1:] != values:
                    conn.execute(
                        "UPDATE sales SET date=?, product_id=?, qty=?, unit_price_kop=?, updated_at=datetime('now')"
                        " WHERE id=?", (*values, sale_id),
                    )
                    stats["updated"] += 1
                else:
                    stats["unchanged"] += 1
            for etype, amount in row.expenses.items():
                conn.execute(
                    "INSERT INTO expenses (date, marketplace_id, product_id, sale_id, type, amount_kop, external_id, source)"
                    " VALUES (?,?,?,?,?,?,?, 'api')"
                    " ON CONFLICT (marketplace_id, external_id, type) DO UPDATE SET"
                    "   date=excluded.date, product_id=excluded.product_id, sale_id=excluded.sale_id,"
                    "   amount_kop=excluded.amount_kop",
                    (row.date, mp_id, m["product_id"], sale_id, etype, kop(amount), row.external_id),
                )
        dates = [r.date for r in rows] or [None]
        conn.execute(
            "INSERT INTO import_runs (marketplace_id, period_from, period_to, rows_received, rows_inserted, rows_updated)"
            " VALUES (?,?,?,?,?,?)",
            (mp_id, min(dates), max(dates), stats["received"], stats["inserted"], stats["updated"]),
        )
        fifo.rebuild(conn)
    return stats


def import_file(conn: sqlite3.Connection, marketplace: str, path: Path) -> dict:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return upsert_sales(conn, marketplace, PARSERS[marketplace](payload))
