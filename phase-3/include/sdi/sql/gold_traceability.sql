-- =====================================================================
--  Phase 3 gold tables: cold-chain evidence, alarms, lots on hold, sensor plan, carriers, lot passport
--  "Today" = last day of the warehouse snapshot (04).  All tables are rebuilt on every run.
-- =====================================================================
CREATE OR REPLACE TEMP TABLE snap_day AS
SELECT d.full_date AS d, d.date_key AS dk FROM dwh.dim_date d WHERE d.date_key = (SELECT max(snapshot_date_key) FROM dwh.fact_inventory_snapshot);

-- stock per zone and day
CREATE OR REPLACE TEMP TABLE zd AS
SELECT z.zone_key, f.snapshot_date_key AS date_key, count(DISTINCT f.warehouse_lot_id) AS lots, sum(f.closing_qty_packs) AS packs, sum(f.stock_value_usd) AS value_usd
FROM dwh.fact_inventory_snapshot f JOIN dwh.dim_storage_zone z ON z.storage_zone_id = f.storage_zone_id
WHERE f.closing_qty_packs + f.shipped_qty_packs > 0 GROUP BY 1, 2;

-- stock per lot today
CREATE OR REPLACE TEMP TABLE hand AS
SELECT f.warehouse_lot_id, max(f.closing_qty_packs) AS packs, max(f.stock_value_usd) AS value_usd, max(f.quarantine_qty_packs) AS quarantined
FROM dwh.fact_inventory_snapshot f JOIN snap_day a ON a.dk = f.snapshot_date_key GROUP BY 1;

-- one row per zone and day with a sensor: temperature range, hours out of range, stock in the room
CREATE OR REPLACE TABLE gold.trc_zone_day AS
SELECT d.full_date AS day, z.warehouse_id, w.warehouse_name, z.storage_zone_id, z.zone_type, z.min_temp_c, z.max_temp_c,
       min(h.min_temperature_c) AS min_c, round(sum(h.avg_temperature_c * h.readings) / sum(h.readings), 2) AS avg_c, max(h.max_temperature_c) AS max_c,
       round(avg(h.avg_humidity_pct), 1) AS avg_humidity_pct, max(h.avg_humidity_pct) AS worst_humidity_pct, max(z.max_humidity_pct) AS max_humidity_pct,
       round(100.0 * max(h.avg_humidity_pct) / max(z.max_humidity_pct), 0) AS humidity_of_limit_pct, sum(h.readings) AS readings, round(sum(h.out_of_range_minutes) / 60.0, 1) AS hours_out_of_range,
       round(sum(h.degree_hours), 1) AS degree_hours, round(greatest(max(h.max_temperature_c) - z.max_temp_c, z.min_temp_c - min(h.min_temperature_c), 0), 2) AS worst_deviation_c,
       coalesce(max(s.lots), 0) AS lots_in_zone, coalesce(max(s.packs), 0) AS packs_in_zone, coalesce(max(s.value_usd), 0) AS value_in_zone_usd
FROM dwh.fact_hourly_exposure h JOIN dwh.dim_storage_zone z USING (zone_key) JOIN dwh.dim_date d ON d.date_key = h.exposure_date_key
LEFT JOIN dwh.dim_warehouse w ON w.warehouse_id = z.warehouse_id LEFT JOIN zd s ON s.zone_key = h.zone_key AND s.date_key = h.exposure_date_key
WHERE h.zone_key > 0 GROUP BY d.full_date, z.warehouse_id, w.warehouse_name, z.storage_zone_id, z.zone_type, z.min_temp_c, z.max_temp_c;

-- alarms, with the stock that was really behind them
CREATE OR REPLACE TABLE gold.trc_events AS
WITH l AS (SELECT event_key, count(DISTINCT coalesce(warehouse_lot_id, shipment_id || batch_key)) lots, sum(packs_exposed) packs, sum(value_exposed_usd) usd,
                  min(CASE disposition WHEN 'Hold for QA' THEN 1 WHEN 'Inspect on arrival' THEN 2 WHEN 'Inspect packaging' THEN 3 WHEN 'No evidence: check' THEN 4 ELSE 5 END) r
           FROM dwh.fact_lot_exposure GROUP BY 1)
SELECT e.event_key, e.event_type, CASE WHEN e.zone_key > 0 THEN 'Warehouse' ELSE 'In transit' END AS place, e.start_ts, e.detected_ts, e.end_ts, e.event_status, e.severity,
       e.direction, coalesce(w.warehouse_id, 'UNKNOWN') AS warehouse_id, w.warehouse_name, z.storage_zone_id, z.zone_type, dv.device_id, e.shipment_id,
       v.carrier_name, v.transport_mode, e.duration_hours, e.peak_value, e.peak_deviation, e.degree_hours, e.mean_kinetic_temp_c, e.max_allowed_c,
       coalesce(l.lots, 0) AS lots_exposed, coalesce(l.packs, 0) AS packs_exposed, coalesce(l.usd, 0) AS value_exposed_usd, coalesce(l.lots, 0) > 0 AS stock_at_risk,
       CASE l.r WHEN 1 THEN 'Hold for QA' WHEN 2 THEN 'Inspect on arrival' WHEN 3 THEN 'Inspect packaging' WHEN 4 THEN 'No evidence: check'
                WHEN 5 THEN 'Release with note' ELSE 'No stock in the room' END AS disposition,
       CASE WHEN e.start_ts < DATE '2026-01-01' THEN 0 ELSE (year(e.start_ts) - 2026) * 4 + quarter(e.start_ts) END AS refresh_no
