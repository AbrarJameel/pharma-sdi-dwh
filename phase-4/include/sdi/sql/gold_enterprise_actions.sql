-- =====================================================================
--  Phase 4 gold, part 2: patients first. Runs after the transfer / order plan was rebuilt on usable stock (see enterprise.py).
-- =====================================================================
-- hospital view: how long does the medicine in the hospital last, and what does the supplying warehouse need until new stock arrives?
CREATE OR REPLACE TABLE gold.ent_hospital_cover AS
WITH l AS (SELECT max(demand_month_key) k FROM dwh.fact_hospital_demand),
h AS (SELECT x.hospital_id, x.hospital_name, x.city, m.medicine_id, m.generic_name, b.warehouse_id, sum(f.closing_stock_packs) stock_packs, sum(f.consumed_quantity_packs) / 30.0 used_per_day,
             sum(f.unfulfilled_demand_packs) missing_packs, sum(f.stockout_days) empty_days
      FROM dwh.fact_hospital_demand f JOIN l ON l.k = f.demand_month_key JOIN dwh.dim_hospital x USING (hospital_key) JOIN dwh.dim_medicine m USING (medicine_key)
      JOIN dwh.bridge_hospital_supply b ON b.hospital_id = x.hospital_id AND b.is_main GROUP BY ALL)
SELECT h.*, round(stock_packs / nullif(used_per_day, 0), 1) days_left, greatest(floor(stock_packs - 30 * used_per_day), 0)::BIGINT spare_over_30d_packs FROM h;

CREATE OR REPLACE TABLE gold.ent_action_plan AS
WITH h AS (SELECT warehouse_id, medicine_id, sum(stock_packs) hospital_stock, sum(used_per_day) hospital_use, round(sum(stock_packs) / nullif(sum(used_per_day), 0), 1) hospital_days_left,
                  min(days_left) worst_hospital_days, count(*) hospitals FROM gold.ent_hospital_cover GROUP BY 1, 2),
r AS (SELECT a.*, p.book_packs, p.blocked_packs, p.blocked_usd, p.days_out_90d, p.last_receipt, p.last_receipt_packs, p.unit_value_usd, p.transit_days, h.hospital_days_left, h.worst_hospital_days, h.hospital_use, h.hospitals,
             a.alert_status IN ('Stockout', 'Long stockout') AS is_empty, p.last_receipt_packs / nullif(p.planning_demand, 0) receipt_lasts_days
      FROM gold.ent_action_base a JOIN gold.ent_position_plan p USING (warehouse_id, medicine_id) LEFT JOIN h USING (warehouse_id, medicine_id))
SELECT *, CASE WHEN is_empty AND worst_hospital_days < days_until_stock THEN '1 Patients at risk' WHEN is_empty THEN '2 Empty shelf' WHEN alert_status = 'At risk' THEN '3 Less than 14 days' ELSE '4 Order now' END priority,
       CASE WHEN blocked_packs > 0 AND blocked_packs >= book_packs * 0.5 THEN 'Stock blocked after heat'
            WHEN receipt_lasts_days < lead_time_days + transit_days + 14 THEN 'Last delivery too small for the demand'
            WHEN from_open_order_packs + from_transit_packs = 0 THEN 'No new order in time' ELSE 'New stock ordered, not here yet' END root_cause,
       row_number() OVER (ORDER BY CASE WHEN is_empty AND worst_hospital_days < days_until_stock THEN 1 WHEN is_empty THEN 2 WHEN alert_status = 'At risk' THEN 3 ELSE 4 END, demand_value_per_day_usd DESC) rank_no
FROM r;

-- hospitals that run dry before the new stock arrives, and the hospital that can bridge the gap
CREATE OR REPLACE TABLE gold.ent_patient_risk AS
WITH n AS (SELECT c.*, a.days_until_stock, a.first_lever, ceil((a.days_until_stock - coalesce(c.days_left, 0)) * c.used_per_day)::BIGINT gap_packs
           FROM gold.ent_hospital_cover c JOIN gold.ent_action_plan a USING (warehouse_id, medicine_id) WHERE a.is_empty AND c.days_left < a.days_until_stock AND c.used_per_day > 0)
SELECT n.*, 0::BIGINT borrow_packs, NULL::VARCHAR donors, false bridged FROM n;                    -- filled by Enterprise._bridge_hospitals

