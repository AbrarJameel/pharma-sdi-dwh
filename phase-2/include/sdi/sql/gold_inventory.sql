-- =====================================================================
--  Phase 2 gold layer: inventory, expiry & replenishment metrics (rebuilt after every refresh)
--  Thresholds (documented in Phase.2.Report / Phase.2.BI.Excel):
--    days of cover   = available packs / average daily shipments of the last 28 days
--    Stockout        = nothing available while there is demand
--    At risk         = cover below 14 days (shorter than the fastest manufacturing lead time)
--    Overstock       = cover above 180 days, or stock with no shipment in 28 days
--    Near expiry     = expiry within 90 days (buckets 0-30 / 31-60 / 61-90)
--    FEFO compliance = picking lines flagged FEFO-compliant / all picking lines
-- =====================================================================

-- 1. daily stock position per warehouse x medicine on a gap-free calendar (a missing day = zero stock)
CREATE OR REPLACE TABLE gold.inv_daily AS
WITH f AS (
    SELECT d.full_date dt, w.warehouse_id, m.medicine_id,
           sum(f.closing_qty_packs) on_hand, sum(f.available_qty_packs) available,
           sum(f.quarantine_qty_packs) quarantine, sum(f.received_qty_packs) received,
           sum(f.shipped_qty_packs) shipped, sum(f.expired_qty_packs) expired, sum(f.damaged_qty_packs) damaged,
           sum(f.stock_value_usd) stock_value_usd, count(*) lots,
           coalesce(sum(f.closing_qty_packs) FILTER (WHERE f.days_to_expiry <= 90), 0) near_expiry_packs
    FROM dwh.fact_inventory_snapshot f
    JOIN dwh.dim_date d ON d.date_key = f.snapshot_date_key
    JOIN dwh.dim_warehouse w ON w.warehouse_key = f.warehouse_key
    JOIN dwh.dim_medicine m ON m.medicine_key = f.medicine_key
    GROUP BY ALL),
pairs AS (SELECT warehouse_id, medicine_id, min(dt) first_dt FROM f GROUP BY ALL),
cal AS (SELECT full_date dt FROM dwh.dim_date WHERE full_date BETWEEN (SELECT min(dt) FROM f) AND (SELECT max(dt) FROM f)),
g AS (SELECT c.dt, p.warehouse_id, p.medicine_id FROM pairs p JOIN cal c ON c.dt >= p.first_dt),
x AS (
    SELECT g.dt snapshot_date, g.warehouse_id, g.medicine_id,
           coalesce(f.on_hand, 0) on_hand_packs, coalesce(f.available, 0) available_packs,
           coalesce(f.quarantine, 0) quarantine_packs, coalesce(f.received, 0) received_packs,
           coalesce(f.shipped, 0) shipped_packs, coalesce(f.expired, 0) expired_packs, coalesce(f.damaged, 0) damaged_packs,
           coalesce(f.stock_value_usd, 0) stock_value_usd, coalesce(f.lots, 0) lots,
           coalesce(f.near_expiry_packs, 0) near_expiry_packs,
           avg(coalesce(f.shipped, 0)) OVER (PARTITION BY g.warehouse_id, g.medicine_id ORDER BY g.dt
                                              ROWS BETWEEN 27 PRECEDING AND CURRENT ROW) avg_daily_demand_28d
    FROM g LEFT JOIN f ON f.dt = g.dt AND f.warehouse_id = g.warehouse_id AND f.medicine_id = g.medicine_id)
SELECT *, round(available_packs / nullif(avg_daily_demand_28d, 0), 1) days_of_cover,
       CASE WHEN available_packs = 0 AND avg_daily_demand_28d > 0 THEN 'Stockout'
            WHEN on_hand_packs = 0 AND avg_daily_demand_28d = 0 THEN 'Inactive'
            WHEN available_packs / nullif(avg_daily_demand_28d, 0) < 14 THEN 'At risk'
            WHEN avg_daily_demand_28d = 0 OR available_packs / avg_daily_demand_28d > 180 THEN 'Overstock'
            ELSE 'Healthy' END stock_status
FROM x;