FROM dwh.fact_excursion_event e JOIN dwh.dim_device dv USING (device_key) JOIN dwh.dim_storage_zone z USING (zone_key) JOIN dwh.dim_vehicle v USING (vehicle_key)
LEFT JOIN dwh.dim_warehouse w ON w.warehouse_key = e.warehouse_key LEFT JOIN l USING (event_key);

CREATE OR REPLACE TABLE gold.trc_alarm_monthly AS
SELECT date_trunc('month', start_ts)::DATE AS month_start_date, warehouse_id, event_type, count(*) AS alarms, count(*) FILTER (WHERE stock_at_risk) AS alarms_with_stock,
       count(*) FILTER (WHERE severity = 'Critical') AS critical, sum(duration_hours) AS hours
FROM gold.trc_events WHERE place = 'Warehouse' GROUP BY ALL;

-- evidence: was there a reading in the lot's zone on that day?
CREATE OR REPLACE TABLE gold.trc_coverage_monthly AS
WITH r AS (SELECT DISTINCT zone_key, exposure_date_key AS date_key FROM dwh.fact_hourly_exposure WHERE zone_key > 0)
SELECT d.month_start_date, z.warehouse_id, z.zone_type, sum(zd.lots) AS lot_days, sum(CASE WHEN r.zone_key IS NOT NULL THEN zd.lots ELSE 0 END) AS covered_lot_days,
       round(100.0 * sum(CASE WHEN r.zone_key IS NOT NULL THEN zd.lots ELSE 0 END) / sum(zd.lots), 2) AS covered_pct,
       round(sum(zd.value_usd)) AS value_days_usd, round(sum(CASE WHEN r.zone_key IS NOT NULL THEN zd.value_usd ELSE 0 END)) AS covered_value_days_usd
FROM zd JOIN dwh.dim_storage_zone z USING (zone_key) JOIN dwh.dim_date d USING (date_key) LEFT JOIN r USING (zone_key, date_key) GROUP BY ALL;

-- every zone today
CREATE OR REPLACE TABLE gold.trc_zone_status AS
WITH y AS (SELECT zone_key, count(*) n FROM zd JOIN dwh.dim_date d USING (date_key), snap_day a WHERE d.full_date > a.d - 365 GROUP BY 1),
ever AS (SELECT DISTINCT zone_key FROM zd),
lastr AS (SELECT zone_key, max(event_ts) ts, arg_max(temperature_c, event_ts) t, arg_max(humidity_pct, event_ts) h, arg_max(temp_deviation_c, event_ts) dev
          FROM dwh.fact_sensor_reading WHERE zone_key > 0 GROUP BY 1),
al AS (SELECT storage_zone_id, count(*) n, sum(duration_hours) h FROM gold.trc_events, snap_day a WHERE place = 'Warehouse' AND start_ts > a.d - 90 GROUP BY 1)
SELECT z.warehouse_id, w.warehouse_name, z.storage_zone_id, z.zone_type, z.min_temp_c, z.max_temp_c, z.has_sensor, coalesce(s.lots, 0) AS lots_now,
       coalesce(s.packs, 0) AS packs_now, coalesce(s.value_usd, 0) AS value_now_usd, coalesce(y.n, 0) AS days_with_stock_last_year, ever.zone_key IS NOT NULL AS ever_used,
       l.ts AS last_reading_ts, l.t AS last_temperature_c, l.h AS last_humidity_pct, coalesce(al.n, 0) AS alarms_90d, coalesce(al.h, 0) AS alarm_hours_90d,
       CASE WHEN z.has_sensor AND ever.zone_key IS NULL THEN 'Sensor in a room never used'
            WHEN z.has_sensor AND l.dev > 0 THEN 'Out of range now' WHEN z.has_sensor THEN 'Watched'
            WHEN coalesce(s.packs, 0) > 0 THEN 'Stock without a sensor' ELSE 'Empty, no sensor' END AS zone_status
FROM dwh.dim_storage_zone z LEFT JOIN dwh.dim_warehouse w ON w.warehouse_id = z.warehouse_id LEFT JOIN y USING (zone_key) LEFT JOIN ever USING (zone_key)
LEFT JOIN lastr l USING (zone_key) LEFT JOIN zd s ON s.zone_key = z.zone_key AND s.date_key = (SELECT dk FROM snap_day) LEFT JOIN al USING (storage_zone_id)
WHERE z.zone_key > 0;

-- move sensors from rooms that never held stock to the zones that need them: cold rooms first, then the highest value
CREATE OR REPLACE TABLE gold.trc_sensor_plan AS
WITH idle AS (SELECT dv.device_id, z.storage_zone_id AS from_zone, row_number() OVER (ORDER BY z.storage_zone_id) n
              FROM gold.trc_zone_status z JOIN dwh.dim_device dv ON dv.home_id = z.storage_zone_id WHERE z.zone_status = 'Sensor in a room never used'),
