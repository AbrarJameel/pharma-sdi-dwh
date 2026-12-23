-- Phase 3 serving layer (Postgres): indexes for the traceability dashboards
CREATE INDEX IF NOT EXISTS ix_trc_zone_day ON mart_serving.trc_zone_day (day, warehouse_id);
CREATE INDEX IF NOT EXISTS ix_trc_events ON mart_serving.trc_events (start_ts);
CREATE INDEX IF NOT EXISTS ix_trc_timeline ON mart_serving.trc_lot_timeline (warehouse_lot_id);
CREATE INDEX IF NOT EXISTS ix_trc_trip ON mart_serving.trc_trip_hour (shipment_id);
CREATE INDEX IF NOT EXISTS ix_trc_down ON mart_serving.trc_downstream (warehouse_lot_id);