-- 2. warehouse x day: capacity, value and how many SKUs sit in each status band
CREATE OR REPLACE TABLE gold.inv_warehouse_daily AS
SELECT i.snapshot_date, w.warehouse_id, w.warehouse_name, w.region, w.warehouse_type, w.total_capacity_packs,
       sum(i.on_hand_packs) on_hand_packs, sum(i.available_packs) available_packs,
       round(100.0 * sum(i.on_hand_packs) / nullif(w.total_capacity_packs, 0), 2) capacity_utilisation_pct,
       round(sum(i.stock_value_usd), 2) stock_value_usd, sum(i.shipped_packs) shipped_packs,
       sum(i.received_packs) received_packs, sum(i.near_expiry_packs) near_expiry_packs,
       count(*) FILTER (WHERE i.stock_status = 'Stockout') stockout_skus,
       count(*) FILTER (WHERE i.stock_status = 'At risk') at_risk_skus,
       count(*) FILTER (WHERE i.stock_status = 'Overstock') overstock_skus,
       count(*) FILTER (WHERE i.stock_status = 'Healthy') healthy_skus,
       count(*) FILTER (WHERE i.stock_status <> 'Inactive') active_skus
FROM gold.inv_daily i JOIN dwh.dim_warehouse w ON w.warehouse_id = i.warehouse_id
GROUP BY i.snapshot_date, w.warehouse_id, w.warehouse_name, w.region, w.warehouse_type, w.total_capacity_packs;

-- 3. latest position per warehouse x medicine with reorder point, replenishment and rebalancing advice
CREATE OR REPLACE TABLE gold.inv_status_latest AS
WITH last AS (SELECT * FROM gold.inv_daily WHERE snapshot_date = (SELECT max(snapshot_date) FROM gold.inv_daily)
                                             AND stock_status <> 'Inactive'),
transit AS (SELECT w.warehouse_id, avg(datediff('day', d1.full_date, d2.full_date)) transit_days
            FROM dwh.fact_inbound_delivery f JOIN dwh.dim_warehouse w ON w.warehouse_key = f.warehouse_key
            JOIN dwh.dim_date d1 ON d1.date_key = f.dispatch_date_key JOIN dwh.dim_date d2 ON d2.date_key = f.actual_delivery_date_key
            GROUP BY 1),
p AS (
    SELECT l.*, w.warehouse_name, w.region, m.generic_name, m.therapeutic_class, m.disease_category, m.is_cold_chain,
           coalesce(m.manufacturing_lead_time_days, 21) lead_time_days, round(coalesce(t.transit_days, 2), 1) transit_days,
           coalesce(m.safety_stock_days, 14) safety_stock_days, coalesce(m.reorder_review_cycle_days, 7) review_cycle_days
    FROM last l JOIN dwh.dim_warehouse w ON w.warehouse_id = l.warehouse_id
    JOIN dwh.dim_medicine m ON m.medicine_id = l.medicine_id AND m.is_current
    LEFT JOIN transit t ON t.warehouse_id = l.warehouse_id),
r AS (
    SELECT *, ceil(avg_daily_demand_28d * (lead_time_days + transit_days + safety_stock_days)) reorder_point_packs,
           ceil(avg_daily_demand_28d * (lead_time_days + transit_days + safety_stock_days + review_cycle_days)) order_up_to_packs,
           greatest(available_packs - ceil(avg_daily_demand_28d * 60), 0) excess_over_60d_packs
    FROM p),
donor AS (SELECT medicine_id, warehouse_id donor_wh, excess_over_60d_packs FROM r
          WHERE stock_status = 'Overstock' AND excess_over_60d_packs > 0
          QUALIFY row_number() OVER (PARTITION BY medicine_id ORDER BY excess_over_60d_packs DESC) = 1)
SELECT r.*,
       CASE WHEN r.available_packs <= r.reorder_point_packs THEN greatest(r.order_up_to_packs - r.available_packs, 0) ELSE 0 END
           suggested_replenishment_packs,
       CASE WHEN r.stock_status IN ('Stockout', 'At risk') AND d.donor_wh IS NOT NULL AND d.donor_wh <> r.warehouse_id
            THEN d.donor_wh END transfer_from_warehouse,
       CASE WHEN r.stock_status IN ('Stockout', 'At risk') AND d.donor_wh IS NOT NULL AND d.donor_wh <> r.warehouse_id
            THEN least(d.excess_over_60d_packs, greatest(r.order_up_to_packs - r.available_packs, 0)) END transfer_qty_packs
FROM r LEFT JOIN donor d ON d.medicine_id = r.medicine_id;

-- 4. near-expiry risk matrix on the latest snapshot (lot level -> buckets)
CREATE OR REPLACE TABLE gold.inv_expiry_matrix AS
WITH l AS (
    SELECT f.*, w.warehouse_id, w.warehouse_name, m.medicine_id, m.generic_name, m.therapeutic_class, m.is_cold_chain,
           coalesce(m.min_remaining_shelf_life_days, 0) min_sellable_days
    FROM dwh.fact_inventory_snapshot f
    JOIN dwh.dim_warehouse w ON w.warehouse_key = f.warehouse_key JOIN dwh.dim_medicine m ON m.medicine_key = f.medicine_key
    WHERE f.snapshot_date_key = (SELECT max(snapshot_date_key) FROM dwh.fact_inventory_snapshot) AND f.closing_qty_packs > 0)
