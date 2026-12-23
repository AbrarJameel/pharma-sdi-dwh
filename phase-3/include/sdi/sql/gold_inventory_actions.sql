-- =====================================================================
--  Phase 2 gold layer, part 2: from symptom to cause to action (runs after gold_inventory.sql)
--    inv_position_plan   every warehouse x medicine with uncensored demand, incl. the long stockouts that drop out of the 28-day view
--    inv_transfer_plan   donor -> receiver transfers; a donor pack is promised once only
--    inv_action_plan     each short position: need, and the lever that covers it (in transit / transfer / open order / new order)
--    inv_expiry_lots     lot-level FEFO run-down: what will really expire before it is sold
--    inv_receipt_cover   root cause: receipt size against the demand it had to serve
--    inv_writeoff_trace  root cause: was the position overstocked before its stock expired?
--    inv_alert_backtest  proof: how early each rule would have warned before the real 2024-2025 stockouts
--    inv_problem_summary one row per business problem: size, USD, what the plan fixes
-- =====================================================================

-- 1. planning view. Demand is measured on in-stock days only: an empty shelf ships nothing, so a plain 28-day
--    average falls towards zero during a stockout and understates what to order.
CREATE OR REPLACE TABLE gold.inv_position_plan AS
WITH p AS (SELECT max(snapshot_date) dt FROM gold.inv_daily),
h AS (
    SELECT i.warehouse_id, i.medicine_id,
           max(i.snapshot_date) FILTER (WHERE i.available_packs > 0) last_in_stock,
           max(i.snapshot_date) FILTER (WHERE i.shipped_packs > 0) last_shipped,
           max(i.snapshot_date) FILTER (WHERE i.received_packs > 0) last_receipt,
           arg_max(i.received_packs, i.snapshot_date) FILTER (WHERE i.received_packs > 0) last_receipt_packs,
           avg(i.shipped_packs) FILTER (WHERE i.snapshot_date > p.dt - 90 AND (i.available_packs > 0 OR i.shipped_packs > 0)) demand_in_stock_90d,
           avg(i.shipped_packs) FILTER (WHERE i.available_packs > 0 OR i.shipped_packs > 0) demand_in_stock_all,
           count(*) FILTER (WHERE i.snapshot_date > p.dt - 90 AND i.available_packs = 0) days_out_90d
    FROM gold.inv_daily i, p GROUP BY 1, 2),
transit AS (
    SELECT w.warehouse_id, avg(datediff('day', d1.full_date, d2.full_date)) transit_days
    FROM dwh.fact_inbound_delivery f JOIN dwh.dim_warehouse w ON w.warehouse_key = f.warehouse_key
    JOIN dwh.dim_date d1 ON d1.date_key = f.dispatch_date_key JOIN dwh.dim_date d2 ON d2.date_key = f.actual_delivery_date_key
    GROUP BY 1),
ok_lots AS (   -- only lots with more than 90 days left may be transferred
    SELECT w.warehouse_id, m.medicine_id, sum(f.available_qty_packs) transferable_packs
    FROM dwh.fact_inventory_snapshot f JOIN dwh.dim_warehouse w ON w.warehouse_key = f.warehouse_key
    JOIN dwh.dim_medicine m ON m.medicine_key = f.medicine_key
    WHERE f.snapshot_date_key = (SELECT max(snapshot_date_key) FROM dwh.fact_inventory_snapshot) AND f.days_to_expiry > 90
    GROUP BY 1, 2),
