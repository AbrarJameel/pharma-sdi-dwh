-- =====================================================================
--  GOLD layer: pre-aggregated summary tables (DuckDB has no materialized
--  views, so these are rebuilt after every incremental load = "materialised")
-- =====================================================================

-- channel group used by the BI dashboards: Retail vs Hospital vs E-commerce
CREATE OR REPLACE VIEW dwh.vw_sales_enriched AS
SELECT f.*, d.full_date, d.year, d.quarter_name, d.year_month, d.month_start_date,
       m.medicine_id, m.generic_name, m.disease_category, m.therapeutic_class, m.is_cold_chain,
       p.pharmacy_id, p.pharmacy_type, p.region, p.state, p.city,
       sp.sales_channel, sp.customer_segment, sp.payer_type, sp.promotion_code, sp.prescription_type,
       CASE WHEN sp.sales_channel = 'Ecommerce' THEN 'E-commerce'
            WHEN p.pharmacy_type = 'Hospital Pharmacy' THEN 'Hospital'
            ELSE 'Retail' END AS channel_group
FROM dwh.fact_pharmacy_sales f
JOIN dwh.dim_date d          ON d.date_key = f.sales_date_key
JOIN dwh.dim_medicine m      ON m.medicine_key = f.medicine_key
JOIN dwh.dim_pharmacy p      ON p.pharmacy_key = f.pharmacy_key
JOIN dwh.dim_sales_profile sp ON sp.sales_profile_key = f.sales_profile_key;

-- 1. monthly sales cube (month x medicine x channel group x region)
CREATE OR REPLACE TABLE gold.agg_sales_monthly AS
SELECT month_start_date, year_month, year, quarter_name, medicine_id, generic_name, disease_category,
       therapeutic_class, is_cold_chain, channel_group, sales_channel, pharmacy_type, region,
       count(*)                              AS transactions,
       sum(quantity_sold_packs)              AS units_sold,
       sum(net_quantity_packs)               AS net_units,
       sum(returned_quantity_packs)          AS units_returned,
       sum(gross_sales_amount_usd)           AS gross_sales_usd,
       sum(discount_amount_usd)              AS discount_usd,
       sum(net_sales_amount_usd)             AS net_sales_usd,
       sum(cost_of_goods_sold_usd)           AS cogs_usd,
       sum(gross_margin_usd)                 AS gross_margin_usd,
       sum(CASE WHEN ingest_mode = 'stream' THEN 1 ELSE 0 END) AS streamed_transactions
FROM dwh.vw_sales_enriched
GROUP BY ALL;

-- 2. channel revenue split & gross margin (Dashboard B)
CREATE OR REPLACE TABLE gold.agg_channel_summary AS
SELECT year, quarter_name, channel_group,
       sum(net_sales_usd) net_sales_usd, sum(gross_margin_usd) gross_margin_usd, sum(units_sold) units_sold,
       sum(transactions) transactions, sum(discount_usd) discount_usd,
       round(100 * sum(gross_margin_usd) / nullif(sum(net_sales_usd), 0), 2) gross_margin_pct,
       round(100 * sum(discount_usd) / nullif(sum(gross_sales_usd), 0), 2) discount_pct,
       round(sum(net_sales_usd) / nullif(sum(transactions), 0), 2) avg_basket_usd,
       round(100 * sum(net_sales_usd) / sum(sum(net_sales_usd)) OVER (PARTITION BY year, quarter_name), 2) revenue_share_pct
FROM gold.agg_sales_monthly GROUP BY year, quarter_name, channel_group;

-- 3. hospital forecast vs actual consumption & unfulfilled demand (Dashboard A)
CREATE OR REPLACE TABLE gold.agg_hospital_monthly AS
SELECT d.month_start_date, d.year_month, d.year, d.quarter_name,
       h.hospital_id, h.hospital_name, h.hospital_type, h.region, h.licensed_beds, h.bed_size_band,
       m.medicine_id, m.generic_name, m.disease_category, m.therapeutic_class, m.is_cold_chain,
       sum(f.forecast_demand_packs)       forecast_packs,
       sum(f.consumed_quantity_packs)     consumed_packs,
       sum(f.dispensed_quantity_packs)    dispensed_packs,
       sum(f.requested_quantity_packs)    requested_packs,
       sum(f.approved_quantity_packs)     approved_packs,
       sum(f.received_quantity_packs)     received_packs,
       sum(f.emergency_request_quantity_packs) emergency_packs,
       sum(f.unfulfilled_demand_packs)    unfulfilled_packs,
       sum(f.stockout_days)               stockout_days,
       sum(f.wastage_quantity_packs)      wastage_packs,
       sum(f.closing_stock_packs)         closing_stock_packs,     -- semi-additive: valid within a month only
       sum(f.forecast_abs_error_packs)    abs_error_packs,
       sum(f.forecast_error_packs)        signed_error_packs