need AS (SELECT *, row_number() OVER (ORDER BY zone_type = 'Cold room (2-8 C)' DESC, value_now_usd DESC, storage_zone_id) n
         FROM gold.trc_zone_status WHERE zone_status = 'Stock without a sensor')
SELECT need.n AS priority, idle.device_id, idle.from_zone, need.storage_zone_id AS to_zone, need.warehouse_id AS to_warehouse_id, need.warehouse_name AS to_warehouse,
       need.zone_type, need.lots_now, need.packs_now, need.value_now_usd, sum(need.value_now_usd) OVER (ORDER BY need.n) AS value_watched_cumulative_usd
FROM need JOIN idle USING (n);

-- exposed lots: what is left today, what left the warehouse after the alarm
CREATE OR REPLACE TABLE gold.trc_lot_exposure AS
WITH sold AS (SELECT x.event_key, x.warehouse_lot_id, sum(s.quantity_sold_packs) packs, count(DISTINCT s.pharmacy_key) ph
              FROM dwh.fact_lot_exposure x JOIN dwh.fact_excursion_event e USING (event_key)
              JOIN dwh.fact_pharmacy_sales s ON s.warehouse_lot_id = x.warehouse_lot_id AND s.delivery_date_key >= e.start_date_key
              WHERE e.event_type = 'Temperature' GROUP BY 1, 2),
-- 04 shows how many packs left the building after the event, 05 shows (for a part of them) which pharmacy got them
gone AS (SELECT x.event_key, x.warehouse_lot_id, sum(f.shipped_qty_packs) packs FROM dwh.fact_lot_exposure x JOIN dwh.fact_excursion_event e USING (event_key)
         JOIN dwh.fact_inventory_snapshot f ON f.warehouse_lot_id = x.warehouse_lot_id AND f.snapshot_date_key >= e.start_date_key WHERE e.event_type = 'Temperature' GROUP BY 1, 2)
SELECT e.event_key, e.event_type, e.severity, x.exposure_stage, e.start_ts, e.end_ts, e.duration_hours, e.direction, e.peak_value, e.peak_deviation, e.mean_kinetic_temp_c,
       x.warehouse_lot_id, m.medicine_id, m.generic_name, m.is_cold_chain, b.production_batch_id, w.warehouse_id, w.warehouse_name, z.storage_zone_id, x.shipment_id,
       x.packs_exposed, x.value_exposed_usd, x.disposition, coalesce(h.packs, 0) AS packs_on_hand, coalesce(h.value_usd, 0) AS value_on_hand_usd,
       coalesce(h.quarantined, 0) AS packs_quarantined, coalesce(g.packs, 0) AS packs_shipped_after, coalesce(s.packs, 0) AS packs_sold_after, coalesce(s.ph, 0) AS pharmacies_after,
       EXISTS (SELECT 1 FROM dwh.fact_inventory_snapshot f WHERE f.warehouse_lot_id = x.warehouse_lot_id AND f.quarantine_qty_packs > 0
               AND f.snapshot_date_key BETWEEN e.start_date_key AND CAST(strftime(e.start_ts + INTERVAL 7 DAY, '%Y%m%d') AS INT)) AS quarantined_within_7d
FROM dwh.fact_lot_exposure x JOIN dwh.fact_excursion_event e USING (event_key) JOIN dwh.dim_medicine m USING (medicine_key) JOIN dwh.dim_batch b USING (batch_key)
JOIN dwh.dim_warehouse w ON w.warehouse_key = x.warehouse_key JOIN dwh.dim_storage_zone z ON z.zone_key = e.zone_key
LEFT JOIN hand h ON h.warehouse_lot_id = x.warehouse_lot_id LEFT JOIN sold s ON s.event_key = x.event_key AND s.warehouse_lot_id = x.warehouse_lot_id
LEFT JOIN gone g ON g.event_key = x.event_key AND g.warehouse_lot_id = x.warehouse_lot_id;

-- lots that need a QA decision: still on the shelf (block), or exposed in the last 90 days and already sent out (recall check)
CREATE OR REPLACE TABLE gold.trc_hold_list AS
SELECT warehouse_lot_id, any_value(medicine_id) AS medicine_id, any_value(generic_name) AS generic_name, any_value(production_batch_id) AS production_batch_id,
       any_value(warehouse_id) AS warehouse_id, any_value(warehouse_name) AS warehouse_name, max(exposure_stage) AS exposure_stage, count(DISTINCT event_key) AS events, max(start_ts) AS last_event_ts,
       sum(duration_hours) AS hours_out_of_range, max(peak_deviation) AS worst_deviation_c, max(peak_value) AS peak_c, max(mean_kinetic_temp_c) AS mean_kinetic_temp_c, max(packs_on_hand) AS packs_on_hand,
       max(value_on_hand_usd) AS value_on_hand_usd, max(value_exposed_usd) AS value_exposed_usd, max(packs_quarantined) AS packs_quarantined, max(packs_shipped_after) AS packs_shipped_after,
       max(packs_sold_after) AS packs_sold_after, max(pharmacies_after) AS pharmacies_after,
       CASE WHEN max(packs_on_hand) <= 0 THEN 'Recall check: all packs left' WHEN max(packs_quarantined) > 0 THEN 'Already in quarantine'
            WHEN max(packs_shipped_after) > 0 THEN 'Block stock, check sent packs' ELSE 'Block stock now' END AS action