b AS (
    SELECT i.snapshot_date, i.warehouse_id, w.warehouse_name, w.region, i.medicine_id, m.generic_name, m.therapeutic_class, m.is_cold_chain,
           i.on_hand_packs, i.available_packs, round(i.avg_daily_demand_28d, 2) demand_28d,
           -- a lot that has just arrived has not shipped yet: fall back to the position's own history
           round(coalesce(nullif(h.demand_in_stock_90d, 0), h.demand_in_stock_all, 0), 2) planning_demand,
           CASE WHEN i.stock_status = 'Inactive' AND h.last_shipped > i.snapshot_date - 90 THEN 'Long stockout'
                ELSE i.stock_status END stock_status,
           h.last_in_stock, h.last_receipt, h.last_receipt_packs, h.days_out_90d,
           CASE WHEN i.available_packs = 0 THEN datediff('day', h.last_in_stock, i.snapshot_date) ELSE 0 END days_out_now,
           coalesce(m.wholesale_price_usd, 0) unit_value_usd, i.stock_value_usd,
           coalesce(m.manufacturing_lead_time_days, 21) lead_time_days, round(coalesce(t.transit_days, 2), 1) transit_days,
           coalesce(m.safety_stock_days, 14) safety_stock_days, coalesce(m.reorder_review_cycle_days, 7) review_cycle_days,
           coalesce(o.transferable_packs, 0) transferable_packs
    FROM gold.inv_daily i JOIN p ON i.snapshot_date = p.dt
    JOIN h USING (warehouse_id, medicine_id)
    JOIN dwh.dim_warehouse w ON w.warehouse_id = i.warehouse_id
    JOIN dwh.dim_medicine m ON m.medicine_id = i.medicine_id AND m.is_current
    LEFT JOIN transit t ON t.warehouse_id = i.warehouse_id
    LEFT JOIN ok_lots o ON o.warehouse_id = i.warehouse_id AND o.medicine_id = i.medicine_id)
SELECT *, round(available_packs / nullif(planning_demand, 0), 1) days_of_cover,
       ceil(planning_demand * (lead_time_days + transit_days + safety_stock_days)) reorder_point_packs,
       ceil(planning_demand * (lead_time_days + transit_days + safety_stock_days + review_cycle_days)) order_up_to_packs,
       available_packs <= ceil(planning_demand * (lead_time_days + transit_days + safety_stock_days)) AND planning_demand > 0 below_reorder_point,
       greatest(least(transferable_packs, available_packs - ceil(planning_demand * 60)), 0)::BIGINT spare_over_60d_packs,
       round(planning_demand * unit_value_usd, 2) demand_value_per_day_usd,
       CASE WHEN stock_status = 'Healthy' AND available_packs <= ceil(planning_demand * (lead_time_days + transit_days + safety_stock_days))
                 THEN 'Reorder now' ELSE stock_status END alert_status
FROM b WHERE stock_status <> 'Inactive';

-- 2. transfers: receivers and donors of a medicine are laid end to end on one pack axis; where a receiver's stretch overlaps
--    a donor's stretch is the quantity to move. Cumulative ranges cannot overlap twice, so no pack is promised twice.
CREATE OR REPLACE TABLE gold.inv_transfer_plan AS
WITH don AS (
    SELECT *, sum(spare_over_60d_packs) OVER (PARTITION BY medicine_id ORDER BY spare_over_60d_packs DESC, warehouse_id) hi,
           sum(spare_over_60d_packs) OVER (PARTITION BY medicine_id) spare_total
    FROM gold.inv_position_plan WHERE stock_status IN ('Overstock', 'Healthy') AND NOT below_reorder_point AND spare_over_60d_packs > 0),
need AS (
    SELECT *, order_up_to_packs - available_packs full_need, sum(order_up_to_packs - available_packs) OVER (PARTITION BY medicine_id) need_total
    FROM gold.inv_position_plan WHERE stock_status IN ('Stockout', 'Long stockout', 'At risk') AND order_up_to_packs > available_packs),
fair AS (   -- when the donors cannot cover everybody, each receiver gets the same share of its need
    SELECT n.*, floor(n.full_need * least(1.0, t.spare_total / n.need_total)) need
    FROM need n JOIN (SELECT medicine_id, max(spare_total) spare_total FROM don GROUP BY 1) t USING (medicine_id)),
rcv AS (SELECT *, sum(need) OVER (PARTITION BY medicine_id ORDER BY days_of_cover, demand_value_per_day_usd DESC, warehouse_id) hi FROM fair)
SELECT r.medicine_id, r.generic_name, d.warehouse_id from_warehouse_id, d.warehouse_name from_warehouse, r.warehouse_id to_warehouse_id,
       r.warehouse_name to_warehouse, r.stock_status receiver_status, d.spare_over_60d_packs donor_spare_packs, r.full_need::BIGINT receiver_need_packs,
       (least(r.hi, d.hi) - greatest(r.hi - r.need, d.hi - d.spare_over_60d_packs))::BIGINT transfer_packs,
       round((least(r.hi, d.hi) - greatest(r.hi - r.need, d.hi - d.spare_over_60d_packs)) * r.unit_value_usd, 2) transfer_value_usd,
       round((least(r.hi, d.hi) - greatest(r.hi - r.need, d.hi - d.spare_over_60d_packs)) / nullif(r.planning_demand, 0), 1) days_of_cover_added
