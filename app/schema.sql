-- Схема БД прототипа управленческой аналитики.
-- Деньги хранятся в копейках (INTEGER), чтобы не ловить ошибки округления float.
-- Слои:
--   справочники      -> marketplaces, products, product_marketplace_ids
--   первичные данные -> receipts, sales, returns, expenses (то, что пришло извне или введено руками)
--   расчётный слой   -> fifo_allocations, return_lots (пересобирается движком FIFO, руками не правится)
--   служебные        -> import_runs (журнал загрузок из API маркетплейсов)

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS marketplaces (
    id    INTEGER PRIMARY KEY,
    code  TEXT NOT NULL UNIQUE,          -- 'ozon', 'wb'
    name  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    id    INTEGER PRIMARY KEY,
    sku   TEXT NOT NULL UNIQUE,          -- внутренний артикул компании
    name  TEXT NOT NULL
);

-- Один товар - разные идентификаторы на разных площадках (Ozon offer_id/sku, WB nmId).
CREATE TABLE IF NOT EXISTS product_marketplace_ids (
    id              INTEGER PRIMARY KEY,
    product_id      INTEGER NOT NULL REFERENCES products(id),
    marketplace_id  INTEGER NOT NULL REFERENCES marketplaces(id),
    external_id     TEXT NOT NULL,
    UNIQUE (marketplace_id, external_id)
);