FROM gold.trc_lot_exposure, snap_day a WHERE disposition = 'Hold for QA' AND warehouse_lot_id IS NOT NULL
 AND (packs_on_hand > 0 OR (packs_shipped_after > 0 AND start_ts > a.d - 90)) GROUP BY 1;

-- who received packs of a lot after it was out of range (only lots that need a QA decision)
CREATE OR REPLACE TABLE gold.trc_downstream AS
SELECT x.warehouse_lot_id, m.generic_name, p.pharmacy_id, p.pharmacy_name, p.city AS pharmacy_city, p.state AS pharmacy_state, min(dd.full_date) AS first_delivery, max(dd.full_date) AS last_delivery,
       sum(s.quantity_sold_packs) AS packs_sold, count(*) AS sales
FROM (SELECT l.warehouse_lot_id, min(e.start_date_key) k FROM dwh.fact_lot_exposure l JOIN dwh.fact_excursion_event e USING (event_key)
      WHERE l.disposition = 'Hold for QA' AND l.warehouse_lot_id IS NOT NULL GROUP BY 1) x
JOIN dwh.fact_pharmacy_sales s ON s.warehouse_lot_id = x.warehouse_lot_id AND s.delivery_date_key >= x.k
JOIN dwh.dim_pharmacy p USING (pharmacy_key) JOIN dwh.dim_medicine m USING (medicine_key) JOIN dwh.dim_date dd ON dd.date_key = s.delivery_date_key GROUP BY ALL;

-- one row per shipment: delivery promise, cost and what the logger saw
CREATE OR REPLACE TABLE gold.trc_shipment AS
WITH d AS (SELECT shipment_id, max(carrier_key) carrier_key, max(transport_mode) transport_mode, max(plant_key) plant_key, max(warehouse_key) warehouse_key, max(dispatch_date_key) k1,
                  max(promised_date_key) k2, max(actual_delivery_date_key) k3, count(*) lines, sum(shipped_qty_packs) packs, sum(received_qty_packs) recv, sum(damaged_qty_packs) dmg,
                  sum(short_qty_packs) shrt, sum(freight_cost_usd) freight, max(distance_miles) miles, max(transit_hours) hrs, min(on_time_flag) ot, min(in_full_flag) inf, min(otif_flag) otif,
                  max(cold_chain_required_flag) cold, max(temperature_excursion_flag) paper, max(delivery_exception_reason) reason FROM dwh.fact_inbound_delivery GROUP BY 1),
t AS (SELECT shipment_id, count(*) n, min(temperature_c) lo, max(temperature_c) hi, max(shock_g) g, max(min_temp_c) mn, min(max_temp_c) mx,
             10000.0 / -ln(avg(exp(-10000.0 / (temperature_c + 273.15)))) - 273.15 mkt FROM dwh.fact_sensor_reading WHERE shipment_id IS NOT NULL GROUP BY 1),
e AS (SELECT shipment_id, sum(duration_hours) FILTER (WHERE event_type = 'Temperature') h, count(*) FILTER (WHERE event_type = 'Shock') s,
             count(*) FILTER (WHERE event_type = 'Shock' AND severity = 'Critical') sc FROM dwh.fact_excursion_event WHERE shipment_id IS NOT NULL GROUP BY 1)
SELECT d.shipment_id, c.carrier_id, c.carrier_name, d.transport_mode, p.plant_id, w.warehouse_id, w.warehouse_name, a.full_date AS dispatch_date, b.full_date AS promised_date,
       z.full_date AS delivery_date, d.lines, d.packs AS shipped_packs, d.recv AS received_packs, d.dmg AS damaged_packs, d.shrt AS short_packs, d.freight AS freight_usd,
       d.miles AS distance_miles, d.hrs AS transit_hours, d.ot AS on_time_flag, d.inf AS in_full_flag, d.otif AS otif_flag, d.cold AS cold_chain_flag, d.reason AS exception_reason,
       coalesce(t.n, 0) AS readings, t.lo AS min_c, t.hi AS max_c, t.mn AS min_allowed_c, t.mx AS max_allowed_c, round(t.mkt, 2) AS mean_kinetic_temp_c,
       coalesce(e.h, 0) AS hours_out_of_range, coalesce(e.s, 0) AS shocks, coalesce(e.sc, 0) AS critical_shocks, t.g AS max_shock_g, d.paper AS excursion_flag_on_paper,
       CASE WHEN t.n IS NULL THEN 'No sensor data' WHEN e.h > 0 THEN 'Temperature excursion' WHEN e.sc > 0 THEN 'Inspect: hard shock' ELSE 'Proven in range' END AS trip_result
FROM d JOIN dwh.dim_carrier c USING (carrier_key) JOIN dwh.dim_plant p USING (plant_key) JOIN dwh.dim_warehouse w ON w.warehouse_key = d.warehouse_key
JOIN dwh.dim_date a ON a.date_key = d.k1 JOIN dwh.dim_date b ON b.date_key = d.k2 JOIN dwh.dim_date z ON z.date_key = d.k3 LEFT JOIN t USING (shipment_id) LEFT JOIN e USING (shipment_id);