FROM rcv r JOIN don d ON d.medicine_id = r.medicine_id
WHERE least(r.hi, d.hi) > greatest(r.hi - r.need, d.hi - d.spare_over_60d_packs);

-- 3. action plan: need of each short position, met in the order fastest -> slowest
CREATE OR REPLACE TABLE gold.inv_action_plan AS
WITH cut AS (SELECT max(snapshot_date) dt FROM gold.inv_daily),
s AS (SELECT *, order_up_to_packs - available_packs need_packs FROM gold.inv_position_plan
      WHERE stock_status IN ('Stockout', 'Long stockout', 'At risk') OR alert_status = 'Reorder now'),
it AS (   -- dispatched on or before the snapshot day, not yet delivered
    SELECT w.warehouse_id, m.medicine_id, sum(f.shipped_qty_packs) packs, min(pr.full_date) eta
    FROM dwh.fact_inbound_delivery f CROSS JOIN cut JOIN dwh.dim_warehouse w ON w.warehouse_key = f.warehouse_key
    JOIN dwh.dim_medicine m ON m.medicine_key = f.medicine_key JOIN dwh.dim_date o ON o.date_key = f.dispatch_date_key
    JOIN dwh.dim_date a ON a.date_key = f.actual_delivery_date_key JOIN dwh.dim_date pr ON pr.date_key = f.promised_date_key
    WHERE o.full_date <= cut.dt AND a.full_date > cut.dt GROUP BY 1, 2),
tr AS (SELECT to_warehouse_id warehouse_id, medicine_id, sum(transfer_packs) packs, string_agg(from_warehouse_id, ' + ' ORDER BY transfer_packs DESC) donors
       FROM gold.inv_transfer_plan GROUP BY 1, 2),
op AS (   -- ordered on or before the snapshot day, not yet released: the plan (not the later actuals) is what a planner can see
    SELECT m.medicine_id, sum(f.planned_qty_packs) packs, max(pc.full_date) eta
    FROM dwh.fact_manufacturing_batch f CROSS JOIN cut JOIN dwh.dim_medicine m ON m.medicine_key = f.medicine_key
    JOIN dwh.dim_date o ON o.date_key = f.order_date_key JOIN dwh.dim_date r ON r.date_key = f.release_date_key
    JOIN dwh.dim_date pc ON pc.date_key = f.planned_completion_date_key
    WHERE o.full_date <= cut.dt AND r.full_date > cut.dt
      AND f.batch_key NOT IN (SELECT batch_key FROM dwh.fact_inbound_delivery x JOIN dwh.dim_date xd ON xd.date_key = x.dispatch_date_key WHERE xd.full_date <= cut.dt)
    GROUP BY 1),
a AS (
    SELECT s.*, least(s.need_packs, coalesce(it.packs, 0)) from_transit, it.eta transit_eta,
           least(s.need_packs - least(s.need_packs, coalesce(it.packs, 0)), coalesce(tr.packs, 0)) from_transfer, tr.donors
    FROM s LEFT JOIN it USING (warehouse_id, medicine_id) LEFT JOIN tr USING (warehouse_id, medicine_id)),
c AS (
    SELECT a.*, op.packs open_order_packs, op.eta open_order_eta, need_packs - from_transit - from_transfer gap,
           sum(need_packs - from_transit - from_transfer) OVER (PARTITION BY a.medicine_id
               ORDER BY a.days_of_cover, a.demand_value_per_day_usd DESC, a.warehouse_id) gap_hi
    FROM a LEFT JOIN op ON op.medicine_id = a.medicine_id),