SELECT warehouse_id, warehouse_name, medicine_id, generic_name, therapeutic_class, is_cold_chain,
       CASE WHEN days_to_expiry = 0 THEN '0 Expired' WHEN days_to_expiry <= 30 THEN '1 0-30 days'
            WHEN days_to_expiry <= 60 THEN '2 31-60 days' WHEN days_to_expiry <= 90 THEN '3 61-90 days'
            WHEN days_to_expiry <= 180 THEN '4 91-180 days' ELSE '5 >180 days' END expiry_bucket,
       count(*) lots, sum(closing_qty_packs) packs, round(sum(stock_value_usd), 2) value_usd,
       min(days_to_expiry) min_days_to_expiry,
       sum(closing_qty_packs) FILTER (WHERE days_to_expiry < min_sellable_days) unsellable_packs
FROM l GROUP BY ALL;

-- 5. value expiring within 30 / 60 / 90 days at each month end, per warehouse (trend of the risk)
CREATE OR REPLACE TABLE gold.inv_expiry_trend AS
WITH me AS (SELECT max(f.snapshot_date_key) k FROM dwh.fact_inventory_snapshot f
            JOIN dwh.dim_date d ON d.date_key = f.snapshot_date_key GROUP BY d.year_month)
SELECT d.full_date month_end, w.warehouse_id, w.warehouse_name,
       round(coalesce(sum(f.stock_value_usd) FILTER (WHERE f.days_to_expiry <= 30), 0), 2) value_0_30_usd,
       round(coalesce(sum(f.stock_value_usd) FILTER (WHERE f.days_to_expiry BETWEEN 31 AND 60), 0), 2) value_31_60_usd,
       round(coalesce(sum(f.stock_value_usd) FILTER (WHERE f.days_to_expiry BETWEEN 61 AND 90), 0), 2) value_61_90_usd,
       round(sum(f.stock_value_usd), 2) total_value_usd
FROM dwh.fact_inventory_snapshot f JOIN me ON me.k = f.snapshot_date_key
JOIN dwh.dim_date d ON d.date_key = f.snapshot_date_key JOIN dwh.dim_warehouse w ON w.warehouse_key = f.warehouse_key
GROUP BY ALL;

-- 6. FEFO compliance per warehouse and month (picking lines only)
CREATE OR REPLACE TABLE gold.inv_fefo_monthly AS
SELECT d.month_start_date, d.year_month, d.quarter_name, w.warehouse_id, w.warehouse_name,
       count(*) pick_lines, count(*) FILTER (WHERE p.fefo_compliance_flag = 'Y') compliant_lines,
       round(100.0 * count(*) FILTER (WHERE p.fefo_compliance_flag = 'Y') / count(*), 2) fefo_compliance_pct,
       sum(f.picked_qty_packs) picked_packs,
       coalesce(sum(f.picked_qty_packs) FILTER (WHERE p.fefo_compliance_flag = 'N'), 0) non_fefo_packs,
       round(avg(f.order_picking_accuracy_pct), 2) picking_accuracy_pct
FROM dwh.fact_inventory_snapshot f
JOIN dwh.dim_inventory_profile p ON p.inventory_profile_key = f.inventory_profile_key
JOIN dwh.dim_date d ON d.date_key = f.snapshot_date_key JOIN dwh.dim_warehouse w ON w.warehouse_key = f.warehouse_key
WHERE f.picked_qty_packs > 0
GROUP BY ALL;

-- 7. remaining shelf life on the latest snapshot per warehouse x therapeutic class
CREATE OR REPLACE TABLE gold.inv_shelf_life AS
SELECT w.warehouse_id, w.warehouse_name, m.therapeutic_class, bool_or(m.is_cold_chain) has_cold_chain,
       sum(f.closing_qty_packs) packs,
       round(sum(f.closing_qty_packs * f.days_to_expiry) / nullif(sum(f.closing_qty_packs), 0), 0) avg_days_to_expiry,
       round(100.0 * sum(f.closing_qty_packs * f.days_to_expiry / nullif(b.shelf_life_days, 0))
             FILTER (WHERE b.shelf_life_days > 0) / nullif(sum(f.closing_qty_packs) FILTER (WHERE b.shelf_life_days > 0), 0), 1)
           pct_shelf_life_remaining,
       coalesce(sum(f.closing_qty_packs) FILTER (WHERE f.days_to_expiry < m.min_remaining_shelf_life_days), 0) below_min_shelf_life_packs
