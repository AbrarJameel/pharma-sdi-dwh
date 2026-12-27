-- =====================================================================
--  Phase 4 gold, part 1: usable stock = book stock (Phase 2) minus the lots QA must block (Phase 3)
-- =====================================================================
CREATE OR REPLACE TABLE gold.ent_blocked_lot AS
SELECT h.warehouse_id, h.warehouse_name, h.medicine_id, h.generic_name, h.warehouse_lot_id, h.hours_out_of_range, h.peak_c, h.last_event_ts,
       sum(f.available_qty_packs)::BIGINT blocked_packs, sum(f.available_qty_packs * f.unit_value_usd) blocked_usd, min(f.days_to_expiry) days_to_expiry
FROM gold.trc_hold_list h JOIN dwh.fact_inventory_snapshot f ON f.warehouse_lot_id = h.warehouse_lot_id
     AND f.snapshot_date_key = (SELECT max(snapshot_date_key) FROM dwh.fact_inventory_snapshot)
WHERE h.packs_on_hand > 0 GROUP BY ALL;

-- same columns as gold.inv_position_plan, so the tested transfer and order logic of Phase 2 runs on it unchanged
CREATE OR REPLACE TABLE gold.ent_position_plan AS
WITH b AS (SELECT warehouse_id, medicine_id, sum(blocked_packs) blocked, sum(blocked_usd) blocked_usd, sum(blocked_packs) FILTER (WHERE days_to_expiry > 90) blocked_long FROM gold.ent_blocked_lot GROUP BY 1, 2),
x AS (SELECT p.* EXCLUDE (available_packs, transferable_packs, stock_status, days_of_cover, below_reorder_point, spare_over_60d_packs, alert_status),
             p.available_packs book_packs, p.alert_status book_alert, p.stock_status book_status, p.spare_over_60d_packs book_spare, coalesce(b.blocked, 0)::BIGINT blocked_packs, coalesce(b.blocked_usd, 0) blocked_usd,
             greatest(p.available_packs - coalesce(b.blocked, 0), 0)::BIGINT available_packs, greatest(p.transferable_packs - coalesce(b.blocked_long, 0), 0) transferable_packs
      FROM gold.inv_position_plan p LEFT JOIN b USING (warehouse_id, medicine_id)),
y AS (SELECT *, CASE WHEN blocked_packs = 0 THEN book_status WHEN available_packs = 0 AND planning_demand > 0 THEN 'Stockout' WHEN available_packs < 14 * planning_demand THEN 'At risk'
                     WHEN available_packs > 180 * planning_demand THEN 'Overstock' ELSE 'Healthy' END stock_status,
             round(available_packs / nullif(planning_demand, 0), 1) days_of_cover, available_packs <= reorder_point_packs AND planning_demand > 0 below_reorder_point,
             greatest(least(transferable_packs, available_packs - ceil(planning_demand * 60)), 0)::BIGINT spare_over_60d_packs FROM x)
SELECT *, CASE WHEN stock_status = 'Healthy' AND below_reorder_point THEN 'Reorder now' ELSE stock_status END alert_status FROM y;
