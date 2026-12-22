"""Отчёты. Вся арифметика по деньгам - в SQL (sql/*.sql и view fin_lines), Python только раскладывает."""
from __future__ import annotations

import sqlite3

from .db import ROOT, rub

SQL_PNL = (ROOT / "sql" / "report_pnl.sql").read_text(encoding="utf-8")
SQL_STOCK = (ROOT / "sql" / "stock_on_date.sql").read_text(encoding="utf-8")

MONEY = ["revenue", "cogs", "commission", "logistics", "ads", "other", "profit"]


def period_bounds(conn: sqlite3.Connection) -> dict:
    r = conn.execute(
        "SELECT MIN(d) AS lo, MAX(d) AS hi FROM ("
        " SELECT date AS d FROM receipts UNION ALL SELECT date FROM sales"
        " UNION ALL SELECT date FROM returns UNION ALL SELECT date FROM expenses)"
    ).fetchone()
    return {"min": r["lo"], "max": r["hi"]}


def _row(r: sqlite3.Row) -> dict:
    d = {k: r[k] for k in r.keys() if not k.endswith("_kop")}
    for k in r.keys():
        if k.endswith("_kop"):
            d[k[:-4]] = rub(r[k])
    d["expenses"] = round(sum(d.get(k, 0) for k in ("commission", "logistics", "ads", "other")), 2)
    if "margin_pct" in d and d["margin_pct"] is None:
        d["margin_pct"] = 0.0
    return d


def _sum(rows: list[dict], key_name: str | None = None) -> dict:
    tot = {k: round(sum(r[k] for r in rows), 2) for k in MONEY + ["expenses"]}
    tot["margin_pct"] = round(100 * tot["profit"] / tot["revenue"], 1) if tot["revenue"] else 0.0
    if key_name:
        tot["name"] = key_name
    return tot


def pnl(conn: sqlite3.Connection, date_from: str, date_to: str) -> list[dict]:
    return [_row(r) for r in conn.execute(SQL_PNL, {"date_from": date_from, "date_to": date_to})]


def stock(conn: sqlite3.Connection, date_to: str) -> dict:
    lots = [_row(r) for r in conn.execute(SQL_STOCK, {"date_to": date_to})]
    for l in lots:
        l.pop("expenses", None)
    by_product: dict[str, dict] = {}
    for l in lots:
        p = by_product.setdefault(l["product"], {"product": l["product"], "qty": 0, "value": 0.0})
        p["qty"] += l["qty_left"]
        p["value"] = round(p["value"] + l["value"], 2)
    return {"lots": lots, "by_product": list(by_product.values()),
            "total_value": round(sum(l["value"] for l in lots), 2),
            "total_qty": sum(l["qty_left"] for l in lots)}


def dashboard(conn: sqlite3.Connection, date_from: str, date_to: str) -> dict:
    lines = pnl(conn, date_from, date_to)
    products = sorted({l["product"] or "Без товара" for l in lines})
    mps = sorted({l["marketplace"] for l in lines})
    by_product = sorted((_sum([l for l in lines if (l["product"] or "Без товара") == p], p) for p in products),
                        key=lambda x: -x["profit"])
    by_mp = sorted((_sum([l for l in lines if l["marketplace"] == m], m) for m in mps),
                   key=lambda x: -x["profit"])
    total = _sum(lines)
    st = stock(conn, date_to)
    total["stock_value"] = st["total_value"]
    total["stock_qty"] = st["total_qty"]
    total["sales_count"] = conn.execute(
        "SELECT COUNT(*) FROM sales WHERE date BETWEEN ? AND ?", (date_from, date_to)).fetchone()[0]
    return {"period": {"from": date_from, "to": date_to}, "kpi": total, "by_product": by_product,
            "by_marketplace": by_mp, "matrix": lines, "stock": st,
            "insights": insights(total, by_product, by_mp, lines, st)}


def insights(total, by_product, by_mp, lines, st) -> list[str]:
    """Короткие выводы для собственника: что видно с первого взгляда."""
    out = []
    if not total["revenue"]:
        return ["За выбранный период продаж нет."]
    out.append(f"Заработали {fmt(total['profit'])} ₽ чистыми с {fmt(total['revenue'])} ₽ выручки, "
               f"маржинальность {pc(total['margin_pct'])}.")
    best = max(by_product, key=lambda x: x["margin_pct"])
    worst = min(by_product, key=lambda x: x["margin_pct"])
    out.append(f"Самая высокая маржа: {best['name']} ({pc(best['margin_pct'])})."
               + (f" Самая низкая: {worst['name']} ({pc(worst['margin_pct'])})." if worst is not best else ""))
    if len(by_mp) > 1:
        lo = min(by_mp, key=lambda x: x["margin_pct"])
        out.append(f"Площадка с самой низкой маржой: {lo['name']} ({pc(lo['margin_pct'])}), "
                   f"расходы площадки съедают {pc(100 * lo['expenses'] / lo['revenue']) if lo['revenue'] else '0%'} выручки.")
    exp = {"комиссия": total["commission"], "логистика": total["logistics"], "реклама": total["ads"], "прочее": total["other"]}
    k, v = max(exp.items(), key=lambda x: x[1])
    if total["expenses"]:
        out.append(f"Главная статья расходов - {k}: {fmt(v)} ₽ ({round(100 * v / total['expenses'])}% всех расходов площадок).")
    neg = [l for l in lines if l["profit"] < 0]
    for l in neg:
        out.append(f"Убыток: {l['product']} на {l['marketplace']} ({fmt(l['profit'])} ₽).")
    if st["total_value"]:
        out.append(f"В товарных остатках {fmt(st['total_value'])} ₽ ({st['total_qty']} шт.).")
    return out


