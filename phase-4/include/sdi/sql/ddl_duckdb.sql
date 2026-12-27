-- =====================================================================
--  DuckDB data mart: Sales & Demand Intelligence (SDI) - fact constellation
--  2 facts (transactional + periodic snapshot) sharing conformed dimensions
-- =====================================================================
CREATE SCHEMA IF NOT EXISTS dwh;
CREATE SCHEMA IF NOT EXISTS gold;
CREATE SCHEMA IF NOT EXISTS meta;

CREATE TABLE IF NOT EXISTS meta.etl_watermark (
    source_table  VARCHAR PRIMARY KEY,
    last_row_id   BIGINT,
    updated_at    TIMESTAMP
);
CREATE TABLE IF NOT EXISTS meta.etl_batch (
    etl_batch_id  INTEGER,
    dag_run_id    VARCHAR,
    refresh_no    INTEGER,
    started_at    TIMESTAMP,
    ended_at      TIMESTAMP,
    sales_rows    BIGINT,
    demand_rows   BIGINT
);

CREATE SEQUENCE IF NOT EXISTS dwh.seq_medicine_key   START 1;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_pharmacy_key   START 1;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_hospital_key   START 1;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_profile_key    START 1;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_sales_key      START 1;
CREATE SEQUENCE IF NOT EXISTS dwh.seq_demand_key     START 1;

-- ---------------------------------------------------------------- DimDate (Type 0, role-playing)
CREATE TABLE IF NOT EXISTS dwh.dim_date (
    date_key          INTEGER PRIMARY KEY,      -- smart key yyyymmdd, -1 = unknown
    full_date         DATE,
    day_of_month      TINYINT,
    day_name          VARCHAR,
    day_of_week_no    TINYINT,                  -- Monday = 1
    is_weekend        BOOLEAN,
    week_of_year      TINYINT,                  -- ISO week
    month_no          TINYINT,
    month_name        VARCHAR,
    month_short_name  VARCHAR,
    year_month        VARCHAR,                  -- '2026-01'
    month_start_date  DATE,
    is_month_start    BOOLEAN,
    quarter_no        TINYINT,
    quarter_name      VARCHAR,                  -- 'Q1-2026'
    year              SMALLINT,
    season            VARCHAR                   -- Winter/Spring/Summer/Autumn (N. hemisphere)
);

-- ---------------------------------------------------------------- DimMedicine (SCD Type 2, conformed)
CREATE TABLE IF NOT EXISTS dwh.dim_medicine (
    medicine_key                  INTEGER PRIMARY KEY,
    medicine_id                   VARCHAR,
    internal_sku                  VARCHAR,
    gtin14                        VARCHAR,
    generic_name                  VARCHAR,
    brand_name                    VARCHAR,
    disease_category              VARCHAR,
    icd10_category                VARCHAR,
    atc_code                      VARCHAR,
    atc_anatomical_group          VARCHAR,
    therapeutic_class             VARCHAR,
    dosage_form                   VARCHAR,
    strength                      VARCHAR,
    strength_value                DECIMAL(10,2),
    strength_unit                 VARCHAR,
    route_of_administration       VARCHAR,
    pack_size                     SMALLINT,
    base_unit_of_measure          VARCHAR,
    prescription_class            VARCHAR,
    is_controlled                 BOOLEAN,
    is_cold_chain                 BOOLEAN,
    storage_condition             VARCHAR,
    storage_min_temp_c            DECIMAL(4,1),
    storage_max_temp_c            DECIMAL(4,1),
    max_humidity_pct              DECIMAL(4,1),
    shelf_life_months             TINYINT,
    min_remaining_shelf_life_days SMALLINT,
    primary_supplier_id           VARCHAR,
    primary_plant_id              VARCHAR,
    manufacturing_lead_time_days  SMALLINT,
    standard_batch_size_packs     INTEGER,
    safety_stock_days             SMALLINT,
    reorder_review_cycle_days     SMALLINT,
    unit_manufacturing_cost_usd   DECIMAL(10,2),
    wholesale_price_usd           DECIMAL(10,2),
    recommended_retail_price_usd  DECIMAL(10,2),
    price_band                    VARCHAR,
    product_status                VARCHAR,
    scd1_hash                     VARCHAR,
    scd2_hash                     VARCHAR,
    effective_from                DATE,
    effective_to                  DATE,
    is_current                    BOOLEAN,
    version_no                    INTEGER
);