-- carriers
CREATE OR REPLACE TEMP TABLE dl AS
SELECT f.*, c.carrier_id, c.carrier_name, d.full_date, d.quarter_name, d.year, datediff('day', p.full_date, x.full_date) AS days_late
FROM dwh.fact_inbound_delivery f JOIN dwh.dim_carrier c USING (carrier_key) JOIN dwh.dim_date d ON d.date_key = f.dispatch_date_key
JOIN dwh.dim_date p ON p.date_key = f.promised_date_key JOIN dwh.dim_date x ON x.date_key = f.actual_delivery_date_key;

-- one row per delivery line, so that Power BI can calculate OTIF and freight for any selection
CREATE OR REPLACE TABLE gold.trc_delivery_line AS
SELECT dl.shipment_id, dl.shipment_line_number, dl.full_date AS dispatch_date, dl.carrier_id, dl.transport_mode, w.warehouse_id, m.medicine_id, dl.shipped_qty_packs AS packs, dl.received_qty_packs AS received_packs,
       dl.damaged_qty_packs AS damaged_packs, dl.freight_cost_usd AS freight_usd, dl.distance_miles, dl.transit_hours, dl.days_late, (dl.otif_flag = 'Y')::INT AS otif, (dl.on_time_flag = 'Y')::INT AS on_time,
       (dl.in_full_flag = 'Y')::INT AS in_full, dl.shipped_qty_packs * dl.distance_miles AS pack_miles
FROM dl JOIN dwh.dim_warehouse w USING (warehouse_key) JOIN dwh.dim_medicine m USING (medicine_key);

CREATE OR REPLACE TABLE gold.trc_carrier_scorecard AS
WITH u AS (SELECT 'All years' AS period, * FROM dl UNION ALL SELECT 'Last 12 months', dl.* FROM dl, snap_day a WHERE dl.full_date > a.d - 365),
s AS (SELECT 'All years' AS period, * FROM gold.trc_shipment UNION ALL SELECT 'Last 12 months', t.* FROM gold.trc_shipment t, snap_day a WHERE t.dispatch_date > a.d - 365),
sh AS (SELECT period, carrier_id, count(*) FILTER (WHERE readings > 0) trips, count(*) FILTER (WHERE critical_shocks > 0) hard, count(*) FILTER (WHERE hours_out_of_range > 0) hot,
              count(*) FILTER (WHERE hours_out_of_range > 0 AND excursion_flag_on_paper = 'N') hidden FROM s GROUP BY ALL)
SELECT u.period, u.carrier_id, u.carrier_name, max(u.transport_mode) AS transport_mode, count(*) AS lines, round(100.0 * count(*) FILTER (WHERE otif_flag = 'Y') / count(*), 1) AS otif_pct,
       round(100.0 * count(*) FILTER (WHERE on_time_flag = 'Y') / count(*), 1) AS on_time_pct, round(100.0 * count(*) FILTER (WHERE in_full_flag = 'Y') / count(*), 1) AS in_full_pct,
       count(*) FILTER (WHERE on_time_flag = 'N') AS late_lines, round(avg(days_late) FILTER (WHERE on_time_flag = 'N'), 1) AS avg_days_late, round(avg(transit_hours), 0) AS avg_transit_hours,
       sum(shipped_qty_packs) AS packs, round(sum(freight_cost_usd)) AS freight_usd, round(sum(freight_cost_usd) / sum(shipped_qty_packs), 3) AS freight_per_pack_usd,
       round(1000 * sum(freight_cost_usd) / sum(shipped_qty_packs * distance_miles), 3) AS freight_per_1000_pack_miles_usd,
       round(sum(freight_cost_usd) / nullif(sum(shipped_qty_packs) FILTER (WHERE otif_flag = 'Y'), 0), 3) AS freight_per_otif_pack_usd,
       round(10000.0 * sum(damaged_qty_packs) / sum(shipped_qty_packs), 2) AS damaged_per_10k, max(sh.trips) AS monitored_trips, max(sh.hard) AS trips_with_hard_shock,
       round(100.0 * max(sh.hard) / nullif(max(sh.trips), 0), 1) AS hard_shock_pct, max(sh.hot) AS trips_with_excursion, max(sh.hidden) AS excursions_not_reported
FROM u LEFT JOIN sh ON sh.period = u.period AND sh.carrier_id = u.carrier_id GROUP BY u.period, u.carrier_id, u.carrier_name;

CREATE OR REPLACE TABLE gold.trc_carrier_quarter AS
SELECT year, quarter_name, make_date(year, 3 * (right(left(quarter_name, 2), 1)::INT - 1) + 1, 1) AS quarter_start, carrier_id, carrier_name, count(*) AS lines,
       round(100.0 * count(*) FILTER (WHERE otif_flag = 'Y') / count(*), 1) AS otif_pct, round(sum(freight_cost_usd)) AS freight_usd,
       round(1000 * sum(freight_cost_usd) / sum(shipped_qty_packs * distance_miles), 3) AS freight_per_1000_pack_miles_usd
FROM dl GROUP BY ALL;

