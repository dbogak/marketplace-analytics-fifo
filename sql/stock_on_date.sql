-- Остатки по партиям на дату :date_to и их стоимость по FIFO.
-- Партия = поступление или вернувшийся товар; из неё вычитается то, что списали продажи до этой даты.
WITH lots AS (
    SELECT 'receipt' AS lot_kind, id AS lot_id, date, product_id, qty, unit_cost_kop FROM receipts
    UNION ALL
    SELECT 'return', id, date, product_id, qty, unit_cost_kop FROM return_lots
),
used AS (
    SELECT a.lot_kind, a.lot_id, SUM(a.qty) AS qty
    FROM fifo_allocations a JOIN sales s ON s.id = a.sale_id
    WHERE s.date <= :date_to
    GROUP BY a.lot_kind, a.lot_id
)
SELECT l.lot_kind, l.lot_id, l.date, p.name AS product, p.id AS product_id,
       l.qty AS qty_in, l.qty - COALESCE(u.qty, 0) AS qty_left, l.unit_cost_kop,
       (l.qty - COALESCE(u.qty, 0)) * l.unit_cost_kop AS value_kop
FROM lots l
JOIN products p ON p.id = l.product_id
LEFT JOIN used u ON u.lot_kind = l.lot_kind AND u.lot_id = l.lot_id
WHERE l.date <= :date_to AND l.qty - COALESCE(u.qty, 0) > 0
ORDER BY p.name, l.date, l.lot_id;
