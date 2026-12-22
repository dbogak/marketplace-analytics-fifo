"""Наполнение БД тестовыми данными из задания.

Справочники и поступления берутся из data/*.json,
продажи и расходы - через импорт имитаций ответов API Ozon и WB.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from . import fifo
from .db import ROOT, init_schema, kop, transaction
from .importers import import_file

DATA = ROOT / "data"


def reset(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        PRAGMA foreign_keys = OFF;
        DROP TABLE IF EXISTS fifo_allocations; DROP TABLE IF EXISTS return_lots;
        DROP TABLE IF EXISTS expenses; DROP TABLE IF EXISTS returns; DROP TABLE IF EXISTS sales;
        DROP TABLE IF EXISTS receipts; DROP TABLE IF EXISTS product_marketplace_ids;
        DROP TABLE IF EXISTS import_runs; DROP TABLE IF EXISTS products; DROP TABLE IF EXISTS marketplaces;
        PRAGMA foreign_keys = ON;
        """
    )
    init_schema(conn)


def load(conn: sqlite3.Connection, data_dir: Path = DATA) -> None:
    reset(conn)
    catalog = json.loads((data_dir / "catalog.json").read_text(encoding="utf-8"))
    with transaction(conn):
        for m in catalog["marketplaces"]:
            conn.execute("INSERT INTO marketplaces (code, name) VALUES (?, ?)", (m["code"], m["name"]))
        for p in catalog["products"]:
            pid = conn.execute("INSERT INTO products (sku, name) VALUES (?, ?)", (p["sku"], p["name"])).lastrowid
            for code, ext in p["ids"].items():
                conn.execute(
                    "INSERT INTO product_marketplace_ids (product_id, marketplace_id, external_id)"
                    " SELECT ?, id, ? FROM marketplaces WHERE code = ?", (pid, ext, code))
        for r in json.loads((data_dir / "receipts.json").read_text(encoding="utf-8")):
            conn.execute(
                "INSERT INTO receipts (date, product_id, qty, unit_cost_kop, source)"
                " SELECT ?, id, ?, ?, 'seed' FROM products WHERE sku = ?",
                (r["date"], r["qty"], kop(r["unit_cost"]), r["sku"]))
        fifo.rebuild(conn)
    import_file(conn, "ozon", data_dir / "mock_ozon_api.json")
    import_file(conn, "wb", data_dir / "mock_wb_api.json")


if __name__ == "__main__":
    from .db import connect, db_path
    c = connect()
    load(c)
    print(f"База заполнена тестовыми данными: {db_path()}")