-- air freight of products that need no cooling: was the shelf really about to run empty?
CREATE OR REPLACE TABLE gold.trc_air_review AS
WITH road AS (SELECT plant_key, warehouse_key, sum(freight_cost_usd) / sum(shipped_qty_packs) rate, avg(transit_hours) / 24.0 AS road_d FROM dl WHERE transport_mode = 'Road' GROUP BY 1, 2)
SELECT a.shipment_id, a.shipment_line_number, a.full_date AS dispatch_date, a.quarter_name, p.plant_id, w.warehouse_id, w.warehouse_name, m.medicine_id, m.generic_name, a.shipped_qty_packs AS packs,
       a.freight_cost_usd AS air_freight_usd, round(r.rate * a.shipped_qty_packs, 2) AS road_freight_usd, round(a.freight_cost_usd - r.rate * a.shipped_qty_packs, 2) AS extra_cost_usd,
       round(a.transit_hours / 24.0, 1) AS air_days, round(r.road_d, 1) AS road_days, i.available_packs AS stock_at_dispatch, i.days_of_cover AS cover_days_at_dispatch,
       CASE WHEN i.days_of_cover > r.road_d + 7 THEN 'Road was fast enough' ELSE 'Air was needed' END AS verdict
FROM dl a JOIN road r USING (plant_key, warehouse_key) JOIN dwh.dim_plant p USING (plant_key) JOIN dwh.dim_warehouse w ON w.warehouse_key = a.warehouse_key
JOIN dwh.dim_medicine m USING (medicine_key) LEFT JOIN gold.inv_daily i ON i.warehouse_id = w.warehouse_id AND i.medicine_id = m.medicine_id AND i.snapshot_date = a.full_date
WHERE a.transport_mode = 'Air' AND a.cold_chain_required_flag = 'N';

-- one row per lot: plant -> truck -> room -> pharmacy, with the evidence for each part
CREATE OR REPLACE TABLE gold.trc_lot_passport AS
WITH l AS (SELECT f.warehouse_lot_id, max(f.inbound_shipment_id) shipment_id, max(f.batch_key) batch_key, arg_max(f.medicine_key, f.snapshot_date_key) medicine_key, max(f.warehouse_key) warehouse_key,
                  max(f.storage_zone_id) storage_zone_id, min(f.snapshot_date_key) k1, max(f.snapshot_date_key) FILTER (WHERE f.closing_qty_packs + f.shipped_qty_packs > 0) k2,
                  max(f.closing_qty_packs + f.shipped_qty_packs) packs, max(f.expiry_date_key) kx, count(*) FILTER (WHERE f.closing_qty_packs + f.shipped_qty_packs > 0) AS n_days,
                  count(*) FILTER (WHERE f.closing_qty_packs + f.shipped_qty_packs > 0 AND r.date_key IS NOT NULL) cov
           FROM dwh.fact_inventory_snapshot f LEFT JOIN (SELECT DISTINCT z.storage_zone_id, h.exposure_date_key date_key FROM dwh.fact_hourly_exposure h JOIN dwh.dim_storage_zone z USING (zone_key)
                WHERE h.zone_key > 0) r ON r.storage_zone_id = f.storage_zone_id AND r.date_key = f.snapshot_date_key GROUP BY 1),
x AS (SELECT warehouse_lot_id, count(DISTINCT event_key) FILTER (WHERE event_type = 'Temperature') n, count(*) FILTER (WHERE disposition = 'Hold for QA') AS n_hold FROM gold.trc_lot_exposure GROUP BY 1),
s AS (SELECT warehouse_lot_id, sum(quantity_sold_packs) packs, count(DISTINCT pharmacy_key) ph FROM dwh.fact_pharmacy_sales GROUP BY 1)
SELECT l.warehouse_lot_id, m.medicine_id, m.generic_name, m.brand_name, m.is_cold_chain, m.storage_condition, b.production_batch_id, b.manufacturing_order_id, p.plant_id, b.batch_release_date,
       dx.full_date AS expiry_date, l.shipment_id, t.carrier_name, t.transport_mode, t.dispatch_date, t.delivery_date, coalesce(t.trip_result, 'Shipment not in file 03') AS trip_result,
       w.warehouse_id, w.warehouse_name, l.storage_zone_id, z.has_sensor AS zone_has_sensor, d1.full_date AS first_day, d2.full_date AS last_day, l.packs AS packs_received,
       l.n_days AS days_in_stock, l.cov AS days_with_readings, round(100.0 * l.cov / nullif(l.n_days, 0), 1) AS covered_pct, coalesce(x.n, 0) AS temperature_events,
       coalesce(h.packs, 0) AS packs_on_hand, coalesce(h.value_usd, 0) AS value_on_hand_usd, coalesce(s.packs, 0) AS packs_sold, coalesce(s.ph, 0) AS pharmacies,
       CASE WHEN x.n_hold > 0 THEN '1 Exposed: QA decision' WHEN x.n > 0 THEN '2 Exposed: release with note' WHEN l.cov = 0 THEN '4 No evidence in the warehouse'
            WHEN 100.0 * l.cov / l.n_days >= 95 AND t.readings > 0 THEN '3 Proven in range' ELSE '4 Evidence has gaps' END AS evidence