FROM dwh.fact_hospital_demand f
JOIN dwh.dim_date d     ON d.date_key = f.demand_month_key
JOIN dwh.dim_hospital h ON h.hospital_key = f.hospital_key
JOIN dwh.dim_medicine m ON m.medicine_key = f.medicine_key
GROUP BY ALL;

CREATE OR REPLACE TABLE gold.agg_forecast_accuracy AS
SELECT month_start_date, year_month, year,
       sum(forecast_packs) forecast_packs, sum(consumed_packs) consumed_packs,
       round(sum(consumed_packs) / nullif(sum(forecast_packs), 0), 4) actual_to_forecast_ratio,
       round(100 * (1 - sum(abs_error_packs) / nullif(sum(consumed_packs), 0)), 2) forecast_accuracy_pct,  -- 1-WMAPE
       round(100 * sum(signed_error_packs) / nullif(sum(consumed_packs), 0), 2) forecast_bias_pct,
       sum(unfulfilled_packs) unfulfilled_packs, sum(stockout_days) stockout_days,
       round(100 * sum(received_packs) / nullif(sum(requested_packs), 0), 2) fill_rate_pct,
       round(100 * sum(dispensed_packs) / nullif(sum(dispensed_packs) + sum(unfulfilled_packs), 0), 3) service_level_pct
FROM gold.agg_hospital_monthly GROUP BY ALL;

CREATE OR REPLACE TABLE gold.agg_unfulfilled_by_medicine AS
SELECT year, quarter_name, medicine_id, generic_name, disease_category, therapeutic_class, is_cold_chain,
       sum(unfulfilled_packs) unfulfilled_packs, sum(stockout_days) stockout_days,
       count(DISTINCT hospital_id) FILTER (WHERE unfulfilled_packs > 0) hospitals_affected,
       sum(forecast_packs) forecast_packs, sum(consumed_packs) consumed_packs,
       round(sum(consumed_packs) / nullif(sum(forecast_packs), 0), 3) actual_to_forecast_ratio
FROM gold.agg_hospital_monthly GROUP BY ALL;

-- 4. fast- vs slow-moving medicines by therapeutic class (Dashboard C)
CREATE OR REPLACE TABLE gold.agg_medicine_velocity AS
WITH as_of AS (SELECT max(full_date) d FROM dwh.vw_sales_enriched),
w AS (
  SELECT s.medicine_id, s.generic_name, s.therapeutic_class, s.disease_category, s.is_cold_chain,
         sum(s.quantity_sold_packs) FILTER (WHERE s.full_date > as_of.d - 90)  units_90d,
         sum(s.net_sales_amount_usd) FILTER (WHERE s.full_date > as_of.d - 90) net_sales_90d,
         sum(s.quantity_sold_packs) units_all, count(DISTINCT s.full_date) active_days
  FROM dwh.vw_sales_enriched s, as_of GROUP BY ALL),
hc AS (SELECT medicine_id, sum(consumed_packs) FILTER (WHERE month_start_date > (SELECT max(month_start_date) FROM gold.agg_hospital_monthly) - INTERVAL 3 MONTH) hosp_consumed_90d
       FROM gold.agg_hospital_monthly GROUP BY 1)
