-- indexes for the filters of dashboard 20, and the one query that joins the plan with the live stock
CREATE INDEX IF NOT EXISTS ix_ent_action_rank ON mart_serving.ent_action_plan (rank_no);
CREATE INDEX IF NOT EXISTS ix_ent_position ON mart_serving.ent_position_plan (warehouse_id, medicine_id);
CREATE INDEX IF NOT EXISTS ix_ent_month ON mart_serving.fact_network_month (month_key, warehouse_key);