FROM l JOIN dwh.dim_medicine m USING (medicine_key) JOIN dwh.dim_batch b USING (batch_key) JOIN dwh.dim_warehouse w USING (warehouse_key)
LEFT JOIN dwh.dim_plant p ON p.plant_id = b.plant_id LEFT JOIN dwh.dim_storage_zone z ON z.storage_zone_id = l.storage_zone_id LEFT JOIN gold.trc_shipment t ON t.shipment_id = l.shipment_id
LEFT JOIN dwh.dim_date d1 ON d1.date_key = l.k1 LEFT JOIN dwh.dim_date d2 ON d2.date_key = l.k2 LEFT JOIN dwh.dim_date dx ON dx.date_key = l.kx
LEFT JOIN x USING (warehouse_lot_id) LEFT JOIN hand h USING (warehouse_lot_id) LEFT JOIN s USING (warehouse_lot_id) WHERE l.n_days > 0;

CREATE OR REPLACE TABLE gold.trc_lot_timeline AS
SELECT warehouse_lot_id, 1 AS step, batch_release_date::TIMESTAMP AS at, 'Released by the plant' AS what, plant_id AS place, 'Batch ' || production_batch_id AS detail FROM gold.trc_lot_passport WHERE batch_release_date IS NOT NULL
UNION ALL SELECT warehouse_lot_id, 2, dispatch_date::TIMESTAMP, 'Sent', carrier_name, 'Shipment ' || shipment_id || ' by ' || lower(transport_mode) FROM gold.trc_lot_passport WHERE dispatch_date IS NOT NULL
UNION ALL SELECT warehouse_lot_id, 3, delivery_date::TIMESTAMP, 'Arrived', warehouse_name, 'Logger result: ' || trip_result FROM gold.trc_lot_passport WHERE delivery_date IS NOT NULL
UNION ALL SELECT warehouse_lot_id, 4, first_day::TIMESTAMP, 'First day on the shelf', storage_zone_id, packs_received || ' packs; ' || CASE WHEN zone_has_sensor THEN 'zone has a sensor' ELSE 'zone has NO sensor' END FROM gold.trc_lot_passport
UNION ALL SELECT warehouse_lot_id, 5, start_ts, event_type || CASE WHEN event_type = 'Temperature' THEN ' out of range' ELSE '' END, CASE WHEN exposure_stage = 'In transit' THEN 'On the road' ELSE storage_zone_id END,
       duration_hours || ' h, worst value ' || coalesce(peak_value::VARCHAR, '-') || ' -> ' || disposition FROM gold.trc_lot_exposure WHERE event_type <> 'Shock' OR severity = 'Critical'
UNION ALL SELECT s.warehouse_lot_id, 6, min(d.full_date)::TIMESTAMP, 'First pack sold', count(DISTINCT s.pharmacy_key) || ' pharmacies in total', sum(s.quantity_sold_packs) || ' packs sold so far'
       FROM dwh.fact_pharmacy_sales s JOIN dwh.dim_date d ON d.date_key = s.sales_date_key WHERE s.warehouse_lot_id IN (SELECT warehouse_lot_id FROM gold.trc_lot_passport) GROUP BY 1
UNION ALL SELECT warehouse_lot_id, 7, last_day::TIMESTAMP, CASE WHEN packs_on_hand > 0 THEN 'Still on the shelf' ELSE 'Last day on the shelf' END, storage_zone_id, packs_on_hand || ' packs left' FROM gold.trc_lot_passport;

-- hourly curve of the trips of the last year and of every trip with an excursion (in-transit heat map, drill-through)
CREATE OR REPLACE TABLE gold.trc_trip_hour AS
SELECT h.shipment_id, t.carrier_name, t.transport_mode, t.warehouse_id, h.exposure_hour_ts, date_trunc('day', h.exposure_hour_ts)::DATE AS day, h.min_temperature_c, h.avg_temperature_c, h.max_temperature_c,
       t.min_allowed_c, t.max_allowed_c, round(greatest(h.max_temperature_c - t.max_allowed_c, t.min_allowed_c - h.min_temperature_c, 0), 2) AS deviation_c, h.max_shock_g, h.avg_humidity_pct
FROM dwh.fact_hourly_exposure h JOIN gold.trc_shipment t USING (shipment_id), snap_day a WHERE t.hours_out_of_range > 0 OR t.dispatch_date > a.d - 365;

CREATE OR REPLACE TABLE gold.trc_kpi AS
WITH z AS (SELECT sum(value_now_usd) v, sum(value_now_usd) FILTER (WHERE has_sensor) vw, count(*) FILTER (WHERE has_sensor) sensors, count(*) FILTER (WHERE zone_status = 'Sensor in a room never used') idle,
                  count(*) FILTER (WHERE zone_status = 'Stock without a sensor') blind, sum(value_now_usd) FILTER (WHERE zone_status = 'Stock without a sensor') vb,
                  sum(value_now_usd) FILTER (WHERE NOT has_sensor AND zone_type LIKE 'Cold%') vbc FROM gold.trc_zone_status),
ev AS (SELECT count(*) n, count(*) FILTER (WHERE stock_at_risk) s, count(*) FILTER (WHERE start_ts > a.d - 90) n90, count(*) FILTER (WHERE stock_at_risk AND start_ts > a.d - 90) s90
       FROM gold.trc_events, snap_day a WHERE event_type = 'Temperature' AND place = 'Warehouse'),