-- ---------------------------------------------------------------- DimPharmacy (SCD Type 2, conformed)
CREATE TABLE IF NOT EXISTS dwh.dim_pharmacy (
    pharmacy_key          INTEGER PRIMARY KEY,
    pharmacy_id           VARCHAR,
    pharmacy_gln          VARCHAR,
    pharmacy_name         VARCHAR,
    pharmacy_brand        VARCHAR,
    pharmacy_type         VARCHAR,
    is_hospital_pharmacy  BOOLEAN,
    linked_hospital_id    VARCHAR,              -- outrigger to dim_hospital
    city                  VARCHAR,
    state                 VARCHAR,
    region                VARCHAR,
    country_code          VARCHAR,
    scd2_hash             VARCHAR,
    effective_from        DATE,
    effective_to          DATE,
    is_current            BOOLEAN,
    version_no            INTEGER
);

-- ---------------------------------------------------------------- DimHospital (SCD Type 2)
CREATE TABLE IF NOT EXISTS dwh.dim_hospital (
    hospital_key                INTEGER PRIMARY KEY,
    hospital_id                 VARCHAR,
    hospital_gln                VARCHAR,
    hospital_name               VARCHAR,
    hospital_type               VARCHAR,
    hospital_pharmacy_id        VARCHAR,
    city                        VARCHAR,
    state                       VARCHAR,
    region                      VARCHAR,
    country_code                VARCHAR,
    licensed_beds               SMALLINT,
    icu_beds                    SMALLINT,
    bed_size_band               VARCHAR,
    average_occupancy_rate_pct  DECIMAL(5,2),
    trauma_level                VARCHAR,
    catchment_population        INTEGER,
    catchment_band              VARCHAR,
    scd2_hash                   VARCHAR,
    effective_from              DATE,
    effective_to                DATE,
    is_current                  BOOLEAN,
    version_no                  INTEGER
);

-- ---------------------------------------------------------------- DimSalesProfile (Junk dimension)
CREATE TABLE IF NOT EXISTS dwh.dim_sales_profile (
    sales_profile_key         INTEGER PRIMARY KEY,
    sales_channel             VARCHAR,
    customer_segment          VARCHAR,
    payer_type                VARCHAR,
    payment_method            VARCHAR,
    promotion_code            VARCHAR,
    promotion_type            VARCHAR,
    promotion_pct             TINYINT,
    prescription_type         VARCHAR,
    ecommerce_delivery_status VARCHAR,
    sale_status               VARCHAR,
    is_returned               BOOLEAN,
    is_delivery_otif          BOOLEAN,
    source_system             VARCHAR,
    profile_hash              VARCHAR
);

