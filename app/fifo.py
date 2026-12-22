"""Движок FIFO.

Себестоимость не хранится "накопленным итогом", а пересобирается из первичных данных:
поступления + возвраты -> партии, продажи по порядку дат забирают самые ранние партии.
Поэтому правка задним числом (новое поступление 2-го числа, исправленная продажа)
даёт корректный результат: достаточно вызвать rebuild().
"""
from __future__ import annotations

import sqlite3
from collections import defaultdict, deque
from dataclasses import dataclass


class StockShortage(Exception):
    """Продажа больше, чем было на складе на дату продажи."""

    def __init__(self, sale_id: int, product: str, date: str, missing: int):
        self.sale_id, self.product, self.date, self.missing = sale_id, product, date, missing
        d = ".".join(reversed(date.split("-")))
        super().__init__(f"Не хватает остатка: {product} на {d}, не хватает {missing} шт.")


@dataclass
class Lot:
    kind: str        # 'receipt' | 'return'
    id: int
    date: str
    qty: int         # сколько ещё не списано
    unit_cost_kop: int


# Порядок событий внутри одного дня: сначала приход, потом возвраты, потом продажи.
_ORDER = {"receipt": 0, "return": 1, "sale": 2}


def rebuild(conn: sqlite3.Connection) -> None:
    """Полный пересчёт расчётного слоя. Вызывать внутри транзакции.

    Для прототипа пересчитываем всё: на тысячах операций это миллисекунды.
    В рабочей системе - пересчёт по товару с даты самого раннего изменения.
    """
    conn.execute("DELETE FROM fifo_allocations")
    conn.execute("DELETE FROM return_lots")

    events: list[tuple] = []
    for r in conn.execute("SELECT id, date, product_id, qty, unit_cost_kop FROM receipts"):
        events.append((r["date"], _ORDER["receipt"], r["id"], "receipt", r))
    for r in conn.execute(
        "SELECT r.id, r.date, r.qty, r.sale_id, s.product_id, s.date AS sale_date "
        "FROM returns r JOIN sales s ON s.id = r.sale_id"
    ):
        events.append((r["date"], _ORDER["return"], r["id"], "return", r))
    for r in conn.execute(
        "SELECT s.id, s.date, s.product_id, s.qty, p.name FROM sales s JOIN products p ON p.id = s.product_id"
    ):
        events.append((r["date"], _ORDER["sale"], r["id"], "sale", r))
    events.sort(key=lambda e: (e[0], e[1], e[2]))

    lots: dict[int, deque[Lot]] = defaultdict(deque)
    sale_allocs: dict[int, list[tuple[int, int]]] = {}   # sale_id -> [(qty, unit_cost_kop)]
    returned: dict[int, int] = defaultdict(int)           # sale_id -> уже возвращено шт.

    for date, _, _, kind, r in events:
        if kind == "receipt":
            lots[r["product_id"]].append(Lot("receipt", r["id"], date, r["qty"], r["unit_cost_kop"]))

        elif kind == "sale":
            need = r["qty"]
            queue = lots[r["product_id"]]
            allocs = []
            while need and queue:
                lot = queue[0]
                take = min(need, lot.qty)
                conn.execute(
                    "INSERT INTO fifo_allocations (sale_id, lot_kind, lot_id, qty, unit_cost_kop) VALUES (?,?,?,?,?)",
                    (r["id"], lot.kind, lot.id, take, lot.unit_cost_kop),
                )
                allocs.append((take, lot.unit_cost_kop))
                lot.qty -= take
                need -= take
                if lot.qty == 0:
                    queue.popleft()
            if need:
                raise StockShortage(r["id"], r["name"], date, need)
            sale_allocs[r["id"]] = allocs

        else:  # return
            sale_id = r["sale_id"]
            if r["date"] < r["sale_date"]:
                raise ValueError(f"Возврат #{r['id']} датирован раньше продажи #{sale_id}")
            allocs = sale_allocs.get(sale_id, [])
            sold = sum(q for q, _ in allocs)
            if returned[sale_id] + r["qty"] > sold:
                raise ValueError(f"Возврат #{r['id']}: вернуть больше, чем продано по продаже #{sale_id}, нельзя")
            # Возвращаем по себестоимости, по которой товар ушёл (с конца списания).
            skip, left = returned[sale_id], r["qty"]
            for q, cost in reversed(allocs):
                if skip >= q:
                    skip -= q
                    continue
                take = min(q - skip, left)
                skip = 0
                cur = conn.execute(
                    "INSERT INTO return_lots (return_id, date, product_id, qty, unit_cost_kop) VALUES (?,?,?,?,?)",
                    (r["id"], date, r["product_id"], take, cost),
                )
                lots[r["product_id"]].append(Lot("return", cur.lastrowid, date, take, cost))
                left -= take
                if not left:
                    break
            returned[sale_id] += r["qty"]