z AS (SELECT *, greatest(least(gap_hi, coalesce(open_order_packs, 0)) - (gap_hi - gap), 0) from_open_order FROM c)
SELECT snapshot_date, warehouse_id, warehouse_name, region, medicine_id, generic_name, therapeutic_class, is_cold_chain, alert_status, days_out_now,
       available_packs, demand_28d, planning_demand, days_of_cover, lead_time_days, reorder_point_packs, need_packs::BIGINT need_packs,
       from_transit::BIGINT from_transit_packs, from_transfer::BIGINT from_transfer_packs, donors transfer_from,
       from_open_order::BIGINT from_open_order_packs, open_order_eta,
       (gap - from_open_order)::BIGINT new_order_packs,
       demand_value_per_day_usd, round(days_out_90d * demand_value_per_day_usd, 0) unserved_demand_90d_usd,
       CASE WHEN from_transit > 0 THEN '1 In transit' WHEN from_transfer > 0 THEN '2 Transfer'
            WHEN from_open_order > 0 THEN '3 Open production order' ELSE '4 New production order' END first_lever,
       CASE WHEN from_transit > 0 THEN greatest(datediff('day', snapshot_date, transit_eta), 1)
            WHEN from_transfer > 0 THEN ceil(transit_days)::INT
            WHEN from_open_order > 0 THEN greatest(datediff('day', snapshot_date, open_order_eta), 0) + ceil(transit_days)::INT
            ELSE lead_time_days + ceil(transit_days)::INT END days_until_stock
FROM z;

-- 4. FEFO run-down per lot. T = days to expiry, D = daily demand, C = cumulative packs in expiry order:
--    packs sold through lot i = C(i) + min(0, min over j<=i of (D*T(j) - C(j)));  what is left of a lot at its expiry is waste.
CREATE OR REPLACE TABLE gold.inv_expiry_lots AS
WITH l AS (
    SELECT w.warehouse_id, w.warehouse_name, m.medicine_id, m.generic_name, m.therapeutic_class, m.is_cold_chain, f.warehouse_lot_id,
           b.production_batch_id, f.inbound_shipment_id, f.days_to_expiry, f.closing_qty_packs packs, f.unit_value_usd, f.stock_value_usd,
           coalesce(m.min_remaining_shelf_life_days, 0) min_sellable_days, coalesce(p.planning_demand, 0) planning_demand
    FROM dwh.fact_inventory_snapshot f JOIN dwh.dim_warehouse w ON w.warehouse_key = f.warehouse_key
    JOIN dwh.dim_medicine m ON m.medicine_key = f.medicine_key JOIN dwh.dim_batch b ON b.batch_key = f.batch_key
    LEFT JOIN gold.inv_position_plan p ON p.warehouse_id = w.warehouse_id AND p.medicine_id = m.medicine_id
    WHERE f.snapshot_date_key = (SELECT max(snapshot_date_key) FROM dwh.fact_inventory_snapshot) AND f.closing_qty_packs > 0),
c AS (SELECT *, sum(packs) OVER w cum FROM l WINDOW w AS (PARTITION BY warehouse_id, medicine_id ORDER BY days_to_expiry, warehouse_lot_id)),
u AS (SELECT *, cum + least(0, min(planning_demand * days_to_expiry - cum) OVER w) sold_through FROM c
      WINDOW w AS (PARTITION BY warehouse_id, medicine_id ORDER BY days_to_expiry, warehouse_lot_id)),
v AS (SELECT *, sold_through - coalesce(lag(sold_through) OVER (PARTITION BY warehouse_id, medicine_id ORDER BY days_to_expiry, warehouse_lot_id), 0) sold FROM u)
SELECT warehouse_id, warehouse_name, medicine_id, generic_name, therapeutic_class, is_cold_chain, warehouse_lot_id, production_batch_id, inbound_shipment_id,
       days_to_expiry, CASE WHEN days_to_expiry <= 30 THEN '1 0-30 days' WHEN days_to_expiry <= 60 THEN '2 31-60 days'
            WHEN days_to_expiry <= 90 THEN '3 61-90 days' WHEN days_to_expiry <= 180 THEN '4 91-180 days' ELSE '5 >180 days' END expiry_bucket,
       packs, unit_value_usd, stock_value_usd, planning_demand, days_to_expiry < min_sellable_days below_min_shelf_life,
       round(packs - sold, 0)::BIGINT projected_waste_packs, round((packs - sold) * unit_value_usd, 2) projected_waste_usd,
       CASE WHEN days_to_expiry > 90 AND round(packs - sold, 0) = 0 THEN 'No action' WHEN round(packs - sold, 0) = 0 THEN 'Pick first: sells in time'
            WHEN days_to_expiry <= 90 THEN 'Redirect surplus now' ELSE 'Slow down inbound / transfer' END lot_action
