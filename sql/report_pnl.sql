-- Отчёт о прибыли по товарам и площадкам за период (используется в app/reports.py).
-- :date_from, :date_to - границы периода включительно, даты в формате YYYY-MM-DD.
-- Деньги в копейках; выручка уже за вычетом возвратов, себестоимость - по FIFO.
SELECT
    p.name                                                    AS product,
    m.name                                                    AS marketplace,
    SUM(f.revenue_kop)                                        AS revenue_kop,
    SUM(f.cogs_kop)                                           AS cogs_kop,
    SUM(f.commission_kop)                                     AS commission_kop,
    SUM(f.logistics_kop)                                      AS logistics_kop,
    SUM(f.ads_kop)                                            AS ads_kop,
    SUM(f.other_kop)                                          AS other_kop,
    SUM(f.revenue_kop - f.cogs_kop - f.commission_kop
        - f.logistics_kop - f.ads_kop - f.other_kop)          AS profit_kop,
    ROUND(100.0 * SUM(f.revenue_kop - f.cogs_kop - f.commission_kop
        - f.logistics_kop - f.ads_kop - f.other_kop)
        / NULLIF(SUM(f.revenue_kop), 0), 1)                   AS margin_pct
FROM fin_lines f
JOIN marketplaces m ON m.id = f.marketplace_id
LEFT JOIN products p ON p.id = f.product_id
WHERE f.date BETWEEN :date_from AND :date_to
GROUP BY p.id, m.id
ORDER BY profit_kop DESC;
