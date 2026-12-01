-- =====================================================================
--  Phase 2 - Inventory, Expiry & Replenishment data mart (DuckDB)
--  3 facts share the conformed DimMedicine / DimDate of Phase 1:
--    FactInventorySnapshot   periodic snapshot  (grain: warehouse lot x day)   <- 04
--    FactManufacturingBatch  accumulating snapshot (grain: manufacturing order) <- 02
--    FactInboundDelivery     transactional      (grain: shipment line)          <- 03
-- =====================================================================
CREATE SCHEMA IF NOT EXISTS dwh;
CREATE SCHEMA IF NOT EXISTS gold;
CREATE SCHEMA IF NOT EXISTS meta;
CREATE SCHEMA IF NOT EXISTS stage;     -- persistent landing for the ODS delta (shared by mapped Airflow tasks)

CREATE SEQUENCE IF NOT EXISTS dwh.seq_warehouse_key   START 1;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_plant_key       START 1;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_carrier_key     START 1;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_batch_key       START 1;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_inv_profile_key START 1;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_inventory_key   START 1;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_mfg_key         START 1;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_delivery_key    START 1;

CREATE TABLE IF NOT EXISTS meta.inv_etl_batch (
    etl_batch_id INTEGER, dag_run_id VARCHAR, refresh_no INTEGER, started_at TIMESTAMP, ended_at TIMESTAMP,
    snapshot_rows BIGINT, mfg_rows BIGINT, delivery_rows BIGINT, partitions VARCHAR
);

-- ---------------------------------------------------------------- DimWarehouse (SCD Type 1)
CREATE TABLE IF NOT EXISTS dwh.dim_warehouse (
    warehouse_key        INTEGER PRIMARY KEY,
    warehouse_id         VARCHAR UNIQUE,
    warehouse_gln        VARCHAR,
    warehouse_name       VARCHAR,
    city                 VARCHAR,
    state                VARCHAR,
    region               VARCHAR,
    warehouse_type       VARCHAR,          -- 'Cold-chain hub' | 'Regional DC'
    total_capacity_packs INTEGER,
    updated_at           TIMESTAMP
);

-- ---------------------------------------------------------------- DimPlant / DimCarrier (SCD Type 1)
CREATE TABLE IF NOT EXISTS dwh.dim_plant (
    plant_key   INTEGER PRIMARY KEY,
    plant_id    VARCHAR UNIQUE,
    plant_gln   VARCHAR,
    plant_name  VARCHAR
);
CREATE TABLE IF NOT EXISTS dwh.dim_carrier (
    carrier_key  INTEGER PRIMARY KEY,
    carrier_id   VARCHAR UNIQUE,
    carrier_name VARCHAR
);

-- ---------------------------------------------------------------- DimBatch (production batch; inferred members)
CREATE TABLE IF NOT EXISTS dwh.dim_batch (
    batch_key               INTEGER PRIMARY KEY,
    production_batch_id     VARCHAR UNIQUE,
    medicine_id             VARCHAR,
    plant_id                VARCHAR,
    manufacturing_order_id  VARCHAR,
    batch_release_date      DATE,
    batch_expiry_date       DATE,
    shelf_life_days         SMALLINT,
    batch_status            VARCHAR,
    quality_test_status     VARCHAR,
    is_inferred             BOOLEAN,       -- TRUE = key first seen in 03/04 before its 02 row (late-arriving)
    updated_at              TIMESTAMP
);

-- ---------------------------------------------------------------- DimInventoryProfile (junk dimension)
CREATE TABLE IF NOT EXISTS dwh.dim_inventory_profile (
    inventory_profile_key INTEGER PRIMARY KEY,
    inventory_status      VARCHAR,
    storage_condition     VARCHAR,
    stockout_flag         VARCHAR,
    near_expiry_flag      VARCHAR,
    fefo_compliance_flag  VARCHAR,
    cycle_count_flag      VARCHAR,
    activity_status       VARCHAR,
    profile_hash          VARCHAR UNIQUE
);