x AS (SELECT count(DISTINCT warehouse_lot_id) lots, count(DISTINCT warehouse_lot_id) FILTER (WHERE quarantined_within_7d) q FROM gold.trc_lot_exposure WHERE event_type = 'Temperature' AND exposure_stage = 'In warehouse'),
cv AS (SELECT 100.0 * sum(covered_lot_days) / sum(lot_days) p FROM gold.trc_coverage_monthly),
sh AS (SELECT count(*) n, count(*) FILTER (WHERE readings > 0) m, count(*) FILTER (WHERE hours_out_of_range > 0) hot, count(*) FILTER (WHERE hours_out_of_range > 0 AND excursion_flag_on_paper = 'N') hid FROM gold.trc_shipment),
ar AS (SELECT count(*) n, count(*) FILTER (WHERE verdict LIKE 'Road%') r, sum(extra_cost_usd) FILTER (WHERE verdict LIKE 'Road%') usd FROM gold.trc_air_review, snap_day a WHERE dispatch_date > a.d - 365),
hl AS (SELECT count(*) FILTER (WHERE packs_on_hand > 0) lots, coalesce(sum(packs_on_hand), 0) packs, coalesce(sum(value_on_hand_usd), 0) usd, count(*) FILTER (WHERE packs_on_hand <= 0) rlots,
       coalesce(sum(packs_shipped_after) FILTER (WHERE packs_on_hand <= 0), 0) rpacks, coalesce(sum(value_exposed_usd) FILTER (WHERE packs_on_hand <= 0), 0) rusd FROM gold.trc_hold_list),
ot AS (SELECT 100.0 * count(*) FILTER (WHERE otif_flag = 'Y') / count(*) p FROM dl, snap_day a WHERE dl.full_date > a.d - 365)
SELECT a.d AS data_as_of, (SELECT max(event_ts) FROM dwh.fact_sensor_reading WHERE zone_key > 0) AS last_reading_ts, (SELECT count(*) FROM dwh.fact_sensor_reading) AS readings,
       z.sensors AS fixed_sensors, z.idle AS idle_sensors, z.blind AS blind_zones, round(z.v) AS stock_value_usd, round(100.0 * z.vw / z.v, 1) AS stock_watched_pct, round(z.vb) AS stock_unwatched_usd,
       round(coalesce(z.vbc, 0)) AS cold_stock_unwatched_usd, round(100.0 * (z.vw + coalesce((SELECT sum(value_now_usd) FROM gold.trc_sensor_plan), 0)) / z.v, 1) AS stock_watched_after_plan_pct,
       round(cv.p, 1) AS lot_days_covered_pct, ev.n AS temperature_alarms, ev.s AS temperature_alarms_with_stock, ev.n90 AS temperature_alarms_90d, ev.s90 AS temperature_alarms_with_stock_90d,
       x.lots AS lots_exposed, x.q AS lots_quarantined_7d, hl.lots AS hold_lots, hl.packs AS hold_packs, hl.usd AS hold_value_usd, hl.rlots AS recall_lots, hl.rpacks AS recall_packs, hl.rusd AS recall_value_usd,
       round(100.0 * (SELECT sum(quantity_sold_packs) FROM dwh.fact_pharmacy_sales WHERE warehouse_lot_id IS NOT NULL) / (SELECT sum(shipped_qty_packs) FROM dwh.fact_inventory_snapshot), 1) AS packs_traced_to_pharmacy_pct,
       sh.n AS shipments, sh.m AS shipments_monitored, sh.hot AS shipments_with_excursion,
       sh.hid AS excursions_not_reported, round(ot.p, 1) AS otif_pct_12m, ar.n AS air_lines_12m, ar.r AS air_lines_avoidable_12m, round(coalesce(ar.usd, 0)) AS air_extra_cost_12m_usd
FROM snap_day a, z, ev, x, cv, sh, ar, ot, hl;

CREATE OR REPLACE TABLE gold.trc_refresh_history AS
SELECT b.refresh_no, sum(b.reading_rows) AS readings, count(*) AS loads, min(b.first_event) AS first_event, max(b.last_event) AS last_event,
       max(e.t) AS temperature_events, max(e.s) AS temperature_events_with_stock, max(e.c) AS critical_events, max(e.h) AS hours_out_of_range, max(e.q) AS silent_hours, max(e.r) AS trips_with_excursion
FROM meta.trc_etl_batch b LEFT JOIN (SELECT refresh_no, count(*) FILTER (WHERE event_type = 'Temperature') t, count(*) FILTER (WHERE event_type = 'Temperature' AND stock_at_risk) s,
       count(*) FILTER (WHERE event_type = 'Temperature' AND severity = 'Critical') c, sum(duration_hours) FILTER (WHERE event_type = 'Temperature') h,
       sum(duration_hours) FILTER (WHERE event_type = 'Sensor silent') q, count(DISTINCT shipment_id) FILTER (WHERE event_type = 'Temperature') r FROM gold.trc_events GROUP BY 1) e USING (refresh_no)
WHERE b.reading_rows > 0 GROUP BY 1 ORDER BY 1;