SELECT w.*, coalesce(hc.hosp_consumed_90d, 0) hosp_consumed_90d,
       round(coalesce(w.units_90d, 0) / 90.0, 2) pharmacy_units_per_day,
       round((coalesce(w.units_90d, 0) + coalesce(hc.hosp_consumed_90d, 0)) / 90.0, 2) total_units_per_day,
       rank() OVER (ORDER BY coalesce(w.units_90d, 0) + coalesce(hc.hosp_consumed_90d, 0) DESC) velocity_rank,
       rank() OVER (PARTITION BY w.therapeutic_class ORDER BY coalesce(w.units_90d, 0) DESC) rank_in_class,
       CASE WHEN percent_rank() OVER (ORDER BY coalesce(w.units_90d,0) + coalesce(hc.hosp_consumed_90d,0) DESC) < 0.2 THEN 'Fast mover (top 20%)'
            WHEN percent_rank() OVER (ORDER BY coalesce(w.units_90d,0) + coalesce(hc.hosp_consumed_90d,0) DESC) >= 0.8 THEN 'Slow mover (bottom 20%)'
            ELSE 'Medium mover' END velocity_class
FROM w LEFT JOIN hc USING (medicine_id);

-- 5. drill-across: pharmacy sales vs hospital demand (conformed medicine x month)
CREATE OR REPLACE TABLE gold.agg_sales_vs_demand AS
SELECT coalesce(s.month_start_date, h.month_start_date) month_start_date,
       coalesce(s.medicine_id, h.medicine_id) medicine_id,
       coalesce(s.disease_category, h.disease_category) disease_category,
       s.units_sold pharmacy_units, s.net_sales_usd pharmacy_net_sales_usd,
       h.consumed_packs hospital_consumed_packs, h.forecast_packs hospital_forecast_packs,
       h.unfulfilled_packs hospital_unfulfilled_packs, h.closing_stock_packs hospital_closing_stock
FROM (SELECT month_start_date, medicine_id, disease_category, sum(units_sold) units_sold, sum(net_sales_usd) net_sales_usd
      FROM gold.agg_sales_monthly GROUP BY ALL) s
FULL JOIN (SELECT month_start_date, medicine_id, disease_category, sum(consumed_packs) consumed_packs,
           sum(forecast_packs) forecast_packs, sum(unfulfilled_packs) unfulfilled_packs,
           sum(closing_stock_packs) closing_stock_packs
           FROM gold.agg_hospital_monthly GROUP BY ALL) h
  ON s.month_start_date = h.month_start_date AND s.medicine_id = h.medicine_id;

-- 6. KPI tiles
CREATE OR REPLACE TABLE gold.agg_kpi_snapshot AS
SELECT now()::TIMESTAMP AS refreshed_at,
       (SELECT max(full_date) FROM dwh.vw_sales_enriched)                AS data_as_of,
       (SELECT count(*) FROM dwh.fact_pharmacy_sales)                     AS fact_sales_rows,
       (SELECT count(*) FROM dwh.fact_hospital_demand)                    AS fact_demand_rows,
       (SELECT sum(net_sales_usd) FROM gold.agg_sales_monthly)            AS net_sales_usd,
       (SELECT round(100*sum(gross_margin_usd)/sum(net_sales_usd),2) FROM gold.agg_sales_monthly) AS gross_margin_pct,
       (SELECT sum(units_sold) FROM gold.agg_sales_monthly)               AS units_sold,
       (SELECT round(100*(1-sum(abs_error_packs)/sum(consumed_packs)),2) FROM gold.agg_hospital_monthly) AS forecast_accuracy_pct,
       (SELECT round(100*sum(received_packs)/sum(requested_packs),2) FROM gold.agg_hospital_monthly) AS fill_rate_pct,
       (SELECT sum(unfulfilled_packs) FROM gold.agg_hospital_monthly)     AS unfulfilled_packs,
       (SELECT max(etl_batch_id) FROM meta.etl_batch)                     AS etl_batch_id;

-- =====================================================================
--  BI layer additions (Milestone 2): tables behind the SDI business dashboards
-- =====================================================================