def pc(x: float) -> str:
    return f"{x:.1f}".replace(".", ",").replace(",0", "") + "%"


def fmt(x: float) -> str:
    s = f"{x:,.2f}".replace(",", " ").replace(".00", "")
    return s.replace(".", ",")


# ---------- детализация: из каких операций сложился показатель ----------

def sales_detail(conn: sqlite3.Connection, date_from: str, date_to: str,
                 product_id: int | None = None, marketplace_id: int | None = None) -> list[dict]:
    q = ("SELECT s.id, s.date, s.qty, s.unit_price_kop, s.external_id, s.source, p.id AS product_id, p.name AS product,"
         " m.id AS marketplace_id, m.name AS marketplace FROM sales s JOIN products p ON p.id = s.product_id"
         " JOIN marketplaces m ON m.id = s.marketplace_id WHERE s.date BETWEEN ? AND ?")
    args: list = [date_from, date_to]
    if product_id:
        q += " AND s.product_id = ?"; args.append(product_id)
    if marketplace_id:
        q += " AND s.marketplace_id = ?"; args.append(marketplace_id)
    out = []
    for s in conn.execute(q + " ORDER BY s.date, s.id", args):
        allocs = [dict(lot_kind=a["lot_kind"], lot_id=a["lot_id"], lot_date=a["lot_date"], qty=a["qty"],
                       unit_cost=rub(a["unit_cost_kop"]), total=rub(a["qty"] * a["unit_cost_kop"]))
                  for a in conn.execute(
                      "SELECT a.*, COALESCE(r.date, rl.date) AS lot_date FROM fifo_allocations a"
                      " LEFT JOIN receipts r ON a.lot_kind = 'receipt' AND r.id = a.lot_id"
                      " LEFT JOIN return_lots rl ON a.lot_kind = 'return' AND rl.id = a.lot_id"
                      " WHERE a.sale_id = ? ORDER BY a.id", (s["id"],))]
        exps = [dict(id=e["id"], type=e["type"], amount=rub(e["amount_kop"]), date=e["date"])
                for e in conn.execute("SELECT * FROM expenses WHERE sale_id = ? ORDER BY id", (s["id"],))]
        revenue = rub(s["qty"] * s["unit_price_kop"])
        cogs = round(sum(a["total"] for a in allocs), 2)
        exp = round(sum(e["amount"] for e in exps), 2)
        out.append(dict(id=s["id"], date=s["date"], product=s["product"], product_id=s["product_id"],
                        marketplace=s["marketplace"], marketplace_id=s["marketplace_id"], qty=s["qty"],
                        unit_price=rub(s["unit_price_kop"]), external_id=s["external_id"], source=s["source"],
                        revenue=revenue, cogs=cogs, expenses=exp, profit=round(revenue - cogs - exp, 2),
                        allocations=allocs, expense_items=exps))
    return out


def list_receipts(conn: sqlite3.Connection, date_from: str, date_to: str) -> list[dict]:
    rows = []
    for r in conn.execute(
        "SELECT r.id, r.date, r.qty, r.unit_cost_kop, r.source, p.name AS product, p.id AS product_id,"
        " COALESCE((SELECT SUM(a.qty) FROM fifo_allocations a WHERE a.lot_kind='receipt' AND a.lot_id=r.id),0) AS used"
        " FROM receipts r JOIN products p ON p.id = r.product_id WHERE r.date BETWEEN ? AND ? ORDER BY r.date, r.id",
        (date_from, date_to)):
        d = dict(r); d["unit_cost"] = rub(d.pop("unit_cost_kop")); d["total"] = round(d["unit_cost"] * d["qty"], 2)
        d["left"] = d["qty"] - d["used"]
        rows.append(d)
    return rows


def list_returns(conn: sqlite3.Connection, date_from: str, date_to: str) -> list[dict]:
    rows = []
    for r in conn.execute(
        "SELECT r.id, r.date, r.qty, r.sale_id, s.unit_price_kop, p.name AS product, m.name AS marketplace,"
        " COALESCE((SELECT SUM(l.qty*l.unit_cost_kop) FROM return_lots l WHERE l.return_id=r.id),0) AS cost_kop"
        " FROM returns r JOIN sales s ON s.id=r.sale_id JOIN products p ON p.id=s.product_id"
        " JOIN marketplaces m ON m.id=s.marketplace_id WHERE r.date BETWEEN ? AND ? ORDER BY r.date, r.id",
        (date_from, date_to)):
        rows.append(dict(id=r["id"], date=r["date"], qty=r["qty"], sale_id=r["sale_id"], product=r["product"],
                         marketplace=r["marketplace"], revenue=-rub(r["qty"] * r["unit_price_kop"]),
                         cogs=-rub(r["cost_kop"])))
    return rows


def list_expenses(conn: sqlite3.Connection, date_from: str, date_to: str) -> list[dict]:
    return [dict(id=e["id"], date=e["date"], type=e["type"], amount=rub(e["amount_kop"]), sale_id=e["sale_id"],
                 product=e["product"], marketplace=e["marketplace"], source=e["source"])
            for e in conn.execute(
                "SELECT e.*, p.name AS product, m.name AS marketplace FROM expenses e"
                " LEFT JOIN products p ON p.id=e.product_id JOIN marketplaces m ON m.id=e.marketplace_id"
                " WHERE e.date BETWEEN ? AND ? ORDER BY e.date, e.id", (date_from, date_to))]