FROM v;

-- 5. root cause of stockout AND overstock: how many days of demand did each receipt bring?
CREATE OR REPLACE TABLE gold.inv_receipt_cover AS
WITH r AS (SELECT warehouse_id, medicine_id, snapshot_date receipt_date, received_packs FROM gold.inv_daily
           WHERE received_packs > 500 AND snapshot_date <= (SELECT max(snapshot_date) FROM gold.inv_daily) - 60),
x AS (SELECT r.warehouse_id, r.medicine_id, r.receipt_date, any_value(r.received_packs) received_packs, sum(i.shipped_packs) / 60.0 demand_next_60d
      FROM r JOIN gold.inv_daily i ON i.warehouse_id = r.warehouse_id AND i.medicine_id = r.medicine_id
           AND i.snapshot_date BETWEEN r.receipt_date AND r.receipt_date + 59 GROUP BY 1, 2, 3)
SELECT x.*, m.generic_name, round(received_packs / nullif(demand_next_60d, 0), 0) days_of_demand_received,
       ntile(5) OVER (ORDER BY demand_next_60d, x.warehouse_id, x.medicine_id, receipt_date) demand_quintile
FROM x JOIN dwh.dim_medicine m ON m.medicine_id = x.medicine_id AND m.is_current;

-- 6. root cause of expiry: overstock history of every position that wrote stock off
CREATE OR REPLACE TABLE gold.inv_writeoff_trace AS
WITH e AS (
    SELECT d.full_date writeoff_date, w.warehouse_id, w.warehouse_name, m.medicine_id, m.generic_name,
           sum(f.expired_qty_packs) expired_packs, round(sum(f.expired_qty_packs * f.unit_value_usd), 2) expired_value_usd
    FROM dwh.fact_inventory_snapshot f JOIN dwh.dim_date d ON d.date_key = f.snapshot_date_key
    JOIN dwh.dim_warehouse w ON w.warehouse_key = f.warehouse_key JOIN dwh.dim_medicine m ON m.medicine_key = f.medicine_key
    WHERE f.expired_qty_packs > 0 GROUP BY ALL)
SELECT e.*, count(*) FILTER (WHERE i.stock_status = 'Overstock') overstock_days_prev_365,
       min(i.snapshot_date) FILTER (WHERE i.stock_status = 'Overstock') first_overstock_day,
       datediff('day', min(i.snapshot_date) FILTER (WHERE i.stock_status = 'Overstock'), e.writeoff_date) warning_days,
       e.writeoff_date <= DATE '2025-12-31' is_source_history
FROM e LEFT JOIN gold.inv_daily i ON i.warehouse_id = e.warehouse_id AND i.medicine_id = e.medicine_id
     AND i.snapshot_date BETWEEN e.writeoff_date - 365 AND e.writeoff_date - 1
GROUP BY e.writeoff_date, e.warehouse_id, e.warehouse_name, e.medicine_id, e.generic_name, e.expired_packs, e.expired_value_usd;

-- 7. back-test on the provided history (2024-2025, no generated rows): days of warning each rule gave before a real stockout.
--    Only what was known on the day is used (trailing 28-day demand).
CREATE OR REPLACE TABLE gold.inv_alert_backtest AS
WITH d AS (
    SELECT i.*, lag(available_packs) OVER w prev_av, sum(CASE WHEN received_packs > 0 THEN 1 ELSE 0 END) OVER w receipt_no
    FROM gold.inv_daily i WINDOW w AS (PARTITION BY warehouse_id, medicine_id ORDER BY snapshot_date)),
s AS (SELECT warehouse_id, medicine_id, snapshot_date stockout_date, receipt_no FROM d
      WHERE available_packs = 0 AND prev_av > 0 AND avg_daily_demand_28d > 0 AND snapshot_date BETWEEN DATE '2024-01-01' AND DATE '2025-12-31'
      QUALIFY row_number() OVER (PARTITION BY warehouse_id, medicine_id, receipt_no ORDER BY snapshot_date) = 1),