-- ---------------------------------------------------------------- FactInventorySnapshot (periodic snapshot)
CREATE TABLE IF NOT EXISTS dwh.fact_inventory_snapshot (
    inventory_key               BIGINT,
    snapshot_date_key           INTEGER,     -- role: snapshot date      -> dim_date
    expiry_date_key             INTEGER,     -- role: batch expiry date  -> dim_date
    warehouse_key               INTEGER,
    medicine_key                INTEGER,     -- SCD2 version valid on the snapshot date
    batch_key                   INTEGER,
    inventory_profile_key       INTEGER,
    inventory_snapshot_id       VARCHAR,     -- degenerate dimensions
    warehouse_lot_id            VARCHAR,
    inbound_shipment_id         VARCHAR,
    storage_zone_id             VARCHAR,
    opening_qty_packs           INTEGER,     -- semi-additive balances (not additive over time)
    received_qty_packs          INTEGER,     -- additive flows
    putaway_qty_packs           INTEGER,
    quarantine_qty_packs        INTEGER,
    available_qty_packs         INTEGER,
    reserved_qty_packs          INTEGER,
    picked_qty_packs            INTEGER,
    shipped_qty_packs           INTEGER,
    transfer_in_qty_packs       INTEGER,
    transfer_out_qty_packs      INTEGER,
    damaged_qty_packs           INTEGER,
    expired_qty_packs           INTEGER,
    adjustment_qty_packs        INTEGER,
    closing_qty_packs           INTEGER,
    cycle_count_variance_packs  INTEGER,
    dock_to_stock_hours         DECIMAL(6,2),
    order_picking_accuracy_pct  DECIMAL(5,2),
    allocated_bin_capacity_packs INTEGER,
    days_to_expiry              SMALLINT,
    unit_value_usd              DECIMAL(10,2),  -- wholesale price of the medicine version
    stock_value_usd             DECIMAL(14,2),  -- closing x unit value
    ods_row_id                  BIGINT,
    etl_batch_id                INTEGER,
    loaded_at                   TIMESTAMP
);

-- ---------------------------------------------------------------- FactManufacturingBatch (accumulating snapshot)
CREATE TABLE IF NOT EXISTS dwh.fact_manufacturing_batch (
    mfg_key                      BIGINT,
    order_date_key               INTEGER,
    planned_start_date_key       INTEGER,
    actual_start_date_key        INTEGER,
    planned_completion_date_key  INTEGER,
    actual_completion_date_key   INTEGER,
    release_date_key             INTEGER,
    expiry_date_key              INTEGER,
    medicine_key                 INTEGER,
    plant_key                    INTEGER,
    batch_key                    INTEGER,
    manufacturing_order_id       VARCHAR,
    demand_signal_source         VARCHAR,
    planning_run_type            VARCHAR,
    manufacturing_priority       VARCHAR,
    batch_status                 VARCHAR,
    quality_test_status          VARCHAR,
    deviation_flag               VARCHAR,
    deviation_category           VARCHAR,
    delay_reason                 VARCHAR,
    planned_qty_packs            INTEGER,
    actual_qty_packs             INTEGER,
    rejected_qty_packs           INTEGER,
    released_qty_packs           INTEGER,
    yield_pct                    DECIMAL(5,2),
    manufacturing_lead_time_days SMALLINT,
    order_to_release_days        SMALLINT,
    delay_days                   SMALLINT,
    setup_hours                  DECIMAL(6,2),
    run_hours                    DECIMAL(6,2),
    downtime_hours               DECIMAL(6,2),
    labor_cost_usd               DECIMAL(12,2),
    material_cost_usd            DECIMAL(12,2),
    overhead_cost_usd            DECIMAL(12,2),
    total_cost_usd               DECIMAL(12,2),
    cost_per_released_pack_usd   DECIMAL(10,4),
    ods_row_id                   BIGINT,
    etl_batch_id                 INTEGER,
    loaded_at                    TIMESTAMP
);

-- ---------------------------------------------------------------- FactInboundDelivery (transactional)
CREATE TABLE IF NOT EXISTS dwh.fact_inbound_delivery (
    delivery_key                BIGINT,
    dispatch_date_key           INTEGER,
    promised_date_key           INTEGER,
    actual_delivery_date_key    INTEGER,
    medicine_key                INTEGER,
    plant_key                   INTEGER,
    warehouse_key               INTEGER,
    carrier_key                 INTEGER,
    batch_key                   INTEGER,
    shipment_id                 VARCHAR,
    shipment_line_number        SMALLINT,
    manufacturing_order_id      VARCHAR,
    transport_mode              VARCHAR,
    cold_chain_required_flag    VARCHAR,
    shipment_status             VARCHAR,
    on_time_flag                VARCHAR,
    in_full_flag                VARCHAR,
    otif_flag                   VARCHAR,
    temperature_excursion_flag  VARCHAR,
    delivery_exception_reason   VARCHAR,
    shipped_qty_packs           INTEGER,
    received_qty_packs          INTEGER,
    damaged_qty_packs           INTEGER,
    short_qty_packs             INTEGER,
    distance_miles              INTEGER,
    transit_hours               INTEGER,
    freight_cost_usd            DECIMAL(12,2),
    freight_cost_per_pack_usd   DECIMAL(10,4),
    ods_row_id                  BIGINT,
    etl_batch_id                INTEGER,
    loaded_at                   TIMESTAMP
);