FROM dwh.fact_inventory_snapshot f
JOIN dwh.dim_warehouse w ON w.warehouse_key = f.warehouse_key JOIN dwh.dim_medicine m ON m.medicine_key = f.medicine_key
JOIN dwh.dim_batch b ON b.batch_key = f.batch_key
WHERE f.snapshot_date_key = (SELECT max(snapshot_date_key) FROM dwh.fact_inventory_snapshot) AND f.closing_qty_packs > 0
GROUP BY ALL;

-- 8. supply side: manufacturing by release month x plant, and carrier OTIF by quarter
CREATE OR REPLACE TABLE gold.inv_supply_monthly AS
SELECT d.month_start_date, d.year, p.plant_id, p.plant_name, count(*) batches,
       sum(f.planned_qty_packs) planned_packs, sum(f.released_qty_packs) released_packs,
       round(100.0 * sum(f.released_qty_packs) / nullif(sum(f.actual_qty_packs), 0), 2) yield_pct,
       count(*) FILTER (WHERE f.batch_status <> 'Released') rejected_batches,
       round(avg(f.delay_days), 2) avg_delay_days, round(avg(f.order_to_release_days), 1) avg_order_to_release_days,
       round(sum(f.total_cost_usd) / nullif(sum(f.released_qty_packs), 0), 4) cost_per_released_pack_usd
FROM dwh.fact_manufacturing_batch f JOIN dwh.dim_date d ON d.date_key = f.release_date_key
JOIN dwh.dim_plant p ON p.plant_key = f.plant_key GROUP BY ALL;

CREATE OR REPLACE TABLE gold.inv_carrier_otif AS
SELECT d.year, d.quarter_name, c.carrier_name, count(*) lines,
       round(100.0 * count(*) FILTER (WHERE f.otif_flag = 'Y') / count(*), 2) otif_pct,
       round(100.0 * count(*) FILTER (WHERE f.on_time_flag = 'Y') / count(*), 2) on_time_pct,
       round(100.0 * count(*) FILTER (WHERE f.in_full_flag = 'Y') / count(*), 2) in_full_pct,
       sum(f.received_qty_packs) received_packs, sum(f.damaged_qty_packs) damaged_packs,
       round(avg(f.transit_hours), 1) avg_transit_hours,
       round(sum(f.freight_cost_usd) / nullif(sum(f.shipped_qty_packs), 0), 4) freight_per_pack_usd
FROM dwh.fact_inbound_delivery f JOIN dwh.dim_date d ON d.date_key = f.dispatch_date_key
JOIN dwh.dim_carrier c ON c.carrier_key = f.carrier_key GROUP BY ALL;

-- 9. one-row KPI snapshot for the tiles
CREATE OR REPLACE TABLE gold.inv_kpi_snapshot AS
WITH s AS (SELECT * FROM gold.inv_status_latest),
e AS (SELECT * FROM gold.inv_expiry_matrix),
fm AS (SELECT * FROM gold.inv_fefo_monthly WHERE month_start_date > (SELECT max(month_start_date) FROM gold.inv_fefo_monthly) - INTERVAL 3 MONTH)
SELECT (SELECT max(snapshot_date) FROM gold.inv_daily) data_as_of,
       (SELECT sum(on_hand_packs) FROM s) on_hand_packs,
       (SELECT round(sum(stock_value_usd), 0) FROM s) stock_value_usd,
       (SELECT round(100.0 * sum(on_hand_packs) / sum(total_capacity_packs), 2) FROM gold.inv_warehouse_daily
         WHERE snapshot_date = (SELECT max(snapshot_date) FROM gold.inv_daily)) capacity_utilisation_pct,
       (SELECT count(*) FROM s) active_skus,
       (SELECT count(*) FROM s WHERE stock_status = 'Stockout') stockout_skus,
       (SELECT count(*) FROM s WHERE stock_status = 'At risk') at_risk_skus,
       (SELECT count(*) FROM s WHERE stock_status = 'Overstock') overstock_skus,
       (SELECT count(*) FROM s WHERE stock_status = 'Healthy') healthy_skus,
       (SELECT coalesce(round(sum(value_usd), 0), 0) FROM e WHERE expiry_bucket <= '1 0-30 days') value_expiring_30d_usd,
       (SELECT coalesce(round(sum(value_usd), 0), 0) FROM e WHERE expiry_bucket <= '2 31-60 days') value_expiring_60d_usd,
       (SELECT coalesce(round(sum(value_usd), 0), 0) FROM e WHERE expiry_bucket <= '3 61-90 days') value_expiring_90d_usd,
       (SELECT round(100.0 * sum(compliant_lines) / sum(pick_lines), 2) FROM fm) fefo_compliance_3m_pct,
       (SELECT round(100.0 * sum(compliant_lines) / sum(pick_lines), 2) FROM gold.inv_fefo_monthly) fefo_compliance_all_pct,
       (SELECT round(sum(packs * avg_days_to_expiry) / sum(packs), 0) FROM gold.inv_shelf_life) avg_days_to_expiry,
       (SELECT round(100.0 * count(*) FILTER (WHERE otif_flag = 'Y') / count(*), 2) FROM dwh.fact_inbound_delivery) inbound_otif_pct,
       (SELECT round(100.0 * sum(released_qty_packs) / sum(actual_qty_packs), 2) FROM dwh.fact_manufacturing_batch) mfg_yield_pct,
       (SELECT count(*) FROM dwh.fact_inventory_snapshot) snapshot_rows,
       (SELECT count(*) FROM dwh.dim_batch WHERE is_inferred) inferred_batches;