-- ---------------------------------------------------------------- FactPharmacySales (transactional)
CREATE TABLE IF NOT EXISTS dwh.fact_pharmacy_sales (
    sales_key                 BIGINT,
    sales_date_key            INTEGER,
    delivery_date_key         INTEGER,
    batch_expiry_date_key     INTEGER,
    medicine_key              INTEGER,
    pharmacy_key              INTEGER,
    hospital_key              INTEGER,
    sales_profile_key         INTEGER,
    sales_transaction_id      VARCHAR,          -- degenerate dimensions ...
    sales_timestamp_utc       TIMESTAMP,
    prescription_id           VARCHAR,
    pharmacy_order_id         VARCHAR,
    pharmacy_delivery_id      VARCHAR,
    warehouse_lot_id          VARCHAR,
    source_warehouse_id       VARCHAR,
    production_batch_id       VARCHAR,
    quantity_sold_packs       SMALLINT,         -- measures ...
    returned_quantity_packs   SMALLINT,
    net_quantity_packs        SMALLINT,
    transaction_count         TINYINT,
    unit_retail_price_usd     DECIMAL(10,2),
    gross_sales_amount_usd    DECIMAL(12,2),
    discount_amount_usd       DECIMAL(12,2),
    net_sales_amount_usd      DECIMAL(12,2),
    sales_tax_usd             DECIMAL(12,2),
    cost_of_goods_sold_usd    DECIMAL(12,2),
    gross_margin_usd          DECIMAL(12,2),
    days_to_expiry_at_sale    SMALLINT,
    ingest_mode               VARCHAR,          -- audit: batch | stream
    ods_row_id                BIGINT,
    etl_batch_id              INTEGER,
    dw_loaded_at              TIMESTAMP
);

-- ---------------------------------------------------------------- FactHospitalDemand (periodic snapshot)
CREATE TABLE IF NOT EXISTS dwh.fact_hospital_demand (
    demand_key                        BIGINT,
    demand_month_key                  INTEGER,
    hospital_key                      INTEGER,
    pharmacy_key                      INTEGER,
    medicine_key                      INTEGER,
    hospital_demand_record_id         VARCHAR,
    medication_request_status         VARCHAR,
    formulary_status                  VARCHAR,
    estimated_disease_cases           INTEGER,
    disease_related_admissions        INTEGER,
    outpatient_encounters             INTEGER,
    forecast_demand_packs             INTEGER,
    requested_quantity_packs          INTEGER,
    approved_quantity_packs           INTEGER,
    received_quantity_packs           INTEGER,
    emergency_request_quantity_packs  INTEGER,
    opening_stock_packs               INTEGER,
    dispensed_quantity_packs          INTEGER,
    consumed_quantity_packs           INTEGER,
    wastage_quantity_packs            INTEGER,
    closing_stock_packs               INTEGER,
    unfulfilled_demand_packs          INTEGER,
    stockout_days                     TINYINT,
    forecast_error_packs              INTEGER,      -- forecast - consumed (bias)
    forecast_abs_error_packs          INTEGER,      -- |forecast - consumed| (WMAPE)
    service_level_pct                 DECIMAL(5,2),
    average_lead_time_days            DECIMAL(5,1),
    demand_trend_index                DECIMAL(6,3),
    ods_row_id                        BIGINT,
    etl_batch_id                      INTEGER,
    dw_loaded_at                      TIMESTAMP
);

-- ---------------------------------------------------------------- role-playing views on DimDate
CREATE OR REPLACE VIEW dwh.vw_dim_sales_date AS
  SELECT date_key AS sales_date_key, full_date AS sales_date, year AS sales_year, quarter_name AS sales_quarter,
         year_month AS sales_year_month, month_name AS sales_month_name, day_name AS sales_day_name, is_weekend
  FROM dwh.dim_date;
CREATE OR REPLACE VIEW dwh.vw_dim_delivery_date AS
  SELECT date_key AS delivery_date_key, full_date AS delivery_date, year AS delivery_year,
         year_month AS delivery_year_month FROM dwh.dim_date;
CREATE OR REPLACE VIEW dwh.vw_dim_batch_expiry_date AS
  SELECT date_key AS batch_expiry_date_key, full_date AS batch_expiry_date, year AS expiry_year,
         quarter_name AS expiry_quarter, year_month AS expiry_year_month FROM dwh.dim_date;
CREATE OR REPLACE VIEW dwh.vw_dim_demand_month AS
  SELECT date_key AS demand_month_key, full_date AS demand_month, year AS demand_year,
         quarter_name AS demand_quarter, year_month AS demand_year_month, month_name AS demand_month_name
  FROM dwh.dim_date WHERE is_month_start OR date_key = -1;