-- 7. hospital scorecard (hospital x year)
CREATE OR REPLACE TABLE gold.agg_hospital_scorecard AS
SELECT hospital_id, hospital_name, hospital_type, region, year,
       sum(forecast_packs) forecast_packs, sum(consumed_packs) consumed_packs,
       round(sum(consumed_packs) / nullif(sum(forecast_packs), 0), 3) actual_to_forecast_ratio,
       round(100 * (1 - sum(abs_error_packs) / nullif(sum(consumed_packs), 0)), 2) forecast_accuracy_pct,
       round(100 * sum(signed_error_packs) / nullif(sum(consumed_packs), 0), 2) forecast_bias_pct,
       round(100 * sum(received_packs) / nullif(sum(requested_packs), 0), 2) fill_rate_pct,
       round(100 * sum(emergency_packs) / nullif(sum(requested_packs), 0), 2) emergency_request_pct,
       round(100 * sum(wastage_packs) / nullif(sum(received_packs), 0), 3) wastage_pct,
       sum(unfulfilled_packs) unfulfilled_packs, sum(stockout_days) stockout_days
FROM gold.agg_hospital_monthly GROUP BY ALL;

-- 8. demand matrix (hospital x disease category x year)
CREATE OR REPLACE TABLE gold.agg_demand_matrix AS
SELECT hospital_name, hospital_type, disease_category, year,
       sum(forecast_packs) forecast_packs, sum(consumed_packs) consumed_packs,
       round(sum(consumed_packs) / nullif(sum(forecast_packs), 0), 3) actual_to_forecast_ratio,
       sum(unfulfilled_packs) unfulfilled_packs, sum(stockout_days) stockout_days
FROM gold.agg_hospital_monthly GROUP BY ALL;

-- 9. shortage watchlist: latest month stock cover and demand overshoot per medicine
CREATE OR REPLACE TABLE gold.agg_shortage_watchlist AS
WITH m AS (
  SELECT month_start_date, medicine_id, generic_name, therapeutic_class, disease_category, is_cold_chain,
         sum(forecast_packs) forecast_packs, sum(consumed_packs) consumed_packs, sum(received_packs) received_packs,
         sum(closing_stock_packs) closing_stock_packs, sum(unfulfilled_packs) unfulfilled_packs
  FROM gold.agg_hospital_monthly GROUP BY ALL),
r AS (SELECT *, dense_rank() OVER (ORDER BY month_start_date DESC) mo_rank FROM m),
cur AS (SELECT medicine_id, generic_name, therapeutic_class, disease_category, is_cold_chain,
               max(month_start_date) latest_month,
               sum(consumed_packs) consumed_3m, sum(forecast_packs) forecast_3m, sum(received_packs) received_3m,
               sum(unfulfilled_packs) unfulfilled_3m,
               max(closing_stock_packs) FILTER (WHERE mo_rank = 1) closing_stock_packs,
               max(consumed_packs) FILTER (WHERE mo_rank = 1) consumed_latest_month
        FROM r WHERE mo_rank <= 3 GROUP BY ALL),
prev AS (SELECT medicine_id, sum(closing_stock_packs) FILTER (WHERE mo_rank = 7) * 1.0
                / nullif(sum(consumed_packs) FILTER (WHERE mo_rank = 7), 0) cover_6m_ago FROM r GROUP BY 1)
SELECT cur.*, round(consumed_3m / nullif(forecast_3m, 0), 3) actual_to_forecast_3m,
       round(closing_stock_packs * 1.0 / nullif(consumed_latest_month, 0), 2) months_of_cover,
       round(prev.cover_6m_ago, 2) months_of_cover_6m_ago,
       CASE WHEN closing_stock_packs * 1.0 / nullif(consumed_latest_month, 0) < 1.0 THEN '1 Critical (<1 month cover)'
            WHEN consumed_3m / nullif(forecast_3m, 0) > 1.15
                 OR closing_stock_packs * 1.0 / nullif(consumed_latest_month, 0) < 0.7 * prev.cover_6m_ago THEN '2 Watch (demand over forecast / cover falling)'
            WHEN unfulfilled_3m > 0 THEN '3 Unfulfilled demand in last 3 months'
            ELSE '4 OK' END risk_level
FROM cur LEFT JOIN prev USING (medicine_id);

-- 10. promotion effect on margin (year x channel group x promotion)
CREATE OR REPLACE TABLE gold.agg_promotion_effect AS
SELECT year, channel_group, promotion_code, count(*) transactions, sum(quantity_sold_packs) units_sold,
       sum(net_sales_amount_usd) net_sales_usd, sum(discount_amount_usd) discount_usd, sum(gross_margin_usd) gross_margin_usd,
       round(100 * sum(gross_margin_usd) / nullif(sum(net_sales_amount_usd), 0), 2) gross_margin_pct,
       round(avg(quantity_sold_packs), 3) avg_units_per_txn