lt AS (SELECT DISTINCT warehouse_id, medicine_id, lead_time_days, transit_days, safety_stock_days FROM (
           SELECT i.warehouse_id, m.medicine_id, coalesce(m.manufacturing_lead_time_days, 21) lead_time_days, coalesce(m.safety_stock_days, 14) safety_stock_days,
                  coalesce(t.transit_days, 2) transit_days
           FROM (SELECT DISTINCT warehouse_id, medicine_id FROM gold.inv_daily) i JOIN dwh.dim_medicine m ON m.medicine_id = i.medicine_id AND m.is_current
           LEFT JOIN (SELECT warehouse_id, max(transit_days) transit_days FROM gold.inv_position_plan GROUP BY 1) t ON t.warehouse_id = i.warehouse_id)),
b AS (
    SELECT s.warehouse_id, s.medicine_id, s.stockout_date, any_value(lt.lead_time_days) lead_time_days, any_value(lt.transit_days) transit_days,
           max(d.snapshot_date) FILTER (WHERE d.available_packs > d.avg_daily_demand_28d * 14) last_above_14d,
           max(d.snapshot_date) FILTER (WHERE d.available_packs > d.avg_daily_demand_28d * (lt.lead_time_days + lt.transit_days + lt.safety_stock_days)) last_above_rop,
           min(d.snapshot_date) FILTER (WHERE d.available_packs > 0) first_day
    FROM s JOIN d ON d.warehouse_id = s.warehouse_id AND d.medicine_id = s.medicine_id AND d.receipt_no = s.receipt_no AND d.snapshot_date < s.stockout_date
    JOIN lt ON lt.warehouse_id = s.warehouse_id AND lt.medicine_id = s.medicine_id GROUP BY 1, 2, 3)
SELECT b.*, m.generic_name, ceil(lead_time_days + transit_days)::INT days_needed,
       datediff('day', coalesce(last_above_14d + 1, first_day), stockout_date) warning_14d_rule,
       datediff('day', coalesce(last_above_rop + 1, first_day), stockout_date) warning_reorder_rule,
       datediff('day', coalesce(last_above_14d + 1, first_day), stockout_date) >= ceil(lead_time_days + transit_days) in_time_14d_rule,
       datediff('day', coalesce(last_above_rop + 1, first_day), stockout_date) >= ceil(lead_time_days + transit_days) in_time_reorder_rule
FROM b JOIN dwh.dim_medicine m ON m.medicine_id = b.medicine_id AND m.is_current WHERE b.first_day IS NOT NULL;

-- 8. one row per business problem of the Phase 2 goal: how big, what it costs, what the plan does about it
CREATE OR REPLACE TABLE gold.inv_problem_summary AS
SELECT 1 ord, 'Stockout' problem, count(*) FILTER (WHERE stock_status IN ('Stockout', 'Long stockout')) positions,
       round(sum(demand_value_per_day_usd) FILTER (WHERE stock_status IN ('Stockout', 'Long stockout')), 0) value_usd,
       'demand per day that cannot be served from the warehouse' value_meaning,
       (SELECT count(*) FROM gold.inv_action_plan WHERE alert_status IN ('Stockout', 'Long stockout') AND first_lever < '4') solved_without_new_order,
       'stock moved, in transit or already on order' solved_meaning
FROM gold.inv_position_plan
UNION ALL
SELECT 2, 'Overstock', count(*) FILTER (WHERE stock_status = 'Overstock'),
       round(sum(spare_over_60d_packs * unit_value_usd) FILTER (WHERE stock_status = 'Overstock'), 0), 'stock beyond 60 days of demand',
       (SELECT count(DISTINCT from_warehouse_id || medicine_id) FROM gold.inv_transfer_plan), 'positions whose spare stock another warehouse needs now'
FROM gold.inv_position_plan
UNION ALL
SELECT 3, 'Expiry waste', count(*) FILTER (WHERE days_to_expiry <= 90), round(sum(projected_waste_usd) FILTER (WHERE days_to_expiry <= 90), 0),
       'projected write-off within 90 days', count(*) FILTER (WHERE days_to_expiry <= 90 AND projected_waste_packs = 0), 'near-expiry lots that sell in time when picked first'
FROM gold.inv_expiry_lots;