-- 10. warehouse state after each refresh (the 'it refreshed' evidence for the BI dashboards)
CREATE OR REPLACE TABLE gold.inv_refresh_history AS
WITH b AS (SELECT etl_batch_id, refresh_no, partitions, snapshot_rows, mfg_rows, delivery_rows, ended_at FROM meta.inv_etl_batch
           WHERE snapshot_rows > 0),
a0 AS (SELECT b.*, (SELECT max(d.full_date) FROM dwh.fact_inventory_snapshot f JOIN dwh.dim_date d ON d.date_key = f.snapshot_date_key
                      WHERE f.etl_batch_id <= b.etl_batch_id) as_of FROM b)
SELECT a.refresh_no, a.partitions period_loaded, a.as_of data_as_of, a.snapshot_rows new_snapshot_rows,
       a.mfg_rows new_batches, a.delivery_rows new_delivery_lines,
       sum(a.snapshot_rows) OVER (ORDER BY a.etl_batch_id) total_snapshot_rows,
       (SELECT sum(on_hand_packs) FROM gold.inv_daily i WHERE i.snapshot_date = a.as_of) on_hand_packs,
       (SELECT round(sum(stock_value_usd), 0) FROM gold.inv_daily i WHERE i.snapshot_date = a.as_of) stock_value_usd,
       (SELECT count(*) FROM gold.inv_daily i WHERE i.snapshot_date = a.as_of AND stock_status = 'Stockout') stockout_skus,
       (SELECT count(*) FROM gold.inv_daily i WHERE i.snapshot_date = a.as_of AND stock_status = 'Overstock') overstock_skus,
       (SELECT round(sum(value_0_30_usd + value_31_60_usd + value_61_90_usd), 0) FROM gold.inv_expiry_trend t
         WHERE t.month_end = a.as_of) value_expiring_90d_usd,
       (SELECT round(100.0 * sum(compliant_lines) / sum(pick_lines), 2) FROM gold.inv_fefo_monthly m
         WHERE m.month_start_date > a.as_of - INTERVAL 3 MONTH AND m.month_start_date <= a.as_of) fefo_compliance_quarter_pct,
       a.ended_at loaded_at
FROM a0 a ORDER BY a.etl_batch_id;

-- 11. snapshot-fact partitions (SnapshotDate month) for the data-engineering dashboard
CREATE OR REPLACE TABLE gold.inv_partition_stats AS
SELECT d.year_month partition_month, min(b.refresh_no) loaded_in_refresh, count(*) rows_in_partition,
       count(DISTINCT f.warehouse_lot_id) lots, count(DISTINCT f.snapshot_date_key) snapshot_days,
       sum(f.closing_qty_packs) FILTER (WHERE f.snapshot_date_key = (SELECT max(snapshot_date_key) FROM dwh.fact_inventory_snapshot ff
                                                                     JOIN dwh.dim_date dd ON dd.date_key = ff.snapshot_date_key
                                                                     WHERE dd.year_month = d.year_month)) month_end_on_hand_packs
FROM dwh.fact_inventory_snapshot f JOIN dwh.dim_date d ON d.date_key = f.snapshot_date_key
LEFT JOIN meta.inv_etl_batch b ON b.etl_batch_id = f.etl_batch_id
GROUP BY d.year_month ORDER BY 1;
