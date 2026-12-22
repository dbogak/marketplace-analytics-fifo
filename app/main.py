"""HTTP API и раздача интерфейса.

Запуск:  uvicorn app.main:app --reload   ->  http://127.0.0.1:8000
Документация API (Swagger): http://127.0.0.1:8000/docs
"""
from __future__ import annotations

import sqlite3
from contextlib import asynccontextmanager
from datetime import date as Date
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import fifo, reports, seed
from .db import ROOT, connect, db_path, init_schema, kop, transaction
from .importers import UnknownProduct, import_file

STATIC = Path(__file__).with_name("static")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """При первом запуске создаём БД и заполняем тестовыми данными из задания."""
    db_path().parent.mkdir(parents=True, exist_ok=True)
    conn = connect()
    init_schema(conn)
    if not conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]:
        seed.load(conn)
    conn.close()
    yield


app = FastAPI(title="EXPIM - управленческая аналитика (прототип)", version="1.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def get_conn():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def period(conn: sqlite3.Connection, date_from: str | None, date_to: str | None) -> tuple[str, str]:
    b = reports.period_bounds(conn)
    return date_from or b["min"] or "2000-01-01", date_to or b["max"] or "2100-01-01"


def guarded(conn: sqlite3.Connection, action):
    """Изменение + пересчёт FIFO в одной транзакции. Если показатели стали некорректными - откат."""
    try:
        with transaction(conn):
            result = action()
            fifo.rebuild(conn)
        return result
    except fifo.StockShortage as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(409, str(e))
    except sqlite3.IntegrityError as e:
        raise HTTPException(422, f"Ошибка данных: {e}")


# ---------- интерфейс ----------

@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


# ---------- справочники ----------

@app.get("/api/meta")
def meta(conn=Depends(get_conn)):
    return {
        "products": [dict(r) for r in conn.execute("SELECT id, sku, name FROM products ORDER BY name")],
        "marketplaces": [dict(r) for r in conn.execute("SELECT id, code, name FROM marketplaces ORDER BY id")],
        "period": reports.period_bounds(conn),
        "imports": [dict(r) for r in conn.execute(
            "SELECT i.*, m.name AS marketplace FROM import_runs i JOIN marketplaces m ON m.id=i.marketplace_id"
            " ORDER BY i.id DESC LIMIT 10")],
    }


# ---------- отчёты ----------

@app.get("/api/dashboard")
def dashboard(date_from: str | None = None, date_to: str | None = None, conn=Depends(get_conn)):
    f, t = period(conn, date_from, date_to)
    return reports.dashboard(conn, f, t)


@app.get("/api/sales")
def sales(date_from: str | None = None, date_to: str | None = None, product_id: int | None = None,
          marketplace_id: int | None = None, conn=Depends(get_conn)):
    f, t = period(conn, date_from, date_to)
    return reports.sales_detail(conn, f, t, product_id, marketplace_id)


@app.get("/api/receipts")
def receipts(date_from: str | None = None, date_to: str | None = None, conn=Depends(get_conn)):
    f, t = period(conn, date_from, date_to)
    return reports.list_receipts(conn, f, t)


@app.get("/api/returns")
def returns(date_from: str | None = None, date_to: str | None = None, conn=Depends(get_conn)):
    f, t = period(conn, date_from, date_to)
    return reports.list_returns(conn, f, t)


@app.get("/api/expenses")
def expenses(date_from: str | None = None, date_to: str | None = None, conn=Depends(get_conn)):
    f, t = period(conn, date_from, date_to)
    return reports.list_expenses(conn, f, t)


# ---------- ввод данных ----------

class ReceiptIn(BaseModel):
    date: Date
    product_id: int
    qty: int = Field(gt=0)
    unit_cost: float = Field(ge=0)


class SaleIn(BaseModel):
    date: Date
    marketplace_id: int
    product_id: int
    qty: int = Field(gt=0)
    unit_price: float = Field(ge=0)
    commission: float = Field(0, ge=0)
    logistics: float = Field(0, ge=0)
    ads: float = Field(0, ge=0)


class ReturnIn(BaseModel):
    date: Date
    sale_id: int
    qty: int = Field(gt=0)


@app.post("/api/receipts", status_code=201)
def add_receipt(body: ReceiptIn, conn=Depends(get_conn)):
    def act():
        return conn.execute(
            "INSERT INTO receipts (date, product_id, qty, unit_cost_kop) VALUES (?,?,?,?)",
            (body.date.isoformat(), body.product_id, body.qty, kop(body.unit_cost))).lastrowid
    return {"id": guarded(conn, act)}


@app.post("/api/sales", status_code=201)
def add_sale(body: SaleIn, conn=Depends(get_conn)):
    def act():
        d = body.date.isoformat()
        sid = conn.execute(
            "INSERT INTO sales (date, marketplace_id, product_id, qty, unit_price_kop) VALUES (?,?,?,?,?)",
            (d, body.marketplace_id, body.product_id, body.qty, kop(body.unit_price))).lastrowid
        for t in ("commission", "logistics", "ads"):
            v = getattr(body, t)
            if v:
                conn.execute(
                    "INSERT INTO expenses (date, marketplace_id, product_id, sale_id, type, amount_kop) VALUES (?,?,?,?,?,?)",
                    (d, body.marketplace_id, body.product_id, sid, t, kop(v)))
        return sid
    return {"id": guarded(conn, act)}


@app.post("/api/returns", status_code=201)
def add_return(body: ReturnIn, conn=Depends(get_conn)):
    def act():
        return conn.execute("INSERT INTO returns (date, sale_id, qty) VALUES (?,?,?)",
                            (body.date.isoformat(), body.sale_id, body.qty)).lastrowid
    return {"id": guarded(conn, act)}


@app.delete("/api/{kind}/{item_id}")
def delete(kind: Literal["receipts", "sales", "returns", "expenses"], item_id: int, conn=Depends(get_conn)):
    def act():
        n = conn.execute(f"DELETE FROM {kind} WHERE id = ?", (item_id,)).rowcount
        if not n:
            raise HTTPException(404, "Запись не найдена")
    guarded(conn, act)
    return {"ok": True}


# ---------- интеграции и сервис ----------

@app.post("/api/import/{marketplace}")
def run_import(marketplace: Literal["ozon", "wb"], conn=Depends(get_conn)):
    """Повторная загрузка имитации API: показывает, что дублей не появляется."""
    try:
        return import_file(conn, marketplace, ROOT / "data" / f"mock_{marketplace}_api.json")
    except (UnknownProduct, fifo.StockShortage) as e:
        raise HTTPException(409, str(e))


@app.post("/api/reset")
def reset(conn=Depends(get_conn)):
    seed.load(conn)
    return {"ok": True}