FROM dwh.vw_sales_enriched GROUP BY ALL;

-- 11. geography (year x region x state x channel group)
CREATE OR REPLACE TABLE gold.agg_region_sales AS
SELECT year, region, state, channel_group, count(DISTINCT pharmacy_id) pharmacies, count(*) transactions,
       sum(quantity_sold_packs) units_sold, sum(net_sales_amount_usd) net_sales_usd, sum(gross_margin_usd) gross_margin_usd
FROM dwh.vw_sales_enriched GROUP BY ALL;

-- 12. velocity by therapeutic class
CREATE OR REPLACE TABLE gold.agg_class_velocity AS
SELECT therapeutic_class, disease_category, count(*) skus,
       count(*) FILTER (WHERE velocity_class LIKE 'Fast%') fast_movers,
       count(*) FILTER (WHERE velocity_class LIKE 'Slow%') slow_movers,
       bool_or(is_cold_chain) has_cold_chain,
       round(sum(total_units_per_day), 2) total_units_per_day,
       round(sum(coalesce(net_sales_90d, 0)), 2) net_sales_90d,
       arg_max(generic_name, total_units_per_day) fastest_medicine,
       arg_min(generic_name, total_units_per_day) slowest_medicine
FROM gold.agg_medicine_velocity GROUP BY ALL;

-- 13. refresh history: cumulative warehouse state after each refresh (proof that history is kept)
CREATE OR REPLACE TABLE gold.agg_refresh_history AS
WITH b AS (SELECT etl_batch_id, max(refresh_no) refresh_no, max(ended_at) loaded_at FROM meta.etl_batch GROUP BY 1),
rf AS (SELECT refresh_no, max(loaded_at) loaded_at FROM b GROUP BY 1),
s AS (SELECT b.refresh_no, count(*) n, sum(f.net_sales_amount_usd) net, sum(f.gross_margin_usd) gm, sum(f.quantity_sold_packs) units,
             max(f.sales_date_key) max_key, sum(CASE WHEN f.ingest_mode = 'stream' THEN 1 ELSE 0 END) streamed
      FROM dwh.fact_pharmacy_sales f JOIN b USING (etl_batch_id) GROUP BY 1),
h AS (SELECT b.refresh_no, count(*) n, sum(f.forecast_demand_packs) fc, sum(f.consumed_quantity_packs) cons,
             sum(f.forecast_abs_error_packs) err, sum(f.unfulfilled_demand_packs) unf, sum(f.received_quantity_packs) rec,
             sum(f.requested_quantity_packs) req
      FROM dwh.fact_hospital_demand f JOIN b USING (etl_batch_id) GROUP BY 1)
SELECT rf.refresh_no,
       CASE rf.refresh_no WHEN 0 THEN 'History 2023-2025' ELSE 'Q' || ((rf.refresh_no - 1) % 4 + 1) || '-' || (2026 + (rf.refresh_no - 1) // 4) END AS period_loaded,
       rf.loaded_at,
       strptime(max(s.max_key) OVER w ::VARCHAR, '%Y%m%d')::DATE AS data_as_of,
       s.n AS new_sales_rows, coalesce(s.streamed, 0) AS new_streamed_rows, h.n AS new_demand_rows,
       sum(s.n) OVER w AS total_sales_rows, sum(h.n) OVER w AS total_demand_rows,
       round(s.net, 2) AS new_net_sales_usd, round(sum(s.net) OVER w, 2) AS total_net_sales_usd,
       sum(s.units) OVER w AS total_units_sold,
       round(100 * sum(s.gm) OVER w / sum(s.net) OVER w, 2) AS gross_margin_pct,
       round(100 * (1 - sum(h.err) OVER w / sum(h.cons) OVER w), 2) AS forecast_accuracy_pct,
       round(100 * sum(h.rec) OVER w / sum(h.req) OVER w, 2) AS fill_rate_pct,
       sum(h.unf) OVER w AS total_unfulfilled_packs
FROM rf LEFT JOIN s USING (refresh_no) LEFT JOIN h USING (refresh_no)
WINDOW w AS (ORDER BY rf.refresh_no ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
ORDER BY 1;