-- what the inventory plan alone would have moved, although cold-chain says "block"
CREATE OR REPLACE TABLE gold.ent_unsafe_transfer AS
SELECT t.from_warehouse_id, t.to_warehouse_id, t.medicine_id, t.generic_name, t.transfer_packs, b.blocked blocked_packs, p.spare_over_60d_packs safe_spare_packs,
       greatest(t.transfer_packs - greatest(p.spare_over_60d_packs - (t.hi - t.transfer_packs), 0), 0)::BIGINT unsafe_packs, round(t.transfer_value_usd / t.transfer_packs, 2) unit_usd
FROM (SELECT *, sum(transfer_packs) OVER (PARTITION BY from_warehouse_id, medicine_id ORDER BY to_warehouse_id) hi FROM gold.inv_transfer_plan) t
JOIN (SELECT warehouse_id, medicine_id, sum(blocked_packs) blocked FROM gold.ent_blocked_lot GROUP BY 1, 2) b ON b.warehouse_id = t.from_warehouse_id AND b.medicine_id = t.medicine_id
JOIN gold.ent_position_plan p ON p.warehouse_id = t.from_warehouse_id AND p.medicine_id = t.medicine_id
WHERE t.transfer_packs > greatest(p.spare_over_60d_packs - (t.hi - t.transfer_packs), 0);

-- one row per medicine: the whole chain on one line
CREATE OR REPLACE TABLE gold.ent_medicine_360 AS
WITH q AS (SELECT max(month_key) mx FROM dwh.fact_network_month),
n AS (SELECT m.medicine_id, sum(delivered_packs) delivered, sum(shipped_packs) shipped, sum(hospital_used_packs) hospital_used, sum(hospital_missing_packs) hospital_missing, sum(net_sales_usd) sales_usd, sum(expired_usd) expired_usd,
             100.0 * sum(otif_lines) / nullif(sum(delivery_lines), 0) otif_pct FROM dwh.fact_network_month f JOIN dwh.dim_medicine m USING (medicine_key), q WHERE f.month_key > q.mx - 10000 GROUP BY 1),
p AS (SELECT medicine_id, any_value(generic_name) generic_name, any_value(therapeutic_class) therapeutic_class, sum(book_packs) book_packs, sum(blocked_packs) blocked_packs, sum(available_packs) usable_packs, sum(planning_demand) demand_day,
             count(*) FILTER (WHERE stock_status IN ('Stockout', 'Long stockout')) empty_shelves, count(*) FILTER (WHERE stock_status = 'Overstock') overfull_shelves, sum(spare_over_60d_packs) spare_packs,
             sum(demand_value_per_day_usd) FILTER (WHERE stock_status IN ('Stockout', 'Long stockout')) unserved_usd_day FROM gold.ent_position_plan GROUP BY 1),
a AS (SELECT medicine_id, sum(need_packs) need, sum(from_transfer_packs) transfer_packs, sum(from_open_order_packs) open_order_packs, sum(new_order_packs) new_order_packs, min(hospital_days_left) hospital_days_left, min(rank_no) best_rank
      FROM gold.ent_action_plan GROUP BY 1)
SELECT p.*, round(p.usable_packs / nullif(p.demand_day, 0), 0) days_of_cover, n.* EXCLUDE (medicine_id), a.* EXCLUDE (medicine_id) FROM p LEFT JOIN n USING (medicine_id) LEFT JOIN a USING (medicine_id);

-- the chain in packs per quarter: made -> delivered -> booked in -> shipped -> used in hospitals
CREATE OR REPLACE TABLE gold.ent_flow_quarter AS
WITH d AS (SELECT date_key, year, quarter_no, year || '-Q' || quarter_no q, date_trunc('quarter', full_date)::DATE quarter_start FROM dwh.dim_date),
r AS (SELECT q, quarter_start, sum(released_qty_packs) released_packs, avg(delay_days) avg_delay_days FROM dwh.fact_manufacturing_batch f JOIN d ON d.date_key = f.release_date_key GROUP BY 1, 2),
n AS (SELECT d.q, sum(delivered_packs) delivered_packs, sum(received_packs) booked_packs, sum(shipped_packs) shipped_packs, sum(hospital_used_packs) hospital_used_packs, sum(hospital_missing_packs) hospital_missing_packs, sum(empty_days) empty_days,
             sum(expired_usd) expired_usd, sum(net_sales_usd) net_sales_usd, sum(freight_usd) freight_usd, 100.0 * sum(otif_lines) / nullif(sum(delivery_lines), 0) otif_pct FROM dwh.fact_network_month f JOIN d ON d.date_key = f.month_key GROUP BY 1)
SELECT r.*, n.* EXCLUDE (q) FROM r JOIN n USING (q) WHERE quarter_start <= (SELECT max(snapshot_date) FROM gold.inv_daily) ORDER BY quarter_start;
