-- =====================================================================
--  Phase 4: Enterprise Fact Constellation (dwh). The nine facts of Phases 1-3 stay as they are; these tables connect them.
--    bridge_hospital_supply   which warehouse supplies which hospital (from the sales lineage)
--    fact_network_month       every row is one medicine in one warehouse in one month: supply, stock, demand and cold chain side by side
--    fact_inventory_decision  every row is one medicine in one warehouse after one refresh: what we knew and what we decided
--    fact_live_event          every row is one live business event from the 24/7 simulation
-- =====================================================================
CREATE TABLE IF NOT EXISTS dwh.fact_inventory_decision (
    refresh_no INT, decision_date_key INT, warehouse_key INT, medicine_key INT, book_packs BIGINT, blocked_packs BIGINT, usable_packs BIGINT,
    planning_demand DOUBLE, days_of_cover DOUBLE, reorder_point_packs DOUBLE, hospital_days_left DOUBLE, need_packs BIGINT, transfer_packs BIGINT,
    open_order_packs BIGINT, new_order_packs BIGINT, days_until_stock INT, unserved_usd_day DOUBLE, overstock_usd DOUBLE, blocked_usd DOUBLE,
    stock_status VARCHAR, priority VARCHAR, root_cause VARCHAR, etl_run_id VARCHAR, loaded_at TIMESTAMP DEFAULT now(),
    PRIMARY KEY (refresh_no, warehouse_key, medicine_key));
CREATE TABLE IF NOT EXISTS dwh.fact_live_event (
    live_event_id BIGINT PRIMARY KEY, event_date_key INT, event_hour_key INT, medicine_key INT, warehouse_key INT, domain VARCHAR, event_type VARCHAR,
    business_key VARCHAR, event_ts TIMESTAMP, qty_packs INT, value_usd DOUBLE, measure DOUBLE, status VARCHAR, latency_ms DOUBLE, loaded_at TIMESTAMP DEFAULT now());
CREATE TABLE IF NOT EXISTS meta.ent_etl_batch (etl_batch_id INT PRIMARY KEY, dag_run_id VARCHAR, refresh_no INT, started_at TIMESTAMP, ended_at TIMESTAMP);
