-- =====================================================================
--  SERVING layer in Postgres (what Grafana / Power BI read).  Gold tables are
--  published from DuckDB, then indexed and wrapped in MATERIALIZED VIEWS.
-- =====================================================================
CREATE INDEX IF NOT EXISTS ix_sales_monthly_month ON mart_serving.agg_sales_monthly (month_start_date);
CREATE INDEX IF NOT EXISTS ix_sales_monthly_med   ON mart_serving.agg_sales_monthly (medicine_id);
CREATE INDEX IF NOT EXISTS ix_hosp_monthly_month  ON mart_serving.agg_hospital_monthly (month_start_date);
CREATE INDEX IF NOT EXISTS ix_hosp_monthly_hosp   ON mart_serving.agg_hospital_monthly (hospital_id, medicine_id);

CREATE MATERIALIZED VIEW IF NOT EXISTS mart_serving.mv_channel_quarter AS
SELECT year, quarter_name, channel_group, net_sales_usd, gross_margin_usd, gross_margin_pct, revenue_share_pct,
       units_sold, avg_basket_usd, discount_pct
FROM mart_serving.agg_channel_summary;

CREATE MATERIALIZED VIEW IF NOT EXISTS mart_serving.mv_forecast_vs_actual_hospital AS
SELECT hospital_name, hospital_type, year,
       sum(forecast_packs) forecast_packs, sum(consumed_packs) consumed_packs,
       round(sum(consumed_packs)::numeric / nullif(sum(forecast_packs), 0), 3) actual_to_forecast_ratio,
       sum(unfulfilled_packs) unfulfilled_packs, sum(stockout_days) stockout_days
FROM mart_serving.agg_hospital_monthly GROUP BY 1,2,3;

CREATE MATERIALIZED VIEW IF NOT EXISTS mart_serving.mv_monthly_trend AS
SELECT month_start_date, channel_group, sum(net_sales_usd) net_sales_usd, sum(gross_margin_usd) gross_margin_usd,
       sum(units_sold) units_sold, sum(transactions) transactions
FROM mart_serving.agg_sales_monthly GROUP BY 1,2;
CREATE INDEX IF NOT EXISTS ix_mv_monthly_trend ON mart_serving.mv_monthly_trend (month_start_date);