-- Поступления: каждая закупка - отдельная партия со своей ценой (основа FIFO).
CREATE TABLE IF NOT EXISTS receipts (
    id          INTEGER PRIMARY KEY,
    date        TEXT NOT NULL,           -- ISO 'YYYY-MM-DD'
    product_id  INTEGER NOT NULL REFERENCES products(id),
    qty         INTEGER NOT NULL CHECK (qty > 0),
    unit_cost_kop INTEGER NOT NULL CHECK (unit_cost_kop >= 0),
    source      TEXT NOT NULL DEFAULT 'manual',
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Продажи. (marketplace_id, external_id) уникальны -> повторная загрузка не создаёт дублей.
CREATE TABLE IF NOT EXISTS sales (
    id              INTEGER PRIMARY KEY,
    date            TEXT NOT NULL,
    marketplace_id  INTEGER NOT NULL REFERENCES marketplaces(id),
    product_id      INTEGER NOT NULL REFERENCES products(id),
    qty             INTEGER NOT NULL CHECK (qty > 0),
    unit_price_kop  INTEGER NOT NULL CHECK (unit_price_kop >= 0),
    external_id     TEXT,                -- posting_number Ozon / srid WB
    source          TEXT NOT NULL DEFAULT 'manual',
    updated_at      TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (marketplace_id, external_id)
);

-- Возвраты ссылаются на продажу: товар возвращается на склад по той себестоимости, по которой ушёл.
CREATE TABLE IF NOT EXISTS returns (
    id           INTEGER PRIMARY KEY,
    date         TEXT NOT NULL,
    sale_id      INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    qty          INTEGER NOT NULL CHECK (qty > 0),
    external_id  TEXT,
    source       TEXT NOT NULL DEFAULT 'manual',
    UNIQUE (sale_id, external_id)
);

-- Расходы площадок: комиссия, логистика, реклама, хранение, штрафы...
-- Привязаны к продаже, если площадка их так отдаёт, иначе - к товару/площадке/дате.
CREATE TABLE IF NOT EXISTS expenses (
    id              INTEGER PRIMARY KEY,
    date            TEXT NOT NULL,
    marketplace_id  INTEGER NOT NULL REFERENCES marketplaces(id),
    product_id      INTEGER REFERENCES products(id),
    sale_id         INTEGER REFERENCES sales(id) ON DELETE CASCADE,
    type            TEXT NOT NULL,       -- 'commission' | 'logistics' | 'ads' | ...
    amount_kop      INTEGER NOT NULL,
    external_id     TEXT,
    source          TEXT NOT NULL DEFAULT 'manual',
    UNIQUE (marketplace_id, external_id, type)
);

-- ===== Расчётный слой (пересобирается целиком или с даты изменения) =====

-- Какие партии и по какой цене списаны на каждую продажу.
CREATE TABLE IF NOT EXISTS fifo_allocations (
    id         INTEGER PRIMARY KEY,
    sale_id    INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    lot_kind   TEXT NOT NULL,            -- 'receipt' | 'return'
    lot_id     INTEGER NOT NULL,         -- receipts.id или return_lots.id
    qty        INTEGER NOT NULL,
    unit_cost_kop INTEGER NOT NULL
);

-- Партии, которые появились на складе из возвратов (с исходной себестоимостью).
CREATE TABLE IF NOT EXISTS return_lots (
    id         INTEGER PRIMARY KEY,
    return_id  INTEGER NOT NULL REFERENCES returns(id) ON DELETE CASCADE,
    date       TEXT NOT NULL,
    product_id INTEGER NOT NULL REFERENCES products(id),
    qty        INTEGER NOT NULL,
    unit_cost_kop INTEGER NOT NULL
);

-- Журнал загрузок из API: период, сколько строк пришло, сколько новых/изменённых.
CREATE TABLE IF NOT EXISTS import_runs (
    id              INTEGER PRIMARY KEY,
    marketplace_id  INTEGER NOT NULL REFERENCES marketplaces(id),
    started_at      TEXT NOT NULL DEFAULT (datetime('now')),
    period_from     TEXT,
    period_to       TEXT,
    rows_received   INTEGER NOT NULL DEFAULT 0,
    rows_inserted   INTEGER NOT NULL DEFAULT 0,
    rows_updated    INTEGER NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'ok'
);

CREATE INDEX IF NOT EXISTS ix_receipts_product_date ON receipts(product_id, date);
CREATE INDEX IF NOT EXISTS ix_sales_date            ON sales(date);
CREATE INDEX IF NOT EXISTS ix_sales_product         ON sales(product_id);
CREATE INDEX IF NOT EXISTS ix_expenses_sale         ON expenses(sale_id);
CREATE INDEX IF NOT EXISTS ix_expenses_date         ON expenses(date);
CREATE INDEX IF NOT EXISTS ix_alloc_sale            ON fifo_allocations(sale_id);
CREATE INDEX IF NOT EXISTS ix_alloc_lot             ON fifo_allocations(lot_kind, lot_id);

-- ===== Единая лента финансовых событий =====
-- Любой отчёт (по товарам, площадкам, периодам) - это GROUP BY по этой view.
-- Новый тип денег (хранение, штрафы, платная приёмка) добавляется строкой в expenses
-- или новым блоком UNION ALL, отчёты при этом не переписываются.
DROP VIEW IF EXISTS fin_lines;
CREATE VIEW fin_lines AS
SELECT s.date, s.marketplace_id, s.product_id,
       'sale' AS kind, s.id AS ref_id,
       s.qty * s.unit_price_kop AS revenue_kop,
       COALESCE((SELECT SUM(a.qty * a.unit_cost_kop) FROM fifo_allocations a WHERE a.sale_id = s.id), 0) AS cogs_kop,
       0 AS commission_kop, 0 AS logistics_kop, 0 AS ads_kop, 0 AS other_kop
FROM sales s
UNION ALL
SELECT r.date, s.marketplace_id, s.product_id,
       'return', r.id,
       -r.qty * s.unit_price_kop,
       -COALESCE((SELECT SUM(l.qty * l.unit_cost_kop) FROM return_lots l WHERE l.return_id = r.id), 0),
       0, 0, 0, 0
FROM returns r JOIN sales s ON s.id = r.sale_id
UNION ALL
SELECT e.date, e.marketplace_id, e.product_id,
       'expense', e.id,
       0, 0,
       CASE WHEN e.type = 'commission' THEN e.amount_kop ELSE 0 END,
       CASE WHEN e.type = 'logistics'  THEN e.amount_kop ELSE 0 END,
       CASE WHEN e.type = 'ads'        THEN e.amount_kop ELSE 0 END,
       CASE WHEN e.type NOT IN ('commission', 'logistics', 'ads') THEN e.amount_kop ELSE 0 END
FROM expenses e;
