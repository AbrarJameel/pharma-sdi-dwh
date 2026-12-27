-- Phase 2 serving layer (Postgres): indexes + materialized view for the inventory dashboards
CREATE INDEX IF NOT EXISTS ix_inv_daily_date ON mart_serving.inv_daily (snapshot_date, warehouse_id);
CREATE INDEX IF NOT EXISTS ix_inv_wh_daily_date ON mart_serving.inv_warehouse_daily (snapshot_date, warehouse_id);
CREATE INDEX IF NOT EXISTS ix_inv_fefo_month ON mart_serving.inv_fefo_monthly (month_start_date, warehouse_id);
CREATE MATERIALIZED VIEW IF NOT EXISTS mart_serving.mv_inv_status_by_warehouse AS
SELECT warehouse_id, warehouse_name, stock_status, count(*) AS skus, sum(available_packs) AS available_packs,
       sum(stock_value_usd) AS stock_value_usd
FROM mart_serving.inv_status_latest GROUP BY 1, 2, 3;
