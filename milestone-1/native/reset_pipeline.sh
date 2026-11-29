#!/usr/bin/env bash
# Wipe warehouse + staging (keeps source CSVs) so you can demo refresh 0 -> 1 -> 2 from scratch.
source "$HOME/sdi_env.sh"
psql "postgresql://airflow:airflow@localhost:5432/pharma_dwh" -c "DROP SCHEMA IF EXISTS ods CASCADE; DROP SCHEMA IF EXISTS ops CASCADE; DROP SCHEMA IF EXISTS mart_serving CASCADE;"
rm -f "$SDI_WAREHOUSE_DIR"/sdi_mart.duckdb* "$SDI_DATA_DIR/generator_state.json"
for d in landing archive rejected stream_buffer lake; do find "$SDI_DATA_DIR/$d" -mindepth 1 ! -name .gitkeep -exec rm -rf {} +; done
echo "reset done - trigger sdi_99_master_refresh with refresh_no 0, then 1, then 2"
