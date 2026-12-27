-- Rebuilt after every refresh from the conformed facts. Each fact is first summed to the shared grain and only then joined
-- (drill-across): facts are never joined row to row, so nothing is counted twice.
CREATE OR REPLACE TABLE dwh.bridge_hospital_supply AS
WITH t AS (SELECT s.hospital_key, h.hospital_id, s.source_warehouse_id warehouse_id, count(*) sales_lines
           FROM dwh.fact_pharmacy_sales s JOIN dwh.dim_hospital h USING (hospital_key) WHERE s.hospital_key > 0 GROUP BY ALL),
     g AS (SELECT hospital_id, warehouse_id, sum(sales_lines) sales_lines FROM t GROUP BY 1, 2)
SELECT g.hospital_id, g.warehouse_id, w.warehouse_key, sales_lines, round(100.0 * sales_lines / sum(sales_lines) OVER (PARTITION BY g.hospital_id), 1) share_pct,
       row_number() OVER (PARTITION BY g.hospital_id ORDER BY sales_lines DESC, g.warehouse_id) = 1 AS is_main
FROM g JOIN dwh.dim_warehouse w ON w.warehouse_id = g.warehouse_id;

CREATE OR REPLACE TABLE dwh.fact_network_month AS
WITH m AS (SELECT medicine_key, medicine_id FROM dwh.dim_medicine),          -- SCD2: every version of a medicine counts for the same medicine
cur AS (SELECT medicine_id, medicine_key FROM dwh.dim_medicine WHERE is_current),
d AS (SELECT date_key, year_month, CAST(strftime(month_start_date, '%Y%m%d') AS INT) month_key FROM dwh.dim_date),
del AS (SELECT d.month_key, f.warehouse_key, m.medicine_id, count(*) delivery_lines, count(*) FILTER (WHERE otif_flag = 'Y') otif_lines, sum(f.received_qty_packs) delivered_packs,
               sum(f.freight_cost_usd) freight_usd, count(*) FILTER (WHERE temperature_excursion_flag = 'Y') excursion_lines
        FROM dwh.fact_inbound_delivery f JOIN d ON d.date_key = f.actual_delivery_date_key JOIN m USING (medicine_key) GROUP BY 1, 2, 3),
inv AS (SELECT d.month_key, f.warehouse_key, m.medicine_id, sum(f.received_qty_packs) received_packs, sum(f.shipped_qty_packs) shipped_packs, sum(f.expired_qty_packs) expired_packs,
               sum(f.expired_qty_packs * f.unit_value_usd) expired_usd, sum(f.closing_qty_packs) / count(DISTINCT f.snapshot_date_key) avg_stock_packs
        FROM dwh.fact_inventory_snapshot f JOIN d ON d.date_key = f.snapshot_date_key JOIN m USING (medicine_key) GROUP BY 1, 2, 3),
day AS (SELECT CAST(strftime(date_trunc('month', i.snapshot_date), '%Y%m%d') AS INT) month_key, w.warehouse_key, i.medicine_id, count(*) FILTER (WHERE i.available_packs = 0) empty_days,
               count(*) FILTER (WHERE i.stock_status = 'Overstock') overstock_days, arg_max(i.on_hand_packs, i.snapshot_date) month_end_packs, arg_max(i.stock_value_usd, i.snapshot_date) month_end_usd
        FROM gold.inv_daily i JOIN dwh.dim_warehouse w ON w.warehouse_id = i.warehouse_id GROUP BY 1, 2, 3),
sal AS (SELECT d.month_key, w.warehouse_key, m.medicine_id, sum(f.net_quantity_packs) sold_packs, sum(f.net_sales_amount_usd) net_sales_usd, sum(f.gross_margin_usd) margin_usd
        FROM dwh.fact_pharmacy_sales f JOIN d ON d.date_key = f.sales_date_key JOIN m USING (medicine_key) JOIN dwh.dim_warehouse w ON w.warehouse_id = f.source_warehouse_id GROUP BY 1, 2, 3),
hos AS (SELECT d.month_key, b.warehouse_key, m.medicine_id, sum(f.requested_quantity_packs) hospital_requested_packs, sum(f.consumed_quantity_packs) hospital_used_packs,
               sum(f.unfulfilled_demand_packs) hospital_missing_packs, sum(f.stockout_days) hospital_empty_days, sum(f.closing_stock_packs) hospital_stock_packs
        FROM dwh.fact_hospital_demand f JOIN d ON d.date_key = f.demand_month_key JOIN m USING (medicine_key) JOIN dwh.dim_hospital h USING (hospital_key)
        JOIN dwh.bridge_hospital_supply b ON b.hospital_id = h.hospital_id AND b.is_main GROUP BY 1, 2, 3),
exc AS (SELECT d.month_key, f.warehouse_key, m.medicine_id, count(DISTINCT f.event_key) alarms, count(DISTINCT f.warehouse_lot_id) lots_exposed,
               sum(f.value_exposed_usd) FILTER (WHERE f.disposition = 'Hold for QA') qa_value_usd
        FROM dwh.fact_lot_exposure f JOIN d ON d.date_key = f.exposure_date_key JOIN m USING (medicine_key) GROUP BY 1, 2, 3)
SELECT x.month_key, x.month_key // 10000 AS year, ((x.month_key // 100) % 100 + 2) // 3 AS quarter_no, x.warehouse_key, cur.medicine_key, x.* EXCLUDE (month_key, warehouse_key, medicine_id)
FROM (SELECT * FROM inv FULL JOIN day USING (month_key, warehouse_key, medicine_id) FULL JOIN del USING (month_key, warehouse_key, medicine_id)
      FULL JOIN sal USING (month_key, warehouse_key, medicine_id) FULL JOIN hos USING (month_key, warehouse_key, medicine_id) FULL JOIN exc USING (month_key, warehouse_key, medicine_id)) x
JOIN cur ON cur.medicine_id = x.medicine_id
ORDER BY x.month_key, x.warehouse_key, cur.medicine_key;                      -- ordered by month: zone maps skip the months a query does not need
